// The Applications tab: what setu logged, plus the jobs marked Applied here that have no record yet.
// Descriptions and names come from other people, so they are only ever inserted with textContent.
import { $, button, dateText, el, link, plural, timeText, wide } from "./lib.js";

const NO_RECORD = "Marked here, details not available yet";

let host; // what app.js shares, see setupApplications
let data = null; // applications.json once it is here, or { failed: true }
let loading = null;
let rows = [];
let open = null; // the row in the reader
let wanted = ""; // the key in the address, which can be there before the data is

const itemOf = (key) => [...$("applied-list").querySelectorAll(".item-title")].find((b) => b.dataset.key === key);
const words = () => $("applied-q").value.toLowerCase().split(/\s+/).filter(Boolean);
const applied = (row) => host.markOf(row.jobId) === "applied";

// A pressed button that is replaced would drop the keyboard back to the top of the page.
const keepFocus = (node) => { if (document.activeElement === document.body) node.focus({ preventScroll: true }); };

// Rows

// Newest first, as the file has them. Rows without a date come last.
function buildRows() {
  const row = (key, jobId, record) => {
    const job = host.findJob(jobId);
    const role = record?.role_title || job?.title || (record ? "Role not recorded" : jobId);
    const company = record?.company || job?.company || (record ? "Company not recorded" : "Title and company are no longer in our data");
    return { key, jobId, record, job, role, company, named: Boolean(record?.company || job?.company), url: record ? record.job_url : job?.url, text: `${role} ${company}`.toLowerCase() };
  };
  const records = data.applications || [];
  const known = new Set(records.map((r) => r.shodha_job_id));
  rows = [...records.map((r) => row(String(r.id), r.shodha_job_id, r)),
    ...host.appliedIds().filter((id) => !known.has(id)).map((id) => row(id, id, null)).sort((a, b) => b.named - a.named || a.role.localeCompare(b.role))];
}

const companyName = (row) => el("span", { class: row.named ? "firm" : "" }, row.company);

function savedText({ has_description: text, pdf_sha256: pdf }) {
  return text && pdf ? "Description and PDF saved" : text ? "Description saved, no PDF" : pdf ? "PDF saved, no description" : "No description or PDF saved";
}

function listItem(row, i) {
  const { record } = row;
  return el("li", { class: "item", "aria-current": String(row === open) },
    el("button", { type: "button", class: "item-title", "data-key": row.key, "aria-describedby": `applied-about-${i}`, onclick: () => openRow(row) }, row.role),
    el("div", { class: "applied-about", id: `applied-about-${i}` },
      el("span", { class: "item-place" }, companyName(row)),
      record ? el("time", { dateTime: record.applied_at }, dateText(record.applied_at)) : "",
      el("span", { class: "facts" }, el("span", { class: "unknown" }, record ? savedText(record) : NO_RECORD),
        record && row.jobId && host.marksKnown() && !applied(row) ? el("span", {}, "Not marked as applied") : "")));
}

const say = (title, text, ...actions) => el("div", { class: "empty" }, el("p", { class: "empty-title" }, title), el("p", {}, text), actions.length ? el("div", { class: "buttons" }, ...actions) : "");

// A problem with the records is said above the list, because jobs marked here can still be in it.
function problem() {
  const rest = rows.length ? " The jobs you marked Applied are still listed below." : "";
  if (data.failed) return say("The applications could not be loaded", `Check your connection.${rest}`, button("Try again", async () => { data = null; await show(wanted); keepFocus($("applied-q")); }));
  if (data.status !== "ok") return say("Your application records are unavailable", `The last update could not read them. The next update tries again.${rest}`);
  return "";
}

function renderList() {
  const focused = document.activeElement?.dataset?.key;
  const search = words();
  const list = rows.filter((row) => search.every((w) => row.text.includes(w)));
  $("applied-updated").textContent = data.generated_at ? `Updated ${timeText(data.generated_at)}. New applications appear after the next update.` : "";
  $("applied-count").textContent = plural(list.length, "application");
  $("applied-q").disabled = !rows.length;
  $("applied-state").replaceChildren(problem(),
    list.length ? "" : rows.length ? say("No application matches this search", "It looks at the company and the role.", button("Clear search", () => { $("applied-q").value = ""; renderList(); $("applied-q").focus(); }))
      : data.status === "ok" ? say("No applications yet", "Applications you send with setu appear here after the next update. A job you mark Applied in Jobs appears here at once.") : "");
  $("applied-list").replaceChildren(...list.map(listItem));
  if (focused) itemOf(focused)?.focus({ preventScroll: true });
}

// Reader

const texts = new Map();
function loadText(id) {
  if (!texts.has(id)) texts.set(id, host.getJson(`applications/${id}`).catch((error) => { texts.delete(id); throw error; }));
  return texts.get(id);
}

function descriptionPart(row) {
  const box = el("div", { tabIndex: -1 });
  const load = () => {
    box.replaceChildren(el("p", { class: "muted" }, "Loading the description…"));
    loadText(row.record.id).then((d) => box.replaceChildren(el("p", { class: "description" }, d.description)),
      () => box.replaceChildren(el("p", {}, "The description could not be loaded. Check your connection."), el("div", { class: "buttons" }, button("Try again", () => { load(); keepFocus(box); }))));
  };
  if (row.record.has_description) load();
  else box.append(el("p", { class: "muted" }, "The job description was not saved with this application."));
  return el("section", {}, el("h3", {}, "Job description"), box);
}

function jobState({ jobId, job }) {
  if (!jobId) return "Not a job from our list";
  if (host.isOpen(jobId)) return job.unlisted ? "Probably closed" : "Still open";
  return job?.closed_at ? `Closed, last checked ${dateText(job.closed_at)}` : "No longer in our list";
}

