"""Run the governed SIMION-only oaTOF radial-compaction campaign."""

from __future__ import annotations

from msplatform.results.pa_producer_handoffs import plan_pa_producer_handoffs
from msplatform.execution.pa_producer_handoffs import freeze_pa_producer_handoffs
from msplatform.backends.simion.pa_family_cache import select_pa_producer_transaction

import argparse
import copy
import hashlib
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from msplatform.execution.resources import resource_path
from msplatform.execution.resources.workspace_paths import resolve_run_artifact_root
from typing import Any



REPO_ROOT = Path(__file__).resolve().parents[2]
PROJECT_ROOT = REPO_ROOT / "components/single_reflection_oa_tof"
WORKSPACE_ROOT = REPO_ROOT.parent
CONFIG_PATH = PROJECT_ROOT / "config" / "radial_compaction_campaign.json"
BASELINE_PATH = PROJECT_ROOT / "config" / "baseline.json"
NUMERICS_PATH = PROJECT_ROOT / "config" / "solver_numerics.json"
MODE_PATH = PROJECT_ROOT / "config" / "modes" / "current_design.json"
CANDIDATE_RUNTIME_PATH = PROJECT_ROOT / "config" / "candidate_runtime.json"
ARTIFACT_ROOT = resolve_run_artifact_root(
    WORKSPACE_ROOT / "artifacts", owner_kind="component", owner_id="single_reflection_oa_tof_mass_analyzer"
)
PYTHON = Path(sys.executable).resolve()

from msplatform.execution.artifact_naming import validate_run_id
from msplatform.io.file_identity import canonical_json_sha256
from msplatform.execution.inputs import python_import_roots
from msplatform.io.manifest_records import freeze_file
from msplatform.contracts.machine_contracts import load_json, sha256
from msplatform.contracts.particle_count_policy import validate_standard_particle_count
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.execution.retention import verify_record
from msplatform.io.manifest_records import TERMINAL_JOURNAL_NAME, require_completed_terminal_publication
from msplatform.execution.retention import file_record
from msplatform.execution.host_resource_python import run_heavy_function
from msplatform.execution.recovery import WholeUnitReplayUnit, build_whole_unit_replay_plan
from msplatform.adapters.simion.native_completion import require_one_fly_completion
from msplatform.execution.process_observation import run_observed_process
from msplatform.execution.resource_profile import discover_case_resource_profiles
from msplatform.execution.simion_dispatch import plan_simion_case_dispatch
from msplatform.components.single_reflection_oa_tof.design_compilation import compile_design_overrides
from msplatform.workflows.oa_candidate.candidate_source_closure import (
    RELATIVE_PATHS, SCIENCE_RELATIVE_PATHS, freeze_candidate_source_closure, frozen_source_path,
    verify_candidate_source_closure,
)
from msplatform.components.single_reflection_oa_tof.geometry_contract import serialized
from msplatform.applications.oa_design import resolve_oatof_contract_documents
from msplatform.backends.simion.simion_component_pa_plan import COMPONENTS, compile_component_pa_plan, sum_component_commitments
from msplatform.workflows.oa_tof_design.sync_geometry_contract import package_repository_view
from msplatform.workflows.oa_tof_design import radial_analysis as analysis
from msplatform.compute.oa_simion_inputs import SimionInputsRequest, prepare_simion_inputs
from msplatform.components.single_reflection_oa_tof.consumer_routing import verify_routing_coverage
from msplatform.particle_release import dotnet_gaussian_box_ion11 as particle_generator
from msplatform.components.single_reflection_oa_tof.particle_source import validate_particle_source
from msplatform.results.oa_simion_template import read_registered_oa_template
from msplatform.execution.context import execution_context_from_record
from msplatform.execution.native_source_guard import guard_store_manifests
from msplatform.execution.owner import recover_store_stage
from msplatform.execution.retention import declare_science_files
from msplatform.storage import ArtifactStore


MODE_FLAGS = {
    "actual": (0, 0, 0),
    "ideal_stage1": (0, 1, 0),
    "ideal_stage2": (0, 0, 1),
    "ideal_reflectron": (0, 1, 1),
    "ideal_all": (1, 1, 1),
}
PROJECT_ID = "single_reflection_oa_tof_mass_analyzer"
RUN_ROLE = "oatof_radial_compaction_run_config"
FROZEN_INPUTS = (
    "campaign", "baseline", "solver_numerics", "mode", "reference_summary",
    "reference_particles",
    "candidate_runtime", "template_registration_config", "template_registration_summary",
    "template_registration_manifest", "template_registration_report", "template_iob", "template_con",
)
EXTRA_SOURCE_IDS = (
    "src/msplatform/workflows/oa_candidate/radial_compaction.py",
    "src/msplatform/workflows/oa_tof_design/radial_analysis.py",
    "src/msplatform/compute/oa_design.py",
    "src/msplatform/contracts/schemas/simion_batch_continuation.schema.json",
    "src/msplatform/execution/recovery.py",
    "src/msplatform/execution/resource_profile.py",
    "src/msplatform/execution/simion_dispatch.py",
)
# These sources are consumed only after native Fly in this workflow. All other
# closure members, the driver, frozen inputs and solver/runtime remain bound.
ANALYSIS_ONLY_SOURCES = frozenset({
    "src/msplatform/analysis/peak_metrics.py",
    "src/msplatform/analysis/detector_census.py",
    "src/msplatform/adapters/simion/detector_census.py",
    "src/msplatform/workflows/oa_tof_design/solver_diagnostics.py",
    "src/msplatform/analysis/particle_state_comparison.py",
    "src/msplatform/workflows/oa_tof_design/radial_analysis.py",
    "src/msplatform/analysis/spectra/__init__.py",
    "src/msplatform/analysis/spectra/widths.py",
})
PA_PLAN_SOURCE_IDS = tuple(sorted({
    source_id
    for component in COMPONENTS.values()
    for source_id in component[3:]
} | {
    "src/msplatform/adapters/simion/resources/refine_single_pa.lua",
    "src/msplatform/adapters/simion/resources/export_standalone_pa.lua",
    "src/msplatform/adapters/simion/standalone_pa_response_set.py",
}))


def _write_json(path: Path, document: Any) -> None:
    write_json_atomic(path, document)


def _same_flight_dependencies(current: dict[str, Any], parent: dict[str, Any]) -> bool:
    """Compare frozen inputs and all native dependencies, excluding pure analyzers."""
    if {k: v for k, v in current.items() if k != "sources"} != {
        k: v for k, v in parent.items() if k != "sources"
    }:
        return False
    current_sources = {name: value for name, value in current["sources"].items()
                       if name not in ANALYSIS_ONLY_SOURCES}
    parent_sources = {name: value for name, value in parent["sources"].items()
                      if name not in ANALYSIS_ONLY_SOURCES}
    return current_sources == parent_sources


