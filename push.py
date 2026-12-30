"""UnifiedPush delivery with per-device RFC 8291 encryption."""

import base64
import json
import os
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
    if "subscription" not in {row[1] for row in db.execute("PRAGMA table_info(push_endpoints)")}:
        db.execute("ALTER TABLE push_endpoints ADD COLUMN subscription TEXT")


def device_keys(subscription):
    from cryptography.hazmat.primitives.asymmetric import ec
    try:
        public, auth = (base64.b64decode(subscription[k], validate=True) for k in ("public", "auth"))
        if len(public) != 65 or len(auth) != 16:
            raise ValueError
        return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), public), public, auth
    except (ValueError, KeyError, TypeError) as exc:
        raise ValueError("Invalid push subscription") from exc


def encrypt(subscription, payload):
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    remote, public, auth = device_keys(subscription)
    sender = ec.generate_private_key(ec.SECP256R1())
    point = sender.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    salt = os.urandom(16)

    def derive(secret, salt, info, length):
        return HKDF(hashes.SHA256(), length, salt, info).derive(secret)

    ikm = derive(sender.exchange(ec.ECDH(), remote), auth, b"WebPush: info\0" + public + point, 32)
    key = derive(ikm, salt, b"Content-Encoding: aes128gcm\0", 16)
    nonce = derive(ikm, salt, b"Content-Encoding: nonce\0", 12)
    header = salt + (4096).to_bytes(4, "big") + bytes([len(point)]) + point
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    if len(data) > 3993:
        raise ValueError("Push too large")
    return header + AESGCM(key).encrypt(nonce, data + b"\x02", None)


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


def register(db, db_lock, token, endpoint, subscription=None):
    if subscription is not None:
        device_keys(subscription)
    if not validate_token(token):
        raise ValueError("Invalid push token")
    if not validate_endpoint(endpoint):
        raise ValueError("HTTPS push endpoint required")
    with db_lock, db:
        db.execute(
            "INSERT OR REPLACE INTO push_endpoints(token, endpoint, updated, subscription) VALUES(?,?,?,?)",
            (token, endpoint, time.time(), json.dumps(subscription) if subscription else None),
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
    encrypted = isinstance(payload, bytes)
    data = payload if encrypted else json.dumps(payload).encode()
    req = urllib.request.Request(
        endpoint,
        data,
        method="POST",
        headers={
            "Content-Type": "application/octet-stream" if encrypted else "application/json",
            **({"Content-Encoding": "aes128gcm"} if encrypted else {}),
            "TTL": "86400",
            "Urgency": "high",
            "User-Agent": user_agent,
        },
    )
    with urllib.request.urlopen(req, timeout=15) as response:
        return response.status


def deliver(db, db_lock, payload, user_agent, target_token=None, details=None):
    with db_lock:
        if target_token is None:
            rows = db.execute("SELECT token, endpoint, subscription FROM push_endpoints").fetchall()
        else:
            rows = db.execute(
                "SELECT token, endpoint, subscription FROM push_endpoints WHERE token=?",
                (target_token,),
            ).fetchall()
    sent = 0
    errors = []
    for token, endpoint, subscription in rows:
        try:
            message = encrypt(json.loads(subscription), payload | (details or {})) if subscription else payload
            post(endpoint, message, user_agent)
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


def notify(db, db_lock, event, user_agent, details=None):
    with db_lock:
        has_any = db.execute("SELECT 1 FROM push_endpoints LIMIT 1").fetchone()
    if not has_any:
        return
    payload = {"v": 1, "event": event, "id": uuid.uuid4().hex}
    threading.Thread(
        target=deliver,
        args=(db, db_lock, payload, user_agent),
        kwargs={"details": {"sentAt": time.time_ns() // 1000, **(details or {})}},
        daemon=True,
    ).start()


def test(db, db_lock, user_agent, target_token=None):
    if target_token is not None and not validate_token(target_token):
        raise ValueError("Invalid push token")
    payload = {"v": 1, "event": "test", "id": uuid.uuid4().hex}
    return deliver(db, db_lock, payload, user_agent, target_token)
