"""What people copy or already have must keep working: CI examples, versions, old config."""

import json
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest
import yaml

from factory import __version__
from factory.config import ConfigError, load_config

ROOT = Path(__file__).parents[1]
EXAMPLES = ROOT / "examples" / "ci"
SAVED = Path(__file__).with_name("saved_configs")
CHECK = ["uvx", "--quiet", "check-jsonschema==0.40.0", "--builtin-schema"]
GITLAB = [*CHECK, "vendor.gitlab-ci", "--data-transform", "gitlab-ci"]
AZURE = [*CHECK, "vendor.azure-pipelines", "--data-transform", "azure-pipelines"]
AZURE += ["--regex-variant", "nonunicode"]  # its schema has patterns that need this


@pytest.mark.parametrize(
    ("command", "name", "broken"),
    [
        (GITLAB, ".gitlab-ci.yml", ("when: always", "when: sometimes")),
        (AZURE, "azure-pipelines.yml", ("PublishTestResults@2", "PublishNothing@2")),
    ],
)
def test_the_ci_example_is_valid(command, name, broken, tmp_path):
    good = subprocess.run([*command, str(EXAMPLES / name)], capture_output=True, text=True)
    assert good.returncode == 0, good.stdout + good.stderr
    bad = tmp_path / name
    bad.write_text((EXAMPLES / name).read_text(encoding="utf-8").replace(*broken))
    assert subprocess.run([*command, str(bad)], capture_output=True).returncode != 0


@pytest.mark.cluster
def test_the_gitlab_job_can_install_what_it_needs():
    job = yaml.safe_load((EXAMPLES / ".gitlab-ci.yml").read_text(encoding="utf-8"))["readiness"]
    needed = ["docker --version", "docker buildx version", "git --version", "uvx --version"]
    script = " && ".join([*job["before_script"], *needed])
    subprocess.run(["docker", "run", "--rm", job["image"], "sh", "-c", script], check=True)


@pytest.mark.cluster
def test_jenkins_itself_accepts_the_jenkinsfile():
    """Jenkins has no schema, so a real one is asked. Needs the internet for its plugins."""
    recipe = (
        "FROM jenkins/jenkins:lts-jdk21\n"
        "RUN jenkins-plugin-cli --plugins workflow-aggregator junit\n"
    )
    build = ["docker", "build", "--quiet", "--tag", "factory-test-jenkins", "-"]
    subprocess.run(build, input=recipe, text=True, check=True, capture_output=True)
    name, port = "factory-test-jenkins", "127.0.0.1:8099:8080"
    options = ["--env", "JAVA_OPTS=-Djenkins.install.runSetupWizard=false", "--publish", port]
    subprocess.run(["docker", "rm", "-fv", name], capture_output=True)
    subprocess.run(["docker", "run", "-d", "--name", name, *options, name], check=True)
    text = (EXAMPLES / "Jenkinsfile").read_text(encoding="utf-8")
    try:
        assert ask_jenkins(text) == "success"
        assert ask_jenkins(text.replace("steps {", "stepz {")) == "failure"
    finally:
        subprocess.run(["docker", "rm", "-fv", name], capture_output=True)


def ask_jenkins(jenkinsfile):
    url = "http://127.0.0.1:8099/pipeline-model-converter/validateJenkinsfile"
    data = urllib.parse.urlencode({"jenkinsfile": jenkinsfile}).encode()
    for _ in range(120):
        try:
            with urllib.request.urlopen(url, data, timeout=30) as reply:
                return json.load(reply)["data"]["result"]
        except (OSError, urllib.error.HTTPError, ValueError) as exc:
            problem = exc
        time.sleep(1)
    raise AssertionError(f"Jenkins did not answer: {problem}")


def test_everything_people_copy_names_the_current_version():
    files = [ROOT / "README.md", *(p for p in EXAMPLES.iterdir() if p.is_file())]
    for path in files:
        found = re.findall(r"djmorgan26/factory@v([\w.]+)", path.read_text(encoding="utf-8"))
        assert found and set(found) == {__version__}, path


@pytest.mark.parametrize(
    "path", sorted(SAVED.glob("*/*.toml")), ids=lambda p: f"{p.parent.name}-{p.stem}"
)
def test_config_from_an_earlier_version_still_loads(path, tmp_path):
    """Add a folder for each release; never edit one. If a setting has to go, its error must
    say what to use instead, and this test should then check those words."""
    (tmp_path / "factory.toml").write_bytes(path.read_bytes())
    assert load_config(tmp_path).project.name


def test_a_setting_nobody_knows_is_named_with_the_closest_one(tmp_path):
    text = (
        '[project]\nname = "x"\n[readiness]\nprot = 80\n[[readiness.probes]]\nuse = "steady-load"\n'
    )
    (tmp_path / "factory.toml").write_text(text)
    with pytest.raises(ConfigError, match=r"readiness\.prot: no such setting; did you mean `port`"):
        load_config(tmp_path)
