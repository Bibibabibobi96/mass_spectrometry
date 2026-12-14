"""Software-only saved-field query grammar and source guard replay; no COMSOL."""
from __future__ import annotations

import copy
from contextlib import nullcontext, redirect_stderr, redirect_stdout
import csv
import io
import json
from pathlib import Path
import tempfile
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.adapters.comsol import oa_transverse_sampling as adapter
from msplatform.applications import oa_saved_transverse_field as application
from msplatform.inputs.oa_saved_transverse_field import OaSavedTransverseFieldRequest
from msplatform.io.manifest_records import file_record

PACKAGE=Path(application.__file__).parents[1]


class SavedTransverseSamplingTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='oa-transverse-sampling-');self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.contract=json.loads((PACKAGE/'components/single_reflection_oa_tof/config/resolved_geometry.json').read_text(encoding='utf-8'))

    def test_exact_original_query_grid_receipt_and_negative_replays(self):
        points=adapter.sampling_points(self.contract)
        self.assertEqual(len(points),31*98)
        self.assertEqual(len({point[1] for point in points}),31)
        self.assertEqual({point[3]:sum(row[3]==point[3] for row in points) for point in points},dict(stage1=31*29,stage2=31*69))
        samples=self.root/'samples.csv'
        with samples.open('w',newline='',encoding='utf-8') as stream:
            writer=csv.writer(stream);writer.writerow(adapter.COLUMNS)
            # Synthetic constant values exercise transport only, not saved native physics.
            writer.writerows((*point,0.,0.,1.,0.) for point in points)
        proof=dict(schema_version=1,role='oa_saved_static_on_transverse_query',dataset='dset1',solution='sol1',
            geometry_unit='mm',field_unit='V/m',potential_unit='V',static_on_verified=True,geometry_verified=True,
            field_solve_count=0,particle_solve_count=0,y_count=31,z_count=98,row_count=3038)
        receipt=self.root/'receipt.json';receipt.write_text(json.dumps(proof),encoding='utf-8')
        before=samples.read_bytes()
        self.assertEqual(adapter.validate_export(samples,receipt,self.contract),proof)
        for key,value in dict(dataset='pdset1',solution='sol2',geometry_unit='m',static_on_verified=False,
                              geometry_verified=False,field_solve_count=1,row_count=3037,schema_version=True).items():
            bad=dict(proof,**{key:value});receipt.write_text(json.dumps(bad),encoding='utf-8')
            with self.assertRaises(ValueError):adapter.validate_export(samples,receipt,self.contract)
        receipt.write_text(json.dumps(proof),encoding='utf-8')
        with samples.open(newline='',encoding='utf-8') as stream:rows=list(csv.DictReader(stream))
        rows[-1]['x_mm']=str(points[-1][0]+1.)
        with samples.open('w',newline='') as stream:
            writer=csv.DictWriter(stream,fieldnames=adapter.COLUMNS);writer.writeheader();writer.writerows(rows)
        with self.assertRaises(ValueError):adapter.validate_export(samples,receipt,self.contract)
        samples.write_bytes(before)
        bad=copy.deepcopy(self.contract);bad['accelerator_topology']={}
        with self.assertRaises(ValueError):adapter.sampling_points(bad)

    def test_current_source_identity_unknown_family_and_legacy_selector_refusals(self):
        model=self.root/'inert.mph';model.write_bytes(b'INERT BINDING FIXTURE NEVER OPENED BY A VENDOR')
        contract=self.root/'resolved.json';contract.write_text(json.dumps(self.contract),encoding='utf-8')
        source=self.root/'source.ion';source.write_text('inert source binding')
        context=self.root/'saved.json'
        value=dict(schema_version=2,role='oa_tof_two_zone_saved_particle_solution',native_mode='oa_two_zone_comsol',label='OaTwoZoneN100',
            solution_tag='sol2',dataset_tag='pdset1',native_particle_solve_count=1,particle_count=100,
            model_save_state='gui_update_complete',saved_model_bytes=model.stat().st_size,
            contract_path=str(contract),source_path=str(source),solution_times_s=[0.,1.])
        context.write_text(json.dumps(value),encoding='utf-8')
        artifact=SimpleNamespace(producer=dict(status='success'),metadata=dict(sync_status='complete',model_save_state='gui_update_complete'),
            data_path=lambda name:dict(model=model,resolved_contract=contract,source=source,saved_context=context)[name])
        self.assertEqual(application.admit_saved_source(artifact),self.contract)
        historical = dict(value, schema_version=1, role='oatof_saved_particle_solution', label='previous_label')
        historical.pop('native_mode')
        context.write_text(json.dumps(historical),encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'fresh two-zone native context identity'):
            application.admit_saved_source(artifact)
        context.write_text(json.dumps(value),encoding='utf-8')
        before=model.read_bytes()
        artifact.metadata['sync_status']='not_run'
        with self.assertRaises(ValueError):application.admit_saved_source(artifact)
        artifact.metadata['sync_status']='complete';value['dataset_tag']='dset1';context.write_text(json.dumps(value))
        with self.assertRaises(ValueError):application.admit_saved_source(artifact)
        self.assertEqual(model.read_bytes(),before)
        with self.assertRaises(ValueError):OaSavedTransverseFieldRequest(dict(manifest=file_record(model),product_id='formal_model'))

    def test_only_explicit_read_only_native_resource_and_old_controller_absent(self):
        self.assertFalse((PACKAGE/'workflows/resources/run_accelerator_transverse_field_uniformity.ps1').exists())
        text=(PACKAGE/'adapters/comsol/matlab'/adapter.EXPORTER).read_text(encoding='utf-8')
        self.assertTrue(text.startswith('function receipt = export_accelerator_transverse_field_uniformity('))
        for forbidden in ('getenv(', 'mphsave(', '.run;', '.run(', 'OATOF_PROJECT_ROOT', 'formalModel'):
            self.assertNotIn(forbidden,text)
        self.assertIn("getString('solution')),'sol1'",text)
        self.assertIn("'unit',{'V/m','V/m','V/m','V'}",text)
        self.assertIn('verifyGeometryAndDrive(model,geom,contract)',text)

    def test_public_cli_selects_typed_store_stage_without_launching_a_vendor(self):
        from msplatform.cli import main
        from msplatform.storage import ArtifactStore
        # This is a front-door wiring proof. Source admission is covered separately;
        # the two owner/native seams are controlled and no managed stage is started.
        manifest=self.root/'formal/comsol/run_manifest.json';manifest.parent.mkdir(parents=True)
        manifest.write_text('{}',encoding='utf-8')
        reference=dict(manifest=file_record(manifest),product_id='saved_model')
        selection=self.root/'reference.json';selection.write_text(json.dumps(reference),encoding='utf-8')
        limits=dict(wall_clock_seconds=60,transient_run_directory_bytes=104857600,
            process_tree_working_set_bytes=1073741824,minimum_system_available_memory_bytes=1,
            compact_final_retained_bytes=10485760,automatic_retry_count=0)
        stages=self.root/'stages.json'
        stages.write_text(json.dumps(dict(schema_version=1,role='execution_stage_policy',stages=dict(
            sample_oa_transverse_field=dict(limits=limits,artifact_retention=dict(
                policy_version=1,**{'class':'solver_review'},reason='software wiring fixture'))))),encoding='utf-8')
        environment=self.root/'environment.json'
        host_state=self.root/'private-not-opened.sqlite3'
        tools=dict(python=sys.executable,powershell=str(self.root/'not-launched-pwsh'))
        unrelated={name:self.root/f'not-selected-{name}.exe' for name in ('comsol','simion','solidworks')}
        tools.update({name:str(path) for name,path in unrelated.items()})

        def write_environment():
            environment.write_text(json.dumps(dict(schema_version=1,role='execution_environment',tools=tools,
                policy=dict(host_state_path=str(host_state)),
                profiles=dict(software=dict(stage_policy_path=str(stages))))),encoding='utf-8')

        argv=['oa-sample-saved-transverse-field','--model-reference',str(selection),
            '--execution-environment',str(environment),'--workspace',str(self.root),
            '--environment-profile','software','--artifact-root',str(self.root/'store')]
        launcher=self.root/'inert-launcher.ps1';launcher.write_bytes(b'# INERT, never launched')
        matlab=self.root/'bin/matlab.exe';matlab.parent.mkdir()
        checked=[]
        original_is_file=Path.is_file

        def audit_file(path):
            if path in unrelated.values():self.fail(f'unselected software path was probed: {path}')
            if path in (launcher,matlab):checked.append(path)
            return original_is_file(path)

        for expected,configure in (('comsol_launcher, matlab',False),('matlab',True)):
            with self.subTest(missing=expected):
                if configure:tools.update(comsol_launcher=str(launcher),matlab_root=str(self.root))
                write_environment();checked.clear()
                with patch.object(Path,'is_file',audit_file), \
                        patch.object(application,'standalone_native_store') as store_scope, \
                        patch.object(application,'guard_native_source') as guard, \
                        patch.object(application,'run_managed_stage') as stage,redirect_stderr(io.StringIO()) as errors:
                    with self.assertRaises(SystemExit) as failure:main(argv)
                    self.assertEqual(failure.exception.code,2)
                    self.assertIn('requires explicit tool: '+expected+'\n',errors.getvalue())
                    store_scope.assert_not_called();guard.assert_not_called();stage.assert_not_called()
                self.assertEqual(checked,[launcher,matlab] if configure else [])
                self.assertFalse(host_state.exists())

        matlab.write_bytes(b'INERT presence fixture, not executable');checked.clear()
        source=SimpleNamespace(reference=reference)
        before={p:p.read_bytes() for p in (manifest,selection,environment,stages)}
        with patch.object(Path,'is_file',audit_file), \
                patch.object(application,'standalone_native_store',return_value=nullcontext({})) as owner, \
                patch.object(application,'guard_native_source',return_value=nullcontext(source)) as guard, \
                patch.object(application,'admit_saved_source') as admission, \
                patch.object(application,'run_managed_stage',return_value=dict(status='success')) as stage, \
                redirect_stdout(io.StringIO()):
            self.assertEqual(main(argv),0)
            self.assertIsInstance(owner.call_args.args[0],ArtifactStore)
            self.assertEqual(owner.call_args.args[0].root,self.root/'store')
            self.assertEqual(guard.call_args.kwargs['expected_kind'],'oa_two_zone_saved_model')
            admission.assert_called_once_with(source)
            self.assertEqual(stage.call_args.kwargs['expected_operation_ids'],('sample_transverse',))
            self.assertEqual(stage.call_args.kwargs['payload']['stage_policy']['limits'],limits)
            self.assertEqual(stage.call_args.kwargs['commitment_inputs'],[file_record(stages,'required_evidence')])
        self.assertEqual(checked,[launcher,matlab])
        # Actual source guard refuses unsealed raw data before the native stage.
        with patch.object(application,'standalone_native_store',return_value=nullcontext({})), \
                patch.object(application,'run_managed_stage') as stage,redirect_stderr(io.StringIO()) as errors:
            with self.assertRaises(SystemExit) as failure:
                main(argv)
            self.assertEqual(failure.exception.code,2)
            self.assertIn('outside the expected owner root',errors.getvalue())
            stage.assert_not_called()
        reference['product_id']='formal_model';selection.write_text(json.dumps(reference),encoding='utf-8')
        with redirect_stderr(io.StringIO()),self.assertRaises(SystemExit) as failure:main(argv)
        self.assertEqual(failure.exception.code,2)
        selection.write_bytes(before[selection])
        for path,raw in before.items():self.assertEqual(path.read_bytes(),raw)

    def test_existing_run_session_receives_exact_native_abi_and_failure_preserves_source(self):
        working=self.root/'formal-working';working.mkdir()
        model=working/'source.mph';model.write_bytes(b'INERT MODEL NOT OPENED BY A VENDOR')
        contract=working/'resolved.json';contract.write_text(json.dumps(self.contract),encoding='utf-8')
        matlab,launcher=working/'matlab-code',working/'launcher.ps1'
        before=model.read_bytes()
        owner=self
        from msplatform.applications.oa_accelerator_field import _write_transverse_field
        from msplatform.results.oa_transverse_field import SAMPLE_FILENAME, read_transverse_samples
        class Session:
            expected_operation_ids=('sample_transverse',)
            run_id='inert-sampling-transport'
            def __init__(self,root,fail=False):
                self.run_dir=root;self.input_dir=root/'inputs';self.log_dir=root/'logs'
                self.input_dir.mkdir(parents=True);self.log_dir.mkdir()
                self.context=SimpleNamespace(powershell_executable=Path('pwsh.exe'),workspace=root,
                    python_executable=Path('python.exe'),host_state_path=root/'host',policy_path=root/'policy',
                    tools=dict(comsol_launcher=root/'vendor-launcher',matlab_root=root/'matlab'))
                self.fail=fail;self.calls=[];self.uncertain=None
                self.private=root.parent/(root.name+'-private')
                self.private.mkdir()
            def native_work_directory(self):
                return self.private
            def mark_native_work_writer_uncertain(self, value):
                self.uncertain=value
            def declare_file(self,path,role):
                owner.assertEqual(role,'required_evidence');return Path(path)
            def run_process(self,operation,**kwargs):
                self.calls.append((operation,kwargs));owner.assertEqual(operation,'sample_transverse')
                owner.assertEqual(kwargs['role'],'COMSOL')
                task=self.input_dir/'sample_transverse.m'
                report=self.log_dir/'transverse_sampling.txt'
                completion=self.log_dir/'transverse_sampling.launcher.json'
                receipt=self.run_dir/'results/transverse_sampling_receipt.json'
                output=self.private/'accelerator_transverse_field_samples.native.csv'
                runtime=self.private/'sample_transverse'
                args=kwargs['arguments']
                for flag, value in {
                    '-File': launcher, '-WorkingDirectory': self.run_dir,
                    '-ComsolLauncherPath': self.context.tools['comsol_launcher'], '-MatlabRootPath': self.context.tools['matlab_root'],
                    '-TaskScript': task, '-ReportPath': report, '-CompletionPath': completion,
                    '-RunDir': runtime, '-RunId': self.run_id, '-StartupAttempts': '1',
                }.items():
                    owner.assertEqual(args.count(flag),1,flag)
                    owner.assertEqual(args[args.index(flag)+1],str(value),flag)
                paths=(matlab,model,contract,output,report,receipt)
                owner.assertTrue(all(path.is_absolute() for path in paths))
                directory,*arguments=["'"+str(path).replace("'","''")+"'" for path in paths]
                owner.assertEqual(task.read_text(encoding='utf-8').splitlines(),[
                    'addpath('+directory+');',
                    'export_accelerator_transverse_field_uniformity('+','.join(arguments)+');',
                ])
                owner.assertEqual(kwargs['immutable_input_records'],[file_record(path) for path in (model,contract,task)])
                owner.assertIs(kwargs['run_in_native_work'], True)
                owner.assertIsNone(self.uncertain)
                temp=runtime/'comsol_tmp';temp.mkdir()
                (temp/'inert.tmp').write_text('vendor scratch',encoding='utf-8')
                log=report.with_suffix('.txt.launcher.attempt1.stdout.log')
                log.write_text('inert diagnostic',encoding='utf-8')
                if self.fail:
                    output.write_text('partial private wire',encoding='utf-8')
                    raise RuntimeError('inert native process failure')
                with output.open('w',newline='',encoding='utf-8') as stream:
                    writer=csv.writer(stream);writer.writerow(adapter.COLUMNS)
                    writer.writerows((*point,0.,0.,1.,point[2]) for point in adapter.sampling_points(owner.contract))
                proof=dict(schema_version=1,role='oa_saved_static_on_transverse_query',dataset='dset1',solution='sol1',
                    geometry_unit='mm',field_unit='V/m',potential_unit='V',static_on_verified=True,geometry_verified=True,
                    field_solve_count=0,particle_solve_count=0,y_count=31,z_count=98,row_count=3038)
                receipt.write_text(json.dumps(proof),encoding='utf-8')
                launch_receipt = dict(schema_version=1, role='comsol_launcher_completion', run_id=self.run_id,
                    operations=[dict(operation_id='launcher-attempt-1', observation=dict(exit_confirmed=True,
                        returncode=0, process_id=111, process_started_at_utc_ticks=222))],
                    host_release=dict(inherited=False, token='fixture',
                        result=dict(status='released', token='fixture'), error=None))
                completion.write_text(json.dumps(launch_receipt), encoding='utf-8')
                report.write_text('known sampled inert fixture', encoding='utf-8')
        for fail in (False,True):
            session=Session(working/str(fail),fail)
            kwargs=dict(model_record=file_record(model),contract_path=contract,matlab=matlab,
                launcher=launcher,sources=[],limits={})
            if fail:
                with self.assertRaisesRegex(RuntimeError,'inert native process failure'):adapter.sample_saved_field(session,**kwargs)
                self.assertTrue(session.uncertain)
                self.assertFalse(list((session.run_dir/'results').iterdir()))
            else:
                rows,receipt,proof=adapter.sample_saved_field(session,**kwargs)
                self.assertTrue(receipt.is_file())
                self.assertEqual(proof['row_count'],3038)
                self.assertFalse(session.uncertain)
                from msplatform.results.oa_transverse_field import write_transverse_samples
                samples = session.run_dir/'results'/SAMPLE_FILENAME
                record = write_transverse_samples(samples,rows)
                wire = session.private/'accelerator_transverse_field_samples.native.csv'
                wire.unlink()
                typed = read_transverse_samples(record).to_pylist()
                expected = [dict(zip(adapter.COLUMNS, (*point, 0., 0., 1., point[2])))
                            for point in adapter.sampling_points(self.contract)]
                self.assertEqual(typed,expected)
                metrics = _write_transverse_field(samples,contract,output_dir=samples.parent,sample_record=record)
                self.assertEqual(metrics['inputs']['samples'],record)
                self.assertTrue(metrics['curve_product']['rows'])
                with self.assertRaises((ValueError, AssertionError)):
                    read_transverse_samples({**record,'sha256':'0'*64})
            self.assertTrue((session.log_dir/'transverse_sampling.txt.launcher.attempt1.stdout.log').is_file())
            self.assertFalse(list(session.run_dir.rglob('inert.tmp')))
            self.assertFalse(list(session.run_dir.rglob('*.csv')))
            self.assertEqual(len(session.calls),1);self.assertEqual(model.read_bytes(),before)
