"""Export a saved Assembly stationary solution as masked world scalar samples."""
from __future__ import annotations

import inspect
import json
import math
from collections.abc import Callable, Mapping
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any
from uuid import uuid4

from msplatform.adapters.comsol.assembly_field_solution import validate_solution_readback
from msplatform.adapters.simion.scalar_pa_payload import finalize_scalar_pair
from msplatform.adapters.simion.standalone_pa_composition import HEADER
from msplatform.adapters.comsol.native_execution import (
    declare_runtime_files, freeze_native_sources, matlab_text, observe_private_comsol_writer, require_launcher_completion,
)
from msplatform.adapters.comsol.tool_paths import comsol_tool_paths
from msplatform.contracts.machine_contracts import ContractError
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.io.executable_files import missing_executable_files
from msplatform.io.manifest_records import freeze_file
from msplatform.contracts.native_process_receipt import validate_writer_completion
from msplatform.execution.owner import run_managed_stage
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.io.manifest_records import (
    file_record, verify_record,
)
from msplatform.results import comsol_field_source
from msplatform.results.artifacts import open_artifact

_NATIVE_SOURCES = ('comsolstartup.m', 'export_assembly_world_scalar_field.m',
                   'sample_scalar_grid_blocks.m', 'read_assembly_stationary_solution.m')


def validate_grid(grid: Mapping[str, Any], projection: Mapping[str, Any], solution: Mapping[str, Any]) -> dict[str, Any]:
    """Validate an explicit full-world grid against the selected saved solution."""
    required = {'frame_id', 'origin_mm', 'pitch_mm', 'dimensions', 'block_points',
                'study_tag', 'solution_tag', 'dataset_tag'}
    if not isinstance(grid, Mapping) or set(grid) != required:
        raise ValueError('explicit frame, grid, block size and stored solution tags required')
    if not isinstance(grid['frame_id'], str) or not grid['frame_id'] or grid['frame_id'] != projection['assembly_frame_id']:
        raise ValueError('scalar grid frame differs from Assembly frame')
    for name in ('study_tag', 'solution_tag', 'dataset_tag'):
        if not isinstance(grid[name], str) or not grid[name] or grid[name] != solution.get(name):
            raise ValueError('scalar grid stored solution identity differs: ' + name)
    origin, pitch, dimensions = grid['origin_mm'], grid['pitch_mm'], grid['dimensions']
    if any(not isinstance(value, (list, tuple)) or len(value) != 3 for value in (origin, pitch, dimensions)):
        raise ValueError('scalar grid requires three coordinates, pitches and dimensions')
    if any(type(v) not in (int, float) or not math.isfinite(v) for v in origin):
        raise ValueError('scalar grid origin must be finite')
    if any(type(v) not in (int, float) or not math.isfinite(v) or v <= 0 for v in pitch):
        raise ValueError('scalar grid pitches must be finite and positive')
    if any(type(v) is not int or v < 2 or v > 90000 for v in dimensions) or dimensions[0] < 3 or dimensions[1] < 3:
        raise ValueError('scalar grid dimensions exceed the PA writer minimum')
    if type(grid['block_points']) is not int or grid['block_points'] < 1:
        raise ValueError('scalar sampling block size must be a positive integer')
    maximum = [origin[i] + (dimensions[i] - 1) * pitch[i] for i in range(3)]
    box = projection['outer_box_mm']
    if any(not math.isfinite(maximum[i]) or origin[i] < box['min'][i] or maximum[i] > box['max'][i] for i in range(3)):
        raise ValueError('scalar grid extends outside the explicitly selected solution geometry')
    return dict(grid, origin_mm=list(origin), pitch_mm=list(pitch), dimensions=list(dimensions),
                maximum_mm=maximum, point_count=math.prod(dimensions))


def _classification_grid_identity(grid: Mapping[str, Any]) -> dict[str, Any]:
    """Return only coordinates that determine a classified grid node."""
    return {key: grid[key] for key in ('frame_id', 'origin_mm', 'pitch_mm', 'dimensions', 'point_count')}


def export_world_scalar(solution: Any, *, grid: Mapping[str, Any], context: Any,
                        fill_conductor_interiors: bool = False, publish_prepared_support: bool = False,
                        prepared_support: Any = None, artifact_store=None,
                        classifier_factory: Callable[..., Any] | None = None) -> Any:
    """Export one saved workpoint. Conductor fill requires the caller-selected classifier."""
    return _export_world_scalar(solution, grid=grid, context=context,
        fill_conductor_interiors=fill_conductor_interiors, publish_prepared_support=publish_prepared_support,
        prepared_support=prepared_support, artifact_store=artifact_store, classifier_factory=classifier_factory)


def export_world_scalar_grids(solution: Any, *, grids: Mapping[str, Mapping[str, Any]],
                              context: Any, artifact_store=None, scalar_grid_format: str | None = None) -> dict[str, Any]:
    """Export named raw grids without Compute; split callers may opt in to typed HDF5."""
    import re
    if not isinstance(grids, Mapping) or not grids:
        raise ValueError('at least one explicitly named scalar grid required')
    names = list(grids)
    if any(not isinstance(name, str) or re.fullmatch(r'[a-z][a-z0-9_]{0,39}', name) is None for name in names):
        raise ValueError('grid names must be unique lowercase identifiers')
    if len(names) != len(grids) or len(set(names)) != len(names):
        raise ValueError('grid names must be unique')
    return _export_world_scalar(solution, grid=next(iter(grids.values())), grids=grids,
                                context=context, artifact_store=artifact_store, scalar_grid_format=scalar_grid_format)


def _export_world_scalar(solution: Any, *, grid: Mapping[str, Any], context: Any, fill_conductor_interiors: bool = False,
                        publish_prepared_support: bool = False, prepared_support: Any = None,
                        grids: Mapping[str, Any] | None = None, artifact_store=None, scalar_grid_format: str | None = None,
                        classifier_factory: Callable[..., Any] | None = None) -> Any:
    """Protect the complete source closure for the managed export lifetime."""
    _typed_named_raw_grids(grids, scalar_grid_format)
    from contextlib import ExitStack, nullcontext
    from msplatform.execution.native_source_guard import guard_native_source
    from msplatform.execution.owner import current_managed_native_store, standalone_native_store
    from msplatform.results.artifacts import OpenedArtifact
    parent = current_managed_native_store()
    if artifact_store is None and parent is None:
        raise ContractError('scalar export requires an explicit ArtifactStore or protected parent scope')
    store = artifact_store if artifact_store is not None else parent['store']
    if parent is not None and parent['store'] is not store:
        raise ContractError('scalar export must use the parent Store')
    assets = set()
    def guarded(stack, value, kind):
        reference = value.reference if isinstance(value, OpenedArtifact) else value
        return stack.enter_context(guard_native_source(reference, expected_kind=kind,
            expected_artifact_root=context.workspace / 'artifacts', artifact_store=store, asset_ids=assets))
    with ExitStack() as guards:
        source = guarded(guards, solution, 'field_solution')
        support = guarded(guards, prepared_support, 'scalar_field_samples') if prepared_support is not None else None
        stage, _ = read_stage_policy(context, 'export_assembly_world_scalar', required_roles=('solver_native_binary',))
        scope = (standalone_native_store(store, task_key='standalone-scalar-export:' + uuid4().hex,
                    budget=stage['limits']['transient_run_directory_bytes'], required_assets=tuple(sorted(assets)))
                 if parent is None else nullcontext())
        with scope:
            return _export_world_scalar_guarded(source, grid=grid, context=context,
                fill_conductor_interiors=fill_conductor_interiors,
                publish_prepared_support=publish_prepared_support, prepared_support=support, grids=grids,
                classifier_factory=classifier_factory, scalar_grid_format=scalar_grid_format)


