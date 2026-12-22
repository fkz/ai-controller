import hashlib
import ipaddress
import json
import os
from pathlib import Path
import subprocess
import shlex
import threading
import time
import urllib.request
import urllib.parse

SECRETS = Path(os.getenv("CREDENTIALS_DIRECTORY", ".secrets")).resolve()
STATE = Path(".state").resolve()
SSH_KEY = STATE / "worker"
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
    with urllib.request.urlopen(req, timeout=40) as response:
        return None if response.status == 204 else json.load(response)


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


def create(p):
    spec = specs.get(p["id"], {})
    setup = CODEX_SETUP + "\n" + ANTIGRAVITY_SETUP
    if spec.get("packages"):
        setup += "\n    apt-get install -y -- " + shlex.join(spec["packages"])
    boot = dict(image="ubuntu-24.04", user_data=BOOT.format(
        setup=setup, key=SSH_KEY.with_suffix(".pub").read_text().strip()))
    if spec.get("image"):
        boot = dict(image="ubuntu-24.04", firewalls=[dict(firewall=worker_firewall(spec["controllerAddress"]))],
                    public_net=dict(enable_ipv4=True, enable_ipv6=False),
                    user_data="#cloud-config\ndisable_root: false\nwrite_files:\n"
                              "  - path: /etc/ai-instance\n"
                              f"    content: '{p['instance']}'\n")
    return cloud(
        "POST",
        "",
        dict(
            name="ai-" + p["instance"],
            **boot,
            ssh_keys=[registered_key()],
            server_type=spec.get("serverType", os.getenv("SERVER_TYPE", "cx23")),
            location=spec.get("location", os.getenv("LOCATION", "fsn1")),
            labels={"ai-project": p["id"], "ai-instance": p["instance"]},
        ),
    )["server"]


def ssh(p, command):
    return [
        "ssh",
        "-i",
        str(SSH_KEY),
        "-oIdentitiesOnly=yes",
        "-oBatchMode=yes",
        "-oConnectTimeout=8",
        "-oServerAliveInterval=20",
        "-oStrictHostKeyChecking=accept-new",
        "-oUserKnownHostsFile=" + str(STATE / "known_hosts"),
        "-oHostKeyAlias=" + p["instance"],
        "-p", str(p.get("port", 22)),
        "root@" + p["ip"],
        command,
    ]


def ready(p, archive=None):
    for _ in range(90):
        if (
            subprocess.run(
                ssh(p, "test -f /var/lib/ai-ready"),
                stderr=subprocess.DEVNULL,
                timeout=20,
            ).returncode
            == 0
        ):
            break
        time.sleep(5)
    else:
        raise TimeoutError("VM did not become ready")
    if archive:
        with archive.open("rb") as f:
            subprocess.run(
                ssh(
                    p,
                    "cd /home/runner && runuser -u runner -- tar xzf - --no-same-owner",
                ),
                stdin=f,
                check=True,
                timeout=7200,
            )


def backup(p, folder):
    # Stop leftover user processes before copying SQLite journals and workspace.
    cmd = """set -e
pkill -KILL -u runner || true
cd /home/runner
runuser -u runner -- mkdir -p worktrees .gemini .agy-chats
runuser -u runner -- tar --hard-dereference --exclude='.codex/auth.json*' --exclude='antigravity-oauth-token*' -czf - workspace worktrees .codex .gemini .agy-chats"""
    with (folder / "state.tgz").open("wb") as f:
        subprocess.run(ssh(p, cmd), stdout=f, check=True, timeout=7200)


def directory(chat_id):
    if chat_id == "main":
        return "/home/runner/workspace"
    if not chat_id or not all(c in "0123456789abcdef" for c in chat_id):
        raise ValueError("Invalid chat ID")
    return "/home/runner/worktrees/" + chat_id


# Runs as runner, never as root. Serialize Git setup only, not the ACP processes.
PREPARE = """
import fcntl, json, subprocess, sys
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

def checkout(repo, path):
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
    else:
        git(repo, 'worktree', 'add', '-b', branch, str(path), 'HEAD')

if not (source / '.git').exists():
    git(source, 'init', '-q')
repos, mode = json.loads(sys.argv[2]) if len(sys.argv) > 2 else ({}, 'worktree')
for name, spec in repos.items():
    path = source / name
    if path.is_symlink():
        raise RuntimeError('Repository path is a symlink')
    if not (path / '.git').is_dir():
        args = ['--branch', spec['branch']] if spec.get('branch') else []
        git(source, 'clone', *args, '--', spec['url'], name)
if cid != 'main' and mode == 'empty':
    target.mkdir(exist_ok=True)
    if not (target / '.git').exists():
        git(target, 'init', '-q')
elif cid != 'main':
    checkout(source, target)
    # Mark completion only after all nested repositories were checked out.
    marker = Path(git(target, 'rev-parse', '--absolute-git-dir')) / 'controller-ready'
    if not marker.exists():
        for child in source.iterdir():
            if not child.is_symlink() and (child / '.git').is_dir():
                nested = target / child.name
                if nested.is_symlink():
                    raise RuntimeError('Worktree path is a symlink')
                checkout(child, nested)
        marker.touch()
"""


