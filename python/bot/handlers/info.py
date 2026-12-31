"""Member info commands, admin analytics, audit export, raid control, status & reload."""
from __future__ import annotations

import io
from datetime import datetime, timedelta, UTC

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputFile, Update
from telegram.constants import ChatType, ParseMode
from telegram.error import TelegramError
from telegram.ext import CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters

from ..config import VERSION
from ..safety.impersonation import similarity
from ..safety.lang import LANG_NAMES
from ..safety.text import skeleton
from ..utils import (ST, admin_only, config_admin_only, delete_later, esc, full_name, is_admin, mention,
                     refresh_admins, resolve_target)
from .moderation import forwarded_dm_report

MEMBER_HELP = """🛡 <b>KorrectBot</b>

/rules — community rules
/admins — the real admin team
/verify @username — check if someone is a real admin
/report — reply to a suspicious message to alert admins
/id — show your Telegram ID

<b>Remember:</b> admins NEVER DM first and there are no giveaways via DM."""

ADMIN_HELP = """
<b>Moderation</b> (reply to a message, or give ID/@username)
/warn [reason] · /unwarn · /warns
/mute [10m|2h|1d] [reason] · /unmute
/kick [reason] · /ban [reason] · /unban · /del
/reviews — open reports / held links / impersonation flags

<b>Lists</b>
/allowdomain · /unallowdomain · /blockdomain · /unblockdomain
/blockword · /unblockword (prefix re: for regex)
/trust · /untrust · /blacklist · /unblacklist · /lists

<b>Insights & audit</b>
/stats [days] · /dau · /userstats @user · /history @user
/export [days] — audit log CSV · /export members — member activity CSV

<b>Control</b>
/raid on [minutes] | off · /pinrules · /status · /reload"""


def _period(days: int, db) -> tuple[str, str]:
    end = db.today()
    start = (datetime.fromisoformat(end) - timedelta(days=days - 1)).date().isoformat()
    return start, end


async def _send_in_private_or_here(update: Update, context: ContextTypes.DEFAULT_TYPE, text: str, **kw):
    """Admin outputs in the public group go to the admin's DM (fallback: admin log chat) to keep the group clean."""
    chat = update.effective_chat
    st = ST(context)
    if chat.type == ChatType.PRIVATE or chat.id != st.settings.group_chat_id:
        return await update.effective_message.reply_html(text, disable_web_page_preview=True, **kw)
    try:
        await update.effective_message.delete()
    except TelegramError:
        pass
    for target in (update.effective_user.id, st.settings.admin_log_chat_id):
        if not target:
            continue
        try:
            return await context.bot.send_message(target, text, parse_mode=ParseMode.HTML,
                                                  disable_web_page_preview=True, **kw)
        except TelegramError:
            continue


# --------------------------------------------------------------------------- member commands
async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    st = ST(context)
    links = st.settings.get("links", []) or []
    kb = InlineKeyboardMarkup([[InlineKeyboardButton(l["label"], url=l["url"])] for l in links]) if links else None
    text = MEMBER_HELP
    if update.effective_chat.type == ChatType.PRIVATE:
        text += ("\n\n📨 Got a suspicious DM from someone claiming to be an admin or support? <b>Forward it to me</b> "
                 "and I'll alert the admins.")
    await update.effective_message.reply_html(text, reply_markup=kb, disable_web_page_preview=True)


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = MEMBER_HELP
    if await is_admin(update, context):
        text += "\n" + ADMIN_HELP
        await _send_in_private_or_here(update, context, text)
        return
    m = await update.effective_message.reply_html(text)
    if update.effective_chat.type != ChatType.PRIVATE:
        await delete_later(context, m.chat_id, m.message_id, 120)


async def cmd_rules(update: Update, context: ContextTypes.DEFAULT_TYPE):
    m = await update.effective_message.reply_html(ST(context).settings.get("rules", ""), disable_web_page_preview=True)
    if update.effective_chat.type != ChatType.PRIVATE:
        await delete_later(context, m.chat_id, m.message_id, 300)


