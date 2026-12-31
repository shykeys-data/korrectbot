"""Telegram-side helpers: state access, admin checks, mentions, target lookup, durations."""
from __future__ import annotations

import functools
import html
import logging
import re
import time
from datetime import timedelta

from telegram import Update, User
from telegram.constants import ChatType
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from .state import State

log = logging.getLogger(__name__)
ADMIN_CACHE_SECONDS = 300


def ST(context: ContextTypes.DEFAULT_TYPE) -> State:
    return context.bot_data["state"]


def esc(text) -> str:
    return html.escape(str(text) if text is not None else "")


def mention(user_id: int | None, name: str | None) -> str:
    if not user_id:
        return esc(name or "unknown")
    return f'<a href="tg://user?id={user_id}">{esc(name or user_id)}</a>'


def full_name(user) -> str:
    return " ".join(x for x in (user.first_name, user.last_name) if x) or str(user.id)


def user_label(user) -> str:
    """'Name (@username, 12345)' for logs."""
    uname = f"@{user.username}, " if getattr(user, "username", None) else ""
    return f"{mention(user.id, full_name(user))} ({esc(uname)}<code>{user.id}</code>)"


# --------------------------------------------------------------------------- admins
async def refresh_admins(context: ContextTypes.DEFAULT_TYPE, force: bool = False) -> dict[int, User]:
    st = ST(context)
    if not force and st.admin_cache and time.time() - st.admin_cache[0] < ADMIN_CACHE_SECONDS:
        return st.admin_cache[1]
    try:
        members = await context.bot.get_chat_administrators(st.settings.group_chat_id)
        st.admin_cache = (time.time(), {m.user.id: m.user for m in members})
    except TelegramError as exc:
        log.warning("Could not fetch admins: %s", exc)
        if not st.admin_cache:
            st.admin_cache = (time.time(), {})
    return st.admin_cache[1]


async def is_group_admin(context: ContextTypes.DEFAULT_TYPE, user_id: int) -> bool:
    st = ST(context)
    if user_id in st.settings.owner_ids:
        return True
    return user_id in await refresh_admins(context)


async def is_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    msg, user, chat = update.effective_message, update.effective_user, update.effective_chat
    # anonymous admins post "as the group"
    if msg and msg.sender_chat and chat and msg.sender_chat.id == chat.id == ST(context).settings.group_chat_id:
        return True
    return bool(user) and await is_group_admin(context, user.id)


def can_configure(context: ContextTypes.DEFAULT_TYPE, user_id: int, is_admin_: bool) -> bool:
    s = ST(context).settings
    if user_id in s.owner_ids or user_id in s.config_admin_ids:
        return True
    # no explicit config allowlist → any group admin may configure
    return is_admin_ and not s.config_admin_ids


def admin_only(func):
    """Moderation commands (FR-7). Non-admin attempts are deleted silently in the group."""
    @functools.wraps(func)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE, *a, **k):
        if not await is_admin(update, context):
            await _deny(update)
            return
        return await func(update, context, *a, **k)
    return wrapper


def config_admin_only(func):
    """Configuration commands (lists, raid, reload) — restricted by CONFIG_ADMIN_IDS when set."""
    @functools.wraps(func)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE, *a, **k):
        admin = await is_admin(update, context)
        uid = update.effective_user.id if update.effective_user else 0
        if not can_configure(context, uid, admin):
            await _deny(update)
            return
        return await func(update, context, *a, **k)
    return wrapper


async def _deny(update: Update) -> None:
    msg = update.effective_message
    if not msg:
        return
    if update.effective_chat.type == ChatType.PRIVATE:
        await msg.reply_text("⛔ You don't have permission to use this command.")
    else:
        try:
            await msg.delete()
        except TelegramError:
            pass


# --------------------------------------------------------------------------- targets
async def resolve_target(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Reply-to message, numeric ID, @username the bot has seen, or a text mention.

    Returns (user_id, display_name, remaining_args).
    """
    msg = update.effective_message
    args = list(context.args or [])
    db = ST(context).db
    if msg.reply_to_message:
        r = msg.reply_to_message
        if r.from_user and not (r.sender_chat and r.sender_chat.id == r.chat.id):
            return r.from_user.id, full_name(r.from_user), args
    if args:
        tok = args[0]
        if tok.lstrip("-").isdigit():
            row = db.get_user(int(tok))
            return int(tok), (row["first_name"] if row else tok), args[1:]
        if tok.startswith("@"):
            row = db.find_username(tok)
            if row:
                return row["user_id"], row["first_name"] or tok, args[1:]
        for ent in msg.entities or []:
            if ent.type == "text_mention" and ent.user:
                return ent.user.id, full_name(ent.user), args[1:]
    return None, None, args


_DURATION = re.compile(r"^(\d+)\s*([smhdw])$", re.I)
_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}


def parse_duration(text: str | None) -> timedelta | None:
    if not text:
        return None
    m = _DURATION.match(str(text).strip())
    return timedelta(seconds=int(m.group(1)) * _UNITS[m.group(2).lower()]) if m else None


def human_td(td: timedelta | None) -> str:
    if td is None:
        return "permanently"
    secs = int(td.total_seconds())
    for unit, size in (("week", 604800), ("day", 86400), ("hour", 3600), ("minute", 60)):
        if secs >= size and secs % size == 0:
            n = secs // size
            return f"{n} {unit}{'s' if n != 1 else ''}"
    return f"{max(secs // 60, 1)} minutes"


def message_link(chat, message_id: int) -> str:
    if getattr(chat, "username", None):
        return f"https://t.me/{chat.username}/{message_id}"
    return f"https://t.me/c/{str(chat.id).removeprefix('-100')}/{message_id}"


def excerpt(msg, limit: int = 300) -> str:
    if msg is None:
        return ""
    text = msg.text or msg.caption or ""
    if not text:
        for kind in ("sticker", "photo", "video", "animation", "document", "voice", "audio", "video_note"):
            if getattr(msg, kind, None):
                text = f"[{kind}]"
                break
    return text[:limit]


async def delete_later(context: ContextTypes.DEFAULT_TYPE, chat_id: int, message_id: int, seconds: int) -> None:
    if not seconds or seconds <= 0:
        return

    async def _job(ctx: ContextTypes.DEFAULT_TYPE):
        try:
            await ctx.bot.delete_message(chat_id, message_id)
        except TelegramError:
            pass

    context.job_queue.run_once(_job, seconds)
