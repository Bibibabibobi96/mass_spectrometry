"""One actual Store/process-owner private PA publication; all payloads are inert."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from functools import partial
from pathlib import Path

from msplatform.applications import oa_two_zone_simion as application
from msplatform.applications.pa_family_store import hold_private_pa_builders, publish_private_pa_builders
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.native_artifact_controls import protect_native_controls
from msplatform.execution.owner import current_managed_native_store, run_managed_stage
from msplatform.execution.resources import resource_path
from msplatform.io.manifest_records import file_record
from tests.contracts import test_execution_runtime as owner_fixture
from tests.simion.test_pa_family_cache import identity as fixture_identity


@contextmanager
def _fixture_directory():
    retained = os.environ.get('MS_PA_PRIVATE_TEST_EVIDENCE_ROOT')
    if retained:
        yield tempfile.mkdtemp(prefix='pa-private-inert-', dir=retained)
    else:
        with tempfile.TemporaryDirectory() as directory:
            yield directory


def _action(session, *, fail=False, handoff=None):
    identity = fixture_identity()
    identity['geometry']['role'] = 'accelerator'
    identity['basis_namespace'] = {'electrode_ids': [1]}
    from msplatform.adapters.simion.pa_identity import canonical_pa_family_cache_key
    key = canonical_pa_family_cache_key(identity)
    names = ['a.pa#', 'b.pa0', 'c.pa1']
    plan = {'components': [{'cacheable': True, 'role': 'accelerator', 'identity': identity,
                            'cache_key': key, 'expected_files': names}]}
    owner = current_managed_native_store()
    store = owner['store']
    frozen = ()
    if handoff:
        from msplatform.execution.pa_producer_handoffs import freeze_pa_producer_handoffs
        from msplatform.applications.pa_family_store import select_store_pa_producer_transaction
        bound = freeze_pa_producer_handoffs(session.artifact_run_dir, handoff, expected_cache_keys={key},
            store_capacity=session.capacity_session, select_transaction=partial(select_store_pa_producer_transaction,store))
        frozen = bound['frozen_input_records']
        for index, record in enumerate(frozen):
            session.add_input('inert_handoff_' + str(index), record)
    scope, builders, descriptor = hold_private_pa_builders(session, store, plan,
        handoff=handoff, frozen_records=frozen)
    item = builders[0]
    original_bytes = {str(path.relative_to(item['directory'])): path.stat().st_size
                      for path in item['directory'].rglob('*') if path.is_file()}
    child = session.input_dir/'inert_pa_worker.py'
    child.write_text('''from msplatform.execution.host_resource_python import await_managed_process_start
await_managed_process_start()
import json,sys
from pathlib import Path
from msplatform.applications.pa_family_store import advance_private_pa_family, resolve_private_pa_builder
from msplatform.io.file_identity import file_sha256
identity=json.loads(Path(sys.argv[1]).read_text()); directory=Path(sys.argv[2]); asset=sys.argv[3]
logs=Path(sys.argv[4]); names=['a.pa#','b.pa0','c.pa1']
assert resolve_private_pa_builder(Path(sys.argv[7]),Path(sys.argv[8]),identity,tuple(names))==(asset,directory)
state=advance_private_pa_family(directory,asset,identity,names)
for name in names:(state.build_directory/name).write_bytes(('INERT '+name).encode())
if sys.argv[9]=='fail':raise SystemExit(7)
state=advance_private_pa_family(directory,asset,identity,names)
verifier=logs/'inert.lua'; verifier.write_text('-- INERT')
log=logs/'inert_verification.log'; log.write_text('INERT')
evidence={'schema_version':1,'role':'simion_pa_family_verification','status':'pass',
 'cache_key':state.cache_key,'inventory_sha256':state.inventory_sha256,'solver_release':'SIMION 2020',
 'verifier_path':str(verifier),'verifier_sha256':file_sha256(verifier),
 'verification_output_path':str(log),'verification_output_sha256':file_sha256(log)}
state=advance_private_pa_family(directory,asset,identity,names,verification_evidence=evidence)
manifest=json.loads((state.generation_directory/'cache_manifest.json').read_text())
pending={'role':'oatof_simion_private_runtime','run_id':sys.argv[5],'status':'verified','context_sha256':'a'*64,
 'components':[{'role':'accelerator','source':'private_pending_standalone_responses',
  'asset':{'cache_key':state.cache_key,'generation_sha256':state.generation_sha256,
   'generation_directory':None,'source_transaction':{'owner':asset},
   'source_raw':manifest['files'][0],'source_responses':manifest['files'][1:]}}]}
Path(sys.argv[6]).write_text(json.dumps(pending))
''', encoding='utf-8')
    identity_path = session.input_dir/'inert_identity.json'
    identity_path.write_text(json.dumps(identity), encoding='utf-8')
    pending = session.result_dir/'inert_pending.json'
    completion = session.log_dir/'simion_build_completion.json'
    for path in (child, identity_path, pending, completion, session.log_dir/'child.stdout',
                 session.log_dir/'child.stderr', session.log_dir/'child_completion.json',
                 session.log_dir/'inert.lua', session.log_dir/'inert_verification.log'):
        session.declare_file(path, 'required_evidence')
    script = session.input_dir/'inert_owner.ps1'
    script.write_text(r'''
param($Support,$Python,$Child,$Identity,$Directory,$Asset,$Logs,$RunId,$Pending,$Completion,$Key,$Descriptor,$StoreRoot,$Mode)
. (Join-Path (Split-Path $Support -Parent) 'host_execution_lease.ps1') -HostContext ($env:MASS_SPECTROMETRY_HOST_CONTEXT_JSON|ConvertFrom-Json -AsHashtable)
. $Support
$childReceipt=Invoke-RepositoryManagedPythonProcess -Python $Python -ArgumentList @('-B',$Child,$Identity,$Directory,$Asset,$Logs,$RunId,$Pending,$Descriptor,$StoreRoot,$Mode) -WorkingDirectory $Logs -StandardOutputPath (Join-Path $Logs 'child.stdout') -StandardErrorPath (Join-Path $Logs 'child.stderr')
[IO.File]::WriteAllText((Join-Path $Logs 'child_completion.json'),($childReceipt|ConvertTo-Json -Depth 20),[Text.UTF8Encoding]::new($false))
if($childReceipt.exit_code-ne0){throw 'INERT worker failed'}
$payload=@{schema_version=1;role='oatof_component_build_completion';run_id=$RunId;context_sha256=('a'*64);
 operations=@(@{operation_id='inert_response';observation=@{exit_confirmed=$true;returncode=$childReceipt.exit_code};managed_process_completion=$childReceipt});
 components=@(@{role='accelerator';cache_key=$Key;response_ids=@(1);response_build_operation_ids=@('inert_response')});
 host_release=@{inherited=$true;token=$env:MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN;result=$null;error=$null}}
[IO.File]::WriteAllText($Completion,($payload|ConvertTo-Json -Depth 40),[Text.UTF8Encoding]::new($false))
''', encoding='utf-8')
    session.declare_file(script, 'required_evidence')
    with protect_native_controls(store, run_id=scope['run_id'],
            claim_ids=(*scope['claim_ids'], item['claim_id']), reservation_ids=scope['reservation_ids'],
            work_directory=scope['work_directory']):
        try:
            session.run_process('simion_build', executable=session.context.powershell_executable,
                arguments=['-NoProfile','-File',str(script),str(resource_path('resource_process_support.ps1')),
                    sys.executable,str(child),str(identity_path),str(item['directory']),item['asset_id'],
                    str(session.log_dir),session.run_id,str(pending),str(completion),key,str(descriptor),str(store.root),
                    'fail' if fail else 'success'],
                role='GATE',stage='software_tests',limits=None,
                immutable_input_records=[file_record(path,'required_evidence') for path in (descriptor,script,child,identity_path)])
        except BaseException as failure:
            for name in ('operation_0001.stderr.log','child.stderr','operation_0001.stdout.log','child.stdout'):
                path = session.log_dir / name
                if path.is_file():
                    failure.add_note(name + ': ' + path.read_text(encoding='utf-8', errors='replace'))
            from msplatform.applications.pa_family_store import snapshot_stopped_pa_builder
            try:
                snapshot = snapshot_stopped_pa_builder(store, asset_id=item['asset_id'], claim_id=item['claim_id'],
                    directory=item['directory'], identity=identity, filenames=names, session=session,
                    operation_id='simion_build')
                failure.failure_output_paths = [str(snapshot)]
            except BaseException as secondary:
                failure.add_note('INERT stopped snapshot was not captured: ' + str(secondary))
            raise
    with store._db() as db:
        before_reservation = db.execute('SELECT remaining FROM reservations WHERE id=?',
                                        (scope['reservation_ids'][0],)).fetchone()[0]
    owner['account'](item['directory'])
    with store._db() as db:
        after_reservation = db.execute('SELECT remaining FROM reservations WHERE id=?',
                                       (scope['reservation_ids'][0],)).fetchone()[0]
    budget = session.log_dir/'inert_budget_observation.json'
    session.declare_file(budget, 'required_evidence')
    budget.write_text(json.dumps({'preexisting_file_sizes': original_bytes,
        'remaining_before_pa_account': before_reservation, 'remaining_after_pa_account': after_reservation,
        'post_worker_file_sizes': {str(path.relative_to(item['directory'])): path.stat().st_size
                                   for path in item['directory'].rglob('*') if path.is_file()}}), encoding='utf8')
    published=publish_private_pa_builders(session,store,builders,pending,context_sha256='a'*64)
    return dict(status='success',summary={'fixture':'INERT_ONLY'},output_paths=[str(pending),str(published)],
        required_output_paths=[str(pending),str(published)],retention_preserve_paths=[],manifest_extra_fields={})


@unittest.skipUnless(os.name == 'nt' and os.environ.get('MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH'),
                     'shared Windows host ledger required')
class PrivatePaOwnerTests(unittest.TestCase):
    def test_real_worker_stops_before_parent_publishes_private_generation(self):
        with _fixture_directory() as directory:
            root=Path(directory); helper=owner_fixture.NormalOwnerTests(); policy=root/'capacity.json'
            policy.write_text(json.dumps(helper._policy()),encoding='utf8')
            context=replace(helper._context(root),capacity_policy_path=policy,
                host_state_path=Path(os.environ['MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH']))
            context.workspace.mkdir(parents=True)
            args=helper._arguments(root,_action)
            args.update(run_id='20261127_150004__test__python__private-pa',expected_operation_ids=('simion_build',),
                operation_dependencies={},action_record=file_record(Path(__file__),'required_evidence'),
                completion_api=no_particle_batch_completion_api)
            result=run_managed_stage(context,**args)
            self.assertEqual(result['status'],'success')
            stage=Path(result['run_directory']); original=json.loads((stage/'results/inert_pending.json').read_text())
            publication=json.loads((stage/'results/simion_runtime_published_receipt.json').read_text())
            self.assertEqual(original['components'][0]['source'],'private_pending_standalone_responses')
            self.assertEqual(publication['components'][0]['source'],'published_standalone_responses')
            self.assertEqual(publication['source_build_receipt']['sha256'],file_record(stage/'results/inert_pending.json')['sha256'])

    def test_failed_real_worker_snapshots_literal_builder_for_stopped_guard(self):
        from msplatform.execution.pa_producer_handoffs import guard_pa_stopped_source, plan_stopped_pa_producer_handoffs
        from msplatform.applications.pa_family_store import select_store_pa_producer_transaction
        with _fixture_directory() as directory:
            root=Path(directory); helper=owner_fixture.NormalOwnerTests(); policy=root/'capacity.json'
            policy.write_text(json.dumps(helper._policy()),encoding='utf8')
            context=replace(helper._context(root),capacity_policy_path=policy,
                host_state_path=Path(os.environ['MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH']))
            context.workspace.mkdir(parents=True)
            args=helper._arguments(root,partial(_action, fail=True))
            args.update(run_id='20261127_150005__test__python__failed-pa',expected_operation_ids=('simion_build',),
                operation_dependencies={},action_record=file_record(Path(__file__),'required_evidence'),
                completion_api=no_particle_batch_completion_api)
            store=args['artifact_store']
            with self.assertRaises(Exception):
                run_managed_stage(context,**args)
            manifest_path=next(store.root.glob('assets/native_stage/*/*/runs/*/run_manifest.json'))
            manifest=json.loads(manifest_path.read_text(encoding='utf8'))
            self.assertEqual(manifest['status'],'failed')
            child=json.loads((manifest_path.parent/'logs/child_completion.json').read_text(encoding='utf8'))
            self.assertEqual(child['exit_code'],7)
            self.assertTrue(child['worker_exit_confirmed'])
            snapshot=next(row for row in manifest['outputs'] if Path(row['path']).name.startswith('pa_transaction_'))
            transaction=next(store.root.glob('assets/simion_pa_family/*/*/transaction.json'))
            key=json.loads(transaction.read_text())['cache_key']
            with guard_pa_stopped_source(store,file_record(manifest_path),snapshot,transaction_path=transaction,
                    expected_cache_key=key,select_transaction=partial(select_store_pa_producer_transaction,store)) as (source, document):
                self.assertEqual(source['status'],'failed')
                self.assertEqual(document['status'],'building')
                self.assertEqual(Path(snapshot['path']).read_bytes(),transaction.read_bytes())
            owner_result=next(store.root.glob('work/*/native-result-*.json'))
            plan=plan_stopped_pa_producer_handoffs(store,[(transaction,owner_result)],expected_cache_keys={key},
                select_transaction=partial(select_store_pa_producer_transaction,store))
            self.assertEqual(plan['sources'][0]['previous']['snapshot'],snapshot)
            original_manifest=manifest_path.read_bytes(); original_snapshot=Path(snapshot['path']).read_bytes()
            from msplatform.execution.native_source_guard import guard_stopped_store_evidence
            with guard_stopped_store_evidence(store,file_record(manifest_path)) as (_,hold):
                hold([snapshot])
                successor=dict(args,action=partial(_action,handoff=plan),
                    run_id='20261127_150006__test__python__resumed-pa')
                result=run_managed_stage(context,**successor)
            self.assertEqual(result['status'],'success')
            self.assertEqual(manifest_path.read_bytes(),original_manifest)
            self.assertEqual(Path(snapshot['path']).read_bytes(),original_snapshot)
            asset_id = store.asset_id_at_path(transaction.parent.relative_to(store.root))
            self.assertIsNotNone(asset_id)
            self.assertEqual(store.asset_status(asset_id)['state'],'ready')
            prior=transaction.parent/'prior-unsealed'/manifest['run_id']/'payload'
            for name in ('a.pa#','b.pa0','c.pa1'):
                self.assertEqual((prior/name).read_bytes(),('INERT '+name).encode())
            observation=json.loads((Path(result['run_directory'])/'logs/inert_budget_observation.json').read_text())
            self.assertLess(observation['remaining_after_pa_account'],observation['remaining_before_pa_account'])


@unittest.skipUnless(os.name == 'nt' and shutil.which('pwsh'), 'PowerShell 7 required')
class PendingPaFlightTests(unittest.TestCase):
    def test_actual_flight_entry_rejects_pending_before_host_admission(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            request = root/'request.json'; runtime = root/'runtime.json'
            request.write_text(json.dumps({'schema_version':2,'role':'oatof_managed_flight_request',
                'run_id':'fixture','context_sha256':'a'*64}), encoding='utf8')
            runtime.write_text(json.dumps({'schema_version':1,'role':'oatof_simion_private_runtime',
                'status':'verified','run_id':'fixture','context_sha256':'a'*64,
                'canonical_iob_verified':True,'execution_alias_removed':True,'published_native_members_opened':False,
                'components':[{'source':'private_pending_standalone_responses'}]}), encoding='utf8')
            context = {'workspace':str(root), 'python_executable':sys.executable,
                'host_state_path':str(root/'unused.sqlite'), 'policy_path':str(resource_path('host_resource_policy.json'))}
            environment = dict(os.environ, MASS_SPECTROMETRY_HOST_CONTEXT_JSON=json.dumps(context))
            script = Path(application.__file__).resolve().parents[1]/'applications/resources/run_oa_flight.ps1'
            result = subprocess.run([shutil.which('pwsh'),'-NoProfile','-File',str(script),
                '-ExecutionRequestPath',str(request),'-RuntimeReceiptPath',str(runtime),
                '-StoreCapacitySessionPath',str(root/'unused.json'),'-PythonExe',sys.executable,
                '-RepositoryRoot',str(Path(application.__file__).resolve().parents[3])],
                cwd=root, timeout=30, env=environment,capture_output=True,text=True,encoding='utf8',errors='replace',check=False)
            self.assertNotEqual(result.returncode,0)
            self.assertIn('Pending private PA generation must be published before flight',result.stderr)
            self.assertFalse((root/'unused.sqlite').exists())
