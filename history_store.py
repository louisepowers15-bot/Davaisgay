#!/usr/bin/env python3
"""
Football match history from settled results.

Each finished match is stored once. Used for:
  - last 5 overall / home / away form with opponents + scorelines
  - simple strength-of-schedule tags (opponent win-rate in our store)
  - unbeaten home/away/overall flags

Optional: FOOTBALL_DATA_TOKEN env for football-data.org standings
(top/bottom half tags when available).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import urllib.request
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HISTORY_DIR = ROOT / "history"
HISTORY_DIR.mkdir(exist_ok=True)
MATCHES_PATH = HISTORY_DIR / "matches.json"
INDEX_PATH = HISTORY_DIR / "index.json"

# football-data.org competition codes we care about (free tier)
FD_COMPS = {
    "Premier League": "PL",
    "Championship": "ELC",
    "La Liga": "PD",
    "Serie A": "SA",
    "Bundesliga": "BL1",
    "Ligue 1": "FL1",
    "Eredivisie": "DED",
    "Primeira Liga": "PPL",
    "Champions League": "CL",
}


# Common short names from football-data.co.uk → expand before norm
ALIASES = {

# --- England ---
"manchester united": "man united",
"man utd": "man united",
"manchester utd": "man united",
"man united": "man united",
"manchester city": "man city",
"man city": "man city",
"tottenham hotspur": "tottenham",
"spurs": "tottenham",
"tottenham": "tottenham",
"nottingham forest": "nottm forest",
"nottm forest": "nottm forest",
"notts forest": "nottm forest",
"wolverhampton wanderers": "wolves",
"wolverhampton": "wolves",
"wolves": "wolves",
"brighton and hove albion": "brighton",
"brighton & hove albion": "brighton",
"brighton": "brighton",
"west ham united": "west ham",
"west ham": "west ham",
"newcastle united": "newcastle",
"newcastle": "newcastle",
"leicester city": "leicester",
"leicester": "leicester",
"leeds united": "leeds",
"leeds": "leeds",
"southampton": "southampton",
"ipswich town": "ipswich",
"ipswich": "ipswich",
"coventry city": "coventry",
"coventry": "coventry",
"birmingham city": "birmingham",
"birmingham": "birmingham",
"blackburn rovers": "blackburn",
"blackburn": "blackburn",
"bristol city": "bristol city",
"bristol rovers": "bristol rovers",
"burnley": "burnley",
"cardiff city": "cardiff",
"cardiff": "cardiff",
"derby county": "derby",
"derby": "derby",
"hull city": "hull",
"hull": "hull",
"middlesbrough": "middlesbrough",
"millwall": "millwall",
"norwich city": "norwich",
"norwich": "norwich",
"oxford united": "oxford",
"oxford": "oxford",
"plymouth argyle": "plymouth",
"plymouth": "plymouth",
"portsmouth": "portsmouth",
"preston north end": "preston",
"preston": "preston",
"queens park rangers": "qpr",
"qpr": "qpr",
"sheffield united": "sheffield united",
"sheffield utd": "sheffield united",
"sheffield wednesday": "sheffield weds",
"sheffield weds": "sheffield weds",
"stoke city": "stoke",
"stoke": "stoke",
"sunderland": "sunderland",
"swansea city": "swansea",
"swansea": "swansea",
"watford": "watford",
"west bromwich albion": "west brom",
"west brom": "west brom",
"wrexham": "wrexham",
# League One / Two / National
"bolton wanderers": "bolton",
"bolton": "bolton",
"barnsley": "barnsley",
"blackpool": "blackpool",
"burton albion": "burton",
"burton": "burton",
"cambridge united": "cambridge",
"cambridge": "cambridge",
"charlton athletic": "charlton",
"charlton": "charlton",
"exeter city": "exeter",
"exeter": "exeter",
"huddersfield town": "huddersfield",
"huddersfield": "huddersfield",
"leyton orient": "orient",
"orient": "orient",
"lincoln city": "lincoln",
"lincoln": "lincoln",
"northampton town": "northampton",
"northampton": "northampton",
"peterborough united": "peterboro",
"peterborough": "peterboro",
"peterboro": "peterboro",
"reading": "reading",
"rotherham united": "rotherham",
"rotherham": "rotherham",
"shrewsbury town": "shrewsbury",
"shrewsbury": "shrewsbury",
"stevenage": "stevenage",
"stockport county": "stockport",
"stockport": "stockport",
"wigan athletic": "wigan",
"wigan": "wigan",
"wrexham": "wrexham",
"wycombe wanderers": "wycombe",
"wycombe": "wycombe",
"afc wimbledon": "wimbledon",
"wimbledon": "wimbledon",
"accrington stanley": "accrington",
"accrington": "accrington",
"bradford city": "bradford",
"bradford": "bradford",
"bristol rovers": "bristol rovers",
"carlisle united": "carlisle",
"carlisle": "carlisle",
"cheltenham town": "cheltenham",
"cheltenham": "cheltenham",
"colchester united": "colchester",
"colchester": "colchester",
"crawley town": "crawley",
"crawley": "crawley",
"crewe alexandra": "crewe",
"crewe": "crewe",
"doncaster rovers": "doncaster",
"doncaster": "doncaster",
"fleetwood town": "fleetwood",
"fleetwood": "fleetwood",
"gillingham": "gillingham",
"grimsby town": "grimsby",
"grimsby": "grimsby",
"harrogate town": "harrogate",
"harrogate": "harrogate",
"milton keynes dons": "mk dons",
"mk dons": "mk dons",
"morecambe": "morecambe",
"newport county": "newport county",
"notts county": "notts county",
"port vale": "port vale",
"salford city": "salford",
"salford": "salford",
"swindon town": "swindon",
"swindon": "swindon",
"tranmere rovers": "tranmere",
"tranmere": "tranmere",
"walsall": "walsall",
"bradford": "bradford",
"barnet": "barnet",
"aldershot town": "aldershot",
"aldershot": "aldershot",
"altrincham": "altrincham",
"boreham wood": "boreham wood",
"bromley": "bromley",
"chesterfield": "chesterfield",
"dag & red": "dag and red",
"dagenham and redbridge": "dag and red",
"dagenham & redbridge": "dag and red",
"eastleigh": "eastleigh",
"ebbsfleet united": "ebbsfleet",
"ebbsfleet": "ebbsfleet",
"forest green rovers": "forest green",
"forest green": "forest green",
"fc halifax town": "halifax",
"halifax": "halifax",
"gateshead": "gateshead",
"hartlepool united": "hartlepool",
"hartlepool": "hartlepool",
"maidenhead united": "maidenhead",
"maidenhead": "maidenhead",
"oldham athletic": "oldham",
"oldham": "oldham",
"rochdale": "rochdale",
"solihull moors": "solihull",
"solihull": "solihull",
"southend united": "southend",
"southend": "southend",
"wealdstone": "wealdstone",
"yeovil town": "yeovil",
"yeovil": "yeovil",
"york city": "york",
"york": "york",
"scunthorpe united": "scunthorpe",
"scunthorpe": "scunthorpe",
"tamworth": "tamworth",
"braintree town": "braintree",
"braintree": "braintree",
"boston united": "boston",
"boston": "boston",
"fylde": "fylde",
"afc fylde": "fylde",
# Scotland
"celtic": "celtic",
"rangers": "rangers",
"aberdeen": "aberdeen",
"hearts": "hearts",
"heart of midlothian": "hearts",
"hibernian": "hibernian",
"hibs": "hibernian",
"kilmarnock": "kilmarnock",
"motherwell": "motherwell",
"st mirren": "st mirren",
"dundee": "dundee",
"dundee united": "dundee united",
"ross county": "ross county",
"st johnstone": "st johnstone",
"livingston": "livingston",
"partick thistle": "partick",
"partick": "partick",
"raith rovers": "raith",
"raith": "raith",
"dunfermline athletic": "dunfermline",
"dunfermline": "dunfermline",
"ayr united": "ayr",
"ayr": "ayr",
"greenock morton": "morton",
"morton": "morton",
"queens park": "queen of south",  # careful - skip bad maps
# Spain
"atletico madrid": "ath madrid",
"atlético madrid": "ath madrid",
"ath madrid": "ath madrid",
"athletic club": "ath bilbao",
"athletic bilbao": "ath bilbao",
"ath bilbao": "ath bilbao",
"real sociedad": "sociedad",
"sociedad": "sociedad",
"real betis": "betis",
"betis": "betis",
"celta vigo": "celta",
"rc celta": "celta",
"celta": "celta",
"espanyol": "espanol",
"rcd espanyol": "espanol",
"espanol": "espanol",
"rayo vallecano": "vallecano",
"vallecano": "vallecano",
"deportivo alaves": "alaves",
"alaves": "alaves",
"alavés": "alaves",
"villarreal": "villarreal",
"villarreal cf": "villarreal",
"sevilla": "sevilla",
"sevilla fc": "sevilla",
"valencia": "valencia",
"valencia cf": "valencia",
"getafe": "getafe",
"getafe cf": "getafe",
"osasuna": "osasuna",
"ca osasuna": "osasuna",
"girona": "girona",
"girona fc": "girona",
"mallorca": "mallorca",
"rcd mallorca": "mallorca",
"las palmas": "las palmas",
"ud las palmas": "las palmas",
"leganes": "leganes",
"cd leganes": "leganes",
"real oviedo": "oviedo",
"oviedo": "oviedo",
"elche": "elche",
"elche cf": "elche",
"levante": "levante",
"levante ud": "levante",
"real madrid": "real madrid",
"barcelona": "barcelona",
"fc barcelona": "barcelona",
# Italy
"internazionale": "inter",
"inter milan": "inter",
"inter": "inter",
"ac milan": "milan",
"milan": "milan",
"as roma": "roma",
"roma": "roma",
"ss lazio": "lazio",
"lazio": "lazio",
"juventus": "juventus",
"ssc napoli": "napoli",
"napoli": "napoli",
"atalanta": "atalanta",
"fiorentina": "fiorentina",
"torino": "torino",
"bologna": "bologna",
"genoa": "genoa",
"cagliari": "cagliari",
"udinese": "udinese",
"verona": "verona",
"hellas verona": "verona",
"lecce": "lecce",
"empoli": "empoli",
"monza": "monza",
"como": "como",
"parma": "parma",
"venezia": "venezia",
# Germany
"bayern munich": "bayern munich",
"bayern munchen": "bayern munich",
"fc bayern munchen": "bayern munich",
"borussia dortmund": "dortmund",
"dortmund": "dortmund",
"bayer leverkusen": "leverkusen",
"leverkusen": "leverkusen",
"rb leipzig": "rb leipzig",
"eintracht frankfurt": "ein frankfurt",
"frankfurt": "ein frankfurt",
"borussia monchengladbach": "m'gladbach",
"monchengladbach": "m'gladbach",
"m'gladbach": "m'gladbach",
"wolfsburg": "wolfsburg",
"vfl wolfsburg": "wolfsburg",
"hoffenheim": "hoffenheim",
"tsg hoffenheim": "hoffenheim",
"stuttgart": "stuttgart",
"vfb stuttgart": "stuttgart",
"sc freiburg": "freiburg",
"freiburg": "freiburg",
"fc augsburg": "augsburg",
"augsburg": "augsburg",
"mainz": "mainz",
"mainz 05": "mainz",
"1 fc union berlin": "union berlin",
"union berlin": "union berlin",
"werder bremen": "werder bremen",
"fc koln": "fc koln",
"1 fc koln": "fc koln",
"cologne": "fc koln",
"hamburg sv": "hamburg",
"hamburger sv": "hamburg",
"hamburg": "hamburg",
"heidenheim": "heidenheim",
"st pauli": "st pauli",
"fc st pauli": "st pauli",
# France
"paris saint germain": "paris sg",
"paris saint-germain": "paris sg",
"psg": "paris sg",
"paris sg": "paris sg",
"olympique marseille": "marseille",
"marseille": "marseille",
"olympique lyonnais": "lyon",
"lyon": "lyon",
"as monaco": "monaco",
"monaco": "monaco",
"lille": "lille",
"losc lille": "lille",
"nice": "nice",
"ogc nice": "nice",
"rennes": "rennes",
"stade rennais": "rennes",
"strasbourg": "strasbourg",
"lens": "lens",
"rc lens": "lens",
"nantes": "nantes",
"fc nantes": "nantes",
"toulouse": "toulouse",
"brest": "brest",
"stade brestois": "brest",
"reims": "reims",
"montpellier": "montpellier",
"auxerre": "auxerre",
"aj auxerre": "auxerre",
"angers": "angers",
"le havre": "le havre",
"le havre ac": "le havre",
# Netherlands
"ajax amsterdam": "ajax",
"ajax": "ajax",
"psv eindhoven": "psv eindhoven",
"psv": "psv eindhoven",
"feyenoord rotterdam": "feyenoord",
"feyenoord": "feyenoord",
"az alkmaar": "az alkmaar",
"az": "az alkmaar",
"fc twente": "twente",
"twente": "twente",
"fc utrecht": "utrecht",
"utrecht": "utrecht",
"fc groningen": "groningen",
"groningen": "groningen",
"go ahead eagles": "go ahead eagles",
"heerenveen": "heerenveen",
"sc heerenveen": "heerenveen",
"nec nijmegen": "nijmegen",
"nijmegen": "nijmegen",
"sparta rotterdam": "sparta rotterdam",
"fortuna sittard": "fortuna sittard",
"pec zwolle": "zwolle",
"zwolle": "zwolle",
"heracles almelo": "heracles",
"heracles": "heracles",
"willem ii": "willem ii",
"excelsior": "excelsior",
"telstar": "telstar",
# Portugal
"benfica": "benfica",
"sl benfica": "benfica",
"porto": "porto",
"fc porto": "porto",
"sporting cp": "sp lisbon",
"sporting lisbon": "sp lisbon",
"sp lisbon": "sp lisbon",
"braga": "sp braga",
"sc braga": "sp braga",
"sp braga": "sp braga",
"vitoria guimaraes": "guimaraes",
"vitoria de guimaraes": "guimaraes",
"guimaraes": "guimaraes",
# Belgium
"club brugge": "club brugge",
"club brugge kv": "club brugge",
"anderlecht": "anderlecht",
"rsc anderlecht": "anderlecht",
"genk": "genk",
"krc genk": "genk",
"gent": "gent",
"kaa gent": "gent",
"union st gilloise": "st gilloise",
"union saint-gilloise": "st gilloise",
"st gilloise": "st gilloise",
# Turkey
"galatasaray": "galatasaray",
"fenerbahce": "fenerbahce",
"besiktas": "besiktas",
"trabzonspor": "trabzonspor",
"goztepe": "goztep",
"goztep": "goztep",
"caykur rizespor": "rizespor",
"rizespor": "rizespor",


    "leeds united": "leeds",
    "leeds": "leeds",
    "man united": "manchester united",
    "manchester utd": "manchester united",
    "man utd": "manchester united",
    "man city": "manchester city",
    "nottingham forest": "nottm forest",
    "nottm forest": "nottm forest",
    "notts forest": "nottm forest",
    "wolverhampton": "wolves",
    "wolverhampton wanderers": "wolves",
    "wolves": "wolves",
    "tottenham hotspur": "tottenham",
    "spurs": "tottenham",
    "tottenham": "tottenham",
    "brighton and hove albion": "brighton",
    "brighton": "brighton",
    "west ham united": "west ham",
    "west ham": "west ham",
    "newcastle united": "newcastle",
    "newcastle": "newcastle",
    "leicester city": "leicester",
    "leicester": "leicester",
    "norwich city": "norwich",
    "norwich": "norwich",
    "birmingham city": "birmingham",
    "birmingham": "birmingham",
    "stoke city": "stoke",
    "stoke": "stoke",
    "hull city": "hull",
    "hull": "hull",
    "cardiff city": "cardiff",
    "swansea city": "swansea",
    "ipswich town": "ipswich",
    "ipswich": "ipswich",
    "coventry city": "coventry",
    "coventry": "coventry",

    "coventry city": "coventry",
    "coventry": "coventry",
    "ipswich town": "ipswich",
    "ipswich": "ipswich",
    "espanyol": "espanol",
    "rcd espanyol": "espanol",

    "nott'm forest": "nottingham forest",
    "nottm forest": "nottingham forest",
    "man united": "manchester united",
    "man utd": "manchester united",
    "manchester utd": "manchester united",
    "man city": "manchester city",
    "spurs": "tottenham",
    "tottenham hotspur": "tottenham",
    "wolves": "wolverhampton",
    "wolverhampton wanderers": "wolverhampton",
    "newcastle united": "newcastle",
    "west ham united": "west ham",
    "west brom": "west bromwich",
    "west bromwich albion": "west bromwich",
    "brighton and hove albion": "brighton",
    "brighton hove": "brighton",
    "sheffield united": "sheffield utd",
    "sheff utd": "sheffield utd",
    "sheff wed": "sheffield wed",
    "sheffield wednesday": "sheffield wed",
    "qpr": "queens park rangers",
    "mk dons": "milton keynes dons",
    "milton keynes dons": "milton keynes dons",
    "bristol rvs": "bristol rovers",
    "bristol rovers": "bristol rovers",
    "notts county": "notts county",
    "inter": "internazionale",
    "milan": "ac milan",
    "atletico": "atletico madrid",
    "atl madrid": "atletico madrid",
    "atletico madrid": "atletico madrid",
    "athletic club": "ath bilbao",
    "athletic bilbao": "ath bilbao",
    "ath bilbao": "ath bilbao",
    "betis": "real betis",
    "sociedad": "real sociedad",
    "psg": "paris saint germain",
    "paris sg": "paris saint germain",
    "bayern": "bayern munich",
    "dortmund": "borussia dortmund",
    "m'gladbach": "monchengladbach",
    "gladbach": "monchengladbach",
    "borussia monchengladbach": "monchengladbach",
    "frankfurt": "eintracht frankfurt",
    "leverkusen": "bayer leverkusen",
    "fc cologne": "fc koln",
    "cologne": "fc koln",
    "1 fc koln": "fc koln",
    "1. fc koln": "fc koln",
    "fc koln": "fc koln",
    "hamburg sv": "hamburg",
    "hamburger sv": "hamburg",
    "1 fc union berlin": "union berlin",
    "1. fc union berlin": "union berlin",
    "union berlin": "union berlin",
    "vfb stuttgart": "stuttgart",
    "sc paderborn 07": "paderborn",
    "paderborn 07": "paderborn",
    "sv elversberg": "elversberg",
    "rayo vallecano": "vallecano",
    "alaves": "alaves",
    "deportivo alaves": "alaves",
    "malaga": "malaga",
    "le havre ac": "le havre",
    "le havre": "le havre",
    "academico de viseu": "academico viseu",
    "vitoria de guimaraes": "guimaraes",
    "vitoria guimaraes": "guimaraes",
    "fc halifax town": "halifax",
    "forest green rovers": "forest green",
    "kidderminster harriers": "kidderminster",
    "boston united": "boston",
    "deportivo": "deportivo la coruna",
    "deportivo la coruña": "deportivo la coruna",
    "rc deportivo": "deportivo la coruna",
    "malaga": "malaga",
    "málaga": "malaga",
    "atletico madrid": "ath madrid",
    "atlético madrid": "ath madrid",
    "ath madrid": "ath madrid",
    "alaves": "alaves",
    "alavés": "alaves",
    "eintracht frankfurt": "ein frankfurt",
    "frankfurt": "ein frankfurt",
    "academico de viseu": "academico viseu",
    "académico de viseu": "academico viseu",
}



def norm(name: str) -> str:
    s = (name or "").lower().strip()
    s = ALIASES.get(s, s)
    s = ALIASES.get(s, s)
    # Word-boundary strip of common noise tokens
    # Do NOT strip united/city/town — Man United vs Man City must stay distinct
    noise_words = [
        "fc", "afc", "cf", "sc", "ssc", "ac", "as", "sv", "vfb", "vfl", "bsc",
        "hotspur", "albion", "argyle", "alexandra", "stanley", "harriers",
    ]
    parts = re.split(r"[^a-z0-9]+", s)
    parts = [p for p in parts if p and p not in noise_words and p != "1"]
    s = " ".join(parts)
    s = ALIASES.get(s, s)
    s = ALIASES.get(s, s)
    # Final canon so ESPN long names and FD short names share one key
    CANON = {
        "manchester united": "man united", "man utd": "man united", "man united": "man united",
        "manchester city": "man city", "man city": "man city",
        "nottingham forest": "nottm forest", "nottm forest": "nottm forest", "notts forest": "nottm forest",
        "internazionale": "inter", "inter milan": "inter", "inter": "inter",
        "borussia dortmund": "dortmund", "dortmund": "dortmund",
        "bayer leverkusen": "leverkusen", "leverkusen": "leverkusen",
        "eintracht frankfurt": "ein frankfurt", "frankfurt": "ein frankfurt",
        "peterborough united": "peterboro", "peterborough": "peterboro", "peterboro": "peterboro",
        "leyton orient": "orient", "orient": "orient",
        "athletic club": "ath bilbao", "athletic bilbao": "ath bilbao", "ath bilbao": "ath bilbao",
        "atletico madrid": "ath madrid", "ath madrid": "ath madrid",
        "espanyol": "espanol", "espanol": "espanol",
        "sporting cp": "sp lisbon", "sp lisbon": "sp lisbon", "sporting lisbon": "sp lisbon",
        "braga": "sp braga", "sp braga": "sp braga", "sc braga": "sp braga",
        "paris saint germain": "paris sg", "psg": "paris sg", "paris sg": "paris sg",
        "wolverhampton wanderers": "wolves", "wolves": "wolves",
        "sheffield wednesday": "sheffield weds", "sheffield weds": "sheffield weds",
        "queens park rangers": "qpr", "qpr": "qpr",
        "brighton and hove albion": "brighton", "brighton": "brighton",
        "goztepe": "goztep", "goztep": "goztep",
        "nott m forest": "nottm forest",
    }
    s = CANON.get(s, s)
    return s


def _team_index(matches: list) -> dict:
    """norm -> list of original names seen."""
    idx = {}
    for m in matches:
        for key in ("home_name", "away_name"):
            n = m.get(key) or ""
            if not n:
                continue
            k = norm(n)
            idx.setdefault(k, set()).add(n)
    return idx


def resolve_team(matches: list, team: str) -> str:
    """Map ESPN-style name onto a norm key present in history when possible."""
    nt = norm(team)
    if not nt:
        return nt
    idx = getattr(resolve_team, "_idx", None)
    idx_src = getattr(resolve_team, "_src", None)
    if idx is None or idx_src is not matches:
        idx = {norm(n) for m in matches for n in (m.get("home_name"), m.get("away_name")) if n}
        resolve_team._idx = idx
        resolve_team._src = matches
    if nt in idx:
        return nt
    # Only allow careful prefix match when unique (never merge city/united)
    candidates = [k for k in idx if k.startswith(nt + " ") or nt.startswith(k + " ")]
    if len(candidates) == 1:
        return candidates[0]
    return nt



def load_matches() -> list:
    """Load history/matches.json and also root matches.json if present (merge by id)."""
    paths = [MATCHES_PATH, ROOT / "matches.json"]
    by_id = {}
    for path in paths:
        if not path.exists():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            rows = data if isinstance(data, list) else (data.get("matches") or [])
        except Exception:
            continue
        for m in rows:
            mid = m.get("id")
            if not mid:
                continue
            # Prefer richer / football-data rows; don't drop existing
            if mid not in by_id:
                by_id[mid] = m
            else:
                # keep existing unless new has more card stats
                old, new = by_id[mid], m
                if old.get("yellow_cards_home") is None and new.get("yellow_cards_home") is not None:
                    by_id[mid] = new
    merged = sorted(by_id.values(), key=lambda m: (m.get("date") or "", m.get("id") or ""))

    # Deduplicate same fixture stored under different ids (ESPN + football-data)
    def richness(m: dict) -> int:
        score = 0
        for k in ("yellow_cards_home", "red_cards_home", "corners_home", "shots_home"):
            if m.get(k) is not None:
                score += 1
        if m.get("source") == "football-data.co.uk":
            score += 1
        if str(m.get("id") or "").startswith("fd:"):
            score += 1
        return score

    by_fixture = {}
    for m in merged:
        day = m.get("date") or ""
        hn, an = norm(m.get("home_name") or ""), norm(m.get("away_name") or "")
        if not day or not hn or not an:
            key = m.get("id") or id(m)
        else:
            key = (day, tuple(sorted([hn, an])))
        prev = by_fixture.get(key)
        if prev is None or richness(m) >= richness(prev):
            by_fixture[key] = m
    before = len(merged)
    merged = sorted(by_fixture.values(), key=lambda m: (m.get("date") or "", m.get("id") or ""))
    if before != len(merged):
        print(f"history: deduped {before} → {len(merged)} fixtures")

    # Auto-heal: if history/matches.json is tiny but we merged a large set, write it back
    try:
        if len(merged) >= 500 and (not MATCHES_PATH.exists() or MATCHES_PATH.stat().st_size < 500_000):
            MATCHES_PATH.write_text(json.dumps(merged), encoding="utf-8")
            print(f"history: promoted {len(merged)} matches → {MATCHES_PATH}")
    except Exception as e:
        print(f"history promote skip: {e}")
    return merged


def save_matches(matches: list) -> None:
    MATCHES_PATH.write_text(json.dumps(matches, indent=2), encoding="utf-8")
    # light index
    by_team = defaultdict(int)
    for m in matches:
        by_team[norm(m.get("home_name") or "")] += 1
        by_team[norm(m.get("away_name") or "")] += 1
    INDEX_PATH.write_text(
        json.dumps(
            {
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "matches": len(matches),
                "teams": len([k for k in by_team if k]),
            },
            indent=2,
        ),
        encoding="utf-8",
    )


def ingest_results_file(path: Path, matches: list) -> int:
    """Add finished matches from a results-YYYY-MM-DD.json. Returns new count."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return 0
    existing = {m.get("id") for m in matches if m.get("id")}
    # also key by date+home+away
    existing_keys = {
        (m.get("date"), norm(m.get("home_name") or ""), norm(m.get("away_name") or ""))
        for m in matches
    }
    added = 0
    day = data.get("date") or ""
    for m in data.get("matches") or []:
        mid = str(m.get("id") or "")
        h = (m.get("home") or {}).get("name") or ""
        a = (m.get("away") or {}).get("name") or ""
        key = (day, norm(h), norm(a))
        if mid and mid in existing:
            continue
        if key in existing_keys:
            continue
        hs = m.get("home_score")
        as_ = m.get("away_score")
        if hs is None or as_ is None:
            continue
        try:
            hs, as_ = int(hs), int(as_)
        except (TypeError, ValueError):
            continue
        if hs > as_:
            outcome = "home"
        elif as_ > hs:
            outcome = "away"
        else:
            outcome = "draw"
        entry = {
            "id": mid or f"{day}:{norm(h)}:{norm(a)}",
            "date": day,
            "league": m.get("league") or "",
            "league_code": m.get("league_code") or "",
            "home_name": h,
            "away_name": a,
            "home_id": str((m.get("home") or {}).get("id") or ""),
            "away_id": str((m.get("away") or {}).get("id") or ""),
            "home_score": hs,
            "away_score": as_,
            "ft": f"{hs}-{as_}",
            "outcome": outcome,
            "red_cards_home": m.get("red_home"),
            "red_cards_away": m.get("red_away"),
            "yellow_cards_home": m.get("yellow_home"),
            "yellow_cards_away": m.get("yellow_away"),
            "fouls_home": m.get("fouls_home"),
            "fouls_away": m.get("fouls_away"),
            "penalties": m.get("penalties"),
            "corners_home": m.get("corners_home"),
            "corners_away": m.get("corners_away"),
            "shots_home": m.get("shots_home"),
            "shots_away": m.get("shots_away"),
        }
        matches.append(entry)
        existing.add(entry["id"])
        existing_keys.add(key)
        added += 1
    return added


