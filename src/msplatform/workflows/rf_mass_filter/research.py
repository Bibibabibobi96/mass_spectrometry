"""Select explicit research inputs for the installed ideal-field L1 workflow.

The named project inputs retain their existing science. Execution requires an
explicit saved deployment/profile and a managed research workspace; the installed
workflow owns freezing, observed processes and terminal publication.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Sequence

from msplatform.workflows.rf_mass_filter import finite_length

PROJECT_ROOT = Path(__file__).resolve().parents[2] / "components" / "rf_multipole"
DEFAULT_BASELINE = PROJECT_ROOT / 'variants/quadrupole/config/baseline.json'
DEFAULT_RESOLVED = PROJECT_ROOT / 'variants/quadrupole/config/resolved_design_mass_filter.json'
DEFAULT_MODE = PROJECT_ROOT / 'config/modes/quadrupole_mass_filter_reference.json'
DEFAULT_SOURCE = PROJECT_ROOT / 'variants/quadrupole/config/official_particle_source.json'


def load_json(path: Path) -> dict:
    """Load one explicitly selected research input without execution."""
    return json.loads(path.read_text(encoding='utf-8-sig'))


def run(baseline_path: Path, resolved_path: Path, mode_path: Path, source_path: Path,
        run_id: str, *, context, artifact_store) -> Path:
    """Delegate to the sole managed workflow with the caller's actual context."""
    result = finite_length.run(context, baseline_path=baseline_path, resolved_path=resolved_path,
        mode_path=mode_path, source_path=source_path, run_id=run_id, artifact_store=artifact_store)
    return Path(result['run_directory'])


def analyze(parent_manifest_path: Path, run_id: str, *, context, artifact_store) -> Path:
    """Create a managed analysis-only child from an explicit sealed parent."""
    result = finite_length.analyze(context, parent_manifest_path=parent_manifest_path,
        run_id=run_id, artifact_store=artifact_store)
    return Path(result['run_directory'])


def resume(run_id: str, asset_id: str, *, context, artifact_store) -> dict:
    """Replay only a stopped Store stage; the original parent run is unchanged."""
    from msplatform.execution.artifact_naming import validate_run_id
    from msplatform.execution.owner import recover_managed_native_store_stage
    validate_run_id(run_id)
    run_directory = artifact_store.asset_status(asset_id)['path'] / 'runs' / run_id
    if not run_directory.is_dir():
        raise ValueError('Store stage run identity differs')
    replayed = recover_managed_native_store_stage(artifact_store, asset_id, context=context)
    state = artifact_store.asset_status(asset_id)['state']
    if state == 'ready':
        with artifact_store.claim_verified(asset_id):
            if not (run_directory / 'run_manifest.json').is_file():
                raise ValueError('ready Store stage lacks its manifest')
    return {'status': state, 'run_directory': str(run_directory), 'replayed': replayed}


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', type=Path)
    parser.add_argument('--resolved-design', type=Path)
    parser.add_argument('--mode', type=Path)
    parser.add_argument('--source', type=Path)
    parser.add_argument('--run-id')
    parser.add_argument('--check-contract', action='store_true')
    parser.add_argument('--resume-finalization', action='store_true')
    parser.add_argument('--analyze-only', action='store_true')
    parser.add_argument('--parent-manifest', type=Path)
    parser.add_argument('--asset-id')
    parser.add_argument('--workspace', type=Path)
    parser.add_argument('--execution-environment', type=Path)
    parser.add_argument('--engineering-profile')
    parser.add_argument('--artifact-root', type=Path)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.resume_finalization and args.analyze_only:
        parser.error('--resume-finalization cannot be combined with --analyze-only')
    if args.resume_finalization:
        if not args.asset_id:
            parser.error('--resume-finalization requires --asset-id')
        if args.check_contract or args.parent_manifest is not None or any(value is not None for value in (args.baseline, args.resolved_design, args.mode, args.source)):
            parser.error('--resume-finalization does not accept scientific inputs or --check-contract')
    elif args.analyze_only:
        if args.check_contract or args.asset_id is not None or args.parent_manifest is None or any(value is not None for value in (args.baseline, args.resolved_design, args.mode, args.source)):
            parser.error('--analyze-only requires --parent-manifest and no scientific, contract or Result options')
    else:
        if args.asset_id is not None or args.parent_manifest is not None:
            parser.error('--asset-id and --parent-manifest require their explicit recovery/analysis modes')
        args.baseline = args.baseline or DEFAULT_BASELINE
        args.resolved_design = args.resolved_design or DEFAULT_RESOLVED
        args.mode = args.mode or DEFAULT_MODE
        args.source = args.source or DEFAULT_SOURCE
    if args.check_contract:
        finite_length.validate_l1_contract(load_json(args.baseline), load_json(args.mode), load_json(args.source))
        print('QUADRUPOLE_MASS_FILTER_L1_CONTRACT=PASS')
        return 0
    if not args.run_id or args.workspace is None or args.execution_environment is None or not args.engineering_profile or args.artifact_root is None:
        parser.error('execution requires --run-id, --workspace, --artifact-root, --execution-environment and --engineering-profile')
    from msplatform.execution.context import load_environment
    context = load_environment(args.execution_environment, workspace=args.workspace, profile=args.engineering_profile)
    from msplatform.storage.store import ArtifactStore
    store = ArtifactStore(args.artifact_root)
    if args.resume_finalization:
        result = resume(args.run_id, args.asset_id, context=context, artifact_store=store)
        print(f"QUADRUPOLE_MASS_FILTER_L1_FINALIZATION={result['status'].upper()} RUN={Path(result['run_directory']).name}")
        if result['status'] not in {'ready', 'failed'}:
            raise ValueError('research recovery returned a nonterminal Store state')
        return 0 if result['status'] == 'ready' else 1
    if args.analyze_only:
        destination = analyze(args.parent_manifest, args.run_id, context=context, artifact_store=store)
        print(f'QUADRUPOLE_MASS_FILTER_L1_ANALYSIS=PASS RUN={destination.name}')
        return 0
    destination = run(args.baseline, args.resolved_design, args.mode, args.source, args.run_id, context=context, artifact_store=store)
    print(f'QUADRUPOLE_MASS_FILTER_L1=PASS RUN={destination.name}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
