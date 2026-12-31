"use strict";
// Pure text helpers (no Telegram code, unit-tested):
//  skeleton()     folds look-alike characters so "ACRNE", "4cme", "асме" all become "acme"
//  extractUrls()  finds links, including obfuscated ones like "example[.]com" or "hxxps://"
//  parseUrl()     host / path / query
//  countEmojis(), phraseHit(), wordHit()

const CONFUSABLES = {
  "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "х": "x", "у": "y", "і": "i", "ј": "j", "ԝ": "w",
  "ѕ": "s", "һ": "h", "ӏ": "l", "к": "k", "м": "m", "т": "t", "в": "b", "н": "h", "ё": "e",
  "α": "a", "ε": "e", "ο": "o", "ρ": "p", "ν": "v", "τ": "t", "ι": "i", "κ": "k", "χ": "x", "ω": "w",
  "Α": "a", "Β": "b", "Ε": "e", "Ζ": "z", "Η": "h", "Ι": "i", "Κ": "k", "Μ": "m", "Ν": "n", "Ο": "o",
  "Ρ": "p", "Τ": "t", "Χ": "x", "Υ": "y",
  "0": "o", "1": "l", "3": "e", "4": "a", "5": "s", "7": "t", "8": "b", "@": "a", "$": "s", "!": "i", "|": "l",
};
const MULTI = [["vv", "w"], ["rn", "m"], ["cl", "d"]];

/** lowercase, strip accents, map confusables (keeps punctuation/spaces) */
function fold(text) {
  const t = String(text || "").normalize("NFKC").normalize("NFKD").replace(/\p{M}/gu, "");
  let out = "";
  for (const ch of t) out += CONFUSABLES[ch] ?? ch;
  return out.toLowerCase();
}

/** aggressive a-z0-9 form for impersonation / look-alike comparison */
function skeleton(text) {
  let s = fold(text).replace(/[^a-z0-9]+/g, "");
  for (const [a, b] of MULTI) s = s.split(a).join(b);
  return s;
}

const nameSignature = (first, last, username) => `${first || ""}|${last || ""}|${username || ""}`;

// ------------------------------------------------------------------ URLs
const TLDS = [
  "com", "net", "org", "io", "co", "app", "xyz", "top", "info", "biz", "site", "online", "live", "link", "club", "pro",
  "vip", "me", "cc", "tk", "ml", "ga", "cf", "gq", "ru", "cn", "ng", "gh", "ke", "za", "uk", "us", "in", "global",
  "finance", "exchange", "trade", "money", "claims?", "support", "help", "services?", "tech", "dev", "ai", "gg", "so",
  "to", "ly", "be", "tv", "fm", "am", "ws", "sh", "lol", "cyou", "icu", "buzz", "rest", "shop", "store", "cloud",
  "world", "digital", "network", "asia", "eu", "de", "fr", "es", "it", "nl", "pw", "su", "one", "fun", "space",
  "website", "page", "bond", "cfd", "sbs", "click", "work", "today", "zone",
].join("|");
const OBFUSCATED_DOT = /\s*(?:\[\.\]|\(\.\)|\{\.\}|\[dot\]|\(dot\)|\sdot\s)\s*/gi;
const HXXP = /\bhxxp(s?):\/\//gi;
const URL_RE = new RegExp(
  "(?:(?:https?://)?(?:www\\.)?)" +
  "((?:[a-z0-9\\u00a1-\\uffff](?:[a-z0-9\\u00a1-\\uffff-]{0,61}[a-z0-9\\u00a1-\\uffff])?\\.)+" +
  `(?:${TLDS}|xn--[a-z0-9-]+))` +
  "(?![a-z0-9\\u00a1-\\uffff-])" +
  "(?::\\d{2,5})?" +
  "((?:/[^\\s<>\"']*)?)",
  "giu",
);

const deobfuscate = (t) => String(t || "").replace(HXXP, (_, s) => `http${s}://`).replace(OBFUSCATED_DOT, ".");

