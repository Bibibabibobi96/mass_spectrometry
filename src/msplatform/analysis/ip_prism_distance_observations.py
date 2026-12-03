"""Diagnose frozen local IP–P1 transport; never infer whole-MR performance.

Recorded velocities are mm/us, positions mm and instrument times us.
All statistics use population moments; no tail rejection or FWHM proxy is used.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np


from msplatform.analysis import ip_prism_phase_space as phase_space
from msplatform.results.ip_prism_records import (
    read_particle_rows,
)


from msplatform.analysis.ip_prism_recorded_transport import prepare_common_time_snapshots, _energy_drift_rows
from msplatform.results.ip_prism_contacts import _validate_lens_contacts

PLANES = ("p1_near", "p1_far", "p1_exit")


def _load_case(run: Path, case: dict[str, Any], source_count: int, maximum_step_us: float) -> dict[str, Any]:
    """Compose recorded reads, native contact admission and pure track validation."""
    directory = run / case["directory"]
    events = read_particle_rows(directory / "events.csv", states=True)
    samples = read_particle_rows(directory / "samples.csv", states=True)
    births, terminals = phase_space.admit_local_event_cohort(events, source_count, str(directory))
    _validate_lens_contacts(directory, terminals)
    return phase_space.build_local_case_tracks(case, events, samples, births, terminals,
        maximum_step_us, str(directory), plane_names=PLANES)


def _longitudinal_chirp_rows(cases: list[dict[str, Any]], snapshots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result = []
    for case in cases:
        case_id = case["case"]["case_id"]
        for index in sorted({row["snapshot_index"] for row in snapshots}):
            rows = [row for row in snapshots if row["case_id"] == case_id and row["snapshot_index"] == index]
            if not rows:
                continue
            chirp = phase_space.compute_longitudinal_chirp(rows)
            tau = chirp["ballistic_tau_star_us"]
            result.append(dict(case_id=case_id, snapshot_index=index, t_us=rows[0]["t_us"],
                               ballistic_waist_time_us=rows[0]["t_us"] + tau if tau is not None else None,
                               **chirp))
    return result


def prepare_distance_observations(run: Path, contract: dict) -> dict[str, Any]:
    """Prepare local transport diagnostics without writing to the recorded owner.

    Raises ValueError on incomplete or inconsistent cohorts. Zero arrivals are
    retained as a failed local transport result rather than a plotting error.
    """
    run = Path(run)
    mass_u = float(contract["mass_u"])
    if not math.isfinite(mass_u) or mass_u <= 0:
        raise ValueError("mass_u must be finite and positive")
    census = phase_space.index_particle_rows(read_particle_rows(run / "inputs/source_census.csv"), "source census")
    if len(census) != contract["mother_particle_count"]:
        raise ValueError("Mother census count mismatch")
    maximum_step_us = float(contract["contract"]["numerics"]["maximum_step_us"])
    if not math.isfinite(maximum_step_us) or maximum_step_us <= 0:
        raise ValueError("maximum_step_us must be finite and positive")
    cases = [_load_case(run, case, contract["source_count"], maximum_step_us) for case in contract["cases"]]
    if not cases or len({case["case"]["case_id"] for case in cases}) != len(cases):
        raise ValueError("Cases must have unique identities")
    source_ids = cases[0]["births"].keys()
    if not source_ids <= census.keys() or any(case["births"].keys() != source_ids for case in cases):
        raise ValueError("Local source identity mismatch")
    source = phase_space.index_particle_rows(read_particle_rows(run / "inputs/component_particle_state.csv"), "component source")
    charge_state = phase_space.validate_recorded_source_projection(cases, source, mass_u)
    statistics, census_rows, losses, particles, arrival_correlations = [], [], [], [], []
    common = {plane: set.intersection(*(set(case["planes"][plane]) for case in cases)) for plane in PLANES}
    for case in cases:
        case_id = case["case"]["case_id"]
        for pid, original in census.items():
            terminal = case["terminals"].get(pid)
            outcome = terminal["reason"] if terminal else "upstream_not_handed_off"
            record = dict(original, case_id=case_id, outcome=outcome)
            if terminal:
                record.update({f"terminal_{key}": value for key, value in terminal.items()})
            census_rows.append(record)
            if outcome != "reached_exit":
                losses.append(record)
        for plane in PLANES:
            own = case["planes"][plane]
            for cohort, ids in (("own", set(own)), ("common", common[plane])):
                rows = [own[pid] for pid in sorted(ids)]
                elapsed_ns = np.array([(own[pid]["t_us"] - case["births"][pid]["t_us"]) * 1000 for pid in sorted(ids)])
                statistics.append(dict(case_id=case_id, plane=plane, cohort=cohort,
                                       distance_mm=case["case"]["distance_mm"],
                                       elapsed_from_birth_sigma_ns=float(np.std(elapsed_ns)) if rows else None,
                                       **phase_space.compute_plane_statistics(rows, mass_u)))
                arrival_correlations.append(dict(case_id=case_id, plane=plane, cohort=cohort,
                                                 **phase_space.compute_arrival_time_energy_correlations(rows, mass_u)))
            for pid, row in own.items():
                particles.append(dict(row, case_id=case_id, plane=plane,
                                      elapsed_from_birth_ns=(row["t_us"] - case["births"][pid]["t_us"]) * 1000,
                                      common_cohort=pid in common[plane]))
    snapshots = prepare_common_time_snapshots(cases)
    energy_drift = _energy_drift_rows(cases, mass_u, charge_state)
    overshoots = [row for case in cases for row in case["overshoots"]]
    chirps = _longitudinal_chirp_rows(cases, snapshots)
    tables = dict((("plane_statistics", statistics), ("mother_census", census_rows), ("all_losses", losses),
                       ("plane_particles", particles), ("simultaneous_positions", snapshots),
                       ("hamiltonian_drift", energy_drift), ("observation_overshoot", overshoots),
                       ("longitudinal_chirp", chirps), ("arrival_time_energy_correlations", arrival_correlations)))
    summary = {"schema_version": 1, "qualification": "local_ip_p1_transport_only_no_mr_resolution_claim",
               "status": "complete" if all(case["planes"]["p1_exit"] for case in cases) else "no_arrival_in_one_or_more_cases",
               "mother_particle_count": len(census), "source_count": len(source_ids),
               "common_plane_counts": {plane: len(ids) for plane, ids in common.items()},
               "mass_u": mass_u, "charge_state": charge_state,
               "event_interpolation_halo_count": len(overshoots),
               "longitudinal_chirp_estimates": "unconstrained_constant_velocity_only_not_actual_in_field_time_focus",
               "maximum_observed_hamiltonian_drift_ev": max(row["max_absolute_drift_ev"] for row in energy_drift),
               "cases": [{"case_id": case["case"]["case_id"], "distance_mm": case["case"]["distance_mm"],
                          "exit_count": len(case["planes"]["p1_exit"]),
                          "local_loss_count": sum(row["reason"] != "reached_exit" for row in case["terminals"].values())}
                         for case in cases], "statistics_ddof": 0, "fwhm_estimated": False}
    return dict(tables=tables, summary=summary, cases=cases, snapshots=snapshots, contract=contract)
