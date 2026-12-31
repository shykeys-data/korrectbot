"use strict";
// Helpers shared by command handlers. A command context `c` is {app, msg, chat, user, args}.
const E = require("../enforce");
const { fullName } = require("../util");

const isPrivate = (c) => c.chat.type === "private";

async function isAdmin(c) {
  const { app, msg, chat, user } = c;
  // anonymous admins post "as the group"
  if (msg.sender_chat && msg.sender_chat.id === chat.id && chat.id === app.settings.groupChatId) return true;
  return Boolean(user) && (await app.isGroupAdmin(user.id));
}

async function canConfigure(c) {
  return Boolean(c.user) && c.app.canConfigure(c.user.id, await isAdmin(c));
}

function reply(c, text, extra = {}) {
  return c.app.api.sendMessage(c.chat.id, text, extra);
}

async function tidy(c) {
  if (!isPrivate(c)) await E.safe(c.app.api.deleteMessage(c.chat.id, c.msg.message_id));
}

async function deny(c) {
  if (isPrivate(c)) await E.safe(reply(c, "⛔ You don't have permission to use this command."));
  else await tidy(c);
}

/** wraps a handler: only admins (FR-7) */
const adminOnly = (fn) => async (c) => ((await isAdmin(c)) ? fn(c) : deny(c));
/** wraps a handler: only config admins (lists, raid, reload) */
const configOnly = (fn) => async (c) => ((await canConfigure(c)) ? fn(c) : deny(c));

/** reply-to message, numeric ID, @username the bot has seen, or a text mention → {id, name, rest} */
function resolveTarget(c) {
  const { app, msg } = c;
  const args = [...c.args];
  const r = msg.reply_to_message;
  if (r && r.from && !(r.sender_chat && r.sender_chat.id === r.chat.id) && !r.from.is_bot) {
    return { id: r.from.id, name: fullName(r.from), rest: args };
  }
  if (args.length) {
    const tok = args[0];
    if (/^-?\d+$/.test(tok)) {
      const row = app.db.getUser(Number(tok));
      return { id: Number(tok), name: row ? row.first_name : tok, rest: args.slice(1) };
    }
    if (tok.startsWith("@")) {
      const row = app.db.findUsername(tok);
      if (row) return { id: row.user_id, name: row.first_name || tok, rest: args.slice(1) };
    }
    for (const e of msg.entities || []) if (e.type === "text_mention" && e.user) return { id: e.user.id, name: fullName(e.user), rest: args.slice(1) };
  }
  return { id: null, name: null, rest: args };
}

/** admin outputs typed in the public group go to the admin's DM (fallback: admin chat) to keep the group clean */
async function sendPrivately(c, text, extra = {}) {
  const s = c.app.settings;
  if (isPrivate(c) || c.chat.id !== s.groupChatId) return reply(c, text, extra);
  await tidy(c);
  for (const target of [c.user && c.user.id, s.adminLogChatId]) {
    if (!target) continue;
    const m = await E.safe(c.app.api.sendMessage(target, text, extra));
    if (m) return m;
  }
  return null;
}

const actorOf = (c) => ({ id: c.user ? c.user.id : 0, name: c.user ? fullName(c.user) : "admin" });

module.exports = { isPrivate, isAdmin, canConfigure, reply, tidy, deny, adminOnly, configOnly, resolveTarget, sendPrivately, actorOf };
