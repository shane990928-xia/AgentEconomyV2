# AgentEconomyV2 Runtime Assembly and Routing Design

Date: 2026-07-25

Status: Phase 1B approved design target

## 1. Goal

Phase 1B turns a schema version 2 `ExperimentSpec` into a deterministic,
validated execution topology. It removes the prototype scheduler's two broadcast
behaviors for spec-backed execution:

1. every policy running for every entity;
2. every proposal being sent to every environment module.

The phase adds explicit component registries, compiled policy bindings, explicit
proposal routes, an immutable runtime context, and a routed scheduler entry point.
It does not implement the full run lifecycle. Population construction, output
directory creation, manifest persistence, and the month loop remain Phase 1C
runner work.

The design keeps these project constraints:

- V1 remains read-only and runnable;
- Python 3.10 and 3.12 remain supported;
- the V2 runtime keeps its standard-library-only dependency boundary;
- schema v1 parsing, round-trip output, and canonical hash remain unchanged;
- no commit or push occurs without separate authorization.

## 2. Approved Decisions

The design uses the following decisions approved during review:

1. routing is explicit data in `ExperimentSpec`, not inferred from component
   registration and not embedded in `ActionProposal`;
2. routes are introduced by schema version 2; schema v1 is still readable and
   hashable but cannot produce a routed execution plan;
3. routes are an ordered list of exact typed objects;
4. route order belongs to experiment identity and therefore affects the canonical
   hash, while environment execution order remains controlled only by `schedule`;
5. a proposal action type has exactly one environment owner; fan-out is not
   supported;
6. registries resolve factories only during compilation; scheduler steps never
   perform live registry lookups;
7. compilation produces an immutable `ExecutionPlan` topology;
8. runtime context is a frozen value object that also implements the existing
   read-only `Mapping` interface;
9. routed execution uses `Scheduler.from_plan(...)`;
10. prototype broadcast behavior is isolated behind
    `Scheduler.from_legacy(...)` and must not be used by the future runner;
11. schema-configured decision protocols are deferred because schema v2 does not
    describe them;
12. trainable orchestration is future work above the schema boundary and adds no
    Phase 1B implementation scope.

## 3. Current Problem

The current scheduler accepts flat lists of entities, policies, protocols, and
environment modules. During a step it invokes every policy for every entity and
passes the complete proposal list to every environment module. That behavior was
appropriate for the minimal kernel foundation, but it cannot safely execute a
multi-market experiment:

- a household policy can run against a firm;
- a labor proposal can reach a goods or credit module;
- multiple environment modules can commit the same proposal;
- missing component IDs are not detected before execution;
- mutable context dictionaries make deterministic parallel execution harder to
  reason about.

Phase 1A now supplies stable component IDs, policy bindings, environment module
declarations, schedule entries, canonical experiment identity, and declared
seeds. Phase 1B consumes those contracts rather than inventing implicit runtime
defaults.

## 4. Architecture

The runtime data flow is:

```text
ExperimentSpec v2 + runtime entities
  -> EntityRegistry
  -> PolicyRegistry / EnvModuleRegistry factory resolution
  -> ExecutionPlanCompiler
  -> immutable ExecutionPlan topology
  -> Scheduler.from_plan(plan, manifest, event_store)
  -> RuntimeContext per step and per component scope
  -> routed policy decisions and environment clearing
  -> existing EventStore
```

Registry lookup is strictly an assembly concern. The compiler resolves every
configured ID, creates component instances, validates the resulting topology,
and freezes lookup tables before a scheduler is constructed. A scheduler step
therefore has no mutable discovery mechanism and no dependence on registration
order outside the explicit spec lists.

## 5. ExperimentSpec Schema Version 2

### 5.1 Version dispatch

`ExperimentSpec.from_dict()` supports exact integer versions 1 and 2.

- Version 1 requires exactly the existing root fields and rejects `routes` as an
  unknown field.
- Version 2 requires all version 1 fields plus `routes`.
- Version 1 `to_dict()` omits `routes` and must remain byte-for-byte compatible
  with the existing canonical fixture.