def _read_parent(parent: Path) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Accept only a published predecessor, never a live or historical bare directory."""
    parent = parent.resolve(strict=True)
    require_completed_terminal_publication(parent / "run_manifest.json")
    manifest = load_json(parent / "run_manifest.json")
    config = load_json(parent / "run_config.json")
    summary = load_json(parent / "summary.json")
    if (
        config.get("role") != RUN_ROLE or config.get("recovery_protocol_version") != 1
        or config.get("project") != PROJECT_ID or config.get("run_id") != parent.name
        or manifest.get("role") != "simulation_run_manifest"
        or manifest.get("run_id") != parent.name or manifest.get("project") != PROJECT_ID
        or manifest.get("status") not in {"success", "failed", "interrupted"}
        or summary.get("role") != "oatof_radial_compaction_campaign_summary"
        or summary.get("run_id") != parent.name
        or summary.get("status") != manifest.get("status")
        or summary.get("writers_stopped") is not True
    ):
        raise ValueError("predecessor is not a published radial campaign with stopped writers")
    validate_run_id(parent.name)
    if Path(manifest["run_config"]["path"]).resolve() != parent / "run_config.json":
        raise ValueError("predecessor run_config path differs")
    verify_record("predecessor run_config", manifest["run_config"])
    bound = {Path(item["path"]).resolve(): item for item in manifest["outputs"]}
    summary_record = bound.get(parent / "summary.json")
    if summary_record is None:
        raise ValueError("predecessor summary is not manifest-bound")
    verify_record("predecessor summary", summary_record)
    for name in (*FROZEN_INPUTS, "recovery_context", "execution_source_closure"):
        record = manifest.get("inputs", {}).get(name)
        if not isinstance(record, dict) or Path(record["path"]).resolve() != Path(config["inputs"][name]).resolve():
            raise ValueError(f"predecessor frozen input is not bound: {name}")
        verify_record(f"predecessor {name}", record)
    verify_candidate_source_closure(load_json(Path(config["inputs"]["execution_source_closure"])))
    return config, summary, manifest


def _source_inputs(parent: Path | None, campaign_path: Path | None = None) -> tuple[Any, dict[str, Path]]:
    """Resolve scientific inputs without creating run artifacts."""
    if parent is not None and campaign_path is not None:
        raise ValueError("--resume-from cannot be combined with an explicit --campaign")
    parent_data = _read_parent(parent) if parent is not None else None
    if parent_data:
        source_paths = {name: Path(parent_data[0]["inputs"][name]) for name in FROZEN_INPUTS}
    else:
        campaign_path = Path(campaign_path or CONFIG_PATH).resolve(strict=True)
        campaign = load_json(campaign_path)
        reference_summary, reference_particles = _verify_authorities(campaign)
        source_paths = dict(zip(FROZEN_INPUTS[:6], (
            campaign_path, BASELINE_PATH, NUMERICS_PATH, MODE_PATH,
            reference_summary, reference_particles,
        )))
    campaign = load_json(source_paths["campaign"])
    if (campaign.get("schema_version") != 1
            or campaign.get("role") != "oatof_simion_radial_compaction_campaign"
            or campaign.get("status") != "authorized"):
        raise ValueError("radial-compaction campaign is not an active authorized execution contract")
    if parent_data is None:
        runtime = load_json(CANDIDATE_RUNTIME_PATH)
        if runtime.get("role") != "oa_tof_candidate_runtime":
            raise ValueError("candidate runtime config has an unsupported role")
        template_id = str(runtime.get("simion_template_run_id", ""))
        validate_run_id(template_id)
        registration = read_registered_oa_template(ARTIFACT_ROOT / "runs" / template_id, ARTIFACT_ROOT)
        template = registration["registration_run"]
        source_paths.update({
            "candidate_runtime": CANDIDATE_RUNTIME_PATH,
            "template_registration_config": template / "run_config.json",
            "template_registration_summary": template / "summary.json",
            "template_registration_manifest": registration["registration_manifest"],
            "template_registration_report": template / "simion_layout_runtime_report.txt",
            "template_iob": registration["source_iob"], "template_con": registration["source_con"],
        })
    cases = campaign["radius_screen"] + campaign["ring_count_compensation"]["cases"]
    case_ids = [case["case_id"] for case in cases]
    if (not campaign["radius_screen"] or len(case_ids) != len(set(case_ids))
            or any(not isinstance(key, str) or re.fullmatch(r"[a-z][a-z0-9_]*", key) is None for key in case_ids)):
        raise ValueError("radial campaign requires unique safe case identifiers and a nonempty radius screen")
    validate_standard_particle_count(campaign["fixed_contract"]["particle_count"])
    if any(mode not in MODE_FLAGS for mode in campaign["ideal_field_attribution"]["modes"]):
        raise ValueError("radial campaign requested an unknown existing field diagnostic mode")
    return parent_data, source_paths


def _prepare_execution_request(
    run_id: str, simion_exe: Path, parent: Path | None, dry_run: bool,
    campaign_path: Path | None = None,
    *, pa_producer_handoffs: list[tuple[Path, Path]] | None = None,
) -> dict[str, Any]:
    """Compile every potential case's public PA commitment before creating a run."""
    validate_run_id(run_id)
    if (ARTIFACT_ROOT / "runs" / run_id).exists():
        raise ValueError(f"run output already exists: {ARTIFACT_ROOT / 'runs' / run_id}")
    if dry_run and pa_producer_handoffs:
        raise ValueError("PA handoff options cannot be combined with --dry-run")
    parent_data, sources = _source_inputs(parent, campaign_path)
    science_bytes = {name: sources[name].read_bytes() for name in (
        "campaign", "baseline", "solver_numerics", "mode",
    )}
    campaign, baseline, numerics, mode = [json.loads(science_bytes[name].decode("utf-8-sig"))
                                        for name in science_bytes]
    target = next(row for row in campaign["radius_screen"]
                  if row["case_id"] == campaign["ring_count_compensation"]["target_case_id"])
    cases = campaign["radius_screen"] + [
        {**target, **row} for row in campaign["ring_count_compensation"]["cases"]
    ]
    input_identity = {name: (hashlib.sha256(science_bytes[name]).hexdigest().upper()
                            if name in science_bytes else sha256(path))
                      for name, path in sources.items()}
    source_identity = {
        name: sha256(REPO_ROOT / Path(name).relative_to("src/msplatform"))
        for name in dict.fromkeys((*RELATIVE_PATHS, *EXTRA_SOURCE_IDS))
    }
    plans = {}
    with package_repository_view(PA_PLAN_SOURCE_IDS) as source_root:
        for case in cases:
            _, _, resolved = _compile_case_contract(
                case, baseline, numerics, mode, input_identity["mode"],
                campaign["fixed_contract"]["default_reflectron_mesh_mm"],
            )
            plans[case["case_id"]] = compile_component_pa_plan(
                resolved, repository_root=source_root, simion_exe=simion_exe,
            )
    if any(sha256(sources[name]) != digest for name, digest in input_identity.items()):
        raise ValueError("scientific inputs changed during capacity planning")
    cache_keys = {component["cache_key"] for plan in plans.values()
                  for component in plan["components"] if component["cacheable"]}
    handoff_plan = (plan_pa_producer_handoffs(pa_producer_handoffs, expected_cache_keys=cache_keys,
                                            artifact_root=ARTIFACT_ROOT.parents[1], select_transaction=select_pa_producer_transaction)
                    if pa_producer_handoffs else None)
    dependencies = {parent.resolve()} if parent else set()
    if handoff_plan:
        dependencies.update(Path(path) for path in handoff_plan["protected_paths"])
    # Protect both registered template owners while freezing and any ancestors
    # providing completed units. Never infer an owner from a latest-run search.
    run_base = (ARTIFACT_ROOT / "runs").resolve()
    dependency_inputs = [*sources.values(), *(parent_data[0]["inputs"].values() if parent_data else [])]
    for value in dependency_inputs:
        try:
            relative = Path(value).resolve().relative_to(run_base)
        except ValueError:
            continue
        dependencies.add(run_base / relative.parts[0])
    return {
        "schema_version": 1, "role": "oatof_radial_compaction_execution_request",
        "run_id": run_id, "project": PROJECT_ID,
        "repository_root": str(REPO_ROOT), "artifact_project_root": str(ARTIFACT_ROOT),
        "python_executable": str(Path(sys.executable).resolve()), "simion_exe": str(simion_exe),
        "parent_run_dir": str(parent) if parent else None,
        "campaign_path": None if parent else str(sources["campaign"]), "dry_run": dry_run,
        "scientific_input_sha256": input_identity, "source_sha256": source_identity,
        "input_paths": {name: str(path) for name, path in sources.items()},
        "component_plans": plans, "committed_new_bytes": sum_component_commitments(plans.values()),
        "protected_cache_keys": sorted(cache_keys),
        "dependency_run_dirs": [str(path) for path in sorted(dependencies)],
        "pa_producer_handoffs": handoff_plan,
    }


