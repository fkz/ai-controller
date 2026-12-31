"""Controller-side project secret storage. Secret values stay on the controller and synced VMs."""

import base64
import json
import os
from pathlib import Path
import re
import threading
import time

import worker

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
CHAT_ID_RE = re.compile(r"^(?:main|[0-9a-f]{1,64})$")
MAX_SECRET_SIZE = 512 * 1024
MAX_DESCRIPTION = 256
VM_SECRETS_DIR = "/home/runner/.secrets"
VM_CHAT_SECRETS_DIR = "/home/runner/.chat-secrets"

lock = threading.Lock()


def validate_chat_id(chat_id):
    if not isinstance(chat_id, str) or not CHAT_ID_RE.fullmatch(chat_id):
        raise ValueError("Ungültige Chat-ID.")
    return chat_id


def chat_secrets_dir(chat_id):
    return f"{VM_CHAT_SECRETS_DIR}/{validate_chat_id(chat_id)}"


def validate_name(name):
    if not isinstance(name, str) or not NAME_RE.fullmatch(name) or ".." in name:
        raise ValueError(
            "Ungültiger Secret-Name (erlaubt: Buchstaben, Ziffern, Punkt, Unterstrich, Bindestrich)."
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


def decode_payload(content, encoding="utf8"):
    if not isinstance(content, str):
        raise ValueError("Secret-Inhalt fehlt.")
    if encoding == "utf8":
        data = content.encode("utf-8")
    elif encoding == "base64":
        try:
            data = base64.b64decode(content, validate=True)
        except Exception:
            raise ValueError("Ungültige Base64-Daten.") from None
    else:
        raise ValueError("Ungültige Kodierung.")
    if not data:
        raise ValueError("Secret darf nicht leer sein.")
    if len(data) > MAX_SECRET_SIZE:
        raise ValueError("Secret ist zu groß (maximal 512 KB).")
    return data


def _store_dir():
    return worker.STATE / "secrets"


def _meta_file():
    return worker.STATE / "secrets.json"


def _readonly_dir():
    raw = os.getenv("PROJECT_SECRETS_DIRECTORY", "").strip()
    if not raw:
        return None
    path = Path(raw)
    return path if path.is_dir() else None


_meta_cache_key = None
_meta_cache_val = None


def _load_meta():
    global _meta_cache_key, _meta_cache_val
    # A missing entry is a legacy secret. Unreadable policies must never
    # silently turn restricted secrets into globally visible ones.
    path = _meta_file()
    try:
        st = path.stat()
    except FileNotFoundError:
        _meta_cache_key = None
        _meta_cache_val = None
        return {}
    except OSError as exc:
        raise ValueError("Secret-Metadaten nicht lesbar.") from exc
    cache_key = (str(path), st.st_mtime_ns, st.st_size)
    if cache_key == _meta_cache_key and _meta_cache_val is not None:
        return {k: dict(v) for k, v in _meta_cache_val.items()}
    try:
        data = json.loads(path.read_text("utf-8"))
    except FileNotFoundError:
        _meta_cache_key = None
        _meta_cache_val = None
        return {}
    except (OSError, ValueError) as exc:
        raise ValueError("Secret-Metadaten nicht lesbar.") from exc
    if not isinstance(data, dict) or not all(isinstance(v, dict) for v in data.values()):
        raise ValueError("Ungültige Secret-Metadaten.")
    _meta_cache_key = cache_key
    _meta_cache_val = {k: dict(v) for k, v in data.items()}
    return {k: dict(v) for k, v in data.items()}


def validate_access(access):
    if not isinstance(access, dict) or access.keys() - {"mode", "projectIds"}:
        raise ValueError("Bitte die zulässige Verwendung des Secrets auswählen.")
    mode = access.get("mode")
    ids = access.get("projectIds", [])
    if mode not in ("all", "selected", "scripts") or not isinstance(ids, list):
        raise ValueError("Ungültige Secret-Verwendung.")
    if mode == "selected":
        if not ids or not all(isinstance(pid, str) and pid for pid in ids):
            raise ValueError("Mindestens ein Projekt auswählen.")
        return {"mode": mode, "projectIds": sorted(set(ids))}
    if ids:
        raise ValueError("Projektauswahl passt nicht zur Verwendung.")
    return {"mode": mode}


def _access(info):
    return validate_access(info.get("access", {"mode": "all"}))


def allows(access, pid):
    return access["mode"] == "all" or (access["mode"] == "selected" and pid in access["projectIds"])


def allowed_names(pid, names):
    if not names:
        return []
    with lock:
        meta = _load_meta()
        return [name for name in names if allows(_access(meta.get(name, {})), pid)]


def set_access(name, access):
    validate_name(name)
    access = validate_access(access)
    with lock:
        if name not in _all_entries():
            raise KeyError(name)
        meta = _load_meta()
        meta.setdefault(name, {})["access"] = access
        _save_meta(meta)


def _save_meta(meta):
    path = _meta_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".secrets.json.{os.getpid()}.{threading.get_ident()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(meta, handle, ensure_ascii=False, sort_keys=True)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    global _meta_cache_key, _meta_cache_val
    try:
        st = path.stat()
        _meta_cache_key = (str(path), st.st_mtime_ns, st.st_size)
        _meta_cache_val = {k: dict(v) for k, v in meta.items()}
    except OSError:
        _meta_cache_key = None
        _meta_cache_val = None


def _readonly_entries():
    root = _readonly_dir()
    if not root:
        return {}
    entries = {}
    try:
        for item in root.iterdir():
            if not NAME_RE.fullmatch(item.name) or ".." in item.name:
                continue
            try:
                st = item.stat()
            except OSError:
                continue
            if not item.is_file() or st.st_size <= 0 or st.st_size > MAX_SECRET_SIZE:
                continue
            entries[item.name] = {
                "name": item.name,
                "description": "Vom Server bereitgestellt",
                "size": st.st_size,
                "updatedAt": st.st_mtime,
                "readonly": True,
                "_path": item,
            }
    except OSError:
        return {}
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
            except OSError:
                continue
            info = meta.get(item.name, {})
            entries[item.name] = {
                "name": item.name,
                "description": info.get("description", ""),
                "size": st.st_size,
                "updatedAt": info.get("updatedAt", st.st_mtime),
                "readonly": False,
                "_path": item,
            }
    for name, entry in entries.items():
        entry["access"] = _access(meta.get(name, {}))
    return entries


def _public_entry(entry):
    return {
        "name": entry["name"],
        "description": entry["description"],
        "size": entry["size"],
        "updatedAt": entry["updatedAt"],
        "readonly": entry["readonly"],
        "access": entry["access"],
    }


def list_metadata(pid=None):
    with lock:
        entries = _all_entries()
        result = []
        for name in sorted(entries):
            item = _public_entry(entries[name])
            if pid is not None and not allows(item.pop("access"), pid):
                continue
            result.append(item)
        return result


def get_metadata(name):
    validate_name(name)
    with lock:
        entry = _all_entries().get(name)
        return _public_entry(entry) if entry else None


def exists(name):
    try:
        validate_name(name)
    except ValueError:
        return False
    with lock:
        return name in _all_entries()


def get_bytes(name):
    validate_name(name)
    with lock:
        entry = _all_entries().get(name)
        if not entry:
            raise KeyError(name)
        return entry["_path"].read_bytes()


def set_secret(name, data, description="", *, access=None, create_only=False):
    validate_name(name)
    desc = validate_description(description)
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise ValueError("Secret darf nicht leer sein.")
    if len(data) > MAX_SECRET_SIZE:
        raise ValueError("Secret ist zu groß (maximal 512 KB).")
    with lock:
        if name in _readonly_entries():
            raise ValueError("Dieses Server-Secret ist schreibgeschützt.")
        meta = _load_meta()
        if create_only and name in _all_entries():
            raise ValueError("Name bereits vergeben. Bitte einen anderen Namen wählen.")
        if access is not None:
            access = validate_access(access)
        root = _store_dir()
        root.mkdir(parents=True, exist_ok=True)
        os.chmod(root, 0o700)
        target = root / name
        tmp = root / f".tmp-{name}-{os.getpid()}-{threading.get_ident()}"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
        os.chmod(tmp, 0o600)
        now = time.time()
        info = meta.setdefault(name, {})
        info.update(description=desc, updatedAt=now)
        if access is not None:
            info["access"] = access
        try:
            # Write the policy before making the new file visible.
            _save_meta(meta)
            os.replace(tmp, target)
        finally:
            tmp.unlink(missing_ok=True)
        return {
            "name": name,
            "description": desc,
            "size": len(data),
            "updatedAt": now,
            "readonly": False,
        }


def update_description(name, description=""):
    validate_name(name)
    desc = validate_description(description)
    with lock:
        entry = _all_entries().get(name)
        if not entry:
            raise KeyError(name)
        if entry["readonly"]:
            raise ValueError("Dieses Server-Secret ist schreibgeschützt.")
        meta = _load_meta()
        now = time.time()
        meta.setdefault(name, {}).update(description=desc, updatedAt=now)
        _save_meta(meta)
        return {
            "name": name,
            "description": desc,
            "size": entry["size"],
            "updatedAt": now,
            "readonly": False,
        }


def delete_secret(name):
    validate_name(name)
    with lock:
        entry = _all_entries().get(name)
        if not entry:
            raise KeyError(name)
        if entry["readonly"]:
            raise ValueError("Dieses Server-Secret ist schreibgeschützt.")
        entry["_path"].unlink(missing_ok=True)
        meta = _load_meta()
        meta.pop(name, None)
        _save_meta(meta)


def granted_map(names, *, pid):
    with lock:
        entries = _all_entries()
        result = {}
        for name in names or ():
            if name in entries and allows(entries[name]["access"], pid):
                result[name] = entries[name]["_path"].read_bytes()
        return result
