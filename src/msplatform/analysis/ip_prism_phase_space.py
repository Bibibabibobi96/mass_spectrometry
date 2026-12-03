"""Pure IP–prism phase-space moments and negative-z counterfactual crossings.

These calculations retain original particle identity, birth clocks and unavailable
crossing decisions; they do not infer real-field survival or instrument focus.
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np

from msplatform.analysis.population_moments import population_pair_moments
from msplatform.analysis import beam_linear_optics
from msplatform.contracts.particle_physics import kinetic_energy_ev, charge_to_mass_c_per_kg
from msplatform.contracts.particle_events import PROJECT_TIMED_STATE_FIELDS


def index_particle_rows(rows: list[dict[str, Any]], label: str) -> dict[int, dict[str, Any]]:
    result = {row["particle_id"]: row for row in rows}
    if len(result) != len(rows):
        raise ValueError(f"Duplicate particle identity in {label}")
    return result

def phase_space_quantities(rows: list[dict[str, Any]], mass_u: float) -> dict[str, np.ndarray]:
    values = {key: np.array([row[key] for row in rows], dtype=float) for key in PROJECT_TIMED_STATE_FIELDS}
    vx, vy, vz = (values[key] for key in ("vx_mm_us", "vy_mm_us", "vz_mm_us"))
    values["theta_x_deg"] = np.degrees(np.arctan2(vx, np.abs(vz)))
    values["theta_y_deg"] = np.degrees(np.arctan2(vy, np.abs(vz)))
    components = []
    for axis in "xyz":
        velocity = values[f"v{axis}_mm_us"] * 1000.0
        component = np.array([kinetic_energy_ev(mass_u, float(v), 0.0, 0.0) for v in velocity])
        values[f"k{axis}_ev"] = component
        components.append(component)
    values["kinetic_energy_ev"] = sum(components)
    return values

def compute_plane_statistics(rows: list[dict[str, Any]], mass_u: float) -> dict[str, Any]:
    """Return full-cohort population moments; empty input has null moments."""
    values = phase_space_quantities(rows, mass_u)
    result: dict[str, Any] = {"count": len(rows)}
    for key, array in values.items():
        result[f"mean_{key}"] = float(np.mean(array)) if len(array) else None
        result[f"sigma_{key}"] = float(np.std(array)) if len(array) else None
    result["time_sigma_ns"] = 1000 * float(np.std(values["t_us"])) if rows else None
    result["time_range_ns"] = 1000 * float(np.ptp(values["t_us"])) if rows else None
    for axis in "xy":
        if not rows:
            result[f"emittance_{axis}_mm_mrad"] = None
            continue
        position = values[f"{axis}_mm"]
        angle = np.radians(values[f"theta_{axis}_deg"]) * 1000
        moments = population_pair_moments(position, angle)
        determinant = moments["variance_first"] * moments["variance_second"] - moments["covariance"]**2
        result[f"emittance_{axis}_mm_mrad"] = math.sqrt(max(0.0, determinant))
    return result

def project_field_free_births(rows: list[dict[str, Any]], z_plane_mm: float) -> dict[str, Any]:
    """Project frozen birth states to a future -z plane with constant velocity.

    This counterfactual ignores all fields, electrodes and terminal outcomes.
    Each original instrument clock is retained: dt=(z_plane-z_birth)/vz.
    A uniform zero potential is only the reference gauge; the measured birth
    potential, if supplied, is preserved separately, never propagated as a field.
    Invalid/unreachable states remain explicit decisions in the original census.
    """
    if isinstance(z_plane_mm, bool) or not math.isfinite(z_plane_mm):
        raise ValueError("Finite global z reference plane required")
    index_particle_rows(rows, "field-free birth reference")
    crossings, decisions = [], []
    state_keys = ("t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us")
    for source in rows:
        pid = source["particle_id"]
        try:
            values = {key: float(source[key]) for key in state_keys}
        except (KeyError, TypeError, ValueError):
            values = {}
        reason, dt = None, None
        if len(values) != len(state_keys) or not all(math.isfinite(v) for v in values.values()):
            reason = "missing_or_nonfinite_birth_state"
        elif values["vz_mm_us"] == 0:
            reason = "zero_longitudinal_velocity"
        elif values["vz_mm_us"] > 0:
            reason = "velocity_not_forward_negative_z"
        else:
            dt = (z_plane_mm-values["z_mm"])/values["vz_mm_us"]
            if dt <= 0:
                reason = "plane_not_strictly_future_downstream"
            elif not math.isfinite(dt) or not all(math.isfinite(values[p]+values[v]*dt) for p, v in
                    (("x_mm", "vx_mm_us"), ("y_mm", "vy_mm_us"))) or not math.isfinite(values["t_us"]+dt):
                reason = "nonfinite_projected_state"
        if reason is None:
            row = dict(source, **values)
            row.update(t_us=values["t_us"]+dt, x_mm=values["x_mm"]+values["vx_mm_us"]*dt,
                       y_mm=values["y_mm"]+values["vy_mm_us"]*dt, z_mm=float(z_plane_mm),
                       potential_v=0., birth_potential_v=source.get("potential_v"), birth_t_us=values["t_us"], birth_z_mm=values["z_mm"],
                       propagation_time_us=dt, event="reference_plane", reason="field_free_constant_velocity",
                       qualification="counterfactual_no_field_no_electrode_survival_or_actual_terminal_claim")
            crossings.append(row)
        decisions.append(dict(particle_id=pid, status="reference_crossing" if reason is None else "unreachable_reference_plane",
                              reason=reason, propagation_time_us=dt if dt is not None and math.isfinite(dt) else None,
                              birth_t_us=values.get("t_us") if math.isfinite(values.get("t_us", float("nan"))) else None,
                              birth_z_mm=values.get("z_mm") if math.isfinite(values.get("z_mm", float("nan"))) else None,
                              z_plane_mm=float(z_plane_mm)))
    return dict(crossings=crossings, missing_ids=[r["particle_id"] for r in decisions if r["status"] != "reference_crossing"],
                particle_decisions=decisions, source_count=len(rows), crossing_count=len(crossings),
                z_plane_mm=float(z_plane_mm),
                scope="Zero-field constant-velocity counterfactual from exact individual birth states and clocks; unconstrained by conductors, collisions or actual terminals; invalid/missing input and unreachable reference decisions are not physical losses; no real-field focus claim")

def compute_longitudinal_chirp(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute s=-z, u=-vz covariance and unconstrained free-drift waist.

    tau*=-Cov(s,u)/Var(u) is in us. It minimizes simultaneous spatial
    variance under constant velocities; it is not an in-field arrival-time focus.
    """
    s = np.array([-row["z_mm"] for row in rows], dtype=float)
    u = np.array([-row["vz_mm_us"] for row in rows], dtype=float)
    moments = population_pair_moments(s, u)
    vs, vu, cov = (moments[key] for key in ("variance_first", "variance_second", "covariance"))
    tau = -cov / vu if vu else None
    slope = cov / vs if vs else None
    residual = u - u.mean() - slope * (s - s.mean()) if slope is not None else u - u.mean() if len(u) else u
    minimum_variance = max(0., vs - cov**2 / vu) if vu else vs
    return {"count": len(rows), "mean_z_mm": float(-s.mean()) if rows else None,
            "mean_u_mm_us": float(u.mean()) if rows else None,
            "variance_s_mm2": vs, "variance_u_mm2_us2": vu, "covariance_s_u_mm2_us": cov,
            "correlation_s_u": moments["correlation"], "regression_u_on_s_per_us": slope,
            "regression_u_residual_sigma_mm_us": float(np.std(residual)) if rows else None,
            "ballistic_tau_star_us": tau,
            "ballistic_waist_mean_z_mm": float(-(s.mean() + u.mean() * tau)) if tau is not None else None,
            "ballistic_minimum_sigma_s_mm": math.sqrt(minimum_variance) if minimum_variance is not None else None,
            "interpretation": "unconstrained_local_constant_velocity_spatial_waist_not_actual_in_field_time_focus"}

