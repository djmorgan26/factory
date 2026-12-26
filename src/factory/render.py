"""Plain-text output for people. Machines use --json."""

from __future__ import annotations

from factory.contracts import CheckReport
from factory.doctor import Finding


def check_report(report: CheckReport, verbose: bool = False) -> str:
    lines = [
        f"{report.subject}  {report.status.upper()}  "
        f"({len(report.results)} checks, {report.duration_s:.1f}s)"
    ]
    width = max((len(r.name) for r in report.results), default=0)
    for r in report.results:
        lines.append(f"  {r.status.upper():7} {r.name:<{width}}  {r.duration_s:.1f}s")
        if r.metrics:
            numbers = ", ".join(f"{k} {v:g}" for k, v in r.metrics.items())
            lines.append(f"            {numbers}")
        for line in r.summary:
            lines.append(f"            {line}")
        if verbose and r.output.strip():
            lines.append("            --- output ---")
            lines.extend(f"            {ln}" for ln in r.output.rstrip().splitlines())
    return "\n".join(lines)


def doctor(findings: list[Finding]) -> str:
    width = max(len(f.name) for f in findings)
    return "\n".join(f"  {f.status.upper():5} {f.name:<{width}}  {f.detail}" for f in findings)
