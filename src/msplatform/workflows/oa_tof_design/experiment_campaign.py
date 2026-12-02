"""Select OA research rows and compose independent calculations serially."""

from __future__ import annotations

from dataclasses import replace
from msplatform.compute.api import calculate
from msplatform.compute.oa_two_zone_comsol import OaTwoZoneComsolRequest
from msplatform.compute.oa_two_zone_simion import OaTwoZoneSimionEvaluationRequest
from msplatform.compute.oa_saved_model_cad import SavedOaModelCadRequest
from msplatform.compute.oa_acceptance import TransportAcceptanceRequest
from msplatform.workflows.oa_tof_design.design_inputs import prepare_execution
from msplatform.execution.context import ExecutionContext
from msplatform.execution.native_source_guard import guard_native_source
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import verify_record, file_record
from msplatform.storage import ArtifactStore

import copy
import hashlib
import json
import math
import shutil
from importlib.resources import files

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from msplatform.execution.artifact_naming import validate_run_id, validate_task_id
from msplatform.contracts.machine_contracts import load_json, sha256, validate_schema
from msplatform.workflows.oa_tof_design.design_inputs import (
    compile_proposal,
)


PROJECT_ROOT = Path(str(files("msplatform.components.single_reflection_oa_tof"))).resolve()
DEFAULT_CAMPAIGN = PROJECT_ROOT / "config" / "experiment_campaign.json"
PROJECT_ID = "single_reflection_oa_tof_mass_analyzer"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _write_json(path: Path, document: dict[str, Any]) -> None:
    write_json_atomic(path, document, allow_nan=False)


