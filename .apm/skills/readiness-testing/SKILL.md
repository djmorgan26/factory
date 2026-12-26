---
name: readiness-testing
description: Chooses and writes the tests that show a running service is ready for real use (load, scale, chaos, property and security), with pass or fail limits taken from requirements, on a disposable local cluster. Use when asked whether something will scale, survive failures or resist attack, when adding or changing such a test, or when one fails. Not for unit or end-to-end feature tests.
---

# readiness-testing

A readiness test answers one question a requirement asks, with a number, the same way every time. A person or an agent decides what to ask; a tool and a threshold decide the answer.

## Pick the kind by the question

| Question | Kind | Typical tool |
|---|---|---|
| Does any input, however odd, break it? | Property | Schemathesis from the API schema; Hypothesis or fast-check for functions |
| Is it fast enough at the traffic we expect? | Load | k6 or Locust at a fixed arrival rate |
| Does adding replicas add capacity? | Scale | The same load at several sizes |
| How much can it take, and what would our target need? | Load | Raise a fixed rate step by step until a limit breaks |
| Does it slowly run out of memory or CPU? | Load | Steady load for 15 minutes or more, reading each replica's use |
| Do callers notice when a part dies? | Chaos | Steady load while a fault happens |
| What do callers see when something it depends on is slow, failing or gone, and does it recover alone? | Chaos | Steady load while a go-between breaks the dependency, then heals it |
| Can one user read another's data? | Security | The same request as the owner, as someone else, and signed out |
| Can a person finish the tasks that matter? | Browser | Playwright, a few journeys, also while a fault runs |
| Can everyone use the pages? | Browser | axe for what a machine can judge; a person with a screen reader for the rest |
| Is every queued job handled once? | Chaos | Numbered jobs in, workers killed meanwhile, then count what came out |
| Did this change make it worse? | Any | The same test before and after, on the same machine |
| Do we ship known vulnerabilities or secrets? | Image | Trivy or Grype over the built image |
| Does a known attack work? | Security | ZAP or Nuclei against a running copy |

Start with the cheapest one that could prove the requirement wrong. Most services need property and load first.

## Steps

1. **Take the limit from a requirement:** rate, latency percentile, error share, recovery time. If none exists, ask, or propose one marked as an assumption. Never pick a limit by looking at what the app does today.
2. **Make it repeat.** Fix seeds, durations, versions and the time of every fault. Pin tool images.
3. **Hold the machine still.** Give the app small, fixed CPU and memory limits, and confirm they are enforced. Otherwise a scale test measures the computer.
4. **Send load at a fixed rate, not from a fixed number of users,** for latency and chaos. Users who wait for slow answers send less, which hides the problem. Use fixed users only to find the ceiling.
5. **Fail through the exit code,** and print the measured numbers so runs can be compared.
6. **Prove the test can fail.** Break the app on purpose (add a delay, return errors, cut connections, drop a protection) and see it go red. A go-between in front of the app does this without touching its code. A test never seen failing proves nothing.
7. **Stay in scope.** Run load and attack tools only against a copy you started, with no route to anything else.

## Reading a failure

| Sign | Look at first |
|---|---|
| Growth stops at some size | The load tool or machine is full, then a shared resource (database, lock, connection pool) |
| One replica is far worse than its share | It was overloaded, so growth looks better than perfect. Lower the load |
| Errors only while replicas change | Readiness check, shutdown that drops requests, missing retries |
| A few slow answers, normal median | CPU throttling, garbage collection, cold starts |
| Numbers too good to be true | Limits not enforced, answers cached, errors counted as answers |

A finding in an image is fixed by updating or removing the package. Accept one only with its owner's reason and an end date.

Change the app or question the requirement. Do not raise a limit to make a test pass without the requirement's owner.

## What local results do and do not show

They show shape: whether capacity grows with size, whether faults reach callers, which input breaks it. They do not show production's absolute numbers, network distance, or limits of managed services. Say so when reporting.

## Done when

- [ ] Each test names the requirement it proves, in words.
- [ ] It passes twice in a row and has been seen failing on a broken copy.
- [ ] The report states the numbers, the limits and what was not tested.

## Escalate when

- A limit has no owner, or the target is not a copy you started.
- Proving it needs paid resources.
