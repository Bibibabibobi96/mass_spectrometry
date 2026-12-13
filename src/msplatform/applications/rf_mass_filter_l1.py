"""Own current ideal RF L1 scan and explicit sealed-data analysis through shared Store stages."""
from __future__ import annotations
from pathlib import Path
import json
from typing import TYPE_CHECKING, Any

from msplatform.io.strict_json import load_json_object
from msplatform.components.rf_multipole.mass_filter_l1 import validate_l1_contract, evaluate_response
from msplatform.analysis.mass_response import export_response_figure as export_sampled_response_figure
from msplatform.results.rf_mass_filter_response import read_response_samples, response_reference, compact_metrics
from msplatform.inputs import rf_mass_filter_l1 as request_contract

if TYPE_CHECKING:
    from msplatform.execution.context import ExecutionContext
    from msplatform.execution.run_session import RunSession


def export_response_figure(
    path: Path, rows: list[dict[str, float | int]], metrics: dict[str, Any]
) -> None:
    """Export the L1 response as an accessible report-profile PNG."""
    low, high = metrics["theory_passband_Th"]
    export_sampled_response_figure(
        path, rows, (low, high), "Finite-length L1", metrics["sampled_response_analysis"],
    )


def analyze_response_file(
    response_path: Path, baseline_path: Path, mode_path: Path, source_path: Path,
    metrics_path: Path, figure_path: Path,
) -> dict[str, Any]:
    """Analyze the typed L1 checkpoint; the scalar JSON and figure share its result."""
    baseline, mode, source = (load_json_object(path) for path in (baseline_path, mode_path, source_path))
    derived = validate_l1_contract(baseline, mode, source)
    rows = read_response_samples(response_path, solver='L1')
    screen = mode["functional_screen"]
    if [float(row["mass_Th"]) for row in rows] != derived["masses_Th"].tolist():
        raise ValueError("L1 response mass grid differs from its frozen mode")
    expected_count = int(screen["particle_count"])
    if any(int(row["particles"]) != expected_count for row in rows):
        raise ValueError("L1 response particle count differs from its frozen mode")
    if any(float(row["transmission_fraction"]) != int(row["transmitted"]) / expected_count for row in rows):
        raise ValueError("L1 response fraction differs from transmitted/particles")
    metrics = evaluate_response(rows, derived, mode)
    metrics.update({
        "schema_version": 1, "role": "quadrupole_mass_filter_l1_metrics", "model_level": "L1",
        "particle_count_per_mass": int(screen["particle_count"]),
        "random_seed": int(screen["random_seed"]),
        "calibration_mass_Th": float(derived["calibration_mass_Th"]),
        "claim_limit": "Finite-length ideal-field functional screen only; no fringe field or solver qualification.",
    })
    report = compact_metrics(metrics, response_reference(response_path, solver='L1'), rows)
    metrics_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    export_response_figure(figure_path, rows, metrics)
    return report


def _source_package_root() -> Path:
    """Return this selected canonical provider, without searching a checkout."""
    from importlib.resources import files
    return Path(str(files('msplatform'))).resolve()


def _checkpoint(session: RunSession, stage: str) -> None:
    from msplatform.execution.recorded_file_removal import write_json_atomic
    config = load_json_object(session.run_config)
    config['parameters']['lifecycle_stage'] = stage
    write_json_atomic(session.run_config, config)


