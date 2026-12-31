"use strict";
// SQLite storage (Node's built-in node:sqlite — no native packages to compile).
// users, warnings, lists, audit log, review queue, community analytics.

// silence the one-time "SQLite is experimental" warning
const emitWarning = process.emitWarning;
process.emitWarning = function (w, ...rest) {
  if (String(w && w.message ? w.message : w).includes("SQLite")) return;
  return emitWarning.call(process, w, ...rest);
};
let DatabaseSync;
try {
  ({ DatabaseSync } = require("node:sqlite"));
} catch {
  throw new Error(`This Node.js version (${process.version}) has no built-in SQLite. In hPanel choose Node.js 24.x (or 22.13+) and redeploy.`);
}
const { isoNow, localDay, addDays } = require("./util");

const SCHEMA = `
CREATE TABLE IF NOT EXISTS users (
  user_id INTEGER PRIMARY KEY, username TEXT, first_name TEXT, last_name TEXT,
  joined_at TEXT,                 -- NULL = member before the bot (treated as established)
  verified INTEGER DEFAULT 1, msg_count INTEGER DEFAULT 0, name_sig TEXT, last_seen TEXT, first_seen TEXT,
  language_code TEXT, total_msgs INTEGER DEFAULT 0, join_source TEXT, join_label TEXT, invited_by INTEGER
);
CREATE TABLE IF NOT EXISTS joins (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, at TEXT, day TEXT, source TEXT, label TEXT,
  invite_link TEXT, invited_by INTEGER, app_language TEXT
);
CREATE INDEX IF NOT EXISTS idx_joins_day ON joins(day);
CREATE TABLE IF NOT EXISTS user_lang (user_id INTEGER, lang TEXT, count INTEGER DEFAULT 0, PRIMARY KEY (user_id, lang));
CREATE TABLE IF NOT EXISTS lang_stats (day TEXT, lang TEXT, count INTEGER DEFAULT 0, PRIMARY KEY (day, lang));
CREATE TABLE IF NOT EXISTS pending_captcha (
  user_id INTEGER PRIMARY KEY, chat_id INTEGER, message_id INTEGER, answer TEXT, wrong INTEGER DEFAULT 0, deadline INTEGER
);
CREATE TABLE IF NOT EXISTS warnings (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, reason TEXT, actor_id INTEGER, at TEXT);
CREATE TABLE IF NOT EXISTS spam_offenses (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, at TEXT);
CREATE TABLE IF NOT EXISTS lists (kind TEXT, value TEXT, added_by INTEGER, at TEXT, PRIMARY KEY (kind, value));
CREATE TABLE IF NOT EXISTS mod_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, day TEXT, action TEXT, severity TEXT,
  actor_id INTEGER, actor_name TEXT, target_id INTEGER, target_name TEXT, reason TEXT, detail TEXT
);
CREATE INDEX IF NOT EXISTS idx_mod_log_day ON mod_log(day);
CREATE INDEX IF NOT EXISTS idx_mod_log_target ON mod_log(target_id);
CREATE TABLE IF NOT EXISTS reviews (
  id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, kind TEXT, status TEXT DEFAULT 'open', reporter_id INTEGER,
  target_id INTEGER, target_name TEXT, chat_msg_id INTEGER, excerpt TEXT, domain TEXT, admin_msg_id INTEGER,
  resolved_by INTEGER, resolved_at TEXT, resolution TEXT
);
CREATE TABLE IF NOT EXISTS msg_stats (day TEXT, user_id INTEGER, count INTEGER DEFAULT 0, PRIMARY KEY (day, user_id));
CREATE TABLE IF NOT EXISTS member_events (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, event TEXT, at TEXT, day TEXT);
CREATE INDEX IF NOT EXISTS idx_member_events_day ON member_events(day);
CREATE TABLE IF NOT EXISTS pending_deletes (chat_id INTEGER, message_id INTEGER, due INTEGER, PRIMARY KEY (chat_id, message_id));
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT);
`;

const AUDIT_COLUMNS = ["id", "at", "action", "severity", "actor_id", "actor_name", "target_id", "target_name", "reason", "detail"];
const iso = (secondsAgo = 0) => isoNow(new Date(Date.now() - secondsAgo * 1000));

