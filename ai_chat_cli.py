"""CLI helper exposed as `ai-chat` to controller-side scripts."""

import argparse
import http.client
import json
import os
import socket
import sys
import urllib.error
import urllib.request


class _UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, socket_path, timeout=30):
        super().__init__("localhost", timeout=timeout)
        self._socket_path = socket_path

    def connect(self):
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self._socket_path)
        self.sock = sock


def _request(method, path, *, token, url="", socket_path="", payload=None, timeout=30):
    headers = {"Authorization": "Bearer " + token}
    body = None
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if socket_path:
        conn = _UnixHTTPConnection(socket_path, timeout=timeout)
        try:
            conn.request(method, path, body=body, headers=headers)
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, raw
        finally:
            conn.close()
    req = urllib.request.Request(
        url + path,
        data=body,
        headers=headers,
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")


def main():
    parser = argparse.ArgumentParser(
        prog="ai-chat",
        description="Start a chat or publish a widget from a controller script.",
    )
    action = parser.add_mutually_exclusive_group()
    action.add_argument(
        "--data", action="store_true",
        help="Publish a JSON object from stdin as this script's data for dashboard views.",
    )
    action.add_argument(
        "--widget", metavar="TITLE",
        help="Publish a static HTML fragment from stdin as this run's widget.",
    )
    action.add_argument(
        "--list-projects",
        action="store_true",
        help="List available project IDs as JSON.",
    )
    parser.add_argument(
        "-p",
        "--project",
        default=os.environ.get("AI_PROJECT_ID", ""),
        help="Target project ID (default: $AI_PROJECT_ID).",
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--new-chat",
        action="store_true",
        help="Create a new chat (default when --chat is omitted).",
    )
    group.add_argument("--chat", default=None, help="Existing chat ID (e.g. main).")
    parser.add_argument("-t", "--title", default=None, help="Optional title for a new chat.")
    parser.add_argument(
        "--auth",
        default=None,
        help="Auth method for a new chat (chatgpt, api-key, google, gemini-api-key, mistral, mistral-api-key).",
    )
    parser.add_argument("--model", default=None, help="Optional model ID.")
    parser.add_argument("--effort", default=None, help="Optional reasoning effort.")
    parser.add_argument(
        "--permission-mode",
        default=None,
        choices=("auto", "bypass", "accept-edits", "default"),
        help="Permission mode.",
    )
    parser.add_argument("-m", "--prompt", default=None, help="Prompt text to send.")
    parser.add_argument("--stdin", action="store_true", help="Read prompt text from stdin.")
    parser.add_argument(
        "--wait",
        action="store_true",
        help="Wait until the AI turn finishes.",
    )
    args = parser.parse_args()

    url = os.environ.get("AI_TRIGGER_URL", "").rstrip("/")
    socket_path = os.environ.get("AI_TRIGGER_SOCKET", "").strip()
    token = os.environ.get("AI_TRIGGER_TOKEN", "")
    if (not url and not socket_path) or not token:
        print("ai-chat: AI_TRIGGER_URL/AI_TRIGGER_SOCKET/AI_TRIGGER_TOKEN not configured.", file=sys.stderr)
        return 2

    if args.data or args.widget is not None:
        try:
            payload = {"project": args.project, "chatId": args.chat}
            if args.data:
                raw = sys.stdin.buffer.read(65537)
                if len(raw) > 65536:
                    raise ValueError("JSON-Ausgabe ist größer als 64 KiB.")
                payload["data"] = json.loads(raw.decode("utf-8"))
            else:
                payload.update(title=args.widget, html=sys.stdin.read(32769))
            status, raw = _request(
                "POST", "/widget", token=token, url=url, socket_path=socket_path,
                payload=payload,
            )
            if 200 <= status < 300:
                return 0
            print("ai-chat:", raw, file=sys.stderr)
        except Exception as exc:
            print(f"ai-chat: {exc}", file=sys.stderr)
        return 1

    if args.list_projects:
        try:
            status, raw = _request(
                "GET", "/projects", token=token, url=url, socket_path=socket_path, timeout=30
            )
            if 200 <= status < 300:
                sys.stdout.write(raw + "\n")
                return 0
            sys.stderr.write(raw + "\n")
            return 1
        except Exception as exc:
            print(f"ai-chat: {exc}", file=sys.stderr)
            return 1

    parts = []
    if args.prompt:
        parts.append(args.prompt)
    if args.stdin or (not args.prompt and not sys.stdin.isatty()):
        stdin_text = sys.stdin.read()
        if stdin_text:
            parts.append(stdin_text)
    prompt = "\n\n".join(p for p in parts if p).strip()
    if not prompt:
        print("ai-chat: Prompt fehlt (--prompt oder stdin verwenden).", file=sys.stderr)
        return 2

    project = (args.project or "").strip()
    if not project:
        print(
            "ai-chat: Projekt-ID fehlt (--project oder AI_PROJECT_ID setzen).",
            file=sys.stderr,
        )
        return 2

    payload = {
        "project": project,
        "prompt": prompt,
        "newChat": args.chat is None,
        "wait": bool(args.wait),
    }
    if args.chat is not None:
        payload["chatId"] = args.chat
    if args.title is not None:
        payload["title"] = args.title
    if args.auth is not None:
        payload["auth"] = args.auth
    if args.model is not None:
        payload["model"] = args.model
    if args.effort is not None:
        payload["effort"] = args.effort
    if args.permission_mode is not None:
        payload["permissionMode"] = args.permission_mode

    timeout = 3600 if args.wait else 30
    try:
        status, body = _request(
            "POST",
            "/trigger",
            token=token,
            url=url,
            socket_path=socket_path,
            payload=payload,
            timeout=timeout,
        )
        if 200 <= status < 300:
            sys.stdout.write(body + "\n")
            return 0
        try:
            err = json.loads(body).get("error", body)
        except ValueError:
            err = body
        print(f"ai-chat: {err}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"ai-chat: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