def _prepare_frozen_request(session: RunSession, scientific_records: dict) -> tuple[Path, list[dict]]:
    """Freeze one provider and bind both worker actions before starting either."""
    from msplatform.execution.inputs import enumerate_python_sources, freeze_python_package
    from msplatform.components.registry import provider_descriptor
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.io.manifest_records import file_record
    provider = _source_package_root()
    source_root = provider.parent
    # The selected RF provider declares its component package closure; the
    # existing enumerator owns path validation and resource selection.
    component_roots, component_modules = [], []
    for name in provider_descriptor('rf_multipole').source_closure:
        relative = name.replace('.', '/')
        if (source_root / relative).is_dir():
            component_roots.append(relative)
        else:
            component_modules.append(relative + '.py')
    selected = enumerate_python_sources(source_root, package_roots=[
        'msplatform/analysis', 'msplatform/contracts', 'msplatform/execution', 'msplatform/io',
        'msplatform/particle_release', *component_roots,
    ], module_paths=[*component_modules, 'msplatform/components/catalog.py', 'msplatform/components/model.py',
                     'msplatform/components/registry.py', 'msplatform/results/rf_mass_filter_response.py',
                     'msplatform/results/artifacts.py', 'msplatform/applications/operations.py',
                     'msplatform/inputs/rf_mass_filter_l1.py',
                     'msplatform/compute/rf_mass_filter_l1.py', 'msplatform/applications/rf_mass_filter_l1.py',
                     'msplatform/applications/_rf_mass_filter_l1_worker.py'],
        provider_root=provider.name, resource_suffixes=('.json', '.ps1', '.lua', '.m', '.gem', '.iob'),
        require_python_source=True)
    code_root = session.input_dir / 'analysis_code'
    package = freeze_python_package(source_root, code_root, relative_paths=selected)
    code_records = []
    def package_inputs():
        for index, entry in enumerate(package['files']):
            path = session.declare_file(Path(entry['path']), 'required_evidence')
            record = dict(path=str(path), exists=True, bytes=path.stat().st_size,
                          sha256=entry['sha256'], retention_role='required_evidence')
            yield f'analysis_code_{index:04d}', record
            code_records.append(record)
    session.add_inputs(package_inputs())
    package_path = session.declare_file(session.input_dir / 'analysis_package.json', 'required_evidence')
    write_json_atomic(package_path, dict(schema_version=3, role='rf_mass_filter_l1_frozen_package',
        package=package, provider=str(provider)))
    package_record = file_record(package_path, 'required_evidence')
    session.add_input('analysis_package', package_record)
    executor = code_root / provider.name / 'execution/resources/frozen_python_package.ps1'
    executor_record = next(row for row in code_records if Path(row['path']) == executor.resolve())
    frozen = {name: record['path'] for name, record in scientific_records.items()}
    response = session.result_dir / 'mass-response__finite-length.parquet'
    metrics = session.result_dir / 'mass-filter__functional-metrics.json'
    figure = session.result_dir / 'mass-response__passband.png'
    shared = ['--baseline', frozen['baseline'], '--mode', frozen['mode'], '--source', frozen['source']]
    stages = {
        'prepare': dict(arguments=['--help'], probe_only=True),
        'simulation': dict(arguments=[*shared, '--resolved-design', frozen['resolved_design'],
                                      '--simulate-response', str(response)], probe_only=False),
        'analysis': dict(arguments=[*shared, '--analyze-response', str(response),
                                   '--analysis-metrics', str(metrics), '--analysis-figure', str(figure)], probe_only=False),
    }
    for name, stage in stages.items():
        stage['execution_receipt'] = str(session.result_dir / f'{name}_execution.json')
        stage['module_stdout'] = str(session.log_dir / f'{name}_module.stdout.log')
        session.declare_file(stage['module_stdout'], 'required_evidence')
        session.declare_file(stage['execution_receipt'], 'required_evidence')
    request_path = session.declare_file(session.input_dir / 'analysis_request.json', 'required_evidence')
    write_json_atomic(request_path, dict(schema_version=3, role='rf_mass_filter_l1_frozen_request',
        python=str(session.context.python_executable), package_receipt=package_record, executor=executor_record,
        scientific_inputs=scientific_records, module='msplatform.applications._rf_mass_filter_l1_worker',
        required_modules=['msplatform.applications._rf_mass_filter_l1_worker',
                          'msplatform.applications.rf_mass_filter_l1', 'msplatform.components.rf_multipole.mass_filter_l1',
                          'msplatform.components.rf_multipole.finite_length_transport',
                          'msplatform.components.rf_multipole.mass_filter_theory',
                          'msplatform.analysis.mass_response', 'msplatform.analysis.peak_metrics',
                          'msplatform.results.rf_mass_filter_response'],
        distribution_names=['numpy', 'scipy', 'matplotlib', 'pyarrow'], forbidden_roots=[str(provider)], stages=stages))
    request_record = file_record(request_path, 'required_evidence')
    session.add_input('analysis_request', request_record)
    for path in (response, metrics, figure):
        session.declare_file(path, 'required_evidence')
    config = load_json_object(session.run_config)
    config['frozen_python_analysis'] = dict(package=package, request_schema_version=3)
    config.setdefault('parameters', {})['frozen_request_schema_version'] = 3
    write_json_atomic(session.run_config, config)
    return request_path, [*code_records, package_record, request_record, *scientific_records.values()]


_FROZEN_STAGE_COMMAND = r'''
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$OutputEncoding=[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
$request=Get-Content -LiteralPath $env:RF_MASS_RESPONSE_REQUEST -Raw -Encoding UTF8|ConvertFrom-Json
if($request.schema_version-ne3-or$request.role-cne'rf_mass_filter_l1_frozen_request'){throw 'Unsupported frozen L1 request'}
$stage=$request.stages.($env:RF_MASS_RESPONSE_STAGE)
$packageDocument=Get-Content -LiteralPath $request.package_receipt.path -Raw -Encoding UTF8|ConvertFrom-Json
if($packageDocument.schema_version-ne3-or$packageDocument.role-cne'rf_mass_filter_l1_frozen_package'){throw 'Unsupported frozen L1 package'}
. $request.executor.path
try {
    $execution=Invoke-IsolatedFrozenPythonModule -Python $request.python -Package $packageDocument.package `
        -Module $request.module -Arguments @($stage.arguments) -DistributionNames @($request.distribution_names) `
        -RequiredModuleNames @($request.required_modules) -ForbiddenRoots @($request.forbidden_roots) `
        -StdoutPath $stage.module_stdout -ProbeOnly:([bool]$stage.probe_only)
    @{schema_version=3;role='rf_mass_filter_l1_execution_receipt';stage=$env:RF_MASS_RESPONSE_STAGE;
      status='success';request_sha256=(Get-FileHash -LiteralPath $env:RF_MASS_RESPONSE_REQUEST -Algorithm SHA256).Hash;
      package_sha256=(Get-FileHash -LiteralPath $request.package_receipt.path -Algorithm SHA256).Hash;
      environment=$execution}|ConvertTo-Json -Depth 32|Set-Content -LiteralPath $stage.execution_receipt -Encoding utf8NoBOM
} catch {
    $primary=$_
    try {
        @{schema_version=3;role='rf_mass_filter_l1_execution_receipt';stage=$env:RF_MASS_RESPONSE_STAGE;
          status='failed';error=@{type=$primary.Exception.GetType().FullName;message=$primary.Exception.Message;
            module_exit_code=$primary.Exception.Data['exit_code']}}|ConvertTo-Json -Depth 12|
              Set-Content -LiteralPath $stage.execution_receipt -Encoding utf8NoBOM
    } catch {$primary.Exception.Data['receipt_write_error']=$_.Exception.Message}
    throw $primary
}
'''



