"""Read explicit recorded RF trajectory and diagnostic-design FileRecords only."""
from __future__ import annotations

import csv
from pathlib import Path
import numpy as np
from msplatform.io.file_identity import FileIdentityGuard
from msplatform.io.manifest_records import record_path, validate_file_record, verify_record
from msplatform.io.strict_json import load_json_object


def _decode_tracks(path: Path) -> dict[int, dict[str, np.ndarray]]:
    """Read finite, unambiguous forward tracks in their recorded sample order."""
    grouped: dict[int, list[dict[str, str]]] = {}
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        required = {"particle_id", "axial_z_mm", "time_us", "transverse_x_mm", "transverse_y_mm"}
        if not reader.fieldnames or not required <= set(reader.fieldnames) or len(set(reader.fieldnames)) != len(reader.fieldnames):
            raise ValueError(f"{path} requires unique trajectory columns: {sorted(required)}")
        for row in reader:
            particle_id = int(row["particle_id"])
            if particle_id <= 0:
                raise ValueError(f"{path} requires positive original integer particle IDs")
            grouped.setdefault(particle_id, []).append(row)
    if not grouped:
        raise ValueError(f"{path} contains no observed trajectories")
    tracks: dict[int, dict[str, np.ndarray]] = {}
    for particle_id, rows in grouped.items():
        track = {
            key: np.array([float(row[column]) for row in rows])
            for key, column in (("z", "axial_z_mm"), ("time", "time_us"),
                                ("x", "transverse_x_mm"), ("y", "transverse_y_mm"))
        }
        if len(rows) < 2 or any(not np.all(np.isfinite(values)) for values in track.values()):
            raise ValueError(f"{path} particle {particle_id} requires at least two finite samples")
        if np.any(np.diff(track["z"]) <= 0) or np.any(np.diff(track["time"]) <= 0):
            raise ValueError(f"{path} particle {particle_id} has ambiguous or non-forward recorded samples")
        tracks[particle_id] = track
    return tracks


def _verify_source(name: str, record: dict, guard: FileIdentityGuard | None) -> Path:
    record = validate_file_record(record, name)
    path = record_path(record)
    if guard is None:
        verify_record(name, record)
    else:
        guard.assert_matches(path, expected_bytes=record["bytes"], expected_sha256=record["sha256"])
    return path


def read_tracks(record: dict, *, guard: FileIdentityGuard | None = None) -> dict:
    return _decode_tracks(_verify_source("recorded RF trajectory", record, guard))


def read_diagnostic_design(resolved_record: dict, interface_record: dict, *,
                           guards: tuple[FileIdentityGuard | None, FileIdentityGuard | None] = (None, None)) -> tuple[dict, dict]:
    return (load_json_object(_verify_source("diagnostic resolved design", resolved_record, guards[0])),
            load_json_object(_verify_source("diagnostic interface", interface_record, guards[1])))
