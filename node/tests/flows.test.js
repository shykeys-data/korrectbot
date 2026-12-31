"use strict";
// End-to-end handler simulations against a fake Telegram API.   npm test
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { Settings } = require("../src/settings");
const { Database } = require("../src/db");
const { App } = require("../src/state");
const { FeedStore } = require("../src/safety/links");
const { handleUpdate } = require("../src/router");
const { tick } = require("../src/jobs");
const { Dashboard } = require("../src/dashboard");
const { summaryText } = require("../src/handlers/info");
const { applyTestBrand } = require("./brand");

const GROUP = -1001, ADMIN_CHAT = -2002, OWNER = 1;
const quiet = { info() {}, warn() {}, error() {}, debug() {} };
const user = (id, first, username = null, extra = {}) => ({ id, is_bot: false, first_name: first, username, language_code: "en", ...extra });

class FakeApi {
  constructor() {
    this.calls = [];
    this.mid = 1000;
    this.admins = [user(1, "Kingsley", "kingsley_dev"), user(2, "Sam", "Sam_ACME"), { id: 999, is_bot: true, first_name: "Safety Bot", username: "korrectbot_test" }];
  }
  log(m, p) { this.calls.push([m, p]); }
  named(m) { return this.calls.filter(([x]) => x === m).map(([, p]) => p); }
  async call(method, p = {}) {
    this.log(method, p);
    switch (method) {
      case "getUserProfilePhotos": return { total_count: 0, photos: [] };
      case "getMe": return { id: 999, username: "korrectbot_test" };
      case "getChatMember": return { status: "administrator", can_delete_messages: true, can_restrict_members: true };
      default: return true;
    }
  }
  async sendMessage(chat_id, text, extra = {}) { this.log("sendMessage", { chat_id, text, ...extra }); return { message_id: ++this.mid, chat: { id: chat_id }, text }; }
  async deleteMessage(chat_id, message_id) { this.log("deleteMessage", { chat_id, message_id }); return true; }
  async restrict(chat_id, user_id, permissions, until_date) { this.log("restrict", { chat_id, user_id, can_send: permissions.can_send_messages, until_date }); return true; }
  async ban(chat_id, user_id, extra = {}) { this.log("ban", { chat_id, user_id, ...extra }); return true; }
  async unban(chat_id, user_id) { this.log("unban", { chat_id, user_id }); return true; }
  async getChat() { return { permissions: { can_send_messages: true } }; }
  async getAdmins() { return this.admins.map((u) => ({ user: u })); }
  async answer(id, text) { this.log("answer", { id, text }); return true; }
  async editText(chat_id, message_id, text) { this.log("editText", { chat_id, message_id, text }); return true; }
  async sendDocument(chat_id, filename, data, caption) { this.log("sendDocument", { chat_id, filename, size: data.length, caption }); return true; }
  async downloadFile() { return Buffer.alloc(0); }
}

function setup() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "wsb-"));
  const cfg = applyTestBrand(require("../config"));
  const settings = new Settings({
    token: "x", groupChatId: GROUP, adminLogChatId: ADMIN_CHAT, ownerIds: new Set([OWNER]), configAdminIds: new Set(),
    alertUserIds: new Set([OWNER]), safeBrowsingKey: "", dashboardToken: "t", webhookUrl: "", tickToken: "t",
    dbPath: path.join(dir, "db.sqlite"), feedCachePath: path.join(dir, "feeds.json"), configPath: path.resolve(__dirname, "../config.js"), cfg,
  });
  const api = new FakeApi();
  const app = new App({ api, settings, db: new Database(settings.dbPath, settings.tz), feeds: new FeedStore(settings.feedCachePath, quiet), log: quiet });
  app.feeds.domains.add("drainer-claim.top");
  app.feeds.lastRefresh = new Date().toISOString(); // no network in tests
  app.rebuildLists();
  app.me = { id: 999, username: "korrectbot_test" };
  let mid = 5000;
  const chat = { id: GROUP, type: "supergroup", title: "Acme Community" };
  const say = async (u, text, extra = {}, edited = false) => {
    const msg = { message_id: ++mid, chat, from: u, date: 0, text, ...extra };
    await handleUpdate(app, edited ? { edited_message: msg } : { message: msg });
    return msg;
  };
  const join = (u, inviteName = null, creator = null) => handleUpdate(app, {
    chat_member: {
      chat, from: u, date: 0, old_chat_member: { status: "left", user: u }, new_chat_member: { status: "member", user: u },
      invite_link: inviteName ? { invite_link: "https://t.me/+abc", name: inviteName, creator } : undefined,
    },
  });
  const deleted = (m) => api.named("deleteMessage").some((p) => p.message_id === m.message_id);
  const sentTo = (chatId, needle) => api.named("sendMessage").some((p) => p.chat_id === chatId && p.text.includes(needle));
  return { app, api, say, join, deleted, sentTo, chat };
}