function markPart(row) {
  if (!row.jobId) return "Only jobs from our list can have a mark";
  const on = applied(row), other = host.markOf(row.jobId);
  const state = on ? "Applied" : !host.marksKnown() ? "Your marks could not be loaded" : other ? `Marked as ${other}, not as applied` : "Not marked as applied";
  return el("span", { class: "mark-state" }, state, button(on ? "Remove mark" : "Mark as applied", () => setMark(row, !on)));
}

function renderReader() {
  const row = open, body = $("applied-body");
  $("applied-actions").hidden = !row;
  if (!row) {
    body.replaceChildren(el("p", { class: "muted", id: "application-title" }, "Choose an application to read it here."));
    return;
  }
  const { record } = row;
  const fact = (name, value, id = "") => [el("dt", {}, name), el("dd", { id }, value)];
  const posting = link(row.url, "Open job posting");
  body.replaceChildren(
    el("header", { class: "job-head" },
      el("h2", { id: "application-title", tabIndex: -1 }, row.role),
      el("p", { class: "job-place" }, companyName(row))),
    el("dl", { class: "known" },
      ...fact("Applied", record ? timeText(record.applied_at) : "Date not known"),
      ...fact("Your mark", markPart(row), "applied-mark"),
      ...fact("The job", jobState(row))),
    el("p", { class: "links" }, posting || el("span", { class: "muted" }, "There is no link to the job posting."),
      host.isOpen(row.jobId) ? el("a", { href: `#jobs/${encodeURIComponent(row.jobId)}` }, "See it in Jobs") : ""),
    record ? descriptionPart(row) : el("p", {}, `${NO_RECORD}. When a record of this application arrives, its date, description and PDF appear here after the next update.`));
  body.scrollTop = 0;

  const pdf = record?.pdf_sha256 && `api/pdfs/${record.pdf_sha256}`;
  const files = !record ? [] : !pdf ? [el("p", { class: "muted" }, "The PDF was not saved with this application.")]
    : host.hasServer() ? [el("a", { class: "act main-act", href: pdf, target: "_blank", rel: "noopener noreferrer" }, "Open PDF"), el("a", { class: "act", href: `${pdf}?download=1`, download: "" }, "Download PDF")]
      : [el("p", { class: "muted" }, "PDFs open only on the page with the sign-in.")];
  $("applied-actions").replaceChildren(button("List", host.closeReader, "back"), ...files);
  $("applied-actions").classList.toggle("only-back", !files.length);
}

function select(row) {
  if (open === row) return;
  open = row;
  for (const b of $("applied-list").querySelectorAll(".item-title")) b.closest(".item").setAttribute("aria-current", String(b.dataset.key === row?.key));
  renderReader();
}

const address = (row) => `#applications${row ? `/${encodeURIComponent(row.key)}` : ""}`;

function openRow(row) {
  host.setAddress(address(row));
  wanted = row.key;
  select(row);
  host.setReading(true);
}

// The mark is the only thing that changes. The application, its description and its PDF are never touched from here.
function setMark(row, on) {
  const back = () => {
    if (!host.active()) return;
    const again = rows.find((r) => r.key === row.key);
    if (again && again !== open) openRow(again);
    $("applied-mark")?.querySelector("button")?.focus({ preventScroll: true });
  };
  host.setApplied(row.jobId, on, row.role, back);
  if (open) back();
  else if (wide.matches) ($("applied-list").querySelector(".item-title") ?? $("tab-applications")).focus();
}

// Used by app.js

// Marks changed here, in Jobs or on another device.
function refresh() {
  if (!data) return;
  buildRows();
  const before = open;
  open = rows.find((row) => row.key === before?.key) ?? null;
  renderList();
  if (open) {
    const inMark = $("applied-mark").contains(document.activeElement);
    $("applied-mark").replaceChildren(markPart(open));
    if (inMark) $("applied-mark").querySelector("button")?.focus({ preventScroll: true });
  } else if (before) {
    // A job that was only marked here is gone together with its mark.
    renderReader();
    wanted = "";
    if (host.active()) host.closeReader();
  }
}

async function show(key) {
  wanted = key;
  if (!data) {
    $("applied-state").replaceChildren(el("p", { class: "empty" }, "Loading applications…"));
    $("applied-list").replaceChildren();
    loading ??= host.getJson("applications").catch(() => ({ failed: true }));
    data = await loading;
    loading = null;
    buildRows();
    open = null;
    renderList();
    renderReader();
  }
  if (!host.active()) return;
  const row = rows.find((r) => r.key === wanted);
  if (row) select(row);
  host.setReading(Boolean(row));
  if (row && wide.matches) itemOf(row.key)?.scrollIntoView({ block: "nearest" });
}

function onKey(event) {
  if (!["ArrowDown", "ArrowUp"].includes(event.key) || event.ctrlKey || event.metaKey || event.altKey) return;
  const items = [...$("applied-list").querySelectorAll(".item-title")];
  const target = items[items.indexOf(document.activeElement) + (event.key === "ArrowDown" ? 1 : -1)];
  if (!target) return;
  event.preventDefault();
  target.focus();
  if (wide.matches) openRow(rows.find((row) => row.key === target.dataset.key));
}

export function setupApplications(shared) {
  host = shared;
  let timer;
  $("applied-q").addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(() => { if (data) renderList(); }, 120); });
  $("applied-list").addEventListener("keydown", onKey);
  return { show, refresh, address: () => address(wide.matches ? open : null), focusRow: () => (itemOf(open?.key) ?? $("applied-q")).focus({ preventScroll: true }) };
}
