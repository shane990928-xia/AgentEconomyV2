from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from agenteconomy_v2.entities.base import Entity
from agenteconomy_v2.envs.base import EnvModule
from agenteconomy_v2.policies.base import Policy
from agenteconomy_v2.runtime.errors import RuntimeAssemblyError

PolicyFactory = Callable[[Mapping[str, Any]], Policy]
EnvModuleFactory = Callable[[Mapping[str, Any]], EnvModule]


def _registration_id(value: Any, label: str) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise RuntimeAssemblyError(
            f"{label} must be an exact nonempty string without outer whitespace"
        )
    return value


@dataclass(frozen=True)
class PolicyRegistration:
    policy_id: str
    factory: PolicyFactory


@dataclass(frozen=True)
class EnvModuleRegistration:
    module_type: str
    factory: EnvModuleFactory


@dataclass(frozen=True)
class BoundEntity:
    """Compiled entity identity.

    ``entity_id`` and ``entity_type`` are frozen at registration so that later
    mutation of the entity object cannot change routed policy selection. Only
    ``entity.state`` is intended to change during a run.
    """

    entity_id: str
    entity_type: str
    entity: Entity


class EntityRegistry:
    def __init__(self, entities: Iterable[Entity]) -> None:
        by_id: dict[str, BoundEntity] = {}
        for entity in entities:
            if not isinstance(entity, Entity):
                raise RuntimeAssemblyError("entity registry item must be an Entity")
            entity_id = _registration_id(entity.entity_id, "entity_id")
            entity_type = _registration_id(entity.entity_type, "entity_type")
            if entity_id in by_id:
                raise RuntimeAssemblyError(f"duplicate entity_id: {entity_id}")
            by_id[entity_id] = BoundEntity(
                entity_id=entity_id,
                entity_type=entity_type,
                entity=entity,
            )
        bound = tuple(by_id[key] for key in sorted(by_id))
        by_type: dict[str, list[BoundEntity]] = {}
        for item in bound:
            by_type.setdefault(item.entity_type, []).append(item)
        self._bound = bound
        self._ordered = tuple(item.entity for item in bound)
        self._by_id = MappingProxyType(
            {item.entity_id: item.entity for item in bound}
        )
        self._by_type = MappingProxyType(
            {
                key: tuple(item.entity for item in value)
                for key, value in by_type.items()
            }
        )

    @property
    def bound_entities(self) -> tuple[BoundEntity, ...]:
        return self._bound

    @property
    def by_id(self) -> Mapping[str, Entity]:
        return self._by_id

    def for_type(self, entity_type: str) -> tuple[Entity, ...]:
        _registration_id(entity_type, "entity_type")
        return self._by_type.get(entity_type, ())

    def __iter__(self) -> Iterator[Entity]:
        return iter(self._ordered)

    def __len__(self) -> int:
        return len(self._ordered)


class PolicyRegistry:
    def __init__(self, entries: Iterable[PolicyRegistration]) -> None:
        registrations: dict[str, PolicyFactory] = {}
        for entry in entries:
            if not isinstance(entry, PolicyRegistration):
                raise RuntimeAssemblyError(
                    "policy registry item must be a PolicyRegistration"
                )
            policy_id = _registration_id(entry.policy_id, "policy_id")
            if not callable(entry.factory):
                raise RuntimeAssemblyError(
                    f"policy factory is not callable: {policy_id}"
                )
            if policy_id in registrations:
                raise RuntimeAssemblyError(f"duplicate policy_id: {policy_id}")
            registrations[policy_id] = entry.factory
        self._registrations = MappingProxyType(dict(registrations))

    @property
    def registrations(self) -> Mapping[str, PolicyFactory]:
        return self._registrations

    def resolve(self, policy_id: str) -> PolicyFactory:
        policy_id = _registration_id(policy_id, "policy_id")
        try:
            return self._registrations[policy_id]
        except KeyError:
            raise RuntimeAssemblyError(f"unknown policy_id: {policy_id}") from None


class EnvModuleRegistry:
    def __init__(self, entries: Iterable[EnvModuleRegistration]) -> None:
        registrations: dict[str, EnvModuleFactory] = {}
        for entry in entries:
            if not isinstance(entry, EnvModuleRegistration):
                raise RuntimeAssemblyError(
                    "environment registry item must be an EnvModuleRegistration"
                )
            module_type = _registration_id(entry.module_type, "module_type")
            if not callable(entry.factory):
                raise RuntimeAssemblyError(
                    f"environment factory is not callable: {module_type}"
                )
            if module_type in registrations:
                raise RuntimeAssemblyError(
                    f"duplicate module_type: {module_type}"
                )
            registrations[module_type] = entry.factory
        self._registrations = MappingProxyType(dict(registrations))

    @property
    def registrations(self) -> Mapping[str, EnvModuleFactory]:
        return self._registrations

    def resolve(self, module_type: str) -> EnvModuleFactory:
        module_type = _registration_id(module_type, "module_type")
        try:
            return self._registrations[module_type]
        except KeyError:
            raise RuntimeAssemblyError(
                f"unknown module_type: {module_type}"
            ) from None
