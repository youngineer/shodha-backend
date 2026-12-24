// Job text comes from other companies, so it is only ever inserted with textContent, never as HTML.
const $ = (id) => document.getElementById(id);
const LEVELS = ["Intern", "Entry", "Mid", "Senior", "Staff+", "Manager"];
const TRACKS = ["FPGA/RTL", "Software", "ASIC/Verification", "Embedded/Firmware", "Other Relevant"];
const REGIONS = ["APAC", "Other", "India"];
const VISAS = ["Yes", "Not stated", "No"];
const REGION_LABEL = { APAC: "APAC outside India", Other: "Rest of world", India: "India" };
const PAGE = 100;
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

const yearsText = (j) => (j.min_years === undefined ? "Not stated" : j.min_years === 0 ? "0" : `${j.min_years}+`);
const placeText = (j) => [j.city, j.country].filter((p, i, a) => p && a.indexOf(p) === i).join(", ") || (j.region === "APAC" ? "APAC" : "Not stated");
const dateText = (iso) => (iso ? new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "");

// ---------------------------------------------------------------- state

let jobs = [];
let history = [];
let marks = store.get("jr.marks", {});
let shown = PAGE;
let sort = { key: "score", dir: -1 };
const openRows = new Set();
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

const COLUMNS = [
  ["score", "Score", (j) => j.score],
  ["title", "Title", (j) => j.title.toLowerCase()],
  ["company", "Company", (j) => j.company.toLowerCase()],
  ["location", "Location", (j) => placeText(j).toLowerCase()],
  ["track", "Track", (j) => TRACKS.indexOf(j.track)],
  ["level", "Level", (j) => LEVELS.indexOf(j.level)],
  ["years", "Years", (j) => j.min_years],
  ["visa", "Visa", (j) => VISAS.indexOf(j.visa)],
  ["first_seen", "First seen", (j) => j.first_seen],
];

// ---------------------------------------------------------------- jobs tab

const FILTERS = ["region", "country", "track", "level", "years", "visa", "skill", "source", "mark"];

function filteredJobs() {
  const f = Object.fromEntries(FILTERS.map((name) => [name, $(`f-${name}`).value]));
  const words = $("q").value.toLowerCase().split(/\s+/).filter(Boolean);
  const all = $("show-all").checked;
  const onlyNew = $("f-new").checked;
  const list = jobs.filter((j) => {
    const mark = marks[j.id];
    if (f.mark === "" ? mark === "hidden" : f.mark === "unmarked" ? mark : mark !== f.mark) return false;
    if (!all && !j.for_me && !["saved", "applied", "hidden"].includes(f.mark)) return false;
    if (onlyNew && !isNew(j)) return false;
    if (f.region && j.region !== f.region) return false;
    if (f.country && !j.countries.includes(f.country)) return false;
    if (f.track && j.track !== f.track) return false;
    if (f.level && j.level !== f.level) return false;
    if (f.years === "unknown" ? j.min_years !== undefined : f.years !== "" && !(j.min_years <= Number(f.years))) return false;
    if (f.visa && j.visa !== f.visa) return false;
    if (f.skill && !j.skills.includes(f.skill)) return false;
    if (f.source && !j.sources.includes(f.source)) return false;
    return words.every((w) => j.text.includes(w));
  });
  const value = COLUMNS.find((c) => c[0] === sort.key)[2];
  return list.sort((a, b) => {
    const x = value(a), y = value(b);
    if (x === undefined || y === undefined) return (x === undefined) - (y === undefined) || b.score - a.score; // unknown years last
    return (x < y ? -1 : x > y ? 1 : 0) * sort.dir || b.score - a.score || (a.first_seen < b.first_seen ? 1 : -1);
  });
}

function setMark(job, mark) {
  if (marks[job.id] === mark) delete marks[job.id]; else marks[job.id] = mark;
  if (!store.set("jr.marks", marks)) alert("Your browser blocked local storage, so this mark will be lost when you close the page.");
  renderJobs();
}

