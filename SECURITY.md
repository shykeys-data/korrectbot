# Security policy

## Reporting a problem

Please don't open a public issue for security problems. Use GitHub's private
[**Report a vulnerability**](https://github.com/shykeys-data/korrectbot/security/advisories/new) form instead.
Include what you found, how to reproduce it, and which build (Python or Node) is affected. You'll get a reply within a few days.

## What the bot protects

- **Secrets** (`BOT_TOKEN`, `DASHBOARD_TOKEN`, `WEBHOOK_SECRET`) are read from `.env` only, never committed, and scrubbed from logs and error alerts.
- **Dashboard**: the access token is exchanged for an HttpOnly, SameSite=Strict session cookie (Secure behind HTTPS) that holds an HMAC of the token, not the token itself. It is then removed from the URL. Wrong tokens are rate-limited per IP (10 attempts per 15 minutes). Pages send `Content-Security-Policy: default-src 'none'`, `X-Frame-Options: DENY`, `Cache-Control: no-store` and `Referrer-Policy: no-referrer`. All output is HTML-escaped.
- **Webhook** (Node): the URL path contains a secret, and Telegram's `X-Telegram-Bot-Api-Secret-Token` header is checked in constant time.
- **Database**: every query uses bound parameters.
- **Containers**: non-root user, read-only root filesystem, all Linux capabilities dropped, `no-new-privileges`, and ports published on `127.0.0.1` only.

## Operator checklist

- Generate tokens with `openssl rand -hex 32`, and never paste them in chats or screenshots.
- Serve the dashboard only over HTTPS (see [docs/VPS_SETUP.md](docs/VPS_SETUP.md)).
- Keep `CONFIG_ADMIN_IDS` short if many people are group admins.
- If a token leaks: revoke it in @BotFather (`/revoke`), put the new one in `.env`, and run `docker compose up -d`.
