"""Compile, freeze, and execute one oa-TOF structural Candidate from one request."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


from msplatform.compute.api import calculate
from msplatform.compute.oa_design import OaDesignRequest
from msplatform.components.single_reflection_oa_tof.design_compilation import compile_design_proposal
from msplatform.components.single_reflection_oa_tof.geometry_contract import serialized
from msplatform.workflows.design_request import validate_request

from msplatform.workflows.oa_tof_design.science_paths import CandidateSciencePaths, PROJECT_ID
from msplatform.execution.artifact_naming import validate_run_id
from msplatform.execution.context import ExecutionContext
from msplatform.storage import ArtifactStore
from msplatform.execution.context import execution_context_from_record
from msplatform.contracts.machine_contracts import load_json, sha256, validate_schema
from msplatform.execution.resources.workspace_paths import resolve_run_artifact_root, resolve_workspace_paths
from msplatform.workflows.oa_candidate.prepare_candidate_run import prepare_candidate_run
from msplatform.workflows.oa_candidate.candidate_source_closure import verify_candidate_source_closure
from msplatform.workflows.oa_candidate.run_candidate_workflow import (
    CandidateWorkflowError,
    CandidateWorkflowInterrupted,
    CandidateWorkflowTimedOut,
    REUSABLE_STAGES,
    run_candidate_workflow,
)


def compile_proposal(proposal_path: Path, *, science_root: Path) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    paths = CandidateSciencePaths(science_root)
    REGISTRY_PATH = paths.registry
    CATALOG_PATH = paths.catalog
    ENVELOPE_PATH = paths.envelope
    BASELINE_PATH = paths.baseline
    NUMERICS_PATH = paths.numerics
    proposal_path = proposal_path.resolve()
    proposal = load_json(proposal_path)
    validate_schema(proposal, "candidate_proposal.schema.json")
    if proposal["project_id"] != "single_reflection_oa_tof_mass_analyzer":
        raise ValueError(
            "candidate proposal project_id must be "
            "single_reflection_oa_tof_mass_analyzer"
        )
    request_path = Path(proposal["request"]["path"])
    if not request_path.is_absolute():
        request_path = (proposal_path.parent / request_path).resolve()
    if sha256(request_path) != proposal["request"]["sha256"]:
        raise ValueError("design request hash differs from candidate proposal")
    request = load_json(request_path)
    registry = load_json(REGISTRY_PATH)
    selection = validate_request(request, registry)
    if selection["status"] != "READY" or selection["selected_project_id"] != "single_reflection_oa_tof_mass_analyzer":
        raise ValueError(
            "design request is not ready for "
            f"single_reflection_oa_tof_mass_analyzer: {selection['status']}"
        )
    if request["status"] != "approved":
        raise ValueError("candidate compilation requires an approved design request")

    catalog = load_json(CATALOG_PATH)
    envelope = load_json(ENVELOPE_PATH)
    validate_schema(catalog, "design_variable_catalog.schema.json")
    validate_schema(envelope, "optimization_envelope.schema.json")
    if envelope["status"] != "approved":
        raise ValueError("optimization envelope is not approved")
    if envelope["reference"]["baseline_sha256"] != sha256(BASELINE_PATH):
        raise ValueError("optimization envelope reference baseline is stale")
    formal = load_json(BASELINE_PATH)
    candidate, changes, derived_changes = compile_design_proposal(
        formal, proposal, request, catalog=catalog, envelope=envelope)
    report = {
        "schema_version": 1,
        "role": "oa_tof_candidate_contract_diff",
        "candidate_id": proposal["candidate_id"],
        "request_id": request["request_id"],
        "provenance": {
            "proposal": {"path": str(proposal_path), "sha256": sha256(proposal_path)},
            "request": {"path": str(request_path), "sha256": sha256(request_path)},
            "design_variable_catalog": {"path": str(CATALOG_PATH), "sha256": sha256(CATALOG_PATH)},
            "reference_solver_numerics": {"path": str(NUMERICS_PATH), "sha256": sha256(NUMERICS_PATH)},
        },
        "optimization_envelope": {"envelope_id": envelope["envelope_id"], "sha256": sha256(ENVELOPE_PATH)},
        "reference_baseline_sha256": sha256(BASELINE_PATH),
        "changed_variables": changes,
        "derived_changes": derived_changes,
        "zero_change_reference_reproduction": not changes,
        "solver_or_cad_executed": False,
    }
    return candidate, report, request


def write_candidate(proposal_path: Path, output_dir: Path, *,
                    science_root: Path,
                    solver_numerics_contract: Path | None = None) -> tuple[Path, Path, Path]:
    paths = CandidateSciencePaths(science_root)
    candidate, report, _ = compile_proposal(proposal_path, science_root=science_root)
    numerics_source = (paths.numerics if solver_numerics_contract is None else solver_numerics_contract).resolve(strict=True)
    numerics_payload = numerics_source.read_bytes()
    output_dir.mkdir(parents=True, exist_ok=False)
    baseline_path = output_dir / "candidate_baseline.json"
    resolved_path = output_dir / "candidate_resolved_geometry.json"
    numerics_path = output_dir / "candidate_solver_numerics.json"
    report_path = output_dir / "candidate_diff.json"
    baseline_path.write_text(serialized(candidate), encoding="utf-8", newline="\n")
    # Freeze the selected pure-data contract once; all resolution consumes this
    # copy rather than later external/default values. Validation stays with the
    # existing geometry/numerics resolver and its original policies.
    numerics_path.write_bytes(numerics_payload)
    product = calculate(OaDesignRequest(
        baseline=candidate, catalog=load_json(paths.catalog), overrides=[],
        mode=load_json(paths.mode), numerics=load_json(numerics_path),
        input_identity={
            "baseline": "run_input:candidate_baseline.json", "baseline_sha256": sha256(baseline_path),
            "mode": "config/modes/current_design.json", "mode_sha256": sha256(paths.mode),
            "solver_numerics": "run_input:candidate_solver_numerics.json",
            "solver_numerics_sha256": sha256(numerics_path),
        }))
    resolved = product.resolved_geometry
    report["provenance"]["solver_numerics"] = {"path": str(numerics_source),
        "sha256": resolved["inputs"]["solver_numerics_sha256"]}
    report["zero_change_reference_reproduction"] = (
        report["zero_change_reference_reproduction"] and
        resolved["inputs"]["solver_numerics_sha256"].upper() ==
        report["provenance"]["reference_solver_numerics"]["sha256"].upper())
    resolved_path.write_text(serialized(resolved), encoding="utf-8")
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return baseline_path, resolved_path, report_path



def _execution_context(path: Path) -> ExecutionContext:
    return execution_context_from_record(path)


def validate_candidate_runtime(
    artifact_project_root: Path | None = None,
    *,
    science_root: Path,
) -> dict[str, Any]:
    """Validate the registered SIMION template binding."""
    paths = CandidateSciencePaths(science_root)
    artifact_root = (
        artifact_project_root
        or resolve_run_artifact_root(resolve_workspace_paths(paths.root)["artifact_root"], owner_kind="component", owner_id=PROJECT_ID)
    ).resolve()
    runtime = load_json(paths.runtime)
    if runtime.get("role") != "oa_tof_candidate_runtime":
        raise ValueError("candidate runtime config has an unsupported role")
    template_run_id = str(runtime.get("simion_template_run_id", ""))
    validate_run_id(template_run_id)
    template = artifact_root / "runs" / template_run_id
    from msplatform.workflows.oa_candidate.prepare_candidate_run import (
        _registered_candidate_template,
    )

    registration = _registered_candidate_template(template, artifact_root)
    return {
        "runtime": runtime,
        "artifact_root": artifact_root,
        "template": template,
        "registration": registration,
    }


def _proposal_for_request(request_path: Path) -> Path:
    request = request_path.resolve(strict=True)
    proposal = request.parent / "candidate_proposal.json"
    if not proposal.is_file():
        raise ValueError(
            "approved request must be accompanied by candidate_proposal.json in the same directory"
        )
    document = load_json(proposal)
    record = document.get("request", {})
    bound = Path(str(record.get("path", "")))
    if not bound.is_absolute():
        bound = (proposal.parent / bound).resolve()
    if bound != request or str(record.get("sha256", "")).upper() != sha256(request):
        raise ValueError("candidate_proposal.json does not bind the supplied request")
    return proposal


def _runtime_coverage(request_path: Path, diff_path: Path, *, science_root: Path) -> None:
    request = load_json(request_path)
    diff = load_json(diff_path)
    profiles = load_json(CandidateSciencePaths(science_root).config("execution_profiles.json"))["profiles"]
    profile = next(
        item for item in profiles if item["profile_id"] == "validated_structural_candidate"
    )
    allowed = set(profile["supported_design_variables"])
    requested = set(request.get("design_variables", []))
    proposed = {
        item.get("variable")
        for item in diff.get("changed_variables", [])
        if item.get("change_origin") == "proposed"
    }
    unsupported = (requested | proposed) - allowed
    if unsupported:
        raise ValueError(
            "approved request contains variables without runtime coverage: "
            + ", ".join(sorted(unsupported))
        )
    if proposed - requested:
        raise ValueError("candidate proposal changes a variable absent from the approved request")
    if any(
        item.get("change_origin") != "proposed"
        for item in diff.get("changed_variables", [])
    ):
        raise ValueError("candidate runtime only accepts explicitly proposed variable changes")


def _existing_preview(artifact_root: Path, run_id: str, stamp: str) -> Path | None:
    """Locate only this owner's same-stamp preparation, never a payload/history."""
    scratch = artifact_root / "scratch"
    matches = []
    for folder in sorted(scratch.glob(f"{stamp}__cross__candidate-plan-*")):
        if folder.resolve().parent != scratch.resolve() or not folder.is_dir():
            raise ValueError("Candidate preparation escapes its owner scratch root; use a new run identity")
        path = folder / "candidate_workflow_plan.json"
        if not path.is_file():
            raise ValueError(f"Candidate preparation is incomplete: {folder}; use a new run identity")
        document = load_json(path)
        if document.get("run_id") == run_id:
            matches.append(path)
    if len(matches) > 1:
        raise ValueError("Candidate run has ambiguous prepared plans; use a new run identity")
    return matches[0] if matches else None


