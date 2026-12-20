#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Match USA Fencing tournaments to FencingTimeLive pages and fetch the event schedule.

Login credentials come from env vars FENCINGTIME_EMAIL / FENCINGTIME_PASSWORD.
If they are missing the script exits quietly (so local runs / forks still work).

Output: cathy_data/fencingtime.json
  { "updated_at": ...,
    "tournaments": { "<usa tournament id>": {
        "ftl_id", "ftl_url", "name", "score",
        "events": { "Y14WF": {"name","date","time","status","count","event_id","url"}, ... },
        "fetched_at" } } }
"""
import argparse
import json
import os
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher
from pathlib import Path

import requests
from bs4 import BeautifulSoup

try:
    import json5
except Exception:
    json5 = None

BASE = Path(__file__).parent.parent
HTML = BASE / "fencing_tournament_helper.html"
OUT = BASE / "cathy_data" / "fencingtime.json"
FTL = "https://www.fencingtimelive.com"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}
CATHY_CODES = ("Y8WF", "Y10WF", "Y12WF", "Y14WF", "CDTWF", "JNRWF")


def load_tournaments(html_path):
    text = html_path.read_text(encoding="utf-8")
    marker = "const TOURNAMENTS = ["
    start = text.find(marker)
    if start < 0:
        raise ValueError("Could not find TOURNAMENTS array in HTML")
    start += len(marker)
    i = start
    bracket = 1
    while i < len(text) and bracket > 0:
        c = text[i]
        if c == "[":
            bracket += 1
        elif c == "]":
            bracket -= 1
        i += 1
    array_text = text[start:i - 1]
    if json5 is not None:
        return json5.loads("[" + array_text + "]")
    return json.loads("[" + array_text + "]")


def login(session):
    email = os.environ.get("FENCINGTIME_EMAIL")
    password = os.environ.get("FENCINGTIME_PASSWORD")
    if not email or not password:
        return False
    r = session.get(FTL + "/account/login", timeout=30)
    m = re.search(r'name="csrf_token" content="([^"]+)"', r.text)
    if not m:
        raise RuntimeError("FencingTimeLive csrf token not found")
    r2 = session.post(
        FTL + "/login",
        data={"username": email, "password": password, "r": FTL},
        headers={"x-csrf-token": m.group(1)},
        timeout=30,
    )
    if r2.status_code != 200 or r2.text.strip() not in ("/", ""):
        raise RuntimeError(f"FencingTimeLive login failed: {r2.status_code}")
    return True


def norm(s):
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


def search_ftl(session, name, start, end):
    from_d = (date.fromisoformat(start) - timedelta(days=3)).isoformat()
    to_d = (date.fromisoformat(end or start) + timedelta(days=3)).isoformat()
    r = session.get(
        FTL + "/tournaments/search/data/advanced",
        params={"tname": name, "country": "", "state": "", "city": "", "from": from_d, "to": to_d},
        headers={"X-Requested-With": "XMLHttpRequest", "Referer": FTL + "/tournaments/search/advanced"},
        timeout=40,
    )
    if r.status_code != 200:
        return []
    try:
        data = r.json()
    except Exception:
        return []
    return data if isinstance(data, list) else []


def pick_match(t, results):
    best, best_score = None, 0.0
    t0 = date.fromisoformat(t["start"])
    t1 = date.fromisoformat(t.get("end") or t["start"])
    nt = norm(t.get("name", ""))
    for it in results:
        try:
            f0 = date.fromisoformat(it["start"][:10])
        except Exception:
            continue
        if not (t0 - timedelta(days=2) <= f0 <= t1 + timedelta(days=2)):
            continue
        nf = norm(it.get("name", ""))
        score = SequenceMatcher(None, nt, nf).ratio()
        if nt and nf and (nt in nf or nf in nt) and min(len(nt), len(nf)) >= 8:
            score = max(score, 0.9)
        if score > best_score:
            best, best_score = it, score
    if best and best_score >= 0.72:
        return best, best_score
    return None, 0.0


def event_code(name):
    n = re.sub(r"\s+", " ", (name or "").lower().replace("\u2019", "'")).strip()
    if "women" not in n or "foil" not in n:
        return None
    m = re.search(r"\by-?\s*(\d+)\b", n)
    if m:
        return f"Y{m.group(1)}WF"
    if n.startswith("cadet"):
        return "CDTWF"
    if n.startswith("junior"):
        return "JNRWF"
    return None


def parse_schedule(html):
    soup = BeautifulSoup(html, "html.parser")
    main = soup.find(id="mainContent") or soup
    cur_date = ""
    events = []
    for el in main.find_all(["h5", "table"]):
        if el.name == "h5":
            txt = el.get_text(" ", strip=True)
            try:
                cur_date = datetime.strptime(txt, "%A %B %d, %Y").date().isoformat()
            except Exception:
                cur_date = ""
            continue
        if "scheduleTable" not in (el.get("class") or []):
            continue
        for tr in el.find_all("tr"):
            tds = tr.find_all("td")
            if len(tds) < 3:
                continue
            tm = tds[0].get_text(" ", strip=True)
            link = tds[1].find("a")
            nm = tds[1].get_text(" ", strip=True)
            st_raw = tds[2].get_text(" ", strip=True)
            cnt = None
            m = re.search(r"\((\d+)\s+competitors?\)", st_raw)
            if m:
                cnt = int(m.group(1))
            st = re.sub(r"\s*\(\d+\s+competitors?\)", "", st_raw).strip()
            eid = ""
            if link and "/events/" in (link.get("href") or ""):
                eid = link["href"].rstrip("/").split("/")[-1]
            events.append({
                "name": nm,
                "date": cur_date,
                "time": tm,
                "status": st,
                "count": cnt,
                "event_id": eid,
                "url": (FTL + link["href"]) if link and link.get("href", "").startswith("/") else "",
            })
    return events


def fetch_schedule(session, ftl_id):
    r = session.get(f"{FTL}/tournaments/eventSchedule/{ftl_id}", timeout=40)
    if r.status_code != 200:
        return None
    if "/account/login" in r.url:
        raise RuntimeError("FencingTimeLive session expired")
    return parse_schedule(r.text)


def candidates(tournaments, today, days_ahead, days_back):
    lo = today - timedelta(days=days_back)
    hi = today + timedelta(days=days_ahead)
    out = []
    for t in tournaments:
        try:
            s = date.fromisoformat(t.get("start", ""))
        except Exception:
            continue
        if lo <= s <= hi:
            out.append(t)
    return out


def load_existing(path):
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"updated_at": "", "tournaments": {}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days-ahead", type=int, default=21)
    ap.add_argument("--days-back", type=int, default=14)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    session = requests.Session()
    session.headers.update(HEADERS)
    if not login(session):
        print("FENCINGTIME_EMAIL / FENCINGTIME_PASSWORD not set; skipping FencingTimeLive.")
        return

    today = date.today()
    tournaments = load_tournaments(HTML)
    cands = candidates(tournaments, today, args.days_ahead, args.days_back)
    print(f"Candidates in window: {len(cands)}")

    data = load_existing(OUT)
    entries = data.setdefault("tournaments", {})
    matched = 0
    for idx, t in enumerate(cands):
        tid = t.get("id")
        name = t.get("name", "")
        if not tid or not name:
            continue
        existing = entries.get(tid)
        if (not args.force and existing and existing.get("ftl_id")
                and (existing.get("fetched_at") or "")[:10] == today.isoformat()):
            continue
        results = search_ftl(session, name, t["start"], t.get("end") or t["start"])
        if not results:
            short = re.sub(r"[\(\[].*?[\)\]]", " ", name)
            short = re.sub(r"[^A-Za-z0-9 ]+", " ", short).strip()
            if short and short != name:
                results = search_ftl(session, short, t["start"], t.get("end") or t["start"])
        best, score = pick_match(t, results)
        time.sleep(0.2)
        if not best:
            continue
        ftl_id = best["id"]
        sched = fetch_schedule(session, ftl_id)
        time.sleep(0.2)
        if sched is None:
            continue
        ev = {}
        for e in sched:
            code = event_code(e["name"])
            if code in CATHY_CODES:
                ev[code] = {k: e[k] for k in ("name", "date", "time", "status", "count", "event_id", "url")}
        entries[tid] = {
            "ftl_id": ftl_id,
            "ftl_url": f"{FTL}/tournaments/eventSchedule/{ftl_id}",
            "name": best.get("name", ""),
            "score": round(score, 3),
            "events": ev,
            "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        matched += 1
        print(f"  matched {name!r} -> {best.get('name')!r} ({score:.2f}) events={sorted(ev)}")

    data["updated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Saved {len(entries)} FencingTimeLive matches to {OUT} (new/updated {matched})")


if __name__ == "__main__":
    main()
