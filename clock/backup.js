// Runs on GitHub some time after each slot. Starts Job Radar when the slot has no run, and says that Cloudflare missed it.
import { pathToFileURL } from "node:url";
import { slotBefore, slotName, startOnce, tell } from "./start.js";

const GRACE = 20 * 60e3; // a slot this young may still be waiting for Cloudflare. GitHub can start this at any time, even hours late

export async function backup(env, { now = Date.now(), fetch = globalThis.fetch, sleep = (ms) => new Promise((done) => setTimeout(done, ms)), log = console.log } = {}) {
  const slot = slotBefore(now, GRACE);
  let text, worked = true;
  try {
    if (await startOnce({ repo: env.GITHUB_REPOSITORY, token: env.GITHUB_TOKEN, since: slot, fetch, sleep }) === "running") {
      log("This slot has a run already.");
      return true;
    }
    text = `Cloudflare did not start Job Radar at ${slotName(slot)}, so GitHub has started it now.\n\nCheck the Worker shodha-clock in the Cloudflare dashboard.`;
    log("Cloudflare missed this slot. Job Radar started.");
  } catch (error) {
    worked = false;
    text = `The backup on GitHub could not check or start Job Radar for ${slotName(slot)}.\n\n${error.message}`;
    log(`::error::${error.message}`);
  }
  if (!env.TELEGRAM_BOT_TOKEN && !env.TELEGRAM_CHAT_ID) return worked; // Telegram is optional
  try {
    await tell({ bot: env.TELEGRAM_BOT_TOKEN, chat: env.TELEGRAM_CHAT_ID, text, fetch });
  } catch (error) {
    worked = false;
    log(`::error::${error.message}`);
  }
  return worked;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href && !(await backup(process.env))) process.exitCode = 1;
