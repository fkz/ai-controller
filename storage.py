"""Immutable snapshots. The box only sees generated relative paths in SFTP commands."""

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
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


def transfer(folder, commands):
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
    subprocess.run(
        [
            "sftp",
            *options,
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


def index(folder):
    # Never extract worker-supplied paths on the controller.
    files = {}
    with tarfile.open(folder / "state.tgz", "r|gz") as archive:
        for entry in archive:
            if not entry.isfile() or not entry.name.startswith(("workspace/", "worktrees/")):
                continue
            name = entry.name.removeprefix("workspace/")
            if ".git" in name.split("/") or ".." in name.split("/"):
                continue
            tmp = folder / "file.tmp"
            with archive.extractfile(entry) as src, tmp.open("wb") as out:
                shutil.copyfileobj(src, out)
            sha = digest(tmp)
            tmp.replace(folder / sha)
            files[name] = dict(sha256=sha, size=entry.size)
    return files


def publish(folder, project, history):
    base = f"{PREFIX}/{project['id']}"
    dest = f"{base}/{uuid.uuid4().hex}"
    files = index(folder)
    manifest = dict(
        project=project["id"],
        session=project.get("session"),
        agent=project["agent"],
        files=files,
        history=history,
        state=digest(folder / "state.tgz"),
    )
    (folder / "manifest.json").write_text(json.dumps(manifest))
    checks = {
        "state.tgz": manifest["state"],
        "manifest.json": digest(folder / "manifest.json"),
    }
    checks.update({f["sha256"]: f["sha256"] for f in files.values()})
    transfer(
        folder,
        [f"-mkdir {PREFIX}", f"-mkdir {base}", f"mkdir {dest}"]
        + [f"put {name} {dest}/{name}" for name in checks]
        + [f"get {dest}/{name} verify-{name}" for name in checks],
    )
    for name, sha in checks.items():
        if digest(folder / ("verify-" + name)) != sha:
            raise ValueError("Backup verification failed")
    return dict(
        path=dest,
        state=manifest["state"],
        files=files,
        manifest=checks["manifest.json"],
    )


def restore(folder, snapshot):
    return fetch(
        folder, snapshot["path"] + "/state.tgz", "state.tgz", snapshot["state"]
    )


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
