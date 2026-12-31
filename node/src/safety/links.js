"use strict";
// FR-2 / FR-5 link classification. Order of checks:
//  1. official allowlist          → allow  (but official links with someone else's referral code → referral)
//  2. blacklist / phishing feeds  → blacklist (HIGH)
//  3. look-alike brand addresses  → lookalike (HIGH)   e.g. acme-airdrop.xyz, acrne.io, t.me/acme_support
//  4. Telegram invites / bots     → invite (MEDIUM)
//  5. other exchanges / shorteners→ promo (MEDIUM)
//  6. referral parameters         → referral (MEDIUM)
//  7. anything else               → unknown (held for new members, allowed for established members)
const fs = require("node:fs");
const { entryMatches, hostMatches, parentDomains, parseUrl, skeleton } = require("./text");

const HIGH = "high", MEDIUM = "medium", LOW = "low";
const TELEGRAM_HOSTS = new Set(["t.me", "telegram.me", "telegram.dog"]);
const REFERRAL_KEYS = new Set(["vipcode", "invitecode", "inviteid", "ref", "referral", "refcode", "referralcode", "invite", "aff", "affiliate", "code"]);
const RANK = { blacklist: 5, lookalike: 5, unsafe: 5, promo: 3, referral: 3, invite: 3, unknown: 1, allow: 0 };

class LinkChecker {
  constructor(policy = {}, dbAllow = [], dbBlock = [], feedDomains = new Set()) {
    this.feeds = feedDomains;
    this.update(policy, dbAllow, dbBlock, feedDomains);
  }

  update(policy = {}, dbAllow = [], dbBlock = [], feedDomains) {
    this.allow = [...(policy.allowlist || []), ...dbAllow].map((e) => e.toLowerCase());
    this.block = new Set([...(policy.blacklist || []), ...dbBlock].map((d) => d.toLowerCase()));
    this.promo = (policy.promo_domains || []).map((d) => d.toLowerCase());
    this.refCodes = new Set((policy.allowed_referral_codes || []).map((c) => c.toLowerCase()));
    this.blockInvites = policy.block_telegram_invites !== false;
    this.lookalikeKw = (policy.lookalike_keywords || []).map(skeleton).filter(Boolean);
    if (feedDomains) this.feeds = feedDomains;
  }

  referral(query) {
    for (const [key, vals] of Object.entries(query)) {
      if (!REFERRAL_KEYS.has(key.toLowerCase())) continue;
      for (const v of vals) if (!this.refCodes.has(String(v).toLowerCase())) return `${key}=${v}`;
    }
    return null;
  }

  check(url) {
    const [host, path, query] = parseUrl(url);
    const v = (kind, severity, reason) => ({ kind, severity, url, host, reason });
    if (!host) return v("allow", LOW, "unparseable");

    if (this.allow.some((e) => entryMatches(host, path, e))) {
      const ref = this.referral(query);
      return ref ? v("referral", MEDIUM, `personal referral code (${ref})`) : v("allow", LOW, "official / allowlisted");
    }
    for (const d of parentDomains(host).length ? parentDomains(host) : [host]) {
      if (this.block.has(d)) return v("blacklist", HIGH, `blacklisted domain (${d})`);
      if (this.feeds.has(d)) return v("blacklist", HIGH, `known phishing domain (${d})`);
    }
    const isTg = TELEGRAM_HOSTS.has(host);
    const probe = skeleton(host + (isTg ? path : ""));
    if (this.lookalikeKw.some((kw) => probe.includes(kw))) return v("lookalike", HIGH, "fake brand link (look-alike of an official address)");
    if (isTg) return this.blockInvites ? v("invite", MEDIUM, "Telegram group/bot invite") : v("unknown", LOW, "Telegram link");
    if (this.promo.some((p) => hostMatches(host, p))) return v("promo", MEDIUM, `promotion / external link (${host})`);
    const ref = this.referral(query);
    if (ref) return v("referral", MEDIUM, `referral link (${ref})`);
    return v("unknown", LOW, "unknown link");
  }
}

