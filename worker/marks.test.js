// The page's marks on several devices, against the real Worker and its database. The last part clicks through the page itself and needs a Chromium browser.
import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import { cpSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, before, beforeEach, test } from "node:test";
import { setTimeout as sleep } from "node:timers/promises";
import { unstable_startWorker as startWorker } from "wrangler";
import { merge, setupMarks } from "../site/marks.js";

const PASSWORD = "a long test password";
const root = join(import.meta.dirname, "..");
const folder = mkdtempSync(join(tmpdir(), "shodha-marks-"));
const JOB = "greenhouse-imc:1";
let worker, base, cookie;

before(async () => {
  const data = join(folder, "page", "data");
  cpSync(join(root, "site"), join(folder, "page"), { recursive: true });
  mkdirSync(data, { recursive: true });
  const job = (n) => ({ id: `greenhouse-imc:${n}`, title: `Made-up job ${n}`, company: "Example", url: "https://example.com/", region: "Other", track: "Software", level: "Entry", visa: "Not stated", score: 50, first_seen: "2027-01-01T00:00:00Z", sources: ["greenhouse"], countries: [], for_me: true });
  writeFileSync(join(data, "jobs-index.json"), '{"generated_at":"2027-01-01T00:00:00Z","chunks":[{"file":"jobs-0.json","hash":"0","count":3,"for_me":true}]}');
  writeFileSync(join(data, "jobs-0.json"), JSON.stringify({ jobs: [1, 2, 3].map(job) }));
  // The same Worker, with a way to empty the account and to make it fail.
  const entry = join(folder, "entry.js");
  writeFileSync(entry, `
import inner, { Store as Real } from "${join(root, "worker", "index.js").replaceAll("\\", "/")}";
export class Store extends Real { wipe() { this.sql.exec("DELETE FROM marks"); this.sql.exec("DELETE FROM changed"); } old(id, mark) { this.sql.exec("INSERT INTO marks (id, mark) VALUES (?, ?)", id, mark); } }
let down = false;
export default { async fetch(request, env) {
  const url = new URL(request.url), store = env.STORE.get(env.STORE.idFromName("me"));
  if (url.pathname === "/__wipe") { down = false; await store.wipe(); return new Response("ok"); }
  if (url.pathname === "/__old") { await store.old(url.searchParams.get("id"), "saved"); return new Response("ok"); }
  if (url.pathname === "/__down") { down = url.search === "?1"; return new Response("ok"); }
  if (down && url.pathname === "/api/marks") return new Response("down", { status: 500 });
  return inner.fetch(request, env);
} };`);
  worker = await startWorker({ config: join(root, "wrangler.jsonc"), entrypoint: entry, assets: join(folder, "page"), bindings: { LOGIN_PASSWORD: { type: "secret_text", value: PASSWORD } },
    dev: { server: { port: 0 }, inspector: false, persist: false, logLevel: "error", watch: false, remote: false } });
  base = (await worker.url).origin;
  const signedIn = await ask("/login", { method: "POST", body: new URLSearchParams({ password: PASSWORD }), headers: { origin: base }, redirect: "manual" });
  cookie = signedIn.headers.get("set-cookie").split(";")[0];
});
after(async () => { await worker?.dispose(); rmSync(folder, { recursive: true, force: true }); });
beforeEach(() => ask("/__wipe"));

async function ask(path, options) {
  const response = await worker.fetch(new URL(path, base), options);
  const body = await response.arrayBuffer();
  return new Response(body.byteLength ? body : null, response);
}
const account = async () => (await ask("/api/marks", { headers: { cookie } })).json();
const post = (body) => ask("/api/marks", { method: "POST", headers: { cookie, origin: base }, body: JSON.stringify(body) });

