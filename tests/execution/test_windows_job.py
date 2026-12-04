"""Windows Job production contract, using only inert Python child writers."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock


@unittest.skipUnless(os.name == 'nt', 'Windows Job API required')
class WindowsJobTests(unittest.TestCase):
    def setUp(self):
        from msplatform.execution import windows_job
        self.job_module = windows_job
        self.temp = tempfile.TemporaryDirectory(prefix='winjob-contract-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def wait_file(self, name, timeout=15):
        path = self.root / name
        deadline = time.monotonic() + timeout
        while not path.exists():
            if time.monotonic() >= deadline:
                self.fail('missing child marker: ' + name)
            time.sleep(.01)
        return path

    @staticmethod
    def ack(pid, started):
        return dict(pid=pid, started=started, registered=True)

    def test_root_exit_does_not_hide_late_descendant_writer(self):
        code = "import pathlib,sys,time; p=pathlib.Path(sys.argv[1]); (p/'ready').write_text('1');\nwhile not (p/'go').exists(): time.sleep(.01)\n(p/'late').write_text('written')"
        parent = "import subprocess,sys;subprocess.Popen([sys.executable,'-I','-c',sys.argv[1],sys.argv[2]],close_fds=True)"
        job = self.job_module.Job(); child = None
        try:
            child = job.create_suspended([sys.executable, '-I', '-c', parent, code, str(self.root)], self.root)
            child.register(self.ack); child.resume()
            self.assertEqual(child.wait_root(), 0)
            self.wait_file('ready'); self.assertGreater(job.active(), 0)
            (self.root/'go').touch(); self.wait_file('late')
            self.assertEqual(job.drain()['ActiveProcesses'], 0)
        finally:
            if job.active(): job.terminate(); job.drain()
            if child: child.close()
            job.close()

    def test_breakaway_request_keeps_actual_writer_in_job(self):
        code = "import pathlib,sys,time,os;p=pathlib.Path(sys.argv[1]);(p/'ready').write_text(str(os.getpid()));\nwhile not (p/'go').exists():time.sleep(.01)"
        parent = "import subprocess,sys,pathlib,json;\ntry: subprocess.Popen([sys.executable,'-I','-c',sys.argv[1],sys.argv[2]],creationflags=0x01000000,close_fds=True)\nexcept OSError as e: (pathlib.Path(sys.argv[2])/'refused').write_text(json.dumps({'winerror':e.winerror}))"
        for executable in dict.fromkeys((sys.executable, sys._base_executable)):
            with self.subTest(executable=executable):
                for name in ('ready', 'go', 'refused'):
                    (self.root/name).unlink(missing_ok=True)
                job = self.job_module.Job(); child = None
                try:
                    child = job.create_suspended([executable, '-I', '-c', parent, code, str(self.root)], self.root)
                    child.register(self.ack); child.resume()
                    self.assertEqual(child.wait_root(), 0)
                    deadline = time.monotonic() + 15
                    while not (self.root/'ready').exists() and not (self.root/'refused').exists():
                        if time.monotonic() >= deadline: self.fail('missing breakaway outcome')
                        time.sleep(.01)
                    if (self.root/'refused').exists():
                        import json
                        self.assertEqual(json.loads((self.root/'refused').read_text())['winerror'], 5)
                        self.assertEqual(job.drain()['ActiveProcesses'], 0)
                        continue
                    pid = int((self.root/'ready').read_text())
                    handle = self.job_module.OpenProcess(0x1000, False, pid)
                    self.assertTrue(handle)
                    try:
                        member = self.job_module.W.BOOL()
                        self.job_module.check(self.job_module.InJob(handle, job.handle, self.job_module.C.byref(member)))
                        self.assertTrue(member.value, 'breakaway writer escaped the exact Job')
                    finally:
                        self.job_module.Close(handle)
                    self.assertGreater(job.active(), 0)
                    (self.root/'go').touch(); self.assertEqual(job.drain()['ActiveProcesses'], 0)
                finally:
                    if job.active(): job.terminate(); job.drain()
                    if child: child.close()
                    job.close()

    def test_wrong_ack_never_resumes_worker(self):
        marker = self.root/'started'; job = self.job_module.Job(); child = None
        try:
            code = "import pathlib,sys;pathlib.Path(sys.argv[1]).write_text('started')"
            child = job.create_suspended([sys.executable, '-I', '-c', code, str(marker)], self.root)
            with self.assertRaises(ValueError):
                child.register(lambda pid, started: dict(pid=pid+1, started=started, registered=True))
            with self.assertRaises(RuntimeError): child.resume()
            self.assertFalse(marker.exists())
            job.terminate(); job.drain(); self.assertFalse(marker.exists())
        finally:
            if job.active(): job.terminate(); job.drain()
            if child: child.close()
            job.close()

    def test_creation_identity_failure_kills_suspended_child(self):
        marker = self.root/'started'; job = self.job_module.Job()
        try:
            code = "import pathlib,sys;pathlib.Path(sys.argv[1]).write_text('started')"
            with mock.patch.object(self.job_module, 'birth_ticks', side_effect=ValueError('identity unavailable')):
                with self.assertRaisesRegex(ValueError, 'identity unavailable'):
                    job.create_suspended([sys.executable, '-I', '-c', code, str(marker)], self.root)
            self.assertEqual(job.active(), 0)
            self.assertFalse(marker.exists())
        finally:
            if job.active(): job.terminate(); job.drain()
            job.close()

    def test_controller_death_closes_job_and_stops_descendant(self):
        module_root = Path(self.job_module.__file__).resolve().parents[2]
        writer = "import pathlib,sys,time,os;p=pathlib.Path(sys.argv[1]);(p/'grand').write_text(str(os.getpid()));\nwhile not (p/'go').exists():time.sleep(.01)\n(p/'late').write_text('late')"
        parent = "import subprocess,sys;subprocess.Popen([sys.executable,'-I','-c',sys.argv[1],sys.argv[2]],close_fds=True)"
        controller = """import os,pathlib,sys,time
