"""Admit recorded MR evidence and freeze read-only field audit requests."""
from __future__ import annotations

import csv
import json
import math
import re
from pathlib import Path
from typing import Any

from msplatform.analysis import mr_field_audit as _science
from msplatform.adapters.simion import field_audit_queries as _queries
from msplatform.analysis.mr_field_audit import audit_field_coverage, interface_audit_points
from msplatform.adapters.simion.field_audit_queries import write_interface_field_query
from msplatform.contracts.rigid_transform import RigidTransform
from msplatform.io.manifest_records import freeze_file
from msplatform.io.manifest_records import record_path
from msplatform.execution.retention import verify_record, file_record
from msplatform.results.mr_reference import verified_reference


def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _write(path: Path, value: dict[str, Any]) -> None:
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8", newline="\n")


def _freeze_implementations(directory: Path) -> dict:
    """Bind exactly the three Python owners used by this prepared query."""
    return dict(application=freeze_file(Path(__file__), directory / "joint_flight_preparation.py"),
                native_queries=freeze_file(Path(_queries.__file__), directory / "field_audit_queries.py"),
                analysis=freeze_file(Path(_science.__file__), directory / "field_audit_analysis.py"))


def prepare_interface_field_audit(*, source_run: Path, handoff: dict, source_directory: Path,
                                binding: dict, native: dict, runtime: Path, output: Path) -> dict:
    """Freeze source field authors and compile same-point, actual-clock queries."""
    model = _read(source_run / "inputs/resolved_model.json")
    local_to_mr = RigidTransform.from_contract(model["coordinate_transform"]).then(
        RigidTransform.from_contract(handoff["rigid_transform"]))
    canonical = source_directory / "component_particle_state.csv"
    with canonical.open(encoding="utf-8-sig", newline="") as handle:
        states = list(csv.DictReader(handle))
    mass, charge, points = interface_audit_points(states, local_to_mr)
    coverage = audit_field_coverage(points, binding["refinement_windows"])
    level = native["refinement_windows"][coverage["first_match_rank_zero_based"]]
    manifest = _read(source_run / "run_manifest.json")
    records = {}
    for record in [*manifest.get("inputs", {}).values(), *manifest["outputs"]]:
        if not record.get("exists"):
            continue
        path = record_path(record, base_dir=source_run)
        if path in records and (records[path]["bytes"] != record["bytes"]
                or str(records[path]["sha256"]).upper() != str(record["sha256"]).upper()):
            raise ValueError("conflicting source interface manifest identity: " + str(path))
        records[path] = {**record, "path": str(path)}
    field_directory = (source_run / "simion").resolve()
    basis_records = records
    field_authority = {}
    declaration = model.get("native_field")
    if declaration is not None:
        if declaration.get("source_manifest") is None:
            if Path(declaration["directory"]).resolve() != field_directory:
                raise ValueError("fresh native field directory differs from source run")
        else:
            consumption_path = (source_run / "inputs/native_field_consumption.json").resolve()
            if consumption_path not in records:
                raise ValueError("native field consumption is not manifest-bound: " + str(consumption_path))
            consumption_record = records[consumption_path]
            verify_record("native field consumption", consumption_record)
            consumption = _read(consumption_path)
            if ({key: value for key, value in consumption.items() if key != "verification"} != declaration
                    or declaration.get("consumer_projection_id") != "ion_processor_native_field_v1"
                    or "RUN_MANIFEST_VERIFY=PASS" not in consumption.get("verification", "")
                    or "PROJECTION=ion_processor_native_field_v1" not in consumption.get("verification", "")):
                raise ValueError("native field consumption differs from resolved declaration or verified projection")
            field_manifest_path = Path(declaration["source_manifest"]).resolve()
            if field_manifest_path not in records:
                raise ValueError("native field source manifest is not bound by source run: " + str(field_manifest_path))
            field_manifest_record = records[field_manifest_path]
            if str(field_manifest_record["sha256"]).upper() != str(declaration["source_manifest_sha256"]).upper():
                raise ValueError("native field source manifest identity differs from consumption")
            verify_record("native field source manifest", field_manifest_record)
            field_manifest = _read(field_manifest_path)
            if (field_manifest.get("project") != "ion_processor"
                    or field_manifest.get("status") not in {"success", "failed"}):
                raise ValueError("native field source must be an explicit terminal IP run")
            field_directory = Path(declaration["directory"]).resolve()
            if field_directory != field_manifest_path.parent / "simion":
                raise ValueError("native field directory differs from declared producer")
            basis_records = {}
            for record in field_manifest["outputs"]:
                path = record_path(record, base_dir=field_manifest_path.parent)
                if path in basis_records:
                    raise ValueError("native field producer repeats published PA identity: " + str(path))
                basis_records[path] = {**record, "path": str(path)}
            field_authority = dict(consumption=consumption_record, producer_manifest=field_manifest_record)
    audit = output / "interface_audit"
    audit.mkdir()
    frozen = {}
    for name in ("frozen_config.lua", "native_drive.lua", "simion_rf_drive.lua", "voltage_waveforms.lua"):
        original = source_run / "simion" / name
        if original.resolve() not in records:
            raise ValueError("source interface field control is not manifest-bound: " + name)
        verify_record("source interface field control", records[original.resolve()], base_dir=source_run)
        frozen[name] = freeze_file(original, audit / name)
    basis = []
    for index in range(16):
        path = field_directory / f"processor.pa{index}"
        if path not in basis_records or not basis_records[path].get("exists"):
            raise ValueError("source PA basis is not manifest-bound: " + str(path))
        record = basis_records[path]
        if declaration is not None and declaration.get("source_manifest") is not None:
            if (path not in records or records[path].get("bytes") != record.get("bytes")
                    or str(records[path].get("sha256")).upper() != str(record.get("sha256")).upper()):
                raise ValueError("consumed PA basis differs from declared producer: " + str(path))
        if not path.is_file() or path.stat().st_size != record["bytes"]:
            raise ValueError("source PA basis is missing or changed in size")
        basis.append(record)
    request = dict(schema_version=2, role="mrtof_interface_field_audit_request", points=points,
                   mass_amu=mass, charge_state=charge, local_to_mr=local_to_mr.to_contract(), coverage=coverage,
                   centroid_definition="mean_crossing_position_velocity_and_absolute_time__not_a_simultaneous_bunch",
                   joint_level=level, inputs=dict(source_manifest=freeze_file(source_run / "run_manifest.json", audit / "source_manifest.json"),
                       source_states=file_record(canonical), source_resolved_model=file_record(source_run / "inputs/resolved_model.json"),
                       source_controls=frozen, source_basis=basis, source_field_authority=field_authority,
                       joint_binding=file_record(output / "static_field_binding.json"),
                       joint_scalar_adapter=file_record(runtime / "mrtof_candidate.scalar_field_adapter.lua")),
                   source_basis_identity_check="sealed_manifest_identity_and_current_size__read_only_handles_during_query")
    request["implementations"] = _freeze_implementations(audit)
    _write(audit / "request.json", request)
    execution = dict(points=points, config=frozen["frozen_config.lua"]["path"], drive=frozen["native_drive.lua"]["path"],
                     kernel=frozen["simion_rf_drive.lua"]["path"], waveforms=frozen["voltage_waveforms.lua"]["path"], source_pa0=basis[0]["path"], joint_level=level,
                     adapter=str(runtime / "mrtof_candidate.scalar_field_adapter.lua"), output=str(audit / "raw_field_samples.csv"))
    write_interface_field_query(audit, execution)
    return dict(request=file_record(audit / "request.json"), program=str(audit / "query.lua"),
                lua_request=str(audit / "request.lua"), raw_output=execution["output"],
                guard_paths=[record["path"] for record in basis], report=str(audit / "interface_energy_field_audit.json"))



