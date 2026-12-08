"""Current dual-cone stage applications using the shared managed Run/Store owner."""
from __future__ import annotations

import json
import math
from collections.abc import Mapping
from pathlib import Path

from msplatform.results.artifacts import open_artifact
from msplatform.results import dual_cone_stage_source as stage_source
from msplatform.adapters.simion import dual_cone_model_projection as model_projection
from msplatform.adapters.simion.dual_cone_geometry import device_placement


def admit_sds_gas_field(reference, *, environment_bytes: bytes, resolved: dict, interface: dict):
    """Validate a real current CFD product and derive its typed gas environment.

    This is a read-only admission, not an owner lease. The execution owner must
    protect the producer and all consumed records for the complete native run.
    """
    from msplatform.contracts.particle_physics import REFERENCE_DATASET_SHA256
    from msplatform.io.manifest_records import verify_record
    from msplatform.contracts.gas_environment import GasEnvironment
    from msplatform.contracts.gas_species import SDS_MODEL
    from msplatform.components.dual_cone_tandem_quadrupole.gas_environment import (
        project_dual_cone_flow_science, resolve_dual_cone_conditions,
    )
    from msplatform.components.dual_cone_tandem_quadrupole.gas_field import prepare_cfd_gas_field
    from msplatform.results.gas_field import read_gas_field

    if not isinstance(environment_bytes, bytes):
        raise ValueError("SDS requires frozen environment author bytes")
    opened = read_gas_field(reference)
    artifact = opened.artifact
    if artifact.metadata.get("legacy_manifest") or artifact.metadata.get("backend") != "comsol":
        raise ValueError("SDS requires a current COMSOL gas_field product")
    for name in ("environment", "science_author", "species_data", "constants_data", "transport_data"):
        record = artifact.data_records.get(name)
        if not isinstance(record, dict):
            raise ValueError("SDS gas producer lacks its original " + name)
        verify_record("gas producer " + name, dict(record, path=str(artifact.data_path(name))))
    if artifact.data_path("environment").read_bytes() != environment_bytes:
        raise ValueError("gas producer environment differs from frozen SDS author")
    if opened.data.documents["geometry"] != resolved:
        raise ValueError("gas producer geometry differs from selected Assembly")
    author = json.loads(environment_bytes.decode("utf-8-sig"))
    conditions = resolve_dual_cone_conditions(author, resolved)
    science = opened.data.documents["science"]
    science_author = json.loads(artifact.data_path("science_author").read_text(encoding="utf-8-sig"))
    if project_dual_cone_flow_science(science_author, conditions) != science:
        raise ValueError("gas producer science differs from the selected environment")
    identity = science.get("gas_environment_identity", {})
    for name, expected in (("species_data", conditions["species_data"]["dataset_sha256"]),
                           ("constants_data", REFERENCE_DATASET_SHA256),
                           ("transport_data", conditions["transport_data"]["dataset_sha256"])):
        if artifact.data_records[name]["sha256"].upper() != expected.upper():
            raise ValueError("gas producer authority differs: " + name)
    if (identity.get("environment_id") != conditions["environment_id"]
            or identity.get("species_sha256") != conditions["species_data"]["dataset_sha256"]
            or identity.get("transport_sha256") != conditions["transport_data"]["dataset_sha256"]):
        raise ValueError("gas producer resolved identity differs from selected environment")
    field, metadata = prepare_cfd_gas_field(opened.data, interface=interface,
        producer_reference=artifact.reference, source_records=artifact.data_records)
    environment = GasEnvironment("gas", (field.spec,), ({"gas_field_id": field.spec.field_id,
        "model_id": SDS_MODEL["model_id"], "version": SDS_MODEL["version"]},))
    return opened, field, metadata, environment


def _payload(value):
    from msplatform.results.gas_field import OpenedGasField
    if isinstance(value, OpenedGasField):
        return value.artifact.reference
    if hasattr(value, "reference"):
        return value.reference
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {key: _payload(item) for key, item in value.items()}
    return value



def analyze_transport_flight(session, *, workbench, fly2, run_config, numerics, source_count,
                             limits, final_state, immutable_input_records, source_particle_ids=None,
                             allow_asynchronous_io=None, placement=None, native_run=None):
    """Consume closed native observations using the unchanged terminal oracle."""
    from msplatform.adapters.simion.dual_cone_transport_operations import trace_transport
    from msplatform.contracts.rigid_transform import RigidTransform

    observed = trace_transport(session, workbench=workbench, fly2=fly2, run_config=run_config,
        numerics=numerics, source_count=source_count, limits=limits, final_state=final_state,
        immutable_input_records=immutable_input_records, allow_asynchronous_io=allow_asynchronous_io)
    stdout, final_state = observed["stdout"], observed["final_state"]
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
    from msplatform.adapters.simion.terminal_recording import collect_terminal_evidence
    from msplatform.io.manifest_records import file_record, verify_record
    from msplatform.results.terminal_facts import COORDINATES, UNITS, reconcile_terminal_evidence

    source_stdout = file_record(Path(stdout).resolve(strict=True), "required_evidence")
    recorded = collect_terminal_evidence(
        [stdout], [dict(native_run=native_run, expected_particle_ids=source_particle_ids)], require_v1=True
    )
    verify_record("dual-cone terminal callback stdout", source_stdout)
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
        classification_changed=False, native_run=native_run, source_stdout=source_stdout,
        expected_particle_ids=list(source_particle_ids),
    )
    return metrics


