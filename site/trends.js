// Market trends. Everything is counted here from the published jobs, so it can follow the filters.
import { $, LEVELS, MODES, MODE_LABEL, REGIONS, REGION_LABEL, TRACKS, TYPES, VISAS, button, countBy, dateText, el, fillSelect, hideTip, money, onCurrency, plural, showTip, store, timeText, tipEvents, wide } from "./lib.js";

const MODEL_LABEL = { "gemini-3.5-flash-lite": "Gemini 3.5 Flash Lite", "gemini-helium": "Gemini Helium" };
// key: [button, button on a phone, days, words in a sentence]
const WINDOWS = {
  daily: ["Daily", "24 h", 1, "24 hours"], weekly: ["Weekly", "7 d", 7, "7 days"], biweekly: ["Bi-weekly", "14 d", 14, "14 days"],
  monthly: ["Monthly", "30 d", 30, "30 days"], quarterly: ["Quarterly", "90 d", 90, "90 days"], yearly: ["Yearly", "1 y", 365, "365 days"],
};
const DAY = 86400000;
const MIN_HISTORY_DAYS = 14;
const MIN_SAMPLE = 20; // jobs on each side before shares are compared
const MIN_POINTS = 5; // percentage points
const MIN_EMPLOYERS = 3; // one employer posting the same text many times is not a trend
const MIN_PAID = 3; // jobs behind a median
const FIRM_PAID = 10; // jobs behind the country named in the summary, so one generous employer does not decide it
const UNPAID_SHOWN = 4; // countries without enough pay figures, per region
const PARTS = ["rising", "home-track", "levels", "worth", "shifted", "more"]; // drawn in this order
const FIELDS = { track: "track", region: "region", level: "level", mode: "work_mode", type: "company_type" };
const HOME_TRACK = "FPGA/RTL";

let jobs = [];
let closedJobs = []; // fewer fields: no company, no place
let snapshots = [];
let insights = {};
let now = 0; // the time of the data, so the windows match what was collected
let allCountries = false;
let trendWindow = store.get("jr.window", "weekly");
if (!Object.hasOwn(WINDOWS, trendWindow)) trendWindow = "weekly";

const pct = (part, whole) => (whole ? Math.round((100 * part) / whole) : 0);
const signed = (n) => `${n > 0 ? "+" : ""}${n.toLocaleString()}`;
const opened = (days) => { const from = now - days * DAY; return (j) => j.opened >= from; };
const full = (list) => list.filter((j) => j.desc_complete);
const listing = (words) => (words.length < 2 ? words.join("") : `${words.slice(0, -1).join(", ")} and ${words.at(-1)}`);
const inText = (country) => (/^(United|Netherlands|Philippines)/.test(country) ? `the ${country}` : country);
const upper = (text) => text[0].toUpperCase() + text.slice(1);
function median(values) {
  const v = [...values].sort((a, b) => a - b), mid = v.length >> 1;
  return v.length % 2 ? v[mid] : (v[mid - 1] + v[mid]) / 2;
}

// Both periods must have been watched from start to end, or jobs that closed unseen would look like growth.
const isComparable = (days) => Boolean(insights.started) && Date.parse(insights.started) <= now - 2 * days * DAY;

function chooseWindow(key) {
  trendWindow = key;
  store.set("jr.window", key);
  renderTrends();
}

function setFilters(values) {
  for (const name of Object.keys(FIELDS)) $(`t-${name}`).value = values[name] ?? "";
  renderTrends();
}

// ---------------------------------------------------------------- shares of two groups

// Two standard errors: a smaller difference between samples of this size is likely to be chance.
function beyondChance(a, sizeA, b, sizeB) {
  const p = (a + b) / (sizeA + sizeB);
  return Math.abs(a / sizeA - b / sizeB) >= 2 * Math.sqrt(p * (1 - p) * (1 / sizeA + 1 / sizeB));
}

// Skills in both groups with their shares: { skill, a, b, na, nb, diff, real }
function compareSkills(groupA, groupB) {
  const inA = new Map(countBy(groupA, (j) => j.skills)), inB = new Map(countBy(groupB, (j) => j.skills));
  return [...new Set([...inA.keys(), ...inB.keys()])].map((skill) => {
    const na = inA.get(skill) || 0, nb = inB.get(skill) || 0;
    const a = pct(na, groupA.length), b = pct(nb, groupB.length), diff = a - b;
    const real = Math.abs(diff) >= MIN_POINTS && beyondChance(na, groupA.length, nb, groupB.length) && employers(diff > 0 ? groupA : groupB, skill) >= MIN_EMPLOYERS;
    return { skill, a, b, na, nb, diff, real };
  });
}

const employers = (list, skill) => new Set(list.filter((j) => j.company && j.skills.includes(skill)).map((j) => j.company)).size;

