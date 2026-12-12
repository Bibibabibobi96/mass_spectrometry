"""Select OA research rows and compose independent calculations serially."""

from __future__ import annotations

from msplatform.components.single_reflection_oa_tof.midgrid_variation import validate_midgrid_axes
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.io.file_identity import canonical_json_sha256
from msplatform.io.strict_json import parse_json_object
from msplatform.io.manifest_records import file_record, guarded_input_records
from msplatform.execution.owner import store_growth_accountant
from msplatform.storage import ArtifactStore
from msplatform.results.oa_midgrid_selection import read_midgrid_comparison

import copy
import hashlib
import math
from importlib.resources import files

from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from msplatform.contracts.artifact_naming import validate_run_id
from msplatform.contracts.machine_contracts import load_json, sha256, validate_schema
from msplatform.applications.oa_design import compile_approved_design


PROJECT_ROOT = Path(str(files("msplatform.components.single_reflection_oa_tof"))).resolve()
PROJECT_ID = "single_reflection_oa_tof_mass_analyzer"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _write_json(path: Path, document: dict[str, Any]) -> None:
    write_json_atomic(path, document, allow_nan=False)



def _project_file(record: dict[str, str], label: str) -> Path:
    relative = Path(record["path"])
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError(f"{label} path must be project-relative")
    path = (PROJECT_ROOT / relative).resolve()
    if PROJECT_ROOT not in path.parents or not path.is_file():
        raise ValueError(f"{label} path is absent or escapes the oa-TOF project")
    if sha256(path) != record["sha256"]:
        raise ValueError(f"{label} SHA-256 differs from the table authority")
    return path




def _authority_documents(document: dict[str, Any]) -> dict[str, dict[str, Any]]:
    resolved: dict[str, dict[str, Any]] = {}
    for name, record in document["authorities"].items():
        resolved[name] = load_json(_project_file(record, name))
    return resolved



def _request_contract(
    document: dict[str, Any],
    axes: dict[str, dict[str, Any]],
) -> tuple[Path, dict[str, Any]]:
    path = _project_file(document["base_request"], "base request")
    request = load_json(path)
    validate_schema(request, "design_request.schema.json")
    target = request["target"]
    if (
        target.get("preferred_project_id") != PROJECT_ID
        or target.get("mode") != "design_parameters"
    ):
        raise ValueError("table base request is not an OA–TOF design-parameter request")
    if request["design_variables"] != [item["variable_id"] for item in axes.values()]:
        raise ValueError("base request design variables must equal table axes in order")
    points = request["operating_points"]
    if (
        len(points) != 1
        or float(points[0]["mass"]["value"]) != 524.0
        or points[0]["mass"]["unit"] != "Da"
        or points[0]["charge_state"] != 1
    ):
        raise ValueError("structural table must keep the fixed 524 Da, +1 operating point")
    return path, request


def _authorization_blockers(
    document: dict[str, Any],
    request: dict[str, Any],
    authorities: dict[str, dict[str, Any]],
    axes: dict[str, dict[str, Any]],
) -> list[str]:
    blockers: list[str] = []
    if document["status"] != "authorized":
        blockers.append("table status is not authorized")
    if not document["execution_authorized"]:
        blockers.append("execution_authorized is false")
    if not document["preregistered_before_run"]:
        blockers.append("table is not preregistered")
    if request["status"] != "approved" or request["approval"] is None:
        blockers.append("base request is not approved")
    validated = set(
        authorities["science_profile"]
        .get("current_validated_extent", {})
        .get("nonzero_design_variables", [])
    )
    variables = {item["variable_id"] for item in axes.values()}
    if variables - validated:
        blockers.append(
            "science profile does not authorize every nonzero table variable"
        )
    if document["resource_budget"]["automatic_retry_count"] != 0:
        blockers.append("automatic retry must remain zero")
    if document["resource_budget"]["commercial_solver_parallelism"] != 1:
        blockers.append("commercial solver parallelism must remain one")
    return blockers


