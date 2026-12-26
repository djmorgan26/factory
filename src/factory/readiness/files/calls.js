// One gRPC call, or one WebSocket message and its answer, in the shapes shapes.js describes.
//   PROTOCOL  grpc or websocket
//   grpc      GRPC_METHOD (package.Service/Method), BODY (the request as JSON), and PROTO, a
//             file in the project's probe files. Without PROTO the server is asked to
//             describe itself (gRPC reflection)
//   websocket REQUEST_PATH, MESSAGE, and EXPECT_TEXT, which one of the answers must contain
//   Sign-in   AUTH_HEADER and AUTH_VALUE, when the probe has a user
import grpc from "k6/net/grpc";
import { WebSocket } from "k6/websockets";
import { Counter, Rate, Trend } from "k6/metrics";
import { env, limits, phaseNow, scenarios, summary } from "./shapes.js";

const NAMES = { count: "calls", failed: "calls_failed", time: "call_ms" };
const calls = new Counter(NAMES.count);
const failed = new Rate(NAMES.failed);
const time = new Trend(NAMES.time);
const GIVE_UP_MS = env.SHAPE === "outage" ? 15000 : 30000;
const HOST = env.TARGET_URL.replace(/^\w+:\/\//, "").replace(/\/.*$/, "");

export const options = { scenarios, thresholds: limits(NAMES) };

const client = new grpc.Client();
if (env.PROTOCOL === "grpc" && env.PROTO) client.load(["/probes"], env.PROTO);
const signIn = env.AUTH_HEADER ? { [env.AUTH_HEADER.toLowerCase()]: env.AUTH_VALUE } : {};
const request = JSON.parse(env.PROTOCOL === "grpc" ? env.BODY || "{}" : "{}");
let connected = false;

const viaGrpc = () => {
  if (!connected) {
    client.connect(HOST, { plaintext: true, reflect: !env.PROTO, timeout: "10s" });
    connected = true;
  }
  const started = Date.now();
  const answer = client.invoke(env.GRPC_METHOD, request, { metadata: signIn, timeout: GIVE_UP_MS });
  if (answer.status !== grpc.StatusOK) {
    console.log(`grpc status ${answer.status}: ${answer.error && answer.error.message}`);
    return null;
  }
  return Date.now() - started;
};

const viaWebSocket = () =>
  new Promise((resolve) => {
    const url = `ws://${HOST}${env.REQUEST_PATH || "/"}`;
    const socket = new WebSocket(url, null, { headers: signIn });
    let started = 0;
    const end = (result) => {
      clearTimeout(timer);
      socket.close();
      resolve(result);
    };
    const timer = setTimeout(() => end(null), GIVE_UP_MS);
    socket.onopen = () => {
      started = Date.now();
      socket.send(env.MESSAGE);
    };
    socket.onmessage = (event) => {
      if (String(event.data).includes(env.EXPECT_TEXT || "")) end(Date.now() - started);
    };
    socket.onerror = () => end(null);
    socket.onclose = () => end(null); // closed before the answer; after it, this does nothing
  });

export default async function () {
  const tags = { phase: phaseNow() };
  let took = null;
  try {
    took = env.PROTOCOL === "grpc" ? viaGrpc() : await viaWebSocket();
  } catch (problem) {
    connected = false;
    console.log(String(problem));
  }
  calls.add(1, tags);
  failed.add(took === null, tags);
  if (took !== null) time.add(took, tags);
}

export const handleSummary = summary(NAMES);
