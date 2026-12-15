"""Public SIMION operations over complete domain objects."""
from __future__ import annotations
from msplatform.applications.assembly_fields import admit_split_field_facts
from msplatform.assembly.models.oa_tof.split_geometry import split_geometry_facts_if_selected

import copy
import os
from contextlib import contextmanager
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from msplatform.assembly.model import require_current_composition
from msplatform.contracts.machine_contracts import ContractError
from msplatform.inputs.native_trace_contract import drive_with_frozen_clock
from msplatform.results import artifacts as artifact_reader
from msplatform.adapters.simion.model_types import CompiledSimionGeometry

if TYPE_CHECKING:
    from msplatform.inputs.native_trace_request import NativeTraceRequest
    from msplatform.results.artifacts import OpenedArtifact
    from msplatform.execution.context import ExecutionContext
    from msplatform.particle_release.authoring import ReleaseRealization



def admit_published_neutral_layout(compiled: CompiledSimionGeometry) -> dict[str, Any] | None:
    """Recompile cold neutral geometry layout without re-entering its providers.

    This validates scientific structure; it is not artifact or writer admission.
    Execution callers still need the producer's existing Store/manifest evidence.
    """
    geometry = compiled.frontend_geometry
    if (geometry.get('role') not in {'simion_neutral_world_collision_geometry',
                                    'simion_neutral_multi_domain_collision_geometry'}
            or 'producer_validated_members' not in geometry):
        return None
    from msplatform.assembly.resolve_assembly import compile_assembly_layout

    plan = geometry['source_snapshot']['composition_plan']
    canonical = compile_assembly_layout(plan['composition'], plan['components'], local_scope=plan.get('local_scope'))
    if canonical != plan:
        raise ValueError('neutral source layout differs from its canonical plan')
    return canonical


def _verify_neutral_geometry_for_native_use(model, frontend_geometry) -> None:
    """Validate the original producer projection before a new solve or flight."""
    role = frontend_geometry.get('role')
    if role not in {'simion_neutral_world_collision_geometry', 'simion_neutral_multi_domain_collision_geometry'}:
        return
    from msplatform.adapters.simion import generic_geometry
    from msplatform.adapters.simion.prepared_model import model_geometry

    compiled = model_geometry(model)
    canonical = admit_published_neutral_layout(compiled)
    if canonical is None:
        raise ContractError('native neutral execution requires the producer-validated member projection from build_geometry')
    verify = (generic_geometry.validate_published_multi_domain_geometry
              if role == 'simion_neutral_multi_domain_collision_geometry'
              else generic_geometry.validate_published_neutral_geometry)
    verify(compiled, canonical_neutral_layout=canonical)


def _seal_neutral_geometry_for_publication(compiled: CompiledSimionGeometry) -> CompiledSimionGeometry:
    """Revalidate the current member authority before binding the producer projection."""
    from dataclasses import replace
    from msplatform.adapters.simion import generic_geometry
    from msplatform.assembly.factory import assembly_geometry_members

    geometry = compiled.frontend_geometry
    role = geometry['role']
    world = role == 'simion_neutral_world_collision_geometry'
    if not world and role != 'simion_neutral_multi_domain_collision_geometry':
        raise ValueError('producer sealing requires neutral collision geometry')
    if 'producer_validated_members' in geometry:
        raise ValueError('caller-supplied neutral producer projection is forbidden')
    if world:
        rebuild_error = 'neutral geometry differs from its canonical source before build'
        projection_error = 'neutral producer members differ from its validated compiled geometry'
        numerics = generic_geometry._neutral_numerics(geometry)
        generic_geometry.validate_neutral_world_numerics(numerics)
        render = generic_geometry._compile_generic_from_members
    else:
        rebuild_error = projection_error = 'multi-domain geometry differs from canonical source'
        numerics = generic_geometry._multi_numerics(geometry)
        generic_geometry.validate_neutral_multi_domain_numerics(numerics)
        render = generic_geometry._compile_multi_from_members

    snapshot = geometry['source_snapshot']
    source = copy.deepcopy(snapshot)
    initial_members = assembly_geometry_members(source)
    rebuilt = render(source, numerics=numerics, members=initial_members)
    # Preserve when each representation refuses an invalid first rebuild.
    if world and rebuilt != compiled:
        raise ValueError(rebuild_error)
    members = list(assembly_geometry_members(copy.deepcopy(snapshot)))
    if rebuilt != compiled:
        raise ValueError(rebuild_error)
    if render(copy.deepcopy(snapshot), numerics=numerics, members=copy.deepcopy(members)) != compiled:
        raise ValueError(projection_error)
    return replace(compiled, frontend_geometry=dict(copy.deepcopy(geometry),
        producer_validated_members=dict(schema_version=1, members=members)))


def multi_domain_source_paths(compiled):
    """Resolve the canonical projection and registered-provider source closure."""
    from msplatform.execution.inputs import resolve_python_module_sources
    from msplatform.components.registry import component_descriptor
    from msplatform.adapters.cadquery import geometry as cadquery_geometry
    from msplatform.components import cad_geometry, geometry_members, shape_query, registry
    from msplatform.assembly import factory, resolve_assembly
    from msplatform.adapters.simion import generic_geometry
    from msplatform.adapters.simion import assembly_geometry
    from msplatform.adapters.simion import gem_primitives
    from msplatform.applications import simion_operations
    modules=(cadquery_geometry,cad_geometry,geometry_members,shape_query,registry,factory,resolve_assembly,generic_geometry,assembly_geometry,gem_primitives,simion_operations)
    paths={module.__name__:Path(module.__file__).resolve(strict=True) for module in modules}
    plan=compiled.frontend_geometry['source_snapshot']['composition_plan']
    for name in plan['scope']['instance_ids']:
        descriptor=component_descriptor(plan['components'][name]['component_id'])
        paths.update(resolve_python_module_sources(descriptor.source_closure))
    return paths



def _execute_geometry_with_provider_sources(session, *, compiled, provider_source_records, **kwargs):
    """Freeze the admitted provider closure before the technical geometry action."""
    from msplatform.adapters.simion.geometry_execution import execute_geometry
    from msplatform.io.manifest_records import freeze_file
    from msplatform.io.manifest_records import file_record, guarded_input_records, verify_record

    expected = multi_domain_source_paths(compiled)
    if not isinstance(provider_source_records, Mapping) or set(provider_source_records) != set(expected):
        raise ValueError('multi-domain provider source closure differs')
    frozen_dir = session.input_dir / 'native_sources'
    bindings = {}
    for name, path in expected.items():
        original = dict(provider_source_records[name])
        verify_record('multi-domain provider source', original)
        if Path(original['path']).resolve() != path.resolve():
            raise ValueError('multi-domain provider source path differs')
        target = frozen_dir / ('provider_' + name.replace('.', '_') + '.py')
        if not session.canonical_path(target).is_relative_to(session.artifact_run_dir):
            raise ValueError('provider source destination escapes its admitted run')
        session.declare_file(target, 'required_evidence')
        if target.exists():
            raise FileExistsError('multi-domain provider source destination exists')
        target.parent.mkdir(parents=True, exist_ok=True)
        freeze_file(path, target)
        copied = file_record(session.canonical_path(target), 'required_evidence')
        session.add_input('provider_source_' + name, copied)
        if any(original[key] != copied[key] for key in ('bytes', 'sha256')):
            raise ValueError('multi-domain provider source copy differs')
        bindings[name] = (original, copied)
    records = [record for pair in bindings.values() for record in pair]
    with guarded_input_records(records):
        return execute_geometry(session, compiled=compiled, provider_source_records=bindings, **kwargs)


def _artifact_reference(value):
    from msplatform.results.artifacts import OpenedArtifact
    if isinstance(value, OpenedArtifact):
        reference = copy.deepcopy(value.reference)
        reference['manifest'] = dict(reference['manifest'], path=str(value.manifest_location))
        return reference
    return value


def _scalar_sources(selection):
    if not isinstance(selection, Mapping):
        return []
    result = []
    if 'geometry_artifact' in selection:
        result.append((_artifact_reference(selection['geometry_artifact']), 'geometry_artifact'))
    samples = selection.get('samples', {})
    levels = list(samples.values()) if isinstance(samples, Mapping) else []
    for window in selection.get('refinement_windows', []):
        if isinstance(window, Mapping) and isinstance(window.get('samples'), Mapping):
            levels.extend(window['samples'].values())
    for value in levels:
        reference = value.get('reference') if isinstance(value, Mapping) and 'reference' in value else value
        result.append((_artifact_reference(reference), 'scalar_field_samples'))
    return result


def _scalar_binding_sources(binding):
    if not isinstance(binding, Mapping):
        return []
    result = []
    if 'geometry_reference' in binding:
        result.append((binding['geometry_reference'], 'geometry_artifact'))
    bases = binding.get('bases', {})
    for base in bases.values() if isinstance(bases, Mapping) else ():
        if not isinstance(base, Mapping):
            continue
        for level in (base, *base.get('refinement_windows', [])):
            if not isinstance(level, Mapping):
                continue
            if level.get('reference') is not None:
                result.append((level['reference'], 'scalar_field_samples'))
            if level.get('field_solution_reference') is not None:
                result.append((level['field_solution_reference'], 'field_solution'))
            if level.get('original_samples_reference') is not None:
                result.append((level['original_samples_reference'], 'scalar_field_samples'))
    return result


@contextmanager
def _native_store_scope(context, artifact_store, *, task_key, budget, sources=(), records=(), recovery=None, admitted=None):
    """Hold original sources; return any requested views only for this live scope."""
    from contextlib import ExitStack, nullcontext
    from msplatform.applications.simion_source_admission import guard_simion_native_source
    from msplatform.results.simion_tracing_units import select_tracing_recovery_records
    from msplatform.execution.native_source_guard import guard_tracing_recovery
    from msplatform.execution.owner import current_managed_native_store, standalone_native_store
    from msplatform.io.file_identity import guarded_file_identity

    parent = current_managed_native_store()
    if artifact_store is None and parent is None:
        raise ContractError('SIMION operation requires an explicit ArtifactStore or protected parent scope')
    store = artifact_store if artifact_store is not None else parent['store']
    if parent is not None and parent['store'] is not store:
        raise ContractError('SIMION operation must use the parent Store')
    with ExitStack() as stack:
        assets = set()
        for reference, kind in sources:
            protected = stack.enter_context(guard_simion_native_source(_artifact_reference(reference), expected_kind=kind,
                expected_artifact_root=context.workspace / 'artifacts', artifact_store=store, asset_ids=assets))
            if admitted is not None:
                admitted.append(protected)
        for record in records:
            stack.enter_context(guarded_file_identity(Path(record['path']), expected_bytes=record['bytes'],
                expected_sha256=record['sha256']))
        if recovery is not None:
            stack.enter_context(guard_tracing_recovery(store, recovery,
                raw_root=context.workspace / 'artifacts', asset_ids=assets, source_guard=guard_simion_native_source,
                recovery_reader=select_tracing_recovery_records))
        scope = (standalone_native_store(store, task_key=task_key, budget=budget,
                    required_assets=tuple(sorted(assets))) if parent is None else nullcontext())
        with scope:
            yield store


