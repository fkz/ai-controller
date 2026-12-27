import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock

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
            with (root / "state.tgz").open("rb") as source:
                files = storage.index(MagicMock(), "snapshot", source, {})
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

    def test_fork_worktree_copies_commits_dirty_files_and_agy_profile(self):
        import sqlite3

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            main = root / "workspace"
            main.mkdir()

            def run(*cmd, cwd=root):
                return subprocess.check_output(cmd, cwd=cwd, text=True).strip()

            def commit(repo, filename, text, msg):
                (repo / filename).write_text(text)
                run("git", "add", filename, cwd=repo)
                run("git", "-c", "user.name=test", "-c", "user.email=test@example.org",
                    "commit", "-qm", msg, cwd=repo)

            repo = main / "demo"
            repo.mkdir()
            run("git", "init", "-q", cwd=repo)
            commit(repo, "file.txt", "base", "base")
            commit(repo, "remove-me.txt", "old", "add remove-me")

            # Prepare source chat aaa, add a commit + uncommitted edit + untracked file + deletion.
            run(sys.executable, "-I", "-c", worker.PREPARE, "aaa")
            a_repo = root / "worktrees/aaa/demo"
            commit(a_repo, "file.txt", "committed-in-aaa", "aaa commit")
            (a_repo / "file.txt").write_text("dirty-in-aaa")
            (a_repo / "new.txt").write_text("untracked-in-aaa")
            (a_repo / "remove-me.txt").unlink()

            # Seed an Antigravity profile for aaa (with SQLite DB and an OAuth token that MUST NOT be copied).
            agy_src = root / ".agy-chats/aaa/.gemini/antigravity-cli"
            (agy_src / "conversations").mkdir(parents=True)
            (agy_src / "daemon").mkdir(parents=True)
            (agy_src / "daemon/sock").write_text("skip")
            (agy_src / "antigravity-oauth-token").write_text("secret-token")
            (agy_src / "antigravity-oauth-token-unified").write_text("secret-unified")
            (agy_src / "jetski_state.pbtxt").write_text("state: 1")
            conn = sqlite3.connect(agy_src / "conversations/s1.db")
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("CREATE TABLE t(x TEXT)")
            conn.execute("INSERT INTO t VALUES('hello')")
            conn.commit()
            conn.close()

            # Fork bbb from aaa with seed_agy=True.
            run(
                sys.executable,
                "-I",
                "-c",
                worker.PREPARE,
                "bbb",
                json.dumps([{}, "worktree", "aaa", True]),
            )
            b_repo = root / "worktrees/bbb/demo"
            self.assertEqual(run("git", "branch", "--show-current", cwd=b_repo), "chat/bbb")
            self.assertEqual(run("git", "rev-parse", "HEAD", cwd=b_repo), run("git", "rev-parse", "HEAD", cwd=a_repo))
            self.assertEqual((b_repo / "file.txt").read_text(), "dirty-in-aaa")
            self.assertEqual((b_repo / "new.txt").read_text(), "untracked-in-aaa")
            self.assertFalse((b_repo / "remove-me.txt").exists())

            # Modifying bbb does not affect aaa.
            (b_repo / "file.txt").write_text("changed-in-bbb")
            self.assertEqual((a_repo / "file.txt").read_text(), "dirty-in-aaa")

            # Antigravity profile copied cleanly without OAuth tokens or daemon dir.
            agy_dst = root / ".agy-chats/bbb/.gemini/antigravity-cli"
            self.assertEqual((agy_dst / "jetski_state.pbtxt").read_text(), "state: 1")
            self.assertFalse((agy_dst / "antigravity-oauth-token").exists())
            self.assertFalse((agy_dst / "antigravity-oauth-token-unified").exists())
            self.assertFalse((agy_dst / "daemon").exists())
            conn2 = sqlite3.connect(agy_dst / "conversations/s1.db")
            self.assertEqual(conn2.execute("SELECT x FROM t").fetchall(), [("hello",)])
            conn2.close()
