"""One private Google CLI profile per controller, with a timed browser login."""
import base64
import contextlib
from datetime import datetime
import json
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import account
import convenience
import worker

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
_GEMINI_MODEL_RE = re.compile(r"^gemini-[A-Za-z0-9._-]+$")


def _log_cli_timing(op, ms, ok, **extra):
    if ms >= 200 or not ok:
        row = {"kind": "cli_timing", "op": op, "ms": round(ms, 1), "ok": ok}
        for k, v in extra.items():
            if v is not None:
                row[k] = v
        print("perf_timing " + json.dumps(row, separators=(",", ":")), flush=True)

lock = threading.RLock()
limits_lock = threading.Lock()
models_lock = threading.Lock()
_prompt_meta = threading.local()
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
            used_exact = None
            if isinstance(frac, (int, float)) and not isinstance(frac, bool):
                clamped = max(0.0, min(1.0, float(frac)))
                used_exact = round((1.0 - clamped) * 100.0, 4)
                used = max(0, min(100, round(used_exact)))
            entry = dict(
                label=_bucket_label(bucket),
                usedPercent=used,
                resetsAt=_parse_reset(bucket.get("reset_time")),
            )
            if used_exact is not None:
                entry["usedPercentExact"] = used_exact
            bid = (bucket.get("id") or "").strip()
            if bid:
                entry["bucketId"] = bid
            if bucket.get("disabled"):
                entry["disabled"] = True
            amount = bucket.get("remaining_amount")
            if used is None and isinstance(amount, int) and not isinstance(amount, bool):
                entry["remainingAmount"] = amount
            if bucket.get("description"):
                entry["description"] = str(bucket["description"])
            windows.append(entry)
        item = dict(name=(group.get("name") or "").strip() or "Antigravity", windows=windows)
        gid = (group.get("id") or "").strip()
        if gid:
            item["id"] = gid
        raw_models = group.get("models")
        if isinstance(raw_models, list):
            group_models = [m.strip() for m in raw_models if isinstance(m, str) and m.strip()]
            if group_models:
                item["models"] = group_models
        if group.get("description"):
            item["description"] = str(group["description"])
        if windows or item.get("description"):
            groups.append(item)
    out = dict(state="connected", groups=groups)
    plan_val = data.get("plan") or data.get("plan_name") or data.get("tier")
    if isinstance(plan_val, str) and plan_val.strip():
        out["plan"] = plan_val.strip()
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


def _parse_config_values(config_options, option_id):
    option = next(
        (o for o in (config_options or []) if isinstance(o, dict) and o.get("id") == option_id),
        {},
    )
    values = [
        item["value"]
        for item in option.get("options", [])
        if isinstance(item, dict) and isinstance(item.get("value"), str) and item["value"]
    ]
    current = option.get("currentValue")
    return current if isinstance(current, str) and current else None, values


def _acp_rpc(proc, req_id, method, params, on_update=None):
    proc.stdin.write(
        json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}) + "\n"
    )
    proc.stdin.flush()
    for line in proc.stdout:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(msg, dict):
            continue
        if "method" in msg:
            if "id" in msg:
                proc.stdin.write(
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": msg["id"],
                            "error": {"code": -32601, "message": "Unsupported"},
                        }
                    )
                    + "\n"
                )
                proc.stdin.flush()
            elif on_update and msg.get("method") == "session/update":
                on_update(msg.get("params") or {})
            continue
        if msg.get("id") == req_id:
            if "error" in msg:
                code = (msg["error"] or {}).get("code")
                if code == -32000:
                    raise account.LoginRequired("Bitte Antigravity anmelden.")
                raise RuntimeError(f"Antigravity ACP {method} failed ({code})")
            return msg.get("result") or {}
    raise RuntimeError(f"Antigravity ACP {method} unavailable")


def _close_acp(proc):
    with contextlib.suppress(BrokenPipeError, OSError):
        proc.stdin.close()
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
    with contextlib.suppress(OSError):
        proc.stdout.close()


