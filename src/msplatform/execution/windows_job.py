"""Windows creation-time Job ownership for managed processes.

Uses creation-time JOB_LIST; deliberately never calls AssignProcessToJobObject.
Only ordinary CreateProcess descendants are covered, not external services/WMI.
"""
import ctypes as C
from ctypes import wintypes as W
import json
import os
from pathlib import Path
import shutil
import msvcrt
import subprocess
import sys
import time

if os.name != 'nt':
    raise RuntimeError('Windows-only pilot')
k = C.WinDLL('kernel32', use_last_error=True)
H = W.HANDLE
S = C.c_size_t

class STARTUPINFO(C.Structure):
    _fields_ = [('cb', W.DWORD), ('lpReserved', W.LPWSTR), ('lpDesktop', W.LPWSTR),
        ('lpTitle', W.LPWSTR), ('dwX', W.DWORD), ('dwY', W.DWORD),
        ('dwXSize', W.DWORD), ('dwYSize', W.DWORD), ('dwXCountChars', W.DWORD),
        ('dwYCountChars', W.DWORD), ('dwFillAttribute', W.DWORD),
        ('dwFlags', W.DWORD), ('wShowWindow', W.WORD), ('cbReserved2', W.WORD),
        ('lpReserved2', C.POINTER(W.BYTE)), ('hStdInput', H), ('hStdOutput', H), ('hStdError', H)]

class STARTUPINFOEX(C.Structure):
    _fields_ = [('StartupInfo', STARTUPINFO), ('lpAttributeList', C.c_void_p)]

class PROCESS_INFORMATION(C.Structure):
    _fields_ = [('hProcess', H), ('hThread', H), ('dwProcessId', W.DWORD), ('dwThreadId', W.DWORD)]

class BASIC_LIMIT(C.Structure):
    _fields_ = [('PerProcessUserTimeLimit', C.c_longlong), ('PerJobUserTimeLimit', C.c_longlong),
        ('LimitFlags', W.DWORD), ('MinimumWorkingSetSize', S), ('MaximumWorkingSetSize', S),
        ('ActiveProcessLimit', W.DWORD), ('Affinity', S), ('PriorityClass', W.DWORD),
        ('SchedulingClass', W.DWORD)]

class IO_COUNTERS(C.Structure):
    _fields_ = [(name, C.c_ulonglong) for name in ('ReadOperationCount','WriteOperationCount',
        'OtherOperationCount','ReadTransferCount','WriteTransferCount','OtherTransferCount')]

class EXTENDED_LIMIT(C.Structure):
    _fields_ = [('BasicLimitInformation', BASIC_LIMIT), ('IoInfo', IO_COUNTERS),
        ('ProcessMemoryLimit', S), ('JobMemoryLimit', S), ('PeakProcessMemoryUsed', S), ('PeakJobMemoryUsed', S)]

class ACCOUNTING(C.Structure):
    _fields_ = [(name, C.c_longlong) for name in ('TotalUserTime','TotalKernelTime',
        'ThisPeriodTotalUserTime','ThisPeriodTotalKernelTime')] + [(name,W.DWORD) for name in
        ('TotalPageFaultCount','TotalProcesses','ActiveProcesses','TotalTerminatedProcesses')]

def signature(name, restype, *args):
    fn = getattr(k, name); fn.restype = restype; fn.argtypes = args
    return fn

CreateJob = signature('CreateJobObjectW', H, C.c_void_p, W.LPCWSTR)
SetJob = signature('SetInformationJobObject', W.BOOL, H, C.c_int, C.c_void_p, W.DWORD)
QueryJob = signature('QueryInformationJobObject', W.BOOL, H, C.c_int, C.c_void_p, W.DWORD, C.c_void_p)
InitAttrs = signature('InitializeProcThreadAttributeList', W.BOOL, C.c_void_p, W.DWORD, W.DWORD, C.POINTER(S))
UpdateAttrs = signature('UpdateProcThreadAttribute', W.BOOL, C.c_void_p, W.DWORD, S, C.c_void_p, S, C.c_void_p, C.c_void_p)
DeleteAttrs = signature('DeleteProcThreadAttributeList', None, C.c_void_p)
CreateProcess = signature('CreateProcessW', W.BOOL, W.LPCWSTR, W.LPWSTR, C.c_void_p,
    C.c_void_p, W.BOOL, W.DWORD, C.c_void_p, W.LPCWSTR, C.POINTER(STARTUPINFOEX), C.POINTER(PROCESS_INFORMATION))
