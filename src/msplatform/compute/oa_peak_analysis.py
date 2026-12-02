"""Shared OA single-export analysis and exact existing file/figure emission.

This application calculation consumes the existing particle-table reader and
shared peak/plot implementations. It does not launch a solver or publish a
Store asset. The caller owns run registration, input protection and publication.
"""
from __future__ import annotations

from importlib.resources import files
import json
from pathlib import Path
import sys
from typing import Any

import matplotlib
matplotlib.use("Agg")
import numpy as np
import pandas as pd
import scipy

from msplatform.execution.context import python_runtime_version
from msplatform.analysis.peak_metrics import AnalysisSettings
from msplatform.analysis.single_reflection_peak_analysis import analyze_peak_frame
from msplatform.analysis.single_reflection_plotting import (
    plot_single as _plot_single, plot_source_mapping as _plot_source_mapping)
from msplatform.io.file_identity import file_sha256
from msplatform.results import single_reflection_particle_table as particle_table
from msplatform.results.peak_spectrum import write_peak_spectrum


PROJECT_DIR = Path(str(files("msplatform.components.single_reflection_oa_tof"))).resolve()
DEFAULT_CONTRACT = PROJECT_DIR / "config" / "analysis_contract.json"
PHYSICAL_CONTRACT = PROJECT_DIR / "config" / "resolved_geometry.json"
_physical_geometry = json.loads(PHYSICAL_CONTRACT.read_text(encoding="utf-8"))
DEFAULT_DETECTOR_CENTER_X_MM = float(
    _physical_geometry["coordinate_convention"]["detector_x"]
)
DEFAULT_DETECTOR_CENTER_Y_MM = 0.0


def read_particle_table(
    path: Path,
    detector_center_x_mm: float = DEFAULT_DETECTOR_CENTER_X_MM,
    detector_center_y_mm: float = DEFAULT_DETECTOR_CENTER_Y_MM,
    column_overrides: dict[str, str] | None = None,
    declared_event: str | None = None,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Normalize supported COMSOL/SIMION CSV or GUI XLSX columns."""

    return particle_table.read_particle_table(
        path, detector_center_x_mm, detector_center_y_mm, column_overrides, declared_event,
    )


def load_contract(path: Path = DEFAULT_CONTRACT) -> tuple[dict[str, Any], AnalysisSettings]:
    with path.open("r", encoding="utf-8") as stream:
        contract = json.load(stream)
    kde = contract["kde"]
    settings = AnalysisSettings(
        grid_points=int(kde["grid_points"]),
        bandwidth_multiplier=float(kde["bandwidth_multiplier"]),
        mode_threshold_fraction=float(kde["significant_mode_threshold_fraction"]),
    )
    return contract, settings


def runtime_provenance(contract_path: Path) -> dict[str, Any]:
    return {
        "python_version": python_runtime_version(),
        "python_executable": sys.executable,
        "numpy_version": np.__version__,
        "scipy_version": scipy.__version__,
        "pandas_version": pd.__version__,
        "matplotlib_version": matplotlib.__version__,
        "analysis_contract": str(contract_path.resolve()),
        "analysis_contract_sha256": file_sha256(contract_path),
    }


def _json_default(value: Any) -> Any:
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f"Cannot serialize {type(value)!r}")


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(
            value,
            stream,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
            default=_json_default,
        )
        stream.write("\n")




def analyze_single(
    input_path: Path,
    output_dir: Path,
    nominal_mass_Da: float,
    label: str | None = None,
    detector_center_x_mm: float = DEFAULT_DETECTOR_CENTER_X_MM,
    detector_center_y_mm: float = DEFAULT_DETECTOR_CENTER_Y_MM,
    contract_path: Path = DEFAULT_CONTRACT,
    column_overrides: dict[str, str] | None = None,
    declared_event: str | None = None,
    *,
    result_schema_version: int = 3,
    export_detected_observations: bool = False,
) -> dict[str, Any]:
    """Write protocol 3 (legacy) or 4 (strict nominal-mass) results.

    Protocol 4 requires metadata 2 and the explicit nominal-mass resolution key;
    readers must select the protocol before consuming metrics.
    """
    if type(export_detected_observations) is not bool:
        raise ValueError("export_detected_observations must be an explicit boolean")
    if type(result_schema_version) is not int or result_schema_version not in (3, 4):
        raise ValueError("unsupported peak result schema_version")
    contract, settings = load_contract(contract_path)
    frame, import_metadata = read_particle_table(
        input_path,
        detector_center_x_mm,
        detector_center_y_mm,
        column_overrides=column_overrides,
        declared_event=declared_event,
    )
    metrics, spectra, source_arrays = analyze_peak_frame(
        frame, nominal_mass_Da, settings, result_schema_version=result_schema_version,
    )

    output_dir.mkdir(parents=True, exist_ok=True)
    result = {
        "schema_version": result_schema_version,
        "status": "PASS",
        "label": label or input_path.stem,
        "input": {
            "path": str(input_path.resolve()),
            "bytes": input_path.stat().st_size,
            "sha256": file_sha256(input_path),
            **import_metadata,
        },
        "settings": settings.to_dict(),
        "runtime": runtime_provenance(contract_path),
        "metrics": metrics,
    }
    if result_schema_version == 4:
        result["analysis_contract_schema_version"] = int(contract["schema_version"])
    result["spectrum_product"] = write_peak_spectrum(
        output_dir, spectra, analysis_metadata=metrics["analysis_metadata"])
    result["detected_observation_export"] = (particle_table.export_detected_observations(
        output_dir, frame, source_input=result["input"]) if export_detected_observations else None)
    write_json(output_dir / "metrics.json", result)
    _plot_single(
        frame, metrics, spectra, result["label"], output_dir / "peak_overview.png",
        result_schema_version=result_schema_version,
    )
    if source_arrays is not None:
        pd.DataFrame(
            {
                "initial_z_bin_center_mm": source_arrays["z_bin_center_mm"],
                "particle_count": source_arrays["z_bin_particle_count"],
                "mean_tof_us": source_arrays["z_bin_mean_tof_us"],
                "std_tof_ns": source_arrays["z_bin_std_tof_ns"],
            }
        ).to_csv(output_dir / "source_mapping_bins.csv", index=False)
        _plot_source_mapping(
            frame,
            source_arrays,
            metrics["source_mapping"],
            output_dir / "initial_z_tof_mapping.png",
        )
    return result
