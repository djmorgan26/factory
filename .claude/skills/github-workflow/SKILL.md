---
name: github-workflow
description: Decides whether work needs a GitHub issue, then writes issues and pull requests in this repo's shape, with branches, titles and native links to issues. Use when starting a piece of work, opening an issue or sub-issue, or opening or describing a pull request. Not for reviewing code. Merges only when the owner has allowed it.
---

# github-workflow

## Inputs

- The work: what is changing and why.
- `docs/workflow.md`: the tracking rules. Read it first; it wins over this file if they disagree.
- The templates in `.github/ISSUE_TEMPLATE/` and `.github/pull_request_template.md`.
- The `gh` CLI, signed in.

## Steps

### Mode 1: start work

1. Decide if it needs an issue, using the table in `docs/workflow.md`. If not, skip to mode 3.
2. Look for an existing issue first: `gh issue list --search "<keywords>" --state all`.
3. If none fits, write one (mode 2).
4. Create the branch from an up-to-date `main`: `git switch main && git pull && git switch -c <type>/<issue>-<short-slug>`.

### Mode 2: write an issue

1. Pick the form: `feature`, `bug` or `spike`. Work spanning several PRs gets a parent issue labeled `tracking`, with each piece as a sub-issue.
2. Write the body with the form's headings as `###` sections, in the same order. Every acceptance criterion names its check and its environment.
3. Create it: `gh issue create --title "<plain summary>" --label <label> --milestone "<phase>" --body-file <file>`.
4. For a sub-issue, link it to its parent:
   - `child_id=$(gh api repos/<owner>/<repo>/issues/<child-number> --jq .id)`
   - `gh api repos/<owner>/<repo>/issues/<parent-number>/sub_issues -F sub_issue_id=$child_id`

### Mode 3: open a pull request

1. Title: `type(scope): summary` in Conventional Commits form. It becomes the commit on `main`.
2. Body: fill every heading of `.github/pull_request_template.md`.
   - `Closes #N` for each issue this finishes, `Refs #N` for issues it only moves forward. One keyword per line.
   - Under "How it was verified", paste the commands run and their results, not "tested locally".
3. Push and open: `git push -u origin HEAD`, then `gh pr create --base main --title "<title>" --body-file <file>`.
4. Confirm the links: `gh pr view --json closingIssuesReferences --jq '.closingIssuesReferences[].number'` lists every issue the PR closes.

### Mode 4: merge

Only when the owner has allowed agents to merge.

1. Wait for checks: `gh pr checks <number> --watch`. Every check passes.
2. If the PR conflicts with `main`, merge `main` into the branch and push; do not rebase or force-push.
3. Merge: `gh pr merge <number> --squash`. The branch is deleted automatically.
4. Confirm the linked issues closed: `gh issue view <number> --json state`.

## Done when

- [ ] Work that needs an issue has one, in the right milestone; work that does not, has none.
- [ ] The branch name follows `<type>/<issue>-<short-slug>`.
- [ ] The PR title is a Conventional Commit and the body has every template heading filled.
- [ ] `closingIssuesReferences` lists exactly the issues the PR finishes.

## Sources of truth

- Linking a PR to an issue with keywords: https://docs.github.com/en/issues/tracking-your-work-with-issues/using-issues/linking-a-pull-request-to-an-issue (last verified 2026-12-16).
- Sub-issues REST API: https://docs.github.com/en/rest/issues/sub-issues (last verified 2026-12-16).
- Conventional Commits: https://www.conventionalcommits.org (last verified 2026-12-16).

## Escalate when

- The work touches a stated non-goal in `NORTH_STAR.md`.
- Two open issues overlap and it is unclear which one owns the work.
- Asked to merge without the owner's go-ahead, push to `main`, or delete someone else's branch: stop and ask the owner.

## Output

An issue URL, a branch, and a PR URL whose closing references match the issues it finishes; after a merge, the squash commit on `main`.
