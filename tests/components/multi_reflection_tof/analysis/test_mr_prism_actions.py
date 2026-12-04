"""Direct session actions for recorded prism mathematics; no Store or vendor launch."""
from __future__ import annotations
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from msplatform.applications import mr_prism_coverage as coverage
from msplatform.applications import mr_prism_continuation as continuation
from msplatform.io.manifest_records import file_record
from tests.components.multi_reflection_tof.analysis.test_mr_prism_records import CURRENT, LEGACY, prism_record_fixture

ROOT = Path(__file__).resolve().parents[4]


def inputs(root):
    root.mkdir()
    observation = root / 'accelerator_exit_observation.json'
    receipt = root / 'accelerator_exit_source_receipt.json'
    observation.write_bytes(b'{"original_state":[1,2,3,4,5,6]}\n')
    receipt.write_bytes(b'{"source_receipt":"unchanged"}\n')
    manifest = root / 'run_manifest.json'
    manifest.write_text(json.dumps(dict(schema_version=2,project='instrument_assembly',mode='oa_mr',
        status='success',outputs=[file_record(observation),file_record(receipt)])))
    stripe = root / 'stripe.json'; stripe.write_bytes(b'{"stripe":"unchanged"}\n')
    args = dict(ContractPath=str(CURRENT), FixedMirrorStripeRunManifest=str(stripe),
        AcceleratorExitRunManifest=str(manifest), AcceleratorComponentContractPath=str(stripe),
        AcceleratorGeometryProfileId='actual-profile', RunId='consumer', SobolSampleCount=2,
        LocalP1ValuesV=[-21.0,-20.0],LocalP2ValuesV=[-1.0,0.0],WorkerCount=1,
        RelativeTolerance=1e-8,AbsoluteTolerance=1e-10,MaximumStepMmPerSqrtV=0.25,
        EventSamplesPerStep=8,RootTimeToleranceMmPerSqrtV=1e-9,BoundaryRootToleranceMm=1e-8,
        MomentumToleranceSqrtV=1e-9,NormalEnergyToleranceV=1e-8,MaximumSteps=1000,
        StageAMaximumReducedTimeMmPerSqrtV=10.0,StageBMaximumReducedTimeMmPerSqrtV=40.0)
    return args


class Session:
    def __init__(self, root):
        self.artifact_run_dir=root; root.mkdir()
        for name in ('inputs','results','logs'):(root/name).mkdir()
        self.input_dir=root/'inputs';self.result_dir=root/'results';self.log_dir=root/'logs'
        self.run_config=root/'run_config.json';self.run_config.write_text('{"inputs":{"execution_request":"held"}}')
        self.context=SimpleNamespace(python_executable=Path(sys.executable))
        self.file_roles={};self.calls=[];self.fail=False;self.observer=None
    def declare_file(self,path,role):
        assert role in ('required_evidence','lightweight_optional')
        self.file_roles[str(path)]=role
        return path
    def add_input(self,key,record):
        doc=json.loads(self.run_config.read_bytes());doc['inputs'][key]=record
        self.run_config.write_text(json.dumps(doc))
    def run_process(self,operation,**kwargs):
        self.calls.append((operation,kwargs))
        if self.observer:self.observer(kwargs)
        if self.fail:raise RuntimeError('controlled numeric failure')
        kind='coverage' if operation=='coverage_action' else 'continuation'
        # A controlled process leaf proves coordinator wiring, never solver status.
        summary=dict(schema_version=1,role='inert_action_fixture',status=kind+'_complete',original=[1.0,None,-2.0])
        (self.artifact_run_dir/'summary.json').write_bytes(json.dumps(summary).encode())
        (self.result_dir/'accelerator_exit_transport_source.json').write_bytes(b'{"fixture":true}\n')


