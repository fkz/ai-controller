"""One private Google CLI profile per controller, with a timed browser login."""
import base64
import os
import queue
import shutil
import subprocess
import threading

import account
import worker

lock = threading.RLock()
pending = None
FILES = ("antigravity-oauth-token", "antigravity-oauth-token-unified",
         "antigravity-oauth-token-unified-session")


def home():
    return worker.STATE / "agy-login"


def credentials():
    folder = home() / ".gemini" / "antigravity-cli"
    return [folder / name for name in FILES]


def selected_token():
    # agy 1.6.1 checks marker existence, even when the file is empty.
    legacy, unified, marker = credentials()
    return ("unified", unified) if marker.is_file() else ("legacy", legacy)


def status():
    with lock:
        if pending:
            return dict(state="pending", url=pending[1])
        _, token = selected_token()
        return dict(state="connected" if token.is_file() and token.stat().st_size else "disconnected")


def access():
    with lock:
        if status()["state"] != "connected":
            raise account.LoginRequired("Bitte Antigravity anmelden.")
        mode, token = selected_token()
        return mode + " " + base64.b64encode(token.read_bytes()).decode()


def cancel(proc):
    global pending
    with lock:
        if pending and pending[0] is proc:
            pending = None
            proc.kill()
            proc.communicate()


def manage(action, code=None):
    global pending
    with lock:
        if action == "logout":
            if pending:
                cancel(pending[0])
            if home().exists():
                shutil.rmtree(home())
            return status()
        if action == "login":
            if status()["state"] != "disconnected":
                return status()
            home().mkdir(mode=0o700, parents=True, exist_ok=True)
            proc = subprocess.Popen(
                ["agy", "login", "--no-browser"], cwd=home(),
                env=dict(os.environ, HOME=str(home())), text=True,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            links = queue.Queue()

            def read_link():
                for line in proc.stdout:
                    if line.strip().startswith("https://accounts.google.com/"):
                        links.put(line.strip())
                        return
                links.put(None)

            reader = threading.Thread(target=read_link, daemon=True)
            reader.start()
            reader.join(15)
            url = None if reader.is_alive() else links.get_nowait()
            if not url:
                proc.kill()
                reader.join()
                proc.communicate()
                raise account.LoginRequired("Google-Anmeldung konnte nicht gestartet werden.")
            pending = proc, url
            timer = threading.Timer(600, cancel, args=(proc,))
            timer.daemon = True
            timer.start()
            return status()
        if action != "confirm" or not pending or not isinstance(code, str) or not code.strip():
            raise account.LoginRequired("Google-Anmeldung starten und Code eingeben.")
        proc, _ = pending
        pending = None
        try:
            proc.communicate(code.strip() + "\n", timeout=60)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
        if proc.returncode or status()["state"] != "connected":
            manage("logout")
            raise account.LoginRequired("Google-Anmeldung fehlgeschlagen. Bitte erneut anmelden.")
        return status()
