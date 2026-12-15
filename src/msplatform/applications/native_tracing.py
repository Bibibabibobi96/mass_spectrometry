"""Run direct native tracing requests through their selected field and particle operations.

Managed field operations own PA and MPH assets. The tracing run protects their
published references and records canonical particle data and native evidence.
"""
from __future__ import annotations
from msplatform.applications.assembly_fields import admit_split_field_facts
from msplatform.assembly.models.oa_tof.split_geometry import split_geometry_facts_if_selected

from msplatform.applications.capability_planning import compile_admitted_simion_geometry

import base64
import copy
from contextlib import ExitStack, nullcontext
import json
from pathlib import Path
from typing import Any

from msplatform.inputs import native_trace_request
from msplatform.io.file_identity import canonical_json_sha256, file_sha256
from msplatform.io.manifest_records import file_record
from msplatform.inputs.native_trace_contract import drive_with_frozen_clock, validate_native
from msplatform.particle_release.realization import (
    RECORDED_BIRTH_RESOURCE, _realize_particle_release, particle_document, realize_particle_release,
)
from msplatform.results.particle_data import read_particle_data, summarize_particle_data, write_particle_data
from msplatform.results.model import TraceResult
from msplatform.storage import ArtifactStore


def _write(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf-8")


def _executable_records(paths):
    # Installed executables are implementation evidence, not owned PA/MPH
    # payloads. Declare that role even above the shared large-file I/O tier.
    return {name: {key: value for key, value in file_record(Path(path), "required_evidence").items()
                   if key in {"bytes", "sha256"}} for name, path in paths.items()}


def _native_adapter_sources(vendor: str) -> str:
    """Bind the actual installed vendor adapter bytes."""
    if vendor not in {"simion", "comsol"}:
        raise ValueError("native technical source vendor must be explicit")
    package = Path(__file__).parents[1]
    adapter = package / "adapters" / vendor
    if not adapter.is_dir():
        raise FileNotFoundError(f'native adapter source directory is missing: {adapter}')
    # These are verification-only resources. A new review can revoke a
    # previous producer without changing any of the generated field bytes.
    verification = {adapter / "resources" / name for name in (
        "verify_regional_fast_adjust_family.lua", "regional_generation_compatibility.json"
    )} if vendor == "simion" else set()
    return canonical_json_sha256({path.relative_to(package).as_posix(): file_sha256(path)
        for path in sorted(adapter.rglob('*'))
        if path not in verification and path.is_file() and path.suffix in {
            '.py', '.m', '.lua', '.gem', '.json', '.ps1', '.iob', '.pa0', '.fly2'}})


def _native_owner_sources(inputs, *, geometry_role=None):
    """Bind selected operation owners and request helpers outside technical roots.

    This is an explicit call-path inventory, not application-directory discovery.
    Upstream stage keys carry their own dependencies into downstream keys.
    """
    package = Path(__file__).parents[1]
    common = {"inputs/native_trace_request.py", "inputs/native_trace_contract.py",
              "inputs/native_trace_assets.py", "assembly/identity.py", "execution/resources/native_run_path.lua"}
    if 'field_domain' in inputs['physics']:
        common.add('assembly/electrostatic_domain.py')
    stages = {name: set(common) for name in ("geometry", "model", "field", "trace")}
    stages["trace"].update({"execution/native_worker_evidence.py", "particle_release/realization.py",
                            "contracts/particle_events.py"})
    if inputs["particle_tracer"] == "simion":
        stages["trace"].update({"applications/tracing_recovery.py", "applications/simion_tracing_plan.py", "results/simion_tracing_units.py",
                                "results/terminal_facts.py"})
        if geometry_role in {"simion_independent_rf_geometry", "simion_independent_oa_geometry",
                             "simion_rf_ip_geometry", "simion_ip_mr_complete_geometry",
                             "simion_neutral_world_collision_geometry", "simion_neutral_multi_domain_collision_geometry"}:
            stages["trace"].add("applications/tracing_field_binding.py")
        if inputs["gas_environment"]["status"] == "hs1":
            stages["trace"].add("applications/ip_hs1_admission.py")
    if inputs["gas_environment"]["status"] != "sds" and inputs["particle_tracer"] == "simion":
        if inputs["field_source"]["kind"] == "simion_native" and not _simion_assembly_pulse_selected(inputs):
            # The raw geometry producer is selected by the application. Later
            # stages bind its result through the existing upstream stage keys.
            stages["geometry"].add("applications/capability_planning.py")
        stages["model"].add("applications/simion_model_execution.py")
        stages["trace"].update({"applications/simion_tracing_execution.py", "applications/simion_model_execution.py"})
        for paths in stages.values():
            paths.add("applications/simion_operations.py")
    if inputs["gas_environment"]["status"] == "sds":
        stages["trace"].update({"assembly/dual_cone_source_placement.py"})
        for paths in stages.values():
            paths.update({"inputs/dual_cone_tracing.py", "applications/dual_cone_native.py",
                          "components/round_rod_geometry.py",
                          "io/simion_surface_samples.py", "io/scientific_parquet.py"})
    elif inputs["field_source"]["kind"] == "comsol_native":
        bridge = ("applications/scalar_world_tracing.py" if inputs["particle_tracer"] == "simion"
                  else "applications/comsol_tracing.py")
        for paths in stages.values():
            paths.update({bridge, "assembly/factory.py", "assembly/resolve_assembly.py"})
        if inputs["particle_tracer"] == "simion":
            stages["field"].update({"applications/field_admission.py", "applications/comsol_tracing.py"})
            stages["field"].update({"applications/scalar_tracing_admission.py", "results/comsol_field_source.py",
                                    "applications/scalar_samples.py", "applications/split_scalar_fields.py",
                                    "results/scalar_sample_lineage.py", "io/cartesian_scalar_grid.py"})
            stages["trace"].update({"applications/scalar_samples.py", "results/scalar_sample_lineage.py",
                                    "io/cartesian_scalar_grid.py"})
    elif "reference" in inputs["field_source"]:
        stages["field"].add("applications/tracing_field_selection.py")
    else:
        stages["field"].add("applications/assembly_fields.py")
        if geometry_role in {"simion_independent_rf_geometry", "simion_independent_oa_geometry",
                             "simion_rf_ip_geometry", "simion_neutral_world_collision_geometry"}:
            stages["field"].add("applications/rf_fields.py")
    if geometry_role == "simion_rf_ip_geometry":
        stages["geometry"].add("assembly/connection.py")
        stages["model"].add("assembly/connection.py")
    if geometry_role in {"simion_independent_oa_geometry", "simion_independent_rf_geometry", "simion_rf_ip_geometry"}:
        stages["model"].add("applications/prepared_model_admission.py")
    if geometry_role in {"simion_ip_mr_complete_geometry", "simion_oa_mr_complete_geometry"}:
        stages["geometry"].update({"applications/mr_geometry_admission.py", "assembly/models/oa_mr.py"})
        stages["model"].update({"applications/prepared_model_admission.py", "assembly/models/oa_mr.py"})
    if geometry_role in {"simion_neutral_world_collision_geometry", "simion_neutral_multi_domain_collision_geometry"}:
        if {"ip_schedule", "ip_schedules"} & inputs.get("drive", {}).keys():
            stages["model"].update({"applications/prepared_model_admission.py", "components/ion_processor/timing.py"})
    if geometry_role in {"simion_ip_mr_complete_geometry", "simion_neutral_world_collision_geometry",
                         "simion_neutral_multi_domain_collision_geometry"}:
        stages["geometry"].update({"assembly/factory.py", "assembly/resolve_assembly.py"})
    if _simion_assembly_pulse_selected(inputs):
        stages["geometry"].update({"assembly/factory.py", "assembly/resolve_assembly.py"})
    if geometry_role == "simion_ip_mr_complete_geometry":
        # Tracing/recovery admission consumes the original scalar-source owner.
        stages["trace"].add("applications/ip_mr_scalar_sources.py")
    if geometry_role == "simion_split_oa_tof_geometry":
        stages["geometry"].update({"assembly/models/oa_tof/split_geometry.py", "components/catalog.py"})
        stages["model"].update({"applications/prepared_model_admission.py", "adapters/simion/prepared_model.py",
                                "components/orthogonal_accelerator/drive.py", "components/rf_multipole/drive.py"})
        stages["trace"].add("applications/field_admission.py")
    if "compensation_provenance.json" in inputs.get("resource_snapshots", {}):
        stages["field"].add("applications/reflectron_response.py")
    if inputs.get("drive", {}).get("pulse", {}).get("mode") == "discover":
        stages["trace"].add("applications/native_tracing_admission.py")
    if inputs["resolved_release"].get("role") == "canonical_mass_scan_request":
        stages["trace"].update({"particle_release/authoring.py", "results/model.py", "results/particle_data.py"})
    if "oa_focus_campaign" in inputs["model_input_sources"]:
        focus_sources = {
            "inputs/oa_focus.py", "applications/oa_focus_model.py",
            "components/orthogonal_accelerator/focus_design.py",
            "adapters/simion/oa_focus_plan.py", "adapters/simion/oa_focus_model_projection.py",
            "adapters/simion/two_zone_electrodes.py",
        }
        stages["model"].update(focus_sources)
        stages["trace"].update(focus_sources)
    return {stage: {relative: file_sha256(package / relative) for relative in sorted(paths)}
            for stage, paths in stages.items()}


def _stage_implementation(implementation, stage):
    """Project selected source records without broadening an earlier cache stage."""
    result = {key: value for key, value in implementation.items() if key != "trace_application_sha256"}
    if "owner_sources" in result:
        result["owner_sources"] = result["owner_sources"][stage]
    for backend in ("comsol", "simion"):
        if backend in result and "owner_sources" in result[backend]:
            result[backend] = _stage_implementation(result[backend], stage)
    if stage == "trace" and "trace_application_sha256" in implementation:
        result["trace_application_sha256"] = implementation["trace_application_sha256"]
    return result


def _assembly(inputs: dict):
    from msplatform.applications.assembly_fields import _request_assembly
    return _request_assembly(inputs)


def _simion_assembly_pulse_selected(inputs):
    return (inputs['particle_tracer'] == 'simion' and inputs['field_source']['kind'] == 'simion_native'
            and inputs['numerics'].get('geometry', {}).get('representation') == 'assembly_background')


def _run_simion_assembly_pulse_stages(inputs, instrument, particles, *, context, invoke, stage_cache,
                                    implementation, resources, pilot=None, selection=None, parallel=False, dispatch_profiles=(), recovery_reference=None):
    from msplatform.applications import simion_operations as simion
    from msplatform.applications.assembly_fields import compile_simion_pulse_assembly
    from msplatform.results.artifacts import open_artifact

    request = native_trace_request.NativeTraceRequest(inputs)
    compiled, instance_ids = compile_simion_pulse_assembly(request)
    declared = inputs['field_source'].get('assembly_workpoints')
    geometry, fields, keys, receipts = {}, {}, {}, {}
    if declared is not None:
        for role in compiled:
            if role not in declared:
                continue
            for name, kind, output in (('geometry', 'geometry_artifact', geometry), ('fields', 'field_bundle', fields)):
                reference = declared[role][name]['reference']
                key = canonical_json_sha256(dict(stage='assembly_explicit_' + name, role=role,
                    manifest_sha256=reference['manifest']['sha256']))
                output[role], receipts[role + '_' + name] = stage_cache(role + '_' + name, key, kind,
                    lambda: open_artifact(reference, expected_kind=kind), reference)
                receipts[role + '_' + name]['execution_kind'] = 'explicit_reference_validation'
                if output[role].reference != reference:
                    raise ValueError('reused Assembly artifact differs from the declared manifest')
            keys[role] = fields[role].reference['manifest']['sha256']
        if len(fields) < len(compiled):
            simion.validate_assembly_workpoint_sources(inputs, compiled, geometry, fields)
    for role, spec in compiled.items():
        if role in fields:
            continue
        geometry_key = canonical_json_sha256(dict(stage='simion_assembly_raw_pa', compiled=spec,
                                                   implementation=_stage_implementation(implementation, "geometry")))
        geometry[role], receipts[role + '_geometry'] = stage_cache(role + '_geometry', geometry_key,
            'geometry_artifact', lambda: invoke(lambda: simion.build_geometry(spec, context=context)))
        key = canonical_json_sha256(dict(stage='simion_assembly_workpoints', role=role, geometry=geometry_key,
            parent=keys.get('background'), drive=inputs['drive']['groups'],
            numerics=inputs['numerics']['fields'], implementation=_stage_implementation(implementation, 'field')))
        if role == 'background':
            produce = lambda: invoke(lambda: simion.solve_assembly_background(geometry[role], request=request, context=context))
        else:
            produce = lambda: invoke(lambda: simion.solve_assembly_local(geometry[role], request=request,
                instance_id=instance_ids[role], background=fields['background'], context=context))
        fields[role], receipts[role + '_fields'] = stage_cache(role + '_fields', key, 'field_bundle', produce)
        keys[role] = fields[role].reference['manifest']['sha256']
    propagation, observations = _flight_request(inputs, instrument, particles)
    if pilot is not None or selection is not None:
        from msplatform.analysis import pulse_selection
        selector = file_record(Path(pulse_selection.__file__).resolve(), 'required_evidence')
        implementation = dict(implementation, pilot_selector_sha256=selector['sha256'])
    if pilot is not None:
        observations = dict(plane_observations=[], observation_times_us=pilot['candidate_times_us'],
                            assembly_pulse_pilot=pilot)
    if selection is not None:
        key = canonical_json_sha256(dict(stage='held_off_assembly_pilot', reference=selection))
        selected, receipts['pulse_pilot_reference'] = stage_cache('pulse_pilot_reference', key,
            'trajectory_result', lambda: open_artifact(selection, expected_kind='trajectory_result'))
        if selected.reference != selection:
            raise ValueError('selected Assembly pilot differs from the explicitly declared manifest')
    else:
        selected = None
    from msplatform.applications.simion_tracing_execution import assembly_collision_carrier_identity

    workpoints = simion.validate_assembly_workpoint_sources(inputs, compiled, geometry, fields)
    collision_identity = assembly_collision_carrier_identity(compiled, workpoints, executable=context.tools['simion'])
    carrier_key = canonical_json_sha256(collision_identity)
    carriers, receipts['collision_carriers'] = stage_cache('collision_carriers', carrier_key, 'geometry_artifact',
        lambda: invoke(lambda: simion.prepare_assembly_collision_carriers(compiled=compiled, workpoints=workpoints,
            identity=collision_identity, geometry_sources=geometry, field_sources=fields, context=context)))
    clock_files = dict(clock_authority=file_record(resources/'instrument_clock_authority_v1.json'),
                       instrument_epoch=file_record(resources/'instrument_epoch_v1.json'))
    trace_key = _trace_cache_key(field_key=canonical_json_sha256(dict(workpoints=keys, collision_carriers=carrier_key)),
        particles=particle_document(particles),
        propagation=propagation, observations=observations, numerics=inputs['numerics']['tracing']['simion'],
        inputs=inputs, implementation=implementation, tracing_execution=dict(assembly_pulse_selection=selection, parallel=parallel, recovery_reference=recovery_reference))
    trajectory, receipts['trace'] = stage_cache('trace', trace_key, 'trajectory_result', lambda: invoke(lambda:
        simion.trace_assembly_pulse(request, particles, geometry_sources=geometry, field_sources=fields, carriers=carriers,
            propagation=propagation, observations=observations, clock_records=clock_files, context=context,
            selected_pilot=selected, parallel=parallel, dispatch_profiles=dispatch_profiles,
            recovery_reference=recovery_reference)))
    return trajectory, receipts


def _retain_assembly_field_selection(trajectory, trace_receipt):
    """Keep the bounded selected-PA witness after the native Fly bundle is collected."""
    field_selection = trajectory.metadata.get('assembly_field_selection')
    if field_selection is not None:
        product = trajectory.verify_product_record()
        if product is None or product['metadata'].get('assembly_field_selection') != field_selection:
            raise ValueError('selected Assembly PA evidence lacks its verified native product')
        trace_receipt['assembly_field_selection'] = field_selection


def _archive_comsol_detector_contract(trajectory, directory):
    """Freeze the actual guarded native plan; the full field asset may later be collected."""
    import hashlib
    record = trajectory.data_records.get("plan")
    if not isinstance(record, dict):
        raise ValueError("COMSOL trajectory lacks its manifest-bound detector plan")
    payload = trajectory.data_path("plan").read_bytes()
    if len(payload) != record["bytes"] or hashlib.sha256(payload).hexdigest().upper() != str(record["sha256"]).upper():
        raise ValueError("COMSOL trajectory plan differs from its protected record")
    facts_record = trajectory.data_records.get("native_facts")
    if not isinstance(facts_record, dict):
        raise ValueError("COMSOL trajectory lacks its manifest-bound native facts")
    facts = trajectory.data_path("native_facts").read_bytes()
    if len(facts) != facts_record["bytes"] or hashlib.sha256(facts).hexdigest().upper() != str(facts_record["sha256"]).upper():
        raise ValueError("COMSOL trajectory facts differ from their protected record")
    plan = json.loads(payload.decode("utf-8-sig"))
    if not isinstance(plan, dict) or "detector_active_face" not in plan:
        raise ValueError("COMSOL plan lacks an explicit detector face declaration")
    face = plan["detector_active_face"]
    if face is not None and not isinstance(face, dict):
        raise ValueError("COMSOL detector face must be an explicit object or null")
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "detector_plan.json").write_bytes(payload)
    (directory / "detector_native_facts.json").write_bytes(facts)
    _write(directory / "detector_contract.json", {"schema_version": 2, "role": "public_native_detector_contract",
        "particle_tracer": "comsol", "source_reference": copy.deepcopy(trajectory.reference),
        "source_plan_sha256": str(record["sha256"]).upper(),
        "source_facts_sha256": str(facts_record["sha256"]).upper(), "detector_active_face": copy.deepcopy(face)})


