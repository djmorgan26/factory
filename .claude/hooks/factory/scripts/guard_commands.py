"""PreToolUse hook: stop shell commands that break this repo's rules.

Denies pushes to protected branches, approving pull request reviews,
Terraform changes outside a break-glass stack, Kubernetes changes that do not name
their cluster, and em or en dashes in commit or GitHub text. Asks before changing a
break-glass stack, or aiming a load or attack tool at another machine. Reads Claude Code,
Codex and Copilot payloads. It guards against mistakes, not attacks
(server-side rules are the boundary), so anything it cannot parse is allowed.
Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

SEPARATORS = {"&&", "||", ";", "|", "&", "(", ")", ";;", "|&"}
WRAPPERS = {"env", "command", "time", "nohup", "exec", "sudo"}
SHELLS = {"bash", "sh", "zsh", "pwsh", "powershell"}
DASHES = re.compile("[\u2013\u2014]")
TF_MUTATING = {"apply", "destroy", "import", "taint", "untaint", "force-unlock"}
TF_STATE_MUTATING = {"rm", "mv", "push", "replace-provider"}
GH_API_VALUE_OPTS = {"-X", "--method", "-H", "--header", "-q", "--jq", "-t", "--template"}
GH_API_VALUE_OPTS |= {"--hostname", "--cache", "-p", "--preview", "-f", "-F", "--input"}
GH_API_VALUE_OPTS |= {"--field", "--raw-field"}
KUBE_READS = {"get", "describe", "logs", "explain", "version", "config", "top", "diff", "wait"}
KUBE_READS |= {"api-resources", "api-versions", "cluster-info", "auth", "completion", "events"}
KUBE_READS |= {"template", "lint", "show", "list", "ls", "status", "history", "search", "repo"}
KUBE_READS |= {"kustomize", "help", "env", "pull", "package", "dependency"}
KUBE_TARGETS = ("--context", "--kube-context", "--kubeconfig")
TRAFFIC_TOOLS = {"k6", "locust", "wrk", "hey", "ab", "vegeta", "nuclei", "nikto", "sqlmap"}
TRAFFIC_TOOLS |= {"nmap", "ffuf", "schemathesis", "st", "zap-api-scan.py", "zap-full-scan.py"}
LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]", "0.0.0.0", "host.docker.internal"}
GH_TEXT_COMMANDS = {"create", "edit", "comment", "review", "merge"}

Decision = tuple[str, str]  # ("deny" or "ask", reason)
APPROVE_DENIED = (
    "deny",
    "An approval from this account reads as the owner's review. Comment instead.",
)


class Guard:
    def __init__(self, protected: set[str], break_glass: set[str]):
        self.protected = protected
        self.break_glass = {p.strip("/") for p in break_glass}

    def check(self, command: str, cwd: str) -> Decision | None:
        """Return the strictest decision for any segment of a shell command."""
        found: Decision | None = None
        for words in segments(command):
            words = strip_prefix(words)
            if not words:
                continue
            prog = Path(words[0]).name.lower().removesuffix(".exe")
            args = words[1:]
            if prog == "cd":
                cwd = os.path.join(cwd, os.path.expanduser(args[0])) if args else cwd
                continue
            decision = None
            if prog in SHELLS and "-c" in args[:-1]:
                decision = self.check(args[args.index("-c") + 1], cwd)
            elif prog == "git":
                decision = self.git(args, cwd)
            elif prog == "gh":
                decision = self.gh(args, cwd)
            elif prog in ("terraform", "tofu"):
                decision = self.terraform(args, cwd)
            elif prog in ("kubectl", "helm"):
                decision = kubernetes(prog, args)
            elif prog in TRAFFIC_TOOLS:
                decision = traffic(prog, args)
            if decision and (found is None or decision[0] == "deny"):
                found = decision
            if found and found[0] == "deny":
                return found
        return found

    def git(self, args: list[str], cwd: str) -> Decision | None:
        i = 0
        while i < len(args) and args[i].startswith("-"):
            if args[i] == "-C" and i + 1 < len(args):
                cwd = os.path.join(cwd, args[i + 1])
            i += 2 if args[i] in ("-C", "-c", "--git-dir", "--work-tree", "--namespace") else 1
        sub, rest = (args[i], args[i + 1 :]) if i < len(args) else ("", [])
        if sub in ("commit", "tag"):
            return dash_check(rest, cwd)
        if sub != "push":
            return None
        positional, skip, only_tags = [], False, False
        for arg in rest:
            if skip:
                skip = False
            elif arg in ("--all", "--mirror", "--branches"):
                return deny_push("every branch")
            elif arg == "--tags":
                only_tags = True
            elif arg in ("-o", "--push-option", "--repo", "--receive-pack", "--exec"):
                skip = True
            elif not arg.startswith("-"):
                positional.append(arg)
        refspecs = positional[1:]
        targets = [] if only_tags and not refspecs else [current_branch(cwd)]
        if refspecs:
            targets = []
            for spec in refspecs:
                src, _, dst = spec.lstrip("+").rpartition(":")
                dst = dst or src
                targets.append(current_branch(cwd) if dst in ("HEAD", "@") else dst)
        for target in targets:
            if target and target.removeprefix("refs/heads/") in self.protected:
                return deny_push(target.removeprefix("refs/heads/"))
        return None

    def gh(self, args: list[str], cwd: str) -> Decision | None:
        words, skip = [], False
        for arg in args:  # drop --repo/-R and its value so subcommands line up
            if skip:
                skip = False
            elif arg in ("-R", "--repo"):
                skip = True
            elif not arg.startswith(("--repo=", "-R=")):
                words.append(arg)
        group, sub = (words + ["", ""])[:2]
        if group == "pr" and sub == "review" and ({"-a", "--approve"} & set(words)):
            return APPROVE_DENIED
        if group in ("pr", "issue", "release") and sub in GH_TEXT_COMMANDS:
            return dash_check(words[2:], cwd)
        if group == "api":
            return gh_api(words[1:])
        return None

    def terraform(self, args: list[str], cwd: str) -> Decision | None:
        i = 0
        while i < len(args) and args[i].startswith("-"):
            if args[i].startswith("-chdir="):
                cwd = os.path.join(cwd, args[i].split("=", 1)[1])
            i += 1
        sub, rest = (args[i], args[i + 1 :]) if i < len(args) else ("", [])
        state_change = sub == "state" and bool(rest) and rest[0] in TF_STATE_MUTATING
        if sub not in TF_MUTATING and not state_change:
            return None
        stack = repo_relative(cwd)
        if stack in self.break_glass:
            return ("ask", f"{stack} is break-glass: the owner applies it locally. Confirm.")
        return (
            "deny",
            "Terraform changes are applied by GitHub Actions once the production "
            "environment is approved. Open a pull request; CI plans it. "
            f"Only {', '.join(sorted(self.break_glass)) or 'no stack'} is applied locally.",
        )


def kubernetes(prog: str, args: list[str]) -> Decision | None:
    """Changes must name their cluster: the current context may be a real one."""
    if any(a.split("=", 1)[0] in KUBE_TARGETS for a in args) or "--dry-run=client" in args:
        return None
    takes_value = {"-n", "--namespace", "-s", "--server", "--user", "--cluster"}
    skip, sub = False, ""
    for arg in args:
        if skip:
            skip = False
        elif arg in takes_value:
            skip = True
        elif not arg.startswith("-"):
            sub = arg
            break
    if not sub or sub in KUBE_READS:
        return None
    flag = "--context" if prog == "kubectl" else "--kube-context"
    return (
        "deny",
        f"{prog} {sub} would change whatever cluster is current. Name it with {flag}, or use "
        "a throwaway local cluster (`factory readiness run --keep`).",
    )


def traffic(prog: str, args: list[str]) -> Decision | None:
    """Load and attack tools aimed at another machine need a person's say-so."""
    for url in re.findall(r"https?://[^\s'\"]+", " ".join(args)):
        host = re.sub(r"^https?://(?:[^@/]*@)?(\[[^\]]*\]|[^:/?#]*).*", r"\1", url).lower()
        if host not in LOCAL_HOSTS:
            return ("ask", f"{prog} would send traffic to {host}. Is that system in scope?")
    return None


