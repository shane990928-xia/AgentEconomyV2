from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class ActionProposal:
    proposal_id: str
    month: int
    actor_id: str
    action_type: str
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ActionProposal:
        return cls(
            proposal_id=str(data["proposal_id"]),
            month=int(data["month"]),
            actor_id=str(data["actor_id"]),
            action_type=str(data["action_type"]),
            payload=dict(data.get("payload", {})),
        )
