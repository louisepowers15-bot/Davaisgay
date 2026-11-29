#!/usr/bin/env python3
"""Scrape next ~21 days of domestic cups + UEFA into upcoming-cups.json."""
from __future__ import annotations
import json, urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
H = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
BASE = "https://site.api.espn.com/apis/site/v2/sports/soccer"

CUPS = [
    {"code": "eng.fa", "name": "FA Cup", "region": "UK", "group": "UK"},
    {"code": "eng.league_cup", "name": "EFL Cup", "region": "UK", "group": "UK"},
    {"code": "eng.trophy", "name": "EFL Trophy", "region": "UK", "group": "UK"},
    {"code": "sco.cis", "name": "Scottish League Cup", "region": "UK", "group": "UK"},
    {"code": "esp.copa_del_rey", "name": "Copa del Rey", "region": "Europe", "group": "Europe"},
    {"code": "ita.coppa_italia", "name": "Coppa Italia", "region": "Europe", "group": "Europe"},
    {"code": "ger.dfb_pokal", "name": "DFB-Pokal", "region": "Europe", "group": "Europe"},
    {"code": "fra.coupe_de_france", "name": "Coupe de France", "region": "Europe", "group": "Europe"},
]
UEFA = [
    {"code": "uefa.champions", "name": "Champions League", "region": "Europe", "group": "UEFA"},
    {"code": "uefa.europa", "name": "Europa League", "region": "Europe", "group": "UEFA"},
    {"code": "uefa.europa.conf", "name": "Conference League", "region": "Europe", "group": "UEFA"},
]
ALL = CUPS + UEFA


def fetch_day(code: str, d: date) -> list:
    url = f"{BASE}/{code}/scoreboard?dates={d.strftime('%Y%m%d')}"
    try:
        req = urllib.request.Request(url, headers=H)
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode())
    except Exception:
        return []
    out = []
    for ev in data.get("events") or []:
        c0 = (ev.get("competitions") or [{}])[0]
        comps = c0.get("competitors") or []
        home = next((x for x in comps if x.get("homeAway") == "home"), {})
        away = next((x for x in comps if x.get("homeAway") == "away"), {})
        hn = ((home.get("team") or {}).get("displayName") or "?").strip()
        an = ((away.get("team") or {}).get("displayName") or "?").strip()
        status = ((c0.get("status") or {}).get("type") or {}).get("name") or ""
        kick, iso = "", c0.get("date") or ev.get("date") or ""
        try:
            if iso:
                dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
                kick = dt.strftime("%H:%M")
        except Exception:
            pass
        out.append({
            "id": str(ev.get("id") or ""),
            "date": d.isoformat(),
            "kickoff": kick,
            "kickoff_iso": iso,
            "status": status,
            "home": {"name": hn},
            "away": {"name": an},
            "name": f"{hn} vs {an}",
            "venue": ((c0.get("venue") or {}).get("fullName") or ""),
        })
    return out


def main():
    start = date.today()
    days = 21
    by_comp = {}
    for meta in ALL:
        matches = []
        for i in range(days):
            d = start + timedelta(days=i)
            for m in fetch_day(meta["code"], d):
                m.update({"league": meta["name"], "league_code": meta["code"],
                          "region": meta["region"], "group": meta["group"]})
                matches.append(m)
        by_comp[meta["name"]] = {**meta, "matches": matches, "count": len(matches)}
        print(f"{meta['name']}: {len(matches)}")
    out = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "from": start.isoformat(),
        "to": (start + timedelta(days=days - 1)).isoformat(),
        "competitions": by_comp,
        "cups": [by_comp[m["name"]] for m in CUPS],
        "uefa": [by_comp[m["name"]] for m in UEFA],
    }
    path = ROOT / "upcoming-cups.json"
    path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print("Wrote", path)


if __name__ == "__main__":
    main()
