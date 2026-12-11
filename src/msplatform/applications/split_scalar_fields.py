"""Admit exact split OFF/ON sources and publish one protected scalar-world workbench.

No numerical coverage or qualification is inferred. Native slot lowering remains
with the SIMION adapter; existing source, Store and original-owner guards remain.
"""
from __future__ import annotations
from msplatform.assembly.models.oa_tof.split_geometry import split_geometry_facts_if_selected
from msplatform.contracts.stage_wire import stage_wire_version
import copy
from collections.abc import Mapping
from pathlib import Path
from msplatform.adapters.simion.model_types import CompiledPreparedModel
from msplatform.adapters.simion.prepared_model import model_geometry, require_prepared_model
from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model
from msplatform.adapters.comsol.assembly_geometry import project_assembly_geometry
from msplatform.results.comsol_field_source import resolve_model_source_manifests
from msplatform.contracts.native_process_receipt import validate_writer_completion
from msplatform.io.manifest_records import record_path, validate_file_record, verify_record
from msplatform.results.artifacts import OpenedArtifact
from msplatform.assembly.models.oa_tof.split_fields import split_scalar_workpoints
from msplatform.results import scalar_sample_lineage as _lineage
from msplatform.adapters.simion import split_scalar_workbench as _native
from msplatform.assembly.models.oa_tof.frontend import split_frontend_instances
from msplatform.applications.scalar_samples import attach_refinement_windows, verify_scalar_sample
from msplatform.results.scalar_sample_lineage import read_json_object, read_metadata_product

def _world_implementation_records(*, typed_grid: bool = False) -> dict[str, dict]:
    """Select the actual new intake, native layout, workpoint and lineage source members."""
    from msplatform.io.manifest_records import file_record
    paths = {
        "split_scalar_intake": Path(__file__).resolve(),
        "split_world_codec": Path(_native.__file__).resolve(),
        "split_workpoint_science": Path(split_scalar_workpoints.__code__.co_filename).resolve(),
        "split_source_lineage": Path(_lineage.__file__).resolve(),
        "comsol_source_readback": Path(resolve_model_source_manifests.__code__.co_filename).resolve(),
    }
    if typed_grid:
        from msplatform.io import cartesian_scalar_grid
        paths["scalar_sample_admission"] = Path(verify_scalar_sample.__code__.co_filename).resolve()
        paths["cartesian_scalar_grid"] = Path(cartesian_scalar_grid.__file__).resolve()
    return {name: file_record(path, "required_evidence") for name, path in paths.items()}


