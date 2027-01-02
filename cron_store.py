"""Declarative cron job loader and standard 5-field cron schedule evaluator."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import threading
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import scripts_store

NAME_RE = scripts_store.NAME_RE
PROJECT_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$|^[a-f0-9]{32}$")
OVERLAP_MODES = ("skip", "allow")
MAX_DESCRIPTION = 256

SHORTHANDS = {
    "@yearly": "0 0 1 1 *",
    "@annually": "0 0 1 1 *",
    "@monthly": "0 0 1 * *",
    "@weekly": "0 0 * * 0",
    "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *",
    "@hourly": "0 * * * *",
}

MONTH_NAMES = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}

DOW_NAMES = {
    "sun": 0,
    "mon": 1,
    "tue": 2,
    "wed": 3,
    "thu": 4,
    "fri": 5,
    "sat": 6,
}

lock = threading.Lock()


def validate_name(name):
    if not isinstance(name, str) or not NAME_RE.fullmatch(name) or ".." in name:
        raise ValueError(
            "Ungültiger Cron-Job-Name (erlaubt: Buchstaben, Ziffern, Punkt, Unterstrich, Bindestrich)."
        )
    return name


def validate_description(description):
    if description is None:
        return ""
    if not isinstance(description, str):
        raise ValueError("Ungültige Beschreibung.")
    cleaned = " ".join(description.split())
    if len(cleaned) > MAX_DESCRIPTION:
        raise ValueError(f"Beschreibung darf höchstens {MAX_DESCRIPTION} Zeichen haben.")
    return cleaned


def validate_timezone(tz_name):
    if tz_name is None or tz_name == "":
        return None
    if not isinstance(tz_name, str):
        raise ValueError("Ungültige Zeitzone.")
    cleaned = tz_name.strip()
    if not cleaned:
        return None
    try:
        ZoneInfo(cleaned)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError(f"Unbekannte Zeitzone: {cleaned}") from None
    return cleaned


def resolve_tz(tz_name=None):
    if tz_name:
        return ZoneInfo(tz_name)
    return datetime.now().astimezone().tzinfo or timezone.utc


def validate_overlap(overlap):
    if overlap is None:
        return "skip"
    if not isinstance(overlap, str) or overlap not in OVERLAP_MODES:
        raise ValueError("Ungültiger Overlap-Modus (erlaubt: skip, allow).")
    return overlap


def validate_project(project):
    if project is None or project == "":
        return None
    if not isinstance(project, str) or not project.strip():
        raise ValueError("Ungültige Projekt-ID.")
    cleaned = project.strip()
    if len(cleaned) > 64 or "/" in cleaned or ".." in cleaned:
        raise ValueError("Ungültige Projekt-ID.")
    return cleaned


def validate_chat(chat):
    if chat is None or chat == "":
        return "main"
    if not isinstance(chat, str) or not chat.strip() or len(chat) > 64:
        raise ValueError("Ungültige Chat-ID.")
    return chat.strip()


def _parse_value(token, min_val, max_val, names=None):
    low = token.strip().lower()
    if names and low in names:
        return names[low]
    if not re.fullmatch(r"\d+", low):
        raise ValueError(f"Ungültiger Cron-Wert: {token}")
    val = int(low)
    if not min_val <= val <= max_val:
        raise ValueError(f"Cron-Wert außerhalb des Bereichs ({min_val}–{max_val}): {token}")
    return val


def _parse_field(field, min_val, max_val, names=None, fold_seven=False):
    raw = field.strip()
    if not raw:
        raise ValueError("Leeres Cron-Feld.")
    is_wild = raw == "*"
    values = set()
    for part in raw.split(","):
        part = part.strip()
        if not part:
            raise ValueError(f"Ungültiges Cron-Feld: {field}")
        step = 1
        has_step = "/" in part
        if has_step:
            pieces = part.split("/")
            if len(pieces) != 2 or not re.fullmatch(r"\d+", pieces[1]):
                raise ValueError(f"Ungültige Schrittweite im Cron-Feld: {part}")
            part, step_str = pieces
            step = int(step_str)
            if step <= 0:
                raise ValueError(f"Schrittweite muss > 0 sein: {part}")
        if part == "*":
            start, end = min_val, max_val
        elif "-" in part:
            bounds = part.split("-")
            if len(bounds) != 2:
                raise ValueError(f"Ungültiger Bereich im Cron-Feld: {part}")
            start = _parse_value(bounds[0], min_val, max_val, names)
            end = _parse_value(bounds[1], min_val, max_val, names)
            if start > end:
                raise ValueError(f"Ungültiger Bereich ({start} > {end}): {part}")
        else:
            start = _parse_value(part, min_val, max_val, names)
            end = max_val if has_step else start
        for val in range(start, end + 1, step):
            values.add(0 if (fold_seven and val == 7) else val)
    if not values:
        raise ValueError(f"Cron-Feld ergibt keine Werte: {field}")
    return frozenset(values), is_wild


class CronSchedule:
    def __init__(self, expr, minutes, hours, doms, months, dows, dom_wild, dow_wild):
        self.expr = expr
        self.minutes = minutes
        self.hours = hours
        self.doms = doms
        self.months = months
        self.dows = dows
        self.dom_wild = dom_wild
        self.dow_wild = dow_wild
        self._sorted_minutes = sorted(minutes)
        self._sorted_hours = sorted(hours)

    def _day_matches(self, dt):
        dom_ok = dt.day in self.doms
        cron_dow = (dt.weekday() + 1) % 7
        dow_ok = cron_dow in self.dows
        if self.dom_wild and self.dow_wild:
            return True
        if self.dom_wild:
            return dow_ok
        if self.dow_wild:
            return dom_ok
        return dom_ok or dow_ok

    def matches(self, dt):
        return (
            dt.month in self.months
            and self._day_matches(dt)
            and dt.hour in self.hours
            and dt.minute in self.minutes
        )

    def next_after(self, after_ts, tz_name=None):
        tz = resolve_tz(tz_name)
        base = datetime.fromtimestamp(after_ts, tz)
        cand = base.replace(second=0, microsecond=0) + timedelta(minutes=1)
        year_limit = cand.year + 5
        y, m, d, H, M = cand.year, cand.month, cand.day, cand.hour, cand.minute

        while y <= year_limit:
            if m not in self.months:
                m += 1
                if m > 12:
                    m = 1
                    y += 1
                d, H, M = 1, 0, 0
                continue

            try:
                day_dt = datetime(y, m, d)
            except ValueError:
                m += 1
                if m > 12:
                    m = 1
                    y += 1
                d, H, M = 1, 0, 0
                continue

            if not self._day_matches(day_dt):
                nxt = day_dt + timedelta(days=1)
                y, m, d, H, M = nxt.year, nxt.month, nxt.day, 0, 0
                continue

            if H not in self.hours:
                next_h = next((h for h in self._sorted_hours if h > H), None)
                if next_h is None:
                    nxt = day_dt + timedelta(days=1)
                    y, m, d, H, M = nxt.year, nxt.month, nxt.day, 0, 0
                else:
                    H, M = next_h, 0
                continue

            if M not in self.minutes:
                next_m = next((mm for mm in self._sorted_minutes if mm > M), None)
                if next_m is None:
                    H += 1
                    M = 0
                    if H >= 24:
                        nxt = day_dt + timedelta(days=1)
                        y, m, d, H, M = nxt.year, nxt.month, nxt.day, 0, 0
                else:
                    M = next_m
                continue

            # Resolve in target timezone and guard against DST nonexistent/repeated gaps.
            for fold in (0, 1):
                aware = datetime(y, m, d, H, M, tzinfo=tz, fold=fold)
                ts = aware.timestamp()
                rt = datetime.fromtimestamp(ts, tz)
                if (
                    ts > after_ts
                    and rt.year == y
                    and rt.month == m
                    and rt.day == d
                    and rt.hour == H
                    and rt.minute == M
                ):
                    return ts

            # Advance 1 minute if timestamp was <= after_ts or nonexistent (DST gap).
            M += 1
            if M >= 60:
                M = 0
                H += 1
                if H >= 24:
                    nxt = day_dt + timedelta(days=1)
                    y, m, d, H, M = nxt.year, nxt.month, nxt.day, 0, 0
        return None


def parse_schedule(expr):
    if not isinstance(expr, str) or not expr.strip():
        raise ValueError("Cron-Ausdruck darf nicht leer sein.")
    cleaned = " ".join(expr.strip().split())
    expanded = SHORTHANDS.get(cleaned.lower(), cleaned)
    fields = expanded.split(" ")
    if len(fields) != 5:
        raise ValueError(
            "Cron-Ausdruck muss genau 5 Felder haben (Minute Stunde Tag Monat Wochentag) oder ein Kürzel (@hourly, @daily, @weekly, @monthly)."
        )
    minutes, _ = _parse_field(fields[0], 0, 59)
    hours, _ = _parse_field(fields[1], 0, 23)
    doms, dom_wild = _parse_field(fields[2], 1, 31)
    months, _ = _parse_field(fields[3], 1, 12, MONTH_NAMES)
    dows, dow_wild = _parse_field(fields[4], 0, 7, DOW_NAMES, fold_seven=True)
    return CronSchedule(cleaned, minutes, hours, doms, months, dows, dom_wild, dow_wild)


def next_run_after(expr, after_ts=None, tz_name=None):
    schedule = parse_schedule(expr)
    return schedule.next_after(time.time() if after_ts is None else after_ts, tz_name=tz_name)


_entries_cache_key = None
_entries_cache_val = None


def _all_entries():
    global _entries_cache_key, _entries_cache_val
    raw_path = os.getenv("AI_CRON_JOBS", "").strip()
    if not raw_path:
        return {}
    path = Path(raw_path)
    try:
        st = path.stat()
    except OSError:
        return {}
    if not path.is_file():
        return {}
    cache_key = (str(path), st.st_mtime_ns, st.st_size)
    if cache_key == _entries_cache_key and _entries_cache_val is not None:
        return dict(_entries_cache_val)
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    entries = {}
    for name, spec in data.items():
        if not isinstance(spec, dict):
            continue
        try:
            vname = validate_name(name)
            sched = parse_schedule(spec.get("schedule"))
            script = scripts_store.validate_name(spec.get("script"))
            desc = validate_description(spec.get("description", ""))
            project = validate_project(spec.get("project"))
            chat = validate_chat(spec.get("chat", "main"))
            args = scripts_store.validate_args(spec.get("args", []))
            enabled = bool(spec.get("enabled", True))
            tz_name = validate_timezone(spec.get("timezone"))
            start_vm = bool(spec.get("startVm", False))
            watch_paths = scripts_store.validate_host_paths(spec.get("watchPaths", []), field="watchPaths")
            overlap = validate_overlap(spec.get("overlap", "skip"))
        except ValueError:
            continue
        entries[vname] = {
            "name": vname,
            "description": desc,
            "schedule": sched.expr,
            "script": script,
            "project": project,
            "chat": chat,
            "args": args,
            "enabled": enabled,
            "timezone": tz_name,
            "startVm": start_vm,
            "watchPaths": watch_paths,
            "overlap": overlap,
            "updatedAt": st.st_mtime,
            "readonly": True,
            "_schedule": sched,
        }
    _entries_cache_key = cache_key
    _entries_cache_val = entries
    return dict(entries)


def _public_entry(entry):
    return {
        "name": entry["name"],
        "description": entry["description"],
        "schedule": entry["schedule"],
        "script": entry["script"],
        "project": entry["project"],
        "chat": entry["chat"],
        "args": list(entry["args"]),
        "defaultEnabled": entry["enabled"],
        "timezone": entry["timezone"],
        "startVm": entry["startVm"],
        "watchPaths": list(entry["watchPaths"]),
        "overlap": entry["overlap"],
        "updatedAt": entry["updatedAt"],
        "readonly": True,
    }


def list_jobs():
    with lock:
        entries = _all_entries()
        return [_public_entry(entries[name]) for name in sorted(entries)]


def get_job(name):
    validate_name(name)
    with lock:
        entry = _all_entries().get(name)
        return _public_entry(entry) if entry else None


def get_job_with_schedule(name):
    validate_name(name)
    with lock:
        entry = _all_entries().get(name)
        return dict(entry) if entry else None


def all_jobs_with_schedules():
    with lock:
        entries = _all_entries()
        return [dict(entries[name]) for name in sorted(entries)]
