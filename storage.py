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
import threading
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
DEDUP_BUFFER_LIMIT = 8 * 1024 * 1024
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
BLOB_CACHE_DIR = None
BLOB_CACHE_MAX_BYTES = 64 * 1024 * 1024
BLOB_CACHE_MAX_ENTRY = 8 * 1024 * 1024
BLOB_CACHE_MAX_FILES = 256
_blob_cache_lock = threading.Lock()


def _cache_get(sha, expected_size):
    cache_dir = BLOB_CACHE_DIR
    if not cache_dir or expected_size <= 0 or expected_size > BLOB_CACHE_MAX_ENTRY:
        return None
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha):
        return None
    path = Path(cache_dir) / sha
    try:
        st = path.stat()
        if not stat.S_ISREG(st.st_mode) or st.st_size != expected_size:
            return None
        with contextlib.suppress(OSError):
            os.utime(path, None)
        return path
    except OSError:
        return None


def _cache_put(sha, data):
    cache_dir = BLOB_CACHE_DIR
    if not cache_dir or not data or len(data) > BLOB_CACHE_MAX_ENTRY:
        return
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha):
        return
    root = Path(cache_dir)
    with _blob_cache_lock:
        try:
            root.mkdir(mode=0o700, parents=True, exist_ok=True)
            target = root / sha
            if not target.exists():
                tmp = root / f".{sha}.{uuid.uuid4().hex[:8]}.tmp"
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                try:
                    with os.fdopen(fd, "wb") as f:
                        f.write(data)
                except BaseException:
                    with contextlib.suppress(OSError):
                        tmp.unlink()
                    raise
                os.replace(tmp, target)
            entries = []
            total = 0
            for child in root.iterdir():
                if not re.fullmatch(r"[0-9a-f]{64}", child.name):
                    continue
                try:
                    st = child.stat()
                except OSError:
                    continue
                entries.append((st.st_mtime, st.st_size, child))
                total += st.st_size
            if len(entries) > BLOB_CACHE_MAX_FILES or total > BLOB_CACHE_MAX_BYTES:
                entries.sort(key=lambda item: item[0])
                count = len(entries)
                for _, sz, child in entries:
                    if count <= BLOB_CACHE_MAX_FILES and total <= BLOB_CACHE_MAX_BYTES:
                        break
                    if child.name == sha:
                        continue
                    try:
                        child.unlink()
                        total -= sz
                        count -= 1
                    except OSError:
                        pass
        except OSError:
            pass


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


def _write_chunks(out, data):
    view = memoryview(data)
    for pos in range(0, len(view), CHUNK):
        out.write(view[pos : pos + CHUNK])


def index(box, dest, stream, checks, *, stats=None):
    files = {}
    seen = {}
    blobs_hash = hashlib.sha256()
    blob_offset = 0
    unique_count = 0
    blobs_path = f"{dest}/blobs.bin"
    # Pack deduplicated workspace/worktree files into one pipelined blobs.bin
    # instead of thousands of individual SFTP files. Only generated names reach SFTP.
    with box.open(blobs_path, "wb", bufsize=CHUNK) as blobs_out:
        blobs_out.set_pipelined(True)
        with tarfile.open(fileobj=stream, mode="r|gz", bufsize=32768) as archive:
            for entry in archive:
                if not entry.isfile() or not entry.name.startswith(("workspace/", "worktrees/")):
                    continue
                name = entry.name.removeprefix("workspace/")
                if ".git" in name.split("/") or ".." in name.split("/"):
                    continue
                if entry.size == 0:
                    files[name] = dict(sha256=EMPTY_SHA256, size=0, offset=0)
                    continue
                with archive.extractfile(entry) as src:
                    if entry.size <= DEDUP_BUFFER_LIMIT:
                        data = src.read()
                        sha = hashlib.sha256(data).hexdigest()
                        prev = seen.get(sha)
                        if prev is not None:
                            off, sz = prev
                        else:
                            off = blob_offset
                            sz = len(data)
                            _write_chunks(blobs_out, data)
                            blobs_hash.update(data)
                            blob_offset += sz
                            seen[sha] = (off, sz)
                            unique_count += 1
                    else:
                        off = blob_offset
                        file_hash = hashlib.sha256()
                        sz = 0
                        while True:
                            chunk = src.read(CHUNK)
                            if not chunk:
                                break
                            blobs_out.write(chunk)
                            file_hash.update(chunk)
                            blobs_hash.update(chunk)
                            sz += len(chunk)
                        sha = file_hash.hexdigest()
                        blob_offset += sz
                        seen.setdefault(sha, (off, sz))
                        unique_count += 1
                files[name] = dict(sha256=sha, size=sz, offset=off)
    if blob_offset > 0:
        checks["blobs.bin"] = blobs_hash.hexdigest()
    else:
        box.remove(blobs_path)
    if stats is not None:
        stats["blobs_bytes"] = blob_offset
        stats["unique_files"] = unique_count
    return files


