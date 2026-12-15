"""Orchestrate COMSOL trace stages through existing source claims and cache callbacks."""
from __future__ import annotations

import copy
import json
import math
from collections.abc import Mapping, Sequence
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any
from uuid import uuid4

from msplatform.adapters.comsol import assembly_electrostatic_model, assembly_field_solution, assembly_particle_tracing, geometry_execution
from msplatform.adapters.comsol.assembly_electrostatic_model import validate_request
from msplatform.adapters.comsol.assembly_geometry import project_geometry_members
from msplatform.assembly.electrostatic_domain import ElectrostaticDomain
from msplatform.assembly.geometry_primitives import world_bounds
from msplatform.assembly.model import Assembly
from msplatform.assembly.factory import assembly_geometry_members
from msplatform.contracts.machine_contracts import ContractError, validate_composition_plan_contract
from msplatform.contracts.pulse import project_pulsed_voltage_groups, validate_pulse_timing, voltage_drive_study
from msplatform.contracts.rigid_transform import FramedPosition, FramedVector, RigidTransform
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.context import ExecutionContext
from msplatform.execution.owner import run_managed_stage
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.io.manifest_records import file_record, record_path, require_completed_terminal_publication, verify_record
from msplatform.particle_release.release import validated_release_constants_version
from msplatform.physics import CONSTANTS
from msplatform.results.artifacts import OpenedArtifact, open_artifact


def project_assembly_geometry(snapshot: Mapping, *, outer_box_mm: Mapping) -> dict:
    """Resolve physical ownership before COMSOL projects an explicit member list."""
    members = assembly_geometry_members(snapshot)
    projection = project_geometry_members(
        members, assembly_frame_id=snapshot['composition_plan']['assembly_frame_id'], outer_box_mm=outer_box_mm,
    )
    box = projection['outer_box_mm']
    for member in members:
        lower, upper = world_bounds(member)
        if any(lo <= box_lo or hi >= box_hi for lo, hi, box_lo, box_hi
               in zip(lower, upper, box['min'], box['max'], strict=True)):
            raise ValueError('explicit outer box clips or touches canonical member: ' + member['member_id'])
    return projection


def _validation(value: Mapping[str, float], box: Mapping[str, Sequence[float]]) -> dict[str, float]:
    if not isinstance(value, Mapping) or set(value) != {'position_mm', 'normal_abs'}:
        raise ValueError('geometry validation requires explicit position_mm and normal_abs')
    result = dict(value)
    if any(type(x) not in (int, float) or not math.isfinite(x) for x in result.values()):
        raise ValueError('geometry validation values must be finite numbers')
    width = min(b - a for a, b in zip(box['min'], box['max'], strict=True))
    if result['position_mm'] < 0 or 2 * result['position_mm'] >= width or not 0 <= result['normal_abs'] < 1:
        raise ValueError('invalid geometry sanity validation values')
    return result


def resolve_geometry_request(assembly: Assembly, *, outer_box_mm: Mapping[str, Sequence[float]],
                             geometry_validation: Mapping[str, float]) -> dict[str, Any]:
    """Resolve canonical assembly and explicit geometry sanity without execution."""
    if not isinstance(assembly, Assembly):
        raise ContractError('COMSOL build_geometry requires a complete Assembly')
    selected = Assembly(assembly.composition_plan, assembly.components)
    snapshot = dict(composition_plan=selected.composition_plan,
                    components_resolved=selected.components_resolved, components_source=selected.components_source)
    projection = project_assembly_geometry(snapshot, outer_box_mm=copy.deepcopy(outer_box_mm))
    validation = _validation(geometry_validation, projection['outer_box_mm'])
    return dict(assembly=snapshot, projection=projection, validation=validation)


_RETIRED_COMPONENT = 'single_reflection_oa_tof_mass_analyzer'


def require_supported_plan(plan: Mapping) -> None:
    """Admit current v9 scope and reject the retired physical composite identity."""
    if not isinstance(plan, Mapping) or not isinstance(plan.get('components'), Mapping) or not plan['components']:
        raise ValueError('COMSOL native execution requires complete Assembly component provenance')
    for component in plan['components'].values():
        if (not isinstance(component, Mapping) or type(component.get('schema_version')) is not int
                or component['schema_version'] != 5 or not isinstance(component.get('component_id'), str)
                or not component['component_id'] or 'project_id' in component):
            raise ValueError('COMSOL native execution requires explicit component physical identities')
        if component['component_id'] == _RETIRED_COMPONENT:
            raise ValueError('retired composite component cannot start new COMSOL native execution')
    validate_composition_plan_contract(dict(plan))


