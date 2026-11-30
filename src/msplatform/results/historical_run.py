"""Read manifest-bound historical runs without owning or modifying their evidence."""
from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import ExitStack, contextmanager
import json
from pathlib import Path
from typing import Any

from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import record_path, validate_file_record


class HistoricalRun:
    """Select and hold exact inputs and outputs from one admitted historical run."""

    def __init__(self, root, manifest, config, stack):
        self.root, self.manifest, self.config, self.stack = root, manifest, config, stack
        self.held = {}

    def _hold(self, record):
        record = validate_file_record(record, "historical run file")
        path = record_path(record, base_dir=self.root)
        if not path.is_relative_to(self.root):
            raise ValueError("historical run file escapes its run root")
        identity = (record["bytes"], str(record["sha256"]).upper())
        if path in self.held:
            if self.held[path] != identity:
                raise ValueError("historical run has conflicting file records")
        else:
            self.stack.enter_context(guarded_file_identity(path, expected_bytes=identity[0], expected_sha256=identity[1]))
            self.held[path] = identity
        return dict(record, path=str(path))

    def input(self, name: str):
        record = self.manifest.get("inputs", {}).get(name)
        declared = self.config.get("inputs", {}).get(name)
        if not isinstance(record, dict) or not isinstance(declared, str):
            raise ValueError("historical input is not declared")
        if record_path(record, base_dir=self.root) != record_path({"path": declared}, base_dir=self.root):
            raise ValueError("historical input does not match run configuration")
        return self._hold(record)

    def output(self, relative: str):
        if not isinstance(relative, str) or not relative:
            raise ValueError("historical output path is required")
        path = (self.root / relative).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError("historical output escapes its run root")
        matches = [item for item in self.manifest.get("outputs", [])
                   if isinstance(item, dict) and record_path(item, base_dir=self.root) == path]
        if len(matches) != 1:
            raise ValueError("historical output is missing or ambiguous")
        return self._hold(matches[0])


@contextmanager
def guard_historical_writer(manifest_record: Mapping[str, Any], *, project: str, mode: str,
                            writer_validator: Callable[..., None]) -> Iterator[HistoricalRun]:
    """Hold one stopped historical run and validate its supplied writer policy.

    Every additional historical producer must be guarded independently; this
    context never infers a stopped writer from age or from a terminal label.
    """
    from msplatform.io.manifest_records import require_completed_terminal_publication
    record = validate_file_record(manifest_record, 'historical measured flight manifest')
    path = record_path(record)
    if not path.is_absolute() or path.name != 'run_manifest.json':
        raise ValueError('historical measured flight manifest identity differs')
    root = path.parent.resolve(strict=True)
    with ExitStack() as stack:
        stack.enter_context(guarded_file_identity(path, expected_bytes=record['bytes'], expected_sha256=record['sha256']))
        require_completed_terminal_publication(path)
        manifest = json.loads(path.read_text(encoding='utf-8-sig'))
        if (manifest.get('role') != 'simulation_run_manifest' or manifest.get('project') != project
                or manifest.get('mode') != mode or manifest.get('run_id') != root.name
                or manifest.get('status') not in {'success', 'failed'}):
            raise ValueError('historical measured flight identity differs')
        config_record = validate_file_record(manifest.get('run_config'), 'historical measured flight config')
        if record_path(config_record, base_dir=root) != root/'run_config.json':
            raise ValueError('historical measured flight config path differs')
        stack.enter_context(guarded_file_identity(root/'run_config.json', expected_bytes=config_record['bytes'],
                                                   expected_sha256=config_record['sha256']))
        config = json.loads((root/'run_config.json').read_text(encoding='utf-8-sig'))
        if (config.get('project') != project or config.get('mode') != mode
                or config.get('run_id') != root.name):
            raise ValueError('historical measured flight config differs')
        source = HistoricalRun(root, manifest, config, stack)
        request_record = source.input('execution_request')
        request = json.loads(Path(request_record['path']).read_text(encoding='utf-8-sig'))
        package = request.get('package', {})
        if (request.get('role') != 'run_artifact_workflow_request' or request.get('schema_version') != 1
                or package.get('project') != project or package.get('mode') != mode
                or package.get('run_id') != root.name):
            raise ValueError('historical measured flight request differs')
        completion_record = source.output('results/execution_completion.json')
        completion = json.loads(Path(completion_record['path']).read_text(encoding='utf-8-sig'))
        def same(left, right):
            return all(left.get(key) == right.get(key) for key in ('path','exists','bytes','sha256'))
        if (completion.get('role') != 'run_artifact_workflow_completion' or completion.get('schema_version') != 1
                or completion.get('run_id') != root.name or completion.get('project') != project
                or completion.get('status') != manifest['status']
                or not same(completion.get('run_config', {}), config_record)
                or not same(completion.get('execution_request', {}), request_record)):
            raise ValueError('historical measured flight completion differs')
        summary_record = source.output('summary.json')
        summary = json.loads(Path(summary_record['path']).read_text(encoding='utf-8-sig'))
        if summary.get('status') != manifest['status'] or summary.get('writers_stopped') is not True:
            raise ValueError('historical measured flight writer stop is not confirmed')
        writer = completion.get('writer_completion', {})
        operations, releases = writer.get('operations'), writer.get('resource_releases')
        if not isinstance(operations, list) or not operations or not isinstance(releases, list):
            raise ValueError('historical measured flight writer evidence is unavailable')
        writer_validator(writers_stopped=True, expected_operation_ids=tuple(x['operation_id'] for x in operations),
            operations=operations, resource_releases=releases, powershell_owner=True, require_process_identity=True)
        yield source
