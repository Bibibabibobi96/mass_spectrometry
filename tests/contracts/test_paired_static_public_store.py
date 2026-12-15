"""Public paired owner integration with explicitly inert vendor processes."""
from dataclasses import replace
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from msplatform.execution.context import ExecutionContext
from msplatform.execution.processes import ProcessExecutionError
from msplatform.execution.resources import resource_path
from msplatform.execution.run_session import RunSession
from msplatform.storage.store import ArtifactStore
from msplatform.compute.api import calculate
from msplatform.compute.paired_static_field import PairedStaticFieldRequest
from tests.contracts.test_paired_static_store import INERT
from tests.components.single_reflection_oa_tof_mass_analyzer.analysis import test_paired_accelerator_static_field_prepare as preparation

def _paired_inert_transport(actual, session, options, arguments):
    assert options['run_in_native_work']
    opts = options['arguments']
    value = lambda flag: Path(opts[opts.index(flag)+1])
    runtime = value('-RunDir')
    assert runtime == session.native_work_directory() / 'paired'
    for dirname in ('comsol_tmp', 'comsol_recovery', 'comsol_configuration'):
        folder = runtime / dirname
        folder.mkdir()
        (folder/'vendor-private-sentinel').write_bytes(b'inert scratch')
    Path(str(value('-ReportPath'))+'.launcher.attempt1.stdout.log').write_text('sanctioned log', encoding='utf8')
    def receipt(observed):
        row = observed['observation']
        value('-CompletionPath').write_text(json.dumps(dict(schema_version=1, role='comsol_launcher_completion',
            run_id=session.run_id, operations=[dict(operation_id='inert_fixture', observation=dict(
                exit_confirmed=True, returncode=row['exit_code'], process_id=row['root_process_id'],
                process_started_at_utc_ticks=row['root_process_started_at_utc_ticks']))],
            host_release=dict(inherited=True, token='inert-stub', error=None, result=None))), encoding='utf8')
    try:
        result = actual(session, 'paired_comsol', **dict(options, executable=Path(sys.executable), arguments=arguments))
    except ProcessExecutionError as error:
        receipt(error.receipt)
        raise
    receipt(result)
    return result


COMSOL_STUB = r'''
import csv,json,re,sys
from pathlib import Path
run=Path(sys.argv[1]);out=run/'comsol'
point_wire,sample_wire=map(Path,re.findall(r"'([^']+\.csv)'",(run/'inputs/paired_comsol_task.m').read_text(encoding='utf8')))
points=list(csv.DictReader(point_wire.read_text(encoding='utf8').splitlines()))
fields=['point_id','x_mm','y_mm','z_mm','Ex_V_per_m','Ey_V_per_m','Ez_V_per_m']
with sample_wire.open('w',newline='',encoding='utf8') as f:
 w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
 for row in points:w.writerow(dict(row,Ex_V_per_m=1,Ey_V_per_m=2,Ez_V_per_m=3))
saved=sys.argv[2] if len(sys.argv)>2 else ''
model=Path(saved) if saved else out/'paired_accelerator_static.mph'
if not saved:model.write_text('INERT NOT COMSOL',encoding='utf8')
(out/'comsol_field_native_facts.json').write_text(json.dumps(dict(schema_version=2,role='paired_accelerator_field_sample_facts',field_sampler='comsol',coordinate_unit='mm',field_unit=['V/m']*3,point_count=len(points),plan_path=str(run/'inputs/bvp/paired_accelerator_static_field_plan.json'),model_path=str(model),sample_path=str(sample_wire))),encoding='utf8')
if not saved:(out/'comsol_field_solution.json').write_text(json.dumps(dict(role='oatof_paired_accelerator_static_field_solution',schema_version=1,solution_tag='sol1',study_tag='std1',plan_path=str(run/'inputs/bvp/paired_accelerator_static_field_plan.json'),model_path=str(model),status='solved_saved',solution_present=True,mesh_complete=True,tetrahedra=1)),encoding='utf8')
(run/'logs/paired_comsol.bootstrap.log').write_text('STATUS=PASS',encoding='utf8')
'''

