"""CLI adapter for MR SIMION event analysis using the native output reader."""
from __future__ import annotations

import argparse
from pathlib import Path

from msplatform.analysis.mr_event_analysis import SOURCE_COUNT_KEYS, analyze_log
from msplatform.backends.simion.mr_observations import read_scientific_events


def main() -> int:
    parser = argparse.ArgumentParser(description="Create an all-particle MR-TOF SIMION event receipt.")
    parser.add_argument("log_path", type=Path)
    parser.add_argument("output_path", type=Path)
    parser.add_argument("--input-manifest", required=True, type=Path)
    parser.add_argument("--source-key", required=True, choices=tuple(SOURCE_COUNT_KEYS))
    arguments = parser.parse_args()
    try:
        summary = analyze_log(arguments.log_path, arguments.output_path,
                              input_manifest=arguments.input_manifest, source_key=arguments.source_key,
                              event_reader=read_scientific_events)
    except (ValueError, KeyError, TypeError, OSError) as error:
        print(f"MRTOF_EVENT_ANALYSIS=FAIL ERROR={error}")
        return 1
    print(
        f"MRTOF_EVENT_ANALYSIS={'PASS' if summary['event_integrity_passed'] else 'FAIL'} "
        f"TERMINAL={summary['particle_terminal_count']} "
        f"DETECTOR={summary['detector_hit_count']} "
        f"TARGET_K={summary['target_k_count']}"
    )
    return 0 if summary["event_integrity_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
