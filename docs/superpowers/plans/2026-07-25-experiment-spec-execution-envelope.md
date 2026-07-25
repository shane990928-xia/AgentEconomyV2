# AgentEconomyV2 ExperimentSpec Execution Envelope Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a strict, immutable, versioned `ExperimentSpec` execution envelope and bind every spec-backed `RunManifest` to its canonical SHA-256 hash.

**Architecture:** Raw JSON-shaped dictionaries enter only through `ExperimentSpec.from_dict()`, which validates closed typed sections, freezes all open JSON config, and exposes deterministic serialization and hashing. The existing `RunManifest` remains backward compatible; a new factory selects one declared seed and stores the spec hash in the existing `experiment_hash` field.

**Tech Stack:** Python 3.10+, standard library only, frozen dataclasses, `MappingProxyType`, JSON/SHA-256, `unittest`.

**Repository rule:** Do not commit or push. The current migration branch intentionally contains untracked migration work, and the user has not authorized git publication.

---

## File Structure

- Create: `agenteconomy_v2/core/experiment_spec.py` - strict schema value objects, recursive JSON freezing, canonical serialization, and hashing.
- Create: `tests/test_experiment_spec.py` - schema, immutability, reference integrity, and hash contract tests.
- Modify: `agenteconomy_v2/core/manifest.py` - `RunManifest.for_experiment()` and `experiment_spec_hash` alias.
- Modify: `tests/test_manifest.py` - manifest/spec binding and compatibility tests.
- Modify: `README.md` - document the execution-envelope boundary and point to the design.

## Task 1: Strict ExperimentSpec Schema and Canonical Hash

**Files:**

- Create: `tests/test_experiment_spec.py`
- Create: `agenteconomy_v2/core/experiment_spec.py`

- [ ] **Step 1: Write the failing schema tests**

Create `tests/test_experiment_spec.py`:

