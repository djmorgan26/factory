# Practice app

A tiny shop with planted problems. It is the yardstick for the factory's inner loop: every task has hidden acceptance tests and a known-good fix, so a worker's result can be scored automatically.

| Task | Kind | Difficulty | What a worker must do |
|---|---|---|---|
| T01 | bug | easy | Make the cart charge for quantity |
| T02 | feature | medium | Add discount codes read from a data file |
| T03 | bug | easy | Round tax to exact cents, half up |
| T04 | bug | medium | Stop overselling stock; add release |
| T05 | change | medium | Move tax rates out of code into config |
| T06 | feature | hard | Bulk pricing tiers, rounded per line |

Each task folder holds `task.toml` (the task and its acceptance criteria), `tests/` (hidden tests, tagged with criterion IDs) and `solution/` (files that apply the known-good fix). Tasks are checked in a temporary copy of the app, so the hidden tests never sit where a worker could read them.

From the repo root:

```bash
uv run factory check examples/practice-app
```

```bash
uv run factory task verify --all --root examples/practice-app
```

This one proves every task fails as shipped and passes with its fix.

## Is it ready for real use?

`shop/api.py` serves the shop over HTTP, and `deploy/` runs it on Kubernetes. `factory.toml` lists the probes, their limits and their tools; the k6 scripts are in `probes/`.

| Probe | Kind | Holds when |
|---|---|---|
| `odd-input` | property | No generated request, valid or not, gets an answer the API's schema does not allow |
| `steady-load` | load | 40 orders a second for 20 seconds: 95% answered within 500 ms, at most 0.1% fail |
| `more-replicas-more-orders` | scale | 2 and 4 replicas each reach at least 70% of perfect growth from 1 |
| `survives-lost-replicas` | chaos | Callers see at most 1% failures while replicas restart and one is taken away |
| `attack-scan` | security | ZAP finds nothing at warning level or above |

```bash
uv run factory readiness run --root examples/practice-app
```

Add `--only steady-load` for one probe, and `--keep` to reuse the cluster (`uv run factory readiness clean` removes it). The probes check that the service holds up, not that prices are right: the planted bugs are for the tasks above.
