"""Private stdin/stdout wire for the existing pure MR control requests."""
from __future__ import annotations

from msplatform.components.multi_reflection_tof import workpoint_controller_state as _controller

def main() -> int:
    """Transport one internal controller request through the pure owner."""
    import argparse
    import json
    import sys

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
