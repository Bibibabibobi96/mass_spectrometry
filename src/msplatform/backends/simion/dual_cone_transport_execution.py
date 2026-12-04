"""Explicit fresh dual-cone operations; one existing RunSession owns native work.

No operation imports, opens or copies a previously published SIMION family.
Independent stage publication and saved-field reuse are not implemented here.
"""

from __future__ import annotations

import copy
import math
from collections.abc import Mapping

from msplatform.contracts.particle_count import validate_positive_particle_count
from msplatform.adapters.simion.dual_cone_geometry import render_gem


from .dual_cone_stages import ELECTRODE_IDS, transport_refinement, device_placement, native_instance_pose

NATIVE_OPERATION_IDS = (
    "build_geometry",
    "refine_fields",
    "audit_fields",
    "build_tracing_model",
    "verify_tracing_model",
    "fly",
)

DUAL_CONE_TERMINAL_CALLBACKS = {
    "particle_id": "output_particle_id",
    "source_origin_us": "function() return ion_time_of_birth end",
    "pipeline_clock_us": "function() return ion_time_of_birth + ion_time_of_flight end",
    "instrument_time_us": "function() return ion_time_of_birth + ion_time_of_flight end",
}


def plan_transport_operations(*, resolved: Mapping, numerics: Mapping, science: Mapping, source_spec: Mapping, environment: Mapping, placement=None, source_to_device=None) -> dict:
    """Validate scientific selections and return the actual serial native graph.

    Preparation and analysis are pure in-process responsibilities, not fabricated
    process receipts. Geometry/surface audit is performed by the geometry builder;
    field readback and tracing-model reopen have separate native processes.
    """
    gem = render_gem(dict(resolved), dict(numerics))
    refinement = transport_refinement(numerics)
    if numerics["pa"]["surface_enhancement"] != "fractional":
        raise ValueError("dual-cone transport requires its declared fractional surface")
    if science.get("role") != "dual_cone_simion_ion_transport_science":
        raise ValueError("dual-cone transport science role differs")
    if science.get("trajectory_authority") != "simion":
        raise ValueError("SIMION must remain the trajectory authority")
    from msplatform.components.dual_cone_tandem_quadrupole.gas_environment import (
        project_dual_cone_transport_science, resolve_dual_cone_conditions,
    )
    projected = project_dual_cone_transport_science(dict(science), resolve_dual_cone_conditions(dict(environment), dict(resolved)))
    if projected["gas"]["collision_model"] != "simion_official_collision_sds":
        raise ValueError("dual-cone gas transport requires the declared official SDS model")
    groups = []
    for name in ("stage_1", "stage_2"):
        groups.extend(science["electric_field"][name]["electrode_group_ids"].values())
    if sorted(groups) != list(ELECTRODE_IDS[3:]):
        raise ValueError("drive does not bind the actual seven-electrode geometry")
    selected_pose = {}
    if placement is not None or source_to_device is not None:
        from .dual_cone_transport import source_placement
        pose = device_placement(resolved, numerics, placement)
        _, registration = source_placement(resolved, numerics, source_spec,
            placement=pose.to_contract(), source_to_device=source_to_device)
        selected_pose["placement"] = pose.to_contract()
        if source_to_device is not None:
            selected_pose["source_to_device"] = registration.to_contract()
    count = validate_positive_particle_count(source_spec["particle_count"])
    from msplatform.components.dual_cone_tandem_quadrupole.gas_environment import require_sds_positive_ion
    require_sds_positive_ion(source_spec)
    if validate_positive_particle_count(source_spec["mother_particle_count"]) != count:
        raise ValueError("fresh transport requires its complete declared mother source")
    trajectory = numerics["trajectory"]
    for name in ("maximum_time_us", "maximum_step_us", "sample_interval_us"):
        value = trajectory[name]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise ValueError("trajectory " + name + " must be positive and finite")
    return dict(
        schema_version=1,
        role="dual_cone_fresh_transport_plan",
        **selected_pose,
        expected_operation_ids=list(NATIVE_OPERATION_IDS),
        operation_dependencies={
            name: [NATIVE_OPERATION_IDS[index - 1]] for index, name in enumerate(NATIVE_OPERATION_IDS) if index
        },
        electrode_ids=list(ELECTRODE_IDS),
        source_count=count,
        refinement=refinement,
        gem=gem,
        numerics=copy.deepcopy(dict(numerics)),
        scientific_qualification="not_granted",
        independent_stage_publication="not_implemented",
        saved_field_reuse="not_implemented",
    )


