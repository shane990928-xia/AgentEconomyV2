import random
import unittest

from agenteconomy_v2.core.random import SeedManager


class SeedManagerTest(unittest.TestCase):
    def test_same_root_and_stream_produce_same_seed(self):
        first = SeedManager(12345).derive_seed("labor", 1)
        second = SeedManager(12345).derive_seed("labor", 1)

        self.assertEqual(first, second)

    def test_seed_derivation_matches_golden_vectors(self):
        self.assertEqual(
            SeedManager(12345).derive_seed("labor", 1),
            7748105179926339334,
        )
        self.assertEqual(
            SeedManager(7).derive_seed(
                "\u52b3\u52a8\u529b",
                "\u9636\u6bb5:\u4e00",
            ),
            1273371677523851738,
        )

    def test_different_streams_produce_different_seed(self):
        manager = SeedManager(12345)

        self.assertNotEqual(
            manager.derive_seed("labor", 1),
            manager.derive_seed("goods", 1),
        )

    def test_delimiters_in_stream_and_step_do_not_alias(self):
        manager = SeedManager(7)

        self.assertNotEqual(
            manager.derive_seed("labor:phase", "1"),
            manager.derive_seed("labor", "phase:1"),
        )

    def test_integer_and_string_steps_do_not_alias(self):
        manager = SeedManager(7)

        self.assertNotEqual(
            manager.derive_seed("labor", 1),
            manager.derive_seed("labor", "1"),
        )

    def test_random_instances_are_reproducible(self):
        manager = SeedManager(12345)
        first_rng = manager.rng("labor", 1)
        second_rng = manager.rng("labor", 1)

        self.assertIsInstance(first_rng, random.Random)
        self.assertEqual(first_rng.random(), second_rng.random())


if __name__ == "__main__":
    unittest.main()