function csv(rows, columns) {
  const cell = (v) => {
    const s = v === null || v === undefined ? "" : String(v);
    return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  const lines = [columns.join(",")];
  for (const r of rows) lines.push(columns.map((c) => cell(Array.isArray(r) ? r[columns.indexOf(c)] : r[c])).join(","));
  return Buffer.from("﻿" + lines.join("\r\n") + "\r\n", "utf8");
}

class Database {
  constructor(path, tz = "Africa/Lagos") {
    this.tz = tz;
    this.db = new DatabaseSync(path);
    this.db.exec("PRAGMA journal_mode=WAL; PRAGMA busy_timeout=5000;");
    this.db.exec(SCHEMA);
    this.cache = new Map();
  }

  q(sql) {
    let st = this.cache.get(sql);
    if (!st) { st = this.db.prepare(sql); this.cache.set(sql, st); }
    return st;
  }
  run(sql, ...p) { return this.q(sql).run(...p); }
  one(sql, ...p) { return this.q(sql).get(...p) || null; }
  all(sql, ...p) { return this.q(sql).all(...p); }

  today() { return localDay(this.tz); }
  dayMinus(n) { return addDays(this.today(), -n); }

  // ------------------------------------------------------------------ kv (job markers)
  getKv(key) { const r = this.one("SELECT value FROM kv WHERE key=?", key); return r ? r.value : null; }
  setKv(key, value) { this.run("INSERT INTO kv (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", key, String(value)); }

  // ------------------------------------------------------------------ users
  upsertUser(id, username, first, last, lang = null) {
    const now = iso();
    this.run(`INSERT INTO users (user_id, username, first_name, last_name, last_seen, first_seen, language_code) VALUES (?,?,?,?,?,?,?)
      ON CONFLICT(user_id) DO UPDATE SET username=excluded.username, first_name=excluded.first_name, last_name=excluded.last_name,
      last_seen=excluded.last_seen, language_code=COALESCE(excluded.language_code, users.language_code)`,
    id, (username || "").toLowerCase() || null, first || null, last || null, now, now, lang || null);
  }
  getUser(id) { return this.one("SELECT * FROM users WHERE user_id=?", id); }
  findUsername(u) { return this.one("SELECT * FROM users WHERE username=?", String(u).replace(/^@/, "").toLowerCase()); }
  markJoined(id, verified) { this.run("UPDATE users SET joined_at=?, verified=?, msg_count=0 WHERE user_id=?", iso(), verified ? 1 : 0, id); }
  setVerified(id, v = true) { this.run("UPDATE users SET verified=? WHERE user_id=?", v ? 1 : 0, id); }
  bumpMsgCount(id) { this.run("UPDATE users SET msg_count = msg_count + 1 WHERE user_id=?", id); }
  setNameSig(id, sig) { this.run("UPDATE users SET name_sig=? WHERE user_id=?", sig, id); }

  recordJoin(id, source, label, link, invitedBy, appLang) {
    this.run("INSERT INTO joins (user_id, at, day, source, label, invite_link, invited_by, app_language) VALUES (?,?,?,?,?,?,?,?)",
      id, iso(), this.today(), source, label ?? null, link ?? null, invitedBy ?? null, appLang ?? null);
    this.run("UPDATE users SET join_source=?, join_label=?, invited_by=? WHERE user_id=?", source, label ?? null, invitedBy ?? null, id);
  }

  inProbation(id, hours, messages, endWhen = "both") {
    const u = this.getUser(id);
    if (!u || !u.joined_at) return false; // pre-existing member
    if (!u.verified) return true;
    const ageOk = Date.now() - Date.parse(u.joined_at) >= hours * 3600 * 1000;
    const msgsOk = (u.msg_count || 0) >= messages;
    return !(endWhen === "both" ? ageOk && msgsOk : ageOk || msgsOk);
  }

  // ------------------------------------------------------------------ captcha & delayed deletes
  addCaptcha(userId, chatId, messageId, answer, deadlineSec) {
    this.run("INSERT OR REPLACE INTO pending_captcha (user_id, chat_id, message_id, answer, wrong, deadline) VALUES (?,?,?,?,0,?)",
      userId, chatId, messageId, answer, deadlineSec);
  }
  getCaptcha(userId) { return this.one("SELECT * FROM pending_captcha WHERE user_id=?", userId); }
  captchaWrong(userId) { this.run("UPDATE pending_captcha SET wrong = wrong + 1 WHERE user_id=?", userId); return (this.getCaptcha(userId) || {}).wrong || 0; }
  removeCaptcha(userId) { this.run("DELETE FROM pending_captcha WHERE user_id=?", userId); }
  allCaptchas() { return this.all("SELECT * FROM pending_captcha"); }
  expiredCaptchas(nowSec) { return this.all("SELECT * FROM pending_captcha WHERE deadline<=?", nowSec); }

  scheduleDelete(chatId, messageId, dueSec) {
    this.run("INSERT OR REPLACE INTO pending_deletes (chat_id, message_id, due) VALUES (?,?,?)", chatId, messageId, dueSec);
  }
  takeDueDeletes(nowSec) {
    const rows = this.all("SELECT * FROM pending_deletes WHERE due<=? LIMIT 100", nowSec);
    for (const r of rows) this.run("DELETE FROM pending_deletes WHERE chat_id=? AND message_id=?", r.chat_id, r.message_id);
    return rows;
  }

  // ------------------------------------------------------------------ warnings
  addWarning(userId, reason, actorId) { this.run("INSERT INTO warnings (user_id, reason, actor_id, at) VALUES (?,?,?,?)", userId, reason, actorId, iso()); }
  activeWarnings(userId, expireDays) { return this.all("SELECT * FROM warnings WHERE user_id=? AND at>=? ORDER BY at", userId, iso(expireDays * 86400)); }
  removeLastWarning(userId) {
    const r = this.one("SELECT id FROM warnings WHERE user_id=? ORDER BY id DESC LIMIT 1", userId);
    if (!r) return false;
    this.run("DELETE FROM warnings WHERE id=?", r.id);
    return true;
  }
  clearWarnings(userId) { this.run("DELETE FROM warnings WHERE user_id=?", userId); }
  addSpamOffense(userId) {
    this.run("INSERT INTO spam_offenses (user_id, at) VALUES (?,?)", userId, iso());
    return this.one("SELECT COUNT(*) c FROM spam_offenses WHERE user_id=? AND at>=?", userId, iso(86400)).c;
  }

  // ------------------------------------------------------------------ lists (FR-10)
  listAdd(kind, value, by) { return this.run("INSERT OR IGNORE INTO lists (kind, value, added_by, at) VALUES (?,?,?,?)", kind, value, by, iso()).changes === 1; }
  listRemove(kind, value) { return this.run("DELETE FROM lists WHERE kind=? AND value=?", kind, value).changes === 1; }
  listValues(kind) { return this.all("SELECT value FROM lists WHERE kind=? ORDER BY value", kind).map((r) => r.value); }
  inList(kind, value) { return Boolean(this.one("SELECT 1 x FROM lists WHERE kind=? AND value=?", kind, String(value))); }

  // ------------------------------------------------------------------ audit log (FR-12)
  audit(action, { severity = "low", actorId = 0, actorName = "bot", targetId = null, targetName = null, reason = "", detail = "" } = {}) {
    return this.run(`INSERT INTO mod_log (at, day, action, severity, actor_id, actor_name, target_id, target_name, reason, detail)
      VALUES (?,?,?,?,?,?,?,?,?,?)`, iso(), this.today(), action, severity, actorId, actorName, targetId, targetName, reason || "",
    String(detail || "").slice(0, 500)).lastInsertRowid;
  }
  userHistory(userId, limit = 20) { return this.all("SELECT * FROM mod_log WHERE target_id=? ORDER BY id DESC LIMIT ?", userId, limit); }
  recentAudit(limit = 100) { return this.all("SELECT * FROM mod_log ORDER BY id DESC LIMIT ?", limit); }
  auditCsv({ days = null, userId = null } = {}) {
    let sql = "SELECT * FROM mod_log WHERE 1=1";
    const p = [];
    if (days) { sql += " AND at>=?"; p.push(iso(days * 86400)); }
    if (userId) { sql += " AND target_id=?"; p.push(userId); }
    return csv(this.all(sql + " ORDER BY id", ...p), AUDIT_COLUMNS);
  }

  // ------------------------------------------------------------------ review queue (FR-11)
  addReview(kind, { reporterId = null, targetId = null, targetName = null, chatMsgId = null, excerpt = "", domain = null } = {}) {
    return Number(this.run(`INSERT INTO reviews (at, kind, reporter_id, target_id, target_name, chat_msg_id, excerpt, domain)
      VALUES (?,?,?,?,?,?,?,?)`, iso(), kind, reporterId, targetId, targetName, chatMsgId, String(excerpt || "").slice(0, 500), domain).lastInsertRowid);
  }
  setReviewAdminMsg(id, msgId) { this.run("UPDATE reviews SET admin_msg_id=? WHERE id=?", msgId, id); }
  getReview(id) { return this.one("SELECT * FROM reviews WHERE id=?", id); }
  resolveReview(id, adminId, resolution) {
    return this.run("UPDATE reviews SET status='resolved', resolved_by=?, resolved_at=?, resolution=? WHERE id=? AND status='open'",
      adminId, iso(), resolution, id).changes === 1;
  }
  openReviews(kind = null, limit = 50) {
    return kind ? this.all("SELECT * FROM reviews WHERE status='open' AND kind=? ORDER BY id DESC LIMIT ?", kind, limit)
      : this.all("SELECT * FROM reviews WHERE status='open' ORDER BY id DESC LIMIT ?", limit);
  }

  // ------------------------------------------------------------------ stats (FR-15)
  countMessage(userId, lang = null) {
    const day = this.today();
    this.run("INSERT INTO msg_stats (day, user_id, count) VALUES (?,?,1) ON CONFLICT(day, user_id) DO UPDATE SET count = count + 1", day, userId);
    this.run("UPDATE users SET total_msgs = total_msgs + 1, last_seen=? WHERE user_id=?", iso(), userId);
    if (lang) {
      this.run("INSERT INTO user_lang (user_id, lang, count) VALUES (?,?,1) ON CONFLICT(user_id, lang) DO UPDATE SET count = count + 1", userId, lang);
      this.run("INSERT INTO lang_stats (day, lang, count) VALUES (?,?,1) ON CONFLICT(day, lang) DO UPDATE SET count = count + 1", day, lang);
    }
  }
  memberEvent(userId, event) { this.run("INSERT INTO member_events (user_id, event, at, day) VALUES (?,?,?,?)", userId, event, iso(), this.today()); }

  summary(start, end) {
    const m = this.one("SELECT COALESCE(SUM(count),0) c, COUNT(DISTINCT user_id) u FROM msg_stats WHERE day BETWEEN ? AND ?", start, end);
    const ev = Object.fromEntries(this.all("SELECT event, COUNT(*) c FROM member_events WHERE day BETWEEN ? AND ? GROUP BY event", start, end).map((r) => [r.event, r.c]));
    const actions = Object.fromEntries(this.all("SELECT action, COUNT(*) c FROM mod_log WHERE day BETWEEN ? AND ? GROUP BY action", start, end).map((r) => [r.action, r.c]));
    const byReason = this.all(`SELECT reason, COUNT(*) c FROM mod_log WHERE day BETWEEN ? AND ? AND action='delete'
      GROUP BY reason ORDER BY c DESC LIMIT 10`, start, end).map((r) => [r.reason, r.c]);
    const cnt = (sql) => this.one(sql, start, end).c;
    return {
      messages: m.c, activeUsers: m.u, joins: ev.join || 0, leaves: ev.leave || 0, verified: ev.verified || 0,
      gateFail: ev.gate_fail || 0, raids: ev.raid_start || 0, deleted: actions.delete || 0, warns: actions.warn || 0,
      mutes: actions.mute || 0, kicks: actions.kick || 0, bans: actions.ban || 0, quarantined: actions.quarantine || 0,
      impersonation: actions.impersonation || 0, reports: actions.report || 0,
      high: cnt("SELECT COUNT(*) c FROM mod_log WHERE day BETWEEN ? AND ? AND severity='high'"),
      autoActions: cnt("SELECT COUNT(*) c FROM mod_log WHERE day BETWEEN ? AND ? AND actor_id=0"),
      manualActions: cnt("SELECT COUNT(*) c FROM mod_log WHERE day BETWEEN ? AND ? AND actor_id<>0"),
      byReason, actions,
    };
  }

  dailySeries(days) {
    const out = [];
    for (let i = days - 1; i >= 0; i--) {
      const d = this.dayMinus(i);
      out.push({
        day: d,
        messages: this.one("SELECT COALESCE(SUM(count),0) c FROM msg_stats WHERE day=?", d).c,
        blocked: this.one("SELECT COUNT(*) c FROM mod_log WHERE day=? AND action='delete'", d).c,
        joins: this.one("SELECT COUNT(*) c FROM member_events WHERE day=? AND event='join'", d).c,
        bans: this.one("SELECT COUNT(*) c FROM mod_log WHERE day=? AND action IN ('ban','kick')", d).c,
      });
    }
    return out;
  }

  // ------------------------------------------------------------------ community analytics
  activeUsers(start, end) { return this.one("SELECT COUNT(DISTINCT user_id) c FROM msg_stats WHERE day BETWEEN ? AND ?", start, end).c; }
  dauWauMau() {
    const t = this.today();
    return { dau: this.activeUsers(t, t), wau: this.activeUsers(this.dayMinus(6), t), mau: this.activeUsers(this.dayMinus(29), t) };
  }
  dauSeries(days) {
    const rows = Object.fromEntries(this.all("SELECT day, COUNT(DISTINCT user_id) c FROM msg_stats WHERE day>=? GROUP BY day", this.dayMinus(days - 1)).map((r) => [r.day, r.c]));
    const out = [];
    for (let i = days - 1; i >= 0; i--) { const d = this.dayMinus(i); out.push([d, rows[d] || 0]); }
    return out;
  }
  joinSources(start, end) {
    return this.all(`SELECT j.source, j.label, COUNT(*) c, COALESCE(SUM(u.verified),0) v FROM joins j
      LEFT JOIN users u ON u.user_id = j.user_id WHERE j.day BETWEEN ? AND ?
      GROUP BY j.source, j.label ORDER BY c DESC LIMIT 30`, start, end);
  }
  chatLanguages(start, end) {
    return this.all("SELECT lang, SUM(count) c FROM lang_stats WHERE day BETWEEN ? AND ? GROUP BY lang ORDER BY c DESC", start, end).map((r) => [r.lang, r.c]);
  }
  appLanguages(limit = 15) {
    return this.all("SELECT COALESCE(language_code,'unknown') l, COUNT(*) c FROM users GROUP BY l ORDER BY c DESC LIMIT ?", limit).map((r) => [r.l, r.c]);
  }
  topMembers(start, end, limit = 25) {
    return this.all(`SELECT m.user_id, SUM(m.count) msgs, COUNT(DISTINCT m.day) days, u.username, u.first_name, u.last_name,
        u.join_source, u.join_label, u.language_code, u.last_seen, u.joined_at,
        (SELECT lang FROM user_lang ul WHERE ul.user_id=m.user_id ORDER BY count DESC LIMIT 1) chat_lang
      FROM msg_stats m LEFT JOIN users u ON u.user_id = m.user_id
      WHERE m.day BETWEEN ? AND ? GROUP BY m.user_id ORDER BY msgs DESC LIMIT ?`, start, end, limit);
  }
  topInviters(start, end, limit = 10) {
    return this.all(`SELECT j.invited_by uid, COUNT(*) c, u.username, u.first_name FROM joins j
      LEFT JOIN users u ON u.user_id=j.invited_by WHERE j.invited_by IS NOT NULL AND j.day BETWEEN ? AND ?
      GROUP BY j.invited_by ORDER BY c DESC LIMIT ?`, start, end, limit);
  }
  memberProfile(userId) {
    const u = this.getUser(userId);
    if (!u) return null;
    const agg = this.one("SELECT COALESCE(SUM(count),0) msgs, COUNT(DISTINCT day) days FROM msg_stats WHERE user_id=?", userId);
    const l30 = this.one("SELECT COALESCE(SUM(count),0) msgs, COUNT(DISTINCT day) days FROM msg_stats WHERE user_id=? AND day>=?", userId, this.dayMinus(29));
    return {
      user: u, msgs: agg.msgs, days: agg.days, msgs30: l30.msgs, days30: l30.days,
      langs: this.all("SELECT lang, count FROM user_lang WHERE user_id=? ORDER BY count DESC", userId).map((r) => [r.lang, r.count]),
      invited: this.one("SELECT COUNT(*) c FROM joins WHERE invited_by=?", userId).c,
      history: this.userHistory(userId, 10),
      daily: this.all("SELECT day, count FROM msg_stats WHERE user_id=? ORDER BY day DESC LIMIT 30", userId),
    };
  }
  membersCsv(start, end) {
    const cols = ["user_id", "username", "name", "messages", "active_days", "chat_language", "app_language", "join_source", "join_label", "joined_at", "last_seen"];
    const rows = this.topMembers(start, end, 1000000).map((r) => [r.user_id, r.username, `${r.first_name || ""} ${r.last_name || ""}`.trim(), r.msgs,
      r.days, r.chat_lang, r.language_code, r.join_source, r.join_label, r.joined_at, r.last_seen]);
    return csv(rows, cols);
  }
}

module.exports = { Database, csv };
