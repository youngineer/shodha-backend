// Runs the Worker in Cloudflare's own runtime, with the settings from wrangler.jsonc and a tiny page instead of _site.
import assert from "node:assert/strict";
import { cpSync, mkdtempSync, mkdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, before, test } from "node:test";
import { getPlatformProxy, unstable_readConfig as readConfig, unstable_startWorker as startWorker } from "wrangler";

const PASSWORD = "a long test password";
const root = join(import.meta.dirname, "..");
const folder = mkdtempSync(join(tmpdir(), "shodha-worker-"));
const HASH = "0123456789abcdef".repeat(4);
const PDF = Buffer.from("%PDF-1.4\nmade up for this test\n%%EOF\n");
let worker, locked, broken, semanticWorker, base;

async function start(password, { bindings = {}, persist = false, logLevel = "error", main } = {}) {
  const opts = {
    config: join(root, "wrangler.jsonc"),
    assets: join(folder, "page"),
    bindings: { LOGIN_PASSWORD: { type: "secret_text", value: password }, ...bindings },
    dev: { server: { port: 0 }, inspector: false, persist, logLevel, watch: false, remote: false },
  };
  if (main) opts.entrypoint = main;
  return startWorker(opts);
}

// Fills Cloudflare's local R2 simulation. The Worker itself can't write to the bucket. startWorker adds v3 to its folder, this does not.
async function storePdf(state) {
  const { r2_buckets, compatibility_date } = readConfig({ config: join(root, "wrangler.jsonc") });
  const configPath = join(folder, "wrangler.json");
  writeFileSync(configPath, JSON.stringify({ name: "seed", compatibility_date, r2_buckets }));
  const { env, dispose } = await getPlatformProxy({ configPath, persist: { path: join(state, "v3") }, remoteBindings: false });
  await env.PDFS.put(`pdfs/${HASH}.pdf`, PDF);
  await env.PDFS.put("secret.txt", "not a PDF");
  await dispose();
}

