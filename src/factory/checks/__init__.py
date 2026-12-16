"""Run a project's checks and turn their output into results a worker can act on."""

from factory.checks.runner import run_check, run_checks, run_checks_in

__all__ = ["run_check", "run_checks", "run_checks_in"]
