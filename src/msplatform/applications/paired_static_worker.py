"""Execute a frozen paired-static SIMION request under its inherited host lease."""
from __future__ import annotations

import json
from pathlib import Path
import sys

from msplatform.analysis.paired_static_samples import validate_common_points
from msplatform.io.paired_field_samples import (project_paired_points_wire, read_paired_native_wire,
    read_planned_field_points, write_paired_field_samples)
from msplatform.adapters.simion.paired_static_sample_facts import validate_native_facts
from msplatform.adapters.simion.paired_static_projection import render_simion_sample_task
from msplatform.execution.context import ExecutionContext
from msplatform.execution.processes import inherited_host_token, run_observed_process
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record, verify_record

def _run_native(context, *, name, arguments, directory, run_directory, limits, records, marker=None):
    stdout = directory/(name+'.stdout.log')
    receipt = run_observed_process(context, executable=context.tools['simion'], arguments=arguments,
        working_directory=directory, run_directory=run_directory, stdout_path=stdout,
        stderr_path=directory/(name+'.stderr.log'), usage_path=directory/(name+'.usage.json'),
        role='SIMION', stage='pa_refine' if name == 'refine' else 'prepare', run_id=run_directory.name,
        limits=limits, operation_id=name, immutable_input_records=records)
    if receipt['host_release']['inherited'] is not True or receipt['host_release']['token'] != inherited_host_token(context, required=True):
        raise ValueError('paired static child did not inherit the actual host lease')
    if marker is not None and marker not in stdout.read_text(encoding='utf-8-sig'):
        raise ValueError('paired static native marker is absent: '+name)
    write_json_atomic(directory/(name+'.process.json'), receipt)


