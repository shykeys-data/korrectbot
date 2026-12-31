"use strict";
// Keeps the bot token (and other secrets) out of logs and admin error alerts.
// Request URLs contain /bot<TOKEN>/, and some network errors echo them back.

// Telegram bot tokens look like 123456789:AA...  (numeric id, colon, 30+ url-safe chars)
const TOKEN_RE = /(?<!\d)\d{5,}:[A-Za-z0-9_-]{30,}/g;

/**
 * Replace known secrets and anything shaped like a bot token with a placeholder.
 * @param {unknown} value
 * @param {string[]} secrets
 * @returns {string}
 */
function redact(value, secrets = []) {
  let text = value instanceof Error ? (value.stack || value.message) : typeof value === "string" ? value : safeJson(value);
  for (const s of secrets) if (s && s.length >= 6) text = text.split(s).join("[REDACTED]");
  return text.replace(TOKEN_RE, "[REDACTED_TOKEN]");
}

function safeJson(v) {
  try { return typeof v === "object" && v !== null ? JSON.stringify(v) : String(v); } catch { return String(v); }
}

module.exports = { redact, TOKEN_RE };
