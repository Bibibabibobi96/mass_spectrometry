"""Encode admitted tracing plans as native SIMION workbench and Fly commands."""
from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Callable, Mapping

from msplatform.adapters.simion.model_types import NativeStagePlan
from msplatform.adapters.simion.prepared_model import require_prepared_model, model_geometry
from msplatform.adapters.simion.lua_serialization import lua_value
from msplatform.adapters.simion.particle_source_wire import render_restart_fly2


def plan_tracing_workbench(compiled, *, field_design, components_resolved, carriers,
                             response_fields, field_workbench_record, run_directory,
                             program, native_source_rows, native_path_resource, ip_mr_admission=None, neutral_admission=None, program_metadata=None, world_projection=None, canonical_run_directory=None, field_facts=None,
                             canonical_neutral_layout=None) -> NativeStagePlan:
    """Reuse the sole full solved-slot projection, changing only control transport.

    The verified structural seed supplies private bootstrap slots; published
    field records remain protected inputs and supply every solved carrier.
    """
    if world_projection is not None:
        from msplatform.adapters.simion.native_plans import plan_split_scalar_world_tracing
        return plan_split_scalar_world_tracing(world_projection, world_iob_record=field_workbench_record,
            program=program, native_source_rows=native_source_rows, run_directory=run_directory,
            native_path_resource=native_path_resource, canonical_run_directory=canonical_run_directory)
    if neutral_admission is not None:
        from msplatform.adapters.simion.tracing_workbench import plan_neutral_sampled_tracing_workbench
        return plan_neutral_sampled_tracing_workbench(compiled, admission=neutral_admission, run_directory=run_directory, program=program, native_source_rows=native_source_rows, native_path_resource=native_path_resource)
    if compiled.frontend_geometry.get('role') == 'simion_ip_mr_complete_geometry':
        if ip_mr_admission is None:
            raise ValueError('verified sampled IP鈥揗R FieldBundle admission required')
        from msplatform.adapters.simion.tracing_workbench import plan_ip_mr_tracing_workbench
        return plan_ip_mr_tracing_workbench(compiled, admission=ip_mr_admission, run_directory=run_directory,
            program=program, program_metadata=program_metadata, native_source_rows=native_source_rows, native_path_resource=native_path_resource)
    if ip_mr_admission is not None:
        raise ValueError('sampled IP鈥揗R admission requires the matching geometry role')
    if compiled.frontend_geometry.get('role') in {'simion_independent_rf_geometry','simion_independent_oa_geometry','simion_rf_ip_geometry','simion_neutral_world_collision_geometry'}:
        from msplatform.adapters.simion.tracing_workbench import plan_rf_tracing_workbench
        return plan_rf_tracing_workbench(compiled,carriers=carriers,run_directory=run_directory,
            program=program,native_source_rows=native_source_rows,native_path_resource=native_path_resource,
            program_metadata=program_metadata, canonical_neutral_layout=canonical_neutral_layout)
    from msplatform.adapters.simion.native_plans import plan_field_workbench
    from msplatform.adapters.simion.resources import structural_seed_path, STRUCTURAL_SEEDS, native_resource_path
    from msplatform.adapters.simion.field_identity import _require_sha256
    if not native_source_rows:
        raise ValueError('empty birth cohort must not construct a native tracing workbench')
    root = Path(run_directory)
    if not root.is_absolute() or not str(root).isascii():
        raise ValueError('tracing requires the existing owner absolute ASCII native projection')
    count = 4 + int('entrance_refinement' in compiled.frontend_geometry['numerical_domains'])
    size,digest = STRUCTURAL_SEEDS[count]
    template = dict(path=str(structural_seed_path(count)),bytes=size,sha256=digest)
    projection = plan_field_workbench(compiled,field_design=field_design,field_facts=field_facts,components_resolved=components_resolved,
        carriers=carriers,response_fields=response_fields,run_directory=root,
        seed_record=template,native_path_resource=native_path_resource)
    if type(field_workbench_record.get('bytes')) is not int or field_workbench_record['bytes'] <= 0:
        raise ValueError('tracing requires its actual published solved workbench record')
    _require_sha256(field_workbench_record.get('sha256'),'field workbench')
    seed = Path(field_workbench_record['path'])
    if not seed.is_absolute() or not str(seed).isascii() or seed.suffix.lower() != '.iob':
        raise ValueError('field workbench needs an explicit supported native input path')
    original = projection.materializations[str(root/'inputs/field_iob.lua')]
    canonical_output = canonical_run_directory is not None and compiled.frontend_geometry.get('role') == 'simion_split_oa_tof_geometry'
    output = (Path(canonical_run_directory) if canonical_output else root)/'simion/tracing/instrument.iob'
    spec = root/'inputs/tracing_iob.lua'
    text = ('local spec=(function()\n'+original+'\nend)()\n'
            +'spec.output_iob='+lua_value(str(output))+'\n'
            +('spec.preserve_canonical_output=true\n' if canonical_output else '')+'return spec\n')
    materializations = {str(spec):text,str(output.with_suffix('.lua')):program,
                        str(output.with_suffix('.fly2')):render_restart_fly2(native_source_rows)}
    wrapper = native_resource_path('build_tracing_iob.lua')
    operations = tuple(dict(operation_id=name,role='SIMION',stage='prepare',
        arguments=['--nogui','--noprompt','lua',str(wrapper),str(spec),mode,str(native_path_resource)],
        outputs=[str(output)] if mode=='build' else [],success_marker=marker)
        for name,mode,marker in [('build_tracing_iob','build','SINGLE_REFLECTION_IOB=PASS'),
                                 ('verify_tracing_iob','verify','SINGLE_REFLECTION_IOB_REOPEN=PASS')])
    return NativeStagePlan(materializations,projection.input_copies,operations,(str(output),))