def compile_sds_inputs(inputs, instrument):
    """Plan the frozen SDS inputs before admitting CFD data or starting a stage."""
    from msplatform.adapters.simion.dual_cone_model_projection import plan_geometry_stage
    from msplatform.applications.dual_cone_native import plan_model_stage
    from msplatform.assembly.dual_cone_source_placement import source_placement
    from msplatform.adapters.simion.dual_cone_geometry import device_placement
    from msplatform.inputs.dual_cone_tracing import project_sds_numerics, validate_sds_physics, validate_sds_release

    if inputs["gas_environment"]["status"] != "sds":
        raise ValueError("SDS planning requires an explicitly selected SDS environment")
    scope = instrument.composition_plan["scope"]["instance_ids"]
    if scope != ["dual_cone"] or instrument.components["dual_cone"].provider_id != "dual_cone_tandem_quadrupole":
        raise ValueError("SDS planning requires the actual single dual-cone Assembly")
    resolved = instrument.components["dual_cone"].resolved_design
    numerics = project_sds_numerics(inputs, inputs["recording"])
    source = validate_sds_release(inputs["resolved_release"])
    interface, collision = validate_sds_physics(inputs)
    placement = inputs["composition"]["instances"][0]["transform"]
    geometry = plan_geometry_stage(resolved=resolved, numerics=numerics, placement=placement)
    physics = {name: inputs["physics"][name] for name in ("field_model", "boundary_policy")}
    clock = {**inputs["resolved_release"]["clock"], **inputs["drive"]["clock"]}
    model = plan_model_stage(geometry["projection"], electric_field=inputs["drive"]["dual_cone_electric_field"],
                             clock=clock, physics=physics, placement=placement)
    source_to_device = inputs["model_input_sources"].get("source_to_device")
    source_world, _ = source_placement(source, device_placement(resolved, numerics, placement),
                                       source_to_device=source_to_device)
    return {"resolved": resolved, "numerics": numerics, "source": source, "interface": interface,
            "collision_science": collision, "placement": placement, "source_to_device": source_to_device,
            "geometry_plan": geometry,
            "model_plan": model, "source_frame_id": source_world.to_frame_id}


def _materialize_sds_inputs(inputs, directory):
    """Write only authenticated frozen small SDS inputs for the existing stage owner."""
    from msplatform.inputs.dual_cone_tracing import (project_sds_numerics, sds_environment_bytes,
                                               sds_resource_identities, validate_sds_physics,
                                               validate_sds_release, validate_sds_resources)

    snapshots = inputs["resource_snapshots"]["sds"]
    digest = inputs["gas_environment"]["sha256"]
    validate_sds_resources(snapshots, digest)
    interface, collision = validate_sds_physics(inputs)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    sds_dir = directory / "sds"
    sds_dir.mkdir()
    identities = sds_resource_identities(snapshots, digest)
    for name in identities:
        (sds_dir / name).write_bytes(base64.b64decode(snapshots[name]["bytes_base64"], validate=True))
    source_path, numerics_path, interface_path = (directory / name for name in
                                                    ("source.json", "numerics.json", "interface.json"))
    _write(source_path, validate_sds_release(inputs["resolved_release"]))
    _write(numerics_path, project_sds_numerics(inputs, inputs["recording"]))
    _write(interface_path, interface)
    return {"source_path": source_path, "numerics_path": numerics_path, "interface_path": interface_path,
            "sds_dir": sds_dir, "identities": identities, "collision_science": collision,
            "environment_bytes": sds_environment_bytes(snapshots, digest),
            "gas_field_reference": copy.deepcopy(snapshots["sds_gas_field"]["reference"])}


def _native_host_available(context, *, check_host, simion=False, comsol=False, process_runtime=True):
    from msplatform.io.executable_files import missing_executable_files

    if context is None or not check_host:
        return None
    paths = {}
    if process_runtime:
        paths.update(python=context.python_executable, powershell=context.powershell_executable)
    if simion:
        paths['simion'] = context.tools.get('simion')
    if comsol:
        from msplatform.adapters.comsol.tool_paths import comsol_tool_paths

        paths.update(comsol_tool_paths(context.tools, include_solver_binary=True))
    return not missing_executable_files(paths)


def _preflight_sds(inputs, instrument, *, context, artifact_store, check_host=True):
    """Compile SDS authoring and admit the actual CFD source when a context is supplied."""
    from msplatform.applications.dual_cone_native import admit_sds_gas_field
    from msplatform.inputs.dual_cone_tracing import sds_environment_bytes
    from msplatform.applications.simion_source_admission import guard_simion_native_source

    plan = compile_sds_inputs(inputs, instrument)
    closure = inputs["resource_snapshots"]["sds"]
    available = None
    source_status = "not_checked_without_context"
    if context is not None:
        reference = closure["sds_gas_field"]["reference"]
        with guard_simion_native_source(reference, expected_kind="gas_field",
                expected_artifact_root=context.workspace / "artifacts", artifact_store=artifact_store) as gas:
            admit_sds_gas_field(gas.reference,
                environment_bytes=sds_environment_bytes(closure, inputs["gas_environment"]["sha256"]),
                resolved=plan["resolved"], interface=plan["interface"])
        source_status = "guarded_and_admitted"
        available = _native_host_available(context, check_host=check_host, simion=True)
    return {"field_source": "simion_native", "particle_tracer": "simion",
            "field_assembly_strategy": "native_domain_composition", "implemented": True,
            "host_available": available, "native_verified": False, "verification_scope": "scientific_compilation_only",
            "assembly_id": inputs["assembly"]["assembly_id"], "gas_source_admission": source_status,
            "limitations": ["SDS observations are actual callback samples, not a uniform or exact time grid",
                            "actual native field and particle execution require separate qualification"]}


