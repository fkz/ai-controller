"""One private Mistral Vibe profile per controller, with delegated browser/OIDC login."""

import base64
import contextlib
from datetime import datetime
import json
import os
from pathlib import Path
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

lock = threading.RLock()
limits_lock = threading.Lock()
models_lock = threading.Lock()
_prompt_meta = threading.local()
pending = None
failure = False

CREDENTIAL_FILES = (".env", "oidc_tokens.json", "auth_mechanism.json")
BILLING_BASE_URL = "https://api.mistral.ai/v1"
CHAT_COMPLETIONS_URL = f"{BILLING_BASE_URL}/chat/completions"
MODEL_CATALOG_URL = f"{BILLING_BASE_URL}/model-catalog?surface=vibe-code"


def _log_cli_timing(op, ms, ok, **extra):
    if ms >= 200 or not ok:
        row = {"kind": "cli_timing", "op": op, "ms": round(ms, 1), "ok": ok}
        for k, v in extra.items():
            if v is not None:
                row[k] = v
        print("perf_timing " + json.dumps(row, separators=(",", ":")), flush=True)


def _parse_dotenv_str(raw, key="MISTRAL_API_KEY"):
    if not isinstance(raw, str):
        return ""
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        if k.strip() != key:
            continue
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
            v = v[1:-1]
        return v.strip()
    return ""


def _extract_oidc_token_str(raw):
    if not isinstance(raw, str):
        return ""
    try:
        data = json.loads(raw)
    except ValueError:
        return ""
    if not isinstance(data, dict):
        return ""
    entries = data.get("entries") if isinstance(data.get("entries"), dict) else data
    for value in entries.values():
        candidate = value
        if isinstance(value, str):
            try:
                candidate = json.loads(value)
            except ValueError:
                continue
        if isinstance(candidate, dict):
            tok = candidate.get("access_token") or candidate.get("accessToken")
            if isinstance(tok, str) and tok.strip():
                return tok.strip()
    return ""


def home():
    return worker.STATE / "vibe-login"


def _parse_dotenv_key(path, key="MISTRAL_API_KEY"):
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        if k.strip() != key:
            continue
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
            v = v[1:-1]
        return v.strip()
    return ""


def _has_oidc_tokens(folder):
    path = folder / "oidc_tokens.json"
    try:
        if not path.is_file() or path.stat().st_size <= 2:
            return False
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return False
    if not isinstance(data, dict) or not data:
        return False
    entries = data.get("entries")
    if isinstance(entries, dict):
        return any(isinstance(v, str) and bool(v.strip()) for v in entries.values())
    return any(
        k != "version" and bool(v)
        for k, v in data.items()
    )


def _extract_oidc_access_token(folder):
    path = folder / "oidc_tokens.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return ""
    if not isinstance(data, dict):
        return ""
    entries = data.get("entries") if isinstance(data.get("entries"), dict) else data
    for value in entries.values():
        candidate = value
        if isinstance(value, str):
            try:
                candidate = json.loads(value)
            except ValueError:
                continue
        if isinstance(candidate, dict):
            tok = candidate.get("access_token") or candidate.get("accessToken")
            if isinstance(tok, str) and tok.strip():
                return tok.strip()
    return ""


def is_connected():
    folder = home()
    return _has_oidc_tokens(folder) or bool(_parse_dotenv_key(folder / ".env"))


def status():
    with lock:
        if pending:
            out = dict(state="pending", url=pending["url"])
            if pending.get("code"):
                out["code"] = pending["code"]
            return out
        if is_connected():
            return dict(state="connected")
        return dict(state="error" if failure else "disconnected")


def _read_credential_bundle():
    folder = home()
    bundle = {}
    for name in CREDENTIAL_FILES:
        path = folder / name
        if path.is_file():
            try:
                content = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if content:
                bundle[name] = content
    return bundle


