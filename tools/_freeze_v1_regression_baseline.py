#!/usr/bin/env python3
"""Build the immutable AgentEconomy V1 regression evidence manifest."""

import argparse
import hashlib
import importlib.util
import json
import math
import os
import stat
import statistics
import subprocess
import tempfile
from collections.abc import Sequence
from pathlib import Path


ANALYSIS_COMMIT = "e8f727bd93eeaf8eb0b3436b7f0bc70134a79086"
RUN_SPECS = (
    (12345, "20260627_171326", 14_735_838),
    (2026, "20260627_172358", 14_651_500),
    (7777, "20260627_173738", 14_747_847),
    (31337, "20260627_174934", 14_742_921),
    (90210, "20260627_180036", 14_770_680),
)
ANALYSIS_SOURCES = (
    ("accounting_invariants", "formula_reference_only", "agenteconomy/utils/accounting_invariants.py"),
    ("calibration", "post_hoc_analysis", "tools/calibration_table.py"),
    ("cash_conservation", "formula_reference_only", "agenteconomy/simulation/simulator.py"),
    ("gdp_accounting", "formula_reference_only", "agenteconomy/center/Ecocenter.py"),
    ("llm_comparison", "post_hoc_analysis", "tools/plot_llm_results.py"),
    ("regularities", "post_hoc_analysis", "tools/plot_negative_regularities.py"),
)
ANALYSIS_SOURCE_PINS = {
    "accounting_invariants": (
        37_394,
        "879bbc788988d2b7518ccaa3da004e7ca0380202972036c78500d851940a953f",
    ),
    "calibration": (
        9_760,
        "05a89d04b0fc18722e7cc9772a21ea0130c084070078d594a41e341be712c227",
    ),
    "cash_conservation": (
        298_839,
        "7d2e349782848ff63993e153d1c7053404eb0bd19f8a94556aee0346ad4197fc",
    ),
    "gdp_accounting": (
        171_774,
        "88ae1842e95b2ff5aa853a1797ee20e6b960a953525c17471945567c20570d8a",
    ),
    "llm_comparison": (
        7_874,
        "95b68718e1a9afcbbb2ab81f5732bfd9aea9ca13e216858d5bd73084cb5ce453",
    ),
    "regularities": (
        4_816,
        "7701946b198c657ec7d0e2463d93682e30bda259100f9ff1bcaac628cf47e897",
    ),
}


def _calibration_spec(
    metric_id,
    paths,
    unit,
    transform,
    window,
    snapshots,
    derived,
    estimate,
    entities,
    target,
    tolerance,
    scored,
    note,
    policy="all",
):
    return {
        "id": metric_id,
        "source_paths": list(paths),
        "source_path_policy": policy,
        "unit": unit,
        "transform": transform,
        "window": window,
        "source_snapshots": snapshots,
        "derived_observations": derived,
        "estimation_observations": estimate,
        "expected_entities": entities,
        "target": target,
        "tolerance": tolerance,
        "scored": scored,
        "note": note,
    }


