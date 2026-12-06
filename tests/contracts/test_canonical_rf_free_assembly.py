"""Canonical complete two-RF Assembly pure software evidence."""
import copy,unittest
from msplatform import assembly
from msplatform.applications.capability_planning import compile_admitted_simion_geometry as compile_geometry
from msplatform.assembly.geometry_primitives import world_bounds
from msplatform.results.simion_trajectory import read_rf_collection_facts
from tests.contracts.test_support.canonical_rf_fixture import make_assembly,compile_case

class CanonicalFreeAssemblyTests(unittest.TestCase):
    def test_complete_connection_and_renamed_order(self):
        obj,members=make_assembly();self.assertEqual(len(members),64)
        check=obj.composition_plan['connection_checks'][0]
        self.assertEqual(check['upstream_center_mm'],[0.,0.,79.6]);self.assertEqual(check['downstream_center_mm'],[0.,0.,80.6]);self.assertEqual(check['gap_mm'],1.0)
        self.assertEqual(check['upstream_outward_normal'],[0.,0.,1.]);self.assertEqual(check['downstream_outward_normal'],[0.,0.,-1.])
        bounds=[world_bounds(m) for m in members]
        self.assertTrue(all(-15<lo[0] and hi[0]<15 and -15<lo[1] and hi[1]<15 and -5<lo[2] and hi[2]<170 for lo,hi in bounds))
        first,nums=compile_case(obj,members);self.assertEqual(len(first.frontend_geometry['members']),64);self.assertEqual(len(first.frontend_geometry['electrode_mapping']),16)
        renamed,other=make_assembly(('alpha','beta'),True);second,_=compile_case(renamed,other)
        def keyed(rows,swap):
            return sorted((swap.get(x['instance_id'],x['instance_id']),x['electrode_group_id'],x['member_id'],repr(x['shape']),repr(x['transform']['translation_mm'])) for x in rows)
        self.assertEqual(keyed(members,{}),keyed(other,{'alpha':'first','beta':'second'}))
        self.assertEqual(first.frontend_gems,second.frontend_gems)
        self.assertNotEqual(obj.components_source['first'],obj.components_source['second'])
        self.assertEqual({m['shape']['radius_mm'] for m in members if m['instance_id']=='first'},{2.0})
        self.assertEqual({m['shape']['radius_mm'] for m in members if m['instance_id']=='second'},{1.8})
        with self.assertRaisesRegex(ValueError,'witness'):
            bad=copy.deepcopy(nums);bad['metal_witnesses'][0]['gu']=[0,0,0];compile_geometry(obj,numerics=bad)
        with self.assertRaises(ValueError):
            bad=copy.deepcopy(nums);bad['boundary']='unsupported';compile_geometry(obj,numerics=bad)

    def test_missing_port_and_true_overlap_refused(self):
        obj,_=make_assembly();recipe=copy.deepcopy(obj.composition_plan['composition']);recipe['connections'][0]['upstream']['port_id']='missing'
        with self.assertRaisesRegex(ValueError,'port'):
            assembly.assemble(recipe,obj.components)
        recipe=copy.deepcopy(obj.composition_plan['composition']);recipe['connections']=[];recipe['instances'][1]['transform']['translation_mm']=[0,0,0]
        overlap=assembly.assemble(recipe,obj.components)
        from msplatform.components.geometry_members import assembly_geometry_members
        snap=dict(composition_plan=overlap.composition_plan,components_resolved=overlap.components_resolved,components_source=overlap.components_source)
        self.assertEqual(len(list(assembly_geometry_members(snap))),64)
        _,nums=compile_case(*make_assembly())
        import importlib.util
        if importlib.util.find_spec('cadquery') is None:
            with self.assertRaisesRegex(RuntimeError,'optional cad-step'):
                compile_geometry(overlap,numerics=nums)
        else:
            with self.assertRaisesRegex(ValueError,'independent conductor solids overlap'):
                compile_geometry(overlap,numerics=nums)

    def test_canonical_drive_model_coverage(self):
        from msplatform.components.rf_multipole.drive import scientific_multipole_drive
        from msplatform.adapters.simion.prepared_model import RF_PHYSICS
        from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model
        obj,members=make_assembly();compiled,_=compile_case(obj,members)
        groups={name:scientific_multipole_drive(resolved) for name,resolved in obj.components_resolved.items()}
        drive=dict(clock=dict(clock_epoch_id='instrument_clock_epoch_v1',authority_sha256='6A035131B2BDBA6F7F20CBF6B6FD20EDAA5DCB3D7EC8EB7349F74F7AC35238A0',phase_reference_instrument_time_us=0.0),groups=groups)
        model=compile_admitted_prepared_model(compiled,obj.components_resolved,drive=drive,physics=RF_PHYSICS)
        self.assertEqual(model.document['drive']['groups'],groups)
        self.assertEqual({v['rf_amplitude_v'] for v in groups['first'].values()},{139.81792})
        self.assertEqual({v['rf_amplitude_v'] for v in groups['second'].values()},{100.0})
        bad=copy.deepcopy(drive);bad['groups']['first'].pop(next(iter(bad['groups']['first'])))
        with self.assertRaises(ValueError):compile_admitted_prepared_model(compiled,obj.components_resolved,drive=bad,physics=RF_PHYSICS)

    def test_explicit_world_reference_compares_the_authenticated_model_to_the_request(self):
        import json
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from msplatform.adapters.simion.prepared_model import RF_PHYSICS, _compile_static_world_published_model
        from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model
        from msplatform.applications.simion_operations import (
            _seal_neutral_geometry_for_publication, admit_published_neutral_layout,
        )
        from msplatform.applications.tracing_field_selection import admit_simion_field_reference
        from msplatform.components.rf_multipole.drive import scientific_multipole_drive
        from msplatform.io.manifest_records import file_record
        from msplatform.results.artifacts import open_artifact

        instrument, members = make_assembly()
        raw_geometry, geometry_numerics = compile_case(instrument, members)
        groups = {name: scientific_multipole_drive(row) for name, row in instrument.components_resolved.items()}
        clock = dict(clock_epoch_id='instrument_clock_epoch_v1', authority_sha256='6A035131B2BDBA6F7F20CBF6B6FD20EDAA5DCB3D7EC8EB7349F74F7AC35238A0',
                     phase_reference_instrument_time_us=0.)
        drive = dict(groups=groups, clock=clock)
        raw = compile_admitted_prepared_model(raw_geometry, instrument.components_resolved,
                                              drive=drive, physics=RF_PHYSICS)
        sealed_geometry = _seal_neutral_geometry_for_publication(raw_geometry)
        sealed = _compile_static_world_published_model(sealed_geometry, instrument.components_resolved,
            drive=drive, physics=RF_PHYSICS, canonical_neutral_layout=admit_published_neutral_layout(sealed_geometry))
        self.assertNotEqual(raw.document['model_identity_sha256'], sealed.document['model_identity_sha256'])
        selected = dict(mode='frozen_sampled_field')
        inputs = dict(component_requests={name: dict(provider_id=p.provider_id, design=p.source_design)
            for name,p in instrument.components.items()}, composition=instrument.composition_plan['composition'],
            drive=dict(groups=groups, clock=dict(phase_reference_instrument_time_us=0.),
                       clock_authority=dict(example_resource='instrument_clock_authority_v1.json')),
            physics=RF_PHYSICS, numerics=dict(geometry=geometry_numerics, fields=selected))
        authority = dict(clock_epoch_id=clock['clock_epoch_id'], authority=dict(sha256=clock['authority_sha256']))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest = root/'manifest.json'
            path = root/'compiled_model.json'
            def artifact(model, *, status='success'):
                path.write_text(json.dumps(model.document), encoding='utf-8')
                record = file_record(path, 'required_evidence')
                metadata = dict(backend='simion', field_status='available',source_status='not_requested',
                    field_representation='neutral_sampled_basis_with_collision_geometry',
                    model_identity_sha256=model.document['model_identity_sha256'], clock=model.document['drive']['clock'])
                product = dict(schema_version=1, kind='field_bundle', status='complete', metadata=metadata,
                               data={'compiled_model':record})
                manifest.write_text(json.dumps(dict(schema_version=2, role='simulation_run_manifest',
                    status=status, inputs={}, outputs=[record], products={'fixture':product})), encoding='utf-8')
                reference = dict(manifest=file_record(manifest, 'required_evidence'), product_id='fixture')
                return open_artifact(reference, expected_kind='field_bundle')
            with patch('msplatform.applications.neutral_sampled_fields.admit_neutral_sampled_tracing_fields',
                       return_value={'model':sealed}) as owner:
                def admit(source):
                    return admit_simion_field_reference(inputs, reference=source.reference, clock_authority=authority,
                        expected_model=raw, field_numerics=selected, artifact=source)
                good = artifact(sealed)
                self.assertEqual(admit(good).reference, good.reference)
                owner.assert_called_once()
                with self.assertRaisesRegex(ValueError, 'successful published FieldBundle'):
                    admit(artifact(sealed, status='failed'))
                owner.reset_mock()
                raw_field = artifact(raw)
                with self.assertRaisesRegex(ValueError, '^neutral field model differs from its admitted producer lineage$'):
                    admit(raw_field)
                owner.assert_called_once_with(raw_field)

    def test_public_inert_owner_chain_and_field_coverage(self):
        import json,os
        from pathlib import Path
        from unittest.mock import patch
        from tests.contracts.test_support.canonical_rf_fixture import sample_fixture
        from tests.contracts.test_support.generic_scalar_owner_harness import make_inert
        from tests.contracts.test_support.carrier_rf_pulse_scalar_owner_fixture import make_context, retained_owner_directory
        from tests.contracts.test_simion_rf_tracing import rf_tracing_case
        from msplatform.components.rf_multipole.drive import scientific_multipole_drive
        from msplatform.applications import simion_operations as operations
        from msplatform.adapters.simion.prepared_model import RF_PHYSICS
        from msplatform.execution.run_session import RunSession
        obj,members=make_assembly();compiled,geometry_numerics=compile_case(obj,members)
        groups={name:scientific_multipole_drive(row) for name,row in obj.components_resolved.items()}
        private={'MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN':'','MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID':'','MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE':''}
        with retained_owner_directory() as directory, patch.dict(os.environ,private):
            context,budget,retention=make_context(Path(directory))
            from msplatform.storage import ArtifactStore
            store = ArtifactStore(Path(directory)/'store')
            policy=json.loads(context.stage_policy_path.read_text(encoding='utf8'))
            for name in ('build_geometry','prepare_model','solve_fields'):policy['stages'][name]=copy.deepcopy(policy['stages']['trace'])
            policy['stages']['solve_fields']['limits']['reserved_run_payload_bytes']=16777216
            context.stage_policy_path.write_text(json.dumps(policy),encoding='utf8')
            from msplatform.execution.owner import standalone_native_store
            with standalone_native_store(store,task_key='canonical-scalar-fixtures',budget=67108864) as fixture_scope:
                scalar_geometry,samples=sample_fixture(context,budget,retention,obj,members,groups)
                fixture_scope['reported_status']='success'
            drive=dict(groups=groups,clock=dict(phase_reference_instrument_time_us=0.),clock_authority=dict(example_resource='instrument_clock_authority_v1.json'))
            operator=dict(relative_permittivity=1.0,exterior={'kind':'potential','voltage_v':0.},mesh={'global_automatic_level':9,'electrode_hmax_mm':5.},study={'kind':'stationary'})
            calls=[];field_guards=[];tracing_guards=[];original=RunSession.run_process
            inert=make_inert(self,compiled,original,calls,field_guards,tracing_guards,[False],[],[],directory,context)
            with patch.object(RunSession,'run_process',new=inert):
                geometry=operations.build_geometry(compiled,context=context,artifact_store=store)
                model=operations.prepare_model(geometry,drive=drive,physics=RF_PHYSICS,context=context,artifact_store=store)
                field=operations.solve_fields(model,numerics={},context=context,artifact_store=store,scalar_field_basis=dict(geometry_artifact=scalar_geometry,operator=operator,samples=samples))
                self.assertEqual(field.metadata['field_representation'],'neutral_sampled_basis_with_collision_geometry')
                fork_root = Path(directory) / "unsealed-field-negative-fixtures"
                fork_root.mkdir()
                self._verify_explicit_neutral_reference(field, obj, geometry_numerics, drive, context, store, fork_root)
                _,_,packet,_,propagation,numerics=rf_tracing_case()
                clock=model.data_path('compiled_model');document=json.loads(clock.read_text(encoding='utf8'))
                packet['clock']={k:document['drive']['clock'][k] for k in ('clock_epoch_id','authority_sha256')}
                for index,row in enumerate(packet['rows']):
                    name=('first','second')[index]
                    for record in (row,packet['mother']['records'][row['particle_id']]):
                        record.update(source_component_id=name,target_component_id=name,frame_id='multipole.cartesian.z_axis.v1',clock_epoch_id=packet['clock']['clock_epoch_id'],position_x_mm=0.,position_y_mm=0.,position_z_mm=10.)
                trajectory=operations.trace_particles(field,packet,propagation=propagation,observations=dict(plane_observations=[]),numerics=numerics,context=context,artifact_store=store)
                self.assertEqual(trajectory.metadata['mother_count'],2)
                collection=json.loads(trajectory.data_path('collection').read_text(encoding='utf8'))
                provenance=json.loads(trajectory.data_path('source_provenance').read_text(encoding='utf-8'))
                collection = read_rf_collection_facts(trajectory, collection, provenance['execution_particle_ids'])
                self.assertEqual([x['particle_id'] for x in collection['native_terminals']],[7,91])
                self.assertNotIn('original_mother', collection)
                self.assertEqual(provenance['mother_records'],list(packet['mother']['records'].values()))
                bad=copy.deepcopy(packet);bad['rows'][0]['position_x_mm']=1000.;bad['mother']['records'][7]['position_x_mm']=1000.
                with self.assertRaisesRegex(ValueError,'(?i)(coverage|domain|outside)'):
                    operations.trace_particles(field,bad,propagation=propagation,observations=dict(plane_observations=[]),numerics=numerics,context=context,artifact_store=store)
            self.assertEqual(calls[:5],['geometry_world','build_geometry','verify_geometry','build_model','verify_model'])

    def _verify_explicit_neutral_reference(self, field, instrument, geometry_numerics, drive, context, store, fork_root):
        import json
        from msplatform.adapters.simion.model_types import CompiledPreparedModel
        from msplatform.adapters.simion.prepared_model import RF_PHYSICS, require_prepared_model
        from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model
        from msplatform.applications.simion_source_admission import guard_simion_native_source
        from msplatform.applications.tracing_field_selection import admit_simion_field_reference
        from msplatform.io.file_identity import canonical_json_sha256
        from msplatform.io.manifest_records import file_record
        from msplatform.results.artifacts import open_artifact

        clock = json.loads(field.data_path('clock_authority').read_text(encoding='utf-8-sig'))
        inputs = dict(component_requests={name: dict(provider_id=part.provider_id, design=part.source_design)
            for name, part in instrument.components.items()}, composition=instrument.composition_plan['composition'],
            drive=drive, physics=RF_PHYSICS, numerics=dict(geometry=geometry_numerics,
                fields=dict(mode='frozen_sampled_field')))

        def raw_model(request):
            current = compile_geometry(instrument, numerics=request['numerics']['geometry'])
            expanded = {k: copy.deepcopy(v) for k, v in request['drive'].items() if k != 'clock_authority'}
            expanded['clock'].update(clock_epoch_id=clock['clock_epoch_id'],
                authority_sha256=clock['authority']['sha256'])
            return compile_admitted_prepared_model(current, instrument.components_resolved,
                                                    drive=expanded, physics=request['physics'])

        def admit(request, reference, artifact=None):
            return admit_simion_field_reference(request, reference=reference,
                clock_authority=clock, expected_model=raw_model(request),
                field_numerics=request['numerics']['fields'], artifact=artifact)

        before = field.manifest_location.read_bytes(), field.data_path('compiled_model').read_bytes()
        producer = json.loads(before[1])
        raw = raw_model(inputs).document
        self.assertNotIn('producer_validated_members', raw['geometry']['frontend_geometry'])
        self.assertIn('producer_validated_members', producer['geometry']['frontend_geometry'])
        self.assertNotEqual(raw['model_identity_sha256'], producer['model_identity_sha256'])
        with guard_simion_native_source(field.reference, expected_kind='field_bundle',
                expected_artifact_root=context.workspace/'artifacts', artifact_store=store) as guarded:
            admitted = admit(inputs, field.reference, guarded)
            self.assertEqual(admitted.reference, field.reference)
            self.assertEqual(admitted.metadata['model_identity_sha256'], producer['model_identity_sha256'])
            self.assertEqual(admitted.metadata['clock'], producer['drive']['clock'])
            self.assertEqual(admitted.data_path('compiled_model').read_bytes(), before[1])
            for change in ('drive', 'domain'):
                altered = copy.deepcopy(inputs)
                if change == 'drive':
                    group = next(row for row in altered['drive']['groups']['first'].values() if row['kind']=='rf')
                    group['rf_amplitude_v'] += 1.
                else:
                    altered['numerics']['geometry']['domain']['maximum_mm'][2] += 1.
                with self.subTest(neutral_change=change), self.assertRaisesRegex(ValueError, 'differs from the current request'):
                    admit(altered, field.reference, guarded)

        def fork(label, *, replacement=None, terminal=None):
            value = json.loads(before[0])
            if terminal is not None:
                value['status'] = terminal
            if replacement is not None:
                fake_model = fork_root / (label + '_model.json')
                fake_model.write_text(json.dumps(replacement), encoding='utf-8')
                item = file_record(fake_model, 'required_evidence')
                product = value['products'][field.reference['product_id']]
                original = product['data']['compiled_model']
                product['data']['compiled_model'] = item
                product['metadata']['model_identity_sha256'] = replacement['model_identity_sha256']
                value['inputs'] = {k: item if v == original else v for k, v in value['inputs'].items()}
                value['outputs'] = [item if v == original else v for v in value['outputs']]
            path = fork_root / (label + '_manifest.json')
            path.write_text(json.dumps(value), encoding='utf-8')
            return dict(manifest=file_record(path, 'required_evidence'), product_id=field.reference['product_id'])

        failed = fork('non_success', terminal='failed')
        with self.assertRaisesRegex(ValueError, 'successful published FieldBundle'):
            admit(inputs, failed)
        wrong = copy.deepcopy(producer)
        wrong['geometry']['frontend_geometry']['producer_validated_members']['members'].pop()
        del wrong['model_identity_sha256']
        wrong['model_identity_sha256'] = canonical_json_sha256(wrong).lower()
        for label, document in [('self_consistent_forged_proof', wrong), ('raw_missing_proof', raw)]:
            with self.subTest(neutral_proof=label):
                reference = fork(label, replacement=document)
                forged = open_artifact(reference, expected_kind='field_bundle')
                declared_model = require_prepared_model(CompiledPreparedModel(
                    forged.data_path('compiled_model').read_text(encoding='utf-8-sig')))
                # The new outer hash, coherent model ID, and original clock pass
                # intrinsic validation. The proof contributes to model identity,
                # so the first rejection is the authentic prepared-stage binding.
                self.assertEqual(forged.metadata['clock'], declared_model['drive']['clock'])
                self.assertEqual(declared_model['drive']['clock'], producer['drive']['clock'])
                self.assertEqual(forged.metadata['model_identity_sha256'], declared_model['model_identity_sha256'])
                self.assertNotEqual(declared_model['model_identity_sha256'], producer['model_identity_sha256'])
                with self.assertRaisesRegex(ValueError, '^neutral sampled field model or clock differs$'):
                    admit(inputs, reference)
        self.assertEqual((field.manifest_location.read_bytes(),
                          field.data_path('compiled_model').read_bytes()), before)
