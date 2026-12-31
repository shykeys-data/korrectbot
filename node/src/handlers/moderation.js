"use strict";
// FR-7 admin moderation commands and FR-11 member reporting.
const E = require("../enforce");
const { esc, excerpt, fullName, humanTd, mention, messageLink, parseDuration, userLabel } = require("../util");
const { adminOnly, isPrivate, reply, tidy, resolveTarget, actorOf } = require("./common");

async function target(c, protectAdmins = true) {
  const t = resolveTarget(c);
  if (t.id === null) {
    await reply(c, "Reply to the member's message, or give their user ID or @username (the bot must have seen them before).");
    return null;
  }
  if (protectAdmins && (await c.app.isGroupAdmin(t.id))) {
    await reply(c, "That's an admin — I won't act against admins.");
    return null;
  }
  return t;
}

async function confirm(c, text) {
  const m = await E.safe(reply(c, text));
  if (m && !isPrivate(c)) E.deleteLater(c.app, m.chat.id, m.message_id, 60);
  await tidy(c);
}

const warn = adminOnly(async (c) => {
  const t = await target(c); if (!t) return;
  const reason = t.rest.join(" ") || "breaking the group rules";
  if (c.msg.reply_to_message) await E.del(c.app, c.msg.reply_to_message, `removed with /warn: ${reason}`, { actor: actorOf(c) });
  const outcome = await E.warn(c.app, t.id, t.name, reason, { actor: actorOf(c) });
  await E.alert(c.app, "low", `⚠️ ${userLabel(c.user)} warned ${mention(t.id, t.name)} — ${esc(outcome)} · ${esc(reason)}`);
  await tidy(c);
});

const unwarn = adminOnly(async (c) => {
  const t = await target(c); if (!t) return;
  const { app } = c;
  app.db.removeLastWarning(t.id);
  app.db.audit("unwarn", { actorId: actorOf(c).id, actorName: actorOf(c).name, targetId: t.id, targetName: t.name });
  const n = app.db.activeWarnings(t.id, app.settings.get("warnings.expire_days", 30)).length;
  await confirm(c, `✅ Removed a warning from ${mention(t.id, t.name)} — now ${n} active.`);
});

const warns = adminOnly(async (c) => {
  const t = resolveTarget(c);
  if (t.id === null) return reply(c, "Reply to a member or give an ID/@username.");
  const rows = c.app.db.activeWarnings(t.id, c.app.settings.get("warnings.expire_days", 30));
  const lines = rows.length ? rows.map((r) => `• ${r.at.slice(0, 10)} — ${esc(r.reason)}`) : ["No active warnings."];
  return reply(c, `⚠️ ${mention(t.id, t.name)}: <b>${rows.length}</b> active\n${lines.join("\n")}`);
});

const mute = adminOnly(async (c) => {
  const t = await target(c); if (!t) return;
  let d = t.rest.length ? parseDuration(t.rest[0]) : null;
  const reason = (d ? t.rest.slice(1) : t.rest).join(" ") || "no reason given";
  d = d || 3600;
  if (await E.mute(c.app, t.id, t.name, d, reason, { actor: actorOf(c) })) await confirm(c, `🔇 ${mention(t.id, t.name)} muted for <b>${humanTd(d)}</b>. Reason: ${esc(reason)}`);
  else await reply(c, "Couldn't mute — check the bot has 'Ban users' admin rights.");
});

const unmute = adminOnly(async (c) => {
  const t = await target(c); if (!t) return;
  if (await E.unmute(c.app, t.id, t.name, "unmuted by admin", { actor: actorOf(c) })) await confirm(c, `🔊 ${mention(t.id, t.name)} can chat again.`);
});

const kick = adminOnly(async (c) => {
  const t = await target(c); if (!t) return;
  const reason = t.rest.join(" ") || "no reason given";
  if (await E.kick(c.app, t.id, t.name, reason, { actor: actorOf(c) })) await confirm(c, `👢 ${mention(t.id, t.name)} removed. Reason: ${esc(reason)}`);
});

