# 🛡 KorrectBot

**A self-hosted Telegram moderation bot that blocks scams, phishing links, admin impersonators and spam, with a community analytics dashboard.**

KorrectBot is built for busy community groups (crypto, fintech, any brand with a public Telegram group) where scammers copy admin names, post look-alike links and DM members for seed phrases. It runs on your own server, keeps its data in a local SQLite file, and needs no paid services.

![KorrectBot dashboard with sample data](docs/dashboard-preview.png)

Two complete builds ship in this repo. They do the same job, so pick one:

| | [`python/`](python/) | [`node/`](node/) |
|---|---|---|
| Runtime | Python 3.11+ with python-telegram-bot 21 | Node.js 22.13+, no npm dependencies |
| Updates from Telegram | long polling | polling **or** webhook |
| Best for | a VPS with Docker | a VPS, or hosts that only run Node apps |
| Tests | 51 (incl. a real-process end-to-end test) | 29 (incl. a real HTTP webhook test) |

## What it does

**Keeps bots and raiders out**
- Join gate: new members are muted until they tap the right button (shield or a sum). Fail or time out and they're removed.
- Raid detection: a burst of joins switches on raid mode automatically and alerts admins.
- Probation: for the first 24 hours (and 10 messages), new members can't post links, media or forwards.

**Stops scams and phishing**
- Catches links, including hidden ones: `example[.]com`, `hxxps://`, text links, edited-in links and punycode look-alikes.
- Checks every link against your allowlist, your blocklist, public phishing feeds (MetaMask, ScamSniffer, Phishing.Database) and, if you add a key, Google Safe Browsing.
- Flags look-alike domains for your brand (`acme-airdrop.xyz`, `acrne.io`, `t.me/acme_support`) and official links that carry someone else's referral code.
- Removes scam phrases such as "DM me", "seed phrase" and "validate your wallet".

**Catches impersonators**
- Spots names and usernames that copy a real admin, including character swaps (`rn`→`m`, `0`→`o`, Cyrillic letters) and copied profile photos.
- Flags "support", "official" and "admin" style names, and restricts the account until an admin reviews it.

**Controls spam**
- Flood, repeated messages, mass tagging, sticker floods, and the same text sent from several accounts.
- A warning ladder with escalating mutes, then a ban.

**Gives admins one-tap control**
- Every alert goes to a private admin chat with buttons: delete, warn, mute, kick, ban, trust, allow or block a domain.
- `/warn`, `/mute 2h`, `/ban`, `/report`, `/verify @user` and more. See the [admin guide](docs/ADMIN_GUIDE.md).
- A full audit log, exportable as CSV.

**Shows how the community is doing**
- Web dashboard with DAU/WAU/MAU, stickiness, joins per invite link (so you can see which campaign or influencer brought real members), chat languages (English, Pidgin, Yoruba, Hausa, Igbo, Swahili, French and more), top members and moderation stats.
- A nightly digest posted to the admin chat.

## Quick start (VPS + Docker)

The full step-by-step guide for a fresh Ubuntu VPS is in **[docs/VPS_SETUP.md](docs/VPS_SETUP.md)**. In short:

```bash
git clone https://github.com/shykeys-data/korrectbot.git
cd korrectbot/python               # or: cd korrectbot/node
cp .env.example .env && nano .env  # bot token, group IDs, owner IDs, dashboard token
nano config.yaml                   # your brand: official links, admins, rules (node: config.js)
docker compose up -d --build
docker compose logs -f
```

Then send `/status` in your admin chat.

## Make it yours

The shipped config is a blank template, and every line you need to change is marked `CHANGE ME`. See **[docs/CONFIGURATION.md](docs/CONFIGURATION.md)** for what each setting does. The main ones:

- `group.name`: shown in the welcome message, the rules and the dashboard
- `links_policy.allowlist`: your official website, app and Telegram links
- `links_policy.lookalike_keywords`: your brand name, so look-alike domains are treated as phishing
- `protected_admins`: admin usernames to guard against impersonation (live group admins are protected automatically)
- `rules`, `welcome`, `reminders`: your community's wording

## Security

- Secrets live only in `.env`, which is ignored by git. Nothing secret is in this repo.
- The bot token is scrubbed from logs and from error alerts sent to Telegram.
- The dashboard token is swapped for an HttpOnly, SameSite=Strict session cookie on first use and stripped from the URL. Wrong tokens are rate-limited per IP, and pages send a strict Content-Security-Policy.
- All SQL uses bound parameters, and all dashboard output is HTML-escaped.
- Containers run as a non-root user on a read-only filesystem with all Linux capabilities dropped.

See [SECURITY.md](SECURITY.md) for how to report a problem.

## Development

```bash
# Python
cd python && pip install -r requirements-dev.txt
pytest && ruff check bot tests && mypy bot

# Node.js
cd node && npm test && npx eslint .
```

Continuous integration runs all of the above and builds both Docker images on every push ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)).

## Project layout

```
python/            Python build (bot/, tests/, config.yaml, Dockerfile, docker-compose.yml)
node/              Node.js build (src/, tests/, config.js, Dockerfile, docker-compose.yml)
docs/              VPS setup, configuration, admin guide
.github/workflows/ CI
```
