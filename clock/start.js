// Starts Job Radar, at most once per slot. Shared by the Worker that keeps the time (index.js) and the backup on GitHub (backup.js).
export const WORKFLOW = "radar.yml";
const HOUR = 3600e3, DAY = 24 * HOUR;
const EVERY = 6 * HOUR, FIRST = 17 * 60e3; // the cron in wrangler.jsonc: 00:17, 06:17, 12:17 and 18:17 UTC
const WAITS = [30e3, 120e3]; // before the second and the third attempt
const REMIND_DAYS = 14;
const REMIND_HOUR = 6; // one slot a day, so the reminder comes once a day

const iso = (ms) => new Date(ms).toISOString().replace(/\.\d+Z$/, "Z");
export const slotName = (ms) => `${iso(ms).slice(11, 16)} UTC`;

// The latest slot that began at least `age` ago.
export const slotBefore = (now, age = 0) => Math.floor((now - age - FIRST) / EVERY) * EVERY + FIRST;

// What GitHub's refusal means. `again`: it can be different in a minute.
function problem(answer) {
  const { status, headers } = answer;
  if (status >= 500 || status === 429) return { again: true, text: `GitHub answered HTTP ${status}.` };
  if (status === 403 && (headers.get("retry-after") || headers.get("x-ratelimit-remaining") === "0")) return { again: true, text: "GitHub's request limit is reached." };
  const why = {
    401: "GitHub does not accept the token (HTTP 401). It has expired or was revoked. Create a new one and store it as GITHUB_TOKEN.",
    403: "The token is not allowed to do this (HTTP 403). It needs Actions: Read and write for this repository.",
    404: `GitHub does not find the repository or ${WORKFLOW} (HTTP 404). Check that the token covers this repository and that the workflow still exists.`,
    422: `GitHub refused to start ${WORKFLOW} (HTTP 422). Check under Actions that the workflow is not disabled.`,
  };
  return { again: false, text: why[status] || `GitHub answered HTTP ${status}.` };
}

// Returns "started", "running" when this slot has a run already, or throws an Error that says why there is none.
export async function startOnce({ repo, token, since, fetch, sleep }) {
  if (!token) throw new Error("GITHUB_TOKEN is not set.");
  const ask = async (path, body) => {
    try {
      return await fetch(`https://api.github.com/repos/${repo}/actions/workflows/${WORKFLOW}/${path}`, {
        method: body ? "POST" : "GET",
        headers: { authorization: `Bearer ${token}`, accept: "application/vnd.github+json", "user-agent": "job-radar-clock", "x-github-api-version": "2022-11-28" },
        body: body && JSON.stringify(body),
        signal: AbortSignal.timeout(20e3),
      });
    } catch {
      return null; // no answer. The request may still have arrived, so the next attempt looks for a run first
    }
  };
  let last;
  for (let attempt = 0; attempt <= WAITS.length; attempt++) {
    if (attempt) await sleep(WAITS[attempt - 1]);
    let answer = await ask(`runs?per_page=1&created=${encodeURIComponent(`>=${iso(since)}`)}`);
    if (answer?.ok) {
      const found = await answer.json().catch(() => null);
      if (found?.total_count > 0) return "running"; // whoever started it and however it ended
      if (found?.total_count === 0) {
        answer = await ask("dispatches", { ref: "main" });
        if (answer?.ok) return "started";
      } else answer = null;
    }
    last = answer ? problem(answer) : { again: true, text: "GitHub did not answer." };
    if (!last.again) break;
  }
  throw new Error(last.text);
}

// A sentence when the token ends soon, or "". The date is the one the owner stored with the token.
export function expiry(date, now) {
  const ends = /^\d{4}-\d\d-\d\d$/.test(date || "") ? Date.parse(date) : NaN;
  if (Number.isNaN(ends)) return "GITHUB_TOKEN_EXPIRES is not a date like 2027-03-31, so there will be no reminder before the GitHub token expires.";
  const days = Math.round((ends - Math.floor(now / DAY) * DAY) / DAY);
  if (days > REMIND_DAYS) return "";
  const when = days < 0 ? `was due to expire on ${date}` : days === 0 ? "expires today" : `expires in ${days} day${days === 1 ? "" : "s"}, on ${date}`;
  return `The GitHub token that starts Job Radar ${when}. Create a new one, then store it as GITHUB_TOKEN and its date as GITHUB_TOKEN_EXPIRES.`;
}

export const remindsNow = (slot) => new Date(slot).getUTCHours() === REMIND_HOUR;

// Throws without the address, because that contains the bot's token.
export async function tell({ bot, chat, text, fetch }) {
  if (!bot || !chat) throw new Error("TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID is not set.");
  let status;
  try {
    status = (await fetch(`https://api.telegram.org/bot${bot}/sendMessage`, {
      method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ chat_id: chat, text }), signal: AbortSignal.timeout(20e3),
    })).status;
  } catch {
    throw new Error("Telegram did not answer.");
  }
  if (status !== 200) throw new Error(`Telegram answered HTTP ${status}.`);
}
