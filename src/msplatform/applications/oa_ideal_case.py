"""One ideal-source numerical case and its sole complete-cohort typed emission."""
from __future__ import annotations
from pathlib import Path
from itertools import product
from typing import Any
import numpy as np
from msplatform.analysis.peak_metrics import AnalysisSettings
from msplatform.inputs.oa_ideal_source_experiment import validate_experiment
from msplatform.contracts.machine_contracts import load_json
from msplatform.io.file_identity import file_sha256
from msplatform.results.oa_ideal_source import write_ideal_table
from msplatform.assembly.models.oa_tof.ideal_source_comparison import NumericalSourceSpec, build_numerical_source, propagate_ideal_source


def build_case_plan(config: dict[str, Any], seed: int) -> list[dict[str, Any]]:
    """Return residual-first cases; every comparison uses the same IDs and draws."""
    validate_experiment(config)
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("seed must be a nonnegative integer")
    cases: list[dict[str, Any]] = []
    for stage in ("residual_scan", "width_scan"):
        widths = [config[stage]["full_width_mm"]] if stage == "residual_scan" else config[stage]["full_widths_mm"]
        for sigma, width, replicate in product(config[stage]["residual_sigma_m_per_s"], widths, range(config["sampling"]["replicate_count"])):
            cases.append({"case_id": f"{stage}__{len(cases) + 1:04d}", "stage": stage,
                          "residual_sigma_m_per_s": sigma, "full_width_mm": width,
                          "seed": seed + replicate, "replicate": replicate})
    return cases


def _settings(analysis_contract_path: Path) -> AnalysisSettings:
    kde = load_json(analysis_contract_path)["kde"]
    return AnalysisSettings(grid_points=kde["grid_points"], bandwidth_multiplier=kde["bandwidth_multiplier"],
                            mode_threshold_fraction=kde["significant_mode_threshold_fraction"])


def _run_case(case: dict[str, Any], config: dict[str, Any], points: dict[str, Any],
              settings: AnalysisSettings, result_dir: Path) -> dict[str, Any]:
    source = build_numerical_source(NumericalSourceSpec(**config["source"]),
                                    particle_count=config["sampling"]["particle_count"], seed=case["seed"],
                                    full_width_mm=case["full_width_mm"], residual_sigma_m_per_s=case["residual_sigma_m_per_s"])
    names = ("three_zone_uncorrelated_setting", "three_zone_matched") if case["stage"] == "residual_scan" else ("two_zone_matched", "three_zone_matched")
    outputs = {name: propagate_ideal_source(source, points[name], settings=settings) for name in names}
    parquet_path = result_dir / f"{case['case_id']}__particles.parquet"
    table_name = "paired-residual" if case["stage"] == "residual_scan" else "paired-width"
    rows = ((int(particle_id), float(source.source_x_mm[index]), float(source.velocity_z_m_per_s[index]),
             *(value for name in names for value in (str(outputs[name].classification[index]),
                float(outputs[name].tof_us[index]) if np.isfinite(outputs[name].tof_us[index]) else None)))
            for index, particle_id in enumerate(source.particle_id))
    write_ideal_table(parquet_path, table_name, rows)
    arms = {}
    for name, result in outputs.items():
        if result.summary["status"] == "PEAK_METRICS_FAILED":
            raise ArithmeticError(f"{name}: {result.summary['reason']}")
        metrics = result.summary["peak_metrics"] or {}
        arms[name] = {**result.summary, "resolution": metrics.get("mass_resolution"),
                      "fwhm_ns": metrics.get("direct_fwhm_tof_ns"),
                      "model_arrival_fraction": result.summary["axial_model_reachability_fraction"]}
    before, after = (arms[name] for name in names)
    gain = 100 * (after["resolution"] / before["resolution"] - 1) if before["resolution"] and after["resolution"] else None
    eligible = gain is not None and all(r["model_arrival_fraction"] == 1 for r in arms.values())
    return {"case": case, "arms": arms, "resolution_gain_percent": gain,
            "comparison_eligible": eligible,
            "reason": "full mother cohort retained" if eligible else "loss, unsupported event topology, or undefined peak; not a fair full-cohort gain claim",
            "particles": {"path": parquet_path.name, "bytes": parquet_path.stat().st_size, "sha256": file_sha256(parquet_path), "format": table_name, "rows": len(source.particle_id)}}
