"""Admit frozen MR bunch sources and prepare their exact native interval views."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.contracts.source_phase_space import finite_source_value, source_vector3, normalize_source_direction
from msplatform.io.file_identity import file_sha256
from msplatform.results.mr_bunch_source import (
    bunch_source_state_schema, read_bunch_source_receipt, read_bunch_source_payload_rows, read_source_object,
    read_frozen_source_interval, frozen_source_interval_identity, source_cohort_identity,
)
from msplatform.components.multi_reflection_tof.bunch_source import (
    validate_bunch_receipt_identity, validate_bunch_source_rows,
    deterministic_ideal_bunch_states, bunch_identity,
    _SAMPLING_METHOD, _SLOW_ENERGY_SAMPLING_METHOD, _SLOW_ENERGY_PAIRS_SAMPLING_METHOD,
    _ABERRATION_SENTINEL_SAMPLING_METHOD, _EXTENDED_ABERRATION_SENTINEL_SAMPLING_METHOD,
    _FORMAL_VOLUME_SAMPLING_METHOD, _GAUSSIAN_VOLUME_SAMPLING_METHOD,
    _CONTROLLED_DIAGNOSTIC_COHORT_ROLE, _FORMAL_VOLUME_COHORT_ROLE,
)
from msplatform.components.multi_reflection_tof.bunch_timing import (
    derive_bunch_pulse_schedule, solver_problem_identity_from_trial_receipt,
)
from msplatform.adapters.simion.particle_source_wire import render_bunch_fly2, validate_bunch_fly2
from msplatform.adapters.simion.mr_observations import read_scientific_events
from msplatform.components.multi_reflection_tof.physical_model import derive_two_zone_placement
from msplatform.inputs.mr_physical_model import read_current_physical_model


def _source_action(session, *, definition: Path, geometry: Path, provider_receipt: Path, limits) -> dict:
    """Freeze the original three small authorities, then run one installed worker."""
    from msplatform.execution import powershell_action as transport
    from msplatform.io.manifest_records import freeze_file
    from msplatform.execution.processes import ProcessExecutionError
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.io.manifest_records import file_record

    summary_path = session.artifact_run_dir / 'summary.json'
    stage = 'freeze_inputs'
    try:
        frozen = {}
        for name, source, filename in (
            ('bunch_source_definition', definition, 'bunch_source_definition.json'),
            ('geometry_contract', geometry, 'geometry_contract.json'),
            ('accelerator_provider_receipt', provider_receipt, 'accelerator_provider_receipt.json'),
        ):
            destination = session.declare_file(session.input_dir / filename, 'required_evidence')
            record = freeze_file(source, destination, retention_role='required_evidence')
            session.add_input(name, record)
            frozen[name] = destination
        config = json.loads(session.run_config.read_text(encoding='utf-8-sig'))
        config['parameters'] = dict(lifecycle_stage='deterministic_bunch_source_materialization',
            solver_execution='none', source_authority='complete_frozen_definition_checked_against_resolved_accelerator_release')
        write_json_atomic(session.run_config, config)
        stage = 'materialize_source'
        table = session.declare_file(session.result_dir / 'bunch_source_states.parquet', 'required_evidence')
        fly2 = session.declare_file(session.result_dir / 'bunch_source.fly2', 'required_evidence')
        receipt = session.declare_file(session.result_dir / 'bunch_source_receipt.json', 'required_evidence')
        session.run_process('source_action', executable=session.context.python_executable,
            arguments=['-I', '-B', '-m', 'msplatform.applications.mr_bunch_source', 'materialize-source',
                '--definition', str(frozen['bunch_source_definition']),
                '--geometry-contract', str(frozen['geometry_contract']),
                '--accelerator-provider-receipt', str(frozen['accelerator_provider_receipt']),
                '--state-table', str(table), '--fly2', str(fly2), '--receipt', str(receipt)],
            role='GATE', stage='mr_native_condition', limits=limits,
            immutable_input_records=[file_record(path, 'required_evidence') for path in
                (*frozen.values(), Path(__file__))])
        read_bunch_source_receipt(receipt)
        summary = dict(schema_version=2, role='mrtof_deterministic_bunch_source_run_summary', status='success',
            qualification='deterministic_source_materialized', source_receipt='results/' + receipt.name)
        write_json_atomic(summary_path, summary)
        result = transport.result(session, summary, 'success')
        result['required_output_paths'] += [table, fly2, receipt]
        return result
    except BaseException as failure:
        summary = dict(schema_version=2, role='mrtof_deterministic_bunch_source_run_summary',
            status='failed', failure_stage=stage, reason=('Bunch source materialization failed.'
                if isinstance(failure, ProcessExecutionError) else str(failure)))
        write_json_atomic(summary_path, summary)
        if isinstance(failure, ProcessExecutionError):
            return transport.result(session, summary, 'failed')
        failure.failure_output_paths = transport.declare_files(session)
        raise


def execute_source(context, *, artifact_store, run_id: str, arguments: Mapping[str, Any],
                   policy, retention, limits, committed_new_bytes: int) -> dict:
    """Publish the current deterministic source in its existing parent Store."""
    from contextlib import ExitStack
    from functools import partial
    from msplatform.execution import powershell_action as transport
    from msplatform.execution.completion import no_particle_batch_completion_api
    from msplatform.execution.owner import current_managed_native_store, run_managed_stage
    from msplatform.io.file_identity import guarded_file_identity
    from msplatform.io.manifest_records import file_record

    scope = current_managed_native_store()
    if scope is None or scope['store'] is not artifact_store:
        raise ValueError('MR scientific children require the active condition Store scope')
    if set(arguments) != {'SourceDefinitionPath', 'GeometryContractPath', 'AcceleratorProviderReceiptPath',
                          'RunId', 'PythonExe', 'WorkspaceRoot', 'ArtifactRoot'}:
        raise ValueError('MR source publication requires its exact source arguments')
    if arguments['RunId'] != run_id or Path(arguments['PythonExe']).resolve() != context.python_executable.resolve():
        raise ValueError('MR source publication differs from its Store/tool identity')
    sources = [Path(arguments[name]).resolve(strict=True) for name in
        ('SourceDefinitionPath', 'GeometryContractPath', 'AcceleratorProviderReceiptPath')]
    records = [file_record(path, 'required_evidence') for path in sources]
    with ExitStack() as guards:
        for path, record in zip(sources, records, strict=True):
            guards.enter_context(guarded_file_identity(path, expected_bytes=record['bytes'], expected_sha256=record['sha256']))
        return run_managed_stage(context,
            descriptor=dict(project='multi_reflection_tof', mode='deterministic_bunch_source_materialization', software=['Python 3.11']),
            run_id=run_id, payload=dict(store_managed=True, scientific_child='deterministic_bunch_source_materialization'),
            committed_new_bytes=committed_new_bytes,
            commitment_inputs=[policy, *records, file_record(Path(transport.__file__), 'required_evidence')], retention=retention,
            expected_operation_ids=['source_action'], operation_dependencies={},
            action=partial(_source_action, definition=sources[0], geometry=sources[1], provider_receipt=sources[2], limits=limits),
            action_record=file_record(Path(__file__), 'required_evidence'), protected_paths=sources,
            use_short_execution_path=True, completion_api=no_particle_batch_completion_api, artifact_store=artifact_store)


def _verify_bunch_source_payload(receipt: Any) -> list[dict[str, Any]]:
    """One typed state/Fly2 admission used by every deterministic source reader."""
    validate_bunch_receipt_identity(receipt)
    rows = read_bunch_source_payload_rows(receipt)
    validate_bunch_source_rows(receipt, rows)
    fly2_text = Path(receipt["fly2"]["path"]).read_text(encoding="utf-8")
    validate_bunch_fly2(fly2_text, int(receipt["particle_count"]))
    return rows


def load_verified_bunch_source_receipt(receipt_path: Path) -> dict[str, Any]:
    """Admit original source records, physical rows and their native encoding."""
    receipt = read_bunch_source_receipt(receipt_path)
    _verify_bunch_source_payload(receipt)
    return receipt


def read_published_workpoint_bunch_center(run: Path, receipt_path: Path) -> dict[str, Any]:
    """Read the exact immutable center from a published current MR bunch source."""
    result, rows = _read_published_bunch_source(run, receipt_path)
    return {**result, "center": rows[0]}


def _read_published_bunch_source(run: Path, receipt_path: Path):
    from contextlib import ExitStack
    from msplatform.io.file_identity import guarded_file_identity
    from msplatform.io.manifest_records import record_path, verified_successful_run_reference
    from msplatform.io.strict_json import load_json_object

    run = run.resolve(strict=True)
    receipt_path = receipt_path.resolve(strict=True)
    manifest_path = run / "run_manifest.json"
    with ExitStack() as held:
        held.enter_context(guarded_file_identity(manifest_path))
        manifest = load_json_object(manifest_path)
        published = verified_successful_run_reference(
            run, "results/bunch_source_receipt.json", project="multi_reflection_tof",
            mode="deterministic_bunch_source_materialization", manifest=manifest,
        )
        if receipt_path != published:
            raise ValueError("the diagnostic bunch receipt is not the selected published member")

        def published_output(path, identity=None):
            matches = [record for record in manifest["outputs"]
                       if record_path(record, base_dir=run).resolve() == path
                       and (identity is None or (record["bytes"] == identity["bytes"]
                            and record["sha256"].lower() == identity["sha256"].lower()))]
            if len(matches) != 1:
                return None
            return matches[0]

        match = published_output(receipt_path)
        if match is None:
            raise ValueError("the diagnostic bunch receipt is not a unique published member")
        held.enter_context(guarded_file_identity(
            receipt_path, expected_bytes=match["bytes"], expected_sha256=match["sha256"]))
        receipt = read_bunch_source_receipt(receipt_path)
        for key in ("state_table", "fly2", "definition", "geometry_contract", "accelerator_provider_receipt"):
            record = receipt[key]
            path = record_path(record).resolve(strict=True)
            if key in ("state_table", "fly2") and published_output(path, record) is None:
                raise ValueError(f"diagnostic bunch {key} is not a unique published member")
            held.enter_context(guarded_file_identity(
                path, expected_bytes=record["bytes"], expected_sha256=record["sha256"]))
        rows = _verify_bunch_source_payload(receipt)
        # Admission proves existing ordered IDs 1..N and their exact clock.
        return {"receipt": receipt, "definition": load_json_object(Path(receipt["definition"]["path"]))}, rows


def admit_controlled_detector_births(store, manifest_record: Mapping, birth_record: Mapping, *,
                                     expected_half_span_mm: float, expected_clock) -> tuple[int, int, int]:
    """Admit the sealed z-only detector triplet against the original canonical release."""
    import math

    from msplatform.contracts.clock import require_same_clock
    from msplatform.contracts.particle_physics import speed_m_s_from_kinetic_energy_ev
    from msplatform.execution.native_source_guard import guard_ready_store_evidence
    from msplatform.io.manifest_records import guarded_input_records, record_path
    from msplatform.io.strict_json import load_json_object
    from msplatform.particle_release.birth_admission import validate_birth_source

    half_span = finite_source_value(expected_half_span_mm, "authored detector focus half-span")
    if half_span <= 0:
        raise ModelContractError("authored detector focus half-span must be positive")
    run = record_path(manifest_record).resolve(strict=True).parent
    with guard_ready_store_evidence(store, manifest_record), guarded_input_records([birth_record]):
        source, bunch = _read_published_bunch_source(run, run / "results/bunch_source_receipt.json")
        receipt = source["receipt"]
        pair = receipt.get("controlled_focus_pair")
        if (receipt.get("sampling_method") not in {
                _ABERRATION_SENTINEL_SAMPLING_METHOD, _EXTENDED_ABERRATION_SENTINEL_SAMPLING_METHOD}
                and receipt.get("sampling_method") != _SAMPLING_METHOD):
            raise ModelContractError("sealed bunch is not an authored controlled focus cohort")
        if not pair or not math.isclose(pair["coordinate_span_mm"], 2 * half_span, rel_tol=0., abs_tol=1e-12):
            raise ModelContractError("sealed bunch lacks the authored detector focus span")
        neg, center, pos = pair["negative_particle_id"], 1, pair["positive_particle_id"]
        births, _, clock = validate_birth_source(load_json_object(record_path(birth_record)))
        require_same_clock(expected_clock, clock)
        if [row["particle_id"] for row in births] != receipt["expected_particle_ids"]:
            raise ModelContractError("sealed bunch and canonical births differ in cohort or order")
        for original, projected in zip(births, bunch, strict=True):
            kinetic_speed = speed_m_s_from_kinetic_energy_ev(projected["mass_th"], projected["kinetic_energy_ev"])
            if (original["frame_id"] != receipt["frame_id"] or original["parent_particle_id"] is not None
                    or original["mass_amu"] != projected["mass_th"] or original["charge_state"] != projected["charge_e"]
                    or original["instrument_time_us"] != projected["tob_us"]
                    or any(not math.isclose(original[f"position_{axis}_mm"], projected[f"{axis}_mm"], rel_tol=0., abs_tol=1e-12)
                           or not math.isclose(original[f"velocity_{axis}_m_s"], projected[f"direction_{axis}"] * kinetic_speed,
                                               rel_tol=1e-12, abs_tol=1e-9)
                           for axis in "xyz")):
                raise ModelContractError("sealed bunch does not match the canonical original birth state")
        return neg, center, pos


def resolve_bunch_source_interval(*, receipt_path: Path, particle_id_min: int, particle_id_max: int) -> dict[str, Any]:
    """Prepare one exact frozen interval without changing original birth states."""
    receipt = load_verified_bunch_source_receipt(receipt_path)
    particle_ids, states = read_frozen_source_interval(
        receipt=receipt, particle_id_min=particle_id_min, particle_id_max=particle_id_max,
    )
    fly2 = render_bunch_fly2(states)
    selected_fly2_sha256 = hashlib.sha256(fly2.encode("utf-8")).hexdigest()
    cohort_identity = frozen_source_interval_identity(
        receipt=receipt, receipt_path=receipt_path, particle_ids=particle_ids,
        states=states, selected_fly2_sha256=selected_fly2_sha256,
    )
    return {
        "particle_ids": particle_ids, "states": states, "fly2": fly2,
        "fly2_sha256": selected_fly2_sha256, "source_cohort": cohort_identity,
    }


def freeze_bunch_pulse_schedule_from_files(
    *,
    source_receipt_path: Path,
    pilot_log_path: Path,
    pilot_trial_receipt_path: Path,
    guard_us: float,
    output_path: Path,
    pulse_off_time_us: float | None = None,
) -> dict[str, Any]:
    """Freeze a detector-blind schedule from one complete frozen pilot cohort."""
    source = load_verified_bunch_source_receipt(source_receipt_path)
    trial = read_source_object(pilot_trial_receipt_path, "pilot trial receipt")
    selection = trial.get("source_selection")
    if isinstance(selection, dict):
        # The runner records every explicit interval, including the complete
        # 1..N interval.  Reconstruct that exact view instead of inferring the
        # parent cohort merely because its particle count happens to match.
        # This preserves strict source identity while allowing a complete
        # interval to use its independently rendered Fly2 representation.
        try:
            interval = resolve_bunch_source_interval(
                receipt_path=source_receipt_path,
                particle_id_min=int(selection["particle_id_min"]),
                particle_id_max=int(selection["particle_id_max"]),
            )
        except (KeyError, TypeError, ValueError) as error:
            raise ModelContractError("pilot source interval identity is invalid") from error
        expected_cohort = interval["source_cohort"]
        expected_fly2_sha256 = interval["fly2_sha256"]
        expected_particle_ids = interval["particle_ids"]
    else:
        if trial.get("source_particle_count") != source["particle_count"]:
            raise ModelContractError("pilot trial particle count differs from source cohort")
        expected_cohort = source_cohort_identity(source)
        expected_fly2_sha256 = source["fly2"]["sha256"]
        expected_particle_ids = list(source["expected_particle_ids"])
    if trial.get("source_cohort") != expected_cohort:
        raise ModelContractError("pilot trial consumed a different source cohort")
    if str(trial.get("fly2_sha256", "")).lower() != str(expected_fly2_sha256).lower():
        raise ModelContractError("pilot trial Fly2 differs from source cohort")
    pulse = trial.get("accelerator_pulse")
    if (
        not isinstance(pulse, dict)
        or pulse.get("mode") != "static"
        or pulse.get("qualification") != "static_accelerator"
        or pulse.get("fixed_global_time_applied") is not False
    ):
        raise ModelContractError(
            "bunch safe-exit pilot must use the static accelerator state"
        )
    trajectory = trial.get("trajectory_profile")
    if not isinstance(trajectory, dict):
        raise ModelContractError("pilot trial has no trajectory profile")
    maximum_step_us = finite_source_value(
        trajectory.get("maximum_step_us"), "pilot maximum trajectory step"
    )
    events, _, pilot_log_identity = read_scientific_events(
        pilot_log_path, scientific_event_output=trial.get("scientific_event_output"))
    schedule = derive_bunch_pulse_schedule(
        events=events,
        expected_particle_ids=expected_particle_ids,
        guard_us=guard_us,
        pilot_maximum_step_us=maximum_step_us,
        source_cohort_identity=expected_cohort,
        solver_problem_identity=solver_problem_identity_from_trial_receipt(trial),
        pulse_off_time_us=pulse_off_time_us,
        accelerator_instance=int(trial.get("accelerator_instance", 3)),
    )
    schedule["inputs"] = {
        "source_receipt_sha256": file_sha256(source_receipt_path).lower(),
        "pilot_log_sha256": pilot_log_identity.lower(),
        "pilot_trial_receipt_sha256": file_sha256(pilot_trial_receipt_path).lower(),
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(schedule, indent=2, sort_keys=True) + "\n",
        encoding="utf-8", newline="\n",
    )
    return schedule


def materialize_batch_fly2(
    *, receipt_path: Path, particle_id_min: int, particle_id_max: int,
    output_path: Path,
) -> dict[str, Any]:
    selection = resolve_bunch_source_interval(
        receipt_path=receipt_path, particle_id_min=particle_id_min,
        particle_id_max=particle_id_max,
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(selection["fly2"], encoding="utf-8", newline="\n")
    return {
        "particle_id_min": particle_id_min,
        "particle_id_max": particle_id_max,
        "count": len(selection["states"]),
        "simion_particle_id_offset": particle_id_min - 1,
        "fly2_sha256": file_sha256(output_path).lower(),
    }


_SOURCE_DEFINITION_ROLE = "mrtof_ideal_bunch_source_definition"
_CURRENT_SOURCE_DEFINITION_SCHEMA = 4
_COORDINATE_SEMANTICS = {
    "x": "transverse_mirror_focusing",
    "y": "slow_drift_positive_stripe_function_argument",
    "z": "fast_reflection_and_acceleration_axis",
    "workbench_from_project": "identity",
}


def materialize_bunch_source_from_definition(
    *,
    definition_path: Path,
    state_table_path: Path,
    fly2_path: Path,
    receipt_path: Path,
    geometry_contract_path: Path | None = None,
    accelerator_provider_receipt_path: Path | None = None,
) -> dict[str, Any]:
    """Materialize a cohort only from one complete frozen source definition."""
    definition = read_source_object(definition_path, "bunch source definition")
    schema_version = definition.get("schema_version")
    if (
        type(schema_version) is not int
        or schema_version != _CURRENT_SOURCE_DEFINITION_SCHEMA
        or definition.get("role") != _SOURCE_DEFINITION_ROLE
        or (definition.get("status") != "frozen")
    ):
        raise ModelContractError("bunch source definition identity is invalid")
    retired = {"center_workbench_mm", "center_offset_workbench_mm", "center_authority"} & set(definition)
    if retired:
        raise ModelContractError("retired bunch source placement fields: " + ", ".join(sorted(retired)))
    allowed = {
        "acceleration_axis",
        "acceleration_axis_full_width_mm",
        "angular_full_width_deg",
        "aperture_plane_axes",
        "center_offset_authority",
        "center_rule",
        "charge_e",
        "cohort_role",
        "common_time_of_birth_us",
        "controlled_envelope_half_span_fraction",
        "controlled_focus_half_span_fraction_of_radius",
        "controlled_focus_half_span_mm",
        "controlled_slow_energy_half_span_ev_per_charge",
        "controlled_slow_energy_half_spans_ev_per_charge",
        "coordinate_semantics",
        "field_cache_dependency",
        "frame_id",
        "kinetic_energy_center_ev",
        "kinetic_energy_distribution",
        "kinetic_energy_full_width_ev",
        "kinetic_energy_sigma_ev",
        "mass_th",
        "mother_particle_count",
        "nominal_direction_workbench",
        "particle_count",
        "position_radius_mm",
        "qualification",
        "role",
        "schema_version",
        "source_profile_id",
        "source_y_offset_mm",
        "status",
    }
    unknown = set(definition) - allowed
    if unknown:
        raise ModelContractError("unknown bunch source definition fields: " + ", ".join(sorted(unknown)))
    required = (
        "source_profile_id",
        "frame_id",
        "particle_count",
        "mother_particle_count",
        "aperture_plane_axes",
        "acceleration_axis",
        "position_radius_mm",
        "acceleration_axis_full_width_mm",
        "kinetic_energy_center_ev",
        "kinetic_energy_full_width_ev",
        "nominal_direction_workbench",
        "angular_full_width_deg",
        "mass_th",
        "charge_e",
        "common_time_of_birth_us",
    )
    required = (*required, "center_rule", "source_y_offset_mm", "field_cache_dependency", "cohort_role")
    missing = [name for name in required if name not in definition]
    if missing:
        raise ModelContractError("bunch source definition is incomplete: " + ", ".join(missing))
    geometry_binding: dict[str, Any] | None = None
    resolved_center = None
    if geometry_contract_path is None:
        raise ModelContractError("schema-4 bunch source definition requires its geometry contract")
    geometry_contract = read_current_physical_model(geometry_contract_path).document
    frame = geometry_contract["coordinate_system"]
    transform = frame.get("simion_workbench_from_project")
    if (
        definition.get("frame_id") != frame.get("frame_id")
        or definition.get("coordinate_semantics") != _COORDINATE_SEMANTICS
        or (not isinstance(transform, dict))
        or (transform.get("rotation") != [[1, 0, 0], [0, 1, 0], [0, 0, 1]])
        or (transform.get("translation_mm") != [0, 0, 0])
    ):
        raise ModelContractError("bunch source coordinates must use the identity project/workbench x-y-z frame")
    placement = derive_two_zone_placement(geometry_contract)
    release = finite_source_value(
        geometry_contract["accelerator"].get("release_position_in_gap_1_mm"), "accelerator release position"
    )
    geometry_sha = file_sha256(geometry_contract_path).lower()
    if (
        definition.get("center_rule") != "resolved_provider_accelerator_release_position"
        or definition.get("field_cache_dependency") != "none"
    ):
        raise ModelContractError(
            "schema-4 source placement must use the provider release position and remain field-cache independent"
        )
    if accelerator_provider_receipt_path is None:
        raise ModelContractError("schema-4 bunch source definition requires its accelerator provider receipt")
    provider = read_source_object(accelerator_provider_receipt_path, "accelerator provider receipt")
    projection = provider.get("mrtof_projection")
    provider_geometry = projection.get("geometry") if isinstance(projection, dict) else None
    if (
        provider.get("role") != "orthogonal_accelerator_mrtof_runtime_receipt"
        or provider.get("status") != "published_standalone_response_bank"
        or (not isinstance(provider_geometry, dict))
        or (provider_geometry.get("acceleration_direction") != "-z")
    ):
        raise ModelContractError("accelerator provider receipt lacks a published MR geometry projection")
    source_y_offset = finite_source_value(definition["source_y_offset_mm"], "source y offset")
    release = finite_source_value(
        provider_geometry.get("release_position_in_gap_1_mm"), "provider accelerator release position"
    )
    repeller_to_exit = finite_source_value(
        provider_geometry.get("repeller_to_exit_mm"), "provider accelerator repeller-to-exit distance"
    )
    resolved_center = (0.0, placement.focus_y_mm + source_y_offset, repeller_to_exit - release)
    provider_binding = {
        "path": str(accelerator_provider_receipt_path.resolve()),
        "bytes": accelerator_provider_receipt_path.stat().st_size,
        "sha256": file_sha256(accelerator_provider_receipt_path).lower(),
        "derived_release_z_mm": resolved_center[2],
    }
    geometry_binding = {
        "path": str(geometry_contract_path.resolve()),
        "bytes": geometry_contract_path.stat().st_size,
        "sha256": geometry_sha,
        "derived_center_workbench_mm": list(resolved_center),
    }
    assert resolved_center is not None
    cohort_role = definition["cohort_role"]
    if cohort_role not in {_CONTROLLED_DIAGNOSTIC_COHORT_ROLE, _FORMAL_VOLUME_COHORT_ROLE}:
        raise ModelContractError("source cohort role is invalid")
    controlled_focus_half_span_mm = definition.get("controlled_focus_half_span_mm")
    controlled_focus_fraction = definition.get("controlled_focus_half_span_fraction_of_radius")
    if controlled_focus_fraction is not None:
        if controlled_focus_half_span_mm is not None:
            raise ModelContractError("controlled focus span must use one absolute or relative definition")
        controlled_focus_fraction = finite_source_value(
            controlled_focus_fraction, "controlled focus half-span fraction"
        )
        if not 0.0 < controlled_focus_fraction <= 1.0:
            raise ModelContractError("controlled focus half-span fraction must be in (0, 1]")
        controlled_focus_half_span_mm = (
            finite_source_value(definition["position_radius_mm"], "position radius") * controlled_focus_fraction
        )
    controlled_slow_energy_half_span = definition.get("controlled_slow_energy_half_span_ev_per_charge")
    controlled_slow_energy_half_spans = definition.get("controlled_slow_energy_half_spans_ev_per_charge")
    if (
        controlled_slow_energy_half_spans is not None
        and definition.get("controlled_envelope_half_span_fraction") is not None
    ):
        raise ModelContractError("slow-energy span list cannot mix controlled heads")
    if controlled_slow_energy_half_span is not None:
        controlled_slow_energy_half_span = finite_source_value(
            controlled_slow_energy_half_span, "controlled slow-energy half span per charge"
        )
        if controlled_slow_energy_half_span <= 0.0:
            raise ModelContractError("controlled slow-energy half span per charge must be positive")
        if controlled_focus_half_span_mm is not None and definition["particle_count"] < 7:
            raise ModelContractError("combined aberration sentinels require at least seven particles")
    combined_sentinels = controlled_focus_half_span_mm is not None and controlled_slow_energy_half_span is not None
    controlled_envelope_fraction = None
    if combined_sentinels:
        controlled_envelope_fraction = finite_source_value(
            definition.get("controlled_envelope_half_span_fraction", 1.0), "controlled envelope half-span fraction"
        )
        if not 0.0 < controlled_envelope_fraction <= 1.0:
            raise ModelContractError("controlled envelope half-span fraction must be in (0, 1]")
        if definition["particle_count"] < 13:
            raise ModelContractError("extended aberration sentinels require at least thirteen particles")
    states = deterministic_ideal_bunch_states(
        particle_count=definition["particle_count"],
        mother_particle_count=definition["mother_particle_count"],
        center_workbench_mm=resolved_center,
        aperture_plane_axes=tuple(definition["aperture_plane_axes"]),
        acceleration_axis=definition["acceleration_axis"],
        position_radius_mm=definition["position_radius_mm"],
        acceleration_axis_full_width_mm=definition["acceleration_axis_full_width_mm"],
        controlled_focus_half_span_mm=controlled_focus_half_span_mm,
        controlled_slow_energy_half_span_ev_per_charge=controlled_slow_energy_half_span,
        controlled_slow_energy_half_spans_ev_per_charge=controlled_slow_energy_half_spans,
        controlled_envelope_half_span_fraction=controlled_envelope_fraction,
        kinetic_energy_center_ev=definition["kinetic_energy_center_ev"],
        kinetic_energy_full_width_ev=definition["kinetic_energy_full_width_ev"],
        nominal_direction_workbench=definition["nominal_direction_workbench"],
        angular_full_width_deg=definition["angular_full_width_deg"],
        mass_th=definition["mass_th"],
        charge_e=definition["charge_e"],
        common_time_of_birth_us=definition["common_time_of_birth_us"],
        cohort_role=cohort_role,
        kinetic_energy_distribution=definition.get("kinetic_energy_distribution", "uniform"),
        kinetic_energy_sigma_ev=definition.get("kinetic_energy_sigma_ev"),
    )
    nominal_center_state = {
        "tob_us": finite_source_value(definition["common_time_of_birth_us"], "common time of birth"),
        "mass_th": finite_source_value(definition["mass_th"], "particle mass"),
        "charge_e": definition["charge_e"],
        "kinetic_energy_ev": finite_source_value(definition["kinetic_energy_center_ev"], "kinetic-energy centre"),
        "position_workbench_mm": list(resolved_center),
        "direction_workbench": list(
            normalize_source_direction(source_vector3(definition["nominal_direction_workbench"], "nominal direction"))
        ),
    }
    receipt = materialize_bunch_source(
        states=states,
        mother_particle_count=definition["mother_particle_count"],
        source_profile_id=definition["source_profile_id"],
        frame_id=definition["frame_id"],
        state_table_path=state_table_path,
        fly2_path=fly2_path,
        receipt_path=receipt_path,
        controlled_focus_pair=None
        if cohort_role == _FORMAL_VOLUME_COHORT_ROLE
        or controlled_slow_energy_half_spans is not None
        or (controlled_slow_energy_half_span is not None and controlled_focus_half_span_mm is None)
        else {
            "coordinate": "z_mm",
            "negative_particle_id": 2,
            "positive_particle_id": 3,
            "coordinate_span_mm": 2.0
            * (
                finite_source_value(controlled_focus_half_span_mm, "controlled focus half span")
                if controlled_focus_half_span_mm is not None
                else finite_source_value(definition["acceleration_axis_full_width_mm"], "axial full width") / 2.0
                if int(definition["acceleration_axis"]) == 2
                else finite_source_value(definition["position_radius_mm"], "position radius")
            ),
            "fixed_variables": "position_x_y__kinetic_energy__direction__mass__charge__birth_time",
        },
        controlled_slow_energy_pair={
            "coordinate": "release_slow_y_kinetic_energy_ev",
            "negative_particle_id": 4 if combined_sentinels else 2,
            "positive_particle_id": 5 if combined_sentinels else 3,
            "half_span_ev_per_charge": controlled_slow_energy_half_span,
            "coordinate_span_ev": 2.0 * controlled_slow_energy_half_span * abs(int(definition["charge_e"])),
            "fixed_variables": "position__direction__mass__charge__birth_time",
        }
        if controlled_slow_energy_half_span is not None
        else None,
        controlled_slow_energy_pairs=[
            {
                "coordinate": "release_slow_y_kinetic_energy_ev",
                "negative_particle_id": 2 + 2 * index,
                "positive_particle_id": 3 + 2 * index,
                "half_span_ev_per_charge": float(span),
                "coordinate_span_ev": 2 * float(span) * abs(definition["charge_e"]),
                "fixed_variables": "position__direction__mass__charge__birth_time",
            }
            for index, span in enumerate(controlled_slow_energy_half_spans)
        ]
        if controlled_slow_energy_half_spans is not None
        else None,
        controlled_transverse_x_pair={
            "coordinate": "x_mm",
            "negative_particle_id": 6,
            "positive_particle_id": 7,
            "coordinate_span_mm": 2.0 * controlled_focus_half_span_mm,
            "fixed_variables": "position_y_z__kinetic_energy__direction__mass__charge__birth_time",
        }
        if combined_sentinels
        else None,
        controlled_position_pairs=[
            {
                "name": "local_z",
                "coordinate": "z_mm",
                "negative_particle_id": 2,
                "positive_particle_id": 3,
                "coordinate_span_mm": 2.0 * controlled_focus_half_span_mm,
                "fixed_variables": "all_except_z_mm",
                "scope": "local",
            },
            {
                "name": "local_x",
                "coordinate": "x_mm",
                "negative_particle_id": 6,
                "positive_particle_id": 7,
                "coordinate_span_mm": 2.0 * controlled_focus_half_span_mm,
                "fixed_variables": "all_except_x_mm",
                "scope": "local",
            },
            {
                "name": "envelope_y",
                "coordinate": "y_mm",
                "negative_particle_id": 8,
                "positive_particle_id": 9,
                "coordinate_span_mm": finite_source_value(
                    definition["acceleration_axis_full_width_mm"], "axial full width"
                )
                * controlled_envelope_fraction,
                "fixed_variables": "all_except_y_mm",
                "scope": "envelope",
            },
            {
                "name": "envelope_x",
                "coordinate": "x_mm",
                "negative_particle_id": 10,
                "positive_particle_id": 11,
                "coordinate_span_mm": 2.0
                * finite_source_value(definition["position_radius_mm"], "position radius")
                * controlled_envelope_fraction,
                "fixed_variables": "all_except_x_mm",
                "scope": "envelope",
            },
            {
                "name": "envelope_z",
                "coordinate": "z_mm",
                "negative_particle_id": 12,
                "positive_particle_id": 13,
                "coordinate_span_mm": 2.0
                * finite_source_value(definition["position_radius_mm"], "position radius")
                * controlled_envelope_fraction,
                "fixed_variables": "all_except_z_mm",
                "scope": "envelope",
            },
        ]
        if combined_sentinels
        else None,
        controlled_head_particle_count=13 if combined_sentinels else None,
        cohort_role=cohort_role,
        nominal_center_state=nominal_center_state,
    )
    receipt["definition"] = {
        "path": str(definition_path.resolve()),
        "bytes": definition_path.stat().st_size,
        "sha256": file_sha256(definition_path).lower(),
    }
    if definition.get("kinetic_energy_distribution") == "gaussian":
        receipt["sampling_method"] = _GAUSSIAN_VOLUME_SAMPLING_METHOD
        receipt["release_energy_distribution"] = {
            "kind": "gaussian",
            "component": "Ey",
            "unit": "eV",
            "center_ev": nominal_center_state["kinetic_energy_ev"],
            "sigma_ev": definition["kinetic_energy_sigma_ev"],
            "nonpositive_policy": "fail_without_clipping_or_resampling",
            "latent_sequence": "halton_base7_inverse_standard_normal_v1",
            "latent_index_start": 1,
            "mother_particle_count": definition["mother_particle_count"],
        }
        receipt["latent_mother_sequence"] = {
            "method": "halton_position_base2_3_5_energy_base7_v1",
            "index_start": 1,
            "mother_particle_count": definition["mother_particle_count"],
            "position_energy_correlation": "no_intentional_correlation__distinct_halton_dimensions",
            "nominal_center_state": nominal_center_state,
            "aperture_plane_axes": definition["aperture_plane_axes"],
            "cylinder_axis": definition["acceleration_axis"],
            "radius_mm": definition["position_radius_mm"],
            "height_mm": definition["acceleration_axis_full_width_mm"],
        }
    if geometry_binding is not None:
        receipt["geometry_contract"] = geometry_binding
        receipt["center_rule"] = definition["center_rule"]
        receipt["source_y_offset_mm"] = finite_source_value(definition["source_y_offset_mm"], "source y offset")
        receipt["field_cache_dependency"] = "none"
        receipt["accelerator_provider_receipt"] = provider_binding
    receipt_path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    load_verified_bunch_source_receipt(receipt_path)
    return receipt


def materialize_bunch_source(
    *,
    states: Sequence[Mapping[str, Any]],
    mother_particle_count: int,
    source_profile_id: str,
    frame_id: str,
    state_table_path: Path,
    fly2_path: Path,
    receipt_path: Path,
    controlled_focus_pair: Mapping[str, Any] | None = None,
    controlled_slow_energy_pair: Mapping[str, Any] | None = None,
    controlled_slow_energy_pairs: Sequence[Mapping[str, Any]] | None = None,
    controlled_transverse_x_pair: Mapping[str, Any] | None = None,
    controlled_position_pairs: Sequence[Mapping[str, Any]] | None = None,
    controlled_head_particle_count: int | None = None,
    cohort_role: str = _CONTROLLED_DIAGNOSTIC_COHORT_ROLE,
    nominal_center_state: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Write one explicit cohort as a canonical Parquet table and SIMION Fly2 input."""
    if not source_profile_id or not frame_id:
        raise ModelContractError("source profile and frame identities are required")
    if not states:
        raise ModelContractError("bunch source must contain at least one state")
    masses = {finite_source_value(state["mass_th"], "state mass") for state in states}
    charges = {state.get("charge_e") for state in states}
    birth_times = {finite_source_value(state["tob_us"], "state tob") for state in states}
    if len(masses) != 1 or len(charges) != 1 or len(birth_times) != 1:
        raise ModelContractError("bunch source must use one species and one common birth time")
    charge = next(iter(charges))
    if type(charge) is not int or charge == 0:
        raise ModelContractError("bunch source charge must be a nonzero integer")
    identity = bunch_identity(states, mother_particle_count)
    if cohort_role not in {_CONTROLLED_DIAGNOSTIC_COHORT_ROLE, _FORMAL_VOLUME_COHORT_ROLE}:
        raise ModelContractError("source cohort role is invalid")
    if cohort_role == _FORMAL_VOLUME_COHORT_ROLE:
        if any(value is not None for value in (
            controlled_focus_pair, controlled_slow_energy_pair,
            controlled_slow_energy_pairs,
            controlled_transverse_x_pair, controlled_position_pairs,
        )):
            raise ModelContractError("formal volume cohort cannot contain controlled sentinels")
        identity["sampling_method"] = _FORMAL_VOLUME_SAMPLING_METHOD
    elif controlled_slow_energy_pairs is not None:
        if any(value is not None for value in (
            controlled_focus_pair, controlled_slow_energy_pair,
            controlled_transverse_x_pair, controlled_position_pairs,
        )) or not controlled_slow_energy_pairs:
            raise ModelContractError("slow-energy pair list cannot mix controlled heads")
        identity["sampling_method"] = _SLOW_ENERGY_PAIRS_SAMPLING_METHOD
    elif controlled_position_pairs is not None:
        if controlled_transverse_x_pair is None:
            raise ModelContractError("extended sentinels require the local x sentinel")
        identity["sampling_method"] = _EXTENDED_ABERRATION_SENTINEL_SAMPLING_METHOD
    elif controlled_transverse_x_pair is not None:
        if controlled_focus_pair is None or controlled_slow_energy_pair is None:
            raise ModelContractError("transverse sentinel requires the z and slow-energy sentinels")
        identity["sampling_method"] = _ABERRATION_SENTINEL_SAMPLING_METHOD
    elif controlled_slow_energy_pair is not None:
        identity["sampling_method"] = _SLOW_ENERGY_SAMPLING_METHOD
    elif controlled_focus_pair is None:
        raise ModelContractError("controlled diagnostic source requires explicit current sentinel metadata")
    if state_table_path.suffix != ".parquet":
        raise ModelContractError("current bunch source state table must be Parquet")
    rows = []
    schema = bunch_source_state_schema()
    for state in states:
        position = source_vector3(state["position_workbench_mm"], "state position")
        direction = normalize_source_direction(source_vector3(state["direction_workbench"], "state direction"))
        values = (
            int(state["particle_id"]),
            finite_source_value(state["tob_us"], "state tob"),
            finite_source_value(state["mass_th"], "state mass"),
            int(state["charge_e"]),
            finite_source_value(state["kinetic_energy_ev"], "state energy"),
            *position,
            *direction,
        )
        rows.append(dict(zip(schema.names, values, strict=True)))
    state_table_path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist(rows, schema=schema), state_table_path)
    fly2_path.parent.mkdir(parents=True, exist_ok=True)
    fly2_path.write_text(render_bunch_fly2(states), encoding="utf-8", newline="\n")
    receipt = {
        "schema_version": 1,
        "role": "mrtof_deterministic_ideal_bunch_source",
        "status": "materialized",
        "source_profile_id": source_profile_id,
        "frame_id": frame_id,
        "species": {"mass_th": next(iter(masses)), "charge_e": charge},
        "common_time_of_birth_us": next(iter(birth_times)),
        "cohort_role": cohort_role,
        "nominal_center_state": dict(nominal_center_state or states[0]),
        **identity,
        "state_table": {
            "path": str(state_table_path.resolve()),
            "bytes": state_table_path.stat().st_size,
            "sha256": file_sha256(state_table_path).lower(),
        },
        "fly2": {
            "path": str(fly2_path.resolve()),
            "bytes": fly2_path.stat().st_size,
            "sha256": file_sha256(fly2_path).lower(),
        },
    }
    if cohort_role == _CONTROLLED_DIAGNOSTIC_COHORT_ROLE:
        receipt["center_particle_state"] = dict(states[0])
    if controlled_focus_pair is not None:
        receipt["controlled_focus_pair"] = dict(controlled_focus_pair)
    if controlled_slow_energy_pair is not None:
        receipt["controlled_slow_energy_pair"] = dict(controlled_slow_energy_pair)
    if controlled_slow_energy_pairs is not None:
        receipt["controlled_slow_energy_pairs"] = [dict(pair) for pair in controlled_slow_energy_pairs]
        receipt["controlled_head_particle_count"] = 1 + 2 * len(controlled_slow_energy_pairs)
        if receipt["controlled_head_particle_count"] != len(states):
            raise ModelContractError("slow-energy pair-list source must contain only its controlled head")
    if controlled_transverse_x_pair is not None:
        receipt["controlled_transverse_x_pair"] = dict(controlled_transverse_x_pair)
    if controlled_position_pairs is not None:
        receipt["controlled_position_pairs"] = [
            dict(pair) for pair in controlled_position_pairs
        ]
        if controlled_head_particle_count is None or controlled_head_particle_count < 1:
            raise ModelContractError("controlled head particle count is invalid")
        receipt["controlled_head_particle_count"] = controlled_head_particle_count
        receipt["volume_particle_id_min"] = controlled_head_particle_count + 1
    receipt_path.parent.mkdir(parents=True, exist_ok=True)
    receipt_path.write_text(
        json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n",
    )
    load_verified_bunch_source_receipt(receipt_path)
    return receipt


