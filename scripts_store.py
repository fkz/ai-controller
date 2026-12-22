"""Controller-side isolated script storage, secret redaction, and controller execution."""

import base64
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile
import threading
import time
import urllib.parse

import secrets_store
import worker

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


def _store_dir():
    return worker.STATE / "scripts"


def _meta_file():
    return worker.STATE / "scripts.json"


def _load_meta():
    path = _meta_file()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text("utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_meta(meta):
    path = _meta_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".scripts.json.{os.getpid()}.{threading.get_ident()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(meta, handle, ensure_ascii=False, sort_keys=True)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def _readonly_entries():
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


def _all_entries():
    entries = _readonly_entries()
    root = _store_dir()
    meta = _load_meta()
    if root.is_dir():
        for item in root.iterdir():
            if not NAME_RE.fullmatch(item.name) or ".." in item.name:
                continue
            if item.name in entries or not item.is_file() or item.is_symlink():
                continue
            try:
                st = item.stat()
                if st.st_size <= 0 or st.st_size > MAX_SCRIPT_SIZE:
                    continue
                content = item.read_text("utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            info = meta.get(item.name, {})
            try:
                target = validate_target(info.get("target", "controller"))
            except ValueError:
                target = "controller"
            try:
                sec_list = validate_secrets_list(info.get("secrets", []))
            except ValueError:
                sec_list = []
            try:
                timeout = validate_timeout(info.get("timeout", DEFAULT_TIMEOUT))
            except ValueError:
                timeout = DEFAULT_TIMEOUT
            entries[item.name] = {
                "name": item.name,
                "description": info.get("description", "") if isinstance(info.get("description"), str) else "",
                "target": target,
                "secrets": sec_list,
                "timeout": timeout,
                "size": st.st_size,
                "updatedAt": info.get("updatedAt", st.st_mtime),
                "readonly": False,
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
        "readonly": entry["readonly"],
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


def set_script(
    name,
    content,
    *,
    description="",
    target="controller",
    secrets=(),
    timeout=DEFAULT_TIMEOUT,
):
    name = validate_name(name)
    content = validate_content(content)
    desc = validate_description(description)
    target = validate_target(target)
    sec_list = validate_secrets_list(list(secrets) if secrets is not None else [])
    timeout = validate_timeout(timeout)
    raw = content.encode("utf-8")
    with lock:
        if name in _readonly_entries():
            raise ValueError("Dieses Server-Skript ist schreibgeschützt.")
        root = _store_dir()
        root.mkdir(parents=True, exist_ok=True)
        os.chmod(root, 0o700)
        target_path = root / name
        tmp = root / f".tmp-{name}-{os.getpid()}-{threading.get_ident()}"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(raw)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
        os.chmod(tmp, 0o600)
        os.replace(tmp, target_path)
        meta = _load_meta()
        now = time.time()
        meta[name] = {
            "description": desc,
            "target": target,
            "secrets": sec_list,
            "timeout": timeout,
            "updatedAt": now,
        }
        _save_meta(meta)
        return {
            "name": name,
            "description": desc,
            "target": target,
            "secrets": sec_list,
            "timeout": timeout,
            "size": len(raw),
            "updatedAt": now,
            "readonly": False,
            "content": content,
        }


def delete_script(name):
    validate_name(name)
    with lock:
        entry = _all_entries().get(name)
        if not entry:
            raise KeyError(name)
        if entry["readonly"]:
            raise ValueError("Dieses Server-Skript ist schreibgeschützt.")
        (_store_dir() / name).unlink(missing_ok=True)
        meta = _load_meta()
        meta.pop(name, None)
        _save_meta(meta)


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


def _redaction_needles(secret_map):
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


def redact_output(text, secret_map):
    if not text or not secret_map:
        return text or ""
    result = text
    for needle in _redaction_needles(secret_map):
        if needle in result:
            result = result.replace(needle, "[REDACTED]")
    return result


def finalize_output(stdout_text, stderr_text, secret_map):
    red_out = redact_output(stdout_text or "", secret_map)
    red_err = redact_output(stderr_text or "", secret_map)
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


def run_on_controller(
    script,
    secret_map,
    args=(),
    *,
    project_id="",
    project_name="",
    chat_id="main",
    vm_running=False,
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
            }
        )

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
    stdout, stderr, cut = finalize_output(raw_out, raw_err, secret_map)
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
