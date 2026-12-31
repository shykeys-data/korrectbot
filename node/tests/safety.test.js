"use strict";
// Detection logic tests.   npm test
const test = require("node:test");
const assert = require("node:assert/strict");
const cfg = require("./brand").applyTestBrand(require("../config"));
const { skeleton, extractUrls, phraseHit, wordHit, countEmojis, parseUrl } = require("../src/safety/text");
const { LinkChecker, parseFeed } = require("../src/safety/links");
const { checkIdentity, keywordHits, similarity } = require("../src/safety/impersonation");
const { FloodTracker } = require("../src/safety/flood");
const { detect } = require("../src/safety/lang");
const { dhashFromRgba, hamming } = require("../src/safety/photohash");

test("skeleton folds look-alikes", () => {
  for (const s of ["ACME", "ACRNE", "4cme", "асме", "A.C.M.E"]) assert.equal(skeleton(s), "acme", s);
});

test("extractUrls finds plain and obfuscated links, not normal chat", () => {
  const hosts = extractUrls("join https://acme.com/register?ref=abc and acme-airdrop[.]xyz/claim or hxxps://bad.top").map((u) => u.split("/")[0]);
  assert.ok(hosts.includes("acme.com") && hosts.includes("acme-airdrop.xyz") && hosts.includes("bad.top"));
  assert.deepEqual(extractUrls("I dey come. e.g. the price go up. Abeg no vex"), []);
});

test("IDN look-alike host is decoded", () => {
  const [host] = parseUrl("http://асме.com/login");
  assert.equal(skeleton(host), "acmecom");
});

test("phrases and words", () => {
  assert.ok(phraseHit("Pls D.M me for help", ["dm me"]));
  assert.ok(phraseHit("Share your SEED PHRASE", ["seed phrase"]));
  assert.equal(phraseHit("I like admin team", ["dm me"]), null);
  assert.ok(wordHit("you are a scam", ["scam"]));
  assert.equal(wordHit("scampi is nice", ["scam"]), null);
  assert.ok(wordHit("scammmer", ["re:scam+er"]));
  assert.equal(countEmojis("🚀🚀🚀 moon"), 3);
});

test("link verdicts", () => {
  const lc = new LinkChecker(cfg.links_policy, [], ["evil-drainer.io"], new Set(["phish.example.com"]));
  const k = (u) => lc.check(u).kind;
  assert.equal(k("https://www.acme.com/register?ref=official"), "allow");
  assert.equal(k("support.acme.io/hc"), "allow");
  assert.equal(k("t.me/AcmeNews"), "allow");
  assert.equal(k("https://t.me/acmeofficial/123"), "allow");
  assert.equal(k("https://acme.com/register?ref=myown"), "referral");
  assert.equal(k("https://app.evil-drainer.io/connect"), "blacklist");
  assert.equal(k("phish.example.com"), "blacklist");
  assert.equal(k("https://acme-airdrop.xyz"), "lookalike");
  assert.equal(k("acrne.io/login"), "lookalike");
  assert.equal(k("t.me/acme_support_desk"), "lookalike");
  assert.equal(k("t.me/+AbCdEf"), "invite");
  assert.equal(k("https://www.binance.com/en"), "promo");
  assert.equal(k("randomblog.com/post"), "unknown");
  assert.equal(k("someexchange.io/?ref=123"), "referral");
});

test("feed parsing", () => {
  assert.deepEqual([...parseFeed("# c\nbad.com\nhttp://x.bad.io/path\n", "lines")].sort(), ["bad.com", "x.bad.io"]);
  assert.deepEqual([...parseFeed('{"blacklist":["a.com"]}', "json_key:blacklist")], ["a.com"]);
  assert.deepEqual([...parseFeed('["b.com"]', "json_list")], ["b.com"]);
});

test("impersonation", () => {
  const prot = [{ userId: 1, names: [skeleton("kingsley_dev"), skeleton("Kingsley")] }, { userId: 2, names: [skeleton("Sam_ACME"), skeleton("Sam")] }];
  const kw = cfg.impersonation.keywords;
  const sus = (uid, first, uname) => checkIdentity(uid, first, null, uname, prot, kw, 0.85).reasons.length > 0;
  assert.equal(sus(2, "Sam", "Sam_ACME"), false);
  assert.ok(sus(99, "Kings1ey", "kingsIey_dev"));
  assert.ok(sus(99, "Sam", "Sam_ACME_help"));
  assert.ok(sus(99, "ACME Support"));
  assert.ok(sus(99, "Customer Care"));
  for (const n of ["Chinedu", "Badminton King", "Samuel Bello", "Ama Serwaa", "Michael O."]) assert.equal(sus(99, n), false, n);
  assert.deepEqual(keywordHits("badminton", ["admin"]), []);
  assert.deepEqual(keywordHits("AcmeAdmin", ["admin"]), ["admin"]);
  assert.ok(Math.abs(similarity("abcd", "bcde") - 0.75) < 1e-9);
});