def _invoke_frozen_stage(session: RunSession, request_path: Path, stage: str, guards: list[dict], limits: dict) -> dict:
    """Use the existing managed process family and sole selected module executor."""
    from msplatform.io.manifest_records import verify_record
    for index, record in enumerate(guards):
        try:
            verify_record(f'L1 frozen input {index}', record)
        except AssertionError as error:
            # Preserve the existing workflow's runtime missing/hash diagnostic;
            # the neutral verifier remains the chained original identity fact.
            if not Path(record['path']).is_file():
                raise RuntimeError(f"Frozen Python dependency is missing: {record['path']}") from error
            raise RuntimeError(f"Frozen Python dependency hash differs: {record['path']}") from error
    session.run_process(stage, executable=session.context.powershell_executable,
        arguments=['-NoProfile', '-NonInteractive', '-Command', _FROZEN_STAGE_COMMAND],
        role='GATE', stage='rf_mass_filter_l1', limits=limits,
        environment=dict(RF_MASS_RESPONSE_REQUEST=str(request_path), RF_MASS_RESPONSE_STAGE=stage),
        immutable_input_records=guards)
    request = load_json_object(request_path)
    receipt = load_json_object(Path(request['stages'][stage]['execution_receipt']))
    from msplatform.io.manifest_records import file_record
    if (receipt.get('schema_version') != 3 or receipt.get('role') != 'rf_mass_filter_l1_execution_receipt'
            or receipt.get('status') != 'success' or receipt.get('stage') != stage
            or receipt.get('request_sha256', '').upper() != file_record(request_path)['sha256']
            or receipt.get('package_sha256', '').upper() != request['package_receipt']['sha256']):
        raise ValueError('Frozen L1 execution receipt differs from its immutable request/package')
    return receipt


