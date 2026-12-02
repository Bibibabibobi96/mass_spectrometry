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
from msplatform.compute.oa_saved_model_cad import SavedOaModelCadRequest
from msplatform.io.manifest_records import file_record
from msplatform.workflows.oa_tof_design import design_inputs, experiment_campaign as campaign
from tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_support.candidate_fixtures import CandidateFixtures, PROJECT_ROOT, REPO_ROOT


class DirectOaCompositionTests(CandidateFixtures,unittest.TestCase):
    def test_retired_aggregate_entries_have_no_importable_module(self):
        for name in ('run_candidate','run_candidate_workflow','candidate_stage_execution',
                     'candidate_comsol_stage','candidate_simion_stage','prepare_candidate_run'):
            with self.subTest(name=name):
                self.assertIsNone(importlib.util.find_spec('msplatform.workflows.oa_candidate.'+name))

    def test_material_preparation_uses_same_source_and_refuses_seed_or_source_change_without_writes(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            source=root/'author';source.mkdir()
            self.candidate_run_inputs(source)
            project=root/'artifacts/components/single_reflection_oa_tof_mass_analyzer'
            runtime=json.loads((PROJECT_ROOT/'config/candidate_runtime.json').read_text(encoding='utf-8'))
            registered=self.registered_template_run(project,runtime['simion_template_run_id'])
            kwargs=dict(particle_source_seed=20260713,science_root=REPO_ROOT,artifact_project_root=project)
            materials=design_inputs.prepare_execution(source/'design_request.json',
                '20261202_120000__test__cross__direct-author',**kwargs)
            self.assertEqual(len(Path(materials['source_ion']['path']).read_bytes().splitlines()),100)
            self.assertEqual(materials['source_ion']['sha256'],
                '6287A54475008111A7F8AF87329F8AD08911066A564C508CFD424577D693229E')
            before={path:path.read_bytes() for path in project.rglob('*') if path.is_file()}
            repeated=design_inputs.prepare_execution(source/'design_request.json',
                '20261202_120000__test__cross__direct-author',**kwargs)
            self.assertEqual(repeated,materials)
            with self.assertRaisesRegex(ValueError,'deterministic source'):
                design_inputs.prepare_execution(source/'design_request.json',
                    '20261202_120000__test__cross__direct-author',**{**kwargs,'particle_source_seed':20260714})
            self.assertEqual(before,{path:path.read_bytes() for path in project.rglob('*') if path.is_file()})
            self.assertFalse(list(project.rglob('candidate_workflow_plan.json')))
            self.assertEqual(set(project.rglob('run_config.json')),{registered/'run_config.json'})

    def test_three_public_products_then_final_same_source_acceptance_after_cad(self):
        for mismatch in (False,True):
            with self.subTest(mismatch=mismatch),tempfile.TemporaryDirectory() as directory:
                root=Path(directory)
                source=root/'source.ion';source.write_bytes(b'particle\r\n'*100)
                other=root/'other.ion';other.write_bytes(b'other\r\n'*100)
                particles=root/'particles.csv';particles.write_text('Ion\n'+'\n'.join(map(str,range(1,101))),encoding='utf-8')
                summary=root/'transport.json'
                summary.write_text(json.dumps(dict(status='success',expected_particle_count=100,trajectory_quality=8,
                    emitted=100,crossed=100,hit=100,ion={'sha256':file_record(source)['sha256']},
                    particle_csv={'sha256':file_record(particles)['sha256']})),encoding='utf-8')
                contract=root/'contract.json';contract.write_text('{}',encoding='utf-8')
                materials={name:file_record(source) for name in ('baseline','source_ion','source_validation',
                    'template_iob','template_con','template_registration')}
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
                def calculate(request,**kwargs):
                    if isinstance(request,OaTwoZoneComsolRequest):
                        calls.append('comsol');return Product('comsol')
                    if isinstance(request,OaTwoZoneSimionEvaluationRequest):
                        calls.append('simion');return Product('simion')
                    if isinstance(request,SavedOaModelCadRequest):
                        calls.append('cad');return Product('cad')
                    self.assertIsInstance(request,TransportAcceptanceRequest)
                    calls.append('acceptance');return assess_transport_files(request)
                context=SimpleNamespace(tools={})
                with patch.object(campaign,'prepare_execution',return_value=materials),\
                        patch.object(campaign,'replace',return_value=context),\
                        patch.object(campaign,'guard_native_source',side_effect=lambda *a,**k:nullcontext()),\
                        patch.object(campaign,'calculate',side_effect=calculate):
                    args=(root/'request.json','20261202_120000__test__cross__direct-evaluation')
                    kwargs=dict(simion_executable=Path(sys.executable),particle_source_seed=20260713,
                        science_root=REPO_ROOT,artifact_store=SimpleNamespace(root=root),context=context)
                    if mismatch:
                        with self.assertRaisesRegex(RuntimeError,'particle tables differ'):
                            campaign.execute_request(*args,**kwargs)
                    else:
                        result=campaign.execute_request(*args,**kwargs)
                        self.assertEqual(result['status'],'success')
                        self.assertFalse(result['performance_claim_allowed'])
                        self.assertEqual(set(result['products']),{'comsol_solution','simion_transport','cad_delivery'})
                self.assertEqual(calls,['comsol','simion','cad','acceptance'])

    def test_each_deployed_stage_respects_explicit_campaign_wall_clock_cap(self):
        actions=('solve_oa_two_zone','evaluate_oa_two_zone_simion','export_saved_oa_cad')
        for rejected in range(3):
            with self.subTest(rejected=rejected),tempfile.TemporaryDirectory() as directory:
                root=Path(directory)
                source=root/'source';source.write_bytes(b'fixed source')
                contract=root/'contract.json';contract.write_text('{}',encoding='utf-8')
                selection=root/'selection.json'
                selection.write_text(json.dumps({'resource_budget':{'stage_wall_clock_seconds':14400}}),encoding='utf-8')
                materials={name:file_record(source) for name in ('baseline','source_ion','source_validation',
                    'template_iob','template_con','template_registration')}
                materials.update(resolved_contract=file_record(contract),analysis_contract=file_record(contract),
                                 campaign_selection=file_record(selection))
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
                with patch.object(campaign,'prepare_execution',return_value=materials),\
                        patch.object(campaign,'replace',return_value=context),\
                        patch.object(campaign,'guard_native_source',side_effect=lambda *a,**k:nullcontext()),\
                        patch.object(campaign,'calculate',return_value=published) as calculate:
                    with self.assertRaisesRegex(ValueError,actions[rejected]+' wall clock exceeds the campaign cap'):
                        campaign.execute_request(root/'request.json','20261202_120000__test__cross__cap',
                            simion_executable=Path(sys.executable),particle_source_seed=7,science_root=REPO_ROOT,
                            artifact_store=SimpleNamespace(root=root),context=context)
                self.assertEqual(calculate.call_count,0)
                self.assertEqual(source.read_bytes(),b'fixed source')
