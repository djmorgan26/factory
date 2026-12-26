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

### Prove it holds up

Load, scale, chaos, property and security tests on a throwaway Kubernetes cluster inside Docker. Free, repeatable, and unable to reach anything outside it. The first run downloads the test tools (about 4 GB).

```bash
uv run factory readiness run --root examples/practice-app
```

Behind a proxy that re-signs TLS, set `FACTORY_CA_BUNDLE` to your certificate file.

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