def _verify_preview_inputs(plan: dict[str, Any], plan_path: Path) -> dict[str, Path]:
    """Reuse the original input records and closure, not current source defaults."""
    inputs = plan["candidate_inputs"]
    required = {"design_request.json", "candidate_proposal.json", "candidate_diff.json",
                "candidate_baseline.json", "candidate_resolved_geometry.json", "candidate_solver_numerics.json",
                "candidate_runtime.json", "candidate_analysis_contract.json", "candidate_simion_resolved_lua",
                "candidate_simion_program", "candidate_simion_fly2", "candidate_particle_table", "candidate_particle_source_validation"}
    if not isinstance(inputs, dict) or not required <= inputs.keys():
        raise ValueError("Candidate preparation lacks required frozen inputs; use a new run identity")
    resolved = {}
    for name, record in inputs.items():
        # Prepared plans declare path/SHA, not manifest fileRecords with bytes.
        # Keep the existing admission check; do not fabricate an expected size.
        path = Path(record["path"]).resolve(strict=True)
        if not path.is_relative_to(plan_path.parent / "inputs") or sha256(path) != str(record["sha256"]).upper():
            raise ValueError(f"Prepared Candidate input changed: {name}; use a new run identity")
        resolved[name] = path
    template = load_json(plan_path.parent / "run_config.template.json")
    if (template.get("run_id") != plan["run_id"] or template.get("role") != "oa_tof_candidate_run_config"
            or template.get("project") != PROJECT_ID or template.get("mode") != "design_candidate"
            or template.get("run_instance") != plan["run_instance"]
            or template.get("inputs") != {name: record["path"] for name, record in inputs.items()}
            or template.get("input_sha256") != {name: record["sha256"] for name, record in inputs.items()}
            or template.get("campaign_binding") != plan.get("campaign_binding")):
        raise ValueError("Candidate preparation template disagrees with its frozen plan; use a new run identity")
    closure = plan["execution_source_closure"]
    if not Path(closure["code_root"]).resolve().is_relative_to(plan_path.parent / "inputs"):
        raise ValueError("Candidate source closure escapes its prepared inputs")
    verify_candidate_source_closure(closure)
    from .prepare_candidate_run import verify_prepared_particle_source
    verify_prepared_particle_source(plan)
    return resolved


