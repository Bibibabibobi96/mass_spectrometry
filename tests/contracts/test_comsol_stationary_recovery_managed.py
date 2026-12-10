"""Exercise recovery with real owner/receipts and an inert external launcher."""
import copy
import json
import os
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from tests.contracts import test_execution_runtime as execution_fixture
from msplatform.adapters.comsol import assembly_field_solution, native_execution
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.io.manifest_records import freeze_file
from msplatform.execution.owner import run_managed_stage, standalone_native_store
from msplatform.execution.processes import ProcessExecutionError
from msplatform.execution.run_session import RunSession
from msplatform.io.manifest_records import file_record, verify_record
from msplatform.results.artifacts import open_artifact
from msplatform.storage.store import ArtifactStore


def _prepared_source(helper, root, context, retention, store):
    """Publish an inert model bound to an actual supported Assembly projection."""
    from msplatform import assembly, components, examples
    from msplatform.adapters.comsol.geometry_execution import resolve_geometry_request

    example = examples.load_example_document('rf_split_oatof_native_small_v1')
    recipe = copy.deepcopy(example['composition'])
    recipe['containments'] = []
    recipe['instances'] = recipe['instances'][:1]
    recipe['connections'] = []
    instrument = assembly.assemble(recipe, {'multipole': components.resolve_component(example['component_requests']['multipole'])})
    resolved = resolve_geometry_request(instrument, outer_box_mm={'min': [-1000, -1000, -1000], 'max': [1000, 1000, 2000]},
                                        geometry_validation={'position_mm': 1e-6, 'normal_abs': 1e-6})
    projection = resolved['projection']
    groups = projection['electrode_groups']
    assert len(groups) == 8
    keys = [group['instance_id'] + '/' + group['electrode_group_id'] for group in groups]
    baseline = {'group_keys': keys, 'group_faces': [[2 + i] for i in range(len(keys))],
                'vacuum_domains': [1], 'outer_faces': [20, 21]}
    request = {'group_voltages': [{'instance_id': group['instance_id'], 'electrode_group_id': group['electrode_group_id'],
                                  'voltage_v': 17.0 if i == 0 else 0.0} for i, group in enumerate(groups)],
               'relative_permittivity': 1.0, 'exterior': {'kind': 'potential', 'voltage_v': 0.0},
               'mesh': {'global_automatic_level': 5, 'electrode_hmax_mm': 4.0}, 'study': {'kind': 'stationary'}}

    def write_records(session, values):
        records = {}
        for name, value in values.items():
            role = 'solver_native_binary' if name == 'model' else 'required_evidence'
            path = session.declare_file(session.result_dir / (name + ('.mph' if name == 'model' else '.json')), role)
            path.write_text(value if name == 'model' else json.dumps(value), encoding='utf8')
            records[name] = file_record(path, role)
        return records

    def geometry_action(session):
        records = write_records(session, {'projection': projection})
        paths = [record['path'] for record in records.values()]
        return dict(status='success', summary={'synthetic': True}, output_paths=paths, required_output_paths=paths,
                    retention_preserve_paths=[], manifest_extra_fields={'products': {'geometry': dict(
                        schema_version=1, kind='geometry_artifact', status='complete',
                        metadata={'backend': 'comsol'}, data=records)}})

    with standalone_native_store(store, task_key="stationary-prepared-source", budget=128*1024**2):
     args = helper._arguments(root, geometry_action)
     args.update(artifact_store=store, retention=retention, run_id='20261114_125900__build__python__geometry',
                 payload={'action': 'build_comsol_geometry', 'assembly': resolved['assembly'], 'projection': projection},
                 action_record=file_record(Path(__file__), 'required_evidence'), completion_api=no_particle_batch_completion_api)
     geometry = run_managed_stage(context, **args)

     def prepared_action(session):
         session.add_input('geometry_manifest', geometry['manifest'])
         values = dict(model='inert prepared model', request=request, projection=projection, descriptor={},
                       geometry_validation=resolved['validation'], reopen_geometry=baseline, build_model={}, reopen_model={})
         records = write_records(session, values)
         geometry_path = session.declare_file(session.result_dir / 'geometry_manifest.json', 'required_evidence')
         freeze_file(Path(geometry['manifest']['path']), geometry_path)
         records['geometry_manifest'] = file_record(geometry_path, 'required_evidence')
         paths = [record['path'] for record in records.values()]
         return dict(status='success', summary={'synthetic': True}, output_paths=paths, required_output_paths=paths,
                     retention_preserve_paths=[], manifest_extra_fields={'products': {'model': dict(
                         schema_version=1, kind='prepared_model', status='complete',
                         metadata=dict(backend='comsol', scope='assembly_electrostatic_unsolved',
                                       field_status='not_solved', native_reopen_verified=True,
                                       geometry_source_reference={'manifest': geometry['manifest'], 'product_id': 'geometry'}), data=records)}})

     args = helper._arguments(root, prepared_action)
     args.update(artifact_store=store, retention=retention, run_id='20261114_130000__build__python__prepared-model',
                 source_references=[{'manifest_record': geometry['manifest']}],
                 action_record=file_record(Path(__file__), 'required_evidence'), completion_api=no_particle_batch_completion_api)
     made = run_managed_stage(context, **args)
    return open_artifact({'manifest': made['manifest'], 'product_id': 'model'}, expected_kind='prepared_model')


