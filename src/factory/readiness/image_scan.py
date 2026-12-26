"""What is inside the app's image: known vulnerabilities, secrets and licenses.

The scan has no network. Only the database of known vulnerabilities is fetched, at most once
a day, and a saved copy keeps working offline until it is too old to trust.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from fnmatch import fnmatch

from factory.config import AcceptSpec, ConfigError, ProbeSpec
from factory.readiness.cluster import ClusterError, complete_copy, docker, saved
from factory.sandbox.docker import CA_ENV

log = logging.getLogger(__name__)

DATABASE = "factory-scan-database"  # a Docker volume, shared by every project
SEVERITIES = ("UNKNOWN", "LOW", "MEDIUM", "HIGH", "CRITICAL")
PARTS_FILE = "parts-list.cdx.json"
PLANTED = "factory-planted.pem"
REFRESH = timedelta(days=1)
SPLIT = "\n--- parts ---\n"
SCAN = f"""set -e
cat > /tmp/image.tar
trivy --cache-dir /database image --input /tmp/image.tar --cache-backend memory \\
  --scanners "$SCAN" --list-all-pkgs --offline-scan --skip-db-update --skip-java-db-update \\
  --skip-version-check --quiet --format json --output /tmp/found.json >&2
trivy convert --quiet --format cyclonedx --output /tmp/parts.json /tmp/found.json >&2
cat /tmp/found.json
printf '{SPLIT.replace(chr(10), chr(92) + "n")}'
cat /tmp/parts.json
"""


@dataclass(frozen=True)
class Found:
    kind: str  # vulnerability, secret or license
    id: str
    where: str  # the package, or the file
    severity: str
    version: str = ""
    fixed_in: str = ""


@dataclass
class Verdict:
    problems: list[str]  # what must be fixed, worst first
    notes: list[str]
    metrics: dict[str, float]


def scan(probe: ProbeSpec, image: str, planted: bool = False) -> tuple[Verdict, bytes]:
    """Judge an image. Returns the verdict and its parts list (CycloneDX, a common format).

    With `planted`, a made-up private key is hidden in a copy first, and only it counts.
    """
    limits = _limits(probe)
    age = refresh_database(probe, "db", limits["max_age"])
    if planted:
        # Put together here so this file does not itself look like a leaked key.
        dashes = "-" * 5
        key = [f"{dashes}BEGIN RSA PRIVATE KEY{dashes}", os.urandom(300).hex()]
        key.append(f"{dashes}END RSA PRIVATE KEY{dashes}")
        copy_key = [f"COPY <<END /{PLANTED}", *key, "END", ""]
        recipe = "\n".join([f"FROM {image}", "USER 0", *copy_key])
        with complete_copy(image, recipe) as copy:
            found, parts = _run(probe, copy)
        found = [f for f in found if PLANTED in f.where]
    else:
        found, parts = _run(probe, image)
    verdict = judge(found, probe.accept, limits, datetime.now(UTC).date())
    verdict.notes.insert(0, f"known vulnerabilities as of {age.days} day(s) ago")
    return verdict, parts


def judge(
    found: Sequence[Found], accept: Sequence[AcceptSpec], limits: dict, today: date
) -> Verdict:
    """Split findings into what must be fixed and what somebody accepted, with their reason."""
    must_fix: list[Found] = []
    notes: list[str] = []
    counts = dict.fromkeys(("vulnerabilities", "secrets", "licenses", "accepted"), 0)
    names = {"vulnerability": "vulnerabilities", "secret": "secrets", "license": "licenses"}
    used: set[int] = set()
    for f in dict.fromkeys(found):
        limit = limits["license"] if f.kind == "license" else limits["severity"]
        if SEVERITIES.index(f.severity) < SEVERITIES.index(limit):
            continue
        if f.kind == "vulnerability" and limits["only_fixable"] and not f.fixed_in:
            continue
        rules = [(i, a) for i, a in enumerate(accept) if a.id == f.id and fnmatch(f.where, a.where)]
        used |= {i for i, _ in rules}
        if any(a.until >= today for _, a in rules):
            counts["accepted"] += 1
            continue
        notes += [f"{f.id} was accepted until {a.until}, which has passed" for _, a in rules]
        counts[names[f.kind]] += 1
        must_fix.append(f)
    for i, a in enumerate(accept):
        if a.until >= today:
            reason = f"accepted until {a.until}: {a.id} ({a.reason})"
            notes.append(reason if i in used else f"nothing to accept any more: {a.id}")
    metrics = {f"{k}_to_fix" if k != "accepted" else k: float(v) for k, v in counts.items()}
    return Verdict(_in_words(must_fix), list(dict.fromkeys(notes)), metrics)


def _in_words(found: Sequence[Found]) -> list[str]:
    """One line for each thing to change, not for each finding: one update may fix twenty."""
    groups: dict[tuple, list[Found]] = {}
    for f in sorted(found, key=lambda f: -SEVERITIES.index(f.severity)):
        groups.setdefault((f.kind, f.where, f.version), []).append(f)
    lines = []
    for (kind, where, version), group in groups.items():
        ids = ", ".join(f.id for f in group[:3]) + (", ..." if len(group) > 3 else "")
        worst = group[0].severity.lower()
        if kind == "vulnerability":
            fixes = ", ".join(sorted({f.fixed_in for f in group if f.fixed_in})[:3])
            fix = f"fixed in {fixes}" if fixes else "no fix yet"
            lines.append(f"{where} {version}: {len(group)} known, worst is {worst} ({ids}); {fix}")
        elif kind == "secret":
            lines.append(f"secret in {where}: {ids}")
        else:
            lines.append(f"license of {where}: {ids} ({worst} risk)")
    return lines


def _limits(probe: ProbeSpec) -> dict:
    env = probe.env
    limits = {
        "severity": env.get("FAIL_ON", "HIGH").upper(),
        "license": env.get("FAIL_ON_LICENSE", "CRITICAL").upper(),
        "only_fixable": env.get("ONLY_FIXABLE", "true").lower() == "true",
    }
    for name in ("severity", "license"):
        if limits[name] not in SEVERITIES:
            raise ConfigError(f"probe {probe.name}: {limits[name]!r} is not in {SEVERITIES}")
    try:
        limits["max_age"] = timedelta(days=float(env.get("MAX_DATABASE_AGE_DAYS", "7")))
    except ValueError:
        raise ConfigError(f"probe {probe.name}: MAX_DATABASE_AGE_DAYS must be a number") from None
    return limits


def _run(probe: ProbeSpec, image: str, may_retry: bool = True) -> tuple[list[Found], bytes]:
    code, out, problem = _scan_once(probe, image)
    if code and "Java DB" in problem and may_retry:  # large, so only for images that need it
        refresh_database(probe, "java-db", timedelta.max)
        return _run(probe, image, may_retry=False)
    if code:  # see complete_copy: some Docker versions save an image without its content
        with complete_copy(image) as copy:
            code, out, problem = _scan_once(probe, copy)
    if code:
        raise ClusterError(f"the image could not be scanned: {problem}")
    found, _, parts = out.decode("utf-8", "replace").partition(SPLIT)
    return read(json.loads(found)), parts.encode()


def _scan_once(probe: ProbeSpec, image: str) -> tuple[int, bytes, str]:
    with saved(image) as archive:
        done = docker(
            [
                *("run", "--rm", "--interactive", "--network", "none", "--cap-drop", "ALL"),
                *("--volume", f"{DATABASE}:/database", "--entrypoint", "sh"),
                *("--env", f"SCAN={probe.env.get('SCAN', 'vuln,secret,license')}"),
                *(probe.image, "-c", SCAN),
            ],
            stdin=archive,
            timeout=probe.timeout_s,
            check=False,
        )
    return done.returncode, done.stdout, done.stderr.decode("utf-8", "replace").strip()[-1500:]


def read(report: dict) -> list[Found]:
    found = []
    for part in report.get("Results") or []:
        for v in part.get("Vulnerabilities") or []:
            fields = (v["VulnerabilityID"], v["PkgName"], v["Severity"], v["InstalledVersion"])
            found.append(Found("vulnerability", *fields, v.get("FixedVersion", "")))
        for s in part.get("Secrets") or []:
            found.append(Found("secret", s["RuleID"], part["Target"], s["Severity"]))
        for x in part.get("Licenses") or []:
            where = x.get("PkgName") or x.get("FilePath") or part["Target"]
            found.append(Found("license", x["Name"], where, x["Severity"]))
    return found


def refresh_database(probe: ProbeSpec, which: str, max_age: timedelta) -> timedelta:
    """Update the saved database if it is a day old. Returns its age; too old is an error."""
    age, problem = _age(probe, which), ""
    if age is None or age > REFRESH:
        log.info("updating the database of known vulnerabilities")
        source = probe.env.get("DATABASE" if which == "db" else "JAVA_DATABASE")
        certificates = os.environ.get(CA_ENV)
        done = docker(
            [
                *("run", "--rm", "--volume", f"{DATABASE}:/database"),
                *(["--volume", f"{certificates}:/ca.crt:ro"] if certificates else []),
                *(["--env", "SSL_CERT_FILE=/ca.crt"] if certificates else []),
                *(probe.image, "--cache-dir", "/database", "image", "--no-progress"),
                f"--download-{which}-only",
                *([f"--{which}-repository", source] if source else []),
            ],
            timeout=600,
            check=False,
        )
        problem = done.stderr.decode("utf-8", "replace").strip()[-600:] if done.returncode else ""
        age = _age(probe, which)
    if age is None:
        raise ClusterError(f"no database of known vulnerabilities, and none came: {problem}")
    if age > max_age:
        raise ClusterError(
            f"the database of known vulnerabilities is {age.days} days old, too old to trust "
            f"(limit {max_age.days}), and could not be updated: {problem or 'no newer one'}"
        )
    return age


def _age(probe: ProbeSpec, which: str) -> timedelta | None:
    done = docker(
        [
            *("run", "--rm", "--network", "none", "--volume", f"{DATABASE}:/database"),
            *("--entrypoint", "cat", probe.image, f"/database/{which}/metadata.json"),
        ],
        check=False,
    )
    if done.returncode:
        return None
    return max(
        datetime.now(UTC) - datetime.fromisoformat(json.loads(done.stdout)["UpdatedAt"]),
        timedelta(0),
    )
