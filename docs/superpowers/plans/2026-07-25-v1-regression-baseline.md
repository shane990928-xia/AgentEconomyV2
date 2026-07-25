# V1 Regression Baseline Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Freeze five historical V1 runs in one authoritative manifest and provide a strict, standard-library, read-only verifier without modifying V1.

**Architecture:** A private create-once builder reads only five explicitly named V1 run directories and emits the frozen JSON evidence package. The runtime package separates strict manifest loading from filesystem verification and exposes one verification-only CLI; runtime code never imports V1, NumPy, or dynamically discovers runs.

**Tech Stack:** Python 3.10+, standard-library runtime, `unittest`, JSON/SHA-256, `pathlib`, dataclasses, existing atomic I/O; the private builder runs under the existing V1 Python environment because it reuses hash-pinned V1 NumPy analysis functions.

**Repository safety:** Every V1 path is read-only. Commit commands below are checkpoints and run only after explicit user authorization. Never push unless the user explicitly requests it.

---

## File Structure

- Create: `tools/_freeze_v1_regression_baseline.py` - private create-once evidence builder.
- Create: `v1_regression_baseline/manifest.json` - the only authoritative evidence record.
- Create: `v1_regression_baseline/README.md` - claim scope, limitations, and verifier usage.
- Create: `agenteconomy_v2/baselines/__init__.py` - public baseline API exports.
- Create: `agenteconomy_v2/baselines/v1_manifest.py` - closed-schema loading and internal validation.
- Create: `agenteconomy_v2/baselines/v1_verify.py` - stable read-only file verification.
- Create: `agenteconomy_v2/baselines/__main__.py` - canonical JSON CLI and exit codes.
- Create: `tests/test_v1_manifest.py` - frozen-data, schema, and aggregate tests.
- Create: `tests/test_v1_verify.py` - filesystem, race, and CLI tests.
- Modify: `README.md` - link the V1 baseline without changing the kernel boundary.

The approved design is `docs/superpowers/specs/2026-07-25-v1-regression-baseline-design.md`. Its field names, formula IDs, source paths, frozen values, and issue/status enums are normative.

---

### Task 1: Create the Frozen Evidence Package

**Files:**
- Create: `tools/_freeze_v1_regression_baseline.py`
- Create: `v1_regression_baseline/manifest.json`
- Create: `v1_regression_baseline/README.md`
- Create: `tests/test_v1_manifest.py`

- [ ] **Step 1: Write a failing raw-evidence regression test**

Create `tests/test_v1_manifest.py`:

```python
import json
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
BASELINE_PATH = REPO_ROOT / "v1_regression_baseline" / "manifest.json"


class FrozenV1EvidenceTest(unittest.TestCase):
    def test_frozen_manifest_has_exact_inventory_and_provenance(self):
        data = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
        self.assertEqual(data["schema_version"], 1)
        self.assertEqual(data["baseline_id"], "v1-calibgrid-ls035-20260627")
        self.assertFalse(data["run_level_reproducibility"])
        self.assertEqual(len(data["runs"]), 5)
        self.assertEqual(sum(len(run["artifacts"]) for run in data["runs"]), 325)
        self.assertEqual(
            sum(a["size_bytes"] for run in data["runs"] for a in run["artifacts"]),
            73_648_786,
        )
        self.assertEqual(len(data["analysis_provenance"]["sources"]), 6)
        self.assertEqual(data["aggregates"]["calibration"]["scored_within_target"], 8)
        self.assertEqual(data["aggregates"]["calibration"]["scored_total"], 9)
        self.assertEqual(data["aggregates"]["accounting"]["formal_records_checked"], 300)
        for run in data["runs"]:
            self.assertEqual(len(run["artifacts"]), 65)
            paths = [artifact["path"] for artifact in run["artifacts"]]
            self.assertEqual(paths, sorted(paths))
            for artifact in run["artifacts"]:
                self.assertRegex(artifact["sha256"], r"^[0-9a-f]{64}$")

    def test_manifest_bytes_are_canonical_json(self):
        raw = BASELINE_PATH.read_text(encoding="utf-8")
        data = json.loads(raw)
        expected = json.dumps(
            data,
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
            allow_nan=False,
        ) + "\n"
        self.assertEqual(raw, expected)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the test to verify it fails**

Run:

```bash
/bin/python3.10 -m unittest tests.test_v1_manifest.FrozenV1EvidenceTest -v
```

Expected: ERROR with `FileNotFoundError` for `v1_regression_baseline/manifest.json`.

- [ ] **Step 3: Implement the private create-once builder**

Create `tools/_freeze_v1_regression_baseline.py` with these explicit inputs; do not use a glob to choose a run directory:

```python
RUN_SPECS = (
    (12345, "20260627_171326", 14_735_838),
    (2026, "20260627_172358", 14_651_500),
    (7777, "20260627_173738", 14_747_847),
    (31337, "20260627_174934", 14_742_921),
    (90210, "20260627_180036", 14_770_680),
)

