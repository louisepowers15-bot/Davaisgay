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


# Relative league strength (1.0 = top European). Used for UEFA cross-league and form context.
LEAGUE_STRENGTH = {
    "Premier League": 1.00, "La Liga": 0.96, "Serie A": 0.94, "Bundesliga": 0.93, "Ligue 1": 0.90,
    "Champions League": 1.00, "Europa League": 0.88, "Conference League": 0.80,
    "Eredivisie": 0.78, "Primeira Liga": 0.77, "Belgian Pro League": 0.74, "Super Lig": 0.72,
    "Scottish Premiership": 0.70, "Austrian Bundesliga": 0.68, "Swiss Super League": 0.67,
    "Danish Superliga": 0.66, "Super League Greece": 0.64, "Eliteserien": 0.60, "Allsvenskan": 0.58,
    "Russian Premier League": 0.70, "Championship": 0.72, "Serie B": 0.68, "2. Bundesliga": 0.70,
    "Ligue 2": 0.66, "La Liga 2": 0.68, "Eerste Divisie": 0.55, "1. Lig": 0.55, "2. Liga": 0.52,
    "1. Division": 0.50, "OBOS-ligaen": 0.48, "Superettan": 0.48, "Challenge League": 0.50,
    "League One": 0.58, "League Two": 0.50, "National League": 0.42,
    "Scottish Championship": 0.55, "Scottish League One": 0.45, "Scottish League Two": 0.40,
    "League of Ireland Premier": 0.48,
}

def league_strength(name: str) -> float:
    if not name:
        return 0.65
    if name in LEAGUE_STRENGTH:
        return LEAGUE_STRENGTH[name]
    # fuzzy
    for k, v in LEAGUE_STRENGTH.items():
        if k.lower() in (name or "").lower() or (name or "").lower() in k.lower():
            return v
    return 0.62


# Division tier for cups (1 = strongest). Fleetwood (L2) must not outrank Everton (PL) on form alone.
CLUB_TIER_BY_LEAGUE = {
    "Premier League": 1, "La Liga": 1, "Serie A": 1, "Bundesliga": 1, "Ligue 1": 1,
    "Championship": 2, "Serie B": 2, "2. Bundesliga": 2, "Ligue 2": 2, "La Liga 2": 2,
    "Eredivisie": 2, "Primeira Liga": 2, "Belgian Pro League": 2, "Super Lig": 2,
    "Scottish Premiership": 2, "Austrian Bundesliga": 2, "Swiss Super League": 2,
    "Danish Superliga": 2, "League One": 3, "Scottish Championship": 3, "Eerste Divisie": 3,
    "1. Lig": 3, "2. Liga": 3, "League Two": 4, "National League": 5,
    "Scottish League One": 4, "Scottish League Two": 5, "League of Ireland Premier": 4,
    "1. Division": 3, "OBOS-ligaen": 3, "Superettan": 3, "Challenge League": 3,
}

def club_tier_from_history(hist_matches, team: str) -> int:
    if not hist_matches or not team or not history_store:
        return 3
    try:
        rows = history_store.team_results(hist_matches, team, league_only=True)
    except Exception:
        return 3
    from collections import Counter
    c = Counter()
    for r in (rows or [])[:30]:
        lg = r.get("league") or ""
        t = CLUB_TIER_BY_LEAGUE.get(lg)
        if t is None:
            for k, v in CLUB_TIER_BY_LEAGUE.items():
                if k.lower() in lg.lower():
                    t = v
                    break
        if t is not None:
            c[t] += 1
    return c.most_common(1)[0][0] if c else 3

def is_cup_comp(name: str) -> bool:
    n = (name or "").lower()
    return any(k in n for k in ("cup", "trophy", "pokal", "copa", "coppa", "coupe", "efl cup", "fa cup", "league cup"))


BOT_NAMES_1X2 = ["MatchMind"]
BOT_GOALS = "GoalsGuru"
BOT_GOALS_RUN = "GoalsRun"
BOT_NAMES = BOT_NAMES_1X2 + [BOT_GOALS, BOT_GOALS_RUN]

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



