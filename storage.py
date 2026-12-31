"""Immutable snapshots. The box only sees generated relative paths in SFTP commands."""

import hashlib
import json
import os
from pathlib import Path
import re
import contextlib
import io
import socket
import stat
import select
import subprocess
import tarfile
import tempfile
import time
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
        self.size = 0

    def read(self, size):
        data = self.source.read(size)
        if data:
            self.hash.update(data)
            self.size += len(data)
            if self.output is not None:
                self.output.write(data)
        return data

    def finish(self, progress=None):
        while self.read(CHUNK):
            if progress:
                progress(self.size)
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


def read_ahead(src, reader, size, progress):
    # Paramiko's background producer can outlive the file when its queue
    # temporarily empties. Submit one bounded window in the calling thread
    # instead. Only use this internal hook for compatible Paramiko versions.
    block = getattr(src, "MAX_REQUEST_SIZE", None)
    if not isinstance(block, int) or block <= 0 or not hasattr(src, "_prefetch_thread"):
        return
    while size - reader.size > block:
        end = min(size, reader.size + 32 * block)
        chunks = [(pos, min(block, end - pos)) for pos in range(reader.size, end, block)]
        src._prefetching = True
        src._prefetch_done = False
        # The window itself is the limit. Waiting for replies inside this
        # call would deadlock because the same thread consumes the responses.
        src._prefetch_thread(chunks, None)
        while reader.size < end:
            if not reader.read(min(CHUNK, end - reader.size)):
                raise ValueError("Storage Box checksum mismatch (truncated file)")
            if progress:
                progress(reader.size)


def verify(box, path, expected, output=None, progress=None, size=None):
    with box.open(path, "rb") as src:
        reader = CopyReader(src, output)
        read_ahead(src, reader, src.stat().st_size if size is None else size, progress)
        # Read through EOF even if the remote file grew after the size check.
        if reader.finish(progress) != expected:
            raise ValueError("Storage Box checksum mismatch")


def snapshot_path(pid, path):
    return (re.fullmatch(r"[a-zA-Z0-9_-]+", pid)
            and re.fullmatch(re.escape(f"{PREFIX}/{pid}/") + r"[0-9a-f]{32}", path))


def remove_snapshot(box, pid, path):
    # Refuse links, nested directories and anything outside our on-disk format.
    if not snapshot_path(pid, path):
        raise ValueError("Invalid snapshot path")
    for directory in (PREFIX, f"{PREFIX}/{pid}", path):
        if not stat.S_ISDIR(box.lstat(directory).st_mode):
            raise ValueError("Unexpected snapshot directory")
    entries = box.listdir_attr(path)
    for entry in entries:
        if not stat.S_ISREG(entry.st_mode) or not re.fullmatch(
            r"state[.]tgz|manifest[.]json|file[.]tmp|[0-9a-f]{64}", entry.filename
        ):
            raise ValueError("Unexpected snapshot entry")
    for entry in entries:
        box.remove(f"{path}/{entry.filename}")
    box.rmdir(path)


def discard_failed(pid, path):
    try:
        with session() as box:
            remove_snapshot(box, pid, path)
    except Exception as exc:
        print("Failed backup cleanup deferred", path, type(exc).__name__, flush=True)


def prune(pid, snapshot, now):
    keep = [snapshot["path"], *snapshot.get("previous", [])]
    # Pre-retention directories have no success marker. Wait until three
    # committed snapshots are known before considering any unknown directory.
    if len(set(keep)) != 3 or not all(snapshot_path(pid, path) for path in keep):
        return
    base = f"{PREFIX}/{pid}"
    with session() as box:
        for entry in box.listdir_attr(base):
            path = f"{base}/{entry.filename}"
            if path in keep or not snapshot_path(pid, path) or not stat.S_ISDIR(entry.st_mode):
                continue
            if path != snapshot.get("expired") and entry.st_mtime > now - 86400:
                continue
            try:
                remove_snapshot(box, pid, path)
            except Exception as exc:
                print("Snapshot cleanup deferred", path, type(exc).__name__, flush=True)


def publish(source, project, history, report=None):
    base = f"{PREFIX}/{project['id']}"
    dest = f"{base}/{uuid.uuid4().hex}"
    with contextlib.ExitStack() as failure:
        snapshot = _publish(source, project, history, base, dest, failure, report)
        failure.pop_all()
        return snapshot


def _publish(source, project, history, base, dest, failure, report):
    t_start = time.monotonic()
    checks = {}
    if report:
        report("upload")
    with session() as box:
        for directory in (PREFIX, base):
            try:
                box.mkdir(directory)
            except OSError:
                box.stat(directory)
        box.mkdir(dest)
        failure.callback(discard_failed, project["id"], dest)
        t_up0 = time.monotonic()
        with session() as writer, writer.open(dest + "/state.tgz", "wb", bufsize=CHUNK) as out:
            out.set_pipelined(True)
            stream = CopyReader(source, out)
            files = index(box, dest, stream, checks)
            # TAR ends before gzip padding and trailer.
            state = checks["state.tgz"] = stream.finish()
        tar_upload_ms = (time.monotonic() - t_up0) * 1000.0
        if report:
            report("manifest")
        t_man0 = time.monotonic()
        manifest = dict(project=project["id"], session=project.get("session"),
                        agent=project["agent"], files=files, history=history, state=state)
        payload = json.dumps(manifest).encode()
        manifest_size = len(payload)
        checks["manifest.json"] = upload(box, dest + "/manifest.json", io.BytesIO(payload))
        del payload
        manifest_ms = (time.monotonic() - t_man0) * 1000.0

        # Use the actual number of uploaded bytes, counting each content hash once.
        sizes = {item["sha256"]: item["size"] for item in files.values()}
        sizes.update({"state.tgz": stream.size, "manifest.json": manifest_size})
        total = sum(sizes.values())
        completed = 0
        last = -1

        def progress(offset):
            nonlocal last
            percent = min(99, (completed + offset) * 100 // total)
            if report and percent != last:
                report("verify", percent)
                last = percent

        t_ver0 = time.monotonic()
        progress(0)
        for name, sha in checks.items():
            verify(box, f"{dest}/{name}", sha, progress=progress, size=sizes[name])
            completed += sizes[name]
        if report:
            report("verify", 100)
        verify_ms = (time.monotonic() - t_ver0) * 1000.0
    total_ms = (time.monotonic() - t_start) * 1000.0
    if total_ms >= 200:
        row = {
            "kind": "backup_timing",
            "tar_upload_ms": round(tar_upload_ms, 1),
            "manifest_ms": round(manifest_ms, 1),
            "verify_ms": round(verify_ms, 1),
            "total_ms": round(total_ms, 1),
            "file_count": len(files),
            "unique_files": max(0, len(checks) - 2),
            "archive_bytes": stream.size,
        }
        print("perf_timing " + json.dumps(row, separators=(",", ":")), flush=True)
    old = project.get("snapshot") or {}
    previous = [old["path"], *old.get("previous", [])] if old.get("path") else []
    return dict(path=dest, state=state, files=files, manifest=checks["manifest.json"],
                previous=previous[:2], expired=previous[2] if len(previous) > 2 else None)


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
