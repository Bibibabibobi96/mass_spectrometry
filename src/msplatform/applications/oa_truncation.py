"""File analysis and plots for explicit paired OA-TOF truncation diagnostics.

This calculation writes separate diagnostics; it neither runs a solver nor
changes or certifies the source run.
"""
from __future__ import annotations

from contextlib import ExitStack
from importlib.resources import files
import json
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
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record
from msplatform.io.strict_json import load_json_object
from msplatform.results.single_reflection_particle_table import read_particle_table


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


def analyze_truncation(
    left_path: Path,
    right_path: Path,
    settings_path: Path,
    output_dir: Path,
    left_label: str = "COMSOL",
    right_label: str = "SIMION",
    nominal_mass: float = 524.0,
    *, geometry_path: Path = PHYSICAL_CONTRACT,
) -> dict[str, Any]:
    if not left_label.strip() or not right_label.strip() or left_label == right_label:
        raise ValueError("Truncation comparisons require two distinct nonempty solver labels")
    if not np.isfinite(nominal_mass) or nominal_mass <= 0:
        raise ValueError("Truncation nominal mass must be finite and positive")
    inputs = {name: file_record(path, "required_evidence") for name, path in
              (("left", left_path), ("right", right_path), ("settings", settings_path),
               ("geometry", geometry_path))}
    destination = output_dir.resolve()
    sources = [Path(record["path"]).resolve(strict=True) for record in inputs.values()]
    if any(source.is_relative_to(destination) for source in sources):
        raise ValueError("Truncation output would contain an original input")
    output_names = ("truncation_metrics.csv", "truncation_summary.json", "truncation_sensitivity.png",
                    "truncation_peak_overlays.png")
    outputs = [destination / name for name in output_names]
    for index, target in enumerate(outputs):
        others = [*sources, *outputs[:index]]
        if any(target.resolve() == other.resolve() or (target.exists() and other.exists()
                and target.samefile(other)) for other in others):
            raise ValueError("Truncation output aliases an original input or another output")
    with ExitStack() as held:
        for record, path in zip(inputs.values(), sources, strict=True):
            held.enter_context(guarded_file_identity(path, expected_bytes=record["bytes"], expected_sha256=record["sha256"]))
        return _write_truncation_outputs(inputs, output_dir=destination, left_label=left_label,
                                         right_label=right_label, nominal_mass=nominal_mass)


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
    metrics_path = output_dir / "truncation_metrics.csv"
    table.to_csv(metrics_path, index=False)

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
        "schema_version": 2,
        "status": "PASS",
        "role": "oa_tof_recorded_truncation_diagnostic",
        "physical_interpretation": {
            "energy_and_source_z": "Equivalence to source truncation requires noninteracting particles and a complete hit census.",
            "radius": "post-hoc active-area acceptance mask; detector metal geometry and electrostatic field are unchanged",
            "source_geometry_changed": False,
        },
        "python": python_runtime_version(),
        "bootstrap_resamples": resamples,
        "inputs": {name: {"path": record["path"], "sha256": record["sha256"]} for name, record in inputs.items()},
        "metrics": dict(file_record(metrics_path, "required_evidence"), rows=len(table)),
    }
    (output_dir / "truncation_summary.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8"
    )
    return result
