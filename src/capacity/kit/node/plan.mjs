import { CapacityError, plan } from "./client.mjs";

async function scenarioFromStdin() {
  const parts = [];
  let bytes = 0;
  for await (const part of process.stdin) {
    bytes += part.length;
    if (bytes > 32768) throw new CapacityError("input", "Scenario exceeds 32 KiB.");
    parts.push(part);
  }
  return new TextDecoder("utf-8", { fatal: true }).decode(Buffer.concat(parts));
}

try {
  const result = await plan(await scenarioFromStdin());
  console.log(JSON.stringify(result, null, 2));
} catch (error) {
  console.error(error instanceof CapacityError ? error.message : "Could not read UTF-8 JSON from stdin.");
  process.exitCode = 1;
}