sys.path.insert(0,sys.argv[1])
from msplatform.execution.windows_job import Job
p=pathlib.Path(sys.argv[2]); job=Job()
child=job.create_suspended([sys.executable,'-I','-c',sys.argv[3],sys.argv[4],str(p)],p)
child.register(lambda pid,started:dict(pid=pid,started=started,registered=True));child.resume();child.wait_root()
while not (p/'grand').exists():time.sleep(.01)
(p/'controller-ready').write_text('1')
while not (p/'crash').exists():time.sleep(.01)
os._exit(77)
"""
        process = subprocess.Popen([sys.executable, '-I', '-c', controller, str(module_root), str(self.root), parent, writer],
                                   cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        handle = None
        try:
            self.wait_file('controller-ready')
            pid = int((self.root/'grand').read_text())
            handle = self.job_module.OpenProcess(0x00100000 | 0x1000, False, pid)
            self.assertTrue(handle)
            (self.root/'crash').touch()
            self.assertEqual(process.wait(timeout=15), 77)
            self.assertEqual(self.job_module.Wait(handle, 10000), 0)
            (self.root/'go').touch()
            self.assertFalse((self.root/'late').exists())
        finally:
            if handle: self.job_module.Close(handle)
            if process.poll() is None: process.kill(); process.wait(timeout=15)
            process.communicate(timeout=15)

    def test_only_explicit_stdio_is_inherited(self):
        import ctypes
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.CreateEventW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_wchar_p]
        k.CreateEventW.restype = ctypes.c_void_p
        k.SetHandleInformation.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong]
        k.SetHandleInformation.restype = ctypes.c_int
        import uuid
        event_name = 'Local\\winjob-test-' + uuid.uuid4().hex
        event = k.CreateEventW(None, False, False, event_name)
        self.assertTrue(event); self.assertTrue(k.SetHandleInformation(event, 1, 1))
        job = self.job_module.Job(); child = None
        try:
            with (self.root/'in').open('w+b') as stdin, (self.root/'out').open('w+b') as stdout, (self.root/'err').open('w+b') as stderr:
                code = "import ctypes,sys;k=ctypes.WinDLL('kernelbase',use_last_error=True);k.OpenEventW.argtypes=[ctypes.c_ulong,ctypes.c_int,ctypes.c_wchar_p];k.OpenEventW.restype=ctypes.c_void_p;k.CompareObjectHandles.argtypes=[ctypes.c_void_p,ctypes.c_void_p];e=k.OpenEventW(0x100000,False,sys.argv[2]);assert e;print('same_object='+str(bool(k.CompareObjectHandles(int(sys.argv[1]),e))));print('ERR',file=sys.stderr)"
                child = job.create_suspended([sys.executable,'-I','-c',code,str(event),event_name], self.root,
                    stdin=stdin,stdout=stdout,stderr=stderr)
                child.register(self.ack);child.resume();self.assertEqual(child.wait_root(),0)
                self.assertEqual(job.drain()['ActiveProcesses'],0)
            self.assertIn('same_object=False',(self.root/'out').read_text())
            self.assertIn('ERR',(self.root/'err').read_text())
        finally:
            if job.active(): job.terminate();job.drain()
            if child: child.close()
            job.close();self.job_module.Close(event)

    def test_store_rejects_missing_or_mismatched_job_proof(self):
        import copy
        from msplatform.storage import ArtifactStore
        from tests.repository.test_native_artifact_controls import _host
        store = ArtifactStore(self.root/'store')
        work = store.new_work(); (work/'field').write_bytes(b'inert')
        asset = store.put_asset('field', 'job-fixture', work)
        host = self.root/'host.sqlite'; _host(host)
        run, _ = store.begin_run()
        with store.run_writer(run):
            store.mark_running(run)
            with store.claim_token(asset) as (claim, _), store.reserve(9) as reservation:
                requirement = dict(schema_version=1, kind='windows_job_v1', nonce='a'*32)
                binding = store.bind_native_controls(run, host_state_path=host, host_token='fixture-token',
                    host_owner={'pid':7,'started':'123'}, operation_id='fly', claim_ids=(claim,),
                    reservation_ids=(reservation,), job_requirement=requirement)
                _host(host, roots=[{'pid':12,'started':'1234'}])
                store.record_native_worker(binding, process_id=12, started_at_utc_ticks=1234)
                _host(host, present=False)
                proof = dict(schema_version=1,kind='windows_job_v1',nonce='a'*32,binding_id=binding,
                    state='resumed_drained',active_processes=0,process_id=12,started_at_utc_ticks=1234,root_exit_code=0)
                completion = {'writers_stopped':True,'operations':[{'operation_id':'fly','resource_release_id':'release',
                    'observation':{'exit_confirmed':True,'returncode':0,'process_id':12,
                                   'process_started_at_utc_ticks':1234,'job':proof}}],
                    'resource_releases':[{'release_id':'release','completion_receipt':{'host_release':{
                        'inherited':False,'token':'fixture-token','error':None,
                        'result':{'status':'released','token':'fixture-token'}}}}]}
                for field, value in (('nonce','b'*32),('binding_id','wrong'),('active_processes',1),
                                     ('process_id',13),('started_at_utc_ticks',1235),('root_exit_code',7),
                                     ('state','unknown')):
                    invalid = copy.deepcopy(completion);invalid['operations'][0]['observation']['job'][field]=value
                    with self.subTest(field=field), self.assertRaises(ValueError):
                        store.complete_native_controls(binding,completion=invalid)
                invalid=copy.deepcopy(completion);del invalid['operations'][0]['observation']['job']
                with self.assertRaises(ValueError):store.complete_native_controls(binding,completion=invalid)
                invalid=copy.deepcopy(completion);invalid['resource_releases']=[]
                with self.assertRaises(ValueError):store.complete_native_controls(binding,completion=invalid)
                with store._db() as db:
                    self.assertEqual(db.execute('SELECT state FROM native_bindings WHERE id=?',(binding,)).fetchone()[0],'active')
                self.assertTrue(store.complete_native_controls(binding,completion=completion))