test("join gate, captcha pass/timeout and invite attribution", async () => {
  const { app, api, join } = setup();
  const newbie = user(500, "Chidi", "chidi_trader");
  await join(newbie, "KOL-Ismail", user(2, "Sam", "Sam_ACME"));
  assert.ok(api.named("restrict").some((p) => p.user_id === 500 && p.can_send === false));
  const cap = app.db.getCaptcha(500);
  assert.ok(cap);
  const row = app.db.getUser(500);
  assert.deepEqual([row.join_source, row.join_label, row.invited_by], ["invite_link", "KOL-Ismail", 2]);

  await handleUpdate(app, { callback_query: { id: "q1", from: user(77, "Other"), data: `cap|500|${cap.answer}`, message: { message_id: 1, chat: { id: GROUP } } } });
  assert.ok(app.db.getCaptcha(500), "other users can't solve it");
  await handleUpdate(app, { callback_query: { id: "q2", from: newbie, data: `cap|500|${cap.answer}`, message: { message_id: 1, chat: { id: GROUP } } } });
  assert.equal(app.db.getCaptcha(500), null);
  assert.equal(app.db.getUser(500).verified, 1);
  assert.ok(api.named("sendMessage").some((p) => p.text.includes("Stay safe")));

  await join(user(501, "Bot Account"));
  app.db.run("UPDATE pending_captcha SET deadline=0 WHERE user_id=501");
  await tick(app);
  assert.ok(api.named("ban").some((p) => p.user_id === 501), "timed-out member removed");
});

test("new member posting a phishing link is banned and admins alerted", async () => {
  const { app, api, join, say, deleted, sentTo } = setup();
  const newbie = user(510, "Ade");
  await join(newbie);
  app.db.setVerified(510, true);
  const m = await say(newbie, "Free 500 USDT 👉 acme-airdrop[.]xyz/claim");
  assert.ok(deleted(m));
  assert.ok(api.named("ban").some((p) => p.user_id === 510));
  assert.ok(sentTo(ADMIN_CHAT, "Dangerous link"));
  assert.ok(sentTo(OWNER, "Dangerous link"), "high severity DM to admins");
});

test("feed domains blocked; official, unknown and Pidgin chat allowed for established members", async () => {
  const { app, say, deleted } = setup();
  const m = await say(user(600, "Bola"), "connect here https://drainer-claim.top/x");
  assert.ok(deleted(m));
  assert.equal(app.db.activeWarnings(600, 30).length, 1);
  for (const text of ["Sign up: https://www.acme.com/register?ref=official", "read randomblog.com/post", "How far, wetin dey happen for market today?"]) {
    const ok = await say(user(601, "Kemi"), text);
    assert.equal(deleted(ok), false, text);
  }
  const langs = Object.fromEntries(app.db.chatLanguages(app.db.today(), app.db.today()));
  assert.ok(langs.pcm >= 1);
});

test("unknown link from a new member is held for review; hidden links and edits are caught", async () => {
  const { app, join, say, deleted } = setup();
  const newbie = user(520, "Musa");
  await join(newbie);
  app.db.setVerified(520, true);
  const m = await say(newbie, "see randomblog.com/post");
  assert.ok(deleted(m));
  assert.equal(app.db.openReviews("quarantine")[0].domain, "randomblog.com");

  const old = user(602, "Tunde");
  assert.ok(deleted(await say(old, "Use my code https://acme.com/register?ref=tunde99")));
  assert.ok(deleted(await say(old, "click", { entities: [{ type: "text_link", offset: 0, length: 5, url: "https://acrne-support.io/login" }] })));
  assert.ok(deleted(await say(user(603, "Femi"), "now visit acme-bonus.site", {}, true)), "edited-in link");
});

