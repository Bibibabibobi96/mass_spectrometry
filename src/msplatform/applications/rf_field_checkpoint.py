"""Explicit fractional-field checkpoint diagnostics; N=1 is not qualification."""
from __future__ import annotations

from contextlib import ExitStack
from functools import partial
import json
from pathlib import Path
from typing import Any

from msplatform.adapters.simion.resources import native_resource_path
from msplatform.contracts.artifact_naming import validate_run_id
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.context import ExecutionContext
from msplatform.execution.owner import (
    run_managed_stage,
)
from msplatform.execution.retention import classify_file
from msplatform.execution.native_source_guard import guard_native_source, store_manifest_asset
from msplatform.results.simion_layout_registration import read_layout_registration
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record, record_path
from msplatform.storage import ArtifactStore

PROJECT = "rf_multipole_ion_optics"
MODE = "native_field_checkpoint_smoke"
POLICY_ACTION = "rf_native_field_checkpoint_smoke"


def _json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def _declare_tree(session, root: Path) -> list[Path]:
    paths = sorted(path for path in root.rglob("*") if path.is_file()) if root.exists() else []
    for path in paths:
        if str(path.resolve()) not in session.file_roles:
            session.declare_file(path, classify_file(path))
    return paths


def _action(session, *, request: dict[str, Any], operation: str, role: str,
            stage: str, limits: dict[str, Any], worker: Path) -> dict[str, Any]:
    request_path = session.declare_file(session.input_dir / "checkpoint_worker_request.json", "required_evidence")
    request = dict(request, run_directory=str(session.artifact_run_dir), working_directory=str(session.run_dir))
    _write_json(request_path, request)
    native_receipt = session.declare_file(session.result_dir / "native_operations.json", "required_evidence")
    summary_path = session.declare_file(session.artifact_run_dir / "summary.json", "required_evidence")
    progress = {"stage": operation}
    try:
        session.run_process(operation, executable=session.context.powershell_executable,
            arguments=["-NoProfile", "-File", str(worker), str(request_path)], role=role, stage=stage,
            limits=limits, immutable_input_records=[file_record(worker, "required_evidence"),
                file_record(request_path, "required_evidence")])
        summary = _json(summary_path)
        operations = _json(native_receipt)
        evidence_mode = summary.get("native_evidence")
        if summary.get("status") != "success" or evidence_mode not in {"actual_simion_processes", "inert_software_fixture"}:
            raise ValueError("RF native checkpoint worker did not publish declared evidence")
        if evidence_mode == "inert_software_fixture":
            if summary.get("native_fly_executed") is not False or operations:
                raise ValueError("Inert checkpoint fixture cannot claim native operations")
        elif request["role"] == "producer":
            for native_operation in ("gem2pa", "refine"):
                if sum(row.get("operation_id") == native_operation for row in operations) != 1:
                    raise ValueError("Producer did not perform exactly one " + native_operation)
        elif any(row.get("operation_id") == "refine" for row in operations):
            raise ValueError("Checkpoint consumer performed Refine")
        if evidence_mode == "actual_simion_processes":
            for row in operations:
                observation = row.get("observation", {})
                if (observation.get("exit_confirmed") is not True or observation.get("returncode") != 0
                        or type(observation.get("process_id")) is not int
                        or type(observation.get("process_started_at_utc_ticks")) is not int):
                    raise ValueError("RF native checkpoint lacks actual child process completion")
        progress["stage"] = "terminal_publication"
        _declare_tree(session, session.input_dir)
        outputs = [*_declare_tree(session, session.artifact_run_dir / "simion"),
                   *_declare_tree(session, session.result_dir), *_declare_tree(session, session.log_dir), summary_path]
        required = [summary_path, native_receipt]
        if request["role"] == "consumer":
            required.append(session.log_dir / "fly.log")
        return {"status": "success", "summary": summary,
            "output_paths": list(map(str, dict.fromkeys(outputs))),
            "required_output_paths": list(map(str, dict.fromkeys(required))),
            "retention_preserve_paths": [],
            "manifest_extra_fields": {"scientific_qualification": False, "exploration_particle_count": 1}}
    except BaseException as failure:
        failure_summary = {"schema_version": 1, "role": MODE, "status": "failed",
            "failure_stage": progress["stage"], "failure_reason": str(failure),
            "exploration": True, "scientific_qualification": False, "native_fly_executed": False}
        _write_json(summary_path, failure_summary)
        failure.failure_output_paths = [summary_path, *_declare_tree(session, session.input_dir),
            *_declare_tree(session, session.result_dir), *_declare_tree(session, session.log_dir)]
        raise


