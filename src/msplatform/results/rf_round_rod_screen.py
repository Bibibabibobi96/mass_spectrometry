"""Read and validate the original measured circular-rod field-screen evidence only."""
from __future__ import annotations
import csv
import json
import math
from pathlib import Path
from msplatform.io.manifest_records import record_path, verified_successful_run_reference, verify_record

def _validated_selected_samples(rows: list[dict[str, str]], contract: dict, design: dict) -> list[dict[str, str]]:
    """Bind the selected solver samples to the governed rods and frozen sampling grid."""
    geometry = design["geometry_mm"]
    ratio = float(geometry["rod_radius_ratio"])
    r0 = float(geometry["inscribed_radius_r0"])
    sweep = contract["geometry_mm"]["rod_radius_ratio_sweep"]
    close = lambda a, b: math.isclose(a, b, rel_tol=1e-10, abs_tol=1e-9)
    if sum(close(float(value), ratio) for value in sweep) != 1:
        raise ValueError("field-screen sweep must contain the selected rod ratio exactly once")
    rods = geometry["rod_array"]["rods"]
    gaps = [math.hypot(float(a["center_x_mm"]) - float(b["center_x_mm"]),
                       float(a["center_y_mm"]) - float(b["center_y_mm"]))
            - float(a["radius_mm"]) - float(b["radius_mm"])
            for a, b in zip(rods, rods[1:] + rods[:1], strict=True)]
    expected_gap = min(gaps)
    radii = [float(fraction) * r0 for fraction in contract["sampling"]["radius_fraction_of_r0"]]
    count = int(contract["sampling"]["azimuth_samples_per_radius"])
    if count <= 0 or not radii or any(not math.isfinite(r) or r <= 0 for r in radii):
        raise ValueError("invalid field-screen sampling grid")
    seen = set()
    selected = []
    names = ("rod_radius_ratio", "rod_radius_mm", "rod_center_radius_mm", "adjacent_surface_gap_mm",
             "sample_radius_mm", "theta_rad", "x_mm", "y_mm", "potential_V")
    for row in rows:
        try:
            values = {name: float(row[name]) for name in names}
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("field-screen sample has missing or invalid values") from exc
        if not all(math.isfinite(value) for value in values.values()):
            raise ValueError("field-screen sample has nonfinite values")
        if not close(values["rod_radius_ratio"], ratio):
            continue
        if not all(close(values[key], expected) for key, expected in (
            ("rod_radius_mm", float(geometry["rod_radius"])),
            ("rod_center_radius_mm", float(geometry["rod_center_radius"])),
            ("adjacent_surface_gap_mm", expected_gap),
        )):
            raise ValueError("field-screen sample rod geometry differs from resolved design")
        radius_matches = [i for i, radius in enumerate(radii) if close(values["sample_radius_mm"], radius)]
        angle_index = round(values["theta_rad"] * count / (2 * math.pi))
        if (len(radius_matches) != 1 or not 0 <= angle_index < count
                or not close(values["theta_rad"], angle_index * 2 * math.pi / count)
                or not close(values["x_mm"], values["sample_radius_mm"] * math.cos(values["theta_rad"]))
                or not close(values["y_mm"], values["sample_radius_mm"] * math.sin(values["theta_rad"]))):
            raise ValueError("field-screen sample coordinates differ from frozen sampling grid")
        index = (radius_matches[0], angle_index)
        if index in seen:
            raise ValueError("duplicate field-screen sample")
        seen.add(index)
        selected.append(row)
    if len(seen) != len(radii) * count:
        raise ValueError("field-screen selected sample grid is incomplete")
    return selected