ANALYSIS_COMMIT = "e8f727bd93eeaf8eb0b3436b7f0bc70134a79086"
ANALYSIS_SOURCES = (
    ("accounting_invariants", "formula_reference_only", "agenteconomy/utils/accounting_invariants.py"),
    ("calibration", "post_hoc_analysis", "tools/calibration_table.py"),
    ("cash_conservation", "formula_reference_only", "agenteconomy/simulation/simulator.py"),
    ("gdp_accounting", "formula_reference_only", "agenteconomy/center/Ecocenter.py"),
    ("llm_comparison", "post_hoc_analysis", "tools/plot_llm_results.py"),
    ("regularities", "post_hoc_analysis", "tools/plot_negative_regularities.py"),
)
```

Use this exact tuple layout for the 12 calibration definitions and convert each row to a closed dictionary; do not parse Markdown:

```python
# id, paths, path_policy, unit, transform, window,
# snapshots, derived, estimation, entities, target, tolerance, scored, note
CALIBRATION_SPECS = (
    ("u_volatility", ("labor_market.unemployment_rate",), "all", "percentage_points", "linear_detrended_population_std_pp", "measurement_months_13_60", 48, 48, 48, None, 1.3, 0.6, True, "Unemployment cyclical std (pp)"),
    ("infl_persistence", ("macro.inflation_rate",), "all", "correlation", "ac1_after_nan_filter", "measurement_months_13_60", 48, 48, 47, None, 0.6, 0.25, False, "Inflation AC(1) - monthly (high-freq)"),
    ("infl_persistence_lf", ("macro.inflation_rate",), "all", "correlation", "ma3_then_ac1_after_nan_filter", "measurement_months_13_60", 48, 46, 45, None, 0.6, 0.25, True, "Inflation AC(1) - 3mo-MA (freq-comparable)"),
    ("output_persistence", ("macro.real_gdp",), "all", "correlation", "log_level_detrended_ac1", "measurement_months_13_60", 48, 48, 47, None, 0.3, 0.3, True, "Real-GDP cyclical AC(1) (detrended level)"),
    ("cons_rel_volatility", ("macro.gdp_comprehensive.expenditure_components.consumption.total", "macro.real_gdp"), "all", "ratio", "log_growth_population_std_ratio", "measurement_months_13_60", 48, 47, 47, None, 0.6, 0.25, True, "Consumption vol / output vol (<1)"),
    ("inv_rel_volatility", ("macro.gdp_comprehensive.expenditure_components.investment.total_investment", "macro.gdp_comprehensive.expenditure_components.investment.inventory_investment", "macro.real_gdp"), "primary_then_fallback", "ratio", "level_difference_population_std_ratio", "measurement_months_13_60", 48, 47, 47, None, 3.0, 1.5, True, "Investment vol / output vol (>1)"),
    ("firm_revenue_skew", ("details.firm_financials.*.monthly_income",), "all", "standardized_skewness", "population_third_standardized_moment", "final_measurement_month_60", 1, None, 66, 66, 2.5, 1.5, True, "Firm revenue right-skew (>0 heavy tail)"),
    ("income_gini", ("household.by_household.*.income.total",), "all", "gini_coefficient", "nonnegative_gini", "final_measurement_month_60", 1, None, 50, 50, 0.39, 0.06, True, "Household income Gini"),
    ("wealth_gini", ("household.by_household.*.balance",), "all", "gini_coefficient", "nonnegative_gini", "final_measurement_month_60", 1, None, 46, 50, 0.85, 0.10, True, "Household wealth Gini"),
    ("mpc", ("household.by_household.*.income.total", "household.by_household.*.consumption.total"), "all", "currency_per_currency", "ols_consumption_on_income_slope", "final_measurement_month_60", 1, None, 48, 50, 0.40, 0.20, True, "Marginal propensity to consume (0,1)"),
    ("u_mean", ("labor_market.unemployment_rate",), "all", "fraction", "nanmean", "measurement_months_13_60", 48, 48, 48, None, 0.05, 0.02, False, "Unemployment level"),
    ("labor_share", ("macro.labor_share",), "all", "fraction", "nanmean", "measurement_months_13_60", 48, 48, 48, None, 0.58, 0.04, False, "Labor share (comp/GDP)"),
)
```

Implement file hashing and exact inventory construction:

```python
def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def expected_basenames() -> tuple[str, ...]:
    names = [f"month_{month:04d}.json" for month in range(1, 61)]
    names.extend(f"preheat_{month:04d}.json" for month in range(4))
    names.append("stage_events.jsonl")
    return tuple(sorted(names))