def _run_stage(context: ExecutionContext, *, artifact_store: ArtifactStore, run_id: str,
               request_role: str, simion_executable: Path, evidence: Path,
               layout_reference_path: Path, producer_manifest: Path | None,
               policy: dict[str, Any], policy_record: dict[str, Any], worker: Path) -> dict[str, Any]:
    validate_run_id(run_id)
    operation = "producer_checkpoint" if request_role == "producer" else "consumer_checkpoint"
    stage_name = "pa_refine" if request_role == "producer" else "flight"
    request = {"schema_version": 1, "role": request_role, "python": str(context.python_executable),
        "simion_executable": str(simion_executable), "resource_root": str(native_resource_path("build_simion_runtime_iob.lua").parent),
        "repository_root": str(Path(__file__).resolve().parents[3]),
        "layout_reference_path": str(layout_reference_path), "artifact_store_root": str(artifact_store.root),
        "evidence": str(evidence), "producer_manifest": str(producer_manifest) if producer_manifest else ""}
    commitments = [policy_record, file_record(layout_reference_path, "required_evidence"), file_record(worker, "required_evidence"),
                   file_record(simion_executable, "required_evidence")]
    result = run_managed_stage(context, artifact_store=artifact_store,
        descriptor={"project": PROJECT, "mode": MODE, "software": ["SIMION 2020", "Python 3.11"]},
        run_id=run_id, payload={"analysis_only": False, "exploration": True, "particle_count": 1},
        committed_new_bytes=policy["limits"]["transient_run_directory_bytes"], commitment_inputs=commitments,
        retention=policy["artifact_retention"], expected_operation_ids=(operation,),
        operation_dependencies={}, action=partial(_action, request=request, operation=operation,
            role="SIMION", stage=stage_name, limits=policy["limits"], worker=worker),
        action_record=file_record(Path(__file__).resolve(), "required_evidence"),
        completion_api=no_particle_batch_completion_api, use_short_execution_path=True)
    run = Path(result["run_directory"])
    manifest = run/"run_manifest.json"
    asset_id = store_manifest_asset(artifact_store, manifest)
    if asset_id is None:
        raise ValueError("RF checkpoint result does not belong to the selected Store")
    return {"run_directory": run, "manifest_path": manifest,
        "summary": _json(run/"summary.json"), "asset_id": asset_id,
        "store_run_id": result["store_run_id"], "store_run_path": Path(result["store_run_path"])}



def _checkpoint_worker_path() -> Path:
    return Path(__file__).with_name("resources").joinpath("rf_field_checkpoint_smoke.ps1").resolve(strict=True)