CALIBRATION_SPECS = (
    _calibration_spec(
        "u_volatility", ("labor_market.unemployment_rate",), "percentage_points",
        "linear_detrended_population_std_pp", "measurement_months_13_60", 48, 48, 48,
        None, 1.3, 0.6, True, "Unemployment cyclical std (pp)",
    ),
    _calibration_spec(
        "infl_persistence", ("macro.inflation_rate",), "correlation",
        "ac1_after_nan_filter", "measurement_months_13_60", 48, 48, 47, None,
        0.6, 0.25, False, "Inflation AC(1) - monthly (high-freq)",
    ),
    _calibration_spec(
        "infl_persistence_lf", ("macro.inflation_rate",), "correlation",
        "ma3_then_ac1_after_nan_filter", "measurement_months_13_60", 48, 46, 45,
        None, 0.6, 0.25, True, "Inflation AC(1) - 3mo-MA (freq-comparable)",
    ),
    _calibration_spec(
        "output_persistence", ("macro.real_gdp",), "correlation",
        "log_level_detrended_ac1", "measurement_months_13_60", 48, 48, 47, None,
        0.3, 0.3, True, "Real-GDP cyclical AC(1) (detrended level)",
    ),
    _calibration_spec(
        "cons_rel_volatility",
        (
            "macro.gdp_comprehensive.expenditure_components.consumption.total",
            "macro.real_gdp",
        ),
        "ratio", "log_growth_population_std_ratio", "measurement_months_13_60",
        48, 47, 47, None, 0.6, 0.25, True,
        "Consumption vol / output vol (<1)",
    ),
    _calibration_spec(
        "inv_rel_volatility",
        (
            "macro.gdp_comprehensive.expenditure_components.investment.total_investment",
            "macro.gdp_comprehensive.expenditure_components.investment.inventory_investment",
            "macro.real_gdp",
        ),
        "ratio", "level_difference_population_std_ratio", "measurement_months_13_60",
        48, 47, 47, None, 3.0, 1.5, True,
        "Investment vol / output vol (>1)", "primary_then_fallback",
    ),
    _calibration_spec(
        "firm_revenue_skew", ("details.firm_financials.*.monthly_income",),
        "standardized_skewness", "population_third_standardized_moment",
        "final_measurement_month_60", 1, None, 66, 66, 2.5, 1.5, True,
        "Firm revenue right-skew (>0 heavy tail)",
    ),
    _calibration_spec(
        "income_gini", ("household.by_household.*.income.total",), "gini_coefficient",
        "nonnegative_gini", "final_measurement_month_60", 1, None, 50, 50, 0.39,
        0.06, True, "Household income Gini",
    ),
    _calibration_spec(
        "wealth_gini", ("household.by_household.*.balance",), "gini_coefficient",
        "nonnegative_gini", "final_measurement_month_60", 1, None, 46, 50, 0.85,
        0.10, True, "Household wealth Gini",
    ),
    _calibration_spec(
        "mpc",
        (
            "household.by_household.*.income.total",
            "household.by_household.*.consumption.total",
        ),
        "currency_per_currency", "ols_consumption_on_income_slope",
        "final_measurement_month_60", 1, None, 48, 50, 0.40, 0.20, True,
        "Marginal propensity to consume (0,1)",
    ),
    _calibration_spec(
        "u_mean", ("labor_market.unemployment_rate",), "fraction", "nanmean",
        "measurement_months_13_60", 48, 48, 48, None, 0.05, 0.02, False,
        "Unemployment level",
    ),
    _calibration_spec(
        "labor_share", ("macro.labor_share",), "fraction", "nanmean",
        "measurement_months_13_60", 48, 48, 48, None, 0.58, 0.04, False,
        "Labor share (comp/GDP)",
    ),
)

