"""KorrectBot — entry point.   Run:  python -m bot.main"""
from __future__ import annotations

import html
import logging
import time
import traceback
from pathlib import Path

from telegram import BotCommand, BotCommandScopeAllChatAdministrators, BotCommandScopeDefault, Update
from telegram.constants import ParseMode
from telegram.ext import AIORateLimiter, Application, ContextTypes

from .config import VERSION, load_settings
from .dashboard import start_dashboard
from .db import Database
from .handlers import guard, info, joingate, lists, moderation, review
from .jobs import setup_jobs
from .redact import install as install_log_redaction
from .redact import redact
from .safety.links import FeedStore
from .state import State

log = logging.getLogger("korrectbot")

MEMBER_COMMANDS = [
    BotCommand("rules", "Community rules"),
    BotCommand("admins", "See the real admin team"),
    BotCommand("verify", "Check if someone is a real admin"),
    BotCommand("report", "Reply to a message to report it"),
    BotCommand("help", "What this bot does"),
]
ADMIN_COMMANDS = MEMBER_COMMANDS + [
    BotCommand("warn", "Warn a member"), BotCommand("mute", "Mute (e.g. /mute 2h)"),
    BotCommand("unmute", "Unmute"), BotCommand("kick", "Remove a member"), BotCommand("ban", "Ban a member"),
    BotCommand("unban", "Unban"), BotCommand("reviews", "Open review queue"), BotCommand("stats", "Safety & activity report"),
    BotCommand("dau", "Daily active members"), BotCommand("userstats", "Member profile & activity"),
    BotCommand("history", "Member moderation history"), BotCommand("export", "Export audit log / members CSV"),
    BotCommand("lists", "Allow/block lists"), BotCommand("raid", "Raid mode on/off"), BotCommand("status", "Bot health"),
]


async def post_init(app: Application) -> None:
    await app.bot.set_my_commands(MEMBER_COMMANDS, scope=BotCommandScopeDefault())
    await app.bot.set_my_commands(ADMIN_COMMANDS, scope=BotCommandScopeAllChatAdministrators())
    me = await app.bot.get_me()
    log.info("KorrectBot v%s running as @%s", VERSION, me.username)


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    log.error("Unhandled error", exc_info=context.error)
    st: State | None = context.bot_data.get("state")
    if not st or not st.settings.admin_log_chat_id:
        return
    last = context.bot_data.get("last_error_alert", 0)
    if time.time() - last < 300:          # at most one error alert per 5 minutes
        return
    context.bot_data["last_error_alert"] = time.time()
    err = context.error
    tb = redact("".join(traceback.format_exception(None, err, err.__traceback__ if err else None)),
                st.settings.token, st.settings.dashboard_token)[-1500:]
    try:
        await context.bot.send_message(st.settings.admin_log_chat_id,
                                       f"🐞 <b>Bot error</b>\n<pre>{html.escape(tb)}</pre>", parse_mode=ParseMode.HTML)
    except Exception as exc:  # noqa: BLE001 - alerting must never crash the error handler
        log.debug("could not send error alert: %s", redact(str(exc), st.settings.token))


def build_app() -> Application:
    settings = load_settings()
    install_log_redaction((settings.token, settings.dashboard_token),
                          getattr(logging, settings.log_level.upper(), logging.INFO),
                          "%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    db = Database(settings.db_path, settings.tz)
    feeds = FeedStore(str(Path(settings.db_path).with_name("phishing_feeds.json")))
    state = State(settings=settings, db=db, feeds=feeds)

    builder = Application.builder().token(settings.token)
    if settings.api_base != "https://api.telegram.org":   # self-hosted Bot API server, or a fake one in tests
        builder = builder.base_url(f"{settings.api_base}/bot").base_file_url(f"{settings.api_base}/file/bot")
    app = (builder
           .rate_limiter(AIORateLimiter(max_retries=3))      # respects Telegram flood limits
           .concurrent_updates(True)
           .post_init(post_init).build())
    app.bot_data["state"] = state

    joingate.register(app, settings.group_chat_id)
    guard.register(app, settings.group_chat_id)
    moderation.register(app)
    lists.register(app)
    review.register(app)
    info.register(app)
    app.add_error_handler(on_error)
    setup_jobs(app)

    if settings.dashboard_token and len(settings.dashboard_token) < 24:
        log.warning("DASHBOARD_TOKEN is short; use a long random value (e.g. `openssl rand -hex 32`).")
    start_dashboard(settings)   # always on: serves /health; pages need DASHBOARD_TOKEN
    return app


def main() -> None:
    app = build_app()
    # chat_member updates are required for the join gate & join-source analytics
    app.run_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=False)


if __name__ == "__main__":
    main()
