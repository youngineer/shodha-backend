# Guide

Everything the [README](../README.md) leaves out.

## Cost

| Service | Needed? | Card, paid plan or trial? |
|---|---|---|
| GitHub Actions | Yes | No, for a public repo |
| Cloudflare Workers | Yes, to publish the page | No. The [free plan](https://developers.cloudflare.com/workers/platform/pricing/) allows 100,000 requests a day, and opening the page takes about 15. Cloudflare Access is not used, because it [asks for payment details](https://developers.cloudflare.com/cloudflare-one/setup/) even on its free plan |
| Cloudflare R2 | For the PDFs in Applications | **Check before turning it on.** The [free tier](https://developers.cloudflare.com/r2/pricing/) has 10 GB of storage and 10 million reads a month, but R2 has to be added to the account first, and Cloudflare may ask for payment details there |
| Greenhouse, Lever, Ashby, Workday and SuccessFactors feeds | Yes | No key and no account |
| Layerbase for PostgreSQL | Optional | No card and no end date on the [free plan](https://layerbase.com/pricing), with 5 GB of storage. A free database sleeps after 15 idle minutes and wakes on the next connection in about 1 to 5 seconds. Runs wait for that. Copy the direct address, not the pooled one |
| Telegram bot | Optional | No |
| Gemini API | Optional | Has a free tier, see the [pricing page](https://ai.google.dev/gemini-api/docs/pricing). Don't link a billing account. Google may use free-tier prompts to improve its products. The text of public job postings and the totals on the page are sent, and nothing about you except the one-line search goal in `radar/enrich.py`. The local command `sara` also sends resume bullets, see [Interview dossiers](#interview-dossiers-with-sara) |
| JSearch on RapidAPI | Optional | **Check before subscribing.** [RapidAPI's docs](https://docs.rapidapi.com/v2.0/docs/api-pricing) say APIs with paid tiers need a card even for the free plan. If it asks for one, leave `RAPIDAPI_KEY` blank |

Collecting works with all the keys blank. Publishing needs the Cloudflare ones. Skipped features are listed on the page: open the "company feeds" link at the bottom.

## Where the data lives

- **With `DB_SERVICE_URI` set:** jobs, full Workday descriptions, daily snapshots, the figures and overview of every run, health and the request counters are in Postgres, in the `job_radar` schema. The tables are created on the first run. The repo gets only `data/last_run.json`, and only from runs on GitHub.
- **With it blank:** the same data is kept as JSON files in `data/`.
- **Your applications:** they belong to a sibling project, setu, which keeps them in the `autofill` schema of the same database and their PDFs in a private R2 bucket. This project only reads both, see [Applications](#applications).

The web page never connects to the database. Each run writes the page's data as static files. If the database can't be reached, the run stops with an error and the last published page stays up.

You can query it directly, for example:

```sql
select company, title, city, min_years, url from job_radar.jobs
where closed_at is null and track = 'FPGA/RTL' and region = 'APAC' order by first_seen desc;
```

## Run it on your computer

You need Python 3.12.

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp -n .env.example .env          # fill in any keys you have; -n keeps an existing file
.venv/bin/python -m radar run
.venv/bin/python -m http.server 8000 --bind 127.0.0.1 --directory _site
```

Then open http://localhost:8000. This copy has no sign-in and keeps your marks in the browser only. With `DB_SERVICE_URI` set, `_site/` also holds your applications, so keep `--bind 127.0.0.1`: without it, anyone on your network can read them. PDFs do not open in this copy.

To try it with the sign-in, you need Node 22.19 or later:

```bash
npm ci
echo 'LOGIN_PASSWORD="a password for testing"' > .dev.vars   # ignored by git
npx wrangler dev                                             # http://localhost:8787
```

| Command | What it does |
|---|---|
| `python -m radar run` | Fetches the companies that are due, updates `data/` and builds `_site/` |
| `python -m radar run --all` | Fetches every company now |
| `python -m radar run --only greenhouse-imc` | Fetches only the companies you name, due or not |
| `python -m radar run --no-workday --no-jsearch --no-boards --no-notify --no-gemini` | Leaves out the parts you name |
| `bin/workday` | Reads the Workday employers that are due and saves them in the database. Works from any folder, see [Workday](#workday) |
| `python -m radar workday-local` | The same, without the wrapper |
| `python -m radar run --workday-only` | The slower Workday run that the manual workflow on GitHub uses |
| `python -m radar run --force-overview` | Writes the market overview even when no job is new |
| `python -m radar run --dry-run --only greenhouse-imc` | Uses temporary files in `.cache/dry-run`: no database and no alerts. It still makes real requests and replaces `_site/` |
| `python -m radar telegram` | Checks the Telegram settings without sending a message, and prints the chat ids the bot can write to |
| `python -m radar telegram --preview` | Prints the alerts for the saved jobs without sending them |
| `python -m radar summary` | Sends the summary of a run. Only the last job of Job Radar on GitHub uses it |
| `python -m radar copy-to-db` | Copies existing JSON data into an empty database, once |
| `python -m radar build` | Rebuilds the page from saved data, without the network |
| `python -m radar sync-vectors` | Delta-syncs up to 10,000 priority open jobs into Cloudflare Vectorize (`shodha-jobs`) for Meaning search, capped at 2,000 estimated Neurons per run |
| `python -m radar check greenhouse imc` | Tests a company feed before you add it |
| `npm test` | Runs the sign-in tests in Cloudflare's own runtime, and the tests of the page's helpers |
| `python -m pytest` | Runs the tests. Set `RADAR_TEST_DB_URI` to also test Postgres, in a temporary schema |

With the database, runs on your computer and on GitHub share the same data and JSearch counter. Without it, run `git pull` first and commit `data/` afterwards, so both count the same requests.

## Set up GitHub

1. Push this folder to a **public** repo.
2. Set up the page's private host at Cloudflare:
   1. Create a free account at [dash.cloudflare.com](https://dash.cloudflare.com/sign-up) and open **Workers & Pages** once. It shows your subdomain, which ends in `workers.dev`, and your **Account ID**. If it asks you to choose a subdomain, do that.
   2. Go to **Manage account > Account API tokens > Create Token**. Choose **Edit Cloudflare Workers** under **Custom**, limit it to your account, and copy the token. This template already includes the R2 permission. If you use a custom or older token, check that it has **Workers R2 Storage: Edit**.
   3. In `wrangler.jsonc`, `bucket_name` under `r2_buckets` has to be the private bucket setu stores its PDFs in, and that bucket has to be in this same account.
3. Go to **Settings > Secrets and variables > Actions** in the GitHub repo and add these secrets:

   | Secret | Needed? | Used for |
   |---|---|---|
   | `CLOUDFLARE_ACCOUNT_ID` | Yes | Publishing the page |
   | `CLOUDFLARE_API_TOKEN` | Yes | Publishing the page, plus optional Workers AI + Vectorize semantic search sync |
   | `LOGIN_PASSWORD` | Yes | Signing in to the page, and reading your marks for the alerts. At least 12 characters. Use a long random one from a password manager |
   | `DB_SERVICE_URI` | Optional | Postgres storage |
   | `RAPIDAPI_KEY` | Optional | JSearch |
   | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Optional | New matching jobs, and the best one you have not applied to, see [Telegram alerts](#telegram-alerts) |
   | `GEMINI_API_KEY` | Optional | Reading new postings and the market overviews, see [below](#how-gemini-is-used) |
   | `CF_AI_GATEWAY_ID`, `CF_AI_GATEWAY_TOKEN` | Optional | Route Gemini requests (pipeline and `sara`) through Cloudflare AI Gateway for free caching and observability; falls back directly to Google AI Studio when unset or unavailable |

4. Go to **Actions > Job Radar > Run workflow** to start it straight away. Telegram alerts begin with the second run overall.

The four workflows are in `.github/workflows/`:

| Workflow | Starts | What it does |
|---|---|---|
| **Job Radar** | Every 6 hours by [the clock](#set-up-the-clock), or by hand | Reads every source except Workday on several machines at once, sends the alerts and publishes the page, see [below](#the-stages-of-a-scheduled-run) |
| **Job Radar backup** | 45 minutes after each of those times | Starts Job Radar if that time has no run yet, and tells you on Telegram that the clock missed it. GitHub can be hours late with this |
| **Publish the page** | By hand, or with `bin/workday --publish` | Rebuilds the page from the saved jobs, without reading any source |
| **Workday employers** | By hand | Reads Workday from GitHub's addresses, to test whether they are challenged |

For Telegram, open your bot and press **Start** first. A bot can't message you until you do. Then run `python -m radar telegram`, which prints your chat id, and put that number in `TELEGRAM_CHAT_ID` in `.env` and in the GitHub secret. "HTTP 400 chat not found" means this number is wrong.

The page is at `https://shodha.YOUR-SUBDOMAIN.workers.dev`, and the **Publish** step of a run prints the address. Each run commits to `data/`, which also stops GitHub from disabling the backup's schedule after 60 days without activity.

### Set up the clock

GitHub often starts its own schedules hours late. So a second Worker, `shodha-clock` in `clock/`, starts Job Radar at 00:17, 06:17, 12:17 and 18:17 UTC. It has no public address, and it is separate from the page because its GitHub token can also cancel runs, delete their logs and disable workflows.

1. Create a token under [Fine-grained tokens](https://github.com/settings/personal-access-tokens/new). Choose **Only select repositories** and this repo. Under **Permissions > Repository permissions**, set **Actions** to **Read and write**. GitHub adds **Metadata: Read-only** by itself. Add nothing else, and note the expiry date.
2. If your repo has another name, change `REPO` in `clock/wrangler.jsonc`.
3. Deploy it from this folder, then store its four secrets. Each command asks for the value, so nothing ends up in a file or in the shell's history:

   ```sh
   npx wrangler deploy --config clock/wrangler.jsonc
   npx wrangler secret put GITHUB_TOKEN --config clock/wrangler.jsonc
   npx wrangler secret put GITHUB_TOKEN_EXPIRES --config clock/wrangler.jsonc
   npx wrangler secret put TELEGRAM_BOT_TOKEN --config clock/wrangler.jsonc
   npx wrangler secret put TELEGRAM_CHAT_ID --config clock/wrangler.jsonc
   ```

   `GITHUB_TOKEN_EXPIRES` is the date from step 1, like `2027-03-31`.

Cloudflare can take 15 minutes until the times count. To see each start, open `shodha-clock` in the Cloudflare dashboard.

- **If a start fails,** you get a Telegram message with the reason. Errors that can pass are tried three times within a few minutes, and each time it first looks whether a run has begun, so there are no double runs.
- **Before the token expires,** you get a message once a day from 14 days before. Create a new token, then store it and its date again with the two `GITHUB_TOKEN` commands. GitHub also removes tokens that were not used for a year.
- **After a change in `clock/`,** deploy it again. Runs on GitHub don't do that. The secrets stay.
- **To stop the schedule,** disable **Job Radar backup** on GitHub first, then delete the Worker. Otherwise the backup keeps starting runs.

### The stages of a scheduled run

| Stage | Machines | Secrets | What it does |
|---|---|---|---|
| `prepare` | 1 | Database | Chooses the employers that are due and writes what the readers need to know: ids and titles of saved jobs, which texts are missing, how far each list was read, cooldowns |
| `scrape` | 6 side by side | None | Each reads one shard and records what the sites answered. No database, no Gemini, no messages |
| `merge`, first half | 1 | All | Plays the recordings back through the code of a normal run and publishes the page |
| `merge`, second half | The same one | All | Does the slow rest: JSearch, Gemini, Telegram, semantic search. Then publishes the page again |
| `tell` | 1 | Database, Telegram | Sends the [summary of the run](#the-summary-of-a-run), also when a stage before it failed |

A `test` job runs beside them. Nothing waits for it.

The shards are listed in `SHARDS` in `radar/shards.py`, and the matrix in `radar.yml` has the same names. A platform is never split, because it counts all requests together. All Eightfold employers are in one shard of their own. A new adapter has to be added to a shard, and a test checks that.

- **A shard that fails** costs only its own employers. They keep their jobs, nothing is closed, and they are first in line in the next run. The others are saved as usual.
- **Time limit:** each shard starts no new employer after 30 minutes (65 for Eightfold). Three minutes later it sends no request at all, and saves what it has.
- **The summary** of the run on GitHub has a table with the time, the results and the problems of each shard.
- **Public files:** the stages pass files as artifacts, which anyone signed in to GitHub can download for a day. They hold public postings, with their full text, and the state listed above. Gemini's readings, applications and keys are never in them.
- **Two pages in one run:** the first has every new job, but not yet what Gemini reads in them or what JSearch finds. It closes no job beyond the normal rule for employers' own lists and sends no message.
- **When Telegram or your applications fail,** the run goes on and publishes the final page with everything that was saved. Then its last step fails the run and names the part. The log says why.
- **When JSearch, Gemini or semantic search fails,** the final page is published as well, and the run stays green with a warning. If the same service fails three times in a row, the run is marked as failed, and so is every later one in which it fails, until it works again. Runs that had nothing to ask that service don't count, and neither do runs in which Gemini was out of quota. JSearch is asked once a day, so there it takes three days.
- **When Gemini has only run out of quota,** the run shows a warning and stays green. The postings it did not read wait for a later run.
- **Any other error after the first page,** such as a lost database or a page that cannot be built, fails the run at once. So does a page that does not pass the privacy check. The final page is then not published, and the first one stays online.
- **Times:** the summary shows how long each phase took and how much of it was waiting for the database.
- **To repeat a failed merge,** choose **Re-run failed jobs** within a day. Merging the same files twice changes nothing.

To try the stages on your computer without the database and without alerts:

```bash
python -m radar prepare --state /tmp/radar/state --dry-run
python -m radar scrape greenhouse --state /tmp/radar/state --results /tmp/radar/results --limit 5
python -m radar merge --state /tmp/radar/state --results /tmp/radar/results --dry-run --no-gemini --no-jsearch
```

## Sign-in

- **What is protected:** everything on the page, including the data files, your applications and their PDFs. `worker/index.js` checks every request. Without a sign-in it serves only the sign-in page with its style, icon, theme script and font. If `LOGIN_PASSWORD` is missing or too short, nobody gets in.
- **What is not protected:** the code, the company lists and the run logs, because the repo is public. With JSON storage the collected jobs in `data/` are public too, with Postgres they are not.
- **Your marks:** Saved, Applied and Hidden are kept in a small database that belongs to the Worker, so every device you sign in on shows the same ones. The browser keeps a copy. Marks you make offline are sent later, and the newest change of a mark counts on every device.
- **Marks that are only in one browser** are never replaced or uploaded without asking. The page shows how many there are, and you choose to upload, export or discard them. A mark you removed on one device is remembered as removed, so another device doesn't bring it back. Importing a file does, because that is a new change.
- **When a mark can't be saved** the footer says so until it works, and the page tries again every minute. Signing out warns you first if that would lose marks.
- **Signing in** lasts 30 days on each device. **Sign out** is the door icon at the top right.
- **Wrong passwords:** five from one address block that address for 15 minutes.
- **Changing or resetting the password:** change the `LOGIN_PASSWORD` secret and run **Job Radar**. This also signs every device out. Your marks stay.
- **After each publish** the run checks that the data can't be read without signing in, and fails if it can. This covers the applications and the PDF address too.

## Applications

The page now holds personal data: which jobs you applied to and when, the job descriptions, and the PDFs you sent.

- **What the tab shows:** every application setu logged, newest first, with the job description, the exact PDF and a link to the posting. Jobs you marked Applied without a record from setu come last, as "Marked here, details not available yet".
- **When it changes:** each run writes the list again, so a new application appears after the next one. A mark shows at once.
- **Marks:** you can set or remove Applied here. That never deletes an application, a description or a PDF.
- **Where the data goes:** from the database into `_site/data/applications.json` and `_site/data/applications/`, and nowhere else. `_site/` is not in git and is published behind the sign-in. Nothing goes to the logs, Telegram or Gemini. Only `sara`, which you run yourself, sends resume bullets to Gemini.
- **PDFs:** the Worker reads them from R2 through the `PDFS` binding in `wrangler.jsonc`, at `/api/pdfs/<sha256>` and only after the sign-in. It has no code that writes, deletes or lists files. Keep public access to the bucket turned off.
- **If the database can't be read:** the page is still published, and the tab says the records are unavailable. A run without `DB_SERVICE_URI` and a dry run do the same.

### Moving from GitHub Pages

The old public page stays online until you remove it, and its marks exist only in the browser you used.

1. On the old page, open **Export and backup > Export marks**.
2. Add the secrets above, run **Job Radar**, and sign in at the new address.
3. Open **Export > Import marks** there and choose the file.
4. In the GitHub repo, go to **Settings > Pages** and choose **Unpublish site**.

## Telegram alerts

- **New jobs:** after each run you get the new jobs that suit you, FPGA and hardware first and software after. Up to five jobs are one message. More are split by track, five to a message, with at most four messages per run. Only the first one makes a sound.
- **Your top pick:** the last message is the open job with the highest score that you have not marked Applied or Hide. When nothing is new, it comes on its own, 20 hours or more after the last one.
- **How it knows:** the run signs in to your page with `LOGIN_PASSWORD` and reads your marks. If it can't, you still get the new jobs, but no pick, because it could be one you applied to already.
- **New sources:** jobs that were already up when a source is read for the first time go to the page without an alert each. One message says how many. Jobs posted in the 7 days before that reading are still sent, see `first_load_days`.
- **Settings:** the limits are under `telegram` in `config/settings.json`. `site_url` there is the address of your page, change it if you use your own copy.

### The summary of a run

After each **Job Radar** run, once the final page is online and the data is committed, one more message sums it up. It makes a sound only when GitHub shows the run as failed.

- **Jobs:** the same number as on the page, where a posting and its copies count once. The lines always add up: before, plus new and reopened, minus closed, is now. More lines appear when they are needed: jobs no longer followed, such as those of an employer you removed, and repeats that were merged into one or are now shown apart.
- **Before** is the last page that a Job Radar run finished. What a local Workday run saved since then is counted too, and so is what a run that failed halfway had saved. The first summary has nothing to compare with and shows only the total.
- **Reopened** are jobs that were first seen earlier and were not on the last page.
- **Sources:** the employers this run was due to read. A failed one is tried again in the next run.
- **Gemini:** the postings it read and the requests left today for each model.
- **Free limits:** Workers AI and Vectorize appear from 80% of the daily Neurons or the stored dimensions. The Neurons are our estimate and do not include searches on the page. Vectorize's monthly limit on queries is not checked.
- **When a run stops early,** the message is short. It names the failed step and links to the run. A run you cancel sends nothing.
- **When the summary can't be sent, or the database loses its numbers,** its job fails, so GitHub shows the run as failed.
- **Where the numbers are:** in the documents `run_summary` and `summary_page` in the database. The logs of the repo are public and say only whether the message was sent. Without `DB_SERVICE_URI` the message has no numbers. Runs on your computer send no summary.

## Add a company

1. Find the feed from the company's job links:

   | Job link looks like | Command |
   |---|---|
   | `boards.greenhouse.io/SLUG` or `job-boards.greenhouse.io/SLUG` | `python -m radar check greenhouse SLUG` |
   | `jobs.lever.co/SLUG` | `python -m radar check lever SLUG` |
   | `jobs.eu.lever.co/SLUG` | `python -m radar check lever SLUG eu` |
   | `jobs.ashbyhq.com/SLUG` | `python -m radar check ashby SLUG` |
   | `TENANT.SERVER.myworkdayjobs.com/SITE` | `python -m radar check workday TENANT SERVER SITE` |
   | `HOST/job/Some-Title/1234567/`, a SuccessFactors site | `python -m radar check successfactors HOST` |
   | `HOST/BRAND/job/Some-Title/1234567/`, when you want one brand | `python -m radar check successfactors HOST BRAND` |
   | `jobs.smartrecruiters.com/SLUG` | `python -m radar check smartrecruiters SLUG`, refused for now, see below |
   | A page with `/careers/job/NUMBER`, an Eightfold site | `python -m radar check eightfold HOST DOMAIN` |
   | `HOST/hcmUI/CandidateExperience/en/sites/SITE`, Oracle Recruiting | `python -m radar check oracle HOST SITE` |
   | `HOST/COUNTRY/LANGUAGE/job/ID/Some-Title`, a Phenom site | `python -m radar check phenom HOST SLUG COUNTRY/LANGUAGE` |
   | `HOST/PATH/SearchJobs`, an Avature site | `python -m radar check avature HOST PATH` |
   | `TENANT.taleo.net/careersection/SECTION` | `python -m radar check taleo TENANT SECTION` |
   | `jobs.jobvite.com/SLUG` | `python -m radar check jobvite SLUG` |
   | `apply.workable.com/SLUG` | `python -m radar check workable SLUG` |
   | `SLUG.recruitee.com` | `python -m radar check recruitee SLUG` |
   | `SLUG.teamtailor.com` | `python -m radar check teamtailor SLUG` |
   | `SLUG.jobs.personio.de` | `python -m radar check personio SLUG` |
   | `SLUG.bamboohr.com/careers` | `python -m radar check bamboohr SLUG` |
   | `SLUG.breezy.hr` | `python -m radar check breezy SLUG` |
   | `SLUG.applytojob.com`, JazzHR | `python -m radar check jazzhr SLUG` |
   | Any site whose sitemap lists `/job/CITY/TITLE/NUMBER/NUMBER` | `python -m radar check sitemap HOST` |

2. Check that the jobs it prints belong to the right company.
3. Copy the line it prints into `config/companies.json` and set the name.

Optional settings for an entry:

| Setting | Effect |
|---|---|
| `"group": "chips"`, `"trading"` or `"singapore"` | Checks the company on every run. Without a group it is checked once a day |
| `"trends_only": true` | Counts its jobs in Market trends, but keeps them out of "Fits me" and Telegram alerts. They are still under "All jobs", marked "Trends only" |
| `"investors": ["Y Combinator"]` | Marks the company as a startup and shows its investors |
| `"company_type": "Enterprise"` | Sets the type directly. Without it, companies with investors are startups, the trading group is "HFT / Quant" and the rest are "Enterprise" |
| `"default_country": "JP"` | The two-letter country to use when a job's location doesn't name one |
| `"host": "wd3.myworkdaysite.com"` | For Workday sites that are not on `myworkdayjobs.com` |

To see whether a company is covered already, open **Feeds** at the bottom of the page and use **Find a company**.

`config/companies_failed.json` lists employers that were looked for and are not read, with the date and the reason. Nothing reads it. Where the reason is "found but not checked yet", it gives the command that checks the Workday site. A board in `companies.json` with 0 jobs is not a failure.

## When companies are checked

- **Every run:** companies in the groups under `schedule.every_run_groups` in `config/settings.json`.
- **Once a day:** all others. Each run takes the quarter that has waited longest, so a late or missed run needs no fixing.
- **Speed:** at most 6 hosts at a time per machine and one request at a time to each. All of Workday counts as one host, and so does all of Eightfold.
- **Time limit:** `python -m radar run` starts no new company after 55 minutes. On GitHub each shard has [its own limit](#the-stages-of-a-scheduled-run). The ones left over go first next time.
- **Workday:** nothing on GitHub reads these employers on a schedule. You run `bin/workday` when you like, and the main run publishes the jobs it saved, see [Workday](#workday). An employer is due 10 hours after its last complete check if it is in one of the groups above, and after 20 hours otherwise.
- **One run at a time:** a run holds a lease in the database. The scheduled run on GitHub needs it only for its last stage, so `bin/workday` can work while the sites are being read. A second one, also on another computer, waits up to 30 minutes and then stops with an error. `bin/workday` waits up to 90 minutes. If the scheduled run is waiting for `bin/workday`, the local run saves and stops, so that the scheduled one does not fail.
- **Sharded job chunks:** Cloudflare refuses single static files above 25 MiB, so the publisher splits open jobs into chunks under ~4.5 MiB (`jobs-0.json`, `jobs-1.json`, …) referenced by `jobs-index.json`. `jobs-0.json` holds the "Fits me" jobs first so the default view renders immediately while the rest stream in the background, and no open jobs are dropped.
- **Semantic search (`Meaning` mode):** Each merge run incrementally embeds up to 10,000 priority open jobs ("Fits me" first, then highest-scored) with Workers AI `@cf/baai/bge-small-en-v1.5` (384 dimensions, <= 3.84M stored dimensions under Vectorize's 5M free limit) into `shodha-jobs`, capped at 2,000 estimated Neurons per run so 4 scheduled runs stay inside the 10,000 Neurons/day free tier. Unchanged jobs spend 0 Neurons; closed or dropped jobs are deleted. A failure never blocks publishing. It gives a warning, and the third in a row marks the run as failed. On the page, search defaults to local `Keyword` mode (0 Neurons); switching to `Meaning` queries auth-gated `/api/search`, caches repeated queries for 15 minutes, and falls back to keyword matching if unavailable.
- **Startups:** they count as "all others", so each is checked once a day.
- **Titles that are left out:** fab, factory, mechanical, optical, field service and business roles are neither kept nor read, unless the title also names a target such as FPGA, verification, firmware, software or site reliability. The word lists are at the top of `radar/classify.py`.
- **Descriptions:** Workday, SuccessFactors and most sites of large employers list jobs without their text. Each run opens a limited number of new jobs per company, only those with a relevant title and the newest first, so a new company takes a few runs to fill in.

## What sites allow

Every request to a job site is checked against its `robots.txt` first. If it says no, nothing is fetched. If it can't be read, the company is tried again later.

- **SuccessFactors:** read from `sitemap.xml` and the job pages it lists. Every site checked disallows `/services/`, so `/services/rss/job/` is not used.
- **SmartRecruiters:** the [Posting API](https://developers.smartrecruiters.com/docs/posting-api) is documented, but the `robots.txt` on `api.smartrecruiters.com` allows only LinkedIn. The adapter is ready, but it is refused as long as that rule stands.
- **Workday:** `robots.txt` names each career site, and an employer can disallow its own. DBS does.

- **VC boards:** most forbid automated reading, see the next section.

- **Employers with two feeds:** an employer with its own readable careers site is configured once, with that site and not Workday. This applies to NVIDIA, Micron, GlobalFoundries, Applied Materials, HPE, Cisco and Thales.
- **Very large boards:** some sites show only the first results of a search or no total. Such a source says so in its note and never counts as complete, so nothing closes only because a search did not show it.
- **Job boards used to find employers:** Hacker News "Who is hiring?" and the TokyoDev feed. Their jobs are shown until the employer's own feed has them. Employers they mention are looked up, and a job feed linked from the employer's own site is read from then on.
- **Feeds that are gone:** add the id to `retired` in `config/startups.json`. That also stops a run from finding the same dead address again.
- **Not read, because they forbid it or refuse it:** LinkedIn, Indeed, Glassdoor, JobStreet, MyCareersFuture, and the careers sites of Amazon, Apple, Meta and TikTok. Use their own email alerts for those.
- **iCIMS:** there is no adapter yet.

## Startups and VC boards

`config/vc_boards.json` lists the boards. Only two may be read by a program:

| Investor | What Job Radar does |
|---|---|
| a16z | Reads [jobs.a16z.com](https://jobs.a16z.com/jobs), whose `robots.txt` is open to everyone. Each company page shows its first 25 jobs. Its terms don't mention automated reading, but they do ask for consent before content is reused, so the page shows only an excerpt and a link |
| Y Combinator | [ycombinator.com](https://www.ycombinator.com/jobs) forbids data mining and robots. The list of hiring companies comes from the public [yc-oss](https://github.com/yc-oss/api) list instead, which is unofficial |

These are never requested. Open them by hand:

| Investor | Job board | Why |
|---|---|---|
| Sequoia | https://jobs.sequoiacap.com/jobs | Runs on Consider, whose terms forbid automated access without written permission |
| Peak XV | https://careers.peakxv.com/jobs | Consider |
| Lightspeed | https://jobs.lsvp.com/jobs | Consider |
| Contrary | https://jobs.contrary.com/jobs | Consider |
| Accel | https://jobs.accel.com/jobs | Runs on Getro, whose terms forbid crawling and scraping |
| Khosla Ventures | https://jobs.khoslaventures.com/jobs | Getro |
| Antler | https://careers.antler.co/jobs | Getro |
| Founders Fund | https://foundersfund.com/portfolio/ | It has no job board, only a portfolio list |

Their startups are still covered where possible. The jobs on those boards come from each startup's own Ashby, Greenhouse or Lever board, and those are public. `config/startups.json` has the ones found through a link on the startup's own website, with the investors that list it. Each run looks at up to 40 more YC websites, so the list keeps growing. A startup without such a feed, or whose site doesn't link to it, is missing.

To add a board of a kind that can be read, copy a line in `config/vc_boards.json`. Check its `robots.txt` and terms first. A new kind needs a reader in `radar/sources/`.

## Change filters and scoring

Edit `config/settings.json`:

| Setting | Effect |
|---|---|
| `for_me` | Which tracks, years, levels and ages appear in the default view. `max_age_days` is the oldest posting it shows |
| `score` | Points for region, visa support, track and experience. With the current values, matching jobs always rank APAC first, then the rest of the world, then India. A test checks this |
| `workday.searches` | Search words sent to each Workday site with more than `list_whole_board_up_to` jobs. Smaller sites are read in full |
| `workday.local_run` | How slowly `bin/workday` asks, how many challenges in a row stop it, and how long it waits for another run |
| `workday.own_run` | The pace and time limit of the slower manual run on GitHub |
| `http.rest_between_employers`, `eightfold` | The pause between two Eightfold employers in seconds, how many texts each may be asked for per run, and the hours between full readings |
| `http.refusals_before_stopping` | How many refusals in a row end the reading of job texts for a company in this run |
| `gemini` | Models, request limits and how many postings go into one request |
| `startups` | How many new startup websites and a16z company pages each run looks at |
| `schedule` | Which groups are checked on every run, and how the rest are spread over the day |
| `jsearch` | Countries, queries and request caps |
| `telegram`, `site_url` | How the alerts are split, and the address of your page |
| `staleness` | When a source without a complete check is reported: `warn_after_hours` for ordinary sources, `local_warn_after_days` for Workday, and `remind_every_days` between reminders |
| `close_after_missing_days` | Days a job can be missing from its feed before it closes |

Skills are in `config/skills.json`. Each name has a list of regular expressions, and a pattern starting with `(?-i)` is case-sensitive. The next run classifies saved jobs again.

If you change the rules in `radar/classify.py` or `radar/geo.py`, raise the number in `CLASSIFIER_VERSION`.

## How jobs are read

- **Years:** the lowest figure that isn't only for PhDs when a job lists different minimums per degree, and the highest when it lists separate requirements. Figures marked as preferred are ignored.
- **Level:** from the title, then from the years. `Mid?` means the posting states neither.
- **Visa:** "No" includes jobs open only to citizens or permanent residents. The matching sentence is shown in the open row.
- **Contacts:** an email appears only if the posting prints one for applicants. LinkedIn links are plain searches that you open yourself.
- **Work mode:** from the feed's own field when it has one, then the location and title, then the text. "Not stated" is a real answer and stays visible.
- **Pay:** only when the posting states it. A range is kept as written, with a rough yearly amount in US dollars for sorting, using the European Central Bank rates saved in `config/fx.json`. Currencies without a rate there keep their pay but no dollar amount. A salary is never estimated. The switch at the top of the page shows amounts in US dollars, rupees or Singapore dollars at those same rates.
- **Pay against living costs:** when a posting states its pay, the page shows how much is left after tax and living costs. The points are how many of every 100 earned after tax remain: under 25 is Low, 25 to 44 is Medium, 45 to 64 is High, and 65 or more is Best. A job without stated pay gets no points.
- **Living costs** are for one person and come from official statistics for the country and, for some places, the city. In US cities, six German cities and Tokyo, rent counts as much as it does in a single person's budget. The figure is an average of people who rent and people who own their home, so a new lease in an expensive city can still cost more.
- **Work visa:** the block that opens when you rest on a job shows what the posting says. When it says nothing, the page compares the pay with the official minimum for the country's main work visa and marks the result as an estimate. None of this changes the score. The figures and their sources are in `config/living.json` and `config/visas.json`. Check the visa minimums every January and July, when many of them change.
- **Closed jobs:** a job closes after 3 separate days of successful fetches without it. From the first check without it, it is marked "Probably closed" and is out of "Fits me" and Telegram. JSearch jobs close when no search has returned them for 21 days. A copy on a job board disappears together with the employer's own posting.
- **Old postings:** jobs posted more than 180 days ago are marked "Old posting" and left out of "Fits me" and Telegram. They stay under "All jobs" and in Market trends. Without a posting date, the day the job was first seen counts. Among jobs with the same score, the newest comes first.
- **Deciding:** Save, Applied and Hide move a job out of "To decide" and open the next one. Each mark can be undone, and each has its own list.
- **Keyboard:** with a job in the list selected, use the up and down arrows to move, then S to save, A for applied and H to hide.
- **Your marks:** Saved, Applied and Hidden are the same on every device you sign in on, see [Sign-in](#sign-in). Use "Export marks" at the bottom of the page to keep a copy. "Export" next to it has the current list as CSV, and reads marks from a file.

## How Gemini is used

Two models with separate free allowances. The limits in `config/settings.json` stay below Google's, each request is counted before it is sent, and the counters are saved because the daily limit spans several runs.

| Model | Used for | Google's limit | Ours |
|---|---|---|---|
| Gemini 3.5 Flash Lite | Reads new postings, 12 per request: fit, a one-line summary, extra skills, and whatever the rules left open | 15 a minute, 500 a day | 10 a minute, 460 a day, 110 per run |
| Gemini Helium | Writes the six market overviews in one request | 5 a minute, 20 a day | 1 per run, 16 a day |

- Each posting is read once, unless its text changes. If the day's allowance runs out, the rest wait for the next run.
- The rules decide first. A quote, pay range, skill or contact name from the model counts only if the same words stand in the posting.
- The code computes every number. The overview is only written from them, when a run finds at least one new job. If Helium can't answer, Flash Lite writes it. If that fails too, the last overview stays with its date.

## Interview dossiers with sara

`sara` writes a one-page Markdown brief for an interview: the resume bullets you will be asked about, the likely technical topics, what the resume lacks, recent news about the company, and questions to ask back. It runs only on your computer.

```bash
ln -s "$PWD/sara" ~/.local/bin/sara               # once, so that `sara` works in any folder

sara greenhouse-tenstorrent:5316738007            # a job id. "Copy sara cmd" on the page copies this line
sara https://jobs.ashbyhq.com/matx/bb0ec7a6-39f4-4834-bac1-c0c8358bc384
sara optiver fpga                                 # words. Shows a numbered list when several jobs match
sara optiver fpga --track hft --no-news           # another track, and no search for news
sara --company "Acme Chips" --role "RTL Engineer" --jd-file jd.txt   # a job shodha does not have. Without --jd-file it reads stdin
```

`--no-open` leaves the editor closed and `--out PATH` picks another file or folder. `python -m radar sara` does the same as `sara`.

These go in `.env`, never in GitHub's secrets:

| Variable | Effect |
|---|---|
| `TAVILY_API_KEY` | News through [Tavily](https://app.tavily.com), two searches per dossier. Blank, or when Tavily fails or finds fewer than 3 items: Google News and Hacker News |
| `SARA_MODEL` | The Gemini model, `gemini-helium` by default |
| `SARA_OUTPUT_DIR` | Where dossiers go, `~/SARA` by default |
| `SARA_EDITOR` | Opens each finished dossier, for example `zed` |

- **Privacy:** sara stops on a CI machine, and refuses to write anywhere inside this repo, also through a link. Files are readable only by you. The posting, the resume bullets and the skill list go to Gemini, whose free tier may use prompts to improve Google's products. Your contact details and the people you know are never sent. News searches carry only the company and the job title.
- **Database:** `autofill` (setu) and `outreach` are read in transactions that Postgres itself keeps read-only. The only thing sara writes is the shared Gemini request counter in `job_radar`.
- **Resume:** the exact bullets of the tailored application when setu logged one. Otherwise the verified bullets of the track, and the brief says so.
- **Job text:** shodha stores only an excerpt of most postings, so sara reads the full text from the employer's feed again. If that fails, the brief says it used the excerpt.
- **What the model can't make up:** it answers with ids and quotes. The bullets, links and dates are put in by the code, and a point whose quote is not in the posting is dropped. Its comments and questions are still a model's, so read them critically.
- **Requests:** one per dossier, counted against the same daily limit as the market overview. If Helium can't answer, Flash Lite writes it.
- **Google News:** its `robots.txt` does not allow programs to read the search feed. The scheduled runs never touch it. sara makes one request to it, and only when you start it and Tavily is not enough.

## Workday

Workday's sites are behind Cloudflare, which sometimes answers automated requests with a bot challenge. The radar never tries to get around one.

- **How to run it:** `bin/workday` on your own computer, see [Reading Workday employers from your own computer](workday-at-home.md). It needs `DB_SERVICE_URI` in `.env`.
- **What a local run does:** it saves the jobs, reads new postings with Gemini and sends the Telegram messages. The market overview, the daily snapshot and `_site/` are left to the main run.
- **When the jobs appear:** with the next main run, at 00:17, 06:17, 12:17 or 18:17 UTC, or at once with `bin/workday --publish`.
- **Pace:** one request at a time, 5 to 7.5 seconds apart, with an ordinary session per employer. The manual run on GitHub waits 12 to 18 seconds. Change them under `workday.local_run` and `workday.own_run` in `config/settings.json`.
- **Program:** requests go through the system's `curl` over HTTP/2, under curl's own name and without browser headers. Each employer has a temporary cookie file that is deleted when the run ends. Without `curl`, or with one that has no HTTP/2, the run says so and uses Python's client, which Cloudflare often challenges. See `http.curl_lanes`.
- **A challenge stops one employer only.** It then has a cooldown of 4 hours, then 8, 16, 32 and at most 48, or longer if its `Retry-After` says so. The manual run on GitHub keeps to it. A local run asks again anyway, unless you add `--no-ignore-cooldown`.
- **Several challenges in a row stop the run.** A local run stops after 3 employers and says that a VPN exit may be the reason. The run on GitHub stops after 4 employers in a row refuse.
- **Order:** the employer without a successful check for the longest time goes first.
- **Progress** is saved after every employer, and list pages as they are read. After Ctrl+C the next run continues there.
- **Short and full checks:** a short check reads from the newest posting to the first page without a new one. Every 48 hours the whole board is read, up to the total the site reports. A site shows at most 2,000 postings, so larger boards are also searched by term, once a week.
- **Evidence:** each refusal is logged with its status, a few headers and a short text sample, without cookies, tokens or addresses.

## Eightfold

NVIDIA, Micron, Infineon and other large employers run their careers site on Eightfold. AWS WAF guards it and counts requests per caller across all employers together. When it refuses, it answers HTTP 405 (CAPTCHA) or 202 (challenge) with the header `x-amzn-waf-action`. The radar never tries to get around it.

- **Pace:** one request at a time for the whole platform, 2.5 to 3.5 seconds apart, and 30 to 42 seconds of rest between employers.
- **A challenge stops one employer at once.** It is asked again after 4 hours, then later each time, as with Workday. After two different employers in a row refuse, the run stops asking Eightfold.
- **Texts:** at most 25 per employer and run, 80 for the two read from a sitemap, and only for relevant titles without a saved text. Postings of the last 14 days come first.
- **Short and full checks:** a short check reads from the newest posting to the first page without a new one. The whole list is read again after 48 hours, for at most two employers per run, so these long readings spread out. A reading that is cut off continues in the next run.
- **Qualcomm and Microsoft** are read from their sitemap. Their jobs appear on the page only once the text is read, because the sitemap runs title and place together.

To read one employer from your own computer, run `python -m radar run --only eightfold-nvidia.com`.

## When two listings are one job

- **Two feeds of one employer** are merged on the same requisition number or address. Two postings in one feed are never merged.
- **A job board's copy** (a16z, TokyoDev, Hacker News, JSearch) is merged on the same posting number or address, or when company, title and place are the same and both were up at the same time.
- **Addresses** are compared with everything that may tell jobs apart, such as `?id=` or `#:~:text=`. Only known tracking, such as `utm_source`, is left out. An email address never counts. Two job boards with one address must also name the same company and title, because forms and careers pages serve several jobs. Two Hacker News posts of one company with one address are its monthly post.
- The page shows one entry, and the employer's own listing wins. Every copy stays in the database.
- **Feeds that are no longer read:** `config/retired_listings.json` names their listings, each with the one that replaced it. They are closed but kept, and count neither as closed jobs nor in Market trends. To undo it, take a listing out of the file.

## When a source cannot be read

- A failed, waiting or incomplete check never closes a job and never counts as zero jobs. The last known jobs stay, and the page shows the last complete check.
- A list that is shorter than the total the site reports, or suddenly empty, is marked incomplete. A sudden drop is believed after 7 days. A board with fewer than 10 jobs is believed to be empty after 2 days, if every check in that time returned a valid empty list. An error or an unreadable answer starts the 2 days again. Boards whose feed is also empty when the employer has left the platform, such as Workable or Breezy, and SAP SuccessFactors sitemaps still wait 7 days.
- **Careers@Gov** is asked once a day while it refuses us, and on every run again once it answers. Runs in between count it as waiting, neither checked nor failed. Its jobs close when their closing date has passed in Singapore, also while the site cannot be read. See `careersgov` in `config/settings.json`.
- After 48 hours without a complete check, one Telegram message names every such source. It repeats after 7 days. Workday sources count after 5 days and get one line together, saying that a local run is due, at most once a week. See `staleness` in `config/settings.json`.
- A new job counts as sent only when Telegram has taken the message. The rest wait for the next run, so a backlog arrives in parts, each job once.

## Folders

```
config/    companies, startups, VC boards, failed boards, skills, exchange rates, living costs, visa rules, scoring and limits
radar/     Python code. radar/sara/ is the local dossier command
site/      the web page (design notes are in DESIGN.md)
worker/    the sign-in in front of the page, and the saved marks
data/      last run, or all the data when there is no database (committed)
.cache/    full Workday descriptions when there is no database (never committed)
_site/     the built page (never committed)
```

The published page has an excerpt of up to 1,200 characters from each description, plus the employer's link.