def _read_table(table_path: Path) -> dict[str, Any]:
    """Read and validate one data request snapshot without assuming current assets."""
    path = table_path.resolve(strict=True)
    # The table is read-only user data. Its authority records deliberately
    # keep their project-relative base, independent of this file's location.
    source_bytes = path.read_bytes()
    document = parse_json_object(source_bytes, source=str(path))
    validate_schema(document, "oa_midgrid_point_table.schema.json")
    if document["execution_authorized"] != (document["status"] == "authorized"):
        raise ValueError("table status and execution_authorized disagree")
    return dict(path=path, source_bytes=source_bytes, document=document,
                sha256=hashlib.sha256(source_bytes).hexdigest().upper())


def validate_midgrid_table(
    table_path: Path,
    *,
    require_authorized: bool = False,
    _snapshot: dict[str, Any] | None = None,
) -> dict[str, Any]:
    snapshot = _snapshot if _snapshot is not None else _read_table(table_path)
    path, source_bytes, document = (snapshot[key] for key in ("path", "source_bytes", "document"))
    if require_authorized and document["status"] == "retired":
        raise ValueError("table execution is not authorized: table status is retired")
    if document["schema_version"] != 1 or document["role"] != "oa_midgrid_point_table":
        raise ValueError("only the current OA midgrid point table can execute")
    authorities = _authority_documents(document)
    axes = validate_midgrid_axes(document, authorities)
    request_path, request = _request_contract(document, axes)

    points = document["points"]
    sequences = [item["sequence"] for item in points]
    if sequences != list(range(1, len(points) + 1)):
        raise ValueError("table sequence must be contiguous and match table order")
    point_ids = [item["point_id"] for item in points]
    run_ids = [item["run_label"] for item in points]
    if len(point_ids) != len(set(point_ids)):
        raise ValueError("table point IDs must be unique")
    if len(run_ids) != len(set(run_ids)):
        raise ValueError("table run IDs must be unique")
    for point in points:
        identity = validate_run_id(point["run_label"])
        if identity["retry"] is not None:
            raise ValueError("table run IDs must not encode an automatic retry")
        values = point["variation_values"]
        if [item["axis_id"] for item in values] != list(axes):
            raise ValueError(
                f"{point['point_id']} values must cover the allowed axes in order"
            )
        for value in values:
            axis = axes[value["axis_id"]]
            definition = axis["definition"]
            envelope = axis["envelope"]
            number = value["value"]
            if (
                value["unit"] != axis["unit"]
                or not math.isfinite(number)
                or not definition["minimum"] <= number <= definition["maximum"]
                or not envelope["minimum"] <= number <= envelope["maximum"]
                or (
                    definition["kind"] == "integer"
                    and not float(number).is_integer()
                )
            ):
                raise ValueError(
                    f"{point['point_id']} has an invalid value for {value['axis_id']}"
                )

    blockers = _authorization_blockers(document, request, authorities, axes)
    if require_authorized and blockers:
        raise ValueError("table execution is not authorized: " + "; ".join(blockers))
    return {
        "path": path,
        "sha256": snapshot["sha256"],
        "source_bytes": source_bytes,
        "document": document,
        "authorities": authorities,
        "axes": axes,
        "request_path": request_path,
        "request": request,
        "authorization_blockers": blockers,
    }


def _materialize_rows(
    resolved: dict[str, Any],
    root: Path,
    selected_ids: set[str],
    *,
    science_root: Path,
) -> list[dict[str, Any]]:
    document = resolved["document"]
    base_request = resolved["request"]
    rows: list[dict[str, Any]] = []
    for point in document["points"]:
        if point["point_id"] not in selected_ids:
            continue
        row_root = root / point["point_id"]
        row_root.mkdir(parents=True, exist_ok=False)
        request = copy.deepcopy(base_request)
        request["request_id"] = (
            f"{base_request['request_id']}_{point['point_id']}"
        )
        request_path = row_root / "design_request.json"
        _write_json(request_path, request)
        proposal = {
            "schema_version": 2,
            "role": "oa_tof_approved_design_change",
            "proposal_id": (
                f"{document['table_id']}_{point['point_id']}"
            ),
            "project_id": PROJECT_ID,
            "request": {
                "path": "design_request.json",
                "sha256": sha256(request_path),
            },
            "values": [
                {
                    "variable": resolved["axes"][value["axis_id"]]["variable_id"],
                    "value": value["value"],
                    "unit": value["unit"],
                }
                for value in point["variation_values"]
            ],
        }
        proposal_path = row_root / "design_change.json"
        _write_json(proposal_path, proposal)
        baseline, diff, _ = compile_approved_design(proposal_path, science_root=science_root)
        proposed = {
            item["variable"]
            for item in diff["changed_variables"]
            if item["change_origin"] == "proposed"
        }
        unexpected = [
            item
            for item in diff["changed_variables"]
            if item["change_origin"] != "proposed"
            or item["variable"]
            not in {axis["variable_id"] for axis in resolved["axes"].values()}
        ]
        if unexpected or proposed - {
            axis["variable_id"] for axis in resolved["axes"].values()
        }:
            raise ValueError(
                f"{point['point_id']} compiler diff escapes allowed variation axes"
            )
        rows.append(
            {
                "point": point,
                "request_path": request_path,
                "proposal_path": proposal_path,
                "compiler_diff_sha256": canonical_json_sha256(diff),
                "compiled_baseline_sha256": canonical_json_sha256(baseline),
            }
        )
    return rows




