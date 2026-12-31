"use strict";
// One-tap admin actions on alerts, reports, held links and impersonation flags (FR-11, FR-13).
const E = require("../enforce");
const { esc, fullName } = require("../util");
const { adminOnly, reply } = require("./common");

const RESULT = {
  del: "message deleted", warn: "warned", mute24: "muted 24h", unmute: "unmuted", kick: "kicked", ban: "banned",
  trust: "marked trusted & unmuted", dismiss: "dismissed", allowdom: "domain allowlisted", blockdom: "domain blacklisted",
};

async function onAction(app, q) {
  const presser = q.from;
  if (!(await app.isGroupAdmin(presser.id))) return E.safe(app.api.answer(q.id, "Admins only.", true));
  const [, action, uidS, ridS] = q.data.split("|");
  const uid = Number(uidS), rid = Number(ridS);
  const actor = { id: presser.id, name: fullName(presser) };
  const review = rid ? app.db.getReview(rid) : null;
  if (review && review.status !== "open" && action !== "del") return E.safe(app.api.answer(q.id, `Already handled: ${review.resolution}`, true));
  const urow = app.db.getUser(uid);
  const name = (review && review.target_name) || (urow && urow.first_name) || String(uid);
  const reason = rid ? `admin review #${rid}` : "admin review";
  const gid = app.settings.groupChatId;
  let ok = true;

  if (uid && ["warn", "mute24", "kick", "ban"].includes(action) && (await app.isGroupAdmin(uid))) return E.safe(app.api.answer(q.id, "That user is an admin.", true));

  switch (action) {
    case "del": {
      if (review && review.chat_msg_id) {
        ok = Boolean(await E.safe(app.api.deleteMessage(gid, review.chat_msg_id)));
        if (ok) app.db.audit("delete", { actorId: actor.id, actorName: actor.name, targetId: uid, targetName: name, reason, detail: review.excerpt || "" });
      }
      return E.safe(app.api.answer(q.id, ok ? "Deleted ✅" : "Already gone")); // keep buttons so the admin can also warn/ban
    }
    case "warn": await E.warn(app, uid, name, reason, { actor }); break;
    case "mute24": ok = await E.mute(app, uid, name, 86400, reason, { actor }); break;
    case "unmute": ok = await E.unmute(app, uid, name, reason, { actor }); break;
    case "kick": ok = await E.kick(app, uid, name, reason, { actor }); break;
    case "ban": ok = await E.ban(app, uid, name, reason, { actor }); break;
    case "trust":
      app.db.listAdd("trusted_user", String(uid), presser.id);
      app.db.setVerified(uid, true);
      app.db.audit("trust", { actorId: actor.id, actorName: actor.name, targetId: uid, targetName: name, reason });
      ok = await E.unmute(app, uid, name, "cleared by admin review", { actor, audit: false });
      break;
    case "allowdom":
    case "blockdom": {
      if (!app.canConfigure(presser.id, true)) return E.safe(app.api.answer(q.id, "Only config admins can change domain lists.", true));
      const domain = review && review.domain;
      if (!domain) return E.safe(app.api.answer(q.id, "No domain on this item.", true));
      const kind = action === "allowdom" ? "allow_domain" : "block_domain";
      app.db.listAdd(kind, domain, presser.id);
      app.db.audit("list_add", { actorId: actor.id, actorName: actor.name, targetId: uid, targetName: name, reason: kind, detail: domain });
      app.rebuildLists();
      if (action === "blockdom" && review.kind === "quarantine") await E.warn(app, uid, name, `posted blacklisted domain ${domain}`, { actor, severity: "medium", announce: false });
      break;
    }
    case "dismiss":
      app.db.audit("dismiss", { actorId: actor.id, actorName: actor.name, targetId: uid, targetName: name, reason });
      break;
    default:
      return E.safe(app.api.answer(q.id, "Unknown action."));
  }
  const result = RESULT[action] + (ok ? "" : " (failed — check bot rights)");
  if (review) app.db.resolveReview(rid, presser.id, result);
  await E.safe(app.api.answer(q.id, result[0].toUpperCase() + result.slice(1)));
  if (q.message) {
    const original = q.message.text ? esc(q.message.text) : "";
    await E.safe(app.api.editText(q.message.chat.id, q.message.message_id, `${original}\n\n✅ <b>${esc(result)}</b> by ${esc(actor.name)}`));
  }
}

const reviews = adminOnly(async (c) => {
  const rows = c.app.db.openReviews(null, 20);
  if (!rows.length) return reply(c, "🎉 Review queue is empty.");
  const icon = { report: "🚩", quarantine: "🔍", impersonation: "🎭", alert: "🚨" };
  const lines = rows.map((r) => `${icon[r.kind] || "•"} #${r.id} ${r.kind} · ${esc(r.target_name)} (<code>${r.target_id}</code>) · ${esc((r.excerpt || "").slice(0, 60))}`);
  return reply(c, `<b>Open review items</b>\n${lines.join("\n")}\n\nUse the buttons on each alert in the admin chat to resolve.`);
});

module.exports = { onAction, commands: { reviews } };
