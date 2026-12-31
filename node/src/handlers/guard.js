"use strict";
// The message pipeline: every group message (and every edit) is checked here before anything else.
// FR-2 links · FR-3 impersonation on name change · FR-4 spam/flood · FR-5 content · FR-8 probation · FR-10 lists
// plus activity & language stats for the dashboard (FR-15).
const E = require("../enforce");
const { detect } = require("../safety/lang");
const { RANK, HIGH, MEDIUM, safeBrowsingFlags } = require("../safety/links");
const { countEmojis, extractUrls, nameSignature, phraseHit, wordHit } = require("../safety/text");
const { esc, excerpt, fullName, userLabel } = require("../util");
const { checkImpersonation } = require("./joingate");

const MEDIA = ["photo", "video", "document", "animation", "audio", "voice", "video_note", "contact", "location", "venue", "poll", "story"];

/** stats: runs first for every new group message, never blocks */
function track(app, msg) {
  const u = msg.from;
  if (!u || u.is_bot) return;
  app.db.upsertUser(u.id, u.username, u.first_name, u.last_name, u.language_code);
  app.db.countMessage(u.id, detect(msg.text || msg.caption || ""));
}

function collectUrls(msg) {
  const urls = [];
  for (const [ents, text] of [[msg.entities, msg.text], [msg.caption_entities, msg.caption]]) {
    if (!text) continue;
    for (const e of ents || []) {
      if (e.type === "text_link" && e.url) urls.push(e.url);                 // hidden link behind text
      else if (e.type === "url") urls.push(text.substr(e.offset, e.length));
    }
    urls.push(...extractUrls(text));                                        // catches "example[.]com" obfuscation
  }
  const kb = msg.reply_markup && msg.reply_markup.inline_keyboard;
  if (kb) for (const row of kb) for (const b of row) if (b.url) urls.push(b.url); // URL buttons on forwarded bot posts
  const seen = new Set(), out = [];
  for (const u of urls) {
    const key = u.toLowerCase().split("://").pop().replace(/^www\./, "").replace(/\/+$/, "");
    if (!seen.has(key)) { seen.add(key); out.push(u); }
  }
  return out.slice(0, 20);
}