def _run_sds_stages(inputs, instrument, frozen_sds, gas, *, store, stack, context, claims, calls, account, invoke,
                    implementation, clock_authority_reference):
    """Run existing dual-cone stage owners with an already guarded CFD source."""
    from msplatform.applications import dual_cone_native
    from msplatform.applications.dual_cone_native import admit_sds_gas_field

    plan = compile_sds_inputs(inputs, instrument)
    _, _, _, admitted = admit_sds_gas_field(gas.reference, environment_bytes=frozen_sds["environment_bytes"],
                                             resolved=plan["resolved"], interface=plan["interface"])
    raw_root = context.workspace / "artifacts"
    receipts = {}
    def stage(name, identity, produce, kind, *, detector_required=True):
        stage_implementation = _stage_implementation(implementation, "field" if name == "fields" else name)
        key = canonical_json_sha256({"stage": "dual_cone_" + name, "identity": identity,
                                     "implementation": stage_implementation})
        artifact, receipt = _native_reference(store, stack, key, lambda: invoke(produce), kind=kind,
            raw_root=raw_root, claims=claims, calls=calls, account=account, detector_required=detector_required)
        receipts[name] = receipt
        return artifact, key

    geometry, geometry_key = stage("geometry", plan["geometry_plan"],
        lambda: dual_cone_native.build_geometry(resolved=plan["resolved"], numerics=plan["numerics"],
                                                placement=plan["placement"], context=context), "geometry_artifact")
    model, model_key = stage("model", {"geometry": geometry_key, "plan": plan["model_plan"],
                                      "clock": inputs["resource_snapshots"]["instrument_epoch_v1.json"]["sha256"]},
        lambda: dual_cone_native.prepare_model(geometry, electric_field=inputs["drive"]["dual_cone_electric_field"],
            clock=plan["model_plan"]["projection"]["clock"], physics=plan["model_plan"]["projection"]["physics"],
            clock_authority_reference=clock_authority_reference, placement=plan["placement"], context=context), "prepared_model")
    field, field_key = stage("fields", {"model": model_key, "numerics": inputs["numerics"]["fields"]},
        lambda: dual_cone_native.solve_fields(model, numerics=plan["numerics"], context=context), "field_bundle")
    gas_identity = {"manifest_sha256": gas.reference["manifest"]["sha256"],
                    "product_id": gas.reference["product_id"]}
    identity = {"field": field_key, "gas": gas_identity, "source": plan["source"],
                "placement": plan["placement"], "source_to_device": plan["source_to_device"],
                "numerics": plan["numerics"], "collision": plan["collision_science"],
                "sds_sources": frozen_sds["identities"], "recording": inputs["recording"],
                "species": inputs["species"], "clock": inputs["resolved_release"]["clock"]}
    clock = {"basis": "experiment_relative", "unit": "s", **inputs["resolved_release"]["clock"]}
    trajectory, _ = stage("trace", identity,
        lambda: dual_cone_native._trace_from_saved_fields(field, gas_field_reference=gas.reference,
            source_spec_path=frozen_sds["source_path"], numerics_path=frozen_sds["numerics_path"],
            collision_science=plan["collision_science"], interface_path=frozen_sds["interface_path"],
            collision_sds_dir=frozen_sds["sds_dir"], context=context, placement=plan["placement"],
            source_to_device=plan["source_to_device"], canonical_result={"species": inputs["species"][0],
                "frame_id": plan["source_frame_id"], "clock": clock},
            expected_gas_environment=admitted.to_dict(), expected_sds_records=frozen_sds["identities"],
            frozen_environment_bytes=frozen_sds["environment_bytes"]), "trajectory_result", detector_required=False)
    return trajectory, receipts


def _focus_projection_options(inputs, model):
    profile = inputs["component_requests"]["oa"]["design"]["geometry_profile"]
    cell = inputs["numerics"]["geometry"]["component_domains"]["oa"]["cell_mm_xyz"]
    return dict(geometry_profile=profile, mesh_mm_per_gu=[cell[axis] for axis in "xyz"],
                clock=model.document["drive"]["clock"])


def _guarded_focus_authority(inputs, model, *, resource_root, stack):
    """Recompute focus authority from the frozen author under both file guards."""
    from importlib.resources import files
    from msplatform.io.file_identity import guarded_file_identity
    from msplatform.applications.oa_focus_model import project_focus_model

    snapshots = inputs["resource_snapshots"]
    campaign_path = Path(resource_root) / "oa_focus_campaign.json"
    contract_path = Path(str(files("msplatform.components.orthogonal_accelerator").joinpath("component_contract.json")))
    for name, path in (("oa_focus_campaign.json", campaign_path), ("oa_focus_component_contract.json", contract_path)):
        payload = base64.b64decode(snapshots[name]["bytes_base64"], validate=True)
        identity = snapshots[name]["sha256"]
        stack.enter_context(guarded_file_identity(path, expected_bytes=len(payload), expected_sha256=identity))
    projected = project_focus_model(campaign_path, **_focus_projection_options(inputs, model))
    if projected["model"].document != model.document:
        raise ValueError("OA focus campaign projection differs from the selected native model")
    return projected["observations"]


def _hs1_request(inputs, resource_root, *, snapshot_bytes=None):
    if inputs["gas_environment"]["status"] == "vacuum":
        return None
    from msplatform.contracts.gas import BoxDomain
    root = Path(resource_root) if snapshot_bytes is None else None
    read = (lambda name: (root / name).read_bytes()) if root is not None else snapshot_bytes
    document = json.loads(read("hs1_request.json").decode("utf-8-sig"))
    def record(key, name):
        if root is not None:
            return file_record(root / name)
        return dict(document[key], sha256=document[key]["sha256"].upper())
    def box(value):
        if set(value) != {"minimum_mm", "maximum_mm", "lower_closed", "upper_closed"}:
            raise ValueError("HS1 box requires explicit bounds and closure")
        return BoxDomain(tuple(value["minimum_mm"]), tuple(value["maximum_mm"]),
                         tuple(value["lower_closed"]), tuple(value["upper_closed"]))
    return dict(bath_domain=box(document["bath_domain"]),
        outer_domain=box(document["outer_domain"]),
        numerics=dict(document["numerics"]), environment_instance_id=document["environment_instance_id"],
        environment_record=record("environment_record", "hs1_environment.json"),
        vendor_record=record("vendor_record", "hs1_vendor.lua"))


def _flight_request(inputs, instrument, particles, *, focus_authority=None):
    selected = inputs["recording"].get("plane_observations")
    focus = "oa_focus_campaign" in inputs["model_input_sources"]
    if focus:
        if selected not in (None, []):
            raise ValueError("OA focus planes come only from the authenticated campaign")
        selected = []
    if selected is None:
        tof = [name for name, component in instrument.components.items() if component.provider_id == "single_reflection_tof"]
        if len(tof) != 1:
            raise ValueError("a inputs without one TOF detector requires explicit plane observations")
        selected = [{"schema_version": 2, "observation_id": "detector", "source_instance_id": tof[0],
                     "surface_id": "detector_active_face", "max_records": len(particle_document(particles)["rows"])}]
    observations = {"plane_observations": copy.deepcopy(selected),
                    "observation_times_us": inputs["recording"]["observation_times_us"]}
    if focus_authority is not None:
        observations["oa_focus_authority"] = copy.deepcopy(focus_authority)
    if "oa_focus_field_mode" in inputs["recording"]:
        if not focus:
            raise ValueError("OA focus field mode requires authenticated focus authority")
        observations["oa_focus_field_mode"] = inputs["recording"]["oa_focus_field_mode"]
    if "field_intervention" in inputs["recording"]:
        observations["field_intervention"] = copy.deepcopy(inputs["recording"]["field_intervention"])
    propagation = {"schema_version": 1, "scope": "continuous_assembly", "stop": None,
                   "consumed_plane_events": [], "end_policy": inputs["numerics"]["tracing"]["end_policy"]}
    if focus:
        propagation["publication_contract"] = "oa_focus_original_birth_si_v1"
        propagation["dynamics"] = {"kinematics": "nonrelativistic", "collisions": "none", "space_charge": "none"}
    if inputs["gas_environment"]["status"] == "hs1":
        propagation["dynamics"] = {"kinematics": "nonrelativistic", "collisions": "hs1", "space_charge": "none"}
    providers = [instrument.components[name].provider_id for name in instrument.composition_plan["scope"]["instance_ids"]]
    if len(providers) == 2 and set(providers) == {"rf_multipole", "ion_processor"}:
        if selected != []:
            raise ValueError("public RF-IP SI tracing requires explicitly empty plane observations")
        propagation["publication_contract"] = "original_birth_si_v1"
    elif (selected == [] and inputs["resolved_release"].get("role") == "canonical_recorded_birth_request"
          and providers.count("ion_processor") == 1 and providers.count("multi_reflection_tof") == 1
          and len(providers) == 2 + providers.count("rf_multipole") and providers.count("rf_multipole") <= 1):
        propagation["publication_contract"] = "original_birth_si_v1"
    return propagation, observations


def _validated_simion_field_reference(inputs):
    """Apply the one inputs and frozen-manifest authority before source access."""
    from msplatform.inputs.native_trace_assets import validate_collision_reference

    inputs = validate_native(inputs)
    source = inputs.get('field_source')
    if not isinstance(source, dict) or set(source) != {'kind', 'reference'} or source['kind'] != 'simion_native':
        raise ValueError('an explicit SIMION native field reference is required')
    return inputs, validate_collision_reference(source['reference'])


def _admit_simion_field_reference(inputs, *, expected_model, field_numerics, artifact=None):
    """Validate author-derived inputs before the scientific field admission."""
    from msplatform.applications.tracing_field_selection import admit_simion_field_reference

    inputs, frozen = _validated_simion_field_reference(inputs)
    authority = json.loads(base64.b64decode(inputs['resource_snapshots']['instrument_clock_authority_v1.json']['bytes_base64']))
    return admit_simion_field_reference(inputs, reference=frozen['reference'],
        clock_authority=authority, expected_model=expected_model, field_numerics=field_numerics, artifact=artifact)


def compile_simion_model(inputs: dict):
    """Recompile a validated native input and frozen clock as its one SIMION model."""
    from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model
    inputs = validate_native(inputs)
    if inputs["particle_tracer"] != "simion":
        raise ValueError("SIMION model requires a resolved native SIMION inputs")
    instrument = _assembly(inputs)
    compiled, physics, split_facts = _compile_simion_geometry(instrument, inputs)
    from msplatform.contracts.pulse import field_reference_drive
    drive = field_reference_drive(drive_with_frozen_clock(inputs))
    provider_designs = split_facts.document['components'] if split_facts is not None else instrument.components_resolved
    return compile_admitted_prepared_model(compiled, provider_designs, drive=drive, physics=physics, split_facts=split_facts)


def _compile_simion_geometry(instrument, inputs):
    """Use the declared exterior in the existing single world PA projection."""
    geometry = inputs['numerics']['geometry']
    physics = inputs['physics']
    if 'field_domain' not in physics:
        split_facts = split_geometry_facts_if_selected(instrument)
        return compile_admitted_simion_geometry(instrument, numerics=geometry, split_facts=split_facts), physics, split_facts

    from msplatform.assembly.electrostatic_domain import ElectrostaticDomain

    if (set(geometry) != {'representation', 'pitch_mm', 'metal_witnesses', 'void_witnesses'}
            or geometry['representation'] != 'neutral_world_collision'):
        raise ValueError('SIMION finite field domain requires one explicit world grid and owns its exterior')
    domain = ElectrostaticDomain.from_document(physics['field_domain'],
        frame_id=instrument.composition_plan['assembly_frame_id'])
    if domain.relative_permittivity != 1 or inputs['gas_environment']['status'] != 'vacuum':
        raise ValueError('SIMION shared zero-normal exterior requires vacuum with relative permittivity one')
    native_boundary = 'native_zero_neumann'
    native_geometry = dict(geometry, domain=dict(frame_id=domain.frame_id, minimum_mm=list(domain.minimum_mm),
        maximum_mm=list(domain.maximum_mm)), boundary=native_boundary)
    compiled = compile_admitted_simion_geometry(instrument, numerics=native_geometry)
    return compiled, dict(field_model=physics['field_model'], boundary_policy=native_boundary), None