def _render_tracing_controls(model, plan: dict, *, field_design: dict, stored_bank: dict,
                              frontend_records: Mapping, downstream_assets: Mapping,
                              downstream_receipt: Mapping, native_sources: Mapping,
                              discovery_resolver: Callable[..., dict] | None = None, split_facts=None, field_facts=None, hs1_gas=None, rebuild_split_model=None) -> dict:
    """Adapt published field protocols once; never read a cache generation path.

    The caller obtains frontend_records from FieldBundle domain/member data keys
    and downstream_assets from the unique full-family closure validator.
    """
    if plan['flight'].get('tracing_kind') == 'neutral_sampled':
        from msplatform.adapters.simion.rf_tracing_program import render_rf_controls
        geometry = model_geometry(model).frontend_geometry
        slots = ([None] + [f'domain_{i:02d}' for i in range(1, len(geometry['domain_order']) + 1)]
                 if geometry.get('role') == 'simion_neutral_multi_domain_collision_geometry'
                 else [None, 'world'])
        return render_rf_controls(model, plan, assets=frontend_records, native_sources=native_sources,
                                  scalar_bindings=plan['scalar_field_basis'], slot_domains=slots, hs1_gas=hs1_gas)
    if plan['flight'].get('tracing_kind') == 'ip_mr':
        from msplatform.adapters.simion.rf_tracing_program import render_rf_controls
        policy = plan['collision_priority']
        roles = policy['roles']
        domains = [None, roles['rf'], roles['ip'], roles['analyzer'], roles['detector']]
        result = render_rf_controls(model,plan,assets=frontend_records,native_sources=native_sources,
                                    scalar_bindings=plan['scalar_field_basis'],slot_domains=domains, hs1_gas=hs1_gas)
        if result['build_metadata'].get('collision_priority_applied') is not True:
            raise ValueError('sampled tracing requires the verified collision priority Program')
        return result
    if plan['flight'].get('tracing_kind') in {'independent_rf','independent_oa','rf_ip','static_world'}:
        from msplatform.adapters.simion.rf_tracing_program import render_rf_controls
        return render_rf_controls(model,plan,assets=frontend_records,native_sources=native_sources, hs1_gas=hs1_gas)
    from msplatform.adapters.simion.field_bank import field_bank
    from msplatform.adapters.simion.field_identity import working_point_member_id
    from msplatform.adapters.simion.tracing_program import build_successor_program, DOWNSTREAM_STATIC_ASSET_ROLE, DOWNSTREAM_STATIC_ASSET_REPRESENTATION

    if not plan['rows']:
        raise ValueError('empty birth cohort has no native Program or particle file')
    document = require_prepared_model(model)
    compiled = model_geometry(model,downstream_drive=True)
    geometry = compiled.frontend_geometry
    domains = [row['domain_id'] for row in field_design['domains']]
    if stored_bank != field_bank(field_design,domains):
        raise ValueError('published field bank differs from its actual design')
    expected_members = [working_point_member_id(point) for point in field_design['working_points']]
    if set(frontend_records) != set(domains) or any(set(rows) != set(expected_members) for rows in frontend_records.values()):
        raise ValueError('published owned response records do not cover the actual bank')
    bank = copy.deepcopy(stored_bank)
    world = plan.get('scalar_field_basis', {}).get('role') == 'split_off_on_scalar_binding'
    paths,carriers,responses,guards = {},{},[],[]
    for domain,row in zip(domains,bank['dynamic_roles'],strict=True):
        role = 'accelerator_main' if domain=='parent' else domain
        row.update(role=role,instance_index=(4 if world else 3) if domain=='parent' else 5)
        records = frontend_records[domain]
        for member,record in records.items():
            if Path(record['path']).name != ('frontend' if domain=='parent' else 'frontend_entrance_refinement')+'.'+member+'.pa':
                raise ValueError('published response basename differs from canonical field member')
        carriers['accelerator' if domain=='parent' else domain] = records['carrier_off']
        rf_members = [working_point_member_id(point) for point in field_design['working_points'] if point['kind']=='rf_reference']
        paths[role] = dict(rf_differential_pa_paths=[records[key]['path'] for key in rf_members],
                          **({'pulse_delta_pa_path':records['pulse_delta']['path']} if 'pulse_delta' in records else {}))
        definition = next(value for value in field_design['domains'] if value['domain_id']==domain)
        grid = dict(definition['dimensions'],**{f'd{a}_mm':definition['cell_mm_xyz'][a] for a in 'xyz'})
        responses.extend(dict(domain=domain,kind=key,path=record['path'],grid=grid)
                         for key,record in records.items() if key!='carrier_off')
        guards.extend(records.values())
    static_rows = []
    if set(downstream_assets) != {'flight_tube','reflectron','detector'}:
        raise ValueError('tracing needs all actual downstream field roles')
    for role,index in ([('flight_tube',2),('reflectron',3),('detector',5)] if world
                       else [('flight_tube',1),('reflectron',2),('detector',4)]):
        asset = downstream_assets[role]
        record = asset['carrier_record']
        carriers[role] = record
        guards.extend(asset['family_records'])
        if record not in asset['family_records']:
            guards.append(record)
        representation = ('standalone_voltageized_static_pa' if role == 'reflectron'
                          else 'run_private_native_static_family' if record['path'].lower().endswith('.pa0')
                          else 'analytic_zero_ground_standalone')
        static_rows.append(dict(role=role,instance_index=index,
            representation=representation, carrier_pa_basename=Path(record['path']).name,
            **({} if role=='reflectron' else {'family_members':[Path(value['path']).name for value in asset['family_records']]})))
    static = dict(schema_version=1,role=DOWNSTREAM_STATIC_ASSET_ROLE,
        runtime_representation=DOWNSTREAM_STATIC_ASSET_REPRESENTATION,
        receipt={key:downstream_receipt[key] for key in ('path','bytes','sha256')},static_roles=static_rows)
    if geometry.get('role') != 'simion_split_oa_tof_geometry':
        raise ValueError('native assembly Program requires independently resolved OA and TOF')
    multipoles = tuple(name for name in geometry['electrode_bindings'] if name != geometry['oa_instance_id'])
    tof = geometry['tof_instance_id']
    ids = [row['particle_id'] for row in plan['rows']]
    metadata = {}
    observation = plan['observations'].get('native_field_observation')
    selected_observation = None
    if observation is not None and observation['eligible_batch_anchor_particle_id'] in ids:
        selected_observation = dict(specification=observation, evidence_context=dict(
            phase='public_trace', clock_epoch_id=document['drive']['clock']['clock_epoch_id'],
            mother_particle_ids=copy.deepcopy(plan['source_provenance']['mother_particle_ids']),
            field_records=copy.deepcopy(frontend_records),
            field_manifest_identity=copy.deepcopy(plan['field_manifest_identity'])))
        if plan.get('scalar_field_basis') is not None:
            selected_observation['evidence_context']['scalar_sources'] = {
                name: copy.deepcopy(item['records']) for name, item in plan['scalar_field_basis']['bases'].items()}
        if observation['domain_id'] in downstream_assets:
            selected_observation['evidence_context']['observation_basis'] = 'native_entry_gradient_no_extra_query'
            selected_observation['evidence_context']['static_carrier_record'] = copy.deepcopy(downstream_assets[observation['domain_id']]['carrier_record'])
    scalar = plan.get('scalar_field_basis')
    if scalar is not None:
        for item in scalar['bases'].values():
            guards.extend(item['records'].values())
            for level in item.get('refinement_windows', []): guards.extend(level['records'].values())
        unique = {}; distinct = []
        for record in guards:
            key = os.path.normcase(str(Path(record['path']).resolve()))
            identity = (record['bytes'], record['sha256'], record.get('retention_role'))
            if key in unique:
                if unique[key] != identity: raise ValueError('conflicting immutable input record: ' + key)
                continue
            unique[key] = identity; distinct.append(record)
        guards = distinct
    program = build_successor_program({key:document['components_resolved'][key] for key in multipoles},
        field_design,document['components_resolved'][tof],frontend_geometry=geometry,flight=plan['flight'],
        birth_times_us=[row['instrument_time_us'] for row in plan['rows']],particle_ids=ids,
        initial_velocities_mm_per_us=[[row['velocity_'+a+'_m_s']/1000 for a in 'xyz'] for row in plan['rows']],
        original_birth_times_us=[row['particle_birth_time_us'] for row in plan['rows']],
        absolute_deadlines_us=[plan['absolute_deadlines_us_by_particle_id'][pid] for pid in ids],
        standalone_dynamic_field_bank=bank,standalone_dynamic_field_paths=paths,downstream_static_fields=static,
        build_metadata=metadata,plane_observations=plan['observations']['plane_observations'] or None,
        consumed_plane_events=plan['propagation']['consumed_plane_events'],propagation_stop=plan['propagation']['stop'],
        prepared_model=model,field_intervention=plan['observations'].get('field_intervention'),
        pulse_discovery=plan['observations'].get('pulse_discovery'),
        field_manifest_identity=plan.get('field_manifest_identity'),
        field_product_id=plan.get('discovery_field_product_id'),
        **({'field_observation':selected_observation} if selected_observation is not None else {}),
        **({'scalar_field_basis':scalar} if scalar is not None else {}),**native_sources, discovery_resolver=discovery_resolver, split_facts=split_facts,field_facts=field_facts,
        rebuild_split_model=rebuild_split_model)
    return dict(program=program,build_metadata=metadata,carriers=carriers,response_fields=responses,
                immutable_input_records=list(guards),flight=plan['flight'])


