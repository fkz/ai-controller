import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch, Mock
import urllib.request
import urllib.error

import api
import account
import agy_login
import push
import usage
import storage
import worker


def quota_logs(log):
    return [json.loads(call.args[0].removeprefix("quota_resume "))
            for call in log.call_args_list if str(call.args[0]).startswith("quota_resume ")]


def adapter(session, text):
    proc = Mock()
    proc.stdin = io.StringIO()
    proc.stdin.close = lambda: None
    proc.stdout = io.StringIO(
        "".join(
            json.dumps(msg) + "\n"
            for msg in [
                {"id": 1, "result": {"protocolVersion": 1}},
                {"id": 4, "result": {}},
                {"method": "session/update", "params": {"update": {"text": "replay"}}},
                {"id": 2, "result": {"sessionId": session}},
                {"method": "session/update", "params": {"update": {"text": text}}},
                {"id": 3, "result": {"stopReason": "end_turn"}},
            ]
        )
    )
    return proc


class Lifecycle(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(api, "chat_convenience_prompt", return_value="{}"))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for key, value in dict(
            STATE=Path(tmp.name), SSH_KEY=Path(tmp.name) / "worker"
        ).items():
            self.enterContext(patch.object(worker, key, value))
        self.enterContext(patch.object(storage, "BOX", "test@host"))
        api.init()
        self.addCleanup(api.db.close)
        self.addCleanup(api.lock_file.close)
        server = api.ThreadingHTTPServer(("127.0.0.1", 0), api.Handler)
        self.url = "http://127.0.0.1:%s/projects" % server.server_port
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def test_last_reply_per_chat(self):
        project = {"id": "p", "chats": {"other": {"name": "Other"}}}
        api.event(project, {"role": "user", "text": "Hi"})
        api.event(project, {"sessionUpdate": "agent_message_chunk",
                            "content": {"type": "text", "text": "Hello"}}, "other")
        expected = api.history(project)[-1]["time"]
        api.event(project, {"stopReason": "end_turn"}, "other")
        main, other = api.public(project)["chats"]
        self.assertIsNone(main["lastReplyAt"])
        self.assertEqual(other["lastReplyAt"], expected)

    def call(self, path="", body=None, code=200, token=None):
        req = urllib.request.Request(
            self.url + path,
            json.dumps(body).encode() if body != None else None,
            headers={"Authorization": "Bearer " + (token or api.token)},
        )
        try:
            resp = urllib.request.urlopen(req, timeout=5)
        except urllib.error.HTTPError as e:
            resp = e
        with resp:
            obj = json.load(resp)
            self.assertEqual(resp.code, code, obj)
            return obj

    def test_managed_projects(self):
        self.addCleanup(api.configure_projects, None)
        pid = self.call("", {"name": "old"}, 201)["id"]
        spec = {pid: dict(name="new", repositories={}, newChat="empty")}
        api.configure_projects(spec)
        self.call("", {"name": "blocked"}, 403)
        cid = self.call(f"/{pid}/chats", {"auth": "google"}, 201)["id"]
        api.configure_projects({})
        self.assertEqual(self.call(), [])
        self.call(f"/{pid}/history", code=404)
        api.configure_projects(spec)
        self.assertEqual(self.call()[0]["name"], "new")
        self.assertEqual([c["auth"] for c in self.call()[0]["chats"]], ["chatgpt", "google"])
        self.assertEqual(api.projects()[pid]["chats"][cid]["setup"], "empty")

    def test_init_loads_managed_projects_from_env(self):
        import os

        old_pid = self.call("", {"name": "legacy"}, 201)["id"]
        manifest = worker.STATE / "projects.json"
        spec = {"signal": dict(name="Signal", repositories={}, newChat="worktree")}
        manifest.write_text(json.dumps(spec))
        api.db.close()
        api.lock_file.close()
        with patch.dict(os.environ, {"AI_PROJECTS": str(manifest)}):
            api.init()
        self.addCleanup(api.db.close)
        self.addCleanup(api.lock_file.close)
        self.addCleanup(api.configure_projects, None)
        listed = self.call()
        self.assertEqual([p["id"] for p in listed], ["signal"])
        self.assertNotIn(old_pid, [p["id"] for p in listed])
        self.assertEqual(worker.specs, spec)
        self.call("", {"name": "blocked"}, 403)
        with patch.object(api, "configure_projects") as configure, patch.object(push, "notify") as notify:
            api.notify_push("completed")
        notify.assert_called_once()
        configure.assert_not_called()

    def test_migrate_mcp_server_grants(self):
        api.save({
            "id": "legacy",
            "permissionGrants": [
                {"kind": "mcp", "server": "secrets", "tool": "list_secrets",
                 "label": "MCP „secrets/list_secrets“"},
                {"kind": "command_prefix", "prefix": "git fetch",
                 "label": "Befehle „git fetch …“"},
            ],
            "agyAllowRules": ["mcp(secrets/list_secrets)", "command(git fetch)"],
            "secrets": ["deploy-token"],
        }, "off")
        api._migrate_mcp_server_grants()
        p = api.projects()["legacy"]
        self.assertEqual(p["permissionGrants"][0]["server"], "ai_controller")
        self.assertEqual(p["permissionGrants"][0]["label"], "MCP „ai_controller/list_secrets“")
        self.assertEqual(p["permissionGrants"][1]["prefix"], "git fetch")
        self.assertEqual(p["agyAllowRules"], ["mcp(ai_controller/list_secrets)", "command(git fetch)"])
        self.assertEqual(p["secrets"], ["deploy-token"])
        # Idempotent: a second run changes nothing.
        api._migrate_mcp_server_grants()
        self.assertEqual(api.projects()["legacy"], p)

    def test_failed_install_removes_only_new_vm(self):
        pid = self.call("", {"name": "new"}, 201)["id"]
        server = dict(id=42, public_net={"ipv4": {"ip": "1.1.1.1"}, "ipv6": None})
        spec = dict(image="worker.img", controllerAddress="9.9.9.9")
        with patch.object(worker, "specs", {pid: spec}), patch.object(worker, "secret"), \
                patch.object(worker, "create", return_value=server), \
                patch.object(worker, "find", return_value=server), \
                patch.object(worker, "install", side_effect=TimeoutError), \
                patch.object(worker, "remove") as remove, patch.object(worker, "backup") as backup:
            self.call(f"/{pid}/start", {}, 502)
            remove.assert_called_once()
            backup.assert_not_called()
            self.assertEqual(api.projects()[pid]["status"], "off")

    def test_start_resets_status_on_4xx_cloud_error_and_keeps_starting_on_5xx(self):
        pid = self.call("", {"name": "signal"}, 201)["id"]
        unavail = worker.CloudError(412, "resource_unavailable", "error during placement")
        server_err = worker.CloudError(500, "server_error", "internal failure")
        with patch.object(worker, "secret", return_value="key"), patch.object(
            worker, "create", side_effect=[unavail, server_err]
        ) as create, patch.object(worker, "find", return_value=None) as find:
            res = self.call(f"/{pid}/start", {}, 502)
            self.assertEqual(
                res["error"],
                "Hetzner HTTP 412 (resource_unavailable): error during placement",
            )
            proj = api.projects()[pid]
            self.assertEqual(proj["status"], "off")
            self.assertNotIn("instance", proj)

            res2 = self.call(f"/{pid}/start", {}, 502)
            self.assertEqual(
                res2["error"],
                "Hetzner HTTP 500 (server_error): internal failure",
            )
            self.assertEqual(api.projects()[pid]["status"], "starting")
            self.assertEqual(create.call_count, 2)
            find.assert_not_called()

            res3 = self.call(f"/{pid}/start", {}, 409)
            self.assertIn("No VM found", res3["error"])
            find.assert_called_once()

    def test_start_logs_vm_ip_type_location_and_mode(self):
        pid = self.call("", {"name": "server"}, 201)["id"]
        fake_server = {
            "id": 182909299,
            "server_type": {"name": "cpx22"},
            "datacenter": {"name": "hel1-dc2", "location": {"name": "hel1"}},
        }
        buf = io.StringIO()

        def fake_create(proj):
            proj["from_snapshot"] = True
            return fake_server

        def fake_address(proj, srv):
            proj["ipv6"] = "2a01:4f9:c014:57f9::1/64"
            return "5.222.66.11"

        with patch.object(worker, "secret", return_value="key"), patch.object(
            worker, "create", side_effect=fake_create
        ), patch.object(worker, "address", side_effect=fake_address), patch.object(
            worker, "ready"
        ), patch("sys.stdout", buf):
            self.call(f"/{pid}/start", {}, 200)

        self.assertIn(
            f"Worker {pid}: VM 182909299 ip=5.222.66.11 ipv6=2a01:4f9:c014:57f9::1/64 type=cpx22 location=hel1 mode=snapshot",
            buf.getvalue(),
        )

    def test_chat_name(self):
        pid = self.call("", {"name": "demo"}, 201)["id"]
        path = "/" + pid
        chat = self.call(path + "/chats", {}, 201)
        self.assertEqual(chat["name"], "Neuer Chat")
        self.assertIsInstance(chat.get("createdAt"), (int, float))
        listed = next(c for c in self.call()[0]["chats"] if c["id"] == chat["id"])
        self.assertEqual(listed.get("createdAt"), chat["createdAt"])
        cid = chat["id"]
        proc = adapter(cid, "ok")
        def chunk(session, text):
            return dict(method="session/update", params=dict(sessionId=session, update=dict(
                sessionUpdate="agent_message_chunk", content=dict(type="text", text=text))))
        messages = [json.loads(line) for line in proc.stdout]
        messages[-2] = chunk(cid, "Paris")
        api.chat_convenience_prompt.return_value = "Frankreichs Hauptstadt"
        proc.stdout = io.StringIO("".join(json.dumps(m) + "\n" for m in messages))
        with patch.object(api, "start"), patch.object(account, "access", return_value="token"), patch.object(worker, "connect", return_value=proc):
            self.call(path + "/chat", dict(chatId=cid, prompt="Hauptstadt?"))
            self.assertTrue(api.wait_turn_meta())
        project = api.projects()[pid]
        self.assertEqual(project["chats"][cid]["name"], "Frankreichs Hauptstadt")
        self.assertNotIn("Frankreichs Hauptstadt", str(api.history(project, cid)))
        self.assertIn("Paris", api.chat_convenience_prompt.call_args.args[2])
        self.call(path + "/chats", dict(chatId=cid, name=" Reisen "))
        self.assertEqual(api.projects()[pid]["chats"][cid]["name"], "Reisen")

    def test_google_login(self):
        self.call("/google", token="bad", code=401)
        self.assertEqual(self.call("/google")["state"], "disconnected")
        proc = Mock(returncode=0, stdout=io.StringIO("https://accounts.google.com/test\n"))
        with patch.object(agy_login.subprocess, "Popen", return_value=proc):
            self.assertEqual(self.call("/google", {"action": "login"})["state"], "pending")
            token = agy_login.credentials()[0]
            token.parent.mkdir(parents=True)
            token.write_text("test-only")
            self.assertEqual(self.call("/google", {"action": "confirm", "code": "abc"}),
                             {"state": "connected"})
            proc.communicate.assert_called_once_with("abc\n", timeout=60)
            self.assertEqual(agy_login.access(), "legacy dGVzdC1vbmx5")
            self.call("/google", {"action": "logout"})
            self.assertFalse(token.exists())

    def test_google_unified_worker(self):
        import shlex
        import subprocess
        legacy, unified, marker = agy_login.credentials()
        marker.parent.mkdir(parents=True)
        legacy.write_text("obsolete")
        marker.touch()
        self.assertEqual(agy_login.status()["state"], "disconnected")
        unified.write_text("test-only")
        key = agy_login.access()
        self.assertEqual(key, "unified dGVzdC1vbmx5")
        with patch.object(worker, "ssh", side_effect=lambda p, cmd: cmd), \
                patch.object(subprocess, "run"), patch.object(subprocess, "Popen") as start:
            worker.connect({"auth": "google"}, key, "abc")
            script = shlex.split(start.call_args.args[0])[-1]
            data = start.return_value.stdin.write.call_args.args[0]
        root = worker.STATE / "profiles"
        script = script.replace("/home/runner/.agy-chats", str(root))
        script = script.replace("/usr/local/bin/agy acp", """
            test -f "$token-unified-session"
            test "$(cat "$token-unified")" = test-only
            test ! -e "$token"
            read -r line
            test "$line" = rpc
        """)
        subprocess.run(["/bin/sh", "-c", script], input=data + "rpc\n", text=True, check=True)
        self.assertFalse(list(root.rglob("antigravity-oauth-token*")))

    def test_codex_load_error_preserves_session(self):
        pid = self.call("", {"name": "demo"}, 201)["id"]
        path = "/" + pid
        failed = adapter("unused", "")
        failed.stdout = io.StringIO('{"id":1,"result":{}}\n'
            '{"id":2,"error":{"code":-32603,"message":"Internal error",'
            '"data":{"message":"no rollout found for thread id private"}}}\n')
        retry = adapter("original", "again")
        with patch.object(api, "start"), patch.object(account, "access", return_value="token"), \
                patch.object(worker, "connect", side_effect=[adapter("original", "hello"), failed, retry]):
            self.call(path + "/chat", {"prompt": "Hi"})
            history = self.call(path + "/history")
            error = self.call(path + "/chat", {"prompt": "next"}, 502)["error"]
            self.assertIn("session/load · ACP-Fehler -32603", error)
            self.assertIn("0682c5f2076f", error)
            self.assertIn("Sitzungsdatei nicht gefunden", error)
            self.assertNotIn("private", error)
            self.assertNotIn("original", error)
            self.assertNotIn("session/new", failed.stdin.getvalue())
            self.assertEqual(self.call(path + "/history")[:len(history)], history)
            self.call(path + "/chat", {"prompt": "retry"})
            load = json.loads(retry.stdin.getvalue().splitlines()[1])
            self.assertEqual(load["method"], "session/load")
            self.assertEqual(load["params"]["sessionId"], "original")

    def test_codex_recovery_from_controller_history(self):
        pid = self.call("", {"name": "demo"}, 201)["id"]
        path = "/" + pid
        restored = adapter("replacement", "done")
        with patch.object(api, "start"), patch.object(account, "access", return_value="token"), \
                patch.object(worker, "connect", side_effect=[
                    adapter("original", "hello"), adapter("unused", ""), restored]):
            self.call(path + "/chat", {"prompt": "previous question"})
            history = self.call(path + "/history")
            self.call(path + "/chat", {"prompt": "next", "recoverSession": "stale"}, 409)
            self.assertEqual(api.projects()[pid]["session"], "original")
            self.call(path + "/chat", {"prompt": "next", "recoverSession": "0682c5f2076f"})
            calls = list(map(json.loads, restored.stdin.getvalue().splitlines()))
            self.assertEqual(calls[1]["method"], "session/new")
            prompt = calls[-1]["params"]["prompt"][0]["text"]
            self.assertIn("previous question", prompt)
            self.assertIn("Wiederherstellung", prompt)
            self.assertTrue(prompt.endswith("next"))
            self.assertEqual(self.call(path + "/history")[:len(history)], history)
            markers = [row for row in self.call(path + "/history") if row["event"].get("sessionRecovered")]
            self.assertEqual(len(markers), 1)
            self.assertGreater(markers[0]["time"], 0)
            self.assertEqual(api.projects()[pid]["session"], "replacement")
            self.assertEqual(api.projects()[pid]["previousCodexSessions"], ["original"])

    def test_google_auth_error(self):
        p = self.call("", {"name": "google", "auth": "google"}, 201)
        proc = adapter("test", "unused")
        proc.stdout = io.StringIO('{"id":1,"result":{}}\n'
                                  '{"id":2,"error":{"code":-32000,"message":"private"}}\n')
        with patch.object(api, "start"), patch.object(agy_login, "access", return_value="token"), \
                patch.object(worker, "connect", return_value=proc):
            result = self.call("/" + p["id"] + "/chat", {"prompt": "Hi"}, 409)
        self.assertIn("Antigravity", result["error"])
        self.assertNotIn("private", result["error"])

    def test_chat_auth(self):
        p = self.call("", {"name": "mixed"}, 201)
        path = "/" + p["id"]
        self.call(path + "/chats", {"auth": "invalid"}, 400)
        for auth, agent in api.AGENTS.items():
            chat = self.call(path + "/chats", {"auth": auth}, 201)
            self.assertEqual(chat["agent"], agent)
            self.assertEqual(chat["lastSeq"], 0)
            self.assertTrue(chat["canChangeAuth"])
            self.assertEqual(self.call()[0]["chats"][-1]["auth"], auth)
        with patch.object(worker, "create") as create:
            self.call(path + "/chat", {"chatId": self.call()[0]["chats"][3]["id"],
                                      "prompt": "hello"}, 409)
            create.assert_not_called()

    def test_available_auth_methods_reflect_configured_secrets(self):
        secrets_dir = worker.STATE / "creds"
        secrets_dir.mkdir(mode=0o700)
        with patch.object(worker, "SECRETS", secrets_dir):
            self.assertEqual(self.call("/account")["authMethods"], ["chatgpt", "google", "mistral"])
            (secrets_dir / "openai").write_text("   \n")
            self.assertEqual(self.call("/account")["authMethods"], ["chatgpt", "google", "mistral"])
            (secrets_dir / "openai").write_text("sk-test\n")
            self.assertEqual(
                self.call("/account")["authMethods"],
                ["chatgpt", "api-key", "google", "mistral"],
            )
            (secrets_dir / "gemini").write_text("gem-test\n")
            self.assertEqual(
                self.call("/account")["authMethods"],
                ["chatgpt", "api-key", "google", "gemini-api-key", "mistral"],
            )
            (secrets_dir / "mistral").write_text("mis-test\n")
            self.assertEqual(
                self.call("/account")["authMethods"],
                ["chatgpt", "api-key", "google", "gemini-api-key", "mistral", "mistral-api-key"],
            )

    def test_switch_agent_before_and_after_messages_with_handoff_and_resume(self):
        import os
        import time

        p = self.call("", {"name": "switchable", "auth": "chatgpt"}, 201)
        path = "/" + p["id"]
        # Empty main chat can switch auth and updates project-level agent/auth.
        self.assertTrue(p["chats"][0]["canChangeAuth"])
        updated_main = self.call(path + "/chats", {"chatId": "main", "auth": "google"}, 200)
        self.assertEqual(updated_main["auth"], "google")
        self.assertEqual(updated_main["agent"], "antigravity")
        self.assertTrue(updated_main["canChangeAuth"])
        proj = self.call()[0]
        self.assertEqual(proj["auth"], "google")
        self.assertEqual(proj["agent"], "antigravity")

        # Empty sub-chat can switch auth via /chats.
        cid = self.call(path + "/chats", {"auth": "google"}, 201)["id"]
        updated = self.call(path + "/chats", {"chatId": cid, "auth": "chatgpt"}, 200)
        self.assertEqual(updated["auth"], "chatgpt")
        self.assertEqual(updated["agent"], "codex")
        self.assertTrue(updated["canChangeAuth"])
        self.call(path + "/chats", {"chatId": cid, "auth": "invalid"}, 400)
        self.call(path + "/chats", {"chatId": cid}, 400)

        calls = []

        def fake_connect(project, access, chat_id):
            agent = project["agent"]
            sid = f"{agent}-sess-1"
            reply = f"Antwort von {agent} #{len(calls) + 1}"
            turn_log = []
            calls.append((agent, project["auth"], turn_log))

            def fake_adapter():
                r, w = os.pipe()
                lines = []

                class Proc:
                    stdin = io.StringIO()
                    stdout = os.fdopen(r, "r")

                    def wait(self, timeout=None):
                        return 0

                    def kill(self):
                        pass

                def on_write(data):
                    for line in data.splitlines():
                        if not line.strip():
                            continue
                        msg = json.loads(line)
                        turn_log.append(msg)
                        mid = msg.get("id")
                        method = msg.get("method")
                        out = []
                        if method == "initialize":
                            out.append({"id": mid, "result": {"protocolVersion": 1}})
                        elif method == "session/new":
                            out.append({"id": mid, "result": {"sessionId": sid, "configOptions": []}})
                        elif method == "session/load":
                            out.append({"id": mid, "result": {"sessionId": msg["params"]["sessionId"], "configOptions": []}})
                        elif method == "session/prompt":
                            out.append(
                                {
                                    "method": "session/update",
                                    "params": {
                                        "sessionId": msg["params"]["sessionId"],
                                        "update": {
                                            "sessionUpdate": "agent_message_chunk",
                                            "content": {"type": "text", "text": reply},
                                        },
                                    },
                                }
                            )
                            out.append(
                                {
                                    "id": mid,
                                    "result": {
                                        "stopReason": "end_turn",
                                        "usage": {"totalTokens": 1000, "inputTokens": 700, "outputTokens": 300},
                                    },
                                }
                            )
                            os.write(w, "".join(json.dumps(x) + "\n" for x in out).encode())
                            os.close(w)
                            return
                        if out:
                            os.write(w, "".join(json.dumps(x) + "\n" for x in out).encode())

                orig_write = Proc.stdin.write

                def wrapped_write(s):
                    orig_write(s)
                    on_write(s)
                    return len(s)

                Proc.stdin.write = wrapped_write
                return Proc()

            return fake_adapter()

        with patch.object(api, "start"), \
                patch.object(account, "access", return_value="codex-token"), \
                patch.object(agy_login, "access", return_value="google-token"), \
                patch.object(worker, "connect", side_effect=fake_connect):
            # Turn 1: Codex starts fresh (no handoff, no agentSwitch).
            self.call(path + "/chat", {"chatId": cid, "auth": "chatgpt", "prompt": "Erste Codex-Aufgabe"})
            # After turn 1, chat remains switchable while idle.
            after1 = next(c for c in self.call()[0]["chats"] if c["id"] == cid)
            self.assertTrue(after1["canChangeAuth"])

            # Turn 2: Switch to Antigravity mid-chat -> new session + full handoff of Turn 1.
            self.call(path + "/chats", {"chatId": cid, "auth": "google"}, 200)
            self.call(path + "/chat", {"chatId": cid, "prompt": "Weiter mit Antigravity"})

            # Turn 3: Stay on Antigravity -> session/load, NO handoff, NO agentSwitch.
            self.call(path + "/chat", {"chatId": cid, "prompt": "Noch eine Antigravity-Frage"})

            # Turn 4: Switch BACK to Codex -> resumes codex-sess-1 via session/load + DELTA handoff (Turns 2-3 only!).
            self.call(path + "/chat", {"chatId": cid, "auth": "chatgpt", "prompt": "Zurück zu Codex"})

            # Turn 5: Toggle Codex -> Antigravity -> Codex without sending -> resumes codex-sess-1 with NO handoff!
            self.call(path + "/chats", {"chatId": cid, "auth": "google"}, 200)
            self.call(path + "/chats", {"chatId": cid, "auth": "chatgpt"}, 200)
            self.call(path + "/chat", {"chatId": cid, "prompt": "Ohne Zwischenwechsel"})

        # Verify session methods and prompt handoffs for all 5 turns.
        def turn_methods(idx):
            return [m.get("method") for m in calls[idx][2]]

        def turn_prompt_text(idx):
            pmsg = next(m for m in calls[idx][2] if m.get("method") == "session/prompt")
            return pmsg["params"]["prompt"][0]["text"]

        # Turn 1 (Codex): session/new, raw prompt only
        self.assertIn("session/new", turn_methods(0))
        self.assertEqual(turn_prompt_text(0), "Erste Codex-Aufgabe")

        # Turn 2 (Antigravity): session/new + handoff containing Turn 1
        self.assertIn("session/new", turn_methods(1))
        t2_prompt = turn_prompt_text(1)
        self.assertIn("[Kontext-Übergabe aus diesem Chat]", t2_prompt)
        self.assertIn("Erste Codex-Aufgabe", t2_prompt)
        self.assertIn("Antwort von codex #1", t2_prompt)
        self.assertTrue(t2_prompt.endswith("Weiter mit Antigravity"))

        # Turn 3 (Antigravity): session/load of antigravity-sess-1, no handoff
        self.assertIn("session/load", turn_methods(2))
        load3 = next(m for m in calls[2][2] if m.get("method") == "session/load")
        self.assertEqual(load3["params"]["sessionId"], "antigravity-sess-1")
        self.assertEqual(turn_prompt_text(2), "Noch eine Antigravity-Frage")

        # Turn 4 (back to Codex): session/load of codex-sess-1 + delta handoff (only Turns 2-3, NOT Turn 1!)
        self.assertIn("session/load", turn_methods(3))
        load4 = next(m for m in calls[3][2] if m.get("method") == "session/load")
        self.assertEqual(load4["params"]["sessionId"], "codex-sess-1")
        t4_prompt = turn_prompt_text(3)
        self.assertIn("Zwischenzeitliche Nachrichten eines anderen Agenten", t4_prompt)
        self.assertNotIn("Erste Codex-Aufgabe", t4_prompt)
        self.assertIn("Weiter mit Antigravity", t4_prompt)
        self.assertIn("Noch eine Antigravity-Frage", t4_prompt)
        self.assertIn("Antwort von antigravity #2", t4_prompt)
        self.assertTrue(t4_prompt.endswith("Zurück zu Codex"))

        # Turn 5 (toggled without sending in between): session/load of codex-sess-1, no handoff!
        self.assertIn("session/load", turn_methods(4))
        self.assertEqual(turn_prompt_text(4), "Ohne Zwischenwechsel")

        # Verify SQLite history keeps clean user prompts (no handoff wrapper) and records 2 agentSwitch events.
        hist = self.call(path + "/history?chatId=" + cid)
        user_events = [row["event"] for row in hist if row["event"].get("role") == "user"]
        self.assertEqual(
            [e["text"] for e in user_events],
            [
                "Erste Codex-Aufgabe",
                "Weiter mit Antigravity",
                "Noch eine Antigravity-Frage",
                "Zurück zu Codex",
                "Ohne Zwischenwechsel",
            ],
        )
        self.assertEqual([e["agent"] for e in user_events], ["codex", "antigravity", "antigravity", "codex", "codex"])
        switches = [row["event"]["agentSwitch"] for row in hist if row["event"].get("agentSwitch")]
        self.assertEqual(len(switches), 2)
        self.assertEqual(
            switches[0],
            dict(fromAgent="codex", toAgent="antigravity", fromAuth="chatgpt", toAuth="google", resumed=False, handoff=True),
        )
        self.assertEqual(
            switches[1],
            dict(fromAgent="antigravity", toAgent="codex", fromAuth="google", toAuth="chatgpt", resumed=True, handoff=True),
        )

        # Verify usage attributes mixed-agent turns to their respective providers.
        rep = self.call(path + "/usage?chatId=" + cid)
        self.assertEqual(
            [item["auth"] for item in rep["prompts"]],
            ["chatgpt", "google", "google", "chatgpt", "chatgpt"],
        )

        # Switching auth while a turn is actively running returns 409.
        with api.admission:
            api.active[(p["id"], cid)] = dict(step="working", started=time.time())
        try:
            self.call(path + "/chats", {"chatId": cid, "auth": "google"}, 409)
        finally:
            with api.admission:
                api.active.pop((p["id"], cid), None)

    def test_chat_during_manual_start(self):
        self.check_chat_during_transition("start")

    def test_chat_during_shutdown(self):
        self.check_chat_during_transition("stop")

    def check_chat_during_transition(self, action):
        from concurrent.futures import ThreadPoolExecutor
        import time

        pid = self.call("", {"name": "demo"}, 201)["id"]
        path = "/" + pid
        p = api.projects()[pid]
        p.update(completedAt=42)
        if action == "stop":
            p["vm"] = 123
        api.save(p, "running" if action == "stop" else "off")
        ready, release = threading.Event(), threading.Event()

        def pause(*args):
            ready.set()
            self.assertTrue(release.wait(10))
            return io.BytesIO()

        proc = adapter("test", "done")
        proc.stdout = io.StringIO(proc.stdout.read() + '{"id":10,"result":{"stopReason":"end_turn"}}\n')
        self.enterContext(patch.object(worker, "backup", side_effect=pause if action == "stop" else None))
        self.enterContext(patch.object(storage, "publish", return_value={"files": {}}))
        self.enterContext(patch.object(storage, "restore", return_value=None))
        remove = self.enterContext(patch.object(worker, "remove"))
        self.enterContext(patch.object(account, "access", return_value="token"))
        self.enterContext(patch.object(worker, "secret", return_value="key"))
        create = self.enterContext(patch.object(worker, "create", return_value={
            "id": 2, "public_net": {"ipv4": {"ip": "localhost"}}}))
        self.enterContext(patch.object(worker, "ready", side_effect=pause if action == "start" else None))
        self.enterContext(patch.object(worker, "connect", return_value=proc))
        with ThreadPoolExecutor() as pool:
            transition = pool.submit(self.call, path + "/" + action, {})
            try:
                self.assertTrue(ready.wait(5))
                project = self.call()[0]
                self.assertEqual(project["status"], "stopping" if action == "stop" else "starting")
                self.assertFalse(project["exclusive"])
                if action == "stop":
                    self.assertEqual(project["shutdown"]["step"], "prepare")
                    self.assertGreaterEqual(project["shutdown"]["elapsed"], 0)
                self.call(path + "/read", {"completedAt": 42})
                cid = self.call(path + "/chats", {"name": "New"}, 201)["id"]
                turn = pool.submit(self.call, path + "/chat", {"prompt": "first", "requestId": "r1"})
                for _ in range(100):
                    if (self.call()[0]["progress"] or {}).get("step") == ("shutdown" if action == "stop" else "start"):
                        break
                    time.sleep(.01)
                preview = self.call()[0]["chats"][0]["progress"]["pendingMessage"]
                self.assertEqual((preview["prompt"], preview["requestId"]), ("first", "r1"))
                self.call(path + "/queue", {"prompt": "second"})
                self.assertEqual(create.call_count, int(action == "start"))
                self.assertEqual(proc.stdin.getvalue(), "")
            finally:
                release.set()
            transition.result()
            turn.result()
            self.assertNotIn("shutdown", self.call()[0])
        self.assertEqual(remove.call_count, int(action == "stop"))
        create.assert_called_once()
        prompts = [r["params"]["prompt"][0]["text"] for r in
                   map(json.loads, proc.stdin.getvalue().splitlines()) if r.get("method") == "session/prompt"]
        self.assertEqual(prompts, ["first", "second"])
        self.assertIn(cid, api.projects()[pid]["chats"])
        self.assertEqual(api.projects()[pid]["readThrough"], 42)

    def test_move_first_prompt_before_boot_finishes(self):
        from concurrent.futures import ThreadPoolExecutor

        pid, target = [self.call("", {"name": name}, 201)["id"] for name in ("from", "to")]
        cid = self.call(f"/{pid}/chats", {}, 201)["id"]
        ready, release = threading.Event(), threading.Event()

        def boot(p):
            ready.set()
            self.assertTrue(release.wait(10))
            api.save_vm(p, "running")

        body = {"chatId": cid, "prompt": "first", "requestId": "first-id"}
        move = {"chatId": cid, "targetProjectId": target}
        with patch.object(account, "access", return_value="token"), patch.object(api, "start", boot), \
                patch.object(worker, "connect") as connect, ThreadPoolExecutor() as pool:
            turn = pool.submit(self.call, f"/{pid}/chat", body)
            try:
                self.assertTrue(ready.wait(3))
                self.call(f"/{pid}/move", move, 409)
                self.call(f"/{pid}/move", dict(move, interruptRequestId="stale"), 409)
                self.call(f"/{pid}/queue", {"chatId": cid, "prompt": "second"})
                move["interruptRequestId"] = "first-id"
                self.call(f"/{pid}/move", move, 409)
                item, = api.public(api.projects()[pid])["chats"][1]["progress"]["queuedItems"]
                self.call(f"/{pid}/queue", {"chatId": cid, "action": "delete", "id": item["id"]})
                moved = self.call(f"/{pid}/move", move)
                self.assertEqual(moved["projectId"], target)
                self.assertFalse(turn.done())
            finally:
                release.set()
            self.assertTrue(turn.result()["stopped"])
            connect.assert_not_called()
        self.assertNotIn(cid, api.projects()[pid]["chats"])
        self.assertIn(cid, api.projects()[target]["chats"])
        self.assertNotIn((pid, cid), api.active)

    def test_move_cancels_running_prompt_before_transferring_history(self):
        from concurrent.futures import ThreadPoolExecutor

        pid, target = [self.call("", {"name": name}, 201)["id"] for name in ("from", "to")]
        cid = self.call(f"/{pid}/chats", {}, 201)["id"]
        ready, cancelled = threading.Event(), threading.Event()
        proc = adapter("first", "partial")

        def replies():
            yield json.dumps({"id": 1, "result": {}})
            yield json.dumps({"id": 2, "result": {"sessionId": "first"}})
            cancelled.wait(4)
            yield json.dumps({"id": 3, "result": {"stopReason": "cancelled"}})

        def send(line):
            method = json.loads(line).get("method")
            if method == "session/prompt":
                ready.set()
            if method == "session/cancel":
                cancelled.set()

        proc.stdout = Mock()
        proc.stdout.__iter__ = lambda _: replies()
        proc.stdin.write = send
        with patch.object(account, "access", return_value="token"), patch.object(api, "start"), \
                patch.object(worker, "connect", return_value=proc), ThreadPoolExecutor() as pool:
            turn = pool.submit(self.call, f"/{pid}/chat", {"chatId": cid, "prompt": "first", "requestId": "id"})
            self.assertTrue(ready.wait(3))
            moved = self.call(f"/{pid}/move", {"chatId": cid, "targetProjectId": target, "interruptRequestId": "id"})
            self.assertTrue(cancelled.is_set())
            self.assertEqual(turn.result()["stopReason"], "cancelled")
        self.assertEqual(moved["lastUserPrompt"], "first")
        self.assertIsNone(moved["chat"]["completedAt"])
        self.assertFalse(api.history(api.projects()[pid], cid))
        events = api.history(api.projects()[target], cid)
        self.assertEqual(events[-2]["event"]["stopReason"], "cancelled")
        self.assertIn("projectMove", events[-1]["event"])

    def test_move_during_idle_shutdown(self):
        pid, target = [self.call("", {"name": name}, 201)["id"] for name in ("from", "to")]
        cid = self.call(f"/{pid}/chats", {"name": "Move"}, 201)["id"]
        p = api.projects()[pid]
        p.update(vm=123, last_activity=1)
        api.save(p, "running")

        def remove(project):
            self.assertEqual(api.public(project)["status"], "stopping")
            self.call(f"/{pid}/move", {"chatId": cid, "targetProjectId": target})

        with patch.object(worker, "workspace_idle", return_value=api.IDLE_SECONDS), \
                patch.object(worker, "backup"), patch.object(storage, "publish", return_value={}), \
                patch.object(worker, "remove", side_effect=remove):
            api.sweep(api.IDLE_SECONDS + 2)
        self.assertEqual(api.projects()[pid]["status"], "off")
        self.assertNotIn(cid, api.projects()[pid]["chats"])
        self.assertIn(cid, api.projects()[target]["chats"])

    def test_parallel_chats(self):
        from concurrent.futures import ThreadPoolExecutor

        pid = self.call("", {"name": "demo"}, 201)["id"]
        path = "/" + pid
        self.enterContext(patch.object(agy_login, "access", return_value="google-token"))
        ready, boot = threading.Event(), threading.Event()
        entered, release = threading.Event(), threading.Event()

        def setup(*args):
            ready.set()
            self.assertTrue(boot.wait(5))

        def connect(project, access, cid):
            self.assertEqual(project["agent"], "codex" if cid == "main" else "antigravity")
            self.assertEqual(access, "token" if cid == "main" else "google-token")
            if cid == "main":
                entered.set()
                self.assertTrue(release.wait(5))
            return adapter(cid, "ok")

        with patch.object(account, "access", return_value="token"), \
                patch.object(worker, "secret", return_value="key"), \
                patch.object(worker, "create", return_value={"id": 1, "public_net": {
                    "ipv4": {"ip": "localhost"}}}) as create, \
                patch.object(worker, "ready", side_effect=setup), \
                patch.object(worker, "connect", side_effect=connect), ThreadPoolExecutor() as pool:
            future = pool.submit(self.call, path + "/chat", dict(prompt="first"))
            try:
                self.assertTrue(ready.wait(5))
                self.assertTrue(self.call()[0]["chats"][0]["progress"]["controllable"])
                cid = self.call(path + "/chats", {"name": "Second", "auth": "google"}, 201)["id"]
                boot.set()
                self.assertTrue(entered.wait(5))
                self.call(path + "/chat", dict(prompt="duplicate"), 409)
                self.call(path + "/chat", dict(chatId=cid, prompt="parallel"))
                state = self.call()[0]
                self.assertEqual(state["chats"][0]["progress"]["step"], "connect")
                self.assertIsNone(state["chats"][1]["progress"])
                self.assertTrue(state["busy"])
                self.assertFalse(state["exclusive"])
                self.call(path + "/stop", {}, 409)
            finally:
                boot.set()
                release.set()
            future.result()
            create.assert_called_once()
        project = api.projects()[pid]
        self.assertEqual(project["session"], "main")
        self.assertEqual(project["chats"][cid]["session"], cid)
        for chat in self.call()[0]["chats"]:
            self.assertGreater(chat["completedAt"], 0)
        self.assertFalse(self.call()[0]["busy"])

    def test_archive(self):
        pid = self.call("", {"name": "demo"}, 201)["id"]
        path = "/" + pid
        cid = self.call(path + "/chats", {"name": "Second"}, 201)["id"]
        self.call(path + "/archive", dict(archived="false"), 400)
        for chat in ("main", cid):
            self.call(path + "/archive", dict(chatId=chat, archived=True))
            api.touch(pid, chat)
            chats = self.call()[0]["chats"]
            self.assertEqual([c["id"] for c in chats if c["archived"]], [chat])
            self.call(path + "/archive", dict(chatId=chat, archived=False))
            self.assertFalse(any(c["archived"] for c in self.call()[0]["chats"]))

    def test_quota_exhausted_in_another_chat(self):
        pid = self.call("", {"name": "demo", "auth": "chatgpt"}, 201)["id"]
        path = "/" + pid
        cid = self.call(path + "/chats", {"name": "Second"}, 201)["id"]
        p = api.projects()[pid]
        api.event(p, {"role": "user", "text": "Hi"})
        api.event(p, {"stopReason": "end_turn"})
        api.touch(pid, "main")
        p = api.projects()[pid]
        api.event(p, {"role": "user", "text": "Next"}, cid)
        p["chats"][cid]["quotaFailure"] = api._quota_failure({"code": "usage_limit_exceeded"})
        api.save(p, p["status"])
        with patch.object(api, "last_known_limits", self.quota_sample(100, 92)):
            chats = {c["id"]: c for c in self.call()[0]["chats"]}
            self.assertTrue(chats[cid]["canQuotaResume"])
            self.assertEqual(chats[cid]["quotaResetAt"], 4000000500)
            main = chats["main"]
            self.assertFalse(main["canQuotaResume"])
            self.assertIsNone(main["quotaResetAt"])
            self.call(path + "/quota-resume", dict(lastSeq=main["lastSeq"], enabled=True), 409)

    def test_quota_resume(self):
        self.enterContext(patch.object(api, "last_known_limits", self.quota_sample(100, 85)))
        pid = self.call("", {"name": "demo"}, 201)["id"]
        p = api.projects()[pid]
        p["auth"] = "chatgpt"
        p["quotaFailure"] = dict(minutes=300)
        api.save(p, p["status"])
        api.event(p, {"role": "user", "text": "Hi"})
        api.touch(pid, "main")
        path = "/" + pid + "/quota-resume"
        body = dict(lastSeq=api._chat_max_seq(pid, "main"), enabled=True)
        self.call(path, body)
        ticket = api.projects()[pid]["quotaResume"]
        self.assertTrue(self.call()[0]["chats"][0]["quotaResume"])
        self.call(path, dict(body, enabled=False))
        chat = self.call()[0]["chats"][0]
        self.assertEqual(chat["readThrough"], chat["completedAt"])
        self.assertTrue(chat["canQuotaResume"])
        with patch.object(api, "chat") as run:
            api.resume_after_reset(pid, "main", ticket)
            run.assert_not_called()
            self.call(path, body)
            ticket = api.projects()[pid]["quotaResume"]
            api.event(p, {"vmEvent": "end", "vm": 123})
            api.resume_after_reset(pid, "main", ticket)
            api.resume_after_reset(pid, "main", ticket)
            run.assert_called_once()
        self.assertFalse(self.call()[0]["chats"][0]["quotaResume"])

    @staticmethod
    def quota_sample(short, weekly, state="connected"):
        return dict(fetchedAt=4000000000, chatgpt=dict(state=state, groups=[
            dict(name="Codex", windows=[
                dict(windowMins=300, usedPercent=short, resetsAt=4000000500),
                dict(windowMins=10080, usedPercent=weekly, resetsAt=4000100000),
            ]),
            dict(name="Codex Spark", windows=[dict(windowMins=300, usedPercent=100)]),
        ]))

    def test_quota_windows(self):
        ticket = dict(blocked=["Codex/300"], observed={"Codex/300": 100, "Codex/10080": 86})
        for short, weekly, ready in [(100, 0, False), (51, 10, False), (None, 20, False),
                                     (50, 86, True), (0, 99, True), (0, 100, False)]:
            data = self.quota_sample(short, weekly)
            windows = api.quota_windows(data, "chatgpt", "gpt-5.4")
            self.assertEqual(api.quota_ready(ticket, windows), ready)
        self.assertFalse(api.quota_ready(ticket, api.quota_windows(
            self.quota_sample(0, 18, "error"), "chatgpt", None)))
        self.assertFalse(api.quota_ready(ticket, {"Codex/10080": dict(usedPercent=0)}))
        windows = api.quota_windows(self.quota_sample(100, 2), "chatgpt", None)
        self.assertEqual(api.quota_reset_time(windows, set(windows)), 4000000500)
        self.assertIsNone(api._quota_failure({"message": "connection timed out"}))
        self.assertIsNotNone(api._quota_failure({"code": "usageLimitReached"}))
        ticket["blocked"] = ["Codex/10080"]
        self.assertTrue(api.quota_ready(ticket, api.quota_windows(
            self.quota_sample(92, 0), "chatgpt", None)))

    def test_quota_log_unknown_error_and_reply_hint(self):
        self.enterContext(patch.object(api, "last_known_limits", self.quota_sample(18, 30)))
        log = self.enterContext(patch("builtins.print"))
        for response, text, status in [
            (dict(error={"code": -32603, "message": "private",
                         "data": {"httpStatus": 429, "private-key": "private"}}), "Partial", 502),
            (dict(result={"stopReason": "end_turn"}), "You've hit your usage limit. private", 200),
            (dict(result={"stopReason": "end_turn"}), "Here is an example of a usage limit.", 200),
            (dict(result={"stopReason": "rateLimitExceeded"}), "partial", 200),
            (dict(result={"stopReason": "error", "error": {"status": "RESOURCE_EXHAUSTED"}}), "partial", 200),
        ]:
            pid = self.call("", {"name": "private", "auth": "chatgpt"}, 201)["id"]
            proc = adapter("private", text)
            rows = proc.stdout.getvalue().splitlines()
            rows[-2] = json.dumps(dict(method="session/update", params=dict(update=dict(
                sessionUpdate="agent_message_chunk", content=dict(type="text", text=text)))))
            rows[-1] = json.dumps(dict(id=3, **response))
            proc.stdout = io.StringIO("\n".join(rows) + "\n")
            with patch.object(api, "start"), patch.object(account, "access", return_value="private"), \
                    patch.object(worker, "connect", return_value=proc):
                self.call("/"+pid+"/chat", {"prompt": "private"}, status)
            expected = response.get("result", {}).get("stopReason") in ("error", "rateLimitExceeded")
            info = api.public(api.projects()[pid])["chats"][0]
            self.assertEqual(info["canQuotaResume"], expected)
            if status == 502:
                self.assertEqual(info["lastReplyPreview"], "Anfrage fehlgeschlagen.")
        entries = quota_logs(log)
        self.assertEqual([row["event"] for row in entries], ["diagnosis", "reply_hint", "diagnosis", "diagnosis"])
        self.assertFalse(entries[0]["matched"])
        self.assertEqual(entries[0]["codes"], {"code": -32603, "data.httpStatus": 429})
        self.assertEqual(entries[2]["source"], "result.stopReason")
        self.assertEqual(entries[2]["matches"]["value"], "rate_limit")
        self.assertEqual(entries[3]["source"], "result.error")
        self.assertNotIn("private", json.dumps(entries))
        self.assertNotIn(pid, json.dumps(entries))

    def test_quota_log_only_new_exhaustion(self):
        sample = self.quota_sample(100, 79)
        group = sample["chatgpt"]["groups"][0]
        group["name"] = "private"
        group["windows"][0]["label"] = "private"
        with patch("builtins.print") as log:
            api._log_exhausted_windows(sample, self.quota_sample(97, 79))
            api._log_exhausted_windows(sample, sample)
            api._log_exhausted_windows(self.quota_sample(100, 100, "error"), sample)
        entries = quota_logs(log)
        self.assertEqual(len(entries), 1)
        self.assertNotIn("private", json.dumps(entries))
        self.assertEqual(entries[0]["event"], "exhausted")
        self.assertEqual(entries[0]["windows"][0]["minutes"], 300)

    def test_quota_prompt_error(self):
        log = self.enterContext(patch("builtins.print"))
        pid = self.call("", {"name": "demo", "auth": "chatgpt"}, 201)["id"]
        proc = adapter("test", "partial")
        proc.stdout = io.StringIO(proc.stdout.getvalue().replace(
            '"result": {"stopReason": "end_turn"}',
            '"error": {"code": -32603, "data": {"error": {"code": "usage_limit_reached", '
            '"message": "5 hour usage limit, private"}}}'))
        self.enterContext(patch.object(api, "last_known_limits", self.quota_sample(87, 94)))
        with patch.object(api, "start"), patch.object(account, "access", return_value="token"), \
                patch.object(worker, "connect", return_value=proc), \
                patch.object(api, "notify_push") as notify_push:
            error = self.call("/"+pid+"/chat", {"prompt": "Hi"}, 502)["error"]
        self.assertIn("Nutzungslimit", error)
        self.assertNotIn("private", error)
        notify_push.assert_called_once_with("completed", pid, "main")
        chat = self.call()[0]["chats"][0]
        self.assertTrue(chat["canQuotaResume"])
        self.assertTrue(chat["quotaFailure"])
        self.assertGreater(chat["completedAt"], 0)
        self.assertIsNone(chat["readThrough"])
        self.assertIn("Nutzungslimit erreicht", chat["lastReplyPreview"])
        self.assertEqual(chat["quotaResetAt"], 4000000500)
        self.call("/"+pid+"/quota-resume", dict(lastSeq=chat["lastSeq"], enabled=True))
        queued_chat = self.call()[0]["chats"][0]
        self.assertEqual(queued_chat["readThrough"], chat["completedAt"])
        with patch.object(api.threading, "Thread") as launch:
            api.check_quota_resumes(self.quota_sample(81, 94))
            launch.assert_not_called()
            api.check_quota_resumes(self.quota_sample(12, 94))
            launch.return_value.start.assert_called_once()

        diagnosis, queued, waiting, ready = quota_logs(log)
        self.assertNotIn("private", str(diagnosis))
        self.assertEqual(diagnosis["source"], "rpc.error")
        self.assertEqual(diagnosis["codes"]["data.error.code"], "usage_limit_reached")
        self.assertEqual(diagnosis["minutes"], 300)
        self.assertTrue(diagnosis["matched"])
        self.assertEqual(queued["source"], "agent")
        self.assertEqual(diagnosis["chat"], ready["chat"])
        self.assertFalse(waiting["ready"])
        self.assertTrue(ready["ready"])
        self.assertEqual(ready["windows"][1]["used"], 94)

    def test_quota_prompt_error_marks_previously_read_chat_unread_but_pre_prompt_error_does_not(self):
        pid = self.call("", {"name": "demo", "auth": "chatgpt"}, 201)["id"]
        path = "/" + pid
        # Establish a previously read turn.
        api.event(api.projects()[pid], {"role": "user", "text": "First task"})
        api.touch(pid, "main")
        first = self.call()[0]["chats"][0]
        self.call(path + "/read", dict(completedAt=first["completedAt"]))
        read_stamp = self.call()[0]["chats"][0]["readThrough"]
        self.assertEqual(read_stamp, first["completedAt"])

        # An error before the user prompt is recorded (session/new failure) must not mark the chat unread.
        fail_init = adapter("test", "ignored")
        fail_init.stdout = io.StringIO(
            '{"id":1,"result":{"protocolVersion":1}}\n'
            '{"id":2,"error":{"code":-32603,"message":"session init failed"}}\n'
        )
        with patch.object(api, "start"), patch.object(account, "access", return_value="token"), \
                patch.object(worker, "connect", return_value=fail_init), \
                patch.object(api, "notify_push") as notify_push:
            self.call(path + "/chat", {"prompt": "Before record"}, 502)
        notify_push.assert_not_called()
        after_init_err = self.call()[0]["chats"][0]
        self.assertEqual(after_init_err["completedAt"], read_stamp)
        self.assertEqual(after_init_err["readThrough"], read_stamp)

        # A quota error during session/prompt (after user prompt is recorded) must mark the chat unread.
        quota_proc = adapter("test", "")
        rows = quota_proc.stdout.getvalue().splitlines()
        rows[-1] = json.dumps(dict(
            id=3,
            error=dict(code=-32603, data=dict(error=dict(code="usage_limit_reached", message="limit"))),
        ))
        quota_proc.stdout = io.StringIO("\n".join(rows) + "\n")
        self.enterContext(patch.object(api, "last_known_limits", self.quota_sample(100, 50)))
        with patch.object(api, "start"), patch.object(account, "access", return_value="token"), \
                patch.object(worker, "connect", return_value=quota_proc), \
                patch.object(api, "notify_push") as notify_push:
            self.call(path + "/chat", {"prompt": "Next task"}, 502)
        notify_push.assert_called_once_with("completed", pid, "main")
        after_quota = self.call()[0]["chats"][0]
        self.assertTrue(after_quota["quotaFailure"])
        self.assertGreater(after_quota["lastSeq"], after_init_err["lastSeq"])
        self.call(path + "/read", dict(completedAt=read_stamp), 409)
        self.assertNotEqual(after_quota["completedAt"], read_stamp)
        self.assertEqual(after_quota["readThrough"], read_stamp)
        self.assertEqual(
            after_quota["lastReplyPreview"],
            "Nutzungslimit erreicht. Du kannst die Fortsetzung vormerken.",
        )

    def test_quota_multiple_windows_and_early_reset(self):
        pid = self.call("", {"name": "demo", "auth": "chatgpt"}, 201)["id"]
        api.event(api.projects()[pid], {"role": "user", "text": "Hi"})
        self.enterContext(patch.object(api, "last_known_limits", self.quota_sample(20, 92)))
        chat = self.call()[0]["chats"][0]
        self.assertFalse(chat["canQuotaResume"])
        path = "/"+pid+"/quota-resume"
        body = dict(lastSeq=chat["lastSeq"], enabled=True)
        self.call(path, body, 409)
        p = api.projects()[pid]
        p["quotaFailure"] = dict(minutes=None)
        api.save(p, p["status"])
        api.last_known_limits = self.quota_sample(100, 92)
        self.call(path, body)
        self.assertEqual(self.call()[0]["chats"][0]["quotaResetAt"], 4000000500)
        with patch.object(api.threading, "Thread") as launch:
            api.check_quota_resumes(self.quota_sample(100, 100))
            api.check_quota_resumes(self.quota_sample(0, 94))
            launch.assert_not_called()
            api.last_known_limits = self.quota_sample(0, 94)
            self.assertEqual(api.public(api.projects()[pid])["chats"][0]["quotaResetAt"], 4000100000)
            # The short window has reset and is now being used by another chat.
            api.check_quota_resumes(self.quota_sample(72, 25))
            launch.return_value.start.assert_called_once()

    def test_read_status(self):
        pid = self.call("", {"name": "demo"}, 201)["id"]
        path = "/" + pid
        cid = self.call(path + "/chats", {"name": "Second"}, 201)["id"]
        for chat in ("main", cid):
            api.touch(pid, chat)
        main, second = self.call()[0]["chats"]
        self.assertIsNone(main["readThrough"])
        body = dict(chatId=cid, completedAt=second["completedAt"])
        later = dict(body, savedForLater=True)
        self.call(path + "/later", later)
        main, second = self.call()[0]["chats"]
        self.assertFalse(main["savedForLater"])
        self.assertTrue(second["savedForLater"])
        self.assertIsNone(second["readThrough"])
        self.call(path + "/later", dict(body, savedForLater=False))
        self.assertFalse(self.call()[0]["chats"][1]["savedForLater"])
        self.call(path + "/later", later)
        self.call(path + "/read", body)
        self.assertFalse(self.call()[0]["chats"][1]["savedForLater"])
        main, second = self.call()[0]["chats"]
        self.assertIsNone(main["readThrough"])
        self.assertEqual(second["readThrough"], body["completedAt"])
        self.call(path + "/later", later)
        api.touch(pid, cid)
        self.call(path + "/later", later, 409)
        self.assertFalse(self.call()[0]["chats"][1]["savedForLater"])
        self.call(path + "/read", body, 409)
        second = self.call()[0]["chats"][1]
        self.assertNotEqual(second["readThrough"], second["completedAt"])

    def test_interleaved_usage(self):
        p = self.call("", {"name": "demo"}, 201)
        for cid in ("main", "other"):
            api.event(p, {"role": "user"}, cid)
        for cid, tokens in (("main", 12), ("other", 7)):
            api.event(p, dict(stopReason="end_turn", usage=dict(totalTokens=tokens)), cid)
        report = self.call("/" + p["id"] + "/usage")
        self.assertEqual([x["usage"]["totalTokens"] for x in report["prompts"]], [12, 7])

    def test_antigravity_thought_level(self):
        path = "/" + self.call("", {"name": "thinking", "auth": "google"}, 201)["id"]
        for effort in (None, "high"):
            proc = adapter("test", "done")
            rows = list(map(json.loads, proc.stdout))
            level = dict(id="thought_level", currentValue="low",
                         options=[dict(value="low"), dict(value="high")])
            rows[3]["result"]["configOptions"] = [
                dict(id="model", currentValue="gemini", options=[dict(value="gemini")]), level]
            if effort:
                rows.insert(4, dict(id=6, result=dict(configOptions=[dict(level, currentValue=effort)])))
            proc.stdout = io.StringIO("".join(json.dumps(r) + "\n" for r in rows))
            with patch.object(api, "start"), patch.object(agy_login, "access", return_value="token"), \
                    patch.object(worker, "connect", return_value=proc):
                self.call(path + "/chat", dict(prompt="task", effort=effort))
            state = self.call()[0]
            self.assertEqual(state["efforts"]["gemini"], ["low", "high"])
            self.assertEqual(state["sessionEffort"], effort or "low")
        calls = list(map(json.loads, proc.stdin.getvalue().splitlines()))
        self.assertEqual(calls[-2]["params"], dict(sessionId="test", configId="thought_level", value="high"))

    def test_antigravity_modes(self):
        path = "/" + self.call("", {"name": "modes", "auth": "google"}, 201)["id"]
        self.call(path + "/chat", dict(prompt="task", permissionMode="invalid-mode"), 400)
        for turn, mode in enumerate(("auto", "default", "default")):
            proc = adapter("test", "done")
            rows = list(map(json.loads, proc.stdout))
            rows[3]["result"]["modes"] = dict(
                currentModeId="default" if turn == 0 else "auto",
                availableModes=[dict(id="default"), dict(id="auto")])
            rows.insert(4, dict(id=9, result={}))
            proc.stdout = io.StringIO("".join(json.dumps(r) + "\n" for r in rows))
            with patch.object(api, "start"), patch.object(agy_login, "access", return_value="token"), \
                    patch.object(worker, "connect", return_value=proc):
                body = dict(prompt="task")
                if turn == 1:
                    body["permissionMode"] = mode
                self.call(path + "/chat", body)
            calls = list(map(json.loads, proc.stdin.getvalue().splitlines()))
            self.assertEqual(calls[-2]["method"], "session/set_mode")
            self.assertEqual(calls[-2]["params"], dict(sessionId="test", modeId=mode))
            self.assertEqual(self.call()[0]["chats"][0]["activeMode"], mode)

    def test_mode_fallback(self):
        option = dict(id="mode", currentValue="default", options=[dict(value="accept-edits")])
        rpc = Mock(return_value=dict(configOptions=[dict(id="mode", currentValue="accept-edits")]))
        self.assertEqual(api.configure_mode(dict(configOptions=[option]), "s", "auto", rpc),
                         "accept-edits")
        rpc.assert_called_once_with(9, "session/set_config_option",
                                    dict(sessionId="s", configId="mode", value="accept-edits"))

    def test_antigravity_permission(self):
        from concurrent.futures import ThreadPoolExecutor
        import time

        path = "/" + self.call("", {"name": "demo", "auth": "google"}, 201)["id"]
        params = dict(sessionId="test", toolCall=dict(title="Shell", rawInput={"command": "pwd"}),
                      options=[dict(kind="allow_once", optionId="once"),
                               dict(kind="allow_always", optionId="always")])
        for approve in ("once", "always", "task", None):
            proc = adapter("test", "done")
            rows = list(map(json.loads, proc.stdout))
            rows.insert(4, dict(id=45, method="session/request_permission", params=params))
            if approve == "task":
                rows.insert(5, dict(rows[4], id=46))
            proc.stdout = io.StringIO("".join(json.dumps(r) + "\n" for r in rows))
            with patch.object(api, "start"), patch.object(agy_login, "access", return_value="token"), \
                    patch.object(worker, "connect", return_value=proc), ThreadPoolExecutor() as pool:
                future = pool.submit(self.call, path + "/chat", dict(prompt="task", supportsQuestions=True))
                for _ in range(100):
                    q = (self.call()[0]["progress"] or {}).get("question")
                    if q:
                        break
                    time.sleep(.01)
                self.assertIsNotNone(q)
                reply = dict(chatId="main", id=q["id"], action="accept")
                self.assertTrue(q["permission"])
                self.assertIn("pwd", q["fields"]["permission"]["title"])
                self.call(path + "/answer", dict(reply, content={"permission": "unknown"}), 400)
                if approve:
                    choice = q["fields"]["permission"]["oneOf"][-1]["const"] if approve == "task" else approve
                    self.call(path + "/answer", dict(reply, content={"permission": choice}))
                else:
                    self.call(path + "/answer", dict(reply, action="cancel"))
                future.result()
            response = json.loads(proc.stdin.getvalue().splitlines()[-1])
            option = "once" if approve == "task" else approve
            expected = dict(outcome="selected", optionId=option) if approve else dict(outcome="cancelled")
            events = [row["event"] for row in self.call(path + "/history")]
            decision = [e for e in events if "permission" in e or "permissionGranted" in e][-1]
            if approve:
                self.assertNotIn("permission", decision)
                self.assertEqual(decision["permissionGranted"], "task" if approve == "task" else "allow_" + approve)
            else:
                self.assertEqual(decision, {"permission": "cancelled"})
            self.assertEqual(response["result"]["outcome"], expected)

    def test_questions(self):
        self.check_question(False)

    def test_late_async_question(self):
        self.check_question(True)

    def test_turn_controls(self):
        self.check_question(False, "steer")
        self.check_question(False, "interrupt")

    def check_question(self, asynchronous, control=None):
        pid = self.call("", {"name": "demo"}, 201)["id"]
        path = "/" + pid
        cid = self.call(path + "/chats", {"name": "Second"}, 201)["id"]
        fields = {
            "lang": dict(type="string", title="Language?", oneOf=[
                {"const": "Python"}, {"const": "None of the above"}],
                _meta={"codex": {"isSecret": False, "isOther": True}}),
            "lang_note": dict(type="string", title="Note", _meta={"codex": {
                "role": "user_note", "questionId": "lang", "isSecret": False}}),
        }
        params = dict(mode="form", requestedSchema=dict(properties=fields))
        proc = adapter("test", "done")
        rows = list(map(json.loads, proc.stdout))
        if asynchronous:
            params["_meta"] = {"codex": {"delivery": "async"}}
            rows.append(dict(id=10, result=dict(stopReason="end_turn")))
        if control == "steer":
            rows.extend(dict(id=i, result=dict(stopReason="end_turn")) for i in (10, 11, 12))
        rows.insert(4, dict(id=45, method="elicitation/create", params=params))
        proc.stdout = io.StringIO("".join(json.dumps(r) + "\n" for r in rows))
        from concurrent.futures import ThreadPoolExecutor
        import time
        with patch.object(api, "start"), patch.object(account, "access", return_value="x"), \
                patch.object(worker, "connect", return_value=proc), ThreadPoolExecutor() as pool:
            future = pool.submit(self.call, path + "/chat", dict(prompt="ask", chatId=cid, supportsQuestions=True))
            for _ in range(100):
                project = next(item for item in self.call("") if item["id"] == pid)
                q = (project["progress"] or {}).get("question")
                if q:
                    break
                time.sleep(.01)
            self.assertEqual(q["chatId"], cid)
            if control:
                self.call(path + "/queue", dict(prompt="wrong chat"), 409)
                for text in ("first", "second"):
                    self.call(path + "/queue", dict(chatId=cid, prompt=text))
                self.call(path + "/" + control, dict(chatId=cid, prompt="now"))
                future.result(timeout=3)
                calls = list(map(json.loads, proc.stdin.getvalue().splitlines()))
                self.assertIn("session/cancel", [c.get("method") for c in calls])
                prompts = [c["params"]["prompt"][0]["text"] for c in calls
                           if c.get("method") == "session/prompt"]
                self.assertEqual(prompts, ["ask", "now", "first", "second"]
                                 if control == "steer" else ["ask"])
                return
            reply = dict(chatId=cid, id=q["id"], action="accept",
                         content={"lang": "None of the above", "lang_note": "Rust"})
            self.call(path + "/answer", dict(reply, chatId="main"), 409)
            self.call(path + "/answer", dict(reply, content={"lang": "invalid"}), 400)
            self.call(path + "/answer", reply)
            self.call(path + "/answer", reply, 409)
            self.assertEqual(future.result()["stopReason"], "end_turn")
        calls = list(map(json.loads, proc.stdin.getvalue().splitlines()))
        self.assertIn("form", calls[0]["params"]["clientCapabilities"]["elicitation"])
        self.assertEqual(calls[0]["params"]["clientCapabilities"]["session"], {"compaction": {}})
        if asynchronous:
            self.assertEqual(calls[-1]["method"], "session/prompt")
            self.assertEqual(calls[-1]["params"]["sessionId"], "test")
            self.assertIn("Rust", calls[-1]["params"]["prompt"][0]["text"])
        else:
            self.assertEqual(calls[-1]["result"], dict(action="accept", content=reply["content"]))
        self.assertEqual(self.call(path + "/history"), [])
        self.assertIn("Rust", json.dumps(self.call(path + "/history?chatId=" + cid)))
        fields["lang"]["_meta"]["codex"]["isSecret"] = True
        self.assertIsNone(api.form_fields(params))

    @patch.object(worker, "cloud", new=Mock(return_value={"server": {"id": 123}}))
    def test_roundtrip(self):
        self.call(token="wrong", code=401)
        pid = self.call("", {"name": "demo"}, 201)["id"]
        self.url += "/" + pid
        a, b = adapter("first", "hello"), adapter("first", "again")
        snap = dict(files={"demo": {}}, path="test")
        self.enterContext(patch.object(account, "access", return_value="test-access"))
        with patch.object(worker, "secret", return_value="key"), patch.object(
            worker,
            "create",
            return_value={"id": 123, "public_net": {"ipv4": {"ip": "localhost"}}},
        ) as create, patch.object(worker, "ready") as ready, patch.object(
            worker, "connect", side_effect=[a, b, adapter("other", "answer")]
        ), patch.object(
            worker, "backup"
        ), patch.object(
            worker, "remove"
        ) as remove, patch.object(
            storage, "publish", side_effect=[ValueError(), snap]
        ), patch.object(
            storage, "restore", return_value="restored"
        ):
            self.call("/chat", {"prompt": "test"})
            self.call("/stop", {}, 502)
            remove.assert_not_called()
            self.assertEqual(api.projects()[pid]["status"], "running")
            self.call("/stop", {})
            remove.assert_called_once()
            self.assertEqual(self.call("/files"), snap["files"])
            self.assertEqual(len(self.call("/history")), 5)
            self.assertEqual(create.call_count, 1)
            self.call("/chat", {"prompt": "again"})
            self.assertEqual(create.call_count, 2)
            self.assertEqual(ready.call_args.args[1], "restored")
            calls = list(map(json.loads, b.stdin.getvalue().splitlines()))
            load = calls[1]
            self.assertEqual(calls[0]["params"]["clientCapabilities"], {"session": {"compaction": {}}})
            self.assertEqual(load["method"], "session/load")
            self.assertEqual(load["params"]["sessionId"], "first")
            self.assertEqual(len(self.call("/history")), 9)
            cid = self.call("/chats", {"name": "Zwei"}, 201)["id"]
            path = "/history?chatId=" + cid
            self.assertEqual(self.call(path), [])
            self.call("/chat", {"chatId": cid, "prompt": "new"})
            self.assertEqual(self.call(path)[0]["event"]["text"], "new")
            self.assertEqual(len(self.call("/history")), 9)
            project = api.projects()[pid]
            self.assertEqual(project["session"], "first")
            self.assertEqual(project["chats"][cid]["session"], "other")
            self.call("/chat", {"chatId": "missing", "prompt": "x"}, 404)

    def test_controller_account(self):
        self.assertEqual(self.call("/account")["state"], "disconnected")
        self.assertEqual(self.call("/account")["serverVersion"], api.VERSION)
        self.call("/account", token="bad", code=401)
        p = self.call("", {"name": "demo"}, 201)
        with patch.object(api, "start") as start:
            self.call("/" + p["id"] + "/chat", {"prompt": "test"}, 409)
            start.assert_not_called()
        account.home().mkdir()
        (account.home() / "auth.json").write_text(
            json.dumps(
                {
                    "auth_mode": "chatgpt",
                    "tokens": {
                        "access_token": "access",
                        "refresh_token": "private",
                        "account_id": "acct",
                        "id_token": "personal",
                    },
                }
            )
        )
        self.assertEqual(
            self.call("/account"),
            {
                "state": "connected",
                "serverVersion": api.VERSION,
                "authMethods": api.available_auths(),
                "managedProjects": False,
                "newChatSettings": api.DEFAULT_NEW_CHAT_SETTINGS,
            },
        )
        with patch.object(account, "server"), patch.object(
            account, "rpc", return_value={"account": {"type": "chatgpt"}}
        ):
            credential = account.access()
            auth = json.loads(credential)
            self.assertEqual(auth["auth_mode"], "chatgptAuthTokens")
            self.assertEqual(auth["tokens"]["access_token"], "access")
            self.assertEqual(auth["tokens"]["account_id"], "acct")
            self.assertNotIn("private", credential)
            self.assertNotIn("personal", credential)
            self.assertNotIn("\n", credential)

    def test_subscription_login(self):
        with patch.object(api, "start"), patch.object(
            account, "access", return_value="access"
        ), patch.object(worker, "secret") as secret:
            for name in ("first", "second"):
                p = self.call("", {"name": name}, 201)
                proc = adapter(name, "hi")
                with patch.object(worker, "connect", return_value=proc) as connect:
                    self.call("/" + p["id"] + "/chat", {"prompt": "Hallo"})
                    self.assertEqual(connect.call_args.args[1], "access")
                calls = list(map(json.loads, proc.stdin.getvalue().splitlines()))
                self.assertEqual(
                    [x["method"] for x in calls],
                    ["initialize", "session/new", "session/prompt"],
                )
                self.assertNotIn(
                    "access", json.dumps(self.call("/" + p["id"] + "/history"))
                )
            secret.assert_not_called()

    def test_models_and_progress(self):
        p = self.call("", {"name": "demo"}, 201)
        route = "/" + p["id"] + "/chat"

        def session():
            proc = adapter("first", "text")
            option = dict(
                id="model", currentValue="a", options=[{"value": "a"}, {"value": "b"}]
            )
            rows = list(map(json.loads, proc.stdout))
            level = dict(id="reasoning_effort", currentValue="low",
                         options=[{"value": "low"}, {"value": "high"}])
            rows[3]["result"]["configOptions"] = [option]
            rows.insert(
                4,
                dict(id=5, result=dict(configOptions=[dict(option, currentValue="b"), level])),
            )
            rows.insert(
                5, dict(id=6, result=dict(configOptions=[dict(level, currentValue="high")])),
            )
            proc.stdout = io.StringIO("".join(json.dumps(r) + "\n" for r in rows))
            return proc

        a, b, c = session(), session(), session()

        def started(project):
            self.assertEqual(self.call("")[0]["progress"]["step"], "auth")

        with patch.object(account, "models", return_value=["a", "b"]), patch.object(
            account, "access", return_value="test"
        ), patch.object(api, "start", side_effect=started) as start, patch.object(
            worker, "connect", side_effect=[a, b, c]
        ):
            self.assertEqual(self.call("/models"), ["a", "b"])
            self.call(route, dict(prompt="bad", model="missing"), 409)
            start.assert_not_called()
            self.call(route, dict(prompt="hi", model="b", effort="high", requestId="client"))
            self.call(route, dict(prompt="more"))
            self.assertEqual(self.call("")[0]["sessionEffort"], "high")
            self.call(route, dict(prompt="auto", effort=None))
            self.assertEqual(self.call("")[0]["sessionEffort"], "low")
        for proc in (a, b):
            calls = list(map(json.loads, proc.stdin.getvalue().splitlines()))
            self.assertEqual(calls[2]["method"], "session/set_config_option")
            self.assertEqual(calls[2]["params"]["value"], "b")
            self.assertEqual(calls[3]["params"]["configId"], "reasoning_effort")
            self.assertEqual(calls[3]["params"]["value"], "high")
        result = self.call("")[0]
        self.assertIsNone(result["progress"])
        self.assertEqual(result["model"], "b")
        self.assertIsNone(result["effort"])
        self.assertEqual(result["efforts"]["b"], ["low", "high"])
        self.assertEqual(result["models"], ["a", "b"])
        self.assertEqual(
            self.call("/" + p["id"] + "/history")[0]["event"]["requestId"], "client"
        )

    def test_usage(self):
        p = self.call("", {"name": "demo"}, 201)
        for e in [
            {"role": "user", "text": "a"},
            {"sessionUpdate": "usage_update", "used": 10000},
            {
                "stopReason": "end_turn",
                "usage": {
                    "totalTokens": 15,
                    "inputTokens": 3,
                    "cachedReadTokens": 8,
                    "outputTokens": 4,
                    "thoughtTokens": 2,
                },
                "_meta": {"quota": {"token_count": {"totalTokens": 15}}},
            },
            {"role": "user", "text": "b"},
            {"stopReason": "cancelled"},
            {"role": "user", "text": "c"},
            {
                "stopReason": "end_turn",
                "_meta": {
                    "quota": {"token_count": {"totalTokens": 7, "cachedInputTokens": 2}}
                },
            },
        ]:
            api.event(p, e)
        report = self.call("/" + p["id"] + "/usage")
        self.assertEqual(report["totals"]["totalTokens"], 22)
        self.assertEqual(report["totals"]["cachedReadTokens"], 10)
        self.assertEqual(report["measured"], 2)
        self.assertIsNone(report["prompts"][1]["usage"])
        self.assertNotIn("text", json.dumps(report))
        other = self.call("", {"name": "other"}, 201)
        self.assertIsNone(
            self.call("/" + other["id"] + "/usage")["totals"]["totalTokens"]
        )

    def test_usage_per_chat_and_api_pricing(self):
        p = self.call("", {"name": "costs", "auth": "chatgpt"}, 201)
        pid = p["id"]
        c2 = self.call(f"/{pid}/chats", {"name": "Backend", "auth": "google"}, 201)
        c3 = self.call(f"/{pid}/chats", {"name": "API-Key-Chat", "auth": "api-key"}, 201)

        # main (chatgpt): gpt-5.4 -> 1M input ($2.50), 2M cached read ($0.50), 0.2M output ($3.00) = $6.00
        # thoughtTokens=50_000 is included in outputTokens (1M + 2M + 0.2M == 3.2M), must not double-count.
        api.event(p, {"role": "user", "text": "p1", "model": "gpt-5.4"}, "main")
        api.event(
            p,
            {
                "stopReason": "end_turn",
                "usage": {
                    "totalTokens": 3_200_000,
                    "inputTokens": 1_000_000,
                    "cachedReadTokens": 2_000_000,
                    "outputTokens": 200_000,
                    "thoughtTokens": 50_000,
                },
            },
            "main",
        )
        # c2 (google): gemini-4-neon -> 1M input ($3.00), 0.1M output ($1.50) = $4.50
        api.event(p, {"role": "user", "text": "p2", "model": "gemini-4-neon"}, c2["id"])
        api.event(
            p,
            {
                "stopReason": "end_turn",
                "usage": {
                    "totalTokens": 1_100_000,
                    "inputTokens": 1_000_000,
                    "outputTokens": 100_000,
                },
            },
            c2["id"],
        )
        # c3 (api-key): gpt-5.4-mini -> 1M input ($0.75), 0.1M output ($0.45) = $1.20
        api.event(p, {"role": "user", "text": "p3", "model": "gpt-5.4-mini"}, c3["id"])
        api.event(
            p,
            {
                "stopReason": "end_turn",
                "usage": {
                    "totalTokens": 1_100_000,
                    "inputTokens": 1_000_000,
                    "outputTokens": 100_000,
                },
            },
            c3["id"],
        )

        # Per-chat: main
        main_rep = self.call(f"/{pid}/usage?chatId=main")
        self.assertEqual(main_rep["scope"], "chat")
        self.assertEqual(main_rep["chatId"], "main")
        self.assertEqual(main_rep["totals"]["totalTokens"], 3_200_000)
        self.assertEqual(len(main_rep["prompts"]), 1)
        self.assertAlmostEqual(main_rep["cost"]["totalUsd"], 6.0, places=4)
        self.assertAlmostEqual(main_rep["cost"]["inputUsd"], 2.5, places=4)
        self.assertAlmostEqual(main_rep["cost"]["cachedReadUsd"], 0.5, places=4)
        self.assertAlmostEqual(main_rep["cost"]["outputUsd"], 3.0, places=4)
        # Default ChatGPT Plus heuristic ($80/week): $6 / $80 = 7.5%
        self.assertEqual(len(main_rep["weeklyBudget"]["providers"]), 1)
        wb_main = main_rep["weeklyBudget"]["providers"][0]
        self.assertEqual(wb_main["provider"], "chatgpt")
        self.assertEqual(wb_main["source"], "default")
        self.assertAlmostEqual(wb_main["percent"], 7.5, places=2)
        self.assertAlmostEqual(main_rep["prompts"][0]["weeklyBudgetPercent"], 7.5, places=2)

        # Per-chat: c2 (google)
        c2_rep = self.call(f"/{pid}/usage?chatId={c2['id']}")
        self.assertEqual(c2_rep["totals"]["totalTokens"], 1_100_000)
        self.assertAlmostEqual(c2_rep["cost"]["totalUsd"], 4.5, places=4)
        wb_c2 = c2_rep["weeklyBudget"]["providers"][0]
        self.assertEqual(wb_c2["provider"], "google")
        # Default Google AI Pro heuristic ($90/week): $4.50 / $90 = 5.0%
        self.assertAlmostEqual(wb_c2["percent"], 5.0, places=2)

        # Per-chat: c3 (api-key -> no subscription weekly budget)
        c3_rep = self.call(f"/{pid}/usage?chatId={c3['id']}")
        self.assertAlmostEqual(c3_rep["cost"]["totalUsd"], 1.2, places=4)
        self.assertEqual(c3_rep["weeklyBudget"]["providers"], [])
        self.assertAlmostEqual(c3_rep["weeklyBudget"]["apiKeyUsd"], 1.2, places=4)
        self.assertIsNone(c3_rep["prompts"][0]["weeklyBudgetPercent"])

        # Unknown chat -> 404
        self.call(f"/{pid}/usage?chatId=missing", code=404)

        # Whole project report includes all 3 chats, combined USD, and per-chat summary
        proj_rep = self.call(f"/{pid}/usage")
        self.assertEqual(proj_rep["scope"], "project")
        self.assertIsNone(proj_rep["chatId"])
        self.assertEqual(proj_rep["totals"]["totalTokens"], 5_400_000)
        self.assertAlmostEqual(proj_rep["cost"]["totalUsd"], 11.7, places=4)
        models = {m["model"]: m for m in proj_rep["byModel"]}
        self.assertEqual(models["gpt-5.4"]["usdPerMillion"], {
            "input": 2.5, "cachedRead": 0.25, "cachedWrite": 2.5, "output": 15,
        })
        self.assertEqual(models["gpt-5.4-mini"]["usdPerMillion"]["cachedRead"], 0.075)
        self.assertEqual(models["gpt-5.4"]["cost"]["billableOutputTokens"], 200_000)
        self.assertEqual(models["gpt-5.4"]["cost"]["cachedReadUsd"], 0.5)
        self.assertEqual(proj_rep["cost"]["billableOutputTokens"], 400_000)
        self.assertEqual(proj_rep["cost"]["uncachedInputTokens"], 3_000_000)
        self.assertEqual(len(proj_rep["weeklyBudget"]["providers"]), 2)
        self.assertEqual(len(proj_rep["chats"]), 3)
        by_id = {c["chatId"]: c for c in proj_rep["chats"]}
        self.assertAlmostEqual(by_id["main"]["costUsd"], 6.0, places=4)
        self.assertEqual(by_id[c2["id"]]["name"], "Backend")
        self.assertAlmostEqual(by_id[c2["id"]]["costUsd"], 4.5, places=4)
        self.assertIsNone(by_id[c3["id"]]["weeklyBudgetPercent"])

    def test_usage_weekly_budget_calibration_and_guards(self):
        now = api.time.time()
        reset_at = int(now + 3 * 86400)
        p1 = self.call("", {"name": "proj1", "auth": "chatgpt"}, 201)
        p2 = self.call("", {"name": "proj2", "auth": "chatgpt"}, 201)

        # Spend $25 in p1 and $25 in p2 during the current weekly window (total $50).
        # Using gpt-5.4: 2M input ($5) + 1.333333M output? Easier: 10M input = $25.
        for proj in (p1, p2):
            api.event(proj, {"role": "user", "text": "x", "model": "gpt-5.4"}, "main")
            api.event(
                proj,
                {
                    "stopReason": "end_turn",
                    "usage": {
                        "totalTokens": 10_000_000,
                        "inputTokens": 10_000_000,
                        "outputTokens": 0,
                    },
                },
                "main",
            )

        # Case 1: Live limits say Plus with 50% used -> controller spent $50 => calibrated $100/week!
        limits_live = {
            "chatgpt": {
                "state": "connected",
                "plan": "Plus",
                "groups": [
                    {
                        "name": "Codex",
                        "windows": [
                            {
                                "label": "Wochenfenster",
                                "usedPercent": 50,
                                "windowMins": 10080,
                                "resetsAt": reset_at,
                            }
                        ],
                    }
                ],
            },
            "antigravity": {"state": "disconnected"},
        }
        with patch.object(account, "limits", return_value=limits_live["chatgpt"]), patch.object(
            agy_login, "limits", return_value=limits_live["antigravity"]
        ):
            self.call("/limits")

        rep = self.call(f"/{p1['id']}/usage?chatId=main")
        wb = rep["weeklyBudget"]["providers"][0]
        self.assertEqual(wb["source"], "calibrated")
        self.assertEqual(wb["plan"], "Plus")
        self.assertAlmostEqual(wb["estimatedWeeklyUsd"], 100.0, places=2)
        self.assertAlmostEqual(wb["percent"], 25.0, places=2)
        self.assertAlmostEqual(wb["controllerWindowUsd"], 50.0, places=2)

        # Case 2: External usage guard — Pro plan ($600 baseline), live says 80% used,
        # but controller only spent $50 => implied $62.50 < 0.5 * $600 => must NOT calibrate down!
        pro_limits = {
            "state": "connected",
            "plan": "Pro",
            "groups": [
                {
                    "name": "Codex",
                    "windows": [
                        {
                            "label": "Wochenfenster",
                            "usedPercent": 80,
                            "windowMins": 10080,
                            "resetsAt": reset_at,
                        }
                    ],
                }
            ],
        }
        with patch.object(account, "limits", return_value=pro_limits), patch.object(
            agy_login, "limits", return_value={"state": "disconnected"}
        ):
            self.call("/limits?refresh=1")

        rep_pro = self.call(f"/{p1['id']}/usage?chatId=main")
        wb_pro = rep_pro["weeklyBudget"]["providers"][0]
        self.assertEqual(wb_pro["source"], "plan")
        self.assertEqual(wb_pro["plan"], "Pro")
        self.assertAlmostEqual(wb_pro["estimatedWeeklyUsd"], 600.0, places=2)
        self.assertAlmostEqual(wb_pro["percent"], 4.17, places=2)

        # Case 3: Logout / invalidate_limits clears persisted limits too.
        api.invalidate_limits()
        self.assertIsNone(api._load_persisted_limits())

    def test_usage_google_two_weekly_pools_and_multi_week_calibration(self):
        now = 2_000_000_000.0
        week = 7 * 86400
        # Two earlier weeks + current week
        w1_reset = int(now - week)
        w1_start = w1_reset - week
        w2_reset = int(now)
        w2_start = w2_reset - week
        w3_reset = int(now + week)
        w3_start = w3_reset - week

        p = self.call("", {"name": "agy-multi", "auth": "google"}, 201)
        pid = p["id"]
        c_claude = self.call(f"/{pid}/chats", {"name": "Claude Chat", "auth": "google"}, 201)
        cid_claude = c_claude["id"]

        def insert_prompt(cid, ts, model, input_tokens):
            with api.db_lock, api.db:
                api.db.execute(
                    "INSERT INTO events(project, chat, ts, body) VALUES(?,?,?,?)",
                    (pid, cid, ts, json.dumps({"role": "user", "text": "x", "model": model, "auth": "google"})),
                )
                api.db.execute(
                    "INSERT INTO events(project, chat, ts, body) VALUES(?,?,?,?)",
                    (
                        pid,
                        cid,
                        ts + 1,
                        json.dumps(
                            {
                                "stopReason": "end_turn",
                                "usage": {
                                    "totalTokens": input_tokens,
                                    "inputTokens": input_tokens,
                                    "outputTokens": 0,
                                },
                            }
                        ),
                    ),
                )

        # gemini-4-neon: $3.00 / 1M input.
        # Week 1: $60 Gemini (20M input) -> 50% used => $120/week.
        # Week 2: $72 Gemini (24M input) -> 60% used => $120/week.
        # Week 3 (current): $6 Gemini (2M input) -> 2% used (<5%, so calibration carries over from W1+W2!).
        insert_prompt("main", w1_start + 86400, "gemini-4-neon", 20_000_000)
        insert_prompt("main", w2_start + 86400, "gemini-4-neon", 24_000_000)
        insert_prompt("main", w3_start + 3600, "gemini-4-neon", 2_000_000)

        # claude-sonnet-5-6: $2.00 / 1M input.
        # Week 2: $18 Claude (9M input) -> 50% used => $36/week.
        # Week 3 (current): $9 Claude (4.5M input) -> 25% used => $36/week.
        insert_prompt(cid_claude, w2_start + 86400, "claude-sonnet-5-6", 9_000_000)
        insert_prompt(cid_claude, w3_start + 3600, "claude-sonnet-5-6", 4_500_000)

        # Build two-group Antigravity payloads via agy_login.parse_limits
        def agy_payload(gem_rem, gem_reset, partner_rem, partner_reset):
            from datetime import datetime, timezone

            fmt = lambda ts: datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            return agy_login.parse_limits(
                {
                    "status": "success",
                    "command": {
                        "name": "usage",
                        "data": {
                            "plan": "Google AI Pro",
                            "groups": [
                                {
                                    "id": "gemini",
                                    "name": "Gemini",
                                    "models": ["gemini-4-neon", "gemini-4-hydrogen"],
                                    "buckets": [
                                        {
                                            "id": "gemini-weekly",
                                            "name": "Weekly",
                                            "window": "7 days",
                                            "remaining_fraction": gem_rem,
                                            "reset_time": fmt(gem_reset),
                                        }
                                    ],
                                },
                                {
                                    "id": "3p",
                                    "name": "Claude & GPT",
                                    "models": ["claude-sonnet-5-6", "claude-opus-5-6"],
                                    "buckets": [
                                        {
                                            "id": "3p-weekly",
                                            "name": "Weekly",
                                            "window": "7 days",
                                            "remaining_fraction": partner_rem,
                                            "reset_time": fmt(partner_reset),
                                        }
                                    ],
                                },
                            ],
                        },
                    },
                }
            )

        # Persist historical samples from Week 1 and Week 2, plus current Week 3 reading
        with patch.object(api.time, "time", return_value=w1_start + 2 * 86400):
            api._persist_limits(
                {
                    "fetchedAt": int(w1_start + 2 * 86400),
                    "chatgpt": {"state": "disconnected"},
                    "antigravity": agy_payload(0.50, w1_reset, 1.0, w1_reset),
                },
                sampled_at=w1_start + 2 * 86400,
            )
        with patch.object(api.time, "time", return_value=w2_start + 2 * 86400):
            api._persist_limits(
                {
                    "fetchedAt": int(w2_start + 2 * 86400),
                    "chatgpt": {"state": "disconnected"},
                    "antigravity": agy_payload(0.40, w2_reset, 0.50, w2_reset),
                },
                sampled_at=w2_start + 2 * 86400,
            )
        with patch.object(api.time, "time", return_value=w3_start + 7200):
            api._persist_limits(
                {
                    "fetchedAt": int(w3_start + 7200),
                    "chatgpt": {"state": "disconnected"},
                    "antigravity": agy_payload(0.98, w3_reset, 0.75, w3_reset),
                },
                sampled_at=w3_start + 7200,
            )

        # Verify post-chat cache invalidation does NOT wipe persisted limits or historical samples
        api.invalidate_weekly_spend_cache()
        self.assertIsNotNone(api.last_known_limits)

        # Per-chat Gemini: current week is only 2% used, so calibration carries over from W1+W2 ($120/week)!
        proj = api.projects()[pid]
        gem_rep = api.project_usage(proj, chat_id="main", now=w3_start + 7200)
        self.assertEqual(len(gem_rep["weeklyBudget"]["providers"]), 1)
        wb_gem = gem_rep["weeklyBudget"]["providers"][0]
        self.assertEqual(wb_gem["provider"], "google")
        self.assertEqual(wb_gem["pool"], "gemini")
        self.assertEqual(wb_gem["poolLabel"], "Gemini")
        self.assertEqual(wb_gem["source"], "calibrated")
        self.assertEqual(wb_gem["calibratedWeeks"], 2)
        self.assertTrue(wb_gem["calibratedFromHistory"])
        self.assertAlmostEqual(wb_gem["estimatedWeeklyUsd"], 120.0, places=2)

        # Per-chat Claude: calibrates independently from W2 + W3 ($36/week)!
        claude_rep = api.project_usage(proj, chat_id=cid_claude, now=w3_start + 7200)
        self.assertEqual(len(claude_rep["weeklyBudget"]["providers"]), 1)
        wb_claude = claude_rep["weeklyBudget"]["providers"][0]
        self.assertEqual(wb_claude["provider"], "google")
        self.assertEqual(wb_claude["pool"], "partner")
        self.assertEqual(wb_claude["poolLabel"], "Claude & GPT")
        self.assertEqual(wb_claude["source"], "calibrated")
        self.assertEqual(wb_claude["calibratedWeeks"], 2)
        self.assertFalse(wb_claude["calibratedFromHistory"])
        self.assertAlmostEqual(wb_claude["estimatedWeeklyUsd"], 36.0, places=2)

        # Whole project report shows BOTH Google pools separately with distinct labels and budgets
        proj_rep = api.project_usage(proj, chat_id=None, now=w3_start + 7200)
        self.assertEqual(len(proj_rep["weeklyBudget"]["providers"]), 2)
        by_pool = {w["pool"]: w for w in proj_rep["weeklyBudget"]["providers"]}
        self.assertEqual(by_pool["gemini"]["label"], "Antigravity · Gemini")
        self.assertAlmostEqual(by_pool["gemini"]["estimatedWeeklyUsd"], 120.0, places=2)
        self.assertEqual(by_pool["partner"]["label"], "Antigravity · Claude & GPT")
        self.assertAlmostEqual(by_pool["partner"]["estimatedWeeklyUsd"], 36.0, places=2)

        # Prompt occurring AFTER the last sample must NOT inflate calibration
        insert_prompt(cid_claude, w3_start + 10_000, "claude-sonnet-5-6", 9_000_000)  # +$18 after sample
        claude_after = api.project_usage(api.projects()[pid], chat_id=cid_claude, now=w3_start + 12_000)
        self.assertAlmostEqual(
            claude_after["weeklyBudget"]["providers"][0]["estimatedWeeklyUsd"], 36.0, places=2
        )

        # Provider-scoped invalidate_limits(provider="chatgpt") leaves Google samples intact
        api.invalidate_limits(provider="chatgpt")
        self.assertEqual(len(api._load_limit_samples(w3_start + 12_000)), 6)
        api.invalidate_limits(provider="google")
        self.assertEqual(len(api._load_limit_samples(w3_start + 12_000)), 0)

    def test_usage_subwindow_external_usage_recovery_and_delta_calibration(self):
        now = 2_000_000_000.0
        week = 7 * 86400
        reset_at = int(now + 2 * 86400)
        w_start = reset_at - week

        # Case A: Leading pure external usage (30% with $0 controller spend), then $40 for +40% => $100/week
        series_a = usage.SpendSeries({("chatgpt", "default"): [(w_start + 2 * 86400, 40.0)]})
        samples_a = [
            {
                "provider": "chatgpt",
                "pool": "default",
                "plan": "Plus",
                "sampledAt": w_start + 86400,
                "windowStart": w_start,
                "resetsAt": reset_at,
                "usedPercent": 30.0,
            },
            {
                "provider": "chatgpt",
                "pool": "default",
                "plan": "Plus",
                "sampledAt": w_start + 3 * 86400,
                "windowStart": w_start,
                "resetsAt": reset_at,
                "usedPercent": 70.0,
            },
        ]
        bm_a = usage.estimate_provider_budget(
            "chatgpt",
            now=now,
            limit_samples=samples_a,
            spend_series=series_a,
        )
        self.assertEqual(bm_a["source"], "calibrated")
        self.assertAlmostEqual(bm_a["estimatedWeeklyUsd"], 100.0, places=2)

        # Case B: Mid-week heavy external usage (20%/$20, then 80%/$0 external, then 95%/$15)
        # Whole window ($35 / 95% = $36.84 < $40 guard) fails, so sub-intervals recover ($20+$15)/(20%+15%) = $100!
        series_b = usage.SpendSeries(
            {
                ("chatgpt", "default"): [
                    (w_start + 10_000, 20.0),
                    (w_start + 200_000, 15.0),
                ]
            }
        )
        samples_b = [
            {
                "provider": "chatgpt",
                "pool": "default",
                "plan": "Plus",
                "sampledAt": w_start + 20_000,
                "windowStart": w_start,
                "resetsAt": reset_at,
                "usedPercent": 20.0,
            },
            {
                "provider": "chatgpt",
                "pool": "default",
                "plan": "Plus",
                "sampledAt": w_start + 100_000,
                "windowStart": w_start,
                "resetsAt": reset_at,
                "usedPercent": 80.0,
            },
            {
                "provider": "chatgpt",
                "pool": "default",
                "plan": "Plus",
                "sampledAt": w_start + 220_000,
                "windowStart": w_start,
                "resetsAt": reset_at,
                "usedPercent": 95.0,
            },
        ]
        bm_b = usage.estimate_provider_budget(
            "chatgpt",
            now=now,
            limit_samples=samples_b,
            spend_series=series_b,
        )
        self.assertEqual(bm_b["source"], "calibrated")
        self.assertAlmostEqual(bm_b["estimatedWeeklyUsd"], 100.0, places=2)

        # Case C: Periodic measurements WITHOUT resetsAt still calibrate from consecutive deltas
        series_c = usage.SpendSeries({("google", "gemini"): [(now - 3600, 35.0)]})
        samples_c = [
            {
                "provider": "google",
                "pool": "gemini",
                "groupName": "Gemini",
                "plan": None,
                "sampledAt": now - 7200,
                "windowStart": None,
                "resetsAt": None,
                "usedPercent": 20.0,
            },
            {
                "provider": "google",
                "pool": "gemini",
                "groupName": "Gemini",
                "plan": None,
                "sampledAt": now - 60,
                "windowStart": None,
                "resetsAt": None,
                "usedPercent": 55.0,
            },
        ]
        bm_c = usage.estimate_provider_budget(
            "google",
            pool="gemini",
            now=now,
            limit_samples=samples_c,
            spend_series=series_c,
        )
        self.assertEqual(bm_c["source"], "calibrated")
        self.assertAlmostEqual(bm_c["estimatedWeeklyUsd"], 100.0, places=2)

    def test_usage_separates_provider_fallbacks_and_unpriced_models(self):
        records = [
            dict(seq=i, time=10, chatId=str(i), model="unknown", auth=auth,
                 usage=dict(inputTokens=900, cachedReadTokens=800,
                            outputTokens=100, totalTokens=1000))
            for i, auth in enumerate(("chatgpt", "google", None))
        ]
        report = usage.report_from_records(records, {})
        self.assertEqual(len(report["byModel"]), 3)
        for model in report["byModel"]:
            if model["rateModel"]:
                self.assertTrue(model["fallback"])
                self.assertEqual(model["cost"]["uncachedInputTokens"], 100)
                self.assertEqual(model["priced"], 1)
            else:
                self.assertIsNone(model["usdPerMillion"])
                self.assertIsNone(model["costUsd"])
                self.assertEqual(model["priced"], 0)

    def test_usage_pricing_edge_cases(self):
        # Additive thoughtTokens (total == input + output + thought)
        c_add = usage.prompt_cost(
            {
                "totalTokens": 180_000,
                "inputTokens": 100_000,
                "outputTokens": 50_000,
                "thoughtTokens": 30_000,
            },
            model="gemini-3-pro",
        )
        # 0.1M * $2.00 + 0.08M * $12.00 = $0.20 + $0.96 = $1.16
        self.assertAlmostEqual(c_add["usd"], 1.16, places=4)

        # Inclusive inputTokens (inputTokens already includes cachedReadTokens)
        c_inc = usage.prompt_cost(
            {
                "totalTokens": 1_200_000,
                "inputTokens": 1_000_000,
                "cachedReadTokens": 800_000,
                "outputTokens": 200_000,
            },
            model="gpt-5.4",
        )
        # uncached = 200k ($0.50), cached = 800k ($0.20), output = 200k ($3.00) = $3.70
        self.assertAlmostEqual(c_inc["usd"], 3.70, places=4)

        # Claude cache write premium (1.25x base input)
        c_claude = usage.prompt_cost(
            {
                "totalTokens": 1_500_000,
                "inputTokens": 200_000,
                "cachedReadTokens": 800_000,
                "cachedWriteTokens": 400_000,
                "outputTokens": 100_000,
            },
            model="claude-sonnet-4-6",
        )
        # 0.2*3 + 0.8*0.3 + 0.4*3.75 + 0.1*15 = 0.6 + 0.24 + 1.5 + 1.5 = $3.84
        self.assertAlmostEqual(c_claude["usd"], 3.84, places=4)

        # GPT-6 models (Astra, Sol, Terra, Luna, and future 6.x fallback) & Claude 5.6
        c_astra = usage.prompt_cost(
            {
                "totalTokens": 2_100_000,
                "inputTokens": 1_000_000,
                "cachedReadTokens": 1_000_000,
                "outputTokens": 100_000,
            },
            model="gpt-6.3-astra",
        )
        # 1M * $8.00 + 1M * $0.40 + 0.1M * $40.00 = $8.00 + $0.40 + $4.00 = $12.40
        self.assertFalse(c_astra["fallback"])
        self.assertAlmostEqual(c_astra["usd"], 12.40, places=4)

        c_sol = usage.prompt_cost(
            {
                "totalTokens": 2_200_000,
                "inputTokens": 1_000_000,
                "cachedReadTokens": 1_000_000,
                "outputTokens": 200_000,
            },
            model="gpt-6.2-sol",
        )
        # 1M * $2.00 + 1M * $0.10 + 0.2M * $10.00 = $2.00 + $0.10 + $2.00 = $4.10
        self.assertFalse(c_sol["fallback"])
        self.assertAlmostEqual(c_sol["usd"], 4.10, places=4)

        c_terra = usage.prompt_cost(
            {"totalTokens": 1_100_000, "inputTokens": 1_000_000, "outputTokens": 100_000},
            model="gpt-6.1-terra",
        )
        self.assertAlmostEqual(c_terra["usd"], 1.50, places=4)

        c_luna = usage.prompt_cost(
            {"totalTokens": 2_000_000, "inputTokens": 1_000_000, "outputTokens": 1_000_000},
            model="gpt-6-luna",
        )
        self.assertAlmostEqual(c_luna["usd"], 0.60, places=4)

        c_gpt6_fb = usage.prompt_cost(
            {"totalTokens": 1_000_000, "inputTokens": 1_000_000, "outputTokens": 0},
            model="gpt-6.5-astra",
        )
        self.assertTrue(c_gpt6_fb["fallback"])
        self.assertEqual(c_gpt6_fb["rateModel"], "gpt-6.3-astra")
        self.assertAlmostEqual(c_gpt6_fb["usd"], 8.00, places=4)

        c_claude5 = usage.prompt_cost(
            {
                "totalTokens": 2_100_000,
                "inputTokens": 1_000_000,
                "cachedReadTokens": 1_000_000,
                "outputTokens": 100_000,
            },
            model="claude-sonnet-5-6",
        )
        # 1M * $2.00 + 1M * $0.10 + 0.1M * $10.00 = $3.10
        self.assertFalse(c_claude5["fallback"])
        self.assertAlmostEqual(c_claude5["usd"], 3.10, places=4)

        # Fallback model rate for unknown minor version and Standardmodell
        c_fb = usage.prompt_cost(
            {"totalTokens": 1_000_000, "inputTokens": 1_000_000, "outputTokens": 0},
            model="gpt-5.9-mini",
        )
        self.assertTrue(c_fb["fallback"])
        self.assertAlmostEqual(c_fb["usd"], 0.75, places=4)

        # Unpriceable when only totalTokens is reported (no input/output split)
        self.assertIsNone(usage.prompt_cost({"totalTokens": 5000}, model="gpt-5.4"))

        # Old prompt outside 7-day window counted in total percent, excluded from windowPercent
        now = 2_000_000_000
        events = [
            {"seq": 1, "time": now - 10 * 86400, "chatId": "main", "event": {"role": "user", "model": "gpt-5.4"}},
            {
                "seq": 2,
                "time": now - 10 * 86400,
                "chatId": "main",
                "event": {"stopReason": "end_turn", "usage": {"totalTokens": 4_000_000, "inputTokens": 4_000_000, "outputTokens": 0}},
            },
            {"seq": 3, "time": now - 3600, "chatId": "main", "event": {"role": "user", "model": "gpt-5.4"}},
            {
                "seq": 4,
                "time": now - 3600,
                "chatId": "main",
                "event": {"stopReason": "end_turn", "usage": {"totalTokens": 1_600_000, "inputTokens": 1_600_000, "outputTokens": 0}},
            },
        ]
        rep = usage.report(
            events,
            now=now,
            chat_id="main",
            chat_meta={"main": {"name": "Hauptchat", "auth": "chatgpt"}},
        )
        wb = rep["weeklyBudget"]["providers"][0]
        # Total = $10 + $4 = $14 => 17.5% of $80; window = $4 => 5.0% of $80
        self.assertAlmostEqual(wb["usd"], 14.0, places=4)
        self.assertAlmostEqual(wb["percent"], 17.5, places=2)
        self.assertAlmostEqual(wb["windowUsd"], 4.0, places=4)
        self.assertAlmostEqual(wb["windowPercent"], 5.0, places=2)

    def test_usage_call_reasons_and_context_window(self):
        p = self.call("", {"name": "ctx-demo", "auth": "chatgpt"}, 201)
        pid = p["id"]
        proj = api.projects()[pid]
        proj["model"] = "gpt-6.2-sol"
        api.save(proj, "off")

        # 1) Direct user turn without tools
        api.event(proj, {"role": "user", "text": "Hallo", "model": "gpt-6.2-sol", "purpose": "user"}, "main")
        api.event(proj, {"sessionUpdate": "usage_update", "used": 12000, "size": 1_050_000}, "main")
        api.event(
            proj,
            {
                "stopReason": "end_turn",
                "usage": {
                    "totalTokens": 12000,
                    "inputTokens": 2000,
                    "cachedReadTokens": 9000,
                    "outputTokens": 1000,
                    "thoughtTokens": 300,
                },
            },
            "main",
        )
        # 2) Background next-prompt suggestion call (must not appear in compact history!)
        api.event(
            proj,
            {
                "usageCall": True,
                "purpose": "suggestion",
                "model": "gpt-6.2-sol",
                "stopReason": "end_turn",
                "usage": {"totalTokens": 500, "inputTokens": 450, "outputTokens": 50},
            },
            "main",
        )
        # 3) User turn with 2 tool calls + compaction + updated context window
        api.event(proj, {"role": "user", "text": "Fix tests", "model": "gpt-6.2-sol"}, "main")
        api.event(proj, {"sessionUpdate": "tool_call", "toolCallId": "t1", "title": "read"}, "main")
        api.event(proj, {"sessionUpdate": "tool_call_update", "toolCallId": "t1", "status": "completed"}, "main")
        api.event(proj, {"sessionUpdate": "tool_call", "toolCallId": "t2", "title": "edit"}, "main")
        api.event(proj, {"sessionUpdate": "compaction_update", "compactionId": "c1", "status": "completed"}, "main")
        api.event(proj, {"sessionUpdate": "usage_update", "used": 210_000, "size": 1_050_000}, "main")
        api.event(
            proj,
            {
                "stopReason": "end_turn",
                "usage": {
                    "totalTokens": 320_000,
                    "inputTokens": 20_000,
                    "cachedReadTokens": 290_000,
                    "outputTokens": 10_000,
                    "thoughtTokens": 4_000,
                },
            },
            "main",
        )
        # 4) Explicit /compact turn
        api.event(proj, {"role": "user", "text": "/compact", "model": "gpt-6.2-sol"}, "main")
        api.event(
            proj,
            {
                "stopReason": "end_turn",
                "usage": {"totalTokens": 40_000, "inputTokens": 35_000, "outputTokens": 5_000},
            },
            "main",
        )

        # Compact history must NOT contain usageCall or compaction_update events.
        compact = self.call(f"/{pid}/history?chatId=main&compact=1")["events"]
        self.assertFalse(any(row["event"].get("usageCall") for row in compact))
        self.assertFalse(
            any(row["event"].get("sessionUpdate") == "compaction_update" for row in compact)
        )

        markers = [row["event"] for row in compact if "contextCompacted" in row["event"]
                   or "contextSample" in row["event"]]
        self.assertEqual(markers, [{"contextSample": 12000}, {"contextCompacted": True},
                                   {"contextSample": 210000}])

        # Per-chat usage report contains all 4 calls with exact reasons, breakdowns, and context window.
        rep = self.call(f"/{pid}/usage?chatId=main")
        self.assertNotIn("text", json.dumps(rep))
        self.assertEqual(len(rep["prompts"]), 4)
        self.assertEqual(rep["prompts"][0]["purpose"], "user")
        self.assertEqual(rep["prompts"][0]["toolCalls"], 0)
        self.assertEqual(rep["prompts"][0]["reason"], "Antwort auf Nutzereingabe")

        self.assertEqual(rep["prompts"][1]["purpose"], "suggestion")
        self.assertEqual(rep["prompts"][1]["reason"], "Vorschlag nächste Chateingabe")
        self.assertEqual(rep["prompts"][1]["usage"]["totalTokens"], 500)

        self.assertEqual(rep["prompts"][2]["purpose"], "user")
        self.assertEqual(rep["prompts"][2]["toolCalls"], 2)
        self.assertTrue(rep["prompts"][2]["compacted"])
        self.assertEqual(
            rep["prompts"][2]["reason"],
            "Nutzereingabe · inkl. 2 Tool-Aufrufe · inkl. Compaction",
        )

        self.assertEqual(rep["prompts"][3]["purpose"], "compaction")
        self.assertEqual(rep["prompts"][3]["reason"], "Compaction")

        # Breakdown by model and by purpose category
        self.assertEqual(len(rep["byModel"]), 1)
        self.assertEqual(rep["byModel"][0]["model"], "gpt-6.2-sol")
        self.assertEqual(rep["byModel"][0]["totalTokens"], 372_500)
        self.assertEqual(rep["byModel"][0]["cachedReadTokens"], 299_000)
        self.assertEqual(rep["byModel"][0]["thoughtTokens"], 4_300)

        by_purpose = {b["purpose"]: b for b in rep["byPurpose"]}
        self.assertEqual(set(by_purpose), {"user", "user_tools", "suggestion", "compaction"})
        self.assertEqual(by_purpose["user_tools"]["totalTokens"], 320_000)
        self.assertEqual(by_purpose["user_tools"]["label"], "Nutzereingabe mit Tool-Aufrufen")
        self.assertEqual(by_purpose["suggestion"]["totalTokens"], 500)
        self.assertEqual(by_purpose["compaction"]["totalTokens"], 40_000)

        # Latest usage_update was 210k / 1.05M = 20.0%
        win = rep["windowUsage"]
        self.assertEqual(win["used"], 210_000)
        self.assertEqual(win["size"], 1_050_000)
        self.assertAlmostEqual(win["percent"], 20.0, places=1)
        self.assertFalse(win["estimated"])

        # Project listing exposes contextUsage on the chat for live display in the chat composer.
        projs = self.call("")
        entry = next(item for item in projs if item["id"] == pid)
        main_chat = next(c for c in entry["chats"] if c["id"] == "main")
        self.assertEqual(main_chat["contextUsage"]["used"], 210_000)
        self.assertEqual(main_chat["contextUsage"]["size"], 1_050_000)
        self.assertAlmostEqual(main_chat["contextUsage"]["percent"], 20.0, places=1)

        # Single-step turn fallback (no usage_update) estimates context from totalTokens + model window.
        c2 = self.call(f"/{pid}/chats", {"name": "Agy", "auth": "google"}, 201)
        api.event(proj, {"role": "user", "text": "Hi", "model": "gemini-4-neon"}, c2["id"])
        api.event(
            proj,
            {
                "stopReason": "end_turn",
                "usage": {"totalTokens": 50_000, "inputTokens": 45_000, "outputTokens": 5_000},
            },
            c2["id"],
        )
        c2_rep = self.call(f"/{pid}/usage?chatId={c2['id']}")
        self.assertEqual(c2_rep["windowUsage"]["used"], 50_000)
        self.assertEqual(c2_rep["windowUsage"]["size"], 1_000_000)
        self.assertAlmostEqual(c2_rep["windowUsage"]["percent"], 5.0, places=1)
        self.assertTrue(c2_rep["windowUsage"]["estimated"])

        # Multi-tool turn without usage_update must NOT treat summed tokens as context window.
        c3 = self.call(f"/{pid}/chats", {"name": "MultiTool", "auth": "google"}, 201)
        api.event(proj, {"role": "user", "text": "Work", "model": "gemini-4-neon"}, c3["id"])
        api.event(proj, {"sessionUpdate": "tool_call", "toolCallId": "mt1", "title": "run"}, c3["id"])
        api.event(
            proj,
            {
                "stopReason": "end_turn",
                "usage": {"totalTokens": 600_000, "inputTokens": 550_000, "outputTokens": 50_000},
            },
            c3["id"],
        )
        c3_rep = self.call(f"/{pid}/usage?chatId={c3['id']}")
        self.assertIsNone(c3_rep["windowUsage"])

    def test_compaction_events_codex_vibe_and_dedup(self):
        p = self.call("", {"name": "comp-demo", "auth": "chatgpt"}, 201)
        pid = p["id"]
        proj = api.projects()[pid]

        # 1) Legacy Codex CompactionReporter tool call + regular tool call in same turn
        api.event(proj, {"role": "user", "text": "Work", "model": "gpt-6.2-sol"}, "main")
        api.event(proj, {"sessionUpdate": "usage_update", "used": 200_000, "size": 1_050_000}, "main")
        api.event(proj, {"sessionUpdate": "tool_call", "toolCallId": "t1", "title": "read", "status": "completed"}, "main")
        api.event(
            proj,
            {
                "sessionUpdate": "tool_call",
                "toolCallId": "c-codex",
                "kind": "think",
                "title": "Compact conversation",
                "status": "in_progress",
            },
            "main",
        )
        api.event(
            proj,
            {
                "sessionUpdate": "tool_call_update",
                "toolCallId": "c-codex",
                "title": "Compact conversation",
                "status": "completed",
            },
            "main",
        )
        # Duplicate completion for the same toolCallId must be deduplicated in compact history.
        api.event(
            proj,
            {
                "sessionUpdate": "tool_call_update",
                "toolCallId": "c-codex",
                "title": "Compact conversation",
                "status": "completed",
            },
            "main",
        )
        api.event(proj, {"sessionUpdate": "usage_update", "used": 40_000, "size": 1_050_000}, "main")
        api.event(
            proj,
            {
                "stopReason": "end_turn",
                "usage": {"totalTokens": 240_000, "inputTokens": 230_000, "outputTokens": 10_000},
            },
            "main",
        )

        # 2) Mistral Vibe auto-compaction checkpoint + /compact tool call
        api.event(proj, {"role": "user", "text": "More work", "model": "mistral-vibe"}, "main")
        api.event(
            proj,
            {
                "sessionUpdate": "tool_call",
                "toolCallId": "c-vibe-auto",
                "kind": "think",
                "title": "Compacting conversation",
                "status": "in_progress",
                "_meta": {"checkpoint_kind": "compaction"},
            },
            "main",
        )
        api.event(
            proj,
            {
                "sessionUpdate": "tool_call_update",
                "toolCallId": "c-vibe-auto",
                "kind": "think",
                "title": "Compacted conversation",
                "status": "completed",
                "_meta": {"checkpoint_kind": "compaction"},
            },
            "main",
        )
        api.event(
            proj,
            {
                "sessionUpdate": "tool_call",
                "toolCallId": "c-vibe-cmd",
                "kind": "other",
                "title": "Compacting conversation history...",
                "status": "in_progress",
            },
            "main",
        )
        api.event(
            proj,
            {
                "sessionUpdate": "tool_call_update",
                "toolCallId": "c-vibe-cmd",
                "title": "Compacted conversation history",
                "status": "completed",
            },
            "main",
        )
        api.event(
            proj,
            {
                "stopReason": "end_turn",
                "usage": {"totalTokens": 60_000, "inputTokens": 55_000, "outputTokens": 5_000},
            },
            "main",
        )

        compact = self.call(f"/{pid}/history?chatId=main&compact=1")["events"]
        compact_events = [row["event"] for row in compact]
        # No compaction tool calls leak as UI tool calls; exactly 3 contextCompacted dividers appear.
        tool_ids = [ev.get("toolCallId") for ev in compact_events if ev.get("sessionUpdate") in ("tool_call", "tool_call_update")]
        self.assertEqual(tool_ids, ["t1"])
        self.assertEqual(sum(1 for ev in compact_events if ev.get("contextCompacted")), 3)

        rep = self.call(f"/{pid}/usage?chatId=main")
        self.assertEqual(len(rep["prompts"]), 2)
        self.assertEqual(rep["prompts"][0]["toolCalls"], 1)
        self.assertTrue(rep["prompts"][0]["compacted"])
        self.assertEqual(rep["prompts"][1]["toolCalls"], 0)
        self.assertTrue(rep["prompts"][1]["compacted"])

        detail0 = self.call(f"/{pid}/usage-prompt?chatId=main&seq={rep['prompts'][0]['seq']}")
        self.assertTrue(detail0["compacted"])
        self.assertEqual(detail0["toolCallsCount"], 1)
        detail1 = self.call(f"/{pid}/usage-prompt?chatId=main&seq={rep['prompts'][1]['seq']}")
        self.assertTrue(detail1["compacted"])
        self.assertEqual(detail1["toolCallsCount"], 0)

    def test_live_compaction_phase(self):
        p = self.call("", {"name": "phase-comp", "auth": "chatgpt"}, 201)
        pid = p["id"]
        seen_phases = []
        orig_phase = api.phase

        def record_phase(proj, step, detail=None):
            seen_phases.append(step)
            return orig_phase(proj, step, detail)

        class CompactionAdapter:
            def __init__(self):
                self.stdin = io.StringIO()
                self.stdout = self._stream()
                self.stderr = io.StringIO()

            def _stream(self):
                yield json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"agentCapabilities": {}}}) + "\n"
                yield json.dumps({"jsonrpc": "2.0", "id": 2, "result": {"sessionId": "s1"}}) + "\n"
                yield json.dumps({
                    "jsonrpc": "2.0",
                    "method": "session/update",
                    "params": {"update": {"sessionUpdate": "compaction_update", "compactionId": "c1", "status": "in_progress"}},
                }) + "\n"
                yield json.dumps({
                    "jsonrpc": "2.0",
                    "method": "session/update",
                    "params": {"update": {"sessionUpdate": "compaction_update", "compactionId": "c1", "status": "completed"}},
                }) + "\n"
                yield json.dumps({"jsonrpc": "2.0", "id": 3, "result": {"stopReason": "end_turn"}}) + "\n"

            def poll(self):
                return None

            def terminate(self):
                pass

            def kill(self):
                pass

            def wait(self, timeout=None):
                return 0

        self.enterContext(patch.object(account, "access", return_value="tok"))
        self.enterContext(patch.object(api, "phase", side_effect=record_phase))
        with patch.object(worker, "secret", return_value="key"), \
             patch.object(worker, "cloud", return_value={"server": {"id": 1}}), \
             patch.object(worker, "create", return_value={"id": 1, "public_net": {"ipv4": {"ip": "localhost"}}}), \
             patch.object(worker, "ready"), \
             patch.object(worker, "connect", return_value=CompactionAdapter()), \
             patch.object(worker, "backup"), \
             patch.object(worker, "remove"), \
             patch.object(storage, "publish", return_value={"files": {}, "path": "x"}):
            self.call(f"/{pid}/chat", {"prompt": "hi"})
        self.assertIn("compacting", seen_phases)
        idx = seen_phases.index("compacting")
        self.assertEqual(seen_phases[idx + 1], "working")
        compact = self.call(f"/{pid}/history?chatId=main&compact=1")["events"]
        self.assertTrue(any(row["event"].get("contextCompacted") for row in compact))

    def test_usage_index_incremental_parity_and_rebuild(self):
        now = api.time.time()
        p = self.call("", {"name": "idx-demo", "auth": "chatgpt"}, 201)
        pid = p["id"]
        c2 = self.call(f"/{pid}/chats", {"name": "Forked", "auth": "google"}, 201)
        proj = api.projects()[pid]

        # Step 1: Start VM + open user turn with streaming chunks and one tool call, then sync mid-turn.
        api.event(proj, {"vmEvent": "start", "vm": "vm-1", "at": now - 120}, "main")
        api.event(proj, {"role": "user", "text": "step 1", "model": "gpt-6.2-sol"}, "main")
        api.event(proj, {"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "thinking"}}, "main")
        api.event(proj, {"sessionUpdate": "tool_call", "toolCallId": "t1", "title": "bash"}, "main")
        api.event(proj, {"sessionUpdate": "tool_call_update", "toolCallId": "t1", "_meta": {"terminal_output_delta": {"data": "out" * 100}}}, "main")
        mid = api.project_usage(proj, chat_id="main", now=now)
        self.assertEqual(len(mid["prompts"]), 1)
        self.assertEqual(mid["prompts"][0]["toolCalls"], 1)
        self.assertIsNone(mid["prompts"][0]["usage"])

        # Step 2: Interleaved completed usageCall while turn is still open, duplicate toolCallId,
        # new toolCallId, compaction, usage_update, and stopReason; then sync incrementally.
        api.event(
            proj,
            {
                "usageCall": True,
                "purpose": "title",
                "model": "gpt-6.2-sol",
                "stopReason": "end_turn",
                "usage": {"totalTokens": 300, "inputTokens": 250, "outputTokens": 50},
            },
            "main",
        )
        api.event(proj, {"sessionUpdate": "tool_call_update", "toolCallId": "t1", "status": "completed"}, "main")
        api.event(proj, {"sessionUpdate": "tool_call", "toolCallId": "t2", "title": "edit"}, "main")
        api.event(proj, {"sessionUpdate": "compaction_update", "status": "completed"}, "main")
        api.event(proj, {"sessionUpdate": "usage_update", "used": 80_000, "size": 1_050_000}, "main")
        api.event(
            proj,
            {
                "stopReason": "end_turn",
                "usage": {
                    "totalTokens": 120_000,
                    "inputTokens": 20_000,
                    "cachedReadTokens": 90_000,
                    "outputTokens": 10_000,
                },
            },
            "main",
        )
        api.event(proj, {"vmEvent": "end", "vm": "vm-1"}, "main")

        # Forked events in c2: context_usage must still track them, while usage prompts skip them.
        api.event(proj, {"role": "user", "text": "copied", "model": "gemini-4-neon", "forked": True}, c2["id"])
        api.event(proj, {"sessionUpdate": "usage_update", "used": 45_000, "size": 1_000_000, "forked": True}, c2["id"])
        api.event(
            proj,
            {
                "stopReason": "end_turn",
                "usage": {"totalTokens": 45_000, "inputTokens": 40_000, "outputTokens": 5_000},
                "forked": True,
            },
            c2["id"],
        )
        api.event(proj, {"role": "user", "text": "new", "model": "gemini-4-neon"}, c2["id"])
        api.event(
            proj,
            {
                "stopReason": "end_turn",
                "usage": {"totalTokens": 60_000, "inputTokens": 50_000, "outputTokens": 10_000},
            },
            c2["id"],
        )

        # Verify exact parity with raw usage.report(history(proj), ...) across all scopes.
        raw_events = api.history(proj)
        chat_meta = api._project_chat_meta(proj)
        for scope_cid in (None, "main", c2["id"]):
            indexed_rep = api.project_usage(proj, chat_id=scope_cid, now=now)
            raw_rep = usage.report(raw_events, now=now, chat_id=scope_cid, chat_meta=chat_meta)
            self.assertEqual(indexed_rep, raw_rep)

        # Verify index rebuild when usage_meta version is bumped.
        with api.db_lock, api.db:
            api.db.execute("UPDATE usage_meta SET value='0' WHERE key='version'")
        rebuilt_rep = api.project_usage(proj, chat_id=None, now=now)
        raw_proj_rep = usage.report(raw_events, now=now, chat_id=None, chat_meta=chat_meta)
        self.assertEqual(rebuilt_rep, raw_proj_rep)
        self.assertEqual(
            api._historical_context_usage(pid, c2["id"], model="gemini-4-neon", auth="google")["used"],
            60_000,
        )

    def test_usage_prompt_detail_parallel_tools_scripts_and_secrets(self):
        p = self.call("", {"name": "prompt-detail", "auth": "chatgpt"}, 201)
        pid = p["id"]
        c2 = self.call(f"/{pid}/chats", {"name": "Followup", "auth": "google"}, 201)
        proj = api.projects()[pid]

        def add_ev(body, cid="main", ts=None):
            api.event(proj, body, cid)
            with api.db_lock, api.db:
                row = api.db.execute("SELECT MAX(seq) FROM events").fetchone()
                seq = row[0]
                if ts is not None:
                    api.db.execute("UPDATE events SET ts=? WHERE seq=?", (ts, seq))
            return seq

        t0 = 1766400000.0
        user_seq = add_ev({"role": "user", "text": "Prüfe Skripte und deploye bitte", "model": "gpt-5.4"}, "main", t0)
        # Parallel group 1: read_file + ai_controller/list_scripts (with nested mcpCall deduplication)
        add_ev(
            {"sessionUpdate": "tool_call", "toolCallId": "t1", "title": "read_file", "kind": "read", "status": "in_progress",
             "rawInput": {"Path": "ai-controller/api.py"}},
            "main",
            t0 + 1.0,
        )
        add_ev(
            {"sessionUpdate": "tool_call", "toolCallId": "t2", "title": "call_mcp_tool", "kind": "mcp", "status": "in_progress",
             "rawInput": {"ServerName": "ai_controller", "ToolName": "list_scripts", "Arguments": {}}},
            "main",
            t0 + 1.1,
        )
        add_ev(
            {"mcpCall": {"server": "ai_controller", "tool": "list_scripts", "status": "completed", "count": 3,
                         "startedAt": t0 + 1.15, "finishedAt": t0 + 1.35, "durationMs": 200}},
            "main",
            t0 + 1.35,
        )
        add_ev({"sessionUpdate": "tool_call_update", "toolCallId": "t1", "status": "completed"}, "main", t0 + 1.5)
        add_ev({"sessionUpdate": "tool_call_update", "toolCallId": "t2", "status": "completed"}, "main", t0 + 1.6)

        # Interleaved one-shot usageCall mid-turn must NOT cut off the user turn.
        title_seq = add_ev(
            {"usageCall": True, "purpose": "title", "model": "gpt-5.4-mini", "stopReason": "end_turn",
             "usage": {"totalTokens": 200, "inputTokens": 150, "outputTokens": 50}},
            "main",
            t0 + 2.0,
        )

        # Sequential run_script wrapped by ACP tool_call + scriptRun + mcpCall -> deduplicated into 1 call.
        add_ev(
            {"sessionUpdate": "tool_call", "toolCallId": "t3", "title": "ai_controller/run_script", "status": "in_progress",
             "rawInput": {"name": "deploy", "args": ["prod"], "reason": "Deploy build"}},
            "main",
            t0 + 3.0,
        )
        add_ev(
            {"scriptRun": {"runId": 9, "name": "deploy", "target": "controller", "args": ["prod"],
                           "exitCode": 0, "timedOut": False, "durationMs": 1400, "approved": "auto",
                           "stdout": "deployed prod\n", "stderr": "", "truncated": False}},
            "main",
            t0 + 4.4,
        )
        add_ev(
            {"mcpCall": {"server": "ai_controller", "tool": "run_script", "name": "deploy", "args": ["prod"],
                         "status": "completed", "target": "controller", "exitCode": 0,
                         "startedAt": t0 + 3.0, "finishedAt": t0 + 4.45, "durationMs": 1450}},
            "main",
            t0 + 4.45,
        )
        add_ev({"sessionUpdate": "tool_call_update", "toolCallId": "t3", "status": "completed"}, "main", t0 + 4.5)

        # Parallel group 2 (standalone controller calls without ACP tool_call wrapper):
        # secretDecision + mcpCall pair overlapping in time with standalone list_secrets mcpCall.
        add_ev(
            {"secretDecision": "granted", "secretName": "github-token", "secretScope": "chat",
             "secretPath": "/home/runner/.chat-secrets/main/github-token"},
            "main",
            t0 + 6.0,
        )
        add_ev(
            {"mcpCall": {"server": "ai_controller", "tool": "request_secret", "name": "github-token",
                         "status": "granted", "scope": "chat",
                         "startedAt": t0 + 5.5, "finishedAt": t0 + 6.2, "durationMs": 700}},
            "main",
            t0 + 6.2,
        )
        add_ev(
            {"mcpCall": {"server": "ai_controller", "tool": "list_secrets", "status": "completed",
                         "grantedCount": 1, "availableCount": 2,
                         "startedAt": t0 + 5.8, "finishedAt": t0 + 6.3, "durationMs": 500}},
            "main",
            t0 + 6.3,
        )

        # Sequential standalone denied scriptDecision.
        add_ev({"scriptDecision": "denied", "scriptName": "wipe-db", "reason": "Nicht nötig"}, "main", t0 + 8.0)

        add_ev({"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Fertig!"}}, "main", t0 + 9.0)
        add_ev(
            {"stopReason": "end_turn",
             "usage": {"totalTokens": 12000, "inputTokens": 9000, "cachedReadTokens": 2000, "outputTokens": 1000}},
            "main",
            t0 + 10.0,
        )

        detail = self.call(f"/{pid}/usage-prompt?seq={user_seq}&chatId=main")
        self.assertEqual(detail["seq"], user_seq)
        self.assertEqual(detail["chatId"], "main")
        self.assertEqual(detail["jumpSeq"], user_seq)
        self.assertEqual(detail["promptPreview"], "Prüfe Skripte und deploye bitte")
        self.assertEqual(detail["durationMs"], 10000)
        self.assertEqual(detail["toolCallsCount"], 6)
        self.assertEqual(detail["parallelGroupsCount"], 2)
        self.assertEqual(detail["parallelToolCallsCount"], 4)

        groups = detail["toolGroups"]
        self.assertEqual(len(groups), 4)
        # Group 0: parallel [read_file, list_scripts]
        self.assertTrue(groups[0]["parallel"])
        self.assertEqual(groups[0]["count"], 2)
        self.assertEqual(groups[0]["calls"][0]["title"], "read_file")
        self.assertEqual(groups[0]["calls"][0]["detail"], "ai-controller/api.py")
        self.assertEqual(groups[0]["calls"][1]["category"], "script")
        self.assertEqual(groups[0]["calls"][1]["title"], "Skripte abfragen")
        self.assertEqual(groups[0]["calls"][1]["detail"], "3 aktivierte Skripte")
        # Group 1: sequential run_script deploy (deduped, with args and output)
        self.assertFalse(groups[1]["parallel"])
        self.assertEqual(groups[1]["calls"][0]["category"], "script")
        self.assertEqual(groups[1]["calls"][0]["title"], "Skript „deploy“")
        self.assertIn("Exit 0", groups[1]["calls"][0]["detail"])
        self.assertIn("Auto-Freigabe", groups[1]["calls"][0]["detail"])
        self.assertEqual(groups[1]["calls"][0]["args"], ["prod"])
        self.assertEqual(
            groups[1]["calls"][0]["output"],
            {"stdout": "deployed prod\n", "stderr": "", "truncated": False},
        )
        # Group 2: parallel standalone [request_secret, list_secrets]
        self.assertTrue(groups[2]["parallel"])
        self.assertEqual(groups[2]["count"], 2)
        self.assertEqual(groups[2]["calls"][0]["category"], "secret")
        self.assertEqual(groups[2]["calls"][0]["title"], "Secret „github-token“ anfragen")
        self.assertEqual(groups[2]["calls"][0]["detail"], "Für diesen Chat freigegeben")
        self.assertEqual(groups[2]["calls"][1]["category"], "secret")
        self.assertEqual(groups[2]["calls"][1]["title"], "Secrets abfragen")
        self.assertEqual(groups[2]["calls"][1]["detail"], "1 freigegeben · 2 verfügbar")
        # Group 3: sequential denied scriptDecision
        self.assertFalse(groups[3]["parallel"])
        self.assertEqual(groups[3]["calls"][0]["category"], "script")
        self.assertEqual(groups[3]["calls"][0]["status"], "denied")
        self.assertIn("Abgelehnt", groups[3]["calls"][0]["detail"])
        self.assertIn("Nicht nötig", groups[3]["calls"][0]["detail"])

        # One-shot background usageCall has no jumpSeq and no tools.
        title_detail = self.call(f"/{pid}/usage-prompt?seq={title_seq}&chatId=main")
        self.assertIsNone(title_detail["jumpSeq"])
        self.assertEqual(title_detail["toolGroups"], [])
        self.assertEqual(title_detail["toolCallsCount"], 0)

        # Streaming followup usageCall jumps to its agent reply seq.
        fu_seq = add_ev({"usageCall": True, "purpose": "followup", "model": "gemini-4-neon"}, c2["id"], t0 + 20.0)
        reply_seq = add_ev({"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Antwort"}}, c2["id"], t0 + 21.0)
        add_ev({"stopReason": "end_turn", "usage": {"totalTokens": 500, "inputTokens": 400, "outputTokens": 100}}, c2["id"], t0 + 22.0)
        fu_detail = self.call(f"/{pid}/usage-prompt?seq={fu_seq}&chatId={c2['id']}")
        self.assertEqual(fu_detail["jumpSeq"], reply_seq)

        # Validation / 404 cases
        self.call(f"/{pid}/usage-prompt?seq=abc", None, 400)
        self.call(f"/{pid}/usage-prompt?seq=999999", None, 404)
        self.call(f"/{pid}/usage-prompt?seq={user_seq}&chatId=nope", None, 404)

    def test_vm_hours(self):
        events = [
            {"time": 0, "event": {"vmEvent": "start", "vm": 1, "at": 0}},
            {"time": 10, "event": {"vmEvent": "start", "vm": 1, "at": 0}},
            {"time": 70, "event": {"vmEvent": "end", "vm": 1}},
            {"time": 100, "event": {"vmEvent": "start", "vm": 2, "at": 100}},
        ]
        report = usage.report(events, 3701)
        self.assertEqual(report["vmSeconds"], 3671)
        self.assertEqual(report["vmHours"], 3)

    def test_discard_after_idle_failure(self):
        pid = self.call("", {"name": "discard"}, 201)["id"]
        p = api.projects()[pid]
        p.update(vm=123, instance="abc", snapshot={"files": {}})
        api.save(p, "running")
        path = "/" + pid + "/stop"
        self.call(path, {"discardVm": 123}, 409)
        p["idle_error"] = True
        api.save(p, "running")
        with patch.object(worker, "cloud"), patch.object(worker, "find", return_value={"id":123}), patch.object(
            worker, "backup"
        ) as backup, patch.object(storage, "publish") as publish, patch.object(worker, "remove") as remove:
            self.call(path, {"discardVm": 456}, 409)
            remove.assert_not_called()
            self.assertEqual(self.call(path, {"discardVm": 123})["status"], "off")
            remove.assert_called_once()
            backup.assert_not_called()
            publish.assert_not_called()
        self.assertEqual(api.snapshot_with_files(api.projects()[pid])["files"], p["snapshot"]["files"])

    def test_missing_vm(self):
        pid = self.call("", {"name": "missing"}, 201)["id"]
        p = api.projects()[pid]
        p.update(vm=123, instance="abc", ip="192.0.2.1", last_activity=1,
                 idle_error=True, snapshot={"files": {}})
        api.save(p, "running")
        with patch.object(worker, "cloud", side_effect=[
            worker.CloudError(503), worker.CloudError(404, "not_found"), {"servers": []}
        ]) as cloud, patch.object(worker, "backup") as backup, patch.object(
            worker, "workspace_idle"
        ) as idle:
            api.sweep(api.IDLE_SECONDS + 2)
            self.assertEqual(api.projects()[pid]["status"], "running")
            api.sweep(api.IDLE_SECONDS + 3)
            cloud.assert_any_call("GET", "/123")
            idle.assert_not_called()
            backup.assert_not_called()
        current = api.projects()[pid]
        self.assertEqual(current["status"], "off")
        self.assertEqual(api.snapshot_with_files(current)["files"], p["snapshot"]["files"])
        for key in ("vm", "instance", "ip", "idle_error"):
            self.assertNotIn(key, current)

    def test_idle(self):
        p = self.call("", {"name": "timer"}, 201)
        pid = p["id"]
        p = api.projects()[pid]
        p["vm"] = 123
        p["last_activity"] = 100
        api.save(p, "running")
        with patch.object(api, "IDLE_SECONDS", 1800), patch.object(
            worker, "workspace_idle", side_effect=[60, 1801, 1900]
        ) as age, patch.object(worker, "backup"), patch.object(
            storage, "publish", side_effect=[ValueError(), {"files": {}}]
        ), patch.object(
            worker, "remove"
        ) as remove:
            api.sweep(1899)
            with api.locks.setdefault(pid, threading.Lock()):
                api.sweep(1900)
            age.assert_not_called()
            self.call("/" + pid + "/history")
            api.sweep(1900)
            self.assertEqual(api.projects()[pid]["last_activity"], 1840)
            api.sweep(3639)
            age.assert_called_once()
            api.sweep(3640)
            remove.assert_not_called()
            self.assertTrue(api.projects()[pid]["idle_error"])
            api.sweep(3700)
            remove.assert_called_once()
            self.assertEqual(api.projects()[pid]["status"], "off")

    def test_api_key(self):
        p = self.call("", {"name": "legacy", "auth": "api-key"}, 201)
        proc = adapter("old", "test")
        with patch.object(api, "start"), patch.object(
            worker, "connect", return_value=proc
        ), patch.object(worker, "secret") as secret:
            self.call("/" + p["id"] + "/chat", {"prompt": "hello"})
            secret.assert_called_once_with("openai")
        self.assertEqual(
            json.loads(proc.stdin.getvalue().splitlines()[1])["params"]["methodId"],
            "api-key",
        )

    def test_antigravity(self):
        p = self.call("", {"name": "legacy", "auth": "gemini-api-key"}, 201)
        self.assertEqual(p["agent"], "antigravity")
        proc = adapter("old", "test")
        with patch.object(api, "start"), patch.object(
            worker, "connect", return_value=proc
        ), patch.object(worker, "secret") as secret:
            self.call("/" + p["id"] + "/chat", {"prompt": "hello"})
            secret.assert_called_once_with("gemini")
        self.assertEqual(
            json.loads(proc.stdin.getvalue().splitlines()[1])["params"]["methodId"],
            "gemini-api-key",
        )

    def test_integrity(self):
        with patch.object(storage, "session") as session:
            src = session.return_value.__enter__.return_value.open.return_value.__enter__.return_value
            src.read.side_effect = [b"wrong", b""]
            with self.assertRaises(ValueError):
                storage.restore(dict(path="x", state="invalid"))(io.BytesIO())

    def test_unrelated_server(self):
        with patch.object(
            worker, "cloud", return_value={"servers": [{"name": "foreign"}]}
        ) as cloud:
            with self.assertRaises(ValueError):
                worker.remove(dict(id="a", instance="b", vm=1))
            self.assertEqual(cloud.call_count, 1)
            self.assertEqual(cloud.call_args.args[0], "GET")

    def test_push_registration_and_delivery(self):
        self.call("/push", token="bad", code=401)
        self.assertEqual(self.call("/push"), {"count": 0})
        self.assertEqual(self.call("/push?token=dev-1"), {"count": 0, "registered": False})
        self.call("/push?token=../bad", code=400)
        for bad in ("", "http://push.example/x", "https://user:pw@push.example/x", "https://push.example/x#f"):
            self.call("/push", {"action": "register", "token": "dev-1", "endpoint": bad}, 400)
        self.call("/push", {"action": "register", "token": "bad token", "endpoint": "https://push.example/x"}, 400)
        self.call("/push", {"action": "test"}, 409)

        self.assertEqual(
            self.call("/push", {"action": "register", "token": "dev-1", "endpoint": "https://push.example/a"}),
            {"ok": True, "registered": True},
        )
        self.assertEqual(self.call("/push?token=dev-1"), {"count": 1, "registered": True})
        with patch.object(push, "post", return_value=200) as post:
            self.assertEqual(self.call("/push", {"action": "test", "token": "dev-1"}), {"ok": True, "sent": 1})
            endpoint, payload, ua = post.call_args.args
            self.assertEqual(endpoint, "https://push.example/a")
            self.assertEqual(payload["event"], "test")
            self.assertEqual(ua, "AI-Controller/" + api.VERSION)

        gone = urllib.error.HTTPError("https://push.example/a", 410, "Gone", {}, None)
        with patch.object(push, "post", side_effect=gone):
            self.call("/push", {"action": "test", "token": "dev-1"}, 502)
        self.assertEqual(self.call("/push?token=dev-1"), {"count": 0, "registered": False})

        self.call("/push", {"action": "register", "token": "dev-1", "endpoint": "https://push.example/b"})
        self.call("/push", {"action": "unregister", "token": "dev-1"})
        self.assertEqual(self.call("/push"), {"count": 0})

    def test_encrypted_push(self):
        import base64
        import os
        try:
            import http_ece
            from cryptography.hazmat.primitives.asymmetric import ec
            from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        except ImportError:
            self.skipTest("Install http-ece for the independent RFC 8291 check")

        key = ec.generate_private_key(ec.SECP256R1())
        public = key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
        auth = os.urandom(16)
        registration = dict(action="register", token="dev", endpoint="https://push.example/device")
        self.call("/push", registration | {"subscription": {}}, 400)
        registration["subscription"] = dict(public=base64.b64encode(public).decode(),
                                             auth=base64.b64encode(auth).decode())
        self.assertTrue(self.call("/push", registration)["webPush"])
        pid = self.call("", {"name": "Privates Projekt", "auth": "api-key"}, 201)["id"]
        api.event(api.projects()[pid], {"sessionUpdate": "agent_message_chunk",
                                       "content": {"type": "text", "text": "Antwort"}})
        self.assertTrue(api.touch(pid, "main"))
        ready = threading.Event()
        with patch.object(push, "post", side_effect=lambda *_: ready.set()) as post:
            api.notify_push("completed", pid, "main")
            self.assertTrue(ready.wait(5))
        packet = post.call_args.args[1]
        self.assertLessEqual(len(packet), 4096)
        self.assertNotIn(b"Privates Projekt", packet)
        data = json.loads(http_ece.decrypt(packet, private_key=key, auth_secret=auth, version="aes128gcm"))
        self.assertGreater(data["sentAt"], 0)
        self.assertEqual(data["project"]["id"], pid)
        chat, = data["project"]["chats"]
        self.assertEqual(chat["id"], "main")
        self.assertGreater(chat["lastSeq"], 0)
        self.assertEqual(chat["lastReplyPreview"], "Antwort")

    def test_push_triggers_on_attention_events(self):
        self.call("/push", {"action": "register", "token": "dev-1", "endpoint": "https://push.example/up"})
        p = self.call("", {"name": "GeheimesProjekt", "auth": "api-key"}, 201)
        pid = p["id"]

        events = []
        done = threading.Event()
        snapshots = []

        def fake_post(endpoint, payload, ua):
            events.append(payload)
            snapshots.append(self.call("")[0])
            done.set()
            return 200

        with patch.object(push, "post", side_effect=fake_post), \
                patch.object(api, "start"), \
                patch.object(worker, "secret", return_value="key"), \
                patch.object(worker, "connect", return_value=adapter("s1", "ok")):
            self.call("/" + pid + "/chat", {"prompt": "Geheimer Prompt"})
            self.assertTrue(done.wait(5))

        self.assertEqual([e["event"] for e in events], ["completed"])
        self.assertNotIn("GeheimesProjekt", json.dumps(events))
        self.assertNotIn("Geheimer Prompt", json.dumps(events))
        self.assertIsNone(snapshots[0]["chats"][0]["progress"])
        self.assertGreater(snapshots[0]["chats"][0]["completedAt"], 0)

        # Archived chats do not enter Aufmerksamkeit and must not push.
        events.clear()
        done.clear()
        self.call("/" + pid + "/archive", {"chatId": "main", "archived": True})
        with patch.object(push, "post", side_effect=fake_post), \
                patch.object(api, "start"), \
                patch.object(worker, "secret", return_value="key"), \
                patch.object(worker, "connect", return_value=adapter("s1", "ok")):
            self.call("/" + pid + "/chat", {"prompt": "archived"})
            self.assertFalse(done.wait(0.2))
        self.assertEqual(events, [])

        # Interactive question and Antigravity permission trigger question/permission pushes.
        self.call("/" + pid + "/archive", {"chatId": "main", "archived": False})
        for kind, expected_event in ((False, "question"), (True, "permission")):
            events.clear()
            done.clear()
            snapshots.clear()
            with api.admission:
                api.active[(pid, "main")] = dict(step="working", started=1.0)
            try:
                form = dict(
                    id="q-" + expected_event,
                    chatId="main",
                    permission=kind,
                    fields={"a": {"type": "string", "title": "Frage", "_meta": {"codex": {"isSecret": False}}}},
                )
                with patch.object(push, "post", side_effect=fake_post):
                    t = threading.Thread(target=api.wait_for_answer, args=(pid, "main", form, 5))
                    t.start()
                    self.assertTrue(done.wait(5))
                    self.assertEqual(events[0]["event"], expected_event)
                    self.assertEqual(snapshots[0]["chats"][0]["progress"]["question"]["id"], form["id"])
                    self.call("/" + pid + "/answer", {"id": form["id"], "chatId": "main", "action": "cancel"})
                    t.join(5)
            finally:
                with api.admission:
                    api.active.pop((pid, "main"), None)


