import hashlib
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
    apt-get install -y git npm
    npm install -g node@22
    export PATH=/usr/local/bin:$PATH
    npm install -g @openai/codex@0.178.0 @agentclientprotocol/codex-acp@2.16.1
    codex-acp --version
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


def create(p):
    return cloud(
        "POST",
        "",
        dict(
            name="ai-" + p["instance"],
            image="ubuntu-24.04",
            ssh_keys=[registered_key()],
            server_type=os.getenv("SERVER_TYPE", "cx23"),
            location=os.getenv("LOCATION", "fsn1"),
            labels={"ai-project": p["id"], "ai-instance": p["instance"]},
            user_data=BOOT.format(key=SSH_KEY.with_suffix(".pub").read_text().strip()),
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
        raise TimeoutError("VM bootstrap failed, inspect cloud-init logs")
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
runuser -u runner -- mkdir -p worktrees
runuser -u runner -- tar --hard-dereference --exclude='.codex/auth.json*' -czf - workspace worktrees .codex"""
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
import fcntl, subprocess, sys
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
if cid != 'main':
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
    subprocess.run(ssh(p, command + shlex.quote(PREPARE) + " " + chat_id),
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
    else:
        key = secret("openai")
        script = "IFS= read -r CODEX_API_KEY && export CODEX_API_KEY && exec /usr/local/bin/codex-acp"
    cmd = (
        f"cd {cwd} && exec runuser -u runner -- env HOME=/home/runner CODEX_HOME=/home/runner/.codex PATH=/usr/local/bin:/usr/bin:/bin /bin/sh -c "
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
