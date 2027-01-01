import { $, CURRENCIES, LEVELS, MODES, MODE_LABEL, REGIONS, REGION_LABEL, TRACKS, TYPES, VISAS, button, convert, countBy, currency, dateText, el, fillSelect, hideTip, link, money, onCurrency, plural, setCurrency, setRates, short, showCard, showTip, store, timeText, vectorId, wide } from "./lib.js";
import { setupMarks } from "./marks.js";
import { GREETINGS, nextLine } from "./lines.js";
import { typewriter } from "./typewriter.js";
import { openTrends, setupTrends } from "./trends.js";
import { setupApplications } from "./applications.js";

const VISA_LABEL = { Yes: "Sponsors visa", No: "No visa support", "Not stated": "Visa not stated" };
const MARKS = { saved: "Saved", applied: "Applied", hidden: "Hidden" };
const SOURCE_LABEL = { greenhouse: "Greenhouse", lever: "Lever", ashby: "Ashby", workday: "Workday", smartrecruiters: "SmartRecruiters", successfactors: "SuccessFactors", jsearch: "JSearch", a16z: "a16z job board", eightfold: "Eightfold", oracle: "Oracle", phenom: "Phenom", avature: "Avature", taleo: "Taleo", jobvite: "Jobvite", workable: "Workable", recruitee: "Recruitee", teamtailor: "Teamtailor", personio: "Personio", bamboohr: "BambooHR", breezy: "Breezy", jazzhr: "JazzHR", sitemap: "Employer site", google: "Google Careers", hackernews: "Hacker News", tokyodev: "TokyoDev", bytedance: "ByteDance", shopee: "Shopee", grab: "Grab", careersgov: "Careers@Gov" };
const SCOPE_LABEL = { Global: "from anywhere", APAC: "from Asia-Pacific", "Country-Restricted": "from certain countries only" };
// visa_path from radar/worth.py: [words in the table, true when it is our estimate and not the posting's words]
const VISA_PATH = {
  confirmed: ["Sponsors visa"], home: ["No visa needed"], likely: ["Pay qualifies", true], possible: ["Possible", true], below: ["Pay too low", true], no: ["No visa support"],
};
const PERIOD_LABEL = { yearly: "a year", monthly: "a month", hourly: "an hour" };
const PAGE = 60;
const TABS = ["jobs", "trends", "applications"];

const yearsText = (j) => (j.min_years === undefined ? "Years not stated" : j.min_years === 0 ? "No experience needed" : `${j.min_years}+ ${j.min_years === 1 ? "year" : "years"}`);
const placeText = (j) => [j.city, j.country].filter((p, i, a) => p && a.indexOf(p) === i).join(", ") || (j.region === "APAC" ? "APAC" : "Location not stated");
const morePlaces = (j) => (j.countries.length > 1 ? ` and ${plural(j.countries.length - 1, "other country", "other countries")}` : "");

const PER_YEAR = { yearly: 1, monthly: 12, hourly: 2080 }; // as in radar/pay.py

// Stated pay as a yearly amount in the chosen currency, such as "$150K–$210K" or "₹92.9L–₹1.2Cr". The reader quotes the posting's own words.
function payText(job) {
  if (job.salary_raw === undefined) return "";
  if (!job.salary_usd_annual_est) return job.salary_raw; // the currency or the period is unclear, so it can't be converted
  const [low, high] = [job.salary_min, job.salary_max].map((n) => (n === undefined ? n : short(convert(n * PER_YEAR[job.salary_period], job.salary_currency))));
  return low === undefined ? `up to ${high}` : high === undefined ? `from ${low}` : low === high ? low : `${low}–${high}`;
}

const modeText = (j) => MODE_LABEL[j.work_mode ?? "Unspecified"] + (j.work_mode === "Remote" && j.remote_scope ? `, ${SCOPE_LABEL[j.remote_scope]}` : "");
const investorText = (j) => (j.investor_tags || []).map((tag) => (tag === "Y Combinator" && j.batch ? `Y Combinator ${j.batch}` : tag)).join(", ");

// ---------------------------------------------------------------- state

let jobs = [];
let byId = new Map();
let byVecId = new Map();
let closedById = new Map(); // no longer in the list, only to name what was applied to
let scoreMax = {};
let living = {}; // how the living costs were worked out, for the reader
let maxAge = 180; // older postings are not in "Fits me"
let dataVersion = "";
const mine = setupMarks({ store, request: (...args) => fetch(...args), onMarks: () => marksChanged(), onSync: () => syncChanged(), signIn: () => signIn() });
let current = null; // the job in the reader
let view = null; // the open tab
let pushed = false; // the phone reader was opened from the list, so Back can use the browser history
const scrolls = {}; // where each tab was left, because they all scroll in the same place
const state = { view: "todo", all: false, region: "", onlyNew: false, onlyPaid: false, sort: "score", dir: -1, shown: PAGE };
const SEMANTIC_MIN = 3;
const SEMANTIC_DEBOUNCE = 400;
const SEMANTIC_LIMIT = 100;
const semantic = { mode: "keyword", query: "", results: null, rank: null, loading: false, notice: "", manualSort: false, controller: null };
const detailCache = new Map();
let allChunksLoaded = false;
let remainingChunksPromise = Promise.resolve();
let trendsReady = Promise.resolve();

// "Last visit" stays fixed for this browser session, so reloading does not clear the new jobs.
function previousVisit() {
  let previous = null;
  try {
    previous = sessionStorage.getItem("jr.previous");
    if (previous === null) {
      previous = store.get("jr.lastVisit", "") || "";
      sessionStorage.setItem("jr.previous", previous);
      store.set("jr.lastVisit", new Date().toISOString());
    }
  } catch { /* storage blocked */ }
  return previous || null;
}
const lastVisit = previousVisit();
const isNew = (j) => Boolean(lastVisit) && Date.parse(j.first_seen) > Date.parse(lastVisit);

// key: [label, value, first direction, name when ascending, name when descending]
const SORTS = {
  score: ["Score", (j) => j.score, -1, "Lowest first", "Highest first"],
  posted: ["Date posted", (j) => j.posted_at || j.first_seen, -1, "Oldest first", "Newest first"], // the day we found it when the posting has no date
  first_seen: ["Date found", (j) => j.first_seen, -1, "Oldest first", "Newest first"],
  // Compared in US dollars a year, so the order is the same in every currency. Unknown values come last in both directions.
  salary: ["Salary", (j) => j.salary_usd_annual_est, -1, "Low to high", "High to low"],
  value: ["Pay after living costs", (j) => j.value_points, -1, "Least left first", "Most left first"],
  living: ["Living costs", (j) => j.living_usd, 1, "Cheapest first", "Dearest first"],
  path: ["Work visa", (j) => (j.visa_path ? Object.keys(VISA_PATH).indexOf(j.visa_path) : undefined), 1, "Best odds first", "Worst odds first"],
  title: ["Title", (j) => j.title.toLowerCase(), 1, "A to Z", "Z to A"],
  company: ["Company", (j) => j.company.toLowerCase(), 1, "A to Z", "Z to A"],
  location: ["Location", (j) => placeText(j).toLowerCase(), 1, "A to Z", "Z to A"],
  track: ["Track", (j) => TRACKS.indexOf(j.track), 1, "FPGA first", "FPGA last"],
  level: ["Level", (j) => LEVELS.indexOf(j.level), 1, "Junior first", "Senior first"],
  years: ["Years", (j) => j.min_years, 1, "Fewest first", "Most first"],
};

// The columns of the table: [sort key, heading, what it says on hover]
const COLUMNS = [
  ["title", "Job", ""],
  ["score", "Fit", "How well it fits you, out of 100"],
  ["salary", "Salary", "A year, before tax, as the posting states it"],
  ["posted", "Posted", "When the employer posted it, and when this page found it"],
];

// ---------------------------------------------------------------- filtering

const MAIN_FIELDS = ["track", "years", "mode", "visa", "country"];
const MORE_FIELDS = ["company", "type", "investor", "level", "skill", "source"];
const FIELDS = [...MAIN_FIELDS, ...MORE_FIELDS];
const field = (name) => $(`f-${name}`).value;

const semanticActive = () => semantic.mode === "meaning" && Boolean(semantic.rank?.size) && $("q").value.trim() === semantic.query;

function rebuildSemanticRank() {
  if (!semantic.results?.length) { semantic.rank = null; return; }
  const rank = new Map();
  let order = 0;
  for (const hit of semantic.results) {
    const job = byId.get(hit.id) ?? byVecId.get(hit.id);
    if (job && !rank.has(job.id)) rank.set(job.id, order++);
  }
  semantic.rank = rank.size ? rank : null;
}