def require_supported_assembly(assembly: Assembly) -> None:
    if not isinstance(assembly, Assembly):
        raise ValueError('COMSOL native execution requires a complete Assembly')
    require_supported_plan(assembly.composition_plan)


def _linked_product(record: dict, product_id: str, kind: str) -> tuple[dict, dict]:
    verify_record('upstream native manifest', record)
    path = record_path(record)
    require_completed_terminal_publication(path)
    manifest = json.loads(path.read_text(encoding='utf-8-sig'))
    product = manifest.get('products', {}).get(product_id)
    if (manifest.get('status') != 'success' or not isinstance(product, dict) or product.get('kind') != kind
            or product.get('status') != 'complete' or not isinstance(product.get('data'), dict)
            or product.get('metadata', {}).get('backend') != 'comsol'):
        raise ValueError('native upstream product provenance differs')
    return manifest, product['data']


def _bound_link(manifest: dict, data: dict, name: str) -> dict:
    record = data.get(name)
    if not isinstance(record, dict) or record not in [*manifest.get('inputs', {}).values(), *manifest.get('outputs', [])]:
        raise ValueError('native upstream link is not manifest bound: ' + name)
    return record


def require_supported_artifact(artifact: OpenedArtifact) -> None:
    """Trace a native source to its manifest-bound geometry Assembly and verify projection.

    Read only small provenance records: never rehash a large MPH merely to
    classify the project. The existing owner protects the native payload.
    """
    original_projection = json.loads(artifact.data_path('projection').read_text(encoding='utf-8-sig'))
    if artifact.kind == 'field_solution':
        record = artifact.data_records.get('prepared_manifest')
        if not isinstance(record, dict):
            raise ValueError('field solution lacks prepared-model provenance')
        manifest, data = _linked_product(record, 'model', 'prepared_model')
        record = _bound_link(manifest, data, 'geometry_manifest')
        manifest, data = _linked_product(record, 'geometry', 'geometry_artifact')
    elif artifact.kind == 'prepared_model':
        record = artifact.data_records.get('geometry_manifest')
        if not isinstance(record, dict):
            raise ValueError('prepared model lacks geometry provenance')
        manifest, data = _linked_product(record, 'geometry', 'geometry_artifact')
    elif artifact.kind == 'geometry_artifact':
        manifest = json.loads(artifact.manifest_location.read_text(encoding='utf-8-sig'))
        data = artifact.data_records
    else:
        raise ValueError('COMSOL geometry provenance is required')
    config = manifest.get('run_config')
    if not isinstance(config, dict):
        raise ValueError('geometry producer lacks manifest-bound run configuration')
    verify_record('geometry run configuration', config)
    params = json.loads(record_path(config).read_text(encoding='utf-8-sig')).get('parameters')
    if not isinstance(params, dict) or params.get('action') != 'build_comsol_geometry':
        raise ValueError('geometry provenance lacks original native Assembly action')
    snapshot = params.get('assembly')
    if not isinstance(snapshot, Mapping):
        raise ValueError('geometry provenance lacks frozen Assembly')
    require_supported_plan(snapshot.get('composition_plan'))
    projection_record = _bound_link(manifest, data, 'projection')
    verify_record('geometry projection', projection_record)
    projection = json.loads(record_path(projection_record).read_text(encoding='utf-8-sig'))
    if (original_projection != projection or params.get('projection') != projection
            or project_assembly_geometry(snapshot, outer_box_mm=projection['outer_box_mm']) != projection):
        raise ValueError('geometry provenance and published projection differ')


