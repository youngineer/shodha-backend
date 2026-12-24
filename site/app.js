// Job text comes from other companies, so it is only ever inserted with textContent, never as HTML.
const $ = (id) => document.getElementById(id);
const LEVELS = ["Intern", "Entry", "Mid", "Senior", "Staff+", "Manager"];
const TRACKS = ["FPGA/RTL", "Software", "ASIC/Verification", "Embedded/Firmware", "Other Relevant"];
const REGIONS = ["APAC", "Other", "India"];
const VISAS = ["Yes", "Not stated", "No"];
const REGION_LABEL = { APAC: "APAC outside India", Other: "Rest of world", India: "India" };
const VISA_LABEL = { Yes: "Sponsors visa", No: "No visa support", "Not stated": "Visa not stated" };
const MARKS = { saved: "Saved", applied: "Applied", hidden: "Hidden" };
const SOURCE_LABEL = { greenhouse: "Greenhouse", lever: "Lever", ashby: "Ashby", workday: "Workday", smartrecruiters: "SmartRecruiters", successfactors: "SuccessFactors", jsearch: "JSearch", a16z: "a16z job board" };
const MODES = ["Remote", "Hybrid", "On-site", "Unspecified"];
const MODE_LABEL = { Remote: "Remote", Hybrid: "Hybrid", "On-site": "On-site", Unspecified: "Work mode not stated" };
const SCOPE_LABEL = { Global: "from anywhere", APAC: "from Asia-Pacific", "Country-Restricted": "from certain countries only" };
const TYPES = ["Startup / VC-Backed", "Enterprise", "HFT / Quant"];
const MODEL_LABEL = { "gemini-3.5-flash-lite": "Gemini 3.5 Flash Lite", "gemini-helium": "Gemini Helium" };
const PERIOD_LABEL = { yearly: "a year", monthly: "a month", hourly: "an hour" };
// key: [button, days, words in a sentence]
const WINDOWS = {
  daily: ["Daily", 1, "24 hours"], weekly: ["Weekly", 7, "7 days"], biweekly: ["Bi-weekly", 14, "14 days"],
  monthly: ["Monthly", 30, "30 days"], quarterly: ["Quarterly", 90, "90 days"], yearly: ["Yearly", 365, "365 days"],
};
const PAGE = 60;
const MIN_HISTORY_DAYS = 14;
const MIN_SAMPLE = 20;

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key === "class") node.className = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key in node && key !== "role") node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...children.filter((c) => c !== null && c !== undefined && c !== ""));
  return node;
}

const store = {
  get(key, fallback) { try { return JSON.parse(localStorage.getItem(key)) ?? fallback; } catch { return fallback; } },
  set(key, value) { try { localStorage.setItem(key, JSON.stringify(value)); return true; } catch { return false; } },
};

function safeUrl(url) {
  try { const u = new URL(url); return u.protocol === "https:" || u.protocol === "http:" ? u.href : null; } catch { return null; }
}

function link(href, text, cls = "") {
  const url = safeUrl(href);
  return url ? el("a", { href: url, target: "_blank", rel: "noopener noreferrer", class: cls }, text) : null;
}

function fillSelect(select, options, all) {
  select.replaceChildren(...(all === undefined ? [] : [el("option", { value: "" }, all)]),
    ...options.map(([value, label]) => el("option", { value }, label ?? value)));
}

function countBy(items, pick) {
  const counts = new Map();
  for (const item of items) for (const key of [].concat(pick(item) ?? [])) counts.set(key, (counts.get(key) || 0) + 1);
  return [...counts].sort((a, b) => b[1] - a[1] || String(a[0]).localeCompare(String(b[0])));
}

const plural = (n, one, many = `${one}s`) => `${n.toLocaleString()} ${n === 1 ? one : many}`;
const yearsText = (j) => (j.min_years === undefined ? "Years not stated" : j.min_years === 0 ? "No experience needed" : `${j.min_years}+ ${j.min_years === 1 ? "year" : "years"}`);
const placeText = (j) => [j.city, j.country].filter((p, i, a) => p && a.indexOf(p) === i).join(", ") || (j.region === "APAC" ? "APAC" : "Location not stated");
const morePlaces = (j) => (j.countries.length > 1 ? ` and ${plural(j.countries.length - 1, "other country", "other countries")}` : "");
const dateText = (iso) => (iso ? new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "");
const timeText = (iso) => new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
const wide = matchMedia("(min-width: 900px)");
const usd = (n) => `US$${Math.round(n / 1000).toLocaleString()}K`;

// Short pay for the list, such as "$150K to $210K" or "₹25L to ₹40L". The reader quotes the posting's own words.
const SYMBOL = { USD: "$", SGD: "S$", AUD: "A$", NZD: "NZ$", HKD: "HK$", CAD: "C$", EUR: "€", GBP: "£", JPY: "¥", INR: "₹", KRW: "₩" };
function payText(job) {
  if (job.salary_raw === undefined) return "";
  const { salary_min: low, salary_max: high, salary_currency: currency } = job;
  const sign = SYMBOL[currency] ?? (currency ? `${currency} ` : "");
  const short = (n) => (currency === "INR" && n >= 1e5 ? `${+(n / 1e5).toFixed(1)}L` : n >= 1e6 ? `${+(n / 1e6).toFixed(2)}M` : n >= 1e4 ? `${+(n / 1e3).toFixed(1)}K` : n.toLocaleString());
  const range = low === undefined ? `up to ${sign}${short(high)}` : high === undefined ? `from ${sign}${short(low)}` : low === high ? sign + short(low) : `${sign}${short(low)} to ${sign}${short(high)}`;
  return range + ({ monthly: " a month", hourly: " an hour" }[job.salary_period] || "");
}

const modeText = (j) => MODE_LABEL[j.work_mode ?? "Unspecified"] + (j.work_mode === "Remote" && j.remote_scope ? `, ${SCOPE_LABEL[j.remote_scope]}` : "");
const investorText = (j) => (j.investor_tags || []).map((tag) => (tag === "Y Combinator" && j.batch ? `Y Combinator ${j.batch}` : tag)).join(", ");

// ---------------------------------------------------------------- state

let jobs = [];
let byId = new Map();
let scoreMax = {};
let maxAge = 180; // older postings are not in "Fits me"
let snapshots = [];
let closedJobs = []; // only the fields the trends need
let insights = {};
let generatedAt = "";
let now = 0; // the time of the data, so the windows match what was collected
let trendWindow = store.get("jr.window", "weekly");
if (!Object.hasOwn(WINDOWS, trendWindow)) trendWindow = "weekly";
let marks = store.get("jr.marks", {});
let unsent = store.get("jr.unsent", {}); // marks the server does not have yet, null for a removed one
let account = null; // true: marks are kept on the server too. false: this copy of the page has no server part. null: not known yet
let current = null; // the job in the reader
let pushed = false; // the phone reader was opened from the list, so Back can use the browser history
let listScroll = 0;
const state = { view: "todo", all: false, region: "", onlyNew: false, onlyPaid: false, sort: "score", dir: -1, shown: PAGE };
const detailCache = new Map();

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
  first_seen: ["First seen", (j) => j.first_seen, -1, "Oldest first", "Newest first"],
  salary: ["Salary", (j) => j.salary_usd_annual_est, -1, "Low to high", "High to low"], // in rough US dollars a year, undisclosed last
  title: ["Title", (j) => j.title.toLowerCase(), 1, "A to Z", "Z to A"],
  company: ["Company", (j) => j.company.toLowerCase(), 1, "A to Z", "Z to A"],
  location: ["Location", (j) => placeText(j).toLowerCase(), 1, "A to Z", "Z to A"],
  track: ["Track", (j) => TRACKS.indexOf(j.track), 1, "FPGA first", "FPGA last"],
  level: ["Level", (j) => LEVELS.indexOf(j.level), 1, "Junior first", "Senior first"],
  years: ["Years", (j) => j.min_years, 1, "Fewest first", "Most first"],
  visa: ["Visa", (j) => VISAS.indexOf(j.visa), 1, "Sponsors first", "Sponsors last"],
};

