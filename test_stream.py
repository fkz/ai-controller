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
                                  ("workspace/small", b"small"),
                                  ("workspace/empty", b""), (".codex/log", b"log")]:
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
                self.assertEqual(set(snap["files"]), {"a", "worktrees/b", "small", "empty"})
                folder = storage.Path(root) / snap["path"]
                # Packed layout stores only state.tgz, manifest.json, and deduplicated blobs.bin.
                self.assertEqual({p.name for p in folder.iterdir()}, {"state.tgz", "manifest.json", "blobs.bin"})
                self.assertEqual(snap["files"]["a"]["offset"], snap["files"]["worktrees/b"]["offset"])
                self.assertEqual((folder / "blobs.bin").stat().st_size, len(data) + len(b"small"))

                # Random-access download & read_file read exact ranges from blobs.bin and verify SHA-256.
                got = io.BytesIO()
                storage.download(snap, "a", lambda src, sz: (self.assertEqual(sz, len(data)), got.write(src.read())))
                self.assertEqual(got.getvalue(), data)
                small_bytes, small_sz = storage.read_file(snap, "small")
                self.assertEqual((small_bytes, small_sz), (b"small", 5))
                partial, partial_sz = storage.read_file(snap, "small", max_bytes=3)
                self.assertEqual((partial, partial_sz), (b"sma", 5))
                empty_bytes, empty_sz = storage.read_file(snap, "empty")
                self.assertEqual((empty_bytes, empty_sz), (b"", 0))

                # Corruption inside blobs.bin is caught by SHA-256 check.
                blob_bytes = bytearray((folder / "blobs.bin").read_bytes())
                blob_bytes[-1] ^= 0xFF
                (folder / "blobs.bin").write_bytes(bytes(blob_bytes))
                with self.assertRaisesRegex(ValueError, "checksum"):
                    storage.read_file(snap, "small")

                # Legacy snapshots without offset still fall back cleanly to loose <sha256> files.
                legacy_sha = snap["files"]["small"]["sha256"]
                (folder / legacy_sha).write_bytes(b"small")
                legacy_snap = {
                    "path": snap["path"],
                    "files": {"small": {"sha256": legacy_sha, "size": 5}},
                }
                with patch.object(storage, "fetch", return_value=folder / legacy_sha):
                    self.assertEqual(storage.read_file(legacy_snap, "small"), (b"small", 5))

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


