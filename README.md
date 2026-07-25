# AgentEconomyV2

AgentEconomyV2 is a modular social-economic simulation kernel.

The bottom layer is built around five guarantees:

1. Policies and decision protocols produce typed proposals.
2. Environment modules own validation, clearing, and state commits.
3. Replay storage records append-only events plus atomic snapshots.
4. On POSIX systems, file writes are process-safe through `fcntl.flock` lock files and atomic replace.
5. Randomness is derived from named deterministic streams.

Runtime requirements: Python 3.12+ on a POSIX platform with `fcntl` support.

Run tests:

```bash
python -m unittest discover -s tests -v
```

## Architecture Boundary

Economic entities store state. Policy methods and multi-agent decision protocols produce proposals. Environment modules validate and clear proposals. The replay layer records every committed event and snapshot.

This boundary is what allows future labor-market debate, bargaining, auction, or LLM/RL methods to be swapped in without rewriting market clearing or accounting code.

## Experiment Specifications

Phase 1A defines a strict, versioned `ExperimentSpec` as the execution envelope
for future kernel assembly. The schema makes seeds, timeline phases, population
builder, policy bindings, environment modules, schedule, and metrics explicit.
Open component configuration is limited to finite JSON with at most 128
container levels and is defensively frozen.

Current integration validates, freezes, and hashes the specification and binds
it to a `RunManifest`; runner, registry, and scheduler consumption remain later
Phase 1 work.

`ExperimentSpec.content_hash()` is the canonical experiment identity used by
`RunManifest.for_experiment()`. Object key order does not affect the hash;
ordered bindings, modules, schedule steps, and metrics do.

See the [execution-envelope design](docs/superpowers/specs/2026-07-25-experiment-spec-execution-envelope-design.md)
for the schema and Phase 1 boundaries.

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

## Measurement and Accounting Invariants

Schema version 3 opens the entity roster and lets the kernel measure the
economy it runs. `population.counts` declares a count per entity type, so a
bank, government, or central bank needs no schema change, and a run at any
population size is expressed by editing integers.

Metrics and invariants are registered components resolved before a step, so
execution performs no lookup. A metric receives the previous month's committed
values explicitly rather than accumulating state, and policies read last
month's metrics through `RuntimeContext`, never the month in progress — that is
what keeps serial and parallel execution byte-identical.

Invariants return a signed residual and the runtime owns the comparison, using
a tolerance relative to a declared metric. Absolute tolerances are themselves
scale-dependent: aggregates grow with population, so a fixed epsilon becomes
proportionally tighter until float noise alone trips it. The enabled invariant
list lives in the spec and enters the experiment hash, so a check cannot be
disabled while still claiming to be the same experiment. A violation aborts the
month before any replay write.

See the [metrics and invariants design](docs/superpowers/specs/2026-07-26-metrics-invariants-population-design.md).

## V1 Regression Baseline

[`v1_regression_baseline/manifest.json`](v1_regression_baseline/manifest.json)
freezes five historical AgentEconomy V1 runs solely for artifact-integrity and
post-hoc-analysis comparison. It does not claim that those runs are
reproducible, and it does not require V2 to preserve every V1 mechanism.

See the [V1 regression baseline documentation](v1_regression_baseline/README.md)
for artifact-only and complete verification commands. Verification is
read-only and does not modify the V1 repository or its output.
