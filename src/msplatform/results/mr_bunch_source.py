"""Read immutable MR bunch receipt files and project frozen source lineage."""
from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
from typing import Any, Mapping

from msplatform.contracts.machine_contracts import CandidateContractError
from msplatform.io.file_identity import file_sha256


def read_source_object(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise CandidateContractError(f"{label} is unreadable") from error
    if not isinstance(value, dict):
        raise CandidateContractError(f"{label} must be an object")
    return value


def read_bunch_source_receipt(receipt_path: Path) -> Any:
    """Read the exact receipt; scientific admission is owned by its caller."""
    try:
        return json.loads(receipt_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise CandidateContractError("bunch source receipt is unreadable") from error


def read_bunch_source_payload_rows(receipt: Mapping[str, Any]) -> list[dict[str, str]]:
    """Verify all declared source files and read CSV rows in their original order."""
    for key in ("state_table", "fly2"):
        record = receipt.get(key)
        if not isinstance(record, dict) or not isinstance(record.get("path"), str):
            raise CandidateContractError(f"bunch source {key} binding is incomplete")
        path = Path(record["path"])
        if (
            not path.is_file()
            or path.stat().st_size != record.get("bytes")
            or file_sha256(path).lower() != str(record.get("sha256", "")).lower()
        ):
            raise CandidateContractError(f"bunch source {key} identity changed")
    for key in ("definition", "geometry_contract", "accelerator_provider_receipt"):
        record = receipt.get(key)
        if record is None:
            continue
        if not isinstance(record, dict) or not isinstance(record.get("path"), str):
            raise CandidateContractError(f"bunch source {key} binding is incomplete")
        path = Path(record["path"])
        if (
            not path.is_file()
            or path.stat().st_size != record.get("bytes")
            or file_sha256(path).lower() != str(record.get("sha256", "")).lower()
        ):
            raise CandidateContractError(f"bunch source {key} identity changed")
    state_table_path = Path(receipt["state_table"]["path"])
    with state_table_path.open("r", encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    return rows


def source_cohort_identity(receipt: Mapping[str, Any]) -> dict[str, Any]:
    """Project the immutable source fields used by pilot and fixed-time flights."""
    keys = (
        "source_profile_id", "frame_id", "cohort_role", "sampling_method", "particle_count",
        "mother_particle_count", "prefix_rule", "clock_basis",
        "expected_particle_ids_sha256", "particle_states_sha256",
    )
    if any(key not in receipt for key in keys):
        raise CandidateContractError("bunch source receipt lacks cohort identity")
    return {
        **{key: receipt[key] for key in keys},
        **{key: receipt[key] for key in ("release_energy_distribution", "latent_mother_sequence") if key in receipt},
    }


def read_frozen_source_interval(*, receipt: Mapping[str, Any], particle_id_min: int, particle_id_max: int) -> tuple[list[int], list[dict[str, Any]]]:
    """Select unchanged ordered CSV births by their original global IDs."""
    count = int(receipt["particle_count"])
    if not 1 <= particle_id_min <= particle_id_max <= count:
        raise ValueError("source particle interval is outside the frozen cohort")
    with Path(receipt["state_table"]["path"]).open(
        "r", encoding="utf-8", newline="",
    ) as stream:
        rows = list(csv.DictReader(stream))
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
