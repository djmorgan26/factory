"""Replay each fuzzer's seed corpus without atheris, on every OS.

Keeps the harnesses working between CI fuzz runs, and keeps inputs that once found a
bug (they live in the corpus) as regression tests.
"""

import importlib.util
from pathlib import Path

import pytest

FUZZ = Path(__file__).resolve().parents[1] / "fuzz"
FUZZERS = sorted(path.stem for path in FUZZ.glob("fuzz_*.py"))


def _harness(name: str):
    spec = importlib.util.spec_from_file_location(name, FUZZ / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_every_fuzzer_has_seeds():
    assert FUZZERS
    for name in FUZZERS:
        assert any((FUZZ / "corpus" / name).iterdir()), f"{name} has no seed corpus"


@pytest.mark.parametrize("name", FUZZERS)
def test_seed_corpus_passes(name):
    harness = _harness(name)
    harness.test_one_input(b"")
    for seed in sorted((FUZZ / "corpus" / name).iterdir()):
        harness.test_one_input(seed.read_bytes())
