"""Author current reflectron ring compensation and compare explicitly published runs."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any, Mapping

from msplatform.analysis.reflectron_compensation import compile_compensated_drive
from msplatform.inputs.tracing_author import read_trace_author


def _write_compensated_author(source: Path, loaded: Any, *, instance_id: str,
                              fit: Mapping[str, Any], request_name: str,
                              provenance: Mapping[str, Any] | None = None) -> dict[str, Any]:
    resolved = loaded.to_dict()
    if resolved['schema_version'] != 4 or resolved['particle_tracer'] != 'simion':
        raise ValueError('compensation author requires a current native SIMION request')
    if 'compensation_provenance' in resolved['model_input_sources']:
        raise ValueError('chained compensation authors are not yet supported')
    if resolved['field_source'].get('kind') != 'simion_native' or 'reference' in resolved['field_source']:
        raise ValueError('compensation requires a producer-backed source without an old field reference')
    if (not isinstance(request_name, str) or Path(request_name).name != request_name
            or not request_name.endswith('.json')):
        raise ValueError('request output must be a simple JSON filename')
    original = json.loads(loaded.source_bytes.decode('utf-8-sig'))
    if original.get('schema_version') != 4:
        raise ValueError('compensation requires a captured current JSON author')
    document = copy.deepcopy(original)
    document['drive'] = compile_compensated_drive(original['drive'], instance_id=instance_id, fit=fit)
    target = source.parent / request_name
    provenance_path = target.with_name(target.name + '.fit.json') if provenance is not None else None
    if target.exists() or (provenance_path is not None and provenance_path.exists()):
        raise FileExistsError('compensation author outputs must be new files')
    provenance_bytes = None
    if provenance_path is not None:
        provenance_bytes = (json.dumps(dict(provenance), ensure_ascii=False, allow_nan=False, indent=2)+'\n').encode('utf-8')
        document['model_input_sources']['compensation_provenance'] = {
            'path': provenance_path.name, 'sha256': hashlib.sha256(provenance_bytes).hexdigest()}
    payload = (json.dumps(document, ensure_ascii=False, allow_nan=False, indent=2)+'\n').encode('utf-8')
    created = []
    try:
        if provenance_path is not None:
            with provenance_path.open('xb') as stream:
                created.append(provenance_path)
                stream.write(provenance_bytes)
        with target.open('xb') as stream:
            created.append(target)
            stream.write(payload)
        verified = read_trace_author(target).to_dict()
        if verified['drive'] != document['drive']:
            raise ValueError('new author did not resolve to its exact compensated drive')
    except BaseException:
        for path in reversed(created):
            path.unlink()
        raise
    result = {'request_path': str(target), 'request_sha256': hashlib.sha256(payload).hexdigest(),
              'input_id': verified['input_id']}
    if provenance_path is not None:
        result.update(fit_provenance_path=str(provenance_path),
                      fit_provenance_sha256=hashlib.sha256(provenance_bytes).hexdigest())
    return result


def write_compensated_author(author_path: str | Path, *, instance_id: str,
                             fit: Mapping[str, Any], request_name: str,
                             provenance: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Persist a copied current JSON author beside its original relative resources."""
    source = Path(author_path).resolve(strict=True)
    return _write_compensated_author(source, read_trace_author(source), instance_id=instance_id,
        fit=fit, request_name=request_name, provenance=provenance)


def prepare_compensated_author(author_path: str | Path, samples: Any, *, instance_id: str,
                               request_name: str, context: Any, artifact_store: Any) -> dict[str, Any]:
    """Bind an authenticated axis fit to a captured current request and new author."""
    from msplatform.applications.reflectron_response import fit_sampled_axis
    from msplatform.applications.simion_source_admission import guard_simion_native_source
    from msplatform.results.artifacts import OpenedArtifact
    from msplatform.applications.native_tracing import compile_simion_model
    from msplatform.io.file_identity import canonical_json_sha256

    if not isinstance(samples, OpenedArtifact) or samples.kind != 'axis_response_samples':
        raise ValueError('an authenticated axis sample product is required')
    if artifact_store is None:
        raise ValueError('the source ArtifactStore must be explicit')
    source = Path(author_path).resolve(strict=True)
    loaded = read_trace_author(source)
    original = loaded.to_dict()
    if original['schema_version'] != 4:
        raise ValueError('compensation requires a current native request')
    model = compile_simion_model(original)
    expected_id = model.document['model_identity_sha256']
    with guard_simion_native_source(samples.reference, expected_kind='axis_response_samples',
            expected_artifact_root=context.workspace / 'artifacts', artifact_store=artifact_store) as protected:
        binding = protected.metadata['binding']
        if binding['model_identity_sha256'] != expected_id:
            raise ValueError('axis response model differs from the original author')
        fit = fit_sampled_axis(protected)
        drive = compile_compensated_drive(original['drive'], instance_id=instance_id, fit=fit)
        provenance = dict(schema_version=2, role='reflectron_compensation_provenance',
            original_input_id=original['input_id'], original_request=original,
            original_model_identity_sha256=expected_id, axis_samples_reference=protected.reference,
            original_field_reference=binding['field_reference'], fit=fit, instance_id=instance_id,
            resulting_drive_sha256=canonical_json_sha256(drive))
        created = _write_compensated_author(source, loaded, instance_id=instance_id, fit=fit,
            request_name=request_name, provenance=provenance)
    return {**created, 'fit': fit}


