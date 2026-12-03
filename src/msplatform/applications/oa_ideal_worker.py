"""Bound scientific worker: case observations and outputs, without Run/Store ownership."""
from __future__ import annotations

import argparse
import time
import traceback
from pathlib import Path
from typing import Any


from msplatform.analysis.peak_metrics import AnalysisSettings
from msplatform.contracts.machine_contracts import load_json
from msplatform.execution.retention import verify_record
from msplatform.io.file_identity import file_sha256

from msplatform.applications.oa_ideal_case import build_case_plan
from msplatform.analysis.oa_ideal_source_conclusions import assess_source_comparison
from msplatform.assembly.models.oa_tof.ideal_source_working_points import _working_points
from msplatform.applications.oa_ideal_case import _settings, _run_case
from msplatform.visualization.oa_ideal_source import export_comparison_figures
from msplatform.applications.oa_ideal_replay import _write_json, _digest, _reuse_case, _numerical_identity
from msplatform.applications import oa_ideal_worker_context as worker_context
from msplatform.applications.oa_ideal_worker_context import _require_store_capacity, _verify_scientific_worker_origin






def _write_report(run_dir: Path, records: list[dict[str, Any]], summary: dict[str, Any]) -> None:
    lines = ["# Ideal-field source comparison", "", f"Execution: {summary['status']}; elapsed {summary['elapsed_s']:.2f} s.", "", "Scope: synthetic axial sources, pulse-relative exact TOF, fixed geometry. Only mirror voltages change in the residual comparison. No 3D, physical transmission or global optimum claim.", ""]
    for result in summary["stages"]:
        lines.extend([f"## {result['stage']}", "", f"{result['scientific_status']}: {result['reason']}", ""])
        if "acceptance" in result:
            lines.extend(["|Residual (m/s)|Setting|Contiguous tested width (mm)|First failing width (mm)|", "|---:|---|---:|---:|"])
            for item in result["acceptance"]:
                lines.append(f"|{item['residual_sigma_m_per_s']}|{item['arm']}|{item['contiguous_tested_accepted_width_mm']}|{item['first_failing_width_mm']}|")
            lines.append("")
    lines.extend(["## Every case (all seeds, no selected best run)", "", "|Stage|Width (mm)|Residual (m/s)|Seed|Setting|R|FWHM (ns)|Model arrivals|", "|---|---:|---:|---:|---|---:|---:|---:|"])
    for record in records:
        case = record["case"]
        for name, arm in record["arms"].items():
            lines.append(f"|{case['stage']}|{case['full_width_mm']}|{case['residual_sigma_m_per_s']}|{case['seed']}|{name}|{arm['resolution']}|{arm['fwhm_ns']}|{arm['model_arrival_fraction']}|")
    if summary["failure_reason"]:
        lines.extend(["", "## Failure", "", f"{summary['failure_stage']}: {summary['failure_reason']}"])
    (run_dir / "results/report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _run_comparison_cases(config: dict[str, Any], *, seed: int, run_dir: Path,
                          identity: str, resume_from: Path | None,
                          settings: AnalysisSettings, frozen_inputs: dict,
                          capacity: dict) -> dict[str, Any]:
    """Keep original residual/width ordering and scientific checkpoints in one worker."""
    plan = build_case_plan(config, seed)
    started = time.perf_counter()
    records: list[dict[str, Any]] = []
    stages: list[dict[str, Any]] = []
    stage, reused, error, current_case = "working_points", 0, None, None
    status = "success"
    try:
        points = _working_points(config)
        _write_json(run_dir / "results/working_points.json", {"schema_version": 2, "role": "ideal_source_working_points",
                    "working_points": {k: v.to_dict() for k, v in points.items()}})
        for stage in ("residual_scan", "width_scan"):
            print(f"IDEAL_COMPARISON STAGE={stage} EVENT=START", flush=True)
            for case in (c for c in plan if c["stage"] == stage):
                stage = case["stage"]
                current_case = case["case_id"]
                _require_store_capacity(capacity)
                record = _reuse_case(resume_from, case, identity, run_dir / "results",
                                     frozen_inputs=frozen_inputs, settings=settings)
                if record is None:
                    record = _run_case(case, config, points, settings, run_dir / "results")
                    record["identity"] = identity
                    record["record_sha256"] = _digest(record)
                    _write_json(run_dir / "results" / f"{case['case_id']}.json", record)
                else:
                    reused += 1
                records.append(record)
                print(f"IDEAL_COMPARISON CASE={case['case_id']} EVENT=COMPLETE DONE={len(records)}/{len(plan)} REUSED={reused}", flush=True)
            conclusion = assess_source_comparison(stage, [r for r in records if r["case"]["stage"] == stage], config)
            stages.append(conclusion)
            _write_json(run_dir / "results" / f"{stage}__summary.json", conclusion)
            print(f"IDEAL_COMPARISON STAGE={stage} SCIENTIFIC_STATUS={conclusion['scientific_status']} REASON={conclusion['reason']}", flush=True)
            current_case = None
        stage = "figures"
        export_comparison_figures(records, config, run_dir / "results")
    except (Exception, KeyboardInterrupt) as exc:
        status = "interrupted" if isinstance(exc, KeyboardInterrupt) else "failed"
        error = f"{type(exc).__name__}: {exc}"
        (run_dir / "logs/failure.log").write_text(traceback.format_exc(), encoding="utf-8")
    summary = {"schema_version": 1, "role": "ideal_source_comparison_summary", "status": status,
               "stages": stages, "completed_cases": len(records), "planned_cases": len(plan), "reused_cases": reused,
               "failure_stage": stage if error else None, "failure_reason": error,
               "failure_case_id": current_case if error else None,
               "elapsed_s": time.perf_counter() - started,
               "next_action": "inspect stage conclusions" if status == "success" else "inspect failure.log; fix inputs/code if needed; resume unchanged cases only into a new run"}
    _write_report(run_dir, records, summary)
    external = {"legacy_case_csv_" + record["case"]["case_id"]: record["particles"]
                for record in records if "derived_from" in record}
    return {"summary": summary, "external_inputs": external}


