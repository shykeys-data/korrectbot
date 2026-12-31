"use strict";
// Small shared helpers: HTML escaping, mentions, durations, local dates.

const esc = (s) => String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

const fullName = (u) => (u ? [u.first_name, u.last_name].filter(Boolean).join(" ") || String(u.id) : "unknown");

function mention(id, name) {
  if (!id) return esc(name || "unknown");
  return `<a href="tg://user?id=${id}">${esc(name || id)}</a>`;
}

function userLabel(u) {
  if (!u) return "unknown";
  const uname = u.username ? `@${u.username}, ` : "";
  return `${mention(u.id, fullName(u))} (${esc(uname)}<code>${u.id}</code>)`;
}

const UNITS = { s: 1, m: 60, h: 3600, d: 86400, w: 604800 };
/** "10m" → 600 (seconds) or null */
function parseDuration(text) {
  const m = /^(\d+)\s*([smhdw])$/i.exec(String(text || "").trim());
  return m ? Number(m[1]) * UNITS[m[2].toLowerCase()] : null;
}

function humanTd(secs) {
  if (secs === null || secs === undefined) return "permanently";
  for (const [unit, size] of [["week", 604800], ["day", 86400], ["hour", 3600], ["minute", 60]]) {
    if (secs >= size && secs % size === 0) {
      const n = secs / size;
      return `${n} ${unit}${n !== 1 ? "s" : ""}`;
    }
  }
  return `${Math.max(Math.floor(secs / 60), 1)} minutes`;
}

const nowSec = () => Math.floor(Date.now() / 1000);
const isoNow = (d = new Date()) => d.toISOString().slice(0, 19) + "Z";

/** YYYY-MM-DD in the given IANA time zone */
function localDay(tz, d = new Date()) {
  return new Intl.DateTimeFormat("en-CA", { timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit" }).format(d);
}

/** "HH:MM" in the given time zone */
function localHM(tz, d = new Date()) {
  const parts = new Intl.DateTimeFormat("en-GB", { timeZone: tz, hour: "2-digit", minute: "2-digit", hour12: false }).formatToParts(d);
  const h = parts.find((p) => p.type === "hour").value.replace("24", "00");
  const m = parts.find((p) => p.type === "minute").value;
  return `${h}:${m}`;
}

function addDays(day, n) {
  const d = new Date(day + "T12:00:00Z");
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
}

function excerpt(msg, limit = 300) {
  if (!msg) return "";
  let text = msg.text || msg.caption || "";
  if (!text) {
    for (const k of ["sticker", "photo", "video", "animation", "document", "voice", "audio", "video_note"]) {
      if (msg[k]) { text = `[${k}]`; break; }
    }
  }
  return text.slice(0, limit);
}

function messageLink(chat, messageId) {
  if (chat && chat.username) return `https://t.me/${chat.username}/${messageId}`;
  return `https://t.me/c/${String(chat.id).replace(/^-100/, "")}/${messageId}`;
}

const sleep = (ms) => new Promise((r) => { setTimeout(r, ms); });

module.exports = { esc, fullName, mention, userLabel, parseDuration, humanTd, nowSec, isoNow, localDay, localHM, addDays, excerpt, messageLink, sleep };
