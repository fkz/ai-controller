import io
import tempfile
import tarfile
import uuid
from pathlib import Path
import storage


def smoke():
    with tempfile.TemporaryDirectory() as work:
        folder = Path(work)
        data = b"storage roundtrip"
        with tarfile.open(folder / "state.tgz", "w:gz") as archive:
            item = tarfile.TarInfo("workspace/hello world.txt")
            item.size = len(data)
            archive.addfile(item, io.BytesIO(data))
        project = dict(id="test-" + uuid.uuid4().hex, agent="test")
        with (folder / "state.tgz").open("rb") as source:
            snap = storage.publish(source, project, [])
        restored = io.BytesIO()
        storage.restore(snap)(restored)
        check(restored.getvalue(), (folder / "state.tgz").read_bytes())
        storage.download(snap, "hello world.txt", lambda f, n: check(f.read(), data))
        dest = snap["path"]
        files_to_remove = ["state.tgz", "manifest.json"]
        if snap.get("blobs"):
            files_to_remove.append("blobs.bin")
        else:
            files_to_remove.append(snap["files"]["hello world.txt"]["sha256"])
        storage.transfer(
            folder,
            [
                f"rm {dest}/{name}"
                for name in files_to_remove
            ]
            + [f"rmdir {dest}", f"rmdir {storage.PREFIX}/{project['id']}"],
        )
        print("Verified backup, restore, artifact and cleanup")


def check(actual, expected):
    assert actual == expected


if __name__ == "__main__":
    smoke()
