"""Read stopped OA Candidate COMSOL evidence without changing its failed status."""
from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import ExitStack, contextmanager
import json
from pathlib import Path
from typing import Any

from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import record_path, validate_file_record
from msplatform.results.historical_run import HistoricalRun


class _OaFailedHistoricalRun(HistoricalRun):
    def output(self, relative: str):
        if Path(relative).suffix.lower() == '.mph':
            if self.manifest.get('mode') != 'design_candidate':
                raise ValueError('OA cold child cannot claim an original model')
            context_record = super().output(relative + '.postprocess.json')
            context = json.loads(Path(context_record['path']).read_text(encoding='utf-8-sig'))
            if (context.get('schema_version') != 1 or context.get('role') != 'oatof_saved_particle_solution'):
                raise ValueError('OA saved model context identity differs')
            save_state = context.get('model_save_state')
            if save_state is None:
                report = super().output('logs/comsol_build.txt')
                if ('STATUS=PASS' not in Path(report['path']).read_text(encoding='utf-8-sig').splitlines()
                        or any(item['observation']['returncode'] != 0 for item in self.native_operations)):
                    raise ValueError('OA saved model lacks successful final-save evidence')
            elif save_state not in {'raw_complete', 'gui_update_complete'}:
                raise ValueError('OA saved model final-save state is unknown')
            record = super().output(relative)
            if context.get('saved_model_bytes') != record['bytes']:
                raise ValueError('OA saved model byte count differs from context')
            return record
        return super().output(relative)


@contextmanager
def guard_oa_failed_historical_run(manifest_record: Mapping[str, Any], *,
        writer_validator: Callable[..., None]) -> Iterator[_OaFailedHistoricalRun]:
    """Protect a stopped historical OA Candidate or its COMSOL cold child.

    This is a read-only evidence guard, not a successful owner or scientific
    qualification. Callers hold each actually consumed input/output until done.
    The execution layer supplies its sole stopped-writer validator explicitly.
    """
    from msplatform.io.manifest_records import require_completed_terminal_publication
    record = validate_file_record(manifest_record, 'OA historical manifest')
    path = record_path(record)
    if not path.is_absolute() or path.name != 'run_manifest.json':
        raise ValueError('OA historical manifest identity differs')
    root = path.parent.resolve(strict=True)
    with ExitStack() as stack:
        stack.enter_context(guarded_file_identity(path, expected_bytes=record['bytes'], expected_sha256=record['sha256']))
        require_completed_terminal_publication(path)
        manifest = json.loads(path.read_text(encoding='utf-8-sig'))
        project = 'single_reflection_oa_tof_mass_analyzer'
        mode = manifest.get('mode')
        if (manifest.get('role') != 'simulation_run_manifest' or manifest.get('status') != 'failed'
                or manifest.get('project') != project or mode not in {'design_candidate', 'candidate_comsol_postprocess'}
                or manifest.get('run_id') != root.name):
            raise ValueError('OA historical failed owner identity differs')
        config_record = validate_file_record(manifest.get('run_config'), 'OA historical run config')
        if record_path(config_record, base_dir=root) != root/'run_config.json':
            raise ValueError('OA historical config path differs')
        stack.enter_context(guarded_file_identity(root/'run_config.json', expected_bytes=config_record['bytes'],
                                                   expected_sha256=config_record['sha256']))
        config = json.loads((root/'run_config.json').read_text(encoding='utf-8-sig'))
        if config.get('run_id') != root.name or config.get('project') != project or config.get('mode') != mode:
            raise ValueError('OA historical run config identity differs')
        source = _OaFailedHistoricalRun(root, manifest, config, stack)
        request_record = source.input('execution_request')
        request = json.loads(Path(request_record['path']).read_text(encoding='utf-8-sig'))
        package = request.get('package', {})
        if (request.get('schema_version') != 1 or request.get('role') != 'run_artifact_workflow_request'
                or package.get('run_id') != root.name or package.get('project') != project or package.get('mode') != mode):
            raise ValueError('OA historical execution request identity differs')
        completion_record = source.output('results/execution_completion.json')
        completion = json.loads(Path(completion_record['path']).read_text(encoding='utf-8-sig'))
        def same(left, right):
            return all(left.get(key) == right.get(key) for key in ('path', 'bytes', 'sha256', 'exists'))
        if (completion.get('schema_version') != 1 or completion.get('role') != 'run_artifact_workflow_completion'
                or completion.get('run_id') != root.name or completion.get('project') != project
                or completion.get('status') != 'failed' or not same(completion.get('execution_request', {}), request_record)
                or not same(completion.get('run_config', {}), config_record)):
            raise ValueError('OA historical public completion differs')
        writer = completion['writer_completion']
        writer_validator(writers_stopped=True, expected_operation_ids=tuple(x['operation_id'] for x in writer['operations']),
            operations=writer['operations'], resource_releases=writer['resource_releases'],
            powershell_owner=True, require_process_identity=False)
        receipt_name = 'comsol_build_completion.json' if mode == 'design_candidate' else 'cold_postprocess_completion.json'
        native_record = source.output('logs/'+receipt_name)
        native = json.loads(Path(native_record['path']).read_text(encoding='utf-8-sig'))
        if (native.get('schema_version') != 1 or native.get('role') != 'comsol_launcher_completion'
                or native.get('run_id') != root.name or not isinstance(native.get('operations'), list)
                or not native['operations']):
            raise ValueError('OA historical native completion differs')
        release_id = Path(receipt_name).stem
        operations = [{'operation_id': release_id+'.'+item['operation_id'],
            'observation': item['observation'], 'resource_release_id': release_id} for item in native['operations']]
        releases = [{'release_id': release_id, 'completion_receipt': native}]
        writer_validator(writers_stopped=True, expected_operation_ids=tuple(x['operation_id'] for x in operations),
            operations=operations, resource_releases=releases, powershell_owner=True, require_process_identity=True)
        for item in operations:
            matching = [entry for entry in writer['operations'] if entry['operation_id'] == item['operation_id']]
            if (len(matching) != 1 or matching[0]['resource_release_id'] != release_id
                    or any(matching[0]['observation'].get(key) != item['observation'].get(key)
                           for key in ('exit_confirmed','returncode'))
                    or any(key in matching[0]['observation'] and matching[0]['observation'][key] != item['observation'].get(key)
                           for key in ('process_id','process_started_at_utc_ticks'))):
                raise ValueError('OA historical native operation is not bound by public completion')
        if releases[0] not in writer['resource_releases']:
            raise ValueError('OA historical native host release is not bound by public completion')
        source.native_operations = operations
        yield source


def read_sealed_two_zone_context_identity(context):
    """Read recorded identity only while its sealed model/context source guard is held.

    Version 1 preserves the original label verbatim. It cannot authorize a fresh
    solve or GUI write; those paths require the current version 2 identity.
    """
    if not isinstance(context, dict) or type(context.get('schema_version')) is not int:
        raise ValueError('sealed two-zone context identity differs')
    if context['schema_version'] == 1:
        if context.get('role') != 'oatof_saved_particle_solution' or 'native_mode' in context:
            raise ValueError('sealed original two-zone context identity differs')
    elif context['schema_version'] == 2:
        if (context.get('role') != 'oa_tof_two_zone_saved_particle_solution'
                or context.get('native_mode') != 'oa_two_zone_comsol'
                or context.get('label') != 'OaTwoZoneN100'):
            raise ValueError('sealed current two-zone context identity differs')
    else:
        raise ValueError('unsupported sealed two-zone context version')
    return {'schema_version': context['schema_version'], 'role': context['role']}