def run_field_checkpoint_diagnostic(context: ExecutionContext, *, artifact_store: ArtifactStore,
                         producer_run_id: str, consumer_run_id: str, simion_executable: Path,
                         evidence: Path, layout_reference_path: Path,
                         producer_manifest: Path | None = None) -> dict[str, Any]:
    """Run the original 9x9x9 fractional field and native-position N1 Fly."""
    from msplatform.execution.owner import current_managed_native_store
    if current_managed_native_store() is not None:
        raise ValueError("RF checkpoint diagnostic requires a standalone shared Store entry")
    simion_executable = simion_executable.resolve(strict=True)
    layout_reference_path = layout_reference_path.resolve(strict=True)
    with ExitStack() as layout_guards:
        reference_record = file_record(layout_reference_path, 'required_evidence')
        layout_guards.enter_context(guarded_file_identity(layout_reference_path,
            expected_bytes=reference_record['bytes'], expected_sha256=reference_record['sha256']))
        reference = _json(layout_reference_path)
        manifest = record_path(reference.get('manifest', {})).resolve(strict=True)
        if not manifest.is_relative_to(artifact_store.root/'assets/native_stage'):
            raise ValueError('checkpoint smoke requires a current Store layout product')
        source = layout_guards.enter_context(guard_native_source(reference, expected_kind='simion_layout_template',
            expected_artifact_root=artifact_store.root, artifact_store=artifact_store))
        read_layout_registration(source,expected_layout_kind='rf_multipole_single_pa')
        evidence = evidence.resolve()
        evidence.mkdir(parents=True, exist_ok=True)
        policy, policy_record = read_stage_policy(context, POLICY_ACTION, required_roles=("required_evidence",))
        worker = _checkpoint_worker_path()
        parent_bytes = None
        if producer_manifest is None:
            producer = _run_stage(context, artifact_store=artifact_store, run_id=producer_run_id,
                request_role="producer", simion_executable=simion_executable, evidence=evidence,
                layout_reference_path=layout_reference_path,
                producer_manifest=None, policy=policy, policy_record=policy_record, worker=worker)
            producer_manifest = producer["manifest_path"]
        else:
            producer = {"manifest_path": producer_manifest.resolve(strict=True), "asset_id": store_manifest_asset(artifact_store, producer_manifest)}
        producer_manifest = producer_manifest.resolve(strict=True)
        if producer["asset_id"] is None:
            raise ValueError("RF checkpoint source must belong to the selected current Store")
        parent_record = file_record(producer_manifest, "required_evidence")
        parent_bytes = producer_manifest.read_bytes()
        with ExitStack() as guards:
            guards.enter_context(artifact_store.claim_verified(producer["asset_id"]))
            guards.enter_context(guarded_file_identity(producer_manifest, expected_bytes=parent_record["bytes"],
                                                       expected_sha256=parent_record["sha256"]))
            parent_document = _json(producer_manifest)
            consumed_records = [parent_document["run_config"]]
            consumed_records.extend(parent_document["inputs"][name] for name in
                ("simion_layout_template_iob", "simion_layout_template_con", "toy_program"))
            for record in consumed_records:
                path = record_path(record, base_dir=producer_manifest.parent)
                guards.enter_context(guarded_file_identity(path, expected_bytes=record["bytes"],
                                                           expected_sha256=record["sha256"]))
            consumer = _run_stage(context, artifact_store=artifact_store, run_id=consumer_run_id,
                request_role="consumer", simion_executable=simion_executable, evidence=evidence,
                layout_reference_path=layout_reference_path,
                producer_manifest=producer_manifest, policy=policy, policy_record=policy_record, worker=worker)
        if producer_manifest.read_bytes() != parent_bytes:
            raise ValueError("Consumption changed the parent Store manifest bytes")
        native_fly = bool(consumer["summary"].get("native_fly_executed"))
        report = {"status": "PASS" if native_fly else "INERT_SOFTWARE_PASS", "producer": str(producer_manifest.parent),
            "consumer": str(consumer["run_directory"]), "producer_manifest": str(producer_manifest),
            "consumer_manifest": str(consumer["manifest_path"]), "refine_initial": 1, "refine_reuse": 0,
            "particle_count": 1, "exploration": True, "scientific_qualification": False,
            "parent_manifest_bytes_unchanged": True, "native_fly_executed": native_fly}
        _write_json(evidence / "result.json", report)
        return dict(report, producer=producer, consumer=consumer)
