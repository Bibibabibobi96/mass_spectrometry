"""Published trajectory observations are not manufactured at the pulse boundary."""
import copy
import json
from pathlib import Path
import shutil
import unittest
from msplatform.io.component_particle_state_table import FORMAT, write_component_particle_states
from msplatform.io.simion_single_flight_facts import FORMAT as SINGLE_FACTS_FORMAT, ROLE, write_single_flight_facts
from msplatform.components.orthogonal_accelerator.finite_pulse import admitted_pulse_source_rows
from msplatform.io.paired_pulse_source_table import write_source_table, read_source_table
from msplatform.applications.paired_accelerator_pulse_inputs import select_current_prepulse_states
from msplatform.applications.native_tracing import compile_simion_model
from msplatform.inputs.tracing_author import read_trace_author
from msplatform.contracts.clock import ClockIdentity
from msplatform.execution.terminal_publication import publish_terminal_state
from msplatform.io.manifest_records import file_record
from msplatform.results.artifacts import open_artifact
from tests.contracts import test_simion_trajectory_analysis as trajectory_fixture

class CurrentPairedPulseObservationTests(unittest.TestCase):
    def setUp(self):
        fixture=trajectory_fixture.PublishedTrajectoryAnalysisTests('test_neutral_source_provenance_keeps_exact_legacy_branches_and_fails_closed')
        fixture.setUp(); self.addCleanup(fixture.doCleanups); self.f=fixture
        root=Path(__file__).resolve().parents[2]
        self.model=compile_simion_model(read_trace_author(root/'src/msplatform/examples/oa_split_tof_native_small_v1.json').to_dict()).document
        self.time=self.model['drive']['pulse']['time_us']; self.oa=self.model['geometry']['frontend_geometry']['oa_instance_id']; self.frame=self.model['geometry']['frontend_geometry']['native_frame_id']
        clock=self.model['drive']['clock']; fixture.contract['clock_epoch_id']=clock['clock_epoch_id']
        fixture.write('clock_authority.json',fixture.contract)
        fixture.clock=ClockIdentity(clock['clock_epoch_id'],clock['authority_sha256'])
        fixture.clock_records=dict(clock_authority=file_record(fixture.root/'clock_authority.json'),instrument_epoch=file_record(fixture.root/'instrument_epoch_v1.json'))
        self.provenance=fixture.provenance
        self.provenance['mother_particle_ids']=[7,99,123]
        self.provenance['mother_records']=[row for row in self.provenance['mother_records'] if row['particle_id'] in (7,99,123)]
        self.provenance['mother_fates']=[row for row in self.provenance['mother_fates'] if row['particle_id'] in (7,99,123)]
        self.provenance.update(state_kind='source_birth',target_frame_id=self.frame,clock_epoch_id=clock['clock_epoch_id'],
            clock_authority_sha256=clock['authority_sha256'],clock_records=fixture.clock_records)
        for row in fixture.states+self.provenance['mother_records']:
            row.update(frame_id=self.frame,clock_epoch_id=clock['clock_epoch_id'],particle_weight=1.,instrument_time_us=5.,lineage_age_us=0.,particle_age_us=0.,last_component_elapsed_time_us=0.)
        self.collection=fixture.collection
        self.collection.update(clock_epoch_id=clock['clock_epoch_id'],model_identity_sha256=self.model['model_identity_sha256'],
            native_terminals=[dict(particle_id=pid,instrument_time_us=self.time+1) for pid in (7,99,123)],
            native_shared_states=[dict(particle_id=pid,candidate_time_us=self.time,instrument_time_us=self.time,instance=1,
                x_mm=1.,y_mm=-2.,z_mm=-18.,vx_mm_per_us=1.,vy_mm_per_us=-2.,vz_mm_per_us=3.,kinetic_energy_eV=7.254988756876354)
                for pid in (7,99,123)])
        self.plan={'prepared_model_identity_sha256':self.model['model_identity_sha256'],
            'oatof_instance_id':self.oa,'coordinate_frame':self.frame,
            'accelerator_geometry':self.model['components_resolved'][self.oa]['geometry']}

    def _compact(self, collection, path):
        # The old test supplied only the fields pulse selection happened to use.
        # Publish the full scientific wire now, without changing its test states.
        complete = copy.deepcopy(collection)
        xyz = dict(x_mm=0., y_mm=0., z_mm=0.)
        velocity = dict(vx_mm_per_us=0., vy_mm_per_us=0., vz_mm_per_us=0.)
        complete['native_terminals'] = [
            dict(xyz | velocity, instance=1., raw_line_number=i, **row)
            for i, row in enumerate(collection['native_terminals'], 1)]
        complete['native_shared_states'] = [
            dict(row, event='native_shared_time', raw_line_number=i)
            for i, row in enumerate(collection['native_shared_states'], 1)]
        complete['canonical_events'] = [
            dict(xyz | (velocity if row['event'] != 'detector_crossing' else dict.fromkeys(velocity, '')),
                 kinetic_energy_eV='' if row['event'] == 'detector_crossing' else 0.,
                 pulse_effective_elapsed_us='', pulse_eligibility='not_evaluated',
                 survival_status='observed', **row)
            for row in collection['canonical_events']]
        complete['native_pulse_states'] = []
        return write_single_flight_facts(path, complete, self.provenance['execution_particle_ids'])

    def opened(self):
        f=self.f; f.write('source_provenance.json',self.provenance)
        run=f.root/('published_'+str(len(list(f.root.glob('published_*')))));run.mkdir()
        state_path = f.root / ('canonical_source_states_' + run.name + '.parquet')
        write_component_particle_states(state_path, f.states)
        self.collection['source_provenance_record']=file_record(f.root/'source_provenance.json')
        compact, facts = self._compact(self.collection, state_path.with_name(state_path.stem+'_facts.parquet'))
        f.write('collection.json',compact);f.write('compiled_model.json',self.model)
        f.write('observations.json',dict(observation_times_us=[self.time]))
        data={name:file_record(f.root/filename) for name,filename in [('collection','collection.json'),('source_provenance','source_provenance.json'),
            ('canonical_source_states',state_path.name),('compiled_model','compiled_model.json'),('observations','observations.json')]}
        data[ROLE] = facts
        data.update(f.clock_records)
        manifest=dict(schema_version=2,role='simulation_run_manifest',status='success',inputs={},outputs=list(data.values()),
            products={'trajectory':dict(schema_version=2,kind='trajectory_result',status='complete',metadata=dict(particle_tracer='simion',canonical_source_states_format=FORMAT,
                single_flight_facts_format=SINGLE_FACTS_FORMAT,
                clock={'clock_epoch_id':f.clock.clock_epoch_id,'authority_sha256':f.clock.authority_sha256},
                model_identity_sha256=self.model['model_identity_sha256']),data=data)})
        publish_terminal_state(run,{'status':'success'},manifest)
        return open_artifact(dict(manifest=file_record(run/'run_manifest.json'),product_id='trajectory'),expected_kind='trajectory_result')

    def publish_in_store(self, store):
        source = self.opened()
        with store.inplace_asset('native_stage', 'inert-current-trajectory') as (_asset, asset, _claim, seal):
            run = asset / 'runs/20261202_130002__test__python__current-trajectory'
            run.mkdir(parents=True)
            data = {}
            for name in source.data_records:
                original = source.data_path(name)
                destination = run / original.name
                shutil.copyfile(original, destination)
                data[name] = file_record(destination, source.data_records[name].get('retention_role'))
            config = run / 'run_config.json'
            config.write_text(json.dumps(dict(run_id=run.name, project='instrument_assembly', mode='tracing')), encoding='utf8')
            manifest = dict(schema_version=2, role='simulation_run_manifest', status='success', run_id=run.name,
                            project='instrument_assembly', mode='tracing', run_config=file_record(config), inputs={},
                            outputs=list(data.values()), products={'trajectory': dict(schema_version=2, kind='trajectory_result',
                            status='complete', metadata=source.metadata, data=data)})
            publish_terminal_state(run, {'status': 'success'}, manifest)
            seal()
        return {'manifest': file_record(run / 'run_manifest.json'), 'product_id': 'trajectory'}

    def publish_discovery(self, collection, observations):
        f=self.f
        run=f.root/('discovery_'+str(len(list(f.root.glob('discovery_*')))));run.mkdir()
        def put(name, value):
            path=run/(name+'.json');path.write_text(json.dumps(value),encoding='utf8');return file_record(path)
        provenance=put('source_provenance',self.provenance)
        collection=copy.deepcopy(collection);collection['source_provenance_record']=provenance
        state_path = run / 'canonical_source_states.parquet'
        write_component_particle_states(state_path, f.states)
        compact, facts = self._compact(collection, run/'single_flight_facts.parquet')
        data=dict(source_provenance=provenance, canonical_source_states=file_record(state_path),
                  compiled_model=put('compiled_model',self.model), observations=put('observations',observations),
                  collection=put('collection',compact), field_reference=put('field_reference',collection['field_reference']),
                  **f.clock_records)
        data[ROLE] = facts
        manifest=dict(schema_version=2,role='simulation_run_manifest',status='success',inputs={},outputs=list(data.values()),
            products={'trajectory':dict(schema_version=2,kind='trajectory_result',status='complete',metadata=dict(particle_tracer='simion',canonical_source_states_format=FORMAT,
                single_flight_facts_format=SINGLE_FACTS_FORMAT,
                clock={'clock_epoch_id':f.clock.clock_epoch_id,'authority_sha256':f.clock.authority_sha256},
                model_identity_sha256=self.model['model_identity_sha256']),data=data)})
        publish_terminal_state(run,{'status':'success'},manifest)
        return open_artifact(dict(manifest=file_record(run/'run_manifest.json'),product_id='trajectory'),expected_kind='trajectory_result')

    def test_complete_real_time_cohort_and_fail_closed(self):
        source=self.opened(); selected=select_current_prepulse_states(source,static_plan=self.plan,capture_time_us=self.time)
        self.assertEqual(selected['selected_particle_ids'],[7,99,123]);self.assertEqual(selected['mother_particle_ids'],[7,99,123])
        output=self.f.root/'release.parquet'
        result=admitted_pulse_source_rows(selected)
        record=write_source_table(output,result['rows'],frame_id=self.frame,clock_epoch_id=selected['clock'].clock_epoch_id,source_time_us=self.time)
        rows=read_source_table(record,frame_id=self.frame,clock_epoch_id=selected['clock'].clock_epoch_id,source_time_us=self.time,expected_particle_ids=selected['selected_particle_ids'])
        self.assertEqual([row['particle_id'] for row in rows],[7,99,123])
        for row in rows:
            self.assertEqual([float(row[key]) for key in ('x_mm','y_mm','z_mm')],[1.,-2.,-18.])
            self.assertEqual([float(row[key]) for key in ('vx_m_per_s','vy_m_per_s','vz_m_per_s')],[1000.,-2000.,3000.])
            self.assertEqual((float(row['mass_amu']),int(row['charge_state'])),(100.,1))
        for mode in ('missing','duplicate','foreign','terminal_boundary','model','clock'):
            old=copy.deepcopy(self.collection);plan=copy.deepcopy(self.plan)
            if mode=='missing':self.collection['native_shared_states'].pop()
            elif mode=='duplicate':self.collection['native_shared_states'].append(copy.deepcopy(self.collection['native_shared_states'][0]))
            elif mode=='foreign':self.collection['native_shared_states'][0]['particle_id']=999
            elif mode=='terminal_boundary':self.collection['native_terminals'][0]['instrument_time_us']=self.time
            elif mode=='model':plan['prepared_model_identity_sha256']='0'*64
            else:self.collection['clock_epoch_id']='other'
            with self.subTest(mode=mode),self.assertRaises(ValueError):
                select_current_prepulse_states(self.opened(),static_plan=plan,capture_time_us=self.time)
            self.collection=old
        old_states=copy.deepcopy(self.f.states)
        old_provenance=copy.deepcopy(self.provenance)
        old_collection=copy.deepcopy(self.collection)
        self.f.states[0]['particle_weight']=2.
        self.provenance['mother_records'][0]['particle_weight']=2.
        with self.assertRaisesRegex(ValueError,'unit-weight'):
            select_current_prepulse_states(self.opened(),static_plan=self.plan,capture_time_us=self.time)
        self.f.states=old_states;self.provenance=old_provenance;self.collection=old_collection

    def test_current_trajectory_prepares_same_pulse_and_rejects_bad_time(self):
        from unittest.mock import patch
        from msplatform.applications.paired_accelerator_pulse_inputs import prepare
        from msplatform.applications.paired_static_preparation import prepare as prepare_static
        from tests.contracts.test_paired_current_prepared_model import current_prepared_fixture
        root=self.f.root; ref={'manifest': {'path':'frozen-manifest','bytes':1,'sha256':'0'*64},'product_id':'model'}
        static_request,model_path=current_prepared_fixture(root,ref)
        static_request_path=root/'static_request.json';static_request_path.write_text(__import__('json').dumps(static_request))
        prepare_static(static_request_path,root/'static',prepared_model_path=model_path,prepared_model_reference=ref)
        static_path=root/'static/paired_accelerator_static_field_plan.json'
        manifest=root/'static_manifest.json';manifest.write_text('{}')
        receipt=root/'simion_receipt.json';receipt.write_text('{}')
        static_source=dict(plan=file_record(static_path),model=file_record(model_path),simion_receipt=file_record(receipt),
            manifest=file_record(manifest),source_stage='solved_saved',solution=file_record(receipt))
        source=self.opened(); pulse=self.model['drive']['pulse']; off=self.time+pulse['width_us']
        request=dict(schema_version=2,role='paired_accelerator_pulse_request',static_field_manifest=file_record(manifest),
            source=dict(trajectory=source.reference,instance_id=self.oa,frame_id=self.frame,capture_time_us=self.time),
            observation_times_us=[self.time,off,off+1],numerics=dict(maximum_step_us=.1,relative_tolerance=1e-5,
                absolute_tolerance=1e-6,simion_trajectory_quality=10))
        author=root/'pulse_request.json';author.write_text(__import__('json').dumps(request))
        with patch('msplatform.applications.paired_accelerator_pulse_inputs.read_current_paired_static_field_source',return_value=static_source):
            plan=prepare(author,root/'pulse',trajectory_source=source)
            self.assertEqual(plan['selected_particle_ids'],[7,99,123])
            self.assertEqual(plan['source_time_us'],self.time)
            self.assertEqual(plan['pulse']['off_us'],off)
            self.assertEqual(plan['static_source']['plan'],static_source['plan'])
            request['observation_times_us']=[self.time,off+1]
            author.write_text(__import__('json').dumps(request))
            with self.assertRaises(ValueError):
                prepare(author,root/'bad',trajectory_source=source)
            self.assertFalse((root/'bad/source.parquet').exists())
            request['observation_times_us']=[self.time,off,off+1]
            for name,change in {
                'old_schema':lambda q:q.update(schema_version=1),
                'boolean_schema':lambda q:q.update(schema_version=True),
                'voltage_override':lambda q:q.update(off_electrode_voltages_v={}),
                'duplicate_time':lambda q:q.update(observation_times_us=[self.time,self.time,off,off+1]),
                'no_post_off':lambda q:q.update(observation_times_us=[self.time,off]),
                'bad_control':lambda q:q['numerics'].update(maximum_step_us=0.),
                'quality_bool':lambda q:q['numerics'].update(simion_trajectory_quality=True),
                'quality_string':lambda q:q['numerics'].update(simion_trajectory_quality='10'),
                'quality_high':lambda q:q['numerics'].update(simion_trajectory_quality=501),
                'wrong_frame':lambda q:q['source'].update(frame_id='other'),
                'wrong_instance':lambda q:q['source'].update(instance_id='other'),
                'wrong_reference':lambda q:q['source']['trajectory']['manifest'].update(sha256='0'*64),
            }.items():
                bad=copy.deepcopy(request);change(bad);author.write_text(json.dumps(bad))
                with self.subTest(name=name),self.assertRaises((ValueError,TypeError)):
                    prepare(author,root/('bad_'+name),trajectory_source=source)
                self.assertFalse((root/('bad_'+name)/'source.parquet').exists())
            author.write_text(json.dumps(request))
            for name,prefix in [('duplicate','"schema_version":2,'),('nan','"extra":NaN,'),('inf','"extra":Infinity,')]:
                original=author.read_text();author.write_text('{'+prefix+original.lstrip()[1:])
                with self.subTest(name=name),self.assertRaises(ValueError):
                    prepare(author,root/('bad_json_'+name),trajectory_source=source)
                self.assertFalse((root/('bad_json_'+name)).exists())
                author.write_text(json.dumps(request))

    def test_selected_discovery_rechecks_pilot_and_uses_actual_winner_states(self):
        from msplatform.adapters.simion.model_types import CompiledPreparedModel
        from msplatform.applications.native_tracing_admission import resolve_discovery_selection
        from msplatform.analysis.pulse_selection import _capture_bounds
        from msplatform.adapters.simion.prepared_model import model_geometry
        model=CompiledPreparedModel(json.dumps(self.model)); bounds=_capture_bounds(model_geometry(model).frontend_geometry)
        times=[self.time,self.time+1.]; author=dict(mode='discover',width_us=self.model['drive']['pulse']['width_us'],candidate_times_us=times)
        phase=dict(phase='discovery',author=author)
        field_path=self.f.root/'field_manifest.json';field_path.write_text('{}')
        field={'manifest':file_record(field_path),'product_id':'field'}
        pilot_collection=copy.deepcopy(self.collection)
        pilot_collection.update(pulse_discovery=phase,effective_flight={'pulse':{'mode':'held_off'}},field_reference=field,
            canonical_events=[dict(event='source_release',particle_id=pid,instrument_time_us=5.) for pid in (7,99,123)],
            native_terminals=[dict(particle_id=pid,instrument_time_us=times[-1]+1.) for pid in (7,99,123)])
        pilot_collection['native_shared_states']=[]
        for time in times:
            for pid in (7,99,123):
                eligible=pid==7 or (pid==99 and time==times[1])
                pilot_collection['native_shared_states'].append(dict(particle_id=pid,candidate_time_us=time,instrument_time_us=time,
                    instance=1,x_mm=bounds['x']['center_mm'] if eligible else bounds['x']['maximum_mm']+1,
                    y_mm=bounds['y']['center_mm'],z_mm=bounds['z']['center_mm'],
                    vx_mm_per_us=1.,vy_mm_per_us=-2.,vz_mm_per_us=3.,kinetic_energy_eV=7.254988756876354))
        pilot=self.publish_discovery(pilot_collection,dict(pulse_discovery=phase,observation_times_us=times))
        discovery=dict(phase='selected',author=author,pilot=pilot.reference)
        checked=resolve_discovery_selection({**discovery,'pilot':pilot},model,field_manifest_record=field['manifest'],
            field_product_id='field',provenance=self.provenance)
        self.assertEqual(checked['effective_pulse']['time_us'],times[1])
        self.assertEqual(checked['decision']['selection']['selected']['eligible_ids'],[7,99])
        selected=copy.deepcopy(pilot_collection)
        selected.update(pulse_discovery=discovery,discovery_resolution=checked,effective_flight={'pulse':checked['effective_pulse']},
            native_shared_states=[row for row in pilot_collection['native_shared_states'] if row['candidate_time_us']==times[1]])
        source=self.publish_discovery(selected,dict(pulse_discovery=discovery,observation_times_us=[times[1]]))
        actual=select_current_prepulse_states(source,static_plan=self.plan,capture_time_us=times[1],discovery_pilot=pilot)
        self.assertEqual(actual['selected_particle_ids'],[7,99]);self.assertEqual(actual['mother_particle_ids'],[7,99,123])
        self.assertFalse(actual['decision']['selection_uses_future_terminal_outcome'])
        from unittest.mock import patch
        from msplatform.applications.paired_accelerator_pulse_inputs import prepare
        from msplatform.applications.paired_static_preparation import prepare as prepare_static
        from tests.contracts.test_paired_current_prepared_model import current_prepared_fixture
        root=self.f.root; ref={'manifest': {'path':'frozen-manifest','bytes':1,'sha256':'0'*64},'product_id':'model'}
        static_request,model_path=current_prepared_fixture(root,ref)
        static_author=root/'static_author.json';static_author.write_text(json.dumps(static_request))
        prepare_static(static_author,root/'static',prepared_model_path=model_path,prepared_model_reference=ref)
        static_path=root/'static/paired_accelerator_static_field_plan.json'
        manifest=root/'static_manifest.json';manifest.write_text('{}')
        receipt=root/'simion_receipt.json';receipt.write_text('{}')
        static_source=dict(plan=file_record(static_path),model=file_record(model_path),simion_receipt=file_record(receipt),
            manifest=file_record(manifest),source_stage='solved_saved',solution=file_record(receipt))
        off=times[1]+author['width_us']
        request=dict(schema_version=2,role='paired_accelerator_pulse_request',static_field_manifest=file_record(manifest),
            source=dict(trajectory=source.reference,instance_id=self.oa,frame_id=self.frame,capture_time_us=times[1]),
            observation_times_us=[times[1],off,off+1],numerics=dict(maximum_step_us=.1,relative_tolerance=1e-5,
                absolute_tolerance=1e-6,simion_trajectory_quality=10))
        request_path=root/'selected_author.json';request_path.write_text(json.dumps(request))
        with patch('msplatform.applications.paired_accelerator_pulse_inputs.read_current_paired_static_field_source',return_value=static_source):
            result=prepare(request_path,root/'selected',trajectory_source=source,discovery_pilot=pilot)
        self.assertEqual(result['selected_particle_ids'],[7,99])
        self.assertEqual(result['uncontinued_mother_particle_ids'],[123])
        self.assertEqual(result['selection_basis'],'detector_blind_discovery_winner')
        self.assertEqual(result['pulse'],dict(on_us=times[1],off_us=off))
        from msplatform.applications.paired_accelerator_pulse import _read_pulse_source
        for key in ('manifest','collection','observations','compiled_model','source_provenance',ROLE):
            self.assertIn('discovery_pilot_'+key,result['input_records'])
        for prefix, producer in (('trajectory', source), ('discovery_pilot', pilot)):
            frozen = result['input_records'][prefix+'_'+ROLE]
            self.assertEqual(frozen['sha256'], producer.data_records[ROLE]['sha256'])
            self.assertEqual(frozen['retention_role'], 'required_evidence')
            self.assertNotEqual(Path(frozen['path']), producer.data_path(ROLE))
        actual_selection, _ = _read_pulse_source(result)
        self.assertEqual([row['particle_id'] for row in actual_selection['selected_rows']], [7,99])
        for prefix in ('trajectory', 'discovery_pilot'):
            key = prefix+'_'+ROLE
            with self.subTest(prefix=prefix):
                missing = copy.deepcopy(result)
                missing['input_records'].pop(key)
                with self.assertRaisesRegex(ValueError, 'lacks its single-flight facts'):
                    _read_pulse_source(missing)
                swapped = copy.deepcopy(result)
                other = 'discovery_pilot' if prefix == 'trajectory' else 'trajectory'
                swapped['input_records'][key] = result['input_records'][other+'_'+ROLE]
                with self.assertRaisesRegex(ValueError, 'identity differs'):
                    _read_pulse_source(swapped)
        for mode in ('missing_pilot','wrong_time','bad_resolution','missing_winner_state','field_mismatch','winner_outside'):
            bad=copy.deepcopy(selected);bad_pilot=pilot;time=times[1]
            if mode=='missing_pilot':bad_pilot=None
            elif mode=='wrong_time':time=times[0]
            elif mode=='bad_resolution':bad['discovery_resolution']['decision']['selection']['selected']['eligible_ids']=[7]
            elif mode=='field_mismatch':bad['field_reference']['product_id']='other'
            elif mode=='winner_outside':bad['native_shared_states'][0]['x_mm']=bounds['x']['maximum_mm']+1
            else:bad['native_shared_states']=[row for row in bad['native_shared_states'] if row['particle_id']!=99]
            changed=self.publish_discovery(bad,dict(pulse_discovery=discovery,observation_times_us=[times[1]]))
            with self.subTest(mode=mode),self.assertRaises(ValueError):
                select_current_prepulse_states(changed,static_plan=self.plan,capture_time_us=time,discovery_pilot=bad_pilot)
        pilot.data_locations['collection'].write_text('{}',encoding='utf8')
        with self.assertRaises((ValueError,AssertionError)):
            select_current_prepulse_states(source,static_plan=self.plan,capture_time_us=times[1],discovery_pilot=pilot)
