import json
import tempfile
import unittest
from pathlib import Path
from types import MappingProxyType

from agenteconomy_v2.actions.events import Event
from agenteconomy_v2.actions.proposals import ActionProposal
from agenteconomy_v2.core.experiment_spec import ExperimentSpec
from agenteconomy_v2.core.manifest import RunManifest
from agenteconomy_v2.entities.base import Entity
from agenteconomy_v2.envs.base import ClearingResult, EnvModule
from agenteconomy_v2.invariants.base import Invariant
from agenteconomy_v2.metrics.base import Metric
from agenteconomy_v2.policies.base import Policy
from agenteconomy_v2.replay.event_store import EventStore
from agenteconomy_v2.runtime.errors import (
    InvariantViolationError,
    RuntimeAssemblyError,
)
from agenteconomy_v2.runtime.execution_plan import ExecutionPlanCompiler
from agenteconomy_v2.runtime.invariants import (
    InvariantRegistration,
    InvariantRegistry,
)
from agenteconomy_v2.runtime.metrics import MetricRegistration, MetricRegistry
from agenteconomy_v2.runtime.registries import (
    EnvModuleRegistration,
    EnvModuleRegistry,
    PolicyRegistration,
    PolicyRegistry,
)
from agenteconomy_v2.scheduler.scheduler import Scheduler


class SpendPolicy(Policy):
    parallel_safe = True

    def __init__(self, config):
        self.amount = float(config["amount"])
        self.seen_counts = []
        self.seen_metrics = []

    def decide(self, entity, context):
        self.seen_counts.append(dict(context.entity_counts))
        self.seen_metrics.append(dict(context.last_metrics))
        return [
            ActionProposal(
                proposal_id=f"p-{entity.entity_id}",
                month=context.month,
                actor_id=entity.entity_id,
                action_type="spend",
                payload={"amount": self.amount},
            )
        ]


class PlainSpendPolicy(Policy):
    """Does not read the aggregate channel, so it works under v2 and v3."""

    parallel_safe = True

    def __init__(self, config):
        self.amount = float(config["amount"])

    def decide(self, entity, context):
        return [
            ActionProposal(
                proposal_id=f"p-{entity.entity_id}",
                month=context.month,
                actor_id=entity.entity_id,
                action_type="spend",
                payload={"amount": self.amount},
            )
        ]


class GoodsEnv(EnvModule):
    def __init__(self, config):
        self.config = config

    def clear(self, proposals, context):
        total = sum(float(p.payload["amount"]) for p in proposals)
        return ClearingResult(
            events=[
                Event(
                    event_id=f"e-{p.proposal_id}",
                    month=context.month,
                    event_type="spend.cleared",
                    payload={"amount": p.payload["amount"]},
                )
                for p in proposals
            ],
            snapshot_delta={"consumption": total, "sales": total},
        )


class LeakyGoodsEnv(GoodsEnv):
    """Records sales that do not match consumption, breaking closure."""

    def clear(self, proposals, context):
        result = super().clear(proposals, context)
        return ClearingResult(
            events=result.events,
            snapshot_delta={
                "consumption": result.snapshot_delta["consumption"],
                "sales": result.snapshot_delta["sales"] * 0.5,
            },
        )


class SnapshotSumMetric(Metric):
    def __init__(self, config):
        self.key = config["key"]

    def compute(self, snapshot, previous_metrics, context):
        return float(snapshot.get(self.key, 0.0))


class ClosureInvariant(Invariant):
    """consumption == sales, the minimal expenditure closure."""

    def __init__(self, config=None):
        self.config = config or {}

    def residual(self, snapshot, metrics, context):
        return float(snapshot.get("consumption", 0.0)) - float(
            snapshot.get("sales", 0.0)
        )


