"""One recorded native release authority for deterministic COMSOL interface/mass cases."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import pyarrow as pa

from msplatform.io.file_identity import file_sha256
from msplatform.io.scientific_parquet import iter_rows, publish_rows


FORMAT = "comsol_deterministic_release_mapping_parquet_v1"
_MAPPING_KEYS = frozenset({
    "release_files", "native_order", "source_ids", "release_group_count", "source_birth_s",
    "source_weights", "source_color", "source_initial_position_mm", "source_initial_velocity_m_s",
})
_AXES = ("x_mm", "y_mm", "z_mm", "vx_m_s", "vy_m_s", "vz_m_s")
_NUMERIC = ("birth_s", "weight", "color", *_AXES)
_SCHEMA = pa.schema([
    pa.field("source_id", pa.int64(), nullable=False),
    pa.field("native_ordinal", pa.int64(), nullable=False),
    pa.field("group_number", pa.int64(), nullable=False),
    *(pa.field(name, pa.float64(), nullable=name == "weight") for name in _NUMERIC),
], metadata={b"msplatform.table": FORMAT.encode("ascii")})


def _vector(value):
    return value if isinstance(value, list) else [value]


def _matrix(value):
    if not isinstance(value, list):
        raise ValueError("deterministic COMSOL release six-dimensional state differs")
    return [value] if len(value) == 3 and not isinstance(value[0], list) else value


def _group_path(number: int) -> str:
    return f"runtime/particle_{number:03d}.txt"


def _number(value, *, optional=False, nonnegative=False) -> float | None:
    if optional and value is None:
        return None
    if type(value) not in (int, float) or not math.isfinite(value) or (nonnegative and value < 0):
        raise ValueError("deterministic COMSOL release mapping numeric value differs")
    return float(value)


def _mapping_rows(mapping: dict):
    if not isinstance(mapping, dict) or set(mapping) != _MAPPING_KEYS | {"native_scope"} or mapping["native_scope"] != "complete_cohort":
        raise ValueError("deterministic COMSOL release mapping scope differs")
    ids, order, births, weights, colors = [_vector(mapping[key]) for key in
        ("source_ids", "native_order", "source_birth_s", "source_weights", "source_color")]
    xyz, velocity = [_matrix(mapping[key]) for key in ("source_initial_position_mm", "source_initial_velocity_m_s")]
    count = len(ids)
    if (not count or any(len(column) != count for column in (order, births, weights, colors, xyz, velocity))
            or any(type(value) is not int for value in (*ids, *order))
            or ids != list(range(1, count + 1))):
        raise ValueError("deterministic COMSOL release source cohort differs")
    groups: dict[float, list[int]] = {}
    for ordinal, birth in enumerate(births, 1):
        groups.setdefault(_number(birth, nonnegative=True), []).append(ordinal)
    inventory = mapping["release_files"]
    if (not isinstance(inventory, list) or type(mapping["release_group_count"]) is not int
            or len(inventory) != len(groups) or len(groups) != mapping["release_group_count"]
            or order != [row for cohort in groups.values() for row in cohort]):
        raise ValueError("deterministic COMSOL release permutation or group inventory differs")
    group_numbers = {}
    for group, (entry, (birth, rows)) in enumerate(zip(inventory, groups.items(), strict=True), 1):
        if (not isinstance(entry, dict) or set(entry) != {"relative_path", "source_rows", "birth_s"}
                or entry["relative_path"] != _group_path(group) or _number(entry["birth_s"]) != birth
                or any(type(row) is not int for row in _vector(entry["source_rows"]))
                or _vector(entry["source_rows"]) != rows):
            raise ValueError("deterministic COMSOL native release file binding differs")
        group_numbers.update((row, group) for row in rows)
    inverse = {row: native for native, row in enumerate(order, 1)}
    for index, row in enumerate(ids):
        if any(not isinstance(value, list) or len(value) != 3 for value in (xyz[index], velocity[index])):
            raise ValueError("deterministic COMSOL release six-dimensional state differs")
        numeric = (_number(births[index], nonnegative=True), _number(weights[index], optional=True, nonnegative=True),
                   _number(colors[index]), *(_number(value) for value in (*xyz[index], *velocity[index])))
        yield dict(source_id=row, native_ordinal=inverse[row], group_number=group_numbers[row],
                   **dict(zip(_NUMERIC, numeric, strict=True)))


def _read_wire(wire: Path) -> dict:
    return json.loads(wire.read_text(encoding="utf-8-sig"), parse_int=lambda s: -0.0 if s == "-0" else int(s))


def publish_wire(wire: Path, target: Path) -> None:
    publish_rows(target, _SCHEMA, _mapping_rows(_read_wire(wire)))


def read_mapping(path: Path, *, expected_sha256: str) -> dict:
    if not expected_sha256 or file_sha256(path).casefold() != expected_sha256.casefold():
        raise ValueError("deterministic COMSOL release mapping FileRecord differs")
    rows = list(iter_rows(path, _SCHEMA))
    # Preserve the physical source author order; the separate native order is
    # mapped using the distinct explicit ordinal witnessed by MATLAB.
    groups: dict[int, dict] = {}
    for row in rows:
        number = row["group_number"]
        entry = groups.setdefault(number, dict(relative_path=_group_path(number),
                                               source_rows=[], birth_s=row["birth_s"]))
        if entry["birth_s"] != row["birth_s"]:
            raise ValueError("deterministic COMSOL release group birth differs")
        entry["source_rows"].append(row["source_id"])
    document = dict(
        native_scope="complete_cohort", release_group_count=len(groups), release_files=[groups[g] for g in sorted(groups)],
        source_ids=[row["source_id"] for row in rows],
        native_order=[row["source_id"] for row in sorted(rows, key=lambda row: row["native_ordinal"])],
        source_birth_s=[row["birth_s"] for row in rows], source_weights=[row["weight"] for row in rows],
        source_color=[row["color"] for row in rows],
        source_initial_position_mm=[[row[key] for key in _AXES[:3]] for row in rows],
        source_initial_velocity_m_s=[[row[key] for key in _AXES[3:]] for row in rows],
    )
    if list(_mapping_rows(document)) != rows:
        raise ValueError("deterministic COMSOL release table order or group identity differs")
    return document


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="action", required=True)
    publish = modes.add_parser("publish")
    publish.add_argument("--wire", type=Path, required=True)
    project = modes.add_parser("project")
    project.add_argument("--mapping", type=Path, required=True)
    project.add_argument("--expected-sha256", required=True)
    for command in (publish, project):
        command.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.action == "publish":
        publish_wire(args.wire, args.output)
    else:
        document = read_mapping(args.mapping, expected_sha256=args.expected_sha256)
        with args.output.open("x", encoding="utf-8") as handle:
            json.dump(document, handle, allow_nan=False)


if __name__ == "__main__":
    main()
