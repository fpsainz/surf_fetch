import assert from "node:assert/strict";
import { generateKeyPairSync, createVerify } from "node:crypto";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { appJwt, importAppKey } from "../src/github.js";
import {
  cronsFromWorkflow, decide, latestSlot, MAX_RUNS_PER_SLOT, parseCron,
} from "../src/logic.js";

const workflow = readFileSync(new URL("../../../.github/workflows/update_forecast.yml", import.meta.url), "utf8");
const crons = cronsFromWorkflow(workflow);
const at = (iso) => new Date(iso);
const run = (created_at, status = "completed", conclusion = "success") => ({ created_at, status, conclusion });

test("parseCron: listas, faixas e passos", () => {
  const c = parseCron("15 9-23,0 * * *");
  assert.deepEqual([...c.minutes], [15]);
  assert.equal(c.hours.size, 16);
  assert.ok(c.hours.has(0) && c.hours.has(9) && c.hours.has(23) && !c.hours.has(3));
  assert.deepEqual([...parseCron("*/20 * * * *").minutes], [0, 20, 40]);
  assert.throws(() => parseCron("15 9 * * 1"));
  assert.throws(() => parseCron("61 * * * *"));
});

test("o workflow real tem os horários de dia e de madrugada", () => {
  assert.equal(crons.length, 2);
  assert.deepEqual(latestSlot(at("2026-12-16T11:48:00Z"), crons), at("2026-12-16T11:15:00Z"));
  assert.deepEqual(latestSlot(at("2026-12-16T11:15:30Z"), crons), at("2026-12-16T11:15:00Z"));
  // madrugada: 00:15, 03:15 e 06:15 UTC
  assert.deepEqual(latestSlot(at("2026-12-16T02:33:00Z"), crons), at("2026-12-16T00:15:00Z"));
  assert.deepEqual(latestSlot(at("2026-12-16T08:48:00Z"), crons), at("2026-12-16T06:15:00Z"));
});

const slot = at("2026-12-16T11:15:00Z");

test("dispara quando o agendamento não rodou", () => {
  const d = decide({ now: at("2026-12-16T11:18:00Z"), slot, runs: [run("2026-12-16T10:15:40Z")] });
  assert.equal(d.action, "dispatch");
  assert.equal(d.alert, false);
});

test("não dispara se já publicou, se está rodando ou antes da folga", () => {
  assert.equal(decide({ now: at("2026-12-16T11:18:00Z"), slot, runs: [run("2026-12-16T11:15:20Z")] }).action, "skip");
  assert.equal(decide({ now: at("2026-12-16T11:18:00Z"), slot, runs: [run("2026-12-16T11:17:00Z", "queued", null)] }).action, "skip");
  assert.equal(decide({ now: at("2026-12-16T11:16:00Z"), slot, runs: [] }).action, "skip");
  // execução manual pouco antes do horário também vale
  assert.equal(decide({ now: at("2026-12-16T11:18:00Z"), slot, runs: [run("2026-12-16T11:12:00Z")] }).action, "skip");
});

test("repete depois de falha, até o limite", () => {
  const failed = (m) => run(`2026-12-16T11:${m}:00Z`, "completed", "failure");
  assert.equal(decide({ now: at("2026-12-16T11:33:00Z"), slot, runs: [failed(16)] }).action, "dispatch");
  const many = Array.from({ length: MAX_RUNS_PER_SLOT }, (_, i) => failed(16 + i));
  assert.equal(decide({ now: at("2026-12-16T11:48:00Z"), slot, runs: many }).action, "skip");
});

test("alerta uma vez só, no tique de 45-60 min sem publicar", () => {
  const ticks = ["11:18", "11:33", "11:48", "12:03"].map((t) => at(`2026-12-16T${t}:00Z`));
  const alerts = ticks.map((now) => decide({ now, slot, runs: [] }).alert);
  assert.deepEqual(alerts, [false, false, false, true]);
  assert.equal(decide({ now: ticks[3], slot, runs: [run("2026-12-16T11:40:00Z")] }).alert, false);
});

test("JWT do GitHub App com chave PKCS#1 (formato do GitHub) e PKCS#8", async () => {
  const { privateKey, publicKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });
  for (const type of ["pkcs1", "pkcs8"]) {
    const pem = privateKey.export({ type, format: "pem" });
    const jwt = await appJwt(12345, await importAppKey(pem), Date.parse("2026-12-16T11:18:00Z"));
    const [h, c, s] = jwt.split(".");
    const ok = createVerify("RSA-SHA256").update(`${h}.${c}`).verify(publicKey, Buffer.from(s, "base64url"));
    assert.ok(ok, type);
    const claims = JSON.parse(Buffer.from(c, "base64url"));
    assert.equal(claims.iss, "12345");
    assert.equal(claims.exp - claims.iat, 540);
  }
});

test("check(): reativa o workflow, consulta as execuções e dispara (GitHub simulado)", async () => {
  const { check } = await import("../src/index.js");
  const { privateKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });
  const env = {
    REPO: "fpsainz/surf_fetch", WORKFLOW: "update_forecast.yml", BRANCH: "main",
    GH_APP_ID: "1", GH_APP_PRIVATE_KEY: privateKey.export({ type: "pkcs1", format: "pem" }),
  };
  const calls = [];
  const realFetch = globalThis.fetch;
  globalThis.fetch = async (url, opts = {}) => {
    const method = opts.method || "GET";
    calls.push(`${method} ${url.replace("https://api.github.com", "")}`);
    const json = (body, status = 200) => new Response(body === null ? null : JSON.stringify(body), { status });
    if (url.startsWith("https://raw.githubusercontent.com/")) return new Response(workflow);
    if (url.endsWith("/installation")) return json({ id: 99 });
    if (url.endsWith("/access_tokens")) return json({ token: "t" }, 201);
    if (url.endsWith("/workflows/update_forecast.yml")) return json({ state: "disabled_inactivity" });
    if (url.includes("/runs?")) return json({ workflow_runs: [run("2026-12-16T10:15:40Z")] });
    if (method === "PUT" || method === "POST") return json(null, 204);
    return json({ message: "not found" }, 404);
  };
  try {
    const r = await check(env, at("2026-12-16T11:18:00Z"));
    assert.equal(r.action, "dispatch");
    assert.equal(r.reenabled, true);
  } finally {
    globalThis.fetch = realFetch;
  }
  const base = "/repos/fpsainz/surf_fetch/actions/workflows/update_forecast.yml";
  assert.ok(calls.includes(`PUT ${base}/enable`));
  assert.ok(calls.includes(`POST ${base}/dispatches`));
  assert.ok(calls.some((c) => c.startsWith(`GET ${base}/runs?branch=main`)));
});
