"""Local stack pieces that run without Docker: config, rendering, commands and parsing."""

import json
from pathlib import Path

import pytest
import yaml

from factory import stack
from factory.stack import (
    COMPOSE_FILE,
    Deployment,
    StackConfig,
    StackError,
    compose_command,
    endpoint,
    load_stack_config,
    otlp_payload,
    parse_ps,
    render_litellm,
    span,
    tier_models,
    trace_services,
)

TIERS = {"orchestrator", "worker", "fast"}


@pytest.fixture(scope="module")
def config() -> StackConfig:
    return load_stack_config()


@pytest.fixture(scope="module")
def compose() -> dict:
    return yaml.safe_load(COMPOSE_FILE.read_text(encoding="utf-8"))


def test_repo_config_defines_the_three_tiers(config):
    assert set(config.tiers) == TIERS
    assert config.smoke.tier == "fast"


def test_zero_keys_leaves_only_the_keyless_tiers(config):
    rendered = render_litellm(config, {})
    assert {m["model_name"] for m in rendered["model_list"]} == {"fast"}
    assert tier_models(config, rendered)["worker"] == []
    assert rendered["general_settings"]["master_key"] == "os.environ/LITELLM_MASTER_KEY"


def test_a_key_adds_its_deployments_by_reference_only(config):
    secret = "gsk-not-a-real-key"
    rendered = render_litellm(config, {"GROQ_API_KEY": secret, "CEREBRAS_API_KEY": ""})
    groq = [m for m in rendered["model_list"] if m["litellm_params"]["model"].startswith("groq/")]
    assert {m["model_name"] for m in groq} == {"worker", "orchestrator"}
    assert all(m["litellm_params"]["api_key"] == "os.environ/GROQ_API_KEY" for m in groq)
    assert not any("cerebras/" in m["litellm_params"]["model"] for m in rendered["model_list"])
    assert secret not in json.dumps(rendered)


def test_api_base_is_passed_through():
    cfg = StackConfig(
        project="p",
        ollama_url="http://127.0.0.1:1",
        deployments=[Deployment(tier="fast", model="ollama_chat/m", api_base="http://h:1")],
    )
    params = render_litellm(cfg, {})["model_list"][0]["litellm_params"]
    assert params == {"model": "ollama_chat/m", "api_base": "http://h:1"}


def test_smoke_tier_must_exist(tmp_path: Path):
    path = tmp_path / "stack.toml"
    path.write_text(
        'project = "p"\nollama_url = "u"\n[smoke]\ntier = "nope"\n'
        '[[deployments]]\ntier = "fast"\nmodel = "m"\n'
    )
    with pytest.raises(StackError, match="smoke"):
        load_stack_config(path)


def test_every_key_variable_reaches_the_gateway(config, compose):
    env = compose["services"][stack.GATEWAY]["environment"]
    for d in config.deployments:
        if d.api_key_env:
            assert d.api_key_env in env, f"pass {d.api_key_env} through in compose.yaml"
    assert stack.MASTER_KEY_VAR in env and stack.CONFIG_HASH_VAR in env


def test_compose_binds_locally_limits_memory_and_pins_images(compose):
    for name, service in compose["services"].items():
        assert service.get("mem_limit"), f"{name} has no memory limit"
        assert "healthcheck" in service, f"{name} has no healthcheck"
        image = service["image"]
        assert ":" in image and not image.endswith(":latest"), f"{name} image is not pinned"
        for port in service.get("ports", []):
            assert port.startswith("127.0.0.1:${"), f"{name} port {port} is not local and movable"
            assert ":5000" not in port and ":7000" not in port, "AirPlay owns 5000 and 7000"


def test_compose_command_is_explicit(config, tmp_path):
    cmd = compose_command(config, "ps", env_file=tmp_path / "missing.env")
    assert cmd == [
        "docker", "compose", "--project-name", config.project, "--file", str(COMPOSE_FILE), "ps"
    ]  # fmt: skip
    env_file = tmp_path / ".env"
    env_file.write_text("GROQ_API_KEY=x\n")
    cmd = compose_command(config, "up", "--detach", env_file=env_file)
    assert cmd[-4:] == ["--env-file", str(env_file), "up", "--detach"]


RESOLVED = {
    "services": {
        "litellm": {"ports": [{"target": 4000, "published": "14000", "host_ip": "127.0.0.1"}]},
        "lgtm": {"ports": [{"target": 3000, "published": "3000"}]},
    }
}


def test_endpoint_reads_published_ports():
    assert endpoint(RESOLVED, "litellm", 4000) == "http://127.0.0.1:14000"
    assert endpoint(RESOLVED, "lgtm", 3000) == "http://127.0.0.1:3000"
    with pytest.raises(StackError, match="4318"):
        endpoint(RESOLVED, "lgtm", 4318)


def test_parse_ps_accepts_lines_and_lists():
    rows = [{"Service": "a", "State": "running"}, {"Service": "b", "State": "exited"}]
    lines = "\n".join(json.dumps(r) for r in rows)
    assert parse_ps(lines) == rows
    assert parse_ps(json.dumps(rows)) == rows
    assert parse_ps("  \n") == []


def test_otlp_span_shape():
    s = span("a" * 32, "b" * 16, "chat fast", 1, 2, parent_id="c" * 16, kind=3,
             attributes={"gen_ai.request.model": "fast", "gen_ai.usage.input_tokens": 7},
             error="boom")  # fmt: skip
    assert s["traceId"] == "a" * 32 and s["parentSpanId"] == "c" * 16
    assert s["startTimeUnixNano"] == "1" and s["status"] == {"code": 2, "message": "boom"}
    assert {"key": "gen_ai.usage.input_tokens", "value": {"intValue": "7"}} in s["attributes"]
    resource = otlp_payload([s])["resourceSpans"][0]["resource"]
    assert resource["attributes"][0]["value"]["stringValue"] == stack.SERVICE_NAME


def test_trace_services_counts_spans_per_service():
    def batch(service, n, key="scopeSpans"):
        attrs = [{"key": "service.name", "value": {"stringValue": service}}]
        return {"resource": {"attributes": attrs}, key: [{"spans": [{}] * n}]}

    assert trace_services({"batches": [batch("factory", 2), batch("litellm", 3)]}) == {
        "factory": 2,
        "litellm": 3,
    }
    v2 = {"trace": {"resourceSpans": [batch("factory", 1, "instrumentationLibrarySpans")]}}
    assert trace_services(v2) == {"factory": 1}
    assert trace_services({}) == {}
