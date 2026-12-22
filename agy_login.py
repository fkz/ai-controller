"""One private Google CLI profile per controller, with a timed browser login."""
import base64
from datetime import datetime
import json
import os
import queue
import re
import shutil
import subprocess
import threading

import account
import worker

lock = threading.RLock()
limits_lock = threading.Lock()
pending = None
FILES = ("antigravity-oauth-token", "antigravity-oauth-token-unified",
         "antigravity-oauth-token-unified-session")


def home():
    return worker.STATE / "agy-login"


def credentials():
    folder = home() / ".gemini" / "antigravity-cli"
    return [folder / name for name in FILES]


def selected_token():
    # agy 1.6.1 checks marker existence, even when the file is empty.
    legacy, unified, marker = credentials()
    return ("unified", unified) if marker.is_file() else ("legacy", legacy)


def status():
    with lock:
        if pending:
            return dict(state="pending", url=pending[1])
        _, token = selected_token()
        return dict(state="connected" if token.is_file() and token.stat().st_size else "disconnected")


def access():
    with lock:
        if status()["state"] != "connected":
            raise account.LoginRequired("Bitte Antigravity anmelden.")
        mode, token = selected_token()
        return mode + " " + base64.b64encode(token.read_bytes()).decode()


def cancel(proc):
    global pending
    with lock:
        if pending and pending[0] is proc:
            pending = None
            proc.kill()
            proc.communicate()


def manage(action, code=None):
    global pending
    with lock:
        if action == "logout":
            if pending:
                cancel(pending[0])
            if home().exists():
                shutil.rmtree(home())
            return status()
        if action == "login":
            if status()["state"] != "disconnected":
                return status()
            home().mkdir(mode=0o700, parents=True, exist_ok=True)
            proc = subprocess.Popen(
                ["agy", "login", "--no-browser"], cwd=home(),
                env=dict(os.environ, HOME=str(home())), text=True,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            links = queue.Queue()

            def read_link():
                for line in proc.stdout:
                    if line.strip().startswith("https://accounts.google.com/"):
                        links.put(line.strip())
                        return
                links.put(None)

            reader = threading.Thread(target=read_link, daemon=True)
            reader.start()
            reader.join(15)
            url = None if reader.is_alive() else links.get_nowait()
            if not url:
                proc.kill()
                reader.join()
                proc.communicate()
                raise account.LoginRequired("Google-Anmeldung konnte nicht gestartet werden.")
            pending = proc, url
            timer = threading.Timer(600, cancel, args=(proc,))
            timer.daemon = True
            timer.start()
            return status()
        if action != "confirm" or not pending or not isinstance(code, str) or not code.strip():
            raise account.LoginRequired("Google-Anmeldung starten und Code eingeben.")
        proc, _ = pending
        pending = None
        try:
            proc.communicate(code.strip() + "\n", timeout=60)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
        if proc.returncode or status()["state"] != "connected":
            manage("logout")
            raise account.LoginRequired("Google-Anmeldung fehlgeschlagen. Bitte erneut anmelden.")
        return status()


def _window_kind(text):
    if not text:
        return None
    low = text.strip().lower()
    if re.search(r"(?:^|[^a-z0-9])(5\s*-?\s*(h|hr|hrs|hour|hours|std|stunde|stunden)|five\s*-?\s*hour)(?:$|[^a-z0-9])", low):
        return "5-Stunden-Fenster"
    if re.search(r"(?:^|[^a-z0-9])(weekly|week|woche|7\s*-?\s*(d|day|days|tage|tagen))(?:$|[^a-z0-9])", low):
        return "Wochenfenster"
    if re.search(r"(?:^|[^a-z0-9])(daily|24\s*-?\s*h|1\s*-?\s*day)(?:$|[^a-z0-9])", low):
        return "Tagesfenster"
    return None


def _bucket_label(bucket):
    name = (bucket.get("name") or "").strip()
    window = (bucket.get("window") or "").strip()
    bid = (bucket.get("id") or "").strip()
    kind = _window_kind(window) or _window_kind(name) or _window_kind(bid)
    if kind:
        if name and not _window_kind(name) and name.lower() != bid.lower():
            return f"{name} · {kind}"
        return kind
    return name or window or bid or "Kontingent"


def _parse_reset(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        ts = int(datetime.fromisoformat(value.strip().replace("Z", "+00:00")).timestamp())
    except ValueError:
        return None
    return ts if ts > 0 else None


def parse_limits(payload):
    if not isinstance(payload, dict):
        raise ValueError("Invalid usage JSON")
    cmd = payload.get("command")
    if payload.get("status") == "error" or (payload.get("error") and not cmd):
        raise RuntimeError("Antigravity usage command failed")
    data = cmd.get("data") if isinstance(cmd, dict) else None
    if not isinstance(data, dict):
        raise ValueError("Missing usage data")
    groups = []
    for group in data.get("groups") or []:
        if not isinstance(group, dict):
            continue
        windows = []
        for bucket in group.get("buckets") or []:
            if not isinstance(bucket, dict):
                continue
            frac = bucket.get("remaining_fraction")
            used = None
            if isinstance(frac, (int, float)) and not isinstance(frac, bool):
                clamped = max(0.0, min(1.0, float(frac)))
                used = max(0, min(100, round((1.0 - clamped) * 100)))
            entry = dict(
                label=_bucket_label(bucket),
                usedPercent=used,
                resetsAt=_parse_reset(bucket.get("reset_time")),
            )
            if bucket.get("disabled"):
                entry["disabled"] = True
            amount = bucket.get("remaining_amount")
            if used is None and isinstance(amount, int) and not isinstance(amount, bool):
                entry["remainingAmount"] = amount
            if bucket.get("description"):
                entry["description"] = str(bucket["description"])
            windows.append(entry)
        item = dict(name=(group.get("name") or "").strip() or "Antigravity", windows=windows)
        if group.get("description"):
            item["description"] = str(group["description"])
        if windows or item.get("description"):
            groups.append(item)
    out = dict(state="connected", groups=groups)
    if data.get("plan"):
        out["plan"] = str(data["plan"])
    if data.get("description"):
        out["description"] = str(data["description"])
    return out


def limits():
    state = status()["state"]
    if state != "connected":
        return dict(state=state)
    with limits_lock:
        state = status()["state"]
        if state != "connected":
            return dict(state=state)
        try:
            proc = subprocess.run(
                ["agy", "--no-server", "usage", "--json"],
                cwd=home(),
                env=dict(os.environ, HOME=str(home())),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=30,
            )
            if proc.returncode != 0:
                raise RuntimeError("agy usage failed")
            parsed = parse_limits(json.loads(proc.stdout))
        except Exception as exc:
            print("Antigravity limits failed", type(exc).__name__, flush=True)
            return dict(state="error", error="Antigravity-Kontingent konnte nicht geladen werden.")
        state = status()["state"]
        if state != "connected":
            return dict(state=state)
        return parsed
