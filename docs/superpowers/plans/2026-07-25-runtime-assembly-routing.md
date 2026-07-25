# AgentEconomyV2 Runtime Assembly and Routing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add schema-versioned action routing, explicit runtime registries, immutable execution-plan compilation, deterministic scoped runtime context, and routed scheduler execution while preserving the existing scheduler only behind an explicit legacy constructor.

**Architecture:** `ExperimentSpec` schema version 2 declares ordered action-to-environment routes. Explicit policy and environment registries compile one validated immutable `ExecutionPlan`; `Scheduler.from_plan()` consumes that plan and a matching manifest, creates scoped deterministic contexts, executes only matching policies, routes every proposal to exactly one environment, and validates the complete step before replay persistence. Schema version 1 remains byte-compatible and hash-compatible but cannot compile into routed execution; its broadcast behavior remains isolated behind `Scheduler.from_legacy()`.

**Tech Stack:** Python 3.10+, standard library only, frozen dataclasses, `MappingProxyType`, `collections.abc.Mapping`, `ThreadPoolExecutor`, canonical JSON, deterministic `random.Random`, and `unittest`.

**Repository rules:** Do not commit or push. Do not modify the AgentEconomy V1 repository or its tracked output. Preserve unrelated dirty or untracked files, including `package-lock.json`. Use `apply_patch` for manual edits. Follow strict RED-GREEN-REFACTOR TDD and run focused tests on both Python 3.10 and Python 3.12. Do not implement Phase 1C or any non-goal from the approved design.

**Authoritative design:** `docs/superpowers/specs/2026-07-25-runtime-assembly-routing-design.md`

---

## File Structure

- Modify: `agenteconomy_v2/core/experiment_spec.py` - schema-version dispatch and frozen `EnvRouteSpec`.
- Create: `agenteconomy_v2/runtime/errors.py` - shared assembly and routed-execution errors.
- Create: `agenteconomy_v2/runtime/context.py` - immutable mapping context and scoped deterministic RNG.
- Create: `agenteconomy_v2/runtime/registries.py` - explicit entity, policy-factory, and environment-factory registries.
- Create: `agenteconomy_v2/runtime/execution_plan.py` - bound component records, immutable plan, and compiler.
- Create: `agenteconomy_v2/runtime/__init__.py` - public Phase 1B runtime exports.
- Modify: `agenteconomy_v2/scheduler/scheduler.py` - explicit legacy construction and routed execution.
- Modify: `agenteconomy_v2/scheduler/__init__.py` - public scheduler exports.
- Modify: `README.md` - document the Phase 1B compile-and-route boundary.
- Modify: `tests/test_experiment_spec.py` - schema v2 routing and compatibility contract.
- Create: `tests/test_runtime_context.py` - context mapping, validation, and RNG isolation.
- Create: `tests/test_runtime_registries.py` - registry invariants and immutable topology.
- Create: `tests/test_execution_plan.py` - compilation, binding, factory, routing, and schedule contracts.
- Modify: `tests/test_scheduler.py` - explicit legacy migration and routed scheduler behavior.

## Task 1: Freeze the Baseline and Add Schema Version 2 Routes

**Files:**

- Modify: `tests/test_experiment_spec.py`
- Modify: `agenteconomy_v2/core/experiment_spec.py`

- [x] **Step 1: Record the clean starting evidence without changing files**

Run:

```bash
git status --short --branch
PYTHONDONTWRITEBYTECODE=1 /bin/python3.10 -m unittest discover -s tests -q
PYTHONDONTWRITEBYTECODE=1 /opt/conda/bin/python3.12 -m unittest discover -s tests -q
```

Expected: the branch is `migration/kernel-foundation`; migration files may be untracked; both interpreters report `Ran 252 tests` and `OK`. If the count has changed because of pre-existing user work, record the observed count and require `OK`; do not reset or remove that work.

- [x] **Step 2: Add the v2 fixture and route validation tests**

Extend the import block in `tests/test_experiment_spec.py` with `EnvRouteSpec`, then add this helper immediately after `_valid_data()`:

```python
def _valid_v2_data():
    data = _valid_data()
    data["schema_version"] = 2
    data["routes"] = [
        {"action_type": "buy_goods", "module_id": "goods"},
        {"action_type": "quote_goods", "module_id": "goods"},
    ]
    return data
```

Add these tests to `ExperimentSpecTest`:

```python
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
```

- [x] **Step 3: Add canonical compatibility tests with pinned hashes**

Add these tests. The v1 literal is the existing contract. The v2 literal is the SHA-256 of the exact canonical JSON produced by `_valid_v2_data()`.

```python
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

    self.assertEqual(original_spec.content_hash(), key_reordered_spec.content_hash())
    self.assertNotEqual(original_spec.content_hash(), list_reordered_spec.content_hash())


def test_schema_v1_pinned_hash_remains_unchanged_after_v2_support(self):
    spec = ExperimentSpec.from_dict(_valid_data())

    self.assertNotIn("routes", spec.to_dict())
    self.assertEqual(spec.routes, ())
    self.assertEqual(
        spec.content_hash(),
        "047fbcd34c3216d72306415a0d761e5e8c442e5dc254240a59c4985e7a926014",
    )
```

- [x] **Step 4: Run the focused tests and confirm RED**

Run:

```bash
PYTHONDONTWRITEBYTECODE=1 /bin/python3.10 -m unittest tests.test_experiment_spec -q
```

Expected: import or assertion failures because `EnvRouteSpec`, schema version 2, and `ExperimentSpec.routes` do not exist. Do not weaken the tests.

- [x] **Step 5: Implement strict version dispatch and `EnvRouteSpec`**

In `agenteconomy_v2/core/experiment_spec.py`, add:

```python
ROOT_FIELDS_V1 = frozenset(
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
)
ROOT_FIELDS_V2 = ROOT_FIELDS_V1 | frozenset({"routes"})


@dataclass(frozen=True)
class EnvRouteSpec:
    action_type: str
    module_id: str

    @classmethod
    def _from_dict(cls, value: Any, path: str) -> EnvRouteSpec:
        data = _typed_object(
            value,
            path,
            frozenset({"action_type", "module_id"}),
        )
        return cls(
            action_type=_identifier(data["action_type"], f"{path}.action_type"),
            module_id=_identifier(data["module_id"], f"{path}.module_id"),
        )

    def to_dict(self) -> dict[str, str]:
        return {
            "action_type": self.action_type,
            "module_id": self.module_id,
        }
```

Change `ExperimentSpec` to declare supported versions and routes:

```python
@dataclass(frozen=True, eq=False)
class ExperimentSpec:
    SUPPORTED_SCHEMA_VERSIONS: ClassVar[frozenset[int]] = frozenset({1, 2})
    __hash__ = None

    schema_version: int
    name: str
    seeds: tuple[int, ...]
    timeline: TimelineSpec
    population: PopulationSpec
    groups: Mapping[str, Mapping[str, Any]]
    policy_bindings: tuple[PolicyBindingSpec, ...]
    env_modules: tuple[EnvModuleSpec, ...]
    routes: tuple[EnvRouteSpec, ...]
    schedule: tuple[EnvScheduleStepSpec, ...]
    metrics: tuple[str, ...]
```

At the start of `_from_dict()`, dispatch the root field set before parsing the rest:

```python
if type(value) is not dict:
    _fail("$", "must be an object")
if "schema_version" not in value:
    _fail("$", "missing fields: schema_version")
schema_version = _integer(value["schema_version"], "$.schema_version")
if schema_version not in cls.SUPPORTED_SCHEMA_VERSIONS:
    _fail("$.schema_version", "unsupported schema version")
root_fields = ROOT_FIELDS_V1 if schema_version == 1 else ROOT_FIELDS_V2
data = _typed_object(value, "$", root_fields)
```

