// The project's own Playwright settings, if it has any, pointed at the app in the cluster.
import { existsSync } from "node:fs";
import { resolve } from "node:path";

const env = process.env;
const TESTS = env.TESTS;
const own = ["ts", "mts", "js", "mjs", "cjs"].map((e) => `${TESTS}/playwright.config.${e}`).find(existsSync);
const project = own ? (await import(own)).default : {};
const use = {
  baseURL: env.TARGET_URL,
  screenshot: "only-on-failure",
  ...(env.AUTH_HEADER ? { extraHTTPHeaders: { [env.AUTH_HEADER]: env.AUTH_VALUE } } : {}),
};
const here = (given) => resolve(TESTS, given || ".");

export default {
  ...project,
  testDir: here(project.testDir),
  outputDir: "/tmp/results",
  webServer: undefined, // the app already runs
  forbidOnly: true, // one test left on `.only` would hide all the others
  reporter: [["/probe/browser/reporter.mjs"]],
  use: { ...project.use, ...use },
  ...(project.projects && {
    projects: project.projects.map((p) => ({
      ...p,
      ...(p.testDir ? { testDir: here(p.testDir) } : {}),
      use: { ...p.use, ...use },
    })),
  }),
};