def resolve_split_scalar_basis(*, model, geometry_artifact, samples, refinement_windows=None):
    """Bind actual OFF and ON solutions; no sampling coverage or qualification claim.

    Consumers must query both valid supports and compose OFF + active*(ON-OFF).
    The original owners must protect returned references during consumption.
    """
    if not isinstance(samples, Mapping) or set(samples) != {"off", "on"}:
        raise ValueError("exact OFF and ON sample products required")
    document = require_prepared_model(model)
    geometry = model_geometry(model)
    native = geometry.frontend_geometry
    if native.get("role") != "simion_split_oa_tof_geometry":
        raise ValueError("split OA–TOF model required")
    rf, _, _ = split_frontend_instances(native["composition_plan"])
    if rf:
        raise ValueError("two-workpoint binding does not support RF")
    producer, product, manifest = read_metadata_product(geometry_artifact, "geometry_artifact", ("projection",))
    meta = product["metadata"]
    if meta.get("backend") != "comsol" or meta.get("scope") != "geometry_only" or meta.get("native_reopen_verified") is not True:
        raise ValueError("reopened public COMSOL geometry required")
    record = validate_file_record(producer["inputs"]["execution_request"], "geometry execution request")
    verify_record("geometry execution request", record, base_dir=manifest.parent)
    request_path = record_path(record, base_dir=manifest.parent)
    frozen = read_json_object(request_path)
    projection = read_json_object(record_path(product["data"]["projection"], base_dir=manifest.parent))
    stage_wire_version(frozen, 'request')
    if frozen["payload"].get("action") != "build_comsol_geometry":
        raise ValueError("COMSOL geometry source action differs")
    snapshot = frozen["payload"]["assembly"]
    from msplatform import assembly as assembly_api
    from msplatform.components.catalog import _from_provider
    from msplatform.components.registry import component_descriptor
    plan = snapshot["composition_plan"]
    if snapshot["composition_plan"] != native["composition_plan"] or snapshot["components_resolved"] != document["components_resolved"]:
        raise ValueError("split model and assembly differ")
    parts = {name: _from_provider(component_descriptor(interface["component_id"]).provider_id,
             snapshot["components_resolved"][name], interface, source_design=snapshot["components_source"][name])
             for name, interface in plan["components"].items()}
    canonical = assembly_api.assemble(plan["composition"], parts, local_scope=plan.get("local_scope"))
    if canonical.composition_plan != plan:
        raise ValueError("split assembly source or plan differs")
    rebuilt = compile_admitted_prepared_model(geometry, snapshot["components_resolved"],
                                     drive=document["drive"], physics=document["physics"], split_facts=split_geometry_facts_if_selected(canonical))
    if require_prepared_model(rebuilt) != document:
        raise ValueError("split model differs from canonical physical inputs")
    vectors = split_scalar_workpoints(document["drive"])
    if (frozen["payload"]["projection"] != projection
            or project_assembly_geometry(snapshot, outer_box_mm=projection["outer_box_mm"]) != projection):
        raise ValueError("COMSOL geometry and frozen split assembly differ")
    keys = [(row["instance_id"], row["electrode_group_id"]) for row in projection["electrode_groups"]]
    if len(keys) != len(set(keys)) or any(set(vector) != set(keys) for vector in vectors.values()):
        raise ValueError("split workpoint group coverage differs")

    def admit(level):
        if not isinstance(level, Mapping) or set(level) != {"off", "on"}:
            raise ValueError("exact OFF and ON samples required")
        bindings, common_request, grid = {}, None, None
        for name in ("off", "on"):
            def check(request):
                nonlocal common_request
                rows = request["group_voltages"]
                actual = {(r["instance_id"], r["electrode_group_id"]): r["voltage_v"] for r in rows}
                if len(actual) != len(rows) or actual != vectors[name]:
                    raise ValueError("split sample group workpoint differs: " + name)
                operator = {k: copy.deepcopy(v) for k, v in request.items() if k != "group_voltages"}
                if operator.get("exterior") != {"kind": "potential", "voltage_v": 0.0}:
                    raise ValueError("split scalar basis requires zero exterior potential")
                if common_request is not None and common_request != operator:
                    raise ValueError("split OFF/ON operator or mesh differs")
                common_request = operator
            binding = verify_scalar_sample(level[name], projection, check_workpoint=check,
                                           resolve_reference=True, allow_partial_sheets=True, require_typed_grid=True)
            if grid is not None and binding["grid"] != grid:
                raise ValueError("split OFF/ON grids differ")
            grid = binding["grid"]
            if level is samples:
                for axis in range(3):
                    low = grid["origin_mm"][axis]
                    high = low + (grid["dimensions"][axis] - 1) * grid["pitch_mm"][axis]
                    if low > projection["outer_box_mm"]["min"][axis] or high < projection["outer_box_mm"]["max"][axis]:
                        raise ValueError("split scalar grid does not cover the complete world box")
            bindings[name] = binding
        return {"bases": bindings}

    bindings = admit(samples)["bases"]
    attach_refinement_windows(bindings, refinement_windows, admit_level=admit)
    formats = {level.get("scalar_grid_format") for basis in bindings.values()
               for level in (basis, *basis.get("refinement_windows", []))}
    if len(formats) != 1:
        raise ValueError("split scalar world cannot mix typed and legacy sample formats")
    return dict(schema_version=1 if None in formats else 2, role="split_off_on_scalar_binding",
                model_identity_sha256=document["model_identity_sha256"], clock=copy.deepcopy(document["drive"]["clock"]),
                pulse=copy.deepcopy(document["drive"]["pulse"]),
                geometry_reference=(geometry_artifact.reference if isinstance(geometry_artifact, OpenedArtifact)
                                    else copy.deepcopy(dict(geometry_artifact))),
                geometry_execution_request=dict(record, path=str(request_path)), bases=bindings,
                composition="off_plus_pulse_times_on_minus_off", scope="identity_only_not_coverage_or_qualification")


