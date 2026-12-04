"""Explicit files and source-bound reports for ideal OA longitudinal theory."""
from __future__ import annotations
import csv
import json
from importlib.resources import files
from pathlib import Path
from typing import Any, Mapping
import numpy as np
from msplatform.components.orthogonal_accelerator.accelerator_time_focus import PhysicsContractError
from msplatform.assembly.models.oa_tof.axial_ideal import predict_times_us, compute_axial_closure
from msplatform.analysis.oa_cross_solver import comparison_metrics
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.io.file_identity import file_sha256 as _sha256
from msplatform.io.manifest_records import file_record, guarded_input_records


def _load_particle_csv(path: Path) -> tuple[np.ndarray, np.ndarray]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    if not rows:
        raise ValueError(f"particle CSV is empty: {path}")
    return (
        np.asarray([float(row["Z0Mm"]) for row in rows], dtype=float),
        np.asarray([float(row["TofUs"]) for row in rows], dtype=float),
    )


def _package_resource(relative: str) -> Path:
    parts = Path(relative).parts
    if parts[:2] != ("src", "msplatform") or ".." in parts:
        raise PhysicsContractError(f"resource must be package-relative: {relative}")
    return Path(str(files("msplatform").joinpath(*parts[2:]))).resolve(strict=True)


def _load_json(path: Path) -> Mapping[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise PhysicsContractError(f"{path} must contain a JSON object")
    return payload


def compare_dataset(
    baseline: dict[str, Any], mass_to_charge_th: float, path: Path
) -> dict[str, Any]:
    record = file_record(path, 'required_evidence')
    with guarded_input_records((record,)) as verify_inputs:
        source_z, actual = _load_particle_csv(path)
        verify_inputs()
        energy, old, coupled = predict_times_us(baseline, mass_to_charge_th, source_z)
        old_metrics = comparison_metrics(actual, old)
        coupled_metrics = comparison_metrics(actual, coupled)
        return {
            "particle_csv": str(path.resolve()),
            "particle_csv_sha256": _sha256(path),
            "particle_count": int(actual.size),
            "source_correlated_energy_range_V": [float(np.min(energy)), float(np.max(energy))],
            "old_reflectron_local_theory": old_metrics,
            "new_coupled_release_to_detector_theory": coupled_metrics,
            "new_vs_old_improvement_percent": {
                "absolute_rmse": 100.0
                * (1.0 - coupled_metrics["absolute_rmse_ns"] / old_metrics["absolute_rmse_ns"]),
                "centered_rmse": 100.0
                * (1.0 - coupled_metrics["centered_rmse_ns"] / old_metrics["centered_rmse_ns"]),
            },
        }



def validate_longitudinal_prediction(baseline_path: Path, comsol_csv: Path, simion_csv: Path, *,
                                     mass_to_charge_th: float = 524., output: Path | None = None) -> dict:
    """Compare both original predictions against each explicitly selected dataset."""
    records = [file_record(path, 'required_evidence') for path in (baseline_path, comsol_csv, simion_csv)]
    with guarded_input_records(records, output_paths=() if output is None else (output,)) as verify_inputs:
        baseline = _load_json(baseline_path)
        verify_inputs()
        report = {
            "schema_version": 1,
            "role": "oa_tof_longitudinal_theory_particlewise_validation",
            "baseline": str(baseline_path.resolve()),
            "baseline_sha256": _sha256(baseline_path),
            "mass_to_charge_Th": mass_to_charge_th,
            "old_theory_definition": (
                "nominal constant accelerator transit plus energy-dependent local "
                "dual-stage-reflectron time"
            ),
            "new_theory_definition": (
                "source-correlated accelerator transit plus dual-stage-reflectron "
                "time from release to detector"
            ),
            "datasets": {
                "comsol": compare_dataset(baseline, mass_to_charge_th, comsol_csv),
                "simion": compare_dataset(baseline, mass_to_charge_th, simion_csv),
            },
        }
        verify_inputs()
        if output is not None:
            write_json_atomic(output, report, allow_nan=False, replace=False)
        return report


def analyze_axial_ideal_closure(contract_path: Path, *, output: Path | None = None) -> dict:
    """Read and hold the original three author resources for the Arm 8 receipt."""
    contract_path = contract_path.resolve(strict=True)
    contract_record = file_record(contract_path, 'required_evidence')
    outputs = () if output is None else (output,)
    with guarded_input_records((contract_record,), output_paths=outputs) as verify_contract:
        contract = _load_json(contract_path)
        verify_contract()
        resolved_path = _package_resource(contract['resolved_geometry_path'])
        profile_path = _package_resource(contract['layout_profile_registry_path'])
        records = [file_record(path, 'required_evidence') for path in (resolved_path, profile_path)]
        with guarded_input_records(records, output_paths=outputs) as verify_resources:
            resolved = _load_json(resolved_path)
            verify_resources()
            profiles = _load_json(profile_path)
            verify_resources()
            receipt = compute_axial_closure(contract, resolved, profiles, input_records={
                'contract': {'path': str(contract_path), 'sha256': contract_record['sha256']},
                'resolved_geometry': {'path': str(resolved_path), 'sha256': records[0]['sha256']},
                'layout_profile': {'registry_path': str(profile_path),
                    'registry_sha256': records[1]['sha256'], 'layout_profile_id': contract['layout_profile_id']},
            })
            verify_resources()
            verify_contract()
            if output is not None:
                write_json_atomic(output, receipt, allow_nan=False, replace=False)
            return receipt
