# Security policy

factory runs coding agents on untrusted input: issue text, check output, web pages and the code they write. We take reports seriously, especially ones that let an agent cross a boundary it should not.

## Report a vulnerability privately

Use GitHub's private reporting: **[Report a vulnerability](https://github.com/djmorgan26/factory/security/advisories/new)** (Security tab, then "Report a vulnerability"). Only the maintainers see it.

Please do not open a public issue, pull request or discussion about a vulnerability. If the private form is unavailable, open an issue that asks for a private channel and leave out the details.

Include what you can: the affected file or command, steps to reproduce, what you expected, and the impact. A failing test or a fuzz input is ideal.

## What to expect

This is a small project with one maintainer, so responses are best effort. We aim to acknowledge a report within a week, agree on a fix and a disclosure date with you, and credit you in the advisory unless you ask us not to.

## Supported versions

Only the latest commit on `main`. There are no releases yet.

## In scope

- **Sandbox escape:** a command run by factory reaching the host, other sandboxes, or files outside its copy of the project.
- **Egress bypass:** a sandbox reaching a host not on its allowlist, a port other than 80 or 443, or a private address when that is not allowed.
- **Secret exposure:** a secret value appearing in logs, evidence, error messages, check output, pull requests or sandboxes that were not given it.
- **Agent boundary crossing:** text from an issue, log, web page or tool output that makes an agent act outside policy, for example merging a pull request, pushing to `main`, approving a deployment, reading secrets or widening its own permissions.
- **Supply chain and CI:** workflows that run untrusted code with write tokens, unpinned actions or images, or ways to tamper with what factory builds.

## Out of scope

- Attacks that need control of the host, the owner's accounts or cloud credentials already.
- Model output that is wrong or low quality but stays inside policy.
- Known vulnerabilities in dependencies that already have a public advisory. Dependabot tracks these; report them upstream.
- Findings from automated scanners with no demonstrated impact.

## Testing rules

Test against your own fork or a local checkout. Do not attack infrastructure you do not own, run agents against other people's repositories, or access data that is not yours. Good-faith research within these rules is welcome.
