"""Private stdin/stdout wire for the existing pure MR control requests."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any


WORKPOINT_SUMMARY_ROLE = 'mrtof_downstream_workpoint_iteration_summary'


def workpoint_checkpoint_outcome(summary: Mapping[str, Any]) -> str:
    """Classify already selected checkpoint evidence, without judging writer custody."""
    if (summary.get('role') != WORKPOINT_SUMMARY_ROLE
            or summary.get('scientific_status', summary.get('status')) != 'checkpoint'
            or type(summary.get('external_interruption')) is not bool):
        raise ValueError('Workpoint scientific checkpoint has a different owner or interruption identity')
    if summary['external_interruption']:
        return 'interrupted'
    if summary.get('workflow_outcome') != 'workpoint_incomplete_downstream_blocked':
        raise ValueError('Workpoint checkpoint is not a scientific nonqualification')
    return 'nonqualified'


def main() -> int:
    """Transport one internal controller request through the pure owner."""
    import argparse
    import json
    import sys
    from msplatform.components.multi_reflection_tof import workpoint_controller_state as _controller

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--controller-request", choices=("-",), required=True,
                        help=argparse.SUPPRESS)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    if args.output != "-":
        parser.error("internal controller request writes only to stdout")
    print(json.dumps(_controller.dispatch_controller_request(json.load(sys.stdin))))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
