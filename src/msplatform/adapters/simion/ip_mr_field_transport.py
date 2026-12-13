"""Project IP–MR native priority and prepare admitted collision PAs and IOB."""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Mapping

from msplatform.io.manifest_records import verify_record


from msplatform.io.manifest_records import freeze_file
from msplatform.execution.resources import resource_path
from msplatform.execution.run_paths import project_run_path
from msplatform.io.manifest_records import file_record
from msplatform.adapters.simion.collision_conversion import collision_conversion_result
from msplatform.adapters.simion.ip_mr_collision import project_collision_iob
from msplatform.adapters.simion.native_io import apply_native_io_mode
from msplatform.adapters.simion.resources import native_resource_path, structural_seed_path
from msplatform.adapters.simion.lua_serialization import lua_value


def project_ip_mr_bindings(document, admission, *, native_paths=True):
    """Check common IP–MR bindings, projecting PA paths only for actual rendering."""
    if (not isinstance(admission,dict) or admission.get('schema_version') not in (1, 2)
            or admission.get('role')!='ip_mr_scalar_basis_binding'
            or admission.get('model_identity_sha256')!=document['model_identity_sha256']):
        raise ValueError('matching admitted IP閳ユ彈R scalar basis required')
    bases=admission['bases']
    rows=[row for row in document['native_drive_rows'] if row['kind']=='ip_schedule']
    rf=[row for row in document['native_drive_rows'] if row['kind']=='rf']
    if len(rows)!=15 or {row['schedule_index'] for row in rows}!=set(range(1,16)):
        raise ValueError('complete explicit IP schedule group mapping required')
    groups=[dict(instance_id=row['instance_id'],electrode_group_id=row['electrode_group_id'],
        schedule_index=row['schedule_index'],coefficient='model_drive.evaluate_at.voltage_v') for row in rows]
    if admission.get('ip_groups')!=groups:
        raise ValueError('admitted IP group/index mapping differs from model')
    if rf:
        signature={(row['waveform'],row['frequency_hz'],row['phase_rad']) for row in rf}
        if len(signature)!=1:
            raise ValueError('one admitted RF reference cannot cover multiple RF signatures')
        row=rf[0];rf_identity=dict(instance_id=row['instance_id'],waveform=row['waveform'],
            frequency_hz=row['frequency_hz'],phase_rad=row['phase_rad'],coefficient='dimensionless_rf_waveform')
        if admission.get('rf')!=rf_identity:
            raise ValueError('admitted RF signature differs from model')
    elif admission.get('rf') is not None:
        raise ValueError('admitted RF signature differs from model')
    expected={'carrier'}|{'ip_'+str(i) for i in range(1,16)}|({'rf_reference'} if rf else set())
    if set(bases)!=expected:
        raise ValueError('admitted scalar basis coverage differs from model')
    records=[]
    def mask_identity(grid, record):
        # Optional for legacy/inert bindings; actual admission supplies all fields.
        if not all(key in record for key in ('sha256','bytes')) or not grid.get('frame_id'):
            return {}
        return {'mask_identity': dict(sha256=record['sha256'], bytes=record['bytes'], frame_id=grid['frame_id'])}
    def project(level):
        grid, selected = level['grid'], level['records']
        records.extend(copy.deepcopy(list(selected.values())))
        if not native_paths:
            typed = admission['schema_version'] == 2
            required = {'scalar_grid', 'grid'} if typed else {'field_v', 'field_valid', 'grid'}
            forbidden = {'field_v', 'field_valid'} if typed else {'scalar_grid'}
            if not required <= selected.keys() or forbidden & selected.keys():
                raise ValueError('IP–MR admitted scalar records differ from the basis schema')
            return {}
        if not {'field_v', 'field_valid'} <= selected.keys():
            raise ValueError('IP–MR Program requires the private native PA pair for its scalar grid')
        return dict(mode='comsol_static_scalar_v', scalar_pa=selected['field_v']['path'],
                    valid_pa=selected['field_valid']['path'], origin_mm=grid['origin_mm'],
                    pitch_mm=grid['pitch_mm'], dimensions=grid['dimensions'],
                    ideal_sheet_projection=level['ideal_sheet_projection'],
                    **mask_identity(grid, selected['field_valid']))

    def binding(name):
        item = bases[name]
        projected = project(item)
        if item.get('refinement_windows'):
            projected['refinement_windows'] = [
                dict(project(level), name=level['name'], active_box_mm=level['active_box_mm'])
                for level in item['refinement_windows']]
        return projected
    terms=[dict(binding=binding('carrier'),coefficient=dict(kind='constant'))]
    for row in rows:
        terms.append(dict(binding=binding('ip_'+str(row['schedule_index'])),coefficient=dict(
            kind='scientific_group_voltage',instance_id=row['instance_id'],electrode_group_id=row['electrode_group_id'])))
    if rf:
        row=rf[0]
        if document['drive']['clock']['phase_reference_instrument_time_us'] != 0:
            raise ValueError('RF phase reference must be instrument time zero')
        terms.append(dict(binding=binding('rf_reference'),coefficient=dict(kind='canonical_rf_waveform',
            waveform=row['waveform'],frequency_hz=row['frequency_hz'],phase_rad=row['phase_rad'])))
    return dict(model_identity_sha256=document['model_identity_sha256'],bases=terms),records


