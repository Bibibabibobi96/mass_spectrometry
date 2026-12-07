"""Admit, freeze and publish an explicit same-mesh MR stationary-field candidate."""
from __future__ import annotations
import argparse
from copy import deepcopy
import json
import math
import shutil
from pathlib import Path
from typing import Any
from msplatform.execution.artifact_retention import validate_retention
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.execution.terminal_publication import publish_terminal_state
from msplatform.io.manifest_records import file_record, freeze_file
from msplatform.execution.retention import build_run_manifest
from msplatform.applications.mr_field_authority import derive_reference_field_authority
from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.io.manifest_records import named_manifest_record
from msplatform.results.static_field_lineage import _record
from msplatform.applications.static_field_binding import load_binding
from msplatform.adapters.comsol import corridor_field as _technical
from msplatform.adapters.comsol import resources as _resources
from msplatform.io.strict_json import load_json_object
from msplatform.io.file_identity import publish_new_file
from msplatform.io.cartesian_scalar_grid import CARTESIAN_SCALAR_GRID_FORMAT

def compile_request(request: dict[str, Any]) -> dict[str, Any]:
    """Read sealed small receipts and inherit large model identities by record/size."""
    if request.get("schema_version") != 1 or request.get("role") != "mrtof_same_mesh_field_provider_request":
        raise ValueError("unsupported field provider request")
    if {"candidate_authority", "voltage_authority"}.intersection(request):
        raise ValueError("field provider request cannot supply a derived voltage authority")
    # Optional official launcher override; absence retains the common entry's default.
    if "comsol_allocator" in request and request["comsol_allocator"] not in ("auto", "scalable", "native"):
        raise ValueError("comsol_allocator must be auto, scalable or native")
    binding = load_binding(Path(request["source_binding_path"]))
    manifest = Path(request["source_field_manifest"])
    summary = load_json_object(manifest.with_name("summary.json"))
    source_result = summary["result"]
    if summary["status"] != "success" or not source_result["field_solved"]:
        raise ValueError("source must be a successfully solved field")
    model = Path(summary["model_path"])
    model_record = _record(manifest, model)
    dataset_path = manifest.parent / "results" / "dataset_readback.json"
    dataset = load_json_object(dataset_path)
    _record(manifest, dataset_path)
    if dataset["dataset_type"] != "Solution":
        raise ValueError("source dataset must consume a stored solution")
    export_manifest = Path(binding["export_manifest"])
    export_plan_path, export_plan = _technical._sealed_export_plan(export_manifest, binding["grid"], model, dataset, record=_record, read=load_json_object)
    study_mesh_path = None
    if "active_mesh_tag" in source_result:
        active_mesh_tag = source_result["active_mesh_tag"]
    else:
        # Legacy sealed single-mesh fields already recorded the actual Study binding.
        study_mesh_path = Path(named_manifest_record(load_json_object(manifest)["outputs"], "solver_configured.json",
            "source Study mesh readback", error_type=ModelContractError)["path"])
        _record(manifest, study_mesh_path)
        properties = load_json_object(study_mesh_path)["study_step"]["properties"]
        meshes = [r for r in properties if r["name"] == "mesh"]
        if (len(meshes) != 1 or meshes[0]["read_error"] or len(meshes[0]["value"]) != 2
                or meshes[0]["value"][0] != "geom1"):
            raise ValueError("source Study must bind one recorded geom1 mesh")
        active_mesh_tag = meshes[0]["value"][1]
    if not isinstance(active_mesh_tag, str) or not active_mesh_tag:
        raise ValueError("source active mesh tag must be explicit")
    if "active_mesh_tag" in export_plan and export_plan["active_mesh_tag"] != active_mesh_tag:
        raise ValueError("source scalar export and solved active mesh differ")
    source_authority = load_json_object(manifest.parent / "inputs" / "frozen_input.json")
    source_geometry = load_json_object(manifest.parent / "inputs" / "resolved_geometry.json")
    if source_authority != binding["authority"] or source_geometry != binding["geometry"]:
        raise ValueError("source field geometry/voltage authority differs from scalar binding")
    candidate, mirror_paths = derive_reference_field_authority(request, source_authority)
    validate_retention(request["artifact_retention"])
    if request["resource_threshold_action"] != "warn":
        raise ValueError("this provider uses warning-only resource thresholds")
    for key in ("solve_memory_bytes", "solve_seconds", "artifact_budget_bytes"):
        if not math.isfinite(float(request[key])) or request[key] <= 0:
            raise ValueError(f"positive resource observation budget required: {key}")
    grid = {k: export_plan[k] for k in ("origin_mm", "maximum_mm", "pitch_mm", "dimensions", "point_count", "block_points")}
    grid.update(dataset_tag=dataset["dataset_tag"], solution_tag=dataset["solution_tag"])
    windows = []
    for index, window in enumerate(binding.get("refinement_windows", []), start=1):
        local_manifest = Path(window["export_manifest"])
        path, local_plan = _technical._sealed_export_plan(local_manifest, window["grid"], model, dataset, record=_record, read=load_json_object)
        if local_plan.get("active_mesh_tag", active_mesh_tag) != active_mesh_tag:
            raise ValueError("source refinement window and solved active mesh differ")
        local_grid = {k: local_plan[k] for k in grid}
        windows.append(dict(name=window["name"], active_box_mm=window["active_box_mm"],
                            export_manifest=str(local_manifest), source_export_plan=str(path),
                            export_grid=local_grid, receipt_directory=f"windows/window-{index:03d}"))
    return dict(request, source_mph=str(model), source_mph_record=model_record,
                source_model_not_copied_or_rehashed=True, export_grid=grid, refinement_windows=windows,
                active_mesh_tag=active_mesh_tag, source_export_plan=str(export_plan_path),
                source_study_mesh_readback=str(study_mesh_path) if study_mesh_path else None,
                expected_tetrahedra=int(source_result["tetrahedra"]),
                expected_vacuum_domain_count=int(source_result["vacuum_domain_count"]),
                voltage_authority=candidate, source_authority=source_authority,
                mirror_reference_paths=mirror_paths,
                geometry=source_geometry, source_dataset=dataset,
                assembly_manifest=binding["assembly_manifest"], collision_manifest=binding["collision_manifest"])