def _guard_compensation_sources(inputs, *, stack, context, artifact_store, compensated_model):
    """Hold and revalidate the complete declared fit lineage through consumption."""
    snapshot = inputs["resource_snapshots"].get("compensation_provenance.json")
    if snapshot is None:
        return None
    if context is None or artifact_store is None:
        raise ValueError("compensation provenance requires an execution workspace and ArtifactStore for source validation")
    from msplatform.adapters.simion.model_types import CompiledPreparedModel
    from msplatform.applications.reflectron_response import fit_sampled_axis, plan_compensated_reflectron
    from msplatform.applications.simion_source_admission import guard_simion_native_source
    provenance = json.loads(base64.b64decode(snapshot["bytes_base64"]))
    original = validate_native(provenance["original_request"])
    if original["input_id"] != provenance["original_input_id"]:
        raise ValueError("compensation original trace input identity differs")
    original_model = compile_simion_model(original)
    if original_model.document["model_identity_sha256"] != provenance["original_model_identity_sha256"]:
        raise ValueError("compensation original model identity differs")
    source_asset_ids = set()
    axis = stack.enter_context(guard_simion_native_source(provenance["axis_samples_reference"], expected_kind="axis_response_samples",
        expected_artifact_root=context.workspace / "artifacts", artifact_store=artifact_store, asset_ids=source_asset_ids))
    field = stack.enter_context(guard_simion_native_source(provenance["original_field_reference"], expected_kind="field_bundle",
        expected_artifact_root=context.workspace / "artifacts", artifact_store=artifact_store, asset_ids=source_asset_ids))
    stored_model = CompiledPreparedModel(field.data_path("compiled_model").read_text(encoding="utf-8-sig"))
    if stored_model.document != original_model.document:
        raise ValueError("compensation source field differs from the original trace model")
    binding = axis.metadata["binding"]
    def identity(reference):
        return {"product_id": reference["product_id"],
                "bytes": reference["manifest"]["bytes"], "sha256": reference["manifest"]["sha256"].upper()}
    if (binding["model_identity_sha256"] != provenance["original_model_identity_sha256"]
            or identity(binding["field_reference"]) != identity(field.reference)):
        raise ValueError("compensation axis and original field identity differ")
    fit = fit_sampled_axis(axis)
    if canonical_json_sha256(fit) != canonical_json_sha256(provenance["fit"]):
        raise ValueError("compensation fit differs from the authenticated axis samples")
    if original_model.document["geometry"]["frontend_geometry"]["tof_instance_id"] != provenance["instance_id"]:
        raise ValueError("compensation target differs from the original model")
    plan_compensated_reflectron(field, original_model=original_model, compensated_model=compensated_model,
        expected_downstream_identity=binding["downstream_identity"], expected_grid=binding["grid"],
        expected_frame_id=binding["frame_id"], fit=fit, regularization=fit["fit"]["regularization"])
    return {"declared": provenance, "source_asset_ids": sorted(source_asset_ids),
            "axis_owner": _native_owner_evidence(artifact_store, axis),
            "field_owner": _native_owner_evidence(artifact_store, field)}


def _require_oa_focus_contrast_ready():
    raise ValueError("OA focus field contrast is not yet validated for public execution")


def preflight_native(inputs: dict, *, context=None, artifact_store=None, check_host=True) -> dict:
    """Check scientific compilation independently of host availability/native evidence."""
    inputs = validate_native(inputs)
    selected = (inputs["field_source"]["kind"], inputs["particle_tracer"], inputs["field_assembly_strategy"])
    if ("compensation_provenance.json" in inputs["resource_snapshots"]
            and selected != ("simion_native", "simion", "native_domain_composition")):
        raise ValueError("compensation provenance requires the SIMION native field strategy")
    if selected not in {("simion_native", "simion", "native_domain_composition"),
                        ("simion_native", "simion", "sampled_joint_field"),
                        ("comsol_native", "comsol", "joint_solve"),
                        ("comsol_native", "simion", "sampled_joint_field")}:
        raise ValueError("native public execution is not yet implemented for this field/tracer/assembly combination")
    instrument = _assembly(inputs)
    providers = [instrument.components[name].provider_id for name in instrument.composition_plan["scope"]["instance_ids"]]
    split = (providers.count("orthogonal_accelerator") == 1 and providers.count("single_reflection_tof") == 1
             and all(name in {"orthogonal_accelerator", "single_reflection_tof", "rf_multipole"} for name in providers)
             and providers.count("rf_multipole") <= 1)
    ip_mr = (providers.count("ion_processor") == 1
             and providers.count("multi_reflection_tof") == 1
             and all(name in {"ion_processor", "multi_reflection_tof", "rf_multipole"} for name in providers)
             and providers.count("rf_multipole") <= 1)
    local_mr = providers == ["multi_reflection_tof"]
    focus = providers == ["orthogonal_accelerator"] and "oa_focus_campaign.json" in inputs["resource_snapshots"]
    rf_ip = len(providers) == 2 and set(providers) == {"rf_multipole", "ion_processor"}
    if inputs["gas_environment"]["status"] == "sds":
        return _preflight_sds(inputs, instrument, context=context, artifact_store=artifact_store, check_host=check_host)
    if ("field_intervention" in inputs["recording"] or "field_interventions" in inputs["recording"]) and not split:
        raise ValueError("field intervention requires the actual split OA and TOF assembly")
    discovery = inputs.get("drive", {}).get("pulse", {}).get("mode") == "discover"
    if discovery and (not split or selected != ("simion_native", "simion", "native_domain_composition")
                      or inputs["resolved_release"].get("role") == "canonical_mass_scan_request"):
        raise ValueError("discovery requires one original-birth split SIMION native-field cohort")
    if not split and not ip_mr and not local_mr and not rf_ip and not focus:
        raise ValueError("native execution requires a supported split TOF, RF-IP, IP-MR, local MR or focus assembly")
    if "oa_focus_field_modes" in inputs["recording"]:
        if not focus:
            raise ValueError("OA focus field modes require the independent authenticated OA scope")
        _require_oa_focus_contrast_ready()
    if focus:
        if (selected != ("simion_native", "simion", "native_domain_composition")
                or inputs["gas_environment"]["status"] != "vacuum" or "reference" in inputs["field_source"]
                or inputs["recording"].get("plane_observations") not in (None, [])):
            raise ValueError("OA focus requires its native field, vacuum and campaign-derived planes")
    if rf_ip and (selected != ("simion_native", "simion", "native_domain_composition")
                  or inputs["gas_environment"]["status"] != "hs1"
                  or inputs["recording"].get("plane_observations") != []):
        raise ValueError("RF-IP requires its native field producer, HS1 and explicit empty plane observations")
    if local_mr and (selected != ("simion_native", "simion", "sampled_joint_field")
                     or "local_scope" not in inputs
                     or "reference" not in inputs["field_source"] or inputs["gas_environment"]["status"] != "vacuum"
                     or "plane_observations" not in inputs["recording"]):
        raise ValueError("local MR requires explicit scope, sampled SIMION field, vacuum and plane observations")
    if ip_mr and (selected != ("simion_native", "simion", "sampled_joint_field")
                  or "reference" not in inputs["field_source"] or inputs["gas_environment"]["status"] != "hs1"):
        raise ValueError("IP-MR requires an explicit sampled SIMION field reference and HS1 environment")
    if split and selected == ("simion_native", "simion", "sampled_joint_field"):
        raise ValueError("split TOF requires its declared native-domain field strategy")
    if split and inputs["gas_environment"]["status"] != "vacuum":
        raise ValueError("split TOF native tracing currently requires explicit vacuum")
    if _simion_assembly_pulse_selected(inputs):
        from msplatform.adapters.simion.tracing_program import validate_native_flight
        from msplatform.applications.assembly_fields import compile_simion_pulse_assembly
        if (not split or len(providers) != 2 or inputs['drive']['pulse']['mode'] != 'timed'
                or inputs['recording']['mode'] != 'observation_times'
                or set(inputs['recording']) - {'mode', 'observation_times_us', 'plane_observations'}
                or inputs['resolved_release'].get('role') == 'canonical_mass_scan_request'):
            raise ValueError('Assembly PA tracing requires the timed independent OA and TOF original-birth cohort')
        if any(row['species_kind'] == 'electron' for row in inputs['species']):
            raise ValueError('SIMION native electron tracing is not yet validated')
        _, local_names = compile_simion_pulse_assembly(native_trace_request.NativeTraceRequest(inputs))
        if inputs['resolved_release'].get('source_component_id') != local_names['oa']:
            raise ValueError('Assembly pulse trace requires original births from the selected accelerator')
        validate_native_flight(dict(inputs['numerics']['tracing']['simion'], maximum_flight_us=1,
                                    pulse=inputs['drive']['pulse']), requires_rf=False)
        available = _native_host_available(context, check_host=check_host, simion=True, process_runtime=False)
        return {'field_source': selected[0], 'particle_tracer': selected[1], 'field_assembly_strategy': selected[2],
                'implemented': True, 'host_available': available, 'native_verified': False,
                'verification_scope': 'scientific_compilation_only', 'assembly_id': inputs['assembly']['assembly_id'],
                'limitations': ['one whole-assembly background plus one disjoint local PA per component',
                                'actual native field, active-window and particle evidence require execution']}
    if selected[0] == "comsol_native":
        scalar = selected[1] == "simion"
        if scalar:
            from msplatform.applications.scalar_world_tracing import compile_scalar_inputs
            admission = compile_scalar_inputs(inputs)
            if context is not None:
                root = (context.workspace / "artifacts").resolve()
                if any(root not in admission[name].manifest_location.resolve().parents
                       for name in ("background", "on", "prepared", "geometry", "collision")):
                    raise ValueError("scalar source owners must belong to the explicit execution workspace artifact root")
        else:
            from msplatform.applications.comsol_tracing import compile_trace_requirements
            for particles in realize_particle_release(inputs["resolved_release"]):
                compile_trace_requirements(inputs, instrument, particles)
        available = _native_host_available(context, check_host=check_host, simion=scalar, comsol=True)
        return {"field_source": selected[0], "particle_tracer": selected[1], "field_assembly_strategy": selected[2],
                "implemented": True, "host_available": available, "native_verified": False,
                "verification_scope": "scientific_compilation_only", "assembly_id": inputs["assembly"]["assembly_id"],
                "limitations": (["explicit frozen OFF/ON source and collision carrier; no Compute or Refine fallback",
                                  "sample support and numerical accuracy require actual native qualification"] if scalar else
                                ["one common birth time and species per native batch; no RF",
                                "dual-solver comparison requires matching exterior and interior field domains",
                                "actual native fields and particle tracing remain separately qualified"])}
    from msplatform.adapters.simion.assembly_fields import plan_fields_execution
    from msplatform.adapters.simion.model_execution import _validate_model_clock_epoch
    model = compile_simion_model(inputs)
    _validate_model_clock_epoch(model.document, lambda: json.loads(base64.b64decode(
        inputs["resource_snapshots"]["instrument_epoch_v1.json"]["bytes_base64"])).get("instrument_time_us"))
    from msplatform.applications.simion_tracing_plan import (
        _plan_tracing_execution, compile_focus_observation_planes,
    )
    from msplatform.applications.capability_planning import validate_native_trace_plan
    # Admission protects the selected field throughout planning; no native process is started.
    with ExitStack() as stack:
        _guard_compensation_sources(inputs, stack=stack, context=context, artifact_store=artifact_store,
                                    compensated_model=model)
        selected_field = None
        if ip_mr or local_mr:
            if inputs["numerics"]["fields"] != {"mode": "frozen_sampled_field"}:
                raise ValueError("IP-MR requires explicitly frozen sampled-field numerics")
        else:
            plan_fields_execution(model, numerics=inputs["numerics"]["fields"],
                field_facts=admit_split_field_facts(model, rf_reference_voltage_v=inputs["numerics"]["fields"].get("rf_reference_voltage_v")))
        if 'reference' in inputs['field_source']:
            if context is None:
                raise ValueError('explicit SIMION field reference requires an execution workspace for owner validation')
            from msplatform.applications.simion_source_admission import guard_simion_native_source
            inputs, frozen = _validated_simion_field_reference(inputs)
            selected_field = stack.enter_context(guard_simion_native_source(frozen['reference'], expected_kind='field_bundle',
                                             expected_artifact_root=context.workspace/'artifacts', artifact_store=artifact_store))
            _admit_simion_field_reference(inputs, expected_model=model, field_numerics=inputs['numerics']['fields'], artifact=selected_field)
        snapshots = inputs["resource_snapshots"]

        def snapshot_bytes(name):
            return base64.b64decode(snapshots[name]["bytes_base64"])

        # Both the realization and its independent comparison use the same frozen bytes.
        recorded_birth_snapshot = snapshot_bytes(RECORDED_BIRTH_RESOURCE) if RECORDED_BIRTH_RESOURCE in snapshots else None
        focus_testplane_record = None
        focus_planes = []
        if focus:
            from msplatform.applications.oa_focus_model import _compile_focus_projection, _component_contract_path
            from msplatform.io.strict_json import parse_json_object

            campaign = parse_json_object(snapshot_bytes("oa_focus_campaign.json"), source="frozen OA focus campaign")
            contract_name = "oa_focus_component_contract.json"
            contract_bytes = snapshot_bytes(contract_name)
            if check_host:
                from msplatform.io.file_identity import guarded_file_identity

                stack.enter_context(guarded_file_identity(_component_contract_path(), expected_bytes=len(contract_bytes),
                                                           expected_sha256=snapshots[contract_name]["sha256"]))
            contract = parse_json_object(contract_bytes, source="frozen OA component contract")
            projected = _compile_focus_projection(campaign, component_contract=contract, **_focus_projection_options(inputs, model))
            if projected["model"].document != model.document:
                raise ValueError("OA focus campaign projection differs from the selected native model")
            focus_plane_facts = projected["plane_facts"]
            if check_host:
                from msplatform.io.executable_files import missing_executable_files

                if context is None or missing_executable_files({'simion': context.tools.get('simion')}):
                    raise ValueError("OA focus preflight requires an explicit SIMION executable and TestPlane")
                testplane = Path(context.tools["simion"]).resolve().parent / "examples/test_plane/testplanelib.lua"
                if missing_executable_files({"TestPlane": testplane}):
                    raise ValueError("OA focus preflight requires the installed SIMION TestPlane library")
                focus_testplane_record = file_record(testplane, "required_evidence")
                stack.enter_context(guarded_file_identity(testplane, expected_bytes=focus_testplane_record["bytes"],
                                                           expected_sha256=focus_testplane_record["sha256"]))
        hs1 = _hs1_request(inputs, None, snapshot_bytes=snapshot_bytes)
        hs1_source = ((snapshot_bytes("hs1_vendor.lua"), snapshot_bytes("hs1_environment.json"))
                      if hs1 is not None else None)
        for particles in _realize_particle_release(inputs["resolved_release"],
                                                  recorded_birth_snapshot=recorded_birth_snapshot):
            propagation, observations = _flight_request(inputs, instrument, particles)
            if discovery:
                author = copy.deepcopy(inputs["drive"]["pulse"])
                observations["observation_times_us"] = author["candidate_times_us"]
                observations["pulse_discovery"] = {"phase": "discovery", "author": author}
            if focus:
                planes = compile_focus_observation_planes(model, particles=particle_document(particles),
                    propagation=propagation, observations=observations,
                    numerics=inputs["numerics"]["tracing"]["simion"], focus_plane_facts=focus_plane_facts)
                if focus_planes and focus_planes != planes:
                    raise ValueError('OA focus cohorts disagree on the scientific observation planes')
                focus_planes = planes
                continue
            # Preflight uses the same canonical application bindings as trace planning.
            # The adapter still validates inputs; no callback or solver is supplied by the author.
            trace_arguments = dict(model=model, particles=particle_document(particles), clock_records=None,
                propagation=propagation, observations=observations, numerics=inputs["numerics"]["tracing"]["simion"])
            if ip_mr:
                trace_arguments.update(hs1_request=hs1, ip_mr_field_reference=selected_field.reference)
            elif rf_ip:
                trace_arguments["hs1_request"] = hs1
            if local_mr:
                trace_arguments["neutral_sampled_field_reference"] = selected_field.reference
            if recorded_birth_snapshot is not None:
                trace_arguments["_recorded_birth_snapshot"] = recorded_birth_snapshot
            validate_native_trace_plan(_plan_tracing_execution, trace_arguments, _hs1_source=hs1_source)
        if focus_testplane_record is not None:
            from msplatform.io.manifest_records import verify_record

            verify_record("OA focus TestPlane", focus_testplane_record)
    available = _native_host_available(context, check_host=check_host, simion=True)
    return {"field_source": selected[0], "particle_tracer": selected[1], "field_assembly_strategy": selected[2],
            "implemented": True, "host_available": available, "native_verified": False,
            "verification_scope": ("scientific_focus_authority_and_planes" if focus and not check_host else "scientific_compilation_only"),
            "assembly_id": inputs["assembly"]["assembly_id"],
            **({"focus_observation_planes": focus_planes, "focus_testplane_status": "not_checked"} if focus and not check_host else {}),
            "limitations": (["RF-IP uses one original birth cohort and the explicitly declared HS1 model",
                             "native qualification requires a recorded actual run"] if rf_ip else
                            ["IP-MR uses the explicitly published sampled field and declared HS1 model",
                             "native qualification requires a recorded actual run"] if ip_mr else
                            ["local MR uses an explicitly published sampled field and an independent original-birth source",
                             "the authored local scope retains its parent boundary; no upstream continuation is inferred",
                             "native qualification requires a recorded actual run"] if local_mr else
                            ["prescribed electric field; no collisions or self consistency",
                             "native PA domain composition is not a monolithic joint electrostatic solve",
                             "native qualification requires a recorded actual run"])}