def artifact_kind(name: str) -> str:
    if name.startswith("month_"):
        return "monthly_snapshot"
    if name.startswith("preheat_"):
        return "preheat_snapshot"
    if name == "stage_events.jsonl":
        return "stage_event_log"
    raise ValueError(f"unexpected artifact basename: {name}")
```

For each run, require the exact basename tuple, no child directory, 65 regular files, and exact run byte total before emitting sorted path/kind/size/SHA-256 records.

Load the hash-pinned V1 calibration and regularity modules by absolute path with `importlib.util.spec_from_file_location`. Call `measure_run(explicit_run_dir, 12)` for calibration. Apply `_detrend` and `_best_neg_lag` to arrays loaded from each explicit run for regularities. Convert NumPy scalars with `float()` and non-finite final results to JSON null.

Before hashing sources, run `git -C <v1-root> rev-parse HEAD` and `git -C <v1-root> status --porcelain=v1` with `subprocess.run(..., check=True, capture_output=True, text=True)`. Require the exact analysis commit and empty status; this establishes analysis-source provenance only and must not populate runtime provenance.

Read formal months 1-60 directly for accounting. Compute all three GDP discrepancies, invariant/error/warning/cash-OK counts, department residual, and cash maxima. Use embedded `drift` and `baseline_total_cash`; assert `baseline_month == 0` and never reconstruct a baseline from formal month 1.

Compute aggregates with `statistics.mean` and `statistics.pstdev`. Emit null z/within for unscored metrics, concatenate selected-lag points for pooled regularities, and emit the exact closed provenance, definitions, results, aggregates, and limitations from the design.

The CLI requires both paths and publishes through an atomic create-only hard link, so a partial write is never authoritative and an existing manifest is never replaced:

```python
def write_create_once(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=path.parent,
            delete=False,
        ) as handle:
            temp_path = Path(handle.name)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.link(temp_path, path)
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--v1-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.output.exists():
        parser.error(f"refusing to overwrite existing baseline: {args.output}")
    manifest = build_manifest(args.v1_root.resolve())
    text = json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"
    try:
        write_create_once(args.output, text)
    except FileExistsError:
        parser.error(f"refusing to overwrite existing baseline: {args.output}")
    return 0
```

- [ ] **Step 4: Generate the authoritative manifest once**

Run from the V2 root:

```bash
MPLCONFIGDIR=/tmp/agenteconomyv2-mpl /home/dataset-assist-0/xiaxu/code/AgentEconomy/.venv/bin/python -B tools/_freeze_v1_regression_baseline.py --v1-root /home/dataset-assist-0/xiaxu/code/AgentEconomy --output v1_regression_baseline/manifest.json
```

Expected: exit 0, one new manifest, and no V1 tracked-file changes.

- [ ] **Step 5: Write the baseline README**

State that the package proves artifact integrity and frozen analysis only; runtime commit/config remain unknown; V1 remains usable; V2 need not migrate all V1 mechanisms. Include artifact-only and complete `python -m agenteconomy_v2.baselines verify` examples. State that verification is read-only and the private builder refuses overwrite.

- [ ] **Step 6: Run raw-evidence tests and the V1 read-only check**

```bash
/bin/python3.10 -m unittest tests.test_v1_manifest.FrozenV1EvidenceTest -v
git -C /home/dataset-assist-0/xiaxu/code/AgentEconomy status --porcelain=v1
```

Expected: 2 tests pass and the V1 status command prints nothing.

- [ ] **Step 7: Commit checkpoint, only with explicit authorization**

```bash
git add tools/_freeze_v1_regression_baseline.py v1_regression_baseline tests/test_v1_manifest.py
git commit -m "feat: freeze V1 regression evidence"
```

---

### Task 2: Add Strict Manifest Loading and Provenance Validation

**Files:**
- Create: `agenteconomy_v2/baselines/__init__.py`
- Create: `agenteconomy_v2/baselines/v1_manifest.py`
- Modify: `tests/test_v1_manifest.py`

- [ ] **Step 1: Write failing loader tests**

Deep-copy the real frozen JSON into temporary files. Cover valid load, JSON NaN/Infinity, missing/unknown top fields, schema version, boolean-as-integer, both provenance union variants, analysis commit/dirty flag, and missing/unknown/reordered/wrong-role source records.

```python
def test_loader_rejects_unknown_top_level_field(self):
    data = load_raw_manifest()
    data["unexpected"] = True
    with tempfile.TemporaryDirectory() as temp_dir:
        path = write_manifest(Path(temp_dir), data)
        with self.assertRaisesRegex(ManifestValidationError, "unexpected fields"):
            load_v1_baseline(path)
```

- [ ] **Step 2: Run tests to verify import failure**

```bash
/bin/python3.10 -m unittest tests.test_v1_manifest -v
```

Expected: import ERROR because `agenteconomy_v2.baselines.v1_manifest` does not exist.

- [ ] **Step 3: Implement strict parsing and public types**

```python
class ManifestValidationError(ValueError):
    pass


