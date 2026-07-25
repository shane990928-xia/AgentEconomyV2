from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Entity:
    entity_id: str
    entity_type: str
    state: dict[str, Any] = field(default_factory=dict)