def _canonical_sha(document: Any) -> str:
    payload = json.dumps(
        document, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest().upper()


def _project_file(record: dict[str, str], label: str) -> Path:
    relative = Path(record["path"])
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError(f"{label} path must be project-relative")
    path = (PROJECT_ROOT / relative).resolve()
    if PROJECT_ROOT not in path.parents or not path.is_file():
        raise ValueError(f"{label} path is absent or escapes the oa-TOF project")
    if sha256(path) != record["sha256"]:
        raise ValueError(f"{label} SHA-256 differs from the campaign authority")
    return path




def _authority_documents(document: dict[str, Any]) -> dict[str, dict[str, Any]]:
    resolved: dict[str, dict[str, Any]] = {}
    for name, record in document["authorities"].items():
        resolved[name] = load_json(_project_file(record, name))
    return resolved


def _axis_map(
    document: dict[str, Any],
    authorities: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    axes = document["allowed_variation_axes"]
    axis_ids = [item["axis_id"] for item in axes]
    variable_ids = [item["variable_id"] for item in axes]
    if len(axis_ids) != len(set(axis_ids)) or len(variable_ids) != len(set(variable_ids)):
        raise ValueError("campaign variation axes must have unique axis and variable IDs")
    if set(variable_ids) - {"reflectron_midgrid_voltage"}:
        raise ValueError("original two-zone structural evaluation supports only reflectron_midgrid_voltage")
    catalog = {
        item["variable_id"]: item
        for item in authorities["design_variable_catalog"]["variables"]
    }
    envelope_limits = {
        item["variable_id"]: item
        for item in authorities["optimization_envelope"]["design_variable_limits"]
    }
    result: dict[str, dict[str, Any]] = {}
    for axis in axes:
        definition = catalog.get(axis["variable_id"])
        if (
            definition is None
            or definition.get("compile_status") != "candidate_contract"
            or definition.get("unit") != axis["unit"]
        ):
            raise ValueError(f"campaign axis is not compiler-governed: {axis['axis_id']}")
        limit = envelope_limits.get(axis["variable_id"])
        if (
            limit is None
            or limit["unit"] != axis["unit"]
            or limit["minimum"] > limit["reference_value"]
            or limit["reference_value"] > limit["maximum"]
            or limit["minimum"] < definition["minimum"]
            or limit["maximum"] > definition["maximum"]
        ):
            raise ValueError(
                f"campaign axis lacks a valid narrow optimization envelope: {axis['axis_id']}"
            )
        result[axis["axis_id"]] = {
            **axis,
            "definition": definition,
            "envelope": limit,
        }
    return result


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
        or target.get("mode") != "design_candidate"
    ):
        raise ValueError("campaign base request is not an oa-TOF design Candidate request")
    if request["design_variables"] != [item["variable_id"] for item in axes.values()]:
        raise ValueError("base request design variables must equal campaign axes in order")
    points = request["operating_points"]
    if (
        len(points) != 1
        or float(points[0]["mass"]["value"]) != 524.0
        or points[0]["mass"]["unit"] != "Da"
        or points[0]["charge_state"] != 1
    ):
        raise ValueError("structural campaign must keep the fixed 524 Da, +1 operating point")
    return path, request


def _authorization_blockers(
    document: dict[str, Any],
    request: dict[str, Any],
    authorities: dict[str, dict[str, Any]],
    axes: dict[str, dict[str, Any]],
) -> list[str]:
    blockers: list[str] = []
    if document["status"] != "authorized":
        blockers.append("campaign status is not authorized")
    if not document["execution_authorized"]:
        blockers.append("execution_authorized is false")
    if not document["preregistered_before_run"]:
        blockers.append("campaign is not preregistered")
    if request["status"] != "approved" or request["approval"] is None:
        blockers.append("base request is not approved")
    runtime = authorities["candidate_runtime"]
    if (
        runtime.get("role") != "oa_tof_candidate_runtime"
        or not runtime.get("simion_template_run_id")
    ):
        blockers.append("candidate runtime authority is incomplete")
    validated = set(
        authorities["science_profile"]
        .get("current_validated_extent", {})
        .get("nonzero_design_variables", [])
    )
    variables = {item["variable_id"] for item in axes.values()}
    if variables - validated:
        blockers.append(
            "science profile does not authorize every nonzero campaign variable"
        )
    if document["resource_budget"]["automatic_retry_count"] != 0:
        blockers.append("automatic retry must remain zero")
    if document["resource_budget"]["commercial_solver_parallelism"] != 1:
        blockers.append("commercial solver parallelism must remain one")
    return blockers


def _read_campaign(campaign_path: Path) -> dict[str, Any]:
    """Read and validate one data request snapshot without assuming current assets."""
    path = campaign_path.resolve(strict=True)
    # The campaign is read-only user data. Its authority records deliberately
    # keep their project-relative base, independent of this file's location.
    source_bytes = path.read_bytes()
    document = json.loads(source_bytes.decode("utf-8-sig"))
    validate_schema(document, "oatof_experiment_campaign.schema.json")
    if document["execution_authorized"] != (document["status"] == "authorized"):
        raise ValueError("campaign status and execution_authorized disagree")
    return dict(path=path, source_bytes=source_bytes, document=document,
                sha256=hashlib.sha256(source_bytes).hexdigest().upper())


def validate_campaign(
    campaign_path: Path,
    *,
    require_authorized: bool = False,
    _snapshot: dict[str, Any] | None = None,
) -> dict[str, Any]:
    snapshot = _snapshot if _snapshot is not None else _read_campaign(campaign_path)
    path, source_bytes, document = (snapshot[key] for key in ("path", "source_bytes", "document"))
    if require_authorized and document["status"] == "retired":
        raise ValueError("campaign execution is not authorized: campaign status is retired")
    if document["schema_version"] == 1:
        raise ValueError("legacy v1 campaign is read-only; active author inputs require version 2")
    authorities = _authority_documents(document)
    axes = _axis_map(document, authorities)
    request_path, request = _request_contract(document, axes)

    experiments = document["experiments"]
    sequences = [item["sequence"] for item in experiments]
    if sequences != list(range(1, len(experiments) + 1)):
        raise ValueError("campaign sequence must be contiguous and match table order")
    experiment_ids = [item["experiment_id"] for item in experiments]
    run_ids = [item["authorized_run_id"] for item in experiments]
    if len(experiment_ids) != len(set(experiment_ids)):
        raise ValueError("campaign experiment IDs must be unique")
    if len(run_ids) != len(set(run_ids)):
        raise ValueError("campaign run IDs must be unique")
    for experiment in experiments:
        identity = validate_run_id(experiment["authorized_run_id"])
        if identity["retry"] is not None:
            raise ValueError("campaign run IDs must not encode an automatic retry")
        values = experiment["variation_values"]
        if [item["axis_id"] for item in values] != list(axes):
            raise ValueError(
                f"{experiment['experiment_id']} values must cover the allowed axes in order"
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
                    f"{experiment['experiment_id']} has an invalid value for {value['axis_id']}"
                )

    blockers = _authorization_blockers(document, request, authorities, axes)
    if require_authorized and blockers:
        raise ValueError("campaign execution is not authorized: " + "; ".join(blockers))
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


def _experiment_status(
    experiment: dict[str, Any],
    campaign_id: str,
    campaign_sha256: str,
    artifact_root: Path,
) -> dict[str, Any]:
    run_root = artifact_root / "runs" / experiment["authorized_run_id"]
    record = {
        "sequence": experiment["sequence"],
        "experiment_id": experiment["experiment_id"],
        "candidate_run_id": experiment["authorized_run_id"],
        "status": "NOT_STARTED",
        "ended": False,
    }
    if not run_root.exists():
        return record
    try:
        config = load_json(run_root / "run_config.json")
        summary = load_json(run_root / "summary.json")
        manifest = load_json(run_root / "run_manifest.json")
        binding = config.get("campaign_binding", {})
        manifest_binding = manifest.get("campaign_binding", {})
        identity_valid = (
            config.get("run_id") == experiment["authorized_run_id"]
            and manifest.get("run_id") == experiment["authorized_run_id"]
            and config.get("project") == PROJECT_ID
            and manifest.get("project") == PROJECT_ID
            and binding == manifest_binding
            and binding.get("campaign_id") == campaign_id
            and binding.get("campaign_sha256") == campaign_sha256
            and binding.get("experiment_id") == experiment["experiment_id"]
        )
        terminal = manifest.get("lifecycle_state") == "terminal"
        success = (
            identity_valid
            and terminal
            and summary.get("status") == "success"
            and manifest.get("status") == "success"
        )
        record["status"] = "SUCCESS" if success else "FAILED_OR_INVALID"
        record["ended"] = bool(terminal)
        if not success:
            record["reason"] = (
                "child evidence is failed, non-terminal, incomplete, or not bound "
                "to the current campaign table"
            )
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
        record["status"] = "FAILED_OR_INVALID"
        record["reason"] = "child run directory exists without complete readable evidence"
    return record


def campaign_status(
    campaign_path: Path,
    *,
    artifact_root: Path,
) -> dict[str, Any]:
    snapshot = _read_campaign(campaign_path)
    document = snapshot["document"]
    authority_diagnostics = []
    if document["status"] == "retired":
        # Status reads historical facts, not a request to requalify old inputs
        # against today's defaults. Planning/execution still use strict validate.
        records = {"base_request": document["base_request"],
                   **({"execution_profile": document["execution_profile"]["authority"]} if "execution_profile" in document else {}),
                   **document["authorities"]}
        for name, record in records.items():
            try:
                _project_file(record, name)
            except (OSError, ValueError) as error:
                authority_diagnostics.append(dict(authority=name, status="unavailable_or_changed", reason=str(error)))
        for experiment in document["experiments"]:
            validate_run_id(experiment["authorized_run_id"])
        resolved = {**snapshot, "authorization_blockers": ["campaign status is retired", "execution_authorized is false"]}
    else:
        resolved = validate_campaign(campaign_path, _snapshot=snapshot)
    return {
        "schema_version": 1,
        "role": "oatof_experiment_campaign_status",
        "authority_diagnostics": authority_diagnostics,
        "science_status": "not_evaluated",
        "campaign_id": document["campaign_id"],
        "campaign_sha256": resolved["sha256"],
        "status": document["status"],
        "execution_authorized": not resolved["authorization_blockers"],
        "authorization_blockers": resolved["authorization_blockers"],
        "allowed_variation_axes": document["allowed_variation_axes"],
        "experiment_count": len(document["experiments"]),
        "commercial_solver_parallelism": document["resource_budget"]["commercial_solver_parallelism"],
        "automatic_retry_count": document["resource_budget"]["automatic_retry_count"],
        "mass_spectrum_internal_species_are_campaign_rows": False,
        "experiments": [
            (_experiment_status(experiment,document["campaign_id"],resolved["sha256"],artifact_root.resolve())
             if document["schema_version"]==1 else
             dict(sequence=experiment["sequence"],experiment_id=experiment["experiment_id"],
                  request_label=experiment["authorized_run_id"],status="NOT_INSPECTED",
                  ended=False,receipt_required=True))
            for experiment in document["experiments"]
        ],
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
    for experiment in document["experiments"]:
        if experiment["experiment_id"] not in selected_ids:
            continue
        row_root = root / experiment["experiment_id"]
        row_root.mkdir(parents=True, exist_ok=False)
        request = copy.deepcopy(base_request)
        request["request_id"] = (
            f"{base_request['request_id']}_{experiment['experiment_id']}"
        )
        request_path = row_root / "design_request.json"
        _write_json(request_path, request)
        proposal = {
            "schema_version": 1,
            "role": "design_candidate_proposal",
            "candidate_id": (
                f"{document['campaign_id']}_{experiment['experiment_id']}"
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
                for value in experiment["variation_values"]
            ],
        }
        proposal_path = row_root / "candidate_proposal.json"
        _write_json(proposal_path, proposal)
        _, diff, _ = compile_proposal(proposal_path, science_root=science_root)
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
                f"{experiment['experiment_id']} compiler diff escapes allowed variation axes"
            )
        rows.append(
            {
                "experiment": experiment,
                "request_path": request_path,
                "proposal_path": proposal_path,
                "compiler_diff_sha256": _canonical_sha(diff),
            }
        )
    return rows


def preflight_campaign(
    campaign_path: Path,
    selection_id: str,
    *,
    experiment_id: str | None = None,
    run_all: bool = False,
    artifact_root: Path,
    science_root: Path,
) -> dict[str, Any]:
    if (experiment_id is None) == (not run_all):
        raise ValueError("select exactly one experiment_id or run_all")
    run_identity = validate_run_id(selection_id)
    resolved = validate_campaign(campaign_path, require_authorized=True)
    document = resolved["document"]
    available = {item["experiment_id"] for item in document["experiments"]}
    selected_ids = available if run_all else {str(experiment_id)}
    if not selected_ids <= available:
        raise ValueError("selected experiment_id is absent from the campaign")
    artifact_root = artifact_root.resolve()
    receipt_path = artifact_root / "selection_receipts" / (selection_id + ".json")
    if receipt_path.exists() or receipt_path.with_suffix(".inputs").exists():
        raise FileExistsError(f"selection receipt already exists: {receipt_path}")
    task_id = (
        f"{run_identity['stamp']}__cross__campaign-preflight-"
        f"{resolved['sha256'][:8].lower()}"
    )
    validate_task_id(task_id)
    scratch = artifact_root / "scratch" / task_id
    if scratch.exists():
        raise FileExistsError(f"campaign preflight already exists: {scratch}")
    all_rows = _materialize_rows(resolved, scratch / "rows", available, science_root=science_root)
    rows = [
        row
        for row in all_rows
        if row["experiment"]["experiment_id"] in selected_ids
    ]
    if [row["experiment"]["experiment_id"] for row in rows] != [
        item["experiment_id"]
        for item in document["experiments"]
        if item["experiment_id"] in selected_ids
    ]:
        raise ValueError("campaign row materialization changed declared order")
    return {
        "resolved": resolved,
        "selection_id": selection_id,
        "artifact_root": artifact_root,
        "receipt_path": receipt_path,
        "scratch": scratch,
        "rows": rows,
    }


def execute_campaign(campaign_path: Path, selection_id: str, *, experiment_id: str | None = None,
                     run_all: bool = False, artifact_root: Path, science_root: Path,
                     candidate_executor: Callable[...,dict[str,Any]]) -> tuple[Path,dict[str,Any]]:
    """Submit ordinary table rows serially; persist a small receipt, never an author Run."""
    prepared=preflight_campaign(campaign_path,selection_id,experiment_id=experiment_id,run_all=run_all,
                               artifact_root=artifact_root,science_root=science_root)
    resolved=prepared["resolved"]
    path=prepared["receipt_path"]
    inputs=path.with_suffix(".inputs")
    path.parent.mkdir(parents=True,exist_ok=True)
    inputs.mkdir(exist_ok=False)
    frozen_table=inputs/"experiment_campaign.json"
    frozen_table.write_bytes(resolved["source_bytes"])
    rows_root=inputs/"rows"
    shutil.copytree(prepared["scratch"]/"rows",rows_root)
    scratch=prepared["scratch"].resolve()
    if scratch.parent!=(prepared["artifact_root"]/"scratch").resolve():
        raise ValueError("selection preparation escapes its owned scratch root")
    shutil.rmtree(scratch)
    receipt=dict(schema_version=2,role="oatof_parameter_selection_receipt",selection_id=selection_id,
        campaign_id=resolved["document"]["campaign_id"],source_campaign=file_record(frozen_table,"required_evidence"),
        status="running",rows=[],recorded_at_utc=_utc_now())
    _write_json(path,receipt)
    stopped=False
    for index,prepared_row in enumerate(prepared["rows"]):
        experiment=prepared_row["experiment"]
        row=dict(experiment_id=experiment["experiment_id"],request_label=experiment["authorized_run_id"],
                 status="not_started_due_to_prior_failure" if stopped else "running")
        receipt["rows"].append(row)
        if stopped:
            continue
        row_root=rows_root/experiment["experiment_id"]
        request_path=row_root/"design_request.json"
        selection=dict(schema_version=1,role="oatof_campaign_selection",campaign_id=receipt["campaign_id"],
            campaign_sha256=sha256(frozen_table),selection_id=selection_id,row_sha256=_canonical_sha(experiment),
            sequence=experiment["sequence"],experiment_id=experiment["experiment_id"],
            candidate_run_id=experiment["authorized_run_id"],
            particle_source_seed=resolved["document"]["fixed_runtime_bindings"]["particle_source_seed"],
            allowed_variation_axes=resolved["document"]["allowed_variation_axes"],
            request=dict(path=str(request_path),sha256=sha256(request_path)),
            proposal=dict(path=str(row_root/"candidate_proposal.json"),sha256=sha256(row_root/"candidate_proposal.json")),
            resource_budget=resolved["document"]["resource_budget"])
        selection_path=row_root/"campaign_selection.json"
        _write_json(selection_path,selection)
        row["selection"]=file_record(selection_path,"required_evidence")
        _write_json(path,receipt)
        try:
            result=candidate_executor(request_path,experiment["authorized_run_id"],
                particle_source_seed=selection["particle_source_seed"],science_root=science_root,artifact_project_root=prepared["artifact_root"],
                campaign_table=frozen_table,campaign_selection=selection_path)
            row.update(status=result["status"],products=result.get("products",{}),functional_assessment=result)
            if result["status"]!="success":
                stopped=True
        except BaseException as error:
            row.update(status="cancelled" if isinstance(error,(KeyboardInterrupt,SystemExit)) else "failed",
                error=dict(type=type(error).__name__,module=type(error).__module__,message=str(error),
                           notes=list(getattr(error,"__notes__",[]))),
                products=getattr(error,"published_products",{}))
            receipt.update(status=row["status"],recorded_at_utc=_utc_now())
            stopped=True
            if isinstance(error,(KeyboardInterrupt,SystemExit)):
                receipt['rows'].extend(dict(experiment_id=item['experiment']['experiment_id'],
                    request_label=item['experiment']['authorized_run_id'],status='not_started_due_to_cancellation')
                    for item in prepared['rows'][index+1:])
            _write_json(path,receipt)
            if isinstance(error,(KeyboardInterrupt,SystemExit)):
                raise
        _write_json(path,receipt)
    receipt.update(status="failed" if stopped else "success",recorded_at_utc=_utc_now())
    _write_json(path,receipt)
    return path,receipt


def read_selection_receipt(path: Path) -> dict[str,Any]:
    """Cold-read this exact ordinary receipt and its published product references."""
    from msplatform.results.artifacts import open_artifact
    receipt=load_json(path.resolve(strict=True))
    if (receipt.get("schema_version")!=2 or receipt.get("role")!="oatof_parameter_selection_receipt"
            or receipt.get("status") not in {"running","success","failed","cancelled"}):
        raise ValueError("unsupported OA parameter selection receipt")
    verify_record("selection source campaign",receipt["source_campaign"])
    kinds=dict(comsol_solution="oa_two_zone_saved_model",simion_transport="oa_two_zone_simion_evaluation",
               cad_delivery="solidworks_saved_model_cad")
    for row in receipt["rows"]:
        if "selection" in row:
            verify_record("selection row",row["selection"])
        for name,reference in row.get("products",{}).items():
            if name not in kinds:
                raise ValueError("selection receipt contains an unknown product role")
            product=open_artifact(reference,expected_kind=kinds[name])
            if row["status"]=="success" and product.producer["status"]!="success":
                raise ValueError("successful selection refers to a failed producer")
        if row["status"]=="success" and set(row.get("products",{}))!=set(kinds):
            raise ValueError("successful selection lacks its complete independent products")
    return receipt


def read_campaign_receipt(
    campaign_run_id: str,
    *,
    artifact_root: Path,
) -> dict[str, Any]:
    validate_run_id(campaign_run_id)
    root = artifact_root.resolve() / "runs" / campaign_run_id
    summary = load_json(root / "summary.json")
    manifest = load_json(root / "run_manifest.json")
    if (
        summary.get("role") != "oatof_experiment_campaign_summary"
        or manifest.get("run_id") != campaign_run_id
        or manifest.get("mode") != "experiment_campaign"
    ):
        raise ValueError("run is not an oa-TOF experiment campaign receipt")
    return {"run_root": str(root), "summary": summary, "manifest": manifest}


def execute_request(request_path: Path, run_id: str, *, simion_executable: Path,
                    particle_source_seed: int, science_root: Path,
                    artifact_project_root: Path | None = None,
                    campaign_table: Path | None = None, campaign_selection: Path | None = None,
                    pa_producer_handoffs: list[tuple[Path,Path]] | None = None,
                    solver_numerics_contract: Path | None = None,
                    artifact_store: ArtifactStore, context: ExecutionContext) -> dict[str,Any]:
    """Ordinary A/P/B composition; every native action has its own existing owner/product."""
    materials = prepare_execution(request_path,run_id,particle_source_seed=particle_source_seed,
        science_root=science_root,artifact_project_root=artifact_project_root,
        campaign_table=campaign_table,campaign_selection=campaign_selection,
        solver_numerics_contract=solver_numerics_contract)
    executable = simion_executable.resolve(strict=True)
    configured = context.tools.get("simion")
    if configured is not None and configured.resolve() != executable:
        raise ValueError("explicit SIMION executable differs from the execution context")
    context = replace(context,tools={**context.tools,"simion":executable})
    for name,record in materials.items():
        verify_record("OA input "+name,record)
    products = {}
    cap=(load_json(Path(materials['campaign_selection']['path']))['resource_budget']['stage_wall_clock_seconds']
         if 'campaign_selection' in materials else None)
    if cap is not None:
        for action in ('solve_oa_two_zone','evaluate_oa_two_zone_simion','export_saved_oa_cad'):
            policy,_=read_stage_policy(context,action)
            if policy['limits']['wall_clock_seconds']>cap:
                raise ValueError('deployed '+action+' wall clock exceeds the campaign cap')
    def submit(request, action):
        if cap is None:
            return calculate(request,context=context,artifact_store=artifact_store)
        policy,authority=read_stage_policy(context,action)
        if policy['limits']['wall_clock_seconds']>cap:
            raise ValueError('deployed '+action+' wall clock exceeds the campaign cap')
        with guarded_file_identity(authority['path'],expected_bytes=authority['bytes'],expected_sha256=authority['sha256']):
            return calculate(request,context=context,artifact_store=artifact_store)
    try:
        current_operation="comsol"
        comsol = submit(OaTwoZoneComsolRequest(load_json(Path(materials["resolved_contract"]["path"])),
            load_json(Path(materials["analysis_contract"]["path"])),materials["source_ion"],
            materials["source_validation"],particle_source_seed),'solve_oa_two_zone')
        products["comsol_solution"] = comsol.reference
        if comsol.producer["status"] != "success":
            return dict(status="failed",failure_operation="comsol",products=products,
                        candidate_decision="no_candidate_decision",performance_claim_allowed=False)
        with guard_native_source(comsol.reference,expected_kind="oa_two_zone_saved_model",
                expected_artifact_root=artifact_store.root,artifact_store=artifact_store):
            current_operation="simion"
            simion = submit(OaTwoZoneSimionEvaluationRequest(
                **{name:materials[name] for name in ("resolved_contract","baseline","source_ion","source_validation",
                    "template_iob","template_con","template_registration")},particle_seed=particle_source_seed,
                pa_producer_handoffs=tuple(pa_producer_handoffs or ()),
                handoff_artifact_root=artifact_store.root if pa_producer_handoffs else None),
                'evaluate_oa_two_zone_simion')
            products["simion_transport"] = simion.reference
            with guard_native_source(simion.reference,expected_kind="oa_two_zone_simion_evaluation",
                    expected_artifact_root=artifact_store.root,artifact_store=artifact_store):
                current_operation="cad"
                cad = submit(SavedOaModelCadRequest(comsol),'export_saved_oa_cad')
                products["cad_delivery"] = cad.reference
                current_operation="functional_acceptance"
                functional = calculate(TransportAcceptanceRequest(simion.data_path("transport_summary"),
                    simion.data_path("source"),simion.data_path("particles"),100,8,comsol.data_path("source")))
    except BaseException as error:
        error.published_products=dict(products)
        error.add_note("OA failure operation: "+current_operation)
        raise
    return dict(candidate_decision="candidate_accepted_not_promoted",
        acceptance_scope="structural_build_and_contract",performance_claim_allowed=False,
        recorded_release_modified=False,products=products,**functional)
