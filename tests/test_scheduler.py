import json
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from types import MappingProxyType

from agenteconomy_v2.actions.events import Event
from agenteconomy_v2.actions.proposals import ActionProposal
from agenteconomy_v2.core.experiment_spec import ExperimentSpec
from agenteconomy_v2.core.manifest import RunManifest
from agenteconomy_v2.entities.base import Entity
from agenteconomy_v2.envs.base import ClearingResult, EnvModule
from agenteconomy_v2.policies.base import Policy
from agenteconomy_v2.protocols.base import DecisionProtocol
from agenteconomy_v2.replay.event_store import EventStore
from agenteconomy_v2.runtime.errors import RuntimeExecutionError
from agenteconomy_v2.runtime.execution_plan import ExecutionPlanCompiler
from agenteconomy_v2.runtime.registries import (
    EnvModuleRegistration,
    EnvModuleRegistry,
    PolicyRegistration,
    PolicyRegistry,
)
from agenteconomy_v2.scheduler.scheduler import Scheduler
from tests.test_experiment_spec import _valid_v2_data


class FixedPolicy(Policy):
    parallel_safe = True

    def decide(self, entity, context):
        return [
            ActionProposal(
                proposal_id=f"p-{entity.entity_id}",
                month=context["month"],
                actor_id=entity.entity_id,
                action_type="test_action",
                payload={"value": 1},
            )
        ]


class IncrementProtocol(DecisionProtocol):
    def run(self, proposals, context):
        return [
            ActionProposal(
                proposal_id=proposal.proposal_id,
                month=proposal.month,
                actor_id=proposal.actor_id,
                action_type=proposal.action_type,
                payload={"value": proposal.payload["value"] + 1},
            )
            for proposal in proposals
        ]


class CountingEnv(EnvModule):
    def clear(self, proposals, context):
        events = [
            Event(
                event_id=f"e-{proposal.proposal_id}",
                month=context["month"],
                event_type="accepted",
                payload={
                    "actor_id": proposal.actor_id,
                    "value": proposal.payload["value"],
                },
            )
            for proposal in proposals
        ]
        return ClearingResult(events=events, snapshot_delta={"accepted": len(events)})


class RaisingEnv(EnvModule):
    def clear(self, proposals, context):
        raise RuntimeError("clearing failed")


class UnsafePolicy(Policy):
    def decide(self, entity, context):
        return []


class BarrierPolicy(Policy):
    parallel_safe = True

    def __init__(self, barrier):
        self.barrier = barrier
        self.context_ids = set()
        self.thread_ids = set()
        self.lock = threading.Lock()

    def decide(self, entity, context):
        with self.lock:
            self.context_ids.add(id(context))
            self.thread_ids.add(threading.get_ident())
        self.barrier.wait(timeout=2)
        return FixedPolicy().decide(entity, context)


class RaisingPolicy(Policy):
    parallel_safe = True

    def decide(self, entity, context):
        raise RuntimeError("decision failed")


class LabeledPolicy(Policy):
    parallel_safe = True

    def __init__(self, label):
        self.label = label

    def decide(self, entity, context):
        ordinal = entity.state["ordinal"]
        return [
            ActionProposal(
                proposal_id=f"p-{ordinal}-{self.label}-{index}",
                month=context["month"],
                actor_id=entity.entity_id,
                action_type="test_action",
                payload={"value": 1},
            )
            for index in range(2)
        ]


class RoutedPolicy(Policy):
    parallel_safe = True

    def __init__(self, action_type, label, calls):
        self.action_type = action_type
        self.label = label
        self.calls = calls

    def decide(self, entity, context):
        self.calls.append((self.label, entity.entity_id, context.scope))
        return [
            ActionProposal(
                proposal_id=f"p-{entity.entity_id}-{self.label}",
                month=context.month,
                actor_id=entity.entity_id,
                action_type=self.action_type,
                payload={"label": self.label},
            )
        ]