// A browser with its own storage and its own clock, which can be wrong or offline.
function device(stored = {}, { clock = 0 } = {}) {
  const box = new Map(Object.entries(stored).map(([k, v]) => [k, JSON.stringify(v)]));
  const d = { offline: false, signIns: 0, clock, box };
  const store = { get: (k, fallback) => (box.has(k) ? JSON.parse(box.get(k)) : fallback), set(k, v) { box.set(k, JSON.stringify(v)); return true; }, remove: (k) => box.delete(k) };
  d.open = () => setupMarks({
    store, onMarks() {}, onSync() {}, signIn() { d.signIns += 1; }, now: () => Date.now() + d.clock,
    async request(path, options) {
      if (d.offline) throw new TypeError("offline");
      await d.hold;
      return ask(`/${path}`, { ...options, headers: { ...options.headers, cookie: d.cookie ?? cookie, origin: base } });
    },
  });
  d.marks = d.open();
  d.kept = () => JSON.parse(box.get("jr.marks") ?? "{}");
  return d;
}

test("an empty account does not replace the marks in a browser", async () => {
  const mine = { a: "saved", b: "applied", c: "hidden" };
  const d = device({ "jr.marks": mine });
  for (let i = 0; i < 2; i++) { // the same again after a reload
    await d.marks.settle();
    assert.deepEqual(d.marks.all(), mine);
    assert.deepEqual(d.kept(), mine);
    assert.deepEqual(d.marks.missing(), mine);
    d.marks = d.open();
  }
  assert.deepEqual(await account(), { marks: {}, removed: [] }, "nothing is uploaded without asking");
});

test("an account that has only some of the marks does not replace the others", async () => {
  await post({ changes: { a: "applied", z: "saved" } });
  const d = device({ "jr.marks": { a: "saved", b: "hidden" } });
  await d.marks.settle();
  assert.deepEqual(d.marks.all(), { a: "applied", z: "saved", b: "hidden" });
  assert.deepEqual(d.marks.missing(), { b: "hidden" });
});

test("upload puts them in the account, and only them", async () => {
  const d = device({ "jr.marks": { a: "saved", b: "applied", c: "hidden" } });
  await d.marks.settle();
  await post({ changes: { a: "hidden", b: "saved" } }); // another device was faster
  await post({ changes: { b: null } });
  assert.equal(await d.marks.upload(), 1);
  assert.deepEqual(await account(), { marks: { a: "hidden", c: "hidden" }, removed: ["b"] });
  assert.deepEqual(d.marks.all(), { a: "hidden", c: "hidden" });
  assert.deepEqual(d.marks.missing(), {});
});

test("an upload that fails changes nothing and can be tried again", async () => {
  const d = device({ "jr.marks": { a: "saved" } });
  await d.marks.settle();
  d.offline = true;
  assert.equal(await d.marks.upload(), null);
  assert.deepEqual(d.kept(), { a: "saved" });
  assert.deepEqual(d.marks.missing(), { a: "saved" });
  d.offline = false;
  assert.equal(await d.marks.upload(), 1);
});

test("discard removes them here only, and can be undone", async () => {
  await post({ changes: { z: "saved" } });
  const d = device({ "jr.marks": { a: "saved", z: "saved" } });
  await d.marks.settle();
  const undo = d.marks.discard();
  assert.deepEqual(d.kept(), { z: "saved" });
  undo();
  assert.deepEqual(d.marks.missing(), { a: "saved" });
  d.marks.discard();
  await d.marks.settle();
  assert.deepEqual(d.marks.all(), { z: "saved" });
  assert.deepEqual(d.marks.missing(), {});
  assert.deepEqual(await account(), { marks: { z: "saved" }, removed: [] });
});

test("a removed mark does not come back from another device, even when it was the only one", async () => {
  const [laptop, phone] = [device(), device()];
  laptop.marks.save({ a: "applied" });
  await laptop.marks.settle();
  await phone.marks.settle();
  assert.deepEqual(phone.marks.all(), { a: "applied" });
  laptop.marks.save({ a: null });
  await laptop.marks.settle();
  await phone.marks.settle();
  assert.deepEqual(phone.marks.all(), {});
  assert.deepEqual(phone.marks.missing(), {}, "and there is no question about it");
  assert.deepEqual(await account(), { marks: {}, removed: ["a"] });
  phone.marks.save({ a: "saved" }); // marked again on purpose
  await phone.marks.settle();
  await laptop.marks.settle();
  assert.deepEqual(laptop.marks.all(), { a: "saved" });
});

