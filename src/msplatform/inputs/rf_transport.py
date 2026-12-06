"""Explicit finite transport, interface-readiness and RF mass-filter requests."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal


_SIMION_NATIVE_INT_MAX = (1 << 31) - 1


def _paths(**values):
    for name, value in values.items():
        if value is not None and not isinstance(value, Path):
            raise TypeError(f"{name} requires an explicit Path")


def _solver_layout(solver, layout):
    if solver not in {"simion", "comsol"}:
        raise ValueError("RF solver must be simion or comsol")
    if (solver == "simion") != (layout is not None):
        raise ValueError("SIMION requires a current layout reference; COMSOL does not consume one")
    _paths(layout_template_reference=layout)


def _validate_simion_numerical_values(steps, quality, *, defaults=False):
    if (defaults or steps is not None) and (type(steps) is not int or not 4 <= steps <= _SIMION_NATIVE_INT_MAX):
        label = "baseline_rf_steps_per_period" if defaults else "rf_steps_per_period"
        raise ValueError(f"{label} must be an integer of at least four and at most {_SIMION_NATIVE_INT_MAX}")
    if (defaults or quality is not None) and (type(quality) is not int or not 1 <= quality <= _SIMION_NATIVE_INT_MAX):
        raise ValueError(f"trajectory_quality must be a positive integer at most {_SIMION_NATIVE_INT_MAX}")


def validate_simion_numerical_defaults(document):
    """Check exact quadrupole JSON defaults at public preflight."""
    _validate_simion_numerical_values(document.get("baseline_rf_steps_per_period"),
                                      document.get("trajectory_quality"), defaults=True)


def _simion_options(solver, steps, quality, predecessor, field):
    if solver == "comsol" and any(value is not None for value in (steps, quality, predecessor, field)):
        raise ValueError("SIMION-only numerical/recovery inputs are not COMSOL inputs")
    _validate_simion_numerical_values(steps, quality)
    _paths(continuation_predecessor=predecessor, native_field_manifest=field)
    if any(path is not None and path.name != "run_manifest.json" for path in (predecessor, field)):
        raise ValueError("RF replay selections must name their explicit run_manifest.json")


@dataclass(frozen=True)
class FiniteRFTransportRequest:
    solver: Literal["comsol", "simion"]
    resolved_runtime_profile: Path
    layout_template_reference: Path | None = None
    evidence_contract: Path | None = None
    particle_source: Path | None = None
    source_family: Path | None = None
    operating_point_id: str | None = None
    continuation_predecessor: Path | None = None
    native_field_manifest: Path | None = None

    def __post_init__(self):
        _solver_layout(self.solver, self.layout_template_reference)
        _paths(resolved_runtime_profile=self.resolved_runtime_profile, evidence_contract=self.evidence_contract,
               particle_source=self.particle_source, source_family=self.source_family)
        if self.resolved_runtime_profile is None:
            raise ValueError("finite transport requires its resolved runtime profile")
        if (self.source_family is None) != (self.operating_point_id is None):
            raise ValueError("source family and operating point must be selected together")
        _simion_options(self.solver, None, None, self.continuation_predecessor, self.native_field_manifest)


@dataclass(frozen=True)
class RFInterfaceTransportRequest:
    solver: Literal["comsol", "simion"]
    scientific_mode: Path
    interface_contract: Path
    particle_table: Path
    particle_bundle_metadata: Path
    source_family: Path
    particle_distribution: Path
    solver_numerics_contract: Path
    operating_point: str
    layout_template_reference: Path | None = None
    official_solver_numerics_contract: Path | None = None
    solver_numerics_profile_id: str | None = None
    limits: Path | None = None
    numerical_experiment_id: str | None = None
    rf_steps_per_period: int | None = None
    trajectory_quality: int | None = None
    continuation_predecessor: Path | None = None
    native_field_manifest: Path | None = None
    release_construction_gate: bool = False
    exploration: bool = False

    def __post_init__(self):
        _solver_layout(self.solver, self.layout_template_reference)
        required = {name: getattr(self, name) for name in ("scientific_mode", "interface_contract",
            "particle_table", "particle_bundle_metadata", "source_family", "particle_distribution",
            "solver_numerics_contract")}
        _paths(**required, official_solver_numerics_contract=self.official_solver_numerics_contract, limits=self.limits)
        if any(value is None for value in required.values()) or not isinstance(self.operating_point, str) or not self.operating_point:
            raise ValueError("interface readiness requires all explicit source and mode inputs")
        if self.solver == "comsol":
            if any(value is None for value in (self.official_solver_numerics_contract, self.solver_numerics_profile_id, self.limits)):
                raise ValueError("COMSOL interface requires official numerics, profile and limits")
            if self.exploration:
                raise ValueError("Exploration is an existing SIMION interface option")
        elif any(value is not None for value in (self.official_solver_numerics_contract, self.solver_numerics_profile_id,
                                               self.limits, self.numerical_experiment_id)) or self.release_construction_gate:
            raise ValueError("COMSOL-only interface inputs cannot be silently ignored")
        if type(self.release_construction_gate) is not bool or type(self.exploration) is not bool:
            raise TypeError("interface flags must be explicit booleans")
        _simion_options(self.solver, self.rf_steps_per_period, self.trajectory_quality,
                        self.continuation_predecessor, self.native_field_manifest)


@dataclass(frozen=True)
class RFMassFilterRequest:
    solver: Literal["comsol", "simion"]
    source_ion: Path
    solver_numerics_contract: Path
    layout_template_reference: Path | None = None
    solver_numerics_profile_id: str | None = None
    rf_steps_per_period: int | None = None
    trajectory_quality: int | None = None
    continuation_predecessor: Path | None = None
    native_field_manifest: Path | None = None
    exploration: bool = False

    def __post_init__(self):
        _solver_layout(self.solver, self.layout_template_reference)
        _paths(source_ion=self.source_ion, solver_numerics_contract=self.solver_numerics_contract)
        if self.source_ion is None or self.solver_numerics_contract is None:
            raise ValueError("mass filter requires explicit source ION and numerical contract")
        if self.solver == "comsol" and not self.solver_numerics_profile_id:
            raise ValueError("COMSOL mass filter requires its numerical profile")
        if self.solver == "simion" and self.solver_numerics_profile_id is not None:
            raise ValueError("SIMION mass filter uses the selected contract without a COMSOL profile")
        if type(self.exploration) is not bool or (self.solver == "comsol" and self.exploration):
            raise ValueError("Exploration is an explicit SIMION option")
        _simion_options(self.solver, self.rf_steps_per_period, self.trajectory_quality,
                        self.continuation_predecessor, self.native_field_manifest)