def _scientific_worker(request_path: Path) -> None:
    """Consume bound run-local records and emit scientific completion, never owner files."""
    request = load_json(request_path)
    if (type(request.get("schema_version")) is not int or request["schema_version"] != 1
            or request.get("role") != "oa_tof_design_scientific_request"):
        raise ValueError("unsupported frozen TOF scientific request")
    frozen = request["scientific_inputs"]
    for name, record in frozen.items():
        verify_record("scientific input " + name, record)
    previous = (worker_context._BOUND_SCIENTIFIC_REQUEST, worker_context._WORKER_ORIGIN_REPORTED)
    worker_context._bind_scientific_worker_request(request)
    try:
        _verify_scientific_worker_origin()
        numerical_inputs = request["numerical_input_sha256"]
        if any(name not in frozen or frozen[name]["sha256"] != value
               for name, value in numerical_inputs.items()):
            raise ValueError("Frozen numerical input identity differs from scientific role records")
        if _numerical_identity(numerical_inputs, seed=request["seed"]) != request["numerical_identity"]:
            raise ValueError("Selected scientific worker Python/NumPy/SciPy environment differs from the bound numerical identity")
        config = load_json(Path(frozen["experiment"]["path"]))
        settings = _settings(Path(frozen["analysis_contract"]["path"]))
        shared = dict(seed=request["seed"], run_dir=Path(request["run_directory"]),
                      identity=request["numerical_identity"], settings=settings)
        capacity = request["capacity_session"]
        _require_store_capacity(capacity)
        if config["role"] == "ideal_source_comparison":
            result = _run_comparison_cases(config, **shared,
                resume_from=None if request["resume_from"] is None else Path(request["resume_from"]),
                frozen_inputs=frozen, capacity=capacity)
        elif config["role"] == "ideal_acceptance_theory":
            from .oa_ideal_acceptance import _run_theory_cases
            result = _run_theory_cases(config, load_json(Path(frozen["reference_config"]["path"])),
                **shared, max_workers=request["max_workers"])
        elif config["role"] == "ideal_source_slope_scan":
            from .oa_ideal_slope import _run_slope_cases
            result = _run_slope_cases(config, **shared)
        else:
            raise ValueError("unsupported frozen TOF scientific role")
        _require_store_capacity(capacity)
        for name, record in frozen.items():
            verify_record("completed scientific input " + name, record)
        _write_json(Path(request["outputs"]["completion"]), dict(schema_version=1,
            role="oa_tof_design_scientific_completion", request_sha256=file_sha256(request_path),
            result=result))
    finally:
        worker_context._BOUND_SCIENTIFIC_REQUEST, worker_context._WORKER_ORIGIN_REPORTED = previous


def main() -> None:
    parser = argparse.ArgumentParser(description="Execute only one admitted frozen scientific request.")
    parser.add_argument("--worker-request", type=Path, required=True)
    args = parser.parse_args()
    _scientific_worker(args.worker_request)


if __name__ == "__main__":
    main()
