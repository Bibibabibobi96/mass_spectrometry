"""Measured prism report publication and exact selected-source admission only."""
from __future__ import annotations
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.applications import mr_prism_model as application
from msplatform.execution.owner import standalone_native_store
from msplatform.io.manifest_records import file_record
from msplatform.results.mr_prism_model import read_prism_model
from msplatform.storage import ArtifactStore

ROOT=Path(__file__).resolve().parents[4]


def fixture(root):
    root.mkdir()
    sources={}
    for key in ('baseline_manifest','p1_child_manifest','p2_child_manifest'):
        path=root/(key+'.json')
        path.write_text(json.dumps(dict(schema_version=2,run_id=key,project='instrument_assembly',mode='oa_mr',status='success')))
        sources[key]=file_record(path,'required_evidence')
    contract=root/'contract.json';contract.write_text('{"measured_tolerance":0.125}')
    decision=root/'decision.json'
    document=dict(schema_version=1,role='mrtof_prism_preclosure_decision',status='proposed',
        anchor_manifest=sources['baseline_manifest']['path'],stage_only=True,full_workpoint_qualified=False,
        physical_jacobian_rows=[[1.0,2.0],[-3.0,4.0]],finite_difference_steps_v=[.25,-.5],
        measured_model_sources=sources)
    decision.write_text(json.dumps(document,indent=3)+'\n')
    return dict(RunId='20261203_010000__analysis__python__prism-model',DecisionPath=str(decision),
        BaselineManifest=sources['baseline_manifest']['path'],Prism1ChildManifest=sources['p1_child_manifest']['path'],
        Prism2ChildManifest=sources['p2_child_manifest']['path'],WorkpointContractPath=str(contract),
        ControllerSourcePath=str(ROOT/'src/msplatform/applications/mr_workpoint_observation.py'),
        ControllerStateSourcePath=str(ROOT/'src/msplatform/components/multi_reflection_tof/workpoint_controller_state.py'),
        ControllerTransportSourcePath=str(ROOT/'src/msplatform/applications/mr_workpoint_control.py'))


def context(root):
    from tests.contracts.test_execution_runtime import NormalOwnerTests
    helper=NormalOwnerTests();ctx=helper._context(root)
    policy=root/'capacity.json';policy.write_text(json.dumps(helper._policy()))
    return replace(ctx,capacity_policy_path=policy),file_record(policy,'required_evidence')


def call(ctx,store,args,policy):
    return application.execute_model(ctx,artifact_store=store,run_id=args['RunId'],arguments=args,
        policy=policy,retention={'policy_version':1,'class':'compact'},limits={},committed_new_bytes=2*1024**2)


