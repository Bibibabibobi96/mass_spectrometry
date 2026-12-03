"""File analysis and plots for explicit paired OA-TOF truncation diagnostics.

This calculation writes separate diagnostics; it neither runs a solver nor
changes or certifies the source run.
"""
from __future__ import annotations

from importlib.resources import files
import json
import sys
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from msplatform.execution.context import python_runtime_version
from msplatform.analysis.peak_metrics import AnalysisSettings, compute_peak_metrics
from msplatform.analysis.oa_truncation import (
    _family_masks, _evaluate_policy, _common_intersection_masks,
)
from msplatform.io.manifest_records import file_record, guarded_input_records
from msplatform.io.strict_json import load_json_object
from msplatform.results.single_reflection_particle_table import read_particle_table
from msplatform.results.oa_truncation import write_truncation_metrics


PHYSICAL_CONTRACT = Path(str(files("msplatform.components.single_reflection_oa_tof"))) / "config/resolved_geometry.json"


def _paired_frames(left_path: Path, right_path: Path, *,
                   detector_center_x_mm: float | None = None,
                   detector_center_y_mm: float = 0.0) -> tuple[pd.DataFrame, pd.DataFrame]:
    if detector_center_x_mm is None:
        detector_center_x_mm = float(json.loads(PHYSICAL_CONTRACT.read_text(encoding="utf-8"))["coordinate_convention"]["detector_x"])
    left, _ = read_particle_table(
        left_path, detector_center_x_mm, detector_center_y_mm
    )
    right, _ = read_particle_table(
        right_path, detector_center_x_mm, detector_center_y_mm
    )
    left = left.sort_values("particle_id").reset_index(drop=True)
    right = right.sort_values("particle_id").reset_index(drop=True)
    if not np.array_equal(left["particle_id"], right["particle_id"]):
        raise ValueError("Truncation diagnostics require identical paired particle IDs")
    required = {
        "initial_x_mm", "initial_y_mm", "initial_z_mm", "initial_energy_eV",
        "detector_x_mm", "detector_y_mm",
    }
    for label, frame in (("left", left), ("right", right)):
        missing = required.difference(frame.columns)
        if missing:
            raise ValueError(f"{label} particle table lacks {sorted(missing)}")
    for column in ("initial_x_mm", "initial_y_mm", "initial_z_mm", "initial_energy_eV"):
        if not np.allclose(left[column], right[column], rtol=0, atol=1e-9):
            raise ValueError(f"Paired source column differs across solvers: {column}")
    return left, right


def calculate_truncation(request, *, artifact_store, budget_bytes: int) -> dict[str, Any]:
    """Publish an explicit paired diagnostic in the caller's ArtifactStore."""
    from msplatform.execution.owner import store_growth_accountant
    from msplatform.inputs.oa_truncation import OaTruncationRequest
    from msplatform.storage import ArtifactStore

    if not isinstance(request, OaTruncationRequest):
        raise TypeError("expected OaTruncationRequest")
    if not isinstance(artifact_store, ArtifactStore):
        raise TypeError("truncation requires an explicit ArtifactStore")
    if type(budget_bytes) is not int or not 0 < budget_bytes <= 2**63 - 1:
        raise ValueError("budget_bytes must be a positive integer")
    geometry = request.geometry if request.geometry is not None else PHYSICAL_CONTRACT
    inputs = {name: file_record(path.resolve(strict=True), "required_evidence") for name, path in
              (("left", request.left), ("right", request.right), ("settings", request.settings),
               ("geometry", geometry))}
    from msplatform.analysis import oa_truncation as truncation_analysis, peak_metrics
    from msplatform.results import oa_truncation as truncation_results, single_reflection_particle_table
    from msplatform.inputs import oa_truncation as truncation_input
    code = [file_record(Path(module.__file__).resolve(strict=True), "required_evidence") for module in (
        sys.modules[__name__], truncation_analysis, peak_metrics, truncation_results,
        single_reflection_particle_table, truncation_input)]
    with guarded_input_records([*inputs.values(), *code]) as verify:
        run_id, work = artifact_store.begin_run()
        with artifact_store.run_writer(run_id):
            try:
                with artifact_store.reserve(budget_bytes) as reservation:
                    artifact_store.mark_running(run_id)
                    account = store_growth_accountant(artifact_store, reservation, budget_bytes, work)
                    (work / "request.json").write_text(json.dumps({
                        "schema_version": 1, "role": "oa_truncation_request", "inputs": inputs,
                        "left_label": request.left_label, "right_label": request.right_label,
                        "nominal_mass_da": request.nominal_mass_da, "code": code,
                    }, allow_nan=False, indent=2) + "\n", encoding="utf-8")
                    verify()
                    account(work)
                    result = _write_truncation_outputs(inputs, output_dir=work, left_label=request.left_label,
                        right_label=request.right_label, nominal_mass=request.nominal_mass_da)
                    verify()
                    account(work)
                    _, published = artifact_store.publish_run(work, run_id=run_id)
                return {"status": result["status"], "store_run_id": run_id,
                        "store_run_path": str(published),
                        "summary": file_record(published / "truncation_summary.json", "required_evidence")}
            except BaseException as failure:
                status = artifact_store.run_status(run_id)["execution_status"]
                if status == "running":
                    artifact_store.finish_run(run_id, "failed", reason=str(failure))
                elif status == "queued":
                    artifact_store.set_queued_reason(run_id, str(failure))
                failure.add_note("Store run_id: " + run_id)
                raise


