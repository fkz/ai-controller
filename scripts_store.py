"""Declarative controller-side script loader, secret redaction, and controller execution."""

import base64
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets as pysecrets
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse

import secrets_store

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
TARGETS = ("controller", "worker")
MAX_SCRIPT_SIZE = 256 * 1024
MAX_DESCRIPTION = 256
MAX_ARGS = 32
MAX_ARG_LEN = 4096
MIN_TIMEOUT = 5
DEFAULT_TIMEOUT = 300
MAX_TIMEOUT = 3600
MAX_OUTPUT_CHARS = 64 * 1024
MAX_RAW_CAPTURE_BYTES = 256 * 1024
MAX_ENV_SECRET_BYTES = 64 * 1024

SAFE_CONTROLLER_ENV_KEYS = (
    "PATH",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "TZ",
    "SSL_CERT_FILE",
    "NIX_SSL_CERT_FILE",
    "CURL_CA_BUNDLE",
    "REQUESTS_CA_BUNDLE",
)

lock = threading.Lock()


def validate_name(name):
    if not isinstance(name, str) or not NAME_RE.fullmatch(name) or ".." in name:
        raise ValueError(
            "Ungültiger Skript-Name (erlaubt: Buchstaben, Ziffern, Punkt, Unterstrich, Bindestrich)."
        )
    return name


def validate_description(description):
    if description is None:
        return ""
    if not isinstance(description, str):
        raise ValueError("Ungültige Beschreibung.")
    cleaned = " ".join(description.split())
    if len(cleaned) > MAX_DESCRIPTION:
        raise ValueError(f"Beschreibung darf höchstens {MAX_DESCRIPTION} Zeichen haben.")
    return cleaned


def validate_target(target):
    if target is None:
        return "controller"
    if not isinstance(target, str) or target not in TARGETS:
        raise ValueError("Ungültiges Ausführungsziel (erlaubt: controller, worker).")
    return target


def validate_content(content):
    if not isinstance(content, str) or not content.strip():
        raise ValueError("Skript-Inhalt darf nicht leer sein.")
    if "\x00" in content:
        raise ValueError("Skript-Inhalt darf keine Nullbytes enthalten.")
    raw = content.encode("utf-8")
    if len(raw) > MAX_SCRIPT_SIZE:
        raise ValueError("Skript ist zu groß (maximal 256 KB).")
    return content.replace("\r\n", "\n")


def validate_secrets_list(secret_names):
    if secret_names is None:
        return []
    if not isinstance(secret_names, list):
        raise ValueError("Ungültige Secret-Liste.")
    seen = set()
    cleaned = []
    for item in secret_names:
        name = secrets_store.validate_name(item)
        if name not in seen:
            seen.add(name)
            cleaned.append(name)
    return sorted(cleaned)


def validate_timeout(timeout):
    if timeout is None:
        return DEFAULT_TIMEOUT
    if isinstance(timeout, bool) or not isinstance(timeout, int):
        raise ValueError("Ungültiges Timeout.")
    if not MIN_TIMEOUT <= timeout <= MAX_TIMEOUT:
        raise ValueError(
            f"Timeout muss zwischen {MIN_TIMEOUT} und {MAX_TIMEOUT} Sekunden liegen."
        )
    return timeout


def validate_args(args):
    if args is None:
        return []
    if not isinstance(args, list) or len(args) > MAX_ARGS:
        raise ValueError(f"Ungültige Argumente (maximal {MAX_ARGS}).")
    cleaned = []
    for item in args:
        if not isinstance(item, str) or "\x00" in item or len(item) > MAX_ARG_LEN:
            raise ValueError("Ungültiges Skript-Argument.")
        cleaned.append(item)
    return cleaned


def secret_env_name(name):
    token = re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_").upper()
    if not token or token[0].isdigit():
        token = "S_" + token
    return "AI_SECRET_" + token


def secret_env_value(raw_bytes):
    if not isinstance(raw_bytes, (bytes, bytearray)) or len(raw_bytes) > MAX_ENV_SECRET_BYTES:
        return None
    if b"\x00" in raw_bytes:
        return None
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return None
    # Single-line tokens often carry a trailing newline when uploaded from files.
    stripped = text[:-1] if text.endswith("\n") else text
    if stripped.endswith("\r"):
        stripped = stripped[:-1]
    if "\n" not in stripped and "\r" not in stripped:
        return stripped
    return text