def rebuild_from_results() -> dict:
    """Merge results-*.json into history — NEVER wipe football-data bootstrap rows."""
    matches = load_matches()
    before = len(matches)
    total_new = 0
    for path in sorted(ROOT.glob("results-*.json")):
        n = ingest_results_file(path, matches)
        total_new += n
        print(f"  {path.name}: +{n}")
    matches.sort(key=lambda m: (m.get("date") or "", m.get("id") or ""))
    save_matches(matches)
    print(f"History: {len(matches)} matches stored (was {before}, +{total_new} from results)")
    return {"matches": len(matches), "added_this_run": total_new}


def team_results(matches: list, team: str) -> list:
    """All results for team, newest first, with venue and result from their POV."""
    nt = resolve_team(matches, team)
    out = []
    for m in matches:
        hn, an = norm(m.get("home_name") or ""), norm(m.get("away_name") or "")
        if nt == hn:
            venue = "H"
            gf, ga = m["home_score"], m["away_score"]
            opp = m.get("away_name") or ""
        elif nt == an:
            venue = "A"
            gf, ga = m["away_score"], m["home_score"]
            opp = m.get("home_name") or ""
        else:
            continue
        if gf > ga:
            res = "W"
        elif gf < ga:
            res = "L"
        else:
            res = "D"
        out.append({
            "date": m.get("date"),
            "venue": venue,
            "opponent": opp,
            "gf": gf,
            "ga": ga,
            "ft": f"{gf}-{ga}",
            "result": res,
            "league": m.get("league") or "",
            "red_cards": m.get("red_cards_home") if venue == "H" else m.get("red_cards_away"),
            "yellow_cards": m.get("yellow_cards_home") if venue == "H" else m.get("yellow_cards_away"),
            "fouls": m.get("fouls_home") if venue == "H" else m.get("fouls_away"),
            "penalties": m.get("penalties"),
        })
    out.sort(key=lambda x: x.get("date") or "", reverse=True)
    # Drop ESPN + football-data duplicates of the same fixture
    seen, uniq = set(), []
    for r in out:
        k = (r.get("date"), r.get("venue"), r.get("ft"))
        if k in seen:
            continue
        seen.add(k)
        uniq.append(r)
    return uniq


