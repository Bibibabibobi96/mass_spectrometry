"""Saved-world scalar contract checks without native solver execution."""
import struct
import sys
import unittest
from pathlib import Path

from msplatform.adapters.comsol.scalar_wire import WORLD_SCALAR_WIRE_PREFIX_BYTES
from msplatform.adapters.comsol import assembly_field_export as subject
from msplatform.results import comsol_field_source
from msplatform.contracts.native_process_receipt import validate_writer_completion

HERE = Path(__file__).resolve().parent

class WorldScalarTests(unittest.TestCase):
    def setUp(self):
        self.projection={'assembly_frame_id':'world','outer_box_mm':{'min':[-2,-2,-2],'max':[2,2,2]}}
        self.solution={'study_tag':'std1','solution_tag':'sol1','dataset_tag':'dset1','dataset_solution':'sol1','solution_empty':False,'solution_count':1,'stored_main_solutions':1,'solution_dofs':5830174.0}
        self.grid={'frame_id':'world','origin_mm':[-1,-1,-1],'pitch_mm':[1,1,1],'dimensions':[3,3,3],'block_points':5,'study_tag':'std1','solution_tag':'sol1','dataset_tag':'dset1'}
    def test_explicit_world_grid_and_rejections(self):
        value=subject.validate_grid(self.grid,self.projection,self.solution)
        self.assertEqual(value['point_count'],27);self.assertEqual(value['maximum_mm'],[1,1,1])
        for key,replacement in [('frame_id','other'),('dataset_tag','wrong'),('pitch_mm',[1,0,1]),('dimensions',[2,3,3]),('origin_mm',[-3,-1,-1]),('block_points',0)]:
            bad=dict(self.grid);bad[key]=replacement
            with self.subTest(key=key),self.assertRaises(ValueError):subject.validate_grid(bad,self.projection,self.solution)
    def test_actual_report_refuses_compute_and_invalid_identity(self):
        grid=subject.validate_grid(self.grid,self.projection,self.solution);grid['coordinate_sanity_mm']=1e-6;model=HERE/'source.mph'
        row=dict(grid,status='success',scope='assembly_world_scalar_samples',field_qualification=False,compute_calls=0,filled_conductor_count=0,coordinate_mapping='world_identity',coordinate_witness={'status':'verified','index':1,'requested_mm':[-1,-1,-1],'actual_mm':[-1,-1,-1],'geometry_length_unit':'mm'},model_path=str(model),vacuum_domains=1,fem_valid=20,invalid_count=7,solution_readback=self.solution)
        subject._check_report(row,grid=grid,baseline={'vacuum_domains':[1]},solution_identity=self.solution,model=model)
        for key,value in [('compute_calls',1),('coordinate_mapping','mirror'),('invalid_count',6),('filled_conductor_count',1)]:
            with self.subTest(key=key),self.assertRaises(ValueError):subject._check_report(dict(row,**{key:value}),grid=grid,baseline={'vacuum_domains':[1]},solution_identity=self.solution,model=model)
        witness=row['coordinate_witness']
        for changed in (dict(witness,index=0),dict(witness,actual_mm=[0,-1,-1]),dict(witness,geometry_length_unit=''),dict(witness,status='unexpected')):
            with self.assertRaisesRegex(ValueError,'coordinate'):
                subject._check_report(dict(row,coordinate_witness=changed),grid=grid,baseline={'vacuum_domains':[1]},solution_identity=self.solution,model=model)
        zero_grid=dict(grid,coordinate_sanity_mm=0)
        subject._check_report(row,grid=zero_grid,baseline={'vacuum_domains':[1]},solution_identity=self.solution,model=model)
        mismatch=dict(witness,actual_mm=[-1+1e-12,-1,-1])
        with self.assertRaisesRegex(ValueError,'coordinate'):
            subject._check_report(dict(row,coordinate_witness=mismatch),grid=zero_grid,baseline={'vacuum_domains':[1]},solution_identity=self.solution,model=model)
        insufficient={'status':'insufficient','index':0,'requested_mm':[],'actual_mm':[],'geometry_length_unit':'mm'}
        subject._check_report(dict(row,coordinate_witness=insufficient),grid=grid,baseline={'vacuum_domains':[1]},solution_identity=self.solution,model=model)
        wrong=dict(self.solution,solution_dofs=5830175.0)
        with self.assertRaisesRegex(ValueError,'solution readback'):subject._check_report(dict(row,solution_readback=wrong),grid=grid,baseline={'vacuum_domains':[1]},solution_identity=self.solution,model=model)

    def test_public_saved_report_reader_preserves_native_admission(self):
        import json
        import tempfile
        grid=subject.validate_grid(self.grid,self.projection,self.solution);grid['coordinate_sanity_mm']=1e-6;model=HERE/'source.mph'
        row=dict(grid,status='success',scope='assembly_world_scalar_samples',field_qualification=False,compute_calls=0,filled_conductor_count=0,coordinate_mapping='world_identity',coordinate_witness={'status':'verified','index':1,'requested_mm':[-1,-1,-1],'actual_mm':[-1,-1,-1],'geometry_length_unit':'mm'},model_path=str(model),vacuum_domains=1,fem_valid=20,invalid_count=7,solution_readback=self.solution)
        with tempfile.TemporaryDirectory() as directory:
            report, baseline = Path(directory)/'report.json', Path(directory)/'baseline.json'
            baseline.write_text(json.dumps({'vacuum_domains':[1]}),encoding='utf-8')
            report.write_text(json.dumps(row),encoding='utf-8')
            self.assertEqual(subject.read_verified_world_scalar_report(report,grid=grid,baseline_path=baseline,solution_identity=self.solution,model=model),row)
            report.write_text(json.dumps(dict(row,compute_calls=1)),encoding='utf-8')
            with self.assertRaises(ValueError):
                subject.read_verified_world_scalar_report(report,grid=grid,baseline_path=baseline,solution_identity=self.solution,model=model)

    def test_large_scientific_notation_counts_are_integral_and_accounted(self):
        import json
        grid=subject.validate_grid(self.grid,self.projection,self.solution);grid.update(point_count=5312307,coordinate_sanity_mm=1e-6)
        row=dict(grid,status='success',scope='assembly_world_scalar_samples',field_qualification=False,compute_calls=0,filled_conductor_count=0,coordinate_mapping='world_identity',coordinate_witness={'status':'verified','index':1,'requested_mm':[-1,-1,-1],'actual_mm':[-1,-1,-1],'geometry_length_unit':'mm'},model_path=str(HERE/'source.mph'),vacuum_domains=1,solution_readback=self.solution)
        counts=json.loads('{"fem_valid":3.769772E+6,"invalid_count":1.542535E+6}')
        row.update(counts);subject._check_report(row,grid=grid,baseline={'vacuum_domains':[1]},solution_identity=self.solution,model=HERE/'source.mph')
        self.assertEqual((row['fem_valid'],row['invalid_count']),(3769772,1542535))
        self.assertIs(type(row['fem_valid']),int);self.assertIs(type(row['invalid_count']),int)
        for bad in (True, -1, 1.5, float('nan'), float('inf'), 1542534.0):
            with self.subTest(bad=bad),self.assertRaisesRegex(ValueError,'mask accounting'):
                subject._check_report(dict(row,invalid_count=bad),grid=grid,baseline={'vacuum_domains':[1]},solution_identity=self.solution,model=HERE/'source.mph')

    def test_inert_action_borrows_model_and_rejects_compute_report(self):
        from contextlib import nullcontext
        import json
        import tempfile
        from types import SimpleNamespace
        from unittest.mock import patch
        from msplatform.io.manifest_records import file_record
        grid=subject.validate_grid(self.grid,self.projection,self.solution);grid['coordinate_sanity_mm']=1e-6
        for unexpected_compute in (False,True):
            with self.subTest(unexpected_compute=unexpected_compute), tempfile.TemporaryDirectory() as temporary:
                root=Path(temporary)
                for name in ('inputs','results','logs','original'):(root/name).mkdir()
                original={}
                for name in ('projection','request','geometry_validation','reopen_geometry','reopen_solution','model'):
                    path=root/'original'/(name+('.mph' if name=='model' else '.json'))
                    path.write_text('fixture',encoding='utf8');original[name]=path
                source=SimpleNamespace(product_id='background',data_path=lambda name:original[name],data_locations=original,
                    data_records={name:file_record(path,'solver_native_binary' if name=='model' else 'required_evidence') for name,path in original.items()})
                writer=root/'simion_pa_save.m';writer.write_text('synthetic',encoding='utf8');writer_record=file_record(writer,'required_evidence')
                context=SimpleNamespace(workspace=root,python_executable=root/'python',powershell_executable=root/'pwsh',host_state_path=root/'state',policy_path=root/'policy',tools={'comsol_launcher':root/'comsol','matlab_root':root})
                historical_writer={key:value for key,value in writer_record.items() if key != 'retention_role'}
                inputs={};calls=[]
                def add_input(name, record):
                    if name in ('field_solution_manifest', 'borrowed_model_origin_manifest'):
                        self.assertEqual(record['retention_role'], 'required_evidence')
                    inputs[name]=record
                session=SimpleNamespace(expected_operation_ids=('export_world_scalar',),input_dir=root/'inputs',result_dir=root/'results',log_dir=root/'logs',run_dir=root,context=context,run_id='inert',declare_file=lambda path,role:path,add_input=add_input,
                    native_work_directory=lambda:root/'inputs', discard_native_work=lambda:None, writers_stopped=True)
                def simulate(operation,**kwargs):
                    calls.append((operation,kwargs))
                    for name in ('field_v.pa','field_valid.pa'):
                        data = [1.]*20 + [0.]*7 if name == 'field_valid.pa' else [-1.]*20 + [0.]*7
                        header = bytes(WORLD_SCALAR_WIRE_PREFIX_BYTES)
                        (root/'inputs/world'/name).write_bytes(header + struct.pack('<27d', *data))
                    (root/'logs/export_world_scalar.bootstrap.log').write_text('STATUS=PASS',encoding='utf8')
                    row=dict(grid,status='success',scope='assembly_world_scalar_samples',field_qualification=False,compute_calls=int(unexpected_compute),filled_conductor_count=0,coordinate_mapping='world_identity',coordinate_witness={'status':'verified','index':1,'requested_mm':[-1,-1,-1],'actual_mm':[-1,-1,-1],'geometry_length_unit':'mm'},model_path=str(original['model']),vacuum_domains=[1],fem_valid=20,invalid_count=7,solution_readback=self.solution)
                    (root/'results/export_world_scalar_world.json').write_text(json.dumps(row),encoding='utf8')
                    (root/'results/export_world_scalar_batch.json').write_text(json.dumps(
                        dict(status='success',scope='assembly_world_scalar_grid_batch',grid_count=1,compute_calls=0)),encoding='utf8')
                session.run_process=simulate
                with patch.object(subject,'freeze_native_sources',return_value=(root/'native/launcher.ps1',[])),patch('msplatform.adapters.comsol.native_execution.declare_launcher_diagnostics'),patch.object(subject,'require_launcher_completion'),patch('msplatform.adapters.comsol.native_execution.observe_private_comsol_writer',return_value=nullcontext()):
                    if unexpected_compute:
                        with self.assertRaisesRegex(ValueError,'report differs'):
                            subject.execute_export(session,source=source,manifest_record=historical_writer,grid=grid,baseline={'vacuum_domains':[1]},solution_identity=self.solution,limits={},grids={'world':grid},scalar_grid_format=subject.CARTESIAN_SCALAR_GRID_FORMAT)
                    else:
                        result=subject.execute_export(session,source=source,manifest_record=historical_writer,grid=grid,baseline={'vacuum_domains':[1]},solution_identity=self.solution,limits={},grids={'world':grid},scalar_grid_format=subject.CARTESIAN_SCALAR_GRID_FORMAT,origin_manifest=historical_writer)
                        for name in ('field_solution_manifest', 'borrowed_model_origin_manifest'):
                            self.assertEqual(inputs[name], writer_record)
                        self.assertEqual(inputs['field_solution_model'], source.data_records['model'])
                        self.assertNotIn('retention_role', historical_writer)
                        product=result['manifest_extra_fields']['products']['samples_world']
                        self.assertEqual(product['kind'],'scalar_field_samples')
                        self.assertEqual(product['metadata']['field_solution_product_id'], 'background')
                        self.assertEqual(Path(product['data']['scalar_grid']['path']).suffix,'.h5')
                        self.assertEqual(product['metadata']['scientific_qualification'],'not_granted')
                        self.assertIn(str(original['model']),[record['path'] for record in calls[0][1]['immutable_input_records']])
                        self.assertEqual(inputs['borrowed_model_origin_manifest'],writer_record)
                        self.assertEqual(inputs['borrowed_model_origin_frozen']['sha256'],writer_record['sha256'])
                        self.assertIn(historical_writer,calls[0][1]['immutable_input_records'])
                        self.assertFalse((root/'inputs/solution/model').exists())
                        self.assertEqual(product['data']['request'],inputs['solution_request'])