// ---------------------------------------------------------------- filtering

const FIELDS = ["track", "years", "mode", "visa", "country", "type", "investor", "level", "skill", "source"];
const MORE_FIELDS = ["type", "investor", "level", "skill", "source"];
const field = (name) => $(`f-${name}`).value;

function filteredJobs(change = {}) {
  const s = { ...state, ...change };
  const f = Object.fromEntries(FIELDS.map((name) => [name, field(name)]));
  const words = $("q").value.toLowerCase().split(/\s+/).filter(Boolean);
  return jobs.filter((j) => {
    const mark = marks[j.id];
    if (s.view === "todo" ? mark : mark !== s.view) return false;
    if (s.view === "todo" && !s.all && !j.for_me) return false;
    if (s.onlyNew && !isNew(j)) return false;
    if (s.onlyPaid && j.salary_raw === undefined) return false;
    if (f.mode && j.work_mode !== f.mode) return false;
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
    return words.every((w) => j.text.includes(w));
  });
}

function sortedJobs() {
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
  refresh();
}

// ---------------------------------------------------------------- list

function facts(job) {
  const pay = payText(job);
  return el("span", { class: "facts" },
    isNew(job) && el("b", { class: "new" }, "New") || "",
    pay ? el("span", { class: "tag pay" }, pay) : "",
    job.work_mode === "Unspecified" ? "" : el("span", { class: "tag" }, job.work_mode),
    job.investor_tags.length ? el("span", {}, investorText(job)) : "",
    el("span", {}, job.track),
    job.level_basis === "assumed" || job.level === "Mid" ? "" : el("span", {}, job.level),
    el("span", { class: job.min_years === undefined ? "unknown" : "" }, yearsText(job)),
    job.visa === "Not stated" ? "" : el("span", {}, VISA_LABEL[job.visa]),
    job.trends_only ? el("span", { class: "unknown" }, "Trends only") : "",
    job.unlisted ? el("span", { class: "unknown" }, "Probably closed") : job.old ? el("span", { class: "unknown" }, "Old posting") : "");
}

function listItem(job) {
  return el("li", {}, el("button", { type: "button", class: "item", "data-id": job.id, "aria-current": String(job === current), onclick: () => openJob(job) },
    el("span", { class: "item-title" }, job.title),
    el("span", { class: "item-score", title: "Score out of 100" }, String(job.score)),
    el("span", { class: "item-place" }, el("span", { class: "firm" }, job.company), ` ${placeText(job)}${job.countries.length > 1 ? ` +${job.countries.length - 1}` : ""}`),
    facts(job)));
}

const button = (text, onclick, cls = "") => el("button", { type: "button", class: cls, onclick }, text);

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
  const list = sortedJobs();
  const focused = document.activeElement?.dataset?.id;
  $("regions").replaceChildren(...["", ...REGIONS].map((r) => el("button", { type: "button", "aria-pressed": String(state.region === r), onclick: () => { state.region = r; refresh(); $("regions").children[["", ...REGIONS].indexOf(r)].focus(); } },
    r === "APAC" ? "APAC" : r ? REGION_LABEL[r] : "Everywhere", " ", el("span", { class: "n" }, filteredJobs({ region: r }).length.toLocaleString()))));
  $("views").replaceChildren(...["todo", "saved", "applied", "hidden"].map((v, i) => el("button", { type: "button", "aria-pressed": String(state.view === v), onclick: () => { state.view = v; refresh(); $("views").children[i].focus(); } },
    v === "todo" ? "To decide" : MARKS[v], " ", el("span", { class: "n" }, filteredJobs({ view: v }).length.toLocaleString()))));
  pressed("scope-fit", !state.all);
  pressed("scope-all", state.all);
  $("only-new").hidden = !lastVisit;
  $("only-new").textContent = `New since ${lastVisit ? dateText(lastVisit) : ""} (${filteredJobs({ onlyNew: true }).length})`;
  pressed("only-new", state.onlyNew);
  pressed("only-paid", state.onlyPaid);
  for (const name of FIELDS) $(`f-${name}`).classList.toggle("on", field(name) !== "");
  const count = (names) => { const n = names.filter((x) => field(x)).length; return n ? ` (${n})` : ""; };
  $("filters-button").replaceChildren(el("span", { class: "on-wide" }, `More filters${count(MORE_FIELDS)}`), el("span", { class: "on-phone" }, `Filters${count(FIELDS)}`));
  $("clear").hidden = !narrowed();
  $("count").textContent = plural(list.length, "job");
  $("sort-key").value = state.sort;
  $("sort-dir").textContent = SORTS[state.sort][state.dir > 0 ? 3 : 4];
  $("sort-dir").title = "Reverse the order";

  $("list").replaceChildren(...list.slice(0, state.shown).map(listItem));
  const closed = state.view === "todo" ? 0 : Object.entries(marks).filter(([id, m]) => m === state.view && !byId.has(id)).length;
  $("list-end").replaceChildren(
    list.length ? "" : emptyMessage(),
    list.length > state.shown ? button(`Show ${Math.min(PAGE, list.length - state.shown)} more`, () => { state.shown += PAGE; renderJobs(); $("list").children[state.shown - PAGE]?.firstChild.focus(); }, "more") : "",
    closed ? el("p", { class: "muted closed" }, `${plural(closed, "more job")} you marked ${closed === 1 ? "is" : "are"} no longer open.`) : "");
  if (focused) itemOf(focused)?.focus({ preventScroll: true });
  return list;
}

const itemOf = (id) => [...$("list").querySelectorAll(".item")].find((b) => b.dataset.id === id);

