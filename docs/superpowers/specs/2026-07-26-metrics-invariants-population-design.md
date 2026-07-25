# Schema v3: generic population, aggregate channel, metrics, fail-closed invariants

Status: draft for review
Date: 2026-07-26
Depends on: 2026-07-25-runtime-assembly-routing-design.md (Phase 1B, shipped)

## Problem

Four gaps block the first real market from being built, and all four trace to
the same root: the kernel can compile and route a spec, but it cannot *measure*
the economy it runs, so nothing constrains whether that economy is coherent.

1. `PopulationSpec` hard-codes `households` and `firms`. A bank, government,
   central bank, or retailer cannot be declared at all, so the entity roster is
   closed to exactly the two types V1 happened to have.
2. Nothing reachable from a `Policy` or `EnvModule` carries an aggregate. A
   macro rule cannot read last month's inflation, and a module that wants a
   per-capita quantity cannot learn the population it should divide by. The
   only two available workarounds are the two V1 defects: hard-code the
   denominator in config, or count the proposals that happen to arrive.
3. `spec.metrics` is validated and then never consumed. No aggregate is
   computed anywhere in V2.
4. No accounting identity is checked. V1's own invariant module
   (`accounting_invariants.py`, 1080 lines) checks ledger balance, negative
   cash, negative inventory, and duplicate purchases — none of which is an
   income-expenditure closure. That is why V1's government demand truncation
   went undetected for so long: it broke `C + G + I == sales revenue` and
   nothing was watching.

Schema v3 closes all four in one version bump, so the canonical hash is
re-pinned once rather than three times.

## Non-goals

- Macro-policy control steps and multi-month cadence. Deferred: a control
  module can publish a policy rate, but no channel exists for another module
  to *consume* it, so the feature would be a well-typed dead end whose field
  shape would likely change once the channel exists. Deferring avoids pinning
  a v3 hash we would then have to break.
- The steady-state population builder (Leontief initialization). That is Phase
  1C. This design provides its acceptance test: solve the steady state, and the
  closure identities must hold to floating-point precision on month 1.
- Any market module. No goods, labor, or credit mechanics here.
- Runner and month loop. The scheduler still executes one step at a time.

## Decisions

### D1 — `population.counts` replaces the fixed household/firm pair

v3 `population` is `{builder, counts}` where `counts` maps an entity-type
identifier to an exact nonnegative integer. The kernel never names an entity
type; `household` and `firm` become ordinary keys with no privileged status.

```json
"population": {
  "builder": {"component_id": "synthetic_us_v1", "config": {"region": "US"}},
  "counts": {"household": 1000, "firm": 12, "bank": 1, "government": 1}
}
```

`counts` key order is not semantic: `_canonical_dump` sorts keys at every
depth, and `_from_dict` iterates `sorted(...)` so the in-memory mapping is
canonically ordered too — the same treatment `groups` already receives.

Counts enter `ExecutionPlan.declared_entity_counts` as
`MappingProxyType(dict(...))`, an explicit copy. This matters: the spec's own
mapping is already a `MappingProxyType`, and `ExecutionPlan.__post_init__` only
freezes values that are *not* already one, so aliasing the spec's object would
leave plan topology mutable while `experiment_hash` stayed fixed — a plan whose
declared scale silently disagrees with the hash naming it.

The compiler reconciles declared counts against the supplied `EntityRegistry`
and fails closed on any mismatch, including a declared type with zero supplied
entities. Reconciliation compares the full key union in sorted order so a
declared-but-absent type and a supplied-but-undeclared type are both errors.

### D2 — `TimelineSpec` drops `preheat_months`

v3 timeline is `{initialization, recorded_months, analysis_burnin_months,
measurement_months}` with the existing constraint `measurement == recorded -
burnin`.

Preheat is removed rather than renamed. V1's preheat was two different things
under one name: a demand-discovery pass that calibrated initial firm balance
sheets (genuinely initialization, and it belongs to the builder), and a run of
warm-up months whose mechanics were byte-for-byte the same as normal months
except that the output was discarded. The second is strictly worse than
`analysis_burnin_months`, which keeps the data. Removing it also removes a
month-numbering map (`_econ_month(month, preheat)`), so months are simply
`1..N` with no phase ambiguity, and — the reason that decides it — it removes
the natural hiding place for "invariants have not converged yet, skip the
check." The months that most need checking are the earliest ones.

### D3 — `RuntimeContext` gains two read-only aggregate fields

`MAPPING_KEYS` extends to include `entity_counts` and `last_metrics`. Both are
`MappingProxyType` over immutable values; `last_metrics` is empty on month 1.

This is the channel that makes per-capita quantities expressible. Adding
context fields is replay-safe because `RuntimeContext.rng` derives its stream
from `scope + stream` only, never from the mapping payload — verified against
`context.py`. The rejected alternative was injecting counts into each
component's `config` at compile time, which is *not* safe: the factory input
would then differ from the hashed spec, so two runs with equal hashes could
construct different components.

`last_metrics` is the previous month's committed metrics, never the current
month's partial state. A policy therefore cannot observe within-month ordering,
which is what keeps serial and parallel decision execution byte-identical.

