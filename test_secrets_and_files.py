import base64
from concurrent.futures import ThreadPoolExecutor
import io
import json
import os
from pathlib import Path
import stat
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
import urllib.error
import urllib.request

import account
import api
import scripts_store
import secrets_store
import storage
import worker


class SecretsAndFilesTests(unittest.TestCase):
    def setUp(self):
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
        server = api.ThreadingHTTPServer(("127.0.0.1", 0), api.Handler)
        self.url = f"http://127.0.0.1:{server.server_port}/projects"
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
            resp = urllib.request.urlopen(req, timeout=10)
        except urllib.error.HTTPError as e:
            resp = e
        with resp:
            obj = json.load(resp)
            self.assertEqual(resp.code, code, obj)
            return obj

    def mcp_call(self, port, token, payload, code=200):
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/mcp",
            json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": "Bearer " + token,
                "Content-Type": "application/json",
            },
        )
        try:
            resp = urllib.request.urlopen(req, timeout=10)
        except urllib.error.HTTPError as e:
            resp = e
        with resp:
            raw = resp.read()
            self.assertEqual(resp.code, code, raw)
            return (json.loads(raw) if raw else None), dict(resp.headers)

    def test_server_secrets_crud_and_readonly_dir(self):
        ro_dir = self.tmp / "host-secrets"
        ro_dir.mkdir()
        (ro_dir / "host-api-key").write_text("super-host-secret")

        with patch.dict(os.environ, {"PROJECT_SECRETS_DIRECTORY": str(ro_dir)}):
            items = self.call("/secrets")
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["name"], "host-api-key")
            self.assertTrue(items[0]["readonly"])
            self.assertNotIn("super-host-secret", json.dumps(items))

            self.call("/secrets", dict(action="set_access", name="host-api-key", access={"mode": "scripts"}))
            self.assertEqual(self.call("/secrets")[0]["access"], {"mode": "scripts"})
            self.assertEqual(secrets_store.list_metadata("any"), [])
            self.assertEqual(secrets_store.get_bytes("host-api-key"), b"super-host-secret")

            # Cannot overwrite or delete read-only host secret
            self.call(
                "/secrets",
                {"action": "set", "name": "host-api-key", "content": "x"},
                code=400,
            )
            self.call(
                "/secrets", {"action": "delete", "name": "host-api-key"}, code=400
            )

            # Create text secret
            created = self.call(
                "/secrets",
                {
                    "action": "create", "access": {"mode": "all"},
                    "name": "github-token",
                    "description": "PAT for pushes",
                    "content": "ghp_supersecret123",
                    "encoding": "utf8",
                },
            )
            self.assertEqual(created["name"], "github-token")
            self.assertEqual(created["size"], len("ghp_supersecret123"))
            self.assertFalse(created["readonly"])

            # Verify strict file permissions (0700 dir, 0600 file)
            sec_dir = self.tmp / "secrets"
            sec_file = sec_dir / "github-token"
            self.assertEqual(stat.S_IMODE(sec_dir.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(sec_file.stat().st_mode), 0o600)
            self.assertEqual(secrets_store.get_bytes("github-token"), b"ghp_supersecret123")

            # Create binary secret via base64
            raw_bin = b"\x00\x01\x02keystore-bytes\xff"
            self.call(
                "/secrets",
                {
                    "action": "create", "access": {"mode": "all"},
                    "name": "signing.p12",
                    "description": "Android keystore",
                    "content": base64.b64encode(raw_bin).decode("ascii"),
                    "encoding": "base64",
                },
            )
            self.assertEqual(secrets_store.get_bytes("signing.p12"), raw_bin)

            # Update description only without losing secret bytes
            updated = self.call(
                "/secrets",
                {
                    "action": "set",
                    "name": "github-token",
                    "description": "Updated PAT description",
                },
            )
            self.assertEqual(updated["description"], "Updated PAT description")
            self.assertEqual(secrets_store.get_bytes("github-token"), b"ghp_supersecret123")

            # Listing never exposes values
            listed = self.call("/secrets")
            self.assertEqual(
                [i["name"] for i in listed],
                ["github-token", "host-api-key", "signing.p12"],
            )
            self.assertNotIn("ghp_supersecret123", json.dumps(listed))

            # Validation rejects unsafe names & empty values
            for bad_name in ("../escape", ".hidden", "a/b", "bad..name", ""):
                self.call(
                    "/secrets",
                    {"action": "create", "access": {"mode": "all"}, "name": bad_name, "content": "val"},
                    code=400,
                )
            self.call(
                "/secrets",
                {"action": "create", "access": {"mode": "all"}, "name": "empty-one", "content": ""},
                code=400,
            )

            # Delete works
            self.call("/secrets", {"action": "delete", "name": "signing.p12"})
            self.assertFalse(secrets_store.exists("signing.p12"))

    def test_global_grants_are_addressable_across_projects(self):
        first, second = [self.call("", {"name": name}, 201)["id"] for name in ("Website", "Staging")]
        chat = self.call(f"/{first}/chats", {"name": "Release"}, 201)["id"]
        secrets_store.set_secret("token", b"private-test-value")
        api.grant_chat_secret(first, chat, "token", minutes=15)
        api.grant_project_secret(second, "token")
        listing = self.call("/secrets")
        self.assertNotIn("private-test-value", json.dumps(listing))
        grants = {g["projectId"]: g for g in listing[0]["grants"]}
        self.assertEqual(grants[first]["chatName"], "Release")
        self.assertEqual(grants[first]["chatId"], chat)
        self.assertIsNone(grants[second]["expiresAt"])
        self.assertNotIn("chatId", grants[second])
        self.call(f"/{first}/secrets", dict(action="set_duration", name="token", scope="chat",
                                            chatId=chat, durationMinutes=60))
        changed = {g["projectId"]: g for g in self.call("/secrets")[0]["grants"]}
        self.assertGreater(changed[first]["expiresAt"], grants[first]["expiresAt"])
        self.assertEqual(changed[second], grants[second])
        self.call(f"/{first}/secrets", dict(action="revoke", name="token", scope="chat", chatId=chat))
        self.assertEqual(self.call("/secrets")[0]["grants"], [grants[second]])
        self.assertTrue(secrets_store.exists("token"))

        name = "deploy"
        self.enterContext(patch.object(scripts_store, "exists", return_value=True))
        self.enterContext(patch.object(scripts_store, "list_metadata", side_effect=lambda **kw: [dict(name=name)]))
        api.enable_project_script(first, name)
        api.enable_project_script(second, name, True)
        api.set_chat_script_auto_approve(second, "main", name, False)
        api.set_chat_script_auto_approve(first, "main", name, True, minutes=60)
        api.update_script_prefix(first, chat, name, ["staging"], exact=True, minutes=15)
        api.update_script_prefix(first, None, name, ["staging"])

        def rules():
            return {(g["projectId"], g.get("chatId"), g["kind"]): g for g in self.call("/scripts")[0]["grants"]}

        before = rules()
        self.assertEqual(len(before), 4)
        self.assertEqual(before[second, None, "all"]["exceptChats"], ["Hauptchat"])
        self.assertIsNone(before[first, None, "prefix"]["expiresAt"])
        exact = before[first, chat, "exact"]
        self.assertEqual(exact["args"], ["staging"])
        with patch.object(api.time, "time", return_value=exact["expiresAt"]):
            self.assertNotIn((first, chat, "exact"), rules())
        self.call(f"/{first}/scripts", dict(action="revoke_grant", name=name, kind="exact",
                                             args=exact["args"], chatId=chat))
        before.pop((first, chat, "exact"))
        self.assertEqual(rules(), before)
        self.call(f"/{second}/scripts", dict(action="set_duration", name=name, kind="all",
                                              args=[], durationMinutes=15))
        self.assertIsNotNone(rules()[second, None, "all"]["expiresAt"])
        self.assertFalse(api.script_auto_approve_info(api.projects()[second], "main", name)[0])

    def test_secret_visibility_and_creation(self):
        a, b = [self.call("", {"name": n}, 201)["id"] for n in ("web", "app")]
        policy = {"mode": "selected", "projectIds": [a]}
        create = dict(action="create", name="private", content="test-only")
        self.call("/secrets", dict(create, action="set"), 400)
        for access in (None, {}, {"mode": "selected"}, {"mode": "selected", "projectIds": ["missing"]},
                       {"mode": "scripts", "projectIds": [a]}, {"mode": "other"}):
            self.call("/secrets", dict(create, access=access), 400)
        self.call("/secrets", dict(create, access=policy))
        self.call("/secrets", dict(action="set", name="private", description="private description"))
        self.call("/secrets", dict(create, action="set", content="rotated"))
        self.assertEqual(self.call("/secrets")[0]["access"], policy)
        self.assertEqual(api.mcp_list_secrets(a)["available"][0]["name"], "private")
        self.assertNotIn("access", self.call(f"/{a}/secrets")["available"][0])
        self.assertEqual(api.mcp_list_secrets(b)["available"], [])
        self.assertEqual(self.call(f"/{b}/secrets")["available"], [])
        for scope in ("project", "chat"):
            self.call(f"/{b}/secrets", dict(action="grant", name="private", scope=scope, chatId="main"), 404)
        for name, access in (("private", {"mode": "all"}), ("new", policy), ("new", {"mode": "scripts"})):
            self.call(f"/{b}/secrets", dict(create, action="create_and_grant", name=name, access=access), 400)
        self.assertEqual(secrets_store.get_bytes("private"), b"rotated")
        self.assertFalse(secrets_store.exists("new"))
        with patch.object(api, "wait_for_answer", return_value={"action": "cancel"}) as prompt:
            self.assertEqual(api.mcp_request_secret(b, "main", True, "private", "test")["status"], "denied")
            prompt.assert_not_called()
            api.mcp_request_secret(b, "main", True, "new", "test")
            self.assertEqual(prompt.call_args.args[2]["secretRequest"]["available"], [])
        self.assertEqual(secrets_store.granted_map(["private"], pid=b), {})
        self.call(f"/{a}/secrets", dict(action="grant", name="private", scope="chat", chatId="main"))
        self.assertEqual(api.mcp_list_secrets(a)["granted"][0]["name"], "private")

    def test_restrict_while_chat_request_is_pending(self):
        pid = self.call("", {"name": "web"}, 201)["id"]
        secrets_store.set_secret("token", b"secret")
        ready = threading.Event()
        with patch.dict(api.active, {(pid, "main"): {}}), patch.object(api, "notify_push", side_effect=lambda *_: ready.set()), \
                ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(api.mcp_request_secret, pid, "main", True, "token", "test")
            try:
                self.assertTrue(ready.wait(3))
                form = api.active[pid, "main"]["question"]
                self.call("/secrets", dict(action="set_access", name="token", access={"mode": "scripts"}))
                self.assertEqual(future.result(timeout=3)["status"], "denied")
                with self.assertRaises(api.Conflict):
                    api.answer_question(pid, dict(action="accept", id=form["id"], chatId="main",
                                                  content=dict(mode="grant_existing", name="token")))
            finally:
                api.active[pid, "main"]["interrupt"] = True
        self.assertEqual(self.call("/secrets")[0]["grants"], [])

    def test_restrict_secret_revokes_chat_and_project_and_retries_vm_cleanup(self):
        a, b = [self.call("", {"name": n}, 201)["id"] for n in ("web", "app")]
        secrets_store.set_secret("legacy", b"test")
        self.assertEqual(self.call("/secrets")[0]["access"], {"mode": "all"})
        api.grant_project_secret(a, "legacy")
        api.grant_chat_secret(b, "main", "legacy", minutes=60)
        for p in api.projects().values():
            api.save(p, "running")
        change = dict(action="set_access", name="legacy")
        with patch.object(worker, "sync_secrets") as project, patch.object(worker, "sync_chat_secrets") as chat:
            chat.side_effect = OSError()
            self.call("/secrets", dict(change, access={"mode": "selected", "projectIds": [a]}))
            self.assertEqual(chat.call_args.args[-1], {})
            self.assertNotIn("legacy", json.dumps(self.call(f"/{b}/secrets")))
            self.assertEqual(self.call(f"/{a}/secrets")["granted"], ["legacy"])
            self.assertEqual(api.projects()[b]["secretExpiries"]["chat:main"]["legacy"], 0)
            chat.side_effect = None
            self.call("/secrets", dict(change, access={"mode": "scripts"}))
            self.assertEqual(project.call_args.args[-1], {})
            self.assertEqual(chat.call_count, 2)
            self.assertEqual(self.call("/secrets")[0]["grants"], [])
            self.assertEqual(api.mcp_list_secrets(a)["available"], [])
            self.call("/secrets", dict(change, access={"mode": "all"}))
            for pid in (a, b):
                self.assertEqual(api.mcp_list_secrets(pid)["granted"], [])
                self.assertNotIn("secretExpiries", api.projects()[pid])
        self.assertEqual(secrets_store.get_bytes("legacy"), b"test")

    def test_timed_secrets(self):
        pid = self.call("", {"name": "demo"}, 201)["id"]
        path = f"/{pid}/secrets"
        for scope in ("project", "chat"):
            payload = dict(action="create_and_grant", access={"mode": "all"}, name=scope, scope=scope,
                           chatId="main", content="value", durationMinutes=60)
            self.call(path, payload, 201)
        self.call(path, dict(action="grant", name="chat", durationMinutes=-1), 400)
        view = self.call(path)
        self.assertEqual(view["chatGranted"], ["chat"])
        self.assertEqual(view["granted"], ["project"])
        edit = dict(action="set_duration", name="chat", scope="chat", chatId="main")
        self.call(path, dict(edit, durationMinutes=15))
        updated = self.call(path)["secretExpiries"]
        self.assertEqual(updated["project"], view["secretExpiries"]["project"])
        self.assertLess(updated["chat:main"]["chat"], view["secretExpiries"]["chat:main"]["chat"])
        with patch.object(api.time, "time", return_value=time.time()+901):
            self.assertEqual(self.call(path)["chatGranted"], [])
            self.assertEqual(self.call(path)["granted"], ["project"])
            self.call(path, dict(edit, durationMinutes=0), 400)
        p = api.projects()[pid]
        api.save(p, "running")
        with patch.object(api.time, "time", return_value=time.time()+3601), \
                patch.object(worker, "sync_secrets") as project, \
                patch.object(worker, "sync_chat_secrets") as chat:
            self.assertEqual(api.chat_secret_names(p, "main"), [])
            self.assertEqual(api.project_secret_names(p), [])
            api.expire_secrets()
            self.assertEqual(project.call_args.args[-1], {})
            self.assertEqual(chat.call_args.args[-1], {})
        self.assertNotIn("secretExpiries", api.projects()[pid])
        self.assertEqual(self.call(path)["chatGranted"], [])
        self.assertEqual(self.call(path)["granted"], [])

    def test_project_secret_grant_revoke_and_sync(self):
        p = self.call("", {"name": "demo"}, 201)
        pid = p["id"]
        self.call(
            "/secrets",
            {"action": "create", "access": {"mode": "all"}, "name": "deploy.env", "content": "KEY=SECRET_VAL"},
        )

        # Grant while VM is off -> stored on project, no SSH sync yet
        with patch.object(worker, "sync_secrets") as sync:
            res = self.call(f"/{pid}/secrets", {"action": "grant", "name": "deploy.env"})
            self.assertEqual(res["granted"], ["deploy.env"])
            sync.assert_not_called()

        # Project view exposes secret metadata only
        view = self.call(f"/{pid}/secrets")
        self.assertEqual(view["granted"], ["deploy.env"])
        self.assertEqual(view["directory"], "/home/runner/.secrets")
        self.assertNotIn("SECRET_VAL", json.dumps(view))

        # Starting VM syncs granted secrets
        with patch.object(worker, "secret", return_value="tok"), patch.object(
            worker,
            "create",
            return_value={"id": 7, "public_net": {"ipv4": {"ip": "127.0.0.1"}}},
        ), patch.object(worker, "ready"), patch.object(worker, "sync_secrets") as sync:
            self.call(f"/{pid}/start", {})
            sync.assert_called_once()
            self.assertEqual(sync.call_args.args[1], {"deploy.env": b"KEY=SECRET_VAL"})

        # Creating and granting a new secret while VM is running syncs immediately
        with patch.object(worker, "sync_secrets") as sync:
            self.call(
                f"/{pid}/secrets",
                {
                    "action": "create_and_grant",
                    "access": {"mode": "selected", "projectIds": [pid]},
                    "name": "npm-token",
                    "description": "NPM",
                    "content": "npm_abc",
                    "encoding": "utf8",
                },
                code=201,
            )
            self.assertTrue(sync.called)
            self.assertEqual(
                sync.call_args.args[1],
                {"deploy.env": b"KEY=SECRET_VAL", "npm-token": b"npm_abc"},
            )

        # Revoking removes it and syncs immediately
        with patch.object(worker, "sync_secrets") as sync:
            res = self.call(f"/{pid}/secrets", {"action": "revoke", "name": "deploy.env"})
            self.assertEqual(res["granted"], ["npm-token"])
            sync.assert_called_once()
            self.assertEqual(sync.call_args.args[1], {"npm-token": b"npm_abc"})

        # Global delete revokes from running project and syncs empty set
        with patch.object(worker, "sync_secrets") as sync:
            self.call("/secrets", {"action": "delete", "name": "npm-token"})
            sync.assert_called_once()
            self.assertEqual(sync.call_args.args[1], {})
        self.assertEqual(self.call(f"/{pid}/secrets")["granted"], [])

    def test_mcp_secrets_list_and_interactive_approval(self):
        p = self.call("", {"name": "mcp-proj"}, 201)
        pid = p["id"]
        # Mark running in DB so sync_project_secrets executes
        proj = api.projects()[pid]
        proj["ip"] = "127.0.0.1"
        proj["instance"] = "inst1"
        api.save(proj, "running")

        self.call(
            "/secrets",
            {
                "action": "create", "access": {"mode": "all"},
                "name": "existing-token",
                "description": "Existing API token",
                "content": "SUPER_EXISTING_SECRET",
            },
        )

        prompt_ready = threading.Event()
        finish_turn = threading.Event()
        captured_session_params = {}
        captured_tunnel = {}

        class FakeProc:
            def __init__(self):
                self.stdin = io.StringIO()
                self._queue = []
                self._cond = threading.Condition()
                self._closed = False
                self._orig_write = self.stdin.write
                self.stdin.write = self._on_write
                self.stdin.flush = lambda: None
                self.stdin.close = self._close
                self.stdout = self

            def _close(self):
                with self._cond:
                    self._closed = True
                    self._cond.notify_all()

            def _push(self, obj):
                with self._cond:
                    self._queue.append(json.dumps(obj) + "\n")
                    self._cond.notify_all()

            def _on_write(self, data):
                self._orig_write(data)
                for line in data.splitlines():
                    if not line.strip():
                        continue
                    msg = json.loads(line)
                    method = msg.get("method")
                    if method == "initialize":
                        self._push(
                            {
                                "id": msg["id"],
                                "result": {
                                    "protocolVersion": 1,
                                    "agentCapabilities": {
                                        "mcpCapabilities": {"http": True}
                                    },
                                },
                            }
                        )
                    elif method == "session/new":
                        captured_session_params.update(msg["params"])
                        self._push({"id": msg["id"], "result": {"sessionId": "s1"}})
                    elif method == "session/prompt":
                        prompt_ready.set()
                        threading.Thread(
                            target=self._finish_later, args=(msg["id"],), daemon=True
                        ).start()
                return len(data)

            def _finish_later(self, req_id):
                finish_turn.wait(10)
                self._push({"id": req_id, "result": {"stopReason": "end_turn"}})
                self._close()

            def __iter__(self):
                return self

            def __next__(self):
                with self._cond:
                    while not self._queue and not self._closed:
                        self._cond.wait(0.2)
                    if self._queue:
                        return self._queue.pop(0)
                    raise StopIteration

            def wait(self, timeout=None):
                return 0

            def kill(self):
                self._close()

            def close(self):
                self._close()

        proc = FakeProc()

        def fake_connect(project, access, cid):
            captured_tunnel["value"] = project.get("mcp_tunnel")
            return proc

        synced_maps = []
        synced_chat_maps = []

        def fake_sync(project, mapping):
            synced_maps.append(dict(mapping))

        def fake_chat_sync(project, cid, mapping):
            synced_chat_maps.append((cid, dict(mapping)))

        with patch.object(api, "start"), patch.object(
            account, "access", return_value="tok"
        ), patch.object(worker, "connect", side_effect=fake_connect), patch.object(
            worker, "sync_secrets", side_effect=fake_sync
        ), patch.object(
            worker, "sync_chat_secrets", side_effect=fake_chat_sync
        ), ThreadPoolExecutor(max_workers=3) as pool:
            chat_future = pool.submit(
                self.call,
                f"/{pid}/chat",
                {"prompt": "Need secrets", "supportsQuestions": True},
            )
            self.assertTrue(prompt_ready.wait(5))

            # Verify MCP server config was passed to session/new
            servers = captured_session_params.get("mcpServers", [])
            self.assertEqual(len(servers), 1)
            self.assertEqual(servers[0]["type"], "http")
            self.assertEqual(servers[0]["name"], "ai_controller")
            auth_header = servers[0]["headers"][0]["value"]
            mcp_token = auth_header.removeprefix("Bearer ")
            _, local_port = captured_tunnel["value"]

            # Wrong bearer token is rejected
            self.mcp_call(local_port, "wrong-token", {"jsonrpc": "2.0", "id": 1, "method": "ping"}, code=401)

            # Initialize + tools/list
            init_res, headers = self.mcp_call(
                local_port,
                mcp_token,
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
            )
            self.assertEqual(init_res["result"]["protocolVersion"], "2025-03-26")
            self.assertEqual(init_res["result"]["serverInfo"]["name"], "ai_controller")
            self.assertIn("list_scripts", init_res["result"]["instructions"])
            self.assertIn("Mcp-Session-Id", headers)

            tools_res, _ = self.mcp_call(
                local_port,
                mcp_token,
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            )
            self.assertEqual(
                [t["name"] for t in tools_res["result"]["tools"]],
                ["list_secrets", "request_secret", "list_scripts", "run_script"],
            )

            # 1) list_secrets exposes names & descriptions only
            list_res, _ = self.mcp_call(
                local_port,
                mcp_token,
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "list_secrets", "arguments": {}},
                },
            )
            list_payload = json.loads(list_res["result"]["content"][0]["text"])
            self.assertEqual(list_payload["granted"], [])
            self.assertEqual(len(list_payload["available"]), 1)
            self.assertEqual(list_payload["available"][0]["name"], "existing-token")
            self.assertNotIn("SUPER_EXISTING_SECRET", json.dumps(list_res))

            # 2) request_secret for an existing server secret -> approve for this chat only (default scope)
            req1 = pool.submit(
                self.mcp_call,
                local_port,
                mcp_token,
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {
                        "name": "request_secret",
                        "arguments": {
                            "name": "existing-token",
                            "reason": "Authenticate API call",
                        },
                    },
                },
            )
            q = None
            for _ in range(100):
                q = (self.call()[0]["progress"] or {}).get("question")
                if q and q.get("secretRequest"):
                    break
                time.sleep(0.02)
            self.assertIsNotNone(q)
            self.assertTrue(q["secretRequest"]["exists"])
            self.assertEqual(q["secretRequest"]["name"], "existing-token")
            self.assertEqual(q["secretRequest"]["defaultScope"], "chat")
            self.assertEqual(
                q["secretRequest"]["chatTargetPath"],
                "/home/runner/.chat-secrets/main/existing-token",
            )
            self.assertEqual(
                q["secretRequest"]["projectTargetPath"],
                "/home/runner/.secrets/existing-token",
            )
            self.call(
                f"/{pid}/answer",
                {
                    "id": q["id"],
                    "chatId": "main",
                    "action": "accept",
                    "reason": "  Nur für den Test  ",
                    "content": {"mode": "grant_existing", "name": "existing-token"},
                },
            )
            res1, _ = req1.result(timeout=5)
            payload1 = json.loads(res1["result"]["content"][0]["text"])
            self.assertEqual(
                payload1,
                {
                    "reason": "Nur für den Test",
                    "status": "granted",
                    "name": "existing-token",
                    "scope": "chat",
                    "path": "/home/runner/.chat-secrets/main/existing-token",
                },
            )
            self.assertNotIn("SUPER_EXISTING_SECRET", json.dumps(res1))
            self.assertEqual(
                synced_chat_maps[-1],
                ("main", {"existing-token": b"SUPER_EXISTING_SECRET"}),
            )
            self.assertEqual(synced_maps, [])

            # 3) request_secret for a brand-new secret -> create inline & grant for whole project
            req2 = pool.submit(
                self.mcp_call,
                local_port,
                mcp_token,
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {
                        "name": "request_secret",
                        "arguments": {
                            "name": "brand-new-secret",
                            "reason": "Need new deploy key",
                        },
                    },
                },
            )
            q2 = None
            for _ in range(100):
                cand = (self.call()[0]["progress"] or {}).get("question")
                if cand and cand.get("secretRequest", {}).get("name") == "brand-new-secret":
                    q2 = cand
                    break
                time.sleep(0.02)
            self.assertIsNotNone(q2)
            self.assertFalse(q2["secretRequest"]["exists"])
            self.call(
                f"/{pid}/answer",
                {
                    "id": q2["id"],
                    "chatId": "main",
                    "action": "accept",
                    "content": {
                        "mode": "create_and_grant",
                        "access": {"mode": "selected", "projectIds": [pid]},
                        "name": "brand-new-secret",
                        "description": "Created inline",
                        "content": "INLINE_SECRET_VALUE_999",
                        "encoding": "utf8",
                        "scope": "project",
                    },
                },
            )
            res2, _ = req2.result(timeout=5)
            payload2 = json.loads(res2["result"]["content"][0]["text"])
            self.assertEqual(
                payload2,
                {
                    "status": "granted",
                    "name": "brand-new-secret",
                    "scope": "project",
                    "path": "/home/runner/.secrets/brand-new-secret",
                },
            )
            self.assertNotIn("INLINE_SECRET_VALUE_999", json.dumps(res2))
            self.assertEqual(
                secrets_store.get_bytes("brand-new-secret"), b"INLINE_SECRET_VALUE_999"
            )
            self.assertEqual(
                synced_maps[-1], {"brand-new-secret": b"INLINE_SECRET_VALUE_999"}
            )

            # 4) request_secret denied by user
            req3 = pool.submit(
                self.mcp_call,
                local_port,
                mcp_token,
                {
                    "jsonrpc": "2.0",
                    "id": 6,
                    "method": "tools/call",
                    "params": {
                        "name": "request_secret",
                        "arguments": {"name": "denied-one", "reason": "Test deny"},
                    },
                },
            )
            q3 = None
            for _ in range(100):
                cand = (self.call()[0]["progress"] or {}).get("question")
                if cand and cand.get("secretRequest", {}).get("name") == "denied-one":
                    q3 = cand
                    break
                time.sleep(0.02)
            self.assertIsNotNone(q3)
            self.call(
                f"/{pid}/answer",
                {"id": q3["id"], "chatId": "main", "action": "cancel"},
            )
            res3, _ = req3.result(timeout=5)
            payload3 = json.loads(res3["result"]["content"][0]["text"])
            self.assertEqual(payload3, {"status": "denied", "name": "denied-one"})

            finish_turn.set()
            chat_future.result(timeout=5)

            # After turn finishes, chat-scoped secrets are cleaned up from VM
            self.assertEqual(synced_chat_maps[-1], ("main", {}))

            # After turn finishes, MCP token is invalidated
            self.mcp_call(
                local_port,
                mcp_token,
                {"jsonrpc": "2.0", "id": 7, "method": "ping"},
                code=401,
            )

            # History records only decisions and NEVER secret values
            hist = self.call(f"/{pid}/history")
            hist_dump = json.dumps(hist)
            self.assertNotIn("SUPER_EXISTING_SECRET", hist_dump)
            self.assertNotIn("INLINE_SECRET_VALUE_999", hist_dump)
            decisions = [
                row["event"] for row in hist if "secretDecision" in row["event"]
            ]
            self.assertEqual(
                decisions,
                [
                    {
                        "secretDecision": "granted",
                        "secretName": "existing-token",
                        "secretScope": "chat",
                        "secretPath": "/home/runner/.chat-secrets/main/existing-token",
                    },
                    {
                        "secretDecision": "granted",
                        "secretName": "brand-new-secret",
                        "secretScope": "project",
                        "secretPath": "/home/runner/.secrets/brand-new-secret",
                    },
                    {"secretDecision": "denied", "secretName": "denied-one"},
                ],
            )

    def test_chat_scoped_secrets_lifecycle_isolation_and_cleanup(self):
        p = self.call("", {"name": "alpha"}, 201)
        pid = p["id"]
        p2 = self.call("", {"name": "beta"}, 201)
        pid2 = p2["id"]
        chat_a = self.call(f"/{pid}/chats", {"name": "Chat A"}, 201)["id"]
        chat_b = self.call(f"/{pid}/chats", {"name": "Chat B"}, 201)["id"]

        self.call(
            "/secrets",
            {"action": "create", "access": {"mode": "all"}, "name": "proj-sec", "content": "PROJECT_VAL"},
        )
        self.call(
            "/secrets",
            {"action": "create", "access": {"mode": "all"}, "name": "chat-only-sec", "content": "CHAT_A_VAL"},
        )
        self.call(
            "/secrets",
            {"action": "create", "access": {"mode": "all"}, "name": "other-sec", "content": "OTHER_VAL"},
        )

        # Grant proj-sec to whole project, chat-only-sec only to chat_a
        with patch.object(worker, "sync_secrets") as sync_proj, patch.object(
            worker, "sync_chat_secrets"
        ) as sync_chat:
            self.call(f"/{pid}/secrets", {"action": "grant", "scope": "project", "name": "proj-sec"})
            res = self.call(
                f"/{pid}/secrets",
                {"action": "grant", "scope": "chat", "chatId": chat_a, "name": "chat-only-sec"},
            )
            self.assertEqual(res["granted"], ["proj-sec"])
            self.assertEqual(res["chatGranted"], ["chat-only-sec"])
            self.assertEqual(res["chatGrants"], {chat_a: ["chat-only-sec"]})
            sync_proj.assert_not_called()
            sync_chat.assert_not_called()

        # Project view for chat_a vs chat_b isolates chatGranted properly
        view_a = self.call(f"/{pid}/secrets?chatId={chat_a}")
        self.assertEqual(view_a["granted"], ["proj-sec"])
        self.assertEqual(view_a["chatGranted"], ["chat-only-sec"])
        self.assertEqual(view_a["chatDirectory"], f"/home/runner/.chat-secrets/{chat_a}")

        view_b = self.call(f"/{pid}/secrets?chatId={chat_b}")
        self.assertEqual(view_b["granted"], ["proj-sec"])
        self.assertEqual(view_b["chatGranted"], [])
        self.assertEqual(view_b["chatGrants"], {chat_a: ["chat-only-sec"]})

        # MCP list_secrets shows chat-only-sec as granted ONLY to chat_a, not chat_b
        mcp_a = api.mcp_list_secrets(pid, chat_a)
        self.assertEqual(
            [(g["name"], g["scope"], g["path"]) for g in mcp_a["granted"]],
            [
                ("chat-only-sec", "chat", f"/home/runner/.chat-secrets/{chat_a}/chat-only-sec"),
                ("proj-sec", "project", "/home/runner/.secrets/proj-sec"),
            ],
        )
        self.assertEqual([a["name"] for a in mcp_a["available"]], ["other-sec"])

        mcp_b = api.mcp_list_secrets(pid, chat_b)
        self.assertEqual(
            [(g["name"], g["scope"], g["path"]) for g in mcp_b["granted"]],
            [("proj-sec", "project", "/home/runner/.secrets/proj-sec")],
        )
        self.assertEqual(
            [a["name"] for a in mcp_b["available"]], ["chat-only-sec", "other-sec"]
        )

        # Global server secrets listing shows chat usage alongside project usage
        all_sec = {item["name"]: item for item in self.call("/secrets")}
        self.assertEqual(all_sec["proj-sec"]["projects"], [{"id": pid, "name": "alpha"}])
        self.assertEqual(all_sec["proj-sec"]["chats"], [])
        self.assertEqual(all_sec["chat-only-sec"]["projects"], [])
        self.assertEqual(
            all_sec["chat-only-sec"]["chats"],
            [{"projectId": pid, "projectName": "alpha", "chatId": chat_a, "chatName": "Chat A"}],
        )

        # Public project listing includes per-chat secrets array
        pub = next(item for item in self.call() if item["id"] == pid)
        self.assertEqual(pub["secrets"], ["proj-sec"])
        pub_chats = {c["id"]: c for c in pub["chats"]}
        self.assertEqual(pub_chats[chat_a]["secrets"], ["chat-only-sec"])
        self.assertEqual(pub_chats[chat_b]["secrets"], [])

        # Starting VM syncs ONLY project-wide secrets, NOT chat-only secrets
        with patch.object(worker, "secret", return_value="tok"), patch.object(
            worker,
            "create",
            return_value={"id": 11, "public_net": {"ipv4": {"ip": "127.0.0.1"}}},
        ), patch.object(worker, "ready"), patch.object(
            worker, "sync_secrets"
        ) as sync_proj, patch.object(
            worker, "sync_chat_secrets"
        ) as sync_chat:
            self.call(f"/{pid}/start", {})
            sync_proj.assert_called_once()
            self.assertEqual(sync_proj.call_args.args[1], {"proj-sec": b"PROJECT_VAL"})
            sync_chat.assert_not_called()

        # Helper minimal fake ACP process for a quick turn
        def make_quick_proc():
            class QuickProc:
                def __init__(self):
                    self.stdin = io.StringIO()
                    self._q = []
                    self._cond = threading.Condition()
                    self._closed = False
                    self._orig = self.stdin.write
                    self.stdin.write = self._on_write
                    self.stdin.flush = lambda: None
                    self.stdin.close = self._close
                    self.stdout = self

                def _close(self):
                    with self._cond:
                        self._closed = True
                        self._cond.notify_all()

                def _push(self, obj):
                    with self._cond:
                        self._q.append(json.dumps(obj) + "\n")
                        self._cond.notify_all()

                def _on_write(self, data):
                    self._orig(data)
                    for line in data.splitlines():
                        if not line.strip():
                            continue
                        msg = json.loads(line)
                        m = msg.get("method")
                        if m == "initialize":
                            self._push({"id": msg["id"], "result": {"protocolVersion": 1}})
                        elif m == "session/new":
                            self._push({"id": msg["id"], "result": {"sessionId": "s-chat"}})
                        elif m == "session/prompt":
                            self._push({"id": msg["id"], "result": {"stopReason": "end_turn"}})
                            self._close()
                    return len(data)

                def __iter__(self):
                    return self

                def __next__(self):
                    with self._cond:
                        while not self._q and not self._closed:
                            self._cond.wait(0.2)
                        if self._q:
                            return self._q.pop(0)
                        raise StopIteration

                def wait(self, timeout=None):
                    return 0

                def kill(self):
                    self._close()

                def close(self):
                    self._close()

            return QuickProc()

        # Running a turn in Chat A syncs chat-only-sec before connect, and clears it on exit
        chat_sync_calls = []
        with patch.object(api, "start"), patch.object(
            account, "access", return_value="tok"
        ), patch.object(worker, "connect", side_effect=lambda *a, **kw: make_quick_proc()), patch.object(
            worker,
            "sync_chat_secrets",
            side_effect=lambda proj, cid, mapping: chat_sync_calls.append((cid, dict(mapping))),
        ):
            self.call(f"/{pid}/chat", {"prompt": "Hello A", "chatId": chat_a})
        self.assertEqual(
            chat_sync_calls,
            [
                (chat_a, {"chat-only-sec": b"CHAT_A_VAL"}),
                (chat_a, {}),
            ],
        )

        # Running a turn in Chat B does NOT sync chat_a's secret at all
        chat_sync_calls.clear()
        with patch.object(api, "start"), patch.object(
            account, "access", return_value="tok"
        ), patch.object(worker, "connect", side_effect=lambda *a, **kw: make_quick_proc()), patch.object(
            worker,
            "sync_chat_secrets",
            side_effect=lambda proj, cid, mapping: chat_sync_calls.append((cid, dict(mapping))),
        ):
            self.call(f"/{pid}/chat", {"prompt": "Hello B", "chatId": chat_b})
        self.assertEqual(chat_sync_calls, [])

        # Forking Chat A does NOT inherit chat-only-sec
        forked = self.call(f"/{pid}/fork", {"chatId": chat_a}, 201)
        self.assertEqual(
            self.call(f"/{pid}/secrets?chatId={forked['id']}")["chatGranted"], []
        )

        # Creating a secret scoped to chat_b via create_and_grant works
        created_chat_sec = self.call(
            f"/{pid}/secrets",
            {
                "action": "create_and_grant",
                "access": {"mode": "selected", "projectIds": [pid]},
                "scope": "chat",
                "chatId": chat_b,
                "name": "chat-b-temp",
                "content": "TEMP_B",
                "encoding": "utf8",
            },
            code=201,
        )
        self.assertEqual(created_chat_sec["scope"], "chat")
        self.assertEqual(created_chat_sec["chatGranted"], ["chat-b-temp"])
        self.assertNotIn("chat-b-temp", created_chat_sec["granted"])

        # Promoting chat-b-temp to project scope clears redundant chat-only entry
        with patch.object(worker, "sync_secrets") as sync_proj:
            promoted = self.call(
                f"/{pid}/secrets",
                {"action": "grant", "scope": "project", "name": "chat-b-temp"},
            )
            self.assertIn("chat-b-temp", promoted["granted"])
            self.assertNotIn(chat_b, promoted["chatGrants"])
            sync_proj.assert_called_once()

        # Moving Chat A to another project drops its chat-only secrets (least privilege)
        moved = self.call(f"/{pid}/move", {"chatId": chat_a, "targetProjectId": pid2})
        self.assertEqual(
            self.call(f"/{pid2}/secrets?chatId={moved['chatId']}")["chatGranted"], []
        )
        self.assertNotIn(chat_a, self.call(f"/{pid}/secrets")["chatGrants"])

        # Global delete removes secret from chatSecrets as well
        self.call(
            f"/{pid}/secrets",
            {"action": "grant", "scope": "chat", "chatId": "main", "name": "other-sec"},
        )
        self.assertEqual(
            self.call(f"/{pid}/secrets?chatId=main")["chatGranted"], ["other-sec"]
        )
        self.call("/secrets", {"action": "delete", "name": "other-sec"})
        self.assertEqual(self.call(f"/{pid}/secrets?chatId=main")["chatGranted"], [])

        # Unknown chatId or invalid scope rejected cleanly
        self.call(f"/{pid}/secrets?chatId=deadbeef0000", code=404)
        self.call(f"/{pid}/secrets?chatId=nonexistent", code=400)
        self.call(
            f"/{pid}/secrets",
            {"action": "grant", "scope": "invalid", "name": "proj-sec"},
            code=400,
        )
        self.call(
            f"/{pid}/secrets",
            {"action": "grant", "scope": "chat", "chatId": "../etc", "name": "proj-sec"},
            code=400,
        )

    def test_files_live_and_preview_kinds(self):
        p = self.call("", {"name": "files-proj"}, 201)
        pid = p["id"]
        proj = api.projects()[pid]
        proj["snapshot"] = {
            "path": "ai-projects/p/snap",
            "files": {
                "README.md": {"sha256": "a", "size": 12},
                "src/app.py": {"sha256": "b", "size": 20},
                "img/pic.png": {"sha256": "c", "size": 8},
                "bin/data.bin": {"sha256": "d", "size": 6},
                "big.txt": {"sha256": "e", "size": api.PREVIEW_TEXT_MAX + 50},
                "huge.png": {"sha256": "f", "size": api.PREVIEW_IMAGE_MAX + 10},
            },
        }
        api.save(proj, "off")

        # Legacy /files returns flat dict
        self.assertEqual(self.call(f"/{pid}/files"), proj["snapshot"]["files"])
        # ?live=1 while off returns snapshot wrapper
        wrapped = self.call(f"/{pid}/files?live=1")
        self.assertEqual(wrapped["source"], "snapshot")
        self.assertIn("README.md", wrapped["files"])

        fake_contents = {
            "README.md": (b"# Hello\nWorld", 13),
            "src/app.py": (b"print('hi')\n", 12),
            "img/pic.png": (b"\x89PNG\r\n\x1a\n", 8),
            "bin/data.bin": (b"\x00\x01\x02\x03\x04\x05", 6),
            "big.txt": (("ä" * (api.PREVIEW_TEXT_MAX // 2 + 20)).encode("utf-8")[: api.PREVIEW_TEXT_MAX + 10], api.PREVIEW_TEXT_MAX + 50),
            "huge.png": (b"\x89PNG\r\n\x1a\n", api.PREVIEW_IMAGE_MAX + 10),
        }

        def fake_storage_read(snap, name, max_bytes=None):
            data, size = fake_contents[name]
            return (data if max_bytes is None else data[:max_bytes]), size

        with patch.object(storage, "read_file", side_effect=fake_storage_read):
            md = self.call(f"/{pid}/file?path=README.md&source=snapshot")
            self.assertEqual(md["kind"], "markdown")
            self.assertEqual(md["content"], "# Hello\nWorld")

            py = self.call(f"/{pid}/file?path=src/app.py&source=snapshot")
            self.assertEqual(py["kind"], "text")
            self.assertEqual(py["content"], "print('hi')\n")

            img = self.call(f"/{pid}/file?path=img/pic.png&source=snapshot")
            self.assertEqual(img["kind"], "image")
            self.assertEqual(img["mime"], "image/png")
            self.assertEqual(base64.b64decode(img["content"]), b"\x89PNG\r\n\x1a\n")

            binary = self.call(f"/{pid}/file?path=bin/data.bin&source=snapshot")
            self.assertEqual(binary["kind"], "binary")
            self.assertIsNone(binary["content"])

            big = self.call(f"/{pid}/file?path=big.txt&source=snapshot")
            self.assertEqual(big["kind"], "text")
            self.assertTrue(big["truncated"])
            self.assertTrue(big["content"].startswith("ä"))

            huge = self.call(f"/{pid}/file?path=huge.png&source=snapshot")
            self.assertEqual(huge["kind"], "too_large")

            # Traversal rejected
            for bad in ("../etc/passwd", ".git/config", "/etc/passwd"):
                self.call(
                    f"/{pid}/file?path={urllib.parse.quote(bad)}&source=snapshot",
                    code=400,
                )

        # Live files when VM is running
        proj = api.projects()[pid]
        proj["ip"] = "127.0.0.1"
        proj["instance"] = "inst2"
        api.save(proj, "running")
        with patch.object(
            worker,
            "list_workspace_files",
            return_value={"files": {"live.txt": {"size": 5, "mtime": 100}}, "truncated": False},
        ), patch.object(
            worker, "read_workspace_file", return_value=(b"hello", 5)
        ):
            live_list = self.call(f"/{pid}/files?live=1")
            self.assertEqual(live_list["source"], "live")
            self.assertIn("live.txt", live_list["files"])

            live_pv = self.call(f"/{pid}/file?path=live.txt&source=live")
            self.assertEqual(live_pv["kind"], "text")
            self.assertEqual(live_pv["content"], "hello")

    def test_files_worktree_scoping_snapshot_live_and_list_script(self):
        import subprocess
        import sys

        p = self.call("", {"name": "wt-files"}, 201)
        pid = p["id"]
        proj = api.projects()[pid]
        proj["snapshot"] = {
            "path": "ai-projects/p/snap-wt",
            "files": {
                "README.md": {"sha256": "a", "size": 10},
                "src/main.py": {"sha256": "b", "size": 20},
                "worktrees/aaaa1111/src/feature.py": {"sha256": "c", "size": 30},
                "worktrees/bbbb2222/docs/notes.md": {"sha256": "d", "size": 40},
            },
        }
        api.save(proj, "off")

        # Snapshot scoped to main excludes worktrees/
        main_res = self.call(f"/{pid}/files?live=1&scope=main")
        self.assertEqual(main_res["source"], "snapshot")
        self.assertEqual(main_res["scope"], "main")
        self.assertEqual(sorted(main_res["files"]), ["README.md", "src/main.py"])
        self.assertEqual(main_res["worktrees"], ["aaaa1111", "bbbb2222"])

        # Snapshot scoped to a single worktree returns only that worktree's files + full worktree list
        wt_res = self.call(f"/{pid}/files?live=1&scope=aaaa1111")
        self.assertEqual(wt_res["scope"], "aaaa1111")
        self.assertEqual(list(wt_res["files"]), ["worktrees/aaaa1111/src/feature.py"])
        self.assertEqual(wt_res["worktrees"], ["aaaa1111", "bbbb2222"])

        # Snapshot scoped to nonexistent worktree returns empty files + full worktree list
        empty_wt = self.call(f"/{pid}/files?live=1&scope=cccc3333")
        self.assertEqual(empty_wt["files"], {})
        self.assertEqual(empty_wt["worktrees"], ["aaaa1111", "bbbb2222"])

        # Snapshot scoped to all returns everything
        all_res = self.call(f"/{pid}/files?live=1&scope=all")
        self.assertEqual(len(all_res["files"]), 4)
        self.assertEqual(all_res["worktrees"], ["aaaa1111", "bbbb2222"])

        # Invalid scope rejected with 400
        for bad in ("../etc", ".git", "a/b", ".hidden"):
            self.call(
                f"/{pid}/files?live=1&scope={urllib.parse.quote(bad)}",
                code=400,
            )

        # Live VM passes scope to worker.list_workspace_files
        proj = api.projects()[pid]
        proj["ip"] = "127.0.0.1"
        proj["instance"] = "inst-wt"
        api.save(proj, "running")
        with patch.object(
            worker,
            "list_workspace_files",
            return_value={
                "files": {"worktrees/aaaa1111/app.py": {"size": 12, "mtime": 50}},
                "truncated": False,
                "worktrees": ["aaaa1111", "bbbb2222"],
            },
        ) as list_mock:
            live_wt = self.call(f"/{pid}/files?live=1&scope=aaaa1111")
            list_mock.assert_called_once_with(proj, scope="aaaa1111")
            self.assertEqual(live_wt["scope"], "aaaa1111")
            self.assertEqual(live_wt["worktrees"], ["aaaa1111", "bbbb2222"])
            self.assertEqual(list(live_wt["files"]), ["worktrees/aaaa1111/app.py"])

        # Verify worker.LIST_FILES script directly against a real directory layout
        with tempfile.TemporaryDirectory() as root_dir:
            root = Path(root_dir)
            (root / "workspace/src").mkdir(parents=True)
            (root / "workspace/src/main.py").write_text("main")
            (root / "worktrees/aaaa1111/src").mkdir(parents=True)
            (root / "worktrees/aaaa1111/src/feat.py").write_text("feat")
            (root / "worktrees/bbbb2222").mkdir(parents=True)
            (root / "worktrees/bbbb2222/other.txt").write_text("other")

            def run_list(*args):
                out = subprocess.check_output(
                    [sys.executable, "-I", "-c", worker.LIST_FILES, *args],
                    cwd=root,
                    text=True,
                )
                return json.loads(out)

            r_main = run_list("5000", "main")
            self.assertEqual(list(r_main["files"]), ["src/main.py"])
            self.assertEqual(r_main["worktrees"], ["aaaa1111", "bbbb2222"])

            r_wt = run_list("5000", "aaaa1111")
            self.assertEqual(list(r_wt["files"]), ["worktrees/aaaa1111/src/feat.py"])
            self.assertEqual(r_wt["worktrees"], ["aaaa1111", "bbbb2222"])

            r_missing = run_list("5000", "deadbeef")
            self.assertEqual(r_missing["files"], {})
            self.assertEqual(r_missing["worktrees"], ["aaaa1111", "bbbb2222"])

            r_all = run_list("5000", "all")
            self.assertEqual(
                sorted(r_all["files"]),
                [
                    "src/main.py",
                    "worktrees/aaaa1111/src/feat.py",
                    "worktrees/bbbb2222/other.txt",
                ],
            )

    def test_declarative_scripts_readonly_api_and_controller_execution_with_redaction(self):
        # Create bound secrets (NOT granted to any project!)
        self.call(
            "/secrets",
            {
                "action": "create", "access": {"mode": "scripts"},
                "name": "deploy-token",
                "description": "Prod deploy token",
                "content": "tok_SUPER_SECRET_DEPLOY_999\n",
            },
        )
        self.call(
            "/secrets",
            {
                "action": "create", "access": {"mode": "scripts"},
                "name": "deploy.env",
                "content": 'API_KEY="env_secret_value_abc"\nOTHER=plain_secret_xyz\n',
            },
        )

        # Declarative NixOS scripts via AI_SCRIPTS
        script_code = """#!/bin/sh
set -eu
echo "ARG1=$1"
echo "TARGET=$AI_TARGET"
echo "PROJ=$AI_PROJECT_ID"
echo "CRED_DIR=${CREDENTIALS_DIRECTORY:-UNSET}"
echo "SBOX=${STORAGE_BOX:-UNSET}"
file_val=$(tr -d '\\n' < "$AI_SECRETS_DIR/deploy-token")
test "$file_val" = "$AI_SECRET_DEPLOY_TOKEN"
echo "LEAK_RAW=$AI_SECRET_DEPLOY_TOKEN"
echo "LEAK_B64=$(printf '%s' "$AI_SECRET_DEPLOY_TOKEN" | base64 | tr -d '\\n')"
echo "LEAK_ENV=env_secret_value_abc"
echo "ERR_LEAK=plain_secret_xyz" >&2
"""
        ro_file = self.tmp / "ro-scripts.json"
        ro_file.write_text(
            json.dumps(
                {
                    "nix-deploy": {
                        "description": "Read-only Nix deploy",
                        "target": "controller",
                        "secrets": ["deploy-token"],
                        "timeout": 60,
                        "content": "#!/bin/sh\necho nix-ok \"$1\"\n",
                    },
                    "deploy-prod": {
                        "description": "Deploy production",
                        "target": "controller",
                        "secrets": ["deploy-token", "deploy.env"],
                        "timeout": 30,
                        "content": script_code,
                    },
                }
            ),
            encoding="utf-8",
        )

        with patch.dict(
            os.environ,
            {
                "AI_SCRIPTS": str(ro_file),
                "CREDENTIALS_DIRECTORY": "/should/never/leak",
                "STORAGE_BOX": "u999@secret.box",
            },
        ):
            listed = self.call("/scripts")
            self.assertEqual([s["name"] for s in listed], ["deploy-prod", "nix-deploy"])
            self.assertTrue(all(s["readonly"] for s in listed))

            # Creating, editing, or deleting scripts via API is strictly forbidden (403)
            self.call(
                "/scripts",
                {"action": "set", "name": "new-script", "content": "echo hi"},
                code=403,
            )
            self.call(
                "/scripts",
                {"action": "set", "name": "nix-deploy", "content": "echo hacked"},
                code=403,
            )
            self.call("/scripts", {"action": "delete", "name": "nix-deploy"}, code=403)

            # Create project (no secrets granted to project!)
            p = self.call("", {"name": "web-app"}, 201)
            pid = p["id"]
            self.assertEqual(self.call(f"/{pid}/secrets")["granted"], [])

            # Inline create_and_enable via project API is also forbidden (403)
            self.call(
                f"/{pid}/scripts",
                {
                    "action": "create_and_enable",
                    "name": "inline-script",
                    "content": "echo nope",
                },
                code=403,
            )

            # Cannot run unassigned script
            self.call(
                f"/{pid}/scripts",
                {"action": "run", "name": "deploy-prod"},
                code=403,
            )

            # Enable declarative script and run manually even while VM is off (controller target)
            en = self.call(
                f"/{pid}/scripts",
                {"action": "enable", "name": "deploy-prod", "autoApprove": False},
            )
            self.assertEqual(en["enabled"], [{"name": "deploy-prod", "autoApprove": False}])

            res = self.call(
                f"/{pid}/scripts",
                {"action": "run", "name": "deploy-prod", "args": ["release-42"]},
            )
            self.assertEqual(res["exitCode"], 0)
            self.assertFalse(res["timedOut"])
            self.assertIn("ARG1=release-42", res["stdout"])
            self.assertIn("TARGET=controller", res["stdout"])
            self.assertIn(f"PROJ={pid}", res["stdout"])
            # Controller credentials never leaked into script env
            self.assertIn("CRED_DIR=UNSET", res["stdout"])
            self.assertIn("SBOX=UNSET", res["stdout"])
            # Bound secrets were available to script AND redacted from stdout/stderr
            self.assertIn("LEAK_RAW=[REDACTED]", res["stdout"])
            self.assertIn("LEAK_B64=[REDACTED]", res["stdout"])
            self.assertIn("LEAK_ENV=[REDACTED]", res["stdout"])
            self.assertIn("ERR_LEAK=[REDACTED]", res["stderr"])
            dump = json.dumps(res)
            for forbidden in (
                "tok_SUPER_SECRET_DEPLOY_999",
                "env_secret_value_abc",
                "plain_secret_xyz",
            ):
                self.assertNotIn(forbidden, dump)

            # Project still has ZERO granted secrets
            self.assertEqual(self.call(f"/{pid}/secrets")["granted"], [])

            # Disabling removes assignment
            self.call(f"/{pid}/scripts", {"action": "disable", "name": "deploy-prod"})
            self.assertEqual(self.call(f"/{pid}/scripts")["enabled"], [])

    def test_secrets_list_includes_associated_projects_and_scripts(self):
        p = self.call("", {"name": "alpha-proj"}, 201)
        pid = p["id"]
        for name, val in (
            ("both-secret", "val-both"),
            ("script-only", "val-script"),
            ("project-only", "val-project"),
            ("unused-secret", "val-unused"),
        ):
            self.call("/secrets", {"action": "create", "access": {"mode": "all"}, "name": name, "content": val})

        self.call(f"/{pid}/secrets", {"action": "grant", "name": "both-secret"})
        self.call(f"/{pid}/secrets", {"action": "grant", "name": "project-only"})

        scripts_file = self.tmp / "assoc-scripts.json"
        scripts_file.write_text(
            json.dumps(
                {
                    "zeta-deploy": {
                        "target": "worker",
                        "secrets": ["both-secret", "script-only"],
                        "content": "#!/bin/sh\necho z\n",
                    },
                    "alpha-check": {
                        "target": "controller",
                        "secrets": ["both-secret"],
                        "content": "#!/bin/sh\necho a\n",
                    },
                }
            ),
            encoding="utf-8",
        )

        with patch.dict(os.environ, {"AI_SCRIPTS": str(scripts_file)}):
            server_items = {item["name"]: item for item in self.call("/secrets")}
            self.assertEqual(
                server_items["both-secret"]["projects"],
                [{"id": pid, "name": "alpha-proj"}],
            )
            self.assertEqual(
                server_items["both-secret"]["scripts"],
                [
                    {"name": "alpha-check", "target": "controller"},
                    {"name": "zeta-deploy", "target": "worker"},
                ],
            )
            self.assertEqual(server_items["script-only"]["projects"], [])
            self.assertEqual(
                server_items["script-only"]["scripts"],
                [{"name": "zeta-deploy", "target": "worker"}],
            )
            self.assertEqual(
                server_items["project-only"]["projects"],
                [{"id": pid, "name": "alpha-proj"}],
            )
            self.assertEqual(server_items["project-only"]["scripts"], [])
            self.assertEqual(server_items["unused-secret"]["projects"], [])
            self.assertEqual(server_items["unused-secret"]["scripts"], [])

            # Project secrets view also annotates available secrets with associated scripts
            proj_view = self.call(f"/{pid}/secrets")
            proj_avail = {item["name"]: item for item in proj_view["available"]}
            self.assertEqual(
                proj_avail["both-secret"]["scripts"],
                [
                    {"name": "alpha-check", "target": "controller"},
                    {"name": "zeta-deploy", "target": "worker"},
                ],
            )
            self.assertEqual(
                proj_avail["script-only"]["scripts"],
                [{"name": "zeta-deploy", "target": "worker"}],
            )
            self.assertEqual(proj_avail["project-only"]["scripts"], [])

            # MCP list_secrets must NOT expose controller script bindings to the agent
            mcp_view = api.mcp_list_secrets(pid)
            for group in ("granted", "available"):
                for entry in mcp_view[group]:
                    self.assertNotIn("scripts", entry)
            self.assertNotIn("alpha-check", json.dumps(mcp_view))
            self.assertNotIn("zeta-deploy", json.dumps(mcp_view))

    def test_script_sandbox_bwrap_closure_and_path_validation(self):
        # Validators accept clean values and reject sensitive/malformed ones
        self.assertEqual(scripts_store.parse_memory_bytes("256M"), 256 * 1024 * 1024)
        self.assertEqual(scripts_store.parse_memory_bytes("2G"), 2 * 1024 ** 3)
        self.assertEqual(scripts_store.format_cpu_max("50%"), "50000 100000")
        self.assertEqual(scripts_store.format_cpu_max("200%"), "200000 100000")
        self.assertEqual(scripts_store.validate_tasks_max(64), 64)

        for bad_mem in ("0M", "1M", "abc", "512MB", "-5M"):
            with self.assertRaises(ValueError, msg=bad_mem):
                scripts_store.parse_memory_bytes(bad_mem)
        for bad_cpu in ("0%", "abc", "50", "99999%"):
            with self.assertRaises(ValueError, msg=bad_cpu):
                scripts_store.format_cpu_max(bad_cpu)
        for bad_tasks in (0, -1, True, "10", 100000):
            with self.assertRaises(ValueError, msg=str(bad_tasks)):
                scripts_store.validate_tasks_max(bad_tasks)
        for bad_path in (
            "relative/path",
            "/",
            "/tmp/../etc",
            "/var/lib/ai-controller/.state",
            "/var/lib/ai-controller/.state/secrets/foo",
            "/run/credentials",
            "/run/credentials/ai-controller.service",
            str(self.tmp),
            str(self.tmp / "secrets"),
        ):
            with self.assertRaises(ValueError, msg=bad_path):
                scripts_store.validate_host_paths([bad_path])
        for bad_store in ("/etc/passwd", "/nix/store/a/b", "/nix/store/.."):
            with self.assertRaises(ValueError, msg=bad_store):
                scripts_store.validate_store_paths([bad_store])

        # 1) Additive empty-root closure sandbox + offline (--unshare-net) + defense-in-depth masking
        run_root = self.tmp / "run-bwrap"
        work_dir = run_root / "work"
        work_dir.mkdir(parents=True)
        store_paths = [
            "/nix/store/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa-bash-5.2",
            "/nix/store/bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb-coreutils-9.5",
        ]
        offline_script = {
            "name": "offline-check",
            "sandbox": True,
            "network": False,
            "nixDaemon": False,
            "storePaths": store_paths,
            "shell": store_paths[0] + "/bin/sh",
            "envBin": store_paths[1] + "/bin/env",
            "readPaths": ["/run/ai-controller-deploy/status"],
            "writePaths": ["/var/lib/ai-controller"],
        }
        argv = scripts_store._build_bwrap_command(
            "/nix/store/cccc-bwrap/bin/bwrap",
            offline_script,
            tmp_root=run_root,
            work_dir=work_dir,
            inner_cmd=["/bin/sh", str(run_root / "script")],
            trigger_socket="/tmp/trig.sock",
        )
        self.assertEqual(argv[0], "/nix/store/cccc-bwrap/bin/bwrap")
        self.assertIn("--unshare-net", argv)
        self.assertIn("--unshare-pid", argv)
        self.assertIn("--die-with-parent", argv)
        # Empty root + exact store paths only (no whole /nix/store)
        tmpfs_idx = argv.index("--tmpfs")
        self.assertEqual(argv[tmpfs_idx + 1], "/")
        self.assertNotIn("/nix/store", [argv[i + 1] for i in range(len(argv) - 1) if argv[i] == "--ro-bind"])
        for sp in store_paths:
            self.assertIn(sp, argv)
        self.assertNotIn("/etc/resolv.conf", argv)
        # Defense-in-depth: writePaths=/var/lib/ai-controller must be followed by --tmpfs /var/lib/ai-controller/.state
        wb_idx = argv.index("/var/lib/ai-controller")
        mask_idx = argv.index("/var/lib/ai-controller/.state")
        self.assertGreater(mask_idx, wb_idx)
        self.assertEqual(argv[mask_idx - 1], "--tmpfs")
        # Unix trigger socket is bind-mounted into tmp_root for offline ai-chat
        self.assertIn(str(run_root / "trigger.sock"), argv)

        # 2) Opt-in nixDaemon + network + caBundle
        nix_script = {
            "name": "server-update",
            "sandbox": True,
            "network": True,
            "nixDaemon": True,
            "storePaths": [],
            "shell": store_paths[0] + "/bin/sh",
            "caBundle": "/nix/store/dddddddddddddddddddddddddddddddd-nss-cacert/etc/ssl/certs/ca-bundle.crt",
            "readPaths": [],
            "writePaths": [],
        }
        argv_nix = scripts_store._build_bwrap_command(
            "/nix/store/cccc-bwrap/bin/bwrap",
            nix_script,
            tmp_root=run_root,
            work_dir=work_dir,
            inner_cmd=["/bin/sh", str(run_root / "script")],
        )
        self.assertNotIn("--unshare-net", argv_nix)
        self.assertIn("/nix/var/nix/daemon-socket", argv_nix)
        self.assertIn("/etc/nix", argv_nix)
        # NixOS: /etc/nix/nix.conf is a symlink into /etc/static/nix, so it must be mounted too.
        self.assertIn("/etc/static/nix", argv_nix)
        self.assertNotIn("/etc/static/nix", argv)
        # /nix uses a dedicated tmpfs remounted read-only after child mounts so /nix/var/nix
        # is never mistaken for a writable local store while daemon-socket stays usable.
        nix_tmpfs_idx = next(
            i for i in range(len(argv_nix) - 1) if argv_nix[i] == "--tmpfs" and argv_nix[i + 1] == "/nix"
        )
        nix_store_idx = next(
            i for i in range(len(argv_nix) - 1) if argv_nix[i] == "--ro-bind" and argv_nix[i + 1] == "/nix/store"
        )
        sock_idx = argv_nix.index("/nix/var/nix/daemon-socket")
        remount_idx = next(
            i for i in range(len(argv_nix) - 1) if argv_nix[i] == "--remount-ro" and argv_nix[i + 1] == "/nix"
        )
        self.assertLess(nix_tmpfs_idx, nix_store_idx)
        self.assertLess(nix_store_idx, sock_idx)
        self.assertLess(sock_idx, remount_idx)
        self.assertNotIn("--remount-ro", argv)
        self.assertIn("/etc/resolv.conf", argv_nix)
        self.assertIn("/etc/ssl/certs/ca-certificates.crt", argv_nix)

        # 3) Strict enforcement when AI_BWRAP or storePaths is set without executable bwrap
        with patch.dict(os.environ, {"AI_BWRAP": str(self.tmp / "missing-bwrap")}):
            with self.assertRaises(RuntimeError):
                scripts_store.run_on_controller(
                    {"name": "strict-s", "content": "echo hi\n", "sandbox": True},
                    {},
                )

        # 4) End-to-end fake bwrap execution verifies env, PATH, caBundle, and AI_TRIGGER_SOCKET
        fake_bwrap = self.tmp / "fake-bwrap"
        fake_bwrap.write_text(
            "#!/bin/sh\n"
            "args=''\n"
            "while [ $# -gt 0 ]; do\n"
            "  if [ \"$1\" = \"--\" ]; then shift; break; fi\n"
            "  args=\"$args $1\"\n"
            "  shift\n"
            "done\n"
            "echo \"BWRAP_ARGS=$args\"\n"
            "exec \"$@\"\n",
            encoding="utf-8",
        )
        fake_bwrap.chmod(0o755)
        with patch.dict(os.environ, {"AI_BWRAP": str(fake_bwrap)}):
            res = scripts_store.run_on_controller(
                {
                    "name": "offline-bwrap-test",
                    "content": "#!/bin/sh\necho \"SOCK=$AI_TRIGGER_SOCKET URL=${AI_TRIGGER_URL:-UNSET} NIX=${NIX_REMOTE:-UNSET}\"\n",
                    "sandbox": True,
                    "network": False,
                    "storePaths": store_paths,
                    "shell": "/bin/sh",
                },
                {},
                trigger_url="http://127.0.0.1:9999",
                trigger_token="tok-secret-1234",
                trigger_socket="/tmp/fake.sock",
            )
            res_nix = scripts_store.run_on_controller(
                {
                    "name": "nix-daemon-bwrap-test",
                    "content": "#!/bin/sh\necho \"NIX=${NIX_REMOTE:-UNSET}\"\n",
                    "sandbox": True,
                    "network": True,
                    "nixDaemon": True,
                    "storePaths": [],
                    "shell": "/bin/sh",
                },
                {},
            )
        self.assertEqual(res["exitCode"], 0, res["stderr"])
        self.assertIn("--unshare-net", res["stdout"])
        self.assertIn("URL=UNSET", res["stdout"])
        self.assertIn("NIX=UNSET", res["stdout"])
        self.assertIn("trigger.sock", res["stdout"])
        self.assertEqual(res_nix["exitCode"], 0, res_nix["stderr"])
        self.assertIn("NIX=daemon", res_nix["stdout"])
        self.assertIn("--tmpfs /nix", res_nix["stdout"])
        self.assertIn("--remount-ro /nix", res_nix["stdout"])

    def test_script_cgroup_v2_limits_oom_and_cleanup(self):
        fake_cg_root = self.tmp / "cgroup"
        service_dir = fake_cg_root / "system.slice" / "ai-controller.service"
        controller_dir = service_dir / "controller"
        controller_dir.mkdir(parents=True)
        (service_dir / "cgroup.subtree_control").write_text("", encoding="utf-8")
        fake_proc_cg = self.tmp / "proc_cgroup"
        fake_proc_cg.write_text("0::/system.slice/ai-controller.service/controller\n", encoding="utf-8")

        cg = scripts_store._ScriptCgroup(
            memory_max="512M",
            cpu_quota="75%",
            tasks_max=48,
            cgroup_root=fake_cg_root,
            proc_cgroup=fake_proc_cg,
        )
        with cg:
            self.assertIsNotNone(cg.path)
            self.assertEqual(cg.path.parent, service_dir)
            self.assertEqual(
                (service_dir / "cgroup.subtree_control").read_text("utf-8"),
                "+memory +cpu +pids",
            )
            self.assertEqual((cg.path / "memory.max").read_text("utf-8"), str(512 * 1024 * 1024))
            self.assertEqual((cg.path / "cpu.max").read_text("utf-8"), "75000 100000")
            self.assertEqual((cg.path / "pids.max").read_text("utf-8"), "48")
            (cg.path / "memory.events").write_text("low 0\noom_kill 2\n", encoding="utf-8")
            self.assertTrue(cg.oom_killed())
            # Remove synthetic files so rmdir succeeds in __exit__
            for f in list(cg.path.iterdir()):
                f.unlink()
            created_path = cg.path
        self.assertFalse(created_path.exists())

        # Enforce mode fails loudly when delegated cgroup is unavailable
        missing_proc = self.tmp / "no_cgroup"
        with patch.dict(os.environ, {"AI_CGROUP_ENFORCE": "1"}):
            with self.assertRaises(RuntimeError):
                with scripts_store._ScriptCgroup(
                    memory_max="128M",
                    cgroup_root=fake_cg_root,
                    proc_cgroup=missing_proc,
                ):
                    pass

    def test_ai_chat_cli_over_unix_socket_and_scripts_api_metadata(self):
        # 1) Verify ai-chat works strictly over AI_TRIGGER_SOCKET without AI_TRIGGER_URL
        import subprocess
        import sys

        received = []
        srv = scripts_store.ScriptTriggerServer()
        try:
            tok, _url = srv.register(
                lambda body: (received.append(body), {"projectId": body["project"], "chatId": "c1"})[1],
                on_list_projects=lambda: [{"id": "p1", "name": "Demo", "status": "off"}],
            )
            sock_path = srv.socket_path
            self.assertIsNotNone(sock_path)
            cli_env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "AI_TRIGGER_SOCKET": sock_path,
                "AI_TRIGGER_TOKEN": tok,
            }
            ls_proc = subprocess.run(
                [sys.executable, str(scripts_store.AI_CHAT_CLI_PATH), "--list-projects"],
                env=cli_env,
                capture_output=True,
                text=True,
                check=True,
                timeout=10,
            )
            self.assertEqual(json.loads(ls_proc.stdout), [{"id": "p1", "name": "Demo", "status": "off"}])

            tr_proc = subprocess.run(
                [
                    sys.executable,
                    str(scripts_store.AI_CHAT_CLI_PATH),
                    "--project",
                    "p1",
                    "--prompt",
                    "Offline trigger test",
                ],
                env=cli_env,
                capture_output=True,
                text=True,
                check=True,
                timeout=10,
            )
            self.assertEqual(json.loads(tr_proc.stdout)["chatId"], "c1")
            self.assertEqual(received[0]["prompt"], "Offline trigger test")

            # Invalid token rejected over Unix socket
            bad_env = dict(cli_env, AI_TRIGGER_TOKEN="wrong-token")
            bad_proc = subprocess.run(
                [sys.executable, str(scripts_store.AI_CHAT_CLI_PATH), "--list-projects"],
                env=bad_env,
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(bad_proc.returncode, 1)
        finally:
            srv.close()

        # 2) Verify /scripts API exposes policy metadata (without raw storePaths) and MCP stays minimal
        p = self.call("", {"name": "policy-proj"}, 201)
        pid = p["id"]
        scripts_file = self.tmp / "policy-scripts.json"
        scripts_file.write_text(
            json.dumps(
                {
                    "locked-down": {
                        "description": "Strict script",
                        "target": "controller",
                        "content": "#!/bin/sh\necho ok\n",
                        "sandbox": True,
                        "network": False,
                        "nixDaemon": False,
                        "readPaths": ["/run/ai-controller-deploy/status"],
                        "writePaths": [],
                        "memoryMax": "256M",
                        "cpuQuota": "50%",
                        "tasksMax": 32,
                        "storePaths": [
                            "/nix/store/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa-bash-5.2",
                            "/nix/store/bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb-coreutils-9.5",
                        ],
                    }
                }
            ),
            encoding="utf-8",
        )
        with patch.dict(os.environ, {"AI_SCRIPTS": str(scripts_file)}):
            listed = self.call("/scripts")
            self.assertEqual(len(listed), 1)
            item = listed[0]
            self.assertTrue(item["sandbox"])
            self.assertFalse(item["network"])
            self.assertFalse(item["nixDaemon"])
            self.assertEqual(item["readPaths"], ["/run/ai-controller-deploy/status"])
            self.assertEqual(item["memoryMax"], "256M")
            self.assertEqual(item["cpuQuota"], "50%")
            self.assertEqual(item["tasksMax"], 32)
            self.assertEqual(item["storePathCount"], 2)
            self.assertNotIn("storePaths", item)

            self.call(f"/{pid}/scripts", {"action": "enable", "name": "locked-down"})
            mcp_scripts = api.mcp_list_scripts(pid)["scripts"]
            self.assertEqual(len(mcp_scripts), 1)
            for hidden in ("readPaths", "writePaths", "storePaths", "secrets", "content", "memoryMax"):
                self.assertNotIn(hidden, mcp_scripts[0])

    def test_worker_isolated_script_runner_and_vm_guard(self):
        self.call(
            "/secrets",
            {"action": "create", "access": {"mode": "all"}, "name": "registry-key", "content": "reg_secret_777"},
        )
        scripts_file = self.tmp / "worker-scripts.json"
        scripts_file.write_text(
            json.dumps(
                {
                    "worker-deploy": {
                        "description": "Deploy from workspace",
                        "target": "worker",
                        "secrets": ["registry-key"],
                        "content": "#!/bin/sh\necho \"deploy $1\"\n",
                    }
                }
            ),
            encoding="utf-8",
        )
        with patch.dict(os.environ, {"AI_SCRIPTS": str(scripts_file)}):
            p = self.call("", {"name": "worker-proj"}, 201)
            pid = p["id"]
            self.call(
                f"/{pid}/scripts",
                {"action": "enable", "name": "worker-deploy", "autoApprove": False},
            )

            # Worker script fails with 409 when VM is off
            self.call(
                f"/{pid}/scripts",
                {"action": "run", "name": "worker-deploy"},
                code=409,
            )

            # Mark VM running and verify worker.run_isolated_script output is redacted on controller
            proj = api.projects()[pid]
            proj["ip"] = "127.0.0.1"
            proj["instance"] = "inst-w1"
            api.save(proj, "running")
            with patch.object(
                worker,
                "run_isolated_script",
                return_value={
                    "exitCode": 0,
                    "timedOut": False,
                    "durationMs": 120,
                    "stdout": "pushed with reg_secret_777 ok\n",
                    "stderr": "",
                    "truncated": False,
                },
            ) as run_iso:
                res = self.call(
                    f"/{pid}/scripts",
                    {"action": "run", "name": "worker-deploy", "args": ["prod"]},
                )
                run_iso.assert_called_once()
                self.assertEqual(res["target"], "worker")
                self.assertEqual(res["stdout"], "pushed with [REDACTED] ok\n")
                self.assertNotIn("reg_secret_777", json.dumps(res))

            # Directly exercise the remote RUN_ISOLATED_SCRIPT Python payload locally
            import subprocess
            payload = json.dumps(
                {
                    "name": "worker-deploy",
                    "content": "#!/bin/sh\nset -eu\nstat -c '%a' \"$AI_SECRETS_DIR\"\nstat -c '%a' \"$AI_SECRETS_DIR/registry-key\"\necho \"VAL=$AI_SECRET_REGISTRY_KEY ARG=$1\"\n",
                    "args": ["v1"],
                    "secrets": {
                        "registry-key": base64.b64encode(b"reg_secret_777").decode("ascii")
                    },
                    "cwd": str(self.tmp),
                    "projectId": pid,
                    "projectName": "worker-proj",
                    "chatId": "main",
                    "timeout": 15,
                }
            )
            proc = subprocess.run(
                ["python3", "-I", "-c", worker.RUN_ISOLATED_SCRIPT],
                input=payload,
                text=True,
                capture_output=True,
                check=True,
                timeout=15,
            )
            out = json.loads(proc.stdout)
            self.assertEqual(out["exitCode"], 0)
            self.assertFalse(out["timedOut"])
            lines = out["stdout"].strip().splitlines()
            self.assertEqual(lines[0], "700")
            self.assertEqual(lines[1], "600")
            self.assertEqual(lines[2], "VAL=reg_secret_777 ARG=v1")

    def test_mcp_scripts_list_approval_autoapprove_and_deny(self):
        p = self.call("", {"name": "mcp-scripts-proj"}, 201)
        pid = p["id"]
        proj = api.projects()[pid]
        proj["ip"] = "127.0.0.1"
        proj["instance"] = "inst-ms1"
        api.save(proj, "running")

        # Secret NOT granted to project, only bound to scripts
        self.call(
            "/secrets",
            {"action": "create", "access": {"mode": "all"}, "name": "cf-token", "content": "CF_SUPER_TOKEN_12345"},
        )
        scripts_file = self.tmp / "mcp-scripts.json"
        scripts_file.write_text(
            json.dumps(
                {
                    "deploy-site": {
                        "description": "Deploy static site",
                        "target": "controller",
                        "secrets": ["cf-token"],
                        "content": "#!/bin/sh\necho \"deployed:$1 token:$AI_SECRET_CF_TOKEN\"\n",
                    },
                    "other-project-script": {
                        "description": "Not for this project",
                        "target": "controller",
                        "content": "#!/bin/sh\necho secret-other\n",
                    },
                }
            ),
            encoding="utf-8",
        )
        with patch.dict(os.environ, {"AI_SCRIPTS": str(scripts_file)}):
            self.call(
                f"/{pid}/scripts",
                {"action": "enable", "name": "deploy-site", "autoApprove": False},
            )

            prompt_ready = threading.Event()
            finish_turn = threading.Event()
            captured_session_params = {}
            captured_tunnel = {}

            class FakeProc:
                def __init__(self):
                    self.stdin = io.StringIO()
                    self._queue = []
                    self._cond = threading.Condition()
                    self._closed = False
                    self._orig_write = self.stdin.write
                    self.stdin.write = self._on_write
                    self.stdin.flush = lambda: None
                    self.stdin.close = self._close
                    self.stdout = self

                def _close(self):
                    with self._cond:
                        self._closed = True
                        self._cond.notify_all()

                def _push(self, obj):
                    with self._cond:
                        self._queue.append(json.dumps(obj) + "\n")
                        self._cond.notify_all()

                def _on_write(self, data):
                    self._orig_write(data)
                    for line in data.splitlines():
                        if not line.strip():
                            continue
                        msg = json.loads(line)
                        method = msg.get("method")
                        if method == "initialize":
                            self._push(
                                {
                                    "id": msg["id"],
                                    "result": {
                                        "protocolVersion": 1,
                                        "agentCapabilities": {"mcpCapabilities": {"http": True}},
                                    },
                                }
                            )
                        elif method == "session/new":
                            captured_session_params.update(msg["params"])
                            self._push({"id": msg["id"], "result": {"sessionId": "s-scr"}})
                        elif method == "session/prompt":
                            prompt_ready.set()
                            threading.Thread(
                                target=self._finish_later, args=(msg["id"],), daemon=True
                            ).start()
                    return len(data)

                def _finish_later(self, req_id):
                    finish_turn.wait(10)
                    self._push({"id": req_id, "result": {"stopReason": "end_turn"}})
                    self._close()

                def __iter__(self):
                    return self

                def __next__(self):
                    with self._cond:
                        while not self._queue and not self._closed:
                            self._cond.wait(0.2)
                        if self._queue:
                            return self._queue.pop(0)
                        raise StopIteration

                def wait(self, timeout=None):
                    return 0

                def kill(self):
                    self._close()

                def close(self):
                    self._close()

            proc = FakeProc()

            def fake_connect(project, access, cid):
                captured_tunnel["value"] = project.get("mcp_tunnel")
                return proc

            with patch.object(api, "start"), patch.object(
                account, "access", return_value="tok"
            ), patch.object(worker, "connect", side_effect=fake_connect), ThreadPoolExecutor(
                max_workers=3
            ) as pool:
                chat_future = pool.submit(
                    self.call,
                    f"/{pid}/chat",
                    {"prompt": "Deploy please", "supportsQuestions": True},
                )
                self.assertTrue(prompt_ready.wait(5))
                servers = captured_session_params["mcpServers"]
                mcp_token = servers[0]["headers"][0]["value"].removeprefix("Bearer ")
                _, local_port = captured_tunnel["value"]

                # 1) list_scripts returns only enabled scripts, NEVER content or secret names/values
                list_res, _ = self.mcp_call(
                    local_port,
                    mcp_token,
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/call",
                        "params": {"name": "list_scripts", "arguments": {}},
                    },
                )
                list_payload = json.loads(list_res["result"]["content"][0]["text"])
                self.assertEqual(len(list_payload["scripts"]), 1)
                self.assertEqual(list_payload["scripts"][0]["name"], "deploy-site")
                self.assertTrue(list_payload["scripts"][0]["requiresApproval"])
                self.assertNotIn("content", list_payload["scripts"][0])
                self.assertNotIn("secrets", list_payload["scripts"][0])
                self.assertNotIn("CF_SUPER_TOKEN_12345", json.dumps(list_res))
                self.assertNotIn("other-project-script", json.dumps(list_res))

                # 2) Unassigned script is rejected
                unassigned_res, _ = self.mcp_call(
                    local_port,
                    mcp_token,
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "tools/call",
                        "params": {
                            "name": "run_script",
                            "arguments": {
                                "name": "other-project-script",
                                "reason": "Try unauthorized",
                            },
                        },
                    },
                )
                self.assertTrue(unassigned_res["result"]["isError"])

                # 3) run_script denied by user
                req_deny = pool.submit(
                    self.mcp_call,
                    local_port,
                    mcp_token,
                    {
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "tools/call",
                        "params": {
                            "name": "run_script",
                            "arguments": {
                                "name": "deploy-site",
                                "reason": "First attempt",
                                "args": ["staging"],
                            },
                        },
                    },
                )
                q_deny = None
                for _ in range(100):
                    cand = (self.call()[0]["progress"] or {}).get("question")
                    if cand and cand.get("scriptRequest"):
                        q_deny = cand
                        break
                    time.sleep(0.02)
                self.assertIsNotNone(q_deny)
                self.assertEqual(q_deny["scriptRequest"]["name"], "deploy-site")
                self.assertEqual(q_deny["scriptRequest"]["args"], ["staging"])
                self.assertEqual(q_deny["scriptRequest"]["secrets"], ["cf-token"])
                self.call(
                    f"/{pid}/answer",
                    {"id": q_deny["id"], "chatId": "main", "action": "cancel"},
                )
                deny_res, _ = req_deny.result(timeout=5)
                self.assertEqual(
                    json.loads(deny_res["result"]["content"][0]["text"]),
                    {"status": "denied", "name": "deploy-site"},
                )

                # 4) run_script approved with autoApprove=True -> runs, redacts token, and enables autoApprove
                req_ok = pool.submit(
                    self.mcp_call,
                    local_port,
                    mcp_token,
                    {
                        "jsonrpc": "2.0",
                        "id": 4,
                        "method": "tools/call",
                        "params": {
                            "name": "run_script",
                            "arguments": {
                                "name": "deploy-site",
                                "reason": "Deploy prod",
                                "args": ["prod"],
                            },
                        },
                    },
                )
                q_ok = None
                for _ in range(100):
                    cand = (self.call()[0]["progress"] or {}).get("question")
                    if cand and cand.get("scriptRequest") and cand["id"] != q_deny["id"]:
                        q_ok = cand
                        break
                    time.sleep(0.02)
                self.assertIsNotNone(q_ok)
                self.call(
                    f"/{pid}/answer",
                    {
                        "id": q_ok["id"],
                        "reason": "Nur für diesen Lauf",
                        "chatId": "main",
                        "action": "accept",
                        "content": {"autoApprove": True},
                    },
                )
                ok_res, _ = req_ok.result(timeout=5)
                ok_payload = json.loads(ok_res["result"]["content"][0]["text"])
                self.assertEqual(ok_payload["reason"], "Nur für diesen Lauf")
                self.assertEqual(ok_payload["status"], "completed")
                self.assertEqual(ok_payload["exitCode"], 0)
                self.assertEqual(ok_payload["stdout"], "deployed:prod token:[REDACTED]\n")
                self.assertNotIn("CF_SUPER_TOKEN_12345", json.dumps(ok_res))

                # 5) Subsequent call runs immediately without interactive prompt (autoApprove remembered!)
                auto_res, _ = self.mcp_call(
                    local_port,
                    mcp_token,
                    {
                        "jsonrpc": "2.0",
                        "id": 5,
                        "method": "tools/call",
                        "params": {
                            "name": "run_script",
                            "arguments": {
                                "name": "deploy-site",
                                "reason": "Redeploy",
                                "args": ["prod-2"],
                            },
                        },
                    },
                )
                auto_payload = json.loads(auto_res["result"]["content"][0]["text"])
                self.assertEqual(auto_payload["status"], "completed")
                self.assertEqual(auto_payload["stdout"], "deployed:prod-2 token:[REDACTED]\n")

                finish_turn.set()
                chat_future.result(timeout=5)

                # History records audit events and NEVER secret values
                hist = self.call(f"/{pid}/history")
                self.assertNotIn("CF_SUPER_TOKEN_12345", json.dumps(hist))
                denied_events = [r["event"] for r in hist if "scriptDecision" in r["event"]]
                run_events = [r["event"]["scriptRun"] for r in hist if "scriptRun" in r["event"]]
                self.assertEqual(
                    denied_events,
                    [{"scriptDecision": "denied", "scriptName": "deploy-site"}],
                )
                self.assertEqual(len(run_events), 2)
                self.assertEqual(run_events[0]["approved"], "user")
                self.assertEqual(run_events[0]["stdout"], "deployed:prod token:[REDACTED]\n")
                self.assertEqual(run_events[0]["stderr"], "")
                self.assertFalse(run_events[0]["truncated"])
                self.assertIsInstance(run_events[0]["runId"], int)
                self.assertEqual(run_events[1]["approved"], "auto")
                self.assertEqual(run_events[1]["args"], ["prod-2"])
                self.assertEqual(run_events[1]["stdout"], "deployed:prod-2 token:[REDACTED]\n")

                # Legacy scriptRun events without embedded stdout/stderr are enriched from script_runs
                with api.db_lock, api.db:
                    row = api.db.execute(
                        "SELECT seq, body FROM events WHERE project=? AND json_extract(body, '$.scriptRun.name')='deploy-site' ORDER BY seq LIMIT 1",
                        (pid,),
                    ).fetchone()
                    legacy_body = json.loads(row[1])
                    for k in ("stdout", "stderr", "truncated", "runId"):
                        legacy_body["scriptRun"].pop(k, None)
                    api.db.execute(
                        "UPDATE events SET body=? WHERE seq=?",
                        (json.dumps(legacy_body), row[0]),
                    )
                compact = self.call(f"/{pid}/history?compact=1")
                compact_runs = [
                    r["event"]["scriptRun"]
                    for r in compact["events"]
                    if "scriptRun" in r["event"]
                ]
                self.assertEqual(len(compact_runs), 2)
                self.assertEqual(compact_runs[0]["stdout"], "deployed:prod token:[REDACTED]\n")
                self.assertEqual(compact_runs[0]["stderr"], "")
                self.assertFalse(compact_runs[0]["truncated"])
                self.assertIsInstance(compact_runs[0]["runId"], int)

    def test_script_prefix_approval(self):
        pid = self.call("", {"name": "prefix-test"}, 201)["id"]
        other = self.call(f"/{pid}/chats", {"name": "Other"}, 201)["id"]
        name = "example"
        script = dict(description="Test", target="controller", secrets=[], timeout=30)
        result = dict(target="controller", exitCode=0, timedOut=False, durationMs=1)

        def answer(pid, cid, form, seconds):
            reply = {}
            with patch.dict(api.questions, {(pid, cid): (form, threading.Event(), reply)}):
                body = dict(id=form["id"], chatId=cid, action="accept")
                for invalid in (-1, 3, True, "1"):
                    with self.assertRaises(ValueError):
                        api.answer_question(pid, dict(body, content=dict(scope=scope, prefixLength=invalid)))
                self.assertTrue(form["scriptRequest"]["supportsExact"])
                options = {"exact": True} if exact else {"prefixLength": 1}
                api.answer_question(pid, dict(body, content=dict(scope=scope, **options)))
            return reply

        def run(cid, args, ask=False):
            return api.mcp_run_script(pid, cid, ask, name, "Test", args)["status"]

        with patch.object(scripts_store, "exists", return_value=True), \
             patch.object(scripts_store, "get_script", return_value=script), \
             patch.object(api, "execute_project_script", return_value=result), \
             patch.object(api, "wait_for_answer", side_effect=answer):
            api.enable_project_script(pid, name)
            for scope in ("chat", "project"):
                exact = True
                for args in ([], ["read", "a"]):
                    self.assertEqual(run("main", args, True), "completed")
                    self.assertEqual(run("main", args), "completed")
                    self.assertEqual(run(other, args), "completed" if scope == "project" else "denied")
                    for changed in (args + [""], args + ["extra"], ["a", "read"], ["read"]):
                        self.assertEqual(run("main", changed), "denied")
                    view = self.call(f"/{pid}/scripts?chatId={other}")
                    body = dict(action="remove_exact", name=name, prefix=args)
                    if scope == "chat":
                        body["chatId"] = "main"
                        self.assertEqual(view["exactArgsByChat"]["main"][name], [args])
                    else:
                        self.assertEqual(view["enabled"][0]["exactArgs"], [args])
                    self.call(f"/{pid}/scripts", body)
                    self.assertEqual(run("main", args), "denied")

                exact = False
                self.assertEqual(run("main", ["read", "a"], True), "completed")
                self.assertEqual(run("main", ["read", "b"]), "completed")
                for args in ([], ["reader"], ["write", "read"]):
                    self.assertEqual(run("main", args), "denied")
                self.assertEqual(run(other, ["read"]), "completed" if scope == "project" else "denied")
                body = dict(action="remove_prefix", name=name, prefix=["read"])
                if scope == "chat":
                    body["chatId"] = "main"
                self.call(f"/{pid}/scripts", body)
                self.assertEqual(run("main", ["read"]), "denied")

            api.update_script_prefix(pid, None, name, ["list"])
            api.update_script_prefix(pid, None, name, ["show"])
            api.update_script_prefix(pid, other, name, ["edit"])
            api.set_chat_script_auto_approve(pid, "main", name, True)
            self.assertEqual(run("main", ["anything"]), "completed")
            for arg in ("list", "show", "edit"):
                self.assertEqual(run(other, [arg]), "completed")
            self.assertEqual(run(other, ["anything"]), "denied")
            view = self.call(f"/{pid}/scripts?chatId=main")
            self.assertEqual(view["prefixesByChat"][other][name], [["edit"]])
            self.assertEqual(view["enabled"][0]["prefixes"], [["list"], ["show"]])

    def test_script_grant_persists_across_project_configuration(self):
        self.addCleanup(api.configure_projects, None)
        pid = self.call("", {"name": "demo"}, 201)["id"]
        spec = {pid: dict(name="demo", repositories={}, scripts={"example": {"autoApprove": False}})}
        api.configure_projects(spec)
        path = f"/{pid}/scripts"
        with patch.object(scripts_store, "exists", return_value=True):
            self.call(path, dict(action="enable", name="example", autoApprove=True, durationMinutes=15))
        grant = self.call(path)["enabled"][0]["timedGrants"][0]
        api.configure_projects(spec)
        self.assertEqual(self.call(path)["enabled"][0]["timedGrants"], [grant])
        with patch.object(api.time, "time", return_value=grant["expiresAt"]):
            self.assertFalse(self.call(path)["enabled"][0]["autoApprove"])
        spec[pid]["scripts"]["example"]["autoApprove"] = True
        api.configure_projects(spec)
        entry = self.call(path)["enabled"][0]
        self.assertTrue(entry["autoApproveOnRestart"])
        self.assertNotIn("timedGrants", entry)

    def test_timed_script_grants(self):
        pid = self.call("", {"name": "timed"}, 201)["id"]
        path = f"/{pid}/scripts"
        other = self.call(f"/{pid}/chats", {"name": "Other"}, 201)["id"]
        name = "example"
        script = dict(name=name, description="Test", target="controller", secrets=[], timeout=30)
        result = dict(target="controller", exitCode=0, timedOut=False, durationMs=1)
        self.enterContext(patch.object(scripts_store, "exists", return_value=True))
        self.enterContext(patch.object(scripts_store, "get_script", return_value=script))
        self.enterContext(patch.object(scripts_store, "list_metadata", return_value=[script]))
        self.enterContext(patch.object(api, "execute_project_script", return_value=result))

        def answer(pid, cid, form, seconds):
            self.assertTrue(form["scriptRequest"]["supportsDuration"])
            reply = {}
            with patch.dict(api.questions, {(pid, cid): (form, threading.Event(), reply)}):
                body = dict(id=form["id"], chatId=cid, action="accept")
                for bad in (dict(scope="once", durationMinutes=15), dict(scope="chat", durationMinutes=True)):
                    with self.assertRaises(ValueError):
                        api.answer_question(pid, dict(body, content=bad))
                api.answer_question(pid, dict(body, content=options))
            return reply

        def run(cid, args, ask=False):
            return api.mcp_run_script(pid, cid, ask, name, "Test", args)["status"]

        self.enterContext(patch.object(api, "wait_for_answer", side_effect=answer))
        api.enable_project_script(pid, name)
        options = dict(scope="chat", durationMinutes=15, exact=True)
        self.assertEqual(run("main", [], True), "completed")
        self.assertEqual(run(other, []), "denied")
        self.assertEqual(run("main", ["extra"]), "denied")
        options = dict(scope="project", durationMinutes=60, prefixLength=1)
        self.assertEqual(run("main", ["read", "a"], True), "completed")
        self.assertEqual(run(other, ["read", "b"]), "completed")
        self.assertEqual(run("main", ["reader"]), "denied")
        view = self.call(path)
        self.assertTrue(view["supportsDuration"])
        self.assertEqual(view["exactArgsByChat"]["main"][name], [[]])
        grants = view["enabled"][0]["timedGrants"]
        self.assertEqual(len(grants), 2)
        with patch.object(api.time, "time", return_value=grants[0]["expiresAt"]):
            self.assertEqual(run("main", []), "denied")
            self.assertEqual(run(other, ["read"]), "completed")
            self.assertEqual(self.call(path)["exactArgsByChat"]["main"], {})
        edit = dict(action="set_duration", kind="prefix", args=["read"], name=name)
        self.call(path, dict(edit, durationMinutes=0))
        self.call(path, dict(edit, durationMinutes=30), 400)
        options = dict(scope="chat", durationMinutes=240)
        self.assertEqual(run("main", ["write"], True), "completed")
        self.assertEqual(run(other, ["write"]), "denied")
        self.assertFalse(api.mcp_list_scripts(pid)["scripts"][0]["requiresApproval"])
        self.call(path, dict(action="enable", name=name, autoApprove=True, durationMinutes=15))
        self.assertEqual(run(other, ["write"]), "completed")
        with patch.object(api.time, "time", return_value=time.time()+901):
            self.assertEqual(run(other, ["write"]), "denied")
            self.assertEqual(run("main", ["write"]), "completed")
        with patch.object(api.time, "time", return_value=time.time()+14401):
            self.assertEqual(run("main", ["write"]), "denied")
            self.assertTrue(api.mcp_list_scripts(pid)["scripts"][0]["requiresApproval"])
            self.assertEqual(run(other, ["read"]), "completed")
            self.assertNotIn("timedGrants", self.call(path)["enabled"][0])
        # Back at the original time, revoking one of two overlapping grants leaves the other active.
        self.call(path, dict(action="revoke_grant", kind="all", name=name, chatId="main"))
        self.assertEqual(run("main", ["write"]), "completed")
        self.call(path, dict(action="revoke_grant", kind="all", name=name))
        self.assertEqual(run("main", ["write"]), "denied")
        self.assertEqual(run("main", []), "completed")
        self.call(path, dict(edit, durationMinutes=15))
        with patch.object(api.time, "time", return_value=time.time()+901):
            self.assertEqual(run("main", ["read"]), "denied")
            self.call(path, dict(edit, durationMinutes=0), 400)
            api.expire_secrets()
            self.assertNotIn("timedGrants", api.projects()[pid]["scripts"][name])

    def test_per_chat_script_auto_approve_overrides_mcp_and_lifecycle(self):
        p = self.call("", {"name": "chat-scripts-proj"}, 201)
        pid = p["id"]
        p2 = self.call("", {"name": "other-proj"}, 201)
        pid2 = p2["id"]
        chat_a = self.call(f"/{pid}/chats", {"name": "Chat A"}, 201)["id"]
        chat_b = self.call(f"/{pid}/chats", {"name": "Chat B"}, 201)["id"]
        proj = api.projects()[pid]
        proj["ip"] = "127.0.0.1"
        proj["instance"] = "inst-cs1"
        api.save(proj, "running")

        scripts_file = self.tmp / "chat-scripts.json"
        scripts_file.write_text(
            json.dumps(
                {
                    "deploy-site": {
                        "description": "Deploy site",
                        "target": "controller",
                        "secrets": [],
                        "timeout": 30,
                        "sandbox": False,
                        "content": '#!/bin/sh\necho "ran:$1"\n',
                    },
                }
            ),
            encoding="utf-8",
        )
        with patch.dict(os.environ, {"AI_SCRIPTS": str(scripts_file)}):
            self.call(
                f"/{pid}/scripts",
                {"action": "enable", "name": "deploy-site", "autoApprove": False},
            )

            # 1) Enable autoApprove only for chat_a via chat_approval API
            upd = self.call(
                f"/{pid}/scripts",
                {
                    "action": "chat_approval",
                    "chatId": chat_a,
                    "name": "deploy-site",
                    "autoApprove": True,
                },
            )
            self.assertEqual(
                upd["enabled"],
                [
                    {
                        "name": "deploy-site",
                        "autoApprove": False,
                        "chatAutoApprove": True,
                        "effectiveAutoApprove": True,
                    }
                ],
            )
            self.assertEqual(upd["chatOverrides"], {chat_a: {"deploy-site": True}})

            # chat_b still requires approval; chat_a does not
            view_b = self.call(f"/{pid}/scripts?chatId={chat_b}")
            self.assertEqual(
                view_b["enabled"][0],
                {
                    "name": "deploy-site",
                    "autoApprove": False,
                    "chatAutoApprove": None,
                    "effectiveAutoApprove": False,
                },
            )
            self.assertEqual(view_b["chatOverrides"], {chat_a: {"deploy-site": True}})
            self.assertFalse(api.mcp_list_scripts(pid, chat_a)["scripts"][0]["requiresApproval"])
            self.assertTrue(api.mcp_list_scripts(pid, chat_b)["scripts"][0]["requiresApproval"])

            # 2) Reverse direction: project default True, chat_b overrides to False ("ask in this chat")
            self.call(
                f"/{pid}/scripts",
                {"action": "enable", "name": "deploy-site", "autoApprove": True},
            )
            # Redundant True override on chat_a is automatically cleaned up
            self.assertEqual(self.call(f"/{pid}/scripts")["chatOverrides"], {})
            self.call(
                f"/{pid}/scripts",
                {
                    "action": "chat_approval",
                    "chatId": chat_b,
                    "name": "deploy-site",
                    "autoApprove": False,
                },
            )
            self.assertTrue(api.mcp_list_scripts(pid, chat_b)["scripts"][0]["requiresApproval"])
            self.assertFalse(api.mcp_list_scripts(pid, chat_a)["scripts"][0]["requiresApproval"])

            # Reset chat_b override back to project default via autoApprove=None
            self.call(
                f"/{pid}/scripts",
                {
                    "action": "chat_approval",
                    "chatId": chat_b,
                    "name": "deploy-site",
                    "autoApprove": None,
                },
            )
            self.assertFalse(api.mcp_list_scripts(pid, chat_b)["scripts"][0]["requiresApproval"])

            # 3) Interactive approval with scope="chat" only approves for that chat, NOT the whole project
            self.call(
                f"/{pid}/scripts",
                {"action": "enable", "name": "deploy-site", "autoApprove": False},
            )
            with api.operation(pid, "chat", chat_a), ThreadPoolExecutor(max_workers=2) as pool:
                run_fut = pool.submit(
                    api.mcp_run_script,
                    pid,
                    chat_a,
                    True,
                    "deploy-site",
                    "Check release",
                    ["v1"],
                )
                q = None
                for _ in range(100):
                    with api.question_lock:
                        pending = api.questions.get((pid, chat_a))
                        if pending and pending[0].get("scriptRequest"):
                            q = pending[0]
                            break
                    time.sleep(0.02)
                self.assertIsNotNone(q)
                self.call(
                    f"/{pid}/answer",
                    {
                        "id": q["id"],
                        "chatId": chat_a,
                        "action": "accept",
                        "content": {"autoApprove": True, "scope": "chat"},
                    },
                )
                res = run_fut.result(timeout=5)
                self.assertEqual(res["status"], "completed")
                self.assertEqual(res["stdout"], "ran:v1\n")

            # chat_a is now auto-approved, while project default & chat_b still require approval
            self.assertFalse(api.mcp_list_scripts(pid, chat_a)["scripts"][0]["requiresApproval"])
            self.assertTrue(api.mcp_list_scripts(pid, chat_b)["scripts"][0]["requiresApproval"])
            self.assertFalse(self.call(f"/{pid}/scripts?chatId={chat_a}")["enabled"][0]["autoApprove"])

            # Second call in chat_a runs without prompting
            res2 = api.mcp_run_script(pid, chat_a, False, "deploy-site", "Second run", ["v2"])
            self.assertEqual(res2["status"], "completed")
            self.assertEqual(res2["stdout"], "ran:v2\n")

            # Call in chat_b with forms=False is still denied because it still requires approval
            denied_b = api.mcp_run_script(pid, chat_b, False, "deploy-site", "From B", ["v3"])
            self.assertEqual(denied_b["status"], "denied")

            # 4) Forking chat_a does NOT inherit chat_a's auto-approval override
            proj = api.projects()[pid]
            proj["chats"][chat_a]["session"] = "sess-a"
            api.save(proj, "running")
            api.event(proj, {"user": "hi"}, chat_a)
            api.event(proj, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "ok"}}, chat_a)
            api.event(proj, {"stopReason": "end_turn"}, chat_a)
            forked = self.call(f"/{pid}/fork", {"chatId": chat_a}, 201)
            self.assertTrue(api.mcp_list_scripts(pid, forked["id"])["scripts"][0]["requiresApproval"])

            # 5) Moving chat_a drops its chat_a script override cleanly
            self.call(f"/{pid}/move", {"chatId": chat_a, "targetProjectId": pid2})
            self.assertEqual(self.call(f"/{pid}/scripts")["chatOverrides"], {})

            # 6) Disabling script cleans up any remaining chat overrides
            self.call(
                f"/{pid}/scripts",
                {"action": "chat_approval", "chatId": chat_b, "name": "deploy-site", "autoApprove": True},
            )
            self.assertEqual(self.call(f"/{pid}/scripts")["chatOverrides"], {chat_b: {"deploy-site": True}})
            self.call(f"/{pid}/scripts", {"action": "disable", "name": "deploy-site"})
            self.assertEqual(self.call(f"/{pid}/scripts")["chatOverrides"], {})

            # 7) Validation errors
            self.call(f"/{pid}/scripts?chatId=deadbeef0000", code=404)
            self.call(f"/{pid}/scripts?chatId=../bad", code=400)
            self.call(
                f"/{pid}/scripts",
                {"action": "chat_approval", "chatId": chat_b, "name": "deploy-site", "autoApprove": True},
                code=400,
            )


if __name__ == "__main__":
    unittest.main()