def build_geometry(assembly: Assembly, *, outer_box_mm: Mapping[str, Sequence[float]],
                   geometry_validation: Mapping[str, float], context: ExecutionContext,
                   artifact_store=None) -> OpenedArtifact:
    """Build and cold-reopen native geometry without physics or mesh.

    Outer-box coordinates and position sanity are in mm; normal sanity is
    dimensionless. Sanity samples do not establish whole-face accuracy.
    """
    require_supported_assembly(assembly)
    request = resolve_geometry_request(assembly, outer_box_mm=outer_box_mm, geometry_validation=geometry_validation)
    snapshot, projection, validation = request['assembly'], request['projection'], request['validation']
    from msplatform.adapters.comsol.tool_paths import comsol_tool_paths
    from msplatform.assembly import factory, resolve_assembly
    from msplatform.io.executable_files import missing_executable_files

    missing = missing_executable_files(comsol_tool_paths(context.tools))
    if missing:
        raise ContractError('COMSOL geometry requires explicit available tool: ' + ', '.join(missing))
    stage, authority = read_stage_policy(context, 'build_comsol_geometry', required_roles=('solver_native_binary',))
    if stage.get('runtime'):
        raise ContractError('COMSOL geometry has no additional runtime overrides')
    if artifact_store is None:
        from msplatform.execution.owner import current_managed_native_store
        if current_managed_native_store() is None:
            raise ContractError('COMSOL geometry requires an explicit ArtifactStore or protected parent scope')
    result = run_managed_stage(context,
        descriptor=dict(project='instrument_assembly', mode='geometry_only', software=['COMSOL', 'MATLAB']),
        run_id=datetime.now().strftime('%Y%m%d_%H%M%S') + '__build__comsol__geometry-' + uuid4().hex[:12],
        payload=dict(action='build_comsol_geometry', assembly=snapshot, projection=projection,
                     geometry_validation=validation, stage_policy=stage),
        committed_new_bytes=stage['limits']['transient_run_directory_bytes'], commitment_inputs=[
            authority, *(file_record(Path(module.__file__), 'required_evidence')
                         for module in (factory, resolve_assembly)),
            file_record(Path(__file__).resolve(), 'required_evidence'),
        ],
        retention=stage['artifact_retention'], expected_operation_ids=('build_geometry', 'reopen_geometry'),
        operation_dependencies={'reopen_geometry': ['build_geometry']},
        action=partial(geometry_execution.execute_geometry, projection=projection, validation=validation, limits=stage['limits']),
        action_record=file_record(Path(geometry_execution.__file__).resolve(), 'required_evidence'), use_short_execution_path=True,
        completion_api=no_particle_batch_completion_api, **({'artifact_store': artifact_store} if artifact_store is not None else {}))
    return open_artifact({'manifest': result['manifest'], 'product_id': 'geometry'}, expected_kind='geometry_artifact')