def _all_entries():
    raw_path = os.getenv("AI_SCRIPTS", "").strip()
    if not raw_path:
        return {}
    path = Path(raw_path)
    if not path.is_file():
        return {}
    try:
        st = path.stat()
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    entries = {}
    for name, spec in data.items():
        if not isinstance(spec, dict):
            continue
        try:
            vname = validate_name(name)
            content = validate_content(spec.get("content"))
            desc = validate_description(spec.get("description", ""))
            target = validate_target(spec.get("target", "controller"))
            sec_list = validate_secrets_list(spec.get("secrets", []))
            timeout = validate_timeout(spec.get("timeout", DEFAULT_TIMEOUT))
        except ValueError:
            continue
        entries[vname] = {
            "name": vname,
            "description": desc,
            "target": target,
            "secrets": sec_list,
            "timeout": timeout,
            "size": len(content.encode("utf-8")),
            "updatedAt": st.st_mtime,
            "readonly": True,
            "_content": content,
        }
    return entries


def _public_entry(entry, include_content=False):
    out = {
        "name": entry["name"],
        "description": entry["description"],
        "target": entry["target"],
        "secrets": list(entry["secrets"]),
        "timeout": entry["timeout"],
        "size": entry["size"],
        "updatedAt": entry["updatedAt"],
        "readonly": True,
    }
    if include_content:
        out["content"] = entry["_content"]
    return out


def list_metadata(include_content=False):
    with lock:
        entries = _all_entries()
        return [
            _public_entry(entries[name], include_content=include_content)
            for name in sorted(entries)
        ]


def get_script(name):
    validate_name(name)
    with lock:
        entry = _all_entries().get(name)
        return _public_entry(entry, include_content=True) if entry else None


def exists(name):
    try:
        validate_name(name)
    except ValueError:
        return False
    with lock:
        return name in _all_entries()


def resolve_bound_secrets(secret_names):
    """Load all bound secrets strictly; fail if any referenced secret is missing."""
    result = {}
    missing = []
    for name in secret_names or ():
        try:
            result[name] = secrets_store.get_bytes(name)
        except KeyError:
            missing.append(name)
    if missing:
        raise ValueError(
            "Benötigte Secrets fehlen auf dem Controller: " + ", ".join(missing)
        )
    return result


def _redaction_needles(secret_map, extra_values=()):
    needles = set()

    def add_text_variants(val):
        if len(val) < 4:
            return
        needles.add(val)
        encoded = urllib.parse.quote(val, safe="")
        if len(encoded) >= 4:
            needles.add(encoded)
        encoded_plus = urllib.parse.quote_plus(val)
        if len(encoded_plus) >= 4:
            needles.add(encoded_plus)
        b64 = base64.b64encode(val.encode("utf-8")).decode("ascii")
        if len(b64) >= 4:
            needles.add(b64)

    for extra in extra_values or ():
        if isinstance(extra, str) and len(extra) >= 4:
            add_text_variants(extra)

    for raw in (secret_map or {}).values():
        if not raw:
            continue
        if len(raw) >= 4:
            b64_raw = base64.b64encode(raw).decode("ascii")
            needles.add(b64_raw)
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        add_text_variants(text)
        stripped = text.strip()
        if stripped and stripped != text:
            add_text_variants(stripped)
        # Also redact individual values in .env / KEY=VALUE style secrets.
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            _, val = line.split("=", 1)
            val = val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            if len(val) >= 4:
                add_text_variants(val)
    return sorted(needles, key=len, reverse=True)


def redact_output(text, secret_map, extra_values=()):
    if not text or (not secret_map and not extra_values):
        return text or ""
    result = text
    for needle in _redaction_needles(secret_map, extra_values=extra_values):
        if needle in result:
            result = result.replace(needle, "[REDACTED]")
    return result


