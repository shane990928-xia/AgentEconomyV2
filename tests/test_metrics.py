import unittest
from types import MappingProxyType

from agenteconomy_v2.metrics.base import Metric, MetricsResult
from agenteconomy_v2.runtime.context import RuntimeContext
from agenteconomy_v2.runtime.errors import RuntimeAssemblyError, RuntimeExecutionError
from agenteconomy_v2.runtime.metrics import (
    MetricRegistration,
    MetricRegistry,
    MetricsCollector,
)


class ConstantMetric(Metric):
    def __init__(self, config):
        self.config = config

    def compute(self, snapshot, previous_metrics, context):
        return float(self.config["value"])


class SumMetric(Metric):
    def __init__(self, config=None):
        self.config = config or {}

    def compute(self, snapshot, previous_metrics, context):
        return float(sum(v for v in snapshot.values() if type(v) in (int, float)))


class GrowthMetric(Metric):
    """Depends on the previous month, which is the history-dependence case."""

    def __init__(self, config=None):
        self.config = config or {}

    def compute(self, snapshot, previous_metrics, context):
        current = float(snapshot.get("level", 0.0))
        previous = float(previous_metrics.get("level_metric", 0.0))
        if previous == 0.0:
            return 0.0
        return current / previous - 1.0


class LevelMetric(Metric):
    def __init__(self, config=None):
        self.config = config or {}

    def compute(self, snapshot, previous_metrics, context):
        return float(snapshot.get("level", 0.0))


def _context(month=1, **overrides):
    values = {
        "run_id": "run-1",
        "experiment_hash": "hash",
        "root_seed": 1,
        "month": month,
        "scope": ("metrics",),
    }
    values.update(overrides)
    return RuntimeContext(**values)


def _registry(**extra):
    entries = [
        MetricRegistration("level_metric", lambda config: LevelMetric(config)),
        MetricRegistration("growth", lambda config: GrowthMetric(config)),
        MetricRegistration("total", lambda config: SumMetric(config)),
    ]
    entries.extend(
        MetricRegistration(key, factory) for key, factory in extra.items()
    )
    return MetricRegistry(entries)


class MetricRegistryTest(unittest.TestCase):
    def test_registry_copies_entries_and_resolves_exact_ids(self):
        entries = [MetricRegistration("total", lambda config: SumMetric(config))]
        registry = MetricRegistry(entries)
        entries.clear()

        self.assertTrue(callable(registry.resolve("total")))
        self.assertIsInstance(registry.registrations, MappingProxyType)
        with self.assertRaisesRegex(
            RuntimeAssemblyError, "unknown metric_id: missing"
        ):
            registry.resolve("missing")

    def test_registry_rejects_invalid_duplicate_and_noncallable_entries(self):
        with self.assertRaisesRegex(RuntimeAssemblyError, "duplicate metric_id: total"):
            MetricRegistry(
                [
                    MetricRegistration("total", lambda config: SumMetric(config)),
                    MetricRegistration("total", lambda config: SumMetric(config)),
                ]
            )
        for entry in (
            MetricRegistration("", lambda config: SumMetric(config)),
            MetricRegistration(" total", lambda config: SumMetric(config)),
            MetricRegistration("total", None),
        ):
            with self.subTest(entry=entry):
                with self.assertRaises(RuntimeAssemblyError):
                    MetricRegistry([entry])
        with self.assertRaisesRegex(
            RuntimeAssemblyError, "must be a MetricRegistration"
        ):
            MetricRegistry([object()])


