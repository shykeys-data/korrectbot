"""Keeps the bot token out of logs and admin error alerts.

httpx and python-telegram-bot put the full request URL (…/bot<TOKEN>/sendMessage) into some exception
messages, so a traceback can leak the token to anyone who reads the logs or the admin chat.
"""
from __future__ import annotations

import logging
import re

# Telegram bot tokens look like 123456789:AA...  (numeric id, colon, 30+ url-safe chars)
_TOKEN_RE = re.compile(r"(?<!\d)\d{5,}:[A-Za-z0-9_-]{30,}")


def redact(text: str, *secrets: str) -> str:
    """Replace known secrets and anything shaped like a bot token with a placeholder."""
    for secret in secrets:
        if secret and len(secret) >= 6:
            text = text.replace(secret, "[REDACTED]")
    return _TOKEN_RE.sub("[REDACTED_TOKEN]", text)


class RedactingFormatter(logging.Formatter):
    """A Formatter that scrubs secrets from the final line, including any traceback text."""

    def __init__(self, fmt: str | None = None, secrets: tuple[str, ...] = ()) -> None:
        super().__init__(fmt)
        self.secrets = secrets

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record), *self.secrets)


def install(secrets: tuple[str, ...], level: int, fmt: str) -> None:
    """Configure root logging so every handler writes through the redacting formatter."""
    logging.basicConfig(format=fmt, level=level)
    for handler in logging.getLogger().handlers:
        handler.setFormatter(RedactingFormatter(fmt, secrets))