function renderSearchUi() {
  pressed("search-keyword", semantic.mode === "keyword");
  pressed("search-meaning", semantic.mode === "meaning");
  $("q").placeholder = semantic.mode === "meaning" ? "Describe the role, skills or domain" : "Search title, company, city or skill";
  const status = $("search-status");
  status.textContent = semantic.notice;
  status.hidden = !semantic.notice;
}

function resetSemanticState() {
  semantic.controller?.abort();
  semantic.controller = null;
  semantic.query = "";
  semantic.results = null;
  semantic.rank = null;
  semantic.loading = false;
  semantic.notice = "";
  semantic.manualSort = false;
  renderSearchUi();
}

async function runSemanticSearch(raw) {
  semantic.controller?.abort();
  semantic.controller = null;
  const query = raw.trim();
  if (!query) { resetSemanticState(); refresh(); return; }
  if (query.length < SEMANTIC_MIN) {
    semantic.query = "";
    semantic.results = null;
    semantic.rank = null;
    semantic.loading = false;
    semantic.notice = "Type at least 3 characters to search by meaning.";
    renderSearchUi();
    refresh();
    return;
  }
  const controller = new AbortController();
  semantic.controller = controller;
  semantic.loading = true;
  semantic.notice = "Searching by meaning…";
  renderSearchUi();
  const params = new URLSearchParams({ q: query, limit: String(SEMANTIC_LIMIT) });
  if (dataVersion) params.set("v", dataVersion);
  try {
    const response = await fetch(`api/search?${params.toString()}`, { signal: controller.signal });
    if (controller.signal.aborted) return;
    if (response.status === 401) { signIn(); return; }
    if (!response.ok) throw new Error(String(response.status));
    const payload = await response.json();
    if (controller.signal.aborted) return;
    semantic.loading = false;
    semantic.query = query;
    semantic.results = Array.isArray(payload.results) ? payload.results : [];
    semantic.manualSort = false;
    rebuildSemanticRank();
    if (!semantic.results.length || (!semantic.rank && allChunksLoaded)) {
      semantic.rank = null;
      semantic.notice = "No meaning matches found yet. Showing keyword matches instead.";
    } else {
      semantic.notice = "";
    }
  } catch (error) {
    if (controller.signal.aborted || error?.name === "AbortError") return;
    semantic.loading = false;
    semantic.query = "";
    semantic.results = null;
    semantic.rank = null;
    semantic.notice = "Meaning search is unavailable right now. Showing keyword matches instead.";
  }
  renderSearchUi();
  refresh();
}

function filteredJobs(change = {}) {
  const s = { ...state, ...change };
  const f = Object.fromEntries(FIELDS.map((name) => [name, field(name)]));
  const useSemantic = semanticActive();
  const words = useSemantic ? [] : $("q").value.toLowerCase().split(/\s+/).filter(Boolean);
  return jobs.filter((j) => {
    const mark = mine.of(j.id);
    if (s.view === "todo" ? mark : mark !== s.view) return false;
    if (s.view === "todo" && !s.all && !j.for_me) return false;
    if (s.onlyNew && !isNew(j)) return false;
    if (s.onlyPaid && j.salary_raw === undefined) return false;
    if (f.mode && j.work_mode !== f.mode) return false;
    if (f.company && j.company !== f.company) return false;
    if (f.type && j.company_type !== f.type) return false;
    if (f.investor && !j.investor_tags.includes(f.investor)) return false;
    if (s.region && j.region !== s.region) return false;
    if (f.country && !j.countries.includes(f.country)) return false;
    if (f.track && j.track !== f.track) return false;
    if (f.level && j.level !== f.level) return false;
    if (f.years === "unknown" ? j.min_years !== undefined : f.years !== "" && !(j.min_years <= Number(f.years))) return false;
    if (f.visa && j.visa !== f.visa) return false;
    if (f.skill && !j.skills.includes(f.skill)) return false;
    if (f.source && !j.sources.includes(f.source)) return false;
    return useSemantic ? semantic.rank.has(j.id) : words.every((w) => j.text.includes(w));
  });
}

function sortedJobs() {
  if (semanticActive() && !semantic.manualSort) {
    return filteredJobs().sort((a, b) => semantic.rank.get(a.id) - semantic.rank.get(b.id));
  }
  const value = SORTS[state.sort][1];
  return filteredJobs().sort((a, b) => {
    const x = value(a), y = value(b);
    if (x === undefined || y === undefined) return (x === undefined) - (y === undefined) || b.score - a.score; // unknown years last
    return (x < y ? -1 : x > y ? 1 : 0) * state.dir || b.score - a.score || b.opened - a.opened;
  });
}

const narrowed = () => FIELDS.some((n) => field(n)) || $("q").value.trim() !== "" || state.region !== "" || state.onlyNew || state.onlyPaid;

function clearFilters() {
  for (const name of FIELDS) $(`f-${name}`).value = "";
  $("q").value = "";
  state.region = "";
  state.onlyNew = false;
  state.onlyPaid = false;
  resetSemanticState();
  refresh();
}

// Filters whose controls are folded away right now stay visible as buttons that remove them. The style sheet hides the ones that can be seen above.
function renderChosen() {
  const remove = (words, main, undo) => el("button", { type: "button", class: main ? "main-field" : "", ariaLabel: `Remove filter: ${words}`, onclick: () => { undo(); refresh(); $("filters-button").focus(); } },
    words, el("span", { "aria-hidden": "true" }, "×"));
  const fields = FIELDS.filter((name) => field(name)).map((name) => {
    const select = $(`f-${name}`);
    return remove(select.selectedOptions[0].textContent.replace(/ \(\d+\)$/, ""), MAIN_FIELDS.includes(name), () => { select.value = ""; });
  });
  if (state.onlyPaid) fields.unshift(remove("Salary stated", true, () => { state.onlyPaid = false; }));
  $("chosen").replaceChildren(...fields);
  $("chosen").hidden = !fields.length;
}

// ---------------------------------------------------------------- list

function facts(job) {
  return el("span", { class: "facts" },
    isNew(job) && el("b", { class: "new" }, "New") || "",
    job.work_mode === "Unspecified" ? "" : el("span", { class: "tag" }, job.work_mode),
    el("span", {}, job.track),
    job.level_basis === "assumed" || job.level === "Mid" ? "" : el("span", {}, job.level),
    el("span", { class: job.min_years === undefined ? "unknown" : "" }, yearsText(job)),
    job.investor_tags.length ? el("span", {}, investorText(job)) : "",
    job.trends_only ? el("span", { class: "unknown" }, "Trends only") : "",
    job.unlisted ? el("span", { class: "unknown" }, "Probably closed") : job.old ? el("span", { class: "unknown" }, "Old posting") : "",
    job.stale_since ? el("span", { class: "unknown" }, "Not checked lately") : "");
}

const tierBadge = (job) => el("span", { class: `tier tier-${job.value_tier.toLowerCase()}` }, `${job.value_tier} ${job.value_points}`);
// How many times the pay after tax covers the living costs.
const covers = (job) => `${(job.take_home_usd / job.living_usd).toFixed(1)}×`;

// A cell with a main line and a quieter second one. Unknown values stay readable but step back, and leave the phone layout.
function cell(name, main, sub, known = true) {
  return el("td", { role: "cell", class: `c-${name}${known ? "" : " unknown"}` }, el("span", { class: "main" }, main), sub ? el("span", { class: "sub" }, sub) : "");
}

const visaWords = (job) => { const [words, estimated] = VISA_PATH[job.visa_path] || []; return words && words + (estimated ? " (estimate)" : ""); };

// What the row leaves out: what is left of the pay, what living there costs, and the work visa.
function hoverCard(job) {
  const [visa, estimated] = VISA_PATH[job.visa_path] || [];
  const left = job.take_home_usd - job.living_usd;
  const row = (name, value, note) => [el("dt", {}, name), el("dd", {}, value, note ? el("span", { class: "note" }, note) : "")];
  return el("dl", {},
    ...(job.value_tier ? row("Left over", el("span", {}, tierBadge(job), ` ${money(left)} a year`), left > 0 ? `${job.value_points} of every 100 earned after tax` : "The pay does not cover the living costs")
      : row("Left over", "Not known", job.living_usd ? "The posting states no pay to compare" : "No living costs to compare with")),
    ...(job.living_usd ? row("Living costs", `About ${money(job.living_usd)} a year`, `One person, ${job.living_place || placeText(job)}${job.value_tier ? `. Pay after tax covers it ${covers(job)}` : ""}`)
      : row("Living costs", "Not known")),
    ...row("Work visa", visa || "Not stated", estimated ? `Our estimate, ${job.visa_route}` : visa && job.visa_path !== "home" ? "Says the posting" : ""));
}