@dataclass(frozen=True)
class DeclaredFile:
    path: str
    size_bytes: int
    sha256: str


@dataclass(frozen=True)
class V1BaselineManifest:
    data: dict[str, Any]
    artifact_files: tuple[DeclaredFile, ...]
    analysis_files: tuple[DeclaredFile, ...]

    @property
    def baseline_id(self) -> str:
        return str(self.data["baseline_id"])
```

Parse JSON with a `parse_constant` callback that raises `ManifestValidationError`. Normalize read/decode/JSON errors to `invalid manifest: <exception type>`. Implement `_mapping`, `_list`, `_string`, `_bool`, `_integer`, `_finite_number`, `_nullable_finite_number`, `_exact_keys`, `_sha256`, and `_git_commit`; every error includes a stable JSON-style context path and never dumps source values.

Validate exact top-level literals, both provenance tagged unions, and the six canonical analysis/formula sources including role/path/hash/size/order. Reject bool before integer/float checks.

- [ ] **Step 4: Export the loader API**

Export `ManifestValidationError`, `V1BaselineManifest`, `load_v1_baseline`, and `validate_v1_baseline` from `agenteconomy_v2/baselines/__init__.py` through an explicit `__all__`.

- [ ] **Step 5: Run loader tests on both Python versions**

```bash
/bin/python3.10 -m unittest tests.test_v1_manifest -v
/opt/conda/bin/python3.12 -m unittest tests.test_v1_manifest -v
```

Expected: all Task 1-2 tests pass.

- [ ] **Step 6: Commit checkpoint, only with explicit authorization**

```bash
git add agenteconomy_v2/baselines tests/test_v1_manifest.py
git commit -m "feat: load V1 baseline manifests strictly"
```

---

### Task 3: Enforce Run and Artifact Inventory Invariants

**Files:**
- Modify: `agenteconomy_v2/baselines/v1_manifest.py`
- Modify: `tests/test_v1_manifest.py`

- [ ] **Step 1: Write failing artifact-schema tests**

Mutate separate copies of the real manifest to cover duplicate seed/run/prefix/path; absolute path; backslash; empty, `.` and `..` components; wrong run order; artifact outside its prefix; missing/extra basename; wrong kind; wrong 60/4/1 counters; 64/66 records; negative size; malformed hash; unsorted artifacts; wrong per-run byte total; wrong global count/bytes.

```python
def test_loader_rejects_missing_month_even_when_count_is_65(self):
    data = load_raw_manifest()
    artifacts = data["runs"][0]["artifacts"]
    artifacts[0] = copy.deepcopy(artifacts[1])
    artifacts[0]["path"] = artifacts[0]["path"].replace("month_0002", "month_0061")
    with self.assertRaisesRegex(ManifestValidationError, "basename set"):
        self.load_mutation(data)
```

- [ ] **Step 2: Run focused tests and verify failures**

```bash
/bin/python3.10 -m unittest tests.test_v1_manifest.V1ManifestValidationTest -v
```

Expected: new artifact mutation tests fail because run validation is incomplete.

- [ ] **Step 3: Implement path and inventory validation**

```python
def _validate_posix_path(value: Any, context: str) -> str:
    path = _string(value, context)
    if path.startswith("/") or "\\" in path:
        raise ManifestValidationError(f"{context}: invalid relative POSIX path")
    parts = path.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise ManifestValidationError(f"{context}: invalid relative POSIX path")
    return path


def _expected_artifact_names() -> tuple[str, ...]:
    values = [f"month_{month:04d}.json" for month in range(1, 61)]
    values.extend(f"preheat_{month:04d}.json" for month in range(4))
    values.append("stage_events.jsonl")
    return tuple(sorted(values))
```

For each canonical run tuple, validate exact seed, run ID, prefix, counters, 65 records, `prefix/basename` equality, basename-derived kind, sorted order, and per-run byte total. Across runs validate all uniqueness constraints plus 325 files and 73,648,786 bytes. Construct `artifact_files` only after these checks pass.

- [ ] **Step 4: Run manifest tests on both Python versions**

```bash
/bin/python3.10 -m unittest tests.test_v1_manifest -v
/opt/conda/bin/python3.12 -m unittest tests.test_v1_manifest -v
```

Expected: all tests pass.

- [ ] **Step 5: Commit checkpoint, only with explicit authorization**

```bash
git add agenteconomy_v2/baselines/v1_manifest.py tests/test_v1_manifest.py
git commit -m "feat: validate frozen V1 artifact inventory"
```

---

### Task 4: Validate Metrics, Results, and Aggregates

**Files:**
- Modify: `agenteconomy_v2/baselines/v1_manifest.py`
- Modify: `tests/test_v1_manifest.py`

- [ ] **Step 1: Write failing scientific-schema tests**

Add independent mutations for every closed layer: numeric comparison; calibration formula and all 12 definition records; duplicate/reordered/missing metric; per-run moment alias/non-finite value; regularity lag/r/pair range; accounting fields/ranges; aggregate unknown/missing keys; limitations literals.

Add cross-field failures:

```python
def test_loader_rejects_calibration_mean_drift(self):
    data = load_raw_manifest()
    data["aggregates"]["calibration"]["metrics"]["mpc"]["mean"] += 0.01
    with self.assertRaisesRegex(ManifestValidationError, "mpc.mean"):
        self.load_mutation(data)


