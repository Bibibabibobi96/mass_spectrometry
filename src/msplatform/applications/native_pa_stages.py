"""Compose existing native PA stages under one explicit ArtifactStore lifecycle."""
from __future__ import annotations
from contextlib import ExitStack
from functools import partial
import json
from pathlib import Path
import tempfile
from typing import Any, Mapping, Sequence
from msplatform.io.manifest_records import file_record
from msplatform.execution.process_observation import run_observed_process
from msplatform.adapters.simion import pa_family_records as _records
from msplatform.adapters.simion import coarse_raw_pa as _coarse_raw
from msplatform.adapters.simion.pa_identity import PAFamilyCacheError
from msplatform.applications import pa_family_store as _store


def _pa_operation_source_records():
    """Freeze the exact current owners separated from the former single worker file."""
    return [file_record(path.resolve(), 'required_evidence') for path in (
        Path(_records.__file__), Path(_store.__file__),
        Path(__file__).with_name('pa_family_worker.py'),
    )]


def _store_coarse_action(session, *, script: Path, action_arguments: Sequence[str], source_records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Run the reviewed PowerShell scientific action inside its Store stage."""
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.execution.retention import classify_file
    package = session.declare_file(session.input_dir / 'native_action_package.json', 'required_evidence')
    write_json_atomic(package, {'run_dir': str(session.run_dir), 'artifact_run_dir': str(session.artifact_run_dir), 'input_dir': str(session.input_dir), 'result_dir': str(session.result_dir), 'log_dir': str(session.log_dir), 'run_config': str(session.run_config), 'summary': str(session.artifact_run_dir / 'summary.json')})
    package_record = file_record(package, 'required_evidence')
    session.add_input('native_action_package', package_record)
    immutable_records = [package_record, file_record(script, 'required_evidence'), *source_records]
    immutable_records = list({str(Path(record['path']).resolve()): record for record in immutable_records}.values())

    def declare_action_files():
        for path in session.artifact_run_dir.rglob('*'):
            if path.is_file() and path.name != 'run_manifest.json' and (str(path) not in session.file_roles):
                session.declare_file(path, classify_file(path))
        return [path for path in session.artifact_run_dir.rglob('*') if path.is_file() and path.name != 'run_manifest.json']
    try:
        session.run_process('native_action', executable=session.context.powershell_executable, arguments=['-NoProfile', '-NonInteractive', '-File', str(script), '-PackagePath', str(package), *action_arguments], role='GATE', stage='native_analyzer_coarse_raw', limits=None, environment={'MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN': '', 'MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID': '', 'MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE': ''}, immutable_input_records=immutable_records)
    except BaseException as failure:
        failure.failure_output_paths = declare_action_files()
        raise
    outputs = declare_action_files()
    summary = json.loads((session.artifact_run_dir / 'summary.json').read_text(encoding='utf-8-sig'))
    return {'status': 'success' if summary.get('status') == 'success' else 'failed', 'summary': summary, 'output_paths': outputs, 'required_output_paths': [session.artifact_run_dir / 'summary.json'], 'retention_preserve_paths': [], 'manifest_extra_fields': {}}

def run_store_coarse_raw(*, store, workspace: Path, python_executable: Path, powershell_executable: Path, host_state_path: Path, policy_path: Path, execution_root: Path, accelerator_contract: Path, accelerator_profile_id: str, run_id: str, simion: Path, store_root: Path, artifact_root: Path, contract: Path) -> dict[str, Any]:
    """Own the coarse-raw native vertical with the existing managed-stage protocol."""
    from msplatform.execution.completion import no_particle_batch_completion_api
    from msplatform.execution.context import ExecutionContext
    from msplatform.execution.owner import run_managed_stage
    from msplatform.execution.artifact_retention import load_policy
    if Path(store_root).resolve() != store.root:
        raise ValueError('coarse PA stage must use its explicit operation Store')
    with tempfile.TemporaryDirectory(prefix='mrtof-coarse-prepare-') as temporary:
        prepared = Path(temporary)
        identity = prepared / 'coarse_raw_identity.json'
        gem = prepared / 'mrtof_analyzer.gem'
        completed, _ = run_observed_process([str(python_executable), '-I', '-B', '-m', 'msplatform.applications.native_pa_stages', '--accelerator-component-contract', str(accelerator_contract), '--accelerator-geometry-profile-id', accelerator_profile_id, '--contract', str(contract), '--simion-executable', str(simion), '--simion-release', 'SIMION 2020', '--identity-output', str(identity), '--gem-output', str(gem)], cwd=workspace, stdout=prepared / 'prepare.stdout.log', stderr=prepared / 'prepare.stderr.log', hard_deadline_seconds=60, hard_deadline_action='terminate_process_tree')
        if completed.returncode:
            stdout = (prepared / 'prepare.stdout.log').read_text(encoding='utf-8', errors='replace')
            stderr = (prepared / 'prepare.stderr.log').read_text(encoding='utf-8', errors='replace')
            detail = (stderr + stdout).strip()
            raise RuntimeError(f'Coarse-raw preparation failed with exit {completed.returncode}' + (f': {detail}' if detail else ''))
        plan = json.loads(identity.read_text(encoding='utf-8-sig'))
        estimated = 8
        for dimension in plan['geometry']['grid_shape']:
            estimated *= int(dimension)
        context = ExecutionContext(workspace=workspace, python_executable=python_executable, powershell_executable=powershell_executable, tools={'simion': simion}, host_state_path=host_state_path, policy_path=policy_path, execution_root=execution_root)
        policy = load_policy()
        package_root = Path(__file__).resolve().parents[1]
        script = package_root / 'applications/resources/run_native_analyzer_coarse_raw.ps1'
        native_resources = package_root / 'adapters/simion/resources'
        records = [file_record(path, 'required_evidence') for path in (
            accelerator_contract, contract, identity, gem, Path(_coarse_raw.__file__),
            script, native_resources / 'run_gem2pa.ps1', native_resources / 'short_pa_path_support.ps1',
            native_resources / 'verify_native_analyzer_coarse_raw.lua',
            Path(__file__), Path(__file__).resolve().parents[1]/'inputs/mr_physical_model.py',
            Path(__file__).resolve().parents[1]/'components/multi_reflection_tof/physical_model.py',
            Path(_coarse_raw.build_analyzer_gem.__code__.co_filename),
        )] + _pa_operation_source_records()
        action_arguments = ['-AcceleratorComponentContractPath', str(accelerator_contract), '-AcceleratorGeometryProfileId', accelerator_profile_id, '-WorkspaceRoot', str(workspace), '-ArtifactRoot', str(artifact_root), '-StoreRoot', str(store_root), '-PythonExe', str(python_executable), '-RunId', run_id, '-SimionExe', str(simion), '-ContractPath', str(contract), '-PreparedIdentityPath', str(identity), '-PreparedGemPath', str(gem)]
        action = partial(_store_coarse_action, script=script, action_arguments=action_arguments, source_records=records)
        return run_managed_stage(context, descriptor={'project': 'multi_reflection_tof', 'mode': 'native_analyzer_symmetric_coarse_raw', 'software': ['SIMION 2020', 'Python 3.11']}, run_id=run_id, payload={'store_root': str(store_root)}, committed_new_bytes=2 * estimated + 1048576, commitment_inputs=records, retention={'policy_version': policy['schema_version'], 'class': policy['default_class'], 'reason': None}, expected_operation_ids=('native_action',), operation_dependencies={}, action=action, action_record=file_record(Path(__file__).resolve(), 'required_evidence'), use_short_execution_path=True, completion_api=no_particle_batch_completion_api, artifact_store=store)

def run_store_corridor_action(*, store, kind: str, request_path: Path, workspace: Path, python_executable: Path, powershell_executable: Path, host_state_path: Path, policy_path: Path, execution_root: Path) -> dict[str, Any]:
    """Run one reviewed corridor PowerShell action with its original argument vector."""
    from msplatform.adapters.simion import mr_corridor_geometry, mr_corridor_identity, native_corridor_plan
    from msplatform.applications import mr_corridor_preparation
    from msplatform.execution.completion import no_particle_batch_completion_api
    from msplatform.execution.context import ExecutionContext
    from msplatform.execution.owner import run_managed_stage
    from msplatform.execution.artifact_retention import load_policy
    from msplatform.inputs import mr_physical_model
    from msplatform.results import mr_corridor_inputs
    from msplatform.contracts.mr_corridor_freeze import FROZEN_NAMES, MANIFEST_NAME
    request = json.loads(request_path.read_text(encoding='utf-8-sig'))
    parameters = request['parameters']
    if request.get('kind') != kind or not isinstance(parameters, dict):
        raise ValueError('corridor action request differs')
    run_id = parameters['RunId']
    store_root = Path(parameters['StoreRoot'])
    if store_root.resolve() != store.root:
        raise ValueError('corridor PA stage must use its explicit operation Store')
    artifact_root = Path(parameters['ArtifactRoot'])
    package_root = Path(__file__).resolve().parents[1]
    qualification = kind == 'native_corridor_pa_family_qualification'
    qualification_script = package_root / 'applications/resources/run_native_corridor_qualification.ps1'
    script = qualification_script if qualification else (
        package_root / 'applications/resources/run_native_corridor_response_bank.ps1'
    )
    paths = {
        script, request_path, Path(mr_corridor_preparation.__file__),
        Path(mr_corridor_geometry.__file__), Path(mr_corridor_identity.__file__),
        Path(native_corridor_plan.__file__), Path(mr_physical_model.__file__),
        Path(mr_corridor_inputs.__file__),
        package_root / 'components/multi_reflection_tof/physical_model.py',
    }
    for value in parameters.values():
        if isinstance(value, str) and value and Path(value).is_file():
            paths.add(Path(value))
    author_path = (
        Path(parameters['ContractPath']) if qualification
        else package_root / 'components/multi_reflection_tof/config/mr_physical_model_v2.json'
    )
    author = mr_physical_model.read_current_physical_model(author_path)
    frozen = parameters.get('FrozenInputDirectory', '')
    explicit_coarse = None
    if frozen:
        frozen_root = Path(frozen).resolve(strict=True)
        paths.update(frozen_root / name for name in FROZEN_NAMES)
        mr_corridor_preparation.require_frozen_physical_model(
            author, frozen_root / MANIFEST_NAME
        )
        frozen_identity, plan, recipe, _ = mr_corridor_inputs.read_frozen_corridor_inputs(frozen_root)
        generation_identity = recipe['coarse_raw_generation_identity']
        committed = 4 * int(plan['family_bytes']) + 1048576
    else:
        if qualification:
            raise ValueError('corridor qualification requires a current frozen input directory')
        explicit_coarse = Path(parameters['CoarseRawGenerationManifest']).resolve(strict=True)
        generation_identity = json.loads(explicit_coarse.read_text(encoding='utf-8-sig'))
    operation = 'run-corridor-qualification' if qualification else 'run-response-bank'
    native_resources = package_root / 'adapters/simion/resources'
    paths.add(native_resources / 'run_gem2pa.ps1')
    if qualification or frozen:
        paths.update(native_resources / name for name in (
            'build_dirichlet_patch_basis.lua', 'assemble_native_fast_adjust_family.lua',
            'verify_native_corridor_family.lua',
        ))
    if not qualification:
        paths.update(native_resources / name for name in (
            'build_component_basis.lua', 'verify_coarse_basis_bank.lua',
            'export_standalone_pa.lua', 'verify_native_corridor_response_bank.lua',
        ))
        paths.update((
            qualification_script,
            package_root / 'applications/mr_response_bank_worker.py',
            package_root / 'applications/mr_coarse_basis_identity.py',
            package_root / 'adapters/simion/mr_response_bank.py',
        ))
    arguments = []
    for name, value in parameters.items():
        option = '-' + name
        if isinstance(value, list):
            if value:
                arguments.append(option)
                arguments.extend((str(item) for item in value))
        elif value is not None and value != '':
            arguments.extend([option, str(value)])
    paths.discard(author_path)
    context = ExecutionContext(workspace=workspace, python_executable=python_executable, powershell_executable=powershell_executable, tools={'simion': Path(parameters['SimionExe'])}, host_state_path=host_state_path, policy_path=policy_path, execution_root=execution_root)
    policy = load_policy()
    with ExitStack() as held:
        try:
            _, coarse_directory, coarse = held.enter_context(_store.hold_store_pa_family_generation(
                store, generation_identity['cache_key'].upper(),
                generation_identity['generation_sha256'].upper(), verify_payload=False,
            ))
        except PAFamilyCacheError:
            if not qualification:
                raise
            # A complete qualification cache can be reopened after its coarse
            # source is collected. Hold the exact published family through reuse.
            reuse_key = _records.pa_family_store_key(
                frozen_identity, mr_corridor_identity.native_corridor_family_filenames(),
            )
            if held.enter_context(store.claim_key(reuse_key)) is None:
                raise
        else:
            manifest_path = coarse_directory / _records.MANIFEST_NAME
            if explicit_coarse is not None:
                if explicit_coarse != manifest_path.resolve():
                    raise ValueError('coarse PA input must be its exact ready Store generation manifest')
                committed = 128 * sum(int(row['bytes']) for row in coarse['files']) + 1048576
            paths.add(manifest_path)
        records = [
            dict(author.source_record, exists=True, retention_role='required_evidence'),
            *(file_record(path.resolve(), 'required_evidence') for path in sorted(paths)),
            *_pa_operation_source_records(),
        ]
        action = partial(_store_coarse_action, script=script, action_arguments=arguments, source_records=records)
        return run_managed_stage(
            context, descriptor={'project': 'multi_reflection_tof', 'mode': kind,
                                 'software': ['SIMION 2020', 'Python 3.11']}, run_id=run_id,
            payload={'store_root': str(store_root), 'artifact_root': str(artifact_root), 'operation': operation},
            committed_new_bytes=committed, commitment_inputs=records,
            retention={'policy_version': policy['schema_version'], 'class': policy['default_class'], 'reason': None},
            expected_operation_ids=('native_action',), operation_dependencies={}, action=action,
            action_record=file_record(Path(__file__).resolve(), 'required_evidence'),
            use_short_execution_path=True, completion_api=no_particle_batch_completion_api, artifact_store=store,
        )


def _prepare_action(arguments: Sequence[str] | None = None) -> int:
    import argparse
    from msplatform.inputs.mr_physical_model import read_current_physical_model
    from msplatform.components.multi_reflection_tof.accelerator_requirements import read_accelerator_geometry_authority
    parser = argparse.ArgumentParser(description='Private coarse raw-PA input preparation')
    parser.add_argument("--accelerator-component-contract", type=Path, required=True)
    parser.add_argument("--accelerator-geometry-profile-id", required=True)
    parser.add_argument("--contract", type=Path, required=True)
    parser.add_argument("--simion-executable", type=Path, required=True)
    parser.add_argument("--simion-release", required=True)
    parser.add_argument("--identity-output", type=Path, required=True)
    parser.add_argument("--gem-output", type=Path, required=True)
    args = parser.parse_args(arguments)
    admitted = read_current_physical_model(args.contract)
    accelerator_geometry_authority = read_accelerator_geometry_authority(
        admitted.document,
        component_contract_path=args.accelerator_component_contract,
        geometry_profile_id=args.accelerator_geometry_profile_id,
    )
    identity, gem = _coarse_raw.derive(admitted.document, args.simion_executable, args.simion_release, accelerator_geometry_authority=accelerator_geometry_authority)
    args.identity_output.parent.mkdir(parents=True, exist_ok=True)
    args.gem_output.parent.mkdir(parents=True, exist_ok=True)
    args.identity_output.write_text(json.dumps(identity, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    args.gem_output.write_text(gem, encoding="utf-8", newline="\n")
    print("MRTOF_COARSE_RAW_IDENTITY=PASS")
    return 0



if __name__ == "__main__":
    raise SystemExit(_prepare_action())