def finalize_output(stdout_text, stderr_text, secret_map, extra_values=()):
    red_out = redact_output(stdout_text or "", secret_map, extra_values=extra_values)
    red_err = redact_output(stderr_text or "", secret_map, extra_values=extra_values)
    truncated = False
    if len(red_out) > MAX_OUTPUT_CHARS:
        red_out = red_out[:MAX_OUTPUT_CHARS]
        truncated = True
    if len(red_err) > MAX_OUTPUT_CHARS:
        red_err = red_err[:MAX_OUTPUT_CHARS]
        truncated = True
    return red_out, red_err, truncated


def _read_bounded(stream, limit, chunks, overflow):
    total = 0
    while True:
        chunk = stream.read(8192)
        if not chunk:
            break
        remaining = limit - total
        if remaining > 0:
            chunks.append(chunk[:remaining])
            total += min(len(chunk), remaining)
        if len(chunk) > remaining:
            overflow[0] = True


MAX_TRIGGERS_PER_RUN = 10

AI_CHAT_CLI_BODY = """import argparse
import json
import os
import sys
import urllib.error
import urllib.request


def main():
    parser = argparse.ArgumentParser(
        prog="ai-chat",
        description="Trigger an AI chat turn on the controller from a script.",
    )
    parser.add_argument("--list-projects", action="store_true", help="List available project IDs as JSON.")
    parser.add_argument("-p", "--project", default=os.environ.get("AI_PROJECT_ID", ""), help="Target project ID (default: $AI_PROJECT_ID).")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--new-chat", action="store_true", help="Create a new chat (default when --chat is omitted).")
    group.add_argument("--chat", default=None, help="Existing chat ID (e.g. main).")
    parser.add_argument("-t", "--title", default=None, help="Optional title for a new chat.")
    parser.add_argument("--auth", default=None, help="Auth method for a new chat (chatgpt, api-key, google, gemini-api-key).")
    parser.add_argument("--model", default=None, help="Optional model ID.")
    parser.add_argument("--effort", default=None, help="Optional reasoning effort.")
    parser.add_argument("--permission-mode", default=None, choices=("auto", "accept-edits", "default"), help="Permission mode.")
    parser.add_argument("-m", "--prompt", default=None, help="Prompt text to send.")
    parser.add_argument("--stdin", action="store_true", help="Read prompt text from stdin.")
    parser.add_argument("--wait", action="store_true", help="Wait until the AI turn finishes.")
    args = parser.parse_args()

    url = os.environ.get("AI_TRIGGER_URL", "").rstrip("/")
    token = os.environ.get("AI_TRIGGER_TOKEN", "")
    if not url or not token:
        print("ai-chat: AI_TRIGGER_URL/AI_TRIGGER_TOKEN not configured.", file=sys.stderr)
        return 2

    if args.list_projects:
        req = urllib.request.Request(
            url + "/projects",
            headers={"Authorization": "Bearer " + token},
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                sys.stdout.write(resp.read().decode("utf-8", errors="replace") + "\\n")
            return 0
        except urllib.error.HTTPError as exc:
            sys.stderr.write(exc.read().decode("utf-8", errors="replace") + "\\n")
            return 1
        except Exception as exc:
            print(f"ai-chat: {exc}", file=sys.stderr)
            return 1

    parts = []
    if args.prompt:
        parts.append(args.prompt)
    if args.stdin or (not args.prompt and not sys.stdin.isatty()):
        stdin_text = sys.stdin.read()
        if stdin_text:
            parts.append(stdin_text)
    prompt = "\\n\\n".join(p for p in parts if p).strip()
    if not prompt:
        print("ai-chat: Prompt fehlt (--prompt oder stdin verwenden).", file=sys.stderr)
        return 2

    project = (args.project or "").strip()
    if not project:
        print("ai-chat: Projekt-ID fehlt (--project oder AI_PROJECT_ID setzen).", file=sys.stderr)
        return 2

    payload = {
        "project": project,
        "prompt": prompt,
        "newChat": args.chat is None,
        "wait": bool(args.wait),
    }
    if args.chat is not None:
        payload["chatId"] = args.chat
    if args.title is not None:
        payload["title"] = args.title
    if args.auth is not None:
        payload["auth"] = args.auth
    if args.model is not None:
        payload["model"] = args.model
    if args.effort is not None:
        payload["effort"] = args.effort
    if args.permission_mode is not None:
        payload["permissionMode"] = args.permission_mode

    req = urllib.request.Request(
        url + "/trigger",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": "Bearer " + token,
            "Content-Type": "application/json",
        },
        method="POST",
    )
    timeout = 3600 if args.wait else 30
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            sys.stdout.write(resp.read().decode("utf-8", errors="replace") + "\\n")
        return 0
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            err = json.loads(body).get("error", body)
        except ValueError:
            err = body
        print(f"ai-chat: {err}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"ai-chat: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
"""