// The jobs of a window and what they are measured against. Until two full periods were watched, that is the older jobs still open.
function sides(days, match) {
  const inside = opened(days);
  if (!isComparable(days)) {
    const open = jobs.filter(match);
    return { newer: open.filter(inside), older: open.filter((j) => !inside(j)) };
  }
  const before = opened(2 * days), all = [...jobs, ...closedJobs].filter(match);
  return { newer: all.filter(inside), older: all.filter((j) => before(j) && !inside(j)) };
}

function skillShift(days, match) {
  const { newer, older } = sides(days, match), a = full(newer), b = full(older);
  const enough = a.length >= MIN_SAMPLE && b.length >= MIN_SAMPLE;
  const moved = enough ? compareSkills(a, b).filter((r) => r.real) : [];
  return { a, b, enough,
    up: moved.filter((r) => r.diff > 0).sort((x, y) => y.diff - x.diff),
    down: moved.filter((r) => r.diff < 0).sort((x, y) => x.diff - y.diff) };
}

// The nearest window with enough jobs: a longer one when this one has too few, a shorter one when nothing older is left.
function windowWith(test, longer = true) {
  const keys = Object.keys(WINDOWS), at = keys.indexOf(trendWindow);
  const others = longer ? keys.slice(at + 1) : keys.slice(0, at).reverse();
  return others.find((key) => test(WINDOWS[key][2]));
}
const windowButton = (key, text = `Show the last ${WINDOWS[key][3]}`) => button(text, () => { chooseWindow(key); $("windows").children[Object.keys(WINDOWS).indexOf(key)].focus(); });

// ---------------------------------------------------------------- shared pieces

function dataTable(head, rows) {
  return el("details", { class: "data" }, el("summary", {}, "View as table"),
    el("div", { class: "scroll" }, el("table", {}, el("thead", {}, el("tr", {}, ...head.map((h) => el("th", { scope: "col" }, h)))),
      el("tbody", {}, ...rows.map((r) => el("tr", {}, ...r.map((c) => el("td", {}, String(c)))))))));
}

function sized(node, share, room = 0) {
  node.style.width = room ? `calc((100% - ${room}px) * ${share})` : `${100 * share}%`;
  return node;
}

// rows: [name, value, label, tooltip line]
function bars(target, rows, empty = "None of these jobs say.") {
  if (!rows.length) return $(target).replaceChildren(el("p", { class: "muted" }, empty));
  const max = Math.max(...rows.map((r) => r[1]), 1);
  $(target).replaceChildren(...rows.map(([name, value, label, line]) => el("div", { class: "hbar", ...tipEvents(name, [line]) },
    el("span", { class: "name" }, name), el("div", { class: "line" }, sized(el("div", { class: "fill" }), value / max, 52), el("span", { class: "val" }, label)))));
}

const shareRows = (counts, total) => counts.map(([name, n]) => [name, pct(n, total), `${pct(n, total)}%`, `${n.toLocaleString()} of ${plural(total, "job")}`]);

// ---------------------------------------------------------------- page

let waiting = []; // the parts that still have to be drawn: [section id, work]
let round = 0; // goes up with every redraw, so what is left of an older one stops

const draw = ([id, work]) => { work(); $(id).classList.remove("waiting"); };

// One part at a time, so a tap in between is answered at once. While the tab is closed it waits for an idle moment.
function drawRest(open = !$("trends").hidden) {
  const mine = ++round;
  const after = (work) => (!open && window.requestIdleCallback ? requestIdleCallback(work) : requestAnimationFrame(() => setTimeout(work)));
  const step = () => {
    if (mine !== round || !waiting.length) return;
    draw(waiting.shift());
    after(step);
  };
  after(step);
}

// Until a part is drawn it is not visible, so what stands on the page always belongs to one window.
function drawParts(parts, first) {
  waiting = parts.filter(([id]) => !first.includes(id));
  for (const id of PARTS) $(id).classList.toggle("waiting", waiting.some(([other]) => other === id));
  for (const part of parts) if (first.includes(part[0])) draw(part);
  drawRest();
}

// The tab is opened, so what is left no longer waits for an idle moment.
export const openTrends = () => { if (waiting.length) drawRest(true); };

