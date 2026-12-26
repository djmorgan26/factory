"""Problems that take time to appear: does a replica keep using more memory or CPU?"""

from __future__ import annotations

from collections.abc import Sequence
from statistics import median

from factory.config import WorseSpec

# One reading: seconds into the probe, then what each replica uses.
Reading = tuple[float, dict[str, dict[str, float]]]
WARM_UP = 0.2  # share of the run left out, while caches and connection pools fill
FEWEST = 9


def judge_growth(
    readings: Sequence[Reading], limits: dict[str, WorseSpec]
) -> tuple[dict[str, float], list[str]]:
    """Numbers for the report, and what kept growing.

    The run is cut in three. Growth counts when each part is higher than the one before and
    it is not levelling off, so one burst or a cache that fills up is not called a leak.
    """
    metrics: dict[str, float] = {}
    problems: list[str] = []
    if not readings:
        return metrics, ["the app's use of memory and CPU could not be read"]
    start, end = readings[0][0], readings[-1][0]
    kept = [r for r in readings if r[0] >= start + (end - start) * WARM_UP]
    replicas = sorted({name for _, use in kept for name in use})
    for metric, limit in limits.items():
        worst: tuple[float, float, float] | None = None
        for name in replicas:
            series = [(at, use[name][metric]) for at, use in kept if metric in use.get(name, {})]
            if len(series) < FEWEST:
                continue
            third = len(series) // 3
            parts = [series[:third], series[third:-third], series[-third:]]
            first, middle, last = (median(v for _, v in part) for part in parts)
            hours = (median(t for t, _ in parts[2]) - median(t for t, _ in parts[0])) / 3600
            grew = last - first
            if worst is None or grew > worst[1] - worst[0]:
                worst = (first, last, grew / hours)
            steady = first < middle < last and last - middle >= grew / 4
            if steady and grew > limit.ignore and grew > first * (limit.rises or 0):
                words = metric.replace("_", " ")
                problems.append(
                    f"{name} keeps using more {words}: from {first:.3g} to {last:.3g} and still "
                    f"rising, about {grew / hours:,.3g} more every hour"
                )
        if worst is None:
            problems.append(f"the run was too short to judge {metric.replace('_', ' ')}")
            continue
        metrics[f"{metric}_early"], metrics[f"{metric}_late"] = (round(v, 3) for v in worst[:2])
        metrics[f"{metric}_growth_per_hour"] = round(worst[2], 3)
    return metrics, problems
