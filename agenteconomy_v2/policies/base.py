from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping
from typing import Any, ClassVar

from agenteconomy_v2.actions.proposals import ActionProposal
from agenteconomy_v2.entities.base import Entity


class Policy(ABC):
    """Entity decision policy.

    A policy that sets ``parallel_safe = True`` must not depend on shared mutable
    state. Its randomness must come from entity- or stream-scoped sources.
    """

    parallel_safe: ClassVar[bool] = False

    @abstractmethod
    def decide(
        self,
        entity: Entity,
        context: Mapping[str, Any],
    ) -> Iterable[ActionProposal]:
        raise NotImplementedError
