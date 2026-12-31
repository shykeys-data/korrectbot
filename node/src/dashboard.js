"use strict";
// FR-15 web moderation & community dashboard (Combot-style). No external scripts — charts are inline SVG.
// Open https://<your-domain>/?token=<DASHBOARD_TOKEN> once: the token is swapped for a session cookie and the
// browser is redirected to a clean URL, so the token doesn't stay in the address bar or history.
const crypto = require("node:crypto");
const { VERSION } = require("./settings");
const { LANG_NAMES } = require("./safety/lang");
const { esc: e, addDays } = require("./util");

const CSS = `
:root{--bg:#f6f7f9;--card:#fff;--ink:#14171c;--muted:#6b7280;--line:#e5e7eb;--accent:#0b7a5c;--warn:#b45309;--bad:#b91c1c;--chip:#eef2f7}
@media (prefers-color-scheme:dark){:root{--bg:#0f1115;--card:#171a21;--ink:#e8eaed;--muted:#9aa3af;--line:#262b35;--accent:#34d399;--warn:#fbbf24;--bad:#f87171;--chip:#1f2430}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.45 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
header{display:flex;flex-wrap:wrap;gap:12px;align-items:center;justify-content:space-between;padding:16px 20px;border-bottom:1px solid var(--line);background:var(--card)}
header h1{font-size:17px;margin:0}header .sub{color:var(--muted);font-size:12px}
nav a{color:var(--ink);text-decoration:none;padding:6px 10px;border-radius:8px;background:var(--chip);margin-left:6px;font-size:13px;display:inline-block;margin-top:4px}
nav a.on{background:var(--accent);color:#fff}
main{max-width:1200px;margin:0 auto;padding:16px}
.grid{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(150px,1fr))}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px 14px}
.kpi .v{font-size:22px;font-weight:650;font-variant-numeric:tabular-nums}.kpi .l{color:var(--muted);font-size:12px}
.row{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(min(340px,100%),1fr));margin-top:12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px;overflow:auto}
.card h2{font-size:14px;margin:0 0 10px}
table{width:100%;border-collapse:collapse;font-size:13px}th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line);white-space:nowrap}
th{color:var(--muted);font-weight:500}.n{text-align:right;font-variant-numeric:tabular-nums}
.bar{height:8px;border-radius:4px;background:var(--accent);opacity:.85}
.sev-high{color:var(--bad);font-weight:600}.sev-medium{color:var(--warn)}
a{color:var(--accent)}.muted{color:var(--muted)}
form.find{display:flex;gap:6px}form.find input{flex:1;padding:6px 8px;border:1px solid var(--line);border-radius:8px;background:var(--bg);color:var(--ink)}
`;
const PALETTE = ["#10b981", "#6366f1", "#ef4444", "#f59e0b"];
const n = (x) => Number(x || 0).toLocaleString("en-US");

function svgChart(labels, series, kind = "line") {
  const w = 560, h = 220, pl = 36, pr = 10, pt = 10, pb = 26;
  const N = Math.max(labels.length, 1);
  const top = Math.max(1, ...series.flatMap(([, v]) => v));
  const iw = w - pl - pr, ih = h - pt - pb;
  const x = (i) => pl + (iw * (i + 0.5)) / N;
  const y = (v) => pt + ih - (ih * v) / top;
  const parts = [`<svg viewBox="0 0 ${w} ${h}" width="100%" role="img" style="max-height:260px">`];
  for (const f of [0, 0.5, 1]) {
    const yy = (pt + ih - ih * f).toFixed(1);
    parts.push(`<line x1="${pl}" x2="${w - pr}" y1="${yy}" y2="${yy}" stroke="var(--line)"/><text x="${pl - 6}" y="${(Number(yy) + 4).toFixed(1)}" font-size="10" text-anchor="end" fill="var(--muted)">${n(Math.floor(top * f))}</text>`);
  }
  const step = Math.max(1, Math.floor(N / 8));
  labels.forEach((lab, i) => { if (i % step === 0) parts.push(`<text x="${x(i).toFixed(1)}" y="${h - 8}" font-size="10" text-anchor="middle" fill="var(--muted)">${e(lab)}</text>`); });
  if (kind === "bar") {
    const k = series.length, bw = Math.max(2, iw / N / (k + 1));
    series.forEach(([name, vals], si) => vals.forEach((v, i) => {
      const bx = x(i) - (bw * k) / 2 + si * bw;
      parts.push(`<rect x="${bx.toFixed(1)}" y="${y(v).toFixed(1)}" width="${(bw - 1).toFixed(1)}" height="${(pt + ih - y(v)).toFixed(1)}" fill="${PALETTE[si % 4]}"><title>${e(name)} ${e(labels[i])}: ${v}</title></rect>`);
    }));
  } else {
    series.forEach(([name, vals], si) => {
      parts.push(`<polyline points="${vals.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(" ")}" fill="none" stroke="${PALETTE[si % 4]}" stroke-width="2"/>`);
      vals.forEach((v, i) => parts.push(`<circle cx="${x(i).toFixed(1)}" cy="${y(v).toFixed(1)}" r="2.5" fill="${PALETTE[si % 4]}"><title>${e(name)} ${e(labels[i])}: ${v}</title></circle>`));
    });
  }
  parts.push("</svg>");
  const legend = series.map(([nm], i) => `<span style="margin-right:12px"><span style="display:inline-block;width:10px;height:10px;border-radius:2px;background:${PALETTE[i % 4]}"></span> ${e(nm)}</span>`).join(" ");
  return parts.join("") + `<div class="muted" style="font-size:12px">${legend}</div>`;
}

