#!/usr/bin/env python3
"""timeline.py - merge incident evidence into one UTC timeline for a postmortem.

Inputs: any mix of plain log files, JSON-lines logs, JSON arrays (incl. Slack exports),
CSV with a time column, and hand-written notes ("14:05 rolled back"). Each file is a source.

  python timeline.py app.log nginx.log alerts.json slack.json notes.txt \
      --tz +05:30 --date 2026-11-20 \
      --start "first 5xx" --detect "PagerDuty" --mitigate "rollback" --resolve "all clear"

Markers accept an ISO time or a regex matched against events (first match wins).
Output: Markdown (default) or --json. Stdlib only, read-only, no network.
Secrets, emails, IPs and tokens are masked unless --no-mask.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
TIME_KEYS = ("@timestamp", "timestamp", "time", "ts", "date", "datetime", "created_at", "createdAt",
             "startsAt", "start_time", "event_time", "eventTime", "logged_at", "occurred_at")
MSG_KEYS = ("message", "msg", "text", "summary", "title", "description", "log", "event", "body", "status")
WHO_KEYS = ("user_name", "user", "username", "author", "actor", "service", "logger", "source", "host")
LEVEL_KEYS = ("level", "severity", "lvl", "log_level", "status")
LEVEL_RE = re.compile(r"\b(FATAL|CRITICAL|CRIT|ERROR|ERR|WARN(?:ING)?|INFO|DEBUG|TRACE)\b")
LEVEL_RANK = {"TRACE": 0, "DEBUG": 1, "INFO": 2, "WARN": 3, "WARNING": 3, "ERR": 4, "ERROR": 4,
              "CRIT": 5, "CRITICAL": 5, "FATAL": 5}

MASKS = [
    (re.compile(r"(?i)\b(bearer|token|api[_-]?key|secret|password|passwd|pwd|authorization)(\s*[:=]\s*|\s+)([^\s,;\"']{6,})"),
     r"\1\2[REDACTED]"),
    (re.compile(r"\b(sk|pk|rk)-[A-Za-z0-9_-]{16,}"), "[REDACTED_KEY]"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"), "[REDACTED_KEY]"),
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"), "[REDACTED_KEY]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED_KEY]"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}"), "[REDACTED_JWT]"),
    (re.compile(r"(://[^:/\s@]+:)[^@/\s]+@"), r"\1[REDACTED]@"),
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "[EMAIL]"),
    (re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b"), "[IP]"),
]

ISO_RE = re.compile(
    r"(?P<y>\d{4})-(?P<mo>\d{2})-(?P<d>\d{2})[T ](?P<h>\d{2}):(?P<mi>\d{2})(?::(?P<s>\d{2})(?:[.,](?P<f>\d{1,9}))?)?"
    r"\s*(?P<tz>Z|UTC|[+-]\d{2}:?\d{2})?")
CLF_RE = re.compile(r"\[(?P<d>\d{2})/(?P<mo>[A-Za-z]{3})/(?P<y>\d{4}):(?P<h>\d{2}):(?P<mi>\d{2}):(?P<s>\d{2})\s*(?P<tz>[+-]\d{4})?\]")
SYSLOG_RE = re.compile(r"^(?P<mo>[A-Z][a-z]{2})\s+(?P<d>\d{1,2})\s+(?P<h>\d{2}):(?P<mi>\d{2}):(?P<s>\d{2})")
SLASH_RE = re.compile(r"(?P<a>\d{1,4})/(?P<b>\d{1,2})/(?P<c>\d{2,4})[ ,T]+(?P<h>\d{1,2}):(?P<mi>\d{2})(?::(?P<s>\d{2}))?\s*(?P<ampm>[AaPp][Mm])?")
ZONE_ABBR = {"UTC": "+00:00", "GMT": "+00:00", "Z": "+00:00", "IST": "+05:30", "PST": "-08:00", "PDT": "-07:00",
             "MST": "-07:00", "MDT": "-06:00", "CST": "-06:00", "CDT": "-05:00", "EST": "-05:00", "EDT": "-04:00",
             "BST": "+01:00", "CET": "+01:00", "CEST": "+02:00", "EET": "+02:00", "EEST": "+03:00",
             "JST": "+09:00", "KST": "+09:00", "SGT": "+08:00", "AEST": "+10:00", "AEDT": "+11:00"}
CLOCK_RE = re.compile(r"^\s*[\[(]?(?P<h>\d{1,2}):(?P<mi>\d{2})(?::(?P<s>\d{2}))?\s*(?P<ampm>[AaPp][Mm])?"
                      r"(?:\s*(?P<zone>UTC|GMT|IST|PST|PDT|MST|MDT|CST|CDT|EST|EDT|BST|CET|CEST|EET|EEST|JST|KST|SGT|AEST|AEDT)\b)?"
                      r"[\])]?\s*[-:|]?\s+")


@dataclass
class Event:
    t: datetime
    source: str
    text: str
    level: str = ""
    who: str = ""
    assumed_tz: bool = False
    count: int = 1

    def iso(self):
        return self.t.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def parse_tz(s: str | None, default: timezone) -> tuple[timezone, bool]:
    if not s:
        return default, True
    if s in ("Z", "UTC"):
        return timezone.utc, False
    s = s.replace(":", "")
    sign = 1 if s[0] == "+" else -1
    return timezone(sign * timedelta(hours=int(s[1:3]), minutes=int(s[3:5]))), False


def from_epoch(v) -> datetime | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if x > 1e17:
        x /= 1e9
    elif x > 1e14:
        x /= 1e6
    elif x > 1e11:
        x /= 1e3
    if not (9e8 < x < 4.2e9):
        return None
    return datetime.fromtimestamp(x, tz=timezone.utc)


def parse_time(s: str, tz: timezone, date_hint: datetime | None, year: int) -> tuple[datetime | None, bool, int]:
    """Return (datetime, tz_was_assumed, end_index_in_s)."""
    if not s:
        return None, False, 0
    m = ISO_RE.search(s)
    if m and m.start() < 40:
        z, assumed = parse_tz(m.group("tz"), tz)
        f = (m.group("f") or "0")[:6].ljust(6, "0")
        return datetime(int(m["y"]), int(m["mo"]), int(m["d"]), int(m["h"]), int(m["mi"]), int(m["s"] or 0),
                        int(f), tzinfo=z), assumed, m.end()
    m = CLF_RE.search(s)
    if m:
        z, assumed = parse_tz(m.group("tz"), tz)
        return datetime(int(m["y"]), MONTHS[m["mo"].lower()], int(m["d"]), int(m["h"]), int(m["mi"]),
                        int(m["s"]), tzinfo=z), assumed, m.end()
    m = SYSLOG_RE.search(s)
    if m and m["mo"].lower() in MONTHS:
        return datetime(year, MONTHS[m["mo"].lower()], int(m["d"]), int(m["h"]), int(m["mi"]), int(m["s"]),
                        tzinfo=tz), True, m.end()
    m = SLASH_RE.search(s)
    if m and m.start() < 25:
        a, b, c = int(m["a"]), int(m["b"]), int(m["c"])
        if a > 31:
            y, mo, d = a, b, c
        else:  # ambiguous d/m vs m/d: prefer day-first if a > 12, else month-first
            y = c + 2000 if c < 100 else c
            mo, d = (b, a) if a > 12 else (a, b)
        h = int(m["h"]) % 12 + (12 if (m["ampm"] or "").lower() == "pm" else 0) if m["ampm"] else int(m["h"])
        try:
            return datetime(y, mo, d, h, int(m["mi"]), int(m["s"] or 0), tzinfo=tz), True, m.end()
        except ValueError:
            pass
    m = CLOCK_RE.match(s)
    if m and date_hint is not None:
        h = int(m["h"])
        if m["ampm"]:
            h = h % 12 + (12 if m["ampm"].lower() == "pm" else 0)
        if h < 24:
            z, assumed = (parse_tz(ZONE_ABBR[m["zone"]], tz)[0], False) if m["zone"] else (tz, True)
            d = date_hint.astimezone(z)
            return datetime(d.year, d.month, d.day, h, int(m["mi"]), int(m["s"] or 0), tzinfo=z), assumed, m.end()
    return None, False, 0


def mask(s: str) -> str:
    for rx, rep in MASKS:
        s = rx.sub(rep, s)
    return s


def first(d: dict, keys):
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return None


def event_from_obj(o: dict, src: str, tz, date_hint, year) -> Event | None:
    raw_t = first(o, TIME_KEYS)
    t, assumed = None, False
    if raw_t is not None:
        t = from_epoch(raw_t)
        if t is None:
            t, assumed, _ = parse_time(str(raw_t), tz, date_hint, year)
    if t is None:
        return None
    msg = first(o, MSG_KEYS)
    if isinstance(msg, (dict, list)):
        msg = json.dumps(msg)[:300]
    if msg is None:
        rest = {k: v for k, v in o.items() if k not in TIME_KEYS}
        msg = json.dumps(rest)[:300]
    who = first(o, WHO_KEYS)
    lvl = first(o, LEVEL_KEYS)
    lvl = str(lvl).upper() if lvl is not None and str(lvl).upper() in LEVEL_RANK else ""
    return Event(t, src, str(msg).strip(), lvl, str(who) if who and not isinstance(who, dict) else "", assumed)


def load_file(p: Path, tz, date_hint, year) -> tuple[list[Event], int]:
    src = p.stem
    text = p.read_text(encoding="utf-8", errors="replace")
    events, skipped = [], 0
    stripped = text.lstrip()
    # JSON array (Slack export, alert exports)
    if stripped.startswith("["):
        try:
            data = json.loads(text)
            for o in data:
                if isinstance(o, dict):
                    e = event_from_obj(o, src, tz, date_hint, year)
                    events.append(e) if e else None
                    skipped += e is None
            return events, skipped
        except ValueError:
            pass
    if stripped.startswith("{") and "\n" not in stripped.strip():
        try:
            o = json.loads(text)
            for k in ("messages", "events", "alerts", "items", "data", "results", "log_entries", "incidents"):
                if isinstance(o.get(k), list):
                    for x in o[k]:
                        e = event_from_obj(x, src, tz, date_hint, year) if isinstance(x, dict) else None
                        events.append(e) if e else None
                    return events, skipped
        except ValueError:
            pass
    # CSV with a header that has a time column
    if p.suffix.lower() in (".csv", ".tsv"):
        dialect = "excel-tab" if p.suffix.lower() == ".tsv" else "excel"
        for row in csv.DictReader(io.StringIO(text), dialect=dialect):
            e = event_from_obj({k.strip(): v for k, v in row.items() if k}, src, tz, date_hint, year)
            events.append(e) if e else None
            skipped += e is None
        return events, skipped
    # Line-based: JSON lines or plain text
    last = None
    for line in text.splitlines():
        if not line.strip():
            continue
        e = None
        ls = line.strip()
        if ls.startswith("{"):
            try:
                e = event_from_obj(json.loads(ls), src, tz, date_hint, year)
            except ValueError:
                e = None
        if e is None:
            t, assumed, end = parse_time(line, tz, date_hint or (last.t if last else None), year)
            if t:
                rest = line[end:].strip(" \t-|:]")
                lm = LEVEL_RE.search(rest[:40])
                if lm and lm.start() <= 2:
                    rest = rest[lm.end():].strip(" \t-|:]")
                e = Event(t, src, rest, lm.group(1) if lm else "", "", assumed)
        if e:
            events.append(e)
            last = e
        elif last is not None and len(last.text) < 600:  # continuation (stack traces, wrapped notes)
            last.text += " | " + ls[:200]
        else:
            skipped += 1
    return events, skipped


def norm_for_dedupe(s: str) -> str:
    s = re.sub(r"\b[0-9a-f]{8,}\b", "#", s, flags=re.I)
    return re.sub(r"\d+", "#", s)


def collapse(events: list[Event], window_s: int) -> list[Event]:
    out: list[Event] = []
    last_by_key: dict[tuple, Event] = {}
    for e in events:
        key = (e.source, norm_for_dedupe(e.text)[:160])
        prev = last_by_key.get(key)
        if prev and (e.t - prev.last_t).total_seconds() <= window_s:
            prev.count += 1
            prev.last_t = e.t
            continue
        e.last_t = e.t  # type: ignore[attr-defined]
        out.append(e)
        last_by_key[key] = e
    return out


def resolve_marker(spec: str | None, events: list[Event], tz) -> tuple[datetime | None, str]:
    if not spec:
        return None, ""
    t, _, end = parse_time(spec, tz, events[0].t if events else None, events[0].t.year if events else 2000)
    if t and end >= len(spec.strip()) - 1:
        return t, f"given: {spec}"
    rx = re.compile(spec, re.I)
    for e in events:
        if rx.search(e.text) or rx.search(e.source):
            return e.t, f"first match for /{spec}/: [{e.source}] {e.text[:80]}"
    return None, f"no event matched /{spec}/"


def fmt_dur(a: datetime | None, b: datetime | None) -> str:
    if not a or not b:
        return "n/a"
    s = int((b - a).total_seconds())
    neg = s < 0
    s = abs(s)
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    txt = (f"{h}h " if h else "") + (f"{m}m " if m or h else "") + f"{sec}s"
    return ("-" if neg else "") + txt


def main() -> int:
    ap = argparse.ArgumentParser(description="Merge incident evidence into one UTC timeline")
    ap.add_argument("files", nargs="+", help="evidence files; append @ZONE to set one file's zone, e.g. alerts.csv@UTC or notes.txt@+05:30")
    ap.add_argument("--tz", default="+00:00", help="offset for timestamps with no zone, e.g. +05:30 (default UTC)")
    ap.add_argument("--date", help="YYYY-MM-DD for notes that only have clock times")
    ap.add_argument("--year", type=int, help="year for syslog lines (default: current year)")
    ap.add_argument("--since"), ap.add_argument("--until")
    ap.add_argument("--min-level", default="", help="drop log lines below this level (lines with no level are kept)")
    ap.add_argument("--grep", help="keep only events matching this regex")
    ap.add_argument("--collapse", type=int, default=120, help="merge repeats of the same message within N seconds (0=off)")
    ap.add_argument("--start"), ap.add_argument("--detect"), ap.add_argument("--mitigate"), ap.add_argument("--resolve")
    ap.add_argument("--no-mask", action="store_true")
    ap.add_argument("--max", type=int, default=400, help="max events in output")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    tz, _ = parse_tz(a.tz if a.tz not in ("UTC", "Z") else "Z", timezone.utc)
    year = a.year or datetime.now().year
    date_hint = datetime.fromisoformat(a.date).replace(tzinfo=tz) if a.date else None

    events, stats = [], {}
    for spec in a.files:
        ftz = tz
        if "@" in spec and not Path(spec).exists():
            spec, zone = spec.rsplit("@", 1)
            zone = ZONE_ABBR.get(zone.upper(), zone)
            ftz, _ = parse_tz("Z" if zone == "+00:00" else zone, tz)
        p = Path(spec)
        if not p.exists():
            print(f"missing: {p}", file=sys.stderr)
            continue
        fhint = date_hint.replace(tzinfo=ftz) if date_hint else None
        ev, skipped = load_file(p, ftz, fhint, year)
        stats[p.name] = {"events": len(ev), "lines_without_time": skipped, "zone": str(ftz).replace("UTC", "") or "UTC",
                         "assumed_tz": sum(e.assumed_tz for e in ev)}
        events += ev
    if not events:
        print("No timestamped events found. Check formats, or pass --date for clock-only notes.", file=sys.stderr)
        return 1

    for e in events:
        e.t = e.t.astimezone(timezone.utc)
        if not a.no_mask:
            e.text, e.who = mask(e.text), mask(e.who)
    events.sort(key=lambda e: e.t)

    if a.since:
        s, _, _ = parse_time(a.since, tz, events[0].t, year)
        events = [e for e in events if s is None or e.t >= s]
    if a.until:
        u, _, _ = parse_time(a.until, tz, events[0].t, year)
        events = [e for e in events if u is None or e.t <= u]
    if a.min_level:
        floor = LEVEL_RANK.get(a.min_level.upper(), 0)
        events = [e for e in events if not e.level or LEVEL_RANK.get(e.level, 0) >= floor]
    if a.grep:
        rx = re.compile(a.grep, re.I)
        events = [e for e in events if rx.search(e.text)]

    markers = {k: resolve_marker(getattr(a, k), events, tz) for k in ("start", "detect", "mitigate", "resolve")}
    if a.collapse:
        events = collapse(events, a.collapse)

    T = {k: v[0] for k, v in markers.items()}
    metrics = {
        "time_to_detect (start->detect)": fmt_dur(T["start"], T["detect"]),
        "time_to_mitigate (start->mitigate)": fmt_dur(T["start"], T["mitigate"]),
        "time_to_resolve (start->resolve)": fmt_dur(T["start"], T["resolve"]),
        "detect->mitigate": fmt_dur(T["detect"], T["mitigate"]),
    }
    truncated = len(events) > a.max
    shown = events[: a.max]

    if a.json:
        print(json.dumps({
            "sources": stats,
            "markers": {k: {"utc": v[0].astimezone(timezone.utc).isoformat() if v[0] else None, "how": v[1]}
                        for k, v in markers.items()},
            "metrics": metrics, "truncated": truncated,
            "events": [{"utc": e.iso(), "source": e.source, "level": e.level, "who": e.who, "text": e.text,
                        "repeats": e.count, "tz_assumed": e.assumed_tz} for e in shown],
        }, indent=2))
        return 0

    print("# Incident timeline (UTC)\n")
    print("## Sources")
    for n, s in stats.items():
        note = f", {s['assumed_tz']} with no zone (assumed {s['zone']})" if s["assumed_tz"] else ""
        print(f"- {n}: {s['events']} events, {s['lines_without_time']} lines without a timestamp{note}")
    if any(v[1] for v in markers.values()):
        print("\n## Key moments")
        for k, (t, how) in markers.items():
            if how:
                print(f"- **{k}**: {t.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M:%S') if t else 'NOT FOUND'}  ({how})")
        print("\n## Metrics")
        for k, v in metrics.items():
            print(f"- {k}: {v}")
    print(f"\n## Events ({len(shown)}{' of ' + str(len(events)) + ', truncated' if truncated else ''})\n")
    print("| UTC | Source | Event |")
    print("|---|---|---|")
    mark_at = {v[0].astimezone(timezone.utc): k.upper() for k, v in markers.items() if v[0]}
    for e in shown:
        tag = f"**{mark_at[e.t]}** " if e.t in mark_at else ""
        rep = f" (x{e.count} until {e.last_t.strftime('%H:%M:%S')})" if e.count > 1 else ""  # type: ignore[attr-defined]
        who = f"{e.who}: " if e.who else ""
        lvl = f"`{e.level}` " if e.level else ""
        txt = (tag + lvl + who + e.text)[:300].replace("|", "\\|")
        print(f"| {e.iso()}{'*' if e.assumed_tz else ''} | {e.source} | {txt}{rep} |")
    if any(e.assumed_tz for e in shown):
        print(f"\n`*` = timestamp had no zone; used that source's zone (@ZONE, else --tz {a.tz}). Confirm before publishing.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