def _export_world_scalar_guarded(solution: Any, *, grid: Mapping[str, Any], context: Any, fill_conductor_interiors: bool = False,
                        publish_prepared_support: bool = False, prepared_support: Any = None, grids: Mapping[str, Any] | None = None,
                        classifier_factory: Callable[..., Any] | None = None, scalar_grid_format: str | None = None) -> Any:
    """Export one verified workpoint, optionally filling strict conductor interiors.

    ``publish_prepared_support`` publishes reusable interior labels; an explicit
    ``prepared_support`` reference reuses labels only after identity checks.
    Neither option qualifies the physical field or trajectory.
    """
    typed = _typed_named_raw_grids(grids, scalar_grid_format)
    if type(fill_conductor_interiors) is not bool:
        raise ValueError('fill_conductor_interiors must be an explicit boolean')
    if type(publish_prepared_support) is not bool:
        raise ValueError('publish_prepared_support must be boolean')
    if (publish_prepared_support or prepared_support is not None) and not fill_conductor_interiors:
        raise ValueError('prepared support requires explicit conductor fill')
    if publish_prepared_support and prepared_support is not None:
        raise ValueError('cannot publish and consume prepared support together')
    support_source = None
    if prepared_support is not None:
        support_source = open_artifact(prepared_support, expected_kind='scalar_field_samples')
        if support_source.producer.get('status') != 'success':
            raise ValueError('prepared support producer must be successful')
        for key in ('prepared_support_labels', 'conductor_support', 'sampled_field_valid', 'projection', 'grid'):
            support_source.data_path(key)
    support_original = None
    if support_source is not None:
        from msplatform.results.scalar_sample_lineage import original_sample_source
        support_original = original_sample_source(support_source)
    source = open_artifact(solution, expected_kind='field_solution')
    observed = comsol_field_source.validate_field_solution_source(source, readback_validator=validate_solution_readback)
    projection = json.loads(source.data_path('projection').read_text(encoding='utf-8-sig'))
    baseline = json.loads(source.data_path('reopen_geometry').read_text(encoding='utf-8-sig'))
    resolved = validate_grid(grid, projection, observed)
    resolved_grids = ({name: validate_grid(value, projection, observed) for name, value in grids.items()}
                      if grids is not None else None)
    if fill_conductor_interiors:
        if not callable(classifier_factory):
            raise ValueError('conductor fill requires a classification factory selected by the caller')
        request = json.loads(source.data_path('request').read_text(encoding='utf-8-sig'))
        classifier_factory(projection, request, resolved)
    geometry_validation = json.loads(source.data_path('geometry_validation').read_text(encoding='utf-8-sig'))
    position_sanity = geometry_validation.get('position_mm')
    if type(position_sanity) not in (int, float) or not math.isfinite(position_sanity) or position_sanity < 0:
        raise ValueError('nonnegative frozen geometry position sanity required')
    resolved['coordinate_sanity_mm'] = position_sanity
    if resolved_grids is not None:
        for value in resolved_grids.values(): value['coordinate_sanity_mm'] = position_sanity
    missing = missing_executable_files(comsol_tool_paths(context.tools))
    if missing:
        raise ContractError('COMSOL scalar export requires explicit available tool: ' + ', '.join(missing))
    stage, authority = read_stage_policy(context, 'export_assembly_world_scalar', required_roles=('solver_native_binary',))
    if stage.get('runtime'):
        raise ContractError('COMSOL scalar export has no implicit runtime overrides')
    if resolved_grids is not None:
        minimum = sum(2 * (HEADER.size + 8 * value['point_count']) for value in resolved_grids.values())
        limit_keys = ('transient_run_directory_bytes',) if typed else ('transient_run_directory_bytes', 'compact_final_retained_bytes')
        if any(minimum > stage['limits'][key] for key in limit_keys):
            raise ValueError('named grid raw output minimum exceeds configured stage limits')
    reference, origin = comsol_field_source.resolve_model_source_manifests(source, writer_validator=validate_writer_completion)
    source_refs = [{'manifest_record': reference}]
    if origin is not None:
        source_refs.append({'manifest_record': origin})
    if support_source is not None:
        source_refs.append({'manifest_record': support_source.reference['manifest']})
        if support_original is not None: source_refs.append({'manifest_record': support_original.reference['manifest']})
    payload = dict(action='export_assembly_world_scalar', grid=resolved, stage_policy=stage,
                   fill_conductor_interiors=fill_conductor_interiors,
                   publish_prepared_support=publish_prepared_support,
                   prepared_support=(support_source.reference if support_source is not None else None))
    if resolved_grids is not None: payload['grids'] = resolved_grids
    commitment_inputs = [authority, file_record(Path(comsol_field_source.__file__).resolve(), 'required_evidence')]
    if typed:
        payload['scalar_grid_format'] = scalar_grid_format
        commitment_inputs.append(_typed_grid_codec_record())
    result = run_managed_stage(context, descriptor=dict(project='instrument_assembly', mode='world_scalar_export', software=['COMSOL', 'MATLAB']),
        run_id=datetime.now().strftime('%Y%m%d_%H%M%S') + '__analysis__comsol__assembly-scalar-' + uuid4().hex[:12],
        payload=payload,
        committed_new_bytes=stage['limits']['transient_run_directory_bytes'],
        commitment_inputs=commitment_inputs,
        retention=stage['artifact_retention'], source_references=source_refs,
        expected_operation_ids=('export_world_scalar',), operation_dependencies={},
        action=partial(execute_export, source=source, manifest_record=reference, grid=resolved,
                       baseline=baseline, solution_identity=dict(observed), limits=stage['limits'], origin_manifest=origin, fill_conductor_interiors=fill_conductor_interiors,
                       publish_prepared_support=publish_prepared_support, support_source=support_source, support_original=support_original, grids=resolved_grids,
                       classifier_factory=classifier_factory, scalar_grid_format=scalar_grid_format),
        action_record=file_record(Path(__file__).resolve(), 'required_evidence'), use_short_execution_path=True,
        completion_api=no_particle_batch_completion_api)
    if resolved_grids is not None:
        return {name: open_artifact({'manifest': result['manifest'], 'product_id': 'samples_' + name},
                                    expected_kind='scalar_field_samples') for name in resolved_grids}
    return open_artifact({'manifest': result['manifest'], 'product_id': 'samples'}, expected_kind='scalar_field_samples')


