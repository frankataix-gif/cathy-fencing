#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fill cathy_data/city_coords.json with accurate city coordinates.

Maps each "City, ST" key (used by import_to_html.get_lat_lng) to [lat, lng].
Uses the GeoNames cities1000 dump (offline after download), matching the
city name plus state/province so a same-named city elsewhere is rejected.
"""
import argparse
import csv
import io
import json
import re
import urllib.request
import zipfile
from pathlib import Path

BASE = Path(__file__).parent.parent
DATA = BASE / "cathy_data"
CSV_PATH = DATA / "usa_fencing_all_tournaments.csv"
CACHE = DATA / "city_coords.json"
GEONAMES_URL = "https://download.geonames.org/export/dump/cities1000.zip"
CA_PROVINCES = {"AB", "BC", "MB", "NB", "NL", "NS", "NT", "NU", "ON", "PE", "QC", "SK", "YT"}
# Common source typos / shorthand seen in USA Fencing location strings.
ALIASES = {
    "portalnd": "portland",
    "south roylaton": "south royalton",
    "liberyville": "libertyville",
    "wood ridge": "wood-ridge",
    "portchester": "port chester",
    "slc": "salt lake city",
    "st john": "st. john",
}


def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", str(s or "").lower()).strip()


def candidate_cities(raw):
    raw = str(raw or "").strip()
    raw_clean = re.sub(r"\([^)]*\)", " ", raw).replace("&", " and ")
    raw_clean = re.sub(r"\s+", " ", raw_clean).strip()
    cleaned = re.sub(r"\s+-\s+.*$", "", raw_clean).strip()
    raw_words = raw_clean.split()
    words = cleaned.split()
    out = []

    def add(q):
        q = norm(q)
        q = ALIASES.get(q, q)
        if q and q not in out:
            out.append(q)

    if len(raw_words) >= 2:
        add(" ".join(raw_words[-2:]))
    if raw_words:
        add(raw_words[-1])
    add(raw)
    add(cleaned)
    if len(words) >= 2:
        add(" ".join(words[-2:]))
    if words:
        add(words[-1])
    if len(words) >= 4:
        add(" ".join(words[:-2]))
    return out


def load_geonames():
    cache_file = Path(__import__("tempfile").gettempdir()) / "geonames_cities1000.zip"
    if not cache_file.exists():
        data = urllib.request.urlopen(GEONAMES_URL, timeout=120).read()
        cache_file.write_bytes(data)
    z = zipfile.ZipFile(cache_file)
    index = {}
    with z.open("cities1000.txt") as f:
        for line in f:
            p = line.decode("utf-8").rstrip("\n").split("\t")
            if len(p) < 15 or p[8] not in ("US", "CA"):
                continue
            cc, admin1, name = p[8], p[10], p[1]
            pop = int(p[14] or 0)
            key = (cc, admin1, norm(name))
            cur = index.get(key)
            if cur is None or pop > cur[0]:
                index[key] = (pop, float(p[4]), float(p[5]))
    return index


def main():
    ap = argparse.ArgumentParser()
    args = ap.parse_args()
    if not CSV_PATH.exists():
        print("CSV missing:", CSV_PATH)
        return 0
    index = load_geonames()
    coords = json.loads(CACHE.read_text(encoding="utf-8")) if CACHE.exists() else {}
    rows = list(csv.DictReader(open(CSV_PATH, encoding="utf-8-sig")))
    pairs = []
    for r in rows:
        state = (r.get("state") or "").strip()
        if not state:
            continue
        city = (r.get("location") or "").split(",")[0].strip().strip('"')
        if city and (city, state) not in pairs:
            pairs.append((city, state))
    # Existing tournament records in the HTML may cover older cities no longer in the CSV.
    html_path = BASE / "fencing_tournament_helper.html"
    if html_path.exists():
        try:
            import json5
            html = html_path.read_text(encoding="utf-8-sig")
            start = html.find("const TOURNAMENTS = [")
            if start >= 0:
                i = start + len("const TOURNAMENTS = [")
                bracket = 1
                while i < len(html) and bracket > 0:
                    if html[i] == "[":
                        bracket += 1
                    elif html[i] == "]":
                        bracket -= 1
                    i += 1
                existing = json5.loads("[" + html[start + len("const TOURNAMENTS = ["):i - 1] + "]")
                for e in existing:
                    city = str(e.get("city") or "").strip()
                    state = str(e.get("state") or "").strip()
                    if city and state and (city, state) not in pairs:
                        pairs.append((city, state))
        except Exception:
            pass

    added = 0
    missing = []
    for city, state in pairs:
        key = f"{city}, {state}"
        if key in coords:
            continue
        cc = "CA" if state in CA_PROVINCES else "US"
        hit = None
        for cand in candidate_cities(city):
            rec = index.get((cc, state, cand))
            if rec:
                hit = rec
                break
        if hit:
            coords[key] = [round(hit[1], 3), round(hit[2], 3)]
            added += 1
        else:
            missing.append(key)
    CACHE.write_text(json.dumps(coords, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"city_coords: {len(coords)} total (+{added}), {len(missing)} unresolved")
    if missing:
        print("unresolved:", ", ".join(missing))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
