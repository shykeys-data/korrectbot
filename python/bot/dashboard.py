"""FR-15 web moderation & community dashboard (Combot-style) — Python standard library only.

Open  https://<your-domain>/?token=<DASHBOARD_TOKEN> once. The bot swaps the token for a session cookie and
redirects to a clean URL, so the token does not stay in the address bar or browser history.
Put it behind HTTPS (Caddy/Nginx or a Cloudflare tunnel) — see docs/VPS_SETUP.md.
"""
from __future__ import annotations

import hashlib
import hmac
import html
import logging
import threading
import time
from datetime import datetime, timedelta
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

from .config import VERSION, Settings
from .db import Database
from .safety.lang import LANG_NAMES

log = logging.getLogger(__name__)
e = html.escape

CSS = """
:root{--bg:#f6f7f9;--card:#fff;--ink:#14171c;--muted:#6b7280;--line:#e5e7eb;--accent:#0b7a5c;--warn:#b45309;--bad:#b91c1c;--chip:#eef2f7}
@media (prefers-color-scheme:dark){:root{--bg:#0f1115;--card:#171a21;--ink:#e8eaed;--muted:#9aa3af;--line:#262b35;--accent:#34d399;--warn:#fbbf24;--bad:#f87171;--chip:#1f2430}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.45 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
header{display:flex;flex-wrap:wrap;gap:12px;align-items:center;justify-content:space-between;padding:16px 20px;border-bottom:1px solid var(--line);background:var(--card)}
header h1{font-size:17px;margin:0}header .sub{color:var(--muted);font-size:12px}
nav a{color:var(--ink);text-decoration:none;padding:6px 10px;border-radius:8px;background:var(--chip);margin-left:6px;font-size:13px}
nav a.on{background:var(--accent);color:#fff}
main{max-width:1200px;margin:0 auto;padding:16px}
.grid{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(150px,1fr))}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px 14px}
.kpi .v{font-size:22px;font-weight:650;font-variant-numeric:tabular-nums}.kpi .l{color:var(--muted);font-size:12px}
.row{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));margin-top:12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px;overflow:auto}
.card h2{font-size:14px;margin:0 0 10px}
table{width:100%;border-collapse:collapse;font-size:13px}th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line);white-space:nowrap}
th{color:var(--muted);font-weight:500}td.n{text-align:right;font-variant-numeric:tabular-nums}
.bar{height:8px;border-radius:4px;background:var(--accent);opacity:.85}
.sev-high{color:var(--bad);font-weight:600}.sev-medium{color:var(--warn)}
a{color:var(--accent)}.muted{color:var(--muted)}
form.find{display:flex;gap:6px}form.find input{flex:1;padding:6px 8px;border:1px solid var(--line);border-radius:8px;background:var(--bg);color:var(--ink)}
"""


def _bars(rows: list[tuple[str, int]], label_fn=lambda x: x) -> str:
    total = max((c for _, c in rows), default=0) or 1
    out = ["<table>"]
    for k, c in rows:
        out.append(f"<tr><td>{e(str(label_fn(k)))}</td><td style='width:45%'><div class='bar' "
                   f"style='width:{max(2, c * 100 // total)}%'></div></td><td class='n'>{c:,}</td></tr>")
    out.append("</table>" if rows else "<p class='muted'>No data yet.</p>")
    return "".join(out)


def _name(r) -> str:
    n = f"{r['first_name'] or ''} {r['last_name'] or ''}".strip() if "last_name" in r.keys() else (r["first_name"] or "")  # noqa: SIM118 (sqlite3.Row: `in` checks values)
    u = f" <span class='muted'>@{e(r['username'])}</span>" if r["username"] else ""
    return f"{e(n or str(r['user_id']))}{u}"


PALETTE = ["#10b981", "#6366f1", "#ef4444", "#f59e0b"]