Delete the old second parse of `schema_version`. After environment modules are parsed, add:

```python
routes: list[EnvRouteSpec] = []
if schema_version == 2:
    route_values = _array(data["routes"], "$.routes")
    action_types: set[str] = set()
    for index, route_value in enumerate(route_values):
        route = EnvRouteSpec._from_dict(route_value, f"$.routes[{index}]")
        if route.action_type in action_types:
            _fail(
                f"$.routes[{index}].action_type",
                "action_type must be unique",
            )
        if route.module_id not in module_ids:
            _fail(
                f"$.routes[{index}].module_id",
                "references an unknown env module",
            )
        action_types.add(route.action_type)
        routes.append(route)
```

Pass `routes=tuple(routes)` to the final dataclass construction. Make `to_dict()` schema-aware:

```python
def to_dict(self) -> dict[str, Any]:
    value = {
        "schema_version": self.schema_version,
        "experiment": {"name": self.name, "seeds": list(self.seeds)},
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
    if self.schema_version == 2:
        value["routes"] = [route.to_dict() for route in self.routes]
    return value
```

- [x] **Step 6: Run schema tests on both interpreters and checkpoint status**

Run:

```bash
PYTHONDONTWRITEBYTECODE=1 /bin/python3.10 -m unittest tests.test_experiment_spec -q
PYTHONDONTWRITEBYTECODE=1 /opt/conda/bin/python3.12 -m unittest tests.test_experiment_spec -q
git diff --check
git status --short
```

Expected: both focused suites report `OK`; the pinned v1 and v2 hashes pass; whitespace check is empty. Do not commit.

## Task 2: Add Shared Errors and Immutable `RuntimeContext`

**Files:**

- Create: `agenteconomy_v2/runtime/errors.py`
- Create: `agenteconomy_v2/runtime/context.py`
- Create: `tests/test_runtime_context.py`

- [x] **Step 1: Write context mapping and validation tests**

Create `tests/test_runtime_context.py`:

```python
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
            self.make_context(scope=("policy", "household.consume", "entity", "h-2")),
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
```

- [x] **Step 2: Run the context suite and confirm RED**

Run:

```bash
PYTHONDONTWRITEBYTECODE=1 /bin/python3.10 -m unittest tests.test_runtime_context -q
```

Expected: import failure because `agenteconomy_v2.runtime.context` does not exist.

- [x] **Step 3: Implement shared errors and context**

Create `agenteconomy_v2/runtime/errors.py`:

```python
class RuntimeAssemblyError(ValueError):
    """Raised when validated configuration cannot assemble a runtime plan."""


class RuntimeExecutionError(RuntimeError):
    """Raised when routed step output violates the runtime contract."""
```

Create `agenteconomy_v2/runtime/context.py`:

```python
from __future__ import annotations

import json
import random
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any, ClassVar

from agenteconomy_v2.core.random import SeedManager


def _identifier(value: Any, name: str) -> str:
    if type(value) is not str:
        raise TypeError(f"{name} must be an exact string")
    if not value or value != value.strip():
        raise ValueError(f"{name} must be nonempty without outer whitespace")
    return value


@dataclass(frozen=True)
class RuntimeContext(Mapping[str, Any]):
    MAPPING_KEYS: ClassVar[tuple[str, ...]] = (
        "run_id",
        "experiment_hash",
        "root_seed",
        "month",
        "scope",
    )

    run_id: str
    experiment_hash: str
    root_seed: int
    month: int
    scope: tuple[str, ...]

    def __post_init__(self) -> None:
        _identifier(self.run_id, "run_id")
        _identifier(self.experiment_hash, "experiment_hash")
        if type(self.root_seed) is not int:
            raise TypeError("root_seed must be an exact integer")
        if type(self.month) is not int:
            raise TypeError("month must be an exact integer")
        if self.month < 1:
            raise ValueError("month must be at least 1")
        if type(self.scope) is not tuple:
            raise TypeError("scope must be an exact tuple")
        if not self.scope:
            raise ValueError("scope must not be empty")
        for index, part in enumerate(self.scope):
            _identifier(part, f"scope[{index}]")

    def __getitem__(self, key: str) -> Any:
        if key not in self.MAPPING_KEYS:
            raise KeyError(key)
        return getattr(self, key)

    def __iter__(self) -> Iterator[str]:
        return iter(self.MAPPING_KEYS)

    def __len__(self) -> int:
        return len(self.MAPPING_KEYS)

    def rng(self, stream: str) -> random.Random:
        _identifier(stream, "stream")
        scoped_stream = json.dumps(
            [*self.scope, stream],
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        )
        return SeedManager(self.root_seed).rng(scoped_stream, self.month)
```

- [x] **Step 4: Run both interpreters and the existing random tests**

Run:

```bash
PYTHONDONTWRITEBYTECODE=1 /bin/python3.10 -m unittest tests.test_runtime_context tests.test_random -q
PYTHONDONTWRITEBYTECODE=1 /opt/conda/bin/python3.12 -m unittest tests.test_runtime_context tests.test_random -q
git diff --check
```

Expected: both commands report `OK`; whitespace check is empty. Do not commit.

## Task 3: Add Explicit Runtime Registries

**Files:**

- Create: `agenteconomy_v2/runtime/registries.py`
- Create: `tests/test_runtime_registries.py`

- [x] **Step 1: Write registry tests with concrete factories**

Create `tests/test_runtime_registries.py` with minimal concrete subclasses and these assertions:

```python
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

        self.assertEqual([entity.entity_id for entity in registry], ["f1", "h1", "h2"])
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
        with self.assertRaisesRegex(RuntimeAssemblyError, "unknown policy_id: missing"):
            policies.resolve("missing")
        with self.assertRaisesRegex(RuntimeAssemblyError, "unknown module_type: missing"):
            modules.resolve("missing")

    def test_factory_registries_reject_invalid_duplicate_and_noncallable_entries(self):
        with self.assertRaisesRegex(RuntimeAssemblyError, "duplicate policy_id: rule"):
            PolicyRegistry(
                [
                    PolicyRegistration("rule", lambda config: TestPolicy()),
                    PolicyRegistration("rule", lambda config: TestPolicy()),
                ]
            )
        with self.assertRaisesRegex(RuntimeAssemblyError, "duplicate module_type: goods"):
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
```

- [x] **Step 2: Run the registry suite and confirm RED**

Run:

```bash
PYTHONDONTWRITEBYTECODE=1 /bin/python3.10 -m unittest tests.test_runtime_registries -q
```

Expected: import failure because the registry module does not exist.

- [x] **Step 3: Implement immutable explicit registries**

Create `agenteconomy_v2/runtime/registries.py` with these public contracts:

```python
from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, TypeAlias

from agenteconomy_v2.entities.base import Entity
from agenteconomy_v2.envs.base import EnvModule
from agenteconomy_v2.policies.base import Policy
from agenteconomy_v2.runtime.errors import RuntimeAssemblyError

PolicyFactory: TypeAlias = Callable[[Mapping[str, Any]], Policy]
EnvModuleFactory: TypeAlias = Callable[[Mapping[str, Any]], EnvModule]


def _registration_id(value: Any, label: str) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise RuntimeAssemblyError(
            f"{label} must be an exact nonempty string without outer whitespace"
        )
    return value


@dataclass(frozen=True)
class PolicyRegistration:
    policy_id: str
    factory: PolicyFactory


@dataclass(frozen=True)
class EnvModuleRegistration:
    module_type: str
    factory: EnvModuleFactory


class EntityRegistry:
    def __init__(self, entities: Iterable[Entity]) -> None:
        by_id: dict[str, Entity] = {}
        for entity in entities:
            if not isinstance(entity, Entity):
                raise RuntimeAssemblyError("entity registry item must be an Entity")
            entity_id = _registration_id(entity.entity_id, "entity_id")
            _registration_id(entity.entity_type, "entity_type")
            if entity_id in by_id:
                raise RuntimeAssemblyError(f"duplicate entity_id: {entity_id}")
            by_id[entity_id] = entity
        ordered = tuple(by_id[key] for key in sorted(by_id))
        by_type: dict[str, list[Entity]] = {}
        for entity in ordered:
            by_type.setdefault(entity.entity_type, []).append(entity)
        self._ordered = ordered
        self._by_id = MappingProxyType(
            {entity.entity_id: entity for entity in ordered}
        )
        self._by_type = MappingProxyType(
            {key: tuple(value) for key, value in by_type.items()}
        )

    @property
    def by_id(self) -> Mapping[str, Entity]:
        return self._by_id

    def for_type(self, entity_type: str) -> tuple[Entity, ...]:
        _registration_id(entity_type, "entity_type")
        return self._by_type.get(entity_type, ())

    def __iter__(self) -> Iterator[Entity]:
        return iter(self._ordered)

    def __len__(self) -> int:
        return len(self._ordered)
```

Implement `PolicyRegistry` and `EnvModuleRegistry` as separate focused classes, not a generic metaprogrammed registry. Each constructor must materialize the iterable, validate the registration dataclass type, validate the ID, reject non-callable factories, detect duplicates before creating a `MappingProxyType`, expose a `registrations` property, and provide `resolve()` with these exact diagnostics:

```python
class PolicyRegistry:
    def __init__(self, entries: Iterable[PolicyRegistration]) -> None:
        registrations: dict[str, PolicyFactory] = {}
        for entry in entries:
            if not isinstance(entry, PolicyRegistration):
                raise RuntimeAssemblyError(
                    "policy registry item must be a PolicyRegistration"
                )
            policy_id = _registration_id(entry.policy_id, "policy_id")
            if not callable(entry.factory):
                raise RuntimeAssemblyError(
                    f"policy factory is not callable: {policy_id}"
                )
            if policy_id in registrations:
                raise RuntimeAssemblyError(f"duplicate policy_id: {policy_id}")
            registrations[policy_id] = entry.factory
        self._registrations = MappingProxyType(dict(registrations))

    @property
    def registrations(self) -> Mapping[str, PolicyFactory]:
        return self._registrations

    def resolve(self, policy_id: str) -> PolicyFactory:
        policy_id = _registration_id(policy_id, "policy_id")
        try:
            return self._registrations[policy_id]
        except KeyError:
            raise RuntimeAssemblyError(f"unknown policy_id: {policy_id}") from None
```

Implement the environment registry explicitly:

```python
class EnvModuleRegistry:
    def __init__(self, entries: Iterable[EnvModuleRegistration]) -> None:
        registrations: dict[str, EnvModuleFactory] = {}
        for entry in entries:
            if not isinstance(entry, EnvModuleRegistration):
                raise RuntimeAssemblyError(
                    "environment registry item must be an EnvModuleRegistration"
                )
            module_type = _registration_id(entry.module_type, "module_type")
            if not callable(entry.factory):
                raise RuntimeAssemblyError(
                    f"environment factory is not callable: {module_type}"
                )
            if module_type in registrations:
                raise RuntimeAssemblyError(
                    f"duplicate module_type: {module_type}"
                )
            registrations[module_type] = entry.factory
        self._registrations = MappingProxyType(dict(registrations))

    @property
    def registrations(self) -> Mapping[str, EnvModuleFactory]:
        return self._registrations

    def resolve(self, module_type: str) -> EnvModuleFactory:
        module_type = _registration_id(module_type, "module_type")
        try:
            return self._registrations[module_type]
        except KeyError:
            raise RuntimeAssemblyError(
                f"unknown module_type: {module_type}"
            ) from None
```

- [x] **Step 4: Run both registry suites and checkpoint status**

Run:

```bash
PYTHONDONTWRITEBYTECODE=1 /bin/python3.10 -m unittest tests.test_runtime_registries -q
PYTHONDONTWRITEBYTECODE=1 /opt/conda/bin/python3.12 -m unittest tests.test_runtime_registries -q
git diff --check
git status --short
```

Expected: both focused suites report `OK`; no whitespace errors. Do not commit.

## Task 4: Compile an Immutable `ExecutionPlan`

**Files:**

- Create: `agenteconomy_v2/runtime/execution_plan.py`
- Create: `tests/test_execution_plan.py`

- [x] **Step 1: Build complete compiler test fixtures**

Create `tests/test_execution_plan.py`. Reuse `_valid_data` and `_valid_v2_data` from `tests.test_experiment_spec`, and define concrete components that capture the frozen configs:

```python
import unittest
from types import MappingProxyType

from agenteconomy_v2.entities.base import Entity
from agenteconomy_v2.envs.base import ClearingResult, EnvModule
from agenteconomy_v2.policies.base import Policy
from agenteconomy_v2.core.experiment_spec import ExperimentSpec
from agenteconomy_v2.runtime.errors import RuntimeAssemblyError
from agenteconomy_v2.runtime.execution_plan import ExecutionPlanCompiler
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
```

- [x] **Step 2: Add compiler order, topology, and v1 fail-fast tests**

Add:

```python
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
        self.assertEqual([entity.entity_id for entity in plan.entities], ["f1", "h1", "h2"])
        self.assertEqual(
            [binding.binding_id for binding in plan.policies_by_entity_type["household"]],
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
```

- [x] **Step 3: Add factory error, return-type, singleton, and empty-entity tests**

Add:

```python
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
        (_compiler(env_factory=lambda config: object()), "must return an EnvModule"),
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

    with self.assertRaisesRegex(RuntimeAssemblyError, "shared environment instance"):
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
        [binding.binding_id for binding in plan.policies_by_entity_type["household"]],
        ["household.consumption"],
    )
```

- [x] **Step 4: Run the compiler suite and confirm RED**

Run:

```bash
PYTHONDONTWRITEBYTECODE=1 /bin/python3.10 -m unittest tests.test_execution_plan -q
```

Expected: import failure because `execution_plan.py` does not exist.

- [x] **Step 5: Implement bound values, immutable plan, and compiler**

Create `agenteconomy_v2/runtime/execution_plan.py` with these public types:

```python
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType

from agenteconomy_v2.core.experiment_spec import EnvRouteSpec, ExperimentSpec
from agenteconomy_v2.entities.base import Entity
from agenteconomy_v2.envs.base import EnvModule
from agenteconomy_v2.policies.base import Policy
from agenteconomy_v2.runtime.errors import RuntimeAssemblyError
from agenteconomy_v2.runtime.registries import (
    EntityRegistry,
    EnvModuleRegistry,
    PolicyRegistry,
)


@dataclass(frozen=True)
class BoundPolicy:
    binding_id: str
    entity_type: str
    policy_id: str
    policy: Policy


@dataclass(frozen=True)
class BoundEnvModule:
    module_id: str
    module_type: str
    module: EnvModule


@dataclass(frozen=True)
class ExecutionPlan:
    schema_version: int
    experiment_hash: str
    declared_seeds: tuple[int, ...]
    entities: EntityRegistry
    policies_by_entity_type: Mapping[str, tuple[BoundPolicy, ...]]
    env_modules_by_id: Mapping[str, BoundEnvModule]
    routes_in_spec_order: tuple[EnvRouteSpec, ...]
    route_by_action_type: Mapping[str, str]
    env_schedule: tuple[BoundEnvModule, ...]
```

Implement the compiler constructor exactly:

```python
class ExecutionPlanCompiler:
    def __init__(
        self,
        policy_registry: PolicyRegistry,
        env_module_registry: EnvModuleRegistry,
    ) -> None:
        if not isinstance(policy_registry, PolicyRegistry):
            raise TypeError("policy_registry must be a PolicyRegistry")
        if not isinstance(env_module_registry, EnvModuleRegistry):
            raise TypeError("env_module_registry must be an EnvModuleRegistry")
        self._policy_registry = policy_registry
        self._env_module_registry = env_module_registry
```

Implement `compile(spec, entities)` in this exact order:

```python
def compile(
    self,
    spec: ExperimentSpec,
    entities: Iterable[Entity],
) -> ExecutionPlan:
    if not isinstance(spec, ExperimentSpec):
        raise RuntimeAssemblyError("spec must be an ExperimentSpec")
    if spec.schema_version != 2:
        raise RuntimeAssemblyError("routed execution requires schema version 2")

    entity_registry = EntityRegistry(entities)
    policies_by_type: dict[str, list[BoundPolicy]] = {}
    seen_policy_objects: set[int] = set()
    for binding in spec.policy_bindings:
        factory = self._policy_registry.resolve(binding.policy_id)
        try:
            policy = factory(binding.config)
        except (TypeError, ValueError) as exc:
            raise RuntimeAssemblyError(
                f"invalid policy binding {binding.binding_id}: {exc}"
            ) from exc
        if not isinstance(policy, Policy):
            raise RuntimeAssemblyError(
                f"policy binding {binding.binding_id} factory must return a Policy"
            )
        if id(policy) in seen_policy_objects:
            raise RuntimeAssemblyError(
                f"policy binding {binding.binding_id} returned a shared policy instance"
            )
        seen_policy_objects.add(id(policy))
        policies_by_type.setdefault(binding.entity_type, []).append(
            BoundPolicy(
                binding_id=binding.binding_id,
                entity_type=binding.entity_type,
                policy_id=binding.policy_id,
                policy=policy,
            )
        )

    env_by_id: dict[str, BoundEnvModule] = {}
    seen_env_objects: set[int] = set()
    for module_spec in spec.env_modules:
        factory = self._env_module_registry.resolve(module_spec.module_type)
        try:
            module = factory(module_spec.config)
        except (TypeError, ValueError) as exc:
            raise RuntimeAssemblyError(
                f"invalid env module {module_spec.module_id}: {exc}"
            ) from exc
        if not isinstance(module, EnvModule):
            raise RuntimeAssemblyError(
                f"env module {module_spec.module_id} factory must return an EnvModule"
            )
        if id(module) in seen_env_objects:
            raise RuntimeAssemblyError(
                f"env module {module_spec.module_id} returned a shared environment instance"
            )
        seen_env_objects.add(id(module))
        env_by_id[module_spec.module_id] = BoundEnvModule(
            module_id=module_spec.module_id,
            module_type=module_spec.module_type,
            module=module,
        )

    route_by_action: dict[str, str] = {}
    for route in spec.routes:
        if route.action_type in route_by_action:
            raise RuntimeAssemblyError(
                f"duplicate compiled action_type: {route.action_type}"
            )
        if route.module_id not in env_by_id:
            raise RuntimeAssemblyError(
                f"route references unknown module_id: {route.module_id}"
            )
        route_by_action[route.action_type] = route.module_id

    env_schedule: list[BoundEnvModule] = []
    for step in spec.schedule:
        try:
            env_schedule.append(env_by_id[step.module_id])
        except KeyError:
            raise RuntimeAssemblyError(
                f"schedule references unknown module_id: {step.module_id}"
            ) from None

    return ExecutionPlan(
        schema_version=2,
        experiment_hash=spec.content_hash(),
        declared_seeds=spec.seeds,
        entities=entity_registry,
        policies_by_entity_type=MappingProxyType(
            {key: tuple(value) for key, value in policies_by_type.items()}
        ),
        env_modules_by_id=MappingProxyType(dict(env_by_id)),
        routes_in_spec_order=spec.routes,
        route_by_action_type=MappingProxyType(dict(route_by_action)),
        env_schedule=tuple(env_schedule),
    )
```

Unexpected factory exceptions must propagate unchanged. Only `TypeError` and `ValueError` are wrapped, with `__cause__` retained.

- [x] **Step 6: Run compiler and upstream focused suites on both interpreters**

Run:

```bash
PYTHONDONTWRITEBYTECODE=1 /bin/python3.10 -m unittest tests.test_execution_plan tests.test_runtime_registries tests.test_experiment_spec -q
PYTHONDONTWRITEBYTECODE=1 /opt/conda/bin/python3.12 -m unittest tests.test_execution_plan tests.test_runtime_registries tests.test_experiment_spec -q
git diff --check
```

Expected: both commands report `OK`; no whitespace errors. Do not commit.

## Task 5: Isolate Existing Scheduler Behavior Behind `from_legacy()`

**Files:**

- Modify: `tests/test_scheduler.py`
- Modify: `agenteconomy_v2/scheduler/scheduler.py`

- [x] **Step 1: Migrate every existing scheduler test to explicit legacy construction**

In `tests/test_scheduler.py`, mechanically replace the callee of every existing
direct `Scheduler(` construction with `Scheduler.from_legacy(`. Preserve every
existing argument and assertion byte-for-byte. Verify the migration with:

```bash
rg -n 'Scheduler\(' tests/test_scheduler.py
rg -n 'Scheduler\.from_legacy\(' tests/test_scheduler.py
```

Expected: the first command finds only the intentional `Scheduler()` rejection
test added below; the second finds every pre-existing scheduler construction.

Add this explicit-construction test:

```python
def test_scheduler_requires_an_explicit_construction_mode(self):
    with self.assertRaisesRegex(
        TypeError,
        "use Scheduler.from_plan\(\) or Scheduler.from_legacy\(\)",
    ):
        Scheduler()
```

- [x] **Step 2: Run scheduler tests and confirm RED**

Run:

```bash
PYTHONDONTWRITEBYTECODE=1 /bin/python3.10 -m unittest tests.test_scheduler -q
```

Expected: failures because `Scheduler.from_legacy()` does not exist and the current direct constructor is still public.

- [x] **Step 3: Move the current implementation into legacy-only helpers**

Refactor `Scheduler` so direct construction always fails and classmethods allocate configured instances:

```python
class Scheduler:
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        raise TypeError("use Scheduler.from_plan() or Scheduler.from_legacy()")

    @classmethod
    def from_legacy(
        cls,
        entities: Iterable[Entity],
        policies: Iterable[Policy],
        protocols: Iterable[DecisionProtocol],
        env_modules: Iterable[EnvModule],
        event_store: EventStore,
        decision_workers: int = 1,
    ) -> Scheduler:
        scheduler = cls.__new__(cls)
        scheduler._mode = "legacy"
        scheduler.entities = list(entities)
        scheduler.policies = list(policies)
        scheduler.protocols = list(protocols)
        scheduler.env_modules = list(env_modules)
        scheduler.event_store = event_store
        scheduler.decision_workers = decision_workers
        scheduler._validate_legacy_workers()
        return scheduler
```

Rename the current private helpers to `_legacy_decide_for_entity()` and `_legacy_collect_proposals()`, move the current `step()` body to `_step_legacy()`, and make public dispatch explicit:

```python
def step(self, month: int) -> StepResult:
    if self._mode == "legacy":
        return self._step_legacy(month)
    return self._step_routed(month)
```

Preserve all current legacy behavior exactly: all policies broadcast to all entities, protocol order, env broadcast, duplicate entity ID ordering, exception propagation, parallel sorting, and event/snapshot bytes.

- [x] **Step 4: Run legacy scheduler tests on both interpreters**

Run:

```bash
PYTHONDONTWRITEBYTECODE=1 /bin/python3.10 -m unittest tests.test_scheduler -q
PYTHONDONTWRITEBYTECODE=1 /opt/conda/bin/python3.12 -m unittest tests.test_scheduler -q
```