def build_geometry(compiled: CompiledSimionGeometry | Mapping[str, Any], *, context: ExecutionContext,
                   artifact_store=None) -> OpenedArtifact:
    """Materialize actual unsolved geometry through the one public execution owner.

    Engineering limits and retention are explicit in context.stage_policy_path.
    Native reopen/relocation qualifications remain separate recorded facts.
    """
    from dataclasses import asdict
    from datetime import datetime
    from functools import partial
    from uuid import uuid4
    from msplatform.adapters.simion.geometry_execution import (
        execute_assembly_background_geometry, execute_assembly_local_geometry, execute_geometry,
    )
    from msplatform.adapters.simion.geometry_plan import geometry_plan_source_paths, plan_geometry_build
    from msplatform.adapters.simion.native_plans import (
        plan_assembly_background_geometry, plan_assembly_local_geometry,
    )
    from msplatform.adapters.simion.resources import structural_seed_path
    from msplatform.adapters.simion import native_completion
    from msplatform.io.manifest_records import file_record
    from msplatform.execution.owner import current_managed_native_store, run_managed_stage
    from msplatform.execution.stage_policy import read_stage_policy

    from msplatform.applications.assembly_fields import (
        validate_assembly_background_geometry, validate_assembly_local_geometry,
    )

    assembly_projections = {
        'simion_assembly_background_field_geometry': (validate_assembly_background_geometry,
            plan_assembly_background_geometry, execute_assembly_background_geometry),
        'simion_assembly_local_field_geometry': (validate_assembly_local_geometry,
            plan_assembly_local_geometry, execute_assembly_local_geometry),
    }
    projection = assembly_projections.get(compiled.get('role')) if isinstance(compiled, Mapping) else None
    if projection is None and not isinstance(compiled, CompiledSimionGeometry):
        raise ContractError("build_geometry requires compiled SIMION geometry")
    require_current_composition(compiled if projection else compiled.frontend_geometry)
    if context is None or "simion" not in context.tools or not context.tools["simion"].is_file():
        raise ContractError("build_geometry requires an explicit available SIMION executable")
    stage, authority = read_stage_policy(context, "build_geometry", required_roles=("solver_native_binary",))
    runtime = stage.get("runtime", {})
    if (set(runtime) - {"simion_allow_asynchronous_io"}
            or ("simion_allow_asynchronous_io" in runtime
                and type(runtime["simion_allow_asynchronous_io"]) is not bool)):
        raise ContractError("SIMION geometry runtime only accepts explicit boolean simion_allow_asynchronous_io")
    provider_sources, planner_sources = {}, {}
    snapshot_sources = []
    if projection or compiled.frontend_geometry.get("role") == "simion_neutral_world_collision_geometry":
        from msplatform.assembly import factory, resolve_assembly
        snapshot_sources = [file_record(Path(module.__file__), "required_evidence")
                            for module in (factory, resolve_assembly)]
    surface_validator = None
    # Only derive path-independent action names/relative file lengths here.
    # The owner alone creates the actual run and its existing ASCII projection.
    planning_root = context.execution_root / "geometry-plan"
    if projection:
        compiled_payload = copy.deepcopy(dict(compiled))
        validate, planner, executor = projection
        validate(compiled_payload)
        plan = planner(compiled_payload, run_directory=planning_root)
        execution_inputs = {'compiled': compiled_payload}
    else:
        snapshot = CompiledSimionGeometry(**asdict(compiled))
        if snapshot.frontend_geometry.get('role') == 'simion_neutral_multi_domain_collision_geometry':
            from msplatform.io.manifest_records import verify_record
            provider_sources = {name: file_record(path, 'required_evidence')
                                for name, path in multi_domain_source_paths(snapshot).items()}
            snapshot = _seal_neutral_geometry_for_publication(snapshot)
            for record in provider_sources.values():
                verify_record('multi-domain source after admission', record)
        if snapshot.frontend_geometry.get("role") == "simion_neutral_world_collision_geometry":
            snapshot = _seal_neutral_geometry_for_publication(snapshot)
        frontend = snapshot.frontend_geometry
        count = (len(snapshot.frontend_gems) if frontend.get("role") in {"simion_independent_rf_geometry", "simion_independent_oa_geometry", "simion_rf_ip_geometry", "simion_oa_mr_complete_geometry", "simion_ip_mr_complete_geometry", "simion_rf_oa_geometry", "simion_neutral_world_collision_geometry", "simion_neutral_multi_domain_collision_geometry"}
                 else 4 + int("entrance_refinement" in frontend["numerical_domains"]))
        seed = file_record(structural_seed_path(count), "required_evidence")
        planner_sources = {name: file_record(path, "required_evidence")
                           for name, path in geometry_plan_source_paths().items()}
        canonical_layout = admit_published_neutral_layout(snapshot)
        plan = plan_geometry_build(snapshot, run_directory=planning_root, seed_record=seed,
            native_path_resource=planning_root / "inputs/native_sources/native_run_path.lua",
            canonical_neutral_layout=canonical_layout)
        executor = (_execute_geometry_with_provider_sources
                    if snapshot.frontend_geometry.get("role") == "simion_neutral_multi_domain_collision_geometry"
                    else execute_geometry)
        compiled_payload = asdict(snapshot)
        mirror_oa = (frontend.get("role") == "simion_independent_oa_geometry"
                     and any(row.get("symmetry") == "mirror_x" and row.get("surface") == "none"
                             for row in frontend.get("numerical_domains", {}).values()))
        if (frontend.get("role") in {"simion_ip_mr_complete_geometry", "simion_neutral_world_collision_geometry",
                                     "simion_neutral_multi_domain_collision_geometry"} or mirror_oa):
            from msplatform.adapters.simion import native_surface_state
            surface_validator = file_record(Path(native_surface_state.__file__).resolve(), "required_evidence")
        execution_inputs = dict(compiled=snapshot, seed_record=seed, surface_validator_record=surface_validator,
                                provider_source_records=provider_sources, planner_source_records=planner_sources,
                                canonical_neutral_layout=canonical_layout)
    ids = tuple(row["operation_id"] for row in plan.operations)
    source = file_record(Path(executor.__code__.co_filename).resolve(), "required_evidence")
    if artifact_store is None and current_managed_native_store() is None:
        raise ContractError("build_geometry requires an ArtifactStore or managed native Store scope")
    result = run_managed_stage(context, descriptor=dict(project="instrument_assembly", mode="geometry_only", software=["SIMION"]),
        run_id=datetime.now().strftime("%Y%m%d_%H%M%S") + "__build__simion__geometry-" + uuid4().hex[:12],
        payload=dict(action="build_geometry", compiled_geometry=compiled_payload, stage_policy=stage),
        committed_new_bytes=stage["limits"]["transient_run_directory_bytes"],
        commitment_inputs=[authority, *([surface_validator] if surface_validator else []),
                           *provider_sources.values(), *planner_sources.values(), *snapshot_sources],
        retention=stage["artifact_retention"],
        expected_operation_ids=ids,
        operation_dependencies={name: [ids[index-1]] for index, name in enumerate(ids) if index},
        action=partial(executor, limits=stage["limits"], allow_asynchronous_io=runtime.get("simion_allow_asynchronous_io"),
                       **execution_inputs),
        action_record=source,
        expected_relative_paths=[str(Path(path).relative_to(planning_root)) for path in (*plan.declared_outputs, *(row["optional_surface"] for row in plan.operations if "optional_surface" in row))],
        use_short_execution_path=True, completion_api=lambda: native_completion,
        **({"artifact_store": artifact_store} if artifact_store is not None else {}))
    return artifact_reader.open_artifact({"manifest": result["manifest"], "product_id": "geometry"}, expected_kind="geometry_artifact")


def prepare_model(geometry: OpenedArtifact | Mapping[str, Any], *, drive: Mapping[str, Any],
                  physics: Mapping[str, Any], context: ExecutionContext, artifact_store=None) -> OpenedArtifact:
    """Publish a driven, unsolved model from explicit geometry and clock authority.

    Scientific group defaults are expanded from the same providers. The clock
    authority is an explicit versioned example resource or contract record plus
    data_root; it is never discovered from context or a prior run.
    """
    from datetime import datetime
    from functools import partial
    import json
    from uuid import uuid4
    from msplatform.adapters.simion.model_types import CompiledSimionGeometry
    from msplatform.applications.prepared_model_admission import (
        _rf_groups, project_admitted_resolved_drive, compile_admitted_prepared_model,
    )
    from msplatform.applications.simion_model_execution import execute_model
    from msplatform.adapters.simion.resources import structural_seed_path
    from msplatform.adapters.simion import native_completion
    from msplatform.results.artifacts import OpenedArtifact
    from msplatform.io.clock_authority import validate_clock_authority
    from msplatform.io.manifest_records import file_record, verify_record
    from msplatform.execution.owner import run_managed_stage
    from msplatform.execution.payload_inputs import materialize_payloads
    from msplatform.execution.stage_policy import read_stage_policy

    if not isinstance(drive, Mapping):
        raise ContractError("model drive must be an explicit mapping")
    if "simion" not in context.tools or not context.tools["simion"].is_file():
        raise ContractError("prepare_model requires an explicit available SIMION executable")
    source = artifact_reader.open_artifact(geometry.reference if isinstance(geometry, OpenedArtifact) else geometry,
                           expected_kind="geometry_artifact")
    if source.metadata.get('raw_purpose') in {'field_constraints_not_collision', 'exact_local_field_geometry'}:
        raise ContractError('Assembly field geometry cannot prepare a standalone collision workbench')
    stage, policy_record = read_stage_policy(context, "prepare_model", required_roles=("solver_native_binary",))
    runtime = stage.get("runtime", {})
    if (set(runtime) - {"simion_allow_asynchronous_io"}
            or ("simion_allow_asynchronous_io" in runtime and type(runtime["simion_allow_asynchronous_io"]) is not bool)):
        raise ContractError("SIMION model runtime only accepts explicit boolean simion_allow_asynchronous_io")
    values = json.loads(source.data_path("compiled_geometry").read_text(encoding="utf-8-sig"))
    values["downstream_specs"] = tuple(values["downstream_specs"])
    compiled = CompiledSimionGeometry(**values)
    require_current_composition(compiled.frontend_geometry)
    if compiled.frontend_geometry.get("role") == "simion_rf_oa_geometry":
        raise ContractError("joint geometry has no supported prepared model yet")
    joint_oa_mr = compiled.frontend_geometry.get("role") == "simion_oa_mr_complete_geometry"
    joint_ip = compiled.frontend_geometry.get("role") == "simion_rf_ip_geometry"
    joint_ip_mr = compiled.frontend_geometry.get("role") == "simion_ip_mr_complete_geometry"
    ip_mr_has_rf = joint_ip_mr and any(row["component_id"] == "rf_multipole_ion_optics"
        for name, row in compiled.frontend_geometry["composition_plan"]["components"].items()
        if name in compiled.frontend_geometry["composition_plan"]["scope"]["instance_ids"])
    static_world = compiled.frontend_geometry.get("role") in {"simion_neutral_world_collision_geometry", "simion_neutral_multi_domain_collision_geometry"}
    if static_world and 'producer_validated_members' not in compiled.frontend_geometry:
        raise ContractError('prepare_model requires the producer-validated member projection from build_geometry')
    independent_rf = compiled.frontend_geometry.get("role") == "simion_independent_rf_geometry"
    independent_oa = compiled.frontend_geometry.get("role") == "simion_independent_oa_geometry"
    split_oa_tof = compiled.frontend_geometry.get("role") == "simion_split_oa_tof_geometry"
    independent_component = independent_rf or independent_oa or joint_ip or joint_oa_mr or joint_ip_mr or static_world
    required = {"clock", "clock_authority"} | ({"oa_groups", "mr_authority", "pulse"} if joint_oa_mr else set()) | ({"groups"} if independent_oa or split_oa_tof or joint_ip or ip_mr_has_rf or static_world else set()) | ({"ip_schedule"} if joint_ip or joint_ip_mr else set()) | ({"mr_authority"} if joint_ip_mr else set()) | (set() if independent_component else {"pulse"})
    if (not required <= drive.keys() or set(drive) - required - (set() if joint_oa_mr or joint_ip_mr else {"groups"}) - ({"pulse", "ip_schedule", "ip_schedules"} if static_world else {"pulse"} if independent_oa else set())
            or not isinstance(drive["clock"], Mapping)
            or set(drive["clock"]) != {"phase_reference_instrument_time_us"}):
        raise ContractError("model drive requires its actual clock/groups and declared pulse contract")
    authority = drive["clock_authority"]
    if isinstance(authority, Mapping) and set(authority) == {"example_resource"}:
        from importlib.resources import files
        if authority["example_resource"] != "instrument_clock_authority_v1.json":
            raise ContractError("unknown versioned example clock authority")
        data_root = Path(str(files("msplatform.examples")))
        contract_record = file_record(data_root / authority["example_resource"], "required_evidence")
    elif isinstance(authority, Mapping) and set(authority) == {"contract", "data_root"}:
        data_root = Path(authority["data_root"])
        contract_record = dict(authority["contract"])
        if not data_root.is_absolute():
            raise ContractError("clock authority data_root must be explicit and absolute")
    else:
        raise ContractError("clock authority requires example_resource or explicit contract record and data_root")
    verify_record("model clock authority", contract_record)
    contract_path = Path(contract_record["path"])
    validation = validate_clock_authority(contract_path, data_root)
    contract = json.loads(contract_path.read_text(encoding="utf-8-sig"))
    epoch_record = file_record((data_root / contract["authority"]["path"]).resolve(), "required_evidence")
    clock_reference = dict(contract=contract_record, authority=epoch_record, data_root=str(data_root))
    if joint_ip or joint_ip_mr or (static_world and ("ip_schedule" in drive or "ip_schedules" in drive)):
        from msplatform.components.ion_processor.timing import require_zero_schedule_epoch
        epoch = json.loads((data_root / contract["authority"]["path"]).read_text(encoding="utf-8-sig"))
        try:
            require_zero_schedule_epoch(epoch.get("instrument_time_us"))
        except ValueError as exc:
            raise ContractError(str(exc)) from exc
    geometry_plan = (compiled.frontend_geometry['source_snapshot']['composition_plan'] if static_world else compiled.frontend_geometry['composition_plan'])
    selected = geometry_plan['scope']['instance_ids']
    components = {name: compiled.components_resolved[name] for name in selected}
    clock = dict(clock_epoch_id=validation["clock_epoch_id"], authority_sha256=validation["authority_sha256"],
                 **dict(drive["clock"]))
    if joint_oa_mr:
        expanded = dict(oa_groups=copy.deepcopy(drive["oa_groups"]),
            mr_authority=copy.deepcopy(drive["mr_authority"]), pulse=copy.deepcopy(drive["pulse"]), clock=clock)
    elif joint_ip_mr:
        expanded = dict(clock=clock, ip_schedule=copy.deepcopy(drive["ip_schedule"]),
            mr_authority=copy.deepcopy(drive["mr_authority"]),
            **({"groups": copy.deepcopy(drive["groups"])} if ip_mr_has_rf else {}))
    elif joint_ip:
        expanded = dict(groups=copy.deepcopy(drive["groups"]), clock=clock,
            ip_schedule=copy.deepcopy(drive["ip_schedule"]))
    elif split_oa_tof:
        expanded = dict(groups=copy.deepcopy(drive["groups"]), pulse=copy.deepcopy(drive["pulse"]), clock=clock)
    elif independent_oa or static_world:
        expanded = dict(groups=copy.deepcopy(drive["groups"]), clock=clock,
            **({"pulse": copy.deepcopy(drive["pulse"])} if "pulse" in drive else {}),
            **({"ip_schedule": copy.deepcopy(drive["ip_schedule"])} if static_world and "ip_schedule" in drive else {}),
            **({"ip_schedules": copy.deepcopy(drive["ip_schedules"])} if static_world and "ip_schedules" in drive else {}))
    elif independent_rf:
        # These are candidate author values; compile_prepared_model below performs
        # the sole geometry/provider admission before using or publishing them.
        if "groups" in drive:
            groups = copy.deepcopy(drive["groups"])
        else:
            groups = _rf_groups(compiled, components, selected)
        expanded = dict(groups=groups, clock=clock)
    else:
        expanded = project_admitted_resolved_drive(compiled, components, clock=clock, pulse=drive["pulse"])
    if "groups" in drive:
        expanded["groups"] = copy.deepcopy(drive["groups"])
    if static_world:
        if (source.producer.get('status') != 'success' or source.producer.get('mode') != 'geometry_only'
                or source.producer.get('project') != 'instrument_assembly'
                or source.metadata.get('backend') != 'simion'
                or source.metadata.get('geometry_materialized') is not True
                or source.metadata.get('field_status') != 'not_solved'
                or source.metadata.get('source_status') != 'not_requested'):
            raise ContractError('neutral producer projection requires a successful published geometry owner')
        from msplatform.applications.prepared_model_admission import compile_admitted_published_neutral_model
        model = compile_admitted_published_neutral_model(compiled, components, drive=expanded, physics=physics,
            canonical_neutral_layout=admit_published_neutral_layout(compiled))
    else:
        model = compile_admitted_prepared_model(compiled, components, drive=expanded, physics=physics, split_facts=split_geometry_facts_if_selected(dict(composition_plan=compiled.frontend_geometry.get("composition_plan", {}), components_resolved=components)))
    model_admission_sources = []
    neutral_schedule = static_world and bool({'ip_schedule', 'ip_schedules'} & expanded.keys())
    split_model = compiled.frontend_geometry.get('role') == 'simion_split_oa_tof_geometry'
    if split_model or independent_oa or independent_rf or joint_oa_mr or joint_ip_mr or neutral_schedule:
        package = Path(__file__).resolve().parents[1]
        model_sources = [package/'applications/prepared_model_admission.py',
                         package/'adapters/simion/prepared_model.py']
        if split_model:
            model_sources.extend(package / name for name in (
                'components/orthogonal_accelerator/drive.py', 'components/rf_multipole/drive.py'))
        if independent_oa or independent_rf:
            model_sources.append(package/'adapters/simion'/('oa_compiler.py' if independent_oa else 'rf_compiler.py'))
        if joint_oa_mr or joint_ip_mr:
            model_sources.append(package/'assembly/models/oa_mr.py')
        if joint_ip_mr or neutral_schedule:
            model_sources.append(package/'components/ion_processor/timing.py')
        model_admission_sources = [file_record(path, 'required_evidence') for path in model_sources]
    model_provider_sources={}
    if compiled.frontend_geometry.get('role') == 'simion_neutral_multi_domain_collision_geometry':
        model_provider_sources={name:file_record(path,'required_evidence') for name,path in multi_domain_source_paths(compiled).items()}
    seed = file_record(structural_seed_path(len(compiled.frontend_gems) if independent_component else 4 + int(
        "entrance_refinement" in compiled.frontend_geometry["numerical_domains"])), "required_evidence")
    ids = ("materialize_geometry", "build_model", "verify_model")
    with _native_store_scope(context, artifact_store, task_key='standalone-simion-model',
            budget=stage['limits']['transient_run_directory_bytes'], sources=((source, 'geometry_artifact'),),
            records=(contract_record, epoch_record)) as store:
        result = run_managed_stage(context,
            descriptor=dict(project="instrument_assembly", mode="prepared_model", software=["SIMION"]),
            run_id=datetime.now().strftime("%Y%m%d_%H%M%S") + "__build__simion__model-" + uuid4().hex[:12],
            payload=dict(action="prepare_model", geometry=source.reference, model=model.document,
                         clock_authority=clock_reference, stage_policy=stage),
            committed_new_bytes=stage["limits"]["transient_run_directory_bytes"],
            commitment_inputs=[policy_record, contract_record, epoch_record, *model_admission_sources,
                *model_provider_sources.values()], retention=stage["artifact_retention"],
            expected_operation_ids=ids,
            operation_dependencies={name: [ids[index-1]] for index, name in enumerate(ids) if index},
            action=partial(execute_model, model=model, geometry_reference=source.reference, seed_record=seed,
                limits=stage["limits"], clock_authority_reference=clock_reference,
                materialize_geometry=partial(materialize_payloads, limits=stage["limits"]),
                materializer_record=file_record(Path(materialize_payloads.__code__.co_filename).resolve(), "required_evidence"),
                allow_asynchronous_io=runtime.get("simion_allow_asynchronous_io"), provider_source_records=model_provider_sources),
            action_record=file_record(Path(execute_model.__code__.co_filename).resolve(), "required_evidence"),
            source_references=[{"manifest_record": source.reference["manifest"]}],
            use_short_execution_path=True, completion_api=lambda: native_completion, artifact_store=store)
    return artifact_reader.open_artifact({"manifest": result["manifest"], "product_id": "model"}, expected_kind="prepared_model")


