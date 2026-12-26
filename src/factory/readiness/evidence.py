"""Proof of a readiness run for someone who was not there: which requirement was tested, on
which exact image, with what result, and that nobody edited it since.

It uses the same in-toto statement as run records. The signature stands beside it, made with
Sigstore: in CI the signer is the workflow itself, so there is no key to store or leak.
"""

from __future__ import annotations

import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path

from pydantic import ValidationError

from factory.config import ConfigError, ProjectConfig
from factory.contracts import (
    CheckRan,
    CheckReport,
    CheckResult,
    CriterionResult,
    EvidencePredicate,
    EvidenceStatement,
    ResourceDescriptor,
)
from factory.evidence.manifest import EVIDENCE_FILE, JSON_MEDIA_TYPE, encode
from factory.evidence.recorder import tool_versions
from factory.evidence.workspace import sha256
from factory.readiness.cluster import docker

REPORT_FILE = "report.json"
SIGNATURE_FILE = EVIDENCE_FILE + ".sigstore.json"


def requirement_results(
    config: ProjectConfig, results: Sequence[CheckResult]
) -> list[CriterionResult]:
    """Every requirement the project lists or a probe proves, and what this run says of it."""
    listed = {c.id: c for c in config.requirements}
    for probe in config.readiness.probes:
        listed |= {c.id: c for c in probe.proves if c.id not in listed}
    found = []
    for criterion in listed.values():
        ran = [r for r in results if criterion.id in {c.id for c in r.proves}]
        seen = {r.status for r in ran}
        if seen & {"fail", "timeout"}:
            status = "fail"
        else:  # a probe that could not run says nothing, and nothing is not a pass
            status = "pass" if seen == {"pass"} else "untested"
        tests = [r.name for r in ran]
        found.append(CriterionResult(**criterion.model_dump(), status=status, tests=tests))
    return found


def image_descriptor(image: str) -> ResourceDescriptor:
    """An image by its content, so a tag that moves later does not matter."""
    found = docker(["image", "inspect", "--format", "{{.Id}}", image]).stdout.decode().strip()
    return ResourceDescriptor(name=image, digest=dict([found.split(":", 1)]))


def write(
    root: Path,
    config: ProjectConfig,
    report: CheckReport,
    folder: Path,
    app: ResourceDescriptor,
    tools: Sequence[ResourceDescriptor],
) -> None:
    probes = {p.name: p for p in config.readiness.probes}
    saved = [p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()]
    names = [REPORT_FILE, *sorted(set(saved) - {REPORT_FILE})]  # what people read counts too
    files = [
        ResourceDescriptor(name=n, digest={"sha256": sha256((folder / n).read_bytes())})
        for n in names
    ]
    predicate = EvidencePredicate(
        run_id=folder.name,
        project=config.project.name,
        task_id=None,
        status=report.status,
        rounds=1,
        criteria=report.requirements,
        checks=[
            CheckRan(
                name=r.name,
                kind=r.kind,
                status=r.status,
                reason="proves a requirement" if r.proves else "asked for by factory.toml",
                command=r.command,
                duration_s=r.duration_s,
                limits=_limits(probes[r.name].env),
                metrics=r.metrics,
            )
            for r in report.results
        ],
        versions=tool_versions(),
        tools=list(tools),
        source=_commit(root),
        run_record=files[0].model_copy(update={"mediaType": JSON_MEDIA_TYPE}),
    )
    statement = EvidenceStatement(subject=[app, *files], predicate=predicate)
    (folder / EVIDENCE_FILE).write_bytes(encode(statement))


def _limits(env: Mapping[str, str]) -> dict[str, str]:
    """The numbers and rules a probe was held to, without the requests it sent."""
    private = ("BODY", "HEADERS")
    return {k: v for k, v in env.items() if k not in private}


def _commit(root: Path) -> ResourceDescriptor | None:
    def git(*args: str) -> str | None:
        done = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)
        return done.stdout.strip() if done.returncode == 0 else None

    commit = git("rev-parse", "HEAD")
    if not commit:
        return None
    changed = bool(git("status", "--porcelain", "--", "."))
    return ResourceDescriptor(
        name="source",
        digest={"gitCommit": commit},
        annotations={"changes_not_committed": changed},
    )