def preflight_midgrid_table(
    table_path: Path, selection_id: str, *, point_id: str | None = None,
    run_all: bool = False, science_root: Path,
) -> dict[str, Any]:
    """Validate the complete scientific table before any child can be dispatched."""
    if (point_id is None) == (not run_all):
        raise ValueError("select exactly one point_id or run_all")
    validate_run_id(selection_id)
    resolved = validate_midgrid_table(table_path, require_authorized=True)
    available = {item["point_id"] for item in resolved["document"]["points"]}
    selected_ids = available if run_all else {str(point_id)}
    if not selected_ids <= available:
        raise ValueError("selected point_id is absent from the table")
    return dict(resolved=resolved, selection_id=selection_id, selected_ids=selected_ids)


def _relative_record(path: Path, root: Path) -> dict[str, Any]:
    return file_record(path, "required_evidence", recorded_path=path.relative_to(root))


def _freeze_table_inputs(resolved: dict[str, Any], work: Path) -> Path:
    inputs = work / "inputs"
    inputs.mkdir()
    frozen = inputs / "point_table.json"
    frozen.write_bytes(resolved["source_bytes"])
    if sha256(frozen) != resolved["sha256"]:
        raise ValueError("frozen point table differs from its validated source")
    authorities = inputs / "authorities"
    authorities.mkdir()
    for name, record in resolved["document"]["authorities"].items():
        (authorities / (name + ".json")).write_bytes(_project_file(record, name).read_bytes())
    (inputs / "base_request.json").write_bytes(resolved["request_path"].read_bytes())
    return frozen


def _point_selection(resolved, prepared, run_id, work, frozen):
    point = prepared["point"]
    selection = dict(schema_version=1, role="oa_midgrid_point_selection",
        table_id=resolved["document"]["table_id"], table_sha256=sha256(frozen),
        comparison_run_id=run_id, row_sha256=canonical_json_sha256(point),
        sequence=point["sequence"], point_id=point["point_id"], run_label=point["run_label"],
        particle_source_seed=resolved["document"]["fixed_runtime_bindings"]["particle_source_seed"],
        allowed_variation_axes=resolved["document"]["allowed_variation_axes"],
        request=dict(path="design_request.json", sha256=sha256(prepared["request_path"])),
        design_change=dict(path="design_change.json", sha256=sha256(prepared["proposal_path"])),
        compiler_diff_sha256=prepared["compiler_diff_sha256"],
        compiled_baseline_sha256=prepared["compiled_baseline_sha256"],
        resource_budget=resolved["document"]["resource_budget"])
    path = prepared["request_path"].with_name("point_selection.json")
    _write_json(path, selection)
    return path, selection


def inspect_midgrid_comparison(artifact_store, run_id: str) -> dict[str, Any]:
    """Admit one published comparison through its Store before reading science."""
    return read_midgrid_comparison(artifact_store.inspect_run(run_id), expected_run_id=run_id)


