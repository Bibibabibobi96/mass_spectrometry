"""Registered tiny seals plus explicit native-admission software seam; no physics run."""
from contextlib import contextmanager, ExitStack
from copy import deepcopy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from msplatform.applications import mr_condition_terminal as terminal
from msplatform.applications.mr_condition_grid import MrProviderReuse
from msplatform.execution.native_source_guard import registered_store_stage
from msplatform.components.multi_reflection_tof.condition_grid import MrConditionPoint
from msplatform.io.manifest_records import file_record, guarded_input_records
from msplatform.storage import ArtifactStore


class MrConditionTerminalTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.store=ArtifactStore(self.root/'store',safety_bytes=0)
        self.point=MrConditionPoint(24.5,-50.)

    def stage(self,mode,summary,*,inputs=None,status='success',parameters=None,outputs=None):
        runid='software-'+uuid4().hex
        with self.store.inplace_asset('native_stage','terminal:'+runid,run_id=runid) as (_,asset,_,seal):
            run=asset/'runs'/runid;(run/'inputs').mkdir(parents=True);(run/'results').mkdir()
            selected={}
            for key,(filename,value) in (inputs or {}).items():
                path=run/'inputs'/filename
                if isinstance(value,bytes):path.write_bytes(value)
                else:path.write_text(json.dumps(value),encoding='utf-8')
                selected[key]=file_record(path,'required_evidence')
            config=run/'run_config.json';config.write_text(json.dumps(dict(schema_version=2,run_id=runid,
                project='multi_reflection_tof',mode=mode,inputs={k:v['path'] for k,v in selected.items()},parameters=parameters or {})))
            out=run/'summary.json';out.write_text(json.dumps(dict(summary,run_id=runid,status=status)),encoding='utf-8')
            members=[file_record(out,'required_evidence')]
            for name,value in (outputs or {}).items():
                path=run/'results'/name;path.write_text(json.dumps(value),encoding='utf-8');members.append(file_record(path,'required_evidence'))
            document=dict(schema_version=2,role='simulation_run_manifest',run_id=runid,project='multi_reflection_tof',
                mode=mode,status=status,run_config=file_record(config,'required_evidence'),inputs=selected,outputs=members)
            manifest=run/'run_manifest.json';manifest.write_text(json.dumps(document),encoding='utf-8')
            seal(failure_reason='controlled stopped metadata' if status!='success' else None)
        return file_record(manifest,'required_evidence')

    @contextmanager
    def frame(self,stack,store,record,*,mode=None,ready=None):
        # Real registration, claim, exact byte locks. The missing process/wire
        # proof is an explicit seam and is not described as native acceptance.
        path,asset,row=registered_store_stage(store,record)
        document=json.loads(path.read_bytes());is_ready=row[1]=='ready'
        if ready is not None and ready!=is_ready:raise ValueError('software state differs')
        if mode is not None and mode!=document['mode']:raise ValueError('software mode differs')
        if is_ready:stack.enter_context(store.claim_verified(asset))
        records=[record,document['run_config'],*document['inputs'].values(),*document['outputs']]
        stack.enter_context(guarded_input_records(records))
        def hold(values,**_):
            for value in values:
                if value not in records:raise ValueError('unbound software source')
        config=json.loads(Path(document['run_config']['path']).read_bytes())
        summary=json.loads((path.parent/'summary.json').read_bytes())
        yield_record=dict(record)
        return_value=(yield_record,document,config,summary,hold)
        yield return_value

    def enter(self,stack,*args,**kwargs):
        return stack.enter_context(self.frame(stack,*args,**kwargs))

    def condition(self,*,outcome='warning_physical_nonqualification__continue_parameter_scan',status='success',point=None):
        point=point or self.point
        return self.stage('mr_condition',dict(schema_version=1,
            role='mr_condition_summary',workflow_outcome=outcome,
            K=point.K,accelerator_y_mm=point.accelerator_y,provider_run_manifest='selected-provider',
            provider_runtime_receipt='selected-receipt',provider_release_slow_energy_per_charge_v=5.,
            provider_required_source_y_offset_mm=.1,physical_nonqualification={'stage':'prism'}),
            inputs={'condition':('condition.json',dict(schema_version=1,role='mr_condition_input',K=point.K,accelerator_y=point.accelerator_y))},status=status)

    def test_completed_warning_and_stopped_remain_distinct_and_exact_input_is_held(self):
        provider=MrProviderReuse(self.point.K,{}, {},5.,.1)
        for status,outcome in [('success','within_tolerance'),('success','warning_physical_nonqualification__continue_parameter_scan'),('failed',None),('interrupted',None)]:
            record=self.condition(status=status,outcome=outcome)
            with patch.object(terminal,'enter_native_stage',side_effect=self.enter),patch.object(terminal,'_provider_from_summary',return_value=provider) as selected:
                with terminal.hold_condition(self.store,self.point,record,Path(record['path']).parent.name) as value:
                    self.assertEqual(value.status,status);self.assertEqual(value.workflow_outcome,outcome)
                    self.assertIs(value.provider,provider if status=='success' else None)
                    if status=='success':
                        self.assertEqual(value.comparison_packet['row']['terminal_stage'],'prism')
                        self.assertIsNone(value.comparison_packet['focused'])
                    if __import__('os').name=='nt':
                        with self.assertRaises(PermissionError):Path(record['path']).write_text('tamper')
                self.assertEqual(selected.call_count,1 if status=='success' else 0)

    def test_wrong_run_coordinates_unknown_outcome_and_foreign_store_are_refused(self):
        record=self.condition()
        for point,runid,store in [(self.point,'wrong',self.store),
                (MrConditionPoint(25.5,self.point.accelerator_y),Path(record['path']).parent.name,self.store),
                (self.point,Path(record['path']).parent.name,ArtifactStore(self.root/'foreign',safety_bytes=0))]:
            with patch.object(terminal,'enter_native_stage',side_effect=self.enter),patch.object(terminal,'_provider_from_summary') as provider:
                with self.assertRaises(ValueError):
                    with terminal.hold_condition(store,point,record,runid):pass
                provider.assert_not_called()
        record=self.condition(outcome='unqualified_success')
        with patch.object(terminal,'enter_native_stage',side_effect=self.enter),patch.object(terminal,'_provider_from_summary') as provider:
            with self.assertRaises(ValueError):
                with terminal.hold_condition(self.store,self.point,record,Path(record['path']).parent.name):pass
            provider.assert_not_called()

    def test_provider_summary_selects_sealed_exact_receipt_before_real_holder(self):
        producer=self.stage('component_focus_mr_handoff',{},outputs={'mrtof_runtime_receipt.json':{'software':True}})
        receipt=Path(producer['path']).parent/'results/mrtof_runtime_receipt.json'
        summary=dict(provider_run_manifest=producer['path'],provider_runtime_receipt=str(receipt),
            provider_release_slow_energy_per_charge_v=5.,provider_required_source_y_offset_mm=.125)
        @contextmanager
        def selected(store,point,entry):
            self.assertEqual(entry.manifest['sha256'].upper(),producer['sha256'].upper())
            self.assertEqual(entry.runtime_receipt['sha256'].upper(),file_record(receipt)['sha256'].upper())
            self.assertEqual(entry.required_source_y_offset_mm,.125)
            yield entry
        with ExitStack() as held,patch.object(terminal,'hold_provider',side_effect=selected):
            value=terminal._provider_from_summary(held,self.store,self.point,summary)
            self.assertEqual(value.release_slow_energy_per_charge_v,5.)
        foreign=self.root/'mrtof_runtime_receipt.json';foreign.write_text('{}')
        with ExitStack() as held,self.assertRaises(ValueError):
            terminal._provider_from_summary(held,self.store,self.point,dict(summary,provider_runtime_receipt=str(foreign)))

    def test_unique_root_and_same_stripe_pair_have_no_old_status_fallback(self):
        good=dict(continuation=dict(joint_root_tolerance_reached=True,joint_root_candidates=[{}]),
            inputs=dict(accelerator_exit_source_receipt=dict(pair_identity=dict(target_drift_period_ratio=self.point.K,
                accelerator_y_anchor_mm=self.point.accelerator_y)),stripe_seed=dict(source_stripe_run_id='stripe')))
        terminal.validate_continuation_selection(good,self.point,'stripe')
        for fault in ('tolerance','roots','k','y','stripe'):
            value=deepcopy(good)
            if fault=='tolerance':value['continuation']['joint_root_tolerance_reached']=False
            elif fault=='roots':value['continuation']['joint_root_candidates']=[{},{}]
            elif fault=='stripe':value['inputs']['stripe_seed']['source_stripe_run_id']='other'
            else:value['inputs']['accelerator_exit_source_receipt']['pair_identity']['target_drift_period_ratio' if fault=='k' else 'accelerator_y_anchor_mm']+=1
            with self.assertRaises(ValueError):terminal.validate_continuation_selection(value,self.point,'stripe')

    def test_comparison_preserves_named_samples_optional_scopes_and_frozen_contract_order(self):
        sample=dict(label='root',te1_coordinate=.125,particle_count=100,detector_hit_count=80,
            detector_tof_median_us=20.,detector_tof_mean_us=20.1,detector_tof_fwhm_us=.02,
            mass_resolution_t_over_2fwhm=500.,detector_dt_d_initial_z_us_per_mm=.001,
            peak_method_id='common_gaussian_kde_time_v2',peak_analysis_contract={'z':1,'a':2})
        source=self.stage('mr_workpoint_assessment',{},outputs={
            'diagnostic.json':dict(central_plane_focus_history={'target_return_crossing':{'status':'observed','crossing_index':3}}),
            'focus.json':dict(controlled_detector_focus={'status':'observed','scope':'explicit_pair'})})
        run=Path(source['path']).parent
        sample.update(diagnostic_path=str(run/'results/diagnostic.json'),focus_diagnostic_path=str(run/'results/focus.json'))
        candidate=dict(comparison={'samples':[dict(sample,label='baseline'),sample]},
            collection={'baseline':{'detection_rate':.7},'focused':{'detection_rate':.8}},
            detector_plane_focus={'status':'converged'},center_workpoint={'baseline':{'passed':False},'focused':{'passed':True},'satisfied':True})
        condition={'assessment_run_manifest':source['path']}
        with ExitStack() as held,patch.object(terminal,'enter_native_stage',side_effect=self.enter):
            packet=terminal._comparison(held,self.store,condition,candidate)
            self.assertEqual(packet['focused']['peak_contract_identity'],'{"z":1,"a":2}')
            self.assertEqual(packet['row']['detector_plane_focus']['te1_coordinate'],.125)
            self.assertTrue(packet['row']['center_gate']['satisfied'])
            from msplatform.analysis.mr_condition_comparison import project_detector_comparison
            projected=project_detector_comparison(packet['focused'])
            self.assertEqual(projected['mass_resolution_t_over_2fwhm'],500.)
            self.assertEqual(projected['detection_rate'],.8)
            self.assertEqual(projected['initial_z_time_slope']['measurement_basis'],'controlled_symmetric_initial_z_pair')
            self.assertEqual(projected['z0_target_return']['crossing_index'],3)
            self.assertIsNone(terminal._read_optional_diagnostic(held,self.store,str(self.root/'missing.json')))
            foreign=self.root/'diagnostic.json';foreign.write_text('{}')
            with self.assertRaises(ValueError):terminal._read_optional_diagnostic(held,self.store,str(foreign))

    def test_initial_pair_uses_current_prism_reader_and_unique_root_and_same_stripe(self):
        from msplatform.inputs.mr_condition_grid import MrConditionGridRequest
        from tests.contracts.test_mr_reusable_stripe import CONFIG
        model_bytes=CONFIG.read_bytes();model=json.loads(model_bytes)
        point=MrConditionPoint(model['nominal']['target_drift_period_ratio'],model['accelerator']['focus_y_anchor']['project_y_mm'])
        import hashlib
        digest=hashlib.sha256(model_bytes).hexdigest()
        coverage=self.stage('two_prism_segmented_voltage_branch_coverage',dict(schema_version=1,
            role='mrtof_two_prism_segmented_voltage_branch_coverage',scientific_status='coverage_complete',inputs={'contract_sha256':digest}),
            inputs={'physical_model':('mr_physical_model_v2.json',model_bytes)})
        coverage_summary=Path(coverage['path']).parent/'summary.json'
        stripe=self.stage('dual_stripe_fixed_grid_native_downstream_seed',{})
        for fault in (None,'roots','stripe'):
            summary=dict(schema_version=1,role='mrtof_two_prism_segmented_voltage_branch_continuation',scientific_status='continuation_complete',
                inputs={'contract_sha256':digest,'coverage_summary_sha256':file_record(coverage_summary)['sha256'],
                    'stripe_seed':{'source_stripe_run_id':'wrong' if fault=='stripe' else Path(stripe['path']).parent.name},
                    'accelerator_exit_source_receipt':{'pair_identity':{'target_drift_period_ratio':point.K,'accelerator_y_anchor_mm':point.accelerator_y}}},
                continuation={'joint_root_tolerance_reached':True,'joint_root_candidates':[{},{}] if fault=='roots' else [{}]})
            continuation=self.stage('two_prism_segmented_voltage_branch_continuation',summary,inputs={
                'physical_model':('mr_physical_model_v2.json',model_bytes),
                'parent_coverage_run_manifest':('parent_coverage_run_manifest.json',Path(coverage['path']).read_bytes()),
                'parent_coverage_summary':('parent_coverage_summary.json',coverage_summary.read_bytes())})
            mapping=self.root/'conditions.json';mapping.write_text(json.dumps(dict(schema_version=2,role='mr_condition_reuse_map',conditions=[
                dict(K=point.K,accelerator_y=point.accelerator_y,stripe_run_manifest=stripe,continuation_run_manifest=continuation)])))
            request=MrConditionGridRequest(self.root/'author.json',self.root/'context.json',self.root/'plan.json','20261203_010000',condition_reuse_map_path=mapping)
            @contextmanager
            def selected(*args):yield SimpleNamespace(stripe_run_id=Path(stripe['path']).parent.name,slow_energy_per_charge_v=5.)
            with patch.object(terminal,'enter_native_stage',side_effect=self.enter),patch.object(terminal,'hold_reusable_stripe',new=selected):
                if fault:
                    with self.assertRaisesRegex(ValueError,'unique selected'):
                        with terminal.hold_initial_reuse(self.store,request,[point]):pass
                else:
                    with terminal.hold_initial_reuse(self.store,request,[point]) as value:
                        self.assertEqual(value.conditions[(point.K,point.accelerator_y)].continuation_run_manifest,continuation)

    def test_provider_keeps_actual_positive_y_native_release_direction(self):
        from msplatform.applications.mr_condition_sources import _provider_physics
        accepted=dict(slow_energy_center_per_charge_v=5.,slow_energy_full_width_per_charge_v=1.,mass_th=100.,charge_e=1,
            angular_full_width_deg=0.,nominal_direction=[0,1,0],geometry={'shape':'cylinder','axis':'y','radius_mm':.5,'height_mm':1.,'center_mm':[0,0,0]})
        criteria={key:True for key in ('slow_energy_passed','axial_energy_passed','transverse_energy_passed','transverse_velocity_bias_passed')}
        receipt=dict(schema_version=1,role='orthogonal_accelerator_mrtof_runtime_receipt',status='published_standalone_response_bank',
            mrtof_projection=dict(accepted_release=accepted,required_source_y_offset_from_accelerator_axis_mm=.1,
                provider_exit_energy_acceptance=dict(passed=True,center_particle=criteria,cohort=criteria,
                    tolerances=dict(maximum_exit_transverse_energy_error_per_charge_v=0.,maximum_exit_transverse_velocity_bias_mm_per_us=0.))))
        entry=SimpleNamespace(release_slow_energy_per_charge_v=5.,required_source_y_offset_mm=.1)
        self.assertIs(_provider_physics(receipt,entry),accepted)
        for direction in ([1,0,0],[0,-1,0],[0,1,0.01]):
            changed=deepcopy(receipt);changed['mrtof_projection']['accepted_release']['nominal_direction']=direction
            with self.assertRaises(ValueError):_provider_physics(changed,entry)

    def test_initial_map_is_explicit_v2_exact_records_and_pair_scoped(self):
        provider_record=self.stage('component_focus_mr_handoff',{})
        provider=MrProviderReuse(self.point.K,provider_record,provider_record,5.,.1)
        path=self.root/'providers.json';path.write_text(json.dumps(dict(schema_version=2,role='mr_condition_provider_reuse_map',
            providers=[dict(K=provider.K,manifest=provider_record,runtime_receipt=provider_record,
                release_slow_energy_per_charge_v=5.,required_source_y_offset_mm=.1)])))
        request=SimpleNamespace(provider_reuse_map_path=path,condition_reuse_map_path=None)
        @contextmanager
        def selected(*args):yield provider
        with patch.object(terminal,'hold_provider',side_effect=selected) as hold:
            with terminal.hold_initial_reuse(self.store,request,[self.point]) as result:self.assertEqual(result.providers,(provider,))
            self.assertEqual(hold.call_count,1)
        for fault in ('old','duplicate','unrequested'):
            doc=json.loads(path.read_bytes())
            if fault=='old':doc['schema_version']=1
            elif fault=='duplicate':doc['providers']*=2
            else:doc['providers'][0]['K']+=1
            target=self.root/(fault+'.json');target.write_text(json.dumps(doc));request.provider_reuse_map_path=target
            with patch.object(terminal,'hold_provider',side_effect=selected):
                with self.assertRaises(ValueError):
                    with terminal.hold_initial_reuse(self.store,request,[self.point]):pass


if __name__=='__main__':unittest.main()