class SourceProtectionTests(unittest.TestCase):
    def test_captured_co_resident_recovery_requires_exact_origin_and_model(self):
        import copy
        import json
        import tempfile
        from types import SimpleNamespace
        from unittest.mock import patch
        from msplatform.io.manifest_records import file_record
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); origin_dir=root/'origin'; origin_dir.mkdir(); (origin_dir/'results').mkdir()
            model=origin_dir/'basis.mph';model.write_bytes(b'captured')
            report=origin_dir/'results/solve_pulse_basis.json';report.write_text('{}',encoding='utf8')
            model_record=file_record(model,'solver_native_binary'); report_record=file_record(report,'required_evidence')
            completion=origin_dir/'results/execution_completion.json'
            def write(path,value):
                path.write_text(json.dumps(value),encoding='utf8');return file_record(path,'required_evidence')
            token='writer-token'
            writer={'operations':[{'operation_id':'solve_pulse_basis','resource_release_id':'release',
                    'observation':{'exit_confirmed':True,'returncode':0,'process_id':123,'process_started_at_utc_ticks':456}}],
                    'resource_releases':[{'release_id':'release','completion_receipt':{'host_release':{
                    'inherited':False,'token':token,'result':{'status':'released','token':token},'error':None}}}]}
            completion_record=write(completion,{'status':'failed','run_id':'failed-run','writer_completion':writer,
                'file_roles':{str(model):'solver_native_binary',str(report):'required_evidence'}})
            origin=write(origin_dir/'run_manifest.json',{'role':'simulation_run_manifest','status':'failed',
                'run_id':'failed-run','outputs':[completion_record]})
            (root/'inputs').mkdir(); request_path=root/'inputs/execution_request.json';request=write(request_path,{'schema_version':1,'role':'run_artifact_workflow_request','prepared':{},'package':{'run_id':'recovery-run'},'payload':{'action':'recover_assembly_pulse_basis',
                'identity_basis':'identity_captured_after_failed_python_validation','identity_captured_at_utc':'2026-11-27T00:00:00Z',
                'failed_run_id':'failed-run'},'capacity':{'source_references':[{'manifest_record':origin}]}})
            cold=write(root/'reopen.json',{'operation':'reopen'})
            products={}
            for name in ('background','on'):
                metadata={'backend':'comsol','scope':'co_resident_stationary_workpoint','field_status':'solved',
                    'native_reopen_verified':True,'co_resident_workpoint':name,
                    'identity_basis':'identity_captured_after_failed_python_validation'}
                products[name]={'schema_version':1,'kind':'field_solution','status':'complete','metadata':metadata,
                    'data':{'model':model_record,'solve_pulse_basis':report_record,'reopen_pulse_basis':cold}}
            base={'role':'simulation_run_manifest','status':'success','run_id':'recovery-run','mode':'pulse_basis_recovery',
                'inputs':{'captured_model':model_record,'captured_compute_report':report_record,
                          'execution_request':request,'failed_manifest':origin},'outputs':[cold],'products':products}
            current=root/'recovery.json'
            def source(doc):
                record=write(current,doc)
                return SimpleNamespace(reference={'manifest':record,'product_id':'background'},manifest_location=current,
                    metadata=doc['products']['background']['metadata'],data_records={'model':model_record})
            with patch.object(comsol_field_source,'require_completed_terminal_publication'):
                with self.assertRaisesRegex(ValueError, 'writer completion validator'):
                    comsol_field_source.resolve_model_source_manifests(source(base))
                self.assertEqual(comsol_field_source.resolve_model_source_manifests(source(base), writer_validator=validate_writer_completion)[1],origin)
                for kind in ('model','origin','ambiguous','scope','product'):
                    changed=copy.deepcopy(base)
                    if kind=='model': changed['inputs']['captured_model']['sha256']='0'*64
                    elif kind=='origin': changed['inputs']['failed_manifest']=request
                    elif kind=='ambiguous': changed['inputs']['borrowed_solution']=model_record
                    elif kind=='scope': changed['products']['on']['metadata']['scope']='single_stationary_workpoint'
                    else: changed['products']['on']['data']['model']['bytes']+=1
                    with self.subTest(kind=kind),self.assertRaises((ValueError,AssertionError)):
                        comsol_field_source.resolve_model_source_manifests(source(changed), writer_validator=validate_writer_completion)

    def test_actual_co_resident_basis_readonly_resolution(self):
        import json
        from types import SimpleNamespace
        from msplatform.io.manifest_records import file_record
        import os
        manifest = os.environ.get('MASS_SPECTROMETRY_RECOVERED_BASIS_MANIFEST')
        required = os.environ.get('MASS_SPECTROMETRY_REQUIRE_RECOVERED_BASIS') == '1'
        if not manifest:
            if required:
                self.fail('required recovered basis manifest is not configured')
            self.skipTest('NOT_EXECUTED: recovered basis manifest is not configured')
        path = Path(manifest)
        self.assertTrue(path.is_file(), 'configured recovered basis manifest is missing')
        document=json.loads(path.read_text(encoding='utf8'))
        for name in ('background','on'):
            product=document['products'][name]
            source=SimpleNamespace(reference={'manifest':file_record(path,'required_evidence'),'product_id':name},
                manifest_location=path,metadata=product['metadata'],data_records=product['data'])
            current,origin=comsol_field_source.resolve_model_source_manifests(source, writer_validator=validate_writer_completion)
            self.assertEqual(current['sha256'], 'E2F7AC36D7854589C72C0C5DD375D8F90323154688709F447463194066030CB2')
            self.assertEqual(origin, document['inputs']['failed_manifest'])

    def test_owned_and_borrowed_model_source_references_and_failures(self):
        import json
        import tempfile
        from types import SimpleNamespace
        from unittest.mock import patch
        from contextlib import nullcontext
        from msplatform.io.manifest_records import file_record
        from msplatform.storage import ArtifactStore
        class OwnerReached(Exception):
            pass
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            model=root/'model.mph';model.write_bytes(b'synthetic')
            model_record=file_record(model,'solver_native_binary')
            origin_path=root/'origin.json'
            current_path=root/'current.json'
            projection_path=root/'projection.json'
            baseline_path=root/'baseline.json'
            validation_path=root/'validation.json'
            projection={'assembly_frame_id':'world','outer_box_mm':{'min':[-2,-2,-2],'max':[2,2,2]}}
            projection_path.write_text(json.dumps(projection));baseline_path.write_text('{}');validation_path.write_text(json.dumps({'position_mm':1e-6}))
            solution={'study_tag':'std1','solution_tag':'sol1','dataset_tag':'dset1','dataset_solution':'sol1',
                      'solution_empty':False,'solution_count':1,'stored_main_solutions':1,'solution_dofs':5830174.0}
            grid={'frame_id':'world','origin_mm':[-1,-1,-1],'pitch_mm':[1,1,1],'dimensions':[3,3,3],
                  'block_points':5,'study_tag':'std1','solution_tag':'sol1','dataset_tag':'dset1'}
            def write(path,value):
                path.write_text(json.dumps(value),encoding='utf8');return file_record(path,'required_evidence')
            origin=write(origin_path,{'role':'simulation_run_manifest','status':'failed','outputs':[model_record]})
            def source_for(value):
                current=write(current_path,value)
                return SimpleNamespace(product_schema_version=1,reference={'manifest':current},manifest_location=current_path,
                    data_records={'model':model_record},metadata={'backend':'comsol','scope':'single_stationary_workpoint',
                    'field_status':'solved','native_reopen_verified':True,'solution':solution},
                    data_path=lambda name: {'projection':projection_path,'reopen_geometry':baseline_path,'geometry_validation':validation_path}[name])
            (root / 'bin').mkdir()
            (root / 'bin' / 'matlab.exe').write_bytes(b'inert MATLAB fixture')
            context=SimpleNamespace(workspace=root,tools={'comsol_launcher':Path(sys.executable),'matlab_root':root})
            store=ArtifactStore(root/'store')
            captured=[]
            def owner(*args,**kwargs):
                captured.append(kwargs);raise OwnerReached()
            def invoke(source):
                with (patch.object(subject,'open_artifact',return_value=source),
                      patch('msplatform.execution.native_source_guard.guard_native_source',return_value=nullcontext(source)),
                      patch.object(subject,'read_stage_policy',return_value=({'limits':{'transient_run_directory_bytes':1 << 20},'artifact_retention':{}},{})),
                      patch.object(subject,'run_managed_stage',side_effect=owner)):
                    with self.assertRaises(OwnerReached):
                        subject.export_world_scalar({},grid=grid,context=context,artifact_store=store)
            owned=source_for({'inputs':{},'outputs':[model_record]})
            invoke(owned)
            self.assertEqual(len(captured[-1]['source_references']),1)
            validation_path.write_text(json.dumps({'position_mm':0}))
            invoke(owned)
            self.assertEqual(captured[-1]['action'].keywords['grid']['coordinate_sanity_mm'],0)
            validation_path.write_text(json.dumps({'position_mm':1e-6}))
            borrowed_doc={'inputs':{'borrowed_solution':model_record,'failed_manifest':origin},'outputs':[]}
            borrowed=source_for(borrowed_doc)
            invoke(borrowed)
            self.assertEqual(captured[-1]['source_references'],[{'manifest_record':borrowed.reference['manifest']},{'manifest_record':origin}])
            self.assertEqual(captured[-1]['action'].keywords['origin_manifest'],origin)
            for changed in ({'inputs':{'borrowed_solution':model_record},'outputs':[]},
                            {'inputs':{'borrowed_solution':dict(model_record,sha256='0'*64),'failed_manifest':origin},'outputs':[]}):
                with self.subTest(changed=changed),self.assertRaises((ValueError,TypeError)):
                    comsol_field_source.resolve_model_source_manifests(source_for(changed), writer_validator=validate_writer_completion)
            bad_origin=write(origin_path,{'role':'simulation_run_manifest','status':'failed','outputs':[]})
            with self.assertRaisesRegex(ValueError,'exact failed producer output'):
                comsol_field_source.resolve_model_source_manifests(source_for({'inputs':{'borrowed_solution':model_record,'failed_manifest':bad_origin},'outputs':[]}), writer_validator=validate_writer_completion)
            tampered=source_for(borrowed_doc)
            origin_path.write_text('tampered')
            with self.assertRaises(AssertionError):comsol_field_source.resolve_model_source_manifests(tampered, writer_validator=validate_writer_completion)

if __name__ == '__main__': unittest.main()