// Filters changed: start at the top of the list. On a wide screen the reader follows if its job is gone from the list.
function refresh() {
  state.shown = PAGE;
  const list = renderJobs();
  $("list-pane").scrollTop = 0;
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

function scoreParts(job) {
  const names = { region: ["Place", REGION_LABEL[job.region]], experience: ["Experience", job.min_years === undefined ? `${job.level} level` : yearsText(job)], track: ["Track", job.track], visa: ["Visa", VISA_LABEL[job.visa]] };
  return el("table", { class: "score-parts" }, el("tbody", {}, ...Object.entries(names).filter(([key]) => job.points && scoreMax[key]).map(([key, [name, why]]) => {
    const fill = el("span", { class: "meter-fill" });
    fill.style.width = `${(100 * job.points[key]) / scoreMax[key]}%`;
    return el("tr", {}, el("th", { scope: "row" }, name), el("td", {}, why), el("td", { class: "meter-cell", "aria-hidden": "true" }, el("span", { class: "meter" }, fill)), el("td", { class: "num" }, `${job.points[key]} of ${scoreMax[key]}`));
  })));
}

function fact(name, value, quote) {
  return value ? [el("dt", {}, name), el("dd", {}, value, quote ? el("q", {}, quote.replace(/^[\s\-–•*·]+/, "")) : "")] : [];
}

function renderReader() {
  const job = current, body = $("reader-body");
  $("actions").hidden = !job;
  if (!job) {
    body.replaceChildren(el("p", { class: "muted", id: "job-title" }, "When the list has a job in it, you can read it here."));
    return;
  }
  const level = job.level + ({ assumed: ", assumed because the posting does not say", years: ", from the years asked for", model: ", as Gemini reads the posting" }[job.level_basis] || "");
  const dates = [job.posted_at && `Posted ${dateText(job.posted_at)}`, `First seen ${dateText(job.first_seen)}`].filter(Boolean).join(". ");
  const byDegree = Object.entries(job.years_by_degree || {}).map(([k, v]) => `${v}+ with ${k}`).join(", ");
  const known = el("dl", { class: "known" });
  const posting = el("div", { class: "posting" }, el("p", { class: "muted" }, "Loading the posting…"));
  const fill = (d) => {
    const mail = d.contact_email && el("a", { href: `mailto:${encodeURIComponent(d.contact_email).replace("%40", "@")}` }, d.contact_email);
    const places = (d.locations || []).join("; ");
    const paid = job.salary_raw && job.salary_raw + (job.salary_period && !/year|month|hour|annu|\/|per |lpa|p\.a/i.test(job.salary_raw) ? ` ${PERIOD_LABEL[job.salary_period]}` : "");
    const rough = job.salary_usd_annual_est && (job.salary_currency !== "USD" || job.salary_period !== "yearly") ? `. Roughly ${usd(job.salary_usd_annual_est)} a year` : "";
    const employer = [job.company_type, investorText(job) && `backed by ${investorText(job)}`, d.about].filter(Boolean).join(". ");
    known.replaceChildren(
      ...fact("In short", d.summary),
      ...fact("Your fit", job.fit && `${job.fit}. ${d.fit_reason || ""}`),
      ...fact("Pay", paid ? paid + rough : "Not stated"),
      ...fact("Work mode", modeText(job)),
      ...fact("Experience", yearsText(job) + (byDegree ? ` (${byDegree})` : ""), d.years_evidence),
      ...fact("Visa", VISA_LABEL[job.visa], d.visa_evidence),
      ...fact("Moving", { Yes: "Helps with relocation", No: "No relocation help" }[job.relocation], d.relocation_evidence),
      ...fact("Skills", [...job.skills, ...(d.more_skills || [])].join(", ")),
      ...fact("Level", level),
      ...fact("Employer", employer),
      ...fact("Locations", places && places !== placeText(job) ? places : ""),
      ...fact("Contact", d.contact_name && mail ? el("span", {}, `${d.contact_name}, `, mail) : mail || d.contact_name),
      ...fact("Listing", `${dates}. Found on ${job.sources.map((x) => SOURCE_LABEL[x] || x).join(", ")}.`));
  };
  fill({});
  body.replaceChildren(
    el("header", { class: "job-head" },
      el("h2", { id: "job-title", tabIndex: -1 }, job.title),
      el("p", { class: "job-place" }, el("span", { class: "firm" }, job.company), ` ${placeText(job)}${morePlaces(job)}`),
      job.unlisted ? el("p", { class: "muted" }, "Missing from the latest list, so it has probably closed. It leaves this page after 3 days without it.")
        : job.old ? el("p", { class: "muted" }, `Posted more than ${maxAge} days ago, so it is not in “Fits me”. It may be filled already.`) : ""),
    known,
    job.fit ? el("p", { class: "muted small" }, "“In short” and “Your fit” were written by Gemini from the posting. Check them before you apply.") : "",
    el("section", {}, el("h3", {}, `Why it scores ${job.score}`), scoreParts(job)),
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
  const mark = marks[current.id];
  const markButton = (name, label) => el("button", { type: "button", "aria-pressed": String(mark === name), onclick: () => setMark(current, name) }, label);
  $("actions").replaceChildren(link(current.url, "Apply", "apply") || "", markButton("saved", "Save"), markButton("applied", "Applied"), markButton("hidden", "Hide"));
}

// Put a job in the reader without touching the address or, on a phone, opening the reader screen.
function showJob(job) {
  itemOf(current?.id)?.setAttribute("aria-current", "false");
  current = job;
  itemOf(job?.id)?.setAttribute("aria-current", "true");
  renderReader();
}

function openJob(job) {
  const hash = `#jobs/${encodeURIComponent(job.id)}`;
  if (wide.matches || document.body.classList.contains("reading")) window.history.replaceState(null, "", hash);
  else { window.history.pushState(null, "", hash); pushed = true; }
  showJob(job);
  setReading(true);
}

// On a phone the reader covers the list. The list keeps its place underneath.
function setReading(on) {
  const phone = on && !wide.matches;
  const was = document.body.classList.contains("reading");
  if (phone && !was) listScroll = scrollY;
  document.body.classList.toggle("reading", phone);
  if (phone) $("job-title").focus({ preventScroll: true });
  else if (was) { scrollTo(0, listScroll); itemOf(current?.id)?.focus({ preventScroll: true }); }
}

function closeReader() {
  if (pushed) { pushed = false; window.history.back(); return; }
  window.history.replaceState(null, "", "#jobs");
  setReading(false);
}

function setMark(job, mark) {
  const before = marks[job.id];
  const list = sortedJobs();
  const at = list.indexOf(job);
  const apply = (value) => saveMarks({ [job.id]: value ?? null });
  const kept = apply(before === mark ? null : mark);
  const inReader = $("actions").contains(document.activeElement);
  const after = renderJobs();
  // Move on to the job that took this one's place.
  const next = at < 0 || after.includes(job) ? job : after[Math.min(at, after.length - 1)] ?? null;
  if (next && document.body.classList.contains("reading")) openJob(next);
  else { showJob(next); if (!next) { if (document.body.classList.contains("reading")) closeReader(); } else if (wide.matches) window.history.replaceState(null, "", `#jobs/${encodeURIComponent(next.id)}`); }
  if (wide.matches) {
    if (inReader) [...$("actions").children].find((b) => b.textContent === { saved: "Save", applied: "Applied", hidden: "Hide" }[mark])?.focus();
    else itemOf(next?.id)?.focus();
    itemOf(next?.id)?.scrollIntoView({ block: "nearest" });
  }
  const done = marks[job.id] ? { saved: "Saved", applied: "Marked as applied", hidden: "Hidden" }[mark] : "Moved back to “To decide”";
  toast(kept || account ? `${done}: ${job.title}` : "Your browser blocks storage, so this mark is lost when you close the page.", () => {
    apply(before);
    renderJobs();
    if (wide.matches || document.body.classList.contains("reading")) openJob(job);
  });
}

// ---------------------------------------------------------------- marks on the server

// The browser keeps a copy, so marking works offline. What the server has not confirmed is sent again later.
function saveMarks(changes) {
  for (const [id, mark] of Object.entries(changes)) if (mark) marks[id] = mark; else delete marks[id];
  Object.assign(unsent, changes);
  store.set("jr.unsent", unsent);
  const kept = store.set("jr.marks", marks);
  if (account !== false) syncMarks();
  return kept;
}

const signIn = () => location.assign("login");

let syncing = null;
let again = false;
function syncMarks() {
  if (syncing) { again = true; return syncing; }
  syncing = exchangeMarks().finally(() => {
    syncing = null;
    if (again) { again = false; syncMarks(); }
  });
  return syncing;
}

async function exchangeMarks() {
  const sent = { ...unsent };
  const send = Object.keys(sent).length > 0;
  const signal = AbortSignal.timeout(15000);
  let failed = false;
  try {
    const response = await fetch("api/marks", send ? { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ changes: sent }), signal } : { cache: "no-store", signal });
    if (response.status === 401) { signIn(); return; }
    if ([404, 405, 501].includes(response.status)) account = false; // a plain web server
    if (!response.ok) throw new Error(response.status);
    const saved = (await response.json()).marks;
    account = true;
    for (const [id, mark] of Object.entries(sent)) if (unsent[id] === mark) delete unsent[id];
    for (const [id, mark] of Object.entries(unsent)) if (mark) saved[id] = mark; else delete saved[id]; // marked while this was under way
    store.set("jr.unsent", unsent);
    const differs = Object.keys({ ...saved, ...marks }).some((id) => saved[id] !== marks[id]);
    marks = saved;
    store.set("jr.marks", marks);
    if (differs && jobs.length) { renderJobs(); if (current) renderActions(); }
  } catch { failed = true; }
  $("sign-out").hidden = !account;
  $("marks-where").textContent = account ? "Saved, Applied and Hidden are kept in your account and show up on every device you sign in on. Export them to keep a copy."
    : "Saved, Applied and Hidden are kept only in this browser. Export them to move to another device or to keep a copy.";
  const waiting = Object.keys(unsent).length;
  $("sync").textContent = account && failed && waiting ? `${plural(waiting, "mark")} not saved to your account yet. ${waiting === 1 ? "It is" : "They are"} kept in this browser and sent when you are back online.` : "";
}

