// Node 22+ with --experimental-strip-types, or compile to JavaScript first.
import { readFileSync } from "node:fs";

type Plan = {
  model: "http.v1" | "worker.v1";
  status: "illustrative" | "infeasible" | "unverified" | "feasible";
  total_units: number;
  warnings: string[];
};

async function main() {
  const token = process.env.CAPACITY_API_KEY;
  if (!token) throw new Error("Set CAPACITY_API_KEY");
  const url = new URL("/v1/plans", process.env.CAPACITY_URL ?? "http://127.0.0.1:8000");
  if (url.protocol !== "https:" && !(url.protocol === "http:" && url.hostname === "127.0.0.1")) {
    throw new Error("Use HTTPS outside loopback");
  }
  const response = await fetch(url, {
    method: "POST",
    headers: {Authorization: "Bearer " + token, "Content-Type": "application/json"},
    body: readFileSync(process.argv[2] ?? "examples/http.json", "utf8"),
    signal: AbortSignal.timeout(5000),
    redirect: "error",
  });
  if (!response.ok) throw new Error("Planner returned HTTP " + response.status);
  const plan = (await response.json()) as Plan;
  console.log(JSON.stringify(plan, null, 2));
}
main().catch(error => {console.error(error.message); process.exitCode = 1;});