def _compact_dual_cone_terminal_metrics(metrics):
    """Keep reconciliation, with raw callbacks bound to the existing stdout."""
    evidence = metrics["terminal_evidence"]
    rows = [
        dict(particle_id=row["particle_id"], reconciliation={
            key: value for key, value in row["reconciliation"].items() if key != "facts"
        })
        for row in evidence["particle_evidence"]
    ]
    return dict(metrics, terminal_evidence=dict(evidence, schema_version=2, particle_evidence=rows))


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





def adapt_dual_cone_results(source_rows, final_rows, sample_rows, evidence, *, species, backend_version):
    """Form the existing scientific result from verified native SI row facts."""
    from msplatform.adapters.simion.dual_cone_particle_data import decode_dual_cone_particle_rows
    from msplatform.results.detector_observation import detector_observation
    from msplatform.results.model import TraceResult

    decoded = decode_dual_cone_particle_rows(source_rows, final_rows, sample_rows, evidence,
        species=species, backend_version=backend_version)
    ids = [row["particle_id"] for row in decoded["initial_states"]]
    return TraceResult(decoded["initial_states"], decoded["terminal_states"], [], decoded["trajectories"],
        "succeeded", {"status": "complete", "mother_count": len(ids),
            "detector_observation": detector_observation("not_requested", ids, reason="detector_not_requested")})


