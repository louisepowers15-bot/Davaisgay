#!/usr/bin/env python3
"""
Scrape today's (or given date) football fixtures from ESPN public scoreboard API.
UK leagues + cups, top European leagues, and major UEFA cups.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-GB,en;q=0.9",
    "Referer": "https://www.espn.com/soccer/",
}

# ESPN league codes we care about (UK + top Europe + cups)
LEAGUES = [
    # England
    {"code": "eng.1", "name": "Premier League", "region": "UK", "priority": 1},
    {"code": "eng.2", "name": "Championship", "region": "UK", "priority": 2},
    {"code": "eng.3", "name": "League One", "region": "UK", "priority": 3},
    {"code": "eng.4", "name": "League Two", "region": "UK", "priority": 4},
    {"code": "eng.5", "name": "National League", "region": "UK", "priority": 5},
    {"code": "eng.fa", "name": "FA Cup", "region": "UK", "priority": 6},
    {"code": "eng.league_cup", "name": "EFL Cup", "region": "UK", "priority": 7},
    {"code": "eng.trophy", "name": "EFL Trophy", "region": "UK", "priority": 8},
    # Scotland / Ireland
    {"code": "sco.1", "name": "Scottish Premiership", "region": "UK", "priority": 9},
    {"code": "sco.2", "name": "Scottish Championship", "region": "UK", "priority": 10},
    {"code": "sco.3", "name": "Scottish League One", "region": "UK", "priority": 11},
    {"code": "sco.4", "name": "Scottish League Two", "region": "UK", "priority": 12},
    {"code": "sco.cup", "name": "Scottish Cup", "region": "UK", "priority": 13},
    {"code": "sco.cis", "name": "Scottish League Cup", "region": "UK", "priority": 14},
    {"code": "irl.1", "name": "League of Ireland Premier", "region": "UK", "priority": 15},
    # UEFA
    {"code": "uefa.champions", "name": "Champions League", "region": "Europe", "priority": 16},
    {"code": "uefa.europa", "name": "Europa League", "region": "Europe", "priority": 17},
    {"code": "uefa.europa.conf", "name": "Conference League", "region": "Europe", "priority": 18},
    # Big five + 2nd tiers
    {"code": "esp.1", "name": "La Liga", "region": "Europe", "priority": 20},
    {"code": "esp.2", "name": "La Liga 2", "region": "Europe", "priority": 21},
    {"code": "ita.1", "name": "Serie A", "region": "Europe", "priority": 22},
    {"code": "ita.2", "name": "Serie B", "region": "Europe", "priority": 23},
    {"code": "ger.1", "name": "Bundesliga", "region": "Europe", "priority": 24},
    {"code": "ger.2", "name": "2. Bundesliga", "region": "Europe", "priority": 25},
    {"code": "fra.1", "name": "Ligue 1", "region": "Europe", "priority": 26},
    {"code": "fra.2", "name": "Ligue 2", "region": "Europe", "priority": 27},
    {"code": "ned.1", "name": "Eredivisie", "region": "Europe", "priority": 28},
    {"code": "por.1", "name": "Primeira Liga", "region": "Europe", "priority": 29},
    {"code": "bel.1", "name": "Belgian Pro League", "region": "Europe", "priority": 30},
    {"code": "tur.1", "name": "Super Lig", "region": "Europe", "priority": 31},
    {"code": "aut.1", "name": "Austrian Bundesliga", "region": "Europe", "priority": 32},
    {"code": "gre.1", "name": "Super League Greece", "region": "Europe", "priority": 33},
    {"code": "den.1", "name": "Danish Superliga", "region": "Europe", "priority": 34},
    {"code": "nor.1", "name": "Eliteserien", "region": "Europe", "priority": 35},
    {"code": "swe.1", "name": "Allsvenskan", "region": "Europe", "priority": 36},
    {"code": "sui.1", "name": "Swiss Super League", "region": "Europe", "priority": 37},
    {"code": "rus.1", "name": "Russian Premier League", "region": "Europe", "priority": 38},
]


def parse_date(arg: str) -> date:
    if arg.lower() == "today":
        return date.today()
    if arg.lower() == "tomorrow":
        return date.today() + timedelta(days=1)
    if arg.lower() == "yesterday":
        return date.today() - timedelta(days=1)
    return datetime.strptime(arg, "%Y-%m-%d").date()


def fetch_json(url: str) -> dict:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8", "ignore"))



def american_to_decimal(ml) -> float | None:
    """ESPN soccer 1X2 is usually American moneyline. Convert to decimal."""
    if ml is None:
        return None
    if isinstance(ml, dict):
        ml = ml.get("decimal") or ml.get("moneyLine") or ml.get("value") or ml.get("odds")
    try:
        v = float(str(ml).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    # Already looks like decimal odds (UK/EU style)
    if 1.01 <= v <= 50 and abs(v - int(v)) > 1e-9:
        return round(v, 2)
    if 1.01 <= v <= 50 and v == int(v) and v <= 20:
        # Ambiguous integer: treat as decimal only if small (2, 3, 4)
        # American +200/+300 is common; +3 would be nonsense ML
        pass
    # American moneyline
    if v >= 100:
        return round(1.0 + v / 100.0, 2)   # +150 → 2.50
    if v <= -100:
        return round(1.0 + 100.0 / abs(v), 2)  # -200 → 1.50
    # +50 to +99 rare; -99 to -1 invalid-ish
    if v > 0:
        return round(1.0 + v / 100.0, 2)
    if v < 0:
        return round(1.0 + 100.0 / abs(v), 2)
    return None


def parse_espn_odds(odds_list) -> dict | None:
    """Extract 1X2 + Over/Under decimal odds from ESPN scoreboard/summary odds."""
    if not odds_list:
        return None
    if isinstance(odds_list, dict):
        odds_list = [odds_list]

    best = {"home": None, "draw": None, "away": None, "raw": None, "source": "espn"}

    def _dec_american(x):
        if x is None:
            return None
        try:
            v = float(str(x).replace("+", "").strip())
        except (TypeError, ValueError):
            return None
        # American
        if v <= -100 or v >= 100:
            return american_to_decimal(v)
        if v > 1.01 and v < 50:
            return round(v, 2)
        # American under 100 like -105 already handled; +130 is 130
        if v <= -100 or v >= 100:
            return american_to_decimal(v)
        if abs(v) >= 100:
            return american_to_decimal(v)
        # small american like -105: abs >= 100 fails for -105? -105 <= -100 is True
        return american_to_decimal(v) if abs(v) >= 100 or v <= -100 else (round(v, 2) if v > 1.01 else None)

    for od in odds_list:
        if not isinstance(od, dict):
            continue
        details = od.get("details") or ""
        home_odds = od.get("homeTeamOdds") if isinstance(od.get("homeTeamOdds"), dict) else {}
        away_odds = od.get("awayTeamOdds") if isinstance(od.get("awayTeamOdds"), dict) else {}
        draw_odds = od.get("drawOdds") if isinstance(od.get("drawOdds"), dict) else {}

        h = home_odds.get("moneyLine", home_odds.get("odds"))
        a = away_odds.get("moneyLine", away_odds.get("odds"))
        dr = draw_odds.get("moneyLine", draw_odds.get("odds"))
        hd, ad, dd = american_to_decimal(h), american_to_decimal(a), american_to_decimal(dr)
        if best["home"] is None and hd is not None:
            best["home"] = hd
        if best["away"] is None and ad is not None:
            best["away"] = ad
        if best["draw"] is None and dd is not None:
            best["draw"] = dd
        if details and not best.get("raw"):
            best["raw"] = details

        ou_line = od.get("overUnder")
        over_px = od.get("overOdds")
        under_px = od.get("underOdds")
        total = od.get("total") if isinstance(od.get("total"), dict) else {}
        if total:
            over_block = total.get("over") or {}
            under_block = total.get("under") or {}
            over_c = over_block.get("close") or over_block.get("open") or {}
            under_c = under_block.get("close") or under_block.get("open") or {}
            if isinstance(over_c, dict) and over_c.get("odds") is not None:
                over_px = over_c.get("odds")
            if isinstance(under_c, dict) and under_c.get("odds") is not None:
                under_px = under_c.get("odds")
            for side in (over_c, under_c):
                if not isinstance(side, dict):
                    continue
                ln = str(side.get("line") or "")
                mline = re.search(r"([0-9]+\.?[0-9]*)", ln)
                if mline and ou_line is None:
                    try:
                        ou_line = float(mline.group(1))
                    except ValueError:
                        pass
        try:
            ou_line = float(ou_line) if ou_line is not None else None
        except (TypeError, ValueError):
            ou_line = None

        over_dec = american_to_decimal(over_px) if over_px is not None else None
        under_dec = american_to_decimal(under_px) if under_px is not None else None
        if over_dec is None and over_px is not None:
            try:
                v = float(str(over_px).replace("+", ""))
                if v <= -100 or v >= 100:
                    over_dec = american_to_decimal(v)
                elif 1.01 < v < 50:
                    over_dec = round(v, 2)
                else:
                    over_dec = american_to_decimal(v)
            except (TypeError, ValueError):
                pass
        if under_dec is None and under_px is not None:
            try:
                v = float(str(under_px).replace("+", ""))
                if v <= -100 or v >= 100:
                    under_dec = american_to_decimal(v)
                elif 1.01 < v < 50:
                    under_dec = round(v, 2)
                else:
                    under_dec = american_to_decimal(v)
            except (TypeError, ValueError):
                pass

        if ou_line is not None and best.get("ou_line") is None:
            best["ou_line"] = ou_line
            best["over_under"] = ou_line
        if over_dec is not None and best.get("over") is None:
            best["over"] = over_dec
            if ou_line is not None and abs(ou_line - 2.5) < 0.06:
                best["over_2.5"] = over_dec
            elif ou_line is None:
                best["over_2.5"] = over_dec  # assume 2.5 if line missing but totals present
        if under_dec is not None and best.get("under") is None:
            best["under"] = under_dec
            if ou_line is not None and abs(ou_line - 2.5) < 0.06:
                best["under_2.5"] = under_dec
            elif ou_line is None:
                best["under_2.5"] = under_dec

    if best.get("home") is None and best.get("away") is None and best.get("over") is None and best.get("under") is None:
        return None
    return best


def enrich_odds_from_summary(league_code: str, event_id: str, odds: dict | None, home_abbr: str = "", away_abbr: str = "") -> dict | None:
    """Scoreboard often only has draw + details; summary pickcenter has full 1X2."""
    need_1x2 = odds is None or odds.get("home") is None or odds.get("away") is None
    need_ou = odds is None or (
        odds.get("over_2.5") is None and odds.get("over") is None
        and odds.get("under_2.5") is None and odds.get("under") is None
    )
    if not event_id:
        return odds
    # Always fetch summary when totals missing (scoreboard often has 1X2 but not O/U detail)
    if not need_1x2 and not need_ou:
        return odds
    url = (
        f"https://site.api.espn.com/apis/site/v2/sports/soccer/"
        f"{league_code}/summary?event={event_id}"
    )
    try:
        data = fetch_json(url)
    except Exception as e:
        print(f"  summary odds fail {event_id}: {e}", flush=True)
        return assign_from_details(odds, home_abbr, away_abbr)
    pc = data.get("pickcenter") or data.get("odds") or []
    parsed = parse_espn_odds(pc if isinstance(pc, list) else [pc])
    if not parsed:
        return assign_from_details(odds, home_abbr, away_abbr)
    if odds is None:
        odds = {}
    for k in ("home", "draw", "away", "over", "under", "over_2.5", "under_2.5", "ou_line", "over_under"):
        if odds.get(k) is None and parsed.get(k) is not None:
            odds[k] = parsed[k]
    if not odds.get("raw") and parsed.get("raw"):
        odds["raw"] = parsed["raw"]
    odds["source"] = "espn-summary"
    return assign_from_details(odds, home_abbr, away_abbr)


def assign_from_details(odds: dict | None, home_abbr: str, away_abbr: str) -> dict | None:
    """Map details like 'RMA -235' onto home/away using team abbreviations."""
    if not odds:
        return odds
    if odds.get("home") is not None and odds.get("away") is not None:
        return odds
    raw = str(odds.get("raw") or "")
    m = re.search(r"([A-Za-z]{2,4})\s*([+-]?\d+)", raw)
    if not m:
        return odds
    abr = m.group(1).upper()
    ml = american_to_decimal(m.group(2))
    if ml is None:
        return odds
    ha = (home_abbr or "").upper()
    aa = (away_abbr or "").upper()
    if abr == aa or (aa and abr in aa) or (aa and aa in abr):
        odds["away"] = odds.get("away") or ml
    elif abr == ha or (ha and abr in ha) or (ha and ha in abr):
        odds["home"] = odds.get("home") or ml
    elif odds.get("away") is None and odds.get("home") is None:
        # Favourite only in details — if negative ML, still unknown side; leave
        pass
    return odds



def parse_event(ev: dict, league_meta: dict) -> dict | None:
    comps = ev.get("competitions") or []
    if not comps:
        return None
    c0 = comps[0]
    teams = c0.get("competitors") or []
    home = away = None
    for t in teams:
        side = (t.get("homeAway") or "").lower()
        team = t.get("team") or {}
        rec = t.get("records") or []
        record = ""
        if rec:
            record = rec[0].get("summary") or ""
        form = t.get("form") or ""  # sometimes present
        entry = {
            "name": team.get("displayName") or team.get("name") or "Unknown",
            "short": team.get("abbreviation") or "",
            "id": str(team.get("id") or ""),
            "record": record,
            "form": form,
            "score": t.get("score"),
            "winner": bool(t.get("winner")),
        }
        if side == "home":
            home = entry
        elif side == "away":
            away = entry
    if not home or not away:
        return None

    status = (c0.get("status") or {}).get("type") or {}
    state = status.get("state") or status.get("name") or "pre"  # pre / in / post
    kick = None
    # date in event
    date_str = ev.get("date") or c0.get("date") or ""
    try:
        # 2026-11-26T20:00Z
        if date_str:
            kick_dt = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
            kick = kick_dt.strftime("%H:%M")
    except Exception:
        kick = ""

    venue = ((c0.get("venue") or {}).get("fullName")) or ""
    odds = parse_espn_odds(ev.get("odds") or c0.get("odds") or [])

    return {
        "id": str(ev.get("id") or c0.get("id") or ""),
        "league": league_meta["name"],
        "league_code": league_meta["code"],
        "region": league_meta["region"],
        "priority": league_meta["priority"],
        "kickoff": kick or "",
        "kickoff_iso": date_str,
        "status": state,
        "venue": venue,
        "home": home,
        "away": away,
        "odds": odds,
        "name": f"{home['name']} vs {away['name']}",
    }


def scrape_day(d: date) -> dict:
    date_compact = d.strftime("%Y%m%d")
    leagues_out = []
    all_matches = []
    for meta in LEAGUES:
        url = (
            f"https://site.api.espn.com/apis/site/v2/sports/soccer/"
            f"{meta['code']}/scoreboard?dates={date_compact}"
        )
        try:
            data = fetch_json(url)
        except Exception as e:
            print(f"  skip {meta['code']}: {e}", file=sys.stderr)
            time.sleep(0.2)
            continue
        events = data.get("events") or []
        matches = []
        for ev in events:
            m = parse_event(ev, meta)
            if m:
                try:
                    m["odds"] = enrich_odds_from_summary(
                        meta["code"],
                        m.get("id") or "",
                        m.get("odds"),
                        (m.get("home") or {}).get("short") or "",
                        (m.get("away") or {}).get("short") or "",
                    )
                except Exception as e:
                    print(f"  odds enrich {m.get('id')}: {e}", flush=True)
                matches.append(m)
                all_matches.append(m)
        if matches:
            matches.sort(key=lambda x: x.get("kickoff") or "99:99")
            leagues_out.append({
                "name": meta["name"],
                "code": meta["code"],
                "region": meta["region"],
                "priority": meta["priority"],
                "matches": matches,
            })
            print(f"  {meta['name']}: {len(matches)} matches")
        time.sleep(0.15)


    # NOTE: Do NOT dump ESPN "all" scoreboard into our leagues.
    # Empty league names used to match Premier League because "" in "premier league" is True.
    # Only per-league scoreboard codes above are trusted.


    leagues_out.sort(key=lambda x: x["priority"])
    return {
        "date": d.isoformat(),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "espn_scoreboard",
        "leagues": leagues_out,
        "match_count": len(all_matches),
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--date", default="today")
    args = p.parse_args()
    d = parse_date(args.date)
    print(f"Scraping fixtures for {d.isoformat()}")
    data = scrape_day(d)
    out = ROOT / f"fixtures-{d.isoformat()}.json"
    out.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(f"Wrote {out} leagues={len(data['leagues'])} matches={data['match_count']}")


if __name__ == "__main__":
    main()
