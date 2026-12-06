"""Cheap source/effect separation and exact current-runtime preparation witnesses."""
from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from msplatform.adapters.simion.oa_field_diagnostics import matrix_flight_arguments
from msplatform.applications.oa_field_diagnostics import _prepare_runtime, _resource_records, _verify_runtime
from msplatform.components.single_reflection_oa_tof.field_diagnostics import OaDiagnosticSourceAnchor, OaSweepSource
from msplatform.compute.oa_field_diagnostics import OaFieldSweepRequest, OaIdealFieldMatrixRequest
from msplatform.contracts.field_intervention import IDEAL_MATRIX_CASES, IDEAL_MATRIX_DISTRIBUTIONS
from msplatform.io.manifest_records import file_record
from msplatform.results.oa_field_history import _current_case_logs


class OaFieldDiagnosticsTests(unittest.TestCase):
    def test_explicit_controls_preserve_original_source_and_matrix(self):
        reference = dict(manifest={}, product_id='evaluation')
        sweep = OaFieldSweepRequest(reference, ({'id':'actual', 'selector':'real'},))
        matrix = OaIdealFieldMatrixRequest(reference)
        self.assertEqual(sweep.source, OaSweepSource())
        self.assertEqual(matrix.source, OaDiagnosticSourceAnchor())
        self.assertEqual((sweep.source.mass_amu, sweep.source.charge, sweep.source.energy_mean_ev), (524.,1,5.))
        self.assertEqual(sweep.source.center_xyz_mm, (-48.8,0.,-18.42918680341103))
        self.assertEqual(sweep.source.half_width_xyz_mm, (.5,.5,.5))
        self.assertEqual(sweep.source.energy_std_ev, .4)
        self.assertEqual(len(IDEAL_MATRIX_CASES),24)
        self.assertEqual(tuple(row[0] for row in IDEAL_MATRIX_DISTRIBUTIONS),('all','z_only','xy_only','energy_only'))
        for key,value in [('particle_count',True),('trajectory_quality',0),('seed',False),('detector_radius_mm',float('nan'))]:
            with self.subTest(key=key),self.assertRaises(ValueError):replace(sweep,**{key:value})
        for source in [dict(center_xyz_mm=(float('inf'),0.,0.)),dict(charge=-1),dict(mass_amu=True),dict(half_width_xyz_mm=(-1.,0.,0.))]:
            with self.subTest(source=source),self.assertRaises(ValueError):OaSweepSource(**source)
        with self.assertRaises(ValueError):OaFieldSweepRequest(reference,({'id':'x','selector':'ideal:stage1.ex'},))
        with self.assertRaises(ValueError):OaIdealFieldMatrixRequest(dict(formal='asset_manifest.json'))

    def test_matrix_controls_retain_exact_original_argv_and_order(self):
        for _, _, flags in IDEAL_MATRIX_CASES:
            actual = matrix_flight_arguments(flags=flags,particle_count=100,particle_table=Path('source.ion'),
                iob=Path('runtime.iob'),trajectory_quality=8)
            self.assertEqual(actual, ['--default-num-particles','100','--nogui','fly',
                '--trajectory-quality','8','--retain-trajectories','0','--particles','source.ion',
                '--adjustable','trajectory_quality=8','--adjustable',f'ideal_accel_enable={flags[0]}',
                '--adjustable',f'ideal_refl_stage1_enable={flags[1]}','--adjustable',f'ideal_refl_stage2_enable={flags[2]}',
                '--adjustable','trajectory_log_enable=1','runtime.iob'])

    def test_rebind_copies_every_real_pa_and_uses_authenticated_source_program(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            parent,run = root/'parent',root/'run'
            parent.mkdir();run.mkdir()
            def record(name,body=b'INERT evidence'):
                path=parent/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(body)
                return file_record(path,'required_evidence')
            families={name:record(name) for name in ('flight_tube_ground.pa0','detector_ground.pa0','reflectron.pa0','reflectron.pa1','accelerator.pa0','accelerator.pa1','accelerator.pa-surf')}
            text={name:record(name) for name in ('oatof_resolved.lua','oatof_ideal_grounded.lua','oatof_ideal_grounded.fly2','oatof_ideal_grounded.con')}
            template=record('template/oa_layout.iob',b'INERT verified GUI seed')
            source=SimpleNamespace(runtime_files=families,text_files=text,template_files={'oa_layout.iob':template})
            observed=[]
            tamper_program=False
            def declare(path,role):path.parent.mkdir(parents=True,exist_ok=True);return path
            def invoke(*args,**kwargs):
                observed.append((args,kwargs))
                native=kwargs['arguments']
                for source_path,suffix in ((native[6],'.lua'),(native[7],'.fly2')):
                    shutil.copyfile(source_path,Path(native[4]).with_suffix(suffix))
                if tamper_program:Path(native[4]).with_suffix('.lua').write_bytes(b'tampered')
            session=SimpleNamespace(run_dir=run,input_dir=run/'inputs',declare_file=declare,
                add_input=lambda *args:None,run_process=invoke)
            def copy(copies,**kwargs):
                self.assertEqual(kwargs['operation_id'],'materialize_runtime')
                for item in copies:
                    path=Path(item['destination']);path.parent.mkdir(parents=True,exist_ok=True)
                    shutil.copyfile(item['source_record']['path'],path)
                return []
            before={path:path.read_bytes() for path in parent.rglob('*') if path.is_file()}
            with mock.patch('msplatform.applications.oa_field_diagnostics.materialize_payloads',side_effect=copy):
                runtime,_=_prepare_runtime(session,source=source,executable=Path('simion.exe'),resources=_resource_records(),limits={})
            self.assertEqual({name:(runtime/name).read_bytes() for name in families},{name:Path(row['path']).read_bytes() for name,row in families.items()})
            self.assertEqual((runtime/'oatof_ideal_grounded.iob').read_bytes(),b'INERT verified GUI seed')
            args,kwargs=observed[0]
            self.assertEqual(args,('rebind_runtime',))
            native=kwargs['arguments']
            self.assertEqual(native[:2],['--nogui','lua'])
            self.assertEqual(native[4:6],[str(runtime/'oatof_ideal_grounded.iob')]*2)
            self.assertIn('runtime_source',native[6])
            self.assertEqual(native[-2:],[str(runtime/'reflectron.pa0'),str(runtime/'accelerator.pa0')])
            self.assertNotIn(str(runtime/'oatof_ideal_grounded.iob'),[row['path'] for row in kwargs['immutable_input_records']])
            self.assertEqual(before,{path:path.read_bytes() for path in before})
            tamper_program=True
            session.run_dir=root/'rejected-run'
            session.input_dir=session.run_dir/'inputs'
            with mock.patch('msplatform.applications.oa_field_diagnostics.materialize_payloads',side_effect=copy),self.assertRaisesRegex(AssertionError,'byte count changed'):
                _prepare_runtime(session,source=source,executable=Path('simion.exe'),resources=_resource_records(),limits={})

    def test_runtime_geometry_checker_preserves_evidence_and_rejects_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            runtime = Path(temporary)
            iob = runtime / 'oatof_ideal_grounded.iob'
            resolved = runtime / 'oatof_resolved.lua'
            checker = runtime / 'verify_oa_diagnostic_runtime.ps1'
            report = runtime / 'actual_runtime_geometry.txt'
            resources = {checker.name: checker}
            for path in (iob, resolved, checker):
                path.write_bytes(b'INERT evidence')
            seen = []
            def invoke(operation, **kwargs):
                seen.append((operation, kwargs))
            session = SimpleNamespace(log_dir=runtime, declare_file=lambda path, role: path,
                context=SimpleNamespace(powershell_executable=Path('pwsh')), run_process=invoke)
            for status in ('STATUS=FAIL', 'STATUS=PASS'):
                report.write_text(status, encoding='utf8')
                if status == 'STATUS=FAIL':
                    with self.assertRaisesRegex(ValueError, 'runtime geometry validation did not pass'):
                        _verify_runtime(session, runtime=runtime, executable=Path('simion.exe'),
                            resources=resources, limits={})
                else:
                    _verify_runtime(session, runtime=runtime, executable=Path('simion.exe'),
                        resources=resources, limits={})
            for operation, kwargs in seen:
                self.assertEqual(operation, 'geometry_validation')
                self.assertEqual(kwargs['arguments'], ['-NoProfile', '-File', str(checker),
                    '-PreparedRuntime', str(runtime), '-SimionExe', 'simion.exe',
                    '-RuntimeReportPath', str(report)])
                self.assertEqual(kwargs['immutable_input_records'], [
                    file_record(checker, 'required_evidence'),
                    file_record(iob, 'solver_native_binary'),
                    file_record(resolved, 'required_evidence')])

    def test_current_history_map_binds_exact_fly_operations(self):
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/'execution_request.json'
            path.write_text(json.dumps(dict(expected_operation_ids=['materialize_runtime','rebind_runtime','fly_actual'])))
            source=SimpleNamespace(config=dict(case_log_ordinals={'actual':3}),
                input=lambda name:dict(path=str(path)),output=lambda name:name)
            self.assertEqual(_current_case_logs(source,['actual']),{'logs/actual.log':'logs/operation_0003.stdout.log'})
            for value in (True,2,4):
                source.config['case_log_ordinals']['actual']=value
                with self.assertRaises(ValueError):_current_case_logs(source,['actual'])


if __name__ == '__main__':unittest.main()
