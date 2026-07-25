from __future__ import annotations

import json
import math
import random
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, ClassVar

from agenteconomy_v2.core.random import SeedManager


def _identifier(value: Any, name: str) -> str:
    if type(value) is not str:
        raise TypeError(f"{name} must be an exact string")
    if not value or value != value.strip():
        raise ValueError(f"{name} must be nonempty without outer whitespace")
    return value


def _frozen_count_mapping(value: Any, name: str) -> Mapping[str, int]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{name} must be a mapping")
    counts: dict[str, int] = {}
    for key in sorted(value):
        _identifier(key, f"{name} key")
        count = value[key]
        if type(count) is not int:
            raise TypeError(f"{name}[{key!r}] must be an exact integer")
        if count < 0:
            raise ValueError(f"{name}[{key!r}] must be at least 0")
        counts[key] = count
    return MappingProxyType(counts)


def _frozen_number_mapping(value: Any, name: str) -> Mapping[str, float]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{name} must be a mapping")
    numbers: dict[str, float] = {}
    for key in sorted(value):
        _identifier(key, f"{name} key")
        number = value[key]
        if type(number) is bool or type(number) not in (int, float):
            raise TypeError(f"{name}[{key!r}] must be an exact number")
        if not math.isfinite(number):
            raise ValueError(f"{name}[{key!r}] must be finite")
        numbers[key] = number
    return MappingProxyType(numbers)


@dataclass(frozen=True)
class RuntimeContext(Mapping[str, Any]):
    MAPPING_KEYS: ClassVar[tuple[str, ...]] = (
        "run_id",
        "experiment_hash",
        "root_seed",
        "month",
        "scope",
        "entity_counts",
        "last_metrics",
    )

    run_id: str
    experiment_hash: str
    root_seed: int
    month: int
    scope: tuple[str, ...]
    entity_counts: Mapping[str, int] = field(
        default_factory=lambda: MappingProxyType({})
    )
    last_metrics: Mapping[str, float] = field(
        default_factory=lambda: MappingProxyType({})
    )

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
        object.__setattr__(
            self,
            "entity_counts",
            _frozen_count_mapping(self.entity_counts, "entity_counts"),
        )
        object.__setattr__(
            self,
            "last_metrics",
            _frozen_number_mapping(self.last_metrics, "last_metrics"),
        )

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
