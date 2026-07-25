from __future__ import annotations

import json
import math
import random
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, ClassVar

from agenteconomy_v2.core.random import SeedManager



class FrozenMapping(Mapping):
    """Read-only mapping that supports copying and hashing.

    ``MappingProxyType`` refuses to be deep-copied or pickled, which breaks
    ``dataclasses.asdict`` on any container holding one. A component reflecting
    over its context is legitimate, so the aggregate channel uses this instead.
    """

    __slots__ = ("_data",)

    def __init__(self, data: Mapping[str, Any]) -> None:
        object.__setattr__(self, "_data", dict(data))

    def __getitem__(self, key: str) -> Any:
        return self._data[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._data)

    def __len__(self) -> int:
        return len(self._data)

    def __repr__(self) -> str:
        return f"FrozenMapping({self._data!r})"

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Mapping):
            return dict(self._data) == dict(other)
        return NotImplemented

    def __hash__(self) -> int:
        return hash(tuple(sorted(self._data.items())))

    def __deepcopy__(self, memo: dict[int, Any]) -> dict[str, Any]:
        return dict(self._data)

    def __copy__(self) -> dict[str, Any]:
        return dict(self._data)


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
    return FrozenMapping(counts)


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
    return FrozenMapping(numbers)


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


@dataclass(frozen=True)
class AggregateRuntimeContext(RuntimeContext):
    """Context for schema v3 runs, carrying the read-only aggregate channel.

    A separate class rather than optional fields on RuntimeContext: schema v2
    runs must keep the exact pre-v3 object, so a v2 component that reflects over
    the context — repr, vars, dataclasses.asdict — still emits identical bytes.
    Hiding extra fields behind a flag would leave them visible to reflection.
    """

    MAPPING_KEYS: ClassVar[tuple[str, ...]] = (
        RuntimeContext.MAPPING_KEYS + ("entity_counts", "last_metrics")
    )

    entity_counts: Mapping[str, int] = field(
        default_factory=lambda: FrozenMapping({})
    )
    last_metrics: Mapping[str, float] = field(
        default_factory=lambda: FrozenMapping({})
    )

    def __post_init__(self) -> None:
        super().__post_init__()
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

    def __hash__(self) -> int:
        # The base context is a hashable frozen dataclass, so the subclass stays
        # hashable too. Read-only mappings are hashed as sorted item tuples
        # because MappingProxyType is not itself hashable.
        return hash(
            (
                self.run_id,
                self.experiment_hash,
                self.root_seed,
                self.month,
                self.scope,
                tuple(sorted(self.entity_counts.items())),
                tuple(sorted(self.last_metrics.items())),
            )
        )