function renderTrends(first = PARTS) {
  hideTip();
  const f = Object.fromEntries(Object.keys(FIELDS).map((name) => [name, $(`t-${name}`).value]));
  for (const name of Object.keys(FIELDS)) $(`t-${name}`).classList.toggle("on", f[name] !== "");
  const filtered = Object.values(f).some(Boolean);
  $("t-clear").hidden = !filtered;
  [...$("windows").children].forEach((node, i) => node.setAttribute("aria-pressed", String(Object.keys(WINDOWS)[i] === trendWindow)));

  const [, , days, words] = WINDOWS[trendWindow];
  const matcher = (filters) => {
    const wanted = Object.entries(FIELDS).filter(([name]) => filters[name]).map(([name, key]) => [key, filters[name]]);
    return (j) => wanted.every(([key, value]) => j[key] === value);
  };
  const match = matcher(f), inside = opened(days);
  const all = [...jobs, ...closedJobs];
  const picked = all.filter((j) => inside(j) && match(j));
  const openNow = jobs.filter(match);

  $("lead").replaceChildren(el("b", {}, `${plural(picked.length, "job")} opened in the last ${words}`), ` ${openNow.length.toLocaleString()} open now${filtered ? " with these filters" : ""}`);
  for (const id of ["rising", "levels", "shifted", "more"]) $(id).hidden = !picked.length;
  $("t-empty").hidden = picked.length > 0;
  $("worth").hidden = !openNow.length;
  const worth = ["worth", () => renderWorth(openNow, f)];
  if (!picked.length) {
    renderEmpty(filtered, words, all.filter(match));
    return drawParts([worth], first);
  }
  const anyLevel = matcher({ ...f, level: "" });
  drawParts([
    ["rising", () => renderRising(days, words, match)],
    ["home-track", () => renderHomeTrack(days, matcher({ ...f, track: HOME_TRACK }), f)],
    ["levels", () => renderLevels(all.filter((j) => inside(j) && anyLevel(j)), days, words, f, all.filter(anyLevel))],
    worth,
    ["shifted", () => renderShifted(days, words, match, picked, f)],
    ["more", () => { renderMore(picked, words); renderHistory(f); }],
  ], first);
}

function renderEmpty(filtered, words, matching) {
  const key = windowWith((days) => matching.some(opened(days))), longer = key ? windowButton(key) : "";
  $("t-empty").replaceChildren(el("p", { class: "empty-title" }, `Nothing opened in the last ${words}${filtered ? " with these filters" : ""}`),
    el("p", {}, longer ? `Try a longer window${filtered ? " or fewer filters" : ""}.` : filtered ? "A longer window has none either. Try fewer filters." : "The next run may bring new jobs."),
    el("div", { class: "buttons" }, filtered ? button("Clear filters", () => { setFilters({}); $("t-track").focus(); }) : "", longer));
}

function tooFew(a, b, words, test) {
  const short = a.length < MIN_SAMPLE;
  const key = windowWith(test, short);
  return [el("p", {}, short ? `Only ${plural(a.length, "job")} with a full description opened in the last ${words}. It takes ${MIN_SAMPLE} to compare.`
    : `Only ${plural(b.length, "older job")} with a full description to compare with. It takes ${MIN_SAMPLE}.`), key ? el("div", { class: "buttons" }, windowButton(key)) : ""];
}

function renderRising(days, words, match) {
  const { a, b, enough, up, down } = skillShift(days, match);
  const before = isComparable(days);
  $("rising-sub").textContent = before ? `Share of jobs that ask for each skill, against the ${words} before.` : "Newer postings ask for these more often than older ones.";
  $("rising-note").textContent = !enough ? "" : before ? `${a.length.toLocaleString()} jobs against ${b.length.toLocaleString()} in the ${words} before, all with a full description. Differences small enough to be chance are left out.`
    : `${plural(a.length, "job")} from the last ${words} against ${b.length.toLocaleString()} older ones still open, all with a full description. Differences small enough to be chance are left out.`;
  $("rising-sub").hidden = !up.length;

  const names = before ? ["before", "now"] : ["older", "newer"];
  if (!enough) $("rising-chart").replaceChildren(...tooFew(a, b, words, (d) => skillShift(d, match).enough).filter(Boolean));
  else if (!up.length) $("rising-chart").replaceChildren(el("p", {}, `Nothing stands out. No skill is ${MIN_POINTS} points or more ahead of ${before ? "the period before" : "the older jobs"} in a way that chance would not explain.`));
  else {
    const top = up.slice(0, 8), max = Math.max(...top.map((r) => r.a));
    $("rising-chart").replaceChildren(...top.map((r, i) => {
      const place = (cls) => el("span", { class: cls });
      const range = place("range"), from = place("dot-old"), to = place("dot-new");
      const fromText = el("span", { class: "from" }, `${r.b}%`), toText = el("span", { class: "to" }, `${r.a}%`);
      const x = (v) => `${(100 * v) / max}%`;
      for (const node of [from, range]) node.style.left = x(r.b);
      for (const node of [to, toText]) node.style.left = x(r.a);
      range.style.width = x(r.a - r.b);
      fromText.style.right = `${100 - (100 * r.b) / max}%`;
      if (!i) { fromText.prepend(el("small", {}, names[0])); toText.append(el("small", {}, names[1])); }
      return el("div", { class: "rise", ...tipEvents(r.skill, [`${r.na} of ${a.length} ${names[1]}`, `${r.nb} of ${b.length} ${names[0]}`]) },
        el("span", { class: "name" }, r.skill), el("div", { class: "span" }, range, from, to, fromText, toText), el("span", { class: "gain" }, signed(r.diff), i ? "" : el("small", {}, "points")));
    }), dataTable(["Skill", upper(names[0]), upper(names[1]), "Points"], up.map((r) => [r.skill, `${r.b}%`, `${r.a}%`, signed(r.diff)])));
  }

  $("falling").hidden = !down.length;
  $("falling-list").replaceChildren(...down.slice(0, 5).map((r) => el("li", {}, el("span", {}, r.skill), el("span", {}, `${r.b}% to ${r.a}%`))));

}