function rowFor(job) {
  const open = openRows.has(job.id);
  const tags = [
    isNew(job) && el("span", { class: "tag new" }, "New"),
    marks[job.id] && el("span", { class: "tag mark" }, marks[job.id][0].toUpperCase() + marks[job.id].slice(1)),
    job.stale && el("span", { class: "tag stale" }, "Not seen recently"),
    job.for_me && job.min_years === undefined && el("span", { class: "tag" }, "Years not stated"),
  ].filter(Boolean);
  const more = job.countries.length > 1 ? ` +${job.countries.length - 1} more` : "";
  return el("tr", { class: `job${open ? " open" : ""}` },
    el("td", { class: "num score" }, String(job.score)),
    el("td", { class: "job-title" }, el("button", { type: "button", class: "title", "aria-expanded": String(open), onclick: () => toggleRow(job) }, job.title), tags.length ? el("div", {}, ...tags) : ""),
    el("td", {}, job.company),
    el("td", {}, placeText(job) + more),
    el("td", { class: "nowrap" }, job.track),
    el("td", { "data-label": "Level", title: { years: "Based on the years required", assumed: "Not stated, assumed Mid", description: "Based on the description" }[job.level_basis] || "" }, job.level + (job.level_basis === "assumed" ? "?" : "")),
    el("td", { class: "num nowrap", "data-label": "Years" }, yearsText(job)),
    el("td", { class: `nowrap ${{ Yes: "yes", No: "no" }[job.visa] || ""}`, "data-label": "Visa" }, job.visa),
    el("td", { class: "nowrap", "data-label": "First seen" }, dateText(job.first_seen)));
}

async function loadDetail(job) {
  const group = job.id.split(":")[0];
  if (!detailCache.has(group)) {
    detailCache.set(group, fetch(`data/details/${encodeURIComponent(group)}.json`).then((r) => { if (!r.ok) throw new Error(r.status); return r.json(); }));
  }
  try { return (await detailCache.get(group))[job.id] || {}; } catch { detailCache.delete(group); return { failed: true }; }
}

function detailRow(job) {
  const cell = el("td", { colSpan: COLUMNS.length }, "Loading…");
  loadDetail(job).then((d) => {
    const facts = el("dl");
    const fact = (name, value) => value && facts.append(el("dt", {}, name), el("dd", {}, value));
    fact("Skills", job.skills.join(", "));
    fact("Locations", (d.locations || []).join("; "));
    const byDegree = Object.entries(job.years_by_degree || {}).map(([k, v]) => `${k}: ${v}+`).join(", ");
    fact("Years", d.years_evidence && `“${d.years_evidence}”${byDegree ? ` (${byDegree})` : ""}`);
    fact("Visa", d.visa_evidence && `“${d.visa_evidence}”`);
    fact("Contact", d.contact_email && el("a", { href: `mailto:${encodeURIComponent(d.contact_email).replace("%40", "@")}` }, d.contact_email));
    fact("Posted", dateText(job.posted_at));
    fact("Source", job.sources.join(", "));
    const where = job.city || job.country || "";
    const linkedin = (kind, words) => `https://www.linkedin.com/search/results/${kind}/?keywords=${encodeURIComponent(words)}`;
    const markButton = (mark, label) => el("button", { type: "button", "aria-pressed": String(marks[job.id] === mark), onclick: () => setMark(job, mark) }, label);
    const text = d.failed ? "The details could not be loaded. Check your connection and open the row again."
      : d.excerpt || "The full description has not been fetched yet. Open the posting to read it.";
    cell.replaceChildren(el("p", { class: "excerpt" }, text), facts,
      el("div", { class: "actions" }, link(job.url, "Apply on employer site", "primary") || "",
        link(linkedin("people", `${job.company} technical recruiter ${where}`.trim()), "Find recruiters on LinkedIn"),
        link(linkedin("companies", job.company), "Company on LinkedIn"),
        markButton("saved", "Saved"), markButton("applied", "Applied"), markButton("hidden", "Hidden")));
    if (!job.sources.some((s) => s !== "jsearch")) cell.querySelector(".primary")?.replaceChildren("Apply");
  });
  return el("tr", { class: "detail" }, cell);
}

function toggleRow(job) {
  if (!openRows.delete(job.id)) openRows.add(job.id);
  renderJobs();
}