def _native_operation(
    session,
    operation_id,
    *,
    arguments,
    limits,
    marker=None,
    immutable_input_records=(),
    environment=None,
    allow_asynchronous_io=None,
):
    """Use the sole observed process transport and its actual closed receipt."""
    from msplatform.adapters.simion.native_io import apply_native_io_mode

    executable = session.context.tools["simion"]
    receipt = session.run_process(
        operation_id,
        executable=executable,
        arguments=apply_native_io_mode([str(executable), *arguments], allow_asynchronous_io=allow_asynchronous_io)[1:],
        role="SIMION",
        stage="flight" if operation_id == "fly" else "pa_refine" if operation_id == "refine_fields" else "prepare",
        limits=limits,
        immutable_input_records=immutable_input_records,
        environment=environment,
    )
    matches = [row for row in session.operations if row["operation_id"] == operation_id]
    if (
        len(matches) != 1
        or matches[0]["observation"].get("exit_confirmed") is not True
        or matches[0]["observation"].get("returncode") != 0
    ):
        raise ValueError("native operation has no successful closed writer: " + operation_id)
    ordinal = session.expected_operation_ids.index(operation_id) + 1
    stdout = session.log_dir / f"operation_{ordinal:04d}.stdout.log"
    if marker is not None and marker.encode("ascii") not in stdout.read_bytes():
        raise ValueError("native operation completion marker missing: " + operation_id)
    return receipt, stdout


def build_transport_geometry(session, *, builder, specification, limits, allow_asynchronous_io=None):
    """Build only fresh raw geometry; audit namespace/grid/surface in that process."""
    from pathlib import Path

    for name in ("output", "fractional_surface", "surface_witnesses"):
        path = Path(specification[name])
        if path.exists():
            raise FileExistsError("fresh geometry refuses an existing output: " + str(path))
        if not session.canonical_path(path).is_relative_to(session.artifact_run_dir):
            raise ValueError("fresh geometry output escapes its admitted run")
        session.declare_file(path, "required_evidence" if name == "surface_witnesses" else "solver_native_binary")
        path.parent.mkdir(parents=True, exist_ok=True)
    spec = _write_spec(session, "geometry", specification)
    _native_operation(
        session,
        "build_geometry",
        arguments=["--nogui", "--noprompt", "lua", str(builder), str(spec)],
        limits=limits,
        allow_asynchronous_io=allow_asynchronous_io,
        marker="BUILD_GEOMETRY=PASS",
    )
    for name in ("output", "fractional_surface", "surface_witnesses"):
        if not Path(specification[name]).is_file() or Path(specification[name]).stat().st_size == 0:
            raise ValueError("geometry did not produce its exact fractional closure")


def _write_spec(session, name, value):
    """Freeze a generated backend request using the existing Lua serializer."""
    from msplatform.io.manifest_records import file_record
    from msplatform.adapters.simion.lua_serialization import lua_value

    path = session.declare_file(session.input_dir / (name + ".lua"), "required_evidence")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write("return " + lua_value(value) + "\n")
    session.add_input(name + "_specification", file_record(path, "required_evidence"))
    return path


def refine_transport_fields(session, *, refiner, raw, refinement, limits, allow_asynchronous_io=None):
    """Explicit fresh Refine only; never discover/reuse a published family."""
    from pathlib import Path

    raw = Path(raw)
    if not raw.is_file() or not str(raw).endswith(".pa#"):
        raise ValueError("fresh Refine requires its actual raw PA#")
    if not session.canonical_path(raw).is_relative_to(session.artifact_run_dir):
        raise ValueError("Refine refuses a family outside its admitted run")
    responses = [raw.with_suffix(".pa0"), *(raw.with_suffix(".pa" + str(eid)) for eid in ELECTRODE_IDS)]
    if any(path.exists() for path in responses):
        raise FileExistsError("fresh Refine refuses existing solved responses")
    for path in responses:
        session.declare_file(path, "solver_native_binary")
    spec = {"input": str(raw)}
    if refinement["refine_policy"] == "explicit_convergence":
        spec["convergence_v"] = refinement["convergence_v"]
    elif refinement["refine_policy"] != "simion_refine_without_convergence_argument":
        raise ValueError("unsupported selected Refine policy")
    spec = _write_spec(session, "refinement", spec)
    _native_operation(
        session,
        "refine_fields",
        arguments=["--nogui", "--noprompt", "lua", str(refiner), str(spec)],
        limits=limits,
        allow_asynchronous_io=allow_asynchronous_io,
        marker="INDEPENDENT_RF_REFINE=PASS",
    )
    if any(not path.is_file() or path.stat().st_size == 0 for path in responses):
        raise ValueError("Refine omitted an actual seven-electrode response")
    return responses


