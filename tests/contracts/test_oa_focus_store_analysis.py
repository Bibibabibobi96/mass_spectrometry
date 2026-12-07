"""Focus analysis of a sealed software-only Store source; no vendor execution."""
import copy
import base64
import hashlib
import importlib.util
import json
import math
from unittest.mock import patch
from pathlib import Path
import tempfile
import unittest

import numpy as np

from msplatform.applications.simion_tracing_plan import _birth_states
from msplatform.contracts.particle_physics import AMU_KG, ELEMENTARY_CHARGE_C
from msplatform.particle_release.authoring import sample_release
from msplatform.results.detector_observation import detector_observation
from msplatform.results.model import TraceResult
from msplatform.results.particle_data import write_particle_data
from msplatform.storage.store import ArtifactStore
from msplatform.results.oa_focus import guard_focus_analysis,read_focus_source_projection
from msplatform.applications.oa_focus_results import guard_focus_original_birth,publish_focus_analysis
from msplatform.applications.oa_focus_adjustment import initialize_focus_adjustment,advance_focus_adjustment,publish_focus_adjustment_step
from msplatform.compute.api import calculate
from msplatform.compute.oa_focus import FocusTraceAnalysisRequest,FocusAdjustmentStepRequest
from tests.contracts.test_support.oa_focus_native_input import make_focus_native_input


