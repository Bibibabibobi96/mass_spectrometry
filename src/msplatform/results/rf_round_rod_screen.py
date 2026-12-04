"""Typed round-rod field screen and explicitly bound historical observations."""
from __future__ import annotations
from contextlib import contextmanager
import csv
import json
import math
from pathlib import Path
import pyarrow as pa
import pyarrow.parquet as pq
from msplatform.io.manifest_records import (guarded_input_records, record_path, validate_file_record,
    verified_successful_run_reference, verify_record)

SAMPLE_COLUMNS = ("rod_radius_ratio", "rod_radius_mm", "rod_center_radius_mm", "adjacent_surface_gap_mm",
                  "sample_radius_mm", "theta_rad", "x_mm", "y_mm", "potential_V")
SAMPLE_FILENAME = "round_rod_potential_samples.parquet"
_HISTORICAL_FILENAME = "round_rod_potential_samples.csv"
_SAMPLE_PRODUCT = "round_rod_field_samples"
_FORMAT = "rf_round_rod_field_samples_parquet_v1"
_SCHEMA = pa.schema([pa.field(name, pa.float64(), nullable=False) for name in SAMPLE_COLUMNS],
                   metadata={b"msplatform": b'{"format":"rf_round_rod_field_samples_parquet_v1","units":{"length":"mm","theta":"rad","potential":"V"}}'})


def read_native_screen_csv(path: Path) -> list[dict[str, float]]:
    """Decode the fixed COMSOL wire (also the original format of sealed runs)."""
    with path.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        if tuple(reader.fieldnames or ()) != SAMPLE_COLUMNS:
            raise ValueError("round-rod field-screen sample columns differ")
        rows = []
        for row in reader:
            try:
                if set(row) != set(SAMPLE_COLUMNS):
                    raise ValueError("wrong row width")
                values = {name: float(row[name]) for name in SAMPLE_COLUMNS}
            except (TypeError, ValueError) as error:
                raise ValueError("round-rod field-screen row is invalid") from error
            if not all(math.isfinite(value) for value in values.values()):
                raise ValueError("round-rod field-screen row is not finite")
            rows.append(values)
    return rows


def write_screen_samples(path: Path, rows: list[dict[str, float]]) -> dict:
    table = pa.Table.from_pylist(rows, schema=_SCHEMA)
    with path.open("xb") as stream:
        pq.write_table(table, stream)
    return {_SAMPLE_PRODUCT: dict(format=_FORMAT, rows=table.num_rows)}


@contextmanager
def _open_typed_screen_samples(path: Path, count: int):
    with pq.ParquetFile(path) as table:
        if not table.schema_arrow.equals(_SCHEMA, check_metadata=True) or table.metadata.num_rows != count:
            raise ValueError("typed round-rod field-screen schema or row count differs")
        yield table


def _sample_record(source_dir: Path, manifest: dict) -> tuple[dict, int | None]:
    """Select one manifest-bound product, never one of two on-disk filenames."""
    declarations = {
        name: [record for record in manifest.get("outputs", ())
               if record_path(record, base_dir=source_dir) == (source_dir / "results" / name).resolve()]
        for name in (SAMPLE_FILENAME, _HISTORICAL_FILENAME)
    }
    if _SAMPLE_PRODUCT not in manifest:
        selected, other, count = _HISTORICAL_FILENAME, SAMPLE_FILENAME, None
    else:
        product = manifest[_SAMPLE_PRODUCT]
        if (not isinstance(product, dict) or set(product) != {"format", "rows"} or product["format"] != _FORMAT
                or type(product["rows"]) is not int or product["rows"] <= 0):
            raise ValueError("Current round-rod field-screen sample declaration differs")
        selected, other, count = SAMPLE_FILENAME, _HISTORICAL_FILENAME, product["rows"]
    if len(declarations[selected]) != 1 or declarations[other]:
        raise ValueError("Round-rod field-screen samples are not uniquely bound by the declared format")
    path = source_dir / "results" / selected
    record = validate_file_record(declarations[selected][0], "Round-rod field-screen samples")
    if path.resolve(strict=True) != path:
        raise ValueError("Round-rod field-screen sample path aliases another file")
    return dict(record, path=str(path)), count


def read_source_samples(source_dir: Path, manifest: dict) -> tuple[dict, list[dict[str, float]]]:
    """Verify and read the selected table using its exact original file identity."""
    record, count = _sample_record(source_dir, manifest)
    with guarded_input_records((record,)):
        path = Path(record["path"])
        if count is None:
            rows = read_native_screen_csv(path)
        else:
            with _open_typed_screen_samples(path, count) as table:
                rows = table.read().to_pylist()
    return record, rows


@contextmanager
def open_round_rod_field_samples(manifest_record, *, batch_size: int = 4096):
    """Batch-read the current published table; legacy CSV remains cold-read only."""
    if type(batch_size) is not int or batch_size <= 0:
        raise ValueError("Positive round-rod field-screen batch size required")
    record = validate_file_record(manifest_record, "Round-rod field-screen manifest")
    with guarded_input_records((record,)):
        path = Path(record["path"]).resolve(strict=True)
        manifest = json.loads(path.read_text(encoding="utf-8-sig"))
        if (path.name != "run_manifest.json" or manifest.get("status") != "success"
                or manifest.get("project") != "rf_multipole_ion_optics"
                or manifest.get("mode") != "round_rod_field_screen" or manifest.get("run_id") != path.parent.name):
            raise ValueError("A successful round-rod field-screen manifest is required")
        table_record, count = _sample_record(path.parent, manifest)
        if count is None:
            raise ValueError("A current typed round-rod field-screen table is required")
        with (guarded_input_records((table_record,)),
              _open_typed_screen_samples(Path(table_record["path"]), count) as table):
            yield table.schema_arrow, table.iter_batches(batch_size=batch_size)


def _validated_selected_samples(rows: list[dict[str, float]], contract: dict, design: dict) -> list[dict[str, float]]:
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
    for row in rows:
        try:
            values = {name: float(row[name]) for name in SAMPLE_COLUMNS}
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


def load_source(manifest_path: Path, *, expected_design: dict, retention_classifier=None) -> tuple[Path, dict, list[dict[str, float]]]:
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
    _, rows = read_source_samples(source_dir, manifest)
    return source_dir, screen_contract, _validated_selected_samples(rows, screen_contract, expected_design)


def _verify_frozen_source(frozen: dict[str, Path], source_dir: Path, initial_manifest: dict) -> None:
    manifest = json.loads(frozen["field_screen_manifest"].read_text(encoding="utf-8-sig"))
    if manifest != initial_manifest:
        raise ValueError("field-screen manifest changed while inputs were frozen")
    for name, relative in (("field_screen_design", "inputs/multipole_resolved_design.json"),
                           ("field_screen_contract", "inputs/round_rod_field_screen.json")):
        expected = (source_dir / relative).resolve()
        records = [record for record in [*manifest.get("inputs", {}).values(), *manifest.get("outputs", [])]
                   if record_path(record, base_dir=source_dir) == expected]
        if len(records) != 1:
            raise ValueError("field-screen frozen input is not uniquely bound")
        verify_record(name, {**records[0], "path": str(frozen[name])})
