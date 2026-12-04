"""Frozen native OA controller worker and exact response-bank codec; no Store lifecycle."""
from __future__ import annotations

import json
from pathlib import Path
import sys

from msplatform.adapters.simion.oa_focus_identity import expected_files,identity
from msplatform.execution.context import ExecutionContext
from msplatform.execution.processes import inherited_host_token,run_observed_process
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.io.file_identity import canonical_json_sha256,file_sha256,guarded_file_identity
from msplatform.io.manifest_records import file_record,verify_record

_FOCUS_MANIFEST='focus_manifest.json'


def _legacy_cache_key(directory: Path) -> str:
    science = json.loads((directory/'focus_identity.json').read_text(encoding='utf8'))['identity']
    return canonical_json_sha256(science)

def _write_focus_manifest(directory: Path, key: str, plan: dict) -> dict:
    """Bind the legacy response-bank view to the Store's immutable asset."""
    records = [dict(name=name, bytes=(directory/name).stat().st_size,
                    sha256=file_sha256(directory/name)) for name in expected_files(plan)]
    value = _focus_manifest_identity(directory, plan, records)
    write_json_atomic(directory/_FOCUS_MANIFEST, value)
    return value

def _read_focus_manifest(directory: Path, key: str, plan: dict) -> dict:
    """Read the compact response-bank identity after Store claim verification."""
    value = json.loads((directory/_FOCUS_MANIFEST).read_text(encoding='utf8'))
    expected = _focus_manifest_identity(directory, plan, value.get('files'))
    if value != expected:
        raise ValueError('focus Store response-bank identity differs')
    return value

def _focus_manifest_identity(directory: Path, plan: dict, records) -> dict:
    if not isinstance(records, list) or [row.get('name') for row in records if isinstance(row, dict)] != list(expected_files(plan)):
        raise ValueError('focus Store response-bank inventory differs')
    cache_key = _legacy_cache_key(directory)
    identity = json.loads((directory/'focus_identity.json').read_text(encoding='utf8'))['identity']
    return dict(schema_version=1, role='oa_focus_store_response_bank', cache_key=cache_key, identity=identity,
        generation_sha256=canonical_json_sha256(dict(cache_key=cache_key, files=records)), files=records)

def _run_native(context, *, name, arguments, directory, run_directory, limits, records, marker):
    log = directory/(name+'.stdout.log')
    receipt = run_observed_process(context, executable=context.tools['simion'], arguments=arguments,
        working_directory=directory, run_directory=run_directory, stdout_path=log,
        stderr_path=directory/(name+'.stderr.log'), usage_path=directory/(name+'.usage.json'),
        role='SIMION', stage='pa_refine', run_id=run_directory.name, limits=limits,
        operation_id=name, immutable_input_records=records)
    if receipt['host_release']['inherited'] is not True or receipt['host_release']['token'] != inherited_host_token(context, required=True):
        raise ValueError('focus child did not inherit the managed host lease')
    if marker not in log.read_text(encoding='utf-8-sig'):
        raise ValueError('focus native completion marker is absent: '+name)
    write_json_atomic(directory/(name+'.process.json'), receipt)
    return receipt

