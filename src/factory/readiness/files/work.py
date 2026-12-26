"""Is every job handled once, and only once, while the workers restart?

Jobs go in and come out through the app's own HTTP paths, so any queue behind it will do:
    SEND_PATH, SEND_BODY   one job; {id} becomes its unique name
    SEEN_PATH              a page that shows each job's name once for every time it was handled.
                           With {id} in it, it is asked for each job
    RATE, DURATION_S       jobs a second, and for how long
    SETTLE_S               how long the last jobs may take
    MAY_REPEAT             "true" allows a job to be handled twice, never to be lost
Python standard library only.
"""

import json
import os
import sys
import time
import urllib.request
import uuid

URL = os.environ["TARGET_URL"]
RATE, DURATION_S = float(os.environ["RATE"]), float(os.environ["DURATION_S"])
SETTLE_S = float(os.environ["SETTLE_S"])
SEEN_PATH = os.environ["SEEN_PATH"]
HEADERS = {"Content-Type": "application/json"}
if os.environ.get("AUTH_HEADER"):
    HEADERS[os.environ["AUTH_HEADER"]] = os.environ["AUTH_VALUE"]


def ask(path: str, body: str | None = None) -> str | None:
    request = urllib.request.Request(URL + path, body and body.encode(), HEADERS)
    try:
        with urllib.request.urlopen(request, timeout=10) as reply:
            return reply.read().decode("utf-8", "replace")
    except OSError as problem:
        print(f"{path}: {problem}")
        return None


def seen(jobs: list[str]) -> dict[str, int]:
    if "{id}" in SEEN_PATH:
        return {job: (ask(SEEN_PATH.replace("{id}", job)) or "").count(job) for job in jobs}
    page = ask(SEEN_PATH) or ""
    return {job: page.count(job) for job in jobs}


run, accepted, refused, start = uuid.uuid4().hex[:8], [], 0, time.monotonic()
for number in range(int(RATE * DURATION_S)):
    time.sleep(max(0.0, start + number / RATE - time.monotonic()))
    job = f"job-{run}-{number:06d}"
    if ask(os.environ["SEND_PATH"], os.environ["SEND_BODY"].replace("{id}", job)) is None:
        refused += 1  # the sender knows, and can try again; this job is not lost
    else:
        accepted.append(job)

end = time.monotonic() + SETTLE_S
times = seen(accepted)
while time.monotonic() < end and any(n == 0 for n in times.values()):
    time.sleep(1)
    times = seen(accepted)
time.sleep(min(5.0, SETTLE_S))  # a second handling may come after every job was seen once
times = seen(accepted)

lost = [job for job, n in times.items() if n == 0]
repeated = [job for job, n in times.items() if n > 1]
problems = []
if not accepted:
    problems.append("no job was accepted, so nothing was tested")
if refused > 0.05 * (refused + len(accepted)):
    problems.append(f"{refused} jobs were refused, more than 1 in 20")
if lost:
    problems.append(f"{len(lost)} of {len(accepted)} accepted jobs were lost, such as {lost[0]}")
if repeated and os.environ.get("MAY_REPEAT") != "true":
    problems.append(f"{len(repeated)} jobs were handled more than once, such as {repeated[0]}")
print("\n".join(f"limit missed: {problem}" for problem in problems))
numbers = {"jobs": len(accepted), "lost": len(lost), "handled_twice": len(repeated)}
print("factory-metrics " + json.dumps({**numbers, "refused": refused}))
sys.exit(bool(problems))
