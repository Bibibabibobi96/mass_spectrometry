"""Read immutable static-field records and scoped ancestry identity projections."""
from __future__ import annotations
import copy
import json
import math
from contextvars import ContextVar
from functools import wraps
from pathlib import Path
from typing import Any
from msplatform.io.manifest_records import verify_record, sealed_manifest_record, present_sealed_manifest_record

_record_indexes: ContextVar[dict | None] = ContextVar("static_field_record_indexes", default=None)
_retired_operator_records: ContextVar[dict | None] = ContextVar("retired_operator_records", default=None)
_operator_projections: ContextVar[dict | None] = ContextVar("operator_projections", default=None)

def _within_record_lookup(function):
    """Reuse sealed metadata only within one recursive load, releasing it on exit."""
    @wraps(function)
    def load(*args, **kwargs):
        if _record_indexes.get() is not None:
            return function(*args, **kwargs)
        token = _record_indexes.set({})
        projection_token = _operator_projections.set({})
        try:
            result = function(*args, **kwargs)
            if isinstance(result, dict) and _operator_projections.get():
                result["operator_ancestry_projections"] = copy.deepcopy(list(_operator_projections.get().values()))
            return result
        finally:
            _operator_projections.reset(projection_token)
            _record_indexes.reset(token)
    return load


def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _sealed_record(manifest_path: Path, path: Path) -> dict[str, Any]:
    """Read a unique successful seal; this alone does not authorize asset use."""
    return sealed_manifest_record(manifest_path, path, indexes=_record_indexes.get())


def _record(manifest_path: Path, path: Path) -> dict[str, Any]:
    record = present_sealed_manifest_record(manifest_path, path, indexes=_record_indexes.get())
    projections = _operator_projections.get()
    if (projections is not None and str(manifest_path.resolve()) in projections
            and path.suffix.lower() in {".json", ".gem", ".lua", ".log", ".txt"}):
        verify_record("operator_ancestry_consumed_record", record, base_dir=manifest_path.parent)
        projections[str(manifest_path.resolve())]["consumed_records"][str(path.resolve())] = record
    return record


def _native_payload_record(manifest: Path, path: Path) -> dict[str, Any]:
    """Resolve native payload identity without requiring its bytes for metadata use."""
    allowed = _retired_operator_records.get() or {}
    identity = (manifest.resolve(), path.resolve())
    record = _sealed_record(manifest, path)
    if identity in allowed and record != allowed[identity]:
        raise ValueError("retired operator payload differs from its approved original seal")
    return record


def _require_native_payload_presence(binding: dict[str, Any]) -> None:
    """Keep the existing strict COMSOL/response boundary, including approved ancestry."""
    items = [(Path(level["manifest"]), Path(level["sources"][name]))
             for level in [binding, *binding.get("refinement_windows", [])]
             for name in ("scalar_pa", "surface") if level["sources"].get(name)]
    items += [(Path(item["manifest"]), Path(item["pa_path"])) for item in binding.get("instances", [])]
    allowed = _retired_operator_records.get() or {}
    for owner, path in items:
        if (owner.resolve(), path.resolve()) not in allowed:
            _record(owner, path)


def _validate_operator_consumption(plan: dict, owner: Path) -> None:
    """Bind a new consumer's historical projection to its own immutable seal."""
    value = plan.get("operator_ancestry_projection_path")
    if value is None:
        return
    path = Path(value)
    verify_record("operator_ancestry_projection", _record(owner, path), base_dir=owner.parent)
    document = _read(path)
    if (set(document) != {"schema_version", "role", "projections", "claim"}
            or document["schema_version"] != 1
            or document["role"] != "mrtof_native_operator_ancestry_consumption"
            or not isinstance(document["projections"], list) or not document["projections"]):
        raise ValueError("unsupported frozen operator ancestry consumption")
    for index, projection in enumerate(document["projections"]):
        if (set(projection) != {"schema_version", "role", "consumer_projection_id", "usable_as_field_source",
                               "target_manifest", "retirement_receipt", "consumed_records"}
                or projection["schema_version"] != 1
                or projection["role"] != "mrtof_native_operator_ancestry_projection"
                or projection["consumer_projection_id"] != "ip-retired-scalar-operator-ancestry"
                or projection["usable_as_field_source"] is not False):
            raise ValueError("invalid frozen non-live operator ancestry projection")
        records = [projection["target_manifest"], projection["retirement_receipt"],
                   *projection["consumed_records"].values()]
        for record_index, record in enumerate(records):
            source = Path(record["path"])
            frozen = owner.parent / "inputs" / (f"operator_ancestry_{index}_{record_index}" + source.suffix)
            sealed = _record(owner, frozen)
            if any(record.get(k) != sealed.get(k) for k in ("bytes", "sha256")):
                raise ValueError("operator ancestry input differs from its consumer seal")
            verify_record("frozen_operator_ancestry_copy", sealed)
            verify_record("frozen_operator_ancestry_input", record)


