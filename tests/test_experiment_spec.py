import copy
from dataclasses import FrozenInstanceError, is_dataclass
import hashlib
import json
import sys
import unittest
from unittest import mock

from types import MappingProxyType

import agenteconomy_v2.core.experiment_spec as experiment_spec_module
from agenteconomy_v2.core.experiment_spec import (
    ComponentSpec,
    EntityPopulationSpec,
    EnvModuleSpec,
    EnvRouteSpec,
    EnvScheduleStepSpec,
    ExperimentSpec,
    ExperimentSpecValidationError,
    InitializationSpec,
    InvariantSpec,
    PolicyBindingSpec,
    PopulationSpec,
    TimelineSpec,
)


def _valid_data():
    return {
        "schema_version": 1,
        "experiment": {
            "name": "baseline",
            "seeds": [12345, 2026],
        },
        "timeline": {
            "initialization": {
                "build_population": True,
                "initial_matching": False,
                "initial_accounting": True,
            },
            "preheat_months": 3,
            "recorded_months": 12,
            "analysis_burnin_months": 2,
            "measurement_months": 10,
        },
        "population": {
            "builder": {
                "component_id": "synthetic_us_v1",
                "config": {"region": "US", "weights": [1, 2.5]},
            },
            "households": 100,
            "firms": 80,
        },
        "groups": {"control": {"tax_rate": 0.2}},
        "policy_bindings": [
            {
                "binding_id": "household.consumption",
                "entity_type": "household",
                "policy_id": "rule_baseline",
                "config": {"budget_floor": 0},
            }
        ],
        "env_modules": [
            {
                "module_id": "goods",
                "module_type": "goods_market",
                "config": {"currency": "USD"},
            }
        ],
        "schedule": [{"type": "env", "module_id": "goods"}],
        "metrics": ["gdp", "unemployment"],
    }


def _valid_v2_data():
    data = _valid_data()
    data["schema_version"] = 2
    data["routes"] = [
        {"action_type": "buy_goods", "module_id": "goods"},
        {"action_type": "quote_goods", "module_id": "goods"},
    ]
    return data


def _valid_v3_data():
    data = _valid_v2_data()
    data["schema_version"] = 3
    data["timeline"] = {
        "initialization": {
            "build_population": True,
            "initial_matching": False,
            "initial_accounting": True,
        },
        "recorded_months": 12,
        "analysis_burnin_months": 2,
        "measurement_months": 10,
    }
    data["population"] = {
        "builder": {
            "component_id": "synthetic_us_v1",
            "config": {"region": "US", "weights": [1, 2.5]},
        },
        "counts": {"household": 100, "firm": 80, "bank": 1, "government": 1},
    }
    data["invariants"] = [
        {
            "invariant_id": "expenditure_closure",
            "tolerance": 1e-09,
            "scale_reference": "gdp",
        }
    ]
    return data


def _empty_economy_data():
    return {
        "schema_version": 1,
        "experiment": {"name": "empty", "seeds": [0]},
        "timeline": {
            "initialization": {
                "build_population": False,
                "initial_matching": False,
                "initial_accounting": False,
            },
            "preheat_months": 0,
            "recorded_months": 1,
            "analysis_burnin_months": 1,
            "measurement_months": 0,
        },
        "population": {
            "builder": {"component_id": "empty", "config": {}},
            "households": 0,
            "firms": 0,
        },
        "groups": {},
        "policy_bindings": [],
        "env_modules": [],
        "schedule": [],
        "metrics": [],
    }


def _reverse_object_keys(value):
    if type(value) is dict:
        return {
            key: _reverse_object_keys(value[key])
            for key in reversed(list(value))
        }
    if type(value) is list:
        return [_reverse_object_keys(item) for item in value]
    return value


def _canonical_json_with_int_limit_disabled(value):
    get_limit = getattr(sys, "get_int_max_str_digits", None)
    set_limit = getattr(sys, "set_int_max_str_digits", None)
    if get_limit is None or set_limit is None:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )

    previous_limit = get_limit()
    set_limit(0)
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    finally:
        set_limit(previous_limit)


def _open_json_object_with_container_depth(depth):
    value = "leaf"
    for _ in range(depth - 1):
        value = [value]
    return {"nested": value}


class _DictSubclass(dict):
    pass


class _HostileValue:
    def __repr__(self):
        raise AssertionError("invalid values must not be rendered")


