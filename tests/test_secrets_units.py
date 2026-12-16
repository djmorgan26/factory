"""Secrets without the network: policy, redaction, the .env parser, a fake Secret Manager, CLI."""

import logging
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from enum import Enum
from types import SimpleNamespace

import pytest
from conftest import REPO
from pydantic import SecretStr

from factory.cli import main
from factory.config import ConfigError, SecretsSpec, load_config
from factory.secrets import open_store, policy, redaction, required_names
from factory.secrets.base import SecretError, SecretInfo
from factory.secrets.env import EnvStore, parse_env
from factory.secrets.gcp import GcpStore, adc_file, gcp_ready

NOW = datetime(2026, 12, 16, tzinfo=UTC)
SPEC = SecretsSpec(backend="gcp", project="demo")


@pytest.fixture(autouse=True)
def _forget_values():
    redaction.clear()
    yield
    redaction.clear()


# --- a fake Secret Manager client --------------------------------------------------------


class State(Enum):
    ENABLED = 1
    DISABLED = 2
    DESTROYED = 3


class NotFound(Exception):
    code = 404


# The real API takes a project id or number, and answers with the number.
PROJECT_ID, PROJECT_NUMBER = "projects/demo/", "projects/123/"


def _key(name):
    return name.replace(PROJECT_NUMBER, PROJECT_ID)


def _shown(name):
    return name.replace(PROJECT_ID, PROJECT_NUMBER)


class FakeClient:
    """Just enough of SecretManagerServiceClient, taking requests as dicts like the real one."""

    def __init__(self):
        self.secrets: dict[str, SimpleNamespace] = {}
        self.versions: dict[str, list[SimpleNamespace]] = {}
        self.clock = NOW

    def _tick(self):
        self.clock += timedelta(seconds=1)
        return self.clock

    def get_secret(self, request):
        if _key(request["name"]) not in self.secrets:
            raise NotFound(request["name"])
        return self.secrets[_key(request["name"])]

    def create_secret(self, request):
        key = _key(f"{request['parent']}/secrets/{request['secret_id']}")
        body = request["secret"]
        secret = SimpleNamespace(
            name=_shown(key), labels=dict(body["labels"]), expire_time=body.get("expire_time")
        )
        self.secrets[key] = secret
        self.versions[key] = []
        return secret

    def update_secret(self, request):
        assert request["update_mask"] == {"paths": ["expire_time"]}
        secret = self.secrets[_key(request["secret"]["name"])]
        secret.expire_time = request["secret"]["expire_time"]
        return secret

    def add_secret_version(self, request):
        key = _key(request["parent"])
        versions = self.versions[key]
        version = SimpleNamespace(
            name=_shown(f"{key}/versions/{len(versions) + 1}"),
            state=State.ENABLED,
            create_time=self._tick(),
            data=request["payload"]["data"],
        )
        versions.append(version)
        return version

    def list_secret_versions(self, request):
        versions = list(reversed(self.versions[_key(request["parent"])]))
        if request.get("filter") == "state:ENABLED":
            versions = [v for v in versions if v.state is State.ENABLED]
        return versions

    def destroy_secret_version(self, request):
        secret = _key(request["name"]).rsplit("/versions/", 1)[0]
        for version in self.versions[secret]:
            if _key(version.name) == _key(request["name"]):
                version.state = State.DESTROYED

    def access_secret_version(self, request):
        secret = _key(request["name"]).rsplit("/versions/", 1)[0]
        enabled = [v for v in self.versions.get(secret, []) if v.state is State.ENABLED]
        if not enabled:
            raise NotFound(request["name"])
        return SimpleNamespace(payload=SimpleNamespace(data=enabled[-1].data))

    def list_secrets(self, request):
        parent = _key(request["parent"] + "/")
        return [s for key, s in self.secrets.items() if key.startswith(parent)]


# --- policy ------------------------------------------------------------------------------


def info(created_days_ago=0, expires_in=90, name="TOKEN"):
    return SecretInfo(
        name,
        NOW - timedelta(days=created_days_ago),
        None if expires_in is None else NOW + timedelta(days=expires_in),
        "1",
    )


