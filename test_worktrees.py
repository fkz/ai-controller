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

    def test_upstream_fast_forward_and_fetch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            main = root / "workspace"
            main.mkdir()
            remote = root / "remote.git"
            external = root / "external"

            def run(*cmd, cwd=root):
                return subprocess.check_output(cmd, cwd=cwd, text=True).strip()

            def commit(repo, text, msg):
                (repo / "file").write_text(text)
                run("git", "add", "file", cwd=repo)
                run("git", "-c", "user.name=test", "-c", "user.email=test@example.org",
                    "commit", "-qm", msg, cwd=repo)

            def prepare(cid):
                run(sys.executable, "-I", "-c", worker.PREPARE, cid)
                return root / "worktrees" / cid

            run("git", "init", "--bare", "-q", "-b", "main", str(remote))
            run("git", "clone", "-q", str(remote), str(external))
            commit(external, "v1", "v1")
            run("git", "push", "-q", "-u", "origin", "main", cwd=external)
            run("git", "clone", "-q", str(remote), str(main / "demo"))

            a = prepare("aaa")
            self.assertEqual((a / "demo/file").read_text(), "v1")
            commit(a / "demo", "v2", "v2")
            run("git", "push", "-q", "origin", "HEAD:main", cwd=a / "demo")
            self.assertEqual((main / "demo/file").read_text(), "v1")

            # New chat starts from updated origin/main without mutating workspace.
            b = prepare("bbb")
            self.assertEqual((b / "demo/file").read_text(), "v2")
            self.assertEqual((main / "demo/file").read_text(), "v1")
            self.assertEqual(run("git", "branch", "--show-current", cwd=b / "demo"), "chat/bbb")
            self.assertNotEqual(
                subprocess.call(["git", "-C", b / "demo", "rev-parse", "--verify", "--quiet", "@{upstream}"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL),
                0,
            )

            # External push to remote is fetched automatically for the next chat.
            run("git", "pull", "-q", "--ff-only", cwd=external)
            commit(external, "v3", "v3")
            run("git", "push", "-q", "origin", "main", cwd=external)
            c = prepare("ccc")
            self.assertEqual((c / "demo/file").read_text(), "v3")

            # Offline / failing fetch still uses locally known origin/main from pushes.
            commit(c / "demo", "v4", "v4")
            run("git", "push", "-q", "origin", "HEAD:main", cwd=c / "demo")
            run("git", "remote", "set-url", "origin", str(root / "missing.git"), cwd=main / "demo")
            d = prepare("ddd")
            self.assertEqual((d / "demo/file").read_text(), "v4")

    def test_local_ahead_commits_stay_on_head(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            main = root / "workspace"
            main.mkdir()
            remote = root / "remote.git"
            external = root / "external"

            def run(*cmd, cwd=root):
                return subprocess.check_output(cmd, cwd=cwd, text=True).strip()

            def commit(repo, text, msg):
                (repo / "file").write_text(text)
                run("git", "add", "file", cwd=repo)
                run("git", "-c", "user.name=test", "-c", "user.email=test@example.org",
                    "commit", "-qm", msg, cwd=repo)

            def prepare(cid):
                run(sys.executable, "-I", "-c", worker.PREPARE, cid)
                return root / "worktrees" / cid

            run("git", "init", "--bare", "-q", "-b", "main", str(remote))
            run("git", "clone", "-q", str(remote), str(external))
            commit(external, "v1", "v1")
            run("git", "push", "-q", "-u", "origin", "main", cwd=external)
            run("git", "clone", "-q", str(remote), str(main / "demo"))

            # Both local main and remote advance (diverged): preserve local HEAD.
            commit(main / "demo", "local", "local")
            commit(external, "remote", "remote")
            run("git", "push", "-q", "origin", "main", cwd=external)

            a = prepare("aaa")
            self.assertEqual((a / "demo/file").read_text(), "local")
