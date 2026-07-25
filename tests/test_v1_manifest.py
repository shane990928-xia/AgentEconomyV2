import copy
import hashlib
import io
import json
import os
import py_compile
import re
import statistics
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from dataclasses import FrozenInstanceError
from pathlib import Path
from unittest import mock

from agenteconomy_v2.baselines import (
    DeclaredFile,
    ManifestValidationError,
    V1BaselineManifest,
    load_v1_baseline,
    validate_v1_baseline,
)
from agenteconomy_v2.baselines.v1_manifest import _finite_number
from tools import _freeze_v1_regression_baseline as baseline_builder


REPO_ROOT = Path(__file__).parents[1]
BASELINE_PATH = REPO_ROOT / "v1_regression_baseline" / "manifest.json"


def _assert_frozen_manifest_digest(path):
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
    expected = "65186ec7a765ca63958126add7e577ee4252809e3b619877ffb78ca0c4fd3447"
    if actual != expected:
        raise AssertionError(
            f"frozen V1 manifest digest mismatch: expected {expected}, got {actual}"
        )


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

CALIBRATION_DEFINITION_ROWS = (
    (
        "u_volatility",
        ["labor_market.unemployment_rate"],
        "all",
        "percentage_points",
        "linear_detrended_population_std_pp",
        "measurement_months_13_60",
        48,
        48,
        48,
        None,
        1.3,
        0.6,
        True,
        "Unemployment cyclical std (pp)",
    ),
    (
        "infl_persistence",
        ["macro.inflation_rate"],
        "all",
        "correlation",
        "ac1_after_nan_filter",
        "measurement_months_13_60",
        48,
        48,
        47,
        None,
        0.6,
        0.25,
        False,
        "Inflation AC(1) - monthly (high-freq)",
    ),
    (
        "infl_persistence_lf",
        ["macro.inflation_rate"],
        "all",
        "correlation",
        "ma3_then_ac1_after_nan_filter",
        "measurement_months_13_60",
        48,
        46,
        45,
        None,
        0.6,
        0.25,
        True,
        "Inflation AC(1) - 3mo-MA (freq-comparable)",
    ),
    (
        "output_persistence",
        ["macro.real_gdp"],
        "all",
        "correlation",
        "log_level_detrended_ac1",
        "measurement_months_13_60",
        48,
        48,
        47,
        None,
        0.3,
        0.3,
        True,
        "Real-GDP cyclical AC(1) (detrended level)",
    ),
    (
        "cons_rel_volatility",
        [
            "macro.gdp_comprehensive.expenditure_components.consumption.total",
            "macro.real_gdp",
        ],
        "all",
        "ratio",
        "log_growth_population_std_ratio",
        "measurement_months_13_60",
        48,
        47,
        47,
        None,
        0.6,
        0.25,
        True,
        "Consumption vol / output vol (<1)",
    ),
    (
        "inv_rel_volatility",
        [
            "macro.gdp_comprehensive.expenditure_components.investment.total_investment",
            "macro.gdp_comprehensive.expenditure_components.investment.inventory_investment",
            "macro.real_gdp",
        ],
        "primary_then_fallback",
        "ratio",
        "level_difference_population_std_ratio",
        "measurement_months_13_60",
        48,
        47,
        47,
        None,
        3.0,
        1.5,
        True,
        "Investment vol / output vol (>1)",
    ),
    (
        "firm_revenue_skew",
        ["details.firm_financials.*.monthly_income"],
        "all",
        "standardized_skewness",
        "population_third_standardized_moment",
        "final_measurement_month_60",
        1,
        None,
        66,
        66,
        2.5,
        1.5,
        True,
        "Firm revenue right-skew (>0 heavy tail)",
    ),
    (
        "income_gini",
        ["household.by_household.*.income.total"],
        "all",
        "gini_coefficient",
        "nonnegative_gini",
        "final_measurement_month_60",
        1,
        None,
        50,
        50,
        0.39,
        0.06,
        True,
        "Household income Gini",
    ),
    (
        "wealth_gini",
        ["household.by_household.*.balance"],
        "all",
        "gini_coefficient",
        "nonnegative_gini",
        "final_measurement_month_60",
        1,
        None,
        46,
        50,
        0.85,
        0.10,
        True,
        "Household wealth Gini",
    ),
    (
        "mpc",
        [
            "household.by_household.*.income.total",
            "household.by_household.*.consumption.total",
        ],
        "all",
        "currency_per_currency",
        "ols_consumption_on_income_slope",
        "final_measurement_month_60",
        1,
        None,
        48,
        50,
        0.40,
        0.20,
        True,
        "Marginal propensity to consume (0,1)",
    ),
    (
        "u_mean",
        ["labor_market.unemployment_rate"],
        "all",
        "fraction",
        "nanmean",
        "measurement_months_13_60",
        48,
        48,
        48,
        None,
        0.05,
        0.02,
        False,
        "Unemployment level",
    ),
    (
        "labor_share",
        ["macro.labor_share"],
        "all",
        "fraction",
        "nanmean",
        "measurement_months_13_60",
        48,
        48,
        48,
        None,
        0.58,
        0.04,
        False,
        "Labor share (comp/GDP)",
    ),
)

CALIBRATION_DEFINITION_FIELDS = (
    "id",
    "source_paths",
    "source_path_policy",
    "unit",
    "transform",
    "window",
    "source_snapshots",
    "derived_observations",
    "estimation_observations",
    "expected_entities",
    "target",
    "tolerance",
    "scored",
    "note",
)

EXPECTED_CALIBRATION_DEFINITIONS = tuple(
    dict(zip(CALIBRATION_DEFINITION_FIELDS, row))
    for row in CALIBRATION_DEFINITION_ROWS
)

ACCOUNTING_FIELDS = (
    "formal_records_checked",
    "invariant_ok_records",
    "error_count",
    "warning_count",
    "cash_conservation_ok_records",
    "max_abs_exp_vs_prod",
    "max_abs_exp_vs_income",
    "max_abs_prod_vs_income",
    "max_abs_department_flow_residual",
    "max_abs_cash_drift",
    "max_relative_cash_drift",
)


def load_raw_manifest():
    return copy.deepcopy(json.loads(BASELINE_PATH.read_text(encoding="utf-8")))


def write_manifest(directory, manifest, name="manifest.json"):
    path = Path(directory) / name
    path.write_text(
        json.dumps(
            manifest,
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
            allow_nan=False,
        )
        + "\n",
        encoding="utf-8",
    )
    return path


def load_mutation(mutate):
    manifest = load_raw_manifest()
    mutate(manifest)
    with tempfile.TemporaryDirectory() as temporary_directory:
        return load_v1_baseline(write_manifest(temporary_directory, manifest))


def load_raw_json(text):
    with tempfile.TemporaryDirectory() as temporary_directory:
        path = Path(temporary_directory) / "manifest.json"
        path.write_text(text, encoding="utf-8")
        return load_v1_baseline(path)


