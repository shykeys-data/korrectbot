"""One-tap admin actions on alerts, reports, quarantined links and impersonation flags (FR-11, FR-13)."""
from __future__ import annotations

from datetime import timedelta

from telegram import Update
from telegram.constants import ParseMode
from telegram.error import TelegramError
from telegram.ext import CallbackQueryHandler, CommandHandler, ContextTypes

from .. import enforce
from ..utils import ST, admin_only, esc, full_name, is_group_admin, can_configure

RESULT = {
    "del": "message deleted", "warn": "warned", "mute24": "muted 24h", "unmute": "unmuted", "kick": "kicked",
    "ban": "banned", "trust": "marked trusted & unmuted", "dismiss": "dismissed",
    "allowdom": "domain allowlisted", "blockdom": "domain blacklisted",
}


async def on_action(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    st = ST(context)
    presser = q.from_user
    if not await is_group_admin(context, presser.id):
        await q.answer("Admins only.", show_alert=True)
        return
    try:
        _, action, uid, rid = q.data.split("|")
        uid, rid = int(uid), int(rid)
    except ValueError:
        await q.answer("Invalid button.")
        return
    actor = (presser.id, full_name(presser))
    review = st.db.get_review(rid) if rid else None
    if review is not None and review["status"] != "open" and action != "del":
        await q.answer(f"Already handled: {review['resolution']}", show_alert=True)
        return
    name = (review["target_name"] if review else None) or (st.db.get_user(uid)["first_name"]
                                                           if st.db.get_user(uid) else str(uid))
    reason = f"admin review #{rid}" if rid else "admin review"
    gid = st.settings.group_chat_id
    ok = True

    if uid and action in ("warn", "mute24", "kick", "ban") and await is_group_admin(context, uid):
        await q.answer("That user is an admin.", show_alert=True)
        return

    if action == "del":
        if review and review["chat_msg_id"]:
            try:
                await context.bot.delete_message(gid, review["chat_msg_id"])
                st.db.audit("delete", actor_id=actor[0], actor_name=actor[1], target_id=uid, target_name=name,
                            reason=reason, detail=review["excerpt"] or "")
            except TelegramError:
                ok = False
        await q.answer("Deleted ✅" if ok else "Already gone")
        return  # keep the buttons so the admin can also warn/ban
    elif action == "warn":
        await enforce.warn(context, uid, name, reason, actor=actor)
    elif action == "mute24":
        ok = await enforce.mute(context, uid, name, timedelta(hours=24), reason, actor=actor)
    elif action == "unmute":
        ok = await enforce.unmute(context, uid, name, reason, actor=actor)
    elif action == "kick":
        ok = await enforce.kick(context, uid, name, reason, actor=actor)
    elif action == "ban":
        ok = await enforce.ban(context, uid, name, reason, actor=actor)
    elif action == "trust":
        st.db.list_add("trusted_user", str(uid), presser.id)
        st.db.set_verified(uid, True)
        st.db.audit("trust", actor_id=actor[0], actor_name=actor[1], target_id=uid, target_name=name, reason=reason)
        ok = await enforce.unmute(context, uid, name, "cleared by admin review", actor=actor, audit=False)
    elif action in ("allowdom", "blockdom"):
        if not can_configure(context, presser.id, True):
            await q.answer("Only config admins can change domain lists.", show_alert=True)
            return
        domain = review["domain"] if review else None
        if not domain:
            await q.answer("No domain on this item.", show_alert=True)
            return
        kind = "allow_domain" if action == "allowdom" else "block_domain"
        st.db.list_add(kind, domain, presser.id)
        st.db.audit("list_add", actor_id=actor[0], actor_name=actor[1], target_id=uid, target_name=name,
                    reason=kind, detail=domain)
        st.rebuild_lists()
        if action == "blockdom" and review and review["kind"] == "quarantine":
            await enforce.warn(context, uid, name, f"posted blacklisted domain {domain}", actor=actor,
                               severity="medium", announce=False)
    elif action == "dismiss":
        st.db.audit("dismiss", actor_id=actor[0], actor_name=actor[1], target_id=uid, target_name=name,
                    reason=reason)

    result = RESULT.get(action, action) + ("" if ok else " (failed — check bot rights)")
    if review:
        st.db.resolve_review(rid, presser.id, result)
    await q.answer(result.capitalize())
    try:
        await q.edit_message_text(
            (q.message.text_html or "") + f"\n\n✅ <b>{esc(result)}</b> by {esc(full_name(presser))}",
            parse_mode=ParseMode.HTML, disable_web_page_preview=True)
    except TelegramError:
        pass


@admin_only
async def cmd_reviews(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """List open items in the review queue (reports, held links, impersonation flags)."""
    rows = ST(context).db.open_reviews(limit=20)
    if not rows:
        await update.effective_message.reply_text("🎉 Review queue is empty.")
        return
    icon = {"report": "🚩", "quarantine": "🔍", "impersonation": "🎭", "alert": "🚨"}
    lines = [f"{icon.get(r['kind'], '•')} #{r['id']} {r['kind']} · {esc(r['target_name'])} "
             f"(<code>{r['target_id']}</code>) · {esc((r['excerpt'] or '')[:60])}" for r in rows]
    await update.effective_message.reply_html("<b>Open review items</b>\n" + "\n".join(lines) +
                                              "\n\nUse the buttons on each alert in the admin chat to resolve.")


def register(app) -> None:
    app.add_handler(CallbackQueryHandler(on_action, pattern=r"^act\|"))
    app.add_handler(CommandHandler("reviews", cmd_reviews))
