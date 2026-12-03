"""Prepare manifest-bound OA SIMION axis-sampling inputs without historic code."""
from contextlib import contextmanager
from pathlib import Path
import json
import math
import shutil
from msplatform.execution.native_source_guard import guard_formal_v1
from msplatform.io.manifest_records import file_record, verify_record
from msplatform.io.file_identity import guarded_file_identity
from msplatform.adapters.simion.resources import native_resource_path, structural_seed_path
from msplatform.execution.resources import resource_path
from msplatform.adapters.simion.lua_serialization import lua_value

PROJECT = 'single_reflection_oa_tof_mass_analyzer'
ROLES = {'simion_bundle_020':'flight_tube','simion_bundle_031':'reflectron',
         'simion_bundle_003':'accelerator','simion_bundle_016':'detector'}
GEOMETRY_ROLE = 'simion_bundle_051'
OPERATIONS = ('oa_axis_build','oa_axis_reopen','oa_axis_sample')
DEPENDENCIES = {'oa_axis_reopen':['oa_axis_build'], 'oa_axis_sample':['oa_axis_reopen']}
VECTOR_OPERATIONS = ('oa_vector_build','oa_vector_reopen','oa_vector_sample')
VECTOR_DEPENDENCIES = {'oa_vector_reopen':['oa_vector_build'], 'oa_vector_sample':['oa_vector_reopen']}

def sampling_environment(contract):
    g=contract['geometry_mm']; s=contract['particle_source']; c=contract['coordinate_convention']
    values={'OATOF_ACCELERATOR_AXIS_X_MM':c['accelerator_axis_x'],
        'OATOF_REFLECTRON_AXIS_X_MM':c['reflectron_axis'][0],
        'OATOF_SOURCE_Z_MIN_MM':s['center_z_mm']-s['size_z_mm']/2,
        'OATOF_SOURCE_Z_MAX_MM':s['center_z_mm']+s['size_z_mm']/2,
        'OATOF_ACCELERATOR_SAMPLE_Z_MIN_MM':g['accelerator_repeller_z']+0.2,
        'OATOF_ACCELERATOR_SAMPLE_Z_MAX_MM':g['accelerator_grid2_z']-0.2,
        'OATOF_REFLECTRON_SAMPLE_Z_MIN_MM':g['L_flight']+0.25,
        'OATOF_REFLECTRON_SAMPLE_Z_MAX_MM':g['L_flight']+g['L_reflectron']-0.25}
    if any(type(x) not in (int,float) or not math.isfinite(x) for x in values.values()):
        raise ValueError('axis sample coordinates must be finite')
    for first,last in (('OATOF_SOURCE_Z_MIN_MM','OATOF_SOURCE_Z_MAX_MM'),('OATOF_ACCELERATOR_SAMPLE_Z_MIN_MM','OATOF_ACCELERATOR_SAMPLE_Z_MAX_MM'),('OATOF_REFLECTRON_SAMPLE_Z_MIN_MM','OATOF_REFLECTRON_SAMPLE_Z_MAX_MM')):
        if values[first]>values[last]:raise ValueError('axis sample interval is empty')
    return {name:format(value,'.17g') for name,value in values.items()}