def resolve_completed_provider(request: dict[str, Any], manifest: Path) -> str | None:
    """Validate one explicitly selected sealed provider; reuse only its full target authority."""
    expected = compile_request(request)
    sealed = load_json_object(manifest)
    if sealed.get("mode") != "same_mesh_ps_field_provider" or sealed.get("status") != "success":
        raise ValueError("completed provider must be a successful same_mesh_ps_field_provider")
    summary_path = manifest.with_name("summary.json")
    plan_path = manifest.parent / "inputs" / "plan.json"
    for path in (summary_path, plan_path):
        _record(manifest, path)
    summary, completed = load_json_object(summary_path), load_json_object(plan_path)
    if summary.get("status") != "success" or not summary.get("field_binding"):
        raise ValueError("completed provider must publish a successful field binding")
    binding_path = Path(summary["field_binding"])
    _record(manifest, binding_path)
    binding = load_binding(binding_path)
    if Path(binding["export_manifest"]).resolve() != manifest.resolve():
        raise ValueError("completed binding must consume the explicitly selected provider")
    for key in ("source_field_manifest", "source_mph", "assembly_manifest", "collision_manifest"):
        if Path(completed[key]).resolve() != Path(expected[key]).resolve():
            raise ValueError(f"completed provider source differs: {key}")
    for key in ("active_mesh_tag", "source_dataset", "export_grid", "expected_tetrahedra",
                "expected_vacuum_domain_count"):
        if completed[key] != expected[key]:
            raise ValueError(f"completed provider source/grid differs: {key}")
    # compile_request already validates the sealed MPH record and actual file size;
    # inherit that record instead of opening or hashing the large model again.
    if any(completed["source_mph_record"][k] != expected["source_mph_record"][k]
           for k in ("bytes", "sha256")):
        raise ValueError("completed provider stored source MPH identity differs")
    source_authority_path = manifest.parent / "inputs" / "source_authority.json"
    _record(manifest, source_authority_path)
    if load_json_object(source_authority_path) != expected["source_authority"] or binding["geometry"] != expected["geometry"]:
        raise ValueError("completed provider source authority/geometry differs")
    for key in ("assembly_manifest", "collision_manifest"):
        if Path(binding[key]).resolve() != Path(expected[key]).resolve():
            raise ValueError(f"completed binding differs: {key}")
    grid_keys = ("origin_mm", "pitch_mm", "dimensions", "dataset_tag", "solution_tag")
    if (any(binding["grid"][k] != expected["export_grid"][k] for k in grid_keys)
            or binding["grid"].get("active_mesh_tag") != expected["active_mesh_tag"]):
        raise ValueError("completed binding base grid/mesh differs")
    windows, planned = binding.get("refinement_windows", []), completed.get("refinement_windows", [])
    if len(windows) != len(expected["refinement_windows"]) or len(planned) != len(windows):
        raise ValueError("completed provider ordered refinement windows differ")
    for window, frozen, wanted in zip(windows, planned, expected["refinement_windows"], strict=True):
        if any(window[k] != wanted[k] or frozen[k] != wanted[k] for k in ("name", "active_box_mm")):
            raise ValueError("completed provider refinement window name/order/box differs")
        local_manifest = Path(window["export_manifest"])
        _record(manifest, local_manifest)
        _, local_plan = _technical._sealed_export_plan(local_manifest, window["grid"],
                                            Path(expected["source_mph"]), expected["source_dataset"], record=_record, read=load_json_object)
        if (frozen["export_grid"] != wanted["export_grid"]
                or any(local_plan[k] != v for k, v in wanted["export_grid"].items())
                or local_plan["active_mesh_tag"] != expected["active_mesh_tag"]
                or window["grid"].get("active_mesh_tag") != expected["active_mesh_tag"]):
            raise ValueError("completed provider refinement window grid/mesh differs")
    fixed = {k:v for k,v in binding["authority"].items() if k != "analyzer_electrode_voltages_v"}
    if fixed != {k:v for k,v in expected["voltage_authority"].items() if k != "analyzer_electrode_voltages_v"}:
        raise ValueError("completed provider fixed voltage/assembly authority differs")
    voltages = binding["authority"]["analyzer_electrode_voltages_v"]
    if len(voltages) != 20 or any(not math.isfinite(float(v)) for v in voltages):
        raise ValueError("completed provider requires twenty finite analyzer voltages")
    return str(binding_path.resolve()) if binding["authority"] == expected["voltage_authority"] else None


