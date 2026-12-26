// Prints failures in plain words, keeps their screenshots, and gives the numbers.
import { keep } from "./keep.mjs";

export default class Reporter {
  passed = 0;
  failed = 0;
  slowest = 0;

  onTestEnd(test, result) {
    if (result.status === "skipped") return;
    this.slowest = Math.max(this.slowest, result.duration);
    const title = test.titlePath().filter(Boolean).slice(1).join(" > ");
    if (result.status === test.expectedStatus) {
      this.passed += 1;
      return;
    }
    if (result.retry < test.retries) return;
    this.failed += 1;
    const why = (result.error?.message || result.status).replace(/\u001b\[[0-9;]*m/g, "");
    console.log(`journey failed: ${title}: ${why.split("\n").filter(Boolean).slice(0, 4).join(" | ")}`);
    for (const shot of result.attachments.filter((a) => a.contentType === "image/png" && a.path)) {
      keep(`${title}.png`, shot.path);
    }
  }

  onError(error) {
    console.log(`journeys could not run: ${error.message}`);
  }

  onEnd() {
    const numbers = { journeys_passed: this.passed, journeys_failed: this.failed };
    if (this.passed + this.failed === 0) console.log("journeys could not run: no test was found");
    console.log(`factory-metrics ${JSON.stringify({ ...numbers, slowest_ms: this.slowest })}`);
  }
}
