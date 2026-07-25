from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType

from agenteconomy_v2.core.experiment_spec import EnvRouteSpec, ExperimentSpec
from agenteconomy_v2.entities.base import Entity
from agenteconomy_v2.envs.base import EnvModule
from agenteconomy_v2.policies.base import Policy
from agenteconomy_v2.runtime.errors import RuntimeAssemblyError
from agenteconomy_v2.runtime.registries import (
    EntityRegistry,
    EnvModuleRegistry,
    PolicyRegistry,
)


@dataclass(frozen=True)
class BoundPolicy:
    binding_id: str
    entity_type: str
    policy_id: str
    policy: Policy


@dataclass(frozen=True)
class BoundEnvModule:
    module_id: str
    module_type: str
    module: EnvModule


@dataclass(frozen=True)
class ExecutionPlan:
    schema_version: int
    experiment_hash: str
    declared_seeds: tuple[int, ...]
    entities: EntityRegistry
    policies_by_entity_type: Mapping[str, tuple[BoundPolicy, ...]]
    env_modules_by_id: Mapping[str, BoundEnvModule]
    routes_in_spec_order: tuple[EnvRouteSpec, ...]
    route_by_action_type: Mapping[str, str]
    env_schedule: tuple[BoundEnvModule, ...]

    def __post_init__(self) -> None:
        for field_name in (
            "policies_by_entity_type",
            "env_modules_by_id",
            "route_by_action_type",
        ):
            value = getattr(self, field_name)
            if type(value) is not MappingProxyType:
                object.__setattr__(
                    self, field_name, MappingProxyType(dict(value))
                )


class ExecutionPlanCompiler:
    def __init__(
        self,
        policy_registry: PolicyRegistry,
        env_module_registry: EnvModuleRegistry,
    ) -> None:
        if not isinstance(policy_registry, PolicyRegistry):
            raise TypeError("policy_registry must be a PolicyRegistry")
        if not isinstance(env_module_registry, EnvModuleRegistry):
            raise TypeError("env_module_registry must be an EnvModuleRegistry")
        self._policy_registry = policy_registry
        self._env_module_registry = env_module_registry

    def compile(
        self,
        spec: ExperimentSpec,
        entities: Iterable[Entity],
    ) -> ExecutionPlan:
        if not isinstance(spec, ExperimentSpec):
            raise RuntimeAssemblyError("spec must be an ExperimentSpec")
        if spec.schema_version != 2:
            raise RuntimeAssemblyError("routed execution requires schema version 2")

        entity_registry = EntityRegistry(entities)
        policies_by_type: dict[str, list[BoundPolicy]] = {}
        seen_policy_objects: set[int] = set()
        for binding in spec.policy_bindings:
            factory = self._policy_registry.resolve(binding.policy_id)
            try:
                policy = factory(binding.config)
            except (TypeError, ValueError) as exc:
                raise RuntimeAssemblyError(
                    f"invalid policy binding {binding.binding_id}: {exc}"
                ) from exc
            if not isinstance(policy, Policy):
                raise RuntimeAssemblyError(
                    f"policy binding {binding.binding_id} factory must return a Policy"
                )
            if id(policy) in seen_policy_objects:
                raise RuntimeAssemblyError(
                    f"policy binding {binding.binding_id} returned a shared "
                    "policy instance"
                )
            seen_policy_objects.add(id(policy))
            policies_by_type.setdefault(binding.entity_type, []).append(
                BoundPolicy(
                    binding_id=binding.binding_id,
                    entity_type=binding.entity_type,
                    policy_id=binding.policy_id,
                    policy=policy,
                )
            )

        env_by_id: dict[str, BoundEnvModule] = {}
        seen_env_objects: set[int] = set()
        for module_spec in spec.env_modules:
            factory = self._env_module_registry.resolve(module_spec.module_type)
            try:
                module = factory(module_spec.config)
            except (TypeError, ValueError) as exc:
                raise RuntimeAssemblyError(
                    f"invalid env module {module_spec.module_id}: {exc}"
                ) from exc
            if not isinstance(module, EnvModule):
                raise RuntimeAssemblyError(
                    f"env module {module_spec.module_id} factory must return "
                    "an EnvModule"
                )
            if id(module) in seen_env_objects:
                raise RuntimeAssemblyError(
                    f"env module {module_spec.module_id} returned a shared "
                    "environment instance"
                )
            seen_env_objects.add(id(module))
            env_by_id[module_spec.module_id] = BoundEnvModule(
                module_id=module_spec.module_id,
                module_type=module_spec.module_type,
                module=module,
            )

        route_by_action: dict[str, str] = {}
        for route in spec.routes:
            if route.action_type in route_by_action:
                raise RuntimeAssemblyError(
                    f"duplicate compiled action_type: {route.action_type}"
                )
            if route.module_id not in env_by_id:
                raise RuntimeAssemblyError(
                    f"route references unknown module_id: {route.module_id}"
                )
            route_by_action[route.action_type] = route.module_id

        env_schedule: list[BoundEnvModule] = []
        for step in spec.schedule:
            try:
                env_schedule.append(env_by_id[step.module_id])
            except KeyError:
                raise RuntimeAssemblyError(
                    f"schedule references unknown module_id: {step.module_id}"
                ) from None

        return ExecutionPlan(
            schema_version=2,
            experiment_hash=spec.content_hash(),
            declared_seeds=spec.seeds,
            entities=entity_registry,
            policies_by_entity_type=MappingProxyType(
                {key: tuple(value) for key, value in policies_by_type.items()}
            ),
            env_modules_by_id=MappingProxyType(dict(env_by_id)),
            routes_in_spec_order=spec.routes,
            route_by_action_type=MappingProxyType(dict(route_by_action)),
            env_schedule=tuple(env_schedule),
        )