test("photo hash and hamming", () => {
  const w = 32, h = 32, a = new Uint8Array(w * h * 4), b = new Uint8Array(w * h * 4);
  for (let i = 0; i < w * h; i++) { const v = (i % w) * 8; a.set([v, v, v, 255], i * 4); b.set([255 - v, 255 - v, 255 - v, 255], i * 4); }
  const ha = dhashFromRgba(w, h, a), ha2 = dhashFromRgba(w, h, a), hb = dhashFromRgba(w, h, b);
  assert.equal(hamming(ha, ha2), 0);
  assert.ok(hamming(ha, hb) > 32);
});

test("flood trackers", () => {
  const f = new FloodTracker();
  const hits = Array.from({ length: 9 }, (_, i) => f.hitRate(1, 7, 10, 100 + i * 0.5));
  assert.ok(!hits.slice(0, 7).some(Boolean) && hits[7]);
  assert.equal(f.hitRepeat(1, "buy now", 3, 120, 1), false);
  assert.equal(f.hitRepeat(1, "Buy  now", 3, 120, 2), false);
  assert.equal(f.hitRepeat(1, "buy now", 3, 120, 3), true);
  const m = "Claim free 500 USDT airdrop today";
  assert.equal(f.hitCrossUser(1, m, 3, 300, 1).size, 0);
  assert.equal(f.hitCrossUser(2, m, 3, 300, 2).size, 0);
  assert.deepEqual([...f.hitCrossUser(3, m, 3, 300, 3)].sort(), [1, 2, 3]);
  const r = Array.from({ length: 25 }, (_, i) => f.recordJoin(25, 60, i));
  assert.ok(!r.slice(0, 24).some(Boolean) && r[24]);
});

test("language detection", () => {
  const cases = {
    "How far, wetin dey happen for market today?": "pcm", "What is the price of BTC today please": "en",
    "Bawo ni, e kaaro o": "yo", "Sannu, nagode sosai": "ha", "Kedu, biko help me": "ig", "Habari rafiki, asante sana": "sw",
    "Bonjour, merci pour les infos": "fr", "abeg make una help me": "pcm", "Obrigado, você está bem?": "pt", "مرحبا بكم جميعا": "ar",
  };
  for (const [t, l] of Object.entries(cases)) assert.equal(detect(t), l, t);
  assert.equal(detect("ok"), null);
});

test("data folder defaults to ./data next to the code", () => {
  const { defaultDataDir } = require("../src/settings");
  assert.equal(defaultDataDir("/srv/bot"), "/srv/bot/data");
});

test("redact hides the bot token and other secrets", () => {
  const { redact } = require("../src/redact");
  const token = "123456789:AAH-abcdefghijklmnopqrstuvwxyz_0123";
  const err = new Error(`request to https://api.telegram.org/bot${token}/sendMessage failed`);
  const out = redact(err, [token]);
  assert.ok(!out.includes(token));
  assert.match(out, /\[REDACTED\]/);
  assert.equal(redact(`url /bot${token}/getMe`), "url /bot[REDACTED_TOKEN]/getMe", "token-shaped strings are caught even when not passed in");
  assert.equal(redact("dash secret here", ["dash secret"]), "[REDACTED] here");
  assert.equal(redact("short", ["abc"]), "short", "very short secrets are ignored to avoid mangling text");
  assert.equal(redact({ a: 1 }), '{"a":1}');
});

test("constant-time compare and session value", () => {
  const { safeEqual, sessionValue } = require("../src/dashboard");
  assert.ok(safeEqual("abc", "abc"));
  assert.ok(!safeEqual("abc", "abd"));
  assert.ok(!safeEqual("abc", "abcd"));
  assert.notEqual(sessionValue("tok"), "tok");
  assert.equal(sessionValue("tok"), sessionValue("tok"));
  assert.notEqual(sessionValue("tok"), sessionValue("tok2"));
});

test("rules text gets the group name", () => {
  const { Settings } = require("../src/settings");
  const s = new Settings({ cfg: { group: { name: "Acme" }, rules: "📜 {group} rules" } });
  assert.equal(s.get("rules"), "📜 Acme rules");
});