def solve_fields(model: OpenedArtifact | Mapping[str, Any], *, numerics: Mapping[str, Any],
                 context: ExecutionContext,
                 reuse_fields: OpenedArtifact | Mapping[str, Any] | None = None,
                 scalar_field_basis: Mapping[str, Any] | None = None,
                 reuse_collision_geometry: OpenedArtifact | Mapping[str, Any] | None = None,
                 compensated_basis: Mapping[str, Any] | None = None,
                 artifact_store=None) -> OpenedArtifact:
    """Solve with explicitly guarded, authenticated optional response rebias."""
    if compensated_basis is None:
        return _solve_fields(model, numerics=numerics, context=context, reuse_fields=reuse_fields,
            scalar_field_basis=scalar_field_basis, reuse_collision_geometry=reuse_collision_geometry,
            artifact_store=artifact_store)
    if (not isinstance(compensated_basis, Mapping) or set(compensated_basis) != {'reference', 'fit', 'regularization'}
            or reuse_fields is not None or scalar_field_basis is not None or reuse_collision_geometry is not None):
        raise ContractError('compensated basis requires an explicit reference, fit and regularization without other reuse')
    from contextlib import ExitStack
    from msplatform.applications.simion_source_admission import guard_simion_native_source
    from msplatform.execution.owner import current_managed_native_store
    from msplatform.results.artifacts import OpenedArtifact
    parent = current_managed_native_store()
    if parent is None:
        if artifact_store is None:
            raise ContractError('compensated fields require an explicit ArtifactStore or managed native Store scope')
        return _solve_fields(model, numerics=numerics, context=context, compensated_basis=compensated_basis,
            artifact_store=artifact_store)
    store = parent['store'] if artifact_store is None else artifact_store
    if parent['store'] is not store:
        raise ContractError('compensated fields must use the parent Store')
    reference = model.reference if isinstance(model, OpenedArtifact) else model
    original = compensated_basis['reference']
    if isinstance(original, OpenedArtifact):
        original = original.reference
    basis = dict(compensated_basis, reference=copy.deepcopy(original))
    root = context.workspace / 'artifacts'
    with ExitStack() as stack:
        protected_model = stack.enter_context(guard_simion_native_source(reference, expected_kind='prepared_model',
            expected_artifact_root=root, artifact_store=store))
        stack.enter_context(guard_simion_native_source(original, expected_kind='field_bundle',
            expected_artifact_root=root, artifact_store=store))
        return _solve_fields(protected_model, numerics=numerics, context=context, compensated_basis=basis,
            artifact_store=store)


def solve_assembly_background(geometry: OpenedArtifact | Mapping[str, Any], *, request: NativeTraceRequest,
                              context: ExecutionContext, artifact_store=None, response_groups=None) -> OpenedArtifact:
    """Solve field-only OFF/ON or explicit unit-drive workpoints through the normal owner."""
    from msplatform.applications.assembly_fields import compile_simion_assembly_background

    compiled = compile_simion_assembly_background(request)
    return _solve_assembly_workpoints(geometry, request=request, compiled=compiled, context=context,
                                      artifact_store=artifact_store, response_groups=response_groups)


def solve_assembly_local(geometry: OpenedArtifact | Mapping[str, Any], *, request: NativeTraceRequest,
                         instance_id: str, background: OpenedArtifact | Mapping[str, Any],
                         context: ExecutionContext, artifact_store=None, response_groups=None) -> OpenedArtifact:
    """Re-solve the selected component grid with its same-condition Assembly boundary."""
    from msplatform.applications.assembly_fields import _compile_simion_local_geometry, compile_simion_assembly_background

    parent_compiled = compile_simion_assembly_background(request)
    compiled = _compile_simion_local_geometry(parent_compiled, request.to_dict()['numerics']['geometry'], instance_id)
    return _solve_assembly_workpoints(geometry, request=request, compiled=compiled, context=context,
        artifact_store=artifact_store, background=background, parent_compiled=parent_compiled,
        response_groups=response_groups)


def _assembly_workpoint_voltages(groups, mapping, response_groups=None):
    if response_groups is not None:
        voltages = {'bias': {}, **{name: {} for name in response_groups}}
        for row in mapping:
            key = row['instance_id'], row['electrode_group_id']
            drive = groups[key[0]][key[1]]
            native_id = row['native_id']
            voltages['bias'][native_id] = drive['voltage_v'] if drive['kind'] == 'static' else 0.0
            for name, target in response_groups.items():
                voltages[name][native_id] = float(key == target)
        return voltages

    voltages = {'off': {}, 'on': {}}
    for row in mapping:
        drive = groups[row['instance_id']][row['electrode_group_id']]
        if drive['kind'] == 'static':
            off = on = drive['voltage_v']
        elif drive['kind'] == 'pulse':
            off, on = drive['off_voltage_v'], drive['on_voltage_v']
        else:
            raise ContractError('Assembly workpoints require static or finite pulse electrodes')
        voltages['off'][row['native_id']] = off
        voltages['on'][row['native_id']] = on
    return voltages


