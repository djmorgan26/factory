# 0017. Readiness is proven on a throwaway local Kubernetes cluster

- **Status:** Accepted
- **Date:** 2026-12-26

## Context
Load, scale, chaos and security tests usually wait for a cloud environment, so they run late, cost money and are hard to repeat. Agents make this worse: they write code faster than anyone can check how it behaves under stress.

## Decision
- **k3s in one Docker container.** It is real Kubernetes, starts in well under a minute and leaves nothing behind. kind failed on machines with the older cgroup v1, including the cloud machine this was built on. kubectl runs only inside that container, so no command can reach another cluster.
- **A probe is a container whose exit code is the verdict.** Any tool fits without an adapter. Probes for the practice app use Schemathesis, k6 and ZAP, all named and pinned in `factory.toml`. Results use the same check report as every other check.
- **The factory adds only what one container cannot do:** cause faults on time, and compare sizes for a scale probe.
- **Scale is shown by shape, not size.** Each replica gets a small, fixed share of a CPU, so capacity must come from replicas. The run stops if the cluster does not enforce CPU limits.
- **Probes cannot leave the cluster.** A network policy blocks everything else, so an attack tool cannot hit the wrong system.
- **Agents choose what to test; code decides whether it passed.** The readiness-testing skill holds the judgment. Probes and manifests are protected files, so a worker cannot weaken them.
- **The probes are tested too:** CI breaks the practice app in several ways and fails if a probe misses it.

## Consequences
Anyone with Docker can repeat a run for free. The numbers show whether capacity grows and faults stay hidden, not what production will reach. The cluster container is privileged, so a probe image must be one you trust as much as any tool you run. A scale probe needs a few free CPUs.

## Revisit when
An app needs several nodes, cloud-only services or network faults that kubectl cannot cause (Chaos Mesh fits as a manifest and a fault), or a hosted environment becomes free enough to run every time.
