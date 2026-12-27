"""Immutable snapshots. The box only sees generated relative paths in SFTP commands."""

import hashlib
import json
import os
from pathlib import Path
import re
import contextlib
import io
import socket
import select
import subprocess
import tarfile
import tempfile
import uuid

BOX = os.getenv("STORAGE_BOX", "")
PREFIX = os.getenv("BOX_DIR", "ai-projects")
if not re.fullmatch("[a-zA-Z0-9_-]+", PREFIX):
    raise ValueError("Invalid BOX_DIR")


def check_config():
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*@[a-zA-Z0-9.-]+", BOX):
        raise ValueError("Set STORAGE_BOX=user@host")


def ssh_options():
    check_config()
    options = []
    if "CREDENTIALS_DIRECTORY" in os.environ:
        options = [
            "-i",
            os.environ["CREDENTIALS_DIRECTORY"] + "/storage-key",
            "-oIdentitiesOnly=yes",
            "-oUserKnownHostsFile="
            + os.environ["CREDENTIALS_DIRECTORY"]
            + "/known-hosts",
        ]
    return options


def transfer(folder, commands):
    subprocess.run(
        [
            "sftp",
            *ssh_options(),
            "-q",
            "-oStrictHostKeyChecking=yes",
            "-oBatchMode=yes",
            "-oConnectTimeout=12",
            "-oServerAliveInterval=20",
            "-P",
            "23",
            "-b",
            "-",
            BOX,
        ],
        cwd=folder,
        input="\n".join(commands) + "\n",
        text=True,
        check=True,
        stdout=subprocess.DEVNULL,
        timeout=7200,
    )


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def fetch(folder, remote, name, expected):
    transfer(folder, [f"get {remote} {name}"])
    path = folder / name
    if digest(path) != expected:
        raise ValueError("Storage Box checksum mismatch")
    return path


class SubsystemSocket:
    """Expose the channel methods Paramiko uses and preserve socket timeouts."""

    def __init__(self, sock):
        self.sock = sock
        self.send = sock.send
        self.recv = sock.recv
        self.close = sock.close


    def recv_ready(self):
        return bool(select.select([self.sock], [], [], 0)[0])

    def get_name(self):
        return "storage-box"


@contextlib.contextmanager
def session():
    # Keep OpenSSH's credential handling and host-key checks. Paramiko only
    # speaks the SFTP subsystem protocol over the already authenticated pipe.
    from paramiko import SFTPClient

    command = ["ssh", *ssh_options(), "-oStrictHostKeyChecking=yes",
               "-oBatchMode=yes", "-oConnectTimeout=12", "-oServerAliveInterval=20",
               "-p", "23", "-s", BOX, "sftp"]
    local, remote = socket.socketpair()
    with local, remote, subprocess.Popen(command, stdin=remote, stdout=remote) as proc:
        remote.close()
        local.settimeout(120)
        try:
            with SFTPClient(SubsystemSocket(local)) as client:
                yield client
            local.close()
            proc.wait(timeout=30)
            if proc.returncode:
                raise subprocess.CalledProcessError(proc.returncode, command)
        finally:
            if proc.poll() is None:
                proc.kill()


CHUNK = 256 * 1024


class CopyReader:
    def __init__(self, source, output=None):
        self.source = source
        self.output = output
        self.hash = hashlib.sha256()

    def read(self, size):
        data = self.source.read(size)
        if data:
            self.hash.update(data)
            if self.output is not None:
                self.output.write(data)
        return data

    def finish(self):
        while self.read(CHUNK):
            pass
        return self.hash.hexdigest()


def upload(box, path, source):
    with box.open(path, "wb", bufsize=CHUNK) as out:
        out.set_pipelined(True)
        return CopyReader(source, out).finish()


def index(box, dest, stream, checks):
    files = {}
    # Only generated names reach SFTP. Buffer small entries to skip duplicate
    # uploads. Large entries get a remote temporary name until their hash is known.
    with tarfile.open(fileobj=stream, mode="r|gz", bufsize=32768) as archive:
        for entry in archive:
            if not entry.isfile() or not entry.name.startswith(("workspace/", "worktrees/")):
                continue
            name = entry.name.removeprefix("workspace/")
            if ".git" in name.split("/") or ".." in name.split("/"):
                continue
            with archive.extractfile(entry) as src:
                if entry.size <= CHUNK:
                    data = src.read()
                    sha = hashlib.sha256(data).hexdigest()
                    if sha not in checks:
                        upload(box, f"{dest}/{sha}", io.BytesIO(data))
                else:
                    tmp = f"{dest}/file.tmp"
                    sha = upload(box, tmp, src)
                    if sha in checks:
                        box.remove(tmp)
                    else:
                        box.rename(tmp, f"{dest}/{sha}")
            checks[sha] = sha
            files[name] = dict(sha256=sha, size=entry.size)
    return files


def verify(box, path, expected, output=None):
    with box.open(path, "rb") as src:
        if CopyReader(src, output).finish() != expected:
            raise ValueError("Storage Box checksum mismatch")


def publish(source, project, history):
    base = f"{PREFIX}/{project['id']}"
    dest = f"{base}/{uuid.uuid4().hex}"
    checks = {}
    with session() as box:
        for directory in (PREFIX, base):
            try:
                box.mkdir(directory)
            except OSError:
                box.stat(directory)
        box.mkdir(dest)
        with session() as writer, writer.open(dest + "/state.tgz", "wb", bufsize=CHUNK) as out:
            out.set_pipelined(True)
            stream = CopyReader(source, out)
            files = index(box, dest, stream, checks)
            # TAR ends before gzip padding and trailer.
            state = checks["state.tgz"] = stream.finish()
        manifest = dict(project=project["id"], session=project.get("session"),
                        agent=project["agent"], files=files, history=history, state=state)
        checks["manifest.json"] = upload(
            box, dest + "/manifest.json", io.BytesIO(json.dumps(manifest).encode())
        )
        for name, sha in checks.items():
            verify(box, f"{dest}/{name}", sha)
    return dict(path=dest, state=state, files=files, manifest=checks["manifest.json"])


def restore(snapshot):
    def stream(output):
        with session() as box:
            verify(box, snapshot["path"] + "/state.tgz", snapshot["state"], output)
    return stream


def download(snapshot, name, output):
    item = snapshot["files"][name]
    sha = item["sha256"]
    with tempfile.TemporaryDirectory() as work:
        path = fetch(Path(work), snapshot["path"] + "/" + sha, sha, sha)
        with path.open("rb") as src:
            output(src, item["size"])


def read_file(snapshot, name, max_bytes=None):
    item = snapshot["files"][name]
    sha = item["sha256"]
    with tempfile.TemporaryDirectory() as work:
        path = fetch(Path(work), snapshot["path"] + "/" + sha, sha, sha)
        with path.open("rb") as src:
            data = src.read() if max_bytes is None else src.read(max_bytes)
        return data, item["size"]
