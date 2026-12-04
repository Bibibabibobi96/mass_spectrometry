"""Private transport for the public Windows Job owner; no solver imports.

The calling PowerShell owner holds the actual Host grant. Its Store controller
ACKs that same PID and creation identity before this worker resumes the thread.
Only kernel Job accounting, never an ancestry sample, proves this group empty.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys
import time


def write(path: Path, document: dict) -> None:
    temporary = path.with_suffix(path.suffix + '.tmp')
    with temporary.open('w', encoding='utf-8', newline='\n') as stream:
        json.dump(document, stream, allow_nan=False)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def run(request: dict) -> int:
    if __package__:
        from msplatform.execution.windows_job import Job, OpenProcess, Close, Wait, birth_ticks
    else:
        # Exact sibling supports the frozen private file transport without sys.path search.
        import importlib.util
        spec = importlib.util.spec_from_file_location('managed_windows_job', Path(__file__).with_name('windows_job.py'))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        Job, OpenProcess, Close, Wait, birth_ticks = (getattr(module,name) for name in
            ('Job','OpenProcess','Close','Wait','birth_ticks'))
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
                write(root/'started.json', dict(nonce=request['nonce'], binding_id=request['binding_id'],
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
        write(root/'stopped.json', dict(job=proof, error=None if failure is None else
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


def main() -> int:
    if len(sys.argv) != 2:
        raise ValueError('Job worker requires one frozen request')
    return run(json.loads(Path(sys.argv[1]).read_text(encoding='utf-8-sig')))


if __name__ == '__main__':
    raise SystemExit(main())