/** returns true when the message was actioned (stop further processing) */
async function guard(app, msg, edited) {
  const s = app.settings;
  if (!msg || msg.chat.id !== s.groupChatId) return false;

  // posted "as a channel" (not the group itself / linked channel auto-forward)
  if (msg.sender_chat && msg.sender_chat.id !== msg.chat.id && !msg.is_automatic_forward) {
    if (!s.get("flood.block_channel_forwards", true)) return false;
    await E.del(app, msg, "posting as a channel", { severity: "medium", audit: false });
    app.db.audit("delete", { severity: "medium", targetId: msg.sender_chat.id, targetName: msg.sender_chat.title, reason: "posting as a channel", detail: excerpt(msg) });
    return true;
  }
  const user = msg.from;
  if (!user || user.is_bot || msg.is_automatic_forward) return false;
  if ((await app.isGroupAdmin(user.id)) || app.isTrusted(user.id)) return false;
  const name = fullName(user);

  if (app.isBlacklisted(user.id)) {
    await E.del(app, msg, "blacklisted user", { severity: "high" });
    await E.ban(app, user.id, name, "blacklisted user", { severity: "high" });
    return true;
  }

  // FR-3 re-check identity when the name/username changed since the last check
  const row = app.db.getUser(user.id);
  const sig = nameSignature(user.first_name, user.last_name, user.username);
  if (!row || row.name_sig !== sig) {
    const changed = Boolean(row && row.name_sig);
    if (await checkImpersonation(app, user, { withPhoto: changed, msg, trigger: changed ? "name changed" : "first message" })) return true;
  }

  const probation = s.get("probation.enabled", true) &&
    app.db.inProbation(user.id, s.get("probation.hours", 24), s.get("probation.messages", 10), s.get("probation.end_when", "both"));
  const text = msg.text || msg.caption || "";

  // ---------------------------------------------------------------- FR-4 rate limit
  if (!edited && app.flood.hitRate(user.id, s.get("flood.messages", 7), s.get("flood.seconds", 10))) {
    await E.del(app, msg, "flooding", { severity: "medium" });
    const outcome = await E.spamEscalate(app, user.id, name, "flooding");
    await E.notice(app, user.id, name, `slow down please — ${outcome}.`);
    return true;
  }

  // ---------------------------------------------------------------- FR-2 / FR-5 links
  const urls = collectUrls(msg);
  if (urls.length) {
    const verdicts = urls.map((u) => app.links.check(u));
    const unknown = verdicts.filter((v) => v.kind === "unknown").map((v) => v.url);
    if (unknown.length && s.safeBrowsingKey) {
      const flagged = await safeBrowsingFlags(s.safeBrowsingKey, unknown);
      for (const v of verdicts) if (flagged.has(v.url)) Object.assign(v, { kind: "unsafe", severity: HIGH, reason: "flagged by Google Safe Browsing" });
    }
    const worst = verdicts.reduce((a, b) => (RANK[b.kind] > RANK[a.kind] ? b : a));
    if (worst.kind !== "allow" && (await handleLink(app, msg, user, name, worst, probation))) return true;
  }

  if (text) {
    // -------------------------------------------------------------- FR-5 scam phrases
    const hit = phraseHit(text, s.get("content.scam_phrases", []));
    if (hit) {
      await E.del(app, msg, `scam phrase: ${hit}`, { severity: "medium" });
      let outcome = "";
      if (probation) outcome = await E.warn(app, user.id, name, `scam-style message ('${hit}')`, { severity: "medium", announce: false });
      const rid = app.db.addReview("alert", { targetId: user.id, targetName: name, excerpt: text });
      const sent = await E.alert(app, "medium",
        `🎣 <b>Scam-style message removed</b>\nUser: ${userLabel(user)}${probation ? " (new member)" : ""}\nMatched: <code>${esc(hit)}</code>\n` +
        `Message: <i>${esc(text.slice(0, 300))}</i>${outcome ? "\nOutcome: " + esc(outcome) : ""}`,
        E.actionButtons(user.id, rid, ["warn", "mute24", "ban", "dismiss"]));
      if (sent) app.db.setReviewAdminMsg(rid, sent.message_id);
      await E.notice(app, user.id, name, "your message was removed for safety. 🛡 Remember: admins NEVER DM first.");
      return true;
    }
    // -------------------------------------------------------------- FR-5 banned words / regex
    const bad = wordHit(text, app.bannedWords());
    if (bad) {
      await E.del(app, msg, "banned word");
      if (s.get("content.banned_words_action", "delete") === "warn") await E.warn(app, user.id, name, "inappropriate language");
      else await E.notice(app, user.id, name, "please keep it respectful — message removed.");
      return true;
    }
  }

  if (edited) return false; // edits are re-checked for links/scams/words only (trick: post clean, edit a link in)

  // ---------------------------------------------------------------- FR-4 mass mentions
  const ents = [...(msg.entities || []), ...(msg.caption_entities || [])];
  const mentions = ents.filter((e) => e.type === "mention" || e.type === "text_mention").length;
  if (mentions > s.get("flood.max_mentions", 5)) {
    await E.del(app, msg, `mass mention (${mentions})`, { severity: "medium" });
    const outcome = await E.spamEscalate(app, user.id, name, "mass-tagging");
    await E.notice(app, user.id, name, `mass-tagging isn't allowed — ${outcome}.`);
    return true;
  }
  // ---------------------------------------------------------------- FR-4 emoji flood
  if (text && countEmojis(text) > s.get("flood.max_emojis", 15)) {
    await E.del(app, msg, "emoji flood");
    await E.notice(app, user.id, name, "too many emojis in one message — please tone it down 🙂");
    return true;
  }
  // ---------------------------------------------------------------- FR-4 sticker / GIF flood
  if ((msg.sticker || msg.animation) && app.flood.hitSticker(user.id, s.get("flood.sticker_limit", 4), s.get("flood.sticker_seconds", 30))) {
    await E.del(app, msg, "sticker/GIF flood");
    const outcome = await E.spamEscalate(app, user.id, name, "sticker flood");
    await E.notice(app, user.id, name, `sticker flood — ${outcome}.`);
    return true;
  }
  // ---------------------------------------------------------------- forwards
  const origin = msg.forward_origin;
  if (origin) {
    const fromChannel = origin.type === "channel";
    const own = fromChannel && ((origin.chat && origin.chat.username) || "").toLowerCase() === String(s.get("group.news_channel", "")).toLowerCase();
    if ((fromChannel && !own && s.get("flood.block_channel_forwards", true)) || (probation && s.get("probation.block_forwards", true) && !own)) {
      await E.del(app, msg, "forwarded content" + (probation ? " (probation)" : ""));
      await E.notice(app, user.id, name, "forwards from other channels aren't allowed here.");
      return true;
    }
  }
  // ---------------------------------------------------------------- FR-8 probation media
  if (probation && s.get("probation.block_media", true) && MEDIA.some((k) => msg[k])) {
    await E.del(app, msg, "media during probation");
    await E.notice(app, user.id, name, `new members can share media after their first ${s.get("probation.hours", 24)}h. Text is fine! 🙂`);
    return true;
  }
  // ---------------------------------------------------------------- FR-4 repeated messages
  if (text.trim().length >= 2) {
    if (app.flood.hitRepeat(user.id, text, s.get("flood.repeat_count", 3), s.get("flood.repeat_seconds", 120))) {
      await E.del(app, msg, "repeated message");
      const outcome = await E.spamEscalate(app, user.id, name, "repeating the same message");
      await E.notice(app, user.id, name, `please don't repeat messages — ${outcome}.`);
      return true;
    }
    if (text.length >= s.get("flood.cross_user_min_length", 15)) {
      const group = app.flood.hitCrossUser(user.id, text, s.get("flood.cross_user_repeat", 3), s.get("flood.cross_user_seconds", 300), undefined, msg.message_id);
      if (group.size) { await coordinatedSpam(app, text, group); return true; }
    }
  }
  app.db.bumpMsgCount(user.id); // passed every check
  return false;
}

