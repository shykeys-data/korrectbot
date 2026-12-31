"""Security tests: dashboard auth over real HTTP, brute-force lockout, token redaction.   pytest tests/"""
import http.client
import logging
import os
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.dirname(__file__))

from brand import apply_test_brand

from bot.config import Settings, read_yaml
from bot.dashboard import COOKIE, AuthThrottle, Dashboard, _make_handler, session_value
from bot.redact import RedactingFormatter, redact

ROOT = os.path.join(os.path.dirname(__file__), "..")
TOKEN = "dash-token-0123456789abcdef"
BOT_TOKEN = "123456789:AAH-abcdefghijklmnopqrstuvwxyz_0123"


def make_settings(dashboard_token: str = TOKEN) -> Settings:
    tmp = tempfile.mkdtemp()
    return Settings(
        token=BOT_TOKEN, group_chat_id=-1001, admin_log_chat_id=None, owner_ids={1}, config_admin_ids=set(),
        alert_user_ids={1}, safe_browsing_key="", dashboard_token=dashboard_token, dashboard_host="127.0.0.1",
        dashboard_port=0, db_path=os.path.join(tmp, "db.sqlite"), config_path=os.path.join(ROOT, "config.yaml"),
        log_level="INFO", cfg=apply_test_brand(read_yaml(os.path.join(ROOT, "config.yaml"))))


class DashboardHttp(unittest.TestCase):
    def start(self, dashboard_token: str = TOKEN, throttle: AuthThrottle | None = None) -> None:
        dash = Dashboard(make_settings(dashboard_token))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(dash, throttle))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(dash.db.conn.close if hasattr(dash.db, "conn") else (lambda: None))

    def get(self, path: str, headers: dict[str, str] | None = None) -> tuple[int, dict[str, str], bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=5)
        conn.request("GET", path, headers=headers or {})
        res = conn.getresponse()
        body = res.read()
        conn.close()
        return res.status, {k.lower(): v for k, v in res.getheaders()}, body

    def login(self, headers: dict[str, str] | None = None) -> tuple[int, dict[str, str]]:
        status, h, _ = self.get(f"/?token={TOKEN}&days=7", headers)
        return status, h

    def test_health_is_public(self):
        self.start()
        status, _, body = self.get("/health")
        self.assertEqual((status, body), (200, b"ok"))

    def test_token_is_swapped_for_cookie_and_stripped_from_url(self):
        self.start()
        status, h = self.login()
        self.assertEqual(status, 303)
        self.assertEqual(h["location"], "/?days=7")
        cookie = h["set-cookie"]
        self.assertIn(f"{COOKIE}={session_value(TOKEN)}", cookie)
        self.assertNotIn(TOKEN, cookie, "cookie must not carry the raw token")
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        self.assertNotIn("Secure", cookie, "no Secure flag over plain http, or the browser drops the cookie")

    def test_secure_cookie_behind_https_proxy(self):
        self.start()
        _, h = self.login({"X-Forwarded-Proto": "https"})
        self.assertIn("; Secure", h["set-cookie"])

    def test_cookie_opens_pages_and_exports(self):
        self.start()
        cookie = {"Cookie": f"{COOKIE}={session_value(TOKEN)}"}
        status, h, body = self.get("/?days=7", cookie)
        self.assertEqual(status, 200)
        self.assertIn(b"KorrectBot", body)
        self.assertIn(b"Acme Community", body)
        self.assertIn("default-src 'none'", h["content-security-policy"])
        self.assertEqual(h["x-frame-options"], "DENY")
        self.assertEqual(h["cache-control"], "no-store")
        for path in ("/members", "/audit", "/member?id=5", "/member?id=abc"):
            self.assertEqual(self.get(path, cookie)[0], 200, path)
        status, h, body = self.get("/export/members.csv?days=7", cookie)
        self.assertEqual(status, 200)
        self.assertIn("attachment", h["content-disposition"])
        self.assertEqual(self.get("/nope", cookie)[0], 404)

    def test_missing_or_forged_cookie_is_refused(self):
        self.start()
        self.assertEqual(self.get("/")[0], 401)
        self.assertEqual(self.get("/", {"Cookie": f"{COOKIE}={TOKEN}"})[0], 401, "raw token is not a valid session")
        self.assertEqual(self.get("/export/audit.csv", {"Cookie": f"{COOKIE}=forged"})[0], 401)

    def test_ip_is_locked_after_repeated_wrong_tokens(self):
        self.start(throttle=AuthThrottle(max_failures=3))
        for _ in range(3):
            self.assertEqual(self.get("/?token=wrong")[0], 401)
        status, h, _ = self.get(f"/?token={TOKEN}")
        self.assertEqual(status, 429, "even the right token is refused while locked")
        self.assertEqual(h["retry-after"], "900")

    def test_no_token_configured_shows_status_only(self):
        self.start(dashboard_token="")
        status, _, body = self.get("/members")
        self.assertEqual(status, 200)
        self.assertNotIn(b"Member", body)


class Throttle(unittest.TestCase):
    def test_window_expires(self):
        t = AuthThrottle(max_failures=2, window_s=60)
        t.fail("a", now=0)
        t.fail("a", now=1)
        self.assertTrue(t.blocked("a", now=2))
        self.assertFalse(t.blocked("b", now=2))
        self.assertFalse(t.blocked("a", now=100), "old failures age out")

    def test_reset_on_success(self):
        t = AuthThrottle(max_failures=1)
        t.fail("a")
        t.reset("a")
        self.assertFalse(t.blocked("a"))


class Redaction(unittest.TestCase):
    def test_token_in_url_is_hidden(self):
        text = f"POST https://api.telegram.org/bot{BOT_TOKEN}/sendMessage failed"
        self.assertNotIn(BOT_TOKEN, redact(text))
        self.assertEqual(redact(f"/bot{BOT_TOKEN}/getMe"), "/bot[REDACTED_TOKEN]/getMe")

    def test_known_secrets_and_short_values(self):
        self.assertEqual(redact("token=dash secret!", "dash secret"), "token=[REDACTED]!")
        self.assertEqual(redact("short", "abc"), "short")

    def test_formatter_scrubs_tracebacks(self):
        fmt = RedactingFormatter("%(message)s", (TOKEN,))
        try:
            raise RuntimeError(f"boom {BOT_TOKEN} {TOKEN}")
        except RuntimeError:
            record = logging.LogRecord("t", logging.ERROR, __file__, 1, "failed", None, sys.exc_info())
        out = fmt.format(record)
        self.assertIn("RuntimeError", out)
        self.assertNotIn(BOT_TOKEN, out)
        self.assertNotIn(TOKEN, out)


class RulesTemplate(unittest.TestCase):
    def test_group_name_is_filled_in(self):
        s = make_settings()
        self.assertIn("Acme Community — Community Rules", s.get("rules"))
        self.assertNotIn("{group}", s.get("rules"))


if __name__ == "__main__":
    unittest.main()