class PrismModelTests(unittest.TestCase):
    def test_existing_store_publishes_exact_decision_bytes_without_process(self):
        from msplatform.execution.manifest_verification import verify_run_manifest
        from msplatform.adapters.simion.native_completion import retention_api
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);args=fixture(root/'sources');ctx,policy=context(root);store=ArtifactStore(root/'store')
            original=Path(args['DecisionPath']).read_bytes()
            with standalone_native_store(store,task_key='prism-report-parent',budget=8*1024**2) as scope,patch('msplatform.execution.run_session.RunSession.run_process',side_effect=AssertionError('report must not start a process')):
                published=call(ctx,store,args,policy)
                work=store.root/store.run_status(scope['parent_run_id'])['work_path'];(work/'result.json').write_text(json.dumps(published))
            manifest=Path(published['manifest']['path']);run=manifest.parent
            self.assertEqual((run/'results/prism_preclosure_decision.json').read_bytes(),original)
            decoded,anchor=read_prism_model(manifest,json.loads(Path(args['WorkpointContractPath']).read_bytes()))
            self.assertEqual(decoded,json.loads(original));self.assertEqual(anchor,Path(args['BaselineManifest']))
            verify_run_manifest(manifest,retention_api=retention_api)
            document=json.loads(manifest.read_bytes())
            self.assertEqual(document['mode'],'prism_preclosure_analysis')
            self.assertEqual(document['inputs']['p1_child_manifest']['path'],args['Prism1ChildManifest'])
            self.assertEqual(document['inputs']['p2_child_manifest']['path'],args['Prism2ChildManifest'])
            self.assertFalse(json.loads((run/'summary.json').read_bytes())['full_workpoint_qualified'])
            self.assertEqual(Path(args['DecisionPath']).read_bytes(),original)

    def test_wrong_anchor_swapped_sha_and_absent_fresh_sources_reject_before_registration(self):
        for fault in ('anchor','swapped','foreign','sha','absent','missing_file','transported','failed_column'):
            with self.subTest(fault=fault),tempfile.TemporaryDirectory() as directory:
                root=Path(directory);args=fixture(root/'sources');path=Path(args['DecisionPath']);document=json.loads(path.read_bytes())
                if fault=='anchor':document['anchor_manifest']=args['Prism1ChildManifest']
                elif fault=='swapped':args['Prism1ChildManifest'],args['Prism2ChildManifest']=args['Prism2ChildManifest'],args['Prism1ChildManifest']
                elif fault=='foreign':
                    foreign=root/'foreign.json';foreign.write_text(json.dumps(dict(schema_version=2,run_id='foreign',project='instrument_assembly',mode='oa_mr',status='success')))
                    args['Prism1ChildManifest']=str(foreign)
                elif fault=='missing_file':Path(args['Prism1ChildManifest']).unlink()
                elif fault=='sha':document['measured_model_sources']['p1_child_manifest']['sha256']='0'*64
                elif fault=='absent':document.pop('measured_model_sources')
                elif fault=='transported':document['model_representation']='transported_local_approximation'
                else:
                    column=Path(args['Prism1ChildManifest']);source=json.loads(column.read_bytes());source['status']='failed';column.write_text(json.dumps(source))
                    document['measured_model_sources']['p1_child_manifest']=file_record(column,'required_evidence')
                path.write_text(json.dumps(document));before=path.read_bytes();store=object()
                with patch.object(application,'current_managed_native_store',return_value={'store':store}),patch.object(application,'run_managed_stage') as owner:
                    with self.assertRaises((ValueError,AssertionError,FileNotFoundError)):
                        call(None,store,args,{})
                    owner.assert_not_called()
                self.assertEqual(path.read_bytes(),before)

    def test_no_scope_and_foreign_run_cannot_publish(self):
        with patch.object(application,'current_managed_native_store',return_value=None),patch.object(application,'run_managed_stage') as owner:
            with self.assertRaisesRegex(ValueError,'parent Store scope'):call(None,object(),{'RunId':'20261203_010000__analysis__python__prism-model'}, {})
            owner.assert_not_called()

    def test_original_ready_model_survives_downstream_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);args=fixture(root/'sources');ctx,policy=context(root);store=ArtifactStore(root/'store')
            original=Path(args['DecisionPath']).read_bytes();published=None
            with self.assertRaisesRegex(RuntimeError,'later flight refused'):
                with standalone_native_store(store,task_key='prism-report-parent-fails',budget=8*1024**2) as scope:
                    published=call(ctx,store,args,policy)
                    raise RuntimeError('later flight refused')
            self.assertEqual(store.run_status(scope['parent_run_id'])['execution_status'],'failed')
            manifest=Path(published['manifest']['path']);decision=manifest.parent/'results/prism_preclosure_decision.json'
            self.assertEqual(decision.read_bytes(),original)
            read_prism_model(manifest,json.loads(Path(args['WorkpointContractPath']).read_bytes()))
            with store._db() as db:asset=db.execute('SELECT asset_id FROM native_run_ids WHERE run_id=?',(args['RunId'],)).fetchone()[0]
            self.assertEqual(store.asset_status(asset)['state'],'ready')

    def test_actual_measured_decision_producer_binds_held_three_source_records(self):
        import msplatform.applications.mr_workpoint_observation as controller
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);args=fixture(root/'sources');output=root/'measured.json'
            proposed=json.loads(Path(args['DecisionPath']).read_bytes());proposed.pop('measured_model_sources')
            proposed['stage_observation_available']=False
            argv=['controller','--control-stage','prism_preclosure','--child-manifest',args['BaselineManifest'],
                '--p1-child-manifest',args['Prism1ChildManifest'],'--p2-child-manifest',args['Prism2ChildManifest'],
                '--contract',args['WorkpointContractPath'],'--output',str(output)]
            def measured(*a,**kw):
                if __import__('os').name=='nt':
                    with self.assertRaises(PermissionError):Path(args['Prism1ChildManifest']).write_bytes(b'tamper')
                return proposed
            trial={'observation':{},'materialization':{}}
            with patch('sys.argv',argv),patch.object(controller,'read_stage_observation',return_value=trial),patch.object(controller,'resolve_numerics',return_value={}),patch.object(controller,'_profile',return_value=({},{})),patch.object(controller,'_factor',return_value=.5),patch.object(controller,'decide_preclosure_stage',side_effect=measured):
                self.assertEqual(controller.preclose_observations(),0)
            actual=json.loads(output.read_bytes())['measured_model_sources']
            for key,parameter in (('baseline_manifest','BaselineManifest'),('p1_child_manifest','Prism1ChildManifest'),('p2_child_manifest','Prism2ChildManifest')):
                self.assertEqual(actual[key],file_record(Path(args[parameter]),'required_evidence'))


if __name__=='__main__':unittest.main()
