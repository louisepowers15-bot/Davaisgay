#!/usr/bin/env python3
"""Move tip/fixture/results/settled JSON older than N days into history/archive/."""
from __future__ import annotations
import re
import shutil
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ARCHIVE = ROOT / "history" / "archive"
KEEP_DAYS = 7  # keep last week at repo root for the live site

PATTERNS = [
    re.compile(r"^(tips|fixtures|results|settled)-(\d{4}-\d{2}-\d{2})\.json$"),
]


def main(keep_days: int = KEEP_DAYS) -> None:
    ARCHIVE.mkdir(parents=True, exist_ok=True)
    cutoff = date.today() - timedelta(days=keep_days)
    moved = []
    for path in sorted(ROOT.glob("*.json")):
        name = path.name
        day = None
        for pat in PATTERNS:
            m = pat.match(name)
            if m:
                day = datetime.strptime(m.group(2), "%Y-%m-%d").date()
                break
        if day is None:
            continue  # leave leaderboard, upcoming-cups, etc.
        if day >= cutoff:
            continue
        dest = ARCHIVE / name
        shutil.move(str(path), str(dest))
        moved.append(f"{name} → history/archive/")
    print(f"Archive cutoff < {cutoff.isoformat()} (keep {keep_days} days)")
    if not moved:
        print("Nothing to archive")
    else:
        for line in moved:
            print(" ", line)
        print(f"Moved {len(moved)} files")


if __name__ == "__main__":
    main()
