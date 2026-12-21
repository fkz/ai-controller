"""One private Codex home per controller. Never expose the auth cache via HTTP."""

import contextlib
from datetime import datetime, timezone
import json
import os
import re
import subprocess
import threading
import worker

lock = threading.RLock()
pending = None
failure = False


def home():
    return worker.STATE / "codex-login"


def cached_tokens():
    try:
        record = json.loads((home() / "auth.json").read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}
    if record.get("auth_mode") != "chatgpt":
        return {}
    return record.get("tokens") or {}


def cached():
    return cached_tokens().get("access_token")


class LoginRequired(Exception):
    pass


@contextlib.contextmanager
def server(timeout_seconds=45):
    folder = home()
    folder.mkdir(mode=0o700, exist_ok=True)
    env = {
        k: os.environ[k]
        for k in ("PATH", "SSL_CERT_FILE", "NIX_SSL_CERT_FILE")
        if k in os.environ
    }
    env.update(HOME=str(folder), CODEX_HOME=str(folder))
    proc = subprocess.Popen(
        ["codex", "app-server", "-c", 'cli_auth_credentials_store="file"'],
        env=env,
        cwd=folder,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    timeout = threading.Timer(timeout_seconds, proc.kill)
    timeout.start()
    try:
        rpc(
            proc,
            1,
            "initialize",
            {
                "clientInfo": {
                    "name": "ai_controller",
                    "title": "AI Controller",
                    "version": "1",
                }
            },
        )
        proc.stdin.write('{"method":"initialized"}\n')
        proc.stdin.flush()
        yield proc
    finally:
        timeout.cancel()
        close(proc)


def close(proc):
    with contextlib.suppress(BrokenPipeError):
        proc.stdin.close()
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
    proc.stdout.close()


def rpc(proc, i, method, params):
    proc.stdin.write(json.dumps(dict(id=i, method=method, params=params)) + "\n")
    proc.stdin.flush()
    for line in proc.stdout:
        msg = json.loads(line)
        if msg.get("id") == i:
            if "result" not in msg:
                raise RuntimeError("Codex account request failed")
            return msg["result"]
    raise RuntimeError("Codex account service unavailable")


def status():
    with lock:
        if pending:
            return dict(state="pending", code=pending["code"])
        return dict(
            state="error" if failure else "connected" if cached() else "disconnected"
        )


def login():
    global pending, failure
    with lock:
        if pending or (not failure and cached()):
            return status()
        failure = False
        ready = threading.Event()
        pending = {"code": None, "ready": ready}
        threading.Thread(target=authorize, daemon=True).start()
    ready.wait(2)
    return status()


def authorize():
    global pending, failure
    with lock:
        request = pending
    ok = False
    try:
        with server(900) as proc:
            reply = rpc(proc, 2, "account/login/start", {"type": "chatgptDeviceCode"})
            if reply["verificationUrl"].rstrip(
                "/"
            ) != "https://auth.openai.com/codex/device" or not re.fullmatch(
                "[a-zA-Z0-9-]{4,32}", reply["userCode"]
            ):
                return
            with lock:
                request["code"] = reply["userCode"]
                request["ready"].set()
            for line in proc.stdout:
                msg = json.loads(line)
                if (
                    msg.get("method") == "account/login/completed"
                    and msg["params"].get("loginId") == reply["loginId"]
                ):
                    ok = bool(msg["params"].get("success") and cached())
                    break
    except Exception as exc:
        print("Codex login failed", type(exc).__name__, flush=True)
    finally:
        with lock:
            pending = None
            failure = not ok
            request["ready"].set()


def logout():
    global failure
    with lock:
        if pending:
            raise LoginRequired("Login still pending")
        if cached():
            with server() as proc:
                rpc(proc, 2, "account/logout", None)
        failure = False
        return status()


def access():
    global failure
    with lock:
        if pending or not cached():
            raise LoginRequired("ChatGPT login required")
        try:
            with server() as proc:
                result = rpc(proc, 2, "account/read", {"refreshToken": True})
                if (result.get("account") or {}).get("type") != "chatgpt":
                    raise LoginRequired("ChatGPT login required")
            tokens = cached_tokens()
            token = tokens.get("access_token")
            account_id = tokens.get("account_id")
            if not account_id:
                raise LoginRequired("ChatGPT account missing")
            if not token or "\n" in token or "\r" in token:
                raise LoginRequired("ChatGPT login required")
        except Exception:
            failure = True
            raise LoginRequired("Check ChatGPT login") from None
        failure = False
        # External ChatGPT auth uses the access JWT for its account claims.
        # Never forward the managed ID token or refresh token.
        return json.dumps(
            {
                "auth_mode": "chatgptAuthTokens",
                "tokens": {
                    "access_token": token,
                    "account_id": account_id,
                    "id_token": token,
                    "refresh_token": "",
                },
                "last_refresh": datetime.now(timezone.utc).isoformat(),
            }
        )


def models(details=False):
    """Discover models before the first prompt without provisioning a VM."""
    with lock, server(timeout_seconds=15) as proc:
        result = rpc(proc, 2, "model/list", {"includeHidden": False})
        visible = [m for m in result["data"] if not m.get("hidden")]
        if details:
            return {m["model"]: [e["reasoningEffort"] for e in m.get("supportedReasoningEfforts", [])]
                    for m in visible}
        return [m["model"] for m in visible]
