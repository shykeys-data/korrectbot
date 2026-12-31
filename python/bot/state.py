"""Runtime state shared by all handlers (stored in application.bot_data['state'])."""
from __future__ import annotations

from typing import TYPE_CHECKING

import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, UTC

if TYPE_CHECKING:
    from telegram import User

from .config import Settings
from .db import Database
from .safety.flood import FloodTracker
from .safety.impersonation import Protected
from .safety.links import FeedStore, LinkChecker
from .safety.text import skeleton


@dataclass
class State:
    settings: Settings
    db: Database
    feeds: FeedStore
    links: LinkChecker | None = None
    flood: FloodTracker = field(default_factory=FloodTracker)
    raid_until: datetime | None = None
    raid_manual: bool = False
    raid_joins: int = 0
    admin_cache: tuple[float, dict[int, User]] | None = None   # (ts, {user_id: ChatMember.user})
    admin_photo_hashes: dict[int, int] = field(default_factory=dict)
    admin_photos_at: float = 0
    notice_last: dict[int, float] = field(default_factory=dict)
    last_alert_dm: float = 0
    last_welcome_id: int | None = None
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self):
        if self.links is None:
            self.links = LinkChecker({}, feed_domains=self.feeds.domains)
        self.rebuild_lists()

    # -- lists ---------------------------------------------------------------
    def rebuild_lists(self) -> None:
        self.links.update(
            self.settings.get("links_policy", {}),
            self.db.list_values("allow_domain"),
            self.db.list_values("block_domain"),
            self.feeds.domains,
        )

    def banned_words(self) -> list[str]:
        return list(self.settings.get("content.banned_words", [])) + self.db.list_values("word")

    def is_trusted(self, user_id: int) -> bool:
        return self.db.in_list("trusted_user", str(user_id))

    def is_blacklisted(self, user_id: int) -> bool:
        return self.db.in_list("blacklisted_user", str(user_id))

    # -- raid ----------------------------------------------------------------
    @property
    def raid_active(self) -> bool:
        if self.raid_manual:
            return True
        return self.raid_until is not None and datetime.now(UTC) < self.raid_until

    def start_raid(self, minutes: int, manual: bool = False) -> bool:
        """Returns True if raid mode was newly switched on."""
        was = self.raid_active
        self.raid_until = datetime.now(UTC) + timedelta(minutes=minutes)
        self.raid_manual = self.raid_manual or manual
        if not was:
            self.raid_joins = 0
        return not was

    def stop_raid(self) -> None:
        self.raid_until = None
        self.raid_manual = False

    # -- impersonation targets ----------------------------------------------
    def protected(self) -> list[Protected]:
        out: list[Protected] = []
        admins = self.admin_cache[1] if self.admin_cache else {}
        seen_usernames = set()
        for uid, user in admins.items():
            if getattr(user, "is_bot", False):
                continue
            names = [skeleton(user.first_name or ""), skeleton(user.username or ""),
                     skeleton(f"{user.first_name or ''}{user.last_name or ''}")]
            seen_usernames.add((user.username or "").lower())
            out.append(Protected(uid, [n for n in names if n]))
        for p in self.settings.get("protected_admins", []) or []:
            uname = (p.get("username") or "").lower()
            if uname in seen_usernames:
                continue
            # configured admin not (yet) seen in the live admin list: protect by name only
            out.append(Protected(None, [n for n in (skeleton(p.get("username", "")), skeleton(p.get("name", ""))) if n]))
        return out

    def notice_allowed(self, user_id: int) -> bool:
        cooldown = int(self.settings.get("notices.per_user_cooldown_seconds", 60))
        now = time.time()
        if now - self.notice_last.get(user_id, 0) < cooldown:
            return False
        self.notice_last[user_id] = now
        if len(self.notice_last) > 5000:
            self.notice_last = {u: t for u, t in self.notice_last.items() if now - t < cooldown}
        return True
