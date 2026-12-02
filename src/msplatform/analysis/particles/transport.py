"""Scalar transport observations; acceptance and physical fate are caller facts."""
from __future__ import annotations

import math
from statistics import stdev
from typing import Sequence


def summarize_transport_observations(*, accepted_radii_mm: Sequence[float],
                                     accepted_energies_eV: Sequence[float],
                                     maximum_path_radii_mm: Sequence[float],
                                     entrance_radii_mm: Sequence[float],
                                     exit_radii_mm: Sequence[float],
                                     entrance_limit_mm: float | None,
                                     exit_limit_mm: float | None) -> dict[str, float | int | None]:
    """Summarize an already selected terminal cohort using mm and eV.

    Empty accepted samples yield unavailable radius/energy moments; the complete
    observed path cohort must be nonempty. Energies use arithmetic mean and
    sample standard deviation (ddof=1), with no weight inference. Port counts
    include only finite recorded crossing radii; nonfinite/missing observations
    are not counted as passed. None means no radial aperture cut, not zero.
    This function does not infer a detector, transmission, loss or acceptance.
    """
    if not len(maximum_path_radii_mm):
        raise ValueError("trajectory observation cohort must be nonempty")
    if len(accepted_radii_mm) != len(accepted_energies_eV):
        raise ValueError("accepted radius and energy observations must cover the same cohort")
    for values in (accepted_radii_mm, accepted_energies_eV, maximum_path_radii_mm):
        if any(not math.isfinite(value) for value in values):
            raise ValueError("selected transport observations must be finite")
    radii, energies = accepted_radii_mm, accepted_energies_eV
    return {
        "entrance_passed": sum(entrance_limit_mm is None or value <= entrance_limit_mm
                               for value in entrance_radii_mm if math.isfinite(value)),
        "exit_passed": sum(exit_limit_mm is None or value <= exit_limit_mm
                           for value in exit_radii_mm if math.isfinite(value)),
        "exit_rms_radius_mm": math.sqrt(sum(value * value for value in radii) / len(radii)) if len(radii) else None,
        "mean_output_energy_eV": sum(energies) / len(energies) if len(energies) else None,
        "output_energy_standard_deviation_eV": stdev(energies) if len(energies) > 1 else None,
        "maximum_trajectory_radius_mm": max(maximum_path_radii_mm),
    }
