// One HTTP request, sent in different shapes. Everything comes from the probe's env.
//   SHAPE     steady: a fixed rate, however slow the answers, as real callers do
//             spike: the rate jumps from RATE to PEAK and back
//             capacity: USERS callers as fast as they can, to find the ceiling
//   Request   METHOD, REQUEST_PATH, BODY, HEADERS (a JSON object), EXPECT (status codes)
//   Limits    MAX_P95_MS, MAX_FAILED_SHARE
import http from "k6/http";

const env = __ENV;
const number = (name, fallback) => {
  const value = Number(env[name] === undefined ? fallback : env[name]);
  if (Number.isNaN(value)) throw new Error(`${name} must be a number, not "${env[name]}"`);
  return value;
};
const RATE = number("RATE", 20);
const PEAK = number("PEAK", RATE * 5);
const USERS = number("USERS", 24);
const DURATION = env.DURATION || "20s";

const arrivals = { timeUnit: "1s", preAllocatedVUs: Math.max(20, PEAK), maxVUs: PEAK * 5 };
const shapes = {
  steady: { ...arrivals, executor: "constant-arrival-rate", rate: RATE, duration: DURATION },
  spike: {
    ...arrivals,
    executor: "ramping-arrival-rate",
    startRate: RATE,
    stages: [
      { duration: "5s", target: RATE },
      { duration: "2s", target: PEAK },
      { duration: "10s", target: PEAK },
      { duration: "2s", target: RATE },
      { duration: "6s", target: RATE },
    ],
  },
  capacity: { executor: "constant-vus", vus: USERS, duration: DURATION },
};
if (!shapes[env.SHAPE]) throw new Error(`SHAPE must be one of ${Object.keys(shapes).join(", ")}`);

const expected = (env.EXPECT || "200,201,202,204").split(",").map(Number);
http.setResponseCallback(http.expectedStatuses(...expected));

const thresholds = { http_req_failed: [`rate<=${number("MAX_FAILED_SHARE", 0.01)}`] };
if (env.MAX_P95_MS) thresholds.http_req_duration = [`p(95)<${number("MAX_P95_MS")}`];
if (env.SHAPE !== "capacity") thresholds.dropped_iterations = ["count<1"];

export const options = {
  scenarios: { requests: shapes[env.SHAPE] },
  noConnectionReuse: env.SHAPE === "capacity", // spreads calls over every replica
  thresholds,
};

const BODY = env.BODY || null;
const headers = { ...(BODY ? { "Content-Type": "application/json" } : {}) };
Object.assign(headers, JSON.parse(env.HEADERS || "{}"));

export default function () {
  http.request(env.METHOD || (BODY ? "POST" : "GET"), env.TARGET_URL + (env.REQUEST_PATH || "/"), BODY, {
    headers,
  });
}

const PLAIN = {
  http_req_failed: "share of requests that failed",
  http_req_duration: "response time in ms",
  dropped_iterations: "requests that could not be sent on time",
};

// k6 exits non-zero when a limit is missed; this hands the numbers to the factory.
export function handleSummary(data) {
  const m = data.metrics;
  const round = (value) => Math.round(value * 10) / 10;
  let text = "";
  for (const [name, metric] of Object.entries(m)) {
    for (const [rule, result] of Object.entries(metric.thresholds || {})) {
      if (result.ok) continue;
      const measured = metric.values[rule.split("<")[0]];
      text += `limit missed: ${PLAIN[name]} was ${round(measured * 1000) / 1000}, must be ${rule}\n`;
    }
  }
  const metrics = {
    requests_per_s: round(m.http_reqs.values.rate),
    p95_ms: round(m.http_req_duration.values["p(95)"]),
    failed_share: Math.round(m.http_req_failed.values.rate * 1e4) / 1e4,
  };
  return { stdout: `${text}factory-metrics ${JSON.stringify(metrics)}\n` };
}