def _trace_cache_key(*, field_key, particles, propagation, observations, numerics, inputs, implementation, tracing_execution=None):
    """Bind trajectory reuse to actual cohort, observation and gas authorities."""
    scientific_observations = copy.deepcopy(observations)
    focus = scientific_observations.get("oa_focus_authority")
    if isinstance(focus, dict):
        for name in ("campaign", "component_contract"):
            if isinstance(focus.get(name), dict):
                focus[name].pop("path", None)
    identity = {"stage": "trace", "field": field_key, "particles": particles,
        "propagation": propagation, "observations": scientific_observations,
        "gas_environment": inputs["gas_environment"], "gas_data": inputs["gas_data"],
        "gas_resources": {name: value["sha256"] for name, value in inputs["resource_snapshots"].items()
                          if name.startswith("hs1_")},
        "numerics": numerics, "implementation": _stage_implementation(implementation, "trace")}
    if tracing_execution is not None:
        execution_key = {}
        if tracing_execution.get("parallel"):
            execution_key["parallel"] = True
        if tracing_execution.get("unit_size") is not None:
            execution_key["unit_size"] = tracing_execution["unit_size"]
        predecessor = tracing_execution.get("recovery_reference")
        if predecessor is not None:
            execution_key["recovery_reference"] = {"bytes": predecessor["bytes"], "sha256": predecessor["sha256"].upper()}
        selection = tracing_execution.get("assembly_pulse_selection")
        if selection is not None:
            manifest = selection["manifest"]
            execution_key["assembly_pulse_selection"] = {"product_id": selection["product_id"],
                "bytes": manifest["bytes"], "sha256": manifest["sha256"].upper()}
        if execution_key:
            identity["tracing_execution"] = execution_key
    return canonical_json_sha256(identity)


def _complete_trajectory(artifact, *, detector_required=True) -> bool:
    if artifact.kind != "trajectory_result":
        return True
    data = read_particle_data(artifact.data_path("particle_data_execution_json").parent)
    return (data["execution_status"] == "succeeded" and data["data_integrity"].get("status") == "complete"
            and bool(data["metadata"].get("species"))
            and data["data_integrity"].get("detector_observation", {}).get("status") in
                ({"complete"} if detector_required else {"complete", "not_requested"}))


def _native_owner_evidence(store, artifact):
    """Report only the owner identity already authenticated by the source guard."""
    manifest = copy.deepcopy(artifact.reference['manifest'])
    path = Path(manifest['path']).resolve()
    native_assets = (store.root / 'assets' / 'native_stage').resolve()
    if path.is_relative_to(native_assets):
        from msplatform.execution.native_source_guard import store_manifest_asset
        asset_id = store_manifest_asset(store, path)
        if asset_id is None:
            raise ValueError('native Store manifest path differs from its asset identity')
        return {'kind': 'artifact_store_native_stage', 'asset_id': asset_id, 'manifest': manifest}
    return {'kind': 'protected_external_native_source', 'manifest': manifest}


def _native_reference(store, stack, key, produce, *, kind, raw_root, claims, calls, account, detector_required=True,
                      required_manifest_sha256=None):
    """Verify a tiny cached reference against its real owner before reuse."""
    strict = kind != "trajectory_result"
    with store.production_lock(key) if strict else nullcontext():
        return _resolve_native_reference(store, stack, key, produce, kind, raw_root, claims, calls,
                                         account, detector_required, required_manifest_sha256, strict)


def _resolve_native_reference(store, stack, key, produce, kind, raw_root, claims, calls,
                              account, detector_required, required_manifest_sha256, strict):
    cached = stack.enter_context(store.claim_key(key, strict=strict))
    from msplatform.applications.simion_source_admission import guard_simion_native_source
    if cached is not None:
        asset_id, path = cached
        try:
            reference = json.loads((path / "reference.json").read_text(encoding="utf-8"))
            artifact = stack.enter_context(guard_simion_native_source(reference, expected_kind=kind,
                                                               expected_artifact_root=raw_root, artifact_store=store))
            if not _complete_trajectory(artifact, detector_required=detector_required):
                artifact = None
        except (ValueError, OSError, KeyError):
            if strict:
                raise
            artifact = None
        if artifact is not None:
            if (required_manifest_sha256 is not None and
                    artifact.reference['manifest']['sha256'].upper() != required_manifest_sha256):
                raise ValueError('Pinned native manifest differs from the verified producer')
            token, _ = stack.enter_context(store.claim_token(asset_id))
            claims.append(token)
            return artifact, {"asset_id": asset_id, "task_key": key, "reused": True,
                              "producer_owner": _native_owner_evidence(store, artifact)}
    if produce is None or required_manifest_sha256 is not None:
        raise ValueError('Pinned native producer is missing or ineligible; rebuilding is disabled')
    calls.append(key)
    from msplatform.execution.owner import managed_native_store
    with managed_native_store(store, task_key=key, lifetime=stack, account=account):
        artifact = produce()
    artifact = stack.enter_context(guard_simion_native_source(artifact.reference, expected_kind=kind,
                                                       expected_artifact_root=raw_root, artifact_store=store))
    if not _complete_trajectory(artifact, detector_required=detector_required):
        return artifact, {"asset_id": None, "task_key": key, "reused": False,
                          "producer_owner": _native_owner_evidence(store, artifact),
                          "cache_status": "ineligible_incomplete_or_failed"}
    work = store.new_work()
    _write(work / "reference.json", artifact.reference)
    account(work)
    asset_id, _ = stack.enter_context(store.put_asset_claimed("native_reference", key, work, retention="cache"))
    token, _ = stack.enter_context(store.claim_token(asset_id))
    claims.append(token)
    return artifact, {"asset_id": asset_id, "task_key": key, "reused": False,
                      "producer_owner": _native_owner_evidence(store, artifact)}


def _author_sha256(work):
    path = work / 'author.json'
    return file_sha256(path) if path.is_file() else None


