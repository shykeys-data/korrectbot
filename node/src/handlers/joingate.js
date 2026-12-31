"use strict";
// FR-1 join gate, FR-9 anti-raid, FR-3 impersonation on join, FR-14 welcome, join-source analytics.
const crypto = require("node:crypto");
const E = require("../enforce");
const { checkIdentity } = require("../safety/impersonation");
const { photoHash, hamming, available: photosAvailable } = require("../safety/photohash");
const { nameSignature } = require("../safety/text");
const { esc, fullName, mention, userLabel, nowSec } = require("../util");

const SHIELD = "🛡";
const DECOYS = ["🍌", "🚗", "⚽", "🎈", "🍕", "🐐", "🌽", "🎧"];
const rand = (n) => crypto.randomInt(n);
const shuffle = (a) => { for (let i = a.length - 1; i > 0; i--) { const j = rand(i + 1); [a[i], a[j]] = [a[j], a[i]]; } return a; };

// ------------------------------------------------------------------ membership helpers
function isIn(cm) {
  if (["member", "administrator", "creator"].includes(cm.status)) return true;
  return cm.status === "restricted" && Boolean(cm.is_member);
}
function joinChange(upd) {
  const was = isIn(upd.old_chat_member), now = isIn(upd.new_chat_member);
  if (!was && now) return "join";
  if (was && !now) return "leave";
  return null;
}

/** how the member got in: {source, label, link, invitedBy}. Tip: one *named* invite link per campaign/KOL */
function joinSource(upd) {
  const user = upd.new_chat_member.user;
  if (upd.via_chat_folder_invite_link) return { source: "folder", label: "chat folder link", link: null, invitedBy: null };
  if (upd.invite_link) {
    const l = upd.invite_link;
    return { source: upd.via_join_request ? "join_request" : "invite_link", label: l.name || l.invite_link, link: l.invite_link, invitedBy: l.creator ? l.creator.id : null };
  }
  if (upd.via_join_request) return { source: "join_request", label: null, link: null, invitedBy: null };
  if (upd.from && upd.from.id !== user.id) return { source: "added", label: fullName(upd.from), link: null, invitedBy: upd.from.id };
  return { source: "public", label: "group username / search", link: null, invitedBy: null };
}

// ------------------------------------------------------------------ FR-3 impersonation
async function photoHashFor(app, userId) {
  if (!photosAvailable()) return null;
  try {
    const photos = await app.api.call("getUserProfilePhotos", { user_id: userId, limit: 1 });
    if (!photos.total_count) return null;
    const smallest = photos.photos[0][0];
    return photoHash(await app.api.downloadFile(smallest.file_id));
  } catch { return null; }
}

async function adminPhotoHashes(app) {
  if (app.adminPhotoHashes.size && Date.now() - app.adminPhotosAt < 3600000) return app.adminPhotoHashes;
  const admins = await app.refreshAdmins();
  const hashes = new Map();
  for (const [id, u] of admins) {
    if (u.is_bot) continue;
    const h = await photoHashFor(app, id);
    if (h !== null) hashes.set(id, h);
  }
  app.adminPhotoHashes = hashes;
  app.adminPhotosAt = Date.now();
  return hashes;
}

/** returns true if the user was flagged and actioned */
async function checkImpersonation(app, user, { withPhoto, trigger, msg = null }) {
  const s = app.settings;
  if (!s.get("impersonation.enabled", true) || app.isTrusted(user.id) || (await app.isGroupAdmin(user.id))) return false;
  await app.refreshAdmins();
  const result = checkIdentity(user.id, user.first_name, user.last_name, user.username, app.protectedList(),
    s.get("impersonation.keywords", []), s.get("impersonation.name_similarity", 0.85));
  const reasons = [...result.reasons];

  if (withPhoto && s.get("impersonation.check_photos", true) && !app.raidActive && photosAvailable()) {
    const mine = await photoHashFor(app, user.id);
    if (mine !== null) {
      const limit = s.get("impersonation.photo_distance", 6);
      for (const [adminId, h] of await adminPhotoHashes(app)) {
        if (adminId !== user.id && hamming(mine, h) <= limit) {
          const admin = app.adminCache && app.adminCache.users.get(adminId);
          reasons.push(`profile photo copies admin ${admin ? fullName(admin) : adminId}`);
          break;
        }
      }
    }
  }
  app.db.setNameSig(user.id, nameSignature(user.first_name, user.last_name, user.username));
  if (!reasons.length) return false;

  const name = fullName(user);
  if (msg) await E.del(app, msg, "impersonation suspect", { severity: "high" });
  const pending = app.db.getCaptcha(user.id);
  if (pending) {
    app.db.removeCaptcha(user.id);
    await E.safe(app.api.deleteMessage(pending.chat_id, pending.message_id));
  }
  const reasonTxt = reasons.join("; ");
  let outcome;
  if (s.get("impersonation.action", "restrict") === "ban") {
    await E.ban(app, user.id, name, `impersonation: ${reasonTxt}`, { severity: "high" });
    outcome = "banned automatically";
  } else {
    await E.mute(app, user.id, name, null, `impersonation: ${reasonTxt}`, { severity: "high" });
    outcome = "restricted until an admin reviews";
  }
  app.db.audit("impersonation", { severity: "high", targetId: user.id, targetName: name, reason: reasonTxt, detail: trigger });
  const rid = app.db.addReview("impersonation", { targetId: user.id, targetName: name, excerpt: reasonTxt });
  const sent = await E.alert(app, "high",
    `🎭 <b>Possible admin impersonation</b> (${esc(trigger)})\nUser: ${userLabel(user)}\nWhy: ${esc(reasonTxt)}\nAction: ${outcome}`,
    E.actionButtons(user.id, rid, ["trust", "ban", "kick", "dismiss"]));
  if (sent) app.db.setReviewAdminMsg(rid, sent.message_id);
  return true;
}

