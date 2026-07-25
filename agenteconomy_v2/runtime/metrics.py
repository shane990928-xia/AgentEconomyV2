from __future__ import annotations

import math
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
        bound: list[tuple[str, Metric]] = []
        seen_objects: set[int] = set()
        for metric_id, config in declarations:
            factory = registry.resolve(metric_id)
            try:
                metric = factory(config)
            except (TypeError, ValueError) as exc:
                raise RuntimeAssemblyError(
                    f"invalid metric {metric_id}: {exc}"
                ) from exc
            if not isinstance(metric, Metric):
                raise RuntimeAssemblyError(
                    f"metric {metric_id} factory must return a Metric"
                )
            if id(metric) in seen_objects:
                raise RuntimeAssemblyError(
                    f"metric {metric_id} returned a shared metric instance"
                )
            seen_objects.add(id(metric))
            bound.append((metric_id, metric))
        self._bound = tuple(bound)

    @property
    def metric_ids(self) -> tuple[str, ...]:
        return tuple(metric_id for metric_id, _ in self._bound)

    def collect(
        self,
        snapshot: Mapping[str, Any],
        previous_metrics: Mapping[str, float],
        context: Mapping[str, Any],
    ) -> MetricsResult:
        frozen_snapshot = MappingProxyType(dict(snapshot))
        frozen_previous = MappingProxyType(dict(previous_metrics))
        values: dict[str, float] = {}
        for metric_id, metric in self._bound:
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
