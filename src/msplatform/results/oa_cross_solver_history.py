"""Select only manifest-bound exported OA data; never open archived native models."""
from __future__ import annotations

import json
from pathlib import Path

from msplatform.io.manifest_records import record_path, validate_file_record
from msplatform.results.paired_source_mapping import read_paired_source_mapping

PROJECT = 'single_reflection_oa_tof_mass_analyzer'
MODE = 'recorded_release_cross_solver_diagnostics'
FORMAL_MODE = 'formal_cross_solver_diagnostics'


def _input(source, name):
    """Admit an exact old external data input without weakening HistoricalRun."""
    record = validate_file_record(source.manifest.get('inputs', {}).get(name), 'recorded diagnostic '+name)
    declared = source.config.get('inputs', {}).get(name)
    path = record_path(record, base_dir=source.root)
    if not isinstance(declared, str) or path != record_path({'path':declared}, base_dir=source.root):
        raise ValueError('recorded diagnostic input/configuration identity differs: '+name)
    return dict(record, path=str(path))


def select_exported_history(diagnostic, flight, *, flight_manifest, particle_ids):
    """Return exact raw records; missing TRACE/contract is a closed data failure."""
    formal = diagnostic.manifest.get('mode') == FORMAL_MODE
    original = _input(diagnostic, 'formal_source_manifest' if formal else 'manifest')
    if (Path(original['path']).resolve() != Path(flight_manifest['path']).resolve()
            or any(original[key] != flight_manifest[key] for key in ('bytes','sha256'))):
        raise ValueError('recorded diagnostic is not bound to the supplied original flight')
    trace = flight.output('logs/simion_stdout.log')
    declared_trace = _input(diagnostic, 'formal_simion_trace_log' if formal else 'trace')
    if any(trace[key] != declared_trace[key] for key in ('path','bytes','sha256')):
        raise ValueError('recorded diagnostic sparse TRACE identity differs')
    contract = _input(diagnostic, 'resolved_geometry' if formal else 'resolved')
    if Path(contract['path']).suffix.lower() != '.json':
        raise ValueError('recorded diagnostic resolved input is not JSON data')
    summary_record = diagnostic.output('summary.json')
    summary = json.loads(Path(summary_record['path']).read_text(encoding='utf-8-sig'))
    if (type(summary.get('schema_version')) is not int or summary['schema_version'] != 1
            or summary.get('role') != ('oatof_formal_cross_solver_diagnostics_summary' if formal else 'oatof_recorded_release_cross_solver_diagnostics_summary')
            or summary.get('status') != 'success' or summary.get('solver_rerun') is not False
            or summary.get('formal_modified' if formal else 'recorded_release_modified') is not False
            or summary.get('source_formal_run_id' if formal else 'source_recorded_release_run_id') != flight.config['run_id']
            or (formal and (diagnostic.config.get('parameters', {}).get('solver_rerun') is not False
                            or diagnostic.config.get('parameters', {}).get('particle_ids') != summary.get('particle_ids')))
            or not isinstance(summary.get('particle_ids'), list)
            or any(type(value) is not int for value in summary['particle_ids'])
            or not set(particle_ids) <= set(summary['particle_ids'])):
        raise ValueError('recorded diagnostic exported population or source differs')
    names = ('comsol_axis_field.csv','simion_axis_field.csv','comsol_accelerator_vector_field.csv',
             'simion_accelerator_vector_field.csv','comsol_selected_trajectories.csv')
    records = {name:diagnostic.output('results/'+name) for name in names}
    if formal:
        table = diagnostic.output('results/particle_pairing/source_mapping_particles.csv')
        reference = {'format': 'historical_formal_source_mapping_csv_v1', **table}
        records.update({'resolved_geometry.json': contract, 'simion_stdout.log': trace,
            'particle_pairing/source_mapping_particles.csv': table})
        return records, reference
    metrics = diagnostic.output('results/particle_pairing/comparison_metrics.json')
    pairing = json.loads(Path(metrics['path']).read_text(encoding='utf-8-sig'))
    reference = pairing.get('source_mapping_product')
    if not isinstance(reference, dict):
        raise ValueError('recorded paired observations require their explicit typed product; native replay is unavailable')
    table = diagnostic.output('results/particle_pairing/'+str(reference.get('path')))
    observations = read_paired_source_mapping(Path(metrics['path']).parent, reference, expected_labels=('COMSOL','SIMION'), columns=['particle_id'])
    if not set(particle_ids) <= set(observations['particle_id'].to_pylist()):
        raise ValueError('requested IDs are absent from recorded paired observations')
    records.update({'resolved_geometry.json':contract,'simion_stdout.log':trace,
        'particle_pairing/comparison_metrics.json':metrics,'particle_pairing/'+reference['path']:table})
    return records, reference
