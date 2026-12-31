"use strict";
// KorrectBot — entry point.   npm start
//
// Polling mode (default, simplest on a VPS): leave WEBHOOK_URL empty.
// Webhook mode: set WEBHOOK_URL=https://bot.example.com (HTTPS required by Telegram);
//   Telegram POSTs updates to  <WEBHOOK_URL>/telegram/<secret>
// Optional external trigger for the scheduler: GET /tick?token=<TICK_TOKEN> (it also runs every 20 s on its own).
const http = require("node:http");
const crypto = require("node:crypto");
const { loadSettings, VERSION } = require("./settings");
const { TelegramApi } = require("./tg");
const { Database } = require("./db");
const { App } = require("./state");
const { handleUpdate, registerCommands } = require("./router");
const { tick } = require("./jobs");
const { Dashboard, safeEqual } = require("./dashboard");
const { redact } = require("./redact");

const ALLOWED_UPDATES = ["message", "edited_message", "callback_query", "chat_member", "my_chat_member"];

function makeLogger(level, secrets = []) {
  const order = { debug: 0, info: 1, warn: 2, error: 3 };
  const min = order[level] ?? 1;
  const line = (tag, a) => [new Date().toISOString(), tag, ...a.map((x) => redact(x, secrets))].join(" ");
  return {
    debug: (...a) => min <= 0 && console.log(line("DEBUG", a)),
    info: (...a) => min <= 1 && console.log(line("INFO", a)),
    warn: (...a) => min <= 2 && console.warn(line("WARN", a)),
    error: (...a) => console.error(line("ERROR", a)),
  };
}

function createApp(settings, { api, log } = {}) {
  log = log || makeLogger(settings.logLevel, [settings.token, settings.dashboardToken, settings.webhookSecret, settings.tickToken]);
  api = api || new TelegramApi(settings.token, settings.apiBase, log);
  const db = new Database(settings.dbPath, settings.tz);
  return new App({ api, settings, db, log });
}

const webhookSecret = (s) => s.webhookSecret || crypto.createHash("sha256").update("korrectbot-webhook:" + s.token).digest("hex").slice(0, 40);

/** real client IP and scheme; X-Forwarded-* is only trusted from a reverse proxy on the same machine */
function clientInfo(req) {
  const peer = (req.socket.remoteAddress || "").replace(/^::ffff:/, "");
  const local = peer === "127.0.0.1" || peer === "::1";
  const fwd = String(req.headers["x-forwarded-for"] || "").split(",")[0].trim();
  return { ip: local && fwd ? fwd : peer, https: String(req.headers["x-forwarded-proto"] || "").toLowerCase() === "https" };
}

function createServer(app) {
  const s = app.settings;
  const secret = webhookSecret(s);
  const dashboard = new Dashboard(app);
  let lastTickFromUpdate = 0;

  return http.createServer((req, res) => {
    const url = new URL(req.url, "http://localhost");
    const send = (status, body, headers = { "content-type": "text/plain; charset=utf-8" }) => { res.writeHead(status, headers); res.end(body); };

    // Telegram webhook
    if (req.method === "POST" && url.pathname === `/telegram/${secret}`) {
      if (!safeEqual(req.headers["x-telegram-bot-api-secret-token"] || "", secret)) return send(401, "bad secret");
      const chunks = [];
      let size = 0;
      req.on("data", (c) => { size += c.length; if (size < 5e6) chunks.push(c); });
      req.on("end", () => {
        send(200, "ok"); // answer Telegram immediately, then process
        let update;
        try { update = JSON.parse(Buffer.concat(chunks).toString("utf8")); } catch { return; }
        handleUpdate(app, update).finally(() => {
          if (Date.now() - lastTickFromUpdate > 10000) { lastTickFromUpdate = Date.now(); tick(app); }
        });
      });
      return;
    }
    if (req.method !== "GET" && req.method !== "HEAD") return send(405, "method not allowed");

    // keep-alive / scheduler trigger
    if (url.pathname === "/tick") {
      if (s.tickToken && !safeEqual(url.searchParams.get("token") || "", s.tickToken)) return send(401, "bad token");
      return tick(app).then(() => send(200, JSON.stringify({ ok: true, at: new Date().toISOString() }), { "content-type": "application/json" }));
    }
    if (url.pathname === "/health") return send(200, "ok");

    try {
      const out = dashboard.handle(url, req.headers.cookie, clientInfo(req));
      if (out) { res.writeHead(out.status, out.headers); return res.end(out.body); }
    } catch (e) {
      app.log.error("dashboard error:", e);
      return send(500, "Dashboard error — see logs");
    }
    return send(404, "not found");
  });
}

async function pollLoop(app) {
  await app.api.call("deleteWebhook", { drop_pending_updates: false }).catch(() => {});
  let offset = 0;
  app.log.info("polling for updates…");
  for (;;) {
    try {
      const updates = await app.api.call("getUpdates", { offset, timeout: 50, allowed_updates: ALLOWED_UPDATES });
      for (const u of updates) {
        offset = u.update_id + 1;
        handleUpdate(app, u); // concurrent; each update is independent
      }
      if (updates.length) tick(app);
    } catch (e) {
      app.log.warn("getUpdates failed:", e.message);
      await new Promise((r) => { setTimeout(r, 3000); });
    }
  }
}

async function main() {
  const settings = loadSettings();
  const app = createApp(settings);
  const log = app.log;
  try {
    app.me = await app.api.call("getMe");
    log.info(`KorrectBot v${VERSION} running as @${app.me.username}`);
  } catch (e) {
    log.error("Could not reach Telegram — check BOT_TOKEN:", e.message);
  }
  if (settings.dashboardToken && settings.dashboardToken.length < 24) log.warn("DASHBOARD_TOKEN is short; use a long random value (e.g. `openssl rand -hex 32`).");
  await registerCommands(app);
  await app.refreshAdmins(true);

  const server = createServer(app);
  server.listen(settings.port, () => log.info(`HTTP server listening on port ${settings.port}`));

  if (settings.webhookUrl) {
    const url = `${settings.webhookUrl}/telegram/${webhookSecret(settings)}`;
    try {
      await app.api.call("setWebhook", { url, secret_token: webhookSecret(settings), allowed_updates: ALLOWED_UPDATES, max_connections: 40 });
      log.info(`webhook set → ${settings.webhookUrl}/telegram/…`);
    } catch (e) {
      log.error("setWebhook failed:", e.message);
    }
  } else {
    pollLoop(app);
  }

  setInterval(() => tick(app), 20000).unref?.();
  tick(app);

  process.on("unhandledRejection", (e) => log.error("unhandled rejection:", e));
  for (const sig of ["SIGTERM", "SIGINT"]) process.on(sig, () => { log.info(`${sig} received, shutting down`); server.close(); process.exit(0); });
}

if (require.main === module) main().catch((e) => { console.error(redact(e)); process.exit(1); });

module.exports = { createApp, createServer, webhookSecret, ALLOWED_UPDATES };
