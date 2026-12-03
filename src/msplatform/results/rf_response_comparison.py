"""Decode mass responses and authenticate their explicit published light evidence."""
from __future__ import annotations
from collections.abc import Iterable
import json
import math
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.io.manifest_records import (
    file_record, guarded_input_records, record_path, require_completed_terminal_publication,
    validate_source_run_identity, verify_record,
)
from msplatform.io.strict_json import load_json_object
from msplatform.results.rf_mass_filter_response import (
    FILENAMES as SOLVER_RESPONSE_FILENAMES, read_recorded_response_csv, read_response_reference,
)


SOURCE_ROLES = {
    'COMSOL': dict(config='rf_quadrupole_comsol_mass_filter_run_config',
        metrics='rf_quadrupole_comsol_mass_filter_functional_metrics',
        inputs=('baseline', 'mode', 'resolved_design', 'interface_contract', 'comsol_solver_numerics',
                'source_ion11', 'particle_cases', 'scan_execution'),
        outputs=dict(response='mass-response__comsol.csv', metrics='mass-filter__comsol-functional-metrics.json', summary='summary.json')),
    'SIMION': dict(config='rf_quadrupole_simion_mass_filter_run_config',
        metrics='rf_quadrupole_simion_mass_filter_functional_metrics',
        inputs=('baseline', 'resolved_design', 'interface_contract', 'mode', 'numerical_contract',
                'source_ion11', 'mass_scan_ion11', 'mass_scan_metadata'),
        outputs=dict(response='mass-response__simion.csv', metrics='mass-filter__simion-functional-metrics.json', summary='summary.json')),
    'L1': dict(config='rf_quadrupole_mass_filter_l1_run_config', metrics='quadrupole_mass_filter_l1_metrics',
        inputs=('baseline', 'resolved_design', 'mode', 'source', 'runner', 'l0_reference'),
        outputs=dict(response='mass-response__finite-length.csv', metrics='mass-filter__functional-metrics.json', summary='summary.json')),
}
RESPONSE_FILENAME = 'mass-response-samples.parquet'
RESPONSE_REPORT_FILENAME = 'mass-response__comparison-metrics.json'
RESPONSE_KIND = 'rf_mass_response_samples'
_RESPONSE_FIELDS = pa.schema([
    pa.field('solver', pa.string(), nullable=False),
    pa.field('mass_Th', pa.float64(), nullable=False),
    pa.field('particles', pa.int64(), nullable=False),
    pa.field('transmitted', pa.int64(), nullable=False),
    pa.field('transmission_fraction', pa.float64(), nullable=False),
])
_RESPONSE_METADATA = {b'msplatform': json.dumps(dict(schema_version=1, kind=RESPONSE_KIND,
    units=dict(mass_Th='Th', particles='1', transmitted='1', transmission_fraction='1'),
    grid='independent_by_solver'), sort_keys=True).encode()}


