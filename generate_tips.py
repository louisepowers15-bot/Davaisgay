#!/usr/bin/env python3
"""
Football tip bots: 1X2 (home / draw / away) with brief reasoning + bet builder.
First successful tips file of the day is frozen unless --force.
"""
from __future__ import annotations

import argparse
import json
import random
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

try:
    import history_store
except ImportError:
    history_store = None

ROOT = Path(__file__).resolve().parent


# How leagues map into site tabs
LEAGUE_CATEGORY = {
    "Premier League": "uk",
    "Championship": "uk",
    "League One": "uk",
    "League Two": "uk",
    "National League": "uk",
    "Scottish Premiership": "uk",
    "Scottish Championship": "uk",
    "FA Cup": "cups",
    "EFL Cup": "cups",
    "EFL Trophy": "cups",
    "Scottish Cup": "cups",
    "Scottish League Cup": "cups",
    "La Liga": "europe",
    "Serie A": "europe",
    "Bundesliga": "europe",
    "Ligue 1": "europe",
    "Eredivisie": "europe",
    "Primeira Liga": "europe",
    "Champions League": "uefa",
    "Europa League": "uefa",
    "Conference League": "uefa",
}

BOT_NAMES_1X2 = ["MatchMind"]
BOT_GOALS = "GoalsGuru"
BOT_NAMES = BOT_NAMES_1X2 + [BOT_GOALS]

# Single main 1X2 bot: HomeStrong core + form + away + mild value (ex-FormFox/AwayHunter/TrendSpotter)
WEIGHTS = {
    "MatchMind": {
        "home_form": 0.26, "away_form": 0.22, "home_adv": 0.28,
        "value": 0.10, "goals": 0.08, "upset": 0.06,
    },
}


def parse_date(arg: str) -> date:
    if arg.lower() == "today":
        return date.today()
    if arg.lower() == "tomorrow":
        return date.today() + timedelta(days=1)
    if arg.lower() == "yesterday":
        return date.today() - timedelta(days=1)
    return datetime.strptime(arg, "%Y-%m-%d").date()


def parse_record(summary: str) -> dict:
    """Parse season record string as Wins-Draws-Losses (e.g. 4-3-6 = 4 wins, 3 draws, 6 losses)."""
    s = (summary or "").strip()
    m = re.match(r"(\d+)\s*[-–]\s*(\d+)\s*[-–]\s*(\d+)", s)
    if not m:
        return {"w": 0, "d": 0, "l": 0, "n": 0, "win_pct": 0.33, "draw_pct": 0.33, "pts_pg": 1.0}
    w, d, l = int(m.group(1)), int(m.group(2)), int(m.group(3))
    n = w + d + l
    if n <= 0:
        return {"w": 0, "d": 0, "l": 0, "n": 0, "win_pct": 0.33, "draw_pct": 0.33, "pts_pg": 1.0}
    return {
        "w": w, "d": d, "l": l, "n": n,
        "win_pct": w / n,
        "draw_pct": d / n,
        "pts_pg": (3 * w + d) / n,
    }


def parse_form_last5(form: str) -> dict:
    """
    Last 5 results only (most-recent first). ESPN form is usually overall, not split home/away.
    Returns points rate, wins, unbeaten flag, string.
    """
    chars = re.findall(r"[WDL]", (form or "").upper())[:5]
    if not chars:
        return {
            "chars": "",
            "n": 0,
            "wins": 0,
            "draws": 0,
            "losses": 0,
            "pts": 0,
            "pts_pg": 1.0,
            "win_pct": 0.33,
            "unbeaten": False,
            "all_wins": False,
            "score": 0.45,
        }
    wins = sum(1 for c in chars if c == "W")
    draws = sum(1 for c in chars if c == "D")
    losses = sum(1 for c in chars if c == "L")
    pts = 3 * wins + draws
    n = len(chars)
    # recency-weighted score (newest counts more)
    score = 0.0
    weight = 0.0
    for i, c in enumerate(chars):
        w = 1.0 / (1.0 + i * 0.4)
        if c == "W":
            score += w
        elif c == "D":
            score += 0.45 * w
        weight += w
    return {
        "chars": "".join(chars),
        "n": n,
        "wins": wins,
        "draws": draws,
        "losses": losses,
        "pts": pts,
        "pts_pg": pts / n,
        "win_pct": wins / n,
        "unbeaten": losses == 0,
        "all_wins": wins == n and n >= 3,
        "score": max(0.12, min(0.92, score / weight if weight else 0.45)),
    }


def form_score_from_string(form: str) -> float:
    return parse_form_last5(form)["score"]


def american_to_decimal(a) -> float | None:
    try:
        a = float(a)
    except (TypeError, ValueError):
        return None
    if a == 0:
        return None
    if a > 0:
        return round(1 + a / 100.0, 2)
    return round(1 + 100.0 / abs(a), 2)


def normalise_odds(odds: dict | None) -> dict:
    """Return decimal 1X2. Converts American moneylines. Does not invent 2.9 for missing sides."""
    def to_dec(v):
        if v is None:
            return None
        try:
            x = float(v)
        except (TypeError, ValueError):
            return None
        if x >= 100:
            return round(1.0 + x / 100.0, 2)
        if x <= -100:
            return round(1.0 + 100.0 / abs(x), 2)
        if x > 1.01:
            return round(x, 2)
        return None

    if not odds or not isinstance(odds, dict):
        return {"home": None, "draw": None, "away": None, "_est": True, "_missing": True}
    out = {k: to_dec(odds.get(k)) for k in ("home", "draw", "away")}
    missing = [k for k in ("home", "draw", "away") if out[k] is None]
    out["_est"] = bool(missing)
    out["_missing"] = bool(missing)
    return out


def implied_probs(dec: dict) -> dict:
    """Implied probs from decimal odds; only home/draw/away with real prices."""
    raw = {}
    for k in ("home", "draw", "away"):
        v = dec.get(k)
        try:
            v = float(v)
        except (TypeError, ValueError):
            continue
        if v and v > 1.01:
            raw[k] = 1.0 / v
    if not raw:
        return {"home": 0.34, "draw": 0.28, "away": 0.38}
    s = sum(raw.values()) or 1.0
    out = {k: raw.get(k, 0.0) / s for k in ("home", "draw", "away")}
    # renormalize including zeros
    s2 = sum(out.values()) or 1.0
    return {k: out[k] / s2 for k in out}



