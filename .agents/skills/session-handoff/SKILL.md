---
name: session-handoff
description: Brings a working session to a clean, resumable state before it ends, so the next session (or person) can continue without the conversation. Use when nearing usage or context limits, before stopping for the day, or when asked to hand off. Not for routine progress updates.
---

# session-handoff

The next session starts with only the repo, the tracker and memory. Leave nothing important in the conversation.

1. **Stop starting work.** Finish or park what is in flight; don't open new threads.
2. **Make every change durable.** Nothing uncommitted anywhere, including agent worktrees: merge what is ready and green, push the rest as draft PRs, and say in each body what remains.
3. **Account for background work.** For each running agent, job or deploy, note what it is, where its output will land (PR, issue, run URL), and what to check.
4. **Capture undone work as issues.** Requests, bugs found and follow-ups become issues with enough context to act on; decisions waiting on the owner are stated as questions.
5. **Write the handoff where it will be found:** a comment on the current tracking issue with what changed (merged PRs), what is in flight, open decisions, known breakage, and the next steps in order. Link everything rather than restating it.
6. **Update memory** only with durable facts and preferences learned this session, not task state.
7. **Verify the end state:** the default branch is green, `git status` is clean, no stray worktrees or branches remain without a reason.

Report the handoff link and anything that could not be made clean.
