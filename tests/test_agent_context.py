"""Mechanical guards for agent context: the budgets and rules in docs/context.md."""

import re
import subprocess

import pytest
from conftest import REPO

AGENTS_MD_MAX_LINES = 60
SKILL_MAX_LINES = 500
SKILL_NAME = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
DASHES = re.compile("[\u2013\u2014]")
MD_LINK = re.compile(r"\]\(([^)\s]+)\)")
SKILLS = sorted((REPO / ".apm" / "skills").glob("*/SKILL.md"))


def repo_files() -> list[str]:
    """Tracked files plus new ones that are not ignored."""
    out = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [line for line in out.splitlines() if (REPO / line).is_file()]


def frontmatter(text: str) -> dict[str, str]:
    lines = text.splitlines()
    assert lines and lines[0] == "---", "SKILL.md must start with --- frontmatter"
    end = lines.index("---", 1)
    pairs = (line.split(":", 1) for line in lines[1:end] if ":" in line)
    return {key.strip(): value.strip() for key, value in pairs}


def test_agents_md_within_budget():
    lines = (REPO / "AGENTS.md").read_text(encoding="utf-8").splitlines()
    assert len(lines) <= AGENTS_MD_MAX_LINES


@pytest.mark.parametrize("name", ["CLAUDE.md", "CLAUDE.local.md"])
def test_no_claude_md(name):
    # Either file makes Claude Code read it instead of AGENTS.md.
    assert not (REPO / name).exists(), f"{name} hides AGENTS.md from Claude Code"


def test_skills_exist():
    assert SKILLS, "expected skills under .apm/skills/"


@pytest.mark.parametrize("path", SKILLS, ids=lambda p: p.parent.name)
def test_skill_follows_spec(path):
    text = path.read_text(encoding="utf-8")
    meta = frontmatter(text)
    name, description = meta.get("name", ""), meta.get("description", "")
    assert SKILL_NAME.match(name) and len(name) <= 64, f"bad skill name {name!r}"
    assert name == path.parent.name, "skill name must match its folder"
    assert 1 <= len(description) <= 1024
    assert "Use when" in description, "description should say when to use the skill"
    assert len(text.splitlines()) < SKILL_MAX_LINES


def test_no_em_or_en_dashes():
    offenders = []
    for rel in repo_files():
        try:
            text = (REPO / rel).read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for number, line in enumerate(text.splitlines(), 1):
            if DASHES.search(line):
                offenders.append(f"{rel}:{number}")
    assert not offenders, "em or en dash found: " + ", ".join(offenders)


def test_relative_markdown_links_resolve():
    broken = []
    for rel in repo_files():
        if not rel.endswith(".md"):
            continue
        path = REPO / rel
        for target in MD_LINK.findall(path.read_text(encoding="utf-8")):
            if re.match(r"^[a-z]+:", target) or target.startswith("#"):
                continue
            if not (path.parent / target.split("#", 1)[0]).exists():
                broken.append(f"{rel} -> {target}")
    assert not broken, "broken links: " + ", ".join(broken)


@pytest.mark.parametrize(
    "path",
    [
        ".env",
        ".env.local",
        "infra/gcp/bootstrap/terraform.tfvars",
        "infra/gcp/bootstrap/terraform.tfstate",
        "infra/gcp/bootstrap/.terraform/providers.json",
        "infra/gcp/bootstrap/tfplan",
        "infra/gcp/bootstrap/backend_override.tf",
        "keys/service-account.json",
        "certs/server.pem",
        "apm_modules/pkg/SKILL.md",
        ".claude/worktrees/agent-x/README.md",
        ".factory/runs/20261216T000000000000Z-abc123/run.json",
        "examples/practice-app/.factory/runs/20261216T000000000000Z-abc123/diff.patch",
    ],
)
def test_sensitive_and_generated_files_are_ignored(path):
    ignored = subprocess.run(["git", "check-ignore", "-q", path], cwd=REPO).returncode == 0
    assert ignored, f"{path} must be gitignored"


@pytest.mark.parametrize(
    "path", [".env.example", "infra/gcp/bootstrap/github.auto.tfvars", ".terraform.lock.hcl"]
)
def test_shared_config_is_not_ignored(path):
    ignored = subprocess.run(["git", "check-ignore", "-q", path], cwd=REPO).returncode == 0
    assert not ignored, f"{path} must be committable"


def test_scripts_are_python():
    # Scripts must run on macOS, Linux and Windows, so none are shell-only.
    shell = (".sh", ".bash", ".ps1", ".bat", ".cmd")
    offenders = [rel for rel in repo_files() if rel.endswith(shell)]
    assert not offenders, "write these in Python: " + ", ".join(offenders)


GENERATED_DIRS = (
    ".agents/skills/",
    ".claude/skills/",
    ".claude/rules/",
    ".claude/hooks/",
    ".codex/hooks/",
    ".github/hooks/",
    ".github/instructions/",
)


def test_agent_setup_comes_from_apm():
    # A file here that APM did not deploy was written by hand and has no source in .apm/.
    lock = (REPO / "apm.lock.yaml").read_text(encoding="utf-8").splitlines()
    start = lock.index("local_deployed_files:") + 1
    deployed = set()
    for line in lock[start:]:
        if not line.startswith("- "):
            break
        deployed.add(line[2:].strip())
    stray = [r for r in repo_files() if r.startswith(GENERATED_DIRS) and r not in deployed]
    assert not stray, "not deployed by APM (author it in .apm/): " + ", ".join(stray)
