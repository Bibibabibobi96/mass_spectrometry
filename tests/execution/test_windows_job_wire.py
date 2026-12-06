"""Inert integration of the public Job broker, real Store and Host scheduler."""
from __future__ import annotations
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from msplatform.execution.context import ExecutionContext
from msplatform.execution.resources import resource_path
from msplatform.storage.native_control_evidence import reconcile_native_receipt
from msplatform.execution.native_artifact_controls import protect_native_controls
from msplatform.execution.processes import run_job_bound_worker
from msplatform.storage import ArtifactStore
from msplatform.io.manifest_records import file_record


class FrozenJobEntryPointTests(unittest.TestCase):
    def test_isolated_broker_opens_one_canonical_frozen_file(self):
        from importlib.util import find_spec
        from msplatform.applications.rf_transport import _NATIVE_WORKERS
        script = resource_path("windows_job_support.ps1")
        self.assertIn("@('-I','-B',(Join-Path $PSScriptRoot '../windows_job.py'),$request)",
                      script.read_text(encoding="utf-8"))
        self.assertIsNone(find_spec("msplatform.execution.windows_job_worker"))
        self.assertTrue((script.parent.parent / 'windows_job.py').is_file())
        dependencies = _NATIVE_WORKERS["mass-filter-comsol"]["dependencies"]
        self.assertEqual([path for path in dependencies if path.startswith("execution/windows_job")],
                         ["execution/windows_job.py"])


