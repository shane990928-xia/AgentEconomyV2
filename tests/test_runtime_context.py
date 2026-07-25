import unittest
from dataclasses import FrozenInstanceError
from types import MappingProxyType

from agenteconomy_v2.runtime.context import (
    AggregateRuntimeContext,
    FrozenMapping,
    RuntimeContext,
)


class RuntimeContextTest(unittest.TestCase):
    def make_context(self, **overrides):
        values = {
            "run_id": "run-1",
            "experiment_hash": "experiment-sha256",
            "root_seed": 12345,
            "month": 4,
            "scope": ("policy", "household.consume", "entity", "h-1"),
        }
        values.update(overrides)
        return RuntimeContext(**values)

    def test_context_is_a_stable_read_only_mapping(self):
        context = self.make_context()

        self.assertEqual(
            dict(context),
            {
                "run_id": "run-1",
                "experiment_hash": "experiment-sha256",
                "root_seed": 12345,
                "month": 4,
                "scope": ("policy", "household.consume", "entity", "h-1"),
            },
        )
        self.assertEqual(tuple(context), RuntimeContext.MAPPING_KEYS)
        with self.assertRaises(TypeError):
            context["month"] = 5
        with self.assertRaises(FrozenInstanceError):
            context.month = 5

    def test_constructor_requires_exact_valid_values(self):
        cases = (
            ("run_id", ""),
            ("run_id", " run-1"),
            ("experiment_hash", 1),
            ("root_seed", True),
            ("root_seed", 1.0),
            ("month", 0),
            ("month", True),
            ("scope", ["env", "goods"]),
            ("scope", ()),
            ("scope", ("env", "")),
        )
        for field_name, value in cases:
            with self.subTest(field_name=field_name, value=value):
                with self.assertRaises((TypeError, ValueError)):
                    self.make_context(**{field_name: value})

    def test_mapping_rejects_unknown_keys(self):
        with self.assertRaises(KeyError):
            self.make_context()["unknown"]

    def test_rng_is_repeatable_but_returns_fresh_instances(self):
        context = self.make_context()

        first = context.rng("choice")
        second = context.rng("choice")

        self.assertIsNot(first, second)
        self.assertEqual(
            [first.random() for _ in range(4)],
            [second.random() for _ in range(4)],
        )

    def test_rng_changes_for_each_scope_month_and_stream_dimension(self):
        base = self.make_context()
        variants = (
            self.make_context(scope=("policy", "other", "entity", "h-1")),
            self.make_context(
                scope=("policy", "household.consume", "entity", "h-2")
            ),
            self.make_context(scope=("env", "goods")),
            self.make_context(month=5),
        )
        baseline = base.rng("choice").getrandbits(64)
        for context in variants:
            with self.subTest(context=context):
                self.assertNotEqual(
                    baseline,
                    context.rng("choice").getrandbits(64),
                )
        self.assertNotEqual(
            baseline,
            base.rng("other-stream").getrandbits(64),
        )

    def test_structured_scope_encoding_prevents_separator_collisions(self):
        left = self.make_context(scope=("policy", "a|entity|b", "entity", "c"))
        right = self.make_context(scope=("policy", "a", "entity", "b|entity|c"))

        self.assertNotEqual(
            left.rng("choice").getrandbits(64),
            right.rng("choice").getrandbits(64),
        )

    def make_aggregate_context(self, **overrides):
        values = {
            "run_id": "run-1",
            "experiment_hash": "experiment-sha256",
            "root_seed": 12345,
            "month": 4,
            "scope": ("policy", "household.consume", "entity", "h-1"),
        }
        values.update(overrides)
        return AggregateRuntimeContext(**values)

    def test_aggregate_channel_defaults_to_empty_read_only_mappings(self):
        context = self.make_aggregate_context()

        self.assertEqual(dict(context.entity_counts), {})
        self.assertEqual(dict(context.last_metrics), {})
        self.assertIsInstance(context.entity_counts, FrozenMapping)
        self.assertIsInstance(context.last_metrics, FrozenMapping)
        self.assertEqual(
            AggregateRuntimeContext.MAPPING_KEYS,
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
        self.assertEqual(
            RuntimeContext.MAPPING_KEYS,
            ("run_id", "experiment_hash", "root_seed", "month", "scope"),
        )
        self.assertEqual(context["entity_counts"], context.entity_counts)
        self.assertEqual(context["last_metrics"], context.last_metrics)

    def test_aggregate_channel_copies_and_freezes_supplied_mappings(self):
        counts = {"household": 100, "firm": 12}
        metrics = {"gdp": 1234.5}

        context = self.make_aggregate_context(
            entity_counts=counts, last_metrics=metrics
        )

        counts["household"] = 999
        metrics["gdp"] = 0.0
        self.assertEqual(dict(context.entity_counts), {"household": 100, "firm": 12})
        self.assertEqual(dict(context.last_metrics), {"gdp": 1234.5})
        with self.assertRaises(TypeError):
            context.entity_counts["household"] = 1
        with self.assertRaises(TypeError):
            context.last_metrics["gdp"] = 1.0

    def test_aggregate_channel_rejects_invalid_shapes(self):
        cases = (
            ("entity_counts", [("household", 1)]),
            ("entity_counts", {"household": 1.0}),
            ("entity_counts", {"household": True}),
            ("entity_counts", {"household": -1}),
            ("entity_counts", {"": 1}),
            ("last_metrics", [("gdp", 1.0)]),
            ("last_metrics", {"gdp": "1.0"}),
            ("last_metrics", {"gdp": True}),
            ("last_metrics", {"gdp": float("nan")}),
            ("last_metrics", {"gdp": float("inf")}),
            ("last_metrics", {" gdp": 1.0}),
        )
        for field_name, value in cases:
            with self.subTest(field_name=field_name, value=value):
                with self.assertRaises((TypeError, ValueError)):
                    self.make_aggregate_context(**{field_name: value})

    def test_aggregate_channel_does_not_change_rng_streams(self):
        plain = self.make_context()
        enriched = self.make_aggregate_context(
            entity_counts={"household": 100},
            last_metrics={"gdp": 1234.5},
        )

        self.assertEqual(
            [plain.rng("decision").random() for _ in range(4)],
            [enriched.rng("decision").random() for _ in range(4)],
        )

    def test_last_metrics_accepts_integer_values_as_numbers(self):
        context = self.make_aggregate_context(last_metrics={"count": 7})

        self.assertEqual(dict(context.last_metrics), {"count": 7})

    def test_base_context_object_shape_has_no_aggregate_fields(self):
        """v2 replay bytes must survive reflection, not just iteration."""
        import dataclasses

        context = self.make_context()

        self.assertEqual(
            tuple(dataclasses.asdict(context)),
            ("run_id", "experiment_hash", "root_seed", "month", "scope"),
        )
        self.assertNotIn("entity_counts", repr(context))
        self.assertNotIn("last_metrics", repr(context))
        self.assertFalse(hasattr(context, "entity_counts"))
        self.assertFalse(hasattr(context, "last_metrics"))

    def test_aggregate_context_supports_reflection_and_hashing(self):
        """A v3 component may treat the context like any frozen dataclass."""
        import dataclasses

        context = self.make_aggregate_context(
            entity_counts={"household": 2}, last_metrics={"gdp": 1.5}
        )

        as_dict = dataclasses.asdict(context)
        self.assertEqual(as_dict["entity_counts"], {"household": 2})
        self.assertEqual(as_dict["last_metrics"], {"gdp": 1.5})
        self.assertIsInstance(hash(context), int)
        self.assertIsInstance(hash(self.make_context()), int)

    def test_aggregate_context_rng_matches_the_base_context(self):
        base = self.make_context()
        aggregate = self.make_aggregate_context(
            entity_counts={"household": 3}, last_metrics={"gdp": 5.0}
        )

        self.assertEqual(
            base.rng("stream").getrandbits(64),
            aggregate.rng("stream").getrandbits(64),
        )

    def test_rng_stream_requires_exact_nonempty_trimmed_string(self):
        for stream in ("", " choice", "choice ", 1, True):
            with self.subTest(stream=stream):
                with self.assertRaises((TypeError, ValueError)):
                    self.make_context().rng(stream)


if __name__ == "__main__":
    unittest.main()