def execute_export(session: Any, *, source: Any, manifest_record: Mapping[str, Any], grid: Mapping[str, Any],
                   baseline: Mapping[str, Any], solution_identity: Mapping[str, Any], limits: Mapping[str, Any],
                   origin_manifest: Mapping[str, Any] | None = None,
                   fill_conductor_interiors: bool = False,
                   publish_prepared_support: bool = False, support_source: Any = None,
                   support_original: Any = None, grids: Mapping[str, Any] | None = None,
                   classifier_factory: Callable[..., Any] | None = None,
                   scalar_grid_format: str | None = None) -> dict[str, Any]:
    """Freeze small authorities and guard the borrowed saved model during export."""
    typed = _typed_named_raw_grids(grids, scalar_grid_format)
    if session.expected_operation_ids != ('export_world_scalar',):
        raise ValueError('scalar export requires exactly one saved-solution operation')
    if type(fill_conductor_interiors) is not bool:
        raise ValueError('fill_conductor_interiors must be an explicit boolean')
    launcher, sources = freeze_native_sources(session, _NATIVE_SOURCES)
    session.add_input('field_solution_manifest', dict(manifest_record, retention_role='required_evidence'))
    origin_guard = []
    if origin_manifest is not None:
        session.add_input('borrowed_model_origin_manifest', dict(origin_manifest, retention_role='required_evidence'))
        origin_path = session.declare_file(session.input_dir / 'solution' / 'borrowed-source-manifest.json', 'required_evidence')
        origin_path.parent.mkdir(parents=True, exist_ok=True)
        freeze_file(Path(origin_manifest['path']), origin_path)
        origin_copy = file_record(origin_path, 'required_evidence')
        if any(origin_copy[key] != origin_manifest[key] for key in ('bytes', 'sha256')):
            raise ValueError('frozen borrowed model producer manifest differs')
        session.add_input('borrowed_model_origin_frozen', origin_copy)
        origin_guard = [origin_manifest, origin_copy]
    model = dict(source.data_records['model'], path=str(source.data_locations['model']))
    session.add_input('field_solution_model', model)
    frozen = {}
    for name in ('projection', 'request', 'geometry_validation', 'reopen_geometry', 'reopen_solution'):
        src = source.data_path(name)
        target = session.declare_file(session.input_dir / 'solution' / name / src.name, 'required_evidence')
        target.parent.mkdir(parents=True, exist_ok=True)
        freeze_file(src, target)
        record = file_record(target, 'required_evidence')
        if any(record[key] != source.data_records[name][key] for key in ('bytes', 'sha256')):
            raise ValueError('frozen solution authority differs: ' + name)
        session.add_input('solution_' + name, record)
        frozen[name] = record
    support_code = []
    if fill_conductor_interiors:
        if not callable(classifier_factory):
            raise ValueError('conductor fill requires a classification factory selected by the caller')
        projection = json.loads(Path(frozen['projection']['path']).read_text(encoding='utf-8-sig'))
        request = json.loads(Path(frozen['request']['path']).read_text(encoding='utf-8-sig'))
        classifier_factory(projection, request, grid)
        support_code = _freeze_support_sources(session, classifier_factory)
    support_guards = []
    if support_original is not None:
        session.add_input('prepared_support_original_manifest', support_original.reference['manifest'])
        support_guards.append(support_original.reference['manifest'])
    if support_source is not None:
        support_manifest = support_source.reference['manifest']
        session.add_input('prepared_support_manifest', support_manifest)
        support_guards.append(support_manifest)
        for key in ('prepared_support_labels', 'conductor_support', 'sampled_field_valid', 'projection', 'grid'):
            record = dict(support_source.data_records[key], path=str(support_source.data_locations[key]))
            session.add_input('prepared_support_' + key, record)
            support_guards.append(record)
    if typed:
        codec = _typed_grid_codec_record()
        target = session.declare_file(session.input_dir / 'scalar_hdf5_codec.py', 'required_evidence')
        frozen_codec = freeze_file(Path(codec['path']), target, retention_role='required_evidence')
        if any(frozen_codec[key] != codec[key] for key in ('bytes', 'sha256')):
            raise ValueError('frozen scalar grid codec differs')
        session.add_input('scalar_hdf5_codec_original', codec)
        session.add_input('scalar_hdf5_codec_frozen', frozen_codec)
        encoder_code = [codec, frozen_codec]
    else:
        encoder_code = _freeze_pa_encoder_sources(session)
    output_dir = session.run_dir / 'scalar'; output_dir.mkdir()
    batch = {}
    batch_guards = []
    raw_dir = session.native_work_directory() if typed else output_dir
    if grids is None:
        grid_path = session.declare_file(session.input_dir / 'world-grid.json', 'required_evidence')
        write_json_atomic(grid_path, dict(grid))
        grid_record = file_record(grid_path, 'required_evidence'); session.add_input('world_grid', grid_record)
        outputs = [session.declare_file(output_dir / name, 'solver_native_binary') for name in ('field_v.pa', 'field_valid.pa')]
        report = session.declare_file(session.result_dir / 'export_world_scalar.json', 'required_evidence')
    else:
        if fill_conductor_interiors or publish_prepared_support or support_source is not None:
            raise ValueError('named grid export emits raw samples only')
        entries = []
        for name, value in grids.items():
            subdir = raw_dir / name; subdir.mkdir()
            gp = session.declare_file(session.input_dir / ('world-grid-' + name + '.json'), 'required_evidence')
            write_json_atomic(gp, dict(value)); gr = file_record(gp, 'required_evidence')
            session.add_input('world_grid_' + name, gr); batch_guards.append(gr)
            paths = [subdir / n for n in ('field_v.pa', 'field_valid.pa')]
            if not typed:
                paths = [session.declare_file(path, 'solver_native_binary') for path in paths]
            rp = session.declare_file(session.result_dir / ('export_world_scalar_' + name + '.json'), 'required_evidence')
            batch[name] = dict(grid=value, grid_record=gr, outputs=paths, report=rp)
            entries.append(dict(grid_path=str(gp), output_directory=str(subdir), report_path=str(rp)))
        grid_path = session.declare_file(session.input_dir / 'world-grid-batch.json', 'required_evidence')
        write_json_atomic(grid_path, dict(role='assembly_world_scalar_grid_batch', entries=entries))
        grid_record = file_record(grid_path, 'required_evidence'); session.add_input('world_grid_batch', grid_record)
        outputs = [p for item in batch.values() for p in item['outputs']]
        report = session.declare_file(session.result_dir / 'export_world_scalar_batch.json', 'required_evidence')
    bootstrap = session.declare_file(session.log_dir / 'export_world_scalar.bootstrap.log', 'required_evidence')
    completion = session.declare_file(session.log_dir / 'export_world_scalar.launcher.json', 'required_evidence')
    task = session.declare_file(session.input_dir / 'export_world_scalar.m', 'required_evidence')
    runtime = session.run_dir / 'comsol_runtime' / 'export_world_scalar'; runtime.mkdir(parents=True)
    matlab = launcher.parent.parent / 'matlab'
    call = 'export_assembly_world_scalar_field(' + ','.join(map(matlab_text, (source.data_locations['model'],
        frozen['projection']['path'], frozen['reopen_geometry']['path'], grid_path))) + ',' + str(HEADER.size) + ',' + matlab_text(raw_dir) + ')'
    task.write_text('addpath(' + matlab_text(matlab) + ');\nresult=' + call + ';\n'
        'fid=fopen(' + matlab_text(report) + ",'w','n','UTF-8');\n"
        "assert(fid>=0); cleanup=onCleanup(@() fclose(fid)); fprintf(fid,'%s',jsonencode(result));\n",
        encoding='utf-8', newline='\n')
    guards = [*sources, *frozen.values(), *origin_guard, *encoder_code, grid_record, *batch_guards, file_record(task, 'required_evidence'), model, *support_code, *support_guards]
    unique_guards = {}
    for record in guards:
        key = Path(record['path']).resolve(strict=True)
        if key in unique_guards and unique_guards[key] != record:
            raise ValueError('conflicting immutable source records: ' + record['path'])
        unique_guards[key] = record
    guards = list(unique_guards.values())
    host = json.dumps({name: str(getattr(session.context, name)) for name in ('workspace', 'python_executable', 'host_state_path', 'policy_path')})
    args = ['-NoProfile', '-File', str(launcher), '-HostContextJson', host, '-WorkingDirectory', str(session.run_dir),
        '-ComsolLauncherPath', str(session.context.tools['comsol_launcher']), '-MatlabRootPath', str(session.context.tools['matlab_root']),
        '-TaskScript', str(task), '-ReportPath', str(bootstrap), '-StartupAttempts', '1', '-RunId', session.run_id,
        '-RunDir', str(runtime), '-CompletionPath', str(completion)]
    from contextlib import nullcontext
    failure_candidates = [*([] if typed else outputs), report, *(item['report'] for item in batch.values())]
    primary = None
    try:
        with observe_private_comsol_writer(session, completion) if typed else nullcontext():
            session.run_process('export_world_scalar', executable=session.context.powershell_executable, arguments=args,
                                role='COMSOL', stage='solver', limits=limits, immutable_input_records=guards)
    except BaseException as error:
        primary = error
        prior = list(getattr(error, 'failure_output_paths', ()))
        error.failure_output_paths = [*prior, *(path for path in failure_candidates if path.is_file())]
        raise
    finally:
        try:
            declare_runtime_files(session, runtime, bootstrap=bootstrap)
        except BaseException as error:
            if primary is None:
                prior = list(getattr(error, 'failure_output_paths', ()))
                error.failure_output_paths = [*prior, *(path for path in failure_candidates if path.is_file())]
                raise
            primary.add_note('COMSOL diagnostic preservation failed: ' + repr(error))
    try:
        require_launcher_completion(completion, session.run_id)
        if 'STATUS=PASS' not in bootstrap.read_text(encoding='utf-8-sig'):
            raise ValueError('COMSOL scalar export bootstrap failed')
    except BaseException as error:
        prior = list(getattr(error, 'failure_output_paths', ()))
        error.failure_output_paths = [*prior, *(path for path in failure_candidates if path.is_file())]
        raise
    if grids is not None:
        try:
            summary = json.loads(report.read_text(encoding='utf-8-sig'))
            if (summary.get('status') != 'success' or summary.get('scope') != 'assembly_world_scalar_grid_batch'
                    or type(summary.get('grid_count')) is not int or summary['grid_count'] != len(batch)
                    or type(summary.get('compute_calls')) is not int or summary['compute_calls'] != 0):
                raise ValueError('named scalar grid batch completion differs')
            if typed:
                return _publish_named_typed_grids(
                    session, batch=batch, output_dir=output_dir, report=report, baseline=baseline,
                    solution_identity=solution_identity, source=source, frozen=frozen, manifest_record=manifest_record,
                    completion=completion, bootstrap=bootstrap, encoder_code=encoder_code, scalar_grid_format=scalar_grid_format)
            products = {}
            result_paths = [report]
            for name, item in batch.items():
                row = json.loads(item['report'].read_text(encoding='utf-8-sig'))
                _check_report(row, grid=item['grid'], baseline=baseline, solution_identity=solution_identity, model=Path(source.data_locations['model']))
                _finalize_scalar_outputs(item['outputs'], item['grid'], encoder_code)
                for path in item['outputs']: _validate_scalar_pa(path, item['grid'])
                records = dict(field_v=file_record(item['outputs'][0], 'solver_native_binary'),
                    field_valid=file_record(item['outputs'][1], 'solver_native_binary'), grid=item['grid_record'],
                    field_solution_manifest=manifest_record,
                    projection=frozen['projection'], request=frozen['request'], geometry_validation=frozen['geometry_validation'],
                    reopen_geometry=frozen['reopen_geometry'], reopen_solution=frozen['reopen_solution'],
                    report=file_record(item['report'], 'required_evidence'))
                metadata = dict(backend='comsol', scope='assembly_world_scalar_samples', field_status='sampled',
                    scientific_qualification='not_granted', frame_id=item['grid']['frame_id'], compute_calls_requested=0,
                    field_solution_product_id=source.product_id)
                products['samples_' + name] = dict(schema_version=1, kind='scalar_field_samples', status='complete', metadata=metadata, data=records)
                result_paths.extend([*item['outputs'], item['report']])
            return dict(status='success', summary=dict(backend='comsol', scope='assembly_world_scalar_grid_batch',
                scientific_qualification='not_granted', compute_calls_requested=0), output_paths=list(map(str, result_paths)),
                required_output_paths=list(map(str, result_paths)), retention_preserve_paths=[],
                manifest_extra_fields=dict(products=products))
        except BaseException as error:
            prior = list(getattr(error, 'failure_output_paths', ()))
            error.failure_output_paths = [*prior, *(path for path in failure_candidates if path.is_file())]
            raise
    try:
        row = json.loads(report.read_text(encoding='utf-8-sig'))
        _check_report(row, grid=grid, baseline=baseline, solution_identity=solution_identity, model=Path(source.data_locations['model']))
        _finalize_scalar_outputs(outputs, grid, encoder_code)
        for path in outputs:
            _validate_scalar_pa(path, grid)
    except BaseException as error:
        prior = list(getattr(error, 'failure_output_paths', ()))
        error.failure_output_paths = [*prior, *(path for path in [*outputs, report] if path.is_file())]
        raise
    published_outputs, support_record, raw_mask_record, labels_path, support_path = _postprocess_scalar(
        session, outputs=outputs, output_dir=output_dir, grid=grid, projection=projection if fill_conductor_interiors else {},
        request=request if fill_conductor_interiors else {}, frozen=frozen, grid_record=grid_record,
        manifest_record=manifest_record, row=row, support_code=support_code, support_guards=support_guards,
        support_source=support_source, fill_conductor_interiors=fill_conductor_interiors,
        publish_prepared_support=publish_prepared_support, failure_report=report, classifier_factory=classifier_factory)
    records = dict(field_v=file_record(published_outputs[0], 'solver_native_binary'), field_valid=file_record(published_outputs[1], 'solver_native_binary'),
                   grid=grid_record, field_solution_manifest=manifest_record,
                   projection=frozen['projection'], request=frozen['request'], geometry_validation=frozen['geometry_validation'], reopen_geometry=frozen['reopen_geometry'],
                   reopen_solution=frozen['reopen_solution'], report=file_record(report, 'required_evidence'))
    if support_record is not None:
        records.update(sampled_field_v=file_record(outputs[0], 'solver_native_binary'),
                       sampled_field_valid=raw_mask_record, conductor_support=support_record)
        if labels_path is not None:
            records['prepared_support_labels'] = file_record(labels_path, 'required_evidence')
    metadata = dict(backend='comsol', scope='assembly_world_scalar_samples', field_status='sampled',
                    scientific_qualification='not_granted', frame_id=grid['frame_id'], compute_calls_requested=0,
                    field_solution_product_id=source.product_id)
    if support_record is not None:
        metadata['conductor_support_policy'] = 'equipotential_dirichlet_solid_interiors_v2'
    result_paths = [*outputs, *([*published_outputs, support_path] if support_record is not None else []), report]
    if support_record is not None and labels_path is not None: result_paths.append(labels_path)
    return dict(status='success', summary=metadata, output_paths=list(map(str, result_paths)),
        required_output_paths=list(map(str, result_paths)), retention_preserve_paths=[],
        manifest_extra_fields=dict(products=dict(samples=dict(schema_version=1, kind='scalar_field_samples',
            status='complete', metadata=metadata, data=records))))