Expected: both commands report `OK` with the same legacy test count as before adding the explicit-construction test. Do not commit.

## Task 6: Add Routed Scheduler Construction, Selection, and Routing

**Files:**

- Modify: `tests/test_scheduler.py`
- Modify: `agenteconomy_v2/scheduler/scheduler.py`

- [x] **Step 1: Add reusable routed test doubles and a compiled-plan helper**

In `tests/test_scheduler.py`, add `from dataclasses import replace`, then import `ExperimentSpec`, `RunManifest`, the compiler, registrations, registries, and `_valid_v2_data`. Add test doubles that record policy and environment calls. Compile through the public compiler; do not manually construct `ExecutionPlan` in behavior tests.

```python
from dataclasses import replace

from agenteconomy_v2.core.experiment_spec import ExperimentSpec
from agenteconomy_v2.core.manifest import RunManifest
from agenteconomy_v2.runtime.execution_plan import ExecutionPlanCompiler
from agenteconomy_v2.runtime.registries import (
    EnvModuleRegistration,
    EnvModuleRegistry,
    PolicyRegistration,
    PolicyRegistry,
)
from tests.test_experiment_spec import _valid_v2_data
```

```python
class RoutedPolicy(Policy):
    parallel_safe = True

    def __init__(self, action_type, label, calls):
        self.action_type = action_type
        self.label = label
        self.calls = calls

    def decide(self, entity, context):
        self.calls.append((self.label, entity.entity_id, context.scope))
        return [
            ActionProposal(
                proposal_id=f"p-{entity.entity_id}-{self.label}",
                month=context.month,
                actor_id=entity.entity_id,
                action_type=self.action_type,
                payload={"label": self.label},
            )
        ]


class RoutedEnv(EnvModule):
    def __init__(self, module_id, calls):
        self.module_id = module_id
        self.calls = calls

    def clear(self, proposals, context):
        self.calls.append(
            (
                self.module_id,
                [proposal.proposal_id for proposal in proposals],
                context.scope,
            )
        )
        return ClearingResult(
            events=[
                Event(
                    event_id=f"e-{self.module_id}-{index}",
                    month=context.month,
                    event_type=f"{self.module_id}.cleared",
                    payload={"proposal_id": proposal.proposal_id},
                )
                for index, proposal in enumerate(proposals)
            ],
            snapshot_delta={f"{self.module_id}.count": len(proposals)},
        )
```

Add the complete plan helper. Routes are deliberately listed in the reverse of schedule order:

```python
def make_routed_plan(omit_audit_proposal=False):
    data = _valid_v2_data()
    data["policy_bindings"] = [
        {
            "binding_id": "household.consume",
            "entity_type": "household",
            "policy_id": "routed_policy",
            "config": {"action_type": "buy_goods", "label": "consume"},
        }
    ]
    if not omit_audit_proposal:
        data["policy_bindings"].append(
            {
                "binding_id": "firm.invest",
                "entity_type": "firm",
                "policy_id": "routed_policy",
                "config": {"action_type": "audit_firm", "label": "invest"},
            }
        )
    data["env_modules"] = [
        {
            "module_id": "goods",
            "module_type": "routed_env",
            "config": {"module_id": "goods"},
        },
        {
            "module_id": "audit",
            "module_type": "routed_env",
            "config": {"module_id": "audit"},
        },
    ]
    data["routes"] = [
        {"action_type": "audit_firm", "module_id": "audit"},
        {"action_type": "buy_goods", "module_id": "goods"},
    ]
    data["schedule"] = [
        {"type": "env", "module_id": "goods"},
        {"type": "env", "module_id": "audit"},
    ]
    spec = ExperimentSpec.from_dict(data)
    policy_calls = []
    env_calls = []
    compiler = ExecutionPlanCompiler(
        PolicyRegistry(
            [
                PolicyRegistration(
                    "routed_policy",
                    lambda config: RoutedPolicy(
                        config["action_type"],
                        config["label"],
                        policy_calls,
                    ),
                )
            ]
        ),
        EnvModuleRegistry(
            [
                EnvModuleRegistration(
                    "routed_env",
                    lambda config: RoutedEnv(config["module_id"], env_calls),
                )
            ]
        ),
    )
    plan = compiler.compile(
        spec,
        [
            Entity("h1", "household", {}),
            Entity("f1", "firm", {}),
        ],
    )
    manifest = RunManifest.for_experiment(
        spec,
        run_id="run-routed-1",
        root_seed=12345,
    )
    return plan, manifest, policy_calls, env_calls
```

- [x] **Step 2: Add constructor and routed selection tests**

Add tests that assert:

```python
def test_from_plan_validates_manifest_seed_hash_and_worker_count(self):
    plan, manifest, _, _ = make_routed_plan()
    with tempfile.TemporaryDirectory() as temp_dir:
        store = EventStore(Path(temp_dir))
        bad_hash = replace(manifest, experiment_hash="wrong")
        with self.assertRaisesRegex(ValueError, "experiment hash"):
            Scheduler.from_plan(plan, bad_hash, store)
        bad_seed = replace(manifest, root_seed=777)
        with self.assertRaisesRegex(ValueError, "declared seed"):
            Scheduler.from_plan(plan, bad_seed, store)
        for workers in (0, True, 1.0):
            with self.subTest(workers=workers):
                with self.assertRaises((TypeError, ValueError)):
                    Scheduler.from_plan(plan, manifest, store, workers)


def test_routed_scheduler_runs_only_matching_policies_and_uses_schedule_order(self):
    plan, manifest, policy_calls, env_calls = make_routed_plan()
    with tempfile.TemporaryDirectory() as temp_dir:
        result = Scheduler.from_plan(
            plan,
            manifest,
            EventStore(Path(temp_dir)),
        ).step(1)

    self.assertEqual(
        [(label, entity_id) for label, entity_id, _ in policy_calls],
        [("invest", "f1"), ("consume", "h1")],
    )
    self.assertEqual([module_id for module_id, _, _ in env_calls], ["goods", "audit"])
    self.assertEqual(env_calls[0][1], ["p-h1-consume"])
    self.assertEqual(env_calls[1][1], ["p-f1-invest"])
    self.assertEqual(result.snapshot, {"goods.count": 1, "audit.count": 1})


def test_scheduled_environment_with_no_proposals_is_called_once(self):
    plan, manifest, _, env_calls = make_routed_plan(omit_audit_proposal=True)
    with tempfile.TemporaryDirectory() as temp_dir:
        Scheduler.from_plan(plan, manifest, EventStore(Path(temp_dir))).step(1)

    self.assertEqual(env_calls[1][0], "audit")
    self.assertEqual(env_calls[1][1], [])
```

- [x] **Step 3: Run routed construction tests and confirm RED**

Run:

```bash
PYTHONDONTWRITEBYTECODE=1 /bin/python3.10 -m unittest \
  tests.test_scheduler.SchedulerTest.test_from_plan_validates_manifest_seed_hash_and_worker_count \
  tests.test_scheduler.SchedulerTest.test_routed_scheduler_runs_only_matching_policies_and_uses_schedule_order \
  tests.test_scheduler.SchedulerTest.test_scheduled_environment_with_no_proposals_is_called_once -q
```

Expected: failures because `from_plan()` and `_step_routed()` do not exist.

- [x] **Step 4: Implement `from_plan()` and deterministic collection**

Add imports for `RunManifest`, `ExecutionPlan`, `BoundPolicy`, `RuntimeContext`, and the runtime errors. Implement:

```python
@classmethod
def from_plan(
    cls,
    plan: ExecutionPlan,
    manifest: RunManifest,
    event_store: EventStore,
    decision_workers: int = 1,
) -> Scheduler:
    if not isinstance(plan, ExecutionPlan):
        raise TypeError("plan must be an ExecutionPlan")
    if not isinstance(manifest, RunManifest):
        raise TypeError("manifest must be a RunManifest")
    if plan.schema_version != 2:
        raise ValueError("routed scheduler requires plan schema version 2")
    if manifest.experiment_hash != plan.experiment_hash:
        raise ValueError("manifest experiment hash does not match execution plan")
    if type(manifest.root_seed) is not int or manifest.root_seed not in plan.declared_seeds:
        raise ValueError("manifest root seed is not a declared seed")
    if type(decision_workers) is not int:
        raise TypeError("decision_workers must be an exact integer")
    if decision_workers < 1:
        raise ValueError("decision_workers must be at least 1")
    bound_policies = tuple(
        bound
        for bindings in plan.policies_by_entity_type.values()
        for bound in bindings
    )
    if decision_workers > 1:
        unsafe = [
            bound.binding_id
            for bound in bound_policies
            if not bound.policy.parallel_safe
        ]
        if unsafe:
            raise ValueError(
                "decision_workers > 1 requires parallel_safe policies: "
                + ", ".join(unsafe)
            )
    scheduler = cls.__new__(cls)
    scheduler._mode = "routed"
    scheduler.plan = plan
    scheduler.manifest = manifest
    scheduler.event_store = event_store
    scheduler.decision_workers = decision_workers
    return scheduler
```

Create one `RuntimeContext` per `(binding, entity)` scope and one per environment scope. Materialize policy iterables in the worker call. In serial mode iterate registry order. In parallel mode submit one future per entity with its registry index, then sort completed results by that index before flattening. Preserve binding order and each iterable's proposal order.

Route validated proposals into a dictionary initialized with every compiled module ID and call only `plan.env_schedule`, exactly once per scheduled module, passing its list even when empty.

- [x] **Step 5: Run the routed happy-path and legacy suites on both interpreters**

Run:

```bash
PYTHONDONTWRITEBYTECODE=1 /bin/python3.10 -m unittest tests.test_scheduler -q
PYTHONDONTWRITEBYTECODE=1 /opt/conda/bin/python3.12 -m unittest tests.test_scheduler -q
```

Expected: both scheduler suites report `OK`; all legacy tests still pass. Do not commit.

## Task 7: Fail Closed on Invalid Proposals and Clearing Results

**Files:**

- Modify: `tests/test_scheduler.py`
- Modify: `agenteconomy_v2/scheduler/scheduler.py`

- [x] **Step 1: Add table-driven proposal validation tests**

Add a configurable policy test double and one test covering these concrete invalid values:

```python
invalid_proposals = (
    (object(), "must be an ActionProposal"),
    (ActionProposal("", 1, "h1", "buy_goods", {}), "proposal_id"),
    (ActionProposal("p1", True, "h1", "buy_goods", {}), "month"),
    (ActionProposal("p1", 2, "h1", "buy_goods", {}), "current month"),
    (ActionProposal("p1", 1, "h2", "buy_goods", {}), "actor"),
    (ActionProposal("p1", 1, "h1", "", {}), "action_type"),
    (ActionProposal("p1", 1, "h1", "unrouted", {}), "no route"),
)
```

For every case, call `step(1)`, assert `RuntimeExecutionError` with the indicated stable fragment, assert no environment call, and assert neither `events` nor `snapshots` exists. Add a separate two-policy case where both return `proposal_id="p1"`; assert `duplicate proposal_id: p1` before environment execution.

- [x] **Step 2: Add clearing-result and cross-module validation tests**

Add cases for:

```python
invalid_results = (
    (object(), "must be a ClearingResult"),
    (ClearingResult(events=[object()]), "must be an Event"),
    (ClearingResult(events=[Event("", 1, "cleared", {})]), "event_id"),
    (ClearingResult(events=[Event("e1", True, "cleared", {})]), "event month"),
    (ClearingResult(events=[Event("e1", 2, "cleared", {})]), "current month"),
    (ClearingResult(events=[Event("e1", 1, "", {})]), "event_type"),
    (ClearingResult(snapshot_delta=MappingProxyType({})), "snapshot_delta"),
)
```

Each case must assert no replay writes. Add one case where two modules return
`event_id="e1"` and assert `duplicate event_id: e1`. Add one case where the first
module returns `snapshot_delta={"balance": 1}` and the second returns
`snapshot_delta={"balance": 2}`; assert
`snapshot key owned by multiple modules: balance`. Prove both environment
`clear()` calls completed before the overlap error and before any replay write.

- [x] **Step 3: Run the new failure tests and confirm RED**

Run the new methods on Python 3.10. Expected: current routed code either accepts invalid values, raises an unstable built-in exception, or writes too early.

- [x] **Step 4: Implement validation before all environment calls and writes**

Add exact-string validation that never interpolates arbitrary object reprs:

```python
def _runtime_identifier(value: Any, label: str) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise RuntimeExecutionError(
            f"{label} must be an exact nonempty string without outer whitespace"
        )
    return value
```

For every policy result, materialize it, then validate all proposals before invoking any environment. Track proposal IDs in a set. Route only after type, ID, month, actor, action type, uniqueness, and ownership pass.

Collect every `(BoundEnvModule, ClearingResult)` first. Validate every result and merge snapshot deltas into an in-memory dictionary before calling `EventStore`. Track event IDs across all modules and snapshot-key ownership by module ID. Use `type(result.snapshot_delta) is dict` so custom mappings cannot introduce mutation or iteration side effects.

Only after all validations pass, append events in schedule/result order, write one snapshot, and return `StepResult`. Propagate policy and environment implementation exceptions unchanged. Do not promise rollback after persistence starts.

- [x] **Step 5: Run scheduler tests on both interpreters**

Run:

```bash
PYTHONDONTWRITEBYTECODE=1 /bin/python3.10 -m unittest tests.test_scheduler -q
PYTHONDONTWRITEBYTECODE=1 /opt/conda/bin/python3.12 -m unittest tests.test_scheduler -q
git diff --check
```

Expected: both report `OK`; every fail-closed test proves no replay writes. Do not commit.

## Task 8: Prove Parallel Determinism and Context Isolation

**Files:**

- Modify: `tests/test_scheduler.py`
- Modify: `agenteconomy_v2/scheduler/scheduler.py`

- [x] **Step 1: Add routed serial/parallel replay-byte equivalence test**

Build two fresh plans because compiled policy and environment instances must not be shared across schedulers. Run one with `decision_workers=1` and one with `decision_workers=2`, using the same v2 spec, manifest, entities, and component behavior. Assert exact equality of:

```python
serial_events = (Path(serial_dir) / "events" / "month_0001.jsonl").read_bytes()
parallel_events = (Path(parallel_dir) / "events" / "month_0001.jsonl").read_bytes()
serial_snapshot = (Path(serial_dir) / "snapshots" / "month_0001.json").read_bytes()
parallel_snapshot = (Path(parallel_dir) / "snapshots" / "month_0001.json").read_bytes()

self.assertEqual(serial_events, parallel_events)
self.assertEqual(serial_snapshot, parallel_snapshot)
```

- [x] **Step 2: Add scoped-context and unsafe-policy tests**

Use a policy that records `id(context)`, `context.scope`, and four random values from `context.rng("decision")`. Assert:

- each `(binding_id, entity_id)` receives a distinct context object;
- scopes are exactly `("policy", binding_id, "entity", entity_id)`;
- serial and parallel random sequences match per scope;
- different binding or entity scopes produce different sequences;
- environment scope is exactly `("env", module_id)`;
- `decision_workers=2` rejects the binding ID of every policy whose `parallel_safe` is false before a step runs.

- [x] **Step 3: Run the new tests and confirm RED if ordering or sharing is wrong**