async def _admins_text(context) -> str:
    admins = await refresh_admins(context)
    lines = []
    for u in admins.values():
        if getattr(u, "is_bot", False):
            continue
        handle = f"@{esc(u.username)}" if u.username else "(no username)"
        lines.append(f"• {esc(full_name(u))} — {handle}")
    return ("👮 <b>Official admins of this group</b>\n" + "\n".join(lines) +
            "\n\n⚠️ Anyone else using these names is a scammer. Admins NEVER DM first.")


async def cmd_admins(update: Update, context: ContextTypes.DEFAULT_TYPE):
    m = await update.effective_message.reply_html(await _admins_text(context))
    if update.effective_chat.type != ChatType.PRIVATE:
        await delete_later(context, m.chat_id, m.message_id, 300)


async def cmd_verify(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/verify @username or reply — is this a real admin?"""
    msg = update.effective_message
    admins = await refresh_admins(context)
    target_id, target_username = None, None
    if msg.reply_to_message and msg.reply_to_message.from_user:
        u = msg.reply_to_message.from_user
        target_id, target_username = u.id, (u.username or "")
    elif context.args:
        arg = context.args[0]
        if arg.lstrip("-").isdigit():
            target_id = int(arg)
        else:
            target_username = arg.lstrip("@")
    else:
        await msg.reply_text("Usage: /verify @username (or reply to their message)")
        return

    real = None
    for uid, u in admins.items():
        if (target_id and uid == target_id) or (target_username and u.username and
                                                 u.username.lower() == target_username.lower()):
            real = u
            break
    if real and not getattr(real, "is_bot", False):
        text = f"✅ <b>{esc(full_name(real))}</b> (@{esc(real.username or '')}) is an <b>official admin</b> of this group."
    else:
        probe = skeleton(target_username or "")
        lookalike = None
        for u in admins.values():
            for cand in (u.username, u.first_name):
                if cand and probe and similarity(probe, skeleton(cand)) >= 0.75:
                    lookalike = u
        shown = f"@{esc(target_username)}" if target_username else f"<code>{target_id}</code>"
        text = f"🚨 {shown} is <b>NOT</b> an admin of this group."
        if lookalike:
            text += f"\nIt looks like a copy of the real admin @{esc(lookalike.username or lookalike.first_name)}."
        text += "\nAdmins NEVER DM first. Don't send money or codes — block and /report."
    m = await msg.reply_html(text)
    if update.effective_chat.type != ChatType.PRIVATE:
        await delete_later(context, m.chat_id, m.message_id, 180)


async def cmd_id(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_html(
        f"Chat ID: <code>{update.effective_chat.id}</code>\nYour ID: <code>{update.effective_user.id}</code>")


async def on_info_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    what = q.data.split("|", 1)[1]
    if what == "rules":
        rules = ST(context).settings.get("rules", "")
        # Telegram alerts are plain text and max ~200 chars → send DM instead when possible
        try:
            await context.bot.send_message(q.from_user.id, rules, parse_mode=ParseMode.HTML)
            await q.answer("I've sent you the rules in a private message 📜")
        except TelegramError:
            await q.answer("Type /rules in the group to read them 📜", show_alert=True)
    elif what == "admins":
        await q.answer("Type /verify @username to check if someone is a real admin. Admins never DM first!",
                       show_alert=True)


# --------------------------------------------------------------------------- FR-14 pin rules
@admin_only
async def cmd_pinrules(update: Update, context: ContextTypes.DEFAULT_TYPE):
    st = ST(context)
    m = await context.bot.send_message(st.settings.group_chat_id, st.settings.get("rules", ""),
                                       parse_mode=ParseMode.HTML, disable_web_page_preview=True)
    try:
        await context.bot.pin_chat_message(st.settings.group_chat_id, m.message_id, disable_notification=True)
        await update.effective_message.reply_text("📌 Rules posted and pinned.")
    except TelegramError:
        await update.effective_message.reply_text("Posted, but I couldn't pin — give the bot 'Pin messages' rights.")


# --------------------------------------------------------------------------- FR-15 insights
def summary_text(st, days: int) -> str:
    start, end = _period(days, st.db)
    s = st.db.summary(start, end)
    a = st.db.dau_wau_mau()
    reasons = "\n".join(f"   • {esc(r or '—')}: {c}" for r, c in s["by_reason"][:6]) or "   • none"
    langs = st.db.chat_languages(start, end)
    total_l = sum(c for _, c in langs) or 1
    lang_txt = ", ".join(f"{LANG_NAMES.get(l, l)} {c * 100 // total_l}%" for l, c in langs[:6]) or "—"
    src = st.db.join_sources(start, end)[:5]
    src_txt = "\n".join(f"   • {esc(lbl or s_)} ({s_}): {n} joins, {v} verified" for s_, lbl, n, v in src) or "   • —"
    auto, manual = s["auto_actions"], s["manual_actions"]
    auto_pct = auto * 100 // (auto + manual) if auto + manual else 0
    return (
        f"📊 <b>Safety & community report</b> — {start} → {end}\n\n"
        f"👥 <b>Activity</b>\n   DAU {a['dau']} · WAU {a['wau']} · MAU {a['mau']}\n"
        f"   Messages: {s['messages']:,} from {s['active_users']:,} members\n"
        f"   Chat languages: {lang_txt}\n\n"
        f"🚪 <b>Join gate</b>\n   Joins {s['joins']} · Verified {s['verified']} · Failed/removed {s['gate_fail']} · "
        f"Left {s['leaves']} · Raids {s['raids']}\n"
        f"   Top join sources:\n{src_txt}\n\n"
        f"🛡 <b>Enforcement</b>\n   Messages removed: {s['deleted']} (high-severity events: {s['high']})\n{reasons}\n"
        f"   Warnings {s['warns']} · Mutes {s['mutes']} · Kicks {s['kicks']} · Bans {s['bans']}\n"
        f"   Links held for review {s['quarantined']} · Impersonators flagged {s['impersonation']} · "
        f"Member reports {s['reports']}\n"
        f"   Automated share of actions: {auto_pct}% ({auto} auto / {manual} by admins)"
    )


@admin_only
async def cmd_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    days = int(context.args[0]) if context.args and context.args[0].isdigit() else 7
    await _send_in_private_or_here(update, context, summary_text(ST(context), max(1, min(days, 365))))


@admin_only
async def cmd_dau(update: Update, context: ContextTypes.DEFAULT_TYPE):
    st = ST(context)
    series = st.db.dau_series(14)
    peak = max((c for _, c in series), default=0) or 1
    rows = "\n".join(f"<code>{d[5:]} {'█' * max(1, c * 20 // peak) if c else '·'} {c}</code>" for d, c in series)
    a = st.db.dau_wau_mau()
    await _send_in_private_or_here(
        update, context, f"📈 <b>Daily active members (14 days)</b>\n{rows}\n\nDAU {a['dau']} · WAU {a['wau']} · "
                         f"MAU {a['mau']} · stickiness (DAU/MAU) {a['dau'] * 100 // (a['mau'] or 1)}%")


@admin_only
async def cmd_userstats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    st = ST(context)
    uid, name, _ = await resolve_target(update, context)
    if uid is None:
        await update.effective_message.reply_text("Reply to a member or give their ID / @username.")
        return
    p = st.db.member_profile(uid)
    if not p:
        await update.effective_message.reply_text("I haven't seen that member yet.")
        return
    u = p["user"]
    langs = ", ".join(f"{LANG_NAMES.get(l, l)} ({c})" for l, c in p["langs"][:4]) or "—"
    src = u["join_source"] or "before the bot (unknown)"
    if u["join_label"]:
        src += f" — {esc(u['join_label'])}"
    text = (
        f"👤 <b>{mention(uid, u['first_name'] or name)}</b> {('@' + esc(u['username'])) if u['username'] else ''} "
        f"(<code>{uid}</code>)\n"
        f"Joined: {esc((u['joined_at'] or 'before the bot')[:16])} · via {src}\n"
        f"Verified: {'yes' if u['verified'] else 'no'} · Trusted: {'yes' if st.is_trusted(uid) else 'no'}\n"
        f"App language: {esc(u['language_code'] or '—')} · Chats in: {langs}\n"
        f"Messages: {p['msgs']:,} total on {p['days']} days · last 30 days: {p['msgs30']} on {p['days30']} days\n"
        f"Last seen: {esc((u['last_seen'] or '—')[:16])} · Members they brought in: {p['invited']}\n"
        f"Active warnings: {len(st.db.active_warnings(uid, int(st.settings.get('warnings.expire_days', 30))))}\n"
    )
    if p["history"]:
        text += "\n<b>Recent moderation</b>\n" + "\n".join(
            f"• {h['at'][:16]} {esc(h['action'])} — {esc(h['reason'] or '')}" for h in p["history"][:8])
    await _send_in_private_or_here(update, context, text)


@admin_only
async def cmd_history(update: Update, context: ContextTypes.DEFAULT_TYPE):
    st = ST(context)
    uid, name, _ = await resolve_target(update, context)
    if uid is None:
        await update.effective_message.reply_text("Reply to a member or give their ID / @username.")
        return
    rows = st.db.user_history(uid, 25)
    lines = [f"• {r['at'][:16]} <b>{esc(r['action'])}</b> by {esc(r['actor_name'])} — {esc(r['reason'] or '')}"
             for r in rows] or ["No moderation history."]
    await _send_in_private_or_here(update, context, f"🗂 <b>History for {mention(uid, name)}</b>\n" + "\n".join(lines))


@admin_only
async def cmd_export(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """FR-12 export: /export [days] (audit log) · /export members [days] · /export user <id>"""
    st = ST(context)
    args = context.args or []
    stamp = datetime.now(UTC).strftime("%Y%m%d")
    if args and args[0] == "members":
        days = int(args[1]) if len(args) > 1 and args[1].isdigit() else 30
        start, end = _period(days, st.db)
        rows = st.db.top_members(start, end, limit=100000)
        import csv
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["user_id", "username", "name", "messages", "active_days", "chat_language", "app_language",
                    "join_source", "join_label", "joined_at", "last_seen"])
        for r in rows:
            w.writerow([r["user_id"], r["username"], f"{r['first_name'] or ''} {r['last_name'] or ''}".strip(),
                        r["msgs"], r["days"], r["chat_lang"], r["language_code"], r["join_source"], r["join_label"],
                        r["joined_at"], r["last_seen"]])
        data, fname, cap = buf.getvalue().encode("utf-8-sig"), f"korrectbot_members_{days}d_{stamp}.csv", \
            f"👥 Member activity, last {days} days"
    elif args and args[0] == "user":
        context.args = args[1:]
        uid, _, _ = await resolve_target(update, context)
        if uid is None:
            await update.effective_message.reply_text("Usage: /export user <id|@username> (or reply)")
            return
        data, fname, cap = st.db.audit_csv(user_id=uid), f"korrectbot_user_{uid}_{stamp}.csv", f"🗂 History {uid}"
    else:
        audit_days = int(args[0]) if args and args[0].isdigit() else None
        data, fname = st.db.audit_csv(days=audit_days), f"korrectbot_audit_{audit_days or 'all'}d_{stamp}.csv"
        cap = f"🗂 Audit log ({'last ' + str(audit_days) + ' days' if audit_days else 'all time'})"
    doc = InputFile(io.BytesIO(data), filename=fname)
    chat = update.effective_chat
    target = chat.id if chat.type == ChatType.PRIVATE or chat.id != st.settings.group_chat_id else \
        (st.settings.admin_log_chat_id or update.effective_user.id)
    await context.bot.send_document(target, doc, caption=cap)
    if chat.id == st.settings.group_chat_id:
        try:
            await update.effective_message.delete()
        except TelegramError:
            pass


# --------------------------------------------------------------------------- FR-9 manual raid control
@config_admin_only
async def cmd_raid(update: Update, context: ContextTypes.DEFAULT_TYPE):
    st = ST(context)
    args = context.args or []
    if args and args[0].lower() == "on":
        minutes = int(args[1]) if len(args) > 1 and args[1].isdigit() else int(st.settings.get("raid.duration_minutes", 20))
        st.start_raid(minutes, manual=True)
        st.db.member_event(None, "raid_start")
        st.db.audit("raid_mode_on", actor_id=update.effective_user.id, actor_name=full_name(update.effective_user),
                    severity="high", reason="manual")
        await update.effective_message.reply_text("🌊 Raid mode ON (manual). Stricter join gate, welcomes paused. "
                                                  "Use /raid off to end.")
    elif args and args[0].lower() == "off":
        st.stop_raid()
        st.db.member_event(None, "raid_end")
        st.db.audit("raid_mode_off", actor_id=update.effective_user.id, actor_name=full_name(update.effective_user))
        await update.effective_message.reply_text("✅ Raid mode OFF.")
    else:
        status = "ON" if st.raid_active else "off"
        await update.effective_message.reply_text(f"Raid mode is {status}. Usage: /raid on [minutes] | /raid off")


@admin_only
async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    st = ST(context)
    me = await context.bot.get_me()
    try:
        member = await context.bot.get_chat_member(st.settings.group_chat_id, me.id)
        rights = {k: getattr(member, k, False) for k in ("can_delete_messages", "can_restrict_members",
                                                          "can_pin_messages", "can_invite_users")}
    except TelegramError:
        rights = {}
    rights_txt = " · ".join(f"{'✅' if v else '❌'} {k.replace('can_', '').replace('_', ' ')}" for k, v in rights.items())
    uptime = datetime.now(UTC) - st.started_at
    text = (
        f"🛡 <b>KorrectBot</b> v{VERSION}\n"
        f"Uptime: {str(uptime).split('.')[0]}\n"
        f"Bot rights: {rights_txt or '⚠️ not an admin in the group!'}\n"
        f"Raid mode: {'ON' if st.raid_active else 'off'}\n"
        f"Phishing feed: {len(st.feeds.domains):,} domains · refreshed {esc(st.feeds.last_refresh or 'never')}\n"
        f"Safe Browsing: {'on' if st.settings.safe_browsing_key else 'off'} · "
        f"Dashboard: {'on' if st.settings.dashboard_token else 'off'}\n"
        f"Pending verifications: {len(st.db.all_captchas())} · Open review items: {len(st.db.open_reviews())}"
    )
    await _send_in_private_or_here(update, context, text)


@config_admin_only
async def cmd_reload(update: Update, context: ContextTypes.DEFAULT_TYPE):
    st = ST(context)
    try:
        st.settings.reload()
    except Exception as exc:  # noqa: BLE001
        await update.effective_message.reply_text(f"❌ config.yaml has an error, kept the old settings:\n{exc}")
        return
    st.rebuild_lists()
    from ..jobs import schedule_reminders
    schedule_reminders(context.application)
    st.db.audit("config_reload", actor_id=update.effective_user.id, actor_name=full_name(update.effective_user))
    await update.effective_message.reply_text("✅ Configuration reloaded.")


def register(app) -> None:
    for name, fn in (("start", cmd_start), ("help", cmd_help), ("rules", cmd_rules), ("admins", cmd_admins),
                     ("verify", cmd_verify), ("id", cmd_id), ("pinrules", cmd_pinrules), ("stats", cmd_stats),
                     ("dau", cmd_dau), ("userstats", cmd_userstats), ("history", cmd_history),
                     ("export", cmd_export), ("raid", cmd_raid), ("status", cmd_status), ("reload", cmd_reload)):
        app.add_handler(CommandHandler(name, fn))
    app.add_handler(CallbackQueryHandler(on_info_button, pattern=r"^info\|"))
    # members forwarding scam DMs to the bot in private
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & filters.FORWARDED, forwarded_dm_report))
