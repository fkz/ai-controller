"""One private Codex home per controller. Never expose the auth cache via HTTP."""

import base64
import contextlib
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
import worker

lock = threading.RLock()
state_lock = threading.RLock()
limits_lock = threading.Lock()
pending = None
failure = False
ACCESS_REFRESH_LEEWAY = 300
CODEX_RESPONSES_URL = "https://chatgpt.com/backend-api/codex/responses"
OPENAI_RESPONSES_URL = "https://api.openai.com/v1/responses"
_CONVENIENCE_INSTRUCTIONS = (
    "You are a concise assistant. Follow the user's instructions exactly without using any tools."
)


def _jwt_exp(token):
    if not isinstance(token, str):
        return None
    parts = token.split(".")
    if len(parts) != 3 or not parts[1]:
        return None
    try:
        padded = parts[1] + "=" * (-len(parts[1]) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
        exp = payload.get("exp")
        return float(exp) if isinstance(exp, (int, float)) else None
    except Exception:
        return None


def _log_cli_timing(op, ms, ok, **extra):
    if ms >= 200 or not ok:
        row = {"kind": "cli_timing", "op": op, "ms": round(ms, 1), "ok": ok}
        for k, v in extra.items():
            if v is not None:
                row[k] = v
        print("perf_timing " + json.dumps(row, separators=(",", ":")), flush=True)

PLAN_NAMES = {
    "free": "Free",
    "go": "Go",
    "plus": "Plus",
    "pro": "Pro",
    "prolite": "Pro Lite",
    "promax": "Pro Max",
    "team": "Team",
    "business": "Business",
    "enterprise": "Enterprise",
    "edu": "Edu",
    "edu_plus": "Edu Plus",
    "edu_pro": "Edu Pro",
}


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
                    "title": "Controller",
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
    with state_lock:
        if pending:
            return dict(state="pending", code=pending["code"])
        return dict(
            state="error" if failure else "connected" if cached() else "disconnected"
        )


def login():
    global pending, failure
    with state_lock:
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
    with state_lock:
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
            with state_lock:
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
        with state_lock:
            pending = None
            failure = not ok
            request["ready"].set()


def logout():
    global failure
    with lock:
        with state_lock:
            if pending:
                raise LoginRequired("Login still pending")
        if cached():
            with server() as proc:
                rpc(proc, 2, "account/logout", None)
        with state_lock:
            failure = False
        return status()


def access(force_refresh=False):
    global failure
    with state_lock:
        if pending or not cached():
            raise LoginRequired("ChatGPT login required")
        has_failure = failure
    if not force_refresh and not has_failure:
        tokens = cached_tokens()
        token = tokens.get("access_token")
        account_id = tokens.get("account_id")
        exp = _jwt_exp(token)
        if (
            token
            and account_id
            and "\n" not in token
            and "\r" not in token
            and exp is not None
            and exp > time.time() + ACCESS_REFRESH_LEEWAY
        ):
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
    with lock:
        with state_lock:
            if pending or not cached():
                raise LoginRequired("ChatGPT login required")
        t0 = time.monotonic()
        ok = False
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
            ok = True
        except Exception:
            with state_lock:
                failure = True
            raise LoginRequired("Check ChatGPT login") from None
        finally:
            _log_cli_timing("codex_access_refresh", (time.monotonic() - t0) * 1000.0, ok)
        with state_lock:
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


def _window_label(mins, fallback):
    if type(mins) is not int or mins <= 0:
        return fallback
    if mins == 300:
        return "5-Stunden-Fenster"
    if mins == 10080:
        return "Wochenfenster"
    if mins == 1440:
        return "Tagesfenster"
    if mins % 1440 == 0:
        return f"{mins // 1440}-Tage-Fenster"
    if mins % 60 == 0:
        return f"{mins // 60}-Stunden-Fenster"
    return f"{mins}-Minuten-Fenster"


def _format_plan(plan):
    if not isinstance(plan, str) or not plan or plan == "unknown":
        return None
    return PLAN_NAMES.get(plan, plan.replace("_", " ").title())


def parse_limits(result):
    if not isinstance(result, dict):
        raise ValueError("Invalid rate limit payload")
    default = result.get("rateLimits")
    by_id = result.get("rateLimitsByLimitId")
    snapshots = []
    if isinstance(by_id, dict) and by_id:
        primary_id = default.get("limitId") if isinstance(default, dict) else None
        order = []
        for preferred in (primary_id, "codex"):
            if preferred in by_id and preferred not in order:
                order.append(preferred)
        for key in sorted(by_id):
            if key not in order:
                order.append(key)
        snapshots = [by_id[k] for k in order if isinstance(by_id[k], dict)]
    elif isinstance(default, dict):
        snapshots = [default]

    plan = _format_plan(default.get("planType")) if isinstance(default, dict) else None
    note = None
    groups = []
    for snap in snapshots:
        plan = plan or _format_plan(snap.get("planType"))
        credits = snap.get("credits")
        if note is None and isinstance(credits, dict) and credits.get("hasCredits"):
            if credits.get("unlimited"):
                note = "Unbegrenzte Credits"
            elif isinstance(credits.get("balance"), str) and credits["balance"].strip():
                note = f"Credits: {credits['balance'].strip()}"
        windows = []
        for key, fallback in (("primary", "Primäres Fenster"), ("secondary", "Sekundäres Fenster")):
            w = snap.get(key)
            if not isinstance(w, dict):
                continue
            used = w.get("usedPercent")
            if not isinstance(used, (int, float)) or isinstance(used, bool):
                continue
            mins = w.get("windowDurationMins") if type(w.get("windowDurationMins")) is int else None
            raw_reset = w.get("resetsAt")
            resets = (
                int(raw_reset)
                if isinstance(raw_reset, (int, float))
                and not isinstance(raw_reset, bool)
                and raw_reset > 0
                else None
            )
            used_exact = round(max(0.0, min(100.0, float(used))), 4)
            windows.append(
                dict(
                    label=_window_label(mins, fallback),
                    usedPercent=max(0, min(100, round(used_exact))),
                    usedPercentExact=used_exact,
                    windowMins=mins,
                    resetsAt=resets,
                )
            )
        if windows:
            limit_id = snap.get("limitId")
            name = (snap.get("limitName") or "").strip() or (
                "Codex" if limit_id in (None, "", "codex") else str(limit_id)
            )
            group_entry = dict(name=name, windows=windows)
            if isinstance(limit_id, str) and limit_id.strip():
                group_entry["id"] = limit_id.strip()
            groups.append(group_entry)
    out = dict(state="connected", groups=groups)
    if plan:
        out["plan"] = plan
    if note:
        out["description"] = note
    return out


def limits():
    with lock:
        if pending:
            return dict(state="pending")
        if not cached():
            return dict(state="disconnected")
    with limits_lock:
        with lock:
            if pending:
                return dict(state="pending")
            if not cached():
                return dict(state="disconnected")
        try:
            with server(timeout_seconds=20) as proc:
                result = rpc(proc, 2, "account/rateLimits/read", None)
        except Exception as exc:
            print("Codex limits failed", type(exc).__name__, flush=True)
            return dict(state="error", error="ChatGPT-Kontingent konnte nicht geladen werden.")
        with lock:
            if pending:
                return dict(state="pending")
            if not cached():
                return dict(state="disconnected")
        return parse_limits(result)


_prompt_meta = threading.local()


def last_prompt_result():
    return getattr(_prompt_meta, "last_result", None)


def last_prompt_transport():
    return getattr(_prompt_meta, "last_transport", None)


def _normalize_responses_usage(raw_usage):
    if not isinstance(raw_usage, dict):
        return {}
    inp = raw_usage.get("input_tokens")
    out = raw_usage.get("output_tokens")
    if type(inp) is not int or type(out) is not int:
        return {}
    details = raw_usage.get("input_tokens_details") or {}
    cached = details.get("cached_tokens", 0) if isinstance(details, dict) else 0
    if type(cached) is not int or cached < 0:
        cached = 0
    out_details = raw_usage.get("output_tokens_details") or {}
    reasoning = out_details.get("reasoning_tokens", 0) if isinstance(out_details, dict) else 0
    usage_obj = dict(
        inputTokens=inp,
        outputTokens=out,
        totalTokens=inp + out,
        cachedReadTokens=cached,
    )
    if type(reasoning) is int and reasoning > 0:
        usage_obj["thoughtTokens"] = reasoning
    return {"usage": usage_obj}


def _extract_responses_text(obj):
    if not isinstance(obj, dict):
        return ""
    direct = obj.get("output_text")
    if isinstance(direct, str) and direct.strip():
        return direct.strip()
    parts = []
    for item in obj.get("output") or []:
        if not isinstance(item, dict):
            continue
        for content in item.get("content") or []:
            if isinstance(content, dict):
                txt = content.get("text")
                if isinstance(txt, str) and txt:
                    parts.append(txt)
    return "".join(parts).strip()


def _parse_responses_sse(raw_bytes):
    deltas = []
    final_response = None
    for raw_line in raw_bytes.decode("utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if not payload or payload == "[DONE]":
            continue
        try:
            event = json.loads(payload)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        etype = event.get("type")
        if etype == "response.output_text.delta":
            delta = event.get("delta")
            if isinstance(delta, str):
                deltas.append(delta)
        elif etype in ("response.completed", "response.done"):
            resp_obj = event.get("response")
            if isinstance(resp_obj, dict):
                final_response = resp_obj
    text = "".join(deltas).strip()
    if not text and final_response:
        text = _extract_responses_text(final_response)
    meta = _normalize_responses_usage((final_response or {}).get("usage"))
    return text, meta


def _prompt_https(auth, instruction, model, timeout_seconds, *, auth_payload=None, api_key=None):
    model_name = model.strip() if isinstance(model, str) else ""
    if not model_name:
        return None
    if auth == "chatgpt":
        def _send_codex(raw_auth):
            try:
                parsed = json.loads(raw_auth)
            except (TypeError, ValueError):
                return None
            tokens = parsed.get("tokens") if isinstance(parsed, dict) else None
            if not isinstance(tokens, dict):
                return None
            tok = tokens.get("access_token")
            acct_id = tokens.get("account_id")
            if not isinstance(tok, str) or not tok or not isinstance(acct_id, str) or not acct_id:
                return None
            body = json.dumps({
                "model": model_name,
                "instructions": _CONVENIENCE_INSTRUCTIONS,
                "input": [{"role": "user", "content": [{"type": "input_text", "text": instruction}]}],
                "tools": [],
                "tool_choice": "none",
                "parallel_tool_calls": False,
                "reasoning": {"effort": "low"},
                "store": False,
                "stream": True,
            }).encode("utf-8")
            req = urllib.request.Request(
                CODEX_RESPONSES_URL,
                data=body,
                headers={
                    "Authorization": f"Bearer {tok}",
                    "ChatGPT-Account-Id": acct_id,
                    "Content-Type": "application/json",
                    "Accept": "text/event-stream",
                    "originator": "codex_cli_rs",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
                raw = resp.read()
            text, meta = _parse_responses_sse(raw)
            return (text, meta) if text else None

        t_req = time.monotonic()
        try:
            return _send_codex(auth_payload)
        except urllib.error.HTTPError as exc:
            code = exc.code
            with contextlib.suppress(Exception):
                exc.close()
            if code == 401:
                try:
                    refreshed = access(force_refresh=True)
                    return _send_codex(refreshed)
                except urllib.error.HTTPError as exc2:
                    code = exc2.code
                    with contextlib.suppress(Exception):
                        exc2.close()
                except Exception as exc2:
                    _log_cli_timing(
                        "codex_prompt_https", (time.monotonic() - t_req) * 1000.0, False, err=type(exc2).__name__
                    )
                    return None
            _log_cli_timing("codex_prompt_https", (time.monotonic() - t_req) * 1000.0, False, status=code)
            return None
        except Exception as exc:
            _log_cli_timing(
                "codex_prompt_https", (time.monotonic() - t_req) * 1000.0, False, err=type(exc).__name__
            )
            return None

    if auth == "api-key" and api_key:
        t_req = time.monotonic()
        body = json.dumps({
            "model": model_name,
            "instructions": _CONVENIENCE_INSTRUCTIONS,
            "input": instruction,
            "tools": [],
            "reasoning": {"effort": "low"},
            "store": False,
        }).encode("utf-8")
        req = urllib.request.Request(
            OPENAI_RESPONSES_URL,
            data=body,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as exc:
            code = exc.code
            with contextlib.suppress(Exception):
                exc.close()
            _log_cli_timing("codex_prompt_https", (time.monotonic() - t_req) * 1000.0, False, status=code)
            return None
        except Exception as exc:
            _log_cli_timing(
                "codex_prompt_https", (time.monotonic() - t_req) * 1000.0, False, err=type(exc).__name__
            )
            return None
        text = _extract_responses_text(data)
        if not text:
            return None
        return text, _normalize_responses_usage(data.get("usage"))
    return None


def _exec_usage(stdout):
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict) or event.get("type") != "turn.completed":
            continue
        usage = event.get("usage")
        if not isinstance(usage, dict):
            continue
        inp, out = usage.get("input_tokens"), usage.get("output_tokens")
        if type(inp) == int and type(out) == int:
            return {"usage": dict(inputTokens=inp, outputTokens=out, totalTokens=inp + out,
                                  cachedReadTokens=usage.get("cached_input_tokens", 0))}
    return {}


def prompt(auth, instruction, timeout_seconds=45, *, model=None):
    """Run a one-shot, tool-free Codex prompt locally on the controller."""
    _prompt_meta.last_result = None
    _prompt_meta.last_transport = None
    if auth not in ("chatgpt", "api-key"):
        raise ValueError("Invalid Codex auth")
    api_key = None
    if auth == "chatgpt":
        auth_payload = access()
    else:
        api_key = worker.secret("openai")
        auth_payload = json.dumps({"OPENAI_API_KEY": api_key})
    t0 = time.monotonic()
    direct = _prompt_https(
        auth, instruction, model, timeout_seconds, auth_payload=auth_payload, api_key=api_key
    )
    if direct is not None:
        text, meta = direct
        _prompt_meta.last_result = (meta, model)
        _prompt_meta.last_transport = "https"
        _log_cli_timing("codex_prompt_https", (time.monotonic() - t0) * 1000.0, True)
        return text
    t_cli0 = time.monotonic()
    ok = False
    with tempfile.TemporaryDirectory() as tmp:
        os.chmod(tmp, 0o700)
        tmp_path = Path(tmp)
        codex_home = tmp_path / "home"
        work_dir = tmp_path / "work"
        out_file = tmp_path / "out.txt"
        codex_home.mkdir(mode=0o700)
        work_dir.mkdir(mode=0o700)
        auth_file = codex_home / "auth.json"
        auth_file.write_text(auth_payload, encoding="utf-8")
        os.chmod(auth_file, 0o600)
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
        env["HOME"] = str(codex_home)
        env["CODEX_HOME"] = str(codex_home)
        if api_key is not None:
            env["CODEX_API_KEY"] = api_key
        cmd = [
            "codex",
            "exec",
            "--ephemeral",
            "--json",
            "--disable", "shell_tool",
            "--disable", "unified_exec",
            "--disable", "view_image",
            "-c", 'web_search="disabled"',
            "--skip-git-repo-check",
            "--ignore-user-config",
            "--ignore-rules",
            "--sandbox",
            "read-only",
            "-C",
            str(work_dir),
            "-c",
            'cli_auth_credentials_store="file"',
            "-c",
            'model_reasoning_effort="low"',
        ]
        if isinstance(model, str) and model.strip():
            cmd.extend(["-m", model.strip()])
        cmd.extend(["-o", str(out_file), "-"])
        try:
            proc = subprocess.run(
                cmd,
                input=instruction,
                env=env,
                cwd=work_dir,
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
            )
            text = out_file.read_text(encoding="utf-8").strip() if out_file.is_file() else ""
            if proc.returncode != 0:
                raise RuntimeError(f"Codex prompt failed ({proc.returncode})")
            _prompt_meta.last_result = (_exec_usage(proc.stdout or ""), model)
            _prompt_meta.last_transport = "cli"
            if not text:
                raise RuntimeError("Codex prompt returned empty output")
            ok = True
            return text
        finally:
            _log_cli_timing("codex_prompt_cli", (time.monotonic() - t_cli0) * 1000.0, ok)
