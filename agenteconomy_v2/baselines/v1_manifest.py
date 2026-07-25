from __future__ import annotations

import json
import math
import re
import statistics
from dataclasses import dataclass
from pathlib import Path
from typing import Any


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


_TOP_LEVEL_KEYS = (
    "schema_version",
    "baseline_id",
    "claim_scope",
    "run_level_reproducibility",
    "artifact_root_layout",
    "runtime_provenance",
    "analysis_provenance",
    "metric_definitions",
    "runs",
    "aggregates",
    "limitations",
)

_RUNTIME_REASONS = {
    "runtime_commit": (
        "run directories created on 2026-06-27 contain no embedded commit metadata"
    ),
    "runtime_config": (
        "run directories created on 2026-06-27 contain no embedded configuration "
        "metadata"
    ),
}

_ANALYSIS_SOURCE_PINS = (
    (
        "accounting_invariants",
        "formula_reference_only",
        "agenteconomy/utils/accounting_invariants.py",
        37394,
        "879bbc788988d2b7518ccaa3da004e7ca0380202972036c78500d851940a953f",
    ),
    (
        "calibration",
        "post_hoc_analysis",
        "tools/calibration_table.py",
        9760,
        "05a89d04b0fc18722e7cc9772a21ea0130c084070078d594a41e341be712c227",
    ),
    (
        "cash_conservation",
        "formula_reference_only",
        "agenteconomy/simulation/simulator.py",
        298839,
        "7d2e349782848ff63993e153d1c7053404eb0bd19f8a94556aee0346ad4197fc",
    ),
    (
        "gdp_accounting",
        "formula_reference_only",
        "agenteconomy/center/Ecocenter.py",
        171774,
        "88ae1842e95b2ff5aa853a1797ee20e6b960a953525c17471945567c20570d8a",
    ),
    (
        "llm_comparison",
        "post_hoc_analysis",
        "tools/plot_llm_results.py",
        7874,
        "95b68718e1a9afcbbb2ab81f5732bfd9aea9ca13e216858d5bd73084cb5ce453",
    ),
    (
        "regularities",
        "post_hoc_analysis",
        "tools/plot_negative_regularities.py",
        4816,
        "7701946b198c657ec7d0e2463d93682e30bda259100f9ff1bcaac628cf47e897",
    ),
)

_RUN_PINS = (
    (
        12345,
        "20260627_171326",
        "calibgrid_12345_ls035/run_20260627_171326",
        14_735_838,
    ),
    (
        2026,
        "20260627_172358",
        "calibgrid_2026_ls035/run_20260627_172358",
        14_651_500,
    ),
    (
        7777,
        "20260627_173738",
        "calibgrid_7777_ls035/run_20260627_173738",
        14_747_847,
    ),
    (
        31337,
        "20260627_174934",
        "calibgrid_31337_ls035/run_20260627_174934",
        14_742_921,
    ),
    (
        90210,
        "20260627_180036",
        "calibgrid_90210_ls035/run_20260627_180036",
        14_770_680,
    ),
)

_RUN_KEYS = (
    "seed",
    "seed_source",
    "run_id",
    "artifact_prefix",
    "formal_records",
    "preheat_records",
    "stage_event_logs",
    "artifacts",
    "results",
)

_ARTIFACT_KEYS = ("path", "kind", "size_bytes", "sha256")
_ARTIFACT_AGGREGATE_KEYS = ("run_count", "artifact_count", "size_bytes")
_GLOBAL_ARTIFACT_TOTALS = (5, 325, 73_648_786)

