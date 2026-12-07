"""Inert tests of OA saved-field axis sampling preparation."""
import csv
import json
from pathlib import Path
import unittest
import tempfile
from contextlib import contextmanager
from importlib.resources import files
from unittest import mock
from msplatform.adapters.simion import oa_axis_sampling as subject
from msplatform.adapters.simion.oa_axis_sampling import sampling_environment, OPERATIONS, DEPENDENCIES

class OaAxisSamplingTests(unittest.TestCase):
    def test_historical_sampling_coordinates_and_invalid_interval(self):
        root=Path(r'C:\Users\Liao\mass_spectrometry\artifacts\projects\single_reflection_oa_tof_mass_analyzer')
        contract=root/'formal/simion/resolved_geometry.json'
        csvpath=root/'runs/20260801_011500__analysis__cross__formal-diagnostics/results/simion_axis_field.csv'
        if not contract.exists() or not csvpath.exists(): self.skipTest('historical witness unavailable')
        data=json.loads(contract.read_text(encoding='utf-8-sig')); env=sampling_environment(data)
        with csvpath.open(newline='',encoding='utf-8-sig') as stream: rows=list(csv.DictReader(stream))
        by_region={region:next(r for r in rows if r['region']==region) for region in ('accelerator_source','accelerator_full','reflectron')}
        for region,key in (('accelerator_source','OATOF_SOURCE_Z_MIN_MM'),('accelerator_full','OATOF_ACCELERATOR_SAMPLE_Z_MIN_MM'),('reflectron','OATOF_REFLECTRON_SAMPLE_Z_MIN_MM')):
            self.assertAlmostEqual(float(by_region[region]['z_mm']),float(env[key]),places=10)
        data['particle_source']['size_z_mm']=-1
        with self.assertRaises(ValueError):sampling_environment(data)
    def test_controlled_operations_bind_only_four_pa0(self):
        import hashlib
        source = Path(str(files('msplatform.components.single_reflection_oa_tof') / 'config' / 'resolved_geometry.json'))
        contract=json.loads(source.read_text(encoding='utf-8-sig'))
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary); resources=root/'resources'; resources.mkdir(); run=root/'run';run.mkdir()
            for name in ('seed','build_geometry_iob.lua','iob_core.lua','export_axis_field_profiles.lua','native_run_path.lua'):(resources/name).write_text(name)
            sources={subject.GEOMETRY_ROLE:source}; assets={}
            for (asset,role),instance in zip(subject.ROLES.items(),contract['derived']['simion_instances'],strict=True):
                file=root/instance['name']; file.write_bytes(role.encode()); sources[asset]=file
                assets[asset]={'path':'simion/'+file.name,'bytes':file.stat().st_size,'sha256':hashlib.sha256(file.read_bytes()).hexdigest()}
            @contextmanager
            def guard(*args,**kwargs): yield {'assets':assets},sources
            private = root / 'native_work'
            private.mkdir()
            test = self
            class Session:
                expected_operation_ids=list(subject.OPERATIONS)
                def __init__(self):
                    self.run_dir=run;self.result_dir=run/'results';self.log_dir=run/'logs';self.result_dir.mkdir();self.log_dir.mkdir();self.calls=[]
                def native_work_directory(self): return private
                def declare_file(self,path,role):
                    test.assertTrue(path.is_relative_to(run))
                    return path
                def run_process(self,name,**kwargs):
                    self.calls.append((name,kwargs)); number=self.expected_operation_ids.index(name)+1
                    marker=('SINGLE_REFLECTION_GEOMETRY_IOB=PASS' if number==1 else 'SINGLE_REFLECTION_GEOMETRY_IOB_REOPEN=PASS')
                    (self.log_dir/f'operation_{number:04d}.stdout.log').write_text(marker)
                    runtime=self.run_dir/'oa_axis_runtime'
                    if number==1:
                        (runtime/'recorded-fields.iob').write_text('iob');(runtime/'recorded-fields.fly2').write_text('empty')
                    test.assertEqual(kwargs.get('run_in_native_work', False), number == 3)
                    if number==3:
                        env=kwargs['environment']
                        wire=Path(env['OATOF_SIMION_FIELD_CSV'])
                        test.assertEqual(wire, private/'simion_axis.native.csv')
                        wire.write_text('region,sample_index,x_mm,y_mm,z_mm,Ez_V_per_m\n')
                        Path(env['OATOF_SIMION_FIELD_REPORT']).write_text('STATUS=PASS\n')
            session=Session()
            with mock.patch.object(subject,'structural_seed_path',return_value=resources/'seed'),mock.patch.object(subject,'native_resource_path',side_effect=lambda n:resources/n),mock.patch.object(subject, 'verify_record', wraps=subject.verify_record) as verify:
                result=subject.execute_historical_axis_sampling(session,manifest_record={'path':'x'},admitted_manifest={'assets':assets},source_paths=sources,native_path_record=subject.file_record(resources/'native_run_path.lua','required_evidence'),simion_executable=resources/'seed',limits={})
            formal_records = [call.args[1] for call in verify.call_args_list if call.args[0] == 'OA formal PA']
            self.assertEqual([record['retention_role'] for record in formal_records], ['solver_native_binary'] * 4)
            self.assertEqual([x[0] for x in session.calls],list(subject.OPERATIONS))
            self.assertTrue(result['no_historical_iob_or_program'])
            self.assertEqual(result['csv'], private/'simion_axis.native.csv')
            self.assertFalse(list(run.rglob('*.csv')))
            self.assertEqual(len(result['instances']),4)
            self.assertEqual({p.name for p in (run/'oa_axis_runtime').glob('*.pa0')},{x['name'] for x in contract['derived']['simion_instances']})

    def test_explicit_cold_reopen_order(self):
        self.assertEqual(DEPENDENCIES[OPERATIONS[1]],[OPERATIONS[0]])
        self.assertEqual(DEPENDENCIES[OPERATIONS[2]],[OPERATIONS[1]])

    def test_vector_sampling_guards_exact_trajectory_and_reuses_cold_workbench(self):
        import hashlib
        source=Path(str(files('msplatform.components.single_reflection_oa_tof')/'config'/'resolved_geometry.json'))
        contract=json.loads(source.read_text(encoding='utf-8-sig'))
        for fail in (False,True):
            with self.subTest(fail=fail), tempfile.TemporaryDirectory() as temporary:
                root=Path(temporary); run=root/'run';run.mkdir(); resources=root/'resources';resources.mkdir()
                for name in ('seed','build_geometry_iob.lua','iob_core.lua',
                             'export_accelerator_vector_field_samples.lua','native_run_path.lua'):
                    (resources/name).write_text(name)
                trajectory=root/'trajectory.csv'
                original=b'particle_id,time_us,x_mm,y_mm,z_mm\n17,0.125,1.123456789,2,3\n'
                trajectory.write_bytes(original)
                sources={subject.GEOMETRY_ROLE:source};assets={}
                for (asset,role),instance in zip(subject.ROLES.items(),contract['derived']['simion_instances'],strict=True):
                    path=root/instance['name'];path.write_bytes(role.encode());sources[asset]=path
                    assets[asset]={'path':'simion/'+path.name,'bytes':path.stat().st_size,
                                   'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
                before={asset:path.read_bytes() for asset,path in sources.items()}
                @contextmanager
                def guard(*args,**kwargs): yield {'assets':assets},sources
                test=self
                class Session:
                    expected_operation_ids=list(subject.VECTOR_OPERATIONS)
                    def __init__(self):
                        self.run_dir=run;self.result_dir=run/'results';self.result_dir.mkdir()
                        self.log_dir=run/'logs';self.log_dir.mkdir();self.calls=[];self.operations=[]
                    def declare_file(self,path,role): return path
                    def run_process(self,name,**kwargs):
                        self.calls.append((name,kwargs)); self.operations.append({'operation_id':name,'inert':True})
                        number=self.expected_operation_ids.index(name)+1
                        # The original is held through build, reopen and sampling.
                        if __import__('os').name=='nt':
                            with test.assertRaises(PermissionError): trajectory.write_bytes(b'changed')
                        runtime=run/'oa_vector_runtime'
                        marker='SINGLE_REFLECTION_GEOMETRY_IOB=PASS' if number==1 else 'SINGLE_REFLECTION_GEOMETRY_IOB_REOPEN=PASS'
                        (self.log_dir/f'operation_{number:04d}.stdout.log').write_text(marker)
                        if number==1:
                            (runtime/'recorded-fields.iob').write_text('iob')
                            (runtime/'recorded-fields.fly2').write_text('empty')
                        if number==3:
                            env=kwargs['environment']
                            test.assertEqual(Path(env['OATOF_ACCELERATOR_SAMPLE_CSV']).read_bytes(),original)
                            test.assertEqual(Path(kwargs['arguments'][-1]).name,'export_accelerator_vector_field_samples.lua')
                            test.assertIn(str(trajectory),
                                          [r['path'] for r in kwargs['immutable_input_records']])
                            if fail: raise RuntimeError('controlled vector worker failure')
                            Path(env['OATOF_SIMION_VECTOR_FIELD_CSV']).write_text('native wire fixture')
                            Path(env['OATOF_SIMION_VECTOR_FIELD_REPORT']).write_text('EXPORTED_ROWS=1\nSTATUS=PASS\n')
                session=Session()
                with mock.patch.object(subject,'structural_seed_path',return_value=resources/'seed'),mock.patch.object(subject,'native_resource_path',side_effect=lambda n:resources/n):
                    arguments=dict(manifest_record={'path':'x'},admitted_manifest={'assets':assets},source_paths=sources,native_path_record=subject.file_record(resources/'native_run_path.lua','required_evidence'),
                                   simion_executable=resources/'seed',limits={},trajectory_csv=trajectory,output=root/'vector.native.csv')
                    if fail:
                        with self.assertRaisesRegex(RuntimeError,'controlled vector worker failure'):
                            subject.execute_historical_vector_sampling(session,**arguments)
                    else:
                        result=subject.execute_historical_vector_sampling(session,**arguments)
                        self.assertEqual(result['trajectory_source']['sha256'],hashlib.sha256(original).hexdigest().upper())
                        self.assertEqual(len(result['source_fields']),4)
                        self.assertEqual([x['operation_id'] for x in result['observations']],list(subject.VECTOR_OPERATIONS))
                        self.assertEqual(result['native_solve_count'],0)
                self.assertEqual(trajectory.read_bytes(),original)
                self.assertEqual(before,{asset:path.read_bytes() for asset,path in sources.items()})
                self.assertEqual([x[0] for x in session.calls],list(subject.VECTOR_OPERATIONS))
                # Guard is lexical: the caller regains normal ownership after either outcome.
                trajectory.write_bytes(original)

if __name__=='__main__':unittest.main()
