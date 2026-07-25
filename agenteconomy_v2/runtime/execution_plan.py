from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType

from agenteconomy_v2.core.experiment_spec import EnvRouteSpec, ExperimentSpec
from agenteconomy_v2.entities.base import Entity
from agenteconomy_v2.envs.base import EnvModule
from agenteconomy_v2.policies.base import Policy
from agenteconomy_v2.runtime.errors import RuntimeAssemblyError
from agenteconomy_v2.runtime.invariants import InvariantChecker, InvariantRegistry
from agenteconomy_v2.runtime.metrics import MetricRegistry, MetricsCollector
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
    declared_entity_counts: Mapping[str, int] = MappingProxyType({})
    metrics_collector: MetricsCollector | None = None
    invariant_checker: InvariantChecker | None = None

    @property
    def metric_ids(self) -> tuple[str, ...]:
        if self.metrics_collector is None:
            return ()
        return self.metrics_collector.metric_ids

    @property
    def invariant_ids(self) -> tuple[str, ...]:
        if self.invariant_checker is None:
            return ()
        return self.invariant_checker.invariant_ids

    def __post_init__(self) -> None:
        for field_name in (
            "policies_by_entity_type",
            "env_modules_by_id",
            "route_by_action_type",
            "declared_entity_counts",
        ):
            # Always copy, never merely check. A MappingProxyType built over a
            # live dict is still a view of that dict, so accepting an existing
            # proxy would let plan topology drift from the experiment hash that
            # names it.
            object.__setattr__(
                self,
                field_name,
                MappingProxyType(dict(getattr(self, field_name))),
            )


class ExecutionPlanCompiler:
    def __init__(
        self,
        policy_registry: PolicyRegistry,
        env_module_registry: EnvModuleRegistry,
        metric_registry: MetricRegistry | None = None,
        invariant_registry: InvariantRegistry | None = None,
    ) -> None:
        if not isinstance(policy_registry, PolicyRegistry):
            raise TypeError("policy_registry must be a PolicyRegistry")
        if not isinstance(env_module_registry, EnvModuleRegistry):
            raise TypeError("env_module_registry must be an EnvModuleRegistry")
        if metric_registry is not None and not isinstance(
            metric_registry, MetricRegistry
        ):
            raise TypeError("metric_registry must be a MetricRegistry")
        if invariant_registry is not None and not isinstance(
            invariant_registry, InvariantRegistry
        ):
            raise TypeError("invariant_registry must be an InvariantRegistry")
        self._policy_registry = policy_registry
        self._env_module_registry = env_module_registry
        self._metric_registry = metric_registry
        self._invariant_registry = invariant_registry

    @staticmethod
    def _reconcile_population(
        spec: ExperimentSpec,
        entity_registry: EntityRegistry,
    ) -> Mapping[str, int]:
        """Compare declared counts with the entities actually supplied.

        Schema v1 and v2 declare only ``households``/``firms`` and are not
        reconciled, because those two integers cannot describe a roster that
        includes a bank or a government. From v3 the count table is the closed
        universe, so any disagreement is an assembly error: a declared type with
        no entities is as wrong as an entity of an undeclared type.
        """

        if spec.schema_version < 3:
            return MappingProxyType({})
        declared = dict(spec.population.counts)
        realized: dict[str, int] = {}
        for bound in entity_registry.bound_entities:
            realized[bound.entity_type] = realized.get(bound.entity_type, 0) + 1
        problems = []
        for entity_type in sorted(set(declared) | set(realized)):
            expected = declared.get(entity_type, 0)
            actual = realized.get(entity_type, 0)
            if expected != actual:
                problems.append(
                    f"{entity_type}: declared {expected} but {actual} supplied"
                )
        if problems:
            raise RuntimeAssemblyError(
                "population counts do not match supplied entities: "
                + "; ".join(problems)
            )
        return MappingProxyType(declared)

    def _build_metrics_collector(
        self,
        spec: ExperimentSpec,
    ) -> MetricsCollector | None:
        # Schema v1 and v2 validate metric IDs but define no metrics contract,
        # so their metric list stays inert unconditionally. Honouring it when a
        # registry happens to be present would change replay output for
        # already-valid v2 experiments depending on how the process was wired.
        if spec.schema_version < 3:
            return None
        if not spec.metrics:
            return None
        if self._metric_registry is None:
            raise RuntimeAssemblyError(
                "spec declares metrics but no metric registry was provided"
            )
        declarations = tuple(
            (metric_id, MappingProxyType({})) for metric_id in spec.metrics
        )
        return MetricsCollector(declarations, self._metric_registry)

    def _build_invariant_checker(
        self,
        spec: ExperimentSpec,
    ) -> InvariantChecker | None:
        if not spec.invariants:
            return None
        if self._invariant_registry is None:
            raise RuntimeAssemblyError(
                "spec declares invariants but no invariant registry was provided"
            )
        declared_metrics = frozenset(spec.metrics)
        declarations = []
        for invariant in spec.invariants:
            if invariant.scale_reference not in declared_metrics:
                raise RuntimeAssemblyError(
                    f"invariant {invariant.invariant_id} scale reference is not "
                    f"a declared metric: {invariant.scale_reference}"
                )
            declarations.append(
                (
                    invariant.invariant_id,
                    invariant.tolerance,
                    invariant.scale_reference,
                    MappingProxyType({}),
                )
            )
        return InvariantChecker(tuple(declarations), self._invariant_registry)

    def compile(
        self,
        spec: ExperimentSpec,
        entities: Iterable[Entity],
    ) -> ExecutionPlan:
        if not isinstance(spec, ExperimentSpec):
            raise RuntimeAssemblyError("spec must be an ExperimentSpec")
        if spec.schema_version not in ExperimentSpec.ROUTED_SCHEMA_VERSIONS:
            raise RuntimeAssemblyError(
                "routed execution requires schema version 2 or later"
            )

        entity_registry = EntityRegistry(entities)
        declared_counts = self._reconcile_population(spec, entity_registry)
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
            schema_version=spec.schema_version,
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
            declared_entity_counts=declared_counts,
            metrics_collector=self._build_metrics_collector(spec),
            invariant_checker=self._build_invariant_checker(spec),
        )