def _solve_assembly_workpoints(geometry, *, request, compiled, context, artifact_store,
                              background=None, parent_compiled=None, response_groups=None):
    from datetime import datetime
    from uuid import uuid4
    from msplatform.adapters.simion import native_completion
    from msplatform.adapters.simion.field_worker import (
        plan_assembly_background_workpoints, run_assembly_background_workpoints,
    )
    from msplatform.adapters.simion.resources import native_resource_path
    from msplatform.execution.owner import run_managed_stage
    from msplatform.execution.stage_policy import read_stage_policy
    from msplatform.io.file_identity import canonical_json_sha256
    from msplatform.io.manifest_records import file_record
    from msplatform.io.strict_json import load_json_object

    inputs = request.to_dict()
    physical = inputs.get('physical_input')
    if physical is None:
        raise ContractError('Assembly background solve requires the frozen physical source')
    source = artifact_reader.open_artifact(_artifact_reference(geometry), expected_kind='geometry_artifact')
    role = 'background' if background is None else 'local'
    purpose = 'field_constraints_not_collision' if background is None else 'exact_local_field_geometry'
    if source.metadata.get('raw_purpose') != purpose:
        raise ContractError('Assembly workpoint solve requires its closed native geometry product')
    if 'simion' not in context.tools or not context.tools['simion'].is_file():
        raise ContractError('Assembly workpoints require an explicit available SIMION executable')
    stage, authority = read_stage_policy(context, 'solve_fields', required_roles=('solver_native_binary',))
    asynchronous = stage.get('runtime', {}).get('simion_allow_asynchronous_io')
    if (set(stage.get('runtime', {})) - {'simion_allow_asynchronous_io'}
            or ('simion_allow_asynchronous_io' in stage.get('runtime', {}) and type(asynchronous) is not bool)):
        raise ContractError('Assembly workpoint runtime only accepts a boolean SIMION I/O selection')
    convergence = inputs['numerics']['fields'].get(role + '_refine_convergence_v')
    if convergence is None:
        raise ContractError('Assembly workpoints require explicit Refine convergence')
    groups = inputs['drive']['groups']
    response_members = None
    if response_groups is not None:
        requested = tuple(response_groups)
        driven = {(instance, group) for instance, rows in groups.items()
                  for group, drive in rows.items() if drive['kind'] != 'static'}
        if (not requested or len(set(requested)) != len(requested) or set(requested) != driven
                or any(groups[instance][group]['kind'] != 'pulse' for instance, group in driven)):
            raise ContractError('Assembly response groups must name every independently driven pulse group exactly once')
        response_members = {f'response-{index:03d}': key
                            for index, key in enumerate(sorted(requested), 1)}
    rendered = compiled['rendered']
    voltages = _assembly_workpoint_voltages(groups, rendered['electrode_mapping'], response_members)
    if response_members is not None:
        native_ids = {(row['instance_id'], row['electrode_group_id']): row['native_id']
                      for row in rendered['electrode_mapping']}
        for obligation in ('same_static_voltage_overlaps', 'contact_obligations'):
            for row in rendered.get(obligation, ()):
                first, second = (native_ids[(row[side]['instance_id'], row[side]['electrode_group_id'])]
                                 for side in ('first', 'second'))
                if any(vector[first] != vector[second] for vector in voltages.values()):
                    raise ContractError('Assembly response cannot independently drive touching conductors')
    budget = stage['limits']['transient_run_directory_bytes']
    manifest = source.reference['manifest']
    sources = [(source, 'geometry_artifact')]
    if background is not None:
        parent = artifact_reader.open_artifact(_artifact_reference(background), expected_kind='field_bundle')
        sources.append((parent, 'field_bundle'))
    with _native_store_scope(context, artifact_store, task_key='simion-assembly-' + role, budget=budget,
                             sources=sources) as store:
        identity = canonical_json_sha256(compiled)
        if canonical_json_sha256(load_json_object(source.data_path('compiled_' + role))) != identity:
            raise ContractError('Assembly geometry differs from the frozen source and numerics')

        def data(name):
            return dict(source.data_records[name], path=str(source.data_locations[name]))

        surface = role + '_field.pa-surf'
        options = dict(raw_geometry_record=data(role + '_field.pa#'),
            projection_mask_record=data(role + '_projected_nodes.parquet'),
            native_surface_record=data(surface) if surface in source.data_records else None,
            source_identity={'physical_sha256': physical['sha256'], 'compiled_geometry_sha256': identity,
                             'geometry_manifest_sha256': manifest['sha256'],
                             **({'response_groups': {name: list(key) for name, key in response_members.items()}}
                                if response_members is not None else {})},
            origin_mm=compiled['rendered']['domain']['minimum_mm'], workpoint_voltages_v=voltages,
            operating_builder=native_resource_path('build_dirichlet_patch_operating_pa.lua'), convergence_v=convergence)
        authority_records = [authority, manifest]
        if background is not None:
            receipt = load_json_object(parent.data_path('workpoints'))
            parent_identity = receipt['identity']
            common = parent_identity['source_identity']
            expected = _assembly_workpoint_voltages(groups, parent_compiled['rendered']['electrode_mapping'], response_members)
            if (parent.metadata.get('scope') != 'assembly_background' or parent.metadata.get('collision_installation') != 'forbidden'
                    or parent.metadata.get('field_identity_sha256') != canonical_json_sha256(parent_identity)
                    or parent_identity['origin_mm'] != parent_compiled['rendered']['domain']['minimum_mm']
                    or common.get('response_groups') != options['source_identity'].get('response_groups')
                    or common['physical_sha256'] != physical['sha256']
                    or common['compiled_geometry_sha256'] != canonical_json_sha256(parent_compiled)
                    or parent_identity['native_voltages_v'] != {name: list(vector.values()) for name, vector in expected.items()}):
                raise ContractError('Assembly local parent field differs from the frozen physical source or workpoints')
            parent_records = {}
            for name in voltages:
                record = dict(parent.data_records[name], path=str(parent.data_locations[name]))
                parent_records[name] = {'record': record}
                if name + '_surface' in parent.data_records:
                    parent_records[name]['native_surface_record'] = dict(parent.data_records[name + '_surface'],
                        path=str(parent.data_locations[name + '_surface']))
            if response_members is not None and (
                    receipt.get('status') != 'success'
                    or receipt.get('identity_sha256') != parent.metadata['field_identity_sha256']
                    or receipt.get('field_only_workpoints') !=
                    [{'workpoint': name, **row} for name, row in parent_records.items()]):
                raise ContractError('Assembly response workpoint receipt differs from the admitted parent files')
            options.update(source_identity=common, parent_workpoints=parent_records,
                parent_source_identity=common, parent_origin_mm=parent_identity['origin_mm'])
            authority_records.append(parent.reference['manifest'])
        prototype = plan_assembly_background_workpoints(output_directory=context.execution_root / 'assembly-field-plan', **options)
        ids = tuple(operation['operation_id'] for operation in prototype['operations'])

        def execute(session):
            plan = plan_assembly_background_workpoints(output_directory=session.result_dir, **options)
            solved = run_assembly_background_workpoints(session, plan=plan, limits=stage['limits'],
                                                        allow_asynchronous_io=asynchronous)
            records = {'workpoints': file_record(session.canonical_path(plan['report_path']), 'required_evidence')}
            for row in solved['field_only_workpoints' if background is None else 'local_operating_workpoints']:
                records[row['workpoint']] = row['record']
                if 'native_surface_record' in row:
                    records[row['workpoint'] + '_surface'] = row['native_surface_record']
            paths = [record['path'] for record in records.values()]
            metadata = dict(backend='simion', scope='assembly_' + role, field_status='refined_without_cold_audit',
                            collision_installation='forbidden', field_identity_sha256=plan['identity_sha256'])
            return dict(status='success', summary=metadata, output_paths=paths, required_output_paths=paths,
                retention_preserve_paths=[], manifest_extra_fields={'products': {'fields': dict(schema_version=1,
                    kind='field_bundle', status='complete', metadata=metadata, data=records)}})

        result = run_managed_stage(context,
            descriptor=dict(project='instrument_assembly', mode='assembly_' + role, software=['SIMION']),
            run_id=datetime.now().strftime('%Y%m%d_%H%M%S') + '__sim__simion__' + role + '-' + uuid4().hex[:12],
            payload=dict(action='solve_assembly_' + role, identity=prototype['identity'], stage_policy=stage),
            committed_new_bytes=budget, commitment_inputs=authority_records, retention=stage['artifact_retention'],
            expected_operation_ids=ids, operation_dependencies={name: [previous] for previous, name in zip(ids, ids[1:])}, action=execute,
            action_record=file_record(Path(__file__).resolve(), 'required_evidence'),
            source_references=[{'manifest_record': record} for record in authority_records[1:]], use_short_execution_path=True,
            completion_api=lambda: native_completion, artifact_store=store)
    return artifact_reader.open_artifact({'manifest': result['manifest'], 'product_id': 'fields'}, expected_kind='field_bundle')


def validate_assembly_workpoint_sources(inputs, compiled, geometries, fields):
    """Verify selected, already guarded Assembly source pairs before consumption."""
    import re

    from msplatform.io.file_identity import canonical_json_sha256
    from msplatform.io.strict_json import load_json_object

    physical_sha = inputs['physical_input']['sha256']
    all_roles = ('background', 'oa', 'tof')
    complete = set(fields) == set(geometries) == set(all_roles)
    roles = (role for role in all_roles if role in fields)
    workpoints = {}
    def artifact_record(source, key):
        return dict(source.data_records[key], path=str(source.data_path(key)))
    for role in roles:
        geometry, field = geometries[role], fields[role]
        technical_role = 'background' if role == 'background' else 'local'
        expected_purpose = 'field_constraints_not_collision' if role == 'background' else 'exact_local_field_geometry'
        expected_boundary = 'native_zero_neumann' if role == 'background' else 'same_condition_parent_dirichlet'
        compiled_hash = canonical_json_sha256(compiled[role])
        rendered = compiled[role]['rendered']
        receipt = load_json_object(field.data_path('workpoints'))
        identity = receipt['identity']
        expected_voltages = _assembly_workpoint_voltages(inputs['drive']['groups'], rendered['electrode_mapping'])
        if (geometry.metadata.get('raw_purpose') != expected_purpose
                or canonical_json_sha256(load_json_object(geometry.data_path('compiled_' + technical_role))) != compiled_hash
                or field.metadata.get('scope') != 'assembly_' + technical_role
                or receipt.get('status') != 'success'
                or receipt.get('identity_sha256') != canonical_json_sha256(identity)
                or receipt['identity_sha256'] != field.metadata.get('field_identity_sha256')
                or identity['boundary_policy'] != expected_boundary
                or identity['refine_convergence_v'] != inputs['numerics']['fields'].get(technical_role + '_refine_convergence_v')
                or identity['origin_mm'] != rendered['domain']['minimum_mm']
                or identity['native_voltages_v'] != {name: list(vector.values()) for name, vector in expected_voltages.items()}
                or identity['sources']['raw_geometry'] != artifact_record(geometry, technical_role + '_field.pa#')
                or identity['sources']['projection_mask'] != artifact_record(geometry, technical_role + '_projected_nodes.parquet')):
            raise ContractError(f'{role} fields do not match the frozen Assembly geometry and workpoints')
        point_records = {name: {'record': artifact_record(field, name)} for name in ('off', 'on')}
        for name in ('off', 'on'):
            if name + '_surface' in field.data_records:
                point_records[name]['native_surface_record'] = artifact_record(field, name + '_surface')
        output_key = 'field_only_workpoints' if role == 'background' else 'local_operating_workpoints'
        if receipt[output_key] != [{'workpoint': name, **row} for name, row in point_records.items()]:
            raise ContractError(f'{role} workpoint receipt does not bind the published PA bytes')
        if role == 'background':
            parent = identity['source_identity']
            # A complete frozen field family can serve a different particle
            # cohort. A partial family still authorizes new solves only for its producer.
            producer_sha = parent.get('physical_sha256')
            if (not isinstance(producer_sha, str) or not re.fullmatch('[0-9a-fA-F]{64}', producer_sha)
                    or (not complete and producer_sha != physical_sha)
                    or parent.get('compiled_geometry_sha256') != compiled_hash
                    or parent.get('geometry_manifest_sha256') != geometry.reference['manifest']['sha256']):
                raise ContractError('Assembly background differs from the original frozen physical source')
        elif (identity.get('source_identity') != parent or identity.get('parent_source_identity') != parent
                or identity.get('parent_workpoints') != workpoints['background']['points']
                or identity.get('parent_origin_mm') != compiled['background']['rendered']['domain']['minimum_mm']):
            raise ContractError(f'{role} local solve is not bound to the selected background workpoints')
        workpoints[role] = dict(points=point_records, report=artifact_record(field, 'workpoints'),
            raw_definition=identity['sources']['raw_geometry'],
            witness=artifact_record(geometry, technical_role + '_surface.parquet'),
            surface_state=artifact_record(geometry, technical_role + '_surface_state.json'),
            projection_mask=artifact_record(geometry, technical_role + '_projected_nodes.parquet'),
            compiled_record=artifact_record(geometry, 'compiled_' + technical_role),
            off_voltages=expected_voltages['off'])
    return workpoints


def prepare_assembly_collision_carriers(*, compiled, workpoints, identity, geometry_sources, field_sources, context):
    """Produce a reusable geometry product under the existing native Store owner."""
    from datetime import datetime
    from functools import partial
    from uuid import uuid4
    from msplatform.adapters.simion import native_completion
    from msplatform.applications.simion_tracing_execution import execute_assembly_collision_carriers
    from msplatform.execution.owner import run_managed_stage
    from msplatform.execution.stage_policy import read_stage_policy
    from msplatform.io.manifest_records import file_record

    sources = ([(value, 'geometry_artifact') for value in geometry_sources.values()]
               + [(value, 'field_bundle') for value in field_sources.values()])
    manifests = [value.reference['manifest'] for value, _ in sources]
    stage, authority = read_stage_policy(context, 'trace', required_roles=('solver_native_binary',))
    budget = stage['limits']['transient_run_directory_bytes']
    ids = tuple('export_' + role + '_collision_carrier' for role in ('background', 'oa', 'tof'))
    with _native_store_scope(context, None, task_key='simion-assembly-collision-carriers',
                             budget=budget, sources=sources) as store:
        result = run_managed_stage(context,
            descriptor=dict(project='instrument_assembly', mode='collision_carriers', software=['SIMION']),
            run_id=datetime.now().strftime('%Y%m%d_%H%M%S') + '__build__simion__collision-' + uuid4().hex[:12],
            payload=dict(action='prepare_assembly_collision_carriers', carrier_identity=identity),
            committed_new_bytes=budget, commitment_inputs=[authority, *manifests],
            retention=stage['artifact_retention'], expected_operation_ids=ids,
            operation_dependencies={child: [parent] for parent, child in zip(ids, ids[1:], strict=False)},
            action=partial(execute_assembly_collision_carriers, compiled=compiled, workpoints=workpoints,
                identity=identity, limits=stage['limits'],
                allow_asynchronous_io=stage.get('runtime', {}).get('simion_allow_asynchronous_io')),
            action_record=file_record(Path(execute_assembly_collision_carriers.__code__.co_filename).resolve(), 'required_evidence'),
            source_references=[{'manifest_record': record} for record in manifests], use_short_execution_path=True,
            completion_api=lambda: native_completion, artifact_store=store)
    return artifact_reader.open_artifact({'manifest': result['manifest'], 'product_id': 'collision_carriers'},
                                         expected_kind='geometry_artifact')