def _collect_transport_result(
    session, *, prepared, records, plan, values, iob, native_guards, solver, audit, limits, allow_asynchronous_io=None,
    canonical_result,
):
    """Read complete final states and publish their small existing analysis closure."""
    import json
    from msplatform.io.manifest_records import file_record, verify_record

    if not isinstance(canonical_result, dict) or set(canonical_result) != {"species", "frame_id", "clock"}:
        raise ValueError("dual-cone publication requires explicit species, frame and clock")
    exchange = session.native_work_directory()
    final_state = exchange / "particle_final_state.csv"
    trajectory_samples = exchange / "trajectory_samples.csv"
    canonical_names = ("initial_states.parquet", "terminal_states.parquet", "events.parquet", "trajectories.h5", "execution.json")
    for name in canonical_names:
        session.declare_file(session.result_dir / "particle_data" / name, "required_evidence")
    from msplatform.applications.sds_preparation import read_sds_source_states

    source_rows, source_receipt = read_sds_source_states(prepared / "input/cylindrical_particle_source.json")
    recorded_release = json.loads((prepared / "input/cylindrical_particle_source_receipt.json").read_text(encoding="utf-8"))
    if source_receipt != recorded_release:
        raise ValueError("prepared source release differs from the frozen author")
    source_particle_ids = [row["particle_id"] for row in source_rows]
    metrics, _transmitted = analyze_transport_flight(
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
    from msplatform.contracts.rigid_transform import RigidTransform
    from msplatform.particle_release.source_rows import transform_source_rows
    from msplatform.execution.executable_identity import windows_binary_version
    from msplatform.results.particle_data import read_particle_data, write_particle_data

    import csv

    if "source_world" not in plan:
        raise ValueError("canonical result requires resolved source placement")
    world = RigidTransform.from_contract(plan["source_world"])
    if canonical_result["frame_id"] != world.to_frame_id:
        raise ValueError("canonical result frame differs from actual source placement")
    projected = transform_source_rows(source_rows, world)
    for source, projected_row in zip(source_rows, projected, strict=True):
        for axis in "xyz":
            source[axis + "_mm"] = projected_row["position_" + axis + "_mm"]
            source["v" + axis + "_mm_per_us"] = float(projected_row["velocity_" + axis + "_m_s"]) / 1000
    with final_state.open(encoding="utf-8-sig", newline="") as stream:
        finals = list(csv.DictReader(stream))
    with trajectory_samples.open(encoding="utf-8-sig", newline="") as stream:
        samples = list(csv.DictReader(stream))
    evidence = metrics["terminal_evidence"]
    source_stdout = evidence["source_stdout"]
    verify_record("dual-cone terminal callback stdout", source_stdout)
    result_si = adapt_dual_cone_results(source_rows, finals, samples, evidence,
        species=canonical_result["species"], backend_version=windows_binary_version(session.context.tools["simion"]))
    particle_directory = session.result_dir / "particle_data"
    particle_directory.mkdir(parents=True, exist_ok=True)
    write_particle_data(particle_directory, result_si, metadata=dict(schema_version=2,
        initial_state_basis="native_birth_verified", frame_id=canonical_result["frame_id"],
        clock=canonical_result["clock"], species=[canonical_result["species"]]))
    read_particle_data(particle_directory)
    # Raw callbacks are already held by the operation stdout record; retain the
    # derived reconciliation without repeating either copy of its raw snapshots.
    public_metrics = _compact_dual_cone_terminal_metrics(metrics)
    metrics_path = session.declare_file(session.result_dir / "terminal_plane_metrics.json", "required_evidence")
    with metrics_path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(public_metrics, stream, indent=2, allow_nan=False)
        stream.write("\n")
    data = dict(
        metrics=file_record(session.canonical_path(metrics_path), "required_evidence"),
        preparation_receipt=records["preparation_receipt"],
        source_release_receipt=records["prepared_cylindrical_particle_source_receipt"],
    )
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
    required_outputs = [metrics_path, *(session.result_dir / "particle_data" / name for name in canonical_names)]
    outputs = [session.canonical_path(path) for path in (*required_outputs, audit)]
    # The stage owner already publishes observed logs; require this one without
    # adding it to the action output list or moving it ahead of the other logs.
    required_outputs.append(Path(source_stdout["path"]))
    outputs.extend(session.canonical_path(path) for path in prepared.rglob("*") if path.is_file())
    outputs = list(dict.fromkeys(outputs))
    return dict(
        status="success",
        summary=metadata,
        output_paths=outputs,
        required_output_paths=required_outputs,
        retention_preserve_paths=[],
        manifest_extra_fields={
            "products": {
                "trajectory": dict(
                    schema_version=2, kind="trajectory_result", status="complete", metadata=metadata, data=data
                )
            }
        },
    )


def _prepare_native_sources(session, names):
    from msplatform.io.manifest_records import freeze_file
    from msplatform.execution.resources import resource_path
    from msplatform.adapters.simion.resources import native_resource_path
    from msplatform.io.manifest_records import file_record

    result = {}
    for name in names:
        path = session.declare_file(session.input_dir / "native_sources" / name, "required_evidence")
        path.parent.mkdir(parents=True, exist_ok=True)
        freeze_file(native_resource_path(name), path)
        session.add_input("native_" + name, file_record(session.canonical_path(path), "required_evidence"))
        result[name] = path
    path = session.declare_file(session.input_dir / "native_sources/native_run_path.lua", "required_evidence")
    freeze_file(resource_path("native_run_path.lua"), path)
    session.add_input("native_path", file_record(session.canonical_path(path), "required_evidence"))
    result["native_path"] = path
    return result


def _prepare_structural_seed(session, solver, label):
    from msplatform.adapters.simion.resources import structural_seed_path
    from msplatform.io.manifest_records import freeze_file
    from msplatform.io.manifest_records import file_record

    seed = session.declare_file(solver / "seed/one_instance.iob", "required_evidence")
    seed.parent.mkdir(parents=True, exist_ok=True)
    freeze_file(structural_seed_path(1), seed)
    record = file_record(session.canonical_path(seed), "required_evidence")
    session.add_input(label, record)
    return seed, record


def _prepare_clock(session, model, reference):
    from msplatform.adapters.simion.model_execution import _clock_reference
    from msplatform.io.manifest_records import freeze_file
    from msplatform.io.manifest_records import verify_record

    relative = _clock_reference(dict(drive=dict(clock=model["clock"])), reference)
    root = session.input_dir / "clock"
    root.mkdir()
    result = {}
    for label, key, target in [
        ("clock_authority", "contract", root / Path(reference["contract"]["path"]).name),
        ("instrument_epoch", "authority", root / relative),
    ]:
        target = session.declare_file(target, "required_evidence")
        target.parent.mkdir(parents=True, exist_ok=True)
        original = reference[key]
        verify_record(label, original)
        freeze_file(Path(original["path"]), target)
        expected = dict(original, path=str(session.canonical_path(target)))
        verify_record(label, expected)
        session.add_input(label, expected)
        result[label] = target
    return result


def _published_clock_reference(product):
    contract = product.data_path("clock_authority")
    return dict(contract=dict(product.data_records["clock_authority"], path=str(contract)),
        authority=dict(product.data_records["instrument_epoch"], path=str(product.data_path("instrument_epoch"))),
        data_root=str(contract.parent))


def _protect_product(session, product, *, required_paths=()):
    """Hold the selected Store product or verify the existing legacy lease."""
    from msplatform.execution.owner import current_managed_native_store

    scope = current_managed_native_store()
    if scope is None:
        raise ValueError('model source protection requires the managed native Store scope')
    from msplatform.applications.simion_source_admission import guard_simion_native_source

    guarded = scope["lifetime"].enter_context(guard_simion_native_source(product.reference,
        expected_kind=product.kind, expected_artifact_root=session.context.workspace / "artifacts",
        artifact_store=scope["store"]))
    bound = {Path(path).resolve() for path in guarded.data_locations.values()}
    if any(Path(path).resolve() not in bound for path in required_paths):
        raise ValueError("dual-cone Store source member is not bound by the protected product")


def _copy_raw(session, product, *, limits):
    from msplatform.execution.payload_inputs import materialize_payloads

    selected = {
        name: dict(product.data_records[name], path=str(product.data_path(name)))
        for name in ("raw_geometry", "fractional_surface", "surface_witnesses")
    }
    _protect_product(session, product, required_paths=[row["path"] for row in selected.values()])
    solver = session.run_dir / "simion"
    solver.mkdir(parents=True)
    copies = [dict(source_record=row, destination=str(solver / Path(row["path"]).name)) for row in selected.values()]
    rows = materialize_payloads(copies, session=session, operation_id="materialize_geometry", limits=limits)
    return {name: dict(row) for name, row in zip(selected, rows, strict=True)}


def _protected_family_records(session, selected, producer, *, register=False):
    from msplatform.adapters.simion.dual_cone_geometry import ELECTRODE_IDS

    names = ("family_raw", "family_surface", "family_carrier", "surface_witnesses",
             *["response_" + str(eid) for eid in ELECTRODE_IDS])
    records = {name: dict(producer.data_records[name], path=str(producer.data_path(name))) for name in names}
    for product in (selected, producer):
        _protect_product(session, product, required_paths=[row["path"] for row in records.values()])
    if register:
        for name, record in records.items():
            session.add_input("original_basis_" + name, record)
    return records


def _run(context, action, ids, implementation, arguments, sources, kind, artifact_store=None, *, prepared_inputs=None, native_source_names=None, clock_inputs=None, raw_inputs=None, family_inputs=None):
    from contextlib import ExitStack, nullcontext
    from datetime import datetime
    from functools import partial
    from uuid import uuid4
    from msplatform.adapters.simion import native_completion
    from msplatform.applications.simion_source_admission import guard_simion_native_source
    from msplatform.execution.owner import current_managed_native_store, run_managed_stage, standalone_native_store
    from msplatform.execution.stage_policy import read_stage_policy
    from msplatform.io.manifest_records import file_record
    from msplatform.io.file_identity import guarded_file_identity

    stage, authority = read_stage_policy(context, action, required_roles=("solver_native_binary",))
    runtime = stage.get("runtime", {})
    if set(runtime) - {"simion_allow_asynchronous_io"} or (
        "simion_allow_asynchronous_io" in runtime and type(runtime["simion_allow_asynchronous_io"]) is not bool
    ):
        raise ValueError("SIMION stage runtime only accepts explicit boolean simion_allow_asynchronous_io")
    if "simion" not in context.tools or not context.tools["simion"].is_file():
        raise ValueError("stage requires an explicit available SIMION executable")
    parent = current_managed_native_store()
    if artifact_store is None and parent is None:
        raise ValueError("SIMION stage requires an explicit ArtifactStore or protected parent scope")
    store = artifact_store if artifact_store is not None else parent["store"]
    if parent is not None and parent["store"] is not store:
        raise ValueError("SIMION stage must use the parent Store")
    with ExitStack() as stack:
        implementation_source = file_record(Path(implementation.__code__.co_filename), "required_evidence")
        stack.enter_context(guarded_file_identity(implementation_source["path"],
            expected_bytes=implementation_source["bytes"], expected_sha256=implementation_source["sha256"]))
        application_source = file_record(Path(__file__).resolve(), "required_evidence")
        stack.enter_context(guarded_file_identity(application_source["path"],
            expected_bytes=application_source["bytes"], expected_sha256=application_source["sha256"]))
        sources = list({str(source.manifest_location): source for source in sources}.values())
        source_assets = set()
        for source in sources:
            stack.enter_context(
                guard_simion_native_source(
                    source.reference,
                    expected_kind=source.kind,
                    expected_artifact_root=context.workspace / "artifacts",
                    artifact_store=store,
                    asset_ids=source_assets,
                )
            )
        scope = (
            standalone_native_store(
                store,
                task_key="dual-cone:" + action,
                budget=stage["limits"]["transient_run_directory_bytes"],
                required_assets=tuple(sorted(source_assets)),
            )
            if parent is None
            else nullcontext()
        )
        with scope:
            def execute(session, **kwargs):
                if raw_inputs is not None:
                    product, materialize = raw_inputs
                    if materialize:
                        kwargs["raw_records"] = _copy_raw(session, product, limits=kwargs["limits"])
                    else:
                        records = {name: dict(product.data_records[name], path=str(product.data_path(name)))
                                   for name in ("raw_geometry", "fractional_surface", "surface_witnesses")}
                        _protect_product(session, product, required_paths=[row["path"] for row in records.values()])
                        kwargs["raw_records"] = records
                if family_inputs is not None:
                    selected, producer, register = family_inputs
                    records = _protected_family_records(session, selected, producer, register=register)
                    kwargs["external_records" if register else "family_records"] = records if register else list(records.values())

                if clock_inputs is not None:
                    kwargs["clocks"] = _prepare_clock(session, *clock_inputs)
                if native_source_names is not None:
                    kwargs["sources"] = _prepare_native_sources(session, native_source_names)
                return implementation(session, **kwargs)

            result = run_managed_stage(
                context,
                descriptor=dict(project="dual_cone_tandem_quadrupole", mode=action, software=["SIMION"]),
                run_id=datetime.now().strftime("%Y%m%d_%H%M%S")
                + "__sim__simion__"
                + action.replace("_", "-")
                + "-"
                + uuid4().hex[:12],
                payload=dict(action=action, stage_policy=stage, request=_payload(
                    {**arguments, **({"source": raw_inputs[0]} if raw_inputs is not None else {})})),
                committed_new_bytes=stage["limits"]["transient_run_directory_bytes"],
                commitment_inputs=[authority, application_source, implementation_source],
                retention=stage["artifact_retention"],
                expected_operation_ids=tuple(ids),
                operation_dependencies={name: [ids[i - 1]] for i, name in enumerate(ids) if i},
                action=partial(
                    execute,
                    **arguments,
                    **(prepared_inputs or {}),
                    limits=stage["limits"],
                    allow_asynchronous_io=runtime.get("simion_allow_asynchronous_io"),
                ),
                action_record=application_source,
                source_references=[dict(manifest_record=source.reference["manifest"]) for source in sources],
                use_short_execution_path=True,
                completion_api=lambda: native_completion,
                artifact_store=store,
            )
    return open_artifact(
        dict(manifest=result["manifest"], product_id="trajectory" if kind == "trajectory_result" else "stage"),
        expected_kind=kind,
    )



def build_geometry(*, resolved, numerics, context, placement=None, artifact_store=None):
    """Build/save/reopen zero-source unsolved geometry; no gas/source/Refine."""
    from msplatform.adapters.simion.dual_cone_stage_operations import execute_geometry

    plan = model_projection.plan_geometry_stage(resolved=resolved, numerics=numerics, placement=placement)
    result = _run(
        context,
        "dual_cone_geometry",
        plan["expected_operation_ids"],
        execute_geometry,
        dict(plan=plan),
        [],
        "geometry_artifact",
        artifact_store=artifact_store,
        prepared_inputs={"prepare_seed": _prepare_structural_seed},
        native_source_names=("build_frontend_geometry.lua", "gem2pa_geometry.lua", "build_geometry_iob.lua", "iob_core.lua"),
    )
    return stage_source.require_geometry_product(result, validate_projection=model_projection.require_geometry_projection)



def prepare_model(
    geometry_reference, *, electric_field, clock, physics, clock_authority_reference, context, placement=None,
    artifact_store=None,
):
    """Bind drive to an independently materialized raw geometry; no particles."""
    from msplatform.adapters.simion.model_execution import MODEL_RESOURCES
    from msplatform.adapters.simion.dual_cone_stage_operations import execute_model

    source = stage_source.require_geometry_product(geometry_reference, validate_projection=model_projection.require_geometry_projection)
    geometry = json.loads(source.data_path("compiled_geometry").read_text(encoding="utf-8-sig"))
    placement = source.metadata.get("placement") if placement is None else placement
    plan = model_projection.plan_model_stage(geometry, electric_field=electric_field, clock=clock, physics=physics, placement=placement)
    from msplatform.adapters.simion.model_execution import _clock_reference

    _clock_reference(dict(drive=dict(clock=plan["projection"]["clock"])), clock_authority_reference)
    result = _run(
        context,
        "dual_cone_model",
        plan["expected_operation_ids"],
        execute_model,
        dict(model=plan["projection"]),
        [source],
        "prepared_model",
        artifact_store=artifact_store,
        raw_inputs=(source, True),
        native_source_names=MODEL_RESOURCES,
        prepared_inputs={"prepare_seed": _prepare_structural_seed},
        clock_inputs=(plan["projection"], clock_authority_reference),
    )
    return stage_source.require_model_product(result, validate_projection=model_projection.require_model_projection)



def solve_fields(model_reference, *, numerics, context, reuse_fields_reference=None, artifact_store=None):
    """Copy only unsolved raw geometry, then Refine/audit an independent family."""
    from msplatform.adapters.simion.dual_cone_stage_operations import execute_fields

    source = stage_source.require_model_product(model_reference, validate_projection=model_projection.require_model_projection)
    model = json.loads(source.data_path("compiled_model").read_text(encoding="utf-8-sig"))
    # Validate the selected refinement before owner admission or native I/O.
    model_projection.require_field_numerics(model, numerics)
    reuse_source, reuse_producer = (
        (None, None) if reuse_fields_reference is None else stage_source.require_fields_product(reuse_fields_reference, validate_projection=model_projection.require_model_projection,
        validate_spatial_identity=model_projection.require_spatial_identity)
    )
    if (
        reuse_source is not None
        and reuse_source.metadata["spatial_identity"]["geometry_identity_sha256"]
        != model["geometry"]["identity_sha256"]
    ):
        raise ValueError("saved basis geometry differs from selected new model")
    result = _run(
        context,
        "dual_cone_fields",
        ["materialize_geometry", "refine_fields", "audit_fields"] if reuse_source is None else ["audit_fields"],
        execute_fields,
        dict(model=model, numerics=numerics, reuse_source=reuse_source, reuse_producer=reuse_producer),
        [source] + ([] if reuse_source is None else [reuse_source, reuse_producer]),
        "field_bundle",
        artifact_store=artifact_store,
        raw_inputs=(source, reuse_source is None),
        family_inputs=None if reuse_source is None else (reuse_source, reuse_producer, True),
        clock_inputs=(model, _published_clock_reference(source)),
        native_source_names=("refine_rf_field_family.lua", "audit_rf_field_family.lua"),
    )
    return stage_source.require_fields_product(result, validate_projection=model_projection.require_model_projection,
        validate_spatial_identity=model_projection.require_spatial_identity)[0]



def _trace_from_saved_fields(
    fields_reference,
    *,
    gas_field_reference,
    source_spec_path,
    numerics_path,
    collision_science,
    interface_path,
    collision_sds_dir,
    context,
    placement=None,
    source_to_device=None,
    canonical_result,
    expected_gas_environment,
    expected_sds_records,
    frozen_environment_bytes,
    artifact_store=None,
):
    """Prepare the selected source/gas and Fly original published fields directly."""
    from msplatform.adapters.simion.dual_cone_stage_operations import execute_saved_fly
    from msplatform.adapters.simion.dual_cone_input_files import SDS_FILES
    from msplatform.io.manifest_records import file_record
    from msplatform.results.gas_field import read_gas_field

    fields, producer = stage_source.require_fields_product(fields_reference, validate_projection=model_projection.require_model_projection,
        validate_spatial_identity=model_projection.require_spatial_identity)
    model = json.loads(fields.data_path("compiled_model").read_text(encoding="utf-8-sig"))
    source = json.loads(Path(source_spec_path).read_text(encoding="utf-8-sig"))
    numerics = json.loads(Path(numerics_path).read_text(encoding="utf-8-sig"))
    # A source/observation change cannot silently redefine the published PA domain.
    selected_geometry = model_projection.plan_geometry_stage(resolved=model["geometry"]["resolved"], numerics=numerics)["projection"]
    if selected_geometry != model["geometry"]:
        raise ValueError("tracing numerics redefine the selected saved geometry")
    sds = {name: file_record(Path(collision_sds_dir) / name, "required_evidence") for name in SDS_FILES}
    if (expected_gas_environment is None or not isinstance(frozen_environment_bytes, bytes)
            or not isinstance(expected_sds_records, Mapping) or set(expected_sds_records) != set(SDS_FILES)):
        raise ValueError("canonical SDS tracing requires frozen gas and five SDS sources")
    for name in SDS_FILES:
        actual, expected = sds[name], expected_sds_records[name]
        if actual["bytes"] != expected["bytes"] or actual["sha256"].upper() != expected["sha256"].upper():
            raise ValueError("SDS file differs from the frozen recipe: " + name)
    plan = plan_saved_field_fly(
        fields_reference=fields,
        gas_field_reference=gas_field_reference,
        source_spec=source,
        numerics=numerics,
        collision_science=collision_science,
        collision_sds_records=sds,
        placement=placement, source_to_device=source_to_device,
    )
    from msplatform.components.dual_cone_tandem_quadrupole.gas_field_validation import validate_gas_field_data
    opened_gas = read_gas_field(gas_field_reference)
    validate_gas_field_data(opened_gas.data)
    gas = opened_gas.artifact
    interface = json.loads(Path(interface_path).read_text(encoding="utf-8-sig"))
    admitted_gas, gas_field, gas_metadata, actual = admit_sds_gas_field(gas_field_reference,
        environment_bytes=frozen_environment_bytes, resolved=model["geometry"]["resolved"], interface=interface)
    if actual.to_dict() != expected_gas_environment:
        raise ValueError("published CFD field differs from admitted GasEnvironment")
    gas = admitted_gas.artifact
    from msplatform.assembly import dual_cone_source_placement
    request = dict(
        source_placement_module_path=Path(dual_cone_source_placement.__file__).resolve(strict=True),
        **({"source_world": plan["source_world"], "source_registration": plan["source_registration"]}
           if "source_world" in plan else {}),
        gas_field_reference=gas.reference,
        source_spec_path=Path(source_spec_path),
        numerics_path=Path(numerics_path),
        collision_science=collision_science,
        interface_path=Path(interface_path),
        collision_sds_dir=Path(collision_sds_dir),
        canonical_result=canonical_result,
        expected_gas_environment=expected_gas_environment,
        **({"placement": plan["placement"]} if "placement" in plan else {}),
        **({"source_to_device": plan["source_to_device"]} if "source_to_device" in plan else {}),
    )
    return _run(
        context,
        "dual_cone_saved_fly",
        plan["expected_operation_ids"],
        execute_saved_fly,
        dict(fields=fields, producer=producer, plan=plan, request=request, model=model, admitted_gas=admitted_gas),
        [fields, producer, gas],
        "trajectory_result",
        artifact_store=artifact_store,
        # The protected producer and interface identify the in-memory grid.
        prepared_inputs={"gas_field": gas_field, "gas_metadata": gas_metadata,
                         "prepare_inputs": _prepare_execution_inputs, "prepare_seed": _prepare_structural_seed,
                         "collect_result": _collect_transport_result},
        family_inputs=(fields, producer, False),
        clock_inputs=(model, _published_clock_reference(fields)),
    )





def _finite(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(name + " must be finite")
    return value



def plan_saved_fly_inputs(
    model: Mapping,
    *,
    gas_field_reference,
    source_spec: Mapping,
    numerics: Mapping,
    collision_science: Mapping,
    collision_sds_records: Mapping,
    placement=None,
    source_to_device=None,
) -> dict:
    """Validate the same explicit Fly inputs before a future field publication."""
    from msplatform.particle_release.release import validate_release_spec
    from msplatform.results.gas_field import read_gas_field
    from msplatform.adapters.simion.dual_cone_input_files import SDS_FILES

    model = model_projection.require_model_projection(model)
    from msplatform.components.dual_cone_tandem_quadrupole.gas_field_validation import validate_gas_field_data
    opened_gas = read_gas_field(gas_field_reference)
    validate_gas_field_data(opened_gas.data)
    gas = opened_gas.artifact
    gas_geometry = json.loads(gas.data_path("geometry").read_text(encoding="utf-8-sig"))
    if gas_geometry != model["geometry"]["resolved"]:
        raise ValueError("gas producer geometry differs from selected saved fields")
    from msplatform.components.dual_cone_tandem_quadrupole.gas_environment import (
        project_dual_cone_transport_science, resolve_dual_cone_conditions,
    )
    try:
        environment_author = json.loads(gas.data_path("environment").read_text(encoding="utf-8-sig"))
    except KeyError as error:
        raise ValueError("tracing requires the current published gas environment authority") from error
    conditions = resolve_dual_cone_conditions(environment_author, gas_geometry)
    model_science = {"schema_version": 2, "role": "dual_cone_simion_ion_transport_science", "gas": dict(collision_science)}
    collision_science = project_dual_cone_transport_science(model_science, conditions)["gas"]
    collision = {}
    for name in ("collision_gas_mass_amu", "collision_gas_diameter_nm"):
        value = _finite(collision_science[name], name)
        if value <= 0:
            raise ValueError("collision parameters must be positive")
        collision[name] = value
    if type(collision_science["diffusion_enabled"]) is not bool:
        raise ValueError("collision diffusion_enabled must be boolean")
    collision["diffusion_enabled"] = collision_science["diffusion_enabled"]
    validate_release_spec(source_spec)
    from msplatform.components.dual_cone_tandem_quadrupole.gas_environment import require_sds_positive_ion
    require_sds_positive_ion(source_spec)
    from msplatform.components.dual_cone_tandem_quadrupole.gas_environment import require_sds_complete_cohort
    count = require_sds_complete_cohort(source_spec)
    placement = model.get("placement") if placement is None else placement
    if placement is not None or source_to_device is not None:
        from msplatform.assembly.dual_cone_source_placement import source_placement
        pose = device_placement(model["geometry"]["resolved"], model["geometry"]["numerics"], placement)
        source_world, registration = source_placement(source_spec, pose, source_to_device=source_to_device)
        placement = pose.to_contract()
    if set(collision_sds_records) != set(SDS_FILES):
        raise ValueError("tracing requires the exact official five-file SDS closure")
    for record in collision_sds_records.values():
        model_projection._record_identity(record)
    for name in ("maximum_time_us", "maximum_step_us", "sample_interval_us"):
        if _finite(numerics["trajectory"][name], name) <= 0:
            raise ValueError("tracing trajectory limits must be positive")
    return dict(
        **model_projection._graph(["build_tracing_model", "verify_tracing_model", "fly"]),
        **({"placement": placement, "source_world": source_world.to_contract(),
            "source_registration": registration.to_contract()} if placement is not None else {}),
        **({"source_to_device": registration.to_contract()} if source_to_device is not None else {}),
        gas_field_reference=gas.reference,
        source_count=count,
        collision=collision,
        sds_source_identities={name: {"bytes": collision_sds_records[name]["bytes"],
                                      "sha256": collision_sds_records[name]["sha256"].upper()}
                               for name in SDS_FILES},
        refine_calls=0,
        geometry_build_calls=0,
        field_recomputed=False,
        source_status="explicit_preparation_required",
        protection_status="owner_acquisition_required",
    )



def plan_saved_field_fly(
    *,
    fields_reference,
    gas_field_reference,
    source_spec: Mapping,
    numerics: Mapping,
    collision_science: Mapping,
    collision_sds_records: Mapping,
    placement=None,
    source_to_device=None,
) -> dict:
    """Saved-field tracing graph has no materialize/build-geometry/Refine path."""
    fields, producer = stage_source.require_fields_product(fields_reference, validate_projection=model_projection.require_model_projection,
        validate_spatial_identity=model_projection.require_spatial_identity)
    model = json.loads(fields.data_path("compiled_model").read_text(encoding="utf-8-sig"))
    return dict(
        **plan_saved_fly_inputs(model, gas_field_reference=gas_field_reference,
            source_spec=source_spec, numerics=numerics, collision_science=collision_science,
            collision_sds_records=collision_sds_records, placement=placement,
            source_to_device=source_to_device),
        fields_reference=fields.reference, family_producer_reference=producer.reference,
    )


def _prepare_execution_inputs(session, *, request, selected_plan, model_projection, admitted_gas, gas_field, gas_metadata):
    """Freeze the pure preparation and exact implementation resource closure."""
    from msplatform.adapters.simion.dual_cone_model_projection import require_model_projection
    if selected_plan is None:
        raise ValueError("SDS execution requires its explicit SavedFly plan")
    model_projection = require_model_projection(model_projection)
    import inspect
    import json
    from pathlib import Path
    from msplatform.io.manifest_records import freeze_file
    from msplatform.execution.resources import resource_path
    from msplatform.io.manifest_records import file_record
    from msplatform.applications.sds_preparation import prepare_saved_fly_files
    from msplatform.adapters.simion.dual_cone_transport_operations import DUAL_CONE_TERMINAL_CALLBACKS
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
    plan = selected_plan
    if tuple(plan["expected_operation_ids"]) != session.expected_operation_ids or plan[
        "operation_dependencies"
    ] != dict(session.operation_dependencies):
        raise ValueError("transport graph differs from its admitted owner operations")
    opened_gas = admitted_gas
    gas = opened_gas.artifact
    if gas.reference != request["gas_field_reference"]:
        raise ValueError("source preparation differs from the admitted gas product")
    _protect_product(session, gas, required_paths=[str(path) for path in gas.data_locations.values()])
    request.pop("expected_gas_environment", None)  # Already admitted by the application.
    prepared = session.run_dir / "transport"
    # Declare the pure preparer's finite output closure before its first write,
    # including partial preparation failures; never adopt arbitrary native files.
    from msplatform.adapters.simion.dual_cone_input_files import SDS_FILES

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
    for name in (
        "model_drive_configuration.lua",
        "model_drive.lua",
        "pulse_timing_hook.lua",
        "voltage_waveforms.lua",
    ):
        session.declare_file(prepared / "solver/simion" / name, "required_evidence")
    source_request = dict(request)
    source_request.pop("gas_field_reference")
    source_placement_module_path = source_request.pop("source_placement_module_path")
    receipt = prepare_saved_fly_files(
        prepared,
        **source_request,
        admitted_gas=admitted_gas,
        gas_field=gas_field,
        gas_metadata=gas_metadata,
        model_projection=model_projection,
        native_exchange_dir=session.native_work_directory(),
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
    from msplatform.adapters.simion import dual_cone_input_files, sds_runtime_source, dual_cone_grid
    from msplatform.applications import sds_preparation
    for source_path in (Path(source_placement_module_path).resolve(strict=True),
                        Path(dual_cone_input_files.__file__).resolve(strict=True),
                        Path(dual_cone_grid.__file__).resolve(strict=True),
                        Path(sds_preparation.__file__).resolve(strict=True),
                        Path(sds_runtime_source.__file__).resolve(strict=True)):
        frozen_path = session.declare_file(frozen / source_path.name, "required_evidence")
        frozen_path.parent.mkdir(parents=True, exist_ok=True)
        freeze_file(source_path, frozen_path)
        bind("native_" + source_path.stem, frozen_path)
    recorder_path = session.declare_file(frozen / "native_terminal_recording.lua", "required_evidence")
    parser_path = session.declare_file(frozen / "terminal_recording.py", "required_evidence")
    recorder_path.parent.mkdir(parents=True, exist_ok=True)
    freeze_file(native_resource_path("native_terminal_recording.lua"), recorder_path)
    from msplatform.adapters.simion.terminal_recording import append_terminal_recorder
    from msplatform.contracts.particle_events import validate_terminal_snapshot
    from msplatform.results.terminal_facts import reconcile_terminal_evidence

    freeze_file(Path(inspect.getsourcefile(append_terminal_recorder)), parser_path)
    bind("native_terminal_recorder", recorder_path)
    bind("native_terminal_parser", parser_path)
    facts_path = session.declare_file(frozen / "terminal_facts.py", "required_evidence")
    freeze_file(Path(inspect.getsourcefile(reconcile_terminal_evidence)), facts_path)
    bind("native_terminal_facts", facts_path)
    schema_path = session.declare_file(frozen / "particle_events.py", "required_evidence")
    freeze_file(Path(inspect.getsourcefile(validate_terminal_snapshot)), schema_path)
    bind("native_terminal_snapshot_contract", schema_path)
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
    action_source = session.declare_file(frozen / Path(__file__).name, "required_evidence")
    freeze_file(Path(__file__).resolve(), action_source)
    bind("action_source", action_source)
    return plan, values, prepared, records, sources, path_helper