@contextmanager
def _historical_sampling_workbench(session, *, manifest_record, artifact_project_root,
                                   simion_executable, limits, operations, runtime_name, sampler_name):
    """Hold the four recorded fields while current build and cold reopen run."""
    runtime = session.run_dir/runtime_name
    runtime.mkdir()
    guards=[]
    def freeze(source, name, role='required_evidence'):
        target=session.declare_file(runtime/name,role)
        shutil.copyfile(source,target)
        source_record=file_record(source,role)
        verify_record('OA axis frozen resource',dict(source_record,path=str(target)))
        item=file_record(target,role); guards.append(item)
        return target
    seed=freeze(structural_seed_path(4),'four-slot.iob','solver_native_binary')
    builder=freeze(native_resource_path('build_geometry_iob.lua'),'build_geometry_iob.lua')
    freeze(native_resource_path('iob_core.lua'),'iob_core.lua')
    sampler=freeze(native_resource_path(sampler_name),sampler_name)
    native_path=freeze(resource_path('native_run_path.lua'),'native_run_path.lua')
    control=session.declare_file(runtime/'empty.fly2','required_evidence')
    control.write_text('particles {coordinates=0}\n',encoding='ascii')
    guards.append(file_record(control,'required_evidence'))
    with guard_formal_v1(manifest_record, project_id=PROJECT, artifact_project_root=Path(artifact_project_root),
                         asset_roles=(*ROLES,GEOMETRY_ROLE)) as (manifest,sources):
        contract=json.loads(sources[GEOMETRY_ROLE].read_text(encoding='utf-8-sig'))
        geometry=contract['simion_geometry_build']; detector=contract['simion_detector_marker']
        pitches={'flight_tube':[geometry['flight_tube']['cell_axial_mm']]+[geometry['flight_tube']['cell_radial_mm']]*2,
                 'reflectron':[geometry['reflectron']['cell_axial_mm']]+[geometry['reflectron']['cell_radial_mm']]*2,
                 'accelerator':[geometry['accelerator']['cell_xy_mm']]*2+[geometry['accelerator']['cell_z_mm']],
                 'detector':[detector['cell_xy_mm']]*2+[detector['cell_z_mm']]}
        instances=[]
        items=contract['derived']['simion_instances']
        if len(items)!=4: raise ValueError('OA axis requires four exact workbench instances')
        for index,(asset,role,item) in enumerate(zip(ROLES,ROLES.values(),items,strict=True),1):
            if item['workbench_index'] != index or item['priority_number'] != index or item['name'] != sources[asset].name:
                raise ValueError('OA PA name or workbench priority differs')
            pa=freeze(sources[asset],item['name'],'solver_native_binary')
            verify_record('OA formal PA', dict(manifest['assets'][asset], path=str(pa), retention_role='solver_native_binary'))
            grid={key:item[key] for key in ('nx','ny','nz')};grid.update(zip(('dx_mm','dy_mm','dz_mm'),pitches[role],strict=True))
            placement={key:item[key] for key in ('x_mm','y_mm','z_mm','az_deg')};placement.update(el_deg=0.0,rt_deg=0.0,scale=1.0)
            instances.append(dict(role=role,path=str(pa),instance_index=index,priority_number=index,grid=grid,placement=placement))
        output=session.declare_file(runtime/'recorded-fields.iob','solver_native_binary')
        session.declare_file(output.with_suffix('.fly2'),'required_evidence')
        for i in range(1,5): session.declare_file(runtime/f'iob_seed_placeholder_{i:02d}.pa0','solver_native_binary')
        spec=session.declare_file(runtime/'field-workbench.lua','required_evidence')
        spec.write_text('return '+lua_value(dict(schema_version=1,role='single_reflection_iob_build',instances=instances,
            seed_iob=str(seed),output_iob=str(output),empty_particle_control=str(control),
            bootstrap_paths=[str(runtime/f'iob_seed_placeholder_{i:02d}.pa0') for i in range(1,5)]))+'\n',encoding='utf-8')
        guards.append(file_record(spec,'required_evidence'))
        def operation(name, arguments, records, marker=None, environment=None):
            session.run_process(name,executable=Path(simion_executable),arguments=['--nogui','--noprompt','lua',*map(str,arguments)],
                role='SIMION',stage='saved_asset_export',limits=limits,immutable_input_records=records,environment=environment)
            if marker:
                ordinal=session.expected_operation_ids.index(name)+1
                log=session.log_dir/f'operation_{ordinal:04d}.stdout.log'
                if marker not in log.read_text(encoding='utf-8',errors='replace'):
                    raise ValueError('OA axis workbench completion marker missing')
        operation(operations[0],[builder,spec,'build_geometry',native_path],guards,'SINGLE_REFLECTION_GEOMETRY_IOB=PASS')
        prepared=[*guards,file_record(output,'solver_native_binary'),file_record(output.with_suffix('.fly2'),'required_evidence')]
        operation(operations[1],[builder,spec,'verify_geometry',native_path],prepared,'SINGLE_REFLECTION_GEOMETRY_IOB_REOPEN=PASS')
        try:
            yield dict(contract=contract, output=output, sampler=sampler, operation=operation,
                       prepared=prepared,
                       evidence={'iob':output,'asset_manifest':dict(manifest_record),
                           'geometry':file_record(sources[GEOMETRY_ROLE],'required_evidence'),
                           'instances':instances,'source_fields':{
                               role:file_record(sources[asset],'solver_native_binary')
                               for asset,role in ROLES.items()},
                           'no_historical_iob_or_program':True,'native_solve_count':0})
        finally:
            for record in prepared:verify_record('OA sampling protected input',record)