function renderJobs() {
  const focused = document.activeElement?.closest?.("tr.job")?.dataset.id;
  const list = filteredJobs();
  const active = FILTERS.filter((n) => $(`f-${n}`).value).length;
  $("filter-count").textContent = active ? `(${active} active)` : "";
  $("count").textContent = `${list.length.toLocaleString()} ${list.length === 1 ? "job" : "jobs"}${$("show-all").checked ? "" : " that fit you"}`;
  $("head").replaceChildren(...COLUMNS.map(([key, label]) => el("th", { scope: "col", "aria-sort": sort.key === key ? (sort.dir > 0 ? "ascending" : "descending") : "none" },
    el("button", { type: "button", onclick: () => { sort = { key, dir: sort.key === key ? -sort.dir : ["score", "first_seen"].includes(key) ? -1 : 1 }; renderJobs(); } },
      label + (sort.key === key ? (sort.dir > 0 ? " ▲" : " ▼") : "")))));
  $("sort-select").value = sort.key;
  const rows = [];
  for (const job of list.slice(0, shown)) {
    const row = rowFor(job);
    row.dataset.id = job.id;
    rows.push(row);
    if (openRows.has(job.id)) rows.push(detailRow(job));
  }
  if (!rows.length) {
    rows.push(el("tr", {}, el("td", { colSpan: COLUMNS.length, class: "empty" },
      $("show-all").checked ? "No jobs match these filters." : "No jobs match. Clear a filter or turn on “Show all jobs”.")));
  }
  $("rows").replaceChildren(...rows);
  $("more").hidden = list.length <= shown;
  if (focused) [...$("rows").children].find((r) => r.dataset.id === focused)?.querySelector(".title")?.focus({ preventScroll: true });
}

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
  const head = ["Score", "Title", "Company", "City", "Country", "Region", "Track", "Level", "Min years", "Visa", "Skills", "Source", "First seen", "Posted", "My mark", "Link"];
  const lines = filteredJobs().map((j) => [j.score, j.title, j.company, j.city, j.country, REGION_LABEL[j.region], j.track, j.level, j.min_years, j.visa,
    j.skills.join("; "), j.sources.join("; "), j.first_seen, j.posted_at, marks[j.id], j.url].map(cell).join(","));
  download("job-radar.csv", "\ufeff" + [head.map(cell).join(","), ...lines].join("\r\n"), "text/csv");
}

async function importMarks(file) {
  try {
    const data = JSON.parse(await file.text());
    const entries = Object.entries(data.marks ?? {}).filter(([, v]) => ["saved", "applied", "hidden"].includes(v));
    if (!entries.length) throw new Error("empty");
    marks = { ...marks, ...Object.fromEntries(entries) };
    store.set("jr.marks", marks);
    renderJobs();
    alert(`Imported ${entries.length} marks.`);
  } catch { alert("That file has no Job Radar marks in it. Choose a file made with “Export marks”."); }
}

function setupJobs() {
  const values = (pick) => countBy(jobs, pick).map(([k, n]) => [k, `${k} (${n})`]);
  fillSelect($("f-region"), REGIONS.map((r) => [r, REGION_LABEL[r]]), "All regions");
  fillSelect($("f-country"), values((j) => j.countries).sort((a, b) => a[0].localeCompare(b[0])), "All countries");
  fillSelect($("f-track"), TRACKS.map((t) => [t]), "All tracks");
  fillSelect($("f-level"), LEVELS.map((l) => [l]), "All levels");
  fillSelect($("f-years"), [...[0, 1, 2, 3, 5, 8].map((n) => [String(n), `Up to ${n}`]), ["unknown", "Not stated"]], "Any");
  fillSelect($("f-visa"), VISAS.map((v) => [v]), "Any");
  fillSelect($("f-skill"), values((j) => j.skills), "Any skill");
  fillSelect($("f-source"), values((j) => j.sources), "All sources");
  fillSelect($("sort-select"), COLUMNS.map(([k, label]) => [k, label]));
  $("new-count").textContent = lastVisit ? `(${jobs.filter((j) => j.for_me && isNew(j)).length})` : "";
  const refresh = () => { shown = PAGE; renderJobs(); };
  for (const name of FILTERS) $(`f-${name}`).addEventListener("change", refresh);
  $("show-all").addEventListener("change", refresh);
  $("f-new").addEventListener("change", refresh);
  $("sort-select").addEventListener("change", (e) => { sort = { key: e.target.value, dir: ["score", "first_seen"].includes(e.target.value) ? -1 : 1 }; refresh(); });
  let timer;
  $("q").addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(refresh, 120); });
  $("clear").addEventListener("click", () => { FILTERS.forEach((n) => { $(`f-${n}`).value = ""; }); $("q").value = ""; $("f-new").checked = false; refresh(); });
  $("more").addEventListener("click", () => { shown += PAGE; renderJobs(); });
  $("csv").addEventListener("click", exportCsv);
  $("marks-export").addEventListener("click", () => download("job-radar-marks.json", JSON.stringify({ exported_at: new Date().toISOString(), marks }, null, 1), "application/json"));
  $("marks-import").addEventListener("click", () => $("marks-file").click());
  $("marks-file").addEventListener("change", (e) => { if (e.target.files[0]) importMarks(e.target.files[0]); e.target.value = ""; });
  if (matchMedia("(min-width: 761px)").matches) $("filters").open = true;
  renderJobs();
}