def trace_transport(
    session,
    *,
    workbench,
    fly2,
    run_config,
    numerics,
    source_count,
    source_particle_ids=None,
    limits,
    final_state,
    immutable_input_records,
    allow_asynchronous_io=None,
    placement=None,
    native_run=None,
):
    """Fly verified run-owned fields; this function cannot build or Refine."""
    from pathlib import Path
    from msplatform.adapters.simion.native_completion import require_one_fly_completion
    from msplatform.adapters.simion.native_io import apply_native_io_mode
    from msplatform.contracts.rigid_transform import RigidTransform

    workbench = Path(workbench)
    if not session.canonical_path(workbench).is_relative_to(session.artifact_run_dir):
        raise ValueError("fresh tracing refuses an external/published workbench")
    if not workbench.is_file():
        raise ValueError("tracing requires its verified saved workbench")
    if not immutable_input_records:
        raise ValueError("tracing requires its original audited native input identities")
    args = [
        "--nogui",
        "--noprompt",
        "fly",
        "--particles",
        str(fly2),
        "--programs",
        "1",
        "--retain-trajectories",
        "0",
        "--trajectory-quality",
        str(numerics["trajectory"]["trajectory_quality"]),
        str(workbench),
    ]
    # RunSession owns launch identity, writer closure, limits and shared leases.
    # Program paths/config remain frozen inputs; no global environment mutation.
    executable = session.context.tools["simion"]
    session.run_process(
        "fly",
        executable=executable,
        arguments=apply_native_io_mode([str(executable), *args], allow_asynchronous_io=allow_asynchronous_io)[1:],
        role="SIMION",
        stage="flight",
        limits=limits,
        environment={"DUAL_CONE_SIMION_RUN_CONFIG_LUA": str(run_config)},
        immutable_input_records=immutable_input_records,
    )
    completed = [row for row in session.operations if row["operation_id"] == "fly"]
    if (
        len(completed) != 1
        or completed[0]["observation"].get("exit_confirmed") is not True
        or completed[0]["observation"].get("returncode") != 0
    ):
        raise ValueError("Fly has no confirmed successful native writer exit")
    ordinal = session.expected_operation_ids.index("fly") + 1
    stdout = session.log_dir / f"operation_{ordinal:04d}.stdout.log"
    with stdout.open(encoding="utf-8-sig") as stream:
        completion = require_one_fly_completion(stream)
    if completion.splats != source_count:
        raise ValueError("native Fly completion count differs from the complete declared source")
    offsets = numerics["workbench"]["coordinate_mapping"]["device_to_workbench_offset_mm"]
    metrics, transmitted = _analyze_original_particle_identities(
        Path(final_state),
        source_count=source_count,
        source_particle_ids=source_particle_ids,
        axis_center_x_mm=offsets["x"] if placement is None else 0.,
        axis_center_y_mm=offsets["y"] if placement is None else 0.,
        **({"position_transform": RigidTransform.from_contract(placement).inverse()} if placement is not None else {}),
    )
    if native_run is not None:
        if source_particle_ids is None:
            raise ValueError("declared terminal evidence requires original source identities")
        metrics = _reconcile_dual_cone_terminal_evidence(
            metrics, stdout, Path(final_state), native_run=native_run, source_particle_ids=source_particle_ids
        )
    return metrics, transmitted


def _reconcile_dual_cone_terminal_evidence(metrics, stdout, final_state, *, native_run, source_particle_ids):
    """Require raw terminate facts equal to the existing scientific final CSV."""
    import csv
    from .terminal_evidence import COORDINATES, UNITS, collect_terminal_evidence, reconcile_terminal_evidence

    recorded = collect_terminal_evidence(
        [stdout], [dict(native_run=native_run, expected_particle_ids=source_particle_ids)], require_v1=True
    )
    with final_state.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    actual_ids = [int(row["ion_number"]) for row in rows]
    if len(rows) != len(source_particle_ids) or sorted(actual_ids) != sorted(source_particle_ids):
        raise ValueError("terminal evidence/final-state source cohort differs")
    columns = dict(zip(COORDINATES, ("x_mm", "y_mm", "z_mm", "vx_mm_per_us", "vy_mm_per_us", "vz_mm_per_us"), strict=True))
    facts = []
    for row in rows:
        particle_id = int(row["ion_number"])
        evidence = recorded[particle_id]
        phases = {record["event"]: record for record in evidence["records"]}
        terminal = phases["terminate"]
        for key, column in (("raw_tof_us", "time_us"), *columns.items()):
            value = terminal[key]
            if value is None or float(format(value, ".9g")) != float(row[column]):
                raise ValueError(f"particle {particle_id}: terminal wire/final state differs: {key}")
        reconciliation = reconcile_terminal_evidence(
            terminal, phases.get("other_actions_before"), phases.get("other_actions_after")
        )
        facts.append(dict(particle_id=particle_id, raw=evidence, reconciliation=reconciliation))
    metrics["terminal_evidence"] = dict(
        schema_version=1, status="recorded_v1", units=dict(UNITS), particle_evidence=facts,
        classification_changed=False,
    )
    return metrics


