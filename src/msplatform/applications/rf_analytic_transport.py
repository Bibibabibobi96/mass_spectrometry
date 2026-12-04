"""Distinct ideal L1 and measured-screen L2 RF calculations through the common Store owner."""
from __future__ import annotations

from contextlib import ExitStack, nullcontext
from functools import partial
from importlib.resources import files
import json
from pathlib import Path
from typing import Any, Mapping

from msplatform.analysis.analyze_round_rod_screen import analyze
from msplatform.components.rf_multipole import family_contract, ideal_transport
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.artifact_naming import validate_run_id
from msplatform.execution.context import ExecutionContext
from msplatform.execution.inputs import resolve_python_module_sources
from msplatform.io.manifest_records import freeze_file
from msplatform.execution.native_source_guard import guard_store_manifests
from msplatform.execution.owner import current_managed_native_store, run_managed_stage, standalone_native_store
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.execution.retention import classify_file
from msplatform.inputs.rf_design import resolve_design_profile
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record, record_path, validate_file_record, verify_record
from msplatform.results import rf_analytic_transport as product
from msplatform.results import rf_round_rod_screen as screen
from msplatform.visualization.rf_analytic_transport import write_figure


def _selection(design_profile_id: str) -> dict:
    provider = Path(str(files('msplatform'))).resolve()
    selection = resolve_design_profile(provider.parent, 'rf_multipole_ion_optics', design_profile_id)
    variant = selection['profile']['structural_variant_id']
    if variant not in {'hexapole', 'octupole'} or design_profile_id != f'{variant}_no_acceleration_full_length':
        raise ValueError('L1/L2 transport only supports the registered hexapole/octupole no-acceleration baseline designs')
    return selection


def _freeze(session, name: str, source: Path, relative: str) -> Path:
    target = session.declare_file(session.input_dir / relative, 'required_evidence')
    target.parent.mkdir(parents=True, exist_ok=True)
    freeze_file(source, target)
    session.add_input(name, file_record(target, 'required_evidence'))
    return target


def _action(session, *, selection: dict, implementation: Mapping[str, Path],
            source: tuple | None = None) -> dict:
    resolved = selection['resolved_design']
    for name, path in implementation.items():
        _freeze(session, name, path, 'implementation/' + name.replace('.', '/') + '.py')
    # Freeze the selected author inputs as well as the actual resolved projection.
    for name, path in selection['paths'].items():
        if isinstance(path, Path):
            _freeze(session, 'author_' + name, path, 'author/' + name + path.suffix)
    contract = family_contract.l1_l2_transport_contract_from_resolved_design(resolved)
    mode = 'round_rod_no_collision' if source is not None else 'transport_no_collision'
    component = selection['project_root']
    variant = selection['profile']['structural_variant_id']
    _freeze(session, 'mode', component / f'config/modes/{variant}_{mode}.json', mode + '.json')
    for name, document in (
        ('resolved_design', resolved),
        ('family_operating_contract', family_contract.operating_contract_document(
            family_contract.from_high_order_resolved_design(resolved))),
    ):
        path = session.declare_file(session.input_dir / (name + '.json'), 'required_evidence')
        write_json_atomic(path, document)
        session.add_input(name, file_record(path, 'required_evidence'))
    if source is None:
        metrics, rows = ideal_transport.evaluate_contract(contract)
        filename = 'ideal_transport_metrics.json'
        summary = dict(project_id=contract['project_id'],
            rf_transmission=metrics['cases']['rf_on']['transmission_fraction'],
            zero_rf_transmission=metrics['cases']['zero_rf_control']['transmission_fraction'],
            result='results/' + filename)
    else:
        source_dir, initial_manifest = source
        frozen = {}
        for name, relative in (
            ('field_screen_manifest', 'run_manifest.json'),
            ('field_screen_design', 'inputs/multipole_resolved_design.json'),
            ('field_screen_contract', 'inputs/round_rod_field_screen.json'),
            ('field_screen_samples', 'results/round_rod_potential_samples.csv'),
        ):
            frozen[name] = _freeze(session, name, source_dir / relative, 'source/' + Path(relative).name)
        screen._verify_frozen_source(frozen, source_dir, initial_manifest)
        frozen_contract = json.loads(frozen['field_screen_contract'].read_text(encoding='utf-8-sig'))
        import csv
        with frozen['field_screen_samples'].open(newline='', encoding='utf-8-sig') as stream:
            frozen_rows = screen._validated_selected_samples(list(csv.DictReader(stream)), frozen_contract, resolved)
        metrics, rows = ideal_transport.evaluate_round_rod_contract(contract,
            analyze(frozen_rows, frozen_contract), resolved,
            minimum_adjacent_gap_mm=float(frozen_contract['selection']['minimum_adjacent_surface_gap_mm']))
        filename = 'round_rod_transport_metrics.json'
        summary = dict(project_id=contract['project_id'], source_field_screen_run_id=source_dir.name,
            selected_rod_radius_ratio=metrics['selected_geometry']['rod_radius_ratio'],
            rf_transmission=metrics['cases']['round_rod_rf_on']['transmission_fraction'],
            zero_rf_transmission=metrics['cases']['zero_rf_control']['transmission_fraction'])
    outputs = [session.declare_file(session.result_dir / name, 'required_evidence')
               for name in (filename, 'particle_events.parquet', 'transport_comparison.png')]
    events_product = product.write_results(metrics, rows, session.result_dir, filename)
    summary['particle_events'] = 'results/particle_events.parquet'
    summary['particle_events_product'] = events_product
    write_figure(metrics, rows, outputs[2])
    return dict(status='success' if metrics['status'] == 'PASS' else 'failed', summary=summary,
        output_paths=list(map(str, outputs)), required_output_paths=list(map(str, outputs)),
        retention_preserve_paths=[], manifest_extra_fields={})


