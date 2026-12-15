"""Paired static SIMION Store path with actual inert process-owner calls."""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from msplatform.applications.paired_static_simion import run_paired_static_simion
from msplatform.adapters.simion.resources import native_resource_path
from msplatform.execution import owner
from msplatform.execution.context import ExecutionContext
from msplatform.execution.resources import resource_path
from msplatform.execution.run_session import RunSession
from msplatform.io.manifest_records import file_record
from msplatform.storage.store import ArtifactStore

INERT = r'''
import json,sys
from pathlib import Path
from msplatform.applications import paired_static_worker as w
original=w._run_native
request=json.loads(Path(sys.argv[-1]).read_text(encoding='utf8'))
def inert(context,*,name,arguments,directory,run_directory,limits,records,marker=None):
    outputs=[]
    if name=='gem2pa': outputs=[arguments[-1]]
    elif name=='refine': outputs=[arguments[5]]
    elif name=='detach': outputs=[arguments[-1]]
    if name=='sample':
        import re
        task=Path(arguments[-1]).read_text(encoding='utf8')
        points=json.loads(re.search(r'sample_points=\{path=("[^"]+"),count=',task)[1])
        p=request['parameters']; code=("import csv\nfrom pathlib import Path\np="+repr(p)+"\n"
            "rows=list(csv.DictReader(open("+repr(points)+",encoding='utf8')))\n"
            "fields=['point_id','x_mm','y_mm','z_mm','Ex_V_per_m','Ey_V_per_m','Ez_V_per_m']\n"
            "f=open(Path(p['execution_directory'])/'native-field-samples.csv','w',encoding='utf8',newline='');w=csv.DictWriter(f,fieldnames=fields);w.writeheader()\n"
            "for r in rows: w.writerow(dict(r,Ex_V_per_m=1,Ey_V_per_m=2,Ez_V_per_m=3))\n"
            "f.close();Path(p['facts_path']).write_text('schema_version=2\\nrole=paired_accelerator_field_sample_facts\\nfield_sampler=simion\\napi=pa:field_vc\\nnative_field_unit=V/gu\\nexport_field_unit=V/m\\nfield_sign=negative_potential_gradient\\npoint_count='+str(len(rows))+'\\n',encoding='utf8')\n")
    else:
        code="from pathlib import Path;outputs="+repr(outputs)+"\nfor p in outputs: Path(p).write_bytes(b'INERT_NOT_PA')\n"
    code += "print("+repr(marker or 'GEM2PA_INERT_PASS')+")"
    return original(context,name=name,arguments=['-c',code],directory=directory,run_directory=run_directory,
        limits=limits,records=records,marker=marker)
w._run_native=inert
w.main()
'''

