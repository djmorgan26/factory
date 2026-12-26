// Hands a file to the factory, which saves it beside the report. Pods have no shared folder,
// so it travels in the log; the total is kept small because Kubernetes cuts long logs.
import { readFileSync } from "node:fs";

let left = 5_000_000;

export function keep(name, data) {
  const bytes = typeof data === "string" ? readFileSync(data) : data;
  if (bytes.length > left) return console.log(`not kept, too large: ${name}`);
  left -= bytes.length;
  const safe = name.replace(/[^A-Za-z0-9.-]+/g, "-").replace(/^[-.]+/, "").slice(-100);
  console.log(`factory-file ${JSON.stringify({ name: safe, base64: bytes.toString("base64") })}`);
}