def _analyze_original_particle_identities(
    final_state, *, source_count, source_particle_ids, axis_center_x_mm, axis_center_y_mm, position_transform=None
):
    """Verify the original census and retain its IDs through the shared analysis."""
    from msplatform.analysis.terminal_plane import analyze_terminal_plane

    arguments = dict(
        source_count=source_count,
        pass_code=1,
        axis_center_x_mm=axis_center_x_mm,
        axis_center_y_mm=axis_center_y_mm,
        **({} if position_transform is None else {"position_transform": position_transform}),
    )
    if source_particle_ids is None:
        return analyze_terminal_plane(final_state, **arguments)
    if (
        len(source_particle_ids) != source_count
        or any(type(particle_id) is not int or particle_id < 1 for particle_id in source_particle_ids)
        or len(set(source_particle_ids)) != source_count
    ):
        raise ValueError("declared source particle identities are incomplete or duplicated")
    import csv
    import tempfile
    from pathlib import Path

    with final_state.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        fieldnames = reader.fieldnames
        rows = list(reader)
    actual_ids = [int(row["ion_number"]) for row in rows]
    if len(rows) != source_count or sorted(actual_ids) != sorted(source_particle_ids):
        raise ValueError("SIMION final-state particle identities differ from the original source cohort")
    with tempfile.TemporaryDirectory() as directory:
        analysis_input = Path(directory) / "particle_final_state.csv"
        with analysis_input.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fieldnames, lineterminator="\n")
            writer.writeheader()
            for native_id, row in enumerate(rows, 1):
                writer.writerow(dict(row, ion_number=native_id))
        metrics, _ = analyze_terminal_plane(analysis_input, **arguments)
    return metrics, [row for row in rows if int(row["splat"]) == 1]


