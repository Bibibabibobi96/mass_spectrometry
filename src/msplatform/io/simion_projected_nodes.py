"""Canonical SIMION projected-node evidence and its private Lua exchange format."""
from __future__ import annotations

from collections.abc import Iterable, Iterator
from pathlib import Path
import re
import tempfile

import pyarrow as pa

from msplatform.io.file_identity import publish_new_file
from msplatform.io.scientific_parquet import iter_rows, publish_rows


COLUMNS = ("x_gu", "y_gu", "z_gu", "sheet_native_id", "actual_native_id", "is_extra_projected_node")
SCHEMA = pa.schema(
    [pa.field(name, pa.int64(), nullable=False) for name in COLUMNS[:5]]
    + [pa.field(COLUMNS[5], pa.bool_(), nullable=False)],
    metadata={b"msplatform": b"simion_projected_nodes_v1;coordinates=gu;native_ids=integer"},
)
_HEADER = ",".join(COLUMNS)
_WIRE_ROW = re.compile(r"([0-9]+),([0-9]+),([0-9]+),([0-9]+),([0-9]+),(true|false)")


def _require_rows(rows: Iterable[dict]) -> Iterator[dict]:
    seen = set()
    for row in rows:
        if set(row) != set(COLUMNS):
            raise ValueError("projected-node columns differ")
        indices = tuple(row[name] for name in COLUMNS[:5])
        if any(type(value) is not int or not (int(index >= 3) <= value < 2**63)
               for index, value in enumerate(indices)):
            raise ValueError("projected-node coordinates and IDs require nonnegative int64 indices and positive IDs")
        if type(row[COLUMNS[5]]) is not bool:
            raise ValueError("projected-node flag must be Boolean")
        point = indices[:3]
        if point in seen:
            raise ValueError("duplicate projected-node coordinate")
        seen.add(point)
        yield row
    if not seen:
        raise ValueError("projected-node witness requires observed rows")


def _wire_rows(wire: Path) -> Iterator[dict]:
    with Path(wire).open(encoding="ascii", newline="") as stream:
        if stream.readline() != _HEADER + "\n":
            raise ValueError("projected-node wire header differs")
        for line in stream:
            match = _WIRE_ROW.fullmatch(line.removesuffix("\n"))
            if match is None:
                raise ValueError("projected-node wire requires six typed fields")
            values = (*map(int, match.groups()[:5]), match[6] == "true")
            yield dict(zip(COLUMNS, values, strict=True))


def read_projected_nodes(path: Path) -> Iterator[dict]:
    """Read the typed formal witness in original order; no legacy format dispatch."""
    yield from _require_rows(iter_rows(path, SCHEMA))


def publish_projected_nodes_wire(wire: Path, target: Path) -> None:
    """Publish a stopped native Lua wire as the sole formal scientific table."""
    publish_rows(target, SCHEMA, _require_rows(_wire_rows(wire)))


def write_projected_nodes_wire(path: Path, rows: Iterable[dict]) -> None:
    """Emit the exact private Lua wire without replacing an existing file."""
    path = Path(path)
    with tempfile.NamedTemporaryFile(mode="w", encoding="ascii", newline="\n", dir=path.parent,
                                     prefix=".projected-nodes-", suffix=".partial", delete=False) as stream:
        temporary = Path(stream.name)
    try:
        with temporary.open("w", encoding="ascii", newline="\n") as stream:
            stream.write(_HEADER + "\n")
            for row in _require_rows(rows):
                fields = [str(row[name]) for name in COLUMNS[:5]]
                stream.write(",".join([*fields, "true" if row[COLUMNS[5]] else "false"]) + "\n")
        publish_new_file(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
