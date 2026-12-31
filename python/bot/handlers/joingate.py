"""FR-1 join gate, FR-9 anti-raid, FR-3 impersonation on join, FR-14 welcome."""
from __future__ import annotations

import logging
import random
import time
from datetime import datetime, timedelta, UTC

from telegram import ChatMember, ChatMemberUpdated, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.error import TelegramError
from telegram.ext import CallbackQueryHandler, ChatMemberHandler, ContextTypes, MessageHandler, filters

from .. import enforce
from ..safety.impersonation import check_identity, hamming, photo_hash
from ..safety.text import name_signature
from ..utils import ST, delete_later, esc, full_name, is_group_admin, mention, refresh_admins, user_label

log = logging.getLogger(__name__)
SHIELD = "🛡"
DECOYS = ["🍌", "🚗", "⚽", "🎈", "🍕", "🐐", "🌽", "🎧"]


# --------------------------------------------------------------------------- membership helpers
def _is_in(cm: ChatMember) -> bool:
    if cm.status in (ChatMember.MEMBER, ChatMember.ADMINISTRATOR, ChatMember.OWNER):
        return True
    return cm.status == ChatMember.RESTRICTED and bool(getattr(cm, "is_member", False))


def join_source(upd: ChatMemberUpdated) -> tuple[str, str | None, str | None, int | None]:
    """How the member got in: (source, label, invite_link, invited_by_user_id).

    Tip: create one *named* invite link per campaign/KOL so the dashboard can attribute joins.
    """
    user = upd.new_chat_member.user
    if getattr(upd, "via_chat_folder_invite_link", False):
        return "folder", "chat folder link", None, None
    link = upd.invite_link
    if link is not None:
        source = "join_request" if getattr(upd, "via_join_request", False) else "invite_link"
        label = link.name or link.invite_link
        creator = link.creator.id if link.creator else None
        return source, label, link.invite_link, creator
    if getattr(upd, "via_join_request", False):
        return "join_request", None, None, None
    if upd.from_user and upd.from_user.id != user.id:
        return "added", full_name(upd.from_user), None, upd.from_user.id
    return "public", "group username / search", None, None


def join_change(upd: ChatMemberUpdated) -> str | None:
    was, now = _is_in(upd.old_chat_member), _is_in(upd.new_chat_member)
    if not was and now:
        return "join"
    if was and not now:
        return "leave"
    return None


# --------------------------------------------------------------------------- FR-3 impersonation
async def _photo_hash_for(context: ContextTypes.DEFAULT_TYPE, user_id: int) -> int | None:
    try:
        photos = await context.bot.get_user_profile_photos(user_id, limit=1)
        if not photos.total_count:
            return None
        smallest = photos.photos[0][0]
        f = await context.bot.get_file(smallest.file_id)
        data = await f.download_as_bytearray()
        return photo_hash(bytes(data))
    except TelegramError:
        return None


async def _admin_photo_hashes(context: ContextTypes.DEFAULT_TYPE) -> dict[int, int]:
    st = ST(context)
    if st.admin_photo_hashes and time.time() - st.admin_photos_at < 3600:
        return st.admin_photo_hashes
    admins = await refresh_admins(context)
    hashes = {}
    for uid, user in admins.items():
        if getattr(user, "is_bot", False):
            continue
        h = await _photo_hash_for(context, uid)
        if h is not None:
            hashes[uid] = h
    st.admin_photo_hashes, st.admin_photos_at = hashes, time.time()
    return hashes