def _typed_named_raw_grids(grids, scalar_grid_format) -> bool:
    if scalar_grid_format is None:
        return False
    from msplatform.io.cartesian_scalar_grid import CARTESIAN_SCALAR_GRID_FORMAT

    if not grids or scalar_grid_format != CARTESIAN_SCALAR_GRID_FORMAT:
        raise ValueError('named raw grids require the explicit canonical scalar grid format')
    return True


def _typed_grid_codec_record():
    from msplatform.io import cartesian_scalar_grid

    return file_record(Path(cartesian_scalar_grid.__file__).resolve(), 'required_evidence')


def _publish_named_typed_grids(session, *, batch, output_dir, report, baseline, solution_identity,
                               source, frozen, manifest_record, completion, bootstrap, encoder_code,
                               scalar_grid_format):
    """Stage every grid privately before admitting a single HDF5 per named product."""
    from msplatform.io.file_identity import publish_new_file

    staged = {}
    promoted = []
    try:
        for record in encoder_code:
            verify_record('scalar HDF5 codec before finalization', record)
        for name, item in batch.items():
            potential, validity = item['outputs']
            path = potential.parent / 'scalar_grid.h5'
            mask = _stage_raw_scalar_hdf5(
                path, potential_record=file_record(potential, 'solver_native_binary'),
                validity_record=file_record(validity, 'solver_native_binary'),
                grid=item['grid'], report=item['report'], baseline=baseline,
                solution_identity=solution_identity, model=Path(source.data_locations['model']),
                completion=completion, run_id=session.run_id, bootstrap=bootstrap)
            staged[name] = (path, mask)
        for record in encoder_code:
            verify_record('scalar HDF5 codec after finalization', record)
        products = {}
        result_paths = [report]
        for name, item in batch.items():
            scratch, mask = staged[name]
            path = session.declare_file(output_dir / (name + '.h5'), 'required_evidence')
            publish_new_file(scratch, path)
            promoted.append(path)
            metadata = dict(backend='comsol', scope='assembly_world_scalar_samples', field_status='sampled',
                scientific_qualification='not_granted', frame_id=item['grid']['frame_id'], compute_calls_requested=0,
                field_solution_product_id=source.product_id, scalar_grid_format=scalar_grid_format,
                scalar_grid_role='raw', mask_sha256=mask)
            records = dict(scalar_grid=file_record(path, 'required_evidence'), grid=item['grid_record'],
                field_solution_manifest=manifest_record, projection=frozen['projection'], request=frozen['request'],
                geometry_validation=frozen['geometry_validation'], reopen_geometry=frozen['reopen_geometry'],
                reopen_solution=frozen['reopen_solution'], report=file_record(item['report'], 'required_evidence'))
            products['samples_' + name] = dict(schema_version=2, kind='scalar_field_samples',
                                               status='complete', metadata=metadata, data=records)
            result_paths.extend([path, item['report']])
        session.discard_native_work()
    except BaseException as error:
        for path in promoted:
            try:
                path.unlink()
            except Exception as cleanup:
                error.add_note('Failed to remove unpublished scalar HDF5: ' + repr(cleanup))
        if session.writers_stopped:
            try:
                session.discard_native_work()
            except Exception as cleanup:
                error.add_note('Failed to remove stopped scalar native work: ' + repr(cleanup))
        raise
    return dict(status='success', summary=dict(backend='comsol', scope='assembly_world_scalar_grid_batch',
        scientific_qualification='not_granted', compute_calls_requested=0), output_paths=list(map(str, result_paths)),
        required_output_paths=list(map(str, result_paths)), retention_preserve_paths=[],
        manifest_extra_fields=dict(products=products))


def _published_solution_readback(reopen: Mapping[str, Any], grid: Mapping[str, Any]) -> Mapping[str, Any]:
    """Validate the nested readback already emitted by the stationary owner."""
    solution = reopen.get('solution') if isinstance(reopen, Mapping) else None
    if not isinstance(solution, Mapping): raise ValueError('published nested solution readback is required')
    validate_solution_readback(solution, study_tag=grid['study_tag'],
                               solution_tag=grid['solution_tag'], dataset_tag=grid['dataset_tag'])
    return solution


