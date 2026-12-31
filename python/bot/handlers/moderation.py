"""FR-7 admin moderation commands and FR-11 member reporting."""
from __future__ import annotations

import time
from datetime import timedelta

from telegram import Update
from telegram.constants import ChatType
from telegram.error import TelegramError
from telegram.ext import CommandHandler, ContextTypes

from .. import enforce
from ..utils import (ST, admin_only, delete_later, esc, excerpt, full_name, human_td, is_group_admin, mention,
                     message_link, parse_duration, resolve_target, user_label)


def actor(update: Update) -> tuple[int, str]:
    u = update.effective_user
    return (u.id, full_name(u)) if u else (0, "admin")


async def _target(update: Update, context: ContextTypes.DEFAULT_TYPE, protect_admins: bool = True):
    uid, name, rest = await resolve_target(update, context)
    msg = update.effective_message
    if uid is None:
        await msg.reply_text("Reply to the member's message, or give their user ID or @username "
                             "(the bot must have seen them before).")
        return None, None, []
    if protect_admins and await is_group_admin(context, uid):
        await msg.reply_text("That's an admin — I won't act against admins.")
        return None, None, []
    return uid, name, rest


async def _tidy(update: Update) -> None:
    if update.effective_chat.type != ChatType.PRIVATE:
        try:
            await update.effective_message.delete()
        except TelegramError:
            pass


async def _confirm(update: Update, context: ContextTypes.DEFAULT_TYPE, text: str) -> None:
    m = await context.bot.send_message(update.effective_chat.id, text, parse_mode="HTML")
    if update.effective_chat.type != ChatType.PRIVATE:
        await delete_later(context, m.chat_id, m.message_id, 60)
    await _tidy(update)