async function signOut() {
  do await syncMarks(); while (syncing);
  if (Object.keys(unsent).length) { toast("Not signed out, because some marks are not saved to your account yet. Check your connection and try again."); return; }
  try {
    const response = await fetch("logout", { method: "POST" });
    if (!response.ok && response.status !== 401) throw new Error(response.status);
  } catch { toast("Not signed out. Check your connection and try again."); return; }
  for (const key of ["jr.marks", "jr.unsent", "jr.lastVisit"]) try { localStorage.removeItem(key); } catch { /* storage blocked */ }
  signIn();
}

let toastTimer;
function toast(text, undo) {
  const hide = () => { $("toast").hidden = true; };
  $("toast").replaceChildren(el("span", {}, text), undo ? button("Undo", () => { hide(); undo(); }) : "");
  $("toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(hide, 7000);
}

// Shortcuts work only while the list or the reader has the focus, so they never catch normal typing.
function onKey(event) {
  if (event.ctrlKey || event.metaKey || event.altKey || event.target.matches("select, input")) return;
  const mark = { s: "saved", a: "applied", h: "hidden" }[event.key.toLowerCase()];
  if (mark && current) { event.preventDefault(); setMark(current, mark); return; }
  if (event.currentTarget !== $("list") || !["ArrowDown", "ArrowUp"].includes(event.key)) return;
  const items = [...$("list").querySelectorAll(".item")];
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

function exportCsv() {
  const cell = (value) => {
    let text = String(value ?? "");
    if (/^[=+\-@\t\r]/.test(text)) text = `'${text}`; // stop spreadsheets running it as a formula
    return `"${text.replaceAll('"', '""')}"`;
  };
  const head = ["Score", "Title", "Company", "City", "Country", "Region", "Track", "Level", "Min years", "Visa", "Work mode", "Remote from", "Salary", "Salary min", "Salary max", "Currency", "Salary period", "Rough USD a year", "Company type", "Investors", "Skills", "Source", "First seen", "Posted", "My mark", "Link"];
  const lines = sortedJobs().map((j) => [j.score, j.title, j.company, j.city, j.country, REGION_LABEL[j.region], j.track, j.level, j.min_years, j.visa,
    j.work_mode, j.remote_scope, j.salary_raw, j.salary_min, j.salary_max, j.salary_currency, j.salary_period, j.salary_usd_annual_est, j.company_type, investorText(j),
    j.skills.join("; "), j.sources.join("; "), j.first_seen, j.posted_at, marks[j.id], j.url].map(cell).join(","));
  download("job-radar.csv", "\ufeff" + [head.map(cell).join(","), ...lines].join("\r\n"), "text/csv");
  $("data-message").textContent = `Exported ${plural(lines.length, "job")}.`;
}

async function importMarks(file) {
  try {
    const data = JSON.parse(await file.text());
    const entries = Object.entries(data.marks ?? {}).filter(([, v]) => Object.hasOwn(MARKS, v));
    if (!entries.length) throw new Error("empty");
    saveMarks(Object.fromEntries(entries));
    refresh();
    if (current) renderActions();
    $("data-message").textContent = `Imported ${plural(entries.length, "mark")}.`;
  } catch { $("data-message").textContent = "That file has no Job Radar marks in it. Choose a file made with “Export marks”."; }
}

function setupJobs() {
  const values = (pick) => countBy(jobs, pick).map(([k, n]) => [k, `${k} (${n})`]);
  fillSelect($("f-track"), TRACKS.map((t) => [t]), "Any track");
  fillSelect($("f-years"), [...[0, 1, 2, 3, 5, 8].map((n) => [String(n), n ? `Up to ${plural(n, "year")}` : "No experience"]), ["unknown", "Years not stated"]], "Any experience");
  fillSelect($("f-mode"), MODES.map((m) => [m, MODE_LABEL[m]]), "Any work mode");
  fillSelect($("f-type"), TYPES.map((t) => [t]), "Any company type");
  fillSelect($("f-investor"), values((j) => j.investor_tags), "Any investor");
  fillSelect($("f-visa"), VISAS.map((v) => [v, VISA_LABEL[v]]), "Any visa status");
  fillSelect($("f-country"), values((j) => j.countries).sort((a, b) => a[0].localeCompare(b[0])), "Any country");
  fillSelect($("f-level"), LEVELS.map((l) => [l]), "Any level");
  fillSelect($("f-skill"), values((j) => j.skills), "Any skill");
  fillSelect($("f-source"), countBy(jobs, (j) => j.sources).map(([k, n]) => [k, `${SOURCE_LABEL[k] || k} (${n})`]), "Any source");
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
  $("sort-key").addEventListener("change", (e) => { state.sort = e.target.value; state.dir = SORTS[state.sort][2]; refresh(); });
  $("sort-dir").addEventListener("click", () => { state.dir = -state.dir; refresh(); });
  let timer;
  $("q").addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(refresh, 120); });
  $("list").addEventListener("keydown", onKey);
  $("reader").addEventListener("keydown", onKey);
  $("back").addEventListener("click", closeReader);
  $("csv").addEventListener("click", exportCsv);
  $("marks-export").addEventListener("click", () => download("job-radar-marks.json", JSON.stringify({ exported_at: new Date().toISOString(), marks }, null, 1), "application/json"));
  $("sign-out").addEventListener("click", signOut);
  $("marks-import").addEventListener("click", () => $("marks-file").click());
  $("marks-file").addEventListener("change", (e) => { if (e.target.files[0]) importMarks(e.target.files[0]); e.target.value = ""; });
  wide.addEventListener("change", () => { renderTrends(); setReading(false); if (wide.matches && !current) showJob(sortedJobs()[0] ?? null); });
}