class StationaryRecoveryManagedTests(unittest.TestCase):
    @patch.dict(os.environ, {'MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN': ''})
    def test_failed_owner_output_recovers_and_tamper_refuses(self):
        with tempfile.TemporaryDirectory(prefix='stationary-recovery-owner-') as directory:
            root = Path(directory)
            helper = execution_fixture.NormalOwnerTests()
            capacity = root / 'capacity.json'
            capacity.write_text(json.dumps(helper._policy()), encoding='utf-8')
            matlab = root / 'bin' / 'matlab.exe'
            matlab.parent.mkdir()
            matlab.write_bytes(b'inert MATLAB fixture')
            context = replace(helper._context(root), capacity_policy_path=capacity,
                host_state_path=Path(os.environ.get('MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH', root / 'host_resources.sqlite3')),
                tools={'comsol_launcher': Path(sys.executable), 'matlab_root': root})
            context.workspace.mkdir(parents=True)
            limits = {'wall_clock_seconds': 120, 'transient_run_directory_bytes': 64 * 1024**2,
                'process_tree_working_set_bytes': 1024**3, 'minimum_system_available_memory_bytes': 1,
                'compact_final_retained_bytes': 64 * 1024**2, 'automatic_retry_count': 0}
            retention = {'policy_version': 1, 'class': 'solver_review', 'reason': 'inert stationary recovery test'}
            policy = root / 'stages.json'
            stage = {'limits': limits, 'artifact_retention': retention}
            policy.write_text(json.dumps({'schema_version': 1, 'role': 'execution_stage_policy',
                'stages': {'solve_assembly_stationary': stage, 'recover_assembly_stationary': stage}}), encoding='utf-8')
            context = replace(context, stage_policy_path=policy)
            store = ArtifactStore(root / "stationary-store")
            source = _prepared_source(helper, root, context, retention, store)
            source_bytes = {key: source.data_path(key).read_bytes() for key in source.data_records}
            control = context.workspace / 'inert-control.json'
            control.write_text(json.dumps({'case': 'reopen_failure'}), encoding='utf-8')
            original = native_execution.freeze_native_sources
            def sources(session, names):
                _, records = original(session, names)
                target = session.declare_file(session.input_dir / 'native_sources/inert_stationary_launcher.ps1', 'required_evidence')
                freeze_file(Path(__file__).parent / 'test_support/assembly_stationary_recovery_launcher.ps1', target)
                record = file_record(target, 'required_evidence')
                session.add_input('inert_launcher', record)
                return target, [*records, record]
            original_run_process = RunSession.run_process
            def inert_transport(session, operation_id, **kwargs):
                self.assertEqual((kwargs['role'], kwargs['stage']), ('COMSOL', 'solver'))
                self.assertIn('inert_stationary_launcher.ps1', ' '.join(kwargs['arguments']))
                kwargs.update(role='GATE', stage='stationary_inert_transport')
                return original_run_process(session, operation_id, **kwargs)
            with (patch.object(native_execution, 'freeze_native_sources', side_effect=sources),
                  patch.object(RunSession, 'run_process', new=inert_transport)):
                with self.assertRaises(ProcessExecutionError):
                    assembly_field_solution.solve_stationary(source, solver_numerics={'kind': 'comsol_stationary_default'}, context=context, artifact_store=store)
                manifests = list(store.root.glob('assets/native_stage/*/*/runs/*assembly-field*/run_manifest.json'))
                self.assertEqual(len(manifests), 1)
                failed_path = manifests[0]
                failed_bytes = failed_path.read_bytes()
                failed = json.loads(failed_bytes)
                self.assertEqual(failed['status'], 'failed')
                outputs = {Path(record['path']).name: record for record in failed['outputs']}
                selected = outputs['assembly-stationary-field.mph']
                verify_record('actual failed output', selected)
                selected_path = Path(selected['path'])
                selected_bytes = selected_path.read_bytes()
                failed_record = file_record(failed_path, 'required_evidence')
                control.write_text(json.dumps({'case': 'recovery', 'borrowed_model': str(selected_path)}), encoding='utf-8')
                matlab.unlink()
                with patch('msplatform.execution.owner.run_managed_stage') as missing_runtime:
                    with self.assertRaisesRegex(ValueError, 'stationary recovery requires explicit tool: matlab'):
                        assembly_field_solution.recover_stationary(failed_record, selected_output=selected,
                                                                   context=context, artifact_store=store)
                    missing_runtime.assert_not_called()
                self.assertEqual(failed_path.read_bytes(), failed_bytes)
                self.assertEqual(selected_path.read_bytes(), selected_bytes)
                matlab.write_bytes(b'inert MATLAB fixture')
                recovered = assembly_field_solution.recover_stationary(failed_record, selected_output=selected, context=context, artifact_store=store)
                self.assertEqual(recovered.kind, 'field_solution')
                from msplatform.execution.native_source_guard import guard_native_source
                with guard_native_source(recovered.reference, expected_kind='field_solution',
                        expected_artifact_root=context.workspace / 'artifacts', artifact_store=store) as guarded:
                    self.assertEqual(guarded.data_path('model'), selected_path.resolve())
                from msplatform.execution.native_source_guard import guard_failed_store_evidence
                with store._db() as db:
                    asset_id, token = db.execute("SELECT id,work FROM assets WHERE state='failed'").fetchone()
                    binding_id, original_state, original_completion = db.execute('''SELECT b.id,b.state,b.completion
                        FROM native_bindings b JOIN native_binding_controls c ON c.binding_id=b.id
                        WHERE c.control_id=? LIMIT 1''', (token[8:],)).fetchone()
                for target, value in (('asset', 'publishing'), ('binding', 'active'), ('receipt', None)):
                    try:
                        with store._transaction() as db:
                            if target == 'asset':
                                db.execute('UPDATE assets SET state=? WHERE id=?', (value, asset_id))
                            elif target == 'binding':
                                db.execute('UPDATE native_bindings SET state=? WHERE id=?', (value, binding_id))
                            else:
                                db.execute('UPDATE native_bindings SET completion=? WHERE id=?', (value, binding_id))
                        with self.subTest(invalid=target), self.assertRaises(ValueError):
                            with guard_failed_store_evidence(store, failed_record, selected):
                                self.fail('invalid failed evidence was accepted')
                    finally:
                        with store._transaction() as db:
                            db.execute("UPDATE assets SET state='failed' WHERE id=?", (asset_id,))
                            db.execute('UPDATE native_bindings SET state=?,completion=? WHERE id=?',
                                       (original_state, original_completion, binding_id))
                self.assertEqual(recovered.data_path('model'), selected_path.resolve())
                self.assertEqual(recovered.data_path('model').read_bytes(), selected_bytes)
                recovered_manifest = json.loads(recovered.manifest_location.read_text(encoding='utf-8-sig'))
                row = json.loads(recovered.data_path('reopen_solution').read_text(encoding='utf-8-sig'))
                self.assertEqual((row['operation'], row['compute_calls']), ('recover', 0))
                self.assertEqual(recovered_manifest['status'], 'success')
                self.assertEqual(recovered_manifest['inputs']['borrowed_solution'], selected)
                completion = json.loads((recovered.manifest_location.parent / 'results/execution_completion.json').read_text(encoding='utf-8-sig'))
                self.assertEqual([v['operation_id'] for v in completion['writer_completion']['operations']], ['reopen_solution'])
                self.assertTrue(completion['writer_completion']['operations'][0]['observation']['exit_confirmed'])
                self.assertEqual(completion['writer_completion']['operations'][0]['observation']['returncode'], 0)
                self.assertIsNone(completion['writer_completion']['resource_releases'][0]['completion_receipt']['host_release']['error'])
                failed_completion_path = failed_path.parent / 'results/execution_completion.json'
                failed_completion_bytes = failed_completion_path.read_bytes()
                failed_completion = json.loads(failed_completion_bytes)
                failed_host = failed_completion['writer_completion']['resource_releases'][0]['completion_receipt']['host_release']
                for inherited in (False, True):
                    try:
                        failed_host['inherited'] = inherited
                        failed_host['result'] = None if inherited else {'status': 'released', 'token': failed_host['token']}
                        failed_host['error'] = 'synthetic release failure'
                        failed_completion_path.write_text(json.dumps(failed_completion), encoding='utf-8')
                        changed_manifest = json.loads(failed_bytes)
                        for output_record in changed_manifest['outputs']:
                            if Path(output_record['path']) == failed_completion_path:
                                output_record.update(file_record(failed_completion_path, 'required_evidence'))
                        failed_path.write_text(json.dumps(changed_manifest), encoding='utf-8')
                        changed_record = file_record(failed_path, 'required_evidence')
                        with patch.object(RunSession, 'run_process', side_effect=AssertionError('must not launch')) as launch:
                            with self.assertRaises(ValueError):
                                assembly_field_solution.recover_stationary(changed_record, selected_output=selected, context=context, artifact_store=store)
                            launch.assert_not_called()
                    finally:
                        failed_completion_path.write_bytes(failed_completion_bytes)
                        failed_path.write_bytes(failed_bytes)
                self.assertEqual(failed_path.read_bytes(), failed_bytes)
                self.assertEqual({key: source.data_path(key).read_bytes() for key in source.data_records}, source_bytes)
                selected_path.write_bytes(selected_bytes + b'tampered')
                try:
                    with patch.object(RunSession, 'run_process', side_effect=AssertionError('must not launch')) as launch:
                        with self.assertRaises((AssertionError, ValueError)):
                            assembly_field_solution.recover_stationary(failed_record, selected_output=selected, context=context, artifact_store=store)
                        launch.assert_not_called()
                finally:
                    selected_path.write_bytes(selected_bytes)

    @patch.dict(os.environ, {'MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN': ''})
    def test_reused_workpoint_failure_recovers_with_exact_mesh_and_voltages(self):
        with tempfile.TemporaryDirectory(prefix='stationary-recovery-owner-') as directory:
            root = Path(directory)
            helper = execution_fixture.NormalOwnerTests()
            capacity = root / 'capacity.json'
            capacity.write_text(json.dumps(helper._policy()), encoding='utf-8')
            matlab = root / 'bin' / 'matlab.exe'
            matlab.parent.mkdir()
            matlab.write_bytes(b'inert MATLAB fixture')
            context = replace(helper._context(root), capacity_policy_path=capacity,
                host_state_path=Path(os.environ.get('MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH', root / 'host_resources.sqlite3')),
                tools={'comsol_launcher': Path(sys.executable), 'matlab_root': root})
            context.workspace.mkdir(parents=True)
            limits = {'wall_clock_seconds': 120, 'transient_run_directory_bytes': 64 * 1024**2,
                'process_tree_working_set_bytes': 1024**3, 'minimum_system_available_memory_bytes': 1,
                'compact_final_retained_bytes': 64 * 1024**2, 'automatic_retry_count': 0}
            retention = {'policy_version': 1, 'class': 'solver_review', 'reason': 'inert stationary recovery test'}
            policy = root / 'stages.json'
            stage = {'limits': limits, 'artifact_retention': retention}
            policy.write_text(json.dumps({'schema_version': 1, 'role': 'execution_stage_policy',
                'stages': {'solve_assembly_stationary': stage, 'recover_assembly_stationary': stage}}), encoding='utf-8')
            context = replace(context, stage_policy_path=policy)
            store = ArtifactStore(root / "stationary-store")
            source = _prepared_source(helper, root, context, retention, store)
            source_bytes = {key: source.data_path(key).read_bytes() for key in source.data_records}
            control = context.workspace / 'inert-control.json'
            control.write_text(json.dumps({'case': 'parent_success'}), encoding='utf-8')
            original = native_execution.freeze_native_sources
            def sources(session, names):
                _, records = original(session, names)
                target = session.declare_file(session.input_dir / 'native_sources/inert_stationary_launcher.ps1', 'required_evidence')
                freeze_file(Path(__file__).parent / 'test_support/assembly_stationary_recovery_launcher.ps1', target)
                record = file_record(target, 'required_evidence')
                session.add_input('inert_launcher', record)
                return target, [*records, record]
            original_run_process = RunSession.run_process
            def inert_transport(session, operation_id, **kwargs):
                self.assertEqual((kwargs['role'], kwargs['stage']), ('COMSOL', 'solver'))
                self.assertIn('inert_stationary_launcher.ps1', ' '.join(kwargs['arguments']))
                kwargs.update(role='GATE', stage='stationary_inert_transport')
                return original_run_process(session, operation_id, **kwargs)
            with (patch.object(native_execution, 'freeze_native_sources', side_effect=sources),
                  patch.object(RunSession, 'run_process', new=inert_transport)):
                parent = assembly_field_solution.solve_stationary(source, solver_numerics={'kind':'comsol_stationary_default'}, context=context, artifact_store=store)
                old_request = json.loads(parent.data_path('request').read_text(encoding='utf-8-sig'))
                new_request = json.loads(json.dumps(old_request))
                new_request['group_voltages'][0]['voltage_v'] = 18.0
                parent_bytes = parent.data_path('model').read_bytes()
                stage['runtime']={'mph_save_optimization':'size'}
                policy.write_text(json.dumps({'schema_version':1,'role':'execution_stage_policy','stages':{'solve_assembly_stationary':stage,'recover_assembly_stationary':{key:value for key,value in stage.items() if key!='runtime'}}}),encoding='utf-8')
                control.write_text(json.dumps({'case':'reuse_success'}),encoding='utf-8')
                normal=assembly_field_solution.solve_stationary(parent,solver_numerics={'kind':'comsol_stationary_default'},request=new_request,context=context, artifact_store=store)
                self.assertEqual(normal.data_path('prepared_manifest').read_bytes(),source.manifest_location.read_bytes())
                normal_manifest=json.loads(normal.manifest_location.read_text(encoding='utf-8-sig'))
                self.assertEqual(normal.metadata['mph_save_optimization'],'size')
                self.assertEqual(json.loads(normal.data_path('solve_stationary').read_text(encoding='utf-8-sig'))['mph_save_optimization'],'size')
                bound=normal_manifest['inputs']['upstream_prepared_manifest']
                self.assertTrue(Path(bound['path']).is_absolute())
                self.assertEqual(normal_manifest['products']['solution']['data']['prepared_manifest']['sha256'],bound['sha256'])
                self.assertEqual(parent.data_path('model').read_bytes(),parent_bytes)
                control.write_text(json.dumps({'case':'reuse_reopen_failure'}),encoding='utf-8')
                with self.assertRaises(ProcessExecutionError):
                    assembly_field_solution.solve_stationary(parent,solver_numerics={'kind':'comsol_stationary_default'},request=new_request,context=context, artifact_store=store)
                manifests=list(store.root.glob('assets/native_stage/*/*/runs/*assembly-field*/run_manifest.json'))
                failed_paths=[path for path in manifests if json.loads(path.read_text(encoding='utf-8-sig'))['status']=='failed']
                self.assertEqual(len(failed_paths),1);failed_path=failed_paths[0];failed_bytes=failed_path.read_bytes()
                failed=json.loads(failed_bytes);outputs={Path(record['path']).name:record for record in failed['outputs']}
                self.assertIn('solve_stationary.json',outputs)
                failed_record=file_record(failed_path,'required_evidence')
                for name in ('assembly-stationary-field.mph','assembly-stationary-computed-raw.mph'):
                    selected=outputs[name];verify_record('failed selected output',selected);selected_path=Path(selected['path']);selected_bytes=selected_path.read_bytes()
                    control.write_text(json.dumps({'case':'reuse_recovery','borrowed_model':str(selected_path)}),encoding='utf-8')
                    recovered=assembly_field_solution.recover_stationary(failed_record,selected_output=selected,context=context, artifact_store=store)
                    self.assertEqual(recovered.data_path('model'),selected_path.resolve())
                    self.assertEqual(json.loads(recovered.data_path('request').read_text(encoding='utf-8-sig')),new_request)
                    self.assertEqual(recovered.data_path('prepared_manifest').read_bytes(),source.manifest_location.read_bytes())
                    self.assertEqual(selected_path.read_bytes(),selected_bytes)
                for case in ('reuse_recovery_bad_mesh','reuse_recovery_bad_voltage'):
                    selected=outputs['assembly-stationary-field.mph'];control.write_text(json.dumps({'case':case,'borrowed_model':selected['path']}),encoding='utf-8')
                    with self.subTest(case=case),self.assertRaises(ValueError):
                        assembly_field_solution.recover_stationary(failed_record,selected_output=selected,context=context, artifact_store=store)
                self.assertEqual(failed_path.read_bytes(),failed_bytes)
                self.assertEqual(parent.data_path('model').read_bytes(),parent_bytes)
                self.assertEqual({key:source.data_path(key).read_bytes() for key in source.data_records},source_bytes)
