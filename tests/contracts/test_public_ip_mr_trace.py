"""Public IP-MR recipe preflight using real compiled and owner-bound inert fixtures."""
from tests.contracts.test_support.ip_mr_requests import current_fixture
from functools import partial
import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.applications.ip_mr_fields import execute_ip_mr_sampled_fields
from msplatform.contracts.gas_species import NITROGEN
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.owner import run_managed_stage
from msplatform.io.manifest_records import file_record
from msplatform.inputs.tracing_author import read_trace_author
from msplatform.applications.native_tracing import preflight_native
from tests.contracts.test_support import ip_mr_sampled_field_fixture as fixture
from tests.components.ion_processor.test_functional import HS1_SOURCE_FIXTURE

ROOT=Path(__file__).resolve().parents[2]



class PublicIpMrTraceTests(unittest.TestCase):
    def test_recipe_uses_the_selected_ip_gas_environment_authority(self):
        from msplatform.inputs.native_trace_contract import _resolved_hs1_gas, _snapshot
        from msplatform.contracts.gas_species import HS1_EXAMPLE_ASSUMPTION
        _,_,model=fixture._fixture_geometry()
        author=current_fixture()
        study={'component_requests':author['component_requests'],'drive':copy.deepcopy(model.document['drive'])}
        study['drive']['ip_schedule'].pop('native_timing')
        box={'minimum_mm':[0,-10,-10],'maximum_mm':[211,10,10],
             'lower_closed':[True]*3,'upper_closed':[True]*3}
        request={'environment_instance_id':'ion_processor','bath_domain':box,'outer_domain':box}
        author=json.loads((ROOT/'src/msplatform/components/ion_processor/config/gas_environment.json').read_bytes())
        author['outer_state']=dict(pressure_pa=4.,temperature_k=300.,bulk_velocity_m_s=[1.,2.,3.])
        environment=json.dumps(author).encode()
        resources={'hs1_request.json':_snapshot(json.dumps(request).encode()),
                   'hs1_environment.json':_snapshot(environment)}
        gas=_resolved_hs1_gas(study,resources)
        self.assertEqual(gas['status'],'gas')
        self.assertEqual(gas['species_data'][0]['dataset_sha256'],NITROGEN['dataset_sha256'])
        self.assertEqual(gas['collision_models'][0]['data']['dataset_sha256'],HS1_EXAMPLE_ASSUMPTION['dataset_sha256'])
        request['environment_instance_id']='mrtof'
        resources['hs1_request.json']=_snapshot(json.dumps(request).encode())
        with self.assertRaisesRegex(ValueError,'selected IP instance'):
            _resolved_hs1_gas(study,resources)

    def test_real_v2_ip_mr_basis_and_frozen_v1_rejection_without_process_owner(self):
        from msplatform.adapters.comsol.assembly_geometry import project_assembly_geometry
        from msplatform.applications.ip_mr_scalar_sources import project_ip_mr_scalar_basis, resolve_ip_mr_scalar_basis
        from msplatform.results.artifacts import open_artifact
        from tests.contracts.test_carrier_rf_pulse_scalar_binding import CarrierRfPulseScalarAdmissionTests

        assembly, _, model = fixture._fixture_geometry()
        with tempfile.TemporaryDirectory() as directory:
            author = CarrierRfPulseScalarAdmissionTests(methodName='runTest')
            author.root = Path(directory)
            author.snapshot = dict(composition_plan=assembly.composition_plan,
                                   components_resolved=assembly.components_resolved,
                                   components_source=assembly.components_source)
            author.projection = project_assembly_geometry(author.snapshot,
                outer_box_mm={'min': [-10000] * 3, 'max': [10000] * 3})
            geometry = author.make_geometry()
            operator = dict(relative_permittivity=1., exterior={'kind': 'potential', 'voltage_v': 0.},
                            mesh={'global_automatic_level': 9, 'electrode_hmax_mm': 5.},
                            study={'kind': 'stationary'})
            projected = project_ip_mr_scalar_basis(model, assembly=assembly, projection=author.projection,
                                                   operator=operator)
            requests = {'carrier': projected['carrier'], 'rf_reference': projected['rf_reference']['request']}
            requests.update({'ip_' + str(row['schedule_index']): row['request'] for row in projected['ip_unit_volt']})
            author.vectors = {'fixture_' + name: {(row['instance_id'], row['electrode_group_id']): row['voltage_v']
                for row in request['group_voltages']} for name, request in requests.items()}
            historical = {name: author.make_sample('fixture_' + name) for name in requests}
            samples = {name: author.typed_sample('typed_' + name, ref) for name, ref in historical.items()}
            args = dict(model=model, assembly=assembly, geometry_artifact=geometry, operator=operator)
            result = resolve_ip_mr_scalar_basis(**args, samples=samples)
            self.assertEqual(result['schema_version'], 2)
            self.assertEqual(len(result['bases']), 17)
            self.assertEqual(open_artifact(historical['carrier'], expected_kind='scalar_field_samples').product_schema_version, 1)
            with self.assertRaisesRegex(ValueError, 'fresh scalar admission requires canonical HDF5 schema v2'):
                resolve_ip_mr_scalar_basis(**args, samples=dict(samples, carrier=historical['carrier']))

    def test_v1_published_samples_do_not_enter_fresh_ip_mr_preflight(self):
        with self.assertRaisesRegex(ValueError, "fresh scalar admission requires canonical HDF5 schema v2"):
            self._exercise_public_preflight(typed=False)

    def test_typed_published_field_and_hs1_reach_real_preflight_without_native(self):
        self._exercise_public_preflight(typed=True)

    @patch.dict(os.environ, {'MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN':''})
    def _exercise_public_preflight(self, *, typed):
        # Freeze the actual author drive, excluding the compiler-derived timing projection.
        from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model
        _, compiled_check, model_check = fixture._fixture_geometry()
        author_drive = copy.deepcopy(model_check.document['drive'])
        author_drive['ip_schedule'].pop('native_timing')
        self.assertEqual(compile_admitted_prepared_model(compiled_check, compiled_check.components_resolved,
            drive=author_drive, physics=model_check.document['physics']).document, model_check.document)
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
                'MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH': str(Path(directory)/'host.sqlite3'),
                'MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN':'', 'MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID':'',
                'MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE':''}), \
                fixture.build_sampled_field_fixture(Path(directory), typed=typed) as selected:
            root=Path(directory);ids=selected['expected_operation_ids'];observed=[]
            limits=dict(wall_clock_seconds=120,transient_run_directory_bytes=16777216,process_tree_working_set_bytes=536870912,
                minimum_system_available_memory_bytes=1,compact_final_retained_bytes=16777216,automatic_retry_count=0)
            with fixture.inert_native_leaf(observed):
                from msplatform.execution.owner import standalone_native_store
                with standalone_native_store(selected['artifact_store'],task_key='public-ip-mr-fields',budget=16777216):
                    result=run_managed_stage(selected['context'],descriptor=dict(project='instrument_assembly',mode='sim',software=[]),
                    run_id='20261114_000102__test__python__public-ip-mr-fields',
                    payload={'action':'solve_fields','model':selected['model_reference']},committed_new_bytes=16777216,
                    commitment_inputs=[selected['budget']],retention=selected['retention'],expected_operation_ids=ids,
                    operation_dependencies={name:[ids[i-1]] for i,name in enumerate(ids) if i},
                    action=partial(execute_ip_mr_sampled_fields,model_reference=selected['model_reference'],
                        scalar_field_basis=selected['scalar_field_basis'],priority_evidence=selected['priority_evidence'],limits=limits),
                    action_record=file_record(Path(execute_ip_mr_sampled_fields.__code__.co_filename)),
                    source_references=selected['prepared']['source_references'],completion_api=no_particle_batch_completion_api)
            self.assertEqual(observed,list(ids))
            if typed:
                from msplatform.applications.ip_mr_tracing_admission import admit_ip_mr_tracing_fields

                admitted=admit_ip_mr_tracing_fields({'manifest':result['manifest'],'product_id':'fields'})
                self.assertEqual(admitted['basis']['schema_version'],2)
                self.assertTrue(all(set(level['records']) == {'scalar_grid','grid'}
                                    for level in admitted['basis']['bases'].values()))
                self.assertEqual(len(admitted['basis']['bases']),17)
            assembly,compiled,model=fixture._fixture_geometry()
            template=json.loads((ROOT/'src/msplatform/examples/oa_split_tof_native_small_v1.json').read_bytes())
            rf=json.loads((ROOT/'src/msplatform/examples/rf_split_oatof_native_small_v1.json').read_bytes())
            author=current_fixture()
            components=copy.deepcopy(author['component_requests']);components['multipole']=rf['component_requests']['multipole']
            template.update(component_requests=components,composition=assembly.composition_plan['composition'],
                physics=model.document['physics'],release=rf['release'])
            template['drive']=copy.deepcopy(model.document['drive'])
            template['drive']['ip_schedule'].pop('native_timing')
            template['drive']['clock_authority']={'example_resource':'instrument_clock_authority_v1.json'}
            template['numerics']={'geometry':fixture.fixture_geometry_numerics(assembly),'fields':{'mode':'frozen_sampled_field'},
                'tracing':{'end_policy':{'maximum_particle_age_us':200.},
                    'simion':{'maximum_step_us':.001,'trajectory_quality':17,'rf_steps_per_period':80,'grouped':0}}}
            def write_record(name,data):
                (root/name).write_bytes(data)
                return {'path':name,'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest().upper()}
            author=json.loads((ROOT/'src/msplatform/components/ion_processor/config/gas_environment.json').read_bytes())
            author['outer_state']=dict(pressure_pa=4.,temperature_k=300.,bulk_velocity_m_s=[1.,2.,3.])
            env=json.dumps(author).encode()
            environment=write_record('gas.json',env);vendor=write_record('vendor.lua',HS1_SOURCE_FIXTURE.encode())
            box=lambda lo,hi:{'minimum_mm':lo,'maximum_mm':hi,'lower_closed':[True]*3,'upper_closed':[True]*3}
            hs1={'bath_domain':box([0,-10,-10],[211,10,10]),
                'outer_domain':box([-10000]*3,[10000]*3),
                'numerics':{'seed':40,'hs1_steps_per_mfp':20},'environment_instance_id':'ion_processor',
                'environment_record':environment,'vendor_record':vendor}
            hbytes=json.dumps(hs1).encode();(root/'hs1.json').write_bytes(hbytes)
            manifest=Path(result['manifest']['path']);reference=os.path.relpath(manifest,root).replace('\\','/')
            template.update(schema_version=4,label='IP MR inert software fixture',
                field_assembly_strategy='sampled_joint_field',field_source=dict(kind='simion_native',
                    reference=dict(path=reference,sha256=hashlib.sha256(manifest.read_bytes()).hexdigest(),product_id='fields')),
                recording=dict(mode='observation_times',observation_times_us=[1.0],plane_observations=[]),
                gas_environment=dict(status='hs1',path='hs1.json',sha256=hashlib.sha256(hbytes).hexdigest()))
            author_path=root/'author.json';author_path.write_text(json.dumps(template),encoding='utf8')
            recipe=read_trace_author(author_path).to_dict()
            result=preflight_native(recipe,context=selected['context'],artifact_store=selected['artifact_store'])
            self.assertTrue(result['implemented']);self.assertFalse(result['native_verified'])

            # A different valid domain cannot borrow the published field.
            mismatched = copy.deepcopy(template)
            ip = mismatched['numerics']['geometry']['domains']['ip']
            ip['pa_bounds_mm']['x_min'] -= ip['cell_mm_xyz']['x']
            author_path.write_text(json.dumps(mismatched), encoding='utf8')
            wrong_recipe = read_trace_author(author_path).to_dict()
            with self.assertRaisesRegex(ValueError, 'field model, physical inputs, drive or clock differs'):
                preflight_native(wrong_recipe, context=selected['context'], artifact_store=selected['artifact_store'])


if __name__=='__main__': unittest.main()