def compute_arrival_time_energy_correlations(rows: list[dict[str, Any]], mass_u: float) -> dict[str, Any]:
    """Return arrival correlations and mathematical drift-length minimum.

    t(L)=t_exit+L/u; t is us, u mm/us, so L* is mm. A negative L*
    is an upstream mathematical extrapolation, not a physical trajectory.
    """
    values = phase_space_quantities(rows, mass_u)
    u = -values["vz_mm_us"]
    if np.any(u <= 0):
        raise ValueError("Arrival drift estimate requires downstream negative vz")
    inverse_u = 1 / u
    time = values["t_us"]
    moments = population_pair_moments(time, inverse_u)
    variance = moments["variance_second"]
    covariance = moments["covariance"]
    distance = -covariance / variance if variance else None
    energy_moments = population_pair_moments(time, values["kinetic_energy_ev"])
    return {"count": len(rows), "correlation_arrival_t_total_k": energy_moments["correlation"],
            "correlation_arrival_t_inverse_u": moments["correlation"],
            "covariance_t_inverse_u_us2_mm": covariance,
            "variance_inverse_u_us2_mm2": variance,
            "ballistic_best_length_mm": distance,
            "ballistic_best_sigma_t_ns": float(np.std(time + distance * inverse_u) * 1000) if distance is not None else None,
            "ballistic_best_mean_z_mm": float(values["z_mm"].mean() - distance) if distance is not None else None,
            "interpretation": "unconstrained_constant_velocity_arrival_minimum_negative_length_is_mathematical_upstream_only"}