def _admit_world(fields, selection):
    """Recheck the real field owner, model, scalar sources and carrier records."""
    import json
    from msplatform.results.artifacts import open_artifact

    from msplatform.applications.field_admission import require_downstream_reuse
    from msplatform.applications.analytic_ground import verified_ground_origin
    source = open_artifact(fields, expected_kind="field_bundle")
    meta = source.metadata
    if meta.get("backend") != "simion" or meta.get("field_status") != "available" or meta.get("source_status") != "not_requested":
        raise ValueError("split scalar world requires a published source-independent SIMION field bundle")
    verified_ground_origin(source)
    model = CompiledPreparedModel(source.data_path("compiled_model").read_text(encoding="utf-8-sig"))
    document = require_prepared_model(model)
    if meta.get("model_identity_sha256") != document["model_identity_sha256"] or meta.get("clock") != document["drive"]["clock"]:
        raise ValueError("collision field model or clock differs")
    if not isinstance(selection, Mapping) or not {"geometry_artifact", "samples"} <= set(selection) or set(selection) - {"geometry_artifact", "samples", "refinement_windows"}:
        raise ValueError("split world requires explicit COMSOL geometry and OFF/ON samples")
    binding = resolve_split_scalar_basis(model=model, geometry_artifact=selection["geometry_artifact"],
        samples=selection["samples"], refinement_windows=selection.get("refinement_windows"))
    _, downstream = require_downstream_reuse(source, meta["downstream_identity"])
    members = meta["frontend_members"]
    if set(members) != {"parent"} or "carrier_off" not in members["parent"]:
        raise ValueError("split world requires the original single parent carrier")
    carriers = {role: downstream[role]["carrier_record"] for role in ("flight_tube", "reflectron", "detector")}
    carriers["accelerator"] = source.data_record(members["parent"]["carrier_off"]["data_key"])
    design = json.loads(source.data_path("field_design").read_text(encoding="utf-8-sig"))
    bank = json.loads(source.data_path("field_bank").read_text(encoding="utf-8-sig"))
    from msplatform.adapters.simion.field_bank import field_bank
    if bank != field_bank(design, [row["domain_id"] for row in design["domains"]]):
        raise ValueError("collision source field bank differs from its design")
    return source, model, binding, carriers


def _basis_references(binding):
    """Select only the exact manifest authorities named by the verified basis."""
    result = [(binding["geometry_reference"], "geometry_artifact")]
    for value in binding["bases"].values():
        for level in (value, *value.get("refinement_windows", [])):
            result.append((level["reference"], "scalar_field_samples"))
            result.append((level["field_solution_reference"], "field_solution"))
            if level.get("original_samples_reference") is not None:
                result.append((level["original_samples_reference"], "scalar_field_samples"))
    unique = {}
    for reference, kind in result:
        key = (str(reference["manifest"]["path"]), reference["product_id"], kind)
        if key in unique and unique[key][0] != reference:
            raise ValueError("conflicting scalar source reference")
        unique[key] = (reference, kind)
    return list(unique.values())


