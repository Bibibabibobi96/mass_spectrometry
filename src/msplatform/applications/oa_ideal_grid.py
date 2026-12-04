"""Publish the native ideal-grid check from one current protected OA/TOF runtime."""
from __future__ import annotations
from contextlib import ExitStack
from functools import partial
import json
from pathlib import Path
import shutil

from msplatform.adapters.simion import oa_ideal_grid as native
from msplatform.applications.pa_family_store import validate_ready_pa_publication
from msplatform.execution.artifact_naming import validate_run_id
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.context import ExecutionContext
from msplatform.execution.native_source_guard import guard_native_source, store_manifest_asset
from msplatform.execution.owner import run_managed_stage, standalone_native_store
from msplatform.execution.retention import classify_file
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record
from msplatform.results.oa_two_zone_runtime import read_two_zone_runtime

PROJECT = 'single_reflection_oa_tof_mass_analyzer'
MODE = 'native_ideal_grid_smoke'

def _json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _write_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def _declare_tree(session, root: Path) -> list[Path]:
    paths = sorted(path for path in root.rglob("*") if path.is_file()) if root.exists() else []
    for path in paths:
        if str(path.resolve()) not in session.file_roles:
            session.declare_file(path, classify_file(path))
    return paths


def _freeze(session, source: Path, name: str) -> Path:
    destination = session.declare_file(session.input_dir / name, "required_evidence")
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, destination)
    original, copied = file_record(source, "required_evidence"), file_record(destination, "required_evidence")
    if any(original[key] != copied[key] for key in ("bytes", "sha256")):
        raise ValueError("frozen geometry-smoke input differs: " + name)
    session.add_input(name, copied)
    return destination



def _action(session, *, source, simion_executable: Path, limits: dict) -> dict:
    progress = {'stage': 'source_freeze'}
    try:
        input_paths = {}
        for name in ('resolved_contract', 'baseline', 'component_pa_plan', 'source', 'source_validation'):
            input_paths[name] = _freeze(session, source.source.data_path(name), name + source.source.data_path(name).suffix)
        for name, record in source.text_files.items():
            input_paths[name] = _freeze(session, Path(record['path']), 'source_text/' + name)
        for name, record in source.template_files.items():
            frozen = _freeze(session, Path(record['path']), 'template/' + name)
            if name == 'oa_layout.iob':
                input_paths['template_iob'] = frozen
        output = session.run_dir / 'simion'
        output.mkdir(parents=True, exist_ok=True)
        resolved_output = session.declare_file(output / 'oatof_resolved.lua', 'required_evidence')
        shutil.copyfile(input_paths['oatof_resolved.lua'], resolved_output)
        # Only the two unchanged fractional ground families are inherited.
        # Accelerator/reflectron are built and audited by the seven native operations.
        for relative, record in source.runtime_files.items():
            if Path(relative).name.startswith(('flight_tube_ground.pa', 'detector_ground.pa')):
                destination = session.declare_file(output / relative, 'solver_native_binary')
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(record['path'], destination)
                copied = file_record(destination)
                if any(copied[key] != record[key] for key in ('bytes', 'sha256')):
                    raise ValueError('current ground PA changed while copying')
        session.add_input('source_evaluation_manifest', dict(source.source.reference['manifest'], retention_role='required_evidence'))
        facts = native.execute_grid_check(session, contract=source.contract, input_paths=input_paths,
            input_records=source.source.data_records, simion_executable=simion_executable, limits=limits,
            progress=progress)
        progress['stage'] = 'terminal_publication'
        summary_value = dict(schema_version=2, role='oa_tof_native_ideal_grid_smoke_summary', status='success',
            threshold_result_eligible=True, ideal_grid_model='simion_one_row_zero_width_native_transmission',
            accelerator_electrodes=facts['accelerator_electrodes'], reflectron_electrodes=facts['reflectron_electrodes'],
            raw_pa_row_receipt='native_ideal_grid_raw_pa_receipt.json',
            native_crossing_receipt='native_ideal_grid_crossing_receipt.json',
            stage_timing_receipt='native_ideal_grid_stage_timing_receipt.json',
            geometry_alignment_receipt='native_ideal_grid_geometry_alignment_receipt.json',
            source_evaluation=source.source.reference)
        summary = session.declare_file(session.artifact_run_dir / 'summary.json', 'required_evidence')
        _write_json(summary, summary_value)
        config = _json(session.run_config)
        config['inputs'].update(resolved_geometry=str(input_paths['resolved_contract']), baseline=str(input_paths['baseline']))
        config.update(output_dir=str(output), actual_cells_mm=facts['actual_cells_mm'],
                      pa_resource_budget=facts['pa_resource_budget'], source_evaluation=source.source.reference)
        _write_json(session.run_config, config)
        outputs = [*_declare_tree(session, output), *_declare_tree(session, session.result_dir),
                   *_declare_tree(session, session.log_dir), summary]
        required = [summary, *facts['receipts'], facts['crossing_log'], facts['crossing_error'],
                    *[path for path in outputs if path.suffix == '.log']]
        return dict(status='success', summary=summary_value,
            output_paths=list(map(str, dict.fromkeys(outputs))),
            required_output_paths=list(map(str, dict.fromkeys(required))), retention_preserve_paths=[],
            manifest_extra_fields={'threshold_result_eligible': True})
    except BaseException as failure:
        summary = session.artifact_run_dir / 'summary.json'
        _write_json(summary, dict(schema_version=2, role='oa_tof_native_ideal_grid_smoke_summary',
            status='failed', failure_class='native_ideal_grid_smoke_failed', failure_stage=progress['stage'],
            failure_reason=str(failure), threshold_result_eligible=False))
        outputs = [summary]
        for root in (session.run_dir / 'simion', session.result_dir, session.log_dir):
            outputs.extend(_declare_tree(session, root))
        failure.failure_output_paths = outputs
        raise


