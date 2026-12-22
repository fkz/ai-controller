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
                    "action": "set",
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
                    "action": "set",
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
                    {"action": "set", "name": bad_name, "content": "val"},
                    code=400,
                )
            self.call(
                "/secrets",
                {"action": "set", "name": "empty-one", "content": ""},
                code=400,
            )

            # Delete works
            self.call("/secrets", {"action": "delete", "name": "signing.p12"})
            self.assertFalse(secrets_store.exists("signing.p12"))

    def test_project_secret_grant_revoke_and_sync(self):
        p = self.call("", {"name": "demo"}, 201)
        pid = p["id"]
        self.call(
            "/secrets",
            {"action": "set", "name": "deploy.env", "content": "KEY=SECRET_VAL"},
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
                "action": "set",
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

        def fake_sync(project, mapping):
            synced_maps.append(dict(mapping))

        with patch.object(api, "start"), patch.object(
            account, "access", return_value="tok"
        ), patch.object(worker, "connect", side_effect=fake_connect), patch.object(
            worker, "sync_secrets", side_effect=fake_sync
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
            self.assertEqual(servers[0]["name"], "secrets")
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
            self.assertIn("Mcp-Session-Id", headers)

            tools_res, _ = self.mcp_call(
                local_port,
                mcp_token,
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            )
            self.assertEqual(
                [t["name"] for t in tools_res["result"]["tools"]],
                ["list_secrets", "request_secret"],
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

            # 2) request_secret for an existing server secret -> approve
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
            self.call(
                f"/{pid}/answer",
                {
                    "id": q["id"],
                    "chatId": "main",
                    "action": "accept",
                    "content": {"mode": "grant_existing", "name": "existing-token"},
                },
            )
            res1, _ = req1.result(timeout=5)
            payload1 = json.loads(res1["result"]["content"][0]["text"])
            self.assertEqual(
                payload1,
                {
                    "status": "granted",
                    "name": "existing-token",
                    "path": "/home/runner/.secrets/existing-token",
                },
            )
            self.assertNotIn("SUPER_EXISTING_SECRET", json.dumps(res1))
            self.assertEqual(synced_maps[-1], {"existing-token": b"SUPER_EXISTING_SECRET"})

            # 3) request_secret for a brand-new secret -> create inline & grant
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
                        "name": "brand-new-secret",
                        "description": "Created inline",
                        "content": "INLINE_SECRET_VALUE_999",
                        "encoding": "utf8",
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
                    "path": "/home/runner/.secrets/brand-new-secret",
                },
            )
            self.assertNotIn("INLINE_SECRET_VALUE_999", json.dumps(res2))
            self.assertEqual(
                secrets_store.get_bytes("brand-new-secret"), b"INLINE_SECRET_VALUE_999"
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
                    {"secretDecision": "granted", "secretName": "existing-token"},
                    {"secretDecision": "granted", "secretName": "brand-new-secret"},
                    {"secretDecision": "denied", "secretName": "denied-one"},
                ],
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


if __name__ == "__main__":
    unittest.main()
