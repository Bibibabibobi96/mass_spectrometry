"""Inert Store producer admission and canonical native-family publication."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.applications import mr_native_family as family


class NativeFamilyTests(unittest.TestCase):
    def limits(self):
        return dict(wall_clock_seconds=10, transient_run_directory_bytes=1000,
            process_tree_working_set_bytes=1000, minimum_system_available_memory_bytes=1,
            compact_final_retained_bytes=1000, automatic_retry_count=0)

    def source(self, root):
        source = root/'generation'
        source.mkdir()
        for name in ('cache_manifest.json', 'mrtof_analyzer_corridor.standalone_responses.json'):
            (source/name).write_text('{}')
        return source, dict(schema_version=3, files=[dict(name='mrtof_analyzer_corridor.pa#', bytes=10)])

    def responses(self):
        return [SimpleNamespace(bytes=10, response_id=i) for i in range(1, 9)]

    def test_explicit_capacity_and_current_generation_are_required(self):
        with TemporaryDirectory() as temporary, patch.object(family, 'validate_standalone_pa_response_set', return_value=self.responses()):
            directory, manifest = self.source(Path(temporary))
            self.assertEqual(family._source_plan(directory, manifest, committed_new_bytes=101, limits=self.limits()), 100)
            for broken in (dict(committed_new_bytes=100, limits=self.limits()),
                    dict(committed_new_bytes=True, limits=self.limits()),
                    dict(committed_new_bytes=101, limits=dict(self.limits(), transient_run_directory_bytes=100)),
                    dict(committed_new_bytes=101, limits=dict(self.limits(), automatic_retry_count=1))):
                with self.subTest(broken=broken), self.assertRaises(ValueError):
                    family._source_plan(directory, manifest, **broken)
            with self.assertRaisesRegex(ValueError, 'current Store'):
                family._source_plan(directory, dict(manifest, schema_version=2), committed_new_bytes=101, limits=self.limits())

    def test_producer_holds_exact_source_and_uses_retaining_stage(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            directory, manifest = self.source(root)
            store = object()
            context = SimpleNamespace(workspace=root, python_executable=Path(__import__('sys').executable),
                powershell_executable=root/'pwsh', host_state_path=root/'host', policy_path=root/'policy',
                execution_root=root/'execution', tools={'simion': root/'simion'})
            held = []
            @contextmanager
            def source(*args, **kwargs):
                held.append(True)
                try:
                    yield 'source-asset', directory, manifest
                finally:
                    held.pop()
            def run(context, **kwargs):
                self.assertEqual(held, [True])
                self.assertEqual(kwargs['retention']['class'], 'solver_review')
                self.assertEqual(kwargs['committed_new_bytes'], 101)
                self.assertEqual(kwargs['descriptor']['mode'], 'native_runtime_family')
                self.assertEqual(kwargs['expected_operation_ids'], ['native_family_build'])
                self.assertIs(kwargs['artifact_store'], store)
                if os.name == 'nt':
                    with self.assertRaises(OSError):
                        (directory/'cache_manifest.json').write_text('must not change')
                return {'status': 'success', 'manifest': {'path': 'actual Store manifest'}}
            before = {p: p.read_bytes() for p in directory.iterdir()}
            with patch.object(family, 'current_managed_native_store', return_value={'store': store, 'retain_source_assets': False}), \
                    patch.object(family, 'hold_store_pa_family_generation', side_effect=source), \
                    patch.object(family, 'validate_standalone_pa_response_set', return_value=self.responses()), \
                    patch.object(family, 'run_managed_stage', side_effect=run):
                result = family.produce_native_family(context, artifact_store=store, run_id='inert',
                    bank_generation_directory=directory, cache_key='a'*64, generation_sha256='b'*64,
                    committed_new_bytes=101, limits=self.limits(), policy={})
                self.assertEqual(result['status'], 'success')
                with self.assertRaisesRegex(ValueError, 'differs from its Store owner'):
                    family.produce_native_family(context, artifact_store=store, run_id='inert',
                        bank_generation_directory=root, cache_key='a'*64, generation_sha256='b'*64,
                        committed_new_bytes=101, limits=self.limits(), policy={})
            self.assertEqual(before, {p: p.read_bytes() for p in before})
            self.assertEqual(held, [])

    def test_foreign_store_refused_before_source_or_dispatch(self):
        with patch.object(family, 'current_managed_native_store', return_value={'store': object()}), \
                patch.object(family, 'hold_store_pa_family_generation') as source, \
                patch.object(family, 'run_managed_stage') as run:
            with self.assertRaisesRegex(ValueError, 'active parent Store'):
                family.produce_native_family(None, artifact_store=object(), run_id='unused',
                    bank_generation_directory='unused', cache_key='a'*64, generation_sha256='b'*64,
                    committed_new_bytes=101, limits=self.limits(), policy={})
            source.assert_not_called()
            run.assert_not_called()

    def test_actual_ready_store_claim_and_write_protection(self):
        import shutil
        from dataclasses import replace
        from msplatform.compute.api import calculate
        from msplatform.execution.context import ExecutionContext
        from msplatform.execution.owner import standalone_native_store, run_managed_stage
        from msplatform.execution.resources import resource_path
        from msplatform.execution.completion import no_particle_batch_completion_api
        from msplatform.inputs.mr_operations import MrNativeFamilyRequest
        from msplatform.io.manifest_records import file_record
        from msplatform.storage import ArtifactStore
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            context = ExecutionContext(workspace=root/'workspace', python_executable=Path(sys.executable),
                powershell_executable=Path(shutil.which('pwsh')), tools={}, host_state_path=root/'host.sqlite3',
                policy_path=resource_path('host_resource_policy.json'), execution_root=root/'aliases')
            store = ArtifactStore(root/'store', safety_bytes=0, high_water_bytes=100000000, low_water_bytes=80000000)
            budget = 8*1024**2
            retention = dict(policy_version=1, **{'class': 'solver_review'}, reason='inert family custody test')
            policy = root/'budget.json'
            policy.write_text(json.dumps(dict(schema_version=1, role='execution_stage_policy', stages={
                'prepare_mr_native_family': dict(limits=dict(self.limits(), transient_run_directory_bytes=budget),
                                                artifact_retention=retention)})), encoding='utf-8')
            context = replace(context, stage_policy_path=policy)
            def action(session):
                session.run_process('inert_observation', executable=Path(sys.executable), arguments=['-c', 'print("inert")'],
                    role='GATE', stage='prepare', limits=None)
                directory = session.artifact_run_dir/'runtime/native_corridor_family'
                directory.mkdir(parents=True)
                paths = []
                for name in family._NAMES:
                    path = session.declare_file(directory/name, 'solver_native_binary')
                    path.write_bytes(b'INERT_NOT_PA'); path.chmod(stat.S_IREAD); paths.append(path)
                receipt = dict(schema_version=1, role='mrtof_native_runtime_family', status='prepared', run_id=session.run_id,
                    runtime_receipt=dict(schema_version=1, role='mrtof_private_native_corridor_family', status='prepared',
                        cache_key='a'*64, generation_sha256='b'*64, controller_refine='solutions={0}',
                        response_refine_performed=False, published_native_members_opened=False,
                        controller_path=str(paths[0])), members=[dict(name=p.name, bytes=p.stat().st_size) for p in paths])
                target = session.declare_file(session.result_dir/'native_family.json', 'required_evidence')
                target.write_text(json.dumps(receipt)); paths.append(target)
                return dict(status='success', summary={'inert': True}, output_paths=paths, required_output_paths=paths,
                    retention_preserve_paths=[], manifest_extra_fields={})
            env = dict(MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN='', MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID='',
                MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE='')
            def managed_stage(context, *, run_id, mode, action, records):
                return run_managed_stage(context, artifact_store=store,
                    descriptor=dict(project='multi_reflection_tof', mode=mode, software=[]),
                    run_id=run_id, payload={}, committed_new_bytes=budget, commitment_inputs=records,
                    retention=retention, expected_operation_ids=['inert_observation'], operation_dependencies={},
                    action=action, action_record=file_record(Path(__file__), 'required_evidence'),
                    completion_api=no_particle_batch_completion_api)

            def publish_bank(session):
                session.run_process('inert_observation', executable=Path(sys.executable), arguments=['-c', 'print("inert")'],
                                    role='GATE', stage='prepare', limits=None)
                publication = session.declare_file(session.result_dir/'pa_family_cache_publication.json', 'required_evidence')
                publication.write_text(json.dumps(dict(cache_key='a'*64, generation_sha256='b'*64,
                                                        generation_directory=str(root/'claimed-generation'))))
                return dict(status='success', summary={'inert_bank': True}, output_paths=[publication],
                            required_output_paths=[publication], retention_preserve_paths=[], manifest_extra_fields={})

            def build(context, **request):
                self.assertEqual(request['bank_records'][0], bank['manifest'])
                self.assertEqual(request['cache_key'], 'a'*64)
                return managed_stage(context, run_id=request['run_id'], mode='native_runtime_family', action=action,
                                     records=[request['policy'], *request['bank_records']])

            with patch.dict(os.environ, env):
                with standalone_native_store(store, task_key='inert-bank', budget=budget):
                    bank = managed_stage(context, run_id='20261203_120000__test__python__inert-bank',
                        mode='native_corridor_detached_response_bank', action=publish_bank, records=[file_record(policy)])
                request = MrNativeFamilyRequest(bank['manifest'])
                with patch.object(family, 'produce_native_family', side_effect=build):
                    result = calculate(request, context=context, artifact_store=store,
                        run_id='20261203_120000__test__python__inert-family', committed_new_bytes=budget)
            self.assertEqual(store.inspect_run(result['store_run_id']), Path(result['store_run_path']))
            with standalone_native_store(store, task_key='inert-failed-consumer', budget=1024**2) as failed:
                with family.hold_native_family(store, result['manifest'], cache_key='a'*64, generation_sha256='b'*64):
                    failed['reported_status'] = 'failed'
            with store._db() as db:
                asset = db.execute('SELECT asset_id FROM native_run_ids WHERE run_id=?',
                                   ('20261203_120000__test__python__inert-family',)).fetchone()[0]
                self.assertEqual(db.execute('SELECT 1 FROM refs WHERE run_id=? AND asset_id=?',
                                           (result['store_run_id'], asset)).fetchone(), (1,))
            with standalone_native_store(store, task_key='inert-family-consumer', budget=1024**2) as scope:
                with family.hold_native_family(store, result['manifest'], cache_key='a'*64, generation_sha256='b'*64) as handoff:
                    self.assertEqual(len(handoff['members']), 9)
                    before = {Path(r['path']): Path(r['path']).read_bytes() for r in handoff['members']}
                    with store._db() as db:
                        self.assertGreater(db.execute('SELECT COUNT(*) FROM claims').fetchone()[0], 0)
                    self.assertTrue(scope['required_source_assets'])
                    work = store.root/store.run_status(scope['parent_run_id'])['work_path']
                    (work/'binding.json').write_text(json.dumps(handoff))
                    if os.name == 'nt':
                        with self.assertRaises(OSError): Path(handoff['controller_path']).write_bytes(b'changed')
                    self.assertEqual(before, {path: path.read_bytes() for path in before})
                with self.assertRaises(ValueError):
                    with family.hold_native_family(store, result['manifest'], cache_key='c'*64, generation_sha256='b'*64): pass
                with self.assertRaises(ValueError):
                    with family.hold_native_family(store, dict(result['manifest'], sha256='0'*64), cache_key='a'*64, generation_sha256='b'*64): pass
                controller = Path(handoff['controller_path'])
                original = controller.read_bytes()
                try:
                    controller.chmod(stat.S_IREAD | stat.S_IWRITE); controller.write_bytes(b'TAMPERED_PA')
                    controller.chmod(stat.S_IREAD)
                    with self.assertRaisesRegex(ValueError, 'modified'):
                        with family.hold_native_family(store, result['manifest'], cache_key='a'*64, generation_sha256='b'*64): pass
                finally:
                    controller.chmod(stat.S_IREAD | stat.S_IWRITE); controller.write_bytes(original); controller.chmod(stat.S_IREAD)
            with store._db() as db:
                retained = {row[0] for row in db.execute('SELECT asset_id FROM refs WHERE run_id=?', (scope['parent_run_id'],))}
            self.assertEqual(retained, scope['required_source_assets'])
            foreign = ArtifactStore(root/'foreign', safety_bytes=0, high_water_bytes=100000000, low_water_bytes=80000000)
            with self.assertRaisesRegex(ValueError, 'selected Store'):
                with family.hold_native_family(foreign, result['manifest'], cache_key='a'*64, generation_sha256='b'*64): pass

    def test_powershell_current_stage_wiring_with_inert_arrays(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            run = root/'runs/inert'
            for name in ('inputs', 'results', 'logs'):
                (run/name).mkdir(parents=True, exist_ok=True)
            package = dict(artifact_run_dir=str(run), run_dir=str(run), result_dir=str(run/'results'),
                log_dir=str(run/'logs'), summary=str(run/'summary.json'), capacity_session=dict(artifact_root=str(root)))
            package_path = root/'package.json'
            package_path.write_text(json.dumps(package))
            action = Path(family.__file__).parents[1]/'adapters/simion/resources/build_mr_native_family.ps1'
            text = action.read_text(encoding='utf-8')
            # Execute the actual action body with only native/environment leaves
            # replaced. No commercial process or resource ledger is opened.
            body = text[text.index('Set-StrictMode'):]
            body = '\n'.join(line for line in body.splitlines() if not line.startswith('. ('))
            prelude = r"""