_METRIC_DEFINITION_KEYS = (
    "numeric_comparison",
    "calibration",
    "regularities",
    "accounting",
)
_NUMERIC_COMPARISON_PINS = (("rel_tol", 1e-12), ("abs_tol", 1e-12))
_MEASUREMENT_WINDOW_PINS = (
    ("first_month", 13),
    ("last_month", 60),
    ("source_snapshots", 48),
)
_CALIBRATION_KEYS = (
    "formula_version",
    "drop_first_records",
    "measurement_window",
    "cross_run_mean",
    "cross_run_dispersion",
    "score_formula",
    "within_target_threshold",
    "result_nonfinite",
    "cross_run_nulls",
    "zero_valid_runs",
    "one_valid_run_stddev",
    "scored_denominator",
    "mean_abs_z_formula",
    "metrics",
)
_CALIBRATION_PINS = (
    ("formula_version", "v1-calibration-table-2026-07-13"),
    ("drop_first_records", 12),
    ("cross_run_mean", "statistics_mean"),
    ("cross_run_dispersion", "statistics_pstdev"),
    ("score_formula", "abs_mean_minus_target_over_tolerance"),
    ("within_target_threshold", 1.5),
    ("result_nonfinite", "json_null"),
    ("cross_run_nulls", "exclude"),
    ("zero_valid_runs", "all_derived_values_null"),
    ("one_valid_run_stddev", 0.0),
    ("scored_denominator", "scored_metrics_with_non_null_abs_z"),
    ("mean_abs_z_formula", "statistics_mean_of_scored_non_null_abs_z"),
)
_CALIBRATION_METRIC_KEYS = (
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
_CALIBRATION_METRIC_PINS = (
    (
        "u_volatility",
        ("labor_market.unemployment_rate",),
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
        ("macro.inflation_rate",),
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
        ("macro.inflation_rate",),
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
        ("macro.real_gdp",),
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
        (
            "macro.gdp_comprehensive.expenditure_components.consumption.total",
            "macro.real_gdp",
        ),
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
        (
            "macro.gdp_comprehensive.expenditure_components.investment.total_investment",
            "macro.gdp_comprehensive.expenditure_components.investment.inventory_investment",
            "macro.real_gdp",
        ),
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
        ("details.firm_financials.*.monthly_income",),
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
        ("household.by_household.*.income.total",),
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
        ("household.by_household.*.balance",),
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
        (
            "household.by_household.*.income.total",
            "household.by_household.*.consumption.total",
        ),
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
        ("labor_market.unemployment_rate",),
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
        ("macro.labor_share",),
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
_CALIBRATION_IDS = tuple(row[0] for row in _CALIBRATION_METRIC_PINS)

_REGULARITY_KEYS = (
    "formula_version",
    "drop_first_records",
    "measurement_window",
    "candidate_lags",
    "correlation",
    "minimum_pairs",
    "selection",
    "pooled_method",
    "metrics",
)
_REGULARITY_PINS = (
    ("formula_version", "v1-best-negative-lag-2026-07-13"),
    ("drop_first_records", 12),
    ("correlation", "pearson_pairwise_nan_filtered"),
    ("minimum_pairs", 4),
    ("selection", "minimum_valid_r_then_lowest_lag"),
    (
        "pooled_method",
        "concatenate_each_run_at_its_selected_lag_then_pearson",
    ),
)
_REGULARITY_METRIC_KEYS = (
    "x_source_path",
    "y_source_path",
    "x_transform",
    "y_transform",
    "unit_x",
    "unit_y",
)
_REGULARITY_METRIC_PINS = (
    (
        "okun",
        (
            "labor_market.unemployment_rate",
            "macro.real_gdp",
            "first_difference_times_100",
            "positive_natural_log_first_difference_times_100",
            "percentage_points",
            "percent_growth",
        ),
    ),
    (
        "phillips",
        (
            "labor_market.unemployment_rate",
            "macro.inflation_rate",
            "linear_detrend_times_100",
            "linear_detrend_times_100",
            "percentage_points",
            "percent",
        ),
    ),
)
_REGULARITY_IDS = tuple(row[0] for row in _REGULARITY_METRIC_PINS)

_ACCOUNTING_DEFINITION_KEYS = (
    "formula_version",
    "record_window",
    "burnin_applied",
    "source_paths",
    "relative_cash_drift_formula",
    "cash_ok_formula",
    "embedded_cash_values_are_authoritative",
)
_ACCOUNTING_DEFINITION_PINS = (
    ("formula_version", "v1-accounting-snapshot-2026-06-27"),
    ("burnin_applied", False),
    (
        "relative_cash_drift_formula",
        "abs_embedded_drift_over_max_abs_embedded_baseline_or_one",
    ),
    (
        "cash_ok_formula",
        "abs_drift_lte_max_abs_baseline_times_1e-6_or_1e-3",
    ),
    ("embedded_cash_values_are_authoritative", True),
)
_ACCOUNTING_RECORD_WINDOW_PINS = (
    ("first_month", 1),
    ("last_month", 60),
    ("formal_records_per_run", 60),
)
_ACCOUNTING_SOURCE_PATH_PINS = (
    ("gdp_expenditure", "macro.gdp_comprehensive.gdp_by_method.expenditure"),
    ("gdp_production", "macro.gdp_comprehensive.gdp_by_method.production"),
    ("gdp_income", "macro.gdp_comprehensive.gdp_by_method.income"),
    (
        "exp_vs_prod",
        "macro.gdp_comprehensive.gdp_by_method.discrepancy.exp_vs_prod",
    ),
    (
        "exp_vs_income",
        "macro.gdp_comprehensive.gdp_by_method.discrepancy.exp_vs_income",
    ),
    (
        "prod_vs_income",
        "macro.gdp_comprehensive.gdp_by_method.discrepancy.prod_vs_income",
    ),
    ("invariant_ok", "details.accounting_invariants.ok"),
    ("errors", "details.accounting_invariants.errors"),
    ("warnings", "details.accounting_invariants.warnings"),
    (
        "department_flow_residual",
        "details.accounting_invariants.metrics.department_flow_summary."
        "total_net_flow_residual",
    ),
    (
        "ledger_total_cash",
        "details.accounting_invariants.metrics.ledger_total_cash",
    ),
    (
        "cash_baseline_month",
        "details.accounting_invariants.cash_conservation.baseline_month",
    ),
    (
        "cash_baseline_total",
        "details.accounting_invariants.cash_conservation.baseline_total_cash",
    ),
    (
        "cash_total",
        "details.accounting_invariants.cash_conservation.total_cash",
    ),
    ("cash_drift", "details.accounting_invariants.cash_conservation.drift"),
    ("cash_ok", "details.accounting_invariants.cash_conservation.ok"),
)

_LIMITATION_PINS = (
    ("runtime_commit", "unknown"),
    ("runtime_config", "unknown"),
    ("seed_semantics", "historical_directory_label_only"),
    ("run_reproducibility", "not_claimed"),
    ("raw_artifacts_in_repository", False),
    ("artifact_verification_requires_external_root", True),
    ("analysis_verification_requires_external_root", True),
    ("pooled_regularities_recomputable_from_manifest", False),
    ("filesystem_race_detection", "metadata_based_not_adversarial"),
    ("v2_accounting_closure", "not_claimed"),
    ("v1_mechanism_migration", "selective_not_implied_by_baseline"),
)

_RUN_RESULT_KEYS = ("calibration_moments", "regularities", "accounting")
_REGULARITY_RUN_RESULT_KEYS = ("lag", "r", "paired_observations")
_ACCOUNTING_RESULT_KEYS = (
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
_ACCOUNTING_COUNT_KEYS = _ACCOUNTING_RESULT_KEYS[:5]
_ACCOUNTING_MAX_KEYS = _ACCOUNTING_RESULT_KEYS[5:]

_AGGREGATE_KEYS = ("artifacts", "calibration", "regularities", "accounting")
_CALIBRATION_AGGREGATE_KEYS = (
    "metrics",
    "scored_within_target",
    "scored_total",
    "mean_abs_z",
    "display_mean_abs_z",
)
_CALIBRATION_METRIC_AGGREGATE_KEYS = (
    "valid_runs",
    "mean",
    "population_stddev",
    "abs_z",
    "within_target",
)
_REGULARITY_AGGREGATE_KEYS = (
    "valid_runs",
    "negative_runs",
    "mean_run_r",
    "population_stddev_run_r",
    "pooled_point_r",
    "pooled_observations",
)

_SHA256_PATTERN = re.compile(r"[0-9a-f]{64}\Z")
_GIT_COMMIT_PATTERN = re.compile(r"[0-9a-f]{40}\Z")


def _error(path: str, message: str) -> ManifestValidationError:
    return ManifestValidationError(f"{path}: {message}")


def _mapping(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _error(path, "expected object")
    return value


def _list(value: Any, path: str) -> list[Any]:
    if not isinstance(value, list):
        raise _error(path, "expected array")
    return value


def _string(value: Any, path: str) -> str:
    if not isinstance(value, str) or not value:
        raise _error(path, "expected non-empty string")
    return value


def _bool(value: Any, path: str) -> bool:
    if not isinstance(value, bool):
        raise _error(path, "expected boolean")
    return value


def _integer(value: Any, path: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise _error(path, "expected integer")
    return value


def _finite_number(value: Any, path: str) -> int | float:
    if isinstance(value, bool):
        raise _error(path, "expected finite number")
    if isinstance(value, int):
        return value
    if not isinstance(value, float):
        raise _error(path, "expected finite number")
    if not math.isfinite(value):
        raise _error(path, "expected finite number")
    return value


def _nullable_finite_number(value: Any, path: str) -> int | float | None:
    if value is None:
        return None
    return _finite_number(value, path)


def _exact_keys(
    value: dict[str, Any], expected: tuple[str, ...], path: str
) -> None:
    expected_set = set(expected)
    for key in expected:
        if key not in value:
            raise _error(f"{path}.{key}", "missing field")
    if any(key not in expected_set for key in value):
        raise _error(path, "unexpected fields")


def _sha256(value: Any, path: str) -> str:
    text = _string(value, path)
    if _SHA256_PATTERN.fullmatch(text) is None:
        raise _error(path, "expected lowercase SHA-256")
    return text


def _git_commit(value: Any, path: str) -> str:
    text = _string(value, path)
    if _GIT_COMMIT_PATTERN.fullmatch(text) is None:
        raise _error(path, "expected lowercase Git commit")
    return text


def _relative_posix_path(value: Any, path: str) -> str:
    text = _string(value, path)
    parts = text.split("/")
    if text.startswith("/") or "\\" in text or any(
        part in ("", ".", "..") for part in parts
    ):
        raise _error(path, "expected relative POSIX path")
    return text


def _frozen_equal(actual: Any, expected: Any, path: str) -> None:
    both_numbers = all(
        isinstance(value, (int, float)) and not isinstance(value, bool)
        for value in (actual, expected)
    )
    if actual != expected or (
        not both_numbers and type(actual) is not type(expected)
    ):
        raise _error(path, "does not match frozen baseline")


def _validate_frozen_scalar(actual: Any, expected: Any, path: str) -> None:
    if expected is None:
        if actual is not None:
            raise _error(path, "does not match frozen baseline")
        return
    if isinstance(expected, bool):
        validated = _bool(actual, path)
    elif isinstance(expected, int):
        validated = _integer(actual, path)
    elif isinstance(expected, float):
        validated = _finite_number(actual, path)
    else:
        validated = _string(actual, path)
    _frozen_equal(validated, expected, path)


def _validate_pinned_mapping(value: Any, pins: tuple[tuple[str, Any], ...], path: str) -> None:
    record = _mapping(value, path)
    _exact_keys(record, tuple(field for field, _expected in pins), path)
    for field, expected in pins:
        _validate_frozen_scalar(record[field], expected, f"{path}.{field}")


def _validate_calibration_metric_definition(
    value: Any, expected: tuple[Any, ...], path: str
) -> None:
    record = _mapping(value, path)
    _exact_keys(record, _CALIBRATION_METRIC_KEYS, path)

    metric_id = _string(record["id"], f"{path}.id")
    source_paths_value = _list(record["source_paths"], f"{path}.source_paths")
    if not source_paths_value:
        raise _error(f"{path}.source_paths", "expected non-empty array")
    source_paths = tuple(
        _relative_posix_path(item, f"{path}.source_paths[{index}]")
        for index, item in enumerate(source_paths_value)
    )
    source_path_policy = _string(
        record["source_path_policy"], f"{path}.source_path_policy"
    )
    if source_path_policy not in ("all", "primary_then_fallback"):
        raise _error(f"{path}.source_path_policy", "invalid source path policy")
    unit = _string(record["unit"], f"{path}.unit")
    transform = _string(record["transform"], f"{path}.transform")
    window = _string(record["window"], f"{path}.window")
    if window not in (
        "measurement_months_13_60",
        "final_measurement_month_60",
    ):
        raise _error(f"{path}.window", "invalid measurement window")

    source_snapshots = _integer(
        record["source_snapshots"], f"{path}.source_snapshots"
    )
    if source_snapshots <= 0:
        raise _error(f"{path}.source_snapshots", "expected positive integer")

    derived_observations = record["derived_observations"]
    if derived_observations is not None:
        derived_observations = _integer(
            derived_observations, f"{path}.derived_observations"
        )
        if derived_observations < 0:
            raise _error(
                f"{path}.derived_observations", "expected non-negative integer or null"
            )

    estimation_observations = _integer(
        record["estimation_observations"], f"{path}.estimation_observations"
    )
    if estimation_observations < 0:
        raise _error(
            f"{path}.estimation_observations", "expected non-negative integer"
        )

    expected_entities = record["expected_entities"]
    if expected_entities is not None:
        expected_entities = _integer(expected_entities, f"{path}.expected_entities")
        if expected_entities <= 0:
            raise _error(
                f"{path}.expected_entities", "expected positive integer or null"
            )

    target = _finite_number(record["target"], f"{path}.target")
    tolerance = _finite_number(record["tolerance"], f"{path}.tolerance")
    if tolerance <= 0:
        raise _error(f"{path}.tolerance", "expected positive finite number")
    scored = _bool(record["scored"], f"{path}.scored")
    note = _string(record["note"], f"{path}.note")

    actual = (
        metric_id,
        source_paths,
        source_path_policy,
        unit,
        transform,
        window,
        source_snapshots,
        derived_observations,
        estimation_observations,
        expected_entities,
        target,
        tolerance,
        scored,
        note,
    )
    for field, actual_value, expected_value in zip(
        _CALIBRATION_METRIC_KEYS, actual, expected
    ):
        _frozen_equal(actual_value, expected_value, f"{path}.{field}")


def _validate_metric_definitions(value: Any) -> None:
    path = "$.metric_definitions"
    definitions = _mapping(value, path)
    _exact_keys(definitions, _METRIC_DEFINITION_KEYS, path)

    _validate_pinned_mapping(
        definitions["numeric_comparison"],
        _NUMERIC_COMPARISON_PINS,
        f"{path}.numeric_comparison",
    )

    calibration_path = f"{path}.calibration"
    calibration = _mapping(definitions["calibration"], calibration_path)
    _exact_keys(calibration, _CALIBRATION_KEYS, calibration_path)
    for field, expected in _CALIBRATION_PINS:
        _validate_frozen_scalar(
            calibration[field], expected, f"{calibration_path}.{field}"
        )
    _validate_pinned_mapping(
        calibration["measurement_window"],
        _MEASUREMENT_WINDOW_PINS,
        f"{calibration_path}.measurement_window",
    )
    metrics_path = f"{calibration_path}.metrics"
    metrics = _list(calibration["metrics"], metrics_path)
    if len(metrics) != len(_CALIBRATION_METRIC_PINS):
        raise _error(metrics_path, "expected 12 canonical metric definitions")
    for index, expected in enumerate(_CALIBRATION_METRIC_PINS):
        _validate_calibration_metric_definition(
            metrics[index], expected, f"{metrics_path}[{index}]"
        )

    regularities_path = f"{path}.regularities"
    regularities = _mapping(definitions["regularities"], regularities_path)
    _exact_keys(regularities, _REGULARITY_KEYS, regularities_path)
    for field, expected in _REGULARITY_PINS:
        _validate_frozen_scalar(
            regularities[field], expected, f"{regularities_path}.{field}"
        )
    _validate_pinned_mapping(
        regularities["measurement_window"],
        _MEASUREMENT_WINDOW_PINS,
        f"{regularities_path}.measurement_window",
    )
    candidate_path = f"{regularities_path}.candidate_lags"
    candidate_lags = _list(regularities["candidate_lags"], candidate_path)
    validated_lags = tuple(
        _integer(lag, f"{candidate_path}[{index}]")
        for index, lag in enumerate(candidate_lags)
    )
    _frozen_equal(validated_lags, (0, 1, 2, 3), candidate_path)

    regularity_metrics_path = f"{regularities_path}.metrics"
    regularity_metrics = _mapping(
        regularities["metrics"], regularity_metrics_path
    )
    _exact_keys(regularity_metrics, _REGULARITY_IDS, regularity_metrics_path)
    for metric_id, expected_values in _REGULARITY_METRIC_PINS:
        metric_path = f"{regularity_metrics_path}.{metric_id}"
        metric = _mapping(regularity_metrics[metric_id], metric_path)
        _exact_keys(metric, _REGULARITY_METRIC_KEYS, metric_path)
        for field, expected in zip(_REGULARITY_METRIC_KEYS, expected_values):
            actual = _string(metric[field], f"{metric_path}.{field}")
            if field.endswith("source_path"):
                actual = _relative_posix_path(actual, f"{metric_path}.{field}")
            _frozen_equal(actual, expected, f"{metric_path}.{field}")

    accounting_path = f"{path}.accounting"
    accounting = _mapping(definitions["accounting"], accounting_path)
    _exact_keys(accounting, _ACCOUNTING_DEFINITION_KEYS, accounting_path)
    for field, expected in _ACCOUNTING_DEFINITION_PINS:
        _validate_frozen_scalar(
            accounting[field], expected, f"{accounting_path}.{field}"
        )
    _validate_pinned_mapping(
        accounting["record_window"],
        _ACCOUNTING_RECORD_WINDOW_PINS,
        f"{accounting_path}.record_window",
    )
    source_paths_path = f"{accounting_path}.source_paths"
    source_paths = _mapping(accounting["source_paths"], source_paths_path)
    _exact_keys(
        source_paths,
        tuple(field for field, _expected in _ACCOUNTING_SOURCE_PATH_PINS),
        source_paths_path,
    )
    for field, expected in _ACCOUNTING_SOURCE_PATH_PINS:
        actual = _relative_posix_path(source_paths[field], f"{source_paths_path}.{field}")
        _frozen_equal(actual, expected, f"{source_paths_path}.{field}")


def _validate_limitations(value: Any) -> None:
    _validate_pinned_mapping(value, _LIMITATION_PINS, "$.limitations")


def _validate_runtime_record(value: Any, path: str) -> dict[str, Any]:
    record = _mapping(value, path)
    _exact_keys(record, ("status", "value", "reason"), path)
    status = _string(record["status"], f"{path}.status")
    if status == "known":
        _string(record["value"], f"{path}.value")
        if record["reason"] is not None:
            raise _error(f"{path}.reason", "expected null for known provenance")
    elif status == "unknown":
        if record["value"] is not None:
            raise _error(f"{path}.value", "expected null for unknown provenance")
        _string(record["reason"], f"{path}.reason")
    else:
        raise _error(f"{path}.status", "invalid provenance status")
    return record


def _validate_runtime_provenance(value: Any) -> None:
    path = "$.runtime_provenance"
    provenance = _mapping(value, path)
    fields = ("runtime_commit", "runtime_config")
    _exact_keys(provenance, fields, path)
    for field in fields:
        record_path = f"{path}.{field}"
        record = _validate_runtime_record(provenance[field], record_path)
        if record["status"] != "unknown":
            raise _error(f"{record_path}.status", "does not match frozen baseline")
        if record["reason"] != _RUNTIME_REASONS[field]:
            raise _error(f"{record_path}.reason", "does not match frozen baseline")


def _validate_analysis_provenance(value: Any) -> tuple[DeclaredFile, ...]:
    path = "$.analysis_provenance"
    provenance = _mapping(value, path)
    _exact_keys(
        provenance,
        ("commit", "code_dirty", "source_root_layout", "sources"),
        path,
    )

    commit = _git_commit(provenance["commit"], f"{path}.commit")
    _frozen_equal(
        commit,
        "e8f727bd93eeaf8eb0b3436b7f0bc70134a79086",
        f"{path}.commit",
    )
    code_dirty = _bool(provenance["code_dirty"], f"{path}.code_dirty")
    _frozen_equal(code_dirty, False, f"{path}.code_dirty")
    source_root_layout = _string(
        provenance["source_root_layout"], f"{path}.source_root_layout"
    )
    _frozen_equal(
        source_root_layout,
        "v1_repository_root",
        f"{path}.source_root_layout",
    )

    sources_path = f"{path}.sources"
    sources = _list(provenance["sources"], sources_path)
    if len(sources) != len(_ANALYSIS_SOURCE_PINS):
        raise _error(sources_path, "expected six canonical source records")

    declared_files = []
    for index, expected in enumerate(_ANALYSIS_SOURCE_PINS):
        source_path = f"{sources_path}[{index}]"
        source = _mapping(sources[index], source_path)
        _exact_keys(
            source,
            ("id", "role", "path", "size_bytes", "sha256"),
            source_path,
        )
        source_id = _string(source["id"], f"{source_path}.id")
        role = _string(source["role"], f"{source_path}.role")
        if role not in ("post_hoc_analysis", "formula_reference_only"):
            raise _error(f"{source_path}.role", "invalid analysis source role")
        declared_path = _relative_posix_path(source["path"], f"{source_path}.path")
        size_bytes = _integer(source["size_bytes"], f"{source_path}.size_bytes")
        if size_bytes < 0:
            raise _error(f"{source_path}.size_bytes", "expected non-negative integer")
        digest = _sha256(source["sha256"], f"{source_path}.sha256")

        actual_fields = (source_id, role, declared_path, size_bytes, digest)
        field_names = ("id", "role", "path", "size_bytes", "sha256")
        for field_name, actual, pinned in zip(field_names, actual_fields, expected):
            if actual != pinned:
                raise _error(
                    f"{source_path}.{field_name}",
                    "does not match frozen baseline",
                )
        declared_files.append(DeclaredFile(declared_path, size_bytes, digest))

    return tuple(declared_files)


def _expected_artifact_names() -> tuple[str, ...]:
    values = [f"month_{month:04d}.json" for month in range(1, 61)]
    values.extend(f"preheat_{month:04d}.json" for month in range(4))
    values.append("stage_events.jsonl")
    return tuple(sorted(values))


def _expected_artifact_kind(basename: str) -> str:
    if basename.startswith("month_"):
        return "monthly_snapshot"
    if basename.startswith("preheat_"):
        return "preheat_snapshot"
    return "stage_event_log"


def _validate_regularity_run_result(value: Any, path: str) -> dict[str, Any]:
    result = _mapping(value, path)
    _exact_keys(result, _REGULARITY_RUN_RESULT_KEYS, path)
    lag = _integer(result["lag"], f"{path}.lag")
    if not 0 <= lag <= 3:
        raise _error(f"{path}.lag", "expected integer in range 0 through 3")
    correlation = _finite_number(result["r"], f"{path}.r")
    if not -1 <= correlation <= 1:
        raise _error(f"{path}.r", "expected finite number in range -1 through 1")
    paired_observations = _integer(
        result["paired_observations"], f"{path}.paired_observations"
    )
    if paired_observations <= 0:
        raise _error(f"{path}.paired_observations", "expected positive integer")
    return {
        "lag": lag,
        "r": correlation,
        "paired_observations": paired_observations,
    }


def _validate_accounting_result(value: Any, path: str) -> dict[str, Any]:
    result = _mapping(value, path)
    _exact_keys(result, _ACCOUNTING_RESULT_KEYS, path)

    validated: dict[str, Any] = {}
    for field in _ACCOUNTING_COUNT_KEYS:
        field_path = f"{path}.{field}"
        count = _integer(result[field], field_path)
        if field == "formal_records_checked":
            _frozen_equal(count, 60, field_path)
        elif count < 0:
            raise _error(field_path, "expected non-negative integer")
        elif field in ("invariant_ok_records", "cash_conservation_ok_records"):
            if count > 60:
                raise _error(field_path, "expected integer no greater than 60")
        validated[field] = count

    for field in _ACCOUNTING_MAX_KEYS:
        field_path = f"{path}.{field}"
        maximum = _finite_number(result[field], field_path)
        if maximum < 0:
            raise _error(field_path, "expected non-negative finite number")
        validated[field] = maximum
    return validated


def _validate_run_results(value: Any, path: str) -> dict[str, Any]:
    results = _mapping(value, path)
    _exact_keys(results, _RUN_RESULT_KEYS, path)

    calibration_path = f"{path}.calibration_moments"
    calibration = _mapping(results["calibration_moments"], calibration_path)
    _exact_keys(calibration, _CALIBRATION_IDS, calibration_path)
    calibration_values = {
        metric_id: _nullable_finite_number(
            calibration[metric_id], f"{calibration_path}.{metric_id}"
        )
        for metric_id in _CALIBRATION_IDS
    }

    regularities_path = f"{path}.regularities"
    regularities = _mapping(results["regularities"], regularities_path)
    _exact_keys(regularities, _REGULARITY_IDS, regularities_path)
    regularity_values = {
        metric_id: _validate_regularity_run_result(
            regularities[metric_id], f"{regularities_path}.{metric_id}"
        )
        for metric_id in _REGULARITY_IDS
    }

    accounting = _validate_accounting_result(
        results["accounting"], f"{path}.accounting"
    )
    return {
        "calibration_moments": calibration_values,
        "regularities": regularity_values,
        "accounting": accounting,
    }


def _validate_runs(
    value: Any,
) -> tuple[
    list[tuple[str, int, str]],
    tuple[int, int, int],
    list[dict[str, Any]],
]:
    runs_path = "$.runs"
    runs = _list(value, runs_path)
    if len(runs) != len(_RUN_PINS):
        raise _error(runs_path, "expected five canonical run records")

    expected_names = _expected_artifact_names()
    expected_name_set = set(expected_names)
    seen_seeds: set[int] = set()
    seen_run_ids: set[str] = set()
    seen_prefixes: set[str] = set()
    seen_artifact_paths: set[str] = set()
    declarations: list[tuple[str, int, str]] = []
    validated_results: list[dict[str, Any]] = []
    global_artifact_count = 0
    global_size_bytes = 0

    for run_index, expected_run in enumerate(_RUN_PINS):
        run_path = f"{runs_path}[{run_index}]"
        run = _mapping(runs[run_index], run_path)
        _exact_keys(run, _RUN_KEYS, run_path)

        seed = _integer(run["seed"], f"{run_path}.seed")
        seed_source = _string(run["seed_source"], f"{run_path}.seed_source")
        run_id = _string(run["run_id"], f"{run_path}.run_id")
        artifact_prefix = _relative_posix_path(
            run["artifact_prefix"], f"{run_path}.artifact_prefix"
        )

        identity_fields = (
            (seed, seen_seeds, "seed"),
            (run_id, seen_run_ids, "run_id"),
            (artifact_prefix, seen_prefixes, "artifact_prefix"),
        )
        for identity, seen, field in identity_fields:
            if identity in seen:
                raise _error(f"{run_path}.{field}", "duplicate run identity")
            seen.add(identity)

        expected_seed, expected_run_id, expected_prefix, expected_size = expected_run
        frozen_fields = (
            (seed, expected_seed, "seed"),
            (seed_source, "historical_directory_label", "seed_source"),
            (run_id, expected_run_id, "run_id"),
            (artifact_prefix, expected_prefix, "artifact_prefix"),
        )
        for actual, expected, field in frozen_fields:
            _frozen_equal(actual, expected, f"{run_path}.{field}")

        formal_records = _integer(
            run["formal_records"], f"{run_path}.formal_records"
        )
        preheat_records = _integer(
            run["preheat_records"], f"{run_path}.preheat_records"
        )
        stage_event_logs = _integer(
            run["stage_event_logs"], f"{run_path}.stage_event_logs"
        )
        for actual, expected, field in (
            (formal_records, 60, "formal_records"),
            (preheat_records, 4, "preheat_records"),
            (stage_event_logs, 1, "stage_event_logs"),
        ):
            _frozen_equal(actual, expected, f"{run_path}.{field}")

        validated_results.append(
            _validate_run_results(run["results"], f"{run_path}.results")
        )

        artifacts_path = f"{run_path}.artifacts"
        artifacts = _list(run["artifacts"], artifacts_path)
        expected_count = formal_records + preheat_records + stage_event_logs
        if len(artifacts) != 65 or len(artifacts) != expected_count:
            raise _error(
                artifacts_path,
                "expected 65 artifacts matching run counters",
            )

        run_paths = []
        run_basenames = []
        run_kinds = []
        run_sizes = []
        run_declarations = []
        for artifact_index, artifact_value in enumerate(artifacts):
            artifact_path = f"{artifacts_path}[{artifact_index}]"
            artifact = _mapping(artifact_value, artifact_path)
            _exact_keys(artifact, _ARTIFACT_KEYS, artifact_path)

            declared_path = _relative_posix_path(
                artifact["path"], f"{artifact_path}.path"
            )
            if declared_path in seen_artifact_paths:
                raise _error(f"{artifact_path}.path", "duplicate artifact path")
            seen_artifact_paths.add(declared_path)

            prefix = f"{artifact_prefix}/"
            if not declared_path.startswith(prefix):
                raise _error(
                    f"{artifact_path}.path",
                    "expected path within exact artifact prefix",
                )
            basename = declared_path[len(prefix) :]
            if "/" in basename:
                raise _error(
                    f"{artifact_path}.path",
                    "expected path within exact artifact prefix",
                )

            kind = _string(artifact["kind"], f"{artifact_path}.kind")
            size_bytes = _integer(
                artifact["size_bytes"], f"{artifact_path}.size_bytes"
            )
            if size_bytes < 0:
                raise _error(
                    f"{artifact_path}.size_bytes",
                    "expected non-negative integer",
                )
            digest = _sha256(artifact["sha256"], f"{artifact_path}.sha256")

            run_paths.append(declared_path)
            run_basenames.append(basename)
            run_kinds.append(kind)
            run_sizes.append(size_bytes)
            run_declarations.append((declared_path, size_bytes, digest))

        if set(run_basenames) != expected_name_set:
            raise _error(artifacts_path, "expected exact artifact basenames")

        kind_counts = {
            "monthly_snapshot": 0,
            "preheat_snapshot": 0,
            "stage_event_log": 0,
        }
        for artifact_index, (basename, kind) in enumerate(
            zip(run_basenames, run_kinds)
        ):
            expected_kind = _expected_artifact_kind(basename)
            if kind != expected_kind:
                raise _error(
                    f"{artifacts_path}[{artifact_index}].kind",
                    "does not match artifact basename",
                )
            kind_counts[kind] += 1
        if tuple(kind_counts.values()) != (60, 4, 1):
            raise _error(artifacts_path, "does not match artifact kind counts")

        if run_paths != sorted(run_paths):
            raise _error(artifacts_path, "expected artifacts sorted by full path")

        run_size_bytes = sum(run_sizes)
        if run_size_bytes != expected_size:
            raise _error(artifacts_path, "does not match pinned run byte total")

        declarations.extend(run_declarations)
        global_artifact_count += len(artifacts)
        global_size_bytes += run_size_bytes

    derived_totals = (len(runs), global_artifact_count, global_size_bytes)
    if derived_totals != _GLOBAL_ARTIFACT_TOTALS:
        raise _error(runs_path, "does not match frozen global artifact inventory")
    return declarations, derived_totals, validated_results


def _close(actual: float, expected: float, context: str) -> None:
    try:
        matches = math.isclose(actual, expected, rel_tol=1e-12, abs_tol=1e-12)
    except (ArithmeticError, TypeError, ValueError):
        raise ManifestValidationError(f"{context}: derived value mismatch") from None
    if not matches:
        raise ManifestValidationError(f"{context}: derived value mismatch")


def _derived_mean_and_pstdev(
    values: list[int | float], context: str
) -> tuple[int | float, int | float]:
    try:
        mean = statistics.mean(values)
        population_stddev = statistics.pstdev(values)
        if not math.isfinite(mean) or not math.isfinite(population_stddev):
            raise ArithmeticError
    except (ArithmeticError, statistics.StatisticsError, TypeError, ValueError):
        raise _error(context, "derived value mismatch") from None
    return mean, population_stddev


def _derived_abs_z(
    mean: int | float, target: float, tolerance: float, context: str
) -> int | float:
    try:
        result = abs(mean - target) / tolerance
        if not math.isfinite(result):
            raise ArithmeticError
    except (ArithmeticError, TypeError, ValueError):
        raise _error(context, "derived value mismatch") from None
    return result


def _validate_artifact_aggregate(
    value: Any, derived_totals: tuple[int, int, int]
) -> None:
    artifact_path = "$.aggregates.artifacts"
    artifact_aggregate = _mapping(value, artifact_path)
    _exact_keys(artifact_aggregate, _ARTIFACT_AGGREGATE_KEYS, artifact_path)

    declared_totals = []
    for field in _ARTIFACT_AGGREGATE_KEYS:
        field_path = f"{artifact_path}.{field}"
        total = _integer(artifact_aggregate[field], field_path)
        if total < 0:
            raise _error(field_path, "expected non-negative integer")
        declared_totals.append(total)

    for field, declared, derived in zip(
        _ARTIFACT_AGGREGATE_KEYS, declared_totals, derived_totals
    ):
        if declared != derived:
            raise _error(
                f"{artifact_path}.{field}",
                "does not match derived artifact inventory",
            )


def _validate_calibration_aggregate(
    value: Any, run_results: list[dict[str, Any]]
) -> None:
    path = "$.aggregates.calibration"
    aggregate = _mapping(value, path)
    _exact_keys(aggregate, _CALIBRATION_AGGREGATE_KEYS, path)

    metrics_path = f"{path}.metrics"
    metrics = _mapping(aggregate["metrics"], metrics_path)
    _exact_keys(metrics, _CALIBRATION_IDS, metrics_path)
    scored_z_values: list[int | float] = []
    scored_within_target = 0

    for expected_definition in _CALIBRATION_METRIC_PINS:
        metric_id = expected_definition[0]
        target = expected_definition[10]
        tolerance = expected_definition[11]
        scored = expected_definition[12]
        metric_path = f"{metrics_path}.{metric_id}"
        metric = _mapping(metrics[metric_id], metric_path)
        _exact_keys(metric, _CALIBRATION_METRIC_AGGREGATE_KEYS, metric_path)

        valid_runs = _integer(metric["valid_runs"], f"{metric_path}.valid_runs")
        if not 0 <= valid_runs <= len(run_results):
            raise _error(
                f"{metric_path}.valid_runs", "expected integer in range 0 through 5"
            )
        mean = _nullable_finite_number(metric["mean"], f"{metric_path}.mean")
        population_stddev = _nullable_finite_number(
            metric["population_stddev"], f"{metric_path}.population_stddev"
        )
        if population_stddev is not None and population_stddev < 0:
            raise _error(
                f"{metric_path}.population_stddev",
                "expected non-negative finite number or null",
            )
        abs_z = _nullable_finite_number(metric["abs_z"], f"{metric_path}.abs_z")
        if abs_z is not None and abs_z < 0:
            raise _error(
                f"{metric_path}.abs_z",
                "expected non-negative finite number or null",
            )
        within_target_value = metric["within_target"]
        within_target = (
            None
            if within_target_value is None
            else _bool(within_target_value, f"{metric_path}.within_target")
        )

        if not scored and abs_z is not None:
            raise _error(f"{metric_path}.abs_z", "unscored metric requires null")
        if not scored and within_target is not None:
            raise _error(
                f"{metric_path}.within_target", "unscored metric requires null"
            )

        values = [
            result["calibration_moments"][metric_id]
            for result in run_results
            if result["calibration_moments"][metric_id] is not None
        ]
        if valid_runs != len(values):
            raise _error(f"{metric_path}.valid_runs", "derived value mismatch")

        if not values:
            for field, actual in (
                ("mean", mean),
                ("population_stddev", population_stddev),
                ("abs_z", abs_z),
                ("within_target", within_target),
            ):
                if actual is not None:
                    raise _error(f"{metric_path}.{field}", "derived value mismatch")
            continue

        derived_mean, derived_stddev = _derived_mean_and_pstdev(values, metric_path)
        if mean is None:
            raise _error(f"{metric_path}.mean", "derived value mismatch")
        _close(mean, derived_mean, f"{metric_path}.mean")
        if population_stddev is None:
            raise _error(
                f"{metric_path}.population_stddev", "derived value mismatch"
            )
        _close(
            population_stddev,
            derived_stddev,
            f"{metric_path}.population_stddev",
        )

        if not scored:
            continue
        derived_abs_z = _derived_abs_z(
            derived_mean, target, tolerance, f"{metric_path}.abs_z"
        )
        if abs_z is None:
            raise _error(f"{metric_path}.abs_z", "derived value mismatch")
        _close(abs_z, derived_abs_z, f"{metric_path}.abs_z")
        derived_within_target = derived_abs_z <= 1.5
        if within_target is not derived_within_target:
            raise _error(f"{metric_path}.within_target", "derived value mismatch")
        scored_z_values.append(derived_abs_z)
        scored_within_target += int(derived_within_target)

    declared_within = _integer(
        aggregate["scored_within_target"], f"{path}.scored_within_target"
    )
    declared_total = _integer(aggregate["scored_total"], f"{path}.scored_total")
    if declared_within < 0:
        raise _error(
            f"{path}.scored_within_target", "expected valid non-negative score counts"
        )
    if declared_total < 0:
        raise _error(
            f"{path}.scored_total", "expected valid non-negative score counts"
        )
    if declared_within > declared_total:
        raise _error(
            f"{path}.scored_within_target", "expected valid non-negative score counts"
        )
    if declared_within != scored_within_target:
        raise _error(f"{path}.scored_within_target", "derived value mismatch")
    if declared_total != len(scored_z_values):
        raise _error(f"{path}.scored_total", "derived value mismatch")

    mean_abs_z = _nullable_finite_number(
        aggregate["mean_abs_z"], f"{path}.mean_abs_z"
    )
    if mean_abs_z is not None and mean_abs_z < 0:
        raise _error(f"{path}.mean_abs_z", "expected non-negative number or null")
    display_mean_abs_z = _string(
        aggregate["display_mean_abs_z"], f"{path}.display_mean_abs_z"
    )
    if scored_z_values:
        try:
            derived_mean_abs_z = statistics.mean(scored_z_values)
            if not math.isfinite(derived_mean_abs_z):
                raise ArithmeticError
        except (ArithmeticError, statistics.StatisticsError, TypeError, ValueError):
            raise _error(f"{path}.mean_abs_z", "derived value mismatch") from None
        if mean_abs_z is None:
            raise _error(f"{path}.mean_abs_z", "derived value mismatch")
        _close(mean_abs_z, derived_mean_abs_z, f"{path}.mean_abs_z")
        expected_display = f"{derived_mean_abs_z:.2f}"
    else:
        if mean_abs_z is not None:
            raise _error(f"{path}.mean_abs_z", "derived value mismatch")
        expected_display = "n/a"
    if display_mean_abs_z != expected_display:
        raise _error(f"{path}.display_mean_abs_z", "derived value mismatch")


def _validate_regularity_aggregates(
    value: Any, run_results: list[dict[str, Any]]
) -> None:
    path = "$.aggregates.regularities"
    aggregates = _mapping(value, path)
    _exact_keys(aggregates, _REGULARITY_IDS, path)
    for metric_id in _REGULARITY_IDS:
        metric_path = f"{path}.{metric_id}"
        aggregate = _mapping(aggregates[metric_id], metric_path)
        _exact_keys(aggregate, _REGULARITY_AGGREGATE_KEYS, metric_path)

        valid_runs = _integer(aggregate["valid_runs"], f"{metric_path}.valid_runs")
        if not 0 <= valid_runs <= len(run_results):
            raise _error(
                f"{metric_path}.valid_runs", "expected integer in range 0 through 5"
            )
        negative_runs = _integer(
            aggregate["negative_runs"], f"{metric_path}.negative_runs"
        )
        if not 0 <= negative_runs <= valid_runs:
            raise _error(
                f"{metric_path}.negative_runs",
                "expected integer no greater than valid_runs",
            )
        mean_run_r = _finite_number(
            aggregate["mean_run_r"], f"{metric_path}.mean_run_r"
        )
        if not -1 <= mean_run_r <= 1:
            raise _error(f"{metric_path}.mean_run_r", "expected value in [-1, 1]")
        population_stddev = _finite_number(
            aggregate["population_stddev_run_r"],
            f"{metric_path}.population_stddev_run_r",
        )
        if population_stddev < 0:
            raise _error(
                f"{metric_path}.population_stddev_run_r",
                "expected non-negative finite number",
            )
        pooled_point_r = _finite_number(
            aggregate["pooled_point_r"], f"{metric_path}.pooled_point_r"
        )
        if not -1 <= pooled_point_r <= 1:
            raise _error(
                f"{metric_path}.pooled_point_r", "expected value in [-1, 1]"
            )
        pooled_observations = _integer(
            aggregate["pooled_observations"], f"{metric_path}.pooled_observations"
        )
        if pooled_observations <= 0:
            raise _error(f"{metric_path}.pooled_observations", "expected positive integer")

        correlations = [result["regularities"][metric_id]["r"] for result in run_results]
        derived_mean, derived_stddev = _derived_mean_and_pstdev(
            correlations, metric_path
        )
        derived_negative = sum(correlation < 0 for correlation in correlations)
        derived_pairs = sum(
            result["regularities"][metric_id]["paired_observations"]
            for result in run_results
        )
        for field, actual, expected in (
            ("valid_runs", valid_runs, len(correlations)),
            ("negative_runs", negative_runs, derived_negative),
            ("pooled_observations", pooled_observations, derived_pairs),
        ):
            if actual != expected:
                raise _error(f"{metric_path}.{field}", "derived value mismatch")
        _close(mean_run_r, derived_mean, f"{metric_path}.mean_run_r")
        _close(
            population_stddev,
            derived_stddev,
            f"{metric_path}.population_stddev_run_r",
        )


def _validate_accounting_aggregate(
    value: Any, run_results: list[dict[str, Any]]
) -> None:
    path = "$.aggregates.accounting"
    aggregate = _mapping(value, path)
    _exact_keys(aggregate, _ACCOUNTING_RESULT_KEYS, path)
    validated: dict[str, int | float] = {}

    for field in _ACCOUNTING_COUNT_KEYS:
        field_path = f"{path}.{field}"
        count = _integer(aggregate[field], field_path)
        if count < 0:
            raise _error(field_path, "expected non-negative integer")
        if field in ("invariant_ok_records", "cash_conservation_ok_records"):
            if count > 300:
                raise _error(field_path, "expected integer no greater than 300")
        validated[field] = count
    for field in _ACCOUNTING_MAX_KEYS:
        field_path = f"{path}.{field}"
        maximum = _finite_number(aggregate[field], field_path)
        if maximum < 0:
            raise _error(field_path, "expected non-negative finite number")
        validated[field] = maximum

    accounting_results = [result["accounting"] for result in run_results]
    for field in _ACCOUNTING_COUNT_KEYS:
        expected = sum(result[field] for result in accounting_results)
        if validated[field] != expected:
            raise _error(f"{path}.{field}", "derived value mismatch")
    for field in _ACCOUNTING_MAX_KEYS:
        expected = max(result[field] for result in accounting_results)
        _close(validated[field], expected, f"{path}.{field}")


def _validate_aggregates(
    value: Any,
    derived_totals: tuple[int, int, int],
    run_results: list[dict[str, Any]],
) -> None:
    path = "$.aggregates"
    aggregates = _mapping(value, path)
    _exact_keys(aggregates, _AGGREGATE_KEYS, path)
    _validate_artifact_aggregate(aggregates["artifacts"], derived_totals)
    _validate_calibration_aggregate(aggregates["calibration"], run_results)
    _validate_regularity_aggregates(aggregates["regularities"], run_results)
    _validate_accounting_aggregate(aggregates["accounting"], run_results)


def _validated_parts(
    value: Any,
) -> tuple[dict[str, Any], tuple[DeclaredFile, ...], tuple[DeclaredFile, ...]]:
    data = _mapping(value, "$")
    _exact_keys(data, _TOP_LEVEL_KEYS, "$")

    schema_version = _integer(data["schema_version"], "$.schema_version")
    _frozen_equal(schema_version, 1, "$.schema_version")
    baseline_id = _string(data["baseline_id"], "$.baseline_id")
    _frozen_equal(baseline_id, "v1-calibgrid-ls035-20260627", "$.baseline_id")
    claim_scope = _string(data["claim_scope"], "$.claim_scope")
    _frozen_equal(
        claim_scope,
        "artifact_integrity_and_frozen_analysis_only",
        "$.claim_scope",
    )
    reproducible = _bool(
        data["run_level_reproducibility"], "$.run_level_reproducibility"
    )
    _frozen_equal(reproducible, False, "$.run_level_reproducibility")
    root_layout = _string(data["artifact_root_layout"], "$.artifact_root_layout")
    _frozen_equal(root_layout, "v1_output_directory", "$.artifact_root_layout")

    _validate_runtime_provenance(data["runtime_provenance"])
    analysis_files = _validate_analysis_provenance(data["analysis_provenance"])
    _validate_metric_definitions(data["metric_definitions"])
    artifact_declarations, derived_totals, run_results = _validate_runs(data["runs"])
    _validate_aggregates(data["aggregates"], derived_totals, run_results)
    _validate_limitations(data["limitations"])
    artifact_files = tuple(DeclaredFile(*values) for values in artifact_declarations)
    return data, artifact_files, analysis_files


def _reject_json_constant(_constant: str) -> None:
    raise ManifestValidationError("invalid manifest: non-finite JSON constant")


def _reject_duplicate_members(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ManifestValidationError("invalid manifest: duplicate JSON member")
        result[key] = value
    return result


def load_v1_baseline(path: str | Path) -> V1BaselineManifest:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeError, ValueError) as exc:
        raise ManifestValidationError(
            f"invalid manifest: {type(exc).__name__}"
        ) from None

    try:
        raw = json.loads(
            text,
            parse_constant=_reject_json_constant,
            object_pairs_hook=_reject_duplicate_members,
        )
    except ManifestValidationError:
        raise
    except (ValueError, RecursionError) as exc:
        raise ManifestValidationError(
            f"invalid manifest: {type(exc).__name__}"
        ) from None

    data, artifact_files, analysis_files = _validated_parts(raw)
    return V1BaselineManifest(data, artifact_files, analysis_files)


def validate_v1_baseline(manifest: V1BaselineManifest) -> None:
    if not isinstance(manifest, V1BaselineManifest):
        raise TypeError("manifest must be a V1BaselineManifest")
    _, artifact_files, analysis_files = _validated_parts(manifest.data)
    if manifest.artifact_files != artifact_files:
        raise _error("$.artifact_files", "does not match manifest data")
    if manifest.analysis_files != analysis_files:
        raise _error("$.analysis_files", "does not match manifest data")