@unittest.skipUnless(os.name == 'nt' and shutil.which('pwsh'), 'Windows PowerShell required')
class WindowsJobWireTests(unittest.TestCase):
    def run_broker_case(self, mode):
        with tempfile.TemporaryDirectory(prefix='winjob-wire-') as name:
            root=Path(name); (root/'logs').mkdir(); store=ArtifactStore(root/'store')
            work=store.new_work(); (work/'field').write_bytes(b'inert')
            asset=store.put_asset('field','inert-job-wire',work)
            context=ExecutionContext(workspace=root,python_executable=Path(sys.executable),
                powershell_executable=Path(shutil.which('pwsh')),tools={},host_state_path=root/'host.sqlite',
                policy_path=resource_path('host_resource_policy.json'))
            worker=root/'worker.py'
            worker.write_text("import pathlib,subprocess,sys\np=pathlib.Path(sys.argv[1]);(p/'worker-started').write_text('started')\n"
                "if sys.argv[2]=='success': subprocess.Popen([sys.executable,'-I','-c',\"import pathlib,sys,time;p=pathlib.Path(sys.argv[1]);(p/'grand-ready').write_text('ready');\\nwhile not (p/'allow-grand').exists():time.sleep(.01)\\n(p/'grand-wrote').write_text('late')\",str(p)],close_fds=True)\n"
                "if sys.argv[2]=='no_completion': __import__('time').sleep(30)\n"
                "print('INERT_JOB_WORKER')\n",encoding='utf8')
            driver=root/'driver.ps1'
            driver.write_text(r'''
param($HostSupport,$JobSupport,$Python,$Root,$HostState,$Policy,$Mode)
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
. $HostSupport -HostContext @{workspace=$Root;python_executable=$Python;host_state_path=$HostState;policy_path=$Policy}
. $JobSupport
$lease=Enter-HostExecutionLease -Role GATE -Stage prepare -RunId 'inert-job-wire'
$failure=$null
try {
 $exe=if($Mode-eq'not_created'){Join-Path $Root 'missing-executable.exe'}else{$Python}
 $process=Start-RepositoryJobProcess -FilePath $exe -Arguments @('-I','-B',(Join-Path $Root 'worker.py'),$Root,$Mode) -WorkingDirectory $Root -Lease $lease -RunDirectory $Root
 if($Mode-eq'no_completion'){
  $deadline=[DateTime]::UtcNow.AddSeconds(15)
  while(-not(Test-Path (Join-Path $Root 'worker-started'))){if([DateTime]::UtcNow-gt$deadline){throw 'worker start timeout'};Start-Sleep -Milliseconds 20}
  $process.Helper.Kill();$process.Helper.WaitForExit();Start-Sleep -Milliseconds 200
  $null=Exit-HostResourceStage -Lease $lease -PassThru
  exit 12 # deliberately omit Write-RepositoryJobCompletion
 }
 $out=$process.StandardOutput.ReadToEndAsync();$err=$process.StandardError.ReadToEndAsync()
 $process.WaitForExit();$stdout=$out.GetAwaiter().GetResult();$stderr=$err.GetAwaiter().GetResult()
 if($stderr){throw $stderr};if($stdout-notmatch'INERT_JOB_WORKER'){throw 'missing inert worker output'}
}catch{$failure=$_}
$release=Exit-HostResourceStage -Lease $lease -PassThru
if($Mode-eq'stopped_no_receipt'){exit 13}
Write-RepositoryJobCompletion -HostRelease @{inherited=$false;token=$lease.token;result=$release;error=$null}
if($failure){throw $failure}
''',encoding='utf8')
            run,run_work=store.begin_run()
            observer_errors=[]
            def release_late_writer():
                try:
                    deadline=time.monotonic()+30
                    while not (root/'grand-ready').exists():
                        if time.monotonic()>=deadline: raise TimeoutError('grandchild not ready')
                        time.sleep(.02)
                    from msplatform.execution import windows_job
                    started=next((root/'logs').glob('job-*/started.json'))
                    identity=json.loads(started.read_text(encoding='utf8'))
                    handle=windows_job.OpenProcess(0x00100000|0x1000,False,identity['process_id'])
                    if not handle: raise OSError('cannot open root process identity')
                    try:
                        if windows_job.Wait(handle,10000)!=0: raise AssertionError('root has not exited')
                    finally: windows_job.Close(handle)
                    if list((root/'logs').glob('job-*/stopped.json')): raise AssertionError('premature Job stop proof')
                    with store._db() as db:
                        if db.execute('SELECT state FROM native_bindings').fetchone()!=('active',): raise AssertionError('binding not active')
                        if not db.execute('SELECT id FROM claims WHERE id=?',(claim,)).fetchone(): raise AssertionError('claim absent')
                        if not db.execute('SELECT id FROM reservations WHERE id=?',(reservation,)).fetchone(): raise AssertionError('reservation absent')
                except BaseException as error:
                    observer_errors.append(error)
                finally:
                    (root/'allow-grand').touch()
            with store.run_writer(run):
                store.mark_running(run)
                with store.claim_token(asset) as (claim,_),store.reserve(1024*1024) as reservation:
                    observer=threading.Thread(target=release_late_writer) if mode=='success' else None
                    if observer: observer.start()
                    with protect_native_controls(store,run_id=run,claim_ids=(claim,),reservation_ids=(reservation,),work_directory=run_work):
                        from contextlib import nullcontext
                        from msplatform.execution.processes import ProcessExecutionError
                        expectation = self.assertRaises(ProcessExecutionError) if mode=='not_created' else self.assertRaisesRegex(ValueError,'inert ACK refusal') if mode=='ack_refused' else self.assertRaises(FileNotFoundError) if mode in ('no_completion','stopped_no_receipt') else nullcontext()
                        injection = mock.patch.object(store,'record_native_worker',side_effect=ValueError('inert ACK refusal')) if mode=='ack_refused' else nullcontext()
                        # This fixture owns a private scheduler, not the enclosing GATE lease.
                        private_host = dict(MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN="",
                            MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID="",
                            MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE="")
                        with expectation, injection, mock.patch.dict(os.environ, private_host):
                            result=run_job_bound_worker(context,executable=context.powershell_executable,
                            arguments=['-NoProfile','-File',str(driver),str(resource_path('host_execution_lease.ps1')),
                                str(resource_path('windows_job_support.ps1')),sys.executable,str(root),str(context.host_state_path),str(context.policy_path),mode],
                            working_directory=root,run_directory=root,stdout_path=root/'logs/stdout.log',
                            stderr_path=root/'logs/stderr.log',environment={},run_id='inert-job-wire',immutable_input_records=[] if mode=='no_completion' else [file_record(driver)])
                    if observer:
                        observer.join(timeout=35)
                        self.assertFalse(observer.is_alive())
                        self.assertEqual(observer_errors,[])
                        self.assertTrue((root/'grand-wrote').is_file())
                    if mode=='success':
                        self.assertEqual(result['observation']['job']['state'],'resumed_drained')
                        self.assertEqual(result['observation']['job']['active_processes'],0)
                    receipts=list(run_work.glob('native-control-*.receipt.json'))
                    if mode in ('no_completion','stopped_no_receipt'):
                        self.assertTrue((root/'worker-started').exists())
                        if mode=='stopped_no_receipt':
                            proof=json.loads(next((root/'logs').glob('job-*/stopped.json')).read_text())['job']
                            self.assertEqual(proof['state'],'resumed_drained')
                            self.assertEqual(proof['active_processes'],0)
                            with driver.open('r+b'):
                                pass  # The genuine kernel-empty proof released the input guard.

                        self.assertEqual(receipts,[])
                        with self.assertRaises(FileNotFoundError):
                            reconcile_native_receipt(store,run_work/'native-control-missing.receipt.json')
                        with store._db() as db:
                            self.assertEqual(db.execute('SELECT state FROM native_bindings').fetchone()[0],'active')
                        return
                    receipt=next(iter(receipts))
                    durable=json.loads(receipt.read_text(encoding='utf8'))
                    if mode=='not_created':
                        proof=durable['receipt']['error']['data']['job']
                        self.assertEqual(proof['state'],'not_created')
                        self.assertEqual(proof['active_processes'],0)
                        self.assertIsNone(proof['process_id'])
                        self.assertFalse((root/'worker-started').exists())
                    if mode=='ack_refused':
                        self.assertEqual(durable['receipt']['observation']['job']['state'],'created_suspended_drained')
                        self.assertFalse((root/'worker-started').exists())
                        with self.assertRaises(ValueError):
                            reconcile_native_receipt(store,receipt)
                        expected_state='active'
                    else:
                        self.assertFalse(reconcile_native_receipt(store,receipt))
                        expected_state='complete'
                    with store._db() as db:
                        self.assertEqual(db.execute('SELECT state FROM native_bindings').fetchone()[0],expected_state)

    def test_real_broker_store_host_and_durable_replay(self):
        self.run_broker_case('success')

    def test_os_start_failure_proves_not_created(self):
        self.run_broker_case('not_created')

    def test_denied_store_worker_ack_keeps_binding_active(self):
        self.run_broker_case('ack_refused')

    def test_killed_helper_without_completion_keeps_binding_active(self):
        self.run_broker_case('no_completion')

    def test_stop_proof_contract_rejects_mismatches(self):
        import subprocess
        with tempfile.TemporaryDirectory(prefix='winjob-proof-') as name:
            root=Path(name); worker=root/'worker.json'; script=root/'proof.ps1'
            script.write_text(r'''
param($Support,$Worker)
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
. $Support
$native=@{nonce=('a'*32);worker=$Worker};$binding=@{nonce=('a'*32);binding_id='binding'}
$job=@{schema_version=1;kind='windows_job_v1';nonce=('a'*32);binding_id='binding';state='resumed_drained';active_processes=0;process_id=12;started_at_utc_ticks=[long]1234;root_exit_code=0}
@{nonce=('a'*32);binding_id='binding';registration='registered';process_id=12;job_started_at_utc_ticks=[long]1234}|ConvertTo-Json|Set-Content $Worker
if(-not(Test-RepositoryJobStopProof $job $native $binding)){throw 'valid proof rejected'}
$changes=@(@('schema_version',2),@('kind','wrong'),@('active_processes',1),@('active_processes',$false),@('state','unknown'),@('process_id',13),@('started_at_utc_ticks',[long]1235),@('nonce',('b'*32)),@('binding_id','wrong'))
foreach($pair in $changes){$bad=$job.Clone();$bad[$pair[0]]=$pair[1];if(Test-RepositoryJobStopProof $bad $native $binding){throw ('accepted '+$pair[0])}}
$none=$job.Clone();$none.state='not_created';$none.process_id=$null;$none.started_at_utc_ticks=$null;$none.root_exit_code=$null
if(Test-RepositoryJobStopProof $none $native $binding){throw 'not_created accepted registered worker'}
Remove-Item -LiteralPath $Worker
if(-not(Test-RepositoryJobStopProof $none $native $binding)){throw 'valid not_created rejected'}
''',encoding='utf8')
            process=subprocess.run([shutil.which('pwsh'),'-NoProfile','-File',str(script),
                str(resource_path('windows_job_support.ps1')),str(worker)],cwd=root,
                capture_output=True,text=True,encoding='utf8',timeout=30,check=False)
            self.assertEqual(process.returncode,0,process.stdout+process.stderr)

    def test_stopped_job_without_formal_receipt_keeps_binding_active(self):
        self.run_broker_case('stopped_no_receipt')
