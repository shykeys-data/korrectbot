"use strict";
const { redact } = require("./redact");
// Routes each Telegram update to the right handler.
const E = require("./enforce");
const guard = require("./handlers/guard");
const joingate = require("./handlers/joingate");
const moderation = require("./handlers/moderation");
const lists = require("./handlers/lists");
const review = require("./handlers/review");
const info = require("./handlers/info");
const { esc } = require("./util");

const COMMANDS = { ...moderation.commands, ...lists.commands, ...review.commands, ...info.commands };

const MEMBER_COMMANDS = [
  ["rules", "Community rules"], ["admins", "See the real admin team"], ["verify", "Check if someone is a real admin"],
  ["report", "Reply to a message to report it"], ["help", "What this bot does"],
];
const ADMIN_COMMANDS = [...MEMBER_COMMANDS,
  ["warn", "Warn a member"], ["mute", "Mute (e.g. /mute 2h)"], ["unmute", "Unmute"], ["kick", "Remove a member"],
  ["ban", "Ban a member"], ["unban", "Unban"], ["reviews", "Open review queue"], ["stats", "Safety & activity report"],
  ["dau", "Daily active members"], ["userstats", "Member profile & activity"], ["history", "Member moderation history"],
  ["export", "Export audit log / members CSV"], ["lists", "Allow/block lists"], ["raid", "Raid mode on/off"], ["status", "Bot health"],
];

async function handleUpdate(app, update) {
  try {
    if (update.chat_member) return await joingate.onMemberUpdate(app, update.chat_member);

    if (update.callback_query) {
      const q = update.callback_query;
      const data = q.data || "";
      if (data.startsWith("cap|")) return await joingate.onCaptcha(app, q);
      if (data.startsWith("act|")) return await review.onAction(app, q);
      if (data.startsWith("info|")) return await info.onInfoButton(app, q);
      return E.safe(app.api.answer(q.id));
    }

    const msg = update.message || update.edited_message;
    if (!msg) return;
    const edited = !update.message;
    const s = app.settings;

    if (msg.chat.id === s.groupChatId) {
      if (msg.new_chat_members || msg.left_chat_member) {
        if (s.get("join_gate.delete_service_messages", true)) await E.safe(app.api.deleteMessage(msg.chat.id, msg.message_id));
        return;
      }
      if (!edited) guard.track(app, msg);
      if (await guard.guard(app, msg, edited)) return;
    }
    if (edited) return;

    const text = msg.text || "";
    if (text.startsWith("/")) {
      const [head, ...args] = text.trim().split(/\s+/);
      const [rawCmd, target] = head.slice(1).split("@");
      if (target && app.me && target.toLowerCase() !== String(app.me.username).toLowerCase()) return;
      const fn = COMMANDS[rawCmd.toLowerCase()];
      if (fn) await fn({ app, msg, chat: msg.chat, user: msg.from, args });
      return;
    }
    if (msg.chat.type === "private" && msg.forward_origin) return await moderation.forwardedDmReport(app, msg);
  } catch (e) {
    app.log.error?.("update failed:", e);
    if (app.settings.adminLogChatId && Date.now() - app.lastErrorAlert > 300000) {
      app.lastErrorAlert = Date.now();
      await E.safe(app.api.sendMessage(app.settings.adminLogChatId, `🐞 <b>Bot error</b>\n<pre>${esc(redact(e, [app.settings.token, app.settings.dashboardToken, app.settings.webhookSecret]).slice(-1500))}</pre>`));
    }
  }
}

async function registerCommands(app) {
  const toCmd = (list) => list.map(([command, description]) => ({ command, description }));
  await E.safe(app.api.call("setMyCommands", { commands: toCmd(MEMBER_COMMANDS), scope: { type: "default" } }));
  await E.safe(app.api.call("setMyCommands", { commands: toCmd(ADMIN_COMMANDS), scope: { type: "all_chat_administrators" } }));
}

module.exports = { handleUpdate, registerCommands, COMMANDS };
