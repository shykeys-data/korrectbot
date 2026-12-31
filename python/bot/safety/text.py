"""Pure-Python text helpers (no Telegram imports, so they're unit-testable).

- skeleton(): folds look-alike characters so "ACRNE", "4cme", "асме" all become "acme"
- extract_urls(): finds links, including obfuscated ones like "example[.]com" or "hxxps://"
- parse_url(): host / path / query for a link
- count_emojis(): for emoji-flood detection
"""
from __future__ import annotations

import re
import unicodedata
from urllib.parse import parse_qs, urlsplit

# Cyrillic / Greek / symbol look-alikes → Latin
_CONFUSABLES = {
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "х": "x", "у": "y", "і": "i", "ј": "j", "ԝ": "w",
    "ѕ": "s", "һ": "h", "ӏ": "l", "к": "k", "м": "m", "т": "t", "в": "b", "н": "h", "ё": "e",
    "α": "a", "ε": "e", "ο": "o", "ρ": "p", "ν": "v", "τ": "t", "ι": "i", "κ": "k", "χ": "x", "ω": "w",
    "Α": "a", "Β": "b", "Ε": "e", "Ζ": "z", "Η": "h", "Ι": "i", "Κ": "k", "Μ": "m", "Ν": "n", "Ο": "o",
    "Ρ": "p", "Τ": "t", "Χ": "x", "Υ": "y",
    "0": "o", "1": "l", "3": "e", "4": "a", "5": "s", "7": "t", "8": "b", "@": "a", "$": "s", "!": "i", "|": "l",
}
_MULTI = [("vv", "w"), ("rn", "m"), ("cl", "d")]
_NON_ALNUM = re.compile(r"[^a-z0-9]+")


def fold(text: str) -> str:
    """Lowercase, strip accents, map confusables. Keeps punctuation/spaces."""
    text = unicodedata.normalize("NFKC", text or "")
    text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return "".join(_CONFUSABLES.get(c, c) for c in text).lower()


def skeleton(text: str) -> str:
    """Aggressive form used for impersonation / look-alike comparison: only a-z0-9."""
    s = _NON_ALNUM.sub("", fold(text))
    for a, b in _MULTI:
        s = s.replace(a, b)
    return s


def name_signature(first: str | None, last: str | None, username: str | None) -> str:
    return f"{first or ''}|{last or ''}|{username or ''}"


# --------------------------------------------------------------------------- URLs
_TLDS = (
    "com|net|org|io|co|app|xyz|top|info|biz|site|online|live|link|club|pro|vip|me|cc|tk|ml|ga|cf|gq|ru|cn|"
    "ng|gh|ke|za|uk|us|in|global|finance|exchange|trade|money|claims?|support|help|services?|tech|dev|"
    "ai|gg|so|to|ly|be|tv|fm|am|ws|sh|lol|cyou|icu|buzz|rest|shop|store|cloud|world|digital|network|"
    "asia|eu|de|fr|es|it|nl|pw|su|one|fun|space|website|page|bond|cfd|sbs|click|work|today|zone"
)
_OBFUSCATED_DOT = re.compile(r"\s*(?:\[\.\]|\(\.\)|\{\.\}|\[dot\]|\(dot\)|\sdot\s)\s*", re.I)
_HXXP = re.compile(r"\bhxxp(s?)://", re.I)
_URL_RE = re.compile(
    r"(?:(?:https?://)?(?:www\.)?)"
    r"((?:[a-z0-9¡-￿](?:[a-z0-9¡-￿-]{0,61}[a-z0-9¡-￿])?\.)+"
    rf"(?:{_TLDS}|xn--[a-z0-9-]+))"
    r"(?::\d{2,5})?"
    r"((?:/[^\s<>\"']*)?)",
    re.I,
)


def deobfuscate(text: str) -> str:
    text = _HXXP.sub(lambda m: f"http{m.group(1)}://", text or "")
    return _OBFUSCATED_DOT.sub(".", text)


def extract_urls(text: str) -> list[str]:
    """Return normalised 'host/path?query' strings found in free text."""
    out = []
    for m in _URL_RE.finditer(deobfuscate(text)):
        host = m.group(1).lower().rstrip(".")
        path = (m.group(2) or "").rstrip(".,!?)\"'")
        out.append(host + path)
    return out


def parse_url(url: str) -> tuple[str, str, dict[str, list[str]]]:
    """('example.com', '/register', {'ref': ['official']}) — host is lowercase, no www., IDNA-decoded."""
    if "://" not in url:
        url = "http://" + url
    try:
        parts = urlsplit(url)
    except ValueError:
        return "", "", {}
    host = (parts.hostname or "").lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    if "xn--" in host:
        try:
            host = host.encode("ascii").decode("idna")
        except (UnicodeError, ValueError):
            pass
    return host, parts.path or "", parse_qs(parts.query)


def host_matches(host: str, domain: str) -> bool:
    """True if host is domain or a subdomain of it."""
    domain = domain.lower().strip().lstrip(".")
    return host == domain or host.endswith("." + domain)


def entry_matches(host: str, path: str, entry: str) -> bool:
    """Allowlist entries may be a domain ('example.com') or domain+path ('t.me/YourChannel')."""
    entry = entry.lower().strip().rstrip("/")
    if entry.startswith(("http://", "https://")):
        entry = entry.split("://", 1)[1]
    if entry.startswith("www."):
        entry = entry[4:]
    if "/" in entry:
        e_host, e_path = entry.split("/", 1)
        if not host_matches(host, e_host):
            return False
        p = path.lower().strip("/")
        return p == e_path or p.startswith(e_path + "/") or p.startswith(e_path + "?")
    return host_matches(host, entry)


def parent_domains(host: str) -> list[str]:
    """'a.b.example.com' → ['a.b.example.com', 'b.example.com', 'example.com']"""
    parts = host.split(".")
    return [".".join(parts[i:]) for i in range(len(parts) - 1)]


# --------------------------------------------------------------------------- emoji
_EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U00002B00-\U00002BFF\U0001F1E6-\U0001F1FF]",
    re.UNICODE,
)


def count_emojis(text: str) -> int:
    return len(_EMOJI_RE.findall(text or ""))


def visible_length(text: str) -> int:
    return len((text or "").strip())


# --------------------------------------------------------------------------- phrases / words
_SPACED_LETTERS = re.compile(r"\b([a-z0-9]) (?=[a-z0-9]\b)")

def phrase_hit(text: str, phrases: list[str]) -> str | None:
    """Case/spacing-insensitive phrase match on folded text (catches 'D.M me', 'Dm  me')."""
    def norm(s: str) -> str:
        s = re.sub(r"[\s._\-*]+", " ", fold(s)).strip()
        return _SPACED_LETTERS.sub(r"\1", s)        # "d m me" -> "dm me"

    flat = norm(text)
    for p in phrases:
        needle = norm(p)
        if needle and re.search(rf"(?<![a-z0-9]){re.escape(needle)}(?![a-z0-9])", flat):
            return p
    return None


def word_hit(text: str, words: list[str]) -> str | None:
    """Whole-word match; entries starting with 're:' are regular expressions."""
    low = fold(text)
    for w in words:
        if not w:
            continue
        if w.startswith("re:"):
            try:
                if re.search(w[3:], low, re.I):
                    return w
            except re.error:
                continue
        elif re.search(rf"(?<![a-z0-9]){re.escape(fold(w))}(?![a-z0-9])", low):
            return w
    return None