def derive_world_scalar_support(samples: Any, *, context: Any,
                                publish_prepared_support: bool = False,
                                prepared_support: Any = None, artifact_store=None,
                                classifier_factory: Callable[..., Any] | None = None,
                                scalar_grid_format: str | None = None) -> Any:
    """Derive strict-interior fill from an existing published raw samples product.

    The caller selects the scientific classifier. No solver is started and no
    physical field or trajectory is qualified.
    The original sampled files and report remain protected producer inputs.
    """
    if type(publish_prepared_support) is not bool:
        raise ValueError('publish_prepared_support must be boolean')
    if publish_prepared_support and prepared_support is not None:
        raise ValueError('cannot publish and consume prepared support together')
    typed_grid = scalar_grid_format is not None
    if typed_grid:
        from msplatform.io.cartesian_scalar_grid import CARTESIAN_SCALAR_GRID_FORMAT
        if scalar_grid_format != CARTESIAN_SCALAR_GRID_FORMAT:
            raise ValueError('scalar derivation requires the explicit canonical scalar grid format')
        if publish_prepared_support or prepared_support is not None:
            raise ValueError('typed scalar derivation does not use legacy prepared support labels')
    from contextlib import ExitStack, nullcontext
    from msplatform.execution.native_source_guard import guard_native_source
    from msplatform.execution.owner import current_managed_native_store, standalone_native_store
    from msplatform.results.artifacts import OpenedArtifact
    parent = current_managed_native_store()
    if artifact_store is None and parent is None:
        raise ContractError('scalar derivation requires an explicit ArtifactStore or protected parent scope')
    store = artifact_store if artifact_store is not None else parent['store']
    if parent is not None and parent['store'] is not store:
        raise ContractError('scalar derivation must use the parent Store')
    assets = set()
    def guarded(stack, value):
        reference = value.reference if isinstance(value, OpenedArtifact) else value
        item = stack.enter_context(guard_native_source(reference, expected_kind='scalar_field_samples',
            expected_artifact_root=context.workspace / 'artifacts', artifact_store=store, asset_ids=assets,
            **({'require_registered_stage': True} if typed_grid else {})))
        return item
    with ExitStack() as guards:
        source = guarded(guards, samples)
        support = guarded(guards, prepared_support) if prepared_support is not None else None
        stage, authority = read_stage_policy(context, 'export_assembly_world_scalar',
            required_roles=('required_evidence',) if typed_grid else ('solver_native_binary',))
        if stage.get('runtime'): raise ContractError('scalar derivation has no implicit runtime overrides')
        scope = (standalone_native_store(store, task_key='standalone-scalar-derive:' + uuid4().hex,
                    budget=stage['limits']['transient_run_directory_bytes'], required_assets=tuple(sorted(assets)))
                 if parent is None else nullcontext())
        with scope:
            return _derive_world_scalar_guarded(source, context=context, stage=stage, authority=authority,
                publish_prepared_support=publish_prepared_support, prepared_support=support,
                classifier_factory=classifier_factory, scalar_grid_format=scalar_grid_format)


def _derive_world_scalar_guarded(source, *, context, stage, authority, publish_prepared_support, prepared_support,
                                 classifier_factory, scalar_grid_format=None):
    if source.producer.get('status') != 'success':
        raise ValueError('source samples producer must be successful')
    from msplatform.results.scalar_sample_lineage import original_sample_source
    meta = source.metadata
    typed_grid = scalar_grid_format is not None
    schema_version = getattr(source, 'product_schema_version', 1)
    if typed_grid:
        if (schema_version != 2 or meta.get('scalar_grid_format') != scalar_grid_format
                or meta.get('scalar_grid_role') != 'raw' or meta.get('derivation') is not None
                or meta.get('original_samples_reference') is not None or meta.get('conductor_support_policy') is not None
                or 'raw_mask_sha256' in meta or 'scalar_grid' not in source.data_records
                or {'raw_grid', 'field_v', 'field_valid', 'sampled_field_v', 'sampled_field_valid',
                    'prepared_support_labels', 'conductor_support'} & source.data_records.keys()
                or not isinstance(meta.get('field_solution_product_id'), str) or not meta['field_solution_product_id']
                or not isinstance(meta.get('mask_sha256'), str)
                or len(meta['mask_sha256']) != 64 or set(meta['mask_sha256']) - set('0123456789ABCDEF')):
            raise ValueError('typed scalar derivation requires an explicit canonical raw grid product')
        original = source
    else:
        if (schema_version != 1 or {'scalar_grid', 'raw_grid'} & source.data_records.keys()
                or {'scalar_grid_format', 'scalar_grid_role', 'mask_sha256', 'raw_mask_sha256'} & meta.keys()):
            raise ValueError('typed scalar grid requires an explicit scalar_grid_format')
        original = original_sample_source(source) or source
    if (source.metadata.get('backend') != 'comsol'
            or source.metadata.get('scope') != 'assembly_world_scalar_samples'
            or source.metadata.get('field_status') != 'sampled'):
        raise ContractError('published Assembly world scalar samples required')
    if typed_grid:
        raw_names = ('scalar_grid',)
    else:
        raw_names = ('sampled_field_v', 'sampled_field_valid')
        if any(name in source.data_records for name in raw_names):
            if not all(name in source.data_records for name in raw_names):
                raise ValueError('incomplete published original raw sample pair')
        else:
            if source.metadata.get('conductor_support_policy') is not None:
                raise ValueError('filled samples lack the original raw pair')
            raw_names = ('field_v', 'field_valid')
    required = ('grid', 'projection', 'request', 'geometry_validation', 'reopen_geometry',
                'reopen_solution', 'report', 'field_solution_manifest')
    writer_names = ('writer', 'writer_manifest')
    if any(name in source.data_records for name in writer_names):
        if not all(name in source.data_records for name in writer_names):
            raise ValueError('incomplete published writer provenance')
        required += writer_names
    for name in (*raw_names, *required): source.data_path(name)
    grid = json.loads(source.data_path('grid').read_text(encoding='utf-8-sig'))
    if typed_grid and meta.get('frame_id') != grid.get('frame_id'):
        raise ValueError('typed scalar raw product frame differs from its grid')
    projection = json.loads(source.data_path('projection').read_text(encoding='utf-8-sig'))
    request = json.loads(source.data_path('request').read_text(encoding='utf-8-sig'))
    reopen = json.loads(source.data_path('reopen_solution').read_text(encoding='utf-8-sig'))
    solution = _published_solution_readback(reopen, grid)
    keys = ('frame_id', 'origin_mm', 'pitch_mm', 'dimensions', 'block_points',
            'study_tag', 'solution_tag', 'dataset_tag')
    validated = validate_grid({key: grid[key] for key in keys}, projection, solution)
    if any(validated[key] != grid[key] for key in (*keys, 'point_count')):
        raise ValueError('published scalar grid is inconsistent')
    if not callable(classifier_factory):
        raise ValueError('conductor fill requires a classification factory selected by the caller')
    classifier_factory(projection, request, grid)
    report = json.loads(source.data_path('report').read_text(encoding='utf-8-sig'))
    def count(name):
        value = report.get(name)
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0 or int(value) != value:
            raise ValueError('published raw report count is invalid: ' + name)
        return int(value)
    invalid = count('invalid_count'); valid = count('fem_valid')
    if (invalid + valid != grid['point_count'] or report.get('status') != 'success'
            or report.get('scope') != 'assembly_world_scalar_samples'
            or report.get('field_qualification') is not False or type(report.get('compute_calls')) is not int
            or report['compute_calls'] != 0):
        raise ValueError('published raw report accounting or scope differs')
    validate_solution_readback(report.get('solution_readback'), study_tag=grid['study_tag'],
                               solution_tag=grid['solution_tag'], dataset_tag=grid['dataset_tag'])
    if typed_grid:
        _verify_typed_derivation_owner(source, grid=grid, report=report, solution=solution)
    support_source = None
    if prepared_support is not None:
        support_source = open_artifact(prepared_support, expected_kind='scalar_field_samples')
        if support_source.producer.get('status') != 'success':
            raise ValueError('prepared support producer must be successful')
        for name in ('prepared_support_labels', 'conductor_support', 'sampled_field_valid', 'projection', 'grid'):
            support_source.data_path(name)
    refs = [{'manifest_record': source.reference['manifest']}]
    if original.reference != source.reference: refs.append({'manifest_record': original.reference['manifest']})
    support_original = original_sample_source(support_source) if support_source is not None else None
    if support_source is not None: refs.append({'manifest_record': support_source.reference['manifest']})
    if support_original is not None: refs.append({'manifest_record': support_original.reference['manifest']})
    typed_options = {'scalar_grid_format': scalar_grid_format} if typed_grid else {}
    result = run_managed_stage(context, descriptor=dict(project='instrument_assembly', mode='world_scalar_derive', software=['Python']),
        run_id=datetime.now().strftime('%Y%m%d_%H%M%S') + '__analysis__cross__assembly-scalar-derive-' + uuid4().hex[:12],
        payload=dict(action='derive_world_scalar_support', source=source.reference, stage_policy=stage,
                     publish_prepared_support=publish_prepared_support,
                     prepared_support=(support_source.reference if support_source is not None else None), **typed_options),
        committed_new_bytes=stage['limits']['transient_run_directory_bytes'], commitment_inputs=[authority],
        retention=stage['artifact_retention'], source_references=refs, expected_operation_ids=(), operation_dependencies={},
        action=partial(_execute_scalar_derivation, source=source, raw_names=raw_names, required=required,
                       grid=grid, projection=projection, request=request, report=dict(report, invalid_count=invalid),
                       support_source=support_source, support_original=support_original, original=original,
                       publish_prepared_support=publish_prepared_support, classifier_factory=classifier_factory,
                       **typed_options),
        action_record=file_record(Path(__file__).resolve(), 'required_evidence'),
        completion_api=no_particle_batch_completion_api)
    return open_artifact({'manifest': result['manifest'], 'product_id': 'samples'}, expected_kind='scalar_field_samples')