def _prepare_execution_inputs(session, *, request, selected_plan=None, model_projection=None):
    """Freeze the pure preparation and exact implementation resource closure."""
    import inspect
    import json
    from pathlib import Path
    from msplatform.execution.inputs import freeze_file
    from msplatform.execution.resources import resource_path
    from msplatform.io.manifest_records import file_record
    from msplatform.results.gas_field import read_gas_field
    from .dual_cone_transport import prepare_transport
    from .dual_cone_stage_execution import _protect_product
    from msplatform.adapters.simion.resources import native_resource_path

    request = dict(request)
    request.pop("canonical_result", None)
    values = {
        name: json.loads(Path(request[name + "_path"]).read_text(encoding="utf-8-sig"))
        for name in ("resolved", "numerics", "science", "source_spec", "environment")
    }
    for key in ("placement", "source_to_device"):
        if key in request:
            values[key] = request[key]
    plan = plan_transport_operations(**values) if selected_plan is None else selected_plan
    if tuple(plan["expected_operation_ids"]) != session.expected_operation_ids or plan[
        "operation_dependencies"
    ] != dict(session.operation_dependencies):
        raise ValueError("transport graph differs from its admitted owner operations")
    from msplatform.components.dual_cone_tandem_quadrupole.gas_field_validation import validate_gas_field_data
    opened_gas = read_gas_field(request["gas_field_reference"])
    validate_gas_field_data(opened_gas.data)
    gas = opened_gas.artifact
    _protect_product(
        session, gas, required_paths=[str(path) for path in gas.data_locations.values()]
    )
    if "expected_gas_environment" in request:
        from .dual_cone_transport import admit_sds_gas_field

        request = dict(request)
        expected_environment = request.pop("expected_gas_environment")
        interface = json.loads(Path(request["interface_path"]).read_text(encoding="utf-8-sig"))
        _, _, _, actual_environment = admit_sds_gas_field(request["gas_field_reference"],
            environment_bytes=Path(request["environment_path"]).read_bytes(),
            resolved=values["resolved"], interface=interface)
        if actual_environment.to_dict() != expected_environment:
            raise ValueError("protected gas field differs from admitted GasEnvironment")
    prepared = session.run_dir / "transport"
    # Declare the pure preparer's finite output closure before its first write,
    # including partial preparation failures; never adopt arbitrary native files.
    from .dual_cone_transport import SDS_FILES

    input_names = (
        "resolved_geometry.json",
        "simion_solver_numerics.json",
        "ion_transport_science.json",
        "gas_field_interface.json",
        "compiled_gas_field_manifest.json",
        "gas_field_manifest.json",
        "gas_producer_manifest.json",
        "gas_producer_science.json",
        "gas_producer_numerics.json",
        "gas_producer_geometry.json",
        "gas_flow_science.json",
        "gas_environment.json",
        "physics_nitrogen.json", "physics_sds_model.json", "physics_reference.json", "physics_nitrogen_transport_300k.json",
        "ion_transport_science_resolved.json",
        "cylindrical_particle_source.json",
        "cylindrical_particle_source.csv",
        "cylindrical_particle_source_receipt.json",
        "placement.json", "source_to_device.json",
    )
    solver_names = (
        "dual_cone_tandem.gem",
        "simion_rf_drive.lua",
        "gas_assisted_transport.lua",
        "compiled_gas_field.lua",
        "gas_field_runtime.lua",
        "collision_sds_binding.lua",
        "gas_source.fly2",
        "gas_source_states.lua",
        "run_config.lua",
    )
    for name in input_names:
        session.declare_file(prepared / "input" / name, "required_evidence")
    for name in solver_names:
        session.declare_file(prepared / "solver/simion" / name, "required_evidence")
    for name in SDS_FILES:
        session.declare_file(prepared / "solver/simion/collision_sds" / name, "required_evidence")
    session.declare_file(prepared / "preparation_receipt.json", "required_evidence")
    if selected_plan is not None:
        for name in (
            "model_drive_configuration.lua",
            "model_drive.lua",
            "pulse_timing_hook.lua",
            "voltage_waveforms.lua",
        ):
            session.declare_file(prepared / "solver/simion" / name, "required_evidence")
    receipt = prepare_transport(
        prepared,
        mode="gas_assisted_transport",
        **request,
        materialize_geometry=selected_plan is None,
        model_projection=model_projection,
    )
    # These are known outputs of the installed pure preparer. No native process
    # has started and no unknown writer/output is adopted by this registration.
    records = {}

    def bind(name, path, role="required_evidence", expected=None):
        row = file_record(session.canonical_path(path), role)
        if expected is not None and (
            row["sha256"].upper() != expected["sha256"].upper()
            or ("bytes" in expected and row["bytes"] != expected["bytes"])
        ):
            raise ValueError("prepared input differs from its original frozen identity: " + name)
        session.add_input(name, row)
        records[name] = row
        return row

    native_run = session.run_id + ":dual-cone"
    plan = dict(plan)
    plan["terminal_evidence"] = dict(schema_version=1, native_run=native_run)
    frozen = session.input_dir / "native_sources"
    recorder_path = session.declare_file(frozen / "native_terminal_recording.lua", "required_evidence")
    parser_path = session.declare_file(frozen / "terminal_evidence.py", "required_evidence")
    recorder_path.parent.mkdir(parents=True, exist_ok=True)
    freeze_file(native_resource_path("native_terminal_recording.lua"), recorder_path)
    from .terminal_evidence import append_terminal_recorder

    freeze_file(Path(inspect.getsourcefile(append_terminal_recorder)), parser_path)
    bind("native_terminal_recorder", recorder_path)
    bind("native_terminal_parser", parser_path)
    program_record = receipt["inputs"]["simion_program"]
    program_path = Path(program_record.get("frozen_path", program_record.get("path")))
    original_program = file_record(session.canonical_path(program_path), "required_evidence")
    if (original_program["sha256"].upper() != program_record["sha256"].upper()
            or original_program["bytes"] != program_record["bytes"]):
        raise ValueError("pure prepared Program differs before terminal recorder installation")
    recorded_program = append_terminal_recorder(
        program_path.read_text(encoding="utf-8"), recorder_source=recorder_path.read_text(encoding="utf-8"),
        native_run=native_run, callbacks=DUAL_CONE_TERMINAL_CALLBACKS,
    )
    program_path.write_text(recorded_program, encoding="utf-8", newline="\n")
    receipt["inputs"]["simion_program"] = file_record(session.canonical_path(program_path), "required_evidence")

    for name, record in receipt["inputs"].items():
        if isinstance(record, dict) and ("frozen_path" in record or "path" in record):
            bind("prepared_" + name, Path(record.get("frozen_path", record.get("path"))), expected=record)
    for name, record in receipt["inputs"]["simion_official_collision_sds"].items():
        if "sds_source_identities" in plan:
            expected = plan["sds_source_identities"][name]
            if record["bytes"] != expected["bytes"] or record["sha256"].upper() != expected["sha256"]:
                raise ValueError("SDS source differs from the admitted frozen identity: " + name)
        bind("prepared_sds_" + name, Path(record["frozen_path"]), expected=record)
    compiled = receipt["inputs"]["gas_field_manifest_identity"]["runtime_lua"]
    bind("prepared_compiled_gas_context", Path(compiled["path"]), expected=compiled)
    bind("preparation_receipt", prepared / "preparation_receipt.json")
    frozen = session.input_dir / "native_sources"
    sources = {}
    names = (
        "build_frontend_geometry.lua",
        "gem2pa_geometry.lua",
        "refine_rf_field_family.lua",
        "audit_rf_field_family.lua",
        "build_tracing_iob.lua",
        "iob_core.lua",
    )
    if selected_plan is not None:
        names = ("build_tracing_iob.lua", "iob_core.lua")
    for name in names:
        target = session.declare_file(frozen / name, "required_evidence")
        target.parent.mkdir(parents=True, exist_ok=True)
        freeze_file(native_resource_path(name), target)
        bind("native_" + name, target)
        sources[name] = target
    path_helper = session.declare_file(frozen / "native_run_path.lua", "required_evidence")
    freeze_file(resource_path("native_run_path.lua"), path_helper)
    bind("native_path", path_helper)
    action_source = session.declare_file(frozen / "dual_cone_transport_execution.py", "required_evidence")
    freeze_file(Path(inspect.getsourcefile(execute_transport)), action_source)
    bind("action_source", action_source)
    return plan, values, prepared, records, sources, path_helper