def form_slice(rows: list, n: int = 5) -> dict:
    rows = rows[:n]
    if not rows:
        return {
            "n": 0,
            "chars": "",
            "record": "0-0-0",
            "wins": 0,
            "draws": 0,
            "losses": 0,
            "unbeaten": False,
            "all_wins": False,
            "matches": [],
            "score": 0.45,
        }
    wins = sum(1 for r in rows if r["result"] == "W")
    draws = sum(1 for r in rows if r["result"] == "D")
    losses = sum(1 for r in rows if r["result"] == "L")
    chars = "".join(r["result"] for r in rows)
    score = 0.0
    weight = 0.0
    for i, r in enumerate(rows):
        w = 1.0 / (1.0 + i * 0.4)
        if r["result"] == "W":
            score += w
        elif r["result"] == "D":
            score += 0.45 * w
        weight += w
    return {
        "n": len(rows),
        "chars": chars,
        "record": f"{wins}-{draws}-{losses}",
        "wins": wins,
        "draws": draws,
        "losses": losses,
        "unbeaten": losses == 0,
        "all_wins": wins == len(rows) and len(rows) >= 3,
        "matches": rows,
        "score": max(0.12, min(0.92, score / weight if weight else 0.45)),
    }


def team_win_rate(matches: list, team: str) -> float | None:
    rows = team_results(matches, team)
    if len(rows) < 3:
        return None
    return sum(1 for r in rows if r["result"] == "W") / len(rows)


