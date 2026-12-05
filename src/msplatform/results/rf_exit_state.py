"""Read the RF component's recorded particle-state table for exit diagnostics."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from msplatform.analysis.particles.rf_exit_state import ExitState, NoExitState
from msplatform.io.file_identity import file_sha256
from msplatform.io.rf_transport_observations import read_state_rows


NUMERIC_COLUMNS = (
    "axial_z_mm",
    "transverse_x_mm",
    "transverse_y_mm",
    "radial_position_mm",
    "divergence_angle_deg",
    "kinetic_energy_eV",
    "elapsed_time_us",
)
EVENT_PREFERENCE = (
    ("handoff", ("transmitted",)),
    ("rod_exit", ("alive", "transmitted")),
    ("terminal", ("transmitted",)),
)


def load_exit_state(path: Path, label: str, *, allow_no_exit: bool = False) -> ExitState | NoExitState:
    path = path.resolve()
    rows = read_state_rows(path)
    # This diagnostic API has long represented IDs as strings. Convert only
    # after exact int64 decode; never route through a float.
    for row in rows:
        row["particle_id"] = str(row["particle_id"])
    if not rows:
        raise ValueError(f"Canonical particle-state table is empty: {path}")
    required = {"particle_id", "event", "status", *NUMERIC_COLUMNS}
    missing = sorted(required.difference(rows[0]))
    if missing:
        raise ValueError(f"Canonical particle-state table is missing columns: {missing}")
    source_particle_ids = [
        row["particle_id"] for row in rows if row["event"] == "source"
    ]
    source_ids = set(source_particle_ids)
    if not source_ids:
        raise ValueError("Canonical particle-state table has no source rows.")
    if "" in source_ids or len(source_ids) != len(source_particle_ids):
        raise ValueError("Canonical particle-state source particle IDs are invalid.")
    selected: list[dict[str, str]] = []
    selected_event = ""
    selected_statuses: tuple[str, ...] = ()
    for event, statuses in EVENT_PREFERENCE:
        selected = [
            row for row in rows if row["event"] == event and row["status"] in statuses
        ]
        if selected:
            selected_event = event
            selected_statuses = tuple(sorted({row["status"] for row in selected}))
            break
    if not selected:
        if allow_no_exit:
            # Only this explicit single-run diagnostic can skip. Bad source data
            # or IDs must not be disguised as an absent scientific exit cohort.
            if any(not isinstance(value, str) or not value.strip() or value != value.strip()
                   for value in source_ids):
                raise ValueError("Canonical particle-state source particle IDs are invalid.")
            try:
                numeric_source_ids = [int(value) for value in source_particle_ids]
            except ValueError as error:
                raise ValueError("Canonical particle-state source particle IDs are invalid.") from error
            if min(numeric_source_ids) <= 0 or len(set(numeric_source_ids)) != len(numeric_source_ids):
                raise ValueError("Canonical particle-state source particle IDs are invalid.")
            source_rows = [row for row in rows if row["event"] == "source"]
            source_columns = (*NUMERIC_COLUMNS, "velocity_axial_m_s",
                              "velocity_x_m_s", "velocity_y_m_s", "time_us")
            missing_source = sorted(set(source_columns).difference(rows[0]))
            if missing_source:
                raise ValueError(f"Canonical source is missing columns: {missing_source}")
            for column in source_columns:
                source_values = np.asarray([float(row[column]) for row in source_rows], dtype=float)
                if not np.isfinite(source_values).all():
                    raise ValueError(f"Canonical source column contains NaN/Inf: {column}")
            unknown_ids = sorted({row["particle_id"] for row in rows} - source_ids)
            if unknown_ids:
                raise ValueError("Canonical particle-state IDs do not belong to the source: "
                                 + ", ".join(unknown_ids[:5]))
            return NoExitState(label, path, len(source_ids), tuple(sorted(source_ids)))
        raise ValueError("No supported transmitted exit-state rows were found.")
    selected_particle_ids = [row["particle_id"] for row in selected]
    if (
        "" in selected_particle_ids
        or len(set(selected_particle_ids)) != len(selected_particle_ids)
    ):
        raise ValueError("Selected exit-state particle IDs are invalid or duplicated.")
    unknown_particle_ids = sorted(set(selected_particle_ids) - source_ids)
    if unknown_particle_ids:
        raise ValueError(
            "Selected exit-state particle IDs do not belong to the source: "
            + ", ".join(unknown_particle_ids[:5])
        )
    values = {
        column: np.asarray([float(row[column]) for row in selected], dtype=float)
        for column in NUMERIC_COLUMNS
    }
    for column, value in values.items():
        if not np.isfinite(value).all():
            raise ValueError(f"Selected exit-state column contains NaN/Inf: {column}")
    return ExitState(
        label=label,
        source_path=path,
        source_sha256=file_sha256(path),
        event=selected_event,
        statuses=selected_statuses,
        source_particle_count=len(source_ids),
        source_particle_ids=tuple(sorted(source_ids)),
        selected_particle_ids=tuple(sorted(selected_particle_ids)),
        values=values,
    )