GetTimes = signature('GetProcessTimes', W.BOOL, H, C.POINTER(W.FILETIME), C.POINTER(W.FILETIME), C.POINTER(W.FILETIME), C.POINTER(W.FILETIME))
InJob = signature('IsProcessInJob', W.BOOL, H, H, C.POINTER(W.BOOL))
Resume = signature('ResumeThread', W.DWORD, H)
Wait = signature('WaitForSingleObject', W.DWORD, H, W.DWORD)
TerminateJob = signature('TerminateJobObject', W.BOOL, H, W.UINT)
Close = signature('CloseHandle', W.BOOL, H)
GetHandleInfo = signature('GetHandleInformation', W.BOOL, H, C.POINTER(W.DWORD))
GetExit = signature('GetExitCodeProcess', W.BOOL, H, C.POINTER(W.DWORD))
OpenProcess = signature('OpenProcess', H, W.DWORD, W.BOOL, W.DWORD)
CurrentProcess = signature('GetCurrentProcess', H)
Duplicate = signature('DuplicateHandle', W.BOOL, H, H, H, C.POINTER(H), W.DWORD, W.BOOL, W.DWORD)
# Microsoft: UpdateProcThreadAttribute JOB_LIST and HANDLE_LIST; Job Objects.
# https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-updateprocthreadattribute
# https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects


def check(ok):
    if not ok: raise C.WinError(C.get_last_error())

def birth_ticks(handle):
    values = [W.FILETIME() for _ in range(4)]
    check(GetTimes(handle, *(C.byref(v) for v in values)))
    return ((values[0].dwHighDateTime << 32) | values[0].dwLowDateTime) + 504911232000000000

class Job:
    def __init__(self):
        self.creation_attempted = False
        self.process_created = False
        self.created_pid = None
        self.created_process_handle = None
        self.created_thread_handle = None
        self.handle = CreateJob(None, None)
        check(self.handle)
        try:
            limits = EXTENDED_LIMIT()
            limits.BasicLimitInformation.LimitFlags = 0x2000 # KILL_ON_JOB_CLOSE, no breakaway bits.
            check(SetJob(self.handle, 9, C.byref(limits), C.sizeof(limits)))
            flags = W.DWORD()
            check(GetHandleInfo(self.handle, C.byref(flags)))
            if flags.value & 1: raise RuntimeError('Job handle must not be inherited')
        except BaseException:
            self.close(); raise

    def create_suspended(self, argv, cwd, *, stdin=None, stdout=None, stderr=None):
        streams = (stdin, stdout, stderr)
        if any(x is not None for x in streams) and any(x is None for x in streams):
            raise ValueError("stdin, stdout and stderr must be supplied together")
        duplicates = []
        size = S()
        count = 2 if stdin is not None else 1
        InitAttrs(None, count, 0, C.byref(size))
        if not size.value: raise C.WinError(C.get_last_error())
        buf = C.create_string_buffer(size.value)
        check(InitAttrs(buf, count, 0, C.byref(size)))
        try:
            jobs = (H * 1)(self.handle)
            check(UpdateAttrs(buf, 0, 0x0002000D, C.cast(jobs, C.c_void_p), C.sizeof(jobs), None, None))
            si = STARTUPINFOEX(); si.StartupInfo.cb = C.sizeof(si)
            if stdin is not None:
                for stream in streams:
                    source = msvcrt.get_osfhandle(stream.fileno())
                    duplicate = H()
                    check(Duplicate(CurrentProcess(), H(source), CurrentProcess(), C.byref(duplicate), 0, True, 2))
                    duplicates.append(duplicate)
                handles = (H * len(duplicates))(*duplicates)
                check(UpdateAttrs(buf, 0, 0x00020002, C.cast(handles, C.c_void_p), C.sizeof(handles), None, None))
                si.StartupInfo.dwFlags |= 0x100
                si.StartupInfo.hStdInput, si.StartupInfo.hStdOutput, si.StartupInfo.hStdError = duplicates
            si.lpAttributeList = C.cast(buf, C.c_void_p)
            pi = PROCESS_INFORMATION()
            command = C.create_unicode_buffer(subprocess.list2cmdline([str(x) for x in argv]))
            if self.creation_attempted:
                raise RuntimeError('Job accepts only one process creation attempt')
            self.creation_attempted = True
            check(CreateProcess(str(argv[0]), command, None, None, stdin is not None,
                0x00080000 | 0x00000004 | 0x08000000, None, str(cwd), C.byref(si), C.byref(pi)))
            self.process_created = True
            self.created_pid = int(pi.dwProcessId)
            self.created_process_handle = pi.hProcess
            self.created_thread_handle = pi.hThread
            child = None
            try:
                child = Suspended(self, pi)
                child.verify()
            except BaseException as failure:
                # CreateProcess already succeeded: every later error owns a live
                # suspended process, even if construction/creation-time read fails.
                failure.job_process_created = True
                failure.job_cleanup_confirmed = False
                failure.process_id = self.created_pid
                failure.started_at_utc_ticks = getattr(child, 'birth', None)
                try:
                    self.terminate(); self.drain()
                    result=Wait(pi.hProcess,15000)
                    if result != 0: raise RuntimeError(f'failed creation cleanup wait: {result}')
                    failure.job_cleanup_confirmed = True
                except BaseException as cleanup:
                    failure.add_note('Creation cleanup unconfirmed: '+repr(cleanup))
                finally:
                    for field in ('hThread','hProcess'):
                        handle=getattr(pi,field)
                        if handle:
                            if not Close(handle):failure.add_note('CloseHandle failed: '+str(C.get_last_error()))
                            setattr(pi,field,None)
                raise
            return child
        finally:
            DeleteAttrs(buf)
            primary = sys.exception()
            close_errors = []
            for handle in duplicates:
                if not Close(handle):
                    close_errors.append(C.WinError(C.get_last_error()))
            if close_errors:
                failure = primary or close_errors[0]
                failure.job_process_created = self.process_created
                failure.process_id = self.created_pid
                if primary is None:
                    failure.job_cleanup_confirmed = False
                    if self.process_created:
                        try:
                            self.terminate(); self.drain()
                            if Wait(pi.hProcess, 15000) != 0:
                                raise RuntimeError('duplicate-close failure root wait unconfirmed')
                            failure.job_cleanup_confirmed = True
                        except BaseException as cleanup:
                            failure.add_note('Creation cleanup unconfirmed: ' + repr(cleanup))
                        finally:
                            for field in ('hThread', 'hProcess'):
                                handle = getattr(pi, field)
                                if handle:
                                    if not Close(handle):
                                        failure.add_note('Process handle close failed: ' + str(C.get_last_error()))
                                    setattr(pi, field, None)
                for error in close_errors:
                    failure.add_note('Duplicate handle close failed: ' + repr(error))
                if primary is None:
                    raise failure

    def accounting(self):
        info = ACCOUNTING()
        check(QueryJob(self.handle, 1, C.byref(info), C.sizeof(info), None))
        return {name: getattr(info,name) for name in ('TotalProcesses','ActiveProcesses','TotalTerminatedProcesses')}

    def active(self): return self.accounting()['ActiveProcesses']

    def drain(self, seconds=15):
        end = time.monotonic() + seconds
        while self.active():
            if time.monotonic() >= end: raise TimeoutError('Job not confirmed empty; no terminal proof')
            time.sleep(.01)
        return self.accounting()

    def terminate(self): check(TerminateJob(self.handle, 123))

    def close(self):
        if self.handle:
            check(Close(self.handle)); self.handle = None

