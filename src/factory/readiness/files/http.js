// One HTTP request, sent in different shapes. Everything comes from the probe's env.
//   SHAPE     steady: a fixed rate, however slow the answers, as real callers do
//             spike: the rate jumps from RATE to PEAK and back
//             capacity: USERS callers as fast as they can, to find the ceiling
//             outage: a steady rate while something breaks from FAULT_AT to FAULT_UNTIL.
//             During it, EXPECT_DURING and MAX_DURING_MS apply. RECOVER_S later, all is
//             judged as normal again
//   Request   METHOD, REQUEST_PATH, BODY, HEADERS (a JSON object), EXPECT (status codes)
//             NEW_CONNECTIONS "true" opens one for every call
//   Sign-in   AUTH_HEADER and AUTH_VALUE, when the probe has a user
//   Limits    MAX_P95_MS, MAX_FAILED_SHARE
import exec from "k6/execution";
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

const top = env.SHAPE === "spike" ? PEAK : RATE;
const arrivals = { timeUnit: "1s", preAllocatedVUs: Math.max(20, top), maxVUs: Math.max(20, top) * 5 };
const shapes = {
  steady: { ...arrivals, executor: "constant-arrival-rate", rate: RATE, duration: DURATION },
  outage: { ...arrivals, executor: "constant-arrival-rate", rate: RATE, duration: DURATION },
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

const statuses = (text) => http.expectedStatuses(...text.split(",").map(Number));
const expected = statuses(env.EXPECT || "200,201,202,204");
const expectedDuring = statuses(env.EXPECT_DURING || env.EXPECT || "200,201,202,204,503");

const thresholds = {};
const limit = (phase, slowest) => {
  thresholds[`http_req_failed${phase}`] = [`rate<=${number("MAX_FAILED_SHARE", 0.01)}`];
  if (env[slowest]) thresholds[`http_req_duration${phase}`] = [`p(95)<${number(slowest)}`];
};
if (env.SHAPE === "outage") {
  limit("{phase:before}", "MAX_P95_MS");
  limit("{phase:during}", "MAX_DURING_MS");
  limit("{phase:after}", "MAX_P95_MS");
} else {
  limit("", "MAX_P95_MS");
}
if (env.SHAPE !== "capacity") thresholds.dropped_iterations = ["count<1"];

// The fault's clock and this one start a moment apart, so "during" begins a little early.
const phaseNow = () => {
  if (env.SHAPE !== "outage") return "all";
  const second = exec.instance.currentTestRunDuration / 1000;
  if (second < number("FAULT_AT") - 3) return "before";
  return second < number("FAULT_UNTIL") + number("RECOVER_S", 10) ? "during" : "after";
};

export const options = {
  scenarios: { requests: shapes[env.SHAPE] },
  // A new connection for each call spreads calls over every replica.
  noConnectionReuse: env.SHAPE === "capacity" || env.NEW_CONNECTIONS === "true",
  thresholds,
};

const BODY = env.BODY || null;
const headers = { ...(BODY ? { "Content-Type": "application/json" } : {}) };
Object.assign(headers, JSON.parse(env.HEADERS || "{}"));
if (env.AUTH_HEADER) headers[env.AUTH_HEADER] = env.AUTH_VALUE;

export default function () {
  const phase = phaseNow();
  http.request(env.METHOD || (BODY ? "POST" : "GET"), env.TARGET_URL + (env.REQUEST_PATH || "/"), BODY, {
    headers,
    tags: { phase },
    timeout: env.SHAPE === "outage" ? "15s" : "60s",
    responseCallback: phase === "during" ? expectedDuring : expected,
  });
}

const PLAIN = {
  http_req_failed: "share of requests that failed",
  http_req_duration: "response time in ms",
  dropped_iterations: "requests that could not be sent on time",
};
const WHEN = {
  before: " before the fault",
  during: " during the fault",
  after: " once it was over",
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
      const [plain, phase] = name.split(/[{}]|phase:/).filter(Boolean);
      text += `limit missed: ${PLAIN[plain]}${WHEN[phase] || ""} was ${round(measured * 1000) / 1000}, must be ${rule}\n`;
    }
  }
  const metrics = {
    requests_per_s: round(m.http_reqs.values.rate),
    p95_ms: round(m.http_req_duration.values["p(95)"]),
    failed_share: Math.round(m.http_req_failed.values.rate * 1e4) / 1e4,
  };
  return { stdout: `${text}factory-metrics ${JSON.stringify(metrics)}\n` };
}
