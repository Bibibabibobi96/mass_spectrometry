"""Focused MR resume metadata/lineage admission; no solver or job dispatch."""
from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from msplatform.applications import mr_condition_resume as admission
from msplatform.applications import mr_condition_sources as sources
from msplatform.components.multi_reflection_tof.condition_grid import MrConditionPoint
from msplatform.io.manifest_records import file_record, verify_record
from msplatform.results import mr_workpoint_checkpoint as checkpoint
from msplatform.storage import ArtifactStore


def _software_stage(context, store, name, mode, *, inputs=None, summary=None, outputs=None, ready=True, project='multi_reflection_tof'):
    """Real registered/observed software frame, never solver/science evidence."""
    from functools import partial
    from msplatform.execution.owner import run_managed_stage
    from msplatform.execution.completion import no_particle_batch_completion_api
    from msplatform.execution.powershell_action import result
    def action(session):
        for key,(filename,value) in (inputs or {}).items():
            target=session.declare_file(session.input_dir/filename,'required_evidence')
            if key=='condition_workpoint_handoff':
                value=dict(value,conditionContract=str(session.canonical_path(session.input_dir/'contract.json')))
            if isinstance(value,bytes):target.write_bytes(value)
            else:target.write_text(json.dumps(value),encoding='utf-8')
            session.add_input(key,file_record(target,'required_evidence'))
        for filename,value in (outputs or {}).items():
            target=session.declare_file(session.result_dir/filename,'required_evidence')
            target.write_text(json.dumps(value),encoding='utf-8')
        if ready:
            session.run_process('software_receipt',executable=context.python_executable,
                arguments=['-c','pass'],role='GATE',stage='mr_native_condition',limits={})
        document=dict(summary or {},controlled_software_fixture=True)
        target=session.declare_file(session.artifact_run_dir/'summary.json','required_evidence')
        target.write_text(json.dumps(document),encoding='utf-8')
        return result(session,document,'success' if ready else 'interrupted')
    published=run_managed_stage(context,artifact_store=store,
        descriptor=dict(project=project,mode=mode,software=['Python 3.11']),
        run_id='20261203_010000__analysis__python__'+name,payload={'controlled_software_fixture':True},
        committed_new_bytes=2*1024**2,commitment_inputs=[file_record(Path(__file__),'required_evidence')],
        retention={'policy_version':1,'class':'compact'},expected_operation_ids=('software_receipt',) if ready else (),
        operation_dependencies={},action=partial(action),action_record=file_record(Path(__file__),'required_evidence'),
        use_short_execution_path=True,completion_api=no_particle_batch_completion_api)
    return published['manifest']


def _condition_stage(ctx,store,name,point,model,handoff,parent):
    return _software_stage(ctx,store,name,'mr_condition',ready=False,
        inputs={'condition':('condition.json',dict(schema_version=1,role='mr_condition_input',K=point.K,accelerator_y=point.accelerator_y)),
            'condition_contract':('contract.json',model),'condition_workpoint_handoff':('handoff.json',handoff)},
        summary={'schema_version':1,'role':'mr_condition_summary',
            'scientific_status':'interrupted','workpoint_manifest':parent})


