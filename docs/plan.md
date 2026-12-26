# Factory plan

The full plan for the factory: what it is, how it is built, and the order it grows in. The [North Star](../NORTH_STAR.md) says why and grades progress. Decisions with their reasons live in [docs/decisions](decisions/). This file is the map; when the code disagrees with it, fix one of them in the same PR.

**Contents**

1. [The shape](#1-the-shape)
2. [Layers and seams](#2-layers-and-seams)
3. [Building blocks](#3-building-blocks)
4. [Contracts](#4-contracts)
5. [How the parts work](#5-how-the-parts-work)
6. [Inference and cost](#6-inference-and-cost)
7. [Phases](#7-phases)
8. [Alignment and redesign](#8-alignment-and-redesign)
9. [Open questions](#9-open-questions)

---

## 1. The shape

The factory has four parts that talk only through a few versioned contracts:

| Part | Job |
|---|---|
| **Intent** | Specs with acceptance criteria that have stable IDs and say how each one is proven |
| **Work** | Agents doing tasks in sandboxes, coordinated by workflows |
| **Proof** | A harness the factory cannot change, which runs checks and writes evidence |
| **Operations** | Watching what runs, and turning problems back into work |

Every outside tool (model, agent SDK, workflow engine, tracker, cloud) plugs in behind one of those contracts, so any of them can be replaced.

## 2. Layers and seams

| # | Layer | Job | First choice | Seam (how it is swapped) |
|---|---|---|---|---|
| 1 | Interfaces | People and agents get in | Control center, `factory` CLI, MCP server, tracker, chat | Factory API |
| 2 | Factory API | One API, one read model | FastAPI | OpenAPI schema |
| 3 | Orchestration | Workflow state, checkpoints, human steps, fan-out | LangGraph + Postgres | `Orchestrator` interface |
| 4 | Events | Connect workflows and triggers | Postgres queue, later a managed bus | CloudEvents envelope |
| 5 | Worker | The agent loop that changes code | Deep Agents and Pi, compared with `factory eval`; Claude Code next | `Worker` interface |
| 6 | Sandbox host | Where a worker runs, with no credentials inside | Docker locally, CI runners, then Kubernetes pods (gVisor or Kata), then kagent | `Sandbox` interface, A2A |
| 7 | Capabilities | Skills, tools, hooks, scripts, templates | APM packages, an MCP gateway | Agent Skills, MCP |
| 8 | Model gateway | The only way to reach models; budgets, tiers, guardrails | LiteLLM | OpenAI-compatible API plus tier names |
| 9 | Classifiers | Fast typed decisions with a confidence | Jev-style logit scoring over open models | `Classifier` interface |
| 10 | Harness | Checks, test environments, evidence | Its own service plus CI | `Check` plugin interface, in-toto |
| 11 | Data | State, memories, evidence, artifacts | Postgres + pgvector, object storage, Git, a registry | Storage interfaces |
| 12 | Platform | Identity, network, secrets, observability | OIDC (Entra or Keycloak), a vault, OpenTelemetry to Grafana | OIDC, OTel |
| 13 | Infrastructure | Where it all runs | Docker Compose, k3s, Terraform, Helm, GitHub Actions | OCI images, Helm values, Terraform modules |

**How a component is swapped:** write an adapter, pass that interface's conformance suite, run a bake-off on a frozen set of real past tasks (pass rate, cost, time), then switch by config. A swap is a PR, not a rewrite.

**How the named tools relate:** LangGraph decides what happens next and remembers where every run is. A worker (Deep Agents, Pi or another harness) does one task. kagent is where workers run on Kubernetes. LiteLLM is the only door to models. None of them knows about the others.

## 3. Building blocks

Ask in order and stop at the first yes:

| # | Question | It is a |
|---|---|---|
| 1 | Must it happen whatever the model decides? | **Policy**, enforced at the gateway, proxy, CI and branch rules, plus a **hook** for fast local feedback |
| 2 | Is it a repeatable, deterministic step? | **Script or MCP tool**, tested like code |
| 3 | Does it connect to an outside system? | The **CLI** if models already use it well (gh, az, aws, gcloud, terraform, helm, kubectl); an **MCP connector** if several roles need it; otherwise a script inside a skill |
| 4 | Is it know-how and judgment for a kind of task? | **Skill** |
| 5 | Does it own an outcome over many steps? | **Agent role**, defined by a manifest: model tier, skills, tools, permissions, budget, context |
| 6 | Is it a starting point for a repo, pipeline or infrastructure? | **Template** |
| 7 | Is it a process across several roles? | **Workflow** (a graph) |
| 8 | Is it an always-on fact? | One line in a small **AGENTS.md** |
| 9 | Is it reference knowledge? | A **references/** file that a skill loads only when needed |

**Hooks across agent tools:** hook logic lives in Python scripts. Claude Code hooks, Pi extensions and other tools' hooks only call those scripts. Enforcement repeats on the server side (CI, gateway, proxy), because not every tool has hooks.

**Few skills:** start with about 12 core skills, each with modes: spec, plan, implement, add tests, review, fix checks, diagnose, infrastructure as code, deploy and verify, docs, write a skill, onboard a repo. Readiness checks (load, chaos, security scans) are harness code, not skills. Expert knowledge is reference files. Tool packs (Azure, AWS, GCP, Databricks, Palantir, JFrog, Jira) install only where a project uses them. A new skill is added only when an eval shows a gap.

## 4. Contracts

Versioned JSON Schemas in `contracts/`. Everything else is validated against them, and v1 and v2 can run side by side during a migration.

| Contract | Pins down |
|---|---|
| Event envelope and catalog | CloudEvents fields plus project, work item, trace and schema version; every event type with its producer and consumers |
| Work item states | draft, ready, building, verifying, awaiting review, merged, rechecked, released, closed; plus blocked, held, needs human |
| Spec | Feature ID, goal, criteria with IDs (each with its check, environment and level), non-goals, assumptions, change log with reasons |
| Run record | Run, workflow, role, model tier and model, skill versions, tokens, cost, outcome, escalations |
| Handoff note | Goal, decisions, open items, references |
| Check result | Check, subject, verdict, evidence links, duration |
| Evidence manifest | Criteria and results, which checks ran and why, scans, trace IDs, versions, approvals, file hashes; signed |
| Agent role manifest | Model tier, skills, tools, permissions, budget, context tiers |
| Environment profile | Network mode, registry, identity provider, endpoints, secret references |
| Policy | What agents may do by environment, blast radius and cost; tool and host allowlists |
| Tracker operations | Create issue, comment, change status, link PR, subscribe to new work |
| Classifier decision | Question, allowed answers, answer, confidence, engine, threshold, fallback taken |

## 5. How the parts work

### Agents, status and parallelism

- **Talking:** agents never chat freely. They hand off through typed notes, shared artifacts (issues, specs, PRs, decision records) and events. A2A is used only at the runtime boundary. Every run can be debugged and replayed.
- **Status:** one state machine is the truth. Tracker labels or Jira statuses mirror it through the adapter; the control center reads it.
- **Parallelism:** planning produces a dependency graph of slices; independent slices fan out. Each slice gets its own branch and sandbox. A worker leases a module so two workers do not edit the same area. A merge queue serializes merges; conflicts go back for a rebase.
- **Concurrency limits:** per project, per budget and per outside rate limit. Review capacity is back-pressure, so agents never outrun reviewers.

### Security: sandboxing, policy, RBAC, identity, network

- **Four kinds of isolation:** agent code (containers with no credentials, read-only base, allowlisted egress through a proxy, resource limits); the app under test (a PR environment with quotas and network policies); destructive tests (their own environment, approved scope only); real cloud fixtures (short-lived, tagged with owner and expiry, budgeted, removed by a janitor).
- **Credentials never enter a sandbox.** The gateway or proxy adds them on the way out.
- **One policy file, enforced in five places:** the MCP gateway (tools), the egress proxy (hosts), Git rules (no pushes to main, required checks), Kubernetes admission, and infrastructure checks.
- **RBAC for three kinds of subject:** people (platform roles and project roles), agents (each role has its own identity and permission profile) and services. Roles come from OIDC groups (Entra in Azure shops, Keycloak locally).
- **Identity:** workload identity and CI OIDC federation, so there are no long-lived secrets. On-behalf-of tokens when results must match what the user may see. Vault-held API keys only as a fallback. Agents get no elevated access of their own.
- **Network modes:** `public`, `proxied` or `private`. Private means private endpoints and DNS, egress only through a corporate proxy, packages only through an artifact registry, self-hosted runners, and polling or in-network runners instead of inbound webhooks.
- **Outside content is data, never instructions.** There is a kill switch and an audit log tied to traces.

### Environments and configuration

- **Two questions, kept separate:** where apps run (laptop, CI, PR environment, dev, stage, prod) and where agents run (local sandbox, CI runner, cluster pods).
- **Config layers:** defaults, then organization profile, environment, project, run. One typed schema, validated at startup. A setting has the same name everywhere; secrets appear only as references (`vault://...`). `factory config explain <key>` shows where a value came from. A drift check compares the schema, `.env.example`, CI variables, the vault, Terraform outputs and Helm values.
- **Profiles:** `personal` (public cloud, GitHub, public registries), `enterprise` (private network, proxy, artifact registry, Entra) and `enterprise-sim`, which runs on a laptop with egress blocked except through a local proxy, packages only from a local mirror, Keycloak standing in for Entra, and no public endpoints. Passing `enterprise-sim` is how we prove enterprise readiness before anyone pays.

### Requirements that change

- **Every criterion is provable:** it names its check, its environment and its level (PR, release, or operating target). No check means it is not a criterion yet.
- **Definition of ready, automated:** measurable thresholds with units, an environment that exists, non-functional targets (SLA, SLO, load, RTO and RPO, data classification), an enterprise checklist (registry, proxy, identity, network path, approvals), no open questions, and few enough criteria that one slice is one PR.
- **Ambiguity is explicit:** open questions block ready. Assumptions are allowed with an owner and an expiry, and mark their criteria provisional. Spikes resolve unknowns on a time box.
- **Changes do not ripple:** tests reference criterion IDs, never issue numbers. Thresholds and examples live in the spec, and tests read them, so changing a number edits one line. Acceptance tests go through a thin driver layer, so a UI or API change touches one adapter. A requirement change is a spec PR; an impact step finds everything tagged with the changed IDs (tests, code, docs, runbooks, dashboards, alerts) and plans only that work.

### Harness and testing

The harness lives apart from the factory and gets its own review. A risk classifier picks test tiers, and it can only add tests, never remove the always-on layer.

| Kind | Tools | When |
|---|---|---|
| Static | Lint, types, secrets, CodeQL or Sonar, Checkov, licenses | Every push |
| Unit and mutation | pytest or vitest; mutation testing on changed code | Every PR |
| Property-based | Hypothesis, fast-check; Schemathesis from an API's schema; Bombadil for web UIs | Where it fits |
| Contract | Consumer and provider tests | API changes |
| Integration and end to end | PR environment, Playwright golden paths | Risky changes |
| Load and scale | k6 or any tool in a container, on a local cluster (`factory readiness run`): a steady rate against the targets, then growth with replicas | Release, nightly |
| Chaos | Timed kubectl faults under steady load, on the same cluster; Chaos Mesh when network faults matter; deterministic simulation in the Antithesis style | Release, nightly |
| Security | ZAP on the same cluster, a pen-test package, SBOM, Trivy, signing | PR and release |
| Recovery, accessibility, AI evals | Drills, axe, eval suites | Release, or by app type |

Flaky tests are quarantined with an owner. Skips expire. Time and randomness are injected. A weekly report shows what each test is worth.

### Classification

Rules first, a Jev-style classifier second, an LLM last. A Jev-style classifier returns a typed answer from a fixed set with a calibrated confidence, by scoring the allowed answers instead of generating text, so it answers in milliseconds. Below a configured confidence, the decision falls back to the next level or to a person.

Uses: test depth and risk tier, model tier, escalation, stuck-run detection, issue triage and duplicates, alert grouping, data and PII classification.

Engines behind the `Classifier` interface: a local Simple Jev server (open source, free), a logprob adapter over Ollama or LiteLLM, and the hosted Jev API for customers who want it. Every classifier has a labeled eval set built from history; engines are compared on accuracy, calibration and speed.

### Observability and troubleshooting

- OpenTelemetry everywhere, using the GenAI conventions for agent spans. **One trace per work item** across workflow steps, model calls, tool calls, checks, deploys and app telemetry.
- Grafana (metrics, logs, traces) first; Langfuse for agent traces when the machine or cluster can afford it. Any backend can be swapped because everything speaks OTel.
- Agents use it too: read-only query tools for the diagnose skill, before-and-after comparisons on every deploy, alerts that start work, traces mined for improvements.
- The factory has its own SLOs: run success rate, time to PR, queue depth, dead-lettered events, cost per merged PR, review wait.
- **Troubleshooting:** every run can be replayed exactly, or rerun with another model or skill to compare. Failed runs get a debug bundle. Stuck runs are detected. Runbooks are references for the diagnose skill, and every incident adds one.

### Memory, learning and self-healing

- **Memory tiers:** working memory in the workflow state, thrown away after the run; episodic memories in Postgres + pgvector, scored once the outcome is known; lessons that keep proving useful, promoted by PR into skills or AGENTS.md. Raw memories are suggestions; reviewed markdown is the truth.
- **Self-healing apps:** alert, diagnosis, a failing test that reproduces it, a fix PR, verification in dev. A person merges. Dev may roll back on its own.
- **Self-healing factory:** retries, an escalation ladder (retry, stronger model, person), a janitor, dead-letter handling, an automatic pause on budget or anomalies.
- **Self-improvement:** proposed changes pass evals, then a person approves. Every escaped bug becomes a harness check.

### Evals and harness optimization

Five levels: skills (trigger and task tests on the weakest model in use), roles (fixed tasks per role), end to end (real past issues on frozen repo snapshots), the harness itself (planted bugs, measuring how many it catches) and classifiers. A change is kept only if quality holds or improves at equal or lower cost. New models and SDKs shadow real work before any switch. Each role has a context budget tracked over time.

### Simulation, cheapest first

1. A mock model gateway and recorded runs, for fast free development and CI.
2. A practice project: a small app with planted issues and known fixes that runs the full loop nightly as the factory's regression test and its public demo.
3. Simulated people (requirements author, reviewer, approver) to exercise human steps and timeouts.
4. The `enterprise-sim` profile.
5. A copy of an app's environment with replayed traffic, faked dependencies and injected failures; deterministic simulation at the far end.

### CI/CD, templates and infrastructure

- **GitHub Actions:** reusable workflows in a templates repo, composite actions, OIDC to clouds, Environments with protection rules, rulesets, a merge queue, self-hosted runners for private networks.
- **Templates** (copier) for repos, services, pipelines, Dockerfiles, Helm charts that work under a path prefix, and Terraform modules. `copier update` keeps existing repos current. Skills tell agents to start from a template instead of writing a pipeline from scratch.
- **Containers:** pinned base images from the registry, multi-stage, non-root, SBOM, signed.
- **Terraform:** modules for the landing zone, PR environments and test fixtures; remote state only; plan on the PR; apply only through the workflow. **Helm:** one chart per app type with per-environment values. GitOps only if drift appears.

### Integrations

Core: GitHub as a GitHub App, and one tracker adapter with GitHub Issues and Projects and Jira implementations. Packs by profile: Azure (az plus the read-only Azure MCP server), AWS and GCP (their CLIs and MCP servers, with OIDC), Databricks, Palantir, JFrog, notifications (Teams, Slack, email), wikis (read-only). Agents use CLIs to inspect and diagnose, and change infrastructure only through PRs.

### Governance and evidence

Every change gets an evidence manifest, signed as an in-toto attestation, with SLSA provenance on builds, stored immutably. Releases roll up their changes. Gate definitions are configuration and become checklists; agents draft governance documents; people approve.

### Control center

It answers four questions: what needs me, what is running, what is stuck, what it costs. Every number links to its source; it stores no data of its own and reads through the factory API. Views, in build order: home, live runs, projects (requirement to criterion to status), review queue, human steps, evidence, governance, budget, quality, platform health. Calm and dense, keyboard first with a command palette, live updates, role aware. Deep metrics stay in Grafana.

### Scaling and cross-platform

Growth: one person with one repo, then many repos, one team, many teams. Runtime moves from laptop to CI to cluster; events from Postgres to a managed bus; isolation follows three tenancy tiers (shared cluster, dedicated pool, separate copy). Cross-platform: Python through uv, Node for Pi and the UI, a devcontainer, and a CI matrix on Linux, macOS and Windows for the CLI and scripts.

## 6. Inference and cost

### Who uses which model

| Job | Uses | Why |
|---|---|---|
| Building the factory itself | Claude Code on the owner's subscription | Ordinary individual use; best quality; no extra cost |
| Factory worker, early | A Claude Code worker adapter (unmodified binary, the user's own sign-in), used lightly | Real quality while the loop is tuned, within the terms |
| Deep Agents and Pi workers | Either, through LiteLLM: free providers for plumbing, a capped paid budget from phase 4 | Proves the seam, and matches how enterprises will run it |
| Fast tier and classifiers | Local models (Ollama) and Jev-style scoring | Small, quick, free |
| Weakest-model eval target | A free or local model | Skills must work on weak models, so free models are the test, not the workhorse |
| Customers | Their own model endpoints and credentials through LiteLLM | Required by enterprises; keeps usage billed to them |

Product rule from the Claude Code terms: the product may run the unmodified Claude Code binary only with each user signing in with their own subscription or key, and never resells or routes Claude usage on their behalf. Third-party agents such as Pi need an API key or other providers.

Free providers to wire into LiteLLM: Gemini free tier, Groq, OpenRouter free models, GitHub Models, Cerebras, and local Ollama. Never send secrets or customer data to a free tier that trains on prompts.

### Spending

| Phase | Spend | Monthly |
|---|---|---|
| 0 to 3, local | Docker on the laptop, existing subscription, free models | $0 extra |
| 4, evals | Capped API budget in LiteLLM | about $25 to $75 |
| 5, triggers | GitHub Actions (free on public repos) or a self-hosted runner | $0 to $25 |
| 6, hosted demo | A small VM with k3s, or a small managed cluster, off when idle | about $30 to $300, priced before spending |

Rough task cost at current Claude list prices: about $0.55 on Sonnet 5.5 or $1.10 on Opus 5.5 for a typical coding task, a few cents on Haiku 5.5. Measured cost per task replaces these estimates once runs exist.

### Local machine budget (owner's MacBook Air M4, 16 GB)

Docker gets about 8 GB. Always on: the core group (about 2 GB) and observability (about 1.5 GB). On demand: a local k3s cluster (up to 4 GB, set in `[readiness]`). Deferred: Langfuse (3 to 4 GB). Local models: 4B class only, for the fast tier and classification. The Air has no fan, so sustained load tests run in CI or the cloud. Ports 5000 and 7000 belong to macOS AirPlay and are never used.

## 7. Phases

Order: get the inner loops working well, connect them, optimize, automate the triggers, then go event-driven. Each phase ends at a gate in the North Star, followed by an alignment review.

| Phase | Builds | Gate |
|---|---|---|
| **0. Foundations** | Contracts, config schema and profiles, repo layout, the `factory` CLI with `doctor`, decision records, a mock model gateway, the local stack (Postgres, LiteLLM, Grafana) in Docker Compose | `factory doctor` passes on three operating systems; the stack starts with one command; a fake run produces a trace and a run record |
| **1. Inner loop: one task** | `Worker` interface with Deep Agents and Pi adapters, a local sandbox, the check runner, fresh-context review, the evidence manifest, a PR | 10 real issues become PRs, most merged without rework; the same task works on both adapters |
| **2. The other inner loops** | Planning (idea, spec, slices, definition of ready), verify (classifier, PR environment on local Kubernetes, end-to-end tests), diagnose (traces to a failing test), first Jev-style classifier | Each loop runs end to end on the practice project, started by hand |
| **3. Connect** | LangGraph build and verify workflows, the state machine, the tracker adapter, human steps, control center v0 | An issue goes from idea to merged PR with the owner only answering questions and approving |
| **4. Optimize** | All five eval levels, model tiers and escalation, context budgets, classifiers trained on history, cost dashboards | Evals decide every skill and model change; cost per merged PR drops |
| **5. Automate triggers** | CI triggers on labels and PRs, scheduled janitor, maintenance and docs jobs, workers in CI runners | Work starts without the owner; the owner only reviews |
| **6. Event-driven** | Event bus, watch and self-healing, improve, curate and alignment workflows, the kagent pilot, Terraform and Helm for the factory, the enterprise profile, multi-project tenancy | An alert in dev becomes a merged fix nobody started; a second project onboards from a template |

From phase 3 on, the factory's own backlog runs through the factory.

### Phases 0 and 1 in practice: verification first

A loop is only as good as its checks, so phase 0 builds only what the inner loop needs (a small config file, the task, check result and run record contracts, and a CLI skeleton), and phase 1 is built in this order. LiteLLM, Grafana, LangGraph and the control center wait until the loop works.

| Step | Builds | Why here |
|---|---|---|
| 1 | Practice project: a small app with tasks, each with hidden acceptance tests and a known-good fix | The yardstick: eval set, nightly regression run and public demo |
| 2 | Check runner: runs a repo's checks from config and returns structured results with the useful part of each failure | The core of verification, and what the worker gets back |
| 3 | Sandbox: a container per task with no credentials, limited egress and resource caps | Lets the worker run unattended and safely |
| 4 | `Worker` interface with Deep Agents and Pi adapters ([0016](decisions/0016-agent-harnesses.md)) | Proves the swappable seam |
| 5 | Loop runner: retries with check output as feedback, round cap, stuck detection, budget | Turns one attempt into a loop that converges or stops cleanly |
| 6 | Fresh-context review | The maker never grades its own work |
| 7 | Run record and evidence manifest, with a trace ID | Every run is debuggable, replayable and provable |
| 8 | Score the loop on every practice task (`factory eval`): pass rate, rounds, time, cost | The first real metric; every later change is judged by it |
| 9 | Readiness probes on a local cluster ([0017](decisions/0017-readiness-tests.md)) | Scale, faults and attacks are proven for free, before any cloud |

## 8. Alignment and redesign

Rework will happen. The goal is to make it cheap, deliberate and visible.

- **The North Star** is the yardstick. It changes only by PR with a reason.
- **The alignment review** ([template](alignment-review.md)) runs at every phase gate, every two weeks, and early when warning signs spike. It grades each goal 0 to 3 with evidence, checks each principle, lists drift, asks what to throw away, and ends in one decision: continue, adjust the plan, redesign a part, or change the North Star.
- **Every decision record** says what would make us revisit it, so a redesign is a planned event.
- **Architecture tests** enforce the principles in CI (for example, the core never imports a vendor SDK; skills contain no hardcoded values).
- **Versioned contracts** let old and new run side by side during a migration.
- **Spikes before commitments:** a short throwaway experiment comes before any large bet.

The review starts as a checklist the owner and an agent run together, and becomes an automated alignment workflow in phase 6.

## 9. Open questions

| Question | Needed by |
|---|---|
| License: Apache-2.0 for adoption, or an open-core split for selling | Before the repo goes public |
| Public repo now or later | Phase 0 |
| First real project after the practice app | Phase 1 |
| Which hosted cloud for the phase 6 demo (Azure to match enterprise buyers, or the cheapest) | Phase 5 |
| TypeSafe Jev pricing and terms, if offered as a hosted engine | Phase 4 |
| Bombadil and Antithesis: confirm current capabilities and licensing | Phase 2 |
