"""Breaking changed lines to see whether tests notice. The real tools run with Docker."""

import json
import subprocess

import pytest
from hypothesis import given
from hypothesis import strategies as st

from factory import loop
from factory.checks import sabotage as sab
from factory.checks.sabotage import Tally, changed_lines, changed_since, check_tests
from factory.config import ConfigError, ProjectConfig, SabotageSpec, load_config
from factory.contracts import Task

CONFIG = """
[project]
name = "calc"

[[checks]]
name = "test"
run = {run}

[sandbox]
base_image = "{image}"
allow_hosts = {hosts}

[sabotage]
base = "main"
{more}
"""
PYTHON = {
    "image": "ghcr.io/astral-sh/uv:0.13.16-python3.13-trixie-slim",
    "hosts": ["pypi.org", "files.pythonhosted.org"],
    "run": ["python", "-m", "unittest", "-q"],
}
NODE = {"image": "node:22", "hosts": ["registry.npmjs.org"], "run": ["node", "--test"]}
PYTHON_CODE = """

def capped(price: int, limit: int | None = None) -> int:
    if limit is not None and price > limit:
        return limit
    return price
"""
PYTHON_TEST = """import unittest
from calc import capped, old
class T(unittest.TestCase):
    def test_it(self):
        self.assertEqual(capped(3, 9), 3)
"""
NODE_CODE = """
export const capped = (price, limit) => {
  if (price > limit) return limit;
  return price;
};
"""
NODE_TEST = """import test from "node:test";
import assert from "node:assert";
import { capped } from "./calc.mjs";
test("it", () => { assert.equal(capped(3, 9), 3); STRONG });
"""


def project(root, language, strong, **more):
    settings = "\n".join(f"{k} = {json.dumps(v)}" for k, v in more.items())
    text = CONFIG.format(**{k: json.dumps(v) if k != "image" else v for k, v in language.items()},
                         more=settings)  # fmt: skip
    (root / "factory.toml").write_text(text)
    python = language is PYTHON
    code = root / ("calc.py" if python else "calc.mjs")
    code.write_text("def old(a, b):\n    return a - b\n" if python else "export const old = 1;\n")
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
    for step in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-qm", "start"]):
        subprocess.run([*git, *step], cwd=root, check=True)
    code.write_text(code.read_text() + (PYTHON_CODE if python else NODE_CODE))
    if python:
        extra = "        self.assertEqual((capped(3, 2), capped(3, 3)), (2, 3))\n"
        (root / "test_calc.py").write_text(PYTHON_TEST + (extra if strong else ""))
    else:
        extra = "assert.equal(capped(3, 2), 2);" if strong else ""
        (root / "calc.test.mjs").write_text(NODE_TEST.replace("STRONG", extra))
    return load_config(root)


@pytest.mark.cluster
@pytest.mark.parametrize("language", [PYTHON, NODE], ids=["python", "javascript"])
def test_weak_tests_are_caught_and_strong_ones_pass(language, tmp_path):
    reports = {}
    for strong in (False, True):
        root = tmp_path / str(strong)
        root.mkdir()
        reports[strong] = check_tests(root, project(root, language, strong))
    weak, strong = reports[False].results[0], reports[True].results[0]
    assert weak.status == "fail" and strong.status == "pass", (weak.summary, strong.summary)
    lines = weak.output.splitlines()
    assert lines and all(":4: " in x or ":5: " in x or ":3: " in x or ":6: " in x for x in lines)
    assert "price > limit" in weak.output
    assert "a - b" not in weak.output, "an unchanged line was broken"
    assert "int | None" not in weak.output, "a type hint was broken"


@pytest.mark.cluster
def test_tests_that_need_the_projects_own_python_still_run(tmp_path):
    """`python` must stay the project's, not the breaking tool's, or every break looks noticed."""
    config = project(tmp_path, PYTHON, False)
    test = (tmp_path / "test_calc.py").read_text()
    own = "import sys\nassert 'cosmic' not in sys.prefix and 'uv-cache' not in sys.prefix\n"
    (tmp_path / "test_calc.py").write_text(own + test)
    result = check_tests(tmp_path, config).results[0]
    assert result.status == "fail" and result.metrics["unnoticed"] > 0, result.summary


