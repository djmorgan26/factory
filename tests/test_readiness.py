"""Readiness rules that need no cluster: config, verdicts and what gets deployed."""

import json

import pytest
from conftest import PRACTICE_APP
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from factory.config import ConfigError, ProbeSpec, ReadinessSpec, load_config
from factory.readiness.runner import judge_scale, pod, probe_files, read_metrics, read_objects

LOAD = {"name": "l", "kind": "load", "image": "x"}


@pytest.mark.parametrize(
    ("probe", "reason"),
    [
        ({**LOAD, "kind": "scale"}, "two replicas"),
        ({**LOAD, "kind": "scale", "replicas": [1, 2]}, "metric"),
        ({**LOAD, "kind": "scale", "replicas": [2, 1], "metric": "m"}, "increasing"),
        ({**LOAD, "replicas": [1, 2]}, "only a scale probe"),
        ({**LOAD, "kind": "chaos"}, "at least one fault"),
        ({**LOAD, "name": "Not A Name"}, "pattern"),
    ],
)
def test_a_probe_that_could_not_prove_anything_is_refused(probe, reason):
    with pytest.raises(ValidationError, match=reason):
        ProbeSpec.model_validate(probe)


def test_the_practice_app_covers_every_kind_with_pinned_tools():
    spec = load_config(PRACTICE_APP).readiness
    assert {p.kind for p in spec.probes} == {"property", "load", "scale", "chaos", "security"}
    for image in [spec.cluster_image, *(p.image for p in spec.probes)]:
        tag = image.rpartition(":")[2]
        assert tag not in ("latest", "stable") and any(c.isdigit() for c in tag), image


def test_growth_is_judged_against_the_smallest_size():
    metrics, problem = judge_scale("rps", {1: 100, 2: 190, 4: 200}, 0.7)
    assert metrics["efficiency_at_2"] == 0.95 and metrics["efficiency_at_4"] == 0.5
    assert problem == "rps at 4 replicas is 200: 50% of perfect growth from 1 (needs 70%)"


@given(st.floats(1, 1e6), st.integers(2, 64), st.floats(0.05, 1))
def test_perfect_growth_always_passes_and_none_never_does(base, size, needed):
    assert judge_scale("m", {1: base, size: base * size}, min(needed, 0.999))[1] is None
    if needed > 1 / size + 1e-6:
        assert judge_scale("m", {1: base, size: base}, needed)[1]


@given(st.dictionaries(st.text(st.characters(categories=["L"]), min_size=1), st.integers()))
def test_metrics_survive_a_round_trip_through_noisy_logs(metrics):
    noisy = f"starting up\n10:02 factory-metrics {json.dumps(metrics)}\nbye {{}}"
    assert read_metrics(noisy) == {k: float(v) for k, v in metrics.items()}


@given(st.text())
def test_odd_logs_never_break_reading_metrics(text):
    read_metrics(f"factory-metrics {{{text}}}")


def test_only_finite_numbers_are_metrics():
    assert read_metrics('factory-metrics {"a": NaN, "b": true, "c": "9", "d": 2}') == {"d": 2.0}


def test_objects_printed_one_after_another_are_all_read():
    two = '{"kind": "Service"}\n{"kind": "List", "items": [{"kind": "Deployment"}]}\n'
    assert [o["kind"] for o in read_objects(two)] == ["Service", "Deployment"]


def test_a_probe_pod_gets_no_privileges_and_no_cluster_account():
    spec = ReadinessSpec(app="a", url="http://a", probes=[LOAD])
    made = pod(spec, spec.probes[0], "l")["spec"]
    container = made["containers"][0]
    assert made["automountServiceAccountToken"] is False
    assert container["securityContext"]["capabilities"] == {"drop": ["ALL"]}
    assert {"name": "TARGET_URL", "value": "http://a"} in container["env"]


def test_probe_files_that_do_not_fit_are_refused(tmp_path):
    (tmp_path / "big.csv").write_text("x" * 1_000_000)
    with pytest.raises(ConfigError, match="too big"):
        probe_files(tmp_path)
