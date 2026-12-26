// Orders arrive at a fixed rate, however slow the answers get, as real customers do.
import { order, report } from "./lib.js";

export const options = {
  scenarios: {
    orders: {
      executor: "constant-arrival-rate",
      rate: Number(__ENV.RATE),
      duration: __ENV.DURATION,
      preAllocatedVUs: 20,
      maxVUs: 100,
    },
  },
  thresholds: {
    http_req_failed: [`rate<=${__ENV.MAX_FAILED_SHARE}`],
    http_req_duration: [`p(95)<${__ENV.MAX_P95_MS}`],
    dropped_iterations: ["count<1"],
  },
};

export default order;
export const handleSummary = report;