def opponent_strength_tag(matches: list, opponent: str) -> str:
    """Rough SoS tag from opponent's win rate in our history."""
    wr = team_win_rate(matches, opponent)
    if wr is None:
        return ""
    if wr >= 0.55:
        return "top"
    if wr <= 0.30:
        return "bottom"
    return "mid"


def enrich_form_matches(matches: list, form_rows: list) -> list:
    out = []
    for r in form_rows:
        tag = opponent_strength_tag(matches, r["opponent"])
        item = dict(r)
        item["opp_strength"] = tag  # top | mid | bottom | ""
        item["opp_label"] = {
            "top": "vs stronger side",
            "bottom": "vs weaker side",
            "mid": "vs mid-table form",
        }.get(tag, "")
        out.append(item)
    return out



def team_goal_stats_from_rows(rows: list) -> dict:
    if not rows:
        return {
            "played": 0, "gf": 0, "ga": 0, "gf_pg": None, "ga_pg": None,
            "clean_sheets": 0, "cs_pct": None, "failed_to_score": 0,
        }
    gf = sum(r["gf"] for r in rows)
    ga = sum(r["ga"] for r in rows)
    cs = sum(1 for r in rows if r["ga"] == 0)
    fts = sum(1 for r in rows if r["gf"] == 0)
    n = len(rows)
    return {
        "played": n,
        "gf": gf,
        "ga": ga,
        "gf_pg": round(gf / n, 2),
        "ga_pg": round(ga / n, 2),
        "clean_sheets": cs,
        "cs_pct": round(100.0 * cs / n, 1),
        "failed_to_score": fts,
    }