// ---------------------------------------------------------------- trends

const pct = (part, whole) => (whole ? Math.round((100 * part) / whole) : 0);

function showTip(event, title, lines) {
  const tip = $("tip");
  tip.replaceChildren(el("b", {}, title), ...lines.map((line) => el("div", {}, line)));
  tip.hidden = false;
  const box = event.currentTarget.getBoundingClientRect();
  const x = event.clientX || box.left + box.width / 2, y = event.clientY || box.top;
  tip.style.left = `${Math.max(6, Math.min(x + 12, innerWidth - tip.offsetWidth - 8))}px`;
  tip.style.top = `${Math.max(6, y - tip.offsetHeight - 10)}px`;
}
const hideTip = () => { $("tip").hidden = true; };
const tipEvents = (title, lines) => ({
  tabIndex: 0, onpointermove: (e) => showTip(e, title, lines), onpointerleave: hideTip, onfocus: (e) => showTip(e, title, lines), onblur: hideTip,
});

function dataTable(head, rows) {
  return el("details", { class: "data" }, el("summary", {}, "View as table"),
    el("table", {}, el("thead", {}, el("tr", {}, ...head.map((h) => el("th", { scope: "col" }, h)))),
      el("tbody", {}, ...rows.map((r) => el("tr", {}, ...r.map((c) => el("td", {}, String(c))))))));
}

function fillBar(value, max, cls = "") {
  const bar = el("div", { class: `fill ${cls}` });
  bar.style.width = `calc((100% - 46px) * ${max ? value / max : 0})`;
  return bar;
}

// rows: [name, value, label, tooltip lines]
function bars(target, rows, head, empty = "No data for this selection.") {
  if (!rows.length) return target.replaceChildren(el("p", { class: "muted" }, empty));
  const max = Math.max(...rows.map((r) => r[1]));
  target.replaceChildren(...rows.map(([name, value, label, lines]) => el("div", { class: "hbar", ...tipEvents(name, lines) },
    el("span", { class: "name" }, name), el("div", { class: "track" }, el("div", { class: "line" }, fillBar(value, max), el("span", { class: "val" }, label))))),
  dataTable(head, rows.map(([name, , label, , count]) => (count === undefined ? [name, label] : [name, label, count]))));
}

function sampleText(n) {
  return `From ${plural(n, "job")} with a complete description${n < MIN_SAMPLE ? ". Small sample, treat with care" : ""}.`;
}

const TREND_FIELDS = { track: "track", region: "region", level: "level", mode: "work_mode", type: "company_type" };
const DAY = 86400000;
const median = (sorted) => (sorted.length % 2 ? sorted[(sorted.length - 1) / 2] : (sorted[sorted.length / 2 - 1] + sorted[sorted.length / 2]) / 2);

// How much of the window we have really watched. Older jobs still count by the date the employer posted them.
function historyNote(days, words) {
  if (!insights.started) return "";
  const collected = Math.floor((now - Date.parse(insights.started)) / DAY);
  if (collected >= days) return "";
  const since = dateText(insights.started);
  return `Based on ${collected < 1 ? "less than a day" : plural(collected, "day")} of collected data. Older jobs count by the date the employer posted them, but jobs that closed before ${since} are missing. The ${words} are complete from ${dateText(new Date(Date.parse(insights.started) + days * DAY).toISOString())}.`;
}

