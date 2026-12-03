"""The declared paired-source OA working-point comparison policy."""
from typing import Any
from msplatform.assembly.models.oa_tof.ideal_source_comparison import NumericalSourceSpec, build_working_point
from msplatform.components.orthogonal_accelerator.three_zone_ideal_theory import OuterGeometry
from msplatform.assembly.models.oa_tof.ideal_time_of_flight import ReflectronGeometry


def _working_points(config: dict[str, Any]) -> dict[str, Any]:
    source = NumericalSourceSpec(**config["source"])
    outer, mirror = OuterGeometry(**config["outer"]), ReflectronGeometry(**config["reflectron"])
    points = {}
    for name, eta, slope in (
        ("three_zone_uncorrelated_setting", config["three_zone_eta"], 0.0),
        ("three_zone_matched", config["three_zone_eta"], source.velocity_slope_m_per_s_per_mm),
        ("two_zone_matched", 0.0, source.velocity_slope_m_per_s_per_mm),
    ):
        points[name] = build_working_point(source, outer, mirror, eta=eta,
                                          design_velocity_slope_m_per_s_per_mm=slope,
                                          focus_drift_mm=config["focus_drift_mm"])
    return points
