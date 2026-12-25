import io
import json
import os
import stat
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import journal_ipc


class JournalIpcValidationTests(unittest.TestCase):
    def test_parse_positional_and_flags(self):
        self.assertEqual(
            journal_ipc.parse_client_args(["ai-controller"]),
            {"unit": "ai-controller", "lines": 200},
        )
        self.assertEqual(
            journal_ipc.parse_client_args(["ai-controller.service", "50"]),
            {"unit": "ai-controller.service", "lines": 50},
        )
        self.assertEqual(
            journal_ipc.parse_client_args(
                [
                    "-u",
                    "ai-controller",
                    "-n",
                    "100",
                    "--since",
                    "2026-12-25 16:37:50",
                    "--until=2026-12-25 16:38:30",
                    "-p",
                    "err",
                ]
            ),
            {
                "unit": "ai-controller",
                "lines": 100,
                "since": "2026-12-25 16:37:50",
                "until": "2026-12-25 16:38:30",
                "priority": "err",
            },
        )
        # Relative negative timestamps work without argparse choking on leading '-'
        self.assertEqual(
            journal_ipc.parse_client_args(["ai-controller", "--since", "-1h", "--priority=0..4"]),
            {"unit": "ai-controller", "lines": 200, "since": "-1h", "priority": "0..4"},
        )

    def test_rejects_invalid_units_and_options(self):
        for bad in (
            [],
            ["-u"],
            ["--unknown", "ai-controller"],
            ["../etc/passwd"],
            ["-ai-controller"],
            [".hidden"],
            ["foo*bar"],
            ["foo;id"],
            ["ai-controller", "0"],
            ["ai-controller", "1001"],
            ["ai-controller", "abc"],
            ["ai-controller", "10", "extra"],
            ["ai-controller", "--since", "2026-12-25;rm -rf /"],
            ["ai-controller", "--priority", "bogus"],
        ):
            with self.assertRaises(ValueError, msg=repr(bad)):
                journal_ipc.parse_client_args(bad, default_lines=200, max_lines=1000)

    def test_allowed_units_normalizes_service_suffix(self):
        self.assertTrue(journal_ipc.is_unit_allowed("ai-controller", ["ai-controller.service"]))
        self.assertTrue(journal_ipc.is_unit_allowed("ai-controller.service", ["ai-controller"]))
        self.assertTrue(journal_ipc.is_unit_allowed("backup.timer", ["backup.timer"]))
        self.assertFalse(journal_ipc.is_unit_allowed("backup.service", ["backup.timer"]))
        self.assertFalse(journal_ipc.is_unit_allowed("sshd", ["ai-controller"]))
        self.assertTrue(journal_ipc.is_unit_allowed("anything.service", None))


class JournalIpcRoundTripTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="journal-ipc-test-"))
        self.spool = self.tmp / "spool"
        self.spool.mkdir(mode=0o770)

    def tearDown(self):
        for p in sorted(self.tmp.rglob("*"), reverse=True):
            try:
                if p.is_symlink() or p.is_file():
                    p.unlink()
                elif p.is_dir():
                    p.rmdir()
            except OSError:
                pass
        try:
            self.tmp.rmdir()
        except OSError:
            pass

    def _make_fake_journalctl(self, body):
        script = self.tmp / "fake-journalctl"
        script.write_text("#!/bin/sh\n" + body, encoding="utf-8")
        script.chmod(0o755)
        return str(script)

    def test_end_to_end_file_ipc_client_and_helper(self):
        fake = self._make_fake_journalctl(
            'printf "ARGS:%s\\n" "$*"\n'
            'printf "log line 1\\nlog line 2\\n"\n'
            'printf "minor warning\\n" >&2\n'
        )

        stop_evt = threading.Event()
        processed_total = []

        def _watcher():
            while not stop_evt.is_set():
                if any(self.spool.glob("*.req")):
                    processed_total.append(
                        journal_ipc.process_spool_dir(
                            self.spool,
                            journalctl_bin=fake,
                            allowed_units=["ai-controller"],
                            default_lines=200,
                            max_lines=1000,
                            max_output_bytes=65536,
                            timeout=10,
                        )
                    )
                time.sleep(0.02)

        t = threading.Thread(target=_watcher, daemon=True)
        t.start()
        try:
            out_buf = io.StringIO()
            err_buf = io.StringIO()
            with redirect_stdout(out_buf), redirect_stderr(err_buf):
                rc = journal_ipc.run_client(
                    ["ai-controller.service", "50", "--since", "2026-12-25 16:37:50"],
                    spool_dir=self.spool,
                    timeout=5,
                    poll_interval=0.02,
                )
            self.assertEqual(rc, 0)
            self.assertIn("--no-pager --unit=ai-controller.service --lines=50 --since=2026-12-25 16:37:50", out_buf.getvalue())
            self.assertIn("log line 2", out_buf.getvalue())
            self.assertEqual(err_buf.getvalue(), "minor warning\n")
            self.assertEqual(sum(processed_total), 1)
            # Spool directory must be completely clean after client finishes
            self.assertEqual(list(self.spool.iterdir()), [])

            # Disallowed unit is rejected by helper (trusted boundary)
            out_buf2 = io.StringIO()
            err_buf2 = io.StringIO()
            with redirect_stdout(out_buf2), redirect_stderr(err_buf2):
                rc2 = journal_ipc.run_client(
                    ["sshd.service"],
                    spool_dir=self.spool,
                    timeout=5,
                    poll_interval=0.02,
                )
            self.assertEqual(rc2, 2)
            self.assertEqual(out_buf2.getvalue(), "")
            self.assertIn("not in allowedUnits", err_buf2.getvalue())
            self.assertEqual(list(self.spool.iterdir()), [])
        finally:
            stop_evt.set()
            t.join(timeout=2)

    def test_helper_truncates_large_output_keeping_tail(self):
        lines = "".join(f"line-{i:04d}\n" for i in range(500))
        fake = self._make_fake_journalctl(f"cat <<'EOF'\n{lines}EOF\n")
        req_id = "req-" + "a" * 32
        (self.spool / f"{req_id}.req").write_text(
            json.dumps({"unit": "ai-controller", "lines": 500}), encoding="utf-8"
        )
        processed = journal_ipc.process_spool_dir(
            self.spool,
            journalctl_bin=fake,
            max_output_bytes=1024,
            timeout=10,
        )
        self.assertEqual(processed, 1)
        res_path = self.spool / f"{req_id}.res"
        self.assertTrue(res_path.is_file())
        resp = json.loads(res_path.read_text(encoding="utf-8"))
        self.assertEqual(resp["returncode"], 0)
        self.assertTrue(resp["truncated"])
        self.assertIn("[journalctl output truncated to last 1024 bytes]", resp["stdout"])
        self.assertIn("line-0499", resp["stdout"])
        self.assertNotIn("line-0001", resp["stdout"])
        # Request & work files cleaned up
        self.assertFalse((self.spool / f"{req_id}.req").exists())
        self.assertFalse((self.spool / f"{req_id}.work").exists())

    def test_helper_rejects_symlinks_and_bad_names_and_cleans_stale(self):
        secret = self.tmp / "secret.txt"
        secret.write_text("TOP_SECRET", encoding="utf-8")
        bad_symlink = self.spool / ("req-" + "b" * 32 + ".req")
        os.symlink(secret, bad_symlink)
        bad_name = self.spool / "weird.req"
        bad_name.write_text("{}", encoding="utf-8")
        stale = self.spool / ("req-" + "c" * 32 + ".res")
        stale.write_text("old", encoding="utf-8")
        old_time = time.time() - 600
        os.utime(stale, (old_time, old_time))

        err_buf = io.StringIO()
        with redirect_stderr(err_buf):
            processed = journal_ipc.process_spool_dir(self.spool, stale_seconds=300)
        self.assertEqual(processed, 0)
        self.assertEqual(list(self.spool.iterdir()), [])
        # Target of symlink was untouched
        self.assertEqual(secret.read_text(encoding="utf-8"), "TOP_SECRET")

    def test_client_timeout_cleans_up_request_file(self):
        err_buf = io.StringIO()
        with redirect_stderr(err_buf):
            rc = journal_ipc.run_client(
                ["ai-controller"],
                spool_dir=self.spool,
                timeout=0.2,
                poll_interval=0.02,
            )
        self.assertEqual(rc, 124)
        self.assertIn("timed out", err_buf.getvalue())
        self.assertEqual(list(self.spool.iterdir()), [])

    def test_cli_main_helper_and_client(self):
        fake = self._make_fake_journalctl('printf "ok:%s\\n" "$*"\n')
        cfg_path = self.tmp / "helper.json"
        cfg_path.write_text(
            json.dumps(
                {
                    "spoolDir": str(self.spool),
                    "journalctl": fake,
                    "allowedUnits": ["ai-controller"],
                    "defaultLines": 200,
                    "maxLines": 1000,
                    "maxOutputBytes": 65536,
                    "timeout": 10,
                }
            ),
            encoding="utf-8",
        )
        req_id = "req-" + "d" * 32
        (self.spool / f"{req_id}.req").write_text(
            json.dumps({"unit": "ai-controller", "lines": 25}), encoding="utf-8"
        )
        self.assertEqual(journal_ipc.main(["helper", "--config", str(cfg_path)]), 0)
        resp = json.loads((self.spool / f"{req_id}.res").read_text(encoding="utf-8"))
        self.assertEqual(resp["returncode"], 0)
        self.assertIn("--unit=ai-controller --lines=25", resp["stdout"])


if __name__ == "__main__":
    unittest.main()
