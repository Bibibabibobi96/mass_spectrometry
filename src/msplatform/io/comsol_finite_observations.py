"""Decode COMSOL finite private wires and publish typed transport observations."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import tempfile

import pyarrow as pa

from msplatform.io.file_identity import publish_new_file
from msplatform.io.manifest_records import file_record
from msplatform.io.rf_transport_observations import TRANSPORT_TABLE_FORMAT as FORMAT, publish_state_wire
from msplatform.io.scientific_csv import iter_csv_rows, parse_positive_int64
from msplatform.io.scientific_parquet import iter_rows, publish_rows

RECEIPT = "finite_transport_tables.json"
TABLES = {
    "events": "particle_events.parquet",
    "trajectories": "trajectory_samples.parquet",
    "primary_canonical": "particle_state__primary.parquet",
    "control_canonical": "particle_state__control.parquet",
}
_EVENTS = ("case_id", "particle_id", "status", "terminal_reason", "birth_time_s", "terminal_time_s",
           "terminal_x_mm", "terminal_y_mm", "terminal_z_mm", "terminal_radius_mm", "maximum_rod_radius_mm",
           "entrance_port_radius_mm", "exit_port_radius_mm", "acceptance_status", "acceptance_reason")
_TRAJECTORIES = ("case_id", "particle_id", "time_s", "x_mm", "y_mm", "z_mm", "radius_mm")
_LABELS = {"case_id", "status", "terminal_reason", "acceptance_status", "acceptance_reason"}
_OPTIONAL = {"entrance_port_radius_mm", "exit_port_radius_mm", "x_mm", "y_mm", "z_mm", "radius_mm"}


def _schema(role, columns):
    units = {name: name.rsplit("_", 1)[1] for name in columns if name.endswith(("_mm", "_s"))}
    identity = dict(role=role, format=FORMAT, solver="COMSOL", units=units)
    return pa.schema([
        pa.field(name, pa.string() if name in _LABELS else pa.int64() if name == "particle_id"
                 else pa.float64(), nullable=name in _OPTIONAL)
        for name in columns
    ], metadata={b"msplatform": json.dumps(identity, sort_keys=True).encode()})


EVENT_SCHEMA = _schema("finite_particle_events", _EVENTS)
TRAJECTORY_SCHEMA = _schema("finite_trajectory_samples", _TRAJECTORIES)


def _rows(path, columns):
    found = False
    for row in iter_csv_rows(path, columns, exact_header=columns):
        found = True
        typed = {}
        for key, value in row.items():
            if key in _LABELS:
                if not value or value.strip() != value:
                    raise ValueError(f"COMSOL finite wire label {key} differs")
                typed[key] = value
            elif key == "particle_id":
                typed[key] = parse_positive_int64(value, error_message="COMSOL particle identity differs")
            else:
                number = None if not value and key in _OPTIONAL else float(value)
                if number is not None and math.isinf(number):
                    raise ValueError(f"COMSOL finite wire {key} is infinite")
                typed[key] = number
        yield typed
    if not found and columns == _EVENTS:
        raise ValueError("COMSOL finite wire lacks terminal records")


def read_events(path: Path):
    return iter_rows(path, EVENT_SCHEMA)


def read_trajectories(path: Path):
    return iter_rows(path, TRAJECTORY_SCHEMA)


def publish_finite_tables(wires: dict[str, Path], directory: Path, *, saved_request: Path | None = None):
    if set(wires) != set(TABLES):
        raise ValueError("COMSOL finite wire roles differ")
    wire_paths = {key: str(path.resolve()) for key, path in wires.items()}
    parents = {Path(path).parent for path in wire_paths.values()}
    if len(parents) != 1 or next(iter(parents)).is_relative_to(directory.resolve().parent):
        raise ValueError("COMSOL finite wires require one private directory outside the run")
    scratch = next(iter(parents))
    if saved_request is not None:
        request = json.loads(saved_request.read_text(encoding="utf-8-sig"))
        if {key: str(Path(value).resolve()) for key, value in request["context"]["outputs"].items()} != wire_paths:
            raise ValueError("COMSOL finite saved request private outputs differ")
    members = (*TABLES.values(), RECEIPT)
    if any((directory / name).exists() or (directory / name).is_symlink() for name in members):
        raise FileExistsError("COMSOL finite typed tables are already present")
    with tempfile.TemporaryDirectory(prefix=".comsol-finite-", dir=scratch) as temporary:
        stage = Path(temporary)
        publish_rows(stage / TABLES["events"], EVENT_SCHEMA, _rows(wires["events"], _EVENTS))
        publish_rows(stage / TABLES["trajectories"], TRAJECTORY_SCHEMA, _rows(wires["trajectories"], _TRAJECTORIES))
        for key in ("primary_canonical", "control_canonical"):
            publish_state_wire(wires[key], stage / TABLES[key], solver="COMSOL")
        receipt = dict(schema_version=1, role="comsol_finite_transport_tables", format=FORMAT, wire_paths=wire_paths,
                       tables={key: file_record(stage / name, recorded_path=directory.resolve() / name)
                               for key, name in TABLES.items()})
        if saved_request is not None:
            receipt["saved_extraction_request"] = file_record(saved_request.resolve())
        (stage / RECEIPT).write_text(json.dumps(receipt, allow_nan=False) + "\n", encoding="utf-8")
        published = []
        try:
            for name in members:
                path = directory / name
                publish_new_file(stage / name, path)
                published.append(path)
        except Exception:
            for path in published:
                path.unlink()
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--saved-request", type=Path)
    for key in TABLES:
        parser.add_argument("--" + key.replace("_", "-"), type=Path, required=True)
    args = parser.parse_args()
    publish_finite_tables({key: getattr(args, key) for key in TABLES}, args.output, saved_request=args.saved_request)


if __name__ == "__main__":
    main()