def _collect_unit_field_observation(plan, batches, logs, render_unit):
    """Bind native unit metadata to current inputs before parsing final logs."""
    from msplatform.adapters.simion.tracing_field_observation import collect_native_field_observations
    observation=plan['observations']['native_field_observation']
    source_rows={row['particle_id']:row for row in plan['rows']}
    if len(plan['units'])!=len(batches):raise ValueError('tracing observation units differ')
    expected={}
    for unit,case in zip(plan['units'],batches,strict=True):
        if unit['expected_particle_ids']!=case['expected_particle_ids']:
            raise ValueError('tracing observation unit identity differs')
        if observation['eligible_batch_anchor_particle_id'] not in unit['expected_particle_ids']:
            continue
        rebuilt=render_unit(unit)
        actual=case.get('build_metadata',{}).get('native_field_observation')
        if rebuilt is None or rebuilt!=actual or rebuilt['specification']!=observation:
            raise ValueError('tracing unit observation context differs from current verified inputs')
        expected[tuple(unit['expected_particle_ids'])]=rebuilt['context']
    def expected_context(case):return expected[tuple(case['expected_particle_ids'])]
    return collect_native_field_observations(logs,batches,source_rows,observation,expected_context)


def prepare_tracing_unit(model, subset, *, field_design, stored_bank, frontend_records,
                         downstream_assets, downstream_receipt, native_sources,
                         terminal_recorder_source, native_run, compiled, field_workbench_record,
                         run_directory, native_path_resource, ip_mr_admission, neutral_admission,
                         world_projection, canonical_run_directory, discovery_resolver=None, split_facts=None, field_facts=None,
                         canonical_neutral_layout=None, hs1_gas=None, rebuild_split_model=None):
    """Project one admitted unit to exact native controls and a workbench plan."""
    from msplatform.adapters.simion.terminal_recording import append_terminal_recorder
    controls = _render_tracing_controls(model,subset,field_design=field_design,stored_bank=stored_bank,
        frontend_records=frontend_records,downstream_assets=downstream_assets,downstream_receipt=downstream_receipt,
        native_sources=native_sources,discovery_resolver=discovery_resolver,split_facts=split_facts,field_facts=field_facts, hs1_gas=hs1_gas, rebuild_split_model=rebuild_split_model)
    controls['program'] = append_terminal_recorder(controls['program'],
        recorder_source=terminal_recorder_source,native_run=native_run)
    controls['build_metadata']['terminal_evidence'] = dict(schema_version=1,native_run=native_run)
    native_plan = plan_tracing_workbench(compiled,field_design=field_design,
        components_resolved=require_prepared_model(model)['components_resolved'],
        carriers=controls['carriers'],response_fields=controls['response_fields'],
        field_workbench_record=field_workbench_record,run_directory=run_directory,
        program=controls['program'],native_source_rows=subset['native_source_rows'],
        native_path_resource=native_path_resource,ip_mr_admission=ip_mr_admission,
        neutral_admission=neutral_admission,program_metadata=controls['build_metadata'],
        world_projection=world_projection,canonical_run_directory=canonical_run_directory,field_facts=field_facts,
        canonical_neutral_layout=canonical_neutral_layout)
    return controls,native_plan