def _load_acp_credentials(auth):
    if auth not in ("google", "gemini-api-key"):
        raise ValueError("Invalid Antigravity auth")
    if auth == "google":
        with lock:
            if status()["state"] != "connected":
                raise account.LoginRequired("Bitte Antigravity anmelden.")
            token_mode, token_path = selected_token()
            return token_mode, token_path.read_bytes(), None
    return None, None, worker.secret("gemini")


@contextlib.contextmanager
def _local_acp(auth, token_mode, token_bytes, api_key, timeout_seconds=30):
    with tempfile.TemporaryDirectory() as tmp_home:
        os.chmod(tmp_home, 0o700)
        env = {
            k: os.environ[k]
            for k in (
                "PATH",
                "SSL_CERT_FILE",
                "NIX_SSL_CERT_FILE",
                "HTTP_PROXY",
                "HTTPS_PROXY",
                "NO_PROXY",
                "http_proxy",
                "https_proxy",
                "no_proxy",
            )
            if k in os.environ
        }
        env["HOME"] = tmp_home
        if auth == "google":
            cred_dir = Path(tmp_home) / ".gemini" / "antigravity-cli"
            cred_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            target = cred_dir / (
                "antigravity-oauth-token-unified"
                if token_mode == "unified"
                else "antigravity-oauth-token"
            )
            target.write_bytes(token_bytes)
            os.chmod(target, 0o600)
            if token_mode == "unified":
                marker = cred_dir / "antigravity-oauth-token-unified-session"
                marker.touch(mode=0o600)
        else:
            env["GEMINI_API_KEY"] = api_key

        proc = subprocess.Popen(
            ["agy", "acp", "--disable-telemetry"],
            cwd=tmp_home,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        timer = threading.Timer(timeout_seconds, proc.kill)
        timer.start()
        try:
            _acp_rpc(proc, 1, "initialize", {"protocolVersion": 1, "clientCapabilities": {}})
            if auth == "gemini-api-key":
                _acp_rpc(proc, 2, "authenticate", {"methodId": "gemini-api-key"})
            session = _acp_rpc(proc, 3, "session/new", {"cwd": tmp_home, "mcpServers": []})
            yield proc, session
        finally:
            timer.cancel()
            _close_acp(proc)


def models(auth="google", timeout_seconds=30):
    """Discover Antigravity models and thought levels locally without provisioning a VM."""
    token_mode, token_bytes, api_key = _load_acp_credentials(auth)
    with models_lock:
        if auth == "google":
            with lock:
                if status()["state"] != "connected":
                    raise account.LoginRequired("Bitte Antigravity anmelden.")
        with _local_acp(auth, token_mode, token_bytes, api_key, timeout_seconds) as (proc, session):
            session_id = session.get("sessionId")
            config_options = session.get("configOptions") or []
            current_model, choices = _parse_config_values(config_options, "model")
            _, current_levels = _parse_config_values(config_options, "thought_level")
            catalog = {choice: [] for choice in choices}
            if current_model and current_model in catalog:
                catalog[current_model] = current_levels
            req_id = 4
            for choice in choices:
                if choice == current_model or not session_id:
                    continue
                try:
                    changed = _acp_rpc(
                        proc,
                        req_id,
                        "session/set_config_option",
                        {"sessionId": session_id, "configId": "model", "value": choice},
                    )
                    _, levels = _parse_config_values(
                        changed.get("configOptions") or [], "thought_level"
                    )
                    catalog[choice] = levels
                except Exception:
                    pass
                req_id += 1

        if auth == "google":
            with lock:
                if status()["state"] != "connected":
                    raise account.LoginRequired("Bitte Antigravity anmelden.")
        return catalog


def last_prompt_result():
    return getattr(_prompt_meta, "last_result", None)


def last_prompt_transport():
    return getattr(_prompt_meta, "last_transport", None)


def _normalize_gemini_usage(raw_usage):
    if not isinstance(raw_usage, dict):
        return {}
    inp = raw_usage.get("promptTokenCount")
    out = raw_usage.get("candidatesTokenCount")
    if type(inp) is not int or type(out) is not int:
        return {}
    cached = raw_usage.get("cachedContentTokenCount", 0)
    if type(cached) is not int or cached < 0:
        cached = 0
    thought = raw_usage.get("thoughtsTokenCount", 0)
    tot = raw_usage.get("totalTokenCount")
    if type(tot) is not int or tot < inp + out:
        tot = inp + out + (thought if type(thought) is int and thought > 0 else 0)
    usage_obj = dict(
        inputTokens=inp,
        outputTokens=out,
        totalTokens=tot,
        cachedReadTokens=cached,
    )
    if type(thought) is int and thought > 0:
        usage_obj["thoughtTokens"] = thought
    return {"usage": usage_obj}


def _prompt_https_gemini(api_key, model, instruction, timeout_seconds):
    model_name = model.strip() if isinstance(model, str) else ""
    if not api_key or not model_name or not _GEMINI_MODEL_RE.fullmatch(model_name):
        return None
    url = f"{GEMINI_API_BASE}/{urllib.parse.quote(model_name, safe='')}:generateContent"
    body = json.dumps({
        "contents": [{"role": "user", "parts": [{"text": instruction}]}],
        "generationConfig": {"temperature": 0.2},
    }).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "x-goog-api-key": api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    t_req = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        code = exc.code
        with contextlib.suppress(Exception):
            exc.close()
        _log_cli_timing("gemini_prompt_https", (time.monotonic() - t_req) * 1000.0, False, status=code)
        return None
    except Exception as exc:
        _log_cli_timing("gemini_prompt_https", (time.monotonic() - t_req) * 1000.0, False, err=type(exc).__name__)
        return None
    candidates = data.get("candidates") if isinstance(data, dict) else None
    if not isinstance(candidates, list) or not candidates:
        return None
    parts = ((candidates[0] or {}).get("content") or {}).get("parts") or []
    text = "".join(
        part.get("text", "")
        for part in parts
        if isinstance(part, dict) and isinstance(part.get("text"), str) and not part.get("thought")
    ).strip()
    if not text:
        return None
    return text, _normalize_gemini_usage(data.get("usageMetadata")), model_name


def prompt(auth, instruction, timeout_seconds=45, *, fast=False, model=None, strict=False, direct_model=None):
    """Run a one-shot, tool-free Antigravity prompt locally on the controller."""
    _prompt_meta.last_result = None
    _prompt_meta.last_transport = None
    token_mode, token_bytes, api_key = _load_acp_credentials(auth)
    target_direct = model or direct_model
    if auth == "gemini-api-key" and api_key and target_direct:
        t0 = time.monotonic()
        direct = _prompt_https_gemini(api_key, target_direct, instruction, timeout_seconds)
        if direct is not None:
            text, meta, used_model = direct
            _prompt_meta.last_result = (meta, used_model)
            _prompt_meta.last_transport = "https"
            _log_cli_timing("gemini_prompt_https", (time.monotonic() - t0) * 1000.0, True)
            return text
    t_cli0 = time.monotonic()
    ok = False
    chunks = []
    try:
        with _local_acp(auth, token_mode, token_bytes, api_key, timeout_seconds) as (proc, session):
            sid = session.get("sessionId")
            if not sid:
                raise RuntimeError("Antigravity ACP missing sessionId")
            req_id = 4
            model_name, req_id = convenience.configure_acp(
                "antigravity", _acp_rpc, proc, session, req_id, model=model, fast=fast, strict=strict,
            )

            def collect(params):
                if params.get("sessionId") != sid:
                    return
                update = params.get("update")
                if isinstance(update, dict) and update.get("sessionUpdate") == "agent_message_chunk":
                    content = update.get("content")
                    if isinstance(content, dict) and isinstance(content.get("text"), str):
                        chunks.append(content["text"])

            result = _acp_rpc(
                proc,
                req_id,
                "session/prompt",
                {"sessionId": sid, "prompt": [{"type": "text", "text": instruction}]},
                on_update=collect,
            )
            _prompt_meta.last_result = (result, model_name)
            _prompt_meta.last_transport = "cli"
            if result.get("stopReason") != "end_turn":
                raise RuntimeError("Antigravity prompt did not complete")
        text = "".join(chunks).strip()
        if not text:
            raise RuntimeError("Antigravity prompt returned empty output")
        ok = True
        return text
    finally:
        _log_cli_timing("agy_prompt_cli", (time.monotonic() - t_cli0) * 1000.0, ok)