// The pointer has to rest on a row for a moment, so that crossing the list does not flash a block for every job.
let cardTimer, cardByKeys = false;
function hideCard() { clearTimeout(cardTimer); hideTip(); }
function planCard(job, row, x) {
  hideCard();
  cardByKeys = x === undefined;
  cardTimer = setTimeout(() => { if (row.isConnected) showCard(row, x, hoverCard(job)); }, 150);
}

function listItem(job) {
  const paid = job.salary_raw !== undefined;
  const { posted_at: posted, first_seen: found } = job;
  return el("tr", { role: "row", class: "item", "aria-current": String(job === current),
    onpointerenter: (e) => { if (e.pointerType !== "touch") planCard(job, e.currentTarget, e.clientX); }, onpointerleave: hideCard, onclick: hideCard,
    onfocusin: (e) => { if (e.target.matches(":focus-visible")) planCard(job, e.currentTarget); }, onfocusout: hideCard },
    el("th", { role: "rowheader", scope: "row", class: "c-title" },
      el("button", { type: "button", class: "item-title", "data-id": job.id, onclick: () => openJob(job) }, job.title),
      el("span", { class: "item-place" }, el("span", { class: "firm" }, job.company), ` ${placeText(job)}${job.countries.length > 1 ? ` +${job.countries.length - 1}` : ""}`),
      facts(job)),
    el("td", { role: "cell", class: "c-score" }, String(job.score)),
    paid ? cell("salary", payText(job), job.salary_usd_annual_est ? "" : "As stated") : cell("salary", "Not stated", "", false),
    cell("posted", posted ? dateText(posted) : "Not stated", `Found ${dateText(found)}`, Boolean(posted)));
}

function sortBy(key) {
  semantic.manualSort = true;
  state.dir = state.sort === key ? -state.dir : SORTS[key][2];
  state.sort = key;
  refresh();
}

function renderColumns() {
  const focused = [...$("columns").children].findIndex((th) => th.contains(document.activeElement));
  $("columns").replaceChildren(...COLUMNS.map(([key, name, about]) => {
    const on = state.sort === key;
    const tip = (e) => about && showTip(e, about, [on ? `Sorted: ${SORTS[key][state.dir > 0 ? 3 : 4].toLowerCase()}` : "Press to sort by this"]);
    return el("th", { role: "columnheader", scope: "col", class: `c-${key === "title" ? "title" : key}`, "aria-sort": on ? (state.dir > 0 ? "ascending" : "descending") : "none" },
      el("button", { type: "button", onclick: () => { hideTip(); sortBy(key); }, onpointerenter: tip, onpointerleave: hideTip, onfocus: tip, onblur: hideTip }, name));
  }));
  if (focused >= 0) $("columns").children[focused].firstChild.focus();
}

function emptyMessage() {
  const say = (title, text, ...actions) => el("div", { class: "empty" }, el("p", { class: "empty-title" }, title), el("p", {}, text), el("div", { class: "buttons" }, ...actions));
  if (!jobs.length) return say("No jobs collected yet", "The page is working, but the last run saved no jobs. Start the “Job Radar” workflow in GitHub Actions, then reload.");
  const clear = button("Clear filters", clearFilters);
  if (state.view !== "todo") {
    if (narrowed()) return say("Nothing here with these filters", `Your ${MARKS[state.view].toLowerCase()} jobs do not match the filters above.`, clear);
    return {
      saved: say("No saved jobs yet", "Press Save on a job to keep it here while you decide."),
      applied: say("No applications marked yet", "After you apply on the employer's site, press Applied to keep track of it here."),
      hidden: say("Nothing hidden", "Press Hide on a job you do not want to see again. You can bring it back from here."),
    }[state.view];
  }
  if (state.all) return narrowed() ? say("No open job matches", "None of the jobs you have not marked yet match these filters.", clear) : say("You have been through every job", "New ones arrive every 6 hours.");
  const others = filteredJobs({ all: true }).length;
  const showAll = others ? button(`Show ${plural(others, "job")} outside your fit`, () => { state.all = true; refresh(); }) : "";
  if (!narrowed()) return say("You have been through every job that fits you", "New ones arrive every 6 hours. Until then, look through what you saved.", button("Open saved jobs", () => { state.view = "saved"; refresh(); }), showAll);
  return say(state.onlyNew && !others ? "Nothing new since your last visit" : "None of the jobs that fit you match", others ? `“Fits me” means FPGA or software roles asking for 2 years or less and posted in the last ${maxAge} days. Other jobs do match.` : "Try fewer filters.", clear, showAll);
}

function pressed(id, on) { $(id).setAttribute("aria-pressed", String(on)); }

function renderJobs() {
  hideCard();
  const list = sortedJobs();
  const focused = document.activeElement?.dataset?.id;
  $("regions").replaceChildren(...["", ...REGIONS].map((r) => el("button", { type: "button", "aria-pressed": String(state.region === r), onclick: () => { state.region = r; refresh(); $("regions").children[["", ...REGIONS].indexOf(r)].focus(); } },
    r === "APAC" ? "APAC" : r ? REGION_LABEL[r] : "Everywhere", " ", el("span", { class: "n" }, filteredJobs({ region: r }).length.toLocaleString()))));
  $("views").replaceChildren(...["todo", "saved", "applied", "hidden"].map((v, i) => el("button", { type: "button", "aria-pressed": String(state.view === v), onclick: () => { state.view = v; refresh(); $("views").children[i].focus(); } },
    v === "todo" ? "To decide" : MARKS[v], " ", el("span", { class: "n" }, filteredJobs({ view: v }).length.toLocaleString()))));
  pressed("scope-fit", !state.all);
  pressed("scope-all", state.all);
  $("only-new").hidden = !lastVisit;
  $("only-new").textContent = `New since ${lastVisit ? new Date(lastVisit).toLocaleDateString(undefined, { day: "numeric", month: "short" }) : ""} (${filteredJobs({ onlyNew: true }).length})`;
  pressed("only-new", state.onlyNew);
  pressed("only-paid", state.onlyPaid);
  for (const name of FIELDS) $(`f-${name}`).classList.toggle("on", field(name) !== "");
  const count = (names) => { const n = names.filter((x) => field(x)).length; return n ? ` (${n})` : ""; };
  $("filters-button").replaceChildren(el("span", { class: "on-wide" }, `More filters${count(MORE_FIELDS)}`), el("span", { class: "on-phone" }, `Filters${count(FIELDS)}`));
  $("clear").hidden = !narrowed();
  renderChosen();
  $("count").textContent = plural(list.length, "job");
  $("sort-key").value = state.sort;
  $("sort-dir").textContent = SORTS[state.sort][state.dir > 0 ? 3 : 4];
  $("sort-dir").title = "Reverse the order";
  renderColumns();

  $("list").replaceChildren(...list.slice(0, state.shown).map(listItem));
  renderListEnd(list);
  if (focused) itemOf(focused)?.focus({ preventScroll: true });
  return list;
}

function renderListEnd(list) {
  const closed = state.view === "todo" ? 0 : Object.entries(mine.all()).filter(([id, m]) => m === state.view && !byId.has(id)).length;
  $("list-end").replaceChildren(
    list.length ? "" : (!allChunksLoaded && (state.all || state.view !== "todo")) ? el("p", { class: "empty" }, "Loading the rest of the jobs…") : emptyMessage(),
    list.length > state.shown ? button(`Show ${Math.min(PAGE, list.length - state.shown)} more`, () => showMore(list), "more") : "",
    !allChunksLoaded && list.length ? el("p", { class: "muted closed" }, "Loading more jobs in the background…") : "",
    closed ? el("p", { class: "muted closed" }, `${plural(closed, "more job")} you marked ${closed === 1 ? "is" : "are"} no longer open.`) : "");
}

// Only the new rows are made. The ones above stay as they are.
function showMore(list) {
  const from = state.shown;
  state.shown += PAGE;
  $("list").append(...list.slice(from, state.shown).map(listItem));
  renderListEnd(list);
  $("list").children[from]?.querySelector(".item-title").focus();
}

const itemOf = (id) => [...$("list").querySelectorAll(".item-title")].find((b) => b.dataset.id === id);
const setCurrent = (id, on) => itemOf(id)?.closest(".item").setAttribute("aria-current", String(on));

// Filters changed: start at the top of the list. On a wide screen the reader follows if its job is gone from the list.
function refresh() {
  state.shown = PAGE;
  const list = renderJobs();
  $("list-scroll").scrollTop = 0;
  if (wide.matches && !list.includes(current)) showJob(list[0] ?? null);
}