class V1ManifestLoadingTest(unittest.TestCase):
    def assertMutationRejected(self, mutate, context_path):
        with self.assertRaisesRegex(
            ManifestValidationError,
            re.escape(context_path),
        ):
            load_mutation(mutate)

    def test_valid_manifest_loads_into_public_frozen_wrapper(self):
        manifest = load_v1_baseline(BASELINE_PATH)

        self.assertIsInstance(manifest, V1BaselineManifest)
        self.assertEqual(manifest.baseline_id, "v1-calibgrid-ls035-20260627")
        self.assertEqual(len(manifest.analysis_files), 6)
        self.assertEqual(len(manifest.artifact_files), 325)
        self.assertTrue(
            all(isinstance(item, DeclaredFile) for item in manifest.analysis_files)
        )
        with self.assertRaises(FrozenInstanceError):
            manifest.artifact_files = ()
        self.assertIsNone(validate_v1_baseline(manifest))

    def test_public_exports_are_explicit(self):
        import agenteconomy_v2.baselines as baselines

        self.assertEqual(
            baselines.__all__,
            [
                "DeclaredFile",
                "ManifestValidationError",
                "V1BaselineManifest",
                "VerificationIssue",
                "VerificationResult",
                "load_v1_baseline",
                "validate_v1_baseline",
                "verify_analysis_root",
                "verify_artifact_root",
            ],
        )

    def test_public_package_import_does_not_access_the_filesystem(self):
        probe = r'''
import builtins
import importlib
import os
from pathlib import Path
import sys

import agenteconomy_v2
import agenteconomy_v2.baselines.v1_manifest
import agenteconomy_v2.baselines.v1_verify

package_name = "agenteconomy_v2.baselines"
for module_name in tuple(sys.modules):
    if module_name == package_name or module_name.startswith(package_name + "."):
        sys.modules.pop(module_name)
if hasattr(agenteconomy_v2, "baselines"):
    del agenteconomy_v2.baselines

def reject_filesystem_access(*args, **kwargs):
    raise AssertionError("public package import accessed the filesystem")

builtins.open = reject_filesystem_access
os.open = reject_filesystem_access
os.stat = reject_filesystem_access
os.lstat = reject_filesystem_access
for name in (
    "open",
    "stat",
    "lstat",
    "resolve",
    "exists",
    "is_file",
    "is_dir",
    "read_bytes",
    "read_text",
    "write_bytes",
    "write_text",
    "iterdir",
    "glob",
    "rglob",
):
    setattr(Path, name, reject_filesystem_access)

baselines = importlib.import_module("agenteconomy_v2.baselines")
assert baselines.__name__ == "agenteconomy_v2.baselines"
'''
        completed = subprocess.run(
            [sys.executable, "-c", probe],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )

        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout, "")
        self.assertEqual(completed.stderr, "")

    def test_private_builder_and_refresh_apis_are_not_public(self):
        import agenteconomy_v2.baselines as baselines

        private_names = (
            "build_manifest",
            "refresh_v1_baseline",
            "regenerate_v1_baseline",
            "_freeze_v1_regression_baseline",
        )
        for name in private_names:
            with self.subTest(name=name):
                self.assertNotIn(name, baselines.__all__)
                self.assertFalse(hasattr(baselines, name))

    def test_frozen_wrapper_data_remains_mutable_and_requires_revalidation(self):
        manifest = load_v1_baseline(BASELINE_PATH)
        manifest.data["analysis_provenance"]["code_dirty"] = True

        with self.assertRaisesRegex(
            ManifestValidationError,
            re.escape("$.analysis_provenance.code_dirty"),
        ):
            validate_v1_baseline(manifest)

    def test_validate_rejects_a_second_input_model(self):
        with self.assertRaisesRegex(
            TypeError,
            "V1BaselineManifest",
        ):
            validate_v1_baseline(load_raw_manifest())

    def test_json_non_finite_constants_are_rejected(self):
        for constant in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(constant=constant):
                with tempfile.TemporaryDirectory() as temporary_directory:
                    path = Path(temporary_directory) / "manifest.json"
                    path.write_text(
                        '{"schema_version": ' + constant + "}", encoding="utf-8"
                    )
                    with self.assertRaisesRegex(
                        ManifestValidationError,
                        "invalid manifest: non-finite JSON constant",
                    ):
                        load_v1_baseline(path)

    def test_duplicate_top_level_json_member_is_rejected(self):
        text = BASELINE_PATH.read_text(encoding="utf-8").replace(
            '  "schema_version": 1\n',
            '  "schema_version": 0,\n  "schema_version": 1\n',
            1,
        )

        with self.assertRaises(ManifestValidationError) as raised:
            load_raw_json(text)

        self.assertEqual(
            str(raised.exception), "invalid manifest: duplicate JSON member"
        )

    def test_duplicate_nested_json_member_is_rejected(self):
        text = BASELINE_PATH.read_text(encoding="utf-8").replace(
            '      "status": "unknown",',
            '      "status": "unknown",\n      "status": "unknown",',
            1,
        )

        with self.assertRaises(ManifestValidationError) as raised:
            load_raw_json(text)

        self.assertEqual(
            str(raised.exception), "invalid manifest: duplicate JSON member"
        )

    def test_oversized_json_integer_error_is_normalized(self):
        text = '{"schema_version": ' + ("1" * 5000) + "}"

        with self.assertRaises(ManifestValidationError) as raised:
            load_raw_json(text)

        self.assertEqual(str(raised.exception), "invalid manifest: ValueError")

    def test_deep_json_nesting_error_is_normalized(self):
        text = ("[" * 10000) + "0" + ("]" * 10000)

        with self.assertRaises(ManifestValidationError) as raised:
            load_raw_json(text)

        self.assertEqual(str(raised.exception), "invalid manifest: RecursionError")

    def test_file_read_errors_are_normalized_without_os_details(self):
        path = Path("definitely-missing-v1-manifest.json")

        with self.assertRaises(ManifestValidationError) as raised:
            load_v1_baseline(path)

        self.assertEqual(str(raised.exception), "invalid manifest: FileNotFoundError")
        self.assertNotIn(str(path), str(raised.exception))

    def test_nul_manifest_path_is_normalized_without_input_or_os_details(self):
        path = "secret\0manifest.json"

        with self.assertRaises(ManifestValidationError) as raised:
            load_v1_baseline(path)

        message = str(raised.exception)
        self.assertEqual(message, "invalid manifest: ValueError")
        self.assertNotIn("secret", message)
        self.assertNotIn("\0", message)
        self.assertNotIn("embedded null byte", message)

    def test_unicode_decode_errors_are_normalized(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "manifest.json"
            path.write_bytes(b"\xff")

            with self.assertRaises(ManifestValidationError) as raised:
                load_v1_baseline(path)

        self.assertEqual(str(raised.exception), "invalid manifest: UnicodeDecodeError")

    def test_malformed_json_errors_are_normalized(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "manifest.json"
            path.write_text("{", encoding="utf-8")

            with self.assertRaises(ManifestValidationError) as raised:
                load_v1_baseline(path)

        self.assertEqual(str(raised.exception), "invalid manifest: JSONDecodeError")
        self.assertNotIn("{", str(raised.exception))

    def test_missing_and_unknown_top_level_fields_are_rejected(self):
        self.assertMutationRejected(
            lambda data: data.pop("claim_scope"),
            "$.claim_scope",
        )
        self.assertMutationRejected(
            lambda data: data.__setitem__("unexpected", None),
            "$: unexpected fields",
        )

    def test_unknown_member_name_is_not_interpolated_into_error(self):
        hostile_key = "/secret/test\nINJECT"

        with self.assertRaises(ManifestValidationError) as raised:
            load_mutation(lambda data: data.__setitem__(hostile_key, None))

        self.assertEqual(str(raised.exception), "$: unexpected fields")
        self.assertNotIn(hostile_key, str(raised.exception))

    def test_schema_version_must_be_the_supported_integer(self):
        for value in (2, True, "1"):
            with self.subTest(value=value):
                self.assertMutationRejected(
                    lambda data, value=value: data.__setitem__("schema_version", value),
                    "$.schema_version",
                )

    def test_frozen_top_level_literals_are_enforced(self):
        mutations = (
            ("baseline_id", "another-baseline"),
            ("claim_scope", "run_reproducibility"),
            ("run_level_reproducibility", True),
            ("artifact_root_layout", "another_layout"),
        )
        for field, value in mutations:
            with self.subTest(field=field):
                self.assertMutationRejected(
                    lambda data, field=field, value=value: data.__setitem__(field, value),
                    f"$.{field}",
                )

    def test_runtime_provenance_requires_exact_fields(self):
        self.assertMutationRejected(
            lambda data: data["runtime_provenance"].pop("runtime_config"),
            "$.runtime_provenance.runtime_config",
        )
        self.assertMutationRejected(
            lambda data: data["runtime_provenance"].__setitem__("extra", None),
            "$.runtime_provenance: unexpected fields",
        )
        self.assertMutationRejected(
            lambda data: data["runtime_provenance"]["runtime_commit"].pop("reason"),
            "$.runtime_provenance.runtime_commit.reason",
        )
        self.assertMutationRejected(
            lambda data: data["runtime_provenance"]["runtime_commit"].__setitem__(
                "extra", None
            ),
            "$.runtime_provenance.runtime_commit: unexpected fields",
        )

    def test_known_runtime_provenance_shape_is_structurally_valid_but_not_frozen(self):
        def use_known_shape(data):
            data["runtime_provenance"]["runtime_commit"] = {
                "status": "known",
                "value": "runtime-commit-label",
                "reason": None,
            }

        with self.assertRaises(ManifestValidationError) as raised:
            load_mutation(use_known_shape)

        message = str(raised.exception)
        self.assertIn("$.runtime_provenance.runtime_commit.status", message)
        self.assertIn("frozen", message)
        self.assertNotIn("invalid tagged union", message)

    def test_runtime_provenance_rejects_invalid_tags_and_combinations(self):
        mutations = (
            (
                "status",
                lambda record: record.__setitem__("status", "missing"),
            ),
            (
                "value",
                lambda record: record.__setitem__("value", "unexpected"),
            ),
            (
                "reason",
                lambda record: record.__setitem__("reason", ""),
            ),
            (
                "value",
                lambda record: record.update(
                    {"status": "known", "value": "", "reason": None}
                ),
            ),
            (
                "reason",
                lambda record: record.update(
                    {"status": "known", "value": "known", "reason": "why"}
                ),
            ),
        )
        for field, mutate_record in mutations:
            with self.subTest(field=field, mutation=repr(mutate_record)):
                self.assertMutationRejected(
                    lambda data, mutate_record=mutate_record: mutate_record(
                        data["runtime_provenance"]["runtime_commit"]
                    ),
                    f"$.runtime_provenance.runtime_commit.{field}",
                )

    def test_frozen_runtime_provenance_status_and_reasons_are_enforced(self):
        expected_reasons = {
            "runtime_commit": (
                "run directories created on 2026-06-27 contain no embedded commit "
                "metadata"
            ),
            "runtime_config": (
                "run directories created on 2026-06-27 contain no embedded "
                "configuration metadata"
            ),
        }
        for field, expected_reason in expected_reasons.items():
            with self.subTest(field=field, part="reason"):
                self.assertEqual(
                    load_raw_manifest()["runtime_provenance"][field]["reason"],
                    expected_reason,
                )
                self.assertMutationRejected(
                    lambda data, field=field: data["runtime_provenance"][field].__setitem__(
                        "reason", "another non-empty reason"
                    ),
                    f"$.runtime_provenance.{field}.reason",
                )

    def test_analysis_provenance_requires_exact_frozen_header(self):
        mutations = (
            ("commit", "0" * 40),
            ("code_dirty", True),
            ("source_root_layout", "repository_root"),
        )
        for field, value in mutations:
            with self.subTest(field=field):
                self.assertMutationRejected(
                    lambda data, field=field, value=value: data[
                        "analysis_provenance"
                    ].__setitem__(field, value),
                    f"$.analysis_provenance.{field}",
                )

    def test_analysis_provenance_requires_exact_fields(self):
        self.assertMutationRejected(
            lambda data: data["analysis_provenance"].pop("commit"),
            "$.analysis_provenance.commit",
        )
        self.assertMutationRejected(
            lambda data: data["analysis_provenance"].__setitem__("extra", None),
            "$.analysis_provenance: unexpected fields",
        )

    def test_analysis_commit_and_hash_syntax_are_strict(self):
        for commit in ("A" * 40, "0" * 39, "g" * 40):
            with self.subTest(commit=commit):
                self.assertMutationRejected(
                    lambda data, commit=commit: data["analysis_provenance"].__setitem__(
                        "commit", commit
                    ),
                    "$.analysis_provenance.commit",
                )
        for sha256 in ("A" * 64, "0" * 63, "g" * 64):
            with self.subTest(sha256=sha256):
                self.assertMutationRejected(
                    lambda data, sha256=sha256: data["analysis_provenance"][
                        "sources"
                    ][0].__setitem__("sha256", sha256),
                    "$.analysis_provenance.sources[0].sha256",
                )

    def test_source_records_require_exact_fields(self):
        self.assertMutationRejected(
            lambda data: data["analysis_provenance"]["sources"][0].pop("role"),
            "$.analysis_provenance.sources[0].role",
        )
        self.assertMutationRejected(
            lambda data: data["analysis_provenance"]["sources"][0].__setitem__(
                "extra", None
            ),
            "$.analysis_provenance.sources[0]: unexpected fields",
        )

    def test_sources_reject_missing_unknown_duplicate_and_reordered_ids(self):
        self.assertMutationRejected(
            lambda data: data["analysis_provenance"]["sources"].pop(),
            "$.analysis_provenance.sources",
        )
        self.assertMutationRejected(
            lambda data: data["analysis_provenance"]["sources"][0].__setitem__(
                "id", "unknown_source"
            ),
            "$.analysis_provenance.sources[0].id",
        )
        self.assertMutationRejected(
            lambda data: data["analysis_provenance"]["sources"][1].__setitem__(
                "id", "accounting_invariants"
            ),
            "$.analysis_provenance.sources[1].id",
        )

        def reorder(data):
            sources = data["analysis_provenance"]["sources"]
            sources[0], sources[1] = sources[1], sources[0]

        self.assertMutationRejected(reorder, "$.analysis_provenance.sources[0].id")

    def test_sources_reject_wrong_frozen_role_path_size_and_hash(self):
        mutations = (
            ("role", "post_hoc_analysis"),
            ("path", "tools/accounting_invariants.py"),
            ("size_bytes", 37395),
            ("sha256", "0" * 64),
        )
        for field, value in mutations:
            with self.subTest(field=field):
                self.assertMutationRejected(
                    lambda data, field=field, value=value: data["analysis_provenance"][
                        "sources"
                    ][0].__setitem__(field, value),
                    f"$.analysis_provenance.sources[0].{field}",
                )

    def test_source_size_rejects_boolean_and_negative_integers(self):
        for value in (True, -1):
            with self.subTest(value=value):
                self.assertMutationRejected(
                    lambda data, value=value: data["analysis_provenance"]["sources"][
                        0
                    ].__setitem__("size_bytes", value),
                    "$.analysis_provenance.sources[0].size_bytes",
                )

    def test_finite_number_accepts_arbitrarily_large_python_integer(self):
        value = 10**1000

        self.assertIs(_finite_number(value, "$.value"), value)


class V1ManifestArtifactValidationTest(unittest.TestCase):
    def assertMutationRejected(self, mutate, context_path, detail=None):
        with self.assertRaises(ManifestValidationError) as raised:
            load_mutation(mutate)

        message = str(raised.exception)
        self.assertIn(context_path, message)
        if detail is not None:
            self.assertIn(detail, message)
        return message

    @staticmethod
    def _set_artifact_basename(artifact, basename):
        prefix, _separator, _old_basename = artifact["path"].rpartition("/")
        artifact["path"] = f"{prefix}/{basename}"

    def test_runs_must_be_an_array_of_exactly_five_records(self):
        mutations = (
            lambda data: data.__setitem__("runs", {}),
            lambda data: data["runs"].pop(),
            lambda data: data["runs"].append(copy.deepcopy(data["runs"][-1])),
        )
        for mutate in mutations:
            with self.subTest(mutate=repr(mutate)):
                self.assertMutationRejected(mutate, "$.runs")

    def test_run_records_require_exact_fields_without_leaking_unknown_keys(self):
        self.assertMutationRejected(
            lambda data: data["runs"][0].pop("seed_source"),
            "$.runs[0].seed_source",
        )
        hostile_key = "/private/run\nINJECT"
        message = self.assertMutationRejected(
            lambda data: data["runs"][0].__setitem__(hostile_key, None),
            "$.runs[0]: unexpected fields",
        )
        self.assertNotIn(hostile_key, message)

    def test_duplicate_run_identity_fields_are_rejected_as_duplicates(self):
        mutations = (
            ("seed", lambda data: data["runs"][1].__setitem__("seed", 12345)),
            (
                "run_id",
                lambda data: data["runs"][1].__setitem__(
                    "run_id", data["runs"][0]["run_id"]
                ),
            ),
            (
                "artifact_prefix",
                lambda data: data["runs"][1].__setitem__(
                    "artifact_prefix", data["runs"][0]["artifact_prefix"]
                ),
            ),
        )
        for field, mutate in mutations:
            with self.subTest(field=field):
                self.assertMutationRejected(
                    mutate,
                    f"$.runs[1].{field}",
                    "duplicate",
                )

    def test_runs_require_canonical_order(self):
        def swap_first_two_runs(data):
            data["runs"][0], data["runs"][1] = data["runs"][1], data["runs"][0]

        self.assertMutationRejected(swap_first_two_runs, "$.runs[0]")

    def test_run_identity_and_seed_source_are_frozen(self):
        mutations = (
            ("seed", 54321),
            ("run_id", "20260627_999999"),
            ("artifact_prefix", "calibgrid_54321_ls035/run_20260627_999999"),
            ("seed_source", "runtime_configuration"),
        )
        for field, value in mutations:
            with self.subTest(field=field):
                self.assertMutationRejected(
                    lambda data, field=field, value=value: data["runs"][0].__setitem__(
                        field, value
                    ),
                    f"$.runs[0].{field}",
                )

    def test_seed_rejects_boolean(self):
        self.assertMutationRejected(
            lambda data: data["runs"][0].__setitem__("seed", True),
            "$.runs[0].seed",
            "integer",
        )

    def test_results_must_remain_an_object(self):
        self.assertMutationRejected(
            lambda data: data["runs"][0].__setitem__("results", []),
            "$.runs[0].results",
            "object",
        )

    def test_run_record_counters_are_exact_non_boolean_integers(self):
        cases = (
            ("formal_records", 59),
            ("preheat_records", 3),
            ("stage_event_logs", 0),
            ("formal_records", True),
            ("preheat_records", False),
            ("stage_event_logs", True),
        )
        for field, value in cases:
            with self.subTest(field=field, value=value):
                self.assertMutationRejected(
                    lambda data, field=field, value=value: data["runs"][0].__setitem__(
                        field, value
                    ),
                    f"$.runs[0].{field}",
                )

    def test_artifacts_must_be_an_array_of_exactly_65_records(self):
        mutations = (
            lambda data: data["runs"][0].__setitem__("artifacts", {}),
            lambda data: data["runs"][0]["artifacts"].pop(),
            lambda data: data["runs"][0]["artifacts"].append(
                copy.deepcopy(data["runs"][0]["artifacts"][-1])
            ),
        )
        for mutate in mutations:
            with self.subTest(mutate=repr(mutate)):
                self.assertMutationRejected(mutate, "$.runs[0].artifacts")

    def test_artifact_records_require_exact_fields_without_leaking_unknown_keys(self):
        self.assertMutationRejected(
            lambda data: data["runs"][0]["artifacts"][0].pop("kind"),
            "$.runs[0].artifacts[0].kind",
        )
        hostile_key = "/private/artifact\nINJECT"
        message = self.assertMutationRejected(
            lambda data: data["runs"][0]["artifacts"][0].__setitem__(
                hostile_key, None
            ),
            "$.runs[0].artifacts[0]: unexpected fields",
        )
        self.assertNotIn(hostile_key, message)

    def test_artifact_paths_must_be_nonempty_relative_posix_paths(self):
        invalid_paths = (
            "/absolute/month_0001.json",
            "prefix\\month_0001.json",
            "",
            "prefix//month_0001.json",
            "prefix/./month_0001.json",
            "prefix/../month_0001.json",
        )
        for value in invalid_paths:
            with self.subTest(value=value):
                self.assertMutationRejected(
                    lambda data, value=value: data["runs"][0]["artifacts"][
                        0
                    ].__setitem__("path", value),
                    "$.runs[0].artifacts[0].path",
                )

    def test_duplicate_artifact_paths_are_rejected_as_duplicates(self):
        self.assertMutationRejected(
            lambda data: data["runs"][0]["artifacts"][1].__setitem__(
                "path", data["runs"][0]["artifacts"][0]["path"]
            ),
            "$.runs[0].artifacts[1].path",
            "duplicate",
        )

    def test_artifact_path_must_be_directly_within_the_exact_run_prefix(self):
        mutations = (
            lambda data: data["runs"][0]["artifacts"][0].__setitem__(
                "path", "another_prefix/month_0001.json"
            ),
            lambda data: data["runs"][0]["artifacts"][0].__setitem__(
                "path",
                data["runs"][0]["artifact_prefix"] + "/nested/month_0001.json",
            ),
        )
        for mutate in mutations:
            with self.subTest(mutate=repr(mutate)):
                self.assertMutationRejected(
                    mutate,
                    "$.runs[0].artifacts[0].path",
                    "artifact prefix",
                )

    def test_missing_expected_basename_is_rejected_with_count_still_65(self):
        def replace_with_renamed_copy(data):
            artifacts = data["runs"][0]["artifacts"]
            replacement = copy.deepcopy(artifacts[0])
            self._set_artifact_basename(replacement, "month_0061.json")
            artifacts[-1] = replacement

        self.assertMutationRejected(
            replace_with_renamed_copy,
            "$.runs[0].artifacts",
            "basenames",
        )

    def test_extra_basename_is_rejected(self):
        self.assertMutationRejected(
            lambda data: self._set_artifact_basename(
                data["runs"][0]["artifacts"][59], "month_0061.json"
            ),
            "$.runs[0].artifacts",
            "basenames",
        )

    def test_artifact_kind_must_match_its_basename(self):
        self.assertMutationRejected(
            lambda data: data["runs"][0]["artifacts"][0].__setitem__(
                "kind", "preheat_snapshot"
            ),
            "$.runs[0].artifacts[0].kind",
        )

    def test_artifact_sizes_and_hashes_are_strict(self):
        cases = (
            ("size_bytes", -1),
            ("size_bytes", True),
            ("sha256", "A" * 64),
            ("sha256", "0" * 63),
            ("sha256", "g" * 64),
        )
        for field, value in cases:
            with self.subTest(field=field, value=value):
                self.assertMutationRejected(
                    lambda data, field=field, value=value: data["runs"][0][
                        "artifacts"
                    ][0].__setitem__(field, value),
                    f"$.runs[0].artifacts[0].{field}",
                )

    def test_artifact_list_must_be_sorted_by_full_path(self):
        def swap_first_two_artifacts(data):
            artifacts = data["runs"][0]["artifacts"]
            artifacts[0], artifacts[1] = artifacts[1], artifacts[0]

        self.assertMutationRejected(
            swap_first_two_artifacts,
            "$.runs[0].artifacts",
            "sorted",
        )

    def test_each_run_has_its_exact_pinned_byte_total(self):
        self.assertMutationRejected(
            lambda data: data["runs"][0]["artifacts"][0].__setitem__(
                "size_bytes", data["runs"][0]["artifacts"][0]["size_bytes"] + 1
            ),
            "$.runs[0].artifacts",
            "byte total",
        )

    def test_artifact_aggregate_boundary_requires_exact_record_shape(self):
        mutations = (
            ({}, "$.aggregates.artifacts"),
            ([], "$.aggregates"),
        )
        for value, context in mutations:
            with self.subTest(value=value):
                self.assertMutationRejected(
                    lambda data, value=value: data.__setitem__("aggregates", value),
                    context,
                )

        self.assertMutationRejected(
            lambda data: data["aggregates"].pop("artifacts"),
            "$.aggregates.artifacts",
        )
        self.assertMutationRejected(
            lambda data: data["aggregates"].__setitem__("artifacts", []),
            "$.aggregates.artifacts",
        )
        self.assertMutationRejected(
            lambda data: data["aggregates"]["artifacts"].pop("run_count"),
            "$.aggregates.artifacts.run_count",
        )
        hostile_key = "/private/aggregate\nINJECT"
        message = self.assertMutationRejected(
            lambda data: data["aggregates"]["artifacts"].__setitem__(
                hostile_key, None
            ),
            "$.aggregates.artifacts: unexpected fields",
        )
        self.assertNotIn(hostile_key, message)

    def test_declared_artifact_aggregate_uses_nonnegative_integer_totals(self):
        for field in ("run_count", "artifact_count", "size_bytes"):
            for value in (-1, True):
                with self.subTest(field=field, value=value):
                    self.assertMutationRejected(
                        lambda data, field=field, value=value: data["aggregates"][
                            "artifacts"
                        ].__setitem__(field, value),
                        f"$.aggregates.artifacts.{field}",
                    )

    def test_declared_artifact_aggregate_matches_derived_global_inventory(self):
        expected = {
            "run_count": 5,
            "artifact_count": 325,
            "size_bytes": 73_648_786,
        }
        for field, value in expected.items():
            with self.subTest(field=field):
                self.assertMutationRejected(
                    lambda data, field=field, value=value: data["aggregates"][
                        "artifacts"
                    ].__setitem__(field, value + 1),
                    f"$.aggregates.artifacts.{field}",
                    "derived artifact inventory",
                )


class V1ManifestScientificValidationTest(unittest.TestCase):
    def assertMutationRejected(self, mutate, context_path, detail=None):
        with self.assertRaises(ManifestValidationError) as raised:
            load_mutation(mutate)

        message = str(raised.exception)
        self.assertIn(context_path, message)
        if detail is not None:
            self.assertIn(detail, message)
        return message

    def assertDirectMutationRejected(self, mutate, context_path):
        manifest = load_v1_baseline(BASELINE_PATH)
        mutate(manifest.data)
        with self.assertRaises(ManifestValidationError) as raised:
            validate_v1_baseline(manifest)

        self.assertIn(context_path, str(raised.exception))
        return str(raised.exception)

    @staticmethod
    def _set_calibration_valid_runs(data, metric_id, valid_indices):
        valid_indices = set(valid_indices)
        for index, run in enumerate(data["runs"]):
            if index not in valid_indices:
                run["results"]["calibration_moments"][metric_id] = None

        values = [
            run["results"]["calibration_moments"][metric_id]
            for index, run in enumerate(data["runs"])
            if index in valid_indices
        ]
        aggregate = data["aggregates"]["calibration"]["metrics"][metric_id]
        aggregate["valid_runs"] = len(values)
        if values:
            mean = statistics.mean(values)
            population_stddev = statistics.pstdev(values)
            definition = next(
                definition
                for definition in CALIBRATION_DEFINITION_ROWS
                if definition[0] == metric_id
            )
            target = definition[10]
            tolerance = definition[11]
            abs_z = abs(mean - target) / tolerance
            aggregate.update(
                {
                    "mean": mean,
                    "population_stddev": population_stddev,
                    "abs_z": abs_z,
                    "within_target": abs_z <= 1.5,
                }
            )
        else:
            aggregate.update(
                {
                    "mean": None,
                    "population_stddev": None,
                    "abs_z": None,
                    "within_target": None,
                }
            )

        scored_ids = {
            row[0] for row in CALIBRATION_DEFINITION_ROWS if row[12] is True
        }
        calibration = data["aggregates"]["calibration"]
        scored_z = [
            calibration["metrics"][candidate]["abs_z"]
            for candidate in scored_ids
            if calibration["metrics"][candidate]["abs_z"] is not None
        ]
        calibration["scored_total"] = len(scored_z)
        calibration["scored_within_target"] = sum(
            calibration["metrics"][candidate]["within_target"] is True
            for candidate in scored_ids
        )
        calibration["mean_abs_z"] = statistics.mean(scored_z) if scored_z else None
        calibration["display_mean_abs_z"] = (
            f"{calibration['mean_abs_z']:.2f}"
            if calibration["mean_abs_z"] is not None
            else "n/a"
        )

    @staticmethod
    def _set_constant_scored_metric(data, metric_id, value, target, tolerance):
        for run in data["runs"]:
            run["results"]["calibration_moments"][metric_id] = value
        aggregate = data["aggregates"]["calibration"]["metrics"][metric_id]
        abs_z = abs(value - target) / tolerance
        aggregate.update(
            {
                "valid_runs": 5,
                "mean": value,
                "population_stddev": 0.0,
                "abs_z": abs_z,
                "within_target": abs_z <= 1.5,
            }
        )
        scored_ids = {
            row[0] for row in CALIBRATION_DEFINITION_ROWS if row[12] is True
        }
        calibration = data["aggregates"]["calibration"]
        scored_z = [
            calibration["metrics"][candidate]["abs_z"] for candidate in scored_ids
        ]
        calibration["scored_total"] = len(scored_z)
        calibration["scored_within_target"] = sum(
            calibration["metrics"][candidate]["within_target"] is True
            for candidate in scored_ids
        )
        calibration["mean_abs_z"] = statistics.mean(scored_z)
        calibration["display_mean_abs_z"] = f"{calibration['mean_abs_z']:.2f}"

    def test_metric_definitions_and_numeric_comparison_are_closed_and_exact(self):
        self.assertMutationRejected(
            lambda data: data["metric_definitions"].pop("accounting"),
            "$.metric_definitions.accounting",
        )
        hostile_key = "/private/definition\nINJECT"
        message = self.assertMutationRejected(
            lambda data: data["metric_definitions"].__setitem__(hostile_key, None),
            "$.metric_definitions: unexpected fields",
        )
        self.assertNotIn(hostile_key, message)

        self.assertMutationRejected(
            lambda data: data["metric_definitions"]["numeric_comparison"].pop(
                "rel_tol"
            ),
            "$.metric_definitions.numeric_comparison.rel_tol",
        )
        self.assertMutationRejected(
            lambda data: data["metric_definitions"]["numeric_comparison"].__setitem__(
                "extra", 0
            ),
            "$.metric_definitions.numeric_comparison: unexpected fields",
        )
        for field in ("rel_tol", "abs_tol"):
            for value in (1e-9, True, "1e-12"):
                with self.subTest(field=field, value=value):
                    self.assertMutationRejected(
                        lambda data, field=field, value=value: data[
                            "metric_definitions"
                        ]["numeric_comparison"].__setitem__(field, value),
                        f"$.metric_definitions.numeric_comparison.{field}",
                    )

    def test_calibration_definition_header_and_window_literals_are_exact(self):
        expected = {
            "formula_version": "v1-calibration-table-2026-07-13",
            "drop_first_records": 12,
            "measurement_window": {
                "first_month": 13,
                "last_month": 60,
                "source_snapshots": 48,
            },
            "cross_run_mean": "statistics_mean",
            "cross_run_dispersion": "statistics_pstdev",
            "score_formula": "abs_mean_minus_target_over_tolerance",
            "within_target_threshold": 1.5,
            "result_nonfinite": "json_null",
            "cross_run_nulls": "exclude",
            "zero_valid_runs": "all_derived_values_null",
            "one_valid_run_stddev": 0.0,
            "scored_denominator": "scored_metrics_with_non_null_abs_z",
            "mean_abs_z_formula": "statistics_mean_of_scored_non_null_abs_z",
        }
        actual = load_raw_manifest()["metric_definitions"]["calibration"]
        self.assertEqual(
            {key: actual[key] for key in expected},
            expected,
        )

        self.assertMutationRejected(
            lambda data: data["metric_definitions"]["calibration"].pop(
                "formula_version"
            ),
            "$.metric_definitions.calibration.formula_version",
        )
        self.assertMutationRejected(
            lambda data: data["metric_definitions"]["calibration"].__setitem__(
                "extra", None
            ),
            "$.metric_definitions.calibration: unexpected fields",
        )
        for field, frozen in expected.items():
            if field == "measurement_window":
                continue
            value = not frozen if isinstance(frozen, bool) else (
                frozen + 1 if isinstance(frozen, (int, float)) else frozen + "_changed"
            )
            with self.subTest(field=field):
                self.assertMutationRejected(
                    lambda data, field=field, value=value: data["metric_definitions"][
                        "calibration"
                    ].__setitem__(field, value),
                    f"$.metric_definitions.calibration.{field}",
                )

        for field, frozen in expected["measurement_window"].items():
            with self.subTest(window_field=field):
                self.assertMutationRejected(
                    lambda data, field=field, frozen=frozen: data[
                        "metric_definitions"
                    ]["calibration"]["measurement_window"].__setitem__(
                        field, frozen + 1
                    ),
                    f"$.metric_definitions.calibration.measurement_window.{field}",
                )
        self.assertMutationRejected(
            lambda data: data["metric_definitions"]["calibration"][
                "measurement_window"
            ].__setitem__("extra", 0),
            "$.metric_definitions.calibration.measurement_window: unexpected fields",
        )

    def test_calibration_target_accepts_equivalent_json_integer(self):
        try:
            loaded = load_mutation(
                lambda data: data["metric_definitions"]["calibration"]["metrics"][
                    5
                ].__setitem__("target", 3)
            )
        except ManifestValidationError:
            self.fail("equivalent integer target was rejected")

        target = loaded.data["metric_definitions"]["calibration"]["metrics"][5][
            "target"
        ]
        self.assertEqual(target, 3.0)
        self.assertIs(type(target), int)

    def test_pinned_numeric_scalar_accepts_equivalent_json_integer(self):
        try:
            loaded = load_mutation(
                lambda data: data["metric_definitions"]["calibration"].__setitem__(
                    "one_valid_run_stddev", 0
                )
            )
        except ManifestValidationError:
            self.fail("equivalent integer numeric scalar was rejected")

        value = loaded.data["metric_definitions"]["calibration"][
            "one_valid_run_stddev"
        ]
        self.assertEqual(value, 0.0)
        self.assertIs(type(value), int)

    def test_numeric_equivalence_keeps_boolean_and_integer_boundaries_strict(self):
        self.assertMutationRejected(
            lambda data: data["metric_definitions"]["calibration"]["metrics"][
                5
            ].__setitem__("target", True),
            "$.metric_definitions.calibration.metrics[5].target",
        )
        self.assertMutationRejected(
            lambda data: data["metric_definitions"]["calibration"].__setitem__(
                "drop_first_records", 12.0
            ),
            "$.metric_definitions.calibration.drop_first_records",
        )

    def test_calibration_definition_ids_are_complete_unique_and_ordered(self):
        actual_ids = tuple(
            row["id"]
            for row in load_raw_manifest()["metric_definitions"]["calibration"][
                "metrics"
            ]
        )
        self.assertEqual(actual_ids, CALIBRATION_IDS)

        mutations = (
            lambda data: data["metric_definitions"]["calibration"]["metrics"].pop(),
            lambda data: data["metric_definitions"]["calibration"]["metrics"].append(
                copy.deepcopy(
                    data["metric_definitions"]["calibration"]["metrics"][-1]
                )
            ),
            lambda data: data["metric_definitions"]["calibration"]["metrics"][
                0
            ].__setitem__("id", "unknown_metric"),
            lambda data: data["metric_definitions"]["calibration"]["metrics"][
                1
            ].__setitem__("id", "u_volatility"),
        )
        for mutate in mutations:
            with self.subTest(mutate=repr(mutate)):
                self.assertMutationRejected(
                    mutate,
                    "$.metric_definitions.calibration.metrics",
                )

        def reorder(data):
            metrics = data["metric_definitions"]["calibration"]["metrics"]
            metrics[0], metrics[1] = metrics[1], metrics[0]

        self.assertMutationRejected(
            reorder,
            "$.metric_definitions.calibration.metrics[0].id",
        )

    def test_every_calibration_definition_record_is_exact(self):
        actual = load_raw_manifest()["metric_definitions"]["calibration"]["metrics"]
        self.assertEqual(actual, list(EXPECTED_CALIBRATION_DEFINITIONS))

        for index, expected in enumerate(EXPECTED_CALIBRATION_DEFINITIONS):
            for field, frozen in expected.items():
                if field == "id":
                    continue
                if isinstance(frozen, list):
                    changed = [*frozen, "unknown.path"]
                elif frozen is None:
                    changed = 0
                elif isinstance(frozen, bool):
                    changed = not frozen
                elif isinstance(frozen, (int, float)):
                    changed = frozen + 1
                else:
                    changed = frozen + "_changed"
                with self.subTest(metric=expected["id"], field=field):
                    self.assertMutationRejected(
                        lambda data, index=index, field=field, changed=changed: data[
                            "metric_definitions"
                        ]["calibration"]["metrics"][index].__setitem__(field, changed),
                        f"$.metric_definitions.calibration.metrics[{index}].{field}",
                    )

        self.assertMutationRejected(
            lambda data: data["metric_definitions"]["calibration"]["metrics"][0].pop(
                "note"
            ),
            "$.metric_definitions.calibration.metrics[0].note",
        )
        hostile_key = "/private/metric\nINJECT"
        message = self.assertMutationRejected(
            lambda data: data["metric_definitions"]["calibration"]["metrics"][
                0
            ].__setitem__(hostile_key, None),
            "$.metric_definitions.calibration.metrics[0]: unexpected fields",
        )
        self.assertNotIn(hostile_key, message)

    def test_calibration_definition_types_and_count_ranges_are_strict(self):
        cases = (
            (0, "source_paths", []),
            (0, "source_paths", "labor_market.unemployment_rate"),
            (0, "source_snapshots", 0),
            (0, "source_snapshots", True),
            (0, "derived_observations", -1),
            (0, "derived_observations", True),
            (0, "estimation_observations", -1),
            (0, "estimation_observations", False),
            (6, "expected_entities", 0),
            (6, "expected_entities", True),
            (0, "target", True),
            (0, "target", "1.3"),
            (0, "tolerance", 0),
            (0, "tolerance", -1),
            (0, "tolerance", True),
            (0, "scored", 1),
            (0, "note", ""),
        )
        for index, field, value in cases:
            with self.subTest(index=index, field=field, value=value):
                self.assertMutationRejected(
                    lambda data, index=index, field=field, value=value: data[
                        "metric_definitions"
                    ]["calibration"]["metrics"][index].__setitem__(field, value),
                    f"$.metric_definitions.calibration.metrics[{index}].{field}",
                )

    def test_regularity_definition_is_closed_and_exact(self):
        expected = {
            "formula_version": "v1-best-negative-lag-2026-07-13",
            "drop_first_records": 12,
            "measurement_window": {
                "first_month": 13,
                "last_month": 60,
                "source_snapshots": 48,
            },
            "candidate_lags": [0, 1, 2, 3],
            "correlation": "pearson_pairwise_nan_filtered",
            "minimum_pairs": 4,
            "selection": "minimum_valid_r_then_lowest_lag",
            "pooled_method": "concatenate_each_run_at_its_selected_lag_then_pearson",
            "metrics": {
                "okun": {
                    "x_source_path": "labor_market.unemployment_rate",
                    "y_source_path": "macro.real_gdp",
                    "x_transform": "first_difference_times_100",
                    "y_transform": "positive_natural_log_first_difference_times_100",
                    "unit_x": "percentage_points",
                    "unit_y": "percent_growth",
                },
                "phillips": {
                    "x_source_path": "labor_market.unemployment_rate",
                    "y_source_path": "macro.inflation_rate",
                    "x_transform": "linear_detrend_times_100",
                    "y_transform": "linear_detrend_times_100",
                    "unit_x": "percentage_points",
                    "unit_y": "percent",
                },
            },
        }
        actual = load_raw_manifest()["metric_definitions"]["regularities"]
        self.assertEqual(actual, expected)

        self.assertMutationRejected(
            lambda data: data["metric_definitions"]["regularities"].pop(
                "formula_version"
            ),
            "$.metric_definitions.regularities.formula_version",
        )
        self.assertMutationRejected(
            lambda data: data["metric_definitions"]["regularities"].__setitem__(
                "extra", None
            ),
            "$.metric_definitions.regularities: unexpected fields",
        )
        for field in (
            "formula_version",
            "drop_first_records",
            "candidate_lags",
            "correlation",
            "minimum_pairs",
            "selection",
            "pooled_method",
        ):
            frozen = expected[field]
            changed = (
                [0, 1, 2]
                if isinstance(frozen, list)
                else frozen + 1
                if isinstance(frozen, int)
                else frozen + "_changed"
            )
            with self.subTest(field=field):
                self.assertMutationRejected(
                    lambda data, field=field, changed=changed: data[
                        "metric_definitions"
                    ]["regularities"].__setitem__(field, changed),
                    f"$.metric_definitions.regularities.{field}",
                )

        for field, frozen in expected["measurement_window"].items():
            with self.subTest(window_field=field):
                self.assertMutationRejected(
                    lambda data, field=field, frozen=frozen: data[
                        "metric_definitions"
                    ]["regularities"]["measurement_window"].__setitem__(
                        field, frozen + 1
                    ),
                    f"$.metric_definitions.regularities.measurement_window.{field}",
                )
        self.assertMutationRejected(
            lambda data: data["metric_definitions"]["regularities"][
                "measurement_window"
            ].__setitem__("extra", 0),
            "$.metric_definitions.regularities.measurement_window: unexpected fields",
        )

        for metric_id, definition in expected["metrics"].items():
            for field, frozen in definition.items():
                with self.subTest(metric=metric_id, field=field):
                    self.assertMutationRejected(
                        lambda data, metric_id=metric_id, field=field, frozen=frozen: data[
                            "metric_definitions"
                        ]["regularities"]["metrics"][metric_id].__setitem__(
                            field, frozen + "_changed"
                        ),
                        f"$.metric_definitions.regularities.metrics.{metric_id}.{field}",
                    )
        self.assertMutationRejected(
            lambda data: data["metric_definitions"]["regularities"]["metrics"].pop(
                "okun"
            ),
            "$.metric_definitions.regularities.metrics.okun",
        )
        self.assertMutationRejected(
            lambda data: data["metric_definitions"]["regularities"]["metrics"][
                "okun"
            ].__setitem__("extra", None),
            "$.metric_definitions.regularities.metrics.okun: unexpected fields",
        )
        for field in ("drop_first_records", "minimum_pairs"):
            self.assertMutationRejected(
                lambda data, field=field: data["metric_definitions"][
                    "regularities"
                ].__setitem__(field, True),
                f"$.metric_definitions.regularities.{field}",
            )

    def test_accounting_definition_is_closed_and_exact(self):
        source_paths = {
            "gdp_expenditure": "macro.gdp_comprehensive.gdp_by_method.expenditure",
            "gdp_production": "macro.gdp_comprehensive.gdp_by_method.production",
            "gdp_income": "macro.gdp_comprehensive.gdp_by_method.income",
            "exp_vs_prod": "macro.gdp_comprehensive.gdp_by_method.discrepancy.exp_vs_prod",
            "exp_vs_income": "macro.gdp_comprehensive.gdp_by_method.discrepancy.exp_vs_income",
            "prod_vs_income": "macro.gdp_comprehensive.gdp_by_method.discrepancy.prod_vs_income",
            "invariant_ok": "details.accounting_invariants.ok",
            "errors": "details.accounting_invariants.errors",
            "warnings": "details.accounting_invariants.warnings",
            "department_flow_residual": (
                "details.accounting_invariants.metrics.department_flow_summary."
                "total_net_flow_residual"
            ),
            "ledger_total_cash": "details.accounting_invariants.metrics.ledger_total_cash",
            "cash_baseline_month": (
                "details.accounting_invariants.cash_conservation.baseline_month"
            ),
            "cash_baseline_total": (
                "details.accounting_invariants.cash_conservation.baseline_total_cash"
            ),
            "cash_total": "details.accounting_invariants.cash_conservation.total_cash",
            "cash_drift": "details.accounting_invariants.cash_conservation.drift",
            "cash_ok": "details.accounting_invariants.cash_conservation.ok",
        }
        expected = {
            "formula_version": "v1-accounting-snapshot-2026-06-27",
            "record_window": {
                "first_month": 1,
                "last_month": 60,
                "formal_records_per_run": 60,
            },
            "burnin_applied": False,
            "source_paths": source_paths,
            "relative_cash_drift_formula": (
                "abs_embedded_drift_over_max_abs_embedded_baseline_or_one"
            ),
            "cash_ok_formula": (
                "abs_drift_lte_max_abs_baseline_times_1e-6_or_1e-3"
            ),
            "embedded_cash_values_are_authoritative": True,
        }
        actual = load_raw_manifest()["metric_definitions"]["accounting"]
        self.assertEqual(actual, expected)

        self.assertMutationRejected(
            lambda data: data["metric_definitions"]["accounting"].pop(
                "formula_version"
            ),
            "$.metric_definitions.accounting.formula_version",
        )
        self.assertMutationRejected(
            lambda data: data["metric_definitions"]["accounting"].__setitem__(
                "extra", None
            ),
            "$.metric_definitions.accounting: unexpected fields",
        )
        for field in (
            "formula_version",
            "burnin_applied",
            "relative_cash_drift_formula",
            "cash_ok_formula",
            "embedded_cash_values_are_authoritative",
        ):
            frozen = expected[field]
            changed = not frozen if isinstance(frozen, bool) else frozen + "_changed"
            with self.subTest(field=field):
                self.assertMutationRejected(
                    lambda data, field=field, changed=changed: data[
                        "metric_definitions"
                    ]["accounting"].__setitem__(field, changed),
                    f"$.metric_definitions.accounting.{field}",
                )
        for field, frozen in expected["record_window"].items():
            with self.subTest(window_field=field):
                self.assertMutationRejected(
                    lambda data, field=field, frozen=frozen: data[
                        "metric_definitions"
                    ]["accounting"]["record_window"].__setitem__(field, frozen + 1),
                    f"$.metric_definitions.accounting.record_window.{field}",
                )
        self.assertMutationRejected(
            lambda data: data["metric_definitions"]["accounting"][
                "record_window"
            ].__setitem__("extra", 0),
            "$.metric_definitions.accounting.record_window: unexpected fields",
        )
        for field, frozen in source_paths.items():
            with self.subTest(source_path=field):
                self.assertMutationRejected(
                    lambda data, field=field, frozen=frozen: data[
                        "metric_definitions"
                    ]["accounting"]["source_paths"].__setitem__(
                        field, frozen + "_changed"
                    ),
                    f"$.metric_definitions.accounting.source_paths.{field}",
                )
        hostile_key = "/private/accounting\nINJECT"
        message = self.assertMutationRejected(
            lambda data: data["metric_definitions"]["accounting"][
                "source_paths"
            ].__setitem__(hostile_key, "unknown"),
            "$.metric_definitions.accounting.source_paths: unexpected fields",
        )
        self.assertNotIn(hostile_key, message)

    def test_limitations_are_closed_and_exact(self):
        expected = {
            "runtime_commit": "unknown",
            "runtime_config": "unknown",
            "seed_semantics": "historical_directory_label_only",
            "run_reproducibility": "not_claimed",
            "raw_artifacts_in_repository": False,
            "artifact_verification_requires_external_root": True,
            "analysis_verification_requires_external_root": True,
            "pooled_regularities_recomputable_from_manifest": False,
            "filesystem_race_detection": "metadata_based_not_adversarial",
            "v2_accounting_closure": "not_claimed",
            "v1_mechanism_migration": "selective_not_implied_by_baseline",
        }
        self.assertEqual(load_raw_manifest()["limitations"], expected)
        self.assertMutationRejected(
            lambda data: data["limitations"].pop("runtime_commit"),
            "$.limitations.runtime_commit",
        )
        hostile_key = "/private/limitation\nINJECT"
        message = self.assertMutationRejected(
            lambda data: data["limitations"].__setitem__(hostile_key, None),
            "$.limitations: unexpected fields",
        )
        self.assertNotIn(hostile_key, message)
        for field, frozen in expected.items():
            changed = not frozen if isinstance(frozen, bool) else frozen + "_changed"
            with self.subTest(field=field):
                self.assertMutationRejected(
                    lambda data, field=field, changed=changed: data[
                        "limitations"
                    ].__setitem__(field, changed),
                    f"$.limitations.{field}",
                )

    def test_run_results_and_calibration_moment_map_are_closed(self):
        self.assertMutationRejected(
            lambda data: data["runs"][0]["results"].pop("accounting"),
            "$.runs[0].results.accounting",
        )
        hostile_key = "/private/results\nINJECT"
        message = self.assertMutationRejected(
            lambda data: data["runs"][0]["results"].__setitem__(hostile_key, None),
            "$.runs[0].results: unexpected fields",
        )
        self.assertNotIn(hostile_key, message)

        actual_ids = set(
            load_raw_manifest()["runs"][0]["results"]["calibration_moments"]
        )
        self.assertEqual(actual_ids, set(CALIBRATION_IDS))
        mutations = (
            lambda data: data["runs"][0]["results"]["calibration_moments"].pop(
                "mpc"
            ),
            lambda data: data["runs"][0]["results"]["calibration_moments"].__setitem__(
                "marginal_propensity_to_consume", 0.2
            ),
            lambda data: data["runs"][0]["results"]["calibration_moments"].__setitem__(
                "unknown_metric", 0.2
            ),
        )
        for mutate in mutations:
            with self.subTest(mutate=repr(mutate)):
                self.assertMutationRejected(
                    mutate,
                    "$.runs[0].results.calibration_moments",
                )

    def test_calibration_moments_accept_only_finite_numbers_or_null(self):
        for value in (True, "0.2"):
            with self.subTest(value=value):
                self.assertMutationRejected(
                    lambda data, value=value: data["runs"][0]["results"][
                        "calibration_moments"
                    ].__setitem__("mpc", value),
                    "$.runs[0].results.calibration_moments.mpc",
                )

        text = BASELINE_PATH.read_text(encoding="utf-8").replace(
            '"u_volatility": 2.011616907168508',
            '"u_volatility": 1e309',
            1,
        )
        with self.assertRaisesRegex(
            ManifestValidationError,
            re.escape("$.runs[0].results.calibration_moments.u_volatility"),
        ):
            load_raw_json(text)

    def test_regularity_run_results_are_closed_and_range_checked(self):
        self.assertMutationRejected(
            lambda data: data["runs"][0]["results"]["regularities"].pop("okun"),
            "$.runs[0].results.regularities.okun",
        )
        self.assertMutationRejected(
            lambda data: data["runs"][0]["results"]["regularities"].__setitem__(
                "extra", None
            ),
            "$.runs[0].results.regularities: unexpected fields",
        )
        self.assertMutationRejected(
            lambda data: data["runs"][0]["results"]["regularities"]["okun"].pop(
                "lag"
            ),
            "$.runs[0].results.regularities.okun.lag",
        )
        hostile_key = "/private/regularity\nINJECT"
        message = self.assertMutationRejected(
            lambda data: data["runs"][0]["results"]["regularities"][
                "okun"
            ].__setitem__(hostile_key, None),
            "$.runs[0].results.regularities.okun: unexpected fields",
        )
        self.assertNotIn(hostile_key, message)

        cases = (
            ("lag", -1),
            ("lag", 4),
            ("lag", True),
            ("r", -1.01),
            ("r", 1.01),
            ("r", False),
            ("r", "-0.5"),
            ("paired_observations", 0),
            ("paired_observations", -1),
            ("paired_observations", True),
        )
        for field, value in cases:
            with self.subTest(field=field, value=value):
                self.assertMutationRejected(
                    lambda data, field=field, value=value: data["runs"][0][
                        "results"
                    ]["regularities"]["okun"].__setitem__(field, value),
                    f"$.runs[0].results.regularities.okun.{field}",
                )

    def test_accounting_run_results_are_closed_and_range_checked(self):
        self.assertMutationRejected(
            lambda data: data["runs"][0]["results"]["accounting"].pop(
                "formal_records_checked"
            ),
            "$.runs[0].results.accounting.formal_records_checked",
        )
        hostile_key = "/private/accounting-result\nINJECT"
        message = self.assertMutationRejected(
            lambda data: data["runs"][0]["results"]["accounting"].__setitem__(
                hostile_key, None
            ),
            "$.runs[0].results.accounting: unexpected fields",
        )
        self.assertNotIn(hostile_key, message)

        cases = (
            ("formal_records_checked", 59),
            ("formal_records_checked", True),
            ("invariant_ok_records", -1),
            ("invariant_ok_records", 61),
            ("invariant_ok_records", True),
            ("error_count", -1),
            ("error_count", False),
            ("warning_count", -1),
            ("cash_conservation_ok_records", 61),
            ("cash_conservation_ok_records", True),
            ("max_abs_exp_vs_prod", -1.0),
            ("max_abs_exp_vs_prod", True),
            ("max_abs_exp_vs_prod", "0"),
        )
        for field, value in cases:
            with self.subTest(field=field, value=value):
                self.assertMutationRejected(
                    lambda data, field=field, value=value: data["runs"][0][
                        "results"
                    ]["accounting"].__setitem__(field, value),
                    f"$.runs[0].results.accounting.{field}",
                )
        for field in ACCOUNTING_FIELDS[5:]:
            with self.subTest(field=field):
                self.assertMutationRejected(
                    lambda data, field=field: data["runs"][0]["results"][
                        "accounting"
                    ].__setitem__(field, -1.0),
                    f"$.runs[0].results.accounting.{field}",
                )

    def test_aggregate_layers_are_closed_without_leaking_hostile_keys(self):
        missing_cases = (
            (
                lambda data: data["aggregates"].pop("calibration"),
                "$.aggregates.calibration",
            ),
            (
                lambda data: data["aggregates"]["calibration"].pop("metrics"),
                "$.aggregates.calibration.metrics",
            ),
            (
                lambda data: data["aggregates"]["calibration"]["metrics"][
                    "mpc"
                ].pop("mean"),
                "$.aggregates.calibration.metrics.mpc.mean",
            ),
            (
                lambda data: data["aggregates"]["regularities"].pop("okun"),
                "$.aggregates.regularities.okun",
            ),
            (
                lambda data: data["aggregates"]["regularities"]["okun"].pop(
                    "mean_run_r"
                ),
                "$.aggregates.regularities.okun.mean_run_r",
            ),
            (
                lambda data: data["aggregates"]["accounting"].pop("error_count"),
                "$.aggregates.accounting.error_count",
            ),
        )
        for mutate, context in missing_cases:
            with self.subTest(context=context):
                self.assertMutationRejected(mutate, context)

        hostile_key = "/private/aggregate\nINJECT"
        extra_cases = (
            (
                lambda data: data["aggregates"].__setitem__(hostile_key, None),
                "$.aggregates: unexpected fields",
            ),
            (
                lambda data: data["aggregates"]["calibration"].__setitem__(
                    hostile_key, None
                ),
                "$.aggregates.calibration: unexpected fields",
            ),
            (
                lambda data: data["aggregates"]["calibration"]["metrics"].__setitem__(
                    hostile_key, None
                ),
                "$.aggregates.calibration.metrics: unexpected fields",
            ),
            (
                lambda data: data["aggregates"]["calibration"]["metrics"][
                    "mpc"
                ].__setitem__(hostile_key, None),
                "$.aggregates.calibration.metrics.mpc: unexpected fields",
            ),
            (
                lambda data: data["aggregates"]["regularities"].__setitem__(
                    hostile_key, None
                ),
                "$.aggregates.regularities: unexpected fields",
            ),
            (
                lambda data: data["aggregates"]["regularities"]["okun"].__setitem__(
                    hostile_key, None
                ),
                "$.aggregates.regularities.okun: unexpected fields",
            ),
            (
                lambda data: data["aggregates"]["accounting"].__setitem__(
                    hostile_key, None
                ),
                "$.aggregates.accounting: unexpected fields",
            ),
        )
        for mutate, context in extra_cases:
            with self.subTest(context=context):
                message = self.assertMutationRejected(mutate, context)
                self.assertNotIn(hostile_key, message)

    def test_calibration_aggregate_metric_ids_are_exact(self):
        mutations = (
            lambda data: data["aggregates"]["calibration"]["metrics"].pop("mpc"),
            lambda data: data["aggregates"]["calibration"]["metrics"].__setitem__(
                "marginal_propensity_to_consume",
                copy.deepcopy(data["aggregates"]["calibration"]["metrics"]["mpc"]),
            ),
            lambda data: data["aggregates"]["calibration"]["metrics"].__setitem__(
                "unknown_metric",
                copy.deepcopy(data["aggregates"]["calibration"]["metrics"]["mpc"]),
            ),
        )
        for mutate in mutations:
            with self.subTest(mutate=repr(mutate)):
                self.assertMutationRejected(
                    mutate,
                    "$.aggregates.calibration.metrics",
                )

    def test_calibration_aggregate_types_and_ranges_are_strict(self):
        cases = (
            ("valid_runs", -1),
            ("valid_runs", 6),
            ("valid_runs", True),
            ("mean", "0.2"),
            ("mean", False),
            ("population_stddev", -1.0),
            ("population_stddev", True),
            ("abs_z", -1.0),
            ("abs_z", False),
            ("within_target", 1),
        )
        for field, value in cases:
            with self.subTest(field=field, value=value):
                self.assertMutationRejected(
                    lambda data, field=field, value=value: data["aggregates"][
                        "calibration"
                    ]["metrics"]["mpc"].__setitem__(field, value),
                    f"$.aggregates.calibration.metrics.mpc.{field}",
                )

        summary_cases = (
            ("scored_within_target", -1),
            ("scored_within_target", True),
            ("scored_total", -1),
            ("scored_total", False),
            ("mean_abs_z", -1.0),
            ("mean_abs_z", True),
            ("display_mean_abs_z", 1.0),
            ("display_mean_abs_z", "1.01"),
        )
        for field, value in summary_cases:
            with self.subTest(field=field, value=value):
                self.assertMutationRejected(
                    lambda data, field=field, value=value: data["aggregates"][
                        "calibration"
                    ].__setitem__(field, value),
                    f"$.aggregates.calibration.{field}",
                )

    def test_calibration_aggregate_is_recomputed_from_runs_and_definitions(self):
        self.assertMutationRejected(
            lambda data: data["aggregates"]["calibration"]["metrics"]["mpc"].__setitem__(
                "mean",
                data["aggregates"]["calibration"]["metrics"]["mpc"]["mean"]
                + 0.01,
            ),
            "$.aggregates.calibration.metrics.mpc.mean",
            "derived value mismatch",
        )
        self.assertMutationRejected(
            lambda data: data["aggregates"]["calibration"]["metrics"][
                "u_mean"
            ].__setitem__("abs_z", 1.0),
            "$.aggregates.calibration.metrics.u_mean.abs_z",
            "unscored",
        )
        for field in ("valid_runs", "population_stddev", "abs_z", "within_target"):
            with self.subTest(field=field):
                frozen = load_raw_manifest()["aggregates"]["calibration"]["metrics"][
                    "mpc"
                ][field]
                value = not frozen if field == "within_target" else frozen + 1
                self.assertMutationRejected(
                    lambda data, field=field, value=value: data["aggregates"][
                        "calibration"
                    ]["metrics"]["mpc"].__setitem__(field, value),
                    f"$.aggregates.calibration.metrics.mpc.{field}",
                )
        for field in (
            "scored_within_target",
            "scored_total",
            "mean_abs_z",
            "display_mean_abs_z",
        ):
            frozen = load_raw_manifest()["aggregates"]["calibration"][field]
            changed = frozen + 1 if isinstance(frozen, (int, float)) else "9.99"
            with self.subTest(summary_field=field):
                self.assertMutationRejected(
                    lambda data, field=field, changed=changed: data["aggregates"][
                        "calibration"
                    ].__setitem__(field, changed),
                    f"$.aggregates.calibration.{field}",
                )

    def test_calibration_zero_and_one_valid_run_semantics_are_supported(self):
        zero_valid = load_mutation(
            lambda data: self._set_calibration_valid_runs(data, "mpc", ())
        )
        zero_aggregate = zero_valid.data["aggregates"]["calibration"]["metrics"][
            "mpc"
        ]
        self.assertEqual(zero_aggregate["valid_runs"], 0)
        self.assertIsNone(zero_aggregate["mean"])
        self.assertIsNone(zero_aggregate["population_stddev"])
        self.assertIsNone(zero_aggregate["abs_z"])
        self.assertIsNone(zero_aggregate["within_target"])

        one_valid = load_mutation(
            lambda data: self._set_calibration_valid_runs(data, "mpc", (0,))
        )
        one_aggregate = one_valid.data["aggregates"]["calibration"]["metrics"][
            "mpc"
        ]
        self.assertEqual(one_aggregate["valid_runs"], 1)
        self.assertEqual(one_aggregate["mean"], 0.16869414034494276)
        self.assertEqual(one_aggregate["population_stddev"], 0.0)

    def test_zero_moment_is_valid_and_within_threshold_is_inclusive(self):
        zero_moment = load_mutation(
            lambda data: self._set_constant_scored_metric(
                data, "mpc", 0.0, 0.4, 0.2
            )
        )
        zero_aggregate = zero_moment.data["aggregates"]["calibration"]["metrics"][
            "mpc"
        ]
        self.assertEqual(zero_aggregate["valid_runs"], 5)
        self.assertEqual(zero_aggregate["mean"], 0.0)

        at_threshold = load_mutation(
            lambda data: self._set_constant_scored_metric(
                data, "inv_rel_volatility", 0.75, 3.0, 1.5
            )
        )
        threshold_aggregate = at_threshold.data["aggregates"]["calibration"][
            "metrics"
        ]["inv_rel_volatility"]
        self.assertEqual(threshold_aggregate["abs_z"], 1.5)
        self.assertIs(threshold_aggregate["within_target"], True)

    def test_hostile_large_integer_derivation_is_normalized_and_redacted(self):
        huge = 10**1000
        message = self.assertDirectMutationRejected(
            lambda data: data["runs"][0]["results"]["calibration_moments"].__setitem__(
                "u_volatility", huge
            ),
            "$.aggregates.calibration.metrics.u_volatility",
        )
        self.assertNotIn(str(huge), message)

    def test_regularity_aggregate_types_ranges_and_derivations_are_strict(self):
        cases = (
            ("valid_runs", 6),
            ("valid_runs", True),
            ("negative_runs", 6),
            ("negative_runs", False),
            ("mean_run_r", 1.01),
            ("mean_run_r", True),
            ("population_stddev_run_r", -1.0),
            ("pooled_point_r", -1.01),
            ("pooled_point_r", False),
            ("pooled_observations", 0),
            ("pooled_observations", True),
        )
        for field, value in cases:
            with self.subTest(field=field, value=value):
                self.assertMutationRejected(
                    lambda data, field=field, value=value: data["aggregates"][
                        "regularities"
                    ]["okun"].__setitem__(field, value),
                    f"$.aggregates.regularities.okun.{field}",
                )

        derived_fields = (
            "valid_runs",
            "negative_runs",
            "mean_run_r",
            "population_stddev_run_r",
            "pooled_observations",
        )
        for field in derived_fields:
            frozen = load_raw_manifest()["aggregates"]["regularities"]["okun"][field]
            changed = (
                frozen - 1
                if field in ("valid_runs", "negative_runs")
                else frozen + 1
                if field == "pooled_observations"
                else frozen + 0.01
            )
            with self.subTest(derived_field=field):
                def mutate(data, field=field, changed=changed):
                    aggregate = data["aggregates"]["regularities"]["okun"]
                    aggregate[field] = changed
                    if field == "valid_runs":
                        aggregate["negative_runs"] = changed

                self.assertMutationRejected(
                    mutate,
                    f"$.aggregates.regularities.okun.{field}",
                    "derived value mismatch",
                )

    def test_pooled_regularity_r_is_range_checked_but_not_recomputed(self):
        loaded = load_mutation(
            lambda data: data["aggregates"]["regularities"]["okun"].__setitem__(
                "pooled_point_r", 0.125
            )
        )
        self.assertEqual(
            loaded.data["aggregates"]["regularities"]["okun"]["pooled_point_r"],
            0.125,
        )

    def test_accounting_aggregate_types_ranges_and_derivations_are_strict(self):
        cases = (
            ("formal_records_checked", True),
            ("invariant_ok_records", 301),
            ("invariant_ok_records", True),
            ("error_count", -1),
            ("warning_count", False),
            ("cash_conservation_ok_records", 301),
            ("max_abs_cash_drift", -1.0),
            ("max_relative_cash_drift", True),
        )
        for field, value in cases:
            with self.subTest(field=field, value=value):
                self.assertMutationRejected(
                    lambda data, field=field, value=value: data["aggregates"][
                        "accounting"
                    ].__setitem__(field, value),
                    f"$.aggregates.accounting.{field}",
                )

        for field in ACCOUNTING_FIELDS:
            frozen = load_raw_manifest()["aggregates"]["accounting"][field]
            changed = (
                frozen - 1
                if field in ("invariant_ok_records", "cash_conservation_ok_records")
                else frozen + 1
                if field in ACCOUNTING_FIELDS[:5]
                else frozen * 2
            )
            with self.subTest(derived_field=field):
                self.assertMutationRejected(
                    lambda data, field=field, changed=changed: data["aggregates"][
                        "accounting"
                    ].__setitem__(field, changed),
                    f"$.aggregates.accounting.{field}",
                    "derived value mismatch",
                )


class FrozenV1EvidenceTest(unittest.TestCase):
    def test_frozen_manifest_raw_bytes_match_independent_digest_pin(self):
        _assert_frozen_manifest_digest(BASELINE_PATH)

    def test_frozen_manifest_digest_guard_rejects_canonical_artifact_mutation(self):
        data = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
        data["runs"][0]["artifacts"][0]["sha256"] = "0" * 64
        canonical_mutation = (
            json.dumps(
                data,
                ensure_ascii=False,
                sort_keys=True,
                indent=2,
                allow_nan=False,
            )
            + "\n"
        )

        with tempfile.TemporaryDirectory() as temporary_directory:
            mutation_path = Path(temporary_directory) / "manifest.json"
            mutation_path.write_text(canonical_mutation, encoding="utf-8")

            with self.assertRaisesRegex(
                AssertionError, "frozen V1 manifest digest mismatch"
            ):
                _assert_frozen_manifest_digest(mutation_path)

    def test_frozen_manifest_has_exact_inventory_and_provenance(self):
        data = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))

        self.assertEqual(data["schema_version"], 1)
        self.assertEqual(data["baseline_id"], "v1-calibgrid-ls035-20260627")
        self.assertIs(data["run_level_reproducibility"], False)
        self.assertEqual(len(data["runs"]), 5)
        self.assertEqual(sum(len(run["artifacts"]) for run in data["runs"]), 325)
        self.assertEqual(
            sum(
                artifact["size_bytes"]
                for run in data["runs"]
                for artifact in run["artifacts"]
            ),
            73_648_786,
        )
        self.assertEqual(len(data["analysis_provenance"]["sources"]), 6)
        self.assertEqual(data["aggregates"]["calibration"]["scored_within_target"], 8)
        self.assertEqual(data["aggregates"]["calibration"]["scored_total"], 9)
        self.assertEqual(data["aggregates"]["accounting"]["formal_records_checked"], 300)

        for run in data["runs"]:
            artifacts = run["artifacts"]
            self.assertEqual(len(artifacts), 65)
            paths = [artifact["path"] for artifact in artifacts]
            self.assertEqual(paths, sorted(paths))
            for artifact in artifacts:
                self.assertRegex(artifact["sha256"], re.compile(r"^[0-9a-f]{64}$"))

    def test_frozen_scientific_evidence_matches_independent_full_precision_pins(self):
        data = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
        expected_calibration_by_seed = {
            12345: {
                "u_volatility": 2.011616907168508,
                "infl_persistence": -0.24781715890691342,
                "infl_persistence_lf": 0.49515803106720785,
                "output_persistence": 0.07721010453887528,
                "cons_rel_volatility": 0.7926760297971426,
                "inv_rel_volatility": 1.7099022349506463,
                "firm_revenue_skew": 3.1209598747596394,
                "income_gini": 0.41283746733018134,
                "wealth_gini": 0.7295121741235462,
                "mpc": 0.16869414034494276,
                "u_mean": 0.11440677966101694,
                "labor_share": 0.2727760551951088,
            },
            2026: {
                "u_volatility": 2.7723676534305564,
                "infl_persistence": -0.2892020275495794,
                "infl_persistence_lf": 0.4357201679661116,
                "output_persistence": 0.5171276814997325,
                "cons_rel_volatility": 1.1204516118985572,
                "inv_rel_volatility": 0.7810539123687049,
                "firm_revenue_skew": 3.1717415343175843,
                "income_gini": 0.41951602925510395,
                "wealth_gini": 0.7095859537317049,
                "mpc": 0.17110026932365416,
                "u_mean": 0.12959039548022597,
                "labor_share": 0.31112154283368887,
            },
            7777: {
                "u_volatility": 2.5895433218762993,
                "infl_persistence": 0.0316562048481356,
                "infl_persistence_lf": 0.7701635112627055,
                "output_persistence": 0.8990776567727108,
                "cons_rel_volatility": 1.0680023733977146,
                "inv_rel_volatility": 1.2328072698115,
                "firm_revenue_skew": 3.1327146444909855,
                "income_gini": 0.3964769246560929,
                "wealth_gini": 0.7153639407763839,
                "mpc": 0.1327710252402963,
                "u_mean": 0.12182203389830508,
                "labor_share": 0.2965385691606259,
            },
            31337: {
                "u_volatility": 3.098889105630226,
                "infl_persistence": -0.19316571998977966,
                "infl_persistence_lf": 0.4539466495218485,
                "output_persistence": -0.036543598793687196,
                "cons_rel_volatility": 0.6318382503204538,
                "inv_rel_volatility": 1.7398855559454642,
                "firm_revenue_skew": 3.0862099541146333,
                "income_gini": 0.41892238529914894,
                "wealth_gini": 0.7267672560762073,
                "mpc": 0.17437376929588985,
                "u_mean": 0.12146892655367232,
                "labor_share": 0.2581084530588447,
            },
            90210: {
                "u_volatility": 4.173302301962755,
                "infl_persistence": -0.31340816914841824,
                "infl_persistence_lf": 0.5324777356317685,
                "output_persistence": 0.722079790257701,
                "cons_rel_volatility": 0.9311721574240318,
                "inv_rel_volatility": 0.9375075284421905,
                "firm_revenue_skew": 3.2378252514790504,
                "income_gini": 0.4433990787336136,
                "wealth_gini": 0.7216131805350041,
                "mpc": 0.31301588122423507,
                "u_mean": 0.12323446327683617,
                "labor_share": 0.2983108305112315,
            },
        }
        expected_calibration_aggregates = {
            "u_volatility": {
                "valid_runs": 5,
                "mean": 2.929143858013669,
                "population_stddev": 0.7153330260422358,
                "abs_z": 2.7152397633561147,
                "within_target": False,
            },
            "infl_persistence": {
                "valid_runs": 5,
                "mean": -0.20238737414931102,
                "population_stddev": 0.12392554384446867,
                "abs_z": None,
                "within_target": None,
            },
            "infl_persistence_lf": {
                "valid_runs": 5,
                "mean": 0.5374932190899284,
                "population_stddev": 0.12107078202493672,
                "abs_z": 0.25002712364028623,
                "within_target": True,
            },
            "output_persistence": {
                "valid_runs": 5,
                "mean": 0.43579032685506647,
                "population_stddev": 0.3619092939766185,
                "abs_z": 0.4526344228502216,
                "within_target": True,
            },
            "cons_rel_volatility": {
                "valid_runs": 5,
                "mean": 0.90882808456758,
                "population_stddev": 0.17935155267799804,
                "abs_z": 1.2353123382703202,
                "within_target": True,
            },
            "inv_rel_volatility": {
                "valid_runs": 5,
                "mean": 1.2802313003037011,
                "population_stddev": 0.39109738784672915,
                "abs_z": 1.1465124664641992,
                "within_target": True,
            },
            "firm_revenue_skew": {
                "valid_runs": 5,
                "mean": 3.1498902518323786,
                "population_stddev": 0.05176329052841541,
                "abs_z": 0.4332601678882524,
                "within_target": True,
            },
            "income_gini": {
                "valid_runs": 5,
                "mean": 0.41823037705482813,
                "population_stddev": 0.015085698444210068,
                "abs_z": 0.47050628424713525,
                "within_target": True,
            },
            "wealth_gini": {
                "valid_runs": 5,
                "mean": 0.7205685010485693,
                "population_stddev": 0.007310389871793279,
                "abs_z": 1.294314989514307,
                "within_target": True,
            },
            "mpc": {
                "valid_runs": 5,
                "mean": 0.19199101708580363,
                "population_stddev": 0.062359538807690976,
                "abs_z": 1.0400449145709818,
                "within_target": True,
            },
            "u_mean": {
                "valid_runs": 5,
                "mean": 0.1221045197740113,
                "population_stddev": 0.004838472636429557,
                "abs_z": None,
                "within_target": None,
            },
            "labor_share": {
                "valid_runs": 5,
                "mean": 0.28737109015189993,
                "population_stddev": 0.019168315356988052,
                "abs_z": None,
                "within_target": None,
            },
        }
        expected_regularity_by_seed = {
            12345: {
                "okun": {
                    "lag": 1,
                    "r": -0.5378961146582751,
                    "paired_observations": 46,
                },
                "phillips": {
                    "lag": 2,
                    "r": -0.3010155489114565,
                    "paired_observations": 46,
                },
            },
            2026: {
                "okun": {
                    "lag": 0,
                    "r": -0.2964624658655661,
                    "paired_observations": 47,
                },
                "phillips": {
                    "lag": 1,
                    "r": -0.3206089050943422,
                    "paired_observations": 47,
                },
            },
            7777: {
                "okun": {
                    "lag": 1,
                    "r": -0.41498712675767674,
                    "paired_observations": 46,
                },
                "phillips": {
                    "lag": 2,
                    "r": -0.22104979479101,
                    "paired_observations": 46,
                },
            },
            31337: {
                "okun": {
                    "lag": 1,
                    "r": -0.21362398008945394,
                    "paired_observations": 46,
                },
                "phillips": {
                    "lag": 0,
                    "r": -0.36775766153956724,
                    "paired_observations": 48,
                },
            },
            90210: {
                "okun": {
                    "lag": 0,
                    "r": -0.11781029014936181,
                    "paired_observations": 47,
                },
                "phillips": {
                    "lag": 0,
                    "r": -0.21932792050148991,
                    "paired_observations": 48,
                },
            },
        }
        expected_regularity_aggregates = {
            "okun": {
                "valid_runs": 5,
                "negative_runs": 5,
                "mean_run_r": -0.31615599550406676,
                "population_stddev_run_r": 0.1477686983597346,
                "pooled_point_r": -0.2448413692587782,
                "pooled_observations": 232,
            },
            "phillips": {
                "valid_runs": 5,
                "negative_runs": 5,
                "mean_run_r": -0.2859519661675732,
                "population_stddev_run_r": 0.05791587355200685,
                "pooled_point_r": -0.2747699124973403,
                "pooled_observations": 235,
            },
        }
        expected_accounting_by_seed = {
            12345: {
                "formal_records_checked": 60,
                "invariant_ok_records": 60,
                "error_count": 0,
                "warning_count": 0,
                "cash_conservation_ok_records": 60,
                "max_abs_exp_vs_prod": 3.4924596548080444e-10,
                "max_abs_exp_vs_income": 3.4924596548080444e-10,
                "max_abs_prod_vs_income": 2.9103830456733704e-11,
                "max_abs_department_flow_residual": 1.862645149230957e-09,
                "max_abs_cash_drift": 0.84232072904706,
                "max_relative_cash_drift": 2.983093750637874e-08,
            },
            2026: {
                "formal_records_checked": 60,
                "invariant_ok_records": 60,
                "error_count": 0,
                "warning_count": 0,
                "cash_conservation_ok_records": 60,
                "max_abs_exp_vs_prod": 4.94765117764473e-10,
                "max_abs_exp_vs_income": 4.94765117764473e-10,
                "max_abs_prod_vs_income": 2.9103830456733704e-11,
                "max_abs_department_flow_residual": 1.0477378964424133e-09,
                "max_abs_cash_drift": 0.6217132620513439,
                "max_relative_cash_drift": 2.2018077551503003e-08,
            },
            7777: {
                "formal_records_checked": 60,
                "invariant_ok_records": 60,
                "error_count": 0,
                "warning_count": 0,
                "cash_conservation_ok_records": 60,
                "max_abs_exp_vs_prod": 2.0372681319713593e-10,
                "max_abs_exp_vs_income": 2.0372681319713593e-10,
                "max_abs_prod_vs_income": 2.9103830456733704e-11,
                "max_abs_department_flow_residual": 1.9208528101444244e-09,
                "max_abs_cash_drift": 0.7123904265463352,
                "max_relative_cash_drift": 2.5229429303037854e-08,
            },
            31337: {
                "formal_records_checked": 60,
                "invariant_ok_records": 60,
                "error_count": 0,
                "warning_count": 0,
                "cash_conservation_ok_records": 60,
                "max_abs_exp_vs_prod": 2.9103830456733704e-10,
                "max_abs_exp_vs_income": 2.9103830456733704e-10,
                "max_abs_prod_vs_income": 2.9103830456733704e-11,
                "max_abs_department_flow_residual": 1.3969838619232178e-09,
                "max_abs_cash_drift": 0.866063192486763,
                "max_relative_cash_drift": 3.0671777352535394e-08,
            },
            90210: {
                "formal_records_checked": 60,
                "invariant_ok_records": 60,
                "error_count": 0,
                "warning_count": 0,
                "cash_conservation_ok_records": 60,
                "max_abs_exp_vs_prod": 2.6193447411060333e-10,
                "max_abs_exp_vs_income": 2.6193447411060333e-10,
                "max_abs_prod_vs_income": 2.9103830456733704e-11,
                "max_abs_department_flow_residual": 2.153683453798294e-09,
                "max_abs_cash_drift": 1.0151446126401424,
                "max_relative_cash_drift": 3.5951488344380004e-08,
            },
        }
        expected_accounting_aggregate = {
            "formal_records_checked": 300,
            "invariant_ok_records": 300,
            "error_count": 0,
            "warning_count": 0,
            "cash_conservation_ok_records": 300,
            "max_abs_exp_vs_prod": 4.94765117764473e-10,
            "max_abs_exp_vs_income": 4.94765117764473e-10,
            "max_abs_prod_vs_income": 2.9103830456733704e-11,
            "max_abs_department_flow_residual": 2.153683453798294e-09,
            "max_abs_cash_drift": 1.0151446126401424,
            "max_relative_cash_drift": 3.5951488344380004e-08,
        }

        for run in data["runs"]:
            seed = run["seed"]
            self.assertEqual(
                run["results"]["calibration_moments"],
                expected_calibration_by_seed[seed],
            )
            self.assertEqual(
                run["results"]["regularities"],
                expected_regularity_by_seed[seed],
            )
            self.assertEqual(
                run["results"]["accounting"],
                expected_accounting_by_seed[seed],
            )

        calibration = data["aggregates"]["calibration"]
        self.assertEqual(calibration["metrics"], expected_calibration_aggregates)
        self.assertEqual(calibration["scored_within_target"], 8)
        self.assertEqual(calibration["scored_total"], 9)
        self.assertEqual(calibration["mean_abs_z"], 1.004205830089091)
        self.assertEqual(calibration["display_mean_abs_z"], "1.00")
        self.assertEqual(
            data["aggregates"]["regularities"],
            expected_regularity_aggregates,
        )
        self.assertEqual(
            data["aggregates"]["accounting"],
            expected_accounting_aggregate,
        )

    def test_manifest_bytes_are_canonical_json(self):
        manifest_text = BASELINE_PATH.read_text(encoding="utf-8")
        data = json.loads(manifest_text)
        expected = (
            json.dumps(
                data,
                ensure_ascii=False,
                sort_keys=True,
                indent=2,
                allow_nan=False,
            )
            + "\n"
        )

        self.assertEqual(manifest_text, expected)


