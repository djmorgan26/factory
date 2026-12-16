---
name: parallel-work
description: Splits work into independent slices and runs them at the same time with separate agents, worktrees and pull requests, then integrates them without losing quality. Use when two or more pieces of work could proceed at once, when planning a phase or backlog, or when one task has separable parts. Not for a single small change.
---

# parallel-work

Default to parallel whenever slices do not depend on each other's unfinished output. Checks, review and evidence keep the speed from costing quality.

## Steps

1. **Cut along ownership.** Each file has one owning slice. Shared files get small, append-only edits. A shared interface is defined first, or owned by one slice while the others code against its shape.
2. **Serialize only real dependencies.** Everything else starts now, as many at once as the machine and the reviewer can absorb.
3. **Brief each slice so it can work alone:** the goal and issue, what to read first, files it owns and files that are off limits, exact verification commands, the definition of done, and who merges.
4. **Isolate:** one worktree, branch and pull request per slice.
5. **Integrate** in dependency order. On a conflict, merge the base branch in and rerun the checks.
6. **Harvest.** Once an area settles, turn what was learned into a skill or template.

## Done when

- [ ] Every slice merged or deliberately dropped, each with checks green.
- [ ] Follow-up work is captured as issues.

## Escalate when

- Two slices need incompatible changes to a shared interface, or start overlapping in scope.
- Resource limits (memory, rate limits, paid quotas) would be exceeded.