def compare_compensated_runs(*, artifact_root: str | Path, baseline_run_id: str, compensated_run_id: str,
                             species_id: str, detector_surface_id: str, nominal_mass_da: float) -> dict[str, Any]:
    """Reread two published SI cohorts and compare their detector peak metrics."""
    import math
    import numpy as np
    from msplatform.analysis.peak_metrics import compute_peak_metrics
    from msplatform.results.particle_data import read_particle_data
    from msplatform.storage import ArtifactStore

    if not all(isinstance(v, str) and v for v in
               (baseline_run_id, compensated_run_id, species_id, detector_surface_id)):
        raise ValueError('explicit run, species and detector identities are required')
    if (type(nominal_mass_da) not in (int, float) or not math.isfinite(nominal_mass_da)
            or nominal_mass_da <= 0):
        raise ValueError('nominal mass must be explicit, finite and positive')
    store = ArtifactStore(artifact_root)
    for run_id in (baseline_run_id, compensated_run_id):
        if store.run_status(run_id)['publication_status'] != 'ready':
            raise ValueError('both comparison runs must be published')
    baseline_path = store.inspect_run(baseline_run_id)
    compensated_path = store.inspect_run(compensated_run_id)
    if (baseline_path / 'collection.json').exists():
        raise ValueError('baseline must be one explicit real-field run')
    from msplatform.applications.tracing import inspect_results
    inspection = inspect_results(compensated_run_id, artifact_root=artifact_root)
    cases = inspection['summary']['cases']
    if [(case['id'], case['selector']) for case in cases] != [
            ('compensated', 'real'), ('ideal_reflectron', 'ideal:reflectron.full')]:
        raise ValueError('compensated run must contain the real and full ideal reflectron cases')
    data = [read_particle_data(baseline_path), read_particle_data(compensated_path / 'cases/0000'),
            read_particle_data(compensated_path / 'cases/0001')]
    for item in data:
        coverage = item['data_integrity'].get('detector_observation', {})
        if (item['execution_status'] != 'succeeded' or item['data_integrity']['status'] != 'complete'
                or coverage.get('status') != 'complete'):
            raise ValueError('complete native detector observation is required for comparison')
        if data[0]['metadata'] != item['metadata'] or data[0]['initial_states'] != item['initial_states']:
            raise ValueError('comparison requires the identical frozen mother population, frame and clock')
    initial = {row['particle_id']: row for row in data[0]['initial_states'] if row['species_id'] == species_id}
    if not initial:
        raise ValueError('selected species is absent from the mother population')
    metrics = []
    for item in data:
        first = {}
        for event in item['events']:
            pid = event['particle_id']
            if (pid in initial and event['event_kind'] == 'detector'
                    and event['surface_id'] == detector_surface_id and pid not in first):
                first[pid] = event['time_s']
        ids = sorted(first)
        times = np.asarray([(first[pid] - initial[pid]['time_s']) * 1e6 for pid in ids])
        weights = np.asarray([initial[pid]['weight'] for pid in ids])
        try:
            peak, _ = compute_peak_metrics(times, nominal_mass_da, weights=weights)
            resolution = peak.get('mass_resolution')
            if (type(resolution) not in (int, float) or not math.isfinite(resolution) or resolution <= 0):
                raise ValueError('peak mass resolution is not finite and positive')
            metrics.append({'status': 'available', 'reason': None, 'detected_particles': len(ids), 'metrics': peak})
        except ValueError as exc:
            metrics.append({'status': 'unavailable', 'reason': str(exc), 'detected_particles': len(ids), 'metrics': None})
    gain_available = all(metrics[index]['status'] == 'available' for index in (0, 1))
    gap_available = all(metrics[index]['status'] == 'available' for index in (1, 2))
    return {'schema_version': 1, 'role': 'reflectron_compensation_comparison',
            'baseline_run_id': baseline_run_id, 'compensated_run_id': compensated_run_id,
            'species_id': species_id, 'detector_surface_id': detector_surface_id,
            'baseline': metrics[0], 'compensated': metrics[1], 'ideal_reflectron': metrics[2],
            'ideal_selector': 'ideal:reflectron.full',
            'resolution_gain_ratio': (metrics[1]['metrics']['mass_resolution'] / metrics[0]['metrics']['mass_resolution'])
                                     if gain_available else None,
            'remaining_gap_ratio_to_ideal_reflectron': ((metrics[2]['metrics']['mass_resolution'] -
                metrics[1]['metrics']['mass_resolution']) / metrics[2]['metrics']['mass_resolution']) if gap_available else None}