def run_worker_package(package_path: Path) -> dict[str, Any]:
    """Use only the current private managed package and its already frozen sources."""
    from contextlib import ExitStack
    from msplatform.io.manifest_records import freeze_file
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.io.strict_json import load_json_object
    from msplatform.io.manifest_records import file_record, guarded_input_records
    from msplatform.components.multi_reflection_tof import bunch_source, bunch_timing
    from msplatform.results import mr_bunch_source
    from msplatform.adapters.simion import particle_source_wire
    from msplatform.contracts import source_phase_space

    package = load_json_object(package_path)
    if package.get('schema_version') != 1 or package.get('role') != 'mr_action_inputs':
        raise ValueError('Bunch schedule requires the current managed action package')
    run = Path(package['artifact_run_dir']).resolve(strict=True)
    inputs = Path(package['input_dir']).resolve(strict=True)
    results = Path(package['result_dir']).resolve(strict=True)
    config_path = Path(package['run_config']).resolve(strict=True)
    if (config_path != run/'run_config.json' or not inputs.is_relative_to(run)
            or not results.is_relative_to(run)):
        raise ValueError('Bunch schedule output must belong to its managed run')
    config = load_json_object(config_path)
    if config.get('run_id') != package.get('run_id') or config.get('project') != 'multi_reflection_tof':
        raise ValueError('Bunch package and run identity differ')
    output = results/'bunch_global_pulse_schedule.json'
    if output.exists():
        raise FileExistsError('Refuse to replace an existing bunch schedule')
    modules = [Path(__file__), Path(bunch_source.__file__), Path(bunch_timing.__file__),
               Path(mr_bunch_source.__file__), Path(particle_source_wire.__file__), Path(source_phase_space.__file__)]
    records = [file_record(path) for path in modules]
    with ExitStack() as held:
        held.enter_context(guarded_input_records(records))
        for index, record in enumerate(records, 1):
            target = inputs/'source'/Path(record['path']).relative_to(Path(__file__).resolve().parents[1])
            target.parent.mkdir(parents=True, exist_ok=True)
            frozen = freeze_file(Path(record['path']), target, retention_role='required_evidence')
            config.setdefault('inputs', {})['bunch_schedule_source_' + str(index)] = frozen
        write_json_atomic(config_path, config)
        params = package['parameters']
        return freeze_bunch_pulse_schedule_from_files(
            source_receipt_path=inputs/'bunch_source_receipt.json',
            pilot_log_path=inputs/'static_pilot.log',
            pilot_trial_receipt_path=inputs/'static_pilot_trial_receipt.json',
            guard_us=params['GuardUs'], pulse_off_time_us=params.get('PulseOffTimeUs'),
            output_path=output,
        )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path)
    commands = parser.add_subparsers(dest="command")
    center = commands.add_parser("workpoint-center")
    center.add_argument("--run", required=True, type=Path)
    center.add_argument("--receipt", required=True, type=Path)
    materialize = commands.add_parser("materialize")
    materialize.add_argument("--receipt", required=True, type=Path)
    materialize.add_argument("--particle-id-min", required=True, type=int)
    materialize.add_argument("--particle-id-max", required=True, type=int)
    materialize.add_argument("--output", required=True, type=Path)
    source = commands.add_parser("materialize-source")
    source.add_argument("--definition", required=True, type=Path)
    source.add_argument("--state-table", required=True, type=Path)
    source.add_argument("--fly2", required=True, type=Path)
    source.add_argument("--receipt", required=True, type=Path)
    source.add_argument("--geometry-contract", required=True, type=Path)
    source.add_argument("--accelerator-provider-receipt", required=True, type=Path)
    arguments = parser.parse_args(argv)
    if arguments.package is not None:
        if arguments.command is not None:
            parser.error('--package cannot be combined with a source command')
        result = run_worker_package(arguments.package)
        print('MRTOF_BUNCH_PULSE_SCHEDULE=PASS '
              f"N={result['safe_exit_definition']['event_count']} TIME_US={result['pulse_off_time_us']:.12g}")
        return 0
    if arguments.command is None:
        parser.error('a source command or --package is required')
    if arguments.command == "materialize-source":
        result = materialize_bunch_source_from_definition(
            definition_path=arguments.definition, state_table_path=arguments.state_table,
            fly2_path=arguments.fly2, receipt_path=arguments.receipt,
            geometry_contract_path=arguments.geometry_contract,
            accelerator_provider_receipt_path=arguments.accelerator_provider_receipt,
        )
        print("MRTOF_BUNCH_SOURCE_MATERIALIZE=PASS "
              f"N={result['particle_count']} SHA256={result['particle_states_sha256']}")
    elif arguments.command == "workpoint-center":
        result = read_published_workpoint_bunch_center(arguments.run, arguments.receipt)
        print(json.dumps(result, allow_nan=False, separators=(",", ":")))
    elif arguments.command == "materialize":
        result = materialize_batch_fly2(receipt_path=arguments.receipt,
            particle_id_min=arguments.particle_id_min, particle_id_max=arguments.particle_id_max,
            output_path=arguments.output)
        print(json.dumps(result, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
