"""Independent source-only diagnostic requests; no prospective research admission."""

from __future__ import annotations

from typing import TYPE_CHECKING
from dataclasses import dataclass
from pathlib import Path
from collections.abc import Mapping
from msplatform.io.manifest_records import validate_file_record

if TYPE_CHECKING:
    from msplatform.assembly.models.oa_tof.axial_focusability import AxialFocusDesign


@dataclass(frozen=True)
class OaSourceAssessmentRequest:
    state_table: Mapping
    source_id: str
    cohort_salt: str
    mother_particle_count: int
    time_series_sample_index: int | None = None
    bootstrap_replicates: int = 200
    bootstrap_seed: int = 20260825

    def __post_init__(self):
        value = validate_file_record(self.state_table, "recorded pre-pulse source")
        if not Path(value["path"]).is_absolute():
            raise ValueError("source state requires an absolute identity")
        object.__setattr__(self, "state_table", value)
        if any(not isinstance(value, str) or not value.strip() for value in (self.source_id, self.cohort_salt)):
            raise ValueError("source ID and cohort salt must be explicit")
        if type(self.mother_particle_count) is not int or self.mother_particle_count < 1:
            raise ValueError("mother particle count must be positive")
        if self.time_series_sample_index is not None and (
            type(self.time_series_sample_index) is not int or self.time_series_sample_index < 1
        ):
            raise ValueError("time-series anchor must be one positive sample index")
        if (
            type(self.bootstrap_replicates) is not int
            or self.bootstrap_replicates < 1
            or type(self.bootstrap_seed) is not int
        ):
            raise ValueError("bootstrap policy requires a positive count and explicit integer seed")


@dataclass(frozen=True)
class OaSourceConditionComparisonRequest:
    first_run_id: str
    second_run_id: str


@dataclass(frozen=True)
class OaRealFieldSelectionRequest:
    """Independent diagnostic over one published source and explicit recorded pairs."""

    source_run_id: str
    pool: Mapping
    paired_observations: Mapping
    state_scale: tuple[float, ...]

    def __post_init__(self):
        import math
        import re

        if not isinstance(self.source_run_id, str) or re.fullmatch(r"[0-9a-f]{32}", self.source_run_id) is None:
            raise ValueError("field selection requires an explicit source Store run ID")
        for name in ("pool", "paired_observations"):
            record = validate_file_record(getattr(self, name), "field selection " + name)
            if not Path(record["path"]).is_absolute():
                raise ValueError("field selection inputs require absolute identities")
            object.__setattr__(self, name, record)
        if (len(self.state_scale) != 6
                or any(type(value) not in (int, float) or not math.isfinite(value) or value <= 0
                       for value in self.state_scale)):
            raise ValueError("state_scale requires six positive finite values")
        object.__setattr__(self, "state_scale", tuple(float(value) for value in self.state_scale))


@dataclass(frozen=True)
class OaAxialFocusabilityRequest:
    first_run_id: str
    second_run_id: str
    designs: tuple[AxialFocusDesign, AxialFocusDesign]
    mass_to_charge_th: float
    bootstrap_replicates: int = 200
    bootstrap_seed: int = 20260825
    claim_target: str = "source_weighted_focus_prediction"

    def __post_init__(self):
        import numpy as np
        from msplatform.assembly.models.oa_tof.axial_focusability import AxialFocusDesign
        from msplatform.components.orthogonal_accelerator.three_zone_ideal_theory import AffineSource

        if (
            not isinstance(self.designs, tuple)
            or len(self.designs) != 2
            or any(not isinstance(x, AxialFocusDesign) for x in self.designs)
            or self.designs[0].include_eta
            or not self.designs[1].include_eta
        ):
            raise ValueError("explicit designs must be two-zone then three-zone")
        if (
            type(self.mass_to_charge_th) not in (int, float)
            or not np.isfinite(self.mass_to_charge_th)
            or self.mass_to_charge_th <= 0
        ):
            raise ValueError("axial reduction needs its explicit positive mass-to-charge")
        reference = AffineSource.from_velocity(
            mass_to_charge_th=self.mass_to_charge_th,
            center_extraction_position_mm=self.designs[0].source.center_extraction_position_mm,
            center_velocity_m_per_s=0.0,
            velocity_slope_m_per_s_per_mm=0.0,
        )
        if any(
            design.source.time_scale_s_sqrt_v_per_mm != reference.time_scale_s_sqrt_v_per_mm for design in self.designs
        ):
            raise ValueError("explicit mass-to-charge differs from the designs canonical time scale")
        left, right = self.designs
        if (
            left.source != right.source
            or left.outer != right.outer
            or left.reflectron != right.reflectron
            or left.inner != right.inner
            or not np.array_equal(left.parameter_scale, right.parameter_scale[:2])
        ):
            raise ValueError("two/three-zone comparison requires the same source, geometry and reference controls")
        if (
            type(self.bootstrap_replicates) is not int
            or self.bootstrap_replicates < 1
            or type(self.bootstrap_seed) is not int
        ):
            raise ValueError("invalid axial bootstrap policy")
        if self.claim_target not in ("source_weighted_focus_prediction", "additional_control_direction"):
            raise ValueError("unsupported independent axial claim target")


def parse_axial_designs(document):
    """Resolve explicit physical designs, with no old theory/phase author lookup."""
    import numpy as np
    from msplatform.assembly.models.oa_tof.axial_focusability import AxialFocusDesign
    from msplatform.components.orthogonal_accelerator.three_zone_ideal_theory import AffineSource, OuterGeometry
    from msplatform.assembly.models.oa_tof.ideal_time_of_flight import InnerSolution, ReflectronGeometry

    if (
        not isinstance(document, dict)
        or set(document) != {"schema_version", "role", "designs", "mass_to_charge_th"}
        or type(document["schema_version"]) is not int
        or document["schema_version"] != 1
        or document["role"] != "oa_axial_focusability_designs"
        or not isinstance(document["designs"], list)
        or len(document["designs"]) != 2
    ):
        raise ValueError("current axial design author role/version differs")
    result = []
    for value in document["designs"]:
        if not isinstance(value, dict) or set(value) != {
            "source",
            "outer",
            "reflectron",
            "inner",
            "include_eta",
            "parameter_scale",
        }:
            raise ValueError("axial physical design fields differ")
        if type(value["include_eta"]) is not bool:
            raise ValueError("include_eta must be explicit")
        scale = np.asarray(value["parameter_scale"], dtype=float)
        if (
            scale.shape != ((3,) if value["include_eta"] else (2,))
            or not np.isfinite(scale).all()
            or (scale <= 0).any()
        ):
            raise ValueError("axial physical parameter scales differ")
        result.append(
            AxialFocusDesign(
                AffineSource(**value["source"]),
                OuterGeometry(**value["outer"]),
                ReflectronGeometry(**value["reflectron"]),
                InnerSolution(**value["inner"]),
                value["include_eta"],
                scale,
            )
        )
    if result[0].include_eta or not result[1].include_eta:
        raise ValueError("two-zone reference must precede three-zone design")
    designs = tuple(result)
    # Validate the explicit mass and canonical source scale through the same
    # public request boundary; never infer mass by inverting a rounded scale.
    OaAxialFocusabilityRequest("validation", "validation", designs, document["mass_to_charge_th"])
    return designs
