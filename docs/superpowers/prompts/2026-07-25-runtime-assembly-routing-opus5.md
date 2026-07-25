# Opus 5 Implementation Prompt: AgentEconomyV2 Phase 1B

You are implementing AgentEconomyV2 Phase 1B in this existing workspace:

```text
/home/dataset-assist-0/xiaxu/code/AgentEconomyV2
```

The design has already been approved. Do not redesign the architecture and do not expand scope.

Read these two documents completely before editing any file:

1. `docs/superpowers/specs/2026-07-25-runtime-assembly-routing-design.md`
2. `docs/superpowers/plans/2026-07-25-runtime-assembly-routing.md`

Then execute the implementation plan task-by-task using strict RED-GREEN-REFACTOR TDD. Use `superpowers:executing-plans` or `superpowers:subagent-driven-development` if available. Keep the checklist in the plan current as work progresses.

Hard constraints:

- Do not commit or push.
- Do not modify the AgentEconomy V1 source repository or tracked output.
- Preserve unrelated dirty and untracked files, including `package-lock.json`.
- Do not use destructive git commands.
- Use `apply_patch` for manual source and test edits.
- Keep Python 3.10 compatibility; verify independently on Python 3.10 and 3.12.
- Use only the Python standard library; add no dependency.
- Preserve the exact schema v1 canonical JSON and pinned hash.
- Implement only Phase 1B. Do not add the Phase 1C runner, trainable orchestration, markets, protocols in schema, plugin discovery, YAML, database replay, or other listed non-goals.
- Preserve existing scheduler semantics only through `Scheduler.from_legacy()`; routed execution must use `Scheduler.from_plan()` and must not accept unhashed protocols.
- Do not stop after writing code. Complete all focused tests, full tests, real V1 baseline verification, V1 regression tests, repository hygiene checks, and independent review.

Implementation requirements that must not be weakened:

- Schema v2 has an ordered `routes` list of exact `{action_type, module_id}` objects.
- Route order affects canonical identity; environment execution order comes only from `schedule`.
- Schema v1 remains readable/hashable but cannot compile to routed execution.
- Registries are explicit, copied, immutable in topology, and reject invalid/duplicate registrations.
- Factories receive frozen config, return correct subclasses, and create distinct instances per binding/module.
- `ExecutionPlan` contains only pre-resolved, immutable topology.
- `RuntimeContext` is a frozen read-only mapping with deterministic structured-scope RNG streams.
- Routed policy selection is by exact entity type and binding order.
- Every proposal has exactly one compiled environment owner.
- Every scheduled environment runs once, including empty proposal buckets.
- All proposal, event, clearing-result, and snapshot ownership validation completes before replay writes.
- Serial and parallel routed executions produce byte-identical replay output.
- Any policy/environment implementation exception propagates; contract violations use the specified runtime errors.

After implementation and the full verification matrix pass, invoke an independent Codex review using exactly GPT-5.4, high reasoning, and a 1,000,000-token context window:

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

Read `/tmp/agenteconomy-v2-phase1b-review.txt`. For every valid Critical or Important finding, first add the narrowest failing regression test, then fix it, rerun focused tests on Python 3.10 and 3.12, rerun the full verification matrix, and invoke the same Codex review again. Continue until Codex explicitly reports no Critical or Important findings. Do not silently switch model, reasoning effort, or context size if that command fails; report the exact failure.

Your final response must include:

- concise summary of implemented contracts;
- exact changed file list;
- Python 3.10 and 3.12 full test counts;
- V1 baseline counts and status;
- V1 regression counts and final clean tracked status;
- Codex review command outcome and remaining Minor findings;
- explicit confirmation that no commit or push occurred;
- any blocker or unavailable-model error verbatim enough to diagnose.
