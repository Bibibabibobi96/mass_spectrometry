"""Publish one explicit three-source RF mass-response comparison through the common Store."""
from __future__ import annotations

from contextlib import ExitStack
from functools import partial
from importlib.resources import files
import json
from pathlib import Path

from msplatform.components.rf_multipole.mass_response_comparison import evaluate_response_comparison
from msplatform.contracts.artifact_naming import validate_run_id
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.inputs import resolve_python_module_sources
from msplatform.io.manifest_records import freeze_file
from msplatform.execution.native_source_guard import guard_store_manifests
from msplatform.execution.owner import current_managed_native_store, run_managed_stage
from msplatform.execution.portable_run_inputs import copy_portable_run_inputs
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record, record_path
from msplatform.results.rf_response_comparison import (
    RESPONSE_FILENAME, RESPONSE_REPORT_FILENAME, read_comparison_sources, write_response_samples,
)
from msplatform.visualization.rf_response_comparison import plot_comparison


def _hold_sources(held, manifests):
    for path in manifests:
        record = file_record(path, 'required_evidence')
        held.enter_context(guarded_file_identity(path, expected_bytes=record['bytes'], expected_sha256=record['sha256']))
    selected = read_comparison_sources(*manifests)
    for source in selected['sources'].values():
        for record in source['records']:
            held.enter_context(guarded_file_identity(record_path(record),
                expected_bytes=record['bytes'], expected_sha256=record['sha256']))


def compare_recorded_responses(comsol_manifest: Path, simion_manifest: Path, l1_manifest: Path) -> tuple:
    """Cold-read exact published/portable light records, then evaluate the original science."""
    rows, metrics, _samples = _compare_recorded((comsol_manifest, simion_manifest, l1_manifest))
    return rows, metrics


def _compare_recorded(manifests):
    with ExitStack() as held:
        _hold_sources(held, manifests)
        selected = read_comparison_sources(*manifests)
        rows, metrics = evaluate_response_comparison(**{name: selected[name] for name in (
            'responses', 'baseline', 'mode', 'source_metrics', 'comsol_source_particles', 'simion_source_particles')})
        return rows, metrics, selected['responses']


def _action(session, *, records, source_assets, package, limits):
    current_managed_native_store()['required_source_assets'].update(source_assets)
    implementations = resolve_python_module_sources((__name__,
        'msplatform.results.rf_response_comparison', 'msplatform.results.rf_mass_filter_response',
        'msplatform.components.rf_multipole.mass_response_comparison',
        'msplatform.visualization.rf_response_comparison', 'msplatform.execution.portable_run_inputs',
        'msplatform.io.manifest_records',
        'msplatform.components.rf_multipole.mass_filter_reference', 'msplatform.analysis.mass_response'))
    code = [*implementations.values(), package/'execution/resources/run_artifact_support.ps1',
        package/'execution/resources/analysis_run_lifecycle.ps1']
    with ExitStack() as held:
        for path in code:
            record = file_record(path, 'required_evidence')
            held.enter_context(guarded_file_identity(path, expected_bytes=record['bytes'], expected_sha256=record['sha256']))
        directory = session.input_dir/'implementation'
        directory.mkdir()
        for index, path in enumerate(code):
            record = freeze_file(path, directory/f'{index:03d}_{path.name}', retention_role='required_evidence')
            session.add_input(f'executed_implementation_{index:03d}', record)
        admitted = read_comparison_sources(*(record_path(record) for record in records))['sources']
        specs = [dict(name=solver.lower(), manifest=record, required_inputs=list(admitted[solver]['input_names']),
            required_outputs=admitted[solver]['output_names'], bundle_metadata_input_role='')
            for solver, record in zip(('COMSOL', 'SIMION', 'L1'), records)]
        closures = copy_portable_run_inputs(session, specs, package=package, limits=limits)
        manifests = [Path(closures[name]['manifest']) for name in ('comsol', 'simion', 'l1')]
        _paired_rows, metrics, responses = _compare_recorded(manifests)
        config = json.loads(session.run_config.read_text(encoding='utf-8-sig'))
        config.update(schema_version=2, role='rf_quadrupole_mass_filter_response_comparison_run_config',
            parameters={name+'_run_id': json.loads(path.read_text(encoding='utf-8-sig'))['run_id']
                        for name, path in zip(('comsol', 'simion', 'l1'), manifests)})
        write_json_atomic(session.run_config, config)
        comparison, report, figure = [session.declare_file(session.result_dir/name, 'required_evidence')
            for name in (RESPONSE_FILENAME, RESPONSE_REPORT_FILENAME,
                         'mass-response__l0-l1-simion-comsol.png')]
        product = write_response_samples(comparison, responses)
        analyses = metrics['sampled_response_analysis']
        scalar_analyses = {solver: {key: value for key, value in analysis.items()
            if key not in ('mass_samples_Th', 'transmission_fraction_samples')} for solver, analysis in analyses.items()}
        write_json_atomic(report, dict(metrics, schema_version=2, sampled_response_analysis=scalar_analyses,
                                       response_product=product))
        plot_comparison(figure, analyses,
            (metrics['theory']['low_mass_Th'], metrics['theory']['high_mass_Th']))
        summary = dict(schema_version=2, role='rf_quadrupole_mass_filter_response_comparison_summary',
            status='success', execution_status='success', decision_status=metrics['decision_status'],
            mode='mass_filter_reference', comparison='results/'+comparison.name, metrics='results/'+report.name,
            figure='results/'+figure.name, claim_limit=metrics['claim_limit'])
        return dict(status='success', summary=summary, output_paths=[comparison, report, figure],
            required_output_paths=[comparison, report, figure], retention_preserve_paths=[], manifest_extra_fields={})


def run_response_comparison(comsol_manifest: Path, simion_manifest: Path, l1_manifest: Path, *,
                            context, artifact_store, run_id):
    """Compare three explicit published sources; no native solve or private controller."""
    validate_run_id(run_id)
    manifests = (comsol_manifest, simion_manifest, l1_manifest)
    if not all(isinstance(path, Path) and path.name == 'run_manifest.json' for path in manifests):
        raise TypeError('RF response comparison requires three explicit run_manifest.json Paths')
    records = [file_record(path.resolve(strict=True), 'required_evidence') for path in manifests]
    package = Path(str(files('msplatform'))).resolve()
    stage, policy = read_stage_policy(context, 'rf_mass_response_comparison')
    with guard_store_manifests(artifact_store, records) as assets, ExitStack() as held:
        _hold_sources(held, manifests)
        return run_managed_stage(context, artifact_store=artifact_store, run_id=run_id,
            descriptor=dict(project='rf_multipole_ion_optics', mode='mass_filter_reference', software=['Python 3.11', 'PowerShell 7']),
            payload=dict(calculation='rf_mass_response_comparison', source_manifests=records),
            committed_new_bytes=stage['limits']['transient_run_directory_bytes'], commitment_inputs=[policy],
            retention=stage['artifact_retention'], expected_operation_ids=('portable-source-records',), operation_dependencies={},
            action=partial(_action, records=records, source_assets=assets, package=package, limits=stage['limits']),
            action_record=file_record(Path(__file__).resolve(), 'required_evidence'), completion_api=no_particle_batch_completion_api)
