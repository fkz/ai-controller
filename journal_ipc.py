#!/usr/bin/env python3
"""File-based IPC client and systemd helper for sandboxed journalctl queries.

Architecture:
  1. The sandboxed controller script runs in ``client`` mode inside bubblewrap
     (``network = false``, ``writePaths = [spoolDir]``) with no access to
     ``systemd-journal`` or host journal files. It writes a validated JSON
     request atomically to ``<spoolDir>/<req-id>.req`` and polls for
     ``<spoolDir>/<req-id>.res``.
  2. A dedicated ``systemd.path`` unit watches ``<spoolDir>/*.req`` and triggers
     a hardened ``ai-controller-journal.service`` running in ``helper`` mode
     with ``SupplementaryGroups = [ "systemd-journal" ]``. The helper enforces
     strict input validation, ``allowedUnits``, output byte caps, and timeouts,
     executes ``journalctl --no-pager``, and writes the response atomically to
     ``<spoolDir>/<req-id>.res``.
"""

import json
import os
import re
import secrets
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path

REQ_ID_RE = re.compile(r"^req-[0-9a-f]{32}$")
REQ_FILE_RE = re.compile(r"^(req-[0-9a-f]{32})\.req$")
UNIT_RE = re.compile(r"^[A-Za-z0-9@._:-]{1,256}$")
TIME_RE = re.compile(r"^[A-Za-z0-9@ .:+_-]{1,64}$")
_PRIO_ATOM = r"(?:emerg|alert|crit|err|warning|notice|info|debug|[0-7])"
PRIORITY_RE = re.compile(rf"^{_PRIO_ATOM}(?:\.\.{_PRIO_ATOM})?$")

UNIT_SUFFIXES = (
    ".service",
    ".socket",
    ".device",
    ".mount",
    ".automount",
    ".swap",
    ".target",
    ".path",
    ".timer",
    ".slice",
    ".scope",
)

MAX_REQ_BYTES = 4096
STALE_SECONDS = 300
POLL_INTERVAL = 0.05

USAGE = (
    "Usage: journalctl <unit> [lines] "
    "[--since <timestamp>] [--until <timestamp>] [--priority <level>]"
)


def validate_unit(unit):
    if not isinstance(unit, str):
        raise ValueError("Unit name must be a string.")
    unit = unit.strip()
    if not unit or not UNIT_RE.fullmatch(unit):
        raise ValueError(f"Invalid systemd unit name: {unit!r}")
    if unit.startswith("-") or unit.startswith(".") or ".." in unit:
        raise ValueError(f"Invalid systemd unit name: {unit!r}")
    return unit


def normalize_unit(unit):
    unit = validate_unit(unit)
    if unit.endswith(UNIT_SUFFIXES):
        return unit
    return f"{unit}.service"


def is_unit_allowed(unit, allowed_units):
    norm = normalize_unit(unit)
    if allowed_units is None:
        return True
    allowed_norm = {normalize_unit(u) for u in allowed_units}
    return norm in allowed_norm


def validate_lines(raw, *, default_lines=200, max_lines=1000):
    if raw is None or raw == "":
        lines = int(default_lines)
    elif isinstance(raw, bool):
        raise ValueError(f"Invalid line count (1..{max_lines}): {raw!r}")
    elif isinstance(raw, int):
        lines = raw
    elif isinstance(raw, str) and re.fullmatch(r"[0-9]+", raw.strip()):
        lines = int(raw.strip())
    else:
        raise ValueError(f"Invalid line count (1..{max_lines}): {raw!r}")
    if lines < 1 or lines > max_lines:
        raise ValueError(f"Invalid line count (1..{max_lines}): {lines}")
    return lines


def validate_timestamp(raw, *, field):
    if raw is None or raw == "":
        return None
    if not isinstance(raw, str):
        raise ValueError(f"Invalid {field} timestamp.")
    val = raw.strip()
    if not val or not TIME_RE.fullmatch(val):
        raise ValueError(f"Invalid {field} timestamp: {val!r}")
    return val


def validate_priority(raw):
    if raw is None or raw == "":
        return None
    if not isinstance(raw, str):
        raise ValueError("Invalid priority.")
    val = raw.strip().lower()
    if not val or not PRIORITY_RE.fullmatch(val):
        raise ValueError(f"Invalid priority: {raw!r}")
    return val


