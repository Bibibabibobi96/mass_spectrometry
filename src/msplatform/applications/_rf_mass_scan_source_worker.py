"""Private ordinary text-source transport used by the existing RF mass-filter workers."""
from __future__ import annotations

import argparse
from pathlib import Path
from msplatform.applications.rf_mass_scan_source import generate_comsol_cases, generate_simion_scan


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    solvers = parser.add_subparsers(dest='solver', required=True)
    simion = solvers.add_parser('simion')
    comsol = solvers.add_parser('comsol')
    for command in (simion, comsol):
        command.add_argument('--source', required=True, type=Path)
        command.add_argument('--mode', required=True, type=Path)
        command.add_argument('--metadata', required=True, type=Path)
    simion.add_argument('--output', required=True, type=Path)
    comsol.add_argument('--output-dir', required=True, type=Path)
    args = parser.parse_args(argv)
    if args.solver == 'simion':
        metadata = generate_simion_scan(args.source, args.mode, args.output, args.metadata)
        print(f"MASS_SCAN_PARTICLES=PASS MASSES={len(metadata['masses_Th'])} PARTICLES={metadata['particles']}")
    else:
        metadata = generate_comsol_cases(args.source, args.mode, args.output_dir, args.metadata)
        print(f"COMSOL_MASS_CASES=PASS CASES={len(metadata['cases'])}")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
