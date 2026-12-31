"use strict";
// Member info commands, admin analytics, audit export, raid control, status & reload.
const E = require("../enforce");
const { VERSION } = require("../settings");
const { similarity } = require("../safety/impersonation");
const { skeleton } = require("../safety/text");
const { LANG_NAMES } = require("../safety/lang");
const { available: photosAvailable } = require("../safety/photohash");
const { esc, fullName, mention, addDays } = require("../util");
const { adminOnly, configOnly, isAdmin, isPrivate, reply, resolveTarget, sendPrivately, actorOf } = require("./common");

const MEMBER_HELP = `🛡 <b>KorrectBot</b>

/rules — community rules
/admins — the real admin team
/verify @username — check if someone is a real admin
/report — reply to a suspicious message to alert admins
/id — show your Telegram ID

<b>Remember:</b> admins NEVER DM first and there are no giveaways via DM.`;

const ADMIN_HELP = `
<b>Moderation</b> (reply to a message, or give ID/@username)
/warn [reason] · /unwarn · /warns
/mute [10m|2h|1d] [reason] · /unmute
/kick [reason] · /ban [reason] · /unban · /del
/reviews — open reports / held links / impersonation flags

<b>Lists</b>
/allowdomain · /unallowdomain · /blockdomain · /unblockdomain
/blockword · /unblockword (prefix re: for regex)
/trust · /untrust · /blacklist · /unblacklist · /lists

<b>Insights & audit</b>
/stats [days] · /dau · /userstats @user · /history @user
/export [days] — audit log CSV · /export members [days] — member activity CSV

<b>Control</b>
/raid on [minutes] | off · /pinrules · /status · /reload`;

const period = (app, days) => { const end = app.db.today(); return [addDays(end, -(days - 1)), end]; };

async function autoDelete(c, m, seconds) { if (m && !isPrivate(c)) E.deleteLater(c.app, m.chat.id, m.message_id, seconds); }

// ------------------------------------------------------------------ member commands
async function start(c) {
  const links = c.app.settings.get("links", []);
  let text = MEMBER_HELP;
  if (isPrivate(c)) text += "\n\n📨 Got a suspicious DM from someone claiming to be an admin or support? <b>Forward it to me</b> and I'll alert the admins.";
  return reply(c, text, links.length ? { reply_markup: { inline_keyboard: links.map((l) => [{ text: l.label, url: l.url }]) } } : {});
}

async function help(c) {
  if (await isAdmin(c)) return sendPrivately(c, MEMBER_HELP + "\n" + ADMIN_HELP);
  return autoDelete(c, await E.safe(reply(c, MEMBER_HELP)), 120);
}

async function rules(c) { return autoDelete(c, await E.safe(reply(c, c.app.settings.get("rules", ""))), 300); }

async function adminsText(app) {
  const lines = [];
  for (const u of (await app.refreshAdmins()).values()) {
    if (u.is_bot) continue;
    lines.push(`• ${esc(fullName(u))} — ${u.username ? "@" + esc(u.username) : "(no username)"}`);
  }
  return `👮 <b>Official admins of this group</b>\n${lines.join("\n")}\n\n⚠️ Anyone else using these names is a scammer. Admins NEVER DM first.`;
}

async function admins(c) { return autoDelete(c, await E.safe(reply(c, await adminsText(c.app))), 300); }

async function verify(c) {
  const { app, msg } = c;
  const list = await app.refreshAdmins();
  let tid = null, tname = null;
  if (msg.reply_to_message && msg.reply_to_message.from) { tid = msg.reply_to_message.from.id; tname = msg.reply_to_message.from.username || ""; }
  else if (c.args.length) { if (/^-?\d+$/.test(c.args[0])) tid = Number(c.args[0]); else tname = c.args[0].replace(/^@/, ""); }
  else return reply(c, "Usage: /verify @username (or reply to their message)");

  let real = null;
  for (const [id, u] of list) if ((tid && id === tid) || (tname && u.username && u.username.toLowerCase() === tname.toLowerCase())) { real = u; break; }
  let text;
  if (real && !real.is_bot) {
    text = `✅ <b>${esc(fullName(real))}</b> (@${esc(real.username || "")}) is an <b>official admin</b> of this group.`;
  } else {
    const probe = skeleton(tname || "");
    let lookalike = null;
    for (const u of list.values()) for (const cand of [u.username, u.first_name]) if (cand && probe && similarity(probe, skeleton(cand)) >= 0.75) lookalike = u;
    text = `🚨 ${tname ? "@" + esc(tname) : `<code>${tid}</code>`} is <b>NOT</b> an admin of this group.`;
    if (lookalike) text += `\nIt looks like a copy of the real admin @${esc(lookalike.username || lookalike.first_name)}.`;
    text += "\nAdmins NEVER DM first. Don't send money or codes — block and /report.";
  }
  return autoDelete(c, await E.safe(reply(c, text)), 180);
}