// ---------------------------------------------------------------- trends tab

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
  return `From ${n.toLocaleString()} ${n === 1 ? "job" : "jobs"} with a complete description${n < MIN_SAMPLE ? ". Small sample, treat with care" : ""}.`;
}

function renderTrends() {
  const f = { track: $("t-track").value, region: $("t-region").value, level: $("t-level").value };
  const live = jobs.filter((j) => !j.stale);
  const match = (j, skipLevel) => (!f.track || j.track === f.track) && (!f.region || j.region === f.region) && (skipLevel || !f.level || j.level === f.level);
  const picked = live.filter((j) => match(j));
  const full = picked.filter((j) => j.desc_complete);
  const stated = full.filter((j) => j.min_years !== undefined).sort((a, b) => a.min_years - b.min_years);
  const visa = Object.fromEntries(VISAS.map((v) => [v, full.filter((j) => j.visa === v).length]));

  $("t-note").textContent = "Open jobs only. Skills, years and visa figures count only jobs with a complete description.";
  const tile = (label, value) => el("div", { class: "tile" }, el("div", { class: "label" }, label), el("div", { class: "value" }, value));
  $("tiles").replaceChildren(
    tile("Open jobs", picked.length.toLocaleString()),
    tile("With full description", full.length.toLocaleString()),
    tile("Median years required", stated.length ? String(stated[Math.floor(stated.length / 2)].min_years) : "–"),
    tile("Offer visa support", full.length ? `${pct(visa.Yes, full.length)}%` : "–"),
    tile("Rule out visa support", full.length ? `${pct(visa.No, full.length)}%` : "–"));

  $("skills-sub").textContent = sampleText(full.length);
  bars($("skills-chart"), countBy(full, (j) => j.skills).slice(0, 20).map(([name, n]) => [name, pct(n, full.length), `${pct(n, full.length)}%`, [`${pct(n, full.length)}% of jobs`, `${n} of ${full.length}`], n]), ["Skill", "Share", "Jobs"]);

  renderGap(live.filter((j) => j.desc_complete && match(j, true)));

  $("years-sub").textContent = `${stated.length.toLocaleString()} of ${full.length.toLocaleString()} jobs state a minimum. The rest are not shown.`;
  const buckets = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9].map((n) => [n === 1 ? "1 year" : `${n} years`, stated.filter((j) => j.min_years === n).length]);
  buckets.push(["10 or more", stated.filter((j) => j.min_years >= 10).length]);
  bars($("years-chart"), stated.length ? buckets.map(([name, n]) => [name, pct(n, stated.length), `${pct(n, stated.length)}%`, [`${n} of ${stated.length} jobs`], n]) : [], ["Minimum", "Share", "Jobs"]);

  $("visa-sub").textContent = sampleText(full.length);
  bars($("visa-chart"), full.length ? VISAS.map((v) => [{ Yes: "Offered", No: "Ruled out", "Not stated": "Not stated" }[v], pct(visa[v], full.length), `${pct(visa[v], full.length)}%`, [`${visa[v]} of ${full.length} jobs`], visa[v]]) : [], ["Visa support", "Share", "Jobs"]);

  const plain = (target, sub, pick, label) => {
    const counts = countBy(picked, pick);
    $(sub).textContent = `${counts.length.toLocaleString()} ${label} among ${picked.length.toLocaleString()} open jobs.`;
    bars($(target), counts.slice(0, 12).map(([name, n]) => [name, n, n.toLocaleString(), [`${n} open jobs`]]), ["Name", "Open jobs"]);
  };
  plain("companies-chart", "companies-sub", (j) => j.company, "companies");
  plain("cities-chart", "cities-sub", (j) => j.city, "cities");
  renderHistory(f);
}