def trace_assembly_pulse(request: NativeTraceRequest, particles, *, geometry_sources, field_sources, carriers,
                         propagation, observations, clock_records, context, artifact_store=None, selected_pilot=None,
                         parallel=False, dispatch_profiles=(), recovery_reference=None):
    """Trace original births through one authenticated three-domain SIMION Assembly."""
    from datetime import datetime
    from functools import partial
    from uuid import uuid4
    from msplatform.adapters.simion import native_completion
    from msplatform.adapters.simion.tracing_units import partition_tracing_units
    from msplatform.applications.tracing_recovery import inspect_tracing_recovery
    from msplatform.adapters.simion.model_execution import validate_model_clock
    from msplatform.applications.simion_tracing_plan import plan_assembly_pulse_trace
    from msplatform.applications.assembly_fields import _request_assembly, compile_simion_pulse_assembly
    from msplatform.applications.simion_tracing_execution import (
        adaptive_fly_prefix, assembly_collision_carrier_identity, assembly_fly_applicability, initial_fly_partition,
        execute_assembly_pulse, resolve_assembly_pulse_selection,
    )
    from msplatform.assembly.detector_surface import resolve_detector_surface
    from msplatform.execution.native_source_guard import registered_store_stage
    from msplatform.execution.owner import run_managed_stage
    from msplatform.execution.stage_policy import read_stage_policy
    from msplatform.io.file_identity import canonical_json_sha256
    from msplatform.io.manifest_records import file_record
    from msplatform.particle_release.realization import particle_document

    if parallel and recovery_reference is not None:
        raise ContractError('Assembly recovery must keep its recorded batch ranges')
    inputs = request.to_dict()
    drive = drive_with_frozen_clock(inputs)
    physical_sha = inputs['physical_input']['sha256']
    instrument = _request_assembly(inputs)
    layout = instrument.composition_plan
    roles = ('background', 'oa', 'tof')
    if set(geometry_sources) != set(roles) or set(field_sources) != set(roles):
        raise ContractError('Assembly pulse trace requires explicit background, OA and TOF geometry and fields')
    compiled, local_names = compile_simion_pulse_assembly(request)
    sources = ([(geometry_sources[role], 'geometry_artifact') for role in roles]
               + [(field_sources[role], 'field_bundle') for role in roles]
               + [(carriers, 'geometry_artifact')])
    if selected_pilot is not None:
        if 'assembly_pulse_pilot' in observations:
            raise ValueError('held-OFF and selected Assembly pulse modes are mutually exclusive')
        sources.append((selected_pilot, 'trajectory_result'))
    stage, authority = read_stage_policy(context, 'trace', required_roles=('solver_native_binary',))
    runtime = stage.get('runtime', {})
    asynchronous = runtime.get('simion_allow_asynchronous_io')
    if set(runtime) - {'simion_allow_asynchronous_io'} or ('simion_allow_asynchronous_io' in runtime and type(asynchronous) is not bool):
        raise ContractError('SIMION tracing runtime requires an explicit boolean I/O selection')
    if not context.tools['simion'].is_file():
        raise ContractError('Assembly pulse tracing requires the installed SIMION executable')
    clock_files = dict(contract=clock_records['clock_authority'], authority=clock_records['instrument_epoch'],
                       data_root=str(Path(clock_records['clock_authority']['path']).parent))
    budget = stage['limits']['transient_run_directory_bytes']
    admitted = []
    with _native_store_scope(context, artifact_store, task_key='simion-assembly-pulse-trace', budget=budget,
                             records=clock_records.values(), sources=sources, recovery=recovery_reference,
                             admitted=admitted) as store:
        geometries = dict(zip(roles, admitted[:3], strict=True))
        fields = dict(zip(roles, admitted[3:6], strict=True))
        source_manifests = [value.reference['manifest'] for value in admitted[:6]]
        carriers = admitted[6]
        selected_pilot = admitted[7] if selected_pilot is not None else None
        validate_model_clock({'drive': drive}, clock_files)
        workpoints = validate_assembly_workpoint_sources(inputs, compiled, geometries, fields)
        expected_members = set(roles) | {role + '_surface' for role in roles
            if 'native_surface_record' in workpoints[role]['points']['off']}
        if (carriers.product_id != 'collision_carriers' or set(carriers.data_records) != expected_members
                or carriers.metadata.get('identity') != assembly_collision_carrier_identity(
                    compiled, workpoints, executable=context.tools['simion'])):
            raise ContractError('collision carriers do not match the bound SIMION geometry and OFF fields')

        background = compiled['background']['rendered']
        detector = resolve_detector_surface(instrument, background['physical_members'])
        geometry = dict(role='simion_assembly_pulse_geometry', composition_plan=layout,
            native_frame_id=detector['frame_id'], detector_instance=3, birth_instance_id=local_names['oa'],
            detector_active_face=dict(instance_id=detector['instance_id'], surface_id=detector['surface_id'],
                native_frame_id=detector['frame_id'], native={key: detector[key] for key in ('center_mm', 'normal', 'radius_mm')}),
            ideal_surface_projections=[row for role in ('oa', 'tof') for row in compiled[role]['rendered']['ideal_surface_projection']])
        if 'assembly_pulse_pilot' in observations or selected_pilot is not None:
            oa = local_names['oa']
            geometry['pulse_capture'] = dict(
                bounds=instrument.components_resolved[oa]['first_gap_bounds_mm'],
                local_to_assembly=next(row['transform'] for row in layout['composition']['instances']
                                       if row['instance_id'] == oa))
        cohort = particle_document(particles)
        plan = plan_assembly_pulse_trace(particles=cohort, geometry=geometry, drive=drive,
            clock_records=clock_records, propagation=propagation, observations=observations,
            numerics=inputs['numerics']['tracing']['simion'])
        if 'pulse_capture' in geometry:
            plan['pulse_physical_identity'] = dict(physical_sha256=physical_sha, source_manifests=source_manifests.copy(),
                                                   cohort_sha256=canonical_json_sha256(cohort), clock=drive['clock'])
        if selected_pilot is not None:
            reference = selected_pilot.reference['manifest']
            if registered_store_stage(store, reference)[2][1] != 'ready':
                raise ValueError('selected Assembly pulse pilot is not a ready Store stage')
            selected = resolve_assembly_pulse_selection(selected_pilot, plan=plan, geometry=geometry)
            plan['pulse_selection_use'] = selected
            plan['flight']['pulse'] = selected['effective_pulse']
            source_manifests.append(reference)
        counts, initial_dispatch, recovery = (), None, None
        if parallel or recovery_reference is not None:
            if any(spec.get('schema_version') == 3 for spec in observations['plane_observations']):
                raise ContractError('parallel Assembly pulse tracing does not partition particle-specific plane observations')
            package_app = Path(__file__).parent
            identities = [*source_manifests, carriers.reference['manifest'], authority, *clock_records.values(),
                          file_record(context.tools['simion'], 'solver_native_binary'),
                          *(file_record(package_app / name, 'required_evidence') for name in
                            ('simion_tracing_execution.py', 'simion_tracing_plan.py', 'tracing_recovery.py'))]
            plan.update(propagation=propagation, assembly_recovery_identity=dict(
                physical=physical_sha, inputs=[record['sha256'] for record in identities],
                resources={name: row['sha256'] for name, row in inputs['resource_snapshots'].items()}))
            if recovery_reference is None:
                counts, initial_dispatch = initial_fly_partition(plan, assembly_fly_applicability(plan, physical_sha), dispatch_profiles)
                if counts:
                    plan.update(partition_tracing_units(plan, batch_counts=counts))
            else:
                plan.update(partition_tracing_units(plan))
                recovery = inspect_tracing_recovery(plan, recovery_reference, restore_partition=True)
                counts = recovery['batch_counts']
                if not counts:
                    raise ContractError('Assembly recovery requires a sealed multi-batch tracing index')
                plan.update(partition_tracing_units(plan, batch_counts=counts, reused_unit_keys=recovery['reused_unit_keys']))
                source_manifests.append(recovery_reference)
        ids, dependencies = adaptive_fly_prefix(plan, initial_dispatch)
        result = run_managed_stage(context,
            descriptor=dict(project='instrument_assembly', mode='assembly_pulse_tracing', software=['SIMION']),
            run_id=datetime.now().strftime('%Y%m%d_%H%M%S') + '__sim__simion__pulse-' + uuid4().hex[:12],
            payload=dict(action='trace_assembly_pulse', physical_sha256=physical_sha, source_manifests=source_manifests,
                         source_provenance=plan['source_provenance'], particle_rows=plan['rows'], stage_policy=stage,
                         **({'parallel': True, 'dispatch_profiles': list(dispatch_profiles)} if parallel else {}),
                         **({'initial_dispatch': initial_dispatch} if initial_dispatch is not None else
                            {'batch_counts': counts} if counts else {})),
            committed_new_bytes=budget, commitment_inputs=[
                authority, *source_manifests, carriers.reference['manifest'], *clock_records.values()],
            retention=stage['artifact_retention'], expected_operation_ids=ids,
            operation_dependencies=dependencies, adaptive_operations=initial_dispatch is not None,
            action=partial(execute_assembly_pulse, plan=plan, compiled=compiled, geometry=geometry,
                workpoints=workpoints, carriers=carriers, drive=drive, physical_sha=physical_sha,
                limits=stage['limits'], allow_asynchronous_io=asynchronous, dispatch_profiles=dispatch_profiles,
                initial_dispatch=initial_dispatch, recovery=recovery),
            action_record=file_record(Path(execute_assembly_pulse.__code__.co_filename).resolve(), 'required_evidence'),
            source_references=[{'manifest_record': record}
                               for record in (*source_manifests, carriers.reference['manifest'])],
            use_short_execution_path=True,
            completion_api=lambda: native_completion, artifact_store=store)
    return artifact_reader.open_artifact({'manifest': result['manifest'], 'product_id': 'trajectory'}, expected_kind='trajectory_result')


