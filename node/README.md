# KorrectBot — Node.js build

Node.js 22.13+ · built-in `node:sqlite` · polling or webhook · no npm dependencies (only the optional `jpeg-js` for photo checks).

See the [main README](../README.md) for features and [docs/VPS_SETUP.md](../docs/VPS_SETUP.md) to deploy.

## Run with Docker

```bash
cp .env.example .env && nano .env
nano config.js
docker compose up -d --build
```

The server listens on `127.0.0.1:3000` (dashboard, `/health`, and the webhook if `WEBHOOK_URL` is set). Put Caddy or Nginx in front for HTTPS.

## Run without Docker

```bash
npm install            # only installs the optional jpeg-js
cp .env.example .env && nano .env
npm start
```

Data (database, phishing-feed cache, and an editable copy of `config.js`) goes to `./data`, or to `DATA_DIR` if set.

## Develop

```bash
npm test               # 29 tests, including a real HTTP webhook test against a fake Telegram API
npx eslint .
```

## Layout

```
src/server.js          entry point: HTTP server, webhook, polling loop
src/router.js          routes each update to the handlers
src/handlers/          joingate, guard (links/spam/content), moderation, review, lists, info
src/safety/            text folding, link checker + phishing feeds, impersonation, flood, language detection
src/dashboard.js       web dashboard (auth, pages, inline-SVG charts, CSV exports)
src/jobs.js            scheduler tick: captcha timeouts, reminders, digest, feed refresh, raid watch
src/redact.js          keeps the bot token out of logs and alerts
src/tg.js              minimal Telegram Bot API client with 429 retry
tests/                 unit, flow and HTTP tests
```
