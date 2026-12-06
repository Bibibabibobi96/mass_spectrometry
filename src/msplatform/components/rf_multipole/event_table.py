"""RF event-table protocol, distinct from neutral transfer-state snapshots.

Preserves the deployed source/terminal, single-event, phase and plane checks.
Source formats are loaded only by CLI, never by a core column-order consumer.
"""
from __future__ import annotations
import csv
import math
from pathlib import Path
from typing import Any

from msplatform.contracts.particle_physics import kinetic_energy_ev
from msplatform.analysis.particle_census import partition_cohort
from msplatform.contracts.machine_contracts import ContractError

from msplatform.contracts.particle_events import PARTICLE_STATE_COLUMNS

ENUMS = {
    "event": ["source", "rod_exit", "handoff", "terminal"],
    "status": ["alive", "transmitted", "lost", "timeout", "unknown"],
    "terminal_reason": [
        "none", "acceptance_surface", "acceptance_radius", "acceptance_aperture",
        "electrode", "radial_escape", "backward_escape",
        "timeout", "solver_stop", "unknown",
        "time_window_end", "ended_without_loss_evidence", "terminal_cause_unresolved",
    ],
}

def _close(actual: float, expected: float, tolerance: float, label: str) -> None:
    if not math.isfinite(actual) or not math.isfinite(expected) or abs(actual - expected) > tolerance:
        raise AssertionError(f"{label}: actual={actual:.15g} expected={expected:.15g}")

def validate_rf_event_table(
    state_path: Path,
    sources: dict[int, dict[str, float]],
    frequency_hz: float,
    phase_rad: float,
    rod_exit_mm: float | None = None,
    handoff_mm: float | None = None,
    columns: list[str] | None = None,
    enums: dict[str, list[str]] | None = None,
) -> dict[str, Any]:
    """Validate schema, source identity, RF phase, event identity, and interface planes."""
    columns = columns or PARTICLE_STATE_COLUMNS
    enums = enums or ENUMS
    with state_path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != columns:
            raise AssertionError(f"particle-state columns differ: {reader.fieldnames}")
        rows = list(reader)

    return validate_rf_event_rows(rows, sources, frequency_hz, phase_rad,
                                  rod_exit_mm, handoff_mm, columns, enums)


def validate_rf_event_rows(rows, sources, frequency_hz, phase_rad,
                           rod_exit_mm=None, handoff_mm=None, columns=None, enums=None):
    """Apply the same scientific checks to decoded typed or historical rows."""
    columns = columns or PARTICLE_STATE_COLUMNS
    enums = enums or ENUMS
    by_id: dict[int, dict[str, dict[str, str]]] = {}
    counts = {event: 0 for event in enums["event"]}
    for row in rows:
        particle_id = int(row["particle_id"])
        event = row["event"]
        if (event not in enums["event"] or row["status"] not in enums["status"]
                or row["terminal_reason"] not in enums["terminal_reason"]):
            raise AssertionError(f"invalid event/status/reason for particle {particle_id}")
        if event in by_id.setdefault(particle_id, {}):
            raise AssertionError(f"duplicate event {event} for particle {particle_id}")
        by_id[particle_id][event] = row
        counts[event] += 1
        if not all(math.isfinite(float(row[name])) for name in columns[4:]):
            raise AssertionError(f"non-finite state value for particle {particle_id} event {event}")
        if not 0 <= float(row["rf_phase_rad"]) < 2 * math.pi + 1e-12:
            raise AssertionError("RF phase outside [0, 2pi)")
        if float(row["kinetic_energy_eV"]) < 0 or float(row["radial_position_mm"]) < 0:
            raise AssertionError("negative energy or radius")

    if sorted(by_id) != sorted(sources):
        raise AssertionError("particle IDs do not match the input table")
    for particle_id, expected in sources.items():
        events = by_id[particle_id]
        if "source" not in events or "terminal" not in events:
            raise AssertionError(f"particle {particle_id} lacks source or terminal event")
        source = events["source"]
        for name, value in expected.items():
            tolerance = 1e-6 if name.startswith("velocity_") else 1e-9
            _close(float(source[name]), value, tolerance, f"particle {particle_id} source {name}")
        expected_phase = (2 * math.pi * frequency_hz * float(source["time_us"]) * 1e-6 + phase_rad) % (2 * math.pi)
        _close(float(source["rf_phase_rad"]), expected_phase, 1e-9, f"particle {particle_id} source RF phase")
        if rod_exit_mm is not None and "rod_exit" in events:
            _close(float(events["rod_exit"]["axial_z_mm"]), rod_exit_mm, 1e-9, "rod-exit plane")
        if handoff_mm is not None and "handoff" in events:
            _close(float(events["handoff"]["axial_z_mm"]), handoff_mm, 1e-9, "handoff plane")
    return {
        "status": "PASS",
        "particles": len(sources),
        "rows": len(rows),
        "event_counts": counts,
        "source_identity": "PASS",
        "plane_identity": "PASS",
    }