```python
import copy
import unittest

from agenteconomy_v2.core.experiment_spec import (
    ExperimentSpec,
    ExperimentSpecValidationError,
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


def _reverse_object_keys(value):
    if type(value) is dict:
        return {
            key: _reverse_object_keys(value[key])
            for key in reversed(list(value))
        }
    if type(value) is list:
        return [_reverse_object_keys(item) for item in value]
    return value


class ExperimentSpecTest(unittest.TestCase):
    def test_valid_spec_round_trips_to_plain_json_types(self):
        data = _valid_data()

        spec = ExperimentSpec.from_dict(data)

        self.assertEqual(spec.schema_version, 1)
        self.assertEqual(spec.name, "baseline")
        self.assertEqual(spec.seeds, (12345, 2026))
        self.assertEqual(spec.timeline.measurement_months, 10)
        self.assertEqual(spec.population.builder.component_id, "synthetic_us_v1")
        self.assertEqual(spec.schedule[0].type, "env")
        self.assertEqual(spec.to_dict(), data)
        self.assertIs(type(spec.to_dict()["metrics"]), list)

    def test_root_and_typed_sections_reject_missing_and_unknown_fields(self):
        missing = _valid_data()
        del missing["metrics"]
        with self.assertRaisesRegex(
            ExperimentSpecValidationError,
            r"\$: missing fields: metrics",
        ):
            ExperimentSpec.from_dict(missing)

        unknown = _valid_data()
        unknown["extra"] = None
        with self.assertRaisesRegex(
            ExperimentSpecValidationError,
            r"\$: unknown fields: extra",
        ):
            ExperimentSpec.from_dict(unknown)

        nested_unknown = _valid_data()
        nested_unknown["timeline"]["extra"] = 1
        with self.assertRaisesRegex(
            ExperimentSpecValidationError,
            r"\$\.timeline: unknown fields: extra",
        ):
            ExperimentSpec.from_dict(nested_unknown)

    def test_schema_version_is_exact_supported_integer(self):
        for value in (True, 1.0, "1", 2):
            with self.subTest(value=value):
                data = _valid_data()
                data["schema_version"] = value
                with self.assertRaises(ExperimentSpecValidationError):
                    ExperimentSpec.from_dict(data)

    def test_initialization_flags_are_exact_booleans(self):
        for value in (0, 1, "true", None):
            with self.subTest(value=value):
                data = _valid_data()
                data["timeline"]["initialization"]["build_population"] = value
                with self.assertRaisesRegex(
                    ExperimentSpecValidationError,
                    "must be a boolean",
                ):
                    ExperimentSpec.from_dict(data)

    def test_typed_arrays_reject_non_list_values(self):
        data = _valid_data()
        data["experiment"]["seeds"] = (12345, 2026)

        with self.assertRaisesRegex(
            ExperimentSpecValidationError,
            "must be an array",
        ):
            ExperimentSpec.from_dict(data)

    def test_seeds_are_nonempty_unique_exact_integers(self):
        cases = ([], [12345, 12345], [True], [1.0], ["12345"])
        for seeds in cases:
            with self.subTest(seeds=seeds):
                data = _valid_data()
                data["experiment"]["seeds"] = seeds
                with self.assertRaises(ExperimentSpecValidationError):
                    ExperimentSpec.from_dict(data)

    def test_timeline_invariants_are_enforced(self):
        cases = (
            ("preheat_months", -1),
            ("recorded_months", 0),
            ("analysis_burnin_months", -1),
            ("analysis_burnin_months", 13),
            ("measurement_months", 9),
            ("recorded_months", True),
            ("recorded_months", 12.0),
        )
        for field_name, value in cases:
            with self.subTest(field=field_name, value=value):
                data = _valid_data()
                data["timeline"][field_name] = value
                with self.assertRaises(ExperimentSpecValidationError):
                    ExperimentSpec.from_dict(data)

    def test_population_counts_are_nonnegative_exact_integers(self):
        for value in (-1, True, 100.0, "100"):
            with self.subTest(value=value):
                data = _valid_data()
                data["population"]["households"] = value
                with self.assertRaises(ExperimentSpecValidationError):
                    ExperimentSpec.from_dict(data)

    def test_names_and_ids_are_nonempty_without_outer_whitespace(self):
        cases = (
            ("name", lambda data: data["experiment"].__setitem__("name", " ")),
            (
                "builder",
                lambda data: data["population"]["builder"].__setitem__(
                    "component_id", " empty"
                ),
            ),
            (
                "binding",
                lambda data: data["policy_bindings"][0].__setitem__(
                    "binding_id", ""
                ),
            ),
            (
                "metric",
                lambda data: data["metrics"].__setitem__(0, "gdp "),
            ),
        )
        for name, mutate in cases:
            with self.subTest(case=name):
                data = _valid_data()
                mutate(data)
                with self.assertRaises(ExperimentSpecValidationError):
                    ExperimentSpec.from_dict(data)

    def test_open_json_rejects_nonfinite_and_unsupported_values(self):
        for value in (float("nan"), float("inf"), float("-inf"), b"x", object()):
            with self.subTest(type=type(value).__name__):
                data = _valid_data()
                data["population"]["builder"]["config"] = {"value": value}
                with self.assertRaises(ExperimentSpecValidationError):
                    ExperimentSpec.from_dict(data)

        data = _valid_data()
        data["population"]["builder"]["config"] = {1: "value"}
        with self.assertRaisesRegex(
            ExperimentSpecValidationError,
            "object keys must be strings",
        ):
            ExperimentSpec.from_dict(data)

    def test_open_json_rejects_cycles(self):
        cycle = {}
        cycle["self"] = cycle
        data = _valid_data()
        data["groups"]["control"] = cycle

        with self.assertRaisesRegex(
            ExperimentSpecValidationError,
            "cyclic reference",
        ):
            ExperimentSpec.from_dict(data)

    def test_group_bodies_and_component_configs_must_be_objects(self):
        data = _valid_data()
        data["groups"]["control"] = []
        with self.assertRaisesRegex(
            ExperimentSpecValidationError,
            "must be an object",
        ):
            ExperimentSpec.from_dict(data)

        data = _valid_data()
        data["env_modules"][0]["config"] = []
        with self.assertRaisesRegex(
            ExperimentSpecValidationError,
            "must be an object",
        ):
            ExperimentSpec.from_dict(data)

    def test_binding_module_and_metric_ids_are_unique(self):
        duplicate_binding = _valid_data()
        duplicate_binding["policy_bindings"].append(
            copy.deepcopy(duplicate_binding["policy_bindings"][0])
        )
        with self.assertRaisesRegex(
            ExperimentSpecValidationError,
            "binding_id must be unique",
        ):
            ExperimentSpec.from_dict(duplicate_binding)

        duplicate_module = _valid_data()
        duplicate_module["env_modules"].append(
            copy.deepcopy(duplicate_module["env_modules"][0])
        )
        with self.assertRaisesRegex(
            ExperimentSpecValidationError,
            "module_id must be unique",
        ):
            ExperimentSpec.from_dict(duplicate_module)

        duplicate_metric = _valid_data()
        duplicate_metric["metrics"].append("gdp")
        with self.assertRaisesRegex(
            ExperimentSpecValidationError,
            "metric IDs must be unique",
        ):
            ExperimentSpec.from_dict(duplicate_metric)

    def test_schedule_references_each_declared_env_once(self):
        unknown = _valid_data()
        unknown["schedule"][0]["module_id"] = "missing"
        with self.assertRaisesRegex(
            ExperimentSpecValidationError,
            "unknown env module",
        ):
            ExperimentSpec.from_dict(unknown)

        missing = _valid_data()
        missing["schedule"] = []
        with self.assertRaisesRegex(
            ExperimentSpecValidationError,
            "missing env modules: goods",
        ):
            ExperimentSpec.from_dict(missing)

        duplicate = _valid_data()
        duplicate["schedule"].append({"type": "env", "module_id": "goods"})
        with self.assertRaisesRegex(
            ExperimentSpecValidationError,
            "scheduled more than once",
        ):
            ExperimentSpec.from_dict(duplicate)

        unsupported = _valid_data()
        unsupported["schedule"][0]["type"] = "policy"
        with self.assertRaisesRegex(
            ExperimentSpecValidationError,
            "only 'env' is supported",
        ):
            ExperimentSpec.from_dict(unsupported)

    def test_input_output_and_internal_config_are_defensively_immutable(self):
        data = _valid_data()
        spec = ExperimentSpec.from_dict(data)
        original_hash = spec.content_hash()

        data["population"]["builder"]["config"]["weights"].append(99)
        data["groups"]["control"]["tax_rate"] = 0.9
        data["metrics"].append("inflation")

        exported = spec.to_dict()
        exported["population"]["builder"]["config"]["region"] = "CA"
        exported["metrics"].append("inflation")

        with self.assertRaises(TypeError):
            spec.population.builder.config["region"] = "CA"

        self.assertEqual(spec.content_hash(), original_hash)
        self.assertEqual(spec.metrics, ("gdp", "unemployment"))
        self.assertEqual(spec.population.builder.config["weights"], (1, 2.5))
        self.assertEqual(spec.groups["control"]["tax_rate"], 0.2)

    def test_hash_ignores_object_key_order_but_preserves_list_order(self):
        data = _valid_data()
        reordered = _reverse_object_keys(data)

        self.assertEqual(
            ExperimentSpec.from_dict(data).content_hash(),
            ExperimentSpec.from_dict(reordered).content_hash(),
        )

        reordered["metrics"] = list(reversed(reordered["metrics"]))
        self.assertNotEqual(
            ExperimentSpec.from_dict(data).content_hash(),
            ExperimentSpec.from_dict(reordered).content_hash(),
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


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the new test module and verify RED**

Run:

```bash
/bin/python3.10 -m unittest tests.test_experiment_spec -v
```

Expected: import error because `agenteconomy_v2.core.experiment_spec` does not exist.

- [ ] **Step 3: Implement the strict schema and immutable JSON representation**

Create `agenteconomy_v2/core/experiment_spec.py`:

```python
from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, ClassVar

