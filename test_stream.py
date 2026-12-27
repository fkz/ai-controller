import io
import os
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch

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
                snap = storage.publish(archive, dict(id="test", agent="test"), [])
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
