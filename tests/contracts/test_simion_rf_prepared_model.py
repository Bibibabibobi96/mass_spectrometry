"""Independent RF unsolved-model contracts and explicitly inert owner transport."""

from msplatform.applications.capability_planning import compile_admitted_simion_geometry as compile_assembly_geometry
import copy
from dataclasses import asdict
import sys
from types import SimpleNamespace
import json
import math
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tests.contracts.test_simion_geometry_compiler import independent_rf_inputs
from tests.contracts import test_simion_model_execution as fixture
from msplatform.applications import simion_operations as simion
from msplatform.adapters.simion import prepared_model as model_api
from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model, project_admitted_resolved_drive
from msplatform.applications import simion_model_execution as model_execution
from msplatform.adapters.simion.native_plans import plan_model_preparation
from msplatform.adapters.simion.resources import native_resource_path, structural_seed_path
from msplatform.io.clock_authority import validate_clock_authority
from msplatform.execution.resources import resource_path
from msplatform.io.manifest_records import file_record
from msplatform import capabilities


def rf_inputs():
    assembly, numerics = independent_rf_inputs()
    compiled = compile_assembly_geometry(assembly, numerics=numerics)
    components = {name: compiled.components_resolved[name] for name in compiled.frontend_geometry['composition_plan']['scope']['instance_ids']}
    clock = dict(clock_epoch_id='RF_fixture_epoch', authority_sha256='A'*64, phase_reference_instrument_time_us=0.)
    drive = project_admitted_resolved_drive(compiled, components, clock=clock)
    return compiled, components, drive


def clock_reference():
    from importlib.resources import files
    root = Path(str(files('msplatform.examples')))
    path = root / 'instrument_clock_authority_v1.json'
    contract = json.loads(path.read_text(encoding='utf-8'))
    return dict(contract=file_record(path,'required_evidence'),
        authority=file_record(root / contract['authority']['path'],'required_evidence'), data_root=str(root))


def assets_at(root, compiled):
    result = {}
    root.mkdir(parents=True)
    for name in compiled.frontend_gems:
        entries = {}
        for label, suffix in [('raw_geometry','.pa#'),('fractional_surface','.pa-surf'),('surface_witnesses','_surface.parquet')]:
            path = root / (name+suffix)
            if label == 'surface_witnesses':
                from msplatform.io.simion_surface_samples import write_surface_samples
                write_surface_samples(path, [(0, 0, 0, 0.25, None, None)])
            else:
                path.write_bytes(('INERT_NOT_NATIVE_'+label).encode())
            entries[label] = file_record(path, 'required_evidence' if label=='surface_witnesses' else 'solver_native_binary')
        result[name] = dict(raw_record=entries['raw_geometry'],surface_records=[entries['fractional_surface']],witness_record=entries['surface_witnesses'])
    return result


def inert_rf_session(root, source):
    root.mkdir(parents=True)
    session=fixture._InertModelSession(root,source)
    original=session.run_process
    def process(operation_id,**kwargs):
        original(operation_id,**kwargs)
        if operation_id in ('build_model','verify_model'):
            ordinal=session.expected_operation_ids.index(operation_id)+1
            marker='BUILD' if operation_id=='build_model' else 'READBACK'
            (session.log_dir/f'operation_{ordinal:04d}.stdout.log').write_text('INDEPENDENT_RF_MODEL_'+marker+'=PASS')
    session.run_process=process
    return session