def _verify_typed_derivation_owner(source, *, grid, report, solution):
    """Match the held named COMSOL workpoint, not just its allowed producer kind."""
    from msplatform.contracts.field_solution import validate_field_solution_metadata
    from msplatform.io.manifest_records import record_path, validate_file_record
    from msplatform.results.scalar_sample_lineage import read_json_object, read_metadata_product

    names = ('projection', 'request', 'geometry_validation', 'reopen_geometry', 'reopen_solution')
    manifest_record = dict(source.data_records['field_solution_manifest'], path=str(source.data_path('field_solution_manifest')))
    selected_id = source.metadata['field_solution_product_id']
    owner, field, owner_path = read_metadata_product(
        {'manifest': manifest_record, 'product_id': selected_id}, 'field_solution', names)
    meta = field['metadata']
    if (validate_field_solution_metadata(field['schema_version'], meta) != 'comsol'
            or meta.get('field_status') != 'solved' or meta.get('native_reopen_verified') is not True
            or meta.get('solution') != solution
            or (meta.get('scope'), selected_id) not in {
                ('single_stationary_workpoint', 'solution'), ('co_resident_stationary_workpoint', 'background'),
                ('co_resident_stationary_workpoint', 'on')}
            or (meta.get('scope') == 'co_resident_stationary_workpoint'
                and meta.get('co_resident_workpoint') != selected_id)):
        raise ValueError('typed scalar derivation requires its exact solved and cold-reopened COMSOL workpoint')
    for name in names:
        if any(source.data_records[name][key] != field['data'][name][key] for key in ('bytes', 'sha256')):
            raise ValueError('typed scalar derivation COMSOL workpoint evidence differs: ' + name)
    # The existing Store guard already holds the native payload; do not reread the MPH.
    model = validate_file_record(field['data']['model'], 'scalar derivation native model')
    if (model not in [*owner['inputs'].values(), *owner['outputs']]
            or read_json_object(source.manifest_location)['inputs'].get('field_solution_model') != model):
        raise ValueError('typed scalar derivation native model differs from its COMSOL owner')
    _check_report(report, grid=grid, baseline=read_json_object(source.data_path('reopen_geometry')),
                  solution_identity=solution, model=record_path(model, base_dir=owner_path.parent))


def _execute_scalar_derivation(session: Any, *, source: Any, raw_names: tuple[str, ...], required: tuple[str, ...],
                               grid: Mapping[str, Any], projection: Mapping[str, Any], request: Mapping[str, Any],
                               report: Mapping[str, Any], support_source: Any, publish_prepared_support: bool,
                               classifier_factory: Callable[..., Any], original: Any = None, support_original: Any = None,
                               scalar_grid_format: str | None = None):
    """Borrow verified source records; only newly derived files belong to this run."""
    if session.expected_operation_ids != ():
        raise ValueError('scalar derivation does not start native operations')
    original = original or source
    guards = [source.reference['manifest']]
    session.add_input('raw_samples_manifest', source.reference['manifest'])
    if original.reference != source.reference:
        guards.append(original.reference['manifest'])
        session.add_input('original_raw_samples_manifest', original.reference['manifest'])
    records = {}
    for name in (*raw_names, *required):
        record = dict(source.data_records[name], path=str(source.data_locations[name]))
        session.add_input('raw_samples_' + name, record)
        records[name] = record
        guards.append(record)
    support_guards = []
    if support_original is not None:
        support_guards.append(support_original.reference['manifest'])
        session.add_input('prepared_support_original_manifest', support_original.reference['manifest'])
    if support_source is not None:
        support_guards.append(support_source.reference['manifest'])
        session.add_input('prepared_support_manifest', support_source.reference['manifest'])
        for name in ('prepared_support_labels', 'conductor_support', 'sampled_field_valid', 'projection', 'grid'):
            record = dict(support_source.data_records[name], path=str(support_source.data_locations[name]))
            session.add_input('prepared_support_' + name, record)
            support_guards.append(record)
    typed_grid = scalar_grid_format is not None
    support_code = _freeze_support_sources(session, classifier_factory, typed_grid=True) if typed_grid else (
        _freeze_support_sources(session, classifier_factory))
    for record in (*guards, *support_guards): verify_record('scalar derivation source before fill', record)
    outputs = [Path(source.data_locations[name]) for name in raw_names]
    if not typed_grid:
        for path in outputs: _validate_scalar_pa(path, grid)
    output_dir = session.run_dir / 'scalar'; output_dir.mkdir()
    primary = None
    try:
        if typed_grid:
            filled_path, support_path, support = _fill_typed_scalar_derivation(
                session, output_dir=output_dir, grid=grid, projection=projection, request=request,
                records=records, report=report, support_code=support_code,
                raw_mask_sha256=source.metadata['mask_sha256'], classifier_factory=classifier_factory)
            filled = [filled_path]
            support_record = file_record(support_path, 'required_evidence')
            labels = None
        else:
            filled, support_record, _, labels, support_path = _postprocess_scalar(
                session, outputs=outputs, output_dir=output_dir, grid=grid, projection=projection, request=request,
                frozen={'projection': records['projection'], 'request': records['request']}, grid_record=records['grid'],
                manifest_record=records['field_solution_manifest'], row=report, support_code=support_code,
                support_guards=support_guards, support_source=support_source, fill_conductor_interiors=True,
                publish_prepared_support=publish_prepared_support, raw_mask_record=records[raw_names[1]], owned_raw=False,
                classifier_factory=classifier_factory)
    except BaseException as error:
        primary = error
        raise
    finally:
        try:
            for record in (*guards, *support_guards): verify_record('scalar derivation source after fill', record)
        except BaseException as error:
            if primary is None: raise
            primary.add_note('scalar derivation input guard: ' + repr(error))
    data = {name: records[name] for name in required}
    if typed_grid:
        data.update(scalar_grid=file_record(filled[0], 'required_evidence'),
                    raw_grid=records['scalar_grid'], conductor_support=support_record)
    else:
        data.update(field_v=file_record(filled[0], 'solver_native_binary'), field_valid=file_record(filled[1], 'solver_native_binary'),
                    sampled_field_v=records[raw_names[0]], sampled_field_valid=records[raw_names[1]], conductor_support=support_record)
    if labels is not None: data['prepared_support_labels'] = file_record(labels, 'required_evidence')
    report_path = session.declare_file(session.result_dir / 'scalar_derivation.json', 'required_evidence')
    write_json_atomic(report_path, dict(schema_version=1, role='assembly_scalar_offline_derivation',
        source_samples=source.reference, native_operations=0, compute_calls=0, scientific_qualification='not_granted'))
    data['derivation_report'] = file_record(report_path, 'required_evidence')
    metadata = dict(source.metadata, conductor_support_policy='equipotential_dirichlet_solid_interiors_v2',
                    derivation='offline_from_published_raw_samples', original_samples_reference=original.reference,
                    native_operations_requested=0, compute_calls_requested=0)
    if typed_grid:
        metadata.update(scalar_grid_role='filled', raw_mask_sha256=support['raw_mask_sha256'],
                        mask_sha256=support['mask_sha256'])
    owned = [*filled, support_path, report_path, *([labels] if labels is not None else [])]
    return dict(status='success', summary=metadata, output_paths=list(map(str, owned)),
        required_output_paths=list(map(str, owned)), retention_preserve_paths=[],
        manifest_extra_fields=dict(products=dict(samples=dict(schema_version=2 if typed_grid else 1, kind='scalar_field_samples',
            status='complete', metadata=metadata, data=data))))



def _fill_typed_scalar_derivation(session, *, output_dir, grid, projection, request, records, report,
                                  support_code, raw_mask_sha256, classifier_factory):
    from msplatform.adapters.simion.scalar_fill import fill_invalid_scalar_hdf5
    from msplatform.io.cartesian_scalar_grid import MAX_BLOCK_POINTS
    from msplatform.io.manifest_records import guarded_input_records

    filled = session.declare_file(output_dir / 'scalar_grid_filled.h5', 'required_evidence')
    support_path = session.declare_file(session.result_dir / 'scalar_conductor_support.json', 'required_evidence')
    with guarded_input_records(support_code, output_paths=(filled, support_path)):
        result = fill_invalid_scalar_hdf5(records['scalar_grid'], filled, grid=grid,
            raw_mask_sha256=raw_mask_sha256, classifier_factory=partial(classifier_factory, projection, request, grid),
            chunk_nodes=min(grid['block_points'], MAX_BLOCK_POINTS))
    if (sum(result['classifications'].values()) != report['invalid_count']
            or result['raw_grid'] != records['scalar_grid']):
        raise ValueError('typed scalar derivation differs from published raw mask accounting')
    write_json_atomic(support_path, dict(schema_version=1, role='assembly_scalar_conductor_support',
        grid=records['grid'], projection=records['projection'], request=records['request'],
        field_solution_manifest=records['field_solution_manifest'], result=result, prepared_identity=None))
    return filled, support_path, result