@admin_only
async def cmd_warn(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid, name, rest = await _target(update, context)
    if uid is None:
        return
    reason = " ".join(rest) or "breaking the group rules"
    r = update.effective_message.reply_to_message
    if r:
        await enforce.delete(context, r, f"removed with /warn: {reason}", actor=actor(update))
    outcome = await enforce.warn(context, uid, name, reason, actor=actor(update))
    await enforce.alert(context, "low", f"⚠️ {user_label(update.effective_user)} warned {mention(uid, name)} "
                                        f"— {esc(outcome)} · {esc(reason)}")
    await _tidy(update)


@admin_only
async def cmd_unwarn(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid, name, _ = await _target(update, context)
    if uid is None:
        return
    st = ST(context)
    st.db.remove_last_warning(uid)
    st.db.audit("unwarn", actor_id=actor(update)[0], actor_name=actor(update)[1], target_id=uid, target_name=name)
    n = len(st.db.active_warnings(uid, int(st.settings.get("warnings.expire_days", 30))))
    await _confirm(update, context, f"✅ Removed a warning from {mention(uid, name)} — now {n} active.")


@admin_only
async def cmd_warns(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid, name, _ = await resolve_target(update, context)
    if uid is None:
        await update.effective_message.reply_text("Reply to a member or give an ID/@username.")
        return
    st = ST(context)
    rows = st.db.active_warnings(uid, int(st.settings.get("warnings.expire_days", 30)))
    lines = [f"• {r['at'][:10]} — {esc(r['reason'])}" for r in rows] or ["No active warnings."]
    await update.effective_message.reply_html(f"⚠️ {mention(uid, name)}: <b>{len(rows)}</b> active\n" + "\n".join(lines))


@admin_only
async def cmd_mute(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid, name, rest = await _target(update, context)
    if uid is None:
        return
    duration = parse_duration(rest[0]) if rest else None
    reason = " ".join(rest[1:] if duration else rest) or "no reason given"
    duration = duration or timedelta(hours=1)
    if await enforce.mute(context, uid, name, duration, reason, actor=actor(update)):
        await _confirm(update, context, f"🔇 {mention(uid, name)} muted for <b>{human_td(duration)}</b>. "
                                        f"Reason: {esc(reason)}")
    else:
        await update.effective_message.reply_text("Couldn't mute — check the bot has 'Ban users' admin rights.")


@admin_only
async def cmd_unmute(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid, name, _ = await _target(update, context)
    if uid is None:
        return
    if await enforce.unmute(context, uid, name, "unmuted by admin", actor=actor(update)):
        await _confirm(update, context, f"🔊 {mention(uid, name)} can chat again.")


@admin_only
async def cmd_kick(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid, name, rest = await _target(update, context)
    if uid is None:
        return
    reason = " ".join(rest) or "no reason given"
    if await enforce.kick(context, uid, name, reason, actor=actor(update)):
        await _confirm(update, context, f"👢 {mention(uid, name)} removed. Reason: {esc(reason)}")


@admin_only
async def cmd_ban(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid, name, rest = await _target(update, context)
    if uid is None:
        return
    reason = " ".join(rest) or "no reason given"
    if await enforce.ban(context, uid, name, reason, actor=actor(update)):
        await _confirm(update, context, f"⛔ {mention(uid, name)} banned. Reason: {esc(reason)}")
        await enforce.alert(context, "low", f"⛔ {user_label(update.effective_user)} banned {mention(uid, name)} "
                                            f"(<code>{uid}</code>) · {esc(reason)}")


@admin_only
async def cmd_unban(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid, name, _ = await _target(update, context, protect_admins=False)
    if uid is None:
        return
    if await enforce.unban(context, uid, name, actor=actor(update)):
        await _confirm(update, context, f"✅ {mention(uid, name)} unbanned (they can rejoin with a link).")


@admin_only
async def cmd_del(update: Update, context: ContextTypes.DEFAULT_TYPE):
    r = update.effective_message.reply_to_message
    if r:
        await enforce.delete(context, r, "removed by admin", actor=actor(update))
    await _tidy(update)


# --------------------------------------------------------------------------- FR-11 reporting
async def cmd_report(update: Update, context: ContextTypes.DEFAULT_TYPE):
    st = ST(context)
    msg = update.effective_message
    chat = update.effective_chat
    if chat.type == ChatType.PRIVATE:
        await msg.reply_text("To report a message, reply to it in the group with /report.\n"
                             "If someone DM'd you pretending to be an admin, forward their message to me here "
                             "and I'll pass it to the admins.")
        return
    if chat.id != st.settings.group_chat_id:
        return
    reporter = update.effective_user
    udata = context.user_data if context.user_data is not None else {}
    last = udata.get("last_report", 0)
    if time.time() - last < 30:
        await _tidy(update)
        return
    udata["last_report"] = time.time()

    bad = msg.reply_to_message
    if not bad:
        m = await msg.reply_text("Reply to the suspicious message with /report 🙏")
        await delete_later(context, m.chat_id, m.message_id, 20)
        return
    target = bad.from_user
    if target and await is_group_admin(context, target.id):
        await _tidy(update)
        return
    reason = " ".join(context.args or []) or "—"
    tname = full_name(target) if target else "unknown"
    rid = st.db.add_review("report", reporter_id=reporter.id, target_id=target.id if target else None,
                           target_name=tname, chat_msg_id=bad.message_id, excerpt=excerpt(bad))
    st.db.audit("report", actor_id=reporter.id, actor_name=full_name(reporter),
                target_id=target.id if target else None, target_name=tname, reason=reason, detail=excerpt(bad))
    sent = await enforce.alert(
        context, "medium",
        f"🚩 <b>Report #{rid}</b> by {user_label(reporter)}\n"
        f"Against: {user_label(target) if target else 'unknown'}\nReason: {esc(reason)}\n"
        f"Message: <i>{esc(excerpt(bad))}</i>\n<a href=\"{message_link(chat, bad.message_id)}\">Open message</a>",
        enforce.action_buttons(target.id if target else 0, rid, ["del", "warn", "mute24", "ban", "dismiss"]))
    if sent:
        st.db.set_review_admin_msg(rid, sent.message_id)
    m = await msg.reply_text("✅ Thanks — the admins have been notified.")
    await delete_later(context, m.chat_id, m.message_id, 20)
    await _tidy(update)


async def forwarded_dm_report(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Members forward a scam DM to the bot privately → admins get it (anti-impersonation intel)."""
    msg = update.effective_message
    origin = msg.forward_origin
    who = ""
    if origin is not None:
        sender = getattr(origin, "sender_user", None)
        who = user_label(sender) if sender else esc(getattr(origin, "sender_user_name", "hidden user"))
    await enforce.alert(
        context, "high",
        f"📨 <b>Scam DM reported</b> by {user_label(update.effective_user)}\nSender: {who or 'unknown'}\n"
        f"Message: <i>{esc(excerpt(msg))}</i>",
        enforce.action_buttons(origin.sender_user.id, None, ["ban", "dismiss"])
        if origin is not None and getattr(origin, "sender_user", None) else None)
    await msg.reply_text("✅ Thank you! The admins have been alerted. Please block that account — "
                         "real admins never DM first.")


def register(app) -> None:
    for name, fn in (("warn", cmd_warn), ("unwarn", cmd_unwarn), ("warns", cmd_warns), ("mute", cmd_mute),
                     ("unmute", cmd_unmute), ("kick", cmd_kick), ("ban", cmd_ban), ("unban", cmd_unban),
                     ("del", cmd_del), ("report", cmd_report)):
        app.add_handler(CommandHandler(name, fn))
