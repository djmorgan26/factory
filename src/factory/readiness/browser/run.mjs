// node run.mjs journeys|pages: once, or again and again for AT_LEAST_S seconds, so that a
// fault can happen meanwhile. Stops at the first failure.
import { spawnSync } from "node:child_process";

const commands = {
  journeys: ["/probe/node_modules/.bin/playwright", "test", "--config", "/probe/browser/journeys.config.mjs"],
  pages: ["node", "/probe/browser/pages.mjs"],
};
const [command, ...args] = commands[process.argv[2]];
const end = Date.now() + 1000 * Number(process.env.AT_LEAST_S || 0);
let status;
do {
  status = spawnSync(command, args, { stdio: "inherit" }).status;
} while (status === 0 && Date.now() < end);
process.exit(status ?? 1);
