"""billing-guard function: the decision and the Cloud Billing calls, with a fake session."""

import base64
import importlib.util
import json
import re
import sys
from unittest import mock

import pytest
from conftest import REPO

FUNCTION = REPO / "infra" / "gcp" / "billing-guard" / "function"


def load_guard():
    # No bytecode next to the source: it would end up in the deployed zip.
    sys.dont_write_bytecode, before = True, sys.dont_write_bytecode
    try:
        spec = importlib.util.spec_from_file_location("billing_guard", FUNCTION / "guard.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module  # dataclasses look the module up by name
        spec.loader.exec_module(module)
        return module
    finally:
        sys.dont_write_bytecode = before


guard = load_guard()
CONFIG = guard.Config(
    project_id="demo-project", cost_limit=0.0, billing_api="https://billing.example/v1"
)
INFO_URL = "https://billing.example/v1/projects/demo-project/billingInfo"


def event(payload, **attributes):
    data = base64.b64encode(json.dumps(payload).encode()).decode()
    return {"message": {"data": data, "attributes": attributes}, "subscription": "s"}


def fake_session(billing_enabled=True):
    session = mock.Mock()
    session.get.return_value.json.return_value = {
        "billingEnabled": billing_enabled,
        "billingAccountName": "billingAccounts/X" if billing_enabled else "",
    }
    session.put.return_value.json.return_value = {"billingEnabled": False}
    return session


def logs(capsys):
    return [json.loads(line) for line in capsys.readouterr().out.splitlines()]


def test_config_from_env():
    env = {"PROJECT_ID": "p", "COST_LIMIT": "1.5", "BILLING_API": "https://b/v1/"}
    config = guard.Config.from_env(env)
    assert config == guard.Config(project_id="p", cost_limit=1.5, billing_api="https://b/v1")
    assert config.billing_info_url == "https://b/v1/projects/p/billingInfo"


def test_parse_budget_message():
    alert = guard.parse(
        event({"costAmount": 0.42, "budgetAmount": 1, "currencyCode": "USD"}, simulate="True")
    )
    assert alert == guard.Alert(cost=0.42, budget=1.0, currency="USD", simulate=True)


def test_parse_without_attributes_is_not_a_simulation():
    message = event({"costAmount": 2, "budgetAmount": 1})
    del message["message"]["attributes"]
    assert guard.parse(message).simulate is False


@pytest.mark.parametrize(
    ("cost", "limit", "over"),
    [(0.0, 0.0, False), (0.01, 0.0, True), (5.0, 5.0, False), (5.01, 5.0, True)],
)
def test_over_limit_is_strictly_greater(cost, limit, over):
    alert = guard.Alert(cost=cost, budget=1, currency="USD", simulate=False)
    config = guard.Config(project_id="p", cost_limit=limit, billing_api="https://b")
    assert guard.over_limit(alert, config) is over


def test_under_limit_does_not_touch_the_api(capsys):
    new_session = mock.Mock()
    decision = guard.handle(event({"costAmount": 0, "budgetAmount": 1}), CONFIG, new_session)
    assert decision == guard.UNDER_LIMIT
    new_session.assert_not_called()
    assert logs(capsys)[-1]["decision"] == guard.UNDER_LIMIT


def test_over_limit_unlinks_billing(capsys):
    session = fake_session(billing_enabled=True)
    decision = guard.handle(event({"costAmount": 0.01, "budgetAmount": 1}), CONFIG, lambda: session)
    assert decision == guard.UNLINKED
    session.get.assert_called_once_with(INFO_URL, timeout=guard.REQUEST_TIMEOUT_SECONDS)
    session.put.assert_called_once_with(
        INFO_URL, json={"billingAccountName": ""}, timeout=guard.REQUEST_TIMEOUT_SECONDS
    )
    session.put.return_value.raise_for_status.assert_called_once()
    last = logs(capsys)[-1]
    assert last["severity"] == "CRITICAL"
    assert last["decision"] == guard.UNLINKED
    assert last["project"] == "demo-project"


def test_simulation_only_logs(capsys):
    session = fake_session(billing_enabled=True)
    message = event({"costAmount": 9, "budgetAmount": 1}, simulate="true")
    assert guard.handle(message, CONFIG, lambda: session) == guard.SIMULATED
    session.put.assert_not_called()
    last = logs(capsys)[-1]
    assert last["severity"] == "WARNING"
    assert last["simulate"] is True


def test_billing_already_off_is_left_alone():
    session = fake_session(billing_enabled=False)
    message = event({"costAmount": 9, "budgetAmount": 1})
    assert guard.handle(message, CONFIG, lambda: session) == guard.ALREADY_DISABLED
    session.put.assert_not_called()


@pytest.mark.parametrize(
    "message",
    [
        {},
        {"message": {}},
        {"message": {"data": "not base64!"}},
        {"message": {"data": base64.b64encode(b"not json").decode()}},
        event({"budgetAmount": 1}),
        event({"costAmount": "lots"}),
    ],
)
def test_invalid_messages_are_logged_and_ignored(capsys, message):
    new_session = mock.Mock()
    assert guard.handle(message, CONFIG, new_session) == guard.INVALID
    new_session.assert_not_called()
    assert logs(capsys)[-1]["severity"] == "ERROR"


def test_api_errors_propagate():
    session = fake_session()
    session.put.return_value.raise_for_status.side_effect = RuntimeError("403")
    with pytest.raises(RuntimeError, match="403"):
        guard.handle(event({"costAmount": 1}), CONFIG, lambda: session)


def test_dependencies_are_pinned():
    lines = (FUNCTION / "requirements.txt").read_text(encoding="utf-8").splitlines()
    requirements = [line for line in lines if line.strip() and not line.startswith("#")]
    assert requirements
    unpinned = [line for line in requirements if not re.fullmatch(r"[A-Za-z0-9._-]+==\S+", line)]
    assert not unpinned, f"pin with ==: {unpinned}"
    direct = (FUNCTION / "requirements.in").read_text(encoding="utf-8").splitlines()
    wanted = {line.strip().lower() for line in direct if line.strip() and line[0] != "#"}
    assert wanted <= {line.split("==")[0].lower() for line in requirements}
