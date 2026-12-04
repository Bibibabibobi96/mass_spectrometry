"""Current paired pulse input tests; all vendor artifacts are explicit inert fixtures."""
from __future__ import annotations

import copy
import csv
import json
from contextlib import ExitStack
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.applications.paired_accelerator_pulse import _hold_pulse_sources
from msplatform.applications.paired_accelerator_pulse_inputs import prepare, guard_current_static_field
from msplatform.contracts.particle_physics import AMU_KG
from msplatform.io.manifest_records import file_record
from msplatform.io.strict_json import StrictJsonError
from msplatform.results.single_reflection_source import select_timed_pre_pulse_states
from msplatform.storage import ArtifactStore

ROOT=Path(__file__).resolve().parents[3]

class PairedPulsePreparationTests(unittest.TestCase):
    def fixture(self, root: Path, *, artifact_store=None, particle_ids=None):
        from tests.assembly.paired_accelerator.test_paired_pulse_current_static_source import PairedPulseCurrentStaticTests
        case=PairedPulseCurrentStaticTests();self.addCleanup(case.doCleanups)
        path,author,producer,model,_=case.fixture(root,artifact_store=artifact_store,particle_ids=particle_ids)
        return path,author,producer,model

    def run_prepare(self,root,author,output,*,author_bytes=None,store=None,base=None):
        path=root/'selected_author.json';path.write_text(json.dumps(author) if author_bytes is None else author_bytes,encoding='utf8')
        store=store or ArtifactStore(root/'current_store')
        with ExitStack() as held:
            held.enter_context(guard_current_static_field(store,author['static_field_manifest']))
            trajectory,pilot=_hold_pulse_sources(held,store,author,set())
            return prepare(path,output,trajectory_source=trajectory,discovery_pilot=pilot,source_base_dir=base)

    def test_current_store_source_preserves_complete_cohort_clock_voltage_and_6d(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);_,author,producer,model=self.fixture(root)
            before={p:p.read_bytes() for p in (producer/'collection.json',producer/'source_provenance.json',model)}
            with patch('subprocess.Popen',side_effect=AssertionError('no native process')):
                plan=self.run_prepare(root,author,root/'out')
            self.assertEqual(plan['selected_particle_ids'],[7,99,123])
            self.assertEqual(plan['original_mother_particle_ids'],[7,99,123])
            self.assertEqual(plan['original_birth_times_us'],{'7':5.,'99':5.,'123':5.})
            self.assertEqual(plan['mass_kg'],100.*AMU_KG)
            self.assertEqual(plan['source_time_us'],author['source']['capture_time_us'])
            self.assertEqual(len(plan['off_electrode_voltages_v']),25)
            self.assertTrue(all(v==0 for v in plan['off_electrode_voltages_v'].values()))
            self.assertEqual(plan['selection_basis'],'all_actual_live_pulse_time_observations')
            from msplatform.io.paired_pulse_source_table import read_source_table
            rows=read_source_table(plan['source_table'],frame_id=plan['frame_id'],clock_epoch_id=plan['clock_epoch_id'],source_time_us=plan['source_time_us'],expected_particle_ids=plan['selected_particle_ids'])
            self.assertEqual([int(row['particle_id']) for row in rows],[7,99,123])
            for row in rows:
                self.assertEqual([float(row[k]) for k in ('x_mm','y_mm','z_mm')],[1.,-2.,-18.])
                self.assertEqual([float(row[k]) for k in ('vx_m_per_s','vy_m_per_s','vz_m_per_s')],[1000.,-2000.,3000.])
            for path,content in before.items():self.assertEqual(path.read_bytes(),content)
            self.assertEqual(plan['input_records']['trajectory_manifest']['sha256'],author['source']['trajectory']['manifest']['sha256'])

    def test_public_sparse_source_feeds_both_native_materializers(self):
        from msplatform.adapters.comsol.paired_pulse import materialize_comsol_task
        from msplatform.applications.paired_accelerator_pulse import materialize_simion_batches
        from msplatform.io.paired_pulse_source_table import read_source_table
        for ids in ([41,7], [7,41]):
            with self.subTest(ids=ids), tempfile.TemporaryDirectory() as directory:
                root=Path(directory);_,author,_,_=self.fixture(root,particle_ids=ids)
                plan=self.run_prepare(root,author,root/'out')
                plan_path=root/'out/paired_accelerator_pulse_plan.json'
                rows=read_source_table(plan['source_table'],frame_id=plan['frame_id'],clock_epoch_id=plan['clock_epoch_id'],source_time_us=plan['source_time_us'],expected_particle_ids=ids)
                task=materialize_comsol_task(plan_path,root/'native/comsol',ROOT)
                with Path(task['source_wire']).open(newline='',encoding='utf8') as stream:
                    wire=list(csv.DictReader(stream))
                self.assertEqual([int(row['particle_id']) for row in wire],ids)
                for expected,actual in zip(rows,wire,strict=True):
                    for key,value in expected.items():
                        self.assertEqual(int(actual[key]) if type(value) is int else float(actual[key]),value)
                field=json.loads(Path(plan['input_records']['simion_field_source']['path']).read_text())['field_record']['path']
                seed=ROOT/'src/msplatform/adapters/simion/resources/1_instance_seed.iob'
                tasks=materialize_simion_batches(plan_path,root/'native/simion',[ids],field_pa=Path(field),code_root=ROOT,seed_iob=seed)
                fly=Path(tasks[0]['paths']['paired_pulse.fly2']).read_text()
                self.assertEqual(tasks[0]['particle_ids'],ids)
                self.assertEqual(fly.count('standard_beam {'),len(ids))
                self.assertEqual(fly.count('mass = 100, charge = 1'),len(ids))
                self.assertEqual(fly.count('position = vector(1, -2, -18)'),len(ids))
                self.assertEqual(fly.count('velocity = vector(1, -2, 3)'),len(ids))
                self.assertEqual(tasks[0]['original_birth_times_us'],plan['original_birth_times_us'])
                self.assertEqual(tasks[0]['clock_epoch_id'],plan['clock_epoch_id'])
                self.assertFalse((root/'out/source.csv').exists())
                self.assertNotIn('source_csv',plan)

    def test_private_source_wire_cleanup_requires_stopped_writer(self):
        from msplatform.applications.paired_accelerator_pulse import _remove_private_source_wire
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); wire=root/'pulse-source-wire.csv'
            for writer_unknown, host_unknown in ((True,False),(False,True)):
                wire.write_text('private native wire')
                _remove_private_source_wire(root,writer_unknown=writer_unknown,host_unknown=host_unknown)
                self.assertTrue(wire.exists())
            _remove_private_source_wire(root,writer_unknown=False,host_unknown=False)
            self.assertFalse(wire.exists())
            _remove_private_source_wire(root,writer_unknown=False,host_unknown=False)

    def test_strict_json_bom_and_numeric_controls(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);_,author,_,_=self.fixture(root)
            for name,prefix in [('duplicate','"schema_version":2,'),('duplicate_nested','"unused":{"x":1,"x":2},'),
                                ('nan','"unused":NaN,'),('inf','"unused":Infinity,'),('overflow','"unused":1e999,')]:
                payload='{'+prefix+json.dumps(author).lstrip()[1:]
                with self.subTest(name=name),self.assertRaises(StrictJsonError):
                    self.run_prepare(root,author,root/name,author_bytes=payload)
                self.assertFalse((root/name).exists())
            payload='\ufeff'+json.dumps(author)
            result=self.run_prepare(root,author,root/'bom',author_bytes=payload)
            self.assertEqual(result['selected_particle_ids'],[7,99,123])
            for value in (True,'0.1',None,10**1000):
                changed=copy.deepcopy(author);changed['numerics']['maximum_step_us']=value
                with self.subTest(value=type(value).__name__),self.assertRaises((ValueError,TypeError,OverflowError)):
                    self.run_prepare(root,changed,root/('bad_'+type(value).__name__))

    def test_author_schema_time_quality_and_identity_fail_before_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);_,author,_,_=self.fixture(root);start=author['source']['capture_time_us'];off=author['observation_times_us'][1]
            changes={
                'old_schema':lambda q:q.update(schema_version=1), 'bool_schema':lambda q:q.update(schema_version=True),
                'voltage_override':lambda q:q.update(off_electrode_voltages_v={}),
                'missing_off':lambda q:q.update(observation_times_us=[start,off+1]),
                'duplicated':lambda q:q.update(observation_times_us=[start,start,off,off+1]),
                'reset_time':lambda q:q.update(observation_times_us=[0.,start,off,off+1]),
                'no_post_off':lambda q:q.update(observation_times_us=[start,off]),
                'zero_step':lambda q:q['numerics'].update(maximum_step_us=0.),
                'missing_quality':lambda q:q['numerics'].pop('simion_trajectory_quality'),
                'quality_bool':lambda q:q['numerics'].update(simion_trajectory_quality=True),
                'quality_fraction':lambda q:q['numerics'].update(simion_trajectory_quality=1.5),
                'quality_string':lambda q:q['numerics'].update(simion_trajectory_quality='10'),
                'quality_low':lambda q:q['numerics'].update(simion_trajectory_quality=-501),
                'quality_high':lambda q:q['numerics'].update(simion_trajectory_quality=501),
                'frame':lambda q:q['source'].update(frame_id='other'),
                'instance':lambda q:q['source'].update(instance_id='other'),
                'wrong_capture':lambda q:q['source'].update(capture_time_us=start+1),
                'wrong_source':lambda q:q['source']['trajectory']['manifest'].update(sha256='0'*64),
            }
            for name,change in changes.items():
                changed=copy.deepcopy(author);change(changed)
                with self.subTest(name=name),self.assertRaises((ValueError,TypeError,AssertionError)):
                    self.run_prepare(root,changed,root/name)
                self.assertFalse((root/name/'source.parquet').exists())

    def test_quality_valid_extremes_keep_original_scientific_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);_,author,_,_=self.fixture(root);values=[]
            for quality in (-500,-1,0,1,500):
                changed=copy.deepcopy(author);changed['numerics']['simion_trajectory_quality']=quality
                plan=self.run_prepare(root,changed,root/('quality_'+str(quality)))
                self.assertEqual(plan['numerics']['simion_trajectory_quality'],quality)
                values.append(Path(plan['source_table']['path']).read_bytes())
            self.assertTrue(all(value==values[0] for value in values))

    def test_frozen_author_uses_explicit_original_static_base(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);_,author,_,_=self.fixture(root)
            source=author['static_field_manifest']['path'];author['static_field_manifest']['path']=str(Path(source).relative_to(root))
            path=root/'frozen/request.json';path.parent.mkdir();path.write_text(json.dumps(author),encoding='utf8')
            original=path.read_bytes();store=ArtifactStore(root/'current_store')
            absolute=dict(author['static_field_manifest'],path=source)
            with ExitStack() as held:
                held.enter_context(guard_current_static_field(store,absolute))
                trajectory,pilot=_hold_pulse_sources(held,store,author,set())
                plan=prepare(path,root/'moved',trajectory_source=trajectory,discovery_pilot=pilot,source_base_dir=root)
                self.assertEqual(plan['selected_particle_ids'],[7,99,123])
                with self.assertRaises((ValueError,FileNotFoundError)):
                    prepare(path,root/'wrong',trajectory_source=trajectory,discovery_pilot=pilot,source_base_dir=path.parent)
            self.assertEqual(path.read_bytes(),original)

    def test_optional_original_100_particle_records_are_read_only(self):
        runs=ROOT.parent/'artifacts/projects/instrument_assembly/runs'
        producer=runs/'20261025_110745__sim__simion__single-reflection-flight'
        static=runs/'20261025_235338__sim__cross__paired-accelerator-static-field'
        collection_path=producer/'results/single_reflection/baseline/collection.json'
        if not all(path.is_file() for path in (producer/'run_manifest.json',static/'run_manifest.json',collection_path)):
            self.skipTest('optional frozen original 110745/235338 evidence is not installed')
        before={p:file_record(p) for p in (producer/'run_manifest.json',static/'run_manifest.json',collection_path)}
        selected=select_timed_pre_pulse_states(json.loads(collection_path.read_text(encoding='utf-8-sig')))
        self.assertEqual(len(selected['mother_particle_ids']),100)
        self.assertEqual(len(selected['selected_particle_ids']),100)
        for path,record in before.items():self.assertEqual(file_record(path),record)

    def test_current_saved_model_metadata_rejects_bvp_drift_without_payload_reads(self):
        from msplatform.adapters.comsol.paired_static_model import load_paired_static_model_source
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);_,author,_,model=self.fixture(root)
            manifest=Path(author['static_field_manifest']['path'])
            plan_path=manifest.parent/'inputs/bvp/paired_accelerator_static_field_plan.json'
            plan=json.loads(plan_path.read_text(encoding='utf8'))
            before={path:file_record(path) for path in (manifest,plan_path,model)}
            original_open=Path.open
            def no_native_payload(path,*args,**kwargs):
                if path.suffix.lower() in ('.mph','.pa','.pa0','.pa#'):
                    raise AssertionError('historical metadata admission opened a native solver payload')
                return original_open(path,*args,**kwargs)
            with patch.object(Path,'open',no_native_payload):
                source=load_paired_static_model_source(manifest,manifest,expected_plan=plan)
                self.assertEqual(Path(source['model']['path']),model)
                for name in ('voltage','geometry','mesh','version'):
                    changed=copy.deepcopy(plan)
                    if name=='voltage':
                        key=next(iter(changed['static_on_electrode_voltages_v']))
                        changed['static_on_electrode_voltages_v'][key]+=1
                    elif name=='geometry':changed['accelerator_geometry']['shield_outer_width_mm']+=.25
                    elif name=='mesh':changed['numerical_domain']['comsol_mesh']['electrode_boundary_maximum_element_size_mm']*=1.1
                    else:changed['schema_version']=2
                    with self.subTest(name=name),self.assertRaises(ValueError):
                        load_paired_static_model_source(manifest,manifest,expected_plan=changed)
            for path,record in before.items():self.assertEqual(file_record(path),record)

    def test_published_current_source_rejects_bad_clock_species_energy_and_first_gap(self):
        from msplatform.applications.paired_static_preparation import prepare as prepare_static
        from tests.contracts.test_paired_current_prepared_model import current_prepared_fixture
        from tests.contracts.test_paired_current_pulse_observation import CurrentPairedPulseObservationTests
        for mode in ('clock','charge','energy','outside_first_gap'):
            with self.subTest(mode=mode):
                witness=CurrentPairedPulseObservationTests();witness.setUp()
                try:
                    root=witness.f.root
                    ref={'manifest':{'path':'inert-manifest','bytes':1,'sha256':'0'*64},'product_id':'model'}
                    static_request,model=current_prepared_fixture(root,ref)
                    static_author=root/'static_author.json';static_author.write_text(json.dumps(static_request))
                    prepare_static(static_author,root/'static',prepared_model_path=model,prepared_model_reference=ref)
                    static_path=root/'static/paired_accelerator_static_field_plan.json'
                    manifest=root/'static_manifest.json';manifest.write_text('{}')
                    receipt=root/'simion_receipt.json';receipt.write_text('{}')
                    static_source=dict(plan=file_record(static_path),model=file_record(model),simion_receipt=file_record(receipt),
                        manifest=file_record(manifest),source_stage='solved_saved',solution=file_record(receipt))
                    if mode=='clock':witness.collection['clock_epoch_id']='other'
                    elif mode=='charge':
                        for row in witness.f.states+witness.provenance['mother_records']:row['charge_state']=0
                        witness.collection['original_mother']['mother_records']=copy.deepcopy(witness.provenance['mother_records'])
                    elif mode=='energy':witness.collection['native_shared_states'][0]['kinetic_energy_eV']+=10.
                    else:witness.collection['native_shared_states'][0]['z_mm']=witness.plan['accelerator_geometry']['grid1_z_mm']+1.
                    source=witness.opened();off=witness.time+witness.model['drive']['pulse']['width_us']
                    author=dict(schema_version=2,role='paired_accelerator_pulse_request',static_field_manifest=file_record(manifest),
                        source=dict(trajectory=source.reference,instance_id=witness.oa,frame_id=witness.frame,capture_time_us=witness.time),
                        observation_times_us=[witness.time,off,off+1],numerics=dict(maximum_step_us=.1,relative_tolerance=1e-5,
                            absolute_tolerance=1e-6,simion_trajectory_quality=10))
                    path=root/'pulse.json';path.write_text(json.dumps(author));output=root/'rejected'
                    with patch('msplatform.applications.paired_accelerator_pulse_inputs.read_current_paired_static_field_source',return_value=static_source):
                        with self.assertRaises((ValueError,TypeError)):
                            prepare(path,output,trajectory_source=source)
                    self.assertFalse((output/'source.parquet').exists());self.assertFalse((output/'source_metadata.json').exists())
                finally:
                    witness.doCleanups()