def test_loader_rejects_unscored_z_score(self):
    data = load_raw_manifest()
    data["aggregates"]["calibration"]["metrics"]["u_mean"]["abs_z"] = 1.0
    with self.assertRaisesRegex(ManifestValidationError, "unscored abs_z"):
        self.load_mutation(data)


def test_loader_rejects_accounting_max_drift(self):
    data = load_raw_manifest()
    data["aggregates"]["accounting"]["max_relative_cash_drift"] *= 2
    with self.assertRaisesRegex(ManifestValidationError, "max_relative_cash_drift"):
        self.load_mutation(data)
```

For zero/one-valid behavior, set the same calibration moment to null in all/four runs and update its aggregate consistently. Assert zero valid requires null mean/std/z/within; one valid requires stddev `0.0`.

- [ ] **Step 2: Run tests and verify the new cases fail**

```bash
/bin/python3.10 -m unittest tests.test_v1_manifest -v
```

Expected: scientific-schema and aggregate-drift cases fail.

- [ ] **Step 3: Implement closed definition validation**

Use immutable expected metadata constants. Reject aliases and enforce this calibration order:

```python
CALIBRATION_IDS = (
    "u_volatility",
    "infl_persistence",
    "infl_persistence_lf",
    "output_persistence",
    "cons_rel_volatility",
    "inv_rel_volatility",
    "firm_revenue_skew",
    "income_gini",
    "wealth_gini",
    "mpc",
    "u_mean",
    "labor_share",
)
```

Validate every path/policy/unit/transform/window/count/target/tolerance/scored/note literal from design Section 5.1. Validate the complete regularity transform metadata, accounting source-path map and embedded-cash literals, and exact limitations object. Every result number is finite and bool is invalid as a number.

- [ ] **Step 4: Implement aggregate recomputation**

```python
def _close(actual: float, expected: float, context: str) -> None:
    if not math.isclose(actual, expected, rel_tol=1e-12, abs_tol=1e-12):
        raise ManifestValidationError(f"{context}: derived value mismatch")
```

For calibration, exclude null runs and recompute valid counts, `statistics.mean`, `statistics.pstdev`, scored z/within, 8/9, and mean absolute z. For regularities, recompute valid/negative counts, mean, population standard deviation, and pair-count sum; range-check but do not derive pooled `r`. For accounting, recompute every count sum and maximum, including `exp_vs_income`, absolute cash drift, and relative cash drift. Recompute artifact totals.

- [ ] **Step 5: Pin every frozen scientific value**

Extend `FrozenV1EvidenceTest` with full-precision literals from design Sections 5.2-5.4: five calibration maps; selected regularity lag/r/pairs; 12 aggregate mean/stddev records; `mean_abs_z == 1.004205830089091`; pooled values; per-run accounting; global accounting maxima.

- [ ] **Step 6: Run manifest tests on both Python versions**

```bash
/bin/python3.10 -m unittest tests.test_v1_manifest -v
/opt/conda/bin/python3.12 -m unittest tests.test_v1_manifest -v
```

Expected: all tests pass with identical frozen values.

- [ ] **Step 7: Commit checkpoint, only with explicit authorization**

```bash
git add agenteconomy_v2/baselines/v1_manifest.py tests/test_v1_manifest.py
git commit -m "feat: validate V1 scientific baseline results"
```

---

### Task 5: Implement Basic Read-Only File Verification

**Files:**
- Create: `agenteconomy_v2/baselines/v1_verify.py`
- Create: `tests/test_v1_verify.py`
- Modify: `agenteconomy_v2/baselines/__init__.py`

- [ ] **Step 1: Write failing happy-path and mismatch tests**

Construct one-file verifier fixtures directly without weakening production schema loading:

```python
declared = DeclaredFile(
    path="fixture/file.bin",
    size_bytes=len(contents),
    sha256=hashlib.sha256(contents).hexdigest(),
)
manifest = V1BaselineManifest(
    data={"baseline_id": "fixture"},
    artifact_files=(declared,),
    analysis_files=(),
)
```

Cover exact match, same-size edit, truncation, missing root, file-as-root, missing file, directory-as-file, inside-root symlink, escaping symlink, and ignored extra file. Assert exact declared/checked/matching counts and issue dictionaries.

```python
def test_truncated_file_reports_size_and_hash_but_counts_as_checked(self):
    manifest, root = self.one_file_fixture(b"expected contents")
    target = root / manifest.artifact_files[0].path
    target.write_bytes(b"short")
    result = verify_artifact_root(manifest, root)
    self.assertEqual(
        (result.declared_count, result.checked_count, result.matching_count),
        (1, 1, 0),
    )
    self.assertEqual(
        [issue.code for issue in result.issues],
        ["size_mismatch", "hash_mismatch"],
    )