def read_canonical_rf_source_expectations(path: Path, mass_amu: float | None = None) -> dict[int, dict[str, float]]:
    """Read an explicit native CSV source table, using the common interpretation."""
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return canonical_rf_source_expectations_from_rows(csv.DictReader(handle), mass_amu)


def canonical_rf_source_expectations_from_rows(rows, mass_amu: float | None = None) -> dict[int, dict[str, float]]:
    """Compute exactly the same event expectations from canonical source rows."""
    result: dict[int, dict[str, float]] = {}
    for row in rows:
        particle_id = int(row["particle_id"])
        if particle_id in result:
            raise ValueError(f"duplicate canonical particle_id: {particle_id}")
        row_mass = row.get("mass_amu")
        if row_mass in (None, "") and mass_amu is None:
            raise ValueError("canonical particle source requires a mass_amu column or --mass-amu")
        particle_mass_amu = float(row_mass) if row_mass not in (None, "") else float(mass_amu)
        if particle_mass_amu <= 0:
            raise ValueError(f"particle {particle_id} has non-positive mass_amu")
        velocity_x_m_s = float(row["vx_m_s"])
        velocity_y_m_s = float(row["vy_m_s"])
        velocity_z_m_s = float(row["vz_m_s"])
        energy_ev = kinetic_energy_ev(
            particle_mass_amu,
            velocity_x_m_s,
            velocity_y_m_s,
            velocity_z_m_s,
        )
        result[particle_id] = {
            "time_us": float(row["birth_time_s"]) * 1e6,
            "elapsed_time_us": 0.0,
            "axial_z_mm": float(row["z_mm"]),
            "transverse_x_mm": float(row["x_mm"]),
            "transverse_y_mm": float(row["y_mm"]),
            "velocity_axial_m_s": velocity_z_m_s,
            "velocity_x_m_s": velocity_x_m_s,
            "velocity_y_m_s": velocity_y_m_s,
            "kinetic_energy_eV": energy_ev,
        }
    return result


def validate_mechanical_exit_sources(source_rows) -> dict[int, dict]:
    """Admit unique complete original mother IDs before any exit-state decoding."""
    source_ids = [int(row["particle_id"]) for row in source_rows]
    try:
        partition_cohort(source_ids, ((pid, "source") for pid in source_ids),
                         categories=("source",), relative_weights=None)
    except ValueError as exc:
        raise ContractError("mechanical exit source requires unique original mother IDs") from exc
    return dict(zip(source_ids, source_rows, strict=True))


