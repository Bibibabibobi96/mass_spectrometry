"""Rebind authenticated current OA native fields and inspect their private runtime."""
from __future__ import annotations

from msplatform.adapters.simion.resources import native_resource_path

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


def runtime_resources():
    return {name: native_resource_path(name) for name in RESOURCE_NAMES}


def rebind_runtime_arguments(runtime, local, iob, frozen_text):
    return ['--nogui', 'lua', str(local['build_oatof_iob.lua']), str(runtime/'oatof_resolved.lua'),
            str(iob), str(iob), str(frozen_text['oatof_ideal_grounded.lua']),
            str(frozen_text['oatof_ideal_grounded.fly2']), str(runtime/'reflectron.pa0'), str(runtime/'accelerator.pa0')]


def verify_runtime_arguments(runtime, executable, resources, report):
    return ['-NoProfile', '-File', str(resources['verify_oa_diagnostic_runtime.ps1']),
            '-PreparedRuntime', str(runtime), '-SimionExe', str(executable), '-RuntimeReportPath', str(report)]
