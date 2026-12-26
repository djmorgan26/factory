"""Workers: whatever does the work on a task, behind one small interface.

Adapters plug in by name: `[workers] adapter` in factory.toml picks one, and
`register` adds one from outside this package. A built-in adapter is a module with a
`create(spec)` function, loaded only when it is picked. Adapters may import a vendor
SDK, but only lazily inside their own module; the core never does (an architecture
test checks it).
"""

from __future__ import annotations

from collections.abc import Callable
from importlib import import_module

from factory.config import WorkersSpec
from factory.workers.base import Worker, WorkerError, WorkerOutput, run_worker

__all__ = [
    "Worker",
    "WorkerError",
    "WorkerOutput",
    "adapter_names",
    "create_worker",
    "register",
    "run_worker",
]

WorkerFactory = Callable[[WorkersSpec], Worker]
_ADAPTERS: dict[str, WorkerFactory] = {}
_BUILT_IN = {
    "deepagents": "factory.workers.deep_agents",
    "pi": "factory.workers.pi",
}


def register(name: str, factory: WorkerFactory) -> None:
    """Make an adapter available under `name`."""
    if name in adapter_names():
        raise WorkerError(f"worker adapter {name!r} is already registered")
    _ADAPTERS[name] = factory


def adapter_names() -> list[str]:
    return sorted({*_ADAPTERS, *_BUILT_IN})


def create_worker(spec: WorkersSpec) -> Worker:
    """Build the worker that `[workers] adapter` names."""
    if spec.adapter is None:
        raise WorkerError("no worker adapter configured; set [workers] adapter in factory.toml")
    factory = _ADAPTERS.get(spec.adapter)
    if factory is None and spec.adapter in _BUILT_IN:
        factory = import_module(_BUILT_IN[spec.adapter]).create
    if factory is None:
        known = ", ".join(adapter_names())
        raise WorkerError(f"unknown worker adapter {spec.adapter!r} (registered: {known})")
    return factory(spec)
