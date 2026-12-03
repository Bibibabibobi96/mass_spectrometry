"""Observe the existing portable manifest copier for explicitly selected input records."""
from __future__ import annotations

import base64
from contextlib import ExitStack
import json
from pathlib import Path
import re
from typing import Any, Mapping, Sequence

from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record, record_path, validate_file_record, verify_record


def copy_portable_run_inputs(session, source_specs: Sequence[Mapping[str, Any]], *,
                             package: Path, limits: Mapping[str, Any]) -> dict:
    """Copy only the caller's required roles with the sole existing PowerShell I/O helper.

    Specs carry name, manifest FileRecord, required_inputs, required_outputs and the
    existing optional bundle_metadata_input_role. Scientific role choice stays with
    the caller. The ordinary process observation belongs to the existing session.
    """
    sources, selected_records, bundle_records = [], [], []
    names = set()
    for spec in source_specs:
        name = spec['name']
        if not isinstance(name, str) or not re.fullmatch(r'[a-z][a-z0-9_]*', name) or name in names:
            raise ValueError('Portable input source name is invalid or duplicated')
        names.add(name)
        record = validate_file_record(spec['manifest'], 'portable input source manifest')
        verify_record('portable input source manifest', record)
        manifest = json.loads(record_path(record).read_text(encoding='utf-8-sig'))
        required, outputs = spec['required_inputs'], spec['required_outputs']
        bundle_role = spec.get('bundle_metadata_input_role', '')
        selected_records.extend([record, manifest['run_config'],
            *[manifest['inputs'][role] for role in required]])
        for filename in outputs.values():
            matches = [row for row in manifest['outputs'] if Path(row['path']).name.lower() == filename.lower()]
            if len(matches) != 1:
                raise ValueError('Portable input output role must resolve exactly once: ' + filename)
            selected_records.append(matches[0])
        if bundle_role:
            if bundle_role not in required:
                raise ValueError('Bundle metadata role is not a required input role')
            bundle_records.append(manifest['inputs'][bundle_role])
        sources.append(dict(name=name, manifest=str(record_path(record)),
            destination=str(session.artifact_run_dir / 'inputs' / (name + '_source')),
            required_inputs=required, required_outputs=outputs, bundle_metadata_input_role=bundle_role))
    receipt = session.declare_file(session.input_dir / 'portable_closures.json', 'required_evidence')
    request = session.declare_file(session.input_dir / 'portable_closure_request.json', 'required_evidence')
    write_json_atomic(request, dict(package=str(package), receipt=str(receipt), sources=sources))
    session.add_input('portable_closure_request', file_record(request, 'required_evidence'))
    literal = "'" + str(request).replace("'", "''") + "'"
    script = "$ErrorActionPreference='Stop';Set-StrictMode -Version Latest;$spec=Get-Content -LiteralPath " + literal + " -Raw|ConvertFrom-Json -AsHashtable;" + r'''
. (Join-Path $spec.package 'execution/resources/run_artifact_support.ps1')
. (Join-Path $spec.package 'execution/resources/analysis_run_lifecycle.ps1')
$closures=[ordered]@{}
foreach($source in $spec.sources){
 $closures[$source.name]=Copy-PortableRunManifestClosure -SourceManifest $source.manifest -Destination $source.destination -RequiredInputRoles $source.required_inputs -RequiredOutputRoles $source.required_outputs -BundleMetadataInputRole $source.bundle_metadata_input_role
}
Write-RunJson -Path $spec.receipt -Value $closures -Depth 100
'''
    encoded = base64.b64encode(script.encode('utf-16le')).decode('ascii')
    with ExitStack() as held:
        for record in selected_records:
            held.enter_context(guarded_file_identity(record_path(record),
                expected_bytes=record['bytes'], expected_sha256=record['sha256']))
        for record in bundle_records:
            bundle_path = record_path(record)
            bundle = json.loads(bundle_path.read_text(encoding='utf-8-sig'))
            for artifact in bundle['artifacts']:
                path = (bundle_path.parent / artifact['relative_path']).resolve()
                if not path.is_relative_to(bundle_path.parent) or path == bundle_path.parent:
                    raise ValueError('Bundle artifact path escapes its root')
                held.enter_context(guarded_file_identity(path, expected_bytes=path.stat().st_size,
                    expected_sha256=artifact['sha256']))
        try:
            operation = session.run_process('portable-source-records', executable=session.context.powershell_executable,
                arguments=['-NoProfile', '-NonInteractive', '-EncodedCommand', encoded], role='GATE',
                stage='postprocess', limits=limits)
            if operation['observation']['exit_code']:
                raise RuntimeError('RF portable input closure failed; see recorded process stderr')
        except Exception as failure:
            if session.writers_stopped:
                failure.failure_output_paths = [session.declare_file(path, 'required_evidence')
                    for source in sources for path in Path(source['destination']).rglob('*') if path.is_file()]
            raise
    closures = json.loads(receipt.read_text(encoding='utf-8-sig'))
    for label, closure in closures.items():
        for index, name in enumerate(closure['files'], 1):
            session.add_input(f'{label}_source_{index:03d}', file_record(Path(name), 'required_evidence'))
        session.add_input(label + '_manifest', file_record(Path(closure['manifest']), 'required_evidence'))
    session.add_input('portable_closure_receipt', file_record(receipt, 'required_evidence'))
    return closures