// ---------------------------------------------------------------- reader

async function loadDetail(job) {
  const group = job.id.split(":")[0];
  if (!detailCache.has(group)) {
    detailCache.set(group, fetch(`data/details/${encodeURIComponent(group)}.json`).then((r) => { if (!r.ok) throw new Error(r.status); return r.json(); }));
  }
  try { return (await detailCache.get(group))[job.id] || {}; } catch { detailCache.delete(group); return { failed: true }; }
}

const linkedin = (kind, words) => `https://www.linkedin.com/search/results/${kind}/?keywords=${encodeURIComponent(words)}`;

function scoreParts(job, points = job.points) {
  const names = { region: ["Place", REGION_LABEL[job.region]], experience: ["Experience", job.min_years === undefined ? `${job.level} level` : yearsText(job)], track: ["Track", job.track], visa: ["Visa", VISA_LABEL[job.visa]] };
  if (!points) return el("p", { class: "muted" }, "Loading score breakdown…");
  return el("table", { class: "score-parts" }, el("tbody", {}, ...Object.entries(names).filter(([key]) => points && scoreMax[key]).map(([key, [name, why]]) => {
    const fill = el("span", { class: "meter-fill" });
    fill.style.width = `${(100 * points[key]) / scoreMax[key]}%`;
    return el("tr", {}, el("th", { scope: "row" }, name), el("td", {}, why), el("td", { class: "meter-cell", "aria-hidden": "true" }, el("span", { class: "meter" }, fill)), el("td", { class: "num" }, `${points[key]} of ${scoreMax[key]}`));
  })));
}

function fact(name, value, quote) {
  return value || quote ? [el("dt", {}, name), el("dd", {}, value, quote ? el("q", {}, quote.replace(/^[\s\-–•*·]+/, "")) : "")] : [];
}

// The six answers that decide whether to read on, in the same place for every job.
function glance(job) {
  const pay = payText(job), visa = visaWords(job);
  const cell = (name, value, known = true) => el("div", {}, el("dt", {}, name), el("dd", { class: known ? "" : "unknown" }, value));
  return el("dl", { class: "glance" },
    cell("Fit", el("span", {}, el("b", { class: "fit" }, String(job.score)), " of 100")),
    cell(pay && !job.salary_usd_annual_est ? "Pay as stated" : "Pay a year", pay || "Not stated", Boolean(pay)),
    cell("Experience", yearsText(job), job.min_years !== undefined),
    cell("Work mode", job.work_mode === "Unspecified" ? "Not stated" : modeText(job), job.work_mode !== "Unspecified"),
    cell("Work visa", visa || "Not stated", Boolean(visa)),
    cell("Posted", job.posted_at ? dateText(job.posted_at) : "Not stated", Boolean(job.posted_at)));
}

// Pay after tax as one bar: living costs, and what is left of it.
function valuePart(job) {
  const title = el("h3", {}, "Pay against living costs");
  if (!job.living_usd) return [title, el("p", { class: "muted" }, "There is no living cost for this place, so the pay can't be compared.")];
  const place = job.living_place || placeText(job);
  const costs = `Living costs of one person, ${place}`;
  if (!job.value_tier) return [title, el("p", {}, `${costs}: about ${money(job.living_usd)} a year. The posting does not state a pay we can compare, so it gets no points.`)];
  const left = job.take_home_usd - job.living_usd;
  const spent = el("span", { class: "split-spent" }), rest = el("span", { class: `split-left tier-${job.value_tier.toLowerCase()}` });
  spent.style.width = `${Math.min(100, (100 * job.living_usd) / job.take_home_usd)}%`;
  const row = (name, value) => el("tr", {}, el("th", { scope: "row" }, name), el("td", { class: "num" }, value));
  return [title,
    el("p", { class: "verdict" }, tierBadge(job), left > 0 ? ` Of every 100 earned after tax, ${job.value_points} are left.` : " The pay does not cover the living costs."),
    el("div", { class: "split", "aria-hidden": "true" }, spent, rest),
    el("table", { class: "sums" }, el("tbody", {}, row("Pay after tax, about", money(job.take_home_usd)), row(costs, money(job.living_usd)), row(left < 0 ? "Missing" : "Left over", money(Math.abs(left))))),
    el("details", { class: "method" }, el("summary", {}, "How this is worked out"),
      el("p", {}, `${living.method || ""} ${tierWords()}`.trim()),
      el("p", { class: "links" }, ...(living.sources || []).map((x) => link(x.url, x.name) || x.name)))];
}

const tierWords = () => (living.tiers ? `${Object.entries(living.tiers).map(([name, from], i, all) => (i + 1 < all.length ? `${name} is ${from} to ${all[i + 1][1] - 1} points` : `${name} is ${from} or more`)).join(", ")}.` : "");

// sara runs only in the owner's terminal. The page knows nothing but the job id it copies.
async function copySaraCommand(job) {
  const command = `sara ${/^[\w:.=@/-]+$/.test(job.id) ? job.id : `'${job.id.replaceAll("'", "'\\''")}'`}`;
  try { await navigator.clipboard.writeText(command); toast(`Copied: ${command}`); } catch { toast(`Your browser blocked copying. The command is: ${command}`); }
}

function renderReader() {
  const job = current, body = $("reader-body");
  $("actions").hidden = !job;
  if (!job) {
    body.replaceChildren(el("p", { class: "muted", id: "job-title" }, "When the list has a job in it, you can read it here."));
    return;
  }
  const level = job.level + ({ assumed: ", assumed because the posting does not say", years: ", from the years asked for", model: ", as Gemini reads the posting" }[job.level_basis] || "");
  const cautions = [
    job.unlisted ? "Missing from the latest list, so it has probably closed. It leaves this page after 3 days without it."
      : job.old && `Posted more than ${maxAge} days ago, so it is not in “Fits me”. It may be filled already.`,
    job.stale_since && `This source could not be checked in full since ${timeText(job.stale_since)}. The job may have closed.`].filter(Boolean);
  const known = el("dl", { class: "known" });
  const fitNote = el("p", { class: "muted small", hidden: true }, "“In short” and “Your fit” were written by Gemini from the posting. Check them before you apply.");
  const scoreBox = el("div", {});
  const posting = el("div", { class: "posting" }, el("p", { class: "muted" }, "Loading the posting…"));
  const fill = (d) => {
    const fit = job.fit ?? d.fit;
    const byDegree = Object.entries(job.years_by_degree || d.years_by_degree || {}).map(([k, v]) => `${v}+ with ${k}`).join(", ");
    const mail = d.contact_email && el("a", { href: `mailto:${encodeURIComponent(d.contact_email).replace("%40", "@")}` }, d.contact_email);
    const places = (d.locations || []).join("; ");
    const paid = job.salary_raw && job.salary_raw + (job.salary_period && !/year|month|hour|annu|\/|per |lpa|p\.a/i.test(job.salary_raw) ? ` ${PERIOD_LABEL[job.salary_period]}` : "");
    const rough = job.salary_usd_annual_est && (job.salary_currency !== currency() || job.salary_period !== "yearly") ? `. Roughly ${payText(job)} a year` : "";
    const employer = [[job.company_type, investorText(job) && `backed by ${investorText(job)}`].filter(Boolean).join(", "), d.about].filter(Boolean).join(". ");
    fitNote.hidden = !fit;
    scoreBox.replaceChildren(scoreParts(job, job.points ?? d.points));
    // Pay, experience and visa are answered in the summary above. What follows is what those answers rest on.
    known.replaceChildren(
      ...fact("In short", d.summary),
      ...fact("Your fit", fit && `${fit}. ${d.fit_reason || ""}`),
      ...fact("Pay", paid && paid + rough),
      ...fact("Experience", byDegree, d.years_evidence),
      ...fact("Visa", d.visa_note && el("span", {}, d.visa_note, " ", link(d.visa_source, "Official rules") || ""), d.visa_evidence),
      ...fact("Moving", { Yes: "Helps with relocation", No: "No relocation help" }[job.relocation], d.relocation_evidence),
      ...fact("Skills", [...job.skills, ...(d.more_skills || [])].join(", ")),
      ...fact("Level", level),
      ...fact("Employer", employer),
      ...fact("Locations", places && places !== placeText(job) ? places : ""),
      ...fact("Contact", d.contact_name && mail ? el("span", {}, `${d.contact_name}, `, mail) : mail || d.contact_name),
      ...fact("Listing", `First seen ${dateText(job.first_seen)}. Found on${job.sources.map((x) => SOURCE_LABEL[x] || x).join(", ")}.`));
  };
  fill({});
  body.replaceChildren(
    el("header", { class: "job-head" },
      el("h2", { id: "job-title", tabIndex: -1 }, job.title),
      el("p", { class: "job-place" }, el("span", { class: "firm" }, job.company), ` ${placeText(job)}${morePlaces(job)}`),
      el("button", { type: "button", class: "quiet copy-command", title: "Copies the terminal command that builds your interview dossier for this job", onclick: () => copySaraCommand(job) }, "Copy sara cmd"),
      cautions.length ? el("div", { class: "caution" }, ...cautions.map((text) => el("p", {}, text))) : ""),
    glance(job),
    known,
    fitNote,
    el("section", { id: "value" }, ...valuePart(job)),
    el("section", {}, el("h3", {}, `Why it scores ${job.score}`), scoreBox),
    el("section", {}, el("h3", {}, "From the posting"), posting),
    el("section", {}, el("h3", {}, "Find someone to ask"), el("p", { class: "links" },
      link(linkedin("people", `${job.company} technical recruiter ${job.city || job.country || ""}`.trim()), "Recruiters on LinkedIn"),
      link(linkedin("companies", job.company), "Company on LinkedIn"))));
  body.scrollTop = 0;
  renderActions();
  const load = () => loadDetail(job).then((d) => {
    if (current !== job) return;
    if (d.failed) {
      posting.replaceChildren(el("p", {}, "The posting text could not be loaded. Check your connection."), button("Try again", () => { posting.replaceChildren(el("p", { class: "muted" }, "Loading the posting…")); load(); }));
      return;
    }
    fill(d);
    posting.replaceChildren(el("p", { class: "excerpt" }, d.excerpt || "The full description has not been collected yet."), link(job.url, "Read the full posting") || "");
  });
  load();
}

