# How work is tracked

The rule: **track work at the level someone will want to find later, and no lower.** Everything leaves history, but not everything needs an issue.

## Where history lives

| Question someone asks later | Where the answer lives |
|---|---|
| Why does this project exist, and are we on track? | [NORTH_STAR.md](../NORTH_STAR.md) and [alignment reviews](alignment-review.md) |
| Why was it built this way? | [Decision records](decisions/) |
| What was planned, and what is left? | GitHub issues, grouped by milestone (one per phase) |
| What changed, and how was it verified? | Pull requests. Each one lands on `main` as a single squash commit whose message is the PR title and body |
| What shipped in a release? | Release notes generated from PR titles (later) |

Branch commits are squashed away on merge, so anything worth keeping goes in the PR body.

## Does it need an issue?

| Work | Issue? | History |
|---|---|---|
| A feature or behavior change | Yes, with acceptance criteria | Issue, then a PR that closes it |
| A bug that affects behavior | Yes, with steps to reproduce | Issue, then a PR that closes it |
| Work spanning several PRs or several days | Yes: a tracking issue with sub-issues | Tracking issue, sub-issues, PRs |
| A question to settle before building | Yes, as a spike with a time box | Issue comment, then a decision record if it is hard to reverse |
| Typo, wording, small docs fix | No | PR only |
| Refactor with no behavior change | No | PR only |
| Dependency bump, CI or tooling tweak | No, unless it breaks something | PR only |
| Experiment you might throw away | No, until it proves out | A branch; open an issue if it becomes real work |

When unsure, skip the issue and write a good PR body. An issue can always be opened later; a stale issue costs attention forever.

## Linking

- **A PR that finishes an issue** says `Closes #12` in its body. GitHub links them and closes the issue when the PR merges into `main`.
- **A PR that moves an issue forward without finishing it** says `Refs #12`.
- **Big chunks of work** get a tracking issue. Each piece is a [sub-issue](https://docs.github.com/en/issues/tracking-your-work-with-issues/using-issues/adding-sub-issues), so progress shows on the parent.
- **Decision records** link the issue or PR that produced them, and PRs that implement a decision link its record.
- **Branches** are named `<type>/<issue>-<short-slug>`, for example `feat/3-check-runner`. Without an issue: `<type>/<short-slug>`.

## Names and labels

- **PR titles** follow [Conventional Commits](https://www.conventionalcommits.org): `type(scope): summary`, for example `feat(harness): add check runner`. The type (`feat`, `fix`, `docs`, `refactor`, `test`, `chore`, `ci`) is the change's kind, so no type labels are needed on PRs.
- **Issue labels** stay few: `feature`, `bug`, `spike`, `tracking`. Areas are added only when filtering by area becomes useful.
- **Milestones** are the phases in [the plan](plan.md#7-phases).

## Merging

- Every change reaches `main` through a PR. Merges are squash only, and the branch is deleted after merge.
- Agents building the factory may merge once checks pass, when the change costs nothing. Anything that could cost money waits for the owner. Agents that the factory itself runs never merge.
- A PR is ready when its checks pass and its body shows how it was verified.

## Agents follow the same rules

The [github-workflow skill](../.apm/skills/github-workflow/SKILL.md) holds the steps for writing issues and PRs, so people and agents produce the same shape. Agent PRs include the evidence from their run.
