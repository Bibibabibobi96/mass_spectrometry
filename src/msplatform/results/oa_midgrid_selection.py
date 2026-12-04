"""Cold-read an explicit Store OA comparison and its bound point products."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from msplatform.contracts.machine_contracts import load_json, validate_schema, sha256
from msplatform.io.file_identity import canonical_json_sha256
from msplatform.io.manifest_records import verify_record


PRODUCT_KINDS = dict(comsol_solution="oa_two_zone_saved_model",
    simion_transport="oa_two_zone_simion_evaluation")
HISTORICAL_PRODUCT_KINDS = dict(PRODUCT_KINDS, cad_delivery="solidworks_saved_model_cad")
MATERIAL_FIELDS = ("row_sha256", "particle_source_seed", "allowed_variation_axes",
                   "request", "design_change", "resource_budget", "compiled_baseline_sha256")


def _bound_path(record: dict[str, Any], root: Path, label: str) -> Path:
    relative = Path(record["path"])
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError(f"{label} must be publication-relative")
    path = (root / relative).resolve(strict=True)
    if not path.is_relative_to(root):
        raise ValueError(f"{label} escapes its publication")
    verify_record(label, record, base_dir=root)
    return path


def read_midgrid_comparison(directory: Path, *, expected_run_id: str) -> dict[str, Any]:
    """Verify the frozen table, ordered rows and native products of an admitted run."""
    from msplatform.results.artifacts import open_artifact

    root = directory.resolve(strict=True)
    path = root / "summary.json"
    receipt = load_json(path)
    if (type(receipt.get("schema_version")) is not int or receipt["schema_version"] not in (1, 2)
            or receipt.get("role") != "oa_midgrid_comparison"
            or receipt.get("status") not in {"success", "failed", "cancelled"}):
        raise ValueError("unsupported OA midgrid comparison")
    if receipt["comparison_run_id"] != expected_run_id:
        raise ValueError("comparison is not this Store's exact published summary")
    manifest = load_json(root / "run_manifest.json")
    expected_status = {"success": "succeeded", "failed": "failed", "cancelled": "cancelled"}[receipt["status"]]
    if manifest["execution_status"] != expected_status:
        raise ValueError("comparison outcome differs from its Store execution status")
    table_path = _bound_path(receipt["source_table"], root, "source table")
    table = load_json(table_path)
    validate_schema(table, "oa_midgrid_point_table.schema.json")
    if receipt["table_id"] != table["table_id"]:
        raise ValueError("comparison table identity differs")
    sources = {**table["authorities"], "base_request": table["base_request"]}
    if set(receipt["source_inputs"]) != set(sources):
        raise ValueError("comparison frozen authority set differs")
    for name, authority in sources.items():
        bound = receipt["source_inputs"][name]
        _bound_path(bound, root, name)
        if bound["sha256"] != authority["sha256"]:
            raise ValueError("comparison frozen authority identity differs")
    kinds = HISTORICAL_PRODUCT_KINDS if receipt['schema_version'] == 1 else PRODUCT_KINDS
    points = {point["point_id"]: point for point in table["points"]}
    seen = []
    stopped = False
    for row in receipt["rows"]:
        point = points.get(row["point_id"])
        if point is None or row["point_id"] in seen or row["sequence"] != point["sequence"]:
            raise ValueError("comparison rows differ from the frozen table")
        seen.append(row["point_id"])
        if row["row_sha256"] != canonical_json_sha256(point) or row["run_label"] != point["run_label"]:
            raise ValueError("comparison row identity differs")
        selection_path = _bound_path(row["selection"], root, "point selection")
        selection = load_json(selection_path)
        if (selection.get("schema_version") != 1 or selection.get("role") != "oa_midgrid_point_selection"
                or selection["comparison_run_id"] != receipt["comparison_run_id"]
                or selection["table_id"] != table["table_id"]
                or selection["table_sha256"] != receipt["source_table"]["sha256"]
                or any(selection[name] != row[name] for name in ("sequence", "point_id", "run_label", "row_sha256"))):
            raise ValueError("point selection differs from the frozen comparison")
        for name in ("request", "design_change"):
            record = selection[name]
            relative = Path(record["path"])
            if relative.is_absolute() or ".." in relative.parts:
                raise ValueError("point material must be row-relative")
            material = (selection_path.parent / relative).resolve(strict=True)
            if not material.is_relative_to(selection_path.parent):
                raise ValueError("point material escapes its row")
            if sha256(material) != record["sha256"]:
                raise ValueError("point material SHA-256 differs")
        if stopped and not row["status"].startswith("not_started_due_to_"):
            raise ValueError("comparison dispatched a point after failure")
        if row["status"].startswith("not_started_due_to_"):
            if not stopped:
                raise ValueError("unstarted point has no preceding failed or cancelled point")
            if row.get("products"):
                raise ValueError("unstarted point contains native products")
            continue
        if row.get("material_identity") != {name: selection[name] for name in MATERIAL_FIELDS}:
            raise ValueError("comparison material identity differs from its frozen row")
        if row["status"] not in {"success", "failed", "cancelled"}:
            raise ValueError("comparison contains an unknown point outcome")
        for name, reference in row.get("products", {}).items():
            if name not in kinds:
                raise ValueError("comparison contains an unknown product role")
            product = open_artifact(reference, expected_kind=kinds[name])
            if row["status"] == "success" and product.producer["status"] != "success":
                raise ValueError("successful point refers to a failed producer")
        if row["status"] == "success" and set(row.get("products", {})) != set(kinds):
            raise ValueError("successful point lacks its complete independent products")
        assessment = row.get("functional_assessment")
        if assessment is not None and (assessment.get("status") != row["status"]
                or assessment.get("products", {}) != row.get("products", {})):
            raise ValueError("point assessment differs from its indexed outcome")
        stopped = row["status"] != "success"
    sequences = [points[point_id]["sequence"] for point_id in seen]
    if sequences != sorted(sequences):
        raise ValueError("comparison rows are not in declared table order")
    if receipt["status"] == "success" and (not seen or stopped):
        raise ValueError("successful comparison lacks successful selected points")
    return receipt


def read_historical_campaign_receipt(run_id: str, *, artifact_root: Path) -> dict[str, Any]:
    """Read only the exact frozen historical campaign run family; never execute it."""
    from msplatform.contracts.artifact_naming import validate_run_id
    validate_run_id(run_id)
    root = artifact_root.resolve() / "runs" / run_id
    summary = load_json(root / "summary.json")
    manifest = load_json(root / "run_manifest.json")
    if (summary.get("role") != "oatof_experiment_campaign_summary"
            or manifest.get("run_id") != run_id or manifest.get("mode") != "experiment_campaign"):
        raise ValueError("run is not an exact historical OA experiment receipt")
    return {"run_root": str(root), "summary": summary, "manifest": manifest}


def read_selection_receipt(path: Path) -> dict[str, Any]:
    """Read an exact historical v2 selection receipt; never use it for new work."""
    from msplatform.results.artifacts import open_artifact
    receipt = load_json(path.resolve(strict=True))
    if (type(receipt.get("schema_version")) is not int or receipt["schema_version"] != 2
            or receipt.get("role") != "oatof_parameter_selection_receipt"
            or receipt.get("status") not in {"running", "success", "failed", "cancelled"}):
        raise ValueError("unsupported historical OA parameter selection receipt")
    verify_record("historical source campaign", receipt["source_campaign"])
    for row in receipt["rows"]:
        if "selection" in row:
            verify_record("historical selection row", row["selection"])
        for name, reference in row.get("products", {}).items():
            if name not in HISTORICAL_PRODUCT_KINDS:
                raise ValueError("historical selection contains an unknown product role")
            product = open_artifact(reference, expected_kind=HISTORICAL_PRODUCT_KINDS[name])
            if row["status"] == "success" and product.producer["status"] != "success":
                raise ValueError("successful historical selection refers to a failed producer")
        if row["status"] == "success" and set(row.get("products", {})) != set(HISTORICAL_PRODUCT_KINDS):
            raise ValueError("successful historical selection lacks independent products")
    return receipt