param($PackagePath,$PythonExe,$HostContextJson,$BankGenerationDirectory,$CacheKey,$GenerationSha256)
function Write-RunJson { param($Path,$Depth,$Value) $Value|ConvertTo-Json -Depth $Depth|Set-Content -LiteralPath $Path -Encoding utf8 }
function Enter-HostExecutionLease { param($Role,$Stage,$RunId) return @{token='inert';inherited=$false} }
function Exit-HostResourceStage { param($Lease,[switch]$PassThru) return @{status='released';token=$Lease.token} }
function Protect-ManagedNativeFamily { param($Session,[switch]$FreshGeneration) foreach($p in Get-ChildItem -LiteralPath $Session.directory){$p.IsReadOnly=$true} }
function Suspend-NativeCorridorRuntimeSession { param($Session) }
function Invoke-SimionStage { param($Stage,$Arguments,$ResourceLease) throw 'No native dispatch allowed in inert fixture' }
function New-NativeCorridorRuntimeFamily {
 param($BankGenerationDirectory,$StoreRoot,$CacheKey,$GenerationSha256,$DestinationDirectory,$Python,$RepoRoot,$SimionExe,$ResourceLease,$RunId,$InvokeNativeOperation)
 foreach($i in 0..8){[IO.File]::WriteAllText((Join-Path $DestinationDirectory ('mrtof_analyzer_corridor.pa'+$i)),'inert')}
 return @{resource_lease=$ResourceLease;receipt=@{schema_version=1;role='mrtof_private_native_corridor_family';status='prepared';cache_key=$CacheKey;generation_sha256=$GenerationSha256;controller_path='replaced';controller_refine='solutions={0}';response_refine_performed=$false;published_native_members_opened=$false}}
}
"""
            fixture = root/'fixture.ps1'
            fixture.write_text(prelude+body, encoding='utf-8')
            try:
                result = subprocess.run(['pwsh', '-NoProfile', '-File', str(fixture), str(package_path),
                    sys.executable, json.dumps(dict(tools=dict(simion='no-native'))), str(root), 'a'*64, 'b'*64],
                    cwd=root, capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
                receipt = json.loads((run/'results/native_family.json').read_text(encoding='utf-8-sig'))
                self.assertEqual(len(receipt['members']), 9)
                self.assertEqual(receipt['runtime_receipt']['controller_path'], str(run/'runtime/native_corridor_family'/family._NAMES[0]))
                self.assertEqual(json.loads((run/'summary.json').read_text(encoding='utf-8-sig'))['status'], 'success')
            finally:
                for path in (run/'runtime/native_corridor_family').glob('*'):
                    path.chmod(stat.S_IREAD | stat.S_IWRITE)

    def test_current_owned_arrays_publish_and_bad_identity_fails(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root/'results').mkdir()
            directory = root/'runtime/native_corridor_family'
            directory.mkdir(parents=True)
            members = []
            try:
                for name in family._NAMES:
                    path = directory/name
                    path.write_bytes(b'inert')
                    members.append(dict(name=name, bytes=path.stat().st_size))
                    path.chmod(stat.S_IREAD)
                receipt = dict(schema_version=1, role='mrtof_native_runtime_family', status='prepared', run_id='inert',
                    runtime_receipt=dict(schema_version=1, role='mrtof_private_native_corridor_family', status='prepared',
                        cache_key='a'*64, generation_sha256='b'*64, controller_refine='solutions={0}',
                        response_refine_performed=False, published_native_members_opened=False,
                        controller_path=str(directory/family._NAMES[0])), members=members)
                target = root/'results/native_family.json'
                target.write_text(json.dumps(receipt))
                session = SimpleNamespace(result_dir=root/'results', artifact_run_dir=root, run_id='inert')
                args = dict(script=root/'unused', arguments={}, limits={}, records=[], cache_key='a'*64, generation_sha256='b'*64)
                with patch.object(family.powershell_action, 'action', return_value={'status': 'success'}):
                    self.assertEqual(family._action(session, **args)['status'], 'success')
                    for change in (dict(status='checkpoint'), dict(run_id='other'),
                            dict(members=members[:-1]), dict(members=[dict(members[0], bytes=9), *members[1:]]),
                            dict(runtime_receipt=dict(receipt['runtime_receipt'], controller_path=str(root/'outside.pa0')))):
                        target.write_text(json.dumps(dict(receipt, **change)))
                        with self.subTest(change=change), self.assertRaises(ValueError):
                            family._action(session, **args)
                    target.write_text(json.dumps(receipt))
                    first = directory/family._NAMES[0]
                    first.chmod(stat.S_IREAD | stat.S_IWRITE)
                    with self.assertRaisesRegex(ValueError, 'read-only seal'):
                        family._action(session, **args)
                    first.chmod(stat.S_IREAD)
                    with patch.object(Path, 'is_symlink', return_value=True):
                        with self.assertRaisesRegex(ValueError, 'ownership'):
                            family._action(session, **args)
                    # A failed native action is preserved, never promoted by receipt presence.
                    with patch.object(family.powershell_action, 'action', return_value={'status': 'failed', 'reason': 'native'}):
                        self.assertEqual(family._action(session, **args), {'status': 'failed', 'reason': 'native'})
            finally:
                for path in directory.iterdir():
                    path.chmod(stat.S_IREAD | stat.S_IWRITE)


if __name__ == '__main__':
    unittest.main()