def _run_action(session: RunSession, *, requested: dict, original_records: dict, stage: dict) -> dict:
    from msplatform.io.manifest_records import freeze_file
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.io.manifest_records import file_record, verify_record
    stage_name = 'input_freezing'
    try:
        _checkpoint(session, stage_name)
        frozen = {}
        filenames = dict(baseline='baseline.json', resolved_design='resolved_design_mass_filter.json',
                         mode='mass_filter_reference.json', source='official_particle_source.json')
        for name, source in requested.items():
            verify_record(f'L1 requested {name}', original_records[name])
            target = session.declare_file(session.input_dir / filenames[name], 'required_evidence')
            record = freeze_file(source, target)
            if record['sha256'] != original_records[name]['sha256']:
                raise ValueError('Requested L1 scientific input changed before freezing: ' + name)
            frozen[name] = dict(record, retention_role='required_evidence')
            session.add_input(name, frozen[name])
        validate_l1_contract(*(load_json_object(Path(frozen[name]['path'])) for name in ('baseline', 'mode', 'source')))
        stage_name = 'analysis_preparation'
        _checkpoint(session, stage_name)
        request, guards = _prepare_frozen_request(session, frozen)
        prepared = _invoke_frozen_stage(session, request, 'prepare', guards, stage['limits'])
        config = load_json_object(session.run_config)
        config['frozen_python_analysis']['environment'] = prepared['environment']
        write_json_atomic(session.run_config, config)
        stage_name = 'simulation'
        _checkpoint(session, stage_name)
        simulation = _invoke_frozen_stage(session, request, 'simulation', guards, stage['limits'])
        stage_name = 'analysis_execution'
        _checkpoint(session, stage_name)
        response = session.result_dir / 'mass-response__finite-length.parquet'
        original_response = file_record(response, 'required_evidence')
        verify_record('L1 original response', original_response)
        session.add_input('response_for_analysis', original_response)
        analysis = _invoke_frozen_stage(session, request, 'analysis', [*guards, original_response], stage['limits'])
        metrics = load_json_object(session.result_dir / 'mass-filter__functional-metrics.json')
        config = load_json_object(session.run_config)
        config['frozen_python_analysis'].update(environment=analysis['environment'], producer_environment=simulation['environment'])
        write_json_atomic(session.run_config, config)
        stage_name = 'publication'
        _checkpoint(session, stage_name)
        _checkpoint(session, 'complete')
        outputs = [response, session.result_dir / 'mass-filter__functional-metrics.json',
                   session.result_dir / 'mass-response__passband.png',
                   *(session.result_dir / f'{name}_execution.json' for name in ('prepare', 'simulation', 'analysis')),
                   *(session.log_dir / f'{name}_module.stdout.log' for name in ('simulation', 'analysis'))]
        return dict(status='success' if metrics['status'] == 'PASS' else 'failed',
            summary=dict(schema_version=1, role='quadrupole_mass_filter_l1_run_summary',
                functional_gate=metrics['status'], model_level='L1', result='results/mass-filter__functional-metrics.json',
                figure='results/mass-response__passband.png'),
            output_paths=outputs, required_output_paths=outputs, retention_preserve_paths=[], manifest_extra_fields={})
    except Exception as primary:
        # The original owner still decides writer closure/publication. This is
        # diagnostic context, never a writer-completion or release assertion.
        failure_paths = []
        try:
            path = session.declare_file(session.result_dir / 'failure_context.json', 'required_evidence')
            write_json_atomic(path, dict(schema_version=2, role='rf_mass_filter_l1_failure_context',
                status='failed', failure_stage=stage_name, reason=f'{type(primary).__name__}: {primary}',
                threshold_result_eligible=False, model_level='L1'))
            failure_paths.append(path)
        except Exception as secondary:
            primary.add_note(f'L1 failure context preservation failed: {secondary!r}')
        try:
            candidates = [session.result_dir / name for name in (
                'mass-response__finite-length.parquet', 'mass-filter__functional-metrics.json',
                'mass-response__passband.png', 'prepare_execution.json', 'simulation_execution.json', 'analysis_execution.json')]
            candidates += [session.log_dir / f'{name}_module.stdout.log' for name in ('prepare', 'simulation', 'analysis')]
            candidates += [session.log_dir / f'operation_{index:04d}.{suffix}'
                           for index in range(1, 4) for suffix in ('stdout.log', 'stderr.log', 'usage.json', 'process.json')]
            primary.failure_output_paths = [*failure_paths, *(path for path in candidates if path.is_file())]
        except Exception as secondary:
            primary.add_note(f'L1 failure evidence selection failed: {secondary!r}')
        raise


def _parent_response_filename(config: dict) -> str:
    """Select a declared current checkpoint or exact read-only archived CSV contract."""
    requested = config.get('parameters', {}).get('frozen_request_schema_version')
    frozen = config.get('frozen_python_analysis', {}).get('request_schema_version')
    if requested == 3 and type(requested) is int and frozen == 3 and type(frozen) is int:
        return 'mass-response__finite-length.parquet'
    if (type(config.get('schema_version')) is int and config['schema_version'] in (1, 2)
            and (requested is None or type(requested) is int and requested == 2)
            and (frozen is None or type(frozen) is int and frozen == 2)):
        return 'mass-response__finite-length.csv'
    raise ValueError('L1 parent frozen response contract version differs')