function renderActions() {
  const mark = mine.of(current.id);
  // The style sheet shows the key only while it works, see onKey.
  const markButton = (name, label, key) => el("button", { type: "button", "aria-pressed": String(mark === name), "aria-keyshortcuts": key, "data-mark": name, onclick: () => setMark(current, name) }, label, el("kbd", { "aria-hidden": "true" }, key));
  $("actions").replaceChildren(button("List", closeReader, "back"), link(current.url, "Apply", "apply") || "", markButton("saved", "Save", "S"), markButton("applied", "Applied", "A"), markButton("hidden", "Hide", "H"));
}

// Put a job in the reader without touching the address or, on a phone, opening the reader screen.
function showJob(job) {
  setCurrent(current?.id, false);
  current = job;
  setCurrent(job?.id, true);
  renderReader();
}

function openJob(job) {
  setAddress(`#jobs/${encodeURIComponent(job.id)}`);
  showJob(job);
  setReading(true);
}

function setAddress(hash) {
  if (wide.matches || document.body.classList.contains("reading")) window.history.replaceState(null, "", hash);
  else { window.history.pushState(null, "", hash); pushed = true; }
}

// On a phone the reader covers the list. The list keeps its place underneath.
function setReading(on) {
  const phone = on && !wide.matches;
  const was = document.body.classList.contains("reading");
  if (phone && !was) scrolls[view] = $("main").scrollTop;
  document.body.classList.toggle("reading", phone);
  if (phone) $(view === "jobs" ? "job-title" : "application-title").focus({ preventScroll: true });
  else if (was) {
    $("main").scrollTop = scrolls[view];
    if (view === "jobs") itemOf(current?.id)?.focus({ preventScroll: true }); else applications.focusRow();
  }
}

function closeReader() {
  if (pushed) { pushed = false; window.history.back(); return; }
  window.history.replaceState(null, "", `#${view}`);
  setReading(false);
}

function setMark(job, mark) {
  const before = mine.of(job.id);
  const list = sortedJobs();
  const at = list.indexOf(job);
  const apply = (value) => mine.save({ [job.id]: value ?? null });
  const kept = apply(before === mark ? null : mark);
  const inReader = $("actions").contains(document.activeElement);
  const after = renderJobs();
  // Move on to the job that took this one's place.
  const next = at < 0 || after.includes(job) ? job : after[Math.min(at, after.length - 1)] ?? null;
  if (next && document.body.classList.contains("reading")) openJob(next);
  else { showJob(next); if (!next) { if (document.body.classList.contains("reading")) closeReader(); } else if (wide.matches) window.history.replaceState(null, "", `#jobs/${encodeURIComponent(next.id)}`); }
  if (wide.matches) {
    if (inReader) $("actions").querySelector(`[data-mark="${mark}"]`)?.focus();
    else itemOf(next?.id)?.focus();
    itemOf(next?.id)?.scrollIntoView({ block: "nearest" });
  }
  const done = mine.of(job.id) ? { saved: "Saved", applied: "Marked as applied", hidden: "Hidden" }[mark] : "Moved back to “To decide”";
  toast(kept || mine.account() ? `${done}: ${job.title}` : "Your browser blocks storage, so this mark is lost when you close the page.", () => {
    apply(before);
    renderJobs();
    if (wide.matches || document.body.classList.contains("reading")) openJob(job);
  });
}

// ---------------------------------------------------------------- applications

const applications = setupApplications({
  getJson, setAddress, setReading, closeReader,
  active: () => view === "applications",
  isOpen: (id) => byId.has(id),
  findJob: (id) => byId.get(id) ?? closedById.get(id),
  markOf: (id) => mine.of(id),
  marksKnown: () => mine.account() !== null,
  hasServer: () => mine.account() !== false,
  appliedIds: () => Object.keys(mine.all()).filter((id) => mine.of(id) === "applied"),
  // Unlike setMark this stays where it is, because there is nothing left to decide.
  setApplied(id, on, title, undone) {
    const before = mine.of(id);
    const apply = (value) => { const kept = mine.save({ [id]: value ?? null }); marksChanged(); return kept; };
    const kept = apply(on ? "applied" : null);
    toast(kept || mine.account() ? `${on ? "Marked as applied" : "Mark removed"}: ${title}` : "Your browser blocks storage, so this mark is lost when you close the page.", () => { apply(before); undone(); });
  },
});

function marksChanged() {
  if (jobs.length) { renderJobs(); if (current) renderActions(); }
  applications.refresh();
}

// ---------------------------------------------------------------- marks in the account

const signIn = () => location.assign("login");

// How many marks and of which kind, such as "3 Saved, 1 Hidden".
const kinds = (some) => Object.keys(MARKS).map((m) => [Object.values(some).filter((x) => x === m).length, MARKS[m]]).filter(([n]) => n).map(([n, name]) => `${n.toLocaleString()} ${name}`).join(", ");

let asked = false; // the question opens by itself once per visit, after that it waits in the footer
let retry;
let warned = false; // the message about a failure is shown once until marks can be saved again
function syncChanged() {
  const account = mine.account();
  $("sign-out").hidden = account === false;
  $("marks-where").textContent = account === false ? "Saved, Applied and Hidden are kept only in this browser. Export them to move to another device or to keep a copy."
    : "Saved, Applied and Hidden are kept in your account and show up on every device you sign in on. Export them to keep a copy.";
  if (account === false) return;
  const waiting = mine.unsentCount();
  const missing = Object.keys(mine.missing()).length;
  const unsaved = mine.failed() && waiting;
  const notice = unsaved ? [el("span", {}, `${plural(waiting, "mark")} not synced`), button("Try again", () => mine.sync())]
    : missing ? [el("span", {}, `${plural(missing, "mark")} only in this browser`), button("Decide", askAboutMissing)] : [];
  $("sync").replaceChildren(...notice);
  clearTimeout(retry);
  if (unsaved) retry = setTimeout(() => mine.sync(), 60000);
  if (unsaved && !warned) toast(`Not saved to your account: ${plural(waiting, "mark")}. ${waiting === 1 ? "It is" : "They are"} kept in this browser and will be sent again.`, $("toast").hidden ? undefined : lastUndo); // the job just marked can still be undone
  warned = Boolean(unsaved);
  if (!missing) { if ($("missing-dialog").open) $("missing-dialog").close(); } else if (!asked && !document.querySelector("dialog[open]")) askAboutMissing();
}

function askAboutMissing() {
  const missing = mine.missing();
  const count = Object.keys(missing).length;
  asked = true;
  $("missing-text").textContent = `${plural(count, "mark")} in this browser ${count === 1 ? "is" : "are"} not in your account: ${kinds(missing)}. Nothing has been changed.`;
  $("missing-message").textContent = "";
  if (!$("missing-dialog").open) $("missing-dialog").showModal();
}

async function uploadMissing() {
  $("missing-upload").disabled = $("missing-discard").disabled = true;
  const count = await mine.upload();
  $("missing-upload").disabled = $("missing-discard").disabled = false;
  if (count !== null) { $("missing-dialog").close(); toast(`Uploaded ${plural(count, "mark")} to your account.`); } else $("missing-message").textContent = "Not uploaded. Your marks are still in this browser. Check your connection and try again.";
}

