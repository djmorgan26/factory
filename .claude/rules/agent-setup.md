---
paths:
  - "AGENTS.md"
  - "apm.yml"
  - ".apm/**"
  - ".claude/**"
  - ".agents/**"
  - ".codex/**"
  - ".github/hooks/**"
  - ".github/instructions/**"
---

- The source is `AGENTS.md`, `apm.yml` and `.apm/`. Everything else here is generated: change the source, then run `uv run apm install` and commit source, output and `apm.lock.yaml` together.
- Never add a `CLAUDE.md`; it would hide `AGENTS.md` from Claude Code.
- Where a rule belongs (hook, scoped instruction, skill or `AGENTS.md`): [docs/context.md](../../docs/context.md) and the agent-context skill.
