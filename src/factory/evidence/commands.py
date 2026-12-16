"""`factory runs`: list, show, verify, replay and record runs."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from factory import render
from factory.config import load_config
from factory.contracts import RunRecord
from factory.evidence.manifest import pr_body
from factory.evidence.practice import differences, record_task_run, replay
from factory.evidence.recorder import (
    RUNS_DIR,
    list_runs,
    load_record,
    load_statement,
    run_dir,
    verify_run,
)
from factory.evidence.workspace import WorkspaceError
from factory.tasks import find_task

EXIT_OK, EXIT_FAIL, EXIT_USAGE = 0, 1, 2


def _summary(record: RunRecord) -> str:
    worker = f"  {record.worker}" + (f" ({record.model})" if record.model else "")
    return (
        f"  {record.run_id}  {record.status.upper():7} {record.task_id or '-':6}"
        f" {len(record.rounds)} round(s){worker if record.worker else ''}"
    )


def show(record: RunRecord) -> str:
    lines = [_summary(record).strip()]
    if record.task_title:
        lines.append(f"task: {record.task_id} {record.task_title}")
    ended = f" to {record.ended_at:%H:%M:%S}" if record.ended_at else " (still running)"
    lines.append(f"time: {record.started_at:%Y-%m-%d %H:%M:%S}{ended} UTC")
    for r in record.rounds:
        lines.append(f"round {r.number}:")
        lines += ["  " + line for line in render.check_report(r.report).splitlines()]
        for c in r.criteria:
            lines.append(f"  {c.status.upper():8} {c.id}  {c.text}")
    if record.diff:
        lines.append(f"diff: {len(record.diff.files)} file(s), sha256 {record.diff.sha256}")
        lines += [f"  {f.change:8} {f.path}" for f in record.diff.files]
    blocked = sum(1 for e in record.egress if not e.allowed)
    lines.append(f"egress: {len(record.egress)} request(s), {blocked} blocked")
    return "\n".join(lines)


def cmd_list(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    records = list_runs(root)
    if not records:
        print(f"no runs under {root / RUNS_DIR}")
    for record in records:
        print(_summary(record))
    return EXIT_OK


def cmd_show(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    if args.pr_body:
        print(pr_body(load_statement(root, args.run_id)), end="")
    elif args.json:
        print(load_record(root, args.run_id).model_dump_json(indent=2))
    else:
        print(show(load_record(root, args.run_id)))
    return EXIT_OK


def cmd_verify(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    tree = Path(args.tree).resolve() if args.tree else None
    problems = verify_run(root, args.run_id, tree)
    for problem in problems:
        print(f"  FAIL  {problem}")
    if problems:
        return EXIT_FAIL
    subjects = len(load_statement(root, args.run_id).subject)
    print(f"verified {args.run_id}: run record and {subjects} subject(s) match (unsigned)")
    return EXIT_OK


def cmd_replay(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    try:
        record, replayed = replay(root, load_config(root), args.run_id)
    except WorkspaceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    print(render.check_report(replayed.report))
    changed = differences(record, replayed)
    for line in changed:
        print(f"  DIFFERS  {line}")
    print("replay differs from the record" if changed else "replay matches the record")
    return EXIT_FAIL if changed else EXIT_OK


def cmd_record(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    config = load_config(root)
    try:
        record = record_task_run(root, config, find_task(root, config, args.task_id), args.solution)
    except WorkspaceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    print(show(record))
    print(f"wrote {run_dir(root, record.run_id)}")
    return EXIT_OK if record.status == "pass" else EXIT_FAIL


def add_runs_parser(sub: argparse._SubParsersAction) -> None:
    runs = sub.add_parser("runs", help="list, show, verify and replay recorded runs")
    runs_sub = runs.add_subparsers(dest="runs_command", required=True, metavar="ACTION")

    def action(name: str, help_text: str, func) -> argparse.ArgumentParser:
        parser = runs_sub.add_parser(name, help=help_text)
        parser.add_argument("--root", default=".", help="project root (default: .)")
        parser.set_defaults(func=func)
        return parser

    action("list", f"list runs under {RUNS_DIR.as_posix()}, oldest first", cmd_list)
    shown = action("show", "show one run", cmd_show)
    shown.add_argument("run_id", metavar="RUN_ID")
    shown.add_argument("--json", action="store_true", help="print the run record")
    shown.add_argument("--pr-body", action="store_true", help="print a PR body from its evidence")
    verify = action("verify", "recompute digests and check the evidence matches", cmd_verify)
    verify.add_argument("run_id", metavar="RUN_ID")
    verify.add_argument("--tree", help="a working copy after the run, to hash changed files in")
    replayed = action("replay", "apply a task run's diff to a fresh copy and recheck", cmd_replay)
    replayed.add_argument("run_id", metavar="RUN_ID")
    recorded = action("record", "record a practice task run, no worker", cmd_record)
    recorded.add_argument("task_id", metavar="TASK_ID")
    recorded.add_argument("--solution", action="store_true", help="use the known-good fix")