def _consume_preview(
    plan_path: Path, request: Path, proposal: Path, run_id: str, artifact_root: Path, *,
    particle_source_seed: int, solver_numerics_contract: Path | None,
    campaign_table: Path | None, campaign_selection: Path | None,
) -> Path:
    """Validate the supplied invocation against its completed frozen preview."""
    plan = load_json(plan_path)
    if (plan.get("schema_version") != 1 or plan.get("role") != "oa_tof_candidate_run_plan"
            or plan.get("status") != "EXECUTION_READY" or plan.get("run_id") != run_id
            or Path(plan.get("planning_root", "")).resolve() != plan_path.parent.resolve()
            or Path(plan.get("run_root", "")).resolve() != artifact_root / "runs" / run_id
            or [stage["stage_id"] for stage in plan.get("stages", [])] != [
                "comsol_candidate", "simion_candidate", "cad_candidate", "structural_acceptance"]):
        raise ValueError("Candidate preparation is incomplete or has a different identity; use a new run identity")
    entry = plan.get("entry_request", {})
    request_sha256 = sha256(request)
    proposal_sha256 = sha256(proposal)
    if Path(entry.get("path", "")).resolve() != request or entry.get("sha256", "").upper() != request_sha256:
        raise ValueError("Candidate preview request differs from this invocation; use a new run identity")
    if plan.get("run_instance", {}).get("particle_source_seed") != particle_source_seed:
        raise ValueError("Candidate preview particle source seed differs; use a new run identity")
    frozen = _verify_preview_inputs(plan, plan_path)
    if request_sha256 != plan["candidate_inputs"]["design_request.json"]["sha256"].upper():
        raise ValueError("Candidate preview frozen request differs; use a new run identity")
    diff = load_json(frozen["candidate_diff.json"])
    authority = diff["provenance"]["proposal"]
    if (Path(authority["path"]).resolve() != proposal or authority["sha256"].upper() != proposal_sha256
            or proposal_sha256 != plan["candidate_inputs"]["candidate_proposal.json"]["sha256"].upper()):
        raise ValueError("Candidate preview proposal differs; use a new run identity")
    selected = diff["provenance"]["solver_numerics"]
    if selected["sha256"].upper() != plan["candidate_inputs"]["candidate_solver_numerics.json"]["sha256"].upper():
        raise ValueError("Candidate preview numerics provenance is inconsistent")
    if solver_numerics_contract is not None:
        numerics = solver_numerics_contract.resolve(strict=True)
        if Path(selected["path"]).resolve() != numerics or selected["sha256"].upper() != sha256(numerics):
            raise ValueError("Candidate preview explicit solver numerics differ; use a new run identity")
    else:
        original_default = diff["provenance"]["reference_solver_numerics"]
        if (Path(selected["path"]).resolve() != Path(original_default["path"]).resolve()
                or selected["sha256"].upper() != original_default["sha256"].upper()):
            raise ValueError("Candidate preview selected explicit numerics; repeat that original argument or use a new run identity")
    has_campaign = plan.get("campaign_binding") is not None
    if has_campaign != (campaign_table is not None and campaign_selection is not None):
        raise ValueError("Candidate preview campaign selection differs; use a new run identity")
    if has_campaign:
        for name, source in (("experiment_campaign", campaign_table), ("campaign_selection", campaign_selection)):
            if source is None or sha256(source.resolve(strict=True)) != plan["candidate_inputs"][name]["sha256"].upper():
                raise ValueError(f"Candidate preview {name} differs; use a new run identity")
    return plan_path