```

- [ ] **Step 2: Run tests to verify import failure**

```bash
/bin/python3.10 -m unittest tests.test_v1_verify -v
```

Expected: import ERROR because `v1_verify.py` does not exist.

- [ ] **Step 3: Implement result types and stable hashing**

```python
ISSUE_CODE_RANK = {
    code: rank
    for rank, code in enumerate((
        "root_missing",
        "root_not_directory",
        "path_escape",
        "missing_file",
        "not_regular_file",
        "read_error",
        "file_changed_during_read",
        "size_mismatch",
        "hash_mismatch",
    ))
}


@dataclass(frozen=True)
class VerificationIssue:
    code: str
    path: str | None
    operation: str | None = None
    error_kind: str | None = None
    expected_size_bytes: int | None = None
    actual_size_bytes: int | None = None
    expected_sha256: str | None = None
    actual_sha256: str | None = None

    def to_dict(self) -> dict[str, Any]:
        result = {"code": self.code, "path": self.path}
        for field in fields(self)[2:]:
            value = getattr(self, field.name)
            if value is not None:
                result[field.name] = value
        return result


@dataclass(frozen=True)
class VerificationResult:
    declared_count: int
    checked_count: int
    matching_count: int
    issues: tuple[VerificationIssue, ...]

    @property
    def ok(self) -> bool:
        return not self.issues and self.declared_count == self.checked_count == self.matching_count
```

Add `to_dict()` with exactly the four design fields. Implement one `_verify_files(root, declared_files)` engine used by artifact and analysis verification. Resolve root once, reject root failures, resolve each target under root, require a regular file, hash 1 MiB chunks, count stable mismatches as checked, and sort issues by `(path is not None, path or "", ISSUE_CODE_RANK[code])`.

Construct issues through a private factory that checks the code against `ISSUE_CODE_RANK` and permits only `operation/error_kind` for `read_error`, size fields for `size_mismatch`, hash fields for `hash_mismatch`, and no detail fields for every other tag. Tests must reject or make unreachable every invalid tag/detail combination.

- [ ] **Step 4: Export verifier API**

Export `VerificationIssue`, `VerificationResult`, `verify_artifact_root`, and `verify_analysis_root` through `agenteconomy_v2.baselines.__all__`.

- [ ] **Step 5: Run verifier tests on both Python versions**

```bash
/bin/python3.10 -m unittest tests.test_v1_verify -v
/opt/conda/bin/python3.12 -m unittest tests.test_v1_verify -v
```

Expected: all Task 5 tests pass.

- [ ] **Step 6: Commit checkpoint, only with explicit authorization**

```bash
git add agenteconomy_v2/baselines tests/test_v1_verify.py
git commit -m "feat: verify frozen V1 files read-only"
```

---

### Task 6: Harden I/O Errors and Concurrent-Change Detection

**Files:**
- Modify: `agenteconomy_v2/baselines/v1_verify.py`
- Modify: `tests/test_v1_verify.py`

- [ ] **Step 1: Write failing normalized-I/O and race tests**

Patch `Path.resolve`, root/file stat, open, handle read, `os.fstat`, and final pathname stat to raise `PermissionError`, `OSError(errno.ELOOP, ...)`, and generic `OSError`. Assert exact `operation` and `error_kind` with no OS message or absolute root.

Inject pre/post stat results for inode replacement, file-type change, size, `mtime_ns`, `ctime_ns`, pathname disappearance/replacement, and byte-count mismatch. Every case emits one `file_changed_during_read`, zero checked/matching counts, and no size/hash mismatch. Add a deliberately shuffled multi-file case to pin issue ordering.

- [ ] **Step 2: Run tests and verify failures**

```bash
/bin/python3.10 -m unittest tests.test_v1_verify -v
```

Expected: normalized-error and file-change cases fail.

- [ ] **Step 3: Implement stable-read fingerprints**

```python
@dataclass(frozen=True)
class _Fingerprint:
    device: int
    inode: int
    mode: int
    size: int
    mtime_ns: int
    ctime_ns: int

    @classmethod
    def from_stat(cls, value: os.stat_result) -> "_Fingerprint":
        return cls(
            device=value.st_dev,
            inode=value.st_ino,
            mode=stat.S_IFMT(value.st_mode),
            size=value.st_size,
            mtime_ns=value.st_mtime_ns,
            ctime_ns=value.st_ctime_ns,
        )