test("the newest change counts, whichever device is online first and whatever its clock says", async () => {
  for (const [first, second] of [[0, 0], [86400000, -86400000], [-86400000, 86400000]]) {
    await ask("/__wipe");
    const [laptop, phone] = [device({}, { clock: first }), device({}, { clock: second })];
    phone.offline = true;
    phone.marks.save({ a: "applied", b: "saved" });
    await phone.marks.settle();
    await sleep(30);
    laptop.marks.save({ a: null });
    await laptop.marks.settle();
    await sleep(30);
    phone.marks.save({ b: "hidden" });
    phone.offline = false;
    await phone.marks.settle();
    assert.deepEqual(phone.marks.all(), { b: "hidden" });
    assert.deepEqual(await account(), { marks: { b: "hidden" }, removed: ["a"] });
  }
});

test("marks of the version before this one keep working", async () => {
  await ask("/__old?id=a");
  const d = device({ "jr.marks": { a: "applied", b: "saved" }, "jr.unsent": { a: "applied", b: "saved", c: null } }); // unsent without a time
  await d.marks.settle();
  assert.deepEqual((await account()).marks, { a: "applied", b: "saved" });
  await post({ changes: { b: null } }); // without ages, as setu and an old tab send it
  const late = device({ "jr.marks": { b: "saved" }, "jr.unsent": { b: "saved" } });
  await late.marks.settle();
  assert.deepEqual((await account()).marks, { a: "applied" });
  // An old Worker sends no "removed". Then it asks instead of guessing.
  assert.deepEqual(merge({ mine: { x: "saved" }, unsent: {}, saved: {}, removed: undefined }).missing, { x: "saved" });
});

test("a failed sync is reported and keeps the marks, also over a reload", async () => {
  const d = device();
  for (const fail of [() => { d.offline = true; }, () => { d.offline = false; return ask("/__down?1"); }]) {
    await fail();
    d.marks.save({ a: "applied" });
    await d.marks.settle();
    assert.equal(d.marks.failed(), true);
    assert.equal(d.marks.unsentCount(), 1);
    d.marks = d.open();
  }
  assert.deepEqual(d.marks.all(), { a: "applied" });
  await ask("/__down?0");
  await d.marks.settle();
  assert.equal(d.marks.failed(), false);
  assert.equal(d.marks.unsentCount(), 0);
  assert.deepEqual((await account()).marks, { a: "applied" });
});

test("a sign-in that ran out loses nothing", async () => {
  const d = device();
  d.cookie = "x=y";
  d.marks.save({ a: "saved" });
  await d.marks.settle();
  assert.ok(d.signIns > 0);
  assert.equal(d.marks.unsentCount(), 1);
  assert.deepEqual(d.kept(), { a: "saved" });
});

test("waiting for a sync that is already under way comes to an end", async () => { // sign-out used to go round for ever here
  const d = device();
  let requests = 0;
  const { box } = d;
  const marks = setupMarks({ store: { get: (k, fallback) => (box.has(k) ? JSON.parse(box.get(k)) : fallback), set: () => true }, onMarks() {}, onSync() {}, signIn() {}, async request() { requests += 1; if (requests > 20) throw new Error("no end"); return Response.json({ marks: {}, removed: [] }); } });
  marks.sync();
  await marks.settle();
  assert.ok(requests <= 2, `${requests} requests`);
});

test("two tabs of one browser do not lose each other's marks", async () => {
  const d = device();
  const other = d.open();
  d.offline = true;
  d.marks.save({ a: "saved" });
  other.save({ b: "hidden" });
  await Promise.all([d.marks.settle(), other.settle()]);
  assert.equal(d.marks.unsentCount(), 2);
  d.offline = false;
  await d.marks.settle();
  await other.settle();
  assert.deepEqual((await account()).marks, { a: "saved", b: "hidden" });
  assert.deepEqual(other.all(), { a: "saved", b: "hidden" });
  // An answer from before the other tab's mark must not raise a question about it.
  let go;
  d.hold = new Promise((resolve) => { go = resolve; });
  const waiting = d.marks.settle();
  d.box.set("jr.marks", JSON.stringify({ a: "saved", b: "hidden", c: "saved" }));
  await post({ changes: { c: "saved" } });
  go();
  await waiting;
  assert.deepEqual(d.marks.missing(), {});
  assert.deepEqual(d.marks.all(), { a: "saved", b: "hidden", c: "saved" });
});

