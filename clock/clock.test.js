// The rules with a made-up GitHub, then the Worker itself in Cloudflare's own runtime.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { unstable_readConfig as readConfig, unstable_startWorker as startWorker } from "wrangler";
import { backup } from "./backup.js";
import clock from "./index.js";
import { expiry, slotBefore, startOnce } from "./start.js";

const at = (text) => Date.parse(text);
const SLOT = at("2027-01-01T12:17:00Z");
const config = join(import.meta.dirname, "wrangler.jsonc");

// answers: one entry per request to GitHub, a status, a number of runs as {runs}, or "down". The last one repeats.
function world(...answers) {
  const calls = [], told = [], slept = [];
  const fetch = async (url, init) => {
    if (url.startsWith("https://api.telegram.org/")) { told.push(JSON.parse(init.body).text); return new Response("{}", { status: world.telegram }); }
    calls.push({ kind: init.method === "POST" ? "start" : "look", url, init });
    const answer = answers.length > 1 ? answers.shift() : answers[0];
    if (answer === "down") throw new TypeError("network");
    if (typeof answer === "object" && "runs" in answer) return Response.json({ total_count: answer.runs });
    const { status, headers } = typeof answer === "object" ? answer : { status: answer };
    return new Response(status === 204 ? null : "{}", { status, headers });
  };
  return { calls, told, slept, fetch, sleep: async (ms) => { slept.push(ms); }, kinds: () => calls.map((x) => x.kind).join(" ") };
}
world.telegram = 200; // what the made-up Telegram answers
const start = (w) => startOnce({ repo: "o/r", token: "t0ken", since: SLOT, ...w });

test("starts a run once, and not when the slot has one", async () => {
  for (const ok of [200, 204]) {
    const w = world({ runs: 0 }, ok);
    assert.equal(await start(w), "started");
    assert.equal(w.kinds(), "look start");
    assert.match(decodeURIComponent(w.calls[0].url), /o\/r\/actions\/workflows\/radar\.yml\/runs\?per_page=1&created=>=2027-01-01T12:17:00Z$/);
    assert.deepEqual(JSON.parse(w.calls[1].init.body), { ref: "main" });
    assert.ok(w.calls.every((x) => x.init.headers.authorization === "Bearer t0ken" && x.init.headers["user-agent"]));
  }
  const w = world({ runs: 1 });
  assert.equal(await start(w), "running");
  assert.equal(w.kinds(), "look");
});

test("looks again before every retry, so a lost answer does not start two runs", async () => {
  const lost = world({ runs: 0 }, "down", { runs: 1 });
  assert.equal(await start(lost), "running");
  assert.equal(lost.kinds(), "look start look");
  const slow = world(502, { runs: 0 }, 503, { runs: 0 }, 200);
  assert.equal(await start(slow), "started");
  assert.equal(slow.kinds(), "look look start look start");
  assert.deepEqual(slow.slept, [30e3, 120e3]);
});

test("gives up at once when waiting does not help, and says why", async () => {
  for (const [status, words] of [[401, /expired or was revoked/], [403, /Actions: Read and write/], [404, /does not find/], [422, /not disabled/], [418, /HTTP 418/]]) {
    for (const answers of [[status], [{ runs: 0 }, status]]) {
      const w = world(...answers);
      await assert.rejects(start(w), words);
      assert.deepEqual(w.slept, []);
    }
  }
  for (const passing of [500, 429, "down", { status: 403, headers: { "retry-after": "60" } }, { status: 403, headers: { "x-ratelimit-remaining": "0" } }]) {
    const w = world(passing);
    await assert.rejects(start(w), /^Error: GitHub/);
    assert.equal(w.kinds(), "look look look");
  }
  await assert.rejects(startOnce({ repo: "o/r", since: SLOT }), /GITHUB_TOKEN is not set/);
});

test("reminds from 14 days before the date, and when there is no usable date", () => {
  const now = at("2027-03-17T06:17:00Z");
  assert.equal(expiry("2027-04-01", now), "");
  assert.match(expiry("2027-03-31", now), /expires in 14 days, on 2027-03-31/);
  assert.match(expiry("2027-03-18", now), /expires in 1 day, on/);
  assert.match(expiry("2027-03-17", now), /expires today/);
  assert.match(expiry("2027-03-01", now), /was due to expire on 2027-03-01/);
  for (const bad of [undefined, "", "31.03.2027", "2027-13-45"]) assert.match(expiry(bad, now), /not a date/);
});

