"""Read immutable MR bunch receipt files and project frozen source lineage."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Mapping

import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.io.file_identity import file_sha256


_STATE_COLUMNS = (
    "particle_id", "tob_us", "mass_th", "charge_e", "kinetic_energy_ev",
    "x_mm", "y_mm", "z_mm", "direction_x", "direction_y", "direction_z",
)


def bunch_source_state_schema() -> pa.Schema:
    """Canonical codec for the ordered MR bunch source state table."""
    return pa.schema(
        [
            pa.field(name, pa.int64() if name in {"particle_id", "charge_e"} else pa.float64(), nullable=False)
            for name in _STATE_COLUMNS
        ],
        metadata={b"role": b"mrtof_bunch_source_states", b"units": b"us,Th,e,eV,mm"},
    )


def read_bunch_source_state_table(path: Path) -> list[dict[str, Any]]:
    """Read the typed current-state payload without legacy CSV fallback."""
    if path.suffix != ".parquet":
        raise ModelContractError("current bunch source state table must be Parquet")
    try:
        table = pq.ParquetFile(path).read()
    except (OSError, ValueError) as error:
        raise ModelContractError("bunch source state table is unreadable") from error
    if not table.schema.equals(bunch_source_state_schema(), check_metadata=True):
        raise ModelContractError("bunch source state table has the wrong schema")
    if any(column.null_count for column in table.columns):
        raise ModelContractError("bunch source state table contains null source values")
    rows = table.to_pylist()
    ids = [row["particle_id"] for row in rows]
    if len(set(ids)) != len(ids) or any(particle_id < 1 for particle_id in ids):
        raise ModelContractError("bunch source state table has duplicate or invalid particle IDs")
    return rows


def read_source_object(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ModelContractError(f"{label} is unreadable") from error
    if not isinstance(value, dict):
        raise ModelContractError(f"{label} must be an object")
    return value


def read_bunch_source_receipt(receipt_path: Path) -> Any:
    """Read the exact receipt; scientific admission is owned by its caller."""
    try:
        return json.loads(receipt_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ModelContractError("bunch source receipt is unreadable") from error


def read_bunch_source_payload_rows(receipt: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Verify all declared source files and read typed rows in their original order."""
    for key in ("state_table", "fly2"):
        record = receipt.get(key)
        if not isinstance(record, dict) or not isinstance(record.get("path"), str):
            raise ModelContractError(f"bunch source {key} binding is incomplete")
        path = Path(record["path"])
        if (
            not path.is_file()
            or path.stat().st_size != record.get("bytes")
            or file_sha256(path).lower() != str(record.get("sha256", "")).lower()
        ):
            raise ModelContractError(f"bunch source {key} identity changed")
    for key in ("definition", "geometry_contract", "accelerator_provider_receipt"):
        record = receipt.get(key)
        if record is None:
            continue
        if not isinstance(record, dict) or not isinstance(record.get("path"), str):
            raise ModelContractError(f"bunch source {key} binding is incomplete")
        path = Path(record["path"])
        if (
            not path.is_file()
            or path.stat().st_size != record.get("bytes")
            or file_sha256(path).lower() != str(record.get("sha256", "")).lower()
        ):
            raise ModelContractError(f"bunch source {key} identity changed")
    state_table_path = Path(receipt["state_table"]["path"])
    return read_bunch_source_state_table(state_table_path)


def source_cohort_identity(receipt: Mapping[str, Any]) -> dict[str, Any]:
    """Project the immutable source fields used by pilot and fixed-time flights."""
    keys = (
        "source_profile_id", "frame_id", "cohort_role", "sampling_method", "particle_count",
        "mother_particle_count", "prefix_rule", "clock_basis",
        "expected_particle_ids_sha256", "particle_states_sha256",
    )
    if any(key not in receipt for key in keys):
        raise ModelContractError("bunch source receipt lacks cohort identity")
    return {
        **{key: receipt[key] for key in keys},
        **{key: receipt[key] for key in ("release_energy_distribution", "latent_mother_sequence") if key in receipt},
    }


def read_frozen_source_interval(*, receipt: Mapping[str, Any], particle_id_min: int, particle_id_max: int) -> tuple[list[int], list[dict[str, Any]]]:
    """Select unchanged ordered births by their original global IDs."""
    count = int(receipt["particle_count"])
    if not 1 <= particle_id_min <= particle_id_max <= count:
        raise ValueError("source particle interval is outside the frozen cohort")
    rows = read_bunch_source_payload_rows(receipt)
    selected = rows[particle_id_min - 1:particle_id_max]
    particle_ids = list(range(particle_id_min, particle_id_max + 1))
    if [int(row["particle_id"]) for row in selected] != particle_ids:
        raise ValueError("source selection is not one contiguous global-ID interval")
    states = [{
        "tob_us": float(row["tob_us"]),
        "mass_th": float(row["mass_th"]),
        "charge_e": int(row["charge_e"]),
        "kinetic_energy_ev": float(row["kinetic_energy_ev"]),
        "position_workbench_mm": [float(row[key]) for key in ("x_mm", "y_mm", "z_mm")],
        "direction_workbench": [
            float(row[key]) for key in ("direction_x", "direction_y", "direction_z")
        ],
    } for row in selected]
    return particle_ids, states


def frozen_source_interval_identity(*, receipt: Mapping[str, Any], receipt_path: Path, particle_ids: list[int], states: list[dict[str, Any]], selected_fly2_sha256: str) -> dict[str, Any]:
    """Bind a frozen view to its parent receipt and byte-exact selected source."""
    count = int(receipt["particle_count"])
    particle_id_min, particle_id_max = particle_ids[0], particle_ids[-1]
    ids_payload = json.dumps(particle_ids, separators=(",", ":")).encode("utf-8")
    state_payload = json.dumps(states, sort_keys=True, separators=(",", ":")).encode("utf-8")
    parent_identity = source_cohort_identity(receipt)
    cohort_identity = {
        **parent_identity,
        "particle_count": len(states),
        "expected_particle_ids_sha256": hashlib.sha256(ids_payload).hexdigest(),
        "particle_states_sha256": hashlib.sha256(state_payload).hexdigest(),
        "selection": {
            "role": "contiguous_frozen_source_diagnostic_selection",
            "particle_id_min": particle_id_min,
            "particle_id_max": particle_id_max,
            "parent_particle_count": count,
            "parent_particle_states_sha256": parent_identity["particle_states_sha256"],
            "source_receipt_sha256": file_sha256(receipt_path).lower(),
        },
    }
    cohort_identity["selection"].update({
        "expected_particle_ids_sha256": cohort_identity["expected_particle_ids_sha256"],
        "particle_states_sha256": cohort_identity["particle_states_sha256"],
        "fly2_sha256": selected_fly2_sha256,
    })
    return cohort_identity