def read_published_source(path: Path, solver: str) -> dict:
    """Authenticate selected light source records without reopening native models."""
    path = Path(path).resolve(strict=True)
    require_completed_terminal_publication(path)
    manifest = json.loads(path.read_text(encoding='utf-8-sig'))
    if (path.name != 'run_manifest.json' or manifest.get('role') != 'simulation_run_manifest'
            or manifest.get('project') != 'rf_multipole_ion_optics' or manifest.get('status') != 'success'
            or manifest.get('mode') != 'mass_filter_reference'):
        raise ValueError('Mass-response source manifest identity or status differs')
    verify_record('mass-response source config', manifest['run_config'])
    config = json.loads(record_path(manifest['run_config']).read_text(encoding='utf-8-sig'))
    roles = SOURCE_ROLES[solver]
    if any(config.get(name) != manifest.get(name) for name in ('run_id', 'project', 'mode')):
        raise ValueError('Mass-response source run identities differ')
    input_names = roles['inputs']
    output_names = dict(roles['outputs'])
    managed_l1_version = None
    if solver == 'L1' and 'role' not in config:
        parameters = config.get('parameters', {})
        frozen = config.get('frozen_python_analysis', {})
        managed_l1_version = parameters.get('frozen_request_schema_version', frozen.get('request_schema_version'))
        if (type(config.get('schema_version')) is not int or config['schema_version'] != 2
                or parameters.get('model_level') != 'L1' or parameters.get('lifecycle_stage') != 'complete'
                or type(managed_l1_version) is not int or managed_l1_version not in (2, 3)
                or frozen.get('request_schema_version') != managed_l1_version):
            raise ValueError('Managed L1 source does not identify a complete frozen response stage')
        input_names = ('baseline', 'mode', 'resolved_design', 'source', 'analysis_package', 'analysis_request')
        output_names['analysis_receipt'] = 'analysis_execution.json'
    elif config.get('role') != roles['config']:
        raise ValueError('Mass-response source run identities differ')
    records = [manifest['run_config']]
    inputs, outputs = {}, {}
    for role in input_names:
        record = manifest['inputs'][role]
        verify_record('mass-response source input ' + role, record)
        target = record_path(record)
        if Path(config['inputs'][role]).resolve() != target:
            raise ValueError('Mass-response source config input binding differs: ' + role)
        inputs[role] = target
        records.append(record)
    metrics_record = _source_output(manifest, 'metrics', output_names['metrics'])
    metrics = load_metrics(record_path(metrics_record), roles['metrics'])
    version = metrics.get('schema_version')
    if type(version) is not int or version not in (1, 2):
        raise ValueError('RF source metrics schema is unsupported')
    if solver == 'L1' and version != (2 if managed_l1_version == 3 else 1):
        raise ValueError('L1 response product does not match the recorded execution format')
    legacy_filename = output_names['response']
    current_filename = SOLVER_RESPONSE_FILENAMES.get(solver)
    if version == 2:
        if current_filename is None:
            raise ValueError('RF source response schema is unsupported for this solver')
        output_names['response'] = current_filename
        obsolete = legacy_filename
    else:
        if 'response_samples' in metrics:
            raise ValueError('Historical RF metrics carry an unexpected current product reference')
        obsolete = current_filename
    if obsolete and any(Path(row['path']).name.lower() == obsolete.lower() for row in manifest['outputs']):
        raise ValueError('RF source advertises both response representations')
    for role, filename in output_names.items():
        record = metrics_record if role == 'metrics' else _source_output(manifest, role, filename)
        outputs[role] = record_path(record)
        records.append(record)
    if version == 2:
        reference = metrics.get('response_samples')
        analysis = metrics.get('sampled_response_analysis')
        if (not isinstance(reference, dict) or not isinstance(reference.get('file'), dict)
                or reference['file'].get('path') != current_filename
                or outputs['response'].parent != outputs['metrics'].parent
                or not isinstance(analysis, dict) or type(analysis.get('sample_count')) is not int
                or analysis['sample_count'] != reference.get('row_count')
                or {'mass_samples_Th', 'transmission_fraction_samples'} & analysis.keys()):
            raise ValueError('RF source metrics do not bind the selected table')
        response = {row['mass_Th']: row for row in read_response_reference(outputs['response'].parent, reference, solver=solver)}
    else:
        response = read_recorded_response_csv(outputs['response'])
    if solver == 'L1':
        summary = json.loads(outputs['summary'].read_text(encoding='utf-8-sig'))
        if summary.get('role') != 'quadrupole_mass_filter_l1_run_summary' or summary.get('status') != 'success':
            raise ValueError('L1 source summary identity or status differs')
        if managed_l1_version is not None:
            if summary.get('functional_gate') != metrics['status']:
                raise ValueError('L1 scalar metrics disagree with the completed source summary')
            _validate_l1_worker_receipt(manifest, inputs, outputs, managed_l1_version, records)
    if 'portable_closure' in manifest:
        record = manifest['portable_closure']['source_run_identity']
        verify_record('portable source-run identity', record)
        validate_source_run_identity(record_path(record), manifest, config)
        records.append(record)
    return dict(manifest=manifest, config=config, inputs=inputs, outputs=outputs, input_names=input_names,
                output_names=output_names, records=records, response=response, metrics=metrics)


