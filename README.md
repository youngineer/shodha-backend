# 🌿 śōdha

A personal job-search agent. It collects FPGA, ASIC, embedded and software jobs from the public job feeds of employers and VC-backed startups, classifies them, and publishes a private page with a job list, market trends and the applications you sent. GitHub Actions runs it every 6 hours, and a Cloudflare Worker hosts the page behind a password. Both are free, GitHub Actions because the repo is public. FPGA, chip, trading and Singapore employers are checked on every run, the rest once a day. Workday employers have a slower run of their own, twice a day.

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
| `python -m radar run --workday-only` | Reads only the Workday employers, slowly |
| `python -m radar run --force-overview` | Writes the market overview even when no job is new |
| `python -m radar run --dry-run --only greenhouse-imc` | Uses temporary files in `.cache/dry-run`: no database and no alerts. It still makes real requests and replaces `_site/` |
| `python -m radar telegram` | Checks the Telegram settings without sending a message, and prints the chat ids the bot can write to |
| `python -m radar telegram --preview` | Prints the alerts for the saved jobs without sending them |
| `python -m radar copy-to-db` | Copies existing JSON data into an empty database, once |
| `python -m radar build` | Rebuilds the page from saved data, without the network |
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
   | `CLOUDFLARE_API_TOKEN` | Yes | Publishing the page |
   | `LOGIN_PASSWORD` | Yes | Signing in to the page, and reading your marks for the alerts. At least 12 characters. Use a long random one from a password manager |
   | `DB_SERVICE_URI` | Optional | Postgres storage |
   | `RAPIDAPI_KEY` | Optional | JSearch |
   | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Optional | New matching jobs, and the best one you have not applied to, see [Telegram alerts](#telegram-alerts) |
   | `GEMINI_API_KEY` | Optional | Reading new postings and the market overviews, see [below](#how-gemini-is-used) |

4. Go to **Actions > Job Radar > Run workflow** to start it straight away. Telegram alerts begin with the second run overall.

For Telegram, open your bot and press **Start** first. A bot can't message you until you do. Then run `python -m radar telegram`, which prints your chat id, and put that number in `TELEGRAM_CHAT_ID` in `.env` and in the GitHub secret. "HTTP 400 chat not found" means this number is wrong.

The page is at `https://shodha.YOUR-SUBDOMAIN.workers.dev`, and the **Publish** step of a run prints the address. Each run commits to `data/`, which also stops GitHub from disabling the schedule after 60 days without activity.

## Sign-in

- **What is protected:** everything on the page, including the data files, your applications and their PDFs. `worker/index.js` checks every request. Without a sign-in it serves only the sign-in page with its style, icon, theme script and font. If `LOGIN_PASSWORD` is missing or too short, nobody gets in.
- **What is not protected:** the code, the company lists and the run logs, because the repo is public. With JSON storage the collected jobs in `data/` are public too, with Postgres they are not.
- **Your marks:** Saved, Applied and Hidden are kept in a small database that belongs to the Worker, so every device you sign in on shows the same ones. The browser keeps a copy. Marks you make offline are sent later.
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
- **Settings:** the limits are under `telegram` in `config/settings.json`. `site_url` there is the address of your page, change it if you use your own copy.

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

`config/companies_failed.json` lists boards that stopped working or couldn't be confirmed, with the reason. Nothing reads it. A board with 0 jobs is not a failure.

## When companies are checked

- **Every run:** companies in the groups under `schedule.every_run_groups` in `config/settings.json`.
- **Once a day:** all others. Each run takes the quarter that has waited longest, so a late or missed run needs no fixing.
- **Speed:** at most 4 hosts at a time and one request at a time to each. All of Workday counts as one host.
- **Time limit:** after 40 minutes no new company is started. The ones left over go first next time.
- **Workday:** its employers are left out of the main run and read by `.github/workflows/workday.yml` at 02:47 and 14:47 UTC, see [Workday limits](#workday-limits).
- **Startups:** they count as "all others", so each is checked once a day.
- **Descriptions:** Workday and SuccessFactors list jobs without their text. Each run opens a limited number of new jobs per company, only those with a relevant title, so a new company takes a few runs to fill in.

## What sites allow

Every request to a job site is checked against its `robots.txt` first. If it says no, nothing is fetched. If it can't be read, the company is tried again later.

- **SuccessFactors:** read from `sitemap.xml` and the job pages it lists. Every site checked disallows `/services/`, so `/services/rss/job/` is not used.
- **SmartRecruiters:** the [Posting API](https://developers.smartrecruiters.com/docs/posting-api) is documented, but the `robots.txt` on `api.smartrecruiters.com` allows only LinkedIn. The adapter is ready, but it is refused as long as that rule stands.
- **Workday:** `robots.txt` names each career site, and an employer can disallow its own. DBS does.

- **VC boards:** most forbid automated reading, see the next section.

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
| `workday.own_run` | How slowly the Workday run asks, and when it gives up |
| `gemini` | Models, request limits and how many postings go into one request |
| `startups` | How many new startup websites and a16z company pages each run looks at |
| `schedule` | Which groups are checked on every run, and how the rest are spread over the day |
| `jsearch` | Countries, queries and request caps |
| `telegram`, `site_url` | How the alerts are split, and the address of your page |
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
- **Work visa:** the column shows what the posting says. When it says nothing, the page compares the pay with the official minimum for the country's main work visa and marks the result as an estimate. None of this changes the score. The figures and their sources are in `config/living.json` and `config/visas.json`. Check the visa minimums every January and July, when many of them change.
- **Closed jobs:** a job closes after 3 separate days of successful fetches without it. From the first check without it, it is marked "Probably closed" and is out of "Fits me" and Telegram. JSearch jobs close when no search has returned them for 21 days. A copy on a job board disappears together with the employer's own posting.
- **Old postings:** jobs posted more than 180 days ago are marked "Old posting" and left out of "Fits me" and Telegram. They stay under "All jobs" and in Market trends. Without a posting date, the day the job was first seen counts. Among jobs with the same score, the newest comes first.
- **Deciding:** Save, Applied and Hide move a job out of "To decide" and open the next one. Each mark can be undone, and each has its own list.
- **Keyboard:** with a job in the list selected, use the up and down arrows to move, then S to save, A for applied and H to hide.
- **Your marks:** Saved, Applied and Hidden are the same on every device you sign in on, see [Sign-in](#sign-in). Use "Export" at the bottom of the page to keep a copy, or to export the current list as CSV.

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

## Workday limits

Workday's sites are behind Cloudflare, which sometimes answers automated requests with a bot challenge. Job Radar doesn't try to get around it. Its Workday run sends one request every 12 seconds, waits 4 minutes when it is challenged, and stops after 6 challenges in a row. The employers it didn't reach show as "waiting" and are tried first next time. No job is closed because of a failed fetch.

On 24 December 2026 Workday challenged both GitHub's servers and a home connection, before and after the pace was lowered. No Workday employer has been read successfully yet, so check those by hand until a run gets through. If your own connection works, run `python -m radar run --workday-only` on your computer: with the database set, the next GitHub run publishes what it found.

## Companies to check by hand

**Automated access isn't allowed.** Their `robots.txt` rules out the feed.

| Company | Careers page | Job system |
|---|---|---|
| Arista Networks | https://www.arista.com/en/careers | SmartRecruiters |
| Canva | https://www.lifeatcanva.com/en/jobs/ | SmartRecruiters |
| DBS | https://www.dbs.com/careers/default.page | Workday, disallowed in DBS's own `robots.txt` |
| Etihad | https://careers.etihad.com/ | SmartRecruiters |

**On Workday, never read yet.** These are in `config/companies.json` like the other Workday employers, but no live request has confirmed their addresses.

| Company | Careers page |
|---|---|
| Commonwealth Bank | https://cba.wd3.myworkdayjobs.com/CommBank_Careers |
| G-Research | https://gresearch.wd103.myworkdayjobs.com/G-Research |
| Keppel | https://keppel.wd3.myworkdayjobs.com/KeppelCareers |
| NTT | https://nttlimited.wd3.myworkdayjobs.com/NTT_Careers |
| NTU Singapore | https://ntu.wd3.myworkdayjobs.com/Careers |
| Rakuten | https://rakuten.wd1.myworkdayjobs.com/RakutenInc |
| Telstra | https://telstra.wd3.myworkdayjobs.com/Telstra_Careers |
| Tokyo Electron | https://tel.wd3.myworkdayjobs.com/TEL-Careers |
| Tokyo Electron (Malaysia) | https://tel.wd3.myworkdayjobs.com/TMY_Career |
| Tokyo Electron (Singapore) | https://tel.wd3.myworkdayjobs.com/TSI_Career |
| Tokyo Electron (Taiwan) | https://tel.wd3.myworkdayjobs.com/TET_Career |
| Toyota (North America) | https://toyota.wd503.myworkdayjobs.com/TMNA |
| UOB | https://uobgroup.wd3.myworkdayjobs.com/UOBExternal |

**No feed Job Radar can read.** They use a job system without an adapter here, or list jobs only on their own site.

Singapore:

| Company | Careers page | Job system |
|---|---|---|
| AEM | https://aem.com.sg/careers/ | Own site |
| DSO National Laboratories | https://join.dso.org.sg/ | x0pa |
| PSA | https://psacareers.singaporepsa.com/ | PageUp |
| Sea | https://career.sea.com/ | Own site |
| Shopee | https://careers.shopee.sg/ | Own site |
| SpeQtral | https://speqtralquantum.com/about | Own site |
| Zero-Error Systems | https://zero-errorsystems.com/careers/ | Own site |

Airlines:

| Company | Careers page | Job system |
|---|---|---|
| Air New Zealand | https://careers.airnewzealand.co.nz/ | Attrax |
| AirAsia | https://careers.airasia.com/ | Own site |
| ANA | https://www.ana.co.jp/group/en/recruit/ | Own site |
| Cathay Pacific | https://careers.cathaypacific.com/en/careers/jobs | Own site |
| Emirates | https://www.emiratesgroupcareers.com/ | Avature |
| Japan Airlines | https://www.job-jal.com/ | Own site |
| Korean Air | https://koreanair.recruiter.co.kr/career/home | recruiter.co.kr |
| Lufthansa Technik | https://www.lufthansa-technik.com/en/career | Own site |
| Qantas | https://careers.qantas.com/ | Own site |
| Qatar Airways | https://careers.qatarairways.com/global | Avature |

FPGA and chips:

| Company | Careers page | Job system |
|---|---|---|
| Achronix | https://www.achronix.com/company/careers | Own site |
| Advantest | https://www.advantest.com/en/about/career-na/ | ADP and Moka |
| Ambarella | https://www.ambarella.com/careers/ | Own site |
| AMD | https://careers.amd.com/ | iCIMS |
| Arm | https://careers.arm.com/ | iCIMS |
| ASML, except Berlin | https://www.asml.com/en/careers | Own site |
| Efinix | https://www.efinixinc.com/company-careers.html | By email |
| Gowin | https://www.gowinsemi.com/en/about/career/ | Own site |
| Infineon | https://jobs.infineon.com/careers | Eightfold |
| Kioxia | https://www.kioxia.com/en-jp/job.html | Own site |
| Lam Research | https://careers.lamresearch.com/careers | Eightfold |
| MediaTek | https://careers.mediatek.com/ | Own site |
| Novatek | https://www.novatek.com.tw/Recruit | 104.com.tw |
| onsemi | https://www.onsemi.com/careers | Oracle |
| Phison | https://www.phison.com/careers/hot-jobs/ | 104.com.tw |
| QuickLogic | https://www.quicklogic.com/company/careers/ | Own site |
| Rambus | https://www.rambus.com/careers/ | iCIMS |
| Realtek | https://recruit.realtek.com/ | Own site |
| Renesas | https://jobs.renesas.com/ | Not checked |
| Siemens EDA | https://jobs.siemens.com/en_US/externaljobs | Avature |
| Sony Semiconductor (Japan) | https://www.sony-semicon.com/en/index.html | No feed found. Sony's global Workday site is included |
| Synopsys | https://careers.synopsys.com/ | Avature |
| Teradyne | https://jobs.teradyne.com/ | Not checked |
| Texas Instruments | https://careers.ti.com/ | Oracle |

Test and electronics:

| Company | Careers page | Job system |
|---|---|---|
| Aemulus | https://aemulus.com/career-opportunities/ | Own site |
| Anritsu | https://www.anritsu.com/en-us/about-anritsu/employment/recruit-info-group-companies | Own site |
| Blackmagic Design | https://www.blackmagicdesign.com/company/careers | Own site |
| Canon | https://global.canon/en/ | No feed found |
| Celestica | https://careers.celestica.com/ | Not checked |
| Dyson | https://careers.dyson.com/ | Own site |
| Fisher & Paykel Healthcare | https://careers.fphcare.com/ | Not checked |
| Garmin | https://www.garmin.com/en-US/careers/job-listings/ | Own site |
| NI / Emerson | https://www.emerson.com/en/corporate/careers | Oracle |
| Panasonic (Japan) | https://recruit.jpn.panasonic.com/ | Own site |
| Panasonic (North America) | https://careers.na.panasonic.com/ | Own site |
| Rohde & Schwarz | https://jobs.rohde-schwarz.com/en_US/careers | Avature |
| Tait Communications | https://www.taitcommunications.com/careers | Not checked |
| Tektronix (Ralliant) | https://careers.ralliant.com/ | Eightfold |
| ViTrox | https://jobs.vitrox.com/ | Own site |

Telecom, defence and space:

| Company | Careers page | Job system |
|---|---|---|
| Advanced Navigation | https://www.advancednavigation.com/careers/ | Not checked |
| BAE Systems Australia | https://jobsearch.baesystems.com/ | Own site |
| CEA Technologies | https://www.cea.com.au/careers/engineering/ | Own site |
| Ericsson | https://jobs.ericsson.com/careers | Eightfold |
| Fleet Space | https://fleetspace.careers.hibob.com/jobs | HiBob |
| Gilmour Space | https://www.gspace.com/career | MyRecruitmentPlus |
| Optus | https://careers.optus.com.au/ | Paradox |
| Saab | https://www.saab.com/career/job-opportunities | Own site |
| Saab Australia | https://www.saab.com/markets/australia/careers/job-opportunities | Own site |
| Silentium Defence | https://www.silentiumdefence.com.au/careers | Employment Hero |

Automotive:

| Company | Careers page | Job system |
|---|---|---|
| Continental | https://jobs.continental.com/en/ | Own site |
| Denso | https://careers.denso.com/ | Own site |
| Honda (Japan) | https://www.honda-jobs.com/ | Own site |
| Honda (US) | https://careers.honda.com/us/en | Phenom |
| Hyundai | https://talent.hyundai.com/ | Own site |
| Hyundai Mobis | https://careers.mobis.com/ | recruiter.co.kr |
| Toyota (Japan) | https://global.toyota/en/ | No feed found. The North American site is on Workday, listed above |

Trading and banks:

| Company | Careers page | Job system |
|---|---|---|
| Goldman Sachs | https://higher.gs.com/ | Own site |
| JPMorgan | https://www.jpmorganchase.com/careers | Oracle |
| Macquarie | https://recruitment.macquarie.com/en_US/careers | Avature |
| Squarepoint | https://www.squarepoint-capital.com/open-opportunities | Own site |

Tech:

| Company | Careers page | Job system |
|---|---|---|
| Amazon | https://www.amazon.jobs/en/ | Own site |
| Apple | https://jobs.apple.com/ | Own site |
| Atlassian | https://www.atlassian.com/company/careers/all-jobs | iCIMS |
| ByteDance | https://joinbytedance.com/ | Own site |
| Google | https://www.google.com/about/careers/applications/ | Own site |
| Kakao | https://careers.kakao.com/jobs | Own site |
| LY Corporation | https://www.lycorp.co.jp/en/recruit/career/ | Own site |
| Mercari | https://careers.mercari.com/en/jobs/ | Workable |
| Meta | https://www.metacareers.com/ | Own site |
| Microsoft | https://careers.microsoft.com/ | Own site |
| Naver | https://recruit.navercorp.com/ | Own site |
| Traveloka | https://careers.traveloka.com/jobs | Moka |

**Refused, blocked or didn't answer an automated check**, so their job system is unknown. Open them in a browser to confirm the address.

| Company | Careers page | What happened |
|---|---|---|
| Citadel Securities | https://www.citadelsecurities.com/careers/ | Bot check |
| Fujitsu | https://global.fujitsu/en-global/careers | Bot check |
| Keysight | https://jobs.keysight.com/ | Refused |
| Liquid Instruments | https://liquidinstruments.com/careers/ | Refused |
| Malaysia Airlines | https://www.malaysiaairlines.com/my/en/about-us/join-us.html | Bot check |
| NEC | https://www.nec.com/en/global/careers/index.html | Refused |
| Nexperia | https://www.nexperia.com/careers | Refused |
| Nokia | https://www.nokia.com/careers/ | Refused |
| Scoot | https://www.flyscoot.com/en/careers | Refused |
| SK hynix (Korea) | https://recruit.skhynix.com/ | No answer. The US board is included |
| STMicroelectronics | https://www.st.com/content/st_com/en/about/careers.html | No answer |
| Susquehanna (SIG) | https://careers.sig.com/ | No answer |
| Synaptics | https://careers.synaptics.com/search/jobs | Bot check |
| TSMC | https://careers.tsmc.com/en_US/careers | Bot check |
| UBS | https://www.ubs.com/global/en/careers.html | Refused |

Already covered by another entry: Airbus Defence and Space (Airbus), Juniper (HPE).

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