def compile_trace_requirements(inputs, instrument, particles):
    """Resolve the selected COMSOL geometry, workpoints and original births for tracing."""
    composition, drive, physics = (inputs[key] for key in ('composition', 'drive', 'physics'))
    numerics, release, recording, species = (inputs[key] for key in ('numerics', 'resolved_release', 'recording', 'species'))
    if physics['field_model'] != 'external_electrostatic_linear':
        raise ValueError('COMSOL requires the linear external electrostatic field model')
    if 'field_domain' in physics:
        if 'boundary_policy' in physics or set(numerics['geometry']) != {'geometry_validation'} or set(numerics['fields']) != {'mesh'}:
            raise ValueError('shared field domain cannot be combined with legacy boundary definitions')
        domain = ElectrostaticDomain.from_document(physics['field_domain'],
            frame_id=instrument.composition_plan['assembly_frame_id'])
        geometry = {'outer_box_mm': domain.outer_box_mm,
                    'geometry_validation': copy.deepcopy(numerics['geometry']['geometry_validation'])}
        fields = {'relative_permittivity': domain.relative_permittivity,
                  'exterior': {'kind': 'zero_charge', 'normal_displacement_c_m2': domain.exterior_value},
                  'mesh': copy.deepcopy(numerics['fields']['mesh'])}
    else:
        if physics['boundary_policy'] != 'comsol_finite_exterior_potential':
            raise ValueError('COMSOL requires explicit finite exterior potential boundary policy')
        geometry = numerics['geometry']
        if set(geometry) != {'outer_box_mm', 'geometry_validation'}:
            raise ValueError('COMSOL requires explicit outer box and geometry validation')
        fields = numerics['fields']
        if set(fields) != {'relative_permittivity', 'exterior', 'mesh'}:
            raise ValueError('COMSOL requires explicit permittivity, exterior and mesh')
        if fields['exterior'].get('kind') != 'potential':
            raise ValueError('COMSOL finite exterior requires an explicit potential')
    projection = resolve_geometry_request(instrument, **geometry)['projection']
    pulse = drive['pulse']
    if pulse.get('mode') not in {'timed', 'held_off'}:
        raise ValueError('COMSOL requires a timed or held-OFF pulse')
    validate_pulse_timing(pulse)
    voltages = {'off': [], 'on': []}
    pulse_groups = []
    for instance, groups in drive['groups'].items():
        for group, value in groups.items():
            kind = value.get('kind')
            if kind == 'static' and set(value) == {'kind', 'voltage_v'}:
                low = high = value['voltage_v']
            elif kind == 'pulse' and set(value) == {'kind', 'off_voltage_v', 'on_voltage_v'}:
                low, high = value['off_voltage_v'], value['on_voltage_v']
                pulse_groups.append({'instance_id': instance, 'electrode_group_id': group})
            else:
                raise ValueError('unsupported COMSOL electrode drive')
            for state, voltage in (('off', low), ('on', high)):
                voltages[state].append({'instance_id': instance, 'electrode_group_id': group, 'voltage_v': voltage})
    requests = {name: validate_request(projection, {'group_voltages': values, **copy.deepcopy(fields),
                                                    'study': {'kind': 'stationary'}})
                for name, values in voltages.items()}
    if pulse['mode'] == 'held_off':
        requests['on'] = requests['off']
    native_electrode_voltages = project_pulsed_voltage_groups(pulse, groups=projection['electrode_groups'],
        off_rows=requests['off']['group_voltages'], on_rows=requests['on']['group_voltages'])
    field_study = voltage_drive_study(row['waveform'] for row in native_electrode_voltages)
    drive_times = {}
    if field_study == 'transient':
        on = pulse['time_us']
        drive_times = {'on_us': on, 'off_us': on + pulse['width_us']}
    else:
        pulse_groups = []
    rows = copy.deepcopy(particles.to_dict()['rows'])
    if not rows:
        raise ValueError('COMSOL requires original source births')
    if any(type(row['particle_id']) is not int or not 0 < row['particle_id'] <= 2**53 for row in rows):
        raise ValueError('COMSOL JSON particle IDs must be positive integers at most 2**53')
    source_id = rows[0]['source_component_id']
    instances = composition['instances']
    matches = [instance for instance in instances if instance['instance_id'] == source_id]
    if len(matches) != 1 or any(row['source_component_id'] != source_id for row in rows):
        raise ValueError('COMSOL source batch requires one assembly source instance')
    transform = RigidTransform.from_contract(matches[0]['transform'])
    for row in rows:
        if row['state_event'] != 'source_birth' or row['parent_particle_id'] is not None:
            raise ValueError('COMSOL requires original primary births')
        position = transform.transform_position(FramedPosition(row['frame_id'], tuple(row[f'position_{a}_mm'] for a in 'xyz')))
        velocity = transform.transform_vector(FramedVector(row['frame_id'], tuple(row[f'velocity_{a}_m_s'] for a in 'xyz')))
        row['frame_id'] = position.frame_id
        for axis, value in zip('xyz', position.coordinates_mm, strict=True):
            row[f'position_{axis}_mm'] = value
        for axis, value in zip('xyz', velocity.components, strict=True):
            row[f'velocity_{axis}_m_s'] = value
    if any((r['instrument_time_us'], r['species_id'], r['mass_amu'], r['charge_state'], r['clock_epoch_id']) !=
           (rows[0]['instrument_time_us'], rows[0]['species_id'], rows[0]['mass_amu'], rows[0]['charge_state'], rows[0]['clock_epoch_id']) for r in rows):
        raise ValueError('COMSOL requires one species and common birth time per batch')
    releases = release.get('species_requests', [release])
    selected = [item for item in releases if item['species_id'] == rows[0]['species_id']]
    if len(selected) != 1 or validated_release_constants_version(selected[0]['release_spec']) != CONSTANTS['version']:
        raise ValueError('COMSOL source constants version must match the actual birth generator')
    tracing = numerics['tracing']
    validation = tracing['birth_validation']
    if set(validation) != {'position_atol_m', 'velocity_atol_m_s'} or any(type(v) not in (int, float) or not math.isfinite(v) or v <= 0 for v in validation.values()):
        raise ValueError('COMSOL needs explicit positive SI birth comparison tolerances')
    times = recording['observation_times_us']
    end = tracing['end_policy']
    end_time = (rows[0]['instrument_time_us'] + end['maximum_particle_age_us'] if 'maximum_particle_age_us' in end
                else end['absolute_instrument_end_us'])
    if (not isinstance(times, list) or len(times) < 2 or times[0] != rows[0]['instrument_time_us'] or times[-1] != end_time
            or any(type(t) not in (int, float) or not math.isfinite(t) for t in times)
            or any(a >= b for a, b in zip(times, times[1:]))):
        raise ValueError('COMSOL observations must start at birth and end at the declared horizon')
    if drive_times and not times[0] <= drive_times['on_us'] < drive_times['off_us'] < times[-1]:
        raise ValueError('COMSOL observations must span the declared pulse')
    compiled = {'geometry': copy.deepcopy(geometry), 'projection': projection, 'requests': requests,
            'pulse_groups': pulse_groups, 'drive': drive_times,
            'field_study': field_study, 'native_electrode_voltages': native_electrode_voltages,
            'source': {'rows': rows, 'clock': selected[0]['clock'], 'constants_version': CONSTANTS['version'],
                       'species': [item for item in species
                                   if item['species_id'] in {row['species_id'] for row in rows}]},
            'numerics': copy.deepcopy(tracing['comsol']), 'birth_validation': copy.deepcopy(validation),
            'observation_times_us': list(times)}
    if inputs.get("field_source", {}).get("reference") is not None and compiled["field_study"] != "transient":
        raise ValueError("explicit COMSOL OFF/ON field reference requires a varying timed pulse")
    return compiled