function discardMissing() {
  const count = Object.keys(mine.missing()).length;
  const undo = mine.discard();
  $("missing-dialog").close();
  toast(`Discarded ${plural(count, "mark")} from this browser.`, undo);
}

function exportMarks() {
  download("job-radar-marks.json", JSON.stringify({ exported_at: new Date().toISOString(), marks: mine.all() }, null, 1), "application/json");
}

// Signing out empties this browser, so it asks first when that would lose marks.
async function signOut() {
  await mine.settle();
  const unsent = mine.unsentCount();
  const missing = Object.keys(mine.missing()).length;
  const unchecked = mine.failed() && !unsent && Object.keys(mine.all()).length; // the account did not answer, so it is not known what it has
  if (!unsent && !missing && !unchecked) { leave(); return; }
  const parts = [unsent && `${plural(unsent, "change")} to your marks ${unsent === 1 ? "has" : "have"} not been sent to your account.`, missing && `${plural(missing, "mark")} ${missing === 1 ? "is" : "are"} only in this browser.`, unchecked && "Your account did not answer, so it is not known whether it has all your marks."];
  $("leave-text").textContent = `${parts.filter(Boolean).join(" ")} Signing out deletes the marks in this browser.`;
  if (!$("leave-dialog").open) $("leave-dialog").showModal();
}

async function leave() {
  $("leave-dialog").close();
  try {
    const response = await fetch("logout", { method: "POST" });
    if (!response.ok && response.status !== 401) throw new Error(response.status);
  } catch { toast("Not signed out. Check your connection and try again."); return; }
  mine.forget();
  store.remove("jr.lastVisit");
  signIn();
}

