from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from types import MappingProxyType
from typing import Any, ClassVar

__all__ = [
    "ComponentSpec",
    "EnvModuleSpec",
    "EnvRouteSpec",
    "EnvScheduleStepSpec",
    "ExperimentSpec",
    "ExperimentSpecValidationError",
    "InitializationSpec",
    "PolicyBindingSpec",
    "PopulationSpec",
    "TimelineSpec",
]

_CANONICAL_JSON_STRING_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"')
_MAX_OPEN_JSON_CONTAINER_DEPTH = 128


class ExperimentSpecValidationError(ValueError):
    pass


def _fail(path: str, reason: str) -> None:
    raise ExperimentSpecValidationError(f"{path}: {reason}")


def _utf8_text(value: str, path: str) -> str:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        _fail(path, "must be valid UTF-8 text")
    return value


def _object(value: Any, path: str) -> dict[str, Any]:
    if type(value) is not dict:
        _fail(path, "must be an object")
    for key in value:
        if type(key) is not str:
            _fail(path, "object keys must be strings")
        _utf8_text(key, path)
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
    _utf8_text(value, path)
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


def _freeze_json(
    value: Any,
    path: str,
    active: set[int],
    container_depth: int,
) -> Any:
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
        return _utf8_text(value, path)
    if type(value) is dict:
        container_depth += 1
        if container_depth > _MAX_OPEN_JSON_CONTAINER_DEPTH:
            _fail(
                path,
                "JSON nesting exceeds "
                f"{_MAX_OPEN_JSON_CONTAINER_DEPTH} container levels",
            )
        _object(value, path)
        marker = id(value)
        if marker in active:
            _fail(path, "cyclic reference is not valid JSON")
        active.add(marker)
        try:
            frozen = {
                key: _freeze_json(
                    value[key],
                    _key_path(path, key),
                    active,
                    container_depth,
                )
                for key in sorted(value)
            }
            return MappingProxyType(frozen)
        finally:
            active.remove(marker)
    if type(value) is list:
        container_depth += 1
        if container_depth > _MAX_OPEN_JSON_CONTAINER_DEPTH:
            _fail(
                path,
                "JSON nesting exceeds "
                f"{_MAX_OPEN_JSON_CONTAINER_DEPTH} container levels",
            )
        marker = id(value)
        if marker in active:
            _fail(path, "cyclic reference is not valid JSON")
        active.add(marker)
        try:
            return tuple(
                _freeze_json(
                    item,
                    f"{path}[{index}]",
                    active,
                    container_depth,
                )
                for index, item in enumerate(value)
            )
        finally:
            active.remove(marker)
    _fail(path, "must contain only JSON values")


def _freeze_object(value: Any, path: str) -> Mapping[str, Any]:
    _object(value, path)
    return _freeze_json(value, path, set(), container_depth=0)


def _thaw_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _thaw_json(item) for key, item in value.items()}
    if type(value) is tuple:
        return [_thaw_json(item) for item in value]
    return value