def prepare_split_scalar_world(fields, *, scalar_field_basis, context, artifact_store=None):
    """Publish a verified five-slot collision workbench without Refine or Fly."""
    from contextlib import ExitStack, nullcontext
    from datetime import datetime
    from functools import partial
    from uuid import uuid4
    from msplatform.applications.simion_source_admission import guard_simion_native_source
    from msplatform.execution.owner import current_managed_native_store, run_managed_stage, standalone_native_store
    from msplatform.execution.stage_policy import read_stage_policy
    from msplatform.io.manifest_records import file_record
    from msplatform.io.file_identity import guarded_file_identity
    from msplatform.results.artifacts import OpenedArtifact, open_artifact
    from msplatform.adapters.simion import native_completion
    from msplatform.adapters.simion.native_plans import plan_split_scalar_world_build
    from msplatform.adapters.simion.resources import structural_seed_path
    if context is None or "simion" not in context.tools or not context.tools["simion"].is_file():
        raise ValueError("split scalar world requires an explicit available SIMION executable")
    stage, policy = read_stage_policy(context, "prepare_split_scalar_world", required_roles=("solver_native_binary",))
    runtime = stage.get("runtime", {})
    if set(runtime) - {"simion_allow_asynchronous_io"} or ("simion_allow_asynchronous_io" in runtime and type(runtime["simion_allow_asynchronous_io"]) is not bool):
        raise ValueError("split scalar world runtime accepts only explicit asynchronous IO mode")
    parent = current_managed_native_store()
    if artifact_store is None and parent is None:
        raise ValueError("split scalar world requires an explicit ArtifactStore or protected parent scope")
    store = artifact_store if artifact_store is not None else parent["store"]
    if parent is not None and parent["store"] is not store:
        raise ValueError("split scalar world must use the parent Store")
    reference = fields.reference if isinstance(fields, OpenedArtifact) else copy.deepcopy(fields)
    root = context.workspace / "artifacts"
    source_assets = set()
    with ExitStack() as stack:
        implementation_records = _world_implementation_records()
        for record in implementation_records.values():
            stack.enter_context(guarded_file_identity(record["path"], expected_bytes=record["bytes"],
                                                       expected_sha256=record["sha256"]))
        guarded = stack.enter_context(guard_simion_native_source(reference, expected_kind="field_bundle",
            expected_artifact_root=root, artifact_store=store, asset_ids=source_assets))
        if guarded.metadata.get("ground_representation") != "analytic_zero_on_native_geometry":
            raise ValueError("split scalar world requires derived analytic ground")
        origin_reference = guarded.metadata.get("ground_source_reference")
        if not isinstance(origin_reference, Mapping):
            raise ValueError("split scalar world requires its original ground producer")
        stack.enter_context(guard_simion_native_source(origin_reference, expected_kind="field_bundle",
            expected_artifact_root=root, artifact_store=store, asset_ids=source_assets))
        # Scalar product and geometry guards precede scalar admission.  Their
        # own referenced solutions are acquired and rechecked immediately after.
        initial = [(scalar_field_basis["geometry_artifact"], "geometry_artifact")]
        initial += [(value, "scalar_field_samples") for value in scalar_field_basis["samples"].values()]
        for ref, kind in initial:
            ref = ref.reference if isinstance(ref, OpenedArtifact) else ref
            stack.enter_context(guard_simion_native_source(ref, expected_kind=kind, expected_artifact_root=root,
                artifact_store=store, asset_ids=source_assets))
        source, model, binding, carriers = _admit_world(reference, scalar_field_basis)
        if binding["schema_version"] == 2:
            typed_records = _world_implementation_records(typed_grid=True)
            for name in sorted(typed_records.keys() - implementation_records.keys()):
                record = typed_records[name]
                stack.enter_context(guarded_file_identity(record["path"], expected_bytes=record["bytes"],
                                                           expected_sha256=record["sha256"]))
                implementation_records[name] = record
        request = binding["geometry_execution_request"]
        stack.enter_context(guarded_file_identity(request["path"], expected_bytes=request["bytes"],
                                                   expected_sha256=request["sha256"]))
        refs = _basis_references(binding)
        original_owners = {}
        for ref, kind in refs:
            guarded_ref = stack.enter_context(guard_simion_native_source(ref, expected_kind=kind, expected_artifact_root=root,
                artifact_store=store, asset_ids=source_assets))
            if kind == 'field_solution':
                for record in _lineage.basis_original_owner_refs(
                        guarded_ref, resolve_source_manifests=partial(resolve_model_source_manifests, writer_validator=validate_writer_completion)):
                    path = str(Path(record['path']).resolve())
                    if path in original_owners and original_owners[path] != record:
                        raise ValueError('conflicting captured original owner identity')
                    if path not in original_owners:
                        stack.enter_context(guarded_file_identity(path, expected_bytes=record['bytes'],
                                                               expected_sha256=record['sha256']))
                        original_owners[path] = record
        source, model, binding, carriers = _admit_world(reference, scalar_field_basis)
        planning = context.execution_root / "split-scalar-world-plan"
        projection = _native.project_split_scalar_world(model, binding, carriers=carriers,
            background_path=planning / "simion/world/background.pa")
        seed = file_record(structural_seed_path(5), "required_evidence")
        plan = plan_split_scalar_world_build(projection, run_directory=planning, seed_record=seed,
            native_path_resource=planning / "inputs/native_sources/native_run_path.lua")
        ids = tuple(row["operation_id"] for row in plan.operations)
        sources = ([dict(manifest_record=reference["manifest"]), dict(manifest_record=origin_reference["manifest"])]
                   + [dict(manifest_record=ref["manifest"]) for ref, _ in refs]
                   + [dict(manifest_record=record) for record in original_owners.values()])
        action_record = file_record(Path(execute_split_scalar_world.__code__.co_filename).resolve(), "required_evidence")
        scope = (standalone_native_store(store, task_key="standalone-split-scalar-world",
                    budget=stage["limits"]["transient_run_directory_bytes"], required_assets=tuple(sorted(source_assets)))
                 if parent is None else nullcontext())
        with scope:
            result = run_managed_stage(context, descriptor=dict(project="instrument_assembly", mode="fields_only", software=["SIMION"]),
                run_id=datetime.now().strftime("%Y%m%d_%H%M%S") + "__sim__simion__world-" + uuid4().hex[:12],
                payload=dict(action="prepare_split_scalar_world", fields=source.reference,
                             scalar_field_basis=copy.deepcopy(dict(scalar_field_basis)), stage_policy=stage),
                committed_new_bytes=stage["limits"]["transient_run_directory_bytes"], commitment_inputs=[policy, *implementation_records.values()],
                retention=stage["artifact_retention"], expected_operation_ids=ids,
                operation_dependencies={name: [ids[index-1]] for index,name in enumerate(ids) if index},
                action=partial(execute_split_scalar_world, fields_reference=source.reference,
                    scalar_field_basis=copy.deepcopy(dict(scalar_field_basis)), limits=stage["limits"],
                    allow_asynchronous_io=runtime.get("simion_allow_asynchronous_io")), action_record=action_record,
                source_references=sources, use_short_execution_path=True, completion_api=lambda: native_completion,
                artifact_store=store)
        return open_artifact({"manifest": result["manifest"], "product_id": "fields"}, expected_kind="field_bundle")