def validate_recorded_source_projection(cases: list[dict[str, Any]], source: dict[int, dict[str, Any]], mass_u: float) -> int:
    charges = {int(row["charge_state"]) for row in source.values()}
    if len(charges) != 1 or 0 in charges or any(float(row["mass_amu"]) != mass_u for row in source.values()):
        raise ValueError("Source mass/charge mismatch")
    mapping = {"t_us": ("instrument_time_us", 1.0), "x_mm": ("position_x_mm", 1.0),
               "y_mm": ("position_y_mm", 1.0), "vx_mm_us": ("velocity_x_m_s", .001),
               "vy_mm_us": ("velocity_y_m_s", .001), "vz_mm_us": ("velocity_z_m_s", .001)}
    for case in cases:
        if case["births"].keys() != source.keys():
            raise ValueError("Birth identity differs from component source")
        for pid, birth in case["births"].items():
            for key, (source_key, scale) in mapping.items():
                # Decimal CSV round trips can differ at the last binary digit.
                expected = float(source[pid][source_key]) * scale
                if not math.isclose(birth[key], expected, rel_tol=8 * np.finfo(float).eps, abs_tol=0.0):
                    raise ValueError(f"Changed source {key}, ID {pid}")
            expected_z = float(source[pid]["position_z_mm"]) + float(case["case"]["exit_z_mm"])
            if not math.isclose(birth["z_mm"], expected_z, rel_tol=8 * np.finfo(float).eps, abs_tol=0.0):
                raise ValueError(f"Changed source z translation, ID {pid}")
    return charges.pop()


