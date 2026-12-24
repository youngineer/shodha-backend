// Runs the Worker in Cloudflare's own runtime, with the settings from wrangler.jsonc and a tiny page instead of _site.
import assert from "node:assert/strict";
import { cpSync, mkdtempSync, mkdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, before, test } from "node:test";
import { unstable_startWorker as startWorker } from "wrangler";

const PASSWORD = "a long test password";
const root = join(import.meta.dirname, "..");
const folder = mkdtempSync(join(tmpdir(), "shodha-worker-"));
let worker, locked, base;

async function start(password) {
  return startWorker({
    config: join(root, "wrangler.jsonc"),
    assets: join(folder, "page"),
    bindings: password ? { LOGIN_PASSWORD: { type: "secret_text", value: password } } : {},
    dev: { server: { port: 0 }, inspector: false, persist: false, logLevel: "error", watch: false },
  });
}

before(async () => {
  cpSync(join(root, "site"), join(folder, "page"), { recursive: true });
  mkdirSync(join(folder, "page", "data", "details"), { recursive: true });
  writeFileSync(join(folder, "page", "data", "jobs.json"), '{"jobs":[]}');
  writeFileSync(join(folder, "page", "data", "details", "imc.json"), "{}");
  [worker, locked] = await Promise.all([start(PASSWORD), start("short")]);
  base = (await worker.url).origin;
});
after(async () => {
  await Promise.all([worker?.dispose(), locked?.dispose()]);
  rmSync(folder, { recursive: true, force: true });
});

// Reads every answer to its end. Unread ones hold their connection, and stopping the worker then takes half a minute.
async function read(from, url, options) {
  const response = await from.fetch(url, options);
  const body = await response.arrayBuffer();
  return new Response(body.byteLength ? body : null, response);
}
const ask = (path, options = {}) => read(worker, new URL(path, base), { redirect: "manual", ...options });
const post = (path, body, headers = {}) => ask(path, { method: "POST", body, headers: { origin: base, ...headers } });
const tryPassword = (password, ip = "192.0.2.1", headers = {}) => post("/login", new URLSearchParams({ password }), { "cf-connecting-ip": ip, ...headers });
const signIn = async () => (await tryPassword(PASSWORD)).headers.get("set-cookie").split(";")[0];

test("nothing but the sign-in page is readable without signing in", async () => {
  for (const path of ["/data/jobs.json", "/data/details/imc.json", "/app.js", "/index.html", "/", "//data/jobs.json", "/fonts/../data/jobs.json",
    "/fonts/..%2fdata/jobs.json", "/style.css/../data/jobs.json", "/DATA/jobs.json", "/login/../data/jobs.json", "/api/marks", "/missing"]) {
    const response = await ask(path);
    assert.equal(response.status, 401, path);
    assert.equal(await response.text(), "Sign in first", path);
  }
  for (const path of ["/login", "/style.css", "/theme.js", "/favicon.svg", "/fonts/archivo-latin-standard-normal.woff2"]) assert.equal((await ask(path)).status, 200, path);
  const visit = await ask("/", { headers: { accept: "text/html" } });
  assert.equal(visit.status, 303);
  assert.equal(visit.headers.get("location"), "/login");
});

test("the right password opens everything", async () => {
  const response = await tryPassword(PASSWORD);
  assert.equal(response.status, 303);
  assert.equal(response.headers.get("location"), "/");
  const set = response.headers.get("set-cookie");
  for (const part of ["__Host-session=", "HttpOnly", "Secure", "SameSite=Lax", "Path=/"]) assert.ok(set.includes(part), part);
  const cookie = set.split(";")[0];
  const page = await ask("/", { headers: { cookie } });
  assert.equal(page.status, 200);
  assert.match(await page.text(), /id="jobs"/);
  assert.equal(page.headers.get("cache-control"), "private, no-cache");
  assert.match(page.headers.get("content-security-policy"), /frame-ancestors 'none'/);
  assert.equal((await ask("/data/jobs.json", { headers: { cookie } })).status, 200);
  assert.equal((await ask("/login", { headers: { cookie } })).headers.get("location"), "/");
});

