from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from agenteconomy_v2.actions.events import Event
from agenteconomy_v2.actions.proposals import ActionProposal


@dataclass
class ClearingResult:
    events: list[Event] = field(default_factory=list)
    snapshot_delta: dict[str, Any] = field(default_factory=dict)


class EnvModule(ABC):
    @abstractmethod
    def clear(
        self,
        proposals: Sequence[ActionProposal],
        context: Mapping[str, Any],
    ) -> ClearingResult:
        raise NotImplementedError