def validate_lens_contact_states(contacts: dict[int, dict], terminals: dict[int, dict],
                                 rods: dict[int, dict]) -> list[dict]:
    """Check recorded native-step contacts; never reconstruct an intersection."""
    for pid, row in contacts.items():
        electrode = int(row["electrode_id"])
        if electrode not in rods or row["component_name"] != rods[electrode]["name"]:
            raise ValueError("lens contact component is not in the canonical geometry")
        if int(row["native_splat_before"]) != 0 or row["face"] not in {"side", "cap_start", "cap_end", "initial_inside"}:
            raise ValueError("invalid geometry-stop face or overwritten native splat")
        fraction = float(row["fraction"])
        if not math.isfinite(fraction) or not 0 <= fraction <= 1:
            raise ValueError("invalid contact step fraction")
        for key in PROJECT_TIMED_STATE_FIELDS[:-1]:
            value = float(row[key])
            if not math.isfinite(value) or value != terminals[pid][key]:
                raise ValueError("contact state differs from terminal")
        if not float(row["t0_us"]) <= float(row["t_us"]) <= float(row["t1_us"]):
            raise ValueError("contact time outside its native step")
        for key in PROJECT_TIMED_STATE_FIELDS[:-1]:
            stem, unit = (key.split("_", 1))
            first = float(row[f"{stem}0_{unit}"])
            last = float(row[f"{stem}1_{unit}"])
            value = float(row[key])
            expected_value = first + fraction*(last-first)
            serial = 32*np.finfo(float).eps*max(1., abs(first), abs(last), abs(value))
            if not all(math.isfinite(v) for v in (first, last)) or abs(value-expected_value) > serial:
                raise ValueError("contact state is not the declared native-step interpolation")
    return list(contacts.values())


def admit_local_event_cohort(events: list[dict], source_count: int, directory: str) -> tuple[dict, dict]:
    """Validate complete recorded event identities before reading lens evidence."""
    if any(row["event"] not in {"birth", "plane", "terminal"} for row in events):
        raise ValueError(f"Unknown event in {directory}")
    births = index_particle_rows([row for row in events if row["event"] == "birth"], "births")
    terminals = index_particle_rows([row for row in events if row["event"] == "terminal"], "terminals")
    if len(births) != source_count or births.keys() != terminals.keys():
        raise ValueError(f"Incomplete birth/terminal cohort in {directory}")
    if any(row["reason"] not in {"reached_exit", "solver_stop", "timeout", "lens_contact"} for row in terminals.values()):
        raise ValueError(f"Unknown terminal reason in {directory}")
    return births, terminals


def build_local_case_tracks(case: dict, events: list[dict], samples: list[dict], births: dict,
                            terminals: dict, maximum_step_us: float, directory: str,
                            *, plane_names: tuple[str, ...]) -> dict:
    """Preserve actual lifetime, planes and the bounded single last-step halo."""
    planes = {plane: index_particle_rows([row for row in events if row["event"] == "plane" and row["reason"] == plane], plane)
              for plane in plane_names}
    if any(row["reason"] not in plane_names for row in events if row["event"] == "plane"):
        raise ValueError(f"Unknown plane in {directory}")
    if set(planes["p1_exit"]) != {pid for pid, row in terminals.items() if row["reason"] == "reached_exit"}:
        raise ValueError(f"Exit events disagree with terminal outcomes in {directory}")
    if any(row["vz_mm_us"] >= 0 for plane in planes.values() for row in plane.values()):
        raise ValueError(f"Wrong plane crossing direction in {directory}")
    for row in events:
        pid = row["particle_id"]
        if pid not in births or not births[pid]["t_us"] <= row["t_us"] <= terminals[pid]["t_us"]:
            raise ValueError(f"State outside particle lifetime: {directory}, ID {pid}")
    overshoots = []
    for pid, birth in births.items():
        particle_samples = [row for row in samples if row["particle_id"] == pid]
        if any(row["t_us"] < birth["t_us"] for row in particle_samples):
            raise ValueError(f"Sample before birth in {directory}, ID {pid}")
        terminal = terminals[pid]
        late = [row for row in particle_samples if row["t_us"] > terminal["t_us"]]
        if not late:
            continue
        if len(late) != 1 or terminal["reason"] != "reached_exit":
            raise ValueError(f"Invalid event interpolation halo in {directory}, ID {pid}")
        row = late[0]
        delta_us = row["t_us"] - terminal["t_us"]
        serialization_us = 8 * np.finfo(float).eps * max(abs(row["t_us"]), abs(terminal["t_us"]))
        exit_event = planes["p1_exit"][pid]
        if (row is not particle_samples[-1] or delta_us > maximum_step_us + serialization_us
                or row["vz_mm_us"] >= 0 or row["z_mm"] >= exit_event["z_mm"]
                or terminal["t_us"] != exit_event["t_us"] or terminal["z_mm"] != exit_event["z_mm"]):
            raise ValueError(f"Unbounded or wrong-direction interpolation halo in {directory}, ID {pid}")
        overshoots.append(dict(row, case_id=case["case_id"],
                               terminal_t_us=terminal["t_us"], terminal_z_mm=terminal["z_mm"],
                               delta_after_terminal_us=delta_us,
                               delta_after_exit_z_mm=row["z_mm"] - exit_event["z_mm"],
                               maximum_step_us=maximum_step_us, serialization_bound_us=serialization_us,
                               qualification="last_actual_step_after_interpolated_exit_not_canonical_lifetime"))
    if any(row["particle_id"] not in births for row in samples):
        raise ValueError(f"Sample with unknown identity in {directory}")
    raw_tracks = {pid: [births[pid], *[row for row in samples if row["particle_id"] == pid], terminals[pid]] for pid in births}
    tracks = {pid: [row for row in track if row["t_us"] <= terminals[pid]["t_us"]] for pid, track in raw_tracks.items()}
    for pid, track in tracks.items():
        track.sort(key=lambda row: row["t_us"])
        tracks[pid] = list({row["t_us"]: row for row in track}.values())
    for track in raw_tracks.values():
        track.sort(key=lambda row: row["t_us"])
    return {"case": case, "births": births, "terminals": terminals, "planes": planes, "tracks": tracks,
            "raw_tracks": raw_tracks, "overshoots": overshoots}


