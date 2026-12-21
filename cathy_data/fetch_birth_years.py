#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Fetch birth years from FencingTracker fencer profiles for all entrants that
appear in entry_counts.json / tracker_ratings.json.

Writes cathy_data/birth_years.json:
  {"updated_at": "...", "years": {"<member_num>": "2014", ...}, "not_found": {"<member_num>": "<iso>"}}

Cached: existing years are never refetched; not_found members are retried after
7 days. Only a bounded number of new profiles is fetched per run (--limit) so
the GitHub Action stays well inside its timeout.
"""
import argparse
import json
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

BASE = Path(__file__).parent.parent
DATA = BASE / "cathy_data"
ENTRY_COUNTS = DATA / "entry_counts.json"
TRACKER = DATA / "tracker_ratings.json"
OUT = DATA / "birth_years.json"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
BIRTH_RE = re.compile(r'person-hero__birth-year[^>]*>\s*(\d{4})')
NOT_FOUND_TTL_DAYS = 7


def log(msg):
    print(msg, flush=True)


def collect_members():
    members = set()
    if ENTRY_COUNTS.exists():
        ec = json.loads(ENTRY_COUNTS.read_text(encoding="utf-8"))
        for rec in ec.values():
            for arr in (rec.get("names") or {}).values():
                for n in arr or []:
                    m = re.sub(r"\D", "", str((n or {}).get("member_num") or ""))
                    if len(m) >= 5:
                        members.add(m)
    if TRACKER.exists():
        tr = json.loads(TRACKER.read_text(encoding="utf-8"))
        for ev in (tr.get("events") or {}).values():
            for m in (ev.get("by_member") or {}):
                m = re.sub(r"\D", "", str(m))
                if len(m) >= 5:
                    members.add(m)
    return sorted(members)


def fetch_birth_year(session, member):
    url = f"https://fencingtracker.com/p/{member}/x"
    for attempt in range(2):
        try:
            r = session.get(url, timeout=20)
            if r.status_code == 200:
                m = BIRTH_RE.search(r.text)
                return m.group(1) if m else ""
            if r.status_code == 404:
                return ""
            log(f"  WARN {member}: HTTP {r.status_code}")
        except Exception as e:
            log(f"  WARN {member}: {e}")
        time.sleep(0.5 + attempt)
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=450, help="max new profiles to fetch per run")
    ap.add_argument("--delay", type=float, default=0.18, help="delay between profile requests")
    args = ap.parse_args()

    now = datetime.now(timezone.utc)
    prev = {"updated_at": "", "years": {}, "not_found": {}}
    if OUT.exists():
        try:
            prev = json.loads(OUT.read_text(encoding="utf-8"))
        except Exception:
            pass
    years = dict(prev.get("years") or {})
    not_found = dict(prev.get("not_found") or {})

    members = collect_members()
    todo = []
    for m in members:
        if m in years:
            continue
        nf = not_found.get(m)
        if nf:
            try:
                if now - datetime.fromisoformat(nf.replace("Z", "+00:00")) < timedelta(days=NOT_FOUND_TTL_DAYS):
                    continue
            except Exception:
                pass
        todo.append(m)
    todo = todo[: args.limit]

    session = requests.Session()
    session.headers.update({"User-Agent": UA})
    found = 0
    missing = 0
    errors = 0
    for i, m in enumerate(todo):
        y = fetch_birth_year(session, m)
        if y is None:
            errors += 1
        elif y:
            years[m] = y
            not_found.pop(m, None)
            found += 1
        else:
            not_found[m] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
            missing += 1
        if i + 1 < len(todo):
            time.sleep(args.delay)

    known_members = set(members)
    years = {k: v for k, v in years.items() if k in known_members or k in years}
    out = {
        "updated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "years": years,
        "not_found": not_found,
    }
    OUT.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    log(
        f"Birth years: {len(years)} known / {len(members)} members "
        f"(fetched {len(todo)}: +{found} new, {missing} not found, {errors} errors) -> {OUT}"
    )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        log(f"WARN: fetch_birth_years failed: {e}")
        sys.exit(0)
