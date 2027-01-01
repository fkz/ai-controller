import base64
import contextlib
import hashlib
import ipaddress
import json
import re
import socket
import os
from pathlib import Path
import subprocess
import shlex
import tempfile
import threading
import time
import urllib.error
import urllib.request
import urllib.parse

SECRETS = Path(os.getenv("CREDENTIALS_DIRECTORY", ".secrets")).resolve()
STATE = Path(".state").resolve()
SSH_KEY = STATE / "worker"
_progress = threading.local()


@contextlib.contextmanager
def track_progress(callback):
    prev = getattr(_progress, "callback", None)
    _progress.callback = callback
    try:
        yield
    finally:
        if prev is None:
            if hasattr(_progress, "callback"):
                del _progress.callback
        else:
            _progress.callback = prev


def _report(step):
    cb = getattr(_progress, "callback", None)
    if cb:
        cb(step)
CODEX_SETUP = """    apt-get install -y git npm
    npm install -g node@22
    export PATH=/usr/local/bin:$PATH
    npm install -g @openai/codex@0.178.0 @agentclientprotocol/codex-acp@2.16.1
    codex-acp --version"""
ANTIGRAVITY_SETUP = """    apt-get install -y curl
    curl -fsSL --retry 3 https://storage.googleapis.com/antigravity-public/antigravity-cli/1.6.1-5833254750781440/linux-x64/cli_linux_x64.tar.gz -o /root/agy.tar.gz
    echo '30b9f46b8d3574f6b264ea4599d98ef026e32b46e0bcb1605221d8e2796968adf7ab5e5fafefde73719bca5fc3cc481fdc2716061d0463c76961533e3ebcf2c0  /root/agy.tar.gz' | sha512sum -c -
    tar xzf /root/agy.tar.gz -C /usr/local/bin antigravity
    mv /usr/local/bin/antigravity /usr/local/bin/agy
    chmod 755 /usr/local/bin/agy
    rm /root/agy.tar.gz"""
# Loaded under the installation lock before Vibe ACP starts on Ubuntu workers.
VIBE_VERSION = json.loads((Path(__file__).parent / "vibe" / "wheels.json").read_text())["version"]
VIBE_SETUP = f"""set -eu
if [ ! -x /usr/local/bin/vibe-acp ]; then
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq
    apt-get install -y python3-venv python3-pip
    python3 -m venv /opt/mistral-vibe
    /opt/mistral-vibe/bin/pip install --no-cache-dir {shlex.quote("mistral-vibe==" + VIBE_VERSION)}
    ln -sf /opt/mistral-vibe/bin/vibe-acp /usr/local/bin/vibe-acp
    ln -sf /opt/mistral-vibe/bin/vibe /usr/local/bin/vibe
fi
"""
VIBE_WRITE_CREDS = """
import base64, json, os, sys
from pathlib import Path
os.umask(0o077)
vibe_home = Path(sys.argv[1])
vibe_home.mkdir(mode=0o700, parents=True, exist_ok=True)
raw = base64.b64decode(os.environ['VIBE_CRED_B64']).decode('utf-8')
bundle = json.loads(raw)
if not isinstance(bundle, dict):
    raise SystemExit(1)
for name in ('.env', 'oidc_tokens.json', 'auth_mechanism.json'):
    content = bundle.get(name)
    if isinstance(content, str) and content:
        dest = vibe_home / name
        fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            out.write(content)
        os.chmod(dest, 0o600)
"""
# Loaded under the installation lock before ACP starts, including on existing VMs.
AGY_SETUP = """set -eu
if [ ! -x /usr/local/bin/agy ]; then
    export DEBIAN_FRONTEND=noninteractive
""" + ANTIGRAVITY_SETUP + """
fi
if [ "$(cat /proc/sys/kernel/apparmor_restrict_unprivileged_userns 2>/dev/null)" = 1 ] &&
   [ ! -f /run/ai-agy-profile-loaded ]; then
    profile=/etc/apparmor.d/ai-controller-agy
    tmp=$(mktemp)
    trap 'rm -f "$tmp"' EXIT
    cat > "$tmp" <<'PROFILE'
abi <abi/4.0>,
include <tunables/global>
profile ai-controller-agy /usr/local/bin/agy flags=(unconfined) {
  userns,
}
PROFILE
    apparmor_parser -r "$tmp"
    install -m 0644 "$tmp" "$profile"
    touch /run/ai-agy-profile-loaded
fi
"""
# Ensures NixOS system/store paths (read-only) and chat worktree common .git
# directories (read-write) are mounted inside agy's Linux pivot_root sandbox.
AGY_NIX_SANDBOX_PATHS = (
    "/nix/store",
    "/run/current-system",
    "/nix/var/nix/profiles",
)
AGY_SANDBOX_SETTINGS = (
    """
import json, os, sys
from pathlib import Path

path = Path(sys.argv[1])
cwd_arg = sys.argv[2] if len(sys.argv) > 2 else ''
workspace_arg = sys.argv[3] if len(sys.argv) > 3 else ''
nix_paths = sys.argv[4:] or """
    + repr(list(AGY_NIX_SANDBOX_PATHS))
    + """
rules = [f'read_file({p})' for p in nix_paths if os.path.exists(p)]"""
) + """

def worktree_git_dirs(cwd_str, ws_str):
    if not cwd_str or not ws_str:
        return []
    cwd_path = Path(cwd_str).resolve()
    ws_path = Path(ws_str).resolve()
    if cwd_path == ws_path or not cwd_path.is_dir() or not ws_path.is_dir():
        return []
    candidates = [cwd_path]
    try:
        children = sorted(cwd_path.iterdir(), key=lambda p: p.name)
    except OSError:
        children = []
    for child in children:
        if not child.is_symlink() and child.is_dir():
            candidates.append(child)
    found = []
    for repo in candidates:
        dotgit = repo / '.git'
        if dotgit.is_symlink() or not dotgit.is_file():
            continue
        try:
            lines = dotgit.read_text(encoding='utf-8', errors='replace').splitlines()
        except OSError:
            continue
        if not lines or not lines[0].startswith('gitdir:'):
            continue
        raw = lines[0][len('gitdir:'):].strip()
        if not raw:
            continue
        gitdir = (repo / raw).resolve()
        if not gitdir.is_dir():
            continue
        common = gitdir
        commondir_file = gitdir / 'commondir'
        if not commondir_file.is_symlink() and commondir_file.is_file():
            try:
                raw_common = commondir_file.read_text(encoding='utf-8', errors='replace').strip()
            except OSError:
                raw_common = ''
            if raw_common:
                common = (gitdir / raw_common).resolve()
        if common.name != '.git' or common.is_symlink() or not common.is_dir():
            continue
        parent = common.parent
        allowed_parent = (
            parent == ws_path
            or (parent.parent == ws_path and not parent.is_symlink())
        )
        if not allowed_parent:
            continue
        worktrees_dir = common / 'worktrees'
        if gitdir != common and worktrees_dir not in gitdir.parents:
            continue
        s = str(common)
        if s not in found:
            found.append(s)
    return found

for git_common in worktree_git_dirs(cwd_arg, workspace_arg):
    rules.append(f'write_file({git_common})')

raw_extra = os.environ.get('AGY_EXTRA_ALLOW_RULES', '')
if raw_extra:
    try:
        extra_rules = json.loads(raw_extra)
    except ValueError:
        extra_rules = []
    if isinstance(extra_rules, list):
        for item in extra_rules:
            if (
                isinstance(item, str)
                and 4 <= len(item) <= 300
                and '\\n' not in item
                and '\\r' not in item
                and '\\x00' not in item
                and item.startswith(('command(', 'read_file(', 'write_file(', 'mcp('))
                and item.endswith(')')
                and item not in rules
            ):
                rules.append(item)

if not rules or path.is_symlink():
    sys.exit(0)
data = {}
if path.exists():
    try:
        raw = path.read_text(encoding='utf-8')
        if raw.strip():
            data = json.loads(raw)
    except (OSError, ValueError):
        sys.exit(0)
    if not isinstance(data, dict):
        sys.exit(0)
perms = data.get('permissions')
if perms is None:
    perms = {}
    data['permissions'] = perms
elif not isinstance(perms, dict):
    sys.exit(0)
allow = perms.get('allow')
if allow is None:
    allow = []
    perms['allow'] = allow
elif not isinstance(allow, list):
    sys.exit(0)
changed = False
# Replace controller MCP rules persisted by older Antigravity profiles.
if 'mcp(ai_controller/*)' in rules:
    legacy = [item for item in allow if isinstance(item, str) and item.startswith('mcp(secrets/')]
    if legacy:
        allow[:] = [item for item in allow if item not in legacy]
        changed = True
for rule in rules:
    if rule not in allow:
        allow.append(rule)
        changed = True
if not changed and path.exists():
    sys.exit(0)
os.umask(0o077)
path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
tmp = path.parent / ('.settings.json.tmp-' + str(os.getpid()))
fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
try:
    with os.fdopen(fd, 'w', encoding='utf-8') as out:
        json.dump(data, out, indent=2)
        out.write('\\n')
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
except Exception:
    tmp.unlink(missing_ok=True)
    raise
"""
BOOT = """#cloud-config
ssh_pwauth: false
disable_root: false
users:
  - name: root
    ssh_authorized_keys:
      - {key}
runcmd:
  - |
    set -eu
    useradd -m -s /bin/bash runner
    install -d -o runner -g runner /home/runner/workspace /home/runner/.codex
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq
{setup}
    touch /var/lib/ai-ready
"""


