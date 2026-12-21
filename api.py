"""Single-controller service. Run from a persistent, private working directory."""

import contextlib
import fcntl
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import urllib.parse
import uuid

import storage
import worker

IDLE_SECONDS = int(os.getenv("IDLE_MINUTES", "30")) * 60
if IDLE_SECONDS < 60:
    raise ValueError("IDLE_MINUTES must be positive")
locks = {}
# Login challenges must never enter the event log, snapshots, or SQLite.
logins = {}
db_lock = threading.Lock()


def init():
    global db, token, lock_file
    os.umask(0o077)
    worker.STATE.mkdir(exist_ok=True)
    lock_file = (worker.STATE / "controller.lock").open("a")
    fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    if not worker.SSH_KEY.exists():
        subprocess.run(
            ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(worker.SSH_KEY)],
            check=True,
        )
    key = worker.STATE / "api-token"
    if not key.exists():
        key.write_text(secrets.token_urlsafe(32))
    token = key.read_text().strip()
    if not token:
        raise ValueError("Empty API token")
    db = sqlite3.connect(worker.STATE / "projects.sqlite", check_same_thread=False)
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY, body TEXT);
        CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY, project TEXT, ts REAL, body TEXT);
        CREATE INDEX IF NOT EXISTS by_project ON events(project,seq);
    """
    )


def save(p, status):
    p["status"] = status
    with db_lock, db:
        db.execute(
            "INSERT OR REPLACE INTO projects VALUES (?,?)", (p["id"], json.dumps(p))
        )


def projects():
    with db_lock:
        return {k: json.loads(v) for k, v in db.execute("SELECT id,body FROM projects")}


def event(p, body):
    with db_lock, db:
        db.execute(
            "INSERT INTO events(project,ts,body) VALUES(?,?,?)",
            (p["id"], time.time(), json.dumps(body)),
        )


def history(p):
    with db_lock:
        return [
            dict(seq=i, time=t, event=json.loads(b))
            for i, t, b in db.execute(
                "SELECT seq,ts,body FROM events WHERE project=? ORDER BY seq",
                (p["id"],),
            )
        ]


class Conflict(Exception):
    pass


def start(p):
    if p["status"] == "running":
        return
    if p["status"] not in ("off", "starting"):
        raise Conflict("Finish the pending shutdown first")
    storage.check_config()
    worker.secret("hcloud")
    with tempfile.TemporaryDirectory() as work:
        archive = (
            storage.restore(Path(work), p["snapshot"]) if p.get("snapshot") else None
        )
        fresh = p["status"] == "off"
        if fresh:
            p.update(instance=uuid.uuid4().hex, vm=None)
            save(p, "starting")
            server = worker.create(p)
        else:
            server = worker.find(p)
            if not server:
                raise Conflict("No VM found. Check Hetzner, then POST /stop to reset.")
        p["vm"] = server["id"]
        save(p, "starting")
        p["ip"] = server["public_net"]["ipv4"]["ip"]
        save(p, "starting")
        worker.ready(p, archive)
        save(p, "running")


def stop(p):
    if p["status"] == "off":
        return
    if p["status"] == "starting":
        # No prompt can run before restore completes. Keep the previous snapshot.
        server = worker.find(p)
        if server:
            p["vm"] = server["id"]
            save(p, "deleting")
        else:
            if p.get("vm"):
                raise Conflict("Known VM missing from project lookup")
            save(p, "off")
            return
    if p["status"] != "deleting":
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            worker.backup(p, folder)
            p["snapshot"] = storage.publish(folder, p, history(p))
            save(p, "deleting")
    worker.remove(p)
    for k in ("instance", "vm", "ip"):
        p.pop(k, None)
    p.pop("idle_error", None)
    save(p, "off")


def chat(p, prompt):
    subscription = p.get("auth") == "chatgpt"
    if not subscription:
        worker.secret("openai")
    start(p)
    proc = worker.connect(p)
    # Avoid a fixed wall-clock cutoff on active, long-running turns.
    progress = time.monotonic()
    finished = threading.Event()

    def watchdog():
        while not finished.wait(30):
            if time.monotonic() - progress >= 1800:
                proc.kill()
                return

    threading.Thread(target=watchdog, daemon=True).start()

    def send(data):
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", **data}) + "\n")
        proc.stdin.flush()

    def rpc(i, method, params):
        send(dict(id=i, method=method, params=params))
        nonlocal progress
        for line in proc.stdout:
            progress = time.monotonic()
            msg = json.loads(line)
            if "method" in msg:
                if "id" in msg:
                    if (
                        subscription
                        and method == "authenticate"
                        and msg["method"] == "elicitation/create"
                    ):
                        challenge = msg["params"]
                        code = re.search(
                            r"code: ([A-Za-z0-9-]{4,32})\s*$",
                            challenge.get("message", ""),
                        )
                        if (
                            challenge.get("mode") != "url"
                            or not code
                            or challenge.get("url", "").rstrip("/")
                            != "https://auth.openai.com/codex/device"
                        ):
                            raise RuntimeError("Unexpected device login challenge")
                        logins[p["id"]] = {"code": code[1]}
                        send(
                            dict(
                                id=msg["id"],
                                result={"action": "accept", "content": None},
                            )
                        )
                    elif msg["method"] == "session/request_permission":
                        event(p, {"permission": "cancelled"})
                        send(
                            dict(
                                id=msg["id"],
                                result={"outcome": {"outcome": "cancelled"}},
                            )
                        )
                    else:
                        send(
                            dict(
                                id=msg["id"],
                                error={"code": -32601, "message": "Unsupported"},
                            )
                        )
                elif method == "session/prompt" and msg["method"] == "session/update":
                    event(p, msg["params"]["update"])
                continue
            if msg.get("id") == i:
                if "error" in msg:
                    raise RuntimeError(f"ACP {method} failed ({msg['error']['code']})")
                return msg["result"]
        raise RuntimeError("ACP disconnected")

    try:
        capabilities = {"elicitation": {"url": {}}} if subscription else {}
        rpc(1, "initialize", {"protocolVersion": 1, "clientCapabilities": capabilities})
        try:
            rpc(
                4,
                "authenticate",
                {"methodId": "chat-gpt-device-code" if subscription else "api-key"},
            )
        finally:
            logins.pop(p["id"], None)
        params = dict(cwd="/home/runner/workspace", mcpServers=[])
        if p.get("session"):
            rpc(2, "session/load", dict(params, sessionId=p["session"]))
        else:
            p["session"] = rpc(2, "session/new", params)["sessionId"]
            save(p, "running")
        event(p, dict(role="user", text=prompt))
        result = rpc(
            3,
            "session/prompt",
            dict(sessionId=p["session"], prompt=[dict(type="text", text=prompt)]),
        )
        event(p, result)
        return result
    finally:
        finished.set()
        with contextlib.suppress(BrokenPipeError):
            proc.stdin.close()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        proc.stdout.close()


def touch(pid):
    current = projects()[pid]
    current["last_activity"] = time.time()
    current.pop("idle_error", None)
    save(current, current["status"])


def sweep(now=None, *, background=False):
    """One slow backup must not block automatic shutdown of other projects."""
    now = time.time() if now is None else now
    for pid, row in projects().items():
        if row["status"] == "off":
            continue
        if now - row.get("last_activity", 0) < IDLE_SECONDS:
            continue
        lock = locks.setdefault(pid, threading.Lock())
        if not lock.acquire(False):
            continue
        if background:
            try:
                threading.Thread(
                    target=check_idle, args=(pid, lock, now), daemon=True
                ).start()
            except Exception:
                lock.release()
                raise
        else:
            check_idle(pid, lock, now)


def check_idle(pid, lock, now):
    try:
        p = projects()[pid]
        if p["status"] == "off":
            return
        if "last_activity" not in p:
            p["last_activity"] = now
            save(p, p["status"])
        if now - p["last_activity"] < IDLE_SECONDS:
            return
        if p["status"] == "running":
            age = worker.workspace_idle(p)
            if age < IDLE_SECONDS:
                p["last_activity"] = now - age
                p.pop("idle_error", None)
                save(p, p["status"])
                return
        stop(p)
        p.pop("idle_error", None)
        save(p, "off")
    except Exception as exc:
        print("Idle stop failed", pid, type(exc).__name__, flush=True)
        p = projects()[pid]
        p["idle_error"] = True
        save(p, p["status"])
    finally:
        lock.release()


def monitor():
    while True:
        try:
            sweep(background=True)
        except Exception as exc:
            print("Idle monitor failed", type(exc).__name__, flush=True)
        time.sleep(60)


def public(p):
    return {k: v for k, v in p.items() if k != "snapshot"} | {
        "backed_up": bool(p.get("snapshot")),
        "auth": p.get("auth", "api-key"),
        "busy": p["id"] in locks and locks[p["id"]].locked(),
        "login_required": p["id"] in logins,
        "idle_minutes": IDLE_SECONDS // 60,
    }


class Handler(BaseHTTPRequestHandler):
    def log_request(self, *args):
        pass

    def reply(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def file(self, src, size):
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Disposition", "attachment")
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        shutil.copyfileobj(src, self.wfile)

    def handle_api(self):
        if not hmac.compare_digest(
            self.headers.get("Authorization", "").encode(), ("Bearer " + token).encode()
        ):
            return self.reply(401, {"error": "Unauthorized"})
        try:
            url = urllib.parse.urlsplit(self.path)
            parts = url.path.strip("/").split("/")
            post = self.command == "POST"
            body = {}
            if post:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 <= length <= 1048576:
                    return self.reply(413, {})
                if length:
                    body = json.loads(self.rfile.read(length))
                    if not isinstance(body, dict):
                        return self.reply(400, {})
            if parts == ["projects"]:
                if not post:
                    return self.reply(200, [public(p) for p in projects().values()])
                name = body.get("name")
                if not isinstance(name, str) or not name.strip() or len(name) > 128:
                    return self.reply(400, {"error": "Invalid project name"})
                auth = body.get("auth", "chatgpt")
                if auth not in ("chatgpt", "api-key"):
                    return self.reply(400, {"error": "Invalid login method"})
                p = dict(id=uuid.uuid4().hex, name=name, agent="codex", auth=auth)
                save(p, "off")
                return self.reply(201, public(p))
            if len(parts) != 3 or parts[0] != "projects":
                return self.reply(404, {})
            _, pid, action = parts
            p = projects()[pid]
            if not post:
                if action == "login":
                    return self.reply(200, logins.get(pid, {}))
                if action == "history":
                    return self.reply(200, history(p))
                if action == "files":
                    return self.reply(200, p.get("snapshot", {}).get("files", {}))
                if action == "download":
                    name = urllib.parse.parse_qs(url.query)["path"][0]
                    return storage.download(p["snapshot"], name, self.file)
                return self.reply(404, {})
            lock = locks.setdefault(pid, threading.Lock())
            if not lock.acquire(False):
                raise Conflict("Project busy")
            try:
                p = projects()[pid]
                if action == "chat":
                    prompt = body.get("prompt")
                    if not isinstance(prompt, str) or not prompt.strip():
                        return self.reply(400, {"error": "Missing prompt"})
                    try:
                        result = chat(p, prompt)
                    finally:
                        touch(pid)
                elif action in ("start", "stop"):
                    try:
                        (start if action == "start" else stop)(p)
                    finally:
                        if action == "start":
                            touch(pid)
                    result = public(projects()[pid])
                else:
                    return self.reply(404, {})
            finally:
                lock.release()
            self.reply(200, result)
        except Conflict as exc:
            self.reply(409, {"error": str(exc)})
        except (json.JSONDecodeError, UnicodeDecodeError):
            self.reply(400, {"error": "Invalid JSON"})
        except KeyError:
            self.reply(404, {"error": "Missing project or file"})
        except FileNotFoundError as exc:
            self.reply(503, {"error": "Missing " + Path(exc.filename).name})
        except Exception as exc:
            print(
                "Operation failed",
                type(exc).__name__,
                getattr(exc, "code", ""),
                flush=True,
            )
            self.reply(
                502,
                {
                    "error": type(exc).__name__,
                    "detail": "Check project status and VM billing",
                },
            )

    do_GET = do_POST = handle_api


if __name__ == "__main__":
    init()
    server = ThreadingHTTPServer(("127.0.0.1", 8765), Handler)
    threading.Thread(target=monitor, daemon=True).start()
    server.serve_forever()