DERBY_PAIRS = {
    frozenset({"liverpool", "everton"}),
    frozenset({"man united", "man city"}),
    frozenset({"arsenal", "tottenham"}),
    frozenset({"arsenal", "chelsea"}),
    frozenset({"chelsea", "tottenham"}),
    frozenset({"newcastle", "sunderland"}),
    frozenset({"celtic", "rangers"}),
    frozenset({"inter", "milan"}),
    frozenset({"roma", "lazio"}),
    frozenset({"real madrid", "barcelona"}),
    frozenset({"real madrid", "ath madrid"}),
    frozenset({"barcelona", "espanol"}),
    frozenset({"dortmund", "schalke"}),
    frozenset({"ajax", "feyenoord"}),
}

def is_derby(home: str, away: str) -> bool:
    try:
        import history_store as hs
        a, b = hs.norm(home), hs.norm(away)
    except Exception:
        a, b = (home or "").lower(), (away or "").lower()
    pair = frozenset({a, b})
    if pair in DERBY_PAIRS:
        return True
    # soft: same short city token
    return False


def score_match_sides(match: dict, hist_matches: list | None = None) -> dict:
    """
    Strengths from history last-5 (overall/home/away) when available,
    else ESPN form string + season record.
    """
    home = match["home"]
    away = match["away"]
    hr = parse_record(home.get("record") or "")
    ar = parse_record(away.get("record") or "")
    hf = parse_form_last5(home.get("form") or "")
    af = parse_form_last5(away.get("form") or "")

    home_pack = away_pack = None
    h2h = {"n": 0, "matches": [], "record": "0-0-0", "chars": ""}
    if hist_matches and history_store:
        try:
            home_pack = history_store.team_form_pack(hist_matches, home.get("name") or "")
            away_pack = history_store.team_form_pack(hist_matches, away.get("name") or "")
            h2h = history_store.head_to_head(
                hist_matches, home.get("name") or "", away.get("name") or "", limit=6
            )
            # Prefer venue-aware form for the side they play today
            if home_pack and home_pack["home"]["n"] >= 2:
                hf = {
                    **hf,
                    "chars": home_pack["home"]["chars"] or home_pack["overall"]["chars"],
                    "score": 0.55 * home_pack["home"]["score"] + 0.45 * home_pack["overall"]["score"],
                    "n": home_pack["home"]["n"],
                    "wins": home_pack["home"]["wins"],
                    "draws": home_pack["home"]["draws"],
                    "losses": home_pack["home"]["losses"],
                    "unbeaten": home_pack["home"]["unbeaten"],
                    "all_wins": home_pack["home"]["all_wins"],
                }
            elif home_pack and home_pack["overall"]["n"] >= 2:
                hf = {**hf, "chars": home_pack["overall"]["chars"], "score": home_pack["overall"]["score"],
                      "n": home_pack["overall"]["n"], "wins": home_pack["overall"]["wins"],
                      "draws": home_pack["overall"]["draws"], "losses": home_pack["overall"]["losses"],
                      "unbeaten": home_pack["overall"]["unbeaten"], "all_wins": home_pack["overall"]["all_wins"]}
            if away_pack and away_pack["away"]["n"] >= 2:
                af = {
                    **af,
                    "chars": away_pack["away"]["chars"] or away_pack["overall"]["chars"],
                    "score": 0.55 * away_pack["away"]["score"] + 0.45 * away_pack["overall"]["score"],
                    "n": away_pack["away"]["n"],
                    "wins": away_pack["away"]["wins"],
                    "draws": away_pack["away"]["draws"],
                    "losses": away_pack["away"]["losses"],
                    "unbeaten": away_pack["away"]["unbeaten"],
                    "all_wins": away_pack["away"]["all_wins"],
                }
            elif away_pack and away_pack["overall"]["n"] >= 2:
                af = {**af, "chars": away_pack["overall"]["chars"], "score": away_pack["overall"]["score"],
                      "n": away_pack["overall"]["n"], "wins": away_pack["overall"]["wins"],
                      "draws": away_pack["overall"]["draws"], "losses": away_pack["overall"]["losses"],
                      "unbeaten": away_pack["overall"]["unbeaten"], "all_wins": away_pack["overall"]["all_wins"]}
        except Exception:
            home_pack = away_pack = None

    # Season quality matters more when we have a real sample (stops 18% sides beating 45% sides on home alone)
    def blend(l5, rec):
        season = 0.25 + 0.7 * rec.get("win_pct", 0.33)  # maps 0%→0.25, 50%→0.60
        if rec.get("n", 0) >= 8:
            season_w, form_w = 0.55, 0.45  # enough games: trust table more
        elif rec.get("n", 0) >= 4:
            season_w, form_w = 0.40, 0.60
        else:
            season_w, form_w = 0.25, 0.75
        if l5.get("n"):
            return form_w * l5["score"] + season_w * season
        return season

    home_str = blend(hf, hr)
    away_str = blend(af, ar)

    return {
        "home_form": max(0.12, min(0.9, home_str)),
        "away_form": max(0.12, min(0.9, away_str)),
        "home_adv": 0.52,  # mild — must not override a large quality gap
        "home_rec": hr,
        "away_rec": ar,
        "home_l5": hf,
        "away_l5": af,
        "home_hist": home_pack,
        "away_hist": away_pack,
        "h2h": h2h,
        "is_derby": is_derby(home.get("name") or "", away.get("name") or ""),
        "_hist_matches": hist_matches or [],
        "goals": 0.5,
    }