def team_goal_stats(matches: list, team: str, venue: str | None = None) -> dict:
    """
    Goals for/against and clean sheets from history.
    venue: None = overall, 'H' = home only, 'A' = away only.
    """
    rows = team_results(matches, team)
    if venue in ("H", "A"):
        rows = [r for r in rows if r.get("venue") == venue]
    if not rows:
        return {
            "played": 0,
            "gf": 0,
            "ga": 0,
            "gf_pg": None,
            "ga_pg": None,
            "clean_sheets": 0,
            "cs_pct": None,
            "failed_to_score": 0,
        }
    gf = sum(r["gf"] for r in rows)
    ga = sum(r["ga"] for r in rows)
    cs = sum(1 for r in rows if r["ga"] == 0)
    fts = sum(1 for r in rows if r["gf"] == 0)
    n = len(rows)
    return {
        "played": n,
        "gf": gf,
        "ga": ga,
        "gf_pg": round(gf / n, 2),
        "ga_pg": round(ga / n, 2),
        "clean_sheets": cs,
        "cs_pct": round(100.0 * cs / n, 1),
        "failed_to_score": fts,
    }



def head_to_head(matches: list, team_a: str, team_b: str, limit: int = 6) -> dict:
    """
    Previous meetings between team_a and team_b, newest first.
    Results from team_a's perspective in each meeting.
    """
    na, nb = resolve_team(matches, team_a), resolve_team(matches, team_b)
    rows = []
    for m in matches:
        hn, an = norm(m.get("home_name") or ""), norm(m.get("away_name") or "")
        if {hn, an} != {na, nb}:
            continue
        if hn == na:
            venue = "H"
            gf, ga = m["home_score"], m["away_score"]
            opp = m.get("away_name") or ""
        else:
            venue = "A"
            gf, ga = m["away_score"], m["home_score"]
            opp = m.get("home_name") or ""
        if gf > ga:
            res = "W"
        elif gf < ga:
            res = "L"
        else:
            res = "D"
        rows.append({
            "date": m.get("date"),
            "venue": venue,
            "opponent": opp,
            "gf": gf,
            "ga": ga,
            "ft": f"{gf}-{ga}",
            "result": res,
            "league": m.get("league") or "",
            "home_name": m.get("home_name"),
            "away_name": m.get("away_name"),
            "score_home": m.get("home_score"),
            "score_away": m.get("away_score"),
        })
    rows.sort(key=lambda x: x.get("date") or "", reverse=True)
    # drop same-day duplicates (ESPN+CSV)
    seen = set()
    uniq = []
    for r in rows:
        k = (r.get("date"), r.get("venue"), r.get("ft"), norm(r.get("opponent") or ""))
        if k in seen:
            continue
        seen.add(k)
        uniq.append(r)
    rows = uniq[:limit]
    wins = sum(1 for r in rows if r["result"] == "W")
    draws = sum(1 for r in rows if r["result"] == "D")
    losses = sum(1 for r in rows if r["result"] == "L")
    return {
        "n": len(rows),
        "chars": "".join(r["result"] for r in rows),
        "record": f"{wins}-{draws}-{losses}",  # from team_a POV
        "wins": wins,
        "draws": draws,
        "losses": losses,
        "matches": rows,
    }