def _postprocess_scalar(session: Any, *, outputs: list[Path], output_dir: Path, grid: Mapping[str, Any],
                        projection: Mapping[str, Any], request: Mapping[str, Any], frozen: Mapping[str, Any],
                        grid_record: Mapping[str, Any], manifest_record: Mapping[str, Any], row: Mapping[str, Any],
                        support_code: list, support_guards: list, support_source: Any,
                        fill_conductor_interiors: bool, publish_prepared_support: bool,
                        raw_mask_record: Mapping[str, Any] | None = None, owned_raw: bool = True,
                        failure_report: Path | None = None, classifier_factory: Callable[..., Any] | None = None):
    """Fill strict interiors only when every participating group has the same voltage.

    Reused support binds the query and label versions and validates group sets
    and voltages again for the workpoint being consumed.
    """
    published_outputs = list(outputs)
    support_record = None
    labels_path = None
    support_path = None
    if fill_conductor_interiors:
        support_path = session.declare_file(session.result_dir / 'scalar_conductor_support.json', 'required_evidence')
        filled = [session.declare_file(output_dir / name, 'solver_native_binary') for name in ('field_v_filled.pa', 'field_valid_filled.pa')]
        labels_path = (session.declare_file(session.result_dir / 'scalar_conductor_labels.csv', 'required_evidence')
                       if publish_prepared_support else None)
        try:
            raw_mask_record = dict(raw_mask_record) if raw_mask_record is not None else file_record(outputs[1], 'solver_native_binary')
            if support_source is not None:
                for record in support_guards: verify_record('prepared support before use', record)
                prior = json.loads(support_source.data_path('conductor_support').read_text(encoding='utf-8-sig'))
                expected = prior.get('prepared_identity')
                if (not isinstance(expected, Mapping)
                        or expected.get('projection_sha256') != support_source.data_records['projection']['sha256']
                        or expected.get('raw_mask_sha256') != support_source.data_records['sampled_field_valid']['sha256']
                        or expected.get('grid') != _classification_grid_identity(json.loads(support_source.data_path('grid').read_text(encoding='utf-8-sig')))):
                    raise ValueError('prepared support identity differs from source records')
                current = dict(projection_sha256=frozen['projection']['sha256'], grid=_classification_grid_identity(grid),
                               raw_mask_sha256=raw_mask_record['sha256'],
                               support_code_sha256=[r['sha256'] for r in support_code[::2]],
                               label_schema='group_ordinals_v2', query_mode='all_strict_interiors_v2',
                               groups=sorted([list((r['instance_id'], r['electrode_group_id'])) for r in projection['electrode_groups']]))
                if expected != current:
                    raise ValueError('prepared support geometry/grid/mask/query identity differs')
            for record in support_code: verify_record('scalar support code before fill', record)
            from msplatform.adapters.simion.scalar_fill import fill_invalid_scalar_pa
            primary = None
            try:
                support = fill_invalid_scalar_pa(*outputs, *filled, grid=grid,
                    classifier_factory=partial(classifier_factory, projection, request, grid), chunk_nodes=grid['block_points'],
                    write_labels_path=labels_path, read_labels_path=(support_source.data_path('prepared_support_labels') if support_source is not None else None))
            except BaseException as failure:
                primary = failure
                raise
            finally:
                try:
                    for record in [*support_code, *support_guards]: verify_record('scalar support code and inputs after fill', record)
                except BaseException as failure:
                    if primary is None: raise
                    primary.add_note('scalar support post-check failed: ' + repr(failure))
            for path in filled: _validate_scalar_pa(path, grid)
            if support_source is None:
                counts = support['classifications']
                if sum(counts.values()) != row['invalid_count'] or counts.get('interior', 0) != support['filled_conductor_count']:
                    raise ValueError('scalar support raw mask accounting differs')
            if support_source is not None:
                counts = prior.get('result', {}).get('classifications')
                if (not isinstance(counts, Mapping) or any(
                        not isinstance(key, str) or type(value) is not int or value < 0
                        for key, value in counts.items())
                        or sum(counts.values()) != row['invalid_count']
                        or counts.get('interior', 0) != support['filled_conductor_count']):
                    raise ValueError('prepared support classification accounting differs')
                support['classifications'] = dict(counts)
                support['prepared_support_manifest'] = support_source.reference['manifest']
            prepared_identity = None
            if labels_path is not None:
                prepared_identity = dict(projection_sha256=frozen['projection']['sha256'], grid=_classification_grid_identity(grid),
                    raw_mask_sha256=raw_mask_record['sha256'],
                    support_code_sha256=[r['sha256'] for r in support_code[::2]],
                    label_schema='group_ordinals_v2', query_mode='all_strict_interiors_v2',
                    groups=sorted([list((r['instance_id'], r['electrode_group_id'])) for r in projection['electrode_groups']]))
            write_json_atomic(support_path, dict(schema_version=1, role='assembly_scalar_conductor_support',
                grid=grid_record, projection=frozen['projection'], request=frozen['request'],
                field_solution_manifest=manifest_record, result=support, prepared_identity=prepared_identity))
            support_record = file_record(support_path, 'required_evidence')
            published_outputs = filled
        except BaseException as error:
            prior = list(getattr(error, 'failure_output_paths', ()))
            error.failure_output_paths = [*prior, *(path for path in [*(outputs if owned_raw else []), *filled, support_path, *([failure_report] if owned_raw and failure_report is not None else []), *([labels_path] if labels_path is not None else [])] if path.is_file())]
            raise
    return published_outputs, support_record, raw_mask_record, labels_path, support_path


def _freeze_pa_encoder_sources(session: Any) -> list[dict[str, Any]]:
    """Bind actual executed encoder and its existing header authorities."""
    from msplatform.adapters.simion import collision_pa
    from msplatform.adapters.simion import scalar_pa_payload
    from msplatform.adapters.simion import standalone_pa_composition
    records=[]
    for index,module in enumerate((scalar_pa_payload,standalone_pa_composition,collision_pa)):
        src=Path(module.__file__).resolve(strict=True)
        if src.suffix!='.py' or not src.is_file():
            raise ValueError('scalar PA encoder source is unavailable: '+module.__name__)
        original=file_record(src,'required_evidence');verify_record('scalar PA encoder original',original)
        target=session.declare_file(session.input_dir/'scalar_pa_encoder'/str(index)/src.name,'required_evidence')
        target.parent.mkdir(parents=True,exist_ok=True);freeze_file(src,target)
        frozen=file_record(target,'required_evidence')
        if any(original[key]!=frozen[key] for key in ('bytes','sha256')):
            raise ValueError('scalar PA encoder frozen source differs: '+module.__name__)
        verify_record('scalar PA encoder frozen',frozen)
        session.add_input('scalar_pa_encoder_original_'+str(index),original)
        session.add_input('scalar_pa_encoder_frozen_'+str(index),frozen)
        records.extend((original,frozen))
    return records


def _finalize_scalar_outputs(outputs: list[Path], grid: Mapping[str, Any], code: list[dict[str, Any]]) -> None:
    for record in code: verify_record('scalar PA encoder before finalization',record)
    primary=None
    try:
        finalize_scalar_pair(outputs[0],outputs[1],grid)
    except BaseException as error:
        primary=error
        raise
    finally:
        try:
            for record in code: verify_record('scalar PA encoder after finalization',record)
        except BaseException as error:
            if primary is None: raise
            primary.add_note('scalar PA encoder source verification failed: '+repr(error))