__all__ = [
    "ComponentSpec",
    "EnvModuleSpec",
    "EnvScheduleStepSpec",
    "ExperimentSpec",
    "ExperimentSpecValidationError",
    "InitializationSpec",
    "PolicyBindingSpec",
    "PopulationSpec",
    "TimelineSpec",
]


class ExperimentSpecValidationError(ValueError):
    pass


def _fail(path: str, reason: str) -> None:
    raise ExperimentSpecValidationError(f"{path}: {reason}")


def _object(value: Any, path: str) -> dict[str, Any]:
    if type(value) is not dict:
        _fail(path, "must be an object")
    for key in value:
        if type(key) is not str:
            _fail(path, "object keys must be strings")
    return value


def _typed_object(
    value: Any,
    path: str,
    required_fields: frozenset[str],
) -> dict[str, Any]:
    data = _object(value, path)
    fields = set(data)
    missing = sorted(required_fields - fields)
    if missing:
        _fail(path, f"missing fields: {', '.join(missing)}")
    unknown = sorted(fields - required_fields)
    if unknown:
        _fail(path, f"unknown fields: {', '.join(unknown)}")
    return data


def _array(value: Any, path: str) -> list[Any]:
    if type(value) is not list:
        _fail(path, "must be an array")
    return value


def _identifier(value: Any, path: str) -> str:
    if type(value) is not str:
        _fail(path, "must be a string")
    if not value or value != value.strip():
        _fail(path, "must be nonempty without outer whitespace")
    return value


def _integer(value: Any, path: str) -> int:
    if type(value) is not int:
        _fail(path, "must be an integer")
    return value


def _boolean(value: Any, path: str) -> bool:
    if type(value) is not bool:
        _fail(path, "must be a boolean")
    return value


def _key_path(path: str, key: str) -> str:
    return f"{path}[{json.dumps(key, ensure_ascii=False)}]"