class ConditionResumeTests(unittest.TestCase):
    def test_powershell_all_outputs_exclude_bound_inputs_not_outputs_inside_inputs_dir(self):
        from msplatform.execution.powershell_action import declare_files

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'inputs').mkdir()
            request = root / 'inputs/execution_request.json'
            samples = root / 'inputs/field_samples.h5'
            config = root / 'run_config.json'
            for path in (request, samples):
                path.write_bytes(b'file')
            config.write_text(json.dumps({'inputs': {'execution_request': str(request)}}), encoding='utf-8')
            roles = {}
            session = SimpleNamespace(artifact_run_dir=root, run_config=config, file_roles=roles,
                canonical_path=lambda path: Path(path).resolve(), declare_file=lambda path, role: roles.update({str(path): role}))
            outputs = declare_files(session, include_all=True)
            self.assertNotIn(request, outputs)
            self.assertIn(samples, outputs)
            self.assertIn(str(request), roles)

    def test_absent_previous_manifest_has_no_store_or_execution_effect(self):
        point=MrConditionPoint(25.5,-55.)
        with patch.object(admission,'_hold_stage') as source:
            with admission.hold_resume(None,point,{'K':point.K,'accelerator_y':point.accelerator_y}) as value:
                self.assertIsNone(value)
            source.assert_not_called()

    def test_unregistered_or_foreign_manifest_never_becomes_stopped_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);store=ArtifactStore(root/'store');point=MrConditionPoint(25.5,-55.)
            for path in (root/'archive/run_manifest.json',store.root/'assets/native_stage/ab/unknown/runs/old/run_manifest.json'):
                path.parent.mkdir(parents=True);path.write_text('{}')
                row=dict(K=point.K,accelerator_y=point.accelerator_y,run_manifest=file_record(path,'required_evidence'))
                with patch.object(sources,'guard_stopped_store_evidence') as stopped,patch.object(sources,'guard_ready_store_evidence') as ready:
                    with self.assertRaisesRegex(ValueError,'same-Store|registered'):
                        with admission.hold_resume(store,point,row):pass
                    stopped.assert_not_called();ready.assert_not_called()
                self.assertEqual(path.read_bytes(),b'{}')

    def test_old_wire_is_rejected_even_after_an_injected_legacy_guard(self):
        # This is deliberately an injected old-format metadata frame, not a
        # native/stopped proof. The current policy must still refuse it.
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);asset=root/'assets/native_stage/ab/a';run=asset/'runs/condition';(run/'inputs').mkdir(parents=True);(run/'results').mkdir()
            config=run/'run_config.json';config.write_text(json.dumps(dict(schema_version=2,run_id='condition',project='multi_reflection_tof',mode='mr_condition')))
            request=run/'inputs/execution_request.json';request.write_text(json.dumps(dict(schema_version=1,role='run_artifact_workflow_request',package={},prepared={})))
            completion=run/'results/execution_completion.json';completion.write_text(json.dumps(dict(schema_version=1,role='run_artifact_workflow_completion',package={})))
            summary=run/'summary.json';summary.write_text('{}')
            manifest=run/'run_manifest.json';manifest.write_text(json.dumps(dict(schema_version=2,role='simulation_run_manifest',run_id='condition',project='multi_reflection_tof',mode='mr_condition',status='interrupted',run_config=file_record(config),inputs={'execution_request':file_record(request)},outputs=[file_record(completion),file_record(summary)])))
            store=SimpleNamespace(root=root,native_run_status=lambda _:dict(path=asset,state='failed'))
            @contextmanager
            def injected(_,record):
                document=json.loads(Path(record['path']).read_bytes())
                def hold(records,**kwargs):
                    for item in records:verify_record('injected metadata',item)
                yield document,hold
            with patch.object(sources,'guard_stopped_store_evidence',new=injected),ExitStack() as stack:
                with self.assertRaisesRegex(ValueError,'Historical checkpoint wire'):
                    admission._hold_stage(stack,store,file_record(manifest),mode='mr_condition')

    def test_handoff_identity_comes_from_registered_immutable_catalogue_not_new_hash(self):
        with tempfile.TemporaryDirectory() as directory:
            store=ArtifactStore(Path(directory)/'store')
            with store.inplace_asset('native_stage','resume-seal-fixture',run_id='stripe') as (_,asset,_,seal):
                path=asset/'runs/stripe/run_manifest.json';path.parent.mkdir(parents=True)
                path.write_bytes(b'{"controlled_software_fixture":true}')
                original=file_record(path,'required_evidence');original['sha256']=original['sha256'].lower();seal()
            self.assertEqual(admission._catalog_manifest_record(store,str(path)),original)
            # A handoff cannot choose an unsealed nearby replacement or another
            # Store, even if its JSON bytes happen to match.
            foreign=Path(directory)/'foreign/runs/stripe/run_manifest.json'
            foreign.parent.mkdir(parents=True);foreign.write_bytes(path.read_bytes())
            with self.assertRaisesRegex(ValueError,'same-Store'):
                admission._catalog_manifest_record(store,str(foreign))
            extra=asset/'runs/extra/run_manifest.json';extra.parent.mkdir(parents=True);extra.write_bytes(path.read_bytes())
            with self.assertRaisesRegex(ValueError,'same-Store'):
                admission._catalog_manifest_record(store,str(extra))
            # Do not silently bless changed bytes by computing a replacement FR.
            path.write_bytes(b'{"tampered":true}')
            selected=admission._catalog_manifest_record(store,str(path))
            self.assertEqual(selected,original)
            with self.assertRaises(ValueError):
                with sources.guard_ready_store_evidence(store,selected):pass
            self.assertNotEqual(selected['sha256'],file_record(path)['sha256'])

    def test_current_registered_stopped_chain_retains_latest_success_and_rejects_broken_causality(self):
        from msplatform.execution.owner import standalone_native_store
        from tests.components.multi_reflection_tof.analysis.test_mr_prism_model import context
        from msplatform.applications import mr_condition_terminal
        # The real observed fixture owns a private host ledger, not the gate's
        # inherited grant. The native process bridge likewise starts a fresh grant.
        inherited_lease = {
            'MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN': '',
            'MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID': '',
            'MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE': '',
        }
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, inherited_lease):
            root=Path(directory);ctx,_=context(root);store=ArtifactStore(root/'store')
            model_path=Path(__file__).resolve().parents[4]/'src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json'
            model=json.loads(model_path.read_bytes())
            point=MrConditionPoint(model['nominal']['target_drift_period_ratio'],model['accelerator']['focus_y_anchor']['project_y_mm'])
            model_sha=file_record(model_path)['sha256']
            with standalone_native_store(store,task_key='resume-software-fixture',budget=32*1024**2) as scope:
                audit=_software_stage(ctx,store,'resume-audit','downstream_fixed_grid_workpoint',
                    inputs={'contract.json':('contract.json',model)},summary={'target_drift_period_ratio':point.K})
                child=_software_stage(ctx,store,'resume-child','oa_mr',project='instrument_assembly')
                tail=_software_stage(ctx,store,'resume-stopped-tail','oa_mr',ready=False,project='instrument_assembly')
                stripe=_software_stage(ctx,store,'resume-stripe','dual_stripe_fixed_grid_native_downstream_seed')
                # Build current Prism records through real RunSession/manifest.
                coverage=_software_stage(ctx,store,'resume-coverage','two_prism_segmented_voltage_branch_coverage',
                    inputs={'physical_model':('mr_physical_model_v2.json',model_path.read_bytes())},
                    summary={'schema_version':1,'role':'mrtof_two_prism_segmented_voltage_branch_coverage',
                        'scientific_status':'coverage_complete','inputs':{'contract_sha256':model_sha}})
                coverage_doc=json.loads(Path(coverage['path']).read_bytes())
                coverage_summary=next(record for record in coverage_doc['outputs'] if Path(record['path']).name=='summary.json')
                continuation=_software_stage(ctx,store,'resume-continuation','two_prism_segmented_voltage_branch_continuation',
                    inputs={'physical_model':('mr_physical_model_v2.json',model_path.read_bytes()),
                        'parent_coverage_run_manifest':('parent_coverage_run_manifest.json',Path(coverage['path']).read_bytes()),
                        'parent_coverage_summary':('parent_coverage_summary.json',Path(coverage_summary['path']).read_bytes())},
                    summary={'schema_version':1,'role':'mrtof_two_prism_segmented_voltage_branch_continuation',
                        'scientific_status':'continuation_complete','continuation':{'joint_root_tolerance_reached':True,'joint_root_candidates':[{'controlled_software_fixture':True}]},'inputs':{'contract_sha256':model_sha,
                            'coverage_summary_sha256':coverage_summary['sha256'],
                            'stripe_seed':{'source_stripe_run_id':Path(stripe['path']).parent.name},
                            'accelerator_exit_source_receipt':{'pair_identity':{'target_drift_period_ratio':point.K,'accelerator_y_anchor_mm':point.accelerator_y}}}})
                original={Path(record['path']):Path(record['path']).read_bytes() for record in (audit,child,tail,stripe,coverage,continuation)}
                for fault in (None,'causality','root'):
                    root_record=child if fault=='root' else audit
                    lineage={'schema_version':1,'role':'mrtof_downstream_workpoint_iteration_lineage',
                        'root_workpoint_manifest':{key:root_record[key] for key in ('path','bytes','sha256')},
                        'children':[dict(iteration=1,run_id=Path(child['path']).parent.name,
                            child_manifest=child['path'],child_manifest_sha256=child['sha256'],
                            parent_manifest=child['path'] if fault=='causality' else audit['path']),
                            dict(iteration=2,run_id=Path(tail['path']).parent.name,
                                child_manifest=tail['path'],child_manifest_sha256=tail['sha256'],parent_manifest=child['path'])]}
                    suffix=fault or 'valid'
                    parent=_software_stage(ctx,store,'resume-parent-'+suffix,'downstream_fixed_grid_workpoint_iteration',ready=False,
                        inputs={'contract':('contract.json',model)},outputs={'iteration_lineage.json':lineage},
                        summary={'schema_version':1,'role':'mrtof_downstream_workpoint_iteration_summary',
                            'scientific_status':'checkpoint','resume_requires_new_run_id':True,'external_interruption':True})
                    # Handoff strings deliberately have no separate condition
                    # manifest input alias: catalogue B supplies original seals.
                    parent_dir=str(Path(parent['path']).parent)
                    handoff={'schema_version':1,'role':'mrtof_native_condition_workpoint_handoff',
                        'workpoint_arguments':{'RunId':Path(parent_dir).name},'workpoint_manifest':parent,
                        'workpoint_run_directory':parent_dir,'stripeManifest':stripe['path'],
                        'continuationManifest':continuation['path'],'conditionContract':'PLACEHOLDER'}
                    # The condition contract path is fixed before the actor
                    # writes handoff using its actual declared sibling path.
                    condition=_condition_stage(ctx,store,'resume-condition-'+suffix,point,model,handoff,parent)
                    row=dict(K=point.K,accelerator_y=point.accelerator_y,run_manifest=condition)
                    @contextmanager
                    def selected_stripe(*args):
                        yield SimpleNamespace(stripe_run_id=Path(stripe['path']).parent.name)
                    with patch.object(mr_condition_terminal,'hold_reusable_stripe',new=selected_stripe):
                        if fault:
                            with self.assertRaisesRegex(ValueError,'continuous|trial-root'):
                                with admission.hold_resume(store,point,row):pass
                        else:
                            with admission.hold_resume(store,point,row) as selected:
                                self.assertEqual(selected.initial_workpoint_manifest['path'],audit['path'])
                                self.assertEqual(selected.successful_child_manifest['path'],child['path'])
                                self.assertEqual(selected.stripe_run_manifest['sha256'].upper(),stripe['sha256'].upper())
                self.assertEqual(original,{path:path.read_bytes() for path in original})
                # This fixture contains intentionally stopped checkpoints; its
                # real outer task therefore ends interrupted, never publishes
                # failed checkpoint assets as ready dependencies.
                scope['reported_status']='interrupted'
                work=store.root/store.run_status(scope['parent_run_id'])['work_path'];(work/'result.json').write_text('{}')

    def test_existing_checkpoint_has_one_shared_reader_and_exact_lineage_checks(self):
        from msplatform.applications import mr_workpoint_recovery as old
        self.assertIs(old._load,checkpoint.load_checkpoint_object)
        self.assertIs(old._sha,checkpoint.checkpoint_sha256)
        self.assertIs(old._manifest_output,checkpoint.manifest_output)
        self.assertIs(old._child_manifest_ok,checkpoint.require_successful_child)
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);children=[]
            for index in (1,2):
                path=root/f'child-{index}.json';path.write_text(json.dumps(dict(run_id=f'child-{index}')))
                children.append(dict(iteration=index,run_id=f'child-{index}',child_manifest=str(path),child_manifest_sha256=file_record(path)['sha256']))
            original={Path(entry['child_manifest']):Path(entry['child_manifest']).read_bytes() for entry in children}
            parsed=checkpoint.read_lineage_entries({'children':children},completed=1)
            self.assertEqual(set(parsed.manifests),{1});self.assertEqual(parsed.ignored_trailing_iterations,[2])
            gap=[dict(children[0]),dict(children[1],iteration=3)]
            with self.assertRaisesRegex(ValueError,'not continuous'):checkpoint.read_lineage_entries({'children':gap})
            wrong=[dict(children[0]),dict(children[1],child_manifest_sha256='0'*64)]
            with self.assertRaisesRegex(ValueError,'identity differs'):checkpoint.read_lineage_entries({'children':wrong})
            self.assertEqual(original,{path:path.read_bytes() for path in original})


if __name__=='__main__':unittest.main()
