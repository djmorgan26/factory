# factory

A software factory: agents turn clear intent into verified, running software, and every change ships with the evidence that proves it.

It is built to run on a laptop first, swap any part (model, agent SDK, workflow engine, cloud) when something better comes along, and work inside locked-down enterprise networks.

**Status:** Phase 1, the inner loop: the practice project, the check runner and sandboxes work. Next: the first worker. Progress is tracked in [issue #2](https://github.com/djmorgan26/factory/issues/2).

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