const ban = adminOnly(async (c) => {
  const t = await target(c); if (!t) return;
  const reason = t.rest.join(" ") || "no reason given";
  if (await E.ban(c.app, t.id, t.name, reason, { actor: actorOf(c) })) {
    await confirm(c, `⛔ ${mention(t.id, t.name)} banned. Reason: ${esc(reason)}`);
    await E.alert(c.app, "low", `⛔ ${userLabel(c.user)} banned ${mention(t.id, t.name)} (<code>${t.id}</code>) · ${esc(reason)}`);
  }
});

const unban = adminOnly(async (c) => {
  const t = await target(c, false); if (!t) return;
  if (await E.unban(c.app, t.id, t.name, { actor: actorOf(c) })) await confirm(c, `✅ ${mention(t.id, t.name)} unbanned (they can rejoin with a link).`);
});

const delCmd = adminOnly(async (c) => {
  if (c.msg.reply_to_message) await E.del(c.app, c.msg.reply_to_message, "removed by admin", { actor: actorOf(c) });
  await tidy(c);
});

// ------------------------------------------------------------------ FR-11 reporting
async function report(c) {
  const { app, msg, chat, user } = c;
  if (isPrivate(c)) {
    return reply(c, "To report a message, reply to it in the group with /report.\nIf someone DM'd you pretending to be an admin, " +
      "forward their message to me here and I'll pass it to the admins.");
  }
  if (chat.id !== app.settings.groupChatId) return;
  if (Date.now() - (app.reportCooldown.get(user.id) || 0) < 30000) return tidy(c);
  app.reportCooldown.set(user.id, Date.now());
  const bad = msg.reply_to_message;
  if (!bad) {
    const m = await E.safe(reply(c, "Reply to the suspicious message with /report 🙏"));
    if (m) E.deleteLater(app, m.chat.id, m.message_id, 20);
    return;
  }
  const t = bad.from;
  if (t && (await app.isGroupAdmin(t.id))) return tidy(c);
  const reason = c.args.join(" ") || "—";
  const tname = t ? fullName(t) : "unknown";
  const rid = app.db.addReview("report", { reporterId: user.id, targetId: t ? t.id : null, targetName: tname, chatMsgId: bad.message_id, excerpt: excerpt(bad) });
  app.db.audit("report", { actorId: user.id, actorName: fullName(user), targetId: t ? t.id : null, targetName: tname, reason, detail: excerpt(bad) });
  const sent = await E.alert(app, "medium",
    `🚩 <b>Report #${rid}</b> by ${userLabel(user)}\nAgainst: ${t ? userLabel(t) : "unknown"}\nReason: ${esc(reason)}\n` +
    `Message: <i>${esc(excerpt(bad))}</i>\n<a href="${messageLink(chat, bad.message_id)}">Open message</a>`,
    E.actionButtons(t ? t.id : 0, rid, ["del", "warn", "mute24", "ban", "dismiss"]));
  if (sent) app.db.setReviewAdminMsg(rid, sent.message_id);
  const m = await E.safe(reply(c, "✅ Thanks — the admins have been notified."));
  if (m) E.deleteLater(app, m.chat.id, m.message_id, 20);
  await tidy(c);
}

/** members forward a scam DM to the bot privately → admins get it */
async function forwardedDmReport(app, msg) {
  const o = msg.forward_origin;
  const sender = o && o.sender_user;
  const who = sender ? userLabel(sender) : esc((o && o.sender_user_name) || "hidden user");
  await E.alert(app, "high", `📨 <b>Scam DM reported</b> by ${userLabel(msg.from)}\nSender: ${who}\nMessage: <i>${esc(excerpt(msg))}</i>`,
    sender ? E.actionButtons(sender.id, null, ["ban", "dismiss"]) : null);
  await E.safe(app.api.sendMessage(msg.chat.id, "✅ Thank you! The admins have been alerted. Please block that account — real admins never DM first."));
}

module.exports = { commands: { warn, unwarn, warns, mute, unmute, kick, ban, unban, del: delCmd, report }, forwardedDmReport };