def prepare_model(geometry: Any, *, request: Mapping[str, Any], context: Any, artifact_store=None) -> Any:
    """Publish an independently reopenable unsolved model from a verified geometry.

    The geometry source is held throughout preparation, including native reads.
    All scientific and numerical choices must be supplied explicitly by the caller.
    """
    from contextlib import nullcontext
    from msplatform.execution.native_source_guard import guard_native_source
    from msplatform.execution.owner import current_managed_native_store, standalone_native_store
    parent = current_managed_native_store()
    if artifact_store is None and parent is None:
        raise ContractError('COMSOL model preparation requires an explicit ArtifactStore or protected parent scope')
    store = artifact_store if artifact_store is not None else parent['store']
    if parent is not None and parent['store'] is not store:
        raise ContractError('COMSOL model preparation must use the parent Store')
    reference = geometry.reference if isinstance(geometry, OpenedArtifact) else geometry
    source_assets = set()
    with guard_native_source(reference, expected_kind='geometry_artifact',
                             expected_artifact_root=context.workspace / 'artifacts', artifact_store=store,
                             asset_ids=source_assets) as source:
        stage, authority = read_stage_policy(context,'prepare_assembly_electrostatic_model',required_roles=('solver_native_binary',))
        if stage.get('runtime'):raise ContractError('COMSOL model has no runtime overrides')
        scope = (standalone_native_store(store, task_key='standalone-model:' + uuid4().hex,
                    budget=stage['limits']['transient_run_directory_bytes'], required_assets=tuple(sorted(source_assets)))
                 if parent is None else nullcontext())
        with scope:
            require_supported_artifact(source)
            return assembly_electrostatic_model._prepare_model_guarded(
                source, request=request, context=context, stage=stage, authority=authority)


