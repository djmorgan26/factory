---
name: parallel-work
description: Splits work into independent slices and runs them at the same time with separate agents, worktrees and pull requests, then integrates them without losing quality. Use when two or more pieces of work could proceed at once, when planning a phase or backlog, or when one task has separable parts. Not for a single small change.
---

# parallel-work

Parallel work is how a factory gets to the outcome faster; checks, review and evidence are how it stays good. Default to parallel whenever slices do not depend on each other's unfinished output.

## Steps

1. **Map the work.** For each slice, list the files it owns, the contracts it uses or produces, and what it depends on.
2. **Cut along ownership.** Each file has one owner. Shared files get small, append-only edits that are easy to merge. If slices need a shared interface, define it first, or give it to one slice and let the others code against its shape.
3. **Serialize only real dependencies.** A slice that needs another's output waits; everything else starts now.
4. **Size to capacity.** Run as many slices as the machine and the reviewer can absorb. Fewer at once for heavy jobs (containers, large builds).
5. **Write a self-contained brief per slice:**
   - the goal and the issue it serves;
   - what to read first;
   - the files it owns and the files that are off limits;
   - how to verify, with exact commands;
   - the definition of done;
   - who merges.
6. **Isolate each slice:** its own worktree, branch and pull request.
7. **Integrate.** Review each PR on its own merits. Merge in dependency order. When a PR conflicts, merge the base branch into it and rerun the checks; never force-push shared branches.
8. **Harvest.** Once a slice's area settles, turn what was learned into a skill or template.

## Done when

- [ ] Every slice merged or deliberately dropped, each with its checks green.
- [ ] No two slices edited the same lines without a reviewed resolution.
- [ ] Follow-up work is captured as issues.

## Escalate when

- Two slices need incompatible changes to a shared interface.
- Slices start overlapping in scope while running.
- Resource limits (memory, rate limits, paid quotas) would be exceeded.