def _assert_missing_matlab_stops_before_owner(case, request, context, store):
    run_id = '20261127_145012__test__python__paired-no-matlab-' + request.comsol_source.replace('_','-')
    without_matlab = replace(context, tools={key: value for key, value in context.tools.items() if key != 'matlab_root'})
    with patch.object(RunSession, 'run_process') as process:
        with case.assertRaisesRegex(ValueError, 'requires explicit tool: matlab$'):
            calculate(request, context=without_matlab, artifact_store=store, run_id=run_id, committed_new_bytes=32 * 1024 * 1024)
        process.assert_not_called()
    case.assertIsNone(store.native_run_status(run_id))


@unittest.skipUnless(os.name == 'nt' and shutil.which('pwsh'), 'Windows process owner required')
class PairedStaticPublicStoreTests(unittest.TestCase):
    def test_managed_store_with_inert_simion_and_stub_comsol(self):
        with tempfile.TemporaryDirectory(prefix='paired-public-') as directory:
            root=Path(directory); author=root/'author';author.mkdir()
            store=ArtifactStore(root/'store')
            fixture=preparation.PairedAcceleratorStaticFieldPrepareTests();request, model_path, reference = fixture._store_request(author, store)
            request_path=fixture._write_request(author,request)
            stage=root/'stage.json';limits=dict(wall_clock_seconds=120,transient_run_directory_bytes=32*1024*1024,
                process_tree_working_set_bytes=2*1024**3,minimum_system_available_memory_bytes=1,
                compact_final_retained_bytes=32*1024*1024,automatic_retry_count=0)
            stage.write_text(json.dumps(dict(schema_version=1,role='execution_stage_policy',stages={
                'paired_accelerator_static_field':dict(limits=limits,artifact_retention=dict(policy_version=1,
                **{'class':'solver_review'},reason='inert paired public fixture'))})),encoding='utf8')
            simion=root/'simion_stub.py';simion.write_text(INERT,encoding='utf8')
            comsol=root/'comsol_stub.py';comsol.write_text(COMSOL_STUB,encoding='utf8')
            (root/'bin').mkdir()
            (root/'bin'/'matlab.exe').touch()
            context=ExecutionContext(workspace=root/'study',python_executable=Path(sys.executable),
                powershell_executable=Path(shutil.which('pwsh')),tools={'simion':Path(sys.executable),
                'comsol_launcher':Path(sys.executable),'matlab_root':root},host_state_path=root/'host.sqlite3',
                policy_path=resource_path('host_resource_policy.json'),stage_policy_path=stage)
            actual=RunSession.run_process;model_source=[]
            def transport(session,operation_id,**kwargs):
                if operation_id=='paired_simion':
                    kwargs['arguments']=['-I','-B',str(simion),kwargs['arguments'][-1]]
                elif operation_id=='paired_comsol':
                    return _paired_inert_transport(actual, session, kwargs,
                        ['-I','-B',str(comsol),str(session.run_dir),*model_source])
                return actual(session,operation_id,**kwargs)
            env=dict(MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN='',MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID='',
                     MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE='')
            with patch.dict(os.environ,env),patch.object(RunSession,'run_process',new=transport):
                fresh = PairedStaticFieldRequest(request_path)
                _assert_missing_matlab_stops_before_owner(self, fresh, context, store)
                result=calculate(fresh, context=context, artifact_store=store, run_id='20261127_145000__test__python__paired-public', committed_new_bytes=32 * 1024 * 1024)
                self.assertEqual(result['status'],'success')
                run=Path(result['run_directory'])
                self.assertFalse(list(run.rglob('vendor-private-sentinel')))
                self.assertFalse(list(run.rglob('comsol-*-wire.csv')))
                diagnostic = run/'logs/paired_comsol.bootstrap.log.launcher.attempt1.stdout.log'
                self.assertEqual(diagnostic.read_text(encoding='utf8'), 'sanctioned log')
                self.assertNotIn('wire_sample_path', json.loads((run/'comsol/comsol_field_native_facts.json').read_text()))
                model=run/'comsol/paired_accelerator_static.mph'; original=model.read_bytes()
                model_source.append(str(model))
                saved_model = PairedStaticFieldRequest(request_path, comsol_source='saved_model', source_manifest=run / 'run_manifest.json')
                _assert_missing_matlab_stops_before_owner(self, saved_model, context, store)
                reused=calculate(saved_model, context=context, artifact_store=store, run_id='20261127_145001__test__python__paired-public-saved', committed_new_bytes=32 * 1024 * 1024)
                self.assertEqual(reused['status'],'success')
                self.assertEqual(model.read_bytes(),original)
                self.assertFalse((Path(reused['run_directory'])/'comsol/paired_accelerator_static.mph').exists())
            metrics=json.loads((run/'results/comparison/accelerator_vector_field_metrics.json').read_text(encoding='utf8'))
            self.assertEqual(metrics['sample_points'],2)
            self.assertEqual(metrics['status'],'COMPARISON_COMPLETE')


    def test_completed_samples_enter_store_without_comsol_process(self):
        # Block before importing the request or the application, even when the
        # rest of the suite has already loaded the COMSOL execution module.
        code = """
import sys
sys.path.insert(0, sys.argv[1])
blocked = 'msplatform.adapters.comsol.paired_static_execution'
sys.modules[blocked] = None
from tests.contracts.test_paired_static_public_store import PairedStaticPublicStoreTests
PairedStaticPublicStoreTests('_completed_samples_with_comsol_blocked').debug()
assert sys.modules[blocked] is None
"""
        with tempfile.TemporaryDirectory(prefix='paired-cold-') as outside:
            result = subprocess.run([sys.executable, '-I', '-B', '-c', code, str(Path(__file__).resolve().parents[2])],
                                    cwd=outside, capture_output=True, text=True, encoding='utf-8', timeout=180)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def _completed_samples_with_comsol_blocked(self):
        from msplatform.io.paired_field_samples import read_planned_field_points, write_paired_field_samples
        from tests.contracts.test_simion_rf_fields import publish_terminal_state
        from msplatform.applications.paired_static_preparation import prepare
        from msplatform.io.manifest_records import file_record
        with tempfile.TemporaryDirectory(prefix='paired-samples-store-') as directory:
            root=Path(directory);author=root/'author';author.mkdir()
            store=ArtifactStore(root/'store')
            fixture=preparation.PairedAcceleratorStaticFieldPrepareTests();request, model_path, reference = fixture._store_request(author, store)
            request_path=fixture._write_request(author,request)
            source_run_id='20261204_010001__test__python__paired-sample-source'
            with store.inplace_asset('native_stage','published-sample-fixture',run_id=source_run_id) as (asset,asset_path,_claim,seal):
                run=asset_path/'runs'/source_run_id;(run/'inputs/bvp').mkdir(parents=True);(run/'comsol').mkdir()
                plan=prepare(request_path,run/'inputs/bvp', prepared_model_path=model_path, prepared_model_reference=reference)
                plan_path=run/'inputs/bvp/paired_accelerator_static_field_plan.json'
                points=read_planned_field_points(plan,Path(plan['sample_points']['path']))
                samples=run/'comsol/comsol_field_samples.parquet'
                write_paired_field_samples(samples,points.assign(Ex_V_per_m=1.,Ey_V_per_m=2.,Ez_V_per_m=3.),
                    sampler='comsol',coordinate_frame=plan['coordinate_frame'])
                facts=run/'comsol/comsol_field_native_facts.json'
                model=run/'comsol/paired_accelerator_static.mph';model.write_text('INERT NOT COMSOL',encoding='utf8')
                facts.write_text(json.dumps(dict(schema_version=2,role='paired_accelerator_field_sample_facts',
                    field_sampler='comsol',coordinate_unit='mm',field_unit=['V/m']*3,
                    point_count=len(points),sample_format='parquet',plan_path=str(plan_path),sample_path=str(samples),model_path=str(model))),encoding='utf8')
                completion=run/'results/execution_completion.json';completion.parent.mkdir()
                completion.write_text(json.dumps(dict(schema_version=2,role='managed_stage_completion',
                    run_id=run.name,runtime={})),encoding='utf8')
                manifest=run/'run_manifest.json'
                publish_terminal_state(run, {'status':'success'}, dict(schema_version=2,role='simulation_run_manifest',
                    status='success',project='instrument_assembly',mode='paired_accelerator_static_field',
                    run_id=run.name,inputs={'plan':file_record(plan_path,'required_evidence'),
                        'points':file_record(Path(plan['sample_points']['path']),'required_evidence')},
                    outputs=[file_record(p,'required_evidence') for p in (samples,facts,model,completion)]))
                seal()
            stage=root/'stage.json';limits=dict(wall_clock_seconds=120,transient_run_directory_bytes=32*1024*1024,
                process_tree_working_set_bytes=2*1024**3,minimum_system_available_memory_bytes=1,
                compact_final_retained_bytes=32*1024*1024,automatic_retry_count=0)
            stage.write_text(json.dumps(dict(schema_version=1,role='execution_stage_policy',stages={
                'paired_accelerator_static_field':dict(limits=limits,artifact_retention=dict(policy_version=1,
                **{'class':'solver_review'},reason='inert completed samples fixture'))})),encoding='utf8')
            simion=root/'simion_stub.py';simion.write_text(INERT,encoding='utf8')
            context=ExecutionContext(workspace=root/'study',python_executable=Path(sys.executable),
                powershell_executable=Path(shutil.which('pwsh')),tools={'simion':Path(sys.executable)},
                host_state_path=root/'host.sqlite3',policy_path=resource_path('host_resource_policy.json'),stage_policy_path=stage)
            actual=RunSession.run_process;operations=[]
            def transport(session,operation_id,**kwargs):
                operations.append(operation_id)
                if operation_id=='paired_simion':kwargs['arguments']=['-I','-B',str(simion),kwargs['arguments'][-1]]
                return actual(session,operation_id,**kwargs)
            original = {path: path.read_bytes() for path in (manifest, plan_path, samples, facts, model)}
            env=dict(MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN='',MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID='',
                     MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE='')
            with patch.dict(os.environ,env),patch.object(RunSession,'run_process',new=transport):
                selected = PairedStaticFieldRequest(request_path, comsol_source='saved_samples', source_manifest=manifest)
                options = dict(context=context, artifact_store=store, committed_new_bytes=32 * 1024 * 1024)
                result = calculate(selected, run_id='20261127_145002__test__python__paired-public-samples', **options)
                with self.assertRaises(ModuleNotFoundError) as missing:
                    calculate(PairedStaticFieldRequest(request_path),
                              run_id='20261127_145003__test__python__paired-no-comsol', **options)
                self.assertEqual(missing.exception.name, 'msplatform.adapters.comsol.paired_static_execution')
                with self.assertRaisesRegex(ValueError, 'must belong to this ArtifactStore'):
                    calculate(selected, run_id='20261127_145004__test__python__paired-wrong-store',
                              **dict(options, artifact_store=ArtifactStore(root/'wrong-store')))
                changed = dict(request, numerical_domain=dict(request['numerical_domain']))
                mesh = dict(changed['numerical_domain']['comsol_mesh'])
                mesh['global_automatic_level'] = 4 if mesh['global_automatic_level'] == 5 else 5
                changed['numerical_domain']['comsol_mesh'] = mesh
                different = author/'different-bvp.json'
                different.write_text(json.dumps(changed), encoding='utf-8')
                with self.assertRaisesRegex(ValueError, 'saved COMSOL samples common BVP differs'):
                    calculate(PairedStaticFieldRequest(different, 'saved_samples', manifest),
                              run_id='20261127_145005__test__python__paired-wrong-bvp', **options)
                try:
                    samples.write_bytes(b'X'+original[samples][1:])
                    with self.assertRaisesRegex(ValueError, 'guarded file SHA-256 does not match'):
                        calculate(selected, run_id='20261127_145006__test__python__paired-tampered', **options)
                finally:
                    samples.write_bytes(original[samples])
            self.assertEqual(result['status'],'success')
            self.assertEqual(operations,['paired_simion','paired_analysis'])
            from msplatform.compute import paired_static_field
            run = Path(result['run_directory'])
            summary = json.loads((run/'summary.json').read_text(encoding='utf8'))
            self.assertEqual((summary['comsol_native_count'],summary['comsol_source']),(0,'completed_samples'))
            from msplatform.results.vector_field_comparison import read_vector_field_comparison
            comparison = run/'results/comparison'
            metrics = json.loads((comparison/'accelerator_vector_field_metrics.json').read_text(encoding='utf8'))
            table = read_vector_field_comparison(comparison, metrics['comparison_product'])
            self.assertEqual(table['point_id'].to_pylist(), sorted(points['point_id'].tolist()))
            self.assertFalse((comparison/'accelerator_vector_field_comparison.csv').exists())
            self.assertEqual({path: path.read_bytes() for path in original}, original)
            self.assertTrue(ArtifactStore(store.root, create=False).inspect_run(result['store_run_id']).is_dir())

            self.assertEqual((run/'inputs/paired_calculation.py').read_bytes(),
                             Path(paired_static_field.__file__).read_bytes())
            self.assertEqual(json.loads((run/'run_config.json').read_text())['parameters']['comsol_source'],
                             'saved_samples')

            with store._db() as db:
                required=db.execute('SELECT required FROM refs WHERE run_id=? AND asset_id=?',(result['store_run_id'],asset)).fetchone()
            self.assertEqual(required,(1,))