def _previous_rows(existing_comparison, resolved, artifact_store, selected_ids):
    if existing_comparison is None:
        return {}
    raw = load_json(artifact_store.inspect_run(existing_comparison) / "summary.json")
    if raw.get("schema_version") != 2 or raw.get("role") != "oa_midgrid_comparison":
        raise ValueError("historical comparison is read-only and cannot authorize new runs")
    previous = inspect_midgrid_comparison(artifact_store, existing_comparison)
    if (previous["table_id"] != resolved["document"]["table_id"]
            or previous["source_table"]["sha256"] != resolved["sha256"]):
        raise ValueError("existing comparison has a different frozen table identity")
    selected = [point["point_id"] for point in resolved["document"]["points"] if point["point_id"] in selected_ids]
    if selected != [row["point_id"] for row in previous["rows"]]:
        raise ValueError("existing comparison has different selected points")
    return {row["point_id"]: dict(row, comparison_run_id=previous["comparison_run_id"]) for row in previous["rows"]}


def _execute_rows(rows, *, resolved, work, frozen, run_id, science_root, submit_point,
                  summary, previous, account):
    selections = {}
    for prepared in rows:
        selection_path, selection = _point_selection(resolved, prepared, run_id, work, frozen)
        selections[prepared["point"]["point_id"]] = (selection_path, selection)
        old = previous.get(prepared["point"]["point_id"])
        if old is not None and old.get("products") and (
                old["row_sha256"] != selection["row_sha256"]
                or old["material_identity"] != _material_identity(selection)):
            raise ValueError("existing point has different row materials")
    stopped = False
    interrupted = None
    for prepared in rows:
        point = prepared["point"]
        selection_path, selection = selections[point["point_id"]]
        row = dict(sequence=point["sequence"], point_id=point["point_id"],
            run_label=point["run_label"], row_sha256=selection["row_sha256"],
            selection=_relative_record(selection_path, work), status="not_started_due_to_prior_failure")
        summary["rows"].append(row)
        if stopped:
            if interrupted is not None:
                row["status"] = "not_started_due_to_cancellation"
            continue
        old = previous.get(point["point_id"])
        try:
            existing_products = {}
            if old is not None and old.get("products"):
                if (old["row_sha256"] != row["row_sha256"]
                        or old["material_identity"] != _material_identity(selection)):
                    raise ValueError("existing point has different row materials")
                existing_products = copy.deepcopy(old["products"])
                row["reused_from"] = dict(comparison_run_id=old["comparison_run_id"], point_id=old["point_id"])
            result = submit_point(prepared["request_path"], point["run_label"],
                particle_source_seed=selection["particle_source_seed"], science_root=science_root,
                artifact_project_root=work, point_table=frozen, point_selection=selection_path,
                existing_products=existing_products)
            if result.get("status") not in {"success", "failed", "cancelled"}:
                raise ValueError("point callback returned an unknown execution status")
            row.update(status=result["status"], products=result.get("products", {}),
                       functional_assessment=result)
        except BaseException as error:
            row.update(status="cancelled" if isinstance(error, (KeyboardInterrupt, SystemExit)) else "failed",
                error=dict(type=type(error).__name__, module=type(error).__module__, message=str(error),
                           notes=list(getattr(error, "__notes__", []))),
                products=getattr(error, "published_products", {}))
            if isinstance(error, (KeyboardInterrupt, SystemExit)):
                interrupted = error
        row["material_identity"] = _material_identity(selection)
        stopped = row["status"] != "success"
        account(work)
    summary["status"] = "cancelled" if interrupted is not None else "failed" if stopped else "success"
    return interrupted


def _material_identity(selection):
    return {name: selection[name] for name in ("row_sha256", "particle_source_seed",
            "allowed_variation_axes", "request", "design_change", "resource_budget", "compiled_baseline_sha256")}


