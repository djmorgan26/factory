# 0020. Without a privileged container: a cluster the team already has

- **Status:** Accepted
- **Date:** 2026-12-26

## Context
The local cluster runs in a privileged Docker container, which some companies forbid. This record answers what to use there, and what stops a load or attack tool from hitting something real.

| Option | What was tried | Result | What it gives up |
|---|---|---|---|
| k3s in an ordinary container | Started it, default settings | Never became ready | |
| k3s with a few extra rights (`SYS_ADMIN`, `NET_ADMIN`, no seccomp or AppArmor) | Started it | The kubelet stopped: it cannot open the kernel log | Those rights are nearly a privileged container, so it would not satisfy the rule anyway |
| Rootless k3s | Started it as an ordinary user with user IDs mapped | Needs setuid helpers, and asks for systemd and cgroup v2, on the host | An administrator has to prepare every machine |
| A virtual machine | Not tried: no hardware virtualization on the machine at hand | Docker Desktop, Colima and similar already work this way, so "privileged" there means inside that VM | A VM to install and keep |
| **A namespace in an existing cluster** | Full run: deploy, queue faults, WebSocket load, clean up | **Works,** and leaves nothing behind | The right to create a namespace, a registry, and a quiet machine |

## Decision
`[readiness.existing]` runs in a cluster the team already has. Because other people's work is there too:

- **It is named in config.** kubectl's current context, which may be production, is never used.
- **Each run gets a new namespace,** deleted at the end even after a failure.
- **Two things are shown by trying them before the app or any probe gets there:** a pod cannot reach an address outside the namespace, and a CPU limit holds. Reading the settings would not do, since many clusters accept network rules and ignore them.
- **Every probe waits behind the same network check,** because rules start a moment after a pod does.
- **What reaches further is refused:** cluster-wide objects, load balancers and ingresses, containers that share or control their node, and faults aimed at nodes or other namespaces.

## Consequences
An account limited to its own namespaces is still the best protection; these checks are a second one. Neighbors on the same nodes can feel heavy load and add noise to results, so a test cluster is the right choice. If the machine that runs the tests dies halfway, the namespace stays, labeled `made-by=factory-readiness`. `long-run` also needs the right to read node statistics.

## Revisit when
A team may not create namespaces, or Kubernetes user namespaces make an unprivileged local cluster practical.