def secret(name):
    value = (SECRETS / name).read_text().strip()
    if not value:
        raise ValueError(f"Empty secret: {name}")
    return value


def has_secret(name):
    try:
        return bool((SECRETS / name).read_text().strip())
    except (OSError, UnicodeDecodeError):
        return False


class CloudError(Exception):
    """Structured Hetzner Cloud API error without sensitive request metadata."""

    def __init__(self, status, code="", message="", *, resource="servers", method="GET"):
        self.status = int(status)
        self.code = str(code or "").strip()
        self.message = " ".join(str(message or "").split())[:240]
        self.resource = resource
        self.method = method
        label = f"Hetzner HTTP {self.status}"
        if self.code:
            label += f" ({self.code})"
        if self.message:
            label += f": {self.message}"
        super().__init__(label)


def _parse_cloud_error(exc, *, resource="servers", method="GET"):
    code = ""
    message = ""
    try:
        raw = exc.read(16384)
        if raw:
            data = json.loads(raw.decode("utf-8", errors="replace"))
            err = data.get("error") if isinstance(data, dict) else None
            if isinstance(err, dict):
                code = str(err.get("code") or "")
                message = str(err.get("message") or "")
    except Exception:
        pass
    if not message and getattr(exc, "reason", None):
        message = str(exc.reason)
    return CloudError(exc.code, code, message, resource=resource, method=method)