def drift_reference_rows(states: list[dict], planes: list[dict], mass: float) -> tuple[list, list, list]:
    statistics, optics, decisions = [], [], []
    for plane in planes:
        projected = project_field_free_births(states, float(plane["z_mm"]))
        rows = projected["crossings"]
        base = dict(plane_name=plane["name"], z_mm=plane["z_mm"], source_count=len(states),
                    missing_ids=projected["missing_ids"], complete_source=len(rows) == len(states))
        statistics.append(dict(base, **compute_plane_statistics(rows, mass),
                               **{k: v for k, v in compute_arrival_time_energy_correlations(rows, mass).items() if k != "count"}))
        distance = float(plane["z_mm"]-planes[-1]["z_mm"])
        for row in beam_linear_optics.linear_optics(rows):
            k = row["thin_lens_best_k_per_mm"]
            residual = row["residual_slope_lower_bound"]
            optics.append(dict(base, **row, target_z_mm=planes[-1]["z_mm"], target_distance_mm=distance,
                               thin_lens_target_spot_best_k_per_mm=k+1/distance if k is not None and distance > 0 else None,
                               target_spot_lower_bound_mm=distance*residual if residual is not None and distance > 0 else None))
        decisions.extend(dict(plane_name=plane["name"], **r) for r in projected["particle_decisions"])
    return statistics, optics, decisions


def drift_plane_covariances(states: list[dict], planes: list[dict]) -> list[dict]:
    """Upper triangle of paired (t,x,y,vx,vy,vz) at exact drift crossings."""
    keys = ("t_us", "x_mm", "y_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us")
    result = []
    for plane in planes:
        projection = project_field_free_births(states, float(plane["z_mm"]))
        rows = projection["crossings"]
        for i, first in enumerate(keys):
            for second in keys[i:]:
                moments = population_pair_moments(np.array([r[first] for r in rows]), np.array([r[second] for r in rows]))
                result.append(dict(plane_name=plane["name"], z_mm=plane["z_mm"], count=len(rows),
                                   source_count=len(states), complete_source=len(rows) == len(states),
                                   first_quantity=first, second_quantity=second,
                                   covariance=moments["covariance"], correlation=moments["correlation"]))
    return result


