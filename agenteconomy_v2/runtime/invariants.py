from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from agenteconomy_v2.invariants.base import Invariant
from agenteconomy_v2.runtime.errors import (
    InvariantViolationError,
    RuntimeAssemblyError,
    RuntimeExecutionError,
)

InvariantFactory = Callable[[Mapping[str, Any]], Invariant]

DEFAULT_SCALE_FLOOR = 1.0


def _registration_id(value: Any, label: str) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise RuntimeAssemblyError(
            f"{label} must be an exact nonempty string without outer whitespace"
        )
    return value


@dataclass(frozen=True)
class InvariantRegistration:
    invariant_id: str
    factory: InvariantFactory


class InvariantRegistry:
    def __init__(self, entries: Iterable[InvariantRegistration]) -> None:
        registrations: dict[str, InvariantFactory] = {}
        for entry in entries:
            if not isinstance(entry, InvariantRegistration):
                raise RuntimeAssemblyError(
                    "invariant registry item must be an InvariantRegistration"
                )
            invariant_id = _registration_id(entry.invariant_id, "invariant_id")
            if not callable(entry.factory):
                raise RuntimeAssemblyError(
                    f"invariant factory is not callable: {invariant_id}"
                )
            if invariant_id in registrations:
                raise RuntimeAssemblyError(
                    f"duplicate invariant_id: {invariant_id}"
                )
            registrations[invariant_id] = entry.factory
        self._registrations = MappingProxyType(dict(registrations))

    @property
    def registrations(self) -> Mapping[str, InvariantFactory]:
        return self._registrations

    def resolve(self, invariant_id: str) -> InvariantFactory:
        invariant_id = _registration_id(invariant_id, "invariant_id")
        try:
            return self._registrations[invariant_id]
        except KeyError:
            raise RuntimeAssemblyError(
                f"unknown invariant_id: {invariant_id}"
            ) from None


@dataclass(frozen=True)
class BoundInvariant:
    invariant_id: str
    tolerance: float
    scale_reference: str
    invariant: Invariant


class InvariantChecker:
    """Evaluates every declared invariant against a closed month.

    Tolerance is relative: a residual passes when
    ``|residual| <= tolerance * max(|scale reference|, floor)``. The floor keeps
    an economy whose aggregates are still near zero from dividing by nothing.
    """

    def __init__(
        self,
        declarations: Sequence[tuple[str, float, str, Mapping[str, Any]]],
        registry: InvariantRegistry,
        floor: float = DEFAULT_SCALE_FLOOR,
    ) -> None:
        if not isinstance(registry, InvariantRegistry):
            raise TypeError("registry must be an InvariantRegistry")
        if type(floor) is bool or type(floor) not in (int, float):
            raise TypeError("floor must be an exact number")
        if not math.isfinite(floor) or floor <= 0:
            raise ValueError("floor must be a positive finite number")
        bound: list[BoundInvariant] = []
        seen_objects: set[int] = set()
        for invariant_id, tolerance, scale_reference, config in declarations:
            factory = registry.resolve(invariant_id)
            try:
                invariant = factory(config)
            except (TypeError, ValueError) as exc:
                raise RuntimeAssemblyError(
                    f"invalid invariant {invariant_id}: {exc}"
                ) from exc
            if not isinstance(invariant, Invariant):
                raise RuntimeAssemblyError(
                    f"invariant {invariant_id} factory must return an Invariant"
                )
            if id(invariant) in seen_objects:
                raise RuntimeAssemblyError(
                    f"invariant {invariant_id} returned a shared invariant instance"
                )
            seen_objects.add(id(invariant))
            bound.append(
                BoundInvariant(
                    invariant_id=invariant_id,
                    tolerance=tolerance,
                    scale_reference=scale_reference,
                    invariant=invariant,
                )
            )
        self._bound = tuple(bound)
        self._floor = floor

    @property
    def invariant_ids(self) -> tuple[str, ...]:
        return tuple(bound.invariant_id for bound in self._bound)

    def check(
        self,
        snapshot: Mapping[str, Any],
        metrics: Mapping[str, float],
        context: Mapping[str, Any],
    ) -> None:
        frozen_snapshot = MappingProxyType(dict(snapshot))
        frozen_metrics = MappingProxyType(dict(metrics))
        for bound in self._bound:
            if bound.scale_reference not in frozen_metrics:
                raise RuntimeExecutionError(
                    f"invariant {bound.invariant_id} scale reference is not a "
                    f"computed metric: {bound.scale_reference}"
                )
            residual = bound.invariant.residual(
                frozen_snapshot, frozen_metrics, context
            )
            if type(residual) is bool or type(residual) not in (int, float):
                raise RuntimeExecutionError(
                    f"invariant {bound.invariant_id} must return a number"
                )
            if not math.isfinite(residual):
                raise RuntimeExecutionError(
                    f"invariant {bound.invariant_id} residual must be finite"
                )
            scale = frozen_metrics[bound.scale_reference]
            limit = bound.tolerance * max(abs(scale), self._floor)
            if abs(residual) > limit:
                raise InvariantViolationError(
                    f"invariant {bound.invariant_id} violated: "
                    f"|residual| {abs(residual)!r} exceeds {limit!r} "
                    f"(tolerance {bound.tolerance!r} relative to "
                    f"{bound.scale_reference})"
                )
