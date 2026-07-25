import unittest
from types import MappingProxyType

from agenteconomy_v2.entities.base import Entity
from agenteconomy_v2.envs.base import ClearingResult, EnvModule
from agenteconomy_v2.policies.base import Policy
from agenteconomy_v2.runtime.errors import RuntimeAssemblyError
from agenteconomy_v2.runtime.registries import (
    EntityRegistry,
    EnvModuleRegistration,
    EnvModuleRegistry,
    PolicyRegistration,
    PolicyRegistry,
)


class TestPolicy(Policy):
    def decide(self, entity, context):
        return []


class TestEnv(EnvModule):
    def clear(self, proposals, context):
        return ClearingResult()


class RuntimeRegistriesTest(unittest.TestCase):
    def test_entity_registry_sorts_and_exposes_read_only_topology(self):
        h2 = Entity("h2", "household", {"cash": 2})
        h1 = Entity("h1", "household", {"cash": 1})
        firm = Entity("f1", "firm", {})

        registry = EntityRegistry([h2, firm, h1])

        self.assertEqual(
            [entity.entity_id for entity in registry], ["f1", "h1", "h2"]
        )
        self.assertIs(registry.by_id["h1"], h1)
        self.assertEqual(registry.for_type("household"), (h1, h2))
        with self.assertRaises(TypeError):
            registry.by_id["h3"] = Entity("h3", "household")
        h1.state["cash"] = 9
        self.assertEqual(registry.by_id["h1"].state["cash"], 9)

    def test_entity_registry_rejects_invalid_items_ids_types_and_duplicates(self):
        cases = (
            [object()],
            [Entity("", "household")],
            [Entity(" h1", "household")],
            [Entity("h1", "")],
            [Entity("h1", "household"), Entity("h1", "firm")],
        )
        for entities in cases:
            with self.subTest(entities=entities):
                with self.assertRaises(RuntimeAssemblyError):
                    EntityRegistry(entities)

    def test_factory_registries_copy_entries_and_resolve_exact_ids(self):
        policy_entries = [PolicyRegistration("rule", lambda config: TestPolicy())]
        env_entries = [EnvModuleRegistration("goods", lambda config: TestEnv())]
        policies = PolicyRegistry(policy_entries)
        modules = EnvModuleRegistry(env_entries)
        policy_entries.clear()
        env_entries.clear()

        self.assertTrue(callable(policies.resolve("rule")))
        self.assertTrue(callable(modules.resolve("goods")))
        self.assertIsInstance(policies.registrations, MappingProxyType)
        self.assertIsInstance(modules.registrations, MappingProxyType)
        with self.assertRaisesRegex(
            RuntimeAssemblyError, "unknown policy_id: missing"
        ):
            policies.resolve("missing")
        with self.assertRaisesRegex(
            RuntimeAssemblyError, "unknown module_type: missing"
        ):
            modules.resolve("missing")

    def test_factory_registries_reject_invalid_duplicate_and_noncallable_entries(self):
        with self.assertRaisesRegex(RuntimeAssemblyError, "duplicate policy_id: rule"):
            PolicyRegistry(
                [
                    PolicyRegistration("rule", lambda config: TestPolicy()),
                    PolicyRegistration("rule", lambda config: TestPolicy()),
                ]
            )
        with self.assertRaisesRegex(
            RuntimeAssemblyError, "duplicate module_type: goods"
        ):
            EnvModuleRegistry(
                [
                    EnvModuleRegistration("goods", lambda config: TestEnv()),
                    EnvModuleRegistration("goods", lambda config: TestEnv()),
                ]
            )
        for entry in (
            PolicyRegistration("", lambda config: TestPolicy()),
            PolicyRegistration("rule", 1),
            EnvModuleRegistration(" goods", lambda config: TestEnv()),
            EnvModuleRegistration("goods", None),
        ):
            with self.subTest(entry=entry):
                registry_type = (
                    PolicyRegistry
                    if isinstance(entry, PolicyRegistration)
                    else EnvModuleRegistry
                )
                with self.assertRaises(RuntimeAssemblyError):
                    registry_type([entry])

    def test_factory_registries_reject_wrong_registration_types(self):
        with self.assertRaisesRegex(
            RuntimeAssemblyError, "must be a PolicyRegistration"
        ):
            PolicyRegistry([EnvModuleRegistration("goods", lambda config: TestEnv())])
        with self.assertRaisesRegex(
            RuntimeAssemblyError, "must be an EnvModuleRegistration"
        ):
            EnvModuleRegistry([PolicyRegistration("rule", lambda config: TestPolicy())])

    def test_bound_entities_freeze_identity_against_later_mutation(self):
        household = Entity("h1", "household", {})

        registry = EntityRegistry([household])
        household.entity_type = "firm"
        household.entity_id = "mutated"

        bound = registry.bound_entities
        self.assertEqual([item.entity_id for item in bound], ["h1"])
        self.assertEqual([item.entity_type for item in bound], ["household"])
        self.assertIs(bound[0].entity, household)
        with self.assertRaises(AttributeError):
            bound[0].entity_type = "firm"

    def test_entity_registry_for_type_is_strict_and_missing_types_are_empty(self):
        registry = EntityRegistry([Entity("h1", "household", {})])

        self.assertEqual(registry.for_type("firm"), ())
        self.assertEqual(len(registry), 1)
        with self.assertRaises(RuntimeAssemblyError):
            registry.for_type("")


if __name__ == "__main__":
    unittest.main()
