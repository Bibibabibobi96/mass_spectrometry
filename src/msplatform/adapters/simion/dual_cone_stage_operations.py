"""SIMION dual-cone stage operations and native file/receipt publication."""

from pathlib import Path
import json

from msplatform.adapters.simion.dual_cone_surface_wire import close_surface_capture, write_private_surface_wire
from msplatform.io.manifest_records import freeze_file
from msplatform.io.manifest_records import file_record, verify_record
from msplatform.adapters.simion.dual_cone_geometry import ELECTRODE_IDS, native_geometry_specification
from msplatform.adapters.simion.dual_cone_geometry import native_instance_pose
from msplatform.adapters.simion.dual_cone_model_projection import render_model_stage_configuration
from msplatform.adapters.simion.dual_cone_transport_operations import (
    build_transport_geometry,
    refine_transport_fields,
    _native_operation,
    _write_spec,
)


def _record(session, path, role="required_evidence"):
    return file_record(session.canonical_path(path), role)


def _write(session, path, content, role="required_evidence"):
    path = session.declare_file(Path(path), role)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(content)
    return path


def _document(session, name, value):
    path = _write(session, session.input_dir / (name + ".json"), json.dumps(value, indent=2, allow_nan=False) + "\n")
    session.add_input(name, _record(session, path))
    return path


def _closed_rows(session, names):
    rows = [row for row in session.operations if row["operation_id"] in names]
    if len(rows) != len(names) or {row["operation_id"] for row in rows} != set(names):
        raise ValueError("stage operation closure is incomplete")
    for row in rows:
        o = row["observation"]
        if (
            o.get("exit_confirmed") is not True
            or o.get("returncode") != 0
            or any(type(o.get(key)) is not int or o[key] <= 0 for key in ("process_id", "process_started_at_utc_ticks"))
        ):
            raise ValueError("stage writer identity/exit is not confirmed")
    return rows


def _publish(session, *, kind, metadata, data, output_paths):
    return dict(
        status="success",
        summary=metadata,
        output_paths=list(output_paths),
        required_output_paths=list(output_paths),
        retention_preserve_paths=[],
        manifest_extra_fields={
            "products": {"stage": dict(schema_version=1, kind=kind, status="complete", metadata=metadata, data=data)}
        },
    )


