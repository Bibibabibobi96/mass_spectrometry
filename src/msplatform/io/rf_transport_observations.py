"""Lossless typed RF state rows shared by the SIMION and COMSOL integrations."""
from __future__ import annotations

import argparse
import csv
from collections.abc import Iterator
import math
from pathlib import Path
from tempfile import TemporaryDirectory

from msplatform.io.file_identity import publish_new_file

import pyarrow as pa

from msplatform.io.manifest_records import record_path, verify_record
from msplatform.io.scientific_csv import iter_csv_rows, parse_positive_int64
from msplatform.io.scientific_parquet import iter_rows, publish_rows


_STATE_LABELS = ("event", "status", "terminal_reason")
_STATE_VALUES = (
    "time_us", "elapsed_time_us", "rf_phase_rad", "axial_z_mm", "transverse_x_mm",
    "transverse_y_mm", "velocity_axial_m_s", "velocity_x_m_s", "velocity_y_m_s",
    "kinetic_energy_eV", "radial_position_mm", "divergence_angle_deg", "max_rod_radius_mm",
)
_ACCEPTANCE = ("acceptance_status", "acceptance_reason")
_SIMION_WIRE = ("particle_id", *_STATE_LABELS, *_STATE_VALUES)
_STATE_COLUMNS = (*_SIMION_WIRE, *_ACCEPTANCE)
STATE_SCHEMA = pa.schema(
    [pa.field("particle_id", pa.int64(), nullable=False)]
    + [pa.field(name, pa.string(), nullable=False) for name in _STATE_LABELS]
    + [pa.field(name, pa.float64(), nullable=False) for name in _STATE_VALUES]
    + [pa.field(name, pa.string()) for name in _ACCEPTANCE],
    metadata={b"msplatform": b"rf_transport_state_v1", b"row_order": b"native"},
)



TRANSPORT_TABLE_FORMAT = "rf_transport_parquet_v1"


def uses_canonical_transport_tables(config: dict) -> bool:
    """Pick a recorded format, never select by which result happens to exist."""
    parameters = config.get("parameters", {})
    if not isinstance(parameters, dict):
        raise ValueError("RF transport parameters are not an object")
    if "transport_table_format" not in parameters:
        return False
    if parameters["transport_table_format"] != TRANSPORT_TABLE_FORMAT:
        raise ValueError("unknown RF transport table format")
    return True



def prepared_state_name(config: dict) -> str:
    """Prepared state moves only by its explicit versioned writer contract."""
    return "particle_state.parquet" if uses_canonical_transport_tables(config) else "particle_state.csv"


def verified_state_product(manifest: dict, run: Path, filename: str) -> Path:
    """Select one exact, authenticated current output within the result directory."""
    if Path(filename).name != filename or not filename.endswith(".parquet"):
        raise ValueError("invalid canonical RF state name")
    expected = run.resolve() / "results" / filename
    matches = [
        record for record in manifest.get("outputs", [])
        if Path(record["path"]).name == filename
    ]
    if len(matches) != 1 or record_path(matches[0], base_dir=run) != expected:
        raise ValueError(f"RF output must declare exactly {filename} in its result directory")
    verify_record("RF canonical state", matches[0], base_dir=run)
    return expected

def _require_state(row: dict) -> dict:
    if set(row) != set(_STATE_COLUMNS):
        raise ValueError("unexpected RF state columns")
    identity = row["particle_id"]
    acceptance = tuple(row[name] for name in _ACCEPTANCE)
    if (type(identity) is not int or not 1 <= identity <= 2**63 - 1
            or any(not isinstance(row[name], str) or not row[name] for name in _STATE_LABELS)
            or any(type(row[name]) is not float or math.isinf(row[name]) for name in _STATE_VALUES)
            or (acceptance != (None, None)
                and any(not isinstance(value, str) or not value for value in acceptance))):
        raise ValueError("invalid RF state values")
    return row


