"""Save a report for people (HTML, Markdown), any CI system (JUnit) and tools (JSON)."""

from __future__ import annotations

from html import escape
from pathlib import Path
from urllib.parse import quote
from xml.etree import ElementTree as ET

from factory.contracts import CheckReport, CheckResult

WORDS = {"pass": "Passed", "fail": "Failed", "timeout": "Ran out of time"}
WORDS |= {"error": "Could not be tested"}
PROVEN = {"pass": "Proven", "fail": "Failed", "untested": "Not tested"}


def save(report: CheckReport, folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    json = report.model_dump_json(indent=2) + "\n"
    (folder / "report.json").write_text(json, encoding="utf-8")
    (folder / "report.html").write_text(html(report), encoding="utf-8")
    (folder / "report.md").write_text(markdown(report), encoding="utf-8")
    (folder / "junit.xml").write_text(junit(report), encoding="utf-8")


def save_files(folder: Path, probe: str, files: dict[str, bytes]) -> list[str]:
    """Keep what a probe produced. Returns the paths, relative to the report."""
    for name, data in files.items():
        (folder / probe).mkdir(parents=True, exist_ok=True)
        (folder / probe / name).write_bytes(data)
    return [f"{probe}/{name}" for name in sorted(files)]


def title(result: CheckResult) -> str:
    """The probe and, when it has them, its requirements: ID and words together."""
    return "; ".join([result.name, *(f"{c.id}: {c.text}" for c in result.proves)])


def junit(report: CheckReport) -> str:
    broken = sum(r.status in ("error", "timeout") for r in report.results)
    suite = ET.Element(
        "testsuite",
        name=report.subject,
        tests=str(len(report.results)),
        failures=str(sum(r.status == "fail" for r in report.results)),
        errors=str(broken),
        time=str(report.duration_s),
        timestamp=report.started_at.isoformat(),
    )
    for r in report.results:
        case = ET.SubElement(
            suite, "testcase", classname=r.kind, name=title(r), time=str(r.duration_s)
        )
        if r.status != "pass":
            tag = "failure" if r.status == "fail" else "error"
            problem = ET.SubElement(case, tag, message=_xml(r.summary[0] if r.summary else ""))
            problem.text = _xml("\n".join(r.summary))
        if r.metrics:
            numbers = "\n".join(f"{k} {v:g}" for k, v in r.metrics.items())
            ET.SubElement(case, "system-out").text = numbers
    return ET.tostring(suite, encoding="unicode", xml_declaration=True) + "\n"


def _xml(text: str) -> str:
    """Tool output may hold control characters, which XML forbids."""
    return "".join(
        c if c in "\n\t" or 0x20 <= ord(c) < 0xD800 or 0xE000 <= ord(c) < 0xFFFE else "?"
        for c in text
    )


def _was(result: CheckResult, name: str) -> str:
    before = result.baseline.get(name)
    return "" if before is None else f' <span class="soft was">was {before:,g}</span>'


def markdown(report: CheckReport) -> str:
    """A table for a pull request or a CI run page."""
    passed = sum(r.status == "pass" for r in report.results)
    lines = [
        f"### {_cell(report.subject)}: {passed} of {len(report.results)} passed",
        "",
        "| Test | Result | Numbers |",
        "|---|---|---|",
    ]
    for r in report.results:
        numbers = []
        for name, value in r.metrics.items():
            before = f" (was {r.baseline[name]:,g})" if name in r.baseline else ""
            numbers.append(f"{name.replace('_', ' ')} {value:,g}{before}")
        lines.append(f"| {_cell(title(r))} | {WORDS[r.status]} | {_cell(', '.join(numbers))} |")
    if report.requirements:
        lines += ["", "| Requirement | Result |", "|---|---|"]
        lines += [
            f"| {_cell(f'{c.id}: {c.text}')} | {PROVEN[c.status]} |" for c in report.requirements
        ]
    for r in report.results:
        if r.status != "pass" and r.summary:
            shown = "\n".join(r.summary[:20]).replace("`", "'")  # so it cannot end the block
            lines += ["", f"**{_cell(r.name)}**", "", "```text", shown, "```"]
    return "\n".join(lines) + "\n"


def _cell(text: str) -> str:
    """Plain text inside a table: no HTML, and nothing that ends the cell."""
    return escape(text, quote=False).replace("|", "\\|").replace("\n", " ")


STYLE = """
:root{color-scheme:light dark;--line:light-dark(#d9dce1,#383c44);--soft:light-dark(#5c6470,#a3abb8);
--good:light-dark(#17693a,#6fd195);--bad:light-dark(#a8201a,#ff958c);--panel:light-dark(#f5f6f8,#22252b)}
body{font:16px/1.5 system-ui,sans-serif;max-width:60rem;margin:2.5rem auto;padding:0 1rem;
background:light-dark(#fff,#17191d);color:light-dark(#1b1e23,#eceef2)}
h1{font-size:1.5rem;margin:0}h2{font-size:1.1rem;margin:0}p{margin:.3rem 0}
.soft{color:var(--soft)}.pass{color:var(--good)}.fail,.error,.timeout{color:var(--bad)}
section{border-top:1px solid var(--line);padding:1.1rem 0}
header.probe{display:flex;gap:1rem;justify-content:space-between;align-items:baseline}
dl{display:grid;grid-template-columns:repeat(auto-fit,minmax(11rem,1fr));gap:.6rem;margin:.8rem 0}
dt{color:var(--soft);font-size:.85rem}dd{margin:0;font-variant-numeric:tabular-nums;font-size:1.15rem}
.was{font-size:.85rem}
table{border-spacing:0;margin:.6rem 0}td{padding:.25rem 1.2rem .25rem 0;vertical-align:top}
img{max-width:100%;border:1px solid var(--line)}
pre{background:var(--panel);padding:.8rem;overflow-x:auto;font-size:.85rem;white-space:pre-wrap}
"""


def html(report: CheckReport) -> str:
    passed = sum(r.status == "pass" for r in report.results)
    parts = [
        "<!DOCTYPE html>",
        '<html lang="en"><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        f"<title>{escape(report.subject)}</title><style>{STYLE}</style>",
        f"<h1>{escape(report.subject)}</h1>",
        f'<p class="{report.status}"><strong>{passed} of {len(report.results)} passed</strong></p>',
        f'<p class="soft">{report.started_at:%Y-%m-%d %H:%M} UTC, {report.duration_s:.0f} s, on a '
        "local cluster. This shows how the app behaves, not what production will reach.</p>",
    ]
    if report.requirements:
        rows = (
            f"<tr><td>{escape(c.id)}: {escape(c.text)}</td>"
            f'<td class="{c.status}">{PROVEN[c.status]}</td></tr>'
            for c in report.requirements
        )
        parts += ["<section><h2>Requirements</h2>", f"<table>{''.join(rows)}</table></section>"]
    for r in report.results:
        parts += [
            f'<section><header class="probe"><h2>{escape(r.name)}</h2>',
            f'<strong class="{r.status}">{WORDS[r.status]}</strong></header>',
            f'<p class="soft">{escape(r.kind)}, {r.duration_s:.0f} s</p>',
            *(f"<p>{escape(c.id)}: {escape(c.text)}</p>" for c in r.proves),
        ]
        if r.metrics:
            cells = (
                f"<div><dt>{escape(k.replace('_', ' '))}</dt><dd>{v:,g}{_was(r, k)}</dd></div>"
                for k, v in r.metrics.items()
            )
            parts.append(f"<dl>{''.join(cells)}</dl>")
        if r.summary:
            parts.append(f"<pre>{escape(chr(10).join(r.summary))}</pre>")
        for path in r.files:
            link = escape(quote(path))
            if path.endswith(".png"):
                parts.append(f'<img src="{link}" alt="{escape(path)}">')
            else:
                parts.append(f'<p><a href="{link}">{escape(path)}</a></p>')
        parts.append(
            f"<details><summary>Full output</summary><pre>{escape(r.output)}</pre></details>"
            "</section>"
        )
    return "\n".join(parts) + "\n"