def tracing_control_guard_paths(plan, run_directory):
    """Return the native control files that must guard the IOB preparation."""
    root = Path(run_directory)
    spec_name = ('tracing_world_iob.lua' if plan.get('scalar_field_basis', {}).get('role') == 'split_off_on_scalar_binding'
                 else 'tracing_iob.lua')
    paths = [root/'inputs'/spec_name]
    if plan['flight'].get('tracing_kind') in {'ip_mr', 'neutral_sampled'}:
        paths.append(root/'inputs/sampled_basis.json')
    return paths


def tracing_prepare_arguments(operation, *, native_source_directory, resource_names, executable,
                              allow_asynchronous_io):
    """Encode a native preparation command using already frozen resources."""
    from msplatform.adapters.simion.native_io import apply_native_io_mode
    arguments = [str(Path(native_source_directory)/Path(value).name)
                 if Path(value).name in resource_names else value for value in operation['arguments']]
    return apply_native_io_mode([str(executable),*arguments],allow_asynchronous_io=allow_asynchronous_io)


def tracing_fly_arguments(executable, workbench, *, allow_asynchronous_io, native_fast_adjust=False):
    """Keep adjusted scalar state in memory and never save candidate arrays."""
    from msplatform.adapters.simion.native_io import apply_native_io_mode
    mode = ['--disk=0', '--restore-potentials=0', '--remove-pas=0'] if native_fast_adjust else []
    return apply_native_io_mode([str(executable),'--nogui','--noprompt',
        'fly','--retain-trajectories','0',*mode,str(workbench)],allow_asynchronous_io=allow_asynchronous_io)


def require_tracing_workbench_completion(stdout_bytes, operation):
    """Require the actual native build/reopen marker, never infer completion."""
    if operation['success_marker'].encode() not in stdout_bytes:
        raise ValueError('tracing workbench completion marker is absent')