function bars(rows, labelFn = (k) => k) {
  if (!rows.length) return "<p class='muted'>No data yet.</p>";
  const total = Math.max(1, ...rows.map(([, c]) => c));
  return "<table>" + rows.map(([k, c]) => `<tr><td>${e(labelFn(k))}</td><td style="width:45%"><div class="bar" style="width:${Math.max(2, Math.floor((c * 100) / total))}%"></div></td><td class="n">${n(c)}</td></tr>`).join("") + "</table>";
}

const nameOf = (r) => `${e(`${r.first_name || ""} ${r.last_name || ""}`.trim() || String(r.user_id))}${r.username ? ` <span class="muted">@${e(r.username)}</span>` : ""}`;

class Dashboard {
  constructor(app) { this.app = app; this.db = app.db; this.s = app.settings; this.throttle = new AuthThrottle(); }

  period(days) { const end = this.db.today(); return [addDays(end, -(days - 1)), end]; }

  page(title, body, active, days) {
    const tabs = [["", "Overview"], ["members", "Members"], ["audit", "Audit log"]].map(([k, v]) => `<a class="${active === k ? "on" : ""}" href="/${k}?days=${days}">${v}</a>`).join("");
    const periods = [1, 7, 30, 90].map((d) => `<a class="${days === d ? "on" : ""}" href="?days=${d}">${d}d</a>`).join("");
    return `<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${e(title)}</title><style>${CSS}</style></head>` +
      `<body><header><div><h1>🛡 KorrectBot</h1><div class="sub">${e(this.s.groupName)} · v${VERSION} · times in ${e(this.s.tz)}</div></div><nav>${tabs}<span style="margin-left:10px"></span>${periods}</nav></header><main>${body}</main></body></html>`;
  }