def _build_and_audit_fields(session, *, prepared, values, plan, sources, limits, allow_asynchronous_io=None):
    """Compose explicit fresh geometry, Refine and read-only field verification."""
    import json
    from msplatform.io.manifest_records import file_record
    from msplatform.adapters.simion.dual_cone_geometry import native_geometry_specification
    from pathlib import Path

    solver = prepared / "solver/simion"
    geometry_spec = native_geometry_specification(values["resolved"], values["numerics"], solver)
    raw = Path(geometry_spec["output"])
    grid = geometry_spec["grid"]
    samples = geometry_spec["physical_samples"]
    witnesses = Path(geometry_spec["surface_witnesses"])
    for suffix in (".source.gem", ".source.processed.gem"):
        session.declare_file(raw.with_suffix(suffix), "required_evidence")
    build_transport_geometry(
        session,
        builder=sources["build_frontend_geometry.lua"],
        specification=geometry_spec,
        limits=limits,
        allow_asynchronous_io=allow_asynchronous_io,
    )
    responses = refine_transport_fields(
        session,
        refiner=sources["refine_rf_field_family.lua"],
        raw=raw,
        refinement=plan["refinement"],
        limits=limits,
        allow_asynchronous_io=allow_asynchronous_io,
    )
    family = [raw, raw.with_suffix(".pa-surf"), *responses]
    guards = [file_record(session.canonical_path(path), "solver_native_binary") for path in family]
    guards.append(file_record(session.canonical_path(witnesses), "required_evidence"))
    audit = session.declare_file(session.result_dir / "field_audit.json", "required_evidence")
    audit.parent.mkdir(parents=True, exist_ok=True)
    spec = _write_spec(
        session,
        "field_audit",
        dict(
            assets=[
                dict(
                    domain_id="dual_cone",
                    carrier_path=str(raw.with_suffix(".pa0")),
                    family_paths=[str(path) for path in family],
                    response_ids=list(ELECTRODE_IDS),
                    grid=grid,
                    physical_samples=samples,
                    surface_witnesses=str(witnesses),
                )
            ],
            output=str(audit),
        ),
    )
    _native_operation(
        session,
        "audit_fields",
        arguments=["--nogui", "--noprompt", "lua", str(sources["audit_rf_field_family.lua"]), str(spec)],
        limits=limits,
        allow_asynchronous_io=allow_asynchronous_io,
        marker="INDEPENDENT_RF_FIELDS_READBACK=PASS",
        immutable_input_records=guards,
    )
    actual = json.loads(audit.read_text())
    if actual.get("status") != "success" or actual.get("checked_domains") != ["dual_cone"]:
        raise ValueError("actual dual-cone fractional family audit is incomplete")
    return raw, grid, samples, witnesses, guards, audit