PREPARED_FAILURE = r'''
import json,sys
from pathlib import Path
run=Path(sys.argv[1]);out=run/'comsol';plan=run/'inputs/bvp/paired_accelerator_static_field_plan.json'
model=out/'paired_accelerator_static.mph';model.write_bytes(b'INERT PREPARED NOT COMSOL')
(out/'comsol_field_solution.json').write_text(json.dumps(dict(schema_version=1,role='oatof_paired_accelerator_static_field_solution',status='prepared_saved',solution_present=False,solution_tag='sol1',study_tag='std1',mesh_complete=True,tetrahedra=1,plan_path=str(plan),model_path=str(model))),encoding='utf8')
sys.exit(7)
'''
PREPARED_REOPEN = r'''
import csv,json,re,sys
from pathlib import Path
run=Path(sys.argv[1]);source=Path(sys.argv[2]);assert source.read_bytes()==b'INERT PREPARED NOT COMSOL'
out=run/'comsol';plan=run/'inputs/bvp/paired_accelerator_static_field_plan.json'
point_wire,sample_wire=map(Path,re.findall(r"'([^']+\.csv)'",(run/'inputs/paired_comsol_task.m').read_text(encoding='utf8')))
points=list(csv.DictReader(point_wire.read_text(encoding='utf8').splitlines()))
fields=['point_id','x_mm','y_mm','z_mm','Ex_V_per_m','Ey_V_per_m','Ez_V_per_m']
with sample_wire.open('w',newline='',encoding='utf8') as f:
 w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
 for row in points:w.writerow(dict(row,Ex_V_per_m=1,Ey_V_per_m=2,Ez_V_per_m=3))
model=out/'paired_accelerator_static.mph';model.write_bytes(b'INERT SOLVED NOT COMSOL')
(out/'comsol_field_native_facts.json').write_text(json.dumps(dict(schema_version=2,role='paired_accelerator_field_sample_facts',field_sampler='comsol',coordinate_unit='mm',field_unit=['V/m']*3,point_count=len(points),plan_path=str(plan),model_path=str(model),sample_path=str(sample_wire))),encoding='utf8')
(out/'comsol_field_solution.json').write_text(json.dumps(dict(schema_version=1,role='oatof_paired_accelerator_static_field_solution',status='solved_saved',solution_present=True,solution_tag='sol1',study_tag='std1',mesh_complete=True,tetrahedra=1,plan_path=str(plan),model_path=str(model))),encoding='utf8')
(run/'logs/paired_comsol.bootstrap.log').write_text('STATUS=PASS',encoding='utf8')
'''

