"""Is private data private? The owner must get each path; nobody else may.

From the probe's env: PRIVATE_PATHS (comma separated), and how the owner (AUTH_*) and
another signed-in user (OTHER_AUTH_*) sign in. Standard library only.
"""

import os
import sys
import urllib.error
import urllib.request

REFUSED = {401, 403, 404}
env = os.environ
callers = {
    "the owner": {env["AUTH_HEADER"]: env["AUTH_VALUE"]},
    "another signed-in user": {env["OTHER_AUTH_HEADER"]: env["OTHER_AUTH_VALUE"]},
    "someone not signed in": {},
}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def status(path: str, headers: dict[str, str]) -> int:
    request = urllib.request.Request(env["TARGET_URL"] + path, headers=headers)
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=30) as reply:
            return reply.status
    except urllib.error.HTTPError as problem:
        return problem.code


problems = 0
for path in filter(None, map(str.strip, env["PRIVATE_PATHS"].split(","))):
    for who, headers in callers.items():
        code = status(path, headers)
        # Many sites send people who are not signed in to a sign-in page.
        refused = code in REFUSED or (not headers and code in (302, 303, 307))
        wrong = not 200 <= code < 300 if who == "the owner" else not refused
        problems += wrong
        print(f"{'WRONG' if wrong else 'ok   '} {path}: {who} got {code}")
print(f"{problems} problem(s)")
sys.exit(1 if problems else 0)