def parse_client_args(argv, *, default_lines=200, max_lines=1000):
    """Parse user/agent CLI arguments into a validated journal request dict."""
    unit = None
    lines_raw = None
    since = None
    until = None
    priority = None
    positionals = []

    i = 0
    n = len(argv)
    while i < n:
        arg = argv[i]
        if arg in ("-h", "--help"):
            raise ValueError(USAGE)
        elif arg in ("-u", "--unit"):
            i += 1
            if i >= n:
                raise ValueError("Missing value for --unit.")
            unit = argv[i]
        elif arg.startswith("--unit="):
            unit = arg.split("=", 1)[1]
        elif arg in ("-n", "--lines"):
            i += 1
            if i >= n:
                raise ValueError("Missing value for --lines.")
            lines_raw = argv[i]
        elif arg.startswith("--lines="):
            lines_raw = arg.split("=", 1)[1]
        elif arg == "--since":
            i += 1
            if i >= n:
                raise ValueError("Missing value for --since.")
            since = argv[i]
        elif arg.startswith("--since="):
            since = arg.split("=", 1)[1]
        elif arg == "--until":
            i += 1
            if i >= n:
                raise ValueError("Missing value for --until.")
            until = argv[i]
        elif arg.startswith("--until="):
            until = arg.split("=", 1)[1]
        elif arg in ("-p", "--priority"):
            i += 1
            if i >= n:
                raise ValueError("Missing value for --priority.")
            priority = argv[i]
        elif arg.startswith("--priority="):
            priority = arg.split("=", 1)[1]
        elif arg == "--":
            positionals.extend(argv[i + 1 :])
            break
        elif arg.startswith("-"):
            raise ValueError(f"Unsupported option: {arg}\n{USAGE}")
        else:
            positionals.append(arg)
        i += 1

    for pos in positionals:
        if unit is None:
            unit = pos
        elif lines_raw is None:
            lines_raw = pos
        else:
            raise ValueError(f"Unexpected extra argument: {pos}\n{USAGE}")

    if unit is None:
        raise ValueError(USAGE)

    return validate_request_payload(
        {
            "unit": unit,
            "lines": lines_raw,
            "since": since,
            "until": until,
            "priority": priority,
        },
        default_lines=default_lines,
        max_lines=max_lines,
    )


def validate_request_payload(payload, *, default_lines=200, max_lines=1000, allowed_units=None):
    if not isinstance(payload, dict):
        raise ValueError("Request payload must be a JSON object.")
    unit = validate_unit(payload.get("unit"))
    if not is_unit_allowed(unit, allowed_units):
        raise ValueError(f"Unit {unit!r} is not in allowedUnits.")
    lines = validate_lines(
        payload.get("lines"),
        default_lines=default_lines,
        max_lines=max_lines,
    )
    since = validate_timestamp(payload.get("since"), field="since")
    until = validate_timestamp(payload.get("until"), field="until")
    priority = validate_priority(payload.get("priority"))
    out = {"unit": unit, "lines": lines}
    if since is not None:
        out["since"] = since
    if until is not None:
        out["until"] = until
    if priority is not None:
        out["priority"] = priority
    return out


def _safe_unlink(path):
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


def _read_nofollow(path, *, max_bytes):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError("Refusing non-regular file.")
        chunks = []
        total = 0
        while True:
            chunk = os.read(fd, min(65536, max_bytes - total + 1))
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise ValueError(f"File exceeds size limit ({max_bytes} bytes).")
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def _atomic_write_json(spool_dir, tmp_name, final_name, payload, *, mode):
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    tmp_path = Path(spool_dir) / tmp_name
    final_path = Path(spool_dir) / final_name
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    try:
        view = memoryview(raw)
        written = 0
        while written < len(view):
            written += os.write(fd, view[written:])
        os.close(fd)
        fd = -1
        os.replace(tmp_path, final_path)
    except Exception:
        if fd >= 0:
            os.close(fd)
        _safe_unlink(tmp_path)
        raise


def _truncate_output(raw_bytes, max_bytes, *, keep_tail=True):
    if len(raw_bytes) <= max_bytes:
        return raw_bytes.decode("utf-8", errors="replace"), False
    if keep_tail:
        tail = raw_bytes[-max_bytes:]
        # Avoid starting in the middle of a line when possible
        nl = tail.find(b"\n")
        if 0 <= nl < len(tail) - 1:
            tail = tail[nl + 1 :]
        notice = f"[journalctl output truncated to last {max_bytes} bytes]\n"
        return notice + tail.decode("utf-8", errors="replace"), True
    head = raw_bytes[:max_bytes]
    notice = f"\n[journalctl stderr truncated to first {max_bytes} bytes]\n"
    return head.decode("utf-8", errors="replace") + notice, True