class ScriptTriggerServer:
    """Loopback-only HTTP server granting active script runs scoped chat-trigger access."""

    def __init__(self):
        self._lock = threading.Lock()
        self._sessions = {}
        self._server = None
        self._thread = None

    def ensure_started(self):
        with self._lock:
            if self._server is not None:
                return self._server.server_port
            outer = self

            class Handler(BaseHTTPRequestHandler):
                def log_message(self, fmt, *args):
                    pass

                def _auth(self):
                    header = self.headers.get("Authorization", "")
                    if not header.startswith("Bearer "):
                        return None
                    return outer._lookup(header[7:])

                def _send_json(self, status, payload):
                    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(data)

                def do_GET(self):
                    if self.path != "/projects":
                        return self._send_json(404, {"error": "Not found"})
                    session = self._auth()
                    if not session:
                        return self._send_json(401, {"error": "Unauthorized"})
                    cb = session.get("on_list_projects")
                    if not cb:
                        return self._send_json(200, [])
                    try:
                        return self._send_json(200, cb())
                    except Exception as exc:
                        return self._send_json(500, {"error": str(exc)})

                def do_POST(self):
                    if self.path != "/trigger":
                        return self._send_json(404, {"error": "Not found"})
                    session = self._auth()
                    if not session:
                        return self._send_json(401, {"error": "Unauthorized"})
                    try:
                        length = int(self.headers.get("Content-Length", "0"))
                    except ValueError:
                        return self._send_json(400, {"error": "Invalid Content-Length"})
                    if not 0 < length <= 1048576:
                        return self._send_json(413, {"error": "Payload too large"})
                    try:
                        body = json.loads(self.rfile.read(length))
                    except (ValueError, UnicodeDecodeError):
                        return self._send_json(400, {"error": "Invalid JSON"})
                    if not isinstance(body, dict):
                        return self._send_json(400, {"error": "Expected JSON object"})
                    with session["lock"]:
                        if session["count"] >= session["max_triggers"]:
                            return self._send_json(
                                429,
                                {
                                    "error": f"Maximal {session['max_triggers']} Chat-Trigger pro Skriptlauf erlaubt."
                                },
                            )
                        session["count"] += 1
                    try:
                        res = session["on_trigger"](body)
                        return self._send_json(200, res)
                    except ValueError as exc:
                        return self._send_json(400, {"error": str(exc)})
                    except KeyError:
                        return self._send_json(404, {"error": "Projekt oder Chat nicht gefunden."})
                    except RuntimeError as exc:
                        return self._send_json(409, {"error": str(exc)})
                    except Exception as exc:
                        return self._send_json(502, {"error": f"Trigger fehlgeschlagen: {type(exc).__name__}"})

            self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            self._server.daemon_threads = True
            self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
            self._thread.start()
            return self._server.server_port

    def register(self, on_trigger, on_list_projects=None, max_triggers=MAX_TRIGGERS_PER_RUN):
        port = self.ensure_started()
        token = pysecrets.token_urlsafe(32)
        with self._lock:
            self._sessions[token] = {
                "on_trigger": on_trigger,
                "on_list_projects": on_list_projects,
                "max_triggers": max_triggers,
                "count": 0,
                "lock": threading.Lock(),
            }
        return token, f"http://127.0.0.1:{port}"

    def unregister(self, token):
        with self._lock:
            self._sessions.pop(token, None)

    def _lookup(self, supplied):
        with self._lock:
            for token, info in self._sessions.items():
                if hmac.compare_digest(token, supplied):
                    return info
        return None

    def close(self):
        with self._lock:
            server = self._server
            self._server = None
            self._sessions.clear()
        if server is not None:
            server.shutdown()
            server.server_close()


