# 0019. Browser, queue, gRPC and WebSocket probes

- **Status:** Accepted
- **Date:** 2026-12-26

## Context
Load on one HTTP path says little about a web page, a queue worker or a gRPC service. The test cluster has no internet, so a browser test cannot fetch its tools there.

## Decision
- **Projects keep their own Playwright tests.** A probe runs them against the app in the cluster. Nothing has to be rewritten for the factory.
- **One browser image per run** is built on the machine, from Playwright's own image plus the test library, axe and every test folder. The image is large, and each different one would be copied into the cluster again.
- **Files leave a pod through its log.** A pod has no folder in common with the machine, and a log needs no extra rights or storage. File names are checked, because the app under test can influence what a probe prints.
- **The queue probe sees only the app's own HTTP paths:** numbered jobs in, a list of handled jobs out. It works with any queue, and does not need to know which.
- **Kills come several times.** One kill often lands while a worker is idle, and a probe with luck in it proves nothing. They come before the polite restart, because workers that ignore the stop signal live on for 30 seconds afterwards, do the work, and hide what the others lose.
- **gRPC and WebSocket use k6,** with the same shapes, limits and words as HTTP.

## Consequences
An app needs a path that lists handled jobs before the queue probe can run. Screenshots over 5 MB in total are left out, and the log says so. Automatic accessibility rules find only some problems, so a pass is not a claim of conformance.

## Revisit when
A project needs videos or traces, which are too large for a log.
