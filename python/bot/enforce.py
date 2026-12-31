"""Every enforcement action goes through here so it is applied, audited (FR-12) and alerted (FR-13)
the same way — whether triggered automatically or by an admin."""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, UTC

from telegram import ChatPermissions, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from .utils import ST, delete_later, esc, excerpt, full_name, human_td, mention, parse_duration

log = logging.getLogger(__name__)
BOT_ACTOR = (0, "Safety Bot")


# --------------------------------------------------------------------------- buttons
def action_buttons(user_id: int, review_id: int | None = None, actions: list[str] | None = None,
                   domain_ref: bool = False) -> InlineKeyboardMarkup:
    """Inline buttons for the admin chat. callback_data = act|<action>|<user_id>|<review_id>"""
    rid = review_id or 0
    labels = {
        "del": "🗑 Delete msg", "warn": "⚠️ Warn", "mute24": "🔇 Mute 24h", "unmute": "🔊 Unmute",
        "kick": "👢 Kick", "ban": "⛔ Ban", "trust": "✅ Not a threat (trust)", "dismiss": "👍 Dismiss",
        "allowdom": "✅ Allow domain", "blockdom": "🚫 Blacklist domain",
    }
    actions = actions or ["warn", "mute24", "ban", "dismiss"]
    buttons = [InlineKeyboardButton(labels[a], callback_data=f"act|{a}|{user_id}|{rid}") for a in actions]
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    return InlineKeyboardMarkup(rows)


# --------------------------------------------------------------------------- alerts & notices
async def alert(context: ContextTypes.DEFAULT_TYPE, severity: str, text: str,
                markup: InlineKeyboardMarkup | None = None):
    """Post to the admin log chat; high severity is also DM'd to ALERT_USER_IDS."""
    st = ST(context)
    icon = {"high": "🚨", "medium": "⚠️", "low": "ℹ️"}.get(severity, "ℹ️")
    body = f"{icon} <b>{severity.upper()}</b>\n{text}"
    sent = None
    if st.settings.admin_log_chat_id:
        try:
            sent = await context.bot.send_message(st.settings.admin_log_chat_id, body, parse_mode=ParseMode.HTML,
                                                  reply_markup=markup, disable_web_page_preview=True)
        except TelegramError as exc:
            log.warning("Admin log failed: %s", exc)
    else:
        log.info("ALERT %s: %s", severity, text)

    if severity == "high" and st.settings.get("alerts.dm_admins_on_high", True):
        gap = int(st.settings.get("alerts.min_dm_interval_seconds", 30))
        if time.time() - st.last_alert_dm >= gap:
            st.last_alert_dm = time.time()
            for uid in st.settings.alert_user_ids:
                try:
                    await context.bot.send_message(uid, body, parse_mode=ParseMode.HTML,
                                                   disable_web_page_preview=True)
                except TelegramError:
                    pass  # admin hasn't /start-ed the bot in DM
    return sent


async def notice(context: ContextTypes.DEFAULT_TYPE, user_id: int, name: str, text: str) -> None:
    """Short, self-deleting note in the group explaining why a message was removed."""
    st = ST(context)
    if not st.settings.get("notices.enabled", True) or st.raid_active:
        return
    if not st.notice_allowed(user_id):
        return
    try:
        m = await context.bot.send_message(st.settings.group_chat_id, f"{mention(user_id, name)}, {text}",
                                           parse_mode=ParseMode.HTML, disable_web_page_preview=True)
        await delete_later(context, m.chat_id, m.message_id, int(st.settings.get("notices.delete_after_seconds", 20)))
    except TelegramError:
        pass


# --------------------------------------------------------------------------- primitive actions
async def delete(context: ContextTypes.DEFAULT_TYPE, msg, reason: str, *, severity: str = "low",
                 actor=BOT_ACTOR, audit: bool = True) -> bool:
    try:
        await msg.delete()
        ok = True
    except TelegramError as exc:
        log.debug("delete failed: %s", exc)
        ok = False
    if audit and msg.from_user:
        ST(context).db.audit("delete", severity=severity, actor_id=actor[0], actor_name=actor[1],
                             target_id=msg.from_user.id, target_name=full_name(msg.from_user),
                             reason=reason, detail=excerpt(msg))
    return ok


async def mute(context: ContextTypes.DEFAULT_TYPE, user_id: int, name: str, duration: timedelta | None,
               reason: str, *, severity: str = "low", actor=BOT_ACTOR, audit: bool = True) -> bool:
    st = ST(context)
    until = datetime.now(UTC) + duration if duration else None
    try:
        await context.bot.restrict_chat_member(st.settings.group_chat_id, user_id,
                                               ChatPermissions.no_permissions(), until_date=until)
    except TelegramError as exc:
        log.warning("mute failed for %s: %s", user_id, exc)
        return False
    if audit:
        st.db.audit("mute", severity=severity, actor_id=actor[0], actor_name=actor[1], target_id=user_id,
                    target_name=name, reason=reason, detail=human_td(duration))
    return True