class ExperimentSpecTest(unittest.TestCase):
    def assert_invalid(self, data, pattern=None):
        with self.assertRaises(ExperimentSpecValidationError) as caught:
            ExperimentSpec.from_dict(data)

        message = str(caught.exception)
        self.assertTrue(message.startswith("$"), message)
        if pattern is not None:
            self.assertRegex(message, pattern)
        return message

    def test_valid_spec_round_trips_to_typed_frozen_values_and_plain_json(self):
        data = _valid_data()

        spec = ExperimentSpec.from_dict(data)

        expected_types = (
            InitializationSpec,
            TimelineSpec,
            ComponentSpec,
            PopulationSpec,
            PolicyBindingSpec,
            EnvModuleSpec,
            EnvScheduleStepSpec,
            ExperimentSpec,
        )
        for value_type in expected_types:
            with self.subTest(value_type=value_type.__name__):
                self.assertTrue(is_dataclass(value_type))
                self.assertTrue(value_type.__dataclass_params__.frozen)
        self.assertEqual(spec.schema_version, 1)
        self.assertEqual(spec.name, "baseline")
        self.assertEqual(spec.seeds, (12345, 2026))
        self.assertEqual(spec.timeline.measurement_months, 10)
        self.assertEqual(spec.population.builder.component_id, "synthetic_us_v1")
        self.assertEqual(spec.schedule[0].type, "env")
        self.assertEqual(spec.to_dict(), data)
        self.assertIs(type(spec.to_dict()), dict)
        self.assertIs(type(spec.to_dict()["experiment"]["seeds"]), list)
        self.assertIs(
            type(spec.to_dict()["population"]["builder"]["config"]),
            dict,
        )
        self.assertIs(
            type(spec.to_dict()["population"]["builder"]["config"]["weights"]),
            list,
        )

    def test_empty_economy_with_empty_schedule_is_valid(self):
        data = _empty_economy_data()

        spec = ExperimentSpec.from_dict(data)

        self.assertEqual(spec.to_dict(), data)
        self.assertEqual(spec.population.households, 0)
        self.assertEqual(spec.population.firms, 0)
        self.assertEqual(spec.timeline.measurement_months, 0)
        self.assertEqual(spec.env_modules, ())
        self.assertEqual(spec.schedule, ())

    def test_typed_objects_require_exact_dicts_and_exact_fields(self):
        exact_dict_cases = []
        root = _DictSubclass(_valid_data())
        exact_dict_cases.append(("root", root, r"\$: must be an object"))

        experiment = _valid_data()
        experiment["experiment"] = _DictSubclass(experiment["experiment"])
        exact_dict_cases.append(
            ("experiment", experiment, r"\$\.experiment: must be an object")
        )

        initialization = _valid_data()
        initialization["timeline"]["initialization"] = _DictSubclass(
            initialization["timeline"]["initialization"]
        )
        exact_dict_cases.append(
            (
                "initialization",
                initialization,
                r"\$\.timeline\.initialization: must be an object",
            )
        )

        binding = _valid_data()
        binding["policy_bindings"][0] = _DictSubclass(
            binding["policy_bindings"][0]
        )
        exact_dict_cases.append(
            (
                "binding",
                binding,
                r"\$\.policy_bindings\[0\]: must be an object",
            )
        )

        for label, data, pattern in exact_dict_cases:
            with self.subTest(case=label):
                self.assert_invalid(data, pattern)

        missing_root = _valid_data()
        del missing_root["metrics"]
        self.assert_invalid(missing_root, r"\$: missing fields: metrics")

        unknown_root = _valid_data()
        unknown_root["extra"] = None
        self.assert_invalid(unknown_root, r"\$: unknown fields: extra")

        missing_nested = _valid_data()
        del missing_nested["population"]["builder"]["config"]
        self.assert_invalid(
            missing_nested,
            r"\$\.population\.builder: missing fields: config",
        )

        unknown_nested = _valid_data()
        unknown_nested["schedule"][0]["extra"] = 1
        self.assert_invalid(
            unknown_nested,
            r"\$\.schedule\[0\]: unknown fields: extra",
        )

    def test_schema_version_is_an_exact_supported_integer(self):
        for label, value in (
            ("bool", True),
            ("float", 1.0),
            ("string", "1"),
            ("older", 0),
            ("newer", 4),
        ):
            with self.subTest(case=label):
                data = _valid_data()
                data["schema_version"] = value
                self.assert_invalid(data, r"\$\.schema_version:")

    def test_initialization_flags_are_exact_booleans(self):
        for label, value in (
            ("zero", 0),
            ("one", 1),
            ("string", "true"),
            ("none", None),
        ):
            with self.subTest(case=label):
                data = _valid_data()
                data["timeline"]["initialization"]["build_population"] = value
                self.assert_invalid(
                    data,
                    r"\$\.timeline\.initialization\.build_population: "
                    r"must be a boolean",
                )

    def test_typed_arrays_require_exact_lists(self):
        cases = (
            (
                "seeds",
                lambda data: data["experiment"].__setitem__(
                    "seeds", (12345, 2026)
                ),
                r"\$\.experiment\.seeds",
            ),
            (
                "policy_bindings",
                lambda data: data.__setitem__(
                    "policy_bindings", tuple(data["policy_bindings"])
                ),
                r"\$\.policy_bindings",
            ),
            (
                "env_modules",
                lambda data: data.__setitem__(
                    "env_modules", tuple(data["env_modules"])
                ),
                r"\$\.env_modules",
            ),
            (
                "schedule",
                lambda data: data.__setitem__(
                    "schedule", tuple(data["schedule"])
                ),
                r"\$\.schedule",
            ),
            (
                "metrics",
                lambda data: data.__setitem__("metrics", tuple(data["metrics"])),
                r"\$\.metrics",
            ),
        )
        for label, mutate, path in cases:
            with self.subTest(field=label):
                data = _valid_data()
                mutate(data)
                self.assert_invalid(data, path + r": must be an array")

    def test_seeds_are_nonempty_unique_ordered_exact_integers(self):
        for label, seeds in (
            ("empty", []),
            ("duplicate", [12345, 12345]),
            ("bool", [True]),
            ("float", [1.0]),
            ("string", ["12345"]),
        ):
            with self.subTest(case=label):
                data = _valid_data()
                data["experiment"]["seeds"] = seeds
                self.assert_invalid(data, r"\$\.experiment\.seeds")

        reordered = _valid_data()
        reordered["experiment"]["seeds"].reverse()
        self.assertEqual(
            ExperimentSpec.from_dict(reordered).seeds,
            (2026, 12345),
        )

    def test_timeline_exact_integers_and_invariants_are_enforced(self):
        cases = (
            ("preheat_months", -1),
            ("recorded_months", 0),
            ("analysis_burnin_months", -1),
            ("analysis_burnin_months", 13),
            ("measurement_months", 9),
            ("recorded_months", True),
            ("recorded_months", 12.0),
            ("analysis_burnin_months", "2"),
        )
        for field_name, value in cases:
            with self.subTest(field=field_name, value_type=type(value).__name__):
                data = _valid_data()
                data["timeline"][field_name] = value
                self.assert_invalid(data, rf"\$\.timeline\.{field_name}:")

        boundary = _valid_data()
        boundary["timeline"]["analysis_burnin_months"] = 12
        boundary["timeline"]["measurement_months"] = 0
        self.assertEqual(
            ExperimentSpec.from_dict(boundary).timeline.measurement_months,
            0,
        )

    def test_population_counts_are_nonnegative_exact_integers(self):
        for field_name in ("households", "firms"):
            for label, value in (
                ("negative", -1),
                ("bool", True),
                ("float", 0.0),
                ("string", "0"),
            ):
                with self.subTest(field=field_name, case=label):
                    data = _valid_data()
                    data["population"][field_name] = value
                    self.assert_invalid(
                        data,
                        rf"\$\.population\.{field_name}:",
                    )

    def test_names_ids_group_ids_and_metrics_are_strict_strings(self):
        cases = (
            (
                "name",
                lambda data: data["experiment"].__setitem__("name", " "),
                r"\$\.experiment\.name",
            ),
            (
                "builder",
                lambda data: data["population"]["builder"].__setitem__(
                    "component_id", " empty"
                ),
                r"\$\.population\.builder\.component_id",
            ),
            (
                "binding_id",
                lambda data: data["policy_bindings"][0].__setitem__(
                    "binding_id", ""
                ),
                r"\$\.policy_bindings\[0\]\.binding_id",
            ),
            (
                "entity_type",
                lambda data: data["policy_bindings"][0].__setitem__(
                    "entity_type", " household"
                ),
                r"\$\.policy_bindings\[0\]\.entity_type",
            ),
            (
                "policy_id",
                lambda data: data["policy_bindings"][0].__setitem__(
                    "policy_id", 7
                ),
                r"\$\.policy_bindings\[0\]\.policy_id",
            ),
            (
                "module_id",
                lambda data: data["env_modules"][0].__setitem__(
                    "module_id", "goods "
                ),
                r"\$\.env_modules\[0\]\.module_id",
            ),
            (
                "module_type",
                lambda data: data["env_modules"][0].__setitem__(
                    "module_type", None
                ),
                r"\$\.env_modules\[0\]\.module_type",
            ),
            (
                "schedule_module_id",
                lambda data: data["schedule"][0].__setitem__(
                    "module_id", " goods"
                ),
                r"\$\.schedule\[0\]\.module_id",
            ),
            (
                "metric",
                lambda data: data["metrics"].__setitem__(0, "gdp "),
                r"\$\.metrics\[0\]",
            ),
            (
                "group",
                lambda data: data.__setitem__(
                    "groups", {" control": data["groups"]["control"]}
                ),
                r"\$\.groups",
            ),
        )
        for label, mutate, path in cases:
            with self.subTest(field=label):
                data = _valid_data()
                mutate(data)
                self.assert_invalid(data, path + r":")

    def test_open_configs_accept_recursive_finite_json_without_coercion(self):
        data = _valid_data()
        data["population"]["builder"]["config"] = {
            "none": None,
            "bool": False,
            "int": 1,
            "float": 1.0,
            "text": "value",
            "array": [None, True, 2, 2.5, "x", {"nested": []}],
            "object": {"child": {}},
        }

        exported = ExperimentSpec.from_dict(data).to_dict()

        self.assertEqual(exported, data)
        self.assertIs(type(exported["population"]["builder"]["config"]["int"]), int)
        self.assertIs(
            type(exported["population"]["builder"]["config"]["float"]),
            float,
        )

    def test_open_json_container_depth_is_bounded_before_construction(self):
        accepted = _valid_data()
        accepted["population"]["builder"]["config"] = (
            _open_json_object_with_container_depth(128)
        )

        spec = ExperimentSpec.from_dict(accepted)

        self.assertEqual(spec.to_dict(), accepted)
        self.assertIs(type(spec.canonical_json()), str)
        self.assertRegex(spec.content_hash(), r"^[0-9a-f]{64}$")

        rejected = _valid_data()
        rejected["population"]["builder"]["config"] = (
            _open_json_object_with_container_depth(129)
        )
        self.assert_invalid(
            rejected,
            r": JSON nesting exceeds 128 container levels$",
        )

    def test_open_json_rejects_nonfinite_unsupported_keys_cycles_and_bad_text(self):
        for label, value in (
            ("nan", float("nan")),
            ("positive_infinity", float("inf")),
            ("negative_infinity", float("-inf")),
            ("bytes", b"x"),
            ("custom", _HostileValue()),
        ):
            with self.subTest(case=label):
                data = _valid_data()
                data["population"]["builder"]["config"] = {"value": value}
                self.assert_invalid(
                    data,
                    r"\$\.population\.builder\.config\[\"value\"\]:",
                )

        non_string_key = _valid_data()
        non_string_key["policy_bindings"][0]["config"] = {1: "value"}
        self.assert_invalid(non_string_key, r"object keys must be strings")

        cycle = {}
        cycle["self"] = cycle
        cyclic_group = _valid_data()
        cyclic_group["groups"]["control"] = cycle
        self.assert_invalid(cyclic_group, r"cyclic reference")

        invalid_text = _valid_data()
        invalid_text["env_modules"][0]["config"] = {"value": "\ud800"}
        self.assert_invalid(invalid_text, r"valid UTF-8 text")

    def test_open_json_rejects_lone_surrogate_keys_with_stable_path(self):
        data = _valid_data()
        data["groups"]["control"] = {"\ud800": "value"}

        self.assert_invalid(
            data,
            r'^\$\.groups\["control"\]: must be valid UTF-8 text$',
        )

    def test_shared_acyclic_json_values_are_copied_and_frozen_per_location(self):
        shared_dict = {"items": [1, {"value": 2}]}
        shared_list = [{"value": 3}, 4]
        data = _valid_data()
        data["population"]["builder"]["config"] = {
            "left": shared_dict,
            "right": shared_dict,
        }
        data["groups"]["control"] = {
            "first": shared_list,
            "second": shared_list,
        }

        spec = ExperimentSpec.from_dict(data)
        original_hash = spec.content_hash()

        left = spec.population.builder.config["left"]
        right = spec.population.builder.config["right"]
        first = spec.groups["control"]["first"]
        second = spec.groups["control"]["second"]
        self.assertIsNot(left, right)
        self.assertIsNot(first, second)
        self.assertEqual(left["items"][1]["value"], 2)
        self.assertEqual(right["items"][1]["value"], 2)
        self.assertEqual(first[0]["value"], 3)
        self.assertEqual(second[0]["value"], 3)

        shared_dict["items"][1]["value"] = 99
        shared_dict["items"].append("mutated")
        shared_list[0]["value"] = 99
        shared_list.append("mutated")

        self.assertEqual(left["items"][1]["value"], 2)
        self.assertEqual(right["items"], (1, {"value": 2}))
        self.assertEqual(first[0]["value"], 3)
        self.assertEqual(second, ({"value": 3}, 4))
        self.assertEqual(spec.content_hash(), original_hash)

    def test_group_bodies_and_all_component_configs_must_be_exact_objects(self):
        cases = (
            (
                "group",
                lambda data: data["groups"].__setitem__("control", []),
                r"\$\.groups\[\"control\"\]",
            ),
            (
                "builder",
                lambda data: data["population"]["builder"].__setitem__(
                    "config", []
                ),
                r"\$\.population\.builder\.config",
            ),
            (
                "policy",
                lambda data: data["policy_bindings"][0].__setitem__(
                    "config", None
                ),
                r"\$\.policy_bindings\[0\]\.config",
            ),
            (
                "env",
                lambda data: data["env_modules"][0].__setitem__(
                    "config", _DictSubclass({"currency": "USD"})
                ),
                r"\$\.env_modules\[0\]\.config",
            ),
        )
        for label, mutate, path in cases:
            with self.subTest(case=label):
                data = _valid_data()
                mutate(data)
                self.assert_invalid(data, path + r": must be an object")

    def test_binding_module_and_metric_ids_are_unique(self):
        duplicate_binding = _valid_data()
        duplicate_binding["policy_bindings"].append(
            copy.deepcopy(duplicate_binding["policy_bindings"][0])
        )
        self.assert_invalid(duplicate_binding, r"binding_id must be unique")

        duplicate_module = _valid_data()
        duplicate_module["env_modules"].append(
            copy.deepcopy(duplicate_module["env_modules"][0])
        )
        self.assert_invalid(duplicate_module, r"module_id must be unique")

        duplicate_metric = _valid_data()
        duplicate_metric["metrics"].append("gdp")
        self.assert_invalid(duplicate_metric, r"metric IDs must be unique")

    def test_schedule_is_an_exact_env_module_bijection(self):
        unknown = _valid_data()
        unknown["schedule"][0]["module_id"] = "missing"
        self.assert_invalid(unknown, r"unknown env module")

        missing = _valid_data()
        missing["schedule"] = []
        self.assert_invalid(missing, r"missing env modules: goods")

        duplicate = _valid_data()
        duplicate["schedule"].append({"type": "env", "module_id": "goods"})
        self.assert_invalid(duplicate, r"scheduled more than once")

        unsupported = _valid_data()
        unsupported["schedule"][0]["type"] = "policy"
        self.assert_invalid(unsupported, r"only 'env' is supported")

        empty_modules_with_schedule = _empty_economy_data()
        empty_modules_with_schedule["schedule"] = [
            {"type": "env", "module_id": "goods"}
        ]
        self.assert_invalid(empty_modules_with_schedule, r"unknown env module")

    def test_input_output_dataclasses_and_internal_json_are_deeply_immutable(self):
        data = _valid_data()
        spec = ExperimentSpec.from_dict(data)
        original_dict = spec.to_dict()
        original_hash = spec.content_hash()

        data["population"]["builder"]["config"]["weights"].append(99)
        data["groups"]["control"]["tax_rate"] = 0.9
        data["policy_bindings"][0]["config"]["budget_floor"] = 99
        data["metrics"].append("inflation")

        exported = spec.to_dict()
        exported["population"]["builder"]["config"]["region"] = "CA"
        exported["groups"]["control"]["tax_rate"] = 0.8
        exported["policy_bindings"][0]["config"]["budget_floor"] = 88
        exported["metrics"].append("inflation")

        with self.assertRaises(FrozenInstanceError):
            spec.name = "changed"
        with self.assertRaises(TypeError):
            spec.population.builder.config["region"] = "CA"
        with self.assertRaises(TypeError):
            spec.population.builder.config["weights"][0] = 99
        with self.assertRaises(TypeError):
            spec.groups["control"]["tax_rate"] = 0.8

        self.assertEqual(spec.to_dict(), original_dict)
        self.assertEqual(spec.content_hash(), original_hash)
        self.assertEqual(spec.metrics, ("gdp", "unemployment"))
        self.assertEqual(spec.population.builder.config["weights"], (1, 2.5))
        self.assertEqual(spec.groups["control"]["tax_rate"], 0.2)

    def test_hash_ignores_all_object_key_order(self):
        data = _valid_data()
        reordered = _reverse_object_keys(data)

        self.assertEqual(
            ExperimentSpec.from_dict(data).content_hash(),
            ExperimentSpec.from_dict(reordered).content_hash(),
        )

    def test_hash_preserves_every_ordered_list(self):
        data = _valid_data()
        data["policy_bindings"].append(
            {
                "binding_id": "firm.production",
                "entity_type": "firm",
                "policy_id": "producer_baseline",
                "config": {},
            }
        )
        data["env_modules"].append(
            {
                "module_id": "labor",
                "module_type": "labor_market",
                "config": {},
            }
        )
        data["schedule"].append({"type": "env", "module_id": "labor"})
        original_hash = ExperimentSpec.from_dict(data).content_hash()

        reversals = (
            ("seeds", lambda value: value["experiment"]["seeds"].reverse()),
            (
                "config list",
                lambda value: value["population"]["builder"]["config"][
                    "weights"
                ].reverse(),
            ),
            ("bindings", lambda value: value["policy_bindings"].reverse()),
            ("modules", lambda value: value["env_modules"].reverse()),
            ("schedule", lambda value: value["schedule"].reverse()),
            ("metrics", lambda value: value["metrics"].reverse()),
        )
        for label, reverse in reversals:
            with self.subTest(list_name=label):
                changed = copy.deepcopy(data)
                reverse(changed)
                self.assertNotEqual(
                    ExperimentSpec.from_dict(changed).content_hash(),
                    original_hash,
                )

    def test_hash_distinguishes_integer_and_float_config_values(self):
        integer_data = _valid_data()
        integer_data["groups"]["control"]["value"] = 1
        float_data = copy.deepcopy(integer_data)
        float_data["groups"]["control"]["value"] = 1.0

        self.assertNotEqual(
            ExperimentSpec.from_dict(integer_data).content_hash(),
            ExperimentSpec.from_dict(float_data).content_hash(),
        )

    def test_equality_uses_type_aware_canonical_content(self):
        for label, left_value, right_value in (
            ("integer_float", 1, 1.0),
            ("boolean_integer", False, 0),
            ("negative_zero_positive_zero", -0.0, 0.0),
        ):
            with self.subTest(case=label):
                left_data = _valid_data()
                left_data["groups"]["control"]["value"] = left_value
                right_data = copy.deepcopy(left_data)
                right_data["groups"]["control"]["value"] = right_value

                left = ExperimentSpec.from_dict(left_data)
                right = ExperimentSpec.from_dict(right_data)

                self.assertNotEqual(left, right)
                self.assertNotEqual(left.content_hash(), right.content_hash())

        data = _valid_data()
        spec = ExperimentSpec.from_dict(data)
        reordered = ExperimentSpec.from_dict(_reverse_object_keys(data))
        self.assertEqual(spec, reordered)
        self.assertNotEqual(spec, data)
        self.assertIsNone(ExperimentSpec.__hash__)
        with self.assertRaises(TypeError):
            hash(spec)

    def test_nested_config_value_objects_use_canonical_equality(self):
        integer_data = _valid_data()
        integer_data["population"]["builder"]["config"] = {
            "nested": {"second": 2, "first": 1},
            "value": 1,
        }
        integer_data["policy_bindings"][0]["config"] = {"value": 1}
        integer_data["env_modules"][0]["config"] = {"value": 1}

        float_data = copy.deepcopy(integer_data)
        float_data["population"]["builder"]["config"]["value"] = 1.0
        float_data["policy_bindings"][0]["config"]["value"] = 1.0
        float_data["env_modules"][0]["config"]["value"] = 1.0

        integer_spec = ExperimentSpec.from_dict(integer_data)
        same_spec = ExperimentSpec.from_dict(
            _reverse_object_keys(integer_data)
        )
        float_spec = ExperimentSpec.from_dict(float_data)
        cases = (
            (
                "component",
                ComponentSpec,
                integer_spec.population.builder,
                same_spec.population.builder,
                float_spec.population.builder,
            ),
            (
                "population",
                PopulationSpec,
                integer_spec.population,
                same_spec.population,
                float_spec.population,
            ),
            (
                "policy_binding",
                PolicyBindingSpec,
                integer_spec.policy_bindings[0],
                same_spec.policy_bindings[0],
                float_spec.policy_bindings[0],
            ),
            (
                "env_module",
                EnvModuleSpec,
                integer_spec.env_modules[0],
                same_spec.env_modules[0],
                float_spec.env_modules[0],
            ),
        )
        for label, value_type, integer, same, floating in cases:
            with self.subTest(value_type=label):
                self.assertEqual(integer, same)
                self.assertNotEqual(integer, floating)
                self.assertNotEqual(integer, integer.to_dict())
                self.assertIsNone(value_type.__hash__)
                with self.assertRaises(TypeError):
                    hash(integer)

    def test_unbounded_exact_integers_keep_validation_and_hashing_total(self):
        huge_positive = 10**5000 + 123456789
        huge_negative = -(10**5100) + 987654321
        another_huge_positive = 10**5200 + 42
        marker_zero = "\x00AgentEconomyV2 canonical integer 0\x00"
        marker_one = "\x00AgentEconomyV2 canonical integer 1\x00"
        marker_strings = [
            f"\x00AgentEconomyV2 canonical integer {index}\x00"
            for index in range(10)
        ]
        embedded_marker_text = "|".join(
            f'"{marker}"' for marker in marker_strings
        )
        embedded_marker_key = f'prefix"{marker_strings[2]}"suffix'

        invalid_timeline = _valid_data()
        invalid_timeline["timeline"]["recorded_months"] = huge_positive
        invalid_timeline["timeline"]["analysis_burnin_months"] = 0
        invalid_timeline["timeline"]["measurement_months"] = 0
        self.assert_invalid(
            invalid_timeline,
            r"\$\.timeline\.measurement_months:",
        )

        data = _valid_data()
        data["groups"]["control"] = {
            marker_zero: {
                "marker_text": marker_one,
                "numbers": [
                    huge_positive,
                    {"negative": huge_negative},
                ],
                "embedded_marker_text": embedded_marker_text,
            },
            embedded_marker_key: "marker-like key",
            "nested": {"positive": another_huge_positive},
        }
        data["population"]["builder"]["config"]["nested_huge"] = [
            {"positive": huge_positive},
            huge_negative,
        ]
        spec = ExperimentSpec.from_dict(data)

        get_limit = getattr(sys, "get_int_max_str_digits", None)
        normal_limit = get_limit() if get_limit is not None else None
        if normal_limit not in (None, 0):
            with self.assertRaises(ValueError):
                json.dumps(
                    spec.to_dict(),
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                    allow_nan=False,
                )

        actual = spec.canonical_json()
        expected = _canonical_json_with_int_limit_disabled(spec.to_dict())
        if get_limit is not None:
            self.assertEqual(get_limit(), normal_limit)

        self.assertEqual(actual, expected)
        self.assertEqual(
            spec.content_hash(),
            hashlib.sha256(expected.encode("utf-8")).hexdigest(),
        )

    def test_many_unbounded_integers_use_one_full_text_replacement_pass(self):
        get_limit = getattr(sys, "get_int_max_str_digits", None)
        if get_limit is None or get_limit() == 0:
            self.skipTest("requires an active integer string digit limit")

        class CountingCanonical(str):
            replacement_passes = 0

            def replace(self, old, new, count=-1):
                type(self).replacement_passes += 1
                replaced = super().replace(old, new, count)
                return type(self)(replaced)

        data = _valid_data()
        huge = 10**5000
        data["groups"]["control"] = {
            "values": [huge + index for index in range(80)]
        }
        spec = ExperimentSpec.from_dict(data)
        normal_limit = get_limit()
        original_dump = experiment_spec_module._canonical_dump

        def counting_dump(value):
            return CountingCanonical(original_dump(value))

        with mock.patch.object(
            experiment_spec_module,
            "_canonical_dump",
            side_effect=counting_dump,
        ):
            actual = spec.canonical_json()

        self.assertEqual(get_limit(), normal_limit)
        self.assertLessEqual(CountingCanonical.replacement_passes, 1)
        self.assertEqual(
            actual,
            _canonical_json_with_int_limit_disabled(spec.to_dict()),
        )

    def test_canonical_json_and_hash_are_pinned(self):
        spec = ExperimentSpec.from_dict(_valid_data())
        expected_json = (
            '{"env_modules":[{"config":{"currency":"USD"},"module_id":"goods",'
            '"module_type":"goods_market"}],"experiment":{"name":"baseline",'
            '"seeds":[12345,2026]},"groups":{"control":{"tax_rate":0.2}},'
            '"metrics":["gdp","unemployment"],"policy_bindings":'
            '[{"binding_id":"household.consumption","config":{"budget_floor":0},'
            '"entity_type":"household","policy_id":"rule_baseline"}],'
            '"population":{"builder":{"component_id":"synthetic_us_v1","config":'
            '{"region":"US","weights":[1,2.5]}},"firms":80,"households":100},'
            '"schedule":[{"module_id":"goods","type":"env"}],"schema_version":1,'
            '"timeline":{"analysis_burnin_months":2,"initialization":'
            '{"build_population":true,"initial_accounting":true,'
            '"initial_matching":false},"measurement_months":10,'
            '"preheat_months":3,"recorded_months":12}}'
        )

        self.assertEqual(spec.canonical_json(), expected_json)
        self.assertEqual(
            spec.content_hash(),
            "047fbcd34c3216d72306415a0d761e5e8c442e5dc254240a59c4985e7a926014",
        )

    def test_schema_v1_rejects_routes_and_schema_v2_requires_routes(self):
        v1_with_routes = _valid_data()
        v1_with_routes["routes"] = []
        self.assert_invalid(v1_with_routes, r"\$: unknown fields: routes")

        v2_without_routes = _valid_data()
        v2_without_routes["schema_version"] = 2
        self.assert_invalid(v2_without_routes, r"\$: missing fields: routes")

    def test_schema_v2_round_trips_frozen_typed_routes(self):
        data = _valid_v2_data()

        spec = ExperimentSpec.from_dict(data)

        self.assertEqual(spec.schema_version, 2)
        self.assertEqual(
            spec.routes,
            (
                EnvRouteSpec(action_type="buy_goods", module_id="goods"),
                EnvRouteSpec(action_type="quote_goods", module_id="goods"),
            ),
        )
        self.assertTrue(EnvRouteSpec.__dataclass_params__.frozen)
        self.assertEqual(spec.to_dict(), data)

    def test_routes_require_exact_list_exact_objects_and_exact_fields(self):
        wrong_list = _valid_v2_data()
        wrong_list["routes"] = tuple(wrong_list["routes"])
        self.assert_invalid(wrong_list, r"\$\.routes: must be an array")

        wrong_object = _valid_v2_data()
        wrong_object["routes"][0] = _DictSubclass(wrong_object["routes"][0])
        self.assert_invalid(wrong_object, r"\$\.routes\[0\]: must be an object")

        missing = _valid_v2_data()
        del missing["routes"][0]["module_id"]
        self.assert_invalid(
            missing,
            r"\$\.routes\[0\]: missing fields: module_id",
        )

        unknown = _valid_v2_data()
        unknown["routes"][0]["priority"] = 1
        self.assert_invalid(
            unknown,
            r"\$\.routes\[0\]: unknown fields: priority",
        )

    def test_route_identifiers_are_strict(self):
        for field_name, value in (
            ("action_type", ""),
            ("action_type", " buy_goods"),
            ("action_type", 1),
            ("module_id", "goods "),
            ("module_id", True),
        ):
            with self.subTest(field_name=field_name, value=value):
                data = _valid_v2_data()
                data["routes"][0][field_name] = value
                self.assert_invalid(data, rf"\$\.routes\[0\]\.{field_name}")

    def test_route_action_types_are_unique_and_modules_must_exist(self):
        duplicate = _valid_v2_data()
        duplicate["routes"][1]["action_type"] = "buy_goods"
        self.assert_invalid(
            duplicate,
            r"\$\.routes\[1\]\.action_type: action_type must be unique",
        )

        unknown = _valid_v2_data()
        unknown["routes"][0]["module_id"] = "labor"
        self.assert_invalid(
            unknown,
            r"\$\.routes\[0\]\.module_id: references an unknown env module",
        )

    def test_empty_routes_and_unowned_scheduled_environment_are_valid(self):
        data = _valid_v2_data()
        data["routes"] = []

        spec = ExperimentSpec.from_dict(data)

        self.assertEqual(spec.routes, ())
        self.assertEqual(spec.env_modules[0].module_id, "goods")
        self.assertEqual(spec.schedule[0].module_id, "goods")
        self.assertEqual(spec.to_dict(), data)

    def test_schema_v2_canonical_json_and_hash_are_pinned(self):
        spec = ExperimentSpec.from_dict(_valid_v2_data())

        expected_json = (
            '{"env_modules":[{"config":{"currency":"USD"},"module_id":"goods",'
            '"module_type":"goods_market"}],"experiment":{"name":"baseline",'
            '"seeds":[12345,2026]},"groups":{"control":{"tax_rate":0.2}},'
            '"metrics":["gdp","unemployment"],"policy_bindings":'
            '[{"binding_id":"household.consumption","config":{"budget_floor":0},'
            '"entity_type":"household","policy_id":"rule_baseline"}],'
            '"population":{"builder":{"component_id":"synthetic_us_v1",'
            '"config":{"region":"US","weights":[1,2.5]}},"firms":80,'
            '"households":100},"routes":[{"action_type":"buy_goods",'
            '"module_id":"goods"},{"action_type":"quote_goods",'
            '"module_id":"goods"}],"schedule":[{"module_id":"goods",'
            '"type":"env"}],"schema_version":2,"timeline":'
            '{"analysis_burnin_months":2,"initialization":'
            '{"build_population":true,"initial_accounting":true,'
            '"initial_matching":false},"measurement_months":10,'
            '"preheat_months":3,"recorded_months":12}}'
        )
        self.assertEqual(spec.canonical_json(), expected_json)
        self.assertEqual(
            spec.content_hash(),
            "88c147b8d32ed7fa506a81b8c2d0a7e0103b15b5a547421fb93e9887a89deffd",
        )

    def test_route_object_key_order_is_nonsemantic_but_route_order_is_semantic(self):
        original = _valid_v2_data()
        reversed_route_keys = copy.deepcopy(original)
        reversed_route_keys["routes"] = [
            {"module_id": route["module_id"], "action_type": route["action_type"]}
            for route in reversed_route_keys["routes"]
        ]
        reversed_route_order = copy.deepcopy(original)
        reversed_route_order["routes"].reverse()

        original_spec = ExperimentSpec.from_dict(original)
        key_reordered_spec = ExperimentSpec.from_dict(reversed_route_keys)
        list_reordered_spec = ExperimentSpec.from_dict(reversed_route_order)

        self.assertEqual(
            original_spec.content_hash(), key_reordered_spec.content_hash()
        )
        self.assertNotEqual(
            original_spec.content_hash(), list_reordered_spec.content_hash()
        )

    def test_public_spec_types_are_exported(self):
        self.assertIn("EnvRouteSpec", experiment_spec_module.__all__)
        for name in experiment_spec_module.__all__:
            with self.subTest(name=name):
                self.assertTrue(hasattr(experiment_spec_module, name))

    def test_schema_v1_pinned_hash_remains_unchanged_after_v2_support(self):
        spec = ExperimentSpec.from_dict(_valid_data())

        self.assertNotIn("routes", spec.to_dict())
        self.assertEqual(spec.routes, ())
        self.assertEqual(
            spec.content_hash(),
            "047fbcd34c3216d72306415a0d761e5e8c442e5dc254240a59c4985e7a926014",
        )

    def test_v1_and_v2_pinned_hashes_survive_v3_support(self):
        self.assertEqual(
            ExperimentSpec.from_dict(_valid_data()).content_hash(),
            "047fbcd34c3216d72306415a0d761e5e8c442e5dc254240a59c4985e7a926014",
        )
        self.assertEqual(
            ExperimentSpec.from_dict(_valid_v2_data()).content_hash(),
            "88c147b8d32ed7fa506a81b8c2d0a7e0103b15b5a547421fb93e9887a89deffd",
        )

    def test_schema_v3_round_trips_generic_population_counts(self):
        data = _valid_v3_data()

        spec = ExperimentSpec.from_dict(data)

        self.assertEqual(spec.schema_version, 3)
        self.assertEqual(
            dict(spec.population.counts),
            {"household": 100, "firm": 80, "bank": 1, "government": 1},
        )
        self.assertIsInstance(spec.population.counts, MappingProxyType)
        self.assertEqual(spec.population.builder.component_id, "synthetic_us_v1")
        self.assertEqual(spec.to_dict(), data)

    def test_schema_v3_population_counts_are_strict(self):
        missing_counts = _valid_v3_data()
        del missing_counts["population"]["counts"]
        self.assert_invalid(
            missing_counts, r"\$\.population: missing fields: counts"
        )

        legacy_fields = _valid_v3_data()
        legacy_fields["population"]["households"] = 100
        self.assert_invalid(
            legacy_fields, r"\$\.population: unknown fields: households"
        )

        not_object = _valid_v3_data()
        not_object["population"]["counts"] = []
        self.assert_invalid(not_object, r"\$\.population\.counts: must be an object")

        for label, value in (
            ("float", 1.0),
            ("bool", True),
            ("string", "10"),
        ):
            with self.subTest(case=label):
                data = _valid_v3_data()
                data["population"]["counts"]["household"] = value
                self.assert_invalid(data, r"\$\.population\.counts")

        negative = _valid_v3_data()
        negative["population"]["counts"]["household"] = -1
        self.assert_invalid(negative, r"must be at least 0")

        bad_key = _valid_v3_data()
        bad_key["population"]["counts"][" household"] = 1
        self.assert_invalid(bad_key, r"\$\.population\.counts")

    def test_schema_v3_allows_zero_counts_and_empty_counts(self):
        zero = _valid_v3_data()
        zero["population"]["counts"] = {"household": 0}
        self.assertEqual(
            dict(ExperimentSpec.from_dict(zero).population.counts),
            {"household": 0},
        )

        empty = _valid_v3_data()
        empty["population"]["counts"] = {}
        self.assertEqual(dict(ExperimentSpec.from_dict(empty).population.counts), {})

    def test_schema_v3_counts_key_order_is_not_semantic(self):
        original = _valid_v3_data()
        reordered = copy.deepcopy(original)
        reordered["population"]["counts"] = {
            key: original["population"]["counts"][key]
            for key in reversed(list(original["population"]["counts"]))
        }

        self.assertEqual(
            ExperimentSpec.from_dict(original).content_hash(),
            ExperimentSpec.from_dict(reordered).content_hash(),
        )

    def test_schema_v3_counts_values_are_semantic(self):
        base = ExperimentSpec.from_dict(_valid_v3_data())
        scaled_data = _valid_v3_data()
        scaled_data["population"]["counts"]["household"] = 1000

        self.assertNotEqual(
            base.content_hash(),
            ExperimentSpec.from_dict(scaled_data).content_hash(),
        )

    def test_schema_v3_timeline_drops_preheat_months(self):
        with_preheat = _valid_v3_data()
        with_preheat["timeline"]["preheat_months"] = 3
        self.assert_invalid(
            with_preheat, r"\$\.timeline: unknown fields: preheat_months"
        )

        spec = ExperimentSpec.from_dict(_valid_v3_data())
        self.assertFalse(hasattr(spec.timeline, "preheat_months"))
        self.assertEqual(spec.timeline.recorded_months, 12)
        self.assertEqual(spec.timeline.analysis_burnin_months, 2)
        self.assertEqual(spec.timeline.measurement_months, 10)

    def test_schema_v1_and_v2_still_require_preheat_months(self):
        for factory in (_valid_data, _valid_v2_data):
            with self.subTest(factory=factory.__name__):
                data = factory()
                del data["timeline"]["preheat_months"]
                self.assert_invalid(
                    data, r"\$\.timeline: missing fields: preheat_months"
                )

    def test_schema_v3_requires_invariants_and_validates_entries(self):
        missing = _valid_v3_data()
        del missing["invariants"]
        self.assert_invalid(missing, r"\$: missing fields: invariants")

        empty = _valid_v3_data()
        empty["invariants"] = []
        self.assertEqual(ExperimentSpec.from_dict(empty).invariants, ())

        not_array = _valid_v3_data()
        not_array["invariants"] = {}
        self.assert_invalid(not_array, r"\$\.invariants: must be an array")

        unknown_field = _valid_v3_data()
        unknown_field["invariants"][0]["severity"] = "high"
        self.assert_invalid(
            unknown_field, r"\$\.invariants\[0\]: unknown fields: severity"
        )

        duplicate = _valid_v3_data()
        duplicate["invariants"].append(dict(duplicate["invariants"][0]))
        self.assert_invalid(
            duplicate,
            r"\$\.invariants\[1\]\.invariant_id: invariant_id must be unique",
        )

        unknown_metric = _valid_v3_data()
        unknown_metric["invariants"][0]["scale_reference"] = "not_a_metric"
        self.assert_invalid(
            unknown_metric,
            r"\$\.invariants\[0\]\.scale_reference: references an undeclared metric",
        )

    def test_schema_v3_invariant_tolerance_must_be_a_positive_finite_number(self):
        for label, value in (
            ("zero", 0.0),
            ("negative", -1e-09),
            ("bool", True),
            ("string", "1e-9"),
            ("nan", float("nan")),
            ("inf", float("inf")),
        ):
            with self.subTest(case=label):
                data = _valid_v3_data()
                data["invariants"][0]["tolerance"] = value
                self.assert_invalid(data, r"\$\.invariants\[0\]\.tolerance")

        integer_tolerance = _valid_v3_data()
        integer_tolerance["invariants"][0]["tolerance"] = 1
        spec = ExperimentSpec.from_dict(integer_tolerance)
        self.assertEqual(spec.invariants[0].tolerance, 1)

    def test_schema_v3_rejects_a_tolerance_that_cannot_be_a_float(self):
        data = _valid_v3_data()
        data["invariants"][0]["tolerance"] = 10 ** 5000
        self.assert_invalid(data, r"\$\.invariants\[0\]\.tolerance")

    def test_schema_v3_invariant_order_is_semantic(self):
        data = _valid_v3_data()
        data["metrics"] = ["gdp", "unemployment", "gross_output"]
        data["invariants"] = [
            {
                "invariant_id": "expenditure_closure",
                "tolerance": 1e-09,
                "scale_reference": "gdp",
            },
            {
                "invariant_id": "intermediate_input_closure",
                "tolerance": 1e-09,
                "scale_reference": "gross_output",
            },
        ]
        reversed_data = copy.deepcopy(data)
        reversed_data["invariants"].reverse()

        self.assertNotEqual(
            ExperimentSpec.from_dict(data).content_hash(),
            ExperimentSpec.from_dict(reversed_data).content_hash(),
        )

    def test_schema_v1_and_v2_reject_invariants(self):
        for factory in (_valid_data, _valid_v2_data):
            with self.subTest(factory=factory.__name__):
                data = factory()
                data["invariants"] = []
                self.assert_invalid(data, r"\$: unknown fields: invariants")

    def test_schema_v3_canonical_json_and_hash_are_pinned(self):
        spec = ExperimentSpec.from_dict(_valid_v3_data())

        expected_json = (
            '{"env_modules":[{"config":{"currency":"USD"},"module_id":"goods",'
            '"module_type":"goods_market"}],"experiment":{"name":"baseline",'
            '"seeds":[12345,2026]},"groups":{"control":{"tax_rate":0.2}},'
            '"invariants":[{"invariant_id":"expenditure_closure",'
            '"scale_reference":"gdp","tolerance":1e-09}],'
            '"metrics":["gdp","unemployment"],"policy_bindings":'
            '[{"binding_id":"household.consumption","config":{"budget_floor":0},'
            '"entity_type":"household","policy_id":"rule_baseline"}],'
            '"population":{"builder":{"component_id":"synthetic_us_v1",'
            '"config":{"region":"US","weights":[1,2.5]}},"counts":'
            '{"bank":1,"firm":80,"government":1,"household":100}},'
            '"routes":[{"action_type":"buy_goods","module_id":"goods"},'
            '{"action_type":"quote_goods","module_id":"goods"}],'
            '"schedule":[{"module_id":"goods","type":"env"}],"schema_version":3,'
            '"timeline":{"analysis_burnin_months":2,"initialization":'
            '{"build_population":true,"initial_accounting":true,'
            '"initial_matching":false},"measurement_months":10,'
            '"recorded_months":12}}'
        )
        self.assertEqual(spec.canonical_json(), expected_json)
        self.assertEqual(
            spec.content_hash(),
            hashlib.sha256(expected_json.encode("utf-8")).hexdigest(),
        )


if __name__ == "__main__":
    unittest.main()