// ------------------------------------------------------------------ feeds
function parseFeed(raw, fmt = "lines") {
  const out = new Set();
  let items = [];
  try {
    if (fmt === "lines") items = String(raw).split(/\r?\n/);
    else if (fmt === "json_list") { const d = JSON.parse(raw); items = Array.isArray(d) ? d : []; }
    else if (fmt.startsWith("json_key:")) { const d = JSON.parse(raw); items = (d && d[fmt.split(":")[1]]) || []; }
  } catch { return out; }
  for (let item of items) {
    if (typeof item !== "string") continue;
    item = item.trim().toLowerCase();
    if (!item || item.startsWith("#") || item.startsWith("!")) continue;
    const [host] = parseUrl(item);
    if (host && host.includes(".")) out.add(host);
  }
  return out;
}

class FeedStore {
  constructor(cachePath, log = console) {
    this.cachePath = cachePath;
    this.log = log;
    this.domains = new Set();
    this.sources = {};
    this.lastRefresh = null;
    this.refreshing = false;
    try {
      if (cachePath && fs.existsSync(cachePath)) {
        const d = JSON.parse(fs.readFileSync(cachePath, "utf8"));
        for (const x of d.domains || []) this.domains.add(x);
        this.sources = d.sources || {};
        this.lastRefresh = d.last_refresh || null;
      }
    } catch (e) { log.warn?.("feed cache unreadable:", e.message); }
  }

  save() {
    try {
      fs.writeFileSync(this.cachePath, JSON.stringify({ domains: [...this.domains], sources: this.sources, last_refresh: this.lastRefresh }));
    } catch (e) { this.log.warn?.("could not write feed cache:", e.message); }
  }

  async refresh(sources, nowIso) {
    if (this.refreshing) return this.sources;
    this.refreshing = true;
    try {
      const fresh = new Set();
      const counts = {};
      let failed = false;
      for (const src of sources || []) {
        if (!src.url) continue;
        const name = src.name || src.url;
        try {
          const res = await fetch(src.url, { signal: AbortSignal.timeout(60000) });
          if (!res.ok) throw new Error(`HTTP ${res.status}`);
          const found = parseFeed(await res.text(), src.format || "lines");
          for (const d of found) fresh.add(d);
          counts[name] = found.size;
        } catch (e) {
          this.log.warn?.(`feed ${name} failed: ${e.message}`);
          counts[name] = this.sources[name] || 0;
          failed = true;
        }
      }
      if (fresh.size) {
        // never let a feed outage wipe protection: keep old domains if any source failed
        if (failed) for (const d of fresh) this.domains.add(d);
        else { this.domains.clear(); for (const d of fresh) this.domains.add(d); }
        this.sources = counts;
        this.lastRefresh = nowIso;
        this.save();
      }
      return counts;
    } finally {
      this.refreshing = false;
    }
  }
}

// ------------------------------------------------------------------ Google Safe Browsing (optional)
async function safeBrowsingFlags(apiKey, urls) {
  if (!apiKey || !urls.length) return new Set();
  const norm = (u) => (u.includes("://") ? u : "http://" + u);
  const body = {
    client: { clientId: "korrectbot", clientVersion: "1.0" },
    threatInfo: {
      threatTypes: ["MALWARE", "SOCIAL_ENGINEERING", "UNWANTED_SOFTWARE", "POTENTIALLY_HARMFUL_APPLICATION"],
      platformTypes: ["ANY_PLATFORM"], threatEntryTypes: ["URL"],
      threatEntries: urls.slice(0, 20).map((u) => ({ url: norm(u) })),
    },
  };
  try {
    const res = await fetch(`https://safebrowsing.googleapis.com/v4/threatMatches:find?key=${apiKey}`, {
      method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body), signal: AbortSignal.timeout(5000),
    });
    const data = await res.json();
    const flagged = new Set((data.matches || []).map((m) => m.threat && m.threat.url));
    return new Set(urls.filter((u) => flagged.has(norm(u))));
  } catch {
    return new Set();
  }
}

module.exports = { LinkChecker, FeedStore, parseFeed, safeBrowsingFlags, RANK, HIGH, MEDIUM, LOW };