def _analysis_parent(manifest_path: Path) -> dict:
    """Verify one sealed functional L1 parent and its exact reusable data."""
    from msplatform.io.manifest_records import file_record, record_path, require_completed_terminal_publication, verify_record

    manifest_path = manifest_path.resolve(strict=True)
    if manifest_path.name != 'run_manifest.json':
        raise ValueError('L1 analysis requires the explicit parent run_manifest.json')
    require_completed_terminal_publication(manifest_path)
    manifest_record = file_record(manifest_path, 'required_evidence')
    manifest = load_json_object(manifest_path)
    if (manifest.get('role') != 'simulation_run_manifest'
            or manifest.get('project') != 'rf_multipole_ion_optics'
            or manifest.get('mode') != 'mass_filter_reference'
            or manifest.get('status') not in {'success', 'failed'}):
        raise ValueError('L1 analysis parent must be a sealed functional mass-filter run')
    parent = manifest_path.parent
    verify_record('L1 parent run configuration', manifest.get('run_config'), base_dir=parent)
    if record_path(manifest['run_config'], base_dir=parent).resolve() != (parent/'run_config.json').resolve():
        raise ValueError('L1 parent run configuration path differs')
    config = load_json_object(parent / 'run_config.json')
    phase = config.get('parameters', {}).get('lifecycle_stage')
    checkpoint_only = phase == 'analysis_execution' and manifest['status'] == 'failed'
    if phase != 'complete' and not checkpoint_only:
        raise ValueError('L1 analysis parent did not complete its original request or reusable analysis checkpoint')
    summary_records = [row for row in manifest.get('outputs', [])
                       if record_path(row, base_dir=parent).resolve() == (parent/'summary.json').resolve()]
    if len(summary_records) != 1:
        raise ValueError('L1 parent lacks its exact published summary')
    verify_record('L1 parent summary', summary_records[0], base_dir=parent)
    summary = load_json_object(parent / 'summary.json')
    expected_status = {'PASS': 'success', 'FAIL': 'failed'}
    if not checkpoint_only and (summary.get('functional_gate') not in expected_status
            or manifest['status'] != expected_status[summary['functional_gate']]):
        raise ValueError('L1 analysis parent lacks a completed functional PASS/FAIL result')
    names = ('baseline', 'resolved_design', 'mode', 'source')
    records = {name: dict(manifest.get('inputs', {}).get(name, {})) for name in names}
    response = dict(manifest.get('inputs', {}).get('response_for_analysis', {}))
    response_name = _parent_response_filename(config)
    original_response_path = (parent / 'results' / response_name).resolve()
    original_matches = [row for row in manifest.get('outputs', [])
                        if record_path(row, base_dir=parent).resolve() == original_response_path]
    if len(original_matches) != 1:
        raise ValueError('L1 analysis parent does not bind its original response output')
    original_response = dict(original_matches[0])
    if any(response.get(key) != original_response.get(key) for key in ('bytes', 'sha256')):
        raise ValueError('L1 parent response input differs from its original simulation output')
    verify_record('L1 parent response input', response, base_dir=parent)
    if record_path(response, base_dir=parent).resolve() != original_response_path:
        records['response'] = response
    records['original_response'] = original_response
    for name, record in records.items():
        verify_record('L1 parent reusable ' + name, record, base_dir=parent)
    if checkpoint_only:
        from msplatform.contracts.native_process_receipt import validate_writer_completion
        if response_name != 'mass-response__finite-length.parquet' or summary.get('functional_gate') is not None:
            raise ValueError('L1 failed checkpoint must bind the current typed response without a functional verdict')
        for name in ('failure_context.json', 'execution_completion.json'):
            matches = [row for row in manifest.get('outputs', [])
                       if record_path(row, base_dir=parent).resolve() == (parent/'results'/name).resolve()]
            if len(matches) != 1:
                raise ValueError('L1 failed checkpoint lacks its exact ' + name)
            records[name] = dict(matches[0])
            verify_record('L1 failed checkpoint ' + name, records[name], base_dir=parent)
        failure = load_json_object(parent/'results/failure_context.json')
        completion = load_json_object(parent/'results/execution_completion.json')
        if (type(failure.get('schema_version')) is not int or failure['schema_version'] != 2
                or failure.get('role') != 'rf_mass_filter_l1_failure_context'
                or failure.get('status') != 'failed' or failure.get('failure_stage') != 'analysis_execution'
                or failure.get('threshold_result_eligible') is not False or failure.get('model_level') != 'L1'
                or type(completion.get('schema_version')) is not int or completion['schema_version'] != 2
                or completion.get('role') != 'managed_stage_completion'
                or completion.get('run_id') != manifest.get('run_id') or completion.get('status') != 'failed'
                or summary.get('writers_stopped') is not True):
            raise ValueError('L1 failed analysis checkpoint lacks its stopped owner evidence')
        verify_record('L1 failed checkpoint owner configuration', completion.get('run_config'), base_dir=parent)
        if completion['run_config']['sha256'] != manifest['run_config']['sha256']:
            raise ValueError('L1 failed checkpoint owner configuration differs')
        writer = completion['writer_completion']
        validate_writer_completion(writers_stopped=True,
            expected_operation_ids=tuple(item['operation_id'] for item in writer['operations']),
            operations=writer['operations'], resource_releases=writer['resource_releases'])
    report_matches = [row for row in manifest.get('outputs', [])
                      if record_path(row, base_dir=parent).resolve() == (parent/'results/mass-filter__functional-metrics.json').resolve()]
    if response_name.endswith('.parquet') and checkpoint_only and not report_matches:
        read_response_samples(original_response_path, solver='L1')
    elif response_name.endswith('.parquet'):
        from msplatform.results.rf_mass_filter_response import read_response_reference
        matches = report_matches
        if len(matches) != 1:
            raise ValueError('Current L1 parent lacks its exact scalar response report')
        records['response_report'] = dict(matches[0])
        verify_record('L1 parent scalar report', records['response_report'], base_dir=parent)
        metrics = load_json_object(parent/'results/mass-filter__functional-metrics.json')
        if (type(metrics.get('schema_version')) is not int or metrics['schema_version'] != 2
                or metrics.get('role') != 'quadrupole_mass_filter_l1_metrics'
                or metrics.get('status') not in expected_status
                or (not checkpoint_only and metrics.get('status') != summary['functional_gate'])
                or metrics.get('response_samples', {}).get('file', {}).get('path') != response_name):
            raise ValueError('Current L1 parent scalar response identity differs')
        reference = metrics['response_samples']
        if metrics.get('sampled_response_analysis', {}).get('sample_count') != reference.get('row_count'):
            raise ValueError('Current L1 response analysis sample count differs')
        if any(reference['file'].get(key) != original_response.get(key) for key in ('bytes', 'sha256')):
            raise ValueError('Current L1 response reference differs from its published output')
        read_response_reference(parent/'results', reference, solver='L1')
    records = {name: dict(record, path=str(record_path(record, base_dir=parent)))
               for name, record in records.items()}
    return dict(run_directory=parent, manifest=manifest, manifest_record=manifest_record, records=records,
                parent_run_id=manifest.get('run_id'), checkpoint_only=checkpoint_only, response_format='parquet' if response_name.endswith('.parquet') else 'recorded_csv')


