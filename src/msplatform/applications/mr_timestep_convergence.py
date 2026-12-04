"""Publish the measured three-level MR trajectory-step comparison."""
from __future__ import annotations
import argparse
from pathlib import Path
from typing import Any
from msplatform.contracts.machine_contracts import CandidateContractError
from msplatform.results.mr_timestep_runs import _read_run
from msplatform.analysis.mr_timestep_convergence import make_level, analyze_levels


def analyze_timestep_convergence(run_dirs: list[Path]) -> dict[str, Any]:
    if len(run_dirs) != 3:
        raise CandidateContractError("trajectory-step convergence requires exactly three runs")
    return analyze_levels([make_level(_read_run(path)) for path in run_dirs])


def run_worker_package(package_path: Path) -> dict[str, Any]:
    """Consume only a private current package and write its existing named result."""
    from contextlib import ExitStack
    from msplatform.io.manifest_records import freeze_file
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.io.strict_json import load_json_object
    from msplatform.io.manifest_records import file_record, guarded_input_records
    from msplatform.analysis import mr_timestep_convergence as science
    from msplatform.results import mr_timestep_runs as records

    package = load_json_object(package_path)
    if package.get('schema_version') != 1 or package.get('role') != 'mr_action_inputs':
        raise ValueError('Timestep analysis requires the current managed action package')
    run = Path(package['artifact_run_dir']).resolve(strict=True)
    config_path = Path(package['run_config']).resolve(strict=True)
    inputs = Path(package['input_dir']).resolve(strict=True)
    results = Path(package['result_dir']).resolve(strict=True)
    if (config_path != run/'run_config.json' or not inputs.is_relative_to(run)
            or not results.is_relative_to(run)):
        raise ValueError('Timestep analysis output must belong to its managed run')
    config = load_json_object(config_path)
    if config.get('run_id') != package.get('run_id') or config.get('project') != 'multi_reflection_tof':
        raise ValueError('Timestep package and run identity differ')
    sources = [Path(p).resolve(strict=True).parent for p in package['parameters']['RunManifestPaths']]
    result_path = results/'single_center_timestep_convergence.json'
    if result_path.exists():
        raise FileExistsError('Refuse to replace an existing timestep comparison')
    code = [file_record(Path(__file__)), file_record(Path(science.__file__)), file_record(Path(records.__file__))]
    with ExitStack() as held:
        held.enter_context(guarded_input_records(code))
        for index, record in enumerate(code, 1):
            target = inputs/'source'/Path(record['path']).relative_to(Path(__file__).resolve().parents[1])
            target.parent.mkdir(parents=True, exist_ok=True)
            frozen = freeze_file(Path(record['path']), target, retention_role='required_evidence')
            config.setdefault('inputs', {})['timestep_source_' + str(index)] = frozen
        write_json_atomic(config_path, config)
        result = analyze_timestep_convergence(sources)
        write_json_atomic(result_path, result)
        return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package', type=Path, required=True)
    args = parser.parse_args(argv)
    run_worker_package(args.package)
    print('MRTOF_SINGLE_CENTER_TIMESTEP_CONVERGENCE=RECORDED_DIAGNOSTIC')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