test("impersonator restricted on join, then cleared with one tap", async () => {
  const { app, api, join } = setup();
  await join(user(700, "Sam ACME Support", "sam_acme_help"));
  assert.ok(api.named("restrict").some((p) => p.user_id === 700 && p.can_send === false && !p.until_date));
  const rev = app.db.openReviews("impersonation")[0];
  assert.equal(rev.target_id, 700);
  assert.equal(app.db.getCaptcha(700), null);
  await handleUpdate(app, { callback_query: { id: "q", from: user(1, "Kingsley", "kingsley_dev"), data: `act|trust|700|${rev.id}`, message: { message_id: 9, chat: { id: ADMIN_CHAT }, text: "alert" } } });
  assert.ok(app.isTrusted(700));
  assert.equal(app.db.getReview(rev.id).status, "resolved");
  assert.ok(api.named("editText").length);
});

test("name changed to an admin clone is caught", async () => {
  const { app, say, deleted } = setup();
  const u = user(701, "Grace");
  await say(u, "hello everyone");
  u.first_name = "Kings1ey"; u.username = "kingsley_deV_";
  assert.ok(deleted(await say(u, "dm me for help")));
  assert.equal(app.db.openReviews("impersonation")[0].target_id, 701);
});

test("scam phrase removed, normal Pidgin untouched", async () => {
  const { say, deleted } = setup();
  const u = user(702, "Ifeanyi");
  assert.equal(deleted(await say(u, "Abeg una, I dey enjoy this group o")), false);
  assert.ok(deleted(await say(u, "Send your recovery phrase to validate your wallet")));
});

test("flood, mass mention and coordinated spam", async () => {
  const { api, say, deleted } = setup();
  const u = user(703, "Spammy");
  for (let i = 0; i < 9; i++) await say(u, `msg ${i} hi`);
  assert.ok(api.named("restrict").some((p) => p.user_id === 703));
  const ents = Array.from({ length: 6 }, (_, i) => ({ type: "mention", offset: i * 3, length: 2 }));
  assert.ok(deleted(await say(user(704, "Tagger"), "@a @b @c @d @e @f", { entities: ents })));
  const text = "Claim your free 200 USDT bonus now quickly";
  const msgs = [];
  for (let i = 0; i < 3; i++) msgs.push(await say(user(800 + i, `Bot${i}`), text));
  assert.ok(msgs.every(deleted), "all copies removed");
});

test("report → one-tap ban, audited with the admin's name", async () => {
  const { app, api, say, chat } = setup();
  const bad = user(705, "Scammer"), reporter = user(706, "Good member");
  const badMsg = await say(bad, "I can help you recover funds");
  await handleUpdate(app, { message: { message_id: 7777, chat, from: reporter, text: "/report", reply_to_message: badMsg } });
  const rid = app.db.openReviews("report")[0].id;
  await handleUpdate(app, { callback_query: { id: "q", from: user(2, "Sam", "Sam_ACME"), data: `act|ban|705|${rid}`, message: { message_id: 3, chat: { id: ADMIN_CHAT }, text: "report" } } });
  assert.ok(api.named("ban").some((p) => p.user_id === 705));
  const h = app.db.userHistory(705)[0];
  assert.deepEqual([h.action, h.actor_name], ["ban", "Sam"]);
});

test("warning ladder: 2nd warning = timed mute", async () => {
  const { app, api, chat } = setup();
  const admin = user(1, "Kingsley", "kingsley_dev"), target = user(707, "Rude");
  for (let i = 0; i < 2; i++) {
    await handleUpdate(app, { message: { message_id: 9000 + i, chat, from: admin, text: "/warn spam", reply_to_message: { message_id: 8000 + i, chat, from: target, text: "x" } } });
  }
  const mutes = api.named("restrict").filter((p) => p.user_id === 707);
  assert.ok(mutes.length && mutes.at(-1).until_date > 0);
});

test("non-admins can't use admin commands; /verify works for everyone", async () => {
  const { app, api, chat } = setup();
  const pleb = user(710, "Pleb");
  await handleUpdate(app, { message: { message_id: 9100, chat, from: pleb, text: "/ban 123" } });
  assert.equal(api.named("ban").length, 0);
  await handleUpdate(app, { message: { message_id: 9101, chat, from: pleb, text: "/verify @Sam_ACME" } });
  await handleUpdate(app, { message: { message_id: 9102, chat, from: pleb, text: "/verify @Sam_ACMEE" } });
  const texts = api.named("sendMessage").map((p) => p.text);
  assert.ok(texts.some((t) => t.includes("official admin")));
  assert.ok(texts.some((t) => t.includes("NOT") && t.includes("copy of the real admin")));
});