def field_probe_response(source: dict, state: dict, birth: dict, probe: dict, name: str,
                         mass: float, charge: int) -> dict:
    """Interpret supplied field samples as local scales, never integrated deflections."""
    pid = source["particle_id"]
    acceleration_factor = charge_to_mass_c_per_kg(mass, charge)*1e-6
    energy = kinetic_energy_ev(mass, *[source[f"v{a}_mm_us"]*1000 for a in "xyz"])
    speed = math.sqrt(sum(source[f"v{a}_mm_us"]**2 for a in "xyz"))
    record = dict(particle_id=pid, plane_name=name, **{key: state[key] for key in PROJECT_TIMED_STATE_FIELDS if key in state and key != "potential_v"},
                  birth_t_us=source["t_us"], birth_z_mm=source["z_mm"],
                  propagation_time_us=state["propagation_time_us"], birth_kinetic_energy_ev=energy,
                  birth_probe_status=birth["status"], **probe)
    if probe["status"] == "valid" and birth["status"] == "valid":
        delta = charge*(probe["potential_v"]-birth["potential_v"])
        record["delta_potential_energy_ev"] = delta
        record["abs_delta_potential_energy_over_birth_ke"] = abs(delta)/energy if energy else None
    if probe["status"] == "valid":
        kick2 = 0.
        for axis in "xyz":
            kick = acceleration_factor*probe[f"e{axis}_v_per_mm"]*state["propagation_time_us"]
            record[f"local_field_hold_kick_v{axis}_mm_us"] = kick
            kick2 += kick**2
        record["local_field_hold_kick_over_birth_speed"] = math.sqrt(kick2)/speed if speed else None
        kz = kinetic_energy_ev(mass, 0., 0., source["vz_mm_us"]*1000)
        for axis in "xy":
            slope = source[f"v{axis}_mm_us"]/-source["vz_mm_us"]
            record[f"drift_path_d{axis}prime_ds_per_mm"] = charge*(probe[f"e{axis}_v_per_mm"]+slope*probe["ez_v_per_mm"])/(2*kz)
    return record


def summarize_field_probes(owners: list[dict], planes: list[dict], probes: list[dict]) -> list[dict]:
    field_statistics = []
    for owner in owners:
        for name in ["birth", *[p["name"] for p in planes]]:
            group = [r for r in probes if r["field_case_id"] == owner["field_case_id"] and r["plane_name"] == name]
            valid = [r for r in group if r["status"] == "valid"]
            summary = dict(field_case_id=owner["field_case_id"], plane_name=name, source_count=owner["source_count"],
                           valid_count=len(valid), invalid_ids=[r["particle_id"] for r in group if r["status"] != "valid"])
            for key in ["potential_v", *[f"e{a}_v_per_mm" for a in "xyz"], *[f"d2v_d{a}2_v_per_mm2" for a in "xyz"]]:
                values = [r[key] for r in valid]
                summary[f"mean_{key}"] = float(np.mean(values)) if values else None
                summary[f"sigma_{key}"] = float(np.std(values)) if values else None
            field_statistics.append(summary)
    return field_statistics


def birth_surface_optics(states: list[dict], planes: list[dict]) -> list[dict]:
    optics = []
    if len({r["z_mm"] for r in states}) == 1:
        birth_z = states[0]["z_mm"]
        distance = birth_z-planes[-1]["z_mm"]
        for row in beam_linear_optics.linear_optics(states):
            k, residual = row["thin_lens_best_k_per_mm"], row["residual_slope_lower_bound"]
            optics.append(dict(row, plane_name="birth_surface", z_mm=birth_z,
                               target_z_mm=planes[-1]["z_mm"], target_distance_mm=distance,
                               thin_lens_target_spot_best_k_per_mm=k+1/distance if k is not None and distance > 0 else None,
                               target_spot_lower_bound_mm=distance*residual if residual is not None and distance > 0 else None))
    return optics


def state_vector(row: dict, velocity: bool = False) -> np.ndarray:
    return np.array([row[f"v{a}_mm_us" if velocity else f"{a}_mm"] for a in "xyz"], dtype=float)


