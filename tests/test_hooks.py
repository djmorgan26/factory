"""The agent hooks in .apm/hooks: block what breaks the rules, allow normal work."""

import json
import subprocess
import sys

import pytest
from conftest import REPO

GUARD = REPO / ".apm" / "hooks" / "scripts" / "guard_commands.py"
SESSION = REPO / ".apm" / "hooks" / "scripts" / "session_context.py"
ARGS = ["--protect", "main", "--break-glass", "infra/gcp/bootstrap"]
EM = "\u2014"


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    """A git repo on a feature branch, with a break-glass stack and an ordinary one."""
    root = tmp_path_factory.mktemp("repo")
    subprocess.run(["git", "init", "-q", "-b", "feat/x", str(root)], check=True)
    (root / "infra" / "gcp" / "bootstrap").mkdir(parents=True)
    (root / "infra" / "gcp" / "app").mkdir(parents=True)
    (root / "body.md").write_text(f"Summary {EM} with a dash\n", encoding="utf-8")
    return root


def run(payload: dict) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(GUARD), *ARGS],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=30,
    )


def decide(command: str, cwd) -> str:
    """Run the guard with a Claude Code payload and name its decision."""
    proc = run({"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": str(cwd),
                "tool_input": {"command": command}})  # fmt: skip
    if proc.returncode == 2:
        assert proc.stderr.strip(), "a deny must say why"
        return "deny"
    assert proc.returncode == 0, proc.stderr
    if not proc.stdout.strip():
        return "allow"
    return json.loads(proc.stdout)["hookSpecificOutput"]["permissionDecision"]


@pytest.mark.parametrize(
    "command",
    [
        "git push origin main",
        "git push --force origin main",
        "git push origin HEAD:main",
        "git push origin +feat/x:refs/heads/main",
        "git push origin :main",
        "git push --all origin",
        "cd /tmp && git push -f origin main",
        "git -C . push origin main 2>&1 | tail -1",
        "bash -c 'git push origin main'",
        "gh pr review 12 --approve",
        "gh pr review 12 -a -b ok --repo o/r",
        "gh api repos/o/r/pulls/3/reviews -f event=APPROVE",
        "terraform apply",
        "kubectl apply -f shop.yaml",
        "kubectl -n shop delete pod shop-1",
        "helm install shop ./chart",
        "helm upgrade shop ./chart",
        "terraform -chdir=infra/gcp/app apply tfplan",
        "cd infra/gcp/app && terraform destroy",
        "tofu state rm google_storage_bucket.x",
        f'git commit -m "fix {EM} thing"',
        "gh pr create --title t --body-file body.md",
        f'gh issue comment 4 --body "note {EM} here"',
    ],
)
def test_denies(repo, command):
    assert decide(command, repo) == "deny"


@pytest.mark.parametrize(
    "command",
    [
        "cd infra/gcp/bootstrap && terraform apply tfplan",
        "terraform -chdir=infra/gcp/bootstrap import google_project.p p",
        "k6 run -e TARGET_URL=https://shop.example.com load.js",
        "nuclei -u http://10.0.0.7:8080",
        "sqlmap -u 'https://user@shop.example.com/?id=1'",
        "schemathesis run https://localhost.example.com/openapi.json",
    ],
)
def test_asks(repo, command):
    assert decide(command, repo) == "ask"


@pytest.mark.parametrize(
    "command",
    [
        "git push",
        "git push -u origin HEAD",
        "git push --force-with-lease origin feat/x",
        "git push origin feature-main",
        "git push origin --tags",
        "git status && git log --oneline -3",
        "echo 'git push origin main'",
        "gh pr view 12 --json state",
        "gh pr review 12 --comment -b looks-fine",
        "gh api repos/o/r/actions/runs/1/pending_deployments",
        "gh api -X POST repos/o/r/actions/runs/1/pending_deployments -f state=approved",
        "gh pr merge 12 --squash",
        "gh pr create --title 'feat(x): y' --body 'plain - text'",
        "terraform plan -out=tfplan",
        "terraform -chdir=infra/gcp/app init -backend-config=bucket=b",
        "git commit -m 'feat: add x'",
        "uv run factory check",
        "kubectl get pods -A",
        "kubectl -n shop logs deploy/shop",
        "kubectl --context k3d-local apply -f shop.yaml",
        "kubectl create --dry-run=client -o yaml -f shop.yaml",
        "helm template shop ./chart",
        "helm upgrade shop ./chart --kube-context=k3d-local",
        "docker exec factory-k3s-shop kubectl delete pod shop-1",
        "k6 run -e TARGET_URL=http://localhost:8000 load.js",
        "schemathesis run http://127.0.0.1:8000/openapi.json",
        "cat <<'EOF' > notes.txt\nit's fine\nEOF",
    ],
)
def test_allows(repo, command):
    assert decide(command, repo) == "allow"


def test_push_from_main_without_refspec(tmp_path):
    subprocess.run(["git", "init", "-q", "-b", "main", str(tmp_path)], check=True)
    assert decide("git push", tmp_path) == "deny"


def test_copilot_payload_gets_copilot_json(repo):
    payload = {"toolName": "bash", "cwd": str(repo),
               "toolArgs": json.dumps({"command": "git push origin main"})}  # fmt: skip
    proc = run(payload)
    assert proc.returncode == 0
    assert json.loads(proc.stdout)["permissionDecision"] == "deny"


@pytest.mark.parametrize("stdin", ["", "not json", "[]", '{"tool_input": 3}'])
def test_bad_input_allows(stdin):
    proc = subprocess.run(
        [sys.executable, str(GUARD), *ARGS], input=stdin, capture_output=True, text=True
    )
    assert (proc.returncode, proc.stdout) == (0, "")


@pytest.mark.integration
def test_session_context_lists_clis():
    proc = subprocess.run(
        [sys.executable, str(SESSION)],
        input=json.dumps({"hook_event_name": "SessionStart", "cwd": str(REPO)}),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0
    assert "factory doctor" in proc.stdout and "git" in proc.stdout