def gh_api(args: list[str]) -> Decision | None:
    path, method, fields, skip_next = "", "", [], None
    for arg in args:
        if skip_next:
            if skip_next in ("-X", "--method"):
                method = arg.upper()
            elif skip_next in ("-f", "-F", "--field", "--raw-field", "--input"):
                fields.append(arg)
            skip_next = None
        elif arg in GH_API_VALUE_OPTS:
            skip_next = arg
        elif arg.startswith("--method="):
            method = arg.split("=", 1)[1].upper()
        elif not arg.startswith("-") and not path:
            path = arg
    method = method or ("POST" if fields else "GET")
    review = re.search(r"pulls/\d+/reviews", path) and method != "GET"
    graphql = path == "graphql" and re.search(r"event:\s*APPROVE", " ".join(args))
    return APPROVE_DENIED if (review and "event=APPROVE" in fields) or graphql else None


def dash_check(args: list[str], cwd: str) -> Decision | None:
    texts = list(args)
    for flag in ("-F", "--file", "--body-file"):
        if flag in args[:-1]:
            path = Path(cwd, args[args.index(flag) + 1])
            if path.is_file():
                texts.append(path.read_text(encoding="utf-8", errors="replace"))
    if any(DASHES.search(t) for t in texts):
        return ("deny", "Em or en dash in the text. Use a hyphen, comma, colon or period.")
    return None


