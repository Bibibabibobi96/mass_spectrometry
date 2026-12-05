"""Observe both archived accelerator fields at the same recorded flight points."""

import csv
from datetime import datetime
from functools import partial
from pathlib import Path
from uuid import uuid4

import pandas as pd

from msplatform.adapters.comsol.oa_axis_sampling import VECTOR_OPERATION, execute_saved_vector_sampling
from msplatform.adapters.comsol.tool_paths import comsol_tool_paths
from msplatform.adapters.simion.tool_paths import available_simion_2020_executable
from msplatform.applications.oa_saved_axis_field import guard_saved_simion_fields, guard_saved_axis_sources
from msplatform.analysis.vector_comparison import compare_vector_field_samples
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.native_source_guard import guard_store_manifests, store_manifest_asset
from msplatform.execution.owner import run_managed_stage, standalone_native_store
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.inputs.oa_saved_axis_field import OaSavedVectorFieldRequest
from msplatform.io.executable_files import missing_executable_files
from msplatform.io.manifest_records import file_record, validate_file_record
from msplatform.results.artifacts import open_artifact
from msplatform.results.oa_saved_trajectory import COLUMNS as COORDINATE_COLUMNS, KIND as TRAJECTORY_KIND, read_saved_trajectory
from msplatform.results.vector_field_comparison import FILENAME, write_vector_field_comparison
from msplatform.visualization.vector_field_samples import plot_vector_field_comparison


ACTION = 'oa_saved_vector_field'
PROJECT = 'single_reflection_oa_tof_mass_analyzer'


def observe_saved_vector_fields(request, *, context, artifact_store):
    from msplatform.adapters.simion.oa_axis_sampling import VECTOR_DEPENDENCIES, VECTOR_OPERATIONS

    if type(request) is not OaSavedVectorFieldRequest:
        raise TypeError('expected OaSavedVectorFieldRequest')
    policy, authority = read_stage_policy(context, ACTION, required_roles=('required_evidence', 'solver_native_binary'))
    records = {key: dict(getattr(request, key)) for key in ('flight_manifest', 'formal_manifest', 'diagnostic_manifest')}
    trajectory = dict(request.trajectory_manifest)
    asset = store_manifest_asset(artifact_store, Path(trajectory['path']))
    if asset is None or artifact_store.asset_status(asset)['state'] != 'ready':
        raise ValueError('selected OA trajectory must belong to a ready stage in this ArtifactStore')
    budget = policy['limits']['transient_run_directory_bytes']
    run_id = datetime.now().strftime('%Y%m%d_%H%M%S') + '__analysis__cross__oa-vector-' + uuid4().hex[:12]
    with (guard_store_manifests(artifact_store, (trajectory,)) as required,
          guard_saved_axis_sources(**records) as (model, geometry),
          guard_saved_simion_fields(records['formal_manifest']) as simion_sources):
        saved = open_artifact({'manifest': trajectory, 'product_id': 'saved_trajectory'}, expected_kind=TRAJECTORY_KIND)
        _require_same_source(saved.metadata, model=model, flight=records['flight_manifest'], formal=records['formal_manifest'])
        coordinates = read_saved_trajectory(saved).to_pandas()
        simion = available_simion_2020_executable(context.tools.get('simion'))
        if simion is None:
            raise ValueError('saved OA vector observations require a configured SIMION executable')
        missing = missing_executable_files(comsol_tool_paths(context.tools))
        if missing:
            raise ValueError('saved OA vector observations require explicit tool: ' + ', '.join(missing))
        dependencies = {**VECTOR_DEPENDENCIES, VECTOR_OPERATION: [VECTOR_OPERATIONS[-1]]}
        with standalone_native_store(artifact_store, task_key=f'{ACTION}:{run_id}', budget=budget, required_assets=required) as scope:
            result = run_managed_stage(
                context, descriptor={'project': PROJECT, 'mode': ACTION, 'software': ['SIMION', 'COMSOL', 'MATLAB']},
                run_id=run_id, payload={'action': ACTION, 'stage_policy': policy}, committed_new_bytes=budget,
                commitment_inputs=[authority], retention=policy['artifact_retention'],
                source_references=[{'manifest_record': record} for record in (*records.values(), trajectory)],
                expected_operation_ids=(*VECTOR_OPERATIONS, VECTOR_OPERATION), operation_dependencies=dependencies,
                action=partial(_observe, sources=records, trajectory=trajectory, model=model, geometry=geometry, coordinates=coordinates,
                               simion=simion, simion_sources=simion_sources, limits=policy['limits']),
                action_record=file_record(Path(__file__), 'required_evidence'), use_short_execution_path=True,
                completion_api=no_particle_batch_completion_api,
            )
            scope['reported_status'] = result['status']
    return {'manifest': result['manifest'], 'parent_run_id': scope['parent_run_id'], 'product_id': 'vector_field'}