def access():
    with lock:
        if status()["state"] != "connected":
            raise account.LoginRequired("Bitte Mistral Vibe anmelden.")
        bundle = _read_credential_bundle()
        if not bundle:
            raise account.LoginRequired("Bitte Mistral Vibe anmelden.")
        raw = json.dumps(bundle, separators=(",", ":")).encode("utf-8")
        return base64.b64encode(raw).decode("ascii")


def _vibe_env(vibe_home, api_key=None):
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
    env["HOME"] = str(vibe_home)
    env["VIBE_HOME"] = str(vibe_home)
    env["VIBE_TOKEN_STORE"] = "memory" if api_key is not None else "file"
    env["VIBE_TEST_DISABLE_KEYRING"] = "1"
    env["PYTHON_KEYRING_BACKEND"] = "keyring.backends.fail.Keyring"
    env["VIBE_ENABLE_TELEMETRY"] = "false"
    env["VIBE_ENABLE_UPDATE_CHECKS"] = "false"
    env["VIBE_ENABLE_AUTO_UPDATE"] = "false"
    if api_key is not None:
        env["MISTRAL_API_KEY"] = api_key
    return env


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
                if msg["method"] == "session/request_permission":
                    proc.stdin.write(
                        json.dumps(
                            {
                                "jsonrpc": "2.0",
                                "id": msg["id"],
                                "result": {"outcome": {"outcome": "cancelled"}},
                            }
                        )
                        + "\n"
                    )
                else:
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
                err = msg["error"] or {}
                code = err.get("code")
                if code == -32000:
                    raise account.LoginRequired("Bitte Mistral Vibe anmelden.")
                exc = RuntimeError(f"Mistral Vibe ACP {method} failed ({code})")
                exc.code = code
                raise exc
            return msg.get("result") or {}
    raise RuntimeError(f"Mistral Vibe ACP {method} unavailable")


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


def _valid_signin_url(url):
    if not isinstance(url, str) or not url.strip():
        return None
    parsed = urllib.parse.urlsplit(url.strip())
    if parsed.scheme != "https" or not parsed.netloc:
        return None
    return url.strip()


def _cancel_proc(proc, *, mark_failure=False):
    global pending, failure
    with lock:
        if pending and pending["proc"] is proc:
            pending = None
            if mark_failure:
                failure = True
            _close_acp(proc)


def _complete_login(proc, attempt_id, timer):
    global pending, failure
    ok = False
    try:
        res = _acp_rpc(
            proc,
            3,
            "authenticate",
            {
                "methodId": "browser-auth-delegated",
                "_meta": {
                    "action": "complete",
                    "attemptId": attempt_id,
                },
            },
        )
        meta = (res.get("_meta") or {}).get("browser-auth-delegated") or {}
        status_val = meta.get("status")
        ok = (
            status_val in (None, "completed")
            and not meta.get("signInUrl")
            and is_connected()
        )
        if not ok:
            print(
                "Mistral Vibe login incomplete",
                status_val,
                meta.get("persistResult"),
                is_connected(),
                flush=True,
            )
    except Exception as exc:
        print(
            "Mistral Vibe login failed",
            type(exc).__name__,
            getattr(exc, "code", None),
            flush=True,
        )
    finally:
        timer.cancel()
        with lock:
            is_current = bool(pending and pending["proc"] is proc)
            if is_current:
                pending = None
                failure = not ok
        _close_acp(proc)


