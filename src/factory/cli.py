"""The `factory` command line."""

from __future__ import annotations

import argparse
import getpass
import json
import logging
import sys
from datetime import UTC, datetime
from pathlib import Path

from pydantic import SecretStr

from factory import __version__, evals, init, render, stack
from factory.checks import run_checks
from factory.checks.sabotage import check_tests
from factory.config import ConfigError, load_config, probe_catalog
from factory.contracts import CONTRACTS
from factory.doctor import run_doctor
from factory.evidence.commands import add_runs_parser
from factory.evidence.recorder import run_dir
from factory.loop import run_loop
from factory.readiness import (
    ClusterError,
    evidence,
    image_size,
    images,
    prune_clusters,
    run_readiness,
)
from factory.readiness.runner import READINESS_DIR
from factory.review import create_reviewer
from factory.sandbox import SandboxError, open_sandbox, prune
from factory.secrets import SecretError, open_store, policy, redact, required_names
from factory.secrets.base import check_name
from factory.secrets.redaction import RedactFilter
from factory.tasks import expectation, find_task, load_task_file, load_tasks, verify
from factory.workers import WorkerError, adapter_names, create_worker

EXIT_OK, EXIT_FAIL, EXIT_USAGE = 0, 1, 2
CONTRACTS_DIR = Path(__file__).resolve().parents[2] / "contracts"


def _print_json(data: object) -> None:
    print(json.dumps(data, indent=2, default=str))


def cmd_check(args: argparse.Namespace) -> int:
    root = Path(args.path).resolve()
    config = load_config(root)
    if args.sabotage:
        report = check_tests(root, config, base=args.base)
    else:
        report = run_checks(root, config, only=args.only)
    if args.json:
        print(report.model_dump_json(indent=2))
    else:
        print(render.check_report(report, verbose=args.verbose))
    return EXIT_OK if report.status == "pass" else EXIT_FAIL


