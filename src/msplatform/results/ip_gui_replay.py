"""Decode current or recorded IP replay tables without assessing equivalence."""
from pathlib import Path
import csv
from msplatform.results.ip_particle_state import read_particle_state


def read_replay_table(path: Path):
    if path.suffix == ".parquet" or path.name in {"particle_state.csv", "baseline_particle_state.csv"}:
        from msplatform.contracts.particle_events import PARTICLE_STATE_COLUMNS
        # Normalize scalar spelling only for comparison with historical text.
        return PARTICLE_STATE_COLUMNS, [{key: str(value) for key, value in row.items()}
                                        for row in read_particle_state(path)]
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        return reader.fieldnames, list(reader)