def source(store, root, *, alter_birth=False, alter_packet=False, all_hits=False, campaign_override=None, status='succeeded',source_version=2,source_mutator=None,initial_mutator=None):
    author, inputs, projection = make_focus_native_input(root)
    if campaign_override is not None:
        from msplatform.applications.oa_focus_model import project_focus_model
        campaign_path=root/'focus_campaign.json';payload=(json.dumps(campaign_override,indent=2)+'\n').encode()
        campaign_path.write_bytes(payload)
        prior=projection['observations']
        projection=project_focus_model(campaign_path,geometry_profile=prior['geometry_profile'],
            mesh_mm_per_gu=prior['mesh_mm_per_gu'],clock=prior['clock'])
        inputs['model_input_sources']['oa_focus_campaign']['sha256']=hashlib.sha256(payload).hexdigest()
        inputs['drive']['groups']=projection['drive']['groups']
        author.write_text(json.dumps(inputs,indent=2)+'\n',encoding='utf8')
    campaign=json.loads((root/'focus_campaign.json').read_bytes())
    contract=Path(__import__('msplatform.components.orthogonal_accelerator',fromlist=['']).__file__).parent/'component_contract.json'
    def snapshot(payload):
        return dict(sha256=hashlib.sha256(payload).hexdigest().upper(),bytes_base64=base64.b64encode(payload).decode())
    resources={'oa_focus_campaign.json':snapshot((root/'focus_campaign.json').read_bytes()),
        'oa_focus_component_contract.json':snapshot(contract.read_bytes())}
    authored_release=copy.deepcopy(inputs['release'])
    release=dict(authored_release,role='canonical_birth_source_request',release_spec=campaign['release_spec'])
    if source_version==2:
        # Original archived state format and bytes exist only in this cold fixture.
        # They are never submitted to a current author loader or request constructor.
        historical=dict(schema_version=1,name='original_oa_focus_software_fixture',
            component_requests=inputs['component_requests'],recipe=inputs['composition'],drive=inputs['drive'],
            physics=inputs['physics'],release=authored_release,numerics=inputs['numerics'],
            cad_export=dict(representation='physical_solids',write_pcurves=True,precision_mode=0),
            claim_limit='Software fixture only; 50 us endpoint and 0.1 us sample are explicit fixture choices, not original campaign.',
            model_input_sources=inputs['model_input_sources'])
        raw_historical=(json.dumps(historical,indent=2)+'\n').encode()
        normalized=copy.deepcopy(historical);normalized['release']=release
        recipe=dict(schema_version=2,study=dict(document=normalized,snapshot=snapshot(raw_historical)),resource_snapshots=resources)
    elif source_version==4:
        from msplatform.inputs.tracing_author import read_trace_author
        recipe=read_trace_author(author).to_dict()
    else:
        recipe=dict(schema_version=source_version,release=authored_release,resolved_release=release,resource_snapshots=resources)
    if source_mutator is not None:
        source_mutator(recipe)
    packet=sample_release(release).to_dict()
    model=projection['model'].document
    geometry=dict(model['geometry']['frontend_geometry'],native_frame_id=model['native_frame_id'])
    rows,_,_=_birth_states(packet,geometry)
    authority=projection['observations']
    campaign=json.loads((root/'focus_campaign.json').read_bytes())
    run,work=store.begin_run()
    with store.run_writer(run):
        store.mark_running(run)
        documents={'resolved.json':recipe,'oa_focus_model.json':model,'oa_focus_authority.json':authority,
                   'oa_focus_source_packet.json':packet}
        if source_version == 2:
            documents['oa_focus_projected_birth_rows.json'] = copy.deepcopy(rows)
            if alter_birth:
                documents['oa_focus_projected_birth_rows.json'][0]['position_y_mm'] += 1.
        if alter_packet:documents['oa_focus_source_packet.json']['rows'][0]['species_id']='other'
        for name,document in documents.items():(work/name).write_text(json.dumps(document),encoding='utf8')
        (work/'oa_focus_campaign.json').write_bytes((root/'focus_campaign.json').read_bytes())
        contract=Path(__import__('msplatform.components.orthogonal_accelerator',fromlist=['']).__file__).parent/'component_contract.json'
        (work/'oa_focus_component_contract.json').write_bytes(contract.read_bytes())
        initial=[];terminal=[];events=[]
        for row in rows:
            state=dict(particle_id=row['particle_id'],species_id=row['species_id'],
                position_m=[row['position_'+a+'_mm']*1e-3 for a in 'xyz'],
                velocity_m_s=[row['velocity_'+a+'_m_s'] for a in 'xyz'],time_s=row['instrument_time_us']*1e-6)
            initial.append(dict(state,mass_kg=row['mass_amu']*AMU_KG,charge_state=row['charge_state'],
                charge_c=row['charge_state']*ELEMENTARY_CHARGE_C,weight=row['particle_weight'],
                parent_particle_id=None,lineage_status='primary_birth'))
            state['time_s'] += 2e-9
            terminal.append(dict(state,physical_outcome='unknown',stop_reason='normal',component_id=None,
                electrode_id=None,surface_id=None,attribution_method='unavailable',attribution_status='unavailable',
                started=True,backend_version='inert-fixture',native_termination_code='2',native_entity_id=None,detail=None))
            if all_hits or row['particle_id']==rows[0]['particle_id']:
                for seq,surface in enumerate(('oa_focus_exit','oa_focus_plane'),1):
                    event=dict(terminal[-1],event_kind='observation',event_sequence=seq,crossing_direction=-1,
                        surface_id=surface,component_id='oa')
                    event['time_s']=state['time_s']-1e-9
                    event['position_m']=list(event['position_m']);event['position_m'][2]=0.
                    from msplatform.components.orthogonal_accelerator.focus_theory import _target_axial_energy_per_charge_v
                    target=_target_axial_energy_per_charge_v(campaign,release_z_mm=row['position_z_mm'],
                        geometry_profile=authority['geometry_profile'])
                    mass=row['mass_amu']*AMU_KG
                    source_axial=.5*mass*row['velocity_z_m_s']**2/ELEMENTARY_CHARGE_C
                    energy=target+source_axial+campaign['operating_point']['finite_3d_gain_correction_v']-10.
                    event['velocity_m_s']=list(event['velocity_m_s']);event['velocity_m_s'][2]=-math.sqrt(2.*energy*ELEMENTARY_CHARGE_C/mass)
                    events.append(event)
        arrays=dict(particle_id=np.empty(0,dtype='int64'),time_s=np.empty(0),position_m=np.empty((0,3)),velocity_m_s=np.empty((0,3)))
        trace=TraceResult(initial,terminal,events,arrays,'succeeded',dict(status='complete',
            detector_observation=detector_observation('not_requested',[r['particle_id'] for r in rows],reason='not_a_detector')))
        species=[dict(species_id=release['species_id'],species_kind='ion',
            mass_kg=campaign['release_spec']['species']['mass_amu']*AMU_KG,
            charge_state=campaign['release_spec']['species']['charge_state'],
            charge_c=campaign['release_spec']['species']['charge_state']*ELEMENTARY_CHARGE_C,
            mass_data_version='author_supplied',mass_data_sha256=None,atomic_mass_constant_version=None)]
        write_particle_data(work,trace,metadata=dict(schema_version=2,initial_state_basis='native_birth_verified',
            frame_id=authority['frame_id'],clock=dict(basis='experiment_relative',unit='s',**packet['clock']),species=species))
        if initial_mutator is not None:
            initial_mutator(work / 'initial_states.parquet')
        store.publish_run(work,run_id=run,execution_status=status)
    return run