def _write_truncation_outputs(inputs, *, output_dir, left_label, right_label, nominal_mass):
    mode = load_json_object(Path(inputs["settings"]["path"]))
    if (type(mode.get("schema_version")) is not int
            or (mode["schema_version"], mode.get("role")) != (1, "oa_tof_truncation_settings")
            or not isinstance(mode.get("truncation_diagnostic"), dict)):
        raise ValueError("Current OA truncation settings identity differs")
    geometry = load_json_object(Path(inputs["geometry"]["path"]))
    source_center = float(geometry["particle_source"]["center_z_mm"])
    left, right = _paired_frames(Path(inputs["left"]["path"]), Path(inputs["right"]["path"]),
        detector_center_x_mm=float(geometry["coordinate_convention"]["detector_x"]))
    frames = {left_label: left, right_label: right}
    diagnostic = mode["truncation_diagnostic"]
    settings = AnalysisSettings()
    resamples = int(diagnostic["bootstrap_resamples"])
    seed = int(diagnostic["bootstrap_seed"])
    records: list[dict[str, Any]] = []
    masks_by_family: dict[str, dict[str, list[tuple[str, float, np.ndarray]]]] = {}

    for family in ("energy", "radius", "source_z"):
        solver_masks = {
            label: _family_masks(mode, frame, family, source_center=source_center)
            for label, frame in frames.items()
        }
        masks_by_family[family] = solver_masks
        policy = "solver_specific" if family == "radius" else "shared_source_gate"
        records.extend(
            _evaluate_policy(
                frames, solver_masks, family, policy, nominal_mass,
                resamples, seed + 10000 * (len(records) + 1), settings,
            )
        )
        if family == "radius":
            intersection = _common_intersection_masks(
                solver_masks[left_label], solver_masks[right_label]
            )
            paired_masks = {left_label: intersection, right_label: intersection}
            records.extend(
                _evaluate_policy(
                    frames, paired_masks, family, "paired_intersection",
                    nominal_mass, resamples, seed + 90000, settings,
                )
            )

    table = pd.DataFrame(records)
    output_dir.mkdir(parents=True, exist_ok=True)
    metrics_path = output_dir / "truncation_metrics.parquet"
    metrics_record = write_truncation_metrics(metrics_path, table)

    colors = {left_label: "#1f77b4", right_label: "#d62728"}
    fig, axes = plt.subplots(1, 3, figsize=(15, 4.5), constrained_layout=True)
    for axis, family in zip(axes, ("energy", "radius", "source_z"), strict=True):
        policy = "solver_specific" if family == "radius" else "shared_source_gate"
        selected = table[(table["family"] == family) & (table["acceptance_policy"] == policy)]
        for solver in (left_label, right_label):
            rows = selected[selected["solver"] == solver].sort_values("retained_fraction")
            y = rows["matched_fwhm_mass_Da_median"].to_numpy()
            lower = y - rows["matched_fwhm_mass_Da_p2p5"].to_numpy()
            upper = rows["matched_fwhm_mass_Da_p97p5"].to_numpy() - y
            axis.errorbar(
                100 * rows["retained_fraction"], y, yerr=np.vstack([lower, upper]),
                marker="o", capsize=3, color=colors[solver], label=solver,
            )
            for _, row in rows.iterrows():
                axis.annotate(str(row["cut"]), (100 * row["retained_fraction"], row["matched_fwhm_mass_Da_median"]), fontsize=7)
        axis.set(xlabel="retained particles (%)", ylabel="matched-N FWHM (Da)", title=family.replace("_", " "))
        axis.grid(alpha=0.25)
    axes[0].legend()
    fig.savefig(output_dir / "truncation_sensitivity.png", dpi=180)
    plt.close(fig)

    fig, axes = plt.subplots(3, 2, figsize=(11, 11), constrained_layout=True)
    rng = np.random.default_rng(seed)
    for row_index, family in enumerate(("energy", "radius", "source_z")):
        for column_index, solver in enumerate((left_label, right_label)):
            axis = axes[row_index, column_index]
            family_masks = masks_by_family[family][solver]
            common_n = min(int(mask.sum()) for _, _, mask in family_masks)
            for line_index, (label, _, mask) in enumerate((family_masks[0], family_masks[-1])):
                candidates = np.flatnonzero(mask)
                selected_ids = rng.choice(candidates, common_n, replace=False)
                metrics, spectra = compute_peak_metrics(
                    frames[solver].iloc[selected_ids]["tof_us"].to_numpy(), nominal_mass, settings
                )
                axis.plot(
                    spectra["mass_grid_Da"] - nominal_mass,
                    spectra["mass_density_normalized"],
                    label=f"{label}; N={common_n}",
                    linewidth=1.5,
                    linestyle="-" if line_index == 0 else "--",
                )
            axis.set(title=f"{solver}: {family.replace('_', ' ')}",
                     xlabel=f"apparent mass - {nominal_mass:g} (Da)", ylabel="normalized density")
            axis.legend(fontsize=8)
    fig.savefig(output_dir / "truncation_peak_overlays.png", dpi=180)
    plt.close(fig)

    result = {
        "schema_version": 4,
        "status": "PASS",
        "role": "oa_tof_recorded_truncation_diagnostic",
        "physical_interpretation": {
            "energy_and_source_z": "Equivalence to source truncation requires noninteracting particles and a complete hit census.",
            "radius": "post-hoc active-area acceptance mask; detector metal geometry and electrostatic field are unchanged",
            "source_geometry_changed": False,
        },
        "python": python_runtime_version(),
        "bootstrap_resamples": resamples,
        "inputs": inputs,
        "metrics": dict(metrics_record, path=metrics_path.name),
    }
    (output_dir / "truncation_summary.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8"
    )
    return result