function renderHomeTrack(days, homeMatch, f) {
  $("home-track").hidden = Boolean(f.track);
  if (f.track) return;
  const home = skillShift(days, homeMatch);
  const show = (text, key) => button(text, () => { $("t-track").value = HOME_TRACK; chooseWindow(key); $("t-track").focus(); });
  const longer = home.enough ? "" : windowWith((d) => skillShift(d, homeMatch).enough);
  $("home-track").replaceChildren(el("h3", {}, `${HOME_TRACK} on its own`),
    el("p", {}, !home.enough ? (home.a.length < MIN_SAMPLE ? `${plural(home.a.length, "job")} in this window, too few to compare.` : `${plural(home.b.length, "older job")}, too few to compare with.`)
      : home.up.length ? `${listing(home.up.slice(0, 3).map((r) => `${r.skill} (${r.b}% to ${r.a}%)`))}.` : "Nothing stands out in this window."),
    home.enough ? show(`Show ${HOME_TRACK} only`, trendWindow) : longer ? show(`Show ${HOME_TRACK} over ${WINDOWS[longer][3]}`, longer) : "");
}

// ---------------------------------------------------------------- Entry and Mid against Senior

const isJunior = (j) => j.level === "Entry" || j.level === "Mid";
const isSenior = (j) => j.level === "Senior";

function renderLevels(pool, days, words, f, everything) {
  const junior = pool.filter(isJunior), senior = pool.filter(isSenior);
  const a = full(junior), b = full(senior), enough = Math.min(a.length, b.length) >= MIN_SAMPLE;
  const entry = junior.filter((j) => j.level === "Entry").length;
  const count = junior.length === senior.length ? `As many Entry and Mid jobs as Senior jobs opened: ${senior.length.toLocaleString()} each.`
    : junior.length < senior.length ? `Senior jobs outnumber Entry and Mid by ${senior.length.toLocaleString()} to ${junior.length.toLocaleString()}.`
      : `Entry and Mid jobs outnumber Senior by ${junior.length.toLocaleString()} to ${senior.length.toLocaleString()}.`;
  $("levels-count").textContent = `${count}${junior.length ? ` ${entry ? entry.toLocaleString() : "None"} of the ${junior.length.toLocaleString()} ${entry === 1 ? "is" : "are"} Entry level.` : ""}`;

  const rows = compareSkills(b, a).sort((x, y) => y.na + y.nb - (x.na + x.nb));
  const list = (title, items) => (items.length ? [el("h3", {}, title), el("ul", { class: "pairs" }, ...items.slice(0, 4).map((r) => el("li", {}, el("span", {}, r.skill), el("span", {}, `${r.b}% to ${r.a}%`))))] : []);
  const real = enough ? rows.filter((r) => r.real) : [];
  const more = real.filter((r) => r.diff > 0).sort((x, y) => y.diff - x.diff), less = real.filter((r) => r.diff < 0).sort((x, y) => x.diff - y.diff);
  $("learn").replaceChildren(...list("Senior jobs ask more for", more), ...list("Senior jobs ask less for", less),
    enough && !real.length ? el("p", {}, "Both ask for the same skills about equally often.") : "");
  $("levels-note").textContent = `${enough ? `Skills from the ${a.length.toLocaleString()} and ${b.length.toLocaleString()} jobs with a full description.` : ""}${f.level ? " The level filter does not apply here." : ""}`.trim();

  const most = Math.max(junior.length, senior.length, 1);
  const half = (value, max, text, cls, room) => el("div", { class: `half ${cls}` }, sized(el("div", { class: "fill" }), value / max, room), el("span", { class: "val" }, text));
  const counts = el("div", { class: "fly counts" }, half(junior.length, most, junior.length.toLocaleString(), "left", wide.matches ? 84 : 70), el("span", { class: "name" }, "Jobs opened"), half(senior.length, most, senior.length.toLocaleString(), "right", wide.matches ? 84 : 70));
  const head = el("div", { class: "fly fly-head" }, el("b", {}, "Entry and Mid"), el("span", {}), el("b", {}, "Senior"));
  if (!enough) {
    const key = windowWith((d) => { const list2 = full(everything.filter(opened(d))); return list2.filter(isJunior).length >= MIN_SAMPLE && list2.filter(isSenior).length >= MIN_SAMPLE; });
    return $("levels-chart").replaceChildren(head, counts, el("p", {}, `Skills are compared from ${MIN_SAMPLE} jobs with a full description on each side. The last ${words} have ${a.length} and ${b.length}.`), key ? el("div", { class: "buttons" }, windowButton(key)) : "");
  }
  const top = rows.slice(0, 10), max = Math.max(...top.map((r) => Math.max(r.a, r.b)));
  $("levels-chart").replaceChildren(head, counts, el("p", { class: "fly-title" }, "Share that asks for"),
    ...top.map((r) => el("div", { class: `fly${r.real ? " differs" : ""}`, ...tipEvents(r.skill, [`${r.nb} of ${a.length} Entry and Mid`, `${r.na} of ${b.length} Senior`]) },
      half(r.b, max, `${r.b}%`, "left", 44), el("span", { class: "name" }, r.skill), half(r.a, max, `${r.a}%`, "right", 44))),
    dataTable(["Skill", "Entry and Mid", "Senior", "Points"], rows.slice(0, 25).map((r) => [r.skill, `${r.b}%`, `${r.a}%`, signed(r.diff)])));
}