// ------------------------------------------------------------------ FR-1 captcha
function buildChallenge(mode, userId) {
  let q, answer, opts;
  if (mode === "math") {
    const a = 2 + rand(8), b = 2 + rand(8);
    answer = String(a + b);
    const set = new Set([answer]);
    while (set.size < 4) set.add(String(a + b + [-3, -2, -1, 1, 2, 3][rand(6)]));
    opts = shuffle([...set]);
    q = `What is <b>${a} + ${b}</b>? Tap the right answer`;
  } else {
    answer = SHIELD;
    opts = shuffle([...shuffle([...DECOYS]).slice(0, 3), SHIELD]);
    q = `Tap the <b>${SHIELD} shield</b>`;
  }
  return { q, answer, markup: { inline_keyboard: [opts.map((o) => ({ text: o, callback_data: `cap|${userId}|${o}` }))] } };
}

async function startCaptcha(app, user) {
  const s = app.settings;
  const raid = app.raidActive;
  const mode = raid ? s.get("raid.gate_mode", "math") : s.get("join_gate.mode", "button");
  const timeout = raid ? s.get("raid.timeout_seconds", 90) : s.get("join_gate.timeout_seconds", 180);
  const { q, answer, markup } = buildChallenge(mode, user.id);
  if (!(await E.mute(app, user.id, fullName(user), null, "awaiting join verification", { audit: false }))) return; // no rights: don't trap user
  let m;
  try {
    m = await app.api.sendMessage(s.groupChatId,
      `👋 ${mention(user.id, user.first_name)}, welcome!\nTo keep bots and scammers out, please verify you're human: ${q} within <b>${Math.max(1, Math.floor(timeout / 60))} min</b>.`,
      { reply_markup: markup });
  } catch (e) {
    app.log.warn?.("captcha send failed:", e.message);
    await E.unmute(app, user.id, fullName(user), "", { audit: false });
    return;
  }
  app.db.addCaptcha(user.id, s.groupChatId, m.message_id, answer, nowSec() + timeout);
}

/** called by the scheduler for every captcha whose deadline passed */
async function captchaTimeout(app, row) {
  app.db.removeCaptcha(row.user_id);
  await E.safe(app.api.deleteMessage(row.chat_id, row.message_id));
  const u = app.db.getUser(row.user_id);
  await E.kick(app, row.user_id, (u && u.first_name) || String(row.user_id), "did not verify in time");
  app.db.memberEvent(row.user_id, "gate_fail");
}

async function onCaptcha(app, q) {
  const [, uidStr, choice] = q.data.split("|");
  const uid = Number(uidStr);
  if (q.from.id !== uid) return E.safe(app.api.answer(q.id, "This button is for the new member only 🙂"));
  const row = app.db.getCaptcha(uid);
  if (!row) return E.safe(app.api.answer(q.id, "This check has expired."));
  const name = fullName(q.from);
  if (choice === row.answer) {
    app.db.removeCaptcha(uid);
    await E.safe(app.api.answer(q.id, "✅ Verified — welcome!"));
    await E.unmute(app, uid, name, "", { audit: false });
    app.db.setVerified(uid, true);
    app.db.memberEvent(uid, "verified");
    if (app.settings.get("join_gate.delete_captcha_after_pass", true) && q.message) await E.safe(app.api.deleteMessage(q.message.chat.id, q.message.message_id));
    return sendWelcome(app, q.from);
  }
  const wrong = app.db.captchaWrong(uid);
  if (wrong >= app.settings.get("join_gate.max_wrong_answers", 2)) {
    app.db.removeCaptcha(uid);
    await E.safe(app.api.answer(q.id, "❌ Verification failed.", true));
    if (q.message) await E.safe(app.api.deleteMessage(q.message.chat.id, q.message.message_id));
    await E.kick(app, uid, name, "failed join verification");
    app.db.memberEvent(uid, "gate_fail");
  } else {
    await E.safe(app.api.answer(q.id, "❌ Wrong answer, try again.", true));
  }
}