def cloud(method, path, body=None, *, resource="servers"):
    req = urllib.request.Request(
        "https://api.hetzner.cloud/v1/" + resource + path,
        json.dumps(body).encode() if body else None,
        method=method,
        headers={
            "Authorization": "Bearer " + secret("hcloud"),
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=40) as response:
            return None if response.status == 204 else json.load(response)
    except urllib.error.HTTPError as exc:
        try:
            raise _parse_cloud_error(exc, resource=resource, method=method) from None
        finally:
            exc.close()


def find(p):
    labels = {"ai-project": p["id"], "ai-instance": p["instance"]}
    selector = ",".join(k + "=" + v for k, v in labels.items())
    servers = cloud("GET", "?" + urllib.parse.urlencode({"label_selector": selector}))[
        "servers"
    ]
    if not servers:
        return None
    if len(servers) != 1:
        raise ValueError("Multiple matching VMs")
    s = servers[0]
    if (
        s["name"] != "ai-" + p["instance"]
        or any(s["labels"].get(k) != v for k, v in labels.items())
        or p.get("vm") not in (None, s["id"])
    ):
        raise ValueError("VM identity mismatch")
    return s


key_lock = threading.Lock()


def registered_key():
    # A key supplied only through user_data still triggers a forced password
    # change on Hetzner Ubuntu images. Register one key per controller.
    public = " ".join(SSH_KEY.with_suffix(".pub").read_text().split()[:2])
    name = "ai-controller-" + hashlib.sha256(public.encode()).hexdigest()[:24]
    with key_lock:
        keys = cloud("GET", "?name=" + name, resource="ssh_keys")["ssh_keys"]
        if not keys:
            key = cloud(
                "POST", "", dict(name=name, public_key=public), resource="ssh_keys"
            )["ssh_key"]
        elif len(keys) == 1:
            key = keys[0]
        else:
            raise ValueError("Ambiguous controller SSH key")
        if key["name"] != name or key["public_key"].split()[:2] != public.split():
            raise ValueError("Controller SSH key mismatch")
        return key["id"]


specs = {}


firewall_lock = threading.Lock()


def controller_address(spec):
    address = spec.get("controllerAddress")
    if address is None:
        # UDP connect selects the default route without transmitting a packet.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("1.1.1.1", 443))
            address = sock.getsockname()[0]
    ip = ipaddress.IPv4Address(address)
    if not ip.is_global or ip.is_multicast:
        raise ValueError("Set network.controllerAddress to the public SSH source IPv4")
    return str(ip)


def worker_firewall(address):
    ip = ipaddress.IPv4Address(address)
    if not ip.is_global or ip.is_multicast:
        raise ValueError("Expected public controller IPv4")
    name = "ai-worker-" + str(ip).replace(".", "-")
    rules = [dict(direction="in", protocol="tcp", port=port, source_ips=[f"{ip}/32"])
             for port in ("22", "2222")]
    with firewall_lock:
        matches = cloud("GET", "?name=" + name, resource="firewalls")["firewalls"]
        if not matches:
            matches = [cloud("POST", "", dict(name=name, rules=rules),
                             resource="firewalls")["firewall"]]
        if len(matches) != 1 or matches[0]["name"] != name:
            raise ValueError("Unexpected worker firewall")
        actual = [{k: rule.get(k) for k in rules[0]} for rule in matches[0]["rules"]]
        if len(actual) != len(rules) or any(rule not in actual for rule in rules):
            raise ValueError("Unexpected worker firewall rules")
        return matches[0]["id"]


def is_nixos(spec):
    return bool(spec and (spec.get("image") or spec.get("targetSystem")))


def snapshot_enabled(spec):
    return bool(
        spec
        and spec.get("snapshots")
        and spec.get("targetSystem")
        and not spec.get("image")
    )


def validate_target_system(target):
    if not isinstance(target, str) or not re.fullmatch(
        r"/nix/store/[a-z0-9]{32}-nixos-system-[a-zA-Z0-9+._-]+", target
    ):
        raise ValueError("Invalid worker system path")
    return target


def _system_hash(target):
    return validate_target_system(target).split("/nix/store/", 1)[1][:32]


def _key_fingerprint():
    key = " ".join(SSH_KEY.with_suffix(".pub").read_text().split()[:2])
    return hashlib.sha256(key.encode()).hexdigest()[:16]


def _snapshot_labels(spec):
    return {
        "ai-snapshot": "1",
        "ai-system": _system_hash(spec["targetSystem"]),
        "ai-controller": controller_address(spec).replace(".", "-"),
        "ai-key": _key_fingerprint(),
    }


def _wait_action(action_id, timeout=600):
    deadline = time.monotonic() + timeout
    while True:
        action = cloud("GET", "/" + str(action_id), resource="actions")["action"]
        status = action.get("status")
        if status == "success":
            return action
        if status == "error":
            msg = (action.get("error") or {}).get("message") or "Hetzner action failed"
            raise RuntimeError(msg)
        if time.monotonic() >= deadline:
            raise TimeoutError(f"Hetzner action {action_id} timed out")
        time.sleep(2)


_server_type_lock = threading.Lock()
_server_type_cache = {}


def _server_type_info(server_type):
    with _server_type_lock:
        if server_type in _server_type_cache:
            return _server_type_cache[server_type]
    rows = cloud(
        "GET",
        "?" + urllib.parse.urlencode({"name": server_type}),
        resource="server_types",
    ).get("server_types", [])
    match = next((st for st in rows if st.get("name") == server_type), None)
    if not match:
        return None, None
    info = (match.get("disk"), match.get("architecture"))
    with _server_type_lock:
        _server_type_cache[server_type] = info
    return info


def _list_snapshots(spec):
    if not snapshot_enabled(spec):
        return []
    labels = _snapshot_labels(spec)
    selector = ",".join(f"{k}={v}" for k, v in labels.items())
    query = urllib.parse.urlencode(
        {"type": "snapshot", "status": "available", "label_selector": selector}
    )
    images = cloud("GET", "?" + query, resource="images").get("images", [])
    return [
        img
        for img in images
        if img.get("status") == "available"
        and all((img.get("labels") or {}).get(k) == v for k, v in labels.items())
    ]


def _select_snapshot(matches, server_type=None):
    if not matches:
        return None
    compatible = matches
    if server_type and any(
        img.get("disk_size") is not None or img.get("architecture") is not None
        for img in matches
    ):
        st_disk, st_arch = _server_type_info(server_type)
        compatible = [
            img
            for img in matches
            if (st_arch is None or img.get("architecture") in (None, st_arch))
            and (
                st_disk is None
                or img.get("disk_size") is None
                or img["disk_size"] <= st_disk
            )
        ]
    if not compatible:
        return None
    compatible = sorted(compatible, key=lambda img: img.get("created") or "", reverse=True)
    return int(compatible[0]["id"])


def find_snapshot(spec, server_type=None):
    return _select_snapshot(_list_snapshots(spec), server_type=server_type)


def _cleanup_old_snapshots(project_id, keep_id):
    try:
        query = urllib.parse.urlencode(
            {
                "type": "snapshot",
                "label_selector": f"ai-snapshot=1,ai-project={project_id}",
            }
        )
        images = cloud("GET", "?" + query, resource="images").get("images", [])
        for img in images:
            if img.get("id") and img["id"] != keep_id:
                try:
                    cloud("DELETE", "/" + str(img["id"]), resource="images")
                except Exception:
                    pass
    except Exception:
        pass


def create_snapshot(p, spec, installer_ssh):
    _report("snapshot")
    labels = _snapshot_labels(spec)
    labels["ai-project"] = p["id"]
    subprocess.run(
        ssh(installer_ssh, "systemctl poweroff --no-block"),
        check=True,
        timeout=30,
    )
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if cloud("GET", "/" + str(p["vm"]))["server"].get("status") == "off":
            break
        time.sleep(2)
    else:
        off = cloud("POST", f"/{p['vm']}/actions/poweroff")
        _wait_action(off["action"]["id"], timeout=120)

    created = cloud(
        "POST",
        f"/{p['vm']}/actions/create_image",
        dict(
            type="snapshot",
            description="ai-worker-" + labels["ai-system"][:12],
            labels=labels,
        ),
    )
    _wait_action(created["action"]["id"], timeout=600)
    image_id = created["image"]["id"]

    on = cloud("POST", f"/{p['vm']}/actions/poweron")
    _wait_action(on["action"]["id"], timeout=120)
    _cleanup_old_snapshots(p["id"], image_id)
    return image_id


def server_types(spec):
    primary = (spec.get("serverType") or os.getenv("SERVER_TYPE", "cx23")).strip()
    candidates = [primary]
    for item in spec.get("fallbackServerTypes") or ():
        if isinstance(item, str):
            name = item.strip()
            if name and name not in candidates:
                candidates.append(name)
    return candidates


def _is_unavailable_error(exc):
    return isinstance(exc, CloudError) and (
        exc.code in ("resource_unavailable", "placement_error")
        or exc.status == 412
    )


def create(p):
    spec = specs.get(p["id"], {})
    nixos = is_nixos(spec)
    p.pop("from_snapshot", None)
    fw_id = None
    snapshots = []
    ubuntu_boot = None
    if nixos:
        fw_id = worker_firewall(controller_address(spec))
        snapshots = _list_snapshots(spec)
    else:
        setup = CODEX_SETUP + "\n" + ANTIGRAVITY_SETUP
        if spec.get("packages"):
            setup += "\n    apt-get install -y -- " + shlex.join(spec["packages"])
        ubuntu_boot = dict(
            image="ubuntu-24.04",
            user_data=BOOT.format(
                setup=setup, key=SSH_KEY.with_suffix(".pub").read_text().strip()
            ),
        )
    ssh_key_id = registered_key()
    location = spec.get("location", os.getenv("LOCATION", "hel1"))
    candidates = server_types(spec)
    tried = []
    for idx, server_type in enumerate(candidates):
        tried.append(server_type)
        if nixos:
            snap_id = _select_snapshot(snapshots, server_type)
            if snap_id is not None:
                p["from_snapshot"] = True
                boot = dict(
                    image=snap_id,
                    firewalls=[dict(firewall=fw_id)],
                    public_net=dict(enable_ipv4=True, enable_ipv6=True),
                )
            else:
                p.pop("from_snapshot", None)
                boot = dict(
                    image="ubuntu-24.04",
                    firewalls=[dict(firewall=fw_id)],
                    public_net=dict(enable_ipv4=True, enable_ipv6=True),
                    user_data="#cloud-config\ndisable_root: false\nwrite_files:\n"
                              "  - path: /etc/ai-instance\n"
                              f"    content: '{p['instance']}'\n",
                )
        else:
            boot = ubuntu_boot
        try:
            server = cloud(
                "POST",
                "",
                dict(
                    name="ai-" + p["instance"],
                    **boot,
                    ssh_keys=[ssh_key_id],
                    server_type=server_type,
                    location=location,
                    labels={"ai-project": p["id"], "ai-instance": p["instance"]},
                ),
            )["server"]
            if idx > 0:
                print(
                    f"Worker {p['id']}: fell back from {candidates[0]} to {server_type} in {location}",
                    flush=True,
                )
            return server
        except CloudError as exc:
            p.pop("from_snapshot", None)
            if idx + 1 < len(candidates) and _is_unavailable_error(exc):
                print(
                    f"Worker {p['id']}: server type {server_type} unavailable in {location} "
                    f"({exc.status} {exc.code}); trying fallback {candidates[idx + 1]}",
                    flush=True,
                )
                continue
            if len(tried) > 1 and _is_unavailable_error(exc):
                detail = (
                    f"{exc.message} (tried {', '.join(tried)} in {location})"
                    if exc.message
                    else f"tried {', '.join(tried)} in {location}"
                )
                raise CloudError(
                    exc.status,
                    exc.code,
                    detail,
                    resource=exc.resource,
                    method=exc.method,
                ) from None
            raise


_ssh_setup_lock = threading.Lock()
_ssh_setup_done = set()


def _perf_log(kind, **fields):
    row = {"kind": kind}
    for key, value in fields.items():
        if value is not None:
            row[key] = round(value, 1) if isinstance(value, float) else value
    print("perf_timing " + json.dumps(row, separators=(",", ":")), flush=True)


def _ssh_control_path(p):
    # Keep ControlPath well under the 108-byte AF_UNIX sun_path limit.
    key = f"{p.get('instance', '')}:{p.get('ip', '')}:{p.get('port', 22)}:{os.getuid()}"
    digest = hashlib.sha256(key.encode()).hexdigest()[:16]
    return os.path.join(tempfile.gettempdir(), f"ai-ssh-{digest}.sock")


def _close_ssh_master(p):
    instance = p.get("instance")
    if instance:
        with _ssh_setup_lock:
            _ssh_setup_done.discard((instance, "agy"))
            _ssh_setup_done.discard((instance, "vibe"))
    if not p.get("ip") or not instance:
        return
    ctrl = _ssh_control_path(p)
    if not os.path.exists(ctrl):
        return
    with contextlib.suppress(Exception):
        subprocess.run(
            [
                "ssh",
                "-oControlPath=" + ctrl,
                "-O",
                "exit",
                "-p",
                str(p.get("port", 22)),
                "root@" + p["ip"],
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
    with contextlib.suppress(OSError):
        os.unlink(ctrl)


def ssh(p, command):
    connect_timeout = int(p.get("_ssh_connect_timeout") or 8)
    opts = [
        "ssh",
        "-i",
        str(SSH_KEY),
        "-oIdentitiesOnly=yes",
        "-oBatchMode=yes",
        f"-oConnectTimeout={connect_timeout}",
        "-oServerAliveInterval=20",
        "-oStrictHostKeyChecking=accept-new",
        "-oUserKnownHostsFile=" + str(STATE / "known_hosts"),
        "-oHostKeyAlias=" + p["instance"],
    ]
    if not p.get("_ssh_no_mux") and not p.get("mcp_tunnel") and p.get("instance"):
        opts.extend([
            "-oControlMaster=auto",
            "-oControlPersist=60",
            "-oControlPath=" + _ssh_control_path(p),
        ])
    opts.extend([
        "-p", str(p.get("port", 22)),
        "root@" + p["ip"],
        command,
    ])
    return opts


def wait_ready(p, target=None):
    probe = "test -f /var/lib/ai-ready"
    if target:
        probe += ' && test "$(readlink -f /run/booted-system)" = ' + shlex.quote(target)
    poll_target = dict(p, _ssh_no_mux=True, _ssh_connect_timeout=3)
    t0 = time.monotonic()
    attempts = 0
    for _ in range(180):
        attempts += 1
        if (
            subprocess.run(
                ssh(poll_target, probe),
                stderr=subprocess.DEVNULL,
                timeout=20,
            ).returncode
            == 0
        ):
            ms = (time.monotonic() - t0) * 1000.0
            if ms >= 500:
                _perf_log("worker_timing", op="wait_ready", attempts=attempts, ms=ms)
            break
        time.sleep(1.5)
    else:
        raise TimeoutError("VM did not become ready")


def ready(p, archive=None):
    spec = specs.get(p.get("id"), {})
    _report("boot" if is_nixos(spec) else "setup")
    target = spec.get("targetSystem")
    if target:
        validate_target_system(target)
    if target and not spec.get("image"):
        wait_ready(p, target)
    else:
        wait_ready(p)
        if target:
            _report("system")
            # A store path alone permits substitution but no local build.
            command = f"""set -eu
if [ "$(readlink -f /run/booted-system)" != "{target}" ]; then
    nix-store --realise {target}
    nix-env --profile /nix/var/nix/profiles/system --set {target}
    {target}/bin/switch-to-configuration boot
    systemd-run --on-active=2s /run/current-system/sw/bin/systemctl reboot
fi"""
            subprocess.run(ssh(p, command), check=True, timeout=1800)
            wait_ready(p, target)
    if is_nixos(spec) and p.get("ipv6"):
        configure_ipv6(p)
    if archive:
        _report("unpack")
        command = (
            "cd /home/runner && "
            "if command -v pigz >/dev/null 2>&1; then "
            "runuser -u runner -- tar -I 'pigz -d' -xf - --no-same-owner; "
            "else runuser -u runner -- tar xzf - --no-same-owner; fi"
        )
        with worker_pipe(p, command, stdin=subprocess.PIPE) as proc:
            with proc.stdin:
                archive(proc.stdin)


@contextlib.contextmanager
def worker_pipe(p, command, **pipes):
    args = ssh(p, command)
    with subprocess.Popen(args, **pipes) as proc:
        timer = threading.Timer(7200, proc.kill)
        timer.start()
        try:
            yield proc
            if proc.wait():
                raise subprocess.CalledProcessError(proc.returncode, args)
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()


@contextlib.contextmanager
def backup(p):
    # Stop leftover user processes before copying SQLite journals and workspace.
    cmd = """set -e
# Allow writers to flush before forcing termination. Never archive live writers.
wait_for_exit() {
    for attempt in 1 2 3 4 5; do
        pgrep -u runner >/dev/null || {
            [ "$?" = 1 ] && return 0
            return 1
        }
        sleep 1
    done
    return 1
}
pkill -TERM -u runner || true
if ! wait_for_exit; then
    pkill -KILL -u runner || true
    wait_for_exit || { echo "Worker processes still active" >&2; exit 1; }
fi
cd /home/runner
runuser -u runner -- mkdir -p worktrees .gemini .agy-chats .vibe-chats
COMPRESS='gzip -1'
if command -v pigz >/dev/null 2>&1; then
    COMPRESS='pigz -1'
fi
runuser -u runner -- tar -I "$COMPRESS" --hard-dereference --exclude='.codex/auth.json*' --exclude='antigravity-oauth-token*' --exclude='.vibe-chats/*/.env*' --exclude='oidc_tokens*' --exclude='mcp_oauth_tokens*' --exclude='auth_mechanism.json' -cf - workspace worktrees .codex .gemini .agy-chats .vibe-chats"""
    with worker_pipe(p, cmd, stdout=subprocess.PIPE) as proc:
        yield proc.stdout


def directory(chat_id):
    if chat_id == "main":
        return "/home/runner/workspace"
    if not chat_id or not all(c in "0123456789abcdef" for c in chat_id):
        raise ValueError("Invalid chat ID")
    return "/home/runner/worktrees/" + chat_id


# Runs as runner, never as root. Serialize Git setup only, not the ACP processes.
PREPARE = """
import fcntl, json, os, shutil, signal, sqlite3, subprocess, sys
from pathlib import Path
root = Path.cwd()
source = root / 'workspace'
trees = root / 'worktrees'
trees.mkdir(exist_ok=True)
lock = (root / '.worktrees.lock').open('a')
fcntl.flock(lock, fcntl.LOCK_EX)
cid = sys.argv[1]
target = trees / cid
branch = 'chat/' + cid

def git(repo, *args, data=None):
    return subprocess.check_output(['git', '-C', repo, *args], input=data).strip().decode()

def git_quiet(repo, *args):
    return subprocess.run(['git', '-C', repo, *args],
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)

def base_ref(repo):
    cur = git_quiet(repo, 'symbolic-ref', '--quiet', '--short', 'HEAD')
    if cur.returncode != 0:
        return 'HEAD'
    name = cur.stdout.strip()
    remote = git_quiet(repo, 'config', '--get', 'branch.' + name + '.remote')
    merge = git_quiet(repo, 'config', '--get', 'branch.' + name + '.merge')
    if remote.returncode == 0 and merge.returncode == 0:
        r, m = remote.stdout.strip(), merge.stdout.strip()
        if r and r != '.' and m:
            env = dict(os.environ, GIT_TERMINAL_PROMPT='0', SSH_ASKPASS_REQUIRE='never')
            try:
                proc = subprocess.Popen(
                    ['git', '-C', repo, 'fetch', '--quiet', '--no-tags', r, m],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, env=env, start_new_session=True)
                try:
                    proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait()
            except OSError:
                pass
    up = git_quiet(repo, 'rev-parse', '--verify', '--quiet', '--symbolic-full-name', '@{upstream}')
    if up.returncode == 0:
        ref = up.stdout.strip()
        if subprocess.call(['git', '-C', repo, 'merge-base', '--is-ancestor', 'HEAD', ref],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0:
            return ref
    return 'HEAD'

def overlay_dirty(src_repo, dst_repo, skip_top=()):
    raw = subprocess.check_output(
        ['git', '-C', src_repo, 'status', '--porcelain=v1', '-z', '--untracked-files=all']
    )
    tokens = raw.split(b'\\0')
    i = 0
    while i < len(tokens):
        entry = tokens[i]
        i += 1
        if len(entry) < 4:
            continue
        xy = entry[:2].decode('ascii', 'replace')
        rel = entry[3:].decode('utf-8', 'surrogateescape')
        old_rel = None
        if 'R' in xy or 'C' in xy:
            if i < len(tokens):
                old_rel = tokens[i].decode('utf-8', 'surrogateescape')
                i += 1
        for candidate in (old_rel, rel):
            if not candidate:
                continue
            parts = Path(candidate).parts
            if not parts or parts[0] in skip_top or '.git' in parts or '..' in parts:
                continue
            src = src_repo / candidate
            dst = dst_repo / candidate
            if src.is_symlink():
                dst.parent.mkdir(parents=True, exist_ok=True)
                if dst.is_symlink() or dst.is_file():
                    dst.unlink()
                elif dst.is_dir():
                    shutil.rmtree(dst)
                os.symlink(os.readlink(src), dst)
            elif src.is_file():
                dst.parent.mkdir(parents=True, exist_ok=True)
                if dst.is_dir() and not dst.is_symlink():
                    shutil.rmtree(dst)
                elif dst.is_symlink():
                    dst.unlink()
                shutil.copy2(src, dst)
            elif not src.exists():
                if dst.is_symlink() or dst.is_file():
                    dst.unlink()
                elif dst.is_dir():
                    shutil.rmtree(dst)

def checkout(repo, path, fork_repo=None, skip_top=()):
    if (path / '.git').exists():
        git(path, 'rev-parse', '--git-dir')
        return
    if not (repo / '.git').exists():
        git(repo, 'init', '-q')
    if subprocess.call(['git', '-C', repo, 'rev-parse', '--verify', '--quiet', 'HEAD'],
                       stdout=subprocess.DEVNULL):
        # Seed an unborn branch without staging or committing any user's files.
        tree = git(repo, 'mktree', data=b'')
        commit = git(repo, '-c', 'user.name=Controller', '-c', 'user.email=controller@localhost',
                     'commit-tree', tree, '-m', 'Initialize workspace')
        git(repo, 'update-ref', 'HEAD', commit, '0' * len(commit))
    if git(repo, 'branch', '--list', branch):
        git(repo, 'worktree', 'add', str(path), branch)
    elif (fork_repo and (fork_repo / '.git').exists()
          and subprocess.call(['git', '-C', fork_repo, 'rev-parse', '--verify', '--quiet', 'HEAD'],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0):
        start = git(fork_repo, 'rev-parse', 'HEAD')
        git(repo, 'worktree', 'add', '--no-track', '-b', branch, str(path), start)
        overlay_dirty(fork_repo, path, skip_top=skip_top)
    else:
        git(repo, 'worktree', 'add', '--no-track', '-b', branch, str(path), base_ref(repo))

def copy_agy_profile(src_cid, dst_cid):
    agy_src = root / '.agy-chats' / src_cid / '.gemini' / 'antigravity-cli'
    if not agy_src.is_dir():
        return
    dst_home = root / '.agy-chats' / dst_cid
    agy_dst = dst_home / '.gemini' / 'antigravity-cli'
    os.umask(0o077)
    if agy_dst.exists():
        shutil.rmtree(agy_dst)
    agy_dst.mkdir(parents=True, mode=0o700, exist_ok=True)
    os.chmod(dst_home, 0o700)
    skip_dirs = {'daemon', 'crashes', 'persistent_terminals', 'builtin'}
    for dirpath, dirs, files in os.walk(agy_src):
        dirs[:] = [d for d in dirs if d not in skip_dirs]
        rel_dir = Path(dirpath).relative_to(agy_src)
        out_dir = agy_dst / rel_dir
        out_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
        for fname in files:
            if fname.startswith('antigravity-oauth-token') or fname.endswith(('.lock', '.sock', '-wal', '-shm')):
                continue
            src_f = Path(dirpath) / fname
            dst_f = out_dir / fname
            if src_f.is_symlink():
                os.symlink(os.readlink(src_f), dst_f)
            elif not src_f.is_file():
                continue
            elif fname.endswith('.db'):
                try:
                    src_conn = sqlite3.connect(str(src_f))
                    dst_conn = sqlite3.connect(str(dst_f))
                    try:
                        src_conn.backup(dst_conn)
                    finally:
                        dst_conn.close()
                        src_conn.close()
                except sqlite3.Error:
                    if dst_f.exists():
                        dst_f.unlink()
                    shutil.copy2(src_f, dst_f)
            else:
                shutil.copy2(src_f, dst_f)

def copy_vibe_profile(src_cid, dst_cid):
    vibe_src = root / '.vibe-chats' / src_cid
    if not vibe_src.is_dir():
        return
    vibe_dst = root / '.vibe-chats' / dst_cid
    os.umask(0o077)
    if vibe_dst.exists():
        shutil.rmtree(vibe_dst)
    vibe_dst.mkdir(parents=True, mode=0o700, exist_ok=True)
    os.chmod(vibe_dst, 0o700)
    skip_dirs = {'crash-reports', 'tmp', 'cache'}
    for dirpath, dirs, files in os.walk(vibe_src):
        dirs[:] = [d for d in dirs if d not in skip_dirs]
        rel_dir = Path(dirpath).relative_to(vibe_src)
        out_dir = vibe_dst / rel_dir
        out_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
        for fname in files:
            if (
                fname.startswith(('.env', 'oidc_tokens', 'mcp_oauth_tokens'))
                or fname == 'auth_mechanism.json'
                or fname.endswith(('.lock', '.sock', '-wal', '-shm'))
            ):
                continue
            src_f = Path(dirpath) / fname
            dst_f = out_dir / fname
            if src_f.is_symlink():
                os.symlink(os.readlink(src_f), dst_f)
            elif not src_f.is_file():
                continue
            elif fname.endswith(('.db', '.sqlite', '.sqlite3')):
                try:
                    src_conn = sqlite3.connect(str(src_f))
                    dst_conn = sqlite3.connect(str(dst_f))
                    try:
                        src_conn.backup(dst_conn)
                    finally:
                        dst_conn.close()
                        src_conn.close()
                except sqlite3.Error:
                    if dst_f.exists():
                        dst_f.unlink()
                    shutil.copy2(src_f, dst_f)
            else:
                shutil.copy2(src_f, dst_f)

if not (source / '.git').exists():
    git(source, 'init', '-q')
payload = json.loads(sys.argv[2]) if len(sys.argv) > 2 else []
repos = payload[0] if len(payload) > 0 else {}
mode = payload[1] if len(payload) > 1 else 'worktree'
fork_from = payload[2] if len(payload) > 2 else None
seed_agy = bool(payload[3]) if len(payload) > 3 else False
seed_vibe = bool(payload[4]) if len(payload) > 4 else False
if fork_from is not None and fork_from != 'main' and (
    not isinstance(fork_from, str) or not fork_from or not all(c in '0123456789abcdef' for c in fork_from)
):
    raise RuntimeError('Invalid fork source')
fork_root = (source if fork_from == 'main' else trees / fork_from) if fork_from else None
for name, spec in repos.items():
    path = source / name
    if path.is_symlink():
        raise RuntimeError('Repository path is a symlink')
    if not (path / '.git').is_dir():
        args = ['--branch', spec['branch']] if spec.get('branch') else []
        git(source, 'clone', *args, '--', spec['url'], name)
if cid != 'main' and mode == 'empty':
    if not (target / '.git').exists() and fork_root and fork_root.is_dir():
        shutil.copytree(fork_root, target, symlinks=True, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns('*.lock'))
    target.mkdir(exist_ok=True)
    if not (target / '.git').exists():
        git(target, 'init', '-q')
elif cid != 'main':
    nested_names = {child.name for child in source.iterdir()
                    if not child.is_symlink() and (child / '.git').is_dir()}
    checkout(source, target, fork_repo=fork_root, skip_top=nested_names)
    # Mark completion only after all nested repositories were checked out.
    marker = Path(git(target, 'rev-parse', '--absolute-git-dir')) / 'controller-ready'
    if not marker.exists():
        for child in source.iterdir():
            if not child.is_symlink() and (child / '.git').is_dir():
                nested = target / child.name
                if nested.is_symlink():
                    raise RuntimeError('Worktree path is a symlink')
                nested_fork = (fork_root / child.name) if fork_root else None
                checkout(child, nested, fork_repo=nested_fork)
        marker.touch()
if seed_agy and fork_from:
    copy_agy_profile(fork_from, cid)
if seed_vibe and fork_from:
    copy_vibe_profile(fork_from, cid)
"""


def connect(p, access=None, chat_id="main"):
    cwd = directory(chat_id)
    command = "cd /home/runner && runuser -u runner -- python3 -I -c "
    repos = specs.get(p.get("id"), {}).get("repositories", {})
    chat_meta = p.get("chats", {}).get(chat_id, {})
    mode = chat_meta.get("setup", "worktree")
    fork_info = chat_meta.get("fork") if not chat_meta.get("session") else None
    fork_from = fork_info.get("sourceChatId") if isinstance(fork_info, dict) else None
    seed_agy = bool(
        fork_from
        and p.get("auth") in ("google", "gemini-api-key")
        and fork_info.get("sourceAgent", "antigravity") == "antigravity"
    )
    seed_vibe = bool(
        fork_from
        and p.get("auth") in ("mistral", "mistral-api-key")
        and fork_info.get("sourceAgent", "vibe") == "vibe"
    )
    prepare_payload = [repos, mode, fork_from, seed_agy]
    if seed_vibe:
        prepare_payload.append(True)
    args = shlex.join([PREPARE, chat_id, json.dumps(prepare_payload)])
    tp0 = time.monotonic()
    subprocess.run(ssh(p, command + args),
                   check=True, timeout=300)
    prep_ms = (time.monotonic() - tp0) * 1000.0
    if prep_ms >= 200:
        _perf_log("worker_timing", op="ssh_prepare", ms=prep_ms)

    if p.get("auth") == "chatgpt":
        if not access:
            raise ValueError("Missing ChatGPT login")
        key = access
        # The worker gets only an access token over SSH stdin. Never sync the
        # managed account cache or pass any token via process arguments.
        script = """
        set -eu
        umask 077
        exec 9>"$CODEX_HOME/auth.lock"
        flock -s 9
        auth=$(mktemp "$CODEX_HOME/auth.json.XXXXXXXX")
        trap 'rm -f -- "$auth"; flock -n -x 9 && rm -f -- "$CODEX_HOME/auth.json"' EXIT
        IFS= read -r credential
        printf '%s\\n' "$credential" > "$auth"
        mv -Tf -- "$auth" "$CODEX_HOME/auth.json"
        unset credential
        /usr/local/bin/codex-acp
        """
    elif p.get("auth") in ("google", "gemini-api-key"):
        inst = p.get("instance")
        setup_key = (inst, "agy") if inst else None
        with _ssh_setup_lock:
            need_setup = setup_key is None or setup_key not in _ssh_setup_done
        if need_setup:
            setup = "flock /run/agy-install.lock sh -c " + shlex.quote(AGY_SETUP)
            ts0 = time.monotonic()
            subprocess.run(ssh(p, setup), check=True, timeout=300)
            setup_ms = (time.monotonic() - ts0) * 1000.0
            if setup_ms >= 200:
                _perf_log("worker_timing", op="agy_setup", ms=setup_ms)
            if setup_key is not None:
                with _ssh_setup_lock:
                    _ssh_setup_done.add(setup_key)
        extra_allow = []
        if p.get("mcp_tunnel"):
            extra_allow.append("mcp(ai_controller/*)")
        for rule in p.get("agyAllowRules") or []:
            if isinstance(rule, str) and rule and rule not in extra_allow:
                extra_allow.append(rule)
        extra_env = (
            "AGY_EXTRA_ALLOW_RULES=" + shlex.quote(json.dumps(extra_allow)) + " "
            if extra_allow
            else ""
        )
        script = "export HOME=" + shlex.quote("/home/runner/.agy-chats/" + chat_id) + """
        set -eu
        umask 077
        dir="$HOME/.gemini/antigravity-cli"
        mkdir -p "$dir"
        """ + extra_env + "python3 -I -c " + shlex.quote(AGY_SANDBOX_SETTINGS) + """ "$dir/settings.json" "$PWD" /home/runner/workspace </dev/null
        token="$dir/antigravity-oauth-token"
        trap 'rm -f -- "$token" "$token-unified" "$token-unified-session"' EXIT
        rm -f -- "$token" "$token-unified" "$token-unified-session"
        """
        if p["auth"] == "google":
            if not access:
                raise ValueError("Missing Google login")
            key = access
            script += """
            read -r mode credential
            case "$mode" in
                unified) target="$token-unified" ;;
                legacy) target="$token" ;;
                *) exit 1 ;;
            esac
            printf %s "$credential" | base64 -d > "$target"
            unset credential
            if [ "$mode" = unified ]; then touch "$token-unified-session"; fi
            """
        else:
            key = secret("gemini")
            script += "IFS= read -r GEMINI_API_KEY && export GEMINI_API_KEY\n"
        if p.get("permissionMode") == "bypass":
            script += "/usr/local/bin/agy acp --dangerously-skip-permissions"
        else:
            script += "/usr/local/bin/agy acp"
    elif p.get("auth") in ("mistral", "mistral-api-key"):
        inst = p.get("instance")
        setup_key = (inst, "vibe") if inst else None
        with _ssh_setup_lock:
            need_setup = setup_key is None or setup_key not in _ssh_setup_done
        if need_setup:
            setup = "flock /run/vibe-install.lock sh -c " + shlex.quote(VIBE_SETUP)
            ts0 = time.monotonic()
            subprocess.run(ssh(p, setup), check=True, timeout=300)
            setup_ms = (time.monotonic() - ts0) * 1000.0
            if setup_ms >= 200:
                _perf_log("worker_timing", op="vibe_setup", ms=setup_ms)
            if setup_key is not None:
                with _ssh_setup_lock:
                    _ssh_setup_done.add(setup_key)
        script = (
            "export VIBE_HOME="
            + shlex.quote("/home/runner/.vibe-chats/" + chat_id)
            + """
        export VIBE_TEST_DISABLE_KEYRING=1
        export PYTHON_KEYRING_BACKEND=keyring.backends.fail.Keyring
        export VIBE_ENABLE_TELEMETRY=false
        export VIBE_ENABLE_UPDATE_CHECKS=false
        export VIBE_ENABLE_AUTO_UPDATE=false
        export VIBE_DEFAULT_APPROVAL_POLICY=smart-approve
        set -eu
        umask 077
        mkdir -p "$VIBE_HOME"
        trap 'rm -f -- "$VIBE_HOME/.env" "$VIBE_HOME/oidc_tokens.json" "$VIBE_HOME/oidc_tokens.json.lock" "$VIBE_HOME/auth_mechanism.json"' EXIT
        rm -f -- "$VIBE_HOME/.env" "$VIBE_HOME/oidc_tokens.json" "$VIBE_HOME/oidc_tokens.json.lock" "$VIBE_HOME/auth_mechanism.json"
        """
        )
        if p["auth"] == "mistral":
            if not access:
                raise ValueError("Missing Mistral Vibe login")
            key = access
            script += (
                "IFS= read -r credential\n"
                "VIBE_CRED_B64=\"$credential\" python3 -I -c "
                + shlex.quote(VIBE_WRITE_CREDS)
                + " \"$VIBE_HOME\" </dev/null\n"
                "unset credential\n"
                "export VIBE_TOKEN_STORE=file\n"
                "/usr/local/bin/vibe-acp\n"
            )
        else:
            key = secret("mistral")
            script += (
                "IFS= read -r MISTRAL_API_KEY && export MISTRAL_API_KEY\n"
                "export VIBE_TOKEN_STORE=memory\n"
                "/usr/local/bin/vibe-acp\n"
            )
    else:
        key = secret("openai")
        script = "IFS= read -r CODEX_API_KEY && export CODEX_API_KEY && exec /usr/local/bin/codex-acp"
    cmd = (
        f"cd {cwd} && exec runuser -u runner -- env HOME=/home/runner CODEX_HOME=/home/runner/.codex PATH=/run/current-system/sw/bin:/usr/local/bin:/usr/bin:/bin /bin/sh -c "
        + shlex.quote(script)
    )
    ssh_cmd = ssh(p, cmd)
    tunnel = p.get("mcp_tunnel")
    if tunnel and isinstance(ssh_cmd, list):
        remote_port, local_port = tunnel
        ssh_cmd = [
            *ssh_cmd[:-2],
            "-R",
            f"127.0.0.1:{remote_port}:127.0.0.1:{local_port}",
            "-oExitOnForwardFailure=no",
            *ssh_cmd[-2:],
        ]
    proc = subprocess.Popen(
        ssh_cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
    )
    proc.stdin.write(key + "\n")
    return proc


def remove(p):
    _close_ssh_master(p)
    s = find(p)
    if s:
        if s["id"] != p["vm"]:
            raise ValueError("VM identity mismatch")
        cloud("DELETE", "/" + str(p["vm"]))
    for _ in range(40):
        if not find(p):
            return
        time.sleep(3)
    raise TimeoutError("VM deletion pending")


def workspace_idle(p):
    """Age on the VM's own clock. Directory ctime covers deletes and renames."""
    cmd = """cd /home/runner/workspace && runuser -u runner -- python3 -I -c '
import os, time
def fail(exc):
    raise exc
latest = os.lstat(".").st_ctime
def entries():
    yield from os.walk(".", onerror=fail)
    if os.path.isdir("../worktrees"):
        yield from os.walk("../worktrees", onerror=fail)
for parent, dirs, names in entries():
    for name in dirs + names:
        entry = os.lstat(os.path.join(parent, name))
        latest = max(latest, entry.st_ctime)
print(max(0, int(time.time() - latest)))
'"""
    return int(subprocess.check_output(ssh(p, cmd), timeout=45))


def _wait_ram_installer(builder, instance):
    # Require this instance’s RAM installer and a completely unmounted disk.
    probe = (f"grep -qw ai_instance={shlex.quote(instance)} /proc/cmdline && "
             'test -b /dev/sda && mounts=$(lsblk -nr -o MOUNTPOINT /dev/sda) '
             '&& test -z "$mounts"')
    poll_target = dict(builder, _ssh_no_mux=True, _ssh_connect_timeout=3)
    for _ in range(120):
        if subprocess.run(ssh(poll_target, probe), stderr=subprocess.DEVNULL,
                          timeout=20).returncode == 0:
            return probe
        time.sleep(1.5)
    raise TimeoutError("RAM installer unavailable or disk mounted")


def write_image(builder, path, key, instance):
    probe = _wait_ram_installer(builder, instance)
    _report("image")
    script = """set -euo pipefail
gzip -dc | dd of=/dev/sda bs=4M conv=fsync
partprobe /dev/sda
udevadm settle
mkdir -p /mnt
mount /dev/sda1 /mnt
install -Dm600 /var/lib/ai-controller.nft /mnt/var/lib/ai-controller.nft
install -d -m700 /mnt/root/.ssh
printf '%s\\n' """ + shlex.quote(key) + """ > /mnt/root/.ssh/authorized_keys
chmod 600 /mnt/root/.ssh/authorized_keys
umount /mnt
sync"""
    script = probe + " || exit 1\n" + script
    with open(path, "rb") as stream:
        subprocess.run(ssh(builder, "bash -c " + shlex.quote(script)),
                       stdin=stream, check=True, timeout=3600)


def install_system(builder, target, key, instance):
    validate_target_system(target)
    probe = _wait_ram_installer(builder, instance)
    _report("system")
    script = f"""set -euo pipefail
wipefs -a /dev/sda
parted -s /dev/sda -- mklabel msdos mkpart primary ext4 1MiB 100% set 1 boot on
partprobe /dev/sda
udevadm settle
mkfs.ext4 -F -L nixos -E nodiscard,lazy_itable_init=1,lazy_journal_init=1 /dev/sda1
udevadm settle
mkdir -p /mnt
chmod 755 /mnt
mount /dev/sda1 /mnt
mkdir -p /mnt/tmp
chmod 1777 /mnt/tmp
export TMPDIR=/mnt/tmp
NIX_REMOTE= nix-store --store /mnt --option max-substitution-jobs 32 --option http-connections 64 --extra-substituters 'auto?trusted=1' --realise {shlex.quote(target)}
NIX_REMOTE= nixos-install --root /mnt --system {shlex.quote(target)} --no-channel-copy --no-root-passwd
install -Dm600 /var/lib/ai-controller.nft /mnt/var/lib/ai-controller.nft
install -d -m700 /mnt/root/.ssh
printf '%s\\n' {shlex.quote(key)} > /mnt/root/.ssh/authorized_keys
chmod 600 /mnt/root/.ssh/authorized_keys
umount -R /mnt
sync"""
    script = probe + " || exit 1\n" + script
    subprocess.run(ssh(builder, "bash -c " + shlex.quote(script)),
                   check=True, timeout=3600)


def _worker_ipv6(raw):
    """Validate Hetzner public_net.ipv6.ip and return host '<addr>/<prefix>'."""
    if not raw:
        return None
    if not isinstance(raw, str):
        raise ValueError("Expected public worker IPv6")
    if "/" in raw:
        net = ipaddress.IPv6Network(raw, strict=False)
        if not net.is_global or net.is_multicast or net.prefixlen > 64:
            raise ValueError("Expected public worker IPv6 /64")
        addr = ipaddress.IPv6Address(raw.split("/", 1)[0])
        if addr == net.network_address:
            addr = ipaddress.IPv6Address(int(net.network_address) + 1)
        return f"{addr}/{net.prefixlen}"
    ip = ipaddress.IPv6Address(raw)
    if not ip.is_global or ip.is_multicast:
        raise ValueError("Expected public worker IPv6")
    if int(ip) & ((1 << 64) - 1) == 0:
        ip = ipaddress.IPv6Address(int(ip) + 1)
    return f"{ip}/64"


def configure_ipv6(p):
    ipv6 = _worker_ipv6(p.get("ipv6"))
    if not ipv6:
        return
    cmd = f"""set -eu
iface=$(ip -4 route show default | awk 'NR==1 {{for(i=1;i<=NF;i++) if($i=="dev") {{print $(i+1); exit}}}}')
[ -n "$iface" ]
mkdir -p /run/systemd/network/10-public.network.d
cat > /run/systemd/network/10-public.network.d/10-ipv6.conf <<'EOF'
[Address]
Address={ipv6}

[Route]
Gateway=fe80::1
EOF
networkctl reload
for _ in $(seq 1 30); do
    if ip -6 addr show dev "$iface" scope global | grep -q inet6 \\
        && ! ip -6 addr show dev "$iface" scope global | grep -q tentative \\
        && ip -6 route show default dev "$iface" | grep -q default; then
        exit 0
    fi
    sleep 0.2
done
"""
    subprocess.run(ssh(p, cmd), check=True, timeout=30)


def address(p, server):
    spec = specs.get(p["id"], {})
    if not is_nixos(spec):
        return server["public_net"]["ipv4"]["ip"]
    for _ in range(30):
        net = server["public_net"]
        if server["id"] != p["vm"]:
            raise ValueError("Unexpected worker network or identity")
        ipv6_info = net.get("ipv6")
        ipv6 = _worker_ipv6(ipv6_info.get("ip") if isinstance(ipv6_info, dict) else ipv6_info)
        if net.get("ipv4") and net["ipv4"].get("ip"):
            ip = ipaddress.IPv4Address(net["ipv4"]["ip"])
            if not ip.is_global or ip.is_multicast:
                raise ValueError("Expected public worker IPv4")
            if ipv6:
                p["ipv6"] = ipv6
            else:
                p.pop("ipv6", None)
            return str(ip)
        time.sleep(2)
        server = cloud("GET", "/" + str(p["vm"]))["server"]
    raise TimeoutError("Public worker IPv4 unavailable")


def install(p):
    spec = specs[p["id"]]
    if spec.get("targetSystem") and not spec.get("image"):
        validate_target_system(spec["targetSystem"])
    instance = p["instance"]
    bootstrap = dict(p, instance="bootstrap-" + instance, _ssh_no_mux=True, _ssh_connect_timeout=3)
    _report("bootstrap")
    probe = 'test "$(cat /etc/ai-instance)" = ' + shlex.quote(instance)
    for _ in range(120):
        if subprocess.run(ssh(bootstrap, probe), stderr=subprocess.DEVNULL,
                          timeout=20).returncode == 0:
            break
        time.sleep(1.5)
    else:
        raise TimeoutError("IPv4 bootstrap SSH unavailable")
    _report("installer")
    key = " ".join(SSH_KEY.with_suffix(".pub").read_text().split()[:2])
    args = shlex.join([key.split()[1], instance, controller_address(spec)])
    command = (probe + " && tar --no-same-owner --no-overwrite-dir -xf - -C / && "
               "systemd-run --on-active=1s /bin/bash /root/ai-launch " + args)
    with open(spec["installer"], "rb") as stream:
        subprocess.run(ssh(bootstrap, command), stdin=stream, timeout=1800, check=True)
    installer = dict(p, instance="installer-" + instance, port=2222)
    if spec.get("targetSystem") and not spec.get("image"):
        install_system(installer, spec["targetSystem"], key, instance)
        if snapshot_enabled(spec):
            create_snapshot(p, spec, installer)
            return
    else:
        write_image(installer, spec["image"], key, instance)
    subprocess.run(ssh(installer, "systemctl reboot --no-block"), check=True, timeout=30)


SYNC_SECRETS = """
import base64, json, os, shutil, sys
from pathlib import Path
os.umask(0o077)
root = Path('/home/runner/.secrets')
root.mkdir(mode=0o700, exist_ok=True)
os.chmod(root, 0o700)
items = json.load(sys.stdin)
keep = set()
for name, encoded in items.items():
    if '/' in name or '\\\\' in name or name in ('', '.', '..') or '..' in name:
        raise ValueError('Invalid secret name')
    data = base64.b64decode(encoded)
    tmp = root / ('.tmp-' + name + '-' + str(os.getpid()))
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, 'wb') as out:
            out.write(data)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    os.chmod(tmp, 0o600)
    os.replace(tmp, root / name)
    os.chmod(root / name, 0o600)
    keep.add(name)
for child in root.iterdir():
    if child.name not in keep:
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink(missing_ok=True)
"""


def sync_secrets(p, secret_map):
    """Push granted secrets to /home/runner/.secrets (0600) over SSH stdin."""
    payload = json.dumps(
        {name: base64.b64encode(data).decode("ascii") for name, data in secret_map.items()}
    )
    cmd = "runuser -u runner -- python3 -I -c " + shlex.quote(SYNC_SECRETS)
    subprocess.run(
        ssh(p, cmd),
        input=payload,
        text=True,
        check=True,
        stdout=subprocess.DEVNULL,
        timeout=60,
    )


SYNC_CHAT_SECRETS = """
import base64, json, os, shutil, sys
from pathlib import Path
os.umask(0o077)
cid = sys.argv[1]
if cid != 'main' and (not cid or len(cid) > 64 or not all(c in '0123456789abcdef' for c in cid)):
    raise ValueError('Invalid chat ID')
base = Path('/home/runner/.chat-secrets')
if base.is_symlink():
    raise ValueError('Invalid chat secrets base')
root = base / cid
items = json.load(sys.stdin)
if not items:
    if root.is_symlink() or root.is_file():
        root.unlink(missing_ok=True)
    elif root.is_dir():
        shutil.rmtree(root)
    sys.exit(0)
base.mkdir(mode=0o700, exist_ok=True)
os.chmod(base, 0o700)
if root.is_symlink() or root.is_file():
    root.unlink(missing_ok=True)
root.mkdir(mode=0o700, exist_ok=True)
os.chmod(root, 0o700)
keep = set()
for name, encoded in items.items():
    if '/' in name or '\\\\' in name or name in ('', '.', '..') or '..' in name:
        raise ValueError('Invalid secret name')
    data = base64.b64decode(encoded)
    tmp = root / ('.tmp-' + name + '-' + str(os.getpid()))
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, 'wb') as out:
            out.write(data)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    os.chmod(tmp, 0o600)
    os.replace(tmp, root / name)
    os.chmod(root / name, 0o600)
    keep.add(name)
for child in root.iterdir():
    if child.name not in keep:
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink(missing_ok=True)
"""


def sync_chat_secrets(p, chat_id, secret_map):
    """Push or remove chat-scoped secrets in /home/runner/.chat-secrets/<chat_id> (0600) over SSH stdin."""
    if chat_id != "main" and (
        not isinstance(chat_id, str)
        or not chat_id
        or len(chat_id) > 64
        or not all(c in "0123456789abcdef" for c in chat_id)
    ):
        raise ValueError("Invalid chat ID")
    payload = json.dumps(
        {name: base64.b64encode(data).decode("ascii") for name, data in (secret_map or {}).items()}
    )
    cmd = (
        "runuser -u runner -- python3 -I -c "
        + shlex.quote(SYNC_CHAT_SECRETS)
        + " "
        + shlex.quote(chat_id)
    )
    subprocess.run(
        ssh(p, cmd),
        input=payload,
        text=True,
        check=True,
        stdout=subprocess.DEVNULL,
        timeout=60,
    )


RUN_ISOLATED_SCRIPT = """
import base64, json, os, re, shutil, signal, subprocess, sys, tempfile, threading, time
from pathlib import Path

os.umask(0o077)
payload = json.load(sys.stdin)
name = payload['name']
content = payload['content'].replace('\\r\\n', '\\n')
args = payload.get('args') or []
secrets_b64 = payload.get('secrets') or {}
cwd = payload.get('cwd') or '/home/runner/workspace'
if not os.path.isdir(cwd):
    cwd = '/home/runner/workspace'
if not os.path.isdir(cwd):
    cwd = '/'
timeout = max(5, min(3600, int(payload.get('timeout', 300))))
max_bytes = 256 * 1024

base = Path('/run/ai-scripts')
try:
    base.mkdir(mode=0o700, exist_ok=True)
    os.chmod(base, 0o700)
except OSError:
    base = Path('/tmp/ai-scripts')
    base.mkdir(mode=0o700, exist_ok=True)
    os.chmod(base, 0o700)

run_dir = Path(tempfile.mkdtemp(prefix='run-', dir=str(base)))
os.chmod(run_dir, 0o700)

def env_name(sname):
    tok = re.sub(r'[^A-Za-z0-9]+', '_', sname).strip('_').upper()
    if not tok or tok[0].isdigit():
        tok = 'S_' + tok
    return 'AI_SECRET_' + tok

def env_val(raw):
    if len(raw) > 64 * 1024 or b'\\x00' in raw:
        return None
    try:
        txt = raw.decode('utf-8')
    except UnicodeDecodeError:
        return None
    stripped = txt[:-1] if txt.endswith('\\n') else txt
    if stripped.endswith('\\r'):
        stripped = stripped[:-1]
    if '\\n' not in stripped and '\\r' not in stripped:
        return stripped
    return txt

def read_bounded(stream, limit, chunks, overflow):
    total = 0
    while True:
        chunk = stream.read(8192)
        if not chunk:
            break
        rem = limit - total
        if rem > 0:
            chunks.append(chunk[:rem])
            total += min(len(chunk), rem)
        if len(chunk) > rem:
            overflow[0] = True

started = time.monotonic()
try:
    sec_dir = run_dir / 'secrets'
    home_dir = run_dir / 'home'
    tmp_dir = run_dir / 'tmp'
    for sub in (sec_dir, home_dir, tmp_dir):
        sub.mkdir(mode=0o700)
        os.chmod(sub, 0o700)
    env = {
        'PATH': '/run/current-system/sw/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin',
        'HOME': str(home_dir),
        'TMPDIR': str(tmp_dir),
        'LANG': os.environ.get('LANG', 'C.UTF-8'),
        'AI_SECRETS_DIR': str(sec_dir),
        'AI_WORKSPACE_DIR': cwd,
        'AI_PROJECT_ID': str(payload.get('projectId', '')),
        'AI_PROJECT_NAME': str(payload.get('projectName', '')),
        'AI_CHAT_ID': str(payload.get('chatId', 'main')),
        'AI_SCRIPT_NAME': name,
        'AI_TARGET': 'worker',
        'GIT_CONFIG_COUNT': '1',
        'GIT_CONFIG_KEY_0': 'safe.directory',
        'GIT_CONFIG_VALUE_0': '*',
    }
    for key in ('SSL_CERT_FILE', 'NIX_SSL_CERT_FILE', 'TZ'):
        if key in os.environ:
            env[key] = os.environ[key]
    for sname, encoded in secrets_b64.items():
        if '/' in sname or '\\\\' in sname or sname in ('', '.', '..') or '..' in sname:
            raise ValueError('Invalid secret name')
        raw = base64.b64decode(encoded)
        dest = sec_dir / sname
        fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'wb') as out:
            out.write(raw)
        os.chmod(dest, 0o600)
        val = env_val(raw)
        if val is not None:
            env[env_name(sname)] = val
    script_path = run_dir / 'script'
    fd = os.open(script_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o700)
    with os.fdopen(fd, 'w', encoding='utf-8') as out:
        out.write(content)
    os.chmod(script_path, 0o700)
    cmd = [str(script_path), *args] if content.startswith('#!') else ['/bin/sh', str(script_path), *args]
    limit_props = []
    mem_max = payload.get('memoryMax')
    cpu_quota = payload.get('cpuQuota')
    tasks_max = payload.get('tasksMax')
    if mem_max:
        limit_props.extend(['-p', f'MemoryMax={mem_max}'])
    if cpu_quota:
        limit_props.extend(['-p', f'CPUQuota={cpu_quota}'])
    if tasks_max is not None:
        limit_props.extend(['-p', f'TasksMax={int(tasks_max)}'])
    if limit_props and shutil.which('systemd-run') and os.geteuid() == 0:
        cmd = ['systemd-run', '--quiet', '--scope', '--collect', *limit_props, '--', *cmd]
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    out_chunks, err_chunks = [], []
    out_over, err_over = [False], [False]
    t_out = threading.Thread(target=read_bounded, args=(proc.stdout, max_bytes, out_chunks, out_over), daemon=True)
    t_err = threading.Thread(target=read_bounded, args=(proc.stderr, max_bytes, err_chunks, err_over), daemon=True)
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
    result = {
        'exitCode': None if timed_out else proc.returncode,
        'timedOut': timed_out,
        'durationMs': duration_ms,
        'stdout': b''.join(out_chunks).decode('utf-8', errors='replace'),
        'stderr': b''.join(err_chunks).decode('utf-8', errors='replace'),
        'truncated': bool(out_over[0] or err_over[0]),
    }
    sys.stdout.write(json.dumps(result, ensure_ascii=False))
finally:
    shutil.rmtree(run_dir, ignore_errors=True)
"""


def run_isolated_script(p, script, secret_map, args=(), *, chat_id="main"):
    """Run a controller-defined script on the worker VM isolated from runner."""
    timeout = int(script.get("timeout", 300))
    payload = json.dumps(
        {
            "name": script["name"],
            "content": script["content"],
            "args": list(args),
            "secrets": {
                k: base64.b64encode(v).decode("ascii")
                for k, v in (secret_map or {}).items()
            },
            "cwd": directory(chat_id),
            "projectId": p.get("id", ""),
            "projectName": p.get("name", ""),
            "chatId": chat_id,
            "timeout": timeout,
            "memoryMax": script.get("memoryMax"),
            "cpuQuota": script.get("cpuQuota"),
            "tasksMax": script.get("tasksMax"),
        },
        ensure_ascii=False,
    )
    cmd = "python3 -I -c " + shlex.quote(RUN_ISOLATED_SCRIPT)
    proc = subprocess.run(
        ssh(p, cmd),
        input=payload,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout + 30,
    )
    if proc.returncode != 0:
        raise RuntimeError("Worker script execution failed")
    return json.loads(proc.stdout)


LIST_FILES = """
import json, os, sys
limit = int(sys.argv[1])
scope = sys.argv[2] if len(sys.argv) > 2 else ''
files = {}
truncated = False
worktrees = []
if os.path.isdir('worktrees'):
    for entry in sorted(os.listdir('worktrees')):
        full = os.path.join('worktrees', entry)
        if entry == '.git' or entry.startswith('.') or os.path.islink(full) or not os.path.isdir(full):
            continue
        worktrees.append(entry)
if scope == 'main':
    roots = [('workspace', '')]
elif scope and scope != 'all':
    roots = [(os.path.join('worktrees', scope), 'worktrees/' + scope)] if scope in worktrees else []
else:
    roots = [('workspace', '')]
    if os.path.isdir('worktrees'):
        roots.append(('worktrees', 'worktrees'))
for base, prefix in roots:
    if not os.path.isdir(base):
        continue
    for parent, dirs, names in os.walk(base, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d != '.git')
        rel_dir = os.path.relpath(parent, base)
        for name in sorted(names):
            full = os.path.join(parent, name)
            try:
                st = os.lstat(full)
            except OSError:
                continue
            if not os.path.isfile(full) or os.path.islink(full):
                continue
            rel = name if rel_dir == '.' else rel_dir + '/' + name
            key = (prefix + '/' + rel) if prefix else rel
            if '..' in key.split('/'):
                continue
            if len(files) >= limit:
                truncated = True
                break
            files[key] = {'size': st.st_size, 'mtime': st.st_mtime}
        if truncated:
            break
    if truncated:
        break
print(json.dumps({'files': files, 'truncated': truncated, 'worktrees': worktrees}))
"""


def list_workspace_files(p, limit=5000, scope=None):
    cmd = "cd /home/runner && runuser -u runner -- python3 -I -c " + shlex.quote(LIST_FILES) + " " + str(int(limit))
    if scope:
        cmd += " " + shlex.quote(scope)
    out = subprocess.check_output(ssh(p, cmd), text=True, timeout=60)
    return json.loads(out)


READ_FILE = """
import json, os, sys
rel = sys.argv[1]
limit = int(sys.argv[2])
parts = rel.split('/')
if not rel or rel.startswith('/') or any(seg in ('', '.', '..', '.git') for seg in parts):
    raise SystemExit(2)
if parts[0] == 'worktrees':
    base = os.path.realpath('/home/runner/worktrees')
    target = os.path.realpath(os.path.join('/home/runner', rel))
else:
    base = os.path.realpath('/home/runner/workspace')
    target = os.path.realpath(os.path.join(base, rel))
if not (target == base or target.startswith(base + os.sep)):
    raise SystemExit(2)
if not os.path.isfile(target):
    raise SystemExit(3)
size = os.path.getsize(target)
sys.stdout.buffer.write((json.dumps({'size': size}) + '\\n').encode('utf-8'))
sys.stdout.buffer.flush()
remaining = size if limit < 0 else min(size, limit)
with open(target, 'rb') as handle:
    while remaining > 0:
        chunk = handle.read(min(65536, remaining))
        if not chunk:
            break
        sys.stdout.buffer.write(chunk)
        remaining -= len(chunk)
"""


def read_workspace_file(p, rel_path, max_bytes=None):
    limit = -1 if max_bytes is None else int(max_bytes)
    cmd = (
        "runuser -u runner -- python3 -I -c "
        + shlex.quote(READ_FILE)
        + " "
        + shlex.quote(rel_path)
        + " "
        + str(limit)
    )
    proc = subprocess.run(ssh(p, cmd), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=120)
    if proc.returncode == 3:
        raise KeyError(rel_path)
    if proc.returncode != 0:
        raise ValueError("Invalid file path")
    header, _, data = proc.stdout.partition(b"\n")
    meta = json.loads(header.decode("utf-8"))
    return data, meta["size"]


def download_workspace_file(p, rel_path, output):
    cmd = (
        "runuser -u runner -- python3 -I -c "
        + shlex.quote(READ_FILE)
        + " "
        + shlex.quote(rel_path)
        + " -1"
    )
    with tempfile.TemporaryFile() as tmp:
        proc = subprocess.Popen(ssh(p, cmd), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        try:
            header = proc.stdout.readline()
            if not header:
                code = proc.wait(timeout=10)
                if code == 3:
                    raise KeyError(rel_path)
                raise ValueError("Invalid file path")
            meta = json.loads(header.decode("utf-8"))
            while True:
                chunk = proc.stdout.read(65536)
                if not chunk:
                    break
                tmp.write(chunk)
            code = proc.wait(timeout=30)
            if code == 3:
                raise KeyError(rel_path)
            if code != 0:
                raise ValueError("Download failed")
        finally:
            if proc.stdout:
                proc.stdout.close()
        tmp.seek(0)
        output(tmp, meta["size"])
