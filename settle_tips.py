#!/usr/bin/env python3
"""
Settle football 1X2 tips against results and rebuild leaderboard.json.

Level £1 stake per tip:
  correct pick -> return = decimal odds (profit = odds - 1)
  wrong        -> return = 0 (loss = 1)

Idempotent: writes settled-YYYY-MM-DD.json, then rebuilds leaderboard from ALL settled-*.json.
"""
from __future__ import annotations

import argparse
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

try:
    import history_store
except ImportError:
    history_store = None

ROOT = Path(__file__).resolve().parent
BOTS = ["MatchMind", "GoalsGuru", "GoalsRun"]
# GoalsGuru value role starts here — ignore all earlier settled rows for that bot
GOALSGURU_FROM = date(2026, 12, 9)
LEADERBOARD_FROM = date(2026, 12, 9)  # reset: MatchMind era


def parse_date(arg: str) -> date:
    if arg.lower() == "today":
        return date.today()
    if arg.lower() == "yesterday":
        return date.today() - timedelta(days=1)
    return datetime.strptime(arg, "%Y-%m-%d").date()


def norm(name: str) -> str:
    return " ".join(str(name or "").lower().replace(".", "").replace("fc", "").split())


def load_json(path: Path):
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def result_lookup(results: dict) -> dict:
    """Map match id and normalised name -> outcome."""
    by_id = {}
    by_name = {}
    for m in results.get("matches") or []:
        by_id[str(m.get("id") or "")] = m
        by_name[norm(m.get("name") or "")] = m
        # also home vs away key
        h = norm((m.get("home") or {}).get("name") or "")
        a = norm((m.get("away") or {}).get("name") or "")
        if h and a:
            by_name[f"{h} vs {a}"] = m
            by_name[f"{h} v {a}"] = m
    return {"by_id": by_id, "by_name": by_name}


def find_result(match: dict, idx: dict):
    mid = str(match.get("id") or "")
    if mid and mid in idx["by_id"]:
        return idx["by_id"][mid]
    name = norm(match.get("name") or "")
    if name in idx["by_name"]:
        return idx["by_name"][name]
    h = norm((match.get("home") or {}).get("name") or "")
    a = norm((match.get("away") or {}).get("name") or "")
    for key in (f"{h} vs {a}", f"{h} v {a}"):
        if key in idx["by_name"]:
            return idx["by_name"][key]
    return None