class RfPreparedModelTests(unittest.TestCase):
    def test_actual_groups_frame_and_domain_targets_have_no_fake_tof_or_pulse(self):
        compiled, components, drive = rf_inputs()
        before = copy.deepcopy((compiled,components,drive))
        document = compile_admitted_prepared_model(compiled,components,drive=drive,physics=model_api.RF_PHYSICS).document
        self.assertEqual((compiled,components,drive),before)
        self.assertEqual(document['native_frame_id'],'rf_test_global')
        self.assertNotIn('pulse',document['drive'])
        self.assertNotIn('downstream_geometry',document)
        self.assertNotIn('pulse_voltage_policy_id',document['physics'])
        self.assertEqual(document['field_status'],'not_solved')
        self.assertEqual(document['source_status'],'not_requested')
        for row in document['native_drive_rows']:
            name,group=row['instance_id'],row['electrode_group_id']
            self.assertEqual(row['native_targets'],[dict(domain=name,electrode_id=compiled.frontend_geometry['electrode_bindings'][name][group])])
        self.assertEqual(set(document['drive']['groups']),{'first','second'})

    def test_mapping_permutations_and_malformed_real_drives_fail_at_same_compiler(self):
        compiled,components,drive=rf_inputs()
        assembly,numerics=independent_rf_inputs()
        numerics['electrode_group_native_ids']={name:{group:127-eid for group,eid in values.items()}
            for name,values in compiled.frontend_geometry['electrode_bindings'].items()}
        permuted=compile_assembly_geometry(assembly,numerics=numerics)
        remapped=compile_admitted_prepared_model(permuted,components,drive=drive,physics=model_api.RF_PHYSICS).document
        for row in remapped['native_drive_rows']:
            self.assertEqual(row['native_targets'][0]['electrode_id'],numerics['electrode_group_native_ids'][row['instance_id']][row['electrode_group_id']])
        for mutation in ('pulse','missing_group','polarity','frequency','stale_geometry'):
            current=copy.deepcopy(drive)
            geometry=copy.deepcopy(compiled)
            if mutation=='pulse': current['pulse']=dict(mode='held_off')
            elif mutation=='missing_group': current['groups']['first'].pop(next(iter(current['groups']['first'])))
            elif mutation=='polarity':
                row=next(value for value in current['groups']['first'].values() if value['kind']=='rf')
                row['polarity'] *= -1
            elif mutation=='frequency':
                row=next(value for value in current['groups']['first'].values() if value['kind']=='rf')
                row['frequency_hz']=0
            else: geometry.frontend_geometry['numerical_domains']['first']['instance_origin_mm']['x']+=1
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                compile_admitted_prepared_model(geometry,components,drive=current,physics=model_api.RF_PHYSICS)

    def test_one_geometry_admission_per_public_projection_and_compile(self):
        compiled, components, drive = rf_inputs()
        from msplatform.applications import prepared_model_admission

        original = prepared_model_admission.validate_independent_geometry
        with patch.object(prepared_model_admission, 'validate_independent_geometry', wraps=original) as admission:
            projected = project_admitted_resolved_drive(compiled, components, clock=drive['clock'])
            self.assertEqual(admission.call_count, 1)
            self.assertEqual(projected, drive)
        with patch.object(prepared_model_admission, 'validate_independent_geometry', wraps=original) as admission:
            expected = compile_admitted_prepared_model(compiled, components, drive=drive, physics=model_api.RF_PHYSICS)
            self.assertEqual(admission.call_count, 1)
        self.assertEqual(expected.document['drive'], drive)
        with self.assertRaises(ValueError):
            compile_admitted_prepared_model(compiled, components, drive={'clock': drive['clock']}, physics=model_api.RF_PHYSICS)
        shifted=copy.deepcopy(drive); shifted['clock']['phase_reference_instrument_time_us']=1.
        with self.assertRaises(ValueError):
            compile_admitted_prepared_model(compiled, components, drive=shifted, physics=model_api.RF_PHYSICS)
        with self.assertRaisesRegex(ValueError, 'requires application drive admission'):
            model_api.compile_prepared_model(compiled, components, drive=drive, physics=model_api.RF_PHYSICS,
                canonical_plan=compiled.frontend_geometry['composition_plan'])
        for mutation in ('gem', 'plan', 'component', 'wrong_provider'):
            geometry=copy.deepcopy(compiled); selected=copy.deepcopy(components)
            if mutation == 'gem': geometry.frontend_gems['first'] += '\n# tampered'
            elif mutation == 'plan': geometry.frontend_geometry['composition_plan']['scope']['instance_ids'] = []
            elif mutation == 'component':
                selected['first']['geometry_mm']['numerical_domain']['radius_mm'] += 1.
            else:
                geometry.frontend_geometry['role'] = 'simion_independent_oa_geometry'
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                compile_admitted_prepared_model(geometry, selected, drive=drive, physics=model_api.RF_PHYSICS)

    def test_capability_uses_the_actual_rf_compiler_and_never_claims_native(self):
        compiled,components,drive=rf_inputs()
        arguments=dict(compiled=compiled,components_resolved=components,drive=drive,physics=model_api.RF_PHYSICS)
        result=capabilities.capabilities(dict(schema_version=1,operation='prepare_model',arguments=arguments))
        self.assertEqual(result['contract_status'],'accepted')
        self.assertEqual(result['validator'],'msplatform.applications.capability_planning.plan_simion_model')
        self.assertEqual(result['native_qualification'],'not_granted')
        arguments['drive']=dict(drive,pulse=dict(mode='held_off'))
        result=capabilities.capabilities(dict(schema_version=1,operation='prepare_model',arguments=arguments))
        self.assertNotEqual(result['contract_status'],'accepted')

    def test_plan_retains_both_native_companions_pose_and_only_three_operations(self):
        compiled,components,drive=rf_inputs()
        model=compile_admitted_prepared_model(compiled,components,drive=drive,physics=model_api.RF_PHYSICS)
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            assets=assets_at(root/'source',compiled)
            seed=file_record(structural_seed_path(2),'required_evidence')
            plan=plan_model_preparation(model,geometry_assets=assets,run_directory=root/'run',seed_record=seed,native_path_resource=resource_path('native_run_path.lua'))
            self.assertEqual([op['operation_id'] for op in plan.operations],['materialize_geometry','build_model','verify_model'])
            self.assertEqual(len(plan.input_copies),7)
            self.assertEqual(sum(row['destination'].endswith('_surface.parquet') for row in plan.input_copies),2)
            self.assertTrue(all('refine' not in op['arguments'] and 'fly' not in op['arguments'] for op in plan.operations[1:]))
            spec=plan.materializations[str(root/'run/inputs/geometry_iob.lua')]
            self.assertIn('independent_rf_geometry_iob_build',spec)
            self.assertIn('surface_witnesses',spec)
            self.assertIn('rotation',spec)
            for name in ('first','second'):
                self.assertIn(name,spec)
            bad=copy.deepcopy(assets)
            del bad['first']['witness_record']
            with self.assertRaisesRegex(ValueError,'explicit raw and surface records'):
                plan_model_preparation(model,geometry_assets=bad,run_directory=root/'other',seed_record=seed,native_path_resource=resource_path('native_run_path.lua'))

    @unittest.skipUnless(fixture.LUA.is_file(), "standalone Lua interpreter unavailable")
    def test_actual_lua_rf_readback_does_not_initialize_any_pulse(self):
        compiled,components,drive=rf_inputs()
        for groups in drive['groups'].values():
            for row in groups.values():
                if row['kind']=='rf':
                    row.update(waveform='cosine',phase_rad=.37,rf_amplitude_v=17.,frequency_hz=1200000.,
                        common_mode_v=3.25,dc_v=row['polarity']*2.5)
        model=compile_admitted_prepared_model(compiled,components,drive=drive,physics=model_api.RF_PHYSICS)
        configuration=model_api.render_model_configuration(model)
        root=native_resource_path('model_drive.lua').parent
        script=("local config=(function() "+configuration+" end)(); local rf=dofile("+json.dumps(str(root/'rf_drive.lua'))+"); "
            "local consumer=dofile("+json.dumps(str(root/'model_drive.lua'))+").new(config,rf,{compile_physical=function() error('invented pulse') end},nil); "
            "assert(config.pulse==nil); for _,t in ipairs({0,0.125,0.25}) do for _,row in ipairs(consumer.evaluate_at(t)) do print(string.format('%s|%s|%.17g|%.17g',row.instance_id,row.electrode_group_id,t,row.voltage_v)) end end")
        result=subprocess.run([str(fixture.LUA),'-e',script],cwd=root,text=True,capture_output=True,timeout=30,check=True)
        for line in result.stdout.splitlines():
            instance,group,t,actual=line.split('|');row=drive['groups'][instance][group]
            expected=row['voltage_v'] if row['kind']=='static' else row['common_mode_v']+row['dc_v']+row['polarity']*row['rf_amplitude_v']*getattr(math,'sin' if row['waveform']=='sine' else 'cos')(2*math.pi*row['frequency_hz']*float(t)*1e-6+row['phase_rad'])
            self.assertAlmostEqual(float(actual),expected,places=10)

    def test_shared_action_copies_witness_evidence_and_uses_existing_materializer(self):
        compiled,components,drive=rf_inputs()
        reference=clock_reference()
        validated=validate_clock_authority(Path(reference['contract']['path']),Path(reference['data_root']))
        drive['clock'].update(clock_epoch_id=validated['clock_epoch_id'],authority_sha256=validated['authority_sha256'])
        model=compile_admitted_prepared_model(compiled,components,drive=drive,physics=model_api.RF_PHYSICS)
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            assets=assets_at(root/'source',compiled)
            session=inert_rf_session(root/'run',root/'source')
            provenance=root/'source/manifest.json';provenance.write_text('{}')
            result=model_execution._execute_model_preparation(session,model=model,assets=assets,
                source_manifest_record=file_record(provenance,'required_evidence'),clock_authority_reference=reference,
                seed_record=file_record(structural_seed_path(2),'required_evidence'),limits={},
                materialize_geometry=fixture._inert_small_materialization,
                materializer_record=file_record(Path(fixture._inert_small_materialization.__code__.co_filename),'required_evidence'))
            product=result['manifest_extra_fields']['products']['model']
            self.assertEqual(product['kind'],'prepared_model')
            self.assertEqual(product['metadata']['field_status'],'not_solved')
            self.assertEqual(product['metadata']['native_frame_id'],'rf_test_global')
            self.assertEqual(set(product['metadata']['native_assets']),{'first','second'})
            for row in product['metadata']['native_assets'].values():
                self.assertEqual(set(row),{'raw_geometry','fractional_surface','surface_witnesses'})
                witness=product['data'][row['surface_witnesses']]
                self.assertEqual(witness['retention_role'],'required_evidence')
                from msplatform.io.simion_surface_samples import read_surface_samples
                self.assertEqual(read_surface_samples(witness['path']), [(0, 0, 0, 0.25, None, None)])
            self.assertFalse(list(session.run_dir.rglob('*_surface.csv')))
            spec = (session.input_dir/'geometry_iob.lua').read_text(encoding='utf8')
            for wire in session.native_work_directory().glob('*_surface.csv'):
                self.assertIn(json.dumps(str(wire)), spec)
                self.assertEqual(wire.read_text(encoding='ascii'), '0,0,0,0.25,nil,nil\n')
            self.assertEqual([row['operation_id'] for row in session.operations],['materialize_geometry','build_model','verify_model'])

    def test_published_geometry_requires_real_rf_surface_and_witness_bindings(self):
        from msplatform.storage import ArtifactStore
        compiled,components,drive=rf_inputs()
        reference=clock_reference()
        validated=validate_clock_authority(Path(reference['contract']['path']),Path(reference['data_root']))
        drive['clock'].update(clock_epoch_id=validated['clock_epoch_id'],authority_sha256=validated['authority_sha256'])
        model=compile_admitted_prepared_model(compiled,components,drive=drive,physics=model_api.RF_PHYSICS)
        with tempfile.TemporaryDirectory() as directory:
            for missing in (False,True):
                root=Path(directory)/str(missing)
                assets=assets_at(root/'producer',compiled)
                records={};names={}
                compiled_path=root/'producer/compiled.json'
                compiled_path.write_text(json.dumps(model.document['geometry']))
                records['compiled_geometry']=file_record(compiled_path,'required_evidence')
                for name,row in assets.items():
                    names[name]={}
                    for label,record in [('raw_geometry',row['raw_record']),('fractional_surface',row['surface_records'][0]),('surface_witnesses',row['witness_record'])]:
                        key=name+'_'+label;records[key]=record;names[name][label]=key
                if missing: del names['first']['surface_witnesses']
                store=ArtifactStore(root/'store')
                reference_geometry=fixture._publish_geometry(store,records,names)
                session=inert_rf_session(root/'run',root/'producer')
                arguments=dict(model=model,geometry_reference=reference_geometry,
                    clock_authority_reference=reference,seed_record=file_record(structural_seed_path(2),'required_evidence'),
                    limits={},materialize_geometry=fixture._inert_small_materialization,
                    materializer_record=file_record(Path(fixture._inert_small_materialization.__code__.co_filename),'required_evidence'))
                with self.subTest(missing=missing),patch('subprocess.Popen',side_effect=AssertionError('no native process in inert fixture')),fixture._managed_store(store):
                    if missing:
                        with self.assertRaisesRegex(ValueError,'surface closure differs'):
                            model_execution.execute_model(session,**arguments)
                        self.assertEqual(session.operations,[])
                    else:
                        result=model_execution.execute_model(session,**arguments)
                        self.assertEqual(result['manifest_extra_fields']['products']['model']['metadata']['field_status'],'not_solved')
                        self.assertEqual(len(session.operations),3)

    def test_public_prepare_dispatches_existing_owner_without_fake_pulse_or_tof_seed(self):
        from msplatform.applications import prepared_model_admission

        compiled,components,expected_drive=rf_inputs()
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            path=root/'compiled.json';path.write_text(json.dumps(asdict(compiled)))
            manifest=root/'source-manifest.json';manifest.write_text('INERT_SOURCE_BOUNDARY')
            source=SimpleNamespace(reference=dict(manifest=file_record(manifest,'required_evidence'),product_id='geometry'),metadata={},data_path=lambda _key:path)
            context=SimpleNamespace(tools=dict(simion=Path(sys.executable)),workspace=root)
            stage=dict(limits=dict(transient_run_directory_bytes=1),artifact_retention=dict(policy_version=1,**{'class':'solver_review'},reason='inert fixture'))
            drive=dict(clock_authority=dict(example_resource='instrument_clock_authority_v1.json'),clock=dict(phase_reference_instrument_time_us=0.))
            from contextlib import ExitStack, nullcontext
            from msplatform.execution.owner import managed_native_store
            from msplatform.storage import ArtifactStore
            store = ArtifactStore(root/'store')
            with ExitStack() as lifetime, managed_native_store(store,task_key='rf-model-fixture',lifetime=lifetime,account=lambda _:None), \
                 patch('msplatform.execution.native_source_guard.guard_native_source',side_effect=lambda *args,**kwargs:nullcontext()), \
                 patch('msplatform.applications.simion_operations.artifact_reader.open_artifact',return_value=source),patch('msplatform.execution.stage_policy.read_stage_policy',return_value=(stage,file_record(path,'required_evidence'))),patch('msplatform.execution.owner.run_managed_stage',side_effect=RuntimeError('INERT_OWNER_BOUNDARY')) as managed:
                documents=[]
                for explicit in (False, True):
                    request_drive=copy.deepcopy(drive)
                    if explicit:
                        request_drive['groups']=copy.deepcopy(expected_drive['groups'])
                    with patch.object(prepared_model_admission, 'validate_independent_geometry', wraps=model_api.validate_independent_geometry) as admission:
                        with self.assertRaisesRegex(RuntimeError,'INERT_OWNER_BOUNDARY'):
                            simion.prepare_model(source.reference,drive=request_drive,physics=model_api.RF_PHYSICS,context=context)
                        self.assertEqual(admission.call_count,1)
                    documents.append(managed.call_args.kwargs['payload']['model'])
                self.assertEqual(documents[0],documents[1])
            request=managed.call_args.kwargs
            self.assertEqual(request['expected_operation_ids'],('materialize_geometry','build_model','verify_model'))
            self.assertIs(request['action'].func,model_execution.execute_model)
            self.assertNotIn('pulse',request['payload']['model']['drive'])
            self.assertEqual(request['payload']['model']['native_frame_id'],'rf_test_global')
            self.assertEqual(request['action'].keywords['seed_record'],file_record(structural_seed_path(2),'required_evidence'))
            self.assertEqual(request['source_references'],[dict(manifest_record=source.reference['manifest'])])

    def test_single_real_rf_model_needs_no_connection_or_placeholder(self):
        from msplatform import assembly as assembly_api
        instrument,numerics=independent_rf_inputs()
        composition=copy.deepcopy(instrument.composition_plan['composition'])
        composition['instances']=[row for row in composition['instances'] if row['instance_id']=='first']
        composition['connections']=[]
        single=assembly_api.assemble(composition,{'first':instrument.components['first']})
        compiled=compile_assembly_geometry(single,numerics=dict(component_domains={'first':numerics['component_domains']['first']}))
        components={'first':compiled.components_resolved['first']}
        drive=project_admitted_resolved_drive(compiled,components,clock=dict(clock_epoch_id='single_RF',authority_sha256='A'*64,phase_reference_instrument_time_us=0.))
        document=compile_admitted_prepared_model(compiled,components,drive=drive,physics=model_api.RF_PHYSICS).document
        self.assertEqual(set(document['components_resolved']),{'first'})
        self.assertEqual(set(compiled.frontend_gems),{'first'})
        self.assertEqual(document['geometry']['frontend_geometry']['composition_plan']['connection_checks'],[])
        self.assertTrue(all(row['native_targets'][0]['domain']=='first' for row in document['native_drive_rows']))