def _sourcefree_model(session, *, geometry, raw_records, sources, model, prepare_seed, limits, allow_asynchronous_io, placement=None):
    """Use the existing zero-source canonical IOB writer, no dummy particle."""

    solver = Path(raw_records["raw_geometry"]["path"]).parent
    seed, seed_record = prepare_seed(session, solver, "structural_seed")
    bootstrap = session.declare_file(seed.parent / "iob_seed_placeholder_01.pa0", "solver_native_binary")
    iob = session.declare_file(solver / "model.iob", "solver_native_binary")
    empty = _write(session, solver / "no_particles.fly2", "particles{coordinates=0,}\n")
    session.declare_file(iob.with_suffix(".fly2"), "required_evidence")
    spec = native_geometry_specification(geometry["resolved"], geometry["numerics"], solver)
    pose, native_placement = native_instance_pose(geometry["resolved"], geometry["numerics"], placement)
    native_witnesses = write_private_surface_wire(session, raw_records["surface_witnesses"])
    row = dict(
        role="dual_cone",
        instance_index=1,
        priority_number=1,
        path=raw_records["raw_geometry"]["path"],
        fractional_surface=raw_records["fractional_surface"]["path"],
        surface_witnesses=str(native_witnesses),
        response_ids=list(ELECTRODE_IDS),
        grid=geometry["grid"],
        physical_samples=spec["physical_samples"],
        rotation=pose["rotation"],
        placement=native_placement,
    )
    request = dict(
        schema_version=1,
        role="dual_cone_geometry_iob",
        seed_iob=str(seed),
        output_iob=str(iob),
        bootstrap_paths=[str(bootstrap)],
        instances=[row],
        response_fields=[],
        empty_particle_control=str(empty),
    )
    extra = {}
    if model is not None:
        configuration = _write(
            session, solver / "model_drive_configuration.lua", render_model_stage_configuration(model)
        )
        readback = session.declare_file(session.result_dir / "model_readback.txt", "required_evidence")
        readback.parent.mkdir(parents=True, exist_ok=True)
        request["model"] = dict(
            configuration=str(configuration),
            consumer=str(sources["model_drive.lua"]),
            rf_drive=str(sources["rf_drive.lua"]),
            pulse_hook=str(sources["pulse_timing_hook.lua"]),
            waveforms=str(sources["voltage_waveforms.lua"]),
            report=str(readback),
        )
        extra = dict(model_configuration=configuration, model_readback=readback)
    path = _write_spec(session, "sourcefree_model", request)
    guards = [
        *raw_records.values(),
        _record(session, native_witnesses),
        _record(session, empty),
        seed_record,
        _record(session, path),
        *[_record(session, p) for p in sources.values()],
    ]
    if model is not None:
        guards.append(_record(session, configuration))
    sequence = (
        (
            ("build_model", "build_model", "DUAL_CONE_MODEL_BUILD=PASS"),
            ("verify_model", "verify_model", "DUAL_CONE_MODEL_READBACK=PASS"),
        )
        if model is not None
        else (
            ("build_geometry_model", "build_geometry", "DUAL_CONE_GEOMETRY_IOB=PASS"),
            ("verify_geometry_model", "verify_geometry", "DUAL_CONE_GEOMETRY_IOB_REOPEN=PASS"),
        )
    )
    for index, (operation, mode, marker) in enumerate(sequence):
        _native_operation(
            session,
            operation,
            arguments=[
                "--nogui",
                "--noprompt",
                "lua",
                str(sources["build_model_iob.lua" if model is not None else "build_geometry_iob.lua"]),
                str(path),
                mode,
                str(sources["native_path"]),
            ],
            limits=limits,
            marker=marker,
            immutable_input_records=guards,
            allow_asynchronous_io=allow_asynchronous_io,
        )
        if index == 0:
            # Capture newly closed workbench once; subsequent reads cannot adopt changes.
            guards.extend([_record(session, iob, "solver_native_binary"), _record(session, iob.with_suffix(".fly2"))])
    return dict(workbench=iob, zero_particle_format_control=iob.with_suffix(".fly2"), **extra)


def execute_geometry(session, *, plan, sources, prepare_seed, limits, allow_asynchronous_io):
    geometry = plan["projection"]
    solver = session.run_dir / "simion"
    solver.mkdir()
    gem = _write(session, solver / "dual_cone_tandem.gem", geometry["gem"])
    session.add_input("geometry_gem", _record(session, gem))
    spec = native_geometry_specification(geometry["resolved"], geometry["numerics"], solver)
    spec["surface_witnesses"] = str(session.native_work_directory() / "dual_cone_surface_capture.csv")
    raw = Path(spec["output"])
    for suffix in (".source.gem", ".source.processed.gem"):
        session.declare_file(raw.with_suffix(suffix), "required_evidence")
    build_transport_geometry(
        session,
        builder=sources["build_frontend_geometry.lua"],
        specification=spec,
        limits=limits,
        allow_asynchronous_io=allow_asynchronous_io,
    )
    _closed_rows(session, ("build_geometry",))
    witness_table = session.declare_file(solver / "dual_cone_surface.parquet", "required_evidence")
    close_surface_capture(spec["surface_witnesses"], witness_table)
    records = {
        name: _record(session, path, role)
        for name, path, role in (
            ("raw_geometry", raw, "solver_native_binary"),
            ("fractional_surface", Path(spec["fractional_surface"]), "solver_native_binary"),
            ("surface_witnesses", witness_table, "required_evidence"),
        )
    }
    companions = _sourcefree_model(
        session,
        geometry=geometry,
        raw_records=records,
        sources=sources,
        model=None,
        prepare_seed=prepare_seed,
        placement=plan.get("placement"),
        limits=limits,
        allow_asynchronous_io=allow_asynchronous_io,
    )
    projection = _document(session, "compiled_geometry", geometry)
    receipts = _write(
        session,
        session.result_dir / "native_stage_receipts.json",
        json.dumps(_closed_rows(session, plan["expected_operation_ids"])) + "\n",
    )
    placement_data = ({"placement": _document(session, "placement", plan["placement"])} if "placement" in plan else {})
    paths = dict(
        **placement_data,
        compiled_geometry=projection,
        native_stage_receipts=receipts,
        **{k: Path(v["path"]) for k, v in records.items()},
        **companions,
    )
    data = {
        k: _record(
            session,
            p,
            "solver_native_binary" if k in {"raw_geometry", "fractional_surface", "workbench"} else "required_evidence",
        )
        for k, p in paths.items()
    }
    return _publish(
        session,
        kind="geometry_artifact",
        metadata=dict(
            backend="simion",
            domain_id="dual_cone",
            geometry_materialized=True,
            **({"placement": plan["placement"]} if "placement" in plan else {}),
            sampled_particles=0,
            source_status="not_requested",
            field_status="not_solved",
        ),
        data=data,
        output_paths=list(paths.values()),
    )