### D4 — Metrics are registered components, not kernel computation

A metric is `metric_id -> MetricFactory`, resolved through a `MetricRegistry`
exactly like policies and env modules. `spec.metrics` becomes the ordered list
of metric IDs to compute, and its order is semantic and hash-affecting, as with
every other root array.

Registered rather than built in, because the aggregate set is domain content
that must vary per experiment, and because a kernel-fixed list would force a
schema bump for every new indicator. The cost is that metric IDs must be
registered before compilation, which is the same discipline policies already
have.

`MetricsCollector.collect(month, snapshot, previous_metrics, context)` returns
a `MetricsResult` of an immutable `Mapping[str, float]`. History dependence
(inflation needs a prior price level) is served by `previous_metrics`, passed
explicitly as an immutable mapping rather than held as collector state — a
stateful collector would make replay depend on collector construction order.

Metrics are computed after all clearing results are validated and merged, from
the committed snapshot, and before any replay write.

### D5 — Invariants are fail-closed, declared, and relative-tolerance

New root field `invariants`: an ordered array of
`{invariant_id, tolerance, scale_reference}`.

```json
"invariants": [
  {"invariant_id": "expenditure_closure", "tolerance": 1e-9,
   "scale_reference": "nominal_gdp"},
  {"invariant_id": "intermediate_input_closure", "tolerance": 1e-9,
   "scale_reference": "gross_output"}
]
```

Enabled invariants are part of the experiment identity, so they enter the
content hash. There is no global disable switch. A partially built economy
enables only the identities its implemented markets can satisfy, which is a
per-identity choice recorded in the spec rather than a flag that turns
checking off wholesale — nobody can quietly disable a check and still claim to
be running the same experiment.

Tolerance is **relative**, evaluated as
`|residual| <= tolerance * max(|scale_ref_value|, floor)`. Absolute tolerance
is itself a scale-invariance defect: aggregates grow with population, so a
fixed epsilon becomes proportionally tighter as N rises and float accumulation
noise alone trips it. `scale_reference` names a metric ID computed this month,
so an invariant may only reference a metric that `spec.metrics` actually
computes — checked at compile time, not at runtime. The `floor` prevents a
near-zero denominator in the first months from producing a meaningless ratio.

The identity list includes intermediate-input closure specifically. Real BEA
coefficients give a median Leontief output multiplier of 1.77, so 44% of gross
output is firm-to-firm; V1 sized firms from final demand only and left upstream
firms on an absolute constant. An identity comparing intermediate purchases
against firm-to-firm revenue catches that class of failure directly.

Violations raise `InvariantViolationError` (a `RuntimeExecutionError` subclass)
before any event or snapshot is written, so a violating month leaves no
partial output.

### D6 — Ordering inside a routed step

```
collect proposals -> validate all proposals
  -> clear every scheduled module
  -> validate every clearing result, merge snapshot
  -> compute metrics from committed snapshot
  -> check every declared invariant
  -> [first write] append events, write snapshot, write metrics
```

The invariant check is the last gate before persistence, and metrics precede it
because tolerances are expressed relative to a metric computed this month.

### D7 — Python 3.12 only

`requires-python` becomes `>=3.12` and verification runs on 3.12 alone.
Declaring 3.10 support while testing only 3.12 is a promise we do not keep.

## Scale-invariance regression test

The same spec runs at `N in {100, 1000, 3000}` and the suite asserts that
per-capita aggregates and closure residual ratios agree within tolerance across
all three. This is the test that catches an absolute constant mechanically,
rather than relying on an author to notice. Schema-level enforcement of
structured money declarations (`{"kind": "per_capita_money", "value": ...}`)
is deliberately not attempted yet: the builder does not exist, so its config
shape would be guesswork, and the regression test catches the same defect class
without requiring authors to annotate correctly.

## Compatibility

v1 and v2 documents parse unchanged and their pinned canonical JSON and content
hashes stay byte-identical: `047fbcd3...` (v1) and `88c147b8...` (v2). v3 gets
its own pinned fixture and hash. Root field sets stay per-version, and the
existing rejection path for unsupported versions is untouched — no lookup table
replaces the version dispatch, because a table miss would raise a bare
`KeyError` out of `from_dict`, breaking the contract that every validation
failure is a `$`-rooted `ExperimentSpecValidationError`.

`tests/test_experiment_spec.py::test_schema_version_is_an_exact_supported_integer`
currently asserts that version `3` is rejected. It moves to `4`.

## Risks

- Metric IDs and invariant IDs must be registered before compilation, so a
  spec is only loadable in a process that registered them. Same constraint as
  policies; the compiler reports the unknown ID with its `$`-rooted path.
- `last_metrics` gives policies a one-month-lagged view only. A rule wanting
  same-month feedback cannot express it, which is a real modeling restriction
  and an intentional one: same-month feedback would make decision order
  observable and break parallel/serial equality.
- The closure identities assume every flow is represented as an event with a
  named counterparty. Until the transactions-flow matrix from the design
  charter is settled, the enabled identity list will be short.
