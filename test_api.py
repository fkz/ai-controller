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
import storage
import worker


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

    def test_roundtrip(self):
        self.call(token="wrong", code=401)
        pid = self.call("", {"name": "demo"}, 201)["id"]
        self.url += "/" + pid
        a, b = adapter("first", "hello"), adapter("first", "again")
        snap = dict(files={"demo": {}}, path="test")
        with patch.object(worker, "secret", return_value="key"), patch.object(
            worker,
            "create",
            return_value={"id": 123, "public_net": {"ipv4": {"ip": "localhost"}}},
        ) as create, patch.object(worker, "ready") as ready, patch.object(
            worker, "connect", side_effect=[a, b]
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
            self.assertEqual(len(self.call("/history")), 3)
            self.assertEqual(create.call_count, 1)
            self.call("/chat", {"prompt": "again"})
            self.assertEqual(create.call_count, 2)
            self.assertEqual(ready.call_args.args[1], "restored")
            calls = list(map(json.loads, b.stdin.getvalue().splitlines()))
            self.assertEqual(calls[1]["method"], "authenticate")
            load = calls[2]
            self.assertEqual(load["method"], "session/load")
            self.assertEqual(load["params"]["sessionId"], "first")
            self.assertEqual(len(self.call("/history")), 6)

    def test_integrity(self):
        with tempfile.TemporaryDirectory() as work, patch.object(storage, "transfer"):
            (Path(work) / "state.tgz").write_bytes(b"wrong")
            with self.assertRaises(ValueError):
                storage.restore(Path(work), dict(path="x", state="invalid"))

    def test_unrelated_server(self):
        with patch.object(
            worker, "cloud", return_value={"servers": [{"name": "foreign"}]}
        ) as cloud:
            with self.assertRaises(ValueError):
                worker.remove(dict(id="a", instance="b", vm=1))
            self.assertEqual(cloud.call_count, 1)
            self.assertEqual(cloud.call_args.args[0], "GET")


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
