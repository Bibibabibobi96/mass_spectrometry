"""Decode one observation for the internal OA-MR collection-policy stage."""
from __future__ import annotations
import argparse
import json
from pathlib import Path

import msplatform.components.multi_reflection_tof.collection_gate as _collection

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--observation", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    observation = json.loads(args.observation.read_text(encoding="utf-8"))
    cohort = observation.get("cohort_analysis")
    if not isinstance(cohort, dict):
        cohort = {"event_integrity_passed": False}
    result = _collection.evaluate(cohort)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(
        f"MRTOF_BUNCH_COLLECTION_GATE={result['status']} "
        f"CONTINUE={result['continue_downstream']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
