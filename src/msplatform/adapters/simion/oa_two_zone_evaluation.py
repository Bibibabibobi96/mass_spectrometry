"""Exact two-zone OA native build and protected N100/Q8 flight transport."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.execution.run_paths import project_native_run_path


@dataclass(frozen=True)
class TwoZoneNativeInputs:
    run_root: Path
    run_id: str
    context_sha256: str
    contract: Path
    baseline: Path
    text_directory: Path
    template_iob: Path
    source_ion: Path
    particle_seed: int
    component_plan: Path
    capacity_session: Path
    source_root: Path
    python_executable: Path
    simion_executable: Path
    producer_handoff: Path | None = None
    private_builder_descriptor: Path | None = None


def build_runtime(inputs: TwoZoneNativeInputs, run: Callable) -> Path:
    """Use the sole PA builder; source copy, cache/recovery and guards stay there."""
    root = inputs.run_root
    completion = root/'logs/simion_build_completion.json'
    arguments = [
        '-OutputDir', str(root/'simion'), '-ArtifactProjectRoot', str(root.parent.parent),
        '-RunId', inputs.run_id, '-ContractPath', str(inputs.contract),
        '-BaselinePath', str(inputs.baseline), '-GeneratedTextDir', str(inputs.text_directory),
        '-SimionExe', str(inputs.simion_executable), '-DeferRunFinalization',
        '-TemplateIob', str(inputs.template_iob), '-ParticleSeed', str(inputs.particle_seed),
        '-SourceIonPath', str(inputs.source_ion), '-StoreCapacitySessionPath', str(inputs.capacity_session),
        '-ComponentPlanPath', str(inputs.component_plan), '-CompletionPath', str(completion),
        '-ContextSha256', inputs.context_sha256, '-ParticleCount', '100',
    ]
    if inputs.producer_handoff is not None:
        arguments.extend(['-ProducerHandoffPath', str(inputs.producer_handoff)])
    if inputs.private_builder_descriptor is not None:
        arguments.extend(['-PrivateBuilderDescriptorPath', str(inputs.private_builder_descriptor)])
    run('simion_build', inputs.source_root/'src/msplatform/adapters/simion/resources/build_oatof_simion_runtime.ps1',
        arguments, completion, 'oatof_component_build_completion')
    return root/'simion/simion_runtime_receipt.json'


def fly_n100(inputs: TwoZoneNativeInputs, runtime_receipt: Path, run: Callable) -> Path:
    """Compile the original exact N100/Q8 argv and invoke its guarded adapter."""
    root = inputs.run_root
    iob = root/'simion/oatof_ideal_grounded.iob'
    ion = root/'simion/oatof_comsol_524amu_gaussian_N100.ion'
    logs = root/'logs'
    for path in (inputs.simion_executable, iob, ion, runtime_receipt):
        if not path.is_file():
            raise RuntimeError(f'Required SIMION transport input is missing: {path}')
    for path in (logs/'simion_n100.log', logs/'simion_n100.stderr.log',
                 logs/'simion_flight_completion.json', root/'results/simion_particles.csv',
                 root/'results/simion_transport_diagnostics.json', root/'results/simion_transport_summary.json',
                 logs/'two_zone_flight_request.json'):
        if path.exists():
            raise RuntimeError(f'Refusing to overwrite SIMION transport output: {path}')
        path.parent.mkdir(parents=True, exist_ok=True)
    native = lambda path: project_native_run_path(str(path.resolve()))
    request_path = logs/'two_zone_flight_request.json'
    completion = logs/'simion_flight_completion.json'
    write_json_atomic(request_path, dict(
        schema_version=2, role='oatof_managed_flight_request',
        executable=str(inputs.simion_executable.resolve()),
        argv=['--default-num-particles', '100', '--nogui', 'fly', '--trajectory-quality', '8',
              '--retain-trajectories', '0', '--particles', native(ion), '--adjustable',
              'trajectory_quality=8', '--adjustable', 'trajectory_log_enable=1', native(iob)],
        cwd=native(iob.parent), stdout=native(logs/'simion_n100.log'),
        stderr=native(logs/'simion_n100.stderr.log'), result_receipt=native(completion),
        warning_seconds=1800, context_sha256=inputs.context_sha256, run_id=inputs.run_id,
        case_id='two_zone_oa', mode='native'))
    run('simion_flight', inputs.source_root/'src/msplatform/adapters/simion/resources/run_oa_flight.ps1',
        ['-ExecutionRequestPath', str(request_path), '-RuntimeReceiptPath', str(runtime_receipt),
         '-StoreCapacitySessionPath', str(inputs.capacity_session), '-PythonExe', str(inputs.python_executable),
         '-RepositoryRoot', str(inputs.source_root)], completion, 'oatof_managed_flight_process_result')
    return logs/'simion_n100.log'
