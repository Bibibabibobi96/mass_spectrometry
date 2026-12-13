"""Analyze complete-cohort timing, focus response and declared losses from admitted events."""
from __future__ import annotations
import math
import statistics
from typing import Any
import numpy as np
from msplatform.contracts.particle_physics import kinetic_energy_ev
from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.analysis.peak_metrics import histogram_half_height_bin_span, peak_time_metrics


_CHAIN = (
    ("target_k", "target_k_phase_sample"),
    ("return_p2_entry", "return_p2_entry"),
    ("return_p2_pass", "return_p2_pass"),
    ("return_positive_mirror_turn", "return_positive_mirror_turn"),
    ("detector", "detector"),
)


_SELECTED_EVENT_KINDS = {
    "accelerator_safe_exit", "terminal", "detector_plane",
    "central_plane_directional", "prism_entry", "prism_pass",
    "p2_low_field_crossing", "fast_turn",
    *(kind for _, kind in _CHAIN),
}


_FIRST_BATCH_ABERRATION_STAGES = (
    ("accelerator_safe_exit", "accelerator_safe_exit", None),
    ("p1_target_pass", "prism_pass", 1),
    ("p2_entry", "prism_entry", 2),
    ("p2_pass", "prism_pass", 2),
    ("p2_low_field_crossing", "p2_low_field_crossing", None),
    ("target_k", "target_k_phase_sample", None),
    ("return_p2_entry", "return_p2_entry", None),
    ("return_p2_pass", "return_p2_pass", None),
    ("return_positive_mirror_turn", "return_positive_mirror_turn", None),
    ("detector", "detector", None),
)


def _finite_vector(value: Any, length: int, label: str) -> list[float]:
    if not isinstance(value, list) or len(value) != length:
        raise ModelContractError(f"{label} must contain {length} values")
    try:
        result = [float(item) for item in value]
    except (TypeError, ValueError) as error:
        raise ModelContractError(f"{label} must contain numeric values") from error
    if not all(math.isfinite(item) for item in result):
        raise ModelContractError(f"{label} must be finite")
    return result


def _require_current_time_peak_result(timing: dict[str, Any], label: str) -> dict[str, Any]:
    """Require the native common-zero KDE result and its own matching settings."""
    from msplatform.analysis.peak_metrics import AnalysisSettings

    contract = timing.get("analysis_contract")
    metadata = timing.get("analysis_metadata")
    if (timing.get("method_id") != "common_gaussian_kde_time_v2"
            or not isinstance(contract, dict)
            or contract.get("method_id") != timing["method_id"]
            or contract.get("resolution_definition") != "mean_tof_us/(2*direct_fwhm_tof_us)"
            or contract.get("time_basis") != "instrument_arrival_us_from_common_zero_birth"
            or not isinstance(contract.get("settings"), dict)
            or set(contract["settings"]) != set(AnalysisSettings.__dataclass_fields__)):
        raise ModelContractError(f"{label} requires current frozen KDE method and time reference")
    try:
        settings = AnalysisSettings(**contract["settings"]).to_dict()
    except (TypeError, ValueError) as error:
        raise ModelContractError(f"{label} has invalid KDE settings") from error
    expected_clock = {"kind": "common_zero_birth", "reference_time_us": 0.0,
                      "clock_qualification": "declared_by_analysis_contract"}
    if (timing.get("settings") != settings or not isinstance(metadata, dict)
            or metadata.get("method_id") != timing["method_id"]
            or metadata.get("settings") != settings
            or metadata.get("time_reference") != expected_clock):
        raise ModelContractError(f"{label} KDE settings or time reference do not match its contract")
    return contract


def _one(
    events: dict[tuple[str, int], list[dict[str, Any]]], kind: str, ion: int,
) -> dict[str, Any]:
    matches = events.get((kind, ion), [])
    if len(matches) != 1:
        raise ModelContractError(f"ion {ion} does not have exactly one {kind} event")
    return matches[0]


def _association(xs: list[float], ys: list[float], slope_unit: str) -> dict[str, Any]:
    if len(xs) != len(ys) or len(xs) < 2:
        raise ModelContractError("diagnostic vectors must contain at least two paired values")
    if not all(math.isfinite(value) for value in (*xs, *ys)):
        raise ModelContractError("diagnostic vectors contain a non-finite value")
    if min(xs) == max(xs):
        return {
            "status": "invariant_initial_z__association_not_defined",
            "slope": None,
            "slope_unit": slope_unit,
            "pearson_r": None,
            "r_squared": None,
        }
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    variance = sum((value - mx) ** 2 for value in xs)
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True)) / variance
    correlation = _pearson(xs, ys) if len(xs) >= 3 else None
    return {
        "status": "descriptive_linear_association",
        "slope": slope,
        "slope_unit": slope_unit,
        "pearson_r": correlation,
        "r_squared": None if correlation is None else correlation * correlation,
    }


def _pearson(xs: list[float], ys: list[float]) -> float | None:
    """Return the descriptive Pearson coefficient for finite paired values."""
    if len(xs) != len(ys) or len(xs) < 3:
        raise ModelContractError("correlation vectors are incomplete")
    if min(xs) == max(xs) or min(ys) == max(ys):
        return None
    mean_x, mean_y = sum(xs) / len(xs), sum(ys) / len(ys)
    covariance = sum(
        (x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=True)
    )
    variance_x = sum((x - mean_x) ** 2 for x in xs)
    variance_y = sum((y - mean_y) ** 2 for y in ys)
    if variance_x == 0.0 or variance_y == 0.0:
        return None
    return covariance / math.sqrt(variance_x * variance_y)


def _distribution(
    xs: list[float], ys: list[float], *, value_unit: str, slope_unit: str,
    include_histogram_span: bool = True,
) -> dict[str, Any]:
    result = {
        "sample_count": len(ys),
        "median": statistics.median(ys),
        "value_unit": value_unit,
        "range": [min(ys), max(ys)],
        "initial_z_association": _association(xs, ys, slope_unit),
    }
    if include_histogram_span:
        span, metadata = histogram_half_height_bin_span(ys, unit=value_unit)
        result.update(histogram_half_height_bin_span=span, histogram_analysis=metadata)
    return result