def _freeze_run(
    run_root: Path, simion_exe: Path, parent: Path | None, *,
    initialized_config: dict[str, Any] | None = None,
    capacity_session_path: Path | None = None,
    campaign_path: Path | None = None,
    execution_request: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Freeze inputs into the owner's initialized package, or a new isolated fixture."""
    if initialized_config is None and run_root.exists():
        raise ValueError(f"run output already exists: {run_root}")
    parent_data, source_paths = _source_inputs(parent, campaign_path)
    context = {
        "schema_version": 1, "role": "oatof_radial_compaction_recovery_context",
        "inputs": {name: sha256(path) for name, path in source_paths.items()},
        "campaign_driver_sha256": sha256(Path(__file__)), "simion_sha256": sha256(simion_exe),
        "python_sha256": sha256(Path(sys.executable)),
    }
    if execution_request is not None and context["inputs"] != execution_request["scientific_input_sha256"]:
        raise ValueError("scientific inputs changed after capacity planning")
    inputs = run_root / "inputs"
    inputs.mkdir(parents=True, exist_ok=initialized_config is not None)
    declared = dict((initialized_config or {}).get("inputs", {}))
    for name, source in source_paths.items():
        target = inputs / "template" / source.name if name in {"template_iob", "template_con"} else inputs / f"{name}{source.suffix}"
        target.parent.mkdir(parents=True, exist_ok=True)
        frozen = freeze_file(source, target)
        if frozen["sha256"] != context["inputs"][name]:
            raise ValueError(f"scientific input changed while freezing: {name}")
        declared[name] = str(target)
    with package_repository_view(SCIENCE_RELATIVE_PATHS) as science_root:
        closure = freeze_candidate_source_closure(
            inputs / "code", ARTIFACT_ROOT, Path(sys.executable), science_root=science_root,
            extra_source_ids=EXTRA_SOURCE_IDS,
        )
    context["sources"] = {row["source_id"]: row["source_sha256"] for row in closure["sources"]}
    if execution_request is not None and context["sources"] != execution_request["source_sha256"]:
        expected = execution_request["source_sha256"]
        changed = {name: [expected.get(name), context["sources"].get(name)]
                   for name in set(expected) | set(context["sources"])
                   if expected.get(name) != context["sources"].get(name)}
        raise ValueError(f"execution sources changed after capacity planning: {changed}")
    if parent_data and not _same_flight_dependencies(context, load_json(Path(parent_data[0]["inputs"]["recovery_context"]))):
        raise ValueError("predecessor frozen execution identity differs; continuation is refused")
    for index, source in enumerate(closure["sources"]):
        declared[f"source_{index:03d}"] = frozen_source_path(closure, source["source_id"])
    closure_path = inputs / "execution_source_closure.json"
    _write_json(closure_path, closure)
    declared["execution_source_closure"] = str(closure_path)
    context_path = inputs / "recovery_context.json"
    _write_json(context_path, context)
    declared["recovery_context"] = str(context_path)
    if execution_request is not None:
        for case_id, plan in execution_request["component_plans"].items():
            plan_path = inputs / f"component_plan_{case_id}.json"
            _write_json(plan_path, plan)
            declared[f"component_plan_{case_id}"] = str(plan_path)
    handoff = None
    if execution_request is not None and execution_request.get("pa_producer_handoffs"):
        handoff = freeze_pa_producer_handoffs(
            run_root, execution_request["pa_producer_handoffs"],
            expected_cache_keys=set(execution_request["protected_cache_keys"]),
            store_capacity=load_json(run_root / "logs/capacity_session.json"),
         select_transaction=select_pa_producer_transaction)
        declared["pa_producer_handoffs"] = handoff["path"]
        for index, record in enumerate(handoff["frozen_input_records"]):
            if record["path"] != handoff["path"]:
                declared[f"pa_producer_handoff_{index:03d}"] = record["path"]
    config = {
        **(initialized_config or {}),
        "schema_version": 2, "role": RUN_ROLE, "recovery_protocol_version": 1,
        "run_id": run_root.name, "project": PROJECT_ID,
        "mode": "simion_radial_compaction", "inputs": declared,
        "context_sha256": canonical_json_sha256(context),
        "parent_run_id": parent.name if parent is not None else None,
        "artifact_retention": copy.deepcopy((initialized_config or {}).get(
            "artifact_retention", {"policy_version": 1, "class": "compact", "reason": None})),
    }
    if handoff is not None:
        config["pa_producer_handoffs"] = {key: handoff[key] for key in ("path", "exists", "bytes", "sha256")}
    if capacity_session_path is not None:
        config["capacity_session_path"] = str(capacity_session_path)
        config["parameters"] = {"lifecycle_stage": "inputs_frozen"}
    _write_json(run_root / "run_config.json", config)
    _write_json(run_root / "summary.json", {
        "status": "running", "run_id": run_root.name, "writers_stopped": False,
    })
    return config


def _plan_replay(run_root: Path, parent: Path, config: dict[str, Any]) -> None:
    """Let the common planner select only published complete native Fly units."""
    parent_config, summary, _ = _read_parent(parent)
    campaign = load_json(Path(config["inputs"]["campaign"]))
    case_ids = {row["case_id"] for row in (
        campaign["radius_screen"] + campaign["ring_count_compensation"]["cases"]
    )}
    records = summary.get("native_units", {})
    units = []
    for case_id in sorted(case_ids):
        for mode in MODE_FLAGS:
            key = f"{case_id}.{mode}"
            record = records.get(key)
            complete = (isinstance(record, dict)
                        and type(record.get("native_returncode")) is int
                        and record["native_returncode"] == 0
                        and record.get("native_splats") == campaign["fixed_contract"]["particle_count"])
            if complete and (
                record.get("case_id") != case_id or record.get("mode") != mode
                or record.get("context_sha256") != parent_config["context_sha256"]
                or record.get("role") != "oatof_radial_compaction_native_unit"
            ):
                raise ValueError(f"predecessor native unit identity differs: {key}")
            paths = tuple(Path(record[name]) for name in ("receipt", "stdout", "stderr", "ion")) if complete else (Path("uncompleted-native-unit"),)
            units.append(WholeUnitReplayUnit(key, paths, complete))
    plan = build_whole_unit_replay_plan(
        predecessor_run_dir=parent, output_dir=run_root / "inputs", units=units,
    )
    config["inputs"]["continuation_plan"] = str(run_root / "inputs" / "simion_whole_unit_replay_plan.json")
    config["continuation_parent_context_sha256"] = parent_config["context_sha256"]
    config["continuation_units"] = {}
    for unit in plan["units"]:
        if unit["action"] != "reuse":
            continue
        record = records[unit["key"]]
        native = load_json(Path(record["receipt"]))
        if any(native.get(name) != record.get(name) for name in (
            "case_id", "mode", "context_sha256", "native_returncode", "stdout", "stderr", "ion",
            "native_splats",
        )):
            raise ValueError(f"predecessor native receipt differs: {unit['key']}")
        config["continuation_units"][unit["key"]] = record["receipt"]
        for artifact in unit["terminal_outputs"]:
            config["inputs"][f"reused_{len(config['inputs']):04d}"] = artifact["path"]
    _write_json(run_root / "run_config.json", config)


def _campaign_outputs(
    run_root: Path, summary: dict[str, Any],
) -> tuple[list[str], list[str]]:
    """Describe scientific outputs for the sole public lifecycle publisher."""
    config_path = run_root / "run_config.json"
    native_units = {}
    for receipt in sorted(run_root.glob("cases/*/results/*_native.json")):
        native = load_json(receipt)
        if (native.get("role") == "oatof_radial_compaction_native_unit"
                and type(native.get("native_returncode")) is int
                and native["native_returncode"] == 0):
            native_units[f"{native['case_id']}.{native['mode']}"] = {
                **native, "receipt": str(receipt),
            }
    summary.update(run_id=run_root.name, native_units=native_units)
    native_paths = {Path(unit[name]).resolve() for unit in native_units.values()
                    for name in ("receipt", "stdout", "stderr", "ion")}
    for path in native_paths:
        if not path.is_file():
            raise ValueError(f"completed native unit output is missing: {path}")
    inputs = {Path(value).resolve() for value in load_json(config_path)["inputs"].values()}
    outputs = [path for path in run_root.rglob("*") if path.is_file()
               and path.resolve() not in inputs
               and path.name not in {"run_manifest.json", "run_config.json", TERMINAL_JOURNAL_NAME}]
    return [str(path) for path in outputs], [str(path) for path in sorted(native_paths)]


def _record_phase(run_root: Path, stage: str) -> None:
    _write_json(run_root / "summary.json", {
        "status": "running", "run_id": run_root.name, "active_stage": stage,
        "writers_stopped": False,
    })


def _verify_authorities(config: dict[str, Any]) -> tuple[Path, Path]:
    for key, path in (("baseline", BASELINE_PATH), ("solver_numerics", NUMERICS_PATH)):
        if sha256(path) != config["authorities"][key]["sha256"]:
            raise ValueError(f"radial campaign authority is stale: {key}")
    reference = config["authorities"]["reference_result"]
    reference_root = ARTIFACT_ROOT / "runs" / reference["run_id"]
    summary = reference_root / reference["relative_path"]
    particles = reference_root / reference["particle_relative_path"]
    if sha256(summary) != reference["sha256"]:
        raise ValueError("radial campaign reference summary changed")
    if sha256(particles) != reference["particle_sha256"]:
        raise ValueError("radial campaign reference particle table changed")
    return summary, particles


def _assert_only_allowed_changes(
    baseline: dict[str, Any], candidate: dict[str, Any], *, allow_ring_counts: bool,
    allowed_geometry_keys: set[str] | None = None,
) -> None:
    left, right = copy.deepcopy(baseline), copy.deepcopy(candidate)
    allowed_geometry_keys = allowed_geometry_keys or set()
    for document in (left, right):
        geometry = document["geometry_mm"]
        for key in {"bore_r", "ring_outer_r", "flight_tube_r"} | allowed_geometry_keys:
            geometry.pop(key)
        if allow_ring_counts:
            document["rings"].pop("stage1_count")
            document["rings"].pop("stage2_count")
        # This is a generated accelerator-envelope coordinate.  Older baseline
        # contracts predate the field; candidate compilation now materializes
        # it without changing any radial-compaction design freedom.
        document.get("geometry_derivation", {}).get("accelerator", {}).pop(
            "outer_envelope_min_z_mm", None
        )
    if left != right:
        raise ValueError("candidate changed a non-authorized geometry, source, voltage or solver value")


def _overrides(case: dict[str, Any]) -> list[dict[str, Any]]:
    values = [
        ("reflectron_bore_radius", case["bore_radius_mm"], "mm"),
        ("reflectron_ring_outer_radius", case["ring_outer_radius_mm"], "mm"),
        (
            "reflectron_shield_inner_radius",
            case["shared_shield_inner_radius_mm"],
            "mm",
        ),
    ]
    if "stage1_count" in case:
        values.extend(
            [
                ("reflectron_stage1_electrode_count", case["stage1_count"], "count"),
                ("reflectron_stage2_electrode_count", case["stage2_count"], "count"),
            ]
        )
    if "ring_thickness_mm" in case:
        values.append(
            ("reflectron_ring_thickness", case["ring_thickness_mm"], "mm")
        )
    return [
        {"variable": variable, "value": value, "unit": unit}
        for variable, value, unit in values
    ]


def _compile_case_contract(
    case: dict[str, Any], baseline: dict[str, Any], numerics: dict[str, Any],
    mode: dict[str, Any], mode_sha256: str, default_mesh: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Share the same governed case compilation before admission and execution."""
    candidate, _ = compile_design_overrides(baseline, _overrides(case), catalog=load_json(PROJECT_ROOT / "config/design_variables.json"))
    _assert_only_allowed_changes(
        baseline, candidate, allow_ring_counts="stage1_count" in case,
        allowed_geometry_keys={
            "ring_thickness", "shield_bore_z_max", "shield_outer_z_max"
        }
        if "ring_thickness_mm" in case else set(),
    )
    numerics = copy.deepcopy(numerics)
    numerics["simion"]["geometry_build"]["reflectron"]["cell_axial_mm"] = float(
        default_mesh["axial"]
    )
    numerics["simion"]["geometry_build"]["reflectron"]["cell_radial_mm"] = float(
        default_mesh["radial"]
    )
    if "reflectron_cell_axial_mm" in case:
        numerics["simion"]["geometry_build"]["reflectron"]["cell_axial_mm"] = float(
            case["reflectron_cell_axial_mm"]
        )
    resolved = resolve_oatof_contract_documents(candidate, mode, numerics, input_identity={
        "baseline": "run_input:candidate_baseline.json",
        "baseline_sha256": hashlib.sha256(serialized(candidate).encode("utf-8")).hexdigest().upper(),
        "mode": "run_input:candidate_science_mode.json", "mode_sha256": mode_sha256,
        "solver_numerics": "run_input:candidate_solver_numerics.json",
        "solver_numerics_sha256": hashlib.sha256(serialized(numerics).encode("utf-8")).hexdigest().upper(),
    })
    return candidate, numerics, resolved


def _prepare_case(
    case: dict[str, Any], run_root: Path, baseline: dict[str, Any], seed: int,
    default_mesh: dict[str, Any], *, particle_count: int,
) -> dict[str, Any]:
    case_root = run_root / "cases" / case["case_id"]
    contracts = case_root / "contracts"
    baseline_path = contracts / "candidate_baseline.json"
    resolved_path = contracts / "candidate_resolved_geometry.json"
    numerics_path = contracts / "candidate_solver_numerics.json"
    if case_root.exists():
        raise ValueError(f"case output already exists; use a new run identity: {case_root}")
    run_config_path = run_root / "run_config.json"
    run_config = load_json(run_config_path) if run_config_path.is_file() else {}
    frozen = run_config.get("inputs", {})
    mode_path = Path(frozen.get("mode", MODE_PATH))
    candidate, numerics, resolved = _compile_case_contract(
        case, baseline, load_json(Path(frozen.get("solver_numerics", NUMERICS_PATH))),
        load_json(mode_path), sha256(mode_path), default_mesh,
    )
    contracts.mkdir(parents=True)
    _write_json(baseline_path, candidate)
    _write_json(numerics_path, numerics)
    resolved_path.write_text(serialized(resolved), encoding="utf-8")
    prepared = case_root / "prepared"
    verify_routing_coverage(load_json(PROJECT_ROOT / "config/candidate_consumers.json"),
                            load_json(PROJECT_ROOT / "config/design_variables.json"))
    prepare_simion_inputs(SimionInputsRequest(resolved, prepared, seed))
    validate_standard_particle_count(particle_count)
    source, target = resolved["particle_source"], resolved["validation_target"]
    ion = run_root / "inputs/particle_sources" / (case["case_id"] + ".ion")
    validation = particle_generator.write_particle_source(
        source_path=ion, particle_count=particle_count, mass_amu=target["mass_amu"], charge=1,
        energy_mean_ev=target["initial_energy_mean_ev"], energy_std_ev=target["initial_energy_sigma_ev"],
        half_width_xyz_mm=tuple(source[f"size_{axis}_mm"] / 2 for axis in "xyz"),
        center_xyz_mm=tuple(source[f"center_{axis}_mm"] for axis in "xyz"), seed=seed,
        validator=validate_particle_source)
    _write_json(Path(str(ion) + ".validation.json"), validation)
    return {
        **case,
        "case_root": case_root,
        "baseline_path": baseline_path,
        "resolved_path": resolved_path,
        "text_dir": prepared / "simion",
        "simion_dir": case_root / "simion",
        "source_ion": file_record(ion),
        "run_id": run_root.name,
        "context_sha256": run_config.get("context_sha256"),
        "continuation_parent_context_sha256": run_config.get("continuation_parent_context_sha256"),
        "capacity_session_path": run_config.get("capacity_session_path"),
        "store_capacity_session_path": str(run_root / "logs/capacity_session.json"),
        "component_plan_path": frozen.get(f"component_plan_{case['case_id']}"),
        "replay_units": {
            mode: Path(receipt) for key, receipt in run_config.get("continuation_units", {}).items()
            for case_id, mode in [key.rsplit(".", 1)] if case_id == case["case_id"]
        },
        "pa_build_seconds": None,
    }


def _observe_operation(
    command: list[str], *, cwd: Path, stdout: Path, stderr: Path,
    receipt_path: Path, operation_id: str, resource_release_id: str | None,
    warning_seconds: float | None = None,
) -> tuple[Any, int | None]:
    """Record actual process observations for the public owner's final proof check."""
    receipt = {"schema_version": 1, "role": "oatof_execution_observation",
               "operation": {"operation_id": operation_id,
                             "observation": {"exit_confirmed": False, "returncode": None},
                             "resource_release_id": resource_release_id}}
    _write_json(receipt_path, receipt)
    try:
        result, peak = run_observed_process(command, cwd=cwd, stdout=stdout, stderr=stderr,
                                            warning_seconds=warning_seconds)
    except BaseException as failure:
        receipt["operation"]["observation"] = {
            "exit_confirmed": getattr(failure, "observed_process_exit_confirmed", False) is True,
            "returncode": getattr(failure, "observed_process_returncode", None),
        }
        try:
            _write_json(receipt_path, receipt)
        except BaseException as recording_error:
            failure.add_note(f"Process observation recording failed: {recording_error}")
        raise
    receipt["operation"]["observation"] = {"exit_confirmed": True, "returncode": result.returncode}
    _write_json(receipt_path, receipt)
    return result, peak


def _managed_process_observation(receipt: Any) -> dict[str, Any]:
    """Project a recorded actual-worker proof without replacing native facts."""
    record = receipt if isinstance(receipt, dict) else {}
    code = record.get("exit_code")
    confirmed = (
        type(record.get("schema_version")) is int and record["schema_version"] == 1
        and record.get("role") == "repository_managed_python_completion"
        and all(record.get(key) is True for key in (
            "ownership_confirmed", "worker_exit_confirmed", "launcher_exit_confirmed",
            "stdout_drained", "stderr_drained",
        ))
        and all(type(record.get(key)) is int and record[key] > 0 for key in (
            "launcher_process_id", "worker_process_id", "worker_started_at_utc_ticks",
        ))
        and type(code) is int
    )
    return {"exit_confirmed": confirmed, "returncode": code if type(code) is int else None}


def _builder_writer_operations(build: dict[str, Any], case_id: str) -> list[dict[str, Any]]:
    """Keep operation and actual helper facts separate under the same owner."""
    operations = []
    for item in build["operations"]:
        prefix = f"{case_id}.{item['operation_id']}"
        process = item["observation"]
        for suffix, observation in (
            ("process", {key: process.get(key) for key in ("exit_confirmed", "returncode")}),
            ("worker", _managed_process_observation(item.get("managed_process_completion"))),
        ):
            operations.append({"operation_id": f"{prefix}.{suffix}", "observation": observation,
                               "resource_release_id": f"build:{case_id}"})
    return operations


def _build_case(
    case: dict[str, Any], *, simion_exe: Path, template_iob: Path,
    seed: int, run_id: str, particle_count: int,
) -> None:
    if case.get("build_complete") is True:
        return
    verify_record("radial prepared particle source", case["source_ion"])
    run_config = load_json(case["case_root"].parents[1] / "run_config.json")
    builder = Path(frozen_source_path(
        load_json(Path(run_config["inputs"]["execution_source_closure"])),
        "src/msplatform/adapters/simion/resources/build_oatof_simion_runtime.ps1",
    ))
    logs = case["case_root"] / "logs"
    command = [
        "pwsh.exe", "-NoProfile", "-File", str(builder),
        "-SimionExe", str(simion_exe),
        "-OutputDir", str(case["simion_dir"]),
        "-ArtifactProjectRoot", str(ARTIFACT_ROOT),
        "-TemplateIob", str(template_iob),
        "-RunId", run_id,
        "-ContractPath", str(case["resolved_path"]),
        "-CandidateBaselinePath", str(case["baseline_path"]),
        "-CandidateTextDir", str(case["text_dir"]),
        "-StoreCapacitySessionPath", str(case["store_capacity_session_path"]),
        "-ContextSha256", case["context_sha256"],
        "-ComponentPlanPath", str(case["component_plan_path"]),
        "-ParticleCount", str(particle_count),
        "-SourceIonPath", str(case["source_ion"]["path"]),
        "-CompletionPath", str(logs / "build_completion.json"),
        "-ParticleSeed", str(seed),
        "-DeferRunFinalization",
    ]
    if handoff_path := run_config["inputs"].get("pa_producer_handoffs"):
        command.extend(["-ProducerHandoffPath", handoff_path])
    started = time.perf_counter()
    completed, _ = _observe_operation(
        command, cwd=REPO_ROOT, stdout=logs / "pa_build.log", stderr=logs / "pa_build.stderr.log",
        receipt_path=case["case_root"] / "results/build_operation.json",
        operation_id=f"{case['case_id']}.build", resource_release_id=f"build:{case['case_id']}",
        warning_seconds=1800,
    )
    case["pa_build_seconds"] = time.perf_counter() - started
    if completed.returncode:
        raise RuntimeError(f"PA build failed ({completed.returncode}); see {logs / 'pa_build.stderr.log'}")
    build = load_json(logs / "build_completion.json")
    if (build.get("schema_version") != 1 or build.get("role") != "oatof_component_build_completion"
            or build.get("run_id") != run_id or build.get("context_sha256") != case["context_sha256"]):
        raise ValueError("PA build completion identity differs")
    operations = _builder_writer_operations(build, case["case_id"])
    stopped = bool(operations) and all(item["observation"]["exit_confirmed"] is True for item in operations)
    if not stopped or any(item["observation"]["returncode"] != 0 for item in operations):
        error = RuntimeError(f"PA build native/helper completion failed; see {logs / 'build_completion.json'}")
        error.observed_process_exit_confirmed = stopped
        raise error
    case["build_complete"] = True


def _run_guarded_flight(
    case: dict[str, Any], mode: str, command: list[str], stdout: Path, stderr: Path,
) -> tuple[int, int | None, float]:
    """Consume the PA guard's separate native and actual Python worker facts."""
    run_root = case["case_root"].parents[1]
    config = load_json(run_root / "run_config.json")
    closure = load_json(Path(config["inputs"]["execution_source_closure"]))
    wrapper = frozen_source_path(closure,
        "src/msplatform/adapters/simion/resources/run_candidate_flight.ps1")
    request_path = case["case_root"] / "results" / f"{mode}_flight_request.json"
    process_receipt = case["case_root"] / "results" / f"{mode}_process_result.json"
    observation_path = case["case_root"] / "results" / f"{mode}_native_operation.json"
    _write_json(request_path, {
        "schema_version": 1, "role": "oatof_candidate_flight_request",
        "executable": command[0], "argv": command[1:], "cwd": str(case["simion_dir"]),
        "stdout": str(stdout), "stderr": str(stderr), "result_receipt": str(process_receipt),
        "warning_seconds": 1800, "context_sha256": case["context_sha256"],
        "run_id": case["run_id"], "case_id": case["case_id"], "mode": mode,
    })
    completed, _ = _observe_operation(
        ["pwsh.exe", "-NoProfile", "-File", wrapper, "-ExecutionRequestPath", str(request_path),
         "-RuntimeReceiptPath", str(case["simion_dir"] / "simion_runtime_receipt.json"),
         "-StoreCapacitySessionPath", str(case["store_capacity_session_path"]),
         "-PythonExe", str(PYTHON), "-RepositoryRoot", str(REPO_ROOT)],
        cwd=REPO_ROOT, stdout=stdout.with_name(f"{mode}_owner.log"),
        stderr=stderr.with_name(f"{mode}_owner.stderr.log"), receipt_path=observation_path,
        operation_id=f"{case['case_id']}.{mode}.native", resource_release_id=case.get("_resource_release_id"),
        warning_seconds=1800,
    )
    observation = load_json(observation_path)
    observation["operation"]["observation"] = {"exit_confirmed": False, "returncode": None}
    _write_json(observation_path, observation)
    try:
        receipt = load_json(process_receipt)
        managed = receipt.get("managed_process_completion", {})
        managed_observation = _managed_process_observation(managed)
        if (
            receipt.get("schema_version") != 1 or receipt.get("role") != "oatof_candidate_flight_process_result"
            or any(receipt.get(key) != value for key, value in {
                "run_id": case["run_id"], "case_id": case["case_id"], "mode": mode,
                "context_sha256": case["context_sha256"],
            }.items())
            or receipt.get("native_exit_confirmed") is not True
            or type(receipt.get("native_returncode")) is not int
            or managed_observation["exit_confirmed"] is not True
        ):
            raise ValueError("guarded Fly has no matching complete native/worker observation")
    except BaseException as failure:
        failure.observed_process_exit_confirmed = False
        raise
    observation["operation"]["observation"] = {
        "exit_confirmed": True, "returncode": receipt["native_returncode"],
    }
    _write_json(observation_path, observation)
    if completed.returncode or managed["exit_code"]:
        failure = RuntimeError(f"guarded Fly owner failed (owner={completed.returncode}, worker={managed['exit_code']}); see {stderr.with_name(f'{mode}_owner.stderr.log')}")
        failure.observed_process_exit_confirmed = True
        failure.observed_process_returncode = receipt["native_returncode"]
        raise failure
    return (receipt["native_returncode"], receipt["native_peak_working_set_bytes"],
            receipt["native_elapsed_seconds"])


def _fly(case: dict[str, Any], mode: str, simion_exe: Path, particle_count: int,
          trajectory_quality: int) -> dict[str, Any]:
    accel, stage1, stage2 = MODE_FLAGS[mode]
    logs = case["case_root"] / "logs"
    results = case["case_root"] / "results"
    log = logs / f"{mode}.log"
    error = logs / f"{mode}.stderr.log"
    summary_path = results / f"{mode}_summary.json"
    native_path = results / f"{mode}_native.json"
    if summary_path.exists() or native_path.exists():
        raise ValueError("native unit output already exists; continuation requires a new run")
    reused = case.get("replay_units", {}).get(mode)
    native = load_json(reused) if reused else None
    ion = Path(native["ion"]) if native else case["simion_dir"] / f"oatof_comsol_524amu_gaussian_N{particle_count}.ion"
    command = [
        str(simion_exe), "--default-num-particles", str(particle_count),
        "--nogui", "fly", "--trajectory-quality", str(trajectory_quality),
        "--retain-trajectories", "0", "--particles", str(ion),
        "--adjustable", f"trajectory_quality={trajectory_quality}",
        "--adjustable", f"ideal_accel_enable={accel}",
        "--adjustable", f"ideal_refl_stage1_enable={stage1}",
        "--adjustable", f"ideal_refl_stage2_enable={stage2}",
        "--adjustable", "trajectory_log_enable=1",
        str(case["simion_dir"] / "oatof_ideal_grounded.iob"),
    ]
    if native:
        if (
            native.get("case_id") != case["case_id"] or native.get("mode") != mode
            or native.get("context_sha256") != case.get("continuation_parent_context_sha256", case["context_sha256"])
            or type(native.get("native_returncode")) is not int or native["native_returncode"] != 0
            or native.get("role") != "oatof_radial_compaction_native_unit"
            or native.get("particle_count") != particle_count
            or native.get("native_splats") != particle_count
            or native.get("trajectory_quality") != trajectory_quality
        ):
            raise ValueError("native unit does not match the frozen flight request")
        log, error = Path(native["stdout"]), Path(native["stderr"])
        elapsed = None
        reused_flight = True
        resource_profile = native["resource_profile"]
    else:
        if log.exists() or error.exists():
            raise ValueError("partial native logs require a new run and whole-unit replay")
        resource_identity = _case_resource_identity(case, ion, particle_count, trajectory_quality)
        native_returncode, peak_working_set_bytes, elapsed = _run_guarded_flight(case, mode, command, log, error)
        try:
            if native_returncode != 0:
                raise RuntimeError(f"command failed ({native_returncode}); see {error}")
            with log.open("r", encoding="utf-8-sig") as stream:
                completion = require_one_fly_completion(stream)
            if completion.splats != particle_count:
                raise ValueError("native Fly completion does not cover the frozen particle population")
        except BaseException as failure:
            failure.observed_process_exit_confirmed = True
            failure.observed_process_returncode = native_returncode
            raise
        reused_flight = False
        resource_profile = {
            "resource_identity": resource_identity,
            "per_batch_peak_working_set_bytes": peak_working_set_bytes,
        }
        native = {
            "schema_version": 1, "role": "oatof_radial_compaction_native_unit",
            "native_returncode": native_returncode,
            "native_splats": completion.splats,
            "case_id": case["case_id"], "mode": mode,
            "context_sha256": case["context_sha256"],
            "particle_count": particle_count, "trajectory_quality": trajectory_quality,
            "stdout": str(log), "stderr": str(error), "ion": str(ion),
            "flight_seconds": elapsed, "resource_profile": resource_profile,
        }
    # Publish the native completion before analysis. A later analysis failure
    # can replay this whole unit only after the run manifest binds its bytes.
    try:
        _write_json(native_path, {
            **native, "run_id": case["run_id"],
            "context_sha256": case["context_sha256"],
            "reused_from_receipt": str(reused) if reused else None,
        })
    except BaseException as failure:
        failure.observed_process_exit_confirmed = True
        failure.observed_process_returncode = 0
        raise
    try:
        return analysis.analyze_flight(case, mode, log, ion, particle_count, elapsed, reused_flight, resource_profile)
    except BaseException as failure:
        # Analysis is in-process; the native unit above is already complete.
        failure.observed_process_exit_confirmed = True
        failure.observed_process_returncode = native["native_returncode"]
        raise


def _case_resource_identity(
    case: dict[str, Any], ion: Path, particle_count: int, trajectory_quality: int,
) -> dict[str, Any]:
    """Identify the complete SIMION input that determines one case's memory use."""
    input_identity = {
        "iob_sha256": sha256(case["simion_dir"] / "oatof_ideal_grounded.iob"),
        "ion_sha256": sha256(ion),
        "particle_count": particle_count,
        "trajectory_quality": trajectory_quality,
    }
    encoded = json.dumps(input_identity, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {
        "solver": "SIMION",
        "field_kind": "electrostatic",
        "oatof_numerical_profile_id": "radial_compaction",
        "trajectory_quality_profile_id": f"explicit-{trajectory_quality}",
        "case_input_sha256": hashlib.sha256(encoded).hexdigest().upper(),
    }


def _case_profile(result: dict[str, Any]) -> dict[str, Any] | None:
    profile = result.get("resource_profile")
    if not isinstance(profile, dict):
        return None
    identity = profile.get("resource_identity")
    peak = profile.get("per_batch_peak_working_set_bytes")
    if not isinstance(identity, dict) or isinstance(peak, bool) or not isinstance(peak, int) or peak < 1:
        return None
    return {"resource_identity": identity, "per_batch_peak_working_set_bytes": peak}


def _bind_frozen_execution_context(
    run_config_path: Path, execution_request_path: Path,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Bind every freshly imported worker to the same frozen execution authority."""
    global ARTIFACT_ROOT, PYTHON
    request = load_json(execution_request_path)
    config = load_json(run_config_path)
    payload = request["payload"]
    artifact_root = Path(payload["artifact_project_root"]).resolve()
    run_root = run_config_path.resolve(strict=True).parent
    closure = load_json(Path(config["inputs"]["execution_source_closure"]))
    selected_python = Path(closure["runtime"]["python_executable"]).resolve(strict=True)
    verify_candidate_source_closure(closure)
    if Path(particle_generator.__file__).resolve() != Path(frozen_source_path(
            closure, "src/msplatform/particle_release/dotnet_gaussian_box_ion11.py")).resolve():
        raise ValueError("radial particle generator differs from its frozen implementation")
    if Path(validate_particle_source.__code__.co_filename).resolve() != Path(frozen_source_path(
            closure, "src/msplatform/components/single_reflection_oa_tof/particle_source.py")).resolve():
        raise ValueError("radial particle validator differs from its frozen implementation")
    if (request.get("role") != "run_artifact_workflow_request" or request.get("schema_version") != 1
            or payload.get("project") != PROJECT_ID or payload.get("run_id") != run_root.name
            or config.get("role") != RUN_ROLE or config.get("project") != PROJECT_ID
            or config.get("run_id") != run_root.name or run_root.parent.name != "runs"
            or execution_request_path.resolve() != run_root / "inputs/execution_request.json"
            or Path(config["inputs"]["execution_request"]).resolve() != execution_request_path.resolve()
            or selected_python != Path(sys.executable).resolve()
            or Path(closure["runtime"]["python_executable"]).resolve() != selected_python
            or Path(closure["runtime"]["candidate_artifact_root"]).resolve() != artifact_root
            or Path(__file__).resolve() != Path(frozen_source_path(closure, EXTRA_SOURCE_IDS[0])).resolve()):
        raise ValueError("radial worker does not match the frozen execution authority")
    resource_state = request.get("paths", {}).get("host_resource_state_path", "")
    if not resource_state or not Path(resource_state).is_absolute():
        raise ValueError("frozen worker requires the managed stage's absolute shared scheduler path")
    ARTIFACT_ROOT, PYTHON = run_root.parent.parent, selected_python
    return config, request


def _bind_pool_execution_context(cases: list[dict[str, Any]]) -> None:
    run_roots = {case["case_root"].resolve().parents[1] for case in cases}
    if len(run_roots) != 1:
        raise ValueError("one flight pool requires one frozen run authority")
    run_root = run_roots.pop()
    config, _ = _bind_frozen_execution_context(run_root / "run_config.json", run_root / "inputs/execution_request.json")
    if any(case.get("run_id") != config["run_id"] or case.get("context_sha256") != config["context_sha256"]
           or case["case_root"].resolve() != run_root / "cases" / case["case_id"] for case in cases):
        raise ValueError("flight pool case differs from its frozen run identity")


def _run_parallel_flights(
    cases: list[dict[str, Any]], mode: str, simion_exe: Path,
    particle_count: int, trajectory_quality: int,
    known_profiles: list[dict[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Execute only the case wave chosen by the shared resource scheduler."""
    if cases:
        _bind_pool_execution_context(cases)
    outputs: dict[str, dict[str, Any]] = {}
    pending = list(cases)
    profiles: list[dict[str, Any]] = list(known_profiles or [])
    for case in list(pending):
        if mode in case.get("replay_units", {}):
            outputs[case["case_id"]] = _fly(case, mode, simion_exe, particle_count, trajectory_quality)
            existing = _case_profile(outputs[case["case_id"]])
            if existing is not None:
                profiles.append(existing)
            pending.remove(case)
    while pending:
        descriptors = []
        for case in pending:
            ion = case["simion_dir"] / f"oatof_comsol_524amu_gaussian_N{particle_count}.ion"
            descriptors.append({
                "case_id": case["case_id"],
                "resource_identity": _case_resource_identity(
                    case, ion, particle_count, trajectory_quality
                ),
            })
        dispatch = plan_simion_case_dispatch(
            descriptors,
            {"solver": "SIMION", "field_kind": "electrostatic"},
            profiles,
        )
        selected_ids = [item["case_id"] for item in dispatch["waves"][0]["cases"]]
        selected = [case for case in pending if case["case_id"] in selected_ids]
        # This executor makes no resource decision: it receives exactly the
        # wave already chosen by msplatform.execution.simion_dispatch.
        failure: BaseException | None = None
        exit_unconfirmed = False
        with ThreadPoolExecutor(max_workers=len(selected)) as pool:
            futures = {
                pool.submit(
                    _fly, case, mode, simion_exe, particle_count, trajectory_quality
                ): case["case_id"]
                for case in selected
            }
            for future in as_completed(futures):
                case_id = futures[future]
                try:
                    outputs[case_id] = future.result()
                except BaseException as error:
                    if failure is None:
                        failure = error
                    else:
                        failure.add_note(f"Concurrent case {case_id} failed: {type(error).__name__}: {error}")
                    exit_unconfirmed |= getattr(error, "observed_process_exit_confirmed", False) is not True
                    continue
                observed = _case_profile(outputs[case_id])
                if observed is not None:
                    profiles.append(observed)
                print(f"FLIGHT=PASS CASE={case_id} MODE={mode}", flush=True)
        if failure is not None:
            failure.observed_process_exit_confirmed = not exit_unconfirmed
            raise failure
        pending = [case for case in pending if case["case_id"] not in selected_ids]
    return outputs


def _profiles_from_results(results: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Return only observed, usable resource profiles from completed case results."""
    return [profile for result in results.values() if (profile := _case_profile(result)) is not None]


def _maximum_profiles(*groups: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Collapse repeated observations to the safest peak for each exact input."""
    selected: dict[str, dict[str, Any]] = {}
    for group in groups:
        for profile in _profiles_from_results(group):
            key = json.dumps(profile["resource_identity"], sort_keys=True)
            existing = selected.get(key)
            if (
                existing is None
                or profile["per_batch_peak_working_set_bytes"]
                > existing["per_batch_peak_working_set_bytes"]
            ):
                selected[key] = profile
    return [selected[key] for key in sorted(selected)]


def _run_flight_stage(
    cases: list[dict[str, Any]], mode: str, simion_exe: Path, count: int, quality: int,
    profiles: list[dict[str, Any]], resource_releases: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Retain the real whole-pool owner's completion receipt even on failure."""
    if all(mode in case.get("replay_units", {}) for case in cases):
        return _run_parallel_flights(cases, mode, simion_exe, count, quality, profiles)
    receipt: dict[str, Any] = {}
    release_id = f"flight:{len(resource_releases)}:{mode}"
    resource_releases.append({"release_id": release_id, "completion_receipt": receipt})
    for case in cases:
        case["_resource_release_id"] = release_id
    return run_heavy_function(
        "msplatform.workflows.oa_candidate.radial_compaction",
        "_run_parallel_flights", cases, mode, simion_exe, count, quality, profiles,
        completion_receipt=receipt,
    )


def _execute_campaign(
    run_root: Path, run_config: dict[str, Any], simion_exe: Path, *, dry_run: bool,
) -> dict[str, Any]:
    config = load_json(Path(run_config["inputs"]["campaign"]))
    baseline = load_json(Path(run_config["inputs"]["baseline"]))
    reference_metrics = analysis.canonical_metrics(Path(run_config["inputs"]["reference_particles"]))
    seed = int(config["fixed_contract"]["particle_source_seed"])
    count = int(config["fixed_contract"]["particle_count"])
    quality = int(config["fixed_contract"]["trajectory_quality"])
    default_mesh = config["fixed_contract"]["default_reflectron_mesh_mm"]
    resource_releases: list[dict[str, Any]] = []
    run_config["_resource_releases"] = resource_releases
    _record_phase(run_root, "prepare_cases")
    primary = [
        _prepare_case(case, run_root, baseline, seed, default_mesh, particle_count=count)
        for case in config["radius_screen"]
    ]
    if dry_run:
        print(f"RADIAL_COMPACTION=DRY_RUN CASES={len(primary)} ROOT={run_root}")
        return {"schema_version": 1, "role": "oatof_radial_compaction_plan_summary",
                "status": "success", "dry_run": True, "cases": len(primary)}

    def build(case: dict[str, Any]) -> None:
        if case.get("build_complete") is True:
            return
        _build_case(case, simion_exe=simion_exe, template_iob=Path(run_config["inputs"]["template_iob"]),
                    seed=seed, run_id=run_root.name, particle_count=count)

    for case in primary:
        if "actual" in case["replay_units"]:
            continue
        _record_phase(run_root, f"pa_build:{case['case_id']}")
        build(case)
        ion = case["simion_dir"] / f"oatof_comsol_524amu_gaussian_N{count}.ion"
        if sha256(ion) != config["fixed_contract"]["particle_table_sha256"]:
            raise ValueError(f"candidate source differs from reference: {case['case_id']}")
        print(f"PA_BUILD=PASS CASE={case['case_id']}", flush=True)

    persisted_profiles = discover_case_resource_profiles(ARTIFACT_ROOT / "runs")
    _record_phase(run_root, "actual_flights_and_analysis")
    actual = _run_flight_stage(
        primary, "actual", simion_exe, count, quality, persisted_profiles, resource_releases,
    )
    resolution_reference = float(reference_metrics["mass_resolution"])
    acceptance = config["acceptance"]

    def passes(result: dict[str, Any]) -> bool:
        diagnostics = result["diagnostics"]
        metrics = result["canonical_peak_metrics"]
        return (
            diagnostics["Hit"] / diagnostics["Emitted"]
            >= acceptance["minimum_hit_fraction"]
            and metrics["mass_resolution"] / resolution_reference
            >= acceptance["minimum_resolution_ratio_to_reference"]
            and metrics["significant_kde_modes"]
            <= acceptance["maximum_significant_kde_modes"]
        )

    failed = [case for case in primary if not passes(actual[case["case_id"]])]
    ideal: dict[str, dict[str, dict[str, Any]]] = {}
    if config["ideal_field_attribution"]["execute_for_failed_radius_cases"]:
        for mode in config["ideal_field_attribution"]["modes"]:
            _record_phase(run_root, f"{mode}_flights_and_analysis")
            for case in failed:
                if mode not in case["replay_units"]:
                    build(case)
            ideal[mode] = _run_flight_stage(
                failed, mode, simion_exe, count, quality,
                persisted_profiles + _profiles_from_results(actual), resource_releases,
            ) if failed else {}

    target_id = config["ring_count_compensation"]["target_case_id"]
    target = next(case for case in primary if case["case_id"] == target_id)
    compensation: list[dict[str, Any]] = []
    compensation_results: dict[str, dict[str, Any]] = {}
    compensation_ideal: dict[str, dict[str, dict[str, Any]]] = {}
    if (
        config["ring_count_compensation"]["execute_when_target_fails"]
        and not passes(actual[target_id])
        and actual[target_id]["diagnostics"]["Hit"]
        / actual[target_id]["diagnostics"]["Emitted"]
        >= acceptance["minimum_hit_fraction"]
        and ideal.get("ideal_reflectron", {})
        .get(target_id, {})
        .get("canonical_peak_metrics", {})
        .get("mass_resolution", 0.0)
        >= 0.95 * resolution_reference
    ):
        _record_phase(run_root, "compensation_builds")
        for ring_case in config["ring_count_compensation"]["cases"]:
            merged = {
                **{key: target[key] for key in (
                    "bore_radius_mm", "ring_outer_radius_mm",
                    "shared_shield_inner_radius_mm"
                )},
                **ring_case,
            }
            candidate = _prepare_case(merged, run_root, baseline, seed, default_mesh, particle_count=count)
            if "actual" not in candidate["replay_units"]:
                build(candidate)
            compensation.append(candidate)
            print(f"PA_BUILD=PASS CASE={candidate['case_id']}", flush=True)
        _record_phase(run_root, "compensation_actual_flights_and_analysis")
        compensation_results = _run_flight_stage(
            compensation, "actual", simion_exe, count, quality, persisted_profiles, resource_releases,
        )
        diagnostic_ids = set(
            config["ring_count_compensation"].get(
                "ideal_field_diagnostic_case_ids", []
            )
        )
        diagnostic_cases = [
            case for case in compensation if case["case_id"] in diagnostic_ids
        ]
        missing_diagnostic_ids = diagnostic_ids - {
            case["case_id"] for case in diagnostic_cases
        }
        if missing_diagnostic_ids:
            raise ValueError(
                "unknown compensation ideal-field case: "
                + ", ".join(sorted(missing_diagnostic_ids))
            )
        for mode in config["ideal_field_attribution"]["modes"]:
            _record_phase(run_root, f"compensation_{mode}_flights_and_analysis")
            for case in diagnostic_cases:
                if mode not in case["replay_units"]:
                    build(case)
            compensation_ideal[mode] = _run_flight_stage(
                diagnostic_cases, mode, simion_exe, count, quality,
                persisted_profiles + _profiles_from_results(compensation_results), resource_releases,
            )

    _record_phase(run_root, "campaign_analysis")
    rows = []
    for case in primary + compensation:
        result = (actual if case in primary else compensation_results)[case["case_id"]]
        metrics = result["canonical_peak_metrics"]
        rows.append(
            {
                "case_id": case["case_id"],
                "shared_shield_inner_radius_mm": case["shared_shield_inner_radius_mm"],
                "instrument_outer_radius_mm": case["shared_shield_inner_radius_mm"]
                + config["fixed_contract"]["fixed_shield_wall_mm"],
                "bore_radius_mm": case["bore_radius_mm"],
                "ring_outer_radius_mm": case["ring_outer_radius_mm"],
                "stage1_count": case.get("stage1_count", baseline["rings"]["stage1_count"]),
                "stage2_count": case.get("stage2_count", baseline["rings"]["stage2_count"]),
                "ring_thickness_mm": case.get(
                    "ring_thickness_mm", baseline["geometry_mm"]["ring_thickness"]
                ),
                "reflectron_cell_axial_mm": case.get(
                    "reflectron_cell_axial_mm",
                    config["fixed_contract"]["default_reflectron_mesh_mm"]["axial"],
                ),
                "hit": result["diagnostics"]["Hit"],
                "mass_resolution": metrics["mass_resolution"],
                "resolution_ratio_to_reference": metrics["mass_resolution"] / resolution_reference,
                "significant_kde_modes": metrics["significant_kde_modes"],
                "accepted": passes(result),
                "pa_build_seconds": case["pa_build_seconds"],
                "flight_seconds": result["flight_seconds"],
            }
        )
    accepted = [row for row in rows if row["accepted"]]
    best = min(accepted, key=lambda row: row["instrument_outer_radius_mm"]) if accepted else None
    summary = {
        "schema_version": 1,
        "role": "oatof_radial_compaction_campaign_summary",
        "status": "success",
        "reference": {
            "mass_resolution": resolution_reference,
            "significant_kde_modes": reference_metrics["significant_kde_modes"],
            "instrument_outer_radius_mm": baseline["geometry_mm"]["flight_tube_r"]
            + baseline["geometry_mm"]["flight_tube_wall"],
        },
        "best_accepted_case": best,
        "cases": rows,
        "ideal_field_results": ideal,
        "compensation_ideal_field_results": compensation_ideal,
        "simion_case_resource_profiles": _maximum_profiles(
            actual,
            compensation_results,
            *ideal.values(),
            *compensation_ideal.values(),
        ),
        "fixed_contract_verified": True,
        "shared_shield_radius_and_wall_verified": True,
    }
    return summary


def _execute_frozen_campaign(
    run_config_path: Path, capacity_session_path: Path,
    execution_request_path: Path, completion_path: Path,
) -> None:
    """Private worker loaded from the recorded code root, consuming frozen inputs."""
    run_config, request = _bind_frozen_execution_context(run_config_path, execution_request_path)
    payload = request["payload"]
    run_root = run_config_path.parent
    parent = Path(payload["parent_run_dir"]) if payload["parent_run_dir"] else None
    simion_exe, dry_run = Path(payload["simion_exe"]), payload["dry_run"]
    failure = None
    try:
        if parent is not None:
            _plan_replay(run_root, parent, run_config)
        count = int(load_json(Path(run_config["inputs"]["campaign"]))["fixed_contract"]["particle_count"])
        validate_standard_particle_count(count)
        summary = _execute_campaign(run_root, run_config, simion_exe, dry_run=dry_run)
    except BaseException as error:
        failure = error
        summary = {
            "schema_version": 1, "role": "oatof_radial_compaction_campaign_summary",
            "status": "interrupted" if isinstance(error, (KeyboardInterrupt, SystemExit)) else "failed",
            "failure_stage": load_json(run_root / "summary.json").get("active_stage", "continuation_plan"),
            "error": f"{type(error).__name__}: {error}",
        }
    try:
        output_paths, required_paths = _campaign_outputs(run_root, summary)
        operations = [load_json(path)["operation"]
                      for path in sorted(run_root.glob("cases/*/results/*_operation.json"))]
        if failure is not None and getattr(failure, "observed_process_exit_confirmed", None) is False:
            operations.append({"operation_id": "unconfirmed-worker", "observation": {
                "exit_confirmed": False, "returncode": getattr(failure, "observed_process_returncode", None)},
                "resource_release_id": None})
        releases = list(run_config.get("_resource_releases", []))
        for path in sorted(run_root.glob("cases/*/logs/build_completion.json")):
            build = load_json(path)
            case_id = path.parents[1].name
            if (build.get("role") != "oatof_component_build_completion" or build.get("schema_version") != 1
                    or build.get("run_id") != run_root.name or build.get("context_sha256") != run_config["context_sha256"]):
                raise ValueError("PA build completion identity differs")
            release_id = f"build:{case_id}"
            observation = load_json(path.parents[1] / "results/build_operation.json")["operation"]["observation"]
            releases.append({"release_id": release_id, "completion_receipt": {
                "bridge_process_exit_confirmed": observation["exit_confirmed"],
                "bridge_process_returncode": observation["returncode"], "host_release": build["host_release"],
            }})
            operations.extend(_builder_writer_operations(build, case_id))
        completion = {
            "schema_version": 1, "role": "oatof_radial_compaction_science_result",
            "run_id": run_root.name, "project": PROJECT_ID,
            "execution_request": file_record(execution_request_path),
            "run_config": file_record(run_config_path),
            "status": summary["status"], "summary": summary,
            "output_paths": output_paths, "required_output_paths": required_paths,
            "retention_preserve_paths": [],
            "manifest_extra_fields": {},
            "writer_completion": {"operations": operations,
                                  "resource_releases": releases},
            "exception": ({"type": type(failure).__name__, "module": type(failure).__module__,
                           "message": str(failure), "notes": list(getattr(failure, "__notes__", []))}
                          if failure is not None else None),
        }
        _write_json(completion_path, completion)
    except BaseException as recording_error:
        if failure is not None:
            failure.add_note(f"Radial completion recording failed: {type(recording_error).__name__}: {recording_error}")
            raise failure
        raise
    if failure is not None:
        raise failure


def _validate_radial_writer(writer: dict[str, Any]) -> None:
    from msplatform.execution.owner import validate_writer_completion
    operations = writer["operations"]
    validate_writer_completion(writers_stopped=True,
        expected_operation_ids=tuple(row["operation_id"] for row in operations),
        operations=operations, resource_releases=writer["resource_releases"],
        powershell_owner=True, require_process_identity=False)


def _radial_action(session: Any, *, request: dict[str, Any], artifact_store: Any) -> dict[str, Any]:
    try:
        return _radial_science_action(session, request=request, artifact_store=artifact_store)
    finally:
        declare_science_files(session)


def _radial_science_action(session: Any, *, request: dict[str, Any], artifact_store: Any) -> dict[str, Any]:
    """Run the frozen radial worker and return science to the managed Store stage."""
    payload = request["payload"]
    run_root = session.artifact_run_dir
    host_state = session.context.host_state_path
    if not host_state.is_absolute() or not host_state.is_file():
        raise ValueError("radial execution requires an absolute shared scheduler path")
    capacity_path = run_root / "logs/capacity_session.json"
    config = _freeze_run(run_root, Path(payload["simion_exe"]).resolve(strict=True),
        Path(payload["parent_run_dir"]).resolve(strict=True) if payload["parent_run_dir"] else None,
        initialized_config=load_json(session.run_config), capacity_session_path=capacity_path,
        campaign_path=Path(payload["campaign_path"]) if payload["campaign_path"] else None,
        execution_request=payload)
    closure = load_json(Path(config["inputs"]["execution_source_closure"]))
    code_root = Path(closure["code_root"])
    science_path = session.result_dir / "radial_science.json"
    if science_path.exists():
        raise ValueError("radial science result must be new for this run")
    worker = (
        "from pathlib import Path; import sys; "
        "from msplatform.workflows.oa_candidate.radial_compaction "
        "import _execute_frozen_campaign; _execute_frozen_campaign(*(Path(p) for p in sys.argv[1:]))"
    )
    wait_path = run_root / "logs/frozen_execution_wait.json"
    from msplatform.execution.processes import ProcessExecutionError
    receipt = None
    worker_failure = None
    try:
        receipt = session.run_process("radial_science", executable=session.context.python_executable,
            arguments=["-B", "-c", worker, str(session.run_config), str(capacity_path),
                       str(session.execution_request), str(science_path)],
            role="SIMION", stage="campaign", limits=None,
            environment={"PYTHONPATH": os.pathsep.join(python_import_roots(code_root)),
                         "PYTHONDONTWRITEBYTECODE": "1"},
            immutable_input_records=[file_record(session.execution_request, "required_evidence")])
    except ProcessExecutionError as error:
        receipt = error.receipt
        worker_failure = error
        _write_json(wait_path, {"managed_process": receipt, "error": str(error)})
    else:
        _write_json(wait_path, {"managed_process": receipt, "error": None})
    if not science_path.is_file():
        detail = ""
        for log in sorted(run_root.glob("logs/operation_*.stderr.log")):
            detail += log.read_text(encoding="utf-8", errors="replace")[-4000:]
        if worker_failure is not None:
            raise worker_failure
        raise RuntimeError(f"Frozen radial execution returned no science result; see operation logs: {detail}")
    exit_code = receipt["observation"]["exit_code"]
    science = load_json(science_path)
    if (science.get("role") != "oatof_radial_compaction_science_result"
            or science.get("run_id") != run_root.name or science.get("project") != PROJECT_ID):
        raise ValueError("Frozen radial science identity differs")
    if exit_code and science.get("status") not in {"failed", "interrupted"}:
        raise ValueError("Frozen radial success contradicts its actual worker exit")
    try:
        _validate_radial_writer(science["writer_completion"])
    except BaseException as validation_error:
        if science.get("exception") is None:
            raise
        error = RuntimeError(str(science["exception"].get("message") or validation_error))
        error.add_note(f"Radial writer validation also failed: {validation_error}")
        raise error from validation_error
    summary = dict(science["summary"], writers_stopped=True,
        failure_type=(science.get("exception") or {}).get("type"))
    outputs = list(dict.fromkeys([*science["output_paths"], str(wait_path), str(science_path)]))
    required = [path for path in science["required_output_paths"] if Path(path).is_relative_to(run_root)]
    return dict(status=science["status"], summary=summary, output_paths=outputs,
        required_output_paths=required, retention_preserve_paths=[], manifest_extra_fields={})


def run_radial_compaction(run_id: str, simion_exe: Path, *, parent: Path | None = None,
        dry_run: bool = False, campaign_path: Path | None = None,
        pa_producer_handoffs: list[tuple[Path, Path]] | None = None,
        artifact_store: Any = None, context: Any = None) -> dict[str, Any]:
    """Run one radial campaign under an explicit Store and managed context."""
    from functools import partial
    from msplatform.execution.completion import no_particle_batch_completion_api
    from msplatform.execution.context import ExecutionContext
    from msplatform.execution.owner import run_managed_stage, standalone_native_store
    if artifact_store is None or not isinstance(context, ExecutionContext):
        raise ValueError("radial execution requires an explicit ArtifactStore and ExecutionContext")
    planning_artifact_root = ARTIFACT_ROOT
    payload = _prepare_execution_request(run_id, simion_exe, parent, dry_run,
        campaign_path=campaign_path, pa_producer_handoffs=pa_producer_handoffs)
    policy_path = resource_path("artifact_capacity_policy.json")
    commitment = (load_json(policy_path)["light_evidence_budget_bytes"]
                  if dry_run else payload["committed_new_bytes"])
    host_context = {"workspace": str(context.workspace), "python_executable": str(context.python_executable),
        "host_state_path": str(context.host_state_path), "policy_path": str(context.policy_path)}
    request = {
        "schema_version": 1, "role": "run_artifact_workflow_request",
        "repository_root": str(REPO_ROOT), "python_executable": str(context.python_executable),
        "host_context": host_context,
        "package": {"project": PROJECT_ID, "run_id": run_id, "mode": "simion_radial_compaction",
            "artifact_project_root": str(ARTIFACT_ROOT), "software": ["SIMION 2020"],
            "retention_class": "compact", "retention_reason": ""},
        "capacity": {"committed_new_bytes": commitment,
            "commitment_inputs": [file_record(Path(path)) for path in payload["input_paths"].values()]
                + ([file_record(policy_path)] if dry_run else [])
                + (payload["pa_producer_handoffs"]["source_records"] if payload["pa_producer_handoffs"] else []),
            "protected_paths": payload["dependency_run_dirs"],
            "protected_cache_keys": [] if dry_run else payload["protected_cache_keys"],
            "source_references": []},
        "prepared": {"module": "msplatform.workflows.oa_candidate.radial_compaction",
            "function": "_radial_action", "import_root": str(REPO_ROOT.parent),
            "entrypoint": file_record(Path(__file__).resolve())},
        "payload": payload,
    }
    source_records = ([file_record(parent / "run_manifest.json", "required_evidence")] if parent else [])
    handoffs = payload.get("pa_producer_handoffs") or {}
    source_records.extend(record for record in handoffs.get("source_records", [])
                          if Path(record["path"]).name == "run_manifest.json")
    scope = None
    try:
        with guard_store_manifests(artifact_store, source_records) as required_assets:
            with standalone_native_store(artifact_store, task_key="oa-radial:" + run_id,
                    budget=commitment, required_assets=required_assets) as scope:
                try:
                    result = run_managed_stage(context, artifact_store=artifact_store,
                        descriptor=dict(project=PROJECT_ID, mode="simion_radial_compaction",
                                        software=["SIMION 2020", "Python 3.11"]),
                        run_id=run_id, payload=dict(payload, workflow="simion_radial_compaction"),
                        committed_new_bytes=commitment, commitment_inputs=request["capacity"]["commitment_inputs"],
                        retention=dict(policy_version=1, **{"class": "compact"}, reason=None),
                        expected_operation_ids=("radial_science",), operation_dependencies={},
                        expected_relative_paths=["."], use_short_execution_path=True,
                        action=partial(_radial_action, request=request, artifact_store=artifact_store),
                        action_record=file_record(Path(__file__).resolve(), "required_evidence"),
                        completion_api=no_particle_batch_completion_api)
                    scope["reported_status"] = result["status"]
                except BaseException:
                    scope["reported_status"] = "failed"
                    raise
    except BaseException as failure:
        if scope is not None:
            failure.add_note("OA radial Store run_id: " + scope["parent_run_id"])
            for asset_id in scope["produced"]:
                failure.add_note("OA radial native stage asset_id: " + asset_id)
        raise
    finally:
        globals()["ARTIFACT_ROOT"] = planning_artifact_root
    summary = dict(load_json(Path(result["run_directory"]) / "summary.json"),
        run_directory=result["run_directory"], store_run_id=scope["parent_run_id"],
        store_run_path=str(scope["published_path"]) if scope["published_path"] is not None else None,
        store_stage_asset_id=scope["produced"][-1])
    if result["status"] == "interrupted":
        error = KeyboardInterrupt(str(summary.get("error") or "radial campaign interrupted"))
        error.summary = summary
        error.add_note("OA radial Store run_id: " + scope["parent_run_id"])
        error.add_note("OA radial native stage asset_id: " + scope["produced"][-1])
        raise error
    if result["status"] != "success":
        error_type = ValueError if summary.get("failure_type") == "ValueError" else RuntimeError
        error = error_type(str(summary.get("error") or summary.get("failure_stage") or "radial campaign failed"))
        error.summary = summary
        error.add_note("OA radial Store run_id: " + scope["parent_run_id"])
        error.add_note("OA radial native stage asset_id: " + scope["produced"][-1])
        raise error
    return summary


def recover_radial_finalization(context: Any, *, artifact_store: Any, stage_asset_id: str,
                                store_run_id: str) -> dict[str, Any]:
    """Replay one terminal radial Store stage and any outer publication."""
    return recover_store_stage(context, artifact_store=artifact_store, stage_asset_id=stage_asset_id,
        store_run_id=store_run_id, project=PROJECT_ID, modes={"simion_radial_compaction"})


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id")
    parser.add_argument("--resume-finalization", metavar="STORE_RUN_ID",
                        help="Replay an existing radial Store stage and outer publication")
    parser.add_argument("--stage-asset-id", help="Native radial stage asset used by finalization recovery")
    parser.add_argument("--artifact-root", type=Path, help="ArtifactStore root for execution or recovery")
    parser.add_argument("--host-context", type=Path, help="JSON execution context for the managed Store stage")
    parser.add_argument("--simion-exe", type=Path,
                        default=Path(r"C:\Program Files\SIMION-2020\simion.exe"))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--resume-from", type=Path,
                        help="Explicit published predecessor; --run-id must identify a new run")
    parser.add_argument("--campaign", type=Path, default=None,
                        help="Explicit authorized campaign contract; continuation uses only its parent's frozen contract")
    parser.add_argument("--pa-producer-handoff", type=Path, nargs=2, action="append", metavar=("TRANSACTION", "OWNER_RESULT"),
                        help="Explicit unpublished PA producer pair; repeat for multiple components, independently of --resume-from")
    args = parser.parse_args()
    if args.resume_finalization is not None:
        if any((args.run_id, args.dry_run, args.resume_from, args.campaign, args.pa_producer_handoff)):
            parser.error("--resume-finalization rejects new scientific inputs")
        if args.stage_asset_id is None or args.artifact_root is None or args.host_context is None:
            parser.error("finalization recovery requires --stage-asset-id, --artifact-root and --host-context")
        recovered = recover_radial_finalization(execution_context_from_record(args.host_context),
            artifact_store=ArtifactStore(args.artifact_root), stage_asset_id=args.stage_asset_id,
            store_run_id=args.resume_finalization)
        print(f"RADIAL_COMPACTION=FINALIZED STORE_RUN={args.resume_finalization} STAGE_ASSET={args.stage_asset_id} "
              f"STAGE_RECOVERED={recovered['stage_recovered']} RUN_RECOVERED={recovered['run_recovered']}", flush=True)
        return
    if args.stage_asset_id is not None:
        parser.error("--stage-asset-id requires --resume-finalization")
    if args.run_id is None or args.artifact_root is None or args.host_context is None:
        parser.error("execution requires --run-id, --artifact-root and --host-context")
    if args.resume_from is not None and args.campaign is not None:
        parser.error("--resume-from cannot be combined with an explicit --campaign")
    if args.dry_run and args.pa_producer_handoff:
        parser.error("PA handoff options cannot be combined with --dry-run")
    validate_run_id(args.run_id)
    result = run_radial_compaction(args.run_id, args.simion_exe.resolve(strict=True),
        parent=args.resume_from.resolve(strict=True) if args.resume_from else None,
        dry_run=args.dry_run, campaign_path=args.campaign, pa_producer_handoffs=args.pa_producer_handoff,
        artifact_store=ArtifactStore(args.artifact_root), context=execution_context_from_record(args.host_context))
    print(f"RADIAL_COMPACTION={'DRY_RUN' if args.dry_run else 'PASS'} ROOT={result['run_directory']} "
          f"STORE_RUN={result['store_run_id']} STORE_RUN_PATH={result['store_run_path']} "
          f"STAGE_ASSET={result['store_stage_asset_id']}", flush=True)


if __name__ == "__main__":
    main()