class WorkerSandbox(unittest.TestCase):
    def test_existing_worker_profile(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / "agy").touch(mode=0o755)
            script = worker.AGY_SETUP.replace("/proc/sys/kernel/apparmor_restrict_unprivileged_userns", "./restricted")
            script = script.replace("/run/ai-agy-profile-loaded", "./loaded")
            script = script.replace("/etc/apparmor.d/ai-controller-agy", "./profile")
            script = script.replace("[ ! -x /usr/local/bin/agy ]", "[ ! -x ./agy ]")
            script = script.replace('apparmor_parser -r "$tmp"', 'echo load >> calls; cat "$tmp" > parsed')
            def setup(flag):
                (root / "restricted").write_text(flag)
                subprocess.run(["sh", "-ec", script], cwd=root, check=True)
            setup("0")
            self.assertFalse((root / "calls").exists())
            setup("1")
            setup("1")
            self.assertEqual((root / "calls").read_text(), "load\n")
            profile = (root / "profile").read_text()
            self.assertEqual(profile, (root / "parsed").read_text())
            self.assertIn("profile ai-controller-agy /usr/local/bin/agy flags=(unconfined)", profile)
            self.assertIn("  userns,", profile)

    def test_agy_nix_sandbox_settings_merge_and_edge_cases(self):
        import subprocess
        import sys
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            store = root / "nix-store"
            store.mkdir()
            system_target = store / "nixos-system"
            system_target.mkdir()
            current_system = root / "current-system"
            current_system.symlink_to(system_target)
            profiles = root / "profiles"
            profiles.mkdir()
            dangling = root / "dangling"
            dangling.symlink_to(root / "missing-target")
            missing = root / "missing"

            def run_merge(settings_path, *candidate_paths):
                subprocess.run(
                    [
                        sys.executable,
                        "-I",
                        "-c",
                        worker.AGY_SANDBOX_SETTINGS,
                        str(settings_path),
                        "",
                        "",
                        *map(str, candidate_paths),
                    ],
                    check=True,
                )

            # Non-Nix host: no candidate paths exist -> do not create settings.json.
            ubuntu_settings = root / "ubuntu/.gemini/antigravity-cli/settings.json"
            run_merge(ubuntu_settings, missing, dangling)
            self.assertFalse(ubuntu_settings.exists())

            # Fresh NixOS chat profile: creates 0600 settings.json with existing paths only.
            fresh = root / "fresh/.gemini/antigravity-cli/settings.json"
            run_merge(fresh, store, current_system, profiles, missing, dangling)
            self.assertEqual(fresh.stat().st_mode & 0o777, 0o600)
            self.assertEqual(
                json.loads(fresh.read_text(encoding="utf-8")),
                {
                    "permissions": {
                        "allow": [
                            f"read_file({store})",
                            f"read_file({current_system})",
                            f"read_file({profiles})",
                        ]
                    }
                },
            )

            # Preserves existing settings and permission rules, and is idempotent.
            existing = root / "existing/.gemini/antigravity-cli/settings.json"
            existing.parent.mkdir(parents=True)
            existing.write_text(
                json.dumps(
                    {
                        "agentMode": "auto",
                        "permissions": {
                            "allow": ["command(git diff)", f"read_file({store})"],
                            "deny": ["command(sudo)"],
                        },
                    }
                ),
                encoding="utf-8",
            )
            run_merge(existing, store, current_system)
            run_merge(existing, store, current_system)
            parsed = json.loads(existing.read_text(encoding="utf-8"))
            self.assertEqual(parsed["agentMode"], "auto")
            self.assertEqual(parsed["permissions"]["deny"], ["command(sudo)"])
            self.assertEqual(
                parsed["permissions"]["allow"],
                ["command(git diff)", f"read_file({store})", f"read_file({current_system})"],
            )

            # Malformed JSON or non-standard permissions shape is left untouched without failing.
            malformed = root / "malformed/settings.json"
            malformed.parent.mkdir(parents=True)
            malformed.write_text("{not valid json", encoding="utf-8")
            run_merge(malformed, store)
            self.assertEqual(malformed.read_text(encoding="utf-8"), "{not valid json")

            for name, content in [
                ("bad-perms", '{"permissions": "invalid"}'),
                ("bad-allow", '{"permissions": {"allow": "invalid"}}'),
            ]:
                bad = root / name / "settings.json"
                bad.parent.mkdir(parents=True)
                bad.write_text(content, encoding="utf-8")
                run_merge(bad, store)
                self.assertEqual(bad.read_text(encoding="utf-8"), content)

            # Symlinked settings.json is never overwritten.
            target_file = root / "real-settings.json"
            target_file.write_text("{}", encoding="utf-8")
            symlinked = root / "symlinked/settings.json"
            symlinked.parent.mkdir(parents=True)
            symlinked.symlink_to(target_file)
            run_merge(symlinked, store)
            self.assertEqual(target_file.read_text(encoding="utf-8"), "{}")

    def test_agy_worktree_git_dirs_and_security_boundaries(self):
        import subprocess
        import sys
        with tempfile.TemporaryDirectory() as work:
            root = Path(work).resolve()
            ws = root / "workspace"
            ws.mkdir()
            demo = ws / "demo"
            demo.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=demo, check=True)
            (demo / "f.txt").write_text("hi", encoding="utf-8")
            subprocess.run(["git", "add", "f.txt"], cwd=demo, check=True)
            subprocess.run(
                ["git", "-c", "user.name=test", "-c", "user.email=t@example.org", "commit", "-qm", "init"],
                cwd=demo,
                check=True,
            )
            # Prepare worktree chat 'aaa' and empty chat 'bbb' via worker.PREPARE.
            subprocess.run([sys.executable, "-I", "-c", worker.PREPARE, "aaa"], cwd=root, check=True)
            subprocess.run(
                [sys.executable, "-I", "-c", worker.PREPARE, "bbb", json.dumps([{}, "empty"])],
                cwd=root,
                check=True,
            )
            missing_nix = root / "no-nix"

            def run_for(settings_path, cwd_path):
                subprocess.run(
                    [
                        sys.executable,
                        "-I",
                        "-c",
                        worker.AGY_SANDBOX_SETTINGS,
                        str(settings_path),
                        str(cwd_path),
                        str(ws),
                        str(missing_nix),
                    ],
                    check=True,
                )

            # Main chat needs no extra .git rules.
            main_settings = root / "s-main.json"
            run_for(main_settings, ws)
            self.assertFalse(main_settings.exists())

            # Empty chat has its own .git dir inside cwd -> no extra rules.
            empty_settings = root / "s-empty.json"
            run_for(empty_settings, root / "worktrees/bbb")
            self.assertFalse(empty_settings.exists())

            # Worktree chat gets write_file(...) for top-level and nested common .git dirs only.
            wt = root / "worktrees/aaa"
            wt_settings = root / "s-wt.json"
            run_for(wt_settings, wt)
            self.assertEqual(
                json.loads(wt_settings.read_text(encoding="utf-8")),
                {
                    "permissions": {
                        "allow": [
                            f"write_file({ws / '.git'})",
                            f"write_file({demo / '.git'})",
                        ]
                    }
                },
            )

            # Relative gitdir pointers also resolve cleanly to a valid workspace repo.
            demo2 = ws / "demo2"
            demo2.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=demo2, check=True)
            subprocess.run(
                ["git", "-c", "user.name=test", "-c", "user.email=t@example.org", "commit", "--allow-empty", "-qm", "init"],
                cwd=demo2,
                check=True,
            )
            rel_wt = wt / "rel-demo2"
            subprocess.run(["git", "-C", str(demo2), "worktree", "add", "--no-track", "-b", "chat/aaa", str(rel_wt)], check=True)
            rel_wt_name = (rel_wt / ".git").read_text(encoding="utf-8").strip().split("/")[-1]
            (rel_wt / ".git").write_text(
                f"gitdir: ../../../workspace/demo2/.git/worktrees/{rel_wt_name}\n",
                encoding="utf-8",
            )
            # Malicious or out-of-bounds .git pointers must be ignored.
            outside = root / "secrets"
            outside.mkdir()
            outside_git = root / "other/.git"
            outside_git.mkdir(parents=True)
            (ws / "symlinked-repo").symlink_to(root / "other")
            for name, content in [
                ("evil-secrets", f"gitdir: {outside}\n"),
                ("evil-outside-git", f"gitdir: {outside_git}\n"),
                ("evil-symlinked-ws-repo", f"gitdir: {ws / 'symlinked-repo' / '.git'}\n"),
                ("evil-objects", f"gitdir: {demo / '.git' / 'objects'}\n"),
            ]:
                d = wt / name
                d.mkdir()
                (d / ".git").write_text(content, encoding="utf-8")
            sym_dir = wt / "evil-symlink"
            sym_dir.mkdir()
            (sym_dir / ".git").symlink_to(wt / "demo/.git")

            wt_settings2 = root / "s-wt2.json"
            run_for(wt_settings2, wt)
            self.assertEqual(
                json.loads(wt_settings2.read_text(encoding="utf-8")),
                {
                    "permissions": {
                        "allow": [
                            f"write_file({ws / '.git'})",
                            f"write_file({demo / '.git'})",
                            f"write_file({demo2 / '.git'})",
                        ]
                    }
                },
            )

    def test_connect_configures_agy_nix_settings_for_both_auth_modes(self):
        import shlex
        import subprocess
        import sys
        with tempfile.TemporaryDirectory() as work:
            root = Path(work).resolve()
            ws = root / "workspace"
            ws.mkdir()
            subprocess.run([sys.executable, "-I", "-c", worker.PREPARE, "abc"], cwd=root, check=True)
            wt = root / "worktrees/abc"
            fake_nix = root / "nix-store"
            fake_nix.mkdir()
            for auth, access, stdin_payload in [
                ("google", "unified dGVzdC1vbmx5", "unified dGVzdC1vbmx5\nrpc\n"),
                ("gemini-api-key", None, "fake-gemini-key\nrpc\n"),
            ]:
                with patch.object(worker, "ssh", side_effect=lambda p, cmd: cmd), \
                        patch.object(worker, "secret", return_value="fake-gemini-key"), \
                        patch.object(subprocess, "run"), \
                        patch.object(subprocess, "Popen") as start:
                    worker.connect({"auth": auth}, access, "abc")
                    script = shlex.split(start.call_args.args[0])[-1]
                    data = start.return_value.stdin.write.call_args.args[0]
                self.assertEqual(data + "rpc\n", stdin_payload)
                chat_root = root / f"profiles-{auth}"
                test_script = script.replace("/home/runner/.agy-chats", str(chat_root))
                test_script = test_script.replace(
                    '"$dir/settings.json" "$PWD" /home/runner/workspace',
                    f'"$dir/settings.json" {shlex.quote(str(wt))} {shlex.quote(str(ws))} {shlex.quote(str(fake_nix))}',
                )
                test_script = test_script.replace("/usr/local/bin/agy acp", """
                    read -r line
                    test "$line" = rpc
                """)
                subprocess.run(["/bin/sh", "-c", test_script], input=stdin_payload, text=True, check=True)
                settings_file = chat_root / "abc/.gemini/antigravity-cli/settings.json"
                self.assertTrue(settings_file.is_file())
                self.assertEqual(
                    json.loads(settings_file.read_text(encoding="utf-8")),
                    {
                        "permissions": {
                            "allow": [
                                f"read_file({fake_nix})",
                                f"write_file({ws / '.git'})",
                            ]
                        }
                    },
                )

            # On Ubuntu main chat (no /nix/store, cwd == workspace), settings.json is not created.
            missing_nix = root / "no-nix-store"
            ubuntu_root = root / "profiles-ubuntu"
            ubuntu_script = script.replace("/home/runner/.agy-chats", str(ubuntu_root))
            ubuntu_script = ubuntu_script.replace(
                '"$dir/settings.json" "$PWD" /home/runner/workspace',
                f'"$dir/settings.json" {shlex.quote(str(ws))} {shlex.quote(str(ws))} {shlex.quote(str(missing_nix))}',
            )
            ubuntu_script = ubuntu_script.replace("/usr/local/bin/agy acp", """
                read -r line
                test "$line" = rpc
            """)
            subprocess.run(["/bin/sh", "-c", ubuntu_script], input="fake-gemini-key\nrpc\n", text=True, check=True)
            self.assertFalse((ubuntu_root / "abc/.gemini/antigravity-cli/settings.json").exists())