def _error_kind(exc: OSError) -> str:
    if exc.errno in {errno.EACCES, errno.EPERM}:
        return "permission_denied"
    if exc.errno == errno.ELOOP:
        return "symlink_loop"
    return "io_error"
```

Open in binary mode, fingerprint the opened descriptor before/after hashing, count bytes, then stat the final pathname and compare device/inode/type. Any fingerprint, identity, existence, or byte-count change returns one file-changed issue before mismatch comparison. Map each call site to the design's closed operation enum. A root failure stops that component; a file failure continues to collect other file issues.

- [ ] **Step 4: Prove verification is read-only**

Snapshot fixture bytes, mode, size, and `mtime_ns`; run both verification functions; assert the snapshot is identical. Exclude atime because reading may update it.

- [ ] **Step 5: Run verifier tests on both Python versions**

```bash
/bin/python3.10 -m unittest tests.test_v1_verify -v
/opt/conda/bin/python3.12 -m unittest tests.test_v1_verify -v
```

Expected: all tests pass with identical issue order.

- [ ] **Step 6: Commit checkpoint, only with explicit authorization**

```bash
git add agenteconomy_v2/baselines/v1_verify.py tests/test_v1_verify.py
git commit -m "fix: fail closed on unstable baseline reads"
```

---

### Task 7: Add the Machine-Readable Verification CLI

**Files:**
- Create: `agenteconomy_v2/baselines/__main__.py`
- Modify: `tests/test_v1_verify.py`

- [ ] **Step 1: Write failing CLI contract tests**

Invoke `main([...])` with captured stdout/stderr for artifact-only success, complete success, artifact failure/source success, artifact success/source failure, both failures, invalid manifest, and missing required argument. Assert both requested checks run, canonical JSON, status/scope/result fields, and exit codes 0/1/2.

```python
def test_artifact_only_success_is_not_complete_success(self):
    code, report = self.invoke_cli(
        "verify",
        "--manifest", str(self.manifest_path),
        "--artifact-root", str(self.artifact_root),
    )
    self.assertEqual(code, 0)
    self.assertEqual(report["verification_scope"], "artifact_only")
    self.assertEqual(report["artifact_status"], "ok")
    self.assertEqual(report["analysis_status"], "not_requested")
    self.assertEqual(report["overall_status"], "artifact_only_ok")
    self.assertIsNone(report["analysis_result"])
```

- [ ] **Step 2: Run tests to verify import failure**

```bash
/bin/python3.10 -m unittest tests.test_v1_verify.V1BaselineCliTest -v
```

Expected: import ERROR because `agenteconomy_v2.baselines.__main__` does not exist.

- [ ] **Step 3: Implement canonical JSON output and statuses**

Subclass `argparse.ArgumentParser` so `error()` raises private `UsageError`. The parser has positional `verify`, required `--manifest`/`--artifact-root`, optional `--source-root`, and no mutation command.

```python
def _write_json(payload: dict[str, Any]) -> None:
    sys.stdout.write(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n"
    )


def main(argv: Sequence[str] | None = None) -> int:
    try:
        args = _parser().parse_args(argv)
    except UsageError as exc:
        _write_json({
            "report_schema_version": 1,
            "overall_status": "invalid_request",
            "error_code": "usage_error",
        })
        print(str(exc), file=sys.stderr)
        return 2
    try:
        manifest = load_v1_baseline(args.manifest)
    except ManifestValidationError as exc:
        _write_json({
            "report_schema_version": 1,
            "overall_status": "invalid_request",
            "error_code": "invalid_manifest",
        })
        print(str(exc), file=sys.stderr)
        return 2
    artifact_result = verify_artifact_root(manifest, args.artifact_root)
    analysis_result = (
        verify_analysis_root(manifest, args.source_root)
        if args.source_root is not None
        else None
    )
    complete = analysis_result is not None
    ok = artifact_result.ok and (analysis_result is None or analysis_result.ok)
    report = {
        "report_schema_version": 1,
        "baseline_id": manifest.baseline_id,
        "verification_scope": "complete" if complete else "artifact_only",
        "artifact_status": "ok" if artifact_result.ok else "failed",
        "analysis_status": (
            "not_requested" if analysis_result is None
            else ("ok" if analysis_result.ok else "failed")
        ),
        "overall_status": (
            ("complete_ok" if complete else "artifact_only_ok") if ok else "failed"
        ),
        "artifact_result": artifact_result.to_dict(),
        "analysis_result": None if analysis_result is None else analysis_result.to_dict(),
    }
    _write_json(report)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 4: Add real module invocation coverage**

