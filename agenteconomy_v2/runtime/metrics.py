from __future__ import annotations

import math
import weakref
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from agenteconomy_v2.metrics.base import Metric, MetricsResult
from agenteconomy_v2.runtime.errors import (
    RuntimeAssemblyError,
    RuntimeExecutionError,
)

MetricFactory = Callable[[Mapping[str, Any]], Metric]


def deep_freeze(value: Any) -> Any:
    """Recursively expose a value read-only.

    A shallow ``MappingProxyType`` still shares nested containers with the
    caller, so a component could mutate ``snapshot["ledger"]["cash"]`` and
    change what later components see and what is eventually persisted.
    """

    if isinstance(value, Mapping):
        return MappingProxyType(
            {key: deep_freeze(item) for key, item in value.items()}
        )
    if type(value) in (list, tuple):
        return tuple(deep_freeze(item) for item in value)
    if type(value) in (set, frozenset):
        return frozenset(value)
    return value


def _registration_id(value: Any, label: str) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise RuntimeAssemblyError(
            f"{label} must be an exact nonempty string without outer whitespace"
        )
    return value


@dataclass(frozen=True)
class MetricRegistration:
    metric_id: str
    factory: MetricFactory


class MetricRegistry:
    def __init__(self, entries: Iterable[MetricRegistration]) -> None:
        registrations: dict[str, MetricFactory] = {}
        for entry in entries:
            if not isinstance(entry, MetricRegistration):
                raise RuntimeAssemblyError(
                    "metric registry item must be a MetricRegistration"
                )
            metric_id = _registration_id(entry.metric_id, "metric_id")
            if not callable(entry.factory):
                raise RuntimeAssemblyError(
                    f"metric factory is not callable: {metric_id}"
                )
            if metric_id in registrations:
                raise RuntimeAssemblyError(f"duplicate metric_id: {metric_id}")
            registrations[metric_id] = entry.factory
        self._registrations = MappingProxyType(dict(registrations))

    @property
    def registrations(self) -> Mapping[str, MetricFactory]:
        return self._registrations

    def resolve(self, metric_id: str) -> MetricFactory:
        metric_id = _registration_id(metric_id, "metric_id")
        try:
            return self._registrations[metric_id]
        except KeyError:
            raise RuntimeAssemblyError(
                f"unknown metric_id: {metric_id}"
            ) from None


class MetricsCollector:
    """Computes the declared metrics for one month, in declared order.

    Construction resolves every declared metric ID through the registry and
    instantiates one metric per declaration, so a step performs no registry
    lookup. Each declaration receives a distinct instance for the same reason
    policy bindings do: shared mutable component state would couple
    measurements that are meant to be independent.
    """

    def __init__(
        self,
        declarations: Sequence[tuple[str, Mapping[str, Any]]],
        registry: MetricRegistry,
    ) -> None:
        if not isinstance(registry, MetricRegistry):
            raise TypeError("registry must be a MetricRegistry")
        bound: list[tuple[str, MetricFactory, Mapping[str, Any]]] = []
        probes: list[Metric] = []
        seen_objects: set[int] = set()
        for metric_id, config in declarations:
            factory = registry.resolve(metric_id)
            # Validate the factory eagerly so a bad declaration fails at
            # assembly rather than mid-step, then discard the probe instance.
            try:
                probe = factory(config)
            except (TypeError, ValueError) as exc:
                raise RuntimeAssemblyError(
                    f"invalid metric {metric_id}: {exc}"
                ) from exc
            if not isinstance(probe, Metric):
                raise RuntimeAssemblyError(
                    f"metric {metric_id} factory must return a Metric"
                )
            if id(probe) in seen_objects:
                raise RuntimeAssemblyError(
                    f"metric {metric_id} returned a shared metric instance"
                )
            seen_objects.add(id(probe))
            probes.append(probe)
            bound.append((metric_id, factory, config))
        self._bound = tuple(bound)
        # Track the ids of every LIVE issued instance. A weakref finalizer drops
        # an id once its object is collected, so a factory that recycles any
        # still-reachable instance is caught -- including a pool that alternates
        # rather than returning one singleton -- while genuinely fresh instances
        # release their entry and keep the footprint proportional to live
        # objects rather than to run length.
        self._live_ids: set[int] = set()
        for probe in probes:
            self._register(probe)

    def _register(self, component: Any) -> None:
        marker = id(component)
        self._live_ids.add(marker)
        weakref.finalize(component, self._live_ids.discard, marker)

    def _reject_reuse(self, metric_id: str, metric: Metric) -> None:
        if id(metric) in self._live_ids:
            raise RuntimeExecutionError(
                f"metric {metric_id} factory must return a fresh instance "
                "per collection"
            )
        self._register(metric)

    @property
    def metric_ids(self) -> tuple[str, ...]:
        return tuple(metric_id for metric_id, _, _ in self._bound)

    def collect(
        self,
        snapshot: Mapping[str, Any],
        previous_metrics: Mapping[str, float],
        context: Mapping[str, Any],
    ) -> MetricsResult:
        frozen_snapshot = deep_freeze(snapshot)
        frozen_previous = deep_freeze(previous_metrics)
        values: dict[str, float] = {}
        for metric_id, factory, config in self._bound:
            # A fresh instance per month, so a metric that mutates self cannot
            # make its output depend on how many months have already run.
            metric = factory(config)
            if not isinstance(metric, Metric):
                raise RuntimeExecutionError(
                    f"metric {metric_id} factory must return a Metric"
                )
            # Instantiating per call achieves nothing if the factory hands back
            # an object it already gave out, so require a genuinely fresh one.
            self._reject_reuse(metric_id, metric)
            value = metric.compute(frozen_snapshot, frozen_previous, context)
            if type(value) is bool or type(value) not in (int, float):
                raise RuntimeExecutionError(
                    f"metric {metric_id} must return a number"
                )
            if not math.isfinite(value):
                raise RuntimeExecutionError(
                    f"metric {metric_id} must return a finite number"
                )
            values[metric_id] = value
        return MetricsResult(values=MappingProxyType(values))