def _require_same_source(metadata, *, model, flight, formal):
    for role, expected in (('source_model', model), ('source_manifest', flight), ('formal_manifest', formal)):
        actual = validate_file_record(metadata.get(role), f'saved OA trajectory {role}')
        if (Path(actual['path']).resolve() != Path(expected['path']).resolve()
                or actual['bytes'] != expected['bytes'] or actual['sha256'].casefold() != expected['sha256'].casefold()):
            raise ValueError(f'saved OA trajectory does not share the selected {role}')


def _observe(session, *, sources, trajectory, model, geometry, coordinates, simion, simion_sources, limits):
    from msplatform.adapters.simion.oa_axis_sampling import execute_historical_vector_sampling

    session.add_input('source_saved_trajectory', dict(trajectory, retention_role='required_evidence'))
    work = session.native_work_directory()
    wire = work / 'trajectory.native.csv'
    coordinates.to_csv(wire, index=False, float_format='%.17g', lineterminator='\n')
    simion_native = execute_historical_vector_sampling(session, **simion_sources, simion_executable=simion, limits=limits,
        trajectory_csv=wire, output=work / 'simion_vector.native.csv')
    selection = work / 'accelerator_points.native.csv'
    num_points = _write_comsol_points(simion_native['csv'], selection)
    sample_record = file_record(selection, 'required_evidence')
    comsol_native = execute_saved_vector_sampling(session, **sources, model=model, geometry=geometry,
        sample_record=sample_record, limits=limits, output=work / 'comsol_vector.native.csv')
    comsol_table, simion_table = (pd.read_csv(native['csv'], float_precision='round_trip')
                                 for native in (comsol_native, simion_native))
    # Transfer fingerprints preserve what crossed each adapter without making
    # a discarded private transport file a published input or output record.
    transfers = dict(
        simion_trajectory=_wire_fingerprint(simion_native['trajectory_source'], COORDINATE_COLUMNS, len(coordinates)),
        comsol_points=_wire_fingerprint(sample_record, COORDINATE_COLUMNS, num_points),
        simion_vector=_wire_fingerprint(file_record(simion_native['csv']), simion_table.columns, len(simion_table)),
        comsol_vector=_wire_fingerprint(file_record(comsol_native['csv']), comsol_table.columns, len(comsol_table)))
    source_records = {'SIMION': simion_sources['manifest_record'], 'COMSOL': comsol_native['model']}
    frame, metrics = compare_vector_field_samples(comsol_table, simion_table)
    if metrics['sample_contract'] != 'trajectory':
        raise ValueError('saved OA vector observations require the trajectory sample contract')
    data = session.declare_file(session.result_dir / FILENAME, 'required_evidence')
    report = session.declare_file(session.result_dir / 'accelerator_vector_field_metrics.json', 'required_evidence')
    plot = session.declare_file(session.result_dir / 'accelerator_vector_field_comparison.png', 'lightweight_optional')
    comparison = write_vector_field_comparison(session.result_dir, frame, sample_contract='trajectory', source_records=source_records)
    metrics['comparison_product'] = comparison
    write_json_atomic(report, metrics, allow_nan=False)
    plot_vector_field_comparison(frame, metrics, plot)
    product = {'schema_version': 1, 'kind': comparison['kind'], 'status': 'complete',
               'metadata': {'source_trajectory': trajectory, 'comsol_source_geometry': geometry,
                            'simion_source_geometry': simion_native['geometry'], 'simion_fields': simion_native['source_fields'],
                            'model': comsol_native['model'], 'private_transfer_fingerprints': transfers,
                            'native_field_solve_count': 0, 'native_particle_solve_count': 0, 'parent_model_saved': False},
               'data': {name: file_record(session.canonical_path(path), 'required_evidence')
                        for name, path in (('samples', data), ('metrics', report))}}
    return {'status': 'success', 'summary': {'scope': 'saved_fields_read_only', 'solve_calls': 0, 'rows': len(frame)},
            'output_paths': [str(data), str(report), str(plot)], 'required_output_paths': [str(data), str(report)],
            'retention_preserve_paths': [], 'manifest_extra_fields': {'products': {'vector_field': product}}}


def _wire_fingerprint(record, columns, rows):
    return {'format': 'native_csv', 'columns': list(columns), 'rows': rows,
            'bytes': record['bytes'], 'sha256': record['sha256']}


def _write_comsol_points(simion_csv, selection):
    """Send the same textual coordinates without copying SIMION observations into the input wire."""
    with simion_csv.open(encoding='utf-8-sig', newline='') as source, selection.open('x', encoding='utf-8', newline='') as output:
        rows = csv.DictReader(source)
        if not rows.fieldnames or not set(COORDINATE_COLUMNS).issubset(rows.fieldnames):
            raise ValueError('SIMION selected points lack native trajectory keys')
        writer = csv.DictWriter(output, fieldnames=COORDINATE_COLUMNS, extrasaction='ignore', lineterminator='\n')
        writer.writeheader()
        count = 0
        for row in rows:
            writer.writerow(row)
            count += 1
        return count
