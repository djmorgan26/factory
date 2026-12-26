// Checks pages against the accessibility rules a machine can judge (axe-core), in a browser.
//   PAGES     paths, separated by spaces
//   FAIL_ON   minor, moderate, serious or critical: this and worse fail
//   IGNORE    rule names to leave out, separated by spaces
import { readFileSync } from "node:fs";
import { chromium } from "@playwright/test";
import { keep } from "./keep.mjs";

const env = process.env;
const LEVELS = ["minor", "moderate", "serious", "critical"];
const words = (text) => (text || "").split(/\s+/).filter(Boolean);
const level = LEVELS.indexOf(env.FAIL_ON);
if (level < 0) throw new Error(`FAIL_ON must be one of ${LEVELS.join(", ")}`);
const axe = readFileSync("/probe/node_modules/axe-core/axe.min.js", "utf8");
const rules = Object.fromEntries(words(env.IGNORE).map((name) => [name, { enabled: false }]));

const browser = await chromium.launch();
const context = await browser.newContext({
  bypassCSP: true, // the checker is a script the page's own rules would block
  extraHTTPHeaders: env.AUTH_HEADER ? { [env.AUTH_HEADER]: env.AUTH_VALUE } : {},
});
let [serious, lesser, broken] = [0, 0, 0];
for (const path of words(env.PAGES)) {
  const page = await context.newPage();
  try {
    const answer = await page.goto(env.TARGET_URL + path, { waitUntil: "load", timeout: 20000 });
    if (!answer.ok()) throw new Error(`answered ${answer.status()}`);
    await page.evaluate(axe);
    const { violations } = await page.evaluate((r) => window.axe.run({ rules: r }), rules);
    const bad = violations.filter((v) => LEVELS.indexOf(v.impact) >= level);
    serious += bad.length;
    lesser += violations.length - bad.length;
    for (const v of bad) {
      const where = v.nodes[0].target.join(" ");
      console.log(`${path}: ${v.help} (${v.impact}, ${v.nodes.length} places, first ${where}; rule ${v.id})`);
    }
    if (bad.length) keep(`page${path}.png`, await page.screenshot({ fullPage: true }));
  } catch (problem) {
    broken += 1;
    console.log(`${path}: could not be checked: ${problem.message.split("\n")[0]}`);
  }
  await page.close();
}
await browser.close();
const numbers = { problems: serious, lesser_problems: lesser, pages_not_checked: broken };
console.log(`factory-metrics ${JSON.stringify(numbers)}`);
process.exit(serious || broken ? 1 : 0);