def collision_preparation_source_paths() -> dict[str, Path]:
    """Return the exact technical code used for collision instance placement."""
    from msplatform.adapters.simion import iob_placement
    return {'ip_mr_field_transport': Path(__file__).resolve(strict=True),
            'iob_placement': Path(iob_placement.__file__).resolve(strict=True)}


def _priority_projection(model: Any, binding: Mapping[str, Any],
                         priority_evidence: Mapping[str, Mapping[str, Any]], *, priority_validator=None) -> dict[str, Any]:
    """Validate explicit background/slot geometry without materializing an output."""
    from msplatform.adapters.simion.prepared_model import model_geometry
    from msplatform.adapters.simion.iob_placement import rigid_iob_placement
    if not isinstance(priority_evidence,Mapping) or set(priority_evidence)!={'boxes_record','clearance_record','source_record'}:
        raise ValueError('explicit numerical boxes and clearance/source evidence required')
    grid=binding['grid'];origin=grid['origin_mm'];pitch=grid['pitch_mm'];dims=grid['dimensions']
    if any(type(n) is not int or n<3 for n in dims):raise ValueError('background grid requires at least three nodes per axis')
    compiled=model_geometry(model);geo=compiled.frontend_geometry
    projects=geo['composition_plan']['components'];selected=geo['composition_plan']['scope']['instance_ids']
    def component(project: str) -> str:
        values=[name for name in selected if projects[name]['component_id']==project]
        if len(values)!=1:raise ValueError('one explicitly selected '+project+' required')
        return values[0]
    rf=component('rf_multipole_ion_optics');ip=component('ion_processor')
    mr=component('multi_reflection_tof');background_id='numerical_background'
    roles=dict(background=background_id,rf=rf,ip=ip,analyzer=mr+'_analyzer',detector=mr+'_detector')
    background_bounds=[[origin[i],origin[i]+(dims[i]-1)*pitch[i]] for i in range(3)]
    instances=[dict(role=background_id,instance_index=1,priority_number=1,
        grid={**dict(zip(('nx','ny','nz'),dims)),**dict(zip(('dx_mm','dy_mm','dz_mm'),pitch))},
        rotation=[[1,0,0],[0,1,0],[0,0,1]],placement=dict(x_mm=origin[0],y_mm=origin[1],z_mm=origin[2],
        az_deg=0,el_deg=0,rt_deg=0,scale=1))]
    for index,name in enumerate((rf,ip,mr+'_analyzer',mr+'_detector'),2):
        domain=geo['numerical_domains'][name];pose=geo['asset_poses'][name]
        instances.append(dict(role=name,instance_index=index,priority_number=index,
            grid={**domain['dimensions'],**{'d'+a+'_mm':domain['cell_mm_xyz'][a] for a in 'xyz'}},
            rotation=pose['rotation'],placement=rigid_iob_placement(pose,origin_mm=[domain['instance_origin_mm'][a] for a in 'xyz'])))
    if not callable(priority_validator):
        raise ValueError('IP-MR priority requires explicit source and clearance admission')
    verified=priority_validator(compiled,instances=instances,roles=roles,background_bounds_mm=background_bounds,**dict(priority_evidence))
    return dict(compiled=compiled,grid=copy.deepcopy(grid),roles=roles,instances=instances,
                background_bounds_mm=background_bounds,verified_priority=verified)



