"""Unit and integration tests for Mistral Vibe (vibe_login, worker, usage, and api)."""

import base64
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from unittest.mock import patch

import account
import api
import test_api
import usage
import vibe_login
import worker


FAKE_VIBE_ACP = textwrap.dedent(
    """\
    #!{python}
    import json, os, sys
    from pathlib import Path

    vibe_home = Path(os.environ["VIBE_HOME"])
    cfg_file = Path({cfg_path!r})
    cfg = json.loads(cfg_file.read_text(encoding="utf-8")) if cfg_file.is_file() else {{}}
    mode = cfg.get("mode", "v3")
    ask_perm = bool(cfg.get("ask_perm"))
    current_model = "devstral-2"
    current_thinking = "high"

    def write(msg):
        sys.stdout.write(json.dumps(msg) + "\\n")
        sys.stdout.flush()

    def config_options():
        if mode == "v2":
            return [
                {{
                    "id": "model",
                    "currentValue": current_model,
                    "options": [
                        {{"value": "mistral-medium-3.5", "name": "mistral-medium-3.5"}},
                        {{"value": "devstral-small", "name": "devstral-small"}},
                    ],
                }},
                {{
                    "id": "thinking",
                    "currentValue": current_thinking,
                    "options": [
                        {{"value": "off", "name": "Off"}},
                        {{"value": "low", "name": "Low"}},
                        {{"value": "high", "name": "High"}},
                    ],
                }},
            ]
        return [
            {{
                "id": "model",
                "currentValue": current_model,
                "options": [
                    {{
                        "value": "devstral-2",
                        "name": "Devstral 2",
                        "_meta": {{"thinking_levels": ["off", "low", "medium", "high"]}},
                    }},
                    {{
                        "value": "devstral-small",
                        "name": "Devstral Small",
                        "_meta": {{"thinking_levels": ["off", "low"]}},
                    }},
                ],
            }},
            {{
                "id": "thinking",
                "currentValue": current_thinking,
                "options": [
                    {{"value": "off", "name": "Off"}},
                    {{"value": "low", "name": "Low"}},
                    {{"value": "medium", "name": "Medium"}},
                    {{"value": "high", "name": "High"}},
                ],
            }},
        ]

    for line in sys.stdin:
        msg = json.loads(line)
        mid = msg.get("id")
        method = msg.get("method")
        params = msg.get("params") or {{}}
        if method == "initialize":
            write({{
                "jsonrpc": "2.0",
                "id": mid,
                "result": {{
                    "protocolVersion": 1,
                    "agentCapabilities": {{
                        "loadSession": True,
                        "promptCapabilities": {{"image": mode != "v2"}},
                        "mcpCapabilities": {{"http": mode != "v2"}},
                        "sessionCapabilities": {{"fork": {{}}}},
                    }},
                }},
            }})
        elif method == "authenticate":
            auth_meta = params.get("_meta") or {{}}
            action = auth_meta.get("action")
            if params.get("methodId") == "browser-auth-delegated" and action == "start":
                meta = {{
                    "attemptId": "att-123",
                    "signInUrl": "https://console.mistral.ai/sign-in?attempt=att-123",
                }}
                if mode == "oidc":
                    meta["flow"] = "device"
                    meta["userCode"] = "MIST-4242"
                write({{"jsonrpc": "2.0", "id": mid, "result": {{"_meta": {{"browser-auth-delegated": meta}}}}}})
            elif (
                params.get("methodId") == "browser-auth-delegated"
                and action == "complete"
                and auth_meta.get("attemptId") == "att-123"
            ):
                assert os.environ.get("VIBE_TEST_DISABLE_KEYRING") == "1"
                assert os.environ.get("PYTHON_KEYRING_BACKEND") == "keyring.backends.fail.Keyring"
                vibe_home.mkdir(parents=True, exist_ok=True)
                if mode == "oidc":
                    (vibe_home / "oidc_tokens.json").write_text(
                        json.dumps({{"version": 1, "entries": {{"default": json.dumps({{"access_token": "oidc-tok-1"}})}}}}),
                        encoding="utf-8",
                    )
                    (vibe_home / "auth_mechanism.json").write_text(
                        json.dumps({{"mechanism": "oidc", "ignore_shell_api_key": True}}),
                        encoding="utf-8",
                    )
                else:
                    (vibe_home / ".env").write_text("MISTRAL_API_KEY=vibe-key-123\\n", encoding="utf-8")
                write({{"jsonrpc": "2.0", "id": mid, "result": {{"_meta": {{"browser-auth-delegated": {{"status": "completed"}}}}}}}})
            else:
                write({{"jsonrpc": "2.0", "id": mid, "error": {{"code": -32602, "message": "Unsupported auth method"}}}})
        elif method == "session/new":
            if mode == "v2":
                current_model = "mistral-medium-3.5"
            write({{
                "jsonrpc": "2.0",
                "id": mid,
                "result": {{"sessionId": "vibe-sess-1", "configOptions": config_options()}},
            }})
        elif method == "session/set_config_option":
            if params.get("configId") == "model":
                current_model = params["value"]
            elif params.get("configId") == "thinking":
                current_thinking = params["value"]
            write({{"jsonrpc": "2.0", "id": mid, "result": {{"configOptions": config_options()}}}})
        elif method == "session/prompt":
            if ask_perm:
                write({{
                    "jsonrpc": "2.0",
                    "id": 900,
                    "method": "session/request_permission",
                    "params": {{"sessionId": "vibe-sess-1", "toolCall": {{"title": "rm -rf /"}}, "options": [{{"optionId": "allow_once", "kind": "allow_once"}}]}},
                }})
                # Drain client response
                sys.stdin.readline()
            write({{
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {{
                    "sessionId": "vibe-sess-1",
                    "update": {{
                        "sessionUpdate": "agent_message_chunk",
                        "content": {{"type": "text", "text": json.dumps({{"model": current_model, "thinking": current_thinking, "envKey": bool(os.environ.get("MISTRAL_API_KEY"))}})}},
                    }},
                }},
            }})
            write({{
                "jsonrpc": "2.0",
                "id": mid,
                "result": {{
                    "stopReason": "end_turn",
                    "usage": {{"inputTokens": 120, "outputTokens": 40, "totalTokens": 160}},
                }},
            }})
        elif method == "_account/read":
            if mode == "v2":
                write({{"jsonrpc": "2.0", "id": mid, "error": {{"code": -32601, "message": "Not implemented"}}}})
            else:
                write({{
                    "jsonrpc": "2.0",
                    "id": mid,
                    "result": {{
                        "status": "authenticated",
                        "plan": {{"kind": "chat", "name": "INDIVIDUAL", "title": "Pro"}},
                        "budget": {{
                            "usage_percentage": 42.5,
                            "reset_at": "2027-01-01T00:00:00Z",
                            "payg_enabled": True,
                            "windows": [
                                {{"name": "week", "usage_percentage": 18.2, "resets_at": "2026-12-30T00:00:00Z"}}
                            ],
                        }},
                    }},
                }})
        else:
            write({{"jsonrpc": "2.0", "id": mid, "error": {{"code": -32601, "message": "Unknown"}}}})
    """
)


class VibeLoginTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.state = self.root / ".state"
        self.secrets = self.root / ".secrets"
        self.bin_dir = self.root / "bin"
        self.state.mkdir(mode=0o700)
        self.secrets.mkdir(mode=0o700)
        self.bin_dir.mkdir(mode=0o755)
        self.cfg_path = self.root / "fake-vibe-cfg.json"
        fake = self.bin_dir / "vibe-acp"
        fake.write_text(
            FAKE_VIBE_ACP.format(python=sys.executable, cfg_path=str(self.cfg_path)),
            encoding="utf-8",
        )
        fake.chmod(0o755)
        self.orig_state = worker.STATE
        self.orig_secrets = worker.SECRETS
        self.orig_path = os.environ.get("PATH", "")
        worker.STATE = self.state
        worker.SECRETS = self.secrets
        os.environ["PATH"] = str(self.bin_dir) + os.pathsep + self.orig_path
        vibe_login.pending = None
        vibe_login.failure = False

    def _set_fake_cfg(self, **kwargs):
        self.cfg_path.write_text(json.dumps(kwargs), encoding="utf-8")

    def tearDown(self):
        vibe_login.manage("logout")
        os.environ["PATH"] = self.orig_path
        worker.STATE = self.orig_state
        worker.SECRETS = self.orig_secrets
        self.tmp.cleanup()

    def _wait_connected(self, timeout=5.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            st = vibe_login.status()
            if st["state"] == "connected":
                return st
            time.sleep(0.05)
        self.fail(f"Expected connected state, got {vibe_login.status()}")

    def test_delegated_browser_login_oidc_and_logout(self):
        self._set_fake_cfg(mode="oidc")
        self.assertEqual(vibe_login.status(), {"state": "disconnected"})
        started = vibe_login.manage("login")
        self.assertIn(started["state"], ("pending", "connected"))
        if started["state"] == "pending":
            self.assertEqual(started["url"], "https://console.mistral.ai/sign-in?attempt=att-123")
            self.assertEqual(started["code"], "MIST-4242")
        self._wait_connected()
        bundle_b64 = vibe_login.access()
        self.assertNotIn("\n", bundle_b64)
        bundle = json.loads(base64.b64decode(bundle_b64).decode("utf-8"))
        self.assertIn("oidc_tokens.json", bundle)
        self.assertIn("auth_mechanism.json", bundle)

        after = vibe_login.manage("logout")
        self.assertEqual(after, {"state": "disconnected"})
        self.assertFalse(vibe_login.home().exists())
        with self.assertRaises(account.LoginRequired):
            vibe_login.access()

    def test_models_and_prompt_v3_and_v2_and_api_key(self):
        (self.secrets / "mistral").write_text("sk-mistral-secret\n", encoding="utf-8")
        self._set_fake_cfg(mode="v3")
        catalog = vibe_login.models("mistral-api-key")
        self.assertEqual(
            catalog,
            {
                "devstral-2": ["off", "low", "medium", "high"],
                "devstral-small": ["off", "low"],
            },
        )
        self._set_fake_cfg(mode="v3", ask_perm=True)
        raw = vibe_login.prompt("mistral-api-key", "hello", fast=True)
        parsed = json.loads(raw)
        self.assertEqual(parsed["model"], "devstral-small")
        self.assertEqual(parsed["thinking"], "off")
        self.assertTrue(parsed["envKey"])
        meta = vibe_login.last_prompt_result()
        self.assertEqual(meta[1], "devstral-small")
        self.assertEqual(meta[0]["usage"]["totalTokens"], 160)

        self._set_fake_cfg(mode="v2")
        v2_catalog = vibe_login.models("mistral-api-key")
        self.assertEqual(
            v2_catalog,
            {
                "mistral-medium-3.5": ["off", "low", "high"],
                "devstral-small": ["off", "low", "high"],
            },
        )

    def test_limits_v3_acp_and_v2_billing_fallback(self):
        self._set_fake_cfg(mode="v3")
        vibe_login.manage("login")
        self._wait_connected()
        lim = vibe_login.limits()
        self.assertEqual(lim["state"], "connected")
        self.assertEqual(lim["plan"], "Pro")
        self.assertEqual(lim["description"], "Pay-as-you-go aktiv")
        self.assertEqual(len(lim["groups"]), 1)
        wins = lim["groups"][0]["windows"]
        self.assertEqual([w["label"] for w in wins], ["Wochenfenster", "Monatsfenster"])
        self.assertEqual(wins[0]["usedPercent"], 18)
        self.assertEqual(wins[0]["windowMins"], 10080)
        self.assertEqual(wins[1]["usedPercent"], 42)

        # In v2 (_account/read unsupported), falls back to public billing HTTP endpoints.
        self._set_fake_cfg(mode="v2")
        with patch.object(
            vibe_login,
            "_fetch_billing_json",
            side_effect=lambda path, bearer: (
                {"plan_name": "MAX", "vibe_payg_enabled": False}
                if "subscription" in path
                else {
                    "vibe_budget": {
                        "included": True,
                        "usage_percentage": 55.0,
                        "reset_at": "2027-01-01T00:00:00Z",
                        "windows": [{"name": "week", "usage_percentage": 25.0, "resets_at": "2026-12-30T00:00:00Z"}],
                    }
                }
            ),
        ):
            lim2 = vibe_login.limits()
        self.assertEqual(lim2["state"], "connected")
        self.assertEqual(lim2["plan"], "Max")
        self.assertEqual(lim2["groups"][0]["windows"][0]["usedPercent"], 25)
        self.assertEqual(lim2["groups"][0]["windows"][1]["usedPercent"], 55)

    def test_direct_https_prompt_and_limits_skip_vibe_acp(self):
        class FakeResp:
            def __init__(self, obj):
                self._raw = json.dumps(obj).encode("utf-8")
            def read(self):
                return self._raw
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False

        # Direct HTTPS prompt for Mistral OAuth (OIDC token) skips _local_acp
        vibe_login.home().mkdir(parents=True, exist_ok=True)
        (vibe_login.home() / "oidc_tokens.json").write_text(
            json.dumps({"entries": {"default": json.dumps({"access_token": "oidc-tok-1"})}}),
            encoding="utf-8",
        )
        reply = {
            "model": "mistral-5-0-flash",
            "choices": [{
                "message": {
                    "content": [
                        {"type": "thinking", "thinking": [{"type": "text", "text": "kurz überlegen"}]},
                        {"type": "text", "text": '{"suggestion":"Weiter"}'},
                    ]
                }
            }],
            "usage": {"prompt_tokens": 90, "completion_tokens": 12, "total_tokens": 102},
        }
        seen_payloads = []

        def fake_open_m5(req, timeout=None):
            seen_payloads.append(json.loads(req.data.decode("utf-8")))
            return FakeResp(reply)

        with patch.object(vibe_login.urllib.request, "urlopen", side_effect=fake_open_m5) as uo, \
                patch.object(vibe_login, "_local_acp") as acp:
            out = vibe_login.prompt("mistral", "Test?", fast=True, direct_model="mistral-5-0-flash")
        self.assertEqual(out, '{"suggestion":"Weiter"}')
        self.assertEqual(vibe_login.last_prompt_transport(), "https")
        self.assertEqual(vibe_login.last_prompt_result()[0]["usage"]["totalTokens"], 102)
        self.assertEqual(uo.call_args.args[0].get_header("Authorization"), "Bearer oidc-tok-1")
        self.assertNotIn("temperature", seen_payloads[0])
        self.assertEqual(seen_payloads[0].get("reasoning_effort"), "low")
        acp.assert_not_called()

        # If reasoning_effort causes HTTP 400, retry once cleanly without reasoning_effort.
        import io as _io
        retry_payloads = []

        def fake_open_retry(req, timeout=None):
            payload = json.loads(req.data.decode("utf-8"))
            retry_payloads.append(payload)
            if len(retry_payloads) == 1:
                raise vibe_login.urllib.error.HTTPError(
                    req.full_url, 400, "Bad Request", {}, _io.BytesIO(b"bad")
                )
            return FakeResp(reply)

        with patch.object(vibe_login.urllib.request, "urlopen", side_effect=fake_open_retry), \
                patch.object(vibe_login, "_local_acp") as acp:
            out2 = vibe_login.prompt("mistral", "Test?", fast=True, direct_model="mistral-5-0-flash")
        self.assertEqual(out2, '{"suggestion":"Weiter"}')
        self.assertEqual(len(retry_payloads), 2)
        self.assertEqual(retry_payloads[0].get("reasoning_effort"), "low")
        self.assertNotIn("reasoning_effort", retry_payloads[1])
        self.assertNotIn("temperature", retry_payloads[1])
        acp.assert_not_called()

        # HTTPS-first limits() skips _local_acp when billing API succeeds
        with patch.object(
            vibe_login,
            "_fetch_billing_json",
            side_effect=lambda path, bearer: (
                {"plan_name": "PRO", "vibe_payg_enabled": True}
                if "subscription" in path
                else {"vibe_budget": {"included": True, "usage_percentage": 33.0, "windows": []}}
            ),
        ), patch.object(vibe_login, "_local_acp") as acp:
            lim = vibe_login.limits()
        self.assertEqual(lim["state"], "connected")
        self.assertEqual(lim["plan"], "Pro")
        self.assertEqual(lim["groups"][0]["windows"][0]["usedPercent"], 33)
        acp.assert_not_called()

        # Direct HTTPS models() fetches /v1/model-catalog, filters non-tool/locked/foreign models,
        # maps reasoning "none" -> "off", and skips _local_acp.
        catalog_resp = {
            "models": [
                {
                    "id": "mistral-5-0-flash",
                    "label": "Mistral 5 Flash",
                    "capabilities": {"function_calling": True, "vision": True},
                    "parameters": {"reasoning": ["low", "high", "max"]},
                },
                {
                    "id": "mistral-medium-3-5",
                    "label": "Mistral Medium 3.5",
                    "capabilities": {"function_calling": True},
                    "parameters": {"reasoning": ["none", "high"]},
                },
                {
                    "id": "locked-model",
                    "label": "Locked",
                    "capabilities": {"function_calling": True},
                    "requires": {"plan": "enterprise"},
                },
                {
                    "id": "no-tools-model",
                    "label": "No Tools",
                    "capabilities": {"function_calling": False},
                },
                {
                    "id": "foreign-model",
                    "label": "Foreign",
                    "provider": "other",
                    "capabilities": {"function_calling": True},
                },
            ]
        }
        with patch.object(vibe_login.urllib.request, "urlopen", return_value=FakeResp(catalog_resp)) as uo, \
                patch.object(vibe_login, "_local_acp") as acp:
            mods = vibe_login.models("mistral")
        self.assertEqual(
            mods,
            {
                "mistral-5-0-flash": ["low", "high", "max"],
                "mistral-medium-3-5": ["off", "high"],
            },
        )
        self.assertEqual(uo.call_args.args[0].full_url, vibe_login.MODEL_CATALOG_URL)
        self.assertEqual(uo.call_args.args[0].get_header("Authorization"), "Bearer oidc-tok-1")
        acp.assert_not_called()


class VibeWorkerTests(unittest.TestCase):
    def test_connect_builds_per_chat_vibe_home_and_cleanup_for_both_auths(self):
        with tempfile.TemporaryDirectory() as td:
            sec = Path(td)
            (sec / "mistral").write_text("sk-mistral-xyz\n", encoding="utf-8")
            with patch.object(worker, "SECRETS", sec), patch.object(
                worker, "ssh", side_effect=lambda p, cmd: [cmd]
            ), patch.object(worker.subprocess, "run") as run_mock, patch.object(
                worker.subprocess, "Popen"
            ) as popen_mock:
                stdin_writes = []
                popen_mock.return_value.stdin.write.side_effect = stdin_writes.append
                bundle = base64.b64encode(json.dumps({".env": "MISTRAL_API_KEY=abc\n"}).encode()).decode()

                worker.connect({"id": "p1", "auth": "mistral", "chats": {}}, access=bundle, chat_id="abc1")
                cmd = popen_mock.call_args[0][0][0]
                self.assertIn("/home/runner/.vibe-chats/abc1", cmd)
                self.assertIn("VIBE_TEST_DISABLE_KEYRING=1", cmd)
                self.assertIn("PYTHON_KEYRING_BACKEND=keyring.backends.fail.Keyring", cmd)
                self.assertIn("VIBE_TOKEN_STORE=file", cmd)
                self.assertIn("VIBE_DEFAULT_APPROVAL_POLICY=smart-approve", cmd)
                self.assertIn("/usr/local/bin/vibe-acp", cmd)
                self.assertIn("rm -f --", cmd)
                self.assertEqual(stdin_writes[-1], bundle + "\n")
                setup = next(c.args[0][0] for c in run_mock.call_args_list if "vibe-install.lock" in c.args[0][0])
                lock = json.loads((Path(__file__).parent / "vibe" / "wheels.json").read_text())
                self.assertIn("mistral-vibe==" + lock["version"], setup)

                worker.connect({"id": "p1", "auth": "mistral-api-key", "chats": {}}, access=None, chat_id="main")
                cmd2 = popen_mock.call_args[0][0][0]
                self.assertIn("/home/runner/.vibe-chats/main", cmd2)
                self.assertIn("MISTRAL_API_KEY", cmd2)
                self.assertIn("VIBE_TOKEN_STORE=memory", cmd2)
                self.assertIn("VIBE_DEFAULT_APPROVAL_POLICY=smart-approve", cmd2)
                for command, key in ((cmd, None), (cmd2, "dummy")):
                    self.assertNotIn("VIBE_MODELS", command)
                    self.assertNotIn("VIBE_MODELS", vibe_login._vibe_env(sec, api_key=key))
                    self.assertNotIn(
                        "VIBE_DEFAULT_APPROVAL_POLICY",
                        vibe_login._vibe_env(sec, api_key=key),
                    )
                self.assertEqual(stdin_writes[-1], "sk-mistral-xyz\n")

    def test_prepare_copy_vibe_profile_excludes_credentials_and_copies_db(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "workspace").mkdir()
            src = root / ".vibe-chats" / "main"
            (src / "logs" / "session").mkdir(parents=True)
            (src / ".env").write_text("MISTRAL_API_KEY=secret\n")
            (src / "oidc_tokens.json").write_text('{"version":1,"entries":{"a":"b"}}')
            (src / "auth_mechanism.json").write_text('{"mechanism":"oidc"}')
            (src / "logs" / "session" / "s1.json").write_text('{"id":"s1"}')
            db = sqlite3.connect(src / "sessions.db")
            db.execute("CREATE TABLE s(id TEXT)")
            db.execute("INSERT INTO s VALUES('s1')")
            db.commit()
            db.close()

            subprocess.run(
                [sys.executable, "-I", "-c", worker.PREPARE, "abc1", json.dumps([{}, "worktree", "main", False, True])],
                cwd=root,
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            dst = root / ".vibe-chats" / "abc1"
            self.assertTrue((dst / "logs" / "session" / "s1.json").is_file())
            self.assertFalse((dst / ".env").exists())
            self.assertFalse((dst / "oidc_tokens.json").exists())
            self.assertFalse((dst / "auth_mechanism.json").exists())
            conn = sqlite3.connect(dst / "sessions.db")
            self.assertEqual(conn.execute("SELECT id FROM s").fetchall(), [("s1",)])
            conn.close()


class VibeUsageTests(unittest.TestCase):
    def test_mistral_pricing_context_window_and_weekly_budget(self):
        rate = usage.lookup_pricing("devstral-2", auth="mistral")
        self.assertIsNotNone(rate)
        self.assertEqual(rate[1], "devstral-2")
        self.assertFalse(rate[2])
        self.assertEqual(usage.lookup_context_window("devstral-2"), 262_144)
        self.assertEqual(usage.lookup_context_window("unknown-mistral-x"), 262_144)

        for flash_id in (
            "mistral-5-flash",
            "mistral-5-0-flash",
            "mistral-5.0-flash",
            "mistral-flash-5-0",
            "mistral-flash-5-0-2",
        ):
            flash_rate = usage.lookup_pricing(flash_id, auth="mistral")
            self.assertIsNotNone(flash_rate, flash_id)
            self.assertEqual(flash_rate[0], usage.Rate(0.21, 0.025, 0.21, 0.60), flash_id)
            self.assertFalse(flash_rate[2], flash_id)
            self.assertEqual(usage.lookup_context_window(flash_id), 1_048_576, flash_id)

        for nano_id in (
            "mistral-5-nano",
            "mistral-5-0-nano",
            "mistral-5.0-nano",
            "mistral-nano-5-0",
            "mistral-nano-5-0-2",
        ):
            nano_rate = usage.lookup_pricing(nano_id, auth="mistral")
            self.assertIsNotNone(nano_rate, nano_id)
            self.assertEqual(nano_rate[0], usage.Rate(0.105, 0.0125, 0.105, 0.30), nano_id)
            self.assertFalse(nano_rate[2], nano_id)
            self.assertEqual(usage.lookup_context_window(nano_id), 1_048_576, nano_id)

        for large4_id in ("mistral-large-4", "mistral-large-4-0", "mistral-large-4.0"):
            large4_rate = usage.lookup_pricing(large4_id, auth="mistral")
            self.assertIsNotNone(large4_rate, large4_id)
            self.assertEqual(large4_rate[0], usage.Rate(0.70, 0.07, 0.70, 2.10), large4_id)
            self.assertFalse(large4_rate[2], large4_id)
            self.assertEqual(usage.lookup_context_window(large4_id), 1_048_576, large4_id)

        future_flash = usage.lookup_pricing("mistral-5.1-flash", auth="mistral")
        self.assertEqual(future_flash[1], "mistral-5-flash")
        self.assertTrue(future_flash[2])
        future_nano = usage.lookup_pricing("mistral-5.1-nano", auth="mistral")
        self.assertEqual(future_nano[1], "mistral-5-nano")
        self.assertTrue(future_nano[2])

        flash_cost = usage.prompt_cost(
            {
                "totalTokens": 3_000_000,
                "inputTokens": 1_000_000,
                "cachedReadTokens": 1_000_000,
                "outputTokens": 1_000_000,
            },
            model="mistral-5-0-flash",
            auth="mistral",
        )
        self.assertFalse(flash_cost["fallback"])
        self.assertAlmostEqual(flash_cost["usd"], 0.835, places=6)

        nano_cost = usage.prompt_cost(
            {
                "totalTokens": 3_000_000,
                "inputTokens": 1_000_000,
                "cachedReadTokens": 1_000_000,
                "outputTokens": 1_000_000,
            },
            model="mistral-5-0-nano",
            auth="mistral",
        )
        self.assertFalse(nano_cost["fallback"])
        self.assertAlmostEqual(nano_cost["usd"], 0.4175, places=6)

        now = 1_766_500_000.0
        records = [
            {
                "seq": 1,
                "time": now - 60,
                "chatId": "main",
                "event": {"role": "user", "text": "Hi", "auth": "mistral", "agent": "vibe", "model": "devstral-2"},
            },
            {
                "seq": 2,
                "time": now - 50,
                "chatId": "main",
                "event": {
                    "stopReason": "end_turn",
                    "usage": {"inputTokens": 100_000, "outputTokens": 10_000, "totalTokens": 110_000},
                },
            },
        ]
        report = usage.report(
            records,
            now=now,
            chat_id="main",
            chat_meta={"main": {"auth": "mistral", "model": "devstral-2"}},
            limits={
                "vibe": {
                    "state": "connected",
                    "plan": "Pro",
                    "groups": [{"id": "vibe", "name": "Mistral Vibe", "windows": [{"label": "Wochenfenster", "usedPercent": 20, "windowMins": 10080, "resetsAt": int(now + 3 * 86400)}]}],
                }
            },
        )
        self.assertGreater(report["cost"]["totalUsd"], 0)
        self.assertEqual(len(report["weeklyBudget"]["providers"]), 1)
        self.assertEqual(report["weeklyBudget"]["providers"][0]["provider"], "mistral")
        self.assertEqual(report["weeklyBudget"]["providers"][0]["label"], "Mistral Vibe")


class VibeApiIntegrationTests(unittest.TestCase):
    setUp = test_api.Lifecycle.setUp
    tearDown = test_api.Lifecycle.tearDown
    call = test_api.Lifecycle.call

    def test_mistral_chat_modes_thinking_fork_handoff_and_image_guard(self):
        secrets_dir = worker.STATE / "creds"
        secrets_dir.mkdir(mode=0o700, exist_ok=True)
        (secrets_dir / "hcloud").write_text("hc-test\n", encoding="utf-8")
        (secrets_dir / "mistral").write_text("sk-mistral-api\n", encoding="utf-8")

        events_seen = []

        class FakeVibeAgent:
            def __init__(self, *, support_images=True, require_load_before_fork=False):
                self.support_images = support_images
                self.require_load_before_fork = require_load_before_fork
                self.loaded = set()
                self.mode = "default"
                self.model = "devstral-2"
                self.thinking = "high"

            def handle(self, msg):
                method = msg.get("method")
                params = msg.get("params") or {}
                events_seen.append((method, params))
                if method == "initialize":
                    return {
                        "protocolVersion": 1,
                        "agentCapabilities": {
                            "loadSession": True,
                            "promptCapabilities": {"image": self.support_images},
                            "sessionCapabilities": {"fork": {}},
                        },
                    }
                if method == "authenticate":
                    raise AssertionError("vibe-acp must not receive authenticate for mistral-api-key")
                if method == "session/new":
                    self.loaded.add("vibe-1")
                    return {
                        "sessionId": "vibe-1",
                        "modes": {
                            "currentModeId": self.mode,
                            "availableModes": [
                                {"id": "default", "name": "Default"},
                                {"id": "accept-edits", "name": "Accept Edits"},
                                {"id": "auto-approve", "name": "Auto Approve"},
                            ],
                        },
                        "configOptions": [
                            {
                                "id": "model",
                                "currentValue": self.model,
                                "options": [
                                    {"value": "devstral-2", "name": "Devstral 2"},
                                    # The native catalog is still loading at session/new.
                                ],
                            },
                            {
                                "id": "thinking",
                                "currentValue": self.thinking,
                                "options": [
                                    {"value": "off"},
                                    {"value": "low"},
                                    {"value": "high"},
                                ],
                            },
                        ],
                    }
                if method == "session/load":
                    self.loaded.add(params["sessionId"])
                    return {"configOptions": [{"id": "model", "currentValue": self.model, "options": [{"value": "devstral-2"}, {"value": "mistral-5-0-flash"}]}, {"id": "thinking", "currentValue": self.thinking, "options": [{"value": "off"}, {"value": "low"}, {"value": "high"}]}]}
                if method == "session/fork":
                    if self.require_load_before_fork and params["sessionId"] not in self.loaded:
                        return {"__error__": {"code": -32002, "message": "Session not found"}}
                    return {"sessionId": "vibe-fork-2", "configOptions": [{"id": "model", "currentValue": self.model, "options": [{"value": "devstral-2"}, {"value": "mistral-5-0-flash"}]}, {"id": "thinking", "currentValue": self.thinking, "options": [{"value": "off"}, {"value": "low"}, {"value": "high"}]}]}
                if method == "session/set_mode":
                    self.mode = params["modeId"]
                    return {}
                if method == "session/set_config_option":
                    if params["configId"] == "model":
                        self.model = params["value"]
                    elif params["configId"] == "thinking":
                        self.thinking = params["value"]
                    return {"configOptions": [{"id": "model", "currentValue": self.model, "options": [{"value": "devstral-2"}, {"value": "mistral-5-0-flash"}]}, {"id": "thinking", "currentValue": self.thinking, "options": [{"value": "off"}, {"value": "low"}, {"value": "high"}]}]}
                if method == "session/prompt":
                    return {
                        "__updates__": [
                            {
                                "sessionId": params["sessionId"],
                                "update": {
                                    "sessionUpdate": "agent_message_chunk",
                                    "messageId": "m-vibe-1",
                                    "content": {"type": "text", "text": "Antwort von Mistral Vibe"},
                                },
                            }
                        ],
                        "stopReason": "end_turn",
                        "usage": {"inputTokens": 50, "outputTokens": 20, "totalTokens": 70},
                    }
                return {}

        class FakeProc:
            def __init__(self, handler):
                import io
                import queue

                self.handler = handler
                self._q = queue.SimpleQueue()
                self._closed = False
                self.stdin = self
                self.stdout = self

            def write(self, data):
                for line in data.splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    msg = json.loads(line)
                    if "id" not in msg:
                        continue
                    res = self.handler.handle(msg)
                    if isinstance(res, dict) and "__error__" in res:
                        self._q.put(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "error": res["__error__"]}) + "\n")
                    else:
                        if isinstance(res, dict) and "__updates__" in res:
                            for u in res.pop("__updates__"):
                                self._q.put(json.dumps({"jsonrpc": "2.0", "method": "session/update", "params": u}) + "\n")
                        self._q.put(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": res}) + "\n")

            def flush(self):
                pass

            def close(self):
                if not self._closed:
                    self._closed = True
                    self._q.put(None)

            def __iter__(self):
                while True:
                    item = self._q.get()
                    if item is None:
                        return
                    yield item

            def wait(self, timeout=None):
                return 0

            def kill(self):
                self.close()

        agent_impl = FakeVibeAgent(support_images=True, require_load_before_fork=True)

        with patch.object(vibe_login, "prompt", return_value="{}"), patch.object(worker, "SECRETS", secrets_dir), patch.object(
            worker, "find", return_value=None
        ), patch.object(
            worker, "create", return_value={"id": 99, "public_net": {"ipv4": {"ip": "127.0.0.1"}}}
        ), patch.object(
            worker, "ready", return_value=None
        ), patch.object(
            worker, "connect", side_effect=lambda p, access=None, chat_id="main": FakeProc(agent_impl)
        ), patch.object(
            vibe_login, "status", return_value={"state": "connected"}
        ), patch.object(
            vibe_login, "manage", side_effect=lambda action: {"state": "disconnected" if action == "logout" else "connected"}
        ), patch.object(
            vibe_login, "models", return_value={"devstral-2": ["off", "low", "high"], "devstral-small": ["off", "low"]}
        ), patch.object(
            vibe_login, "limits", return_value={"state": "connected", "plan": "Pro", "groups": []}
        ):
            # /projects/mistral endpoint works for status and manage actions.
            self.assertEqual(self.call("/mistral"), {"state": "connected"})
            self.assertEqual(self.call("/mistral", {"action": "logout"}), {"state": "disconnected"})
            self.assertEqual(self.call("/mistral", {"action": "login"}), {"state": "connected"})

            # Model discovery and limits endpoints include Vibe.
            opts = self.call("/model-options?auth=mistral-api-key")
            self.assertIn("devstral-2", opts)
            self.assertEqual(self.call("/models?auth=mistral"), ["devstral-2", "devstral-small"])
            lim = self.call("/limits?refresh=1")
            self.assertEqual(lim["vibe"]["plan"], "Pro")

            # Create Vibe project & run a turn with bypass -> auto-approve and thinking=low.
            p = self.call("", {"name": "vibe-proj", "auth": "mistral-api-key"}, 201)
            self.assertEqual(p["agent"], "vibe")
            self.assertEqual(p["auth"], "mistral-api-key")
            res = self.call(
                "/" + p["id"] + "/chat",
                {"prompt": "Hallo Vibe", "model": "mistral-5-0-flash", "effort": "low", "permissionMode": "bypass"},
            )
            self.assertEqual(res["stopReason"], "end_turn")
            self.assertIn(
                ("session/set_config_option", {"sessionId": "vibe-1", "configId": "model", "value": "mistral-5-0-flash"}),
                events_seen,
            )
            self.assertIn(("session/set_mode", {"sessionId": "vibe-1", "modeId": "auto-approve"}), events_seen)
            self.assertIn(
                ("session/set_config_option", {"sessionId": "vibe-1", "configId": "thinking", "value": "low"}),
                events_seen,
            )

            # Fork chat & verify v2 load-before-fork fallback succeeds and messageId is in _meta.
            forked = self.call("/" + p["id"] + "/fork", {"chatId": "main"}, 201)
            agent_impl.loaded.clear()
            res2 = self.call("/" + p["id"] + "/chat", {"chatId": forked["id"], "prompt": "Fork prompt"})
            self.assertEqual(res2["stopReason"], "end_turn")
            fork_calls = [m for m, _ in events_seen if m in ("session/load", "session/fork")]
            self.assertIn("session/load", fork_calls)
            self.assertIn("session/fork", fork_calls)
            fork_payloads = [pr for m, pr in events_seen if m == "session/fork"]
            self.assertTrue(fork_payloads)
            self.assertEqual(fork_payloads[-1].get("_meta"), {"messageId": "m-vibe-1"})
            self.assertNotIn("messageId", fork_payloads[-1])
            new_payloads = [pr for m, pr in events_seen if m == "session/new"]
            self.assertTrue(new_payloads and new_payloads[0]["mcpServers"])
            self.assertEqual(new_payloads[0]["mcpServers"][0]["type"], "http")
            self.assertEqual(new_payloads[0]["mcpServers"][0]["name"], "ai_controller")

            # When promptCapabilities.image is False (v2.x), image prompt gets a clear 409 error.
            agent_impl.support_images = False
            png = base64.b64encode(
                b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
                b"\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
            ).decode()
            img = self.call("/" + p["id"] + "/images", {"data": png, "name": "tiny.png"}, 201)
            err = self.call(
                "/" + p["id"] + "/chat",
                {"prompt": "Schau", "images": [img["id"]]},
                409,
            )
            self.assertIn("Mistral Vibe", err["error"])

    def test_smart_approve_skips_duplicate_review_and_merges_tool_call(self):
        secrets_dir = worker.STATE / "creds"
        secrets_dir.mkdir(mode=0o700, exist_ok=True)
        (secrets_dir / "hcloud").write_text("hc-test\n", encoding="utf-8")
        (secrets_dir / "mistral").write_text("sk-mistral-api\n", encoding="utf-8")

        class PermFakeProc:
            def __init__(self, *, offer_smart_approve=True):
                import queue

                self.offer_smart_approve = offer_smart_approve
                self._q = queue.SimpleQueue()
                self._closed = False
                self._pending_prompt_id = None
                self.perm_reply = None
                self.stdin = self
                self.stdout = self

            def write(self, data):
                for line in data.splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    msg = json.loads(line)
                    if "method" not in msg and msg.get("id") == 900:
                        self.perm_reply = msg.get("result")
                        self._q.put(
                            json.dumps(
                                {
                                    "jsonrpc": "2.0",
                                    "method": "session/update",
                                    "params": {
                                        "sessionId": "vibe-perm-1",
                                        "update": {
                                            "sessionUpdate": "agent_message_chunk",
                                            "content": {"type": "text", "text": "Erledigt"},
                                        },
                                    },
                                }
                            )
                            + "\n"
                        )
                        self._q.put(
                            json.dumps(
                                {
                                    "jsonrpc": "2.0",
                                    "id": self._pending_prompt_id,
                                    "result": {"stopReason": "end_turn"},
                                }
                            )
                            + "\n"
                        )
                        continue
                    method = msg.get("method")
                    mid = msg.get("id")
                    if method == "initialize":
                        self._q.put(
                            json.dumps(
                                {
                                    "jsonrpc": "2.0",
                                    "id": mid,
                                    "result": {"protocolVersion": 1, "agentCapabilities": {}},
                                }
                            )
                            + "\n"
                        )
                    elif method == "session/new":
                        modes = [
                            {"id": "ask", "name": "Ask"},
                            {"id": "accept-edits", "name": "Accept Edits"},
                            {"id": "auto-approve", "name": "Auto Approve"},
                        ]
                        cur = "accept-edits"
                        if self.offer_smart_approve:
                            modes.insert(2, {"id": "smart-approve", "name": "Smart Approve"})
                            cur = "smart-approve"
                        self._q.put(
                            json.dumps(
                                {
                                    "jsonrpc": "2.0",
                                    "id": mid,
                                    "result": {
                                        "sessionId": "vibe-perm-1",
                                        "modes": {"currentModeId": cur, "availableModes": modes},
                                        "configOptions": [
                                            {"id": "model", "currentValue": "devstral-2", "options": [{"value": "devstral-2"}]}
                                        ],
                                    },
                                }
                            )
                            + "\n"
                        )
                    elif method == "session/prompt":
                        self._pending_prompt_id = mid
                        # Like vibe-acp 3.x: full tool metadata comes on tool_call,
                        # while session/request_permission only carries toolCallId.
                        self._q.put(
                            json.dumps(
                                {
                                    "jsonrpc": "2.0",
                                    "method": "session/update",
                                    "params": {
                                        "sessionId": "vibe-perm-1",
                                        "update": {
                                            "sessionUpdate": "tool_call",
                                            "toolCallId": "tc-push-1",
                                            "title": "Run bash",
                                            "kind": "execute",
                                            "status": "pending",
                                            "rawInput": {"command": "git push origin main"},
                                        },
                                    },
                                }
                            )
                            + "\n"
                        )
                        self._q.put(
                            json.dumps(
                                {
                                    "jsonrpc": "2.0",
                                    "id": 900,
                                    "method": "session/request_permission",
                                    "params": {
                                        "sessionId": "vibe-perm-1",
                                        "toolCall": {"toolCallId": "tc-push-1"},
                                        "options": [
                                            {"optionId": "allow_once", "kind": "allow_once", "name": "Allow once"},
                                            {"optionId": "reject_once", "kind": "reject_once", "name": "Deny"},
                                        ],
                                    },
                                }
                            )
                            + "\n"
                        )

            def flush(self):
                pass

            def close(self):
                if not self._closed:
                    self._closed = True
                    self._q.put(None)

            def __iter__(self):
                while True:
                    item = self._q.get()
                    if item is None:
                        return
                    yield item

            def wait(self, timeout=None):
                return 0

            def kill(self):
                self.close()

        captured_forms = []

        def fake_wait_for_answer(pid, cid, form, seconds):
            captured_forms.append(form)
            return {"action": "accept", "content": {"permission": "allow_once"}}

        # 1. With smart-approve active: skip controller review, merge tool_call details.
        proc_smart = PermFakeProc(offer_smart_approve=True)
        with patch.object(worker, "SECRETS", secrets_dir), patch.object(
            worker, "find", return_value=None
        ), patch.object(
            worker, "create", return_value={"id": 101, "public_net": {"ipv4": {"ip": "127.0.0.1"}}}
        ), patch.object(
            worker, "ready", return_value=None
        ), patch.object(
            worker, "connect", return_value=proc_smart
        ), patch.object(
            api, "review_permission_request"
        ) as review_mock, patch.object(
            api, "wait_for_answer", side_effect=fake_wait_for_answer
        ):
            p = self.call("", {"name": "vibe-smart", "auth": "mistral-api-key"}, 201)
            res = self.call(
                "/" + p["id"] + "/chat",
                {"prompt": "Bitte pushen", "permissionMode": "auto", "supportsQuestions": True},
            )
        self.assertEqual(res["stopReason"], "end_turn")
        review_mock.assert_not_called()
        self.assertEqual(len(captured_forms), 1)
        self.assertEqual(captured_forms[0]["permissionRequest"]["command"], "git push origin main")
        self.assertEqual(captured_forms[0]["permissionRequest"]["title"], "Run bash")
        self.assertEqual(proc_smart.perm_reply, {"outcome": {"outcome": "selected", "optionId": "allow_once"}})

        # 2. Without smart-approve (fallback to accept-edits): controller review still runs with merged details.
        proc_fallback = PermFakeProc(offer_smart_approve=False)
        reviewed_infos = []

        def fake_review(pid, cid, auth, user_prompt, info):
            reviewed_infos.append(info)
            return "allow", "Passt"

        with patch.object(worker, "SECRETS", secrets_dir), patch.object(
            worker, "find", return_value=None
        ), patch.object(
            worker, "create", return_value={"id": 102, "public_net": {"ipv4": {"ip": "127.0.0.1"}}}
        ), patch.object(
            worker, "ready", return_value=None
        ), patch.object(
            worker, "connect", return_value=proc_fallback
        ), patch.object(
            api, "review_permission_request", side_effect=fake_review
        ):
            p2 = self.call("", {"name": "vibe-fallback", "auth": "mistral-api-key"}, 201)
            res2 = self.call(
                "/" + p2["id"] + "/chat",
                {"prompt": "Bitte pushen", "permissionMode": "auto", "supportsQuestions": True},
            )
        self.assertEqual(res2["stopReason"], "end_turn")
        self.assertEqual(len(reviewed_infos), 1)
        self.assertEqual(reviewed_infos[0]["command"], "git push origin main")
        self.assertEqual(reviewed_infos[0]["title"], "Run bash")
        self.assertEqual(proc_fallback.perm_reply, {"outcome": {"outcome": "selected", "optionId": "allow_once"}})


if __name__ == "__main__":
    unittest.main()
