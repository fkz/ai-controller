"""Loopback Streamable HTTP MCP server exposing project scripts and secrets to VMs over SSH -R."""

import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets as pysecrets
import threading

SERVER_NAME = "ai_controller"
SCRIPT_HINT = (
    "For project scripts, deployments or automation managed by the controller, "
    "call list_scripts on ai_controller first. These scripts are stored outside the workspace."
)

TOOLS = [
    {
        "name": "list_secrets",
        "description": (
            "List secret names and descriptions available on the controller and show which ones "
            "are currently granted to this chat or project (with scope 'chat' under "
            "/home/runner/.chat-secrets/<chatId>/<name> or 'project' under "
            "/home/runner/.secrets/<name>). Always use the exact returned path. "
            "Never returns secret values."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "request_secret",
        "description": (
            "Request access to a secret from the controller. The user must interactively approve "
            "the request and chooses whether to grant it only for this chat or for the whole "
            "project. If approved, the secret is written with mode 0600 (either under "
            "/home/runner/.chat-secrets/<chatId>/<name> for chat-only grants or "
            "/home/runner/.secrets/<name> for project-wide grants) and only the file path and "
            "scope are returned (never the secret value)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": (
                        "Secret name (alphanumeric, dots, underscores, hyphens; "
                        "e.g. github-token or deploy.env)."
                    ),
                },
                "reason": {
                    "type": "string",
                    "description": "Short explanation of why this secret is needed.",
                },
            },
            "required": ["name", "reason"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_scripts",
        "description": (
            "Find scripts enabled for this project, including deployment and automation scripts. "
            "Call this before run_script. Controller scripts are stored outside the workspace. "
            "Scripts run with their own isolated secrets that are never exposed to the workspace "
            "or agent. Never returns script source code or secret values."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "run_script",
        "description": (
            "Execute a controller-managed script enabled for this project without gaining access "
            "to the secrets or tokens it uses. Depending on project settings, the user may be "
            "prompted to approve the run. Returns exitCode, durationMs, stdout, and stderr with "
            "any bound secret values redacted."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": "Name of an enabled script from list_scripts (e.g. deploy).",
                },
                "reason": {
                    "type": "string",
                    "description": "Short explanation of why this script should run now.",
                },
                "args": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional positional arguments passed to the script.",
                },
            },
            "required": ["name", "reason"],
            "additionalProperties": False,
        },
    },
]


