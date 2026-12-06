"""Private frozen SIMION mass-response transport preserving physical FAIL evidence."""
from __future__ import annotations

import argparse
from pathlib import Path
from msplatform.applications.rf_mass_filter_evaluation import write_simion_evaluation
from msplatform.io.rf_transport_observations import TRANSPORT_TABLE_FORMAT


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('state', 'particles', 'baseline', 'mode', 'response', 'metrics', 'figure'):
        parser.add_argument('--'+name, required=True, type=Path)
    parser.add_argument('--state-format', choices=(TRANSPORT_TABLE_FORMAT,), required=True)
    args = parser.parse_args(argv)
    metrics = write_simion_evaluation(args.state, args.particles, args.baseline, args.mode,
                                     args.response, args.metrics, args.figure, state_format=args.state_format)
    if metrics['status'] != 'PASS':
        raise SystemExit('SIMION_MASS_FILTER_FUNCTIONAL=FAIL')
    print('SIMION_MASS_FILTER_FUNCTIONAL=PASS')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