def execute_split_scalar_world(session, *, fields_reference, scalar_field_basis, limits, allow_asynchronous_io=None):
    """Build and cold-reopen one owner-managed background plus collision IOB."""
    import json
    from msplatform.io.manifest_records import freeze_file
    from msplatform.execution.resources import resource_path
    from msplatform.io.manifest_records import file_record
    from msplatform.results.artifacts import open_artifact

    from msplatform.applications.simion_model_execution import _protected_source
    from msplatform.adapters.simion.native_io import apply_native_io_mode
    from msplatform.adapters.simion.native_plans import plan_split_scalar_world_build
    from msplatform.adapters.simion.resources import native_resource_path, structural_seed_path

    source, model, binding, carriers = _admit_world(fields_reference, scalar_field_basis)
    references = [(source.reference, "field_bundle"),
                  (source.metadata["ground_source_reference"], "field_bundle"), *_basis_references(binding)]
    immutable = {}
    for reference, kind in references:
        artifact = open_artifact(reference, expected_kind=kind)
        records = [dict(artifact.data_records[name], path=str(artifact.data_locations[name])) for name in artifact.data_records]
        records.append(dict(reference["manifest"], path=str(artifact.manifest_location)))
        _protected_source(session, reference["manifest"], required_paths=[row["path"] for row in records])
        for row in records:
            key = str(Path(row["path"]).resolve())
            if key in immutable and any(str(immutable[key][k]).upper() != str(row[k]).upper() for k in ("bytes", "sha256")):
                raise ValueError("split world source records conflict")
            immutable[key] = row
    geometry_request = dict(binding["geometry_execution_request"])
    _protected_source(session, binding["geometry_reference"]["manifest"], required_paths=[geometry_request["path"]])
    # All source owner protections are active; repeat the same authoritative admission.
    source, model, binding, carriers = _admit_world(fields_reference, scalar_field_basis)
    request_key = str(Path(geometry_request["path"]).resolve())
    if request_key in immutable and any(str(immutable[request_key][k]).upper() != str(geometry_request[k]).upper() for k in ("bytes", "sha256")):
        raise ValueError("split world geometry request identity conflicts")
    immutable[request_key] = geometry_request
    session.add_inputs(("world_source_" + str(i), row) for i,row in enumerate(immutable.values(), 1))
    root = session.run_dir
    projection = _native.project_split_scalar_world(model, binding, carriers=carriers,
        background_path=root / "simion/world/background.pa")
    seed_source = file_record(structural_seed_path(5), "required_evidence")
    frozen = session.input_dir / "native_sources"
    native_path = frozen / "native_run_path.lua"
    plan = plan_split_scalar_world_build(projection, run_directory=root, seed_record=seed_source,
                                         native_path_resource=native_path,
                                         canonical_run_directory=session.artifact_run_dir)
    if tuple(row["operation_id"] for row in plan.operations) != session.expected_operation_ids:
        raise ValueError("split world operation graph differs")
    def owned(path, role):
        path = Path(path)
        actual = session.canonical_path(path)
        if not actual.is_relative_to(session.artifact_run_dir):
            raise ValueError("split world output escapes the managed owner")
        if path.exists() or path.is_symlink():
            raise FileExistsError(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        session.declare_file(path, role)
        return path
    for name, original in _world_implementation_records(typed_grid=binding["schema_version"] == 2).items():
        target = owned(frozen / "implementation" / (name + ".py"), "required_evidence")
        freeze_file(Path(original["path"]), target, retention_role="required_evidence")
        copied = file_record(session.canonical_path(target), "required_evidence")
        if any(copied[key] != original[key] for key in ("bytes", "sha256")):
            raise ValueError("split world implementation source differs from its owned snapshot")
        session.add_input("world_implementation_source_" + name, original)
        session.add_input("world_implementation_" + name, copied)
        immutable[str(Path(original["path"]).resolve())] = original
        immutable[str(Path(copied["path"]).resolve())] = copied
    names = ("create_numerical_background.lua", "reopen_numerical_background.lua", "build_geometry_iob.lua", "iob_core.lua")
    resources = {name: native_resource_path(name) for name in names}
    resources["native_run_path.lua"] = resource_path("native_run_path.lua")
    frozen_records = {}
    for name, path in resources.items():
        destination = owned(frozen / name, "required_evidence")
        original = file_record(path, "required_evidence")
        copied = freeze_file(path, destination, retention_role="required_evidence")
        copied.pop("source_path", None)
        if any(original[k] != copied[k] for k in ("bytes", "sha256")):
            raise ValueError("frozen split world resource differs")
        session.add_input("world_resource_" + name, copied)
        frozen_records[name] = copied
    for path, content in plan.materializations.items():
        target = owned(path, "required_evidence")
        target.write_text(content, encoding="utf-8", newline="\n")
        record = file_record(session.canonical_path(target), "required_evidence")
        session.add_input("world_spec_" + target.name, record)
        immutable[str(session.canonical_path(target))] = record
    for row in plan.input_copies:
        target = owned(row["destination"], "required_evidence")
        copied = freeze_file(Path(row["source_record"]["path"]), target, retention_role="required_evidence")
        copied.pop("source_path", None)
        session.add_input("world_structural_seed", copied)
        immutable[str(session.canonical_path(target))] = copied
    for path in plan.declared_outputs:
        owned(path, "required_evidence" if str(path).endswith(".fly2") else "solver_native_binary")
    immutable.update({str(Path(row["path"]).resolve()): row for row in frozen_records.values()})
    produced = {}
    for index, operation in enumerate(plan.operations, 1):
        args = [str(frozen / Path(value).name) if Path(value).name in resources else value for value in operation["arguments"]]
        argv = apply_native_io_mode([str(session.context.tools["simion"]), *args], allow_asynchronous_io=allow_asynchronous_io)
        session.run_process(operation["operation_id"], executable=session.context.tools["simion"], arguments=argv[1:],
            role="SIMION", stage="prepare", limits=limits, immutable_input_records=list(immutable.values()))
        log = session.canonical_path(session.log_dir / f"operation_{index:04d}.stdout.log")
        if operation["success_marker"].encode("ascii") not in log.read_bytes():
            raise ValueError("split world native completion marker missing: " + operation["operation_id"])
        produced[operation["operation_id"]] = file_record(log, "required_evidence")
        for output in operation["outputs"]:
            actual = session.canonical_path(output)
            record = file_record(actual, "required_evidence" if actual.suffix == ".fly2" else "solver_native_binary")
            immutable[str(actual)] = record
    records = {name: source.data_record(name) for name in source.data_records}
    background = session.canonical_path(root / "simion/world/background.pa")
    iob = session.canonical_path(root / "simion/world/world.iob")
    records["background"] = file_record(background, "solver_native_binary")
    records["workbench"] = file_record(iob, "solver_native_binary")
    records["zero_particle_format_control"] = file_record(iob.with_suffix(".fly2"), "required_evidence")
    for name, record in produced.items():
        records["world_" + name + "_log"] = record
    binding_path = owned(session.input_dir / "world_binding.json", "required_evidence")
    published_projection = copy.deepcopy(projection)
    published_projection["slots"][0]["path"] = str(background)
    published_projection["collision_source_reference"] = source.reference
    binding_path.write_text(json.dumps(published_projection, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    records["world_binding"] = file_record(session.canonical_path(binding_path), "required_evidence")
    session.add_input("world_binding", records["world_binding"])
    metadata = copy.deepcopy(source.metadata)
    metadata.update(field_representation=_native.WORLD_REPRESENTATION, collision_source_reference=source.reference,
                    world_slots=dict(_native.WORLD_SLOTS), world_background_grid=copy.deepcopy(projection["grid"]),
                    background_native_cold_reopen=True, world_iob_cold_reopen_scope="current_owner_run_only",
                    world_iob_relocation_verified=False, background_priority_observed=True,
                    priority_evidence_scope="declared_exposed_background_points_only",
                    field_source="comsol_off_on_scalar_samples", refine_calls=0, fly_calls=0,
                    scientific_qualification="not_granted", scalar_coverage="not_qualified")
    outputs = [str(session.canonical_path(path)) for path in plan.declared_outputs]
    outputs.extend(record["path"] for record in produced.values())
    return dict(status="success", summary=metadata, output_paths=outputs, required_output_paths=outputs,
        retention_preserve_paths=[], manifest_extra_fields={"products": {"fields": dict(schema_version=1,
            kind="field_bundle", status="complete", metadata=metadata, data=records)}})
