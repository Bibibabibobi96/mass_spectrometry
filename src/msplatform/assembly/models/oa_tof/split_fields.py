"""Physical applicability and OFF/ON workpoints of split OA-TOF scalar fields."""
from __future__ import annotations
import math


def require_grounded_exit_tables(exit_id: int, tables: list[dict]) -> None:
    """Require the actual ON and all workpoint values, without modifying a drive."""
    for table in tables:
        value = table.get(str(exit_id), table.get(exit_id))
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value != 0:
            raise ValueError('split-field ideal OA exit requires actual ON and working-point potential zero')


def split_scalar_workpoints(drive):
    """Return keyed physical OFF and ON voltages, with no invented RF basis."""
    result = {"off": {}, "on": {}}
    for instance, groups in drive["groups"].items():
        for group, item in groups.items():
            if item["kind"] == "static":
                off = on = item["voltage_v"]
            elif item["kind"] == "pulse":
                off, on = item["off_voltage_v"], item["on_voltage_v"]
            else:
                raise ValueError("split scalar OFF/ON supports no RF or other drive")
            if any(type(x) not in (int, float) or not math.isfinite(x) for x in (off, on)):
                raise ValueError("split workpoint voltages must be finite")
            result["off"][(instance, group)] = off
            result["on"][(instance, group)] = on
    return result



def prepare_split_workpoints(*, physics, multipole_ids, ids, oa_native_ids,
                             electrical_projection, pulse, rf_reference_voltage_v=None):
    """Resolve existing imposed-zero-sheet physics and actual independent RF fields."""
    rf = tuple(multipole_ids)
    if physics.get("pulse_voltage_policy_id") != "all_accelerator_electrodes_zero_before_pulse_v1" or physics.get("boundary_policy") != "native_zero_neumann":
        raise ValueError("split field design requires declared native boundary and all-zero OA OFF")
    on = {int(key): value for key, value in electrical_projection["accelerator_on"].items()}
    carrier_rf = {int(key): value for key, value in electrical_projection["carrier"].items()}
    rf_groups = {instance: {int(key): value for key, value in groups.items()}
                 for instance, groups in electrical_projection["rf_groups"].items()}
    if set(on) != set(oa_native_ids.values()) or on[ids["grounded_shield_id"]] != 0.:
        raise ValueError("split OA electrical projection differs from its grounded actual groups")
    if set(carrier_rf) != {label for mapping in multipole_ids.values() for label in mapping.values()} or set(rf_groups) != set(rf):
        raise ValueError("split RF electrical projection differs from its actual groups")
    if rf and (type(rf_reference_voltage_v) not in (int, float) or not math.isfinite(rf_reference_voltage_v) or rf_reference_voltage_v <= 0):
        raise ValueError("split RF reference voltage must be finite and positive")
    if not rf and rf_reference_voltage_v is not None:
        raise ValueError("OA-only split field design has no RF reference")
    pulse_required = pulse.get("mode") != "held_off"
    carrier = {label: 0. for label in on}
    carrier.update(carrier_rf)
    points = [dict(kind="carrier_off", electrode_voltages_v={str(k): v for k, v in sorted(carrier.items())})]
    for index, instance in enumerate(rf, 1):
        values = {label: 0. for label in carrier}
        for label, polarity in rf_groups[instance].items():
            values[label] = rf_reference_voltage_v if polarity == 1 else -rf_reference_voltage_v
        point = dict(kind="rf_reference", electrode_voltages_v={str(k): v for k, v in sorted(values.items())})
        if len(rf) > 1:
            point["working_point_id"] = f"rf_reference_{index:02d}"
        points.append(point)
    if pulse_required:
        points.append(dict(kind="pulse_delta", electrode_voltages_v={str(k): on.get(k, 0.) for k in sorted(carrier)}))
    require_grounded_exit_tables(ids["accelerator_grid2_id"],
        [on, *(row["electrode_voltages_v"] for row in points)])
    result = dict(scope="coupled_multipole_accelerator_domain_only" if rf else "accelerator_domain_only",
        working_points=points, accelerator_voltage_states=dict(
            pulse_voltage_policy_id="all_accelerator_electrodes_zero_before_pulse_v1",
            off_voltages_v={label: 0. for label in on}, operating_voltages_v=on))
    if rf:
        result["rf_reference_voltage_v"] = rf_reference_voltage_v
    return result
