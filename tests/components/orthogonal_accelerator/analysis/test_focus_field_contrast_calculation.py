from __future__ import annotations

from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.applications import oa_focus_field_contrast as app
from msplatform.compute.oa_focus import FocusFieldContrastRequest
from msplatform.io.manifest_records import file_record
from tests.components.orthogonal_accelerator.analysis import test_focus_adjustment_calculation as fixture


class FocusFieldContrastCalculationTests(unittest.TestCase):
    flight=fixture.FocusAdjustmentCalculationTests.flight

    def setUp(self):
        fixture.FocusAdjustmentCalculationTests.setUp(self)
        self.enrich(self.initial,'native',8.0)
        self.request=FocusFieldContrastRequest(self.base.pa_build_manifest,self.base.runtime_controller,
            self.base.campaign,self.base.release_spec,self.initial['manifest'])

    def enrich(self,result,mode,width,*,cohort='a'*64):
        manifest_path=Path(result['manifest']['path']);root=manifest_path.parent
        manifest=app._read(manifest_path)
        config_path=root/'run_config.json';config=app._read(config_path)
        config['parameters']['field_mode']=mode;fixture.write(config_path,config)
        manifest['run_config']=file_record(config_path)
        analysis_path=root/'results/focus_analysis.json';analysis=app._read(analysis_path)
        analysis['focus_metrics']['peak_to_peak_t_ns']=width
        analysis['exit_energy_assessment']['passed']=False
        fixture.write(analysis_path,analysis)
        projection=fixture.write(root/'results/source_projection.json',dict(schema_version=1,
            role='orthogonal_accelerator_component_focus_simion_projection',status='materialized',
            mapping=dict(frame='inert exact mapping'),particle_count=100,
            provider_plan_sha256=file_record(Path(self.base.pa_build_manifest['path']).parent/'results/component_focus_pa_plan.json')['sha256'],
            release_state_table_sha256=cohort))
        manifest['outputs']=[file_record(analysis_path),file_record(projection)]
        fixture.write(manifest_path,manifest);result['manifest']=file_record(manifest_path)
        return result

    def execute(self,evaluate):
        work=self.root/'contrast';work.mkdir();inputs={}
        def declare(path,role):path.parent.mkdir(parents=True,exist_ok=True);return path
        session=SimpleNamespace(input_dir=work/'inputs',result_dir=work/'results',artifact_run_dir=work,
            context=self.context,declare_file=declare,add_input=lambda name,value:inputs.update({name:value}))
        with ExitStack() as stack:
            parent,controller,campaign,release,records=app._admit(stack,self.request)
            plan=next(r for r in records if Path(r['path']).name=='component_focus_pa_plan.json')
            manifest,analysis=app._flight_analysis(stack,self.request.native_flight_manifest,
                campaign_record=self.request.campaign,release_record=self.request.release_spec,
                plan_record=plan,pa_manifest_record=self.request.pa_build_manifest)
            birth=app._birth_projection(stack,manifest)
            result=app._execute_contrast(session,request=self.request,parent=parent,controller=controller,
                campaign=campaign,release=release,initial_manifest=manifest,initial_analysis=analysis,
                original_birth=birth,plan_record=plan,artifact_store=self.store,evaluate=evaluate,
                run_prefix='20261202_120000__original-root',wall_clock_seconds=120,implementation_records=[])
        return result,work,inputs

    def test_three_fixed_actual_arms_reduce_with_same_source_and_store(self):
        calls=[]
        snapshots={Path(r['path']):Path(r['path']).read_bytes() for r in
            (self.base.campaign,self.base.release_spec,self.base.pa_build_manifest)}
        def evaluate(request,**execution):
            calls.append((request,execution));self.assertIs(execution['artifact_store'],self.store)
            result=self.flight('arm'+str(len(calls)),Path(request.campaign['path']),axial=0.4)
            return self.enrich(result,request.field_mode,dict(zone1_ideal=7.,zone2_ideal=2.,full_ideal=1.)[request.field_mode])
        result,work,inputs=self.execute(evaluate)
        self.assertEqual(result['summary']['status'],'diagnostic')
        self.assertEqual([r.field_mode for r,_ in calls],['zone1_ideal','zone2_ideal','full_ideal'])
        diagnostic=app._read(work/'results/two_zone_ideal_field_contrast.json')
        self.assertEqual(diagnostic['dominant_finite_field_region'],'zone2_finite_field')
        self.assertEqual(diagnostic['native_reduction_toward_ideal_ns'],dict(zone1_ideal=1.,zone2_ideal=6.,full_ideal=7.))
        self.assertEqual(len([key for key in inputs if key.startswith('contrast_manifest_')]),3)
        for path,payload in snapshots.items():self.assertEqual(path.read_bytes(),payload)

    def test_changed_actual_cohort_refuses_diagnostic_and_preserves_partial_failure(self):
        calls=[]
        def evaluate(request,**execution):
            calls.append(request.field_mode)
            return self.enrich(self.flight('changed',Path(request.campaign['path']),axial=0.4),request.field_mode,2.,cohort='b'*64)
        with self.assertRaisesRegex(ValueError,'actual original birth'):self.execute(evaluate)
        self.assertEqual(calls,['zone1_ideal'])
        self.assertFalse((self.root/'contrast/results/two_zone_ideal_field_contrast.json').exists())
        partial=app._read(self.root/'contrast/results/field_contrast_partial.json')
        self.assertEqual(partial['status'],'failed')
        self.assertEqual(partial['completed_field_modes'],[])

    def test_child_error_preserves_first_error_and_stops_following_arms(self):
        error=RuntimeError('actual controlled arm failure');calls=[]
        def evaluate(request,**execution):calls.append(request.field_mode);raise error
        with self.assertRaises(RuntimeError) as raised:self.execute(evaluate)
        self.assertIs(raised.exception,error)
        self.assertEqual(calls,['zone1_ideal'])
        self.assertTrue(error.failure_output_paths)

    def test_public_calculate_uses_scientific_policy_with_exact_native_source(self):
        from msplatform.compute.api import calculate
        with patch.object(app,'run_managed_stage',return_value={'status':'success'}) as submit:
            result=calculate(self.request,context=self.context,artifact_store=self.store,run_id='explicit-contrast')
        self.assertEqual(result['status'],'success')
        self.assertIs(submit.call_args.kwargs['artifact_store'],self.store)
        self.assertEqual(submit.call_args.kwargs['descriptor']['mode'],'component_focus_field_contrast')
        self.assertEqual(submit.call_args.kwargs['expected_operation_ids'],[])


if __name__=='__main__':unittest.main()
