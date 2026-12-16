"""Map each acceptance criterion to pass or fail, from the tests tagged with its ID.

Pytest writes a JUnit XML report (no plugin needed in the project under test),
and the `@pytest.mark.criterion("T01-1")` tags are read from the test sources
with `ast`, so nothing is imported or run to find them.
"""

from __future__ import annotations

import ast
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from pathlib import Path

from factory.config import ProjectConfig
from factory.contracts import Criterion, CriterionResult

MARKER = "criterion"
_JUNIT_FLAG = "--junitxml"
_PARAMS = re.compile(r"\[.*\]$")


def with_junit(config: ProjectConfig, out_dir: Path) -> ProjectConfig:
    """A copy of the config whose pytest checks also write `<out_dir>/<check>.xml`."""
    checks = [
        c.model_copy(update={"run": [*c.run, f"{_JUNIT_FLAG}={out_dir / f'{c.name}.xml'}"]})
        if c.kind == "pytest"
        else c
        for c in config.checks
    ]
    return config.model_copy(update={"checks": checks})


def _criteria_in(node: ast.expr | None) -> list[str]:
    """IDs from `pytest.mark.criterion("ID")` anywhere in an expression (lists included)."""
    found = []
    for call in ast.walk(node) if node is not None else ():
        if (
            isinstance(call, ast.Call)
            and isinstance(call.func, ast.Attribute)
            and call.func.attr == MARKER
        ):
            found += [a.value for a in call.args if isinstance(a, ast.Constant)]
    return [f for f in found if isinstance(f, str)]


def _pytestmark(body: list[ast.stmt]) -> list[str]:
    ids = []
    for stmt in body:
        if isinstance(stmt, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "pytestmark" for t in stmt.targets
        ):
            ids += _criteria_in(stmt.value)
    return ids


def _index(path: Path) -> dict[str, list[str]]:
    """'func' or 'Class.func' to the criterion IDs that apply to it."""
    tree = ast.parse(path.read_bytes(), filename=str(path))
    module_ids = _pytestmark(tree.body)
    index: dict[str, list[str]] = {}

    def add(body: list[ast.stmt], prefix: str, inherited: list[str]) -> None:
        for node in body:
            decorators = [i for d in getattr(node, "decorator_list", []) for i in _criteria_in(d)]
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                index[prefix + node.name] = inherited + decorators
            elif isinstance(node, ast.ClassDef):
                ids = inherited + decorators + _pytestmark(node.body)
                add(node.body, f"{prefix}{node.name}.", ids)

    add(tree.body, "", module_ids)
    return index


def _locate(
    root: Path, classname: str, name: str, parsed: dict[Path, dict[str, list[str]]]
) -> tuple[str, list[str]] | None:
    """Find a JUnit test case's source file and its criterion IDs.

    The classname is a dotted path from pytest's rootdir: package parts, then the
    module, then any classes (for example `tests.hidden.test_t01.TestCart`).
    """
    parts = classname.split(".")
    func = _PARAMS.sub("", name)
    for cut in range(len(parts), 0, -1):
        path = root.joinpath(*parts[:cut]).with_suffix(".py")
        if path.is_file():
            qualname = ".".join([*parts[cut:], func])
            test_id = f"{path.relative_to(root).as_posix()}::{'::'.join([*parts[cut:], name])}"
            if path not in parsed:
                parsed[path] = _index(path)
            return test_id, parsed[path].get(qualname, [])
    return None


def _outcome(case: ET.Element) -> str:
    if case.find("failure") is not None or case.find("error") is not None:
        return "fail"
    return "skipped" if case.find("skipped") is not None else "pass"


def criterion_coverage(
    criteria: Iterable[Criterion], junit_files: Iterable[Path], tests_root: Path
) -> list[CriterionResult]:
    """Each criterion's status: fail if any tagged test failed, pass if one passed and
    none failed, untested otherwise (no tagged test, or all of them skipped)."""
    outcomes: dict[str, list[tuple[str, str]]] = {}
    parsed: dict[Path, dict[str, list[str]]] = {}
    for file in junit_files:
        if not file.is_file():
            continue
        for case in ET.parse(file).getroot().iter("testcase"):
            found = _locate(tests_root, case.get("classname", ""), case.get("name", ""), parsed)
            if found is None:
                continue
            test_id, ids = found
            for cid in ids:
                outcomes.setdefault(cid, []).append((test_id, _outcome(case)))

    results = []
    for criterion in criteria:
        runs = outcomes.get(criterion.id, [])
        seen = {outcome for _, outcome in runs}
        status = "fail" if "fail" in seen else "pass" if "pass" in seen else "untested"
        results.append(
            CriterionResult(
                id=criterion.id,
                text=criterion.text,
                status=status,
                tests=sorted({test_id for test_id, _ in runs}),
            )
        )
    return results