def draw_miss_rate() -> float:
    """Fraction of settled 1X2 tips that picked a win but finished draw."""
    total = miss = 0
    for path in ROOT.glob("settled-*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        for tip in data.get("tips") or []:
            pick = tip.get("pick")
            if pick not in ("home", "draw", "away"):
                continue
            total += 1
            if tip.get("outcome") == "draw" and pick in ("home", "away"):
                miss += 1
    if total < 8:
        return 0.12  # prior: football draws are common
    return miss / total


def goals_tip(match: dict, factors: dict, dec_odds: dict, model_probs: dict | None, rng: random.Random) -> dict | None:
    """
    GoalsGuru = VALUE bot (not totals).
    Only tips when the book price looks too long vs model chance:
      - tight/even games with a long draw
      - underdogs (often away) at big odds with a realistic win %
    Skips the match if no clear value.
    """
    home = (match.get("home") or {}).get("name") or "Home"
    away = (match.get("away") or {}).get("name") or "Away"

    # Model probs: prefer blend from 1X2 bots; fallback from form gap
    if model_probs and sum(model_probs.get(k, 0) for k in ("home", "draw", "away")) > 0.5:
        probs = {k: float(model_probs.get(k) or 0) for k in ("home", "draw", "away")}
    else:
        hf = float(factors.get("home_form") or 0.5)
        af = float(factors.get("away_form") or 0.5)
        gap = hf - af
        closeness = max(0.0, 1.0 - abs(gap) * 3.0)
        h = 0.30 + 0.35 * hf + 0.10 * max(0.0, gap)
        a = 0.30 + 0.35 * af + 0.10 * max(0.0, -gap)
        d = 0.24 + 0.22 * closeness
        tot = h + d + a
        probs = {"home": h / tot, "draw": d / tot, "away": a / tot}

    flags = value_scan(probs, dec_odds, match)
    if not flags:
        return None  # no value tip this match

    best = flags[0]
    pick = best["outcome"]  # home | draw | away
    odds = float(best["odds"])
    model_p = best["model_pct"] / 100.0
    conf = int(round(48 + best["edge"] * 180 + min(12, (odds - 2.5) * 2)))
    conf = max(52, min(86, conf))

    labels = {
        "home": f"{home} win",
        "draw": "Draw",
        "away": f"{away} win",
    }
    pick_label = f"{labels[pick]} @ {odds:.2f} (value)"

    reason = (
        f"GoalsGuru hunts prices that are too big, not favourites. "
        f"{best['note']} "
        f"Model {best['model_pct']}% vs market ~{best['implied_pct']}% — edge ~{best['edge']:.0%}. "
        f"Only tips when the odds look longer than the real chance (long draws / underdogs)."
    )
    if abs(float(factors.get("home_form") or 0.5) - float(factors.get("away_form") or 0.5)) <= 0.10 and pick == "draw":
        reason += " Form is tight, so a draw is a live outcome at a long price."
    if pick == "away":
        reason += f" {away} are priced as outsiders; model still gives them a realistic shot."
    if pick == "home" and odds >= 3.5:
        reason += f" {home} are not short; model still likes their chance more than the book."

    return {
        "bot": BOT_GOALS,
        "pick": pick,
        "pick_label": pick_label,
        "market": "1X2 value",
        "selection": labels[pick],
        "conf": conf,
        "odds": odds,
        "probs": {k: round(v, 3) for k, v in probs.items()},
        "value_flags": flags,
        "reason": reason,
        "kind": "value",
        "edge": best["edge"],
        "model_pct": best["model_pct"],
        "implied_pct": best["implied_pct"],
    }



def value_scan(model_probs: dict, dec_odds: dict, match: dict) -> list:
    """
    Spot outcomes where the book price looks too long vs our model.
    Classic edges: draws at 4.0+ when true rate ~25%, or 8–12/1 sides that win more often than 1/10.
    Returns list of {outcome, label, model_pct, implied_pct, odds, edge, note}.
    """
    imp = implied_probs(dec_odds)
    flags = []
    home = (match.get("home") or {}).get("name") or "Home"
    away = (match.get("away") or {}).get("name") or "Away"
    labels = {"home": f"{home} win", "draw": "Draw", "away": f"{away} win"}

    for key in ("home", "draw", "away"):
        try:
            odds = float(dec_odds.get(key) or 0)
        except (TypeError, ValueError):
            odds = 0.0
        if odds < 1.01:
            continue
        model_p = float(model_probs.get(key) or 0)
        impl_p = float(imp.get(key) or 0)
        if model_p < 0.08:
            continue
        # edge in probability points and as ratio
        edge = model_p - impl_p
        if impl_p <= 0:
            continue
        ratio = model_p / impl_p

        # Draw: market often underprices ~25% true rate
        if key == "draw":
            if odds >= 3.40 and model_p >= 0.22 and edge >= 0.04:
                flags.append({
                    "outcome": key,
                    "label": labels[key],
                    "model_pct": int(round(model_p * 100)),
                    "implied_pct": int(round(impl_p * 100)),
                    "odds": round(odds, 2),
                    "edge": round(edge, 3),
                    "note": (
                        f"Draw at {odds:.2f} (~{impl_p:.0%} implied) but model ~{model_p:.0%}. "
                        f"League draws land ~22–28% — this price may be long."
                    ),
                })
            continue

        # Long-priced sides (weaker team / underdog)
        if odds >= 6.0 and model_p >= 0.12 and (edge >= 0.05 or ratio >= 1.35):
            flags.append({
                "outcome": key,
                "label": labels[key],
                "model_pct": int(round(model_p * 100)),
                "implied_pct": int(round(impl_p * 100)),
                "odds": round(odds, 2),
                "edge": round(edge, 3),
                "note": (
                    f"{labels[key]} at {odds:.2f} (~{impl_p:.0%} implied) vs model ~{model_p:.0%}. "
                    f"If that edge holds, the price is bigger than the chance."
                ),
            })
        elif odds >= 4.0 and model_p >= 0.18 and edge >= 0.06:
            flags.append({
                "outcome": key,
                "label": labels[key],
                "model_pct": int(round(model_p * 100)),
                "implied_pct": int(round(impl_p * 100)),
                "odds": round(odds, 2),
                "edge": round(edge, 3),
                "note": (
                    f"{labels[key]} at {odds:.2f} looks overpriced vs model {model_p:.0%} "
                    f"(market ~{impl_p:.0%})."
                ),
            })

    flags.sort(key=lambda x: -x["edge"])
    return flags[:3]


def bot_pick(bot: str, match: dict, factors: dict, dec_odds: dict, rng: random.Random) -> dict:
    """Score home / draw / away. Draws must be reachable when sides are close."""
    w = WEIGHTS[bot]
    imp = implied_probs(dec_odds)
    hf, af = factors["home_form"], factors["away_form"]
    gap = hf - af  # +ve = home stronger

    # Season draw tendency (0-1-ish)
    hd = float((factors.get("home_draw_pct") if factors.get("home_draw_pct") is not None else 0.25) or 0.25)
    ad = float((factors.get("away_draw_pct") if factors.get("away_draw_pct") is not None else 0.25) or 0.25)
    draw_tend = 0.5 * (hd + ad)
    try:
        hs = (match.get("stats") or {}).get("home") or {}
        aws = (match.get("stats") or {}).get("away") or {}
        def _dp(rec):
            parts = str(rec or "").replace("–", "-").split("-")
            if len(parts) >= 3:
                w, dr, l = int(parts[0]), int(parts[1]), int(parts[2])
                n = w + dr + l
                return (dr / n) if n else 0.25
            return 0.25
        hd2, ad2 = _dp(hs.get("record")), _dp(aws.get("record"))
        draw_tend = 0.5 * (hd2 + ad2)
    except Exception:
        pass

    # Base rates — draw starts competitive, not a residual
    h = 0.28 + 0.36 * hf + 0.05 * factors.get("home_adv", 0.5) + 0.12 * max(0.0, gap)
    a = 0.28 + 0.36 * af + 0.12 * max(0.0, -gap)
    closeness = max(0.0, 1.0 - abs(gap) * 3.0)  # 1 when equal, 0 when |gap|~0.33
    # Learn from settled: when win tips often draw, lift draw base
    miss = draw_miss_rate()
    d = 0.24 + 0.26 * closeness + 0.16 * draw_tend + 0.35 * miss

    # Weight personality (light)
    h += w["home_form"] * hf * 0.08 + w["home_adv"] * factors.get("home_adv", 0.5) * 0.04
    a += w["away_form"] * af * 0.08
    d += w["upset"] * 0.03

    # Clear quality gaps still matter, but not wipe-outs for draws when mid-table clash
    if gap <= -0.14:
        h *= 0.86
        a *= 1.12
        d *= 0.92
    elif gap >= 0.14:
        h *= 1.12
        a *= 0.86
        d *= 0.92
    elif abs(gap) <= 0.08:
        # Toss-up / tight: draws are very live in football
        d *= 1.22
        h *= 0.90
        a *= 0.90
    elif abs(gap) <= 0.13:
        d *= 1.12
        h *= 0.95
        a *= 0.95

    h2h = factors.get("h2h") or {}
    if h2h.get("n", 0) >= 2:
        n = h2h["n"]
        h += 0.03 * (h2h.get("wins", 0) / n)
        a += 0.03 * (h2h.get("losses", 0) / n)
        d += 0.06 * (h2h.get("draws", 0) / n)  # H2H draws count more for the draw

    if factors.get("is_derby"):
        d *= 1.18
        h *= 0.94
        a *= 0.94

    # --- bot personalities ---
    if bot == "FormFox":
        if abs(gap) >= 0.15:
            if gap > 0:
                h *= 1.07
            else:
                a *= 1.07
            d *= 0.92
        elif abs(gap) <= 0.08:
            d *= 1.12  # FormFox will call draws when form is level
    elif bot == "HomeStrong":
        if gap >= -0.05:
            h *= 1.14
            d *= 0.94
        else:
            h *= 0.95
            a *= 1.05
            # level-ish away-better games can still be draws
            if abs(gap) <= 0.10:
                d *= 1.06
    elif bot == "AwayHunter":
        a *= 1.12
        h *= 0.94
        if af >= hf and abs(gap) <= 0.10:
            d *= 1.05
        if af >= hf:
            a *= 1.05
    elif bot == "TrendSpotter":
        tot = max(0.01, h + d + a)
        ph, pd, pa = h / tot, d / tot, a / tot
        h += max(0, ph - imp["home"]) * 0.22
        a += max(0, pa - imp["away"]) * 0.22
        d += max(0, pd - imp["draw"]) * 0.30  # value on draws when market short-prices a side
        if abs(gap) <= 0.08:
            d *= 1.10

    # Market draw price high often means market sees a winner — slight fade of long draws
    # but if both sides short, draw is live
    if imp.get("draw", 0) >= 0.30:
        d *= 1.06

    h += rng.uniform(-0.015, 0.015)
    d += rng.uniform(-0.015, 0.015)
    a += rng.uniform(-0.015, 0.015)
    total = max(0.01, h + d + a)
    probs = {"home": h / total, "draw": d / total, "away": a / total}
    # Close games: prefer draw over a thin side (many "wrong" 1-0 / 0-1 losses were coin-flip sides)
    side_gap = abs(probs["home"] - probs["away"])
    if side_gap < 0.07 and probs["draw"] >= 0.26:
        probs["draw"] = min(0.42, probs["draw"] + 0.04)
        probs["home"] *= 0.97
        probs["away"] *= 0.97
        s = sum(probs.values()) or 1.0
        probs = {k: v / s for k, v in probs.items()}
    pick = max(probs, key=probs.get)
    # If still a side but draw is within 3pts, take the draw — football variance
    if pick in ("home", "away") and probs["draw"] >= probs[pick] - 0.03 and side_gap < 0.09:
        pick = "draw"
    conf = int(round(42 + probs[pick] * 48))
    conf = max(44, min(84, conf))
    return {"pick": pick, "probs": probs, "conf": conf}



def outcome_label(pick: str, match: dict) -> str:
    if pick == "home":
        return f"{match['home']['name']} win"
    if pick == "away":
        return f"{match['away']['name']} win"
    return "Draw"


def reason_for(bot: str, match: dict, factors: dict, pick: str, conf: int, dec_odds: dict) -> str:
    home, away = match["home"]["name"], match["away"]["name"]
    hr, ar = factors["home_rec"], factors["away_rec"]
    hf = factors.get("home_l5") or parse_form_last5("")
    af = factors.get("away_l5") or parse_form_last5("")
    league = match.get("league") or ""
    sentences = []

    openers = {
        "MatchMind": (
            f"TIP: {outcome_label(pick, match)}. "
            f"MatchMind weighs home advantage, recent form in both boxes and season quality before committing — "
            f"this is the side (or draw) the numbers support today."
        ),
        "GoalsGuru": (
            f"VALUE TIP: {outcome_label(pick, match)}. "
            f"GoalsGuru only fires when the book price looks long against the model chance — "
            f"this is a price play, not a safety first selection."
        ),
        "FormFox": (
            f"MatchMind (legacy FormFox line) lands on {outcome_label(pick, match)}."
        ),
        "HomeStrong": (
            f"MatchMind (legacy HomeStrong line) lands on {outcome_label(pick, match)}."
        ),
        "AwayHunter": (
            f"MatchMind (legacy AwayHunter line) lands on {outcome_label(pick, match)}."
        ),
        "TrendSpotter": (
            f"MatchMind (legacy TrendSpotter line) lands on {outcome_label(pick, match)}."
        ),
    }
    sentences.append(openers.get(bot, f"Selection: {outcome_label(pick, match)}."))

    # Last 5 overall (primary)
    if hf.get("n"):
        bit = f"{home} last 5 overall: {hf['chars']} ({hf['wins']}-{hf['draws']}-{hf['losses']} in that run"
        if hf.get("unbeaten"):
            bit += ", unbeaten"
        bit += ")."
        sentences.append(bit)
    if af.get("n"):
        bit = f"{away} last 5 overall: {af['chars']} ({af['wins']}-{af['draws']}-{af['losses']}"
        if af.get("unbeaten"):
            bit += ", unbeaten"
        bit += ")."
        sentences.append(bit)

    # Season record explained
    if hr.get("n", 0) >= 3:
        sentences.append(
            f"{home} season record is {hr['w']}-{hr['d']}-{hr['l']} (wins-draws-losses overall), "
            f"{hr['win_pct']*100:.0f}% wins, {hr['pts_pg']:.2f} pts/game."
        )
    if ar.get("n", 0) >= 3:
        sentences.append(
            f"{away} season record is {ar['w']}-{ar['d']}-{ar['l']} (W-D-L overall), "
            f"{ar['win_pct']*100:.0f}% wins, {ar['pts_pg']:.2f} pts/game."
        )

    gap = factors["home_form"] - factors["away_form"]
    if pick == "home":
        sentences.append(
            f"Recent form edges toward {home}"
            + (f" in {league}" if league else "")
            + f" (price about {(dec_odds.get('home') or 0):.2f})."
        )
    elif pick == "away":
        sentences.append(
            f"Recent form edges toward {away} away from home (price about {(dec_odds.get('away') or 0):.2f})."
        )
    else:
        sentences.append(
            f"Last-5 form is close (gap {gap:+.2f}), so the draw at about {(dec_odds.get('draw') or 0):.2f} is preferred over forcing a side."
        )

    h2h = factors.get("h2h") or {}
    if h2h.get("n", 0) >= 1:
        sentences.append(
            f"H2H last {h2h['n']} (mild factor only): {h2h.get('chars') or h2h.get('record')} from {home}'s view — form still leads."
        )
    if factors.get("is_derby"):
        sentences.append("Derby caution: rivalry games often ignore league form; treated as higher variance.")
    sentences.append(f"Confidence in this selection: {conf}%.")
    if bot == "GoalsGuru":
        sentences.append("Stake mindset: small stake — variance is high when chasing long prices.")
    else:
        sentences.append("Stake mindset: standard win stake if the price still matches the card.")
    return "\n\n".join(s.strip() for s in sentences if s and str(s).strip())



def bet_builder(
    match: dict,
    factors: dict,
    consensus_pick: str,
    dec_odds: dict,
    conf: float,
    goals: dict | None = None,
) -> dict:
    """
    Bet builder + scoreline aligned with GoalsGuru when present.
    Total goals leg and scoreline must not contradict Over 2.5 Yes/No.
    """
    home = match["home"]["name"]
    away = match["away"]["name"]
    legs = []

    if consensus_pick == "home":
        legs.append({"market": "Match result", "selection": f"{home} to win", "note": "Consensus 1X2"})
    elif consensus_pick == "away":
        legs.append({"market": "Match result", "selection": f"{away} to win", "note": "Consensus 1X2"})
    else:
        legs.append({"market": "Match result", "selection": "Draw", "note": "Consensus 1X2"})

    goals = goals or {}
    over_sel = (goals.get("over25") or goals.get("selection") or "").title()  # Yes/No
    exp = float(goals.get("exp_goals") or 0) or None
    btts_sel = (goals.get("btts") or "").title()
    over_p = float(goals.get("over25_prob") or 0) or None

    # Totals: light form proxy only (GoalsGuru is value 1X2 now, not O/U)
    if False and goals and (goals.get("selection") or goals.get("pick_label")):
        sel = goals.get("selection") or goals.get("pick_label")
        exp = goals.get("exp_goals")
        exp_h = goals.get("exp_home")
        exp_a = goals.get("exp_away")
        lines = goals.get("lines") or {}
        note_bits = [f"GoalsGuru {goals.get('conf', '')}%"]
        if exp is not None:
            note_bits.append(f"μ~{exp:.1f}")
        if exp_h is not None and exp_a is not None:
            note_bits.append(f"split {exp_h:.1f}-{exp_a:.1f}")
        for key in ("over_1.5", "over_2.5", "over_3.5"):
            if key in lines:
                note_bits.append(f"{key.replace('_',' ')} {lines[key].get('p',0):.0%}")
        legs.append({
            "market": "Total goals",
            "selection": str(sel),
            "note": " · ".join(note_bits),
        })
        # keep over_sel for scoreline logic
        over_sel = "Yes" if float(goals.get("over25_prob") or 0) >= 0.5 else "No"
    else:
        if factors["home_form"] + factors["away_form"] >= 1.05:
            over_sel = "Yes"
            legs.append({"market": "Total goals", "selection": "Over 2.5", "note": "Form proxy"})
        else:
            over_sel = "No"
            legs.append({"market": "Total goals", "selection": "Under 2.5", "note": "Form proxy"})
    btts_sel = "Yes" if over_sel == "Yes" else "No"  # scoreline helper only, not a published leg

    # Corners / cards proxies (unchanged, soft)
    if factors["home_form"] + factors["away_form"] >= 1.0:
        legs.append({"market": "Total corners", "selection": "Over 9.5", "note": "Proxy only — free feed has no corner averages yet"})
    else:
        legs.append({"market": "Total corners", "selection": "Under 10.5", "note": "Proxy only — free feed has no corner averages yet"})
    # Cards: yellow averages + derby/tight uplift
    yh = (factors.get("yellow_home_avg") or 0) or 0
    ya = (factors.get("yellow_away_avg") or 0) or 0
    base_yc = yh + ya
    card_note_bits = []
    if yh or ya:
        card_note_bits.append(f"L5 yellow avg H {yh:.1f} + A {ya:.1f} = {base_yc:.1f}")
    uplift = 0.0
    if factors.get("is_derby"):
        uplift += 1.0
        card_note_bits.append("DERBY — expect extra bookings")
    gap = abs(factors.get("home_form", 0.5) - factors.get("away_form", 0.5))
    if gap < 0.10:
        uplift += 0.6
        card_note_bits.append("tight game — more fouls/cards likely")
    proj = base_yc + uplift if base_yc else (3.5 + uplift)
    if proj >= 4.0 or factors.get("is_derby") or gap < 0.10:
        legs.append({
            "market": "Total cards",
            "selection": "Over 3.5" if proj < 4.8 else "Over 4.5",
            "note": "; ".join(card_note_bits) or "Card model",
        })
    else:
        legs.append({
            "market": "Total cards",
            "selection": "Under 4.5",
            "note": "; ".join(card_note_bits) or "Lower card profile",
        })

    # Scoreline consistent with 1X2 + Over/Under 2.5 + BTTS
    gap = factors["home_form"] - factors["away_form"]
    high = over_sel == "Yes"  # need 3+ goals
    btts_yes = btts_sel == "Yes"

    if consensus_pick == "draw":
        if high and btts_yes:
            scoreline = "2-2"
        elif high:
            scoreline = "2-1"  # still 3 goals, slight lean home in scoreline only as illustration
        elif btts_yes:
            scoreline = "1-1"
        else:
            scoreline = "0-0"
    elif consensus_pick == "home":
        if high and btts_yes:
            scoreline = "2-1"
        elif high and not btts_yes:
            scoreline = "3-0" if gap >= 0.12 else "2-0"
        elif not high and btts_yes:
            scoreline = "1-1"  # 2 goals — under 2.5 still; prefer tight home lean via 1X2
            # under 2.5 + BTTS yes max is 1-1
        else:
            scoreline = "1-0" if gap < 0.12 else "2-0"
            # if 2-0 and under 2.5 required: 2 goals is under 2.5 OK
            if high is False and scoreline == "2-0":
                pass  # 2 goals = under 2.5
    else:  # away
        if high and btts_yes:
            scoreline = "1-2"
        elif high and not btts_yes:
            scoreline = "0-3" if gap <= -0.12 else "0-2"
            if scoreline == "0-2" and high:
                scoreline = "0-3"  # need 3+ for over
        elif not high and btts_yes:
            scoreline = "1-1"
        else:
            scoreline = "0-1" if gap > -0.12 else "0-2"

    # Final safety: force scoreline total to match over_sel
    def goals_in(sl: str) -> int:
        try:
            a, b = sl.split("-")
            return int(a) + int(b)
        except Exception:
            return 0

    tg = goals_in(scoreline)
    if over_sel == "Yes" and tg < 3:
        # bump to 3+ preserving winner
        if consensus_pick == "home":
            scoreline = "2-1" if btts_yes else "3-0"
        elif consensus_pick == "away":
            scoreline = "1-2" if btts_yes else "0-3"
        else:
            scoreline = "2-2" if btts_yes else "2-1"
    if over_sel == "No" and tg >= 3:
        if consensus_pick == "home":
            scoreline = "1-1" if btts_yes else "1-0"
        elif consensus_pick == "away":
            scoreline = "1-1" if btts_yes else "0-1"
        else:
            scoreline = "1-1" if btts_yes else "0-0"

    safer = None
    if consensus_pick == "home":
        safer = f"{home} win or draw (1X)"
    elif consensus_pick == "away":
        safer = f"{away} win or draw (X2)"
    else:
        safer = "Draw or under 3.5 goals"

    return {
        "legs": legs + ([{"market": "Scoreline", "selection": scoreline, "note": "Model scoreline"}] if scoreline else []),
        "scoreline": scoreline,
        "safer": safer,
        "note": "Scoreline & totals aligned with GoalsGuru Over 2.5 when available. Corners/cards are proxies. Not betting advice.",
    }



def match_stats(match: dict, factors: dict) -> dict:
    """
    Display:
      Home: last 5 home form + stats, last 3 overall form + stats
      Away: last 5 away form + stats, last 3 overall form + stats
      Season W-D-L + win %, optional league position, streak flags
    """
    hr, ar = factors["home_rec"], factors["away_rec"]
    home, away = match["home"], match["away"]
    hh = factors.get("home_hist")
    ah = factors.get("away_hist")
    league = match.get("league") or ""

    def pack(team, rec, hist, espn_form, side: str):
        base = {
            "name": team.get("name"),
            "side": side,
            "record": team.get("record") or f"{rec.get('w',0)}-{rec.get('d',0)}-{rec.get('l',0)}",
            "wins": rec.get("w", 0), "draws": rec.get("d", 0), "losses": rec.get("l", 0),
            "win_pct": round(100 * rec.get("win_pct", 0), 1),
            "overall_form_last3": "—", "overall_form_last3_record": "—",
            "venue_form_last5": "—", "venue_form_record": "—",
            "venue_form_label": "Last 5 at home" if side == "home" else "Last 5 away",
            "l3_gf": None, "l3_ga": None, "l3_cs": None,
            "venue_l5_gf": None, "venue_l5_ga": None, "venue_l5_cs": None,
            "overall3_matches": [], "venue_matches": [],
            "position": None, "position_label": None,
            "streaks": {}, "streaks_venue": {}, "flags": [],
            "btts_last3": None, "btts_last5": None, "btts_last10": None,
            "btts_venue_last5": None,
            "yellow_l5_avg": None,
            "yellow_venue_l5_avg": None,
            "red_l5_avg": None,
            "red_venue_l5_avg": None,
            "red_l10_total": None,
            "note": "",
        }
        if not hist or hist.get("played", 0) <= 0:
            l5 = parse_form_last5(espn_form or team.get("form") or "")
            base["overall_form_last3"] = (l5.get("chars") or "—")[-3:] if l5.get("chars") else "—"
            return base

        o3 = hist.get("overall3") or {}
        venue_key = "home" if side == "home" else "away"
        v = hist.get(venue_key) or {}
        g3 = hist.get("goals_last3") or {}
        vg5 = hist.get("goals_home_last5" if side == "home" else "goals_away_last5") or {}
        base.update({
            "overall_form_last3": o3.get("chars") or "—",
            "overall_form_last3_record": o3.get("record") or "—",
            "venue_form_last5": v.get("chars") or "—",
            "venue_form_record": v.get("record") or "—",
            "overall3_matches": o3.get("matches") or [],
            "overall5_matches": (hist.get("overall") or {}).get("matches") or [],
            "venue_matches": v.get("matches") or [],
            "l3_gf": g3.get("gf"), "l3_ga": g3.get("ga"), "l3_cs": g3.get("clean_sheets"),
            "venue_l5_gf": vg5.get("gf"), "venue_l5_ga": vg5.get("ga"), "venue_l5_cs": vg5.get("clean_sheets"),
            "streaks": hist.get("streaks") or {},
            "streaks_venue": hist.get("streaks_home" if side == "home" else "streaks_away") or {},
            "flags": hist.get("flags") or [],
            "btts_last3": hist.get("btts_last3"),
            "btts_last5": hist.get("btts_last5"),
            "btts_last10": hist.get("btts_last10"),
            "btts_venue_last5": hist.get("btts_home_last5" if side == "home" else "btts_away_last5"),
            "yellow_l5_avg": (hist.get("yellow_last5") or {}).get("avg"),
            "yellow_venue_l5_avg": (hist.get("yellow_home_last5" if side == "home" else "yellow_away_last5") or {}).get("avg"),
            "red_l5_avg": (hist.get("red_last5") or {}).get("avg"),
            "red_venue_l5_avg": (hist.get("red_home_last5" if side == "home" else "red_away_last5") or {}).get("avg"),
            "red_l10_total": (hist.get("red_last10") or {}).get("total"),
        })
        # position from history if available
        if history_store and factors.get("_hist_matches") is not None:
            try:
                pos = history_store.league_position_estimate(
                    factors["_hist_matches"], team.get("name") or "", league
                )
                if pos:
                    base["position"] = pos.get("position")
                    base["position_label"] = pos.get("label")
                    base["position_band"] = pos.get("band")
            except Exception:
                pass
        return base

    h2h = factors.get("h2h") or {"n": 0, "matches": [], "record": "—", "chars": ""}
    return {
        "home": pack(home, hr, hh, home.get("form"), "home"),
        "away": pack(away, ar, ah, away.get("form"), "away"),
        "h2h": {
            "n": h2h.get("n", 0),
            "record": h2h.get("record") or "—",
            "chars": h2h.get("chars") or "",
            "label": f"H2H (from {home.get('name')} view)",
            "matches": h2h.get("matches") or [],
        },
        "is_derby": bool(factors.get("is_derby")),
        "card_flags": (
            (["DERBY — expect more cards"] if factors.get("is_derby") else [])
            + ([f"Home ~{(factors.get('yellow_home_avg') or factors.get('yellow_home_overall') or 0):.1f} yellows/game L5"]
               if (factors.get("yellow_home_avg") or factors.get("yellow_home_overall")) else [])
            + ([f"Away ~{(factors.get('yellow_away_avg') or factors.get('yellow_away_overall') or 0):.1f} yellows/game L5"]
               if (factors.get("yellow_away_avg") or factors.get("yellow_away_overall")) else [])
            + (["Tight matchup — cards often rise"] if abs(factors.get("home_form",0.5)-factors.get("away_form",0.5)) < 0.10 else [])
        ),
    }



def build_tips(d: date, fixtures: dict) -> dict:
    leagues_out = []
    hot = []
    hist_matches = []
    if history_store:
        try:
            hist_matches = history_store.load_matches()
            print(f"  history: {len(hist_matches)} past matches")
        except Exception as e:
            print(f"  history load failed: {e}")
    for lg in fixtures.get("leagues") or []:
        matches_out = []
        for match in lg.get("matches") or []:
            # skip finished if you only want previews — still tip pre-match
            if (match.get("status") or "").lower() in ("post", "final"):
                # still show but flag
                pass
            dec = normalise_odds(match.get("odds"))
            factors = score_match_sides(match, hist_matches)
            rng = random.Random(f"{d}|{match.get('id')}|{match.get('name')}")
            tips = []
            tips_1x2 = []
            for bot in BOT_NAMES_1X2:
                res = bot_pick(bot, match, factors, dec, rng)
                tips_1x2.append({
                    "bot": bot,
                    "pick": res["pick"],
                    "pick_label": outcome_label(res["pick"], match),
                    "conf": res["conf"],
                    "odds": dec.get(res["pick"]),
                    "probs": {k: round(v, 3) for k, v in res["probs"].items()},
                    "reason": reason_for(bot, match, factors, res["pick"], res["conf"], dec),
                    "kind": "1x2",
                })
            # Blend 1X2 bot probs for value model
            blend = {"home": 0.0, "draw": 0.0, "away": 0.0}
            for t in tips_1x2:
                for k in blend:
                    blend[k] += float((t.get("probs") or {}).get(k) or 0)
            n_bots = max(1, len(tips_1x2))
            blend = {k: v / n_bots for k, v in blend.items()}
            value_flags = value_scan(blend, dec, match)
            counts = Counter(t["pick"] for t in tips_1x2)
            top_pick, n = counts.most_common(1)[0]
            avg_conf = sum(t["conf"] for t in tips_1x2 if t["pick"] == top_pick) / max(1, n)
            # Extra caution on away tips (home edge is MatchMind's strength)
            if top_pick == "away" and avg_conf < 60:
                avg_conf = avg_conf  # keep; raise skip bar below
            strength = "strong" if avg_conf >= 68 else ("solid" if avg_conf >= 62 else ("lean" if avg_conf >= 58 else "split"))
            top_odds = float(dec.get(top_pick) or 99)
            skip_reason = None
            # MatchMind only in the main list — skip rather than force a weak side
            if avg_conf < 58:
                skip_reason = "confidence too low — skip"
            elif top_pick == "away" and avg_conf < 60:
                skip_reason = "away edge too thin — skip"
            tippable = skip_reason is None
            # GoalsGuru only when MatchMind actually tips (never fills the main dropdown alone)
            goals = goals_tip(match, factors, dec, blend, rng) if tippable else None
            tips = tips_1x2 + ([goals] if goals else [])
            odds_raw = match.get("odds")
            odds_est = not odds_raw or not any(
                (odds_raw or {}).get(k) for k in ("home", "draw", "away")
            ) if isinstance(odds_raw, dict) else not odds_raw
            consensus = {
                "pick": top_pick if tippable else None,
                "pick_label": outcome_label(top_pick, match) if tippable else (skip_reason or "No tip — too tight"),
                "bot_count": n,
                "avg_conf": round(avg_conf, 1),
                "strength": strength if tippable else "skip",
                "odds_est": bool(odds_est),
                "bots": [t["bot"] for t in tips if t["pick"] == top_pick] if tippable else [],
                "odds": dec.get(top_pick) if tippable else None,
                "tippable": tippable,
            }
            bb = bet_builder(match, factors, top_pick, dec, avg_conf, goals=goals or {}) if tippable else {
                "legs": [],
                "scoreline": None,
                "safer_alternative": None,
                "disclaimer": "No builder — match skipped as too tight for a tip.",
            }
            stats = match_stats(match, factors)
            for t in tips:
                t["stars"] = counts[t["pick"]]
            matches_out.append({
                "id": match.get("id"),
                "name": match.get("name"),
                "kickoff": match.get("kickoff"),
                "kickoff_iso": match.get("kickoff_iso"),
                "status": match.get("status"),
                "venue": match.get("venue"),
                "home": match["home"],
                "away": match["away"],
                "odds": dec,
                "consensus": consensus,
                "bet_builder": bb,
                "stats": stats,
                "tippable": tippable,
                "value_flags": value_flags,
                "tips": tips,
            })
            if tippable:
                hot.append({
                    "league": lg["name"],
                    "category": LEAGUE_CATEGORY.get(lg["name"], "europe"),
                    "match": match["name"],
                    "kickoff": match.get("kickoff"),
                    "pick": top_pick,
                    "pick_label": consensus["pick_label"],
                    "bot_count": n,
                    "avg_conf": consensus["avg_conf"],
                    "odds": consensus["odds"],
                    "strength": strength,
                    "scoreline": bb.get("scoreline"),
                })
        if matches_out:
            leagues_out.append({
                "name": lg["name"],
                "code": lg.get("code"),
                "region": lg.get("region"),
                "category": LEAGUE_CATEGORY.get(lg["name"], "europe"),
                "priority": lg.get("priority", 99),
                "matches": matches_out,
                "tipped_count": sum(1 for m in matches_out if m.get("tippable")),
            })
    hot.sort(key=lambda x: (-x["bot_count"], -x["avg_conf"]))
    ranked = hot[:]  # consensus list, best-first

    def _leg(h, default_odds=2.2):
        o = float(h.get("odds") or 0)
        if o <= 1:
            o = default_odds
        return {
            "match": h.get("match"),
            "league": h.get("league"),
            "kickoff": h.get("kickoff"),
            "pick_label": h.get("pick_label"),
            "odds": h.get("odds") or o,
            "avg_conf": h.get("avg_conf"),
            "bot_count": h.get("bot_count"),
        }

    def _combined(legs):
        p = 1.0
        for leg in legs:
            o = float(leg.get("odds") or 0)
            if o <= 1:
                o = 2.2
            p *= o
        confs = [float(x.get("avg_conf") or 0) for x in legs]
        return round(p, 2), round(sum(confs) / max(1, len(confs)), 1)

    hot_picks = ranked[:1]

    # --- 1 single, 1 double, 1 treble ---
    singles, doubles, trebles = [], [], []
    if ranked:
        singles = [{**ranked[0], "stake_label": "£1 win", "kind": "single"}]

    if len(ranked) >= 2:
        a, b = ranked[0], ranked[1]
        legs = [_leg(a), _leg(b)]
        comb, avg_c = _combined(legs)
        doubles = [{
            "kind": "double",
            "legs": legs,
            "combined_odds": comb,
            "avg_conf": avg_c,
            "bot_agree": min(int(a.get("bot_count") or 0), int(b.get("bot_count") or 0)),
        }]
        double_matches = {a.get("match"), b.get("match")}
    else:
        double_matches = set()

    if len(ranked) >= 3:
        # Treble: 3 legs that do NOT include both double legs.
        # Prefer top tip + next two that aren't the double's second leg,
        # or three legs avoiding the double pair entirely when possible.
        treble_pick = None
        # Strategy: take best available 3 where not both double matches appear
        from itertools import combinations
        for combo in combinations(ranked[:12], 3):
            names = {x.get("match") for x in combo}
            if double_matches and double_matches.issubset(names):
                continue  # would reuse entire double
            treble_pick = combo
            break
        if treble_pick is None and len(ranked) >= 3:
            # fallback: top + 3rd + 4th (skip 2nd if that was double partner)
            pool = [ranked[0]] + ranked[2:5]
            if len(pool) >= 3:
                treble_pick = tuple(pool[:3])
        if treble_pick:
            legs = [_leg(x) for x in treble_pick]
            comb, avg_c = _combined(legs)
            trebles = [{
                "kind": "treble",
                "legs": legs,
                "combined_odds": comb,
                "avg_conf": avg_c,
                "bot_agree": min(int(x.get("bot_count") or 0) for x in treble_pick),
                "note": "Does not use both legs from today's double",
            }]

    multi = {
        "single": singles[0] if singles else None,
        "double": doubles[0] if doubles else None,
        "treble": trebles[0] if trebles else None,
    }

    return {
        "date": d.isoformat(),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "frozen": True,
        "leagues": leagues_out,
        "hot_picks": hot_picks,
        "singles": singles,
        "doubles": doubles,
        "trebles": trebles,
        "multi": multi,
        "meta": {
            "bots": BOT_NAMES,
            "freeze_policy": "first_write_wins",
            "note": "MatchMind (all-factor 1X2) + GoalsGuru value 1X2 (long draws / underdogs). Not betting advice.",
        },
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="today")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--weekly", action="store_true", help="Weekly provisional tips (not settled to leaderboard)")
    args = ap.parse_args()
    d = parse_date(args.date)
    out = ROOT / f"tips-{d.isoformat()}.json"
    # Only skip if already regenerated TODAY (UTC). Week-ahead tips from earlier days
    # must be overwritten so form/history is fresh — this was why stats stayed empty every day.
    if out.exists() and not args.force:
        try:
            existing = json.loads(out.read_text(encoding="utf-8"))
            n = sum(len(lg.get("matches") or []) for lg in existing.get("leagues") or [])
            gen = str(existing.get("generated_at") or "")[:10]
            today_utc = datetime.now(timezone.utc).date().isoformat()
            if n > 0 and gen == today_utc:
                print(f"SKIP: {out.name} already regenerated today ({gen}). Use --force to overwrite.")
                return
            if n > 0:
                print(f"REFRESH: {out.name} is stale (generated {gen or 'unknown'}) — rebuilding with current history")
        except Exception:
            pass

    fx_path = ROOT / f"fixtures-{d.isoformat()}.json"
    if not fx_path.exists():
        print(f"No fixtures file {fx_path} — run scrape_fixtures.py first")
        tips = {
            "date": d.isoformat(),
            "leagues": [],
            "hot_picks": [],
            "published": False,
            "note": "No fixtures scraped yet.",
        }
    else:
        fixtures = json.loads(fx_path.read_text(encoding="utf-8"))
        tips = build_tips(d, fixtures)
    if getattr(args, "weekly", False):
        tips["weekly_provisional"] = True
        tips.setdefault("meta", {})["weekly_provisional"] = True
        tips["meta"]["source"] = "weekly"
        print("Marked weekly_provisional — will not settle to leaderboard")
        tips["published"] = True

    out.write_text(json.dumps(tips, indent=2), encoding="utf-8")
    n = sum(len(lg.get("matches") or []) for lg in tips.get("leagues") or [])
    print(f"Wrote {out} matches={n} hot={len(tips.get('hot_picks') or [])}")


if __name__ == "__main__":
    main()
