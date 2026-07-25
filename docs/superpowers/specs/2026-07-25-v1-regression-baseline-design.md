# AgentEconomy V1 Regression Baseline Design

**Status:** Draft for user review

**Date:** 2026-07-25

**Phase:** Phase 0 - freeze the V1 baseline

## 1. Objective

Create a versioned, machine-readable evidence package for five historical V1
calibration runs. The package must let a reviewer verify that the historical
artifacts have not changed and identify the exact post-hoc analysis code and
formula conventions behind the frozen results.

The baseline makes only this claim:

```text
artifact_integrity_and_frozen_analysis_only
```

It does not claim that V1 can reproduce the runs from source. The run outputs do
not contain a runtime commit, a configuration snapshot, or an embedded seed.
Those values remain explicitly unknown.

Freezing V1 also does not designate every V1 mechanism for migration. Phase 0 is
an evidence and comparison boundary. Later phases may retain, replace, or drop
V1 mechanisms according to the V2 architecture and scientific goals. V1 remains
usable in its own repository; V2 does not preserve V1 coupling merely for
behavioral parity.

## 2. Chosen Approach

Use one authoritative JSON file plus a standard-library read-only verifier:

```text
v1_regression_baseline/
  README.md
  manifest.json

agenteconomy_v2/baselines/
  __init__.py
  __main__.py
  v1_manifest.py
  v1_verify.py

tests/
  test_v1_manifest.py
  test_v1_verify.py
```

`manifest.json` contains the complete artifact inventory, provenance, metric
definitions, per-run results, and aggregate results. `README.md` explains usage
but is not an authoritative evidence record.

This design rejects two alternatives:

1. A multi-file hash chain would make partial updates and missing companion
   files another failure mode without improving the historical provenance.
2. Copying roughly 75 MB of raw output into Git or Git LFS would duplicate the
   existing artifact store but still could not recover the missing runtime
   commit or runtime configuration.

## 3. Frozen Historical Scope

The artifact root is the V1 `output/` directory. Every stored artifact path is a
relative POSIX path below that root.

| Seed label | Run ID | Artifact prefix | Files | Bytes |
|---:|---|---|---:|---:|
| 12345 | `20260627_171326` | `calibgrid_12345_ls035/run_20260627_171326` | 65 | 14,735,838 |
| 2026 | `20260627_172358` | `calibgrid_2026_ls035/run_20260627_172358` | 65 | 14,651,500 |
| 7777 | `20260627_173738` | `calibgrid_7777_ls035/run_20260627_173738` | 65 | 14,747,847 |
| 31337 | `20260627_174934` | `calibgrid_31337_ls035/run_20260627_174934` | 65 | 14,742,921 |
| 90210 | `20260627_180036` | `calibgrid_90210_ls035/run_20260627_180036` | 65 | 14,770,680 |

The total is exactly 325 files and 73,648,786 bytes. Each run contains these
exact basenames and no other declared artifacts:

```text
month_0001.json through month_0060.json
preheat_0000.json through preheat_0003.json
stage_events.jsonl
```

The seed is a historical directory label, not embedded run metadata. Each run
therefore records `seed_source: "historical_directory_label"`.

## 4. Manifest Schema

### 4.1 Strict schema conventions

The top-level `V1BaselineManifest` object has exactly these keys:

```text
schema_version
baseline_id
claim_scope
run_level_reproducibility
artifact_root_layout
runtime_provenance
analysis_provenance
metric_definitions
runs
aggregates
limitations
```

All objects described in this document are closed: every listed field is
required and every unlisted field is rejected. JSON object key order is not
significant. List order is significant where this document gives a canonical
order.

The following type rules apply recursively:

- `integer` excludes JSON booleans;
- every numeric result must be finite; only fields explicitly typed as
  `finite number | null` accept null;
- SHA-256 values are exactly 64 lowercase hexadecimal characters;
- Git commits are exactly 40 lowercase hexadecimal characters;
- a relative POSIX path is non-empty, uses `/`, has no leading `/`, backslash,
  empty component, `.`, or `..` component;
- comparisons of derived finite numbers use `math.isclose` with
  `rel_tol=1e-12` and `abs_tol=1e-12`; integer, boolean, string, path, hash, and
  count comparisons are exact.

The following values are literals for schema version 1:

```json
{
  "schema_version": 1,
  "baseline_id": "v1-calibgrid-ls035-20260627",
  "claim_scope": "artifact_integrity_and_frozen_analysis_only",
  "run_level_reproducibility": false,
  "artifact_root_layout": "v1_output_directory"
}
```

Unknown schema versions are rejected. They are never downgraded, ignored, or
treated as warnings.

### 4.2 Runtime provenance

`runtime_provenance` has exactly `runtime_commit` and `runtime_config`. Each is
the following tagged union:

```text
KnownProvenance
  status: "known"
  value: non-empty string
  reason: null

UnknownProvenance
  status: "unknown"
  value: null
  reason: non-empty string
```

Both frozen fields use `UnknownProvenance`. Their reasons state that the run
directories created on 2026-06-27 contain no embedded commit or configuration
metadata. A later analysis commit must never be substituted for the missing
runtime commit.

### 4.3 Analysis provenance

`analysis_provenance` has this exact shape:

```text
AnalysisProvenance
  commit: 40-character lowercase Git commit
  code_dirty: boolean
  source_root_layout: "v1_repository_root"
  sources: list[AnalysisSourceRecord]

AnalysisSourceRecord
  id: AnalysisSourceId
  role: "post_hoc_analysis" | "formula_reference_only"
  path: relative POSIX path
  size_bytes: non-negative integer
  sha256: 64-character lowercase SHA-256
```

`AnalysisSourceId` is the closed set below. `sources` contains each ID exactly
once and is sorted by ID using Python Unicode code-point order.

```text
accounting_invariants
calibration
cash_conservation
gdp_accounting
llm_comparison
regularities
```

The frozen values are:

```text
commit: e8f727bd93eeaf8eb0b3436b7f0bc70134a79086
code_dirty: false
source_root_layout: v1_repository_root
```

| ID | Role | Path | Bytes | SHA-256 |
|---|---|---|---:|---|
| `accounting_invariants` | `formula_reference_only` | `agenteconomy/utils/accounting_invariants.py` | 37,394 | `879bbc788988d2b7518ccaa3da004e7ca0380202972036c78500d851940a953f` |
| `calibration` | `post_hoc_analysis` | `tools/calibration_table.py` | 9,760 | `05a89d04b0fc18722e7cc9772a21ea0130c084070078d594a41e341be712c227` |
| `cash_conservation` | `formula_reference_only` | `agenteconomy/simulation/simulator.py` | 298,839 | `7d2e349782848ff63993e153d1c7053404eb0bd19f8a94556aee0346ad4197fc` |
| `gdp_accounting` | `formula_reference_only` | `agenteconomy/center/Ecocenter.py` | 171,774 | `88ae1842e95b2ff5aa853a1797ee20e6b960a953525c17471945567c20570d8a` |
| `llm_comparison` | `post_hoc_analysis` | `tools/plot_llm_results.py` | 7,874 | `95b68718e1a9afcbbb2ab81f5732bfd9aea9ca13e216858d5bd73084cb5ce453` |
| `regularities` | `post_hoc_analysis` | `tools/plot_negative_regularities.py` | 4,816 | `7701946b198c657ec7d0e2463d93682e30bda259100f9ff1bcaac628cf47e897` |

`post_hoc_analysis` hashes identify analysis code used after the runs.
`formula_reference_only` hashes identify the later checked-in formulas used to
interpret fields already embedded in the artifacts and let source verification
detect later drift in those references. Neither role identifies or proves the
runtime code that produced the historical runs.

### 4.4 Run and artifact records

Each `RunRecord` has exactly this shape:

```text
RunRecord
  seed: integer
  seed_source: "historical_directory_label"
  run_id: string
  artifact_prefix: relative POSIX path
  formal_records: 60
  preheat_records: 4
  stage_event_logs: 1
  artifacts: list[ArtifactRecord]
  results: RunResults

ArtifactRecord
  path: relative POSIX path
  kind: "monthly_snapshot" | "preheat_snapshot" | "stage_event_log"
  size_bytes: non-negative integer
  sha256: 64-character lowercase SHA-256
```

The five runs appear in ascending `run_id` order, which is the order shown in
Section 3. Run IDs, seed labels, and artifact prefixes are globally unique.

For every run, all of these cross-field invariants are mandatory:

1. `len(artifacts) == formal_records + preheat_records + stage_event_logs == 65`.
2. Every artifact path is exactly `artifact_prefix + "/" + basename`; no
   artifact may be nested elsewhere under or outside the prefix.
3. The basenames are exactly `month_0001.json` through `month_0060.json`,
   `preheat_0000.json` through `preheat_0003.json`, and `stage_events.jsonl`.
4. Each `month_*` record has kind `monthly_snapshot`, each `preheat_*` record
   has kind `preheat_snapshot`, and `stage_events.jsonl` has kind
   `stage_event_log`. The resulting kind counts are exactly 60, 4, and 1.
5. Artifact paths are globally unique and each run's artifact list is sorted by
   full POSIX path using Python Unicode code-point order. Because every path is
   ASCII, this is also bytewise ASCII order.
6. The sum of artifact sizes equals that run's byte count in Section 3. Across
   runs, the count and size are exactly 325 and 73,648,786.

Extra files below a supplied artifact root are outside the declared evidence
set and do not alter these manifest invariants.

### 4.5 Per-run result shape

`RunResults` has exactly three keys:

```text
RunResults
  calibration_moments: CalibrationMomentMap
  regularities: RegularityRunResults
  accounting: AccountingRunResult
```

`CalibrationMomentMap` is an object with exactly the 12 metric IDs in Section
5.2. Every value is a finite number or null. No alias or arbitrary metric key is
accepted.

`RegularityRunResults` has exactly `okun` and `phillips`; each value is:

```text
RegularityRunResult
  lag: integer in [0, 3]
  r: finite number in [-1, 1]
  paired_observations: positive integer
```

`AccountingRunResult` has exactly these fields:

```text
formal_records_checked: 60
invariant_ok_records: integer in [0, 60]
error_count: non-negative integer
warning_count: non-negative integer
cash_conservation_ok_records: integer in [0, 60]
max_abs_exp_vs_prod: finite non-negative number
max_abs_exp_vs_income: finite non-negative number
max_abs_prod_vs_income: finite non-negative number
max_abs_department_flow_residual: finite non-negative number
max_abs_cash_drift: finite non-negative number
max_relative_cash_drift: finite non-negative number
```

### 4.6 Aggregate shape

The top-level `aggregates` object has exactly `artifacts`, `calibration`,
`regularities`, and `accounting`.

```text
ArtifactAggregate
  run_count: 5
  artifact_count: 325
  size_bytes: 73648786

CalibrationAggregate
  metrics: mapping of exactly 12 IDs to CalibrationMetricAggregate
  scored_within_target: non-negative integer
  scored_total: non-negative integer
  mean_abs_z: finite non-negative number | null
  display_mean_abs_z: string matching the frozen two-decimal display

CalibrationMetricAggregate
  valid_runs: integer in [0, 5]
  mean: finite number | null
  population_stddev: finite non-negative number | null
  abs_z: finite non-negative number | null
  within_target: boolean | null

RegularityAggregateSet
  okun: RegularityAggregate
  phillips: RegularityAggregate

RegularityAggregate
  valid_runs: integer in [0, 5]
  negative_runs: integer in [0, valid_runs]
  mean_run_r: finite number in [-1, 1]
  population_stddev_run_r: finite non-negative number
  pooled_point_r: finite number in [-1, 1]
  pooled_observations: positive integer

AccountingAggregate
  formal_records_checked: 300
  invariant_ok_records: integer in [0, 300]
  error_count: non-negative integer
  warning_count: non-negative integer
  cash_conservation_ok_records: integer in [0, 300]
  max_abs_exp_vs_prod: finite non-negative number
  max_abs_exp_vs_income: finite non-negative number
  max_abs_prod_vs_income: finite non-negative number
  max_abs_department_flow_residual: finite non-negative number
  max_abs_cash_drift: finite non-negative number
  max_relative_cash_drift: finite non-negative number
```