test("made-up, changed and expired sessions are refused", async () => {
  const [name, value] = (await signIn()).split("=");
  const [end, signature] = value.split(".");
  const key = await crypto.subtle.importKey("raw", Buffer.from(PASSWORD), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const past = String(Math.floor(Date.now() / 1000) - 1);
  const expired = Buffer.from(await crypto.subtle.sign("HMAC", key, Buffer.from(`session:${past}`))).toString("hex");
  for (const bad of ["", "x", `${end}.${"0".repeat(64)}`, `${Number(end) + 1}.${signature}`, `${past}.${expired}`, `${end}.`, signature])
    assert.equal((await ask("/data/jobs.json", { headers: { cookie: `${name}=${bad}` } })).status, 401, bad);
});

test("five wrong passwords block that address only", async () => {
  for (let i = 0; i < 5; i++) assert.equal((await tryPassword("wrong", "198.51.100.7")).headers.get("location"), "/login?error=wrong");
  assert.equal((await tryPassword(PASSWORD, "198.51.100.7")).headers.get("location"), "/login?error=wait");
  assert.equal((await tryPassword(PASSWORD, "198.51.100.8")).headers.get("location"), "/");
  for (let i = 0; i < 5; i++) await tryPassword("wrong", `2001:db8:1:2::${i}`);
  assert.equal((await tryPassword(PASSWORD, "2001:db8:1:2:ffff::9")).headers.get("location"), "/login?error=wait");
  const together = await Promise.all(Array.from({ length: 12 }, () => tryPassword("wrong", "198.51.100.9")));
  assert.equal(together.filter((r) => r.headers.get("location") === "/login?error=wrong").length, 5);
  assert.match(await (await ask("/login?error=wait")).text(), /Wait 15 minutes/);
  assert.doesNotMatch(await (await ask("/login?error=<script>")).text(), /error=|<script>\W/);
});

test("marks are kept, changed and removed", async () => {
  const cookie = await signIn();
  const send = (body, headers = {}) => post("/api/marks", body, { cookie, "content-type": "application/json", ...headers });
  const change = async (changes) => (await (await send(JSON.stringify({ changes }))).json()).marks;
  assert.deepEqual(await change({ "greenhouse:imc:1": "saved", "a'b\"; DROP TABLE marks": "hidden", ["__proto__x"]: "applied" }),
    { "greenhouse:imc:1": "saved", "a'b\"; DROP TABLE marks": "hidden", ["__proto__x"]: "applied" });
  assert.deepEqual(await change({ "greenhouse:imc:1": "applied", "a'b\"; DROP TABLE marks": null, ["__proto__x"]: null }), { "greenhouse:imc:1": "applied" });
  assert.deepEqual((await (await ask("/api/marks", { headers: { cookie } })).json()).marks, { "greenhouse:imc:1": "applied" });
  for (const bad of ["", "{}", "[]", '{"changes":{"x":"starred"}}', '{"changes":{"":"saved"}}', `{"changes":{"${"x".repeat(301)}":"saved"}}`]) assert.equal((await send(bad)).status, 400, bad.slice(0, 40));
  const many = Object.fromEntries(Array.from({ length: 3000 }, (_, i) => [`job:${i}`, "hidden"]));
  assert.equal(Object.keys(await change(many)).length, 3001);
});

test("other sites can't sign in, change marks or sign out", async () => {
  const cookie = await signIn();
  const elsewhere = { origin: "https://example.com", "sec-fetch-site": "cross-site", cookie };
  assert.equal((await tryPassword(PASSWORD, "192.0.2.2", elsewhere)).status, 403);
  for (const path of ["/api/marks", "/logout"]) assert.equal((await post(path, "{}", elsewhere)).status, 403, path);
  assert.equal((await post("/api/marks", '{"changes":{"x":"saved"}}')).status, 401);
  assert.equal((await ask("/api/marks", { method: "DELETE", headers: { cookie, origin: base } })).status, 405);
  assert.match((await post("/logout", "", { cookie })).headers.get("set-cookie"), /__Host-session=; .*Max-Age=0/);
});

test("a missing or short password locks the page", async () => {
  for (const path of ["/", "/login", "/data/jobs.json"]) assert.equal((await read(locked, new URL(path, (await locked.url).origin))).status, 503, path);
});