def _guard_analysis_parent(store, manifest_path):
    """Hold the exact sealed L1 source records, without consulting the old ledger."""
    from contextlib import ExitStack, contextmanager
    from msplatform.io.file_identity import guarded_file_identity
    from msplatform.io.manifest_records import file_record, record_path, validate_file_record
    from msplatform.contracts.native_process_receipt import validate_writer_completion
    from msplatform.execution.native_source_guard import guard_failed_store_evidence

    @contextmanager
    def guarded():
        with ExitStack() as stack:
            path = Path(manifest_path).resolve(strict=True)
            required = ()
            store_asset = None
            if path.is_relative_to(store.root / 'assets' / 'native_stage'):
                parts = path.relative_to(store.root).parts
                if len(parts) < 6:
                    raise ValueError('L1 Store source path differs')
                store_asset = store.asset_id_at_path(Path(*parts[:4]))
                if store_asset is None:
                    raise ValueError('L1 source has no registered Store asset')
                status = store.asset_status(store_asset)
                if status['state'] not in {'ready', 'failed'}:
                    raise ValueError('L1 Store source is not sealed')
                if status['state'] == 'ready':
                    root = stack.enter_context(store.claim_verified(store_asset))
                    if not path.is_relative_to(root):
                        raise ValueError('L1 Store source identity differs')
                    required = (store_asset,)
            manifest_record = file_record(path, 'required_evidence')
            stack.enter_context(guarded_file_identity(path, expected_bytes=manifest_record['bytes'],
                                                      expected_sha256=manifest_record['sha256']))
            document = load_json_object(path)
            def hold(record):
                record = validate_file_record(record, 'L1 source evidence')
                target = record_path(record, base_dir=path.parent).resolve(strict=True)
                if not target.is_relative_to(path.parent):
                    raise ValueError('L1 source evidence escapes its run')
                stack.enter_context(guarded_file_identity(target, expected_bytes=record['bytes'],
                                                          expected_sha256=record['sha256']))
            hold(document['run_config'])
            for name in ('baseline', 'resolved_design', 'mode', 'source', 'response_for_analysis'):
                hold(document['inputs'][name])
            outputs = document['outputs']
            def unique(name):
                found = [row for row in outputs if Path(row.get('path', '')).name == name]
                if len(found) != 1:
                    raise ValueError('L1 source lacks unique ' + name)
                hold(found[0])
                return found[0]
            parent_config = load_json_object(record_path(document['run_config'], base_dir=path.parent))
            response_name = _parent_response_filename(parent_config)
            response = unique(response_name)
            if response_name.endswith('.parquet'):
                if any(Path(row.get('path', '')).name == 'mass-filter__functional-metrics.json' for row in outputs):
                    unique('mass-filter__functional-metrics.json')
            if parent_config.get('parameters', {}).get('lifecycle_stage') == 'analysis_execution':
                unique('failure_context.json')
            unique('summary.json')
            if document.get('status') == 'failed':
                completion_record = unique('execution_completion.json')
                if store_asset is not None:
                    stack.enter_context(guard_failed_store_evidence(store, manifest_record, response))
                else:
                    completion = load_json_object(record_path(completion_record, base_dir=path.parent))
                    summary = load_json_object(path.parent / 'summary.json')
                    writer = completion['writer_completion']
                    if completion.get('status') != 'failed' or summary.get('writers_stopped') is not True:
                        raise ValueError('L1 failed source writer is not proved stopped')
                    validate_writer_completion(writers_stopped=True,
                        expected_operation_ids=tuple(item['operation_id'] for item in writer['operations']),
                        operations=writer['operations'], resource_releases=writer['resource_releases'])
            yield _analysis_parent(path), required
    return guarded()