def load_source(manifest_path: Path, *, expected_design: dict, retention_classifier=None) -> tuple[Path, dict, list[dict[str, str]]]:
    manifest_path = Path(manifest_path).resolve(strict=True)
    if manifest_path.name != "run_manifest.json":
        raise ValueError("field-screen source requires its explicit run_manifest.json")
    source_dir = manifest_path.parent
    source_run_id = source_dir.name
    project_id = expected_design["identity"]["project_id"]
    manifest = json.loads((source_dir / "run_manifest.json").read_text(encoding="utf-8-sig"))
    if (manifest.get("status") != "success" or manifest.get("project") != project_id
            or manifest.get("mode") != "round_rod_field_screen" or manifest.get("run_id") != source_run_id):
        raise ValueError("field-screen source manifest is not a successful run for this project")
    config_record = manifest["run_config"]
    if record_path(config_record, base_dir=source_dir) != (source_dir / "run_config.json").resolve():
        raise ValueError("field-screen source run configuration is not locally bound")
    verify_record("field-screen source run configuration", config_record, base_dir=source_dir)
    config = json.loads((source_dir / "run_config.json").read_text(encoding="utf-8-sig"))
    if any(config.get(key) != manifest.get(key) for key in ("run_id", "project", "mode")):
        raise ValueError("field-screen source run configuration identity differs")
    def consumed(relative: str) -> Path:
        return verified_successful_run_reference(source_dir, relative, project=project_id,
                                                 mode="round_rod_field_screen", manifest=manifest, retention_classifier=retention_classifier)
    source_design = json.loads(consumed("inputs/multipole_resolved_design.json").read_text(encoding="utf-8-sig"))
    if source_design.get("identity") != expected_design["identity"]:
        raise ValueError("field-screen source structural identity differs from selected transport design")
    source_geometry, selected_geometry = source_design["geometry_mm"], expected_design["geometry_mm"]
    for key in ("inscribed_radius_r0", "rod_radius_ratio", "rod_radius", "rod_center_radius", "rod_z_min", "rod_z_max"):
        if not math.isclose(float(source_geometry[key]), float(selected_geometry[key]), rel_tol=0, abs_tol=1e-12):
            raise ValueError(f"field-screen source geometry differs from selected design: {key}")
    if source_geometry["rod_array"] != selected_geometry["rod_array"]:
        raise ValueError("field-screen source rod array differs from selected design")
    if (source_design["coordinate"] != expected_design["coordinate"]
            or not math.isclose(float(expected_design["coordinate"]["orientation_rad"]), 0.0, rel_tol=0, abs_tol=1e-12)):
        raise ValueError("field-screen source requires the actual zero-orientation rod array")
    screen_contract = json.loads(consumed("inputs/round_rod_field_screen.json").read_text(encoding="utf-8-sig"))
    identity = expected_design["identity"]
    if (screen_contract.get("project_id") != project_id or screen_contract.get("role") != "multipole_round_rod_field_screen_contract"
            or screen_contract["multipole"] != {"radial_order_n": identity["radial_order_n"], "electrode_count": identity["electrode_count"]}
            or not math.isclose(float(screen_contract["geometry_mm"]["inscribed_radius_r0"]),
                                float(selected_geometry["inscribed_radius_r0"]), rel_tol=0, abs_tol=1e-12)):
        raise ValueError("field-screen contract geometry differs from selected design")
    with consumed("results/round_rod_potential_samples.csv").open(newline="", encoding="utf-8-sig") as stream:
        rows = list(csv.DictReader(stream))
    return source_dir, screen_contract, _validated_selected_samples(rows, screen_contract, expected_design)


def _verify_frozen_source(frozen: dict[str, Path], source_dir: Path, initial_manifest: dict) -> None:
    manifest = json.loads(frozen["field_screen_manifest"].read_text(encoding="utf-8-sig"))
    if manifest != initial_manifest:
        raise ValueError("field-screen manifest changed while inputs were frozen")
    for name, relative in (("field_screen_design", "inputs/multipole_resolved_design.json"),
                           ("field_screen_contract", "inputs/round_rod_field_screen.json"),
                           ("field_screen_samples", "results/round_rod_potential_samples.csv")):
        expected = (source_dir / relative).resolve()
        records = [record for record in [*manifest.get("inputs", {}).values(), *manifest.get("outputs", [])]
                   if record_path(record, base_dir=source_dir) == expected]
        if len(records) != 1:
            raise ValueError("field-screen frozen input is not uniquely bound")
        verify_record(name, {**records[0], "path": str(frozen[name])})
