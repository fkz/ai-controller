import hashlib
import io
import os
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import Mock, patch

import storage


@unittest.skipUnless(os.getenv("SFTP_SERVER"), "set SFTP_SERVER to local OpenSSH sftp-server")
class Streaming(unittest.TestCase):
    def test_roundtrip(self):
        archive = io.BytesIO()
        data = os.urandom(5 * 1024 * 1024)
        with tarfile.open(fileobj=archive, mode="w:gz") as tar:
            for name, content in [("workspace/a", data), ("worktrees/b", data),
                                  ("workspace/.git/config", b"hidden"),
                                  ("workspace/small", b"small"), (".codex/log", b"log")]:
                entry = tarfile.TarInfo(name)
                entry.size = len(content)
                tar.addfile(entry, io.BytesIO(content))
        archive.seek(0)
        popen = subprocess.Popen
        with tempfile.TemporaryDirectory() as root:
            def local(command, **kwargs):
                return popen([os.environ["SFTP_SERVER"]], cwd=root, **kwargs)

            with patch.object(storage, "BOX", "test@localhost"), patch.object(
                storage.subprocess, "Popen", side_effect=local
            ):
                events = []
                snap = storage.publish(archive, dict(id="test", agent="test"), [],
                                       report=lambda *args: events.append(args))
                self.assertEqual(events[:2], [("upload",), ("manifest",)])
                values = [percent for step, percent in events[2:] if step == "verify"]
                self.assertEqual(values, sorted(set(values)))
                self.assertEqual((values[0], values[-1]), (0, 100))
                self.assertGreater(len(values), 3)
                restored = io.BytesIO()
                storage.restore(snap)(restored)
                self.assertEqual(restored.getvalue(), archive.getvalue())
                self.assertEqual(set(snap["files"]), {"a", "worktrees/b", "small"})
                folder = storage.Path(root) / snap["path"]
                self.assertEqual(len(list(folder.iterdir())), 4)
                self.assertEqual((folder / snap["files"]["a"]["sha256"]).read_bytes(), data)
                (folder / "state.tgz").write_bytes(b"corrupt")
                with self.assertRaisesRegex(ValueError, "checksum"):
                    storage.restore(snap)(io.BytesIO())

    def test_bounded_reads_and_cancel(self):
        from paramiko import SFTPFile

        popen = subprocess.Popen
        with tempfile.TemporaryDirectory() as root:
            def local(command, **kwargs):
                return popen([os.environ["SFTP_SERVER"]], cwd=root, **kwargs)

            data = os.urandom(3 * 1024 * 1024 + 50123)
            (storage.Path(root) / "data").write_bytes(data)
            digest = hashlib.sha256(data).hexdigest()
            windows = []
            submit = SFTPFile._prefetch_thread

            def observe(src, chunks, limit):
                windows.append(len(chunks))
                return submit(src, chunks, limit)

            with patch.object(storage, "BOX", "test@localhost"), patch.object(
                storage.subprocess, "Popen", side_effect=local
            ), patch.object(SFTPFile, "_prefetch_thread", observe), patch.object(
                SFTPFile, "_start_prefetch", side_effect=AssertionError("unexpected thread")
            ):
                with storage.session() as box:
                    storage.verify(box, "data", digest)
                    self.assertEqual(windows, [32, 32, 32, 2])
                    with self.assertRaisesRegex(ValueError, "checksum"):
                        storage.verify(box, "data", hashlib.sha256(data[:-1]).hexdigest(),
                                       size=len(data) - 1)
                with storage.session() as box:
                    with self.assertRaisesRegex(ValueError, "checksum"):
                        storage.verify(box, "data", digest, size=len(data) + 65536)
                with self.assertRaises(BrokenPipeError), storage.session() as box:
                    sink = Mock()
                    sink.write.side_effect = BrokenPipeError()
                    storage.verify(box, "data", digest, sink)
                with storage.session() as box:
                    storage.verify(box, "data", digest)

    def test_retention(self):
        popen = subprocess.Popen
        with tempfile.TemporaryDirectory() as root:
            def local(command, **kwargs):
                return popen([os.environ["SFTP_SERVER"]], cwd=root, **kwargs)

            with patch.object(storage, "BOX", "test@localhost"), patch.object(
                storage.subprocess, "Popen", side_effect=local
            ):
                project = dict(id="test", agent="test")
                archive = io.BytesIO()
                with tarfile.open(fileobj=archive, mode="w:gz"):
                    pass
                base = storage.Path(root) / storage.PREFIX / "test"
                with self.assertRaises(tarfile.ReadError):
                    storage.publish(io.BytesIO(b"bad"), project, [])
                self.assertEqual(list(base.iterdir()), [])
                recent, old, foreign = [base / (key * 32) for key in "abc"]
                for directory in (recent, old, foreign):
                    directory.mkdir()
                    (directory / "state.tgz").touch()
                (foreign / "other").touch()
                for directory in (old, foreign):
                    os.utime(directory, (1, 1))
                paths = []
                for i in range(4):
                    archive.seek(0)
                    snap = project["snapshot"] = storage.publish(archive, project, [])
                    paths.append(storage.Path(root) / snap["path"])
                    storage.prune("test", snap, 100000)
                    self.assertEqual(old.exists(), i < 2)
                self.assertFalse(paths[0].exists())
                self.assertTrue(all(path.exists() for path in paths[1:]))
                self.assertTrue(recent.exists())
                self.assertTrue((foreign / "state.tgz").exists())
                self.assertTrue((foreign / "other").exists())
