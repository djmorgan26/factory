// One HTTP request, sent in the shapes that shapes.js describes.
//   Request   METHOD, REQUEST_PATH, BODY, HEADERS (a JSON object), EXPECT (status codes)
//             NEW_CONNECTIONS "true" opens one for every call
//   Sign-in   AUTH_HEADER and AUTH_VALUE, when the probe has a user
import http from "k6/http";
import { env, limits, phaseNow, scenarios, summary } from "./shapes.js";

const NAMES = { count: "http_reqs", failed: "http_req_failed", time: "http_req_duration" };
const statuses = (text) => http.expectedStatuses(...text.split(",").map(Number));
const expected = statuses(env.EXPECT || "200,201,202,204");
const expectedDuring = statuses(env.EXPECT_DURING || env.EXPECT || "200,201,202,204,503");

export const options = {
  scenarios,
  // A new connection for each call spreads calls over every replica.
  noConnectionReuse: env.SHAPE === "capacity" || env.NEW_CONNECTIONS === "true",
  thresholds: limits(NAMES),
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

export const handleSummary = summary(NAMES);
