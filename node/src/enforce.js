"use strict";
// Every enforcement action goes through here so it is applied, audited (FR-12) and alerted (FR-13)
// the same way — whether triggered automatically or by an admin.
const { NO_PERMS, ALL_PERMS } = require("./tg");
const { esc, mention, parseDuration, humanTd, nowSec, excerpt, fullName } = require("./util");

const BOT = { id: 0, name: "Safety Bot" };

const LABELS = {
  del: "🗑 Delete msg", warn: "⚠️ Warn", mute24: "🔇 Mute 24h", unmute: "🔊 Unmute", kick: "👢 Kick", ban: "⛔ Ban",
  trust: "✅ Not a threat (trust)", dismiss: "👍 Dismiss", allowdom: "✅ Allow domain", blockdom: "🚫 Blacklist domain",
};

/** inline keyboard for the admin chat. callback_data = act|<action>|<userId>|<reviewId> */
function actionButtons(userId, reviewId, actions = ["warn", "mute24", "ban", "dismiss"]) {
  const buttons = actions.map((a) => ({ text: LABELS[a], callback_data: `act|${a}|${userId || 0}|${reviewId || 0}` }));
  const rows = [];
  for (let i = 0; i < buttons.length; i += 2) rows.push(buttons.slice(i, i + 2));
  return { inline_keyboard: rows };
}

async function safe(p) { try { return await p; } catch { return null; } }

/** schedule a message for deletion (stored in the DB, so it survives restarts) */
function deleteLater(app, chatId, messageId, seconds) {
  if (seconds > 0 && messageId) app.db.scheduleDelete(chatId, messageId, nowSec() + seconds);
}

// ------------------------------------------------------------------ alerts & notices
async function alert(app, severity, text, markup = null) {
  const s = app.settings;
  const icon = { high: "🚨", medium: "⚠️", low: "ℹ️" }[severity] || "ℹ️";
  const body = `${icon} <b>${severity.toUpperCase()}</b>\n${text}`;
  let sent = null;
  if (s.adminLogChatId) sent = await safe(app.api.sendMessage(s.adminLogChatId, body, markup ? { reply_markup: markup } : {}));
  else app.log.info?.("ALERT", severity, text.replace(/<[^>]+>/g, ""));
  if (severity === "high" && s.get("alerts.dm_admins_on_high", true)) {
    const gap = s.get("alerts.min_dm_interval_seconds", 30) * 1000;
    if (Date.now() - app.lastAlertDm >= gap) {
      app.lastAlertDm = Date.now();
      for (const uid of s.alertUserIds) await safe(app.api.sendMessage(uid, body)); // admin must have /start-ed the bot
    }
  }
  return sent;
}

/** short, self-deleting note in the group explaining why a message was removed */
async function notice(app, userId, name, text) {
  const s = app.settings;
  if (!s.get("notices.enabled", true) || app.raidActive || !app.noticeAllowed(userId)) return;
  const m = await safe(app.api.sendMessage(s.groupChatId, `${mention(userId, name)}, ${text}`));
  if (m) deleteLater(app, m.chat.id, m.message_id, s.get("notices.delete_after_seconds", 20));
}

// ------------------------------------------------------------------ primitive actions
async function del(app, msg, reason, { severity = "low", actor = BOT, audit = true } = {}) {
  const ok = Boolean(await safe(app.api.deleteMessage(msg.chat.id, msg.message_id)));
  if (audit && msg.from) {
    app.db.audit("delete", { severity, actorId: actor.id, actorName: actor.name, targetId: msg.from.id, targetName: fullName(msg.from), reason, detail: excerpt(msg) });
  }
  return ok;
}

async function mute(app, userId, name, seconds, reason, { severity = "low", actor = BOT, audit = true } = {}) {
  try {
    await app.api.restrict(app.settings.groupChatId, userId, NO_PERMS, seconds ? nowSec() + seconds : undefined);
  } catch (e) {
    app.log.warn?.(`mute failed for ${userId}: ${e.message}`);
    return false;
  }
  if (audit) app.db.audit("mute", { severity, actorId: actor.id, actorName: actor.name, targetId: userId, targetName: name, reason, detail: humanTd(seconds ?? null) });
  return true;
}

