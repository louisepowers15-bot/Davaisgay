HISTORY / FORM FIX
==================
Root cause: "Queen's Park" (ESPN) did not match "Queens Park" (football-data)
after name norm, so only 1–2 games appeared in form.

UPLOAD THESE FILES TO REPO ROOT (history_store etc.):
1. history_store.py   - strips apostrophes in team names
2. generate_tips.py   - GoalsRun skips if either side has fewer than 3 form games
3. backfill_history.py - optional ESPN backfill for tracked leagues
4. scrape_results.py  - includes Scottish L1/L2 codes going forward

OPTIONAL BACKFILL (local or GitHub Action):
  python backfill_history.py --days 120

You already have ~17k rows in history/matches.json — after history_store.py
upload + force-tips, Queen's Park form should show full recent CHA results.
