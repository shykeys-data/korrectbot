"use strict";
// The bot's runtime: Telegram API, settings, database, caches, raid mode. Passed to every handler as `app`.
const { LinkChecker, FeedStore } = require("./safety/links");
const { FloodTracker } = require("./safety/flood");
const { skeleton } = require("./safety/text");

const ADMIN_CACHE_MS = 5 * 60 * 1000;

class App {
  constructor({ api, settings, db, feeds, log = console }) {
    this.api = api;
    this.settings = settings;
    this.db = db;
    this.feeds = feeds || new FeedStore(settings.feedCachePath, log);
    this.log = log;
    this.links = new LinkChecker({}, [], [], this.feeds.domains);
    this.flood = new FloodTracker();
    this.raidUntil = 0;
    this.raidManual = false;
    this.raidJoins = 0;
    this.raidWasOn = false;
    this.adminCache = null;           // {at, users: Map(id → user)}
    this.adminPhotoHashes = new Map();
    this.adminPhotosAt = 0;
    this.noticeLast = new Map();
    this.lastAlertDm = 0;
    this.lastWelcomeId = null;
    this.lastErrorAlert = 0;
    this.reportCooldown = new Map();
    this.startedAt = Date.now();
    this.me = null;
    this.rebuildLists();
  }

  // ---------------------------------------------------------------- lists
  rebuildLists() {
    this.links.update(this.settings.get("links_policy", {}), this.db.listValues("allow_domain"), this.db.listValues("block_domain"), this.feeds.domains);
  }
  bannedWords() { return [...this.settings.get("content.banned_words", []), ...this.db.listValues("word")]; }
  isTrusted(id) { return this.db.inList("trusted_user", String(id)); }
  isBlacklisted(id) { return this.db.inList("blacklisted_user", String(id)); }

  // ---------------------------------------------------------------- admins
  async refreshAdmins(force = false) {
    if (!force && this.adminCache && Date.now() - this.adminCache.at < ADMIN_CACHE_MS) return this.adminCache.users;
    try {
      const members = await this.api.getAdmins(this.settings.groupChatId);
      this.adminCache = { at: Date.now(), users: new Map(members.map((m) => [m.user.id, m.user])) };
    } catch (e) {
      this.log.warn?.("could not fetch admins:", e.message);
      if (!this.adminCache) this.adminCache = { at: Date.now(), users: new Map() };
    }
    return this.adminCache.users;
  }
  async isGroupAdmin(userId) {
    if (this.settings.ownerIds.has(userId)) return true;
    return (await this.refreshAdmins()).has(userId);
  }
  canConfigure(userId, isAdmin) {
    const s = this.settings;
    if (s.ownerIds.has(userId) || s.configAdminIds.has(userId)) return true;
    return isAdmin && s.configAdminIds.size === 0; // no explicit config allowlist → any group admin
  }

  // ---------------------------------------------------------------- raid mode
  get raidActive() { return this.raidManual || Date.now() < this.raidUntil; }
  startRaid(minutes, manual = false) {
    const was = this.raidActive;
    this.raidUntil = Date.now() + minutes * 60000;
    this.raidManual = this.raidManual || manual;
    if (!was) this.raidJoins = 0;
    return !was;
  }
  stopRaid() { this.raidUntil = 0; this.raidManual = false; }

  // ---------------------------------------------------------------- impersonation targets
  protectedList() {
    const out = [];
    const seen = new Set();
    for (const [id, u] of (this.adminCache ? this.adminCache.users : new Map())) {
      if (u.is_bot) continue;
      seen.add((u.username || "").toLowerCase());
      out.push({ userId: id, names: [skeleton(u.first_name), skeleton(u.username), skeleton(`${u.first_name || ""}${u.last_name || ""}`)].filter(Boolean) });
    }
    for (const p of this.settings.get("protected_admins", [])) {
      if (seen.has((p.username || "").toLowerCase())) continue;
      out.push({ userId: null, names: [skeleton(p.username), skeleton(p.name)].filter(Boolean) });
    }
    return out;
  }

  noticeAllowed(userId) {
    const cooldown = this.settings.get("notices.per_user_cooldown_seconds", 60) * 1000;
    const now = Date.now();
    if (now - (this.noticeLast.get(userId) || 0) < cooldown) return false;
    this.noticeLast.set(userId, now);
    if (this.noticeLast.size > 5000) for (const [u, t] of this.noticeLast) if (now - t > cooldown) this.noticeLast.delete(u);
    return true;
  }
}

module.exports = { App };