def deny_push(target: str) -> Decision:
    return ("deny", f"Pushing to {target} is blocked. Push a branch and open a pull request.")


def segments(command: str) -> list[list[str]]:
    """Split a shell command into simple commands, dropping redirections."""
    lexer = shlex.shlex(command.replace("\n", ";"), posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    out, current, drop_next = [], [], False
    for token in lexer:
        if token in SEPARATORS:
            out.append(current)
            current = []
        elif set(token) <= set("<>&|"):
            drop_next = True
        elif drop_next:
            drop_next = False
        else:
            current.append(token)
    out.append(current)
    return [words for words in out if words]


def strip_prefix(words: list[str]) -> list[str]:
    """Drop leading VAR=value assignments and wrappers like env or sudo."""
    while words and (re.match(r"^\w+=", words[0]) or words[0] in WRAPPERS):
        words = words[1:]
    return words


def git_out(cwd: str, *args: str) -> str:
    path = Path(cwd)
    while not path.is_dir() and path != path.parent:
        path = path.parent
    proc = subprocess.run(
        ["git", "-C", str(path), *args], capture_output=True, text=True, timeout=5
    )
    return proc.stdout.strip() if proc.returncode == 0 else ""


def current_branch(cwd: str) -> str:
    return git_out(cwd, "symbolic-ref", "--short", "HEAD")


def repo_relative(cwd: str) -> str:
    root = git_out(cwd, "rev-parse", "--show-toplevel")
    target = Path(cwd).resolve()
    try:
        return target.relative_to(Path(root).resolve()).as_posix() if root else ""
    except ValueError:
        return ""


def read_payload(data: dict) -> tuple[str, str, bool]:
    """Return (command, cwd, is_copilot) from any supported payload shape."""
    copilot = "toolName" in data or "toolArgs" in data
    tool_input = data.get("toolArgs") if copilot else data.get("tool_input")
    if isinstance(tool_input, str):
        try:
            tool_input = json.loads(tool_input)
        except json.JSONDecodeError:
            tool_input = {"command": tool_input}
    command = tool_input.get("command", "") if isinstance(tool_input, dict) else ""
    return command, data.get("cwd") or os.getcwd(), copilot


def respond(decision: Decision, copilot: bool) -> int:
    kind, reason = decision
    if copilot:
        print(json.dumps({"permissionDecision": kind, "permissionDecisionReason": reason}))
        return 0
    if kind == "deny":  # exit 2 blocks in Claude Code and Codex; stderr is the reason
        print(reason, file=sys.stderr)
        return 2
    output = {"hookEventName": "PreToolUse", "permissionDecision": kind}
    print(json.dumps({"hookSpecificOutput": output | {"permissionDecisionReason": reason}}))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--protect", action="append", default=[], help="branch nobody pushes to")
    parser.add_argument("--break-glass", action="append", default=[], help="stack applied locally")
    opts = parser.parse_args(argv)
    try:
        command, cwd, copilot = read_payload(json.load(sys.stdin))
        decision = Guard(set(opts.protect), set(opts.break_glass)).check(command, cwd)
    except Exception:  # never break normal work because the guard failed
        return 0
    return respond(decision, copilot) if decision else 0


if __name__ == "__main__":
    sys.exit(main())