def run_native_trace(request: native_trace_request.NativeTraceRequest, *, context, artifact_root,
                      high_water_bytes=None, low_water_bytes=None, safety_bytes=0,
                      reserve_bytes=0, source_revision=None, cancelled=None, tracing_execution=None, field_policy="auto") -> dict:
    """Execute frozen native inputs through their existing owners and Store.

    field_policy governs native field production, not particle propagation.
    auto admits a producer on a clean miss, reuse_only refuses a miss, and
    rebuild isolates a fresh generation without replacing a published one.
    """
    if not isinstance(request, native_trace_request.NativeTraceRequest):
        raise TypeError('native execution requires a NativeTraceRequest')
    if context is None:
        raise ValueError("native execution requires an explicit ExecutionContext")
    if cancelled is not None:
        raise ValueError("native callback cancellation is not implemented; managed owner cancellation applies")
    inputs = request.to_dict()
    if field_policy not in ("auto", "reuse_only", "rebuild"):
        raise ValueError("Invalid native field policy")
    if field_policy != "auto":
        source = inputs["field_source"]
        if inputs["gas_environment"]["status"] == "sds":
            raise ValueError("SDS does not support a field policy override")
        if field_policy == "rebuild" and ("reference" in source or "assembly_workpoints" in source):
            raise ValueError("Rebuild conflicts with explicit field sources")
        if field_policy == "reuse_only" and source["kind"] == "comsol_native" and "reference" not in source:
            raise ValueError("COMSOL reuse_only requires a solved basis; a prepared model would solve again")

    if tracing_execution is not None:
        primary = set(tracing_execution) if isinstance(tracing_execution, dict) else set()
        pulse_controls = primary & {"assembly_pulse_pilot", "assembly_pulse_selection"}
        assembly_pulse = _simion_assembly_pulse_selected(inputs)
        if assembly_pulse and isinstance(tracing_execution, dict):
            if len(pulse_controls) > 1 or primary - pulse_controls - {"parallel", "dispatch_profiles", "recovery_reference"}:
                raise ValueError("Assembly pulse controls permit one pilot or selection and either parallel dispatch or recorded recovery")
            if "dispatch_profiles" in primary and not tracing_execution.get("parallel"):
                raise ValueError("Assembly dispatch profiles require parallel tracing")
        if pulse_controls and len(pulse_controls) == 1 and not primary - pulse_controls - {"parallel", "dispatch_profiles", "recovery_reference"}:
            frozen = inputs["field_source"].get("assembly_workpoints", {})
            if (not _simion_assembly_pulse_selected(inputs) or set(frozen) != {"background", "oa", "tof"}
                    or inputs["drive"]["pulse"]["mode"] != "timed"):
                raise ValueError("Assembly pulse controls require all six original workpoint references")
            if "assembly_pulse_pilot" in primary:
                from msplatform.contracts.pulse import field_reference_drive
                pilot = tracing_execution["assembly_pulse_pilot"]
                if not isinstance(pilot, dict) or set(pilot) != {"candidate_times_us", "width_us"}:
                    raise ValueError("Assembly held-OFF pilot requires explicit candidate times and rectangular width")
                field_reference_drive({"pulse": dict(mode="discover", **pilot)})
            else:
                from msplatform.io.manifest_records import validate_file_record
                selection = tracing_execution["assembly_pulse_selection"]
                if (not isinstance(selection, dict) or set(selection) != {"manifest", "product_id"}
                        or selection["product_id"] != "trajectory"
                        or not Path(validate_file_record(selection["manifest"], "held-OFF pilot manifest")["path"]).is_absolute()):
                    raise ValueError("Assembly pulse selection requires an explicit trajectory manifest")
        elif (not isinstance(tracing_execution, dict)
                or primary - {"parallel", "unit_size", "recovery_reference", "dispatch_profiles"}):
            raise ValueError("tracing_execution permits only parallel, unit_size, recovery_reference and dispatch_profiles")
        tracing_execution = copy.deepcopy(tracing_execution)
        parallel = tracing_execution.get("parallel", False)
        if type(parallel) is not bool or (parallel and primary & {"unit_size", "recovery_reference"}):
            raise ValueError("parallel tracing requires a boolean and cannot change a fixed recovery partition")
        unit_size = tracing_execution.get("unit_size")
        if unit_size is not None and (type(unit_size) is not int or unit_size <= 0):
            raise ValueError("tracing execution unit_size must be a positive integer")
        profiles = tracing_execution.get("dispatch_profiles", [])
        if not isinstance(profiles, list) or any(not isinstance(row, dict) for row in profiles):
            raise ValueError("tracing execution dispatch_profiles must be an explicit list of objects")
        recovery = tracing_execution.get("recovery_reference")
        if recovery is not None:
            if (not isinstance(recovery, dict) or not isinstance(recovery.get("path"), str)
                    or not Path(recovery["path"]).is_absolute() or type(recovery.get("bytes")) is not int
                    or recovery["bytes"] < 0 or not isinstance(recovery.get("sha256"), str)
                    or len(recovery["sha256"]) != 64
                    or any(c not in "0123456789abcdefABCDEF" for c in recovery["sha256"])):
                raise ValueError("tracing execution recovery requires an absolute manifest file record")
        if not pulse_controls and (
                inputs["particle_tracer"] != "simion" or inputs["field_source"]["kind"] != "simion_native"
                or inputs["gas_environment"]["status"] == "sds"
                or inputs["resolved_release"].get("role") == "canonical_mass_scan_request"
                or inputs["drive"].get("pulse", {}).get("mode") == "discover"
                or "oa_focus_campaign" in inputs["model_input_sources"]
                or "field_intervention" in inputs["recording"] or "field_interventions" in inputs["recording"]):
            raise ValueError("tracing execution controls require one non-discovery SIMION native cohort")
    if source_revision is not None:
        import re
        if not re.fullmatch(r"[0-9a-fA-F]{40}", source_revision):
            raise ValueError("source_revision must be an explicit full repository SHA")
    if type(reserve_bytes) is not int or reserve_bytes <= 0:
        raise ValueError("native scientific outputs require an explicit positive reserve_bytes budget")
    store = ArtifactStore(artifact_root, high_water_bytes=high_water_bytes,
                          low_water_bytes=low_water_bytes, safety_bytes=safety_bytes)
    # The raw native owner and this Store must never govern the same payload.
    raw_root = (context.workspace / "artifacts").resolve()
    if store.root == raw_root or raw_root in store.root.parents or store.root in raw_root.parents:
        raise ValueError("native ArtifactStore and existing native owner roots must be disjoint")
    report = preflight_native(inputs, context=context, artifact_store=store)
    if not report["host_available"]:
        raise ValueError("selected native execution tools are unavailable")
    run_id, work = store.begin_run(scope=inputs["assembly"]["name"], operation="particle-tracing")
    with store.run_writer(run_id):
        try:
            with store.reserve(reserve_bytes) as reservation:
                store.mark_running(run_id)
                account = _growth_accountant(store, reservation, reserve_bytes, work)
                if request.source_bytes is not None:
                    (work / "author.json").write_bytes(request.source_bytes)
                if tracing_execution is not None:
                    _write(work / "tracing_execution.json", tracing_execution)
                _write(work / "resolved.json", inputs)
                _write(work / "preflight.json", dict(report, field_policy=field_policy))
                account(work)
                _execute(store, inputs, context, run_id, work, reservation, source_revision, account,
                         **({"field_policy": field_policy} if field_policy != "auto" else {}),
                         **({"tracing_execution": tracing_execution} if tracing_execution is not None else {}))
        except BaseException as error:
            status = store.run_status(run_id)["execution_status"]
            if status == "queued":
                store.set_queued_reason(run_id, str(error))
            elif status == "running":
                store.finish_run(run_id, "cancelled" if isinstance(error, KeyboardInterrupt) else "failed", reason=str(error))
            raise
    from msplatform.applications.tracing import inspect_results
    return {"run_id": run_id, "artifact_root": str(store.root), **inspect_results(run_id, artifact_root=store.root)}


from msplatform.execution.owner import store_growth_accountant as _growth_accountant


def _execute_sds(store, inputs, context, run_id, work, reservation, source_revision, account):
    """Publish one original-birth SDS run through the existing managed stage owners."""
    from msplatform.execution.native_artifact_controls import protect_native_controls
    from msplatform.applications.simion_source_admission import guard_simion_native_source
    from msplatform.execution.native_worker_evidence import summarize_native_workers

    frozen_sds = _materialize_sds_inputs(inputs, work / "sds_inputs")
    resources = work / "frozen_resources"
    resources.mkdir()
    for name in ("instrument_clock_authority_v1.json", "instrument_epoch_v1.json"):
        (resources / name).write_bytes(base64.b64decode(inputs["resource_snapshots"][name]["bytes_base64"], validate=True))
    clock_reference = {"contract": file_record(resources / "instrument_clock_authority_v1.json", "required_evidence"),
                       "authority": file_record(resources / "instrument_epoch_v1.json", "required_evidence"),
                       "data_root": str(resources)}
    instrument = _assembly(inputs)
    account(work)
    package = Path(__file__).parents[1]
    implementation = {"trace_application_sha256": file_sha256(__file__),
        "owner_sources": _native_owner_sources(inputs),
        "shared_sources": canonical_json_sha256({path.relative_to(package).as_posix(): file_sha256(path)
            for directory in ("assembly", "components", "contracts", "physics", "results", "particle_release", "fields", "io")
            for path in sorted((package / directory).rglob("*.py")) if path.is_file()}),
        "adapter_sources_sha256": _native_adapter_sources("simion"),
        "native_executable": _executable_records({"simion": context.tools["simion"]})}
    claims, calls = [], []
    with ExitStack() as stack:
        source_assets = set()
        gas = stack.enter_context(guard_simion_native_source(frozen_sds["gas_field_reference"], expected_kind="gas_field",
            expected_artifact_root=context.workspace / "artifacts", artifact_store=store, asset_ids=source_assets))
        frozen = store.new_work()
        _write(frozen / "input.json", inputs)
        account(frozen)
        input_id, _ = stack.enter_context(store.put_asset_claimed("native_input", inputs["input_id"], frozen, retention="cache"))
        token, _ = stack.enter_context(store.claim_token(input_id))
        claims.append(token)
        def invoke(action):
            with protect_native_controls(store, run_id=run_id, claim_ids=tuple(claims),
                                         reservation_ids=(reservation,), work_directory=work):
                return action()
        trajectory, receipts = _run_sds_stages(inputs, instrument, frozen_sds, gas, store=store, stack=stack,
            context=context, claims=claims, calls=calls, account=account, invoke=invoke,
            implementation=implementation, clock_authority_reference=clock_reference)
        data = read_particle_data(trajectory.data_path("particle_data_execution_json").parent)
        plan = compile_sds_inputs(inputs, instrument)
        expected_clock = {"basis": "experiment_relative", "unit": "s", **inputs["resolved_release"]["clock"]}
        if (data["metadata"]["frame_id"] != plan["source_frame_id"] or data["metadata"]["clock"] != expected_clock
                or data["metadata"].get("species") != inputs["species"]
                or len(data["initial_states"]) != plan["source"]["particle_count"]):
            raise ValueError("SDS trajectory differs from the frozen source, species, frame or clock")
        result = TraceResult(**{key: data[key] for key in ("initial_states", "terminal_states", "events", "trajectories",
                                                            "execution_status", "data_integrity")})
        write_particle_data(work, result, metadata={"schema_version": 2, **data["metadata"]})
        reread = read_particle_data(work)
        _write(work / "summary.json", summarize_particle_data(reread))
        _write(work / "native_stages.json", receipts)
        evidence = summarize_native_workers(work)
        for control in evidence["controls"]:
            for record in control["records"].values():
                record["path"] = Path(record["path"]).relative_to(work).as_posix()
        _write(work / "native_worker_evidence.json", evidence)
        _write(work / "provenance.json", {"schema_version": 1, "execution_owner": "native_tracing",
            "author_sha256": _author_sha256(work), "input_id": inputs["input_id"],
            "repository_source": {"sha": source_revision, "status": "declared" if source_revision else "unavailable"},
            "stages": receipts, "stage_productions": calls, "raw_asset_owner": "see_stage_producer_owner",
            "gas_source": _native_owner_evidence(store, gas), "implementation": implementation})
        account(work)
        store.publish_run(work, run_id=run_id, execution_status=reread["execution_status"],
                          required_assets=tuple(sorted(source_assets)),
                          provenance_assets=[input_id, *(row["asset_id"] for row in receipts.values() if row["asset_id"])])


