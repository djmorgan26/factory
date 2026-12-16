# Alignment review

Copy this template into `docs/reviews/YYYY-MM-DD.md`, fill it in, and open a PR. It runs at every phase gate, every two weeks, and early when warning signs spike (many escalations, a principle broken, a burst of unplanned work).

**Date:**
**Phase:**
**Reviewers:**

## 1. Goals

Grade each goal in the [North Star](../NORTH_STAR.md): 0 no progress, 1 started, 2 close, 3 met. Every grade links to evidence (a metric, a run, a PR).

| Goal | Grade | Evidence | Trend since last review |
|---|---|---|---|
| G1 Trustworthy output | | | |
| G2 Fast loop | | | |
| G3 Cheap to run | | | |
| G4 Anyone can use it | | | |
| G5 Enterprise ready | | | |
| G6 Swappable parts | | | |

## 2. Principles

Pass or fail, with one example each.

| Principle | Pass or fail | Example |
|---|---|---|
| 1 Open standards at every seam | | |
| 2 Deterministic core, agents at the edges | | |
| 3 The maker never grades its own work | | |
| 4 Everything changes through a PR | | |
| 5 Nothing that can change is hardcoded | | |
| 6 One artifact everywhere | | |
| 7 Few, deep parts with plain names | | |
| 8 Rework is expected | | |

## 3. Drift

- Work since the last review that serves no goal:
- Work that touches a non-goal:
- Decision records whose "revisit when" condition is now true:
- Agent guidance to cut or move (see [docs/context.md](context.md)), and sources there to re-verify:

## 4. What should we throw away?

Required. Name at least one thing to delete, simplify or stop, or write why nothing qualifies.

## 5. Decision

Pick one and write the next actions as issues.

- [ ] **Continue** as planned
- [ ] **Adjust the plan** (which phase or item changes)
- [ ] **Redesign a part** (which part, and the decision record that will cover it)
- [ ] **Change the North Star** (open a separate PR to it)