let toastTimer;
let lastUndo;
function toast(text, undo) {
  lastUndo = undo;
  const hide = () => { $("toast").hidden = true; };
  $("toast").replaceChildren(el("span", {}, text), undo ? button("Undo", () => { hide(); undo(); }) : "");
  $("toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(hide, 7000);
}

// Shortcuts work only while the list or the reader has the focus, so they never catch normal typing.
function onKey(event) {
  if (event.key === "Escape") hideCard();
  if (event.ctrlKey || event.metaKey || event.altKey || event.target.matches("select, input")) return;
  const mark = { s: "saved", a: "applied", h: "hidden" }[event.key.toLowerCase()];
  if (mark && current) { event.preventDefault(); setMark(current, mark); return; }
  if (event.currentTarget !== $("list") || !["ArrowDown", "ArrowUp"].includes(event.key)) return;
  const items = [...$("list").querySelectorAll(".item-title")];
  const target = items[items.indexOf(document.activeElement) + (event.key === "ArrowDown" ? 1 : -1)];
  if (!target) return;
  event.preventDefault();
  target.focus();
  if (wide.matches) openJob(byId.get(target.dataset.id));
}

// ---------------------------------------------------------------- export and import

function download(name, text, type) {
  const a = el("a", { href: URL.createObjectURL(new Blob([text], { type })), download: name });
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

async function exportCsv() {
  if (!allChunksLoaded) {
    $("data-message").textContent = "Finishing job load before exporting…";
    await remainingChunksPromise;
  }
  const cell = (value) => {
    let text = String(value ?? "");
    if (/^[=+\-@\t\r]/.test(text)) text = `'${text}`; // stop spreadsheets running it as a formula
    return `"${text.replaceAll('"', '""')}"`;
  };
  const head = ["Score", "Title", "Company", "City", "Country", "Region", "Track", "Level", "Min years", "Visa", "Work mode", "Remote from", "Salary", "Salary min", "Salary max", "Currency", "Salary period", "Rough USD a year", "USD a year after tax (estimate)", "Living costs USD a year (estimate)", "Points left over", "Rating", "Work visa", "Visa route", "Company type", "Investors", "Skills", "Source", "First seen", "Posted", "My mark", "Link"];
  const lines = sortedJobs().map((j) => [j.score, j.title, j.company, j.city, j.country, REGION_LABEL[j.region], j.track, j.level, j.min_years, j.visa,
    j.work_mode, j.remote_scope, j.salary_raw, j.salary_min, j.salary_max, j.salary_currency, j.salary_period, j.salary_usd_annual_est, j.take_home_usd, j.living_usd, j.value_points, j.value_tier, visaWords(j), j.visa_route, j.company_type, investorText(j),
    j.skills.join("; "), j.sources.join("; "), j.first_seen, j.posted_at, mine.of(j.id), j.url].map(cell).join(","));
  download("job-radar.csv", "\ufeff" + [head.map(cell).join(","), ...lines].join("\r\n"), "text/csv");
  $("data-message").textContent = `Exported ${plural(lines.length, "job")}.`;
}

async function importMarks(file) {
  try {
    const data = JSON.parse(await file.text());
    const entries = Object.entries(data.marks ?? {}).filter(([id, v]) => id && id.length <= 300 && Object.hasOwn(MARKS, v)); // one the account refuses would hold up all others
    if (!entries.length) throw new Error("empty");
    mine.save(Object.fromEntries(entries));
    refresh();
    marksChanged();
    $("data-message").textContent = `Imported ${plural(entries.length, "mark")}.`;
  } catch { $("data-message").textContent = "That file has no Job Radar marks in it. Choose a file made with “Export marks”."; }
}

function populateDynamicFilters() {
  const values = (pick) => countBy(jobs, pick).map(([k, n]) => [k, `${k} (${n})`]);
  const keep = (select, items, label) => {
    const chosen = select.value;
    fillSelect(select, items, label);
    if (chosen && [...select.options].some((o) => o.value === chosen)) select.value = chosen;
  };
  keep($("f-company"), values((j) => j.company).sort((a, b) => a[0].localeCompare(b[0])), "Any company");
  keep($("f-investor"), values((j) => j.investor_tags), "Any investor");
  keep($("f-country"), values((j) => j.countries).sort((a, b) => a[0].localeCompare(b[0])), "Any country");
  keep($("f-skill"), values((j) => j.skills), "Any skill");
  keep($("f-source"), countBy(jobs, (j) => j.sources).map(([k, n]) => [k, `${SOURCE_LABEL[k] || k} (${n})`]), "Any source");
}

function setupJobs() {
  fillSelect($("f-track"), TRACKS.map((t) => [t]), "Any track");
  fillSelect($("f-years"), [...[0, 1, 2, 3, 5, 8].map((n) => [String(n), n ? `Up to ${plural(n, "year")}` : "No experience"]), ["unknown", "Years not stated"]], "Any experience");
  fillSelect($("f-mode"), MODES.map((m) => [m, MODE_LABEL[m]]), "Any work mode");
  fillSelect($("f-type"), TYPES.map((t) => [t]), "Any company type");
  fillSelect($("f-visa"), VISAS.map((v) => [v, VISA_LABEL[v]]), "Any visa status");
  fillSelect($("f-level"), LEVELS.map((l) => [l]), "Any level");
  populateDynamicFilters();
  fillSelect($("sort-key"), Object.entries(SORTS).map(([k, [label]]) => [k, label]));
  for (const name of FIELDS) $(`f-${name}`).addEventListener("change", refresh);
  $("scope-fit").addEventListener("click", () => { state.all = false; refresh(); });
  $("scope-all").addEventListener("click", () => { state.all = true; refresh(); });
  $("only-new").addEventListener("click", () => { state.onlyNew = !state.onlyNew; refresh(); });
  $("only-paid").addEventListener("click", () => { state.onlyPaid = !state.onlyPaid; refresh(); });
  $("filters-button").addEventListener("click", () => {
    const open = $("toolbar").classList.toggle("open");
    $("filters-button").setAttribute("aria-expanded", String(open));
  });
  $("clear").addEventListener("click", () => { clearFilters(); $("q").focus(); });
  $("sort-key").addEventListener("change", (e) => { semantic.manualSort = true; state.sort = e.target.value; state.dir = SORTS[state.sort][2]; refresh(); });
  $("sort-dir").addEventListener("click", () => { semantic.manualSort = true; state.dir = -state.dir; refresh(); });
  let timer;
  const setSearchMode = (mode) => {
    if (semantic.mode === mode) return;
    clearTimeout(timer);
    semantic.mode = mode;
    resetSemanticState();
    if (mode === "meaning" && $("q").value.trim()) runSemanticSearch($("q").value);
    else refresh();
  };
  $("search-keyword").addEventListener("click", () => setSearchMode("keyword"));
  $("search-meaning").addEventListener("click", () => setSearchMode("meaning"));
  renderSearchUi();
  $("q").addEventListener("input", () => {
    clearTimeout(timer);
    if (semantic.mode === "meaning") {
      semantic.controller?.abort();
      semantic.controller = null;
      const value = $("q").value;
      timer = setTimeout(() => runSemanticSearch(value), SEMANTIC_DEBOUNCE);
    } else {
      timer = setTimeout(refresh, 120);
    }
  });
  $("list").addEventListener("keydown", onKey);
  document.addEventListener("scroll", () => { if (!cardByKeys) hideCard(); }, { capture: true, passive: true }); // the arrow keys scroll the list themselves
  $("reader").addEventListener("keydown", onKey);
  $("csv").addEventListener("click", exportCsv);
  $("marks-import").addEventListener("click", () => $("marks-file").click());
  $("marks-file").addEventListener("change", (e) => { if (e.target.files[0]) importMarks(e.target.files[0]); e.target.value = ""; });
  wide.addEventListener("change", () => { setReading(false); if (wide.matches && !current) showJob(sortedJobs()[0] ?? null); });
}

// ---------------------------------------------------------------- footer, theme and tabs

// Work for parts that are not on screen yet. The returned function does it right away, for when they are opened first.
function whenIdle(work) {
  let done = false;
  const run = () => { if (!done) { done = true; work(); } };
  if (window.requestIdleCallback) requestIdleCallback(run); else setTimeout(run, 200);
  return run;
}
let buildTrends = () => {};
let buildHealth = () => {};

function renderHealth(health, generated, leftOut) {
  $("updated").textContent = `Updated ${new Date(generated).toLocaleString(undefined, { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" })}`;
  const sources = Object.values(health.sources || {}).sort((a, b) => (a.status === "ok") - (b.status === "ok") || a.name.localeCompare(b.name));
  const features = Object.entries(health.features || {});
  const local = (s) => s.source === "workday"; // read only when the owner runs it, so waiting is normal
  const count = (status) => sources.filter((s) => s.status === status && (status === "ok" || !local(s))).length;
  const quiet = sources.filter((s) => s.stale && !local(s)).length;
  const due = sources.some((s) => s.stale && local(s)) && "Workday sources are due for a local run";
  const problems = [count("failed") && `${count("failed")} failed`, count("partial") && `${count("partial")} incomplete`, count("deferred") && `${count("deferred")} waiting`, quiet && `${quiet} without a recent check`].filter(Boolean).join(", ");
  const broken = features.filter(([, f]) => f.status === "failed").length;
  $("health-button").textContent = `Feeds ${count("ok")}/${sources.length}${broken ? `, ${plural(broken, "issue")}` : ""}`;
  const details = [`${count("ok")} of ${sources.length} company feeds ok`, problems, due, broken && `${plural(broken, "feature")} failed`].filter(Boolean).join(", ");
  $("health-button").setAttribute("aria-description", details);
  tipOn($("health-button"), () => details);
  $("health-summary").textContent = "Workday is read by local runs, so those sources wait between them. Waiting means the source was not read in this run. Incomplete means it listed fewer jobs than it should. In both cases the last known jobs stay in the list and it is tried again on a later run. Skipped means the feature is not set up or was turned off."
    + (leftOut ? ` The page is full, so ${plural(leftOut, "job")} with the lowest scores ${leftOut === 1 ? "is" : "are"} not shown.` : "");
  buildHealth = whenIdle(() => renderFeeds(health, sources, features));
}

function renderFeeds(health, sources, features) {
  const symbol = { ok: "✓ ok", failed: "✕ failed", partial: "◐ incomplete", deferred: "… waiting", skipped: "– skipped" };
  const label = { database: "Database", jsearch: "JSearch", telegram: "Telegram alerts", enrichment: "Reading postings, Gemini 3.5 Flash Lite", gemini: "Market overview, Gemini Helium", vectors: "Semantic search index, Vectorize" };
  const table = (head, rows) => el("div", { class: "scroll" }, el("table", {}, el("thead", {}, el("tr", {}, ...head.map((h) => el("th", { scope: "col" }, h)))),
    el("tbody", {}, ...rows.map((r) => el("tr", { class: `is-${r[1]}` }, ...r.map((c, i) => el("td", { class: i === 1 ? "status" : "" }, i === 1 ? symbol[c] || c : c instanceof Node ? c : String(c ?? ""))))))));
  const note = (key, f) => (key === "jsearch" && f.used_today !== undefined
    ? [f.note, `${f.used_today} requests today, ${f.used_31_days} in 31 days`, f.empty_searches?.length ? `No results: ${f.empty_searches.join(", ")}` : ""].filter(Boolean).join(". ") : [f.note, f.use].filter(Boolean).join(". "));
  const feeds = table(["Company", "Status", "Source", "Open jobs", "Last complete check", "Note"], sources.map((s) => [s.name, s.status, SOURCE_LABEL[s.source] || s.source, s.open_jobs == null || (!s.last_success && !s.open_jobs) ? "not known" : s.open_jobs, s.last_success ? timeText(s.last_success) : "never", s.note]));
  const rows = [...feeds.querySelectorAll("tbody tr")];
  const found = el("p", { class: "muted", role: "status" }, plural(rows.length, "feed"));
  const search = () => {
    const words = find.querySelector("input").value.trim();
    let shown = 0;
    rows.forEach((row, i) => { row.hidden = !sources[i].name.toLowerCase().includes(words.toLowerCase()); shown += !row.hidden; });
    feeds.hidden = !shown;
    found.textContent = shown ? (words ? `${shown} of ${plural(rows.length, "feed")}` : plural(rows.length, "feed")) : `No feed is called “${words}”. The guide says how to add a company.`;
  };
  const find = el("label", { class: "find" }, "Find a company", el("input", { type: "search", autocomplete: "off", oninput: search }));
  $("health").replaceChildren(
    el("h3", {}, "Features"), table(["Name", "Status", "Note"], features.map(([key, f]) => [label[key] || key, f.status, note(key, f)])),
    el("h3", {}, "VC job boards"), el("p", { class: "muted" }, "Skipped boards forbid automated reading. We read their companies' own job feeds instead. Open a board to check it by hand."),
    table(["Board", "Status", "Note"], (health.boards || []).map((b) => [link(b.url, b.name) || b.name, b.status, b.note])),
    el("h3", {}, "Company feeds"), find, found, feeds);
}

function tipOn(node, words) {
  for (const type of ["pointerenter", "focus"]) node.addEventListener(type, (e) => showTip(e, words()));
  for (const type of ["pointerleave", "blur", "click"]) node.addEventListener(type, hideTip);
}

function startTypewriters() {
  // Every word is laid out unseen in the same place, so the slot is always as wide as the widest one.
  $("slot").append(...[...new Set(GREETINGS)].map((word) => el("span", { class: "word sizer" }, `${word}!`)));
  let turn = -1;
  typewriter($("greeting"), () => { turn = (turn + 1) % GREETINGS.length; return [GREETINGS[turn], 3000]; }, { type: 90, erase: 50, still: true });
  typewriter($("line"), () => { const line = nextLine(); $("line-spoken").textContent = line; return [line, 5000]; }, { type: 25, erase: 12 });
}

function setupPage() {
  const dark = () => (document.documentElement.dataset.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light")) === "dark";
  const words = () => (dark() ? "Switch to light theme" : "Switch to dark theme");
  const name = () => { $("icon-sun").toggleAttribute("hidden", !dark()); $("icon-moon").toggleAttribute("hidden", dark()); $("theme").ariaLabel = words(); };
  $("theme").addEventListener("click", () => { document.documentElement.dataset.theme = dark() ? "light" : "dark"; store.set("jr.theme", document.documentElement.dataset.theme); name(); });
  tipOn($("theme"), words);
  tipOn($("sign-out"), () => "Sign out");
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", name);
  name();

  const showCurrency = () => {
    $("currency").replaceChildren(...Object.entries(CURRENCIES).map(([code, long], i) => el("button", { type: "button", "aria-pressed": String(code === currency()), ariaLabel: long, onclick: () => { setCurrency(code); $("currency").children[i].focus(); } }, code)));
    $("currency-select").value = currency();
  };
  fillSelect($("currency-select"), Object.keys(CURRENCIES).map((code) => [code]));
  $("currency-select").addEventListener("change", (e) => setCurrency(e.target.value));
  onCurrency(() => { showCurrency(); if (jobs.length) { renderJobs(); renderReader(); } });
  showCurrency();
  startTypewriters();

  const openTools = (on) => { $("tools").classList.toggle("open", on); $("tools-button").setAttribute("aria-expanded", String(on)); };
  $("tools-button").addEventListener("click", () => openTools(!$("tools").classList.contains("open")));
  $("foot").addEventListener("keydown", (e) => { if (e.key === "Escape") { openTools(false); $("tools-button").focus(); } });
  document.addEventListener("click", (e) => { if (!$("foot").contains(e.target)) openTools(false); });

  $("sign-out").addEventListener("click", signOut);
  for (const id of ["marks-export", "marks-export-foot", "missing-export", "leave-export"]) $(id).addEventListener("click", exportMarks);
  $("missing-upload").addEventListener("click", uploadMissing);
  $("missing-discard").addEventListener("click", discardMissing);
  $("leave-retry").addEventListener("click", () => { $("leave-dialog").close(); signOut(); });
  $("leave-anyway").addEventListener("click", leave);
  for (const what of ["health", "data"]) $(`${what}-button`).addEventListener("click", () => { if (what === "health") buildHealth(); $("data-message").textContent = ""; $(`${what}-dialog`).showModal(); });
  for (const b of document.querySelectorAll("[data-close]")) b.addEventListener("click", () => b.closest("dialog").close());
  for (const d of document.querySelectorAll("dialog")) d.addEventListener("click", (e) => { if (e.target === d) d.close(); });
  for (const [i, tab] of TABS.entries()) {
    $(`tab-${tab}`).addEventListener("click", () => goTo(tab));
    $(`tab-${tab}`).addEventListener("keydown", (e) => {
      if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
      const other = TABS[(i + (e.key === "ArrowRight" ? 1 : TABS.length - 1)) % TABS.length];
      goTo(other);
      $(`tab-${other}`).focus();
    });
  }
}

function goTo(tab) {
  const hash = tab === "trends" ? "#trends" : tab === "applications" ? applications.address() : wide.matches && current ? `#jobs/${encodeURIComponent(current.id)}` : "#jobs";
  window.history.replaceState(null, "", hash);
  route();
}

function showTab(tab) {
  if (tab === view) return;
  const reading = document.body.classList.contains("reading");
  if (view && !reading) scrolls[view] = $("main").scrollTop;
  document.body.classList.remove("reading");
  pushed = false;
  view = tab;
  for (const name of TABS) {
    const on = name === tab;
    $(name).hidden = !on;
    $(`tab-${name}`).setAttribute("aria-selected", String(on));
    $(`tab-${name}`).tabIndex = on ? 0 : -1;
  }
  document.title = `${{ jobs: "Jobs", trends: "Market trends", applications: "Applications" }[tab]} | śōdha`;
  document.body.classList.toggle("with-panes", tab !== "trends");
  $("main").scrollTop = scrolls[tab] ?? 0;
}

// #jobs, #jobs/<job id>, #trends, #applications or #applications/<number, or job id when it is only marked here>
function route() {
  const [tab, part] = location.hash.slice(1).split("/");
  if (tab === "trends") {
    showTab("trends");
    trendsReady.then(() => {
      buildTrends();
      if (view === "trends") openTrends();
    });
    return;
  }
  showTab(TABS.includes(tab) ? tab : "jobs");
  let id = "";
  try { id = decodeURIComponent(part || ""); } catch { /* broken link: show the list */ }
  if (view === "applications") {
    if (!id) pushed = false;
    applications.show(id);
    return;
  }
  const job = view === "jobs" ? byId.get(id) : undefined;
  if (!job) {
    if (id && !allChunksLoaded) {
      remainingChunksPromise.then(() => {
        if (view === "jobs" && location.hash === `#jobs/${encodeURIComponent(id)}` && byId.has(id)) route();
      });
      return;
    }
    pushed = false;
    setReading(false);
    if (view === "jobs" && wide.matches && !current) showJob(sortedJobs()[0] ?? null);
    return;
  }
  if (job !== current) showJob(job);
  setReading(true);
  if (wide.matches) itemOf(job.id)?.scrollIntoView({ block: "nearest" });
}

async function getJson(name, fallback) {
  try {
    const response = await fetch(`data/${name}.json`, { cache: "no-cache" });
    if (response.status === 401) signIn();
    if (!response.ok) throw new Error(response.status);
    return await response.json();
  } catch (error) {
    if (fallback === undefined) throw error;
    return fallback;
  }
}

async function fetchChunk(chunk, isFirst = false) {
  const suffix = !isFirst && chunk.hash ? `?v=${encodeURIComponent(chunk.hash)}` : "";
  const response = await fetch(`data/${chunk.file}${suffix}`, { cache: "no-cache" });
  if (response.status === 401) signIn();
  if (!response.ok) throw new Error(response.status);
  return (await response.json()).jobs || [];
}

const wholeJob = (j) => ({ ...j, countries: j.countries || [], skills: j.skills || [], investor_tags: j.investor_tags || [], work_mode: j.work_mode || "Unspecified", opened: Date.parse(j.opened_at || j.first_seen) });
const indexJob = (j) => {
  const w = wholeJob(j);
  w.text = [w.title, w.company, w.city, ...w.countries, ...w.skills, w.track, ...w.investor_tags].join(" ").toLowerCase();
  return w;
};

async function start() {
  let manifest, firstRows;
  const synced = mine.sync();
  const others = Promise.all([getJson("history", []), getJson("health", {}), getJson("insights", {}), getJson("closed", [])]);
  const firstChunkFetch = fetchChunk({ file: "jobs-0.json" }, true);
  try {
    [manifest, firstRows] = await Promise.all([getJson("jobs-index"), firstChunkFetch]);
  } catch {
    $("load-state").replaceChildren(el("p", { class: "empty-title" }, "The jobs could not be loaded"),
      el("p", {}, "Check your connection first. If it is fine, see whether the last run in GitHub Actions finished."),
      button("Try again", () => { $("load-state").replaceChildren(el("p", {}, "Loading jobs…")); start(); }));
    return;
  }
  const chunks = manifest.chunks || [];
  const extraPriority = chunks.slice(1).filter((c) => c.for_me);
  const priorityExtraRows = extraPriority.length ? (await Promise.all(extraPriority.map((c) => fetchChunk(c)))).flat() : [];
  const restChunks = chunks.slice(1).filter((c) => !c.for_me);

  setRates(manifest.rates || {});
  scoreMax = manifest.score_max || {};
  maxAge = manifest.max_age_days ?? maxAge;
  living = manifest.living || {};
  dataVersion = manifest.generated_at || "";
  jobs = [...firstRows, ...priorityExtraRows].map(indexJob);
  byId = new Map(jobs.map((j) => [j.id, j]));
  byVecId = new Map(jobs.map((j) => [vectorId(j.id), j]));
  allChunksLoaded = restChunks.length === 0;

  setupJobs();
  renderJobs();
  $("load-state").hidden = true;
  $("tools").hidden = $("tools-button").hidden = false;
  window.history.scrollRestoration = "manual"; // otherwise going back jumps to the element called "jobs"
  addEventListener("hashchange", route);
  addEventListener("popstate", route);
  addEventListener("online", () => mine.sync());
  document.addEventListener("visibilitychange", () => { if (mine.account() !== false && !document.hidden) mine.sync(); }); // marks made on another device
  route();

  let aux = null;
  const auxDataPromise = others.then(([past, health, overview, gone]) => {
    aux = { past, health, overview, gone };
    closedById = new Map(gone.map((j) => [j.id, j]));
    renderHealth(health, manifest.generated_at, manifest.left_out);
  });

  remainingChunksPromise = restChunks.length
    ? Promise.all(restChunks.map((c) => fetchChunk(c))).then((batches) => {
      const added = batches.flat().map(indexJob);
      for (const j of added) {
        if (!byId.has(j.id)) {
          jobs.push(j);
          byId.set(j.id, j);
          byVecId.set(vectorId(j.id), j);
        }
      }
      allChunksLoaded = true;
      if (semantic.mode === "meaning" && semantic.results?.length) {
        rebuildSemanticRank();
        if (!semantic.rank) semantic.notice = "No meaning matches found yet. Showing keyword matches instead.";
        renderSearchUi();
      }
      populateDynamicFilters();
      renderJobs();
      if (wide.matches && !current) showJob(sortedJobs()[0] ?? null);
      applications.refresh();
    }).catch(() => {
      allChunksLoaded = true;
      renderJobs();
    })
    : Promise.resolve();

  trendsReady = Promise.all([remainingChunksPromise, auxDataPromise]).then(() => {
    if (!aux) return;
    buildTrends = whenIdle(() => setupTrends({ jobs, closed: aux.gone.map(wholeJob), snapshots: aux.past, insights: aux.overview, generatedAt: manifest.generated_at, now: Date.parse(manifest.generated_at) }));
  });
  void synced;
}

setupPage();
start();