async function id(c) { return reply(c, `Chat ID: <code>${c.chat.id}</code>\nYour ID: <code>${c.user.id}</code>`); }

async function onInfoButton(app, q) {
  const what = q.data.split("|")[1];
  if (what === "rules") {
    const ok = await E.safe(app.api.sendMessage(q.from.id, app.settings.get("rules", "")));
    return E.safe(app.api.answer(q.id, ok ? "I've sent you the rules in a private message 📜" : "Type /rules in the group to read them 📜", !ok));
  }
  return E.safe(app.api.answer(q.id, "Type /verify @username to check if someone is a real admin. Admins never DM first!", true));
}

// ------------------------------------------------------------------ FR-14 pin rules
const pinrules = adminOnly(async (c) => {
  const s = c.app.settings;
  const m = await c.app.api.sendMessage(s.groupChatId, s.get("rules", ""));
  const ok = await E.safe(c.app.api.call("pinChatMessage", { chat_id: s.groupChatId, message_id: m.message_id, disable_notification: true }));
  return reply(c, ok ? "📌 Rules posted and pinned." : "Posted, but I couldn't pin — give the bot 'Pin messages' rights.");
});

// ------------------------------------------------------------------ FR-15 insights
function summaryText(app, days) {
  const [start, end] = period(app, days);
  const s = app.db.summary(start, end);
  const a = app.db.dauWauMau();
  const reasons = s.byReason.slice(0, 6).map(([r, n]) => `   • ${esc(r || "—")}: ${n}`).join("\n") || "   • none";
  const langs = app.db.chatLanguages(start, end);
  const total = langs.reduce((x, [, n]) => x + n, 0) || 1;
  const langTxt = langs.slice(0, 6).map(([l, n]) => `${LANG_NAMES[l] || l} ${Math.floor((n * 100) / total)}%`).join(", ") || "—";
  const src = app.db.joinSources(start, end).slice(0, 5).map((r) => `   • ${esc(r.label || r.source)} (${r.source}): ${r.c} joins, ${r.v} verified`).join("\n") || "   • —";
  const auto = s.autoActions, manual = s.manualActions;
  return `📊 <b>Safety & community report</b> — ${start} → ${end}\n\n` +
    `👥 <b>Activity</b>\n   DAU ${a.dau} · WAU ${a.wau} · MAU ${a.mau}\n   Messages: ${s.messages.toLocaleString()} from ${s.activeUsers.toLocaleString()} members\n   Chat languages: ${langTxt}\n\n` +
    `🚪 <b>Join gate</b>\n   Joins ${s.joins} · Verified ${s.verified} · Failed/removed ${s.gateFail} · Left ${s.leaves} · Raids ${s.raids}\n   Top join sources:\n${src}\n\n` +
    `🛡 <b>Enforcement</b>\n   Messages removed: ${s.deleted} (high-severity events: ${s.high})\n${reasons}\n` +
    `   Warnings ${s.warns} · Mutes ${s.mutes} · Kicks ${s.kicks} · Bans ${s.bans}\n` +
    `   Links held for review ${s.quarantined} · Impersonators flagged ${s.impersonation} · Member reports ${s.reports}\n` +
    `   Automated share of actions: ${auto + manual ? Math.floor((auto * 100) / (auto + manual)) : 0}% (${auto} auto / ${manual} by admins)`;
}

const stats = adminOnly((c) => {
  const days = /^\d+$/.test(c.args[0] || "") ? Math.min(Math.max(Number(c.args[0]), 1), 365) : 7;
  return sendPrivately(c, summaryText(c.app, days));
});

