// Pure decision logic of the watchdog (no network): cron parsing, the latest
// expected slot of the GitHub schedule, and what to do about it.

// A run created up to this long before the slot still serves it (a manual or
// push run right before :15 already published fresh data).
export const EARLY_MS = 5 * 60_000;
// Give the GitHub schedule this long after the slot before dispatching.
export const GRACE_MS = 2 * 60_000;
// At most this many runs per slot (the scheduled one included): failures are
// retried, but a broken pipeline is not hammered every 15 minutes.
export const MAX_RUNS_PER_SLOT = 3;
// The alert goes out on the single watchdog tick that falls in this window
// after the slot (ticks are 15 min apart), so one missed slot = one message.
export const ALERT_FROM_MS = 45 * 60_000;
export const ALERT_UNTIL_MS = 60 * 60_000;

function parseField(field, min, max) {
  const values = new Set();
  for (const part of field.split(",")) {
    const [range, stepText] = part.split("/");
    const step = stepText === undefined ? 1 : Number(stepText);
    let lo;
    let hi;
    if (range === "*") {
      [lo, hi] = [min, max];
    } else if (range.includes("-")) {
      [lo, hi] = range.split("-").map(Number);
    } else {
      lo = Number(range);
      hi = stepText === undefined ? lo : max;
    }
    if (![lo, hi, step].every(Number.isInteger) || step < 1 || lo < min || hi > max || lo > hi) {
      throw new Error(`campo de cron inválido: ${field}`);
    }
    for (let v = lo; v <= hi; v += step) values.add(v);
  }
  return values;
}

// "15 9-23,0 * * *" -> {minutes:Set, hours:Set}. Only minute and hour may be
// restricted: the forecast workflow runs every day.
export function parseCron(expr) {
  const fields = expr.trim().split(/\s+/);
  if (fields.length !== 5) throw new Error(`cron inválido: ${expr}`);
  if (fields.slice(2).some((f) => f !== "*")) {
    throw new Error(`cron com dia/mês/semana não suportado: ${expr}`);
  }
  return { minutes: parseField(fields[0], 0, 59), hours: parseField(fields[1], 0, 23) };
}

// Every `- cron: "..."` of a workflow file.
export function cronsFromWorkflow(yaml) {
  const crons = [...yaml.matchAll(/^\s*-\s*cron:\s*["']([^"']+)["']/gm)].map((m) => m[1]);
  if (crons.length === 0) throw new Error("nenhum cron no workflow");
  return crons.map(parseCron);
}

// The most recent slot (Date, UTC) at or before `now` among all crons.
export function latestSlot(now, crons) {
  const t = new Date(now);
  t.setUTCSeconds(0, 0);
  for (let i = 0; i < 48 * 60; i++) {
    const m = t.getUTCMinutes();
    const h = t.getUTCHours();
    if (crons.some((c) => c.minutes.has(m) && c.hours.has(h))) return new Date(t);
    t.setUTCMinutes(m - 1);
  }
  throw new Error("nenhum horário de cron nas últimas 48 h");
}

// runs: [{status, conclusion, created_at}] of the workflow on the branch.
// Returns {action: "dispatch" | "skip", reason, alert}.
export function decide({ now, slot, runs }) {
  const since = slot.getTime() - EARLY_MS;
  const forSlot = runs.filter((r) => Date.parse(r.created_at) >= since);
  const age = now.getTime() - slot.getTime();
  const ok = forSlot.some((r) => r.status === "completed" && r.conclusion === "success");
  const alert = !ok && age >= ALERT_FROM_MS && age < ALERT_UNTIL_MS;

  if (ok) return { action: "skip", reason: "publicado", alert: false };
  if (forSlot.some((r) => r.status !== "completed")) {
    return { action: "skip", reason: "execução em andamento", alert };
  }
  if (age < GRACE_MS) return { action: "skip", reason: "aguardando o agendamento", alert };
  if (forSlot.length >= MAX_RUNS_PER_SLOT) {
    return { action: "skip", reason: `${forSlot.length} execuções falharam`, alert };
  }
  return {
    action: "dispatch",
    reason: forSlot.length ? "execução anterior falhou" : "agendamento não rodou",
    alert,
  };
}