class SecretsMcpServer:
    def __init__(self, version="0.0.0"):
        self.version = version
        self._lock = threading.Lock()
        self._sessions = {}
        self._used_ports = {}
        self._server = None
        self._thread = None

    def ensure_started(self):
        with self._lock:
            if self._server is not None:
                return self._server.server_port
            outer = self

            class Handler(BaseHTTPRequestHandler):
                def log_message(self, fmt, *args):
                    pass

                def _auth(self):
                    header = self.headers.get("Authorization", "")
                    if not header.startswith("Bearer "):
                        return None
                    supplied = header[7:]
                    return outer._lookup(supplied)

                def _send_json(self, status, payload, extra_headers=None):
                    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "no-store")
                    for key, value in (extra_headers or {}).items():
                        self.send_header(key, value)
                    self.end_headers()
                    self.wfile.write(data)

                def do_GET(self):
                    if self.path != "/mcp":
                        return self._send_json(404, {"error": "Not found"})
                    if not self._auth():
                        return self._send_json(401, {"error": "Unauthorized"})
                    self.send_response(405)
                    self.send_header("Allow", "POST, DELETE")
                    self.send_header("Content-Length", "0")
                    self.end_headers()

                def do_DELETE(self):
                    if self.path != "/mcp":
                        return self._send_json(404, {"error": "Not found"})
                    if not self._auth():
                        return self._send_json(401, {"error": "Unauthorized"})
                    self.send_response(204)
                    self.end_headers()

                def do_POST(self):
                    if self.path != "/mcp":
                        return self._send_json(404, {"error": "Not found"})
                    session = self._auth()
                    if not session:
                        return self._send_json(401, {"error": "Unauthorized"})
                    try:
                        length = int(self.headers.get("Content-Length", "0"))
                    except ValueError:
                        return self._send_json(400, {"error": "Invalid Content-Length"})
                    if not 0 < length <= 1048576:
                        return self._send_json(413, {"error": "Payload too large"})
                    try:
                        raw = json.loads(self.rfile.read(length))
                    except (ValueError, UnicodeDecodeError):
                        return self._send_json(
                            400,
                            {
                                "jsonrpc": "2.0",
                                "id": None,
                                "error": {"code": -32700, "message": "Parse error"},
                            },
                        )

                    batch = isinstance(raw, list)
                    messages = raw if batch else [raw]
                    responses = []
                    extra_headers = {}
                    for msg in messages:
                        if not isinstance(msg, dict):
                            responses.append(
                                {
                                    "jsonrpc": "2.0",
                                    "id": None,
                                    "error": {"code": -32600, "message": "Invalid Request"},
                                }
                            )
                            continue
                        reply, headers = outer._dispatch(session, msg)
                        if headers:
                            extra_headers.update(headers)
                        if reply is not None:
                            responses.append(reply)

                    if not responses:
                        self.send_response(202)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    self._send_json(
                        200,
                        responses if batch else responses[0],
                        extra_headers=extra_headers,
                    )

            self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            self._server.daemon_threads = True
            self._thread = threading.Thread(
                target=self._server.serve_forever, daemon=True
            )
            self._thread.start()
            return self._server.server_port

    def close(self):
        with self._lock:
            server = self._server
            self._server = None
            self._sessions.clear()
            self._used_ports.clear()
        if server is not None:
            server.shutdown()
            server.server_close()

    def register(
        self,
        pid,
        cid,
        on_list,
        on_request,
        touch,
        *,
        on_list_scripts=None,
        on_run_script=None,
    ):
        local_port = self.ensure_started()
        token = pysecrets.token_urlsafe(32)
        with self._lock:
            used = self._used_ports.setdefault(pid, set())
            remote_port = None
            for _ in range(100):
                candidate = 40000 + pysecrets.randbelow(20000)
                if candidate not in used:
                    remote_port = candidate
                    used.add(candidate)
                    break
            if remote_port is None:
                raise RuntimeError("No free MCP tunnel port")
            self._sessions[token] = {
                "pid": pid,
                "cid": cid,
                "on_list": on_list,
                "on_request": on_request,
                "on_list_scripts": on_list_scripts,
                "on_run_script": on_run_script,
                "touch": touch,
                "remote_port": remote_port,
                "session_id": pysecrets.token_hex(16),
            }
        return token, remote_port, local_port

    def unregister(self, token):
        with self._lock:
            info = self._sessions.pop(token, None)
            if info:
                used = self._used_ports.get(info["pid"])
                if used:
                    used.discard(info["remote_port"])
                    if not used:
                        self._used_ports.pop(info["pid"], None)

    def _lookup(self, supplied):
        with self._lock:
            for token, info in self._sessions.items():
                if hmac.compare_digest(token, supplied):
                    return info
        return None

    def _dispatch(self, session, msg):
        method = msg.get("method")
        has_id = "id" in msg and msg["id"] is not None
        req_id = msg.get("id")
        if not has_id:
            return None, None
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        if method == "initialize":
            proto = params.get("protocolVersion")
            if not isinstance(proto, str) or not proto:
                proto = "2025-03-26"
            return (
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": proto,
                        "capabilities": {"tools": {}},
                        "instructions": "This server provides project scripts and secrets. " + SCRIPT_HINT,
                        "serverInfo": {
                            "name": SERVER_NAME,
                            "version": self.version,
                        },
                    },
                },
                {"Mcp-Session-Id": session["session_id"]},
            )
        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}, None
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}, None
        if method == "tools/call":
            tool_name = params.get("name")
            arguments = params.get("arguments")
            if not isinstance(arguments, dict):
                arguments = {}
            session["touch"]()
            try:
                if tool_name == "list_secrets":
                    payload = session["on_list"]()
                    return self._tool_ok(req_id, payload), None
                if tool_name == "request_secret":
                    secret_name = arguments.get("name")
                    reason = arguments.get("reason")
                    payload = session["on_request"](secret_name, reason)
                    return self._tool_ok(req_id, payload), None
                if tool_name == "list_scripts":
                    handler = session.get("on_list_scripts")
                    payload = handler() if handler else {"scripts": []}
                    return self._tool_ok(req_id, payload), None
                if tool_name == "run_script":
                    handler = session.get("on_run_script")
                    if not handler:
                        return self._tool_error(req_id, "Skript-Ausführung nicht verfügbar."), None
                    script_name = arguments.get("name")
                    reason = arguments.get("reason")
                    args = arguments.get("args")
                    payload = handler(script_name, reason, args)
                    return self._tool_ok(req_id, payload), None
                return (
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32602, "message": f"Unknown tool: {tool_name}"},
                    },
                    None,
                )
            except ValueError as exc:
                return self._tool_error(req_id, str(exc)), None
            except Exception as exc:
                return self._tool_error(req_id, f"Operation failed: {type(exc).__name__}"), None
            finally:
                session["touch"]()
        return (
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": "Method not found"},
            },
            None,
        )

    @staticmethod
    def _tool_ok(req_id, payload):
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "content": [
                    {"type": "text", "text": json.dumps(payload, ensure_ascii=False)}
                ],
                "isError": False,
            },
        }

    @staticmethod
    def _tool_error(req_id, message):
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "content": [{"type": "text", "text": message}],
                "isError": True,
            },
        }