class FrozenV1PrivateBuilderTest(unittest.TestCase):
    def test_pinned_module_executes_verified_source_instead_of_valid_cached_bytecode(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            source = Path(temporary_directory) / "analysis.py"
            source.write_text("VALUE = 'cached'\n", encoding="utf-8")
            source_stat = source.stat()
            py_compile.compile(
                str(source),
                doraise=True,
                invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP,
            )
            source.write_text("VALUE = 'source'\n", encoding="utf-8")
            os.utime(
                source,
                ns=(source_stat.st_atime_ns, source_stat.st_mtime_ns),
            )

            module = baseline_builder._load_pinned_module("_cache_hazard", source)

            self.assertEqual(module.VALUE, "source")

    def test_create_only_publication_creates_nested_parent(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            output = Path(temporary_directory) / "nested" / "baseline" / "manifest.json"
            payload = b"frozen evidence\n"

            baseline_builder._publish_create_only(output, payload)

            self.assertEqual(output.read_bytes(), payload)
            self.assertEqual(list(output.parent.glob(f".{output.name}.*")), [])

    def test_create_only_publication_preserves_preexisting_destination(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            output = Path(temporary_directory) / "baseline" / "manifest.json"
            output.parent.mkdir(parents=True)
            original = b"existing baseline\n"
            output.write_bytes(original)

            with self.assertRaises(FileExistsError):
                baseline_builder._publish_create_only(output, b"replacement\n")

            self.assertEqual(output.read_bytes(), original)
            self.assertEqual(list(output.parent.glob(f".{output.name}.*")), [])

    def test_main_accepts_argv_returns_zero_and_publishes_canonical_json(self):
        manifest = {"baseline_id": "test", "schema_version": 1}
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            v1_root = root / "v1"
            v1_root.mkdir()
            output = root / "nested" / "baseline" / "manifest.json"
            with mock.patch.object(
                baseline_builder,
                "build_manifest",
                return_value=manifest,
            ):
                result = baseline_builder.main(
                    ["--v1-root", str(v1_root), "--output", str(output)]
                )

            self.assertEqual(result, 0)
            self.assertEqual(
                output.read_text(encoding="utf-8"),
                json.dumps(
                    manifest,
                    ensure_ascii=False,
                    sort_keys=True,
                    indent=2,
                    allow_nan=False,
                )
                + "\n",
            )

    def test_main_rejects_canonical_output_inside_v1_before_filesystem_mutation(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            v1_root = root / "v1"
            v1_root.mkdir()
            output_link = root / "output-link"
            output_link.symlink_to(v1_root, target_is_directory=True)
            cases = (
                v1_root,
                v1_root / "new.json",
                output_link / "new.json",
            )

            def assert_rejected_without_side_effects(output):
                before = tuple(
                    sorted(path.relative_to(v1_root) for path in v1_root.rglob("*"))
                )
                with (
                    mock.patch.object(
                        baseline_builder.os.path,
                        "lexists",
                        side_effect=AssertionError("lexists called before containment guard"),
                    ),
                    mock.patch.object(
                        baseline_builder,
                        "build_manifest",
                        side_effect=AssertionError("builder called for contained output"),
                    ),
                    mock.patch.object(
                        baseline_builder,
                        "_publish_create_only",
                        side_effect=AssertionError("publisher called for contained output"),
                    ),
                    redirect_stderr(io.StringIO()),
                    self.assertRaises(SystemExit) as raised,
                ):
                    baseline_builder.main(
                        ["--v1-root", str(v1_root), "--output", str(output)]
                )

                self.assertEqual(raised.exception.code, 2)
                after = tuple(
                    sorted(path.relative_to(v1_root) for path in v1_root.rglob("*"))
                )
                self.assertEqual(after, before)

            for output in cases:
                with self.subTest(output=output):
                    assert_rejected_without_side_effects(output)

    def test_main_normalizes_resolve_symlink_loops_before_side_effects(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            v1_root = root / "v1"
            v1_root.mkdir()
            v1_loop = root / "v1-loop"
            v1_loop.symlink_to(v1_loop, target_is_directory=True)
            output_loop = root / "output-loop"
            output_loop.symlink_to(output_loop)
            cases = (
                (v1_loop, root / "manifest.json"),
                (v1_root, output_loop),
            )

            def assert_resolve_failure_is_normalized(case_v1_root, output):
                stderr = io.StringIO()
                with (
                    mock.patch.object(
                        baseline_builder.os.path,
                        "lexists",
                        side_effect=AssertionError("lexists called after resolve failure"),
                    ),
                    mock.patch.object(
                        baseline_builder,
                        "build_manifest",
                        side_effect=AssertionError("builder called after resolve failure"),
                    ),
                    mock.patch.object(
                        baseline_builder,
                        "_publish_create_only",
                        side_effect=AssertionError("publisher called after resolve failure"),
                    ),
                    redirect_stderr(stderr),
                    self.assertRaises(SystemExit) as raised,
                ):
                    baseline_builder.main(
                        [
                            "--v1-root",
                            str(case_v1_root),
                            "--output",
                            str(output),
                        ]
                    )

                self.assertEqual(raised.exception.code, 2)
                self.assertNotIn("Traceback", stderr.getvalue())

            for case_v1_root, output in cases:
                with self.subTest(v1_root=case_v1_root, output=output):
                    assert_resolve_failure_is_normalized(case_v1_root, output)

    def test_main_reports_publication_race_as_stable_usage_error(self):
        manifest = {"baseline_id": "test", "schema_version": 1}
        winner = b"competing winner\n"
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            v1_root = root / "v1"
            v1_root.mkdir()
            output = root / "baseline" / "manifest.json"
            stderr = io.StringIO()

            def install_competing_winner(_temporary_path, destination):
                Path(destination).write_bytes(winner)
                raise FileExistsError("publication race")

            with (
                mock.patch.object(
                    baseline_builder,
                    "build_manifest",
                    return_value=manifest,
                ),
                mock.patch.object(
                    baseline_builder.os,
                    "link",
                    side_effect=install_competing_winner,
                ),
                redirect_stderr(stderr),
                self.assertRaises(SystemExit) as raised,
            ):
                baseline_builder.main(
                    ["--v1-root", str(v1_root), "--output", str(output)]
                )

            self.assertEqual(raised.exception.code, 2)
            self.assertIn(
                f"refusing to overwrite existing baseline: {output.absolute()}",
                stderr.getvalue(),
            )
            self.assertNotIn("Traceback", stderr.getvalue())
            self.assertEqual(output.read_bytes(), winner)
            self.assertEqual(list(output.parent.glob(f".{output.name}.*")), [])
