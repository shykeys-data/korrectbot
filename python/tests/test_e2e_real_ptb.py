"""End-to-end: run the real bot process (real python-telegram-bot) against a fake Telegram Bot API server.

Skipped automatically when python-telegram-bot isn't installed (the other tests use a stub).
"""
import importlib.util
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import yaml

sys.path.insert(0, os.path.dirname(__file__))
from brand import apply_test_brand

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
BOT_TOKEN = "123456789:AAH-abcdefghijklmnopqrstuvwxyz_0123"
GROUP, ADMIN_CHAT = -1001234567890, -1009876543210
HAVE_PTB = importlib.util.find_spec("telegram") is not None and importlib.util.find_spec("telegram.ext") is not None


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _parse_params(raw: bytes, ctype: str) -> dict:
    """PTB sends url-encoded forms whose values are JSON-encoded; other clients send JSON."""
    if "json" in ctype:
        try:
            return json.loads(raw or b"{}")
        except ValueError:
            return {}
    out: dict = {}
    for key, values in urllib.parse.parse_qs(raw.decode("utf-8", "replace")).items():
        try:
            out[key] = json.loads(values[0])
        except ValueError:
            out[key] = values[0]
    return out


class FakeTelegram:
    """Minimal Bot API: records every call and feeds one queued batch of updates to getUpdates."""

    def __init__(self, updates: list[dict]):
        self.calls: list[tuple[str, dict]] = []
        self.pending = list(updates)
        self.lock = threading.Lock()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_a):
                pass

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                method = self.path.rsplit("/", 1)[-1]
                params = _parse_params(raw, self.headers.get("Content-Type", ""))
                result = fake.answer(method, params)
                body = json.dumps({"ok": True, "result": result}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):  # bot shut down mid long-poll
                    pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def answer(self, method: str, params: dict):
        with self.lock:
            self.calls.append((method, params))
        me = {"id": 999, "is_bot": True, "first_name": "KorrectBot", "username": "korrectbot_test"}
        if method == "getMe":
            return me
        if method == "getUpdates":
            with self.lock:
                batch, self.pending = self.pending, []
            if not batch:
                time.sleep(0.2)
            return batch
        if method == "sendMessage":
            return {"message_id": 7000 + len(self.calls), "date": int(time.time()),
                    "chat": {"id": params.get("chat_id"), "type": "supergroup", "title": "Acme"},
                    "from": me, "text": str(params.get("text", ""))[:100]}
        if method == "getChatAdministrators":
            return [{"status": "creator", "is_anonymous": False,
                     "user": {"id": 1, "is_bot": False, "first_name": "Kingsley", "username": "kingsley_dev"}}]
        if method == "getChat":
            return {"id": GROUP, "type": "supergroup", "title": "Acme",
                    "permissions": {"can_send_messages": True}, "accent_color_id": 0, "max_reaction_count": 11}
        if method == "getUserProfilePhotos":
            return {"total_count": 0, "photos": []}
        if method == "getChatMember":
            return {"status": "member", "user": {"id": int(params.get("user_id") or 0), "is_bot": False, "first_name": "X"}}
        return True

    def named(self, method: str) -> list[dict]:
        with self.lock:
            return [p for m, p in self.calls if m == method]

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@unittest.skipUnless(HAVE_PTB, "python-telegram-bot not installed")
class RealBotProcess(unittest.TestCase):
    def test_phishing_link_is_deleted_and_admins_alerted(self):
        scammer = {"id": 555, "is_bot": False, "first_name": "Ade"}
        chat = {"id": GROUP, "type": "supergroup", "title": "Acme"}
        update = {"update_id": 1, "message": {"message_id": 42, "date": int(time.time()), "chat": chat,
                                              "from": scammer, "text": "claim your bonus at acme-airdrop.xyz now"}}
        tg = FakeTelegram([update])
        self.addCleanup(tg.close)

        tmp = tempfile.mkdtemp()
        with open(os.path.join(ROOT, "config.yaml"), encoding="utf-8") as fh:
            cfg = apply_test_brand(yaml.safe_load(fh))
        cfg_path = os.path.join(tmp, "config.yaml")
        with open(cfg_path, "w", encoding="utf-8") as fh:
            yaml.safe_dump(cfg, fh, allow_unicode=True)

        dash_port = _free_port()
        env = {**os.environ, "BOT_TOKEN": BOT_TOKEN, "GROUP_CHAT_ID": str(GROUP), "ADMIN_LOG_CHAT_ID": str(ADMIN_CHAT),
               "OWNER_IDS": "1", "TELEGRAM_API_BASE": tg.base, "CONFIG_PATH": cfg_path,
               "DB_PATH": os.path.join(tmp, "bot.db"), "DASHBOARD_TOKEN": "e2e-dashboard-token-0123456789",
               "DASHBOARD_HOST": "127.0.0.1", "DASHBOARD_PORT": str(dash_port), "LOG_LEVEL": "INFO",
               "PYTHONDONTWRITEBYTECODE": "1"}
        proc = subprocess.Popen([sys.executable, "-m", "bot.main"], cwd=ROOT, env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            deadline = time.time() + 30
            while time.time() < deadline and not any(p.get("message_id") == 42 for p in tg.named("deleteMessage")):
                if proc.poll() is not None:
                    break
                time.sleep(0.2)
            if proc.poll() is not None or not any(p.get("message_id") == 42 for p in tg.named("deleteMessage")):
                proc.terminate()
                self.fail("bot did not act; output:\n" + proc.communicate(timeout=15)[0][-4000:])
            self.assertTrue(tg.named("setMyCommands"), "commands registered")
            self.assertTrue(any(p.get("message_id") == 42 for p in tg.named("deleteMessage")), "phishing message deleted")
            for _ in range(50):
                if any(p.get("chat_id") == ADMIN_CHAT for p in tg.named("sendMessage")):
                    break
                time.sleep(0.1)
            self.assertTrue(any(p.get("chat_id") == ADMIN_CHAT for p in tg.named("sendMessage")), "admins alerted")
            with urllib.request.urlopen(f"http://127.0.0.1:{dash_port}/health", timeout=5) as res:
                self.assertEqual(res.read(), b"ok")
        finally:
            proc.terminate()
            try:
                out, _ = proc.communicate(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
                out, _ = proc.communicate()
        self.assertNotIn(BOT_TOKEN, out, "bot token must never appear in logs")
        self.assertNotIn("Traceback", out, out[-3000:])


if __name__ == "__main__":
    unittest.main()
