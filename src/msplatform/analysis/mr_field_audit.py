"""Reduce recorded MR interface and event field samples without solver calls."""
from __future__ import annotations

import csv
import json
import math
from pathlib import Path

from msplatform.contracts.rigid_transform import FramedVector, FramedPosition, RigidTransform
from msplatform.contracts.particle_physics import kinetic_energy_ev
from msplatform.io.manifest_records import file_record, verify_record


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _write(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8", newline="\n")


def _verify_preparation_implementations(request: dict, role: str) -> None:
    """Keep exact v1 cold requests readable; require v2 actual source evidence."""
    version = request.get("schema_version")
    if type(version) is not int or version not in (1, 2) or request.get("role") != role:
        raise ValueError("unsupported MR field audit request contract")
    if version == 2:
        implementations = request.get("implementations")
        if not isinstance(implementations, dict) or set(implementations) != {"application", "native_queries", "analysis"}:
            raise ValueError("MR field audit requires all three actual implementation records")
        for name, record in implementations.items():
            verify_record("field audit implementation " + name, record)


def summarize_interface_field_audit(directory: Path) -> dict:
    """Report gauge-separated potential/field residuals and centroid energy bookkeeping."""
    request = _read(directory / "request.json")
    _verify_preparation_implementations(request, "mrtof_interface_field_audit_request")
    transform = RigidTransform.from_contract(request["local_to_mr"])
    with (directory / "raw_field_samples.csv").open(encoding="utf-8-sig", newline="") as handle:
        raw = list(csv.DictReader(handle))
    if [row["sample_id"] for row in raw] != [p["sample_id"] for p in request["points"]]:
        raise ValueError("interface field sample IDs/order do not close")
    rows = []
    for point, sample in zip(request["points"], raw):
        values = {key: float(value) for key, value in sample.items() if key != "sample_id"}
        if not all(math.isfinite(value) for value in values.values()):
            raise ValueError("nonfinite interface audit values")
        source_field = transform.transform_vector(FramedVector(transform.from_frame_id,
            [values[f"source_e{axis}_local_v_mm"] for axis in "xyz"])).components
        delta = [values[f"joint_e{axis}_v_mm"]-source_field[a] for a, axis in enumerate("xyz")]
        phi, joint_phi = values["source_phi_v"], values["joint_phi_v"]
        k = point["kinetic_energy_per_charge_ev"]
        rows.append(dict(point, source_phi_v=phi, joint_phi_v=joint_phi, delta_phi_v=joint_phi-phi,
                         source_field_mr_v_mm=list(source_field), delta_field_v_mm=delta,
                         source_elapsed_us=values["source_elapsed_us"], source_rf_differential_v=values["source_rf_differential_v"],
                         source_electrode_voltages_v15=[values[f"source_electrode_{index}_v"] for index in range(1,16)],
                         source_k_over_q_plus_phi_v=k+phi, joint_k_over_q_plus_phi_v=k+joint_phi))
    particles, centroid = rows[:-1], rows[-1]
    offset = sum(row["delta_phi_v"] for row in particles)/len(particles)
    for row in rows:
        row["delta_phi_without_constant_v"] = row["delta_phi_v"]-offset
    result = dict(schema_version=1, role="mrtof_interface_energy_field_audit", status="reported",
                  energy_acceptance="not_declared", tolerance=None, physical_matching_qualified=False,
                  scope="same_registered_points_and_absolute_times__not_energy_conservation_or_joint_flight_qualification",
                  units=dict(position="mm",time="absolute_instrument_us",potential="V",field="V/mm",energy_per_charge="eV/q"),
                  particle_count=len(particles), inputs=dict(request=file_record(directory / "request.json"),
                    raw_samples=file_record(directory / "raw_field_samples.csv")), coverage=request["coverage"],
                  mean_delta_phi_constant_v=offset,
                  max_abs_delta_phi_without_constant_v=max(abs(row["delta_phi_without_constant_v"]) for row in particles),
                  max_delta_field_norm_v_mm=max(math.sqrt(sum(v*v for v in row["delta_field_v_mm"])) for row in particles),
                  centroid=dict(definition=request["centroid_definition"],
                    kinetic_energy_of_mean_velocity_ev_per_q=centroid["kinetic_energy_per_charge_ev"],
                    mean_particle_kinetic_energy_ev_per_q=sum(row["kinetic_energy_per_charge_ev"] for row in particles)/len(particles),
                    velocity_spread_energy_ev_per_q=sum(row["kinetic_energy_per_charge_ev"] for row in particles)/len(particles)-centroid["kinetic_energy_per_charge_ev"],
                    mean_source_k_over_q_plus_phi_v=sum(row["source_k_over_q_plus_phi_v"] for row in particles)/len(particles),
                    mean_joint_k_over_q_plus_phi_v=sum(row["joint_k_over_q_plus_phi_v"] for row in particles)/len(particles),
                    field_sample=centroid), samples=particles)
    _write(directory / "interface_energy_field_audit.json", result)
    return result


def summarize_event_field_audit(directory: Path) -> dict:
    """Join actual native V/E queries to original 6D states; never assume phi=0."""
    request = _read(directory / "event_audit_request.json")
    _verify_preparation_implementations(request, "mrtof_actual_probe_event_field_audit_request")
    for key, record in request["inputs"].items():
        verify_record("event audit frozen " + key,record)
    samples = {}
    raw_records = []
    for job in request["jobs"]:
        verify_record("event audit query",job["request"])
        path = Path(job["raw_output"])
        with path.open(encoding="utf-8-sig",newline="") as handle:
            rows = list(csv.DictReader(handle))
        if [row["sample_id"] for row in rows] != job["point_ids"]:
            raise ValueError("actual field query IDs or routes do not close")
        for row in rows:
            if row["sample_id"] in samples:
                raise ValueError("duplicate actual field sample")
            values = {key:float(value) for key,value in row.items() if key != "sample_id"}
            if not all(math.isfinite(v) for v in values.values()):
                raise ValueError("nonfinite actual event phi/E")
            samples[row["sample_id"]] = values
        raw_records.append(file_record(path))
    from msplatform.analysis.event_energy import sampled_event_energy
    ledger, baseline = sampled_event_energy(request['points'], samples)
    result = dict(schema_version=1,role="mrtof_actual_probe_event_energy_field_audit",status="reported",
        energy_acceptance="not_declared",tolerance=None,physical_matching_qualified=False,
        potential_authority="actual_materialized_scalar_native_PA__scalar_adapter_raw_sample",
        energy_definition="H_over_q=K_over_q+actual_electrostatic_phi__not_effective_Psi",
        inputs=dict(request=file_record(directory / "event_audit_request.json"),raw_samples=raw_records),
        samples=ledger,source_centroid_h_over_q_v=baseline)
    _write(directory / "event_energy_field_audit.json",result)
    return result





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