def _run(*, selection: dict, context: ExecutionContext, run_id: str, committed_new_bytes: int,
         artifact_store, source_record: Mapping[str, Any] | None = None) -> dict:
    validate_run_id(run_id)
    mode = 'round_rod_no_collision' if source_record is not None else 'transport_no_collision'
    implementations = resolve_python_module_sources([
        __name__, ideal_transport.__name__, family_contract.__name__, product.__name__,
        'msplatform.visualization.rf_analytic_transport',
        *([screen.__name__, 'msplatform.analysis.analyze_round_rod_screen'] if source_record is not None else []),
    ])
    scope = current_managed_native_store()
    store = artifact_store if artifact_store is not None else (scope['store'] if scope else None)
    if store is None or (scope is not None and scope['store'] is not store):
        raise ValueError('RF analytic transport requires the current explicit ArtifactStore')
    with ExitStack() as guards:
        required_assets = ()
        source = None
        if source_record is not None:
            record = validate_file_record(source_record, 'field-screen source manifest')
            if not Path(record['path']).is_absolute():
                raise ValueError('field-screen manifest record must be absolute')
            verify_record('field-screen source manifest', record)
            required_assets = guards.enter_context(guard_store_manifests(store, [record]))
            verify_record('protected field-screen source manifest', record)
            source_dir, _, _ = screen.load_source(record_path(record),
                expected_design=selection['resolved_design'], retention_classifier=classify_file)
            initial = json.loads(record_path(record).read_text(encoding='utf-8-sig'))
            source = (source_dir, initial)
        inputs = [file_record(path, 'required_evidence') for path in implementations.values()]
        inputs += [file_record(path, 'required_evidence') for path in selection['paths'].values() if isinstance(path, Path)]
        for record in inputs:
            guards.enter_context(guarded_file_identity(record_path(record),
                expected_bytes=record['bytes'], expected_sha256=record['sha256']))
        if _selection(selection['profile']['design_profile_id'])['resolved_design'] != selection['resolved_design']:
            raise ValueError('RF analytic design changed during input admission')
        if scope is not None and scope['retain_source_assets']:
            scope['required_source_assets'].update(required_assets)
        active = standalone_native_store(store, task_key='rf-analytic:' + run_id,
            budget=committed_new_bytes, required_assets=required_assets) if scope is None else nullcontext()
        with active:
            return run_managed_stage(context, artifact_store=store,
                descriptor=dict(project='rf_multipole_ion_optics', mode=mode, software=['Python 3.11']),
                run_id=run_id, payload=dict(design_profile_id=selection['profile']['design_profile_id'],
                    model_level='L2' if source else 'L1'), committed_new_bytes=committed_new_bytes,
                commitment_inputs=inputs + ([dict(source_record)] if source_record is not None else []),
                retention=dict(policy_version=1, **{'class': 'compact'}, reason=None),
                source_references=[dict(manifest_record=dict(source_record))] if source_record is not None else [],
                expected_operation_ids=(), operation_dependencies={}, action=partial(_action,
                    selection=selection, implementation=implementations, source=source),
                action_record=file_record(Path(__file__), 'required_evidence'),
                completion_api=no_particle_batch_completion_api)


def run_ideal_transport(*, design_profile_id: str, context: ExecutionContext, run_id: str,
                        committed_new_bytes: int, artifact_store=None) -> dict:
    """Evaluate the selected governed ideal finite-length L1 design; no native solver."""
    return _run(selection=_selection(design_profile_id), context=context, run_id=run_id,
                committed_new_bytes=committed_new_bytes, artifact_store=artifact_store)


def run_round_rod_transport(*, design_profile_id: str, field_screen_manifest: Mapping[str, Any],
                            context: ExecutionContext, run_id: str, committed_new_bytes: int,
                            artifact_store=None) -> dict:
    """Evaluate L2 against one explicit successful measured field-screen manifest."""
    return _run(selection=_selection(design_profile_id), source_record=field_screen_manifest,
                context=context, run_id=run_id, committed_new_bytes=committed_new_bytes,
                artifact_store=artifact_store)
