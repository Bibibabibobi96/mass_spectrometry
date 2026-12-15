"""Controlled native leaf; real freezing, source admission and isolated analysis."""
from __future__ import annotations

import copy
import csv
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.applications import oa_two_zone_comsol as model
from msplatform.compute.oa_two_zone_comsol import OaTwoZoneComsolRequest
from msplatform.components.single_reflection_oa_tof.particle_source import validate_particle_source
from msplatform.io.manifest_records import file_record
from msplatform.particle_release.dotnet_gaussian_box_ion11 import write_particle_source
from msplatform.execution.context import ExecutionContext
from msplatform.execution.resources import resource_path
from msplatform.execution.run_session import RunSession
from msplatform.results.artifacts import open_artifact
from msplatform.storage import ArtifactStore
from tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_support.ideal_source_workflow import (
    owned_workflow_environment, retained_workspace)

ROOT=Path(__file__).resolve().parents[4]
CONFIG=ROOT/'src/msplatform/components/single_reflection_oa_tof/config'


def request_at(root):
    contract=json.loads((CONFIG/'resolved_geometry.json').read_text(encoding='utf-8'))
    analysis=json.loads((CONFIG/'analysis_contract.json').read_text(encoding='utf-8'))
    source,target=contract['particle_source'],contract['validation_target']
    ion=root/'original.ion'
    report=write_particle_source(source_path=ion,particle_count=100,mass_amu=target['mass_amu'],charge=1,
        energy_mean_ev=target['initial_energy_mean_ev'],energy_std_ev=target['initial_energy_sigma_ev'],
        half_width_xyz_mm=tuple(source[f'size_{axis}_mm']/2 for axis in 'xyz'),
        center_xyz_mm=tuple(source[f'center_{axis}_mm'] for axis in 'xyz'),seed=20260713,
        validator=validate_particle_source)
    validation=root/'original.validation.json'
    validation.write_text(json.dumps(report),encoding='utf-8')
    return OaTwoZoneComsolRequest(contract,analysis,file_record(ion),file_record(validation),20260713)


def stage_policy_at(root):
    limits=dict(wall_clock_seconds=120,transient_run_directory_bytes=268435456,
        process_tree_working_set_bytes=2147483648,minimum_system_available_memory_bytes=1,
        compact_final_retained_bytes=67108864,automatic_retry_count=0)
    policy=root/'stages.json'
    policy.write_text(json.dumps(dict(schema_version=1,role='execution_stage_policy',stages={
        'solve_oa_two_zone':dict(limits=limits,artifact_retention=dict(policy_version=1,
            **{'class':'solver_review'},reason='controlled software test; no commercial execution'))})),encoding='utf-8')
    return policy,limits


