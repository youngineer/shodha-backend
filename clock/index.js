// Keeps the time for Job Radar, because GitHub starts its own schedules hours late. It has no public address and answers no requests:
// the GitHub token in here can start, cancel and delete runs, so it is kept away from the Worker that serves the page.
import { expiry, remindsNow, slotName, startOnce, tell } from "./start.js";

const sleep = (ms) => new Promise((done) => setTimeout(done, ms));

export default {
  async scheduled({ scheduledTime }, env) {
    const say = (text) => tell({ bot: env.TELEGRAM_BOT_TOKEN, chat: env.TELEGRAM_CHAT_ID, text, fetch });
    const failed = [];
    try {
      const result = await startOnce({ repo: env.REPO, token: env.GITHUB_TOKEN, since: scheduledTime, fetch, sleep });
      console.log(result === "started" ? "Job Radar started." : "This slot has a run already.");
    } catch (error) {
      failed.push(error.message);
      await say(`Job Radar was not started at ${slotName(scheduledTime)}.\n\n${error.message}`).catch((e) => failed.push(e.message));
    }
    const reminder = remindsNow(scheduledTime) && expiry(env.GITHUB_TOKEN_EXPIRES, scheduledTime);
    if (reminder) await say(reminder).catch((e) => failed.push(e.message));
    if (failed.length) throw new Error(failed.join(" ")); // Cloudflare then lists this slot as failed
  },
};
