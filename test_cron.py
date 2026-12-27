from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

import api
import cron_store
import scripts_store
import storage
import worker


class CronScheduleParserTests(unittest.TestCase):
    def test_standard_fields_shorthands_and_names(self):
        # Every 15 minutes
        sched = cron_store.parse_schedule("*/15 * * * *")
        base = datetime(2026, 5, 1, 10, 2, tzinfo=timezone.utc).timestamp()
        nxt = datetime.fromtimestamp(sched.next_after(base, "UTC"), timezone.utc)
        self.assertEqual((nxt.year, nxt.month, nxt.day, nxt.hour, nxt.minute), (2026, 5, 1, 10, 15))

        # Weekday names (MON-FRI) + specific time
        weekdays = cron_store.parse_schedule("30 8 * * MON-FRI")
        # 2026-05-01 is Friday; after 08:30 -> Monday 2026-05-04 08:30
        fri_late = datetime(2026, 5, 1, 9, 0, tzinfo=timezone.utc).timestamp()
        nxt_mon = datetime.fromtimestamp(weekdays.next_after(fri_late, "UTC"), timezone.utc)
        self.assertEqual((nxt_mon.year, nxt_mon.month, nxt_mon.day, nxt_mon.hour, nxt_mon.minute), (2026, 5, 4, 8, 30))

        # DOW 7 folds to Sunday (0); 5-7 includes Fri, Sat, Sun
        weekend = cron_store.parse_schedule("0 12 * * 5-7")
        sat = datetime(2026, 5, 2, 12, 0, tzinfo=timezone.utc).timestamp()
        nxt_sun = datetime.fromtimestamp(weekend.next_after(sat, "UTC"), timezone.utc)
        self.assertEqual((nxt_sun.year, nxt_sun.month, nxt_sun.day, nxt_sun.hour, nxt_sun.minute), (2026, 5, 3, 12, 0))

        # Shorthand @daily
        daily = cron_store.parse_schedule("@daily")
        nxt_day = datetime.fromtimestamp(daily.next_after(base, "UTC"), timezone.utc)
        self.assertEqual((nxt_day.year, nxt_day.month, nxt_day.day, nxt_day.hour, nxt_day.minute), (2026, 5, 2, 0, 0))

        # Month names
        jan_first = cron_store.parse_schedule("0 0 1 JAN *")
        nxt_jan = datetime.fromtimestamp(jan_first.next_after(base, "UTC"), timezone.utc)
        self.assertEqual((nxt_jan.year, nxt_jan.month, nxt_jan.day), (2027, 1, 1))

    def test_vixie_dom_or_dow_and_timezone(self):
        # Both DOM=15 and DOW=SUN -> matches whichever comes first
        sched = cron_store.parse_schedule("0 9 15 * SUN")
        base = datetime(2026, 5, 1, 0, 0, tzinfo=timezone.utc).timestamp()
        # May 3, 2026 is Sunday (comes before May 15)
        nxt = datetime.fromtimestamp(sched.next_after(base, "UTC"), timezone.utc)
        self.assertEqual((nxt.year, nxt.month, nxt.day, nxt.hour), (2026, 5, 3, 9))

        # Timezone Europe/Berlin (CEST = UTC+2 in May)
        tz = ZoneInfo("Europe/Berlin")
        berlin_sched = cron_store.parse_schedule("0 8 * * *")
        base_b = datetime(2026, 5, 1, 5, 0, tzinfo=timezone.utc).timestamp()  # 07:00 CEST
        nxt_ts = berlin_sched.next_after(base_b, "Europe/Berlin")
        nxt_b = datetime.fromtimestamp(nxt_ts, tz)
        self.assertEqual((nxt_b.hour, nxt_b.minute), (8, 0))
        self.assertEqual(datetime.fromtimestamp(nxt_ts, timezone.utc).hour, 6)

    def test_invalid_schedules_rejected(self):
        for bad in ("", "* * *", "60 * * * *", "* 24 * * *", "*/0 * * * *", "5-2 * * * *", "@bogus"):
            with self.assertRaises(ValueError, msg=bad):
                cron_store.parse_schedule(bad)
        with self.assertRaises(ValueError):
            cron_store.validate_timezone("Mars/Olympus_Mons")


class CronAndScriptTriggerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        for key, value in dict(STATE=self.tmp, SSH_KEY=self.tmp / "worker").items():
            self.enterContext(patch.object(worker, key, value))
        self.enterContext(patch.object(storage, "BOX", "test@host"))
        api.init()
        self.addCleanup(api.db.close)
        self.addCleanup(api.lock_file.close)
        server = api.ThreadingHTTPServer(("127.0.0.1", 0), api.Handler)
        self.url = f"http://127.0.0.1:{server.server_port}/projects"
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def call(self, path="", body=None, code=200):
        req = urllib.request.Request(
            self.url + path,
            json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": "Bearer " + api.token},
        )
        try:
            resp = urllib.request.urlopen(req, timeout=15)
        except urllib.error.HTTPError as e:
            resp = e
        with resp:
            obj = json.load(resp)
            self.assertEqual(resp.code, code, obj)
            return obj

    def _write_configs(self, scripts, cron_jobs):
        scripts_file = self.tmp / "scripts.json"
        cron_file = self.tmp / "cron.json"
        scripts_file.write_text(json.dumps(scripts), encoding="utf-8")
        cron_file.write_text(json.dumps(cron_jobs), encoding="utf-8")
        return {
            "AI_SCRIPTS": str(scripts_file),
            "AI_CRON_JOBS": str(cron_file),
        }

    def test_chat_runs_filter_origin_before_limit_and_preserve_project_view(self):
        pid = self.call("", {"name": "Werkstatt"}, 201)["id"]
        cid = self.call(f"/{pid}/chats", {"name": "Tests"}, 201)["id"]
        path = f"/{pid}/scripts?chatId={cid}"
        with patch.dict(os.environ, self._write_configs({}, {})):
            agent = api.create_script_run("check", project_id=pid, chat_id=cid,
                                          source="agent", args=["--label", "two words"])
            api.finish_script_run(agent, status="failed", exit_code=2,
                                  stdout="result", stderr="warning", truncated=True)
            manual = api.create_script_run("check", project_id=pid, chat_id=cid)
            for _ in range(31):
                api.create_script_run("other", project_id=pid, chat_id="main", source="agent")
            api.create_script_run("job", project_id=pid, chat_id=cid, source="cron", job_name="nightly")
            api.create_script_run("job", project_id=pid, chat_id=cid, source="manual", job_name="nightly")
            api.create_script_run("unknown", project_id=pid)
            api.create_script_run("other-project", project_id="other", chat_id=cid)
            runs = self.call(path + "&runScope=chat")["runs"]
            self.assertEqual([r["id"] for r in runs], [manual, agent])
            self.assertEqual(runs[1]["args"], ["--label", "two words"])
            self.assertEqual(runs[1]["stdout"], "result")
            self.assertEqual(runs[1]["stderr"], "warning")
            self.assertTrue(runs[1]["truncated"])
            self.assertEqual(len(self.call(path)["runs"]), 30)
            main = self.call(f"/{pid}/scripts?chatId=main&runScope=chat")["runs"]
            self.assertEqual(len(main), 30)
            self.assertTrue(all(r["chat"] == "main" for r in main))

    def test_cron_api_toggle_manual_run_and_history(self):
        p = self.call("", {"name": "Werkstatt"}, 201)
        pid = p["id"]
        env = self._write_configs(
            {
                "health-check": {
                    "description": "Deterministischer Check",
                    "target": "controller",
                    "content": "#!/bin/sh\necho \"check:$AI_CRON_JOB:$AI_RUN_SOURCE:$AI_PROJECT_ID:$1\"\n",
                    "secrets": [],
                    "timeout": 30,
                }
            },
            {
                "every-quarter": {
                    "description": "Alle 15 Minuten prüfen",
                    "schedule": "*/15 * * * *",
                    "script": "health-check",
                    "project": pid,
                    "args": ["ok-arg"],
                    "timezone": "UTC",
                }
            },
        )
        with patch.dict(os.environ, env):
            # Read-only create/delete rejected
            self.call("/cron", {"action": "create", "name": "x"}, code=403)

            # List cron jobs
            data = self.call("/cron")
            self.assertEqual(len(data["jobs"]), 1)
            job = data["jobs"][0]
            self.assertEqual(job["name"], "every-quarter")
            self.assertEqual(job["schedule"], "*/15 * * * *")
            self.assertEqual(job["project"], pid)
            self.assertEqual(job["projectName"], "Werkstatt")
            self.assertTrue(job["enabled"])
            self.assertTrue(job["scriptExists"])
            self.assertIsNotNone(job["nextRunAt"])
            self.assertIsNone(job["lastRun"])

            # Pause and resume
            toggled = self.call("/cron", {"action": "toggle", "name": "every-quarter", "enabled": False})
            self.assertFalse(toggled["jobs"][0]["enabled"])
            self.assertIsNone(toggled["jobs"][0]["nextRunAt"])
            toggled = self.call("/cron", {"action": "toggle", "name": "every-quarter", "enabled": True})
            self.assertTrue(toggled["jobs"][0]["enabled"])

            # Manual run (sync via wait=True)
            res = self.call("/cron", {"action": "run", "name": "every-quarter", "wait": True})
            self.assertEqual(res["exitCode"], 0)
            self.assertIn(f"check:every-quarter:manual:{pid}:ok-arg", res["stdout"])
            self.assertIsNotNone(res["runId"])

            # Run appears in /cron, /script-runs, /scripts (lastRun), and /{pid}/scripts
            cron_after = self.call("/cron")
            self.assertEqual(cron_after["jobs"][0]["lastRun"]["exitCode"], 0)
            self.assertEqual(len(cron_after["runs"]), 1)
            self.assertEqual(cron_after["runs"][0]["job"], "every-quarter")

            runs = self.call(f"/script-runs?job=every-quarter&project={pid}")
            self.assertEqual(len(runs), 1)
            self.assertEqual(runs[0]["status"], "completed")

            proj_scripts = self.call(f"/{pid}/scripts")
            self.assertEqual(len(proj_scripts["cronJobs"]), 1)
            self.assertEqual(len(proj_scripts["runs"]), 1)

            server_scripts = self.call("/scripts")
            self.assertIsNotNone(server_scripts[0]["lastRun"])
            self.assertEqual(server_scripts[0]["lastRun"]["status"], "completed")

    def test_cron_tick_scheduling_and_pause_semantics(self):
        env = self._write_configs(
            {
                "tick-script": {
                    "description": "Tick",
                    "target": "controller",
                    "content": "#!/bin/sh\necho ticked\n",
                    "secrets": [],
                    "timeout": 30,
                }
            },
            {
                "hourly-job": {
                    "schedule": "0 * * * *",
                    "script": "tick-script",
                    "timezone": "UTC",
                }
            },
        )
        with patch.dict(os.environ, env):
            t0 = datetime(2026, 5, 1, 10, 30, tzinfo=timezone.utc).timestamp()
            # First tick initializes cursor, does not fire retroactively
            self.assertEqual(api.cron_tick(now=t0, wait=True), [])
            self.assertEqual(self.call("/script-runs"), [])

            # Before 11:00 -> still nothing
            t1 = datetime(2026, 5, 1, 10, 59, tzinfo=timezone.utc).timestamp()
            self.assertEqual(api.cron_tick(now=t1, wait=True), [])

            # At 11:00 -> fires once!
            t2 = datetime(2026, 5, 1, 11, 0, 5, tzinfo=timezone.utc).timestamp()
            self.assertEqual(api.cron_tick(now=t2, wait=True), ["hourly-job"])
            runs = self.call("/script-runs")
            self.assertEqual(len(runs), 1)
            self.assertEqual(runs[0]["source"], "cron")
            self.assertEqual(runs[0]["job"], "hourly-job")

            # Same minute / 11:05 -> does not double-fire
            t3 = datetime(2026, 5, 1, 11, 5, tzinfo=timezone.utc).timestamp()
            self.assertEqual(api.cron_tick(now=t3, wait=True), [])

            # Pause job, advance past 12:00 -> must NOT fire
            self.call("/cron", {"action": "toggle", "name": "hourly-job", "enabled": False})
            t4 = datetime(2026, 5, 1, 12, 10, tzinfo=timezone.utc).timestamp()
            self.assertEqual(api.cron_tick(now=t4, wait=True), [])
            self.assertEqual(len(self.call("/script-runs")), 1)

    def test_script_triggers_ai_chat_via_cli_and_redacts_token(self):
        p = self.call("", {"name": "Monitor"}, 201)
        pid = p["id"]
        captured_turns = []
        turn_done = threading.Event()

        def fake_chat(proj, prompt, model, rid, cid, forms, effort, mode, images):
            captured_turns.append(
                {
                    "pid": proj["id"],
                    "cid": cid,
                    "prompt": prompt,
                    "mode": mode,
                }
            )
            turn_done.set()
            return {"stopReason": "end_turn"}

        env = self._write_configs(
            {
                "check-and-trigger": {
                    "description": "Prüft und triggert bei Bedarf KI-Chat",
                    "target": "controller",
                    "content": (
                        "#!/bin/sh\n"
                        "set -e\n"
                        "echo \"LEAK_TEST:$AI_TRIGGER_TOKEN\"\n"
                        "echo \"URL:$AI_TRIGGER_URL\"\n"
                        "ai-chat --list-projects >/dev/null\n"
                        "if [ \"$1\" = \"trigger\" ]; then\n"
                        "  printf 'Fehler in service-x: Disk 95%% voll\\nBitte pruefen!' | "
                        "ai-chat --project \"$2\" --new-chat --title \"Disk-Warnung\" --stdin\n"
                        "else\n"
                        "  echo 'Alles ruhig, keine KI noetig.'\n"
                        "fi\n"
                    ),
                    "secrets": [],
                    "timeout": 30,
                }
            },
            {
                "disk-watch": {
                    "schedule": "*/5 * * * *",
                    "script": "check-and-trigger",
                    "args": ["trigger", pid],
                }
            },
        )
        with patch.dict(os.environ, env), patch.object(api, "chat", side_effect=fake_chat):
            # 1) Deterministic quiet run -> no AI chat triggered!
            self.call(f"/{pid}/scripts", {"action": "enable", "name": "check-and-trigger"})
            quiet = self.call(
                f"/{pid}/scripts",
                {"action": "run", "name": "check-and-trigger", "args": ["quiet"]},
            )
            self.assertEqual(quiet["exitCode"], 0)
            self.assertEqual(quiet["triggers"], [])
            self.assertEqual(captured_turns, [])
            # Trigger token is automatically redacted from stdout!
            self.assertIn("LEAK_TEST:[REDACTED]", quiet["stdout"])

            # 2) Cron run that triggers a new AI chat with piped prompt text!
            res = self.call("/cron", {"action": "run", "name": "disk-watch", "wait": True})
            self.assertEqual(res["exitCode"], 0, res["stderr"])
            self.assertEqual(len(res["triggers"]), 1)
            trig = res["triggers"][0]
            self.assertEqual(trig["projectId"], pid)
            self.assertEqual(trig["chatName"], "Disk-Warnung")
            self.assertTrue(trig["created"])
            self.assertIn("Disk 95% voll", trig["promptPreview"])

            # Background chat turn actually executed with the piped prompt
            self.assertTrue(turn_done.wait(5), "Triggered AI chat turn did not execute")
            self.assertEqual(len(captured_turns), 1)
            self.assertEqual(captured_turns[0]["pid"], pid)
            self.assertEqual(captured_turns[0]["cid"], trig["chatId"])
            self.assertIn("Disk 95% voll", captured_turns[0]["prompt"])

            # Audit event exists in the triggered chat's history
            hist = self.call(f"/{pid}/history?chatId={trig['chatId']}&compact=1")
            cron_events = [e["event"]["cronTrigger"] for e in hist["events"] if "cronTrigger" in e["event"]]
            self.assertEqual(len(cron_events), 1)
            self.assertEqual(cron_events[0]["job"], "disk-watch")
            self.assertEqual(cron_events[0]["script"], "check-and-trigger")

            # Run history persists the trigger link
            runs = self.call("/script-runs?job=disk-watch")
            self.assertEqual(len(runs), 1)
            self.assertEqual(len(runs[0]["triggers"]), 1)
            self.assertEqual(runs[0]["triggers"][0]["chatId"], trig["chatId"])

            # Trigger token expires immediately after script exits
            url_line = next(
                line for line in res["stdout"].splitlines() if line.startswith("URL:")
            )
            trig_url = url_line.split("URL:", 1)[1].strip()
            req = urllib.request.Request(
                trig_url + "/trigger",
                json.dumps({"project": pid, "prompt": "after-exit"}).encode(),
                headers={
                    "Authorization": "Bearer bogus-or-expired",
                    "Content-Type": "application/json",
                },
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=5)
            self.assertEqual(ctx.exception.code, 401)

    def test_worker_cron_respects_start_vm_guard(self):
        p = self.call("", {"name": "WorkerProj"}, 201)
        pid = p["id"]
        env = self._write_configs(
            {
                "vm-job-script": {
                    "description": "Runs on worker",
                    "target": "worker",
                    "content": "#!/bin/sh\necho on-vm\n",
                    "secrets": [],
                    "timeout": 30,
                }
            },
            {
                "vm-no-start": {
                    "schedule": "@daily",
                    "script": "vm-job-script",
                    "project": pid,
                    "startVm": False,
                }
            },
        )
        with patch.dict(os.environ, env):
            self.call("/cron", {"action": "run", "name": "vm-no-start", "wait": True}, code=409)
            runs = self.call("/script-runs?job=vm-no-start")
            self.assertEqual(len(runs), 1)
            self.assertEqual(runs[0]["status"], "error")
            self.assertIn("startVm", runs[0]["error"])

    def test_noexec_tmpdir_uses_prebuilt_bin_and_shebang_interpreter(self):
        self.assertEqual(
            scripts_store._script_command(Path("/tmp/s"), "#!/bin/sh -e\necho hi\n", ["a"]),
            ["/bin/sh", "-e", "/tmp/s", "a"],
        )
        self.assertEqual(
            scripts_store._script_command(Path("/tmp/s"), "#!/usr/bin/env python3\n", ["x"]),
            ["/usr/bin/env", "python3", "/tmp/s", "x"],
        )
        self.assertEqual(
            scripts_store._script_command(Path("/tmp/s"), "echo hi\n", ["a"]),
            ["/bin/sh", "/tmp/s", "a"],
        )

        prebuilt_dir = self.tmp / "nix-store-bin"
        prebuilt_dir.mkdir()
        prebuilt_cli = prebuilt_dir / "ai-chat"
        prebuilt_cli.write_text("#!/bin/sh\necho prebuilt-ok\n", encoding="utf-8")
        prebuilt_cli.chmod(0o755)

        with patch.object(scripts_store, "PREBUILT_BIN_DIR", prebuilt_dir):
            res = scripts_store.run_on_controller(
                {
                    "name": "noexec-test",
                    "content": "#!/bin/sh\nwhich ai-chat\nai-chat\n",
                    "timeout": 15,
                },
                {},
                trigger_url="http://127.0.0.1:9",
                trigger_token="tok-123456",
            )
        self.assertEqual(res["exitCode"], 0, res["stderr"])
        self.assertIn(str(prebuilt_cli), res["stdout"])
        self.assertIn("prebuilt-ok", res["stdout"])


if __name__ == "__main__":
    unittest.main()
