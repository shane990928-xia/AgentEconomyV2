from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class MetricsResult:
    """One month of computed aggregates.

    ``values`` is exposed as a read-only mapping so a downstream invariant or
    the next month's policies cannot mutate a committed measurement.
    """

    values: Mapping[str, float]


class Metric(ABC):
    """A month-end aggregate computed from committed state.

    A metric reads the merged snapshot for the month being closed plus the
    previous month's committed metrics. History is passed in explicitly rather
    than accumulated on the instance: a stateful metric would make replay depend
    on how many times it had been invoked, so identical months could disagree.
    """

    @abstractmethod
    def compute(
        self,
        snapshot: Mapping[str, Any],
        previous_metrics: Mapping[str, float],
        context: Mapping[str, Any],
    ) -> float:
        raise NotImplementedError