def execute_ip_mr_collision_preparation(session, *, plan, priority_evidence, limits,
        allow_asynchronous_io, operation_ids, declare_owned_path, code_guards):
    """Prepare the admitted collision/background PAs and IOB under the existing owner."""
    owned = declare_owned_path
    owned_root = session.artifact_run_dir
    tasks = plan['geometry_plan']['tasks']
    ids = operation_ids
    def project(path: str | Path) -> str:
        return project_run_path(str(path),session.artifact_run_dir,session.run_dir)

    priority=plan['priority_projection']
    grid=priority['grid'];pitch=grid['pitch_mm'];dims=grid['dimensions']
    compiled=priority['compiled'];roles=priority['roles']
    background_id=roles['background']

    frozen=session.input_dir/'native_sources'
    native_names=('raw_collision_pa.lua','create_numerical_background.lua','reopen_numerical_background.lua',
                  'build_geometry_iob.lua','iob_core.lua')
    resources={name:native_resource_path(name) for name in native_names}
    resources['native_run_path.lua']=resource_path('native_run_path.lua')
    resource_records={}
    for name,path in resources.items():
        target=owned(frozen/name,'required_evidence');target.parent.mkdir(parents=True,exist_ok=True)
        source_record=file_record(path,'required_evidence');freeze_file(path,target)
        record=file_record(session.canonical_path(target),'required_evidence')
        if any(record[k]!=source_record[k] for k in ('bytes','sha256')):
            raise ValueError('frozen native resource differs: '+name)
        session.add_input('sampled_native_'+name,record);resource_records[name]=record

    def run(operation: str, args: list[str], marker: str, guards: list[Mapping[str, Any]]) -> dict[str, Any]:
        argv=apply_native_io_mode([str(session.context.tools['simion']),'--nogui','--noprompt',*args],
                                 allow_asynchronous_io=allow_asynchronous_io)
        unique_guards={}
        closure=plan['immutable_input_records'] if operation in (ids[0],'collision_iob_verify') else ()
        if operation=='collision_iob_verify':
            for record in closure:verify_record('sampled field source before final native operation',dict(record))
        for record in [*guards,*code_guards,*priority_evidence.values(),*closure]:
            path=str(Path(record['path']).resolve());prior=unique_guards.get(path)
            if prior is not None and any(prior[k]!=record[k] for k in ('bytes','sha256')):
                raise ValueError('one native input path has conflicting identities')
            unique_guards[path]=dict(record)
        session.run_process(operation,executable=session.context.tools['simion'],arguments=argv[1:],
                            role='SIMION',stage='prepare',limits=limits,
                            immutable_input_records=list(unique_guards.values()))
        ordinal=session.expected_operation_ids.index(operation)+1
        log=session.canonical_path(session.log_dir/f'operation_{ordinal:04d}.stdout.log')
        if marker.encode('ascii') not in log.read_bytes():
            raise ValueError('sampled field native completion marker missing: '+operation)
        return file_record(log,'required_evidence')

    collision_records={};audits=[]
    for task in tasks:
        target=owned(Path(task['output_path']),'solver_native_binary')
        surface=owned(target.with_suffix('.pa-surf'),'solver_native_binary')
        target.parent.mkdir(parents=True,exist_ok=True)
        guards=[*task['source_records'].values(),resource_records['raw_collision_pa.lua'],resource_records['native_run_path.lua']]
        base=['lua',project(resource_records['raw_collision_pa.lua']['path'])]
        tail=[project(task['raw_path']),project(target),project(resource_records['native_run_path.lua']['path'])]
        state=task['source_records'].get('surface_state')
        if state: tail.append(project(state['path']))
        built=run(task['build_operation'],[*base,'build',*tail],'RAW_COLLISION_BUILD=PASS',guards)
        out=file_record(session.canonical_path(target),'solver_native_binary')
        surf=file_record(session.canonical_path(surface),'solver_native_binary') if surface.is_file() else None
        verified=run(task['verify_operation'],[*base,'verify',*tail],'RAW_COLLISION_VERIFY=PASS',[*guards,out,*([surf] if surf else [])])
        audit=collision_conversion_result(plan['geometry_plan'],task,output_record=out,surface_record=surf,
            build_log_record=built,verify_log_record=verified,converter_record=resource_records['raw_collision_pa.lua'])
        audits.append(audit)
        collision_records[task['role']]=dict(pa=out,surface_witnesses=task['source_records']['surface_witnesses'])
        if surf: collision_records[task['role']]['fractional_surface']=surf
        if state: collision_records[task['role']]['surface_state']=state

    background=owned(owned_root/'simion/collision/background.pa','solver_native_binary')
    background.parent.mkdir(parents=True,exist_ok=True)
    args=[project(background),*(str(x) for x in dims),*(format(x,'.17g') for x in pitch),project(resource_records['native_run_path.lua']['path'])]
    run('background_build',['lua',project(resource_records['create_numerical_background.lua']['path']),*args],
        'NUMERICAL_CARRIER_REOPEN=PASS',[resource_records['create_numerical_background.lua'],resource_records['native_run_path.lua']])
    bg=file_record(session.canonical_path(background),'solver_native_binary')
    run('background_verify',['lua',project(resource_records['reopen_numerical_background.lua']['path']),*args],
        'NUMERICAL_CARRIER_COLD_REOPEN=PASS',[bg,resource_records['reopen_numerical_background.lua'],resource_records['native_run_path.lua']])

    collision_records[background_id]={'pa':bg}
    seed_source=structural_seed_path(5);seed=owned(session.input_dir/'collision_seed/5_instance_seed.iob','required_evidence')
    seed.parent.mkdir(parents=True,exist_ok=True);freeze_file(seed_source,seed)
    seed_record=file_record(session.canonical_path(seed),'required_evidence');session.add_input('collision_seed',seed_record)
    control=owned(session.input_dir/'collision_empty.fly2','required_evidence');control.parent.mkdir(parents=True,exist_ok=True)
    control.write_text('particles{coordinates=0,}\n',encoding='utf8');control_record=file_record(session.canonical_path(control),'required_evidence');session.add_input('collision_empty',control_record)
    iob=owned(owned_root/'simion/collision/collision.iob','solver_native_binary')
    owned(iob.with_suffix('.fly2'),'required_evidence')
    for index in range(1,6):owned(seed.parent/f'iob_seed_placeholder_{index:02d}.pa0','solver_native_binary')
    selected_spec=project_collision_iob(compiled,policy=priority['verified_priority'],asset_records=collision_records,seed_record=seed_record,empty_control_record=control_record,output_iob=iob)
    policy_path=owned(session.input_dir/'collision_priority.json','required_evidence')
    policy_path.write_text(json.dumps(selected_spec['policy'],allow_nan=False,indent=2)+'\n',encoding='utf8')
    policy_record=file_record(session.canonical_path(policy_path),'required_evidence');session.add_input('collision_priority',policy_record)
    spec=owned(session.input_dir/'collision_iob.lua','required_evidence')
    from msplatform.adapters.simion.lua_serialization import bind_native_wire_paths
    from msplatform.adapters.simion.surface_wire import write_private_surface_wire
    surface_wires = {
        row['surface_witnesses']['path']: write_private_surface_wire(
            session, row['surface_witnesses'], name=role + '_surface.csv')
        for role, row in collision_records.items() if 'surface_witnesses' in row
    }
    spec.write_text(bind_native_wire_paths('return '+lua_value(selected_spec['spec'])+'\n', surface_wires, field='surface_witnesses'),encoding='utf8')
    spec_record=file_record(session.canonical_path(spec),'required_evidence');session.add_input('collision_iob_spec',spec_record)
    guards=[spec_record, policy_record, *selected_spec['immutable_records'],
        *(file_record(path, 'required_evidence') for path in surface_wires.values()),resource_records['iob_core.lua'],resource_records['build_geometry_iob.lua'],resource_records['native_run_path.lua']]
    wrapper=project(resource_records['build_geometry_iob.lua']['path']);spec_path=project(spec);path_resource=project(resource_records['native_run_path.lua']['path'])
    run('collision_iob_build',['lua',wrapper,spec_path,'build_geometry',path_resource],'IP_MR_COLLISION_IOB=PASS',guards)
    iob_record=file_record(session.canonical_path(iob),'solver_native_binary')
    run('collision_iob_verify',['lua',wrapper,spec_path,'verify_geometry',path_resource],'IP_MR_COLLISION_IOB_REOPEN=PASS',[*guards,iob_record])

    return dict(collision_records=collision_records, audits=audits, background=background,
        background_record=bg, iob=iob, iob_record=iob_record, policy_record=policy_record,
        spec_record=spec_record, background_id=background_id)
