import unittest
from types import MappingProxyType

from agenteconomy_v2.invariants.base import Invariant
from agenteconomy_v2.runtime.context import RuntimeContext
from agenteconomy_v2.runtime.errors import (
    InvariantViolationError,
    RuntimeAssemblyError,
    RuntimeExecutionError,
)
from agenteconomy_v2.runtime.invariants import (
    InvariantChecker,
    InvariantRegistration,
    InvariantRegistry,
)


class ResidualInvariant(Invariant):
    """Returns a residual read straight from the snapshot, for test control."""

    def __init__(self, config=None):
        self.config = config or {}
        self.calls = []

    def residual(self, snapshot, metrics, context):
        self.calls.append(context.month)
        return float(snapshot.get("residual", 0.0))


def _context(month=1):
    return RuntimeContext(
        run_id="run-1",
        experiment_hash="hash",
        root_seed=1,
        month=month,
        scope=("invariant",),
    )


def _registry(**extra):
    entries = [
        InvariantRegistration(
            "expenditure_closure", lambda config: ResidualInvariant(config)
        )
    ]
    entries.extend(
        InvariantRegistration(key, factory) for key, factory in extra.items()
    )
    return InvariantRegistry(entries)


def _checker(declarations=None, registry=None):
    return InvariantChecker(
        declarations
        or (("expenditure_closure", 1e-09, "gdp", MappingProxyType({})),),
        registry or _registry(),
    )


class InvariantRegistryTest(unittest.TestCase):
    def test_registry_copies_entries_and_resolves_exact_ids(self):
        entries = [
            InvariantRegistration(
                "expenditure_closure", lambda config: ResidualInvariant(config)
            )
        ]
        registry = InvariantRegistry(entries)
        entries.clear()

        self.assertTrue(callable(registry.resolve("expenditure_closure")))
        self.assertIsInstance(registry.registrations, MappingProxyType)
        with self.assertRaisesRegex(
            RuntimeAssemblyError, "unknown invariant_id: missing"
        ):
            registry.resolve("missing")

    def test_registry_rejects_invalid_duplicate_and_noncallable_entries(self):
        with self.assertRaisesRegex(
            RuntimeAssemblyError, "duplicate invariant_id: closure"
        ):
            InvariantRegistry(
                [
                    InvariantRegistration("closure", lambda config: ResidualInvariant()),
                    InvariantRegistration("closure", lambda config: ResidualInvariant()),
                ]
            )
        for entry in (
            InvariantRegistration("", lambda config: ResidualInvariant()),
            InvariantRegistration(" closure", lambda config: ResidualInvariant()),
            InvariantRegistration("closure", None),
        ):
            with self.subTest(entry=entry):
                with self.assertRaises(RuntimeAssemblyError):
                    InvariantRegistry([entry])


