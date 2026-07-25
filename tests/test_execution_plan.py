import unittest
from types import MappingProxyType

from agenteconomy_v2.core.experiment_spec import ExperimentSpec
from agenteconomy_v2.entities.base import Entity
from agenteconomy_v2.envs.base import ClearingResult, EnvModule
from agenteconomy_v2.policies.base import Policy
from agenteconomy_v2.runtime.errors import RuntimeAssemblyError
from agenteconomy_v2.runtime.execution_plan import (
    ExecutionPlan,
    ExecutionPlanCompiler,
)
from agenteconomy_v2.runtime.registries import (
    EnvModuleRegistration,
    EnvModuleRegistry,
    PolicyRegistration,
    PolicyRegistry,
)
from tests.test_experiment_spec import _valid_data, _valid_v2_data


class ConfigPolicy(Policy):
    parallel_safe = True

    def __init__(self, config):
        self.config = config

    def decide(self, entity, context):
        return []


class ConfigEnv(EnvModule):
    def __init__(self, config):
        self.config = config

    def clear(self, proposals, context):
        return ClearingResult()


def _compiler(policy_factory=None, env_factory=None):
    return ExecutionPlanCompiler(
        PolicyRegistry(
            [
                PolicyRegistration(
                    "rule_baseline",
                    policy_factory or (lambda config: ConfigPolicy(config)),
                )
            ]
        ),
        EnvModuleRegistry(
            [
                EnvModuleRegistration(
                    "goods_market",
                    env_factory or (lambda config: ConfigEnv(config)),
                )
            ]
        ),
    )


def _entities():
    return [
        Entity("h2", "household", {}),
        Entity("f1", "firm", {}),
        Entity("h1", "household", {}),
    ]


