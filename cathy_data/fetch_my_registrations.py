#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Sync Cathy's own USA Fencing registration / waitlist status into
cathy_data/my_registrations.json.

Sources (all logged in as Cathy):
  * /dashboards/fencer/registered/ajax  -> approved tournament ids
  * waitlist notifications on /my/schedules -> recent waitlist tournament ids
  * previous my_registrations.json "tracking" ids (upcoming only)
Each candidate's tournament detail page is parsed for
event_registration_entries / waitlisted_event_entries.
"""
import json
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

try:
    import json5
except Exception:
    json5 = None

BASE = Path(__file__).parent.parent
HTML = BASE / "fencing_tournament_helper.html"
OPEN_DATA = BASE / "cathy_data" / "open_data.json"
OUT = BASE / "cathy_data" / "my_registrations.json"
HOST = "https://member.usfencing.org"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
VANCOUVER_TZ = timezone(timedelta(hours=-8))  # PST; good enough for date filtering


def log(msg):
    print(msg, flush=True)


def extract_tournaments():
    """Read TOURNAMENTS from the app HTML -> {usa_fencing_id: meta}."""
    text = HTML.read_text(encoding="utf-8")
    marker = "const TOURNAMENTS = ["
    start = text.find(marker)
    if start < 0:
        return {}
    start += len(marker)
    i = start
    depth = 1
    in_str = None
    esc = False
    while i < len(text) and depth > 0:
        c = text[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == in_str:
                in_str = None
        else:
            if c in "\"'":
                in_str = c
            elif c == "[":
                depth += 1
            elif c == "]":
                depth -= 1
        i += 1
    array_text = text[start:i - 1]
    try:
        tours = json5.loads("[" + array_text + "]") if json5 else json.loads("[" + array_text + "]")
    except Exception as e:
        log(f"WARN: cannot parse TOURNAMENTS: {e}")
        return {}
    out = {}
    for t in tours:
        m = re.search(r"/details/tournaments/(\d+)", t.get("url") or "")
        if not m:
            continue
        out[m.group(1)] = {
            "id": t.get("id"),
            "name": t.get("name"),
            "start": t.get("start"),
            "end": t.get("end"),
        }
    return out


def get_credentials():
    try:
        data = json.loads(OPEN_DATA.read_text(encoding="utf-8"))
    except Exception as e:
        log(f"WARN: cannot read open_data.json: {e}")
        return None
    for g in data.get("groups", []):
        for it in g.get("items", []):
            if (it.get("name") or "").startswith("USA Fencing") and it.get("user") and it.get("pass"):
                return it["user"], it["pass"]
    return None


def login(session, user, password):
    r = session.get(HOST + "/login", timeout=40)
    m = re.search(r'name="_token"\s+value="([^"]+)"', r.text)
    token = m.group(1) if m else ""
    r2 = session.post(
        HOST + "/login",
        data={"_token": token, "username": user, "password": password},
        timeout=40,
        headers={"Referer": HOST + "/login"},
    )
    ok = r2.status_code == 200 and "/login" not in r2.url
    log(f"USA Fencing login: status={r2.status_code} ok={ok}")
    return ok


def extract_array(s, start):
    depth = 0
    in_str = False
    esc = False
    for j in range(start, len(s)):
        c = s[j]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
        else:
            if c == '"':
                in_str = True
            elif c in "[{":
                depth += 1
            elif c in "]}":
                depth -= 1
                if depth == 0:
                    return s[start:j + 1]
    return None


def find_json_arrays(html, key):
    marker = '"' + key + '":'
    pos = 0
    while True:
        i = html.find(marker, pos)
        if i < 0:
            return
        pos = i + len(marker)
        raw = extract_array(html, pos)
        if not raw:
            continue
        try:
            arr = json.loads(raw)
        except Exception:
            continue
        if isinstance(arr, list):
            yield arr


def discover_candidates(session, upcoming, prev):
    ids = set()

    # 1) approved registrations from the dashboard ajax card
    try:
        r = session.get(
            HOST + "/dashboards/fencer/registered/ajax",
            timeout=40,
            headers={"X-Requested-With": "XMLHttpRequest", "Referer": HOST + "/my/dashboard"},
        )
        if r.status_code == 200:
            for tid in re.findall(r"/details/tournaments/(\d+)", r.text):
                ids.add(tid)
    except Exception as e:
        log(f"WARN: registered/ajax failed: {e}")

    # 2) waitlist notifications
    try:
        r = session.get(HOST + "/my/schedules", timeout=40)
        if r.status_code == 200:
            try:
                from bs4 import BeautifulSoup
                soup = BeautifulSoup(r.text, "html.parser")
                for item in soup.select(".notification-item"):
                    subj = item.select_one(".subject")
                    text = subj.get_text(" ", strip=True) if subj else item.get_text(" ", strip=True)
                    if "waitlist" not in text.lower():
                        continue
                    a = item.find("a", href=re.compile(r"/details/tournaments/(\d+)"))
                    if a:
                        m = re.search(r"/details/tournaments/(\d+)", a.get("href") or "")
                        if m:
                            ids.add(m.group(1))
            except ImportError:
                for m in re.finditer(r"Waitlist[^<]{0,200}?/details/tournaments/(\d+)", r.text):
                    ids.add(m.group(1))
    except Exception as e:
        log(f"WARN: schedules/notifications failed: {e}")

    # 3) previously tracked ids
    for tid in prev.get("tracking") or []:
        ids.add(str(tid))
    for tid in (prev.get("tournaments") or {}).keys():
        ids.add(str(tid))

    # only upcoming tournaments that exist in the app
    out = sorted(tid for tid in ids if tid in upcoming and (upcoming[tid].get("end") or upcoming[tid].get("start") or "") >= datetime.now(timezone.utc).astimezone(VANCOUVER_TZ).strftime("%Y-%m-%d"))
    log(f"Candidates ({len(out)}): {out}")
    return out


def parse_tournament_entries(html, tid, meta):
    event_map = {}
    for m in re.finditer(
        r'\{"id":(\d+),"tournament_id":(\d+),"type_id":\d+,[^{}]*?"event_code":"([A-Z0-9]+)"',
        html,
    ):
        event_map[m.group(1)] = m.group(3)

    records = {}
    for key in ("event_registration_entries", "waitlisted_event_entries"):
        for arr in find_json_arrays(html, key):
            for e in arr:
                if not isinstance(e, dict):
                    continue
                eid = e.get("id")
                if eid is None:
                    continue
                rec = records.setdefault(eid, {})
                for k, v in e.items():
                    if k == "event" and isinstance(v, dict):
                        rec["_event"] = v
                    elif v is not None and k not in rec:
                        rec[k] = v
                    elif k == "event_id" and v is not None:
                        rec[k] = v

    events = []
    for rec in records.values():
        label = rec.get("status_label") or ""
        low = label.lower()
        withdrawn = bool(rec.get("withdrawn")) or "withdraw" in low
        if withdrawn:
            continue
        ev_obj = rec.get("_event") or {}
        code = ev_obj.get("event_code") or event_map.get(str(rec.get("event_id"))) or ""
        pos = rec.get("waitlist")
        try:
            pos = int(pos) if pos not in (None, "", 0, "0") else None
        except Exception:
            pos = None
        if pos is not None or "waitlist" in low or rec.get("status_id") == 4:
            events.append({
                "event_id": rec.get("event_id"),
                "code": code,
                "status": "waitlist",
                "position": pos,
                "label": label,
            })
        elif rec.get("status_id") == 1 or low in ("approved", "paid", "registered", "complete"):
            events.append({
                "event_id": rec.get("event_id"),
                "code": code,
                "status": "registered",
                "position": None,
                "label": label,
            })

    if not events:
        return None
    status = "registered" if any(e["status"] == "registered" for e in events) else "waitlist"
    events.sort(key=lambda e: (e["status"] != "registered", e["code"]))
    return {
        "name": meta.get("name"),
        "start": meta.get("start"),
        "end": meta.get("end"),
        "status": status,
        "events": events,
    }


def fmt_events(info):
    parts = []
    for e in info.get("events") or []:
        if e.get("status") == "waitlist":
            parts.append(f"{e.get('code')} 等位 #{e.get('position')}")
        else:
            parts.append(f"{e.get('code')} 已报名")
    return ", ".join(parts)


def main():
    upcoming = extract_tournaments()
    if not upcoming:
        log("WARN: no tournaments in HTML, aborting")
        return 0

    prev = {}
    if OUT.exists():
        try:
            prev = json.loads(OUT.read_text(encoding="utf-8"))
        except Exception:
            prev = {}

    creds = get_credentials()
    if not creds:
        log("WARN: USA Fencing credentials not found in open_data.json")
        return 0

    session = requests.Session()
    session.headers.update({"User-Agent": UA})
    try:
        if not login(session, creds[0], creds[1]):
            log("WARN: login failed, keeping previous my_registrations.json")
            return 0
    except Exception as e:
        log(f"WARN: login error: {e}")
        return 0

    candidates = discover_candidates(session, upcoming, prev)
    prev_tourns = prev.get("tournaments") or {}
    results = {}
    for tid in candidates:
        try:
            time.sleep(0.3)
            r = session.get(
                f"{HOST}/details/tournaments/{tid}",
                timeout=40,
                headers={"Referer": HOST + "/my/schedules"},
            )
            if r.status_code != 200:
                log(f"  {tid}: HTTP {r.status_code}")
                if tid in prev_tourns:
                    results[tid] = prev_tourns[tid]
                continue
            info = parse_tournament_entries(r.text, tid, upcoming[tid])
            if info:
                info["fetched_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                results[tid] = info
                log(f"  {tid} {upcoming[tid].get('name')}: {info['status']} | {fmt_events(info)}")
            elif tid in prev_tourns and (prev_tourns[tid].get("status") in ("registered", "waitlist")):
                log(f"  {tid} {upcoming[tid].get('name')}: no active entries anymore -> cleared")
            else:
                log(f"  {tid} {upcoming[tid].get('name')}: no active entries")
        except Exception as e:
            log(f"  {tid}: ERROR {e}")
            if tid in prev_tourns:
                results[tid] = prev_tourns[tid]

    out = {
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": "member.usfencing.org",
        "tournaments": results,
        "tracking": candidates,
    }
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    log(f"Wrote {OUT} ({len(results)} active tournaments)")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        log(f"WARN: fetch_my_registrations failed: {e}")
        sys.exit(0)
