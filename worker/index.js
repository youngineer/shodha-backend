// The private door in front of the page. Every request comes through here first (run_worker_first in wrangler.jsonc).
// Without a valid sign-in only the sign-in page and its style, icon, theme script and fonts are served.
import { DurableObject } from "cloudflare:workers";

const COOKIE = "__Host-session";
const SESSION_SECONDS = 30 * 24 * 3600;
const MIN_PASSWORD = 12;
const TRIES = 5; // wrong passwords from one address
const TRIES_WINDOW = 15 * 60 * 1000;
const MARKS = new Set(["saved", "applied", "hidden"]);
const MAX_BODY = 2_000_000;
const MAX_CHANGES = 20_000;
const OPEN = /^\/(style\.css|theme\.js|favicon\.svg|fonts\/[\w-]+\.woff2)$/;
const PDF = /^\/api\/pdfs\/([0-9a-f]{64})$/;
const EMBED_MODEL = "@cf/baai/bge-small-en-v1.5";
const SEARCH_MAX_QUERY = 200;
const SEARCH_DEFAULT_LIMIT = 50;
const SEARCH_MAX_LIMIT = 100;
const SEARCH_CACHE_TTL = 900; // 15 minutes
const SEARCH_MEM_MAX = 200;
const searchMemCache = new Map(); // also caches on *.workers.dev where caches.default is a no-op
const CSP = "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'self'; frame-ancestors 'none'";
const MESSAGES = {
  wrong: "That password is not right. Try again.",
  wait: "Too many wrong passwords. Wait 15 minutes, then try again.",
};

const encoder = new TextEncoder();
const hex = (buffer) => [...new Uint8Array(buffer)].map((b) => b.toString(16).padStart(2, "0")).join("");

function hmacKey(password) {
  return crypto.subtle.importKey("raw", encoder.encode(password), { name: "HMAC", hash: "SHA-256" }, false, ["sign", "verify"]);
}

async function samePassword(given, expected) {
  const [a, b] = await Promise.all([given, expected].map((text) => crypto.subtle.digest("SHA-256", encoder.encode(text))));
  return crypto.subtle.timingSafeEqual(a, b);
}

// A session is its end time, signed with the password. A new password therefore signs every device out.
async function newSession(password) {
  const end = String(Math.floor(Date.now() / 1000) + SESSION_SECONDS);
  return `${end}.${hex(await crypto.subtle.sign("HMAC", await hmacKey(password), encoder.encode(`session:${end}`)))}`;
}

async function signedIn(request, password) {
  const value = (request.headers.get("cookie") || "").split(/;\s*/).find((c) => c.startsWith(`${COOKIE}=`))?.slice(COOKIE.length + 1);
  const [, end, signature] = /^(\d{1,12})\.([0-9a-f]{64})$/.exec(value || "") || [];
  if (!end || Number(end) * 1000 <= Date.now()) return false;
  return crypto.subtle.verify("HMAC", await hmacKey(password), Uint8Array.from(signature.match(/../g), (b) => parseInt(b, 16)), encoder.encode(`session:${end}`));
}

const cookie = (value, seconds) => `${COOKIE}=${value}; Path=/; Max-Age=${seconds}; HttpOnly; Secure; SameSite=Lax`;

// Browsers say where a request comes from. Anything that changes data has to come from this page.
const fromThisPage = (request, url) => request.headers.get("origin") === url.origin || request.headers.get("sec-fetch-site") === "same-origin";

// One IPv6 connection owns a whole /64, so those count as one address.
function caller(request) {
  const ip = request.headers.get("cf-connecting-ip") || "unknown";
  return ip.includes(":") ? ip.split(":").slice(0, 4).join(":") : ip;
}

const store = (env) => env.STORE.get(env.STORE.idFromName("me"));
const text = (body, status, headers = {}) => new Response(body, { status, headers: { "content-type": "text/plain; charset=utf-8", ...headers } });
const go = (path, headers = {}) => new Response(null, { status: 303, headers: { location: path, ...headers } });

async function loginPage(env, url) {
  const page = await env.ASSETS.fetch(new URL("/login", url));
  const reason = url.searchParams.get("error");
  const message = Object.hasOwn(MESSAGES, reason ?? "") ? MESSAGES[reason] : "";
  return new Response((await page.text()).replace("<!--message-->", message), { status: message ? 401 : 200, headers: { "content-type": "text/html; charset=utf-8" } });
}

async function login(request, env, url) {
  if (Number(request.headers.get("content-length") || 0) > 10_000) return text("Too large", 413);
  let given;
  try { given = (await request.formData()).get("password"); } catch { return text("Bad request", 400); }
  if (typeof given !== "string") return text("Bad request", 400);
  const who = caller(request);
  if (!(await store(env).mayTry(who))) return go("/login?error=wait");
  if (!(await samePassword(given, env.LOGIN_PASSWORD))) return go("/login?error=wrong");
  await store(env).forget(who);
  return go("/", { "set-cookie": cookie(await newSession(env.LOGIN_PASSWORD), SESSION_SECONDS) });
}

