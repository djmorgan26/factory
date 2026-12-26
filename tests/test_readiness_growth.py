"""Telling a leak from a burst, a cache that fills up, and plain noise."""

import random

import pytest

from factory.config import ProbeSpec, WorseSpec
from factory.readiness.growth import judge_growth
from factory.readiness.runner import replicas_for

LIMIT = {"memory_mb": WorseSpec(rises=0.1, ignore=10)}


def judged(use, count=60):
    noise = random.Random(1)
    readings = [
        (i * 5, {"app-1": {"memory_mb": use(i / count) + noise.uniform(-1, 1)}})
        for i in range(count)
    ]
    return judge_growth(readings, LIMIT)


@pytest.mark.parametrize(
    ("name", "use", "leaks"),
    [
        ("leak", lambda x: 100 + 60 * x, True),
        ("flat", lambda x: 100, False),
        ("warm-up", lambda x: 100 + min(x, 0.15) * 400, False),
        ("cache that fills up", lambda x: 100 + 80 * min(1, x * 2.2), False),
        ("one burst", lambda x: 100 + (80 if 0.4 < x < 0.6 else 0), False),
        ("too small to matter", lambda x: 100 + 9 * x, False),
        ("falls", lambda x: 200 - 60 * x, False),
    ],
)
def test_only_steady_growth_is_a_leak(name, use, leaks):
    metrics, problems = judged(use)
    assert bool(problems) == leaks, (name, problems, metrics)


def test_the_growth_is_given_for_an_hour():
    metrics, problems = judged(lambda x: 100 + 60 * x)  # 60 MB in five minutes
    assert metrics["memory_mb_growth_per_hour"] == pytest.approx(720, rel=0.1)
    assert "app-1 keeps using more memory mb" in problems[0]


def test_a_leak_in_one_replica_of_many_is_found():
    readings = [(i * 5, {"a": {"memory_mb": 100}, "b": {"memory_mb": 100 + i}}) for i in range(60)]
    assert judge_growth(readings, LIMIT)[1][0].startswith("b keeps using")


def test_too_little_to_judge_is_a_failure_not_a_pass():
    assert "too short to judge memory mb" in judged(lambda x: 100, count=5)[1][0]
    assert "could not be read" in judge_growth([], LIMIT)[1][0]


@pytest.mark.parametrize(
    ("target", "held", "replicas", "spare", "expected"),
    [(1000, 100, 2, 0, 20), (1000, 100, 2, 0.3, 29), (10, 100, 2, 0.3, 1), (100, 100, 1, 0, 1)],
)
def test_replicas_for_a_target_rate(target, held, replicas, spare, expected):
    assert replicas_for(target, held, replicas, spare) == expected


def test_one_climb_setting_can_be_changed_alone():
    probe = ProbeSpec.model_validate({"use": "breaking-point", "climb": {"at_least": 300}})
    assert (probe.climb.start, probe.climb.most, probe.climb.at_least) == (20, 2000, 300)