def _worker(context, request):
    p = request['parameters']
    run = Path(p['run_directory']).resolve(strict=True)
    logs = Path(p['log_directory']).resolve()
    scratch = Path(p['execution_directory']).resolve()
    receipt_path = Path(p['receipt_path']).resolve()
    result = Path(p['samples_path']).resolve()
    facts = Path(p['facts_path']).resolve()
    if (not logs.is_relative_to(run/'logs') or not scratch.is_relative_to(logs)
            or not receipt_path.is_relative_to(run/'results') or not result.is_relative_to(run/'results')
            or result.suffix != '.parquet'
            or not facts.is_relative_to(logs)):
        raise ValueError('paired static worker paths escape owning run')
    Path(p['execution_directory']).mkdir(parents=True, exist_ok=True)
    report = dict(schema_version=1, role='paired_static_simion_worker', status='failed', native_count=0)
    primary = None
    wire = scratch/'native-field-samples.csv'
    points_wire = scratch/'native-field-points.csv'
    for private in (wire, points_wire):
        if private.exists() or private.is_symlink():
            raise FileExistsError(private)
    try:
        inherited_host_token(context, required=True)
        for record in request['inputs']:
            verify_record('paired static input', record)
        plan = p['plan']; root = Path(p['execution_directory']); resources = {name:Path(value) for name,value in p['resources'].items()}
        gem = Path(p['gem_record']['path']); points = Path(p['points_record']['path'])
        pa = root/'paired_static_on.pa'
        if p['disposition'] == 'miss':
            raw = root/'working.pa#'; working = root/'working.pa0'
            _run_native(context, name='gem2pa', arguments=['--nogui','--noprompt','gem2pa',str(gem),str(raw)],
                directory=root, run_directory=run, limits=p['limits'], records=[p['gem_record']])
            if not raw.is_file() or raw.stat().st_size == 0: raise ValueError('paired static raw PA is missing')
            report['native_count'] += 1
            origin = plan['native_geometry_compilation']['grid']['instance_origin_mm']
            origin_arg = ','.join(format(origin[axis],'.17g') for axis in 'xyz')
            voltages = {int(key):value for key,value in plan['static_on_electrode_voltages_v'].items()}
            voltage_arg = ','.join(format(voltages.get(index,0.),'.17g') for index in range(1,max(voltages)+1))
            _run_native(context, name='refine', arguments=['--nogui','--noprompt','lua',str(resources['builder']),
                    str(raw),str(working),'zero_neumann',origin_arg,origin_arg,voltage_arg],
                directory=root, run_directory=run, limits=p['limits'],
                records=[file_record(resources['builder'],'required_evidence'),file_record(raw,'solver_native_binary')],
                marker='DIRICHLET_PATCH_OPERATING_PA=PASS')
            if not working.is_file(): raise ValueError('paired static working PA is missing')
            report['native_count'] += 1
            _run_native(context, name='detach', arguments=['--nogui','--noprompt','lua',str(resources['exporter']),str(working),str(pa)],
                directory=root, run_directory=run, limits=p['limits'],
                records=[file_record(resources['exporter'],'required_evidence'),file_record(working,'solver_native_binary')],
                marker='DETACHED_STANDALONE_PA_EXPORT=PASS')
            if not pa.is_file(): raise ValueError('paired static detached PA is missing')
            report['native_count'] += 1
        elif p['disposition'] == 'hit':
            verify_record('private paired static PA', p['cached_pa'])
        else:
            raise ValueError('paired static cache disposition differs')
        expected = read_planned_field_points(plan, points)
        project_paired_points_wire(points_wire, expected)
        sample_task = root/'sample.lua'
        sample_task.write_text(render_simion_sample_task(plan, pa=pa, points=points_wire,
            output=wire, native_facts=Path(p['facts_path']), exporter=resources['sampler']),
            encoding='utf8', newline='\n')
        _run_native(context, name='sample', arguments=['--nogui','--noprompt','lua',str(sample_task)],
            directory=root, run_directory=run, limits=p['limits'],
            records=[file_record(sample_task,'required_evidence'), file_record(resources['sampler'],'required_evidence'),
                     file_record(pa,'solver_native_binary'), p['points_record'], file_record(points_wire,'required_evidence')], marker='PAIRED_FIELD_EXPORT=PASS')
        report['native_count'] += 1
        actual = read_paired_native_wire(wire, samples=True)
        validate_common_points(expected, actual)
        validate_native_facts(Path(p['facts_path']), plan['sample_points']['count'])
        write_paired_field_samples(result, actual, sampler='simion', coordinate_frame=plan['coordinate_frame'])
        report.update(status='success', pa_path=str(pa))
        return report
    except BaseException as failure:
        primary = failure
        report['exception'] = dict(type=type(failure).__name__, message=str(failure))
        raise
    finally:
        try:
            wire.unlink(missing_ok=True)
            points_wire.unlink(missing_ok=True)
        except OSError as error:
            if primary is None:
                raise
            primary.add_note('paired static private-wire cleanup failed: ' + str(error))
        try: write_json_atomic(receipt_path, report)
        except BaseException as error:
            if primary is None: raise
            primary.add_note('paired static receipt preservation failed: '+str(error))


def main():
    if len(sys.argv)!=2: raise ValueError('paired static worker requires its frozen request')
    path=Path(sys.argv[1]).resolve(strict=True)
    with guarded_file_identity(path) as bound:
        request=json.loads(path.read_text(encoding='utf8'))
        if set(request)!={'schema_version','context','parameters','inputs'} or request['schema_version']!=1:
            raise ValueError('paired static request differs')
        p=request['parameters'];run=Path(p['run_directory']).resolve(strict=True)
        logs=Path(p['log_directory']).resolve();scratch=Path(p['execution_directory']).resolve()
        receipt=Path(p['receipt_path']).resolve(); samples=Path(p['samples_path']).resolve();facts=Path(p['facts_path']).resolve()
        if (not path.is_relative_to(run/'inputs') or not logs.is_relative_to(run/'logs') or not scratch.is_relative_to(logs)
                or not receipt.is_relative_to(run/'results') or not samples.is_relative_to(run/'results')
                or samples.suffix != '.parquet' or not facts.is_relative_to(logs)):
            raise ValueError('paired static request paths escape owning run')
        primary=None
        try: _worker(ExecutionContext(**request['context']),request)
        except BaseException as failure:
            primary=failure
            raise
        finally:
            try:
                result=json.loads(receipt.read_text(encoding='utf8'))
                result['request']=dict(path=str(path),exists=True,bytes=bound.bytes_count,sha256=bound.sha256,retention_role='required_evidence')
                write_json_atomic(receipt,result)
            except BaseException as error:
                if primary is None: raise
                primary.add_note('paired static request binding failed: '+str(error))


if __name__ == "__main__":
    main()