class Suspended:
    def __init__(self, job, pi):
        self.job,self.pi,self.pid = job,pi,int(pi.dwProcessId)
        self.birth = birth_ticks(pi.hProcess)
        self.resumed = False
        self.registered = None
        self.outcome = "created_suspended"

    def verify(self):
        member = W.BOOL()
        check(InJob(self.pi.hProcess, self.job.handle, C.byref(member)))
        if not member.value or birth_ticks(self.pi.hProcess) != self.birth:
            raise RuntimeError('Job membership or creation identity differs')
        if self.job.active() < 1:raise RuntimeError('created process absent from Job')

    def _abort(self, failure):
        try:
            self.terminate_and_drain()
        except BaseException as cleanup:
            self.outcome = "unknown"
            failure.add_note("Job cleanup unconfirmed: " + repr(cleanup))

    def register(self, callback):
        try:
            self.verify()
            self.registered = callback(self.pid, self.birth)
            expected = {'pid':self.pid, 'started':self.birth, 'registered':True}
            if self.registered != expected:
                raise ValueError('Store/Host registration ACK mismatch')
            return self.registered
        except BaseException as failure:
            self._abort(failure)
            raise

    def resume(self):
        try:
            if self.registered != {'pid':self.pid,'started':self.birth,'registered':True}:
                raise RuntimeError('Resume denied without exact Store/Host ACK')
            self.verify()
            previous = Resume(self.pi.hThread)
            if previous == 0xffffffff:
                raise C.WinError(C.get_last_error())
            self.resumed = previous > 0
            if previous != 1:
                raise RuntimeError('unexpected primary thread suspend count')
            self.outcome = "resumed"
        except BaseException as failure:
            self._abort(failure)
            raise

    def wait_root(self, seconds=15):
        result = Wait(self.pi.hProcess, int(seconds*1000))
        if result == 0xffffffff:raise C.WinError(C.get_last_error())
        if result != 0: raise TimeoutError(f'root wait not confirmed: {result}')
        code = W.DWORD(); check(GetExit(self.pi.hProcess,C.byref(code)))
        return code.value

    def drain(self, seconds=15):
        """Prove root exit and Job empty; never infer empty from root alone."""
        code = self.wait_root(seconds)
        accounting = self.job.drain(seconds)
        self.outcome = "resumed_drained" if self.resumed else "created_suspended_drained"
        return {"outcome": self.outcome, "exit_code": code, "job": accounting}

    def terminate_and_drain(self, seconds=15):
        try:
            self.job.terminate()
            return self.drain(seconds)
        except BaseException:
            self.outcome = "unknown"
            raise

    def close(self):
        for field in ('hThread','hProcess'):
            handle = getattr(self.pi,field)
            if handle: check(Close(handle)); setattr(self.pi,field,None)