/** normalised "host/path?query" strings found in free text */
function extractUrls(text) {
  const out = [];
  for (const m of deobfuscate(text).matchAll(URL_RE)) {
    const host = m[1].toLowerCase().replace(/\.$/, "");
    const p = (m[2] || "").replace(/[.,!?)"']+$/, "");
    out.push(host + p);
  }
  return out;
}

/** ['example.com', '/register', {ref: ['official']}] — lowercase host, no www., IDN decoded */
function parseUrl(url) {
  let u = String(url || "").trim();
  if (!/^[a-z][a-z0-9+.-]*:\/\//i.test(u)) u = "http://" + u;
  let parsed;
  try { parsed = new URL(u); } catch { return ["", "", {}]; }
  let host = parsed.hostname.toLowerCase().replace(/\.$/, "");
  if (host.startsWith("www.")) host = host.slice(4);
  if (host.includes("xn--")) {
    try { host = new URL("http://" + host).hostname; host = decodePunycodeHost(host); } catch { /* keep */ }
  }
  const query = {};
  for (const [k, v] of parsed.searchParams) (query[k] = query[k] || []).push(v);
  let p = parsed.pathname || "";
  try { p = decodeURIComponent(p); } catch { /* keep raw */ }
  if (p === "/") p = "";
  return [host, p, query];
}

// tiny punycode decoder (RFC 3492) so xn-- look-alike hosts can be folded
function decodePunycodeLabel(input) {
  const base = 36, tMin = 1, tMax = 26, skew = 38, damp = 700;
  let n = 128, i = 0, bias = 72;
  const basic = input.lastIndexOf("-");
  const output = basic > 0 ? Array.from(input.slice(0, basic)) : [];
  const adapt = (delta, num, first) => {
    delta = first ? Math.floor(delta / damp) : delta >> 1;
    delta += Math.floor(delta / num);
    let k = 0;
    for (; delta > ((base - tMin) * tMax) >> 1; k += base) delta = Math.floor(delta / (base - tMin));
    return Math.floor(k + ((base - tMin + 1) * delta) / (delta + skew));
  };
  for (let idx = basic > 0 ? basic + 1 : 0; idx < input.length;) {
    const oldi = i;
    for (let w = 1, k = base; ; k += base) {
      const c = input.charCodeAt(idx++);
      const digit = c - 48 < 10 ? c - 22 : c - 65 < 26 ? c - 65 : c - 97 < 26 ? c - 97 : base;
      i += digit * w;
      const t = k <= bias ? tMin : k >= bias + tMax ? tMax : k - bias;
      if (digit < t) break;
      w *= base - t;
    }
    bias = adapt(i - oldi, output.length + 1, oldi === 0);
    n += Math.floor(i / (output.length + 1));
    i %= output.length + 1;
    output.splice(i++, 0, String.fromCodePoint(n));
  }
  return output.join("");
}
const decodePunycodeHost = (h) => h.split(".").map((l) => (l.startsWith("xn--") ? decodePunycodeLabel(l.slice(4)) : l)).join(".");

const hostMatches = (host, domain) => {
  domain = domain.toLowerCase().trim().replace(/^\./, "");
  return host === domain || host.endsWith("." + domain);
};

/** allowlist entries may be a domain ('example.com') or domain+path ('t.me/YourChannel') */
function entryMatches(host, p, entry) {
  const e = entry.toLowerCase().trim().replace(/\/+$/, "").replace(/^https?:\/\//, "").replace(/^www\./, "");
  if (e.includes("/")) {
    const [eHost, ...rest] = e.split("/");
    const ePath = rest.join("/");
    if (!hostMatches(host, eHost)) return false;
    const pp = p.toLowerCase().replace(/^\/+|\/+$/g, "");
    return pp === ePath || pp.startsWith(ePath + "/");
  }
  return hostMatches(host, e);
}

/** 'a.b.example.com' → ['a.b.example.com', 'b.example.com', 'example.com'] */
function parentDomains(host) {
  const parts = host.split(".");
  const out = [];
  for (let i = 0; i < parts.length - 1; i++) out.push(parts.slice(i).join("."));
  return out;
}

// ------------------------------------------------------------------ emoji / phrases / words
const EMOJI_RE = /[\u{1F000}-\u{1FAFF}\u{2600}-\u{27BF}\u{2B00}-\u{2BFF}\u{1F1E6}-\u{1F1FF}]/gu;
const countEmojis = (t) => (String(t || "").match(EMOJI_RE) || []).length;

const reEscape = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const SPACED = /\b([a-z0-9]) (?=[a-z0-9]\b)/g;
const normPhrase = (s) => fold(s).replace(/[\s._\-*]+/g, " ").trim().replace(SPACED, "$1"); // "d m me" → "dm me"

/** case/spacing-insensitive phrase match (catches "D.M me", "Dm  me") */
function phraseHit(text, phrases) {
  const flat = normPhrase(text);
  for (const p of phrases || []) {
    const needle = normPhrase(p);
    if (needle && new RegExp(`(?<![a-z0-9])${reEscape(needle)}(?![a-z0-9])`).test(flat)) return p;
  }
  return null;
}

/** whole-word match; entries starting with "re:" are regular expressions */
function wordHit(text, words) {
  const low = fold(text);
  for (const w of words || []) {
    if (!w) continue;
    if (w.startsWith("re:")) {
      try { if (new RegExp(w.slice(3), "i").test(low)) return w; } catch { /* bad regex: ignore */ }
    } else if (new RegExp(`(?<![a-z0-9])${reEscape(fold(w))}(?![a-z0-9])`).test(low)) {
      return w;
    }
  }
  return null;
}

module.exports = {
  fold, skeleton, nameSignature, deobfuscate, extractUrls, parseUrl, hostMatches, entryMatches, parentDomains,
  countEmojis, phraseHit, wordHit, decodePunycodeHost,
};
