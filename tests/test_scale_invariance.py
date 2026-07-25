"""Scale-invariance regression.

V1's economy collapsed when the household count changed, because
`government.py` combined an absolute budget cap with a per-capita rate as
`min(absolute_cap, per_household * N)`. Per-capita government demand therefore
held only below the crossover point and then decayed: 0.75x at N=400, 0.30x at
N=1000, 0.10x at N=3000.

These tests run one spec at several population sizes and require that per-capita
aggregates and closure residual ratios agree. The final test injects that exact
V1 defect and requires the suite to reject it, so the guard is known to have
teeth rather than merely passing.
"""

import tempfile
import unittest
from pathlib import Path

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

POPULATION_SIZES = (100, 1000, 3000)


class PerCapitaSpendPolicy(Policy):
    """Consumption declared as an intensity, so aggregate demand scales with N."""

    parallel_safe = True

    def __init__(self, config):
        self.per_capita_amount = float(config["per_capita_amount"])

    def decide(self, entity, context):
        return [
            ActionProposal(
                proposal_id=f"p-{entity.entity_id}",
                month=context.month,
                actor_id=entity.entity_id,
                action_type="spend",
                payload={"amount": self.per_capita_amount},
            )
        ]


class GoodsEnv(EnvModule):
    """Sells exactly what is demanded, so consumption and sales close."""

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


class CappedGovernmentEnv(EnvModule):
    """Reproduces the V1 defect: min(absolute_cap, per_capita * N).

    Present so the invariance guard can be shown to fail on a known-bad module.
    """

    def __init__(self, config):
        self.absolute_cap = float(config["absolute_cap"])
        self.per_capita = float(config["per_capita"])

    def clear(self, proposals, context):
        households = context.entity_counts.get("household", 0)
        demand = min(self.absolute_cap, self.per_capita * households)
        return ClearingResult(
            events=[],
            snapshot_delta={"government_demand": demand},
        )


class SnapshotKeyMetric(Metric):
    def __init__(self, config):
        self.key = config["key"]

    def compute(self, snapshot, previous_metrics, context):
        return float(snapshot.get(self.key, 0.0))


class ClosureInvariant(Invariant):
    def __init__(self, config=None):
        self.config = config or {}

    def residual(self, snapshot, metrics, context):
        return float(snapshot.get("consumption", 0.0)) - float(
            snapshot.get("sales", 0.0)
        )


def _spec_data(household_count, with_government=False):
    env_modules = [
        {"module_id": "goods", "module_type": "goods_market", "config": {}}
    ]
    schedule = [{"type": "env", "module_id": "goods"}]
    if with_government:
        env_modules.append(
            {
                "module_id": "gov",
                "module_type": "capped_government",
                "config": {"absolute_cap": 350000.0, "per_capita": 1166.6667},
            }
        )
        schedule.append({"type": "env", "module_id": "gov"})
    return {
        "schema_version": 3,
        "experiment": {"name": "scale", "seeds": [12345]},
        "timeline": {
            "initialization": {
                "build_population": True,
                "initial_matching": False,
                "initial_accounting": True,
            },
            "recorded_months": 1,
            "analysis_burnin_months": 0,
            "measurement_months": 1,
        },
        "population": {
            "builder": {"component_id": "test_builder", "config": {}},
            "counts": {"household": household_count},
        },
        "groups": {},
        "policy_bindings": [
            {
                "binding_id": "household.spend",
                "entity_type": "household",
                "policy_id": "per_capita_spend",
                "config": {"per_capita_amount": 100.0},
            }
        ],
        "env_modules": env_modules,
        "routes": [{"action_type": "spend", "module_id": "goods"}],
        "schedule": schedule,
        "metrics": ["consumption_level", "sales_level"],
        "invariants": [
            {
                "invariant_id": "expenditure_closure",
                "tolerance": 1e-09,
                "scale_reference": "consumption_level",
            }
        ],
    }


def _run(household_count, with_government=False):
    data = _spec_data(household_count, with_government=with_government)
    spec = ExperimentSpec.from_dict(data)
    compiler = ExecutionPlanCompiler(
        PolicyRegistry(
            [
                PolicyRegistration(
                    "per_capita_spend",
                    lambda config: PerCapitaSpendPolicy(config),
                )
            ]
        ),
        EnvModuleRegistry(
            [
                EnvModuleRegistration(
                    "goods_market", lambda config: GoodsEnv(config)
                ),
                EnvModuleRegistration(
                    "capped_government",
                    lambda config: CappedGovernmentEnv(config),
                ),
            ]
        ),
        metric_registry=MetricRegistry(
            [
                MetricRegistration(
                    "consumption_level",
                    lambda config: SnapshotKeyMetric({"key": "consumption"}),
                ),
                MetricRegistration(
                    "sales_level",
                    lambda config: SnapshotKeyMetric({"key": "sales"}),
                ),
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
    entities = [
        Entity(f"h{index:06d}", "household", {})
        for index in range(household_count)
    ]
    plan = compiler.compile(spec, entities)
    manifest = RunManifest.for_experiment(
        spec, run_id=f"run-{household_count}", root_seed=12345
    )
    with tempfile.TemporaryDirectory() as temp_dir:
        return Scheduler.from_plan(
            plan, manifest, EventStore(Path(temp_dir))
        ).step(1)


class ScaleInvarianceTest(unittest.TestCase):
    def test_per_capita_aggregates_are_identical_across_population_sizes(self):
        per_capita = {}
        for size in POPULATION_SIZES:
            result = _run(size)
            per_capita[size] = result.metrics["consumption_level"] / size

        reference = per_capita[POPULATION_SIZES[0]]
        for size in POPULATION_SIZES[1:]:
            with self.subTest(size=size):
                self.assertAlmostEqual(per_capita[size], reference, places=9)

    def test_aggregate_scales_linearly_with_population(self):
        base_size = POPULATION_SIZES[0]
        base = _run(base_size).metrics["consumption_level"]

        for size in POPULATION_SIZES[1:]:
            with self.subTest(size=size):
                scaled = _run(size).metrics["consumption_level"]
                self.assertAlmostEqual(scaled / base, size / base_size, places=9)

    def test_closure_residual_ratio_stays_within_tolerance_at_every_size(self):
        for size in POPULATION_SIZES:
            with self.subTest(size=size):
                result = _run(size)
                residual = (
                    result.metrics["consumption_level"]
                    - result.metrics["sales_level"]
                )
                scale = max(abs(result.metrics["consumption_level"]), 1.0)
                self.assertLessEqual(abs(residual) / scale, 1e-09)

    def test_declared_counts_reach_components_at_every_size(self):
        for size in POPULATION_SIZES:
            with self.subTest(size=size):
                result = _run(size, with_government=True)
                self.assertIn("government_demand", result.snapshot)

    def test_guard_rejects_the_v1_absolute_cap_defect(self):
        """The V1 pattern must be detected, not merely discouraged."""
        per_capita = {}
        for size in POPULATION_SIZES:
            result = _run(size, with_government=True)
            per_capita[size] = result.snapshot["government_demand"] / size

        reference = per_capita[POPULATION_SIZES[0]]
        decayed = [
            size
            for size in POPULATION_SIZES[1:]
            if abs(per_capita[size] - reference) > 1e-09
        ]
        self.assertEqual(decayed, [1000, 3000])
        # Per-capita government demand decays exactly as measured in V1.
        self.assertAlmostEqual(per_capita[1000] / reference, 0.3, places=6)
        self.assertAlmostEqual(per_capita[3000] / reference, 0.1, places=6)


if __name__ == "__main__":
    unittest.main()