def settle_day(d: date) -> dict | None:
    tips = load_json(ROOT / f"tips-{d.isoformat()}.json")
    if tips and (tips.get("weekly_provisional") or (tips.get("meta") or {}).get("weekly_provisional") or (tips.get("meta") or {}).get("source") == "weekly"):
        print(f"SKIP settle {d}: weekly provisional — leaderboard only uses day-of tips")
        return None
    results = load_json(ROOT / f"results-{d.isoformat()}.json")
    if not tips or not results:
        print(f"Missing tips or results for {d}")
        return None
    if not results.get("match_count"):
        print(f"No finished matches in results for {d}")
        return None

    idx = result_lookup(results)
    settled_tips = []
    bot_day = {b: {"tips": 0, "wins": 0, "stake": 0.0, "returns": 0.0, "odds_sum": 0.0} for b in BOTS}
    hot_day = {"tips": 0, "wins": 0, "stake": 0.0, "returns": 0.0}
    hot_names = set()
    for hp in (tips.get("hot_picks") or []):
        if isinstance(hp, dict) and hp.get("match"):
            hot_names.add(hp["match"])
        elif isinstance(hp, str):
            hot_names.add(hp)

    for lg in tips.get("leagues") or []:
        for match in lg.get("matches") or []:
            res = find_result(match, idx)
            if not res:
                continue
            outcome = res.get("outcome")  # home|draw|away
            if outcome not in ("home", "draw", "away"):
                continue

            # FT goals for GoalsGuru Over 2.5 settlement
            try:
                hs = int(res.get("home_score") if res.get("home_score") is not None else str(res.get("ft") or "0-0").split("-")[0])
                ags = int(res.get("away_score") if res.get("away_score") is not None else str(res.get("ft") or "0-0").split("-")[1])
                total_goals = hs + ags
            except Exception:
                total_goals = None

            # per-bot tips
            for t in match.get("tips") or []:
                bot = t.get("bot")
                if bot not in bot_day and bot != "GoalsRun":
                    continue
                pick = t.get("pick")
                kind = t.get("kind") or ""
                pick_label = (t.get("pick_label") or "")

                # GoalsRun — settle on total goals (Over/Under 2.5)
                if bot == "GoalsRun" or kind == "goals":
                    total_g = hs + ags
                    pl = str(pick or pick_label).lower()
                    if "over" in pl:
                        win = total_g >= 3
                    elif "under" in pl:
                        win = total_g <= 2
                    else:
                        continue
                    try:
                        odds = float(t.get("odds") or 1.85)
                    except (TypeError, ValueError):
                        odds = 1.85
                    odds = max(1.01, odds)
                    ret = odds if win else 0.0
                    bot_day.setdefault("GoalsRun", {"tips": 0, "wins": 0, "stake": 0.0, "returns": 0.0, "odds_sum": 0.0})
                    # actually bot_day structure may differ - append to settled only
                    if "GoalsRun" in bot_day:
                        bot_day["GoalsRun"]["tips"] += 1
                        bot_day["GoalsRun"]["stake"] += 1.0
                        bot_day["GoalsRun"]["returns"] += ret
                        bot_day["GoalsRun"]["odds_sum"] += odds
                        if win:
                            bot_day["GoalsRun"]["wins"] += 1
                    settled_tips.append({
                        "bot": "GoalsRun",
                        "match": match.get("name") or "",
                        "league": lg.get("name") or "",
                        "pick": pick,
                        "pick_label": t.get("pick_label") or pick,
                        "odds": round(odds, 3),
                        "conf": t.get("conf"),
                        "outcome": outcome,
                        "ft": res.get("ft") or f"{hs}-{ags}",
                        "won": win,
                        "return": round(ret, 3),
                        "kind": "goals",
                        "total_goals": total_g,
                    })
                    continue

                if bot == "GoalsGuru":
                    # Value 1X2 only (long draws / underdogs). Skip legacy goals lines.
                    if kind == "goals" or str(pick).startswith("over") or str(pick).startswith("under"):
                        continue
                    if pick not in ("home", "draw", "away"):
                        continue
                    try:
                        odds = float(t.get("odds") or (match.get("odds") or {}).get(pick) or 0)
                    except (TypeError, ValueError):
                        odds = 0.0
                    if odds < 1.01:
                        try:
                            odds = float((match.get("odds") or {}).get(pick) or 3.5)
                        except (TypeError, ValueError):
                            odds = 3.5
                    odds = max(1.01, odds)
                    win = pick == outcome
                    ret = odds if win else 0.0
                    bot_day[bot]["tips"] += 1
                    bot_day[bot]["stake"] += 1.0
                    bot_day[bot]["returns"] += ret
                    bot_day[bot]["odds_sum"] += odds
                    if win:
                        bot_day[bot]["wins"] += 1
                    settled_tips.append({
                        "bot": bot,
                        "match": match.get("name"),
                        "league": lg.get("name"),
                        "pick": pick,
                        "pick_label": t.get("pick_label") or pick,
                        "odds": odds,
                        "conf": t.get("conf"),
                        "outcome": outcome,
                        "ft": res.get("ft"),
                        "won": win,
                        "return": round(ret, 4),
                        "kind": "value",
                    })
                    continue

                                # 1X2 bots only
                try:
                    odds = float(t.get("odds") or (match.get("odds") or {}).get(pick) or 2.5)
                except (TypeError, ValueError):
                    odds = 2.5
                odds = max(1.01, odds)
                if pick not in ("home", "draw", "away"):
                    continue
                win = pick == outcome
                ret = odds if win else 0.0
                bot_day[bot]["tips"] += 1
                bot_day[bot]["stake"] += 1.0
                bot_day[bot]["returns"] += ret
                bot_day[bot]["odds_sum"] += odds
                if win:
                    bot_day[bot]["wins"] += 1
                settled_tips.append({
                    "bot": bot,
                    "match": match.get("name"),
                    "league": lg.get("name"),
                    "pick": pick,
                    "pick_label": t.get("pick_label"),
                    "odds": odds,
                    "conf": t.get("conf"),
                    "outcome": outcome,
                    "ft": res.get("ft"),
                    "won": win,
                    "return": round(ret, 4),
                    "kind": "1x2",
                })

            # Hot pick of the day (MatchMind's top selection) — also store tip row for history
            cons = match.get("consensus") or {}
            mname = match.get("name") or ""
            if mname in hot_names and cons.get("pick") in ("home", "draw", "away"):
                pick = cons["pick"]
                try:
                    odds = float(cons.get("odds") or (match.get("odds") or {}).get(pick) or 2.5)
                except (TypeError, ValueError):
                    odds = 2.5
                odds = max(1.01, odds)
                win = pick == outcome
                ret = odds if win else 0.0
                hot_day["tips"] += 1
                hot_day["stake"] += 1.0
                hot_day["returns"] += ret
                if win:
                    hot_day["wins"] += 1
                settled_tips.append({
                    "bot": "HotPick",
                    "match": mname,
                    "league": lg.get("name") or "",
                    "pick": pick,
                    "pick_label": cons.get("pick_label") or pick,
                    "odds": round(odds, 3),
                    "conf": cons.get("avg_conf") or cons.get("conf"),
                    "outcome": outcome,
                    "ft": res.get("ft") or "",
                    "won": win,
                    "return": round(ret, 3),
                    "kind": "hot_pick",
                })

    payload = {
        "date": d.isoformat(),
        "settled_at": datetime.now(timezone.utc).isoformat(),
        "tips": settled_tips,
        "bots": bot_day,
        "hot_pick": hot_day,
        "n_settled": len(settled_tips),
    }
    out = ROOT / f"settled-{d.isoformat()}.json"
    out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"Settled {d}: {len(settled_tips)} tip rows, hot_pick tips={hot_day['tips']}")
    return payload