test("made-up additions and ages are refused", async () => {
  for (const bad of [{ add: { a: null } }, { add: { a: "starred" } }, { add: { "": "saved" } }, { add: { ["x".repeat(301)]: "saved" } }, { ages: { a: -1 } }, { ages: { a: "1" } }, { ages: { a: null } }])
    assert.equal((await post({ changes: {}, ...bad })).status, 400, JSON.stringify(bad).slice(0, 40));
  assert.deepEqual(await account(), { marks: {}, removed: [] });
});

// ---------------------------------------------------------------- in the page

const browser = [process.env.BROWSER_PATH, "chromium", "chromium-browser", "google-chrome", "google-chrome-stable", "brave", "brave-origin"].find((name) => name && !spawnSync(name, ["--version"]).error);

async function openBrowser(t) {
  const profile = mkdtempSync(join(tmpdir(), "shodha-browser-"));
  const downloads = join(profile, "downloads");
  const child = spawn(browser, ["--headless=new", "--remote-debugging-port=0", `--user-data-dir=${profile}`, "--no-first-run", "--disable-background-networking", "about:blank"], { stdio: ["ignore", "ignore", "pipe"] });
  let socket;
  t.after(async () => {
    const gone = new Promise((resolve) => { child.once("close", resolve); });
    if (socket) socket.send(JSON.stringify({ id: 0, method: "Browser.close" })); else child.kill(); // some browsers start through a script, and a signal would only stop that
    await gone;
    rmSync(profile, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 });
  });
  const port = await new Promise((resolve, reject) => {
    let log = "";
    child.stderr.on("data", (part) => { log += part; const found = /ws:\/\/[^:]+:(\d+)\//.exec(log); if (found) resolve(found[1]); });
    child.once("exit", () => reject(new Error(log)));
  });
  let target;
  while (!target) { target = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find((x) => x.type === "page"); if (!target) await sleep(50); }
  socket = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve) => { socket.onopen = resolve; });
  const waiting = new Map();
  let last = 0;
  socket.onmessage = ({ data }) => { const { id, result, error } = JSON.parse(data); waiting.get(id)?.(error ? { error } : result); waiting.delete(id); };
  const call = (method, params = {}) => new Promise((resolve) => { waiting.set(++last, resolve); socket.send(JSON.stringify({ id: last, method, params })); });
  const run = async (expression) => {
    const { result, exceptionDetails } = await call("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
    if (exceptionDetails) throw new Error(exceptionDetails.exception?.description ?? exceptionDetails.text);
    return result?.value;
  };
  const until = async (expression) => {
    for (let i = 0; i < 100; i++) { if (await run(expression).catch(() => false)) return; await sleep(100); }
    throw new Error(`Never true: ${expression}\n${await run("document.body.innerText.slice(0, 600)")}`);
  };
  const go = async (path) => { await call("Page.navigate", { url: new URL(path, base).href }); await sleep(150); await until("document.readyState === 'complete'"); };
  await call("Page.enable");
  await call("Emulation.setDeviceMetricsOverride", { width: 1300, height: 800, deviceScaleFactor: 1, mobile: false });
  await call("Browser.setDownloadBehavior", { behavior: "allow", downloadPath: downloads });
  const [name, value] = cookie.split("=");
  await call("Network.setCookie", { url: base, name, value, path: "/", secure: true, httpOnly: true });
  return { call, run, until, go, downloads, click: (id) => run(`document.getElementById("${id}").click()`), text: (id) => run(`document.getElementById("${id}").innerText`), opened: (id) => run(`document.getElementById("${id}").open`) };
}

