"""Actual public wrapper and Python analysis; synthetic CSVs, no native solver."""
from __future__ import annotations

import csv
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import unittest
import venv
from tests.components.rf_multipole_ion_optics.test_support.capacity_fixture import capacity_fixture_source
from tests.contracts.test_support.host_cpu import install_controlled_cpu_snapshot
from tests.contracts.test_support.source_copy import copy_scientific_core

from msplatform.execution.resources import resource_path
from msplatform.execution.retention import file_record
from msplatform.execution.capacity_ledger import initialize_capacity_ledger
from tests.components.rf_multipole_ion_optics.domain.test_analyze_comsol_transport_metrics import scenario

REPO = Path(__file__).resolve().parents[4]
CURRENT_WORKER = 'src/msplatform/applications/resources/run_finite_3d_transport.ps1'
RECORDED_ADAPTER = 'src/msplatform/adapters/comsol/launcher/run_finite_3d_transport.ps1'
RECORDED_WORKFLOW = 'src/msplatform/workflows/resources/run_finite_3d_transport.ps1'
WRAPPER = REPO / CURRENT_WORKER


def private_host_environment():
    # A private scheduler DB cannot inherit a grant from its caller's DB.
    # Keep the caller reservation intact; the child requests its own fixture grant.
    environment = os.environ.copy()
    for name in (
        "MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN",
        "MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH",
        "MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID",
        "MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE",
    ):
        environment.pop(name, None)
    return environment


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2)+'\n', encoding='utf-8')


def fixture_python(root: Path, source: Path) -> Path:
    """Pin source for every nested -I invocation, not only the outer PYTHONPATH."""
    import pyarrow

    builder = venv.EnvBuilder(with_pip=False)
    isolation = builder.ensure_directories(root)
    builder.create(root)
    interpreter = Path(isolation.env_exec_cmd)
    result = subprocess.run([str(interpreter), '-I', '-B', '-c',
        'import sysconfig;print(sysconfig.get_path("purelib"))'],
        cwd=root, check=True, capture_output=True, text=True, timeout=30)
    library = Path(result.stdout.strip())
    dependencies = [Path(sysconfig.get_path(name)).resolve() for name in ('purelib', 'platlib')]
    # An outer interpreter can already be pinned to a managed dependency wheel set.
    roots = dict.fromkeys([source.resolve()/'src', *dependencies, Path(pyarrow.__file__).resolve().parents[1]])
    (library/'rf_analysis_fixture.pth').write_text(''.join(f'{path}\n' for path in roots), encoding='utf-8')
    return interpreter