def svg_chart(labels: list[str], series: list[tuple[str, list[int]]], kind: str = "line") -> str:
    """Self-contained SVG line/bar chart (no external scripts, works offline and behind firewalls)."""
    w, h, pl, pr, pt, pb = 560, 220, 36, 10, 10, 26
    n = max(len(labels), 1)
    top = max([max(v) for _, v in series if v] + [1])
    iw, ih = w - pl - pr, h - pt - pb

    def x(i):
        return pl + (iw * (i + 0.5) / n)

    def y(v):
        return pt + ih - ih * v / top

    parts = [f"<svg viewBox='0 0 {w} {h}' width='100%' role='img' style='max-height:260px'>"]
    for frac in (0, 0.5, 1):
        yy = pt + ih - ih * frac
        parts.append(f"<line x1='{pl}' x2='{w - pr}' y1='{yy:.1f}' y2='{yy:.1f}' stroke='var(--line)'/>"
                     f"<text x='{pl - 6}' y='{yy + 4:.1f}' font-size='10' text-anchor='end' fill='var(--muted)'>"
                     f"{int(top * frac):,}</text>")
    step = max(1, n // 8)
    for i, lab in enumerate(labels):
        if i % step == 0:
            parts.append(f"<text x='{x(i):.1f}' y='{h - 8}' font-size='10' text-anchor='middle' "
                         f"fill='var(--muted)'>{e(lab)}</text>")
    if kind == "bar":
        k = len(series)
        bw = max(2.0, iw / n / (k + 1))
        for si, (name, vals) in enumerate(series):
            for i, v in enumerate(vals):
                bx = x(i) - bw * k / 2 + si * bw
                parts.append(f"<rect x='{bx:.1f}' y='{y(v):.1f}' width='{bw - 1:.1f}' height='{pt + ih - y(v):.1f}' "
                             f"fill='{PALETTE[si % 4]}'><title>{e(name)} {e(labels[i])}: {v}</title></rect>")
    else:
        for si, (name, vals) in enumerate(series):
            pts = " ".join(f"{x(i):.1f},{y(v):.1f}" for i, v in enumerate(vals))
            parts.append(f"<polyline points='{pts}' fill='none' stroke='{PALETTE[si % 4]}' stroke-width='2'/>")
            for i, v in enumerate(vals):
                parts.append(f"<circle cx='{x(i):.1f}' cy='{y(v):.1f}' r='2.5' fill='{PALETTE[si % 4]}'>"
                             f"<title>{e(name)} {e(labels[i])}: {v}</title></circle>")
    parts.append("</svg>")
    legend = " ".join(f"<span style='margin-right:12px'><span style='display:inline-block;width:10px;height:10px;"
                      f"border-radius:2px;background:{PALETTE[i % 4]}'></span> {e(nm)}</span>"
                      for i, (nm, _) in enumerate(series))
    return "".join(parts) + f"<div class='muted' style='font-size:12px'>{legend}</div>"


class Dashboard:
    def __init__(self, settings: Settings):
        self.s = settings
        self.db = Database(settings.db_path, settings.tz)

    def page(self, title: str, body: str, active: str, days: int) -> str:
        tabs = "".join(f"<a class='{'on' if active == k else ''}' href='/{k}?days={days}'>{v}</a>"
                       for k, v in (("", "Overview"), ("members", "Members"), ("audit", "Audit log")))
        periods = "".join(f"<a class='{'on' if days == d else ''}' href='?days={d}'>{d}d</a>" for d in (1, 7, 30, 90))
        return (f"<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,"
                f"initial-scale=1'><title>{e(title)}</title><style>{CSS}</style>"
                                f"</head><body><header><div><h1>🛡 KorrectBot</h1><div class='sub'>{e(self.s.group_name)}"
                f" · v{VERSION} · times in {e(self.s.get('group.timezone', 'UTC'))}</div></div><nav>{tabs}<span style='margin-left:10px'></span>{periods}"
                f"</nav></header><main>{body}</main></body></html>")

    def _period(self, days: int) -> tuple[str, str]:
        end = self.db.today()
        return (datetime.fromisoformat(end) - timedelta(days=days - 1)).date().isoformat(), end

    # ---------------------------------------------------------------- overview
    def overview(self, days: int) -> str:
        db = self.db
        start, end = self._period(days)
        s = db.summary(start, end)
        a = db.dau_wau_mau()
        auto, manual = s["auto_actions"], s["manual_actions"]
        kpis = [
            ("DAU", a["dau"]), ("WAU", a["wau"]), ("MAU", a["mau"]),
            ("Stickiness DAU/MAU", f"{a['dau'] * 100 // (a['mau'] or 1)}%"),
            ("Messages", s["messages"]), ("Active members", s["active_users"]),
            ("Joins", s["joins"]), ("Verified", s["verified"]), ("Stopped at gate", s["gate_fail"]),
            ("Left", s["leaves"]), ("Messages removed", s["deleted"]), ("High-severity", s["high"]),
            ("Bans + kicks", s["bans"] + s["kicks"]), ("Impersonators", s["impersonation"]),
            ("Member reports", s["reports"]), ("Automated actions", f"{auto * 100 // (auto + manual) if auto + manual else 0}%"),
        ]
        kpi_html = "".join(f"<div class='kpi'><div class='v'>{v if isinstance(v, str) else f'{v:,}'}</div>"
                           f"<div class='l'>{e(l)}</div></div>" for l, v in kpis)
        series = db.daily_series(max(days, 14))
        dau = dict(db.dau_series(max(days, 14)))
        labels = [d["day"][5:] for d in series]
        chart1 = svg_chart(labels, [("Daily active members", [dau.get(d["day"], 0) for d in series]),
                                    ("Messages", [d["messages"] for d in series])])
        chart2 = svg_chart(labels, [("Removed", [d["blocked"] for d in series]), ("Joins", [d["joins"] for d in series]),
                                    ("Bans/kicks", [d["bans"] for d in series])], kind="bar")
        sources = db.join_sources(start, end)
        src_rows = "".join(f"<tr><td>{e(lbl or '—')}</td><td>{e(src)}</td><td class='n'>{n:,}</td>"
                           f"<td class='n'>{v:,}</td><td class='n'>{v * 100 // (n or 1)}%</td></tr>"
                           for src, lbl, n, v in sources) or "<tr><td colspan=5 class='muted'>No joins yet.</td></tr>"
        inviters = db.top_inviters(start, end)
        inv_rows = "".join(f"<tr><td><a href='/member?id={r['uid']}'>{e(r['first_name'] or ('user ' + str(r['uid'])))}</a>"
                           f"{' @' + e(r['username']) if r['username'] else ''}</td><td class='n'>{r['c']:,}</td></tr>"
                           for r in inviters) or "<tr><td class='muted'>—</td></tr>"
        langs = db.chat_languages(start, end)
        app_langs = db.app_languages()
        reasons = s["by_reason"]
        reviews = db.open_reviews(limit=15)
        rev_rows = "".join(f"<tr><td>#{r['id']}</td><td>{e(r['kind'])}</td><td>{e(r['target_name'] or '')}</td>"
                           f"<td>{e((r['excerpt'] or '')[:70])}</td><td>{e(r['at'][:16])}</td></tr>"
                           for r in reviews) or "<tr><td class='muted'>Queue is empty 🎉</td></tr>"
        body = f"""
<div class='grid'>{kpi_html}</div>
<div class='row'>
  <div class='card'><h2>Daily active members & messages</h2>{chart1}</div>
  <div class='card'><h2>Safety: removed messages, joins, bans/kicks</h2>{chart2}</div>
</div>
<div class='row'>
  <div class='card'><h2>How members joined</h2><table><tr><th>Invite link / source</th><th>Type</th>
    <th class='n'>Joins</th><th class='n'>Verified</th><th class='n'>Pass rate</th></tr>{src_rows}</table>
    <p class='muted'>Tip: create a named invite link per campaign or KOL to see exactly where members come from.</p></div>
  <div class='card'><h2>Top inviters (link creators / adders)</h2><table><tr><th>Member</th><th class='n'>Joins</th></tr>{inv_rows}</table></div>
</div>
<div class='row'>
  <div class='card'><h2>Languages spoken in chat</h2>{_bars(langs, lambda k: LANG_NAMES.get(k, k))}</div>
  <div class='card'><h2>Telegram app language (all members seen)</h2>{_bars(app_langs)}</div>
  <div class='card'><h2>Why messages were removed</h2>{_bars([(r or '—', c) for r, c in reasons])}</div>
</div>
<div class='row'><div class='card'><h2>Open review queue</h2><table><tr><th>ID</th><th>Type</th><th>Member</th>
  <th>Excerpt</th><th>When (UTC)</th></tr>{rev_rows}</table></div></div>
"""
        return self.page("Overview · KorrectBot", body, "", days)

    # ---------------------------------------------------------------- members
    def members(self, days: int, q: str = "") -> str:
        start, end = self._period(days)
        rows = self.db.top_members(start, end, 200)
        if q:
            ql = q.lower().lstrip("@")
            rows = [r for r in rows if ql in (r["username"] or "") or ql in (r["first_name"] or "").lower()
                    or ql == str(r["user_id"])]
        trs = "".join(
            f"<tr><td><a href='/member?id={r['user_id']}&days={days}'>{_name(r)}</a></td><td class='n'>{r['msgs']:,}</td>"
            f"<td class='n'>{r['days']}</td><td>{e(LANG_NAMES.get(r['chat_lang'], r['chat_lang'] or '—'))}</td>"
            f"<td>{e(r['language_code'] or '—')}</td><td>{e(r['join_source'] or 'before bot')}</td>"
            f"<td>{e(r['join_label'] or '')}</td><td>{e((r['last_seen'] or '')[:16])}</td></tr>" for r in rows)
        body = f"""<div class='card'><h2>Most active members — last {days} day(s)</h2>
<form class='find' method='get' action='/member'><input name='id' placeholder='Look up a member by user ID'>
<input type='hidden' name='days' value='{days}'><button>Open</button></form><br>
<p><a href='/export/members.csv?days={days}'>⬇ Download CSV</a></p>
<table><tr><th>Member</th><th class='n'>Messages</th><th class='n'>Active days</th><th>Chats in</th>
<th>App lang</th><th>Joined via</th><th>Link / added by</th><th>Last seen (UTC)</th></tr>
{trs or "<tr><td class='muted'>No activity yet.</td></tr>"}</table></div>"""
        return self.page("Members · KorrectBot", body, "members", days)

    def member(self, user_id: int, days: int) -> str:
        p = self.db.member_profile(user_id)
        if not p:
            return self.page("Member", "<div class='card'>Member not found.</div>", "members", days)
        u = p["user"]
        langs = _bars([(l, c) for l, c in p["langs"]], lambda k: LANG_NAMES.get(k, k))
        hist = "".join(f"<tr><td>{e(h['at'][:16])}</td><td class='sev-{e(h['severity'])}'>{e(h['action'])}</td>"
                       f"<td>{e(h['actor_name'] or '')}</td><td>{e(h['reason'] or '')}</td></tr>" for h in p["history"])
        daily = self.db._all("SELECT day, count FROM msg_stats WHERE user_id=? ORDER BY day DESC LIMIT 30", (user_id,))
        act = _bars([(r["day"], r["count"]) for r in daily])
        facts = [
            ("Name", f"{u['first_name'] or ''} {u['last_name'] or ''}"), ("Username", "@" + u["username"] if u["username"] else "—"),
            ("User ID", u["user_id"]), ("Joined", (u["joined_at"] or "before the bot")[:16]),
            ("Joined via", f"{u['join_source'] or ('before the bot' if not u['joined_at'] else 'unknown')} {('· ' + u['join_label']) if u['join_label'] else ''}"),
            ("Verified", "yes" if u["verified"] else "no"), ("App language", u["language_code"] or "—"),
            ("Messages (all time)", f"{p['msgs']:,} on {p['days']} days"),
            ("Messages (30 days)", f"{p['msgs30']:,} on {p['days30']} days"),
            ("Members they brought in", p["invited"]), ("Last seen (UTC)", (u["last_seen"] or "—")[:16]),
        ]
        rows = "".join(f"<tr><th>{e(k)}</th><td>{e(str(v))}</td></tr>" for k, v in facts)
        body = f"""<div class='row'><div class='card'><h2>Member profile</h2><table>{rows}</table>
<p><a href='/export/user.csv?id={user_id}'>⬇ Moderation history CSV</a></p></div>
<div class='card'><h2>Languages in chat</h2>{langs}</div></div>
<div class='row'><div class='card'><h2>Messages per day (latest 30 active days)</h2>{act}</div>
<div class='card'><h2>Moderation history</h2><table><tr><th>When</th><th>Action</th><th>By</th><th>Reason</th></tr>
{hist or "<tr><td class='muted'>Clean record.</td></tr>"}</table></div></div>"""
        return self.page("Member · KorrectBot", body, "members", days)

    # ---------------------------------------------------------------- audit
    def audit(self, days: int) -> str:
        rows = self.db.recent_audit(300)
        trs = "".join(
            f"<tr><td>{e(r['at'][:19])}</td><td class='sev-{e(r['severity'] or 'low')}'>{e(r['action'])}</td>"
            f"<td>{e(r['actor_name'] or '')}</td><td>{('<a href=/member?id=' + str(r['target_id']) + '>' + e(r['target_name'] or str(r['target_id'])) + '</a>') if r['target_id'] else ''}</td>"
            f"<td>{e(r['reason'] or '')}</td><td>{e((r['detail'] or '')[:80])}</td></tr>" for r in rows)
        body = f"""<div class='card'><h2>Audit log — latest 300 actions</h2>
<p><a href='/export/audit.csv?days={days}'>⬇ Export last {days} days (CSV)</a> · <a href='/export/audit.csv'>⬇ Export all</a></p>
<table><tr><th>When (UTC)</th><th>Action</th><th>By</th><th>Member</th><th>Reason</th><th>Detail</th></tr>{trs}</table></div>"""
        return self.page("Audit · KorrectBot", body, "audit", days)

    def members_csv(self, days: int) -> bytes:
        import csv
        import io
        start, end = self._period(days)
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["user_id", "username", "name", "messages", "active_days", "chat_language", "app_language",
                    "join_source", "join_label", "joined_at", "last_seen"])
        for r in self.db.top_members(start, end, 1000000):
            w.writerow([r["user_id"], r["username"], f"{r['first_name'] or ''} {r['last_name'] or ''}".strip(), r["msgs"],
                        r["days"], r["chat_lang"], r["language_code"], r["join_source"], r["join_label"],
                        r["joined_at"], r["last_seen"]])
        return buf.getvalue().encode("utf-8-sig")