def _execute(store, inputs, context, run_id, work, reservation, source_revision, account, *, tracing_execution=None, field_policy="auto"):
    if inputs["gas_environment"]["status"] == "sds":
        return _execute_sds(store, inputs, context, run_id, work, reservation, source_revision, account)
    from msplatform.applications import simion_operations as simion
    from msplatform.execution.native_artifact_controls import protect_native_controls
    instrument = _assembly(inputs)
    resources = work / "frozen_resources"
    resources.mkdir()
    for name, snapshot in inputs["resource_snapshots"].items():
        if name == "sds":
            continue  # The nested SDS closure is materialized by its authenticated adapter.
        (resources / name).write_bytes(base64.b64decode(snapshot["bytes_base64"]))
    account(work)
    from msplatform.contracts.pulse import field_reference_drive
    drive = field_reference_drive(inputs["drive"])
    drive["clock_authority"] = {"contract": file_record(resources / "instrument_clock_authority_v1.json"),
                                 "data_root": str(resources)}
    comsol = inputs["field_source"]["kind"] == "comsol_native"
    scalar = comsol and inputs["particle_tracer"] == "simion"
    assembly_pulse = _simion_assembly_pulse_selected(inputs)
    if comsol:
        compiled = None
        tool_paths = {"comsol": context.tools["comsol"], "matlab": context.tools["matlab_root"] / "bin/matlab.exe",
                      "launcher": context.tools["comsol_launcher"]}
    else:
        compiled = None
        if not assembly_pulse:
            compiled, simion_physics, _ = _compile_simion_geometry(instrument, inputs)
        tool_paths = {"simion": context.tools["simion"]}
    package = Path(__file__).parents[1]
    shared_sources = canonical_json_sha256({path.relative_to(package).as_posix(): file_sha256(path)
        for directory in ("assembly", "components", "contracts", "physics", "results", "particle_release", "fields", "io")
        for path in sorted((package / directory).rglob("*.py")) if path.is_file()})
    def identity(vendor, paths):
        return {
        "shared_sources": shared_sources,
        "adapter_sources_sha256": _native_adapter_sources(vendor),
        "native_executable": _executable_records(paths)}
    backend_identity = identity("comsol" if comsol else "simion", tool_paths)
    owner_sources = _native_owner_sources(inputs, geometry_role=(None if compiled is None
                                         else compiled.frontend_geometry.get("role")))
    implementation = {"trace_application_sha256": file_sha256(__file__), **backend_identity, "owner_sources": owner_sources}
    if scalar:
        # COMSOL export/support also consume SIMION scalar-payload code; both
        # owners must change identity when that shared implementation changes.
        simion_identity = identity("simion", {"simion": context.tools["simion"]})
        backend_identity["scalar_payload_sources"] = simion_identity["adapter_sources_sha256"]
        from msplatform.applications import scalar_world_tracing as scalar_owner
        bridge_source = file_sha256(Path(scalar_owner.__file__))
        backend_identity["bridge_source"] = bridge_source
        simion_identity["bridge_source"] = bridge_source
        backend_identity["owner_sources"] = owner_sources
        simion_identity["owner_sources"] = owner_sources
        implementation = {"trace_application_sha256": file_sha256(__file__),
                          "comsol": backend_identity,
                          "simion": simion_identity}
    if field_policy == "rebuild":
        implementation["rebuild_run"] = run_id
    calls, receipts, control_ids = [], {}, []
    with ExitStack() as stack:
        compensation = None
        required_assets = []
        recovery = None if tracing_execution is None else tracing_execution.get("recovery_reference")
        if recovery is not None:
            recovery_assets = set()
            from msplatform.execution.native_source_guard import guard_tracing_recovery
            from msplatform.applications.simion_source_admission import guard_simion_native_source
            from msplatform.results.simion_tracing_units import select_tracing_recovery_records
            stack.enter_context(guard_tracing_recovery(store, recovery,
                raw_root=context.workspace / "artifacts", asset_ids=recovery_assets,
                source_guard=guard_simion_native_source, recovery_reader=select_tracing_recovery_records))
            required_assets.extend(sorted(recovery_assets))
        if "compensation_provenance.json" in inputs["resource_snapshots"]:
            compensation = _guard_compensation_sources(inputs, stack=stack, context=context, artifact_store=store,
                                                        compensated_model=compile_simion_model(inputs))
            required_assets.extend(compensation["source_asset_ids"])
        snapshot = store.new_work()
        _write(snapshot / "input.json", inputs)
        account(snapshot)
        input_id, _ = stack.enter_context(store.put_asset_claimed("native_input", inputs["input_id"], snapshot, retention="cache"))
        token, _ = stack.enter_context(store.claim_token(input_id))
        control_ids.append(token)
        focus_authority = None
        if "oa_focus_campaign.json" in inputs["resource_snapshots"]:
            focus_key = canonical_json_sha256({name: inputs["resource_snapshots"][name]["sha256"]
                                             for name in ("oa_focus_campaign.json", "oa_focus_component_contract.json")})
            cached_focus = stack.enter_context(store.claim_key(focus_key))
            if cached_focus is not None:
                try:
                    if any(file_sha256(cached_focus[1] / name).upper() != inputs["resource_snapshots"][name]["sha256"].upper()
                           for name in ("oa_focus_campaign.json", "oa_focus_component_contract.json")):
                        cached_focus = None
                except OSError:
                    cached_focus = None
            if cached_focus is None:
                focus_work = store.new_work()
                for name in ("oa_focus_campaign.json", "oa_focus_component_contract.json"):
                    (focus_work / name).write_bytes(base64.b64decode(inputs["resource_snapshots"][name]["bytes_base64"], validate=True))
                account(focus_work)
                focus_id, focus_path = stack.enter_context(store.put_asset_claimed("native_input", focus_key, focus_work, retention="cache"))
            else:
                focus_id, focus_path = cached_focus
            focus_token, _ = stack.enter_context(store.claim_token(focus_id))
            control_ids.append(focus_token)
            required_assets.append(focus_id)
            focus_compiled_model = compile_simion_model(inputs)
            focus_authority = _guarded_focus_authority(inputs, focus_compiled_model,
                                                        resource_root=focus_path, stack=stack)
            _write(work / "oa_focus_authority.json", focus_authority)
            _write(work / "oa_focus_model.json", focus_compiled_model.document)
            for name in ("oa_focus_campaign.json", "oa_focus_component_contract.json"):
                (work / name).write_bytes(base64.b64decode(inputs["resource_snapshots"][name]["bytes_base64"], validate=True))
            account(work)

        def invoke(action):
            with protect_native_controls(store, run_id=run_id, claim_ids=tuple(control_ids),
                                         reservation_ids=(reservation,), work_directory=work):
                return action()

        def resolve_stage(key, produce, *, kind, explicit=False, detector_required=True):
            if field_policy == "reuse_only" and kind != "trajectory_result" and not explicit:
                produce = None
            return _native_reference(store, stack, key, produce, kind=kind, raw_root=context.workspace / "artifacts",
                                     claims=control_ids, calls=calls, account=account, detector_required=detector_required)

        field_implementation = _stage_implementation(implementation, "field")
        if not comsol and not assembly_pulse and 'reference' in inputs['field_source']:
            from msplatform.applications.simion_source_admission import guard_simion_native_source
            inputs, frozen = _validated_simion_field_reference(inputs)
            field = stack.enter_context(guard_simion_native_source(frozen['reference'], expected_kind='field_bundle',
                                                           expected_artifact_root=context.workspace/'artifacts', artifact_store=store))
            requested_model = compile_simion_model(inputs)
            field = _admit_simion_field_reference(inputs, expected_model=requested_model,
                                                 field_numerics=inputs['numerics']['fields'], artifact=field)
            field_key = canonical_json_sha256(dict(stage='explicit_simion_field_reference',
                manifest_sha256=frozen['snapshot']['sha256'], product_id=frozen['reference']['product_id'],
                model_identity_sha256=requested_model.document['model_identity_sha256'], field_numerics=inputs['numerics']['fields']))
            receipts['field'] = dict(asset_id=None, task_key=field_key, reused=True, reuse_scope='explicit_field_reference',
                                     reference=field.reference, producer=field.producer, producer_owner=_native_owner_evidence(store, field))
            _write(work / 'native_stages.json', receipts)
            account(work)
        elif not comsol and not assembly_pulse:
            geometry_key = canonical_json_sha256({"stage": "geometry", "compiled": compiled.__dict__,
                "implementation": _stage_implementation(implementation, "geometry")})
            geometry, receipts["geometry"] = resolve_stage(geometry_key,
                lambda: invoke(lambda: simion.build_geometry(compiled, context=context)), kind="geometry_artifact")
            _write(work / "native_stages.json", receipts)
            account(work)
            model_key = canonical_json_sha256({"stage": "model", "geometry": geometry_key, "drive": inputs["drive"],
                "clock_resources": {name: inputs["resource_snapshots"][name]["sha256"] for name in ("instrument_clock_authority_v1.json", "instrument_epoch_v1.json")},
                "physics": inputs["physics"], "implementation": _stage_implementation(implementation, "model")})
            model, receipts["model"] = resolve_stage(model_key,
                lambda: invoke(lambda: simion.prepare_model(geometry, drive=drive, physics=simion_physics, context=context)), kind="prepared_model")
            _write(work / "native_stages.json", receipts)
            account(work)
            field_identity = {"stage": "field", "model": model_key, "numerics": inputs["numerics"]["fields"], "implementation": field_implementation}
            if compensation is not None:
                field_identity["compensation_provenance_sha256"] = inputs["resource_snapshots"]["compensation_provenance.json"]["sha256"]
            field_key = canonical_json_sha256(field_identity)
            basis = (None if compensation is None else dict(reference=compensation["declared"]["original_field_reference"],
                     fit=compensation["declared"]["fit"], regularization=compensation["declared"]["fit"]["fit"]["regularization"]))
            field, receipts["field"] = resolve_stage(field_key,
                lambda: invoke(lambda: simion.solve_fields(model, numerics=inputs["numerics"]["fields"], context=context,
                    **({"compensated_basis": basis} if basis is not None else {}))), kind="field_bundle")
            _write(work / "native_stages.json", receipts)
            account(work)
        if (not comsol and not assembly_pulse and compiled.frontend_geometry.get('role') not in {'simion_ip_mr_complete_geometry', 'simion_neutral_world_collision_geometry', 'simion_rf_ip_geometry', 'simion_independent_oa_geometry'}
                and field.metadata.get('ground_representation') != 'analytic_zero_on_native_geometry'):
            from msplatform.applications import analytic_ground
            from msplatform.adapters.simion import native_plans, analytic_ground as ground_transport
            from msplatform.adapters.simion.resources import native_resource_path
            source_field = field
            runtime_key = canonical_json_sha256({
                'stage': 'standalone_ground_carriers', 'field': field_key,
                'owner': file_sha256(analytic_ground.__file__), 'plan': file_sha256(native_plans.__file__),
                'native_worker': file_sha256(ground_transport.__file__),
                'converter': file_sha256(native_resource_path('raw_collision_pa.lua')),
                'native_executable': backend_identity['native_executable']})
            field, receipts['runtime_field'] = resolve_stage(runtime_key,
                lambda: invoke(lambda: analytic_ground.prepare_grounded_runtime_fields(source_field, context=context)),
                kind='field_bundle')
            field_key = runtime_key
            _write(work / 'native_stages.json', receipts)
            account(work)
        cohort = realize_particle_release(inputs["resolved_release"], resource_root=resources)
        if focus_authority is not None:
            if len(cohort) != 1:
                raise ValueError("OA focus requires one original-birth realization")
            _write(work / "oa_focus_source_packet.json", particle_document(cohort[0]))
            account(work)
        focus_modes = inputs["recording"].get("oa_focus_field_modes")
        collection_cases = inputs["recording"].get("field_interventions")
        if focus_modes is not None:
            collection_cases = [{"id": mode, "selector": mode} for mode in focus_modes]
        cases = collection_cases if collection_cases is not None else [None]
        stage_memo = {}
        collection = []
        case_statuses = []
        for case_index, case in enumerate(cases):
            case_recipe = copy.deepcopy(inputs)
            case_recipe["recording"].pop("field_interventions", None)
            case_recipe["recording"].pop("oa_focus_field_modes", None)
            if case is not None:
                if focus_modes is not None:
                    case_recipe["recording"]["oa_focus_field_mode"] = case["selector"]
                else:
                    case_recipe["recording"]["field_intervention"] = case
            case_prefix = "" if case is None else "case_" + case["id"] + "_"
            case_path = work if collection_cases is None else work / "cases" / f"{case_index:04d}"
            case_path.mkdir(parents=True, exist_ok=True)
            from msplatform.results.model import merge_complete_trace_batches
            from msplatform.results.particle_data import summarize_species_detection
            batches, common = [], None
            for ordinal, particles in enumerate(cohort):
                if comsol or assembly_pulse:
                    if assembly_pulse:
                        run_stages = _run_simion_assembly_pulse_stages
                    elif scalar:
                        from msplatform.applications.scalar_world_tracing import run_scalar_stages as run_stages
                    else:
                        from msplatform.applications.comsol_tracing import run_comsol_stages as run_stages
                    def stage_cache(name, key, kind, produce, reference=None):
                        cache_id = (key, kind)
                        if cache_id in stage_memo:
                            artifact, receipt = stage_memo[cache_id]
                            if reference is not None and artifact.reference != reference:
                                raise ValueError("Current stage differs from the explicit field source")
                            receipt = {**receipt, "reused": True, "reuse_scope": "current_run"}
                            receipts[f"{case_prefix}batch_{ordinal}_{name}"] = receipt
                            _write(work / "native_stages.json", receipts)
                            account(work)
                            return artifact, receipt
                        result = resolve_stage(key, produce, kind=kind,
                            explicit=reference is not None,
                            detector_required=not (assembly_pulse and (name == "pulse_pilot_reference"
                                or name == "trace" and (tracing_execution or {}).get("assembly_pulse_pilot") is not None)))
                        if reference is not None and result[0].reference != reference:
                            raise ValueError("Cached stage differs from the explicit field source")
                        stage_memo[cache_id] = result
                        receipts[f"{case_prefix}batch_{ordinal}_{name}"] = result[1]
                        _write(work / "native_stages.json", receipts)
                        account(work)
                        return result
                    stage_options = ({'resources': resources, 'implementation': implementation,
                                      'pilot': (tracing_execution or {}).get('assembly_pulse_pilot'),
                                      'selection': (tracing_execution or {}).get('assembly_pulse_selection'),
                                      'parallel': (tracing_execution or {}).get('parallel', False),
                                      'dispatch_profiles': (tracing_execution or {}).get('dispatch_profiles', ()),
                                      'recovery_reference': (tracing_execution or {}).get('recovery_reference')} if assembly_pulse else
                        dict(epoch_record=file_record(resources / 'instrument_epoch_v1.json'), implementation=field_implementation,
                             **({'resource_root': resources} if scalar else {})))
                    trajectory, batch_receipts = run_stages(case_recipe, instrument, particles, context=context,
                        invoke=invoke, stage_cache=stage_cache, **stage_options)
                    receipts.update({f"{case_prefix}batch_{ordinal}_{name}": receipt for name, receipt in batch_receipts.items()})
                else:
                    propagation, observations = _flight_request(case_recipe, instrument, particles, focus_authority=focus_authority)
                    hs1 = _hs1_request(inputs, resources)
                    author_pulse = inputs["drive"].get("pulse", {})
                    if author_pulse.get("mode") == "discover":
                        pilot_observations = copy.deepcopy(observations)
                        pilot_observations["observation_times_us"] = copy.deepcopy(author_pulse["candidate_times_us"])
                        pilot_observations["pulse_discovery"] = {"phase": "discovery", "author": copy.deepcopy(author_pulse)}
                        pilot_key = _trace_cache_key(field_key=field_key,
                            particles=(inputs["resolved_release"] if isinstance(particles, dict) else particles.to_dict()),
                            propagation=propagation, observations=pilot_observations, numerics=inputs["numerics"]["tracing"]["simion"],
                            inputs=case_recipe, implementation=implementation)
                        pilot, receipts[case_prefix + "discovery_" + str(ordinal)] = _native_reference(store, stack, pilot_key,
                            lambda: invoke(lambda: simion.trace_particles(field, particles, propagation=propagation,
                                observations=pilot_observations, numerics=inputs["numerics"]["tracing"]["simion"], context=context)),
                            kind="trajectory_result", raw_root=context.workspace / "artifacts", claims=control_ids, calls=calls, account=account)
                        pilot_receipt = receipts[case_prefix + "discovery_" + str(ordinal)]
                        owner = pilot_receipt.get("producer_owner", {})
                        if owner.get("kind") == "artifact_store_native_stage":
                            required_assets.append(owner["asset_id"])
                        discovery_dir = work / "discovery" / f"{case_index:04d}" / f"{ordinal:04d}"
                        discovery_dir.mkdir(parents=True, exist_ok=True)
                        for key in ("collection", "observations", "source_provenance", "compiled_model"):
                            (discovery_dir / (key + ".json")).write_bytes(pilot.data_path(key).read_bytes())
                        (discovery_dir / "pilot_manifest.json").write_bytes(Path(pilot.reference["manifest"]["path"]).read_bytes())
                        _write(discovery_dir / "pilot_reference.json", pilot.reference)
                        from msplatform.io.simion_single_flight_facts import ROLE as pilot_facts_role
                        _write(discovery_dir / "pilot_facts_reference.json", pilot.data_record(pilot_facts_role))
                        account(work)
                        observations["pulse_discovery"] = {"phase": "selected", "author": copy.deepcopy(author_pulse),
                                                           "pilot": copy.deepcopy(pilot.reference)}
                    trace_key = _trace_cache_key(field_key=field_key,
                        particles=(inputs["resolved_release"] if isinstance(particles, dict) else particles.to_dict()),
                        propagation=propagation, observations=observations, numerics=inputs["numerics"]["tracing"]["simion"],
                        inputs=case_recipe, implementation=implementation, tracing_execution=tracing_execution)
                    trajectory, receipts[case_prefix + "trace_" + str(ordinal)] = _native_reference(store, stack, trace_key,
                        lambda: invoke(lambda: simion.trace_particles(field, particles, propagation=propagation, observations=observations,
                            numerics=inputs["numerics"]["tracing"]["simion"], context=context,
                            **({"hs1_request": hs1} if hs1 is not None else {}),
                            **(tracing_execution or {}))), kind="trajectory_result",
                        raw_root=context.workspace / "artifacts", claims=control_ids, calls=calls, account=account,
                        **({"detector_required": False} if not observations["plane_observations"] else {}))
                if not comsol and inputs["drive"].get("pulse", {}).get("mode") == "discover":
                    selected_collection = json.loads(trajectory.data_path("collection").read_text(encoding="utf-8-sig"))
                    resolution = selected_collection.get("discovery_resolution")
                    if not isinstance(resolution, dict) or resolution.get("decision", {}).get("status") != "success":
                        raise ValueError("selected flight lacks its authenticated discovery decision")
                    _write(discovery_dir / "selection.json", resolution)
                    account(work)
                if assembly_pulse and (tracing_execution or {}).get("assembly_pulse_pilot") is not None:
                    _write(work / "pulse_selection.json", json.loads(trajectory.data_path("pulse_selection").read_text(encoding="utf-8-sig")))
                    account(work)
                if assembly_pulse:
                    carrier_owner = batch_receipts['collision_carriers']['producer_owner']
                    if carrier_owner['kind'] != 'artifact_store_native_stage':
                        raise ValueError('Assembly collision carriers are not owned by the selected Store')
                    required_assets.append(carrier_owner['asset_id'])
                    _retain_assembly_field_selection(trajectory, batch_receipts['trace'])
                if assembly_pulse and (tracing_execution or {}).get("assembly_pulse_selection") is not None:
                    pilot_owner = batch_receipts['pulse_pilot_reference']['producer_owner']
                    if pilot_owner['kind'] != 'artifact_store_native_stage':
                        raise ValueError('selected Assembly pulse pilot is not an owned native Store stage')
                    required_assets.append(pilot_owner['asset_id'])
                    _write(work / "pulse_selection_use.json", json.loads(trajectory.data_path("pulse_selection_use").read_text(encoding="utf-8-sig")))
                    account(work)
                if comsol and not scalar:
                    detector_directory = (case_path if len(cohort) == 1 else
                                          case_path / "detector_contracts" / f"{ordinal:04d}")
                    _archive_comsol_detector_contract(trajectory, detector_directory)
                    account(work)
                data = read_particle_data(trajectory.data_path("particle_data_execution_json").parent)
                if scalar:
                    from msplatform.adapters.simion.prepared_model import require_prepared_model
                    from msplatform.adapters.simion.model_types import CompiledPreparedModel
                    from msplatform.applications.scalar_world_tracing import compile_scalar_inputs
                    collision = compile_scalar_inputs(inputs)["collision"]
                    collision_model = CompiledPreparedModel(collision.data_path("compiled_model").read_text(encoding="utf-8-sig"))
                    expected_frame = require_prepared_model(collision_model)["geometry"]["frontend_geometry"]["native_frame_id"]
                else:
                    geometry = None if comsol or assembly_pulse else compiled.frontend_geometry
                    expected_frame = (inputs["composition"]["assembly_frame_id"] if comsol or assembly_pulse else
                        geometry["domain"]["frame_id"] if geometry.get("role") == "simion_neutral_world_collision_geometry"
                        else json.loads(field.data_path("compiled_model").read_text(encoding="utf-8-sig"))["native_frame_id"]
                        if geometry.get("role") in {"simion_rf_ip_geometry", "simion_independent_oa_geometry", "simion_ip_mr_complete_geometry"}
                        else geometry["native_frame_id"])
                if data["metadata"]["frame_id"] != expected_frame:
                    raise ValueError("native batch result has a different frame")
                expected_clock = {"basis": "experiment_relative", "unit": "s", **particle_document(particles)["clock"]}
                if data["metadata"]["clock"] != expected_clock:
                    raise ValueError("native batch result has a different experiment clock")
                expected_species_ids = {row["species_id"] for row in data["initial_states"]}
                expected_species = [row for row in inputs["species"] if row["species_id"] in expected_species_ids]
                if data["metadata"].get("species") != expected_species:
                    raise ValueError("native batch species differ from the frozen source registry")
                batch_basis = {key: data["metadata"][key] for key in ("frame_id", "clock", "initial_state_basis")}
                if common is not None and common != batch_basis:
                    raise ValueError("native species batches disagree on frame, clock or lineage basis")
                common = batch_basis
                batches.append(data)
                _write(work / "native_stages.json", receipts)
                account(work)
            results = [TraceResult(**{key: batch[key] for key in ("initial_states", "terminal_states", "events", "trajectories", "execution_status", "data_integrity")})
                       for batch in batches]
            if all(result.execution_status == "succeeded" and result.data_integrity.get("status") == "complete" for result in results):
                merged = merge_complete_trace_batches(results)
            else:
                from msplatform.results.model import merge_trace_batches
                merged = merge_trace_batches(batches)
            write_particle_data(case_path, merged, metadata={"schema_version": 2, **common, "species": inputs["species"]})
            data = read_particle_data(case_path)
            if data["execution_status"] == "succeeded" and data["data_integrity"].get("status") == "complete":
                analysis = summarize_species_detection(data)
                summary = analysis.pop("summary")
                _write(case_path / "analysis.json", analysis)
            else:
                _write(case_path / "analysis.json", {"status": "not_applicable", "reason": "incomplete_or_failed_tracing"})
                summary = summarize_particle_data(data)
            _write(case_path / "summary.json", summary)
            case_statuses.append(data["execution_status"])
            if case is not None:
                collection.append({"id": case["id"], "selector": case["selector"],
                                   "path": f"cases/{case_index:04d}", "summary": summary})
        if collection_cases is not None:
            _write(work / "collection.json", {"schema_version": 1, "role": ("oa_focus_field_contrast_collection" if focus_modes is not None
                             else "field_intervention_collection"),
                    "cases": collection})
        execution_status = ("succeeded" if all(value == "succeeded" for value in case_statuses)
                            else "cancelled" if "cancelled" in case_statuses else "failed")
        from msplatform.execution.native_worker_evidence import summarize_native_workers
        worker_evidence = summarize_native_workers(work)
        # Publication moves this work tree. Keep its sealed evidence locations
        # relative to the published run, rather than pointing at vanished work.
        for control in worker_evidence["controls"]:
            for record in control["records"].values():
                record["path"] = Path(record["path"]).relative_to(work).as_posix()
        _write(work / "native_worker_evidence.json", worker_evidence)
        _write(work / "provenance.json", {"schema_version": 1, "execution_owner": "native_tracing",
            "author_sha256": _author_sha256(work), "input_id": inputs["input_id"],
            "repository_source": {"sha": source_revision, "status": "declared" if source_revision else "unavailable"},
            "stages": receipts, "stage_productions": calls,
            "raw_asset_owner": "see_stage_producer_owner", "implementation": implementation,
            **({"compensation_sources": {key: compensation[key] for key in ("axis_owner", "field_owner")}}
               if compensation is not None else {})})
        account(work)
        store.publish_run(work, run_id=run_id, execution_status=execution_status,
                          required_assets=tuple(required_assets), provenance_assets=[input_id, *(receipt["asset_id"] for receipt in receipts.values() if receipt["asset_id"])])