async function changeMarks(request, env) {
  if (Number(request.headers.get("content-length") || 0) > MAX_BODY) return text("Too large", 413);
  let changes, add, ages;
  try {
    const body = await request.json();
    [changes, add] = [Object.entries(body.changes), Object.entries(body.add ?? {})];
    ages = new Map(Object.entries(body.ages ?? {}));
  } catch { return text("Bad request", 400); }
  const named = ([id]) => id && id.length <= 300;
  if (changes.length + add.length > MAX_CHANGES || ![...changes, ...add].every(named)) return text("Bad request", 400);
  if (!changes.every(([, mark]) => mark === null || MARKS.has(mark)) || !add.every(([, mark]) => MARKS.has(mark))) return text("Bad request", 400);
  if (![...ages.values()].every((age) => Number.isFinite(age) && age >= 0)) return text("Bad request", 400);
  // setu sends no ages: its changes are made at that moment.
  return Response.json(await store(env).change(changes.map(([id, mark]) => [id, mark, ages.get(id) ?? 0]), add));
}

// The key is built from the checked hash, so no other file in the bucket can be asked for. The bucket is only ever read.
async function pdf(request, env, url) {
  const [, hash] = PDF.exec(url.pathname) || [];
  if (!hash) return text("This is not a valid PDF address.", 400);
  const key = `pdfs/${hash}.pdf`;
  let file;
  try { file = await (request.method === "HEAD" ? env.PDFS.head(key) : env.PDFS.get(key)); } catch { return text("The PDF storage did not answer. Try again in a minute.", 502); }
  if (!file) return text("This PDF is not in the storage.", 404);
  const place = url.searchParams.get("download") === "1" ? "attachment" : "inline";
  return new Response(file.body ?? null, { headers: { "content-type": "application/pdf", "content-length": String(file.size), "content-disposition": `${place}; filename="application-${hash.slice(0, 12)}.pdf"` } });
}

async function search(env, url) {
  const raw = (url.searchParams.get("q") || "").trim();
  if (!raw) return Response.json({ error: "missing_query" }, { status: 400 });
  if (raw.length > SEARCH_MAX_QUERY) return Response.json({ error: "query_too_long" }, { status: 400 });
  const rawLimit = url.searchParams.get("limit");
  const parsed = rawLimit === null || rawLimit === "" ? SEARCH_DEFAULT_LIMIT : Number(rawLimit);
  const limit = Number.isFinite(parsed) ? Math.min(SEARCH_MAX_LIMIT, Math.max(1, Math.trunc(parsed))) : SEARCH_DEFAULT_LIMIT;
  const ver = (url.searchParams.get("v") || "").replace(/[^a-zA-Z0-9._:-]/g, "").slice(0, 40);
  const norm = raw.toLowerCase().replace(/\s+/g, " ");

  const cacheUrl = new URL("/__cache/search", url.origin);
  cacheUrl.searchParams.set("q", norm);
  cacheUrl.searchParams.set("limit", String(limit));
  if (ver) cacheUrl.searchParams.set("v", ver);
  const cacheHref = cacheUrl.toString();
  const cacheKey = new Request(cacheHref, { method: "GET" });

  const mem = searchMemCache.get(cacheHref);
  if (mem && mem.expiresAt > Date.now()) {
    return Response.json({ results: mem.results, cached: true, total: mem.results.length });
  }
  if (mem) searchMemCache.delete(cacheHref);

  try {
    const hit = await caches.default.match(cacheKey);
    if (hit) {
      const payload = await hit.json();
      return Response.json({ results: payload.results, cached: true, total: payload.results.length });
    }
  } catch { /* cache unavailable in local runtime */ }

  if (!env.AI || typeof env.AI.run !== "function" || !env.VECTORIZE || typeof env.VECTORIZE.query !== "function") {
    return Response.json({ error: "semantic_unavailable" }, { status: 503 });
  }

  let results;
  try {
    const embedded = await env.AI.run(EMBED_MODEL, { text: [raw] });
    const vector = embedded?.data?.[0];
    if (!Array.isArray(vector) || vector.length === 0) return Response.json({ error: "semantic_unavailable" }, { status: 503 });
    const queried = await env.VECTORIZE.query(vector, { topK: limit, returnMetadata: "none" });
    results = (queried?.matches || []).map((m) => ({ id: m.id, score: Math.round((Number(m.score) || 0) * 10000) / 10000 }));
  } catch {
    return Response.json({ error: "semantic_unavailable" }, { status: 503 });
  }

  if (searchMemCache.size >= SEARCH_MEM_MAX) searchMemCache.delete(searchMemCache.keys().next().value);
  searchMemCache.set(cacheHref, { results, expiresAt: Date.now() + SEARCH_CACHE_TTL * 1000 });
  try {
    await caches.default.put(cacheKey, new Response(JSON.stringify({ results }), {
      headers: { "content-type": "application/json", "cache-control": `public, max-age=${SEARCH_CACHE_TTL}` },
    }));
  } catch { /* ignore cache write failures */ }

  return Response.json({ results, cached: false, total: results.length });
}