def _worker(context, request):
    """Execute real builder/exporter/verifier; the parent remains sole owner."""
    p = request['parameters']
    run = Path(p['run_directory']).resolve(strict=True)
    logs = Path(p['log_directory']).resolve()
    receipt_path = Path(p['receipt_path']).resolve()
    scratch = Path(p['execution_directory']).resolve()
    if (not logs.is_relative_to(run/'logs') or not scratch.is_relative_to(logs)
            or not receipt_path.is_relative_to(run/'results')):
        raise ValueError('focus worker paths escape owning run')
    logs.mkdir(parents=True, exist_ok=True)
    report = dict(schema_version=1, role='oa_focus_controller_worker', status='failed', native_count=0)
    primary = None
    try:
        inherited_host_token(context, required=True)
        for record in request['inputs']:
            verify_record('focus controller input', record)
        resources = {name: Path(value) for name, value in p['resources'].items()}
        actual_identity = identity(p['plan'], resources['builder'], context.tools['simion'])
        actual_key = canonical_json_sha256(dict(schema_version=1, science=actual_identity,
            exporter_sha256=file_sha256(resources['exporter']), verifier_sha256=file_sha256(resources['verifier'])))
        if actual_identity != p['identity'] or actual_key != p['cache_key']:
            raise ValueError('focus controller scientific identity differs')
        if p['disposition'] == 'miss':
            root = Path(p['execution_directory'])
            root.mkdir(parents=True, exist_ok=True)
            plan = p['plan']; count = plan['electrode_count']
            gem = root/'focus.gem'; gem.write_text(plan['gem'], encoding='ascii', newline='\n')
            raw = root/'orthogonal_accelerator_focus.pa#'
            builder, exporter, verifier = (Path(p['resources'][key]) for key in ('builder','exporter','verifier'))
            source = [file_record(gem, 'required_evidence'), file_record(builder, 'required_evidence')]
            _run_native(context, name='focus_build', arguments=['--nogui','--noprompt','lua',str(builder),str(gem),str(raw),str(count)],
                directory=root, run_directory=run, limits=p['limits'], records=source, marker='ACCELERATOR_COMPONENT_FOCUS_PA=PASS')
            report['native_count'] += 1
            for index in range(1, count+1):
                native = root/f'orthogonal_accelerator_focus.pa{index}'
                output = root/f'orthogonal_accelerator_focus.response{index}.pa'
                _run_native(context, name=f'focus_export_{index}', arguments=['--nogui','--noprompt','lua',str(exporter),str(native),str(output)],
                    directory=root, run_directory=run, limits=p['limits'],
                    records=[file_record(exporter,'required_evidence'), file_record(native,'solver_native_binary')],
                    marker='STANDALONE_PA_EXPORT=PASS')
                report['native_count'] += 1
            domain = plan['numerical_domain']; grid = [round(float(length)/float(mesh))+1
                for length, mesh in zip(domain['stored_span_mm'], domain['mesh_mm_per_gu'], strict=True)]
            records = [file_record(verifier,'required_evidence'), *[file_record(root/name,'solver_native_binary')
                for name in ['orthogonal_accelerator_focus.pa#', *[f'orthogonal_accelerator_focus.pa{i}' for i in range(count+1)]]]]
            _run_native(context, name='focus_verify', arguments=['--nogui','--noprompt','lua',str(verifier),str(raw),str(count),*map(str,grid)],
                directory=root, run_directory=run, limits=p['limits'], records=records,
                marker='ACCELERATOR_COMPONENT_FOCUS_PA_VERIFY=PASS')
            report['native_count'] += 1
            from msplatform.adapters.simion.standalone_pa_response_set import ResponseExport, write_standalone_pa_response_set
            exports = [ResponseExport(i, f'orthogonal_accelerator_focus.pa{i}',
                                      f'orthogonal_accelerator_focus.response{i}.pa') for i in range(1,count+1)]
            write_standalone_pa_response_set(root, exporter, exports,
                root/'orthogonal_accelerator_focus.standalone_responses.json', source_directory=root)
            if any(not (root/name).is_file() for name in expected_files(plan)):
                raise ValueError('focus controller family is incomplete')
        elif p['disposition'] != 'hit':
            raise ValueError('focus cache disposition differs')
        report['status'] = 'success'
        return report
    except BaseException as failure:
        primary = failure
        report['exception'] = dict(type=type(failure).__name__, message=str(failure))
        raise
    finally:
        try:
            write_json_atomic(receipt_path, report)
        except BaseException as failure:
            if primary is None:
                raise
            primary.add_note('focus receipt preservation failed: '+str(failure))

def main():
    if len(sys.argv) != 2:
        raise ValueError('focus worker requires its frozen request')
    path = Path(sys.argv[1]).resolve(strict=True)
    with guarded_file_identity(path) as bound:
        request = json.loads(path.read_text(encoding='utf8'))
        if set(request) != {'schema_version','context','parameters','inputs'} or request['schema_version'] != 1:
            raise ValueError('focus request differs')
        p = request['parameters']; run = Path(p['run_directory']).resolve(strict=True)
        if not path.is_relative_to(run/'inputs'):
            raise ValueError('focus request escapes owning run')
        receipt = Path(p['receipt_path']).resolve()
        logs = Path(p['log_directory']).resolve()
        scratch = Path(p['execution_directory']).resolve()
        if (not receipt.is_relative_to(run/'results') or not logs.is_relative_to(run/'logs')
                or not scratch.is_relative_to(logs)):
            raise ValueError('focus worker paths escape owning run')
        primary = None
        try:
            _worker(ExecutionContext(**request['context']), request)
        except BaseException as failure:
            primary = failure
            raise
        finally:
            try:
                report = json.loads(receipt.read_text(encoding='utf8'))
                report['request'] = dict(path=str(path), exists=True, bytes=bound.bytes_count,
                    sha256=bound.sha256, retention_role='required_evidence')
                write_json_atomic(receipt, report)
            except BaseException as failure:
                if primary is None: raise
                primary.add_note('focus request binding failed: '+str(failure))


if __name__=='__main__':
    main()
