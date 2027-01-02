"""Declarative controller-side script loader, secret redaction, bwrap closure sandbox, and cgroups v2 limits."""

import base64
import hmac
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets as pysecrets
import shutil
import signal
import socketserver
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

STORE_PATH_RE = re.compile(r"^/nix/store/[A-Za-z0-9._+-]+$")
MEMORY_RE = re.compile(r"^([1-9][0-9]*)([KMGT])?(i)?$")
CPU_QUOTA_RE = re.compile(r"^([1-9][0-9]*)%$")
MIN_MEMORY_BYTES = 4 * 1024 * 1024
MAX_MEMORY_BYTES = 256 * 1024 * 1024 * 1024
MAX_CPU_QUOTA_PCT = 10000
MAX_TASKS_MAX = 65536
CGROUP_CPU_PERIOD_US = 100000
CGROUP_ROOT = Path("/sys/fs/cgroup")
PROC_SELF_CGROUP = Path("/proc/self/cgroup")

MEMORY_UNITS = {
    None: 1,
    "K": 1024,
    "M": 1024 ** 2,
    "G": 1024 ** 3,
    "T": 1024 ** 4,
}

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


def validate_bool(val, default):
    if val is None:
        return default
    if not isinstance(val, bool):
        raise ValueError("Ungültiger boolescher Wert.")
    return val


def _sensitive_host_paths():
    paths = [
        "/var/lib/ai-controller/.state",
        "/var/lib/private/ai-controller/.state",
        "/run/credentials",
    ]
    try:
        import worker

        state_path = os.path.normpath(str(worker.STATE))
        if state_path.startswith("/") and state_path != "/":
            paths.append(state_path)
    except Exception:
        pass
    cred_dir = os.environ.get("CREDENTIALS_DIRECTORY", "").strip()
    if cred_dir.startswith("/") and cred_dir != "/":
        paths.append(os.path.normpath(cred_dir))
    seen = set()
    out = []
    for p in paths:
        norm = os.path.normpath(p)
        if norm not in seen:
            seen.add(norm)
            out.append(norm)
    return out


def _is_same_or_subpath(path, root):
    return path == root or path.startswith(root.rstrip("/") + "/")


def validate_host_paths(paths, *, field="paths"):
    if paths is None:
        return []
    if not isinstance(paths, list):
        raise ValueError(f"Ungültige Pfadliste ({field}).")
    sensitive = _sensitive_host_paths()
    seen = set()
    cleaned = []
    for raw in paths:
        if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
            raise ValueError(f"Ungültiger Pfad in {field}.")
        if not raw.startswith("/"):
            raise ValueError(f"Pfad in {field} muss absolut sein: {raw}")
        parts = [p for p in raw.split("/") if p]
        if any(p == ".." for p in parts):
            raise ValueError(f"Pfad in {field} darf kein '..' enthalten: {raw}")
        norm = os.path.normpath(raw)
        if norm == "/":
            raise ValueError(f"Root-Pfad '/' ist in {field} nicht erlaubt.")
        for sens in sensitive:
            if _is_same_or_subpath(norm, sens):
                raise ValueError(f"Sensibler Controller-Pfad in {field} nicht erlaubt: {norm}")
        if norm not in seen:
            seen.add(norm)
            cleaned.append(norm)
    return cleaned


def validate_store_paths(paths):
    if paths is None:
        return []
    if not isinstance(paths, list):
        raise ValueError("Ungültige Store-Pfadliste.")
    seen = set()
    cleaned = []
    for raw in paths:
        if not isinstance(raw, str) or not STORE_PATH_RE.fullmatch(raw) or ".." in raw:
            raise ValueError(f"Ungültiger Nix-Store-Pfad: {raw}")
        if raw not in seen:
            seen.add(raw)
            cleaned.append(raw)
    return sorted(cleaned)


def validate_opt_abs_path(val):
    if val is None or val == "":
        return ""
    if not isinstance(val, str) or "\x00" in val or not val.startswith("/"):
        raise ValueError("Ungültiger absoluter Pfad.")
    parts = [p for p in val.split("/") if p]
    if any(p == ".." for p in parts):
        raise ValueError("Pfad darf kein '..' enthalten.")
    return os.path.normpath(val)


def validate_path_dirs(dirs):
    if dirs is None:
        return []
    if not isinstance(dirs, list):
        raise ValueError("Ungültige PATH-Liste.")
    cleaned = []
    seen = set()
    for raw in dirs:
        norm = validate_opt_abs_path(raw)
        if norm and norm != "/" and norm not in seen:
            seen.add(norm)
            cleaned.append(norm)
    return cleaned