def validate_mechanical_exit_rows(rows, source, plan: dict) -> dict[str, Any]:
    """Check real planes, birth clocks and actual step brackets for the complete mother."""
    exits, terminals, brackets = {}, {}, {}
    for row in rows:
        particle = int(row["particle_id"])
        if particle not in source:
            raise ContractError("mechanical exit record contains an ID outside the original cohort")
        values = {k: float(row[k]) for k in PARTICLE_STATE_COLUMNS if k not in {"particle_id", "event", "status", "terminal_reason"}}
        if not all(math.isfinite(v) for v in values.values()):
            raise ContractError("mechanical exit record contains nonfinite state")
        birth = float(source[particle]["birth_time_s"])*1e6
        if not math.isclose(values["time_us"]-values["elapsed_time_us"], birth, rel_tol=1e-10, abs_tol=1e-9):
            raise ContractError("mechanical exit clock does not preserve the original birth")
        if row["event"] in {"mechanical_exit_step_before", "mechanical_exit_step_after"}:
            pair = brackets.setdefault(particle, {})
            if row["event"] in pair:
                raise ContractError("duplicate mechanical exit native bracket")
            pair[row["event"]] = values
        elif row["event"] == "mechanical_exit":
            if particle in exits or row["status"] != "transmitted" or row["terminal_reason"] != "none":
                raise ContractError("mechanical exit crossing identity/status is invalid")
            if abs(values["axial_z_mm"]-plan["mechanical_exit_z_mm"]) > 1e-9 or values["velocity_axial_m_s"] <= 0:
                raise ContractError("mechanical exit crossing is outside its real plane/direction")
            if plan["aperture_radius_mm"] is not None and math.hypot(values["transverse_x_mm"], values["transverse_y_mm"]) > plan["aperture_radius_mm"]+1e-9:
                raise ContractError("mechanical exit crossing is outside the physical bore")
            exits[particle] = row
        elif row["event"] == "terminal":
            if particle in terminals:
                raise ContractError("duplicate mechanical exit terminal")
            terminals[particle] = row
        else:
            raise ContractError("unknown mechanical exit observation event")
    if set(terminals) != set(source):
        raise ContractError("mechanical exit observations do not close the complete mother cohort")
    for particle, row in exits.items():
        pair = brackets.get(particle, {})
        if set(pair) != {"mechanical_exit_step_before", "mechanical_exit_step_after"}:
            raise ContractError("mechanical exit lacks its actual native step bracket")
        before, after = pair["mechanical_exit_step_before"], pair["mechanical_exit_step_after"]
        plane = plan["mechanical_exit_z_mm"]
        if not before["axial_z_mm"] < plane <= after["axial_z_mm"] or before["time_us"] >= after["time_us"]:
            raise ContractError("mechanical exit native states do not bracket the forward crossing")
        fraction = (plane-before["axial_z_mm"])/(after["axial_z_mm"]-before["axial_z_mm"])
        for key in ("time_us", "transverse_x_mm", "transverse_y_mm", "velocity_axial_m_s", "velocity_x_m_s", "velocity_y_m_s", "kinetic_energy_eV"):
            expected = before[key]+fraction*(after[key]-before[key])
            # Each native endpoint and crossing is serialized with %.12g.
            if not math.isclose(float(row[key]), expected, rel_tol=2e-11, abs_tol=1e-9):
                raise ContractError(f"mechanical exit {key} differs from its native bracket interpolation")
        if float(terminals[particle]["time_us"]) < float(row["time_us"]):
            raise ContractError("real terminal precedes its mechanical exit crossing")
    if set(brackets) != set(exits):
        raise ContractError("mechanical exit native brackets do not match crossing IDs")
    census = partition_cohort(sorted(source),
        ((pid, "exit" if pid in exits else "non_exit_terminal") for pid in terminals),
        categories=("exit", "non_exit_terminal"), relative_weights=None)
    # Preserve the published census contract; non-exit is not a physical loss classification.
    return dict(schema_version=1, role="multipole_mechanical_exit_census", status="PASS",
                mother_count=census["mother_count"], exit_count=census["counts"]["exit"],
                non_exit_count=census["counts"]["non_exit_terminal"],
                mother_particle_ids=census["mother_particle_ids"],
                exit_particle_ids=census["particle_ids_by_category"]["exit"],
                non_exit_particle_ids=census["particle_ids_by_category"]["non_exit_terminal"],
                terminal_reasons={str(particle): row["terminal_reason"] for particle, row in sorted(terminals.items())},
                scope="actual native mechanical exit observations; old handoff/census statistics remain separate")
