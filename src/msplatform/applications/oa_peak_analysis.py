"""Shared OA single-export analysis and exact existing file/figure emission.

This application calculation consumes the existing particle-table reader and
shared peak/plot implementations. It does not launch a solver or publish a
Store asset. The caller owns run registration, input protection and publication.
"""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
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
from msplatform.analysis.single_reflection_peak_analysis import analyze_peak_frame, audit_simion_recording, compare_peak_frames
from msplatform.analysis.single_reflection_plotting import (
    plot_single as _plot_single, plot_source_mapping as _plot_source_mapping,
    _plot_source_mapping_comparison, _plot_comparison, _plot_detector_comparison)
from msplatform.io.file_identity import file_sha256
from msplatform.io.manifest_records import (
    file_record, guarded_input_records, reject_input_output_aliases, verify_record,
)
from msplatform.results import single_reflection_particle_table as particle_table
from msplatform.results.peak_spectrum import write_peak_spectrum, write_source_mapping_bins
from msplatform.results.paired_source_mapping import write_paired_source_mapping
from msplatform.results.oa_peak_comparison_tables import write_comparison_table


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


def runtime_provenance(contract_path: Path, *, contract_sha256: str | None = None) -> dict[str, Any]:
    return {
        "python_version": python_runtime_version(),
        "python_executable": sys.executable,
        "numpy_version": np.__version__,
        "scipy_version": scipy.__version__,
        "pandas_version": pd.__version__,
        "matplotlib_version": matplotlib.__version__,
        "analysis_contract": str(contract_path.resolve()),
        "analysis_contract_sha256": file_sha256(contract_path) if contract_sha256 is None else contract_sha256,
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




_SINGLE_OUTPUTS = ('metrics.json', 'spectra.parquet', 'detected_observations.parquet',
    'peak_overview.png', 'source_mapping_bins.parquet', 'initial_z_tof_mapping.png')
_COMPARISON_OUTPUTS = ('comparison_metrics.json', 'source_mapping_particles.parquet',
    'comparison_spectra.parquet', 'peak_shape_comparison.png', 'detector_landing_particles.parquet',
    'detector_landing_comparison.png', 'source_mapping_fits.parquet', 'source_mapping_comparison.png')


@contextmanager
def _held_peak_inputs(paths, *, output_dir: Path, output_names):
    """Use the shared guard and expose its bound records to the Store caller."""
    records = [file_record(Path(path).resolve(strict=True), 'required_evidence') for path in paths]
    with guarded_input_records(records, output_paths=[output_dir / name for name in output_names]) as verify_inputs:
        verify_inputs.records = records
        yield verify_inputs


def _write_single(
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
    detector_request_path: Path | None = None,
    _store_input_records: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Write protocol 3 (legacy) or 4 (strict nominal-mass) results.

    Protocol 4 requires metadata 2 and the explicit nominal-mass resolution key;
    readers must select the protocol before consuming metrics.
    """
    if type(export_detected_observations) is not bool:
        raise ValueError("export_detected_observations must be an explicit boolean")
    if type(result_schema_version) is not int or result_schema_version not in (3, 4):
        raise ValueError("unsupported peak result schema_version")
    source_paths = (input_path, contract_path)
    source_roles = ('particle_source', 'analysis_contract')
    if detector_request_path is not None:
        source_paths += (detector_request_path,)
        source_roles += ('detector_request',)
    if _store_input_records is None:
        input_scope = _held_peak_inputs(source_paths, output_dir=output_dir, output_names=_SINGLE_OUTPUTS)
    else:
        # The Store's owner holds these same records before invoking its build
        # callback and through publication; don't rebind or reacquire them.
        if any(role not in _store_input_records for role in source_roles):
            raise ValueError('peak analysis inputs are not bound by the Store')
        sources = tuple(Path(_store_input_records[role]['path']) for role in source_roles)
        if sources != source_paths:
            raise ValueError('peak analysis paths differ from the Store input records')
        reject_input_output_aliases(sources, (output_dir / name for name in _SINGLE_OUTPUTS))
        input_scope = nullcontext()
    with input_scope as verify_held:
        def verify_at(*record_names):
            if verify_held is not None:
                verify_held()
            else:
                for name in record_names:
                    verify_record('guarded input', _store_input_records[name])

        contract, settings = load_contract(contract_path)
        verify_at('analysis_contract')
        if detector_request_path is None:
            frame, import_metadata = read_particle_table(
                input_path, detector_center_x_mm, detector_center_y_mm,
                column_overrides=column_overrides, declared_event=declared_event)
            verify_at('particle_source')
        else:
            from msplatform.results.oa_saved_detector_cohort import read_detector_handoff
            from msplatform.results.single_reflection_particle_table import normalize_particle_table

            verify_at('detector_request')
            cohort, authority = read_detector_handoff(input_path, detector_request_path)
            if (authority['nominal_mass_Da'], authority['label']) != (nominal_mass_Da, label):
                raise ValueError('detector analysis inputs differ from the admitted handoff')
            frame, import_metadata = normalize_particle_table(
                cohort, 'COMSOL saved detector cohort Parquet', detector_center_x_mm, detector_center_y_mm,
                column_overrides=column_overrides, declared_event=declared_event)
            verify_at('particle_source', 'detector_request')
        metrics, spectra, source_arrays = analyze_peak_frame(
            frame, nominal_mass_Da, settings, result_schema_version=result_schema_version,
        )

        if _store_input_records is None:
            input_identity = {
                "path": str(input_path.resolve()),
                "bytes": input_path.stat().st_size,
                "sha256": file_sha256(input_path),
            }
            contract_digest = None
        else:
            particle_record = _store_input_records["particle_source"]
            input_identity = {key: particle_record[key] for key in ("path", "bytes", "sha256")}
            contract_digest = _store_input_records["analysis_contract"]["sha256"]
        result = {
            "schema_version": result_schema_version,
            "status": "PASS",
            "label": label or input_path.stem,
            "input": {
                **input_identity,
                **import_metadata,
            },
            "settings": settings.to_dict(),
            "runtime": runtime_provenance(contract_path, contract_sha256=contract_digest),
            "metrics": metrics,
        }
        if result_schema_version == 4:
            result["analysis_contract_schema_version"] = int(contract["schema_version"])
        verify_at('particle_source', 'analysis_contract')
        output_dir.mkdir(parents=True, exist_ok=True)
        result["spectrum_product"] = write_peak_spectrum(
            output_dir, spectra, analysis_metadata=metrics["analysis_metadata"])
        result["detected_observation_export"] = (particle_table.export_detected_observations(
            output_dir, frame, source_input=result["input"]) if export_detected_observations else None)
        result["source_mapping_bin_product"] = (write_source_mapping_bins(output_dir, source_arrays)
            if source_arrays is not None else None)
        write_json(output_dir / "metrics.json", result)
        _plot_single(
            frame, metrics, spectra, result["label"], output_dir / "peak_overview.png",
            result_schema_version=result_schema_version,
        )
        if source_arrays is not None:
            _plot_source_mapping(
                frame,
                source_arrays,
                metrics["source_mapping"],
                output_dir / "initial_z_tof_mapping.png",
            )
        return result



def _write_simion_recording(
    input_path: Path,
    output_dir: Path,
    nominal_mass_Da: float,
    expected_particles: int,
    expected_pa_instance: int,
    expected_detector_z_mm: float,
    detector_radius_mm: float,
    detector_center_x_mm: float = DEFAULT_DETECTOR_CENTER_X_MM,
    detector_center_y_mm: float = DEFAULT_DETECTOR_CENTER_Y_MM,
    column_overrides: dict[str, str] | None = None,
    declared_event: str | None = None,
    program_state: str = "on",
    export_detected_observations: bool = False,
    contract_path: Path = DEFAULT_CONTRACT,
    result_schema_version: int = 3,
) -> dict[str, Any]:
    if type(export_detected_observations) is not bool:
        raise ValueError("export_detected_observations must be an explicit boolean")
    with _held_peak_inputs((input_path, contract_path), output_dir=output_dir, output_names=(*_SINGLE_OUTPUTS, 'recording_audit.json')) as verify_inputs:
        result = _write_single(
            input_path,
            output_dir,
            nominal_mass_Da,
            label="SIMION GUI Data Recording",
            detector_center_x_mm=detector_center_x_mm,
            detector_center_y_mm=detector_center_y_mm,
            column_overrides=column_overrides,
            declared_event=declared_event,
            export_detected_observations=export_detected_observations,
            contract_path=contract_path,
            result_schema_version=result_schema_version,
        )
        verify_inputs()
        frame, import_metadata = read_particle_table(
            input_path,
            detector_center_x_mm,
            detector_center_y_mm,
            column_overrides=column_overrides,
            declared_event=declared_event,
        )
        verify_inputs()
        audit = audit_simion_recording(
            frame,
            import_metadata,
            expected_particles,
            expected_pa_instance,
            expected_detector_z_mm,
            detector_radius_mm,
            program_state,
        )
        verify_inputs()
        write_json(output_dir / "recording_audit.json", audit)
        result["recording_audit"] = audit
        result["status"] = audit["status"]
        write_json(output_dir / "metrics.json", result)
        return result


def _publish_single_request(request, *, artifact_store, budget_bytes, recording):
    from msplatform.execution.owner import publish_recorded_analysis
    from msplatform.analysis import single_reflection_peak_analysis, single_reflection_plotting, peak_metrics
    from msplatform.inputs import oa_peak_single
    from msplatform.results import peak_spectrum

    contract = request.contract if request.contract is not None else DEFAULT_CONTRACT
    input_path = request.input.resolve(strict=True)
    contract = contract.resolve(strict=True)
    inputs = {name: file_record(path, 'required_evidence') for name, path in
              (('particle_source', input_path), ('analysis_contract', contract),
               ('resolved_geometry', PHYSICAL_CONTRACT.resolve(strict=True)))}
    code = [file_record(Path(module.__file__).resolve(strict=True), 'required_evidence') for module in (
        sys.modules[__name__], single_reflection_peak_analysis, single_reflection_plotting,
        peak_metrics, particle_table, peak_spectrum, oa_peak_single)]
    x = DEFAULT_DETECTOR_CENTER_X_MM if request.detector_center_x_mm is None else request.detector_center_x_mm
    y = DEFAULT_DETECTOR_CENTER_Y_MM if request.detector_center_y_mm is None else request.detector_center_y_mm
    options = dict(column_overrides=None if request.column_overrides is None else dict(request.column_overrides),
        declared_event=request.declared_event, export_detected_observations=request.export_detected_observations,
        contract_path=contract, result_schema_version=request.result_schema_version)
    parameters = dict(nominal_mass_da=request.nominal_mass_da, label=request.label,
        detector_center_x_mm=x, detector_center_y_mm=y, **options)
    parameters['contract_path'] = str(contract)
    if recording:
        parameters.update(expected_particles=request.expected_particles, expected_pa_instance=request.expected_pa_instance,
            expected_detector_z_mm=request.expected_detector_z_mm, detector_radius_mm=request.detector_radius_mm,
            program_state=request.program_state)

    def build(work):
        if recording:
            return _write_simion_recording(input_path, work, request.nominal_mass_da, request.expected_particles,
                request.expected_pa_instance, request.expected_detector_z_mm, request.detector_radius_mm,
                x, y, program_state=request.program_state, **options)
        return _write_single(input_path, work, request.nominal_mass_da, request.label, x, y,
            _store_input_records=inputs, **options)

    result, run_id, published = publish_recorded_analysis(artifact_store, budget_bytes=budget_bytes,
        request=dict(schema_version=1, role='oa_peak_recording_request' if recording else 'oa_peak_single_request',
                     inputs=inputs, code=code, parameters=parameters), build=build)
    return dict(status=result['status'], store_run_id=run_id, store_run_path=str(published),
                metrics=file_record(published/'metrics.json', 'required_evidence'))


def calculate_peak_single(request, *, artifact_store, budget_bytes):
    """Publish one recorded particle peak analysis in the selected Store."""
    from msplatform.inputs.oa_peak_single import OaPeakSingleRequest
    if type(request) is not OaPeakSingleRequest:
        raise TypeError('expected OaPeakSingleRequest')
    return _publish_single_request(request, artifact_store=artifact_store, budget_bytes=budget_bytes, recording=False)


def calculate_peak_recording(request, *, artifact_store, budget_bytes):
    """Publish the recorded SIMION peak and its independent audit."""
    from msplatform.inputs.oa_peak_single import OaPeakSimionRecordingRequest
    if type(request) is not OaPeakSimionRecordingRequest:
        raise TypeError('expected OaPeakSimionRecordingRequest')
    return _publish_single_request(request, artifact_store=artifact_store, budget_bytes=budget_bytes, recording=True)


def _write_peak_comparison(
    left_path: Path,
    right_path: Path,
    output_dir: Path,
    nominal_mass_Da: float,
    left_label: str = "left",
    right_label: str = "right",
    paired_particle_ids_required: bool = False,
    bootstrap_resamples: int = 0,
    bootstrap_seed: int = 20260715,
    contract_path: Path = DEFAULT_CONTRACT,
) -> dict[str, Any]:
    if bootstrap_resamples > 0 and not paired_particle_ids_required:
        raise ValueError("Paired bootstrap requires explicit paired_particle_ids_required=True")
    with _held_peak_inputs((left_path, right_path, contract_path), output_dir=output_dir, output_names=_COMPARISON_OUTPUTS) as verify_inputs:
        contract, settings = load_contract(contract_path)
        verify_inputs()
        left_frame, left_import = read_particle_table(left_path)
        verify_inputs()
        right_frame, right_import = read_particle_table(right_path)
        verify_inputs()
        (left_metrics, left_spectra, right_metrics, right_spectra, comparison, comparison_spectra, detector_comparison, paired_landing, source_frame, left_source_arrays, right_source_arrays, left_source, right_source, paired_tof_delta_ns) = compare_peak_frames(
            left_frame, right_frame, nominal_mass_Da, settings,
            left_import=left_import, right_import=right_import, left_label=left_label, right_label=right_label,
            paired_particle_ids_required=paired_particle_ids_required,
            bootstrap_resamples=bootstrap_resamples, bootstrap_seed=bootstrap_seed)
        result = {
            "schema_version": int(contract["schema_version"]),
            "role": "oa_recorded_peak_comparison",
            "status": "PASS",
            "nominal_mass_Da": nominal_mass_Da,
            "left": {
                "label": left_label,
                "path": str(left_path.resolve()),
                "sha256": file_sha256(left_path),
                "import": left_import,
                "metrics": left_metrics,
            },
            "right": {
                "label": right_label,
                "path": str(right_path.resolve()),
                "sha256": file_sha256(right_path),
                "import": right_import,
                "metrics": right_metrics,
            },
            "comparison": comparison,
            "settings": settings.to_dict(),
            "runtime": runtime_provenance(contract_path),
        }
        verify_inputs()
        output_dir.mkdir(parents=True, exist_ok=True)
        result["source_mapping_product"] = None
        if source_frame is not None and left_source_arrays is not None and right_source_arrays is not None:
            paired_observations = pd.DataFrame(
                {
                    "particle_id": left_frame["particle_id"].to_numpy(),
                    "initial_x_mm": source_frame["initial_x_mm"].to_numpy(),
                    "initial_y_mm": source_frame["initial_y_mm"].to_numpy(),
                    "initial_z_mm": source_frame["initial_z_mm"].to_numpy(),
                    "initial_energy_eV": source_frame["initial_energy_eV"].to_numpy(),
                    f"{left_label}_tof_us": left_frame["tof_us"].to_numpy(),
                    f"{right_label}_tof_us": right_frame["tof_us"].to_numpy(),
                    f"{right_label}_minus_{left_label}_tof_ns": paired_tof_delta_ns,
                }
            )
            result["source_mapping_product"] = write_paired_source_mapping(
                output_dir, paired_observations, left_label=left_label, right_label=right_label,
                provenance={"sample_relationship": comparison["sample_relationship"],
                            "left": result["left"], "right": result["right"],
                            "nominal_mass_Da": nominal_mass_Da,
                            "source_label": right_label if source_frame is right_frame else left_label})
        spectra_frame = pd.DataFrame(
            {
                "standardized_grid": comparison_spectra["standardized_grid"],
                f"{left_label}_density": comparison_spectra["left_density"],
                f"{right_label}_density": comparison_spectra["right_density"],
                f"{left_label}_intensity_normalized": comparison_spectra["left_density_normalized"],
                f"{right_label}_intensity_normalized": comparison_spectra["right_density_normalized"],
            }
        )
        result["comparison_spectra_product"] = write_comparison_table(output_dir, "spectra", spectra_frame, left_label=left_label, right_label=right_label)
        result["detector_landing_product"] = None
        result["source_mapping_fits_product"] = None
        _plot_comparison(
            left_metrics,
            left_spectra,
            right_metrics,
            right_spectra,
            comparison,
            comparison_spectra,
            left_label,
            right_label,
            output_dir / "peak_shape_comparison.png",
        )
        if detector_comparison is not None:
            if paired_landing:
                detector_particles = pd.DataFrame(
                    {
                        "particle_id": left_frame["particle_id"].to_numpy(),
                        f"{left_label}_detector_x_mm": left_frame[
                            "detector_x_mm"
                        ].to_numpy(),
                        f"{left_label}_detector_y_mm": left_frame[
                            "detector_y_mm"
                        ].to_numpy(),
                        f"{right_label}_detector_x_mm": right_frame[
                            "detector_x_mm"
                        ].to_numpy(),
                        f"{right_label}_detector_y_mm": right_frame[
                            "detector_y_mm"
                        ].to_numpy(),
                    }
                )
                detector_particles["paired_landing_distance_mm"] = np.hypot(
                    right_frame["detector_x_mm"].to_numpy()
                    - left_frame["detector_x_mm"].to_numpy(),
                    right_frame["detector_y_mm"].to_numpy()
                    - left_frame["detector_y_mm"].to_numpy(),
                )
            else:
                detector_particles = pd.concat(
                    (
                        left_frame[["particle_id", "detector_x_mm", "detector_y_mm"]]
                        .assign(solver=left_label),
                        right_frame[["particle_id", "detector_x_mm", "detector_y_mm"]]
                        .assign(solver=right_label),
                    ),
                    ignore_index=True,
                )
            result["detector_landing_product"] = write_comparison_table(output_dir, "landing", detector_particles, left_label=left_label, right_label=right_label, paired=paired_landing)
            _plot_detector_comparison(
                left_frame,
                right_frame,
                left_metrics["detector"],
                right_metrics["detector"],
                left_label,
                right_label,
                paired_landing,
                output_dir / "detector_landing_comparison.png",
            )
        if (
            source_frame is not None
            and left_source_arrays is not None
            and right_source_arrays is not None
        ):
            fits_frame = pd.DataFrame(
                {
                    "initial_z_mm": left_source_arrays["z_plot_mm"],
                    f"{left_label}_quadratic_fit_tof_us": left_source_arrays[
                        "z_quadratic_fit_tof_us"
                    ],
                    f"{right_label}_quadratic_fit_tof_us": right_source_arrays[
                        "z_quadratic_fit_tof_us"
                    ],
                    f"{right_label}_minus_{left_label}_fit_tof_ns": 1.0e3
                    * (
                        right_source_arrays["z_quadratic_fit_tof_us"]
                        - left_source_arrays["z_quadratic_fit_tof_us"]
                    ),
                }
            )
            result["source_mapping_fits_product"] = write_comparison_table(output_dir, "fits", fits_frame, left_label=left_label, right_label=right_label)
            _plot_source_mapping_comparison(
                left_frame,
                right_frame,
                source_frame,
                left_source_arrays,
                right_source_arrays,
                left_source,
                right_source,
                left_label,
                right_label,
                output_dir / "source_mapping_comparison.png",
            )
        write_json(output_dir / "comparison_metrics.json", result)
        return result


def calculate_peak_comparison(request, *, artifact_store, budget_bytes):
    """Publish a recorded-input comparison under the caller's single Store."""
    from msplatform.execution.owner import store_growth_accountant
    from msplatform.inputs.oa_peak_comparison import OaPeakComparisonRequest

    if not isinstance(request, OaPeakComparisonRequest):
        raise TypeError("expected OaPeakComparisonRequest")
    if type(budget_bytes) is not int or budget_bytes <= 0:
        raise ValueError("budget_bytes must be a positive integer")
    contract = request.contract if request.contract is not None else DEFAULT_CONTRACT
    from msplatform.analysis import single_reflection_peak_analysis, single_reflection_plotting, peak_metrics
    from msplatform.results import oa_peak_comparison_tables, peak_spectrum, paired_source_mapping
    code_modules = (sys.modules[__name__], single_reflection_peak_analysis, single_reflection_plotting,
                    peak_metrics, particle_table, oa_peak_comparison_tables, peak_spectrum, paired_source_mapping)
    code_paths = tuple(Path(module.__file__).resolve(strict=True) for module in code_modules)
    with _held_peak_inputs((request.left, request.right, contract, *code_paths), output_dir=Path('.'), output_names=()) as verify:
        run_id, work = artifact_store.begin_run()
        with artifact_store.run_writer(run_id):
            try:
                with artifact_store.reserve(budget_bytes) as reservation:
                    artifact_store.mark_running(run_id)
                    account = store_growth_accountant(artifact_store, reservation, budget_bytes, work)
                    sources = verify.records
                    write_json(work / "request.json", {
                        "schema_version": 1, "role": "oa_recorded_peak_comparison_request",
                        "left": sources[0], "right": sources[1], "analysis_contract": sources[2],
                        "nominal_mass_Da": request.nominal_mass_da,
                        "left_label": request.left_label, "right_label": request.right_label,
                        "paired_particle_ids_required": request.paired_particle_ids_required,
                        "bootstrap_resamples": request.bootstrap_resamples,
                        "bootstrap_seed": request.bootstrap_seed,
                        "code": sources[3:],
                    })
                    verify()
                    account(work)
                    result = _write_peak_comparison(request.left, request.right, work, request.nominal_mass_da,
                        request.left_label, request.right_label, request.paired_particle_ids_required,
                        request.bootstrap_resamples, request.bootstrap_seed, contract)
                    verify()
                    account(work)
                    _, published = artifact_store.publish_run(work, run_id=run_id)
                return {"status": result["status"], "store_run_id": run_id, "store_run_path": str(published)}
            except BaseException as failure:
                status = artifact_store.run_status(run_id)["execution_status"]
                if status == "running":
                    artifact_store.finish_run(run_id, "failed", reason=str(failure))
                elif status == "queued":
                    artifact_store.set_queued_reason(run_id, str(failure))
                failure.add_note("Store run_id: " + run_id)
                raise
