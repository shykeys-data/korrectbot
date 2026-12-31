"""FR-4 / FR-9 in-memory rate trackers (bounded, so memory stays flat in a 26K+ group)."""
from __future__ import annotations

import hashlib
import time
from collections import defaultdict, deque

from .text import fold


def text_hash(text: str) -> str:
    norm = " ".join(fold(text).split())
    return hashlib.sha1(norm.encode("utf-8"), usedforsecurity=False).hexdigest()[:16]  # fingerprint, not security


class FloodTracker:
    def __init__(self):
        self.msgs: dict[int, deque] = defaultdict(lambda: deque(maxlen=50))
        self.stickers: dict[int, deque] = defaultdict(lambda: deque(maxlen=20))
        self.user_texts: dict[int, deque] = defaultdict(lambda: deque(maxlen=20))
        self.global_texts: dict[str, dict[int, float]] = {}
        self.global_msg_ids: dict[str, dict[int, list[int]]] = {}
        self.joins: deque = deque(maxlen=2000)
        self._last_gc = time.time()

    # -- per-user rate -----------------------------------------------------
    def hit_rate(self, user_id: int, limit: int, seconds: int, now: float | None = None) -> bool:
        now = now or time.time()
        q = self.msgs[user_id]
        q.append(now)
        recent = sum(1 for t in q if now - t <= seconds)
        return recent > limit

    def hit_sticker(self, user_id: int, limit: int, seconds: int, now: float | None = None) -> bool:
        now = now or time.time()
        q = self.stickers[user_id]
        q.append(now)
        return sum(1 for t in q if now - t <= seconds) > limit

    # -- repeated text -----------------------------------------------------
    def hit_repeat(self, user_id: int, text: str, count: int, seconds: int, now: float | None = None) -> bool:
        now = now or time.time()
        h = text_hash(text)
        q = self.user_texts[user_id]
        q.append((h, now))
        return sum(1 for hh, t in q if hh == h and now - t <= seconds) >= count

    def hit_cross_user(self, user_id: int, text: str, users: int, seconds: int,
                       now: float | None = None, msg_id: int | None = None) -> set[int]:
        """Returns the set of users who posted the same text (if >= users), else empty set.
        Message IDs are remembered so the earlier copies can be deleted too (see message_ids())."""
        now = now or time.time()
        self._gc(now, seconds)
        h = text_hash(text)
        bucket = self.global_texts.setdefault(h, {})
        bucket[user_id] = now
        if msg_id is not None:
            self.global_msg_ids.setdefault(h, {}).setdefault(user_id, []).append(msg_id)
        active = {u for u, t in bucket.items() if now - t <= seconds}
        return active if len(active) >= users else set()

    def message_ids(self, text: str) -> dict[int, list[int]]:
        return self.global_msg_ids.pop(text_hash(text), {})

    # -- joins (raid) ------------------------------------------------------
    def record_join(self, threshold: int, seconds: int, now: float | None = None) -> bool:
        now = now or time.time()
        self.joins.append(now)
        return sum(1 for t in self.joins if now - t <= seconds) >= threshold

    def _gc(self, now: float, seconds: int) -> None:
        if now - self._last_gc < 60:
            return
        self._last_gc = now
        for h in list(self.global_texts):
            bucket = {u: t for u, t in self.global_texts[h].items() if now - t <= max(seconds, 600)}
            if bucket:
                self.global_texts[h] = bucket
            else:
                del self.global_texts[h]
                self.global_msg_ids.pop(h, None)
        for store in (self.msgs, self.stickers, self.user_texts):
            if len(store) > 5000:
                stale = [u for u, q in store.items() if not q or now - (q[-1] if not isinstance(q[-1], tuple)
                                                                         else q[-1][1]) > 3600]
                for u in stale:
                    del store[u]
