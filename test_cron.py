from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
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

    def test_widget_cli_and_snapshot(self):
        pid = self.call("", {"name": "Server"}, 201)["id"]
        cid = self.call(f"/{pid}/chats", {"name": "Update"}, 201)["id"]
        scripts = {"check": {"target": "controller", "content": f"""#!/bin/sh
set -e
echo normal
test "$AI_WIDGET_SUPPORTED" = 1
echo "<strong>$AI_TRIGGER_TOKEN &amp; a&amp;bcd</strong>" | ai-chat --widget 'Status a&bcd' --chat {cid}
if echo '<p>second</p>' | ai-chat --widget 'Duplicate'; then exit 1; fi
"""}}
        jobs = {"daily": {"schedule": "@daily", "script": "check", "project": pid}}
        with patch.dict(os.environ, self._write_configs(scripts, jobs)), patch.object(
            scripts_store, "resolve_bound_secrets", return_value={"key": b"a&bcd"}
        ):
            self.call("/widgets", {}, code=405)
            self.assertEqual(self.call("/widgets"), [])
            run = self.call("/cron", {"action": "run", "name": "daily", "wait": True})
            self.assertEqual(run["exitCode"], 0, run["stderr"])
            self.assertEqual(run["stdout"], "normal\n")
            self.assertEqual(run["triggers"], [])
            widget, = self.call("/widgets")
            self.assertEqual(widget["title"], "Status [REDACTED]")
            self.assertEqual(widget["content"][0], ["strong", ["[REDACTED] & [REDACTED]"]])
            self.assertEqual(widget["chats"][0]["chatId"], cid)
            self.assertEqual(widget["job"], "daily")
            self.assertFalse(widget["stale"])
            self.assertNotIn("stdout", widget)
            def start():
                return api.create_script_run("check", project_id=pid, chat_id="main", job_name="daily")
            older, newer = start(), start()
            api.finish_script_run(newer, status="completed", widget={"title": "New", "content": ["ok"]})
            api.finish_script_run(older, status="completed", widget={"title": "Old", "content": ["old"]})
            latest, = self.call("/widgets")
            self.assertEqual(latest["title"], "New")
            self.assertEqual(latest["id"], widget["id"])
            self.assertFalse(latest["stale"])
            self.assertEqual(latest["chats"], [])
            api.finish_script_run(start(), status="failed", widget={"title": "Invalid"})
            with patch.object(api, "MAX_SCRIPT_RUNS", 1):
                api.create_script_run("other")
            stale, = self.call("/widgets")
            self.assertEqual(stale["runId"], newer)
            self.assertTrue(stale["stale"])
            self.assertEqual(stale["lastStatus"], "failed")
        with patch.dict(os.environ, self._write_configs({}, {})):
            self.assertEqual(self.call("/widgets"), [])

    def test_json_data_feeds_multiple_views_and_combines_sources(self):
        pid = self.call("", {"name": "Controller"}, 201)["id"]
        cid = self.call(f"/{pid}/chats", {"name": "Release"}, 201)["id"]
        scripts = {"publish": {"content": f"""#!/bin/sh
set -e
test "$AI_DATA_SUPPORTED" = 1
echo normal
echo '{{"rev":"abc","extra":"internal"}}' | ai-chat --data --chat {cid}
if echo '<p>second</p>' | ai-chat --widget 'Duplicate'; then exit 1; fi
"""}, "status": {"content": "echo test"}}
        jobs = {"daily": {"schedule": "@daily", "script": "publish", "project": pid}}
        env = self._write_configs(scripts, jobs)
        manifest = self.tmp / "views.json"
        env["AI_WIDGETS"] = str(manifest)

        def view(inputs, code):
            return dict(title="Check", inputs=inputs, storePaths=["/nix/store/test"],
                        content=f"""#!{sys.executable}
import json, os, sys
assert 'AI_TRIGGER_TOKEN' not in os.environ
data = json.load(sys.stdin)
assert set(data) == {set(inputs)!r}
{code}
""")

        manifest.write_text(json.dumps({
            "compare": view({"published":"publish", "active":"status"}, """
left, right = data["published"], data["active"]
if right["data"] == {"rev": "broken"}:
    print("<script>bad</script>")
elif left["stale"]:
    print(left["status"])
elif left["data"] is None or right["data"] is None:
    print("partial")
else:
    print("match" if left["data"]["rev"] == right["data"]["rev"] else "diff")
"""),
            "summary": view({"p":"publish"}, 'print((data["p"]["data"] or {}).get("rev", "unknown"))'),
        }))

        def cards():
            return {item["id"]: item for item in self.call("/widgets")}

        def status(rev):
            rid = api.create_script_run("status")
            api.finish_script_run(rid, status="completed", widget={"data":{"rev":rev}})

        # Use the local Python interpreter for these trusted test fixtures only.
        with patch.dict(os.environ, env), patch.object(scripts_store, "_resolve_bwrap_binary", return_value=None), \
                patch.object(scripts_store, "render_widget", wraps=scripts_store.render_widget) as render:
            api.refresh_widget_views()
            self.assertEqual(render.call_count, 2)
            self.assertIn("partial", str(cards()["view:compare"]["content"]))
            run = self.call("/cron", {"action": "run", "name": "daily", "wait": True})
            self.assertEqual(run["exitCode"], 0, run["stderr"])
            self.assertEqual(run["stdout"], "normal\n")
            self.assertEqual(render.call_count, 4)
            self.assertIn("abc", str(cards()["view:summary"]["content"]))
            status("xyz")
            self.assertIn("diff", str(cards()["view:compare"]["content"]))
            status("abc")
            card = cards()["view:compare"]
            self.assertIn("match", str(card["content"]))
            self.assertEqual(card["chats"][0]["chatId"], cid)
            self.assertNotIn("internal", str(cards()))
            self.assertTrue(all(card["inputTimes"].values()))
            self.assertEqual(render.call_count, 6)  # Reads never render.
            status("broken")
            stale = cards()["view:compare"]
            self.assertEqual(stale["lastStatus"], "render_error")
            self.assertEqual(stale["content"], card["content"])
            self.assertEqual(stale["inputTimes"], card["inputTimes"])
            status("xyz")
            self.assertFalse(cards()["view:compare"]["stale"])
            # A removed chat cannot invalidate a visible source, even on a failed attempt.
            hidden = api.create_script_run("publish", project_id=pid, chat_id="removed")
            api.finish_script_run(hidden, status="failed")
            self.assertIn("diff", str(cards()["view:compare"]["content"]))
            rid = api.create_script_run("publish", project_id=pid, chat_id=cid)
            api.finish_script_run(rid, status="failed", stderr="hidden log")
            self.assertIn("failed", str(cards()["view:compare"]["content"]))
            self.assertNotIn("hidden log", str(cards()))
            with patch.dict(os.environ, self._write_configs(scripts, {})):
                self.assertEqual(cards()["view:compare"]["content"], [])

    def test_widget_actions_require_manifest_and_project_enablement(self):
        pid = self.call("", {"name": "Controller"}, 201)["id"]
        env = self._write_configs({"probe": {"content": "echo manual"}}, {})
        manifest = self.tmp / "views.json"
        env["AI_WIDGETS"] = str(manifest)
        html = "<h3>Sample</h3><widget-action>sample</widget-action>"
        view = dict(title="Card", inputs={"sample": "probe"}, storePaths=["/nix/store/test"],
                    content="echo test", actions={"sample": {"label": "Check", "confirmation": "Run?"}})
        manifest.write_text(json.dumps({"check": view}))
        with patch.dict(os.environ, env), patch.object(scripts_store, "run_on_controller") as run:
            run.return_value = dict(exitCode=0, timedOut=False, truncated=False, stdout=html, stderr="", durationMs=5)
            api.refresh_widget_views()

            def action():
                card, = self.call("/widgets")
                entry, = card["actions"]
                return entry

            self.assertEqual(action()["projects"], [])
            path = f"/{pid}/scripts"
            self.call(path, {"action": "enable", "name": "probe"})
            self.assertEqual(action(), dict(alias="sample", script="probe", label="Check",
                                            confirmation="Run?", running=False, projectless=False,
                                            projects=[dict(id=pid, name="Controller")]))
            self.assertEqual(run.call_count, 1)
            rid = api.create_script_run("probe", project_id=pid)
            self.assertTrue(action()["running"])
            api.finish_script_run(rid, status="completed")
            self.assertFalse(action()["running"])
            body = {"action": "run", "name": "probe", "args": [], "chatId": "main"}
            self.assertEqual(self.call(path, body)["exitCode"], 0)
            self.call(path, {"action": "disable", "name": "probe"})
            self.assertEqual(action()["projects"], [])
            self.call(path, body, code=403)
            view["actions"] = {}
            manifest.write_text(json.dumps({"check": view}))
            self.assertEqual(self.call("/widgets")[0]["actions"], [])
        with self.assertRaises(ValueError):
            scripts_store.parse_widget({"html": html, "title": "Direct"}, {}, None)

    def test_widget_history_migration_preserves_manual_runs(self):
        rid = api.create_script_run("probe", source="manual", project_id="app", chat_id="main")
        api.finish_script_run(rid, status="completed", stdout="previous")
        with api.db:
            api.db.execute("ALTER TABLE script_runs DROP COLUMN widget")
        api.db.close()
        api.lock_file.close()
        api.init()
        self.addCleanup(api.db.close)
        self.addCleanup(api.lock_file.close)
        row, = self.call("/script-runs")
        self.assertEqual((row["source"], row["chat"], row["stdout"], row["widget"]),
                         ("manual", "main", "previous", None))

    def test_widget_runs_have_no_originating_chat_and_require_explicit_permission(self):
        pid = self.call("", {"name": "Controller"}, 201)["id"]
        env = self._write_configs({"probe": {"content": """#!/bin/sh
set -e
echo "$AI_RUN_SOURCE/$AI_PROJECT_ID/$AI_CHAT_ID"
echo '{"rev":1}' | ai-chat --data
"""}}, {})
        manifest = self.tmp / "views.json"
        env["AI_WIDGETS"] = str(manifest)
        action = {"label": "Check", "confirmation": "Run?"}
        views = {"check": dict(title="Card", inputs={"sample": "probe"}, storePaths=["/nix/store/test"],
                               content="echo test", actions={"sample": action})}
        manifest.write_text(json.dumps(views))
        path = "/widgets/run"
        body = dict(widget="view:check", action="sample", project=pid)
        with patch.dict(os.environ, env), patch.object(scripts_store, "_resolve_bwrap_binary", return_value=None):
            self.call(path, code=405)
            self.call(path, body, 403)
            self.call(f"/{pid}/scripts", {"action": "enable", "name": "probe"})
            self.call(path, dict(body, project=None), 403)
            self.call(path, dict(body, action="probe"), 403)
            self.call(path, dict(body, args=["extra"]), 400)
            self.call(path, dict(body, chatId="main"), 400)
            self.assertEqual(self.call("/script-runs"), [])
            run = self.call(path, body)
            self.assertEqual(run["exitCode"], 0, run)
            self.assertEqual(run["stdout"].strip(), f"widget/{pid}/")
            self.assertEqual(api._script_outputs()[1]["probe"]["data"], {"rev": 1})
            row, = self.call(f"/{pid}/scripts")["runs"]
            self.assertEqual((row["source"], row["widget"], row["project"], row["chat"]),
                             ("widget", "Card", pid, None))
            self.assertEqual(self.call(f"/{pid}/scripts?runScope=chat")["runs"], [])
            self.assertNotIn("runs", self.call("/cron?jobsOnly=1"))
            self.assertEqual(self.call("/script-runs?id=" + str(run["runId"])), [row])
            self.call("/script-runs?id=99999999999999999999", code=400)
            api.create_script_run("other", source="widget")
            api.create_script_run("probe", source="agent")
            summary, = self.call("/script-runs?summary=1&script=missing&script=probe&source=widget&limit=1")
            self.assertEqual(summary["id"], run["runId"])
            self.assertFalse({"args","stdout","stderr","triggers","error"} & summary.keys())
            self.call(f"/{pid}/scripts", {"action": "disable", "name": "probe"})
            self.call(path, body, 403)
            action["projectless"] = True
            manifest.write_text(json.dumps(views))
            self.assertTrue(self.call("/widgets")[0]["actions"][0]["projectless"])
            self.call(path, body, 400)
            result = self.call(path, dict(body, project=None))
            self.assertEqual(result["stdout"].strip(), "widget//")
            self.assertIsNone(self.call("/script-runs")[0]["project"])

    def test_device_specific_widget_uses_cached_history_without_exposing_other_entries(self):
        env = self._write_configs({"probe": {"content": "echo test"}}, {})
        manifest = self.tmp / "views.json"
        env["AI_WIDGETS"] = str(manifest)
        html = ("<p><client-revision></client-revision><client-behind>history</client-behind></p>"
                "<code><client-revision>full</client-revision></code>"
                "<client-build>history</client-build>")
        manifest.write_text(json.dumps({"versions": {
            "inputs": {"history": "probe"}, "title": "Versionen", "storePaths": ["/nix/store/test"],
            "content": "echo test",
        }}))
        old, new = "a"*40, "a"*39 + "b"
        with patch.dict(os.environ, env), patch.object(scripts_store, "run_on_controller") as run:
            run.return_value = dict(exitCode=0, timedOut=False, truncated=False, stdout=html)
            api.finish_script_run(api.create_script_run("probe"), status="completed",
                                  widget={"data": {"build": 204, "behind": {old: 5, new: 0}}})

            def content(revision):
                card, = self.call("/widgets?clientRevision=" + revision)
                return card["content"]

            self.assertEqual(content(old), [["p", [old[:10], "5"]], ["code", [old]], "199"])
            self.assertEqual(content(new), [["p", [new[:10], "0"]], ["code", [new]], "204"])
            self.assertEqual(content("b"*40)[0][1][1], "–")
            self.assertEqual(content("bad")[0][1], ["–", "–"])
            self.assertEqual(run.call_count, 1)
            api.finish_script_run(api.create_script_run("probe"), status="failed")
            self.assertEqual(content(old)[0][1][1], "–")
            self.assertEqual(content(old)[-1], "199")
            run.return_value["exitCode"] = 1
            api.finish_script_run(api.create_script_run("probe"), status="completed",
                                  widget={"data": {"behind": {old: 9}}})
            self.assertEqual(content(old)[0][1][1], "–")
        with self.assertRaises(ValueError):
            scripts_store.parse_widget({"html": html, "title": "Direct"}, {}, None)

    def test_json_validation_redaction_and_renderer_restrictions(self):
        cleaned = scripts_store.parse_widget(
            {"data":{"a&bcd":[{"token":"abc123xyz", "numeric":56789}]}},
            {"key":b"a&bcd","pin":b"56789"}, "abc123xyz")
        self.assertEqual(cleaned["data"]["[REDACTED]"], [{"token":"[REDACTED]", "numeric":"[REDACTED]"}])
        deep = {}
        for _ in range(34):
            deep = {"nested": deep}
        for data in ([], 1, None, deep, {"k":float("inf")}, {"k":float("nan")}, {"k":"x"*65536}):
            with self.assertRaises(ValueError):
                scripts_store.parse_widget({"data":data}, {}, None)
        view = dict(content="echo ok", title="Widget", network=True, writePaths=["/tmp"])
        with self.assertRaises(ValueError):
            scripts_store.render_widget("check", view, {})
        view["storePaths"] = ["/nix/store/test"]
        with patch.object(scripts_store, "run_on_controller") as run:
            run.return_value = dict(exitCode=0, timedOut=False, truncated=False, stdout="ok")
            scripts_store.render_widget("check", view, {"input":{}})
            script, secrets = run.call_args.args
            self.assertFalse(script["network"])
            self.assertTrue(script["sandbox"])
            self.assertNotIn("writePaths", script)
            self.assertEqual(secrets, {})
            self.assertEqual(set(run.call_args.kwargs), {"source", "stdin_bytes"})
            self.assertEqual(json.loads(run.call_args.kwargs["stdin_bytes"]), {"input":{}})

    def test_cron_watch_paths_skip_unchanged_retry_failures_and_allow_manual(self):
        signal = Path(self.enterContext(tempfile.TemporaryDirectory())) / "status"
        job = {"script": "probe", "schedule": "* * * * *", "watchPaths": [str(signal)]}
        env = self._write_configs({"probe": {"content": "echo ok"}}, {"watch": job})
        with patch.dict(os.environ, env), patch.object(scripts_store, "run_on_controller") as run:
            run.return_value = dict(exitCode=0, timedOut=False, durationMs=1, stdout="ok", stderr="", truncated=False)
            t = 1800000000
            self.assertEqual(api.cron_tick(t, wait=True), [])
            self.assertEqual(api.cron_tick(t + 60, wait=True), ["watch"])
            self.assertEqual(api.cron_tick(t + 120, wait=True), [])
            self.assertEqual(len(self.call("/script-runs")), 1)
            self.call("/cron", {"action": "run", "name": "watch", "wait": True})
            signal.write_text("pending")
            run.return_value["exitCode"] = 1
            self.assertEqual(api.cron_tick(t + 180, wait=True), ["watch"])
            run.return_value["exitCode"] = 0
            self.assertEqual(api.cron_tick(t + 240, wait=True), ["watch"])
            self.assertEqual(api.cron_tick(t + 300, wait=True), [])
            signal.unlink()
            self.assertEqual(api.cron_tick(t + 360, wait=True), ["watch"])
            self.assertEqual(run.call_count, 5)

    def test_widget_markup_limits(self):
        for html in ("<script>alert(1)</script>", "<img src=x>", "<b onclick=x>bad</b>",
                     "<a href='file:///'>link</a>", "<p>", "x"*32769, "<br>"*1025,
                     "<b>"*13 + "x" + "</b>"*13):
            with self.assertRaises(ValueError):
                scripts_store.parse_widget({"title": "Test", "html": html}, {}, "token")
        widget = scripts_store.parse_widget(
            {"title": "Test", "html": "<p>&lt;script&gt;<br/>Text</p>"}, {}, "token"
        )
        self.assertEqual(widget["content"], [["p", ["<script>", ["br", []], "Text"]]])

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
            self.assertEqual(runs[1]["chatName"], "Tests")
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
                        "echo '<p>Check</p>' | ai-chat --widget Disk\n"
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
            widget = next(w for w in self.call("/widgets") if w["job"] == "disk-watch")
            self.assertEqual(widget["chats"][0]["chatId"], trig["chatId"])
            self.assertNotIn("promptPreview", widget["chats"][0])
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