Artifact aggregates are derived by summing run inventories. Calibration and
accounting aggregate derivation is defined in Section 5. Regularity
`pooled_point_r` is not derivable from per-run summaries and is therefore a
frozen analysis output pinned by the repository regression test.

### 4.7 Limitations shape

`limitations` is a closed object with these exact fields and literal values:

```json
{
  "runtime_commit": "unknown",
  "runtime_config": "unknown",
  "seed_semantics": "historical_directory_label_only",
  "run_reproducibility": "not_claimed",
  "raw_artifacts_in_repository": false,
  "artifact_verification_requires_external_root": true,
  "analysis_verification_requires_external_root": true,
  "pooled_regularities_recomputable_from_manifest": false,
  "filesystem_race_detection": "metadata_based_not_adversarial",
  "v2_accounting_closure": "not_claimed",
  "v1_mechanism_migration": "selective_not_implied_by_baseline"
}
```

## 5. Metric Definitions and Frozen Results

`metric_definitions` has exactly `numeric_comparison`, `calibration`,
`regularities`, and `accounting`.

```text
numeric_comparison
  rel_tol: 1e-12
  abs_tol: 1e-12
```

No V1 NumPy analysis implementation is copied into the V2 runtime. The formula
metadata below documents the frozen convention; the standard-library verifier
validates manifest-internal derivations and source hashes, not raw economic
snapshots.

### 5.1 Calibration definition shape and null policy

`metric_definitions.calibration` has exactly this shape:

```text
formula_version: "v1-calibration-table-2026-07-13"
drop_first_records: 12
measurement_window:
  first_month: 13
  last_month: 60
  source_snapshots: 48
cross_run_mean: "statistics_mean"
cross_run_dispersion: "statistics_pstdev"
score_formula: "abs_mean_minus_target_over_tolerance"
within_target_threshold: 1.5
result_nonfinite: "json_null"
cross_run_nulls: "exclude"
zero_valid_runs: "all_derived_values_null"
one_valid_run_stddev: 0.0
scored_denominator: "scored_metrics_with_non_null_abs_z"
mean_abs_z_formula: "statistics_mean_of_scored_non_null_abs_z"
metrics: list[CalibrationMetricDefinition]
```

Every `CalibrationMetricDefinition` has exactly these fields:

```text
id: one of the 12 IDs below
source_paths: non-empty list of relative JSON paths
source_path_policy: "all" | "primary_then_fallback"
unit: declared unit literal
transform: declared transform literal
window: "measurement_months_13_60" | "final_measurement_month_60"
source_snapshots: positive integer
derived_observations: non-negative integer | null
estimation_observations: non-negative integer
expected_entities: positive integer | null
target: finite number
tolerance: finite positive number
scored: boolean
note: non-empty string
```

The records appear in the following order. Counts are the actual frozen-run
counts, not a generic upper bound. `-` serializes as JSON null.

`source_snapshots` counts JSON snapshots read. `derived_observations` counts
each transformed time-series value before the final statistic and is null for
final-month cross sections. `estimation_observations` counts the values or
pairs that enter the final statistic after filtering. `expected_entities`
counts wildcard mapping entries before filtering and is null for time series.
The table labels `months 13-60` and `final month 60` serialize as
`measurement_months_13_60` and `final_measurement_month_60`, respectively.

| ID | Paths | Unit | Transform | Window | Snapshots | Derived | Estimate | Entities | Target | Tol. | Scored |
|---|---|---|---|---|---:|---:|---:|---:|---:|---:|---|
| `u_volatility` | `labor_market.unemployment_rate` | `percentage_points` | `linear_detrended_population_std_pp` | months 13-60 | 48 | 48 | 48 | - | 1.3 | 0.6 | yes |
| `infl_persistence` | `macro.inflation_rate` | `correlation` | `ac1_after_nan_filter` | months 13-60 | 48 | 48 | 47 | - | 0.6 | 0.25 | no |
| `infl_persistence_lf` | `macro.inflation_rate` | `correlation` | `ma3_then_ac1_after_nan_filter` | months 13-60 | 48 | 46 | 45 | - | 0.6 | 0.25 | yes |
| `output_persistence` | `macro.real_gdp` | `correlation` | `log_level_detrended_ac1` | months 13-60 | 48 | 48 | 47 | - | 0.3 | 0.3 | yes |
| `cons_rel_volatility` | `macro.gdp_comprehensive.expenditure_components.consumption.total`; `macro.real_gdp` | `ratio` | `log_growth_population_std_ratio` | months 13-60 | 48 | 47 | 47 | - | 0.6 | 0.25 | yes |
| `inv_rel_volatility` | `macro.gdp_comprehensive.expenditure_components.investment.total_investment`; fallback `macro.gdp_comprehensive.expenditure_components.investment.inventory_investment`; `macro.real_gdp` | `ratio` | `level_difference_population_std_ratio` | months 13-60 | 48 | 47 | 47 | - | 3.0 | 1.5 | yes |
| `firm_revenue_skew` | `details.firm_financials.*.monthly_income` | `standardized_skewness` | `population_third_standardized_moment` | final month 60 | 1 | - | 66 | 66 | 2.5 | 1.5 | yes |
| `income_gini` | `household.by_household.*.income.total` | `gini_coefficient` | `nonnegative_gini` | final month 60 | 1 | - | 50 | 50 | 0.39 | 0.06 | yes |
| `wealth_gini` | `household.by_household.*.balance` | `gini_coefficient` | `nonnegative_gini` | final month 60 | 1 | - | 46 | 50 | 0.85 | 0.10 | yes |
| `mpc` | `household.by_household.*.income.total`; `household.by_household.*.consumption.total` | `currency_per_currency` | `ols_consumption_on_income_slope` | final month 60 | 1 | - | 48 | 50 | 0.40 | 0.20 | yes |
| `u_mean` | `labor_market.unemployment_rate` | `fraction` | `nanmean` | months 13-60 | 48 | 48 | 48 | - | 0.05 | 0.02 | no |
| `labor_share` | `macro.labor_share` | `fraction` | `nanmean` | months 13-60 | 48 | 48 | 48 | - | 0.58 | 0.04 | no |