def yellow_avg(rows: list, n: int = 5) -> dict:
    """Average yellow cards per game over last n team-POV rows."""
    use = [r for r in (rows or [])[:n] if r.get("yellow_cards") is not None]
    if not use:
        return {"n": 0, "avg": None, "total": 0, "label": "—"}
    total = sum(int(r.get("yellow_cards") or 0) for r in use)
    avg = round(total / len(use), 2)
    return {"n": len(use), "avg": avg, "total": total, "label": f"{avg:.1f}/game ({len(use)})"}


def btts_rate(rows: list, n: int | None = None) -> dict:
    """Both teams scored rate in last n results (team POV rows with gf/ga)."""
    use = rows[:n] if n else rows
    if not use:
        return {"n": 0, "yes": 0, "pct": None, "label": "—"}
    yes = sum(1 for r in use if int(r.get("gf") or 0) > 0 and int(r.get("ga") or 0) > 0)
    n_ = len(use)
    pct = round(100.0 * yes / n_, 0)
    return {"n": n_, "yes": yes, "pct": int(pct), "label": f"{yes}/{n_}"}


def streak_stats(rows: list) -> dict:
    """
    Current streaks from newest result first.
    rows = team_results order (newest first).
    """
    if not rows:
        return {
            "unbeaten": 0,
            "wins": 0,
            "clean_sheets": 0,
            "scoring": 0,
            "winless": 0,
        }
    unbeaten = 0
    for r in rows:
        if r["result"] in ("W", "D"):
            unbeaten += 1
        else:
            break
    wins = 0
    for r in rows:
        if r["result"] == "W":
            wins += 1
        else:
            break
    cs = 0
    for r in rows:
        if r["ga"] == 0:
            cs += 1
        else:
            break
    scoring = 0
    for r in rows:
        if r["gf"] > 0:
            scoring += 1
        else:
            break
    winless = 0
    for r in rows:
        if r["result"] in ("D", "L"):
            winless += 1
        else:
            break
    return {
        "unbeaten": unbeaten,
        "wins": wins,
        "clean_sheets": cs,
        "scoring": scoring,
        "winless": winless,
    }



