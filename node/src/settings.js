"use strict";
// Loads secrets from environment variables (or a .env file) and rules from config.js.
const fs = require("node:fs");
const path = require("node:path");

const VERSION = "1.1.0";
const ROOT = path.resolve(__dirname, "..");

function loadDotEnv(file = path.join(ROOT, ".env")) {
  if (!fs.existsSync(file)) return;
  for (const raw of fs.readFileSync(file, "utf8").split(/\r?\n/)) {
    const line = raw.trim();
    if (!line || line.startsWith("#")) continue;
    const eq = line.indexOf("=");
    if (eq < 0) continue;
    const key = line.slice(0, eq).trim();
    let val = line.slice(eq + 1).trim();
    if ((val.startsWith('"') && val.endsWith('"')) || (val.startsWith("'") && val.endsWith("'"))) val = val.slice(1, -1);
    if (process.env[key] === undefined) process.env[key] = val; // real env vars win
  }
}

/** Where the database, feed cache and editable config live (override with DATA_DIR). */
function defaultDataDir(root = ROOT) {
  return path.join(root, "data");
}

const ids = (v) => new Set(String(v || "").split(",").map((s) => s.trim()).filter((s) => /^-?\d+$/.test(s)).map(Number));
const intOrNull = (v) => (/^-?\d+$/.test(String(v || "").trim()) ? Number(String(v).trim()) : null);

class Settings {
  constructor(opts) {
    Object.assign(this, opts);
    if (!this.cfg) this.reload();
  }

  reload() {
    const p = require.resolve(this.configPath);
    delete require.cache[p];
    this.cfg = require(p);
  }

  get(dotted, dflt) {
    let node = this.cfg;
    for (const part of dotted.split(".")) {
      if (node === null || typeof node !== "object" || !(part in node)) return dflt;
      node = node[part];
    }
    if (node === undefined || node === null) return dflt;
    if (dotted === "rules" && typeof node === "string") return node.replaceAll("{group}", String(this.get("group.name", "Our Community")));
    return node;
  }

  get tz() { return this.get("group.timezone", "Africa/Lagos"); }
  get groupName() { return this.get("group.name", "Our Community"); }
}

function loadSettings() {
  loadDotEnv();                                         // .env next to the code (local / VPS)
  loadDotEnv(path.join(process.env.DATA_DIR ? path.resolve(ROOT, process.env.DATA_DIR) : defaultDataDir(), ".env")); // .env in the data folder
  const env = process.env;
  const token = (env.BOT_TOKEN || "").trim();
  if (!token) throw new Error("BOT_TOKEN is missing. Copy .env.example to .env and fill it in.");
  const group = intOrNull(env.GROUP_CHAT_ID);
  if (group === null) throw new Error("GROUP_CHAT_ID is missing. Use -1 for the first start, then send /id in the group.");
  const owners = ids(env.OWNER_IDS);
  const dataDir = env.DATA_DIR ? path.resolve(ROOT, env.DATA_DIR) : defaultDataDir();
  fs.mkdirSync(dataDir, { recursive: true });
  // Editable config lives in the data folder so redeploys don't overwrite admins' edits.
  // On first start the bundled config.js is copied there.
  let configPath = env.CONFIG_PATH ? path.resolve(ROOT, env.CONFIG_PATH) : path.join(dataDir, "config.js");
  if (!env.CONFIG_PATH && !fs.existsSync(configPath)) {
    try { fs.copyFileSync(path.join(ROOT, "config.js"), configPath); } catch { configPath = path.join(ROOT, "config.js"); }
  }
  const alert = ids(env.ALERT_USER_IDS);
  return new Settings({
    token,
    groupChatId: group,
    adminLogChatId: intOrNull(env.ADMIN_LOG_CHAT_ID),
    ownerIds: owners,
    configAdminIds: ids(env.CONFIG_ADMIN_IDS),
    alertUserIds: alert.size ? alert : new Set(owners),
    safeBrowsingKey: (env.SAFE_BROWSING_API_KEY || "").trim(),
    dashboardToken: (env.DASHBOARD_TOKEN || "").trim(),
    webhookUrl: (env.WEBHOOK_URL || "").trim().replace(/\/+$/, ""),
    webhookSecret: (env.WEBHOOK_SECRET || "").trim(),
    tickToken: (env.TICK_TOKEN || env.DASHBOARD_TOKEN || "").trim(),
    port: Number(env.PORT || 3000),
    apiBase: (env.TELEGRAM_API_BASE || "https://api.telegram.org").replace(/\/+$/, ""),
    dbPath: path.join(dataDir, "korrectbot.db"),
    feedCachePath: path.join(dataDir, "phishing_feeds.json"),
    configPath,
    dataDir,
    logLevel: (env.LOG_LEVEL || "info").toLowerCase(),
  });
}

module.exports = { Settings, loadSettings, loadDotEnv, defaultDataDir, VERSION, ROOT };
