"""Current Store static source seals and unchanged finite-pulse science; no solver."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from msplatform.adapters.simion.paired_static_identity import paired_static_pa_identity
from msplatform.adapters.simion.pa_identity import canonical_pa_family_cache_key
from msplatform.applications.paired_accelerator_pulse_inputs import guard_current_static_field
from msplatform.components.orthogonal_accelerator.finite_pulse import finite_pulse_condition
from msplatform.execution.manifest_publication import publish_run_manifest
from msplatform.execution.retention import retention_api
from msplatform.execution.run_session import RunSession
from msplatform.execution.native_artifact_controls import current_native_artifact_scope
from msplatform.io.manifest_records import file_record
from msplatform.results.paired_static_field_source import read_current_paired_static_field_source
from msplatform.storage import ArtifactStore


def publish_current_static_fixture(root, original, artifact_store=None, *, legacy_proof=False):
    """Publish explicit inert metadata through actual Store seals, never native facts from a process."""
    from msplatform.io.paired_field_samples import read_planned_field_points, write_paired_field_points, write_paired_field_samples

    store=artifact_store or ArtifactStore(root/'current_store',high_water_bytes=500_000_000,low_water_bytes=400_000_000,safety_bytes=0)
    plan=json.loads((original/'inputs/bvp/paired_accelerator_static_field_plan.json').read_text())
    science=paired_static_pa_identity(plan,gem_sha256=plan['native_geometry_compilation']['gem_record']['sha256'],
        simion_bytes=1,simion_sha256='A'*64,builder_sha256={'build_dirichlet_patch_operating_pa.lua':'B'*64,'export_detached_standalone_pa.lua':'C'*64})
    key=canonical_pa_family_cache_key(science)
    work=store.new_work()
    contents={'paired_static_on.pa':'INERT not native PA',
        'verification_facts.txt':'schema_version=2\nrole=paired_accelerator_field_sample_facts\nfield_sampler=simion\napi=pa:field_vc\nnative_field_unit=V/gu\nexport_field_unit=V/m\nfield_sign=negative_potential_gradient\npoint_count=1\n',
        'verification_task.lua':'INERT sampling identity, never executed'}
    points=read_planned_field_points(plan,Path(plan['sample_points']['path']))
    samples=points.assign(Ex_V_per_m=1.,Ey_V_per_m=2.,Ez_V_per_m=3.)
    contents['verification_facts.txt']=contents['verification_facts.txt'].replace('point_count=1',f'point_count={len(points)}')
    for name,value in contents.items():(work/name).write_text(value,encoding='utf8')
    proof=dict(schema_version=1 if legacy_proof else 2,role='paired_static_pa_sample_verification',
        point_count=len(points),sampler_sha256='D'*64)
    suffix='csv' if legacy_proof else 'parquet'
    point_table,sample_table=(work/f'verification_{kind}.{suffix}' for kind in ('points','samples'))
    if legacy_proof:
        points.to_csv(point_table,index=False)
        samples.to_csv(sample_table,index=False)
    else:
        frame=proof['coordinate_frame']=plan['coordinate_frame']
        write_paired_field_points(point_table,points,coordinate_frame=frame)
        write_paired_field_samples(sample_table,samples,sampler='simion',coordinate_frame=frame)
    for name,file in (('pa','paired_static_on.pa'),('points',point_table.name),('samples',sample_table.name),('facts','verification_facts.txt'),('task','verification_task.lua')):
        proof[name+'_sha256']=file_record(work/file)['sha256']
    (work/'verification.json').write_text(json.dumps(proof),encoding='utf8')
    (work/'identity.json').write_text(json.dumps(dict(cache_key=key,identity=science)),encoding='utf8')
    field_id=store.put_asset('paired_oa_static_pa','paired-oa-static-v'+str(proof['schema_version'])+':'+key,work)
    field_dir=Path(store.asset_status(field_id)['path'])
    with store.inplace_asset('native_stage','inert-current-static-owner') as (_asset,asset,_claim,seal):
        run=asset/'runs/20261202_130000__test__python__current-static'
        shutil.copytree(original,run,ignore=shutil.ignore_patterns("run_manifest.json"))
        plan_path=run/'inputs/bvp/paired_accelerator_static_field_plan.json'
        model=run/'comsol/paired_accelerator_static.mph'
        solution=run/'comsol/comsol_field_solution.json'
        solution.write_text(json.dumps(dict(schema_version=1,role='oatof_paired_accelerator_static_field_solution',
            status='solved_saved',solution_present=True,solution_tag='sol1',plan_path=str(plan_path),model_path=str(model))),encoding='utf8')
        receipt=run/'results/paired_simion.json'
        receipt.write_text(json.dumps(dict(schema_version=1,role='paired_static_simion_worker',status='success',asset_id=field_id,cache_key=key,
            field_record=file_record(field_dir/'paired_static_on.pa','solver_native_binary'),
            cache_verification_record=file_record(field_dir/'verification.json','required_evidence'))),encoding='utf8')
        completion=run/'results/execution_completion.json';completion.write_text(json.dumps(dict(schema_version=2,role='managed_stage_completion',run_id=run.name,runtime={})),encoding='utf8')
        config=run/'run_config.json'
        old=json.loads(config.read_text())
        inputs={name:str(run/Path(value).relative_to(original)) for name,value in old['inputs'].items()}
        config.write_text(json.dumps(dict(schema_version=2,run_id=run.name,project='instrument_assembly',mode='paired_accelerator_static_field',
            inputs=inputs,artifact_retention=dict(policy_version=1,**{'class':'solver_review'},reason='explicitly inert current-source fixture'))),encoding='utf8')
        publish_run_manifest(config,'success',output_paths=[model,solution,receipt,completion],retention_api=retention_api)
        seal()
    return store,file_record(run/'run_manifest.json','required_evidence'),model,field_id


class PairedPulseCurrentStaticTests(unittest.TestCase):
    def fixture(self,root,*,artifact_store=None,particle_ids=None,legacy_proof=False):
        from msplatform.applications.paired_static_preparation import prepare as prepare_static
        from tests.contracts.test_paired_current_prepared_model import current_prepared_fixture
        from tests.contracts.test_paired_current_pulse_observation import CurrentPairedPulseObservationTests
        store=artifact_store or ArtifactStore(root/'current_store',high_water_bytes=500_000_000,low_water_bytes=400_000_000,safety_bytes=0)
        witness=CurrentPairedPulseObservationTests();witness.setUp();self.addCleanup(witness.doCleanups)
        if particle_ids is not None:
            # Rebuild the complete inert producer witness before publishing it.
            if sorted(particle_ids) != [7, 41]:
                raise ValueError('fixture supports the explicit sparse cohort 7/41')
            mapping = {7: 7, 99: 41}
            def remap(rows):
                selected = {mapping[row['particle_id']]: dict(row, particle_id=mapping[row['particle_id']])
                            for row in rows if row['particle_id'] in mapping}
                return [selected[pid] for pid in particle_ids]
            witness.f.states = remap(witness.f.states)
            for key in ('mother_records', 'mother_fates'):
                witness.provenance[key] = remap(witness.provenance[key])
            witness.provenance.update(particle_count=len(particle_ids), execution_particle_ids=list(particle_ids),
                                      mother_particle_ids=list(particle_ids))
            for key in ('native_terminals', 'native_shared_states', 'canonical_events'):
                witness.collection[key] = remap(witness.collection[key])
            taxonomy = witness.collection['census']['terminal_taxonomy']
            taxonomy['particle_outcomes'] = remap(taxonomy['particle_outcomes'])
        trajectory=witness.publish_in_store(store)
        static=root/'static';(static/'comsol').mkdir(parents=True);(static/'results').mkdir()
        reference={'manifest':{'path':'inert-test-manifest','bytes':1,'sha256':'0'*64},'product_id':'model'}
        static_author,compiled=current_prepared_fixture(root,reference)
        static_request=root/'static_author.json';static_request.write_text(json.dumps(static_author),encoding='utf8')
        prepare_static(static_request,static/'inputs/bvp',prepared_model_path=compiled,prepared_model_reference=reference)
        static_plan=static/'inputs/bvp/paired_accelerator_static_field_plan.json'
        backend_rel=Path('src/msplatform/adapters/comsol/matlab/build_and_export_paired_accelerator_field.m')
        backend=static/'inputs/runtime_snapshot'/backend_rel;backend.parent.mkdir(parents=True)
        shutil.copyfile(Path(__file__).resolve().parents[3]/backend_rel,backend)
        (static/'run_config.json').write_text(json.dumps({'inputs':{'plan':str(static_plan),'backend':str(backend)}}),encoding='utf8')
        (static/'comsol/paired_accelerator_static.mph').write_bytes(b'inert model, never opened by solver')
        _,static_manifest,model,_=publish_current_static_fixture(root,static,artifact_store=store,legacy_proof=legacy_proof)
        off=witness.time+witness.model['drive']['pulse']['width_us']
        author=dict(schema_version=2,role='paired_accelerator_pulse_request',static_field_manifest=static_manifest,
            source=dict(trajectory=trajectory,instance_id=witness.oa,frame_id=witness.frame,capture_time_us=witness.time),
            observation_times_us=[witness.time,off,off+1],numerics=dict(maximum_step_us=.1,
                relative_tolerance=1e-5,absolute_tolerance=1e-6,simion_trajectory_quality=10))
        path=root/'pulse_request.json';path.write_text(json.dumps(author),encoding='utf8')
        return path,author,Path(trajectory['manifest']['path']).parent,model,witness

    @unittest.skipUnless(__import__('os').name=='nt','Windows immutable source guards')
    def test_actual_current_store_asset_claim_and_science_proof(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            path,author,producer,model,case=self.fixture(root)
            store=ArtifactStore(root/'current_store')
            reference=author['static_field_manifest']
            source=read_current_paired_static_field_source(reference)
            scope=dict(store=store,required_source_assets=set())
            with mock.patch('msplatform.applications.paired_accelerator_pulse_inputs.current_managed_native_store',return_value=scope), \
                    mock.patch.object(RunSession,'run_process') as native,guard_current_static_field(store,reference) as admitted:
                self.assertEqual(admitted['asset_id'],source['asset_id'])
                self.assertIn(source['asset_id'],scope['required_source_assets'])
                with self.assertRaises(PermissionError):Path(source['field_record']['path']).unlink()
                with store._db() as db:self.assertGreater(db.execute('SELECT COUNT(*) FROM claims').fetchone()[0],0)
            native.assert_not_called()
            with store._db() as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM claims').fetchone()[0],0)

    @unittest.skipUnless(__import__('os').name=='nt','Windows immutable source guards')
    def test_public_pulse_refuses_legacy_cache_proof_before_stage(self):
        from msplatform.adapters.simion.paired_static_sample_facts import validate_native_facts
        from msplatform.applications import paired_accelerator_pulse as store_workflow
        from msplatform.compute.paired_accelerator_pulse import PairedAcceleratorPulseRequest, calculate_paired_accelerator_pulse
        from msplatform.results.paired_static_cache import valid_cache_evidence

        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            path,author,*_=self.fixture(root,legacy_proof=True)
            store=ArtifactStore(root/'current_store')
            source=read_current_paired_static_field_source(author['static_field_manifest'])
            asset=Path(store.asset_status(source['asset_id'])['path'])
            self.assertTrue(valid_cache_evidence(asset,validate_native_facts=validate_native_facts))
            with mock.patch.object(store_workflow,'run_managed_stage') as stage, \
                    mock.patch.object(RunSession,'run_process') as native, \
                    self.assertRaisesRegex(ValueError,'current paired-static PA proof'):
                calculate_paired_accelerator_pulse(PairedAcceleratorPulseRequest(file_record(path),'prepare'),
                    context=SimpleNamespace(workspace=root),artifact_store=store,
                    run_id='20261203_010000__test__python__pulse-source',committed_new_bytes=10_000_000)
            stage.assert_not_called()
            native.assert_not_called()

    def test_current_source_metadata_rejects_borrowed_and_old_publication_shape(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            path,author,producer,model,case=self.fixture(root)
            current=read_current_paired_static_field_source(author['static_field_manifest'])
            borrowed=root/'20261203_010001__test__python__borrowed-static'
            own=borrowed/'inputs/bvp/paired_accelerator_static_field_plan.json';own.parent.mkdir(parents=True)
            shutil.copyfile(current['plan']['path'],own)
            config=borrowed/'run_config.json'
            config.write_text(json.dumps(dict(schema_version=2,run_id=borrowed.name,project='instrument_assembly',
                mode='paired_accelerator_static_field',inputs={'paired_plan':str(own)},
                artifact_retention=dict(policy_version=1,**{'class':'compact'},reason=None))),encoding='utf8')
            publish_run_manifest(config,'success',output_paths=[],retention_api=retention_api)
            with self.assertRaisesRegex(ValueError,'explicit current solved-own-model producer'):
                read_current_paired_static_field_source(file_record(borrowed/'run_manifest.json'))

    @unittest.skipUnless(__import__('os').name=='nt','Windows immutable source guards')
    def test_real_store_parent_retains_actual_source_and_binds_claims_without_running_stage(self):
        """Only the orthogonal stage body is mocked; no managed process runs."""
        from msplatform.applications import paired_accelerator_pulse as store_workflow
        from msplatform.compute.paired_accelerator_pulse import PairedAcceleratorPulseRequest, calculate_paired_accelerator_pulse
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            path,author,producer,model,case=self.fixture(root)
            store=ArtifactStore(root/'current_store')
            source=read_current_paired_static_field_source(author['static_field_manifest'])
            original_publish=store.publish_run
            observed=[]
            def stage(*args,**kwargs):
                controls=current_native_artifact_scope()
                with store._db() as db:
                    tokens={row[0] for row in db.execute('SELECT id FROM claims WHERE asset_id=?',(source['asset_id'],))}
                self.assertTrue(tokens.intersection(controls['claim_ids']))
                store.collect(target_bytes=1)
                self.assertTrue(Path(source['field_record']['path']).is_file())
                (controls['work_directory']/'source_admission_test.json').write_text('{"test_only":true,"stage_executed":false}',encoding='utf8')
                return dict(status='success',run_directory=str(root/'stage-not-executed'))
            def publish(*args,**kwargs):
                self.assertIn(source['asset_id'],kwargs['required_assets'])
                with self.assertRaises(PermissionError):Path(source['field_record']['path']).unlink()
                observed.append(True)
                return original_publish(*args,**kwargs)
            with mock.patch.object(store_workflow,'run_managed_stage',side_effect=stage), \
                    mock.patch.object(store,'publish_run',side_effect=publish),mock.patch.object(RunSession,'run_process') as native:
                result=calculate_paired_accelerator_pulse(PairedAcceleratorPulseRequest(file_record(path),'prepare'),context=SimpleNamespace(workspace=root),artifact_store=store,
                    run_id='20261203_010000__test__python__pulse-source',committed_new_bytes=10_000_000)
            native.assert_not_called()
            self.assertEqual(observed,[True])
            manifest=json.loads((Path(result['store_run_path'])/'run_manifest.json').read_text())
            self.assertIn(source['asset_id'],manifest['required_assets'])
            store.collect(target_bytes=1)
            self.assertEqual(store.asset_status(source['asset_id'])['state'],'ready')

    @unittest.skipUnless(__import__('os').name=='nt','Windows immutable source guards')
    def test_modified_or_gc_selected_asset_never_rebuilds(self):
        for failure in ('tamper','gc'):
            with self.subTest(failure=failure),tempfile.TemporaryDirectory() as temporary:
                root=Path(temporary)
                path,author,producer,model,case=self.fixture(root)
                store=ArtifactStore(root/'current_store')
                source=read_current_paired_static_field_source(author['static_field_manifest'])
                if failure=='tamper':Path(source['field_record']['path']).write_bytes(b'changed')
                else:
                    stage_id=store.asset_id_at_path(Path(author['static_field_manifest']['path']).relative_to(store.root).parents[2])
                    with store.claim(stage_id):store.collect(target_bytes=10**12)
                    self.assertEqual(store.asset_status(source['asset_id'])['state'],'deleted')
                with mock.patch.object(RunSession,'run_process') as native,self.assertRaises((ValueError,KeyError)):
                    with guard_current_static_field(store,author['static_field_manifest']):pass
                native.assert_not_called()

    def test_original_voltage_and_edge_policy_is_exact(self):
        common=dict(states=dict(pulse_voltage_policy_id='all_accelerator_electrodes_zero_before_pulse_v1',off_voltages_v={'1':0.,'2':0.},
                    operating_voltages_v={'1':100.,'2':50.}),source_binding={'repeller_id':1,'accelerator_ring_ids':[2]},
                    target_binding={'repeller_id':9,'accelerator_ring_ids':[10]},static_on_voltages_v={'9':100.,'10':50.},
                    pulse=dict(time_us=10.,width_us=2.),source_time=10.,observation_times_us=[10.,11.,12.,13.])
        result=finite_pulse_condition(**common)
        self.assertEqual(result,dict(off_voltages_v={'9':0.,'10':0.},on_voltages_v={'9':100.,'10':50.},on_us=10.,off_us=12.,observation_times_us=[10.,11.,12.,13.]))
        for times in ([10.,11.,13.],[10.,12.],[10.,12.,12.,13.],[11.,12.,13.]):
            with self.assertRaises(ValueError):finite_pulse_condition(**dict(common,observation_times_us=times))


if __name__=='__main__':unittest.main()