def execute_model(session, *, raw_records, model, clocks, sources, prepare_seed, limits, allow_asynchronous_io):
    records = raw_records
    companions = _sourcefree_model(
        session,
        geometry=model["geometry"],
        raw_records=records,
        sources=sources,
        model=model,
        prepare_seed=prepare_seed,
        placement=model.get("placement"),
        limits=limits,
        allow_asynchronous_io=allow_asynchronous_io,
    )
    projection = _document(session, "compiled_model", model)
    receipts = _write(
        session,
        session.result_dir / "native_stage_receipts.json",
        json.dumps(_closed_rows(session, session.expected_operation_ids)) + "\n",
    )
    paths = dict(
        compiled_model=projection,
        native_stage_receipts=receipts,
        **clocks,
        **{k: Path(v["path"]) for k, v in records.items()},
        **companions,
    )
    data = {
        k: _record(
            session,
            p,
            "solver_native_binary" if k in {"raw_geometry", "fractional_surface", "workbench"} else "required_evidence",
        )
        for k, p in paths.items()
    }
    return _publish(
        session,
        kind="prepared_model",
        metadata=dict(
            backend="simion",
            domain_id="dual_cone",
            geometry_materialized=True,
            drive_configured=True,
            sampled_particles=0,
            source_status="not_requested",
            field_status="not_solved",
        ),
        data=data,
        output_paths=list(paths.values()),
    )