def parse_memory_bytes(value):
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ValueError("Ungültiges Speicherlimit (memoryMax).")
    m = MEMORY_RE.fullmatch(value.strip())
    if not m:
        raise ValueError(
            "Ungültiges Speicherlimit (memoryMax, z. B. '256M', '1G', '512Mi')."
        )
    amount = int(m.group(1))
    unit = m.group(2)
    total = amount * MEMORY_UNITS[unit]
    if total < MIN_MEMORY_BYTES or total > MAX_MEMORY_BYTES:
        raise ValueError("Speicherlimit muss zwischen 4M und 256G liegen.")
    return total


def validate_memory_max(value):
    if value is None or value == "":
        return None
    parse_memory_bytes(value)
    return value.strip()


def format_cpu_max(value):
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ValueError("Ungültiges CPU-Limit (cpuQuota).")
    m = CPU_QUOTA_RE.fullmatch(value.strip())
    if not m:
        raise ValueError("Ungültiges CPU-Limit (cpuQuota, z. B. '50%', '200%').")
    pct = int(m.group(1))
    if not 1 <= pct <= MAX_CPU_QUOTA_PCT:
        raise ValueError(f"CPU-Limit muss zwischen 1% und {MAX_CPU_QUOTA_PCT}% liegen.")
    quota_us = pct * (CGROUP_CPU_PERIOD_US // 100)
    return f"{quota_us} {CGROUP_CPU_PERIOD_US}"


def validate_cpu_quota(value):
    if value is None or value == "":
        return None
    format_cpu_max(value)
    return value.strip()


def validate_tasks_max(value):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("Ungültiges Prozesslimit (tasksMax).")
    if not 1 <= value <= MAX_TASKS_MAX:
        raise ValueError(f"Prozesslimit muss zwischen 1 und {MAX_TASKS_MAX} liegen.")
    return value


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


_entries_cache_key = None
_entries_cache_val = None


def _all_entries():
    global _entries_cache_key, _entries_cache_val
    raw_path = os.getenv("AI_SCRIPTS", "").strip()
    if not raw_path:
        return {}
    path = Path(raw_path)
    try:
        st = path.stat()
    except OSError:
        return {}
    if not path.is_file():
        return {}
    cache_key = (str(path), st.st_mtime_ns, st.st_size)
    if cache_key == _entries_cache_key and _entries_cache_val is not None:
        return dict(_entries_cache_val)
    try:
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
            sandbox = validate_bool(spec.get("sandbox"), True)
            network = validate_bool(spec.get("network"), True)
            nix_daemon = validate_bool(spec.get("nixDaemon"), False)
            read_paths = validate_host_paths(spec.get("readPaths", []), field="readPaths")
            write_paths = validate_host_paths(spec.get("writePaths", []), field="writePaths")
            memory_max = validate_memory_max(spec.get("memoryMax"))
            cpu_quota = validate_cpu_quota(spec.get("cpuQuota"))
            tasks_max = validate_tasks_max(spec.get("tasksMax"))
            store_paths = validate_store_paths(spec.get("storePaths", []))
            path_dirs = validate_path_dirs(spec.get("pathDirs", []))
            shell = validate_opt_abs_path(spec.get("shell"))
            env_bin = validate_opt_abs_path(spec.get("envBin"))
            ca_bundle = validate_opt_abs_path(spec.get("caBundle"))
        except ValueError:
            continue
        entries[vname] = {
            "name": vname,
            "description": desc,
            "target": target,
            "secrets": sec_list,
            "timeout": timeout,
            "sandbox": sandbox,
            "network": network,
            "nixDaemon": nix_daemon,
            "readPaths": read_paths,
            "writePaths": write_paths,
            "memoryMax": memory_max,
            "cpuQuota": cpu_quota,
            "tasksMax": tasks_max,
            "storePaths": store_paths,
            "pathDirs": path_dirs,
            "shell": shell,
            "envBin": env_bin,
            "caBundle": ca_bundle,
            "size": len(content.encode("utf-8")),
            "updatedAt": st.st_mtime,
            "readonly": True,
            "_content": content,
        }
    _entries_cache_key = cache_key
    _entries_cache_val = entries
    return dict(entries)


def _public_entry(entry, include_content=False, include_runtime=False):
    out = {
        "name": entry["name"],
        "description": entry["description"],
        "target": entry["target"],
        "secrets": list(entry["secrets"]),
        "timeout": entry["timeout"],
        "sandbox": entry["sandbox"],
        "network": entry["network"],
        "nixDaemon": entry["nixDaemon"],
        "readPaths": list(entry["readPaths"]),
        "writePaths": list(entry["writePaths"]),
        "memoryMax": entry["memoryMax"],
        "cpuQuota": entry["cpuQuota"],
        "tasksMax": entry["tasksMax"],
        "storePathCount": len(entry["storePaths"]),
        "size": entry["size"],
        "updatedAt": entry["updatedAt"],
        "readonly": True,
    }
    if include_content:
        out["content"] = entry["_content"]
    if include_runtime:
        out["storePaths"] = list(entry["storePaths"])
        out["pathDirs"] = list(entry["pathDirs"])
        out["shell"] = entry["shell"]
        out["envBin"] = entry["envBin"]
        out["caBundle"] = entry["caBundle"]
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
        return _public_entry(entry, include_content=True, include_runtime=True) if entry else None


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
PREBUILT_BIN_DIR = Path(__file__).resolve().parent / "bin"
AI_CHAT_CLI_PATH = Path(__file__).resolve().with_name("ai_chat_cli.py")


def _script_command(script_path, content, clean_args):
    """Build argv for a script without requiring exec permission on TMPDIR (supports noexec)."""
    if content.startswith("#!"):
        shebang = content.splitlines()[0][2:].strip()
        if shebang:
            parts = shebang.split(None, 1)
            return [*parts, str(script_path), *clean_args]
    return ["/bin/sh", str(script_path), *clean_args]


def _resolve_ai_chat_bin(tmp_root):
    """Prefer an executable prebuilt bin/ai-chat (e.g. in the Nix store) over TMPDIR."""
    prebuilt = PREBUILT_BIN_DIR / "ai-chat"
    if prebuilt.is_file() and os.access(prebuilt, os.X_OK):
        return PREBUILT_BIN_DIR
    bin_dir = tmp_root / "bin"
    bin_dir.mkdir(mode=0o700)
    os.chmod(bin_dir, 0o700)
    cli_path = bin_dir / "ai-chat"
    body = AI_CHAT_CLI_PATH.read_text("utf-8")
    fd = os.open(cli_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o700)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(f"#!{sys.executable}\n{body}")
    os.chmod(cli_path, 0o700)
    return bin_dir


def _resolve_bwrap_binary(script):
    """Locate bubblewrap; fail strictly if configured via AI_BWRAP or closure storePaths."""
    explicit = os.getenv("AI_BWRAP", "").strip()
    if explicit:
        if os.path.isfile(explicit) and os.access(explicit, os.X_OK):
            return explicit
        raise RuntimeError(f"Bubblewrap (AI_BWRAP={explicit}) nicht ausführbar.")
    found = shutil.which("bwrap")
    if found:
        return found
    if script.get("storePaths"):
        raise RuntimeError("Bubblewrap (bwrap) wird für die Closure-Sandbox benötigt, wurde aber nicht gefunden.")
    return None


def _write_minimal_etc(tmp_root, work_dir):
    etc_dir = tmp_root / "etc"
    etc_dir.mkdir(mode=0o700, exist_ok=True)
    os.chmod(etc_dir, 0o700)
    uid = os.getuid()
    gid = os.getgid()
    passwd_lines = ["root:x:0:0:root:/root:/bin/sh"]
    if uid != 0:
        passwd_lines.append(f"ai-script:x:{uid}:{gid}:ai-script:{work_dir}:/bin/sh")
    group_lines = ["root:x:0:"]
    if gid != 0:
        group_lines.append(f"ai-script:x:{gid}:")
    passwd_path = etc_dir / "passwd"
    group_path = etc_dir / "group"
    passwd_path.write_text("\n".join(passwd_lines) + "\n", encoding="utf-8")
    group_path.write_text("\n".join(group_lines) + "\n", encoding="utf-8")
    os.chmod(passwd_path, 0o644)
    os.chmod(group_path, 0o644)
    return passwd_path, group_path


def _build_bwrap_command(
    bwrap_bin,
    script,
    *,
    tmp_root,
    work_dir,
    inner_cmd,
    trigger_socket=None,
    bin_dir=None,
):
    """Construct additive bubblewrap sandbox argv for a controller script."""
    store_paths = list(script.get("storePaths") or [])
    nix_daemon = bool(script.get("nixDaemon", False))
    network = bool(script.get("network", True))
    read_paths = validate_host_paths(script.get("readPaths", []), field="readPaths")
    write_paths = validate_host_paths(script.get("writePaths", []), field="writePaths")
    shell = validate_opt_abs_path(script.get("shell"))
    env_bin = validate_opt_abs_path(script.get("envBin"))
    ca_bundle = validate_opt_abs_path(script.get("caBundle"))

    additive_root = bool(store_paths or nix_daemon)
    argv = [
        bwrap_bin,
        "--unshare-user",
        "--unshare-pid",
        "--unshare-ipc",
        "--unshare-uts",
    ]
    if not network:
        argv.append("--unshare-net")
    argv.extend(["--die-with-parent", "--new-session"])

    mounted_roots = []
    if additive_root:
        passwd_path, group_path = _write_minimal_etc(tmp_root, work_dir)
        argv.extend(
            [
                "--tmpfs", "/",
                "--proc", "/proc",
                "--dev", "/dev",
                "--dir", "/tmp",
                "--dir", "/etc",
                "--dir", "/bin",
                "--dir", "/usr/bin",
            ]
        )
        if nix_daemon:
            argv.extend(
                [
                    # Dedicated tmpfs for /nix so --remount-ro /nix later makes /nix and
                    # /nix/var/nix read-only without exposing host /nix/var/nix/{db,profiles,gcroots}.
                    "--tmpfs", "/nix",
                    "--ro-bind", "/nix/store", "/nix/store",
                    "--bind-try", "/nix/var/nix/daemon-socket", "/nix/var/nix/daemon-socket",
                    "--ro-bind-try", "/etc/nix", "/etc/nix",
                    # On NixOS the files in /etc/nix are symlinks into /etc/static/nix, which
                    # itself points into the (already mounted) store. Without it nix.conf
                    # dangles and flakes/nix-command are reported as disabled.
                    "--ro-bind-try", "/etc/static/nix", "/etc/static/nix",
                ]
            )
            mounted_roots.extend(["/nix/store", "/nix/var/nix/daemon-socket", "/etc/nix", "/etc/static/nix"])
        else:
            argv.extend(["--dir", "/nix/store"])
            for sp in store_paths:
                argv.extend(["--ro-bind", sp, sp])
            # Ensure prebuilt bin dir outside closure (e.g. local test) is readable if needed.
            if bin_dir is not None:
                bdir_str = str(bin_dir)
                if not _is_same_or_subpath(bdir_str, str(tmp_root)) and not any(
                    _is_same_or_subpath(bdir_str, sp) for sp in store_paths
                ):
                    argv.extend(["--ro-bind-try", bdir_str, bdir_str])
        if shell:
            argv.extend(["--symlink", shell, "/bin/sh"])
        elif os.path.exists("/bin/sh"):
            argv.extend(["--ro-bind", "/bin/sh", "/bin/sh"])
        if env_bin:
            argv.extend(["--symlink", env_bin, "/usr/bin/env"])
        argv.extend(
            [
                "--ro-bind", str(passwd_path), "/etc/passwd",
                "--ro-bind", str(group_path), "/etc/group",
                "--ro-bind-try", "/etc/localtime", "/etc/localtime",
            ]
        )
        if network:
            for etc_net in (
                "/etc/resolv.conf",
                "/etc/hosts",
                "/etc/nsswitch.conf",
                "/etc/services",
                "/etc/protocols",
            ):
                argv.extend(["--ro-bind-try", etc_net, etc_net])
            if ca_bundle:
                argv.extend(
                    [
                        "--dir", "/etc/ssl/certs",
                        "--symlink", ca_bundle, "/etc/ssl/certs/ca-certificates.crt",
                        "--symlink", ca_bundle, "/etc/ssl/certs/ca-bundle.crt",
                    ]
                )
            else:
                argv.extend(["--ro-bind-try", "/etc/ssl", "/etc/ssl"])
    else:
        # Fallback for hand-crafted AI_SCRIPTS without Nix closure metadata.
        argv.extend(
            [
                "--ro-bind", "/", "/",
                "--dev-bind", "/dev", "/dev",
                "--proc", "/proc",
            ]
        )
        mounted_roots.append("/")

    for rp in read_paths:
        argv.extend(["--ro-bind-try", rp, rp])
        mounted_roots.append(rp)
    for wp in write_paths:
        argv.extend(["--bind-try", wp, wp])
        mounted_roots.append(wp)

    # Defense-in-depth: always mask controller secrets/state/credentials behind empty tmpfs
    # whenever a parent directory (e.g. /var/lib/ai-controller, /run, or /) was mounted.
    for sens in _sensitive_host_paths():
        if any(_is_same_or_subpath(sens, root) for root in mounted_roots):
            argv.extend(["--tmpfs", sens])

    if additive_root and nix_daemon:
        # Remount only the /nix tmpfs read-only (child mounts like daemon-socket stay active)
        # so Nix never mistakes tmpfs /nix/var/nix for a writable local store.
        argv.extend(["--remount-ro", "/nix"])

    argv.extend(["--bind", str(tmp_root), str(tmp_root)])
    if trigger_socket:
        argv.extend(["--bind", str(trigger_socket), str(tmp_root / "trigger.sock")])
    argv.extend(["--chdir", str(work_dir), "--", *inner_cmd])
    return argv


def _find_delegated_cgroup_root(cgroup_root=CGROUP_ROOT, proc_cgroup=PROC_SELF_CGROUP):
    """Locate the writable cgroup v2 parent directory delegated to this controller service."""
    try:
        raw = Path(proc_cgroup).read_text("utf-8")
    except OSError:
        return None
    rel = None
    for line in raw.splitlines():
        if line.startswith("0::"):
            rel = line[3:].strip()
            break
    if not rel:
        return None
    self_cg = Path(cgroup_root) / rel.lstrip("/")
    candidates = []
    # With systemd DelegateSubgroup=controller, self_cg is .../ai-controller.service/controller
    # and sibling script cgroups must be created in its parent .../ai-controller.service.
    if self_cg.parent != Path(cgroup_root):
        candidates.append(self_cg.parent)
    candidates.append(self_cg)
    for cand in candidates:
        if (
            cand.is_dir()
            and os.access(cand, os.W_OK | os.X_OK)
            and (cand / "cgroup.subtree_control").exists()
        ):
            return cand
    return None


class _ScriptCgroup:
    """Per-run cgroups v2 leaf cgroup enforcing memory.max, cpu.max, and pids.max."""

    def __init__(
        self,
        *,
        memory_max=None,
        cpu_quota=None,
        tasks_max=None,
        cgroup_root=CGROUP_ROOT,
        proc_cgroup=PROC_SELF_CGROUP,
    ):
        self.memory_bytes = parse_memory_bytes(memory_max) if memory_max else None
        self.cpu_max = format_cpu_max(cpu_quota) if cpu_quota else None
        self.tasks_max = validate_tasks_max(tasks_max) if tasks_max is not None else None
        self.cgroup_root = cgroup_root
        self.proc_cgroup = proc_cgroup
        self.path = None

    @property
    def has_limits(self):
        return (
            self.memory_bytes is not None
            or self.cpu_max is not None
            or self.tasks_max is not None
        )

    def __enter__(self):
        if not self.has_limits:
            return self
        enforce = os.getenv("AI_CGROUP_ENFORCE", "").strip() in ("1", "true", "yes")
        root = _find_delegated_cgroup_root(self.cgroup_root, self.proc_cgroup)
        if root is None:
            if enforce:
                raise RuntimeError(
                    "Delegierte cgroup v2 für Skript-Ressourcenlimits nicht verfügbar."
                )
            return self
        needed = []
        if self.memory_bytes is not None:
            needed.append("memory")
        if self.cpu_max is not None:
            needed.append("cpu")
        if self.tasks_max is not None:
            needed.append("pids")
        try:
            subtree_file = root / "cgroup.subtree_control"
            active = set(subtree_file.read_text("utf-8").split())
            missing = [ctrl for ctrl in needed if ctrl not in active]
            if missing:
                subtree_file.write_text(" ".join("+" + c for c in missing), encoding="utf-8")
            name = f"script-{os.getpid()}-{threading.get_ident()}-{pysecrets.token_hex(4)}"
            cg_dir = root / name
            cg_dir.mkdir(mode=0o755)
            try:
                if self.memory_bytes is not None:
                    (cg_dir / "memory.max").write_text(str(self.memory_bytes), encoding="utf-8")
                if self.cpu_max is not None:
                    (cg_dir / "cpu.max").write_text(self.cpu_max, encoding="utf-8")
                if self.tasks_max is not None:
                    (cg_dir / "pids.max").write_text(str(self.tasks_max), encoding="utf-8")
            except Exception:
                try:
                    cg_dir.rmdir()
                except OSError:
                    pass
                raise
            self.path = cg_dir
        except OSError as exc:
            if enforce:
                raise RuntimeError(f"cgroup-Limit konnte nicht eingerichtet werden: {exc}") from exc
        return self

    def preexec(self):
        if self.path is None:
            return None
        procs_bytes = os.fsencode(str(self.path / "cgroup.procs"))

        def _enter():
            os.setsid()
            fd = os.open(procs_bytes, os.O_WRONLY)
            try:
                os.write(fd, f"{os.getpid()}\n".encode("ascii"))
            finally:
                os.close(fd)

        return _enter

    def kill_all(self):
        if self.path is None:
            return
        kill_file = self.path / "cgroup.kill"
        if kill_file.exists():
            try:
                kill_file.write_text("1", encoding="utf-8")
            except OSError:
                pass

    def oom_killed(self):
        if self.path is None:
            return False
        events_file = self.path / "memory.events"
        try:
            for line in events_file.read_text("utf-8").splitlines():
                parts = line.split()
                if len(parts) == 2 and parts[0] == "oom_kill" and int(parts[1]) > 0:
                    return True
        except (OSError, ValueError):
            pass
        return False

    def __exit__(self, exc_type, exc, tb):
        if self.path is None:
            return
        self.kill_all()
        for _ in range(10):
            try:
                self.path.rmdir()
                break
            except OSError:
                time.sleep(0.05)
        self.path = None


class _WidgetParser(HTMLParser):
    """Turn a small, static HTML subset into data, never browser markup."""

    TAGS = frozenset("p br strong b em i code pre mark ul ol li table thead tbody tr th td details summary".split())

    def __init__(self, *, renderer=False):
        super().__init__()
        self.tags = self.TAGS
        if renderer:
            self.tags |= {
                "client-revision", "client-behind", "client-build", "client-version",
                "widget-android", "widget-desktop", "widget-pair", "widget-distance",
                "widget-status", "widget-ref", "widget-action", "widget-action-disabled", "h3", "small", "span",
            }
        self.nodes = []
        self.stack = [(None, self.nodes)]
        self.count = 0

    def handle_starttag(self, tag, attrs):
        self.count += 1
        if tag not in self.tags or attrs:
            raise ValueError("Widget enthält ein nicht erlaubtes Element oder Attribute.")
        if len(self.stack) > 12 or self.count > 1024:
            raise ValueError("Widget ist zu komplex.")
        children = []
        self.stack[-1][1].append([tag, children])
        if tag != "br":
            self.stack.append((tag, children))

    def handle_startendtag(self, tag, attrs):
        if tag == "br":
            self.handle_starttag(tag, attrs)
        else:
            super().handle_startendtag(tag, attrs)

    def handle_endtag(self, tag):
        if self.stack[-1][0] != tag:
            raise ValueError("Widget-Tags sind nicht korrekt verschachtelt.")
        self.stack.pop()

    def handle_data(self, data):
        self.stack[-1][1].append(data)


def parse_widget(body, secret_map, token, *, renderer=False):
    """Accept one redacted JSON object or a direct HTML fragment per run."""
    needles = _redaction_needles(secret_map, (token,))

    def redact(value):
        for needle in needles:
            value = value.replace(needle, "[REDACTED]")
        return value

    def clean(value, depth=0):
        if depth > 32:
            raise ValueError("JSON zu tief verschachtelt.")
        if isinstance(value, dict):
            return {redact(k): clean(v, depth+1) for k, v in value.items()}
        if isinstance(value, list):
            return [clean(v, depth+1) for v in value]
        if isinstance(value, str):
            return redact(value)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            text = str(value)
            if redact(text) != text:
                return "[REDACTED]"
        return value

    if "data" in body:
        if not isinstance(body["data"], dict) or "html" in body:
            raise ValueError("Ein JSON-Objekt wird erwartet.")
        result = {"data": clean(body["data"])}
    else:
        title, html = body.get("title"), body.get("html")
        if not isinstance(title, str) or not title.strip() or len(title) > 100:
            raise ValueError("Widget-Titel muss 1 bis 100 Zeichen haben.")
        if not isinstance(html, str) or not html.strip() or len(html) > 32768:
            raise ValueError("Widget muss 1 bis 32768 Zeichen haben.")
        parser = _WidgetParser(renderer=renderer)
        try:
            parser.feed(html)
            parser.close()
            if len(parser.stack) != 1:
                raise ValueError("Nicht geschlossene Widget-Tags.")
        except (AssertionError, ValueError):
            raise ValueError("Ungültiges Widget-HTML. Nur einfache Tags ohne Attribute sind erlaubt.") from None
        result = {"title": redact(title.strip()), "content": clean(parser.nodes)}

    chat_id = body.get("chatId")
    project = body.get("project")
    if chat_id is not None:
        if not all(isinstance(v, str) and 0 < len(v) <= 128 for v in (project, chat_id)):
            raise ValueError("Widget-Chat benötigt Projekt und Chat-ID.")
        result["links"] = [[redact(project), redact(chat_id)]]
    if len(json.dumps(result, ensure_ascii=False, allow_nan=False).encode()) > MAX_OUTPUT_CHARS:
        raise ValueError("Widget ist zu groß.")
    return result


def widget_views():
    path = os.getenv("AI_WIDGETS")
    if not path:
        return {}
    try:
        views = json.loads(Path(path).read_text("utf-8"))
        if not isinstance(views, dict):
            raise ValueError
        for name, view in views.items():
            validate_name(name)
            if not isinstance(view, dict) or not isinstance(view.get("inputs"), dict) or not view["inputs"]:
                raise ValueError
            for source in view["inputs"].values():
                validate_name(source)
            actions = view.get("actions", {})
            if not isinstance(actions, dict):
                raise ValueError
            for alias, action in actions.items():
                if alias not in view["inputs"] or not isinstance(action, dict):
                    raise ValueError
                if not isinstance(action.get("projectless", False), bool):
                    raise ValueError
                if not all(isinstance(action.get(k), str) and action[k].strip() for k in ("label", "confirmation")):
                    raise ValueError
            validate_content(view.get("content"))
            if not isinstance(view.get("title"), str) or not 1 <= len(view["title"].strip()) <= 100:
                raise ValueError
    except (OSError, ValueError):
        print("Invalid AI_WIDGETS manifest", flush=True)
        return {}
    return views


def render_widget(name, view, inputs):
    # Reuse the controller sandbox without a trigger session, secrets, host mounts or network.
    paths = validate_store_paths(view.get("storePaths"))
    if not paths:
        raise ValueError("Widget-Renderer benötigt eine Nix-Closure.")
    script = dict(
        name=name, content=view["content"], storePaths=paths,
        shell=view.get("shell"), envBin=view.get("envBin"), pathDirs=view.get("pathDirs"),
        network=False, sandbox=True, timeout=5, memoryMax="128M", cpuQuota="100%", tasksMax=16,
    )
    output = run_on_controller(script, {}, source="widget", stdin_bytes=json.dumps(inputs).encode())
    if output["timedOut"] or output["exitCode"] != 0 or output["truncated"]:
        raise ValueError("Widget-Renderer fehlgeschlagen.")
    return parse_widget({"title": view["title"], "html": output["stdout"]}, {}, None, renderer=True)


class _ThreadingUnixHTTPServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True


class ScriptTriggerServer:
    """Loopback HTTP + Unix socket server granting active script runs scoped chat-trigger access."""

    def __init__(self):
        self._lock = threading.Lock()
        self._sessions = {}
        self._server = None
        self._thread = None
        self._unix_server = None
        self._unix_thread = None
        self._unix_dir = None
        self._unix_path = None

    @property
    def socket_path(self):
        with self._lock:
            return self._unix_path

    def _make_handler(self):
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass

            def address_string(self):
                if isinstance(self.client_address, tuple) and self.client_address:
                    return str(self.client_address[0])
                return "unix"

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
                if self.path not in ("/trigger", "/widget"):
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
                except (ValueError, RecursionError):
                    return self._send_json(400, {"error": "Invalid JSON"})
                if not isinstance(body, dict):
                    return self._send_json(400, {"error": "Expected JSON object"})
                if self.path == "/widget":
                    with session["lock"]:
                        if not session["on_widget"]:
                            return self._send_json(409, {"error": "Nur eine Daten- oder Widget-Ausgabe pro Lauf erlaubt."})
                        try:
                            session["on_widget"](body)
                        except ValueError as exc:
                            return self._send_json(400, {"error": str(exc)})
                        session["on_widget"] = None
                    return self._send_json(200, {"ok": True})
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

        return Handler

    def ensure_started(self):
        with self._lock:
            if self._server is not None:
                return self._server.server_port
            handler = self._make_handler()
            self._server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
            self._server.daemon_threads = True
            self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
            self._thread.start()
            # Also expose a Unix domain socket so offline (--unshare-net) sandboxed scripts can use ai-chat.
            try:
                sock_dir = tempfile.mkdtemp(prefix="ai-trig-")
                os.chmod(sock_dir, 0o700)
                sock_path = os.path.join(sock_dir, "t.sock")
                self._unix_server = _ThreadingUnixHTTPServer(sock_path, handler)
                os.chmod(sock_path, 0o600)
                self._unix_dir = sock_dir
                self._unix_path = sock_path
                self._unix_thread = threading.Thread(
                    target=self._unix_server.serve_forever, daemon=True
                )
                self._unix_thread.start()
            except OSError:
                self._unix_server = None
                self._unix_path = None
            return self._server.server_port

    def register(self, on_trigger, on_list_projects=None, max_triggers=MAX_TRIGGERS_PER_RUN, *, on_widget=None):
        port = self.ensure_started()
        token = pysecrets.token_urlsafe(32)
        with self._lock:
            self._sessions[token] = {
                "on_trigger": on_trigger,
                "on_widget": on_widget,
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
            unix_server = self._unix_server
            self._unix_server = None
            unix_dir = self._unix_dir
            self._unix_dir = None
            self._unix_path = None
            self._sessions.clear()
        if server is not None:
            server.shutdown()
            server.server_close()
        if unix_server is not None:
            unix_server.shutdown()
            unix_server.server_close()
        if unix_dir:
            shutil.rmtree(unix_dir, ignore_errors=True)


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
    trigger_socket=None,
    job_name="",
    source="manual",
    stdin_bytes=None,
):
    """Run a script directly on the controller with isolated secrets, bwrap sandbox, and cgroups v2."""
    clean_args = validate_args(list(args))
    timeout = validate_timeout(script.get("timeout", DEFAULT_TIMEOUT))
    content = script["content"].replace("\r\n", "\n")
    sandbox_enabled = bool(script.get("sandbox", True))
    network_enabled = bool(script.get("network", True))
    bwrap_bin = _resolve_bwrap_binary(script) if sandbox_enabled else None

    started = time.monotonic()
    oom_killed = False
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
        path_dirs = validate_path_dirs(script.get("pathDirs", []))
        if path_dirs:
            env["PATH"] = ":".join(path_dirs)
        else:
            env.setdefault("PATH", "/run/current-system/sw/bin:/usr/local/bin:/usr/bin:/bin")
        ca_bundle = validate_opt_abs_path(script.get("caBundle"))
        if network_enabled and ca_bundle:
            for ca_key in ("SSL_CERT_FILE", "NIX_SSL_CERT_FILE", "CURL_CA_BUNDLE", "REQUESTS_CA_BUNDLE"):
                env[ca_key] = ca_bundle
        elif not network_enabled:
            for ca_key in ("SSL_CERT_FILE", "NIX_SSL_CERT_FILE", "CURL_CA_BUNDLE", "REQUESTS_CA_BUNDLE"):
                env.pop(ca_key, None)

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
        if script.get("nixDaemon"):
            env["NIX_REMOTE"] = "daemon"

        bin_dir = None
        if trigger_token and (trigger_url or trigger_socket):
            bin_dir = _resolve_ai_chat_bin(root)
            env["PATH"] = f"{bin_dir}:{env['PATH']}"
            env["AI_TRIGGER_TOKEN"] = str(trigger_token)
            env["AI_WIDGET_SUPPORTED"] = "1"
            env["AI_DATA_SUPPORTED"] = "1"
            if trigger_socket:
                env["AI_TRIGGER_SOCKET"] = (
                    str(root / "trigger.sock") if bwrap_bin else str(trigger_socket)
                )
            if trigger_url and (network_enabled or not bwrap_bin):
                env["AI_TRIGGER_URL"] = str(trigger_url)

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

        inner_cmd = _script_command(script_path, content, clean_args)
        if bwrap_bin:
            cmd = _build_bwrap_command(
                bwrap_bin,
                script,
                tmp_root=root,
                work_dir=work_dir,
                inner_cmd=inner_cmd,
                trigger_socket=trigger_socket if trigger_token else None,
                bin_dir=bin_dir,
            )
        else:
            cmd = inner_cmd

        with _ScriptCgroup(
            memory_max=script.get("memoryMax"),
            cpu_quota=script.get("cpuQuota"),
            tasks_max=script.get("tasksMax"),
        ) as cg:
            preexec = cg.preexec()
            popen_kwargs = dict(
                cwd=str(work_dir),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            if preexec is not None:
                popen_kwargs["preexec_fn"] = preexec
            else:
                popen_kwargs["start_new_session"] = True
            if stdin_bytes is None:
                proc = subprocess.Popen(cmd, **popen_kwargs)
            else:
                # A file avoids blocking on a full pipe before the timeout starts.
                with tempfile.TemporaryFile(dir=root) as input_file:
                    input_file.write(stdin_bytes)
                    input_file.seek(0)
                    popen_kwargs["stdin"] = input_file
                    proc = subprocess.Popen(cmd, **popen_kwargs)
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
                cg.kill_all()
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
            oom_killed = cg.oom_killed()

    duration_ms = int((time.monotonic() - started) * 1000)
    raw_out = b"".join(out_chunks).decode("utf-8", errors="replace")
    raw_err = b"".join(err_chunks).decode("utf-8", errors="replace")
    if oom_killed:
        note = f"[OOM] Skript überschritt Speicherlimit ({script.get('memoryMax')}).\n"
        raw_err = (raw_err + ("\n" if raw_err and not raw_err.endswith("\n") else "") + note)
    extra_redact = (trigger_token,) if trigger_token else ()
    stdout, stderr, cut = finalize_output(raw_out, raw_err, secret_map, extra_values=extra_redact)
    out = {
        "name": script["name"],
        "target": "controller",
        "exitCode": None if timed_out else proc.returncode,
        "timedOut": timed_out,
        "durationMs": duration_ms,
        "stdout": stdout,
        "stderr": stderr,
        "truncated": bool(cut or out_over[0] or err_over[0]),
    }
    if oom_killed:
        out["oomKilled"] = True
    return out