def _solve_fields(model: OpenedArtifact | Mapping[str, Any], *, numerics: Mapping[str, Any],
                  context: ExecutionContext,
                  reuse_fields: OpenedArtifact | Mapping[str, Any] | None = None,
                  scalar_field_basis: Mapping[str, Any] | None = None,
                  reuse_collision_geometry: OpenedArtifact | Mapping[str, Any] | None = None,
                  compensated_basis: Mapping[str, Any] | None = None,
                  artifact_store=None) -> OpenedArtifact:
    """Explicitly solve an unsolved model, without source sampling or flight.

    Optional reuse names one published field product, never a latest lookup.
    With an explicit sampled scalar basis, reuse_collision_geometry borrows only
    verified collision assets from their original producer. The new scalar basis
    is independently admitted and both producers remain protected; this is not
    reuse of the previous electric field or a native solve.
    The backend validates the actual spatial operator before reusing downstream
    data; the new field product retains the current model's drive and clock.
    """
    from datetime import datetime
    from functools import partial
    from uuid import uuid4
    from msplatform.applications.field_admission import load_field_model
    from msplatform.applications.assembly_fields import execute_fields
    from msplatform.adapters.simion.assembly_fields import plan_fields_execution
    from msplatform.adapters.simion import native_completion
    from msplatform.results.artifacts import OpenedArtifact
    from msplatform.io.manifest_records import file_record
    from msplatform.execution.owner import run_managed_stage
    from msplatform.execution.payload_inputs import materialize_payloads
    from msplatform.execution.stage_policy import read_stage_policy

    if not isinstance(numerics, Mapping):
        raise ContractError("solve_fields requires explicit field numerics")
    if reuse_collision_geometry is not None and scalar_field_basis is None:
        raise ContractError('collision geometry reuse requires an explicit sampled scalar basis')
    if "simion" not in context.tools or not context.tools["simion"].is_file():
        raise ContractError("solve_fields requires an explicit available SIMION executable")
    stage, policy_record = read_stage_policy(context, "solve_fields", required_roles=("solver_native_binary",))
    runtime = stage.get("runtime", {})
    if (set(runtime) - {"simion_allow_asynchronous_io"}
            or ("simion_allow_asynchronous_io" in runtime and type(runtime["simion_allow_asynchronous_io"]) is not bool)):
        raise ContractError("SIMION field runtime only accepts explicit boolean simion_allow_asynchronous_io")
    if scalar_field_basis is not None:
        # Representation is selected from the actual published model, never a provider name.
        from msplatform.adapters.simion.model_types import CompiledPreparedModel
        from msplatform.adapters.simion.prepared_model import require_prepared_model
        candidate = model if isinstance(model, OpenedArtifact) else artifact_reader.open_artifact(model, expected_kind='prepared_model')
        candidate_model = CompiledPreparedModel(candidate.data_path('compiled_model').read_text(encoding='utf8'))
        candidate_geometry = require_prepared_model(candidate_model)['geometry']['frontend_geometry']
        require_current_composition(candidate_geometry)
        if candidate_geometry.get('role') in {'simion_neutral_world_collision_geometry','simion_neutral_multi_domain_collision_geometry'}:
            _verify_neutral_geometry_for_native_use(candidate_model, candidate_geometry)
            from msplatform.applications.neutral_sampled_fields import prepare_neutral_sampled_inputs, execute_neutral_sampled_fields
            if reuse_fields is not None or reuse_collision_geometry is not None or numerics: raise ContractError('neutral sampled fields require explicit samples and empty field numerics')
            if not isinstance(scalar_field_basis, Mapping) or set(scalar_field_basis)-{'geometry_artifact','operator','samples','refinement_windows'} or not {'geometry_artifact','operator','samples'} <= set(scalar_field_basis):
                raise ContractError('neutral sampled fields require geometry, operator and explicit weighted samples')
            def ref(value):
                if not isinstance(value,OpenedArtifact):return copy.deepcopy(value)
                result=value.reference;result['manifest']=dict(result['manifest'],path=str(value.manifest_location));return result
            selection=copy.deepcopy(dict(scalar_field_basis));selection['geometry_artifact']=ref(scalar_field_basis['geometry_artifact'])
            for name,row in selection['samples'].items():row['reference']=ref(scalar_field_basis['samples'][name]['reference'])
            for window in selection.get('refinement_windows',[]):
                for name,value in window['samples'].items():window['samples'][name]=ref(value)
            selected_model=ref(model);planning_root=context.execution_root/'neutral-sampled-fields-plan'
            planned=prepare_neutral_sampled_inputs(selected_model,selection=selection,output_directory=planning_root/'simion/collision')
            from msplatform.adapters.simion.standalone_pa_composition import PaHeader
            geometry=planned['model'].document['geometry']['frontend_geometry'];tasks=planned['geometry_plan']['tasks']
            if geometry.get('role') == 'simion_neutral_multi_domain_collision_geometry':
                from msplatform.applications.neutral_sampled_fields import neutral_multi_background_grid
                background=neutral_multi_background_grid(planned['model'],planned['binding']); dims=background['dimensions']; pitch=background['pitch_mm']
                lower=PaHeader(-2,1,1.0,*dims,0,*pitch).file_bytes
                for task in tasks:
                    domain=geometry['domains'][task['role']];p=domain['pitch_mm']
                    lower+=PaHeader(-2,1,1.0,*domain['dimensions'],0,p,p,p).file_bytes
                    if 'fractional_surface' in task['source_records']:lower+=task['source_records']['fractional_surface']['bytes']
            else:
                dims=geometry['dimensions'];pitch=geometry['pitch_mm']
                lower=2*PaHeader(-2,1,1.0,*dims,0,pitch,pitch,pitch).file_bytes
                if 'fractional_surface' in tasks[0]['source_records']:lower+=tasks[0]['source_records']['fractional_surface']['bytes']
            limits=stage['limits']
            if limits['reserved_run_payload_bytes'] < lower or limits['transient_run_directory_bytes'] < lower:
                raise ContractError(f'neutral collision output lower bound {lower} bytes exceeds declared reservation or transient limit')
            ids=planned['expected_operation_ids'];relative=[str(path.relative_to(planning_root)) for task in tasks for path in (Path(task['output_path']),Path(task['output_path']).with_suffix('.pa-surf'))]+['simion/collision/background.pa','simion/collision/collision.iob','simion/collision/collision.fly2']
            with _native_store_scope(context, artifact_store, task_key='standalone-neutral-sampled-fields',
                    budget=limits['transient_run_directory_bytes'],
                    sources=[(selected_model, 'prepared_model'), *_scalar_sources(selection)]) as store:
                result=run_managed_stage(context,descriptor=dict(project='instrument_assembly',mode='fields_only',software=['SIMION']),
                    run_id=datetime.now().strftime('%Y%m%d_%H%M%S')+'__sim__simion__fields-'+uuid4().hex[:12],
                    payload=dict(action='solve_fields',model=planned['prepared_source'],numerics={},reuse_fields=None,scalar_field_basis=selection,stage_policy=stage),
                    committed_new_bytes=limits['transient_run_directory_bytes'],commitment_inputs=[policy_record],retention=stage['artifact_retention'],
                    expected_operation_ids=ids,operation_dependencies={name:[ids[index-1]] for index,name in enumerate(ids) if index},
                    action=partial(execute_neutral_sampled_fields,model_reference=planned['prepared_source'],selection=selection,limits=limits,allow_asynchronous_io=runtime.get('simion_allow_asynchronous_io')),
                    action_record=file_record(Path(execute_neutral_sampled_fields.__code__.co_filename).resolve(),'required_evidence'),source_references=planned['source_references'],expected_relative_paths=relative,use_short_execution_path=True,completion_api=lambda:native_completion,artifact_store=store)
            return artifact_reader.open_artifact({'manifest':result['manifest'],'product_id':'fields'},expected_kind='field_bundle')
        from msplatform.applications.ip_mr_fields import prepare_ip_mr_field_inputs, execute_ip_mr_sampled_fields
        if reuse_fields is not None:
            raise ContractError('sampled scalar fields cannot be combined with field reuse')
        if numerics:
            raise ContractError('saved scalar basis requires empty numerics; its grids and operator are explicit in the source products')
        required={'geometry_artifact','operator','samples','collision_priority_evidence'}
        if (not isinstance(scalar_field_basis, Mapping) or not required <= scalar_field_basis.keys()
                or set(scalar_field_basis)-required-{'refinement_windows'}):
            raise ContractError('sampled scalar selection requires geometry, operator, samples and collision priority evidence')
        evidence=copy.deepcopy(scalar_field_basis['collision_priority_evidence'])
        if not isinstance(evidence, Mapping) or set(evidence)!={'boxes_record','clearance_record','source_record'}:
            raise ContractError('collision priority evidence requires boxes, clearance and source records')
        if not isinstance(scalar_field_basis['samples'], Mapping):
            raise ContractError('sampled scalar basis requires an explicit sample mapping')
        windows=scalar_field_basis.get('refinement_windows')
        if windows is not None and (not isinstance(windows,list) or any(
                not isinstance(window,Mapping) or set(window)!={'name','active_box_mm','samples'}
                or not isinstance(window['samples'],Mapping) for window in windows)):
            raise ContractError('sampled scalar refinement windows require explicit sample mappings')
        def reference(value):
            if not isinstance(value, OpenedArtifact):
                return copy.deepcopy(value)
            result=value.reference
            result['manifest']=dict(result['manifest'],path=str(value.manifest_location))
            return result
        selection=dict(geometry_artifact=reference(scalar_field_basis['geometry_artifact']),
            operator=copy.deepcopy(scalar_field_basis['operator']),
            samples={key:reference(value) for key,value in scalar_field_basis['samples'].items()})
        if windows is not None:
            selection['refinement_windows']=[dict(name=window['name'],active_box_mm=copy.deepcopy(window['active_box_mm']),
                samples={key:reference(value) for key,value in window['samples'].items()})
                for window in windows]
        selected_model=reference(model)
        if reuse_collision_geometry is not None:
            from msplatform.applications.ip_mr_fields import prepare_reused_ip_mr_collisions, execute_reused_ip_mr_collisions
            reuse_reference=reference(reuse_collision_geometry)
            prepared=prepare_reused_ip_mr_collisions(selected_model,scalar_field_basis=selection,
                priority_evidence=evidence,reuse_reference=reuse_reference,
                output_directory=context.execution_root/'sampled-fields-plan/simion/collision')
            unique={}
            for item in prepared['source_references']:
                record=item['manifest_record'];key=os.path.normcase(str(Path(record['path']).resolve()))
                if key in unique and unique[key]['manifest_record']!=record:raise ContractError('conflicting source manifest identity')
                unique[key]=item
            with _native_store_scope(context, artifact_store, task_key='standalone-reused-sampled-fields',
                    budget=stage['limits']['transient_run_directory_bytes'],
                    sources=[(selected_model, 'prepared_model'), (reuse_reference, 'field_bundle'), *_scalar_sources(selection)],
                    records=tuple(evidence.values())) as store:
                result=run_managed_stage(context,
                    descriptor=dict(project='instrument_assembly',mode='fields_only',software=['SIMION']),
                    run_id=datetime.now().strftime('%Y%m%d_%H%M%S')+'__sim__simion__fields-'+uuid4().hex[:12],
                    payload=dict(action='solve_fields',model=prepared['prepared_source'],numerics={},reuse_fields=None,
                        reuse_collision_geometry=reuse_reference,scalar_field_basis=dict(selection,collision_priority_evidence=evidence),stage_policy=stage),
                    committed_new_bytes=stage['limits']['transient_run_directory_bytes'],commitment_inputs=[policy_record],
                    retention=stage['artifact_retention'],expected_operation_ids=(),operation_dependencies={},
                    action=partial(execute_reused_ip_mr_collisions,model_reference=selected_model,scalar_field_basis=selection,
                        priority_evidence=evidence,reuse_reference=reuse_reference),
                    action_record=file_record(Path(execute_reused_ip_mr_collisions.__code__.co_filename).resolve(),'required_evidence'),
                    source_references=list(unique.values()),use_short_execution_path=True,completion_api=lambda:native_completion,artifact_store=store)
            return artifact_reader.open_artifact({'manifest':result['manifest'],'product_id':'fields'},expected_kind='field_bundle')
        planning_root=context.execution_root/'sampled-fields-plan'
        prepared=prepare_ip_mr_field_inputs(selected_model,scalar_field_basis=selection,
            priority_evidence=evidence,output_directory=planning_root/'simion/collision')
        # Each converted collision array and the numerical background has one
        # ordinary PA payload. Surface copies are additional known output bytes.
        # This is a lower bound, not an estimate of peak or retained usage.
        from msplatform.adapters.simion.standalone_pa_composition import PaHeader
        lower_bound=0
        for row in prepared['priority_projection']['instances']:
            grid=row['grid']
            lower_bound+=PaHeader(-2,1,1.0,grid['nx'],grid['ny'],grid['nz'],0,
                                  grid['dx_mm'],grid['dy_mm'],grid['dz_mm']).file_bytes
        lower_bound+=sum(task['source_records']['fractional_surface']['bytes']
                         for task in prepared['geometry_plan']['tasks']
                         if 'fractional_surface' in task['source_records'])
        limits=stage['limits']
        if (limits['reserved_run_payload_bytes'] < lower_bound or
                limits['transient_run_directory_bytes'] < lower_bound):
            raise ContractError(f'sampled collision output lower bound {lower_bound} bytes exceeds declared reservation or transient limit')
        ids=prepared['expected_operation_ids']
        output_paths=[str(Path(task['output_path']).relative_to(planning_root)) for task in prepared['geometry_plan']['tasks']]
        output_paths += [str(Path(path).with_suffix('.pa-surf')) for path in output_paths]
        output_paths += ['simion/collision/background.pa','simion/collision/collision.iob',
                         'simion/collision/collision.fly2']
        with _native_store_scope(context, artifact_store, task_key='standalone-sampled-fields',
                budget=stage['limits']['transient_run_directory_bytes'],
                sources=[(selected_model, 'prepared_model'), *_scalar_sources(selection)],
                records=tuple(evidence.values())) as store:
            result=run_managed_stage(context,
                descriptor=dict(project='instrument_assembly',mode='fields_only',software=['SIMION']),
                run_id=datetime.now().strftime('%Y%m%d_%H%M%S')+'__sim__simion__fields-'+uuid4().hex[:12],
                payload=dict(action='solve_fields',model=prepared['prepared_source'],numerics={},reuse_fields=None,
                             scalar_field_basis=dict(selection,collision_priority_evidence=evidence),stage_policy=stage),
                committed_new_bytes=stage['limits']['transient_run_directory_bytes'],
                commitment_inputs=[policy_record,*evidence.values()],retention=stage['artifact_retention'],
                expected_operation_ids=ids,
                operation_dependencies={name:[ids[index-1]] for index,name in enumerate(ids) if index},
                action=partial(execute_ip_mr_sampled_fields,model_reference=prepared['prepared_source'],
                    scalar_field_basis=selection,priority_evidence=evidence,limits=stage['limits'],
                    allow_asynchronous_io=runtime.get('simion_allow_asynchronous_io')),
                action_record=file_record(Path(execute_ip_mr_sampled_fields.__code__.co_filename).resolve(),'required_evidence'),
                source_references=prepared['source_references'],expected_relative_paths=output_paths,
                use_short_execution_path=True,completion_api=lambda: native_completion,artifact_store=store)
        return artifact_reader.open_artifact({'manifest':result['manifest'],'product_id':'fields'},expected_kind='field_bundle')
    source = load_field_model(model.reference if isinstance(model, OpenedArtifact) else model)
    frontend = source.model.document['geometry']['frontend_geometry']
    require_current_composition(frontend)
    _verify_neutral_geometry_for_native_use(source.model, frontend)
    if frontend.get('role') == 'simion_neutral_multi_domain_collision_geometry':
        raise ContractError('multi-domain fields require their explicit sampled scalar basis')
    selected_numerics = copy.deepcopy(dict(numerics))
    reuse_reference = None
    extra_sources = []
    references = [{"manifest_record": source.artifact.reference["manifest"]}]
    if reuse_fields is not None:
        reused = artifact_reader.open_artifact(reuse_fields.reference if isinstance(reuse_fields, OpenedArtifact) else reuse_fields,
                               expected_kind="field_bundle")
        reuse_reference = reused.reference
        references.append({"manifest_record": reuse_reference["manifest"]})
        if reused.metadata.get("field_representation") == "producer_owned_oa_mirror_empty_surface_family":
            frontend = source.model.document['geometry']['frontend_geometry']
            if (frontend.get('role') != 'simion_independent_oa_geometry'
                    or not any(row.get('symmetry') == 'mirror_x' and row.get('surface') == 'none'
                               for row in frontend.get('numerical_domains', {}).values())
                    or reused.metadata.get('family_producer_reference') is not None):
                raise ContractError('OA mirror field reuse requires its protected original producer and exact geometry')
            references.append({"manifest_record": reuse_reference["manifest"]})
        if reused.metadata.get("field_representation") in {"producer_owned_rf_fractional_family", "producer_owned_oa_fractional_family", "producer_owned_static_world_fractional_family"}:
            original = reused.metadata.get("family_producer_reference", reused.reference)
            references.append({"manifest_record": original["manifest"]})
        if reused.metadata.get("field_representation") == "producer_owned_static_world_standalone_operating_pa":
            original = reused.metadata.get("operating_producer_reference", reused.reference)
            references.append({"manifest_record": original["manifest"]})
            extra_sources.append((original, 'field_bundle'))
    if compensated_basis is not None:
        references.append({"manifest_record": compensated_basis["reference"]["manifest"]})
    graph = plan_fields_execution(source.model, numerics=selected_numerics,
        field_facts=admit_split_field_facts(source.model, rf_reference_voltage_v=selected_numerics.get("rf_reference_voltage_v")), reuse_fields_reference=reuse_reference,
                                  **({'compensated_basis': compensated_basis} if compensated_basis is not None else {}))
    surface_validator = None
    mirror_oa = (frontend.get('role') == 'simion_independent_oa_geometry'
                 and any(row.get('symmetry') == 'mirror_x' and row.get('surface') == 'none'
                         for row in frontend.get('numerical_domains', {}).values()))
    if frontend.get('role') == 'simion_neutral_world_collision_geometry' or mirror_oa:
        from msplatform.adapters.simion import native_surface_state
        surface_validator = file_record(Path(native_surface_state.__file__).resolve(), 'required_evidence')
    store_sources = [(source.artifact, 'prepared_model'), *extra_sources]
    if reuse_fields is not None:
        store_sources.append((reused, 'field_bundle'))
    if compensated_basis is not None:
        store_sources.append((compensated_basis['reference'], 'field_bundle'))
    with _native_store_scope(context, artifact_store, task_key='standalone-simion-fields',
            budget=stage['limits']['transient_run_directory_bytes'], sources=store_sources) as store:
        result = run_managed_stage(context,
            descriptor=dict(project="instrument_assembly", mode="fields_only", software=["SIMION"]),
            run_id=datetime.now().strftime("%Y%m%d_%H%M%S") + "__sim__simion__fields-" + uuid4().hex[:12],
            payload=dict(action="solve_fields", model=source.artifact.reference, numerics=selected_numerics,
                         reuse_fields=reuse_reference, stage_policy=stage,
                         **({'compensated_basis': compensated_basis} if compensated_basis is not None else {})),
            committed_new_bytes=stage["limits"]["transient_run_directory_bytes"],
            commitment_inputs=[policy_record, *([surface_validator] if surface_validator else [])], retention=stage["artifact_retention"],
            expected_operation_ids=tuple(graph["expected_operation_ids"]),
            operation_dependencies=graph["operation_dependencies"],
            action=partial(execute_fields, model_reference=source.artifact.reference, numerics=selected_numerics,
                limits=stage["limits"], materialize_geometry=partial(materialize_payloads, limits=stage["limits"]),
                materializer_record=file_record(Path(materialize_payloads.__code__.co_filename).resolve(), "required_evidence"),
                allow_asynchronous_io=runtime.get("simion_allow_asynchronous_io"), reuse_fields_reference=reuse_reference,
                surface_validator_record=surface_validator,
                **({'compensated_basis': compensated_basis} if compensated_basis is not None else {})),
            action_record=file_record(Path(execute_fields.__code__.co_filename).resolve(), "required_evidence"),
            source_references=references, use_short_execution_path=True, completion_api=lambda: native_completion,
            artifact_store=store)
    return artifact_reader.open_artifact({"manifest": result["manifest"], "product_id": "fields"}, expected_kind="field_bundle")