const dau = adminOnly((c) => {
  const series = c.app.db.dauSeries(14);
  const peak = Math.max(1, ...series.map(([, n]) => n));
  const rows = series.map(([d, n]) => `<code>${d.slice(5)} ${n ? "█".repeat(Math.max(1, Math.floor((n * 20) / peak))) : "·"} ${n}</code>`).join("\n");
  const a = c.app.db.dauWauMau();
  return sendPrivately(c, `📈 <b>Daily active members (14 days)</b>\n${rows}\n\nDAU ${a.dau} · WAU ${a.wau} · MAU ${a.mau} · stickiness (DAU/MAU) ${Math.floor((a.dau * 100) / (a.mau || 1))}%`);
});

const userstats = adminOnly((c) => {
  const { app } = c;
  const t = resolveTarget(c);
  if (t.id === null) return reply(c, "Reply to a member or give their ID / @username.");
  const p = app.db.memberProfile(t.id);
  if (!p) return reply(c, "I haven't seen that member yet.");
  const u = p.user;
  const langs = p.langs.slice(0, 4).map(([l, n]) => `${LANG_NAMES[l] || l} (${n})`).join(", ") || "—";
  const src = (u.join_source || (u.joined_at ? "unknown" : "before the bot")) + (u.join_label ? ` — ${esc(u.join_label)}` : "");
  let text = `👤 <b>${mention(t.id, u.first_name || t.name)}</b> ${u.username ? "@" + esc(u.username) : ""} (<code>${t.id}</code>)\n` +
    `Joined: ${esc((u.joined_at || "before the bot").slice(0, 16))} · via ${src}\n` +
    `Verified: ${u.verified ? "yes" : "no"} · Trusted: ${app.isTrusted(t.id) ? "yes" : "no"}\n` +
    `App language: ${esc(u.language_code || "—")} · Chats in: ${langs}\n` +
    `Messages: ${p.msgs.toLocaleString()} total on ${p.days} days · last 30 days: ${p.msgs30} on ${p.days30} days\n` +
    `Last seen: ${esc((u.last_seen || "—").slice(0, 16))} · Members they brought in: ${p.invited}\n` +
    `Active warnings: ${app.db.activeWarnings(t.id, app.settings.get("warnings.expire_days", 30)).length}\n`;
  if (p.history.length) text += "\n<b>Recent moderation</b>\n" + p.history.slice(0, 8).map((h) => `• ${h.at.slice(0, 16)} ${esc(h.action)} — ${esc(h.reason || "")}`).join("\n");
  return sendPrivately(c, text);
});

const history = adminOnly((c) => {
  const t = resolveTarget(c);
  if (t.id === null) return reply(c, "Reply to a member or give their ID / @username.");
  const rows = c.app.db.userHistory(t.id, 25);
  const lines = rows.length ? rows.map((r) => `• ${r.at.slice(0, 16)} <b>${esc(r.action)}</b> by ${esc(r.actor_name)} — ${esc(r.reason || "")}`) : ["No moderation history."];
  return sendPrivately(c, `🗂 <b>History for ${mention(t.id, t.name)}</b>\n${lines.join("\n")}`);
});

/** FR-12 export: /export [days] · /export members [days] · /export user <id> */
const exportCmd = adminOnly(async (c) => {
  const { app } = c;
  const s = app.settings;
  const args = c.args;
  const stamp = new Date().toISOString().slice(0, 10).replace(/-/g, "");
  let data, fname, cap;
  if (args[0] === "members") {
    const days = /^\d+$/.test(args[1] || "") ? Number(args[1]) : 30;
    const [start, end] = period(app, days);
    data = app.db.membersCsv(start, end); fname = `korrectbot_members_${days}d_${stamp}.csv`; cap = `👥 Member activity, last ${days} days`;
  } else if (args[0] === "user") {
    const t = resolveTarget({ ...c, args: args.slice(1) });
    if (t.id === null) return reply(c, "Usage: /export user <id|@username> (or reply)");
    data = app.db.auditCsv({ userId: t.id }); fname = `korrectbot_user_${t.id}_${stamp}.csv`; cap = `🗂 History ${t.id}`;
  } else {
    const days = /^\d+$/.test(args[0] || "") ? Number(args[0]) : null;
    data = app.db.auditCsv({ days }); fname = `korrectbot_audit_${days || "all"}d_${stamp}.csv`;
    cap = `🗂 Audit log (${days ? `last ${days} days` : "all time"})`;
  }
  const inGroup = c.chat.id === s.groupChatId;
  const targetChat = inGroup ? s.adminLogChatId || c.user.id : c.chat.id;
  await app.api.sendDocument(targetChat, fname, data, cap);
  if (inGroup) await E.safe(app.api.deleteMessage(c.chat.id, c.msg.message_id));
});