def solve_stationary(model: Mapping[str, Any] | OpenedArtifact, *, solver_numerics: Mapping[str, Any],
                     context: ExecutionContext, request: Mapping[str, Any] | None = None,
                     artifact_store=None) -> OpenedArtifact:
    """Solve a prepared model or a new voltage workpoint on a saved solution."""
    from contextlib import nullcontext
    from msplatform.execution.native_source_guard import guard_native_source
    from msplatform.execution.owner import current_managed_native_store, standalone_native_store
    if solver_numerics != {'kind': 'comsol_stationary_default'}:
        raise ValueError('explicit comsol_stationary_default solver numerics required')
    parent = current_managed_native_store()
    if artifact_store is None and parent is None:
        raise ContractError('COMSOL stationary solve requires an explicit ArtifactStore or protected parent scope')
    store = artifact_store if artifact_store is not None else parent['store']
    if parent is not None and parent['store'] is not store:
        raise ContractError('COMSOL stationary solve must use the parent Store')
    reference = model.reference if isinstance(model, OpenedArtifact) else model
    kind = 'field_solution' if request is not None else 'prepared_model'
    source_assets = set()
    with guard_native_source(reference, expected_kind=kind,
                             expected_artifact_root=context.workspace / 'artifacts', artifact_store=store,
                             asset_ids=source_assets) as source:
        stage, authority = read_stage_policy(context, 'solve_assembly_stationary', required_roles=('solver_native_binary',))
        scope = (standalone_native_store(store, task_key='standalone-field:' + uuid4().hex,
                    budget=stage['limits']['transient_run_directory_bytes'], required_assets=tuple(sorted(source_assets)))
                 if parent is None else nullcontext())
        with scope:
            require_supported_artifact(source)
            return assembly_field_solution._solve_stationary_guarded(
                source, solver_numerics=solver_numerics, context=context, request=request,
                stage=stage, authority=authority)


def prepare_basis_model(model: Mapping[str, Any] | OpenedArtifact, *, on_request: Mapping[str, Any],
                        context: Any, artifact_store=None) -> tuple[OpenedArtifact, OpenedArtifact]:
    """Compute and cold-reopen two workpoints in one managed COMSOL model.

    Requires the existing unsolved Assembly model and an explicit stage policy;
    this path is implemented but has not yet been validated in native COMSOL.
    """
    source = open_artifact(model, expected_kind='prepared_model')
    stage, authority = read_stage_policy(context, 'solve_assembly_pulse_basis', required_roles=('solver_native_binary',))
    with assembly_particle_tracing._native_store_scope(
            context, artifact_store, budget=stage['limits']['transient_run_directory_bytes'], sources=(source,)) as store:
        require_supported_artifact(source)
        if (source.metadata.get('backend') != 'comsol' or source.metadata.get('scope') != 'assembly_electrostatic_unsolved'
                or source.metadata.get('native_reopen_verified') is not True):
            raise ValueError('verified unsolved Assembly electrostatic model required')
        projection = json.loads(source.data_path('projection').read_text(encoding='utf-8-sig'))
        old = json.loads(source.data_path('request').read_text(encoding='utf-8-sig'))
        off, on = validate_request(projection, old), validate_request(projection, on_request)
        if off != old or any(off[key] != on[key] for key in ('relative_permittivity', 'exterior', 'mesh', 'study')):
            raise ValueError('two basis workpoints may differ only in group voltages')
        assembly_particle_tracing._require_tools(context)
        maximum_mesh_elements = assembly_particle_tracing._basis_mesh_limit(stage)
        manifest = dict(source.reference['manifest'], path=str(source.manifest_location))
        result = run_managed_stage(context,
            descriptor={'project': 'instrument_assembly', 'mode': 'pulse_basis', 'software': ['COMSOL', 'MATLAB']},
            run_id=datetime.now().strftime('%Y%m%d_%H%M%S') + '__sim__comsol__pulse-basis-' + uuid4().hex[:12],
            payload={'action': 'solve_assembly_pulse_basis', 'on_request': on, 'maximum_mesh_elements': maximum_mesh_elements, 'stage_policy': stage},
            committed_new_bytes=stage['limits']['transient_run_directory_bytes'], commitment_inputs=[authority],
            retention=stage['artifact_retention'], source_references=[{'manifest_record': manifest}],
            expected_operation_ids=('solve_pulse_basis', 'reopen_pulse_basis'),
            operation_dependencies={'reopen_pulse_basis': ['solve_pulse_basis']},
            action=partial(assembly_particle_tracing._execute_basis, source=source, off=off, on=on, projection=projection, maximum_mesh_elements=maximum_mesh_elements, limits=stage['limits']),
            action_record=file_record(Path(assembly_particle_tracing.__file__), 'required_evidence'), use_short_execution_path=True,
            completion_api=no_particle_batch_completion_api, artifact_store=store)
    return tuple(open_artifact({'manifest': result['manifest'], 'product_id': name}, expected_kind='field_solution')
                 for name in ('background', 'on'))