class InvariantCheckerTest(unittest.TestCase):
    def test_residual_within_relative_tolerance_passes(self):
        checker = _checker()

        checker.check(
            snapshot={"residual": 1e-06},
            metrics=MappingProxyType({"gdp": 1e06}),
            context=_context(),
        )

    def test_residual_outside_relative_tolerance_fails_closed(self):
        checker = _checker()

        with self.assertRaises(InvariantViolationError) as caught:
            checker.check(
                snapshot={"residual": 1.0},
                metrics=MappingProxyType({"gdp": 1e06}),
                context=_context(),
            )

        message = str(caught.exception)
        self.assertIn("expenditure_closure", message)
        self.assertIsInstance(caught.exception, RuntimeExecutionError)

    def test_tolerance_is_relative_so_the_same_ratio_holds_at_any_scale(self):
        checker = _checker()
        # Residual is a fixed 1e-10 fraction of the scale reference. An absolute
        # tolerance would start failing as the economy grows; a relative one
        # must not.
        for scale in (1e03, 1e06, 1e09, 1e12):
            with self.subTest(scale=scale):
                checker.check(
                    snapshot={"residual": scale * 1e-10},
                    metrics=MappingProxyType({"gdp": scale}),
                    context=_context(),
                )

    def test_absolute_residual_that_grows_with_scale_still_fails(self):
        checker = _checker()

        # limit is 1e-09 * 1e12 == 1e03, so 1e04 is an order of magnitude out.
        with self.assertRaises(InvariantViolationError):
            checker.check(
                snapshot={"residual": 1e04},
                metrics=MappingProxyType({"gdp": 1e12}),
                context=_context(),
            )

    def test_residual_exactly_at_the_limit_is_accepted(self):
        checker = _checker()

        checker.check(
            snapshot={"residual": 1e03},
            metrics=MappingProxyType({"gdp": 1e12}),
            context=_context(),
        )

    def test_missing_scale_reference_metric_fails_closed(self):
        checker = _checker()

        with self.assertRaisesRegex(RuntimeExecutionError, "gdp"):
            checker.check(
                snapshot={"residual": 0.0},
                metrics=MappingProxyType({}),
                context=_context(),
            )

    def test_near_zero_scale_reference_uses_the_floor(self):
        checker = InvariantChecker(
            (("expenditure_closure", 1e-09, "gdp", MappingProxyType({})),),
            _registry(),
            floor=1.0,
        )

        checker.check(
            snapshot={"residual": 1e-10},
            metrics=MappingProxyType({"gdp": 0.0}),
            context=_context(),
        )
        with self.assertRaises(InvariantViolationError):
            checker.check(
                snapshot={"residual": 1e-03},
                metrics=MappingProxyType({"gdp": 0.0}),
                context=_context(),
            )

    def test_non_finite_residual_fails_closed(self):
        for label, value in (("nan", float("nan")), ("inf", float("inf"))):
            with self.subTest(case=label):
                checker = _checker()
                with self.assertRaisesRegex(RuntimeExecutionError, "finite"):
                    checker.check(
                        snapshot={"residual": value},
                        metrics=MappingProxyType({"gdp": 1e06}),
                        context=_context(),
                    )

    def test_non_numeric_residual_fails_closed(self):
        class TextInvariant(Invariant):
            def __init__(self, config=None):
                self.config = config

            def residual(self, snapshot, metrics, context):
                return "zero"

        checker = InvariantChecker(
            (("text", 1e-09, "gdp", MappingProxyType({})),),
            _registry(text=lambda config: TextInvariant(config)),
        )

        with self.assertRaisesRegex(RuntimeExecutionError, "must return a number"):
            checker.check(
                snapshot={},
                metrics=MappingProxyType({"gdp": 1.0}),
                context=_context(),
            )

    def test_all_declared_invariants_are_evaluated_in_declared_order(self):
        order = []

        class RecordingInvariant(Invariant):
            def __init__(self, label):
                self.label = label

            def residual(self, snapshot, metrics, context):
                order.append(self.label)
                return 0.0

        checker = InvariantChecker(
            (
                ("first", 1e-09, "gdp", MappingProxyType({})),
                ("second", 1e-09, "gdp", MappingProxyType({})),
            ),
            InvariantRegistry(
                [
                    InvariantRegistration("first", lambda config: RecordingInvariant("first")),
                    InvariantRegistration(
                        "second", lambda config: RecordingInvariant("second")
                    ),
                ]
            ),
        )

        checker.check(
            snapshot={},
            metrics=MappingProxyType({"gdp": 1.0}),
            context=_context(),
        )

        self.assertEqual(order, ["first", "second"])

    def test_non_finite_tolerance_is_rejected_at_construction(self):
        for label, tolerance in (
            ("nan", float("nan")),
            ("inf", float("inf")),
            ("zero", 0.0),
            ("negative", -1e-09),
        ):
            with self.subTest(case=label):
                with self.assertRaises((TypeError, ValueError)):
                    InvariantChecker(
                        (("expenditure_closure", tolerance, "gdp", MappingProxyType({})),),
                        _registry(),
                    )

    def test_nan_tolerance_cannot_silently_admit_a_large_residual(self):
        """A NaN limit makes every `residual > limit` comparison false."""
        with self.assertRaises((TypeError, ValueError)):
            InvariantChecker(
                (
                    (
                        "expenditure_closure",
                        float("nan"),
                        "gdp",
                        MappingProxyType({}),
                    ),
                ),
                _registry(),
            )

    def test_singleton_invariant_factory_is_rejected(self):
        singleton = ResidualInvariant()

        checker = InvariantChecker(
            (("singleton", 1e-09, "gdp", MappingProxyType({})),),
            _registry(singleton=lambda config: singleton),
        )

        with self.assertRaisesRegex(RuntimeExecutionError, "fresh"):
            checker.check(
                snapshot={},
                metrics=MappingProxyType({"gdp": 1.0}),
                context=_context(),
            )

    def test_pooled_invariant_factory_is_rejected(self):
        pool = [ResidualInvariant(), ResidualInvariant()]
        calls = []

        def factory(config):
            invariant = pool[len(calls) % len(pool)]
            calls.append(invariant)
            return invariant

        checker = InvariantChecker(
            (("pooled", 1e-09, "gdp", MappingProxyType({})),),
            _registry(pooled=factory),
        )

        with self.assertRaisesRegex(RuntimeExecutionError, "fresh"):
            for month in (1, 2, 3, 4):
                checker.check(
                    snapshot={},
                    metrics=MappingProxyType({"gdp": 1.0}),
                    context=_context(month=month),
                )

    def test_non_finite_scale_reference_value_fails_closed(self):
        for label, value in (("nan", float("nan")), ("inf", float("inf"))):
            with self.subTest(case=label):
                checker = _checker()
                with self.assertRaises(RuntimeExecutionError):
                    checker.check(
                        snapshot={"residual": 1e09},
                        metrics=MappingProxyType({"gdp": value}),
                        context=_context(),
                    )

    def test_non_numeric_scale_reference_value_fails_closed(self):
        checker = _checker()

        with self.assertRaises(RuntimeExecutionError):
            checker.check(
                snapshot={"residual": 0.0},
                metrics=MappingProxyType({"gdp": "big"}),
                context=_context(),
            )

    def test_nested_snapshot_values_cannot_be_mutated_by_an_invariant(self):
        class NestedMutatingInvariant(Invariant):
            def __init__(self, config=None):
                self.config = config

            def residual(self, snapshot, metrics, context):
                snapshot["ledger"]["cash"] = 999.0
                return 0.0

        checker = InvariantChecker(
            (("nested", 1e-09, "gdp", MappingProxyType({})),),
            _registry(nested=lambda config: NestedMutatingInvariant(config)),
        )
        snapshot = {"ledger": {"cash": 1.0}}

        with self.assertRaises(TypeError):
            checker.check(
                snapshot=snapshot,
                metrics=MappingProxyType({"gdp": 1.0}),
                context=_context(),
            )
        self.assertEqual(snapshot["ledger"]["cash"], 1.0)

    def test_invariant_instances_are_not_reused_across_months(self):
        class CountingInvariant(Invariant):
            def __init__(self, config=None):
                self.config = config
                self.calls = 0

            def residual(self, snapshot, metrics, context):
                self.calls += 1
                return 0.0 if self.calls == 1 else 1e09

        checker = InvariantChecker(
            (("counting", 1e-09, "gdp", MappingProxyType({})),),
            _registry(counting=lambda config: CountingInvariant(config)),
        )

        for month in (1, 2, 3):
            with self.subTest(month=month):
                checker.check(
                    snapshot={},
                    metrics=MappingProxyType({"gdp": 1.0}),
                    context=_context(month=month),
                )

    def test_snapshot_and_metrics_are_read_only_for_an_invariant(self):
        class MutatingInvariant(Invariant):
            def __init__(self, config=None):
                self.config = config

            def residual(self, snapshot, metrics, context):
                snapshot["injected"] = 1.0
                return 0.0

        checker = InvariantChecker(
            (("mutating", 1e-09, "gdp", MappingProxyType({})),),
            _registry(mutating=lambda config: MutatingInvariant(config)),
        )

        with self.assertRaises(TypeError):
            checker.check(
                snapshot={"level": 1.0},
                metrics=MappingProxyType({"gdp": 1.0}),
                context=_context(),
            )


if __name__ == "__main__":
    unittest.main()