def problems(infos, **kwargs):
    return [(f.name, f.level, f.problem) for f in policy.check(infos, NOW, SPEC, **kwargs)]


def test_validate_days_allows_exactly_the_maximum():
    assert policy.validate_days(365, SPEC) == 365
    assert policy.validate_days(1, SPEC) == 1
    for bad in (0, -1, 366):
        with pytest.raises(SecretError, match="from 1 to 365"):
            policy.validate_days(bad, SPEC)


def test_validity_of_exactly_365_days_passes_and_366_fails():
    assert problems([info(expires_in=365)]) == []
    assert problems([info(expires_in=366)]) == [
        ("TOKEN", "fail", "valid for 366 days, more than 365")
    ]
    assert problems([info(created_days_ago=10, expires_in=356)]) == [
        ("TOKEN", "fail", "valid for 366 days, more than 365")
    ]


def test_expiring_soon_warns_and_expired_or_never_fails():
    assert problems([info(expires_in=30)]) == [("TOKEN", "warn", "expires in 30 days")]
    assert problems([info(expires_in=31)]) == []
    assert problems([info(expires_in=0)]) == [("TOKEN", "fail", "expired")]
    assert problems([info(expires_in=None)]) == [("TOKEN", "fail", "never expires")]


def test_missing_names_fail_and_expiry_is_skipped_when_not_tracked():
    found = problems([info(expires_in=None)], required=["TOKEN", "OTHER"], tracks_expiry=False)
    assert found == [("OTHER", "fail", "missing from the store")]


def test_spec_rejects_inconsistent_settings():
    with pytest.raises(ValueError, match="needs a project"):
        SecretsSpec(backend="gcp")
    with pytest.raises(ValueError, match="default_days"):
        SecretsSpec(default_days=200, max_days=100)
    with pytest.raises(ValueError, match="less than or equal to 365"):
        SecretsSpec(max_days=366)
    assert SecretsSpec(max_days=365).max_days == 365


def test_gcp_ready_looks_only_at_the_credentials_file(tmp_path, monkeypatch):
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(tmp_path / "missing.json"))
    assert gcp_ready() is False
    bad = tmp_path / "bad.json"
    bad.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(bad))
    assert gcp_ready() is False
    monkeypatch.delenv("GOOGLE_APPLICATION_CREDENTIALS")
    monkeypatch.setenv("CLOUDSDK_CONFIG", str(tmp_path))
    assert adc_file() == tmp_path / "application_default_credentials.json"


# --- redaction ---------------------------------------------------------------------------


def test_redact_scrubs_registered_values_longest_first():
    redaction.register("abc")
    redaction.register(SecretStr("abcdef"))
    redaction.register("")
    assert redaction.redact("x abcdef y abc z") == "x [redacted] y [redacted] z"


def test_redact_filter_scrubs_log_records(caplog):
    redaction.register("s3cret-value")
    logger = logging.getLogger("test.redact")
    logger.addFilter(redaction.RedactFilter())
    with caplog.at_level(logging.INFO, logger="test.redact"):
        logger.info("token is %s", "s3cret-value")
    assert "s3cret-value" not in caplog.text
    assert "[redacted]" in caplog.text


# --- env backend -------------------------------------------------------------------------


def test_parse_env_handles_comments_quotes_and_export():
    text = "\n".join(
        [
            "# a comment",
            "",
            "PLAIN=value",
            "export EXPORTED=yes",
            "SPACED = padded   # trailing comment",
            "HASH=a#b",
            'DOUBLE="two words # not a comment"',
            'ESCAPED="line\\nnext \\"q\\""',
            "SINGLE='raw \\n kept'",
            "EMPTY=",
        ]
    )
    assert parse_env(text) == {
        "PLAIN": "value",
        "EXPORTED": "yes",
        "SPACED": "padded",
        "HASH": "a#b",
        "DOUBLE": "two words # not a comment",
        "ESCAPED": 'line\nnext "q"',
        "SINGLE": "raw \\n kept",
        "EMPTY": "",
    }


