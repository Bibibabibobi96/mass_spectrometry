"""Rebind authenticated current OA native fields and inspect their private runtime."""
from __future__ import annotations

from pathlib import Path

from msplatform.adapters.simion.resources import native_resource_path
from msplatform.io.manifest_records import freeze_file
from msplatform.execution.payload_inputs import materialize_payloads
from msplatform.io.manifest_records import file_record, verify_record

RESOURCE_NAMES = ('build_oatof_iob.lua', 'verify_oa_diagnostic_runtime.ps1',
                  'verify_iob_runtime_contract.ps1', 'verify_iob_runtime_contract.lua', 'verify_oatof_runtime.lua')


def matrix_flight_arguments(*, flags, particle_count, particle_table, iob, trajectory_quality):
    """Project the original three whole-region controls, distinct from Ez selectors."""
    if len(flags) != 3 or any(type(value) is not int or value not in (0, 1) for value in flags):
        raise ValueError('matrix requires the original three binary field controls')
    return ['--default-num-particles', str(particle_count), '--nogui', 'fly',
        '--trajectory-quality', str(trajectory_quality), '--retain-trajectories', '0',
        '--particles', str(particle_table), '--adjustable', f'trajectory_quality={trajectory_quality}',
        '--adjustable', f'ideal_accel_enable={flags[0]}',
        '--adjustable', f'ideal_refl_stage1_enable={flags[1]}',
        '--adjustable', f'ideal_refl_stage2_enable={flags[2]}',
        '--adjustable', 'trajectory_log_enable=1', str(iob)]


def prepare_runtime(session, *, source, executable, resources, limits):
    """Copy the complete real PA family, then rewrite only this run's owned IOB."""
    runtime = session.run_dir / 'simion_runtime'
    runtime.mkdir(parents=True)
    copies = [dict(source_record=record, destination=runtime/relative)
              for relative, record in source.runtime_files.items()]
    materialize_payloads(copies, session=session, operation_id='materialize_runtime', limits=limits)
    frozen_text = {}
    for name, record in source.text_files.items():
        target = session.declare_file(session.input_dir/'runtime_source'/name, 'required_evidence')
        target.parent.mkdir(parents=True, exist_ok=True)
        freeze_file(Path(record['path']), target, retention_role='required_evidence')
        session.add_input('source_'+name, file_record(target, 'required_evidence'))
        frozen_text[name] = target
    # The source IOB's absolute parent bindings are never executed. The actual
    # verified GUI seed is opened against our already-copied physical PA files.
    iob = session.declare_file(runtime/'oatof_ideal_grounded.iob', 'solver_native_binary')
    freeze_file(Path(source.template_files['oa_layout.iob']['path']), iob, retention_role='required_evidence')
    for name in ('oatof_resolved.lua', 'oatof_ideal_grounded.con'):
        target = session.declare_file(runtime/name, 'required_evidence')
        freeze_file(frozen_text[name], target, retention_role='required_evidence')
    local = {}
    for name, record in resources.items():
        target = session.declare_file(session.input_dir/'native_code'/name, 'required_evidence')
        target.parent.mkdir(parents=True, exist_ok=True)
        freeze_file(Path(record['path']), target, retention_role='required_evidence')
        session.add_input('native_'+name, file_record(target, 'required_evidence'))
        local[name] = target
    for name in ('oatof_ideal_grounded.lua', 'oatof_ideal_grounded.fly2'):
        session.declare_file(runtime/name, 'required_evidence')
    immutable = [file_record(path, 'required_evidence') for path in frozen_text.values()]
    immutable += [dict(record, path=str(runtime/relative)) for relative, record in source.runtime_files.items()]
    immutable += [file_record(local['build_oatof_iob.lua'], 'required_evidence')]
    session.run_process('rebind_runtime', executable=executable,
        arguments=['--nogui', 'lua', str(local['build_oatof_iob.lua']), str(runtime/'oatof_resolved.lua'),
            str(iob), str(iob), str(frozen_text['oatof_ideal_grounded.lua']),
            str(frozen_text['oatof_ideal_grounded.fly2']), str(runtime/'reflectron.pa0'), str(runtime/'accelerator.pa0')],
        role='SIMION', stage='prepare', limits=limits, immutable_input_records=immutable)
    for name in ('oatof_ideal_grounded.lua', 'oatof_ideal_grounded.fly2'):
        verify_record('rebound current runtime '+name, dict(source.text_files[name], path=str(runtime/name)))
    if not iob.is_file() or iob.stat().st_size == 0:
        raise ValueError('rebound current runtime IOB is missing or empty')
    return runtime, local


def verify_runtime(session, *, runtime, executable, resources, limits):
    """The former PreparedRuntime branch, with no Formal/CAD/source selector."""
    report = session.declare_file(session.log_dir/'actual_runtime_geometry.txt', 'required_evidence')
    session.run_process('geometry_validation', executable=session.context.powershell_executable,
        arguments=['-NoProfile', '-File', str(resources['verify_oa_diagnostic_runtime.ps1']),
            '-PreparedRuntime', str(runtime), '-SimionExe', str(executable), '-RuntimeReportPath', str(report)],
        role='SIMION', stage='prepare', limits=limits,
        immutable_input_records=[file_record(path, 'required_evidence') for path in resources.values()]
            + [file_record(runtime/'oatof_ideal_grounded.iob', 'solver_native_binary'),
               file_record(runtime/'oatof_resolved.lua', 'required_evidence')])
    if 'STATUS=PASS' not in report.read_text(encoding='utf-8-sig'):
        raise ValueError('actual ideal-field runtime geometry validation did not pass')


def resource_records():
    return {name:file_record(native_resource_path(name), 'required_evidence') for name in RESOURCE_NAMES}