def _analysis_action(session: RunSession, *, parent: dict, stage: dict) -> dict:
    """Copy sufficient sealed parent data and invoke only the existing analyzer."""
    from msplatform.io.manifest_records import freeze_file
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.io.manifest_records import verify_record

    stage_name = 'input_freezing'
    try:
        _checkpoint(session, stage_name)
        filenames = dict(baseline='baseline.json', resolved_design='resolved_design_mass_filter.json',
                         mode='mass_filter_reference.json', source='official_particle_source.json')
        frozen = {}
        for name, filename in filenames.items():
            original = parent['records'][name]
            verify_record('L1 parent scientific ' + name, original)
            target = session.declare_file(session.input_dir / filename, 'required_evidence')
            frozen[name] = dict(freeze_file(Path(original['path']), target), retention_role='required_evidence')
            if frozen[name]['sha256'] != original['sha256']:
                raise ValueError('L1 parent scientific input changed before freezing: ' + name)
            session.add_input(name, frozen[name])
        validate_l1_contract(*(load_json_object(Path(frozen[name]['path'])) for name in ('baseline', 'mode', 'source')))
        response = session.declare_file(session.result_dir / 'mass-response__finite-length.parquet', 'required_evidence')
        original_response = parent['records']['original_response']
        if parent['response_format'] == 'parquet':
            copied_response = freeze_file(Path(original_response['path']), response)
            if copied_response['sha256'] != original_response['sha256']:
                raise ValueError('L1 parent response changed before child freezing')
        else:
            from msplatform.results.rf_mass_filter_response import COLUMNS, read_recorded_response_csv, write_response_samples
            from msplatform.io.manifest_records import file_record
            verify_record('L1 historical response', original_response)
            recorded = read_recorded_response_csv(Path(original_response['path']))
            if any(set(row) != set(COLUMNS) for row in recorded.values()):
                raise ValueError('Historical L1 response columns differ from the original four-column product')
            rows = [dict(mass_Th=float(row['mass_Th']), particles=int(row['particles']),
                         transmitted=int(row['transmitted']), transmission_fraction=float(row['transmission_fraction']))
                    for row in recorded.values()]
            write_response_samples(response, rows, solver='L1')
            copied_response = file_record(response, 'required_evidence')
        session.add_input('parent_response', original_response)
        copied = dict(copied_response, retention_role='required_evidence')
        verify_record('L1 original parent response', original_response)
        session.add_input('response_for_analysis', copied)
        stage_name = 'analysis_preparation'
        _checkpoint(session, stage_name)
        request, guards = _prepare_frozen_request(session, frozen)
        stage_name = 'analysis_execution'
        _checkpoint(session, stage_name)
        analysis = _invoke_frozen_stage(
            session, request, 'analysis', [*guards, copied, *parent['records'].values()], stage['limits']
        )
        metrics = load_json_object(session.result_dir / 'mass-filter__functional-metrics.json')
        config = load_json_object(session.run_config)
        config['frozen_python_analysis']['environment'] = analysis['environment']
        config['parameters']['parent_run_id'] = parent['parent_run_id']
        config['parameters']['simulation_calls'] = 0
        write_json_atomic(session.run_config, config)
        stage_name = 'publication'
        _checkpoint(session, stage_name)
        _checkpoint(session, 'complete')
        outputs = [response, session.result_dir / 'mass-filter__functional-metrics.json',
                   session.result_dir / 'mass-response__passband.png',
                   session.result_dir / 'analysis_execution.json', session.log_dir / 'analysis_module.stdout.log']
        return dict(status='success' if metrics['status'] == 'PASS' else 'failed',
            summary=dict(schema_version=1, role='quadrupole_mass_filter_l1_run_summary',
                functional_gate=metrics['status'], model_level='L1', analysis_only=True,
                parent_run_id=parent['parent_run_id'], simulation_calls=0,
                result='results/mass-filter__functional-metrics.json', figure='results/mass-response__passband.png'),
            output_paths=outputs, required_output_paths=outputs, retention_preserve_paths=[], manifest_extra_fields={})
    except Exception as primary:
        try:
            failure = session.declare_file(session.result_dir / 'failure_context.json', 'required_evidence')
            write_json_atomic(failure, dict(schema_version=2, role='rf_mass_filter_l1_failure_context',
                status='failed', failure_stage=stage_name, reason=f'{type(primary).__name__}: {primary}',
                threshold_result_eligible=False, model_level='L1', analysis_only=True,
                parent_run_id=parent['parent_run_id'], simulation_calls=0))
            candidates = [failure, *(session.result_dir / name for name in (
                'mass-response__finite-length.parquet', 'mass-filter__functional-metrics.json',
                'mass-response__passband.png', 'analysis_execution.json')),
                session.log_dir / 'analysis_module.stdout.log']
            primary.failure_output_paths = [path for path in candidates if path.is_file()]
        except Exception as secondary:
            primary.add_note(f'L1 analysis failure context preservation failed: {secondary!r}')
        raise


