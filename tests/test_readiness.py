"""Readiness rules that need no cluster: config, verdicts, reports and what gets deployed."""

import json
import re
from base64 import b64encode
from xml.etree import ElementTree as ET

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from factory.cli import main
from factory.config import ConfigError, ProbeSpec, ProjectConfig, ReadinessSpec, probe_catalog
from factory.contracts import CheckReport, CheckResult
from factory.readiness.cluster import full_name
from factory.readiness.report import save
from factory.readiness.runner import (
    SABOTAGE,
    Outcome,
    containers,
    images,
    judge_sabotage,
    judge_scale,
    probe_files,
    probe_pod,
    read_metrics,
    read_objects,
    read_secrets,
    service,
)
from factory.secrets import redact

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


def test_the_catalog_covers_every_kind_with_pinned_tools():
    catalog = probe_catalog()
    assert {p.get("kind", "generic") for p in catalog.values()} | {"generic"} == set(SABOTAGE)
    images = [p["image"] for p in catalog.values()] + [
        ReadinessSpec.model_fields["cluster_image"].default
    ]
    for image in images:
        tag = image.rpartition(":")[2]
        assert tag not in ("latest", "stable") and any(c.isdigit() for c in tag), image


@pytest.mark.parametrize("name", probe_catalog())
def test_every_ready_made_probe_works_as_is_and_can_be_changed(name):
    values = {"user": "alice", "other_user": "bob", "dependency": "db:5432", "tests": "journeys"}
    needs = {n: values[n] for n in probe_catalog()[name].get("needs", [])}
    probe = ProbeSpec.model_validate({"use": name, **needs})
    assert probe.name == name and probe.image
    changed = ProbeSpec.model_validate(
        {"use": name, "name": "mine", "env": {"EXTRA": "1"}, **needs}
    )
    assert changed.name == "mine" and changed.env == {**probe.env, "EXTRA": "1"}
    for used in re.findall(r"\$\((\w+)\)", " ".join(probe.args)):
        assert used == "TARGET_URL" or used in probe.env, f"nothing sets {used}"


def test_the_list_shows_every_probe_with_what_it_needs(capsys):
    assert main(["readiness", "list"]) == 0
    shown = capsys.readouterr().out
    for name, probe in probe_catalog().items():
        assert name in shown and probe["question"] in shown
    assert "needs: user, other_user" in shown and "needs: dependency" in shown


def test_an_unknown_ready_made_probe_lists_the_known_ones():
    with pytest.raises(ValidationError, match="steady-load"):
        ProbeSpec.model_validate({"use": "stedy-load"})


@pytest.mark.parametrize(
    ("spec", "reason"),
    [
        ({"manifests": "deploy"}, "url says where"),
        ({"manifests": "deploy", "url": "http://a", "port": 80}, "not both"),
        ({"url": "http://a"}, "goes with manifests"),
        ({"probes": [{"use": "steady-load"}]}, "needs a service"),
        ({"port": 80, "probes": [LOAD, LOAD]}, "unique"),
        ({"port": 80, "probes": [{**LOAD, "user": "ann"}]}, "readiness.users.ann"),
        ({"port": 80, "probes": [{"use": "private-data"}]}, "needs other_user and user"),
        ({"port": 80, "probes": [{"use": "slow-dependency"}]}, "needs dependency"),
        (
            {"port": 80, "probes": [{"use": "slow-dependency", "dependency": "db:5432"}]},
            "manifests that deploy it",
        ),
    ],
)
def test_a_setup_that_could_not_work_says_why(spec, reason):
    with pytest.raises(ValidationError, match=reason):
        ReadinessSpec.model_validate({"probes": [LOAD], **spec})


def test_a_port_is_enough_to_deploy_a_service():
    spec = ReadinessSpec(port=9000, health="/up", env={"A": "b"}, probes=[LOAD])
    deployment, address = service(spec)
    container = deployment["spec"]["template"]["spec"]["containers"][0]
    assert spec.target_url == "http://app:9000"
    assert address["metadata"]["name"] == "app" and address["spec"]["ports"] == [{"port": 9000}]
    assert container["readinessProbe"]["httpGet"] == {"path": "/up", "port": 9000}
    assert container["resources"]["limits"]["cpu"], "scale means nothing without a CPU limit"


def test_sabotage_turns_the_verdict_round():
    blind = judge_sabotage(Outcome("pass", 0, "", {}), "slow")
    assert blind.status == "fail" and "did not notice" in blind.problem
    assert judge_sabotage(Outcome("fail", 1, "", {}), "slow").status == "pass"
    broken = judge_sabotage(Outcome("error", None, "", {}, "no cluster"), "slow")
    assert (broken.status, broken.problem) == ("error", "no cluster"), "not tested is not noticed"


