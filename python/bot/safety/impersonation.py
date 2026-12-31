"""FR-3 impersonation detection (pure logic; photo download happens in the handler).

Signals:
  • name/username closely resembles a protected admin (look-alike characters folded first)
  • name/username contains a staff keyword (your brand / admin / support / official ...)
    — matched at the start or end of a word so "badminton" is NOT flagged
  • profile photo is (nearly) identical to an admin's photo (perceptual hash)
"""
from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from .text import fold, skeleton

_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def tokens(text: str) -> list[str]:
    text = _CAMEL.sub(" ", text or "")
    return [t for t in re.split(r"[^a-z0-9]+", fold(text)) if t]


@dataclass
class Protected:
    user_id: int | None
    names: list[str] = field(default_factory=list)   # skeletons of display names / usernames


@dataclass
class IdentityResult:
    reasons: list[str]
    similar_to: str | None = None

    @property
    def suspicious(self) -> bool:
        return bool(self.reasons)


def keyword_hits(text: str, keywords: list[str]) -> list[str]:
    hits = []
    toks = tokens(text)
    joined = "".join(toks)
    for kw in keywords:
        k = skeleton(kw)
        if not k:
            continue
        for t in toks:
            if t == k or t.startswith(k) or t.endswith(k):
                hits.append(kw)
                break
        else:
            # multi-word keywords like "customer care" written as "customercare"
            if len(k) >= 8 and k in joined:
                hits.append(kw)
    return hits


def similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def check_identity(user_id: int, first: str | None, last: str | None, username: str | None,
                   protected: list[Protected], keywords: list[str], threshold: float = 0.85) -> IdentityResult:
    if any(p.user_id == user_id for p in protected):
        return IdentityResult([])              # the real admin
    reasons: list[str] = []
    similar_to = None
    full =f"{first or ''} {last or ''}".strip()
    candidates = [c for c in (skeleton(full), skeleton(username or ""), skeleton(first or "")) if len(c) >= 3]

    for p in protected:
        for pname in p.names:
            if len(pname) < 5:      # very short names ("Moh") are too common to match on alone
                continue
            for c in candidates:
                close = similarity(c, pname) >= threshold
                # "jane_doe_support" contains "janedoe"; only for distinctive names (>=6 chars)
                contains = len(pname) >= 6 and pname in c
                if close or contains:
                    similar_to = pname
                    reasons.append(f"name looks like admin '{pname}'")
                    break
            if similar_to:
                break
        if similar_to:
            break

    kw = sorted(set(keyword_hits(full, keywords) + keyword_hits(username or "", keywords)))
    if kw:
        reasons.append("name contains " + ", ".join(f"'{k}'" for k in kw))
    return IdentityResult(reasons, similar_to)


# --------------------------------------------------------------------------- photos
def photo_hash(image_bytes: bytes) -> int | None:
    """64-bit difference hash. Returns None if Pillow is missing or the image is unreadable."""
    try:
        from PIL import Image
    except ImportError:
        return None
    try:
        img = Image.open(io.BytesIO(image_bytes)).convert("L").resize((9, 8))
    except Exception:  # noqa: BLE001
        return None
    px = list(img.getdata())
    bits = 0
    for row in range(8):
        for col in range(8):
            bits = (bits << 1) | int(px[row * 9 + col] > px[row * 9 + col + 1])
    return bits


def hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")
