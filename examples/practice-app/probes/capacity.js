// As many orders as the app can take: the number that must grow with replicas.
import { order, report } from "./lib.js";

export const options = {
  vus: Number(__ENV.USERS),
  duration: __ENV.DURATION,
  noConnectionReuse: true, // spreads calls over every replica
  thresholds: { http_req_failed: ["rate<=0.01"] },
};

export default order;
export const handleSummary = report;