def cmd_task_list(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    bundles = load_tasks(root, load_config(root))
    if args.json:
        _print_json([b.task.model_dump() for b in bundles])
        return EXIT_OK
    for b in bundles:
        t = b.task
        print(f"  {t.id}  {t.kind:8} {t.difficulty:7} {t.title}  ({len(t.criteria)} criteria)")
    return EXIT_OK


def cmd_task_verify(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    config = load_config(root)

    if args.all:
        # A well-formed task fails as shipped (only in its hidden tests) and passes with its fix.
        problems = 0
        for bundle in load_tasks(root, config):
            for with_solution in (False, True):
                report = verify(root, config, bundle, with_solution)
                problem = expectation(config, report, with_solution)
                label = "with fix" if with_solution else "as shipped"
                failed = [r.name for r in report.results if r.status != "pass"]
                got = f"fails in {', '.join(failed)}" if failed else "passes"
                print(f"  {bundle.task.id}  {label:10}  {got:22} {problem or 'ok'}")
                if problem:
                    problems += 1
                    print(render.check_report(report))
        print("all tasks are well formed" if not problems else f"{problems} problem(s) found")
        return EXIT_OK if not problems else EXIT_FAIL

    if not args.ids:
        print("give one or more task ids, or --all", file=sys.stderr)
        return EXIT_USAGE
    status = EXIT_OK
    for task_id in args.ids:
        report = verify(root, config, find_task(root, config, task_id), args.solution)
        print(report.model_dump_json(indent=2) if args.json else render.check_report(report))
        if report.status != "pass":
            status = EXIT_FAIL
    return status


def cmd_work(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    config = load_config(root)
    file = Path(args.task)
    task = load_task_file(file) if file.is_file() else find_task(root, config, args.task).task
    update = {"adapter": args.worker} if args.worker else {}
    worker = create_worker(config.workers.model_copy(update=update))
    outcome = run_loop(root, config, task, worker, reviewer=create_reviewer(config.review))
    record = outcome.record
    if args.json:
        print(record.model_dump_json(indent=2))
    else:
        for r in record.rounds:
            print(f"round {r.number}: {'holds' if not r.findings else 'not yet'}")
            for finding in r.findings:
                print("  " + finding.replace("\n", "\n  "))
        print(f"{task.title}: {record.status} ({record.stop_reason})")
        print(f"diff and evidence: {run_dir(root, record.run_id)}")
    return EXIT_OK if outcome.passed else EXIT_FAIL


def cmd_eval(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    config = load_config(root)
    bundles = load_tasks(root, config)
    if args.tasks:
        bundles = [find_task(root, config, task_id) for task_id in args.tasks]
    workers = args.workers or [config.workers.adapter or ""]
    if not all(workers):
        raise WorkerError(f"name the workers to compare: {', '.join(adapter_names())}")
    report = evals.run_eval(
        root, config, bundles, workers, repeat=args.repeat, scripted=args.scripted
    )
    before = evals.load_eval(Path(args.against)) if args.against else evals.previous(root, report)
    print(report.model_dump_json(indent=2) if args.json else evals.render(report, before))
    passed = all(a.status == "pass" for a in report.attempts)
    return EXIT_OK if passed or not args.scripted else EXIT_FAIL


def cmd_readiness_run(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    report, folder = run_readiness(
        root,
        load_config(root),
        only=args.only,
        keep=args.keep,
        sabotage=args.sabotage,
        against=args.against,
    )
    if args.json:
        print(report.model_dump_json(indent=2))
    else:
        print(render.check_report(report, verbose=args.verbose))
        print(f"report: {folder / 'report.html'}")
    return EXIT_OK if report.status == "pass" else EXIT_FAIL


def cmd_readiness_list(args: argparse.Namespace) -> int:
    print(render.readiness_catalog(probe_catalog()))
    return EXIT_OK


def cmd_readiness_images(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    found = images(root, load_config(root))
    width = max(map(len, found))
    for image, used_by in found.items():
        size = image_size(image)
        shown = f"{size / 1e6:,.0f} MB" if size else "not here"
        print(f"  {image:<{width}}  {shown:>9}  {used_by}")
    return EXIT_OK


def cmd_init(args: argparse.Namespace) -> int:
    path, found = init.write(Path(args.path), args.image, args.port, args.openapi)
    print(f"found: {', '.join(found.notes) or 'nothing it knows'}")
    print(f"wrote {path}")
    steps = ["factory check"] if found.checks else ["add your test command to [[checks]]"]
    steps += ["factory readiness run (needs Docker)"] if found.port else []
    print("\n".join(f"next: {step}" for step in steps))
    return EXIT_OK


def _evidence_folder(args: argparse.Namespace) -> Path:
    if args.folder:
        return Path(args.folder).resolve()
    return evidence.newest(Path(args.root).resolve(), READINESS_DIR)


def cmd_readiness_sign(args: argparse.Namespace) -> int:
    config = load_config(Path(args.root).resolve())
    print(f"signed: {evidence.sign(config, _evidence_folder(args))}")
    return EXIT_OK


def cmd_readiness_verify(args: argparse.Namespace) -> int:
    config = load_config(Path(args.root).resolve())
    folder = _evidence_folder(args)
    problems = evidence.verify(config, folder, args.repository, args.identity, args.issuer)
    if problems:
        print("\n".join(f"  FAIL  {problem}" for problem in problems))
        return EXIT_FAIL
    print("\n".join(evidence.summary(folder)))
    signer = args.repository or args.identity
    print(f"nothing was changed, signed by {signer}" if signer else "nothing was changed")
    if not signer:
        print("who made it was not checked: name the signer with --repository or --identity")
    return EXIT_OK


def cmd_readiness_prune(args: argparse.Namespace) -> int:
    print(f"removed {prune_clusters()} local clusters")
    return EXIT_OK


def cmd_sandbox_run(args: argparse.Namespace) -> int:
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        print("give a command after --, for example: factory sandbox run -- ls", file=sys.stderr)
        return EXIT_USAGE
    root = Path(args.root).resolve()
    config = load_config(root)
    spec = config.sandbox.model_copy(
        update={"allow_hosts": [*config.sandbox.allow_hosts, *args.allow]}
    )
    # Hidden tests and known-good fixes never enter a sandbox.
    exclude = [f"/{config.tasks.dir}"] if config.tasks else []
    with open_sandbox(root, spec, exclude) as sandbox:
        result = sandbox.exec(command, timeout_s=args.timeout)
        print(result.output, end="")
        if args.diff:
            print(sandbox.diff(), end="")
    status = "timed out" if result.timed_out else f"exit {result.exit_code}"
    print(f"[sandbox] {status} in {result.duration_s:.1f}s", file=sys.stderr)
    return EXIT_OK if result.ok else EXIT_FAIL


def cmd_sandbox_prune(args: argparse.Namespace) -> int:
    print(f"removed {prune()} sandbox object(s)")
    return EXIT_OK


def _read_value(name: str) -> SecretStr:
    """A value from a hidden prompt, or from stdin when it is piped. Never an argument."""
    if sys.stdin.isatty():
        value = getpass.getpass(f"value for {name} (hidden): ")
    else:
        value = sys.stdin.read().rstrip("\r\n")
    if not value:
        raise SecretError("no value given")
    return SecretStr(value)


def _when(moment: datetime | None) -> str:
    return moment.strftime("%Y-%m-%d") if moment else "never"


def cmd_secrets_set(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    spec = load_config(root).secrets
    store = open_store(root, spec)
    # Fail on a bad name or days before anyone types a value.
    days = policy.validate_days(args.days or spec.default_days, spec)
    info = store.set(check_name(args.name), _read_value(args.name), days)
    print(f"set {info.name} version {info.version}, expires {_when(info.expires)}")
    return EXIT_OK


def cmd_secrets_list(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    infos = open_store(root, load_config(root).secrets).list()
    now = datetime.now(UTC)
    if args.json:
        _print_json([{**i.__dict__, "days_left": policy.days_left(i, now)} for i in infos])
        return EXIT_OK
    if not infos:
        print("no secrets")
    width = max((len(i.name) for i in infos), default=0)
    for i in infos:
        left = policy.days_left(i, now)
        left_text = "" if left is None else f"{left} days left"
        print(f"  {i.name:<{width}}  expires {_when(i.expires):10}  {left_text}".rstrip())
    return EXIT_OK


def cmd_secrets_check(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    spec = load_config(root).secrets
    store = open_store(root, spec)
    infos = store.list()
    findings = policy.check(
        infos, datetime.now(UTC), spec, required_names(root, spec), store.tracks_expiry
    )
    for f in findings:
        print(f"  {f.level.upper():4} {f.name}: {f.problem}")
    failed = sum(f.level == "fail" for f in findings)
    if failed:
        print(f"{failed} problem(s) found")
        return EXIT_FAIL
    print(f"{len(infos)} secret(s) meet the policy ({spec.backend} backend)")
    return EXIT_OK


def cmd_doctor(args: argparse.Namespace) -> int:
    findings = run_doctor()
    if args.json:
        _print_json([f.__dict__ for f in findings])
    else:
        print(render.doctor(findings))
    return EXIT_FAIL if any(f.status == "fail" for f in findings) else EXIT_OK


def cmd_contracts_export(args: argparse.Namespace) -> int:
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stale = []
    for name, model in CONTRACTS.items():
        path = out / f"{name}.schema.json"
        text = json.dumps(model.model_json_schema(), indent=2) + "\n"
        if args.check:
            if not path.is_file() or path.read_text(encoding="utf-8") != text:
                stale.append(path.name)
        else:
            path.write_text(text, encoding="utf-8")
            print(f"wrote {path}")
    if stale:
        print(f"out of date: {', '.join(stale)}; run `factory contracts export`", file=sys.stderr)
        return EXIT_FAIL
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="factory", description=__doc__)
    parser.add_argument("--version", action="version", version=f"factory {__version__}")
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    check = sub.add_parser("check", help="run a project's checks from its factory.toml")
    check.add_argument("path", nargs="?", default=".", help="project root (default: .)")
    check.add_argument("--only", nargs="+", metavar="NAME", help="run only these checks")
    check.add_argument(
        "--sabotage",
        action="store_true",
        help="break the lines you changed, in a sandbox, and see whether your tests notice",
    )
    check.add_argument("--base", metavar="REF", help="with --sabotage: changed since this branch")
    check.add_argument("--json", action="store_true", help="print the check report as JSON")
    check.add_argument("-v", "--verbose", action="store_true", help="include full output")
    check.set_defaults(func=cmd_check)

    task = sub.add_parser("task", help="list and verify practice tasks")
    task_sub = task.add_subparsers(dest="task_command", required=True, metavar="ACTION")
    listing = task_sub.add_parser("list", help="list a project's tasks")
    listing.add_argument("--root", default=".", help="project root (default: .)")
    listing.add_argument("--json", action="store_true")
    listing.set_defaults(func=cmd_task_list)
    ver = task_sub.add_parser("verify", help="run checks on a task with its hidden tests")
    ver.add_argument("ids", nargs="*", metavar="ID", help="task ids, for example T01")
    ver.add_argument("--root", default=".", help="project root (default: .)")
    ver.add_argument("--solution", action="store_true", help="apply the known-good fix first")
    ver.add_argument(
        "--all",
        action="store_true",
        help="check every task fails as shipped and passes with its fix",
    )
    ver.add_argument("--json", action="store_true")
    ver.set_defaults(func=cmd_task_verify)

    work = sub.add_parser(
        "work",
        help="let an agent work on one task until its checks hold",
        description="Leaves a diff and evidence under .factory/runs. Your files do not change.",
    )
    work.add_argument("task", metavar="TASK", help="a task.toml file, or the id of a known task")
    work.add_argument("--root", default=".", help="project root (default: .)")
    work.add_argument("--worker", metavar="NAME", help="agent harness (default: from config)")
    work.add_argument("--json", action="store_true", help="print the run record as JSON")
    work.set_defaults(func=cmd_work)

    ev = sub.add_parser(
        "eval",
        help="give the same tasks to several agent harnesses and compare them",
        description="Example: factory eval --root examples/practice-app --workers deepagents pi",
    )
    ev.add_argument("--root", default=".", help="project root (default: .)")
    ev.add_argument("--workers", nargs="+", metavar="NAME", help="default: the configured one")
    ev.add_argument("--tasks", nargs="+", metavar="ID", help="default: every task")
    ev.add_argument("--repeat", type=int, default=1, help="attempts per task and worker")
    ev.add_argument("--against", metavar="FILE", help="compare with this report, not the last one")
    ev.add_argument(
        "--scripted",
        action="store_true",
        help="use a free stand-in model that replays the known fixes, to test the plumbing",
    )
    ev.add_argument("--json", action="store_true")
    ev.set_defaults(func=cmd_eval)

    start = sub.add_parser(
        "init",
        help="look at a project and write a factory.toml that works for it",
        description="Never overwrites a file. Example: factory init --image nginx:1.29 --port 80",
    )
    start.add_argument("path", nargs="?", default=".", help="project root (default: .)")
    start.add_argument("--image", metavar="NAME:TAG", help="test this image, not a Dockerfile")
    start.add_argument("--port", type=int, help="the app's HTTP port")
    start.add_argument("--openapi", metavar="PATH", help="where the app serves its schema")
    start.set_defaults(func=cmd_init)

    ready = sub.add_parser(
        "readiness", help="load, scale, chaos, property and security tests on local Kubernetes"
    )
    ready_sub = ready.add_subparsers(required=True, metavar="COMMAND")
    r_run = ready_sub.add_parser("run", help="deploy the app to a local cluster and probe it")
    r_run.add_argument("--root", default=".", help="project root (default: .)")
    r_run.add_argument("--only", action="append", metavar="PROBE", help="run just this probe")
    r_run.add_argument(
        "--keep", action="store_true", help="leave the cluster running and reuse it next time"
    )
    r_run.add_argument(
        "--sabotage",
        action="store_true",
        help="break the app on purpose; a probe passes only if it notices",
    )
    r_run.add_argument(
        "--against",
        metavar="REPORT",
        help="fail numbers that got worse than in this report.json; 'last' for your last passes",
    )
    r_run.add_argument("--json", action="store_true")
    r_run.add_argument("--verbose", action="store_true", help="show full output")
    r_run.set_defaults(func=cmd_readiness_run)
    r_list = ready_sub.add_parser("list", help="ready-made probes and the question each answers")
    r_list.set_defaults(func=cmd_readiness_list)
    r_images = ready_sub.add_parser("images", help="every image a run needs, to approve or mirror")
    r_images.add_argument("--root", default=".", help="project root (default: .)")
    r_images.set_defaults(func=cmd_readiness_images)
    r_sign = ready_sub.add_parser("sign", help="sign the evidence of a run, without a stored key")
    r_verify = ready_sub.add_parser("verify", help="check that a run's evidence was not edited")
    for command in (r_sign, r_verify):
        command.add_argument("folder", nargs="?", help="a run's report folder (default: newest)")
        command.add_argument("--root", default=".", help="project root (default: .)")
    r_sign.set_defaults(func=cmd_readiness_sign)
    r_verify.add_argument("--repository", metavar="OWNER/REPO", help="signed by its GitHub CI")
    r_verify.add_argument("--identity", help="signed by this person or workflow")
    r_verify.add_argument("--issuer", help="with --identity: who vouched for it, as a URL")
    r_verify.set_defaults(func=cmd_readiness_verify)
    r_prune = ready_sub.add_parser("prune", help="remove every local cluster the factory made")
    r_prune.set_defaults(func=cmd_readiness_prune)

    sandbox = sub.add_parser("sandbox", help="run commands in an isolated copy of a project")
    sandbox_sub = sandbox.add_subparsers(dest="sandbox_command", required=True, metavar="ACTION")
    run = sandbox_sub.add_parser(
        "run",
        help="run one command in a fresh sandbox, then remove it",
        description="Example: factory sandbox run --root examples/practice-app -- uv run pytest",
    )
    run.add_argument("--root", default=".", help="project root (default: .)")
    run.add_argument(
        "--allow", action="append", default=[], metavar="HOST", help="also allow this host"
    )
    run.add_argument("--timeout", type=float, help="seconds before the command is stopped")
    run.add_argument("--diff", action="store_true", help="print the changes the command made")
    run.add_argument("command", nargs=argparse.REMAINDER, help="-- then the command")
    run.set_defaults(func=cmd_sandbox_run)
    prune_cmd = sandbox_sub.add_parser("prune", help="remove sandboxes left behind by a crash")
    prune_cmd.set_defaults(func=cmd_sandbox_prune)

    add_runs_parser(sub)

    secrets = sub.add_parser("secrets", help="set, list and check secrets by name")
    secrets_sub = secrets.add_subparsers(dest="secrets_command", required=True, metavar="ACTION")
    set_cmd = secrets_sub.add_parser(
        "set",
        help="store a new value; it comes from a hidden prompt or stdin, never an argument",
    )
    set_cmd.add_argument("name", metavar="NAME")
    set_cmd.add_argument("--days", type=int, help="days until it expires (default from config)")
    set_cmd.set_defaults(func=cmd_secrets_set)
    list_cmd = secrets_sub.add_parser("list", help="names, expiry dates and days left")
    list_cmd.add_argument("--json", action="store_true")
    list_cmd.set_defaults(func=cmd_secrets_list)
    check_cmd = secrets_sub.add_parser(
        "check", help="fail on expiry problems or names in the example file missing from the store"
    )
    check_cmd.set_defaults(func=cmd_secrets_check)
    for cmd in (set_cmd, list_cmd, check_cmd):
        cmd.add_argument("--root", default=".", help="project root (default: .)")

    stack.add_parser(sub)

    doctor = sub.add_parser("doctor", help="check this machine has what the factory needs")
    doctor.add_argument("--json", action="store_true")
    doctor.set_defaults(func=cmd_doctor)

    contracts = sub.add_parser("contracts", help="manage the JSON Schema contracts")
    contracts_sub = contracts.add_subparsers(
        dest="contracts_command", required=True, metavar="ACTION"
    )
    export = contracts_sub.add_parser("export", help="write the schemas to contracts/")
    export.add_argument("--out", default=str(CONTRACTS_DIR), help="output folder")
    export.add_argument(
        "--check", action="store_true", help="fail if the files differ instead of writing them"
    )
    export.set_defaults(func=cmd_contracts_export)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="[factory] %(message)s")
    for name in ("httpx", "httpx2"):  # HTTP clients log one line per model call
        logging.getLogger(name).setLevel(logging.WARNING)
    logging.getLogger("langchain_openai").setLevel(logging.ERROR)
    for handler in logging.getLogger().handlers:
        handler.addFilter(RedactFilter())
    try:
        return args.func(args)
    except (ConfigError, SandboxError, SecretError, WorkerError, ClusterError) as exc:
        print(f"error: {redact(str(exc))}", file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":
    raise SystemExit(main())