class ControlledSession:
    """Only the commercial solve/sync leaf is synthetic; it is never native evidence."""
    expected_operation_ids=('solve_model','analyze_detector','verify_model')
    writers_stopped=True

    def __init__(self,root,arm='success'):
        self.run_dir=self.artifact_run_dir=root/'runs/inert-oa'
        self.input_dir=self.run_dir/'inputs'
        self.result_dir=self.run_dir/'results'
        self.log_dir=self.run_dir/'logs'
        for path in (self.input_dir,self.result_dir,self.log_dir):
            path.mkdir(parents=True)
        self.artifact_root=root/'store'
        self._wire = self.artifact_root/'work/private-detector-wire'
        self._work_allocated = False
        self.run_id='20261202_120000__test__comsol__inert-oa'
        self.context=SimpleNamespace(workspace=root,python_executable=Path(sys.executable),
            host_state_path=root/'host.sqlite3',policy_path=root/'policy.json',powershell_executable=Path(sys.executable),
            tools=dict(comsol_launcher=Path(sys.executable),matlab_root=root))
        self.operations=[]
        self.inputs={}
        self.arm=arm
        self.calls=[]

    def declare_file(self,path,role):
        return Path(path).resolve()

    def canonical_path(self,path):
        return Path(path).resolve()

    def add_input(self,name,record):
        self.inputs[name]=record

    def native_work_directory(self):
        if not self._work_allocated:
            self._wire.mkdir(parents=True)
            self._work_allocated = True
        return self._wire

    def mark_native_work_writer_uncertain(self, uncertain):
        assert self._work_allocated and self._wire.is_dir() and self.writers_stopped == uncertain
        self.writers_stopped = not uncertain

    def run_process(self,operation,**kwargs):
        self.calls.append(operation)
        if operation=='analyze_detector':
            completed=subprocess.run([str(kwargs['executable']),*kwargs['arguments']],cwd=self.run_dir,
                capture_output=True,text=True,encoding='utf-8',timeout=60)
            if completed.returncode:
                raise AssertionError(completed.stdout+completed.stderr)
            return
        assert kwargs['run_in_native_work']
        args = kwargs['arguments']
        runtime = Path(args[args.index('-RunDir') + 1])
        assert runtime.name == operation and not runtime.is_relative_to(self.run_dir)
        for folder in ('comsol_tmp', 'comsol_recovery', 'comsol_configuration'):
            scratch = runtime / folder
            scratch.mkdir()
            (scratch / 'private-vendor-sentinel').write_bytes(b'inert scratch')
        task=Path(kwargs['arguments'][kwargs['arguments'].index('-TaskScript')+1])
        text=task.read_text(encoding='utf-8')
        sources={Path(row['path']).name for row in kwargs['immutable_input_records']}
        assert {'trace_oatof_two_zone_model.m','oatof_build_saved_particle_solution.m','oa_two_zone_model.py'}<=sources
        report=Path(kwargs['arguments'][kwargs['arguments'].index('-ReportPath')+1])
        completion=Path(kwargs['arguments'][kwargs['arguments'].index('-CompletionPath')+1])
        Path(str(report) + ".launcher.attempt1.stdout.log").write_text("owned stdout", encoding="utf-8")
        code=next(self.input_dir.glob('code/msplatform/components/single_reflection_oa_tof/config/resolved_geometry.json'))
        native=self.run_dir/'comsol/oa_two_zone.mph'
        if operation=='solve_model':
            assert 'trace_oatof_two_zone_model(' in text and 'run_candidate' not in text
            native.write_bytes(b'INERT MODEL FIXTURE; NOT A COMSOL MODEL')
            saved=dict(schema_version=2,role='oa_tof_two_zone_saved_particle_solution',
                native_mode='oa_two_zone_comsol',label='OaTwoZoneN100',solution_tag='sol2',dataset_tag='pdset1',
                native_particle_solve_count=1,particle_count=100,
                model_save_state='raw_complete' if self.arm=='export_failed' else 'gui_update_complete',
                saved_model_bytes=native.stat().st_size,contract_path=str(code),source_path=str(self.input_dir/'source.ion'),
                solution_times_s=[0,0.0002])
            if self.arm=='unknown_save':
                saved['model_save_state']='gui_update_started'
            Path(str(native)+'.postprocess.json').write_text(json.dumps(saved),encoding='utf-8')
            self.wire = Path(kwargs['environment']['MSPLATFORM_OA_DETECTOR_WIRE'])
            events=self.wire/'comsol_detector_events_OaTwoZoneN100.csv'
            with events.open('w',newline='',encoding='utf-8') as stream:
                writer=csv.writer(stream)
                writer.writerow(('Ion','TofUs','XMm','YMm','Hit','Status','Event','DetectorRadiusMm','X0Mm','Y0Mm','Z0Mm'))
                writer.writerows((i,200+(i%10-4.5)*0.003,0,0,True,'detector_hit','detector_hit',40,-48.8,0,-18.4)
                                 for i in range(100,1,-1))
                writer.writerow((1,'','','',False,'no_crossing','',40,-48.8,0,-18.4))
            if self.arm == 'success':
                from msplatform.applications.oa_peak_analysis import analyze_peak_frame, load_contract, read_particle_table
                baseline, _ = read_particle_table(events)
                _, settings = load_contract()
                self.prior_csv_metrics, _, _ = analyze_peak_frame(baseline, 524., settings)
            request=self.wire/'comsol_detector_events_OaTwoZoneN100.analysis_request.json'
            request.write_text(json.dumps(dict(schema_version=1,role='oatof_comsol_detector_events_analysis_request',
                solver='COMSOL',label='OaTwoZoneN100',nominal_mass_Da=524,raw_events_csv=str(events),
                analysis_output_dir=str(self.result_dir/'analysis'),event_extraction='solver_native_detector_crossing_or_freeze',
                aggregate_metrics_owner='python_reference_analysis')),encoding='utf-8')
            report.write_text(f'RAW_DETECTOR_EVENTS={events}\nPYTHON_ANALYSIS_REQUEST={request}\nDETECTED=99\nSTATUS=PASS\n',encoding='utf-8')
        else:
            assert 'verify_oatof_comsol_sync' in text
            assert any(row['path']==str(native.resolve()) for row in kwargs['immutable_input_records'])
            report.write_text('STATUS=PASS\n',encoding='utf-8')
        completion.write_text(json.dumps(dict(schema_version=1,role='comsol_launcher_completion',run_id=self.run_id,
            operations=[dict(operation_id='inert_native_fixture',observation=dict(exit_confirmed=self.arm!='unknown_writer',
                returncode=1 if self.arm=='export_failed' else 0,process_id=123,process_started_at_utc_ticks=456))],
            host_release=dict(inherited=True,token='inert-fixture',result=None,error=None))),encoding='utf-8')
        self.operations.append(dict(operation_id=operation,observation=dict(exit_confirmed=True,returncode=0)))
        if self.arm=='export_failed':
            raise RuntimeError('CONTROLLED_EXPORT_FAILURE')


