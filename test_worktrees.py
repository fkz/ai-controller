import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import storage
import worker


class Worktrees(unittest.TestCase):
    def test_isolation_and_restore(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            main = root / "workspace"
            main.mkdir()

            def run(*cmd, cwd=root):
                return subprocess.check_output(cmd, cwd=cwd, text=True).strip()

            def prepare(cid):
                run(sys.executable, "-I", "-c", worker.PREPARE, cid)
                return root / "worktrees" / cid

            prepare("main")
            self.assertTrue((main / ".git").is_dir())
            (main / "local").write_text("private")
            repo = main / "demo"
            repo.mkdir()
            run("git", "init", "-q", cwd=repo)
            (repo / "file").write_text("base")
            run("git", "add", "file", cwd=repo)
            run("git", "-c", "user.name=test", "-c", "user.email=test@example.org",
                "commit", "-qm", "base", cwd=repo)
            (repo / "file").write_text("main")
            a, b = prepare("aaa"), prepare("bbb")
            self.assertFalse((a / "local").exists())
            (a / "demo/file").write_text("edited")
            self.assertEqual((b / "demo/file").read_text(), "base")
            self.assertEqual((repo / "file").read_text(), "main")
            run("tar", "czf", "state.tgz", "workspace", "worktrees")
            files = storage.index(root)
            self.assertIn("worktrees/aaa/demo/file", files)
            self.assertFalse(any(".git" in path for path in files))
            main.rename(root / "old")
            (root / "worktrees").rename(root / "previous")
            run("tar", "xzf", "state.tgz")
            self.assertEqual((prepare("aaa") / "demo/file").read_text(), "edited")
            for path in (a, a / "demo"):
                self.assertEqual(run("git", "branch", "--show-current", cwd=path), "chat/aaa")

    def test_configured_branch_and_empty_chat(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "workspace").mkdir()

            def run(*cmd):
                subprocess.run(cmd, check=True, cwd=root)

            run("git", "init", "-q", "-b", "base", "origin")
            run("git", "-C", "origin", "-c", "user.name=test", "-c",
                "user.email=test@example.org", "commit", "--allow-empty", "-qm", "base")
            run("git", "-C", "origin", "checkout", "-qb", "other")
            repos = {"demo": dict(url=str(root / "origin"), branch="base")}
            for cid, mode in [("aaa", "empty"), ("bbb", "worktree")]:
                run(sys.executable, "-I", "-c", worker.PREPARE, cid, json.dumps([repos, mode]))
            self.assertIn("refs/heads/base", (root / "workspace/demo/.git/HEAD").read_text())
            self.assertFalse((root / "worktrees/aaa/demo").exists())
            self.assertTrue((root / "worktrees/bbb/demo/.git").exists())
