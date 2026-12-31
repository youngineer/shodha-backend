# Reading Workday employers from your own computer

Workday sites sit behind Cloudflare, which sometimes answers GitHub's shared servers with a bot challenge. A home connection may be
challenged less often, so no schedule on GitHub reads these employers. You run one command when you like. It saves the jobs in the
shared database, and the main run on GitHub publishes them.

The radar never tries to get past a challenge, wherever it runs.

Do not connect a self-hosted GitHub runner to this repo. It is public, and a pull request could then run code on your computer.

## Set up

1. Follow the quick start in the [README](../README.md) and put `DB_SERVICE_URI` in `.env`. The database is required, because your
   computer and GitHub have to share it. Add `GEMINI_API_KEY` so that local runs can read new postings with Gemini, and
   `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` and `LOGIN_PASSWORD` for their messages.
2. Check that `curl --version` lists `HTTP2` under Features. Workday is read with it. Without it the run falls back to Python's own
   client, which Cloudflare often challenges.
3. Turn off any VPN for this job. A VPN exit is shared by many people and may be challenged like a cloud server.
4. Try it with a few employers: `bin/workday --limit 3 --no-telegram`.
5. To start it from any folder, add an alias with your own path to your shell's settings:

   ```bash
   alias workday='/path/to/repo/bin/workday'
   ```

`bin/workday` runs `python -m radar workday-local` with the repo's `.venv`, and passes on every option.

## Commands

| Command | What it does |
|---|---|
| `bin/workday` | Reads every employer that is due, the longest-waiting first. No time limit |
| `bin/workday --limit 5` | Reads only the 5 longest-waiting |
| `bin/workday --only sifive altera` | Reads the employers you name, due or not. A name, tenant or id works |
| `bin/workday --no-telegram` | Saves without sending messages. The next main run on GitHub announces the new jobs |
| `bin/workday --publish` | Afterwards starts the "Publish the page" workflow. Needs the GitHub CLI `gh`, installed and signed in |
| `bin/workday --no-ignore-cooldown` | Skips employers that are still in a cooldown after a challenge. By default they are asked again (`--ignore-cooldown`) |

An employer is due when its last complete check is more than 10 hours old for chips, trading and the Singapore groups, and more than
20 hours old for the rest.

A local run saves the jobs, reads new postings with Gemini and sends the Telegram messages. It does not write the market overview, the
daily snapshot or `_site/`. The main run on GitHub does that.

The run asks once every 5 to 7.5 seconds. You can change that under `workday.local_run` in `config/settings.json`.

## Stop and continue

Press Ctrl+C at any time. The run finishes the current request, saves and prints a summary. Run the command again to continue from
there. A stopped run sends no messages, the next main run does. A second Ctrl+C stops at once.

Each employer is saved when it is finished, and list pages are saved as they are read.

## When the jobs appear on the page

They appear with the next main run on GitHub, which starts at 00:17, 06:17, 12:17 and 18:17 UTC, or at once with `--publish`.

## When Cloudflare challenges the run

After 3 employers in a row answer with a challenge, the run stops and prints a hint. If a VPN is on, turn it off or choose another
exit, then run the command again. A home connection can be challenged too, sometimes after the first few requests. Then wait a few
hours. What was read until then is saved.

## When a run on GitHub is working

Only one run writes at a time. The scheduled run writes in its last stage only, so you can start `bin/workday` while it is still reading sites.

- If a run on GitHub is already working, the local one waits up to 90 minutes. Press Ctrl+C to give up.
- If the scheduled run is waiting for the local one, the local run saves and stops, so that the scheduled one does not fail. Run the
  command again later to continue.

## Reminder

When Workday employers have had no complete check for 5 days, a Telegram message says so in one line, at most once a week.

## Testing GitHub's addresses

The "Workday employers" workflow still reads these employers from GitHub. It has no schedule. Start it by hand under Actions to see
whether GitHub's addresses are challenged. It asks more slowly, see `workday.own_run` in `config/settings.json`.