All rows use `source_path_policy: "all"` except `inv_rel_volatility`, whose two
investment paths use `primary_then_fallback` before the GDP path is combined.
Each row's source path strings, unit, transform, window, counts, target,
tolerance, scored flag, and note are stored in the manifest. Wildcard paths
iterate values in the order present in the source JSON object.

The required `note` literals are:

| ID | Note |
|---|---|
| `u_volatility` | `Unemployment cyclical std (pp)` |
| `infl_persistence` | `Inflation AC(1) - monthly (high-freq)` |
| `infl_persistence_lf` | `Inflation AC(1) - 3mo-MA (freq-comparable)` |
| `output_persistence` | `Real-GDP cyclical AC(1) (detrended level)` |
| `cons_rel_volatility` | `Consumption vol / output vol (<1)` |
| `inv_rel_volatility` | `Investment vol / output vol (>1)` |
| `firm_revenue_skew` | `Firm revenue right-skew (>0 heavy tail)` |
| `income_gini` | `Household income Gini` |
| `wealth_gini` | `Household wealth Gini` |
| `mpc` | `Marginal propensity to consume (0,1)` |
| `u_mean` | `Unemployment level` |
| `labor_share` | `Labor share (comp/GDP)` |

The transform literals mean exactly:

1. `linear_detrended_population_std_pp`: fit a degree-one least-squares trend
   over finite unemployment observations at their original zero-based time
   positions, subtract it, take population standard deviation while ignoring
   NaN, then multiply by 100. With fewer than three finite values, subtract the
   NaN-aware mean instead of fitting a trend.
2. `ac1_after_nan_filter`: remove NaN, require at least four values and standard
   deviation at least `1e-12`, then Pearson-correlate `x[1:]` with `x[:-1]`.
3. `ma3_then_ac1_after_nan_filter`: remove NaN, compute an equal-weight trailing
   three-value valid convolution, then apply the preceding AC(1) rule.
4. `log_level_detrended_ac1`: replace non-positive GDP with NaN, take natural
   log, detrend using rule 1 without the percentage-point scaling, then apply
   the AC(1) rule.
5. `log_growth_population_std_ratio`: for consumption and real GDP separately,
   replace non-positive values with NaN, take natural-log first differences and
   multiply by 100, then divide the consumption population standard deviation
   by the GDP population standard deviation. The result is null when the GDP
   denominator is at most `1e-9`.
6. `level_difference_population_std_ratio`: first-difference investment and
   real-GDP levels, then divide investment population standard deviation by
   `GDP population standard deviation + 1e-9`.
7. `population_third_standardized_moment`: missing firm revenue defaults to
   zero; discard null and NaN; require at least three values and population
   standard deviation at least `1e-12`; return the mean cubed standardized
   deviation.
8. `nonnegative_gini`: discard null, NaN, and negative values; sort ascending;
   return `(n + 1 - 2 * sum(cumulative_values) / total) / n`; return null for
   no values or zero total.
9. `ols_consumption_on_income_slope`: retain paired finite household values with
   income greater than zero; require more than five pairs; return the degree-one
   least-squares slope of consumption on income.
10. `nanmean`: arithmetic mean ignoring NaN.

Any non-finite final per-run result serializes as null. For each aggregate
metric, null runs are excluded, `valid_runs` is the remaining count, mean uses
`statistics.mean`, and dispersion uses `statistics.pstdev` (`0.0` for one
valid run). For a scored metric with a non-null mean,
`abs_z = abs(mean - target) / tolerance`; otherwise `abs_z` is null.
`within_target` is null for unscored metrics or a null z-score; otherwise it is
`abs_z <= 1.5`.
`scored_total` counts scored metrics with non-null z-scores, and
`mean_abs_z` uses only those same z-scores.

### 5.2 Frozen calibration values

The per-run values are:

| Metric | 12345 | 2026 | 7777 | 31337 | 90210 |
|---|---:|---:|---:|---:|---:|
| `u_volatility` | 2.011616907168508 | 2.7723676534305564 | 2.5895433218762993 | 3.098889105630226 | 4.173302301962755 |
| `infl_persistence` | -0.24781715890691342 | -0.2892020275495794 | 0.0316562048481356 | -0.19316571998977966 | -0.31340816914841824 |
| `infl_persistence_lf` | 0.49515803106720785 | 0.4357201679661116 | 0.7701635112627055 | 0.4539466495218485 | 0.5324777356317685 |
| `output_persistence` | 0.07721010453887528 | 0.5171276814997325 | 0.8990776567727108 | -0.036543598793687196 | 0.722079790257701 |
| `cons_rel_volatility` | 0.7926760297971426 | 1.1204516118985572 | 1.0680023733977146 | 0.6318382503204538 | 0.9311721574240318 |
| `inv_rel_volatility` | 1.7099022349506463 | 0.7810539123687049 | 1.2328072698115 | 1.7398855559454642 | 0.9375075284421905 |
| `firm_revenue_skew` | 3.1209598747596394 | 3.1717415343175843 | 3.1327146444909855 | 3.0862099541146333 | 3.2378252514790504 |
| `income_gini` | 0.41283746733018134 | 0.41951602925510395 | 0.3964769246560929 | 0.41892238529914894 | 0.4433990787336136 |
| `wealth_gini` | 0.7295121741235462 | 0.7095859537317049 | 0.7153639407763839 | 0.7267672560762073 | 0.7216131805350041 |
| `mpc` | 0.16869414034494276 | 0.17110026932365416 | 0.1327710252402963 | 0.17437376929588985 | 0.31301588122423507 |
| `u_mean` | 0.11440677966101694 | 0.12959039548022597 | 0.12182203389830508 | 0.12146892655367232 | 0.12323446327683617 |
| `labor_share` | 0.2727760551951088 | 0.31112154283368887 | 0.2965385691606259 | 0.2581084530588447 | 0.2983108305112315 |