def extract_ou25_from_match(match: dict):
    odds = match.get("odds") if isinstance(match.get("odds"), dict) else {}
    line = odds.get("ou_line", odds.get("over_under"))
    over = odds.get("over_2.5", odds.get("over"))
    under = odds.get("under_2.5", odds.get("under"))
    def _dec(x):
        if x is None:
            return None
        try:
            v = float(x)
        except (TypeError, ValueError):
            return None
        if v <= -100 or v >= 100:
            return american_to_decimal(v)
        if v > 1.01:
            return round(v, 2)
        return None
    try:
        line = float(line) if line is not None else None
    except (TypeError, ValueError):
        line = None
    return line, _dec(over), _dec(under)



def _poisson_cdf_ge(mu: float, k: int) -> float:
    """P(X >= k) for X~Poisson(mu)."""
    import math
    mu = max(0.05, float(mu))
    # 1 - P(X <= k-1)
    s = 0.0
    term = math.exp(-mu)
    for i in range(0, k):
        if i > 0:
            term *= mu / i
        s += term
    return max(0.02, min(0.98, 1.0 - s))


def _poisson_mu_from_over_line(line: float, over_dec: float) -> float | None:
    """
    Back out a Poisson μ from book Over price at a given total line.
    Over 2.5 → P(X>=3); Over 3.5 → P(X>=4).
    """
    import math
    if not over_dec or over_dec <= 1.01:
        return None
    # de-vig roughly: assume 4–6% margin on the totals market
    p_raw = 1.0 / float(over_dec)
    p = max(0.08, min(0.92, p_raw * 0.97))
    need = int(math.floor(line)) + 1  # 2.5 → 3, 3.5 → 4
    # binary search mu
    lo, hi = 0.4, 6.0
    for _ in range(40):
        mid = (lo + hi) / 2.0
        p_mid = _poisson_cdf_ge(mid, need)
        if p_mid > p:
            hi = mid
        else:
            lo = mid
    return round((lo + hi) / 2.0, 3)


