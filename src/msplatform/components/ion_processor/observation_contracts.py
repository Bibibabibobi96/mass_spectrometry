"""Pure IP source-scope and recorded observation contracts."""
from __future__ import annotations

import math
from typing import Any
from msplatform.contracts.particle_count import validate_positive_particle_count
from msplatform.contracts.particle_count_policy import validate_standard_particle_count


def validate_source_profile(config: dict[str, Any]) -> str:
    """Validate explicit study scope and count without upgrading exploration."""
    profile = config["source_profile"]
    if profile == "upstream":
        if "injected_source" not in config or config["source"]["particle_count"] < 0:
            raise ValueError("upstream source requires its frozen admission contract")
        return profile
    count = validate_positive_particle_count(config["source"]["particle_count"])
    if profile == "functional":
        validate_standard_particle_count(count)
    elif profile != "exploration":
        raise ValueError("source_profile must be functional or exploration")
    return profile

def derive_numerical_boundaries(projection: dict[str, Any]) -> dict[str, Any]:
    """Place numerical observations inside both native axial domain ends.

    This midpoint is an observation/termination surface, not metal. It leaves
    the native geometry and GEM unchanged and uses only the frozen projection.
    """
    ends = [solid["max_mm"][0] for electrode in projection["electrodes"]
            if electrode["name"] == "exit_lens" for solid in electrode["solids"]
            if solid["shape"] == "box"]
    if not ends:
        raise ValueError("exit lens solid is required for numerical boundary")
    last_lens = max(ends)
    domain_end = projection["maximum_mm"][0]
    boundary = (last_lens + domain_end) / 2
    if not all(math.isfinite(value) for value in (last_lens, domain_end, boundary)) or not last_lens < boundary < domain_end:
        raise ValueError("numerical downstream exit must lie after lens and inside PA domain")
    origin, grid = projection["origin_mm"][0], projection["grid_mm"]
    upstream = origin + grid
    if not all(math.isfinite(value) for value in (origin, grid, upstream)) or grid <= 0 or not origin < upstream < boundary:
        raise ValueError("numerical upstream exit must lie one positive PA cell inside domain")
    return {"schema_version": 2, "role": "native_numerical_observation_boundaries",
            "upstream_exit_x_mm": upstream, "downstream_exit_x_mm": boundary,
            "classification": "numerical_observation_not_metal"}

def validate_numerical_boundaries(boundaries: dict, projection: dict, *, recorded: bool = False) -> None:
    """Validate active observations or an explicit read-only historical record."""
    expected = derive_numerical_boundaries(projection)
    if recorded and set(boundaries) == {"downstream_exit_x_mm", "classification"}:
        expected = {key: expected[key] for key in boundaries}
    if boundaries != expected:
        raise ValueError("numerical observation boundaries differ from their derived authority")

def validate_diagnostics_config(config: dict) -> None:
    """Validate the complete diagnostic author contract before solver startup."""
    contract = config
    expected = {"schema_version", "role", "max_ordinary_bracket_us", "max_extraction_bracket_us", "evolution_interval_us", "png_dpi", "snapshots", "stage_labels"}
    if set(contract) != expected or contract["schema_version"] != 1 or contract["role"] != "ion_processor_diagnostics":
        raise ValueError("unsupported diagnostics contract")
    for key in ("max_ordinary_bracket_us", "max_extraction_bracket_us", "evolution_interval_us", "png_dpi"):
        if isinstance(contract[key], bool) or not isinstance(contract[key], (int, float)) or not math.isfinite(contract[key]) or contract[key] <= 0:
            raise ValueError(f"invalid diagnostics {key}")
    if contract["png_dpi"] < 180:
        raise ValueError("diagnostic PNG requires at least 180 DPI")
    labels = []
    allowed_anchors = {"epoch_us", "capture_end_us", "transfer_end_us", "lift_end_us", "extraction_start_us", "terminal_us", "primary_quench_us", "pulse_start_us"}
    if not isinstance(contract["snapshots"], list) or not contract["snapshots"]:
        raise ValueError("diagnostic snapshots must be nonempty")
    for item in contract["snapshots"]:
        if not isinstance(item, dict) or set(item) != {"label", "anchor", "offset_us"}:
            raise ValueError("snapshot must declare label/anchor/offset")
        if not isinstance(item["label"], str) or not item["label"] or item["anchor"] not in allowed_anchors:
            raise ValueError("invalid snapshot label or schedule anchor")
        if isinstance(item["offset_us"], bool) or not isinstance(item["offset_us"], (int,float)) or not math.isfinite(item["offset_us"]):
            raise ValueError("snapshot offset must be finite numeric")
        labels.append(item["label"])
    if len(set(labels)) != len(labels) or not isinstance(contract["stage_labels"], list) or not contract["stage_labels"] or not set(contract["stage_labels"]) <= set(labels):
        raise ValueError("duplicate or missing diagnostic stage label")

def validate_field_diagnostics_config(config: dict[str, Any]) -> None:
    """Reject unknown sampling controls, nonfinite inputs and unsupported stages."""
    keys = {"schema_version", "epsilon_us", "stages", "sections", "section_radius_scale", "fit_radius_scale",
            "section_grid_multiple", "axial_grid_multiple", "orthogonal_grid_multiple", "quiver_stride",
            "maximum_samples", "figure_width_mm", "figure_height_mm", "dpi"}
    if set(config) != keys or config["schema_version"] != 1:
        raise ValueError("unsupported field diagnostics schema/fields")
    for key in keys - {"schema_version", "stages", "sections"}:
        value = config[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise ValueError(f"field diagnostics {key} must be positive and finite")
    for key in ("section_grid_multiple", "axial_grid_multiple", "orthogonal_grid_multiple", "quiver_stride", "maximum_samples", "dpi"):
        if int(config[key]) != config[key]:
            raise ValueError(f"field diagnostics {key} must be integer")
    if config["fit_radius_scale"] >= config["section_radius_scale"]:
        raise ValueError("fit radius must lie inside sampled cross sections")
    seen = set()
    for stage in config["stages"]:
        if set(stage) != {"stage_id", "time_ref", "component"} or not stage["stage_id"] or stage["stage_id"] in seen:
            raise ValueError("invalid/duplicate field stage")
        seen.add(stage["stage_id"])
        if stage["time_ref"] not in {"capture_mid", "transfer_mid", "pre_extraction", "quench_mid", "pulse_after"}:
            raise ValueError("unsupported field time reference")
        if stage["component"] not in {"dc", "rf_only_peak", "total"}:
            raise ValueError("unsupported native field component")
    if not seen:
        raise ValueError("field stages cannot be empty")
    seen = set()
    for section in config["sections"]:
        expected = {"section_id", "position_ref"}
        if section.get("position_ref") == "hp_fraction":
            expected.add("fraction")
            fraction = section["fraction"]
            if isinstance(fraction, bool) or not isinstance(fraction, (int, float)) or not 0 < fraction < 1:
                raise ValueError("HP section fraction must be in (0,1)")
        elif section.get("position_ref") != "lp_center":
            raise ValueError("unsupported native field section")
        if set(section) != expected or not section["section_id"] or section["section_id"] in seen:
            raise ValueError("invalid/duplicate field section")
        seen.add(section["section_id"])
    if not seen:
        raise ValueError("field sections cannot be empty")