@pytest.mark.cluster
def test_it_stops_on_time_and_says_what_it_did_not_try(tmp_path):
    config = project(tmp_path, PYTHON, True, timeout_s=18)
    slow = (tmp_path / "test_calc.py").read_text() + "import time\ntime.sleep(2)\n"
    (tmp_path / "test_calc.py").write_text(slow)
    result = check_tests(tmp_path, config).results[0]
    assert result.metrics["not_tried"] > 0 and result.duration_s < 40
    assert any("out of time (18s) with" in line for line in result.summary)


def test_only_lines_changed_since_the_base_count(tmp_path):
    project(tmp_path, PYTHON, True)
    assert changed_since(tmp_path, "main") == {
        "calc.py": set(range(3, 9)),
        "test_calc.py": set(range(1, 7)),
    }
    with pytest.raises(ConfigError, match="cannot compare with 'nowhere'"):
        changed_since(tmp_path, "nowhere")


def test_a_diff_with_context_gives_the_new_line_numbers():
    diff = (
        "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1,3 +1,4 @@ def f\n a\n-b\n+c\n"
        "+++ d\n e\n@@ -10 +11,0 @@\n-gone\ndiff --git a/y b/y\n--- a/y\n+++ /dev/null\n"
        "@@ -1 +0,0 @@\n-z\n"
    )
    assert changed_lines(diff) == {"x.py": {2, 3}}


@given(st.sets(st.integers(1, 200)))
def test_ranges_cover_exactly_the_lines(lines):
    ranges = sab._ranges(lines)
    assert [n for a, b in ranges for n in range(a, b + 1)] == sorted(lines)
    assert all(b + 1 < c for (_, b), (c, _) in zip(ranges, ranges[1:], strict=False))


@pytest.mark.parametrize(
    ("path", "source"),
    [("shop/cart.py", True), ("web/app.ts", True), ("tests/a.py", False), ("x/tests/a.py", False),
     ("test_a.py", False), ("a/b.test.ts", False), ("README.md", False), ("a.d.ts", False)],
)  # fmt: skip
def test_tests_and_other_files_are_not_broken(path, source):
    assert sab._is_source(path, SabotageSpec()) == source


def test_the_pass_mark_is_a_share():
    spec = SabotageSpec(min_noticed=0.8)
    assert sab._verdict(spec, {"a": {1}}, Tally(8, ["x"] * 2), 1).status == "pass"
    assert sab._verdict(spec, {"a": {1}}, Tally(7, ["x"] * 3), 1).status == "fail"
    nothing = sab._verdict(spec, {}, Tally(), 1)
    late = sab._verdict(spec, {"a": {1}}, Tally(files_not_reached=["a"]), 1)
    assert late.status == "timeout" and "all of a not tried" in late.summary[0]
    assert nothing.status == "pass" and nothing.summary == ["no changed line of code to break"]


def test_the_loop_sends_unnoticed_breaks_back_to_the_worker(tmp_path, monkeypatch):
    from test_loop import Box, Rounds, contextmanager

    @contextmanager
    def fake(*args, **kwargs):
        yield Box()

    seen = []

    def judged(sandbox, config, changed):
        seen.append(changed)
        tally = Tally(9, []) if len(seen) > 1 else Tally(0, ["a.py:1: no test noticed it"])
        return sab._verdict(config.sabotage, changed, tally, 0.1)

    monkeypatch.setattr(loop, "open_sandbox", fake)
    monkeypatch.setattr(loop, "sabotage", judged)
    data = {"project": {"name": "p"}, "checks": [{"name": "test", "run": ["x"]}]}
    config = ProjectConfig.model_validate({**data, "sabotage": {"required": True}})
    criteria = [{"id": "T9-1", "text": "it works"}]
    task = Task(id="T9", title="t", kind="bug", difficulty="easy", description="d",
                criteria=criteria)  # fmt: skip
    worker = Rounds(("a.py", "good"))
    outcome = loop.run_loop(tmp_path, config, task, worker)
    assert outcome.passed and len(outcome.record.rounds) == 2 and seen[0] == {"a.py": {1}}
    assert "a.py:1: no test noticed it" in worker.feedback[1][0]