def _freeze_json(value: Any, path: str, active: set[int]) -> Any:
    if value is None:
        return None
    if type(value) is bool:
        return value
    if type(value) is int:
        return value
    if type(value) is float:
        if not math.isfinite(value):
            _fail(path, "must be a finite JSON number")
        return value
    if type(value) is str:
        return value
    if type(value) is dict:
        marker = id(value)
        if marker in active:
            _fail(path, "cyclic reference is not valid JSON")
        active.add(marker)
        try:
            for key in value:
                if type(key) is not str:
                    _fail(path, "object keys must be strings")
            frozen = {
                key: _freeze_json(value[key], _key_path(path, key), active)
                for key in sorted(value)
            }
            return MappingProxyType(frozen)
        finally:
            active.remove(marker)
    if type(value) is list:
        marker = id(value)
        if marker in active:
            _fail(path, "cyclic reference is not valid JSON")
        active.add(marker)
        try:
            return tuple(
                _freeze_json(item, f"{path}[{index}]", active)
                for index, item in enumerate(value)
            )
        finally:
            active.remove(marker)
    _fail(path, "must contain only JSON values")


def _freeze_object(value: Any, path: str) -> Mapping[str, Any]:
    _object(value, path)
    return _freeze_json(value, path, set())


def _thaw_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _thaw_json(item) for key, item in value.items()}
    if type(value) is tuple:
        return [_thaw_json(item) for item in value]
    return value


