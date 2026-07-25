from __future__ import annotations

from collections.abc import Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from agenteconomy_v2.actions.events import Event
from agenteconomy_v2.actions.proposals import ActionProposal
from agenteconomy_v2.core.experiment_spec import ExperimentSpec
from agenteconomy_v2.core.manifest import RunManifest
from agenteconomy_v2.entities.base import Entity
from agenteconomy_v2.envs.base import ClearingResult, EnvModule
from agenteconomy_v2.policies.base import Policy
from agenteconomy_v2.protocols.base import DecisionProtocol
from agenteconomy_v2.replay.event_store import EventStore
from agenteconomy_v2.runtime.context import (
    AggregateRuntimeContext,
    RuntimeContext,
)
from agenteconomy_v2.runtime.errors import RuntimeExecutionError
from agenteconomy_v2.runtime.execution_plan import BoundEnvModule, ExecutionPlan
from agenteconomy_v2.runtime.registries import BoundEntity


@dataclass
class StepResult:
    snapshot: dict[str, Any]
    metrics: Mapping[str, float] = MappingProxyType({})


def _runtime_identifier(value: Any, label: str) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise RuntimeExecutionError(
            f"{label} must be an exact nonempty string without outer whitespace"
        )
    return value


class Scheduler:
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        raise TypeError("use Scheduler.from_plan() or Scheduler.from_legacy()")

    @classmethod
    def from_legacy(
        cls,
        entities: Iterable[Entity],
        policies: Iterable[Policy],
        protocols: Iterable[DecisionProtocol],
        env_modules: Iterable[EnvModule],
        event_store: EventStore,
        decision_workers: int = 1,
    ) -> Scheduler:
        if decision_workers < 1:
            raise ValueError("decision_workers must be at least 1")

        scheduler = cls.__new__(cls)
        scheduler._mode = "legacy"
        scheduler.entities = list(entities)
        scheduler.policies = list(policies)
        scheduler.protocols = list(protocols)
        scheduler.env_modules = list(env_modules)
        scheduler.event_store = event_store
        scheduler.decision_workers = decision_workers

        if scheduler.decision_workers > 1:
            unsafe_policies = [
                type(policy).__name__
                for policy in scheduler.policies
                if not policy.parallel_safe
            ]
            if unsafe_policies:
                names = ", ".join(unsafe_policies)
                raise ValueError(
                    "decision_workers > 1 requires every policy to set "
                    f"parallel_safe = True; unsafe policies: {names}"
                )
        return scheduler

    @classmethod
    def from_plan(
        cls,
        plan: ExecutionPlan,
        manifest: RunManifest,
        event_store: EventStore,
        decision_workers: int = 1,
    ) -> Scheduler:
        if not isinstance(plan, ExecutionPlan):
            raise TypeError("plan must be an ExecutionPlan")
        if not isinstance(manifest, RunManifest):
            raise TypeError("manifest must be a RunManifest")
        if plan.schema_version not in ExperimentSpec.ROUTED_SCHEMA_VERSIONS:
            raise ValueError(
                "routed scheduler requires plan schema version 2 or later"
            )
        if manifest.experiment_hash != plan.experiment_hash:
            raise ValueError("manifest experiment hash does not match execution plan")
        if (
            type(manifest.root_seed) is not int
            or manifest.root_seed not in plan.declared_seeds
        ):
            raise ValueError("manifest root seed is not a declared seed")
        if type(decision_workers) is not int:
            raise TypeError("decision_workers must be an exact integer")
        if decision_workers < 1:
            raise ValueError("decision_workers must be at least 1")

        if decision_workers > 1:
            unsafe = [
                bound.binding_id
                for bindings in plan.policies_by_entity_type.values()
                for bound in bindings
                if bound.policy.parallel_safe is not True
            ]
            if unsafe:
                raise ValueError(
                    "decision_workers > 1 requires parallel_safe policies: "
                    + ", ".join(unsafe)
                )

        scheduler = cls.__new__(cls)
        scheduler._mode = "routed"
        scheduler.plan = plan
        scheduler.manifest = manifest
        scheduler.event_store = event_store
        scheduler.decision_workers = decision_workers
        # Last committed month's metrics. Policies read this rather than the
        # month in progress, so decision order stays unobservable and serial and
        # parallel execution remain byte-identical.
        scheduler._last_metrics = MappingProxyType({})
        return scheduler

    def _routed_context(self, month: int, scope: tuple[str, ...]) -> RuntimeContext:
        if self.plan.schema_version < 3:
            # Schema v2 gets the exact pre-v3 context object, so a v2 component
            # that reflects over it emits unchanged replay bytes.
            return RuntimeContext(
                run_id=self.manifest.run_id,
                experiment_hash=self.manifest.experiment_hash,
                root_seed=self.manifest.root_seed,
                month=month,
                scope=scope,
            )
        return AggregateRuntimeContext(
            run_id=self.manifest.run_id,
            experiment_hash=self.manifest.experiment_hash,
            root_seed=self.manifest.root_seed,
            month=month,
            scope=scope,
            entity_counts=self.plan.declared_entity_counts,
            last_metrics=self._last_metrics,
        )

    def _routed_decide_for_entity(
        self,
        bound_entity: BoundEntity,
        month: int,
    ) -> list[ActionProposal]:
        proposals: list[ActionProposal] = []
        bindings = self.plan.policies_by_entity_type.get(
            bound_entity.entity_type, ()
        )
        for bound in bindings:
            context = self._routed_context(
                month,
                ("policy", bound.binding_id, "entity", bound_entity.entity_id),
            )
            results = list(bound.policy.decide(bound_entity.entity, context))
            for proposal in results:
                self._validate_proposal(proposal, bound_entity, month, bound)
                proposals.append(proposal)
        return proposals

    def _validate_proposal(
        self,
        proposal: Any,
        bound_entity: BoundEntity,
        month: int,
        bound: Any,
    ) -> None:
        if not isinstance(proposal, ActionProposal):
            raise RuntimeExecutionError(
                f"policy binding {bound.binding_id} result must be an ActionProposal"
            )
        _runtime_identifier(
            proposal.proposal_id,
            f"policy binding {bound.binding_id} proposal_id",
        )
        _runtime_identifier(
            proposal.actor_id,
            f"proposal {proposal.proposal_id} actor_id",
        )
        _runtime_identifier(
            proposal.action_type,
            f"proposal {proposal.proposal_id} action_type",
        )
        if type(proposal.month) is not int:
            raise RuntimeExecutionError(
                f"proposal {proposal.proposal_id} month must be an exact integer"
            )
        if proposal.month != month:
            raise RuntimeExecutionError(
                f"proposal {proposal.proposal_id} month does not match the "
                "current month"
            )
        if proposal.actor_id != bound_entity.entity_id:
            raise RuntimeExecutionError(
                f"proposal {proposal.proposal_id} actor does not match entity "
                f"{bound_entity.entity_id}"
            )
        if proposal.action_type not in self.plan.route_by_action_type:
            raise RuntimeExecutionError(
                f"proposal {proposal.proposal_id} has no route for action_type: "
                f"{proposal.action_type}"
            )

    def _routed_collect_proposals(self, month: int) -> list[ActionProposal]:
        bound_entities = self.plan.entities.bound_entities
        if self.decision_workers == 1:
            entity_results = [
                (index, self._routed_decide_for_entity(bound_entity, month))
                for index, bound_entity in enumerate(bound_entities)
            ]
        else:
            with ThreadPoolExecutor(max_workers=self.decision_workers) as executor:
                futures = [
                    (
                        index,
                        executor.submit(
                            self._routed_decide_for_entity,
                            bound_entity,
                            month,
                        ),
                    )
                    for index, bound_entity in enumerate(bound_entities)
                ]
                entity_results = [
                    (index, future.result()) for index, future in futures
                ]

        proposals: list[ActionProposal] = []
        seen_proposal_ids: set[str] = set()
        for _, entity_proposals in sorted(
            entity_results, key=lambda result: result[0]
        ):
            for proposal in entity_proposals:
                if proposal.proposal_id in seen_proposal_ids:
                    raise RuntimeExecutionError(
                        f"duplicate proposal_id: {proposal.proposal_id}"
                    )
                seen_proposal_ids.add(proposal.proposal_id)
                proposals.append(proposal)
        return proposals

    def _validate_clearing_result(
        self,
        bound: BoundEnvModule,
        result: Any,
        month: int,
    ) -> None:
        if not isinstance(result, ClearingResult):
            raise RuntimeExecutionError(
                f"env module {bound.module_id} result must be a ClearingResult"
            )
        if type(result.snapshot_delta) is not dict:
            raise RuntimeExecutionError(
                f"env module {bound.module_id} snapshot_delta must be a dict"
            )
        if type(result.events) is not list:
            raise RuntimeExecutionError(
                f"env module {bound.module_id} events must be a list"
            )
        for event in result.events:
            if not isinstance(event, Event):
                raise RuntimeExecutionError(
                    f"env module {bound.module_id} event must be an Event"
                )
            _runtime_identifier(
                event.event_id,
                f"env module {bound.module_id} event_id",
            )
            _runtime_identifier(
                event.event_type,
                f"event {event.event_id} event_type",
            )
            if type(event.month) is not int:
                raise RuntimeExecutionError(
                    f"event month must be an exact integer: {event.event_id}"
                )
            if event.month != month:
                raise RuntimeExecutionError(
                    f"event {event.event_id} month does not match the current month"
                )

    def _step_routed(self, month: int) -> StepResult:
        if type(month) is not int:
            raise RuntimeExecutionError("month must be an exact integer")
        if month < 1:
            raise RuntimeExecutionError("month must be at least 1")

        proposals = self._routed_collect_proposals(month)

        buckets: dict[str, list[ActionProposal]] = {
            module_id: [] for module_id in self.plan.env_modules_by_id
        }
        for proposal in proposals:
            module_id = self.plan.route_by_action_type[proposal.action_type]
            buckets[module_id].append(proposal)

        cleared: list[tuple[BoundEnvModule, ClearingResult]] = []
        for bound in self.plan.env_schedule:
            context = self._routed_context(month, ("env", bound.module_id))
            cleared.append(
                (bound, bound.module.clear(buckets[bound.module_id], context))
            )

        snapshot: dict[str, Any] = {}
        snapshot_owner: dict[str, str] = {}
        seen_event_ids: set[str] = set()
        for bound, result in cleared:
            self._validate_clearing_result(bound, result, month)
            for event in result.events:
                if event.event_id in seen_event_ids:
                    raise RuntimeExecutionError(
                        f"duplicate event_id: {event.event_id}"
                    )
                seen_event_ids.add(event.event_id)
            for key in result.snapshot_delta:
                if key in snapshot_owner:
                    raise RuntimeExecutionError(
                        f"snapshot key owned by multiple modules: {key}"
                    )
                snapshot_owner[key] = bound.module_id
            snapshot.update(result.snapshot_delta)

        metrics: Mapping[str, float] = MappingProxyType({})
        if self.plan.metrics_collector is not None:
            metrics = self.plan.metrics_collector.collect(
                snapshot=snapshot,
                previous_metrics=self._last_metrics,
                context=self._routed_context(month, ("metrics",)),
            ).values

        if self.plan.invariant_checker is not None:
            self.plan.invariant_checker.check(
                snapshot=snapshot,
                metrics=metrics,
                context=self._routed_context(month, ("invariant",)),
            )

        for _, result in cleared:
            for event in result.events:
                self.event_store.append_event(event)

        self.event_store.write_snapshot(month, snapshot)
        if self.plan.metrics_collector is not None:
            self.event_store.write_metrics(month, dict(metrics))
        self._last_metrics = metrics
        return StepResult(snapshot=snapshot, metrics=metrics)

    def _legacy_decide_for_entity(
        self,
        entity: Entity,
        context: Mapping[str, Any],
    ) -> list[ActionProposal]:
        proposals: list[ActionProposal] = []
        for policy in self.policies:
            proposals.extend(policy.decide(entity, context))
        return proposals

    def _legacy_collect_proposals(
        self,
        context: Mapping[str, Any],
    ) -> list[ActionProposal]:
        if self.decision_workers == 1:
            entity_results = [
                (
                    entity.entity_id,
                    index,
                    self._legacy_decide_for_entity(entity, dict(context)),
                )
                for index, entity in enumerate(self.entities)
            ]
        else:
            with ThreadPoolExecutor(max_workers=self.decision_workers) as executor:
                futures = [
                    (
                        entity.entity_id,
                        index,
                        executor.submit(
                            self._legacy_decide_for_entity,
                            entity,
                            dict(context),
                        ),
                    )
                    for index, entity in enumerate(self.entities)
                ]
                entity_results = [
                    (entity_id, index, future.result())
                    for entity_id, index, future in futures
                ]

        proposals: list[ActionProposal] = []
        for _, _, entity_proposals in sorted(
            entity_results, key=lambda result: (result[0], result[1])
        ):
            proposals.extend(entity_proposals)
        return proposals

    def step(self, month: int) -> StepResult:
        if self._mode == "legacy":
            return self._step_legacy(month)
        return self._step_routed(month)

    def _step_legacy(self, month: int) -> StepResult:
        context: dict[str, Any] = {"month": month}
        proposals = self._legacy_collect_proposals(context)

        for protocol in self.protocols:
            proposals = list(protocol.run(proposals, context))

        clearing_results = [
            module.clear(proposals, context) for module in self.env_modules
        ]

        snapshot: dict[str, Any] = {}
        for result in clearing_results:
            for event in result.events:
                self.event_store.append_event(event)
            snapshot.update(result.snapshot_delta)

        self.event_store.write_snapshot(month, snapshot)
        return StepResult(snapshot=snapshot)