def manage(action):
    global pending, failure
    with lock:
        if action == "logout":
            if pending:
                proc = pending["proc"]
                pending = None
                _close_acp(proc)
            if home().exists():
                shutil.rmtree(home())
            failure = False
            return status()
        if action == "login":
            if pending or (not failure and is_connected()):
                return status()
            failure = False
            folder = home()
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            proc = subprocess.Popen(
                ["vibe-acp"],
                cwd=folder,
                env=_vibe_env(folder),
                text=True,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
            init_timer = threading.Timer(25, proc.kill)
            init_timer.start()
            try:
                _acp_rpc(
                    proc,
                    1,
                    "initialize",
                    {
                        "protocolVersion": 1,
                        "clientCapabilities": {
                            "_meta": {"browser-auth-delegated": True}
                        },
                        "clientInfo": {
                            "name": "ai_controller",
                            "title": "Controller",
                            "version": "1",
                        },
                    },
                )
                res = _acp_rpc(
                    proc,
                    2,
                    "authenticate",
                    {
                        "methodId": "browser-auth-delegated",
                        "_meta": {"action": "start"},
                    },
                )
            except Exception as exc:
                init_timer.cancel()
                _close_acp(proc)
                failure = True
                print(
                    "Mistral Vibe login start failed",
                    type(exc).__name__,
                    getattr(exc, "code", None),
                    flush=True,
                )
                raise account.LoginRequired(
                    "Mistral-Anmeldung konnte nicht gestartet werden."
                ) from None
            init_timer.cancel()
            meta = (res.get("_meta") or {}).get("browser-auth-delegated") or {}
            attempt_id = meta.get("attemptId")
            url = _valid_signin_url(meta.get("signInUrl") or meta.get("verificationUriComplete"))
            raw_code = meta.get("userCode")
            code = (
                raw_code.strip()
                if isinstance(raw_code, str)
                and re.fullmatch(r"[A-Za-z0-9-]{4,32}", raw_code.strip())
                else None
            )
            if not isinstance(attempt_id, str) or not attempt_id.strip() or not url:
                _close_acp(proc)
                failure = True
                raise account.LoginRequired(
                    "Mistral-Anmeldung lieferte keine gültige Anmelde-URL."
                )
            pending = {"proc": proc, "url": url, "code": code, "attempt_id": attempt_id}
            timer = threading.Timer(600, _cancel_proc, args=(proc,), kwargs={"mark_failure": True})
            timer.daemon = True
            timer.start()
            threading.Thread(
                target=_complete_login,
                args=(proc, attempt_id, timer),
                daemon=True,
            ).start()
            return status()
        raise account.LoginRequired("Ungültige Mistral-Anmeldeaktion.")


def _load_acp_credentials(auth):
    if auth not in ("mistral", "mistral-api-key"):
        raise ValueError("Invalid Mistral Vibe auth")
    if auth == "mistral":
        with lock:
            if status()["state"] != "connected":
                raise account.LoginRequired("Bitte Mistral Vibe anmelden.")
            bundle = _read_credential_bundle()
            if not bundle:
                raise account.LoginRequired("Bitte Mistral Vibe anmelden.")
            return bundle, None
    return None, worker.secret("mistral")


@contextlib.contextmanager
def _local_acp(auth, bundle, api_key, timeout_seconds=30):
    with tempfile.TemporaryDirectory() as tmp_dir:
        os.chmod(tmp_dir, 0o700)
        tmp_path = Path(tmp_dir)
        vibe_home = tmp_path / "vibe"
        work_dir = tmp_path / "work"
        vibe_home.mkdir(mode=0o700)
        work_dir.mkdir(mode=0o700)
        if auth == "mistral" and isinstance(bundle, dict):
            for name in CREDENTIAL_FILES:
                content = bundle.get(name)
                if isinstance(content, str) and content:
                    target = vibe_home / name
                    target.write_text(content, encoding="utf-8")
                    os.chmod(target, 0o600)
        proc = subprocess.Popen(
            ["vibe-acp"],
            cwd=work_dir,
            env=_vibe_env(vibe_home, api_key=api_key),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        timer = threading.Timer(timeout_seconds, proc.kill)
        timer.start()
        try:
            _acp_rpc(
                proc,
                1,
                "initialize",
                {
                    "protocolVersion": 1,
                    "clientCapabilities": {},
                    "clientInfo": {
                        "name": "ai_controller",
                        "title": "Controller",
                        "version": "1",
                    },
                },
            )
            session = _acp_rpc(
                proc, 2, "session/new", {"cwd": str(work_dir), "mcpServers": []}
            )
            yield proc, session
        finally:
            timer.cancel()
            _close_acp(proc)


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


def _fetch_models_https(bearer, timeout_seconds=10):
    if not bearer:
        return None
    req = urllib.request.Request(
        MODEL_CATALOG_URL,
        headers={
            "Authorization": f"Bearer {bearer}",
            "Accept": "application/json",
        },
        method="GET",
    )
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=min(timeout_seconds, 15)) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        code = exc.code
        with contextlib.suppress(Exception):
            exc.close()
        _log_cli_timing("vibe_models_https", (time.monotonic() - t0) * 1000.0, False, status=code)
        return None
    except Exception as exc:
        _log_cli_timing("vibe_models_https", (time.monotonic() - t0) * 1000.0, False, err=type(exc).__name__)
        return None
    raw_models = data.get("models") if isinstance(data, dict) else None
    if not isinstance(raw_models, list):
        return None
    catalog = {}
    for entry in raw_models:
        if not isinstance(entry, dict):
            continue
        model_id = entry.get("id")
        if not isinstance(model_id, str) or not model_id.strip():
            continue
        provider = entry.get("provider")
        if provider is not None and provider != "mistral":
            continue
        if entry.get("requires") is not None:
            continue
        caps = entry.get("capabilities")
        if not isinstance(caps, dict) or not caps.get("function_calling"):
            continue
        params = entry.get("parameters") if isinstance(entry.get("parameters"), dict) else {}
        reasoning = params.get("reasoning")
        levels = []
        if isinstance(reasoning, list):
            for val in reasoning:
                if isinstance(val, str) and val.strip():
                    levels.append("off" if val == "none" else val.strip())
        catalog[model_id.strip()] = levels
    if not catalog:
        return None
    _log_cli_timing("vibe_models_https", (time.monotonic() - t0) * 1000.0, True)
    return catalog


def models(auth="mistral", timeout_seconds=30):
    """Discover Mistral Vibe models and thinking levels locally without provisioning a VM."""
    bundle, api_key = _load_acp_credentials(auth)
    with models_lock:
        if auth == "mistral":
            with lock:
                if status()["state"] != "connected":
                    raise account.LoginRequired("Bitte Mistral Vibe anmelden.")
        bearer = _resolve_direct_bearer(auth, bundle, api_key)
        catalog = _fetch_models_https(bearer, timeout_seconds=timeout_seconds) if bearer else None
        if catalog is None:
            with _local_acp(auth, bundle, api_key, timeout_seconds) as (_proc, session):
                config_options = session.get("configOptions") or []
                model_opt = next(
                    (o for o in config_options if isinstance(o, dict) and o.get("id") == "model"),
                    {},
                )
                _, default_levels = _parse_config_values(config_options, "thinking")
                catalog = {}
                for item in model_opt.get("options") or []:
                    if not isinstance(item, dict):
                        continue
                    val = item.get("value")
                    if not isinstance(val, str) or not val:
                        continue
                    meta = item.get("_meta") or {}
                    item_levels = meta.get("thinking_levels")
                    if isinstance(item_levels, list) and all(isinstance(v, str) and v for v in item_levels):
                        catalog[val] = list(item_levels)
                    else:
                        catalog[val] = list(default_levels)

        if auth == "mistral":
            with lock:
                if status()["state"] != "connected":
                    raise account.LoginRequired("Bitte Mistral Vibe anmelden.")
        return catalog


def last_prompt_result():
    return getattr(_prompt_meta, "last_result", None)


def last_prompt_transport():
    return getattr(_prompt_meta, "last_transport", None)


def _resolve_direct_bearer(auth, bundle, api_key):
    if auth == "mistral-api-key":
        return api_key or ""
    if isinstance(bundle, dict):
        return (
            _parse_dotenv_str(bundle.get(".env"))
            or _extract_oidc_token_str(bundle.get("oidc_tokens.json"))
        )
    return ""


def _extract_mistral_content(content):
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str):
                parts.append(item["text"])
        return "".join(parts).strip()
    return ""