@dataclass(frozen=True)
class InitializationSpec:
    build_population: bool
    initial_matching: bool
    initial_accounting: bool

    @classmethod
    def _from_dict(cls, value: Any, path: str) -> InitializationSpec:
        data = _typed_object(
            value,
            path,
            frozenset(
                {
                    "build_population",
                    "initial_matching",
                    "initial_accounting",
                }
            ),
        )
        return cls(
            build_population=_boolean(
                data["build_population"], f"{path}.build_population"
            ),
            initial_matching=_boolean(
                data["initial_matching"], f"{path}.initial_matching"
            ),
            initial_accounting=_boolean(
                data["initial_accounting"], f"{path}.initial_accounting"
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "build_population": self.build_population,
            "initial_matching": self.initial_matching,
            "initial_accounting": self.initial_accounting,
        }


@dataclass(frozen=True)
class TimelineSpec:
    initialization: InitializationSpec
    preheat_months: int
    recorded_months: int
    analysis_burnin_months: int
    measurement_months: int

    @classmethod
    def _from_dict(cls, value: Any, path: str) -> TimelineSpec:
        data = _typed_object(
            value,
            path,
            frozenset(
                {
                    "initialization",
                    "preheat_months",
                    "recorded_months",
                    "analysis_burnin_months",
                    "measurement_months",
                }
            ),
        )
        preheat = _integer(data["preheat_months"], f"{path}.preheat_months")
        recorded = _integer(data["recorded_months"], f"{path}.recorded_months")
        burnin = _integer(
            data["analysis_burnin_months"],
            f"{path}.analysis_burnin_months",
        )
        measurement = _integer(
            data["measurement_months"],
            f"{path}.measurement_months",
        )
        if preheat < 0:
            _fail(f"{path}.preheat_months", "must be at least 0")
        if recorded <= 0:
            _fail(f"{path}.recorded_months", "must be greater than 0")
        if burnin < 0 or burnin > recorded:
            _fail(
                f"{path}.analysis_burnin_months",
                "must be between 0 and recorded_months",
            )
        expected_measurement = recorded - burnin
        if measurement != expected_measurement:
            _fail(
                f"{path}.measurement_months",
                f"must equal recorded_months - analysis_burnin_months ({expected_measurement})",
            )
        return cls(
            initialization=InitializationSpec._from_dict(
                data["initialization"], f"{path}.initialization"
            ),
            preheat_months=preheat,
            recorded_months=recorded,
            analysis_burnin_months=burnin,
            measurement_months=measurement,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "initialization": self.initialization.to_dict(),
            "preheat_months": self.preheat_months,
            "recorded_months": self.recorded_months,
            "analysis_burnin_months": self.analysis_burnin_months,
            "measurement_months": self.measurement_months,
        }


@dataclass(frozen=True)
class ComponentSpec:
    component_id: str
    config: Mapping[str, Any]

    @classmethod
    def _from_dict(cls, value: Any, path: str) -> ComponentSpec:
        data = _typed_object(
            value,
            path,
            frozenset({"component_id", "config"}),
        )
        return cls(
            component_id=_identifier(
                data["component_id"], f"{path}.component_id"
            ),
            config=_freeze_object(data["config"], f"{path}.config"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "component_id": self.component_id,
            "config": _thaw_json(self.config),
        }


@dataclass(frozen=True)
class PopulationSpec:
    builder: ComponentSpec
    households: int
    firms: int

    @classmethod
    def _from_dict(cls, value: Any, path: str) -> PopulationSpec:
        data = _typed_object(
            value,
            path,
            frozenset({"builder", "households", "firms"}),
        )
        households = _integer(data["households"], f"{path}.households")
        firms = _integer(data["firms"], f"{path}.firms")
        if households < 0:
            _fail(f"{path}.households", "must be at least 0")
        if firms < 0:
            _fail(f"{path}.firms", "must be at least 0")
        return cls(
            builder=ComponentSpec._from_dict(data["builder"], f"{path}.builder"),
            households=households,
            firms=firms,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "builder": self.builder.to_dict(),
            "households": self.households,
            "firms": self.firms,
        }


@dataclass(frozen=True)
class PolicyBindingSpec:
    binding_id: str
    entity_type: str
    policy_id: str
    config: Mapping[str, Any]

    @classmethod
    def _from_dict(cls, value: Any, path: str) -> PolicyBindingSpec:
        data = _typed_object(
            value,
            path,
            frozenset({"binding_id", "entity_type", "policy_id", "config"}),
        )
        return cls(
            binding_id=_identifier(data["binding_id"], f"{path}.binding_id"),
            entity_type=_identifier(data["entity_type"], f"{path}.entity_type"),
            policy_id=_identifier(data["policy_id"], f"{path}.policy_id"),
            config=_freeze_object(data["config"], f"{path}.config"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "binding_id": self.binding_id,
            "entity_type": self.entity_type,
            "policy_id": self.policy_id,
            "config": _thaw_json(self.config),
        }


@dataclass(frozen=True)
class EnvModuleSpec:
    module_id: str
    module_type: str
    config: Mapping[str, Any]

    @classmethod
    def _from_dict(cls, value: Any, path: str) -> EnvModuleSpec:
        data = _typed_object(
            value,
            path,
            frozenset({"module_id", "module_type", "config"}),
        )
        return cls(
            module_id=_identifier(data["module_id"], f"{path}.module_id"),
            module_type=_identifier(data["module_type"], f"{path}.module_type"),
            config=_freeze_object(data["config"], f"{path}.config"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "module_id": self.module_id,
            "module_type": self.module_type,
            "config": _thaw_json(self.config),
        }


@dataclass(frozen=True)
class EnvScheduleStepSpec:
    type: str
    module_id: str

    @classmethod
    def _from_dict(cls, value: Any, path: str) -> EnvScheduleStepSpec:
        data = _typed_object(
            value,
            path,
            frozenset({"type", "module_id"}),
        )
        step_type = _identifier(data["type"], f"{path}.type")
        if step_type != "env":
            _fail(f"{path}.type", "only 'env' is supported in schema version 1")
        return cls(
            type=step_type,
            module_id=_identifier(data["module_id"], f"{path}.module_id"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {"type": self.type, "module_id": self.module_id}


@dataclass(frozen=True)
class ExperimentSpec:
    SUPPORTED_SCHEMA_VERSION: ClassVar[int] = 1

    schema_version: int
    name: str
    seeds: tuple[int, ...]
    timeline: TimelineSpec
    population: PopulationSpec
    groups: Mapping[str, Mapping[str, Any]]
    policy_bindings: tuple[PolicyBindingSpec, ...]
    env_modules: tuple[EnvModuleSpec, ...]
    schedule: tuple[EnvScheduleStepSpec, ...]
    metrics: tuple[str, ...]

    @classmethod
    def from_dict(cls, value: Any) -> ExperimentSpec:
        data = _typed_object(
            value,
            "$",
            frozenset(
                {
                    "schema_version",
                    "experiment",
                    "timeline",
                    "population",
                    "groups",
                    "policy_bindings",
                    "env_modules",
                    "schedule",
                    "metrics",
                }
            ),
        )
        schema_version = _integer(data["schema_version"], "$.schema_version")
        if schema_version != cls.SUPPORTED_SCHEMA_VERSION:
            _fail("$.schema_version", "unsupported schema version")

        experiment = _typed_object(
            data["experiment"],
            "$.experiment",
            frozenset({"name", "seeds"}),
        )
        seed_values = _array(experiment["seeds"], "$.experiment.seeds")
        if not seed_values:
            _fail("$.experiment.seeds", "must not be empty")
        seeds: list[int] = []
        seen_seeds: set[int] = set()
        for index, value in enumerate(seed_values):
            seed = _integer(value, f"$.experiment.seeds[{index}]")
            if seed in seen_seeds:
                _fail("$.experiment.seeds", "must contain unique values")
            seen_seeds.add(seed)
            seeds.append(seed)

        groups_data = _object(data["groups"], "$.groups")
        groups: dict[str, Mapping[str, Any]] = {}
        for group_id in sorted(groups_data):
            _identifier(group_id, "$.groups group ID")
            groups[group_id] = _freeze_object(
                groups_data[group_id],
                _key_path("$.groups", group_id),
            )

        binding_values = _array(data["policy_bindings"], "$.policy_bindings")
        bindings: list[PolicyBindingSpec] = []
        binding_ids: set[str] = set()
        for index, value in enumerate(binding_values):
            binding = PolicyBindingSpec._from_dict(
                value, f"$.policy_bindings[{index}]"
            )
            if binding.binding_id in binding_ids:
                _fail(
                    f"$.policy_bindings[{index}].binding_id",
                    "binding_id must be unique",
                )
            binding_ids.add(binding.binding_id)
            bindings.append(binding)

        module_values = _array(data["env_modules"], "$.env_modules")
        modules: list[EnvModuleSpec] = []
        module_ids: set[str] = set()
        for index, value in enumerate(module_values):
            module = EnvModuleSpec._from_dict(value, f"$.env_modules[{index}]")
            if module.module_id in module_ids:
                _fail(
                    f"$.env_modules[{index}].module_id",
                    "module_id must be unique",
                )
            module_ids.add(module.module_id)
            modules.append(module)

        schedule_values = _array(data["schedule"], "$.schedule")
        schedule: list[EnvScheduleStepSpec] = []
        scheduled_ids: set[str] = set()
        for index, value in enumerate(schedule_values):
            step = EnvScheduleStepSpec._from_dict(value, f"$.schedule[{index}]")
            if step.module_id not in module_ids:
                _fail(
                    f"$.schedule[{index}].module_id",
                    "references an unknown env module",
                )
            if step.module_id in scheduled_ids:
                _fail(
                    f"$.schedule[{index}].module_id",
                    "env module is scheduled more than once",
                )
            scheduled_ids.add(step.module_id)
            schedule.append(step)
        missing_modules = sorted(module_ids - scheduled_ids)
        if missing_modules:
            _fail("$.schedule", f"missing env modules: {', '.join(missing_modules)}")

        metric_values = _array(data["metrics"], "$.metrics")
        metrics: list[str] = []
        metric_ids: set[str] = set()
        for index, value in enumerate(metric_values):
            metric = _identifier(value, f"$.metrics[{index}]")
            if metric in metric_ids:
                _fail("$.metrics", "metric IDs must be unique")
            metric_ids.add(metric)
            metrics.append(metric)

        return cls(
            schema_version=schema_version,
            name=_identifier(experiment["name"], "$.experiment.name"),
            seeds=tuple(seeds),
            timeline=TimelineSpec._from_dict(data["timeline"], "$.timeline"),
            population=PopulationSpec._from_dict(
                data["population"], "$.population"
            ),
            groups=MappingProxyType(groups),
            policy_bindings=tuple(bindings),
            env_modules=tuple(modules),
            schedule=tuple(schedule),
            metrics=tuple(metrics),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "experiment": {
                "name": self.name,
                "seeds": list(self.seeds),
            },
            "timeline": self.timeline.to_dict(),
            "population": self.population.to_dict(),
            "groups": _thaw_json(self.groups),
            "policy_bindings": [
                binding.to_dict() for binding in self.policy_bindings
            ],
            "env_modules": [module.to_dict() for module in self.env_modules],
            "schedule": [step.to_dict() for step in self.schedule],
            "metrics": list(self.metrics),
        }

    def canonical_json(self) -> str:
        return json.dumps(
            self.to_dict(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )

    def content_hash(self) -> str:
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()
```

- [ ] **Step 4: Run the new test module and verify GREEN**

Run:

```bash
/bin/python3.10 -m unittest tests.test_experiment_spec -v
```

Expected: 18 tests pass with zero failures.

- [ ] **Step 5: Run the existing kernel tests for regression coverage**

Run:

```bash
/bin/python3.10 -m unittest tests.test_random tests.test_locking tests.test_atomic_io tests.test_event_store tests.test_scheduler -v
```

Expected: all existing kernel tests pass unchanged.

- [ ] **Step 6: Review the Task 1 diff without committing**

Run:

```bash
git diff --check
git status --short
```

Expected: no whitespace errors; only the planned untracked migration files remain.

## Task 2: RunManifest Hash Binding

**Files:**

- Modify: `tests/test_manifest.py`
- Modify: `agenteconomy_v2/core/manifest.py`

- [ ] **Step 1: Add failing manifest factory tests**

Append the following imports and helpers to `tests/test_manifest.py`:

```python
from agenteconomy_v2.core.experiment_spec import ExperimentSpec


def _make_empty_experiment_spec():
    return ExperimentSpec.from_dict(
        {
            "schema_version": 1,
            "experiment": {"name": "empty", "seeds": [12345, 2026]},
            "timeline": {
                "initialization": {
                    "build_population": False,
                    "initial_matching": False,
                    "initial_accounting": False,
                },
                "preheat_months": 0,
                "recorded_months": 1,
                "analysis_burnin_months": 0,
                "measurement_months": 1,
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
    )
```

Add these methods to `RunManifestTest`:

```python
    def test_for_experiment_binds_canonical_hash_and_alias(self):
        spec = _make_empty_experiment_spec()

        manifest = RunManifest.for_experiment(
            spec,
            run_id="empty-12345",
            root_seed=12345,
            code_hash="code",
            data_hash="data",
            policy_hash="policy",
        )

        self.assertEqual(manifest.experiment_hash, spec.content_hash())
        self.assertEqual(manifest.experiment_spec_hash, spec.content_hash())
        self.assertEqual(manifest.root_seed, 12345)
        self.assertNotIn("experiment_spec_hash", manifest.to_dict())
        self.assertEqual(manifest.to_dict()["experiment_hash"], spec.content_hash())

    def test_for_experiment_requires_declared_exact_integer_seed(self):
        spec = _make_empty_experiment_spec()

        with self.assertRaisesRegex(TypeError, "root_seed must be an exact integer"):
            RunManifest.for_experiment(
                spec,
                run_id="bad-bool",
                root_seed=True,
            )

        with self.assertRaisesRegex(ValueError, "root_seed is not declared"):
            RunManifest.for_experiment(
                spec,
                run_id="bad-member",
                root_seed=7777,
            )

    def test_for_experiment_requires_experiment_spec_instance(self):
        with self.assertRaisesRegex(TypeError, "spec must be an ExperimentSpec"):
            RunManifest.for_experiment(
                {"not": "a spec"},
                run_id="bad-spec",
                root_seed=12345,
            )

    def test_for_experiment_copies_metadata_mapping(self):
        spec = _make_empty_experiment_spec()
        metadata = {"scenario": "baseline"}

        manifest = RunManifest.for_experiment(
            spec,
            run_id="empty-12345",
            root_seed=12345,
            metadata=metadata,
        )
        metadata["scenario"] = "mutated"

        self.assertEqual(manifest.metadata, {"scenario": "baseline"})

    def test_for_experiment_rejects_non_mapping_metadata(self):
        spec = _make_empty_experiment_spec()

        with self.assertRaisesRegex(TypeError, "metadata must be a mapping"):
            RunManifest.for_experiment(
                spec,
                run_id="bad-metadata",
                root_seed=12345,
                metadata=[],
            )
```

- [ ] **Step 2: Run the manifest tests and verify RED**

Run:

```bash
/bin/python3.10 -m unittest tests.test_manifest -v
```

Expected: five new tests fail because `RunManifest.for_experiment` and `experiment_spec_hash` do not exist.

- [ ] **Step 3: Implement the backward-compatible manifest factory**

Update `agenteconomy_v2/core/manifest.py` to:

```python
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from agenteconomy_v2.core.experiment_spec import ExperimentSpec


@dataclass(frozen=True)
class RunManifest:
    run_id: str
    root_seed: int
    experiment_hash: str
    code_hash: str = "unknown"
    data_hash: str = "unknown"
    policy_hash: str = "unknown"
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def for_experiment(
        cls,
        spec: ExperimentSpec,
        *,
        run_id: str,
        root_seed: int,
        code_hash: str = "unknown",
        data_hash: str = "unknown",
        policy_hash: str = "unknown",
        metadata: Mapping[str, Any] | None = None,
    ) -> RunManifest:
        from agenteconomy_v2.core.experiment_spec import ExperimentSpec

        if not isinstance(spec, ExperimentSpec):
            raise TypeError("spec must be an ExperimentSpec")
        if type(root_seed) is not int:
            raise TypeError("root_seed must be an exact integer")
        if root_seed not in spec.seeds:
            raise ValueError("root_seed is not declared by the ExperimentSpec")
        if metadata is None:
            copied_metadata: dict[str, Any] = {}
        elif isinstance(metadata, Mapping):
            copied_metadata = dict(metadata)
        else:
            raise TypeError("metadata must be a mapping")
        return cls(
            run_id=run_id,
            root_seed=root_seed,
            experiment_hash=spec.content_hash(),
            code_hash=code_hash,
            data_hash=data_hash,
            policy_hash=policy_hash,
            metadata=copied_metadata,
        )

    @property
    def experiment_spec_hash(self) -> str:
        return self.experiment_hash

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def content_hash(self) -> str:
        text = json.dumps(
            self.to_dict(),
            ensure_ascii=False,
            sort_keys=True,
            allow_nan=False,
        )
        return hashlib.sha256(text.encode("utf-8")).hexdigest()
```

- [ ] **Step 4: Run the manifest tests and verify GREEN**

Run:

```bash
/bin/python3.10 -m unittest tests.test_manifest -v
```

Expected: all manifest tests pass, including the existing pinned manifest hash.

- [ ] **Step 5: Run ExperimentSpec and replay integration tests**

Run:

```bash
/bin/python3.10 -m unittest tests.test_experiment_spec tests.test_manifest tests.test_event_store -v
```

Expected: all tests pass with zero failures.

- [ ] **Step 6: Review the Task 2 diff without committing**

Run:

```bash
git diff --check
git status --short
```

Expected: no whitespace errors and no V1 changes.

## Task 3: Document the Boundary and Verify Both Repositories

**Files:**

- Modify: `README.md`

- [ ] **Step 1: Document the ExperimentSpec boundary**

Insert after `## Architecture Boundary` in `README.md`:

```markdown
## Experiment Specifications

Executable experiments enter the kernel through a strict, versioned
`ExperimentSpec`. The schema makes seeds, timeline phases, population builder,
policy bindings, environment modules, schedule, and metrics explicit. Open
component configuration is limited to finite JSON and is defensively frozen.

`ExperimentSpec.content_hash()` is the canonical experiment identity used by
`RunManifest.for_experiment()`. Object key order does not affect the hash;
ordered bindings, modules, schedule steps, and metrics do.

See the [execution-envelope design](docs/superpowers/specs/2026-07-25-experiment-spec-execution-envelope-design.md)
for the schema and Phase 1 boundaries.
```

- [ ] **Step 2: Run all V2 tests on Python 3.10**

Run:

```bash
/bin/python3.10 -m unittest discover -s tests -v
```

Expected: the previous 219 tests plus the new ExperimentSpec and manifest tests pass with zero failures.

- [ ] **Step 3: Run all V2 tests on Python 3.12**

Run:

```bash
/opt/conda/bin/python3.12 -m unittest discover -s tests -v
```

Expected: the same test count passes with zero failures.

- [ ] **Step 4: Verify the real frozen V1 roots read-only**

Run from the V2 repository:

```bash
/bin/python3.10 -m agenteconomy_v2.baselines verify --manifest v1_regression_baseline/manifest.json --artifact-root /home/dataset-assist-0/xiaxu/code/AgentEconomy/output --source-root /home/dataset-assist-0/xiaxu/code/AgentEconomy
```

Expected: exit 0; complete/ok/ok/complete_ok; artifacts `325/325/325`; sources `6/6/6`.

- [ ] **Step 5: Re-run V1 compatibility and accounting tests**

Run from `/home/dataset-assist-0/xiaxu/code/AgentEconomy`:

```bash
.venv/bin/python -m unittest tests.test_simulation_config tests.test_accounting_invariants tests.test_init_calibration -v
.venv/bin/python -m unittest tests.test_simulator_accounting_invariants -v
git status --porcelain=v1
```

Expected: `11/11` and `27/27` pass, followed by empty tracked status.

- [ ] **Step 6: Scan the final V2 change set**

Run:

```bash
git diff --check
git status --short
git -C /home/dataset-assist-0/xiaxu/code/AgentEconomy status --porcelain=v1
```

Expected: no whitespace errors; only planned V2 migration files; empty V1 tracked status.

- [ ] **Step 7: Request independent spec-compliance and code-quality review**

Reviewers must check:

- every requirement in the design document is represented in code and tests;
- raw input cannot bypass coercion through `bool`/`float` integer behavior;
- open JSON cannot retain mutable references or accept cycles/non-finite values;
- schedule references are closed and deterministic;
- direct `RunManifest(...)` behavior and its pinned hash remain unchanged;
- no V1 source or artifact was modified;
- no dependency, market mechanism, registry, runner, ledger, commit, or push was added.

Resolve all Critical and Important findings, re-run affected tests, then repeat review until approved.

## Plan Self-Review

- **Spec coverage:** Tasks 1-3 cover every schema, validation, immutability, canonical hash, manifest binding, compatibility, documentation, and verification requirement in the design.
- **Placeholder scan:** No TBD/TODO, unspecified error handling, deferred test body, or undefined helper remains in the plan.
- **Type consistency:** External fields and Python names match the design: `schema_version`, `experiment`, `TimelineSpec`, `ComponentSpec`, `PolicyBindingSpec`, `EnvModuleSpec`, `EnvScheduleStepSpec`, `ExperimentSpec`, `experiment_hash`, and `experiment_spec_hash`.
- **Scope control:** Registries, runner integration, typed entity IDs, economic proposals/events, ledger, markets, builders, YAML/NL compilation, LLM/RL/Ray, and git publication remain explicit non-goals.
