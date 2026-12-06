"""Canonical full cohort from one stopped COMSOL saved-solution detector export."""

import csv
from collections import Counter
import math
import json
from pathlib import Path

import pandas as pd
import pyarrow as pa

from msplatform.io.scientific_parquet import iter_rows, publish_rows
from msplatform.results.single_reflection_particle_table import validated_particle_ids

KIND = "oa_saved_detector_cohort_v1"
_FLOAT_COLUMNS = ("TofUs", "XMm", "YMm", "DetectorRadiusMm", "X0Mm", "Y0Mm", "Z0Mm")
_SCHEMA = pa.schema([
    pa.field("Ion", pa.int64(), nullable=False),
    *(pa.field(name, pa.float64()) for name in _FLOAT_COLUMNS[:3]),
    pa.field("Hit", pa.bool_(), nullable=False),
    pa.field("Status", pa.string()), pa.field("Event", pa.string()),
    *(pa.field(name, pa.float64()) for name in _FLOAT_COLUMNS[3:]),
], metadata={
    b"kind": KIND.encode(), b"population": b"all_original_mother_rows_in_native_order",
    b"units": b'{"TofUs":"us","XMm":"mm","YMm":"mm","DetectorRadiusMm":"mm","X0Mm":"mm","Y0Mm":"mm","Z0Mm":"mm"}',
})


def _validate_rows(rows):
    if (len(rows) != 100 or any(type(row["Ion"]) is not int or type(row["Hit"]) is not bool for row in rows)
            or Counter(row["Ion"] for row in rows) != Counter(range(1, 101))):
        raise ValueError("cold detector export must contain exactly the 100 original particles")
    for row in rows:
        if any(row[key] is not None and not math.isfinite(row[key]) for key in _FLOAT_COLUMNS):
            raise ValueError("cold detector export contains a nonfinite recorded value")
        if row["Hit"] and (row["TofUs"] is None or row["TofUs"] <= 0
                or row["XMm"] is None or row["YMm"] is None):
            raise ValueError("recorded hit lacks a positive detector time or position")
    return rows


def write_detector_cohort(wire: Path, destination: Path) -> None:
    """Convert exact LiveLink columns; preserve row order and absent values."""
    with wire.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream)
        if next(reader, []) != _SCHEMA.names:
            raise ValueError("unexpected detector exchange columns")
        records = list(reader)
    if any(len(row) != len(_SCHEMA.names) for row in records):
        raise ValueError("unexpected detector exchange row width")
    # Match the established CSV numeric parser used by detector analysis, so
    # the scientific calculation does not change just because custody does.
    source = pd.read_csv(wire, dtype={"Ion": "string", "Status": "string", "Event": "string"})
    if len(source) != len(records):
        raise ValueError("detector exchange row count differs")
    ids = validated_particle_ids(source["Ion"], "Cold detector export").tolist()
    rows = []
    for index, record in enumerate(records):
        row = dict(zip(_SCHEMA.names, record, strict=True))
        hit = row["Hit"].strip().lower()
        if hit not in {"0", "1", "false", "true"}:
            raise ValueError("cold detector export requires an explicit hit flag")
        row.update(Ion=ids[index], Hit=hit in {"1", "true"},
                   Status=row["Status"] or None, Event=row["Event"] or None)
        for column in _FLOAT_COLUMNS:
            lexical = row[column].strip()
            if lexical.lower() in {"", "nan", "+nan", "-nan"}:
                row[column] = None
                continue
            row[column] = float(source[column].iloc[index])
        rows.append(row)
    publish_rows(destination, _SCHEMA, _validate_rows(rows))


def read_detector_cohort(path: Path) -> pd.DataFrame:
    """Load the entire exact typed cohort before any selected-hit filtering."""
    rows = _validate_rows(list(iter_rows(path, _SCHEMA)))
    return pd.DataFrame.from_records(rows, columns=_SCHEMA.names)


_CURRENT_REQUEST_ROLE = "oa_saved_detector_cohort_analysis_request"


def write_detector_handoff(wire: Path, wire_request: Path, events: Path, request: Path) -> None:
    """Replace the MATLAB-only handoff with the current path-free lineage plus typed events."""
    from msplatform.io.manifest_records import file_record, verify_record
    from msplatform.results.historical_comsol_request import load_request

    native = load_request(wire_request)
    if Path(native["raw_events_csv"]).resolve(strict=True) != wire.resolve(strict=True):
        raise ValueError("COMSOL wire request must bind its own events")
    if type(native["nominal_mass_Da"]) not in (int, float) or not math.isfinite(native["nominal_mass_Da"]):
        raise ValueError("COMSOL detector nominal mass must be finite")
    if not isinstance(native["label"], str) or not native["label"].strip():
        raise ValueError("COMSOL detector label must be present")
    if native["event_extraction"] != "solver_native_detector_crossing_or_freeze":
        raise ValueError("COMSOL detector exchange declares a different event authority")
    wire_identity = file_record(wire)
    request_identity = file_record(wire_request)
    write_detector_cohort(wire, events)
    verify_record("cold detector observations wire", wire_identity)
    verify_record("cold detector request wire", request_identity)
    payload = dict(
        schema_version=1, role=_CURRENT_REQUEST_ROLE, solver="COMSOL", label=native["label"],
        nominal_mass_Da=native["nominal_mass_Da"], event_extraction=native["event_extraction"],
        aggregate_metrics_owner="python_reference_analysis",
        events=file_record(events, recorded_path=Path(events.name)),
        transfer_fingerprints={
            "events": {key: wire_identity[key] for key in ("bytes", "sha256")},
            "request": {key: request_identity[key] for key in ("bytes", "sha256")},
        },
    )
    with request.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(payload, allow_nan=False) + "\n")


def read_detector_handoff(events: Path, request: Path) -> tuple[pd.DataFrame, dict]:
    """Bind the exact adjacent typed table without reopening private vendor wires."""
    from msplatform.io.manifest_records import validate_file_record, verify_record
    from msplatform.io.strict_json import load_json_object

    document = load_json_object(request)
    required = {"schema_version", "role", "solver", "label", "nominal_mass_Da", "event_extraction",
                "aggregate_metrics_owner", "events", "transfer_fingerprints"}
    mass = document.get("nominal_mass_Da")
    if (set(document) != required or type(document["schema_version"]) is not int or document["schema_version"] != 1
            or document["role"] != _CURRENT_REQUEST_ROLE or document["solver"] != "COMSOL"
            or document["event_extraction"] != "solver_native_detector_crossing_or_freeze"
            or document["aggregate_metrics_owner"] != "python_reference_analysis"
            or not isinstance(document["label"], str) or not document["label"].strip()
            or type(mass) not in (int, float) or not math.isfinite(mass) or mass <= 0):
        raise ValueError("unsupported current detector cohort analysis request")
    record = validate_file_record(document["events"], "current detector cohort")
    if (record["path"] != events.name or events.parent.resolve() != request.parent.resolve()
            or events.suffix != ".parquet"):
        raise ValueError("current detector request must bind its adjacent typed table")
    verify_record("current detector cohort", dict(record, path=str(events)))
    fingerprints = document["transfer_fingerprints"]
    if not isinstance(fingerprints, dict) or set(fingerprints) != {"events", "request"}:
        raise ValueError("current detector transfer fingerprints differ")
    for value in fingerprints.values():
        if not isinstance(value, dict) or set(value) != {"bytes", "sha256"}:
            raise ValueError("current detector transfer identity contains unexpected fields")
        validate_file_record(dict(value, exists=True, path="consumed-native-wire"), "consumed detector wire")
    return read_detector_cohort(events), document
