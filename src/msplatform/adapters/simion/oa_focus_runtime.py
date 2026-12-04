"""Privately copy an explicitly claimed native family; no Store or physical selection."""
from __future__ import annotations

from contextlib import contextmanager,ExitStack
from msplatform.io.manifest_records import freeze_file
from msplatform.io.file_identity import guarded_file_identity


@contextmanager
def copy_focus_runtime(session, *, source_directory,electrode_count,after_copy):
    names=[f'orthogonal_accelerator_focus.pa{index}' for index in range(electrode_count+1)]
    target=session.input_dir/'focus_runtime';target.mkdir(parents=True,exist_ok=False)
    records=[]
    with ExitStack() as stack:
        for name in names:
            source=source_directory/name
            stack.enter_context(guarded_file_identity(source))
            destination=session.declare_file(target/name,'solver_native_binary')
            record=freeze_file(source,destination,retention_role='solver_native_binary')
            record.pop('source_path',None);records.append(record)
            session.add_input('focus_runtime_pa'+str(len(records)-1),record)
            after_copy()
        yield dict(controller=records[0],members=records)
