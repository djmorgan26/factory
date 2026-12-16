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

The second command proves every task fails as shipped and passes with its fix.
