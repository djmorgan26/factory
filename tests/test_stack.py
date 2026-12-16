"""The local stack end to end: up, healthy, smoke (completion and trace), down.

Pulls several GB of images, so it runs only with FACTORY_STACK_TESTS=1. It uses its own
compose project and ports, so a stack you already have running is left alone.
"""

import pytest

from factory.stack import down, load_stack_config, smoke, status, up

pytestmark = pytest.mark.stack

PORTS = {
    "FACTORY_POSTGRES_PORT": "15432",
    "FACTORY_LITELLM_PORT": "14000",
    "FACTORY_GRAFANA_PORT": "13000",
    "FACTORY_OTLP_GRPC_PORT": "14317",
    "FACTORY_OTLP_HTTP_PORT": "14318",
    "FACTORY_TEMPO_PORT": "13200",
}


def test_stack_starts_answers_and_traces(monkeypatch):
    for name, port in PORTS.items():
        monkeypatch.setenv(name, port)
    config = load_stack_config()
    config = config.model_copy(update={"project": f"{config.project}-test"})
    try:
        assert up(config) == 0
        services = status(config)
        assert services and all(s.ok for s in services), services

        steps = {s.name: s for s in smoke(config)}
        print("\n".join(f"{s.status.upper():5} {s.name:11} {s.detail}" for s in steps.values()))
        assert steps["trace"].status == "pass", steps["trace"].detail
        if steps.get("ollama") and steps["ollama"].status == "pass":
            assert steps["completion"].status == "pass", steps["completion"].detail
    finally:
        down(config, volumes=True)