def _sampling_result(session, workbench, *, csv, report, operations):
    if 'STATUS=PASS' not in report.read_text(encoding='utf-8-sig').splitlines() or not csv.is_file():
        raise ValueError('OA native sampling did not complete')
    return dict(workbench['evidence'], csv=csv, report=report, operation_ids=list(operations),
                observations=[dict(row) for row in getattr(session,'operations',())
                              if row['operation_id'] in operations])


def execute_historical_axis_sampling(session, *, manifest_record, artifact_project_root, simion_executable, limits):
    """Sample recorded fields; caller owns Store and OPERATIONS/DEPENDENCIES."""
    with _historical_sampling_workbench(session, manifest_record=manifest_record,
            artifact_project_root=artifact_project_root, simion_executable=simion_executable,
            limits=limits, operations=OPERATIONS, runtime_name='oa_axis_runtime',
            sampler_name='export_axis_field_profiles.lua') as workbench:
        csv=session.declare_file(session.result_dir/'simion_axis.native.csv','required_evidence')
        report=session.declare_file(session.log_dir/'simion_axis_sampling.log','required_evidence')
        environment=dict(sampling_environment(workbench['contract']),OATOF_FORMAL_IOB_PATH=str(workbench['output']),
                         OATOF_SIMION_FIELD_CSV=str(csv),OATOF_SIMION_FIELD_REPORT=str(report))
        workbench['operation'](OPERATIONS[2],[workbench['sampler']],workbench['prepared'],environment=environment)
        return _sampling_result(session,workbench,csv=csv,report=report,operations=OPERATIONS)


def execute_historical_vector_sampling(session, *, manifest_record, artifact_project_root,
                                       simion_executable, limits, trajectory_csv):
    """Sample exact admitted trajectory points using the current vector exporter.

    Caller owns Store and VECTOR_OPERATIONS/VECTOR_DEPENDENCIES. The exporter
    retains its time <= 2 us and accelerator PA-domain admission rules.
    """
    trajectory_csv=Path(trajectory_csv).resolve(strict=True)
    source=file_record(trajectory_csv,'required_evidence')
    with guarded_file_identity(trajectory_csv,expected_bytes=source['bytes'],expected_sha256=source['sha256']):
        with _historical_sampling_workbench(session,manifest_record=manifest_record,
                artifact_project_root=artifact_project_root,simion_executable=simion_executable,
                limits=limits,operations=VECTOR_OPERATIONS,runtime_name='oa_vector_runtime',
                sampler_name='export_accelerator_vector_field_samples.lua') as workbench:
            csv=session.declare_file(session.result_dir/'simion_vector.native.csv','required_evidence')
            report=session.declare_file(session.log_dir/'simion_vector_sampling.log','required_evidence')
            environment=dict(OATOF_FORMAL_IOB_PATH=str(workbench['output']),
                OATOF_ACCELERATOR_SAMPLE_CSV=str(trajectory_csv),OATOF_SIMION_VECTOR_FIELD_CSV=str(csv),
                OATOF_SIMION_VECTOR_FIELD_REPORT=str(report))
            workbench['operation'](VECTOR_OPERATIONS[2],[workbench['sampler']],
                [*workbench['prepared'],source],environment=environment)
            verify_record('OA vector trajectory source',source)
            return dict(_sampling_result(session,workbench,csv=csv,report=report,operations=VECTOR_OPERATIONS),
                        trajectory_source=source)