Name the methods
`test_routed_serial_and_parallel_replay_bytes_match`,
`test_routed_contexts_are_scoped_fresh_and_rng_deterministic`, and
`test_routed_parallel_workers_reject_unsafe_binding`, then run:

```bash
PYTHONDONTWRITEBYTECODE=1 /bin/python3.10 -m unittest \
  tests.test_scheduler.SchedulerTest.test_routed_serial_and_parallel_replay_bytes_match \
  tests.test_scheduler.SchedulerTest.test_routed_contexts_are_scoped_fresh_and_rng_deterministic \
  tests.test_scheduler.SchedulerTest.test_routed_parallel_workers_reject_unsafe_binding -q
```

Expected: PASS only if Task 6 already created fresh contexts and sorted parallel
results correctly; otherwise record the concrete mismatch before editing.

- [x] **Step 4: Make the minimal ordering or isolation correction**

Keep worker inputs immutable and component-scoped. Do not share a base mutable context dictionary. Do not use completion order. Store registry index with each future and flatten by index; within each entity, preserve `policies_by_entity_type[entity.entity_type]` order and each policy iterable order. No global RNG or shared `random.Random` may be introduced.

- [x] **Step 5: Run all Phase 1B focused tests on both interpreters**

Run:

```bash
PYTHONDONTWRITEBYTECODE=1 /bin/python3.10 -m unittest \
  tests.test_experiment_spec \
  tests.test_runtime_context \
  tests.test_runtime_registries \
  tests.test_execution_plan \
  tests.test_scheduler -q
PYTHONDONTWRITEBYTECODE=1 /opt/conda/bin/python3.12 -m unittest \
  tests.test_experiment_spec \
  tests.test_runtime_context \
  tests.test_runtime_registries \
  tests.test_execution_plan \
  tests.test_scheduler -q
```

Expected: both focused matrices report `OK`. Do not commit.

## Task 9: Export the Public Boundary and Document Phase 1B

**Files:**

- Create: `agenteconomy_v2/runtime/__init__.py`
- Modify: `agenteconomy_v2/scheduler/__init__.py`
- Modify: `README.md`
- Create: `tests/test_public_api.py`

- [x] **Step 1: Add public import tests**

Create `tests/test_public_api.py`:

```python
import unittest

from agenteconomy_v2.runtime import (
    BoundEnvModule,
    BoundPolicy,
    EntityRegistry,
    EnvModuleRegistration,
    EnvModuleRegistry,
    ExecutionPlan,
    ExecutionPlanCompiler,
    PolicyRegistration,
    PolicyRegistry,
    RuntimeAssemblyError,
    RuntimeContext,
    RuntimeExecutionError,
)
from agenteconomy_v2.scheduler import Scheduler, StepResult


class PublicApiTest(unittest.TestCase):
    def test_runtime_and_scheduler_public_exports_are_importable(self):
        exported = (
            BoundEnvModule,
            BoundPolicy,
            EntityRegistry,
            EnvModuleRegistration,
            EnvModuleRegistry,
            ExecutionPlan,
            ExecutionPlanCompiler,
            PolicyRegistration,
            PolicyRegistry,
            RuntimeAssemblyError,
            RuntimeContext,
            RuntimeExecutionError,
            Scheduler,
            StepResult,
        )
        for value in exported:
            with self.subTest(value=value):
                self.assertIsNotNone(value)


if __name__ == "__main__":
    unittest.main()
```

- [x] **Step 2: Run the public API test and confirm RED**

Run:

```bash
PYTHONDONTWRITEBYTECODE=1 /bin/python3.10 -m unittest tests.test_public_api -q
```

Expected: import failures because exports have not been added.

- [x] **Step 3: Add explicit exports without wildcard imports**

Create `agenteconomy_v2/runtime/__init__.py`:

```python
from agenteconomy_v2.runtime.context import RuntimeContext
from agenteconomy_v2.runtime.errors import (
    RuntimeAssemblyError,
    RuntimeExecutionError,
)
from agenteconomy_v2.runtime.execution_plan import (
    BoundEnvModule,
    BoundPolicy,
    ExecutionPlan,
    ExecutionPlanCompiler,
)
from agenteconomy_v2.runtime.registries import (
    EntityRegistry,
    EnvModuleRegistration,
    EnvModuleRegistry,
    PolicyRegistration,
    PolicyRegistry,
)

__all__ = [
    "BoundEnvModule",
    "BoundPolicy",
    "EntityRegistry",
    "EnvModuleRegistration",
    "EnvModuleRegistry",
    "ExecutionPlan",
    "ExecutionPlanCompiler",
    "PolicyRegistration",
    "PolicyRegistry",
    "RuntimeAssemblyError",
    "RuntimeContext",
    "RuntimeExecutionError",
]
```

Modify `agenteconomy_v2/scheduler/__init__.py`:

```python
from agenteconomy_v2.scheduler.scheduler import Scheduler, StepResult

__all__ = ["Scheduler", "StepResult"]
```

Do not export private helpers or factory type aliases.

- [x] **Step 4: Add the README Phase 1B boundary**

After `## Experiment Specifications` and before `## V1 Regression Baseline`, add:

```markdown
## Runtime Assembly and Routing

Schema version 2 binds each action type to exactly one declared environment
module. Explicit policy and environment registries compile the validated spec
and runtime entities into an immutable `ExecutionPlan`; routed execution then
uses `Scheduler.from_plan()` with deterministic component-scoped context and
random streams.

Schema version 1 remains readable and hash-compatible, but only
`Scheduler.from_legacy()` preserves its prototype broadcast behavior. The future
runner will use the compiled-plan path exclusively. See the
[runtime assembly and routing design](docs/superpowers/specs/2026-07-25-runtime-assembly-routing-design.md)
for the Phase 1B contract and explicit non-goals.
```

- [x] **Step 5: Run public API and README integrity checks**

Run:

```bash
PYTHONDONTWRITEBYTECODE=1 /bin/python3.10 -m unittest tests.test_public_api -q
PYTHONDONTWRITEBYTECODE=1 /opt/conda/bin/python3.12 -m unittest tests.test_public_api -q
test -f docs/superpowers/specs/2026-07-25-runtime-assembly-routing-design.md
rg -n '^## (Experiment Specifications|Runtime Assembly and Routing|V1 Regression Baseline)$' README.md
```

Expected: both tests report `OK`; the design path exists; heading order is Experiment Specifications, Runtime Assembly and Routing, V1 Regression Baseline. Do not commit.

## Task 10: Full Verification, Independent Codex Review, and Fix Loop

**Files:**

- Inspect every file listed in this plan.
- Do not create a commit or push.

- [x] **Step 1: Run both complete V2 suites from a clean process**

Run:

```bash
PYTHONDONTWRITEBYTECODE=1 /bin/python3.10 -m unittest discover -s tests -q
PYTHONDONTWRITEBYTECODE=1 /opt/conda/bin/python3.12 -m unittest discover -s tests -q
```

Expected: both commands report `OK`. Record exact test counts in the handoff.

- [x] **Step 2: Verify the frozen V1 baseline against the real roots**

Run from the V2 repository:

```bash
/bin/python3.10 -m agenteconomy_v2.baselines verify \
  --manifest v1_regression_baseline/manifest.json \
  --artifact-root /home/dataset-assist-0/xiaxu/code/AgentEconomy/output \
  --source-root /home/dataset-assist-0/xiaxu/code/AgentEconomy
```

Expected JSON fields:

```json
{
  "overall_status": "complete_ok",
  "artifact_status": "ok",
  "analysis_status": "ok",
  "artifact_result": {
    "declared_count": 325,
    "checked_count": 325,
    "matching_count": 325,
    "issues": []
  },
  "analysis_result": {
    "declared_count": 6,
    "checked_count": 6,
    "matching_count": 6,
    "issues": []
  }
}
```