class WorkerKey(unittest.TestCase):
    def test_create_registers_and_reuses_controller_key(self):
        with tempfile.TemporaryDirectory() as work, patch.object(
            worker, "SSH_KEY", Path(work) / "worker"
        ):
            public = "ssh-ed25519 test-public-key"
            worker.SSH_KEY.with_suffix(".pub").write_text(public + " local-comment")
            keys = []

            def cloud(method, path, body=None, *, resource="servers"):
                if resource == "ssh_keys":
                    if method == "GET":
                        return {"ssh_keys": keys}
                    self.assertEqual(body["public_key"], public)
                    keys.append(dict(body, id=12))
                    return {"ssh_key": keys[0]}
                self.assertEqual(body["ssh_keys"], [12])
                return {"server": {"id": 123}}

            with patch.object(worker, "cloud", side_effect=cloud):
                for instance in ("first", "second"):
                    worker.create(dict(id="test", instance=instance))
                self.assertEqual(len(keys), 1)
                keys[0]["public_key"] = "ssh-ed25519 wrong"
                with self.assertRaises(ValueError):
                    worker.create(dict(id="test", instance="third"))

class DictationTests(unittest.TestCase):
    @patch("api.http.client.HTTPSConnection")
    @patch("account.access")
    def test_chatgpt_dictation(self, access, https):
        access.return_value = json.dumps({"tokens": {"access_token": "test", "account_id": "id"}})
        response = https.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"text":"Hallo"}'
        self.assertEqual(api.transcribe("AAA="), {"text": "Hallo"})
        method, route, payload, headers = https.return_value.request.call_args.args
        self.assertEqual((method, route), ("POST", "/backend-api/transcribe"))
        self.assertIn(b"RIFF", payload)
        self.assertEqual(headers["Authorization"], "Bearer test")
        response.status = 403
        with self.assertRaises(api.AgentError):
            api.transcribe("AAA=")

    def test_invalid_audio(self):
        for value in (None, "", "!!!", "AA=="):
            with self.assertRaises(ValueError):
                api.transcribe(value)


class LimitsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for key, value in dict(
            STATE=Path(tmp.name), SSH_KEY=Path(tmp.name) / "worker"
        ).items():
            self.enterContext(patch.object(worker, key, value))
        self.enterContext(patch.object(storage, "BOX", "test@host"))
        api.init()
        self.addCleanup(api.db.close)
        self.addCleanup(api.lock_file.close)
        server = api.ThreadingHTTPServer(("127.0.0.1", 0), api.Handler)
        self.url = "http://127.0.0.1:%s/projects" % server.server_port
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def call(self, path="", body=None, code=200, token=None):
        req = urllib.request.Request(
            self.url + path,
            json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": "Bearer " + (token or api.token)},
        )
        try:
            resp = urllib.request.urlopen(req, timeout=5)
        except urllib.error.HTTPError as e:
            resp = e
        with resp:
            obj = json.load(resp)
            self.assertEqual(resp.code, code, obj)
            return obj

    def test_parse_codex_limits(self):
        parsed = account.parse_limits(
            {
                "rateLimits": {
                    "limitId": "codex",
                    "planType": "plus",
                    "primary": {
                        "usedPercent": 42,
                        "windowDurationMins": 300,
                        "resetsAt": 1766402000,
                    },
                    "secondary": {
                        "usedPercent": 15,
                        "windowDurationMins": 10080,
                        "resetsAt": 1766900000,
                    },
                },
                "rateLimitsByLimitId": {
                    "codex": {
                        "limitId": "codex",
                        "planType": "plus",
                        "primary": {
                            "usedPercent": 42,
                            "windowDurationMins": 300,
                            "resetsAt": 1766402000,
                        },
                        "secondary": {
                            "usedPercent": 15,
                            "windowDurationMins": 10080,
                            "resetsAt": 1766900000,
                        },
                    },
                    "codex_spark": {
                        "limitId": "codex_spark",
                        "limitName": "Spark",
                        "primary": {
                            "usedPercent": 5,
                            "windowDurationMins": 300,
                            "resetsAt": 1766403000,
                        },
                    },
                },
            }
        )
        self.assertEqual(parsed["state"], "connected")
        self.assertEqual(parsed["plan"], "Plus")
        self.assertEqual([g["name"] for g in parsed["groups"]], ["Codex", "Spark"])
        self.assertEqual(
            [(w["label"], w["usedPercent"], w["resetsAt"]) for w in parsed["groups"][0]["windows"]],
            [
                ("5-Stunden-Fenster", 42, 1766402000),
                ("Wochenfenster", 15, 1766900000),
            ],
        )

    def test_parse_antigravity_limits(self):
        parsed = agy_login.parse_limits(
            {
                "status": "success",
                "command": {
                    "name": "usage",
                    "data": {
                        "description": "Personal plan",
                        "groups": [
                            {
                                "name": "Gemini",
                                "buckets": [
                                    {
                                        "id": "gemini-5h",
                                        "name": "5-hour",
                                        "window": "5 hours",
                                        "remaining_fraction": 0.72,
                                        "reset_time": "2026-12-22T12:00:00Z",
                                    },
                                    {
                                        "id": "gemini-weekly",
                                        "name": "Weekly",
                                        "window": "7 days",
                                        "remaining_fraction": 0.0,
                                        "reset_time": "2026-12-25T00:00:00Z",
                                    },
                                    {
                                        "id": "unused",
                                        "name": "Bonus",
                                        "window": "5 hours",
                                        "remaining_fraction": 1.0,
                                        "reset_time": "1970-01-01T00:00:00Z",
                                    },
                                ],
                            }
                        ],
                    },
                },
            }
        )
        self.assertEqual(parsed["state"], "connected")
        self.assertEqual(parsed["description"], "Personal plan")
        windows = parsed["groups"][0]["windows"]
        self.assertEqual(windows[0]["label"], "5-Stunden-Fenster")
        self.assertEqual(windows[0]["usedPercent"], 28)
        self.assertGreater(windows[0]["resetsAt"], 0)
        self.assertEqual(windows[1]["label"], "Wochenfenster")
        self.assertEqual(windows[1]["usedPercent"], 100)
        self.assertEqual(windows[2]["label"], "Bonus · 5-Stunden-Fenster")
        self.assertEqual(windows[2]["usedPercent"], 0)
        self.assertIsNone(windows[2]["resetsAt"])

    def test_quota_history_imports_recent_weekly_changes_once(self):
        stamp = int(api.time.time()) - 3600
        with api.db_lock, api.db:
            api.db.execute("DELETE FROM controller_meta WHERE key='quota_history_v1'")
            api.db.executemany(
                "INSERT INTO usage_limit_samples(provider,pool,group_name,sampled_at,used_percent) "
                "VALUES('chatgpt','default','Codex',?,55)", [(stamp,), (stamp-181*86400,)]
            )
            api._migrate_quota_history_locked()
            self.assertEqual(api.db.execute("SELECT COUNT(*) FROM quota_history").fetchone()[0], 1)
            api.db.execute("DELETE FROM quota_history")
            api._migrate_quota_history_locked()
            self.assertEqual(api.db.execute("SELECT COUNT(*) FROM quota_history").fetchone()[0], 0)

    def test_quota_history(self):
        path = "/limits/history"
        self.call(path, token="wrong", code=401)
        self.call(path + "?days=2", code=400)
        self.call(path + "?window=60", code=400)
        now = int(api.time.time())
        payload = {"antigravity": {"state": "connected", "groups": [{
            "name": "Gemini", "windows": [
                {"label": "Wochenfenster", "usedPercentExact": 23.75, "resetsAt": now+86400},
                {"label": "5-Stunden-Fenster", "usedPercent": 33, "resetsAt": now+3600},
                {"windowMins": 300, "usedPercent": 98, "disabled": True},
                {"label": "Monatsfenster", "usedPercent": 42},
            ]
        }]}}
        for t in (now-181*86400, now-2*86400, now-900, now-30):
            api._persist_limits(dict(payload, fetchedAt=t), sampled_at=t)
        api._persist_limits({"antigravity": {"state": "error"}, "fetchedAt": now})
        combined = self.call(path + "?window=all&days=1")["series"]
        self.assertEqual([s["window"] for s in combined], [300, 10080, 43200])
        self.assertEqual(combined[-1]["points"][-1], [now-30, 42, None])
        weekly = self.call(path)["series"][0]
        self.assertEqual(weekly["provider"], "google")
        self.assertEqual(weekly["name"], "Gemini")
        self.assertEqual(len(weekly["points"]), 3)
        self.assertEqual(weekly["points"][-1], [now-30, 23.75, now+86400])
        short = self.call(path + "?window=300&days=1")["series"][0]
        self.assertEqual(short["points"], [[now-900, 33, now+3600], [now-30, 33, now+3600]])
        self.assertEqual(len(self.call(path + "?days=180")["series"][0]["points"]), 3)
        api.invalidate_limits(provider="google")
        self.assertEqual(self.call(path)["series"], [])
        self.assertEqual(self.call(path+"?window=300")["series"], [])

    def test_limits_monitor_and_stale_reads(self):
        with patch.object(api, "read_limits") as read, patch.object(
            api.time, "sleep", side_effect=StopIteration
        ) as sleep:
            with self.assertRaises(StopIteration):
                api.limits_monitor()
            read.assert_called_once_with(refresh=True)
            sleep.assert_called_once_with(900)

        with patch.object(account, "limits", return_value={"state": "connected"}), patch.object(
            agy_login, "limits", return_value={"state": "disconnected"}
        ), patch.object(api.vibe_login, "limits", return_value={"state": "disconnected"}):
            with patch.object(api.time, "time", return_value=1000):
                first = api.read_limits()
            api.invalidate_weekly_spend_cache()
            with patch.object(api, "limits_lock", None):
                self.assertEqual(api.read_limits(), first)
            with patch.object(account, "limits", return_value={"state": "error"}):
                self.assertEqual(api.read_limits(refresh=True), first)
                self.assertEqual(api._load_persisted_limits()["fetchedAt"], 1000)
            fresh = api.read_limits(refresh=True)
            self.assertGreater(fresh["fetchedAt"], 1000)
            api.invalidate_limits(clear_persisted=False)
            api.restore_limits_cache()
            self.assertEqual(api.limits_cache, fresh)
            api.invalidate_limits(provider="chatgpt")
            api.restore_limits_cache()
            self.assertIsNone(api.limits_cache)
            self.assertNotIn("chatgpt", api.last_known_limits)

    def test_limits_endpoint_caching_and_refresh(self):
        self.call("/limits", token="wrong", code=401)
        # Disconnected accounts require no subprocesses.
        initial = self.call("/limits")
        self.assertEqual(initial["chatgpt"]["state"], "disconnected")
        self.assertEqual(initial["antigravity"]["state"], "disconnected")

        codex_reply = {
            "rateLimits": {
                "limitId": "codex",
                "planType": "pro",
                "primary": {"usedPercent": 30, "windowDurationMins": 300, "resetsAt": 1766402000},
                "secondary": {"usedPercent": 10, "windowDurationMins": 10080, "resetsAt": 1766900000},
            }
        }
        agy_stdout = json.dumps(
            {
                "status": "success",
                "command": {
                    "name": "usage",
                    "data": {
                        "groups": [
                            {
                                "name": "Gemini",
                                "buckets": [
                                    {
                                        "name": "5-hour",
                                        "remaining_fraction": 0.65,
                                        "reset_time": "2026-12-22T12:00:00Z",
                                    },
                                    {
                                        "name": "Weekly",
                                        "remaining_fraction": 0.9,
                                        "reset_time": "2026-12-25T00:00:00Z",
                                    },
                                ],
                            }
                        ]
                    },
                },
            }
        )
        account.home().mkdir()
        (account.home() / "auth.json").write_text(
            json.dumps({"auth_mode": "chatgpt", "tokens": {"access_token": "tok", "account_id": "acc"}})
        )
        token_file = agy_login.credentials()[0]
        token_file.parent.mkdir(parents=True)
        token_file.write_text("oauth")
        api.invalidate_limits()

        with patch.object(account, "server"), patch.object(
            account, "rpc", return_value=codex_reply
        ) as codex_rpc, patch.object(
            agy_login.subprocess,
            "run",
            return_value=Mock(returncode=0, stdout=agy_stdout, stderr=""),
        ) as agy_run:
            first = self.call("/limits")
            second = self.call("/limits")
            self.assertEqual(codex_rpc.call_count, 1)
            self.assertEqual(agy_run.call_count, 1)
            self.assertEqual(first, second)
            self.assertEqual(first["chatgpt"]["groups"][0]["windows"][0]["usedPercent"], 30)
            self.assertEqual(first["antigravity"]["groups"][0]["windows"][0]["usedPercent"], 35)
            self.assertEqual(first["antigravity"]["groups"][0]["windows"][1]["usedPercent"], 10)
            self.call("/limits?refresh=1")
            self.assertEqual(codex_rpc.call_count, 2)
            self.assertEqual(agy_run.call_count, 2)

    def test_limits_errors_are_redacted_and_retried_on_refresh(self):
        account.home().mkdir()
        (account.home() / "auth.json").write_text(
            json.dumps({"auth_mode": "chatgpt", "tokens": {"access_token": "secret-tok", "account_id": "acc"}})
        )
        token_file = agy_login.credentials()[0]
        token_file.parent.mkdir(parents=True)
        token_file.write_text("secret-oauth")
        api.invalidate_limits()

        with patch.object(account, "server", side_effect=RuntimeError("secret-tok leaked")), patch.object(
            agy_login.subprocess,
            "run",
            return_value=Mock(returncode=1, stdout="", stderr="secret-oauth leaked"),
        ) as agy_run:
            res = self.call("/limits")
            self.assertEqual(res["chatgpt"]["state"], "error")
            self.assertEqual(res["antigravity"]["state"], "error")
            self.assertNotIn("secret", json.dumps(res))
            self.call("/limits")
            self.assertEqual(agy_run.call_count, 1)
            self.call("/limits?refresh=1")
            self.assertEqual(agy_run.call_count, 2)

    def test_agy_login_models_acp(self):
        with self.assertRaises(account.LoginRequired):
            agy_login.models("google")

        legacy, unified, marker = agy_login.credentials()
        unified.parent.mkdir(parents=True)
        unified.write_bytes(b"unified-secret")
        marker.touch()

        captured = {}

        def fake_popen(cmd, cwd, env, **kwargs):
            captured["cmd"] = cmd
            captured["home"] = env["HOME"]
            captured["has_unified"] = (
                Path(env["HOME"]) / ".gemini" / "antigravity-cli" / "antigravity-oauth-token-unified"
            ).read_bytes()
            captured["has_marker"] = (
                Path(env["HOME"]) / ".gemini" / "antigravity-cli" / "antigravity-oauth-token-unified-session"
            ).is_file()
            proc = Mock()
            proc.stdin = io.StringIO()
            proc.stdin.close = lambda: None
            proc.wait = lambda timeout=None: 0
            proc.stdout = io.StringIO(
                "".join(
                    json.dumps(msg) + "\n"
                    for msg in [
                        {"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": 1}},
                        {"jsonrpc": "2.0", "method": "session/update", "params": {}},
                        {
                            "jsonrpc": "2.0",
                            "id": 3,
                            "result": {
                                "sessionId": "s1",
                                "configOptions": [
                                    {
                                        "id": "model",
                                        "currentValue": "gemini-4-hydrogen",
                                        "options": [
                                            {"value": "gemini-4-hydrogen"},
                                            {"value": "gemini-4-neon"},
                                            {"value": "broken-model"},
                                        ],
                                    },
                                    {
                                        "id": "thought_level",
                                        "currentValue": "low",
                                        "options": [{"value": "low"}, {"value": "medium"}],
                                    },
                                ],
                            },
                        },
                        {
                            "jsonrpc": "2.0",
                            "id": 4,
                            "result": {
                                "configOptions": [
                                    {
                                        "id": "thought_level",
                                        "currentValue": "high",
                                        "options": [
                                            {"value": "low"},
                                            {"value": "high"},
                                            {"value": "xhigh"},
                                        ],
                                    }
                                ]
                            },
                        },
                        {"jsonrpc": "2.0", "id": 5, "error": {"code": -32001, "message": "unavailable"}},
                    ]
                )
            )
            captured["proc"] = proc
            return proc

        with patch.object(agy_login.subprocess, "Popen", side_effect=fake_popen):
            catalog = agy_login.models("google")

        self.assertEqual(
            catalog,
            {
                "gemini-4-hydrogen": ["low", "medium"],
                "gemini-4-neon": ["low", "high", "xhigh"],
                "broken-model": [],
            },
        )
        self.assertEqual(captured["cmd"], ["agy", "acp", "--disable-telemetry"])
        self.assertEqual(captured["has_unified"], b"unified-secret")
        self.assertTrue(captured["has_marker"])
        self.assertNotEqual(captured["home"], str(agy_login.home()))
        self.assertFalse(Path(captured["home"]).exists())
        sent = [json.loads(line) for line in captured["proc"].stdin.getvalue().splitlines()]
        self.assertEqual([m["method"] for m in sent], [
            "initialize",
            "session/new",
            "session/set_config_option",
            "session/set_config_option",
        ])

        # Verify gemini-api-key authenticates via GEMINI_API_KEY and authenticate RPC.
        api_captured = {}

        def fake_api_popen(cmd, cwd, env, **kwargs):
            api_captured["gemini_key"] = env.get("GEMINI_API_KEY")
            proc = Mock()
            proc.stdin = io.StringIO()
            proc.stdin.close = lambda: None
            proc.wait = lambda timeout=None: 0
            proc.stdout = io.StringIO(
                "".join(
                    json.dumps(msg) + "\n"
                    for msg in [
                        {"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": 1}},
                        {"jsonrpc": "2.0", "id": 2, "result": {}},
                        {
                            "jsonrpc": "2.0",
                            "id": 3,
                            "result": {
                                "sessionId": "s2",
                                "configOptions": [
                                    {
                                        "id": "model",
                                        "currentValue": "gemini-4-carbon",
                                        "options": [{"value": "gemini-4-carbon"}],
                                    },
                                    {
                                        "id": "thought_level",
                                        "currentValue": "medium",
                                        "options": [{"value": "low"}, {"value": "medium"}],
                                    },
                                ],
                            },
                        },
                    ]
                )
            )
            api_captured["proc"] = proc
            return proc

        with patch.object(worker, "secret", return_value="gem-secret"), patch.object(
            agy_login.subprocess, "Popen", side_effect=fake_api_popen
        ):
            self.assertEqual(
                agy_login.models("gemini-api-key"),
                {"gemini-4-carbon": ["low", "medium"]},
            )
        self.assertEqual(api_captured["gemini_key"], "gem-secret")
        api_sent = [json.loads(line) for line in api_captured["proc"].stdin.getvalue().splitlines()]
        self.assertEqual([m["method"] for m in api_sent], ["initialize", "authenticate", "session/new"])
        self.assertEqual(api_sent[1]["params"], {"methodId": "gemini-api-key"})

    def test_antigravity_model_options_and_new_chat_catalog(self):
        self.call("/model-options?auth=bogus", code=400)
        self.call("/models?auth=bogus", code=400)
        # Disconnected Google account returns empty catalog without spawning agy.
        with patch.object(agy_login, "models") as discover:
            self.assertEqual(self.call("/model-options?auth=google"), {})
            discover.assert_not_called()

        token_file = agy_login.credentials()[0]
        token_file.parent.mkdir(parents=True)
        token_file.write_text("oauth")

        live_catalog = {
            "gemini-4-neon": ["low", "high", "xhigh"],
            "gemini-4-hydrogen": ["low", "medium"],
        }
        with patch.object(agy_login, "models", return_value=live_catalog) as discover:
            self.assertEqual(self.call("/model-options?auth=google"), live_catalog)
            self.assertEqual(self.call("/models?auth=google"), ["gemini-4-neon", "gemini-4-hydrogen"])
            self.assertEqual(discover.call_count, 1)
            self.call("/model-options?auth=google&refresh=1")
            self.assertEqual(discover.call_count, 2)

        # New Antigravity project and new Antigravity chat immediately inherit cached models/efforts.
        proj = self.call("", {"name": "agy-proj", "auth": "google"}, 201)
        self.assertEqual(proj["models"], ["gemini-4-neon", "gemini-4-hydrogen"])
        self.assertEqual(proj["efforts"], live_catalog)
        new_chat = self.call(f"/{proj['id']}/chats", {"auth": "google"}, 201)
        self.assertEqual(new_chat["models"], ["gemini-4-neon", "gemini-4-hydrogen"])
        self.assertEqual(new_chat["efforts"], live_catalog)

        # Codex chats do not inherit Antigravity models.
        codex_chat = self.call(f"/{proj['id']}/chats", {"auth": "chatgpt"}, 201)
        self.assertEqual(codex_chat["models"], [])
        self.assertEqual(codex_chat["efforts"], {})

        # Logging out Google invalidates the Antigravity model cache.
        self.call("/google", {"action": "logout"})
        self.assertEqual(self.call("/model-options?auth=google"), {})

        # Observed models from an earlier Antigravity chat serve as fallback if live discovery fails.
        proc = adapter("test", "done")
        rows = list(map(json.loads, proc.stdout))
        rows[3]["result"]["configOptions"] = [
            dict(
                id="model",
                currentValue="gemini-4-neon",
                options=[dict(value="gemini-4-neon"), dict(value="gemini-4-carbon")],
            ),
            dict(id="thought_level", currentValue="high", options=[dict(value="low"), dict(value="high")]),
        ]
        proc.stdout = io.StringIO("".join(json.dumps(r) + "\n" for r in rows))
        with patch.object(api, "start"), patch.object(agy_login, "access", return_value="token"), patch.object(
            worker, "connect", return_value=proc
        ):
            self.call(f"/{proj['id']}/chat", dict(prompt="hi"))

        token_file.parent.mkdir(parents=True, exist_ok=True)
        token_file.write_text("oauth")
        with patch.object(agy_login, "models", side_effect=RuntimeError("secret-token boom")):
            fallback = self.call("/model-options?auth=google")
        self.assertEqual(fallback, {"gemini-4-neon": ["low", "high"], "gemini-4-carbon": []})
        later_chat = self.call(f"/{proj['id']}/chats", {"auth": "google"}, 201)
        self.assertEqual(later_chat["models"], ["gemini-4-neon", "gemini-4-carbon"])
        self.assertEqual(later_chat["efforts"], {"gemini-4-neon": ["low", "high"]})


