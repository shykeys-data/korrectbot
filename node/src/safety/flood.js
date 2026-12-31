"use strict";
// FR-4 / FR-9 in-memory rate trackers (bounded, so memory stays flat in a 26K+ group).
const crypto = require("node:crypto");
const { fold } = require("./text");

const textHash = (t) => crypto.createHash("sha1").update(fold(t).split(/\s+/).filter(Boolean).join(" ")).digest("hex").slice(0, 16);
const now = () => Date.now() / 1000;

class FloodTracker {
  constructor() {
    this.msgs = new Map();        // user → [t]
    this.stickers = new Map();
    this.userTexts = new Map();   // user → [[hash, t]]
    this.globalTexts = new Map(); // hash → Map(user → t)
    this.globalMsgIds = new Map();// hash → Map(user → [msgId])
    this.joins = [];
    this.lastGc = now();
  }

  static push(map, key, value, max) {
    let arr = map.get(key);
    if (!arr) map.set(key, (arr = []));
    arr.push(value);
    if (arr.length > max) arr.shift();
    return arr;
  }

  hitRate(userId, limit, seconds, t = now()) {
    const q = FloodTracker.push(this.msgs, userId, t, 50);
    return q.filter((x) => t - x <= seconds).length > limit;
  }

  hitSticker(userId, limit, seconds, t = now()) {
    const q = FloodTracker.push(this.stickers, userId, t, 20);
    return q.filter((x) => t - x <= seconds).length > limit;
  }

  hitRepeat(userId, text, count, seconds, t = now()) {
    const h = textHash(text);
    const q = FloodTracker.push(this.userTexts, userId, [h, t], 20);
    return q.filter(([hh, x]) => hh === h && t - x <= seconds).length >= count;
  }

  /** returns the Set of users who posted the same text (if >= users), else empty Set */
  hitCrossUser(userId, text, users, seconds, t = now(), msgId = null) {
    this.gc(t, seconds);
    const h = textHash(text);
    if (!this.globalTexts.has(h)) this.globalTexts.set(h, new Map());
    const bucket = this.globalTexts.get(h);
    bucket.set(userId, t);
    if (msgId !== null) {
      if (!this.globalMsgIds.has(h)) this.globalMsgIds.set(h, new Map());
      const m = this.globalMsgIds.get(h);
      if (!m.has(userId)) m.set(userId, []);
      m.get(userId).push(msgId);
    }
    const active = new Set([...bucket].filter(([, x]) => t - x <= seconds).map(([u]) => u));
    return active.size >= users ? active : new Set();
  }

  takeMessageIds(text) {
    const h = textHash(text);
    const m = this.globalMsgIds.get(h) || new Map();
    this.globalMsgIds.delete(h);
    return m;
  }

  recordJoin(threshold, seconds, t = now()) {
    this.joins.push(t);
    if (this.joins.length > 2000) this.joins.shift();
    return this.joins.filter((x) => t - x <= seconds).length >= threshold;
  }

  gc(t, seconds) {
    if (t - this.lastGc < 60) return;
    this.lastGc = t;
    for (const [h, bucket] of this.globalTexts) {
      for (const [u, x] of bucket) if (t - x > Math.max(seconds, 600)) bucket.delete(u);
      if (!bucket.size) { this.globalTexts.delete(h); this.globalMsgIds.delete(h); }
    }
    for (const store of [this.msgs, this.stickers, this.userTexts]) {
      if (store.size <= 5000) continue;
      for (const [u, q] of store) {
        const last = q[q.length - 1];
        const lt = Array.isArray(last) ? last[1] : last;
        if (!q.length || t - lt > 3600) store.delete(u);
      }
    }
  }
}

module.exports = { FloodTracker, textHash };
