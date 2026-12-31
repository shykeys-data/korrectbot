# KorrectBot — Python build

python-telegram-bot 21 · SQLite · long polling · standard-library dashboard.

See the [main README](../README.md) for features and [docs/VPS_SETUP.md](../docs/VPS_SETUP.md) to deploy.

## Run with Docker

```bash
cp .env.example .env && nano .env
nano config.yaml
docker compose up -d --build
```

The dashboard listens on `127.0.0.1:8080` (put Caddy or Nginx in front for HTTPS). `GET /health` returns `ok`.

## Run without Docker

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env && nano .env     # also uncomment the DB_PATH / CONFIG_PATH lines
python -m bot.main
```

## Develop

```bash
pip install -r requirements-dev.txt
pytest                 # 51 tests, including a real-process end-to-end test against a fake Telegram API
ruff check bot tests
mypy bot
```

## Layout

```
bot/main.py            entry point, handler registration, error alerts
bot/config.py          .env + config.yaml loading
bot/handlers/          joingate, guard (links/spam/content), moderation, review, lists, info
bot/safety/            text folding, link checker + phishing feeds, impersonation, flood, language detection
bot/dashboard.py       web dashboard (auth, pages, CSV exports)
bot/redact.py          keeps the bot token out of logs and alerts
bot/db.py              SQLite storage
tests/                 unit, flow, security and end-to-end tests
```