// ---------------------------------------------------------------- pay against living costs

function countryFigures(country, group) {
  const paid = group.filter((j) => j.salary_usd_annual_est && j.take_home_usd && j.living_usd);
  const costs = group.filter((j) => j.living_usd).map((j) => j.living_usd);
  const row = { country, region: group[0].region, open: group.length, paid: paid.length, living: costs.length ? median(costs) : null };
  if (paid.length < MIN_PAID) return row;
  const byValue = [...paid].sort((x, y) => x.value_points - y.value_points);
  const pay = median(paid.map((j) => j.salary_usd_annual_est)), take = median(paid.map((j) => j.take_home_usd)), living = median(paid.map((j) => j.living_usd));
  return { ...row, pay, take, living, left: take - living, tier: byValue[(byValue.length - 1) >> 1].value_tier };
}

function worthRow(r, max) {
  const cell = (cls, label, ...content) => el("td", { role: "cell", class: cls, "data-label": label }, ...content);
  const part = (cls, amount) => (amount > 0 ? sized(el("span", { class: cls }), amount / max, 4) : ""); // 4px: the gaps between the parts
  const lines = r.pay ? [`${money(r.pay)} pay before tax`, `${money(r.pay - r.take)} tax`, `${money(r.living)} living costs`, `${money(r.left)} left over`, `from ${plural(r.paid, "job")} that state pay`]
    : [r.living === null ? "Living costs not known" : `${money(r.living)} living costs`, r.paid ? `Only ${plural(r.paid, "job")} with stated pay, ${MIN_PAID} needed` : "No job states its pay"];
  const bar = el("div", { class: "stackbar", role: "img", "aria-label": `${r.country}: ${lines.join(", ")}`, ...tipEvents(r.country, lines) },
    part("living", r.pay ? Math.min(r.living, r.take) : r.living), r.pay ? part("left-over", r.left) : "", r.pay ? part("short", -r.left) : "", r.pay ? part("tax", r.pay - Math.max(r.take, r.living)) : "");
  return el("tr", { role: "row", class: r.pay ? "" : "unpaid" },
    el("th", { role: "rowheader", scope: "row" }, r.country, el("small", {}, `${r.open.toLocaleString()} open`)),
    cell("bar-cell", "", bar),
    cell("num pay", "Pay", ...(r.pay ? [money(r.pay), el("small", {}, plural(r.paid, "job"))] : [el("span", { class: "muted" }, r.paid ? `${plural(r.paid, "job")}, too few` : "No pay stated")])),
    cell("num cost", "Living", r.living === null ? "" : money(r.living)),
    cell("num left", "Left over", r.pay ? money(r.left) : ""),
    cell("tier-cell", "", r.tier ? el("span", { class: `tier tier-${r.tier.toLowerCase()}` }, r.tier) : ""));
}