def _guard_focus_tracing_authority(focus, document, scope):
    """Independently authenticate both original author records for one focus flight."""
    import json
    from msplatform.io.file_identity import guarded_file_identity
    from msplatform.io.manifest_records import validate_file_record
    from msplatform.applications.oa_focus_model import validate_focus_authority

    if scope is None or not isinstance(focus, Mapping):
        raise ContractError('OA focus authority requires an existing managed native Store scope')
    values, records = {}, []
    for name in ('campaign', 'component_contract'):
        record = validate_file_record(focus.get(name), 'OA focus ' + name)
        path = Path(record['path'])
        if not path.is_absolute():
            raise ContractError('OA focus authority records must be absolute')
        scope['lifetime'].enter_context(guarded_file_identity(path, expected_bytes=record['bytes'],
                                                             expected_sha256=record['sha256']))
        values[name] = json.loads(path.read_text(encoding='utf-8-sig'))
        records.append(dict(record))
    validate_focus_authority(focus, campaign=values['campaign'], component_contract=values['component_contract'],
                             model_document=document)
    return records


def trace_particles(fields: OpenedArtifact | Mapping[str, Any],
          particles: ReleaseRealization | Mapping[str, Any], *,
          propagation: Mapping[str, Any], observations: Mapping[str, Any],
          numerics: Mapping[str, Any], context: ExecutionContext,
          unit_size: int | None = None, recovery_reference: Mapping[str, Any] | None = None,
          dispatch_profiles: Sequence[Mapping[str, Any]] = (), parallel: bool = False,
          birth_source_authority: Mapping[str, Any] | None = None, hs1_request: Mapping[str, Any] | None = None,
          scalar_field_basis: Mapping[str, Any] | None = None, artifact_store=None) -> OpenedArtifact:
    """Trace a complete source while protecting recovery and discovery inputs before parsing."""
    from contextlib import ExitStack
    from msplatform.applications.simion_source_admission import guard_simion_native_source
    from msplatform.results.simion_tracing_units import select_tracing_recovery_records
    from msplatform.execution.native_source_guard import guard_tracing_recovery
    from msplatform.execution.owner import current_managed_native_store
    options = dict(propagation=propagation, observations=observations, numerics=numerics, context=context,
        unit_size=unit_size, recovery_reference=recovery_reference,
        dispatch_profiles=dispatch_profiles, parallel=parallel, birth_source_authority=birth_source_authority,
        hs1_request=hs1_request, scalar_field_basis=scalar_field_basis, artifact_store=artifact_store)
    discovery = observations.get('pulse_discovery') if isinstance(observations, Mapping) else None
    selected_discovery = isinstance(discovery, Mapping) and discovery.get('phase') == 'selected'
    if (recovery_reference is not None and (not isinstance(recovery_reference, Mapping)
            or not isinstance(recovery_reference.get('path'), str)
            or not Path(recovery_reference['path']).is_absolute())):
        raise ContractError('tracing recovery requires an explicit absolute predecessor manifest file record')
    if recovery_reference is None and not selected_discovery:
        return _trace(fields, particles, **options)
    parent = current_managed_native_store()
    if parent is None and artifact_store is None:
        raise ContractError('recovery and selected discovery require an explicit ArtifactStore or managed native Store scope')
    store = parent['store'] if parent is not None else artifact_store
    if parent is not None and parent['store'] is not store:
        raise ContractError('recovery and selected discovery must use the parent Store')
    with ExitStack() as stack:
        if recovery_reference is not None:
            stack.enter_context(guard_tracing_recovery(store, recovery_reference,
                raw_root=context.workspace / 'artifacts', asset_ids=set(), source_guard=guard_simion_native_source,
                recovery_reader=select_tracing_recovery_records))
        if selected_discovery:
            stack.enter_context(guard_simion_native_source(discovery.get('pilot'), expected_kind='trajectory_result',
                expected_artifact_root=context.workspace / 'artifacts', artifact_store=store))
        return _trace(fields, particles, **dict(options, artifact_store=store))