class PrismActionTests(unittest.TestCase):
    def test_coverage_direct_native_owner_and_frozen_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);args=inputs(root/'source');session=Session(root/'consumer')
            before={p:p.read_bytes() for p in (root/'source').iterdir()}
            result=coverage._coverage_action(session,arguments=args,limits={'test':1},source_records=[])
            self.assertEqual(result['summary']['original'],[1.0,None,-2.0])
            self.assertEqual((session.artifact_run_dir/'summary.json').read_bytes(),json.dumps({key:value for key,value in result['summary'].items() if key != 'scientific_status'}).encode())
            self.assertEqual(before,{p:p.read_bytes() for p in before})
            for name in ('accelerator_exit_observation','accelerator_exit_source_receipt'):
                self.assertEqual((session.input_dir/(name+'.json')).read_bytes(),(root/'source'/(name+'.json')).read_bytes())
            self.assertEqual(len(session.calls),1)
            operation,call=session.calls[0]
            self.assertEqual(operation,'coverage_action');self.assertEqual(call['stage'],'theory_compute')
            argv=call['arguments'];self.assertEqual(argv[:4],['-I','-B','-m',coverage.__name__])
            self.assertIn('--local-p1-values-v=-21.0,-20.0',argv)
            self.assertNotIn('-File',argv)
            config=json.loads(session.run_config.read_bytes())
            self.assertEqual(config['inputs']['execution_request'],'held')
            self.assertEqual(config['parameters']['transport_numerics']['maximum_steps'],1000)
            self.assertEqual(config['parameters']['stage_b_maximum_reduced_time_mm_per_sqrt_v'],40.0)
            frozen=[v for k,v in config['inputs'].items() if k.startswith('analytic_source_')]
            self.assertGreater(len(frozen),40)
            for record in frozen:
                self.assertEqual(Path(record['path']).read_bytes(),Path(record['source_path']).read_bytes())

    def test_real_sources_held_through_process_and_tamper_refuses(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);args=inputs(root/'source');session=Session(root/'consumer')
            observation=root/'source/accelerator_exit_observation.json'
            def during_process(_):
                with self.assertRaises(PermissionError):observation.write_bytes(b'tamper')
            if sys.platform=='win32':session.observer=during_process
            coverage._coverage_action(session,arguments=args,limits={},source_records=[])
            observation.write_bytes(b'tamper')
            other=Session(root/'other')
            with self.assertRaisesRegex(AssertionError,'byte count changed|SHA-256 changed'):
                coverage._coverage_action(other,arguments=args,limits={},source_records=[])
            self.assertFalse(other.calls)
            self.assertEqual(json.loads((other.artifact_run_dir/'summary.json').read_bytes())['failure_stage'],'verify_inputs')

    def test_current_model_bounds_and_parent_identity_refuse_before_launch(self):
        for mutation in ('legacy','mixed_authority','partial_bounds','failed_parent','duplicate_output','pending_terminal'):
            with self.subTest(mutation=mutation),tempfile.TemporaryDirectory() as directory:
                root=Path(directory);args=inputs(root/'source');session=Session(root/'consumer')
                if mutation=='legacy':args['ContractPath']=str(LEGACY)
                elif mutation=='mixed_authority':args['ExactKRunManifest']=args['FixedMirrorStripeRunManifest']
                elif mutation=='partial_bounds':args['P1MinimumV']=-1.
                elif mutation=='pending_terminal':(root/'source/.run_terminal_publication.json').write_text('{}')
                else:
                    path=Path(args['AcceleratorExitRunManifest']);doc=json.loads(path.read_bytes())
                    if mutation=='failed_parent':doc['status']='failed'
                    else:doc['outputs'].append(doc['outputs'][0])
                    path.write_text(json.dumps(doc))
                with self.assertRaises((ValueError,AssertionError)):
                    coverage._coverage_action(session,arguments=args,limits={},source_records=[])
                self.assertFalse(session.calls)

    def test_continuation_real_record_admission_and_direct_action(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);args=inputs(root/'source')
            fixture=prism_record_fixture(root/'coverage')
            manifest=json.loads(fixture['manifest'].read_bytes())
            config=json.loads((fixture['manifest'].parent/'run_config.json').read_bytes())
            for key in ('accelerator_exit_observation','accelerator_exit_source_receipt'):
                path=root/'source'/(key+'.json');manifest['inputs'][key]=file_record(path);config['inputs'][key]=str(path)
            (fixture['manifest'].parent/'run_config.json').write_text(json.dumps(config))
            manifest['run_config']=file_record(fixture['manifest'].parent/'run_config.json')
            fixture['manifest'].write_text(json.dumps(manifest))
            args['CoverageRunManifest']=str(fixture['manifest'])
            args.update({parameter:1 for parameter,_,_ in continuation._CONTINUATION_OPTIONS})
            selected=continuation._continuation_inputs(args)
            session=Session(root/'consumer')
            result=continuation._continuation_action(session,arguments=args,limits={},source_records=[])
            self.assertEqual(result['status'],'success')
            self.assertEqual(session.calls[0][1]['arguments'][:4],['-I','-B','-m',continuation.__name__])
            self.assertIn('--auto-select-initial-bracket',session.calls[0][1]['arguments'])
            self.assertEqual((session.input_dir/'parent_coverage_summary.json').read_bytes(),fixture['summary'].read_bytes())
            self.assertEqual(selected['physical_model'][0]['sha256'],file_record(CURRENT)['sha256'])
            args['InitialP1V']=0.0;other=Session(root/'other')
            with self.assertRaisesRegex(ValueError,'Explicit continuation'):
                continuation._continuation_action(other,arguments=args,limits={},source_records=[])
            self.assertFalse(other.calls)

    def test_explicit_bounds_and_same_branch_selection_keep_signed_values(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);args=inputs(root/'source')
            args.update(P1MinimumV=-21.0,P1MaximumV=-20.0,P2MinimumV=-1.0,P2MaximumV=0.0)
            session=Session(root/'coverage')
            coverage._coverage_action(session,arguments=args,limits={},source_records=[])
            config=json.loads(session.run_config.read_bytes())
            self.assertEqual(config['parameters']['requested_p1_bounds_v'],[-21.,-20.])
            self.assertEqual(config['parameters']['requested_p2_bounds_v'],[-1.,0.])
            selected=coverage._coverage_inputs(args)
            selected.pop('accelerator_component_contract')
            selected['parent_coverage_summary']=(file_record(session.artifact_run_dir/'summary.json'),'parent_coverage_summary.json')
            args.update({parameter:1 for parameter,_,_ in continuation._CONTINUATION_OPTIONS})
            args.update(ExpectedTopologySignatureSha256='A'*64,InitialP1V=-20.5,InitialP2LowerV=-1.,InitialP2UpperV=0.)
            other=Session(root/'continuation')
            with patch.object(continuation,'_continuation_inputs',return_value=selected):
                continuation._continuation_action(other,arguments=args,limits={},source_records=[])
            config=json.loads(other.run_config.read_bytes())
            self.assertEqual(config['parameters']['initial_bracket_v'],{'p1':-20.5,'p2':[-1.,0.]})
            self.assertEqual(config['parameters']['expected_topology_signature_sha256'],'a'*64)
            self.assertNotIn('--auto-select-initial-bracket',other.calls[0][1]['arguments'])
            immutable={r['path'] for r in other.calls[0][1]['immutable_input_records']}
            self.assertIn(str(other.input_dir/'mr_physical_model_v2.json'),immutable)

    def test_old_shells_absent_and_actions_select_the_existing_owner(self):
        for kind in ('coverage','continuation'):
            self.assertFalse((ROOT/'src/msplatform/workflows/resources'/f'two_prism_segmented_{kind}_action.ps1').exists())
        for app in (coverage,continuation):
            source=Path(app.__file__).read_text(encoding='utf-8-sig')
            self.assertNotIn("files('msplatform.workflows')",source)
            self.assertNotIn('transport.action',source)

    def test_process_failure_keeps_original_failure_stage_and_frozen_inputs(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);args=inputs(root/'source');session=Session(root/'consumer');session.fail=True
            with self.assertRaisesRegex(RuntimeError,'controlled numeric failure') as caught:
                coverage._coverage_action(session,arguments=args,limits={},source_records=[])
            summary=json.loads((session.artifact_run_dir/'summary.json').read_bytes())
            self.assertEqual(summary['failure_stage'],'segmented_transport_coverage')
            self.assertEqual(summary['status'],'failed')
            self.assertTrue(caught.exception.failure_output_paths)
            self.assertTrue((session.input_dir/'accelerator_exit_observation.json').is_file())

    def test_store_scope_and_run_id_refuse_before_registration(self):
        for app,name in ((coverage,'execute_coverage'),(continuation,'execute_continuation')):
            call=getattr(app,name);store=object()
            kwargs=dict(artifact_store=store,run_id='consumer',arguments={'RunId':'consumer'},policy={},retention={},limits={},committed_new_bytes=1)
            with patch('msplatform.execution.owner.current_managed_native_store',return_value=None),patch('msplatform.execution.owner.run_managed_stage') as managed:
                with self.assertRaisesRegex(ValueError,'active condition Store'):call(None,**kwargs)
                managed.assert_not_called()
            with patch('msplatform.execution.owner.current_managed_native_store',return_value={'store':store}),patch('msplatform.execution.owner.run_managed_stage') as managed:
                kwargs['arguments']={'RunId':'foreign'}
                with self.assertRaisesRegex(ValueError,'RunId differs'):call(None,**kwargs)
                managed.assert_not_called()

    def test_offcheckout_isolated_actual_admission_and_stale_record_negative(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);args=inputs(root/'source');request=root/'request.json';request.write_text(json.dumps(args))
            code="import sys,json;from pathlib import Path;sys.path.insert(0,sys.argv[1]);from msplatform.applications.mr_prism_coverage import _coverage_inputs;print(json.dumps(_coverage_inputs(json.loads(Path(sys.argv[2]).read_bytes()))))"
            command=[sys.executable,'-I','-B','-c',code,str(ROOT/'src'),str(request)]
            positive=subprocess.run(command,cwd=root,capture_output=True,text=True,timeout=30)
            self.assertEqual(positive.returncode,0,positive.stderr)
            self.assertIn('physical_model',json.loads(positive.stdout))
            (root/'source/accelerator_exit_observation.json').write_bytes(b'stale')
            negative=subprocess.run(command,cwd=root,capture_output=True,text=True,timeout=30)
            self.assertNotEqual(negative.returncode,0)
            self.assertIn('byte count changed',negative.stderr)


if __name__=='__main__':unittest.main()