@unittest.skipUnless(os.name == 'nt' and shutil.which('pwsh'), 'Windows process owner required')
class PairedPreparedRecoveryTests(unittest.TestCase):
    def test_failed_prepared_store_proof_and_new_run(self):
        from msplatform.adapters.comsol.paired_static_model_source import guard_paired_failed_prepared_model
        with tempfile.TemporaryDirectory(prefix='paired-prepared-') as directory:
            root=Path(directory);author=root/'author';author.mkdir()
            store=ArtifactStore(root/'store')
            fixture=preparation.PairedAcceleratorStaticFieldPrepareTests();request, model_path, reference = fixture._store_request(author, store)
            request_path=fixture._write_request(author,request)
            stage=root/'stage.json';limits=dict(wall_clock_seconds=120,transient_run_directory_bytes=32*1024*1024,
                process_tree_working_set_bytes=2*1024**3,minimum_system_available_memory_bytes=1,
                compact_final_retained_bytes=32*1024*1024,automatic_retry_count=0)
            stage.write_text(json.dumps(dict(schema_version=1,role='execution_stage_policy',stages={
                'paired_accelerator_static_field':dict(limits=limits,artifact_retention=dict(policy_version=1,
                **{'class':'solver_review'},reason='inert prepared recovery fixture'))})),encoding='utf8')
            simion=root/'simion_stub.py';simion.write_text(INERT,encoding='utf8')
            failure=root/'failure_stub.py';failure.write_text(PREPARED_FAILURE,encoding='utf8')
            reopen=root/'reopen_stub.py';reopen.write_text(PREPARED_REOPEN,encoding='utf8')
            (root/'bin').mkdir()
            (root/'bin'/'matlab.exe').touch()
            context=ExecutionContext(workspace=root/'study',python_executable=Path(sys.executable),
                powershell_executable=Path(shutil.which('pwsh')),tools={'simion':Path(sys.executable),
                'comsol_launcher':Path(sys.executable),'matlab_root':root},host_state_path=root/'host.sqlite3',
                policy_path=resource_path('host_resource_policy.json'),stage_policy_path=stage)
            actual=RunSession.run_process;source=[]
            def transport(session,operation_id,**kwargs):
                if operation_id=='paired_simion':kwargs['arguments']=['-I','-B',str(simion),kwargs['arguments'][-1]]
                elif operation_id=='paired_comsol':
                    arguments = (['-I','-B',str(reopen),str(session.run_dir),source[0]] if source
                                 else ['-I','-B',str(failure),str(session.run_dir)])
                    return _paired_inert_transport(actual, session, kwargs, arguments)
                return actual(session,operation_id,**kwargs)
            env=dict(MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN='',MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID='',
                     MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE='')
            with patch.dict(os.environ,env),patch.object(RunSession,'run_process',new=transport):
                with self.assertRaises(Exception) as first_failure:
                    calculate(PairedStaticFieldRequest(request_path), context=context, artifact_store=store, run_id='20261127_145010__test__python__paired-failed', committed_new_bytes=32 * 1024 * 1024)
                manifests=list(store.root.glob('assets/native_stage/*/*/runs/*paired-failed/run_manifest.json'))
                self.assertEqual(len(manifests),1);manifest=manifests[0]
                outputs=json.loads(manifest.read_text(encoding='utf8'))['outputs']
                self.assertTrue(any(Path(item['path']).name=='comsol_field_solution.json' for item in outputs),
                    f'original failure: {first_failure.exception!r}; attrs: {vars(first_failure.exception)!r}; outputs: {[Path(item["path"]).name for item in outputs]}')
                with guard_paired_failed_prepared_model(store,manifest) as guarded:
                    self.assertEqual(guarded['source_stage'],'prepared_saved')
                    source.append(guarded['model']['path']);before=Path(source[0]).read_bytes()
                with store._db() as db:
                    failed_id=db.execute("SELECT id FROM assets WHERE state='failed'").fetchone()[0]
                failed_prepared = PairedStaticFieldRequest(request_path, comsol_source='failed_prepared', source_manifest=manifest)
                _assert_missing_matlab_stops_before_owner(self, failed_prepared, context, store)
                result=calculate(failed_prepared, context=context, artifact_store=store, run_id='20261127_145011__test__python__paired-prepared', committed_new_bytes=32 * 1024 * 1024)
                self.assertEqual(result['status'],'success')
                self.assertEqual(Path(source[0]).read_bytes(),before)
                self.assertEqual(store.asset_status(failed_id)['state'],'failed')
                self.assertEqual((Path(result['run_directory'])/'comsol/paired_accelerator_static.mph').read_bytes(),b'INERT SOLVED NOT COMSOL')
