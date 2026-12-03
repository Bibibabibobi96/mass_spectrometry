"""Bounded OA/reflectron perturbations on current resolved designs.

Linear physical offsets are distinct from the nonlinear focus-preserving
family in three_zone_resolved_design. No solver, selection or approval runs.
Current design validation permits physical arithmetic only; it does not inherit
a reference design's research permission or experimental baseline status.
"""

from __future__ import annotations
from dataclasses import dataclass
from hashlib import sha256
import json
import math
from typing import Any, Mapping, Sequence
from msplatform.contracts.machine_contracts import validate_schema
from msplatform.assembly.models.oa_tof.paired_control_derivative import C3_SCALES as CONTROL_SCALES

ELECTRODES = ("repeller", "intermediate1", "intermediate2", "exit")
MOVABLE_PLANES = ("intermediate2", "exit")
REFLECTRON_CONTROLS = ("u_r1_v", "f_r2_v_per_mm")
RESOLVED_DESIGN_SCHEMA = "oa_three_zone_resolved_design.schema.json"


def _canonical_sha256(value: object) -> str:
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest().upper()


def _finite(value: object, *, label: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{label} must be a finite number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{label} must be a finite number")
    return result


def _mapping(values: Mapping[str, object], *, keys: tuple[str, ...], label: str) -> dict[str, float]:
    if set(values) != set(keys):
        raise ValueError(f"{label} must name exactly {keys}")
    return {name: _finite(values[name], label=f"{label}.{name}") for name in keys}


@dataclass(frozen=True)
class LinearControlRequest:
    """One bounded direction in electrode volts, plane mm and reflectron controls.

    Directions are one h of physical displacement. Only grid2 and exit may
    move, preserving the upstream injection reference. This does not re-close
    a nonlinear focus solution.
    """

    request_id: str
    adjustable_electrodes: tuple[str, ...]
    voltage_direction_v: Mapping[str, float]
    plane_direction_mm: Mapping[str, float]
    voltage_abs_bounds_v: Mapping[str, float]
    plane_abs_bounds_mm: Mapping[str, float]
    reflectron_direction: Mapping[str, float]
    reflectron_abs_bounds: Mapping[str, float]

    def validated(self) -> "LinearControlRequest":
        if not self.request_id or not self.request_id.replace("_", "").isalnum():
            raise ValueError("request_id must be a non-empty identifier")
        if not self.adjustable_electrodes or len(set(self.adjustable_electrodes)) != len(self.adjustable_electrodes):
            raise ValueError("adjustable_electrodes must be a nonempty unique list")
        if any(name not in ELECTRODES for name in self.adjustable_electrodes):
            raise ValueError("adjustable_electrodes contains an unknown electrode")
        if "intermediate2" not in self.adjustable_electrodes:
            raise ValueError("a linear physical control local request must expose the grid2 electrode")
        voltage = _mapping(self.voltage_direction_v, keys=ELECTRODES, label="voltage_direction_v")
        planes = _mapping(self.plane_direction_mm, keys=MOVABLE_PLANES, label="plane_direction_mm")
        voltage_bounds = _mapping(self.voltage_abs_bounds_v, keys=ELECTRODES, label="voltage_abs_bounds_v")
        plane_bounds = _mapping(self.plane_abs_bounds_mm, keys=MOVABLE_PLANES, label="plane_abs_bounds_mm")
        reflectron = _mapping(self.reflectron_direction, keys=REFLECTRON_CONTROLS, label="reflectron_direction")
        reflectron_bounds = _mapping(
            self.reflectron_abs_bounds, keys=REFLECTRON_CONTROLS, label="reflectron_abs_bounds"
        )
        if any(
            value < 0.0 for value in (*voltage_bounds.values(), *plane_bounds.values(), *reflectron_bounds.values())
        ):
            raise ValueError("control bounds must be non-negative")
        if any(voltage[name] != 0.0 for name in ELECTRODES if name not in self.adjustable_electrodes):
            raise ValueError("a fixed electrode has a nonzero voltage direction")
        if (
            not any(value != 0.0 for value in voltage.values())
            and not any(value != 0.0 for value in planes.values())
            and not any(value != 0.0 for value in reflectron.values())
        ):
            raise ValueError("local control direction is identically zero")
        return self


def _base_values(base: Mapping[str, Any]) -> tuple[dict[str, float], dict[str, float], dict[str, float]]:
    validate_schema(dict(base), RESOLVED_DESIGN_SCHEMA)
    if (
        type(base.get("schema_version")) is not int
        or base["schema_version"] != 2
        or base.get("role") != "oa_tof_three_zone_resolved_design"
        or base.get("scientific_qualification") != "not_granted"
    ):
        raise ValueError("linear physical control local control requires a three-zone unqualified design input")
    topology = base.get("accelerator_topology")
    if not isinstance(topology, Mapping) or topology.get("topology_id") != "three_zone_accelerator_ideal_v1":
        raise ValueError("linear physical control local control resolved design topology differs")
    planes_raw, potentials_raw = topology.get("planes_global_z_mm"), topology.get("potentials_v")
    if not isinstance(planes_raw, Mapping) or not isinstance(potentials_raw, Mapping):
        raise ValueError("linear physical control local control resolved design topology is incomplete")
    planes = _mapping(planes_raw, keys=ELECTRODES, label="base planes")
    potentials = _mapping(potentials_raw, keys=ELECTRODES, label="base potentials")
    if not all(planes[left] < planes[right] for left, right in zip(ELECTRODES, ELECTRODES[1:])):
        raise ValueError("linear physical control local control resolved design planes are not ordered")
    if not all(potentials[left] > potentials[right] for left, right in zip(ELECTRODES, ELECTRODES[1:])):
        raise ValueError("linear physical control local control resolved design potentials are not ordered")
    reflectron_raw = base.get("reflectron")
    if not isinstance(reflectron_raw, Mapping):
        raise ValueError("linear physical control local control resolved design reflectron is incomplete")
    reflectron = _mapping(reflectron_raw, keys=REFLECTRON_CONTROLS, label="base reflectron")
    if any(value <= 0.0 for value in reflectron.values()):
        raise ValueError("linear physical control local control resolved design reflectron is not physical")
    return planes, potentials, reflectron


def derive_linear_control_family(
    base_design: Mapping[str, Any],
    request: LinearControlRequest,
) -> dict[str, Any]:
    """Apply the five symmetric linear physical offsets, preserving their order."""

    request = request.validated()
    reference_planes, reference_potentials, reference_reflectron = _base_values(base_design)
    voltage = _mapping(request.voltage_direction_v, keys=ELECTRODES, label="voltage_direction_v")
    plane = _mapping(request.plane_direction_mm, keys=MOVABLE_PLANES, label="plane_direction_mm")
    voltage_bounds = _mapping(request.voltage_abs_bounds_v, keys=ELECTRODES, label="voltage_abs_bounds_v")
    plane_bounds = _mapping(request.plane_abs_bounds_mm, keys=MOVABLE_PLANES, label="plane_abs_bounds_mm")
    reflectron_direction = _mapping(
        request.reflectron_direction, keys=REFLECTRON_CONTROLS, label="reflectron_direction"
    )
    reflectron_bounds = _mapping(request.reflectron_abs_bounds, keys=REFLECTRON_CONTROLS, label="reflectron_abs_bounds")
    variants: list[dict[str, Any]] = []
    for scale in CONTROL_SCALES:
        potentials = {name: reference_potentials[name] + scale * voltage[name] for name in ELECTRODES}
        planes = {**reference_planes, **{name: reference_planes[name] + scale * plane[name] for name in MOVABLE_PLANES}}
        reflectron = {
            name: reference_reflectron[name] + scale * reflectron_direction[name] for name in REFLECTRON_CONTROLS
        }
        if any(
            abs(potentials[name] - reference_potentials[name]) > voltage_bounds[name] + 1e-12 for name in ELECTRODES
        ):
            raise ValueError("linear physical control voltage perturbation exceeds its pre-registered bound")
        if any(abs(planes[name] - reference_planes[name]) > plane_bounds[name] + 1e-12 for name in MOVABLE_PLANES):
            raise ValueError("linear physical control plane perturbation exceeds its pre-registered bound")
        if any(
            abs(reflectron[name] - reference_reflectron[name]) > reflectron_bounds[name] + 1e-12
            for name in REFLECTRON_CONTROLS
        ):
            raise ValueError("linear physical control reflectron perturbation exceeds its pre-registered bound")
        if not all(planes[left] < planes[right] for left, right in zip(ELECTRODES, ELECTRODES[1:])):
            raise ValueError("linear physical control plane perturbation changes event topology")
        if not all(potentials[left] > potentials[right] for left, right in zip(ELECTRODES, ELECTRODES[1:])):
            raise ValueError("linear physical control voltage perturbation inverts an accelerator field")
        if any(value <= 0.0 for value in reflectron.values()):
            raise ValueError("linear physical control reflectron perturbation is not physical")
        variants.append(
            {
                "scale": scale,
                "variant_id": f"{request.request_id}_{scale:+.0f}h".replace("+", "plus").replace("-", "minus"),
                "accelerator_topology": {
                    "topology_id": "three_zone_accelerator_ideal_v1",
                    "planes_global_z_mm": planes,
                    "potentials_v": potentials,
                },
                "reflectron": reflectron,
                "requires_field_rebuild": True,
            }
        )
    semantic = {
        "schema_version": 1,
        "role": "oa_linear_physical_control_family",
        "scientific_qualification": "not_granted",
        "research_authorization": False,
        "base_design_sha256": _canonical_sha256(base_design),
        "request": {
            "request_id": request.request_id,
            "adjustable_electrodes": list(request.adjustable_electrodes),
            "voltage_direction_v": voltage,
            "plane_direction_mm": plane,
            "voltage_abs_bounds_v": voltage_bounds,
            "plane_abs_bounds_mm": plane_bounds,
            "reflectron_direction": reflectron_direction,
            "reflectron_abs_bounds": reflectron_bounds,
        },
        "scales_h": list(CONTROL_SCALES),
        "variants": variants,
        "claim_limit": "Linear physical offsets only; native fields, focus closure and research qualification are not computed.",
    }
    return {**semantic, "semantic_sha256": _canonical_sha256(semantic)}


@dataclass(frozen=True)
class BoundedControlProposal:
    """One bounded physical alternative in a frozen bounded control alternative pool."""

    alternative_id: str
    voltage_offset_v: Mapping[str, float]
    plane_offset_mm: Mapping[str, float]
    reflectron_offset: Mapping[str, float]


@dataclass(frozen=True)
class BoundedControlPoolRequest:
    """Pre-registered common alternative set for weighted/unweighted bounded control selection."""

    request_id: str
    pool_id: str
    adjustable_electrodes: tuple[str, ...]
    voltage_abs_bounds_v: Mapping[str, float]
    plane_abs_bounds_mm: Mapping[str, float]
    reflectron_abs_bounds: Mapping[str, float]
    proposals: Sequence[BoundedControlProposal]


def _validate_pool_request(
    request: BoundedControlPoolRequest,
) -> tuple[dict[str, float], dict[str, float], dict[str, float]]:
    if not request.request_id or not request.request_id.replace("_", "").isalnum():
        raise ValueError("request_id must be a non-empty identifier")
    if not request.pool_id or not request.pool_id.replace("_", "").isalnum():
        raise ValueError("pool_id must be a non-empty identifier")
    if not request.adjustable_electrodes or len(set(request.adjustable_electrodes)) != len(
        request.adjustable_electrodes
    ):
        raise ValueError("adjustable_electrodes must be a nonempty unique list")
    if any(name not in ELECTRODES for name in request.adjustable_electrodes):
        raise ValueError("adjustable_electrodes contains an unknown electrode")
    voltage_bounds = _mapping(request.voltage_abs_bounds_v, keys=ELECTRODES, label="voltage_abs_bounds_v")
    plane_bounds = _mapping(request.plane_abs_bounds_mm, keys=MOVABLE_PLANES, label="plane_abs_bounds_mm")
    reflectron_bounds = _mapping(request.reflectron_abs_bounds, keys=REFLECTRON_CONTROLS, label="reflectron_abs_bounds")
    if any(value < 0.0 for value in (*voltage_bounds.values(), *plane_bounds.values(), *reflectron_bounds.values())):
        raise ValueError("alternative-pool bounds must be non-negative")
    if len(request.proposals) < 2:
        raise ValueError("a bounded control fair alternative pool requires at least two proposals")
    ids = [proposal.alternative_id for proposal in request.proposals]
    if any(not alternative_id or not alternative_id.replace("_", "").isalnum() for alternative_id in ids) or len(
        set(ids)
    ) != len(ids):
        raise ValueError("proposal alternative IDs must be unique non-empty identifiers")
    return voltage_bounds, plane_bounds, reflectron_bounds


def _proposal_mapping(proposal: BoundedControlProposal) -> tuple[dict[str, float], dict[str, float], dict[str, float]]:
    return (
        _mapping(proposal.voltage_offset_v, keys=ELECTRODES, label=f"{proposal.alternative_id}.voltage_offset_v"),
        _mapping(proposal.plane_offset_mm, keys=MOVABLE_PLANES, label=f"{proposal.alternative_id}.plane_offset_mm"),
        _mapping(
            proposal.reflectron_offset, keys=REFLECTRON_CONTROLS, label=f"{proposal.alternative_id}.reflectron_offset"
        ),
    )


def _compile_one(
    request: BoundedControlPoolRequest,
    proposal: BoundedControlProposal,
    *,
    voltage_bounds: Mapping[str, float],
    plane_bounds: Mapping[str, float],
    reflectron_bounds: Mapping[str, float],
    base_planes: Mapping[str, float],
    base_potentials: Mapping[str, float],
    base_reflectron: Mapping[str, float],
) -> dict[str, Any]:
    voltage, plane, reflectron = _proposal_mapping(proposal)
    if any(voltage[name] != 0.0 for name in ELECTRODES if name not in request.adjustable_electrodes):
        raise ValueError("a fixed electrode has a nonzero bounded control voltage offset")
    if any(abs(voltage[name]) > voltage_bounds[name] + 1e-12 for name in ELECTRODES):
        raise ValueError("bounded control voltage offset exceeds its pre-registered bound")
    if any(abs(plane[name]) > plane_bounds[name] + 1e-12 for name in MOVABLE_PLANES):
        raise ValueError("bounded control plane offset exceeds its pre-registered bound")
    if any(abs(reflectron[name]) > reflectron_bounds[name] + 1e-12 for name in REFLECTRON_CONTROLS):
        raise ValueError("bounded control reflectron offset exceeds its pre-registered bound")
    planes = {**base_planes, **{name: base_planes[name] + plane[name] for name in MOVABLE_PLANES}}
    potentials = {name: base_potentials[name] + voltage[name] for name in ELECTRODES}
    reflectron_values = {name: base_reflectron[name] + reflectron[name] for name in REFLECTRON_CONTROLS}
    if not all(planes[left] < planes[right] for left, right in zip(ELECTRODES, ELECTRODES[1:])):
        raise ValueError("bounded control plane offset changes event topology")
    if not all(potentials[left] > potentials[right] for left, right in zip(ELECTRODES, ELECTRODES[1:])):
        raise ValueError("bounded control voltage offset inverts an accelerator field")
    if any(value <= 0.0 for value in reflectron_values.values()):
        raise ValueError("bounded control reflectron offset is not physical")
    lengths = {
        "d1": planes["intermediate1"] - planes["repeller"],
        "d2": planes["intermediate2"] - planes["intermediate1"],
        "d3": planes["exit"] - planes["intermediate2"],
    }
    fields = {
        "e1": (potentials["repeller"] - potentials["intermediate1"]) / lengths["d1"],
        "e2": (potentials["intermediate1"] - potentials["intermediate2"]) / lengths["d2"],
        "e3": (potentials["intermediate2"] - potentials["exit"]) / lengths["d3"],
    }
    if planes["exit"] > 0:
        raise ValueError("control offset makes the focus drift after exit negative")
    return dict(
        alternative_id=proposal.alternative_id,
        accelerator_topology=dict(
            topology_id="three_zone_accelerator_ideal_v1", planes_global_z_mm=planes, potentials_v=potentials
        ),
        accelerator_physics=dict(lengths_mm=lengths, fields_v_per_mm=fields, focus_drift_after_exit_mm=-planes["exit"]),
        reflectron=reflectron_values,
        requires_field_rebuild=True,
    )


def derive_bounded_control_pool(base_design: Mapping[str, Any], request: BoundedControlPoolRequest) -> dict[str, Any]:
    """Derive ordered bounded alternatives and recompute uniform fields/lengths."""

    voltage_bounds, plane_bounds, reflectron_bounds = _validate_pool_request(request)
    base_planes, base_potentials, base_reflectron = _base_values(base_design)
    request_semantic = {
        "request_id": request.request_id,
        "pool_id": request.pool_id,
        "adjustable_electrodes": list(request.adjustable_electrodes),
        "voltage_abs_bounds_v": voltage_bounds,
        "plane_abs_bounds_mm": plane_bounds,
        "reflectron_abs_bounds": reflectron_bounds,
        "proposals": [
            {
                "alternative_id": proposal.alternative_id,
                "voltage_offset_v": _proposal_mapping(proposal)[0],
                "plane_offset_mm": _proposal_mapping(proposal)[1],
                "reflectron_offset": _proposal_mapping(proposal)[2],
            }
            for proposal in request.proposals
        ],
    }
    request_sha256 = _canonical_sha256(request_semantic)
    variants = [
        _compile_one(
            request,
            proposal,
            voltage_bounds=voltage_bounds,
            plane_bounds=plane_bounds,
            reflectron_bounds=reflectron_bounds,
            base_planes=base_planes,
            base_potentials=base_potentials,
            base_reflectron=base_reflectron,
        )
        for proposal in request.proposals
    ]
    semantic = {
        "schema_version": 1,
        "role": "oa_bounded_physical_control_pool",
        "scientific_qualification": "not_granted",
        "research_authorization": False,
        "base_design_sha256": _canonical_sha256(base_design),
        "request": request_semantic,
        "request_sha256": request_sha256,
        "alternative_ids": [item["alternative_id"] for item in variants],
        "claim_limit": "Bounded physical alternatives only; native fields, selection and research qualification are not computed.",
    }
    return {**semantic, "variants": variants, "semantic_sha256": _canonical_sha256(semantic)}