def market_ou25_odds(match: dict) -> tuple[float | None, float | None, str]:
    """
    Return (over_2.5_dec, under_2.5_dec, source).
    Prefer true ESPN 2.5 line; else derive 2.5 from 3.5/other book total.
    """
    odds = match.get("odds") if isinstance(match.get("odds"), dict) else {}
    line = odds.get("ou_line", odds.get("over_under"))
    over = odds.get("over_2.5", odds.get("over"))
    under = odds.get("under_2.5", odds.get("under"))
    try:
        line = float(line) if line is not None else None
    except (TypeError, ValueError):
        line = None
    try:
        over = float(over) if over is not None else None
    except (TypeError, ValueError):
        over = None
    try:
        under = float(under) if under is not None else None
    except (TypeError, ValueError):
        under = None

    # Direct 2.5 market
    if line is not None and abs(line - 2.5) < 0.06 and over and under and over > 1.01 and under > 1.01:
        return round(over, 2), round(under, 2), "market_2.5"

    # Have 2.5 keys without line
    if odds.get("over_2.5") and odds.get("under_2.5"):
        try:
            return round(float(odds["over_2.5"]), 2), round(float(odds["under_2.5"]), 2), "market_2.5"
        except (TypeError, ValueError):
            pass

    # Derive 2.5 from another total line (usually 3.5 on ESPN/DK)
    if line is not None and over and over > 1.01:
        mu = _poisson_mu_from_over_line(line, over)
        if mu is not None:
            p_o25 = _poisson_cdf_ge(mu, 3)  # Over 2.5
            # re-apply small juice so prices look book-like
            p_o25 = max(0.12, min(0.88, p_o25 * 0.98))
            p_u25 = max(0.12, min(0.88, (1.0 - p_o25) * 0.98))
            # normalize soft margin
            s = p_o25 + p_u25
            p_o25, p_u25 = p_o25 / s * 0.96, p_u25 / s * 0.96
            o25 = round(max(1.25, min(6.5, 1.0 / p_o25)), 2)
            u25 = round(max(1.25, min(6.5, 1.0 / p_u25)), 2)
            return o25, u25, f"derived_from_{line}"

    return None, None, "none"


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
    # Keep real Over/Under from ESPN (do not drop — GoalsRun needs these)
    for k in ("over", "under", "over_2.5", "under_2.5", "ou_line", "over_under"):
        if odds.get(k) is None:
            continue
        if k in ("ou_line", "over_under"):
            try:
                out[k] = float(odds[k])
            except (TypeError, ValueError):
                out[k] = odds[k]
        else:
            d = to_dec(odds.get(k))
            if d is not None:
                out[k] = d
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
    def form_score(l5, l3, rec, venue_l5=None):
        """Current form >> season. Home venue form extra weight when provided."""
        season = 0.25 + 0.7 * float(rec.get("win_pct") or 0.33)
        # weights: last-3 heaviest, then L5, then season, optional venue
        parts = []
        weights = []
        if l3 and l3.get("n"):
            parts.append(float(l3.get("score") or 0.45)); weights.append(0.40)
        if l5 and l5.get("n"):
            parts.append(float(l5.get("score") or 0.45)); weights.append(0.30)
        if venue_l5 and venue_l5.get("n"):
            parts.append(float(venue_l5.get("score") or 0.45)); weights.append(0.20)
        # season always a small anchor
        parts.append(season); weights.append(0.15 if parts else 1.0)
        wsum = sum(weights) or 1.0
        return sum(p * w for p, w in zip(parts, weights)) / wsum

    # L3 from hist packs when present
    h3 = (home_pack or {}).get("overall3") or {}
    a3 = (away_pack or {}).get("overall3") or {}
    hv = (home_pack or {}).get("home") or {}  # home venue form
    av = (away_pack or {}).get("away") or {}

    home_str = form_score(hf, h3, hr, venue_l5=hv)
    away_str = form_score(af, a3, ar, venue_l5=av)

    # Cup / cross-division: PL side must dominate League Two form in EFL/FA Cup etc.
    home_tier = club_tier_from_history(hist_matches or [], (home.get("name") if isinstance(home, dict) else "") or "")
    away_tier = club_tier_from_history(hist_matches or [], (away.get("name") if isinstance(away, dict) else "") or "")
    cup = is_cup_comp(match.get("league") or "")
    tier_note = None
    if cup and home_tier != away_tier:
        if home_tier < away_tier:
            # home plays higher division
            gap = away_tier - home_tier
            home_str = min(0.92, 0.40 * home_str + 0.50 + 0.06 * gap)
            away_str = max(0.10, away_str * (0.45 - 0.05 * min(gap, 3)))
            tier_note = f"Cup tier: home div {home_tier} vs away div {away_tier} — higher division favoured"
        else:
            gap = home_tier - away_tier
            away_str = min(0.92, 0.40 * away_str + 0.52 + 0.06 * gap)
            home_str = max(0.10, home_str * (0.42 - 0.05 * min(gap, 3)))
            tier_note = f"Cup tier: away div {away_tier} vs home div {home_tier} — higher division (away) favoured"

    # League strength (esp. UEFA): scale form by domestic league quality
    # Match competition strength for context display; club strength from their usual league if known
    match_league = match.get("league") or ""
    ls_match = league_strength(match_league)
    # Domestic strength from hist flags / default match league
    ls_home = league_strength(match_league)
    ls_away = league_strength(match_league)
    # In UEFA, bump/drop by rough reputation via form only; apply relative league grade
    if match_league in ("Champions League", "Europa League", "Conference League"):
        # Soft prior: better leagues start slightly higher — form still dominates
        home_str = 0.82 * home_str + 0.18 * (0.35 + 0.5 * ls_home)
        away_str = 0.82 * away_str + 0.18 * (0.35 + 0.5 * ls_away)

    # Midweek vs weekend patterns from recent results
    def day_pattern(pack):
        rows = []
        for key in ("overall", "home", "away", "overall3"):
            rows.extend((pack or {}).get(key, {}).get("matches") or [])
        # unique by date+opp
        seen = set(); mid_w = mid_n = wk_w = wk_n = 0
        for r in rows:
            d = r.get("date") or ""
            if not d or d in seen:
                continue
            seen.add(d)
            try:
                from datetime import date as _date
                wd = _date.fromisoformat(str(d)[:10]).weekday()  # 0=Mon
            except Exception:
                continue
            win = 1 if r.get("result") == "W" else 0
            if wd in (1, 2):  # Tue/Wed midweek Euro-ish
                mid_w += win; mid_n += 1
            elif wd >= 5:  # Sat/Sun
                wk_w += win; wk_n += 1
        return {
            "midweek_wr": (mid_w / mid_n) if mid_n >= 3 else None,
            "weekend_wr": (wk_w / wk_n) if wk_n >= 3 else None,
            "midweek_n": mid_n,
            "weekend_n": wk_n,
        }

    home_days = day_pattern(home_pack)
    away_days = day_pattern(away_pack)
    try:
        kick_iso = match.get("kickoff_iso") or match.get("date") or ""
        # fixtures often have date field on match
        md = match.get("date") or ""
    except Exception:
        md = ""
    # Adjust if this fixture is midweek and team has clear midweek edge/weakness
    fixture_wd = None
    for cand in (match.get("kickoff_iso"), match.get("date"), None):
        if not cand:
            continue
        try:
            from datetime import date as _date, datetime as _dt
            if "T" in str(cand):
                fixture_wd = _dt.fromisoformat(str(cand).replace("Z", "+00:00")).weekday()
            else:
                fixture_wd = _date.fromisoformat(str(cand)[:10]).weekday()
            break
        except Exception:
            continue
    day_notes = []
    if fixture_wd is not None:
        is_mid = fixture_wd in (1, 2, 3)  # Tue-Thu
        for label, days, sref in (("Home", home_days, "home"), ("Away", away_days, "away")):
            mw, ww = days.get("midweek_wr"), days.get("weekend_wr")
            if mw is None or ww is None:
                continue
            if is_mid and mw >= ww + 0.20 and days.get("midweek_n", 0) >= 3:
                if sref == "home":
                    home_str = min(0.9, home_str + 0.04)
                else:
                    away_str = min(0.9, away_str + 0.04)
                day_notes.append(f"{label} stronger midweek ({mw:.0%} vs weekend {ww:.0%})")
            elif is_mid and mw <= ww - 0.20 and days.get("midweek_n", 0) >= 3:
                if sref == "home":
                    home_str = max(0.12, home_str - 0.04)
                else:
                    away_str = max(0.12, away_str - 0.04)
                day_notes.append(f"{label} weaker midweek ({mw:.0%} vs weekend {ww:.0%})")
            elif (not is_mid) and ww >= mw + 0.20 and days.get("weekend_n", 0) >= 3:
                if sref == "home":
                    home_str = min(0.9, home_str + 0.03)
                else:
                    away_str = min(0.9, away_str + 0.03)
                day_notes.append(f"{label} stronger at weekends")

    if tier_note:
        day_notes = list(day_notes or []) + [tier_note]

    return {
        "home_form": max(0.12, min(0.9, home_str)),
        "away_form": max(0.12, min(0.9, away_str)),
        "home_adv": 0.56,  # home form matter more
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
        "league_strength": ls_match,
        "day_notes": day_notes,
        "home_day": home_days,
        "away_day": away_days,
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



def goals_run_tip(match: dict, factors: dict) -> dict | None:
    """
    GoalsRun — Over/Under 2.5 only.
    Weights: last-3 overall strongest, then venue L5 GF/GA, season soft.
    Opponent tier soft-adjusts recent goal bursts. Skips grey zone.
    """
    home = (match.get("home") or {}).get("name") or "Home"
    away = (match.get("away") or {}).get("name") or "Away"
    st_h = (match.get("stats") or {}).get("home") or {}
    st_a = (match.get("stats") or {}).get("away") or {}

    def _n(x):
        try:
            return float(x) if x is not None else None
        except (TypeError, ValueError):
            return None

    def rate(total, games):
        t = _n(total)
        if t is None or games <= 0:
            return None
        return t / float(games)

    # Venue L5 totals → per game
    h_v_gf = rate(st_h.get("venue_l5_gf"), 5)
    h_v_ga = rate(st_h.get("venue_l5_ga"), 5)
    a_v_gf = rate(st_a.get("venue_l5_gf"), 5)
    a_v_ga = rate(st_a.get("venue_l5_ga"), 5)
    # L3 overall totals → per game
    h_l3_gf = rate(st_h.get("l3_gf"), 3)
    h_l3_ga = rate(st_h.get("l3_ga"), 3)
    a_l3_gf = rate(st_a.get("l3_gf"), 3)
    a_l3_ga = rate(st_a.get("l3_ga"), 3)

    have = [x for x in (h_v_gf, h_v_ga, a_v_gf, a_v_ga, h_l3_gf, h_l3_ga, a_l3_gf, a_l3_ga) if x is not None]
    if len(have) < 2:
        return None
    def _sample_n(st):
        for key in ("overall3_matches", "venue_matches", "overall5_matches"):
            rows = st.get(key) or []
            if isinstance(rows, list) and len(rows) >= 3:
                return len(rows)
        n = 0
        for key in ("overall_form_last3", "venue_form_last5", "overall_form_last5"):
            s = st.get(key) or ""
            if isinstance(s, str):
                n = max(n, len([c for c in s if c in "WDL"]))
        return n
    if _sample_n(st_h) < 3 or _sample_n(st_a) < 3:
        return None

    def blend(venue, l3, default=1.1):
        """Current form (L3) dominates venue L5."""
        if l3 is not None and venue is not None:
            return 0.55 * l3 + 0.45 * venue
        if l3 is not None:
            return l3
        if venue is not None:
            return venue
        return default

    # Attack/defence blend then cross
    h_att = blend(h_v_gf, h_l3_gf, 1.0)
    h_def = blend(h_v_ga, h_l3_ga, 1.15)
    a_att = blend(a_v_gf, a_l3_gf, 0.95)
    a_def = blend(a_v_ga, a_l3_ga, 1.15)

    # Expected goals: attack vs opposition defence
    exp_h = 0.55 * h_att + 0.45 * a_def
    exp_a = 0.55 * a_att + 0.45 * h_def
    exp_h *= 1.04  # small home bump
    mu = exp_h + exp_a

    # Combined scoring power (what actually puts the ball in the net)
    att_sum = h_att + a_att
    # Two leaky defences WITHOUT goals scored → do NOT treat as a high Over
    # Heavy losses can be 0-2 / 0-3; that is not the same as 2-2 goal-fests
    blunt_attacks = att_sum < 1.55  # both sides averaging well under a goal each
    leaky_defences = (h_def + a_def) >= 2.6

    if blunt_attacks and leaky_defences:
        # Cap total expectation — conceding ≠ both teams scoring
        mu = min(mu, 2.35)
        mu -= 0.25
    elif blunt_attacks:
        mu -= 0.20

    # Soft schedule / spike shrink
    if h_l3_gf is not None and h_v_gf is not None and h_l3_gf > h_v_gf + 0.7:
        mu -= 0.15
    if a_l3_gf is not None and a_v_gf is not None and a_l3_gf > a_v_gf + 0.7:
        mu -= 0.15

    try:
        ht = club_tier_from_history(factors.get("_hist_matches") or [], home)
        at = club_tier_from_history(factors.get("_hist_matches") or [], away)
        if ht >= 3 and at >= 3:
            mu *= 0.94
        if abs(ht - at) >= 2:
            mu += 0.05
    except Exception:
        pass

    # Defence collapse only helps Over if someone can score
    if not blunt_attacks:
        if h_l3_ga is not None and h_v_ga is not None and h_l3_ga > h_v_ga + 0.6:
            mu += 0.10
        if a_l3_ga is not None and a_v_ga is not None and a_l3_ga > a_v_ga + 0.6:
            mu += 0.10

    lg = match.get("league") or ""
    if any(k in lg.lower() for k in ("cup", "trophy", "pokal", "copa", "coppa", "coupe")):
        try:
            ht = club_tier_from_history(factors.get("_hist_matches") or [], home)
            at = club_tier_from_history(factors.get("_hist_matches") or [], away)
            if max(ht, at) >= 4:
                mu *= 0.92
        except Exception:
            pass

    # Actual Over 2.5 hit rates from form rows (if present)
    def _ou_pct(st, key, lim):
        rows = (st.get(key) or [])[:lim]
        if not rows:
            return None
        if "over25_rate" in dir() or "over25_rate" in globals():
            try:
                r = over25_rate(rows, lim)
                return r.get("pct_over")
            except Exception:
                pass
        return None
    h_v_over = _ou_pct(st_h, "venue_matches", 5)
    a_v_over = _ou_pct(st_a, "venue_matches", 5)
    h_l3_over = _ou_pct(st_h, "overall3_matches", 3)
    a_l3_over = _ou_pct(st_a, "overall3_matches", 3)
    over_hits = [x for x in (h_v_over, a_v_over, h_l3_over, a_l3_over) if x is not None]
    avg_over_pct = sum(over_hits) / len(over_hits) if over_hits else None

    # Thresholds
    if mu >= 2.70:
        pick = "over_2.5"
        label = "Over 2.5 goals"
        conf = int(min(84, 56 + (mu - 2.70) * 30))
        # Block high-conf Over when neither side scores
        if blunt_attacks:
            return None  # skip — "heavy losses" without goals is not an Over
        if att_sum < 1.85:
            conf = min(conf, 58)
        if avg_over_pct is not None and avg_over_pct < 40:
            conf = min(conf, 55)
            if avg_over_pct < 30 and mu < 3.0:
                return None
        if avg_over_pct is not None and avg_over_pct >= 60:
            conf = min(84, conf + 6)
    elif mu <= 2.25:
        pick = "under_2.5"
        label = "Under 2.5 goals"
        conf = int(min(82, 54 + (2.25 - mu) * 32))
        if blunt_attacks:
            conf = min(82, conf + 5)  # two blunt sides → Under more trusted
        if avg_over_pct is not None and avg_over_pct >= 60:
            conf = min(conf, 56)
    else:
        return None  # grey zone

    # Stash for write-up
    _gr_note = {
        "att_sum": round(att_sum, 2),
        "blunt_attacks": blunt_attacks,
        "leaky_defences": leaky_defences,
        "avg_over_pct": avg_over_pct,
    }

    bits = [
        f"GoalsRun μ≈{mu:.2f} (exp {exp_h:.2f}-{exp_a:.2f}).",
        "Current form (last 3) is weighted above venue L5; defence/attack dips and spikes move the line.",
    ]
    if h_l3_gf is not None:
        bits.append(f"{home} L3 overall GF/GA rate {h_l3_gf:.2f}/{h_l3_ga or 0:.2f}.")
    if a_l3_gf is not None:
        bits.append(f"{away} L3 overall GF/GA rate {a_l3_gf:.2f}/{a_l3_ga or 0:.2f}.")
    if h_v_gf is not None:
        bits.append(f"{home} home L5 rate {h_v_gf:.2f}/{h_v_ga or 0:.2f}.")
    if a_v_gf is not None:
        bits.append(f"{away} away L5 rate {a_v_gf:.2f}/{a_v_ga or 0:.2f}.")
    bits.append(f"Confidence {conf}%. Stake: goals market only.")

    # Real O/U 2.5 prices for ROI (same ESPN feed as 1X2 when line is 2.5;
    # if book only posts 3.5, derive a 2.5 price from that line — never flat 1.85)
    o25, u25, ou_src = market_ou25_odds(match)
    if pick == "over_2.5":
        odds_est = o25
    else:
        odds_est = u25
    if odds_est is None:
        bits.append("No totals odds on feed — ROI will skip price until market appears.")
    elif ou_src == "market_2.5":
        bits.append(f"Market O/U 2.5 @ {odds_est} (ESPN/DraftKings, same feed as 1X2).")
    else:
        bits.append(
            f"O/U 2.5 @ {odds_est} derived from book total line ({ou_src}) "
            f"so ROI is not stuck on blank/fake prices. Check Sky for exact 2.5."
        )

    return {
        "bot": "GoalsRun",
        "pick": pick,
        "pick_label": label,
        "conf": conf,
        "odds": odds_est,
        "odds_source": ou_src if odds_est else None,
        "reason": " | ".join(bits),
        "kind": "goals",
        "mu": round(mu, 3),
        "exp_home": round(exp_h, 3),
        "exp_away": round(exp_a, 3),
    }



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
    # Goals scored / conceded (what tipsters actually read)
    hs = (match.get("stats") or {}).get("home") or {}
    aws = (match.get("stats") or {}).get("away") or {}
    bits = []
    if hs.get("venue_l5_gf") is not None or hs.get("l3_gf") is not None:
        gf = hs.get("venue_l5_gf") if hs.get("venue_l5_gf") is not None else hs.get("l3_gf")
        ga = hs.get("venue_l5_ga") if hs.get("venue_l5_ga") is not None else hs.get("l3_ga")
        bits.append(f"{home} recent goals for/against: {gf}/{ga}")
    if aws.get("venue_l5_gf") is not None or aws.get("l3_gf") is not None:
        gf = aws.get("venue_l5_gf") if aws.get("venue_l5_gf") is not None else aws.get("l3_gf")
        ga = aws.get("venue_l5_ga") if aws.get("venue_l5_ga") is not None else aws.get("l3_ga")
        bits.append(f"{away} recent goals for/against: {gf}/{ga}")
    if bits:
        sentences.append("Attack/defence snapshot: " + "; ".join(bits) + ".")
    ls = factors.get("league_strength")
    if ls is not None and (match.get("league") or "") in ("Champions League", "Europa League", "Conference League"):
        sentences.append(
            f"European context: competition grade {ls:.2f} (1.00 = elite). "
            f"Domestic league strength still shapes how much pure form travels."
        )
    for note in (factors.get("day_notes") or []):
        sentences.append(note + ".")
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
    """Bet builder legs from MatchMind pick + recent GF/GA + yellow/red form."""
    home = match["home"]["name"]
    away = match["away"]["name"]
    legs = []
    st_h = (match.get("stats") or {}).get("home") or {}
    st_a = (match.get("stats") or {}).get("away") or {}

    if consensus_pick == "home":
        legs.append({"market": "Match result", "selection": f"{home} to win", "note": "MatchMind 1X2"})
    elif consensus_pick == "away":
        legs.append({"market": "Match result", "selection": f"{away} to win", "note": "MatchMind 1X2"})
    else:
        legs.append({"market": "Match result", "selection": "Draw", "note": "MatchMind 1X2"})

    # --- Goals from recent form (GF/GA last 5 / last 3) ---
    def _num(x, default=0.0):
        try:
            return float(x)
        except (TypeError, ValueError):
            return default

    h_gf = _num(st_h.get("venue_l5_gf") if st_h.get("venue_l5_gf") is not None else st_h.get("l3_gf"))
    h_ga = _num(st_h.get("venue_l5_ga") if st_h.get("venue_l5_ga") is not None else st_h.get("l3_ga"))
    a_gf = _num(st_a.get("venue_l5_gf") if st_a.get("venue_l5_gf") is not None else st_a.get("l3_gf"))
    a_ga = _num(st_a.get("venue_l5_ga") if st_a.get("venue_l5_ga") is not None else st_a.get("l3_ga"))
    # per-game if totals look like 5-game sums (heuristic: > 8 total in 5)
    n_h = 5.0 if (h_gf + h_ga) >= 6 else max(1.0, 3.0)
    n_a = 5.0 if (a_gf + a_ga) >= 6 else max(1.0, 3.0)
    exp_h = (h_gf / n_h + a_ga / n_a) / 2.0 * 1.05  # slight home bump
    exp_a = (a_gf / n_a + h_ga / n_h) / 2.0
    if exp_h + exp_a < 0.4:
        # fallback to form scores 0-1
        exp_h = 0.9 + 0.8 * float(factors.get("home_form") or 0.45)
        exp_a = 0.7 + 0.8 * float(factors.get("away_form") or 0.45)
    exp_total = exp_h + exp_a

    if exp_total >= 3.15:
        legs.append({"market": "Total goals", "selection": "Over 2.5", "note": f"μ≈{exp_total:.1f} from recent GF/GA"})
        over_sel = "Yes"
    elif exp_total >= 2.55:
        legs.append({"market": "Total goals", "selection": "Over 2.5", "note": f"μ≈{exp_total:.1f} lean over"})
        over_sel = "Yes"
    elif exp_total <= 2.0:
        legs.append({"market": "Total goals", "selection": "Under 2.5", "note": f"μ≈{exp_total:.1f} low combined attack"})
        over_sel = "No"
    else:
        legs.append({"market": "Total goals", "selection": "Under 2.5", "note": f"μ≈{exp_total:.1f} borderline — lean under"})
        over_sel = "No"

    # BTTS
    both_score_rate = 0
    for st in (st_h, st_a):
        b = st.get("btts_last5") or st.get("btts_l5")
        if isinstance(b, dict) and b.get("rate") is not None:
            both_score_rate += float(b["rate"])
        elif isinstance(b, str) and "/" in b:
            try:
                a, c = b.split("/")[0], b.split("/")[1].split()[0]
                both_score_rate += int(a) / max(1, int(c))
            except Exception:
                pass
    btts_yes = (exp_h >= 0.9 and exp_a >= 0.9) or both_score_rate >= 1.1
    legs.append({
        "market": "BTTS",
        "selection": "Yes" if btts_yes else "No",
        "note": f"exp {exp_h:.1f}-{exp_a:.1f}",
    })

    # --- Cards from yellow/red L5 ---
    yh = _num(st_h.get("yellow_l5_avg"))
    ya = _num(st_a.get("yellow_l5_avg"))
    rh = _num(st_h.get("red_l5_avg"))
    ra = _num(st_a.get("red_l5_avg"))
    y_sum = yh + ya
    if y_sum <= 0:
        y_sum = 3.5 + (0.8 if factors.get("is_derby") else 0)
        card_note = "no card history — default"
    else:
        card_note = f"L5 yellows H{yh:.1f}+A{ya:.1f}"
    if factors.get("is_derby") or (match.get("stats") or {}).get("card_flags"):
        y_sum *= 1.15
        card_note += " · derby/tight uplift"
    if y_sum >= 4.2:
        legs.append({"market": "Total cards", "selection": "Over 4.5", "note": card_note})
    elif y_sum >= 3.4:
        legs.append({"market": "Total cards", "selection": "Over 3.5", "note": card_note})
    else:
        legs.append({"market": "Total cards", "selection": "Under 4.5", "note": card_note})
    if (rh + ra) >= 0.35:
        legs.append({"market": "Player sent off", "selection": "Yes (match)", "note": f"red avg H{rh:.2f} A{ra:.2f}"})

    # Corners: still soft proxy (free feed rarely has corner averages)
    if exp_total >= 2.8 and (float(factors.get("home_form") or 0) + float(factors.get("away_form") or 0)) >= 0.95:
        legs.append({"market": "Total corners", "selection": "Over 9.5", "note": "proxy — open game expected"})
    else:
        legs.append({"market": "Total corners", "selection": "Under 10.5", "note": "proxy — no live corner feed"})

    # Scoreline
    sh = max(0, min(4, int(round(exp_h))))
    sa = max(0, min(4, int(round(exp_a))))
    if consensus_pick == "home" and sh <= sa:
        sh, sa = max(sh, sa + 1), sa
    elif consensus_pick == "away" and sa <= sh:
        sa, sh = max(sa, sh + 1), sh
    elif consensus_pick == "draw":
        sh = sa = max(0, int(round((exp_h + exp_a) / 2)))
        if over_sel == "No" and sh > 1:
            sh = sa = 1
        if over_sel == "Yes" and sh < 1:
            sh = sa = 1
    scoreline = f"{sh}-{sa}"
    legs.append({"market": "Scoreline", "selection": scoreline, "note": "form GF/GA model"})

    safer = None
    if consensus_pick == "draw":
        safer = "Draw or under 3.5 goals"
    elif over_sel == "Yes":
        safer = f"{legs[0]['selection']} or over 1.5 goals"
    else:
        safer = f"{legs[0]['selection']} or under 3.5 goals"

    return {
        "legs": legs,
        "scoreline": scoreline,
        "safer": safer,
        "exp_goals": round(exp_total, 2),
        "exp_home": round(exp_h, 2),
        "exp_away": round(exp_a, 2),
        "note": "Goals/cards from recent form where available. Corners are proxies only. Not betting advice.",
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

            # Cup upset veto: do not tip lower-division side to beat PL/Championship favourite
            try:
                ht = club_tier_from_history(hist_matches, match["home"]["name"])
                at = club_tier_from_history(hist_matches, match["away"]["name"])
                cup = is_cup_comp(match.get("league") or "")
                if cup and skip_reason is None:
                    if top_pick == "home" and ht - at >= 2 and float(dec.get("away") or 99) < 1.60:
                        skip_reason = "cup tier veto — lower division home vs much stronger away"
                    elif top_pick == "away" and at - ht >= 2 and float(dec.get("home") or 99) < 1.60:
                        skip_reason = "cup tier veto — lower division away vs much stronger home"
                    elif top_pick == "home" and ht > at and float(dec.get("home") or 0) >= 4.0 and float(dec.get("away") or 99) <= 1.45:
                        skip_reason = "cup tier veto — long-shot lower/home vs short away favourite"
                    elif top_pick == "away" and at > ht and float(dec.get("away") or 0) >= 4.0 and float(dec.get("home") or 99) <= 1.45:
                        skip_reason = "cup tier veto — long-shot lower/away vs short home favourite"
            except Exception:
                pass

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
            # GoalsRun needs stats (GF/GA) — run after match_stats, not before
            try:
                goals_run = goals_run_tip({**match, "stats": stats}, factors)
            except Exception:
                goals_run = None
            if goals_run:
                tips = list(tips) + [goals_run]
            for t in tips:
                if t.get("kind") == "goals":
                    t["stars"] = 0
                else:
                    t["stars"] = counts.get(t.get("pick"), 1)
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
