"""Real ordinary Store seals with explicit software-only publication fixtures."""
import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from msplatform.applications import mr_condition_sources as sources
from msplatform.applications.mr_condition_grid import MrProviderReuse
from msplatform.components.multi_reflection_tof.condition_grid import MrConditionPoint
from msplatform.io.manifest_records import file_record
from msplatform.storage import ArtifactStore


class MrConditionSourcesTests(unittest.TestCase):
    def setUp(self):
        forbidden=patch('msplatform.execution.run_session.RunSession.run_process',side_effect=AssertionError('software Store fixtures only'))
        forbidden.start();self.addCleanup(forbidden.stop)

    def store(self,path):
        return ArtifactStore(path,safety_bytes=0,high_water_bytes=100000000,low_water_bytes=80000000)

    def stage(self,store,*,project='multi_reflection_tof',mode='mr_condition_grid',outputs=None,
              request_change=None, completion_change=None, source_inputs=None,status='success',summary_extra=None,producer=None):
        import uuid
        run_id='software-'+uuid.uuid4().hex
        with store.inplace_asset('native_stage','software-fixture:'+run_id,run_id=run_id) as (_,asset,_,seal):
            run=asset/'runs'/run_id;(run/'inputs').mkdir(parents=True);(run/'results').mkdir()
            inputs={}
            for name,path in (source_inputs or {}).items():
                copied=(run/'inputs/handoff_sources'/(str(len(inputs))+'_'+path.name) if name.startswith('handoff_source_')
                        else run/'inputs'/('source_'+str(len(inputs))+'.txt'))
                copied.parent.mkdir(parents=True,exist_ok=True);copied.write_bytes(path.read_bytes())
                inputs[name]=file_record(copied,'required_evidence')
            entry=sources if producer is None else producer
            original=file_record(Path(entry.__file__).resolve(),'required_evidence')
            action=run/'inputs/action.py';action.write_bytes(Path(original['path']).read_bytes())
            frozen=file_record(action,'required_evidence');inputs['owner_authority_0']=frozen
            request_path=run/'inputs/execution_request.json';config_path=run/'run_config.json'
            request=dict(schema_version=2,role='managed_stage_request',stage=dict(project=project,mode=mode,run_id=run_id),
                action=dict(owner_kind='managed_action',entrypoint=frozen,source_entrypoint=original),
                expected_operation_ids=[],paths=dict(artifact_root=str(store.root)))
            if request_change is not None: request_change(request)
            request_path.write_text(json.dumps(request));inputs['execution_request']=file_record(request_path,'required_evidence')
            config=dict(schema_version=2,project=project,mode=mode,run_id=run_id,inputs=dict(execution_request=str(request_path)))
            config_path.write_text(json.dumps(config))
            actual=[]
            for relative,value in (outputs or {}).items():
                path=run/relative;path.parent.mkdir(parents=True,exist_ok=True);path.write_text(json.dumps(value))
                actual.append(file_record(path,'required_evidence'))
            summary=dict(status=status,run_id=run_id,writers_stopped=True,**(summary_extra or {}))
            if 'runtime_receipt_relative' in summary:
                relative=summary.pop('runtime_receipt_relative');summary['runtime_receipt']=next(r for r in actual if Path(r['path'])==run/relative)
            summary_path=run/'summary.json';summary_path.write_text(json.dumps(summary))
            failure = None if status == 'success' else dict(type='RuntimeError', message='software stop', notes=[])
            completion=dict(schema_version=2,role='managed_stage_completion',status=status,project=project,run_id=run_id,runtime={},
                execution_request=inputs['execution_request'],run_config=file_record(config_path,'required_evidence'),
                writer_completion=dict(operations=[],resource_releases=[]),exception=failure)
            if completion_change is not None: completion_change(completion)
            completion_path=run/'results/execution_completion.json';completion_path.write_text(json.dumps(completion))
            manifest=dict(schema_version=2,role='simulation_run_manifest',status=status,project=project,mode=mode,run_id=run_id,
                inputs=inputs,run_config=completion['run_config'],outputs=[*actual,file_record(summary_path,'required_evidence'),file_record(completion_path,'required_evidence')])
            path=run/'run_manifest.json';path.write_text(json.dumps(manifest))
            seal(failure_reason=None if failure is None else json.dumps(failure, sort_keys=True))
        return file_record(path,'required_evidence'),{Path(r['path']).relative_to(run).as_posix():r for r in actual}

    def test_scientific_guard_cannot_admit_native_or_historical_claims(self):
        from msplatform.execution.native_source_guard import guard_scientific_store_evidence, guard_ready_store_evidence
        with tempfile.TemporaryDirectory() as temporary:
            store = self.store(Path(temporary)/'store')
            record, _ = self.stage(store)
            with guard_scientific_store_evidence(store, record) as (manifest, hold):
                self.assertEqual(manifest['status'], 'success')
                hold(manifest['outputs'], outputs_only=True)
            with self.assertRaisesRegex(ValueError, 'observed native operation'):
                with guard_ready_store_evidence(store, record): pass
            for change in (
                lambda value: value.update(expected_operation_ids=['unobserved']),
                lambda value: value['paths'].update(artifact_root=str(Path(temporary)/'other')),
                lambda value: value.update(schema_version=1),
            ):
                record, _ = self.stage(store, request_change=change)
                with self.assertRaises(ValueError):
                    with guard_scientific_store_evidence(store, record): pass
            record, _ = self.stage(store, completion_change=lambda value:
                value['writer_completion'].update(resource_releases=[{'release_id':'fabricated'}]))
            with self.assertRaises(ValueError):
                with guard_scientific_store_evidence(store, record): pass

    def checkpoint(self,root,store,**kwargs):
        source=root/'author.json';source.write_text('{"software_fixture": true}')
        from msplatform.applications import mr_condition_grid
        core=Path(mr_condition_grid.__file__).resolve()
        records={'author':file_record(source,'required_evidence'),
            'code:msplatform.applications.mr_condition_grid':file_record(core,'required_evidence')}
        state=dict(schema_version=2,role='mr_condition_grid_checkpoint',origin='20261203_120000',input_identities=records,
            conditions=[],provider_cache={})
        manifest,outputs=self.stage(store,outputs={'results/condition_grid_checkpoint.json':state},
            source_inputs={'condition_grid:author':source,'condition_grid:code:msplatform.applications.mr_condition_grid':core},**kwargs)
        return {'manifest':manifest,'checkpoint':outputs['results/condition_grid_checkpoint.json']},SimpleNamespace(origin=state['origin']),records

    def test_exact_ready_and_failed_pure_checkpoint_with_real_store_claim_and_immutable_inputs(self):
        for status in ('success','failed'):
            with self.subTest(status=status),tempfile.TemporaryDirectory() as temporary:
                root=Path(temporary);store=self.store(root/'store');record,request,records=self.checkpoint(root,store,status=status)
                original=Path(record['checkpoint']['path']).read_bytes()
                with sources.hold_checkpoint(store,record,request,records) as state:
                    self.assertEqual(state['input_identities'],records)
                    if __import__('os').name=='nt':
                        with self.assertRaises(PermissionError):Path(record['checkpoint']['path']).write_bytes(b'tamper')
                self.assertEqual(original,Path(record['checkpoint']['path']).read_bytes())
                with store._db() as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM native_bindings').fetchone()[0],0)

    def test_checkpoint_refuses_foreign_store_wrong_mode_role_hash_and_legacy_shape(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);store=self.store(root/'store');record,request,records=self.checkpoint(root,store)
            with self.assertRaises(ValueError):
                with sources.hold_checkpoint(self.store(root/'foreign'),record,request,records):pass
            for changed in (record['checkpoint'],dict(record,checkpoint=dict(record['checkpoint'],sha256='0'*64))):
                with self.assertRaises(ValueError):
                    with sources.hold_checkpoint(store,changed,request,records):pass
            changed_records=dict(records,author=dict(records['author'],sha256='0'*64))
            with self.assertRaises((ValueError,AssertionError)):
                with sources.hold_checkpoint(store,record,request,changed_records):pass
            other=self.stage(store,mode='legacy_campaign',outputs={'results/condition_grid_checkpoint.json':{}})
            with self.assertRaisesRegex(ValueError,'project, mode'):
                with sources.hold_checkpoint(store,dict(manifest=other[0],checkpoint=other[1]['results/condition_grid_checkpoint.json']),request,records):pass

    def test_checkpoint_semantic_version_journal_and_current_source_are_not_reinterpreted(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);store=self.store(root/'store');record,request,records=self.checkpoint(root,store)
            run=Path(record['manifest']['path']).parent
            journal=run/'.run_terminal_publication.json';journal.write_text('{}')
            try:
                with self.assertRaisesRegex(ValueError,'publication is incomplete'):
                    with sources.hold_checkpoint(store,record,request,records):pass
            finally:journal.unlink()
            stale=dict(records);stale.pop('code:msplatform.applications.mr_condition_grid')
            with self.assertRaisesRegex(ValueError,'current controller'):
                with sources.hold_checkpoint(store,record,request,stale):pass
            wrong_origin=SimpleNamespace(origin='20261203_130000')
            with self.assertRaisesRegex(ValueError,'source identity or version'):
                with sources.hold_checkpoint(store,record,wrong_origin,records):pass
            legacy=dict(schema_version=1,role='native_candidate_campaign_checkpoint',origin=request.origin,input_identities=records)
            manifest,outputs=self.stage(store,outputs={'results/condition_grid_checkpoint.json':legacy})
            with self.assertRaisesRegex(ValueError,'source identity or version'):
                with sources.hold_checkpoint(store,dict(manifest=manifest,checkpoint=outputs['results/condition_grid_checkpoint.json']),request,records):pass

    def provider(self,root,store,*,role='orthogonal_accelerator_mrtof_runtime_receipt',mode='component_focus_mr_handoff',producer=True,receipt_transform=None):
        from msplatform.applications import oa_focus_handoff
        geometry=dict(shape='cylinder',axis='y',radius_mm=.5,height_mm=1.,center_mm=[1.,2.,3.])
        release=dict(species=dict(charge_state=1,mass_amu=100.),geometry=geometry,
            sampling=dict(kinetic_energy=dict(center_ev=3.,full_width_ev=.2),nominal_direction=[0.,1.,0.],angular_full_width_deg=0.))
        campaign=root/'campaign.json';campaign.write_text(json.dumps(dict(release_spec=release)))
        accepted=dict(slow_energy_center_per_charge_v=3.,slow_energy_full_width_per_charge_v=.2,mass_th=100.,charge_e=1,
            nominal_direction=[0.,1.,0.],angular_full_width_deg=0.,geometry=geometry)
        flags={name:True for name in ('slow_energy_passed','axial_energy_passed','transverse_energy_passed','transverse_velocity_bias_passed')}
        acceptance=dict(passed=True,center_particle=flags,cohort=flags,tolerances=dict(
            maximum_exit_transverse_energy_error_per_charge_v=.1,maximum_exit_transverse_velocity_bias_mm_per_us=.01))
        receipt=dict(schema_version=1,role=role,status='published_standalone_response_bank',
            resolved_campaign=file_record(campaign,'required_evidence'),mrtof_projection=dict(accepted_release=accepted,
                required_source_y_offset_from_accelerator_axis_mm=-2.,provider_exit_energy_acceptance=acceptance))
        if receipt_transform is not None:receipt_transform(receipt)
        manifest,outputs=self.stage(store,project='orthogonal_accelerator',mode=mode,
            producer=oa_focus_handoff if producer else None,outputs={'results/mrtof_runtime_receipt.json':receipt},
            source_inputs={'handoff_source_0':campaign},summary_extra=dict(role='orthogonal_accelerator_focus_mr_handoff',
                runtime_receipt_relative='results/mrtof_runtime_receipt.json'))
        return MrProviderReuse(25.5,manifest,outputs['results/mrtof_runtime_receipt.json'],3.,-2.)

    def test_current_provider_software_publication_preserves_exact_release_and_claim(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);store=self.store(root/'store');entry=self.provider(root,store)
            before=Path(entry.runtime_receipt['path']).read_bytes()
            (root/'campaign.json').unlink()  # The actual sealed producer copy is the authority.
            with sources.hold_provider(store,MrConditionPoint(25.5,4.),entry) as actual:
                self.assertEqual(actual,entry);self.assertIsNone(actual.runtime_checkpoint)
            self.assertEqual(before,Path(entry.runtime_receipt['path']).read_bytes())

    def test_provider_wrong_mode_role_owner_energy_offset_and_explicit_checkpoint_refused(self):
        from dataclasses import replace
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);store=self.store(root/'store');entry=self.provider(root,store)
            for changed in (replace(entry,K=20.),replace(entry,release_slow_energy_per_charge_v=4.),
                            replace(entry,required_source_y_offset_mm=0.),replace(entry,runtime_checkpoint=entry.runtime_receipt),
                            replace(entry,runtime_receipt=dict(entry.runtime_receipt,sha256='0'*64))):
                with self.assertRaises(ValueError):
                    with sources.hold_provider(store,MrConditionPoint(25.5,4.),changed):pass
            for kwargs in (dict(mode='component_focus_workflow'),dict(role='historical_receipt'),dict(producer=False)):
                with self.subTest(kwargs=kwargs):
                    candidate=self.provider(root,store,**kwargs)
                    with self.assertRaises(ValueError):
                        with sources.hold_provider(store,MrConditionPoint(25.5,4.),candidate):pass
            with self.assertRaises(ValueError):
                with sources.hold_provider(self.store(root/'foreign'),MrConditionPoint(25.5,4.),entry):pass

    def test_provider_keeps_center_cohort_acceptance_and_actual_release_direction(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);store=self.store(root/'store')
            changes=[lambda receipt:receipt['mrtof_projection']['provider_exit_energy_acceptance']['center_particle'].update(transverse_energy_passed=False),
                     lambda receipt:receipt['mrtof_projection']['accepted_release'].update(nominal_direction=[1.,0.,0.]),
                     lambda receipt:receipt['mrtof_projection']['accepted_release']['geometry'].update(radius_mm=1.)]
            for change in changes:
                entry=self.provider(root,store,receipt_transform=change)
                with self.assertRaises(ValueError):
                    with sources.hold_provider(store,MrConditionPoint(25.5,4.),entry):pass
