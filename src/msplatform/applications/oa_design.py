"""Resolve OA-TOF file inputs and generate or verify resolved geometry."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from msplatform.adapters.simion.tof_geometry import resolve_physical_geometry, derive_simion_geometry
import math
from msplatform.components.single_reflection_oa_tof.geometry_contract import serialized
from msplatform.io.file_identity import canonical_json_sha256, file_sha256 as _sha256
from msplatform.inputs.oa_design import read_proposal_request,validate_design_change,select_oa_design_sources,OA_DESIGN_PROJECT_ID
from msplatform.assembly.models.oa_tof.design_compilation import compile_design_proposal,compile_design_overrides
from msplatform.components.single_reflection_oa_tof.particle_source import validate_particle_source
from msplatform.particle_release.dotnet_gaussian_box_ion11 import write_particle_source
from msplatform.inputs.design_request import validate_request
from msplatform.contracts.artifact_naming import validate_run_id
from msplatform.execution.resources.workspace_paths import resolve_run_artifact_root,resolve_workspace_paths
from msplatform.io.manifest_records import file_record
from msplatform.contracts.machine_contracts import load_json,sha256,validate_schema
from msplatform.results.simion_layout_registration import read_layout_registration,OA_LAYOUT_KIND

PROJECT_ROOT = Path(__file__).resolve().parents[1] / "components/single_reflection_oa_tof"
BASELINE_PATH = PROJECT_ROOT / "config/baseline.json"
MODE_PATH = PROJECT_ROOT / "config/modes/current_design.json"
NUMERICS_PATH = PROJECT_ROOT / "config/solver_numerics.json"
RESOLVED_PATH = PROJECT_ROOT / "config/resolved_geometry.json"


def _materialize_oa_ion11_source(parameters, *, validate_existing):
    """Reuse the single deterministic OA ION11 writer and validator."""
    if validate_existing:
        return validate_particle_source(**parameters)
    return write_particle_source(**parameters, validator=validate_particle_source)


def prepare_oa_ion11_source(
    *, source_path: Path, particle_count: int, mass_amu: float, charge: int,
    energy_mean_ev: float, energy_std_ev: float, half_width_xyz_mm: tuple[float, float, float],
    center_xyz_mm: tuple[float, float, float], seed: int,
    allow_nonstandard_diagnostic_count: bool = False, validate_existing: bool = False,
    validation_report: Path | None = None,
) -> dict[str, Any]:
    """Admit an explicit standalone OA source generation or read-only validation."""
    if particle_count not in (100, 1000) and not allow_nonstandard_diagnostic_count:
        raise ValueError("Standard particle count must be N=100 or N=1000; use the explicit diagnostic override otherwise")
    if validate_existing and validation_report is None:
        raise ValueError("--validate-existing requires --validation-report")
    if not validate_existing and validation_report is not None:
        raise ValueError("--validation-report requires --validate-existing")
    parameters = dict(source_path=source_path, particle_count=particle_count, mass_amu=mass_amu,
        charge=charge, energy_mean_ev=energy_mean_ev, energy_std_ev=energy_std_ev,
        half_width_xyz_mm=half_width_xyz_mm, center_xyz_mm=center_xyz_mm, seed=seed)
    if validation_report is None:
        return _materialize_oa_ion11_source(parameters, validate_existing=False)

    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.io.file_identity import guarded_file_identity

    if validation_report.resolve() == source_path.resolve() or (validation_report.exists() and source_path.exists()
            and validation_report.samefile(source_path)):
        raise ValueError("validation report aliases the original ION11 source")
    with guarded_file_identity(source_path):
        result = _materialize_oa_ion11_source(parameters, validate_existing=True)
        write_json_atomic(validation_report, dict(sorted(result.items())), allow_nan=False)
    return result


def compile_oa_design_documents(baseline, catalog, overrides, mode, numerics, *, input_identity=None):
    """Compile and resolve one explicit design without touching the filesystem."""
    baseline, changes = compile_design_overrides(baseline, overrides, catalog=catalog)
    identity = {
        "baseline": "compute_input:oa_design_baseline",
        "mode": "compute_input:oa_design_mode",
        "solver_numerics": "compute_input:oa_design_solver_numerics",
        "mode_sha256": hashlib.sha256(serialized(mode).encode("utf-8")).hexdigest().upper(),
        "solver_numerics_sha256": hashlib.sha256(serialized(numerics).encode("utf-8")).hexdigest().upper(),
        **(input_identity or {}),
        "baseline_sha256": hashlib.sha256(serialized(baseline).encode("utf-8")).hexdigest().upper(),
    }
    return baseline, resolve_oatof_contract_documents(baseline, mode, numerics, input_identity=identity), changes


def resolve_oatof_contract_documents(baseline, mode, numerics, *, input_identity):
    """Apply the declared solver numerics to the resolved OA-TOF geometry."""
    from msplatform.components.single_reflection_oa_tof.geometry_contract import (
        _require_exact_keys, _validate_science, resolve_contract_documents,
    )
    _validate_science(baseline, mode)
    _require_exact_keys(numerics, {"schema_version", "role", "comsol", "simion"}, "solver numerics contract")
    if type(numerics["schema_version"]) is not int or numerics["schema_version"] != 1:
        raise ValueError("unsupported solver numerics schema_version; requires integer 1")
    if numerics.get("role") != "oa_tof_solver_numerics":
        raise ValueError("unsupported solver numerics contract")
    if not isinstance(mode.get("particle"), dict) or not isinstance(numerics.get("comsol"), dict) or not isinstance(numerics.get("simion"), dict):
        raise ValueError("contracts are missing required science or solver sections")
    runtime = numerics["comsol"]
    for key in ("routine_reflectron_hmax_mm", "routine_accelerator_hmax_mm", "convergence_accelerator_hmax_mm",
                "fine_output_step_ns", "field_free_output_step_ns"):
        value = runtime.get(key)
        if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
            raise ValueError(f"comsol.{key} must be a finite positive number")
    if runtime.get("solver_steps") not in ("free", "intermediate", "strict"):
        raise ValueError("comsol.solver_steps must be free, intermediate or strict")
    if runtime.get("times_to_store") != "tlist":
        raise ValueError("comsol.times_to_store must be tlist for OA-TOF detector sampling")
    build = numerics["simion"]["geometry_build"]
    marker = numerics["simion"]["detector_marker"]
    if not 0 < marker["capture_depth_mm"] < marker["absorber_thickness_mm"]:
        raise ValueError("detector capture depth must lie inside the numerical absorber")
    if marker["capture_arm_distance_mm"] <= marker["front_margin_z_mm"]:
        raise ValueError("detector capture arm distance must exceed the PA front margin")
    resolved = resolve_contract_documents(baseline, mode, input_identity=input_identity)
    resolved.update(simion_runtime={**numerics["simion"], "routine_particles": mode["particle"]["statistical_count"]},
        simion_geometry_build=build, comsol_runtime=runtime, simion_detector_marker=marker)
    physical = resolve_physical_geometry(resolved)
    face = physical["detector_active_face"]
    if marker["active_plane_z_mm"] != face["center_mm"][2] or marker["active_radius_mm"] != face["radius_mm"]:
        raise ValueError("numerical detector marker differs from the physical detector active face")
    detector_body = physical["simion"]["detector_body"]
    resolved["derived"] = derive_simion_geometry(geometry=resolved["geometry_mm"],
        coordinate=resolved["coordinate_convention"], build=build, marker=marker,
        source=resolved["particle_source"], physical_detector=detector_body)
    return resolved


def _input_label(path: Path, run_role: str, project_root: Path) -> str:
    try:
        return path.resolve().relative_to(project_root.resolve()).as_posix()
    except ValueError:
        return f"run_input:{run_role}"


def resolve_contract(
    baseline_path: Path = BASELINE_PATH,
    mode_path: Path = MODE_PATH,
    numerics_path: Path = NUMERICS_PATH,
    *,
    project_root: Path = PROJECT_ROOT,
) -> dict[str, Any]:
    baseline_path = Path(baseline_path)
    mode_path = Path(mode_path)
    numerics_path = Path(numerics_path)
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    mode = json.loads(mode_path.read_text(encoding="utf-8"))
    numerics = json.loads(numerics_path.read_text(encoding="utf-8"))
    return resolve_oatof_contract_documents(baseline, mode, numerics, input_identity={
        "baseline": _input_label(baseline_path, "candidate_baseline.json", project_root),
        "baseline_sha256": _sha256(baseline_path),
        "mode": _input_label(mode_path, "candidate_science_mode.json", project_root),
        "mode_sha256": _sha256(mode_path),
        "solver_numerics": _input_label(numerics_path, "candidate_solver_numerics.json", project_root),
        "solver_numerics_sha256": _sha256(numerics_path),
    })


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    expected = serialized(resolve_contract())
    current = RESOLVED_PATH.read_text(encoding="utf-8") if RESOLVED_PATH.exists() else ""
    if current != expected:
        raise SystemExit("STALE=config/resolved_geometry.json")
    print("RESOLVED_GEOMETRY=PASS")


if __name__ == "__main__":
    main()


def compile_approved_design(proposal_path: Path, *, science_root: Path) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    paths = select_oa_design_sources(science_root)
    CATALOG_PATH = paths["catalog"]
    ENVELOPE_PATH = paths["envelope"]
    BASELINE_PATH = paths["baseline"]
    NUMERICS_PATH = paths["numerics"]
    proposal_path = proposal_path.resolve()
    proposal,request_path,request=read_proposal_request(proposal_path)
    # Use the installed OA instrument's capability authority, not a discovery index.
    owner = load_json(PROJECT_ROOT / "config/project.json")
    if owner.get("project_id") != OA_DESIGN_PROJECT_ID:
        raise ValueError("installed OA design capability owner differs")
    selection = validate_request(request, (owner,))
    if (selection["status"] == "READY" and request["target"]["preferred_project_id"] is None
            and request["target"]["mode"] is None):
        raise ValueError("design request is not ready for " + OA_DESIGN_PROJECT_ID + ": NEEDS_CLARIFICATION")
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
        formal, proposal["values"], request, catalog=catalog, envelope=envelope)
    report = {
        "schema_version": 2,
        "role": "oa_tof_design_diff",
        "source_proposal_id": proposal["proposal_id"],
        "source_proposal_schema_version": proposal["schema_version"],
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


def write_design_materials(proposal_path: Path, output_dir: Path, *,
                    science_root: Path,
                    solver_numerics_contract: Path | None = None) -> tuple[Path, Path, Path]:
    paths = select_oa_design_sources(science_root)
    candidate, report, _ = compile_approved_design(proposal_path, science_root=science_root)
    numerics_source = (paths["numerics"] if solver_numerics_contract is None else solver_numerics_contract).resolve(strict=True)
    numerics_payload = numerics_source.read_bytes()
    output_dir.mkdir(parents=True, exist_ok=False)
    baseline_path = output_dir / "baseline.json"
    resolved_path = output_dir / "resolved_geometry.json"
    numerics_path = output_dir / "solver_numerics.json"
    report_path = output_dir / "design_diff.json"
    baseline_path.write_text(serialized(candidate), encoding="utf-8", newline="\n")
    # Freeze the selected pure-data contract once; all resolution consumes this
    # copy rather than later external/default values. Validation stays with the
    # existing geometry/numerics resolver and its original policies.
    numerics_path.write_bytes(numerics_payload)
    # These are newly prepared ordinary inputs, not archived vendor evidence.
    # Resolve the same empty-override design directly; no application calls compute.
    compiled_baseline,_=compile_design_overrides(candidate,[],catalog=load_json(paths["catalog"]))
    resolved=resolve_oatof_contract_documents(compiled_baseline,load_json(paths["mode"]),load_json(numerics_path),
        input_identity={
            'baseline':'run_input:baseline.json','mode':'config/modes/current_design.json',
            'solver_numerics':'run_input:solver_numerics.json',
            'mode_sha256':sha256(paths["mode"]),'solver_numerics_sha256':sha256(numerics_path),
            'baseline_sha256':hashlib.sha256(serialized(compiled_baseline).encode('utf-8')).hexdigest().upper()})
    report["provenance"]["solver_numerics"] = {"path": str(numerics_source),
        "sha256": resolved["inputs"]["solver_numerics_sha256"]}
    report["zero_change_reference_reproduction"] = (
        report["zero_change_reference_reproduction"] and
        resolved["inputs"]["solver_numerics_sha256"].upper() ==
        report["provenance"]["reference_solver_numerics"]["sha256"].upper())
    resolved_path.write_text(serialized(resolved), encoding="utf-8")
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return baseline_path, resolved_path, report_path


def _proposal_for_request(request_path: Path) -> Path:
    request = request_path.resolve(strict=True)
    proposal = request.parent / "design_change.json"
    if not proposal.is_file():
        raise ValueError(
            "approved request must be accompanied by design_change.json in the same directory"
        )
    document = load_json(proposal)
    record = document.get("request", {})
    bound = Path(str(record.get("path", "")))
    if not bound.is_absolute():
        bound = (proposal.parent / bound).resolve()
    if bound != request or str(record.get("sha256", "")).upper() != sha256(request):
        raise ValueError("design_change.json does not bind the supplied request")
    return proposal


def _validate_supported_evaluation(request_path: Path, diff_path: Path, *, science_root: Path) -> None:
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


def prepare_design_materials(request_path: Path, run_id: str, *, particle_source_seed: int,
                      layout_reference_path: Path,
                      science_root: Path, artifact_project_root: Path | None = None,
                      point_table: Path | None = None, point_selection: Path | None = None,
                      solver_numerics_contract: Path | None = None) -> dict[str, Any]:
    """Prepare ordinary immutable material records; create no Run, graph or workflow plan."""
    if type(particle_source_seed) is not int:
        raise ValueError("OA evaluation requires an explicit integer particle source seed")
    paths = select_oa_design_sources(science_root)
    identity = validate_run_id(run_id)
    root = (artifact_project_root or resolve_run_artifact_root(
        resolve_workspace_paths(paths["root"])["artifact_root"],owner_kind="component",owner_id=OA_DESIGN_PROJECT_ID)).resolve()
    request = request_path.resolve(strict=True)
    proposal = _proposal_for_request(request)
    point_records = {}
    if (point_table is None) != (point_selection is None):
        raise ValueError("midgrid point table and selection must be supplied together")
    if point_table is not None:
        table_record = file_record(point_table.resolve(strict=True), "required_evidence")
        selection_record = file_record(point_selection.resolve(strict=True), "required_evidence")
        table = load_json(point_table)
        selected = load_json(point_selection)
        validate_schema(table, 'oa_midgrid_point_table.schema.json')
        rows = [row for row in table['points'] if row['point_id'] == selected.get('point_id')]
        if (type(selected.get('schema_version')) is not int or selected['schema_version'] != 1
                or selected.get('role') != 'oa_midgrid_point_selection' or len(rows) != 1
                or selected.get('table_id') != table['table_id'] or selected.get('table_sha256') != table_record['sha256']
                or selected.get('row_sha256') != canonical_json_sha256(rows[0])
                or selected.get('sequence') != rows[0]['sequence'] or selected.get('run_label') != rows[0]['run_label']
                or selected.get('allowed_variation_axes') != table['allowed_variation_axes']
                or selected.get('resource_budget') != table['resource_budget']
                or selected.get('particle_source_seed') != table['fixed_runtime_bindings']['particle_source_seed']
                or selected.get('particle_source_seed') != particle_source_seed or selected.get('run_label') != run_id):
            raise ValueError("midgrid selection differs from the explicit OA point")
        selection_dir = Path(selection_record['path']).parent
        for key, path in (('request', request), ('design_change', proposal)):
            if (path.parent != selection_dir or selected.get(key) != {'path': path.name, 'sha256': sha256(path)}):
                raise ValueError("midgrid selection input differs: " + key)
        point_records = dict(point_table=table_record, point_selection=selection_record)
    layout_reference_path=layout_reference_path.resolve(strict=True)
    registration=read_layout_registration(load_json(layout_reference_path),expected_layout_kind=OA_LAYOUT_KIND)
    directory = root/"scratch"/(str(identity["stamp"])+"__cross__oa-inputs-"+sha256(request)[:8].lower())
    contracts = directory/"contracts"
    if contracts.exists():
        if not (contracts/"design_diff.json").is_file():
            raise ValueError("prepared design materials use retired format; choose a new input label")
        baseline,resolved,diff = (contracts/name for name in
            ("baseline.json","resolved_geometry.json","design_diff.json"))
        report = load_json(diff)
        if (report["provenance"]["request"]["sha256"] != sha256(request)
                or report["provenance"]["proposal"]["sha256"] != sha256(proposal)):
            raise ValueError("prepared OA author inputs changed; use a new input label")
        selected = paths["numerics"] if solver_numerics_contract is None else solver_numerics_contract
        if report["provenance"]["solver_numerics"]["sha256"] != sha256(selected):
            raise ValueError("prepared OA numerics changed; use a new input label")
        _design_material_sources(baseline,resolved,diff)
    else:
        baseline,resolved,diff = write_design_materials(proposal,contracts,science_root=science_root,
            solver_numerics_contract=solver_numerics_contract)
    _validate_supported_evaluation(request,diff,science_root=science_root)
    contract = load_json(resolved)
    source,target = contract["particle_source"],contract["validation_target"]
    if target["mass_amu"] != 524 or target["charge_state"] != 1:
        raise ValueError("original structural evaluation requires 524 Da / +1")
    ion = directory/"source.ion"
    parameters = dict(source_path=ion,particle_count=100,mass_amu=target["mass_amu"],charge=1,
        energy_mean_ev=target["initial_energy_mean_ev"],energy_std_ev=target["initial_energy_sigma_ev"],
        half_width_xyz_mm=tuple(source[f"size_{axis}_mm"]/2 for axis in "xyz"),
        center_xyz_mm=tuple(source[f"center_{axis}_mm"] for axis in "xyz"),seed=particle_source_seed)
    validation = _materialize_oa_ion11_source(parameters, validate_existing=ion.exists())
    validation_path = directory/"source.validation.json"
    if validation_path.exists():
        stored = load_json(validation_path)
        if any(stored.get(key) != validation[key] for key in
               ("source_sha256","generator_sha256","seed","particle_count")):
            raise ValueError("prepared OA source validation changed")
    else:
        validation_path.write_text(json.dumps(validation,indent=2)+"\n",encoding="utf-8",newline="\n")
    records = {name:file_record(path,"required_evidence") for name,path in dict(
        resolved_contract=resolved,baseline=baseline,source_ion=ion,source_validation=validation_path,
        analysis_contract=paths["analysis_contract"],template_iob=registration.data_path("iob"),
        template_con=registration.data_path("con"),template_registration=registration.manifest_location,
        template_reference=layout_reference_path,
        design_request=request,design_proposal=proposal,design_diff=diff).items()}
    return {**records, **point_records}


def _provenance_path(record: dict, base: Path, label: str) -> Path:
    path = Path(record.get("path", ""))
    if not path.is_absolute():
        path = base / path
    path = path.resolve()
    expected = record.get("sha256", "")
    if not path.is_file() or not expected or sha256(path).lower() != expected.lower():
        raise ValueError(f"candidate {label} provenance is missing or changed")
    return path


def _design_material_sources(candidate_baseline: Path, candidate_resolved: Path, candidate_diff: Path) -> dict[str, Path]:
    baseline = candidate_baseline.resolve()
    resolved = candidate_resolved.resolve()
    diff = candidate_diff.resolve()
    report = load_json(diff)
    if type(report.get("schema_version")) is not int or report["schema_version"] != 2 or report.get("role") != "oa_tof_design_diff":
        raise ValueError("candidate diff has an unsupported role")
    provenance = report.get("provenance", {})
    proposal = _provenance_path(provenance.get("proposal", {}), diff.parent, "proposal")
    request = _provenance_path(provenance.get("request", {}), diff.parent, "request")
    proposal_contract = load_json(proposal)
    request_contract = load_json(request)
    numerics = resolved.parent / "solver_numerics.json"
    if not numerics.is_file():
        raise ValueError("candidate solver numerics contract is missing")
    if resolved_source := load_json(resolved):
        inputs = resolved_source.get("inputs", {})
        if inputs.get("solver_numerics_sha256", "").lower() != sha256(numerics).lower():
            raise ValueError("candidate solver numerics and resolved contract hashes do not match")
    validate_design_change(proposal_contract)
    validate_schema(request_contract, "design_request.schema.json")
    proposal_request = proposal_contract["request"]
    proposal_request_path = Path(proposal_request["path"])
    if not proposal_request_path.is_absolute():
        proposal_request_path = proposal.parent / proposal_request_path
    if proposal_request_path.resolve() != request or proposal_request["sha256"].lower() != sha256(request).lower():
        raise ValueError("candidate proposal and request provenance do not match")
    if (
        report.get("source_proposal_id") != proposal_contract["proposal_id"]
        or report.get("source_proposal_schema_version") != proposal_contract["schema_version"]
        or report.get("request_id") != request_contract["request_id"]
    ):
        raise ValueError("candidate diff identity does not match its proposal/request")
    return {
        "baseline.json": baseline,
        "resolved_geometry.json": resolved,
        "solver_numerics.json": numerics,
        "design_diff.json": diff,
        "design_change.json": proposal,
        "design_request.json": request,
    }
