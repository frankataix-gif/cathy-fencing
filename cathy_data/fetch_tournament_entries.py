#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Fetch per-event entrant counts and names from USA Fencing tournament detail pages.
Only events relevant to Cathy: Y12 Women Foil (Y12WF), Y14 Women Foil (Y14WF),
Cadet Women Foil (CDTWF), Junior Women Foil (JNRWF).

Reads TOURNAMENTS from fencing_tournament_helper.html, writes/updates entry_counts.json cache.
"""
import argparse
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone, timedelta
from pathlib import Path

import requests
import lxml.html as lh

try:
    import json5
except Exception:
    json5 = None

BASE = Path(__file__).parent.parent
HTML = BASE / "fencing_tournament_helper.html"
CACHE = BASE / "cathy_data" / "entry_counts.json"
LINKS = BASE / "cathy_data" / "live_links.json"
CLASS_CHANGES = BASE / "cathy_data" / "class_changes.json"

TARGET_CODES = {"Y12WF", "Y14WF", "CDTWF", "JNRWF"}
# 女子花剑里 Cathy 可能报名的组别（Y14 / Cadet / Junior / Division I、IA、II、III）
WF_ELIGIBLE_CODES = {"Y14WF", "CDTWF", "JNRWF", "DV1WF", "DV2WF", "DV3WF", "D1AWF"}
REQUEST_DELAY = 0.25

RATING_RE = re.compile(r"^[A-EU]\d{0,2}$")
CLASS_LEVEL = {"A": 5, "B": 4, "C": 3, "D": 2, "E": 1}


def class_rank(raw):
    """A4 > A3 > A2 > A1 > B4 ... > E1；Not Rated / 空 = 0。"""
    s = (raw or "").strip().upper()
    if not s or "NOT RATED" in s:
        return 0
    m = re.fullmatch(r"([A-E])(\d?)", s)
    if not m:
        return 0
    return CLASS_LEVEL[m.group(1)] * 10 + int(m.group(2) or 0)


def decode_flag(txt):
    """🇺🇸 这类国旗 emoji -> 'US'；不是国旗返回 ''。"""
    t = (txt or "").strip()
    if len(t) == 2 and all(0x1F1E6 <= ord(c) <= 0x1F1FF for c in t):
        return "".join(chr(ord(c) - 0x1F1E6 + ord("A")) for c in t)
    return ""


def load_class_changes():
    if CLASS_CHANGES.exists():
        try:
            data = json.loads(CLASS_CHANGES.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("changes", {})
                return data
        except Exception:
            pass
    return {"updated_at": "", "changes": {}}


def save_class_changes(store):
    store["updated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    CLASS_CHANGES.write_text(json.dumps(store, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def record_class_changes(store, tid, name, url, old_entry, new_entry):
    """对比前后两次抓取的组别级别（Possible A2 等），记录升级/变化历史。"""
    old_classes = (old_entry or {}).get("classes") or {}
    new_classes = (new_entry or {}).get("classes") or {}
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    cur_t = store["changes"].get(tid) or {}
    pending = {}
    for code in sorted(TARGET_CODES):
        oc = (old_classes.get(code) or "").strip()
        nc = (new_classes.get(code) or "").strip()
        if not oc or not nc or oc == nc:
            continue
        cur = cur_t.get(code) or {}
        if cur.get("cur") == nc:
            continue
        hist = list(cur.get("hist") or [])
        hist.append({"c": nc, "at": now})
        pending[code] = {
            "cur": nc,
            "prev": oc,
            "at": now,
            "up": class_rank(nc) > class_rank(oc),
            "hist": hist[-10:],
        }
    if not pending:
        return False
    rec_t = store["changes"].setdefault(tid, {})
    if name:
        rec_t["name"] = name
    if url:
        rec_t["url"] = url
    rec_t.update(pending)
    return True


def extract_tournaments_from_html(html_path):
    """Robustly extract the TOURNAMENTS JS array using bracket counting and json5."""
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
    if json5:
        return json5.loads("[" + array_text + "]")
    # Fallback: use json by converting unquoted keys (simple, may fail on complex data)
    return json.loads("[" + array_text + "]")


def load_cache():
    if CACHE.exists():
        try:
            return json.loads(CACHE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_cache(cache):
    CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")


def load_links():
    if LINKS.exists():
        try:
            return json.loads(LINKS.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_links(links):
    LINKS.write_text(json.dumps(links, ensure_ascii=False, indent=2), encoding="utf-8")


MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}

DEADLINE_LABELS = {
    "Registration Opens": "reg_open",
    "Entry Deadline": "entry_deadline",
    "Late Entry Deadline": "late_entry_deadline",
}


def _parse_usa_date(txt):
    """'Dec 28, 2026 11:59pm PST' -> '2026-12-28'."""
    m = re.search(r"([A-Za-z]{3})\s+(\d{1,2}),\s*(\d{4})", txt or "")
    if not m:
        return ""
    mon = MONTHS.get(m.group(1).lower())
    if not mon:
        return ""
    return f"{m.group(3)}-{mon:02d}-{int(m.group(2)):02d}"


def parse_deadlines(detail_html):
    """从详情页 Timeline 解析报名相关截止日（只保留日期，太平洋时间）。"""
    out = {}
    try:
        doc = lh.fromstring(detail_html)
    except Exception:
        return out
    for d in doc.xpath('//div[contains(@class, "deadline")]'):
        txt = " ".join(d.text_content().split())
        for label, key in DEADLINE_LABELS.items():
            if txt.startswith(label + " "):
                dt = _parse_usa_date(txt[len(label):])
                if dt:
                    out[key] = dt
    return out


def parse_live_url(html):
    try:
        doc = lh.fromstring(html)
    except Exception:
        return None
    fallback = None
    for a in doc.xpath("//a"):
        href = a.get("href", "")
        text = a.text_content().strip()
        if "fencingtimelive.com/tournaments/eventSchedule/" in href:
            return href
        if re.search(r"fencingtimelive\.com/\?t=\d+", href):
            return href
        if not fallback and "fencingtimelive.com" in href.lower():
            if "live" in text.lower() or "result" in text.lower() or re.match(r"^(https?://)?(www\.)?fencingtimelive\.com/?$", href):
                fallback = href
    return fallback


def fetch(url, is_json=False):
    try:
        resp = requests.get(url, timeout=30, headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            )
        })
        resp.raise_for_status()
        if is_json:
            return resp.json()
        return resp.text
    except Exception as e:
        print(f"ERROR fetching {url}: {e}", file=sys.stderr)
        return None


def parse_event_info(detail_html):
    """Parse a detail page and return ({code: {count, event_id}} for target events, wf_events)."""
    try:
        doc = lh.fromstring(detail_html)
    except Exception:
        return None
    events = doc.xpath('//div[contains(@class, "contested-event")]')
    info = {}
    wf_events = set()
    found_any = False
    for ev in events:
        name_nodes = ev.xpath('.//span[@class="name"]/text()')
        count_nodes = ev.xpath('.//span[@class="entrant-count mono"]/text()')
        if not name_nodes or not count_nodes:
            continue
        name = " ".join(name_nodes[0].split())
        m = re.search(r"\(([A-Z0-9]+)\)", name)
        if not m:
            continue
        code = m.group(1)
        if code in WF_ELIGIBLE_CODES:
            wf_events.add(code)
        if code not in TARGET_CODES:
            continue
        try:
            count = int(count_nodes[0].strip())
        except Exception:
            continue
        # event_id from the contested-event div, fallback to the view-entrants button
        event_id = ev.get("data-event_id")
        if not event_id:
            btn = ev.xpath('.//a[contains(@class, "js-evt-viewEntrants")]')
            if btn:
                event_id = btn[0].get("data-event_id")
        # 赛事级别（USA Fencing 预估）: e.g. "Possible A2" / "Possible C2" / "Possible Not Rated"
        rating = ""
        rating_nodes = ev.xpath('.//a[contains(@href, "age-classification-eligibility")]')
        if rating_nodes:
            rating = " ".join(rating_nodes[0].text_content().split())
            rating = re.sub(r"^Possible\s+", "", rating).strip()
        # 名额：是否限制报名人数 + Open Spots（0 = 已满，只能等位）
        cap = False
        open_spots = None
        for d in ev.xpath('.//div[contains(@class, "smaller")]'):
            dtxt = " ".join(d.text_content().split())
            m2 = re.fullmatch(r"(\d+)\s+Open Spots", dtxt)
            if m2:
                open_spots = int(m2.group(1))
            if "registration cap" in dtxt.lower():
                cap = True
        if not cap and "registration cap" in " ".join(ev.text_content().split()).lower():
            cap = True
        info[code] = {"count": count, "event_id": event_id, "rating": rating, "cap": cap, "open": open_spots}
        found_any = True
    wf_list = sorted(wf_events)
    if not found_any:
        return ({code: {"count": 0, "event_id": None, "rating": "", "cap": False, "open": None} for code in TARGET_CODES}, wf_list)
    # ensure all target codes present
    for code in TARGET_CODES:
        if code not in info:
            info[code] = {"count": 0, "event_id": None, "rating": "", "cap": False, "open": None}
    return info, wf_list


def parse_entrant_names(entrants_table_html):
    """Parse the entrants table HTML and return a list of
    {name, club, division, member_num, status, rating, country?}."""
    try:
        doc = lh.fromstring(entrants_table_html)
    except Exception:
        return []
    rows = doc.xpath("//tbody/tr")
    names = []
    for tr in rows:
        name_nodes = tr.xpath('.//h4[contains(@class, "thin")]/text()')
        if not name_nodes:
            continue
        name = " ".join(name_nodes[0].split())
        club = tr.get("data-club", "")
        division = tr.get("data-division", "")
        rating = ""
        country = ""
        tds = tr.xpath("./td")
        if tds:
            td0 = tds[0]
            # 姓名下面一行：<strong>A26</strong> <small>🇺🇸</small>
            for s in td0.xpath(".//strong/text()"):
                r = s.strip().upper()
                if RATING_RE.match(r):
                    rating = r
                    break
            for s in td0.xpath(".//small/text()"):
                cc = decode_flag(s)
                if cc:
                    country = cc
                    break
        member_num = ""
        status = ""
        # the small text in the third column: #123456\nApproved
        smalls = tr.xpath('.//small[@class="text-muted"]/text()')
        for txt in smalls:
            txt = txt.strip()
            if not txt:
                continue
            if txt.startswith('#') or '\n' in txt:
                if '\n' in txt:
                    member_num, status = txt.split('\n', 1)
                    status = status.strip()
                else:
                    member_num = txt
                break
        member_num = member_num.replace('#', '').strip()
        rec = {
            "name": name,
            "club": club,
            "division": division,
            "member_num": member_num,
            "status": status,
            "rating": rating,
        }
        if country and country != "US":
            rec["country"] = country
        names.append(rec)
    return names


def fetch_entrant_names(base_url, event_id):
    if not base_url or not event_id:
        return []
    eurl = f"{base_url}/entrants?event_id={event_id}"
    data = fetch(eurl, is_json=True)
    if not data or not isinstance(data, dict):
        return []
    return parse_entrant_names(data.get("entrants_table", ""))


def cache_is_current(cached):
    """旧格式缓存（缺 deadlines / spots / 选手 rating / 目标组别）需要重新抓取补齐。"""
    if not isinstance(cached, dict):
        return False
    if "deadlines" not in cached or "spots" not in cached or "events" not in cached or "wf_events" not in cached:
        return False
    counts = cached.get("counts")
    if not isinstance(counts, dict) or not TARGET_CODES.issubset(counts.keys()):
        return False
    for arr in (cached.get("names") or {}).values():
        for n in arr or []:
            if isinstance(n, dict) and "rating" not in n:
                return False
    return True


def process_tournament(t, cache, links, ttl_hours, force, fetch_names=True):
    url = t.get("url")
    tid = t.get("id")
    status = t.get("status", "")
    if not url or not tid:
        return None
    # Skip tournaments that are not yet open; they won't have entries or live links yet.
    if status == "not_yet_open":
        return tid, None, None

    cached = cache.get(tid)
    now = datetime.now(timezone.utc)
    if not force and cached:
        fetched_at = cached.get("fetched_at")
        if fetched_at:
            try:
                ft = datetime.fromisoformat(fetched_at.replace("Z", "+00:00"))
                if now - ft < timedelta(hours=ttl_hours) and cache_is_current(cached):
                    # Live link is cheap to refresh; if we already have it, keep it.
                    live_url = links.get(tid) if links else None
                    if cached.get("url") != url:
                        cached["url"] = url
                    return tid, cached, live_url
            except Exception:
                pass
    time.sleep(REQUEST_DELAY)
    detail_html = fetch(url)
    if detail_html is None:
        return tid, None, None
    parsed = parse_event_info(detail_html)
    if parsed is None:
        info, wf_events = None, []
    else:
        info, wf_events = parsed
    live_url = parse_live_url(detail_html)
    deadlines = parse_deadlines(detail_html)

    if info is None:
        return tid, None, live_url

    base_url = url.rstrip("/")
    counts = {}
    classes = {}
    names = {}
    spots = {}
    for code in TARGET_CODES:
        counts[code] = info[code]["count"]
        classes[code] = info[code].get("rating", "")
        spots[code] = {"cap": bool(info[code].get("cap")), "open": info[code].get("open")}
        # fetch names only if there are entrants and we have an event_id
        if fetch_names and info[code]["count"] > 0 and info[code]["event_id"]:
            names[code] = fetch_entrant_names(base_url, info[code]["event_id"])
            time.sleep(0.1)
        else:
            names[code] = []

    total = sum(counts.values())
    entry = {
        "fetched_at": now.isoformat().replace("+00:00", "Z"),
        "url": url,
        "name": t.get("name") or "",
        "counts": counts,
        "classes": classes,
        "names": names,
        "spots": spots,
        # 该赛事在 USA Fencing 详情页上实际存在的目标组别（count 为 0 也算存在）
        "events": [code for code in TARGET_CODES if info[code].get("event_id")],
        # 页面上实际存在的女子花剑可报组别（Y14/Cadet/Junior/Division I,IA,II,III）
        "wf_events": wf_events,
        "total": total,
        "deadlines": deadlines,
    }
    return tid, entry, live_url


def main():
    parser = argparse.ArgumentParser(description="Fetch tournament entry counts and names for Cathy")
    parser.add_argument("--ttl", type=int, default=24, help="Cache TTL in hours")
    parser.add_argument("--workers", type=int, default=8, help="Concurrent fetch workers")
    parser.add_argument("--force", action="store_true", help="Force refetch all")
    parser.add_argument("--limit", type=int, default=0, help="Limit number of tournaments to fetch")
    parser.add_argument("--no-names", action="store_true", help="Skip fetching entrant names (faster)")
    args = parser.parse_args()

    if not HTML.exists():
        print(f"HTML not found: {HTML}")
        return

    tournaments = extract_tournaments_from_html(HTML)
    # Skip not_yet_open tournaments and already-started ones (报名已截止):
    # they have no useful entrant/deadline data to refresh.
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    rows = [t for t in tournaments if t.get("url") and t.get("status") != "not_yet_open"
            and (t.get("start") or "9999-12-31") > today]
    if args.limit:
        rows = rows[:args.limit]

    cache = load_cache()
    links = load_links()
    change_store = load_class_changes()
    changes_dirty = False
    print(f"Tournaments with detail URLs: {len(rows)} | Cache: {len(cache)} | Live links: {len(links)}")

    updated = 0
    live_updated = 0
    errors = 0
    skipped = 0

    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        future_to_id = {
            ex.submit(process_tournament, r, cache, links, args.ttl, args.force, not args.no_names): r
            for r in rows
        }
        for future in as_completed(future_to_id):
            result = future.result()
            if result is None:
                continue
            tid, entry, live_url = result
            if tid is None:
                continue
            if live_url is not None and links.get(tid) != live_url:
                links[tid] = live_url
                live_updated += 1
            if entry is None:
                if tid not in cache:
                    cache[tid] = None
                errors += 1
            else:
                if cache.get(tid) == entry and not args.force:
                    skipped += 1
                else:
                    old = cache.get(tid)
                    if isinstance(old, dict) and old.get("classes") and entry.get("classes"):
                        try:
                            # 只有真的重新抓到数据（old 的 fetched_at 不同）才比较级别变化
                            if record_class_changes(change_store, tid, entry.get("name") or "", entry.get("url") or "", old, entry):
                                changes_dirty = True
                        except Exception as e:
                            print(f"WARN class change {tid}: {e}", flush=True)
                    cache[tid] = entry
                    updated += 1
            if (updated + errors + skipped + live_updated) % 50 == 0:
                save_cache(cache)
                save_links(links)
                print(f"  ... processed {updated + errors + skipped}/{len(rows)}", flush=True)

    save_cache(cache)
    save_links(links)
    if changes_dirty:
        save_class_changes(change_store)
        print(f"Class changes saved to {CLASS_CHANGES}")
    print(f"Done. Entries updated: {updated}, errors: {errors}, skipped: {skipped}, live links updated: {live_updated}")
    print(f"Saved {len(cache)} entries to {CACHE} and {len(links)} live links to {LINKS}")


if __name__ == "__main__":
    main()