def prepare_execution(
    request_path: Path,
    run_id: str,
    *,
    particle_source_seed: int,
    science_root: Path,
    artifact_project_root: Path | None = None,
    campaign_table: Path | None = None,
    campaign_selection: Path | None = None,
    solver_numerics_contract: Path | None = None,
) -> Path:
    if not isinstance(particle_source_seed, int):
        raise ValueError("candidate entry requires an explicit integer particle source seed")
    paths = CandidateSciencePaths(science_root)
    identity = validate_run_id(run_id)
    artifact_root = (
        artifact_project_root
        or resolve_run_artifact_root(resolve_workspace_paths(paths.root)["artifact_root"], owner_kind="component", owner_id=PROJECT_ID)
    ).resolve()
    run_root = artifact_root / "runs" / run_id
    if run_root.exists():
        raise FileExistsError(f"candidate run already exists; overwrite is forbidden: {run_root}")
    if (campaign_table is None) != (campaign_selection is None):
        raise ValueError("campaign table and selection must be supplied together")
    request = request_path.resolve(strict=True)
    proposal = _proposal_for_request(request)
    try:
        preview = _existing_preview(artifact_root, run_id, str(identity["stamp"]))
        if preview is not None:
            return _consume_preview(preview, request, proposal, run_id, artifact_root,
                particle_source_seed=particle_source_seed, solver_numerics_contract=solver_numerics_contract,
                campaign_table=campaign_table, campaign_selection=campaign_selection)
    except (OSError, KeyError, TypeError, ValueError) as error:
        raise ValueError(f"Candidate preview cannot be consumed: {error}; use a new run identity for new preparation") from error
    preparation = (
        artifact_root
        / "scratch"
        / f"{identity['stamp']}__cross__candidate-entry-{sha256(request)[:8].lower()}"
    )
    contracts = preparation / "candidate_contracts"
    if preparation.exists():
        raise ValueError(f"Candidate entry preparation is incomplete: {preparation}; use a new run identity")
    numeric_arguments = ({"solver_numerics_contract": solver_numerics_contract}
                         if solver_numerics_contract is not None else {})
    baseline, resolved, diff = write_candidate(proposal, contracts, science_root=science_root, **numeric_arguments)
    _runtime_coverage(request, diff, science_root=science_root)
    runtime_preflight = validate_candidate_runtime(artifact_root, science_root=science_root)
    template = runtime_preflight["template"]
    plan = prepare_candidate_run(
        baseline,
        resolved,
        diff,
        run_id,
        artifact_root,
        particle_source_seed=particle_source_seed,
        simion_template_run=template,
        campaign_table=campaign_table,
        campaign_selection=campaign_selection,
        science_root=science_root,
    )
    plan_path = Path(plan["planning_root"]) / "candidate_workflow_plan.json"
    document = load_json(plan_path)
    stages = document["stages"]
    if [item["stage_id"] for item in stages] != [
        "comsol_candidate",
        "simion_candidate",
        "cad_candidate",
        "structural_acceptance",
    ]:
        raise ValueError("candidate workflow is not the governed fixed linear sequence")
    document["entry_request"] = {
        "path": str(request),
        "sha256": sha256(request),
    }
    plan_path.write_text(
        json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return plan_path


def execute_request(
    request_path: Path,
    run_id: str,
    *,
    simion_executable: Path,
    particle_source_seed: int,
    science_root: Path,
    artifact_project_root: Path | None = None,
    reuse_parent: Path | None = None,
    reuse_through: str | None = None,
    stage_executor: Any = None,
    campaign_table: Path | None = None,
    campaign_selection: Path | None = None,
    pa_producer_handoffs: list[tuple[Path, Path]] | None = None,
    solver_numerics_contract: Path | None = None,
    host_context: dict[str, Any] | None = None,
    artifact_store: ArtifactStore | None = None,
    context: ExecutionContext | None = None,
) -> tuple[Path, dict[str, Any]]:
    executable = simion_executable.resolve(strict=True)
    plan = prepare_execution(
        request_path,
        run_id,
        particle_source_seed=particle_source_seed,
        science_root=science_root,
        artifact_project_root=artifact_project_root,
        campaign_table=campaign_table,
        campaign_selection=campaign_selection,
        solver_numerics_contract=solver_numerics_contract,
    )
    kwargs: dict[str, Any] = {
        "reuse_parent": reuse_parent,
        "reuse_through": reuse_through,
    }
    if pa_producer_handoffs:
        kwargs["pa_producer_handoffs"] = pa_producer_handoffs
    if stage_executor is not None:
        kwargs["stage_executor"] = stage_executor
    return run_candidate_workflow(
        plan,
        str(executable),
        host_context=host_context,
        artifact_store=artifact_store,
        context=context,
        **kwargs,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", type=Path)
    parser.add_argument("--run-id")
    parser.add_argument("--particle-source-seed", type=int)
    parser.add_argument("--science-root", type=Path,
                        help="Explicit OA-TOF science-data root; required for first preparation")
    parser.add_argument("--host-context", type=Path,
                        help="JSON execution context for the public owner; required for execution and postprocessing")
    parser.add_argument("--solver-numerics-contract", type=Path,
                        help="Explicit supported solver numerics data; default unchanged, no Formal qualification")
    parser.add_argument("--resume-finalization", metavar="STORE_RUN_ID",
                        help="Replay an existing Candidate Store stage and outer publication")
    parser.add_argument("--stage-asset-id", help="Native Candidate stage asset used by finalization recovery")
    parser.add_argument("--artifact-root", type=Path, help="ArtifactStore root for execution or recovery")
    parser.add_argument("--simion-exe", type=Path)
    parser.add_argument("--reuse-parent", type=Path)
    parser.add_argument("--reuse-through", choices=REUSABLE_STAGES)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--pa-producer-handoff", type=Path, nargs=2, action="append", metavar=("TRANSACTION", "OWNER_RESULT"))
    parser.add_argument("--campaign-table", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--campaign-selection", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.resume_finalization is not None:
        if any((args.request, args.run_id is not None, args.particle_source_seed is not None, args.simion_exe,
                args.reuse_parent, args.reuse_through, args.dry_run,
                args.pa_producer_handoff, args.campaign_table, args.campaign_selection,
                args.solver_numerics_contract, args.science_root is not None)):
            parser.error("--resume-finalization rejects new scientific inputs")
        if args.stage_asset_id is None or args.artifact_root is None or args.host_context is None:
            parser.error("finalization recovery requires --stage-asset-id, --artifact-root and --host-context")
        from msplatform.workflows.oa_candidate.run_candidate_workflow import recover_candidate_finalization
        try:
            recovered = recover_candidate_finalization(_execution_context(args.host_context),
                artifact_store=ArtifactStore(args.artifact_root), stage_asset_id=args.stage_asset_id,
                store_run_id=args.resume_finalization)
        except (OSError, KeyError, ValueError, CandidateWorkflowError) as exc:
            raise SystemExit(f"OATOF_CANDIDATE=FINALIZATION_FAILED STORE_RUN={args.resume_finalization} ERROR={exc}") from exc
        print(f"OATOF_CANDIDATE=FINALIZED STORE_RUN={args.resume_finalization} STAGE_ASSET={args.stage_asset_id} "
              f"STAGE_RECOVERED={recovered['stage_recovered']} RUN_RECOVERED={recovered['run_recovered']}")
        return
    if args.stage_asset_id is not None:
        parser.error("--stage-asset-id requires --resume-finalization")
    if args.request is None or args.particle_source_seed is None or args.run_id is None:
        parser.error("execution requires --request, --run-id and --particle-source-seed")
    if args.science_root is None:
        parser.error("first preparation requires --science-root")
    if args.dry_run and args.pa_producer_handoff:
        parser.error("PA producer handoff requires execution; it cannot be combined with --dry-run")
    try:
        plan = prepare_execution(
            args.request,
            args.run_id,
            particle_source_seed=args.particle_source_seed,
            science_root=args.science_root,
            campaign_table=args.campaign_table,
            campaign_selection=args.campaign_selection,
            solver_numerics_contract=args.solver_numerics_contract,
        )
        if args.dry_run:
            print(f"OATOF_CANDIDATE=EXECUTION_READY PLAN={plan}")
            return
        if args.simion_exe is None:
            parser.error("execution requires --simion-exe")
        if args.host_context is None or args.artifact_root is None:
            parser.error("execution requires --host-context and --artifact-root")
        simion_executable = args.simion_exe.resolve(strict=True)
        run_root, summary = run_candidate_workflow(
            plan,
            str(simion_executable),
            reuse_parent=args.reuse_parent,
            reuse_through=args.reuse_through,
            pa_producer_handoffs=args.pa_producer_handoff,
            artifact_store=ArtifactStore(args.artifact_root),
            context=_execution_context(args.host_context),
        )
    except CandidateWorkflowInterrupted as exc:
        raise SystemExit(130) from exc
    except CandidateWorkflowTimedOut as exc:
        print(f"OATOF_CANDIDATE=TIMEOUT RUN_ROOT={exc.run_root}", file=sys.stderr)
        raise SystemExit(124) from exc
    except CandidateWorkflowError as exc:
        print(f"OATOF_CANDIDATE=FAIL RUN_ROOT={exc.run_root} ERROR={exc}", file=sys.stderr)
        raise SystemExit(1) from exc
    except (OSError, KeyError, ValueError) as exc:
        raise SystemExit(f"OATOF_CANDIDATE=FAIL_BEFORE_RUN ERROR={exc}") from exc
    print(
        f"OATOF_CANDIDATE=PASS RUN_ROOT={run_root} "
        f"DECISION={summary['candidate_decision']} STORE_RUN={summary['store_run_id']} "
        f"STORE_RUN_PATH={summary['store_run_path']} STAGE_ASSET={summary['store_stage_asset_id']}"
    )


if __name__ == "__main__":
    main()
