"""Recorded births pass through the public recipe without a native solver."""
import base64
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from msplatform.particle_release import sample_release
from msplatform.io.release_state_table import write_release_state_table
from msplatform.inputs.tracing_author import read_trace_author
from msplatform.applications.native_tracing import preflight_native
from msplatform.particle_release.realization import realize_particle_release

EXAMPLES = Path(__file__).resolve().parents[2] / 'src/msplatform/examples'


class PublicRecordedBirthTests(unittest.TestCase):
    def test_public_recorded_run_publishes_and_rereads_with_inert_native_leaf(self):
        from contextlib import contextmanager
        from types import SimpleNamespace
        from unittest.mock import patch
        import sys
        import numpy as np
        from msplatform.physics import CONSTANTS
        from msplatform.io.manifest_records import file_record
        from msplatform.io.simion_single_flight_facts import ROLE, ROLES, read_single_flight_facts, write_single_flight_facts
        from msplatform.results.artifacts import open_artifact
        from msplatform.results.model import TraceResult
        from msplatform.storage.store import ArtifactStore
        from msplatform.results.detector_observation import detector_observation
        from msplatform.results.particle_data import write_particle_data
        from msplatform.compute.trace_input import calculate_trace_input
        from tests.contracts.test_simion_field_reference import fixture
        from msplatform.applications.native_tracing import _admit_simion_field_reference
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            original,model,_,_,_=fixture(root)
            selected=_admit_simion_field_reference(original,expected_model=model,
                field_numerics=original['numerics']['fields'])
            study=json.loads((root/'author.json').read_bytes());release=original['resolved_release']
            generated=sample_release(release).to_dict()['realization']['generator_rows']
            source=root/'birth.parquet'
            write_release_state_table(source, generated)
            data=source.read_bytes()
            study['release']={'schema_version':1,'role':'canonical_recorded_birth_request',
                'source_record':{'path':'birth.parquet','bytes':len(data),'sha256':hashlib.sha256(data).hexdigest().upper()},
                'clock':release['clock'],'instrument_origin_us':release['instrument_origin_us'],
                'species_id':release['species_id'],'species':release['release_spec']['species'],
                'source_component_id':release['source_component_id'],'frame_id':release['release_spec']['frame_id'],
                'relative_weights':release['relative_weights'],'particle_ids':[row['particle_id'] for row in generated]}
            author=root/'author.json';author.write_text(json.dumps(study),encoding='utf8')
            loaded=read_trace_author(author);recipe=loaded.to_dict()
            frozen=root/'inputs';frozen.mkdir();(frozen/'recorded_birth.parquet').write_bytes(data)
            packet=realize_particle_release(recipe['resolved_release'],resource_root=frozen)[0]
            initial=[];terminal=[]
            for row in packet['rows']:
                position=[row['position_'+a+'_mm']/1000 for a in 'xyz'];velocity=[row['velocity_'+a+'_m_s'] for a in 'xyz'];time=row['instrument_time_us']/1e6
                initial.append(dict(particle_id=row['particle_id'],species_id=row['species_id'],position_m=position,velocity_m_s=velocity,time_s=time,
                    mass_kg=row['mass_amu']*CONSTANTS['atomic_mass_constant_kg'],charge_state=row['charge_state'],charge_c=row['charge_state']*CONSTANTS['elementary_charge_c'],
                    weight=row['particle_weight'],parent_particle_id=None,lineage_status='primary_birth'))
                terminal.append(dict(particle_id=row['particle_id'],species_id=row['species_id'],position_m=position,velocity_m_s=velocity,time_s=time,
                    physical_outcome='unknown',stop_reason='time_limit',component_id=None,electrode_id=None,surface_id=None,
                    attribution_method='unavailable',attribution_status='unavailable',started=True,backend_version='inert-software',native_termination_code=None,native_entity_id=None,detail=None))
            arrays=dict(particle_id=np.empty(0,dtype='int64'),time_s=np.empty(0),position_m=np.empty((0,3)),velocity_m_s=np.empty((0,3)))
            result=TraceResult(initial,terminal,[],arrays,'succeeded',dict(status='complete',detector_observation=detector_observation('complete',[r['particle_id'] for r in initial])))
            trajectory_dir=root/'trajectory';trajectory_dir.mkdir()
            write_particle_data(trajectory_dir,result,metadata=dict(schema_version=2,initial_state_basis='native_birth_verified',
                frame_id=model.document['geometry']['frontend_geometry']['native_frame_id'],clock={'basis':'experiment_relative','unit':'s',**packet['clock']},species=recipe['species']))
            trajectory=SimpleNamespace(data_path=lambda key:trajectory_dir/'execution.json')
            @contextmanager
            def guard(*args,**kwargs): yield selected
            @contextmanager
            def protect(*args,**kwargs): yield
            pilot = None
            def reference(store,stack,key,produce,*,kind,raw_root,claims,calls,account,**kwargs):
                calls.append(key)
                artifact = produce()
                receipt = dict(asset_id=None, task_key=key, reused=False)
                if pilot is not None and artifact is pilot:
                    stack.enter_context(store.claim_verified(pilot_asset_id))
                    receipt.update(asset_id=pilot_asset_id,
                        producer_owner=dict(kind='artifact_store_native_stage', asset_id=pilot_asset_id))
                return artifact, receipt
            def track(_field,particles,**kwargs):
                self.assertEqual(particles['recorded_source']['species_kind'],'ion')
                self.assertEqual([row['particle_id'] for row in particles['rows']],study['release']['particle_ids'])
                return trajectory
            workspace=root/'workspace';workspace.mkdir()
            context=SimpleNamespace(workspace=workspace,python_executable=Path(sys.executable),
                powershell_executable=Path(sys.executable),tools={'simion':Path(sys.executable)})
            with patch('msplatform.execution.native_source_guard.guard_native_source',guard), \
                 patch('msplatform.execution.native_artifact_controls.protect_native_controls',protect), \
                 patch('msplatform.applications.native_tracing._native_reference',side_effect=reference), \
                 patch('msplatform.applications.analytic_ground.prepare_grounded_runtime_fields',return_value=selected), \
                 patch('msplatform.applications.simion_operations.trace_particles',side_effect=track) as fly:
                output=calculate_trace_input(author,artifact_root=root/'store',context=context,reserve_bytes=100_000_000)
                fly.assert_called_once()
                intervention_author=copy.deepcopy(study)
                intervention_author['recording']['field_interventions']=[dict(id='base',selector='real'),dict(id='drift',selector='ideal:drift.ez')]
                author.write_text(json.dumps(intervention_author),encoding='utf8')
                fly.reset_mock()
                collection=calculate_trace_input(author,artifact_root=root/'store',context=context,reserve_bytes=100_000_000)
                self.assertEqual(fly.call_count, 2)
                self.assertIs(fly.call_args_list[0].args[1], fly.call_args_list[1].args[1])
                self.assertEqual([call.kwargs['observations']['field_intervention']['id'] for call in fly.call_args_list], ['base', 'drift'])
                pulse = study['drive']['pulse']
                study['drive']['pulse'] = {'mode': 'discover', 'width_us': pulse['width_us'],
                    'candidate_times_us': [pulse['time_us'], pulse['time_us'] + 5.0]}
                author.write_text(json.dumps(study),encoding='utf8')
                store = ArtifactStore(root/'store')
                pilot_run_id = 'inert-recorded-birth-pilot'
                ids = study['release']['particle_ids']
                facts = {role: [] for role in ROLES}
                facts['native_terminals'] = [
                    dict(particle_id=row['particle_id'], instrument_time_us=row['instrument_time_us'],
                         instance=1.0, raw_line_number=index,
                         **{axis+'_mm': row['position_'+axis+'_mm'] for axis in 'xyz'},
                         **{'v'+axis+'_mm_per_us': row['velocity_'+axis+'_m_s']/1000 for axis in 'xyz'})
                    for index, row in enumerate(packet['rows'], start=1)]
                with store.inplace_asset('native_stage', pilot_run_id, run_id=pilot_run_id) as (pilot_asset_id, asset, _, seal):
                    pilot_dir = asset/'runs'/pilot_run_id
                    pilot_dir.mkdir(parents=True)
                    facts_path = pilot_dir/'single_flight_facts.parquet'
                    compact, facts_record = write_single_flight_facts(facts_path, facts, ids)
                    records = {ROLE: facts_record}
                    for key in ('collection', 'observations', 'source_provenance', 'compiled_model'):
                        member = pilot_dir/(key+'.json')
                        member.write_text(json.dumps(compact if key == 'collection' else {}), encoding='utf8')
                        records[key] = file_record(member, 'required_evidence')
                    manifest = pilot_dir/'run_manifest.json'
                    manifest.write_text(json.dumps(dict(schema_version=1, role='simulation_run_manifest',
                        status='success', inputs={}, outputs=list(records.values()),
                        products={'trajectory': dict(schema_version=1, kind='trajectory_result',
                            status='complete', metadata={}, data=records)})), encoding='utf8')
                    seal()
                with store.claim_verified(pilot_asset_id):
                    pilot = open_artifact(dict(manifest=file_record(manifest, 'required_evidence'),
                                               product_id='trajectory'), expected_kind='trajectory_result')
                (trajectory_dir/'collection.json').write_text(json.dumps({'discovery_resolution':
                    {'decision': {'status': 'success'}, 'effective_pulse': {'mode': 'timed', 'time_us': pulse['time_us'], 'width_us': pulse['width_us']}}}), encoding='utf8')
                trajectory.data_path = lambda key: trajectory_dir/('collection.json' if key == 'collection' else 'execution.json')
                def phase_track(_field, particles, **kwargs):
                    phase = kwargs['observations']['pulse_discovery']['phase']
                    return pilot if phase == 'discovery' else trajectory
                fly.side_effect = phase_track; fly.reset_mock()
                discovery = calculate_trace_input(author,artifact_root=root/'store',context=context,reserve_bytes=100_000_000)
                self.assertEqual([call.kwargs['observations']['pulse_discovery']['phase'] for call in fly.call_args_list], ['discovery', 'selected'])
                self.assertIs(fly.call_args_list[0].args[1], fly.call_args_list[1].args[1])
                self.assertEqual(fly.call_args_list[1].kwargs['observations']['pulse_discovery']['pilot'], pilot.reference)
                published = store.inspect_run(discovery['run_id'])
                selection = published/'discovery/0000/0000'
                self.assertTrue((selection/'selection.json').is_file())
                self.assertIn(pilot_asset_id, json.loads((published/'run_manifest.json').read_bytes())['required_assets'])
                recorded = json.loads((selection/'pilot_facts_reference.json').read_bytes())
                self.assertEqual(recorded, facts_record)
                self.assertEqual(read_single_flight_facts(Path(recorded['path']), ids), facts)
                raw = facts_path.read_bytes()
                facts_path.unlink()
                with self.assertRaisesRegex(AssertionError, 'is missing'):
                    open_artifact(pilot.reference, expected_kind='trajectory_result')
                facts_path.write_bytes(bytes([raw[0] ^ 1]) + raw[1:])
                with self.assertRaisesRegex(AssertionError, 'SHA-256 changed'):
                    open_artifact(pilot.reference, expected_kind='trajectory_result')
                facts_path.write_bytes(raw)
            self.assertEqual(collection['summary']['role'], 'field_intervention_collection')
            self.assertEqual([case['id'] for case in collection['summary']['cases']], ['base', 'drift'])
            self.assertEqual(collection['summary']['cases'][0]['summary'], collection['summary']['cases'][1]['summary'])
            with self.assertRaisesRegex(ValueError, 'unique'):
                intervention_author['recording']['field_interventions'][1]['id']='base'
                author.write_text(json.dumps(intervention_author), encoding='utf8')
                read_trace_author(author)
            from msplatform.applications.tracing import inspect_results
            index = Path(collection['run_path']) / 'collection.json'
            changed = json.loads(index.read_text(encoding='utf8'))
            changed['cases'][1]['selector'] = 'real'
            index.write_text(json.dumps(changed), encoding='utf8')
            with self.assertRaisesRegex(ValueError, 'incomplete or modified'):
                inspect_results(collection['run_id'], artifact_root=root/'store')
            self.assertEqual(output['run_state']['execution_status'],'succeeded')
            self.assertEqual(output['summary']['execution_status'],'succeeded')
            from msplatform.results.particle_data import read_particle_data
            reread=read_particle_data(Path(output['run_path']))
            self.assertEqual(len(reread['initial_states']),len(initial))
            self.assertEqual(reread['metadata']['species'],recipe['species'])

    def test_owner_evidence_distinguishes_native_asset_and_external_reference(self):
        from types import SimpleNamespace
        from msplatform.applications.native_tracing import _native_owner_evidence
        with tempfile.TemporaryDirectory() as directory:
            asset_directory=Path('assets/native_stage/ab/asset-0042')
            store=SimpleNamespace(root=Path(directory)/'store',
                asset_id_at_path=lambda path: '0123456789abcdef' if path==asset_directory else None)
            stage=store.root/asset_directory/'runs/actual/run_manifest.json'
            artifact=SimpleNamespace(reference={'manifest':{'path':str(stage),'bytes':1,'sha256':'A'*64},'product_id':'fields'})
            evidence=_native_owner_evidence(store,artifact)
            self.assertEqual(evidence['kind'],'artifact_store_native_stage')
            self.assertEqual(evidence['asset_id'],'0123456789abcdef')
            self.assertEqual(evidence['manifest'],artifact.reference['manifest'])
            artifact.reference['manifest']['path']=str(Path(directory)/'old/runs/source/run_manifest.json')
            self.assertEqual(_native_owner_evidence(store,artifact)['kind'],'protected_external_native_source')

    def test_trace_reuse_changes_with_gas_data_or_vendor_identity(self):
        from msplatform.applications.native_tracing import _trace_cache_key
        recipe={'gas_environment':{'status':'hs1','path':'hs1.json','sha256':'A'*64},
                'gas_data':{'species_data':{'dataset_sha256':'1'*64},'collision_assumption':{'dataset_sha256':'2'*64}},
                'resource_snapshots':{'hs1_environment.json':{'sha256':'3'*64},'hs1_vendor.lua':{'sha256':'4'*64}}}
        values=dict(field_key='field',particles={'source':'birth'},propagation={'scope':'continuous_assembly'},
                    observations={'plane_observations':[]},numerics={'step':1},inputs=recipe,implementation={'source':'fixed'})
        original=_trace_cache_key(**values)
        for mutate in ('species_data','collision_assumption','vendor'):
            changed=copy.deepcopy(recipe)
            if mutate=='vendor': changed['resource_snapshots']['hs1_vendor.lua']['sha256']='5'*64
            else: changed['gas_data'][mutate]['dataset_sha256']='5'*64
            self.assertNotEqual(original,_trace_cache_key(**dict(values,inputs=changed)))
        self.assertEqual(original,_trace_cache_key(**values))

    def test_cache_admits_no_detector_only_when_not_requested(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from msplatform.applications.native_tracing import _complete_trajectory
        artifact=SimpleNamespace(kind='trajectory_result',data_path=lambda key:Path('/tmp/particle_data_execution.json'))
        data={'execution_status':'succeeded','metadata':{'species':[{'species_id':'ion'}]},
              'data_integrity':{'status':'complete','detector_observation':{'status':'not_requested'}}}
        with patch('msplatform.applications.native_tracing.read_particle_data',return_value=data):
            self.assertFalse(_complete_trajectory(artifact))
            self.assertTrue(_complete_trajectory(artifact,detector_required=False))
            data['data_integrity']['detector_observation']['status']='incomplete'
            self.assertFalse(_complete_trajectory(artifact,detector_required=False))
            data['data_integrity']['detector_observation']['status']='not_requested'
            data['metadata']['species']=[]
            self.assertFalse(_complete_trajectory(artifact,detector_required=False))

    def test_hs1_resources_are_frozen_and_typed_without_defaults(self):
        from msplatform.inputs.native_trace_author import _resource_snapshots
        from msplatform.inputs.native_trace_contract import _validate_resources
        from msplatform.applications.native_tracing import _hs1_request
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            study=json.loads((EXAMPLES/'oa_split_tof_native_small_v1.json').read_bytes())
            author=json.loads((EXAMPLES.parent/'components/ion_processor/config/gas_environment.json').read_bytes())
            author['outer_state']=dict(pressure_pa=0.,temperature_k=300.,bulk_velocity_m_s=[0.,0.,0.])
            environment=json.dumps(author).encode()
            vendor=b'explicit test-only vendor bytes'
            (root/'environment.json').write_bytes(environment);(root/'vendor.lua').write_bytes(vendor)
            def record(name, data):
                return {'path':name,'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest().upper()}
            box={'minimum_mm':[-1.,-1.,-1.], 'maximum_mm':[1.,1.,1.],
                 'lower_closed':[True]*3,'upper_closed':[True]*3}
            request={'bath_domain':box,'outer_domain':box,
                'numerics':{'seed':7,'hs1_steps_per_mfp':1},'environment_instance_id':'ip',
                'environment_record':record('environment.json',environment),'vendor_record':record('vendor.lua',vendor)}
            payload=json.dumps(request).encode();(root/'hs1.json').write_bytes(payload)
            gas={'status':'hs1','path':'hs1.json','sha256':hashlib.sha256(payload).hexdigest().upper()}
            study['gas_environment']=gas
            snapshots=_resource_snapshots(study,root/'author.json')
            _validate_resources(study,snapshots,gas)
            staged=root/'staged';staged.mkdir()
            for name,snapshot in snapshots.items():
                (staged/name).write_bytes(base64.b64decode(snapshot['bytes_base64']))
            parsed=_hs1_request({'gas_environment':gas},staged)
            self.assertEqual(parsed['environment_instance_id'],'ip')
            self.assertEqual(parsed['environment_record']['sha256'],hashlib.sha256(environment).hexdigest().upper())
            self.assertEqual(parsed['vendor_record']['sha256'],hashlib.sha256(vendor).hexdigest().upper())
            (root/'environment.json').write_bytes(b'tamper')
            with self.assertRaisesRegex(ValueError,'environment_record differs'):
                _resource_snapshots(study,root/'author.json')

    def test_explicit_observations_do_not_invent_tof_detector(self):
        from types import SimpleNamespace
        from msplatform.applications.native_tracing import _flight_request
        instrument=SimpleNamespace(components={'ip':SimpleNamespace(provider_id='ion_processor'),
                                                'mr':SimpleNamespace(provider_id='multi_reflection_tof')},
                                   composition_plan={'scope':{'instance_ids':['ip','mr']}})
        study={'numerics':{'tracing':{'end_policy':{'maximum_particle_age_us':100.}}}}
        # Partial post-admission planner fixture, with no OA campaign.
        recipe={**study,'model_input_sources':{},'recording':{'observation_times_us':[1.0], 'plane_observations':[]},
                'gas_environment':{'status':'vacuum'}}
        particles = {'rows': [{'particle_id': 1}]}
        for role, publication in (
            ('canonical_birth_source_request', None),
            ('canonical_recorded_birth_request', 'original_birth_si_v1'),
        ):
            with self.subTest(role=role):
                recipe['resolved_release'] = {'role': role}
                propagation, observations = _flight_request(recipe, instrument, particles)
                self.assertEqual(observations['plane_observations'], [])
                self.assertEqual(propagation.get('publication_contract'), publication)
        recipe['recording'].pop('plane_observations')
        with self.assertRaisesRegex(ValueError, 'requires explicit plane observations'):
            _flight_request(recipe, instrument, particles)

    def test_frozen_recorded_birth_public_preflight_and_tamper_refusal(self):
        from unittest.mock import patch
        from msplatform.applications import native_tracing
        from msplatform.io import release_state_table
        from msplatform.particle_release.realization import _realize_particle_release
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            name = 'oa_split_tof_native_small_v1'
            study = json.loads((EXAMPLES / (name + '.json')).read_bytes())
            release = study['release']
            generated = sample_release(release).to_dict()['realization']['generator_rows']
            source_path = root/'birth.parquet'
            write_release_state_table(source_path, generated)
            payload=source_path.read_bytes()
            study['release'] = {'schema_version':1, 'role':'canonical_recorded_birth_request',
                'source_record':{'path':'birth.parquet','bytes':len(payload),'sha256':hashlib.sha256(payload).hexdigest().upper()},
                'clock':release['clock'],'instrument_origin_us':release['instrument_origin_us'],
                'species_id':release['species_id'],'species':release['release_spec']['species'],
                'source_component_id':release['source_component_id'],'frame_id':release['release_spec']['frame_id'],
                'relative_weights':release['relative_weights'], 'particle_ids':[row['particle_id'] for row in generated]}
            author=root/'author.json';author.write_text(json.dumps(study),encoding='utf8')
            recipe=read_trace_author(author).to_dict()
            write_bytes = Path.write_bytes
            def only_small_resources(path, data):
                self.assertNotEqual(path.name, 'recorded_birth.parquet')
                return write_bytes(path, data)
            with patch('tempfile.TemporaryDirectory', side_effect=AssertionError(
                    'scientific recorded-birth preflight must not open TEMP')), patch.object(
                    Path, 'write_bytes', only_small_resources), patch.object(release_state_table,
                    '_read_release_state_table', wraps=release_state_table._read_release_state_table) as read:
                capabilities = preflight_native(recipe)
            self.assertTrue(capabilities['implemented'])
            self.assertFalse(capabilities['native_verified'])
            self.assertEqual(read.call_count, 2)  # Realization and the planner's independent comparison.
            self.assertEqual(read.call_args_list[0].args, (payload,))
            self.assertIs(read.call_args_list[0].args[0], read.call_args_list[1].args[0])

            def forged_mother(*args, **kwargs):
                packets = _realize_particle_release(*args, **kwargs)
                next(iter(packets[0]['mother']['records'].values()))['particle_weight'] += 1
                return packets
            with patch.object(native_tracing, '_realize_particle_release', forged_mother):
                with self.assertRaisesRegex(ValueError, 'realization differs from its bound source'):
                    preflight_native(recipe)
            with self.assertRaises(TypeError):
                realize_particle_release(recipe['resolved_release'], _recorded_birth_snapshot=payload)
            for path in (str(source_path), '../birth.parquet', 'birth.csv'):
                release = dict(recipe['resolved_release'], source_record=dict(study['release']['source_record'], path=path))
                with self.assertRaisesRegex(ValueError, r'declared relative \.parquet'):
                    _realize_particle_release(release, recorded_birth_snapshot=payload)
            frozen=root/'frozen';frozen.mkdir();(frozen/'recorded_birth.parquet').write_bytes(base64.b64decode(recipe['resource_snapshots']['recorded_birth.parquet']['bytes_base64']))
            actual=realize_particle_release(recipe['resolved_release'],resource_root=frozen)[0]
            self.assertEqual(actual['recorded_source']['species_kind'],'ion')
            self.assertEqual([row['particle_id'] for row in actual['rows']], study['release']['particle_ids'])
            bad=copy.deepcopy(study['release']);bad['species']['mass_amu'] *= 2
            with self.assertRaisesRegex(ValueError,'rows differ from the explicit species'):
                realize_particle_release(bad,resource_root=frozen)
            bad=copy.deepcopy(recipe);del bad['resolved_release']['species']['species_kind']
            with self.assertRaises(ValueError): preflight_native(bad)
            source_path.write_bytes(payload+b'tamper')
            self.assertTrue(preflight_native(recipe)['implemented'])
            with self.assertRaisesRegex(ValueError,'source bytes differ'):
                read_trace_author(author)
            forged=copy.deepcopy(recipe);forged['resource_snapshots']['recorded_birth.parquet']['bytes_base64']=base64.b64encode(b'bad').decode()
            with self.assertRaises(ValueError): preflight_native(forged)
            # The author cannot obtain an active CSV route by pinning its exact bytes.
            retired = root / 'birth.csv'
            retired.write_text('particle_id,birth_time_s,x_mm,y_mm,z_mm,vx_m_s,vy_m_s,vz_m_s,mass_amu,charge_state\n'
                               '1,0,0,0,0,0,0,1000,100,1\n', encoding='utf-8')
            retired_bytes = retired.read_bytes()
            study['release']['source_record'] = dict(path=retired.name, bytes=len(retired_bytes),
                sha256=hashlib.sha256(retired_bytes).hexdigest().upper())
            author.write_text(json.dumps(study), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, r'requires a \.parquet file'):
                read_trace_author(author)


if __name__ == '__main__': unittest.main()