def cleanup_stale_files(spool_dir, *, max_age_seconds=STALE_SECONDS, now=None):
    now = time.time() if now is None else now
    try:
        entries = list(os.scandir(spool_dir))
    except OSError:
        return
    for entry in entries:
        try:
            st = entry.stat(follow_symlinks=False)
        except FileNotFoundError:
            continue
        if stat.S_ISDIR(st.st_mode):
            continue
        if (now - st.st_mtime) > max_age_seconds:
            _safe_unlink(entry.path)


def execute_journal_request(
    req,
    *,
    journalctl_bin="journalctl",
    max_output_bytes=524288,
    timeout=30,
):
    cmd = [
        journalctl_bin,
        "--no-pager",
        f"--unit={req['unit']}",
        f"--lines={req['lines']}",
    ]
    if "since" in req:
        cmd.append(f"--since={req['since']}")
    if "until" in req:
        cmd.append(f"--until={req['until']}")
    if "priority" in req:
        cmd.append(f"--priority={req['priority']}")

    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {
            "returncode": 124,
            "stdout": "",
            "stderr": f"journalctl timed out after {timeout}s.\n",
            "truncated": False,
        }
    except OSError as exc:
        return {
            "returncode": 127,
            "stdout": "",
            "stderr": f"Failed to execute journalctl: {exc}\n",
            "truncated": False,
        }

    stdout_budget = max(1024, int(max_output_bytes))
    stderr_budget = min(65536, stdout_budget)
    stdout_text, out_trunc = _truncate_output(proc.stdout or b"", stdout_budget, keep_tail=True)
    stderr_text, err_trunc = _truncate_output(proc.stderr or b"", stderr_budget, keep_tail=False)
    return {
        "returncode": int(proc.returncode),
        "stdout": stdout_text,
        "stderr": stderr_text,
        "truncated": bool(out_trunc or err_trunc),
    }


def process_spool_dir(
    spool_dir,
    *,
    journalctl_bin="journalctl",
    allowed_units=None,
    default_lines=200,
    max_lines=1000,
    max_output_bytes=524288,
    timeout=30,
    stale_seconds=STALE_SECONDS,
):
    spool_path = Path(spool_dir)
    cleanup_stale_files(spool_path, max_age_seconds=stale_seconds)
    processed = 0

    while True:
        req_entries = []
        for entry in os.scandir(spool_path):
            if entry.name.endswith(".req"):
                req_entries.append(entry)
        req_entries.sort(key=lambda e: e.name)
        if not req_entries:
            break

        for entry in req_entries:
            match = REQ_FILE_RE.fullmatch(entry.name)
            try:
                is_reg = entry.is_file(follow_symlinks=False)
            except OSError:
                is_reg = False
            if not match or not is_reg:
                if not entry.is_dir(follow_symlinks=False):
                    print(
                        f"ai-controller-journal: removing invalid request entry {entry.name!r}",
                        file=sys.stderr,
                    )
                    _safe_unlink(entry.path)
                continue

            req_id = match.group(1)
            work_path = spool_path / f"{req_id}.work"
            try:
                os.replace(entry.path, work_path)
            except FileNotFoundError:
                continue

            try:
                try:
                    raw = _read_nofollow(work_path, max_bytes=MAX_REQ_BYTES)
                    payload = json.loads(raw.decode("utf-8"))
                    req = validate_request_payload(
                        payload,
                        default_lines=default_lines,
                        max_lines=max_lines,
                        allowed_units=allowed_units,
                    )
                except Exception as exc:
                    resp = {
                        "returncode": 2,
                        "stdout": "",
                        "stderr": f"journalctl: {exc}\n",
                        "truncated": False,
                    }
                else:
                    resp = execute_journal_request(
                        req,
                        journalctl_bin=journalctl_bin,
                        max_output_bytes=max_output_bytes,
                        timeout=timeout,
                    )

                _atomic_write_json(
                    spool_path,
                    f"{req_id}.res.tmp",
                    f"{req_id}.res",
                    resp,
                    mode=0o640,
                )
                processed += 1
            finally:
                _safe_unlink(work_path)

    return processed


