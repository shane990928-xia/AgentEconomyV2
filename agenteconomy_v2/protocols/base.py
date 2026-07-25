from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from agenteconomy_v2.actions.proposals import ActionProposal


class DecisionProtocol(ABC):
    @abstractmethod
    def run(
        self,
        proposals: Sequence[ActionProposal],
        context: Mapping[str, Any],
    ) -> Iterable[ActionProposal]:
        raise NotImplementedError
