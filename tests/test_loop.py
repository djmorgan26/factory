"""The loop's rules, without Docker or a model: fake sandboxes, scripted rounds."""

from contextlib import contextmanager

import pytest
from hypothesis import given
from hypothesis import strategies as st

from factory import loop
from factory.config import LoopSpec, ProjectConfig
from factory.contracts import Task, Usage
from factory.evidence.recorder import load_statement, verify_run
from factory.review import Review, ReviewError
from factory.sandbox import ExecResult, SandboxNeeds
from factory.workers import WorkerOutput

TASK = Task(
    id="T9",
    title="Fix it",
    kind="bug",
    difficulty="easy",
    description="d",
    criteria=[{"id": "T9-1", "text": "it works"}],
)


def diff_of(path: str, text: str) -> str:
    return (
        f"diff --git a/{path} b/{path}\nnew file mode 100644\n--- /dev/null\n+++ b/{path}\n"
        f"@@ -0,0 +1 @@\n+{text}\n"
    )


class Box:
    """Holds the worker's current diff; its checks pass when the applied diff says good."""

    name, model_url = "box", None

    def __init__(self):
        self.current, self.applied = "", ""

    def exec(self, command, timeout_s=None, stdin=None):
        if command[:2] == ["git", "apply"]:
            self.applied = stdin.decode()
            return ExecResult(list(command), 0, "", 0.1)
        ok = "+good" in self.applied
        return ExecResult(list(command), 0 if ok else 1, "" if ok else "boom at line 12\n", 0.1)

    def diff(self):
        return self.current

    def egress_log(self):
        return []


class Rounds:
    """Writes one prepared result per round and remembers the feedback it got."""

    name, needs = "rounds", SandboxNeeds()

    def __init__(self, *results, usage=None):
        self.results, self.usage, self.feedback = list(results), usage, []

    def run(self, task, sandbox, timeout_s, feedback=()):
        self.feedback.append(list(feedback))
        path, text = self.results[min(len(self.feedback), len(self.results)) - 1]
        sandbox.current = diff_of(path, text) if path else ""
        return WorkerOutput("done", "wrote it", usage=self.usage)


class Opinions:
    def __init__(self, *answers):
        self.answers, self.seen = list(answers), []

    def review(self, task, diff, report):
        self.seen.append((task, diff, report))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return Review(answer)


@pytest.fixture
def run(tmp_path, monkeypatch):
    @contextmanager
    def fake(*args, **kwargs):
        yield Box()

    monkeypatch.setattr(loop, "open_sandbox", fake)

    def go(worker, reviewer=None, **limits):
        data = {
            "project": {"name": "p"},
            "checks": [{"name": "test", "run": ["x"]}],
            "loop": limits,
        }
        config = ProjectConfig.model_validate(data)
        outcome = loop.run_loop(tmp_path, config, TASK, worker, reviewer=reviewer)
        assert verify_run(tmp_path, outcome.record.run_id) == []
        return outcome

    go.root = tmp_path
    return go


def test_a_failure_is_fed_back_and_the_next_round_passes(run):
    worker = Rounds(("a.py", "bad"), ("a.py", "good"))
    outcome = run(worker)
    assert outcome.passed and len(outcome.record.rounds) == 2
    assert worker.feedback[0] == []
    assert "check 'test' did not pass" in worker.feedback[1][0] and "boom" in worker.feedback[1][0]
    assert load_statement(run.root, outcome.record.run_id).predicate.rounds == 2


def test_the_same_failure_twice_stops_as_stuck(run):
    outcome = run(Rounds(("a.py", "bad")), max_rounds=9)
    assert outcome.record.stop_reason == "stuck" and len(outcome.record.rounds) == 2


def test_the_round_cap_comes_from_config(run):
    outcome = run(Rounds(("a.py", "bad")), max_rounds=3, stuck_after=9)
    assert outcome.record.stop_reason == "max_rounds" and len(outcome.record.rounds) == 3


def test_a_token_budget_stops_the_loop(run):
    used = Usage(input_tokens=90, output_tokens=20, cost_usd=0.1)
    outcome = run(Rounds(("a.py", "bad"), usage=used), max_tokens=100, stuck_after=9)
    assert outcome.record.stop_reason == "budget" and len(outcome.record.rounds) == 1