class FocusStoreAnalysisTests(unittest.TestCase):
    def test_retired_sequencing_and_recovery_entry_is_absent(self):
        self.assertIsNone(importlib.util.find_spec('msplatform.workflows'))

    def test_sealed_versions_and_digests_are_read_only(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);store=ArtifactStore(root/'store',high_water_bytes=100_000_000,low_water_bytes=80_000_000)
            current=source(store,root/'current',source_version=4)
            original_root=store.inspect_run(current)
            originals={p.name:p.read_bytes() for p in original_root.iterdir() if p.is_file()}
            from msplatform.applications import oa_focus_model
            with patch.object(oa_focus_model, 'build_focus_model', wraps=oa_focus_model.build_focus_model) as build:
                result=calculate(FocusTraceAnalysisRequest(current,10_000_000),artifact_store=store)
            self.assertEqual(build.call_count, 1)
            self.assertEqual(result['analysis']['measurements']['particle_count'],100)
            self.assertEqual(result['analysis']['measurements']['focus_particle_count'],1)
            self.assertNotIn('oa_focus_projected_birth_rows.json', originals)
            with guard_focus_original_birth(store=store, analysis_run_id=result['run_id']) as birth:
                self.assertEqual(len(birth['projected_birth_rows']), 100)
                with self.assertRaises(OSError):
                    (original_root/'initial_states.parquet').unlink()
            self.assertEqual({name:(original_root/name).read_bytes() for name in originals},originals)
            bad_version=source(store,root/'wrong_version',source_version=3)
            with self.assertRaisesRegex(ValueError,'unsupported sealed focus source version'):
                calculate(FocusTraceAnalysisRequest(bad_version,10_000_000),artifact_store=store)
            def wrong_digest(document):
                document['study']['snapshot']['sha256']='0'*64
            bad_digest=source(store,root/'wrong_digest',source_mutator=wrong_digest)
            with self.assertRaisesRegex(ValueError,'snapshot digest differs'):
                calculate(FocusTraceAnalysisRequest(bad_digest,10_000_000),artifact_store=store)
            payload=(original_root/'resolved.json').read_bytes()
            with self.assertRaisesRegex(ValueError,'immutable identity differs'):
                read_focus_source_projection(payload,source_identity=dict(bytes=len(payload),sha256='0'*64))
            def wrong_clock(document):
                document['resolved_release']['clock']=dict(document['resolved_release']['clock'],clock_epoch_id='foreign')
            bad_clock=source(store,root/'current_clock',source_version=4,source_mutator=wrong_clock)
            with self.assertRaisesRegex(ValueError,'authored birth differs'):
                calculate(FocusTraceAnalysisRequest(bad_clock,10_000_000),artifact_store=store)
            direct=json.loads(payload)
            direct['release']=copy.deepcopy(direct['resolved_release'])
            direct_bytes=json.dumps(direct).encode()
            self.assertEqual(read_focus_source_projection(direct_bytes,source_identity=dict(
                bytes=len(direct_bytes),sha256=hashlib.sha256(direct_bytes).hexdigest()))['release'],direct['resolved_release'])
            def legacy_container(document):
                document['study']={}
            bad_current=source(store,root/'current_container',source_version=4,source_mutator=legacy_container)
            with self.assertRaisesRegex(ValueError,'legacy author container'):
                calculate(FocusTraceAnalysisRequest(bad_current,10_000_000),artifact_store=store)

    def test_current_focus_requires_manifest_bound_typed_birth_evidence(self):
        import pyarrow as pa
        import pyarrow.parquet as pq

        def wrong_frame(path):
            table = pq.read_table(path)
            schema = dict(table.schema.metadata)
            metadata = json.loads(schema[b'msplatform'])
            metadata['frame_id'] = 'foreign'
            pq.write_table(table.replace_schema_metadata({**schema, b'msplatform': json.dumps(metadata).encode()}), path)

        def wrong_weight(path):
            table = pq.read_table(path)
            values = table['weight'].to_pylist()
            values[0] *= 2
            pq.write_table(table.set_column(table.schema.get_field_index('weight'),
                table.schema.field('weight'), pa.array(values, type=pa.float64())), path)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = ArtifactStore(root/'store', high_water_bytes=100_000_000, low_water_bytes=80_000_000)
            for mutate, message in ((Path.unlink, 'lacks required evidence: initial_states.parquet'),
                                    (wrong_frame, 'disagree on frame/clock'), (wrong_weight, 'frozen birth cohort')):
                with self.subTest(mutate=mutate):
                    run = source(store, root/mutate.__name__, source_version=4, initial_mutator=mutate)
                    sealed = store.inspect_run(run)
                    manifest = (sealed/'run_manifest.json').read_bytes()
                    with patch.object(store, 'begin_run') as publish, self.assertRaisesRegex(ValueError, message):
                        calculate(FocusTraceAnalysisRequest(run, 10_000_000), artifact_store=store)
                    publish.assert_not_called()
                    self.assertEqual((store.inspect_run(run)/'run_manifest.json').read_bytes(), manifest)

    def test_archived_assembly_drift_rejects_before_publication_or_native_dispatch(self):
        def alter_original_assembly(document):
            study=document['study']
            original=json.loads(base64.b64decode(study['snapshot']['bytes_base64']))
            original['recipe']['position_tolerance_mm'] *= 2
            study['document']['recipe']=copy.deepcopy(original['recipe'])
            payload=json.dumps(original,indent=2).encode('utf-8')
            study['snapshot']=dict(bytes_base64=base64.b64encode(payload).decode('ascii'),
                sha256=hashlib.sha256(payload).hexdigest())
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);store=ArtifactStore(root/'store',high_water_bytes=100_000_000,low_water_bytes=80_000_000)
            recorded=source(store,root/'author',source_mutator=alter_original_assembly)
            original_root=store.inspect_run(recorded)
            originals={p.name:p.read_bytes() for p in original_root.iterdir() if p.is_file()}
            with patch.object(store,'begin_run') as publish, patch('msplatform.applications.oa_focus_flight.fly_focus') as native:
                with self.assertRaisesRegex(ValueError,'model or birth author differs'):
                    calculate(FocusTraceAnalysisRequest(recorded,10_000_000),artifact_store=store)
                publish.assert_not_called();native.assert_not_called()
            self.assertEqual({name:(original_root/name).read_bytes() for name in originals},originals)

    def test_cold_read_publish_and_reject_changed_birth_and_failed_run(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);store=ArtifactStore(root/'store',high_water_bytes=100_000_000,low_water_bytes=80_000_000)
            valid=source(store,root/'author')
            original_root=store.inspect_run(valid)
            original_manifest=(original_root/'run_manifest.json').read_bytes()
            original_files={name:(original_root/name).read_bytes()
                for name in json.loads(original_manifest)['files']}
            with patch.object(store,'inspect_run') as untouched,self.assertRaisesRegex(ValueError,'budget_bytes'):
                calculate(FocusTraceAnalysisRequest(valid,0),artifact_store=store)
            untouched.assert_not_called()
            result=calculate(FocusTraceAnalysisRequest(valid,10_000_000),artifact_store=store)
            self.assertEqual(result['analysis']['measurements']['particle_count'],100)
            self.assertEqual(result['analysis']['measurements']['focus_particle_count'],1)
            self.assertIsNotNone(result['analysis']['measurements']['mean_arrival_s'])
            self.assertEqual(store.inspect_run(result['run_id']),Path(result['path']))
            facts=json.loads((Path(result['path'])/'model_facts.json').read_text(encoding='utf8'))
            self.assertEqual(facts['role'],'oa_focus_authenticated_model_facts')
            self.assertEqual(len(facts['ring_voltages_v']),15)
            self.assertEqual(facts['release_spec']['particle_count'],100)
            with guard_focus_original_birth(store=store,analysis_run_id=result['run_id']) as birth:
                self.assertEqual(len(birth['packet']['rows']),100)
                self.assertEqual(birth['packet']['state_kind'],'source_birth')
                self.assertEqual(len(birth['projected_birth_rows']),100)
                with self.assertRaises(OSError):(store.inspect_run(valid)/'oa_focus_source_packet.json').unlink()
            with guard_focus_analysis(store=store,run_id=result['run_id']) as held:
                self.assertEqual(held['model_facts'],facts)
                self.assertEqual(held['provenance']['source_run_id'],valid)
                with self.assertRaises(OSError):(Path(result['path'])/'analysis.json').unlink()
            with patch('msplatform.storage.store.os.replace',side_effect=OSError('injected publication interruption')):
                with self.assertRaisesRegex(OSError,'injected publication') as stopped:
                    publish_focus_analysis(store=store,source_run_id=valid,budget_bytes=10_000_000,
                        exit_surface_id='oa_focus_exit',focus_surface_id='oa_focus_plane')
            interrupted=next(note.split(': ',1)[1] for note in stopped.exception.__notes__ if note.startswith('Store run_id: '))
            self.assertTrue(store.recover_run_publication(interrupted))
            self.assertFalse(store.recover_run_publication(interrupted))
            self.assertEqual(store.run_status(interrupted)['execution_status'],'succeeded')
            altered=source(store,root/'altered',alter_birth=True)
            with self.assertRaisesRegex(ValueError,'projected birth rows differ'):
                publish_focus_analysis(store=store,source_run_id=altered,budget_bytes=10_000_000,
                    exit_surface_id='oa_focus_exit',focus_surface_id='oa_focus_plane')
            wrong_packet=source(store,root/'wrong_packet',alter_packet=True)
            with self.assertRaisesRegex(ValueError,'birth packet identity'):
                publish_focus_analysis(store=store,source_run_id=wrong_packet,budget_bytes=10_000_000,
                    exit_surface_id='oa_focus_exit',focus_surface_id='oa_focus_plane')
            state=initialize_focus_adjustment(store=store,base_analysis_run_id=result['run_id'],maximum_trials=4)
            forged=copy.deepcopy(state);forged['next_parameters']['finite_3d_gain_correction_v']+=1.
            with self.assertRaisesRegex(ValueError,'initial parameters'):
                advance_focus_adjustment(store=store,state=forged,analysis_run_id=result['run_id'])
            with self.assertRaisesRegex(ValueError,'complete focus'):
                advance_focus_adjustment(store=store,state=state,analysis_run_id=result['run_id'])
            complete_source=source(store,root/'complete',all_hits=True)
            from msplatform.applications import oa_focus_results

            raw_reports = []
            actual = oa_focus_results.analyze_focus_result

            def capture(*args, **kwargs):
                report = actual(*args, **kwargs)
                raw_reports.append(copy.deepcopy(report))
                return report

            with patch.object(oa_focus_results, 'analyze_focus_result', side_effect=capture):
                complete=publish_focus_analysis(store=store,source_run_id=complete_source,budget_bytes=10_000_000,
                    exit_surface_id='oa_focus_exit',focus_surface_id='oa_focus_plane')
            self.assertEqual(len(raw_reports), 1)
            raw = raw_reports[0]
            for name in ('selected_exit_states', 'selected_focus_states'):
                self.assertEqual(len(raw['measurements'].pop(name)), 100)
                self.assertNotIn(name, complete['analysis']['measurements'])
            self.assertEqual(complete['analysis'], raw)
            complete_state=initialize_focus_adjustment(store=store,base_analysis_run_id=complete['run_id'],maximum_trials=4)
            decision=advance_focus_adjustment(store=store,state=complete_state,analysis_run_id=complete['run_id'])
            self.assertEqual(len(decision['state']['records']),1)
            self.assertEqual(decision['state']['records'][0]['analysis_run_id'],complete['run_id'])
            self.assertFalse(decision['state']['records'][0]['accepted'])
            self.assertEqual(len(complete_state['records']),0)
            saved=calculate(FocusAdjustmentStepRequest(complete['run_id'],complete['run_id'],1_000_000,maximum_trials=4),artifact_store=store)
            self.assertEqual(json.loads((Path(saved['path'])/'state.json').read_text(encoding='utf8')),saved['state'])
            self.assertEqual(store.inspect_run(saved['run_id']),Path(saved['path']))
            self.assertEqual(saved['state']['phase'],'gain_probe')
            self.assertIsNotNone(saved['next_campaign'])
            probe_source=source(store,root/'probe',all_hits=True,campaign_override=saved['next_campaign'])
            probe=publish_focus_analysis(store=store,source_run_id=probe_source,budget_bytes=10_000_000,
                exit_surface_id='oa_focus_exit',focus_surface_id='oa_focus_plane')
            second=publish_focus_adjustment_step(store=store,base_analysis_run_id=complete['run_id'],
                analysis_run_id=probe['run_id'],previous_run_id=saved['run_id'],budget_bytes=1_000_000)
            self.assertEqual(len(second['state']['records']),2)
            self.assertEqual(second['state']['records'][1]['analysis_run_id'],probe['run_id'])
            with patch('msplatform.storage.store.os.replace',side_effect=OSError('injected decision interruption')):
                with self.assertRaisesRegex(OSError,'injected decision') as stopped_decision:
                    publish_focus_adjustment_step(store=store,base_analysis_run_id=complete['run_id'],
                        analysis_run_id=complete['run_id'],maximum_trials=4,budget_bytes=1_000_000)
            stopped_id=next(note.split(': ',1)[1] for note in stopped_decision.exception.__notes__ if note.startswith('Store run_id: '))
            self.assertTrue(store.recover_run_publication(stopped_id))
            self.assertFalse(store.recover_run_publication(stopped_id))
            self.assertEqual(store.run_status(stopped_id)['execution_status'],'succeeded')
            failed=source(store,root/'failed',status='failed')
            with self.assertRaisesRegex(ValueError,'successful source'):
                publish_focus_analysis(store=store,source_run_id=failed,budget_bytes=10_000_000,
                    exit_surface_id='oa_focus_exit',focus_surface_id='oa_focus_plane')

            self.assertEqual((store.inspect_run(valid)/'run_manifest.json').read_bytes(),original_manifest)
            self.assertEqual({name:(original_root/name).read_bytes() for name in original_files},original_files)
            with self.assertRaises((KeyError,ValueError)):
                calculate(FocusTraceAnalysisRequest('foreign-run-not-in-this-store',1_000_000),artifact_store=store)
            with self.assertRaises((KeyError,ValueError)):
                calculate(FocusAdjustmentStepRequest(complete['run_id'],complete['run_id'],1_000_000,previous_run_id='foreign-step-not-in-this-store'),artifact_store=store)