- Version 2 `to_dict()` includes `routes` in the caller-provided order.
- Direct construction of nested dataclasses remains outside the supported raw
  configuration API. `ExperimentSpec.from_dict()` is the strict entry point.

The in-memory `ExperimentSpec` may represent version 1 routes as an empty tuple,
but serialization is schema-aware: the field is omitted for version 1 and
required for version 2.

### 5.2 EnvRouteSpec

Schema version 2 adds the frozen value object:

```python
@dataclass(frozen=True)
class EnvRouteSpec:
    action_type: str
    module_id: str
```

External form:

```json
{
  "routes": [
    {"action_type": "apply_job", "module_id": "labor"},
    {"action_type": "buy_goods", "module_id": "goods"}
  ]
}
```

Validation rules:

- `routes` must be an exact JSON array;
- each entry must be an exact object with only `action_type` and `module_id`;
- both fields use the existing strict identifier validation;
- `action_type` must be unique across the route list;
- `module_id` must reference one declared `env_modules` entry;
- one module may own multiple action types;
- routes may be empty;
- route order is preserved and affects canonical JSON and hash;
- route order does not affect environment clearing order;
- no fan-out, conditions, fallback, priority, wildcard, or group routing exists in
  schema version 2.

An environment module with no assigned action type is still valid. The scheduler
calls it in schedule order with an empty proposal list so that periodic modules
can run without proposal input.

### 5.3 Canonical compatibility

Existing version 1 fixtures must prove:

- canonical JSON is unchanged;
- content hash is unchanged;
- object key order remains non-semantic;
- every existing semantic list retains its existing order behavior.

New version 2 fixtures must prove:

- route object key order does not affect the hash;
- route list order does affect the hash;
- any route action type or module change affects the hash;
- version 1 and otherwise-equivalent version 2 documents have different hashes.

## 6. Runtime Components

### 6.1 EntityRegistry

`EntityRegistry` stores runtime entity instances, not factories.

Construction accepts an iterable of `Entity` instances and validates:

- each item is an `Entity` instance;
- `entity_id` and `entity_type` are exact nonempty strings without outer
  whitespace;
- every `entity_id` is unique.

The registry stores entities in ascending `entity_id` order and exposes read-only
lookup by ID and read-only ordered lookup by entity type. Registry topology is
immutable. Entity state remains mutable because state mutation is part of the
simulation model.

Phase 1B does not compare the supplied entities to `population.households` or
`population.firms`. Population construction and count reconciliation belong to
the Phase 1C builder and runner.

### 6.2 PolicyRegistry

`PolicyRegistry` is an explicit ordered collection of unique
`policy_id -> factory` registrations. It is built from an iterable of entries so
that duplicate IDs can be detected before a mapping would overwrite them.

Conceptual factory contract:

```python
PolicyFactory = Callable[[Mapping[str, Any]], Policy]
```

The compiler invokes the resolved factory once for every policy binding, passing
the binding's already-frozen config. Each binding must receive a distinct policy
instance. A factory that returns the same object for multiple bindings is rejected
because hidden shared mutable policy state would violate binding isolation.

### 6.3 EnvModuleRegistry

`EnvModuleRegistry` is an explicit ordered collection of unique
`module_type -> factory` registrations.

Conceptual factory contract:

```python
EnvModuleFactory = Callable[[Mapping[str, Any]], EnvModule]
```

The compiler invokes the factory once for every environment module declaration.
Each `module_id` receives a distinct environment instance. Shared singleton
results are rejected.

### 6.4 Registry invariants

Both factory registries:

- copy registrations on construction and expose read-only lookup;
- provide stable diagnostic iteration, but registration order does not affect
  policy binding order, route ownership, environment schedule, or experiment
  identity;
- reject invalid and duplicate registration IDs;
- reject non-callable factories;
- reject unknown component IDs with stable assembly errors;
- do not scan modules, import arbitrary paths, mutate global state, or silently
  replace an existing registration;
- validate factory return type with `isinstance`, allowing legitimate subclasses;
- pass frozen config to factories; a component that requires a mutable working
  copy must create that copy explicitly.

## 7. ExecutionPlan Compilation

### 7.1 Bound values

The compiler creates frozen wrappers:

```python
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
```

