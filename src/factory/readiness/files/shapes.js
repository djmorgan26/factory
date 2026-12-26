// Traffic shapes, limits and results shared by http.js and calls.js. All from the probe's env.
//   SHAPE     steady: a fixed rate, however slow the answers, as real callers do
//             spike: the rate jumps from RATE to PEAK and back
//             capacity: USERS callers as fast as they can, to find the ceiling
//             outage: a steady rate while something breaks from FAULT_AT to FAULT_UNTIL.
//             During it, EXPECT_DURING and MAX_DURING_MS apply. RECOVER_S later, all is
//             judged as normal again
//   Limits    MAX_P95_MS, MAX_FAILED_SHARE
import exec from "k6/execution";

export const env = __ENV;
export const number = (name, fallback) => {
  const value = Number(env[name] === undefined ? fallback : env[name]);
  if (Number.isNaN(value)) throw new Error(`${name} must be a number, not "${env[name]}"`);
  return value;
};
const RATE = number("RATE", 20);
const PEAK = number("PEAK", RATE * 5);
const DURATION = env.DURATION || "20s";

const top = env.SHAPE === "spike" ? PEAK : RATE;
const callers = Math.max(20, top);
const arrivals = { timeUnit: "1s", preAllocatedVUs: callers, maxVUs: callers * 5 };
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
  capacity: { executor: "constant-vus", vus: number("USERS", 24), duration: DURATION },
};
if (!shapes[env.SHAPE]) throw new Error(`SHAPE must be one of ${Object.keys(shapes).join(", ")}`);
export const scenarios = { requests: shapes[env.SHAPE] };

// `names` says which k6 metrics hold the count, the failed share and the time of a request.
export const limits = (names) => {
  const thresholds = {};
  const limit = (phase, slowest) => {
    thresholds[`${names.failed}${phase}`] = [`rate<=${number("MAX_FAILED_SHARE", 0.01)}`];
    if (env[slowest]) thresholds[`${names.time}${phase}`] = [`p(95)<${number(slowest)}`];
  };
  if (env.SHAPE === "outage") {
    limit("{phase:before}", "MAX_P95_MS");
    limit("{phase:during}", "MAX_DURING_MS");
    limit("{phase:after}", "MAX_P95_MS");
  } else {
    limit("", "MAX_P95_MS");
  }
  if (env.SHAPE !== "capacity") thresholds.dropped_iterations = ["count<1"];
  return thresholds;
};

// The fault's clock and this one start a moment apart, so "during" begins a little early.
export const phaseNow = () => {
  if (env.SHAPE !== "outage") return "all";
  const second = exec.instance.currentTestRunDuration / 1000;
  if (second < number("FAULT_AT") - 3) return "before";
  return second < number("FAULT_UNTIL") + number("RECOVER_S", 10) ? "during" : "after";
};

const WHEN = {
  before: " before the fault",
  during: " during the fault",
  after: " once it was over",
};

// k6 exits non-zero when a limit is missed; this hands the numbers to the factory.
export const summary = (names) => (data) => {
  const plain = {
    [names.failed]: "share of requests that failed",
    [names.time]: "response time in ms",
    dropped_iterations: "requests that could not be sent on time",
  };
  const m = data.metrics;
  const round = (value) => Math.round(value * 10) / 10;
  let text = "";
  for (const [name, metric] of Object.entries(m)) {
    for (const [rule, result] of Object.entries(metric.thresholds || {})) {
      if (result.ok) continue;
      const measured = metric.values[rule.split("<")[0]];
      const [what, phase] = name.split(/[{}]|phase:/).filter(Boolean);
      text += `limit missed: ${plain[what]}${WHEN[phase] || ""} was ${round(measured * 1000) / 1000}, must be ${rule}\n`;
    }
  }
  const metrics = { failed_share: Math.round(m[names.failed].values.rate * 1e4) / 1e4 };
  if (m[names.count]) metrics.requests_per_s = round(m[names.count].values.rate);
  if (m[names.time]) metrics.p95_ms = round(m[names.time].values["p(95)"]);
  return { stdout: `${text}factory-metrics ${JSON.stringify(metrics)}\n` };
};