@pytest.mark.parametrize("line", ["no equals sign", "1BAD=x", 'OPEN="never closed', "Q='a' b"])
def test_parse_env_errors_name_the_line_not_the_value(line):
    with pytest.raises(SecretError, match=r"\.env:2") as err:
        parse_env(f"# first\n{line}")
    assert "never closed" not in str(err.value)


def test_parse_env_lines_end_only_at_newlines():
    # Found by fuzz/fuzz_env.py: str.splitlines() also split on these.
    value = "page\x0cbreak line\x85next"
    assert parse_env(f'A="{value}"\r\nB=2\rC=3') == {"A": value, "B": "2", "C": "3"}


def test_env_store_reads_file_then_environment_and_is_read_only(tmp_path):
    env = tmp_path / ".env"
    env.write_text("FROM_FILE=file\nOVERRIDDEN=file\nBLANK=\n", encoding="utf-8")
    environ = {"OVERRIDDEN": "environ", "KNOWN": "k", "PATH": "/bin"}
    store = EnvStore(env, known=["KNOWN", "ABSENT"], environ=environ)
    assert [i.name for i in store.list()] == ["FROM_FILE", "KNOWN", "OVERRIDDEN"]
    assert store.get("OVERRIDDEN").get_secret_value() == "environ"
    assert redaction.redact("environ") == "[redacted]"
    with pytest.raises(SecretError, match="not set"):
        store.get("BLANK")
    with pytest.raises(SecretError, match="read-only"):
        store.set("FROM_FILE", SecretStr("x"), 30)


def test_env_example_lists_names_without_values():
    spec = load_config(REPO).secrets
    values = parse_env((REPO / spec.example_file).read_text(encoding="utf-8"))
    assert "CLAUDE_CODE_OAUTH_TOKEN" in values
    assert all(v == "" for v in values.values()), "the example file must hold no values"


# --- gcp backend -------------------------------------------------------------------------


def test_gcp_set_creates_labels_expires_and_destroys_older_versions():
    client = FakeClient()
    store = GcpStore(SPEC, client=client)
    first = store.set("TOKEN", SecretStr("one"), 30)
    path = "projects/demo/secrets/TOKEN"
    assert client.secrets[path].labels == {"managed-by": "factory"}
    assert first.version == "1"

    second = store.set("TOKEN", SecretStr("two"), 90)
    states = [v.state for v in client.versions[path]]
    assert states == [State.DESTROYED, State.ENABLED]
    assert second.version == "2"
    assert client.secrets[path].expire_time == second.expires
    assert timedelta(days=89) < second.expires - datetime.now(UTC) <= timedelta(days=90)
    assert store.get("TOKEN").get_secret_value() == "two"
    assert redaction.redact("two") == "[redacted]"


def test_gcp_set_enforces_policy_before_touching_the_store():
    client = FakeClient()
    store = GcpStore(SPEC, client=client)
    with pytest.raises(SecretError, match="from 1 to 365"):
        store.set("TOKEN", SecretStr("v"), 366)
    with pytest.raises(SecretError, match="bad secret name"):
        store.set("bad-name", SecretStr("v"), 30)
    with pytest.raises(SecretError, match="empty"):
        store.set("TOKEN", SecretStr(""), 30)
    assert client.secrets == {}


def test_gcp_list_reports_metadata_only():
    client = FakeClient()
    store = GcpStore(SPEC, client=client)
    store.set("B_TOKEN", SecretStr("b"), 10)
    store.set("A_TOKEN", SecretStr("a"), 20)
    store.set("A_TOKEN", SecretStr("a2"), 20)
    infos = store.list()
    assert [(i.name, i.version) for i in infos] == [("A_TOKEN", "2"), ("B_TOKEN", "1")]
    assert all(i.created and i.expires for i in infos)
    with pytest.raises(SecretError, match="not in Secret Manager"):
        store.get("MISSING")


def test_core_imports_no_vendor_sdk():
    code = "import sys, factory.cli; print(any(m.startswith('google') for m in sys.modules))"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"