def _validate_native_surface_absence(manifest: Path, pa: Path) -> None:
    """Accept no sidecar only when the successful build sealed its non-generation."""
    evidence = _read(manifest)
    companion = Path(str(pa.resolve()) + "-surf")
    if companion.exists() or any(
            isinstance(r, dict) and Path(r.get("path", "")).resolve() == companion
            for r in [*evidence.get("outputs", []), *evidence.get("inputs", {}).values()]):
        raise ValueError("native surface absence conflicts with a file or sealed surface record")
    summary_path = manifest.parent / "summary.json"
    verify_record("summary", _record(manifest, summary_path), base_dir=manifest.parent)
    summary = _read(summary_path)
    if "levels" in summary:
        # Multi-level native provider. The local PA, plan and native receipts
        # must all belong to this successful, stopped writer.
        label = pa.parent.name
        root = manifest.parent.resolve()
        if (pa.resolve() != root / "simion" / label / "c0_local.pa"
                or label not in summary.get("execution_order", ())
                or summary.get("status") != "success" or summary.get("writers_stopped") is not True
                or summary.get("failure_stage") is not None):
            raise ValueError("native empty surface requires a successful stopped local Refine")
        level = summary["levels"].get(label, {})
        plan = root / "inputs" / (label + "_plan.json")
        compile_log = root / "logs" / (label + "_gem2pa.log")
        refine_log = root / "logs" / (label + "_refine.log")
        for path in (plan, compile_log, refine_log):
            verify_record("local surface evidence", _record(manifest, path), base_dir=root)
        grid = _read(plan)
        nodes = math.prod(grid["dimensions"])
        if (nodes <= 0 or grid.get("crop") is not None or level.get("completed") is not True
                or level.get("refine_completed") is not True or level.get("empty_surface_nodes") != nodes
                or f"EMPTY_FRACTIONAL_SURFACE_NODES={nodes}" not in refine_log.read_text(encoding="utf-8").splitlines()):
            raise ValueError("native empty surface lacks complete zero-offset evidence")
        return
    if summary.get("refine_performed") is False:
        receipt_path = manifest.parent / "results" / "crop_receipt.json"
        plan_path = manifest.parent / "results" / "consumer_plan.json"
        for name, path in (("crop_receipt", receipt_path), ("consumer_plan", plan_path)):
            verify_record(name, _record(manifest, path), base_dir=manifest.parent)
        receipt, plan = _read(receipt_path), _read(plan_path)
        crop = plan.get("crop", {})
        if (summary.get("status") != "success" or summary.get("crop_completed") is not True
                or summary.get("failure_stage") is not None
                or any(summary.get(key) != {"exists": False, "bytes": None}
                       for key in ("surface_before_crop", "surface_after_crop"))
                or receipt.get("status") != "PASS" or receipt.get("refine_after_crop") is not False
                or crop.get("refine_after_crop") is not False
                or Path(crop.get("receipt_path", "")).resolve() != receipt_path.resolve()
                or Path(receipt.get("output_pa", "")).resolve() != pa.resolve()
                or crop.get("consumer_dimensions") != plan.get("dimensions")
                or any(crop.get(key) != receipt.get(key) for key in (
                    "source_manifest", "source_pa", "full_dimensions", "consumer_dimensions"))):
            raise ValueError("native surface absence lacks successful no-Refine crop evidence")
        samples = [*receipt.get("retained_node_samples", []),
                   *receipt.get("signed_vc_field_samples", [])]
        if (not receipt.get("retained_node_samples") or not receipt.get("signed_vc_field_samples")
                or receipt.get("retained_sample_count") != len(samples)
                or any(not isinstance(row, dict) or "before" not in row
                       or row["before"] != row.get("after") or row["before"] != row.get("reloaded")
                       for row in samples)):
            raise ValueError("native crop retained samples differ before/after/reload")
        source_manifest, source_pa = Path(receipt["source_manifest"]), Path(receipt["source_pa"])
        if source_manifest.resolve() == manifest.resolve() or source_pa.resolve() == pa.resolve():
            raise ValueError("native crop must preserve a distinct original successful source")
        verify_record("crop_source_manifest", _record(manifest, source_manifest), base_dir=manifest.parent)
        original = _native_payload_record(source_manifest, source_pa)
        inherited = _native_payload_record(manifest, source_pa)
        if any(original.get(key) != inherited.get(key) for key in ("bytes", "sha256")):
            raise ValueError("native crop source PA identity differs from its original seal")
        source_plan_path = source_manifest.parent / "inputs" / "plan.json"
        verify_record("crop_source_plan", _record(source_manifest, source_plan_path),
                      base_dir=source_manifest.parent)
        source_plan = _read(source_plan_path)
        for name in ("frozen_input", "resolved_geometry"):
            frozen_path = source_manifest.parent / "inputs" / f"{name}.json"
            verify_record(name, _record(source_manifest, frozen_path),
                          base_dir=source_manifest.parent)
            if _read(frozen_path) != _read(Path(plan[name])):
                raise ValueError("native crop authority differs from original sealed source copy")
        if (source_plan.get("dimensions") != crop["full_dimensions"]
                or source_plan.get("pitch_mm") != plan.get("pitch_mm")
                or source_plan.get("box_mm", [])[:3] != plan.get("box_mm", [])[:3]
                or any(source_plan.get(key) != plan.get(key) for key in (
                    "frozen_input", "resolved_geometry", "parent_manifest", "parent_pa", "active_box_mm",
                    "boundary_mode", "mirror_axes", "surface", "ordinary_static_pa"))
                or any(not isinstance(n, int) or isinstance(n, bool) or n < 3 or n > full
                       for n, full in zip(crop["consumer_dimensions"], crop["full_dimensions"]))
                or _read(source_manifest.parent / "summary.json").get("refine_completed") is not True):
            raise ValueError("native crop differs from the original solved grid")
        _validate_native_surface_absence(source_manifest, source_pa)
        return
    for name, path in (("gem2pa_log", manifest.parent / "logs" / "gem2pa.log"),):
        record = _record(manifest, path)
        verify_record(name, record, base_dir=manifest.parent)
    if (summary.get("status") != "success" or summary.get("refine_completed") is not True
            or summary.get("failure_stage") is not None
            or any(summary.get(key) != {"exists": False, "bytes": None}
                   for key in ("surface_before_builder", "surface_after_builder"))
            or "gem2pa_seconds" not in summary.get("stage_seconds", {})
            or any(row.get("name") == companion.name for row in summary.get("native_outputs", []))
            or not any(row.get("name") == pa.name for row in summary.get("native_outputs", []))):
        raise ValueError("native surface absence lacks successful compile/Refine non-generation evidence")


def operator_ancestry_inputs(inputs: dict[str, str], bindings: list[dict]) -> list[dict]:
    """Freeze verified historical dependencies without treating them as field inputs."""
    projections = {}
    for binding in bindings:
        for projection in binding.get("operator_ancestry_projections", []):
            key = projection["target_manifest"]["path"]
            if key in projections and projections[key] != projection:
                # Separate recursive loads may consume different small records.
                previous = projections[key]
                if any(previous[k] != projection[k] for k in projection if k != "consumed_records"):
                    raise ValueError("operator ancestry retirement identity changed during compilation")
                if any(path in previous["consumed_records"] and previous["consumed_records"][path] != record
                       for path, record in projection["consumed_records"].items()):
                    raise ValueError("operator ancestry consumed record changed during compilation")
                previous["consumed_records"].update(projection["consumed_records"])
            else:
                projections[key] = copy.deepcopy(projection)
    for index, projection in enumerate(projections.values()):
        records = [projection["target_manifest"], projection["retirement_receipt"],
                   *projection["consumed_records"].values()]
        for record_index, record in enumerate(records):
            verify_record("operator_ancestry_input", record)
            inputs[f"operator_ancestry_{index}_{record_index}"] = record["path"]
    return list(projections.values())
