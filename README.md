# 🌿 śōdha

A personal job radar for hardware and software roles. It reads the public job feeds of employers, sorts and scores the postings, publishes a private page and sends new matches to Telegram. GitHub Actions runs it every 6 hours, started by a small Cloudflare Worker, except for Workday employers, which you read with a local command. A Cloudflare Worker serves the page behind a password.

## Quick start

You need Python 3.12.

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp -n .env.example .env            # fill in the keys you have
.venv/bin/python -m radar run
.venv/bin/python -m http.server 8000 --bind 127.0.0.1 --directory _site
```

## Configuration

Employers, filters and limits are in `config/`. Keys go in `.env` on your computer and in the repository secrets on GitHub. Every one is optional for a local try.

| Name | For |
|---|---|
| `DB_SERVICE_URI` | Postgres. Without it, data is kept as JSON files in `data/` |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Alerts |
| `GEMINI_API_KEY` | Reading postings and writing the market overview |
| `RAPIDAPI_KEY` | JSearch |
| `LOGIN_PASSWORD` | The page's sign-in, 12 characters or more |
| `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID` | Publishing the page |

## Commands

| Command | What it does |
|---|---|
| `python -m radar run` | Reads the sources that are due and builds the page |
| `bin/workday` | Reads the Workday employers that are due, from your own computer, continuing where the last run stopped |
| `python -m radar check SOURCE ...` | Tests a job feed before you add it |
| `python -m radar telegram` | Checks the alert settings |
| `python -m pytest` and `npm test` | Tests |

## More

[Guide](docs/guide.md) · [Workday from your own computer](docs/workday-at-home.md) · [Design](DESIGN.md) · [Apache 2.0 license](LICENSE)