class RoutedEnv(EnvModule):
    def __init__(self, module_id, calls):
        self.module_id = module_id
        self.calls = calls

    def clear(self, proposals, context):
        self.calls.append(
            (
                self.module_id,
                [proposal.proposal_id for proposal in proposals],
                context.scope,
            )
        )
        return ClearingResult(
            events=[
                Event(
                    event_id=f"e-{self.module_id}-{index}",
                    month=context.month,
                    event_type=f"{self.module_id}.cleared",
                    payload={"proposal_id": proposal.proposal_id},
                )
                for index, proposal in enumerate(proposals)
            ],
            snapshot_delta={f"{self.module_id}.count": len(proposals)},
        )


class EmittingPolicy(Policy):
    parallel_safe = True

    def __init__(self, results):
        self.results = results

    def decide(self, entity, context):
        return list(self.results)


class RecordingPolicy(Policy):
    parallel_safe = True

    def __init__(self, action_type, label, records):
        self.action_type = action_type
        self.label = label
        self.records = records
        self.lock = threading.Lock()

    def decide(self, entity, context):
        generator = context.rng("decision")
        values = [generator.random() for _ in range(4)]
        with self.lock:
            self.records.append(
                {
                    "context": context,
                    "scope": context.scope,
                    "values": values,
                }
            )
        return [
            ActionProposal(
                proposal_id=f"p-{entity.entity_id}-{self.label}",
                month=context.month,
                actor_id=entity.entity_id,
                action_type=self.action_type,
                payload={"label": self.label},
            )
        ]


class UnsafeRoutedPolicy(Policy):
    def decide(self, entity, context):
        return []


class TruthyParallelPolicy(Policy):
    def __init__(self, parallel_safe):
        self.parallel_safe = parallel_safe

    def decide(self, entity, context):
        return []


class FixedResultEnv(EnvModule):
    def __init__(self, result, module_id=None, clear_order=None):
        self.result = result
        self.module_id = module_id
        self.clear_order = clear_order

    def clear(self, proposals, context):
        if self.clear_order is not None:
            self.clear_order.append(self.module_id)
        return self.result


def _routed_plan_data(omit_audit_proposal=False):
    data = _valid_v2_data()
    data["policy_bindings"] = [
        {
            "binding_id": "household.consume",
            "entity_type": "household",
            "policy_id": "routed_policy",
            "config": {"action_type": "buy_goods", "label": "consume"},
        }
    ]
    if not omit_audit_proposal:
        data["policy_bindings"].append(
            {
                "binding_id": "firm.invest",
                "entity_type": "firm",
                "policy_id": "routed_policy",
                "config": {"action_type": "audit_firm", "label": "invest"},
            }
        )
    data["env_modules"] = [
        {
            "module_id": "goods",
            "module_type": "routed_env",
            "config": {"module_id": "goods"},
        },
        {
            "module_id": "audit",
            "module_type": "routed_env",
            "config": {"module_id": "audit"},
        },
    ]
    data["routes"] = [
        {"action_type": "audit_firm", "module_id": "audit"},
        {"action_type": "buy_goods", "module_id": "goods"},
    ]
    data["schedule"] = [
        {"type": "env", "module_id": "goods"},
        {"type": "env", "module_id": "audit"},
    ]
    return data


def make_routed_plan(
    omit_audit_proposal=False,
    policy_factory=None,
    env_factory=None,
):
    data = _routed_plan_data(omit_audit_proposal=omit_audit_proposal)
    spec = ExperimentSpec.from_dict(data)
    policy_calls = []
    env_calls = []
    compiler = ExecutionPlanCompiler(
        PolicyRegistry(
            [
                PolicyRegistration(
                    "routed_policy",
                    policy_factory
                    or (
                        lambda config: RoutedPolicy(
                            config["action_type"],
                            config["label"],
                            policy_calls,
                        )
                    ),
                )
            ]
        ),
        EnvModuleRegistry(
            [
                EnvModuleRegistration(
                    "routed_env",
                    env_factory
                    or (lambda config: RoutedEnv(config["module_id"], env_calls)),
                )
            ]
        ),
    )
    plan = compiler.compile(
        spec,
        [
            Entity("h1", "household", {}),
            Entity("f1", "firm", {}),
        ],
    )
    manifest = RunManifest.for_experiment(
        spec,
        run_id="run-routed-1",
        root_seed=12345,
    )
    return plan, manifest, policy_calls, env_calls