COOKIE = "kb_session"
SECURITY_HEADERS = {
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:; form-action 'self'; "
                               "frame-ancestors 'none'; base-uri 'none'",
}


def session_value(token: str) -> str:
    """Cookie value derived from the dashboard token, so the cookie never holds the token itself."""
    return hmac.new(token.encode(), b"korrectbot-dashboard-session", hashlib.sha256).hexdigest()


class AuthThrottle:
    """Blocks an IP after too many wrong tokens (brute-force guard)."""

    def __init__(self, max_failures: int = 10, window_s: float = 900.0) -> None:
        self.max_failures, self.window_s = max_failures, window_s
        self._fails: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def blocked(self, ip: str, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        with self._lock:
            recent = [t for t in self._fails.get(ip, []) if now - t < self.window_s]
            if recent:
                self._fails[ip] = recent
            else:
                self._fails.pop(ip, None)
            return len(recent) >= self.max_failures

    def fail(self, ip: str, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        with self._lock:
            self._fails.setdefault(ip, []).append(now)
            if len(self._fails) > 10_000:  # bound memory under a spray of IPs
                self._fails.clear()

    def reset(self, ip: str) -> None:
        with self._lock:
            self._fails.pop(ip, None)


def _make_handler(dash: Dashboard, throttle: AuthThrottle | None = None):
    token = dash.s.dashboard_token
    session = session_value(token) if token else ""
    guard = throttle or AuthThrottle()

    class Handler(BaseHTTPRequestHandler):
        server_version = "KorrectBot"
        sys_version = ""

        def log_message(self, fmt, *args):  # quiet, and never log query strings (they may hold the token)
            log.debug("dashboard: %s %s", self.command, urlsplit(self.path).path)

        def _client_ip(self) -> str:
            # Behind a local reverse proxy the real client is in X-Forwarded-For; only trust it from loopback.
            peer = self.client_address[0] if self.client_address else ""
            fwd = self.headers.get("X-Forwarded-For", "")
            if fwd and peer in ("127.0.0.1", "::1"):
                return fwd.split(",")[0].strip()
            return peer

        def _https(self) -> bool:
            return self.headers.get("X-Forwarded-Proto", "").lower() == "https"

        def _send(self, code: int, body: bytes, ctype: str, filename: str | None = None,
                  extra: dict[str, str] | None = None) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            for k, v in SECURITY_HEADERS.items():
                self.send_header(k, v)
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            if filename:
                self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            url = urlsplit(self.path)
            qs = parse_qs(url.query)
            path = url.path.rstrip("/") or "/"
            if path == "/health":  # public liveness probe for Docker / uptime monitors
                self._send(200, b"ok", "text/plain")
                return
            if not token:
                self._send(200, "<h3>🛡 KorrectBot is running.</h3><p>Set DASHBOARD_TOKEN to open the dashboard.</p>"
                           .encode(), "text/html; charset=utf-8")
                return
            ip = self._client_ip()
            if guard.blocked(ip):
                self._send(429, b"Too many attempts. Try again later.", "text/plain", extra={"Retry-After": "900"})
                return
            given = (qs.get("token") or [""])[0]
            if given:
                if not hmac.compare_digest(given.encode(), token.encode()):
                    guard.fail(ip)
                    log.warning("dashboard: wrong token from %s", ip)
                    self._send(401, b"<h3>Unauthorized</h3>", "text/html; charset=utf-8")
                    return
                guard.reset(ip)
                # swap the token for a cookie and strip it from the URL
                rest = urlencode([(k, v) for k, vs in qs.items() if k != "token" for v in vs])
                secure = "; Secure" if self._https() else ""
                self._send(303, b"", "text/plain", extra={
                    "Location": url.path + (f"?{rest}" if rest else ""),
                    "Set-Cookie": f"{COOKIE}={session}; HttpOnly; SameSite=Strict; Path=/; Max-Age=2592000{secure}",
                })
                return
            c = SimpleCookie(self.headers.get("Cookie", "")).get(COOKIE)
            if not (c and hmac.compare_digest(c.value.encode(), session.encode())):
                self._send(401, b"<h3>Unauthorized</h3><p>Open the dashboard link with ?token=...</p>",
                           "text/html; charset=utf-8")
                return
            try:
                days = max(1, min(int((qs.get("days") or ["7"])[0]), 365))
            except ValueError:
                days = 7
            try:
                fn: str | None = None
                if path == "/":
                    body, ctype = dash.overview(days).encode(), "text/html; charset=utf-8"
                elif path == "/members":
                    body, ctype = dash.members(days, (qs.get("q") or [""])[0]).encode(), "text/html; charset=utf-8"
                elif path == "/member":
                    body, ctype = dash.member(_int(qs, "id"), days).encode(), "text/html; charset=utf-8"
                elif path == "/audit":
                    body, ctype = dash.audit(days).encode(), "text/html; charset=utf-8"
                elif path == "/export/audit.csv":
                    d = days if "days" in qs else None
                    body, ctype, fn = dash.db.audit_csv(days=d), "text/csv; charset=utf-8", f"audit_{d or 'all'}d.csv"
                elif path == "/export/members.csv":
                    body, ctype, fn = dash.members_csv(days), "text/csv; charset=utf-8", f"members_{days}d.csv"
                elif path == "/export/user.csv":
                    uid = _int(qs, "id")
                    body, ctype, fn = dash.db.audit_csv(user_id=uid), "text/csv; charset=utf-8", f"user_{uid}.csv"
                else:
                    self._send(404, b"Not found", "text/plain")
                    return
            except Exception:
                log.exception("dashboard error")
                self._send(500, b"Dashboard error - see bot logs", "text/plain")
                return
            self._send(200, body, ctype, fn)

    return Handler


def _int(qs: dict[str, list[str]], key: str) -> int:
    try:
        return int((qs.get(key) or ["0"])[0] or 0)
    except ValueError:
        return 0


def start_dashboard(settings: Settings) -> None:
    dash = Dashboard(settings)
    server = ThreadingHTTPServer((settings.dashboard_host, settings.dashboard_port), _make_handler(dash))
    threading.Thread(target=server.serve_forever, daemon=True, name="dashboard").start()
    log.info("Dashboard listening on %s:%s", settings.dashboard_host, settings.dashboard_port)