The wrappers freeze component identity and placement. They do not claim that an
arbitrary policy or environment implementation is internally immutable.

### 7.2 ExecutionPlan

The compiled topology contains:

```python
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

Mappings are copied and exposed through read-only proxies. Lists with semantic
order are stored as tuples.

### 7.3 Compiler flow

Conceptual API:

```python
compiler = ExecutionPlanCompiler(policy_registry, env_module_registry)
plan = compiler.compile(spec=spec, entities=entities)
```

Compilation proceeds in this order:

1. reject every schema version other than 2 before invoking any factory;
2. construct `EntityRegistry`;
3. resolve policy bindings in spec order;
4. instantiate one policy per binding and validate return type and identity;
5. group bound policies by `entity_type` while preserving spec order;
6. resolve environment declarations in spec order;
7. instantiate one environment per module declaration and validate return type
   and identity;
8. compile route lookup from the ordered route list;
9. resolve the validated schedule to bound environment instances;
10. freeze and return `ExecutionPlan`.

A binding whose entity type has zero runtime entities is still compiled. Empty
populations are valid and component configuration errors must not be hidden merely
because no current entity would use the component.

Schema validation owns route uniqueness and reference validation. Compilation
checks those invariants defensively but does not invent recovery or defaults.

## 8. RuntimeContext

`RuntimeContext` is a frozen step-specific value object that implements
`Mapping[str, Any]` for compatibility with the current policy, protocol, and
environment method signatures.

Required data:

```text
run_id
experiment_hash
root_seed
month
component scope
```

The mapping exposes only immutable scalar or tuple values. Mutation methods are
not provided. Routed scheduler steps require `month` to be an exact integer of at
least 1. Initialization remains outside `Scheduler.step()` and is future runner
work.

The scheduler creates distinct scoped contexts:

```text
["policy", binding_id, "entity", entity_id]
["env", module_id]
```

Components request a deterministic random generator with:

```python
context.rng("consumption_choice")
```

The stream input is a canonical JSON encoding of the scope plus the exact stream
name. `SeedManager` then derives the seed using the root seed and month. Structured
encoding avoids collisions caused by string concatenation when IDs contain
separator characters.

Each call returns a new `random.Random` at the deterministic initial state for the
same scope, month, and stream. Components that need multiple draws keep the
returned generator locally. No mutable RNG is shared across entities, bindings,
modules, or worker threads.

## 9. Routed Scheduler

### 9.1 Construction

Spec-backed execution uses:

```python
Scheduler.from_plan(
    plan=execution_plan,
    manifest=run_manifest,
    event_store=event_store,
    decision_workers=1,
)
```

Construction validates:

- plan schema version is 2;
- manifest experiment hash equals plan experiment hash;
- manifest root seed is an exact integer declared by the plan;
- `decision_workers` is an exact positive integer;
- every bound policy explicitly sets `parallel_safe = True` when workers exceed
  one.

The future runner must use this entry point.

### 9.2 Policy execution

For each step the scheduler:

1. creates the base step context from the manifest and month;
2. visits entities in registry order;
3. selects only the policies bound to that entity's exact `entity_type`;
4. invokes policies in binding order with a distinct scoped context;
5. materializes each returned iterable before routing;
6. preserves each policy's proposal order.

Serial and parallel collection are sorted into the same entity and binding order
before routing.

### 9.3 Proposal validation

Before any environment call, every result is validated:

- it is an `ActionProposal` instance;
- `proposal_id`, `actor_id`, and `action_type` are exact nonempty strings;
- proposal month is an exact integer equal to the current step;
- proposal actor equals the entity for which the policy was invoked;
- proposal ID is unique within the step;
- action type exists in the compiled route table.

One invalid or unroutable proposal aborts the complete step before any environment
call or replay write.

### 9.4 Routing and schedule

Validated proposals have one destination module ID. The scheduler groups them by
destination while preserving global deterministic proposal order within each
module bucket.

Environment modules are invoked only in `env_schedule` order. Every scheduled
module is called exactly once, including modules whose proposal bucket is empty.
Each receives an environment-scoped context.

Route list order is retained in the plan for identity and audit but is not used to
determine clearing order.

### 9.5 Clearing result validation

All environment calls complete before replay persistence starts. Each result must
be a `ClearingResult`. Before writing, the scheduler validates:

- every event is an `Event` instance;
- event ID and event type are exact nonempty strings;
- event month is an exact integer equal to the current step;
- event ID is unique within the step;
- `snapshot_delta` is a dictionary;
- snapshot keys do not overlap across environment modules.

Overlapping snapshot keys are rejected instead of silently applying schedule-order
last-writer-wins behavior.

If policy execution, proposal validation, environment clearing, or result
validation fails, no event or snapshot is written. Once EventStore persistence
starts, a lower-level write failure can still leave previously appended events.
Atomic rollback of persistent step writes belongs to the later `StepTransaction`
and is not promised here.

### 9.6 Legacy scheduler

Prototype behavior remains available only through:

```python
Scheduler.from_legacy(
    entities=...,
    policies=...,
    protocols=...,
    env_modules=...,
    event_store=...,
    decision_workers=...,
)
```

This path preserves the current broadcast semantics, protocol pipeline, duplicate
entity ordering behavior, and existing tests. It does not accept an execution plan
and cannot be mixed with routed mode. It is a migration adapter, not a runner
entry point, and is scheduled for removal before the first stable release.

Routed mode does not accept `DecisionProtocol` instances because schema version 2
does not include protocol identity or configuration. Adding unhashed protocols to
a spec-backed run would make the manifest incomplete. A future schema version can
add explicit protocol declarations and placement.

## 10. Error Model

Schema errors continue to use `ExperimentSpecValidationError` with a `$`-rooted
field path and stable reason.

Assembly errors use `RuntimeAssemblyError(ValueError)` for:

- invalid or duplicate registrations;
- unknown policy or environment types;
- factory configuration `ValueError` or `TypeError`;
- wrong factory return type;
- shared singleton component results;
- unsupported spec version;
- inconsistent compiled references.

Factory configuration errors are wrapped with component kind and stable ID and
retain the original exception as `__cause__`. Unexpected factory exceptions are
not converted into configuration errors so programming defects remain visible.

Step errors use `RuntimeExecutionError(RuntimeError)` for invalid proposals,
unroutable action types, invalid clearing results, duplicate event IDs, and
snapshot ownership conflicts.

Messages identify the relevant registration, binding, module, entity, proposal,
or event by stable string ID. They do not interpolate arbitrary object reprs.

## 11. Package and File Boundary

Planned production changes:

```text
Modify  README.md
Modify  agenteconomy_v2/core/experiment_spec.py
Create  agenteconomy_v2/runtime/__init__.py
Create  agenteconomy_v2/runtime/context.py
Create  agenteconomy_v2/runtime/errors.py
Create  agenteconomy_v2/runtime/registries.py
Create  agenteconomy_v2/runtime/execution_plan.py
Modify  agenteconomy_v2/scheduler/__init__.py
Modify  agenteconomy_v2/scheduler/scheduler.py
```

Planned tests:

```text
Modify  tests/test_experiment_spec.py
Create  tests/test_runtime_context.py
Create  tests/test_runtime_registries.py
Create  tests/test_execution_plan.py
Modify  tests/test_scheduler.py
```

`errors.py` owns the two shared runtime exception types so registries, compilation,
and scheduling can use them without a circular import. `execution_plan.py`
initially owns bound value objects and the compiler. Bindings and routing should
be split into additional files only if the implementation becomes difficult to
understand in one focused module. Phase 1B does not add abstractions in
anticipation of hypothetical component categories.

## 12. Test Strategy

Implementation follows strict test-driven development. Each task records a failing
test before production changes, the minimal passing implementation, and relevant
regression results.

### 12.1 Schema tests

- pinned version 1 canonical JSON and hash remain unchanged;
- version 1 rejects a `routes` root field;
- version 2 requires an exact routes list;
- exact route object fields and strict identifiers;
- duplicate action type and unknown module rejection;
- empty routes and an unowned environment are valid;
- route object key order does not affect hash;
- route list reordering affects hash;
- pinned version 2 canonical JSON and hash.

### 12.2 Registry tests

- invalid, duplicate, and unknown IDs;
- non-callable factories;
- defensive copying and read-only lookup;
- entity uniqueness and deterministic ordering;
- entity state remains intentionally mutable;
- subclass return types are accepted;
- wrong and shared factory return objects are rejected;
- frozen config cannot be mutated by a factory without an explicit copy.

### 12.3 Compilation tests

- version 1 is rejected before any factory is invoked;
- policy binding order is preserved within entity type;
- policies do not run for other entity types;
- one distinct instance per binding and module;
- route lookup and route audit order are both preserved;
- schedule resolves the correct module instances in exact order;
- binding for an entity type with zero entities still compiles;
- all exposed topology collections are read-only.

### 12.4 RuntimeContext tests

- mapping keys and values are stable and read-only;
- invalid month and stream identifiers are rejected;
- identical scope/month/stream yields identical random sequences;
- different binding, entity, module, month, or stream changes the sequence;
- separator-like IDs cannot cause scope collisions;
- contexts and RNG instances are not shared across worker calls.

### 12.5 Routed scheduler tests

- policy selection by exact entity type;
- binding and proposal order preservation;
- proposal actor, month, ID, type, and route validation;
- one proposal reaches exactly one environment;
- environment bucket and schedule order;
- scheduled environment with no proposals is still called;
- policy or environment exception produces no replay writes;
- invalid clearing result produces no replay writes;
- duplicate event ID and snapshot key conflict rejection;
- manifest hash and seed mismatch rejection;
- serial and parallel replay bytes are identical;
- unsafe parallel policy rejection.

### 12.6 Legacy and full regression tests

- existing scheduler behavior moves to `from_legacy()` without semantic drift;
- all V2 tests pass independently on Python 3.10 and 3.12;
- the frozen V1 verifier reports artifacts `325/325/325`, sources `6/6/6`, and
  `complete_ok`;
- V1 core tests remain `11/11` and `27/27`;
- V1 tracked git status remains empty;
- no test-generated checkpoint output remains after verification.

## 13. Acceptance Criteria

Phase 1B is complete only when:

1. schema version 1 compatibility and pinned hash are preserved;
2. schema version 2 routes are strict, ordered, canonical, and hash-bound;
3. schema version 1 cannot produce a routed execution plan;
4. every component ID is resolved and validated before scheduler construction;
5. routed policy execution applies only matching bindings;
6. every proposal has exactly one environment owner;
7. environment modules run only in schedule order;
8. invalid proposals and clearing results fail closed before replay writes;
9. runtime context and random streams are deterministic and isolated;
10. serial and parallel routed runs produce identical replay bytes;
11. legacy broadcast behavior is explicitly isolated and unused by routed mode;
12. both independent specification review and code-quality review report no
    Critical or Important findings;
13. the full Python and V1 verification matrix passes.

## 14. Explicit Non-Goals

Phase 1B does not implement:

- Phase 1C runner, population builder registry, run directory lifecycle, manifest
  writing, or month-loop orchestration;
- schema-configured decision protocols;
- group selectors, conditional routes, fan-out, fallback, wildcard matching, or
  route priority;
- typed economic proposal/event subclasses beyond the existing kernel types;
- ledger, accounts, double entry, cash transfer, or persistent step transaction;
- labor, goods, credit, fiscal, or input-output market mechanics;
- component discovery, arbitrary import paths, global registries, plugin scanning,
  or dependency injection frameworks;
- YAML or natural-language compilation;
- trainable orchestration, LLM, RL, Ray, Parquet, or database replay;
- new third-party dependencies;
- V1 source or tracked-output modification;
- git commit or push.

## 15. Phase 1C Handoff

The later runner consumes only public Phase 1B contracts:

```text
ExperimentSpec v2
  -> population builder creates entities
  -> ExecutionPlanCompiler compiles registries, bindings, routes, and schedule
  -> RunManifest.for_experiment selects a declared seed
  -> Scheduler.from_plan constructs routed execution
  -> runner writes manifest and advances timeline phases
```

The runner must complete builder and plan validation before creating persistent run
output. That lifecycle rule is documented here for compatibility but implemented
only in the Phase 1C design and plan.