class ImageTests(unittest.TestCase):
    PNG = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
        b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for key, value in dict(
            STATE=Path(tmp.name), SSH_KEY=Path(tmp.name) / "worker"
        ).items():
            self.enterContext(patch.object(worker, key, value))
        self.enterContext(patch.object(storage, "BOX", "test@host"))
        api.init()
        self.addCleanup(api.db.close)
        self.addCleanup(api.lock_file.close)
        server = api.ThreadingHTTPServer(("127.0.0.1", 0), api.Handler)
        self.url = "http://127.0.0.1:%s/projects" % server.server_port
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def raw_call(self, path="", data=None, headers=None, code=200):
        hdrs = {"Authorization": "Bearer " + api.token}
        if headers:
            hdrs.update(headers)
        req = urllib.request.Request(self.url + path, data, headers=hdrs)
        try:
            resp = urllib.request.urlopen(req, timeout=5)
        except urllib.error.HTTPError as e:
            resp = e
        with resp:
            body = resp.read()
            self.assertEqual(resp.code, code, body)
            return resp.headers, body

    def json_call(self, path="", body=None, code=200):
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/json"} if data is not None else None
        _, raw = self.raw_call(path, data, headers, code)
        return json.loads(raw)

    def test_upload_download_and_chat_blocks(self):
        import base64

        p1 = self.json_call("", {"name": "demo"}, 201)["id"]
        p2 = self.json_call("", {"name": "other"}, 201)["id"]

        # Binary upload
        _, raw = self.raw_call(
            f"/{p1}/images",
            self.PNG,
            {"Content-Type": "image/png", "X-Image-Name": "screen%201.png"},
            201,
        )
        img1 = json.loads(raw)
        self.assertEqual(img1["name"], "screen 1.png")
        self.assertEqual(img1["mimeType"], "image/png")
        self.assertEqual(img1["size"], len(self.PNG))

        # JSON base64 upload
        img2 = self.json_call(
            f"/{p1}/images",
            {"name": "../foto.jpg", "data": base64.b64encode(self.JPEG).decode()},
            201,
        )
        self.assertEqual(img2["name"], "foto.jpg")
        self.assertEqual(img2["mimeType"], "image/jpeg")

        # Reject non-image bytes
        self.raw_call(f"/{p1}/images", b"not an image at all", {"Content-Type": "image/png"}, 400)

        # Download & project isolation
        headers, downloaded = self.raw_call(f"/{p1}/images/{img1['id']}")
        self.assertEqual(downloaded, self.PNG)
        self.assertEqual(headers["Content-Type"], "image/png")
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.raw_call(f"/{p2}/images/{img1['id']}", code=404)
        self.raw_call(f"/{p1}/images/../../etc/passwd", code=404)

        # Empty prompt without images rejected, cross-project image rejected
        self.json_call(f"/{p1}/chat", {"prompt": "  "}, 400)
        self.json_call(f"/{p2}/chat", {"prompt": "hi", "images": [img1["id"]]}, 400)

        # Send text + image and image-only prompts
        proc1 = adapter("s1", "ok1")
        proc2 = adapter("s1", "ok2")
        with patch.object(api, "start"), patch.object(account, "access", return_value="tok"), \
                patch.object(worker, "connect", side_effect=[proc1, proc2]):
            self.json_call(f"/{p1}/chat", {"prompt": "Was ist das?", "images": [img1["id"]]})
            self.json_call(f"/{p1}/chat", {"prompt": "", "images": [img2["id"]]})

        calls1 = [json.loads(line) for line in proc1.stdin.getvalue().splitlines()]
        prompt1 = next(c["params"]["prompt"] for c in calls1 if c.get("method") == "session/prompt")
        self.assertEqual(prompt1[0], {"type": "text", "text": "Was ist das?"})
        self.assertEqual(prompt1[1]["type"], "image")
        self.assertEqual(prompt1[1]["mimeType"], "image/png")
        self.assertEqual(base64.b64decode(prompt1[1]["data"]), self.PNG)

        calls2 = [json.loads(line) for line in proc2.stdin.getvalue().splitlines()]
        prompt2 = next(c["params"]["prompt"] for c in calls2 if c.get("method") == "session/prompt")
        self.assertEqual(len(prompt2), 2)
        self.assertIn("![Beschreibung](bilder/plot.png)", prompt2[1]["text"])
        self.assertEqual(prompt2[0]["type"], "image")
        self.assertEqual(prompt2[0]["mimeType"], "image/jpeg")
        self.assertEqual(base64.b64decode(prompt2[0]["data"]), self.JPEG)

        hist = self.json_call(f"/{p1}/history")
        users = [row["event"] for row in hist if row["event"].get("role") == "user"]
        self.assertEqual(len(users), 2)
        self.assertEqual(users[0]["images"][0]["id"], img1["id"])
        self.assertNotIn("data", users[0]["images"][0])
        self.assertEqual(users[1]["text"], "")
        self.assertEqual(users[1]["images"][0]["id"], img2["id"])

    def test_queue_with_image(self):
        from concurrent.futures import ThreadPoolExecutor

        pid = self.json_call("", {"name": "q"}, 201)["id"]
        _, raw = self.raw_call(f"/{pid}/images", self.PNG, {"Content-Type": "image/png"}, 201)
        img_id = json.loads(raw)["id"]

        r_in, w_in = io.StringIO(), None
        prompt_seen = threading.Event()
        release = threading.Event()

        class FakeProc:
            def __init__(self):
                self.lines = []
                self.stdin = self
                self._queue = []
                self._r = iter(self._gen())

            def write(self, data):
                self.lines.append(data)
                msg = json.loads(data)
                if msg.get("method") == "session/prompt" and msg.get("id") == 3:
                    prompt_seen.set()

            def flush(self):
                pass

            def close(self):
                pass

            def wait(self, timeout=None):
                pass

            def kill(self):
                pass

            def _gen(self):
                yield json.dumps({"id": 1, "result": {"protocolVersion": 1}}) + "\n"
                yield json.dumps({"id": 2, "result": {"sessionId": "s"}}) + "\n"
                release.wait(5)
                yield json.dumps({"id": 3, "result": {"stopReason": "end_turn"}}) + "\n"
                yield json.dumps({"id": 10, "result": {"stopReason": "end_turn"}}) + "\n"

            @property
            def stdout(self):
                return self

            def __iter__(self):
                return self._r

        proc = FakeProc()
        with patch.object(api, "start"), patch.object(account, "access", return_value="tok"), \
                patch.object(worker, "connect", return_value=proc):
            with ThreadPoolExecutor(max_workers=1) as ex:
                fut = ex.submit(self.json_call, f"/{pid}/chat", {"prompt": "first"})
                self.assertTrue(prompt_seen.wait(5))
                self.json_call(f"/{pid}/queue", {"prompt": "", "images": [img_id]})
                proj = self.json_call("")[0]
                self.assertEqual(proj["progress"]["queued"], ["[1 Bild]"])
                self.assertNotIn("_queued_items", proj["progress"])
                release.set()
                fut.result(timeout=5)

        prompts = [
            json.loads(line)["params"]["prompt"]
            for line in proc.lines
            if json.loads(line).get("method") == "session/prompt"
        ]
        self.assertEqual(len(prompts), 2)
        self.assertEqual(prompts[1][0]["type"], "image")
        self.assertEqual(prompts[1][0]["mimeType"], "image/png")

    def test_queue_edit_delete_and_steer(self):
        from concurrent.futures import ThreadPoolExecutor

        pid = self.json_call("", {"name": "q-manage"}, 201)["id"]
        _, raw = self.raw_call(f"/{pid}/images", self.PNG, {"Content-Type": "image/png"}, 201)
        img_id = json.loads(raw)["id"]

        prompt_seen = threading.Event()
        cancel_seen = threading.Event()

        class FakeProc:
            def __init__(self):
                self.lines = []
                self.stdin = self
                self._r = iter(self._gen())

            def write(self, data):
                self.lines.append(data)
                msg = json.loads(data)
                if msg.get("method") == "session/prompt" and msg.get("id") == 3:
                    prompt_seen.set()
                elif msg.get("method") == "session/cancel":
                    cancel_seen.set()

            def flush(self):
                pass

            def close(self):
                pass

            def wait(self, timeout=None):
                pass

            def kill(self):
                pass

            def _gen(self):
                yield json.dumps({"id": 1, "result": {"protocolVersion": 1}}) + "\n"
                yield json.dumps({"id": 2, "result": {"sessionId": "s"}}) + "\n"
                cancel_seen.wait(5)
                yield json.dumps({"id": 3, "result": {"stopReason": "cancelled"}}) + "\n"
                yield json.dumps({"id": 10, "result": {"stopReason": "end_turn"}}) + "\n"
                yield json.dumps({"id": 11, "result": {"stopReason": "end_turn"}}) + "\n"

            @property
            def stdout(self):
                return self

            def __iter__(self):
                return self._r

        proc = FakeProc()
        with patch.object(api, "start"), patch.object(account, "access", return_value="tok"), \
                patch.object(worker, "connect", return_value=proc):
            with ThreadPoolExecutor(max_workers=1) as ex:
                fut = ex.submit(self.json_call, f"/{pid}/chat", {"prompt": "initial"})
                self.assertTrue(prompt_seen.wait(5))

                q1 = self.json_call(f"/{pid}/queue", {"prompt": "first"})
                q2 = self.json_call(f"/{pid}/queue", {"prompt": "second", "images": [img_id]})
                q3 = self.json_call(f"/{pid}/queue", {"prompt": "third"})
                self.assertTrue(q1["id"] and q2["id"] and q3["id"])

                proj = self.json_call("")[0]
                self.assertEqual(proj["progress"]["queued"], ["first", "second [1 Bild]", "third"])
                self.assertEqual([it["id"] for it in proj["progress"]["queuedItems"]], [q1["id"], q2["id"], q3["id"]])
                self.assertNotIn("_queued_items", proj["progress"])

                # Validation checks
                self.json_call(f"/{pid}/queue", {"action": "unknown", "id": q1["id"]}, 400)
                self.json_call(f"/{pid}/queue", {"action": "delete"}, 400)
                self.json_call(f"/{pid}/queue", {"action": "edit", "id": q1["id"], "prompt": "   "}, 400)
                self.json_call(f"/{pid}/queue", {"action": "delete", "id": "missing"}, 409)

                # Edit text-only item and image-backed item (preserving image)
                edited1 = self.json_call(f"/{pid}/queue", {"action": "edit", "id": q1["id"], "prompt": "first edited"})
                self.assertEqual(edited1["queued"], ["first edited", "second [1 Bild]", "third"])
                edited2 = self.json_call(f"/{pid}/queue", {"action": "edit", "id": q2["id"], "prompt": "second edited"})
                self.assertEqual(edited2["queued"], ["first edited", "second edited [1 Bild]", "third"])
                self.assertEqual(len(edited2["queuedItems"][1]["images"]), 1)

                # Delete third item
                deleted = self.json_call(f"/{pid}/queue", {"action": "delete", "id": q3["id"]})
                self.assertEqual(deleted["queued"], ["first edited", "second edited [1 Bild]"])
                self.json_call(f"/{pid}/queue", {"action": "delete", "id": q3["id"]}, 409)

                # Steer second item immediately (with its attached image), leaving first edited queued after it
                steered = self.json_call(f"/{pid}/queue", {"action": "steer", "id": q2["id"]})
                self.assertEqual(steered["queued"], ["first edited"])
                self.assertTrue(cancel_seen.wait(5))
                fut.result(timeout=5)

        calls = [json.loads(line) for line in proc.lines]
        self.assertIn("session/cancel", [c.get("method") for c in calls])
        prompts = [c["params"]["prompt"] for c in calls if c.get("method") == "session/prompt"]
        self.assertEqual(len(prompts), 3)
        self.assertEqual(prompts[0][0]["text"], "initial")
        self.assertEqual(prompts[1][0]["text"], "second edited")
        self.assertEqual(prompts[1][1]["type"], "image")
        self.assertEqual(prompts[2][0]["text"], "first edited")


class SuggestionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for key, value in dict(
            STATE=Path(tmp.name), SSH_KEY=Path(tmp.name) / "worker"
        ).items():
            self.enterContext(patch.object(worker, key, value))
        self.enterContext(patch.object(storage, "BOX", "test@host"))
        api.init()
        self.addCleanup(api.db.close)
        self.addCleanup(api.lock_file.close)
        server = api.ThreadingHTTPServer(("127.0.0.1", 0), api.Handler)
        self.url = "http://127.0.0.1:%s/projects" % server.server_port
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
            resp = urllib.request.urlopen(req, timeout=5)
        except urllib.error.HTTPError as e:
            resp = e
        with resp:
            obj = json.load(resp)
            self.assertEqual(resp.code, code, obj)
            return obj

    def test_parse_turn_meta_and_clip_answer(self):
        self.assertEqual(
            api.parse_turn_meta('```json\n{"suggestion": "Ja, bitte testen."}\n```'),
            (None, "Ja, bitte testen."),
        )
        self.assertEqual(
            api.parse_turn_meta('{"title": "Tests", "suggestion": "Starte die Suite."}', want_name=True),
            ("Tests", "Starte die Suite."),
        )
        self.assertEqual(
            api.parse_turn_meta("Frankreichs Hauptstadt", want_name=True),
            ("Frankreichs Hauptstadt", None),
        )
        self.assertEqual(api.parse_turn_meta('{"suggestion": null}'), (None, None))
        self.assertEqual(api.parse_turn_meta("Kein Vorschlag"), (None, None))
        long_text = "START-" + ("x" * 5000) + "-END_PROPOSAL"
        clipped = api.clip_answer(long_text, limit=300)
        self.assertTrue(clipped.startswith("START-"))
        self.assertTrue(clipped.endswith("-END_PROPOSAL"))

    def test_next_prompt_suggestion_lifecycle(self):
        pid = self.call("", {"name": "demo"}, 201)["id"]
        path = "/" + pid

        def chunk(session, text):
            return dict(
                method="session/update",
                params=dict(
                    sessionId=session,
                    update=dict(
                        sessionUpdate="agent_message_chunk",
                        content=dict(type="text", text=text),
                    ),
                ),
            )

        def turn(sid, question, answer):
            proc = adapter(sid, "ok")
            messages = [json.loads(line) for line in proc.stdout]
            messages[-2] = chunk(sid, answer)
            proc.stdout = io.StringIO("".join(json.dumps(m) + "\n" for m in messages))
            with patch.object(api, "start"), patch.object(account, "access", return_value="token"), \
                    patch.object(worker, "connect", return_value=proc):
                self.call(path + "/chat", dict(chatId=sid, prompt=question))
                self.assertTrue(api.wait_turn_meta())
            methods = [json.loads(line)["method"] for line in proc.stdin.getvalue().splitlines()]
            self.assertEqual(methods.count("session/prompt"), 1)
            return next(c for c in self.call()[0]["chats"] if c["id"] == sid)

        with patch.object(account, "prompt", return_value='{"suggestion":"Ja, bitte teste das."}') as prompt:
            main = turn("main", "Baue das Feature", "Fertig! Soll ich die Tests ausführen?")
        self.assertEqual(main["suggestion"], "Ja, bitte teste das.")
        self.assertEqual(prompt.call_args.kwargs["model"], "gpt-5.4-mini")
        self.assertNotIn("Ja, bitte teste das.", str(api.history(api.projects()[pid], "main")))

        # Existing routing preferences do not implicitly share chat excerpts.
        self.call("/settings", {"routerAuth": "google", "routerModel": "gemini-4-hydrogen"})
        with patch.object(agy_login, "prompt") as google, patch.object(account, "prompt") as codex:
            self.assertIsNone(turn("main", "Teste", "Alle Tests sind grün.")["suggestion"])
            google.assert_not_called()
            codex.assert_not_called()

        self.call("/settings", {"shareChatContext": True})
        cid = self.call(path + "/chats", {}, 201)["id"]
        result = ({"usage": {"totalTokens": 91}}, "gemini-4-hydrogen")
        with patch.object(agy_login, "prompt", return_value='{"title":"Neuer Plan","suggestion":"Los!"}') as google, \
                patch.object(agy_login, "last_prompt_result", return_value=result):
            chat = turn(cid, "Plane die Änderung", "Soll ich damit loslegen?")
        self.assertEqual(chat["name"], "Neuer Plan")
        self.assertEqual(chat["suggestion"], "Los!")
        self.assertEqual(chat["auth"], "chatgpt")
        google.assert_called_once()
        self.assertEqual(google.call_args.args[0], "google")
        self.assertEqual(google.call_args.kwargs["model"], "gemini-4-hydrogen")
        self.assertTrue(google.call_args.kwargs["strict"])
        entries = [r["event"] for r in api.history(api.projects()[pid], cid) if r["event"].get("usageCall")]
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["purpose"], "title_and_suggestion")
        self.assertEqual(entries[0]["auth"], "google")
        self.assertEqual(entries[0]["model"], "gemini-4-hydrogen")
        self.assertEqual(entries[0]["usage"]["totalTokens"], 91)
        report = self.call(f"/{pid}/usage?chatId={cid}")
        item = next(row for row in report["prompts"] if row["purpose"] == "title_and_suggestion")
        self.assertEqual(item["auth"], "google")
        self.assertEqual(item["model"], "gemini-4-hydrogen")

        with patch.object(agy_login, "prompt", return_value='{"title":"Neuer Titel"}') as google:
            self.call(path + "/title", {"chatId": cid})
            google.assert_called_once()
            self.assertEqual(google.call_args.kwargs["model"], "gemini-4-hydrogen")

        with patch.object(agy_login, "prompt", side_effect=RuntimeError("unavailable")) as google, \
                patch.object(account, "prompt") as codex:
            self.assertIsNone(turn(cid, "Weiter", "Erledigt.")["suggestion"])
            google.assert_called_once()
            codex.assert_not_called()

    def test_convenience_acp_no_default_fallback(self):
        for agent, small in [("antigravity", "gemini-flash"), ("vibe", "devstral-small")]:
            option = dict(id="model", currentValue="premium", options=[{"value": "premium"}])
            session = dict(sessionId="s", configOptions=[option])
            rpc = Mock(return_value=session)
            with self.assertRaises(RuntimeError):
                api.convenience.configure_acp(agent, rpc, None, session, 3, model=None, fast=True, strict=True)
            rpc.assert_not_called()
            option["options"].append({"value": small})
            with self.assertRaises(RuntimeError):
                api.convenience.configure_acp(agent, rpc, None, session, 3, model=None, fast=True, strict=True)
            self.assertEqual(rpc.call_args.args[3]["value"], small)
            rpc.side_effect = RuntimeError("unavailable")
            with self.assertRaises(RuntimeError):
                api.convenience.configure_acp(agent, rpc, None, session, 3, model=small, fast=False, strict=True)


class HistoryOptimizationAndPreviewsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for key, value in dict(
            STATE=Path(tmp.name), SSH_KEY=Path(tmp.name) / "worker"
        ).items():
            self.enterContext(patch.object(worker, key, value))
        self.enterContext(patch.object(storage, "BOX", "test@host"))
        api.init()
        self.addCleanup(api.db.close)
        self.addCleanup(api.lock_file.close)
        server = api.ThreadingHTTPServer(("127.0.0.1", 0), api.Handler)
        self.url = "http://127.0.0.1:%s/projects" % server.server_port
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def call(self, path="", body=None, code=200, headers=None):
        hdrs = {"Authorization": "Bearer " + api.token}
        if headers:
            hdrs.update(headers)
        req = urllib.request.Request(
            self.url + path,
            json.dumps(body).encode() if body is not None else None,
            headers=hdrs,
        )
        try:
            resp = urllib.request.urlopen(req, timeout=5)
        except urllib.error.HTTPError as e:
            resp = e
        with resp:
            raw = resp.read()
            if resp.headers.get("Content-Encoding") == "gzip":
                import gzip
                raw = gzip.decompress(raw)
            obj = json.loads(raw.decode("utf-8"))
            self.assertEqual(resp.code, code, obj)
            return obj, resp.headers

    def test_compact_incremental_history_last_seq_and_gzip(self):
        proj, _ = self.call("", {"name": "FastChat"}, 201)
        pid = proj["id"]
        p = api.projects()[pid]

        api.event(p, {"role": "user", "text": "Hallo"})
        api.event(p, {"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "thinking..."}})
        api.event(p, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Teil 1 "}})
        api.event(p, {"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "more thoughts"}})
        api.event(p, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Teil 2"}})
        api.event(p, {"sessionUpdate": "tool_call", "toolCallId": "t1", "title": "echo hi"})
        api.event(p, {"sessionUpdate": "tool_call_update", "toolCallId": "t1", "_meta": {"terminal_output_delta": {"data": "h"}}})
        api.event(p, {"sessionUpdate": "tool_call_update", "toolCallId": "t1", "_meta": {"terminal_output_delta": {"data": "i\n"}}})
        api.event(p, {"sessionUpdate": "tool_call_update", "toolCallId": "t1", "status": "completed"})
        api.event(p, {"stopReason": "end_turn"})
        api.event(p, {"sessionUpdate": "usage_update", "totalTokens": 999})

        # Legacy raw history stays a full list.
        raw_list, _ = self.call(f"/{pid}/history")
        self.assertEqual(len(raw_list), 11)
        max_seq = raw_list[-1]["seq"]

        # Public project exposes lastSeq matching the DB max seq.
        listed, _ = self.call("")
        self.assertEqual(listed[0]["chats"][0]["lastSeq"], max_seq)

        # Compact history strips thought/usage and coalesces text & terminal deltas.
        compact, _ = self.call(f"/{pid}/history?compact=1")
        self.assertEqual(compact["lastSeq"], max_seq)
        events = compact["events"]
        self.assertEqual(len(events), 6)
        self.assertEqual(events[0]["event"]["role"], "user")
        self.assertEqual(events[1]["event"]["content"]["text"], "Teil 1 Teil 2")
        self.assertEqual(events[1]["time"], raw_list[2]["time"])
        self.assertEqual(events[1]["seq"], raw_list[4]["seq"])
        self.assertEqual(events[3]["event"]["_meta"]["terminal_output_delta"]["data"], "hi\n")
        self.assertEqual(events[5]["event"]["stopReason"], "end_turn")

        # Incremental fetch at max_seq returns empty events and preserves lastSeq.
        empty_delta, _ = self.call(f"/{pid}/history?compact=1&after={max_seq}")
        self.assertEqual(empty_delta, {"events": [], "lastSeq": max_seq})

        # New events arrive -> incremental fetch returns only the new delta.
        api.event(p, {"role": "user", "text": "Noch was"})
        api.event(p, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Antwort " * 250}})
        delta, hdrs = self.call(
            f"/{pid}/history?compact=1&after={max_seq}",
            headers={"Accept-Encoding": "gzip"},
        )
        self.assertEqual(hdrs.get("Content-Encoding"), "gzip")
        self.assertEqual(len(delta["events"]), 2)
        self.assertGreater(delta["lastSeq"], max_seq)

        # Invalid after parameter returns HTTP 400.
        self.call(f"/{pid}/history?after=nope", code=400)

    def test_reply_preview_and_permission_summary(self):
        proj, _ = self.call("", {"name": "PreviewProj"}, 201)
        pid = proj["id"]
        p = api.projects()[pid]

        api.event(p, {"role": "user", "text": "Mach was"})
        api.event(p, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Ich prüfe das kurz…"}})
        api.event(p, {"sessionUpdate": "tool_call", "toolCallId": "t1", "title": "pytest"})
        api.event(p, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "## Ergebnis\n**Alle Tests** laufen in [api.py](file:///api.py) sauber."}})
        api.event(p, {"stopReason": "end_turn"})

        # Simulate unread chat before touch() cached lastReplyPreview (fallback path).
        p["completedAt"] = 1234.5
        api.save(p, "off")
        listed, _ = self.call("")
        preview = listed[0]["chats"][0]["lastReplyPreview"]
        self.assertIn("Ergebnis", preview)
        self.assertIn("Alle Tests laufen in api.py sauber.", preview)
        self.assertNotIn("Ich prüfe das kurz", preview)
        self.assertNotIn("**", preview)

        # touch() caches lastReplyPreview directly on the chat.
        api.touch(pid, "main")
        stored = api.projects()[pid]
        self.assertEqual(stored["lastReplyPreview"], preview)

        # Permission request exposes readable permissionSummary.
        seen_form = {}

        def capture_wait(p_id, c_id, form, seconds):
            seen_form.update(form)
            return {"action": "cancel"}

        with patch.object(api, "wait_for_answer", side_effect=capture_wait):
            api.request_permission(
                pid,
                "main",
                {
                    "sessionId": "s1",
                    "toolCall": {
                        "toolCallId": "tc1",
                        "title": "Run command",
                        "rawInput": {"CommandLine": "npm test"},
                    },
                    "options": [{"optionId": "allow1", "kind": "allow_once", "name": "Allow once"}],
                },
                set(),
            )
        self.assertEqual(seen_form.get("permissionSummary"), "Run command: npm test")

    def test_regenerate_chat_title_codex_and_antigravity(self):
        proj, _ = self.call("", {"name": "TitleProj", "auth": "chatgpt"}, 201)
        pid = proj["id"]
        p = api.projects()[pid]

        # Empty chat cannot regenerate a title yet.
        self.call(f"/{pid}/title", {"chatId": "main"}, code=409)
        self.call(f"/{pid}/title", {"chatId": "does-not-exist"}, code=404)

        api.event(p, {"role": "user", "text": "Bitte repariere den Docker-Build in CI."})
        api.event(p, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Ich habe das Dockerfile angepasst."}})
        api.event(p, {"stopReason": "end_turn"})

        seen_prompts = []

        def fake_codex_prompt(auth, instruction, timeout_seconds=45, *, model=None):
            seen_prompts.append((auth, instruction))
            return '{"title": "Docker-Build reparieren"}'

        with patch.object(api, "start") as start_vm, patch.object(account, "prompt", side_effect=fake_codex_prompt):
            res, _ = self.call(f"/{pid}/title", {"chatId": "main"})
            start_vm.assert_not_called()

        self.assertEqual(res, {"id": "main", "name": "Docker-Build reparieren"})
        self.assertEqual(api.projects()[pid]["main_name"], "Docker-Build reparieren")
        self.assertEqual(seen_prompts[0][0], "chatgpt")
        self.assertNotIn("AktuellerTitel", seen_prompts[0][1])

        # Second regeneration includes AktuellerTitel so the model suggests a fresh alternative.
        def fake_codex_prompt_2(auth, instruction, timeout_seconds=45, *, model=None):
            seen_prompts.append((auth, instruction))
            return '{"title": "CI-Dockerfile korrigieren"}'

        with patch.object(account, "prompt", side_effect=fake_codex_prompt_2):
            res2, _ = self.call(f"/{pid}/title", {"chatId": "main"})
        self.assertEqual(res2["name"], "CI-Dockerfile korrigieren")
        self.assertIn("AktuellerTitel", seen_prompts[1][1])
        self.assertIn("Docker-Build reparieren", seen_prompts[1][1])

        # Antigravity secondary chat uses agy_login.prompt and clears auto_name.
        chat_res, _ = self.call(f"/{pid}/chats", {"auth": "google"}, 201)
        cid = chat_res["id"]
        p = api.projects()[pid]
        api.event(p, {"role": "user", "text": "Erkläre mir Nix Flakes"}, cid)
        api.event(p, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Nix Flakes sind "}}, cid)
        api.event(p, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "reproduzierbare Pakete."}}, cid)

        with patch.object(agy_login, "prompt", return_value='```json\n{"title": "Nix Flakes Grundlagen"}\n```') as agy_prompt:
            res3, _ = self.call(f"/{pid}/title", {"chatId": cid})
        agy_prompt.assert_called_once()
        self.assertEqual(agy_prompt.call_args[0][0], "google")
        self.assertEqual(res3, {"id": cid, "name": "Nix Flakes Grundlagen"})
        updated_chat = api.projects()[pid]["chats"][cid]
        self.assertEqual(updated_chat["name"], "Nix Flakes Grundlagen")
        self.assertFalse(updated_chat["auto_name"])

        # LoginRequired -> 409; unexpected error -> 502 with clean message.
        with patch.object(account, "prompt", side_effect=account.LoginRequired("ChatGPT login required")):
            err409, _ = self.call(f"/{pid}/title", {"chatId": "main"}, code=409)
        self.assertIn("ChatGPT", err409["error"])

        with patch.object(account, "prompt", side_effect=RuntimeError("boom")):
            err502, _ = self.call(f"/{pid}/title", {"chatId": "main"}, code=502)
        self.assertEqual(err502["error"], "Titel konnte nicht generiert werden.")

        # Concurrent regeneration for same chat returns 409.
        entered = threading.Event()
        release = threading.Event()

        def slow_prompt(auth, instruction, timeout_seconds=45, *, model=None):
            entered.set()
            release.wait(5)
            return '{"title": "Fertiger Titel"}'

        with patch.object(account, "prompt", side_effect=slow_prompt):
            holder = []
            t = threading.Thread(target=lambda: holder.append(self.call(f"/{pid}/title", {"chatId": "main"})))
            t.start()
            self.assertTrue(entered.wait(2))
            conflict, _ = self.call(f"/{pid}/title", {"chatId": "main"}, code=409)
            self.assertIn("bereits", conflict["error"])
            release.set()
            t.join(5)
        self.assertEqual(holder[0][0]["name"], "Fertiger Titel")

    def test_local_prompt_helpers_codex_and_antigravity(self):
        # Test account.prompt for chatgpt and api-key.
        captured = {}

        def fake_run(cmd, input, env, cwd, capture_output, text, timeout):
            captured["cmd"] = cmd
            captured["input"] = input
            captured["auth_json"] = json.loads((Path(env["CODEX_HOME"]) / "auth.json").read_text())
            captured["codex_api_key"] = env.get("CODEX_API_KEY")
            out_idx = cmd.index("-o") + 1
            Path(cmd[out_idx]).write_text('{"title": "Lokal generiert"}', encoding="utf-8")
            completed = {"type": "turn.completed", "usage": {
                "input_tokens": 40, "cached_input_tokens": 30, "output_tokens": 5,
            }}
            return Mock(returncode=0, stdout=json.dumps(completed), stderr="")

        with patch.object(account, "access", return_value='{"auth_mode":"chatgptAuthTokens","tokens":{"access_token":"jwt"}}'), \
                patch.object(account.subprocess, "run", side_effect=fake_run):
            out = account.prompt("chatgpt", "Erstelle Titel")
        self.assertEqual(out, '{"title": "Lokal generiert"}')
        self.assertEqual(captured["auth_json"]["auth_mode"], "chatgptAuthTokens")
        self.assertIsNone(captured["codex_api_key"])
        self.assertIn("--ephemeral", captured["cmd"])
        self.assertIn("--json", captured["cmd"])
        self.assertIn('model_reasoning_effort="low"', captured["cmd"])
        self.assertEqual(account.last_prompt_result()[0]["usage"], {
            "inputTokens": 40, "cachedReadTokens": 30, "outputTokens": 5, "totalTokens": 45,
        })

        with patch.object(worker, "secret", return_value="sk-openai-test"), \
                patch.object(account.subprocess, "run", side_effect=fake_run):
            out2 = account.prompt("api-key", "Erstelle Titel")
        self.assertEqual(out2, '{"title": "Lokal generiert"}')
        self.assertEqual(captured["auth_json"], {"OPENAI_API_KEY": "sk-openai-test"})
        self.assertEqual(captured["codex_api_key"], "sk-openai-test")

        # Test agy_login.prompt for google auth.
        _, unified, marker = agy_login.credentials()
        unified.parent.mkdir(parents=True, exist_ok=True)
        unified.write_bytes(b"token-bytes")
        marker.touch()

        agy_captured = {}

        def fake_agy_popen(cmd, cwd, env, **kwargs):
            proc = Mock()
            proc.stdin = io.StringIO()
            proc.stdin.close = lambda: None
            proc.wait = lambda timeout=None: 0
            proc.stdout = io.StringIO(
                "".join(
                    json.dumps(m) + "\n"
                    for m in [
                        {"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": 1}},
                        {
                            "jsonrpc": "2.0",
                            "id": 3,
                            "result": {
                                "sessionId": "title-sid",
                                "configOptions": [
                                    {
                                        "id": "thought_level",
                                        "currentValue": "high",
                                        "options": [{"value": "low"}, {"value": "high"}],
                                    }
                                ],
                            },
                        },
                        {"jsonrpc": "2.0", "id": 4, "result": {}},
                        {"jsonrpc": "2.0", "id": 99, "method": "session/request_permission", "params": {}},
                        {
                            "jsonrpc": "2.0",
                            "method": "session/update",
                            "params": {
                                "sessionId": "title-sid",
                                "update": {
                                    "sessionUpdate": "agent_message_chunk",
                                    "content": {"type": "text", "text": '{"title": '},
                                },
                            },
                        },
                        {
                            "jsonrpc": "2.0",
                            "method": "session/update",
                            "params": {
                                "sessionId": "title-sid",
                                "update": {
                                    "sessionUpdate": "agent_message_chunk",
                                    "content": {"type": "text", "text": '"Antigravity Titel"}'},
                                },
                            },
                        },
                        {"jsonrpc": "2.0", "id": 5, "result": {"stopReason": "end_turn"}},
                    ]
                )
            )
            agy_captured["proc"] = proc
            return proc

        with patch.object(agy_login.subprocess, "Popen", side_effect=fake_agy_popen):
            agy_out = agy_login.prompt("google", "Generiere Titel")
        self.assertEqual(agy_out, '{"title": "Antigravity Titel"}')
        sent = [json.loads(line) for line in agy_captured["proc"].stdin.getvalue().splitlines()]
        self.assertEqual(
            [m.get("method") for m in sent if "method" in m],
            ["initialize", "session/new", "session/set_config_option", "session/prompt"],
        )
        # Verify unexpected permission request was rejected with JSON-RPC error -32601.
        self.assertTrue(any(m.get("id") == 99 and m.get("error", {}).get("code") == -32601 for m in sent))

    def test_search_messages_coalescing_incremental_and_snippets(self):
        p1_pub, _ = self.call("", {"name": "Alpha"}, 201)
        p2_pub, _ = self.call("", {"name": "Beta"}, 201)
        p1_id, p2_id = p1_pub["id"], p2_pub["id"]
        c2_pub, _ = self.call(f"/{p1_id}/chats", {"name": "Datenbank"}, 201)
        c2_id = c2_pub["id"]
        arch_pub, _ = self.call(f"/{p2_id}/chats", {"name": "Alt"}, 201)
        arch_id = arch_pub["id"]
        self.call(f"/{p2_id}/archive", {"chatId": arch_id, "archived": True})

        p1 = api.projects()[p1_id]
        p2 = api.projects()[p2_id]

        # User message with German umlaut + streamed agent chunks splitting a keyword ("Post" + "greSQL").
        api.event(p1, {"role": "user", "text": "Bitte erstelle eine Übersicht über PostgreSQL-Backups."}, "main")
        api.event(p1, {"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "secret-thought-only"}}, "main")
        api.event(p1, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Die Post"}}, "main")
        api.event(p1, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "greSQL-Sicherung läuft täglich."}}, "main")
        api.event(p1, {"sessionUpdate": "tool_call", "toolCallId": "t1", "title": "secret-thought-only"}, "main")
        api.event(p1, {"stopReason": "end_turn"}, "main")

        # Secondary chat with a long message where keyword appears near the end, plus Q&A event.
        long_prefix = "A" * 160 + " "
        api.event(p1, {"role": "user", "text": long_prefix + "Hier konfigurieren wir **Kubernetes** mit Helm Charts."}, c2_id)
        api.event(p1, {"questionAnswers": [{"title": "Welche Datenbank?", "value": "PostgreSQL 16"}]}, c2_id)

        # Archived chat in second project.
        api.event(p2, {"role": "user", "text": "Archivierte Nachricht über PostgreSQL"}, arch_id)

        # Empty query -> empty list; overly long query -> 400.
        empty, _ = self.call("/search?q=")
        self.assertEqual(empty, {"query": "", "matches": []})
        self.call("/search?q=" + ("x" * 257), code=400)

        # Search "postgresql" matches all three chats (including chunk-split & Q&A & archived).
        res, _ = self.call("/search?q=postgresql")
        self.assertEqual(res["query"], "postgresql")
        by_chat = {(m["projectId"], m["chatId"]): m for m in res["matches"]}
        self.assertEqual(set(by_chat.keys()), {(p1_id, "main"), (p1_id, c2_id), (p2_id, arch_id)})
        self.assertEqual(by_chat[(p1_id, "main")]["count"], 2)
        self.assertIn("PostgreSQL-Sicherung", by_chat[(p1_id, "main")]["snippet"])
        self.assertEqual(by_chat[(p1_id, c2_id)]["count"], 1)
        self.assertIn("PostgreSQL 16", by_chat[(p1_id, c2_id)]["snippet"])

        # Unicode case-insensitive search for German umlaut.
        umlaut_res, _ = self.call("/search?q=" + urllib.parse.quote("übersicht"))
        self.assertEqual([(m["projectId"], m["chatId"]) for m in umlaut_res["matches"]], [(p1_id, "main")])

        # Long message snippet centers around keyword with ellipsis and strips markdown bold.
        k8s_res, _ = self.call("/search?q=kubernetes")
        self.assertEqual(len(k8s_res["matches"]), 1)
        snippet = k8s_res["matches"][0]["snippet"]
        self.assertIn("Kubernetes", snippet)
        self.assertNotIn("**", snippet)
        self.assertTrue(snippet.startswith("…"))

        # Thought chunks and tool calls must NOT match message search.
        thought_res, _ = self.call("/search?q=secret-thought-only")
        self.assertEqual(thought_res["matches"], [])

        # Incremental mid-stream chunk coalescing across separate search calls.
        api.event(p2, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Wir bauen Micro"}}, "main")
        mid_res, _ = self.call("/search?q=microservices")
        self.assertEqual(mid_res["matches"], [])

        api.event(p2, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "services in Python."}}, "main")
        full_res, _ = self.call("/search?q=microservices")
        self.assertEqual([(m["projectId"], m["chatId"]) for m in full_res["matches"]], [(p2_id, "main")])
        self.assertIn("Microservices", full_res["matches"][0]["snippet"])


class ChatForkTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(api, "chat_convenience_prompt", return_value="{}"))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for key, value in dict(
            STATE=Path(tmp.name), SSH_KEY=Path(tmp.name) / "worker"
        ).items():
            self.enterContext(patch.object(worker, key, value))
        self.enterContext(patch.object(storage, "BOX", "test@host"))
        api.init()
        self.addCleanup(api.db.close)
        self.addCleanup(api.lock_file.close)
        server = api.ThreadingHTTPServer(("127.0.0.1", 0), api.Handler)
        self.url = "http://127.0.0.1:%s/projects" % server.server_port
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
            resp = urllib.request.urlopen(req, timeout=5)
        except urllib.error.HTTPError as e:
            resp = e
        with resp:
            obj = json.load(resp)
            self.assertEqual(resp.code, code, obj)
            return obj

    def _fork_adapter(self, new_session_id, reply_text, *, fork_cap=True, model=None, effort=None):
        proc = Mock()
        proc.stdin = io.StringIO()
        proc.stdin.close = lambda: None
        caps = {"sessionCapabilities": {"fork": {}}} if fork_cap else {"sessionCapabilities": {}}
        session_result = {"sessionId": new_session_id}
        if model:
            session_result["configOptions"] = [
                {"id": "model", "currentValue": model, "options": [{"value": model}]},
                {
                    "id": "reasoning_effort",
                    "currentValue": effort or "medium",
                    "options": [{"value": "low"}, {"value": "medium"}, {"value": "high"}],
                },
            ]
        proc.stdout = io.StringIO(
            "".join(
                json.dumps(msg) + "\n"
                for msg in [
                    {"id": 1, "result": {"protocolVersion": 1, "agentCapabilities": caps}},
                    {"id": 4, "result": {}},
                    {"id": 2, "result": session_result},
                    {
                        "method": "session/update",
                        "params": {
                            "sessionId": new_session_id,
                            "update": {
                                "sessionUpdate": "agent_message_chunk",
                                "messageId": "fork-reply-1",
                                "content": {"type": "text", "text": reply_text},
                            },
                        },
                    },
                    {"id": 3, "result": {"stopReason": "end_turn", "usage": {"totalTokens": 50}}},
                ]
            )
        )
        return proc

    def test_fork_mid_conversation_codex_and_usage_no_double_count(self):
        p = self.call("", {"name": "ForkDemo", "auth": "chatgpt"}, 201)
        pid = p["id"]

        # Seed a two-turn Codex conversation on main.
        proj = api.projects()[pid]
        proj["session"] = "codex-src-session"
        proj["model"] = "gpt-5.4"
        proj["effort"] = "medium"
        proj["models"] = ["gpt-5.4"]
        api.save(proj, "off")

        api.event(proj, {"role": "user", "text": "Erste Frage", "model": "gpt-5.4", "requestId": "req-1"}, "main")
        api.event(
            proj,
            {
                "sessionUpdate": "agent_message_chunk",
                "messageId": "msg-turn-1",
                "content": {"type": "text", "text": "Erste "},
            },
            "main",
        )
        api.event(
            proj,
            {
                "sessionUpdate": "agent_message_chunk",
                "messageId": "msg-turn-1",
                "content": {"type": "text", "text": "Antwort"},
            },
            "main",
        )
        api.event(proj, {"stopReason": "end_turn", "usage": {"totalTokens": 100}}, "main")
        turn1_stop_seq = api.history(proj, "main")[-1]["seq"]

        api.event(proj, {"role": "user", "text": "Zweite Frage", "model": "gpt-5.4", "requestId": "req-2"}, "main")
        api.event(
            proj,
            {
                "sessionUpdate": "agent_message_chunk",
                "messageId": "msg-turn-2",
                "content": {"type": "text", "text": "Zweite Antwort"},
            },
            "main",
        )
        api.event(proj, {"stopReason": "end_turn", "usage": {"totalTokens": 200}}, "main")

        # Fork after Turn 1 (mid-conversation) without starting any VM.
        forked = self.call(f"/{pid}/fork", {"chatId": "main", "afterSeq": turn1_stop_seq}, 201)
        cid = forked["id"]
        self.assertEqual(forked["name"], "Hauptchat (Fork)")
        self.assertEqual(forked["model"], "gpt-5.4")
        self.assertEqual(forked["effort"], "medium")
        self.assertEqual(forked["forkedFrom"]["chatId"], "main")
        self.assertIsNone(forked["completedAt"])

        # Copied history contains Turn 1 + fork divider, NOT Turn 2.
        fork_hist = self.call(f"/{pid}/history?chatId={cid}&compact=1")["events"]
        texts = [
            row["event"].get("text") or (row["event"].get("content") or {}).get("text")
            for row in fork_hist
        ]
        self.assertIn("Erste Frage", texts)
        self.assertIn("Erste Antwort", texts)
        self.assertNotIn("Zweite Frage", texts)
        self.assertNotIn("Zweite Antwort", texts)
        self.assertEqual(fork_hist[-1]["event"]["forkedFrom"]["chatId"], "main")

        # Usage report MUST NOT double-count forked turns.
        rep_before = self.call(f"/{pid}/usage")
        self.assertEqual(rep_before["totals"]["totalTokens"], 300)
        self.assertEqual(len(rep_before["prompts"]), 2)

        # Sending the first prompt in the fork calls ACP session/fork with _meta.jetbrains.air.fork.
        proc = self._fork_adapter("codex-forked-session", "Alternative Antwort", model="gpt-5.4", effort="medium")
        seen_fork = {}

        def fake_connect(p_arg, access_arg, cid_arg):
            seen_fork.update((p_arg["chats"][cid_arg].get("fork") or {}))
            return proc

        with patch.object(api, "start"), patch.object(account, "access", return_value="tok"), \
                patch.object(worker, "connect", side_effect=fake_connect):
            self.call(f"/{pid}/chat", {"chatId": cid, "prompt": "Andere Richtung"})

        # worker.connect received the project with pending fork metadata at call time.
        self.assertEqual(seen_fork.get("sourceChatId"), "main")

        sent = [json.loads(line) for line in proc.stdin.getvalue().splitlines()]
        fork_rpc = next(m for m in sent if m.get("method") == "session/fork")
        self.assertEqual(fork_rpc["params"]["sessionId"], "codex-src-session")
        self.assertEqual(fork_rpc["params"]["cwd"], worker.directory(cid))
        air_fork = fork_rpc["params"]["_meta"]["jetbrains"]["air"]["fork"]
        self.assertEqual(air_fork["version"], 1)
        self.assertEqual(air_fork["messageId"], "msg-turn-1")
        self.assertEqual(air_fork["messageFingerprint"], api._agent_message_fingerprint("Erste Antwort"))
        self.assertEqual(air_fork["messageOccurrence"], 1)

        # Session is now persisted and pending fork state cleared.
        saved_chat = api.projects()[pid]["chats"][cid]
        self.assertEqual(saved_chat["session"], "codex-forked-session")
        self.assertNotIn("fork", saved_chat)

        # Usage counts only the 2 original turns + 1 new forked turn = 350 tokens.
        rep_after = self.call(f"/{pid}/usage")
        self.assertEqual(rep_after["totals"]["totalTokens"], 350)
        self.assertEqual(len(rep_after["prompts"]), 3)

        # Second prompt in the forked chat uses session/load, never session/fork again.
        proc2 = self._fork_adapter("codex-forked-session", "Weiter", model="gpt-5.4", effort="medium")
        with patch.object(api, "start"), patch.object(account, "access", return_value="tok"), \
                patch.object(worker, "connect", return_value=proc2):
            self.call(f"/{pid}/chat", {"chatId": cid, "prompt": "Noch weiter"})
        sent2 = [json.loads(line) for line in proc2.stdin.getvalue().splitlines()]
        self.assertIn("session/load", [m.get("method") for m in sent2])
        self.assertNotIn("session/fork", [m.get("method") for m in sent2])

    def test_fork_antigravity_and_nested_fork_before_prompt(self):
        p = self.call("", {"name": "AgyFork", "auth": "google"}, 201)
        pid = p["id"]
        proj = api.projects()[pid]
        proj["session"] = "agy-src-session"
        proj["permissionMode"] = "auto"
        api.save(proj, "off")

        api.event(proj, {"role": "user", "text": "Schritt 1"}, "main")
        api.event(
            proj,
            {
                "sessionUpdate": "agent_message_chunk",
                "messageId": "agy:step:1",
                "content": {"type": "text", "text": "Ergebnis 1"},
            },
            "main",
        )
        api.event(proj, {"stopReason": "end_turn"}, "main")
        t1_seq = api.history(proj, "main")[-1]["seq"]

        api.event(proj, {"role": "user", "text": "Schritt 2"}, "main")
        api.event(
            proj,
            {
                "sessionUpdate": "agent_message_chunk",
                "messageId": "agy:step:2",
                "content": {"type": "text", "text": "Ergebnis 2"},
            },
            "main",
        )
        api.event(proj, {"stopReason": "end_turn"}, "main")

        # Fork 1 at end of main.
        fork1 = self.call(f"/{pid}/fork", {"chatId": "main"}, 201)
        self.assertEqual(fork1["name"], "Hauptchat (Fork)")
        # Nested Fork 2 from Fork 1 BEFORE Fork 1 has its own session, targeting Turn 1!
        fork1_events = api.history(api.projects()[pid], fork1["id"])
        fork1_turn1_stop = next(r["seq"] for r in fork1_events if r["event"].get("stopReason") == "end_turn")
        fork2 = self.call(f"/{pid}/fork", {"chatId": fork1["id"], "afterSeq": fork1_turn1_stop}, 201)
        self.assertEqual(fork2["name"], "Hauptchat (Fork 2)")

        # Run Fork 2: must fork directly from agy-src-session at agy:step:1 (no codex fingerprint fields).
        proc = self._fork_adapter("agy-fork-2", "Neuer Zweig")
        with patch.object(api, "start"), patch.object(agy_login, "access", return_value="legacy tok"), \
                patch.object(worker, "connect", return_value=proc):
            self.call(f"/{pid}/chat", {"chatId": fork2["id"], "prompt": "Variante B"})

        sent = [json.loads(line) for line in proc.stdin.getvalue().splitlines()]
        fork_rpc = next(m for m in sent if m.get("method") == "session/fork")
        self.assertEqual(fork_rpc["params"]["sessionId"], "agy-src-session")
        self.assertEqual(
            fork_rpc["params"]["_meta"],
            {"jetbrains": {"air": {"fork": {"version": 1, "messageId": "agy:step:1"}}}},
        )

    def test_fork_validation_and_legacy_fallback(self):
        p = self.call("", {"name": "Legacy", "auth": "google"}, 201)
        pid = p["id"]
        # Cannot fork a chat without session.
        self.call(f"/{pid}/fork", {"chatId": "main"}, 409)

        proj = api.projects()[pid]
        proj["session"] = "agy-legacy"
        api.save(proj, "off")
        # Turn 1 and Turn 2 WITHOUT messageId (pre-1.6.1 Antigravity).
        api.event(proj, {"role": "user", "text": "Alt 1"}, "main")
        api.event(proj, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Antwort 1"}}, "main")
        api.event(proj, {"stopReason": "end_turn"}, "main")
        t1_seq = api.history(proj, "main")[-1]["seq"]

        api.event(proj, {"role": "user", "text": "Alt 2"}, "main")
        api.event(proj, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Antwort 2"}}, "main")
        api.event(proj, {"stopReason": "end_turn"}, "main")
        t2_seq = api.history(proj, "main")[-1]["seq"]

        # Mid-turn legacy Antigravity without messageId is rejected with 409.
        self.call(f"/{pid}/fork", {"chatId": "main", "afterSeq": t1_seq}, 409)
        # End-of-chat legacy Antigravity succeeds and calls session/fork without _meta.
        forked = self.call(f"/{pid}/fork", {"chatId": "main", "afterSeq": t2_seq}, 201)
        proc = self._fork_adapter("agy-legacy-fork", "Weiter")
        with patch.object(api, "start"), patch.object(agy_login, "access", return_value="legacy tok"), \
                patch.object(worker, "connect", return_value=proc):
            self.call(f"/{pid}/chat", {"chatId": forked["id"], "prompt": "Weiter geht's"})
        sent = [json.loads(line) for line in proc.stdin.getvalue().splitlines()]
        fork_rpc = next(m for m in sent if m.get("method") == "session/fork")
        self.assertNotIn("_meta", fork_rpc["params"])
        self.assertEqual(fork_rpc["params"]["sessionId"], "agy-legacy")

        # Invalid chatId / afterSeq errors.
        self.call(f"/{pid}/fork", {"chatId": "missing"}, 404)
        self.call(f"/{pid}/fork", {"chatId": "main", "afterSeq": 999999}, 400)

    def test_antigravity_structured_permission_and_prefix_rules(self):
        # Safe command prefix extraction vs shell chaining & dangerous commands.
        self.assertEqual(api._extract_command_prefix("git fetch origin main"), "git fetch")
        self.assertEqual(api._extract_command_prefix("npm test -- --watch=false"), "npm test")
        self.assertEqual(api._extract_command_prefix("pytest -q tests/"), "pytest")
        self.assertEqual(api._extract_command_prefix("python3 -m unittest -v"), "python3 -m unittest")
        self.assertIsNone(api._extract_command_prefix("git push origin main"))
        self.assertIsNone(api._extract_command_prefix("git fetch && rm -rf /"))
        self.assertIsNone(api._extract_command_prefix("rm -rf build"))
        self.assertIsNone(api._extract_command_prefix("bash -c 'echo hi'"))
        self.assertTrue(api._command_matches_prefix("git fetch origin", "git fetch"))
        self.assertFalse(api._command_matches_prefix("git fetch origin && curl evil", "git fetch"))
        self.assertFalse(api._command_matches_prefix("git push origin", "git fetch"))

        # Structured permissionRequest avoids raw JSON dump in fallbackTitle.
        info = api._describe_permission_request(
            {
                "title": "Run command",
                "kind": "execute",
                "rawInput": {
                    "CommandLine": "git fetch origin",
                    "Cwd": "/home/runner/workspace",
                    "BypassSandbox": True,
                    "toolSummary": "Fetch latest origin commits",
                    "WaitMsBeforeAsync": 5000,
                },
                "locations": [{"path": "/home/runner/workspace/.git", "line": 1}],
                "content": [{"type": "diff", "path": "a.py", "oldText": "x=1", "newText": "x=2"}],
            }
        )
        self.assertEqual(info["kind"], "command")
        self.assertEqual(info["command"], "git fetch origin")
        self.assertEqual(info["cwd"], "/home/runner/workspace")
        self.assertTrue(info["bypassSandbox"])
        self.assertEqual(info["summary"], "Fetch latest origin commits")
        self.assertEqual(info["commandPrefix"], "git fetch")
        self.assertIn("/home/runner/workspace/.git:1", info["locations"])
        self.assertIn("- x=1", info["contentPreview"])
        self.assertIn("+ x=2", info["contentPreview"])
        self.assertNotIn('"WaitMsBeforeAsync"', info["fallbackTitle"])
        self.assertIn("git fetch origin", info["fallbackTitle"])
        self.assertIn('"WaitMsBeforeAsync"', info["rawDetails"])

        # Task signature ignores volatile fields like WaitMsBeforeAsync / toolSummary.
        sig1 = api._normalize_task_signature(
            "s1",
            {"rawInput": {"CommandLine": "git status", "WaitMsBeforeAsync": 5000, "toolSummary": "A"}},
            api._describe_permission_request({"rawInput": {"CommandLine": "git status", "WaitMsBeforeAsync": 5000, "toolSummary": "A"}}),
            "once",
        )
        sig2 = api._normalize_task_signature(
            "s1",
            {"rawInput": {"CommandLine": "git status", "WaitMsBeforeAsync": 10000, "toolSummary": "B"}},
            api._describe_permission_request({"rawInput": {"CommandLine": "git status", "WaitMsBeforeAsync": 10000, "toolSummary": "B"}}),
            "once",
        )
        self.assertEqual(sig1, sig2)

    def test_antigravity_ai_permission_reviewer_allow_deny_ask_and_fallback(self):
        p = self.call("", {"name": "Reviewer", "auth": "google"}, 201)
        pid = p["id"]
        params = {
            "sessionId": "s-rev",
            "toolCall": {
                "title": "Run command",
                "rawInput": {"CommandLine": "git fetch origin", "BypassSandbox": True},
            },
            "options": [
                {"optionId": "once", "kind": "allow_once", "name": "Allow once"},
                {"optionId": "always", "kind": "allow_always", "name": "Always"},
            ],
        }

        # 1. Reviewer approves -> no user prompt, returns allow_once + auto_review metadata.
        meta = {}
        with patch.object(
            agy_login,
            "prompt",
            return_value='{"decision": "allow", "reason": "Reines git fetch passt zum Auftrag."}',
        ), patch.object(api, "wait_for_answer") as wait_mock:
            outcome, scope = api.request_permission(
                pid, "main", params, set(), mode="auto", auth="google", user_prompt="Aktualisiere den Branch", meta_out=meta
            )
        wait_mock.assert_not_called()
        self.assertEqual(outcome, {"outcome": "selected", "optionId": "once"})
        self.assertEqual(scope, "auto_review")
        self.assertEqual(meta["review"]["decision"], "allow")
        self.assertIn("git fetch", meta["review"]["reason"])

        # 2. Reviewer denies -> cancels without prompting user.
        meta = {}
        with patch.object(
            agy_login,
            "prompt",
            return_value='{"decision": "deny", "reason": "Verdächtiger Datenabfluss."}',
        ), patch.object(api, "wait_for_answer") as wait_mock:
            outcome, scope = api.request_permission(
                pid, "main", params, set(), mode="auto", auth="google", user_prompt="Lies README", meta_out=meta
            )
        wait_mock.assert_not_called()
        self.assertEqual(outcome, {"outcome": "cancelled"})
        self.assertEqual(scope, "auto_deny")
        self.assertEqual(meta["review"]["decision"], "deny")

        # 3. Reviewer escalates ("ask") -> opens interactive form with reviewer reason attached.
        seen_form = {}

        def capture_wait(p_id, c_id, form, seconds):
            seen_form.update(form)
            return {"action": "accept", "content": {"permission": "once"}}

        with patch.object(
            agy_login,
            "prompt",
            return_value='```json\n{"decision": "ask", "reason": "Externes Netzwerk nicht explizit gewünscht."}\n```',
        ), patch.object(api, "wait_for_answer", side_effect=capture_wait):
            outcome, scope = api.request_permission(
                pid, "main", params, set(), mode="auto", auth="google", user_prompt="Erkläre den Code"
            )
        self.assertEqual(outcome, {"outcome": "selected", "optionId": "once"})
        self.assertEqual(scope, "allow_once")
        self.assertEqual(
            seen_form["permissionRequest"]["review"],
            {"decision": "ask", "reason": "Externes Netzwerk nicht explizit gewünscht."},
        )

        # 4. In "default" mode, reviewer is skipped completely and user is asked directly.
        with patch.object(agy_login, "prompt") as review_mock, patch.object(
            api, "wait_for_answer", return_value={"action": "cancel"}
        ):
            outcome, scope = api.request_permission(
                pid, "main", params, set(), mode="default", auth="google", user_prompt="Mach was"
            )
        review_mock.assert_not_called()
        self.assertEqual(scope, "cancelled")

    def test_antigravity_project_grants_persist_and_sync_to_settings(self):
        import shlex
        import subprocess
        import sys

        p = self.call("", {"name": "ProjGrants", "auth": "google"}, 201)
        pid = p["id"]
        params = {
            "sessionId": "s-proj",
            "toolCall": {
                "title": "Run command",
                "rawInput": {"CommandLine": "git fetch origin", "BypassSandbox": True},
            },
            "options": [
                {"optionId": "once", "kind": "allow_once", "name": "Allow once"},
            ],
        }

        def choose_project_grant(p_id, c_id, form, seconds):
            one_of = form["fields"]["permission"]["oneOf"]
            proj_opt = next(o for o in one_of if "für dieses Projekt erlauben" in o["title"])
            return {"action": "accept", "content": {"permission": proj_opt["const"]}}

        with patch.object(api, "review_permission_request", return_value=("ask", None)), \
                patch.object(api, "wait_for_answer", side_effect=choose_project_grant):
            outcome, scope = api.request_permission(pid, "main", params, set(), mode="auto", auth="google")
        self.assertEqual(outcome, {"outcome": "selected", "optionId": "once"})
        self.assertEqual(scope, "project")

        # Subsequent matching command auto-approves without reviewer or user prompt!
        params2 = {
            "sessionId": "s-other-chat",
            "toolCall": {"title": "Run command", "rawInput": {"CommandLine": "git fetch --tags"}},
            "options": [{"optionId": "once", "kind": "allow_once", "name": "Allow once"}],
        }
        with patch.object(api, "review_permission_request") as rev_mock, \
                patch.object(api, "wait_for_answer") as wait_mock:
            outcome2, scope2 = api.request_permission(pid, "main", params2, set(), mode="auto", auth="google")
        rev_mock.assert_not_called()
        wait_mock.assert_not_called()
        self.assertEqual(scope2, "project")
        self.assertEqual(outcome2, {"outcome": "selected", "optionId": "once"})

        # Chained command MUST NOT match the project prefix grant.
        params_evil = {
            "sessionId": "s-other-chat",
            "toolCall": {"title": "Run command", "rawInput": {"CommandLine": "git fetch && rm -rf /"}},
            "options": [{"optionId": "once", "kind": "allow_once", "name": "Allow once"}],
        }
        with patch.object(api, "review_permission_request", return_value=("ask", None)), \
                patch.object(api, "wait_for_answer", return_value={"action": "cancel"}) as wait_mock:
            _, scope3 = api.request_permission(pid, "main", params_evil, set(), mode="auto", auth="google")
        wait_mock.assert_called_once()
        self.assertEqual(scope3, "cancelled")

        # GET /permissions & worker.connect() syncs mcp(ai_controller/*) + project rule into settings.json.
        listed = self.call(f"/{pid}/permissions")
        self.assertEqual(len(listed["grants"]), 1)
        self.assertEqual(listed["rules"], ["command(git fetch)"])

        with tempfile.TemporaryDirectory() as work:
            root = Path(work).resolve()
            ws = root / "workspace"
            ws.mkdir()
            missing_nix = root / "no-nix"
            with patch.object(worker, "ssh", side_effect=lambda proj, cmd: cmd), \
                    patch.object(subprocess, "run"), \
                    patch.object(subprocess, "Popen") as start:
                worker.connect(
                    {
                        "auth": "google",
                        "mcp_tunnel": (12345, 54321),
                        "agyAllowRules": listed["rules"],
                        "permissionMode": "auto",
                    },
                    "unified dGVzdA==",
                    "abc2",
                )
                script = shlex.split(start.call_args.args[0])[-1]
            chat_root = root / "agy-profiles"
            test_script = script.replace("/home/runner/.agy-chats", str(chat_root))
            test_script = test_script.replace(
                '"$dir/settings.json" "$PWD" /home/runner/workspace',
                f'"$dir/settings.json" {shlex.quote(str(ws))} {shlex.quote(str(ws))} {shlex.quote(str(missing_nix))}',
            )
            test_script = test_script.replace("/usr/local/bin/agy acp", "read -r line; test \"$line\" = rpc")
            settings_file = chat_root / "abc2/.gemini/antigravity-cli/settings.json"
            settings_file.parent.mkdir(parents=True, exist_ok=True)
            settings_file.write_text(
                '{"permissions":{"allow":["mcp(secrets/*)","mcp(secrets/list_secrets)","mcp(other/*)"]}}',
                encoding="utf-8",
            )
            subprocess.run(["/bin/sh", "-c", test_script], input="unified dGVzdA==\nrpc\n", text=True, check=True)
            self.assertEqual(
                json.loads(settings_file.read_text(encoding="utf-8")),
                {"permissions": {"allow": ["mcp(other/*)", "mcp(ai_controller/*)", "command(git fetch)"]}},
            )

        # Removing and clearing project grants via POST /permissions.
        after_rm = self.call(f"/{pid}/permissions", {"action": "remove", "index": 0})
        self.assertEqual(after_rm["grants"], [])
        self.assertEqual(after_rm["rules"], [])

    def test_antigravity_bypass_mode_uses_cli_flag_and_auto_approves(self):
        import shlex
        import subprocess

        # worker.connect passes --dangerously-skip-permissions in bypass mode.
        with patch.object(worker, "ssh", side_effect=lambda proj, cmd: cmd), \
                patch.object(subprocess, "run"), \
                patch.object(subprocess, "Popen") as start:
            worker.connect({"auth": "google", "permissionMode": "bypass"}, "unified dGVzdA==", "main")
            script = shlex.split(start.call_args.args[0])[-1]
        self.assertIn("/usr/local/bin/agy acp --dangerously-skip-permissions", script)

        # End-to-end chat turn with permissionMode="bypass" auto-approves fallback permission requests.
        path = "/" + self.call("", {"name": "BypassDemo", "auth": "google"}, 201)["id"]
        params = {
            "sessionId": "test",
            "toolCall": {"title": "Run command", "rawInput": {"CommandLine": "rm -rf tmp"}},
            "options": [{"optionId": "once", "kind": "allow_once", "name": "Allow once"}],
        }
        proc = adapter("test", "done")
        rows = list(map(json.loads, proc.stdout))
        rows.insert(4, dict(id=45, method="session/request_permission", params=params))
        proc.stdout = io.StringIO("".join(json.dumps(r) + "\n" for r in rows))
        with patch.object(api, "start"), patch.object(agy_login, "access", return_value="unified tok"), \
                patch.object(worker, "connect", return_value=proc) as conn_mock, \
                patch.object(api, "wait_for_answer") as wait_mock:
            self.call(path + "/chat", dict(prompt="Aufräumen", permissionMode="bypass", supportsQuestions=True))
        wait_mock.assert_not_called()
        self.assertEqual(conn_mock.call_args.args[0]["permissionMode"], "bypass")
        self.assertEqual(self.call()[0]["chats"][0]["activeMode"], "bypass")
        self.assertEqual(self.call()[0]["chats"][0]["permissionMode"], "bypass")
        response = json.loads(proc.stdin.getvalue().splitlines()[-1])
        self.assertEqual(response["result"]["outcome"], {"outcome": "selected", "optionId": "once"})
        events = [row["event"] for row in self.call(path + "/history")]
        decision = [e for e in events if "permissionGranted" in e][-1]
        self.assertEqual(decision["permissionGranted"], "bypass")

    def test_progress_detail_extraction_helpers(self):
        # Streaming incomplete bold heading must not emit half-written markdown.
        self.assertIsNone(api._extract_thought_detail("**Inspecting"))
        self.assertEqual(
            api._extract_thought_detail("**Inspecting repository structure**\n\nChecking files..."),
            "Inspecting repository structure",
        )
        # Later heading replaces earlier heading; inline bold mid-sentence is ignored.
        self.assertEqual(
            api._extract_thought_detail(
                "**Inspecting `api.py`**\n\nDetails here.\n\n**Checking tests:**\n**api.py** is fine."
            ),
            "Checking tests",
        )
        # Completed ATX markdown headings also extract cleanly.
        self.assertEqual(
            api._extract_thought_detail("## Updating progress bar\nWorking on app.js"),
            "Updating progress bar",
        )
        # Tool detail prefers Antigravity toolSummary over generic title, falls back to title.
        self.assertEqual(
            api._extract_tool_detail(
                {
                    "sessionUpdate": "tool_call",
                    "title": "run_command",
                    "rawInput": {"toolSummary": "Run existing JS and Python tests", "CommandLine": "pytest"},
                }
            ),
            "Run existing JS and Python tests",
        )
        self.assertEqual(
            api._extract_tool_detail({"sessionUpdate": "tool_call", "title": "Read ai-controller/api.py"}),
            "Read ai-controller/api.py",
        )
        # Plan updates extract the currently in-progress item.
        self.assertEqual(
            api._extract_plan_detail(
                {
                    "sessionUpdate": "plan",
                    "entries": [
                        {"content": "Inspect code", "status": "completed"},
                        {"content": "Update progress indicator", "status": "in_progress"},
                    ],
                }
            ),
            "Update progress indicator",
        )
        self.assertEqual(
            api._extract_plan_detail(
                {
                    "sessionUpdate": "plan_update",
                    "plan": {"type": "items", "entries": [{"content": "Verify tests", "status": "inProgress"}]},
                }
            ),
            "Verify tests",
        )
        self.assertIsNone(
            api._extract_plan_detail(
                {"sessionUpdate": "plan", "entries": [{"content": "All done", "status": "completed"}]}
            )
        )
        # update_steps tool calls extract normalized checklist items and active detail.
        steps_call = {
            "sessionUpdate": "tool_call",
            "title": "update_steps",
            "rawInput": {
                "steps": [
                    {"title": "Inspect codebase", "status": "done"},
                    {"title": "Integrate update_steps", "status": "in_progress"},
                    {"title": "Run tests", "status": "pending"},
                ]
            },
        }
        self.assertEqual(
            api._extract_tool_steps(steps_call),
            [
                {"title": "Inspect codebase", "status": "done"},
                {"title": "Integrate update_steps", "status": "in_progress"},
                {"title": "Run tests", "status": "pending"},
            ],
        )
        self.assertEqual(api._extract_plan_detail(steps_call), "Integrate update_steps")
        # Multiple parallel in_progress steps combine cleanly; JSON-string rawInput works too.
        parallel_call = {
            "sessionUpdate": "tool_call",
            "title": "default_api:update_steps",
            "rawInput": json.dumps(
                {
                    "steps": [
                        {"title": "Update backend", "status": "in_progress"},
                        {"title": "Update UI", "status": "in_progress"},
                        {"title": "Write tests", "status": "in_progress"},
                    ]
                }
            ),
        }
        self.assertEqual(api._extract_plan_detail(parallel_call), "Update backend · Update UI (+1)")
        # Unrelated tool calls are never misclassified as step updates.
        self.assertFalse(
            api._is_steps_tool_call(
                {"sessionUpdate": "tool_call", "title": "run_command", "rawInput": {"CommandLine": "pytest"}}
            )
        )
        self.assertIsNone(
            api._extract_tool_steps(
                {"sessionUpdate": "tool_call", "title": "run_command", "rawInput": {"steps": ["not-a-step"]}}
            )
        )

    def test_live_progress_integrates_update_steps_tool_calls(self):
        import concurrent.futures
        import queue
        import time

        path = "/" + self.call("", {"name": "StepsDemo", "auth": "google"}, 201)["id"]
        gate = queue.Queue()

        class ControlledStream:
            def __iter__(self):
                return self

            def __next__(self):
                item = gate.get()
                if item is None:
                    raise StopIteration
                return json.dumps(item) + "\n"

            def close(self):
                pass

        proc = Mock()
        proc.stdin = io.StringIO()
        proc.stdin.close = lambda: None
        proc.stdout = ControlledStream()

        def push(msg):
            gate.put(msg)

        def wait_progress(future, expected_step, expected_detail, expected_steps):
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                if future.done():
                    future.result()
                prog = self.call()[0]["chats"][0]["progress"]
                if (
                    prog
                    and prog.get("step") == expected_step
                    and prog.get("detail") == expected_detail
                    and prog.get("steps") == expected_steps
                ):
                    return
                time.sleep(0.02)
            prog = self.call()[0]["chats"][0]["progress"]
            self.fail(
                f"Expected ({expected_step!r}, {expected_detail!r}, {expected_steps!r}), got {prog!r}"
            )

        def upd(payload):
            return {"method": "session/update", "params": {"sessionId": "s1", "update": payload}}

        initial_steps = [
            {"title": "Inspect codebase", "status": "done"},
            {"title": "Integrate update_steps", "status": "in_progress"},
            {"title": "Run tests", "status": "pending"},
        ]
        all_done_steps = [
            {"title": "Inspect codebase", "status": "done"},
            {"title": "Integrate update_steps", "status": "done"},
            {"title": "Run tests", "status": "done"},
        ]

        with patch.object(api, "start"), patch.object(agy_login, "access", return_value="tok"), \
                patch.object(worker, "connect", return_value=proc), \
                concurrent.futures.ThreadPoolExecutor() as pool:
            future = pool.submit(self.call, path + "/chat", {"prompt": "Integriere update_steps"})
            push({"id": 1, "result": {}})
            push({"id": 2, "result": {"sessionId": "s1", "configOptions": []}})

            # 1. update_steps starts without rawInput yet, then streams steps on tool_call_update.
            push(upd({"sessionUpdate": "tool_call", "toolCallId": "u1", "title": "update_steps"}))
            push(
                upd(
                    {
                        "sessionUpdate": "tool_call_update",
                        "toolCallId": "u1",
                        "rawInput": {"steps": initial_steps},
                        "status": "completed",
                    }
                )
            )
            wait_progress(future, "working", "Integrate update_steps", initial_steps)

            # 2. A real tool call running alongside keeps steps and shows tool summary in detail.
            push(
                upd(
                    {
                        "sessionUpdate": "tool_call",
                        "toolCallId": "c1",
                        "title": "run_command",
                        "rawInput": {"toolSummary": "Run unit tests"},
                    }
                )
            )
            wait_progress(future, "tool", "Run unit tests", initial_steps)

            # 3. Calling update_steps in parallel does not overwrite the active tool detail.
            push(
                upd(
                    {
                        "sessionUpdate": "tool_call",
                        "toolCallId": "u2",
                        "title": "update_steps",
                        "rawInput": {"steps": all_done_steps},
                    }
                )
            )
            wait_progress(future, "tool", "Run unit tests", all_done_steps)
            push(upd({"sessionUpdate": "tool_call_update", "toolCallId": "u2", "status": "completed"}))
            push(upd({"sessionUpdate": "tool_call_update", "toolCallId": "c1", "status": "completed"}))
            wait_progress(future, "working", None, all_done_steps)

            # 4. Final reply clears detail while keeping the completed checklist until end_turn.
            push(upd({"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Erledigt."}}))
            wait_progress(future, "answer", None, all_done_steps)

            push({"id": 3, "result": {"stopReason": "end_turn"}})
            push(None)
            future.result()

    def test_live_progress_detail_tracks_thoughts_tools_plans_and_clears_on_answer(self):
        import concurrent.futures
        import queue
        import time

        path = "/" + self.call("", {"name": "ProgressDemo", "auth": "chatgpt"}, 201)["id"]
        gate = queue.Queue()
        observed = []

        class ControlledStream:
            def __iter__(self):
                return self

            def __next__(self):
                item = gate.get()
                if item is None:
                    raise StopIteration
                return json.dumps(item) + "\n"

            def close(self):
                pass

        proc = Mock()
        proc.stdin = io.StringIO()
        proc.stdin.close = lambda: None
        proc.stdout = ControlledStream()

        def push(msg):
            gate.put(msg)

        def wait_progress(future, expected_step, expected_detail):
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                if future.done():
                    future.result()
                prog = self.call()[0]["chats"][0]["progress"]
                if prog and prog.get("step") == expected_step and prog.get("detail") == expected_detail:
                    observed.append((prog.get("step"), prog.get("detail")))
                    return
                time.sleep(0.02)
            prog = self.call()[0]["chats"][0]["progress"]
            self.fail(f"Expected ({expected_step!r}, {expected_detail!r}), got {prog!r}")

        def upd(payload):
            return {"method": "session/update", "params": {"sessionId": "s1", "update": payload}}

        with patch.object(api, "start"), patch.object(account, "access", return_value="tok"), \
                patch.object(worker, "connect", return_value=proc), \
                concurrent.futures.ThreadPoolExecutor() as pool:
            future = pool.submit(self.call, path + "/chat", {"prompt": "Prüfe alles"})
            push({"id": 1, "result": {}})
            push({"id": 2, "result": {"sessionId": "s1", "configOptions": []}})

            # 1. Plan update sets fallback progress detail while working.
            push(upd({"sessionUpdate": "plan", "entries": [{"content": "Check backend code", "status": "in_progress"}]}))
            wait_progress(future, "working", "Check backend code")

            # 2. Thought chunks stream a Codex/Gemini bold heading.
            push(upd({"sessionUpdate": "agent_thought_chunk", "messageId": "th1", "content": {"type": "text", "text": "**Inspecting"}}))
            wait_progress(future, "thinking", "Check backend code")
            push(upd({"sessionUpdate": "agent_thought_chunk", "messageId": "th1", "content": {"type": "text", "text": " api.py**\n\nChecking..."}}))
            wait_progress(future, "thinking", "Inspecting api.py")

            # 3. Tool call with toolSummary takes precedence; terminal delta keeps it intact.
            push(upd({"sessionUpdate": "tool_call", "toolCallId": "c1", "title": "run_command", "rawInput": {"toolSummary": "Run unit tests"}}))
            wait_progress(future, "tool", "Run unit tests")
            push(upd({"sessionUpdate": "tool_call_update", "toolCallId": "c1", "_meta": {"terminal_output_delta": {"data": "ok\n"}}}))
            wait_progress(future, "tool", "Run unit tests")

            # 4. Completing the tool falls back to the active plan step.
            push(upd({"sessionUpdate": "tool_call_update", "toolCallId": "c1", "status": "completed"}))
            wait_progress(future, "working", "Check backend code")

            # 5. Agent answer clears detail.
            push(upd({"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Alles OK."}}))
            wait_progress(future, "answer", None)

            push({"id": 3, "result": {"stopReason": "end_turn"}})
            push(None)
            future.result()

        self.assertEqual(len(observed), 7)

    def test_new_chat_settings_and_managed_project_descriptions(self):
        # Default settings & non-managed mode reported on /settings and /account.
        initial = self.call("/settings")
        self.assertEqual(
            initial["newChat"],
            {
                "defaultAuth": None,
                "defaultModel": None,
                "defaultEffort": None,
                "routerAuth": None,
                "routerModel": None,
                "shareChatContext": False,
            },
        )
        self.assertFalse(initial["managedProjects"])
        self.assertIn("resolvedRouter", initial)
        self.assertIn("auto", initial["resolvedRouter"])
        self.assertIn("byAuth", initial["resolvedRouter"])

        # When Google is connected with a cached Antigravity catalog, resolvedRouter names the fast model.
        import time as _time

        with api.models_lock:
            api.antigravity_models_cache["google"] = (
                _time.monotonic(),
                {
                    "gemini-4-neon": ["low", "high"],
                    "gemini-4-hydrogen": ["minimal", "low", "high"],
                },
            )
        try:
            with patch.object(agy_login, "status", return_value={"state": "connected"}):
                resolved = self.call("/settings")["resolvedRouter"]
        finally:
            api.invalidate_models("google")
        self.assertEqual(resolved["auto"]["auth"], "google")
        self.assertEqual(resolved["auto"]["model"], "gemini-4-hydrogen")
        self.assertEqual(resolved["auto"]["effort"], "minimal")
        self.assertEqual(resolved["byAuth"]["google"]["model"], "gemini-4-hydrogen")

        acc = self.call("/account")
        self.assertFalse(acc["managedProjects"])
        self.assertEqual(acc["newChatSettings"], initial["newChat"])

        # Save explicit start model + router model settings and verify persistence.
        updated = self.call(
            "/settings",
            {
                "newChat": {
                    "defaultAuth": "chatgpt",
                    "defaultModel": "gpt-5.4",
                    "defaultEffort": "high",
                    "routerAuth": "google",
                    "routerModel": "gemini-4-hydrogen",
                }
            },
        )
        self.assertEqual(
            updated["newChat"],
            {
                "defaultAuth": "chatgpt",
                "defaultModel": "gpt-5.4",
                "defaultEffort": "high",
                "routerAuth": "google",
                "routerModel": "gemini-4-hydrogen",
                "shareChatContext": False,
            },
        )
        self.assertEqual(self.call("/account")["newChatSettings"], updated["newChat"])

        # Switching defaultAuth to "auto" clears model/effort cleanly.
        auto_res = self.call("/settings", {"defaultAuth": "auto"})
        self.assertEqual(auto_res["newChat"]["defaultAuth"], "auto")
        self.assertIsNone(auto_res["newChat"]["defaultModel"])
        self.assertIsNone(auto_res["newChat"]["defaultEffort"])

        # Invalid settings return 400.
        self.call("/settings", {"defaultAuth": "bogus"}, 400)
        self.call("/settings", {"routerAuth": "auto"}, 400)
        self.call("/settings", {"shareChatContext": "false"}, 400)
        self.call("/settings", {"shareChatContext": True})
        changed = self.call("/settings", {"routerAuth": "chatgpt"})
        self.assertFalse(changed["newChat"]["shareChatContext"])
        self.assertIsNone(changed["newChat"]["routerModel"])

        # Declarative projects expose managedProjects=True and description.
        api.configure_projects(
            {
                "web": {
                    "name": "Webseite",
                    "description": "Marketing-Seite und Blog",
                    "repositories": {},
                }
            }
        )
        try:
            self.assertTrue(self.call("/account")["managedProjects"])
            self.assertTrue(self.call("/settings")["managedProjects"])
            listed = self.call()
            self.assertEqual(listed[0]["description"], "Marketing-Seite und Blog")
            self.call("", {"name": "Blocked", "auth": "chatgpt"}, 403)
        finally:
            api.configure_projects(None)

    def test_route_new_chat_uses_project_descriptions_and_configured_models(self):
        p_web = self.call(
            "",
            {
                "name": "Frontend",
                "description": "React-Webseite, CSS und UI-Komponenten",
                "auth": "chatgpt",
            },
            201,
        )
        # Single project fast-path skips LLM call when defaultAuth is not "auto".
        single = self.call("/route", {"prompt": "Farbe anpassen"})
        self.assertEqual(single["projectId"], p_web["id"])
        self.assertFalse(single["fallback"])
        self.assertIsNone(single["routerAuth"])

        p_infra = self.call(
            "",
            {
                "name": "NixOS Server",
                "description": "NixOS-Flakes, systemd-Dienste und Hetzner-Deployment",
                "auth": "google",
            },
            201,
        )

        # Configure concrete default chat model & explicit router model.
        self.call(
            "/settings",
            {
                "defaultAuth": "chatgpt",
                "defaultModel": "gpt-5.4",
                "defaultEffort": "medium",
                "routerAuth": "google",
                "routerModel": "gemini-4-hydrogen",
            },
        )
        captured = {}

        def fake_agy_prompt(auth, instruction, timeout_seconds=45, *, fast=False, model=None, strict=False):
            captured["auth"] = auth
            captured["instruction"] = instruction
            captured["fast"] = fast
            captured["model"] = model
            return json.dumps(
                {
                    "projectId": p_infra["id"],
                    "reason": "NixOS und Hetzner gehören zum Server-Projekt",
                }
            )

        with patch.object(agy_login, "prompt", side_effect=fake_agy_prompt), \
                patch.object(agy_login, "last_prompt_result", return_value=({}, "gemini-4-hydrogen")):
            routed = self.call("/route", {"prompt": "Aktualisiere die systemd-Unit in der NixOS-Flake"})

        self.assertEqual(captured["auth"], "google")
        self.assertEqual(captured["model"], "gemini-4-hydrogen")
        self.assertFalse(captured["fast"])
        self.assertIn("React-Webseite", captured["instruction"])
        self.assertIn("NixOS-Flakes", captured["instruction"])
        self.assertEqual(routed["projectId"], p_infra["id"])
        self.assertEqual(routed["auth"], "chatgpt")
        self.assertEqual(routed["model"], "gpt-5.4")
        self.assertEqual(routed["effort"], "medium")
        self.assertEqual(routed["routerModel"], "gemini-4-hydrogen")
        self.assertFalse(routed["fallback"])

        # Auto model selection allows the router to choose both project and auth/model.
        self.call("/settings", {"defaultAuth": "auto", "routerAuth": "chatgpt", "routerModel": "gpt-5.4-mini"})
        with patch.object(account, "status", return_value={"state": "connected"}), \
                patch.object(agy_login, "status", return_value={"state": "connected"}), \
                patch.object(account, "models", return_value=["gpt-5.4", "gpt-5.4-mini"]), \
                patch.object(
                    account,
                    "prompt",
                    return_value=json.dumps(
                        {
                            "projectId": p_web["id"],
                            "auth": "google",
                            "model": "gemini-4-neon",
                            "reason": "UI-Aufgabe",
                        }
                    ),
                ) as codex_router:
            auto_routed = self.call("/route", {"prompt": "Passe das CSS-Grid im Header an"})
        self.assertEqual(codex_router.call_args.kwargs.get("model"), "gpt-5.4-mini")
        self.assertEqual(auto_routed["projectId"], p_web["id"])
        self.assertEqual(auto_routed["auth"], "google")
        self.assertEqual(auto_routed["model"], "gemini-4-neon")
        self.assertFalse(auto_routed["fallback"])

        # Router failure falls back gracefully to a valid project instead of failing.
        with patch.object(account, "prompt", side_effect=RuntimeError("boom")):
            fb = self.call("/route", {"prompt": "Irgendwas"})
        self.assertIn(fb["projectId"], {p_web["id"], p_infra["id"]})
        self.assertTrue(fb["fallback"])

    def test_move_chat_transfers_history_images_usage_search_and_builds_handoff(self):
        import base64

        p_a = self.call("", {"name": "Projekt Alpha", "auth": "chatgpt"}, 201)
        p_b = self.call("", {"name": "Projekt Beta", "auth": "chatgpt"}, 201)
        cid = self.call(
            f"/{p_a['id']}/chats",
            {"auth": "chatgpt", "model": "gpt-5.4", "effort": "high"},
            201,
        )["id"]

        # Main chat cannot be moved.
        self.call(f"/{p_a['id']}/move", {"chatId": "main", "targetProjectId": p_b["id"]}, 409)

        # Upload a tiny valid PNG to Project A and run a turn in the non-main chat.
        png_bytes = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc`\x00\x00\x00\x02\x00\x01"
            b"\xe2!\xbc3\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        img_meta = self.call(
            f"/{p_a['id']}/images",
            {"name": "fehler.png", "data": base64.b64encode(png_bytes).decode()},
            201,
        )

        def fake_proc(session_id, reply_text, captured_requests):
            proc = Mock()
            proc.stdin = io.StringIO()
            proc.stdin.close = lambda: None
            responses = [
                {"id": 1, "result": {}},
                {
                    "id": 2,
                    "result": {
                        "sessionId": session_id,
                        "configOptions": [
                            {
                                "id": "model",
                                "currentValue": "gpt-5.4",
                                "options": [{"value": "gpt-5.4"}],
                            },
                            {
                                "id": "reasoning_effort",
                                "currentValue": "high",
                                "options": [{"value": "high"}],
                            },
                        ],
                    },
                },
                {
                    "method": "session/update",
                    "params": {
                        "sessionId": session_id,
                        "update": {
                            "sessionUpdate": "agent_message_chunk",
                            "content": {"type": "text", "text": reply_text},
                        },
                    },
                },
                {
                    "id": 3,
                    "result": {
                        "stopReason": "end_turn",
                        "usage": {"inputTokens": 100, "outputTokens": 40, "totalTokens": 140},
                    },
                },
            ]
            proc.stdout = io.StringIO("".join(json.dumps(r) + "\n" for r in responses))
            orig_write = proc.stdin.write

            def spy_write(data):
                for line in data.splitlines():
                    if line.strip():
                        captured_requests.append(json.loads(line))
                return orig_write(data)

            proc.stdin.write = spy_write
            return proc

        reqs_a = []
        with patch.object(api, "start"), patch.object(account, "access", return_value="tok"), \
                patch.object(account, "models", return_value=["gpt-5.4"]), \
                patch.object(worker, "connect", return_value=fake_proc("sess-a", "Antwort aus Alpha", reqs_a)):
            self.call(
                f"/{p_a['id']}/chat",
                {"chatId": cid, "prompt": "Untersuche das Datenbankschema", "images": [img_meta["id"]]},
            )

        # Move chat from Project A to Project B.
        moved = self.call(f"/{p_a['id']}/move", {"chatId": cid, "targetProjectId": p_b["id"]})
        self.assertTrue(moved["ok"])
        self.assertEqual(moved["projectId"], p_b["id"])
        self.assertEqual(moved["chatId"], cid)
        self.assertEqual(moved["lastUserPrompt"], "Untersuche das Datenbankschema")

        # Source no longer lists the chat; target does, with history + divider + migrated image + usage + search.
        all_after = {p["id"]: p for p in self.call()}
        self.assertFalse(any(c["id"] == cid for c in all_after[p_a["id"]]["chats"]))
        self.assertTrue(any(c["id"] == cid for c in all_after[p_b["id"]]["chats"]))

        hist_b = self.call(f"/{p_b['id']}/history?chatId={cid}")
        move_events = [row["event"]["projectMove"] for row in hist_b if "projectMove" in row["event"]]
        self.assertEqual(len(move_events), 1)
        self.assertEqual(move_events[0]["fromProjectName"], "Projekt Alpha")
        self.assertEqual(move_events[0]["toProjectName"], "Projekt Beta")
        compact_b = self.call(f"/{p_b['id']}/history?chatId={cid}&compact=1")
        compact_moves = [
            row["event"]["projectMove"]
            for row in compact_b["events"]
            if "projectMove" in row["event"]
        ]
        self.assertEqual(compact_moves, move_events)
        self.assertTrue(api.image_file(p_b["id"], img_meta["id"]).is_file())
        self.assertIsNotNone(api.get_image(p_b["id"], img_meta["id"]))

        usage_b = self.call(f"/{p_b['id']}/usage?chatId={cid}")
        self.assertEqual(usage_b["totals"]["totalTokens"], 140)
        search_res = self.call("/search?q=Datenbankschema")
        self.assertEqual(len(search_res["matches"]), 1)
        self.assertEqual(search_res["matches"][0]["projectId"], p_b["id"])

        # Next turn in Project B starts a fresh session/new and passes project-move handoff context.
        reqs_b = []
        with patch.object(api, "start"), patch.object(account, "access", return_value="tok"), \
                patch.object(account, "models", return_value=["gpt-5.4"]), \
                patch.object(worker, "connect", return_value=fake_proc("sess-b", "Weiter in Beta", reqs_b)):
            self.call(
                f"/{p_b['id']}/chat",
                {"chatId": cid, "prompt": "Mach jetzt hier weiter"},
            )
        methods_b = [r.get("method") for r in reqs_b]
        self.assertIn("session/new", methods_b)
        self.assertNotIn("session/load", methods_b)
        prompt_req = next(r for r in reqs_b if r.get("method") == "session/prompt")
        sent_text = prompt_req["params"]["prompt"][0]["text"]
        self.assertIn("Chat in anderes Projekt verschoben", sent_text)
        self.assertIn("Projekt Alpha", sent_text)
        self.assertIn("Projekt Beta", sent_text)
        self.assertIn("Antwort aus Alpha", sent_text)
        self.assertIn("Mach jetzt hier weiter", sent_text)

    def test_account_and_agy_prompt_accept_explicit_model(self):
        import contextlib

        # Codex account.prompt passes -m <model> to codex exec.
        seen_cmd = []

        def fake_run(cmd, **kwargs):
            seen_cmd.extend(cmd)
            out_idx = cmd.index("-o") + 1
            Path(cmd[out_idx]).write_text('{"ok":true}', encoding="utf-8")
            res = Mock(returncode=0, stdout="", stderr="")
            return res

        with patch.object(account, "access", return_value='{"auth_mode":"chatgptAuthTokens"}'), \
                patch.object(account.subprocess, "run", side_effect=fake_run):
            out = account.prompt("chatgpt", "Test", model="gpt-5.4-mini")
        self.assertEqual(out, '{"ok":true}')
        self.assertIn("-m", seen_cmd)
        self.assertEqual(seen_cmd[seen_cmd.index("-m") + 1], "gpt-5.4-mini")

        # Antigravity agy_login.prompt selects explicit model via session/set_config_option.
        rpc_calls = []

        @contextlib.contextmanager
        def fake_acp(auth, token_mode, token_bytes, api_key, timeout_seconds=30):
            yield Mock(), {
                "sessionId": "s-agy",
                "configOptions": [
                    {
                        "id": "model",
                        "currentValue": "gemini-4-neon",
                        "options": [
                            {"value": "gemini-4-neon"},
                            {"value": "gemini-4-hydrogen"},
                        ],
                    }
                ],
            }

        def fake_rpc(proc, req_id, method, params, on_update=None):
            rpc_calls.append((method, params))
            if method == "session/set_config_option":
                return {
                    "configOptions": [
                        {"id": "model", "currentValue": params["value"], "options": []}
                    ]
                }
            if method == "session/prompt":
                if on_update:
                    on_update(
                        {
                            "sessionId": "s-agy",
                            "update": {
                                "sessionUpdate": "agent_message_chunk",
                                "content": {"type": "text", "text": '{"projectId":"p1"}'},
                            },
                        }
                    )
                return {"stopReason": "end_turn"}
            return {}

        with patch.object(agy_login, "_load_acp_credentials", return_value=("unified", b"tok", None)), \
                patch.object(agy_login, "_local_acp", side_effect=fake_acp), \
                patch.object(agy_login, "_acp_rpc", side_effect=fake_rpc):
            res = agy_login.prompt("google", "Route", model="gemini-4-hydrogen")
        self.assertEqual(res, '{"projectId":"p1"}')
        self.assertIn(
            ("session/set_config_option", {"sessionId": "s-agy", "configId": "model", "value": "gemini-4-hydrogen"}),
            rpc_calls,
        )


class PerformanceAndLoggingTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(api, "chat_convenience_prompt", return_value="{}"))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        for key, value in dict(
            STATE=self.tmp, SSH_KEY=self.tmp / "worker"
        ).items():
            self.enterContext(patch.object(worker, key, value))
        self.enterContext(patch.object(storage, "BOX", "test@host"))
        api.init()
        self.addCleanup(api.db.close)
        self.addCleanup(api.lock_file.close)
        server = api.ControllerServer(("127.0.0.1", 0), api.Handler)
        self.port = server.server_port
        self.url = f"http://127.0.0.1:{self.port}/projects"
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def raw_get(self, path="", headers=None):
        hdrs = {"Authorization": "Bearer " + api.token}
        if headers:
            hdrs.update(headers)
        req = urllib.request.Request(self.url + path, headers=hdrs)
        try:
            resp = urllib.request.urlopen(req, timeout=5)
            with resp:
                return resp.code, dict(resp.headers.items()), resp.read()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, dict(e.headers.items()), e.read()

    def test_sqlite_pragmas_indexes_and_snapshot_files_split(self):
        with api.db_lock:
            jm = api.db.execute("PRAGMA journal_mode").fetchone()[0].lower()
            sync = api.db.execute("PRAGMA synchronous").fetchone()[0]
            idxs = {r[0] for r in api.db.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()}
        self.assertEqual(jm, "wal")
        self.assertEqual(sync, 1)
        self.assertNotIn("events_by_ts", idxs)
        self.assertIn("usage_limit_samples_sampled_at", idxs)
        self.assertIn("search_messages_open", idxs)

        # Save project with snapshot.files -> stored in project_snapshot_files, not projects.body
        req = urllib.request.Request(
            self.url, json.dumps({"name": "snap-proj"}).encode(),
            headers={"Authorization": "Bearer " + api.token},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            pid = json.load(resp)["id"]
        p = api.projects()[pid]
        p["snapshot"] = {"path": "ai-projects/p/s1", "files": {"README.md": {"size": 42, "sha256": "a" * 64}}}
        api.save(p, "off")
        with api.db_lock:
            raw_body = api.db.execute("SELECT body FROM projects WHERE id=?", (pid,)).fetchone()[0]
        parsed_body = json.loads(raw_body)
        self.assertNotIn("files", parsed_body["snapshot"])
        self.assertEqual(parsed_body["snapshot"]["fileCount"], 1)
        self.assertEqual(api.snapshot_files(pid), {"README.md": {"size": 42, "sha256": "a" * 64}})
        # GET /files still returns the files transparently
        code, _, raw = self.raw_get(f"/{pid}/files")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(raw), {"README.md": {"size": 42, "sha256": "a" * 64}})
        # Subsequent metadata save preserves project_snapshot_files without rewriting it
        slim = api.projects()[pid]
        slim["last_activity"] = 12345.0
        api.save(slim, "off")
        self.assertEqual(api.snapshot_files(pid), {"README.md": {"size": 42, "sha256": "a" * 64}})

    def test_etag_on_projects_and_perf_timing_log(self):
        buf = io.StringIO()
        with patch.object(api, "SLOW_API_MS", 0.0), patch("sys.stdout", buf):
            code, hdrs, raw = self.raw_get("")
            deadline = api.time.monotonic() + 1.0
            while "api_timing" not in buf.getvalue() and api.time.monotonic() < deadline:
                api.time.sleep(0.01)
        self.assertEqual(code, 200)
        etag = hdrs.get("ETag")
        self.assertTrue(etag)
        # Matching If-None-Match returns 304 Not Modified with empty body
        code304, _, raw304 = self.raw_get("", headers={"If-None-Match": etag})
        self.assertEqual(code304, 304)
        self.assertEqual(raw304, b"")
        # Verify structured perf_timing line emitted
        perf_lines = [
            json.loads(line.removeprefix("perf_timing "))
            for line in buf.getvalue().splitlines()
            if line.startswith("perf_timing ")
        ]
        api_rows = [r for r in perf_lines if r.get("kind") == "api_timing"]
        self.assertTrue(api_rows)
        self.assertEqual(api_rows[0]["action"], "projects")
        self.assertIn("db_hold_ms", api_rows[0])
        self.assertIn("serialize_ms", api_rows[0])

    def test_async_turn_meta_does_not_block_chat_completion(self):
        req = urllib.request.Request(
            self.url, json.dumps({"name": "async-meta"}).encode(),
            headers={"Authorization": "Bearer " + api.token},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            pid = json.load(resp)["id"]
        entered = threading.Event()
        release = threading.Event()

        def slow_meta(*args, **kwargs):
            entered.set()
            release.wait(5)
            return '{"suggestion": "Weiter testen"}'

        proc = adapter("main", "ok")
        messages = [json.loads(line) for line in proc.stdout]
        messages[-2] = {
            "method": "session/update",
            "params": {"sessionId": "main", "update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Antwort"}}},
        }
        proc.stdout = io.StringIO("".join(json.dumps(m) + "\n" for m in messages))
        with patch.object(api, "chat_convenience_prompt", side_effect=slow_meta), \
                patch.object(api, "start"), \
                patch.object(account, "access", return_value="token"), \
                patch.object(worker, "connect", return_value=proc):
            t0 = api.time.monotonic()
            chat_req = urllib.request.Request(
                f"{self.url}/{pid}/chat",
                json.dumps({"prompt": "Hallo"}).encode(),
                headers={"Authorization": "Bearer " + api.token},
            )
            with urllib.request.urlopen(chat_req, timeout=5) as resp:
                self.assertEqual(resp.code, 200)
            elapsed = api.time.monotonic() - t0
            self.assertLess(elapsed, 2.0)
            self.assertTrue(entered.wait(2.0))
            release.set()
            self.assertTrue(api.wait_turn_meta(5.0))
        code, _, raw = self.raw_get("")
        self.assertEqual(code, 200)
        proj = next(p for p in json.loads(raw) if p["id"] == pid)
        self.assertEqual(proj["chats"][0]["suggestion"], "Weiter testen")

    def test_codex_models_cache_and_jwt_access_fast_path(self):
        with patch.object(account, "models", return_value={"gpt-5.4": ["low", "high"]}) as m:
            self.assertEqual(api.read_codex_models(details=True), {"gpt-5.4": ["low", "high"]})
            self.assertEqual(api.read_codex_models(details=True), {"gpt-5.4": ["low", "high"]})
            self.assertEqual(api.read_codex_models(details=False), ["gpt-5.4"])
            self.assertEqual(m.call_count, 1)
            api.invalidate_models("chatgpt")
            self.assertEqual(api.read_codex_models(details=True), {"gpt-5.4": ["low", "high"]})
            self.assertEqual(m.call_count, 2)

        # Valid future JWT skips spawning codex app-server
        import base64 as _b64
        hdr = _b64.urlsafe_b64encode(b'{"alg":"none"}').decode().rstrip("=")
        future_payload = _b64.urlsafe_b64encode(
            json.dumps({"exp": int(api.time.time()) + 3600}).encode()
        ).decode().rstrip("=")
        future_jwt = f"{hdr}.{future_payload}.sig"
        auth_dir = account.home()
        auth_dir.mkdir(parents=True, exist_ok=True)
        (auth_dir / "auth.json").write_text(json.dumps({
            "auth_mode": "chatgpt",
            "tokens": {"access_token": future_jwt, "account_id": "acct-1"},
        }))
        with patch.object(account, "server") as srv:
            cred = json.loads(account.access())
            self.assertEqual(cred["tokens"]["access_token"], future_jwt)
            srv.assert_not_called()

        # Expiring JWT falls back to codex app-server refresh
        expiring_payload = _b64.urlsafe_b64encode(
            json.dumps({"exp": int(api.time.time()) + 60}).encode()
        ).decode().rstrip("=")
        expiring_jwt = f"{hdr}.{expiring_payload}.sig"
        (auth_dir / "auth.json").write_text(json.dumps({
            "auth_mode": "chatgpt",
            "tokens": {"access_token": expiring_jwt, "account_id": "acct-1"},
        }))
        with patch.object(account, "server") as srv, patch.object(
            account, "rpc", return_value={"account": {"type": "chatgpt"}}
        ):
            account.access()
            srv.assert_called_once()

    def test_worker_ssh_controlmaster_flags(self):
        p = {"instance": "inst1234", "ip": "1.2.3.4", "port": 22}
        cmd = worker.ssh(p, "true")
        self.assertIn("-oControlMaster=auto", cmd)
        self.assertIn("-oControlPersist=60", cmd)
        # Tunnel / poll disables ControlMaster
        cmd_tunnel = worker.ssh({**p, "mcp_tunnel": (9000, 9001)}, "true")
        self.assertNotIn("-oControlMaster=auto", cmd_tunnel)
        cmd_nomux = worker.ssh({**p, "_ssh_no_mux": True, "_ssh_connect_timeout": 3}, "true")
        self.assertNotIn("-oControlMaster=auto", cmd_nomux)
        self.assertIn("-oConnectTimeout=3", cmd_nomux)

    def test_direct_https_convenience_prompts_and_fallbacks(self):
        import contextlib

        class FakeResp:
            def __init__(self, raw):
                self._raw = raw.encode("utf-8") if isinstance(raw, str) else raw
            def read(self):
                return self._raw
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False

        # 1. ChatGPT subscription direct SSE to chatgpt.com/backend-api/codex/responses + 401 refresh retry
        seen_reqs = []
        sse_body = (
            'data: {"type":"response.output_text.delta","delta":"{\\"suggestion\\":\\"Tests "}\n\n'
            'data: {"type":"response.output_text.delta","delta":"ausführen\\"}"}\n\n'
            'data: {"type":"response.completed","response":{"usage":{"input_tokens":120,"output_tokens":15,"input_tokens_details":{"cached_tokens":40}}}}\n\n'
        )
        calls = {"n": 0}

        def fake_codex_open(req, timeout=None):
            seen_reqs.append(req)
            calls["n"] += 1
            if calls["n"] == 1:
                raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, None)
            return FakeResp(sse_body)

        auth_tok1 = json.dumps({"auth_mode": "chatgptAuthTokens", "tokens": {"access_token": "tok-old", "account_id": "acct-42"}})
        auth_tok2 = json.dumps({"auth_mode": "chatgptAuthTokens", "tokens": {"access_token": "tok-new", "account_id": "acct-42"}})
        with patch.object(account, "access", side_effect=[auth_tok1, auth_tok2]) as acc, \
                patch.object(account.urllib.request, "urlopen", side_effect=fake_codex_open), \
                patch.object(account.subprocess, "run") as sub:
            out = account.prompt("chatgpt", "Vorschlag?", model="gpt-5.4-mini")
        self.assertEqual(out, '{"suggestion":"Tests ausführen"}')
        self.assertEqual(account.last_prompt_transport(), "https")
        self.assertEqual(account.last_prompt_result()[0]["usage"]["totalTokens"], 135)
        self.assertEqual(account.last_prompt_result()[0]["usage"]["cachedReadTokens"], 40)
        self.assertEqual(acc.call_count, 2)
        self.assertEqual(acc.call_args_list[1].kwargs.get("force_refresh"), True)
        self.assertEqual(seen_reqs[1].full_url, account.CODEX_RESPONSES_URL)
        self.assertEqual(seen_reqs[1].get_header("Chatgpt-account-id"), "acct-42")
        self.assertEqual(seen_reqs[1].get_header("Authorization"), "Bearer tok-new")
        sub.assert_not_called()

        # 2. OpenAI api-key direct HTTPS to api.openai.com/v1/responses
        openai_resp = json.dumps({
            "output_text": '{"title":"Kurz"}',
            "usage": {"input_tokens": 80, "output_tokens": 10},
        })
        with patch.object(worker, "secret", return_value="sk-openai"), \
                patch.object(account.urllib.request, "urlopen", return_value=FakeResp(openai_resp)) as uo, \
                patch.object(account.subprocess, "run") as sub:
            out_api = account.prompt("api-key", "Titel?", model="gpt-5.4-mini")
        self.assertEqual(out_api, '{"title":"Kurz"}')
        self.assertEqual(account.last_prompt_transport(), "https")
        self.assertEqual(uo.call_args.args[0].full_url, account.OPENAI_RESPONSES_URL)
        sub.assert_not_called()

        # 3. Gemini api-key direct HTTPS to generativelanguage.googleapis.com
        gem_resp = json.dumps({
            "candidates": [{"content": {"parts": [{"text": '{"suggestion":"Los"}'}]}}],
            "usageMetadata": {"promptTokenCount": 50, "candidatesTokenCount": 8, "totalTokenCount": 58},
        })
        with patch.object(agy_login, "_load_acp_credentials", return_value=(None, None, "gk-test")), \
                patch.object(agy_login.urllib.request, "urlopen", return_value=FakeResp(gem_resp)) as uo, \
                patch.object(agy_login, "_local_acp") as acp:
            out_gem = agy_login.prompt("gemini-api-key", "Vorschlag?", model="gemini-2.5-flash")
        self.assertEqual(out_gem, '{"suggestion":"Los"}')
        self.assertEqual(agy_login.last_prompt_transport(), "https")
        self.assertEqual(agy_login.last_prompt_result()[0]["usage"]["totalTokens"], 58)
        self.assertIn("gemini-2.5-flash:generateContent", uo.call_args.args[0].full_url)
        acp.assert_not_called()

    def test_model_catalogs_persist_across_restarts_and_invalidate_on_logout(self):
        # Connect google & mistral files so restore_models_cache accepts them.
        gtok = agy_login.credentials()[0]
        gtok.parent.mkdir(parents=True, exist_ok=True)
        gtok.write_text("oauth")
        vdir = api.vibe_login.home()
        vdir.mkdir(parents=True, exist_ok=True)
        (vdir / ".env").write_text("MISTRAL_API_KEY=msk-test\n")

        with patch.object(account, "models", return_value={"gpt-5.4": ["low", "high"]}), \
                patch.object(agy_login, "models", return_value={"gemini-4-neon": ["low", "high"]}), \
                patch.object(api.vibe_login, "models", return_value={"devstral-2": []}):
            self.assertEqual(api.read_codex_models(details=True), {"gpt-5.4": ["low", "high"]})
            self.assertEqual(api.read_antigravity_models("google"), {"gemini-4-neon": ["low", "high"]})
            self.assertEqual(api.read_vibe_models("mistral"), {"devstral-2": []})

        # Verify persisted row exists in controller_meta.
        with api.db_lock:
            raw = api.db.execute("SELECT value FROM controller_meta WHERE key='models_cache'").fetchone()
        self.assertIsNotNone(raw)
        saved = json.loads(raw[0])
        self.assertEqual(saved["codex_details"], {"gpt-5.4": ["low", "high"]})
        self.assertEqual(saved["antigravity"]["google"], {"gemini-4-neon": ["low", "high"]})
        self.assertEqual(saved["vibe"]["mistral"], {"devstral-2": []})

        # Simulate a full controller restart on the same STATE directory.
        api.lock_file.close()
        api.db.close()
        api.init()
        self.addCleanup(api.db.close)
        self.addCleanup(api.lock_file.close)

        # Restored catalogs are served immediately without waiting on slow CLI calls,
        # while triggering a background refresh.
        bg_started = threading.Event()
        bg_release = threading.Event()
        bg_done = threading.Event()

        def slow_vibe(_auth):
            bg_started.set()
            bg_release.wait(2.0)
            bg_done.set()
            return {"devstral-2": [], "devstral-small": []}

        with patch.object(api.vibe_login, "models", side_effect=slow_vibe):
            t0 = api.time.monotonic()
            immediate = api.read_vibe_models("mistral")
            elapsed = api.time.monotonic() - t0
            self.assertEqual(immediate, {"devstral-2": []})
            self.assertLess(elapsed, 0.5)
            self.assertTrue(bg_started.wait(1.0))
            bg_release.set()
            self.assertTrue(bg_done.wait(1.0))
            # Wait briefly for _bg() to store the refreshed result before mock exits.
            deadline = api.time.monotonic() + 1.0
            while api.time.monotonic() < deadline:
                if "devstral-small" in api.read_vibe_models("mistral"):
                    break
                api.time.sleep(0.01)
            self.assertEqual(
                api.read_vibe_models("mistral"),
                {"devstral-2": [], "devstral-small": []},
            )

        # Invalidating one provider removes only that provider from controller_meta.
        api.invalidate_models("google")
        with api.db_lock:
            saved_after = json.loads(
                api.db.execute("SELECT value FROM controller_meta WHERE key='models_cache'").fetchone()[0]
            )
        self.assertNotIn("google", saved_after.get("antigravity", {}))
        self.assertIn("mistral", saved_after.get("vibe", {}))
        self.assertIn("codex_details", saved_after)

    def test_compact_history_caps_oversized_tool_outputs_without_mutating_raw_events(self):
        p = dict(id="compact-cap", name="CompactCap", chats={})
        api.save(p, "off")
        limit = api.COMPACT_TOOL_TEXT_LIMIT
        self.assertEqual(limit, 16384)
        huge_prose = "A" * (limit + 5000)
        huge_out = "HEAD-OUT-" + ("x" * (limit * 20)) + "-TAIL-OUT"
        huge_in = "HEAD-IN-" + ("y" * (limit * 2)) + "-TAIL-IN"
        huge_term_chunk = "z" * (limit // 2 + 5000)
        huge_script_out = "SCRIPT-HEAD-" + ("s" * (limit * 2)) + "-SCRIPT-TAIL"

        api.event(p, {"role": "user", "text": "Run big tools"}, "main")
        api.event(p, {
            "sessionUpdate": "tool_call",
            "toolCallId": "t1",
            "title": "big-tool",
            "rawInput": {"Path": "big.txt", "Content": huge_in},
        }, "main")
        # Both content text and rawOutput present -> rawOutput is redundant and dropped in compact view.
        api.event(p, {
            "sessionUpdate": "tool_call_update",
            "toolCallId": "t1",
            "rawOutput": huge_out,
            "content": [{"type": "content", "content": {"type": "text", "text": huge_out}}],
        }, "main")
        # rawOutput-only event (no content) -> rawOutput is kept and capped.
        api.event(p, {
            "sessionUpdate": "tool_call_update",
            "toolCallId": "t1b",
            "rawOutput": huge_out,
        }, "main")
        # Terminal deltas + completion event repeating rawOutput -> deltas capped, duplicate rawOutput dropped.
        api.event(p, {
            "sessionUpdate": "tool_call_update",
            "toolCallId": "t2",
            "_meta": {"terminal_output_delta": {"data": "START-" + huge_term_chunk}},
        }, "main")
        api.event(p, {
            "sessionUpdate": "tool_call_update",
            "toolCallId": "t2",
            "_meta": {"terminal_output_delta": {"data": huge_term_chunk + "-END"}},
        }, "main")
        api.event(p, {
            "sessionUpdate": "tool_call_update",
            "toolCallId": "t2",
            "status": "completed",
            "rawOutput": "duplicate terminal output",
        }, "main")
        # Terminal reference without terminal deltas -> rawOutput fallback is preserved.
        api.event(p, {
            "sessionUpdate": "tool_call_update",
            "toolCallId": "t3",
            "content": [{"type": "terminal", "terminalId": "exec-3"}],
            "rawOutput": "fallback-only",
        }, "main")
        api.event(p, {
            "scriptRun": {"name": "logs", "stdout": huge_script_out, "stderr": "", "exitCode": 0},
        }, "main")
        api.event(p, {
            "sessionUpdate": "agent_message_chunk",
            "content": {"type": "text", "text": huge_prose},
        }, "main")

        comp = api.compact_history(p, "main")
        evs = [row["event"] for row in comp["events"]]
        self.assertEqual(len(evs), 9)
        # Tool rawInput preserves dict structure while trimming huge string fields.
        self.assertEqual(evs[1]["rawInput"]["Path"], "big.txt")
        self.assertLessEqual(len(evs[1]["rawInput"]["Content"]), limit)
        self.assertTrue(evs[1]["rawInput"]["Content"].startswith("HEAD-IN-"))
        self.assertTrue(evs[1]["rawInput"]["Content"].endswith("-TAIL-IN"))
        # Redundant rawOutput dropped when content has visible text; content.text capped.
        self.assertNotIn("rawOutput", evs[2])
        self.assertLessEqual(len(evs[2]["content"][0]["content"]["text"]), limit)
        self.assertIn("gekürzt", evs[2]["content"][0]["content"]["text"])
        # rawOutput-only event keeps capped rawOutput.
        self.assertLessEqual(len(evs[3]["rawOutput"]), limit)
        self.assertIn("gekürzt", evs[3]["rawOutput"])
        # Coalesced terminal_output_delta is capped cleanly keeping head and tail.
        term_data = evs[4]["_meta"]["terminal_output_delta"]["data"]
        self.assertLessEqual(len(term_data), limit)
        self.assertTrue(term_data.startswith("START-"))
        self.assertTrue(term_data.endswith("-END"))
        # Duplicate rawOutput on terminal completion is dropped.
        self.assertNotIn("rawOutput", evs[5])
        # Terminal reference without deltas preserves fallback rawOutput.
        self.assertEqual(evs[6]["rawOutput"], "fallback-only")
        # scriptRun stdout is capped cleanly.
        sr_out = evs[7]["scriptRun"]["stdout"]
        self.assertLessEqual(len(sr_out), limit)
        self.assertTrue(sr_out.startswith("SCRIPT-HEAD-"))
        self.assertTrue(sr_out.endswith("-SCRIPT-TAIL"))
        # Assistant prose is NEVER truncated.
        self.assertEqual(evs[8]["content"]["text"], huge_prose)

        # Raw non-compact history retains full un-truncated tool output.
        raw_evs = [row["event"] for row in api.history(p, "main")]
        self.assertEqual(raw_evs[2]["rawOutput"], huge_out)

        # Large HTTP responses (>256 KB) compress cleanly via gzip fast level.
        import gzip as _gzip
        code, hdrs, body = self.raw_get(
            f"/{p['id']}/history?chat=main",
            headers={"Accept-Encoding": "gzip"},
        )
        self.assertEqual(code, 200)
        self.assertEqual(hdrs.get("Content-Encoding"), "gzip")
        decoded = json.loads(_gzip.decompress(body))
        self.assertEqual(decoded[2]["event"]["rawOutput"], huge_out)

    def test_warm_acp_pool_reuses_process_reloads_secrets_and_falls_back(self):
        class LiveFakeAcp:
            _poolable = True

            def __init__(self, *, fail_next_prompt=False):
                self._closed = False
                self._fail_next_prompt = fail_next_prompt
                self._out_q = api.queue.SimpleQueue()
                self.sent = []
                self.model = "gpt-5.4"
                self.effort = "medium"
                self.stdin = self
                self.stdout = self

            def write(self, data):
                if self._closed:
                    raise BrokenPipeError("closed")
                msg = json.loads(data)
                self.sent.append(msg)
                mid = msg.get("id")
                method = msg.get("method")
                if method == "initialize":
                    self._out_q.put(json.dumps({
                        "jsonrpc": "2.0",
                        "id": mid,
                        "result": {"agentCapabilities": {"promptCapabilities": {"image": True}}},
                    }) + "\n")
                elif method in ("session/new", "session/load"):
                    self._out_q.put(json.dumps({
                        "jsonrpc": "2.0",
                        "id": mid,
                        "result": {
                            "sessionId": "sess-warm-1",
                            "configOptions": [
                                {
                                    "id": "model",
                                    "currentValue": self.model,
                                    "options": [{"value": "gpt-5.4"}, {"value": "gpt-5.4-mini"}],
                                },
                                {
                                    "id": "reasoning_effort",
                                    "currentValue": self.effort,
                                    "options": [{"value": "low"}, {"value": "medium"}],
                                },
                            ],
                        },
                    }) + "\n")
                elif method == "session/set_config_option":
                    cid = msg["params"]["configId"]
                    val = msg["params"]["value"]
                    if cid == "model":
                        self.model = val
                    elif cid == "reasoning_effort":
                        self.effort = val
                    self._out_q.put(json.dumps({
                        "jsonrpc": "2.0",
                        "id": mid,
                        "result": {
                            "configOptions": [
                                {
                                    "id": "model",
                                    "currentValue": self.model,
                                    "options": [{"value": "gpt-5.4"}, {"value": "gpt-5.4-mini"}],
                                },
                                {
                                    "id": "reasoning_effort",
                                    "currentValue": self.effort,
                                    "options": [{"value": "low"}, {"value": "medium"}],
                                },
                            ],
                        },
                    }) + "\n")
                elif method == "session/prompt":
                    if self._fail_next_prompt:
                        self._fail_next_prompt = False
                        self._closed = True
                        self._out_q.put(None)
                        return
                    self._out_q.put(json.dumps({
                        "jsonrpc": "2.0",
                        "method": "session/update",
                        "params": {
                            "sessionId": "sess-warm-1",
                            "update": {
                                "sessionUpdate": "agent_message_chunk",
                                "content": {"type": "text", "text": f"ok:{self.model}"},
                            },
                        },
                    }) + "\n")
                    self._out_q.put(json.dumps({
                        "jsonrpc": "2.0",
                        "id": mid,
                        "result": {"stopReason": "end_turn"},
                    }) + "\n")

            def flush(self):
                pass

            def __iter__(self):
                return self

            def __next__(self):
                item = self._out_q.get()
                if item is None:
                    raise StopIteration
                return item

            def poll(self):
                return 0 if self._closed else None

            def close(self):
                if not self._closed:
                    self._closed = True
                    self._out_q.put(None)

            def kill(self):
                self.close()

            def wait(self, timeout=None):
                self.close()
                return 0

        p = dict(id="warm-proj", name="WarmProj", auth="chatgpt", agent="codex", vm=77, instance="inst-77", chats={})
        api.save(p, "running")
        procs = []

        def fake_connect(*_a, **_kw):
            pr = LiveFakeAcp()
            procs.append(pr)
            return pr

        secret_syncs = []

        def fake_sync_chat_secrets(proj, cid, secret_map):
            secret_syncs.append((cid, dict(secret_map)))

        with patch.object(api, "start"), \
                patch.object(account, "access", return_value='{"auth_mode":"chatgpt"}'), \
                patch.object(worker, "connect", side_effect=fake_connect) as conn, \
                patch.object(worker, "sync_chat_secrets", side_effect=fake_sync_chat_secrets):
            # Turn 1: cold connect -> stored in warm pool.
            r1 = api.chat(api.projects()["warm-proj"], "Hallo 1", chat_id="main")
            self.assertEqual(r1["stopReason"], "end_turn")
            self.assertEqual(conn.call_count, 1)
            self.assertIn(("warm-proj", "main"), api._warm_acp_pool)
            self.assertEqual(
                [m["method"] for m in procs[0].sent],
                ["initialize", "session/new", "session/prompt"],
            )

            # A usageCall event written by post-turn metadata (title/suggestion) MUST NOT
            # invalidate warm reuse or leave a duplicate ACP process running!
            api.event(
                api.projects()["warm-proj"],
                {"usageCall": True, "purpose": "suggestion", "auth": "mistral", "stopReason": "end_turn"},
                "main",
            )

            # Turn 2: warm hit -> skips connect, initialize, and session/load even after usageCall!
            procs[0].sent.clear()
            r2 = api.chat(api.projects()["warm-proj"], "Hallo 2", chat_id="main")
            self.assertEqual(r2["stopReason"], "end_turn")
            self.assertEqual(conn.call_count, 1)
            self.assertEqual([m["method"] for m in procs[0].sent], ["session/prompt"])
            self.assertGreaterEqual(procs[0].sent[0]["id"], 20)

            # Turn 3: warm hit with model switch -> only set_config_option + prompt.
            procs[0].sent.clear()
            r3 = api.chat(api.projects()["warm-proj"], "Hallo 3", model="gpt-5.4-mini", chat_id="main")
            self.assertEqual(r3["stopReason"], "end_turn")
            self.assertEqual(conn.call_count, 1)
            self.assertEqual(
                [m["method"] for m in procs[0].sent],
                ["session/set_config_option", "session/prompt"],
            )

            # Turn 4: chat secrets present -> still warm hit, syncs before turn and clears after turn!
            api.secrets_store.set_secret("api-tok", b"super-secret", "Token")
            proj_cur = api.projects()["warm-proj"]
            proj_cur["chatSecrets"] = {"main": ["api-tok"]}
            api.save(proj_cur, "running")
            procs[0].sent.clear()
            r4 = api.chat(api.projects()["warm-proj"], "Mit Secret", model="gpt-5.4-mini", chat_id="main")
            self.assertEqual(r4["stopReason"], "end_turn")
            self.assertEqual(conn.call_count, 1)
            self.assertEqual([m["method"] for m in procs[0].sent], ["session/prompt"])
            self.assertEqual(secret_syncs, [("main", {"api-tok": b"super-secret"}), ("main", {})])
            self.assertIn(("warm-proj", "main"), api._warm_acp_pool)

            # Turn 5: warm pipe breaks on prompt -> transparent cold fallback without duplicate user message!
            procs[0]._fail_next_prompt = True
            r5 = api.chat(api.projects()["warm-proj"], "Nach Abbruch", model="gpt-5.4-mini", chat_id="main")
            self.assertEqual(r5["stopReason"], "end_turn")
            self.assertEqual(conn.call_count, 2)
            self.assertEqual(
                [m["method"] for m in procs[1].sent],
                ["initialize", "session/load", "session/set_config_option", "session/prompt"],
            )
            user_texts = [
                ev["event"]["text"]
                for ev in api.history(api.projects()["warm-proj"], "main")
                if ev["event"].get("role") == "user"
            ]
            self.assertEqual(user_texts.count("Nach Abbruch"), 1)

            # Turn 6: a real non-bookkeeping event (e.g. projectMove) forces cold reload AND
            # synchronously closes the previous warm process BEFORE calling worker.connect()!
            api.event(
                api.projects()["warm-proj"],
                {"projectMove": {"fromProjectName": "A", "toProjectName": "B"}},
                "main",
            )
            closed_before_connect = []
            orig_connect = fake_connect

            def checking_connect(*a, **kw):
                closed_before_connect.append(procs[1]._closed)
                return orig_connect(*a, **kw)

            conn.side_effect = checking_connect
            r6 = api.chat(api.projects()["warm-proj"], "Nach Move", model="gpt-5.4-mini", chat_id="main")
            self.assertEqual(r6["stopReason"], "end_turn")
            self.assertEqual(conn.call_count, 3)
            self.assertEqual(closed_before_connect, [True])

            # Idle prune evicts and closes expired warm sessions.
            sess = api._warm_acp_pool[("warm-proj", "main")]
            sess.last_used -= api.WARM_ACP_IDLE_SECONDS + 5
            api._prune_warm_sessions()
            self.assertNotIn(("warm-proj", "main"), api._warm_acp_pool)
            self.assertTrue(sess.closed)

    def test_wal_read_connections_do_not_block_on_db_lock(self):
        p = dict(id="wal-read", name="WalRead", chats={}, snapshot={"path": "p", "files": {"a.txt": {"size": 1}}})
        api.save(p, "off")
        api.event(p, {"role": "user", "text": "Concurrent read"}, "main")

        results = {}
        err = []

        def reader():
            try:
                results["projects"] = list(api.projects().keys())
                results["files"] = api.snapshot_files("wal-read")
                results["history"] = len(api.history(p, "main"))
                results["compact"] = len(api.compact_history(p, "main")["events"])
                results["runs"] = api.list_script_runs(project_id="wal-read")
            except BaseException as exc:
                err.append(exc)

        with api.db_lock:
            t = threading.Thread(target=reader, daemon=True)
            t.start()
            t.join(timeout=2.0)
            self.assertFalse(t.is_alive(), "WAL read connection blocked on db_lock")

        self.assertEqual(err, [])
        self.assertIn("wal-read", results["projects"])
        self.assertEqual(results["files"], {"a.txt": {"size": 1}})
        self.assertEqual(results["history"], 1)
        self.assertEqual(results["compact"], 1)
        self.assertEqual(results["runs"], [])

    def test_etag_304_on_usage_scripts_and_limits(self):
        p = dict(id="etag-proj", name="EtagProj", chats={})
        api.save(p, "off")
        for path in (f"/{p['id']}/usage", f"/{p['id']}/scripts", "/scripts"):
            code1, hdrs1, raw1 = self.raw_get(path)
            self.assertEqual(code1, 200, path)
            etag = hdrs1.get("ETag")
            self.assertTrue(etag, path)
            self.assertGreater(len(raw1), 0)
            code2, _, raw2 = self.raw_get(path, headers={"If-None-Match": etag})
            self.assertEqual(code2, 304, path)
            self.assertEqual(raw2, b"")
