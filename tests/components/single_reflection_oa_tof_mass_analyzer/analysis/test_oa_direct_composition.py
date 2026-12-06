"""Current author inputs and ordinary direct-product composition, without native work."""
from __future__ import annotations

from contextlib import nullcontext
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.compute.oa_acceptance import TransportAcceptanceRequest, assess_transport_files
from msplatform.compute.oa_two_zone_comsol import OaTwoZoneComsolRequest
from msplatform.compute.oa_two_zone_simion import OaTwoZoneSimionEvaluationRequest
from msplatform.io.manifest_records import file_record
from msplatform.applications import oa_design as design_inputs
from msplatform.applications import oa_midgrid as midgrid
from tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_support.candidate_fixtures import CandidateFixtures, REPO_ROOT


class DirectOaCompositionTests(CandidateFixtures,unittest.TestCase):
    def test_retired_aggregate_entries_have_no_importable_module(self):
        self.assertIsNone(importlib.util.find_spec('msplatform.workflows'))
        self.assertIsNone(importlib.util.find_spec('msplatform.compute.oa_midgrid'))

    def test_scientific_public_request_and_acceptance_names_refer_to_the_same_owner(self):
        from msplatform.inputs import oa_design
        from msplatform.results import oa_two_zone_products
        self.assertIs(OaTwoZoneComsolRequest, oa_design.OaTwoZoneComsolRequest)
        self.assertIs(OaTwoZoneSimionEvaluationRequest, oa_design.OaTwoZoneSimionEvaluationRequest)
        self.assertIs(TransportAcceptanceRequest, oa_two_zone_products.TransportAcceptanceRequest)
        self.assertIs(assess_transport_files, oa_two_zone_products.assess_transport_files)

    def test_material_preparation_uses_same_source_and_refuses_seed_or_source_change_without_writes(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            source=root/'author';source.mkdir()
            self.candidate_run_inputs(source)
            project=root/'artifacts/components/single_reflection_oa_tof_mass_analyzer'
            from msplatform.storage import ArtifactStore
            from tests.contracts.test_simion_layout_registration import registered_layout_fixture
            reference=registered_layout_fixture(root/'registration',ArtifactStore(root/'store'),layout_kind='oa_tof_four_slot')
            kwargs=dict(particle_source_seed=20260713,layout_reference_path=reference,science_root=REPO_ROOT,artifact_project_root=project)
            materials=design_inputs.prepare_design_materials(source/'design_request.json',
                '20261202_120000__test__cross__direct-author',**kwargs)
            self.assertEqual(len(Path(materials['source_ion']['path']).read_bytes().splitlines()),100)
            self.assertEqual(materials['source_ion']['sha256'],
                '6287A54475008111A7F8AF87329F8AD08911066A564C508CFD424577D693229E')
            before={path:path.read_bytes() for path in project.rglob('*') if path.is_file()}
            repeated=design_inputs.prepare_design_materials(source/'design_request.json',
                '20261202_120000__test__cross__direct-author',**kwargs)
            self.assertEqual(repeated,materials)
            with self.assertRaisesRegex(ValueError,'deterministic source'):
                design_inputs.prepare_design_materials(source/'design_request.json',
                    '20261202_120000__test__cross__direct-author',**{**kwargs,'particle_source_seed':20260714})
            self.assertEqual(before,{path:path.read_bytes() for path in project.rglob('*') if path.is_file()})
            self.assertFalse(list(project.rglob('candidate_workflow_plan.json')))
            self.assertFalse(list(project.rglob('run_config.json')))

    def test_two_scientific_products_then_final_same_source_acceptance(self):
        for mismatch in (False,True):
            with self.subTest(mismatch=mismatch),tempfile.TemporaryDirectory() as directory:
                root=Path(directory)
                source=root/'source.ion';source.write_bytes(b'particle\r\n'*100)
                other=root/'other.ion';other.write_bytes(b'other\r\n'*100)
                import pyarrow as pa
                import pyarrow.parquet as pq
                from msplatform.results.oa_two_zone_products import transport_particles_schema, _validate_transport_particles
                schema = transport_particles_schema()
                values = {'Ion': list(range(1,101)), 'Mode': ['functional_transport_n100']*100,
                    'Distribution': ['fixedN100']*100, 'ObservationStatus': ['recorded_crossing']*100,
                    'Hit': [True]*100}
                arrays = [pa.array(values.get(field.name, [0.0]*100), type=field.type) for field in schema]
                particles=root/'particles.parquet'
                pq.write_table(pa.Table.from_arrays(arrays, schema=schema), particles)
                table = pq.read_table(particles)
                _validate_transport_particles(table)
                self.assertEqual(table['Ion'].to_pylist(), list(range(1,101)))
                summary=root/'transport.json'
                summary.write_text(json.dumps(dict(schema_version=2,status='success',expected_particle_count=100,trajectory_quality=8,
                    emitted=100,crossed=100,hit=100,ion={'sha256':file_record(source)['sha256']},
                    particle_table={'sha256':file_record(particles)['sha256']})),encoding='utf-8')
                contract=root/'contract.json';contract.write_text('{}',encoding='utf-8')
                materials={name:file_record(source) for name in ('baseline','source_ion','source_validation')}
                materials['template_reference'] = file_record(contract)
                materials.update(resolved_contract=file_record(contract),analysis_contract=file_record(contract))
                calls=[]
                class Product:
                    producer={'status':'success'}
                    def __init__(self,name):
                        self.reference={'fixture_product':name}
                    def data_path(self,name):
                        if name=='source':
                            return other if mismatch and self.reference['fixture_product']=='comsol' else source
                        return {'transport_summary':summary,'particles':particles}[name]
                def solve_comsol(request, **kwargs):
                    self.assertIsInstance(request, OaTwoZoneComsolRequest)
                    calls.append('comsol')
                    return Product('comsol')
                def solve_simion(request, **kwargs):
                    self.assertIsInstance(request, OaTwoZoneSimionEvaluationRequest)
                    calls.append('simion')
                    return Product('simion')
                def assess(request):
                    self.assertIsInstance(request, TransportAcceptanceRequest)
                    calls.append('acceptance')
                    return assess_transport_files(request)
                context=SimpleNamespace(tools={})
                with patch.object(midgrid,'prepare_design_materials',return_value=materials),\
                        patch.object(midgrid,'replace',return_value=context),\
                        patch.object(midgrid,'guard_native_source',side_effect=lambda *a,**k:nullcontext()),\
                        patch('msplatform.applications.oa_two_zone_comsol.solve_two_zone_model',side_effect=solve_comsol),\
                        patch('msplatform.applications.oa_two_zone_simion.evaluate_two_zone_simion',side_effect=solve_simion),\
                        patch.object(midgrid,'assess_transport_files',side_effect=assess):
                    args=(root/'request.json','20261202_120000__test__cross__direct-evaluation')
                    kwargs=dict(simion_executable=Path(sys.executable),particle_source_seed=20260713,
                        science_root=REPO_ROOT,layout_reference_path=contract,
                        artifact_store=SimpleNamespace(root=root),context=context)
                    if mismatch:
                        with self.assertRaisesRegex(RuntimeError,'particle tables differ'):
                            midgrid.evaluate_midgrid_point(*args,**kwargs)
                    else:
                        result=midgrid.evaluate_midgrid_point(*args,**kwargs)
                        self.assertEqual(result['status'],'success')
                        self.assertFalse(result['performance_claim_allowed'])
                        self.assertEqual(set(result['products']),{'comsol_solution','simion_transport'})
                self.assertEqual(calls,['comsol','simion','acceptance'])

    def test_each_deployed_stage_respects_explicit_midgrid_wall_clock_cap(self):
        actions=('solve_oa_two_zone','evaluate_oa_two_zone_simion')
        for rejected in range(len(actions)):
            with self.subTest(rejected=rejected),tempfile.TemporaryDirectory() as directory:
                root=Path(directory)
                source=root/'source';source.write_bytes(b'fixed source')
                contract=root/'contract.json';contract.write_text('{}',encoding='utf-8')
                selection=root/'selection.json'
                selection.write_text(json.dumps({'resource_budget':{'stage_wall_clock_seconds':14400}}),encoding='utf-8')
                materials={name:file_record(source) for name in ('baseline','source_ion','source_validation')}
                materials['template_reference'] = file_record(contract)
                materials.update(resolved_contract=file_record(contract),analysis_contract=file_record(contract),
                                 point_selection=file_record(selection))
                limits=dict(wall_clock_seconds=14400,transient_run_directory_bytes=1000000,
                    process_tree_working_set_bytes=1000000,minimum_system_available_memory_bytes=1,
                    compact_final_retained_bytes=1000000,automatic_retry_count=0)
                stages={name:dict(limits={**limits,'wall_clock_seconds':14401 if i==rejected else 60},
                    artifact_retention={'policy_version':1,'class':'solver_review','reason':'controlled cap test'})
                    for i,name in enumerate(actions)}
                policy=root/'policy.json'
                policy.write_text(json.dumps(dict(schema_version=1,role='execution_stage_policy',stages=stages)),encoding='utf-8')
                context=SimpleNamespace(tools={},stage_policy_path=policy,environment=None)
                published=SimpleNamespace(reference={'inert_published_product':True},producer={'status':'success'})
                with patch.object(midgrid,'prepare_design_materials',return_value=materials),\
                        patch.object(midgrid,'replace',return_value=context),\
                        patch.object(midgrid,'guard_native_source',side_effect=lambda *a,**k:nullcontext()),\
                        patch('msplatform.applications.oa_two_zone_comsol.solve_two_zone_model',return_value=published) as comsol,\
                        patch('msplatform.applications.oa_two_zone_simion.evaluate_two_zone_simion',return_value=published) as simion:
                    with self.assertRaisesRegex(ValueError,actions[rejected]+' wall clock exceeds the midgrid cap'):
                        midgrid.evaluate_midgrid_point(root/'request.json','20261202_120000__test__cross__cap',
                            simion_executable=Path(sys.executable),particle_source_seed=7,science_root=REPO_ROOT,
                            layout_reference_path=contract,
                            artifact_store=SimpleNamespace(root=root),context=context)
                comsol.assert_not_called()
                simion.assert_not_called()
                self.assertEqual(source.read_bytes(),b'fixed source')

    def test_point_reuses_only_verified_existing_comsol_and_stops_before_new_actions_on_mismatch(self):
        from contextlib import nullcontext
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            document = root / 'contract.json'
            document.write_text('{"physics":"fixed"}', encoding='utf-8')
            source = root / 'source.ion'
            source.write_bytes(b'fixed source')
            manifest = root / 'run_manifest.json'
            manifest.write_text('{}', encoding='utf-8')
            reference = {'manifest': file_record(manifest), 'product_id': 'saved_model'}
            materials = dict(ref=file_record(document), source_ion=file_record(source),
                source_validation=file_record(document))
            materials.update({key: materials['ref'] for key in ('baseline', 'resolved_contract', 'analysis_contract',
                                                                'template_reference')})
            frozen = SimpleNamespace(producer={'status': 'success'}, reference=reference,
                data_records=dict(source=file_record(source), source_validation=file_record(document)),
                data_path=lambda name: document)
            context = SimpleNamespace(tools={})
            kwargs = dict(simion_executable=Path(sys.executable), particle_source_seed=7,
                science_root=REPO_ROOT, layout_reference_path=document, artifact_store=SimpleNamespace(root=root),
                context=context, existing_products={'comsol_solution': reference})

            def guard(ref, **options):
                if options['expected_kind'] == 'oa_two_zone_saved_model':
                    self.assertTrue(options['require_registered_stage'])
                return nullcontext(frozen if ref == reference else None)

            def fail_simion(request, **options):
                self.assertIsInstance(request, OaTwoZoneSimionEvaluationRequest)
                raise RuntimeError('controlled SIMION failure')

            with patch.object(midgrid, 'prepare_design_materials', return_value=materials), \
                    patch.object(midgrid, 'guard_native_source', side_effect=guard), \
                    patch.object(midgrid, 'replace', return_value=context), \
                    patch('msplatform.applications.oa_two_zone_comsol.solve_two_zone_model') as solve_comsol, \
                    patch('msplatform.applications.oa_two_zone_simion.evaluate_two_zone_simion', side_effect=fail_simion) as solve_simion:
                with self.assertRaisesRegex(RuntimeError, 'controlled SIMION failure') as error:
                    midgrid.evaluate_midgrid_point(document, '20261202_120000__test__cross__reuse', **kwargs)
                self.assertEqual(error.exception.published_products, {'comsol_solution': reference})
                solve_comsol.assert_not_called()
                solve_simion.assert_called_once()
                solve_simion.reset_mock()
                frozen.data_records['source']['sha256'] = '0' * 64
                with self.assertRaisesRegex(ValueError, 'different frozen material'):
                    midgrid.evaluate_midgrid_point(document, '20261202_120000__test__cross__reuse', **kwargs)
                solve_comsol.assert_not_called()
                solve_simion.assert_not_called()