function renderGap(pool) {
  const entry = pool.filter((j) => j.level === "Entry"), senior = pool.filter((j) => j.level === "Senior");
  $("gap-sub").textContent = `Entry: ${entry.length} jobs. Senior: ${senior.length} jobs. Uses the track and region filters, not the level filter.`;
  const target = $("gap-chart");
  if (entry.length < 5 || senior.length < 5) {
    $("learn").textContent = "";
    return target.replaceChildren(el("p", { class: "muted" }, "Not enough jobs to compare. At least 5 of each level are needed."));
  }
  const share = (list, skill) => pct(list.filter((j) => j.skills.includes(skill)).length, list.length);
  const rows = countBy([...entry, ...senior], (j) => j.skills).map(([skill]) => ({ skill, e: share(entry, skill), s: share(senior, skill) }));
  const next = rows.filter((r) => r.s >= 10 && r.s - r.e >= 5).sort((a, b) => b.s - b.e - (a.s - a.e)).slice(0, 5);
  const small = Math.min(entry.length, senior.length) < MIN_SAMPLE ? " Small sample, treat with care." : "";
  $("learn").textContent = next.length ? `Learn next: ${next.map((r) => r.skill).join(", ")}. These grow most from Entry to Senior.${small}` : `No skill grows by 5 points or more from Entry to Senior.${small}`;
  if (!$("t-track").value) $("learn").textContent += " Pick a track above for advice that fits one kind of job.";
  const top = rows.sort((a, b) => Math.max(b.e, b.s) - Math.max(a.e, a.s)).slice(0, 15);
  const max = Math.max(...top.map((r) => Math.max(r.e, r.s)));
  target.replaceChildren(
    el("div", { class: "legend" }, el("span", {}, el("i"), "Entry"), el("span", {}, el("i", { class: "s2" }), "Senior")),
    ...top.map((r) => el("div", { class: "hbar pair", ...tipEvents(r.skill, [`${r.e}% Entry`, `${r.s}% Senior`]) }, el("span", { class: "name" }, r.skill),
      el("div", { class: "track" }, el("div", { class: "line" }, fillBar(r.e, max), el("span", { class: "val" }, `${r.e}%`)), el("div", { class: "line" }, fillBar(r.s, max, "s2"), el("span", { class: "val" }, `${r.s}%`))))),
    dataTable(["Skill", "Entry", "Senior", "Difference"], top.map((r) => [r.skill, `${r.e}%`, `${r.s}%`, `${r.s - r.e > 0 ? "+" : ""}${r.s - r.e}`])));
}

