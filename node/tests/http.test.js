"use strict";
// Real-process test: starts `node src/server.js` in webhook mode against a fake Telegram Bot API server,
// then sends updates over HTTP exactly like Telegram would.   npm test
const test = require("node:test");
const assert = require("node:assert/strict");
const http = require("node:http");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { spawn } = require("node:child_process");

const GROUP = -1001, ADMIN_CHAT = -2002;
const sleep = (ms) => new Promise((r) => { setTimeout(r, ms); });

test("webhook server end-to-end", { timeout: 30000 }, async () => {
  const calls = [];
  let mid = 100;
  const fakeTg = http.createServer((req, res) => {
    let body = "";
    req.on("data", (c) => (body += c));
    req.on("end", () => {
      const method = req.url.split("/").pop();
      let p = {};
      try { p = JSON.parse(body || "{}"); } catch { /* multipart */ }
      calls.push([method, p]);
      let result = true;
      if (method === "getMe") result = { id: 999, is_bot: true, username: "korrectbot_test", first_name: "Safety" };
      if (method === "getChatAdministrators") result = [{ status: "creator", user: { id: 1, first_name: "Kingsley", username: "kingsley_dev" } }];
      if (method === "sendMessage") result = { message_id: ++mid, chat: { id: p.chat_id }, text: p.text };
      if (method === "getChat") result = { id: GROUP, permissions: { can_send_messages: true } };
      if (method === "getUserProfilePhotos") result = { total_count: 0, photos: [] };
      res.writeHead(200, { "content-type": "application/json" });
      res.end(JSON.stringify({ ok: true, result }));
    });
  });
  await new Promise((r) => { fakeTg.listen(0, r); });
  const tgPort = fakeTg.address().port;
  const botPort = 30000 + Math.floor(Math.random() * 20000);
  const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), "kb-http-"));
  // the shipped config is a blank template, so give the bot the test brand (Acme) through the editable data-folder config
  fs.writeFileSync(path.join(dataDir, "config.js"),
    `module.exports = require(${JSON.stringify(path.join(__dirname, "brand.js"))}).applyTestBrand(require(${JSON.stringify(path.join(__dirname, "..", "config.js"))}));\n`);
  const env = {
    ...process.env, BOT_TOKEN: "123:TEST", GROUP_CHAT_ID: String(GROUP), ADMIN_LOG_CHAT_ID: String(ADMIN_CHAT), OWNER_IDS: "1",
    TELEGRAM_API_BASE: `http://127.0.0.1:${tgPort}`, WEBHOOK_URL: "https://bot.example.com", WEBHOOK_SECRET: "s3cret",
    DASHBOARD_TOKEN: "dash", PORT: String(botPort), DATA_DIR: dataDir, LOG_LEVEL: "warn",
  };
  const child = spawn(process.execPath, [path.join(__dirname, "..", "src", "server.js")], { env, stdio: ["ignore", "pipe", "pipe"] });
  let stderr = "";
  child.stderr.on("data", (d) => (stderr += d));
  try {
    // wait for webhook registration
    for (let i = 0; i < 50 && !calls.some(([m]) => m === "setWebhook"); i++) await sleep(100);
    const hook = calls.find(([m]) => m === "setWebhook");
    assert.ok(hook, "setWebhook called. stderr: " + stderr);
    assert.equal(hook[1].url, "https://bot.example.com/telegram/s3cret");
    assert.ok(hook[1].allowed_updates.includes("chat_member"));

    const post = (update, secret = "s3cret") => fetch(`http://127.0.0.1:${botPort}/telegram/s3cret`, {
      method: "POST", headers: { "content-type": "application/json", "x-telegram-bot-api-secret-token": secret }, body: JSON.stringify(update),
    });
    assert.equal((await post({ update_id: 1 }, "wrong")).status, 401);

    const chat = { id: GROUP, type: "supergroup" };
    const scammer = { id: 555, is_bot: false, first_name: "Ade" };
    const r = await post({ update_id: 2, message: { message_id: 42, chat, from: scammer, date: 0, text: "claim at acme-airdrop.xyz now" } });
    assert.equal(r.status, 200);
    for (let i = 0; i < 30 && !calls.some(([m, p]) => m === "deleteMessage" && p.message_id === 42); i++) await sleep(100);
    assert.ok(calls.some(([m, p]) => m === "deleteMessage" && p.message_id === 42), "phishing message deleted");
    assert.ok(calls.some(([m, p]) => m === "sendMessage" && p.chat_id === ADMIN_CHAT && /Dangerous link/.test(p.text)), "admins alerted");

    const tickRes = await fetch(`http://127.0.0.1:${botPort}/tick?token=dash`);
    assert.equal(tickRes.status, 200);
    assert.equal((await fetch(`http://127.0.0.1:${botPort}/tick?token=nope`)).status, 401);
    const login = await fetch(`http://127.0.0.1:${botPort}/?token=dash`, { redirect: "manual" });
    assert.equal(login.status, 303);
    assert.equal(login.headers.get("location"), "/");
    const cookie = login.headers.get("set-cookie").split(";")[0];
    const dash = await fetch(`http://127.0.0.1:${botPort}/`, { headers: { cookie } });
    assert.equal(dash.status, 200);
    assert.match(await dash.text(), /KorrectBot/);
    assert.equal((await fetch(`http://127.0.0.1:${botPort}/`)).status, 401);
    assert.equal((await fetch(`http://127.0.0.1:${botPort}/health`)).status, 200);
        assert.ok(fs.existsSync(path.join(dataDir, "korrectbot.db")));
  } finally {
    child.kill();
    fakeTg.close();
  }
  assert.ok(!/ERROR/.test(stderr), stderr);
});