def _write_worker_receipt(path: Path, document: dict) -> None:
    temporary = path.with_suffix(path.suffix + '.tmp')
    with temporary.open('w', encoding='utf-8', newline='\n') as stream:
        json.dump(document, stream, allow_nan=False)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def _run_frozen_worker(request: dict) -> int:
    root = Path(request['directory']).resolve(strict=True)
    parent = OpenProcess(0x00100000 | 0x1000, False, request['parent_pid'])
    if not parent:
        raise OSError('Job owner parent handle unavailable')
    job = None
    child = None
    failure = None
    proof = dict(schema_version=1, kind='windows_job_v1', nonce=request['nonce'],
        binding_id=request['binding_id'], state='unknown', active_processes=None,
        process_id=None, started_at_utc_ticks=None, root_exit_code=None)
    try:
        if birth_ticks(parent) != request['parent_started_at_utc_ticks']:
            raise ValueError('Job owner parent creation identity differs')
        job = Job()
        with open(os.devnull, 'rb') as stdin, (root/'stdout.log').open('wb') as stdout, (root/'stderr.log').open('wb') as stderr:
            try:
                child = job.create_suspended(request['argv'], request['cwd'],
                    stdin=stdin, stdout=stdout, stderr=stderr)
                proof.update(process_id=child.pid, started_at_utc_ticks=child.birth)
                _write_worker_receipt(root/'started.json', dict(nonce=request['nonce'], binding_id=request['binding_id'],
                    process_id=child.pid, started_at_utc_ticks=child.birth))
                def acknowledge(pid, started):
                    while not (root/'ack.json').exists():
                        if Wait(parent, 0) != 258:
                            raise RuntimeError('Job owner exited before worker ACK')
                        time.sleep(.02)
                    ack = json.loads((root/'ack.json').read_text(encoding='utf-8'))
                    expected = dict(nonce=request['nonce'], binding_id=request['binding_id'],
                                    process_id=pid, started_at_utc_ticks=started)
                    if ack != expected:
                        raise ValueError('Job worker Store/Host ACK differs')
                    return dict(pid=pid, started=started, registered=True)
                child.register(acknowledge)
                child.resume()
                while job.active():
                    if Wait(parent, 0) != 258:
                        raise RuntimeError('Job owner exited during execution')
                    time.sleep(.02)
                proof.update(state='resumed_drained', active_processes=0,
                             root_exit_code=child.wait_root())
            except BaseException as error:
                failure = error
                if child is not None:
                    try:
                        child.terminate_and_drain()
                        proof.update(state=child.outcome, active_processes=0,
                                     root_exit_code=child.wait_root())
                    except BaseException as cleanup:
                        error.add_note('Job drain unconfirmed: '+repr(cleanup))
                elif not job.process_created:
                    proof.update(state='not_created', active_processes=0)
                # Created but unidentifiable is unknown even if cleanup stopped it.
        _write_worker_receipt(root/'stopped.json', dict(job=proof, error=None if failure is None else
            dict(type=type(failure).__name__, message=str(failure), notes=getattr(failure,'__notes__',[]))))
        for name, stream in [('stdout.log',sys.stdout.buffer), ('stderr.log',sys.stderr.buffer)]:
            with (root/name).open('rb') as source:
                shutil.copyfileobj(source,stream)
            stream.flush()
        return proof['root_exit_code'] if failure is None else 1
    finally:
        if child is not None:
            child.close()
        if job is not None:
            job.close()
        Close(parent)


def _main_frozen_worker() -> int:
    if len(sys.argv) != 2:
        raise ValueError('Job worker requires one frozen request')
    return _run_frozen_worker(json.loads(Path(sys.argv[1]).read_text(encoding='utf-8-sig')))


if __name__ == '__main__':
    raise SystemExit(_main_frozen_worker())
