// Server-side Node.js 22+. One direct connection per call, no ambient proxy or redirects.
import http from "node:http";
import https from "node:https";

const REQUEST_LIMIT = 32 * 1024;
const RESPONSE_LIMIT = 256 * 1024;

export class CapacityError extends Error {
  constructor(code, message, status) {
    super(message);
    this.name = "CapacityError";
    this.code = code;
    this.status = status;
  }
}

function endpoint(origin) {
  try {
    if (typeof origin !== "string" ||
        !/^https?:\/\/[^\s\\/?#@]+\/?$/.test(origin) || /[\x00-\x20\x7f%]/.test(origin)) {
      throw new TypeError();
    }
    const url = new URL(origin);
    if (url.port === "0" || (url.protocol === "http:" &&
        !/^http:\/\/127\.0\.0\.1(?::[1-9]\d{0,4})?\/?$/.test(origin))) {
      throw new TypeError();
    }
    return new URL("/v1/plans", url);
  } catch {
    throw new CapacityError("config", "Use an HTTPS origin or http://127.0.0.1 with an optional port.");
  }
}

const record = value => value !== null && typeof value === "object" && !Array.isArray(value);
const numeric = value => Number.isFinite(value) && value >= 0;
const count = value => Number.isSafeInteger(value) && value >= 0;
const text = value => typeof value === "string" && value.isWellFormed();
const strings = value => Array.isArray(value) && value.every(text);
const nullable = (value, predicate) => value === null || predicate(value);

function encode(scenario) {
  try {
    // Preserve raw stdin bytes after UTF-8 decoding so the API can detect duplicate keys.
    const body = typeof scenario === "string" ? scenario : JSON.stringify(scenario, (_, value) => {
      if (typeof value === "number" && !Number.isFinite(value)) throw new TypeError();
      return value;
    });
    if (!text(body) || Buffer.byteLength(body) > REQUEST_LIMIT) throw new TypeError();
    const parsed = JSON.parse(body);
    if (!record(parsed) || parsed.schema !== "1.0" ||
        !["http.v1", "worker.v1"].includes(parsed.model)) throw new TypeError();
    return { body, model: parsed.model };
  } catch {
    throw new CapacityError("input", "Expected a v1 scenario as UTF-8 JSON of at most 32 KiB.");
  }
}

function validDetails(details, model) {
  if (!record(details)) return false;
  if (model === "worker.v1") {
    return ["required_jobs_s", "capacity_jobs_s", "drain_seconds"].every(key => numeric(details[key]));
  }
  return ["effective_rps", "usable_rps_per_pod", "surviving_capacity_rps", "db_required_qps"]
    .every(key => numeric(details[key])) &&
    ["pods_per_zone", "surviving_pods", "peak_only_pods", "reserve_pods"]
      .every(key => count(details[key])) &&
    nullable(details.reserve_cost_usd, numeric);
}

function validConstraint(limit) {
  return record(limit) && text(limit.name) && numeric(limit.required) &&
    (limit.state === "unknown" ? limit.available === null :
      ["pass", "fail"].includes(limit.state) && numeric(limit.available));
}

function validPlan(value, model) {
  return record(value) && value.schema === "1.0" && value.model === model &&
    ["illustrative", "unverified", "feasible", "infeasible"].includes(value.status) &&
    value.unit === (model === "http.v1" ? "pod" : "worker") && count(value.total_units) &&
    strings(value.warnings) && strings(value.trace) &&
    nullable(value.evidence, text) && nullable(value.cost_usd, numeric) &&
    nullable(value.evaluated_on, v => text(v) && /^\d{4}-\d{2}-\d{2}$/.test(v)) &&
    validDetails(value.details, model) && Array.isArray(value.constraints) &&
    value.constraints.every(validConstraint);
}

function httpError(status) {
  const hint = {
    400: "Check JSON syntax and duplicate keys.",
    401: "Check CAPACITY_API_KEY.",
    403: "Access denied.",
    413: "Reduce the scenario size.",
    415: "The service rejected application/json.",
    422: "Check scenario fields and units.",
    429: "Rate limited.",
  }[status] ?? (status >= 300 && status < 400 ? "Redirect refused." : "Request failed.");
  return new CapacityError("http", "Planner HTTP " + status + ". " + hint, status);
}

async function decode(response, model) {
  if (response.statusCode !== 200) throw httpError(response.statusCode);
  const media = response.headers["content-type"]?.split(";")[0].trim().toLowerCase();
  if (media !== "application/json" || (response.headers["content-encoding"] ?? "identity") !== "identity") {
    throw new CapacityError("response", "Expected an uncompressed JSON response.");
  }
  let size = 0;
  const chunks = [];
  for await (const chunk of response) {
    size += chunk.length;
    if (size > RESPONSE_LIMIT) throw new CapacityError("response", "Plan exceeds 256 KiB.");
    chunks.push(chunk);
  }
  try {
    const raw = new TextDecoder("utf-8", { fatal: true }).decode(Buffer.concat(chunks));
    const value = JSON.parse(raw);
    if (validPlan(value, model)) return value;
  } catch { /* The payload may contain private data. */ }
  throw new CapacityError("response", "Expected a complete v1 plan for the requested model.");
}

export async function plan(scenario, options = {}) {
  const url = endpoint(options.url ?? process.env.CAPACITY_URL ?? "http://127.0.0.1:8000");
  const key = options.apiKey ?? process.env.CAPACITY_API_KEY;
  if (typeof key !== "string" || key.length < 32 || /[^!-~]/.test(key) || new Set(key).size < 8) {
    throw new CapacityError("config", "Set CAPACITY_API_KEY to the service's printable ASCII key.");
  }
  const timeout = options.timeoutMs ?? 5000;
  if (!Number.isInteger(timeout) || timeout < 1 || timeout > 120000 ||
      (options.signal !== undefined && !(options.signal instanceof AbortSignal))) {
    throw new CapacityError("config", "Use a 1–120000 ms timeout and an optional AbortSignal.");
  }
  const { body, model } = encode(scenario);
  const deadline = AbortSignal.timeout(timeout);
  const signal = options.signal ? AbortSignal.any([options.signal, deadline]) : deadline;
  const transport = url.protocol === "https:" ? https : http;
  try {
    signal.throwIfAborted();
    return await new Promise((resolve, reject) => {
      const request = transport.request(url, {
        method: "POST", signal, agent: false, rejectUnauthorized: true,
        headers: {
          Authorization: "Bearer " + key, "Content-Type": "application/json",
          Accept: "application/json", "Content-Length": Buffer.byteLength(body),
        },
      }, response => {
        decode(response, model).then(resolve, error => {
          reject(error);
          response.destroy();
        });
      });
      request.on("error", reject);
      request.end(body);
    });
  } catch (error) {
    if (options.signal?.aborted) throw new CapacityError("aborted", "Planner request cancelled.");
    if (deadline.aborted) throw new CapacityError("timeout", "Planner request timed out.");
    if (error instanceof CapacityError) throw error;
    throw new CapacityError("network", "Cannot reach the planner or read its response.");
  }
}