before(async () => {
  cpSync(join(root, "site"), join(folder, "page"), { recursive: true });
  mkdirSync(join(folder, "page", "data", "details"), { recursive: true });
  writeFileSync(join(folder, "page", "data", "jobs-index.json"), '{"chunks":[{"file":"jobs-0.json","hash":"000000000000","count":0,"for_me":true}]}');
  writeFileSync(join(folder, "page", "data", "jobs-0.json"), '{"jobs":[]}');
  writeFileSync(join(folder, "page", "data", "details", "imc.json"), "{}");
  writeFileSync(join(folder, "page", "data", "applications.json"), '{"applications":[]}');
  const state = join(folder, "state");
  await storePdf(state);
  // A binding without get and head, so every read of the bucket fails. The runtime would print each failure, hence no log.
  const noBucket = { PDFS: { type: "fetcher", fetcher: () => new Response("") } };
  // Wrapper Worker running inside workerd with mock AI + Vectorize bindings so /api/search, caching, and error paths are tested end to end.
  const workerModule = join(root, "worker", "index.js").replaceAll("\\", "/");
  const mockEntry = join(folder, "mock-search-worker.js");
  writeFileSync(mockEntry, `
import inner, { Store } from "${workerModule}";
export { Store };
const stats = { aiCalls: 0, vecCalls: 0, lastTopK: null, failNext: false };
const mockAI = {
  async run(model, input) {
    stats.aiCalls += 1;
    if (stats.failNext) { stats.failNext = false; throw new Error("quota exceeded"); }
    if (model !== "@cf/baai/bge-small-en-v1.5" || !Array.isArray(input?.text)) throw new Error("bad model");
    return { data: [[0.25, 0.5, 0.75]] };
  },
};
const mockVec = {
  async query(vector, opts) {
    stats.vecCalls += 1;
    stats.lastTopK = opts?.topK ?? null;
    if (opts?.returnMetadata !== "none") throw new Error("unexpected metadata mode");
    return { matches: [{ id: "greenhouse-imc:1", score: 0.91234 }, { id: "greenhouse-imc:2", score: 0.801 }] };
  },
};
export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === "/__test_stats") return Response.json(stats);
    if (url.pathname === "/__test_fail_next") { stats.failNext = true; return Response.json({ ok: true }); }
    return inner.fetch(request, { ...env, AI: mockAI, VECTORIZE: mockVec });
  },
};
`);
  [worker, locked, broken, semanticWorker] = await Promise.all([
    start(PASSWORD, { persist: state }),
    start("short"),
    start(PASSWORD, { bindings: noBucket, logLevel: "none" }),
    start(PASSWORD, { main: mockEntry }),
  ]);
  base = (await worker.url).origin;
});
after(async () => {
  await Promise.all([worker?.dispose(), locked?.dispose(), broken?.dispose(), semanticWorker?.dispose()]);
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
  for (const path of ["/data/jobs-index.json", "/data/jobs-0.json", "/data/details/imc.json", "/app.js", "/index.html", "/", "//data/jobs-index.json", "/fonts/../data/jobs-index.json",
    "/fonts/..%2fdata/jobs-index.json", "/style.css/../data/jobs-index.json", "/DATA/jobs-index.json", "/login/../data/jobs-index.json", "/api/marks", "/missing"]) {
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
  assert.equal((await ask("/data/jobs-index.json", { headers: { cookie } })).status, 200);
  assert.equal((await ask("/data/jobs-0.json", { headers: { cookie } })).status, 200);
  assert.equal((await ask("/login", { headers: { cookie } })).headers.get("location"), "/");
});

test("made-up, changed and expired sessions are refused", async () => {
  const [name, value] = (await signIn()).split("=");
  const [end, signature] = value.split(".");
  const key = await crypto.subtle.importKey("raw", Buffer.from(PASSWORD), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const past = String(Math.floor(Date.now() / 1000) - 1);
  const expired = Buffer.from(await crypto.subtle.sign("HMAC", key, Buffer.from(`session:${past}`))).toString("hex");
  for (const bad of ["", "x", `${end}.${"0".repeat(64)}`, `${Number(end) + 1}.${signature}`, `${past}.${expired}`, `${end}.`, signature])
    assert.equal((await ask("/data/jobs-index.json", { headers: { cookie: `${name}=${bad}` } })).status, 401, bad);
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
  for (const path of ["/", "/login", "/data/jobs-index.json", "/data/jobs-0.json"]) assert.equal((await read(locked, new URL(path, (await locked.url).origin))).status, 503, path);
});

test("application data is not readable without signing in", async () => {
  for (const path of ["/data/applications.json", `/api/pdfs/${HASH}`, `/api/pdfs/${HASH}?download=1`, `/api/pdfs/${"0".repeat(64)}`, "/api/pdfs/x"])
    for (const method of ["GET", "HEAD"]) assert.equal((await ask(path, { method })).status, 401, `${method} ${path}`);
  assert.equal(await (await ask(`/api/pdfs/${HASH}`)).text(), "Sign in first");
});

test("a saved PDF opens in the browser or downloads", async () => {
  const cookie = await signIn();
  const get = (path, method = "GET") => ask(path, { method, headers: { cookie } });
  const shown = await get(`/api/pdfs/${HASH}`);
  assert.deepEqual(Buffer.from(await shown.arrayBuffer()), PDF);
  const head = await get(`/api/pdfs/${HASH}`, "HEAD");
  assert.equal((await head.arrayBuffer()).byteLength, 0);
  for (const response of [shown, head]) {
    assert.equal(response.status, 200);
    assert.equal(response.headers.get("content-type"), "application/pdf");
    assert.equal(response.headers.get("content-length"), String(PDF.length));
    assert.equal(response.headers.get("content-disposition"), 'inline; filename="application-0123456789ab.pdf"');
    assert.equal(response.headers.get("cache-control"), "private, no-cache");
    assert.match(response.headers.get("content-security-policy"), /frame-ancestors 'none'/);
    assert.equal(response.headers.get("referrer-policy"), "same-origin");
    assert.equal(response.headers.get("strict-transport-security"), "max-age=31536000");
    assert.equal(response.headers.get("x-content-type-options"), "nosniff");
    assert.equal(response.headers.get("x-robots-tag"), "noindex, nofollow");
  }
  const download = await get(`/api/pdfs/${HASH}?download=1`);
  assert.equal(download.headers.get("content-disposition"), 'attachment; filename="application-0123456789ab.pdf"');
  assert.deepEqual(Buffer.from(await download.arrayBuffer()), PDF);
});

test("only a full lowercase hash finds a PDF", async () => {
  const cookie = await signIn();
  for (const bad of ["", HASH.toUpperCase(), HASH.slice(1), `${HASH}0`, `${HASH}.pdf`, `${HASH}/`, `${HASH}/x`, `x/${HASH}`, `${HASH}%0a`, "..%2fsecret.txt", "%2e%2e%2fsecret.txt", `pdfs%2f${HASH}.pdf`, "secret.txt"]) {
    const response = await ask(`/api/pdfs/${bad}`, { headers: { cookie } });
    assert.equal(response.status, 400, bad);
    assert.equal(await response.text(), "This is not a valid PDF address.", bad);
  }
});

test("a missing PDF and a failing bucket are told apart", async () => {
  const cookie = await signIn(); // the same password signs both Workers' sessions
  for (const [from, path, status, message] of [[worker, `/api/pdfs/${"0".repeat(64)}`, 404, /not in the storage/], [broken, `/api/pdfs/${HASH}`, 502, /did not answer/]]) {
    const url = new URL(path, (await from.url).origin);
    const response = await read(from, url, { headers: { cookie } });
    assert.equal(response.status, status);
    assert.match(response.headers.get("content-type"), /^text\/plain/);
    assert.match(await response.text(), message);
    assert.equal((await read(from, url, { method: "HEAD", headers: { cookie } })).status, status);
  }
});

test("PDFs can only be read", async () => {
  const cookie = await signIn();
  const path = `/api/pdfs/${HASH}`;
  assert.equal((await post(path, "x", { cookie })).status, 405);
  assert.equal((await post(path, "x")).status, 401);
  assert.equal((await post(path, "x", { cookie, origin: "https://example.com", "sec-fetch-site": "cross-site" })).status, 403);
  for (const method of ["PUT", "DELETE"]) assert.equal((await ask(path, { method, headers: { cookie, origin: base } })).status, 405, method);
});

test("semantic search is auth-gated, validates input, caches repeats, and falls back with 503", async () => {
  const semOrigin = (await semanticWorker.url).origin;
  const semAsk = (path, options = {}) => read(semanticWorker, new URL(path, semOrigin), { redirect: "manual", ...options });
  // Unauthenticated requests are always rejected with 401.
  for (const method of ["GET", "HEAD"]) {
    assert.equal((await ask("/api/search?q=fpga", { method })).status, 401);
    assert.equal((await semAsk("/api/search?q=fpga", { method })).status, 401);
  }

  const cookie = await signIn();
  // Non-GET methods are refused.
  assert.equal((await post("/api/search?q=fpga", "{}", { cookie })).status, 405);
  assert.equal((await ask("/api/search?q=fpga", { method: "HEAD", headers: { cookie } })).status, 405);

  // Input validation: empty or >200-char queries return 400.
  for (const bad of ["/api/search", "/api/search?q=", "/api/search?q=%20%20", `/api/search?q=${"a".repeat(201)}`]) {
    const res = await semAsk(bad, { headers: { cookie } });
    assert.equal(res.status, 400, bad);
  }

  // Mocked AI + Vectorize: formats results, clamps limit, and caches repeated normalized queries.
  const first = await semAsk("/api/search?q=FPGA%20Verilog&limit=250&v=2027-01-01", { headers: { cookie } });
  assert.equal(first.status, 200);
  assert.equal(first.headers.get("cache-control"), "private, no-cache");
  assert.deepEqual(await first.json(), {
    results: [{ id: "greenhouse-imc:1", score: 0.9123 }, { id: "greenhouse-imc:2", score: 0.801 }],
    cached: false,
    total: 2,
  });
  let stats = await (await semAsk("/__test_stats")).json();
  assert.equal(stats.aiCalls, 1);
  assert.equal(stats.vecCalls, 1);
  assert.equal(stats.lastTopK, 100); // clamped from 250 to 100

  // Repeat with different casing and extra whitespace hits cache with 0 extra AI/Vectorize calls.
  const repeat = await semAsk("/api/search?q=%20fpga%20%20verilog%20&limit=100&v=2027-01-01", { headers: { cookie } });
  assert.equal(repeat.status, 200);
  assert.deepEqual(await repeat.json(), {
    results: [{ id: "greenhouse-imc:1", score: 0.9123 }, { id: "greenhouse-imc:2", score: 0.801 }],
    cached: true,
    total: 2,
  });
  stats = await (await semAsk("/__test_stats")).json();
  assert.equal(stats.aiCalls, 1);
  assert.equal(stats.vecCalls, 1);

  // Version bump busts cache and clamps limit=0 -> 1.
  const bumped = await semAsk("/api/search?q=fpga%20verilog&limit=0&v=2027-01-02", { headers: { cookie } });
  assert.equal(bumped.status, 200);
  assert.equal((await bumped.json()).cached, false);
  stats = await (await semAsk("/__test_stats")).json();
  assert.equal(stats.aiCalls, 2);
  assert.equal(stats.lastTopK, 1);

  // When AI throws a quota error, returns clean 503 semantic_unavailable.
  await semAsk("/__test_fail_next");
  const failed = await semAsk("/api/search?q=asic%20verification", { headers: { cookie } });
  assert.equal(failed.status, 503);
  assert.deepEqual(await failed.json(), { error: "semantic_unavailable" });

  // When AI / Vectorize bindings are absent or local-only stubs, returns clean 503 semantic_unavailable.
  const unbound = await ask("/api/search?q=fpga", { headers: { cookie } });
  assert.equal(unbound.status, 503);
  assert.deepEqual(await unbound.json(), { error: "semantic_unavailable" });
});
