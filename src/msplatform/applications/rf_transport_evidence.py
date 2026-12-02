"""Read explicit RF metrics and evidence, then write their scientific decision."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from msplatform.analysis.rf_transport_evidence import evaluate


def _require_distinct_output(output: Path, inputs: tuple[Path, ...]) -> None:
    """The decision cannot replace the metrics or contract it evaluates."""
    target = output.resolve()
    for source in inputs:
        if target == source.resolve() or target.exists() and source.exists() and target.samefile(source):
            raise ValueError(f"RF evidence output aliases a declared input: {source}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--metrics", required=True, type=Path)
    parser.add_argument("--evidence", required=True, type=Path)
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--design-profile-id", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    result = evaluate(
        json.loads(args.metrics.read_text(encoding="utf-8-sig")),
        json.loads(args.evidence.read_text(encoding="utf-8-sig")),
        project_id=args.project_id,
        design_profile_id=args.design_profile_id,
    )
    _require_distinct_output(args.output, (args.metrics, args.evidence))
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
