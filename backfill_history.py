#!/usr/bin/env python3
"""Backfill finished results for tracked leagues into history/matches.json.

  python backfill_history.py --days 120
  python backfill_history.py --from 2026-08-01 --to 2026-12-18
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HISTORY_DIR = ROOT / "history"
MATCHES_PATH = HISTORY_DIR / "matches.json"

LEAGUES = [
    {"code": "eng.1", "name": "Premier League"},
    {"code": "eng.2", "name": "Championship"},
    {"code": "eng.3", "name": "League One"},
    {"code": "eng.4", "name": "League Two"},
    {"code": "eng.5", "name": "National League"},
    {"code": "eng.fa", "name": "FA Cup"},
    {"code": "eng.league_cup", "name": "EFL Cup"},
    {"code": "eng.trophy", "name": "EFL Trophy"},
    {"code": "sco.1", "name": "Scottish Premiership"},
    {"code": "sco.2", "name": "Scottish Championship"},
    {"code": "sco.3", "name": "Scottish League One"},
    {"code": "sco.4", "name": "Scottish League Two"},
    {"code": "sco.cis", "name": "Scottish League Cup"},
    {"code": "esp.1", "name": "La Liga"},
    {"code": "esp.2", "name": "La Liga 2"},
    {"code": "ita.1", "name": "Serie A"},
    {"code": "ita.2", "name": "Serie B"},
    {"code": "ger.1", "name": "Bundesliga"},
    {"code": "ger.2", "name": "2. Bundesliga"},
    {"code": "fra.1", "name": "Ligue 1"},
    {"code": "fra.2", "name": "Ligue 2"},
    {"code": "ned.1", "name": "Eredivisie"},
    {"code": "ned.2", "name": "Eerste Divisie"},
    {"code": "por.1", "name": "Primeira Liga"},
    {"code": "bel.1", "name": "Belgian Pro League"},
    {"code": "tur.1", "name": "Super Lig"},
    {"code": "aut.1", "name": "Austrian Bundesliga"},
    {"code": "sui.1", "name": "Swiss Super League"},
    {"code": "den.1", "name": "Danish Superliga"},
    {"code": "nor.1", "name": "Eliteserien"},
    {"code": "swe.1", "name": "Allsvenskan"},
    {"code": "uefa.champions", "name": "Champions League"},
    {"code": "uefa.europa", "name": "Europa League"},
    {"code": "uefa.europa.conf", "name": "Conference League"},
]

UA = {"User-Agent": "Mozilla/5.0 (compatible; DavaisgayHistory/1.0)", "Accept": "application/json"}


def fetch_json(url: str) -> dict:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=45) as resp:
        return json.loads(resp.read().decode("utf-8", "ignore"))


def parse_event(ev: dict, meta: dict) -> dict | None:
    try:
        st = (ev.get("status") or {}).get("type") or {}
        if not st.get("completed"):
            return None
        comps = (ev.get("competitions") or [{}])[0]
        competitors = comps.get("competitors") or []
        home = next((c for c in competitors if c.get("homeAway") == "home"), None)
        away = next((c for c in competitors if c.get("homeAway") == "away"), None)
        if not home or not away:
            return None
        hs, ags = home.get("score"), away.get("score")
        if hs is None or ags is None:
            return None
        hs, ags = int(hs), int(ags)
        outcome = "home" if hs > ags else ("away" if hs < ags else "draw")
        date_str = (ev.get("date") or "")[:10]
        hn = (home.get("team") or {}).get("displayName") or ""
        an = (away.get("team") or {}).get("displayName") or ""
        eid = str(ev.get("id") or f"{meta['code']}:{date_str}:{hn}:{an}")
        return {
            "id": eid,
            "date": date_str,
            "league": meta["name"],
            "league_code": meta["code"],
            "home_name": hn,
            "away_name": an,
            "home_id": str((home.get("team") or {}).get("id") or ""),
            "away_id": str((away.get("team") or {}).get("id") or ""),
            "home_score": hs,
            "away_score": ags,
            "ft": f"{hs}-{ags}",
            "outcome": outcome,
            "source": "espn_backfill",
        }
    except Exception:
        return None


def load_matches() -> list:
    for path in (MATCHES_PATH, ROOT / "matches.json"):
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else list(data.get("matches") or [])
    return []


def save_matches(rows: list) -> None:
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    text = json.dumps(rows, ensure_ascii=False)
    MATCHES_PATH.write_text(text, encoding="utf-8")
    (ROOT / "matches.json").write_text(text, encoding="utf-8")


def scrape_day(d: date) -> list:
    compact = d.strftime("%Y%m%d")
    out = []
    for meta in LEAGUES:
        url = (
            f"https://site.api.espn.com/apis/site/v2/sports/soccer/"
            f"{meta['code']}/scoreboard?dates={compact}"
        )
        try:
            data = fetch_json(url)
        except Exception as e:
            print(f"  skip {meta['code']} {d}: {e}", file=sys.stderr)
            time.sleep(0.08)
            continue
        for ev in data.get("events") or []:
            m = parse_event(ev, meta)
            if m:
                out.append(m)
        time.sleep(0.08)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=100)
    ap.add_argument("--from", dest="date_from", default=None)
    ap.add_argument("--to", dest="date_to", default=None)
    args = ap.parse_args()

    if args.date_from and args.date_to:
        d0 = date.fromisoformat(args.date_from)
        d1 = date.fromisoformat(args.date_to)
    else:
        d1 = date.today() - timedelta(days=1)
        d0 = d1 - timedelta(days=max(1, args.days) - 1)

    existing = load_matches()
    by_id = {str(m.get("id")): m for m in existing if m.get("id")}
    before = len(by_id)
    print(f"Existing: {before}. Backfill {d0} → {d1}")
    d = d0
    added = 0
    while d <= d1:
        rows = scrape_day(d)
        for m in rows:
            mid = str(m["id"])
            if mid not in by_id:
                added += 1
            by_id[mid] = m
        if rows:
            print(f"  {d}: {len(rows)} results (unique added so far {added})")
        d += timedelta(days=1)

    merged = sorted(by_id.values(), key=lambda m: (m.get("date") or "", m.get("id") or ""))
    save_matches(merged)
    print(f"Wrote {MATCHES_PATH} total={len(merged)} new_ids={added}")


if __name__ == "__main__":
    main()