def evaluate_midgrid_table(
    table_path: Path, selection_id: str, *, point_id: str | None = None,
    run_all: bool = False, artifact_store: ArtifactStore, budget_bytes: int,
    science_root: Path, submit_point: Callable[..., dict[str, Any]],
    existing_comparison: str | None = None,
) -> tuple[Path, dict[str, Any]]:
    """Compose selected points serially and publish their immutable Store summary.

    Child success is functional evidence only; it confers no performance claim.
    Existing children are passed only from the exact selected current comparison.
    The independent point owner validates native scientific identity before reuse.
    """
    if type(budget_bytes) is not int or budget_bytes <= 0:
        raise ValueError("comparison budget_bytes must be a positive integer")
    prepared = preflight_midgrid_table(table_path, selection_id, point_id=point_id,
        run_all=run_all, science_root=science_root)
    resolved = prepared["resolved"]
    previous = _previous_rows(existing_comparison, resolved, artifact_store, prepared["selected_ids"])
    source_records = [dict(file_record(resolved["path"], "required_evidence"),
                           bytes=len(resolved["source_bytes"]), sha256=resolved["sha256"]),
                      file_record(resolved["request_path"], "required_evidence")]
    source_records.extend(file_record(_project_file(record, name), "required_evidence")
                          for name, record in resolved["document"]["authorities"].items())
    run_id, work = artifact_store.begin_run(scope="orthogonal-accelerator-single-reflection-tof", operation="electrode-comparison")
    summary = dict(schema_version=2, role="oa_midgrid_comparison", comparison_run_id=run_id,
        selection_id=selection_id, table_id=resolved["document"]["table_id"],
        science_status="not_evaluated", performance_claim_allowed=False, rows=[])
    interrupted = None
    with artifact_store.run_writer(run_id), artifact_store.reserve(budget_bytes) as reservation:
        artifact_store.mark_running(run_id)
        account = store_growth_accountant(artifact_store, reservation, budget_bytes, work)
        try:
            with guarded_input_records(source_records), ExitStack() as lifetime:
                from msplatform.execution.native_source_guard import guard_native_source
                for old in previous.values():
                    for name, reference in old.get("products", {}).items():
                        lifetime.enter_context(guard_native_source(reference,
                            expected_kind=PRODUCT_KINDS[name], expected_artifact_root=artifact_store.root,
                            artifact_store=artifact_store))
                frozen = _freeze_table_inputs(resolved, work)
                summary["source_table"] = _relative_record(frozen, work)
                summary["source_inputs"] = {name: _relative_record(work / "inputs" / "authorities" / (name + ".json"), work)
                    for name in resolved["document"]["authorities"]}
                summary["source_inputs"]["base_request"] = _relative_record(work / "inputs" / "base_request.json", work)
                # Compile every declared row before dispatching even a selected point.
                all_rows = _materialize_rows(resolved, work / "inputs" / "rows",
                    {point["point_id"] for point in resolved["document"]["points"]}, science_root=science_root)
                rows = [row for row in all_rows if row["point"]["point_id"] in prepared["selected_ids"]]
                account(work)
                interrupted = _execute_rows(rows, resolved=resolved, work=work, frozen=frozen,
                    run_id=run_id, science_root=science_root, submit_point=submit_point,
                    summary=summary, previous=previous, account=account)
        except BaseException as error:
            summary.update(status="cancelled" if isinstance(error, (KeyboardInterrupt, SystemExit)) else "failed",
                error=dict(type=type(error).__name__, message=str(error)))
            interrupted = error
        summary["recorded_at_utc"] = _utc_now()
        _write_json(work / "summary.json", summary)
        account(work)
        status = {"success": "succeeded", "failed": "failed", "cancelled": "cancelled"}[summary["status"]]
        _, published = artifact_store.publish_run(work, run_id=run_id, execution_status=status)
    if interrupted is not None:
        interrupted.comparison_summary = published / "summary.json"
        raise interrupted
    return published / "summary.json", summary


PRODUCT_KINDS = dict(comsol_solution="oa_two_zone_saved_model",
    simion_transport="oa_two_zone_simion_evaluation")


def read_midgrid_table_status(table_path: Path, *, artifact_store: ArtifactStore | None = None) -> dict[str, Any]:
    """Inspect current author authorization; never discover or submit children."""
    resolved = validate_midgrid_table(table_path)
    document = resolved["document"]
    return dict(schema_version=1, role="oa_midgrid_table_status", table_id=document["table_id"],
        table_sha256=resolved["sha256"], status=document["status"], science_status="not_evaluated",
        execution_authorized=not resolved["authorization_blockers"],
        authorization_blockers=resolved["authorization_blockers"], points=[dict(sequence=p["sequence"],
            point_id=p["point_id"], run_label=p["run_label"], status="not_inspected", comparison_required=True)
            for p in document["points"]])