def _source_output(manifest: dict, role: str, filename: str) -> dict:
    matches = [row for row in manifest['outputs'] if Path(row['path']).name.lower() == filename.lower()]
    if len(matches) != 1:
        raise ValueError('Mass-response source output is not unique: ' + role)
    verify_record('mass-response source output ' + role, matches[0])
    return matches[0]


def _validate_l1_worker_receipt(manifest: dict, inputs: dict, outputs: dict, version: int, records: list) -> None:
    request = load_json_object(inputs['analysis_request'])
    package = load_json_object(inputs['analysis_package'])
    receipt = load_json_object(outputs['analysis_receipt'])
    if (request.get('schema_version') != version or request.get('role') != 'rf_mass_filter_l1_frozen_request'
            or request.get('module') not in ('msplatform.execution._rf_mass_filter_l1_worker',
                                         'msplatform.applications._rf_mass_filter_l1_worker')
            or package.get('schema_version') != version or package.get('role') != 'rf_mass_filter_l1_frozen_package'
            or receipt.get('schema_version') != version or receipt.get('role') != 'rf_mass_filter_l1_execution_receipt'
            or receipt.get('stage') != 'analysis' or receipt.get('status') != 'success'
            or str(receipt.get('package_sha256')).upper() != manifest['inputs']['analysis_package']['sha256'].upper()
            or str(receipt.get('request_sha256')).upper() != manifest['inputs']['analysis_request']['sha256'].upper()):
        raise ValueError('L1 source analysis receipt does not bind the recorded worker, request and package')
    if 'portable_closure' not in manifest:
        checkpoint = manifest['inputs'].get('response_for_analysis')
        if (not isinstance(checkpoint, dict) or record_path(checkpoint) != outputs['response']
                or checkpoint.get('sha256') != file_record(outputs['response'])['sha256']):
            raise ValueError('L1 analysis did not consume the exact published response checkpoint')
        records.append(checkpoint)


def read_comparison_sources(comsol_manifest: Path, simion_manifest: Path, l1_manifest: Path) -> dict:
    """Bind the original shared design, mode and exact paired ION11 population."""
    sources = {solver: read_published_source(path, solver) for solver, path in
        zip(('COMSOL', 'SIMION', 'L1'), (comsol_manifest, simion_manifest, l1_manifest))}
    for role, solvers in (('baseline', sources), ('mode', sources), ('resolved_design', sources),
                          ('source_ion11', ('COMSOL', 'SIMION'))):
        from msplatform.io.file_identity import file_sha256
        if len({file_sha256(sources[name]['inputs'][role]) for name in solvers}) != 1:
            raise ValueError('Mass-response source ' + role + ' identities differ')
    counts = {}
    for solver in ('COMSOL', 'SIMION'):
        counts[solver] = sum(bool(line.strip()) for line in sources[solver]['inputs']['source_ion11'].read_text(encoding='utf-8-sig').splitlines())
    if counts['COMSOL'] <= 0 or counts['COMSOL'] != counts['SIMION']:
        raise ValueError('COMSOL and SIMION portable source ION11 row counts differ')
    return dict(sources=sources, responses={name: value['response'] for name, value in sources.items()},
        baseline=json.loads(sources['COMSOL']['inputs']['baseline'].read_text(encoding='utf-8-sig')),
        mode=json.loads(sources['COMSOL']['inputs']['mode'].read_text(encoding='utf-8-sig')),
        source_metrics={name: value['metrics'] for name, value in sources.items()},
        comsol_source_particles=counts['COMSOL'], simion_source_particles=counts['SIMION'])