function renderTrends() {
  const f = Object.fromEntries(Object.keys(TREND_FIELDS).map((name) => [name, $(`t-${name}`).value]));
  for (const name of Object.keys(TREND_FIELDS)) $(`t-${name}`).classList.toggle("on", f[name] !== "");
  const filtered = Object.values(f).some(Boolean);
  $("t-clear").hidden = !filtered;
  const [, days, words] = WINDOWS[trendWindow];
  $("windows").replaceChildren(...Object.entries(WINDOWS).map(([key, [label]], i) => el("button", { type: "button", "aria-pressed": String(key === trendWindow),
    onclick: () => { trendWindow = key; store.set("jr.window", key); renderTrends(); $("windows").children[i].focus(); } }, label)));

  const match = (j, skipLevel) => Object.entries(TREND_FIELDS).every(([name, key]) => !f[name] || (skipLevel && name === "level") || j[key] === f[name]);
  const all = [...jobs, ...closedJobs];
  const start = now - days * DAY;
  const inside = (j) => j.opened >= start;
  const picked = all.filter((j) => inside(j) && match(j));
  const openNow = jobs.filter((j) => match(j)).length;
  const full = picked.filter((j) => j.desc_complete);
  const stated = full.filter((j) => j.min_years !== undefined).sort((a, b) => a.min_years - b.min_years);
  const visa = Object.fromEntries(VISAS.map((v) => [v, full.filter((j) => j.visa === v).length]));
  // A change needs both periods watched from start to end.
  const comparable = insights.started && Date.parse(insights.started) <= now - 2 * days * DAY;
  const before = comparable ? all.filter((j) => j.opened >= now - 2 * days * DAY && !inside(j) && match(j)) : [];
  const fullBefore = before.filter((j) => j.desc_complete);

  const text = insights.overviews?.[trendWindow];
  $("insight-text").textContent = text || "No overview yet. One is written at the end of the next run that finds new jobs, once GEMINI_API_KEY is set.";
  $("insight-date").textContent = text ? `Last updated ${timeText(insights.generated_at)} by ${MODEL_LABEL[insights.model] || insights.model}. It covers all jobs in the last ${words}, whatever you filter here.` : "";

  const parts = [`${plural(picked.length, "job")} opened in the last ${words}.`, `${openNow.toLocaleString()} ${openNow === 1 ? "is" : "are"} open now.`];
  if (comparable) parts.push(`The ${words} before had ${before.length.toLocaleString()}.`);
  $("lead").textContent = parts.join(" ");
  $("t-history").textContent = historyNote(days, `last ${words}`);
  $("t-note").textContent = `Everything below is about the jobs that opened in this window. Skills, years, visa and relocation use the ${plural(full.length, "job")} with a complete description. Numbers updated ${timeText(generatedAt)}.`;
  $("t-note").hidden = !picked.length;
  $("questions").hidden = !picked.length;
  $("t-empty").hidden = picked.length > 0;
  if (!picked.length) {
    $("t-empty").replaceChildren(el("p", { class: "empty-title" }, `Nothing opened in the last ${words}${filtered ? " with these filters" : ""}`),
      el("p", {}, trendWindow === "yearly" ? "Try fewer filters." : "Try a longer window" + (filtered ? " or fewer filters." : ".")),
      el("div", { class: "buttons" }, filtered ? button("Clear filters", clearTrendFilters) : "", trendWindow === "yearly" ? "" : button("Show the last 365 days", () => { trendWindow = "yearly"; store.set("jr.window", trendWindow); renderTrends(); })));
    return renderHistory(f);
  }

  const change = (skill, share) => {
    if (!fullBefore.length) return "";
    const points = share - pct(fullBefore.filter((j) => j.skills.includes(skill)).length, fullBefore.length);
    return ` (${points > 0 ? "+" : ""}${points})`;
  };
  $("skills-sub").textContent = `The 20 most common. ${sampleText(full.length)} ${fullBefore.length ? `In brackets: change in percentage points against the ${words} before.` : comparable ? "" : `Changes appear once two full periods of ${words} have been collected.`}`;
  bars($("skills-chart"), countBy(full, (j) => j.skills).slice(0, 20).map(([name, n]) => [name, pct(n, full.length), `${pct(n, full.length)}%${change(name, pct(n, full.length))}`, [`${pct(n, full.length)}% of jobs`, `${n} of ${full.length}`], n]), ["Skill", "Share", "Jobs"]);

  renderGap(all.filter((j) => j.desc_complete && inside(j) && match(j, true)));
  renderPay(picked, f);

  const shares = (target, names, pick, group, head) => bars($(target), names.map(([value, label]) => [label, group.filter((j) => pick(j) === value).length]).filter(([, n]) => n)
    .map(([label, n]) => [label, pct(n, group.length), `${pct(n, group.length)}%`, [`${n.toLocaleString()} of ${plural(group.length, "job")}`], n]), [head, "Share", "Jobs"]);
  const known = picked.filter((j) => j.work_mode && j.work_mode !== "Unspecified");
  $("mode-sub").textContent = `${known.length.toLocaleString()} of ${plural(picked.length, "job")} say how the work is done.`;
  shares("mode-chart", MODES.map((m) => [m, m === "Unspecified" ? "Not stated" : m]), (j) => j.work_mode ?? "Unspecified", picked, "Work mode");
  shares("relocation-chart", [["Yes", "Offered"], ["Not stated", "Not stated"], ["No", "Ruled out"]], (j) => j.relocation ?? "Not stated", full, "Relocation help");

  const typed = picked.filter((j) => j.company_type);
  $("type-sub").textContent = `Known for ${typed.length.toLocaleString()} of ${plural(picked.length, "job")}. Startups are companies in the portfolio of an investor we follow.`;
  shares("type-chart", [...TYPES.map((t) => [t, t]), [undefined, "Not known"]], (j) => j.company_type, picked, "Company type");
  const investors = countBy(picked, (j) => j.investor_tags).slice(0, 10);
  $("investor-part").hidden = !investors.length;
  bars($("investor-chart"), investors.map(([name, n]) => [name, n, n.toLocaleString(), [plural(n, "job")]]), ["Investor", "Jobs opened"]);

  $("years-sub").textContent = `${stated.length.toLocaleString()} of ${plural(full.length, "job")} state a minimum. The rest are not in this chart.`;
  const buckets = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9].map((n) => [n === 1 ? "1 year" : `${n} years`, stated.filter((j) => j.min_years === n).length]);
  buckets.push(["10 or more", stated.filter((j) => j.min_years >= 10).length]);
  bars($("years-chart"), stated.length ? buckets.map(([name, n]) => [name, pct(n, stated.length), `${pct(n, stated.length)}%`, [`${n} of ${stated.length} jobs`], n]) : [], ["Minimum", "Share", "Jobs"]);

  $("visa-sub").textContent = sampleText(full.length);
  bars($("visa-chart"), full.length ? VISAS.map((v) => [{ Yes: "Offered", No: "Ruled out", "Not stated": "Not stated" }[v], pct(visa[v], full.length), `${pct(visa[v], full.length)}%`, [`${visa[v]} of ${full.length} jobs`], visa[v]]) : [], ["Visa support", "Share", "Jobs"]);

  const plain = (target, sub, pick, one, many) => {
    const counts = countBy(picked, pick);
    $(sub).textContent = `The top 12 of ${plural(counts.length, one, many)}, by jobs opened in this window that are still open.`;
    if (counts.length <= 12) $(sub).textContent = `${plural(counts.length, one, many)}, by jobs opened in this window that are still open.`;
    bars($(target), counts.slice(0, 12).map(([name, n]) => [name, n, n.toLocaleString(), [plural(n, "job")]]), ["Name", "Jobs"]);
  };
  plain("companies-chart", "companies-sub", (j) => j.company, "company", "companies");
  plain("cities-chart", "cities-sub", (j) => j.city, "city", "cities");
  renderHistory(f);
}

function clearTrendFilters() {
  for (const name of Object.keys(TREND_FIELDS)) $(`t-${name}`).value = "";
  renderTrends();
}

function renderPay(picked, f) {
  const paid = picked.filter((j) => j.salary_usd_annual_est);
  $("pay-sub").textContent = `${paid.length.toLocaleString()} of ${plural(picked.length, "job")} disclose pay we can compare. Amounts are rough US dollars a year, from the middle of each stated range, before tax and at one exchange rate.`;
  if (!paid.length) return $("pay-table").replaceChildren(el("p", { class: "muted" }, "None of these jobs disclose their pay."));
  const row = (name, group) => {
    const values = group.map((j) => j.salary_usd_annual_est).sort((a, b) => a - b);
    const small = values.length < 3;
    return el("tr", {}, el("th", { scope: "row" }, name), ...[small ? "" : usd(median(values)), small ? "" : usd(values.reduce((a, b) => a + b, 0) / values.length), values.length.toLocaleString()].map((c) => el("td", { class: "num" }, c)));
  };
  const part = (title, key, names, label = (x) => x) => {
    const rows = names.map((v) => [label(v), paid.filter((j) => j[key] === v)]).filter(([, group]) => group.length);
    return rows.length > 1 ? el("tbody", {}, el("tr", { class: "group" }, el("th", { colSpan: 4, scope: "rowgroup" }, title)), ...rows.map(([name, group]) => row(name, group))) : "";
  };
  $("pay-table").replaceChildren(el("table", { class: "pay-table" },
    el("thead", {}, el("tr", {}, el("td", {}), ...["Median", "Average", "Jobs (n)"].map((h) => el("th", { scope: "col", class: "num" }, h)))),
    el("tbody", {}, row("All of these jobs", paid)), part("By track", "track", TRACKS), part("By level", "level", LEVELS), part("By region", "region", REGIONS, (r) => REGION_LABEL[r])),
    el("p", { class: "muted small" }, "Median and average need at least 3 jobs."));
}