- [x] **Step 3: Run the two V1 regression groups and preserve V1 state**

Capture the checkpoint directory set and tracked state before the tests:

```bash
git -C /home/dataset-assist-0/xiaxu/code/AgentEconomy status --porcelain=v1
find /home/dataset-assist-0/xiaxu/code/AgentEconomy/output/checkpoints \
  -mindepth 1 -maxdepth 1 -type d -printf '%f\n' \
  | sort > /tmp/agenteconomy-phase1b-checkpoints-before.txt
```

The git output must be empty. Then run:

```bash
cd /home/dataset-assist-0/xiaxu/code/AgentEconomy
.venv/bin/python -m unittest \
  tests.test_simulation_config \
  tests.test_accounting_invariants \
  tests.test_init_calibration -q
.venv/bin/python -m unittest tests.test_simulator_accounting_invariants -q
```

Expected: first group `Ran 11 tests` and `OK`; second group `Ran 27 tests` and `OK`. Return to the V2 repository and identify any new directory:

```bash
cd /home/dataset-assist-0/xiaxu/code/AgentEconomyV2
find /home/dataset-assist-0/xiaxu/code/AgentEconomy/output/checkpoints \
  -mindepth 1 -maxdepth 1 -type d -printf '%f\n' \
  | sort > /tmp/agenteconomy-phase1b-checkpoints-after.txt
comm -13 \
  /tmp/agenteconomy-phase1b-checkpoints-before.txt \
  /tmp/agenteconomy-phase1b-checkpoints-after.txt
git -C /home/dataset-assist-0/xiaxu/code/AgentEconomy status --porcelain=v1
```

The final git output must be empty. Validate every newly printed directory without
deleting it:

```bash
while IFS= read -r checkpoint_name; do
  case "$checkpoint_name" in
    ""|*[!0-9_]*) exit 2 ;;
  esac
  checkpoint_path="/home/dataset-assist-0/xiaxu/code/AgentEconomy/output/checkpoints/$checkpoint_name"
  test -d "$checkpoint_path"
  find "$checkpoint_path" -mindepth 1 -print
done < <(
  comm -13 \
    /tmp/agenteconomy-phase1b-checkpoints-before.txt \
    /tmp/agenteconomy-phase1b-checkpoints-after.txt
)
```

Require empty `find` output. Request explicit permission before running `rmdir`
with each validated absolute path. Never remove a pre-existing or nonempty
directory.

- [x] **Step 4: Run repository hygiene checks**

Run:

```bash
git diff --check
git status --short --branch
rg -n 'T[B]D|T[O]DO|F[I]XME|implement lat[e]r|fill in deta[i]ls' \
  docs/superpowers/specs/2026-07-25-runtime-assembly-routing-design.md \
  docs/superpowers/plans/2026-07-25-runtime-assembly-routing.md
rg -n '[[:blank:]]+$' \
  README.md \
  agenteconomy_v2/core/experiment_spec.py \
  agenteconomy_v2/runtime/__init__.py \
  agenteconomy_v2/runtime/context.py \
  agenteconomy_v2/runtime/errors.py \
  agenteconomy_v2/runtime/registries.py \
  agenteconomy_v2/runtime/execution_plan.py \
  agenteconomy_v2/scheduler/__init__.py \
  agenteconomy_v2/scheduler/scheduler.py \
  tests/test_experiment_spec.py \
  tests/test_runtime_context.py \
  tests/test_runtime_registries.py \
  tests/test_execution_plan.py \
  tests/test_scheduler.py \
  tests/test_public_api.py \
  docs/superpowers/specs/2026-07-25-runtime-assembly-routing-design.md \
  docs/superpowers/plans/2026-07-25-runtime-assembly-routing.md
```

Expected: whitespace check is empty; status contains only intended migration work plus unrelated pre-existing files; placeholder and trailing-whitespace scans are empty.

- [x] **Step 5: Invoke independent Codex GPT-5.4 high/1M review**

Run this exact command from any directory:

```bash
codex exec \
  -C /home/dataset-assist-0/xiaxu/code/AgentEconomyV2 \
  -m gpt-5.4 \
  -c 'model_reasoning_effort="high"' \
  -c 'model_context_window=1000000' \
  -s read-only \
  -o /tmp/agenteconomy-v2-phase1b-review.txt \
  review 'Perform a read-only, findings-first review of the Phase 1B runtime assembly and routing implementation. Read docs/superpowers/specs/2026-07-25-runtime-assembly-routing-design.md and docs/superpowers/plans/2026-07-25-runtime-assembly-routing.md, then inspect every affected production and test file, including untracked files. Check behavioral correctness, schema v1 hash compatibility, schema v2 canonical routing, registry and factory isolation, immutable ExecutionPlan topology, RuntimeContext RNG determinism, routed scheduler ordering and fail-closed persistence, legacy behavior preservation, Python 3.10 compatibility, missing tests, and scope creep into Phase 1C. Do not modify files. Report findings first, ordered Critical, Important, Minor, with exact file and line references. State explicitly whether any Critical or Important findings remain.'
```

Expected: exit code `0` and `/tmp/agenteconomy-v2-phase1b-review.txt` contains the final review. If `gpt-5.4`, `high`, or the 1,000,000-token context setting is unavailable, preserve the exact error and report it; do not silently substitute a different model, reasoning effort, or context size.

- [x] **Step 6: Fix all Critical and Important findings with TDD**

For each accepted finding:

1. reproduce it with the narrowest failing `unittest` on Python 3.10;
2. make the smallest production change that passes the test;
3. run the focused test on Python 3.10 and 3.12;
4. run the complete V2 suites;
5. repeat the Codex command from Step 5.

Do not implement Minor suggestions that add unapproved scope. Challenge incorrect findings with concrete code and test evidence rather than changing behavior blindly. Continue until the reviewer explicitly reports no Critical or Important findings.

- [x] **Step 7: Repeat the final verification matrix after the last fix**

Repeat Steps 1 through 4 after the final review fix. The final handoff must report:

- Python 3.10 full V2 test count and `OK`;
- Python 3.12 full V2 test count and `OK`;
- V1 verifier `325/325/325`, `6/6/6`, and `complete_ok`;
- V1 tests `11/11` and `27/27`;
- V1 tracked status empty;
- no test-generated checkpoint directory remains;
- Codex model `gpt-5.4`, reasoning `high`, context `1000000`, and final no-Critical/no-Important result;
- no commit and no push.

## Plan Self-Review

- **Spec coverage:** Tasks 1-9 cover every approved Phase 1B contract: schema v2, v1 compatibility, registries, compilation, context, routed execution, fail-closed validation, parallel determinism, legacy isolation, exports, and docs. Task 10 covers both repository gates and independent review.
- **Scope boundary:** The plan does not add a runner, population builder registry, protocol schema, markets, transaction layer, plugin discovery, YAML, trainable orchestration, external dependencies, or V1 writes.
- **Type consistency:** `RuntimeAssemblyError` and `RuntimeExecutionError` live in `runtime/errors.py`; registries and compiler import the former, scheduler imports the latter. `ExecutionPlanCompiler.compile(spec, entities)` returns the exact `ExecutionPlan` consumed by `Scheduler.from_plan(plan, manifest, event_store, decision_workers)`.
- **Canonical contract:** v1 remains pinned to `047fbcd34c3216d72306415a0d761e5e8c442e5dc254240a59c4985e7a926014`; the specified v2 fixture is pinned to `88c147b8d32ed7fa506a81b8c2d0a7e0103b15b5a547421fb93e9887a89deffd`.
- **Publication boundary:** Every former commit checkpoint is replaced by status and verification evidence. No task authorizes commit, push, reset, checkout, or deletion of user files.