def _read_blob_range(box, path, offset, size, expected, output=None, max_bytes=None):
    with box.open(path, "rb") as src:
        src.seek(offset)
        hasher = hashlib.sha256()
        kept = bytearray() if output is None else None
        read_bytes = 0
        block = getattr(src, "MAX_REQUEST_SIZE", None)
        use_prefetch = isinstance(block, int) and block > 0 and hasattr(src, "_prefetch_thread")

        def consume(chunk):
            nonlocal read_bytes
            hasher.update(chunk)
            read_bytes += len(chunk)
            if output is not None:
                output.write(chunk)
            elif max_bytes is None:
                kept.extend(chunk)
            elif len(kept) < max_bytes:
                kept.extend(chunk[: max_bytes - len(kept)])

        if use_prefetch and size > block:
            try:
                while read_bytes < size:
                    win_start = offset + read_bytes
                    win_end = min(offset + size, win_start + 32 * block)
                    chunks = [(pos, min(block, win_end - pos)) for pos in range(win_start, win_end, block)]
                    src._prefetching = True
                    src._prefetch_done = False
                    src._prefetch_thread(chunks, None)
                    while offset + read_bytes < win_end:
                        want = min(CHUNK, win_end - (offset + read_bytes))
                        chunk = src.read(want)
                        if not chunk:
                            raise ValueError("Storage Box checksum mismatch (truncated file)")
                        consume(chunk)
            finally:
                src._prefetching = False
        while read_bytes < size:
            chunk = src.read(min(CHUNK, size - read_bytes))
            if not chunk:
                raise ValueError("Storage Box checksum mismatch (truncated file)")
            consume(chunk)
        if hasher.hexdigest() != expected:
            raise ValueError("Storage Box checksum mismatch")
        return bytes(kept) if kept is not None else None


def read_ahead(src, reader, size, progress):
    # Paramiko's background producer can outlive the file when its queue
    # temporarily empties. Submit one bounded window in the calling thread
    # instead. Only use this internal hook for compatible Paramiko versions.
    block = getattr(src, "MAX_REQUEST_SIZE", None)
    if not isinstance(block, int) or block <= 0 or not hasattr(src, "_prefetch_thread"):
        return
    try:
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
    finally:
        src._prefetching = False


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
            r"state[.]tgz|blobs[.]bin|manifest[.]json|file[.]tmp|[0-9a-f]{64}", entry.filename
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
        index_stats = {}
        with session() as writer, writer.open(dest + "/state.tgz", "wb", bufsize=CHUNK) as out:
            out.set_pipelined(True)
            stream = CopyReader(source, out)
            files = index(box, dest, stream, checks, stats=index_stats)
            # TAR ends before gzip padding and trailer.
            state = checks["state.tgz"] = stream.finish()
        blobs_size = index_stats.get("blobs_bytes", 0)
        unique_files = index_stats.get("unique_files", 0)
        tar_upload_ms = (time.monotonic() - t_up0) * 1000.0
        if report:
            report("manifest")
        t_man0 = time.monotonic()
        manifest = dict(project=project["id"], session=project.get("session"),
                        agent=project["agent"], files=files, history=history, state=state)
        if "blobs.bin" in checks:
            manifest["blobs"] = checks["blobs.bin"]
        payload = json.dumps(manifest).encode()
        manifest_size = len(payload)
        checks["manifest.json"] = upload(box, dest + "/manifest.json", io.BytesIO(payload))
        del payload
        manifest_ms = (time.monotonic() - t_man0) * 1000.0

        sizes = {"state.tgz": stream.size, "manifest.json": manifest_size}
        if "blobs.bin" in checks:
            sizes["blobs.bin"] = blobs_size
        total = max(1, sum(sizes.values()))
        progress_lock = threading.Lock()
        completed_by_file = {}
        completed_total = 0
        last = -1

        def make_progress(name):
            def on_offset(offset):
                nonlocal completed_total, last
                with progress_lock:
                    prev = completed_by_file.get(name, 0)
                    if offset > prev:
                        completed_by_file[name] = offset
                        completed_total += offset - prev
                    percent = min(99, completed_total * 100 // total)
                    if report and percent > last:
                        report("verify", percent)
                        last = percent
            return on_offset

        t_ver0 = time.monotonic()
        if report:
            report("verify", 0)
            last = 0
        secondary = [(n, checks[n]) for n in ("blobs.bin", "manifest.json") if n in checks]
        worker_err = []
        fallback_secondary = []

        def verify_secondary():
            try:
                cm = session()
                try:
                    box2 = cm.__enter__()
                except (OSError, subprocess.CalledProcessError):
                    fallback_secondary.extend(secondary)
                    return
                try:
                    for name, sha in secondary:
                        verify(box2, f"{dest}/{name}", sha, progress=make_progress(name), size=sizes[name])
                except BaseException as exc:
                    if not cm.__exit__(type(exc), exc, exc.__traceback__):
                        raise
                else:
                    cm.__exit__(None, None, None)
            except BaseException as exc:
                worker_err.append(exc)

        if secondary:
            t_sec = threading.Thread(target=verify_secondary, daemon=True)
            t_sec.start()
            try:
                verify(box, f"{dest}/state.tgz", checks["state.tgz"],
                       progress=make_progress("state.tgz"), size=sizes["state.tgz"])
            finally:
                t_sec.join()
            if worker_err:
                raise worker_err[0]
            for name, sha in fallback_secondary:
                verify(box, f"{dest}/{name}", sha, progress=make_progress(name), size=sizes[name])
        else:
            verify(box, f"{dest}/state.tgz", checks["state.tgz"],
                   progress=make_progress("state.tgz"), size=sizes["state.tgz"])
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
            "unique_files": unique_files,
            "archive_bytes": stream.size,
            "blobs_bytes": blobs_size,
        }
        print("perf_timing " + json.dumps(row, separators=(",", ":")), flush=True)
    old = project.get("snapshot") or {}
    previous = [old["path"], *old.get("previous", [])] if old.get("path") else []
    snap = dict(path=dest, state=state, files=files, manifest=checks["manifest.json"],
                previous=previous[:2], expired=previous[2] if len(previous) > 2 else None)
    if "blobs.bin" in checks:
        snap["blobs"] = checks["blobs.bin"]
    return snap


