"""Run the C2 axial focusability screen from frozen C1 source assessments."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np

from msplatform.applications.oa_axial_focusability import load_c2_axial_source
from msplatform.assembly.models.oa_tof.axial_focusability import (
    AxialC2Design,
    evaluate_axial_focusability,
)
from msplatform.components.orthogonal_accelerator.three_zone_ideal_theory import (
    AffineSource,
    OuterGeometry,
)
from msplatform.assembly.models.oa_tof.ideal_time_of_flight import (
    InnerSolution,
    ReflectronGeometry,
)


def _load(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"{path.name} must be a JSON object")
    return value


def _designs(campaign: dict[str, Any], phase: dict[str, Any]) -> tuple[AxialC2Design, AxialC2Design]:
    frozen = campaign["frozen_source"]
    anchor = campaign["fixtures"]["low_contrast_anchor"]
    phase_source = phase["frozen_phase_space_input"]
    source = AffineSource.from_velocity(
        mass_to_charge_th=float(phase_source["mass_to_charge_Th"]),
        center_extraction_position_mm=float(phase_source["release_position_mm"]),
        center_velocity_m_per_s=float(frozen["center_velocity_m_per_s"]),
        velocity_slope_m_per_s_per_mm=float(frozen["velocity_slope_m_per_s_per_mm"]),
    )
    outer_values = anchor["outer"]
    outer = OuterGeometry(
        float(outer_values["d1_mm"]), float(outer_values["l23_mm"]),
        float(outer_values["lambda"]), float(outer_values["delta_v1_v"]),
        float(frozen["nominal_energy_per_charge_v"]),
    )
    reflectron = ReflectronGeometry(**campaign["reflectron_geometry"])
    inner_values = anchor["inner"]
    inner = InnerSolution(
        float(inner_values["u_r1_v"]), float(inner_values["f_r2_v_per_mm"]),
        float(inner_values["eta"]),
    )
    return (
        AxialC2Design(source, outer, reflectron, inner, False, np.asarray([50.0, 1.0])),
        AxialC2Design(source, outer, reflectron, inner, True, np.asarray([50.0, 1.0, 0.2])),
    )


def analyze_c2_stage(
    *, first_assessment: Path, second_assessment: Path, theory_campaign: Path,
    phase_match: Path, bootstrap_seed: int = 20260825, bootstrap_replicates: int = 200,
    claim_target: str = "source_weighted_focus_prediction",
) -> dict[str, Any]:
    """Evaluate C2 gates without consuming detector outcomes for model selection."""

    campaign, phase = _load(theory_campaign), _load(phase_match)
    two_zone, three_zone = _designs(campaign, phase)
    phase_source = phase["frozen_phase_space_input"]
    sources = [
        load_c2_axial_source(
            assessment_path=path,
            mass_to_charge_th=float(phase_source["mass_to_charge_Th"]),
            release_position_mm=float(phase_source["release_position_mm"]),
        )
        for path in (first_assessment, second_assessment)
    ]
    evaluated = evaluate_axial_focusability(sources, (two_zone, three_zone), bootstrap_seed=bootstrap_seed, bootstrap_replicates=bootstrap_replicates, claim_target=claim_target)
    return {
        "stage_id": "C2" if claim_target == "source_weighted_focus_prediction" else "C2_ADDITIONAL_CONTROL_DIRECTION",
        "conclusion": evaluated["conclusion"],
        "claim_limit": "Exact ideal-field axial z-vz oracle only; not a full 6D source, real field, transmission, peak-width, or Formal conclusion.",
        "inputs": {"c1_assessments": [str(path.resolve()) for path in (first_assessment, second_assessment)], "theory_campaign": str(theory_campaign.resolve()), "phase_match": str(phase_match.resolve())},
        "metrics": evaluated["metrics"],
        "failures": evaluated["failures"],
        "claims_supported": evaluated["claims_supported"],
        "claims_prohibited": ["Any 6D, 3D, detector, FWHM, transmission, cross-mass, or Formal claim."],
    }



def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--first-c1", required=True, type=Path)
    parser.add_argument("--second-c1", required=True, type=Path)
    parser.add_argument("--theory-campaign", required=True, type=Path)
    parser.add_argument("--phase-match", required=True, type=Path)
    parser.add_argument("--bootstrap-replicates", type=int, default=200)
    parser.add_argument("--bootstrap-seed", type=int, default=20260825)
    parser.add_argument(
        "--claim-target",
        choices=("source_weighted_focus_prediction", "additional_control_direction"),
        default="source_weighted_focus_prediction",
    )
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = analyze_c2_stage(first_assessment=args.first_c1, second_assessment=args.second_c1, theory_campaign=args.theory_campaign, phase_match=args.phase_match, bootstrap_replicates=args.bootstrap_replicates, bootstrap_seed=args.bootstrap_seed, claim_target=args.claim_target)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
