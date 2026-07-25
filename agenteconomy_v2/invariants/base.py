from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
from typing import Any


class Invariant(ABC):
    """An accounting identity expressed as a residual that should be zero.

    An invariant returns the signed residual of an identity rather than a
    boolean, so the runtime owns the comparison and applies one consistent
    relative tolerance. If each invariant judged its own pass/fail it could
    silently adopt an absolute threshold, which is the scale-invariance defect
    the tolerance rule exists to prevent.
    """

    @abstractmethod
    def residual(
        self,
        snapshot: Mapping[str, Any],
        metrics: Mapping[str, float],
        context: Mapping[str, Any],
    ) -> float:
        raise NotImplementedError