EXPECTED_BASENAMES = tuple(
    sorted(
        [f"month_{month:04d}.json" for month in range(1, 61)]
        + [f"preheat_{month:04d}.json" for month in range(4)]
        + ["stage_events.jsonl"]
    )
)
ACCOUNTING_PATHS = {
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
        "details.accounting_invariants.metrics.department_flow_summary.total_net_flow_residual"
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


def _sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while True:
            chunk = source.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _check_analysis_repository(v1_root):
    head = subprocess.run(
        ["git", "-C", str(v1_root), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    status_output = subprocess.run(
        ["git", "-C", str(v1_root), "status", "--porcelain=v1"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    if head != ANALYSIS_COMMIT:
        raise RuntimeError(f"V1 analysis commit is {head}, expected {ANALYSIS_COMMIT}")
    if status_output:
        raise RuntimeError("V1 analysis repository is not clean")


def _analysis_provenance(v1_root):
    sources = []
    source_payloads = {}
    for source_id, role, relative_path in ANALYSIS_SOURCES:
        expected_size, expected_hash = ANALYSIS_SOURCE_PINS[source_id]
        path = v1_root / relative_path
        source_bytes = path.read_bytes()
        digest = hashlib.sha256(source_bytes).hexdigest()
        if len(source_bytes) != expected_size or digest != expected_hash:
            raise RuntimeError(f"V1 analysis source does not match its pin: {relative_path}")
        source_payloads[source_id] = source_bytes
        sources.append(
            {
                "id": source_id,
                "role": role,
                "path": relative_path,
                "size_bytes": len(source_bytes),
                "sha256": digest,
            }
        )
    return (
        {
            "commit": ANALYSIS_COMMIT,
            "code_dirty": False,
            "source_root_layout": "v1_repository_root",
            "sources": sources,
        },
        source_payloads,
    )


def _load_pinned_module(module_name, path, source_bytes=None):
    if source_bytes is None:
        source_bytes = path.read_bytes()
    spec = importlib.util.spec_from_file_location(module_name, str(path.resolve()))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load pinned analysis module: {path}")
    module = importlib.util.module_from_spec(spec)
    code = compile(source_bytes, str(path.resolve()), "exec")
    exec(code, module.__dict__)
    return module


def _finite_or_none(value):
    value = float(value)
    return value if math.isfinite(value) else None


def _artifact_kind(basename):
    if basename.startswith("month_"):
        return "monthly_snapshot"
    if basename.startswith("preheat_"):
        return "preheat_snapshot"
    return "stage_event_log"


def _inventory_run(v1_root, seed, run_id, expected_bytes):
    prefix = f"calibgrid_{seed}_ls035/run_{run_id}"
    run_dir = v1_root / "output" / prefix
    entries = sorted(run_dir.iterdir(), key=lambda path: path.name)
    if tuple(path.name for path in entries) != EXPECTED_BASENAMES:
        raise RuntimeError(f"unexpected artifact set in {run_dir}")
    if any(not stat.S_ISREG(path.lstat().st_mode) for path in entries):
        raise RuntimeError(f"run contains a non-regular artifact: {run_dir}")

    artifacts = []
    for path in entries:
        artifacts.append(
            {
                "path": f"{prefix}/{path.name}",
                "kind": _artifact_kind(path.name),
                "size_bytes": path.stat().st_size,
                "sha256": _sha256(path),
            }
        )
    if len(artifacts) != 65:
        raise RuntimeError(f"run does not contain 65 artifacts: {run_dir}")
    if sum(record["size_bytes"] for record in artifacts) != expected_bytes:
        raise RuntimeError(f"artifact bytes do not match the frozen total: {run_dir}")
    return prefix, run_dir, artifacts


def _read_formal_months(run_dir):
    records = []
    for month in range(1, 61):
        with (run_dir / f"month_{month:04d}.json").open(encoding="utf-8") as source:
            records.append(json.load(source))
    return records


def _path_value(record, path):
    value = record
    for component in path.split("."):
        if not isinstance(value, dict) or component not in value:
            raise RuntimeError(f"missing accounting source path: {path}")
        value = value[component]
    return value


def _finite_number(value, path):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RuntimeError(f"accounting source is not numeric: {path}")
    result = float(value)
    if not math.isfinite(result):
        raise RuntimeError(f"accounting source is not finite: {path}")
    return result


def _accounting_results(records):
    maxima = {
        "max_abs_exp_vs_prod": 0.0,
        "max_abs_exp_vs_income": 0.0,
        "max_abs_prod_vs_income": 0.0,
        "max_abs_department_flow_residual": 0.0,
        "max_abs_cash_drift": 0.0,
        "max_relative_cash_drift": 0.0,
    }
    invariant_ok_records = error_count = warning_count = cash_ok_records = 0
    for record in records:
        values = {name: _path_value(record, path) for name, path in ACCOUNTING_PATHS.items()}
        expenditure = _finite_number(values["gdp_expenditure"], "gdp_expenditure")
        production = _finite_number(values["gdp_production"], "gdp_production")
        income = _finite_number(values["gdp_income"], "gdp_income")
        exp_prod = _finite_number(values["exp_vs_prod"], "exp_vs_prod")
        exp_income = _finite_number(values["exp_vs_income"], "exp_vs_income")
        prod_income = _finite_number(values["prod_vs_income"], "prod_vs_income")
        department = _finite_number(
            values["department_flow_residual"], "department_flow_residual"
        )
        _finite_number(values["ledger_total_cash"], "ledger_total_cash")
        baseline = _finite_number(values["cash_baseline_total"], "cash_baseline_total")
        total_cash = _finite_number(values["cash_total"], "cash_total")
        drift = _finite_number(values["cash_drift"], "cash_drift")

        if not math.isclose(exp_prod, expenditure - production, rel_tol=1e-12, abs_tol=1e-12):
            raise RuntimeError("embedded exp_vs_prod is inconsistent")
        if not math.isclose(exp_income, expenditure - income, rel_tol=1e-12, abs_tol=1e-12):
            raise RuntimeError("embedded exp_vs_income is inconsistent")
        if not math.isclose(prod_income, production - income, rel_tol=1e-12, abs_tol=1e-12):
            raise RuntimeError("embedded prod_vs_income is inconsistent")
        if not math.isclose(drift, total_cash - baseline, rel_tol=1e-12, abs_tol=1e-12):
            raise RuntimeError("embedded cash drift is inconsistent")

        baseline_month = values["cash_baseline_month"]
        if isinstance(baseline_month, bool) or not isinstance(baseline_month, int):
            raise RuntimeError("cash baseline month is not an integer")
        if baseline_month != 0:
            raise RuntimeError("cash baseline was not established in economic month zero")
        for name in ("invariant_ok", "cash_ok"):
            if not isinstance(values[name], bool):
                raise RuntimeError(f"{name} is not a JSON boolean")
        for name in ("errors", "warnings"):
            if not isinstance(values[name], list):
                raise RuntimeError(f"{name} is not an array")

        expected_cash_ok = abs(drift) <= max(abs(baseline) * 1e-6, 1e-3)
        if values["cash_ok"] is not expected_cash_ok:
            raise RuntimeError("embedded cash conservation status is inconsistent")
        invariant_ok_records += int(values["invariant_ok"] is True)
        error_count += len(values["errors"])
        warning_count += len(values["warnings"])
        cash_ok_records += int(values["cash_ok"] is True)
        maxima["max_abs_exp_vs_prod"] = max(maxima["max_abs_exp_vs_prod"], abs(exp_prod))
        maxima["max_abs_exp_vs_income"] = max(
            maxima["max_abs_exp_vs_income"], abs(exp_income)
        )
        maxima["max_abs_prod_vs_income"] = max(
            maxima["max_abs_prod_vs_income"], abs(prod_income)
        )
        maxima["max_abs_department_flow_residual"] = max(
            maxima["max_abs_department_flow_residual"], abs(department)
        )
        maxima["max_abs_cash_drift"] = max(maxima["max_abs_cash_drift"], abs(drift))
        maxima["max_relative_cash_drift"] = max(
            maxima["max_relative_cash_drift"], abs(drift) / max(abs(baseline), 1.0)
        )

    return {
        "formal_records_checked": len(records),
        "invariant_ok_records": invariant_ok_records,
        "error_count": error_count,
        "warning_count": warning_count,
        "cash_conservation_ok_records": cash_ok_records,
        **maxima,
    }


def _regularity_results(records, regularity_module):
    np = regularity_module.np
    u = np.asarray([record["labor_market"]["unemployment_rate"] for record in records[12:]], float)
    inflation = np.asarray([record["macro"]["inflation_rate"] for record in records[12:]], float)
    real_gdp = np.asarray([record["macro"]["real_gdp"] for record in records[12:]], float)
    okun_x = np.diff(u) * 100
    okun_y = np.diff(np.log(np.where(real_gdp > 0, real_gdp, np.nan))) * 100
    phillips_x = regularity_module._detrend(u) * 100
    phillips_y = regularity_module._detrend(inflation) * 100

    results = {}
    pooled_pairs = {}
    for name, x_values, y_values in (
        ("okun", okun_x, okun_y),
        ("phillips", phillips_x, phillips_y),
    ):
        lag, correlation = regularity_module._best_neg_lag(x_values, y_values)
        correlation = _finite_or_none(correlation)
        if correlation is None:
            raise RuntimeError(f"no valid {name} regularity")
        paired_x = x_values[lag:] if lag else x_values
        paired_y = y_values[: len(y_values) - lag] if lag else y_values
        pair_count = min(len(paired_x), len(paired_y))
        paired_x = paired_x[:pair_count]
        paired_y = paired_y[:pair_count]
        mask = ~(np.isnan(paired_x) | np.isnan(paired_y))
        pooled_pairs[name] = (paired_x[mask], paired_y[mask])
        results[name] = {
            "lag": int(lag),
            "r": correlation,
            "paired_observations": int(mask.sum()),
        }
    return results, pooled_pairs


def _calibration_aggregate(runs):
    aggregate_metrics = {}
    z_scores = []
    within_count = 0
    for definition in CALIBRATION_SPECS:
        metric_id = definition["id"]
        values = [
            run["results"]["calibration_moments"][metric_id]
            for run in runs
            if run["results"]["calibration_moments"][metric_id] is not None
        ]
        mean_value = statistics.mean(values) if values else None
        stddev = statistics.pstdev(values) if len(values) > 1 else (0.0 if values else None)
        abs_z = None
        within_target = None
        if definition["scored"] and mean_value is not None:
            abs_z = abs(mean_value - definition["target"]) / definition["tolerance"]
            within_target = abs_z <= 1.5
            z_scores.append(abs_z)
            within_count += int(within_target)
        aggregate_metrics[metric_id] = {
            "valid_runs": len(values),
            "mean": mean_value,
            "population_stddev": stddev,
            "abs_z": abs_z,
            "within_target": within_target,
        }
    mean_abs_z = statistics.mean(z_scores) if z_scores else None
    if not math.isclose(mean_abs_z, 1.004205830089091, rel_tol=0.0, abs_tol=0.0):
        raise RuntimeError(f"unexpected frozen calibration mean_abs_z: {mean_abs_z!r}")
    return {
        "metrics": aggregate_metrics,
        "scored_within_target": within_count,
        "scored_total": len(z_scores),
        "mean_abs_z": mean_abs_z,
        "display_mean_abs_z": f"{mean_abs_z:.2f}",
    }


def _regularity_aggregate(runs, pooled_pairs, regularity_module):
    np = regularity_module.np
    aggregates = {}
    for name in ("okun", "phillips"):
        values = [run["results"]["regularities"][name]["r"] for run in runs]
        x_values = np.concatenate([pairs[name][0] for pairs in pooled_pairs])
        y_values = np.concatenate([pairs[name][1] for pairs in pooled_pairs])
        pooled_r = _finite_or_none(regularity_module._pearson(x_values, y_values))
        if pooled_r is None:
            raise RuntimeError(f"non-finite pooled {name} correlation")
        aggregates[name] = {
            "valid_runs": len(values),
            "negative_runs": sum(value < 0 for value in values),
            "mean_run_r": statistics.mean(values),
            "population_stddev_run_r": statistics.pstdev(values),
            "pooled_point_r": pooled_r,
            "pooled_observations": sum(
                run["results"]["regularities"][name]["paired_observations"] for run in runs
            ),
        }
    return aggregates


def _accounting_aggregate(runs):
    results = [run["results"]["accounting"] for run in runs]
    return {
        "formal_records_checked": sum(item["formal_records_checked"] for item in results),
        "invariant_ok_records": sum(item["invariant_ok_records"] for item in results),
        "error_count": sum(item["error_count"] for item in results),
        "warning_count": sum(item["warning_count"] for item in results),
        "cash_conservation_ok_records": sum(
            item["cash_conservation_ok_records"] for item in results
        ),
        **{
            key: max(item[key] for item in results)
            for key in (
                "max_abs_exp_vs_prod",
                "max_abs_exp_vs_income",
                "max_abs_prod_vs_income",
                "max_abs_department_flow_residual",
                "max_abs_cash_drift",
                "max_relative_cash_drift",
            )
        },
    }


def _metric_definitions():
    return {
        "numeric_comparison": {"rel_tol": 1e-12, "abs_tol": 1e-12},
        "calibration": {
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
            "metrics": list(CALIBRATION_SPECS),
        },
        "regularities": {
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
        },
        "accounting": {
            "formula_version": "v1-accounting-snapshot-2026-06-27",
            "record_window": {
                "first_month": 1,
                "last_month": 60,
                "formal_records_per_run": 60,
            },
            "burnin_applied": False,
            "source_paths": dict(ACCOUNTING_PATHS),
            "relative_cash_drift_formula": (
                "abs_embedded_drift_over_max_abs_embedded_baseline_or_one"
            ),
            "cash_ok_formula": "abs_drift_lte_max_abs_baseline_times_1e-6_or_1e-3",
            "embedded_cash_values_are_authoritative": True,
        },
    }


def build_manifest(v1_root):
    _check_analysis_repository(v1_root)
    analysis_provenance, source_payloads = _analysis_provenance(v1_root)
    calibration_module = _load_pinned_module(
        "_frozen_v1_calibration",
        v1_root / "tools/calibration_table.py",
        source_payloads["calibration"],
    )
    regularity_module = _load_pinned_module(
        "_frozen_v1_regularities",
        v1_root / "tools/plot_negative_regularities.py",
        source_payloads["regularities"],
    )

    runs = []
    pooled_pairs = []
    for seed, run_id, expected_bytes in RUN_SPECS:
        prefix, run_dir, artifacts = _inventory_run(v1_root, seed, run_id, expected_bytes)
        formal_records = _read_formal_months(run_dir)
        calibration = calibration_module.measure_run(str(run_dir), 12)
        if calibration is None:
            raise RuntimeError(f"calibration analysis returned no result for {run_dir}")
        calibration = {
            definition["id"]: _finite_or_none(calibration[definition["id"]])
            for definition in CALIBRATION_SPECS
        }
        regularities, run_pairs = _regularity_results(formal_records, regularity_module)
        pooled_pairs.append(run_pairs)
        runs.append(
            {
                "seed": seed,
                "seed_source": "historical_directory_label",
                "run_id": run_id,
                "artifact_prefix": prefix,
                "formal_records": 60,
                "preheat_records": 4,
                "stage_event_logs": 1,
                "artifacts": artifacts,
                "results": {
                    "calibration_moments": calibration,
                    "regularities": regularities,
                    "accounting": _accounting_results(formal_records),
                },
            }
        )

    artifact_count = sum(len(run["artifacts"]) for run in runs)
    artifact_bytes = sum(
        artifact["size_bytes"] for run in runs for artifact in run["artifacts"]
    )
    if artifact_count != 325 or artifact_bytes != 73_648_786:
        raise RuntimeError("global artifact inventory does not match the frozen totals")
    return {
        "schema_version": 1,
        "baseline_id": "v1-calibgrid-ls035-20260627",
        "claim_scope": "artifact_integrity_and_frozen_analysis_only",
        "run_level_reproducibility": False,
        "artifact_root_layout": "v1_output_directory",
        "runtime_provenance": {
            "runtime_commit": {
                "status": "unknown",
                "value": None,
                "reason": (
                    "run directories created on 2026-06-27 contain no embedded commit metadata"
                ),
            },
            "runtime_config": {
                "status": "unknown",
                "value": None,
                "reason": (
                    "run directories created on 2026-06-27 contain no embedded configuration metadata"
                ),
            },
        },
        "analysis_provenance": analysis_provenance,
        "metric_definitions": _metric_definitions(),
        "runs": runs,
        "aggregates": {
            "artifacts": {
                "run_count": len(runs),
                "artifact_count": artifact_count,
                "size_bytes": artifact_bytes,
            },
            "calibration": _calibration_aggregate(runs),
            "regularities": _regularity_aggregate(runs, pooled_pairs, regularity_module),
            "accounting": _accounting_aggregate(runs),
        },
        "limitations": {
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
        },
    }


def _publish_create_only(output, payload):
    if os.path.lexists(output):
        raise FileExistsError(f"refusing to overwrite existing manifest: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", prefix=f".{output.name}.", dir=output.parent, delete=False
        ) as temporary:
            temporary_path = Path(temporary.name)
            temporary.write(payload)
            temporary.flush()
            os.fsync(temporary.fileno())
        os.link(temporary_path, output)
        directory_fd = os.open(output.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--v1-root", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        v1_root = args.v1_root.resolve(strict=True)
        output = args.output.resolve(strict=False)
    except (OSError, RuntimeError, ValueError) as error:
        parser.error(f"invalid path: {type(error).__name__}")
    if output == v1_root or v1_root in output.parents:
        parser.error("refusing to write baseline inside V1 root")
    if os.path.lexists(output):
        parser.error(f"refusing to overwrite existing baseline: {output}")
    manifest = build_manifest(v1_root)
    payload = (
        json.dumps(
            manifest,
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
            allow_nan=False,
        )
        + "\n"
    ).encode("utf-8")
    try:
        _publish_create_only(output, payload)
    except FileExistsError:
        parser.error(f"refusing to overwrite existing baseline: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
