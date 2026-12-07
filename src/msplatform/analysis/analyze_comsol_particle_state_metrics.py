"""Derive RF-quadrupole COMSOL transport metrics from canonical particle state."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from statistics import stdev
from typing import Any

from msplatform.io.rf_transport_observations import read_state_rows


# Keep solver-native cohort and terminal evidence only in the raw metadata.
_RAW_ONLY_FIELDS = frozenset({
    "release_files", "native_order", "source_ids", "release_group_count", "source_birth_s",
    "source_weights", "source_color", "source_initial_position_mm",
    "source_initial_velocity_m_s", "terminal_outcomes", "release_mapping_format",
})


def _finite(value: str | float) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _load_state(path: Path) -> list[dict[str, Any]]:
    rows = read_state_rows(path)
    required = {"particle_id", "event", "status", "radial_position_mm", "kinetic_energy_eV"}
    if not rows or not required.issubset(rows[0]):
        raise ValueError(f"canonical state has incomplete columns: {path}")
    keys = {(row["particle_id"], row["event"]) for row in rows}
    if len(keys) != len(rows):
        raise ValueError(f"canonical state has duplicate particle/event rows: {path}")
    return rows


def derive(raw_metadata: dict[str, Any], state_rows: list[dict[str, Any]], *,
           release_mapping: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return the legacy solver-summary contract from raw COMSOL state only."""
    if raw_metadata.get("role") != "rf_quadrupole_comsol_raw_solver_metadata":
        raise ValueError("raw COMSOL metadata role differs")
    source_ids = {row["particle_id"] for row in state_rows if row["event"] == "source"}
    terminal = [row for row in state_rows if row["event"] == "terminal"]
    if {row["particle_id"] for row in terminal} != source_ids or not source_ids:
        raise ValueError("canonical terminal rows do not close the source cohort")
    from msplatform.io.comsol_deterministic_release_mapping import FORMAT

    mapping_format = raw_metadata.get("release_mapping_format")
    if mapping_format is not None and (mapping_format != FORMAT or release_mapping is None
                                       or "source_ids" in raw_metadata):
        raise ValueError("raw COMSOL metadata lacks its canonical release mapping")
    if release_mapping is not None and mapping_format != FORMAT:
        raise ValueError("raw COMSOL metadata does not admit a current release mapping")
    if "source_ids" in raw_metadata or release_mapping is not None:
        declared = (release_mapping if release_mapping is not None else raw_metadata)["source_ids"]
        # MATLAB JSON encodes a one-element column as a scalar.
        if type(declared) is int:
            declared = [declared]
        if (not isinstance(declared, list) or not declared
                or any(type(identity) is not int or identity <= 0 for identity in declared)
                or len(set(declared)) != len(declared)
                or {str(identity) for identity in declared} != {str(identity) for identity in source_ids}):
            raise ValueError("raw COMSOL source IDs do not match the canonical state cohort")
    transmitted = [row for row in terminal if row["status"] == "transmitted"]
    radii = [_finite(row["radial_position_mm"]) for row in transmitted]
    energies = [_finite(row["kinetic_energy_eV"]) for row in transmitted]
    if any(value is None for value in radii + energies):
        raise ValueError("transmitted terminal state has non-finite radius or energy")
    numeric_radii = [float(value) for value in radii]
    numeric_energies = [float(value) for value in energies]
    summary = {key: value for key, value in raw_metadata.items() if key not in _RAW_ONLY_FIELDS}
    summary.update(
        {
            "role": "rf_quadrupole_comsol_solver_summary",
            "metrics_authority": "python_canonical_particle_state",
            "particles": len(source_ids),
            "hits": len(transmitted),
            "terminal_status_counts": {status: sum(row["status"] == status for row in terminal)
                                       for status in ("transmitted", "lost", "timeout", "unknown")},
            "transmission": len(transmitted) / len(source_ids),
            "exit_rms_radius_mm": (
                math.sqrt(sum(value * value for value in numeric_radii) / len(numeric_radii))
                if numeric_radii else None
            ),
            "mean_output_energy_eV": (
                sum(numeric_energies) / len(numeric_energies) if numeric_energies else None
            ),
            "output_energy_standard_deviation_eV": (
                stdev(numeric_energies) if len(numeric_energies) > 1 else None
            ),
        }
    )
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-metadata", type=Path, required=True)
    parser.add_argument("--particle-state", type=Path, required=True)
    parser.add_argument("--release-mapping", type=Path)
    parser.add_argument("--release-mapping-sha256")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    raw = json.loads(args.raw_metadata.read_text(encoding="utf-8-sig"))
    release = None
    if args.release_mapping is not None or args.release_mapping_sha256 is not None:
        if args.release_mapping is None or args.release_mapping_sha256 is None:
            parser.error("release mapping requires its path and SHA-256")
        from msplatform.io.comsol_deterministic_release_mapping import read_mapping

        release = read_mapping(args.release_mapping, expected_sha256=args.release_mapping_sha256)
    result = derive(raw, _load_state(args.particle_state), release_mapping=release)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
