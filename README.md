# Job Radar

A personal job-search agent. It collects FPGA, ASIC, embedded and software jobs from employers' public job feeds, classifies them, and publishes a static page with a job list and market trends. GitHub Actions runs it every 6 hours and GitHub Pages hosts it, both free for a public repo.

## Cost

| Service | Needed? | Card, paid plan or trial? |
|---|---|---|
| GitHub Actions and Pages | Yes | No, for a public repo |
| Greenhouse, Lever, Ashby and Workday feeds | Yes | No key and no account |
| Aiven for PostgreSQL | Optional | No card and no time limit on the [free plan](https://aiven.io/docs/products/postgresql/concepts/pg-free-tier), with 1 GB of storage. Aiven can power off idle databases, and a run every 6 hours should keep yours active |
| Telegram bot | Optional | No |
| Gemini API | Optional | Has a free tier. Choose a model marked "Free of charge" on the [pricing page](https://ai.google.dev/gemini-api/docs/pricing) and don't link a billing account. Google may use free-tier prompts to improve its products. Only totals are sent, never job text |
| JSearch on RapidAPI | Optional | **Check before subscribing.** [RapidAPI's docs](https://docs.rapidapi.com/v2.0/docs/api-pricing) say APIs with paid tiers need a card even for the free plan. If it asks for one, leave `RAPIDAPI_KEY` blank |

Everything works with all the keys blank. Skipped features are listed on the page: open the "company feeds" link at the bottom.

## Where the data lives

- **With `DB_SERVICE_URI` set:** jobs, full Workday descriptions, daily snapshots, health and the JSearch counter are in Postgres, in the `job_radar` schema. The tables are created on the first run. The repo gets only `data/last_run.json`, and only from runs on GitHub.
- **With it blank:** the same data is kept as JSON files in `data/`.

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
.venv/bin/python -m http.server 8000 --directory _site
```

Then open http://localhost:8000.

| Command | What it does |
|---|---|
| `python -m radar run` | Fetches everything, updates `data/` and builds `_site/` |
| `python -m radar run --only greenhouse-imc` | Fetches only the companies you name |
| `python -m radar run --no-workday --no-jsearch --no-notify --no-gemini` | Leaves out the parts you name |
| `python -m radar copy-to-db` | Copies existing JSON data into an empty database, once |
| `python -m radar build` | Rebuilds the page from saved data, without the network |
| `python -m radar check greenhouse imc` | Tests a company feed before you add it |
| `python -m pytest` | Runs the tests. Set `RADAR_TEST_DB_URI` to also test Postgres, in a temporary schema |

With the database, runs on your computer and on GitHub share the same data and JSearch counter. Without it, run `git pull` first and commit `data/` afterwards, so both count the same requests.

## Set up GitHub

1. Push this folder to a **public** repo.
2. Go to **Settings > Pages** and set **Source** to **GitHub Actions**.
3. Go to **Settings > Secrets and variables > Actions** and add the secrets you want to use. All are optional:

   | Secret | Used for |
   |---|---|
   | `DB_SERVICE_URI` | Postgres storage |
   | `RAPIDAPI_KEY` | JSearch |
   | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Alerts for up to 10 new matching jobs per run |
   | `GEMINI_API_KEY`, `GEMINI_MODEL` | A short summary of the statistics, once a week |

4. Go to **Actions > Job Radar > Run workflow** to start it straight away. Telegram alerts begin with the second run overall.

For Telegram, open your bot and press **Start** first. A bot can't message you until you do.

The page address appears in the `deploy` step. Each run commits to `data/`, which also stops GitHub from disabling the schedule after 60 days without activity.

## Add a company

1. Find the feed from the company's job links:

   | Job link looks like | Command |
   |---|---|
   | `boards.greenhouse.io/SLUG` or `job-boards.greenhouse.io/SLUG` | `python -m radar check greenhouse SLUG` |
   | `jobs.lever.co/SLUG` | `python -m radar check lever SLUG` |
   | `jobs.eu.lever.co/SLUG` | `python -m radar check lever SLUG eu` |
   | `jobs.ashbyhq.com/SLUG` | `python -m radar check ashby SLUG` |
   | `TENANT.SERVER.myworkdayjobs.com/SITE` | `python -m radar check workday TENANT SERVER SITE` |

2. Check that the jobs it prints belong to the right company.
3. Copy the line it prints into `config/companies.json` and set the name.

If a board's locations don't name a country, add `"default_country": "JP"` with the right two-letter code.

## Change filters and scoring

Edit `config/settings.json`:

| Setting | Effect |
|---|---|
| `for_me` | Which tracks, years and levels appear in the default view |
| `score` | Points for region, visa support, track and experience. With the current values, matching jobs always rank APAC first, then the rest of the world, then India. A test checks this |
| `workday.searches` | Search words sent to each Workday site |
| `jsearch` | Countries, queries and request caps |
| `close_after_missing_days` | Days a job can be missing from its feed before it closes |

Skills are in `config/skills.json`. Each name has a list of regular expressions, and a pattern starting with `(?-i)` is case-sensitive. The next run classifies saved jobs again.

If you change the rules in `radar/classify.py` or `radar/geo.py`, raise the number in `CLASSIFIER_VERSION`.

## How jobs are read

- **Years:** the lowest figure that isn't only for PhDs when a job lists different minimums per degree, and the highest when it lists separate requirements. Figures marked as preferred are ignored.
- **Level:** from the title, then from the years. `Mid?` means the posting states neither.
- **Visa:** "No" includes jobs open only to citizens or permanent residents. The matching sentence is shown in the open row.
- **Contacts:** an email appears only if the posting prints one for applicants. LinkedIn links are plain searches that you open yourself.
- **Closed jobs:** a job closes after 3 separate days of successful fetches without it. JSearch jobs show "Not seen recently" after 21 days instead.
- **Deciding:** Save, Applied and Hide move a job out of "To decide" and open the next one. Each mark can be undone, and each has its own list.
- **Keyboard:** with a job in the list selected, use the up and down arrows to move, then S to save, A for applied and H to hide.
- **Your marks:** Saved, Applied and Hidden stay in your browser. Use "Export and backup" at the bottom of the page to move them, or to export the current list as CSV.

## Workday limits

Workday's sites are behind Cloudflare, which sometimes answers automated requests with a bot challenge. Job Radar doesn't try to get around it. It sends one request every 3 seconds, reads each company at most once a day, and stops using Workday for that run after 3 challenges in a row. Those companies show as "waiting" and are tried first on the next run. No job is closed because of a failed fetch.

GitHub's servers may be challenged more often than a home connection. If Workday stays on "waiting" there, run `python -m radar run` on your computer now and then. With the database set, the next GitHub run publishes what it found.

## Companies without a usable feed

These employers hire hardware or embedded engineers in APAC, but I found no public Greenhouse, Lever, Ashby or Workday feed that worked. Check them by hand.

| Company | Careers page |
|---|---|
| AEM (Singapore) | https://www.aem.com.sg/careers |
| Advanced Navigation (Australia) | https://www.advancednavigation.com/careers/ |
| Advantest | https://www.advantest.com/careers/ |
| Ambarella | https://www.ambarella.com/careers/ |
| Arm | https://careers.arm.com/ |
| ASML | https://www.asml.com/en/careers |
| Blackmagic Design | https://www.blackmagicdesign.com/company/careers |
| Celestica | https://careers.celestica.com/ |
| Efinix | https://www.efinixinc.com/company-careers.html |
| Fisher & Paykel Healthcare (New Zealand) | https://careers.fphcare.com/ |
| Garmin | https://careers.garmin.com/ |
| Infineon | https://jobs.infineon.com/careers |
| MediaTek | https://careers.mediatek.com/ |
| Novatek (Taiwan) | https://www.novatek.com.tw/en-global/ |
| NXP | https://www.nxp.com/company/about-nxp/careers/career-areas:CAREER-AREAS |
| Qualcomm | https://careers.qualcomm.com/careers |
| Rambus | https://www.rambus.com/careers/ |
| Realtek (Taiwan) | https://www.realtek.com/ |
| Renesas | https://jobs.renesas.com/ |
| Rohde & Schwarz | https://careers.rohde-schwarz.com/ |
| Siemens EDA | https://jobs.siemens.com/careers |
| Silentium Defence (Australia) | https://www.silentiumdefence.com.au/careers |
| Skyworks | https://careers.skyworksinc.com/ |
| Sony Semiconductor (Japan) | https://www.sony-semicon.com/en/index.html |
| Synopsys | https://careers.synopsys.com/ |
| Tait Communications (New Zealand) | https://www.taitcommunications.com/careers |
| Teradyne | https://jobs.teradyne.com/ |
| Texas Instruments | https://careers.ti.com/ |

These pages refused or timed out on an automated check, so open them in a browser to confirm the address:

| Company | Careers page |
|---|---|
| AMD | https://careers.amd.com/ |
| Arista Networks | https://www.arista.com/en/careers |
| Citadel Securities | https://www.citadelsecurities.com/careers/ |
| Keysight | https://jobs.keysight.com/ |
| Lattice Semiconductor | https://careers-latticesemi.icims.com/jobs/search |
| Liquid Instruments (Australia) | https://liquidinstruments.com/careers/ |
| Susquehanna (SIG) | https://careers.sig.com/ |
| TSMC | https://careers.tsmc.com/en_US/careers |

## Folders

```
config/    companies, skills, scoring and limits
radar/     Python code
site/      the web page (design notes are in DESIGN.md)
data/      last run, or all the data when there is no database (committed)
.cache/    full Workday descriptions when there is no database (never committed)
_site/     the built page (never committed)
```

The published page has an excerpt of up to 1,200 characters from each description, plus the employer's link.
