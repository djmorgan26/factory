"""Diffs of a working copy, made and applied with git so they replay byte for byte.

A staged copy is not a git repo, so `snapshot` records its starting state as a
git tree (no commit, so no identity is needed) and `diff_since` compares to it.
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
from pathlib import Path

from factory.contracts import ChangedFile

# Keep bytes exactly as they are on every OS.
_GIT = ["git", "-c", "core.autocrlf=false", "-c", "core.safecrlf=false"]
_HEADER = re.compile(r"^diff --git a/(.+?) b/(.+)$")


class WorkspaceError(Exception):
    """A git step on a working copy failed. The message says which one."""


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _git(work: Path, *args: str, stdin: bytes | None = None) -> bytes:
    # GIT_* variables (set inside hooks, for example) would point git at another repo.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    proc = subprocess.run([*_GIT, *args], cwd=work, env=env, input=stdin, capture_output=True)
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", "replace").strip()
        raise WorkspaceError(f"git {args[0]} failed in {work}: {err}")
    return proc.stdout


def snapshot(work: Path) -> str:
    """Record the current state of a working copy; returns a git tree id."""
    if not (work / ".git").exists():
        _git(work, "init", "--quiet")
    _git(work, "add", "--all", "--force", ".")
    return _git(work, "write-tree").decode().strip()


def diff_since(work: Path, tree: str) -> bytes:
    """Every change since `snapshot`, as a git diff that `apply_diff` can replay."""
    _git(work, "add", "--all", "--force", ".")
    return _git(work, "diff", "--cached", "--binary", "--no-color", "--no-ext-diff", tree)


def apply_diff(work: Path, diff: bytes) -> None:
    if diff.strip():
        snapshot(work)
        _git(work, "apply", "--whitespace=nowarn", "-", stdin=diff)


def _unquote(path: str) -> str:
    return path[1:-1] if len(path) > 1 and path[0] == path[-1] == '"' else path


def changed_files(diff: bytes, tree: Path | None = None) -> list[ChangedFile]:
    """The files a git diff touches; with `tree`, each file's digest after the change."""
    found: list[dict[str, str]] = []
    for line in diff.decode("utf-8", "surrogateescape").splitlines():
        header = _HEADER.match(line)
        if header:
            found.append({"path": _unquote(header.group(2)), "change": "modified"})
        elif not found:
            continue
        elif line.startswith("new file mode"):
            found[-1]["change"] = "added"
        elif line.startswith("deleted file mode"):
            found[-1]["change"] = "deleted"
        elif line.startswith("rename to "):
            found[-1].update(change="renamed", path=_unquote(line.removeprefix("rename to ")))
        elif line.startswith("+++ b/"):
            found[-1]["path"] = _unquote(line.removeprefix("+++ b/"))

    files = []
    for entry in found:
        path, digest = entry["path"], None
        if entry["change"] != "deleted" and tree is not None and (tree / path).is_file():
            digest = sha256((tree / path).read_bytes())
        files.append(ChangedFile(path=path, change=entry["change"], sha256=digest))
    return files