async function handleLink(app, msg, user, name, v, probation) {
  const s = app.settings;
  const text = msg.text || msg.caption || "";
  if (v.severity === HIGH) {
    await E.del(app, msg, v.reason, { severity: "high" });
    let outcome;
    if (probation) {
      await E.ban(app, user.id, name, `phishing link from new account: ${v.host}`, { severity: "high" });
      outcome = "banned (new account posting a phishing link)";
    } else {
      outcome = await E.warn(app, user.id, name, "dangerous link", { severity: "high", announce: false });
    }
    const rid = app.db.addReview("alert", { targetId: user.id, targetName: name, excerpt: text, domain: v.host });
    const sent = await E.alert(app, "high",
      `🪝 <b>Dangerous link removed</b> — ${esc(v.reason)}\nUser: ${userLabel(user)}\nLink: <code>${esc(v.url.slice(0, 200))}</code>\nOutcome: ${esc(outcome)}`,
      E.actionButtons(user.id, rid, ["ban", "kick", "blockdom", "dismiss"]));
    if (sent) app.db.setReviewAdminMsg(rid, sent.message_id);
    await E.notice(app, user.id, name, "that link was removed — it is NOT one of our official links. 🛡 Only use the links in /rules.");
    return true;
  }
  if (v.severity === MEDIUM) {
    await E.del(app, msg, v.reason, { severity: "medium" });
    await E.warn(app, user.id, name, v.reason, { severity: "medium", announce: false });
    await E.notice(app, user.id, name, "promotions, referral codes and invite links aren't allowed here (warning added).");
    return true;
  }
  // unknown link
  const policy = probation ? s.get("links_policy.unknown_links_probation", "quarantine") : s.get("links_policy.unknown_links_established", "allow");
  if (policy === "allow") return false;
  await E.del(app, msg, "unknown link", { audit: false });
  if (policy === "quarantine") {
    app.db.audit("quarantine", { targetId: user.id, targetName: name, reason: `unknown link: ${v.host}`, detail: text });
    const rid = app.db.addReview("quarantine", { targetId: user.id, targetName: name, excerpt: text, domain: v.host });
    const sent = await E.alert(app, "low",
      `🔍 <b>Link held for review</b>${probation ? " (new member)" : ""}\nUser: ${userLabel(user)}\nDomain: <code>${esc(v.host)}</code>\nMessage: <i>${esc(text.slice(0, 300))}</i>`,
      E.actionButtons(user.id, rid, ["allowdom", "blockdom", "ban", "dismiss"]));
    if (sent) app.db.setReviewAdminMsg(rid, sent.message_id);
    await E.notice(app, user.id, name, "new members can't post links yet — your link was sent to the admins for review.");
  } else {
    app.db.audit("delete", { targetId: user.id, targetName: name, reason: "unknown link (probation)", detail: text });
    await E.notice(app, user.id, name, "new members can't post links yet.");
  }
  return true;
}

async function coordinatedSpam(app, text, users) {
  const gid = app.settings.groupChatId;
  const ids = app.flood.takeMessageIds(text);
  const names = [];
  for (const uid of users) {
    if ((await app.isGroupAdmin(uid)) || app.isTrusted(uid)) continue;
    for (const mid of ids.get(uid) || []) await E.safe(app.api.deleteMessage(gid, mid));
    const row = app.db.getUser(uid);
    const nm = (row && row.first_name) || String(uid);
    names.push(`${esc(nm)} (<code>${uid}</code>)`);
    app.db.audit("delete", { severity: "high", targetId: uid, targetName: nm, reason: "coordinated spam", detail: text });
    await E.spamEscalate(app, uid, nm, "coordinated spam");
  }
  await E.alert(app, "high", `🧟 <b>Coordinated spam</b> — the same message from ${users.size} accounts was removed and the accounts muted.\n` +
    `Accounts: ${names.join(", ")}\nText: <i>${esc(text.slice(0, 300))}</i>`);
}

module.exports = { track, guard, collectUrls };
