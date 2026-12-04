"""Validate the stopped worker evidence needed to reuse an RF SIMION batch."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

from msplatform.adapters.simion.native_completion import require_one_fly_completion
from msplatform.contracts.particle_events import PARTICLE_STATE_COLUMNS


def validate_batch_completion(*, stdout: Path, state: Path, summary: Path,
                              particle_count: int, mechanical: Path | None = None) -> None:
    """Require a native completion and one terminal row for every local particle.

    Worker IDs are local to the batch; the existing batch plan supplies their
    original-ID offset when the files are merged.  This is completion evidence,
    not a scientific acceptance decision.
    """
    if particle_count <= 0:
        raise ValueError("batch particle count must be positive")
    with stdout.open(encoding="utf-8-sig", errors="strict") as stream:
        require_one_fly_completion(stream)
    document = json.loads(summary.read_text(encoding="utf-8-sig"))
    if document.get("solver") != "SIMION" or document.get("particles") != particle_count:
        raise ValueError("batch summary does not cover the planned population")
    with state.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames or not {"particle_id", "event"} <= set(reader.fieldnames):
            raise ValueError("batch state lacks particle identity or event")
        terminals = [int(row["particle_id"]) for row in reader if row["event"] == "terminal"]
    if len(terminals) != particle_count or set(terminals) != set(range(1, particle_count + 1)):
        raise ValueError("batch terminal rows do not close the planned population")
    if mechanical is not None:
        _validate_mechanical_events(mechanical, set(terminals))


def _validate_mechanical_events(path: Path, particle_ids: set[int]) -> None:
    """Check stopped batch event coverage; physical crossing validation runs after merge."""
    terminal_only = {'terminal'}
    crossing = terminal_only | {
        'mechanical_exit_step_before', 'mechanical_exit_step_after', 'mechanical_exit',
    }
    by_particle: dict[int, set[str]] = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != PARTICLE_STATE_COLUMNS:
            raise ValueError("batch mechanical exit columns differ")
        for row in reader:
            if None in row or None in row.values():
                raise ValueError("batch mechanical exit row is incomplete")
            particle, event = int(row['particle_id']), row['event']
            if particle not in particle_ids or event not in crossing:
                raise ValueError("batch mechanical exit identities or event differ")
            events = by_particle.setdefault(particle, set())
            if event in events:
                raise ValueError("batch mechanical exit repeats an event for one particle")
            events.add(event)
    if set(by_particle) != particle_ids or any('terminal' not in events for events in by_particle.values()):
        raise ValueError("batch mechanical exit terminal rows do not close the local population")
    if any(events not in (terminal_only, crossing) for events in by_particle.values()):
        raise ValueError("batch mechanical exit crossing and native bracket must be complete")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stdout", required=True, type=Path)
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--summary", required=True, type=Path)
    parser.add_argument("--particle-count", required=True, type=int)
    parser.add_argument("--mechanical", type=Path)
    args = parser.parse_args()
    validate_batch_completion(stdout=args.stdout, state=args.state, summary=args.summary,
                              particle_count=args.particle_count, mechanical=args.mechanical)
    print("RF_SIMION_BATCH_COMPLETION=PASS")


if __name__ == "__main__":
    main()