test("lists, raid mode, reminders, digest, exports and dashboard", async () => {
  const { app, api, join, say, chat, deleted } = setup();
  const admin = user(1, "Kingsley", "kingsley_dev");
  const cmd = (text, extra = {}) => handleUpdate(app, { message: { message_id: Math.floor(Math.random() * 1e6), chat, from: admin, text, ...extra } });
  await cmd("/blockdomain acme-claim.top");
  assert.ok(deleted(await say(user(720, "X"), "go to fresh.acme-claim.top now")));
  assert.deepEqual(app.db.listValues("block_domain"), ["acme-claim.top"]);

  app.settings.cfg.raid.joins_threshold = 5;
  for (let i = 0; i < 6; i++) await join(user(900 + i, `Raider${i}`));
  assert.ok(app.raidActive);
  assert.ok(api.named("sendMessage").some((p) => p.text.includes("Raid detected")));
  await cmd("/raid off");
  assert.equal(app.raidActive, false);

  // reminders + digest due "now"
  const { localHM } = require("../src/util");
  app.settings.cfg.reminders.times = [localHM(app.settings.tz)];
  app.settings.cfg.digest_time = localHM(app.settings.tz);
  await tick(app);
  assert.ok(api.named("sendMessage").some((p) => p.chat_id === GROUP && p.text.includes("Safety reminder")));
  assert.ok(api.named("sendMessage").some((p) => p.chat_id === ADMIN_CHAT && p.text.includes("Safety & community report")));
  const before = api.named("sendMessage").length;
  await tick(app);
  assert.equal(api.named("sendMessage").length, before, "reminders not repeated");

  await cmd("/export members 7", { chat: { id: ADMIN_CHAT, type: "supergroup" } });
  assert.ok(api.named("sendDocument").some((p) => p.filename.startsWith("korrectbot_members")));
  assert.match(summaryText(app, 7), /DAU/);

  const dash = new Dashboard(app);
  const login = dash.handle(new URL("http://x/?token=t&days=7"), "", { ip: "1.2.3.4" });
  assert.equal(login.status, 303, "a valid token is swapped for a cookie");
  assert.equal(login.headers.location, "/?days=7", "token stripped from the redirect");
  const cookie = login.headers["set-cookie"].split(";")[0];
  assert.ok(!cookie.includes("=t;") && cookie.startsWith("kb_session="), "cookie never holds the raw token");
  assert.match(login.headers["set-cookie"], /HttpOnly; SameSite=Strict/);
  assert.doesNotMatch(login.headers["set-cookie"], /Secure/, "no Secure flag over plain http");
  assert.match(dash.handle(new URL("http://x/?token=t"), "", { https: true }).headers["set-cookie"], /; Secure/);
  const ok = dash.handle(new URL("http://x/?days=7"), cookie);
  assert.equal(ok.status, 200);
  assert.match(ok.body, /How members joined/);
  assert.match(ok.headers["content-security-policy"], /default-src 'none'/);
  assert.equal(dash.handle(new URL("http://x/"), "").status, 401);
  assert.equal(dash.handle(new URL("http://x/"), "kb_session=forged").status, 401);
  assert.equal(dash.handle(new URL("http://x/members"), cookie).status, 200);
  assert.match(dash.handle(new URL("http://x/member?id=900"), cookie).body, /Member profile/);
  assert.match(dash.handle(new URL("http://x/audit"), cookie).body, /raid_mode_on/);
  const csv = dash.handle(new URL("http://x/export/members.csv?days=7"), cookie);
  assert.ok(csv.body.toString("utf8").startsWith("﻿user_id"));
});

test("dashboard locks out an IP after repeated wrong tokens", () => {
  const { app } = setup();
  const dash = new Dashboard(app);
  for (let i = 0; i < 10; i++) assert.equal(dash.handle(new URL("http://x/?token=wrong"), "", { ip: "9.9.9.9" }).status, 401);
  assert.equal(dash.handle(new URL("http://x/?token=t"), "", { ip: "9.9.9.9" }).status, 429, "even the right token is refused while locked");
  assert.equal(dash.handle(new URL("http://x/?token=t"), "", { ip: "8.8.8.8" }).status, 303, "other IPs are unaffected");
});

test("dashboard without a token only shows a status line", () => {
  const { app } = setup();
  app.settings.dashboardToken = "";
  const out = new Dashboard(app).handle(new URL("http://x/members"), "");
  assert.equal(out.status, 200);
  assert.doesNotMatch(out.body, /Member/);
});
