"use strict";
// FR-10 allowlist / blacklist management for domains, words and users.
const E = require("../enforce");
const { parseUrl } = require("../safety/text");
const { esc, mention } = require("../util");
const { configOnly, reply, resolveTarget, actorOf } = require("./common");

const KINDS = {
  allow_domain: "✅ Allowed domains (added by admins)",
  block_domain: "🚫 Blacklisted domains (added by admins)",
  word: "🤐 Banned words / regex (added by admins)",
  trusted_user: "🤝 Trusted members (skip filters)",
  blacklisted_user: "⛔ Blacklisted members (auto-ban)",
};

function normDomain(raw, keepPath) {
  const [host, path] = parseUrl(String(raw || "").trim());
  if (!host || !host.includes(".")) return null;
  const p = path.replace(/^\/+|\/+$/g, "");
  return keepPath && p ? `${host}/${p}` : host;
}

async function change(c, kind, value, add, usage) {
  if (!value) return reply(c, `Usage: ${usage}`);
  const { app } = c;
  const a = actorOf(c);
  const changed = add ? app.db.listAdd(kind, value, a.id) : app.db.listRemove(kind, value);
  if (!changed) return reply(c, `<code>${esc(value)}</code> was ${add ? "already" : "not"} in that list.`);
  app.db.audit(add ? "list_add" : "list_remove", { actorId: a.id, actorName: a.name, reason: kind, detail: value });
  app.rebuildLists();
  return reply(c, `${add ? "➕ Added" : "➖ Removed"} <code>${esc(value)}</code> ${add ? "to" : "from"} ${KINDS[kind].split("(")[0].trim()}.`);
}

const domainCmd = (kind, add, keepPath, usage) => configOnly((c) => change(c, kind, normDomain(c.args[0], keepPath), add, usage));
const wordCmd = (add) => configOnly((c) => change(c, "word", c.args.join(" ").trim().toLowerCase() || null, add, `/${add ? "" : "un"}blockword <word or re:regex>`));

function userCmd(kind, add) {
  return configOnly(async (c) => {
    const { app } = c;
    const t = resolveTarget(c);
    if (t.id === null) return reply(c, "Reply to the member's message or give their user ID / @username.");
    await change(c, kind, String(t.id), add, "reply to a member");
    if (kind === "trusted_user" && add) {
      app.db.setVerified(t.id, true);
      await E.unmute(app, t.id, t.name || String(t.id), "trusted by admin", { actor: actorOf(c), audit: false });
    }
    if (kind === "blacklisted_user" && add) {
      await E.ban(app, t.id, t.name || String(t.id), "blacklisted", { actor: actorOf(c) });
      await reply(c, `⛔ ${mention(t.id, t.name)} banned and will be auto-banned if that account ever rejoins.`);
    }
  });
}

const lists = configOnly(async (c) => {
  const { app } = c;
  const s = app.settings;
  const parts = [
    "<b>From config.js</b>",
    "✅ Allowlist: " + s.get("links_policy.allowlist", []).map((d) => `<code>${esc(d)}</code>`).join(", "),
    `📣 Promo domains: ${s.get("links_policy.promo_domains", []).length}`,
    `🎣 Scam phrases: ${s.get("content.scam_phrases", []).length}`,
    `🛰 Phishing feeds: ${app.feeds.domains.size.toLocaleString()} domains (refreshed ${esc(app.feeds.lastRefresh || "never")})`,
    "", "<b>Added with commands</b>",
  ];
  for (const [kind, title] of Object.entries(KINDS)) {
    const vals = app.db.listValues(kind);
    const shown = vals.slice(0, 40).map((v) => `<code>${esc(v)}</code>`).join(", ") || "—";
    parts.push(`${title}: ${shown}${vals.length > 40 ? ` … +${vals.length - 40} more` : ""}`);
  }
  return reply(c, parts.join("\n"));
});

module.exports = {
  commands: {
    allowdomain: domainCmd("allow_domain", true, true, "/allowdomain docs.example.com"),
    unallowdomain: domainCmd("allow_domain", false, true, "/unallowdomain docs.example.com"),
    blockdomain: domainCmd("block_domain", true, false, "/blockdomain fake-claim.top"),
    unblockdomain: domainCmd("block_domain", false, false, "/unblockdomain fake-claim.top"),
    blockword: wordCmd(true), unblockword: wordCmd(false),
    trust: userCmd("trusted_user", true), untrust: userCmd("trusted_user", false),
    blacklist: userCmd("blacklisted_user", true), unblacklist: userCmd("blacklisted_user", false),
    lists,
  },
};