def _require_managed_checkpoint(run: Path, session) -> dict[str, Any]:
    """Only the active Store action may use the parent's initialization checkpoint."""
    from msplatform.execution.native_artifact_controls import (
        current_native_artifact_scope, native_stage_writer_for_process,
    )

    scope = current_native_artifact_scope()
    if (run != session.artifact_run_dir or run.name != session.run_id or scope is None
            or native_stage_writer_for_process(scope, run_id=session.run_id, run_directory=run) is None):
        raise ValueError("corridor provider requires its active Store stage writer")
    config_path = run / "run_config.json"
    if any(path.is_symlink() for path in (config_path, run / "run_manifest.json", session.execution_request)):
        raise ValueError("managed corridor checkpoint must use ordinary files")
    config = load_json_object(config_path)
    checkpoint = load_json_object(run / "run_manifest.json")
    request = load_json_object(session.execution_request)
    identity = dict(run_id=run.name, project="multi_reflection_tof", mode="same_mesh_ps_field_provider")
    if (config.get("schema_version") != 2 or checkpoint.get("schema_version") != 2
            or checkpoint.get("role") != "simulation_run_manifest" or checkpoint.get("status") != "checkpoint"
            or checkpoint.get("run_config", {}).get("path") != str(config_path)
            or request.get("schema_version") != 2 or request.get("role") != "managed_stage_request"
            or request.get("payload", {}).get("scientific_child") != identity["mode"]
            or request.get("payload", {}).get("store_managed") is not True
            or config.get("inputs", {}).get("execution_request") != str(session.execution_request)
            or any(any(document.get(key) != value for key, value in identity.items())
                   for document in (config, checkpoint, request.get("stage", {})))):
        raise ValueError("managed corridor checkpoint identity differs")
    return config


