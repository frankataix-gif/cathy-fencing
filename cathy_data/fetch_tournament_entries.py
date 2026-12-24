#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Fetch per-event entrant counts and names from USA Fencing tournament detail pages.
Only events relevant to Cathy: Y12 Women Foil (Y12WF), Y14 Women Foil (Y14WF),
Cadet Women Foil (CDTWF), Junior Women Foil (JNRWF).

Reads TOURNAMENTS from fencing_tournament_helper.html, writes/updates entry_counts.json cache.
"""
import argparse
import html as html_lib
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


# ===== 退款政策解析 =====
# 从 USA Fencing 详情页内嵌的 `var tourneyCart = {...}` JSON 的 description /
# entry_fee_description / registration_welcome_text 等字段里提取退款政策：
# 能否退、截止日期、退款比率 + 原文摘要。
REFUND_SOURCE_FIELDS = (
    "entry_fee_description", "description", "registration_welcome_text",
    "updates", "eligibility_description", "officials_description",
    "transportation_description", "quick_links",
)


def parse_tourney_json(detail_html):
    """提取详情页内嵌的 tourneyCart.tournament 对象（失败返回 None）。"""
    if not detail_html:
        return None
    m = re.search(r"var\s+tourneyCart\s*=\s*", detail_html)
    if not m:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(detail_html, m.end())
        t = obj.get("tournament") if isinstance(obj, dict) else None
        return t if isinstance(t, dict) else None
    except Exception:
        return None


def _refund_strip_md(text):
    if not text:
        return ""
    s = str(text)
    s = s.replace("\\r\\n", "\n").replace("\\n", "\n").replace("\\/", "/")
    s = re.sub(r"<br\s*/?>", "\n", s, flags=re.I)
    s = re.sub(r"</(p|div|li|h\d|tr|ul|ol)>", "\n", s, flags=re.I)
    s = re.sub(r"<(li|p|h\d)[^>]*>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    s = html_lib.unescape(s)
    s = re.sub(r"(\*\*|__|\*|`|~~)", "", s)
    s = re.sub(r"^\s*#+\s*", "", s, flags=re.M)
    return s.replace("\r\n", "\n").replace("\r", "\n")


def _refund_to_lines(text):
    out = []
    for raw in _refund_strip_md(text).split("\n"):
        l = re.sub(r"\s+", " ", raw).strip()
        l = re.sub(r"^[-*•]\s*", "", l).strip()
        if l:
            out.append(l)
    return out


def _refund_is_heading(line):
    s = (line or "").strip()
    if not s or len(s) > 90:
        return False
    if re.search(r"refund|withdraw|cancel", s, re.I) and (
        len(s) <= 45 or re.search(r"policy|deadline|rules?|info", s, re.I)
    ):
        return True
    return False


def _refund_section_from_lines(lines):
    starts = [i for i, l in enumerate(lines)
              if _refund_is_heading(l) and re.search(r"refund|withdraw|cancel", l, re.I)]
    fallback = False
    if not starts:
        # 没有明确标题时，只在有真正退款政策语句的行里找（排除 “non-refundable $10 fee” 这类费用说明）
        policy_re = re.compile(
            r"refund\s+(?:policy|request|deadline)|refunds?\s+(?:will|can|may)\s+be|will be refunded|"
            r"are refundable|no refunds?|non[- ]?refundable|"
            r"withdraw.{0,40}refund|refund.{0,40}withdraw", re.I)
        cand = []
        for i, l in enumerate(lines):
            if not re.search(r"refund", l, re.I) or not policy_re.search(l):
                continue
            if re.search(r"\$\s*\d", l) and not re.search(r"event|entry", l, re.I):
                continue  # 例如 "There is a non-refundable $10 Registration Fee"
            cand.append(i)
        if not cand:
            return []
        starts = [cand[0]]
        fallback = True
    i = starts[0]
    sec = [lines[i]]
    for j in range(i + 1, min(len(lines), i + 12)):
        l = lines[j]
        if len(sec) >= 7:
            break
        if _refund_looks_like_heading(l):
            break
        sec.append(l)
    sec = [x for x in sec if re.search(r"[A-Za-z0-9\u4e00-\u9fff]", x)]
    return sec


def _refund_looks_like_heading(line):
    s = (line or "").strip()
    if not s or len(s) > 60:
        return False
    if re.search(r"[.!?]", s):
        return False
    if re.fullmatch(
        r"(?i)(tournament information|no-show policy|liability waiver|registration(?: info(?:rmation)?)?|"
        r"pricing|schedule|hotel|parking|waiver|contact(?: info(?:rmation)?)?|eligibility|deadlines?|"
        r"entry fees?|uniform|awards|directions|venue|referee|maapp|misc|about|welcome|sponsors?|"
        r"important reminder|policy|rules|waitlist(?: information)?)\s*:?", s):
        return True
    if s.isupper() and len(s.split()) <= 6 and not re.search(r"refund|withdraw", s, re.I):
        return True
    return False


def _refund_section_from_text(text):
    s = _refund_strip_md(text)
    # 标题可能和正文在同一行（如 "... FEE SCHEDULE ... REFUND POLICY To ensure ..."）
    s = re.sub(
        r"(?<![A-Za-z])(REFUND POLIC(?:Y|IES)|Refund Policy|REFUND DEADLINE|Refund Deadline|"
        r"Withdrawal/Refund Deadline|Withdraw(?:al)? Policy|Cancellation Policy)\s*:?",
        r"\n\1\n", s)
    return _refund_section_from_lines(_refund_to_lines(s))


def _refund_iter_dates(text, ref_year, start_date=""):
    """Yield (position, 'YYYY-MM-DD', matched_text)."""
    pat_full = re.compile(
        r"\b(January|February|March|April|May|June|July|August|September|October|November|December|"
        r"Sept|Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\.?\s+(\d{1,2})(?:st|nd|rd|th)?"
        r"(?:\s*,?\s*(\d{4}))?\b", re.I)
    short = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
             "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}
    full = {"january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
            "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12}
    start_ymd = str(start_date)[:10] if start_date else ""
    start_limit = ""
    if start_ymd and len(start_ymd) == 10:
        try:
            start_limit = (datetime.strptime(start_ymd, "%Y-%m-%d") + timedelta(days=60)).strftime("%Y-%m-%d")
        except Exception:
            start_limit = ""
    seen = set()
    for m in pat_full.finditer(text):
        mon = full.get(m.group(1).lower()) or short.get(m.group(1).lower()[:3])
        day = int(m.group(2))
        if m.group(3):
            year = int(m.group(3))
        else:
            year = ref_year
            # 没写年份且算出来远晚于比赛（>60 天）→ 应该是前一年（如 1 月比赛写 "December 16"）
            if start_limit and f"{year:04d}-{mon or 1:02d}-{day:02d}" > start_limit:
                year -= 1
        if not mon or not (1 <= day <= 31):
            continue
        try:
            dt = datetime(year, mon, day)
        except ValueError:
            continue
        key = (m.start(), dt.strftime("%Y-%m-%d"))
        if key in seen:
            continue
        seen.add(key)
        yield m.start(), dt.strftime("%Y-%m-%d"), m.group(0).strip()
    for m in re.finditer(r"\b(\d{1,2})/(\d{1,2})/(\d{2,4})\b", text):
        mo, d, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if y < 100:
            y += 2000
        try:
            dt = datetime(y, mo, d)
        except ValueError:
            continue
        yield m.start(), dt.strftime("%Y-%m-%d"), m.group(0).strip()
    for m in re.finditer(r"\b(\d{4})-(\d{2})-(\d{2})\b", text):
        try:
            dt = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            continue
        yield m.start(), dt.strftime("%Y-%m-%d"), m.group(0).strip()


def parse_refund_policy(tourney, start_date=""):
    """从 tourneyCart.tournament 字段解析退款政策。

    返回 {"found": False} 或
    {"found": True, "can": "yes|partial|no|unknown", "rate": "...", "deadline": "YYYY-MM-DD",
     "deadline_text": "原文截止句", "lines": [原文摘要...], "src": "字段名"}
    """
    if not isinstance(tourney, dict):
        return {"found": False}
    ref_year = int(start_date[:4]) if str(start_date)[:4].isdigit() else datetime.now(timezone.utc).year
    best = None
    for key in REFUND_SOURCE_FIELDS:
        v = tourney.get(key)
        if not isinstance(v, str) or not v.strip():
            continue
        sec = _refund_section_from_text(v)
        if not sec:
            continue
        if not re.search(r"refund", " ".join(sec), re.I):
            continue
        best = {"src": key, "lines": sec}
        break
    if not best:
        return {"found": False}
    sec = best["lines"]
    joined = " ".join(sec)

    # ---------- 截止日期 ----------
    deadline = ""
    deadline_hint = ""
    _dl_kw = re.compile(r"received|must be|on or before|no later than|up to|until|before|deadline|\bby\b", re.I)
    _dl_strong = re.compile(r"received|must be|must be submitted|on or before|refund deadline", re.I)
    _starting_kw = re.compile(r"\b(starting|beginning|from)\b", re.I)

    def _is_starting_only(line):
        return bool(_starting_kw.search(line)) and not re.search(
            r"\bafter\b|\bby\b|received|before|until|deadline", line, re.I)

    def _dl_score(line):
        score = 0
        if re.search(r"refund|withdraw", line, re.I):
            score += 2
        if _dl_strong.search(line):
            score += 4
        elif _dl_kw.search(line):
            score += 1
        if re.search(r"no\s+refunds?\b[^.]{0,40}\bafter\b", line, re.I):
            score += 2
        if _starting_kw.search(line) and not re.search(r"\bby\b|received", line, re.I):
            score -= 1
        return score

    scored = []
    for l in sec:
        for sent in re.split(r"(?<=[.!?])\s+", l):
            ds = list(_refund_iter_dates(sent, ref_year, start_date))
            if ds:
                scored.append((_dl_score(sent), ds, sent))
    scored = [x for x in scored if x[0] > 0]
    if scored:
        best_score = max(s for (s, ds, l) in scored)
        best_lines = [(ds, l) for (s, ds, l) in scored if s == best_score]
        picked = None
        for ds, l in best_lines:
            for (_p, d, _t) in ds:
                if _is_starting_only(l):
                    d = (datetime.strptime(d, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
                if picked is None or d < picked[0]:
                    picked = (d, l)
        if picked:
            deadline, deadline_hint = picked
    else:
        m = re.search(r"(?:at least\s+|less than\s+|within\s+)?(\d{1,3})\s*[- ]?hours?\s*(?:in advance|prior|before)", joined, re.I)
        unit = "hours"
        if not m:
            m = re.search(r"(?:at least\s+|less than\s+|within\s+)?(\d{1,3})\s*[- ]?days?\s*(?:in advance|prior|before)", joined, re.I)
            unit = "days"
        if m and start_date:
            try:
                sd = datetime.strptime(str(start_date)[:10], "%Y-%m-%d")
                delta = timedelta(hours=int(m.group(1))) if unit == "hours" else timedelta(days=int(m.group(1)))
                deadline = (sd - delta).strftime("%Y-%m-%d")
                deadline_hint = m.group(0)
            except Exception:
                pass

    # ---------- 能否退 / 退款比率 ----------
    pct_m = re.search(r"(\d{1,3}(?:\.\d+)?)\s*%\s*(?:of\s+(?:the\s+)?)?(event\s+fees?|entry\s+fees?)", joined, re.I)
    pct_any = re.search(r"(\d{1,3})\s*%", joined)
    pct_word = re.search(
        r"\b(twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|one\s+hundred|hundred)"
        r"\s*(?:\(\s*(\d{1,3})\s*\))?\s*(?:percent|%)", joined, re.I)
    word_num = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
                "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100}
    pct_value = ""
    if pct_m or pct_any:
        pct_value = (pct_m or pct_any).group(1)
    elif pct_word:
        pct_value = pct_word.group(2) or str(word_num.get(re.sub(r"\s+", " ", pct_word.group(1).lower()), 0) or "")
    neg = re.search(r"non[- ]?refundable|not\s+(?:be\s+)?refund(?:ed|able)|no\s+refunds?\b|no\s+refund\b|"
                    r"will not be refunded|no portion of entry fees will be refunded", joined, re.I)
    pos_event_fee = re.search(r"event\s+(?:fees?|entry\s+fees?)\s+(?:will\s+be|is|are|may\s+be|can\s+be)\s+(?:be\s+)?refund|"
                              r"only\s+event\s+fees\s+(?:is|are)\s+refundable|"
                              r"refund\s+of\s+(?:the\s+)?event\s+fees?|"
                              r"event\s+fee\s+(?:will\s+be|is)\s+refunded|"
                              r"event\s+entry\s+fees\s+will\s+be\b|"
                              r"only\s+receive\s+a\s+refund", joined, re.I)
    reg_nonrefundable = re.search(r"registration[^.]{0,80}(?:non[- ]?refundable|not (?:be )?refunded)|"
                                  r"registration\s+fees?,?\s+sanction\s+(?:fees?,?\s+)?(?:and\s+)?administration\s+fees?\s+are\s+non|"
                                  r"(?:registration|administration|sanction)[^.]{0,50}(?:fees?)?[^.]{0,50}(?:non[- ]?refundable|not (?:be )?refunded)", joined, re.I)
    _pos_re = re.compile(r"refunds?\s+(?:will|can|may)\s+be\s+(?:issued|granted|processed|provided)|"
                         r"refund\s+(?:requests?|will be|is available)|"
                         r"will\s+be\s+refunded|are\s+refundable|will\s+issue\s+(?:a\s+)?refund|"
                         r"for a refund", re.I)

    def _positive_generic(text):
        for m in _pos_re.finditer(text):
            before = text[max(0, m.start() - 30):m.start()]
            if re.search(r"\b(no|not|never|without)\s+(?:\w+\s+){0,2}$", before, re.I):
                continue
            return True
        return False

    positive_generic = _positive_generic(joined)
    cond_late = re.search(r"no\s+refunds?[^.]{0,80}(?:less than|within)\s+\d+\s*(?:hours?|days?)", joined, re.I) or \
                re.search(r"no\s+refunds?[^.]{0,60}(?:occurring|received|requests?)\s+(?:less than|within|after)\s+[^.]{0,40}", joined, re.I) or \
                re.search(r"no\s+refunds?[^.]{0,40}\bafter\b", joined, re.I)

    if pct_value:
        rate = f"退 {pct_value}% 赛事费" if (pct_m or pct_word) else f"退还 {pct_value}%"
        try:
            can = "yes" if float(pct_value) >= 100 else "partial"
        except Exception:
            can = "partial"
    elif pos_event_fee or (reg_nonrefundable and positive_generic):
        can = "partial"
        rate = "仅退赛事费（注册/管理/制裁费不退）"
    elif neg and not positive_generic and not cond_late:
        can = "no"
        rate = "不可退"
    elif positive_generic or cond_late:
        can = "yes"
        rate = "可退"
    elif neg:
        can = "partial"
        rate = "可退（详见原文）"
    else:
        can = "unknown"
        rate = ""
    if can == "no":
        deadline = ""
        deadline_hint = ""

    lines_out = [re.sub(r"\s+", " ", x)[:260] for x in sec][:6]
    result = {
        "found": True,
        "can": can,
        "rate": rate,
        "deadline": deadline,
        "deadline_text": (deadline_hint or "")[:180],
        "lines": lines_out,
        "src": best["src"],
    }
    result["summary_zh"] = build_refund_summary_zh(result, full_text=" ".join(sec))
    return result


def build_refund_summary_zh(r, full_text=None):
    """把英文退款政策原文提炼成 2~5 条中文摘要要点（供 App 卡片详情展示）。"""
    if not r or not r.get("found"):
        return []
    lines = (r.get("lines") or []) if not full_text else [full_text]
    text = re.sub(r"\s+", " ", " ".join(lines))
    tl = text.lower()
    can = r.get("can") or "unknown"
    rate = r.get("rate") or ""
    has_deadline = bool(r.get("deadline"))
    out = []

    def add(s):
        s = (s or "").strip()
        if s and s not in out:
            out.append(s)

    emails = []
    for m in re.finditer(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", text):
        e = m.group(0).rstrip(".,;")
        if e.lower() not in [x.lower() for x in emails]:
            emails.append(e)
    email_txt = "、".join(emails[:2])

    has_form = bool(re.search(r"forms\.gle|docs\.google\.com/forms|online form|filling out|fill out", tl))
    has_written = bool(re.search(r"in writing|written", tl))
    withdraw_form = bool(re.search(r"withdraw here|withdrawal form|withdraw form|form submitted|submit[^.]{0,40}withdraw|withdraw[^.]{0,40}form", tl))
    email_mentioned = bool(re.search(r"by email|send (?:us )?an email|sending email|send email|email the organizer|email us\b|via email", tl))
    contact_organizer = bool(re.search(r"contact(?:ing)?\s+(?:the\s+)?organizer|organizer is contacted|contact us\b", tl))
    has_discretion = "discretion" in tl
    no_exc = bool(re.search(r"no exceptions?\b|no exception\b", tl))
    any_reason = "any reason" in tl
    no_refunds_after = bool(re.search(r"no refunds? (?:will be (?:issued|given|granted|provided|processed) )?(?:after|starting|beginning)", tl))
    mentions_no_show = bool(re.search(r"no[- ]?shows?", tl))
    during_tournament = "during the tournament" in tl
    event_time_change = bool(re.search(r"refunds?[^.]{0,60}(?:event time|time change|changes? in event times?)|(?:event time|time change)[^.]{0,60}refund", tl))
    transferable = bool(re.search(r"transferable|may (?:be )?(?:credited|transferred)|credit (?:toward|towards|to|for)|account credit", tl))
    after_tournament = bool(re.search(r"after the tournament (?:has occurred|is complete|has ended|ends)", tl))
    orig_card = "original credit card" in tl
    national_office = bool(re.search(r"usa fencing national office", tl))
    fine_m = re.search(r"fine of\s*\$\s*(\d+)|subject to a fine of\s*\$\s*(\d+)", text, re.I)
    paid_online = bool(re.search(r"pre-?paid online|paid online", tl))
    adv_hours = re.search(r"at least\s+(\d{1,3})\s*[- ]?hours?\s+(?:in advance|prior|before)", tl)
    less_hours = re.search(r"less than\s+(\d{1,3})\s*[- ]?hours?", tl)
    injury = bool(re.search(r"injury|illness", tl))
    no_cash = "no cash refund" in tl
    late_no_refund = bool(re.search(r"if you register during the late|late (?:registration|period)[^.]{0,80}(?:no refund|non[- ]?refundable|not refund)", tl))
    deadline_suffix = "（须在截止日前提交）" if has_deadline else ""

    # ---------- 申请方式 / 结论 ----------
    if can == "no" and transferable and emails:
        add(f"不可退款；无法参赛可联系主办方（{email_txt}）询问能否转至本赛季其他同系列赛事")
    elif can == "no" and transferable:
        add("不可退款；无法参赛可联系主办方询问能否转至本赛季其他同系列赛事")
    elif has_discretion and emails:
        add(f"需直接联系主办方（{email_txt}），是否退款由主办方酌情决定")
    elif has_discretion:
        add("需直接联系主办方，是否退款由主办方酌情决定")
    elif emails and has_form:
        add(f"发邮件至 {email_txt}，或填写在线表格申请{deadline_suffix}")
    elif emails and has_written:
        add(f"需书面申请：发邮件至 {email_txt}{deadline_suffix}")
    elif emails:
        add(f"发邮件至 {email_txt} 申请{deadline_suffix}")
    elif has_form:
        add(f"需填写在线表格申请{deadline_suffix}")
    elif withdraw_form:
        add(f"需通过官网 WITHDRAW 表单提交退赛{deadline_suffix}")
    elif has_written:
        add(f"需书面提交退款申请{deadline_suffix}")
    elif email_mentioned:
        add(f"需发邮件申请{deadline_suffix}")
    elif contact_organizer:
        add(f"需联系主办方申请{deadline_suffix}")

    # ---------- 退款条件 ----------
    if adv_hours:
        n = adv_hours.group(1)
        add(f"开赛前至少 {n} 小时退赛才可退" + ("（需线上已付款）" if paid_online else ""))
    if less_hours:
        n = less_hours.group(1)
        if can == "yes":
            add(f"开赛前 {n} 小时以上退赛可退；开赛前 {n} 小时内不退")
        else:
            add(f"开赛前 {n} 小时内退赛不退")
    if can == "no" and re.search(r"\bexcept\b", tl):
        if no_cash:
            add("不可退款（仅主办方取消/变更或法律要求除外；自愿退赛不退现金）")
        else:
            add("不可退款（仅主办方取消/变更或法律要求除外）")
    elif can == "no" and no_cash:
        add("不可退款（自愿取消/退赛不退现金）")
    if can == "yes" and "100%" in rate:
        add("注册费不退、无例外")

    # ---------- 限制要点 ----------
    reg_nonref = bool(re.search(
        r"registration[^.]{0,70}(?:non[- ]?refundable|not\s+(?:be\s+)?refund)|"
        r"(?:registration|admin(?:istration)?)[^.]{0,50}fees?[^.]{0,40}non[- ]?refundable|"
        r"registration[^.]{0,50}fees?[^.]{0,40}will not be refunded", tl))
    if has_deadline and (any_reason or no_exc):
        add("截止后不退，无任何理由例外" + ("（伤病等也同）" if injury and "injury" in tl else ""))
    elif has_deadline and no_refunds_after:
        add("截止后不退")
    elif no_exc and reg_nonref:
        add("注册费不退、无例外")
    elif no_exc:
        add("无例外" + ("（伤病等也同）" if injury else ""))
    if mentions_no_show:
        add("未到场（no-show）不退")
    if during_tournament:
        add("比赛期间退赛不退")
    if event_time_change:
        add("比赛时间调整不退款")
    if late_no_refund:
        add("Late 报名后不可退")
    if after_tournament:
        add("赛事结束后不退")
    if fine_m:
        amt = fine_m.group(1) or fine_m.group(2)
        add(f"未提前退赛且未到场将被罚 ${amt}/项")
    if orig_card:
        add("退款退回原付款信用卡")
    if national_office:
        add("退款由 USA Fencing 全国办公室处理")
    return out[:5]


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
    """旧格式缓存（缺 deadlines / spots / 选手 rating / 目标组别 / refund）需要重新抓取补齐。"""
    if not isinstance(cached, dict):
        return False
    if "deadlines" not in cached or "spots" not in cached or "events" not in cached \
            or "wf_events" not in cached or "refund" not in cached:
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
    # 未开放报名的赛事也要抓（取退款政策等详情页信息）；只是不会产生选手名单。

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
    refund = parse_refund_policy(parse_tourney_json(detail_html), t.get("start") or "")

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
        "refund": refund,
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
    # 只跳过已经开赛的赛事；未开放报名的赛事也要抓退款政策（详情页里有）。
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    rows = [t for t in tournaments if t.get("url")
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