function renderWorth(open, f) {
  const groups = Map.groupBy(open.filter((j) => j.country), (j) => j.country);
  const rows = [...groups].map(([country, group]) => countryFigures(country, group)).sort((x, y) => (y.left ?? -Infinity) - (x.left ?? -Infinity) || y.open - x.open);
  const paid = rows.filter((r) => r.pay), best = paid.find((r) => r.paid >= FIRM_PAID) ?? paid[0], near = paid.find((r) => r.region === "APAC");
  const from = (r) => (r.paid < FIRM_PAID ? `, from only ${plural(r.paid, "job")}` : "");
  $("worth-answer").textContent = !best ? `No country here has ${MIN_PAID} jobs that state their pay, so only living costs are shown.`
    : best.left <= 0 ? "In no country here does the usual pay cover tax and living costs."
      : `${best.paid < FIRM_PAID ? upper(inText(best.country)) : `Of the countries with ${FIRM_PAID} or more jobs that state pay, ${inText(best.country)}`} leaves the most after tax and living costs, about ${money(best.left)} a year${from(best)}.${near && near !== best ? ` In Asia-Pacific outside India it is ${inText(near.country)}, with ${money(near.left)}${from(near)}.` : ""}`;

  const limit = f.region ? 12 : UNPAID_SHOWN;
  const visible = [], max = Math.max(1, ...rows.map((r) => Math.max(r.pay || 0, r.living || 0)));
  let hiddenCount = 0;
  const bodies = ["India", "APAC", "Other"].map((region) => { // home first, as the yardstick
    const here = rows.filter((r) => r.region === region), unpaid = here.filter((r) => !r.pay);
    const shown = allCountries ? here : here.filter((r) => r.pay || unpaid.indexOf(r) < limit);
    hiddenCount += here.length - shown.length;
    visible.push(...shown);
    return shown.length ? el("tbody", { role: "rowgroup" }, region === "India" || f.region ? "" : el("tr", { role: "row", class: "group" }, el("th", { role: "rowheader", colSpan: 6, scope: "rowgroup" }, REGION_LABEL[region])),
      ...shown.map((r) => worthRow(r, max))) : "";
  });
  const head = (cls, ...content) => el("th", { role: "columnheader", scope: "col", class: cls }, ...content);
  const key = [["living", "Living costs"], ["left-over", "Left over"], ["tax", "Tax"]].map(([cls, text]) => el("span", {}, el("i", { class: cls }), text));
  $("worth-chart").replaceChildren(visible.length ? el("table", { role: "table", class: "worth" },
    el("thead", { role: "rowgroup" }, el("tr", { role: "row" }, head("", "Country"), head("key", ...key), head("num", "Pay before tax"), head("num", "Living costs"), head("num", "Left over"), head("", "Value"))), ...bodies)
    : el("p", {}, "None of these jobs name a country."));
  $("worth-all").hidden = !hiddenCount && !allCountries;
  $("worth-all").textContent = allCountries ? "Show fewer countries" : `Show ${plural(hiddenCount, "more country", "more countries")}`;
}

// ---------------------------------------------------------------- what moved

function renderShifted(days, words, match, picked, f) {
  const comparable = isComparable(days), { newer, older } = sides(days, match);
  const start = now - days * DAY, collecting = Date.parse(insights.started);
  const closed = closedJobs.filter((j) => match(j) && Date.parse(j.closed_at) >= start).length;
  $("shifted-title").textContent = `What shifted in the last ${words}?`;
  const figure = (n, text) => el("div", {}, el("dt", {}, text), el("dd", {}, n.toLocaleString()));
  $("shifted-counts").replaceChildren(...[figure(picked.length, "opened"), comparable ? figure(older.length, `opened in the ${words} before`) : "",
    figure(closed, collecting > start ? `closed since ${dateText(insights.started)}` : "closed")].filter(Boolean));
  $("shifted-note").textContent = comparable || !collecting ? "" : `We started collecting on ${dateText(insights.started)}. Counts against the ${words} before start on ${dateText(new Date(collecting + 2 * days * DAY).toISOString())}.`;

  const parts = [["Track", "track", TRACKS, (t) => t], ["Region", "region", REGIONS, (r) => REGION_LABEL[r]]].filter(([, name]) => !f[name]);
  if (!parts.length) {
    $("shifted-answer").textContent = "";
    return $("shifted-chart").replaceChildren(el("p", { class: "muted" }, "Clear the track or the region to see which of them moved."));
  }
  if (Math.min(newer.length, older.length) < MIN_SAMPLE) {
    $("shifted-answer").textContent = "";
    return $("shifted-chart").replaceChildren(el("p", {}, `It takes ${MIN_SAMPLE} jobs on each side to say which track or region moved. Here it is ${newer.length} new against ${older.length} older.`));
  }
  const groups = parts.map(([title, key, values, label]) => [title, values.map((value) => {
    const n = newer.filter((j) => j[key] === value).length, o = older.filter((j) => j[key] === value).length;
    const a = pct(n, newer.length), b = pct(o, older.length);
    if (!comparable) return { name: label(value), a, b, n, o, diff: a - b, weight: a - b, real: Math.abs(a - b) >= MIN_POINTS && beyondChance(n, newer.length, o, older.length) };
    const weight = Math.abs(n - o) / Math.sqrt(n + o || 1); // counts wobble by about their square root
    return { name: label(value), a, b, n, o, diff: n - o, weight, real: weight >= 2 };
  }).filter((r) => r.n || r.o)]);
  const rows = groups.flatMap(([, list]) => list), top = rows.filter((r) => r.real).sort((x, y) => y.weight - x.weight)[0];
  $("shifted-answer").textContent = !top ? "No track or region stands out."
    : comparable ? `${top.name} moved the most, from ${plural(top.o, "job")} in the ${words} before to ${top.n.toLocaleString()}.` : `${top.name} makes up ${top.a}% of the newer jobs and ${top.b}% of the older ones still open.`;

  const max = Math.max(...rows.map((r) => Math.abs(r.diff)), 1);
  $("shifted-chart").replaceChildren(el("table", { role: "table", class: "moves" },
    el("thead", { role: "rowgroup" }, el("tr", { role: "row" }, el("td", { role: "cell" }), ...(comparable ? ["Before", "Now", "Change in jobs"] : ["Older", "Newer", "Difference in points"]).map((h, i) => el("th", { role: "columnheader", scope: "col", class: i < 2 ? "num" : "mid" }, h)))),
    ...groups.map(([title, list]) => el("tbody", { role: "rowgroup" }, el("tr", { role: "row", class: "group" }, el("th", { role: "rowheader", colSpan: 4, scope: "rowgroup" }, title)), ...list.map((r) => {
      return el("tr", { role: "row", class: r.real ? "" : "quiet-row" }, el("th", { role: "rowheader", scope: "row" }, r.name), ...(comparable ? [r.o, r.n] : [`${r.b}%`, `${r.a}%`]).map((v) => el("td", { role: "cell", class: "num" }, v.toLocaleString())),
        el("td", { role: "cell", class: "move" }, el("div", { class: `shift ${r.diff < 0 ? "down" : "up"}` }, r.diff ? sized(el("div", { class: "fill" }), Math.abs(r.diff) / max, 48) : "", el("span", { class: "val" }, signed(r.diff)))));
    })))));
}