def prepare(
    request_path: Path,
    run: Path,
    *,
    repository_root: Path,
    runner_path: Path,
    managed_session=None,
    compiled_plan: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Freeze one explicit request, project runner and installed native closure."""
    managed = managed_session is not None
    if managed:
        config = _require_managed_checkpoint(run, managed_session)
        attempted = (run / "inputs" / name for name in
                     ("plan.json", "request.json", "code", "provider.stdout.log", "corridor.launcher.json"))
        if any(path.exists() or path.is_symlink() for path in attempted):
            raise ValueError("managed corridor provider already has prepared inputs or an attempt")
        if compiled_plan is None or compiled_plan["artifact_retention"] != config["artifact_retention"]:
            raise ValueError("managed corridor provider requires its admitted plan and retention")
        plan = deepcopy(compiled_plan)
    else:
        plan = compile_request(load_json_object(request_path))
        if run.exists() or compiled_plan is not None:
            raise ValueError("prepare requires a new manual run or its active managed Store package")
        if run.parent.name != "runs" or run.parent.parent.name != "multi_reflection_tof":
            raise ValueError("standalone preparation requires an MR project run identity")
        config = dict(inputs={}, parameters={})
    repository_root = repository_root.resolve(strict=True)
    plan.update(
        run_id=run.name,
        run_directory=str(run.resolve()),
        repo_root=str(repository_root),
    )
    sources = {"corridor_field.py": Path(_technical.__file__),
               "mr_corridor_field.py": Path(__file__), "request.json": request_path,
               "source_model_manifest.json": Path(plan["source_field_manifest"]),
               "source_dataset_readback.json": Path(plan["source_field_manifest"]).parent / "results" / "dataset_readback.json"}
    sources["source_export_plan.json"] = Path(plan["source_export_plan"])
    if plan["source_study_mesh_readback"]:
        sources["source_study_mesh_readback.json"] = Path(plan["source_study_mesh_readback"])
    sources.update({name: Path(path) for name, path in plan["mirror_reference_paths"].items()})
    sources["run_corridor_field_provider.ps1"] = runner_path.resolve(strict=True)
    for name in (
        "solve_mr_corridor_field.m",
        "update_corridor_workpoint_voltages.m",
        "export_corridor_scalar_field.m", "sample_scalar_grid_blocks.m",
        "classify_corridor_conductor_voltage.m",
    ):
        sources[name] = _resources.native_resource_path(name)
    if not managed:
        run.mkdir()
    inputs = run / "inputs"
    inputs.mkdir(exist_ok=managed)
    code_root = inputs / "code"
    plan.update(matlab_resource_directory=str(inputs.resolve()),
                python_code_root=str(code_root.resolve()))
    for name, path in sources.items():
        shutil.copyfile(path, inputs / name)
    package_root = Path(_technical.__file__).resolve().parents[3]
    for source in sorted(package_root.joinpath("msplatform").rglob("*")):
        if not source.is_file() or source.suffix not in {".py", ".json", ".m"}:
            continue
        relative = source.relative_to(package_root)
        destination = code_root / "src" / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        freeze_file(source, destination)
    for name, value in (("source_authority.json", plan.pop("source_authority")),
                        ("frozen_input.json", plan.pop("voltage_authority")),
                        ("resolved_geometry.json", plan.pop("geometry"))):
        write_json_atomic(inputs / name, value)
    for window in plan["refinement_windows"]:
        receipt = run / window["receipt_directory"]
        local = receipt / "inputs"
        local.mkdir(parents=True)
        window["output_directory"] = str(local.resolve())
        for name in ("frozen_input.json", "resolved_geometry.json"):
            shutil.copyfile(inputs / name, local / name)
        local_plan = dict(window["export_grid"], source_mph=plan["source_mph"],
                          active_mesh_tag=plan["active_mesh_tag"],
                          source_field_manifest=plan["source_field_manifest"],
                          source_export_manifest=window["export_manifest"],
                          name=window["name"], active_box_mm=window["active_box_mm"])
        write_json_atomic(local / "plan.json", local_plan)
        write_json_atomic(inputs / f"{receipt.name}_source_export_plan.json",
                          load_json_object(Path(window["source_export_plan"])))
        write_json_atomic(inputs / f"{receipt.name}_source_export_manifest.json",
                          load_json_object(Path(window["export_manifest"])))
        # Nested export receipts share the parent run identity and lifecycle owner.
        write_json_atomic(receipt / "run_config.json", dict(schema_version=2,
            run_id=run.name, project="multi_reflection_tof", mode="same_mesh_ps_field_provider",
            artifact_retention=plan["artifact_retention"],
            parameters=local_plan, inputs={p.name:str(p) for p in local.iterdir() if p.is_file()}))
    write_json_atomic(inputs / "plan.json", plan)
    config.update(schema_version=2, run_id=run.name, project="multi_reflection_tof",
                  mode="same_mesh_ps_field_provider", artifact_retention=plan["artifact_retention"])
    config["parameters"] = dict(config.get("parameters", {}), **plan)
    config["inputs"] = dict(config.get("inputs", {}), **{
        p.relative_to(inputs).as_posix(): str(p) for p in inputs.rglob("*") if p.is_file()})
    write_json_atomic(run / "run_config.json", config)
    return {"run_directory": str(run), "status": "prepared_not_executed"}


def samples_product(result, path):
    return dict(schema_version=2, kind="scalar_field_samples", status="complete",
                data=dict(scalar_grid=file_record(path, "required_evidence")),
                metadata={key: result[key] for key in ("scalar_grid_format", "scalar_grid_role", "mask_sha256")})


def finalize(run: Path, *, private_work: Path, managed_session=None) -> dict[str, Any]:
    """Accept only the stopped same-mesh writer; stage every level before publishing any."""
    from msplatform.adapters.comsol.native_execution import require_launcher_completion

    if managed_session is not None:
        _require_managed_checkpoint(run, managed_session)
    elif (run / "run_manifest.json").exists():
        raise ValueError("terminal provider identity cannot be overwritten")
    inputs = run / "inputs"
    plan = load_json_object(inputs / "plan.json")
    usage = load_json_object(inputs / "provider_usage.json")
    result = load_json_object(inputs / "result.json") if (inputs / "result.json").is_file() else None
    windows = plan["refinement_windows"]
    authority = load_json_object(inputs / "frozen_input.json")
    geometry = load_json_object(inputs / "resolved_geometry.json")
    if usage["outcome"] not in {"success", "failed", "interrupted"}:
        raise ValueError("unknown corridor writer outcome")
    status = usage["outcome"]
    exposed = []
    levels = [(inputs, plan["export_grid"], "parent", result)]
    failure = None
    if status == "success":
        try:
            require_launcher_completion(inputs / "corridor.launcher.json", plan["run_id"])
            if "STATUS=PASS" not in (inputs / "bootstrap_report.txt").read_text(
                    encoding="utf-8-sig").splitlines():
                raise ValueError("COMSOL corridor bootstrap failed")
            for index, window in enumerate(windows, start=1):
                local = run / window["receipt_directory"] / "inputs"
                if not _technical._window_completed(local, window, plan, authority, geometry, read=load_json_object):
                    raise ValueError("corridor window receipt differs from the frozen authority: " + window["name"])
                levels.append((local, window["export_grid"], f"window-{index:03d}", load_json_object(local / "result.json")))
            pending = []
            frame_id = geometry["frame_id"]
            for local, grid, label, report in levels:
                target = local / "field_samples.h5"
                if target.exists() or target.is_symlink() or any((local / name).exists()
                            for name in ("field_v.pa", "field_valid.pa")):
                    raise ValueError("unexpected existing corridor scalar payload")
                source = private_work / label
                if source.is_symlink() or not source.is_dir():
                    raise ValueError("corridor scalar wire directory is invalid")
                staged = source / target.name
                metadata = _technical.stage_completed_scalar(staged, wire_root=source, grid=grid,
                    result=report or {}, frame_id=frame_id, active_mesh_tag=plan["active_mesh_tag"])
                pending.append((staged, target, report, metadata))
            for staged, target, _, _ in pending:
                publish_new_file(staged, target)
                exposed.append(target)
            for _, target, report, metadata in pending:
                report.update(metadata, frame_id=frame_id)
                write_json_atomic(target.with_name("result.json"), report)
        except (OSError, KeyError, ValueError) as error:
            status = "failed"
            failure = str(error)
            for target in exposed:
                target.unlink()
    summary = dict(status=status, result=result, usage=usage, publication_failure=failure,
                   field_binding=str(inputs / "field_binding.json") if status == "success" else None,
                   source_mph=plan["source_mph"],source_mph_not_copied_or_rehashed=True,
                   limitations=["Same-grid voltage synchronization, not field convergence or trajectory qualification."])
    receipts = []
    for window in windows:
        receipt = run / window["receipt_directory"]
        local = receipt / "inputs"
        local_summary = dict(status=status, result=load_json_object(local / "result.json")
                             if (local / "result.json").is_file() else None,
                             parent_run=str(run))
        extra = (dict(products=dict(samples=samples_product(local_summary["result"], local / "field_samples.h5")))
                 if status == "success" else None)
        local_manifest = build_run_manifest(receipt / "run_config.json", status,
            software=["COMSOL=6.4", "MATLAB=R2025b"],
            output_paths=[receipt / "summary.json", *[p for p in local.iterdir() if p.is_file()]],
            virtual_documents={receipt / "summary.json":local_summary}, extra_fields=extra)
        receipts.append((receipt, local_summary, local_manifest))
    for receipt, local_summary, local_manifest in receipts:
        publish_terminal_state(receipt, local_summary, local_manifest)
        # A local receipt is only admitted for current use through the sealed parent.
    if status == "success":
        binding = dict(schema_version=2, scalar_grid_format=CARTESIAN_SCALAR_GRID_FORMAT,
            role="mrtof_static_comsol_field_binding", export_manifest=str(run / "run_manifest.json"),
            assembly_manifest=plan["assembly_manifest"], collision_manifest=plan["collision_manifest"])
        if windows:
            binding["refinement_windows"] = [dict(name=w["name"], active_box_mm=w["active_box_mm"],
                export_manifest=str(run / w["receipt_directory"] / "run_manifest.json")) for w in windows]
        write_json_atomic(inputs / "field_binding.json", binding)
    write_json_atomic(run / "summary.json", summary)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request",type=Path)
    parser.add_argument("--run-directory",type=Path)
    parser.add_argument("--repository-root",type=Path)
    parser.add_argument("--runner-path",type=Path)
    parser.add_argument("--resolve-completed-request",type=Path)
    parser.add_argument("--completed-provider-manifest",type=Path)
    args = parser.parse_args()
    if args.resolve_completed_request is not None or args.completed_provider_manifest is not None:
        if (args.resolve_completed_request is None or args.completed_provider_manifest is None
                or args.request is not None or args.run_directory is not None
                or args.repository_root is not None or args.runner_path is not None):
            parser.error("completed resolution requires only --resolve-completed-request and --completed-provider-manifest")
        print(json.dumps({"binding": resolve_completed_provider(load_json_object(args.resolve_completed_request),
                                                               args.completed_provider_manifest)}))
        return
    if args.run_directory is None:
        parser.error("prepare/finalize requires --run-directory")
    if args.request is None or args.repository_root is None or args.runner_path is None:
        parser.error("prepare requires --request, --repository-root and --runner-path")
    print(json.dumps(
        prepare(
            args.request,
            args.run_directory,
            repository_root=args.repository_root,
            runner_path=args.runner_path,
        )
    ))


if __name__ == "__main__":
    main()
