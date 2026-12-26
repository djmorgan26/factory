# factory

A software factory: agents turn clear intent into verified, running software, and every change ships with the evidence that proves it.

It is built to run on a laptop first, swap any part (model, agent SDK, workflow engine, cloud) when something better comes along, and work inside locked-down enterprise networks.

**Status:** Phase 1, the inner loop: checks, sandboxes, two swappable agent harnesses, the loop, review, evals and readiness tests work. Next: scoring them with a real model. Progress is tracked in [issue #2](https://github.com/djmorgan26/factory/issues/2).

## Try it

Needs [uv](https://docs.astral.sh/uv/) and git. Works on macOS, Linux and Windows.

```bash
uv run factory doctor
```

```bash
uv run factory check
```

```bash
uv run factory task verify --all --root examples/practice-app
```

`doctor` checks your machine, `check` runs the factory's own lint, format and tests, and `task verify --all` proves every practice task fails as shipped and passes with its known-good fix. See [examples/practice-app](examples/practice-app/) for the tasks.

With Docker running, run a command in a sandbox: an isolated copy of the project with no credentials, where only allowlisted hosts are reachable.

```bash
uv run factory sandbox run --root examples/practice-app -- uv run pytest -q
```

### Let an agent work

Two agent harnesses plug into the same loop: [Deep Agents](https://docs.langchain.com/oss/python/deepagents/overview) and [Pi](https://www.npmjs.com/package/@earendil-works/pi-coding-agent). Compare them on the same tasks. `--scripted` swaps the model for a free stand-in that replays known fixes, to see the whole path work without a key:

```bash
uv run factory eval --scripted --root examples/practice-app --workers deepagents pi
```

With a model (any OpenAI-compatible address, set under `[workers.model]` in `factory.toml`; the default is the local stack), drop `--scripted`, or give an agent one task. It works in a sandbox, gets failures back, and stops on limits set in `[loop]`. Your files do not change: the diff and its evidence land in `.factory/runs`.

```bash
uv run factory work T01 --worker deepagents --root examples/practice-app
```

### Check that your tests check something

```bash
uv run factory check --sabotage
```

This breaks each line you changed, one small way at a time, in a sandbox, and lists every break your tests did not notice. It works for Python, JavaScript and TypeScript. Settings go under `[sabotage]`; with `required = true` an agent has to fix weak tests before its work passes. The sandbox must be allowed to reach PyPI or npm.

### Test any app

Load, scale, chaos, property and security tests on a throwaway Kubernetes cluster inside Docker. Free, repeatable, and unable to reach anything outside it. You need Docker, not Kubernetes knowledge. With [uv](https://docs.astral.sh/uv) on macOS, Linux or Windows:

```bash
uv tool install git+https://github.com/djmorgan26/factory@v0.1.0
```

Then, in your own project:

```bash
factory init
```

```bash
factory readiness run
```

`init` finds your lint and test commands and your Dockerfile's port, and writes a `factory.toml` you can change. To test something already built, name it: `factory init --image nginx:1.29-alpine --port 80`.

| You have | Put in `[readiness]` | What happens |
|---|---|---|
| A Dockerfile, or any image, that answers HTTP | `port = 8080` | Deployed for you with sensible defaults |
| Your own Kubernetes files, with databases and the rest | `manifests = "deploy"` and `url` | Deployed as you wrote it |
| A library, a batch job, a command | neither | Your test commands run in your image |

- **Ready-made probes:** `factory readiness list` shows each with the question it answers. A probe can also be any container that exits 0 when the app holds.
- **Test the tests:** `factory readiness run --sabotage` breaks the app on purpose (slow answers, errors, cut connections, a bottleneck) without touching its code. A probe passes only if it notices.
- **Apps with sign-in:** name a test user once, and any probe can be that user. `private-data` checks that one user cannot read another's data. Values come from the secret store and never appear in config, logs or reports.
- **Broken dependencies:** `slow-dependency`, `broken-dependency` and `missing-dependency` show what callers see when a database or another service fails, and whether the app recovers by itself.
- **Worse than before:** `--against last`, or a saved `report.json`, fails a number that got much worse even if it still meets its limit. Compare runs from the same kind of machine.
- **What is in the image:** `image-contents` finds known vulnerabilities, secrets and unwanted licenses, needs no cluster, and saves a parts list (SBOM). To live with a finding for now, give a reason and an end date.
- **Breaking point:** `breaking-point` raises the rate until the app fails, and works out how many replicas a target rate would need.
- **Browser journeys:** point `browser-journeys` at a folder with your Playwright tests (`tests = "e2e"`). A failure shows its screenshot in the report. `accessible-pages` checks pages against the accessibility rules a machine can judge, which is some of them, not all.
- **More than HTTP:** `grpc-load`, `websocket-load`, and `no-lost-work`, which restarts and kills your workers and counts whether every queued job was handled once.
- **Slow leaks:** `long-run` fails when a replica keeps using more memory or CPU.
- **Reports:** each run leaves a web page for people, JUnit for any CI system and JSON for tools in `.factory/readiness/`.
- **Requirements:** list them once as `[[requirements]]` with an ID and text, and let probes say `proves = ["LOAD-1"]`. Every report shows which are proven, failed or not tested.
- **Proof for others:** each run also writes evidence with the exact image, limits and results. `factory readiness verify` shows whether anything was edited. With `sign: "true"` in the GitHub Action it is signed by the workflow itself, with no key to store, and `--repository owner/name` checks who signed. Sigstore's log is public, so it shows the repository's name.
- **Company registries:** `factory readiness images` lists every image a run needs. To pull them from your own registry, add `mirrors = { "docker.io" = "registry.example.com/dockerhub" }`; Docker's own sign-in is used.

On GitHub Actions, two steps run it on every pull request, show the result on the run page and keep the report:

```yaml
- uses: actions/checkout@v7
- uses: djmorgan26/factory@v0.1.0 # better: a commit you have reviewed
```

For [GitLab CI](examples/ci/.gitlab-ci.yml), [Jenkins](examples/ci/Jenkinsfile) and [Azure Pipelines](examples/ci/azure-pipelines.yml), copy the file. Any other CI system with Docker can run `factory readiness run` and read `.factory/readiness/*/junit.xml`.

Where privileged containers are forbidden, use a cluster your team already has. Every run gets its own namespace there, which is removed afterwards. Before any probe starts, it must be shown that pods cannot reach out of it and that CPU limits hold; otherwise nothing runs. Heavy load can still slow neighbors on the same nodes, so choose a test cluster.

```toml
[readiness.existing]
context = "team-tests" # its name in kubeconfig; never guessed
registry = "registry.example.com/readiness" # you can push, it can pull
```

```toml
[readiness.users]
alice = { secret = "ALICE_TOKEN" } # sent as "Authorization: Bearer ..."; header and prefix can change
bob = { secret = "BOB_TOKEN" }

[[readiness.probes]]
use = "private-data"
user = "alice"
other_user = "bob"
env = { PRIVATE_PATHS = "/orders/of/alice" }

[[readiness.probes]]
use = "missing-dependency"
dependency = "database:5432"
env = { REQUEST_PATH = "/stock" }
```

The first run downloads the test tools: about 1 GB, 3.5 GB more for the attack scans and 1 GB more for browsers.

Secrets are asked for by name; [.env.example](.env.example) lists them all. They live in Google Secret Manager, or in a local `.env` with `backend = "env"` under `[secrets]` in `factory.toml`. Every value expires.

```bash
uv run factory secrets check
```

## Start here

| Read | For |
|---|---|
| [NORTH_STAR.md](NORTH_STAR.md) | Why this exists, the goals it is graded against, and the current phase |
| [docs/plan.md](docs/plan.md) | The full plan: layers, building blocks, contracts, phases |
| [docs/decisions](docs/decisions/) | Each hard-to-reverse decision, its reason, and when to revisit it |
| [docs/alignment-review.md](docs/alignment-review.md) | The review template used at every phase gate |
| [docs/workflow.md](docs/workflow.md) | How work is tracked: issues, pull requests, links and history |
| [AGENTS.md](AGENTS.md) | Rules every agent follows in this repo |
| [docs/context.md](docs/context.md) | Where agent guidance lives: instructions, skills, agents, hooks, and how APM manages them |

## License

[Apache-2.0](LICENSE): use it, change it and ship it, also at work.