def _spec_data(counts=None, invariants=None, metrics=None):
    return {
        "schema_version": 3,
        "experiment": {"name": "closure", "seeds": [12345]},
        "timeline": {
            "initialization": {
                "build_population": True,
                "initial_matching": False,
                "initial_accounting": True,
            },
            "recorded_months": 3,
            "analysis_burnin_months": 0,
            "measurement_months": 3,
        },
        "population": {
            "builder": {"component_id": "test_builder", "config": {}},
            "counts": counts if counts is not None else {"household": 2},
        },
        "groups": {},
        "policy_bindings": [
            {
                "binding_id": "household.spend",
                "entity_type": "household",
                "policy_id": "spend",
                "config": {"amount": 10.0},
            }
        ],
        "env_modules": [
            {"module_id": "goods", "module_type": "goods_market", "config": {}}
        ],
        "routes": [{"action_type": "spend", "module_id": "goods"}],
        "schedule": [{"type": "env", "module_id": "goods"}],
        "metrics": metrics if metrics is not None else ["gdp"],
        "invariants": invariants
        if invariants is not None
        else [
            {
                "invariant_id": "expenditure_closure",
                "tolerance": 1e-09,
                "scale_reference": "gdp",
            }
        ],
    }


def _compiler(env_factory=None):
    return ExecutionPlanCompiler(
        PolicyRegistry(
            [PolicyRegistration("spend", lambda config: SpendPolicy(config))]
        ),
        EnvModuleRegistry(
            [
                EnvModuleRegistration(
                    "goods_market", env_factory or (lambda config: GoodsEnv(config))
                )
            ]
        ),
        metric_registry=MetricRegistry(
            [
                MetricRegistration(
                    "gdp", lambda config: SnapshotSumMetric({"key": "consumption"})
                )
            ]
        ),
        invariant_registry=InvariantRegistry(
            [
                InvariantRegistration(
                    "expenditure_closure", lambda config: ClosureInvariant(config)
                )
            ]
        ),
    )


def _entities(household_count=2):
    return [
        Entity(f"h{index}", "household", {}) for index in range(household_count)
    ]


def _plan(data=None, entities=None, env_factory=None):
    spec = ExperimentSpec.from_dict(data or _spec_data())
    plan = _compiler(env_factory=env_factory).compile(
        spec, entities if entities is not None else _entities()
    )
    manifest = RunManifest.for_experiment(spec, run_id="run-1", root_seed=12345)
    return plan, manifest