def table(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', newline='', encoding='utf-8') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(dict.fromkeys(key for row in rows for key in row)))
        writer.writeheader()
        writer.writerows(rows)


def engineering_budget(*, retention_class='solver_review', transient=33554432):
    scope = dict(project_id='rf_multipole_ion_optics', runtime_profile_id='frozen-runtime', stop_stage='transport',
                 design_profile_id='frozen-design', particle_source_profile_id='frozen-source', particle_count=1,
                 solver_numerics_profile_ids=dict(comsol='frozen-comsol', simion='frozen-simion'),
                 allowed_solvers=['comsol'], retention_class=retention_class)
    return dict(schema_version=1, role='multipole_engineering_budget_contract', project_id='rf_multipole_ion_optics',
                contract_id='inert-analysis-budget', preregistered_before_run=True,
                pilot_authorization=dict(authorized=True, scope=scope, limits=dict(
                    wall_clock_seconds_by_solver=dict(comsol=60, simion=60), transient_run_directory_bytes=transient,
                    process_tree_working_set_bytes=2147483648, minimum_system_available_memory_bytes=1073741824,
                    compact_final_retained_bytes=8388608, automatic_retry_count=0)),
                full_matrix_authorization=dict(authorized=False, reason='only software analysis'),
                budget_exhaustion_result='stop without retry', claim_limit='inert fixture, no solve authorization')


def parent_fixture(root, *, fault=None, entry_relative=CURRENT_WORKER):
    artifacts = root/'artifacts'
    artifacts.mkdir()
    run = artifacts/'projects/rf_multipole_ion_optics/runs/20261031_060000__test__python__sealed-csv-parent'
    inputs = run/'inputs'
    outputs = run/'results'
    state, events, resolved, numerics = scenario([(17, 'unknown', 'time_window_end', 'unresolved', 'none')])
    resolved['identity']['project_id'] = 'rf_multipole_ion_optics'
    resolved['resolved_sha256'] = 'A'*64
    for row in state:
        row.update(axial_z_mm='0', transverse_x_mm='0', transverse_y_mm='0', divergence_angle_deg='0',
                   elapsed_time_us='0', velocity_axial_m_s='1', velocity_x_m_s='0', velocity_y_m_s='0', time_us='0')
    # The inert native outputs may be archived CSV, but their mother
    # population must be bound by the exact authored preflight identity.
    from msplatform.io.release_state_table import RELEASE_STATE_TABLE_FORMAT, write_release_state_table

    source = inputs/'particle_source.parquet'
    source_record = write_release_state_table(source, [dict(
        particle_id=91 if fault == 'mother' else 17,
        birth_time_s=0.0, x_mm=0.0, y_mm=0.0, z_mm=0.0,
        vx_m_s=0.0, vy_m_s=0.0, vz_m_s=1.0, mass_amu=100.0, charge_state=1)])
    scientific = dict(multipole_resolved_design=resolved, solver_numerics=numerics,
        particle_source_metadata=dict(schema_version=1, role='multipole_canonical_particle_source_metadata',
            particle_count=1, source_storage_format=RELEASE_STATE_TABLE_FORMAT,
            source_sha256=source_record['sha256']), engineering_budget=engineering_budget())
    paths = {}
    for name, document in scientific.items():
        path = inputs/(name+'.json')
        write(path, document)
        paths[name] = str(path)
    paths['particle_source'] = str(source)
    if fault == 'science_fail':
        evidence = inputs/'evidence_contract.json'
        write(evidence, dict(schema_version=1, role='multipole_transport_evidence_contract',
              project_id='rf_multipole_ion_optics', design_profile_id='frozen-design', evaluation='rf_vs_zero_rf',
              thresholds=dict(minimum_primary_transmission=1, minimum_transmission_improvement=0)))
        paths['evidence_contract'] = str(evidence)
    request = inputs/'execution_request.json'
    write(request, dict(capacity=dict(committed_new_bytes=67108864)))
    paths['execution_request'] = str(request)
    task = inputs/'code/src/msplatform/adapters/comsol/matlab/solve_finite_3d_transport.m'
    task.parent.mkdir(parents=True)
    shutil.copyfile(REPO/'src/msplatform/adapters/comsol/matlab/solve_finite_3d_transport.m', task)
    paths['comsol_task'] = str(task)
    entry = inputs/'code'/entry_relative
    entry.parent.mkdir(parents=True)
    if entry_relative != CURRENT_WORKER:
        # Identity-only frozen software fixture, never original solver evidence or executable worker bytes.
        entry.write_bytes(b'# SOFTWARE_ONLY_RECORDED_ENTRY_IDENTITY_NOT_EXECUTABLE\n')
    else:
        shutil.copyfile(WRAPPER, entry)
    inventory = inputs/'code_inventory.json'
    write(inventory, dict(schema_version=1, role='frozen_code_inventory', files=[dict(
        path='src/msplatform/adapters/comsol/matlab/solve_finite_3d_transport.m', sha256=file_record(task)['sha256']), dict(
        path=entry_relative, sha256=file_record(entry)['sha256'])]))
    helper = inputs/'code/src/msplatform/adapters/comsol/matlab/export_finite_3d_particle_outputs.m'
    helper_source = REPO/'src/msplatform/adapters/comsol/matlab/export_finite_3d_particle_outputs.m'
    if helper_source.exists():
        shutil.copyfile(helper_source, helper)
        document = json.loads(inventory.read_text(encoding='utf-8'))
        document['files'].append(dict(path='src/msplatform/adapters/comsol/matlab/export_finite_3d_particle_outputs.m', sha256=file_record(helper)['sha256']))
        write(inventory, document)
    paths['code_inventory'] = str(inventory)
    action=dict(owner_kind='powershell', entrypoint=file_record(entry))
    wire=(dict(schema_version=1,role='run_artifact_workflow_request',package={},prepared=action) if entry_relative == RECORDED_WORKFLOW else
          dict(schema_version=2,role='managed_stage_request',stage={},action=action))
    write(request, dict(capacity=dict(committed_new_bytes=67108864),**wire))
    report = run/'logs/comsol_finite_3d_transport.txt'
    report.parent.mkdir(parents=True)
    # Explicit synthetic native-stage boundary fixture, never solver evidence.
    report.write_text('TASK=MULTIPOLE_FINITE_3D_TRANSPORT\nCHECKPOINT=PRIMARY_PARTICLE_CASE_COMPLETE\n'
                      'CHECKPOINT=CONTROL_PARTICLE_CASE_COMPLETE\nRAW_SOLUTION_PERSISTED=true\n'
                      'TIMING_EXTRACT_SECONDS=0\n'+('ERROR=stack literal TIMING_NATIVE_EXPORT_SECONDS=0\nSTATUS=FAIL\n' if fault == 'native_incomplete'
                        else 'TIMING_NATIVE_EXPORT_SECONDS=0\nMODEL_SAVED=true\nSTATUS=PASS\n'), encoding='utf-8')
    if fault == 'legacy_pass_no_timing':
        report.write_text('TASK=MULTIPOLE_FINITE_3D_TRANSPORT\nMODEL_SAVED=true\nSTATUS=PASS\n', encoding='utf-8')
    config = run/'run_config.json'
    write(config, dict(schema_version=1, role='multipole_resolved_comsol_run_config', project='rf_multipole_ion_optics',
                       run_id=run.name, mode='resolved_design_transport', inputs=paths,
                       parameters=dict(stop_stage='transport', runtime_profile_id='frozen-runtime', design_profile_id='frozen-design'),
                       paths=dict(source_root=str(REPO), artifact_root=str(artifacts),
                                  execution_root=str(artifacts/'platform/execution_aliases'),
                                  host_resource_state_path=str(root/'host.sqlite3'))))
    if fault == 'bad_plot':
        state[0]['time_us'] = 'NaN'
    table(outputs/'particle_events.csv', events)
    table(outputs/'particle_state__primary.csv', state)
    table(outputs/'particle_state__control.csv', state)
    if fault in {'raw_saved', 'raw_saved_no_mapping'}:
        for path in outputs.iterdir():
            path.unlink()
        (outputs/'finite_3d_transport.mph').write_bytes(b'SYNTHETIC_TEST_MODEL_NEVER_OPEN')
        if fault != 'raw_saved_no_mapping':
            write(outputs/'release_source_mapping.json', dict(native_scope='complete_cohort', native_order=[1], source_ids=[17], source_birth_s=[0]))
        report.write_text('TASK=MULTIPOLE_FINITE_3D_TRANSPORT\nCHECKPOINT=PRIMARY_PARTICLE_CASE_COMPLETE\n'
                          'CHECKPOINT=CONTROL_PARTICLE_CASE_COMPLETE\nTIMING_PERSIST_SECONDS=0 RAW_SOLUTION_PERSISTED=true\nSTATUS=FAIL\n', encoding='utf-8')
    completion = outputs/'execution_completion.json'
    writers = dict(operations=[], resource_releases=[])
    if fault == 'unknown':
        writers['operations'] = [dict(operation_id='unknown-parent', observation=dict(exit_confirmed=False, returncode=None, process_id=999999, process_started_at_utc_ticks=1), resource_release_id='comsol')]
    write(completion, dict(run_id=run.name, project='rf_multipole_ion_optics', writer_completion=writers))
    manifest = run/'run_manifest.json'
    write(manifest, dict(schema_version=1, role='simulation_run_manifest', status='failed', project='rf_multipole_ion_optics',
                         run_id=run.name, mode='resolved_design_transport', run_config=file_record(config),
                         inputs={name:file_record(Path(path)) for name,path in paths.items()},
                         outputs=[file_record(path) for path in outputs.iterdir()]+[file_record(report)]))
    if fault == 'missing':
        (outputs/'particle_state__control.csv').unlink()
    initialize_capacity_ledger(artifacts, objects=[dict(path=run.relative_to(artifacts).as_posix(),
        **{'class': 'light_evidence'}, status='ready', bytes=sum(p.stat().st_size for p in run.rglob('*') if p.is_file()),
        owner='synthetic CSV test fixture')])
    return run, manifest


class ComsolFiniteWorkerOwnershipTests(unittest.TestCase):
    def test_current_store_route_is_application_only(self):
        from msplatform.applications.rf_transport import _NATIVE_WORKERS
        self.assertEqual('src/msplatform/' + _NATIVE_WORKERS['finite-comsol']['script'], CURRENT_WORKER)
        self.assertTrue(WRAPPER.is_file())
        for retired in (RECORDED_ADAPTER, RECORDED_WORKFLOW):
            self.assertFalse((REPO / retired).exists(), retired)
        self.assertTrue((REPO / 'src/msplatform/adapters/comsol/launcher/run_comsol_r2025b.ps1').is_file())

    def test_bound_current_and_recorded_entry_identities_are_readonly_and_tamper_fails(self):
        text=WRAPPER.read_text(encoding='utf-8')
        reader=text.split('function Get-FiniteComsolAnalysisSource {',1)[1].split("$code=@'\n",1)[1].split("\n'@",1)[0]
        for relative in (CURRENT_WORKER, RECORDED_ADAPTER, RECORDED_WORKFLOW):
            with self.subTest(relative=relative),tempfile.TemporaryDirectory() as directory:
                root=Path(directory);run,manifest=parent_fixture(root,entry_relative=relative)
                original={p:p.read_bytes() for p in run.rglob('*') if p.is_file()}
                result=subprocess.run([sys.executable,'-c',reader,str(manifest),'0'],cwd=REPO,capture_output=True,text=True,encoding='utf-8',timeout=30)
                self.assertEqual(result.returncode,0,result.stdout+result.stderr)
                admitted=json.loads(result.stdout)
                entry=run/'inputs/code'/relative
                self.assertEqual(admitted['stage_evidence']['workflow_entrypoint_record'],file_record(entry))
                self.assertEqual(original,{p:p.read_bytes() for p in run.rglob('*') if p.is_file()})
                entry.write_bytes(entry.read_bytes()+b'# tampered\n')
                rejected=subprocess.run([sys.executable,'-c',reader,str(manifest),'0'],cwd=REPO,capture_output=True,text=True,encoding='utf-8',timeout=30)
                self.assertNotEqual(rejected.returncode,0)
                self.assertIn('parent small identity differs',rejected.stderr)

    def test_typed_parent_requires_exact_complete_publication_without_csv_fallback(self):
        from msplatform.io.comsol_finite_observations import FORMAT, RECEIPT, TABLES, publish_finite_tables
        from tests.components.rf_multipole_ion_optics.analysis.test_comsol_finite_typed_wires import write_fixture_wires

        text = WRAPPER.read_text(encoding='utf-8')
        reader = text.split('function Get-FiniteComsolAnalysisSource {', 1)[1].split("$code=@'\n", 1)[1].split("\n'@", 1)[0]
        with tempfile.TemporaryDirectory() as directory:
            run, manifest = parent_fixture(Path(directory))
            outputs = run / 'results'
            legacy = {path: path.read_bytes() for path in outputs.glob('*.csv')}
            for path in legacy:
                path.unlink()
            config_path = run / 'run_config.json'
            config = json.loads(config_path.read_text(encoding='utf-8'))
            config['parameters']['transport_table_format'] = FORMAT
            write(config_path, config)
            wires = write_fixture_wires(Path(config['paths']['artifact_root'])/'work'/('a'*32))
            publish_finite_tables(wires, outputs)
            for path in wires.values():
                path.unlink()
            document = json.loads(manifest.read_text(encoding='utf-8'))

            def admit():
                document['run_config'] = file_record(config_path)
                document['outputs'] = [file_record(path) for path in outputs.iterdir()]
                document['outputs'] += [file_record(path) for path in (run / 'logs').glob('*.txt')]
                write(manifest, document)
                return subprocess.run([sys.executable, '-c', reader, str(manifest), '0'], cwd=REPO,
                                      capture_output=True, text=True, encoding='utf-8', timeout=30)

            accepted = admit()
            self.assertEqual(accepted.returncode, 0, accepted.stdout + accepted.stderr)
            self.assertEqual(Path(json.loads(accepted.stdout)['exports']['primary_state']['path']).name,
                             TABLES['primary_canonical'])
            primary = outputs / TABLES['primary_canonical']
            primary_bytes = primary.read_bytes()
            primary.write_bytes(bytes([primary_bytes[0] ^ 1]) + primary_bytes[1:])
            changed_payload = subprocess.run([sys.executable, '-c', reader, str(manifest), '0'], cwd=REPO,
                                             capture_output=True, text=True, encoding='utf-8', timeout=30)
            self.assertNotEqual(changed_payload.returncode, 0)
            self.assertIn('parent small identity differs', changed_payload.stderr)
            primary.write_bytes(primary_bytes)
            receipt_path = outputs / RECEIPT
            receipt = json.loads(receipt_path.read_text(encoding='utf-8'))
            original_event_wire = receipt['wire_paths']['events']
            receipt['wire_paths']['events'] = str(run/'logs'/'events.csv')
            write(receipt_path, receipt)
            refused = admit()
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn('COMSOL finite private wire path differs', refused.stderr)
            receipt['wire_paths']['events'] = original_event_wire
            receipt['tables']['primary_canonical']['sha256'] = '0' * 64
            write(receipt_path, receipt)
            refused = admit()
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn('COMSOL finite typed table identity differs: primary_canonical', refused.stderr)
            receipt_path.unlink()
            for path, content in legacy.items():
                path.write_bytes(content)
            refused = admit()
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn('TYPED_EXPORTS_INCOMPLETE_REEXTRACTION_REQUIRED', refused.stderr)

    def test_current_entry_cannot_be_relabelled_as_an_old_managed_request(self):
        text=WRAPPER.read_text(encoding='utf-8')
        reader=text.split('function Get-FiniteComsolAnalysisSource {',1)[1].split("$code=@'\n",1)[1].split("\n'@",1)[0]
        with tempfile.TemporaryDirectory() as directory:
            _run,manifest=parent_fixture(Path(directory))
            owner=json.loads(manifest.read_text());request_path=Path(owner['inputs']['execution_request']['path'])
            request=json.loads(request_path.read_text());action=request.pop('action');request.pop('stage')
            request.update(schema_version=1,role='run_artifact_workflow_request',package={},prepared=action)
            write(request_path,request);owner['inputs']['execution_request']=file_record(request_path);write(manifest,owner)
            before={p:p.read_bytes() for p in _run.rglob('*') if p.is_file()}
            rejected=subprocess.run([sys.executable,'-c',reader,str(manifest),'0'],cwd=REPO,capture_output=True,text=True,encoding='utf-8',timeout=30)
            self.assertNotEqual(rejected.returncode,0)
            self.assertIn('current finite worker source requires current managed-stage wire',rejected.stderr)
            self.assertEqual(before,{p:p.read_bytes() for p in _run.rglob('*') if p.is_file()})


@unittest.skipUnless(shutil.which('pwsh'), 'PowerShell 7 required')
class ComsolAnalysisRecoveryTests(unittest.TestCase):
    def test_verified_old_and_current_matlab_layouts_refuse_mixed_missing_and_tampered_sources(self):
        text = WRAPPER.read_text(encoding='utf-8')
        function = text.split('function Get-FiniteComsolAnalysisSource {', 1)[1]
        reader = function.split("$code=@'\n", 1)[1].split("\n'@", 1)[0]
        current = 'src/msplatform/adapters/comsol/matlab/'
        legacy = 'src/msplatform/backends/comsol/matlab/'
        cases = ('current', 'legacy', 'mixed', 'incomplete_current_with_legacy',
                 'duplicate', 'missing_task', 'missing_helper', 'missing_current_file',
                 'source_tamper', 'inventory_tamper')
        for case in cases:
            with self.subTest(case=case), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                run, manifest = parent_fixture(root, fault='legacy_pass_no_timing')
                config_path = run / 'run_config.json'
                config = json.loads(config_path.read_text(encoding='utf-8'))
                inventory_path = Path(config['inputs']['code_inventory'])
                inventory = json.loads(inventory_path.read_text(encoding='utf-8'))
                task_name = current + 'solve_finite_3d_transport.m'
                if case == 'legacy':
                    for row in inventory['files']:
                        if row['path'].startswith(current):
                            prior = run / 'inputs/code' / row['path']
                            row['path'] = legacy + row['path'].removeprefix(current)
                            target = run / 'inputs/code' / row['path']
                            target.parent.mkdir(parents=True, exist_ok=True)
                            prior.replace(target)
                    config['inputs']['comsol_task'] = str(run / 'inputs/code' / (legacy + 'solve_finite_3d_transport.m'))
                elif case in ('mixed', 'incomplete_current_with_legacy'):
                    old_entries = [dict(row, path=legacy + row['path'].removeprefix(current))
                                   for row in inventory['files'] if row['path'].startswith(current)]
                    for row in old_entries:
                        target = run / 'inputs/code' / row['path']
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(REPO / (current + Path(row['path']).name), target)
                    inventory['files'].extend(old_entries)
                    if case == 'incomplete_current_with_legacy':
                        inventory['files'] = [row for row in inventory['files'] if row['path'] != task_name]
                elif case == 'duplicate':
                    inventory['files'].extend(dict(row) for row in list(inventory['files']) if row['path'] == task_name)
                elif case in ('missing_task', 'missing_helper'):
                    absent = task_name if case == 'missing_task' else current + 'export_finite_3d_particle_outputs.m'
                    inventory['files'] = [row for row in inventory['files'] if row['path'] != absent]
                write(config_path, config)
                write(inventory_path, inventory)
                document = json.loads(manifest.read_text(encoding='utf-8'))
                document['run_config'] = file_record(config_path)
                document['inputs'] = {name: file_record(Path(path)) for name, path in config['inputs'].items()}
                write(manifest, document)
                if case == 'missing_current_file':
                    task = Path(config['inputs']['comsol_task'])
                    old = run / 'inputs/code' / (legacy + task.name)
                    old.parent.mkdir(parents=True, exist_ok=True)
                    task.replace(old)  # An undeclared legacy file cannot replace missing current evidence.
                elif case == 'source_tamper':
                    helper = run / 'inputs/code' / (current + 'export_finite_3d_particle_outputs.m')
                    helper.write_bytes(helper.read_bytes() + b'\n% changed frozen source\n')
                elif case == 'inventory_tamper':
                    inventory_path.write_bytes(inventory_path.read_bytes() + b' ')
                before = {path: path.read_bytes() for path in run.rglob('*') if path.is_file()}
                result = subprocess.run([sys.executable, '-B', '-c', reader, str(manifest), '0'],
                                        cwd=root, env=private_host_environment(), capture_output=True,
                                        text=True, encoding='utf-8', errors='replace', timeout=30)
                self.assertEqual(result.returncode == 0, case in ('current', 'legacy'), result.stdout + result.stderr)
                if case in ('mixed', 'incomplete_current_with_legacy'):
                    self.assertIn('layout is missing or mixed', result.stderr)
                self.assertEqual({path: path.read_bytes() for path in before}, before)

    def cli(self, root, *worker):
        stages = root/'stages.json'
        write(stages, dict(schema_version=1, role='execution_stage_policy', stages={}))
        deployment = root/'environment.json'
        write(deployment, dict(schema_version=1, role='execution_environment',
            tools=dict(python=sys.executable, powershell=shutil.which('pwsh')),
            policy=dict(host_state_path=str(root/'host.sqlite3')),
            profiles=dict(test=dict(stage_policy_path=str(stages)))))
        return [sys.executable, '-m', 'msplatform.cli', 'rf-reanalyze-finite',
                '--workspace', str(root/'workspace'), '--execution-environment', str(deployment),
                '--environment-profile', 'test', '--artifact-root', str(root/'store'),
                '--run-id', '20261202_120000__analysis__python__admission',
                *[{'-AnalyzeOnly': None, '-ParentManifestPath':'--parent-manifest',
                   '-EngineeringBudgetPath':'--budget'}.get(item, item) for item in worker if item != '-AnalyzeOnly']]

    def invoke(self, root, manifest, *, transient=33554432, reextract=False):
        budget_path = root/'analysis-budget.json'
        write(budget_path, engineering_budget(retention_class='compact', transient=transient))
        run_id = '20261031_060001__analysis__python__csv-child'
        source = capacity_fixture_source(REPO, root/'fixture_source')
        if not reextract:
            install_controlled_cpu_snapshot(REPO, source)
        interpreter = fixture_python(root/'fixture_python', source)
        stages = root/'stages.json'
        write(stages, dict(schema_version=1, role='execution_stage_policy', stages={}))
        deployment = root/'environment.json'
        write(deployment, dict(schema_version=1, role='execution_environment',
            tools=dict(python=str(interpreter), powershell=shutil.which('pwsh')),
            policy=dict(host_state_path=str(root/'host.sqlite3')),
            profiles=dict(test=dict(stage_policy_path=str(stages)))))
        store_root = root/'store'
        environment = private_host_environment()
        environment.pop('PYTHONPATH', None)
        command = [str(interpreter), '-I', '-m', 'msplatform.cli', 'rf-reanalyze-finite',
                   '--workspace', str(root/'workspace'), '--execution-environment', str(deployment),
                   '--environment-profile', 'test', '--artifact-root', str(store_root),
                   *(['--reextract-from-model'] if reextract else []),
                   '--parent-manifest', str(manifest), '--budget', str(budget_path), '--run-id', run_id]
        try:
            outcome = subprocess.run(command, cwd=root, text=True, encoding='utf-8', errors='replace',
                                     capture_output=True, timeout=300, env=environment)
        except subprocess.TimeoutExpired as error:
            for stream in ("stdout", "stderr"):
                partial = getattr(error, stream)
                if isinstance(partial, bytes):
                    partial = partial.decode("utf-8", errors="replace")
                print(f"RF_ANALYSIS_TIMEOUT_PARTIAL_{stream.upper()}={partial or ''}", file=sys.stderr, flush=True)
            raise
        from msplatform.storage import ArtifactStore
        store = ArtifactStore(store_root)
        child = root/'store'/'absent'/run_id
        with store._db() as db:
            table = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='native_run_ids'").fetchone()
            row = db.execute('SELECT asset_id FROM native_run_ids WHERE run_id=?', (run_id,)).fetchone() if table else None
        if row is not None:
            child = store.asset_status(row[0])['path']/'runs'/run_id
        return outcome, child/'summary.json', child

    def test_external_process_diagnostics_replace_non_utf8_without_changing_result_files(self):
        outcome = subprocess.run(
            [sys.executable, '-c',
             "import sys;sys.stderr.buffer.write(b'NON_UTF8_DIAGNOSTIC=\\xff');sys.exit(17)"],
            capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=30, cwd=REPO,
        )
        self.assertEqual(outcome.returncode, 17)
        self.assertIn('NON_UTF8_DIAGNOSTIC=\ufffd', outcome.stderr)

    def test_controlled_cpu_fixture_preserves_real_comsol_admission_process_and_release(self):
        with tempfile.TemporaryDirectory(prefix='rf controlled cpu ') as directory:
            root = Path(directory)
            source = capacity_fixture_source(REPO, root/'fixture_source')
            original = (source/'src/msplatform/execution/resources/host_execution_lease.ps1').read_bytes()
            production_before = (REPO/'src/msplatform/execution/resources/host_execution_lease.ps1').read_bytes()
            for invalid in (True, False, None, '0', float('nan'), float('inf'), -float('inf'), -1., 101.):
                with self.subTest(controlled_cpu=invalid):
                    with self.assertRaisesRegex(ValueError, 'finite number'):
                        install_controlled_cpu_snapshot(REPO, source, cpu_percent=invalid)
                    self.assertEqual((source/'src/msplatform/execution/resources/host_execution_lease.ps1').read_bytes(), original)
                    self.assertEqual((REPO/'src/msplatform/execution/resources/host_execution_lease.ps1').read_bytes(), production_before)
            install_controlled_cpu_snapshot(REPO, source)
            controlled = (source/'src/msplatform/execution/resources/host_execution_lease.ps1').read_bytes()
            self.assertIn(b'cpu_percent = $load\n', resource_path('host_execution_lease.ps1').read_bytes())
            self.assertNotIn(b'cpu_percent = $load\n', (source/'src/msplatform/execution/resources/host_execution_lease.ps1').read_bytes())
            self.assertEqual((source/'src/msplatform/execution/resources/host_resource_policy.json').read_bytes(),
                             (REPO/'src/msplatform/execution/resources/host_resource_policy.json').read_bytes())
            with self.assertRaisesRegex(ValueError, 'exact unmodified'):
                install_controlled_cpu_snapshot(REPO, source)
            with self.assertRaisesRegex(ValueError, 'repository-external'):
                install_controlled_cpu_snapshot(REPO, REPO)
            self.assertEqual((source/'src/msplatform/execution/resources/host_execution_lease.ps1').read_bytes(), controlled)
            self.assertEqual((REPO/'src/msplatform/execution/resources/host_execution_lease.ps1').read_bytes(), production_before)
            script = root/'controlled-cpu.ps1'
            script.write_text(r"""
param($Repo,$Python,$Root)
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
$env:SIMULATION_PYTHON_EXE=$Python
$env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH=Join-Path $Root 'host.sqlite3'
. (Join-Path $Repo 'src/msplatform/execution/resources/host_execution_lease.ps1') -HostContext @{workspace=$Root;python_executable=$Python;host_state_path=$env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH;policy_path=(Join-Path $Repo 'src/msplatform/execution/resources/host_resource_policy.json')}
. (Join-Path $Repo 'src/msplatform/execution/resources/resource_process_support.ps1')
# Evaluate the copied entrypoint's actual CPU expression, not a reimplementation.
$ast=[Management.Automation.Language.Parser]::ParseFile((Join-Path $Repo 'src/msplatform/execution/resources/host_execution_lease.ps1'),[ref]$null,[ref]$null)
$function=$ast.Find({param($n)$n-is[Management.Automation.Language.FunctionDefinitionAst]-and$n.Name-ceq'Get-HostResourceSnapshot'},$true)
$pairs=@($function.FindAll({param($n)$n-is[Management.Automation.Language.HashtableAst]},$true)|ForEach-Object{$_.KeyValuePairs}|Where-Object{$_.Item1.Extent.Text-ceq'cpu_percent'})
if($pairs.Count-ne1){throw 'Actual controlled CPU field is missing or ambiguous'}
foreach($load in @($null,[double]::NaN,-1.,101.)){
 $value=Invoke-Expression $pairs[0].Item2.Extent.Text
 if($null-eq$load){if($null-ne$value){throw 'Missing real CPU was covered'}}
 elseif([double]::IsNaN($load)){if(-not[double]::IsNaN($value)){throw 'Nonfinite real CPU was covered'}}
 elseif($value-ne$load){throw 'Illegal real CPU was covered'}
}
Write-Output 'CONTROLLED_CPU_INVALID_REAL_INPUTS_PRESERVED'
$policy=Get-Content (Join-Path $Repo 'src/msplatform/execution/resources/host_resource_policy.json') -Raw|ConvertFrom-Json
if($policy.cpu_admission_percent-ne95){throw 'Production CPU threshold changed'}
$budget=Get-HostResourceBudget -Role COMSOL -Stage postprocess
$lease=$null
try{
 $script:SoftwareFixtureCpuPercent=100
 $lease=Enter-HostResourceStage -Role COMSOL -Stage postprocess -RunId 'controlled-cpu' -Budget $budget -NoWait -NoEnvironment -WaitTimeoutSeconds 60
 if($lease.inherited-or$lease.status-cne'waiting'-or$lease.reason-cne'cpu_pressure'){throw 'Controlled high CPU bypassed COMSOL admission'}
 Write-Output 'CONTROLLED_CPU_RED=cpu_pressure'
 $snapshot=Get-HostResourceSnapshot
 $cost=100.*$budget.cpu_cores/$snapshot.logical_processors
 $script:SoftwareFixtureCpuPercent=95.-$cost/2.
 Write-Output ('CONTROLLED_CPU_HOST LOGICAL_PROCESSORS={0} REQUESTED_CORES={1}'-f$snapshot.logical_processors,$budget.cpu_cores)
 if(-not[double]::IsFinite($script:SoftwareFixtureCpuPercent)-or$script:SoftwareFixtureCpuPercent-lt0-or$script:SoftwareFixtureCpuPercent-ge95){throw 'No legal controlled headroom input for the actual CPU budget/host'}
 $lease=Receive-HostResourceStage -Lease $lease
 if($lease.status-cne'waiting'-or$lease.reason-cne'cpu_headroom'){throw 'COMSOL CPU headroom protection changed'}
 Write-Output 'CONTROLLED_CPU_RED=cpu_headroom'
 $token=$lease.token;$script:SoftwareFixtureCpuPercent=0
 $lease=Wait-HostResourceStage -Lease $lease
 if($lease.status-cne'acquired'-or$lease.token-cne$token){throw 'Low CPU did not acquire the original independent token'}
 $run=Join-Path $Root 'observed';$null=New-Item -ItemType Directory $run
 $limits=[pscustomobject]@{wall_clock_seconds=30;process_tree_working_set_bytes=2147483648L;minimum_system_available_memory_bytes=1073741824L;transient_run_directory_bytes=16777216}
 $observed=Invoke-ResourceBudgetedProcess -Limits $limits -RunDir $run -UsagePath (Join-Path $run 'usage.json') -FilePath $Python -ArgumentList @('-c','"print(123)"') -WorkingDirectory $Repo
 if($observed.exit_code-ne0-or$observed.root_process_id-le0-or$observed.root_process_started_at_utc_ticks-le0){throw 'Real managed Python process completion missing'}
 Write-Output ('CONTROLLED_CPU_REAL_PROCESS='+($observed|ConvertTo-Json -Depth 20 -Compress))
}finally{
 if($lease){$released=Exit-HostResourceStage -Lease $lease -PassThru;if($released.status-cne'released'-or$released.token-cne$lease.token){throw 'Independent COMSOL release unconfirmed'}}
}
$status=Get-HostResourceStatus
if(@($status.records|Where-Object token -eq $token).Count){throw 'Controlled fixture leaked its token'}
Write-Output 'CONTROLLED_CPU_GREEN=real_process_and_released'
""", encoding='utf-8')
            outcome = subprocess.run(['pwsh', '-NoProfile', '-File', str(script), str(source), sys.executable, str(root)],
                                     cwd=root, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=180,
                                     env=private_host_environment())
            self.assertEqual(outcome.returncode, 0, outcome.stdout+outcome.stderr)
            for marker in ('CONTROLLED_CPU_RED=cpu_pressure', 'CONTROLLED_CPU_RED=cpu_headroom',
                           'CONTROLLED_CPU_REAL_PROCESS=', 'CONTROLLED_CPU_GREEN=real_process_and_released',
                           'CONTROLLED_CPU_INVALID_REAL_INPUTS_PRESERVED',
                           'SOFTWARE_FIXTURE_CPU CONTROLLED='):
                self.assertIn(marker, outcome.stdout)
            print(outcome.stdout)

    def test_public_wrapper_creates_analysis_child_with_real_python_without_comsol(self):
        with tempfile.TemporaryDirectory(prefix='rf analysis spaces ') as directory:
            root = Path(directory)
            parent, manifest = parent_fixture(root)
            before = manifest.read_bytes()
            outcome, result_path, child = self.invoke(root, manifest)
            self.assertEqual(outcome.returncode, 0, outcome.stdout+outcome.stderr)
            result = json.loads(result_path.read_text(encoding='utf-8-sig'))
            self.assertEqual(result['status'], 'success')
            completion = json.loads((child/'results/store_worker_completion.json').read_text(encoding='utf-8-sig'))
            operations = completion['writer_completion']['operations']
            self.assertEqual([item['operation_id'] for item in operations], ['python-analysis-metrics', 'python-analysis-exit_plot'])
            for item in operations:
                self.assertTrue(item['observation']['exit_confirmed'])
                self.assertEqual(item['observation']['returncode'], 0)
                self.assertGreater(item['observation']['process_id'], 0)
                self.assertGreater(item['observation']['process_started_at_utc_ticks'], 0)
            self.assertIn(child.name, outcome.stdout)
            for name in ('metrics', 'exit_plot'):
                usage = json.loads((child/f'results/analysis_{name}_resource_usage.json').read_text(encoding='utf-8-sig'))
                self.assertEqual(usage['limits']['wall_clock_seconds'], 60)
                self.assertEqual(usage['limits']['process_tree_working_set_bytes'], 2147483648)
                self.assertIn('wall_clock_seconds', usage)
                self.assertIn('peak_process_tree_working_set_bytes', usage)
            metrics = json.loads((child/'results/finite_3d_transport_metrics.json').read_text(encoding='utf-8-sig'))
            self.assertEqual(metrics['source_binding']['mother_particle_ids'], [17])
            self.assertEqual(metrics['cases']['finite_3d_rf_on']['cohort_census']['counts'], dict(transmitted=0, lost=0, unknown=1))
            self.assertFalse((child/'results/finite_3d_transport.mph').exists())
            self.assertFalse((child/'logs/comsol_launcher_completion.json').exists())
            summary = json.loads((child/'summary.json').read_text(encoding='utf-8-sig'))
            self.assertEqual(summary['exit_state_plot_status'], 'not_applicable')
            self.assertEqual(summary['exit_state_plot_reason'], 'no_supported_exit_state_rows')
            self.assertFalse((child/'results/exit_state_diagnostics.png').exists())
            self.assertEqual(manifest.read_bytes(), before)
            self.assertTrue((parent/'results/particle_state__control.csv').exists())
            request = json.loads((child/'inputs/execution_request.json').read_text(encoding='utf-8-sig'))
            self.assertEqual(request['capacity']['committed_new_bytes'], 33554432)
            self.assertNotEqual(request['capacity']['committed_new_bytes'], 67108864)
            config = json.loads((child/'run_config.json').read_text(encoding='utf-8-sig'))
            self.assertNotIn('role', config)
            self.assertEqual(set(config['parameters']), {'analysis_only', 'reextract_from_model',
                                                        'design_profile_id', 'runtime_profile_id'})
            self.assertIs(config['parameters']['analysis_only'], True)
            self.assertIs(config['parameters']['reextract_from_model'], False)
            contribution = completion['configuration_contribution']
            self.assertEqual(Path(contribution['path']).name, 'rf_run_configuration.json')
            self.assertFalse(Path(contribution['path']).is_relative_to(child))
            self.assertFalse(Path(contribution['path']).exists())
            self.assertEqual(config['provenance']['parent_manifest_record']['path'], str(manifest))
            self.assertEqual(Path(config['provenance']['referenced_exports']['control_state']['path']),
                             parent/'results/particle_state__control.csv')
            forecast = json.loads((child/'results/analysis_payload_forecast.json').read_text(encoding='utf-8-sig'))
            self.assertEqual(forecast['referenced_native_and_csv_new_bytes'], 0)
            self.assertLess(forecast['required_new_bytes'], request['capacity']['committed_new_bytes'])
            before_child = (child/'run_manifest.json').read_bytes()
            from msplatform.storage import ArtifactStore
            store = ArtifactStore(root/'store')
            with store._db() as db:
                asset = db.execute('SELECT asset_id FROM native_run_ids WHERE run_id=?', (child.name,)).fetchone()[0]
            from msplatform.execution.context import load_environment
            context = load_environment(root/'environment.json', workspace=root/'workspace', profile='test')
            host = root/'host-context.json'
            write(host, {key: str(getattr(context, key)) for key in (
                'workspace', 'python_executable', 'powershell_executable', 'host_state_path', 'policy_path')})
            resume = subprocess.run([sys.executable, '-m', 'msplatform.cli', 'recover-store-stage',
                                     '--stage-asset-id', asset, '--host-context', str(host),
                                     '--artifact-root', str(store.root), '--project', 'rf_multipole_ion_optics',
                                     '--mode', 'resolved_design_transport'],
                                    cwd=root, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=300,
                                    env=dict(private_host_environment(), PYTHONPATH=str(root/'fixture_source/src')))
            self.assertEqual(resume.returncode, 0, resume.stdout+resume.stderr)
            self.assertEqual((child/'run_manifest.json').read_bytes(), before_child)
            self.assertEqual(manifest.read_bytes(), before)


    def test_real_evaluator_scientific_fail_preserves_valid_negative_data_and_nonzero_cli(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _, manifest = parent_fixture(root, fault='science_fail')
            before = manifest.read_bytes()
            outcome, result_path, child = self.invoke(root, manifest)
            self.assertNotEqual(outcome.returncode, 0)
            result = json.loads(result_path.read_text(encoding='utf-8-sig'))
            receipt = json.loads((child/'results/store_worker_completion.json').read_text(encoding='utf-8-sig'))
            self.assertEqual(receipt['status'], 'failed')
            self.assertEqual(result['execution_status'], 'completed')
            self.assertEqual(result['data_validity'], 'valid')
            self.assertEqual(result['scientific_result'], 'FAIL')
            self.assertIn(child.name, outcome.stdout)
            completion = json.loads((child/'results/store_worker_completion.json').read_text(encoding='utf-8-sig'))
            self.assertEqual(completion['writer_completion']['operations'][-1]['observation']['returncode'], 1)
            self.assertEqual(result['failure_stage'], 'scientific_evaluation')
            self.assertIn('minimum_primary_transmission', result['failure_reason'])
            self.assertEqual(result['recovery_action'], 'inspect_negative_result_or_start_explicit_new_study')
            summary = json.loads((child/'summary.json').read_text(encoding='utf-8-sig'))
            self.assertEqual(summary['scientific_failed_checks'], ['minimum_primary_transmission'])
            decision = json.loads((child/'results/evidence_evaluation.json').read_text(encoding='utf-8-sig'))
            self.assertIs(decision['checks']['minimum_primary_transmission'], False)
            self.assertIs(decision['checks']['minimum_transmission_improvement'], True)
            self.assertEqual(manifest.read_bytes(), before)
            self.assertFalse((child/'results/finite_3d_transport.mph').exists())

    def test_source_mismatch_fails_real_analysis_without_changing_parent(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _, manifest = parent_fixture(root, fault='mother')
            before = manifest.read_bytes()
            outcome, result, child = self.invoke(root, manifest)
            self.assertNotEqual(outcome.returncode, 0)
            self.assertIn('source IDs differ from frozen particle source', outcome.stdout+outcome.stderr)
            receipt = json.loads((child/'results/store_worker_completion.json').read_text(encoding='utf-8-sig'))
            self.assertEqual(receipt['status'], 'failed')
            self.assertEqual(manifest.read_bytes(), before)
            self.assertFalse((child/'results/finite_3d_transport.mph').exists())

    def test_legacy_whole_native_pass_derives_stage_from_its_original_frozen_producer(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _, manifest = parent_fixture(root, fault='legacy_pass_no_timing')
            before = manifest.read_bytes()
            code = r"""
param($Repo,$Python,$Manifest)
$ErrorActionPreference='Stop'
. (Join-Path $Repo 'src/msplatform/execution/resources/run_artifact_support.ps1')
$ast=[Management.Automation.Language.Parser]::ParseFile((Join-Path $Repo 'src/msplatform/applications/resources/run_finite_3d_transport.ps1'),[ref]$null,[ref]$null)
$function=@($ast.FindAll({param($node)$node-is[Management.Automation.Language.FunctionDefinitionAst]-and$node.Name-ceq'Get-FiniteComsolAnalysisSource'},$true))
if($function.Count-ne1){throw 'source admission function is ambiguous'}
Invoke-Expression $function[0].Extent.Text
$source=Get-FiniteComsolAnalysisSource -ManifestPath $Manifest -Python $Python -RepoRoot $Repo
$source.stage_evidence|ConvertTo-Json -Depth 20 -Compress
"""
            script = root/'read-original-stage.ps1'
            script.write_text(code, encoding='utf-8')
            outcome = subprocess.run(['pwsh', '-NoProfile', '-File', str(script), str(REPO), sys.executable, str(manifest)],
                                     capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=root, timeout=300, env=private_host_environment())
            self.assertEqual(outcome.returncode, 0, outcome.stdout+outcome.stderr)
            evidence = json.loads(outcome.stdout.strip().splitlines()[-1])
            self.assertEqual(evidence['basis'], 'frozen_producer_whole_native_PASS_MODEL_SAVED_and_bound_exports')
            self.assertEqual(manifest.read_bytes(), before)

    def test_analysis_requires_own_budget_and_rejects_insufficient_new_payload_before_native_work(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            absent = subprocess.run(self.cli(root, '-AnalyzeOnly', '-ParentManifestPath', 'must-not-open.json'),
                                    capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=REPO,
                                    timeout=300, env=dict(private_host_environment(), PYTHONPATH=str(REPO/'src')))
        self.assertNotEqual(absent.returncode, 0)
        self.assertIn('--budget', absent.stdout+absent.stderr)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _, manifest = parent_fixture(root)
            before = manifest.read_bytes()
            outcome, result, child = self.invoke(root, manifest, transient=1)
            self.assertNotEqual(outcome.returncode, 0)
            self.assertIn('new-payload budget is insufficient', outcome.stdout+outcome.stderr)
            summary = json.loads(result.read_text(encoding="utf-8-sig"))
            receipt = json.loads((child / "results/store_worker_completion.json").read_text(encoding="utf-8-sig"))
            self.assertEqual((summary["failure_stage"], receipt["status"], receipt["writers_stopped"]), ("prepare", "failed", True))
            refusal = summary["admission_failure"]
            self.assertEqual(refusal, receipt["summary"]["admission_failure"])
            self.assertEqual(refusal["authorized_new_bytes"], 1)
            self.assertGreater(refusal["required_new_bytes"], 1)
            self.assertEqual(receipt["writer_completion"], {"operations": [], "resource_releases": []})
            self.assertNotIn("configuration_contribution", receipt)
            request = json.loads((child / "inputs/execution_request.json").read_text(encoding="utf-8-sig"))
            self.assertEqual(request["capacity"]["committed_new_bytes"], 1)
            self.assertEqual(json.loads((child / "run_manifest.json").read_text(encoding="utf-8-sig"))["status"], "failed")
            self.assertFalse((child / "logs/comsol_launcher_completion.json").exists())
            self.assertFalse(list((child / "results").glob("*.parquet")))
            self.assertEqual(manifest.read_bytes(), before)

    def test_public_wrapper_rejects_scientific_override_before_parent_or_solver_work(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            budget = root/'budget.json'
            write(budget, engineering_budget())
            outcome = subprocess.run(self.cli(root, '-AnalyzeOnly', '-ParentManifestPath', 'must-not-be-opened.json',
                                              '-EngineeringBudgetPath', str(budget), '-EvidenceContractPath', 'today.json'),
                                     capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=REPO,
                                     timeout=300, env=dict(private_host_environment(), PYTHONPATH=str(REPO/'src')))
        self.assertNotEqual(outcome.returncode, 0)
        self.assertIn('unrecognized arguments: -EvidenceContractPath', outcome.stdout+outcome.stderr)

    def test_missing_exports_and_unknown_writer_reject_before_native_work(self):
        for fault, reason in (
                ('missing', 'REEXTRACTION_REQUIRED'),
                ('unknown', 'Native writer observation lacks its actual process or bound release'),
                ('native_incomplete', 'TRANSPORT_STAGE_EVIDENCE_MISSING')):
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                _, manifest = parent_fixture(root, fault=fault)
                before = manifest.read_bytes()
                outcome, result, child = self.invoke(root, manifest)
                self.assertNotEqual(outcome.returncode, 0)
                self.assertIn(reason.lower(), (outcome.stdout+outcome.stderr).lower())
                failed_summary = json.loads(result.read_text(encoding='utf-8-sig'))
                if fault == 'unknown':
                    self.assertIn('Native writer observation lacks its actual process or bound release',
                                  failed_summary['failure_reason'])
                    self.assertFalse((child/'results/store_worker_completion.json').exists())
                else:
                    self.assertEqual(failed_summary['failure_stage'], 'prepare')
                self.assertEqual(json.loads((child/'run_manifest.json').read_text(encoding='utf-8-sig'))['status'], 'failed')
                self.assertFalse((child/'logs/comsol_launcher_completion.json').exists())
                self.assertEqual(manifest.read_bytes(), before)

    def test_observer_unknown_exit_keeps_writer_unknown_and_original_error(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script = root/'unknown-observer.ps1'
            script.write_text(r"""
param($Repo,$Root)
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
. (Join-Path $Repo 'src/msplatform/execution/resources/run_artifact_support.ps1')
$ast=[Management.Automation.Language.Parser]::ParseFile((Join-Path $Repo 'src/msplatform/applications/resources/run_finite_3d_transport.ps1'),[ref]$null,[ref]$null)
$functions=@($ast.FindAll({param($node)$node-is[Management.Automation.Language.FunctionDefinitionAst]-and$node.Name-in@('Invoke-FiniteComsolAnalysis','Invoke-FiniteComsolAnalysisProcess')},$true))
if($functions.Count-ne2){throw 'Actual shared analysis functions missing'}
foreach($function in $functions){Invoke-Expression $function.Extent.Text}
function Invoke-ResourceBudgetedProcess {
 param($Limits,$RunDir,$UsagePath,$FilePath,$ArgumentList,$WorkingDirectory,$Environment,$RedirectStandardOutput,$RedirectStandardError)
 $failure=[Exception]::new('ACTUAL_OBSERVER_EXIT_UNKNOWN')
 $failure.Data['observed_process_exit_confirmed']=$false
 $failure.Data['observed_process_returncode']=$null
 throw $failure
}
$workerPackage=@{run_directory=$Root;result_path=(Join-Path $Root 'stable-result.json')}
$workerState=@{host_lease=@{token='observer-fixture'};writer_unknown=$false;timer=[Diagnostics.Stopwatch]::StartNew()}
$codeRoot=$Repo;$python='not-started';$events='unused';$primaryState='unused';$controlState='unused';$resolved='unused';$numerics='unused'
try{Invoke-FiniteComsolAnalysis -OwnerContext $workerPackage -OwnerState $workerState -CodeRoot $Repo -Python $python -ResultDir $Root -Summary unused -AnalysisLimits ([pscustomobject]@{wall_clock_seconds=60})}catch{$primary=$_.Exception.Message}
if($primary-cne'ACTUAL_OBSERVER_EXIT_UNKNOWN'){throw "Original observer error masked: $primary"}
if(-not$workerState.writer_unknown){throw 'Unknown Python exit became stopped'}
if($workerState.analysis_operations.Count){throw 'Unknown Python exit fabricated completion'}
Write-Output 'UNKNOWN_WRITER_PRESERVED'
""", encoding='utf-8')
            outcome = subprocess.run(['pwsh', '-NoProfile', '-File', str(script), str(REPO), str(root)],
                                     capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=REPO, timeout=300, env=private_host_environment())
            self.assertEqual(outcome.returncode, 0, outcome.stdout+outcome.stderr)
            self.assertIn('UNKNOWN_WRITER_PRESERVED', outcome.stdout)

    def test_saved_solution_admission_uses_raw_stage_without_csv_and_requires_original_mapping(self):
        for fault, valid in [('raw_saved', True), ('raw_saved_no_mapping', False)]:
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                parent, manifest = parent_fixture(root, fault=fault)
                before = manifest.read_bytes()
                script = root/'read-raw-stage.ps1'
                script.write_text(r"""
param($Repo,$Python,$Manifest)
$ErrorActionPreference='Stop'
. (Join-Path $Repo 'src/msplatform/execution/resources/run_artifact_support.ps1')
$ast=[Management.Automation.Language.Parser]::ParseFile((Join-Path $Repo 'src/msplatform/applications/resources/run_finite_3d_transport.ps1'),[ref]$null,[ref]$null)
$function=@($ast.FindAll({param($node)$node-is[Management.Automation.Language.FunctionDefinitionAst]-and$node.Name-ceq'Get-FiniteComsolAnalysisSource'},$true))
Invoke-Expression $function[0].Extent.Text
$source=Get-FiniteComsolAnalysisSource -ManifestPath $Manifest -Python $Python -RepoRoot $Repo -ReextractFromModel
$source.stage_evidence|ConvertTo-Json -Depth 20 -Compress
""", encoding='utf-8')
                outcome = subprocess.run(['pwsh', '-NoProfile', '-File', str(script), str(REPO), sys.executable, str(manifest)], capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=REPO, timeout=300, env=private_host_environment())
                if valid:
                    self.assertEqual(outcome.returncode, 0, outcome.stdout+outcome.stderr)
                    evidence = json.loads(outcome.stdout.strip().splitlines()[-1])
                    self.assertEqual(evidence['basis'], 'frozen_producer_two_cases_and_raw_save')
                else:
                    self.assertNotEqual(outcome.returncode, 0)
                    self.assertIn('SAVED_SOLUTION_REEXTRACTION_DEPENDENCY_MISSING', outcome.stdout+outcome.stderr)
                self.assertEqual(manifest.read_bytes(), before)
                self.assertFalse((parent/'results/particle_events.csv').exists())

    def test_saved_extraction_uses_real_wrapper_observation_and_explicit_context_without_native_solver(self):
        # Only commercial launcher is inert; actual owner function, Python science
        # projection, process observer, host release and writer proof are exercised.
        import hashlib
        import sqlite3
        from contextlib import closing
        from tests.contracts.test_support import fixture_process

        # One test-owned diagnostic set, not a production resource policy.
        def save_cold_records(destination, root, run):
            records = []
            remaining = 2097152
            selected = [run/'run_config.json', run/'results/saved_extraction_resource_usage.json',
                        run/'logs/saved_extraction.stdout.log', run/'logs/saved_extraction.stderr.log',
                        run/'logs/comsol_launcher_completion.json', run/'logs/comsol_saved_extraction.txt',
                        run/'inputs/saved_extraction_host_budgets.json',
                        run/'inputs/saved_extraction_binding.json', run/'inputs/saved_extraction_request.json',
                        root/'watchdog.jsonl', root/'watchdog-selfcheck.jsonl', root/'watchdog-source-identity.json',
                        root/'watchdog-instrumentation.diff', root/'watchdog-observer.ps1',
                        root/'watchdog-selfcheck-secondary.json', root/'watchdog-secondary.json']
            for index, path in enumerate(selected):
                entry = dict(path=str(path), exists=path.is_file())
                if path.is_file():
                    limit = min(1048576 if path.name == 'watchdog.jsonl' else 131072, remaining)
                    with path.open('rb') as stream:
                        payload = stream.read(limit)
                    name = f'cold-{index:02d}-{path.name}'
                    (destination/name).write_bytes(payload)
                    entry.update(saved=name, original_bytes=path.stat().st_size,
                                 saved_bytes=len(payload), truncated=path.stat().st_size>len(payload),
                                 saved_sha256=hashlib.sha256(payload).hexdigest())
                    remaining -= len(payload)
                records.append(entry)
            host = dict(path=str(root/'host.sqlite3'), exists=(root/'host.sqlite3').is_file())
            if host['exists']:
                # A bounded read transaction, not a byte-copy of a potentially
                # active SQLite/WAL pair and not an authoritative cleanup receipt.
                with closing(sqlite3.connect((root/'host.sqlite3').as_uri()+'?mode=ro', uri=True, timeout=.2)) as db:
                    tables = db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchmany(9)
                    host['tables'] = []
                    for (table,) in tables[:8]:
                        rows = db.execute('SELECT * FROM "'+table.replace('"','""')+'" LIMIT 17').fetchall()
                        host['tables'].append(dict(name=table, rows=rows[:16], truncated=len(rows)>16))
                    host['table_list_truncated'] = len(tables)>8
            aliases = []
            if (root/'e').is_dir():
                for path in sorted((root/'e').iterdir())[:8]:
                    aliases.append(dict(path=str(path), exists=path.exists(), target=str(path.resolve())))
            # Defensive output caps keep malformed diagnostic data visible without
            # copying PA/MPH, a whole temp tree, or unbounded database state.
            for name, document, cap in [('cold-records.json', records, 32768),
                                        ('cold-host-state.json', host, 131072),
                                        ('cold-alias-state.json', aliases, 32768)]:
                payload = json.dumps(document, indent=2, default=str).encode('utf-8')
                if len(payload)>cap:
                    payload = json.dumps(dict(truncated=True, original_bytes=len(payload),
                                              reason='diagnostic_output_cap')).encode('utf-8')
                (destination/name).write_bytes(payload)
            extra_names = [row['saved'] for row in records if 'saved' in row]
            extra_names += ['cold-records.json', 'cold-host-state.json', 'cold-alias-state.json']
            identities = []
            for name in extra_names:
                payload = (destination/name).read_bytes()
                identities.append(dict(path=name, bytes=len(payload),
                                       sha256=hashlib.sha256(payload).hexdigest()))
            (destination/'cold-extra-identities.json').write_text(
                json.dumps(identities, indent=2)+'\n', encoding='utf-8')

        timeline_ps = r"""
function Write-ColdFixtureEvent {
 param([string]$Event)
 $record=@{event=$Event;pid=$PID;monotonic_ticks=[Diagnostics.Stopwatch]::GetTimestamp();
   monotonic_frequency=[Diagnostics.Stopwatch]::Frequency}
 try {
  [IO.File]::AppendAllText($env:RF_COLD_FIXTURE_EVENTS,$Event+"`n",[Text.UTF8Encoding]::new($false))
  [IO.File]::AppendAllText($env:RF_COLD_FIXTURE_TIMELINE,($record|ConvertTo-Json -Compress)+"`n",[Text.UTF8Encoding]::new($false))
 } catch {
  # A secondary event-write failure cannot replace actual wrapper/launcher error.
  [Console]::Error.WriteLine('RF_COLD_DIAGNOSTIC_SECONDARY='+$_.Exception.Message)
 }
}
"""
        with tempfile.TemporaryDirectory(prefix='cold extraction spaces ') as directory:
            root = Path(directory)
            run = root/('deep-'+'a'*65)/('deep-'+'b'*65)/('deep-'+'c'*65)/'run'
            code = run/'inputs/code'
            for relative in ('src/msplatform/execution/resources/host_execution_lease.ps1', 'src/msplatform/execution/resources/host_resource_policy.json',
                             'src/msplatform/execution/host_resource_scheduler.py', 'src/msplatform/execution/resources/require_powershell7.ps1'):
                target = code/relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(REPO/relative, target)
            copy_scientific_core(REPO, code)
            install_controlled_cpu_snapshot(REPO, code)
            (run/'inputs').mkdir(parents=True, exist_ok=True)
            (run/'results').mkdir()
            (run/'logs').mkdir()
            write(run/'run_config.json', dict(inputs={}, provenance={}))
            design = dict(role='multipole_resolved_design_do_not_edit', resolved_sha256='FROZEN',
                          particle_source=dict(charge_state=1), axial_drive=dict(topology='none'),
                          drive=dict(waveform='cosine', frequency_Hz=123, phase_rad=.7),
                          geometry_mm=dict(rod_z_min=2, rod_z_max=8, enclosure=dict(model='bare'),
                            numerical_domain=dict(working_region_radius_mm=3),
                            observations=dict(release_plane_z_mm=1, handoff_plane_z_mm=9, census_plane_z_mm=10, acceptance_radius_mm=4),
                            enclosure_layout=dict(ports={name:dict(center_mm=[0, 0, z], cross_section=dict(shape='open_rod_envelope', inscribed_radius_mm=5))
                                                         for name, z in [('mechanical_entrance', 2), ('mechanical_exit', 8)]})))
            metadata = dict(role='multipole_canonical_particle_source_metadata', parent_resolved_design_sha256='FROZEN',
                            particle_count=1, mass_amu=100, charge_state=1)
            frozen = {}
            for name, value in [('multipole_resolved_design', design), ('solver_numerics', dict(role='multipole_comsol_solver_numerics', trajectory=dict(rf_steps_per_period=80, maximum_global_time_us=8))), ('particle_source_metadata', metadata)]:
                frozen[name] = str(root/(name+'.json'))
                write(Path(frozen[name]), value)
            source = root/'source.csv'
            table(source, [dict(particle_id=17, birth_time_s=0)])
            frozen_metadata = Path(frozen['particle_source_metadata'])
            metadata.update(schema_version=1, source_storage_format='csv',
                            source_sha256=file_record(source)['sha256'])
            write(frozen_metadata, metadata)
            from tests.components.rf_multipole_ion_optics.analysis.test_comsol_finite_typed_wires import ID, write_fixture_wires
            wires = write_fixture_wires(root/'software-wire-fixture')
            for wire in wires.values():
                wire.write_text(wire.read_text(encoding='utf-8').replace(str(ID), '17'), encoding='utf-8')
            from msplatform.io.comsol_finite_observations import RELEASE_MAPPING_FORMAT, publish_release_mapping_wire
            mapping_wire = root/'mapping.native.json'
            write(mapping_wire, dict(native_scope='complete_cohort', native_order=1, source_ids=17,
                                     source_birth_s=0, source_weight=None, release_group_count=1))
            mapping = root/'mapping.parquet'
            publish_release_mapping_wire(mapping_wire, mapping)
            mapping_wire.unlink()
            mapping_record = dict(file_record(mapping), format=RELEASE_MAPPING_FORMAT)
            model = root/'original.mph'
            model.write_bytes(b'INERT_NATIVE_BOUNDARY_SENTINEL_NEVER_OPEN')
            before = model.read_bytes()
            fixture = dict(frozen=frozen, wires={key:str(path) for key,path in wires.items()},
                           source=dict(inputs=dict(particle_source=dict(path=str(source))),
                           exports=dict(model=dict(path=str(model)), mapping=mapping_record)))
            write(root/'fixture.json', fixture)
            launcher = code/'src/msplatform/adapters/comsol/launcher/run_comsol_r2025b.ps1'
            launcher.parent.mkdir(parents=True, exist_ok=True)
            resolver = REPO/'src/msplatform/adapters/comsol/launcher/resolve_comsol_64.ps1'
            (launcher.parent/'resolve_comsol_64.ps1').write_text(resolver.read_text(encoding='utf-8') +
                "\nfunction Get-Comsol64Launcher { Join-Path $PSScriptRoot 'inert.exe' }\n"
                "function Get-MatlabR2025bRoot { $PSScriptRoot }\n", encoding='utf-8')
            launcher.write_text(r"""
param($HostContextJson,$WorkingDirectory,$ComsolLauncherPath,$MatlabRootPath,$TaskScript,$ReportPath,$StartupAttempts,$RunId,$RunDir,$CompletionPath,$ResourceBudgets)
$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot '../../../../../src/msplatform/execution/resources/host_execution_lease.ps1') -HostContext (ConvertFrom-Json -InputObject $HostContextJson -AsHashtable)
$request=Get-Content -LiteralPath $env:RF_FINITE_REEXTRACTION_REQUEST -Raw|ConvertFrom-Json
if($ResourceBudgets.solver.memory_bytes-ne2147483648){throw 'EXPLICIT_HOST_BUDGET_LOST'}
if($request.context.acceptance.exit_interface.cross_section.shape-cne'open_rod_envelope'){throw 'OPEN_PORT_CHANGED'}
if($request.context.geometry.census_plane_z-ne10){throw 'FROZEN_GEOMETRY_LOST'}
$wire=Get-Content -LiteralPath $request.mapping_path -Raw|ConvertFrom-Json
if($request.mapping_path -cne (Join-Path (Split-Path -Parent $env:RF_FINITE_REEXTRACTION_REQUEST) 'saved_extraction_release_mapping.json')-or
   $wire.native_scope-cne'complete_cohort'-or$wire.source_ids[0]-ne17-or$wire.native_order[0]-ne1-or
   $wire.source_birth_s[0]-ne0-or$null-ne$wire.source_weight[0]-or$request.context.source_ids[0]-ne17){
  throw 'FROZEN_RELEASE_MAPPING_LOST_OR_EXPOSED'
}
if(-not(Test-Path -LiteralPath $TaskScript)){throw 'FROZEN_TASK_MISSING'}
if($RunDir-cne(Split-Path -Parent (Split-Path -Parent $ReportPath))-or$RunDir.Length-gt260){throw 'OWNER_EXECUTION_RUN_ROOT_LOST'}
$taskText=Get-Content -LiteralPath $TaskScript -Raw
if($taskText-notmatch 'EXTRACTION_RECEIPT_JSON=%s\\n.*jsonencode\(receipt\)'){throw 'ACTUAL_RETURN_RECEIPT_NOT_RECORDED'}
if($TaskScript.Length-gt260-or$ReportPath.Length-gt260-or$env:RF_FINITE_REEXTRACTION_REQUEST.Length-gt260){throw 'NATIVE_PATH_NOT_PROJECTED'}
foreach($path in $request.context.outputs.PSObject.Properties.Value){if($path.Length-gt260){throw 'OUTPUT_PATH_NOT_PROJECTED'}}
$lease=Enter-HostResourceStage -Role COMSOL -Stage postprocess -RunId $RunId -Budget $ResourceBudgets.postprocess
$fixtureWires=ConvertFrom-Json -InputObject $env:RF_INERT_COLD_FIXTURE_WIRES -AsHashtable
foreach($field in $request.context.outputs.PSObject.Properties){
 Copy-Item -LiteralPath $fixtureWires[$field.Name] -Destination $field.Value
}
$extraction=@{primary=@{mphparticle_calls=14;windows=28;api_logical_windows=2};control=@{mphparticle_calls=14;windows=28;api_logical_windows=2};native_solves=0;parent_model_saved=$false}|ConvertTo-Json -Depth 6 -Compress
Set-Content -LiteralPath $ReportPath -Value "TASK=MULTIPOLE_FINITE_SAVED_EXTRACTION`nCHECKPOINT=PARTICLE_EXPORT_COMPLETE`nNATIVE_SOLVES=0`nPARENT_MODEL_SAVED=false`nEXTRACTION_RECEIPT_JSON=$extraction`nSTATUS=PASS"
$release=Exit-HostResourceStage -Lease $lease -PassThru
@{schema_version=1;role='comsol_launcher_completion';run_id=$RunId;operations=@();host_release=@{inherited=$false;token=$lease.token;result=$release;error=$null}}|ConvertTo-Json -Depth 20|Set-Content -LiteralPath $CompletionPath
if($env:RF_INERT_COLD_LAUNCHER_FAIL-eq'1'){[Console]::Error.WriteLine('INERT_COLD_LAUNCHER_FAILURE');exit 7}
""", encoding='utf-8')
            launcher_text = launcher.read_text(encoding='utf-8')
            launcher_text = launcher_text.replace("$ErrorActionPreference='Stop'",
                timeline_ps+"\n$ErrorActionPreference='Stop'\nWrite-ColdFixtureEvent 'launcher.begin'", 1)
            launcher_text = launcher_text.replace(
                "$lease=Enter-HostResourceStage -Role COMSOL -Stage postprocess -RunId $RunId -Budget $ResourceBudgets.postprocess",
                "Write-ColdFixtureEvent 'launcher.lease.begin'\n"
                "$lease=Enter-HostResourceStage -Role COMSOL -Stage postprocess -RunId $RunId -Budget $ResourceBudgets.postprocess\n"
                "Write-ColdFixtureEvent 'launcher.lease.end'", 1)
            launcher_text = launcher_text.replace("$release=Exit-HostResourceStage -Lease $lease -PassThru",
                "Write-ColdFixtureEvent 'launcher.release.begin'\n"
                "$release=Exit-HostResourceStage -Lease $lease -PassThru\n"
                "Write-ColdFixtureEvent 'launcher.release.end'", 1)
            launcher_text = launcher_text.replace("if($env:RF_INERT_COLD_LAUNCHER_FAIL-eq'1')",
                "Write-ColdFixtureEvent 'launcher.completion.saved'\n"
                "if($env:RF_INERT_COLD_LAUNCHER_FAIL-eq'1')", 1)
            launcher.write_text(launcher_text, encoding='utf-8')
            script = root/'exercise-cold.ps1'
            script.write_text(r"""
param($Repo,$Python,$Root)
$ErrorActionPreference='Stop'
. (Join-Path $Repo 'src/msplatform/execution/resources/run_artifact_support.ps1')
. (Join-Path $Repo 'src/msplatform/execution/resources/rf_store_worker.ps1')
. (Join-Path $Repo 'src/msplatform/execution/resources/resource_process_support.ps1')
$env:SIMULATION_PYTHON_EXE=$Python
$env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH=Join-Path $Root 'host.sqlite3'
. (Join-Path $Repo 'src/msplatform/execution/resources/host_execution_lease.ps1') -HostContext @{workspace=$Root;python_executable=$Python;host_state_path=$env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH;policy_path=(Join-Path $Repo 'src/msplatform/execution/resources/host_resource_policy.json')}
$ast=[Management.Automation.Language.Parser]::ParseFile((Join-Path $Repo 'src/msplatform/applications/resources/run_finite_3d_transport.ps1'),[ref]$null,[ref]$null)
$ast.FindAll({param($node)$node-is[Management.Automation.Language.FunctionDefinitionAst]},$true)|ForEach-Object{Invoke-Expression $_.Extent.Text}
$fixture=Get-Content -LiteralPath (Join-Path $Root 'fixture.json') -Raw|ConvertFrom-Json -AsHashtable
$env:RF_INERT_COLD_FIXTURE_WIRES=($fixture.wires|ConvertTo-Json -Compress)
$state=@{native_attempted=$false;wrapper_observation=$null;host_lease=$null;writer_unknown=$false;phase_timings=@{};timer=[Diagnostics.Stopwatch]::StartNew()}
$run=Get-ChildItem -LiteralPath $Root -Directory -Recurse|Where-Object{$_.Name-eq'run'}|Select-Object -ExpandProperty FullName
$scratch=Join-Path $Root ('work/'+('c'*32));New-Item -ItemType Directory -Path $scratch -Force|Out-Null
$package=[pscustomobject]@{native_work=$scratch;artifact_run_dir=$run;run_dir=$run;execution_alias=$null;execution_path_capacity=$null;python=$Python;path_context=@{execution_root=(Join-Path $Root 'e');artifact_root=$Root;host_resource_state_path=$env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH}}
$draft=Join-Path $scratch 'rf_run_configuration.json'
Write-RunJson -Path $draft -Value @{inputs=@{};provenance=@{}}
$package|Add-Member -NotePropertyName configuration_contribution -NotePropertyValue $draft
$publicBefore=(Get-FileHash -LiteralPath (Join-Path $run 'run_config.json')).Hash
$context=@{run_directory=$run;package=$package}
$limits=[pscustomobject]@{wall_clock_seconds=60;process_tree_working_set_bytes=2147483648L;minimum_system_available_memory_bytes=1;transient_run_directory_bytes=33554432}
$result=Invoke-FiniteComsolSavedExtraction -Context $context -State $state -Source $fixture.source -Frozen $fixture.frozen -CodeRoot (Join-Path $run 'inputs/code') -Python $Python -RunId 'inert-cold-wiring' -Limits $limits
$contribution=Get-Content -LiteralPath $draft -Raw|ConvertFrom-Json -AsHashtable
if(@($contribution.inputs.Keys).Count-ne3-or-not($contribution.inputs.saved_extraction_request-and$contribution.inputs.saved_extraction_task-and$contribution.inputs.saved_extraction_host_budgets)){throw 'SAVED_EXTRACTION_CONFIGURATION_EVIDENCE_LOST'}
if((Get-FileHash -LiteralPath (Join-Path $run 'run_config.json')).Hash-cne$publicBefore){throw 'PUBLIC_CONFIGURATION_CHANGED_BY_WORKER'}
if(@($result.required).Count-eq0){throw 'SAVED_PARTICLE_REQUIRED_OUTPUT_BINDING_LOST'}
$completion=Get-FiniteComsolWriterCompletion -State $state -RunId 'inert-cold-wiring'
if($state.analysis_operations.Count-ne1-or$state.analysis_operations[0].operation_id-ne'python-analysis-transport_tables'){throw 'COLD_TYPED_CONVERTER_OBSERVATION_MISSING'}
Close-FiniteComsolStage -State $state
$alias=$package.execution_alias
$env:RF_INERT_COLD_LAUNCHER_FAIL='1'
$negativeState=@{native_attempted=$false;wrapper_observation=$null;host_lease=$null;writer_unknown=$false;phase_timings=@{};timer=[Diagnostics.Stopwatch]::StartNew()}
$caught=$null;try{Invoke-FiniteComsolSavedExtraction -Context $context -State $negativeState -Source $fixture.source -Frozen $fixture.frozen -CodeRoot (Join-Path $run 'inputs/code') -Python $Python -RunId 'inert-cold-wiring' -Limits $limits}catch{$caught=$_}
if($null-eq$caught-or$caught.Exception.Message-notlike'*Saved-solution extraction failed; no solve was requested.*'){throw 'Actual wrapper failure was swallowed or replaced'}
Remove-Item Env:RF_INERT_COLD_LAUNCHER_FAIL
# The real projector must come from this selected snapshot, never host/author code.
$projector=Join-Path $run 'inputs/code/src/msplatform/components/rf_multipole/finite_extraction.py'
$projectorHash=(Get-FileHash -LiteralPath $projector -Algorithm SHA256).Hash
$originCheck='import sys;from pathlib import Path;import msplatform.components.rf_multipole.finite_extraction as m;assert Path(m.__file__).resolve()==Path(sys.argv[1]).resolve()'
Invoke-RunToolRootContext -RepoRoot (Join-Path $package.run_dir 'inputs/code') -Operation {
 & $Python -B -c $originCheck $projector
 if($LASTEXITCODE-ne0){throw 'SELECTED_PROJECTOR_ORIGIN_LOST'}
}
$missingProjector=$projector+'.missing'
Move-Item -LiteralPath $projector -Destination $missingProjector
try {
 $missingCaught=$null
 try {Invoke-FiniteComsolSavedExtraction -Context $context -State $state -Source $fixture.source -Frozen $fixture.frozen -CodeRoot (Join-Path $run 'inputs/code') -Python $Python -RunId 'inert-cold-wiring' -Limits $limits} catch {$missingCaught=$_}
 if($null-eq$missingCaught-or$missingCaught.Exception.Message-notlike'*Saved extraction context cannot be projected from original frozen authority.*'){throw 'MISSING_SELECTED_PROJECTOR_ACCEPTED'}
} finally {Move-Item -LiteralPath $missingProjector -Destination $projector}
if((Get-FileHash -LiteralPath $projector -Algorithm SHA256).Hash-cne$projectorHash){throw 'SELECTED_PROJECTOR_BYTES_CHANGED'}
Remove-ManagedExecutionAlias -ExecutionAlias $package.execution_alias -TargetDirectory $package.artifact_run_dir
@{completion=$completion;state=$state;result=$result;negative_observation=$negativeState.wrapper_observation;removed_alias=$alias;alias_exists=(Test-Path -LiteralPath $alias)}|ConvertTo-Json -Depth 30 -Compress
""", encoding='utf-8')
            script_text = script.read_text(encoding='utf-8')
            parameter = 'param($Repo,$Python,$Root)'
            gate = (parameter+"\nif([Console]::In.ReadLine()-cne'"+
                    fixture_process.ACK.decode('ascii').strip()+"'){throw 'FIXTURE_OWNERSHIP_ACK_REQUIRED'}\n"+
                    timeline_ps+"\nWrite-ColdFixtureEvent 'script.acknowledged'")
            script_text = script_text.replace(parameter, gate, 1)
            # Diagnostic-only copy of the current public function; no liveness policy edits.
            from msplatform.execution.resources import resource_path
            public_path = resource_path('resource_process_support.ps1')
            public_text = public_path.read_text(encoding='utf-8-sig')
            function_start = 'function Invoke-ResourceBudgetedProcess {'
            if public_text.count(function_start) != 1:
                raise AssertionError('Current public observer span is not unique')
            begin = public_text.index(function_start)
            end = public_text.find('\nfunction ', begin+len(function_start))
            if end == -1:  # Canonical process resource ends with this function.
                end = len(public_text)
            original_observer = public_text[begin:end]
            instrumented_observer = original_observer
            diagnostic_edits = [('    while($managedActive){', '    while($managedActive){\n      Write-WaitDiagnostic sample.begin $process'), ('      $trackedProcessIds=@($sample.tracked_process_ids)', '      Write-WaitDiagnostic sample.end $process $sample\n      $trackedProcessIds=@($sample.tracked_process_ids)'), ('      $managedActive=Test-RepositoryManagedProcessIsActive', '      Write-WaitDiagnostic liveness.begin $process $sample\n      $managedActive=Test-RepositoryManagedProcessIsActive'), ('      $observed=Update-RepositoryProcessObservation', '      Write-WaitDiagnostic liveness.end $process $sample $managedActive\n      Write-WaitDiagnostic update.begin $process $sample $managedActive\n      $observed=Update-RepositoryProcessObservation'), ('      if($observed.physical_danger-and$managedActive){', '      Write-WaitDiagnostic update.end $process $sample $managedActive\n      if($observed.physical_danger-and$managedActive){'), ('\n    $process.WaitForExit();$rootExitConfirmed=$process.HasExited', '\n    Write-WaitDiagnostic wait.begin $process $sample\n    $process.WaitForExit();$rootExitConfirmed=$process.HasExited\n    Write-WaitDiagnostic wait.end $process $sample'), ('    $null=Update-RepositoryProcessObservation -Observation $observation -Sample $sample -Final', '    Write-WaitDiagnostic final_update.begin $process $sample\n    $null=Update-RepositoryProcessObservation -Observation $observation -Sample $sample -Final\n    Write-WaitDiagnostic final_update.end $process $sample'), ('        $process.WaitForExit();$rootExitConfirmed=$process.HasExited', '        Write-WaitDiagnostic finally_wait.begin $process\n        $process.WaitForExit();$rootExitConfirmed=$process.HasExited\n        Write-WaitDiagnostic finally_wait.end $process')]
            for old, new in diagnostic_edits:
                if instrumented_observer.count(old) != 1:
                    raise AssertionError('Current observer checkpoint is not unique: '+old)
                instrumented_observer = instrumented_observer.replace(old, new, 1)
            diagnostic_logger = r"""
function Write-WaitDiagnostic {
 param([string]$Event,$Process,$Sample=$null,$Active=$null)
 try {
  if(-not(Get-Variable -Name WaitDiagnosticCount -Scope Script -ErrorAction SilentlyContinue)){$script:WaitDiagnosticCount=0}
  if($script:WaitDiagnosticCount-ge4096){return}
  $row=@{event=$Event;mono=[Diagnostics.Stopwatch]::GetTimestamp();frequency=[Diagnostics.Stopwatch]::Frequency;pid=$PID;active=$Active}
  if($null-ne$Process){$row.root_pid=$Process.Id;$row.signaled=$Process.WaitForExit(0);$row.has_exited=$Process.HasExited;if($row.signaled){$row.exitcode=$Process.ExitCode}}
  if($null-ne$Sample){$row.sample_active=@($Sample.active_process_ids);$row.sample_tracked=@($Sample.tracked_process_ids);$row.sample_births=$Sample.tracked_process_started_at_utc_ticks;$row.ancestry_complete=$Sample.ancestry_complete}
  $line=$row|ConvertTo-Json -Depth 8 -Compress
  if(-not(Get-Variable -Name WaitDiagnosticBytes -Scope Script -ErrorAction SilentlyContinue)){$script:WaitDiagnosticBytes=0}
  $bytes=[Text.Encoding]::UTF8.GetByteCount($line)+2
  if($script:WaitDiagnosticBytes+$bytes-gt1048576){return}
  $line|Add-Content -LiteralPath $env:RF_WAIT_DIAG_FILE -Encoding utf8
  $script:WaitDiagnosticCount++;$script:WaitDiagnosticBytes+=$bytes
 }catch{
  $diagnosticError=$_.Exception.Message
  if(-not(Get-Variable -Name WaitDiagnosticSecondary -Scope Script -ErrorAction SilentlyContinue)){$script:WaitDiagnosticSecondary=@()}
  if($script:WaitDiagnosticSecondary.Count-lt16){
   if($diagnosticError.Length-gt512){$diagnosticError=$diagnosticError.Substring(0,512)}
   $expected=(Get-Variable -Name WaitDiagnosticExpectedFailure -Scope Script -ErrorAction SilentlyContinue)-and$script:WaitDiagnosticExpectedFailure
   $secondary=@{event=$Event;error=$diagnosticError;expected=[bool]$expected}
   $script:WaitDiagnosticSecondary+=@($secondary)
   $prefix=$(if($expected){'RF_WATCHDOG_EXPECTED_SECONDARY='}else{'RF_WATCHDOG_DIAGNOSTIC_SECONDARY='})
   try{[Console]::Error.WriteLine($prefix+($secondary|ConvertTo-Json -Compress))}catch{}
   try{
    $name=$(if($expected){'watchdog-selfcheck-secondary.json'}else{'watchdog-secondary.json'})
    ConvertTo-Json -InputObject @($script:WaitDiagnosticSecondary) -Depth 4|Set-Content -LiteralPath (Join-Path $Root $name) -Encoding utf8
   }catch{
    try{[Console]::Error.WriteLine($prefix+'secondary_record_write_failed')}catch{}
   }
  }
 }
}
"""
            observer_file = root/'watchdog-observer.ps1'
            observer_file.write_text(diagnostic_logger+instrumented_observer, encoding='utf-8')
            import difflib
            (root/'watchdog-instrumentation.diff').write_text(''.join(difflib.unified_diff(
                original_observer.splitlines(True), instrumented_observer.splitlines(True),
                fromfile='current-public-observer', tofile='private-checkpoints-only')), encoding='utf-8')
            write(root/'watchdog-source-identity.json', dict(public_source=file_record(public_path),
                private_observer=file_record(observer_file), original_body_sha256=hashlib.sha256(original_observer.encode()).hexdigest(),
                instrumentation_diff=file_record(root/'watchdog-instrumentation.diff'),
                max_rows=4096, max_bytes=1048576, diagnostic_only=True))
            diagnostic_setup = r"""
. (Join-Path $Root 'watchdog-observer.ps1')
$env:RF_WAIT_DIAG_FILE=Join-Path $Root 'watchdog-selfcheck.jsonl'
Set-StrictMode -Version Latest
Write-WaitDiagnostic selfcheck.first $null
foreach($event in @('sample.begin','sample.end','liveness.begin','liveness.end','update.begin','update.end','wait.begin','wait.end','final_update.begin','final_update.end','finally_wait.begin','finally_wait.end')){Write-WaitDiagnostic $event $null}
$script:WaitDiagnosticCount=4095
Write-WaitDiagnostic selfcheck.last $null
Write-WaitDiagnostic selfcheck.capped $null
$smoke=@(Get-Content -LiteralPath $env:RF_WAIT_DIAG_FILE|ForEach-Object{$_|ConvertFrom-Json})
if($smoke.Count-ne14-or$smoke[0].event-cne'selfcheck.first'-or$smoke[-1].event-cne'selfcheck.last'){throw 'WATCHDOG_MARKER_SELFCHECK_FAILED'}
$script:WaitDiagnosticCount=0;$script:WaitDiagnosticBytes=1048576
Write-WaitDiagnostic selfcheck.byte_cap $null
if(@(Get-Content -LiteralPath $env:RF_WAIT_DIAG_FILE).Count-ne14){throw 'WATCHDOG_BYTE_CAP_FAILED'}
$script:WaitDiagnosticBytes=0;$env:RF_WAIT_DIAG_FILE=Join-Path $Root 'missing-directory/diagnostic.jsonl'
$script:WaitDiagnosticExpectedFailure=$true
$diagnosticPrimary='primary-preserved';Write-WaitDiagnostic selfcheck.write_failure $null
if($script:WaitDiagnosticSecondary.Count-ne1-or-not$script:WaitDiagnosticSecondary[0].expected-or$script:WaitDiagnosticSecondary[0].event-cne'selfcheck.write_failure'){throw 'WATCHDOG_EXPECTED_SECONDARY_MISSING'}
$expectedProof=@(Get-Content -LiteralPath (Join-Path $Root 'watchdog-selfcheck-secondary.json') -Raw|ConvertFrom-Json)
if($expectedProof.Count-ne1-or-not$expectedProof[0].expected){throw 'WATCHDOG_EXPECTED_SECONDARY_PROOF_MISSING'}
if($diagnosticPrimary-cne'primary-preserved'){throw 'WATCHDOG_DIAGNOSTIC_MASKED_PRIMARY'}
$script:WaitDiagnosticCount=0;$script:WaitDiagnosticBytes=0
$script:WaitDiagnosticSecondary=@();$script:WaitDiagnosticExpectedFailure=$false
$env:RF_WAIT_DIAG_FILE=Join-Path $Root 'watchdog.jsonl'
"""
            script_text = script_text.replace(". (Join-Path $Repo 'src/msplatform/execution/resources/resource_process_support.ps1')",
                ". (Join-Path $Repo 'src/msplatform/execution/resources/resource_process_support.ps1')\n"+diagnostic_setup, 1)
            observer_proxy = r"""
$script:ColdOriginalObserver=${function:Invoke-ResourceBudgetedProcess}
function Invoke-ResourceBudgetedProcess {
 param($Limits,$RunDir,$UsagePath,$FilePath,$ArgumentList,$WorkingDirectory,
       $RedirectStandardOutput,$RedirectStandardError,$Environment)
 Write-ColdFixtureEvent 'actual_wrapper.begin'
 try { & $script:ColdOriginalObserver @PSBoundParameters }
 finally { Write-ColdFixtureEvent 'actual_wrapper.end' }
}
"""
            script_text = script_text.replace("$fixture=Get-Content", observer_proxy+"\n$fixture=Get-Content", 1)
            script_text = script_text.replace("$result=Invoke-FiniteComsolSavedExtraction",
                "Write-ColdFixtureEvent 'positive.begin'\n$result=Invoke-FiniteComsolSavedExtraction", 1)
            script_text = script_text.replace("$completion=Get-FiniteComsolWriterCompletion",
                "Write-ColdFixtureEvent 'positive.end'\n$completion=Get-FiniteComsolWriterCompletion", 1)
            script_text = script_text.replace("$caught=$null;try{Invoke-FiniteComsolSavedExtraction",
                "Write-ColdFixtureEvent 'negative.begin'\n$caught=$null;try{Invoke-FiniteComsolSavedExtraction", 1)
            script_text = script_text.replace("Remove-Item Env:RF_INERT_COLD_LAUNCHER_FAIL",
                "Write-ColdFixtureEvent 'negative.end'\nRemove-Item Env:RF_INERT_COLD_LAUNCHER_FAIL", 1)
            script_text = script_text.replace("Remove-ManagedExecutionAlias -ExecutionAlias $package.execution_alias -TargetDirectory $package.artifact_run_dir",
                "Write-ColdFixtureEvent 'alias.cleanup.begin'\nRemove-ManagedExecutionAlias -ExecutionAlias $package.execution_alias -TargetDirectory $package.artifact_run_dir\n"
                "Write-ColdFixtureEvent 'alias.cleanup.end'", 1)
            script.write_text(script_text, encoding='utf-8')
            environment = private_host_environment()
            environment.update(FIXTURE_PYTHON=sys.executable, FIXTURE_TEST_SOURCE=__file__,
                FIXTURE_ADAPTER_SOURCE=str(REPO/'src/msplatform/applications/resources/run_finite_3d_transport.ps1'),
                FIXTURE_TEST_METHOD=self.id(), RF_COLD_FIXTURE_EVENTS=str(root/'events'),
                RF_COLD_FIXTURE_TIMELINE=str(root/'timeline.jsonl'))
            failure = None
            outcome = None
            try:
                try:
                    outcome = fixture_process.run_fixture_process(
                        ['pwsh', '-NoProfile', '-File', str(script), str(REPO), sys.executable, str(root)],
                        root=root, environment=environment, mode='rf-cold-saved-extraction', timeout=300, cwd=root)
                except subprocess.TimeoutExpired as error:
                    for stream in ("stdout", "stderr"):
                        partial = getattr(error, stream)
                        if isinstance(partial, bytes):
                            partial = partial.decode("utf-8", errors="replace")
                        print(f"RF_COLD_FIXTURE_TIMEOUT_PARTIAL_{stream.upper()}={partial or ''}", file=sys.stderr, flush=True)
                    raise
            except BaseException as error:
                failure = error
                raise
            finally:
                destination = getattr(failure if failure is not None else outcome, 'fixture_diagnostics', None)
                if destination is not None:
                    try:
                        save_cold_records(Path(destination), root, run)
                    except Exception as diagnostic_error:
                        if failure is None and (outcome is None or outcome.returncode == 0):
                            raise
                        if failure is not None:
                            failure.add_note(f'RF_COLD_DIAGNOSTIC_SECONDARY={diagnostic_error!r}')
                        else:
                            outcome.stderr += f'\nRF_COLD_DIAGNOSTIC_SECONDARY={diagnostic_error!r}'
                        print(f'RF_COLD_DIAGNOSTIC_SECONDARY={diagnostic_error!r}', file=sys.stderr, flush=True)
            self.assertEqual(outcome.returncode, 0, outcome.stdout+outcome.stderr)
            self.assertNotIn('RF_WATCHDOG_DIAGNOSTIC_SECONDARY=', outcome.stderr)
            self.assertFalse((root/'watchdog-secondary.json').exists())
            expected_secondary = json.loads((root/'watchdog-selfcheck-secondary.json').read_text(encoding='utf-8-sig'))
            self.assertEqual(len(expected_secondary), 1)
            self.assertTrue(expected_secondary[0]['expected'])
            watchdog = [json.loads(line) for line in (root/'watchdog.jsonl').read_text(encoding='utf-8-sig').splitlines()]
            self.assertGreater(len(watchdog), 0)
            self.assertLessEqual(len(watchdog), 4096)
            self.assertLessEqual((root/'watchdog.jsonl').stat().st_size, 1048576)
            for boundary in ('sample', 'liveness', 'update', 'wait', 'final_update'):
                for side in ('begin', 'end'):
                    self.assertIn(boundary+'.'+side, {row['event'] for row in watchdog})
            self.assertEqual(sum(row['event'] == 'wait.end' for row in watchdog), 3)

            if 'RF_COLD_DIAGNOSTIC_SECONDARY=' in outcome.stderr:
                raise AssertionError(outcome.stderr)
            result = json.loads(outcome.stdout.strip().splitlines()[-1])
            observation = result['completion']['operations'][0]['observation']
            self.assertTrue(observation['exit_confirmed'])
            self.assertEqual(observation['returncode'], 0)
            positive_release = result['completion']['resource_releases'][0]['completion_receipt']['host_release']
            negative_release = json.loads((run/'logs/comsol_launcher_completion.json').read_text(encoding='utf-8-sig'))['host_release']
            for release in (positive_release, negative_release):
                self.assertFalse(release['inherited'])
                self.assertIsNone(release['error'])
                self.assertEqual(release['result']['status'], 'released')
                self.assertEqual(release['result']['token'], release['token'])
            self.assertTrue(result['negative_observation']['exit_confirmed'])
            # PowerShell -EncodedCommand maps its nested script's nonzero exit
            # to wrapper exit 1; assert the actual wrapper plus child sentinel.
            self.assertEqual(result['negative_observation']['returncode'], 1)
            self.assertIn('INERT_COLD_LAUNCHER_FAILURE', (run/'logs/saved_extraction.stderr.log').read_text(encoding='utf-8-sig'))
            receipt_line = next(line for line in (run/'logs/comsol_saved_extraction.txt').read_text(encoding='utf-8-sig').splitlines() if line.startswith('EXTRACTION_RECEIPT_JSON='))
            receipt = json.loads(receipt_line.split('=', 1)[1])
            self.assertEqual(receipt['primary']['mphparticle_calls'], 14)
            self.assertEqual(receipt['control']['windows'], 28)
            self.assertFalse(receipt['parent_model_saved'])
            self.assertGreater(observation['process_id'], 0)
            self.assertGreater(observation['process_started_at_utc_ticks'], 0)
            self.assertEqual(model.read_bytes(), before)
            self.assertFalse(result['alias_exists'])
            self.assertTrue(result['removed_alias'])
            self.assertFalse((root/'work'/('c'*32)/'saved_extraction_native_request.json').exists())
            request = json.loads((run/'inputs/saved_extraction_request.json').read_text(encoding='utf-8-sig'))
            self.assertNotIn(result['removed_alias'], json.dumps(request))
            self.assertEqual(request['context']['outputs']['events'], str(root/'work'/('c'*32)/'events.csv'))
            self.assertFalse(list(run.rglob('events.csv')) + list((root/'work'/('c'*32)).glob('*.csv')))
            self.assertFalse(list((run/'results').glob('*.csv')))
            from msplatform.io.comsol_finite_observations import read_events
            self.assertEqual([row['particle_id'] for row in read_events(run/'results/particle_events.parquet')], [17])
            self.assertFalse({'source_ids', 'source_birth_s', 'native_order'} & request['context'].keys())
            self.assertEqual(Path(request['mapping_path']), mapping)
            self.assertEqual(file_record(mapping)['sha256'], mapping_record['sha256'])
            self.assertFalse((root/'work'/('c'*32)/'saved_extraction_release_mapping.json').exists())
            self.assertEqual(request['context']['drive'], design['drive'])
            task = (run/'inputs/reextract_saved_finite_solution.m').read_text(encoding='utf-8-sig')
            self.assertIn('reextract_finite_3d_transport(request,fid)', task)
            self.assertNotIn('runAll', task)
            self.assertNotIn('model.save', task)

    def test_public_saved_extraction_requires_mapping_before_run_or_commercial_entry(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _, manifest = parent_fixture(root, fault='raw_saved_no_mapping')
            before = manifest.read_bytes()
            outcome, result, child = self.invoke(root, manifest, reextract=True)
            self.assertNotEqual(outcome.returncode, 0)
            self.assertIn('SAVED_SOLUTION_REEXTRACTION_DEPENDENCY_MISSING', outcome.stdout+outcome.stderr)
            self.assertEqual(json.loads(result.read_text(encoding='utf-8-sig'))['failure_stage'], 'prepare')
            self.assertEqual(json.loads((child/'run_manifest.json').read_text(encoding='utf-8-sig'))['status'], 'failed')
            self.assertFalse((child/'logs/comsol_launcher_completion.json').exists())
            self.assertEqual(manifest.read_bytes(), before)

    def test_completed_cold_child_reanalysis_needs_no_native_payload_and_rejects_incomplete_export(self):
        from msplatform.io.comsol_finite_observations import FORMAT, TABLES, publish_finite_tables
        from tests.components.rf_multipole_ion_optics.analysis.test_comsol_finite_typed_wires import write_fixture_wires

        for layout, typed in (('adapters', False), ('backends', False), ('adapters', True)):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                parent, original_manifest = parent_fixture(root, fault='raw_saved')
                child = parent.parent/'20261031_060002__analysis__comsol__sealed-cold-fixture'
                inputs, outputs = child/'inputs', child/'results'
                inputs.mkdir(parents=True)
                outputs.mkdir()
                paths = {}
                native_config = json.loads((parent/'run_config.json').read_text(encoding='utf-8'))
                for name in ('multipole_resolved_design', 'solver_numerics', 'particle_source_metadata', 'engineering_budget'):
                    target = inputs/(name+'.json')
                    shutil.copyfile(native_config['inputs'][name], target)
                    paths[name] = str(target)
                inventory = []
                for relative in ('src/msplatform/applications/resources/run_finite_3d_transport.ps1',
                                 f'src/msplatform/{layout}/comsol/matlab/reextract_finite_3d_transport.m',
                                 f'src/msplatform/{layout}/comsol/matlab/export_finite_3d_particle_outputs.m',
                                 f'src/msplatform/{layout}/comsol/matlab/validate_finite_extraction_context.m'):
                    target = inputs/'code'/relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(REPO/relative.replace('backends/comsol/matlab/', 'adapters/comsol/matlab/'), target)
                    inventory.append(dict(path=relative, sha256=file_record(target)['sha256']))
                write(inputs/'code_inventory.json', dict(files=inventory))
                paths['code_inventory'] = str(inputs/'code_inventory.json')
                entry = inputs/'code/src/msplatform/applications/resources/run_finite_3d_transport.ps1'
                write(inputs/'execution_request.json', dict(schema_version=2,role='managed_stage_request',stage={},action=dict(owner_kind='powershell', entrypoint=file_record(entry))))
                paths['execution_request'] = str(inputs/'execution_request.json')
                task = inputs/'reextract_saved_finite_solution.m'
                task.write_text('receipt=reextract_finite_3d_transport(request,fid);\nassert(receipt.native_solves==0 && ~receipt.parent_model_saved);\n', encoding='utf-8')
                paths['saved_extraction_task'] = str(task)
                request = inputs/'saved_extraction_request.json'
                if typed:
                    wires = write_fixture_wires(Path(native_config['paths']['artifact_root'])/'work'/('b'*32))
                    destinations = {key:str(path) for key,path in wires.items()}
                else:
                    destinations = dict(events=str(outputs/'particle_events.csv'), primary_canonical=str(outputs/'particle_state__primary.csv'), control_canonical=str(outputs/'particle_state__control.csv'))
                write(request, dict(model_path=str(parent/'results/finite_3d_transport.mph'), mapping_path=str(parent/'results/release_source_mapping.json'), source_path=native_config['inputs']['particle_source'], context=dict(outputs=destinations)))
                paths['saved_extraction_request'] = str(request)
                if typed:
                    publish_finite_tables(wires, outputs, saved_request=request)
                    for path in wires.values():
                        path.unlink()
                else:
                    for path in destinations.values():
                        Path(path).write_text('SYNTHETIC_BOUND_EXPORT_STAGE_FIXTURE\n', encoding='utf-8')
                report = child/'logs/comsol_saved_extraction.txt'
                report.parent.mkdir(exist_ok=True)
                report.write_text('TASK=MULTIPOLE_FINITE_SAVED_EXTRACTION\nCHECKPOINT=PARTICLE_EXPORT_COMPLETE\nNATIVE_SOLVES=0\nPARENT_MODEL_SAVED=false\nSTATUS=PASS\n', encoding='utf-8')
                # Deliberately synthetic lifecycle fact; real observer identity is
                # separately covered by the inert-launcher behavior method above.
                write(outputs/'execution_completion.json', dict(project='rf_multipole_ion_optics', run_id=child.name, writer_completion=dict(operations=[dict(operation_id='comsol-wrapper', observation=dict(exit_confirmed=True, returncode=0, process_id=1, process_started_at_utc_ticks=1))])))
                config = child/'run_config.json'
                parameters = dict(reextract_from_model=True)
                if typed:
                    parameters['transport_table_format'] = FORMAT
                mode = 'finite_comsol_analysis'
                if typed:
                    from unittest.mock import patch

                    from msplatform.applications import rf_transport_analysis

                    # Derive the new child's declared owner from actual public dispatch.
                    # The verified fixture constructs its sealed outputs without launching COMSOL.
                    budget = Path(native_config['inputs']['engineering_budget'])
                    with (patch.object(rf_transport_analysis, '_limits_from_budget', return_value={}),
                          patch.object(rf_transport_analysis, '_analyse') as dispatch):
                        for reextract, expected in ((True, 'finite_comsol_analysis'),
                                                    (False, 'resolved_design_transport')):
                            rf_transport_analysis.reanalyze_finite_transport(
                                original_manifest, budget, context=None, artifact_store=None,
                                run_id=child.name, reextract_from_model=reextract)
                            script_name, action, declared_mode, options = dispatch.call_args.args
                            self.assertEqual((script_name, action),
                                ('run_finite_3d_transport.ps1', 'rf_recorded_finite_analysis'))
                            self.assertIs(options['ReextractFromModel'], reextract)
                            self.assertEqual(declared_mode, expected)
                            if reextract:
                                mode = declared_mode
                write(config, dict(project='rf_multipole_ion_optics', run_id=child.name, mode=mode, parameters=parameters, inputs=paths, paths=native_config['paths'], provenance=dict(parent_manifest_record=file_record(original_manifest))))
                manifest = child/'run_manifest.json'
                document = dict(schema_version=1, role='simulation_run_manifest', status='failed', project='rf_multipole_ion_optics', run_id=child.name, mode=mode, run_config=file_record(config), inputs={name:file_record(Path(path)) for name,path in paths.items()}, outputs=[file_record(path) for path in outputs.iterdir()]+[file_record(report)])
                write(manifest, document)
                original_before = original_manifest.read_bytes()
                # Already exported CSV does not depend on retaining the original MPH.
                (parent/'results/finite_3d_transport.mph').unlink()
                script = root/'admit-child.ps1'
                script.write_text(r"""
    param($Repo,$Python,$Manifest)
    $ErrorActionPreference='Stop'
    . (Join-Path $Repo 'src/msplatform/execution/resources/run_artifact_support.ps1')
    $ast=[Management.Automation.Language.Parser]::ParseFile((Join-Path $Repo 'src/msplatform/applications/resources/run_finite_3d_transport.ps1'),[ref]$null,[ref]$null)
    $function=@($ast.FindAll({param($node)$node-is[Management.Automation.Language.FunctionDefinitionAst]-and$node.Name-ceq'Get-FiniteComsolAnalysisSource'},$true))
    Invoke-Expression $function[0].Extent.Text
    $source=Get-FiniteComsolAnalysisSource -ManifestPath $Manifest -Python $Python -RepoRoot $Repo
    $source|ConvertTo-Json -Depth 100 -Compress
    """, encoding='utf-8')
                command = ['pwsh', '-NoProfile', '-File', str(script), str(REPO), sys.executable, str(manifest)]
                outcome = subprocess.run(command, capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=REPO, timeout=300, env=private_host_environment())
                self.assertEqual(outcome.returncode, 0, outcome.stdout+outcome.stderr)
                source = json.loads(outcome.stdout.strip().splitlines()[-1])
                self.assertEqual(source['stage_evidence']['basis'], 'completed_saved_extraction_child_bound_task_report_and_original_native_owner')
                self.assertEqual(source['inputs']['particle_source']['path'], native_config['inputs']['particle_source'])
                self.assertEqual(source['ancestor_references'][0]['manifest_record']['path'], str(original_manifest))
                if typed:
                    self.assertEqual(Path(source['exports']['events']['path']).name, TABLES['events'])
                    original_request = request.read_bytes()
                    wrong_request = json.loads(original_request)
                    wrong_request['context']['outputs']['events'] += '.different'
                    write(request, wrong_request)
                    document['inputs']['saved_extraction_request'] = file_record(request)
                    write(manifest, document)
                    inconsistent = subprocess.run(command, capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=REPO, timeout=60, env=private_host_environment())
                    self.assertNotEqual(inconsistent.returncode, 0)
                    self.assertIn('COMSOL finite typed saved request identity differs', inconsistent.stdout+inconsistent.stderr)
                    request.write_bytes(original_request)
                    document['inputs']['saved_extraction_request'] = file_record(request)
                report.write_text('TASK=MULTIPOLE_FINITE_SAVED_EXTRACTION\nSTATUS=FAIL\n', encoding='utf-8')
                document['outputs'] = [file_record(path) for path in outputs.iterdir()]+[file_record(report)]
                write(manifest, document)
                refused = subprocess.run(command, capture_output=True, text=True, encoding='utf-8', errors='replace', cwd=REPO, timeout=300, env=private_host_environment())
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn('SAVED_EXTRACTION_STAGE_EVIDENCE_MISSING', refused.stdout+refused.stderr)
                self.assertEqual(original_manifest.read_bytes(), original_before)

    def test_public_shared_analysis_plot_rejects_invalid_source_fields_and_publishes_failed_summary(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _, manifest = parent_fixture(root, fault='bad_plot')
            before = manifest.read_bytes()
            outcome, result_path, child = self.invoke(root, manifest)
            self.assertNotEqual(outcome.returncode, 0)
            self.assertIn('COMSOL exit-state diagnostic plot failed', outcome.stdout+outcome.stderr)
            self.assertIn('finite', outcome.stdout+outcome.stderr)
            result = json.loads(result_path.read_text(encoding='utf-8-sig'))
            receipt = json.loads((child/'results/store_worker_completion.json').read_text(encoding='utf-8-sig'))
            self.assertEqual(receipt['status'], 'failed')
            self.assertEqual(result['failure_stage'], 'analysis')
            self.assertNotEqual(result['scientific_result'], 'PASS')
            summary = json.loads((child/'summary.json').read_text(encoding='utf-8-sig'))
            self.assertEqual(summary['status'], 'failed')
            self.assertEqual(summary['failure_stage'], 'analysis')
            self.assertFalse((child/'results/exit_state_diagnostics.png').exists())
            self.assertFalse((child/'results/finite_3d_transport.mph').exists())
            self.assertEqual(manifest.read_bytes(), before)