function renderGap(pool) {
  const entry = pool.filter((j) => j.level === "Entry" || j.level === "Mid"), senior = pool.filter((j) => j.level === "Senior");
  const target = $("gap-chart");
  $("learn-list").replaceChildren();
  $("gap-sub").textContent = `Compares ${plural(entry.length, "Entry or Mid job")} with ${plural(senior.length, "Senior job")}. The level filter does not apply here.`;
  if (entry.length < 5 || senior.length < 5) {
    $("learn").textContent = "There are not enough jobs here to compare. It takes at least 5 Entry or Mid jobs and 5 Senior jobs.";
    return target.replaceChildren();
  }
  const share = (list, skill) => pct(list.filter((j) => j.skills.includes(skill)).length, list.length);
  const rows = countBy([...entry, ...senior], (j) => j.skills).map(([skill]) => ({ skill, e: share(entry, skill), s: share(senior, skill) }));
  const next = rows.filter((r) => r.s >= 10 && r.s - r.e >= 5).sort((a, b) => b.s - b.e - (a.s - a.e)).slice(0, 5);
  $("learn").textContent = next.length ? "Senior jobs ask for these much more often than Entry and Mid jobs:" : "No skill grows by 5 points or more from Entry and Mid to Senior.";
  $("learn-list").replaceChildren(...next.map((r) => el("li", {}, el("b", {}, r.skill), ` ${r.e}% to ${r.s}%`)));
  if (Math.min(entry.length, senior.length) < MIN_SAMPLE) $("gap-sub").textContent += " Small sample, treat with care.";
  if (!$("t-track").value) $("gap-sub").textContent += " Pick a track above for advice that fits one kind of job.";
  const top = rows.sort((a, b) => Math.max(b.e, b.s) - Math.max(a.e, a.s)).slice(0, 15);
  const max = Math.max(...top.map((r) => Math.max(r.e, r.s)));
  target.replaceChildren(
    el("div", { class: "legend" }, el("span", {}, el("i"), "Entry and Mid"), el("span", {}, el("i", { class: "s2" }), "Senior")),
    ...top.map((r) => el("div", { class: "hbar pair", ...tipEvents(r.skill, [`${r.e}% Entry and Mid`, `${r.s}% Senior`]) }, el("span", { class: "name" }, r.skill),
      el("div", { class: "track" }, el("div", { class: "line" }, fillBar(r.e, max), el("span", { class: "val" }, `${r.e}%`)), el("div", { class: "line" }, fillBar(r.s, max, "s2"), el("span", { class: "val" }, `${r.s}%`))))),
    dataTable(["Skill", "Entry and Mid", "Senior", "Difference"], top.map((r) => [r.skill, `${r.e}%`, `${r.s}%`, `${r.s - r.e > 0 ? "+" : ""}${r.s - r.e}`])));
}

function renderHistory(f) {
  const target = $("history");
  const skill = $("t-skill").value;
  const ready = snapshots.length >= MIN_HISTORY_DAYS;
  $("skill-pick").hidden = !ready;
  if (!ready) {
    const runs = insights.runs || [];
    $("history-sub").textContent = `Daily counts by skill start after ${MIN_HISTORY_DAYS} days. ${snapshots.length} collected so far.${runs.length > 1 ? " Until then, this is the number of open jobs at each run. It covers all jobs, whatever you filter." : ""}`;
    return target.replaceChildren(runs.length > 1 ? lineChart(runs.map((r) => ({ day: r.at, y: r.open, lines: [timeText(r.at), `${r.open.toLocaleString()} open jobs`, `${r.added_24h.toLocaleString()} opened in 24 hours`] })), (v) => v.toLocaleString()) : "");
  }
  $("history-sub").textContent = `${snapshots.length} daily counts. ${f.mode || f.type ? "The work mode and company type filters do not apply here. " : ""}The time window does not apply either.`;
  const points = snapshots.map(({ day, cells }) => {
    let n = 0, d = 0, hit = 0;
    for (const [key, cell] of Object.entries(cells)) {
      const [track, region, level] = key.split("|");
      if ((f.track && track !== f.track) || (f.region && region !== f.region) || (f.level && level !== f.level)) continue;
      n += cell.n; d += cell.d; hit += cell.skills[skill] || 0;
    }
    return { day, n, d, share: d ? (100 * hit) / d : null };
  });
  target.replaceChildren(
    el("h3", {}, "Open jobs"), lineChart(points.map((p) => ({ day: p.day, y: p.n, lines: [`${p.n.toLocaleString()} open jobs`] })), (v) => v.toLocaleString()),
    el("h3", {}, `Share of jobs asking for ${skill}`), lineChart(points.filter((p) => p.share !== null).map((p) => ({ day: p.day, y: p.share, lines: [`${p.share.toFixed(1)}%`, `from ${p.d} jobs`] })), (v) => `${v}%`),
    dataTable(["Day", "Open jobs", `${skill} share`, "Sample"], points.map((p) => [p.day, p.n, p.share === null ? "–" : `${p.share.toFixed(1)}%`, p.d])));
}

function lineChart(points, format) {
  if (points.length < 2) return el("p", { class: "muted" }, "No data for this selection.");
  const W = wide.matches ? 660 : Math.max(280, innerWidth - 32), H = 220, // drawn near its real size, so the text stays readable
     L = 52, R = 60, T = 12, B = 26, NS = "http://www.w3.org/2000/svg";
  const s = (tag, attrs, text) => { const n = document.createElementNS(NS, tag); for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v); if (text) n.textContent = text; return n; };
  const top = Math.max(...points.map((p) => p.y), 1);
  const raw = top / 4, power = 10 ** Math.floor(Math.log10(raw)), step = Math.max(1, [1, 2, 5, 10].find((m) => m * power >= raw) * power);
  const max = Math.ceil(top / step) * step;
  const times = points.map((p) => Date.parse(p.day)), t0 = times[0], t1 = times.at(-1);
  const x = (i) => L + ((times[i] - t0) / (t1 - t0 || 1)) * (W - L - R), y = (v) => T + (1 - v / max) * (H - T - B);
  const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `Line chart from ${points[0].day} to ${points.at(-1).day}` });
  for (let v = 0; v <= max; v += step) svg.append(s("line", { x1: L, x2: W - R, y1: y(v), y2: y(v), class: "grid-line" }), s("text", { x: L - 8, y: y(v) + 4, "text-anchor": "end" }, format(v)));
  svg.append(s("text", { x: L, y: H - 6 }, dateText(points[0].day)), s("text", { x: W - R, y: H - 6, "text-anchor": "end" }, dateText(points.at(-1).day)));
  svg.append(s("polyline", { class: "series", points: points.map((p, i) => `${x(i)},${y(p.y)}`).join(" ") }));
  const cross = s("line", { class: "cross", y1: T, y2: H - B, visibility: "hidden" });
  const dot = s("circle", { class: "dot", r: 5, cx: x(points.length - 1), cy: y(points.at(-1).y) });
  svg.append(cross, dot, s("text", { x: W - R + 10, y: y(points.at(-1).y) + 4 }, format(Math.round(points.at(-1).y))));
  svg.addEventListener("pointermove", (e) => {
    const box = svg.getBoundingClientRect(), at = ((e.clientX - box.left) / box.width) * W;
    let i = 0;
    points.forEach((_, k) => { if (Math.abs(x(k) - at) < Math.abs(x(i) - at)) i = k; });
    cross.setAttribute("x1", x(i)); cross.setAttribute("x2", x(i)); cross.setAttribute("visibility", "visible");
    dot.setAttribute("cx", x(i)); dot.setAttribute("cy", y(points[i].y));
    showTip(e, dateText(points[i].day), points[i].lines);
  });
  svg.addEventListener("pointerleave", () => { hideTip(); cross.setAttribute("visibility", "hidden"); dot.setAttribute("cx", x(points.length - 1)); dot.setAttribute("cy", y(points.at(-1).y)); });
  return svg;
}

function setupTrends() {
  fillSelect($("t-track"), TRACKS.map((t) => [t]), "Any track");
  fillSelect($("t-region"), REGIONS.map((r) => [r, REGION_LABEL[r]]), "Everywhere");
  fillSelect($("t-level"), LEVELS.map((l) => [l]), "Any level");
  fillSelect($("t-mode"), MODES.map((m) => [m, MODE_LABEL[m]]), "Any work mode");
  fillSelect($("t-type"), TYPES.map((t) => [t]), "Any company type");
  fillSelect($("t-skill"), countBy(jobs, (j) => j.skills).map(([k]) => [k]));
  for (const id of [...Object.keys(TREND_FIELDS), "skill"]) $(`t-${id}`).addEventListener("change", renderTrends);
  $("t-clear").addEventListener("click", () => { clearTrendFilters(); $("t-track").focus(); });
  renderTrends();
}