  overview(days) {
    const db = this.db;
    const [start, end] = this.period(days);
    const s = db.summary(start, end);
    const a = db.dauWauMau();
    const auto = s.autoActions, manual = s.manualActions;
    const kpis = [
      ["DAU", a.dau], ["WAU", a.wau], ["MAU", a.mau], ["Stickiness DAU/MAU", `${Math.floor((a.dau * 100) / (a.mau || 1))}%`],
      ["Messages", s.messages], ["Active members", s.activeUsers], ["Joins", s.joins], ["Verified", s.verified],
      ["Stopped at gate", s.gateFail], ["Left", s.leaves], ["Messages removed", s.deleted], ["High-severity", s.high],
      ["Bans + kicks", s.bans + s.kicks], ["Impersonators", s.impersonation], ["Member reports", s.reports],
      ["Automated actions", `${auto + manual ? Math.floor((auto * 100) / (auto + manual)) : 0}%`],
    ].map(([l, v]) => `<div class="kpi"><div class="v">${typeof v === "string" ? v : n(v)}</div><div class="l">${e(l)}</div></div>`).join("");
    const series = db.dailySeries(Math.max(days, 14));
    const dau = Object.fromEntries(db.dauSeries(Math.max(days, 14)));
    const labels = series.map((d) => d.day.slice(5));
    const chart1 = svgChart(labels, [["Daily active members", series.map((d) => dau[d.day] || 0)], ["Messages", series.map((d) => d.messages)]]);
    const chart2 = svgChart(labels, [["Removed", series.map((d) => d.blocked)], ["Joins", series.map((d) => d.joins)], ["Bans/kicks", series.map((d) => d.bans)]], "bar");
    const src = db.joinSources(start, end).map((r) => `<tr><td>${e(r.label || "—")}</td><td>${e(r.source)}</td><td class="n">${n(r.c)}</td><td class="n">${n(r.v)}</td><td class="n">${Math.floor((r.v * 100) / (r.c || 1))}%</td></tr>`).join("")
      || "<tr><td colspan=5 class='muted'>No joins yet.</td></tr>";
    const inv = db.topInviters(start, end).map((r) => `<tr><td><a href="/member?id=${r.uid}">${e(r.first_name || "user " + r.uid)}</a>${r.username ? " @" + e(r.username) : ""}</td><td class="n">${n(r.c)}</td></tr>`).join("")
      || "<tr><td class='muted'>—</td></tr>";
    const rev = db.openReviews(null, 15).map((r) => `<tr><td>#${r.id}</td><td>${e(r.kind)}</td><td>${e(r.target_name || "")}</td><td>${e((r.excerpt || "").slice(0, 70))}</td><td>${e(r.at.slice(0, 16))}</td></tr>`).join("")
      || "<tr><td class='muted'>Queue is empty 🎉</td></tr>";
    const body = `<div class="grid">${kpis}</div>
<div class="row"><div class="card"><h2>Daily active members & messages</h2>${chart1}</div><div class="card"><h2>Safety: removed messages, joins, bans/kicks</h2>${chart2}</div></div>
<div class="row"><div class="card"><h2>How members joined</h2><table><tr><th>Invite link / source</th><th>Type</th><th class="n">Joins</th><th class="n">Verified</th><th class="n">Pass rate</th></tr>${src}</table>
<p class="muted">Tip: create a named invite link per campaign or KOL to see exactly where members come from.</p></div>
<div class="card"><h2>Top inviters (link creators / adders)</h2><table><tr><th>Member</th><th class="n">Joins</th></tr>${inv}</table></div></div>
<div class="row"><div class="card"><h2>Languages spoken in chat</h2>${bars(db.chatLanguages(start, end), (k) => LANG_NAMES[k] || k)}</div>
<div class="card"><h2>Telegram app language (all members seen)</h2>${bars(db.appLanguages())}</div>
<div class="card"><h2>Why messages were removed</h2>${bars(s.byReason.map(([r, c]) => [r || "—", c]))}</div></div>
<div class="row"><div class="card"><h2>Open review queue</h2><table><tr><th>ID</th><th>Type</th><th>Member</th><th>Excerpt</th><th>When (UTC)</th></tr>${rev}</table></div></div>`;
    return this.page("Overview · KorrectBot", body, "", days);
  }

  members(days) {
    const [start, end] = this.period(days);
    const rows = this.db.topMembers(start, end, 200).map((r) => `<tr><td><a href="/member?id=${r.user_id}&days=${days}">${nameOf(r)}</a></td><td class="n">${n(r.msgs)}</td><td class="n">${r.days}</td>` +
      `<td>${e(LANG_NAMES[r.chat_lang] || r.chat_lang || "—")}</td><td>${e(r.language_code || "—")}</td><td>${e(r.join_source || "before bot")}</td><td>${e(r.join_label || "")}</td><td>${e((r.last_seen || "").slice(0, 16))}</td></tr>`).join("");
    const body = `<div class="card"><h2>Most active members — last ${days} day(s)</h2>
<form class="find" method="get" action="/member"><input name="id" placeholder="Look up a member by user ID"><input type="hidden" name="days" value="${days}"><button>Open</button></form><br>
<p><a href="/export/members.csv?days=${days}">⬇ Download CSV</a></p>
<table><tr><th>Member</th><th class="n">Messages</th><th class="n">Active days</th><th>Chats in</th><th>App lang</th><th>Joined via</th><th>Link / added by</th><th>Last seen (UTC)</th></tr>
${rows || "<tr><td class='muted'>No activity yet.</td></tr>"}</table></div>`;
    return this.page("Members · KorrectBot", body, "members", days);
  }

