"""Private frozen COMSOL mass-response analysis transport, without a new run owner."""
from __future__ import annotations

import argparse
from pathlib import Path
from msplatform.applications.rf_mass_filter_evaluation import write_comsol_evaluation


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scan-config', required=True, type=Path)
    parser.add_argument('--mode', required=True, type=Path)
    parser.add_argument('--response', required=True, type=Path)
    parser.add_argument('--metrics', required=True, type=Path)
    args = parser.parse_args(argv)
    metrics = write_comsol_evaluation(args.scan_config, args.mode, args.response, args.metrics)
    if metrics['status'] != 'PASS':
        raise SystemExit('COMSOL_MASS_FILTER_FUNCTIONAL=FAIL')
    print('COMSOL_MASS_FILTER_FUNCTIONAL=PASS')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
