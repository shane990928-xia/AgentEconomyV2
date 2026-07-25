import unittest
from dataclasses import FrozenInstanceError

from agenteconomy_v2.runtime.context import RuntimeContext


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

    def test_rng_stream_requires_exact_nonempty_trimmed_string(self):
        for stream in ("", " choice", "choice ", 1, True):
            with self.subTest(stream=stream):
                with self.assertRaises((TypeError, ValueError)):
                    self.make_context().rng(stream)


if __name__ == "__main__":
    unittest.main()
