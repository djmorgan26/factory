"""Reading a reviewer's answer, scoring workers, the scripted model and the model door."""

import asyncio

import pytest
from hypothesis import given
from hypothesis import strategies as st

from factory.config import ReviewSpec
from factory.contracts import CheckReport, HandoffNote, Task, TaskAttempt, Usage, WorkerResult
from factory.evals import score, wilson
from factory.review import ModelReviewer, ReviewError, parse
from factory.sandbox.egress_proxy import ModelDoorProxy
from factory.workers.pi import read_events
from factory.workers.scripted_model import reply, scripted_model


@pytest.mark.parametrize(
    ("text", "findings"),
    [
        ('{"approved": true, "findings": []}', []),
        ('Sure!\n```json\n{"approved": true}\n```', []),
        ('{"approved": false, "findings": ["a.py: wrong"]}', ["a.py: wrong"]),
        # Approving while listing a problem is not an approval.
        ('{"approved": true, "findings": ["a.py: wrong"]}', ["a.py: wrong"]),
    ],
)
def test_verdicts(text, findings):
    assert parse(text) == findings


def test_a_rejection_without_a_reason_is_still_a_rejection():
    assert len(parse('{"approved": false}')) == 1


@given(st.text())
def test_free_text_never_counts_as_approval(text):
    try:
        approved = parse(text) == []
    except ReviewError:
        approved = False
    assert not approved or '"approved"' in text


def test_the_reviewer_rejects_a_reply_that_is_not_a_verdict(monkeypatch):
    task = Task(
        id="T9",
        title="Fix it",
        kind="bug",
        difficulty="easy",
        description="d",
        criteria=[{"id": "T9-1", "text": "it works"}],
    )
    report = CheckReport(
        subject="p", status="pass", started_at="2026-01-01T00:00:00Z", duration_s=1, results=[]
    )
    with scripted_model({}) as server:
        monkeypatch.setenv("REVIEW_KEY", server.key)
        model = {"base_url": server.base_url, "name": "m", "api_key_env": "REVIEW_KEY"}
        reviewer = ModelReviewer(ReviewSpec(model=model, max_diff_chars=100))
        with pytest.raises(ReviewError, match="no clear verdict"):
            reviewer.review(task, "+x", report)
        with pytest.raises(ReviewError, match="split it"):
            reviewer.review(task, "x" * 101, report)


@given(st.integers(0, 200), st.integers(0, 200))
def test_the_interval_always_holds_the_pass_rate(a, b):
    passed, total = min(a, b), max(a, b)
    low, high = wilson(passed, total)
    assert 0 <= low <= high <= 1
    if total:
        assert low - 1e-9 <= passed / total <= high + 1e-9


def attempt(worker, status, usage):
    note = HandoffNote(what_changed=[], what_is_left=[], risks=[], next_step="")
    result = WorkerResult(
        task_id="T1", worker=worker, status="done", summary="", diff="", duration_s=1, handoff=note
    )
    return TaskAttempt(
        task_id="T1", status=status, reason="", duration_s=2, result=result, rounds=2,
        usage=usage, evaluation=None,
    )  # fmt: skip


def test_a_score_counts_only_its_worker_and_never_guesses_cost():
    known = Usage(input_tokens=10, output_tokens=5, cost_usd=0.5)
    attempts = [
        attempt("a", "pass", known),
        attempt("a", "fail", Usage(input_tokens=1, output_tokens=1)),
        attempt("b", "pass", known),
    ]
    a = score("a", "m", attempts)
    assert (a.attempts, a.passed, a.input_tokens, a.cost_usd) == (2, 1, 11, None)
    assert score("b", "m", attempts).cost_usd == 0.5


def test_the_scripted_model_walks_its_script_with_the_offered_tool():
    request = {
        "messages": [{"role": "user", "content": "# Fix it\n\nplease"}],
        "tools": [{"function": {"name": "bash"}}],
    }
    first = reply(request, {"Fix it": ["ls"]})
    assert first["tool_calls"][0]["function"]["name"] == "bash"
    request["messages"] += [first, {"role": "tool", "content": "ok"}]
    assert "tool_calls" not in reply(request, {"Fix it": ["ls"]})


def test_pi_events_give_text_tokens_and_the_last_error():
    line = (
        '{"type":"message_end","message":{"role":"assistant","content":[{"type":"text",'
        '"text":"ok"}],"usage":{"input":3,"cacheRead":2,"output":4}%s}}'
    )
    failed = line % ',"stopReason":"error","errorMessage":"no"'
    assert read_events(f"noise\n{line % ''}\n") == ("ok", None, (5, 4))
    assert read_events(f"{line % ''}\n{failed}\n")[1] == "no"
    assert read_events(f"{failed}\n{line % ''}\n")[1] is None, "a retry that worked is fine"


def test_the_model_door_swaps_the_key_and_serves_only_v1():
    door = ModelDoorProxy("https://models.example/api/v1", "real-key")
    head = door.forward_head(
        "POST", "/v1/chat/completions", b"Host: x\r\nAuthorization: Bearer fake\r\nX-Api-Key: y\r\n"
    ).decode()
    assert head.startswith("POST /api/v1/chat/completions HTTP/1.1\r\n")
    assert "Bearer real-key" in head and "fake" not in head and "X-Api-Key" not in head


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("DELETE", "/v1/files/f1"),
        ("POST", "/v1/files"),
        ("DELETE", "/v1/models"),
        ("POST", "/key/generate"),
        ("POST", "/v1/../key/generate"),
        ("POST", "/v1/chat/completions/../../key/generate"),
        ("POST", "/v1/chat%2fcompletions"),
        ("post", "/v1/chat/completions"),
        ("POST", "http://other.example/v1/chat/completions"),
    ],
)
def test_the_key_can_only_ask_a_model(method, path):
    assert ModelDoorProxy("http://models.example/v1", "k").refuse(method, path)


@given(st.sampled_from(["GET", "POST", "PUT"]), st.text(alphabet="/.%v1abc?", max_size=20))
def test_no_other_path_gets_through_the_model_door(method, path):
    assert ModelDoorProxy("http://models.example/v1", "k").refuse(method, path)


def test_the_model_door_counts_calls():
    async def scenario():
        door = ModelDoorProxy("http://127.0.0.1:9/v1", "k", max_calls=2, log=lambda entry: None)
        server = await asyncio.start_server(door.handle, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        answers = []
        for _ in range(3):
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(b"POST /v1/chat/completions HTTP/1.1\r\nContent-Length: 0\r\n\r\n")
            answers.append((await reader.read()).split(b"\r\n")[0].decode())
            writer.close()
        server.close()
        return answers

    got = asyncio.run(scenario())
    assert [a.split()[1] for a in got] == ["502", "502", "403"]
