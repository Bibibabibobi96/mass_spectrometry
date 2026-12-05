"""Compose RF transport metrics from explicitly selected canonical source and native records.

The existing native/analysis worker owns immutable inputs and publication receipts;
this CLI decodes those paths, calls RF domain policy and writes its small JSON view.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from msplatform.components.rf_multipole.transport_metrics import derive
from msplatform.particle_release.rf_transport_source import read_bound_rf_transport_source
from msplatform.io.rf_transport_observations import read_states
from msplatform.results.rf_transport import read_rf_transport_rows


def read_recorded_tables(events: Path, primary: Path, control: Path) -> tuple[list[dict], ...]:
    suffixes = {path.suffix for path in (events, primary, control)}
    if suffixes == {".parquet"}:
        from msplatform.io.comsol_finite_observations import read_events
        return list(read_events(events)), list(read_states(primary)), list(read_states(control))
    if suffixes == {".csv"}:
        return tuple(read_rf_transport_rows(path) for path in (events, primary, control))
    raise ValueError("RF transport metrics require one consistent complete table format")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--particle-source", type=Path, required=True)
    parser.add_argument("--particle-source-metadata", type=Path, required=True)
    parser.add_argument("--events", type=Path, required=True)
    parser.add_argument("--primary-state", type=Path, required=True)
    parser.add_argument("--control-state", type=Path, required=True)
    parser.add_argument("--resolved-design", type=Path, required=True)
    parser.add_argument("--numerics", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    metadata = json.loads(args.particle_source_metadata.read_text(encoding="utf-8-sig"))
    result = derive(
        *read_recorded_tables(args.events, args.primary_state, args.control_state),
        json.loads(args.resolved_design.read_text(encoding="utf-8-sig")),
        json.loads(args.numerics.read_text(encoding="utf-8-sig")),
        particle_source=read_bound_rf_transport_source(args.particle_source, metadata),
        source_metadata=metadata,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
