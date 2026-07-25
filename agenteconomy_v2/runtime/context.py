from __future__ import annotations

import json
import random
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

from agenteconomy_v2.core.random import SeedManager


def _identifier(value: Any, name: str) -> str:
    if type(value) is not str:
        raise TypeError(f"{name} must be an exact string")
    if not value or value != value.strip():
        raise ValueError(f"{name} must be nonempty without outer whitespace")
    return value


@dataclass(frozen=True)
class RuntimeContext(Mapping[str, Any]):
    MAPPING_KEYS: ClassVar[tuple[str, ...]] = (
        "run_id",
        "experiment_hash",
        "root_seed",
        "month",
        "scope",
    )

    run_id: str
    experiment_hash: str
    root_seed: int
    month: int
    scope: tuple[str, ...]

    def __post_init__(self) -> None:
        _identifier(self.run_id, "run_id")
        _identifier(self.experiment_hash, "experiment_hash")
        if type(self.root_seed) is not int:
            raise TypeError("root_seed must be an exact integer")
        if type(self.month) is not int:
            raise TypeError("month must be an exact integer")
        if self.month < 1:
            raise ValueError("month must be at least 1")
        if type(self.scope) is not tuple:
            raise TypeError("scope must be an exact tuple")
        if not self.scope:
            raise ValueError("scope must not be empty")
        for index, part in enumerate(self.scope):
            _identifier(part, f"scope[{index}]")

    def __getitem__(self, key: str) -> Any:
        if key not in self.MAPPING_KEYS:
            raise KeyError(key)
        return getattr(self, key)

    def __iter__(self) -> Iterator[str]:
        return iter(self.MAPPING_KEYS)

    def __len__(self) -> int:
        return len(self.MAPPING_KEYS)

    def rng(self, stream: str) -> random.Random:
        _identifier(stream, "stream")
        scoped_stream = json.dumps(
            [*self.scope, stream],
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        )
        return SeedManager(self.root_seed).rng(scoped_stream, self.month)
