"""Private SolidWorks writer of one existing RunSession-owned MR CAD request."""
from __future__ import annotations

import argparse
from pathlib import Path

from msplatform.io.strict_json import load_json_object, require_exact_keys
from msplatform.io.manifest_records import record_path, verify_record
from msplatform.execution.native_artifact_controls import require_active_store_worker
from msplatform.execution.process_transport import await_managed_process_start
from msplatform.execution.run_paths import current_run_directories, current_artifact_root


def admit_request(path: Path, owner_pid: int, owner_started: int) -> dict:
    """Authenticate the actual registered Store writer before vendor imports or writes."""
    path=path.resolve(strict=True)
    directories = current_run_directories()
    selected_store = current_artifact_root()
    if directories is None or selected_store is None:
        raise ValueError('CAD worker requires its explicit managed run and Store')
    run = directories[0].resolve(strict=True)
    if path!=run/'inputs/cad_native_request.json':
        raise ValueError('CAD request is outside its exact managed run')
    value=load_json_object(path)
    require_exact_keys(value,{'schema_version','role','run_id','run_directory','store_root','store_run_id',
        'operation_id','facts','code'},'CAD native request')
    if (type(value['schema_version']) is not int or value['schema_version']!=1
            or value['role']!='mr_cad_native_request' or value['run_id']!=run.name
            or Path(value['run_directory']).resolve()!=run or value['operation_id']!='resolved_cad_export'):
        raise ValueError('CAD native request identity differs')
    store=Path(value['store_root']).resolve(strict=True)
    if (store!=selected_store.resolve(strict=True)
            or not run.is_relative_to(store/'assets/native_stage')):
        raise ValueError('CAD run is outside its selected Store')
    config=load_json_object(run/'run_config.json')
    execution=load_json_object(run/'inputs/execution_request.json')
    if (config['run_id']!=run.name or config['project']!='multi_reflection_tof'
            or Path(config['paths']['artifact_root']).resolve()!=store
            or execution['schema_version']!=2 or execution['role']!='managed_stage_request'
            or execution['stage']['run_id']!=run.name or execution['stage']['project']!='multi_reflection_tof'
            or execution['expected_operation_ids']!=['resolved_cad_export']
            or config['mode'] not in {'resolved_engineering_cad_export','original_stripe_machining_feature_inventory'}
            or execution['stage']['mode']!=config['mode']):
        raise ValueError('CAD request differs from the active managed stage')
    record=config['parameters']['cad_native_request']
    if Path(config['inputs']['cad_native_request']).resolve()!=path or record_path(record,base_dir=run)!=path:raise ValueError('CAD request source binding differs')
    verify_record('managed CAD request',record)
    host=require_active_store_worker(store,value['store_run_id'],value['operation_id'],owner_pid,
        owner_started,label='CAD native worker')
    if host['role']!='GATE' or host['stage']!='cad_export':
        raise ValueError('CAD worker differs from its acquired host grant')
    for row in value['code']:
        require_exact_keys(row,{'name','source','snapshot'},'CAD implementation source')
        verify_record('selected CAD implementation',row['source'])
        verify_record('frozen CAD implementation',row['snapshot'])
        if any(row['source'][key]!=row['snapshot'][key] for key in ('bytes','sha256')):
            raise ValueError('CAD frozen implementation source differs')
    worker=[row for row in value['code'] if row['name']=='worker']
    if len(worker)!=1 or Path(__file__).resolve()!=record_path(worker[0]['source']):
        raise ValueError('Selected CAD worker implementation differs')
    require_exact_keys(value['facts'],{'geometry','authority','parts','groups','machining_inventory','options'},'CAD native facts')
    return value


def main(argv=None) -> int:
    await_managed_process_start()
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--request',type=Path,required=True)
    parser.add_argument('--owner-pid',type=int,required=True)
    parser.add_argument('--owner-started',type=int,required=True)
    args=parser.parse_args(argv)
    value=admit_request(args.request,args.owner_pid,args.owner_started)
    from msplatform.adapters.solidworks import mr_delivery
    from msplatform.execution.recorded_file_removal import write_json_atomic
    run=Path(value['run_directory'])
    implementation=[row for row in value['code'] if row['name']=='delivery']
    if len(implementation)!=1 or Path(mr_delivery.__file__).resolve()!=record_path(implementation[0]['source']):
        raise ValueError('Selected CAD delivery implementation differs')
    try:
        result=mr_delivery.export_delivery(value['facts'],run/'cad')
        if value['facts']['options']['inspect_machining_holes']:
            summary=dict(status='success',part_count=result['component_count'],qualification=result['qualification'],
                geometry_modified=False,machining_hole_inventory='machining_hole_inventory.json')
        else:
            summary=dict(status='success',part_count=result['component_count'],qualification=result['qualification'],
                solidworks_revision=result['solidworks_revision'],cad_validation='cad_validation.json')
        write_json_atomic(run/'summary.json',summary)
        print('MRTOF_CAD_RUN=SUCCESS '+str(run))
        return 0
    except BaseException as error:
        write_json_atomic(run/'summary.json',dict(schema_version=1,role='mrtof_cad_export_summary',
            status='failed',reason=str(error)))
        raise


if __name__=='__main__':raise SystemExit(main())