def trace_assembly_pulse(projection: Mapping, background: Mapping[str, Any], on: Mapping[str, Any], *,
                         detector_face: Mapping[str, Any] | None,
                         pulse_groups: list[dict], drive: Mapping[str, Any], source: Mapping[str, Any],
                         numerics: Mapping[str, Any], observation_times_us: list[float],
                         epoch_record: Mapping[str, Any], position_atol_m: float, velocity_atol_m_s: float,
                         context: Any, artifact_store=None) -> OpenedArtifact:
    """Run a managed COMSOL CPT batch; numerical/native qualification is separate."""
    background = open_artifact(background, expected_kind='field_solution')
    on = open_artifact(on, expected_kind='field_solution')
    require_supported_artifact(background)
    require_supported_artifact(on)
    plan = assembly_particle_tracing.prepare_assembly_pulse(projection, background, on, detector_face=detector_face, pulse_groups=pulse_groups,
        drive=drive, source=source, numerics=numerics, observation_times_us=observation_times_us)
    return assembly_particle_tracing._run_particle_trace(context, plan, (background, on), epoch_record=epoch_record,
        position_atol_m=position_atol_m, velocity_atol_m_s=velocity_atol_m_s, artifact_store=artifact_store)


def trace_prepared_assembly_pulse(prepared_model: Mapping[str, Any], *, detector_face, projection,
                                  off_request, on_request, pulse_groups, drive, source, numerics,
                                  observation_times_us, epoch_record, context, position_atol_m,
                                  velocity_atol_m_s, native_electrode_voltages, artifact_store=None):
    """Solve the prescribed native drive from one held unsolved model and trace its species."""
    artifact = open_artifact(prepared_model, expected_kind='prepared_model')
    require_supported_artifact(artifact)
    mesh_limit, mesh_authority = assembly_particle_tracing.direct_assembly_mesh_policy(context)
    plan = assembly_particle_tracing._prepare_direct_particle_plan(artifact, detector_face=detector_face, projection=projection,
        off_request=off_request, on_request=on_request, maximum_mesh_elements=mesh_limit,
        pulse_groups=pulse_groups, drive=drive, source=source, numerics=numerics,
        observation_times_us=observation_times_us, native_electrode_voltages=native_electrode_voltages)
    return assembly_particle_tracing._run_particle_trace(context, plan, (artifact,), epoch_record=epoch_record,
        position_atol_m=position_atol_m, velocity_atol_m_s=velocity_atol_m_s, artifact_store=artifact_store,
        extra_authorities=(mesh_authority,))


