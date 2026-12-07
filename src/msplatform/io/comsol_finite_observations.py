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


RELEASE_MAPPING_FORMAT = "comsol_finite_release_mapping_parquet_v1"
_MAPPING_KEYS = ("native_order", "source_ids", "source_birth_s", "source_weight")
_MAPPING_SCHEMA = pa.schema([
    pa.field("native_order", pa.int64(), nullable=False),
    pa.field("source_ids", pa.int64(), nullable=False),
    pa.field("source_birth_s", pa.float64(), nullable=False),
    pa.field("source_weight", pa.float64(), nullable=True),
], metadata={b"msplatform.table": RELEASE_MAPPING_FORMAT.encode("ascii")})


def _mapping_rows(mapping: dict):
    if (set(mapping) != {*_MAPPING_KEYS, "native_scope", "release_group_count"}
            or mapping["native_scope"] != "complete_cohort"):
        raise ValueError("COMSOL finite mapping scope differs")
    values = [value if isinstance(value, list) else [value] for value in (mapping[name] for name in _MAPPING_KEYS)]
    groups = mapping["release_group_count"]
    n = len(values[0])
    if not n or any(len(column) != n for column in values):
        raise ValueError("COMSOL finite mapping columns differ")
    order, ids, births, weights = values
    if (any(type(value) is not int or value <= 0 or value > 2**53 for value in (*order, *ids))
            or set(order) != set(range(1, n + 1)) or len(set(ids)) != n):
        raise ValueError("COMSOL finite mapping permutation or source IDs differ")
    for value in births:
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError("COMSOL finite mapping birth clock differs")
    for value in weights:
        if value is not None and (type(value) not in (int, float) or not math.isfinite(value) or value < 0):
            raise ValueError("COMSOL finite mapping source weight differs")
    by_birth: dict[float, list[int]] = {}
    for ordinal, birth in enumerate(births, 1):
        by_birth.setdefault(birth, []).append(ordinal)
    if type(groups) is not int or groups != len(by_birth):
        raise ValueError("COMSOL finite mapping birth group count differs")
    if order != [ordinal for cohort in by_birth.values() for ordinal in cohort]:
        raise ValueError("COMSOL finite mapping differs from the observed release group order")
    return (dict(zip(_MAPPING_KEYS, row, strict=True)) for row in zip(*values, strict=True))


def publish_release_mapping_wire(wire: Path, target: Path) -> None:
    mapping = json.loads(wire.read_text(encoding="utf-8-sig"),
                         parse_int=lambda token: -0.0 if token == "-0" else int(token))
    publish_rows(target, _MAPPING_SCHEMA, _mapping_rows(mapping))


def read_release_mapping(path: Path) -> dict:
    rows = list(iter_rows(path, _MAPPING_SCHEMA))
    mapping = {name: [row[name] for row in rows] for name in _MAPPING_KEYS}
    mapping.update(native_scope="complete_cohort", release_group_count=len(set(mapping["source_birth_s"])))
    _mapping_rows(mapping)
    return mapping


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