function renderHistory(f) {
  const target = $("history");
  const skill = $("t-skill").value;
  if (history.length < MIN_HISTORY_DAYS) {
    return target.replaceChildren(el("p", {}, "Not enough history yet"), el("p", { class: "muted" }, `${history.length} of ${MIN_HISTORY_DAYS} days collected.`));
  }
  const points = history.map(({ day, cells }) => {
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
  const W = 900, H = 220, L = 52, R = 60, T = 12, B = 26, NS = "http://www.w3.org/2000/svg";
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
  fillSelect($("t-track"), TRACKS.map((t) => [t]), "All tracks");
  fillSelect($("t-region"), REGIONS.map((r) => [r, REGION_LABEL[r]]), "All regions");
  fillSelect($("t-level"), LEVELS.map((l) => [l]), "All levels");
  fillSelect($("t-skill"), countBy(jobs, (j) => j.skills).map(([k]) => [k]));
  for (const id of ["t-track", "t-region", "t-level", "t-skill"]) $(id).addEventListener("change", renderTrends);
  renderTrends();
}

// ---------------------------------------------------------------- footer and tabs

function renderHealth(health, generated) {
  $("updated").textContent = `Last updated ${new Date(generated).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}.`;
  const sources = Object.values(health.sources || {}).sort((a, b) => (a.status === "ok") - (b.status === "ok") || a.name.localeCompare(b.name));
  const features = Object.entries(health.features || {});
  const bad = sources.filter((s) => s.status !== "ok").length + features.filter(([, f]) => f.status === "failed").length;
  $("health-summary").textContent = `Source health: ${sources.length - sources.filter((s) => s.status !== "ok").length} of ${sources.length} company feeds ok${bad ? `, ${bad} need attention` : ""}`;
  const symbol = { ok: "✓ ok", failed: "✕ failed", deferred: "… waiting", skipped: "– skipped" };
  const label = { jsearch: "JSearch", telegram: "Telegram alerts", gemini: "Gemini weekly summary" };
  const row = (name, kind, f, jobsOpen, when) => el("tr", {}, el("td", {}, name), el("td", {}, kind), el("td", { class: `nowrap ${{ ok: "yes", failed: "no" }[f.status] || ""}` }, symbol[f.status] || f.status), el("td", {}, String(jobsOpen ?? "")), el("td", { class: "nowrap" }, when ? new Date(when).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : ""), el("td", {}, f.note || ""));
  const rows = features.map(([key, f]) => {
    const extra = key === "jsearch" && f.used_today !== undefined ? [f.note, `${f.used_today} requests today, ${f.used_31_days} in 31 days`, f.empty_searches?.length ? `No results: ${f.empty_searches.join(", ")}` : ""].filter(Boolean).join(". ") : f.note;
    return row(label[key] || key, "feature", { ...f, note: extra }, f.open_jobs);
  });
  rows.push(...sources.map((s) => row(s.name, s.source, s, s.open_jobs, s.last_success)));
  $("health").replaceChildren(el("table", {}, el("thead", {}, el("tr", {}, ...["Name", "Type", "Status", "Open jobs", "Last success", "Note"].map((h) => el("th", { scope: "col" }, h)))), el("tbody", {}, ...rows)));
}

function selectTab(name) {
  for (const tab of ["jobs", "trends"]) {
    $(tab).hidden = tab !== name;
    $(`tab-${tab}`).setAttribute("aria-selected", String(tab === name));
    $(`tab-${tab}`).tabIndex = tab === name ? 0 : -1;
  }
  window.history.replaceState(null, "", `#${name}`);
}

async function getJson(name, fallback) {
  try {
    const response = await fetch(`data/${name}.json`, { cache: "no-cache" });
    if (!response.ok) throw new Error(response.status);
    return await response.json();
  } catch (error) {
    if (fallback === undefined) throw error;
    return fallback;
  }
}

async function start() {
  for (const tab of ["jobs", "trends"]) {
    $(`tab-${tab}`).addEventListener("click", () => selectTab(tab));
    $(`tab-${tab}`).addEventListener("keydown", (e) => {
      if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
      const other = tab === "jobs" ? "trends" : "jobs";
      selectTab(other); $(`tab-${other}`).focus();
    });
  }
  const fromHash = () => selectTab(location.hash === "#trends" ? "trends" : "jobs");
  addEventListener("hashchange", fromHash);
  fromHash();
  let data;
  try { data = await getJson("jobs"); } catch {
    $("load-error").textContent = "The job data could not be loaded. Reload the page, or check that the last GitHub Actions run finished.";
    $("load-error").hidden = false;
    return;
  }
  const [past, health, insights] = await Promise.all([getJson("history", []), getJson("health", {}), getJson("insights", {})]);
  history = past;
  jobs = data.jobs.map((j) => ({ ...j, countries: j.countries || [], skills: j.skills || [], text: [j.title, j.company, j.city, ...(j.countries || []), ...(j.skills || []), j.track].join(" ").toLowerCase() }));
  setupJobs();
  setupTrends();
  renderHealth(health, data.generated_at);
  if (insights.text) {
    $("insight-text").textContent = insights.text;
    $("insight-date").textContent = `Written by Gemini from the numbers on this page, ${dateText(insights.generated_at)}.`;
    $("insight").hidden = false;
  }
}
start();