def _canonical_dump(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _canonical_dump_with_unbounded_integers(value: Any) -> str:
    strings: set[str] = set()

    def collect_strings(item: Any) -> None:
        if type(item) is str:
            strings.add(item)
        elif type(item) is dict:
            strings.update(item)
            for child in item.values():
                collect_strings(child)
        elif type(item) is list:
            for child in item:
                collect_strings(child)

    collect_strings(value)
    replacements: dict[str, str] = {}
    marker_index = 0

    def replace_unencodable_integers(item: Any) -> Any:
        nonlocal marker_index
        if type(item) is int:
            try:
                int.__repr__(item)
            except ValueError:
                while True:
                    marker = (
                        "\x00AgentEconomyV2 canonical integer "
                        f"{marker_index}\x00"
                    )
                    marker_index += 1
                    if marker not in strings:
                        break
                strings.add(marker)
                replacements[_canonical_dump(marker)] = Decimal(
                    item
                ).to_eng_string()
                return marker
            return item
        if type(item) is dict:
            return {
                key: replace_unencodable_integers(child)
                for key, child in item.items()
            }
        if type(item) is list:
            return [replace_unencodable_integers(child) for child in item]
        return item

    transformed = replace_unencodable_integers(value)
    if not replacements:
        raise ValueError
    canonical = _canonical_dump(transformed)

    def replace_integer_token(match: re.Match[str]) -> str:
        token = match.group(0)
        return replacements.get(token, token)

    return _CANONICAL_JSON_STRING_TOKEN.sub(replace_integer_token, canonical)


def _canonical_dump_valid_json(value: Any) -> str:
    try:
        return _canonical_dump(value)
    except ValueError:
        return _canonical_dump_with_unbounded_integers(value)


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
        initialization = InitializationSpec._from_dict(
            data["initialization"], f"{path}.initialization"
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
                "must equal recorded_months - analysis_burnin_months",
            )
        return cls(
            initialization=initialization,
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


@dataclass(frozen=True, eq=False)
class ComponentSpec:
    __hash__ = None

    component_id: str
    config: Mapping[str, Any]

    def __eq__(self, other: object) -> bool:
        if type(other) is not type(self):
            return NotImplemented
        return _canonical_dump_valid_json(
            self.to_dict()
        ) == _canonical_dump_valid_json(other.to_dict())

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
    __hash__ = None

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
        builder = ComponentSpec._from_dict(data["builder"], f"{path}.builder")
        households = _integer(data["households"], f"{path}.households")
        firms = _integer(data["firms"], f"{path}.firms")
        if households < 0:
            _fail(f"{path}.households", "must be at least 0")
        if firms < 0:
            _fail(f"{path}.firms", "must be at least 0")
        return cls(builder=builder, households=households, firms=firms)

    def to_dict(self) -> dict[str, Any]:
        return {
            "builder": self.builder.to_dict(),
            "households": self.households,
            "firms": self.firms,
        }


@dataclass(frozen=True, eq=False)
class PolicyBindingSpec:
    __hash__ = None

    binding_id: str
    entity_type: str
    policy_id: str
    config: Mapping[str, Any]

    def __eq__(self, other: object) -> bool:
        if type(other) is not type(self):
            return NotImplemented
        return _canonical_dump_valid_json(
            self.to_dict()
        ) == _canonical_dump_valid_json(other.to_dict())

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


@dataclass(frozen=True, eq=False)
class EnvModuleSpec:
    __hash__ = None

    module_id: str
    module_type: str
    config: Mapping[str, Any]

    def __eq__(self, other: object) -> bool:
        if type(other) is not type(self):
            return NotImplemented
        return _canonical_dump_valid_json(
            self.to_dict()
        ) == _canonical_dump_valid_json(other.to_dict())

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
            _fail(f"{path}.type", "only 'env' is supported")
        return cls(
            type=step_type,
            module_id=_identifier(data["module_id"], f"{path}.module_id"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {"type": self.type, "module_id": self.module_id}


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

    def __eq__(self, other: object) -> bool:
        if type(other) is not type(self):
            return NotImplemented
        return self.canonical_json() == other.canonical_json()

    @classmethod
    def from_dict(cls, value: Any) -> ExperimentSpec:
        try:
            return cls._from_dict(value)
        except ExperimentSpecValidationError:
            raise
        except RecursionError:
            _fail("$", "JSON nesting is too deep")

    @classmethod
    def _from_dict(cls, value: Any) -> ExperimentSpec:
        _object(value, "$")
        if "schema_version" not in value:
            _fail("$", "missing fields: schema_version")
        schema_version = _integer(value["schema_version"], "$.schema_version")
        if schema_version not in cls.SUPPORTED_SCHEMA_VERSIONS:
            _fail("$.schema_version", "unsupported schema version")
        root_fields = ROOT_FIELDS_V1 if schema_version == 1 else ROOT_FIELDS_V2
        data = _typed_object(value, "$", root_fields)

        experiment = _typed_object(
            data["experiment"],
            "$.experiment",
            frozenset({"name", "seeds"}),
        )
        name = _identifier(experiment["name"], "$.experiment.name")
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

        timeline = TimelineSpec._from_dict(data["timeline"], "$.timeline")
        population = PopulationSpec._from_dict(
            data["population"], "$.population"
        )

        groups_data = _object(data["groups"], "$.groups")
        groups: dict[str, Mapping[str, Any]] = {}
        for group_id in sorted(groups_data):
            _identifier(group_id, "$.groups")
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
            name=name,
            seeds=tuple(seeds),
            timeline=timeline,
            population=population,
            groups=MappingProxyType(groups),
            policy_bindings=tuple(bindings),
            env_modules=tuple(modules),
            routes=tuple(routes),
            schedule=tuple(schedule),
            metrics=tuple(metrics),
        )

    def to_dict(self) -> dict[str, Any]:
        value: dict[str, Any] = {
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
        if self.schema_version == 2:
            value["routes"] = [route.to_dict() for route in self.routes]
        return value

    def canonical_json(self) -> str:
        value = self.to_dict()
        try:
            return _canonical_dump(value)
        except (TypeError, ValueError, UnicodeEncodeError):
            try:
                return _canonical_dump_with_unbounded_integers(value)
            except (TypeError, ValueError, UnicodeEncodeError):
                _fail("$", "canonical JSON serialization failed")

    def content_hash(self) -> str:
        try:
            payload = self.canonical_json().encode("utf-8")
        except UnicodeEncodeError:
            _fail("$", "canonical JSON is not valid UTF-8 text")
        return hashlib.sha256(payload).hexdigest()
