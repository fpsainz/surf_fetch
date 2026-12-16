// surf_fetch watchdog: makes sure the hourly "Update forecast" run happens.
//
// GitHub's `schedule` trigger is best effort (runs get delayed or dropped). Every
// 15 min this Worker finds the latest slot of the workflow's own cron, checks
// whether a run for it succeeded or is running, and if not dispatches one
// (workflow_dispatch). The GitHub schedule stays as it is: whichever fires first
// publishes, the other one sees it and does nothing. Setup in README.md.

import { gh, installationToken } from "./github.js";
import { cronsFromWorkflow, decide, latestSlot } from "./logic.js";

async function notify(env, text) {
  if (!env.NTFY_URL) return;
  await fetch(env.NTFY_URL, {
    method: "POST",
    headers: { Title: "surf_fetch", Tags: "warning" },
    body: text,
  }).catch((e) => console.log(JSON.stringify({ ntfy_error: String(e) })));
}

export async function check(env, now) {
  const { REPO: repo, WORKFLOW: wf, BRANCH: branch } = env;

  // The workflow file is the single source of the schedule (public repo).
  const raw = await fetch(`https://raw.githubusercontent.com/${repo}/${branch}/.github/workflows/${wf}`);
  if (!raw.ok) throw new Error(`workflow ${wf}: ${raw.status}`);
  const slot = latestSlot(now, cronsFromWorkflow(await raw.text()));

  const token = await installationToken(env, repo);
  const base = `/repos/${repo}/actions/workflows/${wf}`;

  const { state } = await gh("GET", base, token);
  if (state === "disabled_manually") {
    return { slot, action: "skip", reason: "workflow desativado à mão", alert: false };
  }
  let reenabled = false;
  if (state !== "active") {
    // GitHub disables schedules after 60 days without commits.
    await gh("PUT", `${base}/enable`, token);
    reenabled = true;
  }

  const since = new Date(slot.getTime() - 10 * 60_000).toISOString();
  const { workflow_runs: runs } = await gh(
    "GET",
    `${base}/runs?branch=${branch}&per_page=20&created=%3E%3D${since}`,
    token,
  );
  const verdict = decide({ now, slot, runs });
  if (verdict.action === "dispatch") {
    await gh("POST", `${base}/dispatches`, token, { ref: branch });
  }
  return { slot, reenabled, ...verdict };
}

export default {
  async scheduled(event, env, ctx) {
    const now = new Date(event.scheduledTime);
    ctx.waitUntil(
      (async () => {
        try {
          const r = await check(env, now);
          console.log(JSON.stringify({ ...r, slot: r.slot.toISOString() }));
          if (r.reenabled) await notify(env, "Workflow Update forecast estava desativado e foi reativado.");
          if (r.alert) {
            const hhmm = r.slot.toISOString().slice(11, 16);
            await notify(env, `Previsão das ${hhmm} UTC não publicada (${r.reason}).`);
          }
        } catch (e) {
          console.log(JSON.stringify({ error: String(e) }));
          // At most one message an hour: only on the first tick of the hour.
          if (now.getUTCMinutes() < 15) await notify(env, `Watchdog com erro: ${String(e).slice(0, 300)}`);
        }
      })(),
    );
  },
};