@unittest.skipUnless(os.name == 'nt' and shutil.which('pwsh'), 'Windows process owner required')
class PairedStaticStoreTests(unittest.TestCase):
    def test_retired_simion_worker_is_not_an_entry(self):
        import importlib.util
        self.assertIsNone(importlib.util.find_spec('msplatform.adapters.simion.paired_static_execution'))

    def test_cached_verification_binds_all_consumed_bytes(self):
        from msplatform.results.paired_static_cache import valid_cache_evidence
        from msplatform.adapters.simion.paired_static_sample_facts import validate_native_facts
        from msplatform.io.file_identity import file_sha256
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            contents={'paired_static_on.pa':'PA', 'verification_points.csv':'point_id,x_mm,y_mm,z_mm\n1,0,0,0\n',
                'verification_samples.csv':'point_id,x_mm,y_mm,z_mm,Ex_V_per_m,Ey_V_per_m,Ez_V_per_m\n1,0,0,0,1,2,3\n',
                'verification_facts.txt':'backend=SIMION\napi=pa:field_vc\nnative_field_unit=V/gu\nexport_field_unit=V/m\nfield_sign=negative_potential_gradient\npoint_count=1\n',
                'verification_task.lua':'INERT'}
            for name,text in contents.items(): (root/name).write_text(text,encoding='utf8')
            proof=dict(schema_version=1,role='paired_static_pa_sample_verification',
                pa_sha256=file_sha256(root/'paired_static_on.pa'),points_sha256=file_sha256(root/'verification_points.csv'),
                samples_sha256=file_sha256(root/'verification_samples.csv'),facts_sha256=file_sha256(root/'verification_facts.txt'),
                task_sha256=file_sha256(root/'verification_task.lua'),sampler_sha256='A'*64,point_count=1)
            (root/'verification.json').write_text(json.dumps(proof),encoding='utf8')
            # Historical cache facts remain admissible, but cannot complete a fresh sampler.
            with self.assertRaises(ValueError):
                validate_native_facts(root/'verification_facts.txt', 1)
            self.assertTrue(valid_cache_evidence(root, validate_native_facts=validate_native_facts))
            (root/'verification_samples.csv').write_text('tampered',encoding='utf8')
            self.assertFalse(valid_cache_evidence(root, validate_native_facts=validate_native_facts))
            (root/'verification_samples.csv').write_text(contents['verification_samples.csv'],encoding='utf8')
            proof['point_count']=2
            (root/'verification.json').write_text(json.dumps(proof),encoding='utf8')
            self.assertFalse(valid_cache_evidence(root, validate_native_facts=validate_native_facts))

    def test_plan_gem_mismatch_rejected_before_owner(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); original=root/'original.gem'; original.write_text('A',encoding='utf8')
            changed=root/'different.gem'; changed.write_text('B',encoding='utf8')
            points=root/'points.csv'; points.write_text('point_id,x_mm,y_mm,z_mm\n1,0,0,0\n',encoding='utf8')
            plan=root/'plan.json';plan.write_text(json.dumps(dict(role='oatof_paired_accelerator_static_field_plan',
                native_geometry_compilation=dict(gem_record=file_record(original,'required_evidence')),
                sample_points=dict(path=str(points),count=1))),encoding='utf8')
            store=object(); session=SimpleNamespace(expected_operation_ids=('paired',))
            with patch('msplatform.applications.paired_static_simion.current_managed_native_store',return_value={'store':store}), \
                 patch('msplatform.applications.paired_static_simion.current_native_artifact_scope',return_value={'store':store}):
                with self.assertRaisesRegex(ValueError,'GEM differs'):
                    run_paired_static_simion(session,operation_id='paired',plan_record=file_record(plan,'required_evidence'),
                        gem_record=file_record(changed,'required_evidence'),points_record=file_record(points,'required_evidence'),
                        resources={'builder':original,'exporter':original,'sampler':original},limits={})

    def test_adapter_worker_miss_hit_and_failure_without_processes(self):
        from msplatform.applications import paired_static_worker as worker
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            logs, scratch, results = root/'logs', root/'logs/native', root/'results'
            scratch.mkdir(parents=True); results.mkdir()
            points, gem = root/'points.csv', root/'paired.gem'
            points.write_text('point_id,x_mm,y_mm,z_mm\n1,0,0,0\n', encoding='utf8')
            gem.write_text('INERT_GEM', encoding='utf8')
            resources = {name: root/(name+'.lua') for name in ('builder', 'exporter', 'sampler')}
            for path in resources.values(): path.write_text('INERT_RESOURCE', encoding='utf8')
            grid = dict(dimensions=dict(nx=2,ny=2,nz=2), cell_mm_xyz=dict(x=1.,y=1.,z=1.),
                        instance_origin_mm=dict(x=0.,y=0.,z=0.))
            plan = dict(role='oatof_paired_accelerator_static_field_plan', coordinate_frame='paired-test-frame',
                native_geometry_compilation=dict(grid=grid), static_on_electrode_voltages_v={'1':1.,'2':0.},
                sample_points=dict(path=str(points),count=1))
            p = dict(plan=plan, run_directory=str(root), log_directory=str(logs), execution_directory=str(scratch),
                receipt_path=str(results/'worker.json'), samples_path=str(results/'samples.parquet'),
                facts_path=str(logs/'facts.txt'), resources={name:str(path) for name,path in resources.items()},
                gem_record=file_record(gem), points_record=file_record(points), disposition='miss', limits={})
            calls = []
            def native(context, *, name, arguments, **kwargs):
                calls.append((name, arguments))
                if name in {'gem2pa', 'detach'}: Path(arguments[-1]).write_bytes(b'INERT_PA')
                elif name == 'refine': Path(arguments[5]).write_bytes(b'INERT_PA')
                else:
                    (scratch/'native-field-samples.csv').write_text('point_id,x_mm,y_mm,z_mm,Ex_V_per_m,Ey_V_per_m,Ez_V_per_m\n1,0,0,0,1,2,3\n',encoding='utf8')
                    Path(p['facts_path']).write_text('schema_version=2\nrole=paired_accelerator_field_sample_facts\nfield_sampler=simion\napi=pa:field_vc\nnative_field_unit=V/gu\nexport_field_unit=V/m\nfield_sign=negative_potential_gradient\npoint_count=1\n',encoding='utf8')
            with patch.object(worker, 'inherited_host_token', return_value='inert-token'), \
                    patch.object(worker, '_run_native', side_effect=native):
                report = worker._worker(None, dict(parameters=p, inputs=[file_record(gem), file_record(points)]))
                self.assertEqual((report['status'],report['native_count']), ('success',4))
                self.assertEqual([name for name,_ in calls], ['gem2pa','refine','detach','sample'])
                from msplatform.io.paired_field_samples import read_paired_field_samples
                data = read_paired_field_samples(Path(p['samples_path']), sampler='simion', coordinate_frame='paired-test-frame')
                self.assertEqual(data['Ez_V_per_m'].tolist(), [3.0])
                self.assertFalse((scratch/'native-field-samples.csv').exists())
                Path(p['samples_path']).unlink()
                self.assertEqual(calls[1][1][-4:], ['zero_neumann','0,0,0','0,0,0','1,0'])
                p.update(disposition='hit', cached_pa=file_record(scratch/'paired_static_on.pa'))
                calls.clear()
                report = worker._worker(None, dict(parameters=p, inputs=[]))
                self.assertEqual((report['status'],report['native_count']), ('success',1))
                self.assertEqual([name for name,_ in calls], ['sample'])
            failure = RuntimeError('actual native failure')
            with patch.object(worker, 'inherited_host_token', return_value='inert-token'), \
                    patch.object(worker, '_run_native', side_effect=failure), self.assertRaises(RuntimeError) as raised:
                worker._worker(None, dict(parameters=p, inputs=[]))
            self.assertIs(raised.exception, failure)
            failed = json.loads(Path(p['receipt_path']).read_text())
            self.assertEqual(failed['status'], 'failed')
            self.assertEqual(failed['exception']['message'], 'actual native failure')

    def test_miss_hit_and_missing_pa_refusal_with_complete_sample(self):
        with tempfile.TemporaryDirectory(prefix='paired-store-') as directory:
            root=Path(directory);points=root/'points.csv'
            points.write_text('point_id,x_mm,y_mm,z_mm\n1,0,0,0\n2,1,0,0\n',encoding='utf8')
            gem=root/'paired.gem';gem.write_text('INERT_GEM',encoding='utf8')
            grid=dict(dimensions=dict(nx=2,ny=2,nz=2),cell_mm_xyz=dict(x=1.,y=1.,z=1.),
                      instance_origin_mm=dict(x=0.,y=0.,z=0.))
            plan=dict(role='oatof_paired_accelerator_static_field_plan',coordinate_frame='paired-test-frame',accelerator_geometry=dict(role='inert'),
                numerical_domain=dict(boundary_policy='native_zero_neumann'),
                native_geometry_compilation=dict(grid=grid,gem_record=file_record(gem,'required_evidence')),
                static_on_electrode_voltages_v={'1':1.,'2':0.},sample_points=dict(path=str(points),count=2))
            plan_path=root/'plan.json';plan_path.write_text(json.dumps(plan),encoding='utf8')
            resources=dict(builder=native_resource_path('build_dirichlet_patch_operating_pa.lua'),
                exporter=native_resource_path('export_detached_standalone_pa.lua'),
                sampler=native_resource_path('export_paired_accelerator_field.lua'))
            script=root/'inert.py';script.write_text(INERT,encoding='utf8'); budget=root/'budget.json';budget.write_text('{}',encoding='utf8')
            context=ExecutionContext(workspace=root/'study',python_executable=Path(sys.executable),
                powershell_executable=Path(shutil.which('pwsh')),tools={'simion':Path(sys.executable)},
                host_state_path=root/'host.sqlite3',policy_path=resource_path('host_resource_policy.json'))
            store=ArtifactStore(root/'store');reports=[]
            def action(session):
                reports.append(run_paired_static_simion(session,operation_id='paired',
                    plan_record=file_record(plan_path,'required_evidence'),gem_record=file_record(gem,'required_evidence'),
                    points_record=file_record(points,'required_evidence'),resources=resources,limits={}))
                return dict(status='success',summary={},output_paths=[Path(reports[-1]['sample_record']['path'])],
                    required_output_paths=[Path(reports[-1]['sample_record']['path'])],retention_preserve_paths=[],manifest_extra_fields={})
            actual=RunSession.run_process
            def transport(session,operation_id,**kwargs):
                kwargs['arguments']=['-I','-B',str(script),kwargs['arguments'][-1]]
                return actual(session,operation_id,**kwargs)
            env=dict(MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN='',MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID='',
                     MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE='')
            with patch.dict(os.environ,env),patch.object(RunSession,'run_process',new=transport):
                for i,(disposition,count) in enumerate((('miss',4),('hit',1),('refused',0))):
                    def run():
                        return owner.run_managed_stage(context,descriptor=dict(project='instrument_assembly',mode='paired',software=[]),
                            run_id=f'20261127_14000{i}__test__python__paired-store',payload={},committed_new_bytes=16*1024*1024,
                            commitment_inputs=[file_record(budget,'required_evidence')],
                            retention=dict(policy_version=1,**{'class':'solver_review'},reason='inert paired sample'),
                            expected_operation_ids=['paired'],operation_dependencies={},action=action,
                            action_record=file_record(Path(__file__),'required_evidence'),artifact_store=store,
                            completion_api=lambda:SimpleNamespace(recoverable_batch_logs=lambda _root:set()))
                    if disposition == 'refused':
                        with self.assertRaisesRegex(ValueError, "READY asset inventory"):
                            run()
                        self.assertEqual(len(reports), 2)
                        continue
                    result = run()
                    self.assertEqual(result['status'],'success')
                    self.assertEqual((reports[-1]['cache_disposition'],reports[-1]['native_count']),(disposition,count))
                    self.assertTrue(Path(reports[-1]['sample_record']['path']).is_file())
                    with store.claim_verified(reports[-1]['asset_id']) as asset:
                        self.assertTrue((asset/'verification_points.parquet').is_file())
                        self.assertTrue((asset/'verification_samples.parquet').is_file())
                        self.assertFalse(list(asset.glob('*.csv')))
                        if i==1:
                            (asset/'paired_static_on.pa').unlink()
            with store._db() as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM reservations').fetchone()[0],0)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM native_bindings WHERE state='active'").fetchone()[0],0)