def newest(root: Path, reports: Path) -> Path:
    found = sorted((root / reports).glob(f"*/{EVIDENCE_FILE}"))
    if not found:
        raise ConfigError(f"no evidence under {root / reports}; run the readiness tests first")
    return found[-1].parent


def sign(config: ProjectConfig, folder: Path) -> Path:
    """Sign as whoever runs this: the workflow in CI, or a person through their browser."""
    problems = verify_files(folder)
    if problems:
        raise ConfigError(f"not signing evidence that does not hold: {'; '.join(problems)}")
    target = folder / SIGNATURE_FILE
    _sigstore(config, "sign", "--overwrite", "--bundle", str(target), str(folder / EVIDENCE_FILE))
    return target


def verify(
    config: ProjectConfig,
    folder: Path,
    repository: str | None = None,
    identity: str | None = None,
    issuer: str | None = None,
) -> list[str]:
    """What is wrong with the evidence, or nothing. A signature proves nothing by itself:
    it must be the signature of someone you name."""
    problems = verify_files(folder)
    if not (repository or identity):
        return problems
    signature = folder / SIGNATURE_FILE
    if not signature.is_file():
        return [*problems, f"not signed: there is no {SIGNATURE_FILE}"]
    who = ["github", "--repository", repository] if repository else ["identity"]
    who += ["--cert-identity", identity] if identity else []
    who += ["--cert-oidc-issuer", issuer] if issuer else []
    try:
        _sigstore(config, "verify", *who, "--bundle", str(signature), str(folder / EVIDENCE_FILE))
    except ConfigError as problem:
        problems.append(str(problem))
    return problems


def verify_files(folder: Path) -> list[str]:
    """Compare every saved file with its digest in the evidence, and the results with both."""
    path = folder / EVIDENCE_FILE
    try:
        statement = EvidenceStatement.model_validate_json(path.read_bytes())
    except (OSError, ValidationError) as problem:
        return [f"cannot read {path}: {problem}"]
    problems = []
    app, *files = statement.subject
    names = [f.name or "" for f in files]
    if REPORT_FILE not in names:
        return [f"the evidence does not cover {REPORT_FILE}"]
    for file in files:
        found = (folder / (file.name or "")).resolve()
        if not found.is_relative_to(folder.resolve()) or not found.is_file():
            problems.append(f"missing {file.name}")
        elif {"sha256": sha256(found.read_bytes())} != file.digest:
            problems.append(f"{file.name} was changed after the run")
    if problems:
        return problems
    report = CheckReport.model_validate_json((folder / REPORT_FILE).read_bytes())
    said = statement.predicate
    ran = [(c.name, c.status, c.metrics) for c in said.checks]
    if (
        said.status != report.status
        or said.criteria != report.requirements
        or ran != [(r.name, r.status, r.metrics) for r in report.results]
    ):
        problems.append("the evidence and the report give different results")
    return problems


def summary(folder: Path) -> list[str]:
    statement = EvidenceStatement.model_validate_json((folder / EVIDENCE_FILE).read_bytes())
    app, said = statement.subject[0], statement.predicate
    kind, digest = next(iter((app.digest or {}).items()))
    lines = [f"{said.project} {said.status}, image {app.name} {kind}:{digest}"]
    if said.source:
        dirty = (said.source.annotations or {}).get("changes_not_committed")
        note = " with changes that were not committed" if dirty else ""
        lines.append(f"from commit {(said.source.digest or {}).get('gitCommit')}{note}")
    words = {"pass": "proven", "fail": "FAILED", "untested": "not tested"}
    return lines + [f"  {words[c.status]:10}  {c.id}: {c.text}" for c in said.criteria]


def _sigstore(config: ProjectConfig, *args: str) -> None:
    tool = config.evidence.signing_tool
    try:
        done = subprocess.run([*tool, *args], capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as problem:
        raise ConfigError(f"could not run {tool[0]}: {problem}") from None
    if done.returncode:
        detail = (done.stdout + done.stderr).strip()[-600:]
        what = "could not sign" if args[0] == "sign" else "the signature does not hold"
        raise ConfigError(f"{what}: {detail}")
