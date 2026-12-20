#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Fetch FencingTracker event entrant tables (Rank / Club / Rating / Strength /
Conservative Estimate) for tournaments that have a FencingTracker link.

Writes cathy_data/tracker_ratings.json keyed by tracker event URL, matched by
USA Fencing member number (the /p/<member#>/... fencer link).
"""
import json
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
import lxml.html as lh

BASE = Path(__file__).parent.parent
LINKS = BASE / "cathy_data" / "tracker_links.json"
OUT = BASE / "cathy_data" / "tracker_ratings.json"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
TTL_HOURS = 12


def log(msg):
    print(msg, flush=True)


def parse_tracker_table(html):
    """Return {member_num: {n, r, s, c, g}} from the event's ranking table."""
    try:
        doc = lh.fromstring(html)
    except Exception:
        return {}
    for tb in doc.xpath("//table"):
        head = " ".join(" ".join(tb.xpath(".//thead//th//text()")).split()).lower()
        if "strength" not in head:
            continue
        out = {}
        for tr in tb.xpath(".//tbody/tr"):
            tds = tr.xpath("./td")
            if len(tds) < 5:
                continue
            link = tds[1].xpath(".//a/@href")
            href = link[0] if link else ""
            m = re.search(r"/p/(\d+)/", href)
            if not m:
                continue
            member = m.group(1)

            def num(td):
                v = td.get("data-ranking-value")
                if v is None:
                    v = " ".join(td.text_content().split())
                try:
                    return float(v)
                except Exception:
                    return None

            rank = num(tds[0])
            strength = num(tds[4])
            cons = num(tds[5]) if len(tds) > 5 else None
            rating = " ".join(tds[3].text_content().split()) if len(tds) > 3 else ""
            name = " ".join(tds[1].text_content().split())
            rec = {"n": name}
            if rank is not None:
                rec["r"] = int(rank)
            if strength is not None:
                rec["s"] = int(round(strength))
            if cons is not None:
                rec["c"] = round(cons, 2)
            if rating:
                rec["g"] = rating
            out[member] = rec
        return out
    return {}


def fetch_event(url):
    for attempt in range(3):
        try:
            r = requests.get(url, headers={"User-Agent": UA}, timeout=45)
            if r.status_code == 200:
                return r.text
            log(f"  WARN {url}: HTTP {r.status_code}")
        except Exception as e:
            log(f"  WARN {url}: {e}")
        time.sleep(1 + attempt)
    return None


def main():
    if not LINKS.exists():
        log("no tracker_links.json")
        return 0
    links = json.loads(LINKS.read_text(encoding="utf-8"))
    urls = sorted({u for d in links.values() if isinstance(d, dict) for u in d.values() if u})

    prev = {"updated_at": "", "events": {}}
    if OUT.exists():
        try:
            prev = json.loads(OUT.read_text(encoding="utf-8"))
        except Exception:
            pass
    events = prev.get("events") or {}
    now = datetime.now(timezone.utc)

    fetched = 0
    for url in urls:
        old = events.get(url) or {}
        ts = old.get("fetched_at")
        if ts:
            try:
                if now - datetime.fromisoformat(ts.replace("Z", "+00:00")) < timedelta(hours=TTL_HOURS):
                    continue
            except Exception:
                pass
        html = fetch_event(url)
        if not html:
            continue
        by_member = parse_tracker_table(html)
        if by_member:
            events[url] = {
                "fetched_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "count": len(by_member),
                "by_member": by_member,
            }
            fetched += 1
        time.sleep(0.4)

    # prune URLs no longer referenced
    for url in list(events.keys()):
        if url not in urls:
            events.pop(url, None)

    out = {
        "updated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "events": events,
    }
    OUT.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    log(f"Tracker events: {len(events)} / {len(urls)} URLs (fetched {fetched}) -> {OUT}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        log(f"WARN: fetch_tracker failed: {e}")
        sys.exit(0)