def run_comsol_stages(inputs: dict, instrument: Any, particles: Any, *, context: Any,
                      invoke: Any, stage_cache: Any, implementation: dict,
                      epoch_record: dict) -> tuple[Any, dict]:
    """Run native stages through the caller's existing claims and cache lifecycle.

    ``stage_cache(name, key, kind, produce)`` returns a claimed artifact and
    receipt. A new drive traces from its own prepared model; a requested
    solved basis uses only its explicitly frozen OFF/ON products.
    """
    from msplatform.assembly.detector_surface import resolve_detector_surface
    from msplatform.io.file_identity import canonical_json_sha256

    prepared = compile_trace_requirements(inputs, instrument, particles)
    require_supported_assembly(instrument)
    detector_face = resolve_detector_surface(instrument, prepared['projection']['members'])
    receipts = {}
    declared = inputs['field_source'].get('reference')
    trace_inputs = {key: prepared[key] for key in ('pulse_groups', 'drive', 'source', 'numerics',
                                                    'birth_validation', 'observation_times_us')}
    trace_options = {key: value for key, value in trace_inputs.items() if key != 'birth_validation'}
    validation = prepared['birth_validation']
    if declared is None:
        mesh_limit, mesh_authority = assembly_particle_tracing.direct_assembly_mesh_policy(context)
        geometry_key = canonical_json_sha256({'stage': 'comsol_geometry', 'projection': prepared['projection'],
                                              'validation': prepared['geometry']['geometry_validation'], 'implementation': implementation})
        geometry, receipts['geometry'] = stage_cache('geometry', geometry_key, 'geometry_artifact',
            lambda: invoke(lambda: build_geometry(instrument, context=context, **prepared['geometry'])))
        model_key = canonical_json_sha256({'stage': 'comsol_model', 'geometry': geometry_key,
                                           'request': prepared['requests']['off'], 'implementation': implementation})
        model, receipts['model'] = stage_cache('model', model_key, 'prepared_model',
            lambda: invoke(lambda: prepare_model(geometry, request=prepared['requests']['off'], context=context)))
        if model.reference['product_id'] != 'model':
            raise ValueError('COMSOL model cache must reference its prepared model product')
        trace_key = canonical_json_sha256({'stage': 'comsol_prepared_particle_v2',
            'model_manifest_sha256': model.reference['manifest']['sha256'],
            'maximum_mesh_elements': mesh_limit, 'mesh_policy_sha256': mesh_authority['sha256'],
            'field_study': prepared['field_study'], 'waveforms': prepared['native_electrode_voltages'],
            'inputs': trace_inputs, 'epoch_sha256': epoch_record['sha256'], 'implementation': implementation})
        trajectory, receipts['trace'] = stage_cache('trace', trace_key, 'trajectory_result',
            lambda: invoke(lambda: trace_prepared_assembly_pulse(model.reference,
                detector_face=detector_face, projection=prepared['projection'], off_request=prepared['requests']['off'],
                on_request=prepared['requests']['on'], native_electrode_voltages=prepared['native_electrode_voltages'],
                epoch_record=epoch_record, context=context,
                **trace_options, **validation)))
        return trajectory, receipts
    reference = declared['reference']
    if reference.get('product_id') != 'background':
        raise ValueError('explicit COMSOL field reference must select background')
    basis_key = canonical_json_sha256({'stage': 'comsol_explicit_basis',
        'manifest_sha256': reference['manifest']['sha256'], 'product_id': 'background',
        'projection': prepared['projection'], 'requests': prepared['requests']})
    background, receipts['basis'] = stage_cache('basis_reference', basis_key, 'field_solution',
        lambda: open_artifact(reference, expected_kind='field_solution'), reference)
    receipts['basis']['execution_kind'] = 'explicit_reference_validation'
    if background.reference['product_id'] != 'background':
        raise ValueError('COMSOL basis cache must reference its background product')
    if background.reference != reference:
        raise ValueError('COMSOL field cache differs from the explicitly declared reference')
    on_key = canonical_json_sha256({'stage': 'comsol_basis_on', 'basis': basis_key})
    on_reference = {'manifest': background.reference['manifest'], 'product_id': 'on'}
    on, receipts['basis_on'] = stage_cache('basis_on_reference', on_key, 'field_solution',
        lambda: open_artifact(on_reference, expected_kind='field_solution'), on_reference)
    receipts['basis_on']['execution_kind'] = 'explicit_reference_validation'
    if on.reference['product_id'] != 'on' or on.reference['manifest']['sha256'] != background.reference['manifest']['sha256']:
        raise ValueError('COMSOL ON product must share the protected basis manifest')
    plan = assembly_particle_tracing.prepare_assembly_pulse(prepared['projection'], background, on, detector_face=detector_face,
        pulse_groups=prepared['pulse_groups'],
        drive=prepared['drive'], source=prepared['source'], numerics=prepared['numerics'],
        observation_times_us=prepared['observation_times_us'])
    if (plan['background']['projection'] != prepared['projection'] or plan['on']['projection'] != prepared['projection']
            or plan['background']['request'] != prepared['requests']['off'] or plan['on']['request'] != prepared['requests']['on']):
        raise ValueError('COMSOL basis geometry or workpoints differ from the frozen trace input')
    trace_key = canonical_json_sha256({'stage': 'comsol_particle', 'basis': basis_key, 'inputs': trace_inputs,
                                       'epoch_sha256': epoch_record['sha256'], 'implementation': implementation})
    trajectory, receipts['trace'] = stage_cache('trace', trace_key, 'trajectory_result',
        lambda: invoke(lambda: trace_assembly_pulse(prepared['projection'], background.reference, on.reference,
            detector_face=detector_face, pulse_groups=prepared['pulse_groups'], drive=prepared['drive'], source=prepared['source'],
            numerics=prepared['numerics'], observation_times_us=prepared['observation_times_us'],
            epoch_record=epoch_record, context=context, **validation)))
    return trajectory, receipts