def league_position_estimate(matches: list, team: str, league: str, season_prefix: str | None = None) -> dict | None:
    """
    Rough table position from stored results in this league (current-ish season).
    Points from all matches for each team in that league since season start.
    """
    # Prefer 2627 / current season rows if present
    league_rows = [m for m in matches if (m.get("league") or "") == league]
    if not league_rows:
        return None
    # take most recent season tag if present
    seasons = sorted({m.get("season") for m in league_rows if m.get("season")}, reverse=True)
    if seasons:
        league_rows = [m for m in league_rows if m.get("season") == seasons[0]]
    pts = {}
    played = {}
    for m in league_rows:
        h, a = m.get("home_name") or "", m.get("away_name") or ""
        hs_, as_ = m.get("home_score"), m.get("away_score")
        if hs_ is None or as_ is None:
            continue
        for name, gf, ga in ((h, hs_, as_), (a, as_, hs_)):
            key = norm(name)
            if not key:
                continue
            played[key] = played.get(key, 0) + 1
            if gf > ga:
                pts[key] = pts.get(key, 0) + 3
            elif gf == ga:
                pts[key] = pts.get(key, 0) + 1
            else:
                pts[key] = pts.get(key, 0) + 0
    if not pts:
        return None
    table = sorted(pts.items(), key=lambda x: (-x[1], -played.get(x[0], 0)))
    nt = norm(team)
    for i, (k, p) in enumerate(table, 1):
        if k == nt:
            n = len(table)
            band = "top" if i <= max(3, n // 4) else ("bottom" if i > n - max(3, n // 4) else "mid")
            return {"position": i, "teams": n, "points": p, "played": played.get(k, 0), "band": band, "label": f"{i}/{n}"}
    return None


def team_form_pack(matches: list, team: str) -> dict:
    all_rows = team_results(matches, team)
    home_rows = [r for r in all_rows if r["venue"] == "H"]
    away_rows = [r for r in all_rows if r["venue"] == "A"]
    overall = form_slice(all_rows, 5)
    home = form_slice(home_rows, 5)
    away = form_slice(away_rows, 5)
    overall3 = form_slice(all_rows, 3)
    home3 = form_slice(home_rows, 3)
    away3 = form_slice(away_rows, 3)
    overall["matches"] = enrich_form_matches(matches, overall["matches"])
    home["matches"] = enrich_form_matches(matches, home["matches"])
    away["matches"] = enrich_form_matches(matches, away["matches"])
    overall3["matches"] = enrich_form_matches(matches, overall3["matches"])
    home3["matches"] = enrich_form_matches(matches, home3["matches"])
    away3["matches"] = enrich_form_matches(matches, away3["matches"])

    goals_overall = team_goal_stats(matches, team, None)
    goals_home = team_goal_stats(matches, team, "H")
    goals_away = team_goal_stats(matches, team, "A")
    goals_last3 = team_goal_stats_from_rows(all_rows[:3])
    goals_last5 = team_goal_stats_from_rows(all_rows[:5])
    goals_home_last3 = team_goal_stats_from_rows(home_rows[:3])
    goals_away_last3 = team_goal_stats_from_rows(away_rows[:3])
    goals_home_last5 = team_goal_stats_from_rows(home_rows[:5])
    goals_away_last5 = team_goal_stats_from_rows(away_rows[:5])
    streaks = streak_stats(all_rows)
    streaks_home = streak_stats(home_rows)
    streaks_away = streak_stats(away_rows)
    btts_last3 = btts_rate(all_rows, 3)
    btts_last5 = btts_rate(all_rows, 5)
    btts_last10 = btts_rate(all_rows, 10)
    btts_home_last5 = btts_rate(home_rows, 5)
    btts_away_last5 = btts_rate(away_rows, 5)
    yellow_last5 = yellow_avg(all_rows, 5)
    yellow_home_last5 = yellow_avg(home_rows, 5)
    yellow_away_last5 = yellow_avg(away_rows, 5)
    fouls_last5 = yellow_avg([{**r, "yellow_cards": r.get("fouls")} for r in all_rows], 5)  # reuse helper on fouls

    # Highlight flags for notable runs (not full-season averages)
    flags = []
    if streaks["unbeaten"] >= 5:
        flags.append(f"Unbeaten in last {streaks['unbeaten']} overall")
    if streaks["wins"] >= 4:
        flags.append(f"Won last {streaks['wins']} overall")
    if streaks["clean_sheets"] >= 3:
        flags.append(f"{streaks['clean_sheets']} clean sheets in a row overall")
    if streaks["clean_sheets"] >= 5:
        flags.append(f"No goals conceded in last {streaks['clean_sheets']} overall")
    if streaks_home["unbeaten"] >= 5:
        flags.append(f"Unbeaten in last {streaks_home['unbeaten']} at home")
    if streaks_away["unbeaten"] >= 5:
        flags.append(f"Unbeaten in last {streaks_away['unbeaten']} away")
    if streaks_home["clean_sheets"] >= 3:
        flags.append(f"{streaks_home['clean_sheets']} home clean sheets in a row")
    if streaks_away["clean_sheets"] >= 3:
        flags.append(f"{streaks_away['clean_sheets']} away clean sheets in a row")
    if streaks["winless"] >= 5:
        flags.append(f"Winless in last {streaks['winless']} overall")
    if yellow_last5.get("avg") is not None and yellow_last5["avg"] >= 2.5:
        flags.append(f"High cards — ~{yellow_last5['avg']:.1f} yellows/game last {yellow_last5['n']}")

    return {
        "overall": overall,
        "home": home,
        "away": away,
        "overall3": overall3,
        "home3": home3,
        "away3": away3,
        "goals_last3": goals_last3,
        "goals_last5": goals_last5,
        "goals_home_last3": goals_home_last3,
        "goals_away_last3": goals_away_last3,
        "goals_home_last5": goals_home_last5,
        "goals_away_last5": goals_away_last5,
        "streaks": streaks,
        "streaks_home": streaks_home,
        "streaks_away": streaks_away,
        "btts_last3": btts_last3,
        "btts_last5": btts_last5,
        "btts_last10": btts_last10,
        "btts_home_last5": btts_home_last5,
        "btts_away_last5": btts_away_last5,
        "yellow_last5": yellow_last5,
        "yellow_home_last5": yellow_home_last5,
        "yellow_away_last5": yellow_away_last5,
        "fouls_last5": fouls_last5,
        "flags": flags,
        "played": len(all_rows),
        # season totals kept only for win% context elsewhere, not primary goals display
        "goals_overall": goals_overall,
        "goals_home": goals_home,
        "goals_away": goals_away,
    }


def fetch_standings_optional() -> dict:
    """If FOOTBALL_DATA_TOKEN set, pull position maps for free comps."""
    token = (os.environ.get("FOOTBALL_DATA_TOKEN") or "").strip()
    if not token:
        return {}
    out = {}
    headers = {"X-Auth-Token": token, "User-Agent": "FootballBot/1.0"}
    for name, code in FD_COMPS.items():
        url = f"https://api.football-data.org/v4/competitions/{code}/standings"
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode())
            table = []
            for block in data.get("standings") or []:
                if block.get("type") == "TOTAL":
                    table = block.get("table") or []
                    break
            if not table and data.get("standings"):
                table = (data["standings"][0] or {}).get("table") or []
            positions = {}
            n = len(table)
            for row in table:
                tname = ((row.get("team") or {}).get("name") or "").strip()
                pos = row.get("position")
                if tname and pos:
                    positions[norm(tname)] = {
                        "position": int(pos),
                        "played": row.get("playedGames"),
                        "points": row.get("points"),
                        "band": "top" if int(pos) <= max(3, n // 4) else (
                            "bottom" if int(pos) > n - max(3, n // 4) else "mid"
                        ),
                    }
            out[name] = positions
            print(f"  standings {name}: {len(positions)} teams")
        except Exception as e:
            print(f"  standings {name} failed: {e}")
    path = HISTORY_DIR / "standings.json"
    path.write_text(json.dumps({"updated_at": datetime.now(timezone.utc).isoformat(), "leagues": out}, indent=2), encoding="utf-8")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rebuild", action="store_true", help="Rebuild history from all results-*.json")
    ap.add_argument("--standings", action="store_true", help="Fetch football-data.org standings if token set")
    args = ap.parse_args()
    if args.rebuild or not MATCHES_PATH.exists():
        rebuild_from_results()
    else:
        # incremental: ingest any new results files
        matches = load_matches()
        before = len(matches)
        for path in sorted(ROOT.glob("results-*.json")):
            ingest_results_file(path, matches)
        if len(matches) != before:
            matches.sort(key=lambda m: (m.get("date") or "", m.get("id") or ""))
            save_matches(matches)
            print(f"History updated {before} -> {len(matches)}")
        else:
            print(f"History unchanged ({len(matches)} matches)")
    if args.standings:
        fetch_standings_optional()


if __name__ == "__main__":
    main()