def load_metrics(path: Path, expected_role: str) -> dict[str, Any]:
    """Load one solver-specific metrics record."""
    metrics = json.loads(path.read_text(encoding="utf-8-sig"))
    if metrics.get("role") != expected_role or metrics.get("status") not in {
        "PASS",
        "FAIL",
    }:
        raise ValueError(f"source metrics identity or status differs: {path}")
    return metrics


def _validate_response_samples(rows: Iterable[dict[str, Any]]) -> None:
    expected_order = {solver: index for index, solver in enumerate(SOURCE_ROLES)}
    seen = set()
    previous = (-1, 0.0)
    for row in rows:
        solver = row['solver']
        if solver not in expected_order:
            raise ValueError('RF response samples have an unknown solver')
        mass, particles, transmitted, fraction = (row[name] for name in _RESPONSE_FIELDS.names[1:])
        key = (expected_order[solver], mass)
        if (key <= previous or not math.isfinite(mass) or mass <= 0 or particles <= 0
                or not 0 <= transmitted <= particles or not 0 <= fraction <= 1
                or not math.isclose(fraction, transmitted / particles, rel_tol=0.0, abs_tol=1e-12)):
            raise ValueError('RF response sample values or solver grid order differ')
        seen.add(solver)
        previous = key
    if seen != set(SOURCE_ROLES):
        raise ValueError('RF response samples must include all three solver grids')


def write_response_samples(path: Path, responses: dict[str, dict[float, dict[str, Any]]]) -> dict:
    """Publish the three complete and independently sampled response grids once."""
    if path.name != RESPONSE_FILENAME or set(responses) != set(SOURCE_ROLES):
        raise ValueError('RF response sample path or solver identities differ')
    rows = [dict(solver=solver, mass_Th=mass, particles=int(sample['particles']),
                transmitted=int(sample['transmitted']), transmission_fraction=float(sample['transmission_fraction']))
            for solver in SOURCE_ROLES for mass, sample in responses[solver].items()]
    _validate_response_samples(rows)
    schema = _RESPONSE_FIELDS.with_metadata(_RESPONSE_METADATA)
    pq.write_table(pa.Table.from_pylist(rows, schema=schema), path)
    return dict(file_record(path, recorded_path=Path(RESPONSE_FILENAME)), kind=RESPONSE_KIND,
                schema_version=1, status='complete', rows=len(rows))


def read_response_samples(directory: Path, reference: dict[str, Any]) -> pa.Table:
    """Read and validate the sole authoritative current response sample product."""
    if (reference.get('path') != RESPONSE_FILENAME or reference.get('kind') != RESPONSE_KIND
            or type(reference.get('schema_version')) is not int or reference['schema_version'] != 1
            or reference.get('status') != 'complete' or type(reference.get('rows')) is not int):
        raise ValueError('Invalid RF response samples reference')
    path = directory / RESPONSE_FILENAME
    record = dict(reference, path=str(path))
    with guarded_input_records((record,)):
        table = pq.read_table(path)
        if (not table.schema.equals(_RESPONSE_FIELDS.with_metadata(_RESPONSE_METADATA), check_metadata=True)
                or table.num_rows != reference['rows'] or any(column.null_count for column in table.columns)):
            raise ValueError('RF response sample table schema, units or rows differ')
        _validate_response_samples(row for batch in table.to_batches(max_chunksize=4096) for row in batch.to_pylist())
    return table


def read_report_response_samples(path: Path) -> pa.Table:
    report = load_json_object(path)
    product = report.get("response_product")
    if (path.name != RESPONSE_REPORT_FILENAME or path.parent.name != "results"
            or report.get("role") != "rf_quadrupole_mass_filter_response_comparison"
            or type(report.get("schema_version")) is not int or report["schema_version"] != 2
            or not isinstance(product, dict)):
        raise ValueError("Expected published RF response comparison metrics with its response product")
    return read_response_samples(path.parent, product)