class ExecutionPlanCompilerTest(unittest.TestCase):
    def test_schema_v1_is_rejected_before_factories_run(self):
        calls = []
        compiler = _compiler(
            policy_factory=lambda config: calls.append("policy"),
            env_factory=lambda config: calls.append("env"),
        )

        with self.assertRaisesRegex(RuntimeAssemblyError, "schema version 2"):
            compiler.compile(ExperimentSpec.from_dict(_valid_data()), _entities())

        self.assertEqual(calls, [])

    def test_compiler_preserves_binding_route_and_schedule_semantics(self):
        data = _valid_v2_data()
        data["policy_bindings"].append(
            {
                "binding_id": "household.saving",
                "entity_type": "household",
                "policy_id": "rule_baseline",
                "config": {"budget_floor": 10},
            }
        )
        spec = ExperimentSpec.from_dict(data)

        plan = _compiler().compile(spec, _entities())

        self.assertEqual(plan.schema_version, 2)
        self.assertEqual(plan.experiment_hash, spec.content_hash())
        self.assertEqual(plan.declared_seeds, (12345, 2026))
        self.assertEqual(
            [entity.entity_id for entity in plan.entities], ["f1", "h1", "h2"]
        )
        self.assertEqual(
            [
                binding.binding_id
                for binding in plan.policies_by_entity_type["household"]
            ],
            ["household.consumption", "household.saving"],
        )
        self.assertNotEqual(
            id(plan.policies_by_entity_type["household"][0].policy),
            id(plan.policies_by_entity_type["household"][1].policy),
        )
        self.assertEqual(plan.routes_in_spec_order, spec.routes)
        self.assertEqual(
            dict(plan.route_by_action_type),
            {"buy_goods": "goods", "quote_goods": "goods"},
        )
        self.assertEqual(
            [bound.module_id for bound in plan.env_schedule],
            ["goods"],
        )
        self.assertIs(
            plan.env_schedule[0],
            plan.env_modules_by_id["goods"],
        )

    def test_directly_constructed_plan_freezes_topology_mappings(self):
        compiled = _compiler().compile(
            ExperimentSpec.from_dict(_valid_v2_data()),
            _entities(),
        )

        plan = ExecutionPlan(
            schema_version=compiled.schema_version,
            experiment_hash=compiled.experiment_hash,
            declared_seeds=compiled.declared_seeds,
            entities=compiled.entities,
            policies_by_entity_type=dict(compiled.policies_by_entity_type),
            env_modules_by_id=dict(compiled.env_modules_by_id),
            routes_in_spec_order=compiled.routes_in_spec_order,
            route_by_action_type=dict(compiled.route_by_action_type),
            env_schedule=compiled.env_schedule,
        )

        for mapping in (
            plan.policies_by_entity_type,
            plan.env_modules_by_id,
            plan.route_by_action_type,
        ):
            self.assertIsInstance(mapping, MappingProxyType)
            with self.assertRaises(TypeError):
                mapping["new"] = object()
        self.assertEqual(
            dict(plan.route_by_action_type),
            dict(compiled.route_by_action_type),
        )

    def test_topology_mappings_are_read_only(self):
        plan = _compiler().compile(
            ExperimentSpec.from_dict(_valid_v2_data()),
            _entities(),
        )

        for mapping in (
            plan.policies_by_entity_type,
            plan.env_modules_by_id,
            plan.route_by_action_type,
        ):
            self.assertIsInstance(mapping, MappingProxyType)
            with self.assertRaises(TypeError):
                mapping["new"] = object()

    def test_factory_config_is_frozen_and_configuration_errors_are_wrapped(self):
        captured = []

        def policy_factory(config):
            captured.append(config)
            config["mutate"] = True

        compiler = _compiler(policy_factory=policy_factory)
        with self.assertRaisesRegex(
            RuntimeAssemblyError,
            "policy binding household.consumption",
        ) as caught:
            compiler.compile(
                ExperimentSpec.from_dict(_valid_v2_data()),
                _entities(),
            )

        self.assertIsInstance(caught.exception.__cause__, TypeError)
        self.assertIsInstance(captured[0], MappingProxyType)

    def test_wrong_factory_return_types_are_rejected(self):
        for compiler, pattern in (
            (_compiler(policy_factory=lambda config: object()), "must return a Policy"),
            (
                _compiler(env_factory=lambda config: object()),
                "must return an EnvModule",
            ),
        ):
            with self.subTest(pattern=pattern):
                with self.assertRaisesRegex(RuntimeAssemblyError, pattern):
                    compiler.compile(
                        ExperimentSpec.from_dict(_valid_v2_data()),
                        _entities(),
                    )

    def test_shared_policy_singleton_is_rejected(self):
        singleton = ConfigPolicy(MappingProxyType({}))
        data = _valid_v2_data()
        data["policy_bindings"].append(
            {
                "binding_id": "household.saving",
                "entity_type": "household",
                "policy_id": "rule_baseline",
                "config": {},
            }
        )

        with self.assertRaisesRegex(RuntimeAssemblyError, "shared policy instance"):
            _compiler(policy_factory=lambda config: singleton).compile(
                ExperimentSpec.from_dict(data),
                _entities(),
            )

    def test_shared_environment_singleton_is_rejected(self):
        singleton = ConfigEnv(MappingProxyType({}))
        data = _valid_v2_data()
        data["env_modules"].append(
            {"module_id": "goods.audit", "module_type": "goods_market", "config": {}}
        )
        data["schedule"].append({"type": "env", "module_id": "goods.audit"})

        with self.assertRaisesRegex(
            RuntimeAssemblyError, "shared environment instance"
        ):
            _compiler(env_factory=lambda config: singleton).compile(
                ExperimentSpec.from_dict(data),
                _entities(),
            )

    def test_binding_for_absent_entity_type_is_still_compiled(self):
        plan = _compiler().compile(
            ExperimentSpec.from_dict(_valid_v2_data()),
            [],
        )

        self.assertEqual(
            [
                binding.binding_id
                for binding in plan.policies_by_entity_type["household"]
            ],
            ["household.consumption"],
        )

    def test_unexpected_factory_exceptions_propagate_unchanged(self):
        class BoomError(Exception):
            pass

        def policy_factory(config):
            raise BoomError("boom")

        with self.assertRaises(BoomError):
            _compiler(policy_factory=policy_factory).compile(
                ExperimentSpec.from_dict(_valid_v2_data()),
                _entities(),
            )

    def test_unknown_component_ids_are_rejected(self):
        data = _valid_v2_data()
        data["policy_bindings"][0]["policy_id"] = "missing_policy"
        with self.assertRaisesRegex(RuntimeAssemblyError, "unknown policy_id"):
            _compiler().compile(ExperimentSpec.from_dict(data), _entities())

        data = _valid_v2_data()
        data["env_modules"][0]["module_type"] = "missing_market"
        with self.assertRaisesRegex(RuntimeAssemblyError, "unknown module_type"):
            _compiler().compile(ExperimentSpec.from_dict(data), _entities())

    def test_compile_rejects_non_spec_inputs(self):
        with self.assertRaisesRegex(RuntimeAssemblyError, "must be an ExperimentSpec"):
            _compiler().compile(object(), _entities())

    def test_compiler_requires_exact_registry_types(self):
        policies = PolicyRegistry([])
        modules = EnvModuleRegistry([])
        with self.assertRaises(TypeError):
            ExecutionPlanCompiler(object(), modules)
        with self.assertRaises(TypeError):
            ExecutionPlanCompiler(policies, object())


if __name__ == "__main__":
    unittest.main()