def execute_l1_analysis(request: request_contract.IdealRFMassFilterAnalysisRequest, *, context: ExecutionContext,
                        run_id: str, artifact_store, caller_record: dict | None = None) -> dict:
    """Create a zero-simulation managed child from one sealed L1 parent."""
    from functools import partial
    from msplatform.execution.completion import no_particle_batch_completion_api
    from msplatform.execution.owner import run_managed_stage, standalone_native_store
    from msplatform.execution.stage_policy import read_stage_policy
    from msplatform.io.manifest_records import file_record

    if not isinstance(request, request_contract.IdealRFMassFilterAnalysisRequest):
        raise TypeError('expected IdealRFMassFilterAnalysisRequest')
    parent_manifest_path = request.parent_manifest_path
    contract_records = [file_record(Path(request_contract.__file__).resolve(), 'required_evidence')]
    if caller_record is not None:
        contract_records.append(caller_record)
    policy, policy_record = read_stage_policy(context, 'rf_mass_filter_l1')
    budget = policy['limits']['transient_run_directory_bytes']
    with _guard_analysis_parent(artifact_store, parent_manifest_path) as (parent, required):
        protected = [str(Path(row['path'])) for row in parent['records'].values()]
        with standalone_native_store(artifact_store, task_key='rf-l1-analysis:' + run_id,
                                     budget=budget, required_assets=required) as scope:
            result = run_managed_stage(context, descriptor=dict(project='rf_multipole_ion_optics',
                mode='mass_filter_reference', software=['Python solver-free quadrupole L1 analysis']), run_id=run_id,
                payload=dict(model_level='L1', analysis_only=True, solver_rerun=False, simulation_calls=0,
                    lifecycle_stage='prepared', parent_run_id=parent['parent_run_id'],
                    parent_manifest=parent['manifest_record'], frozen_request_schema_version=3,
                    process_deadline_policy='engineering_warning_natural_drain'),
                committed_new_bytes=budget, commitment_inputs=[policy_record, parent['manifest_record'], *contract_records],
                retention=policy['artifact_retention'], expected_operation_ids=['analysis'], operation_dependencies={},
                action=partial(_analysis_action, parent=parent, stage=policy),
                action_record=file_record(Path(__file__).resolve(), 'required_evidence'),
                source_references=[dict(manifest_record=parent['manifest_record'], protected_paths=protected)],
                use_short_execution_path=True, completion_api=no_particle_batch_completion_api)
            scope['reported_status'] = result['status']
    if result['status'] == 'failed':
        raise RuntimeError('mass-filter L1 functional gate failed')
    return dict(result, store_run_id=scope['parent_run_id'],
                store_run_path=str(scope['published_path']) if scope['published_path'] else None)


def execute_l1_scan(request: request_contract.IdealRFMassFilterRequest, *, context: ExecutionContext,
                    run_id: str, artifact_store, caller_record: dict | None = None) -> dict:
    """Execute explicit L1 inputs with one managed owner and one frozen package.

    Engineering policy must be selected in context. Its wall-clock values are
    warnings with natural family drain, not hard process deadlines. This API
    does not supply a deployment profile or scientific defaults.
    """
    from functools import partial
    from msplatform.execution.owner import run_managed_stage
    from msplatform.execution.completion import no_particle_batch_completion_api
    from msplatform.execution.stage_policy import read_stage_policy
    from msplatform.io.manifest_records import file_record, verify_record
    from contextlib import ExitStack
    from msplatform.io.file_identity import guarded_file_identity
    if not isinstance(request, request_contract.IdealRFMassFilterRequest):
        raise TypeError('expected IdealRFMassFilterRequest')
    requested = dict(baseline=request.baseline_path, resolved_design=request.resolved_path,
                     mode=request.mode_path, source=request.source_path)
    contract_records = [file_record(Path(request_contract.__file__).resolve(), 'required_evidence')]
    if caller_record is not None:
        contract_records.append(caller_record)
    with ExitStack() as guards:
        original = {name: file_record(path.resolve(), 'required_evidence') for name, path in requested.items()}
        for name, record in original.items():
            guards.enter_context(guarded_file_identity(record['path'], expected_bytes=record['bytes'], expected_sha256=record['sha256']))
            verify_record(f'L1 scientific authority {name}', record)
        validate_l1_contract(*(load_json_object(requested[name]) for name in ('baseline', 'mode', 'source')))
        policy, policy_record = read_stage_policy(context, 'rf_mass_filter_l1')
        result = run_managed_stage(context, descriptor=dict(project='rf_multipole_ion_optics',
            mode='mass_filter_reference', software=['Python solver-free quadrupole L1']), run_id=run_id,
            payload=dict(model_level='L1', solver_rerun=False, lifecycle_stage='prepared',
                requested_input_paths={name: str(path.resolve()) for name, path in requested.items()},
                frozen_request_schema_version=3, process_deadline_policy='engineering_warning_natural_drain'),
            committed_new_bytes=policy['limits']['transient_run_directory_bytes'],
            commitment_inputs=[policy_record, *original.values(), *contract_records], retention=policy['artifact_retention'],
            expected_operation_ids=['prepare', 'simulation', 'analysis'],
            operation_dependencies={'simulation': ['prepare'], 'analysis': ['simulation']},
            action=partial(_run_action, requested=requested, original_records=original, stage=policy),
            action_record=file_record(Path(__file__).resolve(), 'required_evidence'),
            use_short_execution_path=True, completion_api=no_particle_batch_completion_api, artifact_store=artifact_store)
    if result['status'] == 'failed':
        raise RuntimeError('mass-filter L1 functional gate failed')
    return result