The aggregate metric values are:

| Metric | Valid | Mean | Population stddev | `abs_z` | Within target |
|---|---:|---:|---:|---:|---|
| `u_volatility` | 5 | 2.929143858013669 | 0.7153330260422358 | 2.7152397633561147 | no |
| `infl_persistence` | 5 | -0.20238737414931102 | 0.12392554384446867 | - | - |
| `infl_persistence_lf` | 5 | 0.5374932190899284 | 0.12107078202493672 | 0.25002712364028623 | yes |
| `output_persistence` | 5 | 0.43579032685506647 | 0.3619092939766185 | 0.4526344228502216 | yes |
| `cons_rel_volatility` | 5 | 0.90882808456758 | 0.17935155267799804 | 1.2353123382703202 | yes |
| `inv_rel_volatility` | 5 | 1.2802313003037011 | 0.39109738784672915 | 1.1465124664641992 | yes |
| `firm_revenue_skew` | 5 | 3.1498902518323786 | 0.05176329052841541 | 0.4332601678882524 | yes |
| `income_gini` | 5 | 0.41823037705482813 | 0.015085698444210068 | 0.47050628424713525 | yes |
| `wealth_gini` | 5 | 0.7205685010485693 | 0.007310389871793279 | 1.294314989514307 | yes |
| `mpc` | 5 | 0.19199101708580363 | 0.062359538807690976 | 1.0400449145709818 | yes |
| `u_mean` | 5 | 0.1221045197740113 | 0.004838472636429557 | - | - |
| `labor_share` | 5 | 0.28737109015189993 | 0.019168315356988052 | - | - |

The frozen scored summary is:

```text
scored_within_target: 8
scored_total: 9
mean_abs_z: 1.004205830089091
display_mean_abs_z: "1.00"
```

High-frequency inflation persistence, unemployment level, and labor share are
reported but not scored.

### 5.3 Okun and Phillips definition

`metric_definitions.regularities` has exactly this shape:

```text
formula_version: "v1-best-negative-lag-2026-07-13"
drop_first_records: 12
measurement_window:
  first_month: 13
  last_month: 60
  source_snapshots: 48
candidate_lags: [0, 1, 2, 3]
correlation: "pearson_pairwise_nan_filtered"
minimum_pairs: 4
selection: "minimum_valid_r_then_lowest_lag"
pooled_method: "concatenate_each_run_at_its_selected_lag_then_pearson"
metrics:
  okun: RegularityMetricDefinition
  phillips: RegularityMetricDefinition

RegularityMetricDefinition
  x_source_path: relative JSON path
  y_source_path: relative JSON path
  x_transform: transform literal
  y_transform: transform literal
  unit_x: unit literal
  unit_y: unit literal
```

Okun uses unemployment and real GDP:

```text
x_source_path: labor_market.unemployment_rate
y_source_path: macro.real_gdp
x_transform: first_difference_times_100
y_transform: positive_natural_log_first_difference_times_100
unit_x: percentage_points
unit_y: percent_growth
```

Phillips uses unemployment and inflation:

```text
x_source_path: labor_market.unemployment_rate
y_source_path: macro.inflation_rate
x_transform: linear_detrend_times_100
y_transform: linear_detrend_times_100
unit_x: percentage_points
unit_y: percent
```

The three transform literals are fully defined as follows:

1. `first_difference_times_100` converts the 48 stored unemployment values to
   a floating-point array, applies adjacent first differences without filtering
   or compacting the series, then multiplies the 47 results by 100. A NaN input
   therefore propagates to each adjacent difference that uses it.
2. `positive_natural_log_first_difference_times_100` converts the 48 real-GDP
   values to floating point, replaces every value that is not strictly positive
   with NaN, applies natural log, takes adjacent first differences without
   compacting, and multiplies the 47 results by 100.
3. `linear_detrend_times_100` converts the 48 levels to floating point and uses
   original positions `t = 0..47`. It fits a degree-one least-squares trend to
   positions whose values are not NaN, evaluates that trend at all original
   positions, subtracts it, and multiplies the residuals by 100. With fewer than
   three non-NaN values it subtracts `numpy.nanmean(x)` instead. Unemployment and
   inflation are detrended separately; missing positions are not compacted
   before the fit.

At lag `L`, correlate `x[L:]` with `y[:-L]`; lag zero uses both unshifted
series. Pearson correlation first truncates both inputs to the shorter length,
then removes pairs for which either value is NaN, requires at least four pairs,
and applies `numpy.corrcoef`. It has no separate constant-series or infinity
guard; a non-finite resulting correlation is invalid. Candidate lags are
visited in listed order. The strictly smallest valid `r` wins, so the lower lag
wins an exact tie. The selection does not require the winning value to be
negative. V1 returns lag zero and a null-equivalent correlation when no lag is
valid; the fixed schema rejects that state because all five frozen runs have a
valid finite selection.

For each regularity, pooled points are obtained by taking every run's paired
points at that run's selected lag, concatenating them in canonical run order,
removing NaN pairs, and computing one Pearson correlation. The aggregate mean
and population standard deviation are recomputed from stored finite per-run
`r` values; `negative_runs` counts values strictly below zero and
`pooled_observations` is the sum of stored per-run pair counts. Pooled `r`
remains frozen because the manifest does not duplicate the raw points.

The frozen values are:

| Seed | Okun lag | Okun `r` | Pairs | Phillips lag | Phillips `r` | Pairs |
|---:|---:|---:|---:|---:|---:|---:|
| 12345 | 1 | -0.5378961146582751 | 46 | 2 | -0.3010155489114565 | 46 |
| 2026 | 0 | -0.2964624658655661 | 47 | 1 | -0.3206089050943422 | 47 |
| 7777 | 1 | -0.41498712675767674 | 46 | 2 | -0.22104979479101 | 46 |
| 31337 | 1 | -0.21362398008945394 | 46 | 0 | -0.36775766153956724 | 48 |
| 90210 | 0 | -0.11781029014936181 | 47 | 0 | -0.21932792050148991 | 48 |

| Metric | Valid runs | Negative runs | Mean run `r` | Population stddev | Pooled observations | Pooled `r` |
|---|---:|---:|---:|---:|---:|---:|
| Okun | 5 | 5 | -0.31615599550406676 | 0.1477686983597346 | 232 | -0.2448413692587782 |
| Phillips | 5 | 5 | -0.2859519661675732 | 0.05791587355200685 | 235 | -0.2747699124973403 |

### 5.4 Accounting definition

`metric_definitions.accounting` has exactly this shape:

```text
formula_version: "v1-accounting-snapshot-2026-06-27"
record_window:
  first_month: 1
  last_month: 60
  formal_records_per_run: 60
burnin_applied: false
source_paths: AccountingSourcePaths
relative_cash_drift_formula: "abs_embedded_drift_over_max_abs_embedded_baseline_or_one"
cash_ok_formula: "abs_drift_lte_max_abs_baseline_times_1e-6_or_1e-3"
embedded_cash_values_are_authoritative: true
```

`AccountingSourcePaths` has exactly these named path fields:

```text
gdp_expenditure:
  macro.gdp_comprehensive.gdp_by_method.expenditure
gdp_production:
  macro.gdp_comprehensive.gdp_by_method.production
gdp_income:
  macro.gdp_comprehensive.gdp_by_method.income
exp_vs_prod:
  macro.gdp_comprehensive.gdp_by_method.discrepancy.exp_vs_prod
exp_vs_income:
  macro.gdp_comprehensive.gdp_by_method.discrepancy.exp_vs_income
prod_vs_income:
  macro.gdp_comprehensive.gdp_by_method.discrepancy.prod_vs_income
invariant_ok:
  details.accounting_invariants.ok
errors:
  details.accounting_invariants.errors
warnings:
  details.accounting_invariants.warnings
department_flow_residual:
  details.accounting_invariants.metrics.department_flow_summary.total_net_flow_residual
ledger_total_cash:
  details.accounting_invariants.metrics.ledger_total_cash
cash_baseline_month:
  details.accounting_invariants.cash_conservation.baseline_month
cash_baseline_total:
  details.accounting_invariants.cash_conservation.baseline_total_cash
cash_total:
  details.accounting_invariants.cash_conservation.total_cash
cash_drift:
  details.accounting_invariants.cash_conservation.drift
cash_ok:
  details.accounting_invariants.cash_conservation.ok
```

For every formal record, all named fields must exist and all numeric fields must
be finite. `invariant_ok` and `cash_ok` must be JSON booleans,
`cash_baseline_month` must be an integer, and `errors` and `warnings` must be
arrays. The three discrepancy leaves equal their corresponding method
differences within the manifest numeric tolerance. Counts and maxima are:

```text
invariant_ok_records = count(invariant_ok is exactly true)
error_count = sum(len(errors))
warning_count = sum(len(warnings))
cash_conservation_ok_records = count(cash_ok is exactly true)
max_abs_* = max(abs(the named numeric leaf))
relative_cash_drift = abs(cash_drift) / max(abs(cash_baseline_total), 1)
```

`cash_baseline_total`, `cash_total`, and `cash_drift` embedded in each formal
snapshot are authoritative. All five baselines were established during
`preheat_0000.json` at economic month 0. The verifier or initial inventory
builder must not reconstruct a baseline from formal month 1. Embedded `drift`
equals embedded `cash_total - cash_baseline_total`, and embedded `cash_ok`
corresponds to `abs(drift) <= max(abs(baseline) * 1e-6, 1e-3)`.

`ledger_total_cash` is retained as a documented redundant diagnostic leaf. It
is not substituted for `cash_total` and is not used to reconstruct drift; the
V1 summation paths differ by up to floating-point roundoff.

Per-run accounting results are:

| Seed | OK | Errors | Warnings | Cash OK | Max exp-prod | Max exp-income | Max prod-income |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 12345 | 60 | 0 | 0 | 60 | 3.4924596548080444e-10 | 3.4924596548080444e-10 | 2.9103830456733704e-11 |
| 2026 | 60 | 0 | 0 | 60 | 4.94765117764473e-10 | 4.94765117764473e-10 | 2.9103830456733704e-11 |
| 7777 | 60 | 0 | 0 | 60 | 2.0372681319713593e-10 | 2.0372681319713593e-10 | 2.9103830456733704e-11 |
| 31337 | 60 | 0 | 0 | 60 | 2.9103830456733704e-10 | 2.9103830456733704e-10 | 2.9103830456733704e-11 |
| 90210 | 60 | 0 | 0 | 60 | 2.6193447411060333e-10 | 2.6193447411060333e-10 | 2.9103830456733704e-11 |

| Seed | Max department residual | Max absolute cash drift | Max relative cash drift |
|---:|---:|---:|---:|
| 12345 | 1.862645149230957e-09 | 0.84232072904706 | 2.983093750637874e-08 |
| 2026 | 1.0477378964424133e-09 | 0.6217132620513439 | 2.2018077551503003e-08 |
| 7777 | 1.9208528101444244e-09 | 0.7123904265463352 | 2.5229429303037854e-08 |
| 31337 | 1.3969838619232178e-09 | 0.866063192486763 | 3.0671777352535394e-08 |
| 90210 | 2.153683453798294e-09 | 1.0151446126401424 | 3.5951488344380004e-08 |

Cross-run count fields are sums; maximum fields are maxima of the five per-run
values. The frozen aggregate is:

```text
formal_records_checked: 300
invariant_ok_records: 300
error_count: 0
warning_count: 0
cash_conservation_ok_records: 300
max_abs_exp_vs_prod: 4.94765117764473e-10
max_abs_exp_vs_income: 4.94765117764473e-10
max_abs_prod_vs_income: 2.9103830456733704e-11
max_abs_department_flow_residual: 2.153683453798294e-09
max_abs_cash_drift: 1.0151446126401424
max_relative_cash_drift: 3.5951488344380004e-08
```

These V1 checks cover cash, inventory, duplicate resource purchases,
department-flow summaries, and small GDP discrepancies. They are not evidence
of the full V2 GDP three-way, sector balance-sheet, tax, inventory, and bank
closure target.

## 6. Loading and Verification API

### 6.1 Manifest loading

`v1_manifest.py` owns strict JSON loading and schema validation:

```text
load_v1_baseline(path) -> V1BaselineManifest
validate_v1_baseline(manifest) -> None
```

During the initial freeze only, an internal inventory builder accepts the
explicit five-run table from Section 3 and streams those exact files into
sorted `ArtifactRecord` values. It never discovers a `latest` run, mutates the
artifact root, or changes a pre-existing manifest in place. There is no
supported public refresh command.

The loader rejects:

- JSON `NaN`, positive infinity, and negative infinity;
- unknown or missing fields at any nesting level;
- unknown schema versions;
- booleans where integers or numbers are required;
- invalid provenance tag/value combinations;
- absolute paths, backslashes, empty path components, `.` or `..`;
- duplicate run IDs, seed labels, prefixes, artifact paths, source IDs, or
  metric IDs;
- invalid hashes, invalid commits, negative sizes, invalid ranges, or invalid
  canonical list order;
- violations of the 65-file run inventory or prefix/basename/kind invariants;
- aggregate values inconsistent with derivable per-run values.

Validation recomputes artifact totals, calibration valid counts/means/
population standard deviations/z-scores/scored summary, regularity per-run
means/standard deviations/negative counts/pair counts, and accounting sums and
maxima. `pooled_point_r` is type/range checked and pinned by the repository
regression test because it is not derivable from the stored summaries.

### 6.2 Verification result types

`v1_verify.py` owns read-only verification:

```text
verify_artifact_root(manifest, artifact_root) -> VerificationResult
verify_analysis_root(manifest, source_root) -> VerificationResult
```

`VerificationResult` has exactly:

```text
declared_count: non-negative integer
checked_count: non-negative integer
matching_count: non-negative integer
issues: tuple[VerificationIssue, ...]
```

Its invariants are:

```text
0 <= matching_count <= checked_count <= declared_count
ok := issues is empty and declared_count == checked_count == matching_count
```

Count semantics are exact:

- `declared_count` is the number of manifest records for that check, even when
  the root fails: 325 for artifacts and 6 for analysis/formula sources.
- `checked_count` counts a record only after one stable read reaches EOF and
  yields both size and SHA-256. A stable size or hash mismatch is checked.
- `matching_count` counts a checked record only when both size and hash match.
- escaped, missing, non-regular, unreadable, or concurrently changing files are
  not checked. A root failure produces `N/0/0`.
- extra files do not affect any count.

`IssueCode` is the closed set, in rank order:

```text
root_missing
root_not_directory
path_escape
missing_file
not_regular_file
read_error
file_changed_during_read
size_mismatch
hash_mismatch
```

Every `VerificationIssue` is a closed tagged object with common fields:

```text
code: IssueCode
path: relative POSIX manifest path | null
```

`path` is null for root-level issues and is the declared manifest path for
file-level issues. Absolute roots and OS error text are never serialized.
Additional fields are determined only by the tag:

```text
read_error:
  operation: "resolve_root" | "stat_root" | "resolve_path" |
             "stat_before" | "open" | "read" | "stat_after"
  error_kind: "permission_denied" | "symlink_loop" | "io_error"

size_mismatch:
  expected_size_bytes: non-negative integer
  actual_size_bytes: non-negative integer

hash_mismatch:
  expected_sha256: 64-character lowercase SHA-256
  actual_sha256: 64-character lowercase SHA-256
```

All other issue tags have no additional fields. `EACCES` and `EPERM` normalize
to `permission_denied`, `ELOOP` to `symlink_loop`, and any other `OSError` to
`io_error`.

### 6.3 Filesystem behavior and issue order

Each supplied root is resolved once with strict resolution. A missing or
dangling root produces `root_missing`; a resolved non-directory produces
`root_not_directory`; another resolution/stat error produces `read_error` with
null path. A root issue ends that component check after one issue.

For each declared file, verification:

1. resolves the declared path without requiring the final target to exist;
2. rejects a resolved path outside the already-resolved root as `path_escape`;
3. distinguishes `missing_file`, `not_regular_file`, and normalized I/O errors;
4. opens the file in binary mode, records opened-file metadata, hashes in 1 MiB
   chunks through EOF, then compares opened-file metadata before/after and the
   final pathname identity;
5. emits only `file_changed_during_read` when device/inode identity, regular-file
   type, size, `mtime_ns`, `ctime_ns`, pathname identity, existence, or bytes
   read changes during observation. It suppresses size/hash mismatch issues and
   does not increment `checked_count` for that unstable read;
6. for a stable read, compares size and hash independently. A truncated stable
   file may therefore emit both `size_mismatch` and `hash_mismatch`.

Symlinks that resolve to regular files inside the root are accepted. Escaping
symlinks are rejected. The race check is metadata-based and does not claim to
defend against an adversary capable of restoring all observed metadata.

The complete issue list is sorted after collection by:

```text
(path is not null, path or "", issue_code_rank)
```

Path comparison uses Python Unicode code-point ordering, never locale order.
Root issues sort first, and a size mismatch precedes a hash mismatch for the
same path. Each path has at most one terminal pre-read/read issue or, after a
stable read, up to the two independent mismatch issues.

