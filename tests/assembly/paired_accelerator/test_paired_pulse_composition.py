"""Pure orchestration witnesses; phase subprocesses are explicitly replaced, never vendor work."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from msplatform.applications import paired_accelerator_pulse as application
from msplatform.compute.paired_accelerator_pulse import PairedAcceleratorPulseRequest
from msplatform.io.manifest_records import file_record
from tests.assembly.paired_accelerator.test_paired_accelerator_pulse_runtime import fixture


class PairedPulseCompositionTests(unittest.TestCase):
    def test_explicit_mode_and_complete_identity_are_required(self):
        with self.assertRaises(ValueError):
            PairedAcceleratorPulseRequest({},'execute')
        with self.assertRaises(ValueError):
            PairedAcceleratorPulseRequest({},'legacy')
        with self.assertRaises(ValueError):
            PairedAcceleratorPulseRequest({},'prepare',{})

    def scenario(self, root, completed, fail_phase=None, *, interrupted=False):
        run=root/'run';run.mkdir();inputs=run/'inputs';inputs.mkdir();results=run/'results';results.mkdir();logs=run/'logs';logs.mkdir()
        plan_root=root/'plan';plan_root.mkdir();plan,*_=fixture(plan_root)
        plan_value=json.loads(plan.read_text())
        author=root/'author.json';author.write_text('{}')
        predecessor=root/'predecessor.json';predecessor.write_text('{}')
        config=run/'run_config.json';config.write_text('{"inputs":{}}')
        captured=[]
        scratch=root/'private';scratch.mkdir()
        uncertain=[]
        def add_input(name,record):
            value=json.loads(config.read_text());value['inputs'][name]=record;application._write(config,value)
        def process(operation_id,**kwargs):
            spec_path=Path(kwargs['arguments'][kwargs['arguments'].index('-PhaseSpec')+1]);spec=json.loads(spec_path.read_text())
            captured.append((operation_id,kwargs['role'],spec['adopt']))
            self.assertEqual(kwargs['role'],spec['role'])
            if spec['phase']=='prepare':
                application._write(inputs/'pulse/paired_accelerator_pulse_plan.json',plan_value)
                application._write(inputs/'pulse_frozen_context.json',{'execution_root':str(Path(__file__).resolve().parents[3])})
            if spec['phase']=='baseline' and not spec['adopt']:
                # Real canonical task generator has already run, before the first Fly boundary.
                task=json.loads((inputs/'pulse_comsol_task.json').read_text())
                self.assertIn('run_paired_accelerator_pulse(',Path(task['matlab']).read_text())
            if spec['phase']=='comsol' and not spec['adopt']:
                self.assertTrue(kwargs['run_in_native_work'])
                self.assertEqual(kwargs['environment'], {'MSPLATFORM_COMSOL_PULSE_NATIVE_WORK': str(scratch)})
                self.assertTrue((scratch/'pulse-source-wire.csv').is_file())
                (scratch/'pulse-cpt-wire.csv').write_text('private observation bytes')
                if not interrupted:
                    application._write(logs/'comsol_completion.json',dict(role='comsol_launcher_completion',schema_version=1,
                        run_id='run',operations=[dict(operation_id='launcher-attempt-1',observation=dict(
                            exit_confirmed=True,returncode=0,process_id=321,process_started_at_utc_ticks=12345678))],
                            host_release=dict(inherited=False,token='lease',result=dict(status='released',token='lease'),error=None)))
            if spec['phase']==fail_phase and (interrupted or fail_phase!='comsol'):
                raise RuntimeError('ORIGINAL_PULSE_FAILURE')
            application._write(results/('paired_pulse_'+spec['phase']+'_native_completion.json'),dict(
                operations=[],resource_releases=[],writer_completion_unknown=False,host_release_unknown=False,
                failure_reason=None,elapsed_seconds=0.,native_path_preparation=dict(calls=0,elapsed_seconds=0.,transport_bytes=0)))
            if spec['phase']==fail_phase:
                raise RuntimeError('ORIGINAL_PULSE_FAILURE')
        session=SimpleNamespace(input_dir=inputs,result_dir=results,log_dir=logs,run_config=config,
            artifact_run_dir=run,run_id='run',context=SimpleNamespace(workspace=root,tools={'simion':root/'never.exe'},
            powershell_executable=root/'never-pwsh.exe',python_executable=root/'never-python.exe'),
            add_input=add_input,run_process=process,native_work_directory=lambda:scratch,
            mark_native_work_writer_uncertain=uncertain.append,file_roles={},
            declare_file=lambda path, role: path)
        scope=dict(store=SimpleNamespace(root=root/'store'),run_id='parent')
        options=dict(request_path=author,request_record=file_record(author),resource_records=application._resource_records(),
            dry_run=False,execution_budget_path=None,execution_budget_record=None,predecessor_manifest=predecessor,
            predecessor_record=file_record(predecessor),committed_new_bytes=1024,caller_record=file_record(Path(__file__)))
        with patch.object(application,'current_native_artifact_scope',return_value=scope), \
             patch.object(application,'load_completed_pulse_stages',return_value=completed):
            if fail_phase:
                with self.assertRaisesRegex(RuntimeError,'ORIGINAL_PULSE_FAILURE'):
                    application._execute(session,**options)
            else:
                application._execute(session,**options)
        self.assertEqual(list(run.rglob('*.csv')), [])
        if fail_phase=='comsol':
            self.assertTrue((scratch/'pulse-cpt-wire.csv').is_file())
            self.assertEqual(uncertain,[True] if interrupted else [True,False])
        return captured,json.loads((results/'paired_pulse_summary.json').read_text())

    def test_phase_roles_adoption_and_original_task_before_fly(self):
        for borrowed in (False,True):
            with self.subTest(borrowed=borrowed),tempfile.TemporaryDirectory() as temporary:
                completed={key:({} if borrowed else None) for key in ('particle_exports','simion_baseline','simion_replay')}
                completed['particle_model']=None
                calls,summary=self.scenario(Path(temporary),completed)
                expected=['GATE']*5 if borrowed else ['GATE','SIMION','SIMION','COMSOL','GATE']
                self.assertEqual([row[0] for row in calls],list(application.PHASE_IDS))
                self.assertEqual([row[1] for row in calls],expected)
                self.assertEqual([row[2] for row in calls],[False,borrowed,borrowed,borrowed,False])
                self.assertEqual(summary['scientific_result'],'diagnostic_only')
                self.assertFalse(summary['native_executed']) # replaced phase boundary never implies commercial execution

    def test_failure_retains_original_error_and_stops_downstream(self):
        with tempfile.TemporaryDirectory() as temporary:
            completed={key:None for key in ('particle_model','particle_exports','simion_baseline','simion_replay')}
            calls,summary=self.scenario(Path(temporary),completed,fail_phase='baseline')
            self.assertEqual([row[0] for row in calls],['pulse_prepare','pulse_baseline'])
            self.assertEqual(summary['failure_reason'],'ORIGINAL_PULSE_FAILURE')
            self.assertEqual(summary['scientific_result'],'NOT_EVALUATED')
            self.assertEqual(summary['failure_stage'],'baseline')

    def test_comsol_failure_never_publishes_private_wires(self):
        for interrupted in (False,True):
            with self.subTest(interrupted=interrupted),tempfile.TemporaryDirectory() as temporary:
                completed={key:None for key in ('particle_model','particle_exports','simion_baseline','simion_replay')}
                _,summary=self.scenario(Path(temporary),completed,fail_phase='comsol',interrupted=interrupted)
                self.assertEqual(summary['failure_reason'],'ORIGINAL_PULSE_FAILURE')
                self.assertEqual(summary['execution_status'],'writer_completion_unknown' if interrupted else 'failed')

    def test_private_renderer_rejects_direct_unmanaged_execution(self):
        from msplatform.applications.paired_accelerator_pulse import main
        with patch.dict('os.environ',{'MASS_SPECTROMETRY_PAIRED_PULSE_PHASE_SPEC':''}):
            with self.assertRaisesRegex(ValueError,'managed phase capability'):
                main([])

    def test_registered_cim_birth_matches_native_ticks_and_refuses_other_creation(self):
        """Use common quantization rule; only the host proof is replaced, never a native process."""
        import sqlite3
        from msplatform.execution import paired_pulse_worker as worker
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);run=root/'run';(run/'inputs').mkdir(parents=True)
            store=root/'store';store.mkdir()
            spec=dict(schema_version=1,role_name='paired_pulse_managed_phase',phase='prepare',
                operation_id='pulse_prepare',mode='prepare',adopt=False,role='GATE',stage='prepare',
                run_id='run',run_directory=str(run),store_root=str(store),store_run_id='parent',
                request='unused',repository_root='unused',simion_exe='',execution_budget='',predecessor_manifest='')
            path=run/'inputs/phase.json';path.write_text(json.dumps(spec))
            birth=639000000000000000
            with sqlite3.connect(store/'catalog.sqlite') as db:
                db.execute('CREATE TABLE native_bindings(run_id,operation_id,worker_pid,state,host_state_path,host_token,host_owner,worker_started)')
                db.execute('INSERT INTO native_bindings VALUES(?,?,?,?,?,?,?,?)',
                    ('parent','pulse_prepare',123,'active',str(root/'host.sqlite'),'token','{"pid":1,"started":"1"}',birth))
            db.close()
            with patch.dict('os.environ',{'MASS_SPECTROMETRY_RUN_DIRECTORY':str(run)}), \
                    patch('msplatform.storage.native_control_evidence.validate_host_binding',return_value={'record':{'role':'GATE','stage':'prepare'}}), \
                    patch('msplatform.storage.native_control_evidence.validate_host_worker') as proof:
                self.assertEqual(worker.authenticate_phase(path,123,birth+7),spec)
                self.assertEqual(proof.call_args.args[-1],birth)
                with self.assertRaisesRegex(ValueError,'creation identity differs'):
                    worker.authenticate_phase(path,123,birth+10)
                for invalid in (True,2):
                    path.write_text(json.dumps({**spec,'schema_version':invalid}))
                    with self.assertRaisesRegex(ValueError,'phase capability'):
                        worker.authenticate_phase(path,123,birth)