def build_transport_tracing_model(
    session,
    *,
    solver,
    raw,
    grid,
    samples,
    witnesses,
    guards,
    prepared_records,
    sources,
    path_helper,
    limits,
    allow_asynchronous_io=None,
    resolved=None, numerics=None, placement=None,
):
    """Save/reopen only a source-bearing model over already audited owned fields."""
    from pathlib import Path
    from msplatform.execution.inputs import freeze_file
    from msplatform.io.manifest_records import file_record
    from msplatform.adapters.simion.resources import structural_seed_path

    seed = session.declare_file(solver / "seed/one_instance.iob", "required_evidence")
    seed.parent.mkdir(parents=True, exist_ok=True)
    freeze_file(structural_seed_path(1), seed)
    seed_record = file_record(session.canonical_path(seed), "required_evidence")
    session.add_input("tracing_structural_seed", seed_record)
    # Native seed-local spelling must use this run's existing execution alias;
    # declare_file retains canonical accounting identities and is not a projector.
    bootstrap_execution_path = solver / "seed/iob_seed_placeholder_01.pa0"
    session.declare_file(bootstrap_execution_path, "solver_native_binary")
    iob_execution_path = solver / "transport.iob"
    iob = session.declare_file(iob_execution_path, "solver_native_binary")
    from msplatform.io.manifest_records import verify_record

    companions = []
    for name, destination in (
        ("prepared_simion_program", iob.with_suffix(".lua")),
        ("prepared_particle_fly2", iob.with_suffix(".fly2")),
    ):
        original = prepared_records[name]
        verify_record(name, original)
        session.declare_file(destination, "required_evidence")
        freeze_file(Path(original["path"]), destination)
        expected = dict(original, path=str(session.canonical_path(destination)))
        verify_record(name + " copy", expected)
        companions.append(expected)
    read_inputs = [*guards, *prepared_records.values(), seed_record]
    # wb.save may legitimately rewrite/restore the companions during build.
    # Their expected copy identities were fixed before that operation.
    final_guards = None
    if placement is None:
        native_pose, native_placement = {"rotation": [[1,0,0],[0,1,0],[0,0,1]]}, dict(x_mm=0,y_mm=0,z_mm=0,az_deg=0,el_deg=0,rt_deg=0,scale=1)
    else:
        native_pose, native_placement = native_instance_pose(resolved, numerics, placement)
    iob_spec = _write_spec(
        session,
        "tracing_model",
        dict(
            schema_version=1,
            role="dual_cone_tracing_iob",
            seed_iob=str(seed),
            output_iob=str(iob),
            bootstrap_paths=[str(bootstrap_execution_path)],
            response_fields=[],
            instances=[
                dict(
                    role="dual_cone",
                    instance_index=1,
                    priority_number=1,
                    rotation=native_pose["rotation"],
                    path=str(raw.with_suffix(".pa0")),
                    grid=grid,
                    placement=native_placement,
                    fractional_surface=str(raw.with_suffix(".pa-surf")),
                    surface_witnesses=str(witnesses),
                    response_ids=list(ELECTRODE_IDS),
                    physical_samples=samples,
                )
            ],
        ),
    )
    read_inputs.append(file_record(session.canonical_path(iob_spec), "required_evidence"))
    for operation, mode, marker in (
        ("build_tracing_model", "build", "DUAL_CONE_TRACING_IOB=PASS"),
        ("verify_tracing_model", "verify", "DUAL_CONE_TRACING_IOB_REOPEN=PASS"),
    ):
        _native_operation(
            session,
            operation,
            arguments=[
                "--nogui",
                "--noprompt",
                "lua",
                str(sources["build_tracing_iob.lua"]),
                str(iob_spec),
                mode,
                str(path_helper),
            ],
            limits=limits,
            allow_asynchronous_io=allow_asynchronous_io,
            marker=marker,
            immutable_input_records=read_inputs if mode == "build" else final_guards,
            environment={"DUAL_CONE_SIMION_RUN_CONFIG_LUA": str(solver / "run_config.lua")},
        )
        if mode == "build":
            for expected in companions:
                verify_record("built tracing companion", expected)
            created = file_record(session.canonical_path(iob), "solver_native_binary")
            if not created["exists"] or created["bytes"] <= 0:
                raise ValueError("tracing model build omitted its actual workbench")
            final_guards = [*read_inputs, created, *companions]
    return iob_execution_path, final_guards


