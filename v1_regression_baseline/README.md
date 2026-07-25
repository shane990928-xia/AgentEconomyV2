# Frozen V1 Regression Baseline

This baseline establishes artifact integrity plus frozen post-hoc analysis only
for five historical AgentEconomy V1 runs. The run directories do not embed the
runtime commit or runtime configuration, so both remain explicitly unknown and
run-level reproducibility is not claimed.

The verifier lives in `tools/` rather than in the `agenteconomy_v2` package: it
is development tooling for comparing against V1, not part of the simulation
kernel, so it is not shipped with the package.

V1 remains usable in its own repository. This evidence boundary does not imply
that V2 must migrate every V1 mechanism; V2 may selectively retain, replace, or
drop mechanisms according to its own architecture and scientific goals.

The read-only verifier supports artifact-only verification:

```bash
python -m tools.baselines verify \
  --manifest v1_regression_baseline/manifest.json \
  --artifact-root /path/to/v1/output
```

Complete artifact and analysis-source verification adds the V1 source root:

```bash
python -m tools.baselines verify \
  --manifest v1_regression_baseline/manifest.json \
  --artifact-root /path/to/v1/output \
  --source-root /path/to/v1
```

Verification is read-only. The private manifest builder is not a refresh tool:
it uses create-only atomic publication and refuses to overwrite an existing
manifest.