@pytest.mark.parametrize(
    ("image", "registry", "path"),
    [
        ("python:3.13-slim", "docker.io", "library/python:3.13-slim"),
        ("grafana/k6:2.4.0", "docker.io", "grafana/k6:2.4.0"),
        ("ghcr.io/a/b:1", "ghcr.io", "a/b:1"),
        ("localhost/a:1", "localhost", "a:1"),
        ("registry:5000/a@sha256:0", "registry:5000", "a@sha256:0"),
    ],
)
def test_an_image_name_is_split_the_way_docker_reads_it(image, registry, path):
    assert full_name(image) == (registry, path)


def test_the_image_list_includes_those_in_manifests(tmp_path):
    (tmp_path / "deploy").mkdir()
    text = "spec:\n  - image: 'postgres:18' # db\n  - name: x\n    image: redis:8\n"
    (tmp_path / "deploy" / "db.yaml").write_text(text)
    spec = {"manifests": "deploy", "url": "http://a", "probes": [{"use": "steady-load"}]}
    config = ProjectConfig(project={"name": "x"}, readiness=spec)
    found = images(tmp_path, config)
    assert {"postgres:18", "redis:8", spec_image("steady-load")} < set(found)
    assert set(config.readiness.system_images) < set(found)


def spec_image(name: str) -> str:
    return probe_catalog()[name]["image"]


def test_secrets_reach_pods_by_name_and_never_by_value(tmp_path):
    (tmp_path / ".env.example").write_text("TOKEN=\n")
    (tmp_path / ".env").write_text("TOKEN=s3cret-value\n")
    probe = {"use": "odd-input", "user": "ann"}
    spec = {"port": 80, "secrets": ["TOKEN"], "users": {"ann": {"secret": "TOKEN"}}}
    config = ProjectConfig(project={"name": "x"}, readiness={**spec, "probes": [probe]})
    app, sign_in = read_secrets(tmp_path, config)
    assert app["stringData"] == {"TOKEN": "s3cret-value"}
    assert sign_in["stringData"] == {"ann": "Bearer s3cret-value"}
    ready = config.readiness
    pod = probe_pod(ready, ready.probes[0], "x", "app:1")
    assert "s3cret" not in json.dumps([pod, service(ready)])
    container = pod["spec"]["containers"][0]
    assert container["args"][-2:] == ["--header", "$(AUTH_HEADER): $(AUTH_VALUE)"]
    assert "s3cret" not in redact(b64encode(b"Bearer s3cret-value").decode() + " s3cret-value")


def test_containers_are_found_in_any_kind_of_workload():
    pod = {"containers": [{"image": "a"}], "initContainers": [{"image": "b"}]}
    job = {"kind": "CronJob", "spec": {"jobTemplate": {"spec": {"template": {"spec": pod}}}}}
    assert [c["image"] for c in containers([job, {"kind": "Service"}])] == ["a", "b"]


NASTY = CheckResult(
    name="odd-input",
    kind="property",
    command=["x"],
    status="fail",
    exit_code=1,
    duration_s=1,
    summary=["<script>alert(1)</script> \x1b[31m & \x00 ```"],
    output="</pre><script>alert(2)</script>",
    metrics={"p95_ms": 12.5},
    proves=[{"id": "API-1", "text": "Odd input is refused"}],
)


def test_reports_are_safe_to_open_whatever_a_tool_printed(tmp_path):
    report = CheckReport(
        subject="shop", status="fail", started_at="2026-01-01T00:00:00Z", duration_s=1,
        results=[NASTY],
    )  # fmt: skip
    save(report, tmp_path)
    page = (tmp_path / "report.html").read_text(encoding="utf-8")
    assert "<script>" not in page and "API-1: Odd input is refused" in page
    table = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "| odd-input; API-1: Odd input is refused | Failed | p95 ms 12.5 |" in table
    assert table.count("```") == 2, "a tool cannot end the block its words are in"
    case = ET.parse(tmp_path / "junit.xml").getroot().find("testcase")
    assert case.get("name") == "odd-input; API-1: Odd input is refused"
    assert case.find("failure") is not None
    assert CheckReport.model_validate_json((tmp_path / "report.json").read_bytes()) == report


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
    spec = ReadinessSpec(port=80, probes=[{"name": "own", "command": ["check"]}])
    made = probe_pod(spec, spec.probes[0], "own", "app:1")["spec"]
    container = made["containers"][0]
    assert made["automountServiceAccountToken"] is False
    assert container["securityContext"]["capabilities"] == {"drop": ["ALL"]}
    assert container["image"] == "app:1", "a probe without an image runs in the project's own"
    assert {"name": "TARGET_URL", "value": "http://app:80"} in container["env"]


def test_probe_files_that_do_not_fit_are_refused(tmp_path):
    (tmp_path / "big.csv").write_text("x" * 1_000_000)
    with pytest.raises(ConfigError, match="too big"):
        probe_files(tmp_path)
