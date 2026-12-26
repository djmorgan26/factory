"""Is this pod held inside its namespace, and does its CPU limit hold?

    python guard.py          waits until nothing outside the namespace can be reached
    python guard.py --cpu    also measures how much CPU it gets; its limit is a fifth of one

It tries the one address that every cluster has outside the namespace: its own API server.
A connection is opened and closed; nothing is sent. Python standard library only.
"""

import os
import socket
import sys
import time

WAIT_S = 45
OUTSIDE = (os.environ["KUBERNETES_SERVICE_HOST"], int(os.environ["KUBERNETES_SERVICE_PORT"]))


def reached() -> bool:
    try:
        socket.create_connection(OUTSIDE, timeout=2).close()
        return True
    except OSError:
        return False


end, closed = time.monotonic() + WAIT_S, 0
while closed < 2:  # twice, so one lost packet is not taken for a rule
    closed = 0 if reached() else closed + 1
    if time.monotonic() > end:
        print("UNSAFE network rules are not enforced: a pod reached an address outside")
        sys.exit(1)
    time.sleep(0.3)

if "--cpu" in sys.argv:
    began, used = time.monotonic(), time.process_time()
    while time.monotonic() - began < 4:
        pass
    share = (time.process_time() - used) / (time.monotonic() - began)
    print(f"got {share:.2f} of a CPU with a limit of 0.2")
    if share > 0.4:
        print("UNSAFE CPU limits are not enforced, so no result would hold")
        sys.exit(1)
