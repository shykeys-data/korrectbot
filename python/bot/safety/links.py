"""FR-2 / FR-5 link classification.

Every link gets a Verdict. Order of checks:
  1. Official allowlist           → allow   (but official links carrying someone else's referral code → referral)
  2. Blacklist / phishing feeds   → blacklist  (HIGH)
  3. Look-alike brand domains     → lookalike  (HIGH)  e.g. acme-airdrop.com, acrne.io, t.me/acme_support
  4. Telegram invites / bots      → invite     (MEDIUM)
  5. Other exchanges / shorteners → promo      (MEDIUM)
  6. Referral parameters          → referral   (MEDIUM)
  7. Anything else                → unknown    (quarantined for new users, allowed for established users)
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

from .text import entry_matches, host_matches, parent_domains, parse_url, skeleton

log = logging.getLogger(__name__)

HIGH, MEDIUM, LOW = "high", "medium", "low"
TELEGRAM_HOSTS = ("t.me", "telegram.me", "telegram.dog")
REFERRAL_KEYS = {"vipcode", "invitecode", "inviteid", "ref", "referral", "refcode", "referralcode",
                 "invite", "aff", "affiliate", "code"}


@dataclass
class Verdict:
    kind: str          # allow | blacklist | lookalike | unsafe | invite | promo | referral | unknown
    severity: str
    url: str
    host: str
    reason: str

    @property
    def blocked(self) -> bool:
        return self.kind not in ("allow", "unknown")


class LinkChecker:
    def __init__(self, policy: dict, db_allow: list[str] | None = None, db_block: list[str] | None = None,
                 feed_domains: set[str] | None = None):
        self.update(policy, db_allow or [], db_block or [], feed_domains)

    def update(self, policy: dict, db_allow: list[str], db_block: list[str], feed_domains: set[str] | None = None):
        policy = policy or {}
        self.allow = [e.lower() for e in (policy.get("allowlist") or [])] + [e.lower() for e in db_allow]
        self.block = {d.lower() for d in (policy.get("blacklist") or [])} | {d.lower() for d in db_block}
        self.promo = [d.lower() for d in (policy.get("promo_domains") or [])]
        self.ref_codes = {c.lower() for c in (policy.get("allowed_referral_codes") or [])}
        self.block_invites = bool(policy.get("block_telegram_invites", True))
        self.lookalike_kw = [skeleton(k) for k in (policy.get("lookalike_keywords") or []) if k]
        if feed_domains is not None:
            self.feeds = feed_domains
        elif not hasattr(self, "feeds"):
            self.feeds = set()

    # ------------------------------------------------------------------
    def _allowed(self, host: str, path: str) -> bool:
        return any(entry_matches(host, path, e) for e in self.allow)

    def _referral(self, query: dict[str, list[str]]) -> str | None:
        for key, values in query.items():
            if key.lower() in REFERRAL_KEYS:
                for v in values:
                    if v.lower() not in self.ref_codes:
                        return f"{key}={v}"
        return None

    def check(self, url: str) -> Verdict:
        host, path, query = parse_url(url)
        if not host:
            return Verdict("allow", LOW, url, host, "unparseable")

        if self._allowed(host, path):
            ref = self._referral(query)
            if ref:
                return Verdict("referral", MEDIUM, url, host, f"personal referral code ({ref})")
            return Verdict("allow", LOW, url, host, "official / allowlisted")

        for d in parent_domains(host) or [host]:
            if d in self.block:
                return Verdict("blacklist", HIGH, url, host, f"blacklisted domain ({d})")
            if d in self.feeds:
                return Verdict("blacklist", HIGH, url, host, f"known phishing domain ({d})")

        is_tg = host in TELEGRAM_HOSTS
        probe = skeleton(host + (path if is_tg else ""))
        for kw in self.lookalike_kw:
            if kw and kw in probe:
                return Verdict("lookalike", HIGH, url, host, "fake brand link (look-alike of an official address)")

        if is_tg:
            if self.block_invites:
                return Verdict("invite", MEDIUM, url, host, "Telegram group/bot invite")
            return Verdict("unknown", LOW, url, host, "Telegram link")

        if any(host_matches(host, p) for p in self.promo):
            return Verdict("promo", MEDIUM, url, host, f"promotion / external link ({host})")

        ref = self._referral(query)
        if ref:
            return Verdict("referral", MEDIUM, url, host, f"referral link ({ref})")

        return Verdict("unknown", LOW, url, host, "unknown link")


# --------------------------------------------------------------------------- feeds
def parse_feed(raw: str, fmt: str) -> set[str]:
    """Turn a feed body into a set of lowercase domains."""
    out: set[str] = set()
    fmt = (fmt or "lines").strip()
    try:
        if fmt == "lines":
            items = raw.splitlines()
        elif fmt == "json_list":
            data = json.loads(raw)
            items = data if isinstance(data, list) else []
        elif fmt.startswith("json_key:"):
            data = json.loads(raw)
            items = data.get(fmt.split(":", 1)[1], []) if isinstance(data, dict) else []
        else:
            items = []
    except (ValueError, TypeError) as exc:
        log.warning("Bad feed format %s: %s", fmt, exc)
        return out
    for item in items:
        if not isinstance(item, str):
            continue
        item = item.strip().lower()
        if not item or item.startswith(("#", "!")):
            continue
        host, _, _ = parse_url(item)
        if host and "." in host:
            out.add(host)
    return out


class FeedStore:
    """Holds phishing domains from all feeds; cached on disk so a restart doesn't start empty."""

    def __init__(self, cache_path: str):
        self.cache_path = Path(cache_path)
        self.domains: set[str] = set()
        self.sources: dict[str, int] = {}
        self.last_refresh: str | None = None
        self._load_cache()

    def _load_cache(self) -> None:
        if self.cache_path.exists():
            try:
                data = json.loads(self.cache_path.read_text("utf-8"))
                self.domains.update(data.get("domains", []))
                self.sources = data.get("sources", {})
                self.last_refresh = data.get("last_refresh")
            except (ValueError, OSError) as exc:
                log.warning("Feed cache unreadable: %s", exc)

    def save(self) -> None:
        try:
            self.cache_path.write_text(json.dumps({
                "domains": sorted(self.domains), "sources": self.sources, "last_refresh": self.last_refresh,
            }), "utf-8")
        except OSError as exc:
            log.warning("Could not write feed cache: %s", exc)

    async def refresh(self, sources: list[dict], now_iso: str) -> dict[str, int]:
        import httpx  # imported lazily so tests don't need it

        fresh: set[str] = set()
        counts: dict[str, int] = {}
        failed = False
        async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
            for src in sources or []:
                name, url = str(src.get("name") or src.get("url") or "feed"), src.get("url")
                if not url:
                    continue
                try:
                    resp = await client.get(url)
                    resp.raise_for_status()
                    found = parse_feed(resp.text, src.get("format", "lines"))
                    fresh |= found
                    counts[name] = len(found)
                except Exception as exc:  # noqa: BLE001 — one bad feed must not break the rest
                    log.warning("Feed %s failed: %s", name, exc)
                    counts[name] = self.sources.get(name, 0)
                    failed = True
        if fresh:
            # never let a feed outage wipe protection: keep old domains if any source failed
            self.domains = (self.domains | fresh) if failed else fresh
            self.sources = counts
            self.last_refresh = now_iso
            self.save()
        return counts