test("the Worker tells Telegram about a failure and about the token, and its own log has no secret", async (t) => {
  const env = { REPO: "o/r", GITHUB_TOKEN: "s3cret", TELEGRAM_BOT_TOKEN: "b0t", TELEGRAM_CHAT_ID: "1", GITHUB_TOKEN_EXPIRES: "2027-01-10" };
  const real = globalThis.fetch;
  t.after(() => { globalThis.fetch = real; world.telegram = 200; });
  t.mock.method(console, "log", () => {});
  const run = async (hour, ...answers) => {
    const w = world(...answers);
    globalThis.fetch = w.fetch;
    const error = await clock.scheduled({ scheduledTime: at(`2027-01-01T${hour}:17:00Z`) }, env).then(() => "", (e) => e.message);
    assert.doesNotMatch(error + w.told.join(), /s3cret|b0t/);
    return { ...w, error };
  };
  const good = await run("12", { runs: 0 }, 200);
  assert.deepEqual([good.told, good.error], [[], ""]);
  const refused = await run("12", 401);
  assert.match(refused.told[0], /not started at 12:17 UTC[^]*expired or was revoked/);
  assert.match(refused.error, /HTTP 401/);
  const morning = await run("06", { runs: 1 });
  assert.equal(morning.told.length, 1);
  assert.match(morning.told[0], /expires in 9 days/);
  world.telegram = 400;
  assert.match((await run("12", 401)).error, /HTTP 401[^]*Telegram answered HTTP 400/);
});

test("the backup only starts what Cloudflare missed, however late GitHub is", async () => {
  const env = { GITHUB_REPOSITORY: "o/r", GITHUB_TOKEN: "t", TELEGRAM_BOT_TOKEN: "b", TELEGRAM_CHAT_ID: "1" };
  const run = async (now, ...answers) => {
    const w = world(...answers);
    return { ...w, ok: await backup(env, { now: at(now), fetch: w.fetch, sleep: w.sleep, log: () => {} }) };
  };
  const fine = await run("2027-01-01T13:02:00Z", { runs: 1 });
  assert.deepEqual([fine.ok, fine.told, fine.kinds()], [true, [], "look"]);
  const missed = await run("2027-01-01T13:02:00Z", { runs: 0 }, 204);
  assert.equal(missed.ok, true);
  assert.match(missed.told[0], /Cloudflare did not start Job Radar at 12:17 UTC/);
  const since = async (now) => decodeURIComponent((await run(now, { runs: 1 })).calls[0].url).split(">=")[1];
  assert.equal(await since("2027-01-01T18:16:00Z"), "2027-01-01T12:17:00Z");
  assert.equal(await since("2027-01-01T18:20:00Z"), "2027-01-01T12:17:00Z"); // the next slot has only just begun
  assert.equal(await since("2027-01-01T18:40:00Z"), "2027-01-01T18:17:00Z");
  assert.equal(await since("2027-01-02T00:05:00Z"), "2027-01-01T18:17:00Z");
  const broken = await run("2027-01-01T13:02:00Z", 403);
  assert.equal(broken.ok, false);
  assert.match(broken.told[0], /could not check or start/);
});

test("the slots are those of the cron, and the backup follows each one", () => {
  const { triggers, workers_dev, preview_urls, routes, route } = readConfig({ config });
  assert.deepEqual(triggers.crons, ["17 */6 * * *"]);
  assert.ok(!workers_dev && !preview_urls && !routes?.length && !route, "it must not have a public address");
  assert.deepEqual(["00:17", "06:17", "12:17", "18:17"].map((x) => slotBefore(at(`2027-01-01T${x}:00Z`))), ["00:17", "06:17", "12:17", "18:17"].map((x) => at(`2027-01-01T${x}:00Z`)));
  const workflows = join(import.meta.dirname, "..", ".github", "workflows");
  const [, minute, hours] = /cron: "(\d+) ([\d,]+) \* \* \*"/.exec(readFileSync(join(workflows, "radar-backup.yml"), "utf8"));
  assert.deepEqual(hours.split(",").map((h) => (Number(h) * 60 + Number(minute)) % 360), [62, 62, 62, 62]);
  assert.doesNotMatch(readFileSync(join(workflows, "radar.yml"), "utf8"), /^\s*(schedule:|- cron:)/m);
});

test("the Worker starts a run in Cloudflare's runtime and answers no request", async () => {
  const secret = (value) => ({ type: "secret_text", value }), seen = [];
  const worker = await startWorker({
    config, bindings: { GITHUB_TOKEN: secret("t0ken"), TELEGRAM_BOT_TOKEN: secret("b"), TELEGRAM_CHAT_ID: secret("1"), GITHUB_TOKEN_EXPIRES: secret("2027-12-31") },
    dev: {
      server: { port: 0 }, inspector: false, persist: false, logLevel: "none", watch: false, remote: false,
      outboundService: (request) => { // everything the Worker sends ends here
        seen.push(`${request.method} ${new URL(request.url).host}`);
        return request.method === "POST" ? new Response(null, { status: 204 }) : Response.json({ total_count: 0 });
      },
    },
  });
  try {
    const page = await fetch(await worker.url).catch(() => null);
    assert.ok(!page || page.status >= 400, `a request was answered with ${page?.status}`);
    const ran = await fetch(new URL(`/cdn-cgi/local/scheduled?cron=17+*/6+*+*+*&time=${SLOT}`, await worker.url)); // only exists on this computer
    assert.equal(`${ran.status} ${await ran.text()}`, "200 ok");
    assert.deepEqual(seen, ["GET api.github.com", "POST api.github.com"]);
  } finally {
    await worker.dispose();
  }
});