def _fly_and_collect_transport(
    session, *, prepared, records, plan, values, iob, native_guards, solver, audit, limits, allow_asynchronous_io=None,
    canonical_result=None,
):
    """Read complete final states and publish their small existing analysis closure."""
    import json
    from msplatform.io.manifest_records import file_record

    final_state = session.declare_file(prepared / "results/particle_final_state.csv", "required_evidence")
    session.declare_file(prepared / "results/trajectory_samples.csv", "dense_trajectory")
    canonical_names = ("initial_states.parquet", "terminal_states.parquet", "events.parquet", "trajectories.h5", "execution.json")
    if canonical_result is not None:
        for name in canonical_names:
            session.declare_file(session.result_dir / "particle_data" / name, "required_evidence")
    import csv
    with (prepared / "input/cylindrical_particle_source.csv").open(encoding="utf-8", newline="") as stream:
        source_particle_ids = [int(row["particle_id"]) for row in csv.DictReader(stream)]
    metrics, _transmitted = trace_transport(
        session,
        workbench=iob,
        fly2=iob.with_suffix(".fly2"),
        run_config=solver / "run_config.lua",
        numerics=values["numerics"],
        source_count=plan["source_count"],
        source_particle_ids=source_particle_ids,
        limits=limits,
        allow_asynchronous_io=allow_asynchronous_io,
        final_state=final_state,
        immutable_input_records=native_guards,
        placement=plan.get("placement"),
        native_run=(plan.get("terminal_evidence") or {}).get("native_run"),
    )
    metrics_path = session.declare_file(session.result_dir / "terminal_plane_metrics.json", "required_evidence")
    with metrics_path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(metrics, stream, indent=2, allow_nan=False)
        stream.write("\n")
    data = dict(
        final_state=file_record(session.canonical_path(final_state), "required_evidence"),
        metrics=file_record(session.canonical_path(metrics_path), "required_evidence"),
        preparation_receipt=records["preparation_receipt"],
        source_csv=file_record(
            session.canonical_path(prepared / "input/cylindrical_particle_source.csv"), "required_evidence"
        ),
    )
    if canonical_result is not None:
        from .dual_cone_particle_data import adapt_dual_cone_results
        from .dual_cone_transport import source_placement
        from msplatform.particle_release.source_rows import transform_source_rows
        from msplatform.execution.executable_identity import windows_binary_version
        from msplatform.results.particle_data import read_particle_data, write_particle_data

        with (prepared / "input/cylindrical_particle_source.csv").open(encoding="utf-8", newline="") as stream:
            source_rows = list(csv.DictReader(stream))
        world, _ = source_placement(values["resolved"], values["numerics"], values["source_spec"],
                                    placement=plan.get("placement"), source_to_device=plan.get("source_to_device"))
        if canonical_result["frame_id"] != world.to_frame_id:
            raise ValueError("canonical result frame differs from actual source placement")
        projected = transform_source_rows(source_rows, world)
        for source, projected_row in zip(source_rows, projected, strict=True):
            for axis in "xyz":
                source[axis + "_mm"] = projected_row["position_" + axis + "_mm"]
                source["v" + axis + "_mm_per_us"] = float(projected_row["velocity_" + axis + "_m_s"]) / 1000
        with final_state.open(encoding="utf-8-sig", newline="") as stream:
            finals = list(csv.DictReader(stream))
        with (prepared / "results/trajectory_samples.csv").open(encoding="utf-8-sig", newline="") as stream:
            samples = list(csv.DictReader(stream))
        result_si = adapt_dual_cone_results(source_rows, finals, samples, metrics["terminal_evidence"],
            species=canonical_result["species"], backend_version=windows_binary_version(session.context.tools["simion"]))
        particle_directory = session.result_dir / "particle_data"
        particle_directory.mkdir(parents=True, exist_ok=True)
        write_particle_data(particle_directory, result_si, metadata=dict(schema_version=2,
            initial_state_basis="native_birth_verified", frame_id=canonical_result["frame_id"],
            clock=canonical_result["clock"], species=[canonical_result["species"]]))
        read_particle_data(particle_directory)
        data.update({"particle_data_" + name.replace(".", "_"):
                     file_record(session.canonical_path(particle_directory / name), "required_evidence")
                     for name in canonical_names})
    if "placement" in plan:
        data["placement"] = records["prepared_placement"]
    if "source_to_device" in plan:
        data["source_to_device"] = records["prepared_source_to_device"]
    metadata = dict(
        **({"placement": plan["placement"], "frame_id": plan["placement"]["to_frame_id"]} if "placement" in plan else {}),
        particle_tracer="simion",
        model="dual_cone_sds_gas_assisted_transport",
        execution_count=plan["source_count"],
        mother_count=plan["source_count"],
        refine_calls=1,
        fly_calls=1,
        independent_stage_publication="not_implemented",
        saved_field_reuse="not_implemented",
        scientific_qualification="not_granted",
    )
    if "terminal_evidence" in plan:
        metadata["terminal_evidence"] = plan["terminal_evidence"]
    outputs = [session.canonical_path(path) for path in (final_state, metrics_path, audit)]
    if canonical_result is not None:
        outputs.extend(session.canonical_path(session.result_dir / "particle_data" / name) for name in canonical_names)
    outputs.extend(session.canonical_path(path) for path in prepared.rglob("*") if path.is_file())
    outputs = list(dict.fromkeys(outputs))
    return dict(
        status="success",
        summary=metadata,
        output_paths=outputs,
        required_output_paths=[final_state, metrics_path],
        retention_preserve_paths=[],
        manifest_extra_fields={
            "products": {
                "trajectory": dict(
                    schema_version=2, kind="trajectory_result", status="complete", metadata=metadata, data=data
                )
            }
        },
    )


def execute_transport(session, *, request, limits, allow_asynchronous_io=None):
    """Compose explicit backend operations in the same existing managed owner."""
    plan, values, prepared, records, sources, path_helper = _prepare_execution_inputs(session, request=request)
    raw, grid, samples, witnesses, guards, audit = _build_and_audit_fields(
        session,
        prepared=prepared,
        values=values,
        plan=plan,
        sources=sources,
        limits=limits,
        allow_asynchronous_io=allow_asynchronous_io,
    )
    solver = raw.parent
    iob, native_guards = build_transport_tracing_model(
        session,
        solver=solver,
        raw=raw,
        grid=grid,
        samples=samples,
        witnesses=witnesses,
        guards=guards,
        prepared_records=records,
        sources=sources,
        path_helper=path_helper,
        limits=limits,
        allow_asynchronous_io=allow_asynchronous_io,
        resolved=values["resolved"], numerics=values["numerics"], placement=plan.get("placement"),
    )
    return _fly_and_collect_transport(
        session,
        prepared=prepared,
        records=records,
        plan=plan,
        values=values,
        iob=iob,
        native_guards=native_guards,
        solver=solver,
        audit=audit,
        limits=limits,
        allow_asynchronous_io=allow_asynchronous_io,
    )
