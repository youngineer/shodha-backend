# Reading Workday employers from your own computer

Workday sites sit behind Cloudflare, which sometimes answers GitHub's shared servers with a bot challenge. A home connection may be
challenged less often. The radar never tries to get past a challenge, wherever it runs: it leaves that employer alone for hours.

Do not connect a self-hosted GitHub runner to this repo. It is public, and a pull request could then run code on your computer.

## Set up

1. Follow the quick start in the README and put `DB_SERVICE_URI`, `GEMINI_API_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` and
   `LOGIN_PASSWORD` in `.env`. The database is required, because both computers have to share it.
2. Turn off any VPN for this job. A VPN exit is shared by many people and is challenged like a cloud server.
3. Try it once: `python -m radar run --workday-only`. It takes up to 45 minutes.
4. In the GitHub repo, open Settings, Secrets and variables, Actions, Variables, and add `WORKDAY_AT_HOME` with the value `true`. The
   scheduled Workday runs on GitHub are then skipped. The next main run publishes what your computer collected.

A run on your computer and one on GitHub never write at the same time. The second one waits up to 30 minutes, then stops with an error.

## Linux and macOS: cron

Run `crontab -e` and add one line with your own path:

```
17 */3 * * * cd /path/to/repo && .venv/bin/python -m radar run --workday-only >> "$HOME/radar-workday.log" 2>&1
```

## Windows: Task Scheduler

```
schtasks /Create /TN "Radar Workday" /SC HOURLY /MO 3 /TR "cmd /c cd /d C:\path\to\repo && .venv\Scripts\python -m radar run --workday-only >> %USERPROFILE%\radar-workday.log 2>&1"
```

A computer that is asleep skips its turn. Nothing is lost, because the next run continues from the saved position. After 48 hours
without a successful check you get a Telegram warning.