# --------------------------------------------------------------------------- Safe Browsing (optional)
async def safe_browsing_flags(api_key: str, urls: list[str]) -> set[str]:
    """Returns the subset of urls Google Safe Browsing flags. Empty set on any error."""
    if not api_key or not urls:
        return set()
    import httpx

    body = {
        "client": {"clientId": "korrectbot", "clientVersion": "1.0"},
        "threatInfo": {
            "threatTypes": ["MALWARE", "SOCIAL_ENGINEERING", "UNWANTED_SOFTWARE", "POTENTIALLY_HARMFUL_APPLICATION"],
            "platformTypes": ["ANY_PLATFORM"],
            "threatEntryTypes": ["URL"],
            "threatEntries": [{"url": u if "://" in u else "http://" + u} for u in urls[:20]],
        },
    }
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            resp = await client.post(
                f"https://safebrowsing.googleapis.com/v4/threatMatches:find?key={api_key}", json=body)
            resp.raise_for_status()
            matches = resp.json().get("matches", [])
    except Exception as exc:  # noqa: BLE001
        log.warning("Safe Browsing check failed: %s", exc)
        return set()
    flagged = {m.get("threat", {}).get("url", "") for m in matches}
    return {u for u in urls if (u if "://" in u else "http://" + u) in flagged}