class PackedBlobStorageTests(unittest.TestCase):
    """Run without external paramiko/sftp-server to verify packed blobs.bin end-to-end."""

    def _make_session(self, root):
        import contextlib
        from pathlib import Path

        root_path = Path(root)

        class FakeFile:
            MAX_REQUEST_SIZE = 32768

            def __init__(self, path, mode):
                self._f = open(path, mode)
                self._prefetching = False
                self._prefetch_done = False
                self._prefetch_extents = []

            def set_pipelined(self, _flag):
                pass

            def write(self, data):
                return self._f.write(data)

            def seek(self, pos):
                self._prefetching = False
                self._prefetch_extents.clear()
                return self._f.seek(pos)

            def _prefetch_thread(self, chunks, _limit):
                self._prefetch_extents = list(chunks)
                self._prefetch_done = True

            def read(self, n=-1):
                if self._prefetching:
                    if not self._prefetch_extents:
                        return b""
                    pos, length = self._prefetch_extents.pop(0)
                    self._f.seek(pos)
                    return self._f.read(length)
                return self._f.read(n)

            def stat(self):
                return os.fstat(self._f.fileno())

            def __enter__(self):
                return self

            def __exit__(self, *a):
                self._f.close()
                return False

        class FakeAttr:
            def __init__(self, p):
                st = p.lstat()
                self.filename = p.name
                self.st_mode = st.st_mode
                self.st_mtime = st.st_mtime

        class FakeBox:
            def _p(self, rel):
                return root_path / rel

            def mkdir(self, rel):
                self._p(rel).mkdir()

            def stat(self, rel):
                return self._p(rel).stat()

            def lstat(self, rel):
                return self._p(rel).lstat()

            def listdir_attr(self, rel):
                return [FakeAttr(c) for c in self._p(rel).iterdir()]

            def open(self, rel, mode="r", bufsize=-1):
                return FakeFile(self._p(rel), mode)

            def remove(self, rel):
                self._p(rel).unlink()

            def rmdir(self, rel):
                self._p(rel).rmdir()

            def rename(self, a, b):
                self._p(a).rename(self._p(b))

        @contextlib.contextmanager
        def _sess():
            yield FakeBox()

        return _sess

    def test_packed_blobs_publish_verify_seek_and_legacy_fallback(self):
        archive = io.BytesIO()
        # Size chosen specifically so (size % 32*32768) is small (< 32768) to catch prefetch boundary bugs!
        big = os.urandom(32 * 32768 + 1234)
        small = b"hello world\n"
        with tarfile.open(fileobj=archive, mode="w:gz") as tar:
            for name, content in [
                ("workspace/a.bin", big),
                ("worktrees/c1/a.bin", big),
                ("workspace/sub/small.txt", small),
                ("workspace/empty.txt", b""),
                ("workspace/.git/HEAD", b"ref: refs/heads/main\n"),
                (".codex/session.json", b"{}"),
            ]:
                entry = tarfile.TarInfo(name)
                entry.size = len(content)
                tar.addfile(entry, io.BytesIO(content))
        archive.seek(0)

        with tempfile.TemporaryDirectory() as root:
            sess = self._make_session(root)
            events = []
            with patch.object(storage, "BOX", "test@localhost"), patch.object(
                storage, "session", sess
            ), patch.object(storage, "BLOB_CACHE_DIR", None):
                snap = storage.publish(
                    archive, dict(id="proj1", agent="codex"), [{"seq": 1}],
                    report=lambda *args: events.append(args),
                )
                self.assertEqual(events[:2], [("upload",), ("manifest",)])
                ver_pcts = [pct for step, pct in events[2:] if step == "verify"]
                self.assertEqual(ver_pcts, sorted(set(ver_pcts)))
                self.assertEqual((ver_pcts[0], ver_pcts[-1]), (0, 100))

                folder = storage.Path(root) / snap["path"]
                self.assertEqual({p.name for p in folder.iterdir()}, {"state.tgz", "manifest.json", "blobs.bin"})
                self.assertEqual(set(snap["files"]), {"a.bin", "worktrees/c1/a.bin", "sub/small.txt", "empty.txt"})
                # Deduplicated: a.bin and worktrees/c1/a.bin share identical offset in blobs.bin.
                self.assertEqual(snap["files"]["a.bin"]["offset"], snap["files"]["worktrees/c1/a.bin"]["offset"])
                self.assertEqual((folder / "blobs.bin").stat().st_size, len(big) + len(small))

                # Random-access download & read_file verify SHA-256 across prefetch boundaries.
                dl = io.BytesIO()
                storage.download(snap, "a.bin", lambda src, sz: (self.assertEqual(sz, len(big)), dl.write(src.read())))
                self.assertEqual(dl.getvalue(), big)
                self.assertEqual(storage.read_file(snap, "sub/small.txt"), (small, len(small)))
                self.assertEqual(storage.read_file(snap, "sub/small.txt", max_bytes=5), (b"hello", len(small)))
                self.assertEqual(storage.read_file(snap, "empty.txt"), (b"", 0))

                # Corrupting one byte in blobs.bin fails checksum on read_file & download.
                raw_blobs = bytearray((folder / "blobs.bin").read_bytes())
                raw_blobs[-1] ^= 0x01
                (folder / "blobs.bin").write_bytes(bytes(raw_blobs))
                with self.assertRaisesRegex(ValueError, "checksum"):
                    storage.read_file(snap, "sub/small.txt")
                with self.assertRaisesRegex(ValueError, "checksum"):
                    storage.download(snap, "sub/small.txt", lambda src, sz: None)

                # Legacy snapshot without offset still reads via fetch().
                legacy_sha = snap["files"]["sub/small.txt"]["sha256"]
                (folder / legacy_sha).write_bytes(small)
                legacy_snap = {
                    "path": snap["path"],
                    "files": {"sub/small.txt": {"sha256": legacy_sha, "size": len(small)}},
                }
                with patch.object(storage, "fetch", return_value=folder / legacy_sha):
                    self.assertEqual(storage.read_file(legacy_snap, "sub/small.txt"), (small, len(small)))

                # remove_snapshot cleans up blobs.bin alongside state.tgz, manifest.json and legacy hashes.
                with storage.session() as box:
                    storage.remove_snapshot(box, "proj1", snap["path"])
                self.assertFalse(folder.exists())

    def test_empty_workspace_omits_blobs_file(self):
        archive = io.BytesIO()
        with tarfile.open(fileobj=archive, mode="w:gz"):
            pass
        archive.seek(0)
        with tempfile.TemporaryDirectory() as root:
            with patch.object(storage, "BOX", "test@localhost"), patch.object(
                storage, "session", self._make_session(root)
            ):
                snap = storage.publish(archive, dict(id="proj2", agent="codex"), [])
                folder = storage.Path(root) / snap["path"]
                self.assertEqual({p.name for p in folder.iterdir()}, {"state.tgz", "manifest.json"})
                self.assertNotIn("blobs", snap)

    def test_blob_cache_avoids_repeated_sftp_and_prunes_lru(self):
        archive = io.BytesIO()
        b1 = b"A" * 4096
        b2 = b"B" * 4096
        with tarfile.open(fileobj=archive, mode="w:gz") as tar:
            for name, content in [("workspace/one.png", b1), ("workspace/two.png", b2)]:
                entry = tarfile.TarInfo(name)
                entry.size = len(content)
                tar.addfile(entry, io.BytesIO(content))
        archive.seek(0)
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as cache_dir:
            base_sess = self._make_session(root)
            calls = []

            def counted_sess():
                calls.append(1)
                return base_sess()

            with patch.object(storage, "BOX", "test@localhost"), \
                    patch.object(storage, "session", counted_sess), \
                    patch.object(storage, "BLOB_CACHE_DIR", storage.Path(cache_dir)), \
                    patch.object(storage, "BLOB_CACHE_MAX_BYTES", 5000):
                snap = storage.publish(archive, dict(id="proj3", agent="codex"), [])
                calls.clear()
                # First read hits SFTP and populates cache.
                self.assertEqual(storage.read_file(snap, "one.png"), (b1, len(b1)))
                self.assertEqual(len(calls), 1)
                # Second read & download hit local cache with ZERO SFTP calls!
                self.assertEqual(storage.read_file(snap, "one.png", max_bytes=10), (b1[:10], len(b1)))
                out = io.BytesIO()
                storage.download(snap, "one.png", lambda src, sz: (self.assertEqual(sz, len(b1)), out.write(src.read())))
                self.assertEqual(out.getvalue(), b1)
                self.assertEqual(len(calls), 1)
                # Reading two.png exceeds 5000-byte cache cap and evicts one.png via LRU.
                self.assertEqual(storage.read_file(snap, "two.png"), (b2, len(b2)))
                self.assertEqual(len(calls), 2)
                cached_files = list(storage.Path(cache_dir).iterdir())
                self.assertEqual([p.name for p in cached_files], [snap["files"]["two.png"]["sha256"]])