// ---------------------------------------------------------------- footer, theme and tabs

function renderHealth(health, generated) {
  $("updated").textContent = `Updated ${timeText(generated)}`;
  const sources = Object.values(health.sources || {}).sort((a, b) => (a.status === "ok") - (b.status === "ok") || a.name.localeCompare(b.name));
  const features = Object.entries(health.features || {});
  const count = (status) => sources.filter((s) => s.status === status).length;
  const problems = [count("failed") && `${count("failed")} failed`, count("deferred") && `${count("deferred")} waiting`].filter(Boolean).join(", ");
  const broken = features.filter(([, f]) => f.status === "failed").length;
  $("health-button").textContent = `${count("ok")} of ${sources.length} company feeds ok${problems ? `, ${problems}` : ""}${broken ? `, ${plural(broken, "feature")} failed` : ""}`;
  $("health-summary").textContent = "Waiting means the source blocked or paused this run. Its last known jobs stay in the list and it is tried again on a later run. Skipped means the feature is not set up or was turned off.";
  const symbol = { ok: "✓ ok", failed: "✕ failed", deferred: "… waiting", skipped: "– skipped" };
  const label = { database: "Database", jsearch: "JSearch", telegram: "Telegram alerts", enrichment: "Reading postings, Gemini 3.5 Flash Lite", gemini: "Market overview, Gemini Helium" };
  const table = (head, rows) => el("div", { class: "scroll" }, el("table", {}, el("thead", {}, el("tr", {}, ...head.map((h) => el("th", { scope: "col" }, h)))),
    el("tbody", {}, ...rows.map((r) => el("tr", { class: `is-${r[1]}` }, ...r.map((c, i) => el("td", { class: i === 1 ? "status" : "" }, i === 1 ? symbol[c] || c : c instanceof Node ? c : String(c ?? ""))))))));
  const note = (key, f) => (key === "jsearch" && f.used_today !== undefined
    ? [f.note, `${f.used_today} requests today, ${f.used_31_days} in 31 days`, f.empty_searches?.length ? `No results: ${f.empty_searches.join(", ")}` : ""].filter(Boolean).join(". ") : [f.note, f.use].filter(Boolean).join(". "));
  $("health").replaceChildren(
    el("h3", {}, "Features"), table(["Name", "Status", "Note"], features.map(([key, f]) => [label[key] || key, f.status, note(key, f)])),
    el("h3", {}, "VC job boards"), el("p", { class: "muted" }, "Skipped boards forbid automated reading. We read their companies' own job feeds instead. Open a board to check it by hand."),
    table(["Board", "Status", "Note"], (health.boards || []).map((b) => [link(b.url, b.name) || b.name, b.status, b.note])),
    el("h3", {}, "Company feeds"), table(["Company", "Status", "Source", "Open jobs", "Last success", "Note"], sources.map((s) => [s.name, s.status, SOURCE_LABEL[s.source] || s.source, s.open_jobs, s.last_success ? timeText(s.last_success) : "never", s.note])));
}

function setupPage() {
  const dark = () => (document.documentElement.dataset.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light")) === "dark";
  const name = () => { $("theme").replaceChildren(dark() ? "Light" : "Dark", el("span", { class: "on-wide" }, " theme")); $("theme").ariaLabel = dark() ? "Light theme" : "Dark theme"; };
  $("theme").addEventListener("click", () => { document.documentElement.dataset.theme = dark() ? "light" : "dark"; store.set("jr.theme", document.documentElement.dataset.theme); name(); });
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", name);
  name();
  for (const what of ["health", "data"]) $(`${what}-button`).addEventListener("click", () => { $("data-message").textContent = ""; $(`${what}-dialog`).showModal(); });
  for (const b of document.querySelectorAll("[data-close]")) b.addEventListener("click", () => b.closest("dialog").close());
  for (const d of document.querySelectorAll("dialog")) d.addEventListener("click", (e) => { if (e.target === d) d.close(); });
  for (const tab of ["jobs", "trends"]) {
    $(`tab-${tab}`).addEventListener("click", () => goTo(tab));
    $(`tab-${tab}`).addEventListener("keydown", (e) => {
      if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
      const other = tab === "jobs" ? "trends" : "jobs";
      goTo(other);
      $(`tab-${other}`).focus();
    });
  }
}

function goTo(tab) {
  const hash = tab === "trends" ? "#trends" : wide.matches && current ? `#jobs/${encodeURIComponent(current.id)}` : "#jobs";
  window.history.replaceState(null, "", hash);
  route();
}

// #jobs, #jobs/<job id> or #trends
function route() {
  const [tab, id] = location.hash.slice(1).split("/");
  const trends = tab === "trends";
  for (const [name, on] of [["jobs", !trends], ["trends", trends]]) {
    $(name).hidden = !on;
    $(`tab-${name}`).setAttribute("aria-selected", String(on));
    $(`tab-${name}`).tabIndex = on ? 0 : -1;
  }
  document.body.classList.toggle("on-jobs", !trends);
  let job;
  try { job = byId.get(decodeURIComponent(id || "")); } catch { /* broken link: show the list */ }
  if (trends || !job) {
    pushed = false;
    setReading(false);
    if (!trends && wide.matches && !current) showJob(sortedJobs()[0] ?? null);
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

async function start() {
  let data;
  const synced = syncMarks();
  try { data = await getJson("jobs"); } catch {
    $("load-state").replaceChildren(el("p", { class: "empty-title" }, "The jobs could not be loaded"),
      el("p", {}, "Check your connection first. If it is fine, see whether the last run in GitHub Actions finished."),
      button("Try again", () => { $("load-state").replaceChildren(el("p", {}, "Loading jobs…")); start(); }));
    return;
  }
  const [past, health, overview, gone] = await Promise.all([getJson("history", []), getJson("health", {}), getJson("insights", {}), getJson("closed", []), synced]);
  snapshots = past;
  insights = overview;
  generatedAt = data.generated_at;
  now = Date.parse(generatedAt);
  scoreMax = data.score_max || {};
  maxAge = data.max_age_days ?? maxAge;
  const whole = (j) => ({ ...j, countries: j.countries || [], skills: j.skills || [], investor_tags: j.investor_tags || [], work_mode: j.work_mode || "Unspecified", opened: Date.parse(j.opened_at || j.first_seen) });
  closedJobs = gone.map(whole);
  jobs = data.jobs.map(whole).map((j) => ({ ...j, text: [j.title, j.company, j.city, ...j.countries, ...j.skills, j.track, ...j.investor_tags].join(" ").toLowerCase() }));
  byId = new Map(jobs.map((j) => [j.id, j]));
  setupJobs();
  renderJobs();
  setupTrends();
  renderHealth(health, data.generated_at);
  $("load-state").hidden = true;
  $("foot").hidden = false;
  addEventListener("hashchange", route);
  addEventListener("popstate", route);
  addEventListener("online", syncMarks);
  document.addEventListener("visibilitychange", () => { if (account !== false && !document.hidden) syncMarks(); }); // marks made on another device
  route();
}

setupPage();
start();
