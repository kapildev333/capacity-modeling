import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { randomBytes } from "node:crypto";
import { once } from "node:events";
import { createServer } from "node:http";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { CapacityError, plan } from "./client.mjs";

const apiKey = randomBytes(32).toString("hex");
const scenario = {
  schema: "1.0", model: "worker.v1", arrival_jobs_s: 60, backlog_jobs: 6000,
  drain_seconds: 300, usable_jobs_s_per_worker: 10, worker_slots: 7,
};
const expected = {
  schema: scenario.schema, model: scenario.model, status: "infeasible",
  unit: "worker", total_units: 8,
  details: { required_jobs_s: 80, capacity_jobs_s: 80, drain_seconds: 300 },
  cost_usd: null, evaluated_on: null, evidence: null, trace: ["80 / 10 = 8"],
  warnings: ["Insufficient worker slots."],
  constraints: [{ name: "worker_slots", required: 8, available: 7, state: "fail" }],
};

async function local(t, handler) {
  const server = createServer(handler);
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  t.after(() => {
    server.closeAllConnections();
    server.close();
  });
  return { url: "http://127.0.0.1:" + server.address().port, apiKey };
}

function json(response, value) {
  response.writeHead(200, { "Content-Type": "application/json; charset=utf-8" });
  response.end(JSON.stringify(value));
}

async function invoke(url, input) {
  const path = fileURLToPath(new URL("./plan.mjs", import.meta.url));
  const child = spawn(process.execPath, [path], {
    env: { CAPACITY_URL: url, CAPACITY_API_KEY: apiKey },
  });
  const stdout = [], stderr = [];
  child.stdout.on("data", chunk => stdout.push(chunk));
  child.stderr.on("data", chunk => stderr.push(chunk));
  const done = once(child, "close");
  child.stdin.end(input);
  const [exit] = await done;
  return { exit, stdout: Buffer.concat(stdout).toString(), stderr: Buffer.concat(stderr).toString() };
}

test("one authenticated POST returns the entire infeasible plan", async t => {
  let calls = 0;
  const options = await local(t, async (request, response) => {
    calls++;
    assert.equal(request.method, "POST");
    assert.equal(request.url, "/v1/plans");
    assert.ok(request.headers.authorization === "Bearer " + apiKey);
    assert.equal(request.headers["content-type"], "application/json");
    let body = "";
    for await (const chunk of request) body += chunk;
    assert.deepEqual(JSON.parse(body), scenario);
    json(response, expected);
  });
  assert.deepEqual(await plan(scenario, options), expected);
  assert.equal(calls, 1);
});

test("HTTP scenario narrows to pod details", async t => {
  const http = { schema: "1.0", model: "http.v1", peak_rps: 1200,
    tested_rps_per_pod: 100, usable_fraction: 0.8, zones: 3, zones_lost: 1 };
  const answer = { ...expected, model: http.model, unit: "pod", total_units: 24,
    status: "unverified", constraints: [], warnings: ["No measurements."],
    details: { effective_rps: 1200, usable_rps_per_pod: 80, pods_per_zone: 8,
      surviving_pods: 16, surviving_capacity_rps: 1280, db_required_qps: 1200,
      peak_only_pods: 15, reserve_pods: 9, reserve_cost_usd: null } };
  const options = await local(t, (_request, response) => json(response, answer));
  assert.deepEqual(await plan(http, options), answer);
});

test("reject unsafe origins, invalid options and non-serializable scenarios before sending", async () => {
  for (const url of [
    "http://localhost", "http://example.test", "http://127.1", "http://2130706433",
    "http://127.0.0.1:0", "http://127.0.0.1:65536", "https://example.test/path",
    "https://example.test?", "https://example.test#fragment", "https://user@example.test",
    "https://example.test\\other", "https://example.test\n",
  ]) await assert.rejects(plan(scenario, { url, apiKey }), { code: "config" });
  const options = { url: "http://127.0.0.1", apiKey };
  await assert.rejects(plan(scenario, { ...options, apiKey: apiKey + "\n" }), { code: "config" });
  await assert.rejects(plan(scenario, { ...options, timeoutMs: 0 }), { code: "config" });
  for (const item of ["{", [], null, { ...scenario, worker_slots: Infinity },
    { ...scenario, evidence: "Δ".repeat(18000) }]) {
    await assert.rejects(plan(item, options), { code: "input" });
  }
});

test("HTTP errors hide response text and never follow redirect locations", async t => {
  let status = 302, calls = 0;
  const options = await local(t, (_request, response) => {
    calls++;
    response.writeHead(status, { Location: "/elsewhere" });
    response.end(apiKey);
  });
  for (status of [302, 401, 413, 422, 500]) {
    await assert.rejects(plan(scenario, options), error =>
      error instanceof CapacityError && error.code === "http" && error.status === status &&
      error.message.includes(String(status)) && !error.message.includes(apiKey));
  }
  assert.equal(calls, 5);
});

test("307 cannot replay an authenticated POST to another loopback port", async t => {
  let destinationCalls = 0;
  const destination = await local(t, (_request, response) => {
    destinationCalls++;
    json(response, expected);
  });
  const origin = await local(t, (request, response) => {
    assert.equal(request.method, "POST");
    assert.ok(request.headers.authorization === "Bearer " + apiKey);
    response.writeHead(307, { Location: destination.url + "/v1/plans" });
    response.end();
  });
  assert.notEqual(origin.url, destination.url);
  await assert.rejects(plan(scenario, origin), { code: "http", status: 307 });
  assert.equal(destinationCalls, 0);
});

test("reject partial, malformed, mismatched and oversized responses", async t => {
  let value;
  const options = await local(t, (_request, response) => json(response, value));
  for (const patch of [
    { schema: "2" }, { status: "ok" }, { model: "http.v1" }, { unit: "pod" },
    { total_units: -1 }, { total_units: 1.5 }, { trace: null }, { details: {} },
    { warnings: [false] }, { constraints: [{}] }, { evidence: "x".repeat(262144) },
  ]) {
    value = { ...expected, ...patch };
    await assert.rejects(plan(scenario, options), { code: "response" });
  }
});

test("timeout and cancellation interrupt pending reads without leaking the reason", async t => {
  const controller = new AbortController();
  let cancel = false;
  const options = await local(t, (_request, response) => {
    response.writeHead(200, { "Content-Type": "application/json" });
    response.write("{");
    if (cancel) controller.abort(new Error(apiKey));
  });
  await assert.rejects(plan(scenario, { ...options, timeoutMs: 50 }), { code: "timeout" });
  cancel = true;
  for (let i = 0; i < 2; i++) {
    await assert.rejects(plan(scenario, { ...options, signal: controller.signal }),
      error => error.code === "aborted" && !error.message.includes(apiKey));
  }
});

test("stdin adapter prints one plan or a sanitized error", async t => {
  const { url } = await local(t, (_request, response) => json(response, expected));
  const result = await invoke(url, JSON.stringify(scenario));
  assert.equal(result.exit, 0);
  assert.deepEqual(JSON.parse(result.stdout), expected);
  assert.equal(result.stderr, "");
  for (const input of [apiKey, Buffer.from([255]), "a".repeat(32769)]) {
    const failed = await invoke(url, input);
    assert.equal(failed.exit, 1);
    assert.equal(failed.stdout, "");
    assert.ok(failed.stderr && !failed.stderr.includes(apiKey) && !failed.stderr.includes("\n    at "));
  }
});