async function answer(request, env) {
  const url = new URL(request.url);
  const { pathname } = url;
  const reads = request.method === "GET" || request.method === "HEAD";
  if ((env.LOGIN_PASSWORD || "").length < MIN_PASSWORD) return text(`This page is locked: LOGIN_PASSWORD is missing or shorter than ${MIN_PASSWORD} characters.`, 503);
  if (!reads && request.method !== "POST") return text("Not allowed", 405);
  if (!reads && !fromThisPage(request, url)) return text("Not allowed", 403);
  if (reads && OPEN.test(pathname)) return env.ASSETS.fetch(request);
  if (!reads && pathname === "/login") return login(request, env, url);

  const inside = await signedIn(request, env.LOGIN_PASSWORD);
  if (reads && pathname === "/login") return inside ? go("/") : loginPage(env, url);
  if (!inside) return reads && request.headers.get("sec-fetch-mode") !== "cors" && (request.headers.get("accept") || "").includes("text/html") ? go("/login") : text("Sign in first", 401);

  if (!reads && pathname === "/logout") return new Response(null, { status: 204, headers: { "set-cookie": cookie("", 0) } });
  if (pathname === "/api/marks") return reads ? Response.json(await store(env).marks()) : changeMarks(request, env);
  if (pathname === "/api/search") return request.method === "GET" ? search(env, url) : text("Not allowed", 405);
  if (pathname.startsWith("/api/pdfs/")) return reads ? pdf(request, env, url) : text("Not allowed", 405);
  return reads ? env.ASSETS.fetch(request) : text("Not found", 404);
}

export default {
  async fetch(request, env) {
    const response = await answer(request, env);
    const out = new Response(response.body, response);
    out.headers.set("cache-control", "private, no-cache");
    out.headers.set("content-security-policy", CSP);
    out.headers.set("referrer-policy", "same-origin");
    out.headers.set("strict-transport-security", "max-age=31536000");
    out.headers.set("x-content-type-options", "nosniff");
    out.headers.set("x-robots-tag", "noindex, nofollow");
    return out;
  },
};

// One small database: the marks, and the wrong passwords of the last 15 minutes.
export class Store extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    this.sql = ctx.storage.sql;
    this.sql.exec("CREATE TABLE IF NOT EXISTS marks (id TEXT PRIMARY KEY, mark TEXT NOT NULL)");
    // When each mark was last set or removed. An id that is only here was removed, which other devices have to hear about.
    this.sql.exec("CREATE TABLE IF NOT EXISTS changed (id TEXT PRIMARY KEY, at INTEGER NOT NULL)");
    this.sql.exec("CREATE TABLE IF NOT EXISTS tries (who TEXT PRIMARY KEY, since INTEGER NOT NULL, count INTEGER NOT NULL)");
  }

  marks() {
    return {
      marks: Object.fromEntries(this.sql.exec("SELECT id, mark FROM marks").raw()),
      removed: [...this.sql.exec("SELECT id FROM changed WHERE id NOT IN (SELECT id FROM marks)").raw()].flat(),
    };
  }

  // changes: [id, mark or null, how many ms ago]. The newest change of a mark counts, whichever device is heard from first.
  // add: [id, mark], taken only when nothing is known about that job here.
  change(changes, add) {
    const now = Date.now();
    const when = (id) => this.sql.exec("SELECT at FROM changed WHERE id = ?", id).toArray()[0]?.at;
    const note = (id, at) => this.sql.exec("INSERT INTO changed (id, at) VALUES (?, ?) ON CONFLICT (id) DO UPDATE SET at = excluded.at", id, at);
    this.ctx.storage.transactionSync(() => {
      for (const [id, mark, age] of changes) {
        const at = Math.max(0, Math.floor(now - age));
        if (at < (when(id) ?? 0)) continue;
        note(id, at);
        if (mark === null) this.sql.exec("DELETE FROM marks WHERE id = ?", id);
        else this.sql.exec("INSERT INTO marks (id, mark) VALUES (?, ?) ON CONFLICT (id) DO UPDATE SET mark = excluded.mark", id, mark);
      }
      for (const [id, mark] of add) {
        if (when(id) !== undefined || this.sql.exec("SELECT 1 FROM marks WHERE id = ?", id).toArray().length) continue;
        this.sql.exec("INSERT INTO marks (id, mark) VALUES (?, ?)", id, mark);
        note(id, 0);
      }
    });
    return this.marks();
  }

  // Counted before the password is checked, so many tries at once can't slip through.
  mayTry(who) {
    this.sql.exec("DELETE FROM tries WHERE since < ?", Date.now() - TRIES_WINDOW);
    this.sql.exec("INSERT INTO tries (who, since, count) VALUES (?, ?, 1) ON CONFLICT (who) DO UPDATE SET count = count + 1", who, Date.now());
    return this.sql.exec("SELECT count FROM tries WHERE who = ?", who).one().count <= TRIES;
  }

  forget(who) {
    this.sql.exec("DELETE FROM tries WHERE who = ?", who);
  }
}