No verification path writes to V1, rewrites the manifest, or selects a run via
a `latest` glob.

## 7. CLI Contract

The command is verification-only:

```bash
python -m agenteconomy_v2.baselines verify \
  --manifest v1_regression_baseline/manifest.json \
  --artifact-root /path/to/AgentEconomy/output \
  --source-root /path/to/AgentEconomy
```

`--manifest` and `--artifact-root` are required. `--source-root` is optional.
When it is supplied, artifact and analysis checks both run even if one fails.

For every syntactically valid request with a valid manifest, stdout is exactly
one UTF-8 JSON `VerificationReport`, serialized with sorted keys,
`allow_nan=false`, and one trailing newline:

```text
VerificationReport
  report_schema_version: 1
  baseline_id: "v1-calibgrid-ls035-20260627"
  verification_scope: "artifact_only" | "complete"
  artifact_status: "ok" | "failed"
  analysis_status: "not_requested" | "ok" | "failed"
  overall_status: "artifact_only_ok" | "complete_ok" | "failed"
  artifact_result: VerificationResult
  analysis_result: VerificationResult | null
```

The fields are derived as follows:

| Invocation result | Scope | Artifact | Analysis | Overall | Exit |
|---|---|---|---|---|---:|
| Artifact matches; source omitted | `artifact_only` | `ok` | `not_requested` | `artifact_only_ok` | 0 |
| Artifact and requested source match | `complete` | `ok` | `ok` | `complete_ok` | 0 |
| Any requested check fails | invocation scope | independently `ok`/`failed` | independently `ok`/`failed`, or `not_requested` | `failed` | 1 |

Omitting `--source-root` can never produce `analysis_status: "ok"` or
`overall_status: "complete_ok"`.

A usage error or invalid manifest exits 2 and writes a separate closed
`CliError` JSON object to stdout:

```text
report_schema_version: 1
overall_status: "invalid_request"
error_code: "usage_error" | "invalid_manifest"
```

Human diagnostics may be written to stderr but are not part of the JSON
contract. The CLI never regenerates or rewrites the baseline. A baseline refresh
requires an explicit new `baseline_id` or schema version and code review.

## 8. Test Strategy

Tests use small temporary fixtures, real hashing, and deterministic fault
injection where an OS race cannot be scheduled reliably.

1. Strict-loader tests reject every missing/unknown field at each object layer,
   bad tagged provenance, booleans-as-integers, non-finite numbers, invalid
   hashes/commits/paths, unknown schema versions, duplicates, and out-of-order
   canonical lists.
2. Inventory tests enforce each exact prefix, 65 artifacts per run, the 60/4/1
   kind split, exact basename sets, prefix containment, global uniqueness,
   canonical sorting, per-run bytes, and global 325/73,648,786 totals.
3. Calibration tests pin all 12 definitions, paths, units, transforms, actual
   observation counts, five per-run values, null exclusion, zero/one-valid-run
   behavior, means, population standard deviations, z-scores, 8/9, and
   `mean_abs_z`.
4. Regularity tests pin burn-in, lag alignment, minimum-r selection, exact tie
   behavior, selected lags/pairs, per-run values, negative counts, means,
   population standard deviations, pooled observation counts, and the
   distinction between mean-run and pooled-point correlation.
5. Accounting tests pin every source leaf, all 60 formal months, embedded
   preheat-month-zero cash baselines/drifts, array-derived issue counts, all
   three GDP discrepancies, per-run maxima, and global sums/maxima.
6. The same fixture under two absolute roots and different working directories
   produces the same report with no absolute path leakage.
7. Same-size edits produce only `hash_mismatch`; stable truncation produces both
   `size_mismatch` and `hash_mismatch` and follows the declared count semantics.
8. Missing roots, file roots, missing/directory artifacts, escaping symlinks,
   permission errors, symlink loops, generic read errors, and injected
   changes/replacements during reads produce the exact issue tag and stable
   order. A file-changed issue suppresses mismatches and checked count.
9. CLI tests cover artifact-only success, complete success, mixed component
   success/failure without short-circuiting, exit codes 0/1/2, canonical JSON,
   and the explicit `not_requested` analysis status.
10. Tests snapshot all fixture mtimes/sizes/hashes before and after verification
    to prove read-only behavior.
11. A repository regression test pins five runs, 325 artifacts, 73,648,786
    bytes, the six analysis/formula sources, all frozen result values, and
    limitations.
12. Existing kernel tests pass on Python 3.10 and 3.12, and the separate V1
    compatibility/accounting suites remain green without any V1 file changes.

## 9. Failure and Trust Semantics

The verifier is fail-closed:

- schema or provenance ambiguity is an error, not a warning;
- an analysis hash mismatch is not silently accepted;
- missing artifacts do not cause a search for replacements;
- unknown runtime provenance remains unknown;
- metric names, paths, units, counts, and formula versions cannot be
  substituted by aliases;
- an unstable file read is never accepted as a checked mismatch or match;
- artifact-only success is visibly different from complete verification.

This follows the useful AgentSociety2 pattern of explicit schema versions,
separated services, and strict version rejection, while avoiding warning-only
drift handling, dynamic module discovery, global registries, and swallowed
checkpoint failures.

## 10. Non-Goals and Compatibility Boundary

Phase 0 does not:

- copy, mutate, or rerun V1 output files;
- modify V1 source, configuration, tests, or its environment;
- claim runtime reproducibility or recover missing provenance;
- require V2 to reproduce every V1 mechanism or exact V1 trajectory;
- designate all V1 mechanisms for migration;
- implement V2 `ExperimentSpec`, registries, `LedgerService`, or
  `StepTransaction`;
- implement PSID, BEA, O*NET, or synthetic-economy adapters;
- treat the V1 accounting invariant as full V2 accounting closure.

V1 availability is preserved by leaving the V1 repository unchanged and
running its existing regression suites. V2 uses the frozen package as a
comparison reference. Selection and redesign of useful V1 mechanisms belongs
to separate Phase 1 and later specifications.
