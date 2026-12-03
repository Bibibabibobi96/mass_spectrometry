"""Exercise the sole actual CAD adapter with a controlled native callback."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.applications.oa_saved_model_cad import execute_saved_oa_cad
from msplatform.io.manifest_records import file_record
from msplatform.execution.terminal_publication import publish_terminal_state
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.context import ExecutionContext
from msplatform.execution.owner import run_managed_stage
from msplatform.execution.resources import resource_path
from msplatform.execution.run_session import RunSession
from msplatform.compute.api import calculate
from msplatform.compute.oa_saved_model_cad import SavedOaModelCadRequest
from msplatform.results.artifacts import open_artifact
from msplatform.storage import ArtifactStore
from tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_two_zone_comsol_calculation import ControlledSession
from tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_support.ideal_source_workflow import (
    owned_workflow_environment, retained_workspace,
)


class CadSession(ControlledSession):
    expected_operation_ids=('export_cad',)

    def __init__(self, root, arm):
        super().__init__(root, arm)
        self.file_roles = {}

    def declare_file(self, path, role):
        canonical = super().declare_file(path, role)
        if self.file_roles.setdefault(str(canonical), role) != role:
            raise ValueError('Declared file retention role changed')
        return canonical

    def run_process(self,operation,**kwargs):
        self.calls.append(operation)
        self.asserted_task=Path(kwargs['arguments'][kwargs['arguments'].index('-TaskScript')+1])
        task=self.asserted_task.read_text(encoding='utf-8')
        assert 'ms_export_oatof_to_solidworks(' in task
        assert 'run_candidate' not in task
        guards={Path(row['path']).name for row in kwargs['immutable_input_records']}
        assert {'cad_export_task.m','ms_export_oatof_to_solidworks.m','oatof_cad_export_manifest.m'}<=guards
        environment=kwargs['environment']
        output=Path(environment['OATOF_CANDIDATE_CAD_DIR'])
        output.mkdir(parents=True)
        members={name:output/name for name in ('assembly.sldasm','all.step','parts.csv','part.sldprt','part.step')}
        for path in members.values():
            path.write_bytes(b'INERT CAD FIXTURE; NOT NATIVE GEOMETRY')
        report=dict(export=dict(stepPath=str(members['all.step']),manifestPath=str(members['parts.csv']),
            partStepPaths=[str(members['part.step'])]),solidWorks=dict(solidWorksRevision='30.5',partCount=1,
                parts=[dict(sldprtPath=str(members['part.sldprt']))],
                assembly=dict(sldasmPath=str(members['assembly.sldasm']),componentCount=1,
                              saveErrors=0,saveWarnings=1 if self.arm=='bad_save' else 0)))
        (output/'oaTOF_solidworks_export_report.json').write_text(json.dumps(report),encoding='utf-8')
        report_path=Path(kwargs['arguments'][kwargs['arguments'].index('-ReportPath')+1])
        report_path.write_text('STATUS=PASS\n',encoding='utf-8')
        completion=Path(kwargs['arguments'][kwargs['arguments'].index('-CompletionPath')+1])
        completion.write_text(json.dumps(dict(schema_version=1,role='comsol_launcher_completion',run_id=self.run_id,
            operations=[dict(operation_id='INERT_NATIVE_CALLBACK',observation=dict(exit_confirmed=True,returncode=0,
                process_id=123,process_started_at_utc_ticks=456))],
            host_release=dict(inherited=True,token='inert-cad-fixture',result=None,error=None))),encoding='utf-8')


class SavedModelCadCalculationTests(unittest.TestCase):
    def test_sealed_original_context_is_read_only_and_never_a_fresh_identity(self):
        from msplatform.adapters.comsol.oa_two_zone_model import validate_saved_context, validate_sealed_saved_context
        from msplatform.io.file_identity import guarded_file_identity
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            model=root/'source.mph';model.write_bytes(b'INERT ORIGINAL MODEL')
            contract=root/'contract.json';contract.write_text('{}',encoding='utf-8')
            source=root/'original.ion';source.write_bytes(b'INERT ORIGINAL RELEASE')
            saved=root/'context.json'
            original=dict(schema_version=1,role='oatof_saved_particle_solution',label='ContractCandidate',
                solution_tag='sol2',dataset_tag='pdset1',native_particle_solve_count=1,particle_count=100,
                model_save_state='gui_update_complete',saved_model_bytes=model.stat().st_size,
                contract_path=str(contract),source_path=str(source),solution_times_s=[0,0.0002])
            saved.write_text(json.dumps(original),encoding='utf-8')
            raw=saved.read_bytes();record=file_record(saved)
            with guarded_file_identity(saved,expected_bytes=record['bytes'],expected_sha256=record['sha256']):
                self.assertEqual(validate_sealed_saved_context(model,saved,contract,source,writer_stopped=True),original)
                with self.assertRaisesRegex(ValueError,'fresh two-zone native context identity'):
                    validate_saved_context(model,saved,contract,source,writer_stopped=True)
            self.assertEqual(saved.read_bytes(),raw)
            current=dict(original,schema_version=2,role='oa_tof_two_zone_saved_particle_solution',
                native_mode='oa_two_zone_comsol',label='OaTwoZoneN100')
            saved.write_text(json.dumps(current),encoding='utf-8')
            current_record=file_record(saved)
            with guarded_file_identity(saved,expected_bytes=current_record['bytes'],expected_sha256=current_record['sha256']):
                self.assertEqual(validate_sealed_saved_context(model,saved,contract,source,writer_stopped=True),current)
            for change in (dict(schema_version=3),dict(native_mode='oa_two_zone_comsol'),
                           dict(schema_version=2,role='oa_tof_two_zone_saved_particle_solution',
                                native_mode='oa_two_zone_comsol')):
                with self.subTest(change=change):
                    saved.write_text(json.dumps(dict(original,**change)),encoding='utf-8')
                    with self.assertRaises(ValueError):
                        validate_sealed_saved_context(model,saved,contract,source,writer_stopped=True)
            with self.assertRaises((ValueError,OSError)):
                with guarded_file_identity(saved,expected_bytes=record['bytes'],expected_sha256=record['sha256']):
                    validate_sealed_saved_context(model,saved,contract,source,writer_stopped=True)

    def test_public_saved_model_export_publishes_manifest_bound_roles_with_short_path(self):
        with retained_workspace() as root:
            policy_path = root / 'stages.json'
            capacity_path = root / 'capacity.json'
            limits = dict(wall_clock_seconds=120, transient_run_directory_bytes=67108864,
                process_tree_working_set_bytes=536870912, minimum_system_available_memory_bytes=1,
                compact_final_retained_bytes=67108864, automatic_retry_count=0)
            retention = dict(policy_version=1, **{'class': 'solver_review'}, reason='inert CAD leaf for Store contract')
            policy_path.write_text(json.dumps(dict(schema_version=1, role='execution_stage_policy',
                stages={'export_saved_oa_cad': dict(limits=limits, artifact_retention=retention)})), encoding='utf-8')
            capacity = json.loads(resource_path('artifact_capacity_policy.json').read_text(encoding='utf-8'))
            capacity_path.write_text(json.dumps(dict(capacity, target_gib=1, minimum_free_gib=0)), encoding='utf-8')
            context = ExecutionContext(workspace=root, python_executable=Path(sys.executable),
                powershell_executable=Path(shutil.which('pwsh')),
                tools=dict(comsol_launcher=Path(sys.executable), matlab_root=root),
                host_state_path=root / 'PRIVATE_TEST_HOST.sqlite3', policy_path=resource_path('host_resource_policy.json'),
                execution_root=root / 'aliases', capacity_policy_path=capacity_path, stage_policy_path=policy_path)
            store = ArtifactStore(root / 'store')

            def published_source(session):
                model = session.declare_file(session.result_dir / 'source.mph', 'solver_native_binary')
                model.parent.mkdir(parents=True, exist_ok=True)
                model.write_bytes(b'INERT MODEL FIXTURE; NOT COMMERCIAL OUTPUT')
                data = {'model': file_record(model, 'solver_native_binary')}
                for name in ('resolved_contract', 'source', 'source_validation', 'analysis_contract', 'build_report',
                             'build_completion', 'raw_events', 'analysis_request', 'analysis_receipt', 'sync_report'):
                    path = session.declare_file(session.result_dir / f'{name}.json', 'required_evidence')
                    path.write_text('{}', encoding='utf-8')
                    data[name] = file_record(path, 'required_evidence')
                saved = session.declare_file(session.result_dir / 'saved_context.json', 'required_evidence')
                saved.write_text(json.dumps(dict(schema_version=2, role='oa_tof_two_zone_saved_particle_solution',
                    native_mode='oa_two_zone_comsol', label='OaTwoZoneN100',
                    solution_tag='sol2', dataset_tag='pdset1', native_particle_solve_count=1, particle_count=100,
                    model_save_state='gui_update_complete', saved_model_bytes=model.stat().st_size,
                    contract_path=data['resolved_contract']['path'], source_path=data['source']['path'],
                    solution_times_s=[0.0, 0.0001])), encoding='utf-8')
                data['saved_context'] = file_record(saved, 'required_evidence')
                metadata = dict(field_solver='comsol', particle_tracer='comsol', accelerator_variant='two_zone',
                    particle_count=100, solution_tag='sol2', dataset_tag='pdset1', native_particle_solve_count=1,
                    scientific_qualification='not_granted', model_save_state='gui_update_complete',
                    export_status='complete', analysis_status='complete', sync_status='complete')
                paths = [record['path'] for record in data.values()]
                return dict(status='success', summary={'fixture': 'inert model bytes'},
                    output_paths=paths, required_output_paths=paths, retention_preserve_paths=[],
                    manifest_extra_fields={'products': {'saved_model': dict(schema_version=1,
                        kind='oa_two_zone_saved_model', status='complete', metadata=metadata, data=data)}})

            actual_process = RunSession.run_process
            native_calls = []

            def controlled(session, operation, **kwargs):
                self.assertEqual(operation, 'export_cad')
                self.assertNotEqual(session.run_dir, session.artifact_run_dir)
                observed = actual_process(session, operation, executable=Path(sys.executable),
                    arguments=['-c', "print('INERT CAD LEAF; NO COMMERCIAL TOOL')"], role='GATE',
                    stage='theory_compute', limits=limits, immutable_input_records=kwargs['immutable_input_records'])
                CadSession.run_process(SimpleNamespace(calls=native_calls, arm='success', run_id=session.run_id),
                                       operation, **kwargs)
                return observed

            with owned_workflow_environment(), patch.dict(os.environ,
                    {'MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH': str(context.host_state_path)}, clear=False):
                producer = run_managed_stage(context, artifact_store=store,
                    descriptor=dict(project='single_reflection_oa_tof_mass_analyzer', mode='oa_two_zone_comsol', software=[]),
                    run_id='20261202_120000__test__python__saved-oa-cad-source', payload={'fixture': 'inert'},
                    committed_new_bytes=16777216, commitment_inputs=[file_record(policy_path, 'required_evidence')],
                    retention=retention, expected_operation_ids=(), operation_dependencies={}, action=published_source,
                    action_record=file_record(Path(__file__), 'required_evidence'), completion_api=no_particle_batch_completion_api)
                reference = dict(manifest=producer['manifest'], product_id='saved_model')
                original = Path(reference['manifest']['path']).read_bytes()
                with patch.object(RunSession, 'run_process', controlled):
                    product = calculate(SavedOaModelCadRequest(reference), context=context, artifact_store=store)
            self.assertEqual(native_calls, ['export_cad'])
            self.assertEqual(Path(reference['manifest']['path']).read_bytes(), original)
            with patch.object(RunSession, 'run_process', side_effect=AssertionError('cold read launched a process')):
                cold = open_artifact(product.reference, expected_kind='solidworks_saved_model_cad')
            self.assertEqual(cold.producer['status'], 'success')
            self.assertEqual(cold.metadata['source_model_reference'], reference)
            self.assertEqual(cold.data_records['cad_report']['retention_role'], 'required_evidence')
            self.assertEqual(cold.data_records['component_manifest']['retention_role'], 'required_evidence')
            self.assertEqual(cold.data_records['part_0001']['retention_role'], 'solver_native_binary')

    def test_public_cad_rejects_readable_failed_raw_model_before_owner_or_process(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            payload=root/'inert_native_fixture.bin'
            payload.write_bytes(b'INERT RAW MODEL FIXTURE; NOT COMMERCIAL OUTPUT')
            record=file_record(payload,'required_evidence')
            metadata=dict(field_solver='comsol',particle_tracer='comsol',accelerator_variant='two_zone',
                particle_count=100,solution_tag='sol2',dataset_tag='pdset1',native_particle_solve_count=1,
                scientific_qualification='not_granted',model_save_state='raw_complete',
                export_status='failed',analysis_status='not_run',sync_status='not_run')
            data={name:record for name in ('model','saved_context','resolved_contract','source','source_validation',
                                          'analysis_contract','build_report','build_completion')}
            manifest=dict(schema_version=2,role='simulation_run_manifest',status='failed',run_id=root.name,
                project='single_reflection_oa_tof_mass_analyzer',mode='oa_two_zone_comsol',
                inputs={},outputs=[record],products={'saved_model':dict(schema_version=1,
                    kind='oa_two_zone_saved_model',status='complete',metadata=metadata,data=data)})
            publish_terminal_state(root,{'status':'failed'},manifest)
            reference=dict(manifest=file_record(root/'run_manifest.json'),product_id='saved_model')
            readable=open_artifact(reference,expected_kind='oa_two_zone_saved_model')
            self.assertEqual(readable.metadata['model_save_state'],'raw_complete')
            with patch('msplatform.applications.oa_saved_model_cad.run_managed_stage') as owner:
                with self.assertRaisesRegex(ValueError,'completed cold synchronization'):
                    calculate(SavedOaModelCadRequest(reference),context=None,artifact_store=None)
            owner.assert_not_called()

    def test_exact_saved_adapter_task_source_identity_and_native_count_save_admission(self):
        for arm in ('success','bad_save'):
            with self.subTest(arm=arm),tempfile.TemporaryDirectory() as directory:
                root=Path(directory)
                model=root/'source.mph';model.write_bytes(b'INERT SOURCE FIXTURE')
                context=root/'source.context.json';context.write_text('{}',encoding='utf-8')
                original=model.read_bytes()
                session=CadSession(root,arm)
                kwargs=dict(source_reference=dict(manifest=file_record(context),product_id='saved_model'),
                    source_model=file_record(model,'solver_native_binary'),source_context=file_record(context),limits={})
                if arm=='bad_save':
                    with self.assertRaisesRegex(ValueError,'original native save/count conditions'):
                        execute_saved_oa_cad(session,**kwargs)
                else:
                    result=execute_saved_oa_cad(session,**kwargs)
                    product=result['manifest_extra_fields']['products']['cad']
                    self.assertEqual(product['metadata']['native_reopen_status'],'not_verified')
                    self.assertEqual(product['metadata']['native_field_solve_count'],0)
                    self.assertEqual(product['metadata']['native_particle_solve_count'],0)
                    self.assertEqual(product['metadata']['component_count'],1)
                    self.assertEqual(set(product['data']),{'source_model','source_context','report','cad_report',
                        'assembly','step','component_manifest','part_0001','part_step_0001'})
                    self.assertEqual(Path(product['data']['assembly']['path']).suffix,'.sldasm')
                self.assertEqual(session.calls,['export_cad'])
                self.assertEqual(model.read_bytes(),original)
