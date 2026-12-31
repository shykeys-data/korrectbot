"use strict";
// Minimal Telegram Bot API client (no dependencies). Retries on flood limits (429) and network errors.
const { sleep } = require("./util");

class TgError extends Error {
  constructor(description, code) {
    super(description);
    this.code = code;
  }
}

class TelegramApi {
  constructor(token, base = "https://api.telegram.org", log = console) {
    this.token = token;
    this.base = base;
    this.log = log;
  }

  async call(method, params = {}, { retries = 3 } = {}) {
    const url = `${this.base}/bot${this.token}/${method}`;
    let body, headers;
    const file = Object.entries(params).find(([, v]) => v && typeof v === "object" && v.__file);
    if (file) {
      body = new FormData();
      for (const [k, v] of Object.entries(params)) {
        if (v === undefined || v === null) continue;
        if (v && v.__file) body.append(k, new Blob([v.data], { type: v.contentType || "text/csv" }), v.filename);
        else body.append(k, typeof v === "object" ? JSON.stringify(v) : String(v));
      }
    } else {
      headers = { "content-type": "application/json" };
      body = JSON.stringify(params, (k, v) => (v === undefined ? undefined : v));
    }
    for (let attempt = 0; ; attempt++) {
      let res, data;
      try {
        res = await fetch(url, { method: "POST", headers, body, signal: AbortSignal.timeout(method === "getUpdates" ? 70000 : 30000) });
        data = await res.json();
      } catch (err) {
        if (attempt < retries) { await sleep(1000 * (attempt + 1)); continue; }
        throw new TgError(`network error calling ${method}: ${err.message}`, 0);
      }
      if (data.ok) return data.result;
      if (data.error_code === 429 && attempt < retries) {
        await sleep(((data.parameters && data.parameters.retry_after) || 1) * 1000 + 250);
        continue;
      }
      throw new TgError(data.description || `Telegram error in ${method}`, data.error_code);
    }
  }

  // --- convenience wrappers -------------------------------------------------
  sendMessage(chatId, text, extra = {}) {
    return this.call("sendMessage", { chat_id: chatId, text, parse_mode: "HTML", link_preview_options: { is_disabled: true }, ...extra });
  }
  deleteMessage(chatId, messageId) { return this.call("deleteMessage", { chat_id: chatId, message_id: messageId }); }
  restrict(chatId, userId, permissions, untilDate) {
    return this.call("restrictChatMember", { chat_id: chatId, user_id: userId, permissions, until_date: untilDate || undefined });
  }
  ban(chatId, userId, extra = {}) { return this.call("banChatMember", { chat_id: chatId, user_id: userId, ...extra }); }
  unban(chatId, userId) { return this.call("unbanChatMember", { chat_id: chatId, user_id: userId, only_if_banned: true }); }
  getChat(chatId) { return this.call("getChat", { chat_id: chatId }); }
  getAdmins(chatId) { return this.call("getChatAdministrators", { chat_id: chatId }); }
  answer(id, text, alert = false) { return this.call("answerCallbackQuery", { callback_query_id: id, text, show_alert: alert }); }
  editText(chatId, messageId, text) {
    return this.call("editMessageText", { chat_id: chatId, message_id: messageId, text, parse_mode: "HTML", link_preview_options: { is_disabled: true } });
  }
  sendDocument(chatId, filename, data, caption) {
    return this.call("sendDocument", { chat_id: chatId, caption, document: { __file: true, filename, data } });
  }
  async downloadFile(fileId) {
    const f = await this.call("getFile", { file_id: fileId });
    const res = await fetch(`${this.base}/file/bot${this.token}/${f.file_path}`, { signal: AbortSignal.timeout(15000) });
    if (!res.ok) throw new TgError(`download failed: ${res.status}`, res.status);
    return Buffer.from(await res.arrayBuffer());
  }
}

const NO_PERMS = {
  can_send_messages: false, can_send_audios: false, can_send_documents: false, can_send_photos: false,
  can_send_videos: false, can_send_video_notes: false, can_send_voice_notes: false, can_send_polls: false,
  can_send_other_messages: false, can_add_web_page_previews: false, can_change_info: false,
  can_invite_users: false, can_pin_messages: false, can_manage_topics: false,
};
const ALL_PERMS = Object.fromEntries(Object.keys(NO_PERMS).map((k) => [k, !["can_change_info", "can_pin_messages", "can_manage_topics"].includes(k)]));

module.exports = { TelegramApi, TgError, NO_PERMS, ALL_PERMS };
