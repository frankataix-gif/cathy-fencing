#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Fetch USA Fencing national points / unified rankings for Women's Foil.

Writes cathy_data/rankings.json:
  youth:   Y10 / Y12 / Y14 national youth points (matched by member#)  <- /points/national/WF/<age>?format=csv
  unified: CADET / JUNIOR unified rankings (matched by "last|first")    <- /rankings/data JSON API

No login required.
"""
import csv
import io
import json
import sys
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

import requests

BASE = Path(__file__).parent.parent
OUT = BASE / "cathy_data" / "rankings.json"
HOST = "https://member.usfencing.org"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
YOUTH_AGES = ["Y10", "Y12", "Y14"]
UNIFIED_CATS = ["CADET", "JUNIOR"]


def log(msg):
    print(msg, flush=True)


def _norm(s):
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.lower()
    # drop parenthetical nicknames like "Emily (Euran)"
    out = []
    depth = 0
    for ch in s:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        elif depth == 0:
            out.append(ch)
    s = "".join(out)
    s = "".join(ch if ch.isalpha() else " " for ch in s)
    return " ".join(s.split())


def name_key(last, first):
    last_n = _norm(last)
    first_n = _norm(first).split(" ")[0] if _norm(first) else ""
    return f"{last_n}|{first_n}"


def name_key_from_entrant(name):
    parts = str(name or "").split(",")
    if len(parts) < 2:
        return ""
    return name_key(parts[0], parts[1])


def fetch_json(url, params=None):
    for attempt in range(3):
        try:
            r = requests.get(url, params=params, headers={"User-Agent": UA, "Accept": "application/json"}, timeout=60)
            if r.status_code == 200:
                return r.json()
            log(f"  WARN {url} params={params}: HTTP {r.status_code}")
        except Exception as e:
            log(f"  WARN {url} params={params}: {e}")
        time.sleep(1 + attempt)
    return None


def fetch_youth(age):
    """National youth points CSV -> {member#: {r, p, n, c, y}}"""
    url = f"{HOST}/points/national/WF/{age}"
    text = None
    for attempt in range(3):
        try:
            r = requests.get(url, params={"format": "csv"}, headers={"User-Agent": UA}, timeout=60)
            if r.status_code == 200 and "Rank" in r.text[:300]:
                text = r.text.lstrip("\ufeff")
                break
            log(f"  WARN {url} ({age}): HTTP {r.status_code}")
        except Exception as e:
            log(f"  WARN {url} ({age}): {e}")
        time.sleep(1 + attempt)
    if not text:
        return {}
    out = {}
    reader = csv.reader(io.StringIO(text))
    try:
        header = next(reader)
    except StopIteration:
        return {}
    for row in reader:
        if len(row) < 7:
            continue
        rank, athlete, member, born, division, club, points = row[0], row[1], row[2], row[3], row[4], row[5], row[6]
        member = member.replace("#", "").strip()
        if not member:
            continue
        try:
            pts = float(points.replace(",", "") or 0)
        except Exception:
            pts = 0
        out[member] = {
            "r": rank.strip(),
            "p": round(pts, 1),
            "n": athlete.strip(),
            "c": club.strip(),
            "y": born.strip(),
        }
    return out


def fetch_unified(cat):
    """Unified rankings JSON API (100 per page) -> {'last|first': {r, p, g, c, y}}"""
    out = {}
    page = 1
    while True:
        j = fetch_json(f"{HOST}/rankings/data", {
            "age_category": cat,
            "gender": "WOMENS",
            "weapon": "FOIL",
            "page": page,
        })
        if not isinstance(j, dict):
            break
        rows = j.get("data") or []
        for row in rows:
            key = name_key(row.get("last_name"), row.get("preferred_name"))
            if not key or key == "|":
                continue
            try:
                pts = float(row.get("points") or 0)
            except Exception:
                pts = 0
            out[key] = {
                "r": row.get("rank"),
                "p": round(pts, 1),
                "g": row.get("weapon_rating") or "",
                "c": row.get("club_name") or "",
                "y": row.get("year_of_birth"),
            }
        last_page = int(j.get("last_page") or 1)
        total = j.get("total")
        log(f"  {cat} page {page}/{last_page}: {len(rows)} rows (total {total})")
        if page >= last_page or not rows:
            break
        page += 1
        time.sleep(0.3)
    return out


def main():
    only = None
    if len(sys.argv) > 1 and sys.argv[1] in ("youth", "unified"):
        only = sys.argv[1]

    prev = {}
    if OUT.exists():
        try:
            prev = json.loads(OUT.read_text(encoding="utf-8"))
        except Exception:
            prev = {}

    result = {
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "youth": prev.get("youth") or {},
        "unified": prev.get("unified") or {},
    }

    if only in (None, "youth"):
        for age in YOUTH_AGES:
            try:
                data = fetch_youth(age)
                if data:
                    result["youth"][age] = data
                    log(f"Youth {age}: {len(data)} fencers")
                else:
                    log(f"Youth {age}: no data (keeping previous)")
            except Exception as e:
                log(f"WARN youth {age} failed: {e}")
            time.sleep(0.3)

    if only in (None, "unified"):
        for cat in UNIFIED_CATS:
            try:
                data = fetch_unified(cat)
                if data:
                    result["unified"][cat] = data
                    log(f"Unified {cat}: {len(data)} fencers")
                else:
                    log(f"Unified {cat}: no data (keeping previous)")
            except Exception as e:
                log(f"WARN unified {cat} failed: {e}")
            time.sleep(0.3)

    OUT.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    log(f"Wrote {OUT} ({OUT.stat().st_size // 1024} KB)")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        log(f"WARN: fetch_rankings failed: {e}")
        sys.exit(0)
