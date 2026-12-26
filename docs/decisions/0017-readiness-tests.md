# 0017. Readiness is proven on a throwaway local Kubernetes cluster

- **Status:** Accepted
- **Date:** 2026-12-26

## Context
Load, scale, chaos and security tests usually wait for a cloud environment, so they run late, cost money and are hard to repeat. Agents make this worse: they write code faster than anyone can check how it behaves under stress.

## Decision
- **k3s in one Docker container.** It is real Kubernetes, starts in well under a minute and leaves nothing behind. kind failed on machines with the older cgroup v1, including the cloud machine this was built on. kubectl runs only inside that container, so no command can reach another cluster.
- **Anything that runs in a container can be tested.** A port is enough for a service, a folder of manifests covers anything bigger, and a library or batch job needs neither. Nobody has to know Kubernetes to start.
- **A probe is a container whose exit code is the verdict.** Any tool fits without an adapter. Ready-made probes (Schemathesis, k6, ZAP) live in one pinned catalog, and a project overrides what it needs. Results use the same check report as every other check, saved as HTML, JUnit and JSON.
- **The factory adds only what one container cannot do:** cause faults on time, compare sizes for a scale probe, climb to the breaking point, read what each replica uses, and compare a run with an earlier one.
- **One small go-between breaks things,** for `--sabotage` and for an app's dependencies. It passes any protocol on and changes its fault at once, so the app and the dependency stay untouched. Chaos Mesh would do more, but needs its own privileged parts in the cluster.
- **Secrets reach a pod only by name.** Pods refer to a Kubernetes Secret, and every line read back from the cluster is redacted.
- **Scale is shown by shape, not size.** Each replica gets a small, fixed share of a CPU, so capacity must come from replicas. The run stops if the cluster does not enforce CPU limits.
- **Probes cannot leave the cluster.** Pods have no route out of it from the first moment, so an attack tool cannot hit the wrong system. A network policy alone was not enough: Kubernetes applies it a moment after a pod starts.
- **The cluster pulls nothing.** Every image, its own included, comes through the local Docker with the sign-ins that machine already has. So it works behind a company registry, and `factory readiness images` lists everything to approve.
- **An image is scanned without a cluster or a network.** Only the vulnerability database is fetched, once a day. A copy older than the limit is an error, because an old database would pass quietly. A finding can be accepted only with a reason and an end date.
- **Agents choose what to test; code decides whether it passed.** The readiness-testing skill holds the judgment. Probes and manifests are protected files, so a worker cannot weaken them.
- **The probes are tested too.** `--sabotage` puts a misbehaving go-between in front of the app, with a fault that fits each kind of probe. A probe that still passes is reported as proving nothing. It needs no change to the app, so it works on any HTTP service.

## Consequences
Anyone with Docker can repeat a run for free. The numbers show whether capacity grows and faults stay hidden, not what production will reach. The cluster container is privileged, so a probe image must be one you trust as much as any tool you run. A scale probe needs a few free CPUs.

## Revisit when
An app needs several nodes, cloud-only services or packet-level faults (Chaos Mesh fits as a manifest and a fault), or a hosted environment becomes free enough to run every time.
