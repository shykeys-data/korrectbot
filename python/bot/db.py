"""SQLite storage: users, warnings, lists, audit log, review queue, stats.

Uses WAL mode so the web dashboard can read while the bot writes.
"""
from __future__ import annotations

import csv
import io
import sqlite3
import threading
from datetime import datetime, timedelta, UTC
from zoneinfo import ZoneInfo

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id    INTEGER PRIMARY KEY,
    username   TEXT,
    first_name TEXT,
    last_name  TEXT,
    joined_at  TEXT,               -- NULL = was already a member before the bot (treated as established)
    verified   INTEGER DEFAULT 1,
    msg_count  INTEGER DEFAULT 0,  -- messages since joining (for probation)
    name_sig   TEXT,               -- last name/username we checked for impersonation
    last_seen  TEXT,
    first_seen TEXT,
    language_code TEXT,            -- Telegram app language (e.g. en, fr)
    total_msgs INTEGER DEFAULT 0,
    join_source TEXT,              -- invite_link | added | join_request | public | folder
    join_label  TEXT,              -- invite link name / adder name
    invited_by  INTEGER
);
CREATE TABLE IF NOT EXISTS joins (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER,
    at           TEXT,
    day          TEXT,
    source       TEXT,
    label        TEXT,
    invite_link  TEXT,
    invited_by   INTEGER,
    app_language TEXT
);
CREATE INDEX IF NOT EXISTS idx_joins_day ON joins(day);
CREATE TABLE IF NOT EXISTS user_lang (
    user_id INTEGER,
    lang    TEXT,
    count   INTEGER DEFAULT 0,
    PRIMARY KEY (user_id, lang)
);
CREATE TABLE IF NOT EXISTS lang_stats (
    day   TEXT,
    lang  TEXT,
    count INTEGER DEFAULT 0,
    PRIMARY KEY (day, lang)
);
CREATE TABLE IF NOT EXISTS pending_captcha (
    user_id    INTEGER PRIMARY KEY,
    chat_id    INTEGER,
    message_id INTEGER,
    answer     TEXT,
    wrong      INTEGER DEFAULT 0,
    deadline   TEXT
);
CREATE TABLE IF NOT EXISTS warnings (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id  INTEGER,
    reason   TEXT,
    actor_id INTEGER,
    at       TEXT
);
CREATE TABLE IF NOT EXISTS spam_offenses (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    at      TEXT
);
CREATE TABLE IF NOT EXISTS lists (
    kind     TEXT,     -- allow_domain | block_domain | word | trusted_user | blacklisted_user
    value    TEXT,
    added_by INTEGER,
    at       TEXT,
    PRIMARY KEY (kind, value)
);
CREATE TABLE IF NOT EXISTS mod_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    at          TEXT,
    day         TEXT,
    action      TEXT,
    severity    TEXT,              -- low | medium | high
    actor_id    INTEGER,           -- 0 = the bot itself
    actor_name  TEXT,
    target_id   INTEGER,
    target_name TEXT,
    reason      TEXT,
    detail      TEXT
);
CREATE INDEX IF NOT EXISTS idx_mod_log_day ON mod_log(day);
CREATE INDEX IF NOT EXISTS idx_mod_log_target ON mod_log(target_id);
CREATE TABLE IF NOT EXISTS reviews (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    at           TEXT,
    kind         TEXT,             -- report | quarantine | impersonation | alert
    status       TEXT DEFAULT 'open',
    reporter_id  INTEGER,
    target_id    INTEGER,
    target_name  TEXT,
    chat_msg_id  INTEGER,
    excerpt      TEXT,
    domain       TEXT,
    admin_msg_id INTEGER,
    resolved_by  INTEGER,
    resolved_at  TEXT,
    resolution   TEXT
);
CREATE TABLE IF NOT EXISTS msg_stats (
    day     TEXT,
    user_id INTEGER,
    count   INTEGER DEFAULT 0,
    PRIMARY KEY (day, user_id)
);
CREATE TABLE IF NOT EXISTS member_events (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    event   TEXT,                  -- join | leave | verified | gate_fail | raid_start | raid_end
    at      TEXT,
    day     TEXT
);
CREATE INDEX IF NOT EXISTS idx_member_events_day ON member_events(day);
"""

AUDIT_COLUMNS = ["id", "at", "action", "severity", "actor_id", "actor_name",
                 "target_id", "target_name", "reason", "detail"]


def utcnow() -> datetime:
    return datetime.now(UTC)


def iso(dt: datetime | None = None) -> str:
    return (dt or utcnow()).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: str, tz: ZoneInfo | None = None, readonly: bool = False):
        self.tz = tz or ZoneInfo("Africa/Lagos")
        uri = f"file:{path}?mode=ro" if readonly else path
        self.conn = sqlite3.connect(uri, uri=readonly, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        if not readonly:
            with self.lock:
                self.conn.execute("PRAGMA journal_mode=WAL")
                self.conn.executescript(SCHEMA)
                self._migrate()
                self.conn.commit()

    def _migrate(self) -> None:
        """Add columns introduced after a database was first created (safe to run every start)."""
        have = {r[1] for r in self.conn.execute("PRAGMA table_info(users)")}
        for col, typ in (("first_seen", "TEXT"), ("language_code", "TEXT"), ("total_msgs", "INTEGER DEFAULT 0"),
                         ("join_source", "TEXT"), ("join_label", "TEXT"), ("invited_by", "INTEGER")):
            if col not in have:
                self.conn.execute(f"ALTER TABLE users ADD COLUMN {col} {typ}")

    # ------------------------------------------------------------------ basics
    def today(self) -> str:
        return utcnow().astimezone(self.tz).date().isoformat()

    def _exec(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self.lock:
            cur = self.conn.execute(sql, params)
            self.conn.commit()
            return cur

    def _all(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        with self.lock:
            return self.conn.execute(sql, params).fetchall()

    def _one(self, sql: str, params: tuple = ()):
        with self.lock:
            return self.conn.execute(sql, params).fetchone()

    # ------------------------------------------------------------------ users
    def upsert_user(self, user_id: int, username: str | None, first: str | None, last: str | None,
                    language_code: str | None = None) -> None:
        now = iso()
        self._exec(
            """INSERT INTO users (user_id, username, first_name, last_name, last_seen, first_seen, language_code)
               VALUES (?,?,?,?,?,?,?)
               ON CONFLICT(user_id) DO UPDATE SET username=excluded.username, first_name=excluded.first_name,
               last_name=excluded.last_name, last_seen=excluded.last_seen,
               language_code=COALESCE(excluded.language_code, users.language_code)""",
            (user_id, (username or "").lower() or None, first, last, now, now, language_code))

    def record_join(self, user_id: int, source: str, label: str | None, invite_link: str | None,
                    invited_by: int | None, app_language: str | None) -> None:
        self._exec("""INSERT INTO joins (user_id, at, day, source, label, invite_link, invited_by, app_language)
                      VALUES (?,?,?,?,?,?,?,?)""",
                   (user_id, iso(), self.today(), source, label, invite_link, invited_by, app_language))
        self._exec("UPDATE users SET join_source=?, join_label=?, invited_by=? WHERE user_id=?",
                   (source, label, invited_by, user_id))

    def get_user(self, user_id: int):
        return self._one("SELECT * FROM users WHERE user_id=?", (user_id,))

    def find_username(self, username: str):
        return self._one("SELECT * FROM users WHERE username=?", (username.lstrip("@").lower(),))

    def mark_joined(self, user_id: int, verified: bool) -> None:
        self._exec("UPDATE users SET joined_at=?, verified=?, msg_count=0 WHERE user_id=?",
                   (iso(), int(verified), user_id))

    def set_verified(self, user_id: int, verified: bool = True) -> None:
        self._exec("UPDATE users SET verified=? WHERE user_id=?", (int(verified), user_id))

    def bump_msg_count(self, user_id: int) -> None:
        self._exec("UPDATE users SET msg_count = msg_count + 1 WHERE user_id=?", (user_id,))

    def set_name_sig(self, user_id: int, sig: str) -> None:
        self._exec("UPDATE users SET name_sig=? WHERE user_id=?", (sig, user_id))

    def in_probation(self, user_id: int, hours: int, messages: int, end_when: str = "both") -> bool:
        row = self.get_user(user_id)
        if not row or not row["joined_at"]:
            return False                       # pre-existing member
        if not row["verified"]:
            return True
        age_ok = utcnow() - datetime.fromisoformat(row["joined_at"]) >= timedelta(hours=hours)
        msgs_ok = (row["msg_count"] or 0) >= messages
        done = (age_ok and msgs_ok) if end_when == "both" else (age_ok or msgs_ok)
        return not done

    # ------------------------------------------------------------------ captcha
    def add_captcha(self, user_id: int, chat_id: int, message_id: int, answer: str, deadline: datetime) -> None:
        self._exec("""INSERT OR REPLACE INTO pending_captcha (user_id, chat_id, message_id, answer, wrong, deadline)
                      VALUES (?,?,?,?,0,?)""", (user_id, chat_id, message_id, answer, iso(deadline)))

    def get_captcha(self, user_id: int):
        return self._one("SELECT * FROM pending_captcha WHERE user_id=?", (user_id,))

    def captcha_wrong(self, user_id: int) -> int:
        self._exec("UPDATE pending_captcha SET wrong = wrong + 1 WHERE user_id=?", (user_id,))
        row = self.get_captcha(user_id)
        return row["wrong"] if row else 0

    def remove_captcha(self, user_id: int) -> None:
        self._exec("DELETE FROM pending_captcha WHERE user_id=?", (user_id,))

    def all_captchas(self):
        return self._all("SELECT * FROM pending_captcha")

    # ------------------------------------------------------------------ warnings
    def add_warning(self, user_id: int, reason: str, actor_id: int) -> None:
        self._exec("INSERT INTO warnings (user_id, reason, actor_id, at) VALUES (?,?,?,?)",
                   (user_id, reason, actor_id, iso()))

    def active_warnings(self, user_id: int, expire_days: int) -> list:
        since = iso(utcnow() - timedelta(days=expire_days))
        return self._all("SELECT * FROM warnings WHERE user_id=? AND at>=? ORDER BY at", (user_id, since))

    def remove_last_warning(self, user_id: int) -> bool:
        row = self._one("SELECT id FROM warnings WHERE user_id=? ORDER BY at DESC LIMIT 1", (user_id,))
        if not row:
            return False
        self._exec("DELETE FROM warnings WHERE id=?", (row["id"],))
        return True

    def clear_warnings(self, user_id: int) -> None:
        self._exec("DELETE FROM warnings WHERE user_id=?", (user_id,))

    def add_spam_offense(self, user_id: int) -> int:
        """Records a spam offence and returns how many in the last 24h (including this one)."""
        self._exec("INSERT INTO spam_offenses (user_id, at) VALUES (?,?)", (user_id, iso()))
        since = iso(utcnow() - timedelta(hours=24))
        return self._one("SELECT COUNT(*) c FROM spam_offenses WHERE user_id=? AND at>=?", (user_id, since))["c"]

    # ------------------------------------------------------------------ lists (FR-10)
    def list_add(self, kind: str, value: str, added_by: int) -> bool:
        cur = self._exec("INSERT OR IGNORE INTO lists (kind, value, added_by, at) VALUES (?,?,?,?)",
                         (kind, value, added_by, iso()))
        return cur.rowcount == 1

    def list_remove(self, kind: str, value: str) -> bool:
        return self._exec("DELETE FROM lists WHERE kind=? AND value=?", (kind, value)).rowcount == 1

    def list_values(self, kind: str) -> list[str]:
        return [r["value"] for r in self._all("SELECT value FROM lists WHERE kind=? ORDER BY value", (kind,))]

    def in_list(self, kind: str, value: str) -> bool:
        return self._one("SELECT 1 FROM lists WHERE kind=? AND value=?", (kind, value)) is not None

    # ------------------------------------------------------------------ audit log (FR-12)
    def audit(self, action: str, *, severity: str = "low", actor_id: int = 0, actor_name: str = "bot",
              target_id: int | None = None, target_name: str | None = None,
              reason: str = "", detail: str = "") -> int:
        cur = self._exec(
            """INSERT INTO mod_log (at, day, action, severity, actor_id, actor_name, target_id, target_name,
               reason, detail) VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (iso(), self.today(), action, severity, actor_id, actor_name, target_id, target_name,
             reason, (detail or "")[:500]))
        return int(cur.lastrowid or 0)

    def user_history(self, user_id: int, limit: int = 20):
        return self._all("SELECT * FROM mod_log WHERE target_id=? ORDER BY id DESC LIMIT ?", (user_id, limit))

    def recent_audit(self, limit: int = 100):
        return self._all("SELECT * FROM mod_log ORDER BY id DESC LIMIT ?", (limit,))

    def audit_csv(self, days: int | None = None, user_id: int | None = None) -> bytes:
        sql, params = "SELECT * FROM mod_log WHERE 1=1", list[object]()
        if days:
            sql += " AND at>=?"
            params.append(iso(utcnow() - timedelta(days=days)))
        if user_id:
            sql += " AND target_id=?"
            params.append(user_id)
        rows = self._all(sql + " ORDER BY id", tuple(params))
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(AUDIT_COLUMNS)
        for r in rows:
            w.writerow([r[c] for c in AUDIT_COLUMNS])
        return buf.getvalue().encode("utf-8-sig")

    # ------------------------------------------------------------------ review queue (FR-11)
    def add_review(self, kind: str, *, reporter_id: int | None = None, target_id: int | None = None,
                   target_name: str | None = None, chat_msg_id: int | None = None,
                   excerpt: str = "", domain: str | None = None) -> int:
        cur = self._exec(
            """INSERT INTO reviews (at, kind, reporter_id, target_id, target_name, chat_msg_id, excerpt, domain)
               VALUES (?,?,?,?,?,?,?,?)""",
            (iso(), kind, reporter_id, target_id, target_name, chat_msg_id, (excerpt or "")[:500], domain))
        return int(cur.lastrowid or 0)

    def set_review_admin_msg(self, review_id: int, admin_msg_id: int) -> None:
        self._exec("UPDATE reviews SET admin_msg_id=? WHERE id=?", (admin_msg_id, review_id))

    def get_review(self, review_id: int):
        return self._one("SELECT * FROM reviews WHERE id=?", (review_id,))

    def resolve_review(self, review_id: int, admin_id: int, resolution: str) -> bool:
        cur = self._exec("""UPDATE reviews SET status='resolved', resolved_by=?, resolved_at=?, resolution=?
                            WHERE id=? AND status='open'""", (admin_id, iso(), resolution, review_id))
        return cur.rowcount == 1

    def open_reviews(self, kind: str | None = None, limit: int = 50):
        if kind:
            return self._all("SELECT * FROM reviews WHERE status='open' AND kind=? ORDER BY id DESC LIMIT ?",
                             (kind, limit))
        return self._all("SELECT * FROM reviews WHERE status='open' ORDER BY id DESC LIMIT ?", (limit,))

    # ------------------------------------------------------------------ stats (FR-15)
    def count_message(self, user_id: int, lang: str | None = None) -> None:
        day = self.today()
        with self.lock:
            c = self.conn
            c.execute("""INSERT INTO msg_stats (day, user_id, count) VALUES (?,?,1)
                         ON CONFLICT(day, user_id) DO UPDATE SET count = count + 1""", (day, user_id))
            c.execute("UPDATE users SET total_msgs = total_msgs + 1, last_seen=? WHERE user_id=?", (iso(), user_id))
            if lang:
                c.execute("""INSERT INTO user_lang (user_id, lang, count) VALUES (?,?,1)
                             ON CONFLICT(user_id, lang) DO UPDATE SET count = count + 1""", (user_id, lang))
                c.execute("""INSERT INTO lang_stats (day, lang, count) VALUES (?,?,1)
                             ON CONFLICT(day, lang) DO UPDATE SET count = count + 1""", (day, lang))
            c.commit()

    # ------------------------------------------------------------------ community analytics
    def _day_minus(self, n: int) -> str:
        return (utcnow().astimezone(self.tz).date() - timedelta(days=n)).isoformat()

    def active_users(self, start: str, end: str) -> int:
        return self._one("SELECT COUNT(DISTINCT user_id) c FROM msg_stats WHERE day BETWEEN ? AND ?",
                         (start, end))["c"]

    def dau_wau_mau(self) -> dict:
        t = self.today()
        return {"dau": self.active_users(t, t), "wau": self.active_users(self._day_minus(6), t),
                "mau": self.active_users(self._day_minus(29), t)}

    def dau_series(self, days: int) -> list[tuple[str, int]]:
        rows = {r["day"]: r["c"] for r in self._all(
            "SELECT day, COUNT(DISTINCT user_id) c FROM msg_stats WHERE day>=? GROUP BY day",
            (self._day_minus(days - 1),))}
        return [(self._day_minus(i), rows.get(self._day_minus(i), 0)) for i in range(days - 1, -1, -1)]

    def join_sources(self, start: str, end: str) -> list[tuple[str, str, int, int]]:
        """(source, label, joins, still_verified) per invite link / source."""
        return [(r["source"], r["label"] or "", r["c"], r["v"]) for r in self._all(
            """SELECT j.source, j.label, COUNT(*) c, COALESCE(SUM(u.verified),0) v FROM joins j
               LEFT JOIN users u ON u.user_id = j.user_id
               WHERE j.day BETWEEN ? AND ? GROUP BY j.source, j.label ORDER BY c DESC LIMIT 30""",
            (start, end))]

    def chat_languages(self, start: str, end: str) -> list[tuple[str, int]]:
        return [(r["lang"], r["c"]) for r in self._all(
            "SELECT lang, SUM(count) c FROM lang_stats WHERE day BETWEEN ? AND ? GROUP BY lang ORDER BY c DESC",
            (start, end))]

    def app_languages(self, limit: int = 15) -> list[tuple[str, int]]:
        return [(r["l"], r["c"]) for r in self._all(
            """SELECT COALESCE(language_code,'unknown') l, COUNT(*) c FROM users
               GROUP BY l ORDER BY c DESC LIMIT ?""", (limit,))]

    def top_members(self, start: str, end: str, limit: int = 25):
        return self._all(
            """SELECT m.user_id, SUM(m.count) msgs, COUNT(DISTINCT m.day) days, u.username, u.first_name,
                      u.last_name, u.join_source, u.join_label, u.language_code, u.last_seen, u.joined_at,
                      (SELECT lang FROM user_lang ul WHERE ul.user_id=m.user_id ORDER BY count DESC LIMIT 1) chat_lang
               FROM msg_stats m LEFT JOIN users u ON u.user_id = m.user_id
               WHERE m.day BETWEEN ? AND ? GROUP BY m.user_id ORDER BY msgs DESC LIMIT ?""", (start, end, limit))

    def member_profile(self, user_id: int) -> dict | None:
        u = self.get_user(user_id)
        if not u:
            return None
        agg = self._one("SELECT COALESCE(SUM(count),0) msgs, COUNT(DISTINCT day) days FROM msg_stats WHERE user_id=?",
                        (user_id,))
        last30 = self._one("SELECT COALESCE(SUM(count),0) msgs, COUNT(DISTINCT day) days FROM msg_stats "
                           "WHERE user_id=? AND day>=?", (user_id, self._day_minus(29)))
        langs = [(r["lang"], r["count"]) for r in self._all(
            "SELECT lang, count FROM user_lang WHERE user_id=? ORDER BY count DESC", (user_id,))]
        invited = self._one("SELECT COUNT(*) c FROM joins WHERE invited_by=?", (user_id,))["c"]
        return {"user": u, "msgs": agg["msgs"], "days": agg["days"], "msgs30": last30["msgs"],
                "days30": last30["days"], "langs": langs, "invited": invited,
                "warnings": len(self.active_warnings(user_id, 3650)),
                "history": self.user_history(user_id, 10)}

    def top_inviters(self, start: str, end: str, limit: int = 10):
        return self._all(
            """SELECT j.invited_by uid, COUNT(*) c, u.username, u.first_name FROM joins j
               LEFT JOIN users u ON u.user_id=j.invited_by
               WHERE j.invited_by IS NOT NULL AND j.day BETWEEN ? AND ? GROUP BY j.invited_by
               ORDER BY c DESC LIMIT ?""", (start, end, limit))

    def member_event(self, user_id: int | None, event: str) -> None:
        self._exec("INSERT INTO member_events (user_id, event, at, day) VALUES (?,?,?,?)",
                   (user_id, event, iso(), self.today()))

    def summary(self, start: str, end: str) -> dict:
        """Totals between two local dates (inclusive, YYYY-MM-DD)."""
        m = self._one("SELECT COALESCE(SUM(count),0) c, COUNT(DISTINCT user_id) u FROM msg_stats "
                      "WHERE day BETWEEN ? AND ?", (start, end))
        ev = {r["event"]: r["c"] for r in self._all(
            "SELECT event, COUNT(*) c FROM member_events WHERE day BETWEEN ? AND ? GROUP BY event", (start, end))}
        actions = {r["action"]: r["c"] for r in self._all(
            "SELECT action, COUNT(*) c FROM mod_log WHERE day BETWEEN ? AND ? GROUP BY action", (start, end))}
        by_reason = self._all(
            """SELECT reason, COUNT(*) c FROM mod_log WHERE day BETWEEN ? AND ? AND action='delete'
               GROUP BY reason ORDER BY c DESC LIMIT 10""", (start, end))
        high = self._one("SELECT COUNT(*) c FROM mod_log WHERE day BETWEEN ? AND ? AND severity='high'",
                         (start, end))["c"]
        auto = self._one("SELECT COUNT(*) c FROM mod_log WHERE day BETWEEN ? AND ? AND actor_id=0",
                         (start, end))["c"]
        manual = self._one("SELECT COUNT(*) c FROM mod_log WHERE day BETWEEN ? AND ? AND actor_id<>0",
                           (start, end))["c"]
        reviews = self._one("SELECT COUNT(*) c FROM reviews WHERE substr(at,1,10) BETWEEN ? AND ?",
                            (start, end))["c"]
        return {
            "messages": m["c"], "active_users": m["u"],
            "joins": ev.get("join", 0), "leaves": ev.get("leave", 0), "verified": ev.get("verified", 0),
            "gate_fail": ev.get("gate_fail", 0), "raids": ev.get("raid_start", 0),
            "deleted": actions.get("delete", 0), "warns": actions.get("warn", 0),
            "mutes": actions.get("mute", 0), "kicks": actions.get("kick", 0), "bans": actions.get("ban", 0),
            "quarantined": actions.get("quarantine", 0), "impersonation": actions.get("impersonation", 0),
            "reports": actions.get("report", 0), "high": high, "auto_actions": auto, "manual_actions": manual,
            "reviews": reviews, "by_reason": [(r["reason"], r["c"]) for r in by_reason], "actions": actions,
        }

    def daily_series(self, days: int) -> list[dict]:
        today = utcnow().astimezone(self.tz).date()
        out = []
        for i in range(days - 1, -1, -1):
            d = (today - timedelta(days=i)).isoformat()
            msgs = self._one("SELECT COALESCE(SUM(count),0) c FROM msg_stats WHERE day=?", (d,))["c"]
            blocked = self._one("SELECT COUNT(*) c FROM mod_log WHERE day=? AND action='delete'", (d,))["c"]
            joins = self._one("SELECT COUNT(*) c FROM member_events WHERE day=? AND event='join'", (d,))["c"]
            bans = self._one("SELECT COUNT(*) c FROM mod_log WHERE day=? AND action IN ('ban','kick')", (d,))["c"]
            out.append({"day": d, "messages": msgs, "blocked": blocked, "joins": joins, "bans": bans})
        return out