Run `subprocess.run([sys.executable, "-m", "agenteconomy_v2.baselines", ...], capture_output=True, text=True, check=False)` against temporary roots. Assert exactly one JSON line on stdout, empty stderr for success, and the correct exit code.

- [ ] **Step 5: Run CLI tests on both Python versions**

```bash
/bin/python3.10 -m unittest tests.test_v1_verify.V1BaselineCliTest -v
/opt/conda/bin/python3.12 -m unittest tests.test_v1_verify.V1BaselineCliTest -v
```

Expected: all CLI tests pass.

- [ ] **Step 6: Commit checkpoint, only with explicit authorization**

```bash
git add agenteconomy_v2/baselines/__main__.py tests/test_v1_verify.py
git commit -m "feat: add V1 baseline verification CLI"
```

---

### Task 8: Integrate Documentation and Run Full Regression Verification

**Files:**
- Modify: `README.md`
- Modify: `tests/test_v1_manifest.py`
- Modify: `tests/test_v1_verify.py`

- [ ] **Step 1: Document the repository-level boundary**

Append:

```markdown
## V1 Regression Baseline

`v1_regression_baseline/manifest.json` freezes five historical V1 runs for artifact-integrity and post-hoc-analysis comparison. It does not claim run reproducibility or require V2 to retain every V1 mechanism.

Run artifact-only or complete verification using `v1_regression_baseline/README.md`. Verification never modifies the V1 repository or output root.
```

- [ ] **Step 2: Add final API/no-write assertions**

Test all expected public exports, import-time absence of filesystem access, absence of the private builder from public API, absence of CLI mutation commands, and unchanged copied fixtures after verification.

- [ ] **Step 3: Run the full V2 suite on Python 3.10**

```bash
/bin/python3.10 -m unittest discover -s tests -v
```

Expected: the existing 36 kernel tests plus every baseline test pass with zero failures.

- [ ] **Step 4: Run the full V2 suite on Python 3.12**

```bash
/opt/conda/bin/python3.12 -m unittest discover -s tests -v
```

Expected: the same total passes with zero failures.

- [ ] **Step 5: Verify the real frozen roots**

```bash
/bin/python3.10 -m agenteconomy_v2.baselines verify --manifest v1_regression_baseline/manifest.json --artifact-root /home/dataset-assist-0/xiaxu/code/AgentEconomy/output --source-root /home/dataset-assist-0/xiaxu/code/AgentEconomy
```

Expected: exit 0; complete/ok/ok/complete_ok; artifact `325/325/325`; analysis/formula `6/6/6`.

- [ ] **Step 6: Re-run V1 compatibility and accounting suites**

Run from `/home/dataset-assist-0/xiaxu/code/AgentEconomy`:

```bash
.venv/bin/python -m unittest tests.test_simulation_config tests.test_accounting_invariants tests.test_init_calibration -v
.venv/bin/python -m unittest tests.test_simulator_accounting_invariants -v
git status --porcelain=v1
```

Expected: `11/11` basic compatibility tests and `27/27` simulator-accounting tests pass, followed by empty V1 status output.

- [ ] **Step 7: Scan the final change set**

```bash
git status --short
git diff --check
git -C /home/dataset-assist-0/xiaxu/code/AgentEconomy status --porcelain=v1
```

Expected: only Phase 0 V2 files, no whitespace errors, no V1 tracked changes.

- [ ] **Step 8: Request final code review**

Invoke `superpowers:requesting-code-review` against the approved design and this plan. Resolve each Critical or Important finding with a fresh failing test before implementation changes, then rerun Steps 3-7.

- [ ] **Step 9: Commit checkpoint, only with explicit authorization**

```bash
git add README.md agenteconomy_v2/baselines tools/_freeze_v1_regression_baseline.py v1_regression_baseline tests/test_v1_manifest.py tests/test_v1_verify.py
git commit -m "feat: add verified V1 regression baseline"
```

Do not push as part of this plan.

---

## Self-Review Checklist

- Phase 0 only: no `ExperimentSpec`, registry, ledger, market, or synthetic-economy implementation.
- V1 remains unchanged and independently runnable.
- The baseline does not imply migration of all V1 mechanisms.
- One authoritative manifest; README and builder are non-authoritative.
- Explicit five-run inventory; no latest-run discovery.
- Runtime provenance stays unknown; formula-reference hashes do not impersonate runtime provenance.
- All 12 calibration metrics, regularities, accounting values, and limitations are pinned.
- Strict loader rejects unknown/missing fields, invalid paths, non-finite values, and inconsistent aggregates.
- Verifier is read-only, relocatable, deterministic, and detects unstable reads.
- CLI distinguishes artifact-only success from complete success and has no mutation command.
- Python 3.10/3.12, real-root verification, V1 regression, and independent review are required before completion.