class TwoZoneComsolCalculationTests(unittest.TestCase):
    def test_completed_detector_report_requires_unique_bound_values(self):
        from msplatform.adapters.comsol.oa_two_zone_model import read_detector_export_report
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory)/'report.txt'
            valid = 'RAW_DETECTOR_EVENTS=events.csv\nPYTHON_ANALYSIS_REQUEST=request.json\nDETECTED=3\n'
            report.write_text(valid,encoding='utf-8')
            self.assertEqual(read_detector_export_report(report),(Path('events.csv'),Path('request.json'),3))
            for bad in (valid+'DETECTED=4\n', valid.replace('DETECTED=3\n',''), valid.replace('DETECTED=3','DETECTED=no')):
                report.write_text(bad,encoding='utf-8')
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    read_detector_export_report(report)

    def test_fresh_saved_context_requires_exact_current_identity(self):
        from msplatform.adapters.comsol.oa_two_zone_model import validate_saved_context
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            native=root/'model.mph';native.write_bytes(b'INERT MODEL; NO NATIVE SOLVE')
            contract=root/'contract.json';source=root/'source.ion'
            contract.write_text('{}',encoding='utf-8');source.write_bytes(b'INERT SOURCE')
            saved=root/'context.json'
            value=dict(schema_version=2,role='oa_tof_two_zone_saved_particle_solution',
                native_mode='oa_two_zone_comsol',label='OaTwoZoneN100',solution_tag='sol2',dataset_tag='pdset1',
                native_particle_solve_count=1,particle_count=100,model_save_state='raw_complete',
                saved_model_bytes=native.stat().st_size,contract_path=str(contract),source_path=str(source),
                solution_times_s=[0,0.0002])
            saved.write_text(json.dumps(value),encoding='utf-8')
            self.assertEqual(validate_saved_context(native,saved,contract,source,writer_stopped=True),value)
            for change in (dict(schema_version=1,role='oatof_saved_particle_solution'),
                           dict(schema_version=True),dict(schema_version=2.0),
                           dict(role='oatof_saved_particle_solution'),dict(native_mode='design_candidate'),
                           dict(label='ContractCandidate'),dict(label='')):
                with self.subTest(change=change):
                    saved.write_text(json.dumps(dict(value,**change)),encoding='utf-8')
                    with self.assertRaisesRegex(ValueError,'fresh two-zone native context identity'):
                        validate_saved_context(native,saved,contract,source,writer_stopped=True)

    def test_public_solve_checks_only_selected_launch_files_before_managed_dispatch(self):
        from msplatform.compute.api import calculate
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            request=request_at(root)
            policy,_=stage_policy_at(root)
            store=ArtifactStore(root/'store')
            launcher=root/'launcher.ps1'
            launcher.write_bytes(b'inert launcher')
            matlab=root/'bin'/'matlab.exe'
            matlab.parent.mkdir()
            unrelated={name:root/f'unselected-{name}.exe' for name in ('comsol','simion','solidworks')}
            checked=[]
            original_is_file=Path.is_file

            def audit_is_file(path):
                if path in unrelated.values():
                    self.fail(f'unselected tool was probed: {path}')
                if path in (launcher,matlab):
                    checked.append(path)
                return original_is_file(path)

            def context(tools):
                return ExecutionContext(workspace=root,python_executable=Path(sys.executable),
                    powershell_executable=Path(sys.executable),tools=tools,
                    host_state_path=root/'UNTOUCHED_HOST.sqlite3',
                    policy_path=resource_path('host_resource_policy.json'),stage_policy_path=policy)

            tools=dict(unrelated,comsol_launcher=launcher,matlab_root=root)
            with patch.object(Path,'is_file',audit_is_file), \
                    patch.object(model,'run_managed_stage',side_effect=RuntimeError('INERT_DISPATCH')) as dispatch:
                with self.assertRaisesRegex(ValueError,r'requires explicit tool: comsol_launcher, matlab$'):
                    calculate(request,context=context(unrelated),artifact_store=store)
                self.assertEqual(checked,[])
                dispatch.assert_not_called()

                with self.assertRaisesRegex(ValueError,r'requires explicit tool: matlab$'):
                    calculate(request,context=context(tools),artifact_store=store)
                self.assertEqual(checked,[launcher,matlab])
                dispatch.assert_not_called()

                checked.clear()
                matlab.write_bytes(b'inert MATLAB presence fixture; not executable')
                with self.assertRaisesRegex(RuntimeError,'INERT_DISPATCH'):
                    calculate(request,context=context(tools),artifact_store=store)
                self.assertEqual(checked,[launcher,matlab])
                dispatch.assert_called_once()
                self.assertEqual(dispatch.call_args.kwargs['expected_operation_ids'],
                                 ('solve_model','analyze_detector','verify_model'))
            self.assertFalse((root/'UNTOUCHED_HOST.sqlite3').exists())

    @unittest.skipUnless(shutil.which('pwsh'),'real managed Store requires PowerShell')
    def test_public_calculate_and_cold_product_use_real_owner_with_controlled_native_leaf(self):
        from msplatform.compute.api import calculate
        with retained_workspace() as root:
            request=request_at(root)
            policy,limits=stage_policy_at(root)
            capacity=root/'capacity.json'
            base=json.loads(resource_path('artifact_capacity_policy.json').read_text(encoding='utf-8'))
            capacity.write_text(json.dumps(dict(base,target_gib=1,minimum_free_gib=0)),encoding='utf-8')
            matlab=root/'bin'/'matlab.exe'
            matlab.parent.mkdir()
            matlab.write_bytes(b'inert MATLAB presence fixture; not executable')
            context=ExecutionContext(workspace=root,python_executable=Path(sys.executable),
                powershell_executable=Path(shutil.which('pwsh')),tools=dict(comsol_launcher=Path(sys.executable),matlab_root=root),
                host_state_path=root/'PRIVATE_TEST_HOST.sqlite3',policy_path=resource_path('host_resource_policy.json'),
                execution_root=root/'aliases',capacity_policy_path=capacity,stage_policy_path=policy)
            actual_process=RunSession.run_process
            native_calls=[]
            real_private_wires=[]
            def controlled(session,operation,**kwargs):
                if operation=='analyze_detector':
                    return actual_process(session,operation,**kwargs)
                native_calls.append(operation)
                if operation == 'solve_model':
                    wire = Path(kwargs['environment']['MSPLATFORM_OA_DETECTOR_WIRE'])
                    real_private_wires.append(wire)
                    self.assertEqual(wire, session._native_work_path)
                    self.assertTrue(wire.is_dir())
                    self.assertEqual(wire.parent, store.root/'work')
                self.assertFalse(session._native_work_writer_uncertain)
                # The actual process owner observes a real, explicitly inert Python
                # child. Only native file contents below are controlled fixtures.
                observed=actual_process(session,operation,executable=Path(sys.executable),
                    arguments=['-c',"print('INERT_NATIVE_LEAF; NO COMMERCIAL TOOL')"],
                    role='GATE',stage='theory_compute',limits=limits,run_in_native_work=True,
                    immutable_input_records=kwargs['immutable_input_records'])
                view=SimpleNamespace(**{name:getattr(session,name) for name in (
                    'run_dir','artifact_run_dir','input_dir','result_dir','log_dir','artifact_root','run_id','context')},
                    operations=[],calls=[],arm='success')
                ControlledSession.run_process(view,operation,**kwargs)
                return observed
            store=ArtifactStore(root/'store')
            with owned_workflow_environment(),patch.dict(os.environ,{
                    'MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH':str(context.host_state_path)},clear=False),\
                    patch.object(RunSession,'run_process',controlled):
                product=calculate(request,context=context,artifact_store=store)
            self.assertEqual(native_calls,['solve_model','verify_model'])
            self.assertEqual(len(real_private_wires), 1)
            self.assertFalse(real_private_wires[0].exists(), 'public finalization must discard owned native work')
            self.assertFalse(any(path.suffix == '.csv' for path in product.data_locations.values()))
            published = product.manifest_location.parent
            self.assertFalse(list(published.rglob('private-vendor-sentinel')))
            for operation in ('solve_model', 'verify_model'):
                diagnostic = published / 'logs' / (operation + '.txt.launcher.attempt1.stdout.log')
                self.assertEqual(diagnostic.read_text(encoding='utf-8'), 'owned stdout')
            self.assertEqual(product.producer['status'],'success')
            matlab.unlink()
            with patch.object(RunSession,'run_process',side_effect=AssertionError('cold admission must not execute')), \
                    patch.object(model,'comsol_tool_paths',side_effect=AssertionError('cold admission must not probe tools')):
                cold=open_artifact(product.reference,expected_kind='oa_two_zone_saved_model')
            self.assertEqual(cold.data_path('source').read_bytes(),Path(request.particle_source_record['path']).read_bytes())
            self.assertEqual(cold.metadata['particle_count'],100)
            self.assertEqual(cold.metadata['sync_status'],'complete')

    def test_exact_input_admission_and_changed_source_seed_topology_fail_before_native(self):
        with tempfile.TemporaryDirectory() as directory:
            request=request_at(Path(directory))
            model.validate_request(request)
            for arm in ('seed','topology'):
                changed=copy.deepcopy(request)
                if arm=='seed':
                    object.__setattr__(changed,'particle_source_seed',20260714)
                else:
                    changed.resolved_contract['accelerator_topology']='three_zone'
                with self.assertRaises(ValueError):
                    model.validate_request(changed)
            Path(request.particle_source_record['path']).write_bytes(b'changed source')
            with self.assertRaises(AssertionError):
                model.validate_request(request)

    def test_original_solver_task_frozen_analysis_and_read_only_sync(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            request=request_at(root)
            contract,analysis=model.validate_request(request)
            session=ControlledSession(root)
            result=model.execute_two_zone_model(session,contract=contract,analysis=analysis,
                source_record=request.particle_source_record,validation_record=request.particle_source_validation_record,limits={})
            self.assertEqual(session.calls,list(session.expected_operation_ids))
            self.assertEqual(result['status'],'success')
            product=result['manifest_extra_fields']['products']['saved_model']
            self.assertEqual(product['metadata']['field_solver'],'comsol')
            self.assertEqual(product['metadata']['particle_tracer'],'comsol')
            self.assertEqual(product['metadata']['sync_status'],'complete')
            self.assertEqual(Path(product['data']['source']['path']).read_bytes(),Path(request.particle_source_record['path']).read_bytes())
            from msplatform.results.oa_saved_detector_cohort import read_detector_handoff
            events_path = Path(product['data']['detector_events']['path'])
            cohort, authority = read_detector_handoff(events_path, Path(product['data']['analysis_request']['path']))
            self.assertEqual(list(cohort['Ion']), list(range(100,0,-1)))
            self.assertEqual(int(cohort['Hit'].sum()),99)
            self.assertTrue(cohort['TofUs'].iloc[-1] != cohort['TofUs'].iloc[-1])  # unobserved, not zero
            receipt = json.loads(Path(product['data']['analysis_receipt']['path']).read_text())
            self.assertEqual(receipt['detector_events']['sha256'], file_record(events_path)['sha256'])
            request = Path(product['data']['analysis_request']['path'])
            self.assertEqual(authority['events']['path'], events_path.name)
            self.assertNotIn(str(session.wire), request.read_text())
            self.assertNotIn(str(session.wire), json.dumps(receipt))
            report = Path(product['data']['build_report']['path'])
            self.assertIn('RAW_DETECTOR_EVENTS=', report.read_text())
            self.assertNotIn('raw_events', product['data'])
            self.assertEqual(receipt['metrics']['sha256'], file_record(Path(receipt['metrics']['path']))['sha256'])
            metrics = json.loads(Path(receipt['metrics']['path']).read_text())['metrics']
            self.assertEqual(metrics, json.loads(json.dumps(session.prior_csv_metrics, allow_nan=False)))
            self.assertTrue(session.wire.exists(), 'action must leave disposition to the common owner')
            self.assertFalse(any(Path(p).suffix == '.csv' for p in result['output_paths']))
            task = session.input_dir/'analyze_detector.py'
            code = session.input_dir/'code'
            self.assertNotIn('msplatform.compute', task.read_text(encoding='utf-8'))
            for relative in ('inputs/oa_detector_analysis.py','applications/oa_detector_analysis.py',
                             'applications/oa_peak_analysis.py'):
                self.assertTrue((code/'msplatform'/relative).is_file())
            self.assertFalse((code/'msplatform/compute/oa_peak_analysis.py').exists())
            # The actual -I worker must fail cold if a selected frozen owner is
            # absent, even though its installed counterpart remains available.
            peak_owner = code/'msplatform/applications/oa_peak_analysis.py'
            owner_bytes = peak_owner.read_bytes()
            request_path = Path(product['data']['analysis_request']['path'])
            rejected_output = session.result_dir/'missing_owner_analysis'
            peak_owner.unlink()
            try:
                child = subprocess.run([sys.executable,'-I','-B',str(task),str(code),str(request_path),str(events_path),str(rejected_output)],
                    cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=60)
                self.assertNotEqual(child.returncode,0)
                self.assertIn('oa_peak_analysis',child.stderr)
                self.assertFalse(rejected_output.exists())
            finally:
                peak_owner.write_bytes(owner_bytes)


    def test_stopped_raw_save_survives_export_failure_unknown_update_does_not(self):
        for arm in ('export_failed','unknown_save','unknown_writer'):
            with self.subTest(arm=arm),tempfile.TemporaryDirectory() as directory:
                root=Path(directory)
                request=request_at(root)
                session=ControlledSession(root,arm)
                kwargs=dict(contract=dict(request.resolved_contract),analysis=dict(request.analysis_contract),
                    source_record=request.particle_source_record,validation_record=request.particle_source_validation_record,limits={})
                if arm=='unknown_writer':
                    with self.assertRaises((ValueError, AssertionError)):
                        model.execute_two_zone_model(session,**kwargs)
                    self.assertFalse(session.writers_stopped)
                    self.assertTrue(session.wire.is_dir())
                    self.assertFalse((session.result_dir/'detector_events.parquet').exists())
                elif arm=='unknown_save':
                    with self.assertRaisesRegex(ValueError,'exact complete N100 solution'):
                        model.execute_two_zone_model(session,**kwargs)
                else:
                    result=model.execute_two_zone_model(session,**kwargs)
                    product=result['manifest_extra_fields']['products']['saved_model']
                    self.assertEqual(result['status'],'failed')
                    self.assertEqual(product['status'],'complete')
                    self.assertEqual(product['metadata']['model_save_state'],'raw_complete')
                    self.assertEqual(product['metadata']['export_status'],'failed')
                    self.assertEqual(product['metadata']['analysis_status'],'not_run')
                    self.assertEqual(session.calls,['solve_model'])
                    self.assertTrue(session.wire.exists(), 'action must leave disposition to the common owner')
                    self.assertFalse(any(Path(p).suffix == '.csv' for p in result['output_paths']))
                    self.assertNotIn('detector_events',product['data'])
                    from msplatform.results.oa_saved_detector_cohort import read_detector_handoff
                    recovered, _ = read_detector_handoff(session.result_dir/'detector_events.parquet',
                        session.result_dir/'detector_analysis_request.json')
                    self.assertEqual(list(recovered['Ion']),list(range(100,0,-1)))
