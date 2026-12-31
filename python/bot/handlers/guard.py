"""The message pipeline: every group message (and every edit) is checked here before anything else.

FR-2 link filter · FR-3 impersonation on name change · FR-4 spam/flood · FR-5 content filters
FR-8 probation · FR-10 lists · plus activity/language stats for the dashboard (FR-15).
"""
from __future__ import annotations

import logging

from telegram import MessageEntity, Update
from telegram.constants import MessageOriginType
from telegram.error import TelegramError
from telegram.ext import ApplicationHandlerStop, ContextTypes, MessageHandler, filters

from .. import enforce
from ..safety.lang import detect
from ..safety.links import HIGH, MEDIUM, Verdict, safe_browsing_flags
from ..safety.text import count_emojis, extract_urls, name_signature, phrase_hit, word_hit
from ..utils import ST, esc, excerpt, full_name, is_group_admin, user_label
from .joingate import check_impersonation

log = logging.getLogger(__name__)
MEDIA_ATTRS = ("photo", "video", "document", "animation", "audio", "voice", "video_note", "contact", "location",
               "venue", "poll", "story")


# --------------------------------------------------------------------------- stats (runs first, never blocks)
async def track(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.message
    if not msg or not msg.from_user or msg.from_user.is_bot:
        return
    st = ST(context)
    u = msg.from_user
    st.db.upsert_user(u.id, u.username, u.first_name, u.last_name, u.language_code)
    st.db.count_message(u.id, detect(msg.text or msg.caption or ""))


# --------------------------------------------------------------------------- helpers
def collect_urls(msg) -> list[str]:
    urls: list[str] = []
    for ents, text in ((msg.entities, msg.text), (msg.caption_entities, msg.caption)):
        if not text:
            continue
        for e in ents or []:
            if e.type == MessageEntity.TEXT_LINK and e.url:
                urls.append(e.url)                       # hidden link behind text
            elif e.type == MessageEntity.URL:
                urls.append(msg.parse_entity(e) if text is msg.text else msg.parse_caption_entity(e))
        urls.extend(extract_urls(text))                  # also catches "example[.]com"-style obfuscation
    if msg.reply_markup and getattr(msg.reply_markup, "inline_keyboard", None):
        for row in msg.reply_markup.inline_keyboard:     # URL buttons on forwarded bot posts
            for b in row:
                if b.url:
                    urls.append(b.url)
    seen, out = set(), []
    for u in urls:
        key = u.lower().split("://", 1)[-1].removeprefix("www.").rstrip("/")
        if key not in seen:
            seen.add(key)
            out.append(u)
    return out[:20]


def _rank(v: Verdict) -> int:
    return {"blacklist": 5, "lookalike": 5, "unsafe": 5, "promo": 3, "referral": 3, "invite": 3,
            "unknown": 1, "allow": 0}[v.kind]


# --------------------------------------------------------------------------- main guard
async def guard(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    st = ST(context)
    cfg = st.settings
    msg = update.effective_message
    edited = update.edited_message is not None
    if msg is None or msg.chat_id != cfg.group_chat_id:
        return

    # Messages posted "as a channel" (not the group itself / linked channel auto-forward)
    if msg.sender_chat and msg.sender_chat.id != msg.chat_id and not msg.is_automatic_forward:
        if cfg.get("flood.block_channel_forwards", True):
            await enforce.delete(context, msg, "posting as a channel", severity="medium", audit=False)
            st.db.audit("delete", severity="medium", target_id=msg.sender_chat.id,
                        target_name=msg.sender_chat.title, reason="posting as a channel", detail=excerpt(msg))
            raise ApplicationHandlerStop
        return

    user = msg.from_user
    if not user or user.is_bot or msg.is_automatic_forward:
        return
    if await is_group_admin(context, user.id) or st.is_trusted(user.id):
        return
    name = full_name(user)

    # FR-10 user blacklist
    if st.is_blacklisted(user.id):
        await enforce.delete(context, msg, "blacklisted user", severity="high")
        await enforce.ban(context, user.id, name, "blacklisted user", severity="high")
        raise ApplicationHandlerStop

    # FR-3 re-check identity when name/username changed since last check
    row = st.db.get_user(user.id)
    sig = name_signature(user.first_name, user.last_name, user.username)
    if row is None or row["name_sig"] != sig:
        changed = row is not None and row["name_sig"] is not None
        if await check_impersonation(context, user, with_photo=changed, msg=msg,
                                     trigger="name changed" if changed else "first message"):
            raise ApplicationHandlerStop

    probation = cfg.get("probation.enabled", True) and st.db.in_probation(
        user.id, int(cfg.get("probation.hours", 24)), int(cfg.get("probation.messages", 10)),
        cfg.get("probation.end_when", "both"))
    text = msg.text or msg.caption or ""

    # ---------------------------------------------------------------- FR-4 rate limit
    if not edited and st.flood.hit_rate(user.id, int(cfg.get("flood.messages", 7)), int(cfg.get("flood.seconds", 10))):
        await enforce.delete(context, msg, "flooding", severity="medium")
        outcome = await enforce.spam_escalate(context, user.id, name, "flooding")
        await enforce.notice(context, user.id, name, f"slow down please — {outcome}.")
        raise ApplicationHandlerStop

    # ---------------------------------------------------------------- FR-2 / FR-5 links
    urls = collect_urls(msg)
    if urls:
        verdicts = [st.links.check(u) for u in urls]
        unknown = [v.url for v in verdicts if v.kind == "unknown"]
        if unknown and cfg.safe_browsing_key:
            for flagged in await safe_browsing_flags(cfg.safe_browsing_key, unknown):
                for v in verdicts:
                    if v.url == flagged:
                        v.kind, v.severity, v.reason = "unsafe", HIGH, "flagged by Google Safe Browsing"
        worst = max(verdicts, key=_rank)
        if worst.kind != "allow":
            if await _handle_link(context, msg, user, name, worst, probation):
                raise ApplicationHandlerStop

    # ---------------------------------------------------------------- FR-5 scam phrases
    if text:
        hit = phrase_hit(text, cfg.get("content.scam_phrases", []) or [])
        if hit:
            await enforce.delete(context, msg, f"scam phrase: {hit}", severity="medium")
            outcome = ""
            if probation:
                outcome = await enforce.warn(context, user.id, name, f"scam-style message ('{hit}')",
                                             severity="medium", announce=False)
            rid = st.db.add_review("alert", target_id=user.id, target_name=name, excerpt=text)
            sent = await enforce.alert(
                context, "medium",
                f"🎣 <b>Scam-style message removed</b>\nUser: {user_label(user)}"
                f"{' (new member)' if probation else ''}\nMatched: <code>{esc(hit)}</code>\n"
                f"Message: <i>{esc(text[:300])}</i>{chr(10) + 'Outcome: ' + esc(outcome) if outcome else ''}",
                enforce.action_buttons(user.id, rid, ["warn", "mute24", "ban", "dismiss"]))
            if sent:
                st.db.set_review_admin_msg(rid, sent.message_id)
            await enforce.notice(context, user.id, name,
                                 "your message was removed for safety. 🛡 Remember: admins NEVER DM first.")
            raise ApplicationHandlerStop

        # ------------------------------------------------------------ FR-5 banned words / regex
        bad = word_hit(text, st.banned_words())
        if bad:
            await enforce.delete(context, msg, "banned word", severity="low")
            if cfg.get("content.banned_words_action", "delete") == "warn":
                await enforce.warn(context, user.id, name, "inappropriate language")
            else:
                await enforce.notice(context, user.id, name, "please keep it respectful — message removed.")
            raise ApplicationHandlerStop

    if edited:
        return  # edits are only re-checked for links/scams/words (common trick: post clean, edit in a link)

    # ---------------------------------------------------------------- FR-4 mass mentions
    ents = list(msg.entities or []) + list(msg.caption_entities or [])
    mentions = sum(1 for e in ents if e.type in (MessageEntity.MENTION, MessageEntity.TEXT_MENTION))
    if mentions > int(cfg.get("flood.max_mentions", 5)):
        await enforce.delete(context, msg, f"mass mention ({mentions})", severity="medium")
        outcome = await enforce.spam_escalate(context, user.id, name, "mass-tagging")
        await enforce.notice(context, user.id, name, f"mass-tagging isn't allowed — {outcome}.")
        raise ApplicationHandlerStop

    # ---------------------------------------------------------------- FR-4 emoji flood
    if text and count_emojis(text) > int(cfg.get("flood.max_emojis", 15)):
        await enforce.delete(context, msg, "emoji flood", severity="low")
        await enforce.notice(context, user.id, name, "too many emojis in one message — please tone it down 🙂")
        raise ApplicationHandlerStop

    # ---------------------------------------------------------------- FR-4 sticker / GIF flood
    if msg.sticker or msg.animation:
        if st.flood.hit_sticker(user.id, int(cfg.get("flood.sticker_limit", 4)), int(cfg.get("flood.sticker_seconds", 30))):
            await enforce.delete(context, msg, "sticker/GIF flood", severity="low")
            outcome = await enforce.spam_escalate(context, user.id, name, "sticker flood")
            await enforce.notice(context, user.id, name, f"sticker flood — {outcome}.")
            raise ApplicationHandlerStop

    # ---------------------------------------------------------------- forwards
    origin = msg.forward_origin
    if origin is not None:
        from_channel = origin.type == MessageOriginType.CHANNEL
        own_channel = from_channel and (getattr(getattr(origin, "chat", None), "username", "") or "").lower() == \
            (cfg.get("group.news_channel", "") or "").lower()
        if (from_channel and not own_channel and cfg.get("flood.block_channel_forwards", True)) or \
                (probation and cfg.get("probation.block_forwards", True) and not own_channel):
            await enforce.delete(context, msg, "forwarded content" + (" (probation)" if probation else ""))
            await enforce.notice(context, user.id, name, "forwards from other channels aren't allowed here.")
            raise ApplicationHandlerStop

    # ---------------------------------------------------------------- FR-8 probation media
    if probation and cfg.get("probation.block_media", True) and any(getattr(msg, a, None) for a in MEDIA_ATTRS):
        await enforce.delete(context, msg, "media during probation")
        await enforce.notice(context, user.id, name,
                             f"new members can share media after their first {cfg.get('probation.hours', 24)}h. "
                             "Text is fine! 🙂")
        raise ApplicationHandlerStop

    # ---------------------------------------------------------------- FR-4 repeated messages
    if text and len(text.strip()) >= 2:
        if st.flood.hit_repeat(user.id, text, int(cfg.get("flood.repeat_count", 3)), int(cfg.get("flood.repeat_seconds", 120))):
            await enforce.delete(context, msg, "repeated message", severity="low")
            outcome = await enforce.spam_escalate(context, user.id, name, "repeating the same message")
            await enforce.notice(context, user.id, name, f"please don't repeat messages — {outcome}.")
            raise ApplicationHandlerStop

        if len(text) >= int(cfg.get("flood.cross_user_min_length", 15)):
            group = st.flood.hit_cross_user(user.id, text, int(cfg.get("flood.cross_user_repeat", 3)),
                                            int(cfg.get("flood.cross_user_seconds", 300)), msg_id=msg.message_id)
            if group:
                await _coordinated_spam(context, text, group)
                raise ApplicationHandlerStop

    # passed every check
    st.db.bump_msg_count(user.id)


async def _handle_link(context, msg, user, name: str, v: Verdict, probation: bool) -> bool:
    """Returns True if the message was actioned."""
    st = ST(context)
    cfg = st.settings
    text = msg.text or msg.caption or ""

    if v.severity == HIGH:
        await enforce.delete(context, msg, v.reason, severity="high")
        if probation:
            await enforce.ban(context, user.id, name, f"phishing link from new account: {v.host}", severity="high")
            outcome = "banned (new account posting a phishing link)"
        else:
            outcome = await enforce.warn(context, user.id, name, "dangerous link", severity="high", announce=False)
        rid = st.db.add_review("alert", target_id=user.id, target_name=name, excerpt=text, domain=v.host)
        sent = await enforce.alert(
            context, "high",
            f"🪝 <b>Dangerous link removed</b> — {esc(v.reason)}\nUser: {user_label(user)}\n"
            f"Link: <code>{esc(v.url[:200])}</code>\nOutcome: {esc(outcome)}",
            enforce.action_buttons(user.id, rid, ["ban", "kick", "blockdom", "dismiss"]))
        if sent:
            st.db.set_review_admin_msg(rid, sent.message_id)
        await enforce.notice(context, user.id, name,
                             "that link was removed — it is NOT one of our official links. 🛡 Only use the links in /rules.")
        return True

    if v.severity == MEDIUM:
        await enforce.delete(context, msg, v.reason, severity="medium")
        await enforce.warn(context, user.id, name, v.reason, severity="medium", announce=False)
        await enforce.notice(context, user.id, name,
                             "promotions, referral codes and invite links aren't allowed here (warning added).")
        return True

    # unknown link
    policy = cfg.get("links_policy.unknown_links_probation", "quarantine") if probation else \
        cfg.get("links_policy.unknown_links_established", "allow")
    if policy == "allow":
        return False
    await enforce.delete(context, msg, "unknown link" + (" (probation)" if probation else ""), audit=False)
    if policy == "quarantine":
        st.db.audit("quarantine", target_id=user.id, target_name=name, reason=f"unknown link: {v.host}",
                    detail=text)
        rid = st.db.add_review("quarantine", target_id=user.id, target_name=name, excerpt=text, domain=v.host)
        sent = await enforce.alert(
            context, "low",
            f"🔍 <b>Link held for review</b>{' (new member)' if probation else ''}\nUser: {user_label(user)}\n"
            f"Domain: <code>{esc(v.host)}</code>\nMessage: <i>{esc(text[:300])}</i>",
            enforce.action_buttons(user.id, rid, ["allowdom", "blockdom", "ban", "dismiss"]))
        if sent:
            st.db.set_review_admin_msg(rid, sent.message_id)
        await enforce.notice(context, user.id, name,
                             "new members can't post links yet — your link was sent to the admins for review.")
    else:
        st.db.audit("delete", target_id=user.id, target_name=name, reason="unknown link (probation)", detail=text)
        await enforce.notice(context, user.id, name, "new members can't post links yet.")
    return True


async def _coordinated_spam(context, text: str, users: set[int]) -> None:
    st = ST(context)
    gid = st.settings.group_chat_id
    ids = st.flood.message_ids(text)
    names = []
    for uid in users:
        if await is_group_admin(context, uid) or st.is_trusted(uid):
            continue
        for mid in ids.get(uid, []):
            try:
                await context.bot.delete_message(gid, mid)
            except TelegramError:
                pass
        row = st.db.get_user(uid)
        nm = (row["first_name"] if row else None) or str(uid)
        names.append(f"{esc(nm)} (<code>{uid}</code>)")
        st.db.audit("delete", severity="high", target_id=uid, target_name=nm, reason="coordinated spam", detail=text)
        await enforce.spam_escalate(context, uid, nm, "coordinated spam")
    await enforce.alert(
        context, "high",
        f"🧟 <b>Coordinated spam</b> — the same message from {len(users)} accounts was removed and the "
        f"accounts muted.\nAccounts: {', '.join(names)}\nText: <i>{esc(text[:300])}</i>")


def register(app, group_chat_id: int) -> None:
    chat = filters.Chat(group_chat_id)
    app.add_handler(MessageHandler(chat & filters.UpdateType.MESSAGE & ~filters.StatusUpdate.ALL, track), group=-2)
    app.add_handler(MessageHandler(chat & filters.UpdateType.MESSAGES & ~filters.StatusUpdate.ALL, guard), group=-1)