def connect(p, access=None, chat_id="main"):
    cwd = directory(chat_id)
    command = "cd /home/runner && runuser -u runner -- python3 -I -c "
    repos = specs.get(p.get("id"), {}).get("repositories", {})
    mode = p.get("chats", {}).get(chat_id, {}).get("setup", "worktree")
    args = shlex.join([PREPARE, chat_id, json.dumps([repos, mode])])
    subprocess.run(ssh(p, command + args),
                   check=True, timeout=300)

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
        # VMs created before the upgrade need the second CLI on first use.
        install = "set -eu\nexport DEBIAN_FRONTEND=noninteractive\n" + ANTIGRAVITY_SETUP
        subprocess.run(ssh(p, "flock /run/agy-install.lock sh -c " + shlex.quote(
            "test -x /usr/local/bin/agy && exit 0\n" + install)), check=True, timeout=300)
        script = "export HOME=" + shlex.quote("/home/runner/.agy-chats/" + chat_id) + """
        set -eu
        umask 077
        dir="$HOME/.gemini/antigravity-cli"
        mkdir -p "$dir"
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
        script += "/usr/local/bin/agy acp"
    else:
        key = secret("openai")
        script = "IFS= read -r CODEX_API_KEY && export CODEX_API_KEY && exec /usr/local/bin/codex-acp"
    cmd = (
        f"cd {cwd} && exec runuser -u runner -- env HOME=/home/runner CODEX_HOME=/home/runner/.codex PATH=/run/current-system/sw/bin:/usr/local/bin:/usr/bin:/bin /bin/sh -c "
        + shlex.quote(script)
    )
    proc = subprocess.Popen(
        ssh(p, cmd), stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
    )
    proc.stdin.write(key + "\n")
    return proc


def remove(p):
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


def write_image(builder, path, key, instance):
    # Require this instance’s RAM installer and a completely unmounted disk.
    probe = (f"grep -qw ai_instance={shlex.quote(instance)} /proc/cmdline && "
             'test -b /dev/sda && mounts=$(lsblk -nr -o MOUNTPOINT /dev/sda) '
             '&& test -z "$mounts"')
    for _ in range(60):
        if subprocess.run(ssh(builder, probe), stderr=subprocess.DEVNULL,
                          timeout=20).returncode == 0:
            break
        time.sleep(3)
    else:
        raise TimeoutError("RAM installer unavailable or disk mounted")
    script = """set -euo pipefail
gzip -dc | dd of=/dev/sda bs=4M conv=fsync
partprobe /dev/sda
udevadm settle
mkdir -p /mnt
mount /dev/sda1 /mnt
install -d -m700 /mnt/root/.ssh
printf '%s\\n' """ + shlex.quote(key) + """ > /mnt/root/.ssh/authorized_keys
chmod 600 /mnt/root/.ssh/authorized_keys
umount /mnt
sync"""
    script = probe + " || exit 1\n" + script
    with open(path, "rb") as stream:
        subprocess.run(ssh(builder, "bash -c " + shlex.quote(script)),
                       stdin=stream, check=True, timeout=3600)


def address(p, server):
    spec = specs.get(p["id"], {})
    if not spec.get("image"):
        return server["public_net"]["ipv4"]["ip"]
    for _ in range(30):
        net = server["public_net"]
        if server["id"] != p["vm"] or net.get("ipv6"):
            raise ValueError("Unexpected worker network or identity")
        if net.get("ipv4") and net["ipv4"].get("ip"):
            ip = ipaddress.IPv4Address(net["ipv4"]["ip"])
            if not ip.is_global or ip.is_multicast:
                raise ValueError("Expected public worker IPv4")
            return str(ip)
        time.sleep(2)
        server = cloud("GET", "/" + str(p["vm"]))["server"]
    raise TimeoutError("Public worker IPv4 unavailable")


def install(p):
    spec = specs[p["id"]]
    instance = p["instance"]
    bootstrap = dict(p, instance="bootstrap-" + instance)
    probe = 'test "$(cat /etc/ai-instance)" = ' + shlex.quote(instance)
    for _ in range(90):
        if subprocess.run(ssh(bootstrap, probe), stderr=subprocess.DEVNULL,
                          timeout=20).returncode == 0:
            break
        time.sleep(3)
    else:
        raise TimeoutError("IPv4 bootstrap SSH unavailable")
    key = " ".join(SSH_KEY.with_suffix(".pub").read_text().split()[:2])
    args = shlex.join([key.split()[1], instance])
    command = (probe + " && tar --no-same-owner --no-overwrite-dir -xf - -C / && "
               "systemd-run --on-active=3s /bin/bash /root/ai-launch " + args)
    with open(spec["installer"], "rb") as stream:
        subprocess.run(ssh(bootstrap, command), stdin=stream, timeout=1800, check=True)
    installer = dict(p, instance="installer-" + instance, port=2222)
    write_image(installer, spec["image"], key, instance)
    subprocess.run(ssh(installer, "systemctl reboot --no-block"), check=True, timeout=30)
