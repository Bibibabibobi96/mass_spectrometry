import csv
import io
import json
import math
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from msplatform.execution.retention import file_record
from msplatform.inputs.rf_design import resolve_design_profile
from msplatform.results import rf_round_rod_screen as run_round_rod_transport

ROOT = Path(__file__).resolve().parents[4]
PROJECT = ROOT / 'src/msplatform/components/rf_multipole'


class RoundRodBindingTest(unittest.TestCase):
    def test_verified_source_and_tampering(self):
        project = 'rf_multipole_ion_optics'
        run_id = '20260729_120001__test__python__field-screen-binding'
        design = resolve_design_profile(ROOT, project, 'hexapole_no_acceleration_full_length')['resolved_design']
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'components'
            source = root / project / 'runs' / run_id
            (source / 'inputs').mkdir(parents=True)
            (source / 'results').mkdir()
            design_path = source / 'inputs/multipole_resolved_design.json'
            design_path.write_text(json.dumps(design), encoding='utf-8')
            contract_path = source / 'inputs/round_rod_field_screen.json'
            contract_path.write_bytes((PROJECT / 'variants/hexapole/config/round_rod_field_screen.json').read_bytes())
            samples = source / 'results/round_rod_potential_samples.csv'
            contract = json.loads(contract_path.read_text(encoding='utf-8'))
            geometry = design['geometry_mm']
            rods = geometry['rod_array']['rods']
            gap = min(math.hypot(a['center_x_mm'] - b['center_x_mm'], a['center_y_mm'] - b['center_y_mm'])
                      - a['radius_mm'] - b['radius_mm'] for a, b in zip(rods, rods[1:] + rods[:1], strict=True))
            fields = ['rod_radius_ratio', 'rod_radius_mm', 'rod_center_radius_mm', 'adjacent_surface_gap_mm',
                      'sample_radius_mm', 'theta_rad', 'x_mm', 'y_mm', 'potential_V']
            rows = []
            for fraction in contract['sampling']['radius_fraction_of_r0']:
                radius = fraction * geometry['inscribed_radius_r0']
                for index in range(contract['sampling']['azimuth_samples_per_radius']):
                    theta = 2 * math.pi * index / contract['sampling']['azimuth_samples_per_radius']
                    rows.append(dict(zip(fields, [geometry['rod_radius_ratio'], geometry['rod_radius'],
                        geometry['rod_center_radius'], gap, radius, theta, radius * math.cos(theta),
                        radius * math.sin(theta), 100 * (radius / 4)**3 * math.cos(3 * theta)], strict=True)))
            def write_rows(items):
                output = io.StringIO(newline='')
                writer = csv.DictWriter(output, fieldnames=fields)
                writer.writeheader()
                writer.writerows(items)
                samples.write_text(output.getvalue(), encoding='utf-8')
            write_rows(rows)
            config = source / 'run_config.json'
            config.write_text(json.dumps({'run_id': run_id, 'project': project, 'mode': 'round_rod_field_screen'}), encoding='utf-8')
            manifest = {'status': 'success', 'run_id': run_id, 'project': project, 'mode': 'round_rod_field_screen',
                        'run_config': file_record(config), 'outputs': [file_record(path) for path in (design_path, contract_path, samples)]}
            (source / 'run_manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
            with self.subTest(source="explicit_manifest"):
                _, _, rows = run_round_rod_transport.load_source(source / 'run_manifest.json', expected_design=design)
                self.assertEqual(rows[0]['rod_radius_ratio'], 0.5)
                for key in ('rod_radius_mm', 'rod_center_radius_mm', 'adjacent_surface_gap_mm', 'x_mm', 'y_mm', 'theta_rad', 'sample_radius_mm', 'potential_V'):
                    damaged = [dict(row) for row in rows]
                    damaged[0][key] = 'nan' if key == 'potential_V' else '999'
                    with self.subTest(key=key), self.assertRaises(ValueError):
                        run_round_rod_transport._validated_selected_samples(damaged, contract, design)
                with self.assertRaisesRegex(ValueError, 'incomplete'):
                    run_round_rod_transport._validated_selected_samples(rows[:-1], contract, design)
                with self.assertRaisesRegex(ValueError, 'duplicate'):
                    run_round_rod_transport._validated_selected_samples(rows + rows[:1], contract, design)
                frozen = {}
                for name, path in (("field_screen_manifest", source / "run_manifest.json"),
                                   ("field_screen_design", design_path), ("field_screen_contract", contract_path)):
                    frozen[name] = root / name
                    frozen[name].write_bytes(path.read_bytes())
                run_round_rod_transport._verify_frozen_source(frozen, source, manifest)
                frozen["field_screen_contract"].write_text('replaced', encoding='utf-8')
                with self.assertRaises(AssertionError):
                    run_round_rod_transport._verify_frozen_source(frozen, source, manifest)
                frozen["field_screen_manifest"].write_text('{}', encoding='utf-8')
                with self.assertRaisesRegex(ValueError, 'manifest changed'):
                    run_round_rod_transport._verify_frozen_source(frozen, source, manifest)
                samples.write_text('tampered', encoding='utf-8')
                with self.assertRaises((ValueError, AssertionError)):
                    run_round_rod_transport.load_source(source / 'run_manifest.json', expected_design=design)

                write_rows(rows)
                from msplatform.applications.rf_analytic_transport import _action, _selection
                from tests.components.rf_multipole_ion_optics.domain.test_failed_run_manifest import AnalyticSession
                session = AnalyticSession(root / 'consumer')
                initial = json.loads((source / 'run_manifest.json').read_text(encoding='utf-8'))
                result = _action(session, selection=_selection('hexapole_no_acceleration_full_length'),
                                 implementation={}, source=(source, initial))
                self.assertEqual(result['status'], 'success')
                self.assertEqual(result['summary']['source_field_screen_run_id'], run_id)
                self.assertTrue((session.result_dir / 'round_rod_transport_metrics.json').is_file())
                from msplatform.results.rf_analytic_transport import read_events
                events = read_events(session.result_dir, result['summary']['particle_events_product'])
                self.assertEqual(events.num_rows, 200)
                self.assertEqual(set(events.column('case_id').to_pylist()), {'round_rod_rf_on', 'zero_rf_control'})
                self.assertFalse((session.result_dir / 'particle_events.csv').exists())
                self.assertEqual(session.inputs['field_screen_samples'], file_record(samples, 'required_evidence'))
                self.assertFalse(list(session.input_dir.rglob('*.csv')))
                from msplatform.applications import rf_analytic_transport as application
                store = SimpleNamespace(root=root / 'store')
                scope = dict(store=store, retain_source_assets=True, required_source_assets=set())
                source_bytes = samples.read_bytes()
                def bound_stage(*args, **kwargs):
                    self.assertEqual(kwargs['descriptor']['mode'], 'round_rod_no_collision')
                    self.assertEqual(kwargs['source_references'][0]['manifest_record'],
                                     file_record(source / 'run_manifest.json'))
                    with self.assertRaises(OSError):
                        samples.write_bytes(b'changed source')
                    return {'status': 'success'}
                with patch.object(application, 'current_managed_native_store', return_value=scope), \
                        patch.object(application, 'run_managed_stage', side_effect=bound_stage) as owner:
                    result = application.run_round_rod_transport(
                        design_profile_id='hexapole_no_acceleration_full_length',
                        field_screen_manifest=file_record(source / 'run_manifest.json'),
                        context=None, run_id='20261203_120000__test__python__bound-screen',
                        committed_new_bytes=1024, artifact_store=store)
                self.assertEqual(owner.call_count, 1)
                self.assertEqual(result['status'], 'success')
                self.assertEqual(samples.read_bytes(), source_bytes)


class CurrentRoundRodScreenTests(unittest.TestCase):
    def test_comsol_sample_wire_requires_descendant_stop_evidence(self):
        from types import SimpleNamespace
        from msplatform.adapters.comsol import rf_round_rod_field as adapter

        for mode in ("success", "stopped_failure", "unknown"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary) / "run"
                root.mkdir()
                work = root.parent / "native-work"
                work.mkdir()
                wire = work / "round_rod_samples.csv"
                completion = root / "round_rod.launcher.json"
                report = root / "comsol_round_rod_field_screen.txt"
                design = root / "design.json"
                contract = root / "contract.json"
                for path in (design, contract):
                    path.write_text("{}", encoding="utf-8")
                markers, declared = [], {}
                def declare(path, role):
                    declared[path] = role
                    return path

                def process(*args, **kwargs):
                    self.assertEqual(markers, [])
                    self.assertTrue(kwargs["run_in_native_work"])
                    arguments = kwargs["arguments"]
                    runtime = Path(arguments[arguments.index("-RunDir") + 1])
                    self.assertEqual(runtime, work / "round_rod")
                    self.assertEqual(arguments[arguments.index("-StartupAttempts") + 1], "1")
                    for dirname in ("comsol_tmp", "comsol_recovery", "comsol_configuration"):
                        scratch = runtime / dirname
                        scratch.mkdir()
                        (scratch / "sentinel").write_text("private", encoding="utf-8")
                    Path(str(report) + ".launcher.attempt1.stdout.log").write_text("diagnostic", encoding="utf-8")
                    self.assertEqual(kwargs["environment"]["MULTIPOLE_ROUND_ROD_SAMPLES"], str(wire))
                    wire.write_text("sample\n1\n", encoding="utf-8")
                    report.write_text("STATUS=PASS\n", encoding="utf-8")
                    if mode != "unknown":
                        completion.write_text(json.dumps(dict(
                            schema_version=1, role="comsol_launcher_completion", run_id="probe",
                            operations=[dict(operation_id="native", observation=dict(
                                exit_confirmed=True, returncode=9 if mode == "stopped_failure" else 0,
                                process_id=12, process_started_at_utc_ticks=34))],
                            host_release=dict(inherited=True, token="probe-token", result=None, error=None))),
                            encoding="utf-8")
                    if mode == "stopped_failure":
                        raise RuntimeError("inert primary failure")

                session = SimpleNamespace(declare_file=declare, native_work_directory=lambda: work, input_dir=root, log_dir=root,
                    run_dir=root, run_id="probe", environment={"MASS_SPECTROMETRY_HOST_CONTEXT_JSON": "inert"},
                    context=SimpleNamespace(powershell_executable=root / "pwsh", tools={
                        "comsol_launcher": root / "comsol", "matlab_root": root / "matlab"}),
                    run_process=process, mark_native_work_writer_uncertain=markers.append)
                with patch.object(adapter, "freeze_native_sources", return_value=(root / "launcher.ps1", [])):
                    kwargs = dict(design_path=design, contract_path=contract, samples_path=wire, limits={})
                    if mode == "success":
                        self.assertEqual(adapter.solve_screen(session, **kwargs), (report, completion))
                    else:
                        error = self.assertRaisesRegex(RuntimeError, "inert primary failure") if mode == "stopped_failure" else self.assertRaises(FileNotFoundError)
                        with error:
                            adapter.solve_screen(session, **kwargs)
                self.assertEqual(markers, [True] if mode == "unknown" else [True, False])
                self.assertTrue(wire.is_file())
                self.assertEqual(list(root.glob("*.csv")), [])
                self.assertFalse(list(root.rglob("sentinel")))
                self.assertEqual(len(list(work.rglob("sentinel"))), 3)
                self.assertFalse(any(path.is_relative_to(work) for path in declared))
                self.assertEqual(declared[Path(str(report) + ".launcher.attempt1.stdout.log")], "required_evidence")

    def test_inert_field_action_full_grid_and_transport_source_contract(self):
        from msplatform.applications import rf_round_rod_field as app
        from tests.components.rf_multipole_ion_optics.domain.test_failed_run_manifest import AnalyticSession
        selection=app._selection('hexapole_no_acceleration_full_length')
        contract=json.loads((PROJECT/'variants/hexapole/config/round_rod_field_screen.json').read_text(encoding='utf-8'))
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary); session=AnalyticSession(root/'run');session.expected_operation_ids=('solve_field',)
            session.run_dir=root/'run'
            scratch = root / 'native-work'; scratch.mkdir()
            session.native_work_directory = lambda: scratch
            author=root/'author.json';author.write_text(json.dumps(contract,indent=3)+'\n',encoding='utf-8'); author_record=file_record(author,'required_evidence');author_bytes=author.read_bytes()
            session.log_dir=root/'run/logs';session.log_dir.mkdir()
            native_output = []
            def inert(session, *, design_path, contract_path, samples_path, limits):
                # Software-only analytic potential; this is not a COMSOL observation.
                design=json.loads(design_path.read_text(encoding='utf-8'));screen=json.loads(contract_path.read_text(encoding='utf-8'))
                r0=screen['geometry_mm']['inscribed_radius_r0'];n=screen['multipole']['electrode_count']
                names=['rod_radius_ratio','rod_radius_mm','rod_center_radius_mm','adjacent_surface_gap_mm','sample_radius_mm','theta_rad','x_mm','y_mm','potential_V']
                with samples_path.open('w',newline='',encoding='utf-8') as stream:
                    writer=csv.writer(stream);writer.writerow(names)
                    for ratio in screen['geometry_mm']['rod_radius_ratio_sweep']:
                        rod=ratio*r0;center=r0+rod;gap=2*center*math.sin(math.pi/n)-2*rod
                        for fraction in screen['sampling']['radius_fraction_of_r0']:
                            radius=r0*fraction
                            for index in range(screen['sampling']['azimuth_samples_per_radius']):
                                theta=2*math.pi*index/screen['sampling']['azimuth_samples_per_radius']
                                writer.writerow([ratio,rod,center,gap,radius,theta,radius*math.cos(theta),radius*math.sin(theta),100*(radius/r0)**design['identity']['radial_order_n']*math.cos(design['identity']['radial_order_n']*theta)])
                native_output.append((samples_path, samples_path.read_text(encoding='utf-8')))
                report=session.log_dir/'field.txt';report.write_text('STATUS=PASS\n');receipt=session.log_dir/'receipt.json';receipt.write_text('{}')
                return report,receipt
            with patch.object(app,'solve_screen',side_effect=inert):
                result=app._action(session,selection=selection,contract=contract,limits={},implementation={},author_record=author_record,author_bytes=author_bytes)
            self.assertEqual((session.input_dir/'round_rod_field_screen.json').read_bytes(),author_bytes)
            self.assertEqual(result['status'],'success')
            self.assertEqual(result['summary']['candidate_count'],len(contract['geometry_mm']['rod_radius_ratio_sweep']))
            samples=session.result_dir/run_round_rod_transport.SAMPLE_FILENAME
            manifest = dict(outputs=[file_record(samples)], **result['manifest_extra_fields'])
            _, rows = run_round_rod_transport.read_source_samples(session.run_dir, manifest)
            self.assertEqual(rows, [{key: float(value) for key, value in row.items()}
                                    for row in csv.DictReader(io.StringIO(native_output[0][1]))])
            self.assertEqual(native_output[0][0], scratch / "round_rod_samples.csv")
            self.assertTrue(native_output[0][0].is_file())
            self.assertNotIn(str(native_output[0][0]), result["output_paths"])
            app._audit_full_grid(rows,contract)
            with self.assertRaisesRegex(ValueError,'incomplete'):app._audit_full_grid(rows[:-1],contract)
            with self.assertRaisesRegex(ValueError,'identity'):app._audit_full_grid(rows+[rows[0]],contract)
            run_round_rod_transport._validated_selected_samples(rows,contract,selection['resolved_design'])
            self.assertEqual((session.result_dir/'round_rod_field_screen_metrics.json').is_file(),True)
            self.assertFalse(list(session.run_dir.rglob('*.csv')))

            legacy = samples.with_suffix('.csv')
            legacy.write_text(native_output[0][1], encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'not uniquely bound'):
                run_round_rod_transport.read_source_samples(session.run_dir, dict(manifest, outputs=[file_record(samples), file_record(legacy)]))
            with self.assertRaisesRegex(ValueError, 'not uniquely bound'):
                run_round_rod_transport.read_source_samples(session.run_dir, dict(manifest, outputs=[file_record(legacy)]))
            marker = result['manifest_extra_fields']['round_rod_field_samples']
            with self.assertRaisesRegex(ValueError, 'schema or row count differs'):
                run_round_rod_transport.read_source_samples(session.run_dir,
                    dict(manifest, round_rod_field_samples=dict(marker, rows=marker['rows'] + 1)))
            original = samples.read_bytes()
            samples.write_bytes(bytes([original[0] ^ 1]) + original[1:])
            with self.assertRaises((AssertionError, ValueError)) as caught:
                run_round_rod_transport.read_source_samples(session.run_dir, manifest)
            self.assertIn('SHA-256', str(caught.exception))

    def test_invalid_author_contract_fails_before_stage(self):
        from msplatform.applications import rf_round_rod_field as app
        from msplatform.inputs.rf_round_rod_field import RoundRodFieldRequest
        selection=app._selection('hexapole_no_acceleration_full_length')
        path=selection['project_root']/'variants/hexapole/config/round_rod_field_screen.json'
        contract=json.loads(path.read_text(encoding='utf-8'));contract['field_solve']['rod_voltage_zero_to_peak_V']+=1
        with patch.object(app,'run_managed_stage') as owner:
            with self.assertRaisesRegex(ValueError,'contract must match'):
                app.solve_round_rod_field(RoundRodFieldRequest('hexapole_no_acceleration_full_length',contract),context=None,artifact_store=None,run_id='unused')
            owner.assert_not_called()

    def test_author_file_mutation_and_wrong_path_refused_before_owner(self):
        from msplatform.applications import rf_round_rod_field as app
        from msplatform.inputs.rf_round_rod_field import RoundRodFieldRequest
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/'author.json';path.write_text('{}',encoding='utf-8')
            with patch.object(app,'run_managed_stage') as owner:
                with self.assertRaisesRegex(ValueError,'contract must match'):
                    app.solve_round_rod_field(RoundRodFieldRequest('hexapole_no_acceleration_full_length',path),context=None,artifact_store=None,run_id='unused')
                owner.assert_not_called()
            with self.assertRaisesRegex(ValueError,'absolute'):
                app.solve_round_rod_field(RoundRodFieldRequest('hexapole_no_acceleration_full_length',Path('relative.json')),context=None,artifact_store=None,run_id='unused')

    def test_changed_author_bytes_refuse_before_owner(self):
        from msplatform.applications import rf_round_rod_field as app
        from msplatform.inputs.rf_round_rod_field import RoundRodFieldRequest
        from msplatform.io.manifest_records import file_record as actual_record
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/'author.json'
            path.write_bytes((PROJECT/'variants/hexapole/config/round_rod_field_screen.json').read_bytes())
            original=path.read_bytes()
            def capture(target, *args, **kwargs):
                record=actual_record(target,*args,**kwargs)
                if Path(target)==path:
                    path.write_bytes(original.replace(b'100.0',b'101.0',1))
                return record
            with patch.object(app,'file_record',side_effect=capture),patch.object(app,'run_managed_stage') as owner:
                with self.assertRaises((ValueError,AssertionError)):
                    app.solve_round_rod_field(RoundRodFieldRequest('hexapole_no_acceleration_full_length',path),context=None,artifact_store=None,run_id='unused')
                owner.assert_not_called()

    def test_inert_process_managed_store_and_cold_screen(self):
        import os
        import shutil
        import sys
        from msplatform.applications import rf_round_rod_field as app
        from msplatform.execution.resources import resource_path
        selection=app._selection('hexapole_no_acceleration_full_length')
        contract=json.loads((PROJECT/'variants/hexapole/config/round_rod_field_screen.json').read_text(encoding='utf-8'))
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);workspace=root/'workspace';workspace.mkdir()
            host=root/'private-host.sqlite3'
            policy=root/'stage.json'
            limits={'wall_clock_seconds':120,'transient_run_directory_bytes':20000000,'process_tree_working_set_bytes':2000000000,'minimum_system_available_memory_bytes':1,'compact_final_retained_bytes':10000000,'automatic_retry_count':0}
            retention={'policy_version':1,'class':'solver_review','reason':'software fixture'}
            policy.write_text(json.dumps({'schema_version':1,'role':'execution_stage_policy','stages':{'round_rod_field_screen':{'limits':limits,'artifact_retention':retention}}}),encoding='utf-8')
            def inert(session, *, design_path, contract_path, samples_path, limits):
                program = """import csv,json,math,sys
contract=json.load(open(sys.argv[1],encoding='utf-8'));out=sys.argv[2];r0=contract['geometry_mm']['inscribed_radius_r0'];n=contract['multipole']['electrode_count'];order=contract['multipole']['radial_order_n'];count=contract['sampling']['azimuth_samples_per_radius']
with open(out,'w',newline='',encoding='utf-8') as f:
 w=csv.writer(f);w.writerow(['rod_radius_ratio','rod_radius_mm','rod_center_radius_mm','adjacent_surface_gap_mm','sample_radius_mm','theta_rad','x_mm','y_mm','potential_V'])
 for ratio in contract['geometry_mm']['rod_radius_ratio_sweep']:
  rod=ratio*r0;center=r0+rod;gap=2*center*math.sin(math.pi/n)-2*rod
  for fraction in contract['sampling']['radius_fraction_of_r0']:
   radius=r0*fraction
   for i in range(count):
    theta=2*math.pi*i/count;w.writerow([ratio,rod,center,gap,radius,theta,radius*math.cos(theta),radius*math.sin(theta),100*(radius/r0)**order*math.cos(order*theta)])
"""
                session.run_process('solve_field',executable=Path(sys.executable),arguments=['-c',program,str(contract_path),str(samples_path)],role='GATE',stage='software_tests',limits=None)
                report=session.declare_file(session.log_dir/'inert.txt','required_evidence');report.write_text('inert test boundary')
                receipt=session.declare_file(session.log_dir/'inert.json','required_evidence');receipt.write_text('{}')
                return report,receipt
            from contextlib import redirect_stdout
            from msplatform.cli import main
            author=root/'field_author.json';author.write_text(json.dumps(contract,indent=3)+'\n',encoding='utf-8');author_bytes=author.read_bytes()
            host_context=root/'host_context.json'
            host_context.write_text(json.dumps({'workspace':str(workspace),'python_executable':sys.executable,
                'powershell_executable':shutil.which('pwsh'),'tools':{},'host_state_path':str(host),
                'policy_path':str(resource_path('host_resource_policy.json')),'execution_root':str(root/'aliases'),
                'stage_policy_path':str(policy)}),encoding='utf-8')
            capture=io.StringIO()
            argv=['rf-round-rod-field','--design-profile-id','hexapole_no_acceleration_full_length',
                  '--field-screen',str(author),'--host-context',str(host_context),'--artifact-root',str(root/'store'),
                  '--run-id','20261203_120001__test__python__round-rod-field']
            with patch.dict(os.environ,{'MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH':str(host),
                    'MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN':'',
                    'MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID':'',
                    'MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE':''}), patch.object(app,'solve_screen',side_effect=inert),redirect_stdout(capture):
                self.assertEqual(main(argv),0)
            result=json.loads(capture.getvalue())
            self.assertEqual(result['status'],'success')
            source,_,rows=run_round_rod_transport.load_source(Path(result['manifest']['path']),expected_design=selection['resolved_design'])
            self.assertEqual(len(rows),2*256)
            self.assertEqual(source.name,'20261203_120001__test__python__round-rod-field')
            self.assertEqual((source/'inputs/round_rod_field_screen.json').read_bytes(),author_bytes)
            manifest_path = source / 'run_manifest.json'
            manifest=json.loads(manifest_path.read_text(encoding='utf-8'))
            sample_path = source / 'results' / run_round_rod_transport.SAMPLE_FILENAME
            self.assertTrue(sample_path.exists())
            self.assertFalse(list(source.rglob('*.csv')))
            self.assertGreater(manifest['round_rod_field_samples']['rows'], len(rows))
            with run_round_rod_transport.open_round_rod_field_samples(file_record(manifest_path), batch_size=113) as (schema, observations):
                self.assertEqual(schema.names, list(run_round_rod_transport.SAMPLE_COLUMNS))
                counts = [batch.num_rows for batch in observations]
                self.assertTrue(all(0 < count <= 113 for count in counts))
                self.assertEqual(sum(counts), manifest['round_rod_field_samples']['rows'])
            published = sample_path.read_bytes()
            csv_export = root / "round_rod.csv"
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main(["results", "export-csv", "--kind", "rf-round-rod-field-samples",
                    "--reference", str(manifest_path), "--output", str(csv_export),
                    "--artifact-root", str(root / "store")]), 0)
            with csv_export.open(encoding="utf-8", newline="") as stream:
                reader = csv.reader(stream)
                self.assertEqual(next(reader), list(run_round_rod_transport.SAMPLE_COLUMNS))
                self.assertEqual(sum(1 for _ in reader), manifest["round_rod_field_samples"]["rows"])
            self.assertEqual(sample_path.read_bytes(), published)
            self.assertFalse(list(source.rglob("*.csv")))
            self.assertEqual(author.read_bytes(),author_bytes)
            self.assertFalse((ROOT/'src/msplatform/workflows/resources/run_round_rod_field_screen.ps1').exists())

            from msplatform.applications.rf_analytic_transport import run_round_rod_transport as calculate_transport
            from msplatform.execution.context import execution_context_from_record
            from msplatform.storage import ArtifactStore

            selected_manifest = file_record(manifest_path)
            original = sample_path.read_bytes()
            case = dict(design_profile_id='hexapole_no_acceleration_full_length', field_screen_manifest=selected_manifest,
                        context=execution_context_from_record(host_context), committed_new_bytes=10_000_000,
                        artifact_store=ArtifactStore(root/'store'))
            result = calculate_transport(**case, run_id='20261203_120002__test__python__round-rod-transport')
            self.assertEqual(result['status'], 'success')
            child_manifest_path = Path(result['manifest']['path'])
            child_manifest = json.loads(child_manifest_path.read_text(encoding='utf-8'))
            self.assertEqual(child_manifest['inputs']['field_screen_samples'], file_record(sample_path, 'required_evidence'))
            self.assertFalse(list(child_manifest_path.parent.rglob('*.csv')))
            self.assertFalse(list(child_manifest_path.parent.rglob(run_round_rod_transport.SAMPLE_FILENAME)))
            self.assertEqual(sample_path.read_bytes(), original)

            # A child cannot borrow a different member if the original typed source is absent.
            hidden = sample_path.with_name('not-the-bound-path.parquet')
            sample_path.rename(hidden)
            try:
                with self.assertRaises((OSError, ValueError, AssertionError)):
                    calculate_transport(**case, run_id='20261203_120003__test__python__missing-bound-screen')
            finally:
                hidden.rename(sample_path)
            self.assertEqual(sample_path.read_bytes(), original)
