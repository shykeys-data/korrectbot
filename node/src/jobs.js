"use strict";
// Background work, driven by one "tick" that runs every 20 s, after incoming updates, and whenever the
// optional /tick URL is called. Everything is stored in the
// database, so nothing is lost if the server restarts: overdue work simply runs on the next tick.
const E = require("./enforce");
const { captchaTimeout } = require("./handlers/joingate");
const { summaryText } = require("./handlers/info");
const { isoNow, localHM, nowSec } = require("./util");

const minutesOf = (hm) => { const [h, m] = String(hm).split(":").map(Number); return h * 60 + m; };

async function sendReminder(app) {
  const s = app.settings;
  const msgs = s.get("reminders.messages", []);
  if (!msgs.length || app.raidActive) return;
  const idx = Number(app.db.getKv("reminder_idx") || 0) % msgs.length;
  app.db.setKv("reminder_idx", idx + 1);
  const prev = app.db.getKv("last_reminder_id");
  if (prev) await E.safe(app.api.deleteMessage(s.groupChatId, Number(prev)));
  const m = await E.safe(app.api.sendMessage(s.groupChatId, msgs[idx]));
  if (m) app.db.setKv("last_reminder_id", m.message_id);
}

/** runs `fn` once per day per key when the local time passes `hm` (within `windowMin` minutes) */
async function dailyAt(app, key, hm, windowMin, fn) {
  const tz = app.settings.tz;
  const now = minutesOf(localHM(tz));
  const due = minutesOf(hm);
  const marker = `${key}:${app.db.today()}`;
  if (now < due || now - due > windowMin || app.db.getKv(marker)) return false;
  app.db.setKv(marker, "1");
  await fn();
  return true;
}

let running = false;
async function tick(app) {
  if (running) return;
  running = true;
  try {
    const s = app.settings;
    app.db.setKv("last_tick", isoNow());

    // delayed deletions (welcomes, notices, confirmations)
    for (const r of app.db.takeDueDeletes(nowSec())) await E.safe(app.api.deleteMessage(r.chat_id, r.message_id));

    // FR-1 captcha timeouts
    for (const row of app.db.expiredCaptchas(nowSec())) await captchaTimeout(app, row);

    // FR-9 raid watcher
    const on = app.raidActive;
    if (app.raidWasOn && !on) {
      app.db.memberEvent(null, "raid_end");
      app.db.audit("raid_mode_off", { reason: "calm restored" });
      await E.alert(app, "medium", `✅ Raid mode ended. Joins during raid: ${app.raidJoins}.`);
    }
    app.raidWasOn = on;

    // FR-14 safety reminders — if several are overdue (app was paused), send only the latest
    if (s.get("reminders.enabled", true)) {
      const times = [...s.get("reminders.times", [])].sort((a, b) => minutesOf(b) - minutesOf(a));
      for (const t of times) {
        const sent = await dailyAt(app, `reminder:${t}`, t, 120, () => sendReminder(app));
        if (sent) { for (const older of times.filter((x) => minutesOf(x) < minutesOf(t))) app.db.setKv(`reminder:${older}:${app.db.today()}`, "1"); break; }
      }
    }

    // FR-15 nightly digest to the admin chat
    if (s.adminLogChatId) {
      await dailyAt(app, "digest", s.get("digest_time", "23:55"), 4, () => E.safe(app.api.sendMessage(s.adminLogChatId, summaryText(app, 1))));
    }

    // FR-2 phishing feed refresh (in the background)
    const hours = s.get("feeds.refresh_hours", 6);
    const last = app.feeds.lastRefresh ? Date.parse(app.feeds.lastRefresh) : 0;
    if (!app.feeds.refreshing && Date.now() - last > hours * 3600000) {
      app.feeds.refresh(s.get("feeds.sources", []), isoNow())
        .then((counts) => { app.rebuildLists(); app.log.info?.("phishing feeds refreshed", counts, app.feeds.domains.size); })
        .catch((e) => app.log.warn?.("feed refresh failed:", e.message));
    }
  } catch (e) {
    app.log.error?.("tick error:", e);
  } finally {
    running = false;
  }
}

module.exports = { tick, dailyAt, sendReminder };