async def check_impersonation(context: ContextTypes.DEFAULT_TYPE, user, *, with_photo: bool,
                              trigger: str, msg=None) -> bool:
    """Returns True if the user was flagged and actioned."""
    st = ST(context)
    cfg = st.settings
    if not cfg.get("impersonation.enabled", True) or st.is_trusted(user.id):
        return False
    if await is_group_admin(context, user.id):
        return False
    await refresh_admins(context)
    result = check_identity(user.id, user.first_name, user.last_name, user.username, st.protected(),
                            cfg.get("impersonation.keywords", []), float(cfg.get("impersonation.name_similarity", 0.85)))
    reasons = list(result.reasons)

    if with_photo and cfg.get("impersonation.check_photos", True) and not st.raid_active:
        mine = await _photo_hash_for(context, user.id)
        if mine is not None:
            limit = int(cfg.get("impersonation.photo_distance", 6))
            for admin_id, h in (await _admin_photo_hashes(context)).items():
                if admin_id != user.id and hamming(mine, h) <= limit:
                    admin = (st.admin_cache[1] if st.admin_cache else {}).get(admin_id)
                    reasons.append(f"profile photo copies admin {full_name(admin) if admin else admin_id}")
                    break

    st.db.set_name_sig(user.id, name_signature(user.first_name, user.last_name, user.username))
    if not reasons:
        return False

    name = full_name(user)
    if msg is not None:
        await enforce.delete(context, msg, "impersonation suspect", severity="high")
    # stop any pending captcha — this account is now under review
    pending = st.db.get_captcha(user.id)
    if pending:
        st.db.remove_captcha(user.id)
        try:
            await context.bot.delete_message(pending["chat_id"], pending["message_id"])
        except TelegramError:
            pass

    action = cfg.get("impersonation.action", "restrict")
    reason_txt = "; ".join(reasons)
    if action == "ban":
        await enforce.ban(context, user.id, name, f"impersonation: {reason_txt}", severity="high")
        outcome = "banned automatically"
    else:
        await enforce.mute(context, user.id, name, None, f"impersonation: {reason_txt}", severity="high")
        outcome = "restricted until an admin reviews"
    st.db.audit("impersonation", severity="high", target_id=user.id, target_name=name, reason=reason_txt,
                detail=trigger)
    rid = st.db.add_review("impersonation", target_id=user.id, target_name=name, excerpt=reason_txt)
    sent = await enforce.alert(
        context, "high",
        f"🎭 <b>Possible admin impersonation</b> ({esc(trigger)})\n"
        f"User: {user_label(user)}\nWhy: {esc(reason_txt)}\nAction: {outcome}",
        enforce.action_buttons(user.id, rid, ["trust", "ban", "kick", "dismiss"]))
    if sent:
        st.db.set_review_admin_msg(rid, sent.message_id)
    return True


# --------------------------------------------------------------------------- FR-1 captcha
def _build_challenge(mode: str, user_id: int) -> tuple[str, str, InlineKeyboardMarkup]:
    if mode == "math":
        a, b = random.randint(2, 9), random.randint(2, 9)
        answer = str(a + b)
        choices = {answer}
        while len(choices) < 4:
            choices.add(str(a + b + random.choice([-3, -2, -1, 1, 2, 3])))
        opts = list(choices)
        random.shuffle(opts)
        q = f"What is <b>{a} + {b}</b>? Tap the right answer"
    else:
        answer = SHIELD
        opts = random.sample(DECOYS, 3) + [SHIELD]
        random.shuffle(opts)
        q = f"Tap the <b>{SHIELD} shield</b>"
    kb = InlineKeyboardMarkup([[InlineKeyboardButton(o, callback_data=f"cap|{user_id}|{o}") for o in opts]])
    return q, answer, kb


async def start_captcha(context: ContextTypes.DEFAULT_TYPE, user) -> None:
    st = ST(context)
    cfg = st.settings
    raid = st.raid_active
    mode = cfg.get("raid.gate_mode", "math") if raid else cfg.get("join_gate.mode", "button")
    timeout = int(cfg.get("raid.timeout_seconds", 90) if raid else cfg.get("join_gate.timeout_seconds", 180))
    q, answer, kb = _build_challenge(mode, user.id)

    if not await enforce.mute(context, user.id, full_name(user), None, "awaiting join verification", audit=False):
        return  # bot lacks rights; don't trap the user
    try:
        m = await context.bot.send_message(
            cfg.group_chat_id,
            f"👋 {mention(user.id, user.first_name)}, welcome!\n"
            f"To keep bots and scammers out, please verify you're human: {q} within "
            f"<b>{timeout // 60 or 1} min</b>.",
            parse_mode=ParseMode.HTML, reply_markup=kb)
    except TelegramError as exc:
        log.warning("captcha send failed: %s", exc)
        await enforce.unmute(context, user.id, full_name(user), audit=False)
        return
    deadline = datetime.now(UTC) + timedelta(seconds=timeout)
    st.db.add_captcha(user.id, cfg.group_chat_id, m.message_id, answer, deadline)
    context.job_queue.run_once(captcha_timeout, timeout, data=user.id, name=f"cap:{user.id}")


