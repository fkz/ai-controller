"""UnifiedPush wake-up delivery. Only opaque event types are sent to push relays."""

import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

TOKEN_RE = re.compile(r"[A-Za-z0-9._-]{1,128}")


def init(db):
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS push_endpoints(
            token TEXT PRIMARY KEY,
            endpoint TEXT NOT NULL,
            updated REAL NOT NULL
        )
        """
    )


def validate_token(token):
    return isinstance(token, str) and bool(TOKEN_RE.fullmatch(token))


def validate_endpoint(endpoint):
    if not isinstance(endpoint, str) or not 0 < len(endpoint) <= 2048:
        return False
    url = urllib.parse.urlsplit(endpoint)
    return (
        url.scheme == "https"
        and bool(url.hostname)
        and url.username is None
        and url.password is None
        and not url.fragment
    )


def register(db, db_lock, token, endpoint):
    if not validate_token(token):
        raise ValueError("Invalid push token")
    if not validate_endpoint(endpoint):
        raise ValueError("HTTPS push endpoint required")
    with db_lock, db:
        db.execute(
            "INSERT OR REPLACE INTO push_endpoints(token, endpoint, updated) VALUES(?,?,?)",
            (token, endpoint, time.time()),
        )


def unregister(db, db_lock, token):
    if not validate_token(token):
        raise ValueError("Invalid push token")
    with db_lock, db:
        db.execute("DELETE FROM push_endpoints WHERE token=?", (token,))


def status(db, db_lock, token=None):
    with db_lock:
        (count,) = db.execute("SELECT COUNT(*) FROM push_endpoints").fetchone()
        result = {"count": count}
        if token is not None:
            row = db.execute(
                "SELECT 1 FROM push_endpoints WHERE token=?", (token,)
            ).fetchone()
            result["registered"] = bool(row)
        return result


def post(endpoint, payload, user_agent):
    data = json.dumps(payload).encode()
    req = urllib.request.Request(
        endpoint,
        data,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "TTL": "86400",
            "Urgency": "high",
            "User-Agent": user_agent,
        },
    )
    with urllib.request.urlopen(req, timeout=15) as response:
        return response.status


def deliver(db, db_lock, payload, user_agent, target_token=None):
    with db_lock:
        if target_token is None:
            rows = db.execute("SELECT token, endpoint FROM push_endpoints").fetchall()
        else:
            rows = db.execute(
                "SELECT token, endpoint FROM push_endpoints WHERE token=?",
                (target_token,),
            ).fetchall()
    sent = 0
    errors = []
    for token, endpoint in rows:
        try:
            post(endpoint, payload, user_agent)
            sent += 1
        except urllib.error.HTTPError as exc:
            if exc.code in (404, 410):
                with db_lock, db:
                    db.execute("DELETE FROM push_endpoints WHERE token=?", (token,))
            errors.append(f"HTTP {exc.code}")
            print("Push delivery failed", exc.code, flush=True)
        except Exception as exc:
            errors.append(type(exc).__name__)
            print("Push delivery failed", type(exc).__name__, flush=True)
    return sent, errors, len(rows)


def notify(db, db_lock, event, user_agent):
    with db_lock:
        has_any = db.execute("SELECT 1 FROM push_endpoints LIMIT 1").fetchone()
    if not has_any:
        return
    payload = {"v": 1, "event": event, "id": uuid.uuid4().hex}
    threading.Thread(
        target=deliver,
        args=(db, db_lock, payload, user_agent),
        daemon=True,
    ).start()


def test(db, db_lock, user_agent, target_token=None):
    if target_token is not None and not validate_token(target_token):
        raise ValueError("Invalid push token")
    payload = {"v": 1, "event": "test", "id": uuid.uuid4().hex}
    return deliver(db, db_lock, payload, user_agent, target_token)