async def unmute(context: ContextTypes.DEFAULT_TYPE, user_id: int, name: str, reason: str = "",
                 *, actor=BOT_ACTOR, audit: bool = True) -> bool:
    st = ST(context)
    try:
        chat = await context.bot.get_chat(st.settings.group_chat_id)
        perms = chat.permissions or ChatPermissions.all_permissions()
        await context.bot.restrict_chat_member(st.settings.group_chat_id, user_id, perms)
    except TelegramError as exc:
        log.warning("unmute failed for %s: %s", user_id, exc)
        return False
    if audit:
        st.db.audit("unmute", actor_id=actor[0], actor_name=actor[1], target_id=user_id, target_name=name,
                    reason=reason)
    return True


async def kick(context: ContextTypes.DEFAULT_TYPE, user_id: int, name: str, reason: str, *,
               severity: str = "low", actor=BOT_ACTOR, audit: bool = True) -> bool:
    gid = ST(context).settings.group_chat_id
    try:
        await context.bot.ban_chat_member(gid, user_id, until_date=datetime.now(UTC) + timedelta(seconds=60))
        await context.bot.unban_chat_member(gid, user_id, only_if_banned=True)
    except TelegramError as exc:
        log.warning("kick failed for %s: %s", user_id, exc)
        return False
    if audit:
        ST(context).db.audit("kick", severity=severity, actor_id=actor[0], actor_name=actor[1],
                             target_id=user_id, target_name=name, reason=reason)
    return True


async def ban(context: ContextTypes.DEFAULT_TYPE, user_id: int, name: str, reason: str, *,
              severity: str = "medium", actor=BOT_ACTOR, revoke: bool = True) -> bool:
    try:
        await context.bot.ban_chat_member(ST(context).settings.group_chat_id, user_id, revoke_messages=revoke)
    except TelegramError as exc:
        log.warning("ban failed for %s: %s", user_id, exc)
        return False
    ST(context).db.audit("ban", severity=severity, actor_id=actor[0], actor_name=actor[1], target_id=user_id,
                         target_name=name, reason=reason)
    return True


async def unban(context: ContextTypes.DEFAULT_TYPE, user_id: int, name: str, *, actor=BOT_ACTOR) -> bool:
    try:
        await context.bot.unban_chat_member(ST(context).settings.group_chat_id, user_id, only_if_banned=True)
    except TelegramError:
        return False
    ST(context).db.audit("unban", actor_id=actor[0], actor_name=actor[1], target_id=user_id, target_name=name)
    return True


# --------------------------------------------------------------------------- FR-6 warnings
def ladder_step(ladder: list[dict], count: int) -> dict | None:
    """The step for exactly `count` warnings; beyond the last step, repeat the last step."""
    if not ladder:
        return None
    steps = sorted(ladder, key=lambda s: int(s["at"]))
    for s in steps:
        if int(s["at"]) == count:
            return s
    return steps[-1] if count > int(steps[-1]["at"]) else None


async def warn(context: ContextTypes.DEFAULT_TYPE, user_id: int, name: str, reason: str, *,
               actor=BOT_ACTOR, severity: str = "low", announce: bool = True) -> str:
    """Adds a warning and escalates per the ladder. Returns a short outcome description."""
    st = ST(context)
    st.db.add_warning(user_id, reason, actor[0])
    st.db.audit("warn", severity=severity, actor_id=actor[0], actor_name=actor[1], target_id=user_id,
                target_name=name, reason=reason)
    expire = int(st.settings.get("warnings.expire_days", 30))
    count = len(st.db.active_warnings(user_id, expire))
    ladder = st.settings.get("warnings.ladder", []) or []
    max_at = max((int(s["at"]) for s in ladder), default=count)
    step = ladder_step(ladder, count)
    outcome = f"warning {count}/{max_at}"

    if step:
        action = step.get("action")
        why = f"{count} warnings — {reason}"
        if action == "mute":
            d = parse_duration(step.get("duration")) or timedelta(hours=1)
            await mute(context, user_id, name, d, why, severity=severity)
            outcome += f" → muted {human_td(d)}"
        elif action == "kick":
            await kick(context, user_id, name, why, severity=severity)
            outcome += " → removed from the group"
        elif action == "ban":
            await ban(context, user_id, name, why, severity=severity)
            st.db.clear_warnings(user_id)
            outcome += " → banned"

    if announce and st.settings.get("notices.enabled", True) and not st.raid_active:
        try:
            m = await context.bot.send_message(
                st.settings.group_chat_id,
                f"⚠️ {mention(user_id, name)} — {esc(outcome)}\nReason: {esc(reason)}",
                parse_mode=ParseMode.HTML)
            await delete_later(context, m.chat_id, m.message_id, 60)
        except TelegramError:
            pass
    return outcome


# --------------------------------------------------------------------------- FR-4 escalating spam mutes
async def spam_escalate(context: ContextTypes.DEFAULT_TYPE, user_id: int, name: str, reason: str) -> str:
    st = ST(context)
    n = st.db.add_spam_offense(user_id)
    ladder = st.settings.get("flood.mute_ladder", ["10m", "1h", "24h", "7d"]) or ["1h"]
    d = parse_duration(ladder[min(n, len(ladder)) - 1]) or timedelta(hours=1)
    await mute(context, user_id, name, d, f"spam offence #{n}: {reason}", severity="medium")
    return f"muted {human_td(d)} (offence #{n} in 24h)"