def execute_fields(
    session, *, raw_records, model, numerics, sources, clocks, limits, allow_asynchronous_io, reuse_source=None, reuse_producer=None, external_records=None
):
    from msplatform.adapters.simion.dual_cone_model_projection import plan_fields_stage

    records = raw_records
    raw = Path(records["raw_geometry"]["path"])
    solver = raw.parent
    implementation = dict(
        simion=file_record(session.context.tools["simion"], "required_evidence"),
        refiner=_record(session, sources["refine_rf_field_family.lua"]),
        auditor=_record(session, sources["audit_rf_field_family.lua"]),
    )
    selected = plan_fields_stage(
        model,
        numerics=numerics,
        raw_records=records,
        implementation_records=implementation,
        reused_spatial_identity=None if reuse_source is None else reuse_source.metadata["spatial_identity"],
    )
    external = {}
    if reuse_source is None:
        responses = refine_transport_fields(
            session,
            refiner=sources["refine_rf_field_family.lua"],
            raw=raw,
            refinement=selected["spatial_identity"]["refinement"],
            limits=limits,
            allow_asynchronous_io=allow_asynchronous_io,
        )
        for label, record in records.items():
            verify_record(label, record)
        family = [raw, raw.with_suffix(".pa-surf"), *responses]
        guards = [_record(session, path, "solver_native_binary") for path in family] + [records["surface_witnesses"]]
    else:
        external = external_records
        raw = Path(external["family_raw"]["path"])
        solver = raw.parent
        records["surface_witnesses"] = external["surface_witnesses"]
        family = [Path(row["path"]) for name, row in external.items() if name != "surface_witnesses"]
        guards = list(external.values())
    spec = native_geometry_specification(model["geometry"]["resolved"], model["geometry"]["numerics"], solver)
    native_witnesses = write_private_surface_wire(session, records["surface_witnesses"])
    audit = session.declare_file(session.result_dir / "field_audit.json", "required_evidence")
    audit.parent.mkdir(exist_ok=True)
    request = _write_spec(
        session,
        "field_audit",
        dict(
            assets=[
                dict(
                    domain_id="dual_cone",
                    carrier_path=str(raw.with_suffix(".pa0")),
                    family_paths=[str(p) for p in family],
                    response_ids=list(ELECTRODE_IDS),
                    grid=model["geometry"]["grid"],
                    physical_samples=spec["physical_samples"],
                    surface_witnesses=str(native_witnesses),
                )
            ],
            output=str(audit),
        ),
    )
    _native_operation(
        session,
        "audit_fields",
        arguments=["--nogui", "--noprompt", "lua", str(sources["audit_rf_field_family.lua"]), str(request)],
        limits=limits,
        marker="INDEPENDENT_RF_FIELDS_READBACK=PASS",
        immutable_input_records=[*guards, _record(session, native_witnesses)],
        allow_asynchronous_io=allow_asynchronous_io,
    )
    actual = json.loads(audit.read_text())
    if actual.get("status") != "success" or actual.get("checked_domains") != ["dual_cone"]:
        raise ValueError("field audit did not close the actual dual-cone domain")
    projection = _document(session, "compiled_model", model)
    receipts = dict(
        field_audit_receipts=_write(
            session,
            session.result_dir / "field_audit_receipts.json",
            json.dumps(_closed_rows(session, ["audit_fields"])) + "\n",
        )
    )
    if reuse_source is None:
        receipts["field_native_receipts"] = _write(
            session,
            session.result_dir / "field_native_receipts.json",
            json.dumps(_closed_rows(session, ["refine_fields"])) + "\n",
        )
    else:
        receipts["field_native_receipts"] = reuse_producer.data_path("field_native_receipts")
        external["field_native_receipts"] = dict(
            reuse_producer.data_records["field_native_receipts"], path=str(receipts["field_native_receipts"])
        )
        session.add_input("original_basis_refine_receipts", external["field_native_receipts"])
    paths = dict(
        compiled_model=projection,
        field_audit=audit,
        **clocks,
        **receipts,
        family_raw=raw,
        family_surface=raw.with_suffix(".pa-surf"),
        family_carrier=raw.with_suffix(".pa0"),
        surface_witnesses=Path(records["surface_witnesses"]["path"]),
        **{"response_" + str(eid): raw.with_suffix(".pa" + str(eid)) for eid in ELECTRODE_IDS},
    )
    data = {
        k: external[k]
        if k in external
        else _record(
            session, p, "solver_native_binary" if k.startswith(("family_", "response_")) else "required_evidence"
        )
        for k, p in paths.items()
    }
    return _publish(
        session,
        kind="field_bundle",
        metadata=dict(
            backend="simion",
            domain_id="dual_cone",
            sampled_particles=0,
            source_status="not_requested",
            field_status="available",
            field_representation="producer_owned_dual_cone_fractional_family",
            spatial_identity=selected["spatial_identity"],
            fields_reused=reuse_source is not None,
            refine_calls=0 if reuse_source is not None else 1,
            **({} if reuse_source is None else dict(family_producer_reference=reuse_producer.reference)),
        ),
        data=data,
        output_paths=[p for p in paths.values() if session.canonical_path(p).is_relative_to(session.artifact_run_dir)],
    )


