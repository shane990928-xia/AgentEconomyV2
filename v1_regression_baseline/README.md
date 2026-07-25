# Frozen V1 Regression Baseline

This package establishes artifact integrity plus frozen post-hoc analysis only
for five historical AgentEconomy V1 runs. The run directories do not embed the
runtime commit or runtime configuration, so both remain explicitly unknown and
run-level reproducibility is not claimed.

V1 remains usable in its own repository. This evidence boundary does not imply
that V2 must migrate every V1 mechanism; V2 may selectively retain, replace, or
drop mechanisms according to its own architecture and scientific goals.

The read-only verifier supports artifact-only verification:

```bash
python -m agenteconomy_v2.baselines verify \
  --manifest v1_regression_baseline/manifest.json \
  --artifact-root /path/to/v1/output
```

Complete artifact and analysis-source verification adds the V1 source root:

```bash
python -m agenteconomy_v2.baselines verify \
  --manifest v1_regression_baseline/manifest.json \
  --artifact-root /path/to/v1/output \
  --source-root /path/to/v1
```

Verification is read-only. The private manifest builder is not a refresh tool:
it uses create-only atomic publication and refuses to overwrite an existing
manifest.
