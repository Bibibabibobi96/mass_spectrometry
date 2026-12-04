"""Private frozen-worker protocol for the current ideal RF L1 calculation."""
from __future__ import annotations

import argparse
from pathlib import Path
from msplatform.io.strict_json import load_json_object
from msplatform.components.rf_multipole.mass_filter_l1 import scan_response
from msplatform.applications.rf_mass_filter_l1 import analyze_response_file
from msplatform.results.rf_mass_filter_response import write_response_samples


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--mode", required=True, type=Path)
    parser.add_argument("--source", required=True, type=Path)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--simulate-response", type=Path)
    action.add_argument("--analyze-response", type=Path)
    parser.add_argument("--resolved-design", type=Path)
    parser.add_argument("--analysis-metrics", type=Path)
    parser.add_argument("--analysis-figure", type=Path)
    args = parser.parse_args()
    if args.simulate_response is not None:
        if args.resolved_design is None or args.analysis_metrics is not None or args.analysis_figure is not None:
            parser.error("--simulate-response requires --resolved-design and no analysis outputs")
        rows = scan_response(load_json_object(args.baseline), load_json_object(args.resolved_design),
                             load_json_object(args.mode), load_json_object(args.source))
        write_response_samples(args.simulate_response, rows, solver='L1')
        print("QUADRUPOLE_MASS_FILTER_L1_SIMULATION=COMPLETED")
    else:
        if args.analysis_metrics is None or args.analysis_figure is None or args.resolved_design is not None:
            parser.error("--analyze-response requires analysis outputs and no --resolved-design")
        metrics = analyze_response_file(args.analyze_response, args.baseline, args.mode, args.source,
                                        args.analysis_metrics, args.analysis_figure)
        print(f"QUADRUPOLE_MASS_FILTER_L1_ANALYSIS=COMPLETED FUNCTIONAL={metrics['status']}")


if __name__ == '__main__':
    main()
