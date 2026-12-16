# 0014. Sandboxes: a copied workspace behind an allowlist proxy

- **Status:** Accepted
- **Date:** 2026-12-16

## Context
Workers run code an agent wrote. That code must not reach the owner's files, credentials or network, and the same guarantees have to hold later on CI runners and Kubernetes. Issue #5 asks for a fresh copy, no credentials, allowlisted egress and resource caps.

## Decision
A `Sandbox` interface (`exec`, `diff`, `egress_log`) with a Docker provider first. Each sandbox gets:

- **A copy, never a mount.** The project is streamed in as a tar. `.git`, `.env` files, virtual environments and the task folder (hidden tests and fixes) are left out. A fresh git baseline inside makes `diff` work.
- **No route out.** The container sits on its own `--internal` network. Its only way out is an egress proxy we own (standard-library Python, in the same image) that allows HTTP and HTTPS to `allow_hosts` only, refuses hosts that resolve to private addresses, and logs every request as JSON. The default allowlist is empty.
- **Nothing from the host.** No host environment, no home folder, no Docker socket; a non-root user, a read-only root filesystem, no Linux capabilities, `no-new-privileges`.
- **Caps** on CPU, memory and processes, and a timeout on every command. All limits come from `[sandbox]` in `factory.toml`.

The image is built on first use and tagged with a hash of its inputs, so a change rebuilds it.

## Consequences
Credentials can later be added on the way out by the proxy or the model gateway, never inside. The egress log becomes evidence. Each sandbox costs a network, two containers and a few seconds to start. Packages download fresh every time until a shared cache or mirror exists. Docker isolation is a shared kernel, which is enough for a laptop but not for hostile multi-tenant work.

## Revisit when
Sandboxes run untrusted code from people other than the owner (move to gVisor or Kata), start-up time matters for parallel runs, or Kubernetes becomes the main host.