class MetricsCollectorTest(unittest.TestCase):
    def test_collect_returns_declared_metrics_in_declared_order(self):
        collector = MetricsCollector(
            (
                ("level_metric", MappingProxyType({})),
                ("total", MappingProxyType({})),
            ),
            _registry(),
        )

        result = collector.collect(
            snapshot={"level": 10.0, "other": 5.0},
            previous_metrics=MappingProxyType({}),
            context=_context(),
        )

        self.assertIsInstance(result, MetricsResult)
        self.assertEqual(tuple(result.values), ("level_metric", "total"))
        self.assertEqual(result.values["level_metric"], 10.0)
        self.assertEqual(result.values["total"], 15.0)
        self.assertIsInstance(result.values, MappingProxyType)

    def test_history_dependence_uses_explicit_previous_metrics(self):
        collector = MetricsCollector(
            (("level_metric", MappingProxyType({})), ("growth", MappingProxyType({}))),
            _registry(),
        )

        first = collector.collect(
            snapshot={"level": 100.0},
            previous_metrics=MappingProxyType({}),
            context=_context(month=1),
        )
        second = collector.collect(
            snapshot={"level": 110.0},
            previous_metrics=first.values,
            context=_context(month=2),
        )

        self.assertEqual(first.values["growth"], 0.0)
        self.assertAlmostEqual(second.values["growth"], 0.1)

    def test_collector_is_stateless_across_calls(self):
        collector = MetricsCollector(
            (("level_metric", MappingProxyType({})), ("growth", MappingProxyType({}))),
            _registry(),
        )
        snapshot = {"level": 110.0}
        previous = MappingProxyType({"level_metric": 100.0})

        first = collector.collect(
            snapshot=snapshot, previous_metrics=previous, context=_context(month=2)
        )
        second = collector.collect(
            snapshot=snapshot, previous_metrics=previous, context=_context(month=2)
        )

        self.assertEqual(dict(first.values), dict(second.values))

    def test_non_finite_and_non_numeric_metric_values_fail_closed(self):
        for label, value in (
            ("nan", float("nan")),
            ("inf", float("inf")),
        ):
            with self.subTest(case=label):
                collector = MetricsCollector(
                    (("constant", MappingProxyType({"value": value})),),
                    _registry(constant=lambda config: ConstantMetric(config)),
                )
                with self.assertRaisesRegex(RuntimeExecutionError, "constant"):
                    collector.collect(
                        snapshot={},
                        previous_metrics=MappingProxyType({}),
                        context=_context(),
                    )

        class TextMetric(Metric):
            def __init__(self, config=None):
                self.config = config

            def compute(self, snapshot, previous_metrics, context):
                return "not a number"

        collector = MetricsCollector(
            (("text", MappingProxyType({})),),
            _registry(text=lambda config: TextMetric(config)),
        )
        with self.assertRaisesRegex(RuntimeExecutionError, "must return a number"):
            collector.collect(
                snapshot={},
                previous_metrics=MappingProxyType({}),
                context=_context(),
            )

    def test_snapshot_and_previous_metrics_are_not_mutable_by_a_metric(self):
        class MutatingMetric(Metric):
            def __init__(self, config=None):
                self.config = config

            def compute(self, snapshot, previous_metrics, context):
                snapshot["injected"] = 1.0
                return 0.0

        collector = MetricsCollector(
            (("mutating", MappingProxyType({})),),
            _registry(mutating=lambda config: MutatingMetric(config)),
        )

        with self.assertRaises(TypeError):
            collector.collect(
                snapshot={"level": 1.0},
                previous_metrics=MappingProxyType({}),
                context=_context(),
            )

    def test_metric_implementation_exceptions_propagate(self):
        class BoomError(Exception):
            pass

        class BoomMetric(Metric):
            def __init__(self, config=None):
                self.config = config

            def compute(self, snapshot, previous_metrics, context):
                raise BoomError("boom")

        collector = MetricsCollector(
            (("boom", MappingProxyType({})),),
            _registry(boom=lambda config: BoomMetric(config)),
        )

        with self.assertRaises(BoomError):
            collector.collect(
                snapshot={},
                previous_metrics=MappingProxyType({}),
                context=_context(),
            )


if __name__ == "__main__":
    unittest.main()
