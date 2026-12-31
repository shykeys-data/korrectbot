"""Background jobs: safety reminders (FR-14), feed refresh (FR-2), raid watcher (FR-9), daily digest (FR-15)."""
from __future__ import annotations

import logging
from datetime import datetime, time as dtime, UTC

from telegram.constants import ParseMode
from telegram.error import TelegramError
from telegram.ext import Application, ContextTypes

from . import enforce
from .handlers.joingate import restore_captchas
from .state import State
from .utils import ST, refresh_admins

log = logging.getLogger(__name__)
REMINDER_PREFIX = "reminder:"


async def send_reminder(context: ContextTypes.DEFAULT_TYPE) -> None:
    st = ST(context)
    msgs = st.settings.get("reminders.messages", []) or []
    if not msgs or st.raid_active:
        return
    idx = context.bot_data.get("reminder_idx", 0) % len(msgs)
    context.bot_data["reminder_idx"] = idx + 1
    prev = context.bot_data.get("last_reminder_id")
    try:
        if prev:
            await context.bot.delete_message(st.settings.group_chat_id, prev)
    except TelegramError:
        pass
    try:
        m = await context.bot.send_message(st.settings.group_chat_id, msgs[idx], parse_mode=ParseMode.HTML,
                                           disable_web_page_preview=True)
        context.bot_data["last_reminder_id"] = m.message_id
    except TelegramError as exc:
        log.warning("reminder failed: %s", exc)


def schedule_reminders(app: Application) -> None:
    st: State = app.bot_data["state"]
    for job in app.job_queue.jobs():
        if job.name and job.name.startswith(REMINDER_PREFIX):
            job.schedule_removal()
    if not st.settings.get("reminders.enabled", True):
        return
    for t in st.settings.get("reminders.times", []) or []:
        hh, mm = (int(x) for x in str(t).split(":"))
        app.job_queue.run_daily(send_reminder, dtime(hh, mm, tzinfo=st.settings.tz), name=f"{REMINDER_PREFIX}{t}")


async def refresh_feeds(context: ContextTypes.DEFAULT_TYPE) -> None:
    st = ST(context)
    counts = await st.feeds.refresh(st.settings.get("feeds.sources", []) or [],
                                    datetime.now(UTC).isoformat(timespec="minutes"))
    st.rebuild_lists()
    log.info("Phishing feeds refreshed: %s (total %d)", counts, len(st.feeds.domains))


async def raid_watch(context: ContextTypes.DEFAULT_TYPE) -> None:
    st = ST(context)
    was = context.bot_data.get("raid_was_on", False)
    now = st.raid_active
    if was and not now:
        st.db.member_event(None, "raid_end")
        st.db.audit("raid_mode_off", reason="calm restored")
        await enforce.alert(context, "medium", f"✅ Raid mode ended. Joins during raid: {st.raid_joins}.")
    context.bot_data["raid_was_on"] = now


async def daily_digest(context: ContextTypes.DEFAULT_TYPE) -> None:
    from .handlers.info import summary_text
    st = ST(context)
    if st.settings.admin_log_chat_id:
        try:
            await context.bot.send_message(st.settings.admin_log_chat_id, summary_text(st, 1),
                                           parse_mode=ParseMode.HTML, disable_web_page_preview=True)
        except TelegramError as exc:
            log.warning("digest failed: %s", exc)


async def admin_refresh(context: ContextTypes.DEFAULT_TYPE) -> None:
    await refresh_admins(context, force=True)


def setup_jobs(app: Application) -> None:
    st = app.bot_data["state"]
    jq = app.job_queue
    jq.run_once(restore_captchas, 2)
    jq.run_once(admin_refresh, 1)
    hours = float(st.settings.get("feeds.refresh_hours", 6) or 6)
    jq.run_repeating(refresh_feeds, interval=hours * 3600, first=10, name="feeds")
    jq.run_repeating(raid_watch, interval=30, first=30, name="raid_watch")
    jq.run_repeating(admin_refresh, interval=600, first=600, name="admins")
    jq.run_daily(daily_digest, dtime(23, 55, tzinfo=st.settings.tz), name="digest")
    schedule_reminders(app)
