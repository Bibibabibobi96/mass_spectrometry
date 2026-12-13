"""Typed IP lifecycle observations; historical CSV is an explicit read boundary.

This section/event product preserves its deployed engineering units and axis
mapping. It is not the neutral SI initial/terminal particle-data product.
"""
from __future__ import annotations

import csv
import json
import math
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.contracts.particle_events import PARTICLE_STATE_COLUMNS

FORMAT = "ip_event_parquet_v1"
UNITS = {name: ("us" if name.endswith("_us") else "mm" if name.endswith("_mm")
                     else "m/s" if name.startswith("velocity_") else "rad" if name.endswith("_rad")
                     else "deg" if name.endswith("_deg") else "eV" if name.endswith("_eV") else "1")
               for name in PARTICLE_STATE_COLUMNS}


def _schema(metadata):
    fields = [(name, pa.int64() if index == 0 else pa.string() if index < 4 else pa.float64())
              for index, name in enumerate(PARTICLE_STATE_COLUMNS)]
    return pa.schema(fields, metadata={b"msplatform": json.dumps(metadata, sort_keys=True).encode()})


def particle_state_path(run: Path) -> Path:
    """Resolve one declared active representation, or the exact historical name."""
    config = json.loads((run / "inputs/resolved_model.json").read_text(encoding="utf-8-sig"))
    if not isinstance(config, dict):
        raise ValueError("IP resolved model must be an object")
    declared = config.get("particle_state_format")
    parquet = run / "results/particle_state.parquet"
    legacy = run / "results/particle_state.csv"
    if declared not in (None, FORMAT):
        raise ValueError("unsupported IP particle state format")
    if parquet.exists() and legacy.exists():
        raise ValueError("ambiguous IP particle state representations")
    if parquet.exists() and declared != FORMAT:
        raise ValueError("IP Parquet product requires an explicit frozen format declaration")
    selected = parquet if declared == FORMAT else legacy
    if not selected.is_file():
        raise ValueError("missing declared IP particle state product")
    return selected


def _state_frame(config: dict) -> dict:
    transformed = "coordinate_transform" in config
    return dict(
        frame_id=config.get("coordinate_transform", {}).get("to_frame_id",
            config.get("baseline", {}).get("clock", {}).get("frame_id", "unestablished")),
        axes="axial=z,transverse_x=x,transverse_y=y" if transformed else "axial=x,transverse_x=z,transverse_y=y",
    )


def write_particle_state(run: Path, rows: list[dict], config: dict, *, output_directory: Path | None = None) -> Path:
    """Publish the complete section-event table, without a default CSV mirror."""
    if config.get("particle_state_format") != FORMAT:
        raise ValueError("IP Parquet writer requires an explicit frozen format declaration")
    output = run / "results" if output_directory is None else Path(output_directory)
    if (output / "particle_state.csv").exists():
        raise ValueError("refusing to overwrite historical IP particle state")
    metadata = dict(schema_version=1, role=FORMAT, columns=PARTICLE_STATE_COLUMNS,
        units=UNITS, frame=_state_frame(config),
        clock=dict(basis="instrument_absolute", unit="us", birth_basis="frozen_release_states"),
        species=config["source"]["species"],
        denominator=dict(basis="admitted_source_count", count=config["source"]["particle_count"],
                         mother_count=config.get("injected_source", {}).get("mother_particle_count"),
                         weight_basis="unweighted_functional_acceptance"))
    schema = _schema(metadata)
    if any(set(row) != set(PARTICLE_STATE_COLUMNS) for row in rows):
        raise ValueError("IP state columns differ")
    _validate_rows(rows)
    table = pa.Table.from_pylist(rows, schema=schema)
    output.mkdir(parents=True, exist_ok=True)
    path = output / "particle_state.parquet"
    pq.write_table(table, path)
    return path


def _validate_rows(rows):
    for row in rows:
        if (type(row["particle_id"]) not in (int, str)
                or any(not isinstance(row[name], str) for name in PARTICLE_STATE_COLUMNS[1:4])):
            raise ValueError("invalid IP particle identity/status")
        int(row["particle_id"])
        if any(not math.isfinite(float(row[name])) for name in PARTICLE_STATE_COLUMNS[4:]):
            raise ValueError("nonfinite IP particle state")


def read_particle_state(path: Path, *, config: dict | None = None) -> list[dict]:
    """Read typed events against their resolved model, or decode exact historical CSV."""
    if path.suffix == ".parquet":
        if not isinstance(config, dict):
            raise ValueError("IP Parquet read requires its frozen resolved model")
        table = pq.read_table(path)
        metadata = json.loads((table.schema.metadata or {}).get(b"msplatform", b"{}"))
        if (not isinstance(metadata, dict) or type(metadata.get("schema_version")) is not int
                or metadata.get("schema_version") != 1 or metadata.get("role") != FORMAT
                or metadata.get("columns") != PARTICLE_STATE_COLUMNS
                or metadata.get("units") != UNITS
                or not all(key in metadata for key in ("units", "frame", "clock", "species", "denominator"))
                or not table.schema.equals(_schema(metadata), check_metadata=True)):
            raise ValueError("invalid IP particle state schema")
        denominator = metadata["denominator"]
        if (any(not isinstance(metadata[key], dict) for key in ("clock", "frame", "species", "denominator"))):
            raise ValueError("invalid IP particle state scientific metadata types")
        if (metadata["clock"] != dict(basis="instrument_absolute", unit="us", birth_basis="frozen_release_states")
                or metadata["frame"].get("axes") not in {
                    "axial=z,transverse_x=x,transverse_y=y", "axial=x,transverse_x=z,transverse_y=y"}
                or not isinstance(metadata["frame"].get("frame_id"), str)
                or not isinstance(metadata["species"], dict)
                or denominator.get("basis") != "admitted_source_count"
                or denominator.get("weight_basis") != "unweighted_functional_acceptance"
                or type(denominator.get("count")) is not int or denominator["count"] < 0):
            raise ValueError("invalid IP particle state scientific metadata")
        if metadata["frame"] != _state_frame(config):
            raise ValueError("IP particle state frame differs from frozen resolved model")
        rows = table.to_pylist()
    elif path.suffix == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            if reader.fieldnames != PARTICLE_STATE_COLUMNS:
                raise ValueError("historical IP particle state columns differ")
            rows = list(reader)
    else:
        raise ValueError("unsupported IP particle state file")
    _validate_rows(rows)
    return rows


def project_event_rows(rows, config):
    """Decode section events to project mm, mm/us and absolute us in stored order.

    This is the existing IP diagnostic observation convention, not a second stored
    product. Original CSV decimal spelling cannot be recovered from binary64.
    """
    positions = ("transverse_x_mm", "transverse_y_mm", "axial_z_mm") if "coordinate_transform" in config else (
        "axial_z_mm", "transverse_y_mm", "transverse_x_mm")
    velocities = ("velocity_x_m_s", "velocity_y_m_s", "velocity_axial_m_s") if "coordinate_transform" in config else (
        "velocity_axial_m_s", "velocity_y_m_s", "velocity_x_m_s")
    for row in rows:
        yield dict(particle_id=int(row["particle_id"]), event=row["event"], reason=row["terminal_reason"],
                   t_us=float(row["time_us"]),
                   **dict(zip(("x_mm", "y_mm", "z_mm"), (float(row[key]) for key in positions))),
                   **dict(zip(("vx_mm_us", "vy_mm_us", "vz_mm_us"),
                              (float(row[key]) / 1000 for key in velocities))))
