# 0018. Tests are tested, and results carry proof

- **Status:** Accepted
- **Date:** 2026-12-26

## Context
An agent can make every check pass with tests that check nothing. And a report is only as good as the reader's trust in whoever sent it. Decision 0011 asked for signed evidence but left out how.

## Decision
- **Changed lines are broken on purpose** (mutation testing) and the project's own tests must notice. Only lines changed since the base branch count, so it stays quick and nobody has to repair an old codebase first.
- **Existing tools do the breaking:** Cosmic Ray for Python, because it runs any test command and keeps what it has when time runs out, and Stryker for JavaScript and TypeScript, because it takes line ranges. mutmut fits less well: it wants to run pytest itself.
- **The pass mark is a share, 80% by default.** Some breaks change nothing a test could see, so asking for all of them would teach people to switch it off.
- **It runs in a sandbox,** so a broken line never touches a working copy. The tests must first pass under the breaking tool's own conditions. Otherwise tests that cannot start would look like tests that notice everything.
- **The loop can require it.** Unnoticed breaks go back to the worker like any other failure.
- **Readiness runs write the in-toto statement run records already use,** covering the app's image by digest and every report file.
- **Sigstore signs it.** The CI job proves who it is, so there is no key to store or leak. A signature counts only when the reader names the signer, because anyone can sign something.

## Consequences
Breaking lines runs the tests many times, so slow tests get less covered in the time allowed, and the result says what was not tried. Sigstore's public log shows the repository's name, so signing is off until a project turns it on.

## Revisit when
A private project needs signatures outside a public log (Sigstore can be self-hosted), or a third language is needed.