def run_on_controller(
    script,
    secret_map,
    args=(),
    *,
    project_id="",
    project_name="",
    chat_id="main",
    vm_running=False,
    trigger_url=None,
    trigger_token=None,
    job_name="",
    source="manual",
):
    """Run a script directly on the controller with isolated secrets and sanitized env."""
    clean_args = validate_args(list(args))
    timeout = validate_timeout(script.get("timeout", DEFAULT_TIMEOUT))
    content = script["content"].replace("\r\n", "\n")

    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="ai-script-") as tmp_root:
        root = Path(tmp_root)
        os.chmod(root, 0o700)
        sec_dir = root / "secrets"
        work_dir = root / "work"
        tmp_dir = root / "tmp"
        for sub in (sec_dir, work_dir, tmp_dir):
            sub.mkdir(mode=0o700)
            os.chmod(sub, 0o700)

        env = {}
        for key in SAFE_CONTROLLER_ENV_KEYS:
            val = os.environ.get(key)
            if val is not None:
                env[key] = val
        env.setdefault("PATH", "/run/current-system/sw/bin:/usr/local/bin:/usr/bin:/bin")
        env.update(
            {
                "HOME": str(work_dir),
                "TMPDIR": str(tmp_dir),
                "AI_SECRETS_DIR": str(sec_dir),
                "AI_PROJECT_ID": str(project_id),
                "AI_PROJECT_NAME": str(project_name),
                "AI_CHAT_ID": str(chat_id),
                "AI_SCRIPT_NAME": script["name"],
                "AI_TARGET": "controller",
                "AI_VM_RUNNING": "1" if vm_running else "0",
                "AI_RUN_SOURCE": str(source),
            }
        )
        if job_name:
            env["AI_CRON_JOB"] = str(job_name)

        if trigger_url and trigger_token:
            bin_dir = root / "bin"
            bin_dir.mkdir(mode=0o700)
            os.chmod(bin_dir, 0o700)
            cli_path = bin_dir / "ai-chat"
            fd = os.open(cli_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o700)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(f"#!{sys.executable}\n{AI_CHAT_CLI_BODY}")
            os.chmod(cli_path, 0o700)
            env["PATH"] = f"{bin_dir}:{env['PATH']}"
            env["AI_TRIGGER_URL"] = str(trigger_url)
            env["AI_TRIGGER_TOKEN"] = str(trigger_token)

        for sname, sdata in (secret_map or {}).items():
            secrets_store.validate_name(sname)
            dest = sec_dir / sname
            fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(sdata)
            os.chmod(dest, 0o600)
            env_val = secret_env_value(sdata)
            if env_val is not None:
                env[secret_env_name(sname)] = env_val

        script_path = root / "script"
        fd = os.open(script_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o700)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.chmod(script_path, 0o700)

        cmd = (
            [str(script_path), *clean_args]
            if content.startswith("#!")
            else ["/bin/sh", str(script_path), *clean_args]
        )

        proc = subprocess.Popen(
            cmd,
            cwd=str(work_dir),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        out_chunks, err_chunks = [], []
        out_over, err_over = [False], [False]
        t_out = threading.Thread(
            target=_read_bounded,
            args=(proc.stdout, MAX_RAW_CAPTURE_BYTES, out_chunks, out_over),
            daemon=True,
        )
        t_err = threading.Thread(
            target=_read_bounded,
            args=(proc.stderr, MAX_RAW_CAPTURE_BYTES, err_chunks, err_over),
            daemon=True,
        )
        t_out.start()
        t_err.start()
        timed_out = False
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
        finally:
            t_out.join(timeout=5)
            t_err.join(timeout=5)
            proc.stdout.close()
            proc.stderr.close()

    duration_ms = int((time.monotonic() - started) * 1000)
    raw_out = b"".join(out_chunks).decode("utf-8", errors="replace")
    raw_err = b"".join(err_chunks).decode("utf-8", errors="replace")
    extra_redact = (trigger_token,) if trigger_token else ()
    stdout, stderr, cut = finalize_output(raw_out, raw_err, secret_map, extra_values=extra_redact)
    return {
        "name": script["name"],
        "target": "controller",
        "exitCode": None if timed_out else proc.returncode,
        "timedOut": timed_out,
        "durationMs": duration_ms,
        "stdout": stdout,
        "stderr": stderr,
        "truncated": bool(cut or out_over[0] or err_over[0]),
    }