class SchedulerTest(unittest.TestCase):
    def test_scheduler_records_events_and_snapshot(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            scheduler = Scheduler.from_legacy(
                entities=[Entity(entity_id="h1", entity_type="household", state={})],
                policies=[FixedPolicy()],
                protocols=[IncrementProtocol()],
                env_modules=[CountingEnv()],
                event_store=EventStore(Path(temp_dir)),
            )

            result = scheduler.step(month=1)

            self.assertEqual(result.snapshot["accepted"], 1)
            self.assertTrue((Path(temp_dir) / "events" / "month_0001.jsonl").exists())
            self.assertTrue((Path(temp_dir) / "snapshots" / "month_0001.json").exists())

    def test_protocol_transforms_proposals_before_environment_clearing(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            scheduler = Scheduler.from_legacy(
                entities=[Entity(entity_id="h1", entity_type="household", state={})],
                policies=[FixedPolicy()],
                protocols=[IncrementProtocol()],
                env_modules=[CountingEnv()],
                event_store=EventStore(Path(temp_dir)),
            )

            scheduler.step(month=1)

            event_path = Path(temp_dir) / "events" / "month_0001.jsonl"
            self.assertIn('"value": 2', event_path.read_text())

    def test_parallel_decisions_keep_deterministic_event_order(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            scheduler = Scheduler.from_legacy(
                entities=[
                    Entity(entity_id="h2", entity_type="household", state={}),
                    Entity(entity_id="h1", entity_type="household", state={}),
                ],
                policies=[FixedPolicy()],
                protocols=[IncrementProtocol()],
                env_modules=[CountingEnv()],
                event_store=EventStore(Path(temp_dir)),
                decision_workers=2,
            )
            scheduler.step(month=1)
            event_path = Path(temp_dir) / "events" / "month_0001.jsonl"
            events = [json.loads(line) for line in event_path.read_text().splitlines()]
            self.assertEqual(
                [event["payload"]["actor_id"] for event in events],
                ["h1", "h2"],
            )

    def test_serial_and_parallel_decisions_have_identical_event_order(self):
        with (
            tempfile.TemporaryDirectory() as serial_dir,
            tempfile.TemporaryDirectory() as parallel_dir,
        ):
            entities = [
                Entity(entity_id="h2", entity_type="household", state={}),
                Entity(entity_id="h1", entity_type="household", state={}),
            ]
            for root_dir, decision_workers in ((serial_dir, 1), (parallel_dir, 2)):
                Scheduler.from_legacy(
                    entities=entities,
                    policies=[FixedPolicy()],
                    protocols=[IncrementProtocol()],
                    env_modules=[CountingEnv()],
                    event_store=EventStore(Path(root_dir)),
                    decision_workers=decision_workers,
                ).step(month=1)

            serial_events = (
                Path(serial_dir) / "events" / "month_0001.jsonl"
            ).read_text()
            parallel_events = (
                Path(parallel_dir) / "events" / "month_0001.jsonl"
            ).read_text()
            self.assertEqual(serial_events, parallel_events)

    def test_parallel_decisions_reject_policy_without_explicit_opt_in(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            with self.assertRaisesRegex(ValueError, "parallel_safe"):
                Scheduler.from_legacy(
                    entities=[Entity(entity_id="h1", entity_type="household")],
                    policies=[UnsafePolicy()],
                    protocols=[],
                    env_modules=[],
                    event_store=EventStore(Path(temp_dir)),
                    decision_workers=2,
                )

    def test_parallel_decisions_overlap_and_receive_isolated_contexts(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            policy = BarrierPolicy(threading.Barrier(2))
            Scheduler.from_legacy(
                entities=[
                    Entity(entity_id="h2", entity_type="household"),
                    Entity(entity_id="h1", entity_type="household"),
                ],
                policies=[policy],
                protocols=[],
                env_modules=[CountingEnv()],
                event_store=EventStore(Path(temp_dir)),
                decision_workers=2,
            ).step(month=1)

            self.assertEqual(len(policy.thread_ids), 2)
            self.assertEqual(len(policy.context_ids), 2)

    def test_parallel_decision_exception_propagates_without_replay_writes(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root_dir = Path(temp_dir)
            scheduler = Scheduler.from_legacy(
                entities=[
                    Entity(entity_id="h2", entity_type="household"),
                    Entity(entity_id="h1", entity_type="household"),
                ],
                policies=[RaisingPolicy()],
                protocols=[],
                env_modules=[CountingEnv()],
                event_store=EventStore(root_dir),
                decision_workers=2,
            )

            with self.assertRaisesRegex(RuntimeError, "decision failed"):
                scheduler.step(month=1)

            self.assertFalse((root_dir / "events").exists())
            self.assertFalse((root_dir / "snapshots").exists())

    def test_environment_exception_propagates_without_replay_writes(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root_dir = Path(temp_dir)
            scheduler = Scheduler.from_legacy(
                entities=[Entity(entity_id="h1", entity_type="household")],
                policies=[FixedPolicy()],
                protocols=[],
                env_modules=[CountingEnv(), RaisingEnv()],
                event_store=EventStore(root_dir),
            )

            with self.assertRaisesRegex(RuntimeError, "clearing failed"):
                scheduler.step(month=1)

            self.assertFalse((root_dir / "events").exists())
            self.assertFalse((root_dir / "snapshots").exists())

    def test_duplicate_entity_ids_keep_entity_policy_and_proposal_order(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            scheduler = Scheduler.from_legacy(
                entities=[
                    Entity(
                        entity_id="h1",
                        entity_type="household",
                        state={"ordinal": 0},
                    ),
                    Entity(
                        entity_id="h1",
                        entity_type="household",
                        state={"ordinal": 1},
                    ),
                ],
                policies=[LabeledPolicy("a"), LabeledPolicy("b")],
                protocols=[],
                env_modules=[CountingEnv()],
                event_store=EventStore(Path(temp_dir)),
                decision_workers=2,
            )

            scheduler.step(month=1)

            event_path = Path(temp_dir) / "events" / "month_0001.jsonl"
            events = [json.loads(line) for line in event_path.read_text().splitlines()]
            self.assertEqual(
                [event["event_id"] for event in events],
                [
                    "e-p-0-a-0",
                    "e-p-0-a-1",
                    "e-p-0-b-0",
                    "e-p-0-b-1",
                    "e-p-1-a-0",
                    "e-p-1-a-1",
                    "e-p-1-b-0",
                    "e-p-1-b-1",
                ],
            )

    def test_scheduler_requires_an_explicit_construction_mode(self):
        with self.assertRaisesRegex(
            TypeError,
            r"use Scheduler\.from_plan\(\) or Scheduler\.from_legacy\(\)",
        ):
            Scheduler()

    def test_from_plan_validates_manifest_seed_hash_and_worker_count(self):
        plan, manifest, _, _ = make_routed_plan()
        with tempfile.TemporaryDirectory() as temp_dir:
            store = EventStore(Path(temp_dir))
            bad_hash = replace(manifest, experiment_hash="wrong")
            with self.assertRaisesRegex(ValueError, "experiment hash"):
                Scheduler.from_plan(plan, bad_hash, store)
            bad_seed = replace(manifest, root_seed=777)
            with self.assertRaisesRegex(ValueError, "declared seed"):
                Scheduler.from_plan(plan, bad_seed, store)
            for workers in (0, True, 1.0):
                with self.subTest(workers=workers):
                    with self.assertRaises((TypeError, ValueError)):
                        Scheduler.from_plan(plan, manifest, store, workers)
            with self.assertRaises(TypeError):
                Scheduler.from_plan(object(), manifest, store)
            with self.assertRaises(TypeError):
                Scheduler.from_plan(plan, object(), store)

    def test_routed_scheduler_runs_only_matching_policies_and_uses_schedule_order(self):
        plan, manifest, policy_calls, env_calls = make_routed_plan()
        with tempfile.TemporaryDirectory() as temp_dir:
            result = Scheduler.from_plan(
                plan,
                manifest,
                EventStore(Path(temp_dir)),
            ).step(1)

        self.assertEqual(
            [(label, entity_id) for label, entity_id, _ in policy_calls],
            [("invest", "f1"), ("consume", "h1")],
        )
        self.assertEqual(
            [module_id for module_id, _, _ in env_calls], ["goods", "audit"]
        )
        self.assertEqual(env_calls[0][1], ["p-h1-consume"])
        self.assertEqual(env_calls[1][1], ["p-f1-invest"])
        self.assertEqual(result.snapshot, {"goods.count": 1, "audit.count": 1})

    def test_scheduled_environment_with_no_proposals_is_called_once(self):
        plan, manifest, _, env_calls = make_routed_plan(omit_audit_proposal=True)
        with tempfile.TemporaryDirectory() as temp_dir:
            Scheduler.from_plan(plan, manifest, EventStore(Path(temp_dir))).step(1)

        self.assertEqual(env_calls[1][0], "audit")
        self.assertEqual(env_calls[1][1], [])

    def assert_no_replay_writes(self, temp_dir):
        self.assertFalse((Path(temp_dir) / "events").exists())
        self.assertFalse((Path(temp_dir) / "snapshots").exists())

    def test_invalid_proposals_fail_closed_before_any_environment_call(self):
        invalid_proposals = (
            (object(), "must be an ActionProposal"),
            (ActionProposal("", 1, "h1", "buy_goods", {}), "proposal_id"),
            (ActionProposal("p1", True, "h1", "buy_goods", {}), "month"),
            (ActionProposal("p1", 2, "h1", "buy_goods", {}), "current month"),
            (ActionProposal("p1", 1, "h2", "buy_goods", {}), "actor"),
            (ActionProposal("p1", 1, "h1", "", {}), "action_type"),
            (ActionProposal("p1", 1, "h1", "unrouted", {}), "no route"),
        )
        for proposal, fragment in invalid_proposals:
            with self.subTest(fragment=fragment):
                env_calls = []
                plan, manifest, _, _ = make_routed_plan(
                    omit_audit_proposal=True,
                    policy_factory=lambda config: EmittingPolicy([proposal]),
                    env_factory=lambda config: RoutedEnv(
                        config["module_id"], env_calls
                    ),
                )
                with tempfile.TemporaryDirectory() as temp_dir:
                    scheduler = Scheduler.from_plan(
                        plan, manifest, EventStore(Path(temp_dir))
                    )
                    with self.assertRaisesRegex(RuntimeExecutionError, fragment):
                        scheduler.step(1)
                    self.assertEqual(env_calls, [])
                    self.assert_no_replay_writes(temp_dir)

    def test_duplicate_proposal_ids_fail_closed_before_environment_calls(self):
        env_calls = []
        data = _routed_plan_data()
        data["policy_bindings"][1] = {
            "binding_id": "household.duplicate",
            "entity_type": "household",
            "policy_id": "routed_policy",
            "config": {"action_type": "buy_goods", "label": "duplicate"},
        }
        spec = ExperimentSpec.from_dict(data)
        compiler = ExecutionPlanCompiler(
            PolicyRegistry(
                [
                    PolicyRegistration(
                        "routed_policy",
                        lambda config: EmittingPolicy(
                            [
                                ActionProposal(
                                    proposal_id="p1",
                                    month=1,
                                    actor_id="h1",
                                    action_type="buy_goods",
                                    payload={},
                                )
                            ]
                        ),
                    )
                ]
            ),
            EnvModuleRegistry(
                [
                    EnvModuleRegistration(
                        "routed_env",
                        lambda config: RoutedEnv(config["module_id"], env_calls),
                    )
                ]
            ),
        )
        plan = compiler.compile(spec, [Entity("h1", "household", {})])
        manifest = RunManifest.for_experiment(
            spec, run_id="run-dup", root_seed=12345
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            scheduler = Scheduler.from_plan(
                plan, manifest, EventStore(Path(temp_dir))
            )
            with self.assertRaisesRegex(
                RuntimeExecutionError, "duplicate proposal_id: p1"
            ):
                scheduler.step(1)
            self.assertEqual(env_calls, [])
            self.assert_no_replay_writes(temp_dir)

    def test_invalid_clearing_results_fail_closed_before_replay_writes(self):
        invalid_results = (
            (object(), "must be a ClearingResult"),
            (ClearingResult(events=[object()]), "must be an Event"),
            (ClearingResult(events=[Event("", 1, "cleared", {})]), "event_id"),
            (ClearingResult(events=[Event("e1", True, "cleared", {})]), "event month"),
            (ClearingResult(events=[Event("e1", 2, "cleared", {})]), "current month"),
            (ClearingResult(events=[Event("e1", 1, "", {})]), "event_type"),
            (ClearingResult(snapshot_delta=MappingProxyType({})), "snapshot_delta"),
        )
        for result, fragment in invalid_results:
            with self.subTest(fragment=fragment):
                plan, manifest, _, _ = make_routed_plan(
                    omit_audit_proposal=True,
                    env_factory=lambda config: FixedResultEnv(result),
                )
                with tempfile.TemporaryDirectory() as temp_dir:
                    scheduler = Scheduler.from_plan(
                        plan, manifest, EventStore(Path(temp_dir))
                    )
                    with self.assertRaisesRegex(RuntimeExecutionError, fragment):
                        scheduler.step(1)
                    self.assert_no_replay_writes(temp_dir)

    def test_single_pass_event_iterables_are_rejected_before_replay_writes(self):
        plan, manifest, _, _ = make_routed_plan(
            omit_audit_proposal=True,
            env_factory=lambda config: FixedResultEnv(
                ClearingResult(
                    events=(Event(f"e{index}", 1, "cleared", {}) for index in range(2))
                )
            ),
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            scheduler = Scheduler.from_plan(
                plan, manifest, EventStore(Path(temp_dir))
            )
            with self.assertRaisesRegex(
                RuntimeExecutionError, "events must be a list"
            ):
                scheduler.step(1)
            self.assert_no_replay_writes(temp_dir)

    def test_duplicate_event_ids_across_modules_fail_closed(self):
        plan, manifest, _, _ = make_routed_plan(
            omit_audit_proposal=True,
            env_factory=lambda config: FixedResultEnv(
                ClearingResult(events=[Event("e1", 1, "cleared", {})])
            ),
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            scheduler = Scheduler.from_plan(
                plan, manifest, EventStore(Path(temp_dir))
            )
            with self.assertRaisesRegex(
                RuntimeExecutionError, "duplicate event_id: e1"
            ):
                scheduler.step(1)
            self.assert_no_replay_writes(temp_dir)

    def test_overlapping_snapshot_keys_fail_closed_after_all_clear_calls(self):
        clear_order = []
        counter = [0]

        def env_factory(config):
            counter[0] += 1
            value = counter[0]
            return FixedResultEnv(
                ClearingResult(snapshot_delta={"balance": value}),
                module_id=config["module_id"],
                clear_order=clear_order,
            )

        plan, manifest, _, _ = make_routed_plan(
            omit_audit_proposal=True,
            env_factory=env_factory,
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            scheduler = Scheduler.from_plan(
                plan, manifest, EventStore(Path(temp_dir))
            )
            with self.assertRaisesRegex(
                RuntimeExecutionError,
                "snapshot key owned by multiple modules: balance",
            ):
                scheduler.step(1)
            self.assertEqual(clear_order, ["goods", "audit"])
            self.assert_no_replay_writes(temp_dir)

    def test_routed_component_exceptions_propagate_without_replay_writes(self):
        for factory_kwargs, error_type in (
            ({"policy_factory": lambda config: RaisingPolicy()}, RuntimeError),
            ({"env_factory": lambda config: RaisingEnv()}, RuntimeError),
        ):
            with self.subTest(factory_kwargs=tuple(factory_kwargs)):
                plan, manifest, _, _ = make_routed_plan(
                    omit_audit_proposal=True,
                    **factory_kwargs,
                )
                with tempfile.TemporaryDirectory() as temp_dir:
                    scheduler = Scheduler.from_plan(
                        plan, manifest, EventStore(Path(temp_dir))
                    )
                    with self.assertRaises(error_type):
                        scheduler.step(1)
                    self.assert_no_replay_writes(temp_dir)

    def test_routed_serial_and_parallel_replay_bytes_match(self):
        with tempfile.TemporaryDirectory() as serial_dir:
            with tempfile.TemporaryDirectory() as parallel_dir:
                serial_plan, serial_manifest, _, _ = make_routed_plan()
                Scheduler.from_plan(
                    serial_plan,
                    serial_manifest,
                    EventStore(Path(serial_dir)),
                    1,
                ).step(1)

                parallel_plan, parallel_manifest, _, _ = make_routed_plan()
                Scheduler.from_plan(
                    parallel_plan,
                    parallel_manifest,
                    EventStore(Path(parallel_dir)),
                    2,
                ).step(1)

                serial_events = (
                    Path(serial_dir) / "events" / "month_0001.jsonl"
                ).read_bytes()
                parallel_events = (
                    Path(parallel_dir) / "events" / "month_0001.jsonl"
                ).read_bytes()
                serial_snapshot = (
                    Path(serial_dir) / "snapshots" / "month_0001.json"
                ).read_bytes()
                parallel_snapshot = (
                    Path(parallel_dir) / "snapshots" / "month_0001.json"
                ).read_bytes()

                self.assertEqual(serial_events, parallel_events)
                self.assertEqual(serial_snapshot, parallel_snapshot)

    def test_routed_contexts_are_scoped_fresh_and_rng_deterministic(self):
        def run(workers):
            records = []
            observed_env_calls = []
            plan, manifest, _, _ = make_routed_plan(
                policy_factory=lambda config: RecordingPolicy(
                    config["action_type"], config["label"], records
                ),
                env_factory=lambda config: RoutedEnv(
                    config["module_id"], observed_env_calls
                ),
            )
            with tempfile.TemporaryDirectory() as temp_dir:
                Scheduler.from_plan(
                    plan, manifest, EventStore(Path(temp_dir)), workers
                ).step(1)
            return records, observed_env_calls

        serial_records, serial_env_calls = run(1)
        parallel_records, _ = run(2)

        self.assertEqual(len(serial_records), 2)
        self.assertEqual(
            len({id(record["context"]) for record in serial_records}),
            2,
        )
        self.assertEqual(
            sorted(record["scope"] for record in serial_records),
            [
                ("policy", "firm.invest", "entity", "f1"),
                ("policy", "household.consume", "entity", "h1"),
            ],
        )
        self.assertEqual(
            sorted(scope for _, _, scope in serial_env_calls),
            [("env", "audit"), ("env", "goods")],
        )

        serial_by_scope = {
            record["scope"]: record["values"] for record in serial_records
        }
        parallel_by_scope = {
            record["scope"]: record["values"] for record in parallel_records
        }
        self.assertEqual(serial_by_scope, parallel_by_scope)
        distinct_sequences = {
            tuple(record["values"]) for record in serial_records
        }
        self.assertEqual(len(distinct_sequences), 2)

    def test_routed_parallel_workers_require_exact_true_parallel_safe(self):
        for unsafe_value in (1, "yes", None, 0):
            with self.subTest(unsafe_value=unsafe_value):
                plan, manifest, _, _ = make_routed_plan(
                    policy_factory=lambda config: TruthyParallelPolicy(unsafe_value),
                )
                with tempfile.TemporaryDirectory() as temp_dir:
                    with self.assertRaisesRegex(
                        ValueError, "parallel_safe policies: "
                    ):
                        Scheduler.from_plan(
                            plan, manifest, EventStore(Path(temp_dir)), 2
                        )
                    self.assert_no_replay_writes(temp_dir)

    def test_routed_parallel_workers_reject_unsafe_binding(self):
        plan, manifest, _, _ = make_routed_plan(
            policy_factory=lambda config: UnsafeRoutedPolicy(),
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            with self.assertRaisesRegex(
                ValueError,
                "parallel_safe policies: ",
            ) as caught:
                Scheduler.from_plan(plan, manifest, EventStore(Path(temp_dir)), 2)
            message = str(caught.exception)
            self.assertIn("household.consume", message)
            self.assertIn("firm.invest", message)
            self.assert_no_replay_writes(temp_dir)

    def test_routed_execution_uses_compiled_entity_identity(self):
        plan, manifest, policy_calls, env_calls = make_routed_plan()
        plan.entities.by_id["f1"].entity_type = "household"

        with tempfile.TemporaryDirectory() as temp_dir:
            result = Scheduler.from_plan(
                plan, manifest, EventStore(Path(temp_dir))
            ).step(1)

        self.assertEqual(
            [(label, entity_id) for label, entity_id, _ in policy_calls],
            [("invest", "f1"), ("consume", "h1")],
        )
        self.assertEqual(
            [scope for _, _, scope in policy_calls],
            [
                ("policy", "firm.invest", "entity", "f1"),
                ("policy", "household.consume", "entity", "h1"),
            ],
        )
        self.assertEqual(env_calls[0][1], ["p-h1-consume"])
        self.assertEqual(env_calls[1][1], ["p-f1-invest"])
        self.assertEqual(result.snapshot, {"goods.count": 1, "audit.count": 1})

    def test_mutated_entity_id_is_rejected_against_compiled_identity(self):
        plan, manifest, _, env_calls = make_routed_plan(omit_audit_proposal=True)
        plan.entities.by_id["h1"].entity_id = "mutated"

        with tempfile.TemporaryDirectory() as temp_dir:
            scheduler = Scheduler.from_plan(
                plan, manifest, EventStore(Path(temp_dir))
            )
            with self.assertRaisesRegex(
                RuntimeExecutionError,
                "actor does not match entity h1",
            ):
                scheduler.step(1)
            self.assertEqual(env_calls, [])
            self.assert_no_replay_writes(temp_dir)

    def test_routed_step_month_must_be_an_exact_positive_integer(self):
        plan, manifest, _, _ = make_routed_plan()
        with tempfile.TemporaryDirectory() as temp_dir:
            scheduler = Scheduler.from_plan(
                plan, manifest, EventStore(Path(temp_dir))
            )
            for month in (0, True, 1.0):
                with self.subTest(month=month):
                    with self.assertRaises(RuntimeExecutionError):
                        scheduler.step(month)
            self.assert_no_replay_writes(temp_dir)


if __name__ == "__main__":
    unittest.main()