def _stage_raw_scalar_hdf5(
    destination: Path, *, potential_record: dict, validity_record: dict, grid: Mapping[str, Any],
    report: Path, baseline: Mapping[str, Any], solution_identity: Mapping[str, Any], model: Path,
    completion: Path, run_id: str, bootstrap: Path,
) -> str:
    """Convert the stopped MATLAB wire to one raw canonical grid; return its mask SHA-256.

    Only the caller owns the native scratch and may capture these wire records
    after the writer is stopped. Neither wire is rewritten or published here.
    """
    from hashlib import sha256

    import numpy as np

    from msplatform.io.cartesian_scalar_grid import MAX_BLOCK_POINTS, write_cartesian_scalar_grid

    require_launcher_completion(completion, run_id)
    if 'STATUS=PASS' not in bootstrap.read_text(encoding='utf-8-sig'):
        raise ValueError('COMSOL scalar export bootstrap failed')
    row = json.loads(report.read_text(encoding='utf-8-sig'))
    _check_report(row, grid=grid, baseline=baseline, solution_identity=solution_identity, model=model)

    records = (potential_record, validity_record)
    paths = tuple(Path(record["path"]) for record in records)
    count = grid['point_count']
    expected_size = HEADER.size + 8 * count
    if any(not path.is_absolute() or path.is_symlink() or not path.is_file() or record.get('bytes') != expected_size
           for path, record in zip(paths, records)):
        raise ValueError('COMSOL scalar wire path or length differs')
    if paths[0].samefile(paths[1]):
        raise ValueError('COMSOL scalar wire files must be distinct')

    def blocks():
        digests = (sha256(), sha256())
        valid_count = 0
        with paths[0].open('rb') as voltage, paths[1].open('rb') as validity:
            streams = (voltage, validity)
            for stream, digest in zip(streams, digests):
                prefix = stream.read(HEADER.size)
                if prefix != bytes(HEADER.size):
                    raise ValueError('COMSOL scalar wire header placeholder differs')
                digest.update(prefix)
            for offset in range(0, count, MAX_BLOCK_POINTS):
                size = 8 * min(MAX_BLOCK_POINTS, count - offset)
                payloads = tuple(stream.read(size) for stream in streams)
                if any(len(payload) != size for payload in payloads):
                    raise ValueError('COMSOL scalar wire is truncated')
                for digest, payload in zip(digests, payloads):
                    digest.update(payload)
                values, mask = (np.frombuffer(payload, dtype='<f8') for payload in payloads)
                if not ((mask == 0.0) | (mask == 1.0)).all():
                    raise ValueError('COMSOL scalar wire validity must contain only zero or one')
                valid_count += int(np.count_nonzero(mask))
                yield values, mask.astype('u1')
            if any(stream.read(1) for stream in streams):
                raise ValueError('COMSOL scalar wire has trailing bytes')
            for digest, record in zip(digests, records):
                if digest.hexdigest().upper() != str(record.get('sha256', '')).upper():
                    raise ValueError('COMSOL scalar wire SHA-256 differs')
            if valid_count != row['fem_valid']:
                raise ValueError('COMSOL scalar wire validity counts differ from the report')

    return write_cartesian_scalar_grid(destination, grid=grid, sample_role='raw',
                                       blocks=blocks(), block_points=MAX_BLOCK_POINTS)


def _freeze_support_sources(session: Any, classifier_factory: Callable[..., Any],
                            *, typed_grid: bool = False) -> list[dict[str, Any]]:
    """Record only the actual selected small Python support source files."""
    from msplatform.adapters.simion import scalar_fill
    from msplatform.components import shape_query
    from msplatform.contracts import rigid_transform
    classifier_module = inspect.getmodule(classifier_factory)
    if classifier_module is None:
        raise ValueError('scalar support classifier module source is unavailable')
    modules = (scalar_fill, classifier_module, shape_query, rigid_transform)
    if typed_grid:
        from msplatform.io import cartesian_scalar_grid
        modules += (cartesian_scalar_grid,)
    else:
        from msplatform.adapters.simion import collision_pa, standalone_pa_composition
        modules += (standalone_pa_composition, collision_pa)
    records = []
    for index, module in enumerate(modules):
        name = module.__name__
        src = Path(module.__file__).resolve(strict=True)
        if src.suffix != '.py' or not src.is_file():
            raise ValueError('scalar support module source is unavailable: ' + name)
        original = file_record(src, 'required_evidence')
        verify_record('scalar support original', original)
        target = session.declare_file(session.input_dir / 'scalar_support' / str(index) / src.name, 'required_evidence')
        target.parent.mkdir(parents=True, exist_ok=True)
        freeze_file(src, target)
        frozen = file_record(target, 'required_evidence')
        if any(original[key] != frozen[key] for key in ('bytes', 'sha256')):
            raise ValueError('scalar support frozen source differs: ' + name)
        verify_record('scalar support frozen', frozen)
        session.add_input('scalar_support_original_' + str(index), original)
        session.add_input('scalar_support_frozen_' + str(index), frozen)
        records.extend((original, frozen))
    return records

def _validate_scalar_pa(path: Path, grid: Mapping[str, Any]) -> None:
    """Verify an actual ordinary non-refinable planar PA against the selected grid."""
    from msplatform.adapters.simion.collision_pa import COLLISION_NOTREFINABLE_FLAG, collision_pa_header
    header = collision_pa_header(path)
    if (header.mode != -2 or header.symmetry != 1 or header.raw_mirror != COLLISION_NOTREFINABLE_FLAG
            or (header.nx, header.ny, header.nz) != tuple(grid['dimensions'])
            or (header.dx_mm, header.dy_mm, header.dz_mm) != tuple(grid['pitch_mm'])):
        raise ValueError('scalar PA header differs from the explicit world grid: ' + str(path))


def _check_report(row: Mapping[str, Any], *, grid: Mapping[str, Any], baseline: Mapping[str, Any], solution_identity: Mapping[str, Any], model: Path) -> None:
    if (not isinstance(row, Mapping) or row.get('status') != 'success' or row.get('scope') != 'assembly_world_scalar_samples'
            or row.get('field_qualification') is not False or row.get('compute_calls') != 0
            or row.get('filled_conductor_count') != 0 or row.get('coordinate_mapping') != 'world_identity'
            or Path(row.get('model_path', '')).resolve() != model.resolve()):
        raise ValueError('saved world scalar export report differs')
    for name in ('frame_id', 'origin_mm', 'pitch_mm', 'dimensions', 'point_count', 'study_tag', 'solution_tag', 'dataset_tag'):
        if row.get(name) != grid[name]: raise ValueError('world scalar grid or solution differs: ' + name)
    witness = row.get('coordinate_witness')
    if not isinstance(witness, Mapping) or not isinstance(witness.get('geometry_length_unit'), str) or not witness['geometry_length_unit']:
        raise ValueError('world coordinate witness geometry unit differs')
    sanity = grid.get('coordinate_sanity_mm')
    if type(sanity) not in (int, float) or not math.isfinite(sanity) or sanity < 0:
        raise ValueError('world coordinate sanity authority missing')
    if witness.get('status') == 'insufficient':
        if witness.get('index') != 0 or witness.get('requested_mm') != [] or witness.get('actual_mm') != []:
            raise ValueError('insufficient coordinate witness differs')
    elif witness.get('status') == 'verified':
        index = witness.get('index')
        requested, actual = witness.get('requested_mm'), witness.get('actual_mm')
        if type(index) is not int or index < 1 or index > grid['point_count'] or not isinstance(requested, list) or not isinstance(actual, list) or len(requested) != 3 or len(actual) != 3:
            raise ValueError('world coordinate witness shape differs')
        offset = index - 1
        nx, ny, _ = grid['dimensions']
        indices = (offset % nx, (offset // nx) % ny, offset // (nx * ny))
        expected = [grid['origin_mm'][i] + grid['pitch_mm'][i] * indices[i] for i in range(3)]
        if not any(value != 0 for value in expected) or any(type(value) not in (int, float) or not math.isfinite(value) for value in requested + actual) or any(abs(requested[i] - expected[i]) > sanity or abs(actual[i] - requested[i]) > sanity for i in range(3)):
            raise ValueError('world coordinate witness differs from frozen grid')
    else:
        raise ValueError('world coordinate witness status differs')
    vacuum = row.get('vacuum_domains')
    expected_vacuum = baseline.get('vacuum_domains')
    if type(vacuum) is int: vacuum = [vacuum]
    if type(expected_vacuum) is int: expected_vacuum = [expected_vacuum]
    if vacuum != expected_vacuum:
        raise ValueError('world scalar vacuum authority differs')
    finite, invalid = row.get('fem_valid'), row.get('invalid_count')
    if any(
        not (
            type(value) is int and value >= 0
            or type(value) is float and math.isfinite(value) and value >= 0 and value.is_integer()
        )
        for value in (finite, invalid)
    ) or finite + invalid != grid['point_count']:
        raise ValueError('world scalar mask accounting differs')
    row['fem_valid'], row['invalid_count'] = int(finite), int(invalid)
    validate_solution_readback(row.get('solution_readback'), study_tag=grid['study_tag'],
                               solution_tag=grid['solution_tag'], dataset_tag=grid['dataset_tag'])
    for name in ('study_tag', 'solution_tag', 'dataset_tag', 'dataset_solution', 'solution_empty', 'solution_dofs', 'solution_count', 'stored_main_solutions'):
        if row['solution_readback'].get(name) != solution_identity.get(name):
            raise ValueError('world scalar stored solution readback differs: ' + name)