def test_changing_a_protected_file_never_passes(run):
    outcome = run(Rounds(("factory.toml", "good")))
    assert outcome.record.status == "fail"
    assert "factory.toml is protected" in outcome.record.rounds[0].findings[0]


def test_doing_nothing_never_passes(run):
    outcome = run(Rounds((None, "")))
    assert outcome.record.rounds[0].findings == ["no file was changed"]
    assert outcome.record.status == "fail"


def test_review_findings_go_back_like_check_failures(run):
    worker, reviewer = Rounds(("a.py", "good")), Opinions(["a.py: misses zero"], [])
    outcome = run(worker, reviewer)
    assert outcome.passed and worker.feedback[1] == ["review: a.py: misses zero"]


def test_the_reviewer_sees_only_the_task_the_diff_and_the_checks(run):
    reviewer = Opinions([])
    run(Rounds(("a.py", "good")), reviewer)
    task, diff, report = reviewer.seen[0]
    assert task == TASK and "+good" in diff and report.status == "pass"
    assert "wrote it" not in f"{task}{diff}{report}", "the worker's own words must not leak"


def test_a_reviewer_is_not_asked_while_checks_fail(run):
    reviewer = Opinions()
    run(Rounds(("a.py", "bad")), reviewer)
    assert reviewer.seen == []


def test_a_broken_review_is_an_error_not_an_approval(run):
    outcome = run(Rounds(("a.py", "good")), Opinions(ReviewError("no clear verdict")))
    assert not outcome.passed and outcome.record.status == "error"


def test_a_cost_limit_without_prices_is_refused():
    data = {"project": {"name": "p"}, "checks": [{"name": "t", "run": ["x"]}]}
    with pytest.raises(ValueError, match="prices"):
        ProjectConfig.model_validate({**data, "loop": {"max_cost_usd": 1}})


# Properties: these hold for any input, not just the examples above.

texts = st.sampled_from(["bad", "good"])
paths = st.sampled_from(["a.py", "src/b.py", "factory.toml", ".github/workflows/ci.yml", None])


@given(
    rounds=st.lists(st.tuples(paths, texts), min_size=1, max_size=6),
    cap=st.integers(1, 5),
    stuck_after=st.integers(2, 4),
)
def test_any_run_ends_in_time_and_passes_only_when_it_holds(
    rounds, cap, stuck_after, tmp_path_factory
):
    @contextmanager
    def fake(*args, **kwargs):
        yield Box()

    original, loop.open_sandbox = loop.open_sandbox, fake
    try:
        data = {"project": {"name": "p"}, "checks": [{"name": "test", "run": ["x"]}]}
        data["loop"] = {"max_rounds": cap, "stuck_after": stuck_after}
        config = ProjectConfig.model_validate(data)
        root = tmp_path_factory.mktemp("run")
        outcome = loop.run_loop(root, config, TASK, Rounds(*rounds))
    finally:
        loop.open_sandbox = original
    path, text = rounds[min(len(outcome.record.rounds), len(rounds)) - 1]
    assert 1 <= len(outcome.record.rounds) <= cap
    assert outcome.passed == (path in ("a.py", "src/b.py") and text == "good")


@given(st.text(max_size=80), st.integers(0, 10**6), st.integers(0, 10**6))
def test_a_repeat_is_seen_whatever_its_line_numbers(text, a, b):
    assert loop.fingerprint([f"{text}:{a}:"]) == loop.fingerprint([f"{text}:{b}:"])


@given(st.lists(st.sampled_from("abc"), max_size=8), st.integers(2, 4))
def test_stuck_means_the_last_findings_are_all_the_same(seen, after):
    expected = len(seen) >= after and all(s == seen[-1] for s in seen[-after:])
    assert loop.is_stuck(seen, after) == expected


def test_default_protected_files_cover_the_checks():
    protected = LoopSpec().protected
    diff = diff_of(".github/workflows/ci.yml", "x") + diff_of("src/ok.py", "x")
    assert loop.protected_changes(diff, protected) == [".github/workflows/ci.yml"]