def _time_plane_distribution(
    xs: list[float], times_us: list[float], *, peak_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    result = _distribution(xs, times_us, value_unit="us", slope_unit="us/mm", include_histogram_span=False)
    result.update(peak_time_metrics(times_us, **(peak_context or {
        "mass_th": None, "analysis_contract": None, "cohort_role": None,
    })))
    return result


def _event_values(
    events: dict[tuple[str, int], list[dict[str, Any]]],
    kind: str,
    ids: list[int],
    field: str,
) -> list[float]:
    try:
        values = [float(_one(events, kind, ion)[field]) for ion in ids]
    except (KeyError, TypeError, ValueError) as error:
        raise ModelContractError(f"{kind} lacks finite numeric field {field}") from error
    if not all(math.isfinite(value) for value in values):
        raise ModelContractError(f"{kind}.{field} contains a non-finite value")
    return values


def _one_terminal_plane_event(
    events: dict[tuple[str, int], list[dict[str, Any]]],
    *,
    ion: int,
    kind: str,
    after_time_us: float,
) -> dict[str, Any]:
    matches = []
    for event in events.get((kind, ion), []):
        if float(event["t_us"]) <= after_time_us:
            continue
        if kind == "detector_plane" and event.get("direction_z") != -1:
            continue
        matches.append(event)
    if len(matches) != 1:
        raise ModelContractError(
            f"ion {ion} does not have exactly one terminal {kind} event after the positive mirror turn"
        )
    return matches[0]


def _terminal_plane_diagnostic(
    *,
    events: dict[tuple[str, int], list[dict[str, Any]]],
    hit_ids: list[int],
    hit_source_z: list[float],
    peak_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    turns = [_one(events, "return_positive_mirror_turn", ion) for ion in hit_ids]
    detector_plane = [
        _one_terminal_plane_event(
            events,
            ion=ion,
            kind="detector_plane",
            after_time_us=float(turn["t_us"]),
        )
        for ion, turn in zip(hit_ids, turns, strict=True)
    ]
    turn_times = [float(event["t_us"]) for event in turns]
    detector_times = [float(event["t_us"]) for event in detector_plane]
    detector_z = [float(event["z_mm"]) for event in detector_plane]
    if max(detector_z) - min(detector_z) > 1e-3:
        raise ModelContractError("detector diagnostic plane is not a fixed physical z plane")
    actual_detector_z = statistics.median(detector_z)
    detector_timing = _time_plane_distribution(hit_source_z, detector_times, peak_context=peak_context)
    return {
        "qualification": (
            "observed_positive_mirror_turn_and_detector_plane__"
            "diagnostic_only__not_detector_relocation_authority"
        ),
        "positive_mirror_turn": {
            "z": _distribution(
                hit_source_z,
                [float(event["z_mm"]) for event in turns],
                value_unit="mm",
                slope_unit="mm/mm",
            ),
            "absolute_time": _distribution(
                hit_source_z, turn_times, value_unit="us", slope_unit="us/mm",
            ),
        },
        "detector_plane": {
            "z_mm": actual_detector_z,
            "absolute_time": detector_timing,
            "increment_from_positive_mirror_turn": _distribution(
                hit_source_z,
                [value - start for value, start in zip(detector_times, turn_times, strict=True)],
                value_unit="us",
                slope_unit="us/mm",
            ),
        },
    }


def _central_plane_focus_history(
    *,
    events: dict[tuple[str, int], list[dict[str, Any]]],
    expected_ids: list[int],
    source_rows: dict[int, dict[str, float]],
    controlled_pair: dict[str, Any] | None,
    source_z_by_ion: dict[int, float],
    target_crossing_index: int,
    hit_ids: list[int],
    hit_source_z: list[float],
    peak_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    groups: dict[tuple[int, int], dict[int, dict[str, Any]]] = {}
    for ion in expected_ids:
        for event in events.get(("central_plane_directional", ion), []):
            identity = (int(event["n"]), int(event["direction_z"]))
            if ion in groups.setdefault(identity, {}):
                raise ModelContractError(
                    f"ion {ion} has duplicate central-plane identity {identity}"
                )
            groups[identity][ion] = event
    complete = []
    if len(hit_ids) >= 2:
        for (index, direction), group in sorted(groups.items()):
            if any(ion not in group for ion in hit_ids):
                continue
            times = [float(group[ion]["t_us"]) for ion in hit_ids]
            complete.append({
                "crossing_index": index,
                "direction_z": direction,
                "absolute_time": _distribution(
                    hit_source_z, times, value_unit="us", slope_unit="us/mm",
                ),
            })
    target_groups = [
        (direction, group)
        for (index, direction), group in groups.items()
        if index == target_crossing_index
    ]
    if len(target_groups) > 1:
        raise ModelContractError(
            "target central-plane crossing has more than one direction identity"
        )
    target_return: dict[str, Any]
    if target_groups:
        direction, group = target_groups[0]
        ids = [ion for ion in expected_ids if ion in group]
        if len(ids) >= 2:
            timing = _time_plane_distribution(
                [source_z_by_ion[ion] for ion in ids],
                [float(group[ion]["t_us"]) for ion in ids],
                peak_context=peak_context,
            )
            target_return = {
                "status": "observed",
                "crossing_index": target_crossing_index,
                "direction_z": direction,
                "reached_particle_count": len(ids),
                "fraction_of_source_cohort": len(ids) / len(expected_ids),
                "absolute_time": timing,
                "focus_residual_us_per_mm": timing["initial_z_association"]["slope"],
                "scope": (
                    "all_source_cohort_particles_reaching_this_z0_crossing__"
                    "no_detector_hit_filter"
                ),
            }
        else:
            target_return = {
                "status": "unavailable",
                "reason": "fewer_than_two_particles_reach_target_z0_crossing",
                "reached_particle_count": len(ids),
            }
    else:
        target_return = {
            "status": "unavailable",
            "reason": "target_z0_crossing_not_observed",
            "reached_particle_count": 0,
        }
    if controlled_pair is None:
        controlled_z_only = {
            "status": "unavailable",
            "reason": "controlled_focus_pair_not_declared",
            "qualification": "diagnostic_only__not_a_focus_gate",
        }
    else:
        negative = int(controlled_pair["negative_particle_id"])
        positive = int(controlled_pair["positive_particle_id"])
        controlled_ids = [negative, 1, positive]
        controlled_z_only = {
            "status": "unavailable",
            "reason": "controlled_triplet_not_observed_at_same_target_crossing",
            "particle_ids": controlled_ids,
            "crossing_index": target_crossing_index,
            "direction_z": target_return.get("direction_z"),
            "coordinate_unit": "mm",
            "time_unit": "us",
            "qualification": "controlled_z_only_three_point_diagnostic_only__not_a_focus_gate",
        }
        if target_groups and all(ion in target_groups[0][1] for ion in controlled_ids):
            direction, group = target_groups[0]
            z_negative = source_rows[negative]["z_mm"]
            z_center = source_rows[1]["z_mm"]
            z_positive = source_rows[positive]["z_mm"]
            t_negative = float(group[negative]["t_us"])
            t_center = float(group[1]["t_us"])
            t_positive = float(group[positive]["t_us"])
            controlled_z_only = {
                "status": "observed",
                "particle_ids": controlled_ids,
                "crossing_index": target_crossing_index,
                "direction_z": direction,
                "initial_z_mm": [z_negative, z_center, z_positive],
                "crossing_time_us": [t_negative, t_center, t_positive],
                "dt_d_initial_z_us_per_mm": (
                    (t_positive - t_negative) / (z_positive - z_negative)
                ),
                "second_order_center_deviation_us": (
                    (t_positive + t_negative) / 2.0 - t_center
                ),
                "coordinate_unit": "mm",
                "time_unit": "us",
                "scope": (
                    "same_energy_direction_x_y_mass_charge_birth_time__z_only_triplet__"
                    "same_target_return_crossing"
                ),
                "qualification": (
                    "controlled_z_only_three_point_diagnostic_only__not_a_focus_gate"
                ),
            }
    target_return["controlled_z_only_focus"] = controlled_z_only
    result = {
        "status": "observed" if complete or target_return["status"] == "observed" else "unavailable",
        "plane_z_mm": 0.0,
        "target_return_crossing": target_return,
        "complete_crossing_count": len(complete),
        "last_complete_crossing": complete[-1] if complete else None,
        "last_ten_complete_crossings": complete[-10:],
        "qualification": (
            "target_return_uses_all_particles_reaching_z0__history_is_detector_hit_conditioned__"
            "diagnostic_resolution_not_formal_qualification"
        ),
    }
    if not complete:
        result["history_reason"] = (
            "no_central_plane_directional_identity_covers_every_detector_hit"
        )
    return result


def _signed_detector_slope(times, span):
    return (times[2] - times[0]) / span


def _detector_focus_span(births, birth_axis):
    reference = births[1]
    fixed = ("species_id", "mass_kg", "charge_state", "charge_c", "time_s", "velocity_m_s")
    if len(birth_axis) != 3 or not math.isclose(math.hypot(*birth_axis), 1., rel_tol=0., abs_tol=1e-12):
        raise ModelContractError("detector focus birth axis must be a unit vector")
    offsets = [tuple(a - b for a, b in zip(row["position_m"], reference["position_m"], strict=True))
               for row in births]
    z = [math.fsum(a * b for a, b in zip(offset, birth_axis, strict=True)) for offset in offsets]
    if (not z[0] < 0. < z[2] or not math.isclose(z[0], -z[2], rel_tol=0., abs_tol=1e-15)
            or any(math.hypot(*(a - projection * b for a, b in zip(offset, birth_axis, strict=True))) > 1e-15
                   for offset, projection in zip(offsets, z, strict=True))
            or any(row["lineage_status"] != "primary_birth" or row["parent_particle_id"] is not None
                   or any(row[key] != reference[key] for key in fixed) for row in births)):
        raise ModelContractError("controlled detector focus requires symmetric original births along the declared axis")
    return z[2] - z[0]


def detector_focus_particle_ids(initial_states, *, reference_particle_id, half_span_mm: float,
                                birth_axis):
    """Order the original triplet along the resolved birth axis and check its authored half-span."""
    if type(half_span_mm) not in (int, float) or not math.isfinite(half_span_mm) or half_span_mm <= 0.:
        raise ModelContractError("authored detector focus half-span must be positive")
    if len(initial_states) != 3:
        raise ModelContractError("detector focus requires exactly the three original births")
    births = sorted(initial_states, key=lambda row: math.fsum(
        a * b for a, b in zip(row["position_m"], birth_axis, strict=True)))
    ids = tuple(row["particle_id"] for row in births)
    if len(set(ids)) != 3 or ids[1] != reference_particle_id:
        raise ModelContractError("detector focus requires the original reference at the center")
    span = _detector_focus_span(births, birth_axis)
    if not math.isclose(span * 1e3 / 2., half_span_mm, rel_tol=0., abs_tol=1e-12):
        raise ModelContractError("original detector births do not match the authored half-span")
    return ids


def measure_typed_detector_focus(data, *, particle_ids, frame_id, clock, detector_identity,
                                 birth_axis):
    """Measure signed time slope (us/mm) along the explicitly resolved birth axis.

    Consume the existing decoded SI particle product after Store admission. The
    caller supplies the frozen birth axis, source frame/clock and detector identity.
    A missing, duplicate, or wrong-surface hit is never a zero residual.
    """
    ids = tuple(particle_ids)
    if (len(ids) != 3 or len(set(ids)) != 3 or any(type(pid) is not int or pid <= 0 for pid in ids)
            or len(detector_identity) != 3 or not all(isinstance(v, str) and v for v in detector_identity)):
        raise ModelContractError("controlled typed detector focus identities are invalid")
    metadata = data["metadata"]
    integrity = data["data_integrity"]
    coverage = integrity.get("detector_observation", {})
    if (metadata.get("frame_id") != frame_id or metadata.get("clock") != clock
            or data["execution_status"] != "succeeded" or integrity.get("status") != "complete"
            or coverage.get("status") != "complete" or not set(ids) <= set(coverage.get("cohort_particle_ids", ()))):
        raise ModelContractError("typed detector focus requires a complete matched frame, clock and census")
    cohort = {row["particle_id"]: row for row in data["initial_states"]}
    if not set(ids) <= cohort.keys():
        raise ModelContractError("controlled typed detector focus original births are missing")
    births = [cohort[pid] for pid in ids]
    reference = births[1]
    span = _detector_focus_span(births, birth_axis)
    times = []
    for pid in ids:
        events = [row for row in data["events"] if row["particle_id"] == pid and row["event_kind"] == "detector"]
        terminal = [row for row in data["terminal_states"] if row["particle_id"] == pid]
        identity = ("component_id", "electrode_id", "surface_id")
        if (len(events) != 1 or len(terminal) != 1
                or terminal[0]["physical_outcome"] != "detected"
                or any(row["attribution_status"] != "known"
                       or tuple(row[key] for key in identity) != tuple(detector_identity)
                       for row in (*events, *terminal))
                or not math.isfinite(events[0]["time_s"])
                or not reference["time_s"] <= events[0]["time_s"] <= terminal[0]["time_s"]):
            raise ModelContractError("controlled typed detector focus requires one witnessed detector hit per birth")
        times.append(events[0]["time_s"])
    return _signed_detector_slope(times, span) * 1e3



def _first_inward_plane_crossing(data, *, particle_id, plane, contains, birth_time_s):
    """Select one first accepted passive crossing, independent of cohort and terminal cause."""
    terminal = [row for row in data["terminal_states"] if row["particle_id"] == particle_id]
    if len(terminal) != 1 or not math.isfinite(birth_time_s) or not math.isfinite(terminal[0]["time_s"]):
        return None
    times = []
    for row in data["events"]:
        if (row["particle_id"] != particle_id or row["event_kind"] != "observation"
                or row["surface_id"] != plane["surface_id"] or row["component_id"] != plane["instance_id"]
                or row["electrode_id"] is not None or row["attribution_status"] != "known"
                or row["crossing_direction"] != -1
                or row["attribution_method"] != "accepted_step_linear_interpolation"
                or sum(v*n for v, n in zip(row["velocity_m_s"], plane["normal"], strict=True)) >= 0.
                or not contains(tuple(v * 1000 for v in row["position_m"]))):
            continue
        time_s = row["time_s"]
        if not math.isfinite(time_s) or not birth_time_s <= time_s <= terminal[0]["time_s"]:
            return None
        times.append(time_s)
    if times:
        first = min(times)
        if times.count(first) == 1:
            return first
    return None


def measure_incident_plane_focus(data, *, particle_ids, frame_id, clock, plane, contains, birth_axis):
    """Measure one inward finite-aperture crossing per birth, not a detector hit."""
    ids = tuple(particle_ids)
    metadata = data["metadata"]
    if (len(ids) != 3 or len(set(ids)) != 3
            or metadata.get("frame_id") != frame_id or plane["frame_id"] != frame_id
            or metadata.get("clock") != clock or data["execution_status"] != "succeeded"
            or data["data_integrity"].get("status") != "complete"):
        raise ModelContractError("incident-plane TOF requires a complete matched cohort, frame and clock")
    births = {row["particle_id"]: row for row in data["initial_states"]}
    if not set(ids) <= births.keys():
        raise ModelContractError("incident-plane TOF requires the original births")
    span = _detector_focus_span([births[pid] for pid in ids], birth_axis)
    times = []
    missing = []
    for pid in ids:
        birth = births[pid]["time_s"]
        crossing = _first_inward_plane_crossing(data, particle_id=pid, plane=plane, contains=contains, birth_time_s=birth)
        if crossing is None:
            missing.append(pid)
        else:
            times.append(crossing - birth)
    if missing:
        raise ModelContractError(f"incident-plane TOF needs one inward aperture crossing per birth; missing or ambiguous IDs {missing}")
    return times, _signed_detector_slope(times, span) * 1e3


def _controlled_detector_focus(
    *,
    pair: dict[str, Any] | None,
    source_rows: dict[int, dict[str, float]],
    events: dict[tuple[str, int], list[dict[str, Any]]],
    terminal_codes: dict[int, int],
) -> dict[str, Any] | None:
    """Measure detector dt/dz from the frozen centre-state -z/+z pair."""
    if pair is None:
        return None
    try:
        negative = int(pair["negative_particle_id"])
        positive = int(pair["positive_particle_id"])
        declared_span = float(pair["coordinate_span_mm"])
    except (KeyError, TypeError, ValueError) as error:
        raise ModelContractError("controlled focus pair metadata is incomplete") from error
    if (
        pair.get("coordinate") != "z_mm"
        or negative == positive
        or negative not in source_rows
        or positive not in source_rows
        or not math.isfinite(declared_span)
        or declared_span <= 0.0
    ):
        raise ModelContractError("controlled focus pair metadata is invalid")
    negative_state, positive_state = source_rows[negative], source_rows[positive]
    center_state = source_rows.get(1)
    fixed = (
        "tob_us", "mass_th", "charge_e", "kinetic_energy_ev", "x_mm", "y_mm",
        "direction_x", "direction_y", "direction_z",
    )
    actual_span = positive_state["z_mm"] - negative_state["z_mm"]
    if (
        any(negative_state[name] != positive_state[name] for name in fixed)
        or center_state is None
        or any(negative_state[name] != center_state[name] for name in fixed)
        or not math.isclose(actual_span, declared_span, rel_tol=0.0, abs_tol=1e-12)
        or not math.isclose(
            (positive_state["z_mm"] + negative_state["z_mm"]) / 2.0,
            center_state["z_mm"], rel_tol=0.0, abs_tol=1e-12,
        )
    ):
        raise ModelContractError(
            "controlled focus pair changes variables other than initial z"
        )
    triplet_ids = [negative, 1, positive]
    triplet_initial_z = [
        negative_state["z_mm"], center_state["z_mm"], positive_state["z_mm"],
    ]
    triplet_terminal_codes = [terminal_codes[ion] for ion in triplet_ids]
    common = {
        # Keep the original endpoint-only fields for existing focus consumers.
        "particle_ids": [negative, positive],
        "initial_z_mm": [negative_state["z_mm"], positive_state["z_mm"]],
        "initial_z_span_mm": actual_span,
        "terminal_codes": [terminal_codes[negative], terminal_codes[positive]],
        "three_point_particle_ids": triplet_ids,
        "three_point_initial_z_mm": triplet_initial_z,
        "three_point_terminal_codes": triplet_terminal_codes,
        "three_point_scope": (
            "same_energy_direction_x_y_mass_charge_birth_time__z_only_triplet"
        ),
        "three_point_qualification": (
            "controlled_z_only_three_point_detector_diagnostic_only__not_a_focus_gate"
        ),
        "scope": "same_energy_direction_x_y_mass_charge_birth_time__z_only_pair",
        "qualification": "controlled_first_order_detector_focus_diagnostic_only",
    }
    if any(code != 1 for code in triplet_terminal_codes):
        return {
            "status": "unavailable",
            "reason": "one_or_both_controlled_z_particles_did_not_reach_detector",
            **common,
        }
    triplet_times = [
        float(_one(events, "detector", ion)["t_us"]) for ion in triplet_ids
    ]
    endpoint_times = [triplet_times[0], triplet_times[2]]
    return {
        "status": "observed",
        **common,
        "detector_time_us": endpoint_times,
        "center_detector_time_us": triplet_times[1],
        "three_point_detector_time_us": triplet_times,
        "dt_d_initial_z_us_per_mm": (
            _signed_detector_slope(triplet_times, actual_span)
        ),
        "second_order_center_deviation_us": (
            (triplet_times[2] + triplet_times[0]) / 2.0 - triplet_times[1]
        ),
    }


def _controlled_slow_energy_response(
    *,
    pair: dict[str, Any] | None,
    source_rows: dict[int, dict[str, float]],
    events: dict[tuple[str, int], list[dict[str, Any]]],
    terminal_codes: dict[int, int],
) -> dict[str, Any] | None:
    """Measure stage timing versus release slow-energy with one N=3 triplet."""
    if pair is None:
        return None
    try:
        negative = int(pair["negative_particle_id"])
        positive = int(pair["positive_particle_id"])
        declared_span = float(pair["coordinate_span_ev"])
        half_span_per_charge = float(pair["half_span_ev_per_charge"])
    except (KeyError, TypeError, ValueError) as error:
        raise ModelContractError(
            "controlled slow-energy pair metadata is incomplete"
        ) from error
    if (
        pair.get("coordinate") != "release_slow_y_kinetic_energy_ev"
        or negative == positive
        or negative not in source_rows
        or positive not in source_rows
        or 1 not in source_rows
        or not math.isfinite(declared_span)
        or not math.isfinite(half_span_per_charge)
        or declared_span <= 0.0
        or half_span_per_charge <= 0.0
    ):
        raise ModelContractError("controlled slow-energy pair metadata is invalid")
    negative_state = source_rows[negative]
    center_state = source_rows[1]
    positive_state = source_rows[positive]
    fixed = (
        "tob_us", "mass_th", "charge_e", "x_mm", "y_mm", "z_mm",
        "direction_x", "direction_y", "direction_z",
    )
    energies = [
        negative_state["kinetic_energy_ev"],
        center_state["kinetic_energy_ev"],
        positive_state["kinetic_energy_ev"],
    ]
    actual_span = energies[2] - energies[0]
    expected_span = 2.0 * half_span_per_charge * abs(center_state["charge_e"])
    if (
        any(
            negative_state[name] != center_state[name]
            or positive_state[name] != center_state[name]
            for name in fixed
        )
        or not math.isclose(actual_span, declared_span, rel_tol=0.0, abs_tol=1e-12)
        or not math.isclose(actual_span, expected_span, rel_tol=0.0, abs_tol=1e-12)
        or not math.isclose(
            (energies[2] + energies[0]) / 2.0,
            energies[1], rel_tol=0.0, abs_tol=1e-12,
        )
    ):
        raise ModelContractError(
            "controlled slow-energy pair changes variables other than kinetic energy"
        )
    if (
        center_state["direction_x"] != 0.0
        or center_state["direction_z"] != 0.0
        or not math.isclose(
            abs(center_state["direction_y"]), 1.0, rel_tol=0.0, abs_tol=1e-12,
        )
    ):
        raise ModelContractError(
            "controlled slow-y energy response requires a y-aligned centre direction"
        )
    particle_ids = [negative, 1, positive]
    stage_time_response: dict[str, Any] = {}
    for label, kind in (("accelerator_safe_exit", "accelerator_safe_exit"), *_CHAIN):
        matches = [events.get((kind, ion), []) for ion in particle_ids]
        if any(len(values) != 1 for values in matches):
            stage_time_response[label] = {
                "status": "unavailable",
                "reason": "controlled_triplet_event_not_observed_exactly_once",
                "event_counts": [len(values) for values in matches],
            }
            continue
        times = [float(values[0]["t_us"]) for values in matches]
        stage_time_response[label] = {
            "status": "observed",
            "times_us": times,
            "dt_d_release_slow_energy_us_per_ev": (
                (times[2] - times[0]) / actual_span
            ),
            "second_order_center_deviation_us": (
                (times[2] + times[0]) / 2.0 - times[1]
            ),
        }
    return {
        "status": "observed",
        "particle_ids": particle_ids,
        "release_slow_energy_ev": energies,
        "release_slow_energy_span_ev": actual_span,
        "half_span_ev_per_charge": half_span_per_charge,
        "terminal_codes": [terminal_codes[ion] for ion in particle_ids],
        "coordinate_unit": "eV",
        "time_unit": "us",
        "stage_time_response": stage_time_response,
        "scope": (
            "same_position_direction_mass_charge_birth_time__"
            "release_slow_y_energy_only_triplet"
        ),
        "qualification": (
            "controlled_slow_energy_three_point_diagnostic_only__"
            "not_a_resolution_gate"
        ),
    }


def _controlled_transverse_x_response(
    *,
    pair: dict[str, Any] | None,
    source_rows: dict[int, dict[str, float]],
    events: dict[tuple[str, int], list[dict[str, Any]]],
    terminal_codes: dict[int, int],
) -> dict[str, Any] | None:
    """Measure odd and even timing response from the centre-state -x/0/+x triplet."""
    if pair is None:
        return None
    try:
        negative = int(pair["negative_particle_id"])
        positive = int(pair["positive_particle_id"])
        declared_span = float(pair["coordinate_span_mm"])
    except (KeyError, TypeError, ValueError) as error:
        raise ModelContractError(
            "controlled transverse-x pair metadata is incomplete"
        ) from error
    if (
        pair.get("coordinate") != "x_mm"
        or negative == positive
        or negative not in source_rows
        or positive not in source_rows
        or 1 not in source_rows
        or not math.isfinite(declared_span)
        or declared_span <= 0.0
    ):
        raise ModelContractError("controlled transverse-x pair metadata is invalid")
    negative_state = source_rows[negative]
    center_state = source_rows[1]
    positive_state = source_rows[positive]
    fixed = (
        "tob_us", "mass_th", "charge_e", "kinetic_energy_ev", "y_mm", "z_mm",
        "direction_x", "direction_y", "direction_z",
    )
    positions = [negative_state["x_mm"], center_state["x_mm"], positive_state["x_mm"]]
    actual_span = positions[2] - positions[0]
    if (
        any(
            negative_state[name] != center_state[name]
            or positive_state[name] != center_state[name]
            for name in fixed
        )
        or not math.isclose(actual_span, declared_span, rel_tol=0.0, abs_tol=1e-12)
        or not math.isclose(
            (positions[2] + positions[0]) / 2.0,
            positions[1], rel_tol=0.0, abs_tol=1e-12,
        )
    ):
        raise ModelContractError(
            "controlled transverse-x pair changes variables other than initial x"
        )
    particle_ids = [negative, 1, positive]
    stage_time_response: dict[str, Any] = {}
    for label, kind in (("accelerator_safe_exit", "accelerator_safe_exit"), *_CHAIN):
        matches = [events.get((kind, ion), []) for ion in particle_ids]
        if any(len(values) != 1 for values in matches):
            stage_time_response[label] = {
                "status": "unavailable",
                "reason": "controlled_triplet_event_not_observed_exactly_once",
                "event_counts": [len(values) for values in matches],
            }
            continue
        times = [float(values[0]["t_us"]) for values in matches]
        stage_time_response[label] = {
            "status": "observed",
            "times_us": times,
            "odd_dt_d_initial_x_us_per_mm": (
                (times[2] - times[0]) / actual_span
            ),
            "even_center_deviation_us": (
                (times[2] + times[0]) / 2.0 - times[1]
            ),
        }
    return {
        "status": "observed",
        "particle_ids": particle_ids,
        "initial_x_mm": positions,
        "initial_x_span_mm": actual_span,
        "terminal_codes": [terminal_codes[ion] for ion in particle_ids],
        "coordinate_unit": "mm",
        "time_unit": "us",
        "stage_time_response": stage_time_response,
        "scope": (
            "same_y_z_energy_direction_mass_charge_birth_time__initial_x_only_triplet"
        ),
        "qualification": (
            "controlled_transverse_x_three_point_diagnostic_only__"
            "not_a_resolution_gate"
        ),
    }


def _controlled_first_batch_stage_response(
    *,
    coordinate: str,
    coordinate_unit: str,
    particle_ids: list[int],
    coordinate_values: list[float],
    events: dict[tuple[str, int], list[dict[str, Any]]],
) -> dict[str, Any]:
    """Report the same real-event timing response for one controlled triplet."""
    span = coordinate_values[2] - coordinate_values[0]
    if len(particle_ids) != 3 or len(coordinate_values) != 3 or span <= 0.0:
        raise ModelContractError("controlled first-batch triplet is invalid")
    response_unit = f"us/{coordinate_unit}"
    stages: dict[str, Any] = {}
    previous_label: str | None = None
    previous_response: tuple[float, float] | None = None
    for label, kind, prism_number in _FIRST_BATCH_ABERRATION_STAGES:
        matches = []
        for ion in particle_ids:
            candidates = events.get((kind, ion), [])
            if prism_number is not None:
                candidates = [
                    event for event in candidates
                    if int(event.get("n", 0)) == prism_number
                ]
            matches.append(candidates)
        counts = [len(values) for values in matches]
        if any(count != 1 for count in counts):
            stages[label] = {
                "status": "unavailable",
                "reason": "controlled_triplet_event_not_observed_exactly_once",
                "event_counts": counts,
                "increment_from_previous_stage": {
                    "status": "unavailable",
                    "previous_stage": previous_label,
                    "reason": "one_or_both_adjacent_stage_responses_are_unavailable",
                },
            }
            previous_label, previous_response = label, None
            continue
        times = [float(values[0]["t_us"]) for values in matches]
        first_order = (times[2] - times[0]) / span
        even = (times[2] + times[0]) / 2.0 - times[1]
        if previous_label is None:
            increment: dict[str, Any] = {
                "status": "not_applicable", "previous_stage": None,
            }
        elif previous_response is None:
            increment = {
                "status": "unavailable",
                "previous_stage": previous_label,
                "reason": "previous_stage_response_is_unavailable",
            }
        else:
            increment = {
                "status": "observed",
                "previous_stage": previous_label,
                "first_order_time_response_delta": first_order - previous_response[0],
                "first_order_time_response_delta_unit": response_unit,
                "even_center_deviation_delta_us": even - previous_response[1],
                "definition": "current_stage_time_response_minus_previous_stage_time_response",
            }
        stages[label] = {
            "status": "observed",
            "times_us": times,
            "first_order_time_response": first_order,
            "first_order_time_response_unit": response_unit,
            "even_center_deviation_us": even,
            "increment_from_previous_stage": increment,
        }
        previous_label, previous_response = label, (first_order, even)
    return {
        "coordinate": coordinate,
        "coordinate_values": coordinate_values,
        "coordinate_unit": coordinate_unit,
        "particle_ids": particle_ids,
        "stages": stages,
    }


def _controlled_position_stage_responses(
    *,
    pairs: list[dict[str, Any]],
    source_rows: dict[int, dict[str, float]],
    events: dict[tuple[str, int], list[dict[str, Any]]],
) -> dict[str, Any]:
    """Report every receipt-declared position pair fully present in this cohort."""
    responses: dict[str, Any] = {}
    for pair in pairs:
        try:
            name = str(pair["name"])
            coordinate = str(pair["coordinate"])
            negative = int(pair["negative_particle_id"])
            positive = int(pair["positive_particle_id"])
        except (KeyError, TypeError, ValueError) as error:
            raise ModelContractError(
                "controlled position-pair metadata is incomplete"
            ) from error
        if coordinate not in {"x_mm", "y_mm", "z_mm"} or not name:
            raise ModelContractError(
                "controlled position-pair coordinate is invalid"
            )
        if not {1, negative, positive}.issubset(source_rows):
            continue
        particle_ids = [negative, 1, positive]
        coordinate_values = [
            source_rows[ion][coordinate] for ion in particle_ids
        ]
        responses[name] = {
            "scope": pair.get("scope"),
            **_controlled_first_batch_stage_response(
                coordinate=coordinate.removesuffix("_mm"),
                coordinate_unit="mm",
                particle_ids=particle_ids,
                coordinate_values=coordinate_values,
                events=events,
            ),
        }
    return responses


def _joint_initial_state_timing(
    source_rows: dict[int, dict[str, float]],
    events: dict[tuple[str, int], list[dict[str, Any]]], hit_ids: list[int],
    *, include_z_polynomial: bool = False,
) -> dict[str, Any]:
    """Descriptive partial associations; not causal or additive peak widths."""
    names = ("initial_y_mm", "initial_z_mm", "release_slow_energy_ev", "initial_x_squared_mm2")
    units = ("us/mm", "us/mm", "us/eV", "us/mm2")
    z_origin = None
    if include_z_polynomial:
        # Use every frozen source state, including losses; this is a coordinate
        # origin, not a fitted focus or a survivor-selected reference position.
        z_origin = statistics.mean(state["z_mm"] for state in source_rows.values()) if source_rows else None
        names = ("initial_y_mm", "initial_z_offset_mm", "release_slow_energy_ev",
                 "initial_x_squared_mm2", "initial_z_offset_squared_mm2", "initial_z_offset_cubed_mm3")
        units += ("us/mm2", "us/mm3")
    rows, times = [], []
    for ion in hit_ids:
        state = source_rows[ion]
        direction_squared = sum(state[f"direction_{axis}"] ** 2 for axis in "xyz")
        if not math.isfinite(direction_squared) or direction_squared <= 0.0:
            raise ModelContractError("joint timing regression has an invalid source direction")
        energy = state["kinetic_energy_ev"] * state["direction_y"] ** 2 / direction_squared
        z = state["z_mm"] if z_origin is None else state["z_mm"] - z_origin
        row = [state["y_mm"], z, energy, state["x_mm"] ** 2]
        rows.append(row + [z ** 2, z ** 3] if include_z_polynomial else row)
        times.append(float(_one(events, "detector", ion)["t_us"]) - state["tob_us"])
    result = {
        "sample_count": len(hit_ids), "particle_ids": hit_ids, "predictors": list(names),
        "response": "detector_time_minus_source_birth_time_us",
        "scope": "all_detector_hits_with_complete_event_chain__survivor_conditioned",
        "qualification": "descriptive_joint_association_only__not_causal__not_additive_fwhm",
    }
    if include_z_polynomial:
        result["z_expansion_origin"] = {
            "z_mm": z_origin, "basis": "arithmetic_mean_of_all_frozen_source_states",
            "source_particle_count": len(source_rows), "offset_definition": "initial_z_mm_minus_z_origin_mm",
            "interpretation": "Sample reference, not nominal center. Linear/quadratic coefficients depend on origin; predictions and cubic coefficient are translation invariant.",
        }
    if len(hit_ids) <= len(names) + 1:
        return {**result, "status": "unavailable", "reason": "insufficient_residual_degrees_of_freedom"}
    matrix, response = np.asarray(rows, dtype=float), np.asarray(times, dtype=float)
    if not np.isfinite(matrix).all() or not np.isfinite(response).all():
        raise ModelContractError("joint timing regression contains non-finite data")
    means = matrix.mean(axis=0)
    centered = matrix - means
    scales = np.sqrt(np.mean(centered ** 2, axis=0))
    if np.any(scales == 0.0):
        return {**result, "status": "unavailable", "reason": "invariant_predictor"}
    design = np.column_stack((np.ones(len(hit_ids)), centered / scales))
    fit, _, rank, singular = np.linalg.lstsq(design, response - response.mean(), rcond=None)
    result["design_rank"] = int(rank)
    if rank != len(names) + 1:
        return {**result, "status": "unavailable", "reason": "rank_deficient_predictors"}
    residual = response - response.mean() - design @ fit
    total_squared = float(np.sum((response - response.mean()) ** 2))
    return {
        **result, "status": "observed", "method": "centered_scaled_ordinary_least_squares",
        "predictor_means": dict(zip(names, means.tolist(), strict=True)),
        "response_mean_us": float(response.mean()),
        "coefficients": {name: {"value": float(value), "unit": unit}
                         for name, value, unit in zip(names, fit[1:] / scales, units, strict=True)},
        "scaled_design_condition": float(singular[0] / singular[-1]),
        "r_squared": None if total_squared == 0.0 else 1.0 - float(residual @ residual) / total_squared,
        "residual_standard_deviation_us": float(np.std(residual, ddof=len(names) + 1)),
        "residual_degrees_of_freedom": len(hit_ids) - len(names) - 1,
        "interpretation": "Survivor-conditioned partial associations; omitted variables remain. No FWHM components are inferred or summed.",
    }


def _controlled_fast_turn_history(
    events: dict[tuple[str, int], list[dict[str, Any]]],
    slow_response: dict[str, Any] | None, x_response: dict[str, Any] | None,
) -> dict[str, Any]:
    """Reuse validated controlled triplets at matching real turn identities."""
    result = {}
    for name, control in (("release_slow_energy", slow_response), ("initial_x", x_response)):
        if control is None:
            result[name] = {"status": "unavailable", "reason": "controlled_triplet_not_present"}
            continue
        ids = control["particle_ids"]
        indexed = []
        for ion in ids:
            by_turn = {}
            for event in events.get(("fast_turn", ion), []):
                if "n" not in event or "z_mm" not in event:
                    raise ModelContractError("fast-turn response lacks n or z_mm")
                z = float(event["z_mm"])
                if not math.isfinite(z) or z == 0.0:
                    raise ModelContractError("fast-turn response has an invalid mirror side")
                key = (int(event["n"]), 1 if z > 0.0 else -1)
                by_turn.setdefault(key, []).append(event)
            indexed.append(by_turn)
        keys = sorted(set().union(*(set(values) for values in indexed)))
        samples, previous = [], None
        for n, direction in keys:
            matches = [values.get((n, direction), []) for values in indexed]
            counts = [len(values) for values in matches]
            sample = {"n": n, "turn_side_z": direction}
            if counts != [1, 1, 1]:
                samples.append({**sample, "status": "unavailable", "event_counts": counts})
                previous = None
                continue
            times = [float(values[0]["t_us"]) for values in matches]
            if not all(math.isfinite(value) for value in times):
                raise ModelContractError("fast-turn response contains non-finite time")
            even = (times[2] + times[0]) / 2.0 - times[1]
            if name == "release_slow_energy":
                value = (times[2] - times[0]) / control["release_slow_energy_span_ev"]
                field, unit = "dt_d_release_slow_energy_us_per_ev", "us/eV"
            else:
                positions = control["initial_x_mm"]
                squared_span = (positions[2] ** 2 + positions[0] ** 2) / 2.0 - positions[1] ** 2
                value = even / squared_span
                field, unit = "even_dt_per_initial_x_squared_us_per_mm2", "us/mm2"
            sample.update({"status": "observed", field: value, "response_unit": unit,
                           "even_center_deviation_us": even})
            center = matches[1][0]
            sample["center_t_us"] = float(center["t_us"])
            sample["center_position_mm"] = {
                axis: float(center[f"{axis}_mm"]) for axis in "xyz"
                if f"{axis}_mm" in center
            }
            sample["increment_from_previous_turn"] = (
                {"status": "unavailable", "reason": "no_adjacent_complete_previous_turn"}
                if previous is None or n != previous[0] + 1 else
                {"status": "observed", "response_delta": value - previous[1],
                 "even_center_deviation_delta_us": even - previous[2]}
            )
            samples.append(sample)
            previous = (n, value, even)
        result[name] = {"status": "observed" if keys else "unavailable",
                        "reason": None if keys else "fast_turn_events_not_logged",
                        "particle_ids": ids, "samples": samples}
    return {"qualification": "controlled_triplet_timing_diagnostic_only__not_additive_fwhm",
            "event_identity": "fast_turn_n_and_sign_of_logged_z_mm__not_velocity_direction", **result}


def analyze_source_z_energy_timing_events(
    *, source_rows: dict[int, dict[str, float]],
    events: dict[tuple[str, int], list[dict[str, Any]]],
    cohort: dict[str, Any], source_evidence: dict[str, Any],
    log_evidence: list[dict[str, Any]], completion_evidence: dict[str, Any],
    collision_loss_diagnostic: dict[str, Any],
    controlled_pair: dict[str, Any] | None = None,
    controlled_slow_energy_pair: dict[str, Any] | None = None,
    controlled_transverse_x_pair: dict[str, Any] | None = None,
    controlled_position_pairs: list[dict[str, Any]] | None = None,
    controlled_slow_energy_pairs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Analyze completed canonical data; loaders own sealing/source verification."""
    particle_count = int(cohort["expected_particle_count"])
    expected_ids = list(range(1, particle_count + 1))
    if (particle_count <= 1 or cohort.get("event_integrity_passed") is not True
            or cohort.get("observed_particle_ids") != expected_ids
            or sorted(source_rows) != expected_ids):
        raise ModelContractError("diagnostic requires complete ordered source/event evidence")
    source_charges = {state.get("charge_e") for state in source_rows.values()}
    peak_context = {
        "mass_th": cohort.get("particle_mass_th"),
        "charge_state": next(iter(source_charges)) if len(source_charges) == 1 else None,
        "analysis_contract": cohort.get("peak_analysis_contract"),
        "cohort_role": cohort.get("cohort_role"),
    }
    controlled_position_pairs = controlled_position_pairs or []

    terminal_codes: dict[int, int] = {}
    for ion in expected_ids:
        terminal = _one(events, "terminal", ion)
        code = int(terminal.get("splat", 0))
        if code not in (-1, 1, 2, 4, 5):
            raise ModelContractError(f"ion {ion} has unsupported terminal class {code}")
        terminal_codes[ion] = code
        _one(events, "accelerator_safe_exit", ion)
    hit_ids = [ion for ion in expected_ids if terminal_codes[ion] == 1]
    loss_ids = [ion for ion in expected_ids if terminal_codes[ion] != 1]
    electrode_collision_ids = [ion for ion in expected_ids if terminal_codes[ion] == -1]
    if (
        len(electrode_collision_ids) != cohort.get("electrode_collision_count")
        or len(hit_ids) != cohort.get("detector_hit_count")
    ):
        raise ModelContractError("raw terminal classes disagree with the flight observation")
    controlled_detector_focus = _controlled_detector_focus(
        pair=controlled_pair,
        source_rows=source_rows,
        events=events,
        terminal_codes=terminal_codes,
    )
    controlled_slow_energy_response = _controlled_slow_energy_response(
        pair=controlled_slow_energy_pair,
        source_rows=source_rows,
        events=events,
        terminal_codes=terminal_codes,
    )
    if controlled_slow_energy_pairs is not None and (
        not isinstance(controlled_slow_energy_pairs, list)
        or any(not isinstance(pair, dict) for pair in controlled_slow_energy_pairs)
    ):
        raise ModelContractError("controlled slow-energy pairs must be a list of objects")
    controlled_slow_energy_responses = [
        _controlled_slow_energy_response(
            pair=pair, source_rows=source_rows, events=events, terminal_codes=terminal_codes,
        )
        for pair in controlled_slow_energy_pairs or []
    ]
    controlled_transverse_x_response = _controlled_transverse_x_response(
        pair=controlled_transverse_x_pair,
        source_rows=source_rows,
        events=events,
        terminal_codes=terminal_codes,
    )
    controlled_position_responses = _controlled_position_stage_responses(
        pairs=controlled_position_pairs,
        source_rows=source_rows,
        events=events,
    )
    for ion in hit_ids:
        for _, kind in _CHAIN:
            _one(events, kind, ion)
    for ion in loss_ids:
        for _, kind in _CHAIN:
            if len(events.get((kind, ion), [])) > 1:
                raise ModelContractError(f"loss ion {ion} has duplicate {kind} events")

    all_source_z = [source_rows[ion]["z_mm"] for ion in expected_ids]
    hit_source_z = [source_rows[ion]["z_mm"] for ion in hit_ids]
    safe_exit_time_all = _event_values(events, "accelerator_safe_exit", expected_ids, "t_us")
    safe_exit_axial_energy_all = [
        kinetic_energy_ev(
            source_rows[ion]["mass_th"], 0.0, 0.0,
            float(_one(events, "accelerator_safe_exit", ion)["vz_mm_us"]) * 1000.0,
        )
        for ion in expected_ids
    ]
    enough_detector_hits = len(hit_ids) >= 2
    safe_exit_time_hits = _event_values(events, "accelerator_safe_exit", hit_ids, "t_us")

    detector_slope: float | None = None
    stages: dict[str, Any] = {}
    if enough_detector_hits:
        previous_label = "accelerator_safe_exit"
        previous_times = safe_exit_time_hits
        for label, kind in _CHAIN:
            times = _event_values(events, kind, hit_ids, "t_us")
            absolute = _distribution(
                hit_source_z, times, value_unit="us", slope_unit="us/mm",
            )
            increments = [value - previous for value, previous in zip(times, previous_times, strict=True)]
            increment = _distribution(
                hit_source_z, increments, value_unit="us", slope_unit="us/mm",
            )
            stages[label] = {
                "absolute_time": absolute,
                "increment_from_previous_event": {
                    "previous_event": previous_label,
                    **increment,
                },
            }
            previous_label, previous_times = label, times
            if label == "detector":
                detector_slope = absolute["initial_z_association"]["slope"]
        for stage in stages.values():
            incremental_slope = stage["increment_from_previous_event"]["initial_z_association"]["slope"]
            stage["increment_from_previous_event"]["signed_fraction_of_detector_dt_dz"] = (
                None if detector_slope in (None, 0.0) or incremental_slope is None
                else incremental_slope / detector_slope
            )
    else:
        stages = {
            label: {"status": "unavailable", "reason": "fewer_than_two_detector_hits"}
            for label, _ in _CHAIN
        }

    p2_y = _event_values(events, "return_p2_pass", hit_ids, "y_mm")
    p2_vy = _event_values(events, "return_p2_pass", hit_ids, "vy_mm_us")
    p2_vz = _event_values(events, "return_p2_pass", hit_ids, "vz_mm_us")
    p2_angle = [math.degrees(math.atan2(vy, vz)) for vy, vz in zip(p2_vy, p2_vz, strict=True)]
    positive_turn_z = _event_values(events, "return_positive_mirror_turn", hit_ids, "z_mm")
    event_coverage = {
        kind: sum(len(events.get((kind, ion), [])) for ion in expected_ids)
        for kind in sorted(_SELECTED_EVENT_KINDS)
    }
    terminal_code_histogram = {
        str(code): sum(value == code for value in terminal_codes.values())
        for code in (-1, 1, 2, 4, 5)
        if any(value == code for value in terminal_codes.values())
    }
    target_slope = (
        stages["target_k"]["absolute_time"]["initial_z_association"]["slope"]
        if enough_detector_hits else None
    )
    downstream_fraction = (
        None if detector_slope in (None, 0.0) or target_slope is None
        else (detector_slope - target_slope) / detector_slope
    )
    terminal_plane_diagnostic = (
        _terminal_plane_diagnostic(
            events=events,
            hit_ids=hit_ids,
            hit_source_z=hit_source_z,
            peak_context=peak_context,
        )
        if enough_detector_hits else {
            "status": "unavailable", "reason": "fewer_than_two_detector_hits",
        }
    )
    target_crossing_indices = {
        int(event["half_cycles"])
        for ion in expected_ids
        for event in events.get(("target_k_phase_sample", ion), [])
    }
    if len(target_crossing_indices) != 1:
        raise ModelContractError(
            "target-K events do not define one central-plane crossing index"
        )
    central_plane_focus_history = _central_plane_focus_history(
        events=events,
        expected_ids=expected_ids,
        source_rows=source_rows,
        controlled_pair=controlled_pair,
        source_z_by_ion={ion: source_rows[ion]["z_mm"] for ion in expected_ids},
        target_crossing_index=next(iter(target_crossing_indices)),
        hit_ids=hit_ids,
        hit_source_z=hit_source_z,
        peak_context=peak_context,
    )

    return {
        "schema_version": 1,
        "role": "mrtof_source_z_energy_timing_diagnostic",
        "status": "candidate_diagnostic",
        "qualification": "descriptive_transfer_diagnostic_only__not_causal__not_resolution_qualification",
        "cohort": {
            "particle_count": particle_count,
            "detector_hit_count": len(hit_ids),
            "electrode_collision_count": len(electrode_collision_ids),
            "programmatic_timeout_count": terminal_code_histogram.get("2", 0),
            "programmatic_topology_rejection_count": terminal_code_histogram.get("4", 0),
            "programmatic_diagnostic_stop_count": terminal_code_histogram.get("5", 0),
            "terminal_code_histogram": terminal_code_histogram,
            "all_terminal_particles_retained": True,
            "safe_exit_metric_scope": "all_expected_particles",
            "downstream_metric_scope": "all_detector_hits_with_complete_event_chain",
            "source_or_peak_filtering": "none",
        },
        "safe_exit": {
            "time": _distribution(
                all_source_z, safe_exit_time_all, value_unit="us", slope_unit="us/mm",
            ),
            "axial_kinetic_energy": _distribution(
                all_source_z, safe_exit_axial_energy_all,
                value_unit="eV", slope_unit="eV/mm",
            ),
        },
        "stages": stages,
        "derived_transfer": {
            "fraction_of_detector_dt_dz_accumulated_after_target_k": downstream_fraction,
            "fraction_definition": "(detector absolute dt/dz - target-K absolute dt/dz) / detector absolute dt/dz",
        },
        "terminal_plane_diagnostic": terminal_plane_diagnostic,
        "collision_loss_diagnostic": collision_loss_diagnostic,
        "controlled_detector_focus": controlled_detector_focus,
        "controlled_slow_energy_response": controlled_slow_energy_response,
        **({"controlled_slow_energy_responses": controlled_slow_energy_responses}
           if controlled_slow_energy_responses else {}),
        "controlled_transverse_x_response": controlled_transverse_x_response,
        "controlled_position_responses": controlled_position_responses,
        "central_plane_focus_history": central_plane_focus_history,
        "joint_initial_state_timing": _joint_initial_state_timing(source_rows, events, hit_ids),
        "joint_initial_state_timing_z_polynomial": _joint_initial_state_timing(
            source_rows, events, hit_ids, include_z_polynomial=True,
        ),
        "controlled_fast_turn_history": _controlled_fast_turn_history(
            events, controlled_slow_energy_response, controlled_transverse_x_response,
        ),
        "state_dispersion": ({
            "return_p2_pass_y": _distribution(
                hit_source_z, p2_y, value_unit="mm", slope_unit="mm/mm",
            ),
            "return_p2_pass_angle": _distribution(
                hit_source_z, p2_angle, value_unit="deg", slope_unit="deg/mm",
            ),
            "return_p2_pass_vz": _distribution(
                hit_source_z, p2_vz, value_unit="mm/us", slope_unit="(mm/us)/mm",
            ),
            "return_positive_mirror_turn_depth": _distribution(
                hit_source_z, positive_turn_z, value_unit="mm", slope_unit="mm/mm",
            ),
        } if enough_detector_hits else {
            "status": "unavailable", "reason": "fewer_than_two_detector_hits",
        }),
        "event_coverage": event_coverage,
        "evidence": {
            **completion_evidence,

            "native_logs": log_evidence,
            **source_evidence,
        },
        "interpretation": (
            "Slopes, correlations, FWHM values, plane-resolution diagnostics, and signed incremental fractions "
            "describe the frozen run only. The z=0 target-return diagnostic includes every source-cohort particle "
            "that reaches that crossing and therefore remains distinct from detector collection. These diagnostics "
            "do not identify a unique electrode or authorize source filtering, detrending, or Formal qualification."
        ),
    }


def candidate_focus_configuration(radius_mm: float, minimum_resolution: float) -> dict[str, Any]:
    """Resolve the existing diameter budget and bounded controlled-pair recipe."""
    span = 2.0 * float(radius_mm)
    minimum = float(minimum_resolution)
    if not math.isfinite(span) or span <= 0 or not math.isfinite(minimum) or minimum <= 0:
        raise ModelContractError("Detector focus tolerance inputs are invalid.")
    return dict(source_z_span_mm=span, minimum_mass_resolution=minimum,
                formal_half_span_percent=20, fallback_particle_count=3,
                fallback_pairs=[dict(percent=n, fraction=n / 100.0) for n in (10, 5)],
                unavailable_reason="minimum_5_percent_pair_did_not_both_reach_detector__condition_unsuitable_for_te1_focus")


def candidate_focus_decision(sample: dict[str, Any], minimum_resolution: float, source_span_mm: float,
                             *, center: bool = True, envelope: bool = True,
                             best: float | None = None) -> dict[str, Any]:
    """Return one detector response decision, preserving the original float order.

    Tolerance is median TOF / (2 * required R * full source-z span). The optional
    best metric selects only a strictly smaller absolute slope with valid centre
    and envelope; the runner retains every field/reference belonging to it.
    """
    tolerance = float(sample["median_tof_us"]) / (2.0 * minimum_resolution * source_span_mm)
    # An unavailable baseline pair is still classified before formal collection.
    # Its null slope had the PowerShell numeric value zero; availability remains
    # an independent runner gate, checked at the original later boundary.
    slope = float(sample["slope_us_per_mm"] or 0.0)
    absolute = abs(slope)
    response = absolute <= tolerance
    return dict(tolerance_us_per_mm=tolerance, response_converged=response,
                converged=bool(response and center and envelope), absolute_slope=absolute,
                improves_best=bool(center and envelope and absolute < (math.inf if best is None else best)))


def classify_z0_focus(z0: dict[str, Any] | None, detector_fwhm: float | None,
                      slope_tolerance: float, minimum_resolution: float) -> dict[str, Any]:
    """Project diagnostic z=0 labels without making them a TE1 precondition."""
    if not isinstance(z0, dict) or str(z0.get("status", "")).casefold() != "observed":
        return dict(primary="topology_or_upstream_loss", labels=["topology_or_upstream_loss"],
                    status=str(z0.get("status") or "") if isinstance(z0, dict) else "missing",
                    reason=str(z0.get("reason") or "") if isinstance(z0, dict) else "target_z0_diagnostic_missing")
    slope, median = float(z0["focus_residual_us_per_mm"]), float(z0["absolute_time"]["median"])
    fwhm = z0["absolute_time"]["fwhm"]
    if (not math.isfinite(slope) or not math.isfinite(median) or median <= 0
            or (fwhm is not None and (not math.isfinite(float(fwhm)) or float(fwhm) <= 0))):
        raise ModelContractError("Observed z=0 focus diagnostic is numerically invalid.")
    resolution = z0["absolute_time"]["time_equivalent_resolution"]
    if abs(slope) > slope_tolerance:
        label = "first_order_broadening_enter_te1"
    elif resolution is None or resolution < minimum_resolution:
        label = "higher_order_or_phase_space_warning"
    else:
        label = "z0_focus_response_within_current_diagnostic_budget"
    labels = [label]
    if fwhm is not None and detector_fwhm is not None and float(detector_fwhm) > float(fwhm):
        labels.append("downstream_detector_leg_contribution")
    return dict(primary=label, labels=labels, status="observed", reached_particle_count=z0["reached_particle_count"],
                dt_d_initial_z_us_per_mm=slope, slope_tolerance_us_per_mm=slope_tolerance,
                mass_resolution_t_over_2fwhm=resolution,
                qualification="diagnostic_classification_only__not_a_te1_precondition")