// ---------------------------------------------------------------- more detail

function renderMore(picked, words) {
  const complete = full(picked);
  const skills = countBy(complete, (j) => j.skills);
  $("most-answer").textContent = skills.length ? listing(skills.slice(0, 3).map(([name, n]) => `${name} ${pct(n, complete.length)}%`)) : "No full descriptions here";
  bars("most-chart", shareRows(skills.slice(0, 15), complete.length));

  const offers = (key) => pct(complete.filter((j) => j[key] === "Yes").length, complete.length);
  $("help-answer").textContent = complete.length ? `${offers("visa")}% offer visa support, ${offers("relocation")}% relocation help` : "No full descriptions here";
  const states = (key) => shareRows(VISAS.map((v) => [{ Yes: "Offered", No: "Ruled out", "Not stated": "Not stated" }[v], complete.filter((j) => (j[key] ?? "Not stated") === v).length]), complete.length);
  bars("visa-chart", complete.length ? states("visa") : []);
  bars("relocation-chart", complete.length ? states("relocation") : []);

  const modes = countBy(picked.filter((j) => j.work_mode && j.work_mode !== "Unspecified"), (j) => j.work_mode);
  const said = modes.reduce((sum, [, n]) => sum + n, 0);
  $("mode-answer").textContent = said ? `${listing(modes.map(([name, n]) => `${name} ${pct(n, said)}%`))} of the ${said.toLocaleString()} that say` : "None of these jobs say";
  bars("mode-chart", shareRows(modes, said));

  const years = complete.filter((j) => j.min_years !== undefined).map((j) => j.min_years);
  $("years-answer").textContent = years.length ? `${pct(years.filter((n) => n <= 2).length, years.length)}% of the ${years.length.toLocaleString()} that give a number want 2 or fewer` : "None of these jobs say";
  bars("years-chart", years.length ? shareRows([["0 to 2 years", (n) => n <= 2], ["3 to 4", (n) => n > 2 && n < 5], ["5 to 7", (n) => n > 4 && n < 8], ["8 or more", (n) => n > 7]].map(([name, test]) => [name, years.filter(test).length]), years.length) : []);

  const counts = (list) => list.slice(0, 10).map(([name, n]) => [name, n, n.toLocaleString(), plural(n, "job")]);
  const companies = countBy(picked, (j) => j.company), investors = countBy(picked, (j) => j.investor_tags);
  $("who-answer").textContent = companies.length ? `${listing(companies.slice(0, 3).map(([name]) => name))} opened the most` : "No employer named";
  bars("companies-chart", counts(companies));
  bars("cities-chart", counts(countBy(picked, (j) => j.city)));
  const typed = picked.filter((j) => j.company_type);
  bars("type-chart", typed.length ? shareRows(countBy(typed, (j) => j.company_type), typed.length) : []);
  $("investor-part").hidden = !investors.length;
  bars("investor-chart", counts(investors));

  const text = insights.overviews?.[trendWindow];
  $("overview-answer").textContent = text ? `By ${MODEL_LABEL[insights.model] || insights.model}, ${dateText(insights.generated_at)}, for all jobs` : "Not written yet";
  $("insight-text").textContent = text || "It is written at the end of the next run that finds new jobs, once GEMINI_API_KEY is set.";
  $("insight-date").textContent = text ? `Written ${timeText(insights.generated_at)}. It covers every job of the last ${words}, whatever you filter here.` : "";
}