def restore(snapshot):
    def stream(output):
        with session() as box:
            verify(box, snapshot["path"] + "/state.tgz", snapshot["state"], output)
    return stream


def download(snapshot, name, output):
    item = snapshot["files"][name]
    sha = item["sha256"]
    size = item["size"]
    offset = item.get("offset")
    if size == 0:
        if sha != EMPTY_SHA256:
            raise ValueError("Storage Box checksum mismatch")
        output(io.BytesIO(b""), 0)
        return
    cached = _cache_get(sha, size)
    if cached is not None:
        with cached.open("rb") as src:
            output(src, size)
        return
    if offset is not None:
        if BLOB_CACHE_DIR and size <= BLOB_CACHE_MAX_ENTRY:
            with session() as box:
                data = _read_blob_range(box, snapshot["path"] + "/blobs.bin", offset, size, sha)
            _cache_put(sha, data)
            output(io.BytesIO(data), size)
            return
        with tempfile.TemporaryFile() as tmp:
            with session() as box:
                _read_blob_range(box, snapshot["path"] + "/blobs.bin", offset, size, sha, output=tmp)
            tmp.seek(0)
            output(tmp, size)
        return
    with tempfile.TemporaryDirectory() as work:
        path = fetch(Path(work), snapshot["path"] + "/" + sha, sha, sha)
        if BLOB_CACHE_DIR and size <= BLOB_CACHE_MAX_ENTRY:
            _cache_put(sha, path.read_bytes())
        with path.open("rb") as src:
            output(src, size)


def read_file(snapshot, name, max_bytes=None):
    item = snapshot["files"][name]
    sha = item["sha256"]
    size = item["size"]
    offset = item.get("offset")
    if size == 0:
        if sha != EMPTY_SHA256:
            raise ValueError("Storage Box checksum mismatch")
        return b"", 0
    cached = _cache_get(sha, size)
    if cached is not None:
        with cached.open("rb") as src:
            data = src.read() if max_bytes is None else src.read(max_bytes)
        return data, size
    if offset is not None:
        cacheable = bool(BLOB_CACHE_DIR and size <= BLOB_CACHE_MAX_ENTRY)
        with session() as box:
            data = _read_blob_range(
                box,
                snapshot["path"] + "/blobs.bin",
                offset,
                size,
                sha,
                max_bytes=None if cacheable else max_bytes,
            )
        if cacheable:
            _cache_put(sha, data)
            if max_bytes is not None:
                data = data[:max_bytes]
        return data, size
    with tempfile.TemporaryDirectory() as work:
        path = fetch(Path(work), snapshot["path"] + "/" + sha, sha, sha)
        if BLOB_CACHE_DIR and size <= BLOB_CACHE_MAX_ENTRY:
            raw = path.read_bytes()
            _cache_put(sha, raw)
            return (raw if max_bytes is None else raw[:max_bytes]), size
        with path.open("rb") as src:
            data = src.read() if max_bytes is None else src.read(max_bytes)
        return data, size