def run_client(
    argv,
    *,
    spool_dir,
    default_lines=200,
    max_lines=1000,
    timeout=30,
    poll_interval=POLL_INTERVAL,
    max_response_bytes=16 * 1024 * 1024,
):
    try:
        req = parse_client_args(argv, default_lines=default_lines, max_lines=max_lines)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    spool_path = Path(spool_dir)
    if not spool_path.is_dir():
        print(
            f"journalctl: spool directory not available: {spool_path}",
            file=sys.stderr,
        )
        return 1

    req_id = f"req-{secrets.token_hex(16)}"
    tmp_path = spool_path / f"{req_id}.tmp"
    req_path = spool_path / f"{req_id}.req"
    res_path = spool_path / f"{req_id}.res"

    def _on_term(_signum, _frame):
        raise KeyboardInterrupt()

    prev_term = signal.signal(signal.SIGTERM, _on_term)
    prev_int = signal.signal(signal.SIGINT, _on_term)
    old_umask = os.umask(0o022)
    try:
        try:
            _atomic_write_json(spool_path, tmp_path.name, req_path.name, req, mode=0o644)
        except OSError as exc:
            print(f"journalctl: failed to write request to {spool_path}: {exc}", file=sys.stderr)
            return 1
        wait_seconds = max(5.0, float(timeout) - 2.0) if float(timeout) > 5.0 else float(timeout)
        deadline = time.monotonic() + wait_seconds
        while True:
            if res_path.exists():
                raw = _read_nofollow(res_path, max_bytes=max_response_bytes)
                _safe_unlink(res_path)
                resp = json.loads(raw.decode("utf-8"))
                out_text = resp.get("stdout", "")
                err_text = resp.get("stderr", "")
                if out_text:
                    sys.stdout.write(out_text)
                    sys.stdout.flush()
                if err_text:
                    sys.stderr.write(err_text)
                    sys.stderr.flush()
                return int(resp.get("returncode", 1))
            if time.monotonic() >= deadline:
                print(
                    "journalctl: timed out waiting for ai-controller-journal helper "
                    "(is ai-controller-journal.path active?).",
                    file=sys.stderr,
                )
                return 124
            time.sleep(poll_interval)
    except KeyboardInterrupt:
        return 130
    finally:
        os.umask(old_umask)
        signal.signal(signal.SIGTERM, prev_term)
        signal.signal(signal.SIGINT, prev_int)
        _safe_unlink(tmp_path)
        _safe_unlink(req_path)
        _safe_unlink(res_path)


def _parse_flag_value(args, flag, default=None):
    for idx, val in enumerate(args):
        if val == flag and idx + 1 < len(args):
            return args[idx + 1]
    return default


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print("Usage: journal_ipc.py <client|helper> ...", file=sys.stderr)
        return 2

    mode = args[0]
    rest = args[1:]

    if mode == "client":
        if "--" in rest:
            sep = rest.index("--")
            own_args = rest[:sep]
            user_args = rest[sep + 1 :]
        else:
            own_args = rest
            user_args = []
        spool_dir = _parse_flag_value(own_args, "--spool-dir", "/run/ai-controller-journal")
        default_lines = int(_parse_flag_value(own_args, "--default-lines", "200"))
        max_lines = int(_parse_flag_value(own_args, "--max-lines", "1000"))
        timeout = int(_parse_flag_value(own_args, "--timeout", "30"))
        max_output_bytes = int(_parse_flag_value(own_args, "--max-output-bytes", "524288"))
        return run_client(
            user_args,
            spool_dir=spool_dir,
            default_lines=default_lines,
            max_lines=max_lines,
            timeout=timeout,
            max_response_bytes=max(16 * 1024 * 1024, max_output_bytes * 8),
        )

    if mode == "helper":
        cfg_path = _parse_flag_value(rest, "--config")
        if not cfg_path:
            print("Usage: journal_ipc.py helper --config <config.json>", file=sys.stderr)
            return 2
        cfg = json.loads(Path(cfg_path).read_text(encoding="utf-8"))
        raw_timeout = int(cfg.get("timeout", 30))
        exec_timeout = max(1, raw_timeout - 4) if raw_timeout > 5 else raw_timeout
        process_spool_dir(
            cfg["spoolDir"],
            journalctl_bin=cfg.get("journalctl", "journalctl"),
            allowed_units=cfg.get("allowedUnits"),
            default_lines=int(cfg.get("defaultLines", 200)),
            max_lines=int(cfg.get("maxLines", 1000)),
            max_output_bytes=int(cfg.get("maxOutputBytes", 524288)),
            timeout=exec_timeout,
        )
        return 0

    print(f"Unknown mode: {mode}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