async def captcha_timeout(context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = int(context.job.data)  # type: ignore[arg-type]
    st = ST(context)
    row = st.db.get_captcha(user_id)
    if not row:
        return
    st.db.remove_captcha(user_id)
    try:
        await context.bot.delete_message(row["chat_id"], row["message_id"])
    except TelegramError:
        pass
    urow = st.db.get_user(user_id)
    name = (urow["first_name"] if urow else None) or str(user_id)
    await enforce.kick(context, user_id, name, "did not verify in time")
    st.db.member_event(user_id, "gate_fail")


async def on_captcha(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    _, uid, choice = q.data.split("|", 2)
    uid = int(uid)
    st = ST(context)
    if q.from_user.id != uid:
        await q.answer("This button is for the new member only 🙂", show_alert=False)
        return
    row = st.db.get_captcha(uid)
    if not row:
        await q.answer("This check has expired.")
        return
    name = full_name(q.from_user)
    if choice == row["answer"]:
        st.db.remove_captcha(uid)
        await q.answer("✅ Verified — welcome!")
        await enforce.unmute(context, uid, name, audit=False)
        st.db.set_verified(uid, True)
        st.db.member_event(uid, "verified")
        if st.settings.get("join_gate.delete_captcha_after_pass", True):
            try:
                await q.message.delete()
            except TelegramError:
                pass
        await send_welcome(context, q.from_user)
        return

    wrong = st.db.captcha_wrong(uid)
    if wrong >= int(st.settings.get("join_gate.max_wrong_answers", 2)):
        st.db.remove_captcha(uid)
        await q.answer("❌ Verification failed.", show_alert=True)
        try:
            await q.message.delete()
        except TelegramError:
            pass
        await enforce.kick(context, uid, name, "failed join verification")
        st.db.member_event(uid, "gate_fail")
    else:
        await q.answer("❌ Wrong answer, try again.", show_alert=True)


# --------------------------------------------------------------------------- FR-14 welcome
async def send_welcome(context: ContextTypes.DEFAULT_TYPE, user) -> None:
    st = ST(context)
    cfg = st.settings
    if not cfg.get("welcome.enabled", True):
        return
    if st.raid_active and cfg.get("raid.skip_welcome", True):
        return
    text = cfg.get("welcome.message", "Welcome {mention}!").format(
        group=esc(cfg.group_name), mention=mention(user.id, user.first_name))
    buttons = [[InlineKeyboardButton("📜 Rules", callback_data="info|rules"),
                InlineKeyboardButton("🔎 Verify an admin", callback_data="info|admins")]]
    links = cfg.get("links", []) or []
    if links:
        buttons.append([InlineKeyboardButton(l["label"], url=l["url"]) for l in links[:2]])
    # keep only one welcome on screen
    if st.last_welcome_id:
        try:
            await context.bot.delete_message(cfg.group_chat_id, st.last_welcome_id)
        except TelegramError:
            pass
    try:
        m = await context.bot.send_message(cfg.group_chat_id, text, parse_mode=ParseMode.HTML,
                                           reply_markup=InlineKeyboardMarkup(buttons), disable_web_page_preview=True)
        st.last_welcome_id = m.message_id
        await delete_later(context, m.chat_id, m.message_id, int(cfg.get("welcome.delete_after_seconds", 300)))
    except TelegramError as exc:
        log.warning("welcome failed: %s", exc)


# --------------------------------------------------------------------------- member updates
async def on_member_update(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    st = ST(context)
    cfg = st.settings
    upd = update.chat_member
    if upd is None or upd.chat.id != cfg.group_chat_id:
        return
    change = join_change(upd)
    user = upd.new_chat_member.user
    if change == "leave":
        st.db.member_event(user.id, "leave")
        pending = st.db.get_captcha(user.id)
        if pending:
            st.db.remove_captcha(user.id)
            try:
                await context.bot.delete_message(pending["chat_id"], pending["message_id"])
            except TelegramError:
                pass
        return
    if change != "join":
        # name/username changes are re-checked when the member next posts (see guard.py)
        return

    st.db.upsert_user(user.id, user.username, user.first_name, user.last_name, user.language_code)
    st.db.member_event(user.id, "join")
    adder = upd.from_user
    added_by_admin = adder and adder.id != user.id and await is_group_admin(context, adder.id)
    source, label, link, inviter = join_source(upd)
    st.db.record_join(user.id, source, label, link, inviter, user.language_code)
    creator = upd.invite_link.creator if upd.invite_link else None
    if creator and not st.db.get_user(creator.id):
        st.db.upsert_user(creator.id, creator.username, creator.first_name, creator.last_name)

    # bots added by non-admins are removed (classic spam vector)
    if user.is_bot:
        if not added_by_admin:
            await enforce.kick(context, user.id, full_name(user), "bot added by a non-admin", severity="medium")
            await enforce.alert(context, "medium", f"🤖 Removed bot {user_label(user)} added by "
                                                   f"{user_label(adder) if adder else 'unknown'}")
        return

    # FR-9 raid detection
    if cfg.get("raid.enabled", True):
        burst = st.flood.record_join(int(cfg.get("raid.joins_threshold", 25)), int(cfg.get("raid.window_seconds", 60)))
        if burst or st.raid_active:
            newly = st.start_raid(int(cfg.get("raid.duration_minutes", 20)))
            st.raid_joins += 1
            if newly:
                st.db.member_event(None, "raid_start")
                st.db.audit("raid_mode_on", severity="high", reason="mass joins detected")
                await enforce.alert(
                    context, "high",
                    f"🌊 <b>Raid detected</b> — {cfg.get('raid.joins_threshold', 25)}+ joins in "
                    f"{cfg.get('raid.window_seconds', 60)}s.\nJoin gate tightened ({cfg.get('raid.gate_mode', 'math')} "
                    f"challenge, {cfg.get('raid.timeout_seconds', 90)}s), welcomes paused.\n"
                    f"Use /raid off to end early, or set kick_all_new_joins in config for lockdown.")

    if st.is_blacklisted(user.id):
        await enforce.ban(context, user.id, full_name(user), "blacklisted user rejoined", severity="high")
        await enforce.alert(context, "medium", f"⛔ Blacklisted user {user_label(user)} tried to join — banned.")
        return

    if st.raid_active and cfg.get("raid.kick_all_new_joins", False) and not added_by_admin:
        await enforce.kick(context, user.id, full_name(user), "raid lockdown")
        st.db.member_event(user.id, "gate_fail")
        return

    if await check_impersonation(context, user, with_photo=True, trigger="on join"):
        st.db.mark_joined(user.id, verified=False)
        return

    if cfg.get("join_gate.enabled", True) and not added_by_admin:
        st.db.mark_joined(user.id, verified=False)
        await start_captcha(context, user)
    else:
        st.db.mark_joined(user.id, verified=True)
        st.db.member_event(user.id, "verified")
        await send_welcome(context, user)


async def delete_service_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if ST(context).settings.get("join_gate.delete_service_messages", True):
        try:
            await update.effective_message.delete()
        except TelegramError:
            pass


async def restore_captchas(context: ContextTypes.DEFAULT_TYPE) -> None:
    """After a restart, re-arm timeouts for members who were mid-verification."""
    now = datetime.now(UTC)
    for row in ST(context).db.all_captchas():
        remaining = (datetime.fromisoformat(row["deadline"]) - now).total_seconds()
        context.job_queue.run_once(captcha_timeout, max(remaining, 1), data=row["user_id"],
                                   name=f"cap:{row['user_id']}")


def register(app, group_chat_id: int) -> None:
    app.add_handler(ChatMemberHandler(on_member_update, ChatMemberHandler.CHAT_MEMBER))
    app.add_handler(CallbackQueryHandler(on_captcha, pattern=r"^cap\|"))
    app.add_handler(MessageHandler(
        filters.Chat(group_chat_id) & (filters.StatusUpdate.NEW_CHAT_MEMBERS | filters.StatusUpdate.LEFT_CHAT_MEMBER),
        delete_service_message), group=-3)
