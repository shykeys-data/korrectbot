# Admin guide

## How it behaves (in plain words)

- **New member joins.** They're muted and see "Tap the 🛡 shield". If they tap correctly, they're welcomed with the safety message. If they fail twice or wait more than 3 minutes, they're removed, but they can rejoin and try again.
- **First 24 hours and 10 messages.** New members can chat with text, but links, photos, files and forwards are removed. Unknown links go to the admin chat for review.
- **Phishing or fake brand link.** Deleted instantly. A new account posting one is **banned**. An established member gets a warning. Admins get a 🚨 alert (and a DM).
- **Someone copies an admin's name or photo, or calls themselves "<Brand> Support".** They're restricted (can't post) and admins get a 🎭 alert with buttons.
- **Spam.** Flooding, repeating the same message, mass-tagging, sticker floods, or the same text from several accounts are removed, followed by escalating mutes.
- **Scam phrases** ("dm me", "seed phrase", "validate your wallet", …) are removed and admins are alerted. New members also get a warning.
- Normal chat in English, Pidgin, Yoruba, Hausa, Igbo, Swahili, French and other languages is **not** touched.

Admins and anyone you `/trust` (for example KOLs or partner accounts) skip all filters.

## The admin chat

Every alert has buttons, so most moderation is one tap:

| Button | Effect |
|---|---|
| 🗑 Delete msg | removes the reported message (the other buttons stay so you can also warn or ban) |
| ⚠️ Warn | adds a warning (the ladder applies) |
| 🔇 Mute 24h / 🔊 Unmute | |
| 👢 Kick / ⛔ Ban | |
| ✅ Not a threat (trust) | clears a false impersonation flag: trusts and unmutes the member |
| ✅ Allow domain / 🚫 Blacklist domain | teaches the bot about a held link's domain for everyone |
| 👍 Dismiss | closes the item without action |

Each alert is stamped with who handled it, and every action goes into the audit log. `/reviews` lists anything still open.

## Commands

**Everyone:** `/rules` · `/admins` · `/verify @username` · `/report` (reply) · `/help` · `/id`

**Moderation** (admins; reply to a message, or give a user ID or @username):

| Command | Example |
|---|---|
| `/warn [reason]` | `/warn posting referral links` |
| `/unwarn` · `/warns` | |
| `/mute [time] [reason]` | `/mute 2h arguing` — units: `m h d w` |
| `/unmute` · `/kick [reason]` · `/ban [reason]` · `/unban` | |
| `/del` | delete the replied message |
| `/reviews` | open queue |

**Lists** (config admins):

| Command | Example |
|---|---|
| `/allowdomain` · `/unallowdomain` | `/allowdomain docs.example.com` |
| `/blockdomain` · `/unblockdomain` | `/blockdomain fake-claim.top` |
| `/blockword` · `/unblockword` | `/blockword re:\bfree\s+usdt\b` (regex) |
| `/trust` · `/untrust` | for KOLs, partners, the news-channel bot |
| `/blacklist` · `/unblacklist` | ban now, and auto-ban that account if it ever rejoins |
| `/lists` | show everything |

**Insights and audit:**

| Command | What you get |
|---|---|
| `/stats [days]` | safety + community report (DAU/WAU/MAU, languages, join sources, removals, automation share) |
| `/dau` | 14-day DAU chart and stickiness |
| `/userstats @user` | profile: how they joined (which invite link or who added them), messages, active days, languages, invites, warnings |
| `/history @user` | moderation history |
| `/export [days]` | audit log CSV |
| `/export members [days]` | member activity CSV (messages, active days, languages, join source) |
| `/export user <id>` | one member's history CSV |

Admin outputs typed in the main group are sent to you privately (or to the admin chat), so the group stays clean.

**Control:** `/raid on [minutes]` · `/raid off` · `/pinrules` · `/status` · `/reload`

## Analytics: getting the most out of it

- **How members joined.** Telegram tells the bot which invite link a member used. Create a **named invite link per campaign or KOL** (`KOL-Jane`, `X-AMA-Oct`, `Trivia-Night`, `Giveaway-500`). The dashboard then shows joins per link, how many passed verification (quality), and top inviters.
- **Activity.** DAU = members who sent at least one message that day (in `group.timezone`). WAU and MAU use 7 and 30 days. Stickiness = DAU ÷ MAU.
- **Languages.** "Chat language" is detected from what members write (English, Pidgin, Yoruba, Hausa, Igbo, Swahili, French, Portuguese, Arabic, Amharic, Zulu). "App language" is the language their Telegram app is set to. Very short messages ("ok", stickers) aren't counted.
- **Nightly digest.** At 23:55 (group time zone) the admin chat gets the day's summary.

## Tuning (`config.yaml` or `config.js`, then `/reload`)

| Seeing… | Change |
|---|---|
| Genuine members flagged as impersonators | Add them with `/trust`, raise `impersonation.name_similarity` (e.g. 0.9), or remove a keyword |
| Too many held links from established members | `links_policy.unknown_links_established: allow` (default) |
| Scammers slipping through with new link tricks | `/blockdomain`, add `lookalike_keywords`, enable Safe Browsing |
| Raid mode triggering during big campaigns | raise `raid.joins_threshold` before the campaign |
| Too many bot notices in the chat | `notices.enabled: false` (actions still happen, alerts still go to admins) |
| A phrase hitting normal Pidgin chat | remove it from `content.scam_phrases` |

## Measuring how well it works

- **Scam/phishing links removed before engagement.** Check "Messages removed" by reason on the dashboard. Removal happens within about a second of posting.
- **Bot accounts stopped at the gate.** "Stopped at gate" vs "Verified" KPIs, and the pass rate per invite link.
- **Reduction in manual moderation.** The "Automated actions %" KPI compares bot actions with admin actions.
- **False bans.** Review "Not a threat" clicks and `/unban`s in the audit log, and tune thresholds when they appear.
