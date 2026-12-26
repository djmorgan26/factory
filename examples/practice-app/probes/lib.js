// Shared by the k6 probes.
import http from "k6/http";
import { check } from "k6";

const HEADERS = { "Content-Type": "application/json" };
const ORDER = JSON.stringify({
  items: [{ sku: "apple", quantity: 2 }, { sku: "notebook", quantity: 1 }],
  region: "TX",
});

export function order() {
  const response = http.post(`${__ENV.TARGET_URL}/quote`, ORDER, { headers: HEADERS });
  check(response, { "a price came back": (r) => r.status === 200 && r.json("total") !== undefined });
}

// k6 exits non-zero when a threshold fails; this line hands the numbers to the factory.
export function report(data) {
  const m = data.metrics;
  const metrics = {
    requests_per_s: Math.round(m.http_reqs.values.rate * 10) / 10,
    p95_ms: Math.round(m.http_req_duration.values["p(95)"] * 10) / 10,
    failed_share: m.http_req_failed.values.rate,
  };
  let text = `factory-metrics ${JSON.stringify(metrics)}\n`;
  for (const [name, metric] of Object.entries(m)) {
    for (const [rule, result] of Object.entries(metric.thresholds || {})) {
      if (!result.ok) text += `threshold missed: ${name} ${rule} (${JSON.stringify(metric.values)})\n`;
    }
  }
  return { stdout: text };
}
