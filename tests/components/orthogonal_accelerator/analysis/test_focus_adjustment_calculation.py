from __future__ import annotations

from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import Mock, patch

from msplatform.applications import oa_focus_adjustment as app
from msplatform.compute.oa_focus import FocusAdjustmentRequest
from msplatform.execution.context import ExecutionContext
from msplatform.io.manifest_records import file_record
from tests.components.orthogonal_accelerator.analysis import test_focus_flight_calculation as fixture
from tests.components.orthogonal_accelerator.analysis import test_component_focus_fast_adjust as policy_fixture

PROJECT=fixture.PROJECT
write=fixture.write
_geometry_profile=policy_fixture._geometry_profile



class FocusAdjustmentCalculationTests(unittest.TestCase):
    def setUp(self):
        fixture.FocusFlightCalculationTests.setUp(self)
        self.base = self.request
        self.initial = self.flight('initial', Path(self.base.campaign['path']), axial=0.4)
        self.request = FocusAdjustmentRequest(self.base.pa_build_manifest, self.base.runtime_controller,
            self.base.campaign, self.base.release_spec, self.initial['manifest'])
        self.context = ExecutionContext(workspace=self.root, python_executable=Path(sys.executable),
            powershell_executable=Path(sys.executable), host_state_path=self.root/'host.sqlite3',
            policy_path=self.root/'host.json',
            stage_policy_path=PROJECT/'config/component_focus_store_policy.json', tools={})

    def flight(self, name, campaign, *, axial, accepted=False, slow=0.01):
        root = self.root/name; root.mkdir()
        analysis = policy_fixture.ComponentFocusFastAdjustTests.write_analysis(self, name+'_analysis.json', slow, axial, accepted=accepted)
        target = root/'results/focus_analysis.json'; target.parent.mkdir(); target.write_bytes(analysis.read_bytes())
        config = write(root/'run_config.json', dict(schema_version=1, run_id=name,
            project='orthogonal_accelerator', mode='component_focus_flight', parameters=dict(field_mode='native')))
        parent = Path(self.base.pa_build_manifest['path']).parent
        manifest = write(root/'run_manifest.json', dict(schema_version=1, run_id=name, status='success',
            project='orthogonal_accelerator', mode='component_focus_flight', run_config=file_record(config),
            inputs={'focus_pa_producer_manifest':self.base.pa_build_manifest,'campaign_template.json':file_record(campaign), 'release_spec.json':self.base.release_spec,
                'component_focus_pa_plan.json':file_record(parent/'results/component_focus_pa_plan.json')},
            outputs=[file_record(target)]))
        return dict(manifest=file_record(manifest), run_directory=str(root))

    def execute(self, evaluate, *, initial=None):
        work=self.root/'decision'; work.mkdir()
        inputs={}
        def declare(path, role):
            path.parent.mkdir(parents=True, exist_ok=True)
            return path
        session=SimpleNamespace(input_dir=work/'inputs', result_dir=work/'results', artifact_run_dir=work,
            context=self.context, declare_file=declare, add_input=lambda name, record:inputs.update({name:record}))
        with ExitStack() as stack:
            parent, controller, campaign, release, records = app._admit(stack, self.request)
            plan=next(r for r in records if Path(r['path']).name=='component_focus_pa_plan.json')
            manifest, analysis = app._flight_analysis(stack, self.request.initial_flight_manifest,
                campaign_record=self.request.campaign, release_record=self.request.release_spec, plan_record=plan,
                pa_manifest_record=self.request.pa_build_manifest)
            if initial is not None:
                analysis=initial
            result=app._execute_adjustment(session, request=self.request, campaign_path=campaign,
                release_path=release, parent_path=parent, controller=controller, initial_manifest=manifest,
                initial_analysis=analysis, plan_record=plan, geometry_profile=_geometry_profile(),
                trial_run_prefix='original-root', evaluate=evaluate, artifact_store=self.store,
                wall_clock_seconds=120, implementation_records=[])
        return result, work, inputs

    def test_real_bounded_policy_evaluates_probe_then_solution_and_pins_accepted_trial(self):
        calls=[]
        original={Path(r['path']):Path(r['path']).read_bytes() for r in
            (self.base.campaign,self.base.release_spec,self.base.pa_build_manifest)}
        def evaluate(request, **execution):
            index=len(calls); calls.append((request,execution))
            self.assertIs(execution['artifact_store'], self.store)
            self.assertLessEqual(app._read(execution['context'].stage_policy_path)['stages']['oa_focus_flight']['limits']['wall_clock_seconds'],120)
            return self.flight('trial'+str(index), Path(request.campaign['path']),
                axial=0.2 if index==0 else 0.0, accepted=index==1)
        result, work, inputs=self.execute(evaluate)
        self.assertEqual(result['summary']['status'],'accepted')
        self.assertEqual(len(calls),2)
        self.assertEqual([x[1]['run_id'] for x in calls],['original-root__fast-adjust-trial0__r02','original-root__fast-adjust-trial1__r03'])
        state=app._read(work/'results/fast_adjust_controller_state.json')
        self.assertEqual([r['kind'] for r in state['records']],['base','gain_probe','solution'])
        receipt=app._read(work/'results/component_focus_fast_adjust_receipt.json')
        self.assertEqual(receipt['accepted_trial']['analysis_sha256'].lower(),state['records'][-1]['analysis_sha256'])
        self.assertTrue((work/'results/accepted_campaign.json').is_file())
        self.assertIn('trial_manifest_1',inputs)
        for path,payload in original.items():self.assertEqual(path.read_bytes(),payload)

    def test_geometry_rejection_does_not_evaluate_or_certify_a_trial(self):
        analysis=policy_fixture.ComponentFocusFastAdjustTests.write_analysis(self,'geometry.json',2.0,0.4)
        with patch.object(app,'_flight_analysis', wraps=app._flight_analysis):
            result,work,_=self.execute(lambda *a,**k:self.fail('geometry rejection must not fly'),initial=analysis)
        self.assertEqual(result['summary']['status'],'exhausted')
        self.assertEqual(result['summary']['trial_count'],0)
        self.assertFalse((work/'results/accepted_campaign.json').exists())

    def test_child_failure_preserves_pending_state_and_exact_error(self):
        error=RuntimeError('actual controlled child failure')
        def fail(*args,**kwargs):raise error
        with self.assertRaises(RuntimeError) as raised:self.execute(fail)
        self.assertIs(raised.exception,error)
        state=app._read(self.root/'decision/results/fast_adjust_controller_state.json')
        self.assertEqual(state['phase'],'gain_probe')
        self.assertEqual(len(state['records']),1)
        receipt=app._read(self.root/'decision/results/component_focus_fast_adjust_receipt.json')
        self.assertEqual(receipt['status'],'failed')
        self.assertEqual(receipt['error'],str(error))
        self.assertIn(self.root/'decision/results/candidate_campaign_0.json',error.failure_output_paths)

    def test_enrolled_total_deadline_refuses_next_native_trial(self):
        evaluate=Mock()
        with patch.object(app,'time',SimpleNamespace(monotonic=Mock(side_effect=[0,121]))), self.assertRaisesRegex(TimeoutError,'wall-clock budget exhausted'):
            self.execute(evaluate)
        evaluate.assert_not_called()
        receipt=app._read(self.root/'decision/results/component_focus_fast_adjust_receipt.json')
        self.assertEqual(receipt['status'],'failed')
        self.assertEqual(receipt['trial_count'],0)

    def test_partial_publication_failure_never_replaces_first_child_error(self):
        error=RuntimeError('first actual child error')
        original_write=app._write
        def broken_write(session,path,value):
            if path.name=='component_focus_fast_adjust_receipt.json':raise OSError('controlled evidence write failure')
            return original_write(session,path,value)
        def fail(*args,**kwargs):raise error
        with patch.object(app,'_write',side_effect=broken_write), self.assertRaises(RuntimeError) as raised:
            self.execute(fail)
        self.assertIs(raised.exception,error)
        self.assertTrue(any('controlled evidence write failure' in n for n in error.__notes__))

    def test_public_calculate_submits_same_store_scientific_policy_only(self):
        from msplatform.compute.api import calculate
        with patch.object(app,'run_managed_stage',return_value={'status':'success'}) as submit:
            result=calculate(self.request,context=self.context,artifact_store=self.store,run_id='explicit-adjustment',trial_run_prefix='original-root')
        self.assertEqual(result['status'],'success')
        self.assertIs(submit.call_args.kwargs['artifact_store'],self.store)
        self.assertEqual(submit.call_args.kwargs['descriptor']['mode'],'component_focus_fast_adjust')
        self.assertEqual(submit.call_args.kwargs['expected_operation_ids'],[])
        self.assertEqual(submit.call_args.kwargs['payload']['maximum_trials'],7)

    def test_ideal_arm_and_wrong_pa_parent_are_not_native_adjustment_sources(self):
        from dataclasses import replace
        for reason in ('ideal','parent'):
            with self.subTest(reason=reason):
                result=self.flight('invalid_'+reason,Path(self.base.campaign['path']),axial=0.4)
                path=Path(result['manifest']['path']);manifest=app._read(path)
                if reason=='ideal':
                    config_path=path.parent/'run_config.json';config=app._read(config_path)
                    config['parameters']['field_mode']='zone1_ideal';write(config_path,config)
                    manifest['run_config']=file_record(config_path)
                else:
                    manifest['inputs']['focus_pa_producer_manifest']=self.base.release_spec
                write(path,manifest)
                request=replace(self.request,initial_flight_manifest=file_record(path))
                with patch.object(app,'run_managed_stage') as submit, self.assertRaisesRegex(ValueError,'field mode|PA producer identity'):
                    app.adjust_focus(request,context=self.context,artifact_store=self.store,run_id='unused')
                submit.assert_not_called()

    def test_initial_flight_mixed_inputs_refuse_before_submission(self):
        from dataclasses import replace
        initial=Path(self.request.initial_flight_manifest['path'])
        manifest=app._read(initial);manifest['inputs']['release_spec.json']=dict(self.base.release_spec,sha256='0'*64)
        write(initial,manifest)
        request=replace(self.request,initial_flight_manifest=file_record(initial))
        with patch.object(app,'run_managed_stage') as submit, self.assertRaises((ValueError,AssertionError)):
            app.adjust_focus(request,context=self.context,artifact_store=self.store,run_id='unused')
        submit.assert_not_called()


if __name__=='__main__':unittest.main()