test("the page asks, warns and exports", { skip: !browser && "no Chromium browser found" }, async (t) => {
  const page = await openBrowser(t);
  const shot = async (name) => { if (process.env.SHOTS) writeFileSync(join(process.env.SHOTS, `${name}.png`), Buffer.from((await page.call("Page.captureScreenshot")).data, "base64")); };
  const load = async (marks) => {
    await page.go("/theme.js"); // the same address without the page's own code
    await page.run(`localStorage.clear(); localStorage.setItem("jr.marks", ${JSON.stringify(JSON.stringify(marks))})`);
    await page.go("/");
    await page.until("document.getElementById('load-state').hidden");
  };
  const stored = () => page.run("JSON.parse(localStorage.getItem('jr.marks'))");

  await t.test("a question for marks the account does not have, and upload", async () => {
    await load({ [JOB]: "applied", "greenhouse-imc:2": "hidden" });
    await page.until("document.getElementById('missing-dialog').open");
    assert.match(await page.text("missing-text"), /^2 marks in this browser are not in your account: 1 Applied, 1 Hidden\./);
    await shot("missing");
    assert.deepEqual(await stored(), { [JOB]: "applied", "greenhouse-imc:2": "hidden" });
    await page.run("document.querySelector('#missing-dialog [data-close]').click()");
    assert.match(await page.text("sync"), /2 marks only in this browser\s*Decide/);
    await shot("decide");
    await page.run("document.querySelector('#sync button').click()");
    await page.click("missing-upload");
    await page.until("!document.getElementById('missing-dialog').open");
    assert.deepEqual((await account()).marks, { [JOB]: "applied", "greenhouse-imc:2": "hidden" });
    assert.equal(await page.text("sync"), "");
  });

  await t.test("discard, with undo", async () => {
    await ask("/__wipe");
    await load({ [JOB]: "saved" });
    await page.until("document.getElementById('missing-dialog').open");
    await page.click("missing-discard");
    assert.deepEqual(await stored(), {});
    await page.run("document.querySelector('#toast button').click()");
    assert.deepEqual(await stored(), { [JOB]: "saved" });
  });

  await t.test("a message when a mark is not saved, and a warning before signing out", async () => {
    await ask("/__wipe");
    await load({});
    await ask("/__down?1");
    await page.run("document.querySelector('[data-mark=saved]').click()");
    await page.until("/1 mark not synced/.test(document.getElementById('sync').innerText)");
    assert.match(await page.text("toast"), /Not saved to your account: 1 mark\.[^]*Undo/);
    await shot("failed");
    await page.click("sign-out");
    await page.until("document.getElementById('leave-dialog').open");
    assert.match(await page.text("leave-text"), /1 change to your marks has not been sent/);
    await shot("leave");
    await page.run("document.querySelector('#leave-dialog [data-close]').click()");
    assert.equal(await page.run("location.pathname"), "/");
    assert.equal(Object.keys(await stored()).length, 1);
    await ask("/__down?0");
    await page.run("document.querySelector('#sync button').click()");
    await page.until("document.getElementById('sync').innerText === ''");
    assert.equal(Object.keys((await account()).marks).length, 1);
  });

  await t.test("the export button saves every mark, in the form Import reads", async () => {
    await page.click("marks-export-foot");
    let files = [];
    for (let i = 0; i < 50 && !files.includes("job-radar-marks.json"); i++) { await sleep(100); try { files = readdirSync(page.downloads); } catch { /* not there yet */ } }
    assert.deepEqual(JSON.parse(readFileSync(join(page.downloads, "job-radar-marks.json"), "utf8")).marks, await stored());
  });

  await t.test("a phone shows the messages too", async () => {
    await page.call("Emulation.setDeviceMetricsOverride", { width: 360, height: 740, deviceScaleFactor: 2, mobile: true });
    await ask("/__wipe");
    await load({ [JOB]: "saved" });
    await page.until("document.getElementById('missing-dialog').open");
    await shot("phone-missing");
    await page.run("document.querySelector('#missing-dialog [data-close]').click()");
    assert.ok(await page.run("(() => { const b = document.querySelector('#sync button').getBoundingClientRect(); return b.width > 0 && b.right <= innerWidth; })()"));
    await shot("phone-decide");
  });

  await t.test("signing out asks nothing when the account has everything", async () => {
    await page.click("sign-out");
    await page.until("document.getElementById('leave-dialog')?.open");
    await page.run("document.querySelector('#leave-dialog [data-close]').click()");
    await page.run("document.querySelector('#sync button').click()");
    await page.click("missing-upload");
    await page.until("!document.getElementById('missing-dialog').open");
    await page.click("sign-out");
    await page.until("location.pathname === '/login'");
    assert.equal(await page.run("localStorage.getItem('jr.marks')"), null);
  });
});
