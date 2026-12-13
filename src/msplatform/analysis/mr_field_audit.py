"""Reduce recorded MR interface and event field samples without solver calls."""
from __future__ import annotations

import math

from msplatform.contracts.rigid_transform import FramedPosition, RigidTransform
from msplatform.contracts.particle_physics import kinetic_energy_ev


def audit_field_coverage(points: list[dict], windows: list[dict]) -> dict:
    """Prove the actual first-match route and native gradient halo for every point."""
    winners = []
    for point in points:
        position = point["position_mm"]
        winner = next(((rank, window) for rank, window in enumerate(windows)
                       if all(lo <= x <= hi for x, (lo, hi) in zip(position, window["active_box_mm"]))), None)
        if winner is None or winner[1]["name"] != "ion_processor_local":
            raise ValueError("interface audit is not entirely routed through the IP fine field")
        rank, window = winner
        grid = window["grid"]
        for axis, x in enumerate(position):
            q = (x-grid["origin_mm"][axis])/grid["pitch_mm"][axis]
            if axis == 0:
                if grid["symmetry"] != "x" or grid["origin_mm"][0] != 0:
                    raise ValueError("IP fine audit requires its declared x symmetry")
                q = abs(q)
            if ((axis != 0 and math.floor(q)-1 < 0)
                    or math.ceil(q)+1 >= grid["dimensions"][axis]):
                raise ValueError("interface audit lacks the flight adapter gradient halo")
        winners.append(rank)
    if not winners or len(set(winners)) != 1:
        raise ValueError("interface audit requires one actual flight field route")
    return dict(first_match_rank_zero_based=winners[0], field_name="ion_processor_local",
                sample_count=len(points), active_box_and_gradient_halo_verified=True)


def interface_audit_points(states: list[dict], local_to_mr: RigidTransform) -> tuple[float, int, list[dict]]:
    """Preserve every source point and the mean crossing-state query."""
    inverse = local_to_mr.inverse()
    species = {(float(row["mass_amu"]), int(row["charge_state"])) for row in states}
    if len(species) != 1 or next(iter(species))[1] <= 0:
        raise ValueError("interface centroid energy ledger requires one positive-ion species")
    mass, charge = next(iter(species))
    points = []
    for row in states:
        points.append(dict(sample_id=str(int(row["particle_id"])),
                           instrument_time_us=float(row["instrument_time_us"]),
                           position_mm=[float(row[f"position_{axis}_mm"]) for axis in "xyz"],
                           velocity_m_s=[float(row[f"velocity_{axis}_m_s"]) for axis in "xyz"]))
    if not points:
        raise ValueError("no measured interface particles")
    centroid = dict(sample_id="centroid", instrument_time_us=sum(p["instrument_time_us"] for p in points)/len(points),
                    **{key: [sum(p[key][a] for p in points)/len(points) for a in range(3)]
                       for key in ("position_mm", "velocity_m_s")})
    for point in [*points, centroid]:
        point["local_mm"] = list(inverse.transform_position(FramedPosition(
            inverse.from_frame_id, point["position_mm"])).coordinates_mm)
        point["kinetic_energy_per_charge_ev"] = kinetic_energy_ev(mass, *point["velocity_m_s"])/charge
    points.append(centroid)
    return mass, charge, points


def event_audit_points(rows: list[dict], observed_events: list[dict], source: dict, canonical_rows: list[dict]) -> tuple[float, int, list[dict]]:
    """Join exact observed 6D/time/species to its canonical constructed birth."""
    keys = [*[f"{axis}_mm" for axis in "xyz"], *[f"v{axis}_mm_us" for axis in "xyz"]]
    events = [event for event in observed_events if all(key in event for key in keys)]
    if len(rows) != len(events):
        raise ValueError("event CSV and actual observed 6D states differ")
    if len(canonical_rows) != 1:
        raise ValueError("canonical N1 centroid source required")
    actual_source = canonical_rows[0]
    if (int(actual_source["particle_id"]) != 1
            or any(float(actual_source[f"position_{axis}_mm"]) != source["position_mm"][a]
                or float(actual_source[f"velocity_{axis}_m_s"])/1000 != source["velocity_mm_per_us"][a]
                for a,axis in enumerate("xyz"))
            or any(float(actual_source[key]) != float(source[key]) for key in ("instrument_time_us","mass_amu","charge_state"))):
        raise ValueError("projection centroid differs from canonical source 6D/time/species")
    mass, charge = float(source["mass_amu"]), int(source["charge_state"])
    if mass <= 0 or charge <= 0:
        raise ValueError("event energy ledger requires a positive-ion species")
    points = [dict(sample_id="source_centroid", event="source_centroid",
        instrument_time_us=float(source["instrument_time_us"]), position_mm=list(source["position_mm"]),
        velocity_mm_per_us=list(source["velocity_mm_per_us"]),
        velocity_m_s=[float(actual_source[f"velocity_{axis}_m_s"]) for axis in "xyz"])]
    for index, (row, event) in enumerate(zip(rows, events), 1):
        if (row["event"] != event["kind"] or float(row["instrument_time_us"]) != event["t_us"]
                or any(float(row[key]) != event[key] for key in keys)):
            raise ValueError("event CSV and actual observed 6D states differ")
        points.append(dict(sample_id=f"event_{index:06d}", event=row["event"],
            instrument_time_us=float(row["instrument_time_us"]),
            position_mm=[float(row[f"{a}_mm"]) for a in "xyz"],
            velocity_mm_per_us=[float(row[f"v{a}_mm_us"]) for a in "xyz"],
            velocity_m_s=[float(row[f"v{a}_mm_us"])*1000 for a in "xyz"]))
    return mass, charge, points