  member(userId, days) {
    const p = this.db.memberProfile(userId);
    if (!p) return this.page("Member", "<div class='card'>Member not found.</div>", "members", days);
    const u = p.user;
    const facts = [
      ["Name", `${u.first_name || ""} ${u.last_name || ""}`], ["Username", u.username ? "@" + u.username : "—"], ["User ID", u.user_id],
      ["Joined", (u.joined_at || "before the bot").slice(0, 16)],
      ["Joined via", `${u.join_source || (u.joined_at ? "unknown" : "before the bot")}${u.join_label ? " · " + u.join_label : ""}`],
      ["Verified", u.verified ? "yes" : "no"], ["App language", u.language_code || "—"],
      ["Messages (all time)", `${n(p.msgs)} on ${p.days} day(s)`], ["Messages (30 days)", `${n(p.msgs30)} on ${p.days30} day(s)`],
      ["Members they brought in", p.invited], ["Last seen (UTC)", (u.last_seen || "—").slice(0, 16)],
    ].map(([k, v]) => `<tr><th>${e(k)}</th><td>${e(v)}</td></tr>`).join("");
    const hist = p.history.map((h) => `<tr><td>${e(h.at.slice(0, 16))}</td><td class="sev-${e(h.severity)}">${e(h.action)}</td><td>${e(h.actor_name || "")}</td><td>${e(h.reason || "")}</td></tr>`).join("");
    const body = `<div class="row"><div class="card"><h2>Member profile</h2><table>${facts}</table><p><a href="/export/user.csv?id=${userId}">⬇ Moderation history CSV</a></p></div>
<div class="card"><h2>Languages in chat</h2>${bars(p.langs, (k) => LANG_NAMES[k] || k)}</div></div>
<div class="row"><div class="card"><h2>Messages per day (latest 30 active days)</h2>${bars(p.daily.map((r) => [r.day, r.count]))}</div>
<div class="card"><h2>Moderation history</h2><table><tr><th>When</th><th>Action</th><th>By</th><th>Reason</th></tr>${hist || "<tr><td class='muted'>Clean record.</td></tr>"}</table></div></div>`;
    return this.page("Member · KorrectBot", body, "members", days);
  }

  audit(days) {
    const rows = this.db.recentAudit(300).map((r) => `<tr><td>${e(r.at.slice(0, 19))}</td><td class="sev-${e(r.severity || "low")}">${e(r.action)}</td><td>${e(r.actor_name || "")}</td>` +
      `<td>${r.target_id ? `<a href="/member?id=${r.target_id}">${e(r.target_name || r.target_id)}</a>` : ""}</td><td>${e(r.reason || "")}</td><td>${e((r.detail || "").slice(0, 80))}</td></tr>`).join("");
    const body = `<div class="card"><h2>Audit log — latest 300 actions</h2>
<p><a href="/export/audit.csv?days=${days}">⬇ Export last ${days} days (CSV)</a> · <a href="/export/audit.csv">⬇ Export all</a></p>
<table><tr><th>When (UTC)</th><th>Action</th><th>By</th><th>Member</th><th>Reason</th><th>Detail</th></tr>${rows}</table></div>`;
    return this.page("Audit · KorrectBot", body, "audit", days);
  }