def check_native_ideal_grid(request, *, context: ExecutionContext, artifact_store,
                            run_id: str, committed_new_bytes: int) -> dict:
    """Use the common Store owner; never accept Formal or a bare runtime directory."""
    if type(committed_new_bytes) is not int or committed_new_bytes <= 0:
        raise ValueError('native ideal-grid check requires a positive Store budget')
    validate_run_id(run_id)
    simion_executable = context.tools['simion'].resolve(strict=True)
    stage, policy = read_stage_policy(context, MODE, required_roles=('required_evidence',))
    source_assets = set()
    with ExitStack() as guards:
        guards.enter_context(guard_native_source(request.evaluation_reference,
            expected_kind='oa_two_zone_simion_evaluation', expected_artifact_root=artifact_store.root,
            artifact_store=artifact_store, asset_ids=source_assets))
        source = read_two_zone_runtime(request.evaluation_reference,
            ready_family_validator=partial(validate_ready_pa_publication, artifact_store, guards))
        if store_manifest_asset(artifact_store, source.source.manifest_location) is None:
            raise ValueError('native ideal-grid source must be a current evaluation in the selected ArtifactStore')
        if file_record(simion_executable)['sha256'].upper() != source.receipt['simion_executable_sha256'].upper():
            raise ValueError('native ideal-grid executable differs from its current source runtime')
        native.compile_grid_check(source.contract, source.source.data_records['component_pa_plan'])
        for record in source.records.values():
            guards.enter_context(guarded_file_identity(Path(record['path']), expected_bytes=record['bytes'],
                                                       expected_sha256=record['sha256']))
        with standalone_native_store(artifact_store, task_key='oa-ideal-grid:' + run_id,
                budget=committed_new_bytes, required_assets=tuple(sorted(source_assets))) as scope:
            result = run_managed_stage(context, artifact_store=artifact_store,
                descriptor=dict(project=PROJECT, mode=MODE, software=['SIMION 2020', 'Python 3.11']),
                run_id=run_id, payload=dict(source_evaluation=request.evaluation_reference),
                committed_new_bytes=committed_new_bytes,
                commitment_inputs=[policy, source.source.reference['manifest'], *source.records.values()],
                retention=stage['artifact_retention'], expected_operation_ids=native.OPERATIONS,
                operation_dependencies={'accelerator_family_validation': ['accelerator_build'],
                    'reflectron_family_validation': ['reflectron_build'],
                    'raw_pa_audit': ['accelerator_family_validation', 'reflectron_family_validation'],
                    'iob_build': ['raw_pa_audit'], 'single_particle_fly': ['iob_build']},
                action=partial(_action, source=source, simion_executable=simion_executable, limits=stage['limits']),
                action_record=file_record(Path(__file__).resolve(), 'required_evidence'),
                completion_api=no_particle_batch_completion_api, use_short_execution_path=True)
            scope['reported_status'] = result['status']
    return dict(run_directory=result['run_directory'], store_run_id=scope['parent_run_id'],
                store_run_path=scope['published_path'], store_stage_asset_id=scope['produced'][-1])
