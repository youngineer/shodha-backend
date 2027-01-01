// Shared by the job list (app.js), Market trends (trends.js) and Applications (applications.js).
// Job text comes from other companies, so it is only ever inserted with textContent, never as HTML.
export const $ = (id) => document.getElementById(id);
export const LEVELS = ["Intern", "Entry", "Mid", "Senior", "Staff+", "Manager"];
export const TRACKS = ["FPGA/RTL", "Software", "ASIC/Verification", "Embedded/Firmware", "Other Relevant"];
export const REGIONS = ["APAC", "Other", "India"];
export const VISAS = ["Yes", "Not stated", "No"];
export const REGION_LABEL = { APAC: "APAC outside India", Other: "Rest of world", India: "India" };
export const MODES = ["Remote", "Hybrid", "On-site", "Unspecified"];
export const MODE_LABEL = { Remote: "Remote", Hybrid: "Hybrid", "On-site": "On-site", Unspecified: "Work mode not stated" };
export const TYPES = ["Startup / VC-Backed", "Enterprise", "HFT / Quant"];
export const TIERS = ["Low", "Medium", "High", "Best"]; // pay against living costs, see radar/worth.py

export function el(tag, props = {}, ...children) {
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

export const button = (text, onclick, cls = "") => el("button", { type: "button", class: cls, onclick }, text);

// Only web links: a posting can hold any address.
function safeUrl(url) {
  try { const u = new URL(url); return u.protocol === "https:" || u.protocol === "http:" ? u.href : null; } catch { return null; }
}

export function link(href, text, cls = "") {
  const url = safeUrl(href);
  return url ? el("a", { href: url, target: "_blank", rel: "noopener noreferrer", class: cls }, text) : null;
}

export const store = {
  get(key, fallback) { try { return JSON.parse(localStorage.getItem(key)) ?? fallback; } catch { return fallback; } },
  set(key, value) { try { localStorage.setItem(key, JSON.stringify(value)); return true; } catch { return false; } },
  remove(key) { try { localStorage.removeItem(key); } catch { /* storage blocked */ } },
};

export function fillSelect(select, options, all) {
  select.replaceChildren(...(all === undefined ? [] : [el("option", { value: "" }, all)]),
    ...options.map(([value, label]) => el("option", { value }, label ?? value)));
}

// Making a formatter is slow, so each one is made once.
const numbers = new Intl.NumberFormat();
const days = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short", year: "numeric" });
const times = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });
const alphabet = new Intl.Collator();
const format = (formatter, iso) => { const date = new Date(iso); return isNaN(date) ? String(date) : formatter.format(date); };

export function countBy(items, pick) {
  const counts = new Map();
  const add = (key) => counts.set(key, (counts.get(key) || 0) + 1);
  for (const item of items) {
    const found = pick(item);
    if (Array.isArray(found)) found.forEach(add); else if (found !== undefined && found !== null) add(found);
  }
  return [...counts].sort((a, b) => b[1] - a[1] || alphabet.compare(String(a[0]), String(b[0])));
}

export const plural = (n, one, many = `${one}s`) => `${numbers.format(n)} ${n === 1 ? one : many}`;
export const dateText = (iso) => (iso ? format(days, iso) : "");
export const timeText = (iso) => format(times, iso);
export const wide = matchMedia("(min-width: 1200px)"); // the list and the reader fit side by side

const utf8 = new TextEncoder();
function fnv64(bytes, offset) {
  let h = offset;
  for (const byte of bytes) h = BigInt.asUintN(64, (h ^ BigInt(byte)) * 0x100000001b3n);
  return h.toString(16).padStart(16, "0");
}
// Matches radar/vectors.py vector_id() so >64-byte job ids map cleanly back from Vectorize.
export function vectorId(id) {
  const raw = utf8.encode(id);
  if (raw.length <= 64) return id;
  const salted = new Uint8Array(raw.length + 1);
  salted.set(raw);
  return `~${fnv64(raw, 0xcbf29ce484222325n)}${fnv64(salted, 0x84222325cbf29ce4n)}`;
}

// ---------------------------------------------------------------- currency

export const CURRENCIES = { USD: "US dollars", INR: "Indian rupees", SGD: "Singapore dollars" };
const SIGN = { USD: "$", INR: "₹", SGD: "S$" };
let rates = { USD: 1 }; // units for one US dollar, from config/fx.json
let chosen = store.get("jr.currency", "USD");
if (!Object.hasOwn(CURRENCIES, chosen)) chosen = "USD";
const listeners = [];

export const currency = () => chosen;
export const setRates = (table) => { rates = { ...table, USD: 1 }; };
export const onCurrency = (listener) => listeners.push(listener);
export function setCurrency(code) {
  chosen = code;
  store.set("jr.currency", code);
  for (const listener of listeners) listener(code);
}

export const convert = (amount, from, to = chosen) => (rates[from] && rates[to] ? (amount / rates[from]) * rates[to] : null);

// Short amounts in the chosen currency: 150000 dollars is "$150K", "₹1.39Cr" or "S$195K".
export function short(amount, code = chosen) {
  const cut = (n, digits) => +n.toFixed(digits);
  const n = Math.abs(amount);
  const text = code === "INR" ? (n >= 1e7 ? `${cut(n / 1e7, 2)}Cr` : n >= 1e5 ? `${cut(n / 1e5, 1)}L` : cut(n, 0).toLocaleString())
    : n >= 1e6 ? `${cut(n / 1e6, 2)}M` : n >= 1e3 ? `${cut(n / 1e3, 0)}K` : cut(n, 0).toLocaleString();
  return `${amount < 0 ? "-" : ""}${SIGN[code]}${text}`;
}
export const money = (usd) => short(convert(usd, "USD") ?? usd, rates[chosen] ? chosen : "USD");

// ---------------------------------------------------------------- tooltip

function openTip(x, y, bottom, gap, cls, ...content) {
  const tip = $("tip");
  tip.className = cls;
  tip.replaceChildren(...content);
  tip.hidden = false;
  const above = y - tip.offsetHeight - gap;
  tip.style.left = `${Math.max(6, Math.min(x + 12, innerWidth - tip.offsetWidth - 8))}px`;
  tip.style.top = `${above < 6 ? bottom + gap : above}px`;
}
export function showTip(event, title, lines = []) {
  const box = event.currentTarget.getBoundingClientRect();
  const x = event.clientX || box.left + box.width / 2, y = event.clientY || box.top;
  openTip(x, y, Math.max(y, box.bottom), 10, "", el("b", {}, title), ...lines.map((line) => el("div", {}, line)));
}
// A larger block next to a whole row, which stays readable itself.
export function showCard(row, x, ...content) {
  const box = row.getBoundingClientRect();
  openTip(x ?? box.left + 12, box.top, box.bottom, 4, "card", ...content);
}
export const hideTip = () => { $("tip").hidden = true; };
export const tipEvents = (title, lines) => ({
  tabIndex: 0, onpointermove: (e) => showTip(e, title, lines), onpointerleave: hideTip, onfocus: (e) => showTip(e, title, lines), onblur: hideTip,
});