def freeze_field_reference(reference_run: Path, inputs: Path, *, compiler_contract: dict[str, Any]) -> dict[str, Any]:
    """Bind only original field geometry/voltage/grid authors; never open old PA."""
    from msplatform.components.multi_reflection_tof.physical_model import resolve_trajectory_profile
    from msplatform.contracts.drift_phase_contract import resolve_drift_phase_contract
    from msplatform.components.multi_reflection_tof.bunch_timing import _full_path_timeout_us

    materialization_path = verified_reference(reference_run, "results/two_prism_trial_materialization.json")
    materialization_record = freeze_file(materialization_path, inputs / "reference_materialization.json")
    materialization = _read(Path(materialization_record["path"]))
    if materialization["inputs"]["contract_sha256"].upper() != compiler_contract["sha256"].upper():
        raise ValueError("MR materialization does not bind its compiler contract")
    contract = _read(Path(compiler_contract["path"]))
    profile = resolve_trajectory_profile(contract)
    if any(materialization["trajectory_profile"][name] != profile[name]
           for name in ("trajectory_quality", "maximum_step_us")):
        raise ValueError("MR materialization numerics differ from its reference trajectory profile")
    phase = resolve_drift_phase_contract(contract)
    if materialization["target_drift_period_ratio"] != phase.target_period_ratio:
        raise ValueError("MR materialization drift phase differs from its compiler contract")
    timeout = _full_path_timeout_us(contract, contract["particle_source"], phase.target_period_ratio)
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("MR compiler contract must derive a positive finite full path timeout")
    binding_path = verified_reference(reference_run, "simion/static_field_binding.json")
    frozen = {"binding": freeze_file(binding_path, inputs / "reference_field_binding.json"),
              "reference_materialization": materialization_record,
              "numerics": dict(trajectory_quality=profile["trajectory_quality"],
                               maximum_step_us=profile["maximum_step_us"], full_path_timeout_us=timeout)}
    binding = _read(binding_path)
    operating = verified_reference(reference_run, "simion/mrtof_three_component_candidate.operating_point.lua")
    operating_record = freeze_file(operating, inputs / "reference_operating_point.lua")
    # This sealed generated sidecar has one explicit 20-slot static voltage
    # vector. Read that named vector, not a stale parent response's base values.
    matches = re.findall(r"\banalyzer_voltages_v\s*=\s*\{([^{}]+)\}", operating.read_text(encoding="utf-8-sig"))
    if len(matches) != 1:
        raise ValueError("reference sidecar must publish one explicit analyzer voltage vector")
    values = [float(token.strip()) for token in matches[0].split(",")]
    if len(values) != 20 or not all(math.isfinite(v) for v in values):
        raise ValueError("reference analyzer voltage projection requires 20 finite values")
    frozen["analyzer_electrode_voltages_v"] = values
    frozen["operating_point_authority"] = operating_record
    _write(inputs / "reference_operating_voltage_projection.json", {
        "schema_version": 1, "role": "mrtof_frozen_operating_voltage_projection",
        "source": operating_record, "field": "static_field.analyzer_voltages_v",
        "analyzer_electrode_voltages_v": values,
    })
    for key in ("geometry_authority", "voltage_authority", "numerical_plan"):
        source = Path(binding["parent"][key + "_path"])
        owner = Path(binding["parent"]["manifest"]).parent
        verified_reference(owner, source.relative_to(owner).as_posix())
        frozen[key] = freeze_file(source, inputs / ("field_" + key + ".json"))
    windows = []
    for index, window in enumerate(binding["refinement_windows"]):
        source = Path(window["numerical_plan_path"])
        owner = Path(window["manifest"]).parent
        verified_reference(owner, source.relative_to(owner).as_posix())
        record = freeze_file(source, inputs / f"field_window_{index}_plan.json")
        frozen_window = dict(name=window["name"], numerical_plan=record,
                             active_box_mm=window["active_box_mm"], grid=window["grid"])
        numerical = _read(source)
        if "full_solve_plan_path" in numerical:
            full = Path(numerical["full_solve_plan_path"])
            verified_reference(owner, full.relative_to(owner).as_posix())
            frozen_window["full_solve_numerical_plan"] = freeze_file(full, inputs / f"field_window_{index}_full_solve_plan.json")
        windows.append(frozen_window)
    frozen["refinement_windows"] = windows
    return frozen
