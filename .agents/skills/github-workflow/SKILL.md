---
name: github-workflow
description: Decides whether work needs a GitHub issue, then writes issues and pull requests in this repo's shape, with branches, titles and native links to issues. Use when starting a piece of work, opening an issue or sub-issue, or opening, describing or merging a pull request. Not for reviewing code.
---

# github-workflow

`docs/workflow.md` holds the rules (when an issue is needed, linking, naming, merging) and wins over this file.

## Issues

- Search before writing one (`gh issue list --search ... --state all`).
- Use the form in `.github/ISSUE_TEMPLATE/` (`feature`, `bug`, `spike`): its fields become `###` sections in the same order, and its label and the phase milestone go on the issue. Every acceptance criterion names its check and its environment.
- Work spanning several PRs gets a parent labeled `tracking`. Link each child with the sub-issues API, which takes the child's numeric id, not its number:
  `gh api repos/{owner}/{repo}/issues/<parent>/sub_issues -F sub_issue_id=$(gh api repos/{owner}/{repo}/issues/<child> --jq .id)`

## Pull requests

- Branch from an up-to-date `main`: `<type>/<issue>-<short-slug>`.
- Title: `type(scope): summary` (Conventional Commits). It becomes the squash commit on `main`.
- Body: fill every heading of `.github/pull_request_template.md`. One `Closes #N` (finishes it) or `Refs #N` (moves it forward) per line. Under "How it was verified", paste the commands and their output.
- After opening, check `gh pr view --json closingIssuesReferences` lists exactly the issues it finishes.

## Merging

- Merge with `gh pr merge --squash` once every check passes and the change costs nothing. If it could cost money (new or larger billable resources, paid APIs), leave it for the owner.
- On a conflict, merge `main` into the branch. Never rebase or force-push a branch with an open PR.

## Escalate when

- The work touches a non-goal in `NORTH_STAR.md`, or two open issues claim the same work.