async function unmute(app, userId, name, reason = "", { actor = BOT, audit = true } = {}) {
  try {
    const chat = await app.api.getChat(app.settings.groupChatId);
    await app.api.restrict(app.settings.groupChatId, userId, chat.permissions || ALL_PERMS);
  } catch (e) {
    app.log.warn?.(`unmute failed for ${userId}: ${e.message}`);
    return false;
  }
  if (audit) app.db.audit("unmute", { actorId: actor.id, actorName: actor.name, targetId: userId, targetName: name, reason });
  return true;
}

async function kick(app, userId, name, reason, { severity = "low", actor = BOT, audit = true } = {}) {
  const gid = app.settings.groupChatId;
  try {
    await app.api.ban(gid, userId, { until_date: nowSec() + 60 });
    await app.api.unban(gid, userId);
  } catch (e) {
    app.log.warn?.(`kick failed for ${userId}: ${e.message}`);
    return false;
  }
  if (audit) app.db.audit("kick", { severity, actorId: actor.id, actorName: actor.name, targetId: userId, targetName: name, reason });
  return true;
}

async function ban(app, userId, name, reason, { severity = "medium", actor = BOT, revoke = true } = {}) {
  try {
    await app.api.ban(app.settings.groupChatId, userId, { revoke_messages: revoke });
  } catch (e) {
    app.log.warn?.(`ban failed for ${userId}: ${e.message}`);
    return false;
  }
  app.db.audit("ban", { severity, actorId: actor.id, actorName: actor.name, targetId: userId, targetName: name, reason });
  return true;
}

async function unban(app, userId, name, { actor = BOT } = {}) {
  if (!(await safe(app.api.unban(app.settings.groupChatId, userId)))) return false;
  app.db.audit("unban", { actorId: actor.id, actorName: actor.name, targetId: userId, targetName: name });
  return true;
}

// ------------------------------------------------------------------ FR-6 warnings
function ladderStep(ladder, count) {
  if (!ladder || !ladder.length) return null;
  const steps = [...ladder].sort((a, b) => a.at - b.at);
  const exact = steps.find((s) => Number(s.at) === count);
  if (exact) return exact;
  return count > Number(steps[steps.length - 1].at) ? steps[steps.length - 1] : null;
}

async function warn(app, userId, name, reason, { actor = BOT, severity = "low", announce = true } = {}) {
  const s = app.settings;
  app.db.addWarning(userId, reason, actor.id);
  app.db.audit("warn", { severity, actorId: actor.id, actorName: actor.name, targetId: userId, targetName: name, reason });
  const count = app.db.activeWarnings(userId, s.get("warnings.expire_days", 30)).length;
  const ladder = s.get("warnings.ladder", []);
  const maxAt = ladder.length ? Math.max(...ladder.map((x) => Number(x.at))) : count;
  const step = ladderStep(ladder, count);
  let outcome = `warning ${count}/${maxAt}`;
  if (step) {
    const why = `${count} warnings — ${reason}`;
    if (step.action === "mute") {
      const d = parseDuration(step.duration) || 3600;
      await mute(app, userId, name, d, why, { severity });
      outcome += ` → muted ${humanTd(d)}`;
    } else if (step.action === "kick") {
      await kick(app, userId, name, why, { severity });
      outcome += " → removed from the group";
    } else if (step.action === "ban") {
      await ban(app, userId, name, why, { severity });
      app.db.clearWarnings(userId);
      outcome += " → banned";
    }
  }
  if (announce && s.get("notices.enabled", true) && !app.raidActive) {
    const m = await safe(app.api.sendMessage(s.groupChatId, `⚠️ ${mention(userId, name)} — ${esc(outcome)}\nReason: ${esc(reason)}`));
    if (m) deleteLater(app, m.chat.id, m.message_id, 60);
  }
  return outcome;
}

// ------------------------------------------------------------------ FR-4 escalating spam mutes
async function spamEscalate(app, userId, name, reason) {
  const n = app.db.addSpamOffense(userId);
  const ladder = app.settings.get("flood.mute_ladder", ["10m", "1h", "24h", "7d"]);
  const d = parseDuration(ladder[Math.min(n, ladder.length) - 1]) || 3600;
  await mute(app, userId, name, d, `spam offence #${n}: ${reason}`, { severity: "medium" });
  return `muted ${humanTd(d)} (offence #${n} in 24h)`;
}

module.exports = { BOT, actionButtons, alert, notice, del, mute, unmute, kick, ban, unban, warn, spamEscalate, ladderStep, deleteLater, safe };
