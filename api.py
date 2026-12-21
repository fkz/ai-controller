"""Single-controller service. Run from a persistent, private working directory."""

import contextlib
import fcntl
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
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

locks = {}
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
    save(p, "off")


def chat(p, prompt):
    worker.secret("openai")
    start(p)
    proc = worker.connect(p)
    timer = threading.Timer(1800, proc.kill)
    timer.start()

    def send(data):
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", **data}) + "\n")
        proc.stdin.flush()

    def rpc(i, method, params):
        send(dict(id=i, method=method, params=params))
        for line in proc.stdout:
            msg = json.loads(line)
            if "method" in msg:
                if "id" in msg:
                    if msg["method"] == "session/request_permission":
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
        rpc(1, "initialize", {"protocolVersion": 1, "clientCapabilities": {}})
        rpc(4, "authenticate", {"methodId": "api-key"})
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
        timer.cancel()
        with contextlib.suppress(BrokenPipeError):
            proc.stdin.close()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        proc.stdout.close()


def public(p):
    return {k: v for k, v in p.items() if k != "snapshot"} | {
        "backed_up": bool(p.get("snapshot"))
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
                p = dict(id=uuid.uuid4().hex, name=name, agent="codex")
                save(p, "off")
                return self.reply(201, public(p))
            if len(parts) != 3 or parts[0] != "projects":
                return self.reply(404, {})
            _, pid, action = parts
            p = projects()[pid]
            if not post:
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
                    result = chat(p, prompt)
                elif action in ("start", "stop"):
                    (start if action == "start" else stop)(p)
                    result = public(p)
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
    ThreadingHTTPServer(("127.0.0.1", 8765), Handler).serve_forever()
