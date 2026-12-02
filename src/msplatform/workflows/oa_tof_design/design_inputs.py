"""Compile approved OA author inputs into immutable calculation materials."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from msplatform.compute.api import calculate
from msplatform.compute.oa_design import OaDesignRequest
from msplatform.components.single_reflection_oa_tof.design_compilation import compile_design_proposal
from msplatform.components.single_reflection_oa_tof.geometry_contract import serialized
from msplatform.components.single_reflection_oa_tof.particle_source import validate_particle_source
from msplatform.particle_release.dotnet_gaussian_box_ion11 import write_particle_source
from msplatform.workflows.design_request import validate_request
from msplatform.workflows.oa_tof_design.science_paths import CandidateSciencePaths, PROJECT_ID
from msplatform.execution.artifact_naming import validate_run_id
from msplatform.execution.resources.workspace_paths import resolve_run_artifact_root, resolve_workspace_paths
from msplatform.io.manifest_records import file_record
from msplatform.contracts.machine_contracts import load_json, sha256, validate_schema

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
    from msplatform.results.oa_simion_template import read_registered_oa_template

    registration = read_registered_oa_template(template, artifact_root)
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
    """Preserve the actual original bounded structural request, without a profile dispatcher."""
    request, diff = load_json(request_path), load_json(diff_path)
    requested = set(request.get("design_variables", []))
    proposed = {item["variable"] for item in diff.get("changed_variables", [])
                if item.get("change_origin") == "proposed"}
    if (requested | proposed) - {"reflectron_midgrid_voltage"}:
        raise ValueError("original structural evaluation supports only reflectron_midgrid_voltage")
    if proposed - requested:
        raise ValueError("candidate proposal changes a variable absent from the approved request")
    if any(item.get("change_origin") not in {"proposed", "derived"}
           for item in diff.get("changed_variables", [])):
        raise ValueError("candidate runtime only accepts explicitly proposed variable changes")


def prepare_execution(request_path: Path, run_id: str, *, particle_source_seed: int,
                      science_root: Path, artifact_project_root: Path | None = None,
                      campaign_table: Path | None = None, campaign_selection: Path | None = None,
                      solver_numerics_contract: Path | None = None) -> dict[str, Any]:
    """Prepare ordinary immutable material records; create no Run, graph or workflow plan."""
    if type(particle_source_seed) is not int:
        raise ValueError("OA evaluation requires an explicit integer particle source seed")
    paths = CandidateSciencePaths(science_root)
    identity = validate_run_id(run_id)
    root = (artifact_project_root or resolve_run_artifact_root(
        resolve_workspace_paths(paths.root)["artifact_root"],owner_kind="component",owner_id=PROJECT_ID)).resolve()
    request = request_path.resolve(strict=True)
    proposal = _proposal_for_request(request)
    registration = validate_candidate_runtime(root,science_root=science_root)["registration"]
    directory = root/"scratch"/(str(identity["stamp"])+"__cross__oa-inputs-"+sha256(request)[:8].lower())
    contracts = directory/"contracts"
    if contracts.exists():
        baseline,resolved,diff = (contracts/name for name in
            ("candidate_baseline.json","candidate_resolved_geometry.json","candidate_diff.json"))
        report = load_json(diff)
        if (report["provenance"]["request"]["sha256"] != sha256(request)
                or report["provenance"]["proposal"]["sha256"] != sha256(proposal)):
            raise ValueError("prepared OA author inputs changed; use a new input label")
        selected = paths.numerics if solver_numerics_contract is None else solver_numerics_contract
        if report["provenance"]["solver_numerics"]["sha256"] != sha256(selected):
            raise ValueError("prepared OA numerics changed; use a new input label")
        _candidate_sources(baseline,resolved,diff)
    else:
        baseline,resolved,diff = write_candidate(proposal,contracts,science_root=science_root,
            solver_numerics_contract=solver_numerics_contract)
    _runtime_coverage(request,diff,science_root=science_root)
    contract = load_json(resolved)
    source,target = contract["particle_source"],contract["validation_target"]
    if target["mass_amu"] != 524 or target["charge_state"] != 1:
        raise ValueError("original structural evaluation requires 524 Da / +1")
    ion = directory/"source.ion"
    parameters = dict(source_path=ion,particle_count=100,mass_amu=target["mass_amu"],charge=1,
        energy_mean_ev=target["initial_energy_mean_ev"],energy_std_ev=target["initial_energy_sigma_ev"],
        half_width_xyz_mm=tuple(source[f"size_{axis}_mm"]/2 for axis in "xyz"),
        center_xyz_mm=tuple(source[f"center_{axis}_mm"] for axis in "xyz"),seed=particle_source_seed)
    validation = (validate_particle_source(**parameters) if ion.exists() else
                  write_particle_source(**parameters,validator=validate_particle_source))
    validation_path = directory/"source.validation.json"
    if validation_path.exists():
        stored = load_json(validation_path)
        if any(stored.get(key) != validation[key] for key in
               ("source_sha256","generator_sha256","seed","particle_count")):
            raise ValueError("prepared OA source validation changed")
    else:
        validation_path.write_text(json.dumps(validation,indent=2)+"\n",encoding="utf-8",newline="\n")
    if (campaign_table is None) != (campaign_selection is None):
        raise ValueError("campaign table and selection must be supplied together")
    records = {name:file_record(path,"required_evidence") for name,path in dict(
        resolved_contract=resolved,baseline=baseline,source_ion=ion,source_validation=validation_path,
        analysis_contract=paths.config("analysis_contract.json"),template_iob=registration["source_iob"],
        template_con=registration["source_con"],template_registration=registration["registration_manifest"],
        design_request=request,design_proposal=proposal,design_diff=diff).items()}
    if campaign_table is not None:
        selected = load_json(campaign_selection)
        if (selected["request"]["sha256"] != sha256(request)
                or selected["proposal"]["sha256"] != sha256(proposal)
                or selected["campaign_sha256"] != sha256(campaign_table)
                or selected["particle_source_seed"] != particle_source_seed
                or selected["candidate_run_id"] != run_id):
            raise ValueError("campaign selection differs from the explicit OA inputs")
        records.update(campaign=file_record(campaign_table,"required_evidence"),
                       campaign_selection=file_record(campaign_selection,"required_evidence"))
    return records




def _provenance_path(record: dict, base: Path, label: str) -> Path:
    path = Path(record.get("path", ""))
    if not path.is_absolute():
        path = base / path
    path = path.resolve()
    expected = record.get("sha256", "")
    if not path.is_file() or not expected or sha256(path).lower() != expected.lower():
        raise ValueError(f"candidate {label} provenance is missing or changed")
    return path

def _candidate_sources(candidate_baseline: Path, candidate_resolved: Path, candidate_diff: Path) -> dict[str, Path]:
    baseline = candidate_baseline.resolve()
    resolved = candidate_resolved.resolve()
    diff = candidate_diff.resolve()
    report = load_json(diff)
    if report.get("role") != "oa_tof_candidate_contract_diff":
        raise ValueError("candidate diff has an unsupported role")
    provenance = report.get("provenance", {})
    proposal = _provenance_path(provenance.get("proposal", {}), diff.parent, "proposal")
    request = _provenance_path(provenance.get("request", {}), diff.parent, "request")
    proposal_contract = load_json(proposal)
    request_contract = load_json(request)
    numerics = resolved.parent / "candidate_solver_numerics.json"
    if not numerics.is_file():
        raise ValueError("candidate solver numerics contract is missing")
    if resolved_source := load_json(resolved):
        inputs = resolved_source.get("inputs", {})
        if inputs.get("solver_numerics_sha256", "").lower() != sha256(numerics).lower():
            raise ValueError("candidate solver numerics and resolved contract hashes do not match")
    validate_schema(proposal_contract, "candidate_proposal.schema.json")
    validate_schema(request_contract, "design_request.schema.json")
    proposal_request = proposal_contract["request"]
    proposal_request_path = Path(proposal_request["path"])
    if not proposal_request_path.is_absolute():
        proposal_request_path = proposal.parent / proposal_request_path
    if proposal_request_path.resolve() != request or proposal_request["sha256"].lower() != sha256(request).lower():
        raise ValueError("candidate proposal and request provenance do not match")
    if (
        report.get("candidate_id") != proposal_contract["candidate_id"]
        or report.get("request_id") != request_contract["request_id"]
    ):
        raise ValueError("candidate diff identity does not match its proposal/request")
    return {
        "candidate_baseline.json": baseline,
        "candidate_resolved_geometry.json": resolved,
        "candidate_solver_numerics.json": numerics,
        "candidate_diff.json": diff,
        "candidate_proposal.json": proposal,
        "design_request.json": request,
    }