function renderHistory(f) {
  const ready = snapshots.length >= MIN_HISTORY_DAYS;
  $("history-part").hidden = !ready;
  if (!ready) return;
  const skill = $("t-skill").value;
  const points = snapshots.map(({ day, cells }) => {
    let n = 0, d = 0, hit = 0;
    for (const [key, cell] of Object.entries(cells)) {
      const [track, region, level] = key.split("|");
      if ((f.track && track !== f.track) || (f.region && region !== f.region) || (f.level && level !== f.level)) continue;
      n += cell.n; d += cell.d; hit += cell.skills[skill] || 0;
    }
    return { day, n, d, share: d ? (100 * hit) / d : null };
  });
  $("history-answer").textContent = `${points[0].n.toLocaleString()} open on ${dateText(points[0].day)}, ${points.at(-1).n.toLocaleString()} on ${dateText(points.at(-1).day)}`;
  $("history-sub").textContent = `Every day collected so far, whatever the window.${f.mode || f.type ? " The work mode and company type filters do not apply here." : ""}`;
  $("history-open").replaceChildren(lineChart(points.map((p) => ({ day: p.day, y: p.n, lines: [`${p.n.toLocaleString()} open jobs`] })), (v) => v.toLocaleString(), "Open jobs"));
  $("history-skill").replaceChildren(lineChart(points.filter((p) => p.share !== null).map((p) => ({ day: p.day, y: p.share, lines: [`${p.share.toFixed(1)}%`, `from ${plural(p.d, "job")}`] })), (v) => `${v}%`, `Share asking for ${skill}`),
    dataTable(["Day", "Open jobs", `${skill} share`, "Sample"], points.map((p) => [p.day, p.n, p.share === null ? "" : `${p.share.toFixed(1)}%`, p.d])));
}

function lineChart(points, format, name) {
  if (points.length < 2) return el("p", { class: "muted" }, "No jobs match these filters on two or more days.");
  const W = wide.matches ? 520 : Math.max(280, Math.min(620, innerWidth - 40)), H = 190, // drawn near its real size, so the text stays readable
     L = 48, R = 52, T = 12, B = 26, NS = "http://www.w3.org/2000/svg";
  const s = (tag, attrs, text) => { const n = document.createElementNS(NS, tag); for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v); if (text) n.textContent = text; return n; };
  const top = Math.max(...points.map((p) => p.y), 1);
  const raw = top / 4, power = 10 ** Math.floor(Math.log10(raw)), step = Math.max(1, [1, 2, 5, 10].find((m) => m * power >= raw) * power);
  const max = Math.ceil(top / step) * step;
  const times = points.map((p) => Date.parse(p.day)), t0 = times[0], t1 = times.at(-1);
  const x = (i) => L + ((times[i] - t0) / (t1 - t0 || 1)) * (W - L - R), y = (v) => T + (1 - v / max) * (H - T - B);
  const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `${name}, line chart from ${dateText(points[0].day)} to ${dateText(points.at(-1).day)}` });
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

export function setupTrends(data) {
  ({ jobs, closed: closedJobs, snapshots, insights, now } = data);
  $("windows").replaceChildren(...Object.entries(WINDOWS).map(([key, [label, brief, , words]]) => el("button", { type: "button", "aria-label": `${label}, the last ${words}`, onclick: () => chooseWindow(key) },
    el("span", { class: "on-wide" }, label), el("span", { class: "on-phone" }, brief))));
  fillSelect($("t-track"), TRACKS.map((t) => [t]), "Any track");
  fillSelect($("t-region"), REGIONS.map((r) => [r, REGION_LABEL[r]]), "Everywhere");
  fillSelect($("t-level"), LEVELS.map((l) => [l]), "Any level");
  fillSelect($("t-mode"), MODES.map((m) => [m, MODE_LABEL[m]]), "Any work mode");
  fillSelect($("t-type"), TYPES.map((t) => [t]), "Any company type");
  fillSelect($("t-skill"), countBy(jobs, (j) => j.skills).map(([k]) => [k]));
  for (const id of [...Object.keys(FIELDS), "skill"]) $(`t-${id}`).addEventListener("change", () => renderTrends());
  $("t-clear").addEventListener("click", () => { setFilters({}); $("t-track").focus(); });
  $("worth-all").addEventListener("click", () => { allCountries = !allCountries; renderTrends(); });
  renderTrends([]);
  onCurrency(() => renderTrends());
  wide.addEventListener("change", () => renderTrends());
}
