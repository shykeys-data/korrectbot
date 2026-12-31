# Configuration

KorrectBot has two kinds of settings:

- **Secrets and IDs** go in `.env`: bot token, chat IDs, owner IDs, dashboard token. Changes need a restart (`docker compose up -d`).
- **Behaviour** goes in `config.yaml` (Python) or `config.js` (Node): your brand, links, rules, thresholds and messages. Edit it, then send `/reload` in Telegram. If the file has a syntax error, the bot keeps the old settings and tells you.

Both config files have the same sections and setting names. Lists you change from Telegram (`/allowdomain`, `/blockdomain`, `/blockword`, `/trust`, `/blacklist`) are stored in the database and added on top of the file.

## Before launch: the `CHANGE ME` lines

| Setting | What to put |
|---|---|
| `group.name` | Your community's name. It replaces `{group}` in the welcome message and rules, and appears on the dashboard. |
| `group.timezone` | An IANA name such as `Africa/Lagos`, `Africa/Nairobi` or `Europe/London`. Reminders, the nightly digest (23:55) and the dashboard use it. |
| `group.news_channel` | Optional: the username of your announcements channel. Forwards from it are always allowed. |
| `protected_admins` | Admin usernames and display names to guard against impersonation. Current group admins are protected automatically, so list extra people here (for example staff who aren't group admins). |
| `links` | Buttons shown under the welcome and `/help` messages. |
| `links_policy.allowlist` | Your official domains and Telegram links. Subdomains are included, so `example.com` also allows `app.example.com`. A domain with a path (`t.me/YourGroup`) only allows that path. |
| `links_policy.lookalike_keywords` | Your brand name(s), e.g. `["acme"]`. Any non-official domain containing it, even disguised (`acrne`, `4cme`, `асме`), is treated as phishing. |
| `links_policy.allowed_referral_codes` | Your own referral or promo codes. An official link carrying any other code is removed as referral spam. |
| `impersonation.keywords` | Add your brand name so "Acme Support" style names are caught. |
| `welcome.message`, `rules`, `reminders.messages` | Your wording. Telegram HTML is allowed (`<b>`, `<i>`, `<a href>`). |

## Sections

| Section | Controls |
|---|---|
| `join_gate` | The join check: `mode` (`button` or `math`), `timeout_seconds` (default 180, friendly to slow mobile data), `max_wrong_answers`, hiding join/leave messages. |
| `raid` | Raid mode: how many joins in what window trigger it, how long it lasts, a stricter check during raids, and an emergency `kick_all_new_joins`. |
| `links_policy` | Allowlist, blacklist, `promo_domains` (other exchanges and referral hubs), and what happens to unknown links from new members (`quarantine` sends them to admins for review). |
| `feeds` | Public phishing-domain feeds and how often to refresh them (`refresh_hours`). |
| `impersonation` | Name keywords, `name_similarity` (0–1; higher is stricter about what counts as a copy), profile-photo comparison, and the `action` (`restrict` lets an admin review first; `ban` is immediate). |
| `flood` | Message rate, repeats, coordinated spam across accounts, mentions, emojis, stickers, channel forwards, and the escalating `mute_ladder`. |
| `content` | `scam_phrases` (removed and reported to admins) and `banned_words` (whole word; prefix `re:` for a regular expression). |
| `probation` | New-member limits: `hours` and `messages`, whether both or either must pass, and what's blocked meanwhile (links, media, forwards). |
| `warnings` | How long warnings last (`expire_days`) and the `ladder` of mutes, kick and ban. |
| `notices` | The short "message removed" notes in the group, and how quickly they disappear. |
| `welcome`, `rules`, `reminders` | Onboarding text and the times of daily safety reminders. |
| `alerts` | Whether high-severity alerts are also sent by DM to `ALERT_USER_IDS`, and a cooldown so a raid doesn't flood admins' DMs. |

## `.env` reference

| Variable | Required | Meaning |
|---|---|---|
| `BOT_TOKEN` | yes | From @BotFather. |
| `GROUP_CHAT_ID` | yes | The main group's ID (send `/id` there). Use `-1` for the first start. |
| `ADMIN_LOG_CHAT_ID` | recommended | The private admin chat for alerts and review buttons. |
| `OWNER_IDS` | recommended | Comma-separated Telegram user IDs with full control. |
| `DASHBOARD_TOKEN` | for the dashboard | Long random string (`openssl rand -hex 32`). Empty = dashboard pages off. |
| `CONFIG_ADMIN_IDS` | no | Restricts list and config commands to these users. Empty = every group admin. |
| `ALERT_USER_IDS` | no | Who gets high-severity DMs. Defaults to `OWNER_IDS`. |
| `SAFE_BROWSING_API_KEY` | no | Google Safe Browsing key, for checking unknown links. |
| `TELEGRAM_API_BASE` | no | Only for a self-hosted Bot API server. |
| `LOG_LEVEL` | no | `INFO` (default) or `DEBUG`. |
| `WEBHOOK_URL`, `WEBHOOK_SECRET` | Node only | Switch from polling to webhooks. Needs HTTPS. |
| `TICK_TOKEN` | Node only | Token for the optional `/tick` trigger URL. Defaults to `DASHBOARD_TOKEN`. |