def _trace(fields: OpenedArtifact | Mapping[str, Any],
          particles: ReleaseRealization | Mapping[str, Any], *,
          propagation: Mapping[str, Any], observations: Mapping[str, Any],
          numerics: Mapping[str, Any], context: ExecutionContext,
          unit_size: int | None = None, recovery_reference: Mapping[str, Any] | None = None,
          dispatch_profiles: Sequence[Mapping[str, Any]] = (), parallel: bool = False,
          birth_source_authority: Mapping[str, Any] | None = None, hs1_request: Mapping[str, Any] | None = None,
          scalar_field_basis: Mapping[str, Any] | None = None, artifact_store=None) -> OpenedArtifact:
    """Publish an explicit fixed-field flight, preserving its original cohort/clock.

    Every release realization starts at original birth in one continuous field.
    unit_size fixes ordinal replay boundaries without changing original IDs or
    the full mother. recovery_reference is one explicit predecessor manifest
    file record: complete units are verified and reused, incomplete units fully
    replayed by the existing dispatcher. Opening a field never solves it.

    Complete RF-IP tracing requires an explicit hs1_request: typed IP-local
    bath_domain and outer GasFieldSpec, original vendor_record, and numerics
    containing seed and hs1_steps_per_mfp. The selected IP pose maps gas queries
    and velocities; the outer field must cover the complete parent. This route
    requires sequential grouped=0 and never restarts particles at gas boundaries.
    """
    from datetime import datetime
    from functools import partial
    from uuid import uuid4
    from msplatform.adapters.simion.model_types import CompiledPreparedModel
    from msplatform.adapters.simion.prepared_model import require_prepared_model
    from msplatform.applications.simion_tracing_plan import plan_tracing_execution
    from msplatform.applications.simion_tracing_execution import execute_tracing
    from msplatform.applications.field_admission import require_downstream_reuse
    from msplatform.applications.native_tracing_admission import resolve_discovery_selection, validate_birth_authority
    from msplatform.applications.scalar_tracing_admission import resolve_scalar_basis
    from msplatform.applications.ip_mr_tracing_admission import admit_ip_mr_tracing_fields, protect_ip_mr_tracing_fields
    from msplatform.applications.oa_focus_model import validate_focus_authority
    from msplatform.applications.tracing_field_binding import (
        bind_rf_tracing_fields, bind_neutral_tracing_fields, bind_ip_mr_tracing_fields,
    )
    from msplatform.applications.ip_hs1_admission import (
        prepare_rf_ip_hs1, prepare_ip_mr_hs1, prepare_neutral_ip_hs1,
    )
    from msplatform.applications.neutral_sampled_fields import (
        admit_neutral_sampled_tracing_fields, neutral_source_paths, protect_neutral_records,
    )
    from msplatform.applications.tracing_recovery import inspect_tracing_recovery, tracing_applicability, prepare_tracing_recovery_for_session
    from msplatform.adapters.simion import native_completion
    from msplatform.results.artifacts import OpenedArtifact
    from msplatform.io.manifest_records import file_record
    from msplatform.execution.owner import run_managed_stage
    from msplatform.execution.stage_policy import read_stage_policy
    from msplatform.particle_release.authoring import ReleaseRealization

    source = fields if isinstance(fields, OpenedArtifact) else artifact_reader.open_artifact(fields, expected_kind="field_bundle")
    meta = source.metadata
    if (source.kind != "field_bundle" or meta.get("backend") != "simion"
            or meta.get("field_status") != "available" or meta.get("source_status") != "not_requested"):
        raise ContractError("trace_particles requires a published source-independent SIMION FieldBundle")
    model = CompiledPreparedModel(source.data_path("compiled_model").read_text(encoding="utf-8-sig"))
    document = require_prepared_model(model)
    _verify_neutral_geometry_for_native_use(model, document['geometry']['frontend_geometry'])
    focus = observations.get('oa_focus_authority') if isinstance(observations, Mapping) else None
    focus_records = []
    focus_testplane_record = None
    if focus is not None:
        from msplatform.execution.owner import current_managed_native_store
        from msplatform.io.file_identity import guarded_file_identity
        scope = current_managed_native_store()
        focus_records = _guard_focus_tracing_authority(focus, document, scope)
        executable = context.tools.get('simion')
        if executable is None or not Path(executable).is_file():
            raise ContractError('OA focus requires the explicit SIMION executable and its TestPlane library')
        testplane = Path(executable).resolve().parent / 'examples/test_plane/testplanelib.lua'
        if not testplane.is_file():
            raise ContractError('OA focus requires the installed SIMION TestPlane library')
        focus_testplane_record = file_record(testplane, 'required_evidence')
        scope['lifetime'].enter_context(guarded_file_identity(Path(focus_testplane_record['path']),
            expected_bytes=focus_testplane_record['bytes'], expected_sha256=focus_testplane_record['sha256']))
        focus_records.append(focus_testplane_record)
    require_current_composition(document['geometry']['frontend_geometry'])
    if isinstance(propagation, Mapping) and propagation.get('scope') == 'state_relaunch':
        raise ContractError('cross-component state relaunch is retired; use original births in one continuous assembly')
    if meta.get("model_identity_sha256") != document["model_identity_sha256"] or meta.get("clock") != document["drive"]["clock"]:
        raise ContractError("tracing field model/clock identity differs")
    tracing_geometry = document["geometry"]["frontend_geometry"]
    if tracing_geometry.get("role") == "simion_split_oa_tof_geometry" and (
            isinstance(propagation, Mapping) and propagation.get("scope") == "segmented_upstream"):
        raise ContractError("OA鈥揟OF requires original births and continuous_assembly; cross-component relaunch is retired")
    sampled_neutral = meta.get('field_representation') in {'neutral_sampled_basis_with_collision_geometry','neutral_multi_sampled_basis_with_collision_geometry'}
    neutral_admission = None
    if sampled_neutral:
        if scalar_field_basis is not None:
            raise ContractError('neutral sampled tracing uses the basis published in its FieldBundle')
        neutral_admission = admit_neutral_sampled_tracing_fields(source.reference)
    if (document['geometry']['frontend_geometry'].get('role') in {'simion_neutral_world_collision_geometry','simion_neutral_multi_domain_collision_geometry'}
            and meta.get('field_representation') not in {'producer_owned_static_world_standalone_operating_pa', 'neutral_sampled_basis_with_collision_geometry','neutral_multi_sampled_basis_with_collision_geometry'}):
        raise ContractError('static world tracing requires its published standalone operating field; fractional families must be finalized before publication')
    sampled_ip_mr = meta.get('field_representation') == 'assembly_sampled_basis_with_collision_geometry'
    ip_mr_admission = None
    if sampled_ip_mr:
        if scalar_field_basis is not None:
            raise ContractError('sampled IP-MR tracing uses the basis already published in its FieldBundle')
        ip_mr_admission = admit_ip_mr_tracing_fields(source.reference)
    packet = particles.to_dict() if isinstance(particles, ReleaseRealization) else copy.deepcopy(particles)
    birth_authority = None if birth_source_authority is None else validate_birth_authority(birth_source_authority, packet)
    clocks = {name: dict(source.data_records[name], path=str(source.data_path(name)))
              for name in ("clock_authority", "instrument_epoch")}
    if (not isinstance(dispatch_profiles, Sequence) or isinstance(dispatch_profiles, (str, bytes))
            or any(not isinstance(profile, Mapping) for profile in dispatch_profiles)):
        raise ContractError("tracing dispatch_profiles must be an explicit sequence of resource profiles")
    profiles = tuple(copy.deepcopy(dict(profile)) for profile in dispatch_profiles)
    recovery = None
    if recovery_reference is not None:
        if (not isinstance(recovery_reference, Mapping)
                or not isinstance(recovery_reference.get("path"), str)
                or not Path(recovery_reference["path"]).is_absolute()):
            raise ContractError("tracing recovery requires an explicit absolute predecessor manifest file record")
        recovery = copy.deepcopy(dict(recovery_reference))
    admissions = dict(birth_authority_validator=validate_birth_authority,
                      discovery_resolver=resolve_discovery_selection,
                      rf_ip_hs1_admission=prepare_rf_ip_hs1,
                      ip_mr_hs1_admission=prepare_ip_mr_hs1,
                      neutral_ip_hs1_admission=prepare_neutral_ip_hs1)
    planning = dict(particles=packet, clock_records=clocks, propagation=propagation,
                    observations=observations, numerics=numerics, unit_size=unit_size,
                    field_manifest_record=source.reference["manifest"], **admissions,
                    **({'birth_source_authority': birth_authority} if birth_authority is not None else {}), hs1_request=hs1_request,
                    **({'ip_mr_field_reference': source.reference,
                        'ip_mr_field_admission': admit_ip_mr_tracing_fields} if sampled_ip_mr else {}),
                    **({'neutral_sampled_field_reference': source.reference,
                        'neutral_field_admission': admit_neutral_sampled_tracing_fields} if sampled_neutral else {}),
                    **({'field_product_id': source.reference['product_id']} if 'pulse_discovery' in observations else {}),
                    **({'focus_testplane_record': focus_testplane_record, 'focus_authority_validator': validate_focus_authority}
                       if focus_testplane_record is not None else {}))
    if type(parallel) is not bool or (parallel and (unit_size is not None or recovery is not None)):
        raise ContractError('parallel tracing cannot change a fixed recovery partition')
    graph = plan_tracing_execution(model, **planning)
    batch_counts, dispatch_identity, initial_dispatch = (), None, None
    if parallel:
        from msplatform.applications.simion_tracing_execution import initial_fly_partition

        dispatch_identity = tracing_applicability(graph)
        batch_counts, initial_dispatch = initial_fly_partition(graph, dispatch_identity, profiles)
        if batch_counts:
            planning['batch_counts'] = batch_counts
            graph = plan_tracing_execution(model, **planning)
    if scalar_field_basis is not None:
        if hs1_request is not None:
            raise ContractError('scalar basis requires an original-birth assembly flight')
        graph['scalar_field_basis'] = resolve_scalar_basis(source, model, graph, scalar_field_basis)
    if recovery is not None:
        inspected = inspect_tracing_recovery(graph, recovery, restore_partition=unit_size is None)
        if unit_size is None:
            batch_counts = inspected['batch_counts']
            if batch_counts:
                planning['batch_counts'] = batch_counts
        graph = plan_tracing_execution(model, **planning, reused_unit_keys=inspected["reused_unit_keys"])
        if scalar_field_basis is not None:
            graph['scalar_field_basis'] = resolve_scalar_basis(source, model, graph, scalar_field_basis)
    planned_applicability = tracing_applicability(graph) if (hs1_request is not None or scalar_field_basis is not None
        or sampled_neutral or observations.get('pulse_discovery') is not None
        or observations.get('oa_focus_authority') is not None) else None
    references = [{"manifest_record": source.reference["manifest"]}]
    store_sources = [(source, 'field_bundle')]
    discovery = observations.get('pulse_discovery')
    if isinstance(discovery, Mapping) and discovery.get('phase') == 'selected':
        references.append({'manifest_record': discovery['pilot']['manifest']})
    if ip_mr_admission is not None or neutral_admission is not None:
        selected_manifests = {}
        selected_admission = ip_mr_admission if ip_mr_admission is not None else neutral_admission
        for record in (source.reference['manifest'], *selected_admission['source_manifests']):
            key = os.path.normcase(str(Path(record['path']).resolve()))
            identity = (record['bytes'], str(record['sha256']).lower())
            if key in selected_manifests:
                if selected_manifests[key] != identity:
                    raise ContractError('conflicting IP-MR source manifest identity: ' + key)
                continue
            selected_manifests[key] = identity
            if key != os.path.normcase(str(Path(source.reference['manifest']['path']).resolve())):
                references.append({'manifest_record': record})
    if birth_authority is not None:
        references.append({"manifest_record": birth_authority['manifest']})
    if scalar_field_basis is not None:
        admitted = graph['scalar_field_basis']
        references.append({'manifest_record': admitted['geometry_reference']['manifest']})
        scalar_manifests = {}
        for entry in admitted['bases'].values():
            for level in [entry, *entry.get('refinement_windows', [])]:
                manifests = [level['reference']['manifest'], level['field_solution_reference']['manifest']]
                if level.get('original_samples_reference') is not None:
                    manifests.append(level['original_samples_reference']['manifest'])
                for manifest in manifests:
                    key = os.path.normcase(str(Path(manifest['path']).resolve()))
                    identity = (manifest['bytes'], manifest['sha256'], manifest.get('retention_role'))
                    if key in scalar_manifests:
                        if scalar_manifests[key] != identity: raise ValueError('conflicting scalar producer record: ' + key)
                        continue
                    scalar_manifests[key] = identity
                    references.append({'manifest_record': manifest})
    if meta.get('field_representation') == 'producer_owned_oa_mirror_empty_surface_family':
        if (tracing_geometry.get('role') != 'simion_independent_oa_geometry'
                or not any(row.get('symmetry') == 'mirror_x' and row.get('surface') == 'none'
                           for row in tracing_geometry.get('numerical_domains', {}).values())
                or meta.get('family_producer_reference') is not None):
            raise ContractError('OA mirror tracing requires its protected original producer and exact geometry')
        references.append({'manifest_record': source.reference['manifest']})
    if meta.get('field_representation') in {'producer_owned_rf_fractional_family','producer_owned_oa_fractional_family','producer_owned_rf_ip_fractional_family','producer_owned_static_world_fractional_family'}:
        original=meta.get('family_producer_reference',source.reference)
        references.append({'manifest_record':original['manifest']})
        store_sources.append((original, 'field_bundle'))
    if meta.get('field_representation') == 'producer_owned_static_world_standalone_operating_pa':
        original = meta.get('operating_producer_reference', source.reference)
        references.append({'manifest_record': original['manifest']})
        store_sources.append((original, 'field_bundle'))
    if (meta.get('ground_representation') == 'analytic_zero_on_native_geometry'
            and meta.get('field_representation') != 'split_scalar_world_with_collision_geometry'):
        from msplatform.applications.analytic_ground import verified_ground_origin
        original_ground = verified_ground_origin(source)
        references.append({'manifest_record': original_ground.reference['manifest']})
        store_sources.append((original_ground, 'field_bundle'))
    if meta.get('field_representation') == 'split_scalar_world_with_collision_geometry':
        collision = artifact_reader.open_artifact(meta['collision_source_reference'], expected_kind='field_bundle')
        if (collision.metadata.get('backend') != 'simion'
                or collision.metadata.get('field_representation') == 'split_scalar_world_with_collision_geometry'
                or collision.metadata.get('model_identity_sha256') != meta.get('model_identity_sha256')):
            raise ContractError('world scalar collision source differs from its original native model')
        references.append({'manifest_record': collision.reference['manifest']})
        store_sources.append((collision, 'field_bundle'))
        if collision.metadata.get('ground_representation') == 'analytic_zero_on_native_geometry':
            from msplatform.applications.analytic_ground import verified_ground_origin
            original_ground = verified_ground_origin(collision)
            references.append({'manifest_record': original_ground.reference['manifest']})
            store_sources.append((original_ground, 'field_bundle'))
    if recovery is not None:
        references.append({"manifest_record": recovery})
    if graph["native_requested"] and ("simion" not in context.tools or not context.tools["simion"].is_file()):
        raise ContractError("nonempty tracing requires an explicit available SIMION executable")
    stage, policy_record = read_stage_policy(context, "trace", required_roles=("solver_native_binary",))
    runtime = stage.get("runtime", {})
    if (set(runtime) - {"simion_allow_asynchronous_io"}
            or ("simion_allow_asynchronous_io" in runtime and type(runtime["simion_allow_asynchronous_io"]) is not bool)):
        raise ContractError("SIMION tracing runtime only accepts explicit boolean simion_allow_asynchronous_io")
    # Both authored environment and vendor script are real source authorities;
    # the owner verifies their identities again before creating its run.
    commitment_inputs = [policy_record, *focus_records]
    if isinstance(discovery, Mapping) and discovery.get('phase') == 'selected':
        commitment_inputs.append(dict(discovery['pilot']['manifest']))
    if hs1_request is not None:
        commitment_inputs.extend(dict(hs1_request[name]) for name in ('vendor_record', 'environment_record'))
    selected_admission = ip_mr_admission if ip_mr_admission is not None else neutral_admission
    if selected_admission is not None:
        store_sources.extend(_scalar_binding_sources(selected_admission['basis']))
    if ip_mr_admission is not None:
        store_sources.append((ip_mr_admission['prepared_reference'], 'prepared_model'))
        if ip_mr_admission['collision_reference'] is not None:
            store_sources.append((ip_mr_admission['collision_reference'], 'field_bundle'))
    if isinstance(discovery, Mapping) and discovery.get('phase') == 'selected':
        store_sources.append((discovery['pilot'], 'trajectory_result'))
    store_sources.extend(_scalar_sources(scalar_field_basis))
    guarded_records = []
    if birth_authority is not None:
        guarded_records.extend([birth_authority['manifest'], *birth_authority['records'].values()])
    if hs1_request is not None:
        guarded_records.extend([hs1_request['vendor_record'], hs1_request['environment_record']])
    from msplatform.applications.simion_tracing_execution import adaptive_fly_prefix

    ids, dependencies = adaptive_fly_prefix(graph, initial_dispatch)
    with _native_store_scope(context, artifact_store, task_key='standalone-simion-trace',
            budget=stage['limits']['transient_run_directory_bytes'], sources=store_sources,
            records=guarded_records, recovery=recovery) as store:
        result = run_managed_stage(context,
            descriptor=dict(project="instrument_assembly", mode="tracing", software=["SIMION"]),
            run_id=datetime.now().strftime("%Y%m%d_%H%M%S") + "__sim__simion__trace-" + uuid4().hex[:12],
            payload=dict(action="trace", fields=source.reference,
                particles=packet,
                propagation=copy.deepcopy(dict(propagation)), observations=copy.deepcopy(dict(observations)),
                numerics=copy.deepcopy(dict(numerics)),
                unit_size=unit_size, recovery_reference=recovery, dispatch_profiles=copy.deepcopy(profiles),
                **({'initial_dispatch': initial_dispatch, 'dispatch_identity': dispatch_identity} if initial_dispatch is not None else
                   {'batch_counts': batch_counts, 'dispatch_identity': dispatch_identity} if batch_counts else {}),
                **({'scalar_field_basis': graph['scalar_field_basis']} if scalar_field_basis is not None else {}),
                **({'birth_source_authority': birth_authority} if birth_authority is not None else {}),
                **({'hs1_identity': graph['hs1_identity'], 'hs1_vendor_record': dict(hs1_request['vendor_record']),
                    'hs1_environment_record': dict(hs1_request['environment_record'])} if hs1_request is not None else {}),
                stage_policy=stage),
            committed_new_bytes=stage["limits"]["transient_run_directory_bytes"],
            commitment_inputs=commitment_inputs, retention=stage["artifact_retention"],
            expected_operation_ids=ids, operation_dependencies=dependencies,
            adaptive_operations=initial_dispatch is not None,
            action=partial(execute_tracing, fields_reference=source, particles=packet,
                tracing_identity=tracing_applicability, recovery_preparer=prepare_tracing_recovery_for_session,
                rf_field_binding=bind_rf_tracing_fields, neutral_field_binding=bind_neutral_tracing_fields,
                ip_mr_field_binding=bind_ip_mr_tracing_fields,
                downstream_reuse_validator=require_downstream_reuse, **admissions,
                ip_mr_field_admission=admit_ip_mr_tracing_fields, ip_mr_field_protection=protect_ip_mr_tracing_fields,
                neutral_field_admission=admit_neutral_sampled_tracing_fields,
                neutral_source_resolver=neutral_source_paths, source_records_protector=protect_neutral_records,
                propagation=graph["propagation"], observations=graph["observations"], numerics=graph["numerics"],
                limits=stage["limits"],
                unit_size=unit_size, recovery_reference=recovery, dispatch_profiles=profiles,
                batch_counts=batch_counts, dispatch_identity=dispatch_identity, initial_dispatch=initial_dispatch,
                **({'birth_source_authority': birth_authority} if birth_authority is not None else {}),
                **({'focus_testplane_record': focus_testplane_record, 'focus_authority_validator': validate_focus_authority}
                       if focus_testplane_record is not None else {}),
                hs1_request=hs1_request, expected_tracing_applicability=planned_applicability,
                **({'scalar_field_basis': scalar_field_basis, 'expected_scalar_basis': graph['scalar_field_basis'],
                    'scalar_basis_admission': resolve_scalar_basis} if scalar_field_basis is not None else {}),
                allow_asynchronous_io=runtime.get("simion_allow_asynchronous_io")),
            action_record=file_record(Path(execute_tracing.__code__.co_filename).resolve(), "required_evidence"),
            source_references=references, use_short_execution_path=True, completion_api=lambda: native_completion,
            artifact_store=store)
    return artifact_reader.open_artifact({"manifest": result["manifest"], "product_id": "trajectory"}, expected_kind="trajectory_result")