  /**
   * Handle one dashboard request.
   * @param {URL} url
   * @param {string | undefined} cookieHeader
   * @param {{ ip?: string, https?: boolean }} [client]
   * @returns {{ status: number, headers: Record<string, string>, body: string } | null} null when the path isn't a dashboard route
   */
  handle(url, cookieHeader, client = {}) {
    const token = this.s.dashboardToken;
    const paths = ["/", "/members", "/member", "/audit", "/export/audit.csv", "/export/members.csv", "/export/user.csv"];
    const path = url.pathname.replace(/\/+$/, "") || "/";
    if (!paths.includes(path)) return null;
    const headers = { ...SECURITY_HEADERS, "content-type": "text/html; charset=utf-8" };
    if (!token) return { status: 200, headers, body: "<h3>🛡 KorrectBot is running.</h3><p>Set DASHBOARD_TOKEN to open the dashboard.</p>" };
    const ip = client.ip || "?";
    if (this.throttle.blocked(ip)) return { status: 429, headers: { ...headers, "content-type": "text/plain", "retry-after": "900" }, body: "Too many attempts. Try again later." };

    const given = url.searchParams.get("token");
    if (given) {
      if (!safeEqual(given, token)) {
        this.throttle.fail(ip);
        this.app.log.warn(`dashboard: wrong token from ${ip}`);
        return { status: 401, headers, body: "<h3>Unauthorized</h3>" };
      }
      this.throttle.reset(ip);
      const clean = new URLSearchParams(url.searchParams);
      clean.delete("token");
      const qs = clean.toString();
      return {
        status: 303,
        headers: {
          ...SECURITY_HEADERS, "content-type": "text/plain", location: url.pathname + (qs ? `?${qs}` : ""),
          "set-cookie": `${COOKIE}=${sessionValue(token)}; HttpOnly; SameSite=Strict; Path=/; Max-Age=2592000${client.https ? "; Secure" : ""}`,
        },
        body: "",
      };
    }
    const cookie = new RegExp(`(?:^|;\\s*)${COOKIE}=([^;]+)`).exec(cookieHeader || "");
    if (!(cookie && safeEqual(cookie[1], sessionValue(token)))) {
      return { status: 401, headers, body: "<h3>Unauthorized</h3><p>Open the dashboard link with ?token=...</p>" };
    }
    const days = Math.min(Math.max(parseInt(url.searchParams.get("days") || "7", 10) || 7, 1), 365);
    const csvOut = (body, name) => ({ status: 200, headers: { ...headers, "content-type": "text/csv; charset=utf-8", "content-disposition": `attachment; filename="${name}"` }, body });
    const id = Number.parseInt(url.searchParams.get("id") || "0", 10) || 0;
    switch (path) {
      case "/": return { status: 200, headers, body: this.overview(days) };
      case "/members": return { status: 200, headers, body: this.members(days) };
      case "/member": return { status: 200, headers, body: this.member(id, days) };
      case "/audit": return { status: 200, headers, body: this.audit(days) };
      case "/export/audit.csv": {
        const d = url.searchParams.get("days") ? days : null;
        return csvOut(this.db.auditCsv({ days: d }), `audit_${d || "all"}d.csv`);
      }
      case "/export/members.csv": { const [s, en] = this.period(days); return csvOut(this.db.membersCsv(s, en), `members_${days}d.csv`); }
      case "/export/user.csv": return csvOut(this.db.auditCsv({ userId: id }), `user_${id}.csv`);
      default: return null;
    }
  }
}

const COOKIE = "kb_session";
const SECURITY_HEADERS = Object.freeze({
  "x-frame-options": "DENY",
  "x-content-type-options": "nosniff",
  "referrer-policy": "no-referrer",
  "cache-control": "no-store",
  "content-security-policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
});

/** constant-time string comparison */
function safeEqual(a, b) {
  const x = Buffer.from(String(a)), y = Buffer.from(String(b));
  return x.length === y.length && crypto.timingSafeEqual(x, y);
}

/** cookie value derived from the token, so the cookie never holds the token itself */
function sessionValue(token) {
  return crypto.createHmac("sha256", token).update("korrectbot-dashboard-session").digest("hex");
}

/** blocks an IP after too many wrong tokens (brute-force guard) */
class AuthThrottle {
  constructor(maxFailures = 10, windowMs = 15 * 60 * 1000) { this.max = maxFailures; this.window = windowMs; this.fails = new Map(); }
  recent(ip, now) {
    const list = (this.fails.get(ip) || []).filter((t) => now - t < this.window);
    if (list.length) this.fails.set(ip, list); else this.fails.delete(ip);
    return list;
  }
  blocked(ip, now = Date.now()) { return this.recent(ip, now).length >= this.max; }
  fail(ip, now = Date.now()) {
    if (this.fails.size > 10000) this.fails.clear(); // bound memory under a spray of IPs
    this.fails.set(ip, [...this.recent(ip, now), now]);
  }
  reset(ip) { this.fails.delete(ip); }
}

module.exports = { Dashboard, svgChart, AuthThrottle, safeEqual, sessionValue, COOKIE, SECURITY_HEADERS };
