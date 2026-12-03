"""Prepare recorded axial source input for focusability analysis."""
from pathlib import Path
import numpy as np
from msplatform.components.single_reflection_oa_tof.source_cohorts import assign_detector_blind_cohorts
from msplatform.results.oa_recorded_axial_source import read_recorded_axial_source
from msplatform.assembly.models.oa_tof.axial_focusability import AxialC2Source

def load_c2_axial_source(
    *, assessment_path: Path, mass_to_charge_th: float, release_position_mm: float
) -> AxialC2Source:
    """Load the declared recorded axial source and assign its blind cohorts."""
    recorded = read_recorded_axial_source(assessment_path)
    roles = np.asarray(
        [item.role for item in assign_detector_blind_cohorts(
            recorded["particle_ids"], salt=recorded["cohort_salt"]
        )], dtype=str,
    )
    return AxialC2Source(
        recorded["source_id"], recorded["particle_ids"], recorded["z_mm"],
        recorded["vz_m_per_s"], roles, recorded["degree"],
        float(mass_to_charge_th), float(release_position_mm),
    )