def normal_crossing(track: list[dict], plane: dict, maximum_gap_us: float) -> dict | None:
    """First forward intersection within actual adjacent saved-state support."""
    origin, normal = np.array(plane["origin_mm"]), np.array(plane["normal"])
    for first, second in zip(track, track[1:]):
        gap = second["t_us"] - first["t_us"]
        serial = 8 * np.finfo(float).eps * max(abs(first["t_us"]), abs(second["t_us"]))
        if gap <= 0 or gap > maximum_gap_us + serial:
            continue
        a, b = float((state_vector(first) - origin) @ normal), float((state_vector(second) - origin) @ normal)
        if not a <= 0 <= b or b <= a:
            continue
        fraction = -a / (b - a)
        row = {key: float(first[key] + fraction * (second[key] - first[key])) for key in PROJECT_TIMED_STATE_FIELDS}
        if float(state_vector(row, True) @ normal) <= 0:
            continue
        row.update(particle_id=first["particle_id"], interpolation_fraction=fraction,
                   bracket_gap_us=gap, lower_raw_line=first.get("raw_line_number"),
                   upper_raw_line=second.get("raw_line_number"), lower_raw_path=first.get("raw_path"),
                   upper_raw_path=second.get("raw_path"), lower_raw_sha256=first.get("raw_sha256"),
                   upper_raw_sha256=second.get("raw_sha256"))
        return row
    return None


def time_variance_budget(first: dict[int, dict], second: dict[int, dict], declared_ids: set[int]) -> dict:
    """Var(tb)=Var(ta)+Var(tb-ta)+2Cov(ta,tb-ta), population ns²."""
    ids = sorted(declared_ids & first.keys() & second.keys())
    a = np.array([first[i]["t_us"] for i in ids]) * 1000
    b = np.array([second[i]["t_us"] for i in ids]) * 1000
    if not ids:
        return dict(matched_count=0, available_ids=[], missing_ids=sorted(declared_ids),
                    variance_a_ns2=None, variance_increment_ns2=None, twice_covariance_ns2=None,
                    variance_b_ns2=None, closure_residual_ns2=None)
    delta = b - a
    va, vd, vb = float(np.var(a)), float(np.var(delta)), float(np.var(b))
    cov2 = float(2 * np.mean((a - a.mean()) * (delta - delta.mean())))
    return dict(matched_count=len(ids), available_ids=ids, missing_ids=sorted(declared_ids - set(ids)),
                variance_a_ns2=va, variance_increment_ns2=vd, twice_covariance_ns2=cov2,
                variance_b_ns2=vb, closure_residual_ns2=vb - va - vd - cov2)


def aperture_accepts(x: float, y: float, width: float, shape: str, x_half_width: float | None) -> bool:
    """Closed geometric aperture boundary; width is radius or y half-width."""
    if shape == "circle":
        return x*x + y*y <= width*width
    if shape == "y_slit":
        return abs(y) <= width and (x_half_width is None or abs(x) <= x_half_width)
    raise ValueError("Unknown aperture shape")


def compute_crossing_statistics(rows: list[dict], mass: float, frame: dict | None = None) -> dict:
    result = compute_plane_statistics(rows, mass)
    time = np.array([r["t_us"] for r in rows])
    for name, low, high in (("central68_ns", .16, .84), ("central90_ns", .05, .95)):
        result[name] = float(np.diff(np.quantile(time, [low, high]))[0]*1000) if len(time) else None
    if frame:
        n, ex, ey, origin = (np.array(frame[key]) for key in ("normal", "e_x", "e_y", "origin_mm"))
        for axis, direction in (("x", ex), ("y", ey)):
            position = np.array([float((state_vector(r)-origin) @ direction) for r in rows])
            angle = np.array([math.degrees(math.atan2(float(state_vector(r, True) @ direction), float(state_vector(r, True) @ n))) for r in rows])
            result[f"sigma_local_{axis}_mm"] = float(np.std(position)) if rows else None
            result[f"sigma_local_theta_{axis}_deg"] = float(np.std(angle)) if rows else None
    return result