// ------------------------------------------------------------------ FR-9 manual raid control
const raid = configOnly(async (c) => {
  const { app } = c;
  const a = actorOf(c);
  const sub = (c.args[0] || "").toLowerCase();
  if (sub === "on") {
    const minutes = /^\d+$/.test(c.args[1] || "") ? Number(c.args[1]) : app.settings.get("raid.duration_minutes", 20);
    app.startRaid(minutes, true);
    app.db.memberEvent(null, "raid_start");
    app.db.audit("raid_mode_on", { actorId: a.id, actorName: a.name, severity: "high", reason: "manual" });
    return reply(c, "🌊 Raid mode ON (manual). Stricter join gate, welcomes paused. Use /raid off to end.");
  }
  if (sub === "off") {
    app.stopRaid();
    app.db.memberEvent(null, "raid_end");
    app.db.audit("raid_mode_off", { actorId: a.id, actorName: a.name });
    return reply(c, "✅ Raid mode OFF.");
  }
  return reply(c, `Raid mode is ${app.raidActive ? "ON" : "off"}. Usage: /raid on [minutes] | /raid off`);
});

const status = adminOnly(async (c) => {
  const { app } = c;
  const s = app.settings;
  let rights = {};
  try {
    const me = app.me || (await app.api.call("getMe"));
    const m = await app.api.call("getChatMember", { chat_id: s.groupChatId, user_id: me.id });
    rights = Object.fromEntries(["can_delete_messages", "can_restrict_members", "can_pin_messages", "can_invite_users"].map((k) => [k, Boolean(m[k])]));
  } catch { /* not in group yet */ }
  const rightsTxt = Object.entries(rights).map(([k, v]) => `${v ? "✅" : "❌"} ${k.replace("can_", "").replace(/_/g, " ")}`).join(" · ");
  const up = Math.floor((Date.now() - app.startedAt) / 1000);
  const text = `🛡 <b>KorrectBot</b> v${VERSION} (Node.js ${process.version})\n` +
    `Uptime: ${Math.floor(up / 3600)}h ${Math.floor((up % 3600) / 60)}m · mode: ${s.webhookUrl ? "webhook" : "polling"}\n` +
    `Bot rights: ${rightsTxt || "⚠️ not an admin in the group!"}\n` +
    `Raid mode: ${app.raidActive ? "ON" : "off"}\n` +
    `Phishing feed: ${app.feeds.domains.size.toLocaleString()} domains · refreshed ${esc(app.feeds.lastRefresh || "never")}\n` +
    `Photo check: ${photosAvailable() ? "on" : "off (jpeg-js not installed)"} · Safe Browsing: ${s.safeBrowsingKey ? "on" : "off"} · Dashboard: ${s.dashboardToken ? "on" : "off"}\n` +
    `Last keep-alive tick: ${esc(app.db.getKv("last_tick") || "never")}\n` +
    `Pending verifications: ${app.db.allCaptchas().length} · Open review items: ${app.db.openReviews().length}`;
  return sendPrivately(c, text);
});

const reload = configOnly(async (c) => {
  const { app } = c;
  try { app.settings.reload(); } catch (e) { return reply(c, `❌ config.js has an error, kept the old settings:\n<code>${esc(e.message)}</code>`); }
  app.rebuildLists();
  const a = actorOf(c);
  app.db.audit("config_reload", { actorId: a.id, actorName: a.name });
  return reply(c, "✅ Configuration reloaded.");
});

module.exports = {
  summaryText, onInfoButton, adminsText,
  commands: { start, help, rules, admins, verify, id, pinrules, stats, dau, userstats, history, export: exportCmd, raid, status, reload },
};
