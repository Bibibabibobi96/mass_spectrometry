"""Pure deterministic voltage sampling, topology diagnostics and branch evidence."""
from __future__ import annotations
from collections import Counter, defaultdict
from dataclasses import dataclass
import hashlib
import json
import math
from typing import Any, Sequence
from scipy.stats import qmc
from msplatform.contracts.machine_contracts import ModelContractError, coerce_finite
from msplatform.components.multi_reflection_tof.mirror_l0 import MirrorL0Design
from msplatform.components.multi_reflection_tof.prism_workpoint_math import RESIDUAL_NAMES
from msplatform.components.multi_reflection_tof.two_prism_transport import evaluate_two_prism_segmented_voltage_pair
from msplatform.components.multi_reflection_tof.prism_voltage_seed import (selected_positive_mirror_turn_identity,
    two_prism_legacy_topology_signature, two_prism_topology_signature)

@dataclass(frozen=True)
class SegmentedOperatingContext:
    """Minimal verified mirror authority consumed by segmented P1/P2 transport."""

    design: MirrorL0Design
    axial_energy_per_charge_v: float
    contract: dict[str, Any]


def _positive_integer(value: Any, label: str) -> int:
    if type(value) is not int or value <= 0:
        raise ModelContractError(f"{label} must be a positive integer")
    return value


def deterministic_sobol_voltage_pairs(
    *, p1_bounds_v: Sequence[float], p2_bounds_v: Sequence[float], sample_count: int,
) -> tuple[tuple[float, float], ...]:
    count = _positive_integer(sample_count, "Sobol sample count")
    if count & (count - 1):
        raise ModelContractError("Sobol sample count must be a power of two")
    bounds = []
    for label, values in (("P1", p1_bounds_v), ("P2", p2_bounds_v)):
        if len(values) != 2:
            raise ModelContractError(f"{label} bounds must contain lower and upper values")
        lower, upper = (coerce_finite(values[0], f"{label} lower bound"), coerce_finite(values[1], f"{label} upper bound"))
        if lower >= upper:
            raise ModelContractError(f"{label} voltage domain must have positive width")
        bounds.append((lower, upper))
    unit = qmc.Sobol(d=2, scramble=False).random_base2(int(math.log2(count)))
    return tuple(
        (bounds[0][0] + row[0] * (bounds[0][1] - bounds[0][0]),
         bounds[1][0] + row[1] * (bounds[1][1] - bounds[1][0]))
        for row in unit
    )


def _jsonable(value: Any) -> Any:
    if isinstance(value, tuple):
        return [_jsonable(item) for item in value]
    return value


def evaluate_voltage_pair(context: dict[str, Any], pair: tuple[float, float]) -> dict[str, Any]:
    """Evaluate one pair and retain its in-process transport diagnostic.

    The diagnostic is intentionally private to a worker process and must be
    removed before JSON publication.  It lets topology-aware downstream
    algorithms reuse the exact same propagation instead of rebuilding it.
    """
    try:
        result = evaluate_two_prism_segmented_voltage_pair(
            context["contract"], source=context["source"],
            particle_mass_th=context["mass"], charge_state=context["charge"],
            mirror_design=context["mirror_design"],
            selected_axial_energy_per_charge_v=context["axial_energy"],
            target_slow_kinetic_energy_per_charge_v=context["slow_energy"],
            target_p2_reference_tangent_ratio=context["target_tangent_ratio"],
            prism_bias_v_by_electrode_id={context["prism_ids"][0]: pair[0], context["prism_ids"][1]: pair[1]},
            stripe_bias_v_by_set_name={"set_1": context["stripe_biases"][0], "set_2": context["stripe_biases"][1]},
            numerics=context["numerics"],
            stage_a_maximum_reduced_time_mm_per_sqrt_v=context["stage_a"],
            stage_b_maximum_reduced_time_mm_per_sqrt_v=context["stage_b"],
         accelerator_geometry_authority=context["accelerator_geometry_authority"])
    except ModelContractError as error:
        return {"prism_voltages_v": list(pair), "status": "invalid_topology", "failure": str(error)}
    residual_map = dict(result.voltage_residuals)
    residuals = [coerce_finite(residual_map[name], name) for name in RESIDUAL_NAMES]
    scaled_norm = math.sqrt(sum((value / scale) ** 2 for value, scale in zip(residuals, context["residual_scales"], strict=True)))
    signature = two_prism_topology_signature(result)
    signature_json = _jsonable(signature)
    signature_id = hashlib.sha256(json.dumps(signature_json, separators=(",", ":")).encode()).hexdigest()
    legacy_signature = two_prism_legacy_topology_signature(result)
    legacy_signature_json = _jsonable(legacy_signature)
    legacy_signature_id = hashlib.sha256(
        json.dumps(legacy_signature_json, separators=(",", ":")).encode()
    ).hexdigest()
    turn_identity = selected_positive_mirror_turn_identity(result)
    return {
        "prism_voltages_v": list(pair), "status": "legal_topology",
        "topology_signature_sha256": signature_id, "topology_signature": signature_json,
        "legacy_topology_signature_sha256": legacy_signature_id,
        "legacy_topology_signature": legacy_signature_json,
        "selected_positive_mirror_turn_identity": _jsonable(turn_identity),
        "residual_vector": residuals, "scaled_residual_norm_2": scaled_norm,
        "transport_diagnostic": result,
    }


def _summarize(records: Sequence[dict[str, Any]]) -> dict[str, Any]:
    failures = Counter(item["failure"] for item in records if item["status"] != "legal_topology")
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in records:
        if item["status"] == "legal_topology":
            groups[item["topology_signature_sha256"]].append(item)
    branches = []
    for identity, items in sorted(groups.items()):
        p1 = [item["prism_voltages_v"][0] for item in items]
        p2 = [item["prism_voltages_v"][1] for item in items]
        residual_columns = list(zip(*(item["residual_vector"] for item in items), strict=True))
        ranges = [[min(column), max(column)] for column in residual_columns]
        best = min(items, key=lambda item: item["scaled_residual_norm_2"])
        branches.append({
            "topology_signature_sha256": identity,
            "topology_signature": items[0]["topology_signature"],
            "sample_count": len(items),
            "prism_1_voltage_range_v": [min(p1), max(p1)],
            "prism_2_voltage_range_v": [min(p2), max(p2)],
            "residual_ranges": {name: value for name, value in zip(RESIDUAL_NAMES, ranges, strict=True)},
            "residual_zero_enclosed": {name: value[0] <= 0.0 <= value[1] for name, value in zip(RESIDUAL_NAMES, ranges, strict=True)},
            "both_residual_ranges_enclose_zero": all(value[0] <= 0.0 <= value[1] for value in ranges),
            "minimum_scaled_residual_sample": best,
        })
    return {
        "sample_count": len(records),
        "legal_topology_count": sum(item["status"] == "legal_topology" for item in records),
        "invalid_topology_count": sum(item["status"] != "legal_topology" for item in records),
        "failure_counts_by_message": dict(sorted(failures.items())),
        "branches": branches,
    }


def summarize_voltage_coverage(sobol_records: Sequence[dict[str, Any]],
                               local_records: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Summarize measured branches for each sample set and their union."""
    return {
        "sobol": {**_summarize(sobol_records), "samples": sobol_records},
        "local": {**_summarize(local_records), "samples": local_records},
        "combined": _summarize([*sobol_records, *local_records]),
    }