def test_open_store_picks_the_backend(tmp_path):
    (tmp_path / ".env.example").write_text("NEEDED=\n", encoding="utf-8")
    assert required_names(tmp_path, SecretsSpec()) == ["NEEDED"]
    assert isinstance(open_store(tmp_path, SecretsSpec()), EnvStore)
    assert isinstance(open_store(tmp_path, SPEC), GcpStore)


# --- CLI ---------------------------------------------------------------------------------


def write_project(root, backend="gcp"):
    lines = ['[project]\nname = "demo"\n\n[[checks]]\nname = "ok"\nrun = ["true"]\n']
    lines.append(f'[secrets]\nbackend = "{backend}"\nproject = "demo"\nwarn_days = 5\n')
    (root / "factory.toml").write_text("\n".join(lines), encoding="utf-8")
    (root / ".env.example").write_text("# names\nTOKEN=\n", encoding="utf-8")


@pytest.fixture
def fake_gcp(monkeypatch):
    client = FakeClient()
    monkeypatch.setattr("factory.secrets.gcp.make_client", lambda: client)
    return client


def test_cli_set_reads_stdin_and_never_prints_the_value(tmp_path, fake_gcp, monkeypatch, capsys):
    write_project(tmp_path)
    monkeypatch.setattr("sys.stdin", _Stdin("hunter2-secret\n"))
    assert main(["secrets", "set", "TOKEN", "--days", "3", "--root", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "set TOKEN version 1" in out
    assert "hunter2" not in out
    versions = fake_gcp.versions["projects/demo/secrets/TOKEN"]
    assert versions[0].data == b"hunter2-secret"


def test_cli_set_uses_a_hidden_prompt_on_a_terminal(tmp_path, fake_gcp, monkeypatch, capsys):
    write_project(tmp_path)
    monkeypatch.setattr("sys.stdin", _Stdin("", tty=True))
    monkeypatch.setattr("getpass.getpass", lambda prompt: "typed-value")
    assert main(["secrets", "set", "TOKEN", "--root", str(tmp_path)]) == 0
    assert fake_gcp.versions["projects/demo/secrets/TOKEN"][0].data == b"typed-value"


def test_cli_set_rejects_too_many_days(tmp_path, fake_gcp, monkeypatch, capsys):
    write_project(tmp_path)
    monkeypatch.setattr("sys.stdin", _Stdin("v"))
    assert main(["secrets", "set", "TOKEN", "--days", "366", "--root", str(tmp_path)]) == 2
    assert "from 1 to 365" in capsys.readouterr().err


def test_cli_list_and_check(tmp_path, fake_gcp, monkeypatch, capsys):
    write_project(tmp_path)
    root = ["--root", str(tmp_path)]
    assert main(["secrets", "check", *root]) == 1
    assert "TOKEN: missing from the store" in capsys.readouterr().out

    GcpStore(SecretsSpec(backend="gcp", project="demo"), client=fake_gcp).set(
        "TOKEN", SecretStr("v"), 3
    )
    assert main(["secrets", "list", *root]) == 0
    out = capsys.readouterr().out
    assert "TOKEN" in out and "days left" in out
    assert main(["secrets", "check", *root]) == 0
    assert "WARN TOKEN: expires in" in capsys.readouterr().out


def test_cli_env_backend_set_is_read_only(tmp_path, monkeypatch, capsys):
    write_project(tmp_path, backend="env")
    monkeypatch.setattr("sys.stdin", _Stdin("v"))
    assert main(["secrets", "set", "TOKEN", "--root", str(tmp_path)]) == 2
    assert "read-only" in capsys.readouterr().err


def test_bad_secrets_config_is_a_config_error(tmp_path):
    write_project(tmp_path)
    text = (tmp_path / "factory.toml").read_text(encoding="utf-8")
    (tmp_path / "factory.toml").write_text(text.replace('"gcp"', '"vault"'), encoding="utf-8")
    with pytest.raises(ConfigError, match="secrets.backend"):
        load_config(tmp_path)


class _Stdin:
    def __init__(self, text, tty=False):
        self.text, self.tty = text, tty

    def isatty(self):
        return self.tty

    def read(self):
        return self.text