def _normalize_mistral_usage(raw_usage):
    if not isinstance(raw_usage, dict):
        return {}
    inp = raw_usage.get("prompt_tokens")
    out = raw_usage.get("completion_tokens")
    if type(inp) is not int or type(out) is not int:
        return {}
    tot = raw_usage.get("total_tokens")
    if type(tot) is not int or tot < inp + out:
        tot = inp + out
    cached = raw_usage.get("cached_tokens", 0)
    if type(cached) is not int or cached < 0:
        cached = 0
    return {
        "usage": dict(
            inputTokens=inp,
            outputTokens=out,
            totalTokens=tot,
            cachedReadTokens=cached,
        )
    }


_LOW_REASONING_MODELS_RE = re.compile(
    r"^mistral-(?:5(?:[.-]\d+)?-(?:flash|nano)|(?:flash|nano)-5(?:[.-]\d+)?|large-4(?:[.-]\d+)?)\b",
    re.IGNORECASE,
)


def _prompt_https(bearer, model, instruction, timeout_seconds):
    model_name = model.strip() if isinstance(model, str) else ""
    if not bearer or not model_name:
        return None
    base_payload = {
        "model": model_name,
        "messages": [
            {
                "role": "system",
                "content": "You are a concise assistant. Follow the user's instructions exactly without using any tools.",
            },
            {"role": "user", "content": instruction},
        ],
    }

    def _send(payload):
        req = urllib.request.Request(
            CHAT_COMPLETIONS_URL,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {bearer}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))

    payload = dict(base_payload)
    # Mistral 5 & Large 4 pick their own sampling (reject temperature with 400)
    # and require a valid reasoning_effort level; "low" keeps helper calls fast.
    if _LOW_REASONING_MODELS_RE.match(model_name):
        payload["reasoning_effort"] = "low"

    t_req = time.monotonic()
    try:
        data = _send(payload)
    except urllib.error.HTTPError as exc:
        code = exc.code
        with contextlib.suppress(Exception):
            exc.close()
        if code == 400 and "reasoning_effort" in payload:
            try:
                data = _send(base_payload)
            except urllib.error.HTTPError as exc2:
                code = exc2.code
                with contextlib.suppress(Exception):
                    exc2.close()
                _log_cli_timing("vibe_prompt_https", (time.monotonic() - t_req) * 1000.0, False, status=code)
                return None
            except Exception as exc2:
                _log_cli_timing("vibe_prompt_https", (time.monotonic() - t_req) * 1000.0, False, err=type(exc2).__name__)
                return None
        else:
            _log_cli_timing("vibe_prompt_https", (time.monotonic() - t_req) * 1000.0, False, status=code)
            return None
    except Exception as exc:
        _log_cli_timing("vibe_prompt_https", (time.monotonic() - t_req) * 1000.0, False, err=type(exc).__name__)
        return None
    choices = data.get("choices") if isinstance(data, dict) else None
    if not isinstance(choices, list) or not choices:
        return None
    msg = choices[0].get("message") if isinstance(choices[0], dict) else None
    text = _extract_mistral_content((msg or {}).get("content"))
    if not text:
        return None
    used_model = data.get("model") if isinstance(data.get("model"), str) and data.get("model") else model_name
    return text, _normalize_mistral_usage(data.get("usage")), used_model


