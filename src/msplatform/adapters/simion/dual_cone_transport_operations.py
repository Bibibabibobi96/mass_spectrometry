"""SIMION dual-cone geometry, field, Fly and terminal-wire operations."""

from __future__ import annotations


from msplatform.adapters.simion.dual_cone_geometry import ELECTRODE_IDS, native_instance_pose




# FLY2 carries native births in the run epoch (unlike the zero-born
# single-flight wire with a separate origin). Native TOF already includes them.
DUAL_CONE_TERMINAL_CALLBACKS = {
    "particle_id": "output_particle_id",
    "source_origin_us": "function() return ion_time_of_birth end",
    "pipeline_clock_us": "function() return ion_time_of_flight end",
    "instrument_time_us": "function() return ion_time_of_flight end",
}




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
        if name == "surface_witnesses":
            expected = session.native_work_directory() / "dual_cone_surface_capture.csv"
            if session.canonical_path(path) != expected:
                raise ValueError("fractional-surface capture must use the private native work path")
        else:
            if not session.canonical_path(path).is_relative_to(session.artifact_run_dir):
                raise ValueError("fresh geometry output escapes its admitted run")
            session.declare_file(path, "solver_native_binary")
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
    limits,
    final_state,
    immutable_input_records,
    allow_asynchronous_io=None,
):
    """Fly verified run-owned fields; this function cannot build or Refine."""
    from pathlib import Path
    from msplatform.adapters.simion.native_completion import require_one_fly_completion
    from msplatform.adapters.simion.native_io import apply_native_io_mode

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
    return dict(stdout=stdout, final_state=Path(final_state))


def build_transport_tracing_model(
    session,
    *,
    solver,
    prepare_seed,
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
    from msplatform.io.manifest_records import freeze_file
    from msplatform.io.manifest_records import file_record

    seed, seed_record = prepare_seed(session, solver, "tracing_structural_seed")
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