// ------------------------------------------------------------------ FR-14 welcome
async function sendWelcome(app, user) {
  const s = app.settings;
  if (!s.get("welcome.enabled", true) || (app.raidActive && s.get("raid.skip_welcome", true))) return;
  const text = s.get("welcome.message", "Welcome {mention}!").replace("{group}", esc(s.groupName)).replace("{mention}", mention(user.id, user.first_name));
  const keyboard = [[{ text: "📜 Rules", callback_data: "info|rules" }, { text: "🔎 Verify an admin", callback_data: "info|admins" }]];
  const links = s.get("links", []);
  if (links.length) keyboard.push(links.slice(0, 2).map((l) => ({ text: l.label, url: l.url })));
  if (app.lastWelcomeId) await E.safe(app.api.deleteMessage(s.groupChatId, app.lastWelcomeId)); // keep one welcome on screen
  const m = await E.safe(app.api.sendMessage(s.groupChatId, text, { reply_markup: { inline_keyboard: keyboard } }));
  if (m) {
    app.lastWelcomeId = m.message_id;
    E.deleteLater(app, m.chat.id, m.message_id, s.get("welcome.delete_after_seconds", 300));
  }
}

// ------------------------------------------------------------------ member updates
async function onMemberUpdate(app, upd) {
  const s = app.settings;
  if (upd.chat.id !== s.groupChatId) return;
  const change = joinChange(upd);
  const user = upd.new_chat_member.user;
  if (change === "leave") {
    app.db.memberEvent(user.id, "leave");
    const pending = app.db.getCaptcha(user.id);
    if (pending) { app.db.removeCaptcha(user.id); await E.safe(app.api.deleteMessage(pending.chat_id, pending.message_id)); }
    return;
  }
  if (change !== "join") return; // name changes are re-checked when the member next posts

  app.db.upsertUser(user.id, user.username, user.first_name, user.last_name, user.language_code);
  app.db.memberEvent(user.id, "join");
  const adder = upd.from;
  const addedByAdmin = adder && adder.id !== user.id && (await app.isGroupAdmin(adder.id));
  const src = joinSource(upd);
  app.db.recordJoin(user.id, src.source, src.label, src.link, src.invitedBy, user.language_code);
  const creator = upd.invite_link && upd.invite_link.creator;
  if (creator && !app.db.getUser(creator.id)) app.db.upsertUser(creator.id, creator.username, creator.first_name, creator.last_name);

  if (user.is_bot) { // bots added by non-admins are removed (classic spam vector)
    if (!addedByAdmin) {
      await E.kick(app, user.id, fullName(user), "bot added by a non-admin", { severity: "medium" });
      await E.alert(app, "medium", `🤖 Removed bot ${userLabel(user)} added by ${adder ? userLabel(adder) : "unknown"}`);
    }
    return;
  }

  // FR-9 raid detection
  if (s.get("raid.enabled", true)) {
    const burst = app.flood.recordJoin(s.get("raid.joins_threshold", 25), s.get("raid.window_seconds", 60));
    if (burst || app.raidActive) {
      const newly = app.startRaid(s.get("raid.duration_minutes", 20));
      app.raidJoins++;
      if (newly) {
        app.db.memberEvent(null, "raid_start");
        app.db.audit("raid_mode_on", { severity: "high", reason: "mass joins detected" });
        await E.alert(app, "high",
          `🌊 <b>Raid detected</b> — ${s.get("raid.joins_threshold", 25)}+ joins in ${s.get("raid.window_seconds", 60)}s.\n` +
          `Join gate tightened (${s.get("raid.gate_mode", "math")} challenge, ${s.get("raid.timeout_seconds", 90)}s), welcomes paused.\n` +
          "Use /raid off to end early, or set kick_all_new_joins in config.js for lockdown.");
      }
    }
  }

  if (app.isBlacklisted(user.id)) {
    await E.ban(app, user.id, fullName(user), "blacklisted user rejoined", { severity: "high" });
    await E.alert(app, "medium", `⛔ Blacklisted user ${userLabel(user)} tried to join — banned.`);
    return;
  }
  if (app.raidActive && s.get("raid.kick_all_new_joins", false) && !addedByAdmin) {
    await E.kick(app, user.id, fullName(user), "raid lockdown");
    app.db.memberEvent(user.id, "gate_fail");
    return;
  }
  if (await checkImpersonation(app, user, { withPhoto: true, trigger: "on join" })) {
    app.db.markJoined(user.id, false);
    return;
  }
  if (s.get("join_gate.enabled", true) && !addedByAdmin) {
    app.db.markJoined(user.id, false);
    await startCaptcha(app, user);
  } else {
    app.db.markJoined(user.id, true);
    app.db.memberEvent(user.id, "verified");
    await sendWelcome(app, user);
  }
}

module.exports = { onMemberUpdate, onCaptcha, captchaTimeout, checkImpersonation, sendWelcome, joinSource, joinChange };