def publish_state_wire(wire: Path, target: Path, *, solver: str, prepared_count: int | None = None) -> None:
    """Convert closed private CSV; the only current persisted state is Parquet.

    SIMION does not record COMSOL's acceptance labels: both are null, not
    fake 'none' decisions. Non-finite SIMION scalars are rejected. COMSOL NaN
    observations remain NaN; physical qualification is the caller's duty.
    """
    prepared = prepared_count is not None
    if prepared and (solver != "COMSOL" or type(prepared_count) is not int or prepared_count <= 0):
        raise ValueError("COMSOL prepared state requires its positive frozen cohort size")
    header = {"SIMION": _SIMION_WIRE, "COMSOL": _STATE_COLUMNS}[solver]

    def rows():
        seen: dict[int, set[str]] = {}
        for raw in iter_csv_rows(wire, header, exact_header=header):
            values = {name: float(raw[name]) for name in _STATE_VALUES}
            if solver == "SIMION" and not all(math.isfinite(value) for value in values.values()):
                raise ValueError("nonfinite SIMION state")
            acceptance = ({name: raw[name] for name in _ACCEPTANCE} if solver == "COMSOL"
                          else dict.fromkeys(_ACCEPTANCE))
            identity = parse_positive_int64(raw["particle_id"], error_message="invalid RF particle ID")
            if prepared:
                event = raw["event"]
                if identity > prepared_count or event not in {"source", "rod_exit", "handoff", "terminal"}:
                    raise ValueError("COMSOL prepared state lies outside the declared cohort or event contract")
                decision = tuple(acceptance.values())
                if event == "terminal":
                    status, reason = decision
                    if ((status == "accepted") != (raw["status"] == "transmitted")
                            or not ((status in {"accepted", "unresolved"} and reason == "none")
                                    or (status == "rejected" and reason in {"backward_escape", "radial_escape"}))):
                        raise ValueError("COMSOL prepared terminal acceptance evidence is invalid")
                elif decision == ("", ""):
                    acceptance = dict.fromkeys(_ACCEPTANCE)
                else:
                    raise ValueError("COMSOL prepared acceptance evidence requires a terminal event")
                events = seen.setdefault(identity, set())
                if event in events:
                    raise ValueError("COMSOL prepared state repeats a particle event")
                events.add(event)
            yield _require_state({
                "particle_id": identity,
                **{name: raw[name] for name in _STATE_LABELS},
                **values,
                **acceptance,
            })

        if prepared and (len(seen) != prepared_count or any(not {"source", "terminal"} <= events for events in seen.values())):
            raise ValueError("COMSOL prepared state lacks a complete source/terminal cohort")

    if prepared:
        if wire.resolve().parent.is_relative_to(target.resolve().parent):
            raise ValueError("COMSOL prepared wire must not be in the published result directory")
        # A stopped vendor wire and the atomic publication stage share private
        # invocation work; no partial Parquet may leak into a failed run.
        with TemporaryDirectory(prefix=".prepared-state-", dir=wire.resolve().parent) as temporary:
            stage = Path(temporary) / "state.parquet"
            publish_rows(stage, STATE_SCHEMA, rows())
            publish_new_file(stage, target)
    else:
        publish_rows(target, STATE_SCHEMA, rows())


def read_states(path: Path) -> Iterator[dict]:
    for row in iter_rows(path, STATE_SCHEMA):
        yield _require_state(row)


def read_state_rows(path: Path) -> list[dict]:
    """Decode an explicitly selected state asset, including recorded CSV only."""
    if path.suffix == ".parquet":
        return list(read_states(path))
    if path.suffix != ".csv":
        raise ValueError(f"unknown RF state suffix: {path}")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("table", choices=("state",))
    parser.add_argument("--solver", required=True, choices=("SIMION", "COMSOL"))
    parser.add_argument("--wire", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--prepared-count", type=int)
    args = parser.parse_args()
    publish_state_wire(args.wire, args.output, solver=args.solver, prepared_count=args.prepared_count)


if __name__ == "__main__":
    main()