class RoutedMetricsInvariantsTest(unittest.TestCase):
    def test_plan_carries_declared_counts_metrics_and_invariants(self):
        plan, _ = _plan()

        self.assertEqual(dict(plan.declared_entity_counts), {"household": 2})
        self.assertIsInstance(plan.declared_entity_counts, MappingProxyType)
        self.assertEqual(plan.metric_ids, ("gdp",))
        self.assertEqual(plan.invariant_ids, ("expenditure_closure",))

    def test_declared_counts_are_copied_not_aliased_from_the_spec(self):
        spec = ExperimentSpec.from_dict(_spec_data())
        plan = _compiler().compile(spec, _entities())

        self.assertIsNot(plan.declared_entity_counts, spec.population.counts)
        self.assertEqual(
            dict(plan.declared_entity_counts), dict(spec.population.counts)
        )

    def test_compile_rejects_count_mismatch(self):
        with self.assertRaisesRegex(RuntimeAssemblyError, "household"):
            _plan(entities=_entities(3))

    def test_compile_rejects_declared_type_with_no_entities(self):
        data = _spec_data(counts={"household": 2, "bank": 1})
        with self.assertRaisesRegex(RuntimeAssemblyError, "bank"):
            _plan(data=data)

    def test_compile_rejects_undeclared_entity_type(self):
        with self.assertRaisesRegex(RuntimeAssemblyError, "firm"):
            _plan(entities=_entities() + [Entity("f1", "firm", {})])

    def test_metrics_are_persisted_and_invariants_pass_on_a_closed_month(self):
        plan, manifest = _plan()
        with tempfile.TemporaryDirectory() as temp_dir:
            result = Scheduler.from_plan(
                plan, manifest, EventStore(Path(temp_dir))
            ).step(1)

            metrics_path = Path(temp_dir) / "metrics" / "month_0001.json"
            self.assertTrue(metrics_path.exists())
            self.assertEqual(json.loads(metrics_path.read_text()), {"gdp": 20.0})
        self.assertEqual(result.metrics["gdp"], 20.0)
        self.assertEqual(result.snapshot["consumption"], 20.0)

    def test_invariant_violation_fails_closed_with_no_replay_output(self):
        plan, manifest = _plan(env_factory=lambda config: LeakyGoodsEnv(config))
        with tempfile.TemporaryDirectory() as temp_dir:
            scheduler = Scheduler.from_plan(
                plan, manifest, EventStore(Path(temp_dir))
            )
            with self.assertRaises(InvariantViolationError) as caught:
                scheduler.step(1)

            self.assertIn("expenditure_closure", str(caught.exception))
            self.assertFalse((Path(temp_dir) / "events").exists())
            self.assertFalse((Path(temp_dir) / "snapshots").exists())
            self.assertFalse((Path(temp_dir) / "metrics").exists())

    def test_policies_see_declared_counts_and_last_month_metrics(self):
        plan, manifest = _plan()
        with tempfile.TemporaryDirectory() as temp_dir:
            scheduler = Scheduler.from_plan(
                plan, manifest, EventStore(Path(temp_dir))
            )
            scheduler.step(1)
            scheduler.step(2)

        policy = plan.policies_by_entity_type["household"][0].policy
        self.assertEqual(policy.seen_counts[0], {"household": 2})
        self.assertEqual(policy.seen_metrics[0], {})
        self.assertEqual(policy.seen_metrics[-1], {"gdp": 20.0})

    def test_metrics_are_computed_from_the_committed_snapshot(self):
        plan, manifest = _plan()
        with tempfile.TemporaryDirectory() as temp_dir:
            result = Scheduler.from_plan(
                plan, manifest, EventStore(Path(temp_dir))
            ).step(1)

        self.assertEqual(result.metrics["gdp"], result.snapshot["consumption"])

    def test_serial_and_parallel_produce_identical_metrics_bytes(self):
        with tempfile.TemporaryDirectory() as serial_dir:
            with tempfile.TemporaryDirectory() as parallel_dir:
                serial_plan, serial_manifest = _plan()
                Scheduler.from_plan(
                    serial_plan, serial_manifest, EventStore(Path(serial_dir)), 1
                ).step(1)
                parallel_plan, parallel_manifest = _plan()
                Scheduler.from_plan(
                    parallel_plan,
                    parallel_manifest,
                    EventStore(Path(parallel_dir)),
                    2,
                ).step(1)

                for relative in (
                    Path("events") / "month_0001.jsonl",
                    Path("snapshots") / "month_0001.json",
                    Path("metrics") / "month_0001.json",
                ):
                    with self.subTest(path=str(relative)):
                        self.assertEqual(
                            (Path(serial_dir) / relative).read_bytes(),
                            (Path(parallel_dir) / relative).read_bytes(),
                        )

    def test_v2_context_mapping_shape_is_unchanged(self):
        """A v2 policy that iterates the context must see the pre-v3 key set."""
        from tests.test_experiment_spec import _valid_v2_data

        observed = []

        class IntrospectingPolicy(Policy):
            parallel_safe = True

            def __init__(self, config):
                self.config = config

            def decide(self, entity, context):
                observed.append(tuple(context))
                return []

        v2_data = _valid_v2_data()
        spec = ExperimentSpec.from_dict(v2_data)
        plan = ExecutionPlanCompiler(
            PolicyRegistry(
                [
                    PolicyRegistration(
                        "rule_baseline", lambda config: IntrospectingPolicy(config)
                    )
                ]
            ),
            EnvModuleRegistry(
                [
                    EnvModuleRegistration(
                        "goods_market", lambda config: GoodsEnv(config)
                    )
                ]
            ),
        ).compile(spec, [Entity("h0", "household", {})])
        manifest = RunManifest.for_experiment(
            spec, run_id="run-v2-shape", root_seed=12345
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            Scheduler.from_plan(plan, manifest, EventStore(Path(temp_dir))).step(1)

        self.assertEqual(
            observed[0],
            ("run_id", "experiment_hash", "root_seed", "month", "scope"),
        )

    def test_v3_context_exposes_the_aggregate_channel(self):
        plan, manifest = _plan()
        observed = []

        class IntrospectingPolicy(Policy):
            parallel_safe = True

            def __init__(self, config):
                self.config = config

            def decide(self, entity, context):
                observed.append(tuple(context))
                return []

        spec = ExperimentSpec.from_dict(_spec_data())
        plan = ExecutionPlanCompiler(
            PolicyRegistry(
                [
                    PolicyRegistration(
                        "spend", lambda config: IntrospectingPolicy(config)
                    )
                ]
            ),
            EnvModuleRegistry(
                [
                    EnvModuleRegistration(
                        "goods_market", lambda config: GoodsEnv(config)
                    )
                ]
            ),
            metric_registry=MetricRegistry(
                [
                    MetricRegistration(
                        "gdp", lambda config: SnapshotSumMetric({"key": "consumption"})
                    )
                ]
            ),
            invariant_registry=InvariantRegistry(
                [
                    InvariantRegistration(
                        "expenditure_closure", lambda config: ClosureInvariant(config)
                    )
                ]
            ),
        ).compile(spec, _entities())
        manifest = RunManifest.for_experiment(
            spec, run_id="run-v3-shape", root_seed=12345
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            Scheduler.from_plan(plan, manifest, EventStore(Path(temp_dir))).step(1)

        self.assertEqual(
            observed[0],
            (
                "run_id",
                "experiment_hash",
                "root_seed",
                "month",
                "scope",
                "entity_counts",
                "last_metrics",
            ),
        )

    def test_v2_metrics_stay_inert_even_when_a_registry_is_supplied(self):
        """v2 defined no metrics contract, so v2 replay output must not change."""
        from tests.test_experiment_spec import _valid_v2_data

        v2_data = _valid_v2_data()
        v2_data["routes"] = [{"action_type": "spend", "module_id": "goods"}]
        spec = ExperimentSpec.from_dict(v2_data)
        plan = ExecutionPlanCompiler(
            PolicyRegistry(
                [
                    PolicyRegistration(
                        "rule_baseline",
                        lambda config: PlainSpendPolicy({"amount": 1.0}),
                    )
                ]
            ),
            EnvModuleRegistry(
                [
                    EnvModuleRegistration(
                        "goods_market", lambda config: GoodsEnv(config)
                    )
                ]
            ),
            metric_registry=MetricRegistry(
                [
                    MetricRegistration(
                        "gdp", lambda config: SnapshotSumMetric({"key": "consumption"})
                    ),
                    MetricRegistration(
                        "unemployment",
                        lambda config: SnapshotSumMetric({"key": "unemployment"}),
                    ),
                ]
            ),
        ).compile(spec, [Entity("h0", "household", {})])

        self.assertIsNone(plan.metrics_collector)
        self.assertEqual(plan.metric_ids, ())

        manifest = RunManifest.for_experiment(
            spec, run_id="run-v2", root_seed=12345
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            Scheduler.from_plan(plan, manifest, EventStore(Path(temp_dir))).step(1)
            self.assertFalse((Path(temp_dir) / "metrics").exists())

    def test_schema_v3_spec_compiles_for_routed_execution(self):
        plan, _ = _plan()

        self.assertEqual(plan.schema_version, 3)

    def test_spec_without_invariants_still_runs(self):
        data = _spec_data(invariants=[])
        plan, manifest = _plan(data=data)
        with tempfile.TemporaryDirectory() as temp_dir:
            result = Scheduler.from_plan(
                plan, manifest, EventStore(Path(temp_dir))
            ).step(1)

        self.assertEqual(plan.invariant_ids, ())
        self.assertEqual(result.metrics["gdp"], 20.0)


if __name__ == "__main__":
    unittest.main()