def prompt(auth, instruction, timeout_seconds=45, *, fast=False, model=None, strict=False, direct_model=None):
    """Run a one-shot, tool-free Mistral Vibe prompt locally on the controller."""
    _prompt_meta.last_result = None
    _prompt_meta.last_transport = None
    bundle, api_key = _load_acp_credentials(auth)
    bearer = _resolve_direct_bearer(auth, bundle, api_key)
    target_direct = model or direct_model
    if bearer and isinstance(target_direct, str) and target_direct.strip():
        t0 = time.monotonic()
        direct = _prompt_https(bearer, target_direct, instruction, timeout_seconds)
        if direct is not None:
            text, meta, used_model = direct
            _prompt_meta.last_result = (meta, used_model)
            _prompt_meta.last_transport = "https"
            _log_cli_timing("vibe_prompt_https", (time.monotonic() - t0) * 1000.0, True)
            return text
    t_cli0 = time.monotonic()
    ok = False
    chunks = []
    try:
        with _local_acp(auth, bundle, api_key, timeout_seconds) as (proc, session):
            sid = session.get("sessionId")
            if not sid:
                raise RuntimeError("Mistral Vibe ACP missing sessionId")
            req_id = 3
            model_name, req_id = convenience.configure_acp(
                "vibe", _acp_rpc, proc, session, req_id, model=model, fast=fast, strict=strict,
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
                raise RuntimeError("Mistral Vibe prompt did not complete")
        text = "".join(chunks).strip()
        if not text:
            raise RuntimeError("Mistral Vibe prompt returned empty output")
        ok = True
        return text
    finally:
        _log_cli_timing("vibe_prompt_cli", (time.monotonic() - t_cli0) * 1000.0, ok)


def _parse_reset(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        ts = int(datetime.fromisoformat(value.strip().replace("Z", "+00:00")).timestamp())
    except ValueError:
        return None
    return ts if ts > 0 else None


def _window_meta(name):
    low = (name or "").strip().lower()
    if low in ("week", "weekly"):
        return "Wochenfenster", 10080
    if low in ("month", "monthly"):
        return "Monatsfenster", None
    if low in ("day", "daily"):
        return "Tagesfenster", 1440
    if low in ("5h", "5-hour", "five_hour"):
        return "5-Stunden-Fenster", 300
    return (name.strip().capitalize() if isinstance(name, str) and name.strip() else "Kontingent"), None


def _format_plan_title(plan):
    if isinstance(plan, dict):
        title = plan.get("title")
        if isinstance(title, str) and title.strip():
            return title.strip()
        raw = plan.get("name")
    else:
        raw = plan
    if not isinstance(raw, str) or not raw.strip():
        return None
    mapping = {
        "FREE": "Free",
        "INDIVIDUAL": "Pro",
        "PRO": "Pro",
        "MAX": "Max",
        "EDU": "Student",
        "TEAM": "Team",
        "ENTERPRISE": "Enterprise",
    }
    return mapping.get(raw.strip().upper(), raw.strip())


def parse_limits(account_view=None, *, subscription=None, budget=None):
    """Normalize Mistral Vibe account/billing responses into controller limits payload."""
    plan = None
    budget_obj = None
    payg = False

    if isinstance(account_view, dict):
        plan = _format_plan_title(account_view.get("plan"))
        raw_budget = account_view.get("budget")
        if isinstance(raw_budget, dict):
            budget_obj = raw_budget
            payg = bool(raw_budget.get("payg_enabled") or raw_budget.get("paygEnabled"))
    if isinstance(subscription, dict):
        plan = plan or _format_plan_title(subscription.get("plan_name"))
        if subscription.get("vibe_payg_enabled"):
            payg = True
    if budget_obj is None and isinstance(budget, dict):
        vb = budget.get("vibe_budget")
        if isinstance(vb, dict):
            included = vb.get("included")
            initial = vb.get("initial_budget")
            has_allowance = (
                bool(included)
                if included is not None
                else (isinstance(initial, (int, float)) and initial > 0)
            )
            if has_allowance:
                budget_obj = vb
            if vb.get("payg_enabled"):
                payg = True

    windows = []
    if isinstance(budget_obj, dict):
        seen_names = set()
        for win in budget_obj.get("windows") or []:
            if not isinstance(win, dict):
                continue
            pct = win.get("usage_percentage")
            if pct is None:
                pct = win.get("usagePercentage")
            if not isinstance(pct, (int, float)) or isinstance(pct, bool):
                continue
            wname = str(win.get("name") or "").strip().lower()
            label, mins = _window_meta(wname)
            used_exact = round(max(0.0, min(100.0, float(pct))), 4)
            entry = dict(
                label=label,
                usedPercent=max(0, min(100, round(used_exact))),
                usedPercentExact=used_exact,
                resetsAt=_parse_reset(win.get("resets_at") or win.get("resetsAt")),
            )
            if mins is not None:
                entry["windowMins"] = mins
            if wname:
                entry["bucketId"] = wname
                seen_names.add(wname)
            windows.append(entry)
        month_pct = budget_obj.get("usage_percentage")
        if month_pct is None:
            month_pct = budget_obj.get("usagePercentage")
        if (
            "month" not in seen_names
            and isinstance(month_pct, (int, float))
            and not isinstance(month_pct, bool)
        ):
            used_exact = round(max(0.0, min(100.0, float(month_pct))), 4)
            windows.append(
                dict(
                    label="Monatsfenster",
                    usedPercent=max(0, min(100, round(used_exact))),
                    usedPercentExact=used_exact,
                    resetsAt=_parse_reset(budget_obj.get("reset_at") or budget_obj.get("resetAt")),
                    bucketId="month",
                )
            )

    groups = []
    if windows:
        groups.append(dict(id="vibe", name="Mistral Vibe", windows=windows))
    out = dict(state="connected", groups=groups)
    if plan:
        out["plan"] = plan
    notes = []
    if payg:
        notes.append("Pay-as-you-go aktiv")
    if not groups:
        notes.append("Kein Abo-Kontingent gemeldet.")
    if notes:
        out["description"] = " · ".join(notes)
    return out


def _fetch_billing_json(path, bearer):
    req = urllib.request.Request(
        BILLING_BASE_URL.rstrip("/") + "/" + path.lstrip("/"),
        headers={
            "Authorization": f"Bearer {bearer}",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return json.load(resp)
    except (urllib.error.HTTPError, urllib.error.URLError, ValueError, OSError):
        return None


def limits():
    state = status()["state"]
    if state != "connected":
        return dict(state=state)
    with limits_lock:
        state = status()["state"]
        if state != "connected":
            return dict(state=state)
        try:
            # Fast path: query Mistral billing HTTPS endpoints directly before
            # spawning a multi-second vibe-acp subprocess.
            folder = home()
            bearer = _parse_dotenv_key(folder / ".env") or _extract_oidc_access_token(folder)
            sub = _fetch_billing_json("billing/subscription", bearer) if bearer else None
            bud = _fetch_billing_json("billing/budget", bearer) if bearer else None
            if sub is not None or bud is not None:
                parsed = parse_limits(subscription=sub, budget=bud)
            else:
                bundle, _ = _load_acp_credentials("mistral")
                account_view = None
                unsupported = False
                try:
                    with _local_acp("mistral", bundle, None, timeout_seconds=20) as (proc, session):
                        sid = session.get("sessionId")
                        if sid:
                            account_view = _acp_rpc(
                                proc, 3, "_account/read", {"sessionId": sid}
                            )
                except RuntimeError as exc:
                    if getattr(exc, "code", None) == -32601:
                        unsupported = True
                    else:
                        raise
                if account_view is not None:
                    parsed = parse_limits(account_view)
                elif unsupported:
                    parsed = parse_limits(subscription=sub, budget=bud)
                else:
                    parsed = parse_limits()
        except Exception as exc:
            print("Mistral Vibe limits failed", type(exc).__name__, flush=True)
            return dict(state="error", error="Mistral-Vibe-Kontingent konnte nicht geladen werden.")
        state = status()["state"]
        if state != "connected":
            return dict(state=state)
        return parsed