def execute_saved_fly(session, *, fields, producer, plan, request, model, admitted_gas,
                      gas_field, gas_metadata, prepare_inputs, prepare_seed, clocks, family_records, collect_result, limits, allow_asynchronous_io):
    """Track over original published fields directly; never copy or Refine them."""
    # The recorder maps raw SIMION run time directly to instrument time.
    # Only a frozen zero epoch supports that mapping; no offset is applied here.
    epoch = json.loads(clocks["instrument_epoch"].read_text(encoding="utf-8-sig"))["instrument_time_us"]
    if type(epoch) not in (int, float) or epoch != 0:
        raise ValueError("dual-cone saved-field tracing requires a zero instrument epoch")
    if not isinstance(request.get("canonical_result"), dict) or set(request["canonical_result"]) != {"species", "frame_id", "clock"}:
        raise ValueError("canonical result requires explicit species, frame and clock")
    expected_clock = {"basis": "experiment_relative", "unit": "s",
        **{key: model["clock"][key] for key in ("clock_epoch_id", "authority_sha256")}}
    if request["canonical_result"].get("clock") != expected_clock:
        raise ValueError("canonical result clock differs from the saved model clock")
    if "expected_gas_environment" not in request or "sds_source_identities" not in plan:
        raise ValueError("canonical SDS results require the admitted gas and SDS source closure")
    from msplatform.adapters.simion.dual_cone_transport_operations import (
        build_transport_tracing_model,
    )

    guards = family_records
    gas = admitted_gas.artifact
    if gas.reference != request["gas_field_reference"]:
        raise ValueError("SavedFly gas differs from the admitted current source")
    request = dict(request)
    for key in ("placement", "source_to_device"):
        if key in plan:
            request[key] = plan[key]
    request["resolved_path"] = _document(session, "saved_field_geometry", model["geometry"]["resolved"])
    science = dict(
        schema_version=2,
        role="dual_cone_simion_ion_transport_science",
        project_id="dual_cone_tandem_quadrupole",
        trajectory_authority="simion",
        gas=request.pop("collision_science"),
        electric_field=model["electric_field"],
    )
    request["science_path"] = _document(session, "saved_model_transport_science", science)
    request["gas_science_path"] = gas.data_path("science_author")
    request["environment_path"] = gas.data_path("environment")
    plan, values, prepared, records, sources, path_helper = prepare_inputs(
        session, request=request, selected_plan=plan, model_projection=model,
        admitted_gas=admitted_gas, gas_field=gas_field, gas_metadata=gas_metadata,
    )
    records.update({name: _record(session, path) for name, path in clocks.items()})
    raw = producer.data_path("family_raw")
    solver = prepared / "solver/simion"
    spec = native_geometry_specification(model["geometry"]["resolved"], model["geometry"]["numerics"], solver)
    witness = producer.data_path("surface_witnesses")
    native_witnesses = write_private_surface_wire(
        session, dict(producer.data_records["surface_witnesses"], path=str(witness)))
    iob, native_guards = build_transport_tracing_model(
        session,
        solver=solver,
        prepare_seed=prepare_seed,
        raw=raw,
        grid=model["geometry"]["grid"],
        samples=spec["physical_samples"],
        witnesses=native_witnesses,
        guards=[*guards, _record(session, native_witnesses)],
        prepared_records=records,
        sources=sources,
        path_helper=path_helper,
        limits=limits,
        allow_asynchronous_io=allow_asynchronous_io,
        resolved=model["geometry"]["resolved"], numerics=model["geometry"]["numerics"],
        placement=plan.get("placement"),
    )
    # Copy only the small audit evidence, never a published native PA member.
    audit = session.declare_file(session.input_dir / "selected_field_audit.json", "required_evidence")
    original = dict(fields.data_records["field_audit"], path=str(fields.data_path("field_audit")))
    verify_record("selected field audit", original)
    freeze_file(Path(original["path"]), audit)
    verify_record("copied selected field audit", dict(original, path=str(session.canonical_path(audit))))
    result = collect_result(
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
        canonical_result=request["canonical_result"],
    )
    metadata = result["summary"]
    metadata.update(
        refine_calls=0,
        geometry_build_calls=0,
        saved_field_reuse=True,
        field_recomputed=False,
        fields_reference=fields.reference,
        family_producer_reference=producer.reference,
        independent_stage_publication="stage_specific",
    )
    result["manifest_extra_fields"]["products"]["trajectory"]["metadata"] = metadata
    for record in guards:
        verify_record("original published basis after Fly", record)
    return result