def update_history():
    if not history_store:
        return
    try:
        history_store.rebuild_from_results()
    except Exception as e:
        print(f"history update failed: {e}")


def rebuild_leaderboard() -> dict:
    empty = lambda: {
        "tips": 0, "wins": 0, "stake": 0.0, "returns": 0.0,
        "odds_sum": 0.0, "win_pct": 0.0, "roi": 0.0, "avg_odds": 0.0, "pnl": 0.0,
    }
    bots = {b: empty() for b in BOTS}
    hot_pick = empty()
    last = None
    # per-bot tip history (newest first), for click-through UI
    history = {b: [] for b in BOTS}
    history["HotPick"] = []

    reset_from = None
    try:
        existing_lb = json.loads((ROOT / "leaderboard.json").read_text(encoding="utf-8"))
        if existing_lb.get("reset_from"):
            reset_from = existing_lb["reset_from"]
    except Exception:
        pass

    for path in sorted(ROOT.glob("settled-*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        day = data.get("date") or path.stem.replace("settled-", "")
        try:
            day_d = datetime.strptime(str(day)[:10], "%Y-%m-%d").date()
            rf = reset_from or LEADERBOARD_FROM.isoformat()
            if day_d < datetime.strptime(str(rf)[:10], "%Y-%m-%d").date():
                continue
        except Exception:
            pass
        last = day
        for b, st_b in (data.get("bots") or {}).items():
            if b not in bots:
                continue  # dropped bots ignored
            if b == "GoalsGuru":
                continue  # rebuilt only from value tip rows below (from GOALSGURU_FROM)
            bots[b]["tips"] += int(st_b.get("tips") or 0)
            bots[b]["wins"] += int(st_b.get("wins") or 0)
            bots[b]["stake"] += float(st_b.get("stake") or 0)
            bots[b]["returns"] += float(st_b.get("returns") or 0)
            bots[b]["odds_sum"] += float(st_b.get("odds_sum") or 0)
        c = data.get("hot_pick") or data.get("consensus") or {}
        hot_pick["tips"] += int(c.get("tips") or 0)
        hot_pick["wins"] += int(c.get("wins") or 0)
        hot_pick["stake"] += float(c.get("stake") or 0)
        hot_pick["returns"] += float(c.get("returns") or 0)

        for row in data.get("tips") or []:
            bot = row.get("bot") or ""
            # GoalsGuru: value 1X2 only, from GOALSGURU_FROM onwards (legacy Over 2.5 wiped)
            if bot == "GoalsGuru":
                try:
                    day_d = datetime.strptime(str(day)[:10], "%Y-%m-%d").date()
                except Exception:
                    continue
                if day_d < GOALSGURU_FROM:
                    continue
                if row.get("kind") not in ("value",):
                    # only explicit value tips — not legacy goals / unlabeled rows
                    continue
            entry = {
                "date": day,
                "match": row.get("match") or "",
                "league": row.get("league") or "",
                "pick": row.get("pick_label") or row.get("pick") or "",
                "odds": row.get("odds"),
                "conf": row.get("conf"),
                "outcome": row.get("outcome"),
                "ft": row.get("ft") or "",
                "won": bool(row.get("won")),
                "pnl": round(float(row.get("return") or 0) - 1.0, 2) if row.get("won") else -1.0,
            }
            if bot == "HotPick":
                history.setdefault("HotPick", []).append(entry)
            elif bot in history:
                history[bot].append(entry)
            if bot == "GoalsGuru" and bot in bots:
                bots[bot]["tips"] += 1
                bots[bot]["stake"] += 1.0
                bots[bot]["returns"] += float(row.get("return") or 0)
                bots[bot]["odds_sum"] += float(row.get("odds") or 0)
                if row.get("won"):
                    bots[bot]["wins"] += 1

    def finalise(st):
        tips = st["tips"]
        stake = st["stake"] or tips or 0
        st["win_pct"] = round(100.0 * st["wins"] / tips, 1) if tips else 0.0
        profit = st["returns"] - stake
        st["pnl"] = round(profit, 2)
        st["roi"] = round(100.0 * profit / stake, 1) if stake else 0.0
        st["avg_odds"] = round(st["odds_sum"] / tips, 2) if tips else 0.0
        return st

    for b in list(bots.keys()):
        bots[b] = finalise(bots[b])
    hot_pick = finalise(hot_pick)

    # newest first, keep last 40 per bot
    for b in history:
        history[b] = list(reversed(history[b]))[:40]
    if "HotPick" in history:
        history["HotPick"] = list(reversed(history["HotPick"]))[:40]

    ranked = sorted(bots.items(), key=lambda x: (x[1]["roi"], x[1]["pnl"]), reverse=True)
    best_roi = ranked[0][0] if ranked else None
    ranked_sr = sorted(bots.items(), key=lambda x: (x[1]["win_pct"], x[1]["tips"]), reverse=True)
    best_sr = ranked_sr[0][0] if ranked_sr else None

    out = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "last_settled": last,
        "reset_from": (reset_from or (LEADERBOARD_FROM.isoformat() if "LEADERBOARD_FROM" in dir() else None)),
        "stake_unit": 1.0,
        "bots": bots,
        "hot_pick": hot_pick,
        "best_roi": best_roi,
        "best_strike": best_sr,
        "history": history,
        "note": "Win tips £1 stake · click a bot for recent settled tips",
    }
    path = ROOT / "leaderboard.json"
    path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"Leaderboard updated last_settled={last}")
    for b, st in ranked[:6]:
        print(f"  {b}: tips={st['tips']} win%={st['win_pct']} ROI={st['roi']}%")
    return out



def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="yesterday")
    ap.add_argument("--rebuild-only", action="store_true")
    args = ap.parse_args()
    if not args.rebuild_only:
        settle_day(parse_date(args.date))
    update_history()
    rebuild_leaderboard()


if __name__ == "__main__":
    main()
