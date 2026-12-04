"""Admit and coordinate isolated IP replay inputs, native seals and recorded comparisons."""
from __future__ import annotations

from contextlib import ExitStack
from functools import partial
from importlib.resources import files
from typing import Mapping, Sequence
from msplatform.results.ip_frozen_runtime import read_frozen_runtime_profile
from msplatform.execution.context import ExecutionContext
from msplatform.io.manifest_records import freeze_file
from msplatform.execution.owner import run_managed_stage, standalone_native_store
from msplatform.execution.native_source_guard import guard_store_manifests
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.execution.retention import classify_file
from msplatform.execution.run_session import RunSession
from msplatform.io.file_identity import guarded_file_identity
from msplatform.inputs.ip_gui_replay import IonProcessorGuiPrepareRequest, IonProcessorGuiFinalizeRequest
from msplatform.adapters.simion.ip_gui_replay import native_preparation_arguments

import csv
import json
from msplatform.results.ip_particle_state import FORMAT, particle_state_path

from pathlib import Path
import shutil
from typing import Any, Callable

from msplatform.io.file_identity import file_sha256
from msplatform.adapters.simion.workbench_seed import freeze_workbench_seed
from msplatform.adapters.simion.lua_serialization import lua_literal
from msplatform.adapters.simion.resources import native_resource_path, structural_seed_path
from msplatform.adapters.simion.tool_paths import available_simion_2020_executable
from msplatform.io.manifest_records import record_path
from msplatform.execution.retention import verify_record
from msplatform.execution.retention import file_record

from msplatform.adapters.simion.ip_gui_replay import (
    render_repeat_fly_orchestration, flush_private_native_family, read_gui_receipt_rows,
)
from msplatform.results.ip_gui_replay import read_replay_table
from msplatform.analysis.ip_gui_replay import (
    compare_replay_rows, validate_gui_source_terminal_rows, validate_gui_seed_rows, validate_gui_hs1_rows,
)

PROJECT = "ion_processor"


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _write(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def validate_baseline_for_private_gui(baseline_run: Path) -> dict:
    """Verify a named light projection; never inspect native PA payload bytes."""
    baseline_run = baseline_run.resolve()
    manifest_path = baseline_run / "run_manifest.json"
    manifest = _read(manifest_path)
    if manifest.get("project") != PROJECT or manifest.get("status") not in {"success", "failed"}:
        raise ValueError("baseline must be a terminal Ion Processor run")
    receipt_path = baseline_run / "solver_review_retirement_receipt.json"
    retired = receipt_path.is_file()
    if retired:
        from msplatform.execution.solver_review_retirement import verify_retirement
        if verify_retirement(baseline_run).get("status") != "PASS":
            raise ValueError("baseline retirement verification failed")
    records = list(manifest.get("inputs", {}).values()) + list(manifest.get("outputs", []))
    if "run_config" not in manifest:
        raise ValueError("baseline manifest must bind its local run config")
    records.append(manifest["run_config"])
    config = _read(baseline_run / "inputs/resolved_model.json")
    summary = _read(baseline_run / "summary.json")
    functional_status = summary.get("functional_status", summary.get("status"))
    if summary.get("role") != "ion_processor_functional_summary" or functional_status not in {"functional_pass", "functional_incomplete", "exploration_pass", "exploration_incomplete"}:
        raise ValueError("baseline lacks measured physical summary")
    if "functional_status" in summary and summary.get("status") != manifest["status"]:
        raise ValueError("baseline canonical summary status differs from manifest")
    profile = config.get("source_profile")
    if profile not in {"functional", "exploration"} or summary.get("source_profile") != profile:
        raise ValueError("baseline source_profile must be frozen and match measured summary")
    if not functional_status.startswith(profile + "_"):
        raise ValueError("baseline status would upgrade or mislabel its frozen source profile")
    controls = ["frozen_config.lua", "collision_hs1.lua", "source_states.lua", "native_drive.lua", "simion_rf_drive.lua", "voltage_waveforms.lua", "processor.fly2", "processor.gem", "build_workbench.lua"]
    if "extraction_force_audit" in config:
        controls.append("extraction_force_audit.lua")
    field_diagnostics = (baseline_run / "inputs/field_diagnostics.json").is_file()
    if field_diagnostics:
        controls.append("probe_native_field.lua")
    required = [baseline_run / name for name in ("run_config.json", "summary.json", "logs/flight.log", "simion/events.csv", "simion/samples.csv", "inputs/resolved_model.json")]
    required.append(particle_state_path(baseline_run))
    required += [baseline_run / "simion" / name for name in [*controls, "processor.lua"]]
    required += [path for path in (baseline_run / "inputs").glob("*.json")
                 if path.name != "resource_budget.json"]
    verified = {}
    required = list(dict.fromkeys(p.resolve() for p in required))
    locator_consumers = {(baseline_run / "simion" / name).resolve()
                         for name in ("build_workbench.lua", "probe_native_field.lua") if name in controls}
    for path in required:
        matches = [r for r in records if record_path(r, base_dir=baseline_run) == path]
        if not matches:
            raise ValueError(f"baseline required input is not manifest-bound: {path}")
        for record in matches:
            verify_record("GUI light consumer projection", record, base_dir=baseline_run)
        verified[path] = matches[0]
        # Only the already verified frozen consumer selects this dependency.
        # Historical controls without this locator keep their original closure.
        if path in locator_consumers and "native_run_path.lua" in path.read_text(encoding="utf-8-sig"):
            helper = (baseline_run / "simion/native_run_path.lua").resolve()
            if helper not in required:
                required.append(helper)
                controls.append("native_run_path.lua")
    if record_path(manifest["run_config"], base_dir=baseline_run) != baseline_run / "run_config.json":
        raise ValueError("baseline must bind the local run config")
    if "ION_PROCESSOR_END" not in (baseline_run / "logs/flight.log").read_text(encoding="utf-8-sig"):
        raise ValueError("baseline Fly completion sentinel is missing")
    ids = config["native_projection"]["electrode_ids"]
    if not ids or any(isinstance(i, bool) or not isinstance(i, int) or i < 1 for i in ids) or len(set(ids)) != len(ids):
        raise ValueError("frozen native electrode namespace is invalid")
    names = ["processor.pa#", "processor.pa0", *["processor.pa" + str(i) for i in ids], "processor.pa-surf"]
    historical = [r for r in records if Path(r["path"]).name in names]
    return dict(manifest=manifest, verified=verified, config=config, summary=summary, profile=profile,
                controls=controls, expected_native_members=names, historical_native_records=historical,
                field_diagnostics_enabled=field_diagnostics, retired=retired, retirement_record=file_record(receipt_path) if retired else None)


def prepare_replay(run: Path, baseline_run: Path, repeat_fly_count: int = 1) -> dict:
    """Prepare a private Refine from a verified light source, including retired runs."""
    if isinstance(repeat_fly_count, bool) or not isinstance(repeat_fly_count, int) or repeat_fly_count not in (1, 2):
        raise ValueError("repeat_fly_count must be 1 or 2")
    run, baseline_run = run.resolve(), baseline_run.resolve()
    if run == baseline_run or baseline_run in run.parents or run in baseline_run.parents:
        raise ValueError("GUI replay must use a separate, nonoverlapping run")
    projection = validate_baseline_for_private_gui(baseline_run)
    manifest_path = baseline_run / "run_manifest.json"
    verified, profile, controls = (projection[key] for key in ("verified", "profile", "controls"))
    # No field table is cloned. After a fresh private query, the recording step
    # compares manifest-bound baseline CSVs without opening baseline PA payloads.
    field_diagnostic_files = []
    inputs, solver = run / "inputs", run / "simion"
    inputs.mkdir(exist_ok=True)
    solver.mkdir(exist_ok=True)
    # The raw baseline family is never passed to a vendor process or copied.
    # Only a new GEM->Refine build may create this GUI run's private family.
    for name in controls:
        shutil.copyfile(baseline_run / "simion" / name, solver / name)
    for source in (baseline_run / "inputs").glob("*.json"):
        if source.name == "resource_budget.json":
            continue
        if source.resolve() not in verified:
            raise ValueError(f"unbound baseline input: {source}")
        shutil.copyfile(source, inputs / source.name)
    for source, target in ((manifest_path, "baseline_manifest.json"), (baseline_run / "summary.json", "baseline_summary.json"), (baseline_run / "simion/events.csv", "baseline_events.csv"), (particle_state_path(baseline_run), "baseline_particle_state" + particle_state_path(baseline_run).suffix)):
        shutil.copyfile(source, inputs / target)
    runtime = baseline_run / "simion/processor.lua"
    shutil.copyfile(runtime, solver / "processor.lua")
    if repeat_fly_count == 2:
        orchestrator = render_repeat_fly_orchestration(solver)
        with (solver / "processor.lua").open("a", encoding="utf-8") as stream:
            stream.write(orchestrator)
    seed_binding = freeze_workbench_seed(run, seed_path=structural_seed_path(1),
        placeholder_path=native_resource_path("iob_seed_placeholder_01.pa0"))
    seed = Path(seed_binding["seed"]["frozen"]["path"])
    placeholder = Path(seed_binding["placeholder"]["frozen"]["path"])
    config = _read(inputs / "resolved_model.json")
    if "native_timing" in config and _read(inputs / "native_timing.json") != config["native_timing"]:
        raise ValueError("GUI frozen native timing JSON differs from baseline resolved timing")
    config["native_field"] = {"directory": str(solver.resolve()), "source_manifest": None, "construction_policy": "new_private_refine_from_frozen_GEM"}
    config["workbench_seed_path"] = str(seed.resolve())
    config["workbench_seed_records"] = seed_binding
    config["particle_state_format"] = FORMAT
    _write(inputs / "resolved_model.json", config)
    (solver / "frozen_config.lua").write_text("return " + lua_literal(config) + "\n", encoding="utf-8")
    builder_source = baseline_run / "simion/build_workbench.lua"
    shutil.copyfile(builder_source, solver / "build_gui_workbench.lua")
    baseline_runtime_record = verified[(baseline_run / "simion/processor.lua").resolve()]
    baseline_samples = (baseline_run / "simion/samples.csv").resolve()
    baseline_samples_record = {**verified[baseline_samples], "path": str(baseline_samples)}
    replay_runtime_record = file_record(solver / "processor.lua")
    runtime_wrapper_changed = baseline_runtime_record["sha256"].upper() != replay_runtime_record["sha256"].upper()
    wrapper_difference = (
        "baseline_exact_copy: runtime bytes identical to frozen baseline; no workspace runtime consumed"
        if not runtime_wrapper_changed else
        "baseline_exact_copy plus explicit repeat-Fly orchestration only; frozen runtime and drive/RF/source/HS1 preserved, no workspace runtime upgrade; repeated trajectory equivalence requires measured comparison"
    )
    plan = dict(schema_version=1, role="ion_processor_gui_replay_plan", repeat_fly_count=repeat_fly_count, repeat_orchestration="official_segment_flym_two_run_calls_with_complete_event_sample_snapshots" if repeat_fly_count == 2 else "single_Fly_default_unchanged", runtime_source_policy="baseline_exact_copy", field_diagnostics_policy="query_new_private_field_using_frozen_probe" if projection["field_diagnostics_enabled"] else "not_declared_by_baseline", field_diagnostics_source_records=[verified[path.resolve()] for path in field_diagnostic_files], baseline_run=str(baseline_run), source_profile=profile, baseline_evidence_scope=profile + "_baseline", baseline_manifest_sha256=file_sha256(manifest_path), baseline_events_record=file_record(inputs / "baseline_events.csv"), baseline_samples_record=baseline_samples_record, baseline_trajectory_storage="verified_immutable_source_reference", baseline_particle_state_record=file_record(inputs / ("baseline_particle_state" + particle_state_path(baseline_run).suffix)), workbench_seed_record=seed_binding["seed"]["frozen"], workbench_seed_placeholder_record=seed_binding["placeholder"]["frozen"], initial_display_voltage_policy="new private Refine; no builder Fast Adjust; runtime owns time-dependent voltages", native_pa_records=projection["historical_native_records"], baseline_consumer_projection_id="ion_processor_gui_private_refine_light_v1", baseline_retirement_verified=projection["retired"], baseline_retirement_record=projection["retirement_record"], source_PA_bytes_consumed=False, baseline_consumed_records=list(verified.values()), field_diagnostics_enabled=projection["field_diagnostics_enabled"], pa_policy="new_private_refine_from_frozen_GEM_no_baseline_PA_clone", construction_status="inputs_prepared_no_field_or_IOB_yet", geometry_record=file_record(solver / "processor.gem"), frozen_control_records=[file_record(solver / name) for name in sorted(set(controls + ["processor.lua", "build_gui_workbench.lua"]))], expected_native_members=projection["expected_native_members"], local_native_pa_records=[], initial_local_pa0_record=None, builder_source_record=file_record(builder_source), workbench_save_policy="IOB save may persist associated private GUI PA0; no baseline native PA is vendor-opened; private numbered responses remain byte-identical", baseline_runtime_record=baseline_runtime_record, replay_runtime_record=replay_runtime_record, runtime_wrapper_changed=runtime_wrapper_changed, wrapper_difference=wrapper_difference, gui_iob=str(solver / "processor.iob"), grouped=0, random_seed=config["numerics"]["seed"], trajectory_quality=config["numerics"]["trajectory_quality"], retain_trajectories=1, gui_manual_fly_completed=False)
    _write(inputs / "gui_replay_plan.json", plan)
    run_config = _read(run / "run_config.json")
    run_config.setdefault("inputs", {}).update({"baseline_manifest": str(manifest_path), "public_workbench_seed": str(seed), "public_seed_placeholder": str(placeholder), **{f"baseline_light_{index}": str(path) for index, path in enumerate(verified)}})
    run_config["inputs"]["baseline_samples"] = str(baseline_samples)
    if projection["retired"]:
        shutil.copyfile(baseline_run / "solver_review_retirement_receipt.json", inputs / "baseline_retirement_receipt.json")
        run_config["inputs"]["baseline_retirement_receipt"] = str(baseline_run / "solver_review_retirement_receipt.json")
    for folder in (inputs, solver):
        run_config["inputs"].update({str(path.relative_to(run)).replace("/", "_"): str(path) for path in folder.iterdir() if path.is_file() and path != solver / "processor.pa0"})
    run_config["parameters"] = dict(workflow="native_gui_replay", baseline_run=str(baseline_run), source_profile=profile, baseline_evidence_scope=profile + "_baseline", baseline_manifest_sha256=plan["baseline_manifest_sha256"], runtime_wrapper_changed=runtime_wrapper_changed, repeat_fly_count=repeat_fly_count, manual_gui_confirmed=False)
    _write(run / "run_config.json", run_config)
    return plan



def record_prepared_native_family(run: Path) -> dict:
    """Seal evidence after real private Refine/query/IOB build, never Fly."""
    run = run.resolve()
    inputs, solver = run / "inputs", run / "simion"
    plan = _read(inputs / "gui_replay_plan.json")
    if plan.get("pa_policy") != "new_private_refine_from_frozen_GEM_no_baseline_PA_clone":
        raise ValueError("GUI preparation requires new private Refine policy")
    verify_record("frozen GUI GEM", plan["geometry_record"])
    for index, record in enumerate(plan["frozen_control_records"]):
        verify_record(f"frozen GUI control {index}", record)
    if "Fast adjust Refining completed" not in (run / "logs/refine.log").read_text(encoding="utf-8-sig"):
        raise ValueError("private GUI field lacks completed Refine evidence")
    if "ION_PROCESSOR_WORKBENCH=PASS" not in (run / "logs/workbench.log").read_text(encoding="utf-8-sig"):
        raise ValueError("private GUI IOB lacks native pose/build evidence")
    if not (solver / "processor.iob").is_file():
        raise ValueError("private GUI IOB is missing")
    names = plan["expected_native_members"]
    if (not names or len(set(names)) != len(names)
            or any(Path(name).name != name for name in names)):
        raise ValueError("private GUI family members must be unique direct filenames")
    family = [solver / name for name in names]
    if any(not path.is_file() for path in family):
        raise ValueError("private GUI native family is incomplete, including fractional surface")
    # Only fresh files owned by this build may be flushed. Refuse junctions,
    # symlinks and hard-linked aliases before opening ANY member for writing.
    flush_private_native_family(solver, family)
    if plan.get("field_diagnostics_enabled", bool(plan["field_diagnostics_source_records"])):
        for name in ("native_field_samples.csv", "native_potential_audit.csv"):
            if not (solver / name).is_file():
                raise ValueError("new private field diagnostic is missing")
    comparison = _record_native_field_preparation_comparison(run, plan)
    plan["native_field_preparation_comparison_record"] = file_record(run / "results/native_field_preparation_comparison.json")
    plan["local_native_pa_records"] = [file_record(path) for path in family if path.name != "processor.pa0"]
    plan["initial_local_pa0_record"] = file_record(solver / "processor.pa0")
    plan["private_iob_record"] = file_record(solver / "processor.iob")
    plan["construction_status"] = "private_refine_and_native_IOB_prepared_not_flown"
    plan["trajectory_equivalence_verified"] = False
    _write(inputs / "gui_replay_plan.json", plan)
    config = _read(run / "run_config.json")
    for path in family:
        if path.name != "processor.pa0":
            config.setdefault("inputs", {})["private_native_" + path.name] = str(path)
    if plan.get("field_diagnostics_enabled", bool(plan["field_diagnostics_source_records"])):
        for name in ("native_field_samples.csv", "native_potential_audit.csv"):
            path = solver / name
            if not path.is_file():
                raise ValueError("new private field diagnostic is missing")
            config["inputs"]["private_" + name] = str(path)
        for name, table in comparison["tables"].items():
            config["inputs"]["baseline_" + name] = table["baseline"]["path"]
    config["parameters"]["native_field_construction"] = plan["construction_status"]
    _write(run / "run_config.json", config)
    return plan


def _compare_tables(actual_path: Path, expected_path: Path, *, identity_fields: set[str] | None = None) -> dict[str, Any]:
    fields, actual = read_replay_table(actual_path)
    expected_fields, expected = read_replay_table(expected_path)
    return compare_replay_rows(fields, actual, expected_fields, expected, identity_fields=identity_fields)


def _record_native_field_preparation_comparison(run: Path, plan: dict) -> dict:
    """Report only corresponding sampled native fields, never a Fly/GUI claim."""
    result = dict(schema_version=1, role="ion_processor_native_field_preparation_comparison",
                  comparison_scope="new_private_refine_samples_vs_manifest_bound_baseline_samples",
                  numerical_differences_are_diagnostic_only=True, solver_fly_executed=False,
                  gui_operated=False, gui_visual_review=False, trajectory_equivalence_verified=False,
                  qualification="sampled_field_preparation_only", tables={})
    if not plan.get("field_diagnostics_enabled", bool(plan["field_diagnostics_source_records"])):
        result["status"] = "not_declared_by_baseline"
    else:
        baseline = Path(plan["baseline_run"])
        manifest_path = baseline / "run_manifest.json"
        if file_sha256(manifest_path) != plan["baseline_manifest_sha256"]:
            raise ValueError("baseline manifest identity changed during private field preparation")
        manifest = _read(manifest_path)
        if manifest.get("project") != PROJECT or manifest.get("status") not in {"success", "failed"}:
            raise ValueError("native field comparison requires a terminal IP baseline manifest")
        records = [*manifest.get("inputs", {}).values(), *manifest.get("outputs", [])]
        headers = {
            "native_field_samples.csv": ["stage_id", "section_id", "sample_kind", "t_us", "x_mm", "y_mm", "z_mm", "potential_v", "ex_v_per_mm", "ey_v_per_mm", "ez_v_per_mm", "electrode"],
            "native_potential_audit.csv": ["t_us", "x_mm", "y_mm", "z_mm", "potential_v"],
        }
        for name, columns in headers.items():
            expected = baseline / "simion" / name
            actual = run / "simion" / name
            matches = [record for record in records if record_path(record, base_dir=baseline) == expected.resolve()]
            if not matches:
                raise ValueError(f"baseline field diagnostic is not manifest-bound: {name}")
            for record in matches:
                verify_record("baseline native field comparison", record, base_dir=baseline)
            for path in (expected, actual):
                with path.open(encoding="utf-8-sig", newline="") as stream:
                    if csv.DictReader(stream).fieldnames != columns:
                        raise ValueError(f"native field diagnostic columns differ: {path}")
            comparison = _compare_tables(actual, expected, identity_fields={
                "stage_id", "section_id", "sample_kind", "t_us", "x_mm", "y_mm", "z_mm"})
            result["tables"][name] = dict(baseline=file_record(expected), prepared=file_record(actual), **comparison)
        result.update(status="compared", baseline_manifest_record=file_record(manifest_path),
                      all_sampled_values_within_existing_comparison_tolerances=all(
                          row["passed"] for row in result["tables"].values()))
    (run / "results").mkdir(exist_ok=True)
    _write(run / "results/native_field_preparation_comparison.json", result)
    return result


def _verify_active_gui_receipts(run: Path, config: dict) -> dict:
    """Validate actual full-cohort and HS1 receipts for the new declared policy."""
    n = config["numerics"]
    if n.get("collision_rng_policy") != "per_global_particle_seed_v1":
        return dict(verified=False, scope="legacy_policy_no_new_HS1_binding_claim")
    events = read_gui_receipt_rows(run, "events.csv")
    expected_ids = validate_gui_source_terminal_rows(events, config["source"]["particle_count"])
    seeds = read_gui_receipt_rows(run, "collision_rng_seeds.csv")
    validate_gui_seed_rows(seeds, expected_ids, n)
    audit = read_gui_receipt_rows(run, "hs1_bound_parameters.csv")
    validate_gui_hs1_rows(audit, config)
    return dict(verified=True, source_count=len(expected_ids), terminal_count=len(expected_ids),
                seed_receipt_verified=True, hs1_binding_verified=True,
                pressure_semantics="zero fallback; frozen runtime pressure callback supplies HP/LP gas")


def finalize_replay(run: Path, manual_gui_confirmed: bool = False, *,
                    analyzer: Callable[[Path], dict]) -> dict:
    """Analyze Fly and compare every recorded event/sample and canonical row.

    Headless replay never proves manual visual review. Caller must explicitly
    confirm an actual manual GUI Fly; terminal manifest publication is external.
    """

    run = run.resolve()
    plan = _read(run / "inputs/gui_replay_plan.json")
    if plan.get("pa_policy") == "new_private_refine_from_frozen_GEM_no_baseline_PA_clone" and plan.get("construction_status") != "private_refine_and_native_IOB_prepared_not_flown":
        raise ValueError("private GUI Refine/IOB preparation is not sealed")
    baseline = Path(plan["baseline_run"])
    if file_sha256(baseline / "run_manifest.json") != plan["baseline_manifest_sha256"]:
        raise ValueError("baseline manifest identity changed")
    validate_baseline_for_private_gui(baseline)
    if plan.get("baseline_retirement_record"):
        verify_record("baseline completed retirement receipt", plan["baseline_retirement_record"])
    for index, record in enumerate(plan["local_native_pa_records"]):
        verify_record(f"GUI immutable native basis/family {index}", record)
    current_pa0 = file_record(run / "simion/processor.pa0")
    pa0_changed = current_pa0["sha256"] != plan["initial_local_pa0_record"]["sha256"]
    verify_record("frozen baseline events", plan["baseline_events_record"], base_dir=run)
    verify_record("frozen baseline samples", plan["baseline_samples_record"], base_dir=run)
    verify_record("frozen baseline canonical states", plan["baseline_particle_state_record"], base_dir=run)
    expected_events = record_path(plan["baseline_events_record"], base_dir=run)
    expected_samples = record_path(plan["baseline_samples_record"], base_dir=run)
    expected_states = record_path(plan["baseline_particle_state_record"], base_dir=run)
    native_receipts = _verify_active_gui_receipts(run, _read(run / "inputs/resolved_model.json"))
    measured = analyzer(run)
    profile = _read(run / "inputs/resolved_model.json").get("source_profile")
    if profile != plan.get("source_profile") or measured.get("source_profile") != profile:
        raise ValueError("replay source profile differs from frozen baseline")
    measured_status = measured.get("functional_status", measured["status"])
    if not measured_status.startswith(profile + "_"):
        raise ValueError("replay status would upgrade its frozen source profile")
    def compare_recorded(actual, expected):
        try:
            return _compare_tables(actual, expected)
        except ValueError as exc:
            return dict(passed=False, difference=str(exc))
    raw = compare_recorded(run / "simion/events.csv", expected_events)
    samples = compare_recorded(run / "simion/samples.csv", expected_samples)
    canonical = compare_recorded(particle_state_path(run), expected_states)
    repeats = []
    if plan["repeat_fly_count"] == 2:
        for index in (1, 2):
            repeats.append(dict(repeat_index=index,
                raw_events=compare_recorded(run / f"simion/repeat_{index}_events.csv", expected_events),
                sampled_trajectory=compare_recorded(run / f"simion/repeat_{index}_samples.csv", expected_samples)))
    repeat_equivalence = all(row["raw_events"]["passed"] and row["sampled_trajectory"]["passed"] for row in repeats)
    result = dict(schema_version=1, role="ion_processor_gui_replay_comparison", comparison_scope="manual_gui_replay_vs_baseline" if manual_gui_confirmed else "headless_replay_vs_baseline", numerical_equivalence=raw["passed"] and canonical["passed"] and samples["passed"] and repeat_equivalence, repeat_fly_count=plan["repeat_fly_count"], repeated_fly_comparisons=repeats, gui_pa0_record=current_pa0, gui_pa0_changed=pa0_changed, source_native_family_verified=False, source_PA_bytes_consumed=False, baseline_light_projection_verified=True, native_receipts=native_receipts, exact_trajectory_match_required=False, local_immutable_basis_verified=True, workbench_save_policy=plan["workbench_save_policy"], comparison_coverage="all_recorded_events_and_samples_not_every_integration_step", sampled_trajectory=samples, gui_visual_review=bool(manual_gui_confirmed), manual_gui_confirmed=bool(manual_gui_confirmed), source_profile=profile, qualification="recorded_replay_comparison_only", measured_functional_status=measured_status, raw_events=raw, canonical_particle_state=canonical, baseline_manifest_sha256=plan["baseline_manifest_sha256"])
    _write(run / "results/gui_comparison.json", result)
    return result


MODE = "native_gui_replay"
PREPARATION_OPERATION = "native_gui_preparation"
RETENTION_REASON = "Retain new private native field and IOB for user Load/Fly; trajectory comparison unverified"


def _read_store_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"IP GUI replay JSON input must be an object: {path}")
    return value


def _guard_gui_code(stack: ExitStack) -> dict[str, dict[str, Any]]:
    """Hold the selected request, native wire, decoder and comparison owners."""
    package = Path(__file__).resolve().parents[1]
    selected = {"request": "inputs/ip_gui_replay.py",
                "native_wire": "adapters/simion/ip_gui_replay.py",
                "table_reader": "results/ip_gui_replay.py",
                "frozen_runtime": "results/ip_frozen_runtime.py",
                "comparison": "analysis/ip_gui_replay.py"}
    records = {}
    for name, relative in selected.items():
        record = file_record((package / relative).resolve(strict=True), "required_evidence")
        stack.enter_context(guarded_file_identity(record["path"],
            expected_bytes=record["bytes"], expected_sha256=record["sha256"]))
        records[name] = record
    return records


def _freeze_gui_code(session: RunSession, records: Mapping[str, Mapping[str, Any]]) -> None:
    """Preserve exact admitted code bytes without adding them to physical PA keys."""
    for name, record in records.items():
        target = session.declare_file(session.input_dir / "owner" / ("gui_" + name + ".py"),
                                      "required_evidence")
        target.parent.mkdir(parents=True, exist_ok=True)
        frozen = freeze_file(Path(record["path"]), target, retention_role="required_evidence")
        if any(frozen[key] != record[key] for key in ("bytes", "sha256")):
            raise ValueError("Frozen GUI code differs from its admitted source: " + name)
        session.add_input("gui_code_" + name,
            file_record(session.canonical_path(target), "required_evidence"))


def _completion_policy():
    from msplatform.adapters.simion import native_completion
    return native_completion


def _gui_profile(run: Path) -> dict[str, Any]:
    profile = read_frozen_runtime_profile(run, allow_legacy=True)
    memory = profile.get("native_field_query_memory_bytes")
    if type(memory) is not int or memory <= 0:
        raise ValueError("Native query memory declaration must be positive integer bytes")
    if profile.get("retention_class") != "solver_review":
        raise ValueError("GUI native evidence requires baseline solver_review retention")
    budget = profile.get("gui_preparation_committed_new_bytes", profile.get("committed_new_bytes"))
    if type(budget) is not int or budget <= 0:
        raise ValueError("Baseline profile GUI preparation forecast must be a positive byte budget")
    return dict(profile, gui_committed_new_bytes=budget)


def _native_execution_profile(profile: Mapping[str, Any]) -> dict[str, Any]:
    return dict(schema_version=1,
        limits=dict(profile["limits"],
                    transient_run_directory_bytes=profile["gui_committed_new_bytes"]),
        native_field_query_memory_bytes=profile["native_field_query_memory_bytes"])


def _append_source(records: list[dict[str, Any]], record: Mapping[str, Any], base: Path) -> None:
    path = record_path(record, base_dir=base).resolve(strict=True)
    normalized = dict(record, path=str(path), retention_role="required_evidence")
    for previous in records:
        if Path(previous["path"]) == path:
            if any(previous[name] != normalized[name] for name in ("bytes", "sha256")):
                raise ValueError(f"GUI replay source identity differs: {path}")
            return
    records.append(normalized)


def _guard_baseline(stack: ExitStack, baseline: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    baseline = baseline.resolve(strict=True)
    projection = validate_baseline_for_private_gui(baseline)
    records: list[dict[str, Any]] = []
    _append_source(records, file_record(baseline / "run_manifest.json"), baseline)
    for record in projection["verified"].values():
        _append_source(records, record, baseline)
    if projection["retirement_record"] is not None:
        _append_source(records, projection["retirement_record"], baseline)
    if projection["field_diagnostics_enabled"]:
        manifest = projection["manifest"]
        available = [*manifest.get("inputs", {}).values(), *manifest.get("outputs", [])]
        for name in ("native_field_samples.csv", "native_potential_audit.csv"):
            expected = (baseline / "simion" / name).resolve(strict=True)
            matches = [record for record in available
                       if record_path(record, base_dir=baseline) == expected]
            if not matches:
                raise ValueError(f"baseline field diagnostic is not manifest-bound: {name}")
            for record in matches:
                _append_source(records, record, baseline)
    for record in records:
        stack.enter_context(guarded_file_identity(
            record["path"], expected_bytes=record["bytes"], expected_sha256=record["sha256"]))
    return projection, records


def _guard_stopped_replay(stack: ExitStack, replay: Path) -> tuple[Path, list[dict[str, Any]]]:
    replay = replay.resolve(strict=True)
    plan_path = replay / "inputs/gui_replay_plan.json"
    if not plan_path.is_file():
        raise ValueError("GUI replay plan is missing; finalize refused before allocation")
    config = _read_store_object(replay / "run_config.json")
    if config.get("project") != PROJECT or config.get("mode") != MODE:
        raise ValueError("Finalize requires an independently prepared native_gui_replay run")
    plan = _read_store_object(plan_path)
    baseline = Path(plan["baseline_run"]).resolve(strict=True)
    if baseline == replay or baseline in replay.parents or replay in baseline.parents:
        raise ValueError("GUI replay cannot finalize its baseline run")
    _, baseline_records = _guard_baseline(stack, baseline)
    records = list(baseline_records)
    for path in sorted(replay.rglob("*")):
        if path.is_file():
            _append_source(records, file_record(path), replay)
    for record in records:
        path = Path(record["path"])
        if path.is_relative_to(replay):
            stack.enter_context(guarded_file_identity(
                path, expected_bytes=record["bytes"], expected_sha256=record["sha256"]))
    return baseline, records


def _declare_payload(session: RunSession) -> list[Path]:
    for path in session.artifact_run_dir.rglob("*"):
        if path.is_file() and path.name != "run_manifest.json" and str(path) not in session.file_roles:
            session.declare_file(path, classify_file(path))
    return [path for path in session.artifact_run_dir.rglob("*")
            if path.is_file() and path.name not in {"run_config.json", "run_manifest.json"}]


def _prepare_action(session: RunSession, *, baseline: Path, repeat_fly_count: int,
                    profile: Mapping[str, Any], launcher_record: Mapping[str, Any],
                    code_sources: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    try:
        run = session.artifact_run_dir
        _freeze_gui_code(session, code_sources)
        prepare_replay(run, baseline, repeat_fly_count)
        budget_path = session.input_dir / "gui_execution_budget.json"
        write_json_atomic(budget_path, dict(schema_version=1,
            committed_new_bytes=profile["gui_committed_new_bytes"],
            basis="Baseline frozen native_functional GUI preparation forecast (legacy: full functional forecast); private fractional field, logs and IOB only",
            user_fly_trajectory_growth_reserved=False,
            user_fly_notice="Manual Fly can create multi-GiB retained trajectories beyond this preparation reservation"))
        session.add_input("gui_execution_budget", file_record(budget_path, "required_evidence"))
        frozen_launcher = freeze_file(Path(launcher_record["path"]),
            session.input_dir / "ip_gui_replay_native.ps1", retention_role="required_evidence")
        if any(frozen_launcher[name] != launcher_record[name] for name in ("bytes", "sha256")):
            raise ValueError("Frozen GUI native launcher differs from its admitted source")
        session.add_input("native_launcher", frozen_launcher)
        native_execution = _native_execution_profile(profile)
        limits = native_execution["limits"]
        execution_path = session.input_dir / "gui_native_execution.json"
        write_json_atomic(execution_path, native_execution)
        session.add_input("gui_native_execution", file_record(execution_path, "required_evidence"))
        receipt = session.run_process(PREPARATION_OPERATION,
            executable=session.context.powershell_executable,
            arguments=native_preparation_arguments(
                Path(launcher_record["path"]), session.context.tools["simion"]),
            role="SIMION", stage=PREPARATION_OPERATION, limits=limits,
            immutable_input_records=(launcher_record, frozen_launcher, file_record(execution_path)))
        if receipt["observation"]["exit_code"] != 0:
            raise RuntimeError("Private GUI native preparation failed; see native logs")
        plan_path = run / "inputs/gui_replay_plan.json"
        if not plan_path.is_file():
            raise ValueError("GUI replay preparation did not publish its frozen plan")
        record_prepared_native_family(run)
        summary = dict(schema_version=1, role="ion_processor_gui_replay_summary",
            preparation_status="gui_replay_prepared", baseline_run=str(baseline),
            field_construction="new_private_refine_from_frozen_GEM",
            gui_fly_completed=False, trajectory_equivalence_verified=False,
            next_action="Copy the prepared run to a writable replay directory, then load its processor.iob and manually Fly; preparation did not execute Fly",
            user_fly_trajectory_growth_reserved=False)
        write_json_atomic(run / "summary.json", summary)
        outputs = _declare_payload(session)
        return dict(status="success", summary=summary, output_paths=outputs,
            required_output_paths=[run / "summary.json", plan_path, run / "simion/processor.iob"],
            retention_preserve_paths=[], manifest_extra_fields={})
    except BaseException as failure:
        try:
            write_json_atomic(session.artifact_run_dir / "summary.json",
                dict(schema_version=1, role="ion_processor_gui_replay_failed",
                     reason=str(failure), gui_fly_completed=False))
            failure.failure_output_paths = _declare_payload(session)
        except BaseException as secondary:
            failure.add_note(f"IP GUI failure evidence selection failed: {secondary!r}")
        raise


def _annotate_failure(failure: BaseException, scope: Mapping[str, Any] | None) -> None:
    if scope is None:
        return
    failure.add_note("IP GUI Store run_id: " + str(scope["parent_run_id"]))
    for asset_id in scope["produced"]:
        failure.add_note("IP GUI native stage asset_id: " + str(asset_id))


def prepare_gui_replay(request: IonProcessorGuiPrepareRequest, *,
                       context: ExecutionContext, artifact_store: Any, run_id: str) -> dict[str, Any]:
    """Build one unflown GUI replay stage from a guarded terminal IP baseline."""
    if type(request) is not IonProcessorGuiPrepareRequest:
        raise TypeError("expected IonProcessorGuiPrepareRequest")
    baseline_run = request.baseline_run
    repeat_fly_count = request.repeat_fly_count
    baseline = baseline_run.resolve(strict=True)
    with ExitStack() as guards:
        projection, sources = _guard_baseline(guards, baseline)
        source_assets = guards.enter_context(guard_store_manifests(artifact_store,
            [file_record(baseline / "run_manifest.json")]))
        code_sources = _guard_gui_code(guards)
        profile = _gui_profile(baseline)
        simion = available_simion_2020_executable(context.tools.get("simion"))
        if simion is None:
            raise ValueError("IP GUI replay requires the explicit available SIMION 2020 executable")
        launcher = Path(str(files("msplatform.adapters.simion"))) / "resources/ip_gui_replay_native.ps1"
        launcher_record = file_record(launcher.resolve(strict=True))
        operations = [PREPARATION_OPERATION]
        scope = None
        try:
            with standalone_native_store(artifact_store, task_key="ion-processor-gui:" + run_id,
                                         budget=profile["gui_committed_new_bytes"]) as scope:
                scope["required_source_assets"].update(source_assets)
                try:
                    result = run_managed_stage(context, artifact_store=artifact_store,
                        descriptor=dict(project=PROJECT, mode=MODE,
                                        software=["SIMION 2020", "Python 3.11"]),
                        run_id=run_id,
                        payload=dict(lifecycle_stage="prepared", baseline_run=str(baseline),
                                     repeat_fly_count=repeat_fly_count),
                        committed_new_bytes=profile["gui_committed_new_bytes"],
                        commitment_inputs=[launcher_record, *sources, *code_sources.values()],
                        retention=dict(policy_version=1, **{"class": "solver_review"},
                                       reason=profile.get("retention_reason", RETENTION_REASON)),
                        expected_operation_ids=operations, operation_dependencies={},
                        action=partial(_prepare_action, baseline=baseline,
                            repeat_fly_count=repeat_fly_count, profile=profile,
                            launcher_record=launcher_record, code_sources=code_sources),
                        action_record=file_record(Path(__file__).resolve()),
                        completion_api=_completion_policy, use_short_execution_path=True)
                    scope["reported_status"] = result["status"]
                except BaseException as failure:
                    scope["reported_status"] = "failed"
                    _annotate_failure(failure, scope)
                    raise
        except BaseException as failure:
            _annotate_failure(failure, scope)
            raise
        stage = artifact_store.asset_status(scope["produced"][-1])
        return dict(result, store_run_id=scope["parent_run_id"],
            store_run_path=str(scope["published_path"]),
            native_stage_asset_ids=list(scope["produced"]),
            replay_run_path=str(Path(stage["path"]) / "runs" / run_id),
            baseline_consumer_projection_id=projection["baseline_consumer_projection_id"]
            if "baseline_consumer_projection_id" in projection else "ion_processor_gui_private_refine_light_v1")


def _rebase_record(record: Mapping[str, Any], source: Path, target: Path) -> dict[str, Any]:
    path = record_path(record, base_dir=source)
    try:
        relative = path.relative_to(source)
    except ValueError:
        return dict(record)
    return dict(record, path=str(target / relative))


def _rebase_value(value: Any, origins: Sequence[Path], target: Path) -> Any:
    if isinstance(value, dict):
        return {key: _rebase_value(item, origins, target) for key, item in value.items()}
    if isinstance(value, list):
        return [_rebase_value(item, origins, target) for item in value]
    if isinstance(value, str) and Path(value).is_absolute():
        path = Path(value)
        for origin in origins:
            if path.is_relative_to(origin):
                return str(target / path.relative_to(origin))
    return value


def _copy_replay_payload(source: Path, target: Path,
                         source_records: Sequence[Mapping[str, Any]]) -> None:
    identities = {Path(record["path"]).resolve(): record for record in source_records}
    reserved = {
        Path("inputs/execution_request.json"), Path("inputs/capacity_policy.json"),
        Path("logs/capacity_session.json"), Path("logs/file_roles.json"),
        Path("results/execution_completion.json"),
    }
    for path in sorted(source.rglob("*")):
        if not path.is_file() or path.parts[len(source.parts)] not in {"inputs", "simion", "logs", "results"}:
            continue
        relative = path.relative_to(source)
        if relative in reserved or relative.parts[:2] == ("inputs", "owner"):
            continue
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, destination)
        expected = identities[path.resolve()]
        actual = file_record(destination)
        if any(actual[name] != expected[name] for name in ("bytes", "sha256")):
            raise ValueError(f"Stopped GUI replay copy differs: {relative}")
    plan_path = target / "inputs/gui_replay_plan.json"
    plan = _read_store_object(plan_path)
    origins = [source]
    if isinstance(plan.get("gui_iob"), str):
        prepared_origin = Path(plan["gui_iob"]).resolve().parent.parent
        if prepared_origin != source:
            origins.append(prepared_origin)
    def rebase(record):
        for origin in origins:
            rebased = _rebase_record(record, origin, target)
            if rebased != dict(record):
                return rebased
        return dict(record)
    for key in ("baseline_events_record", "baseline_particle_state_record", "workbench_seed_record",
                "workbench_seed_placeholder_record", "geometry_record", "private_iob_record",
                "native_field_preparation_comparison_record"):
        if isinstance(plan.get(key), Mapping):
            plan[key] = rebase(plan[key])
    for key in ("frozen_control_records", "local_native_pa_records"):
        plan[key] = [rebase(record) for record in plan.get(key, [])]
    if isinstance(plan.get("gui_iob"), str):
        plan["gui_iob"] = _rebase_value(plan["gui_iob"], origins, target)
    write_json_atomic(plan_path, plan)
    resolved_path = target / "inputs/resolved_model.json"
    write_json_atomic(resolved_path, _rebase_value(_read_store_object(resolved_path), origins, target))


def _finalize_action(session: RunSession, *, source: Path,
                     source_records: Sequence[Mapping[str, Any]],
                     manual_gui_confirmed: bool,
                     code_sources: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    try:
        run = session.artifact_run_dir
        _freeze_gui_code(session, code_sources)
        _copy_replay_payload(source, run, source_records)
        from msplatform.applications.ip_population_analysis import analyze
        comparison = finalize_replay(run, manual_gui_confirmed, analyzer=analyze)
        summary = _read_store_object(run / "summary.json")
        if (comparison.get("role") != "ion_processor_gui_replay_comparison"
                or summary.get("role") != "ion_processor_functional_summary"):
            raise ValueError("Replay comparison or measured physical summary role is invalid")
        if comparison.get("gui_visual_review") is not manual_gui_confirmed:
            raise ValueError("Manual GUI evidence flag differs from explicit confirmation")
        accepted = (summary.get("status") == "success" and summary.get("functional_status")
                    in {"functional_pass", "exploration_pass"})
        config = _read_store_object(session.run_config)
        config["parameters"].update(workflow=MODE, source_replay_run=str(source),
                                    manual_gui_confirmed=manual_gui_confirmed)
        write_json_atomic(session.run_config, config)
        session.add_input("replay_plan", file_record(run / "inputs/gui_replay_plan.json", "required_evidence"))
        session.add_input("resolved_model", file_record(run / "inputs/resolved_model.json", "required_evidence"))
        outputs = _declare_payload(session)
        return dict(status="success" if accepted else "failed", summary=summary,
            output_paths=outputs,
            required_output_paths=[run / "summary.json", run / "results/gui_comparison.json"],
            retention_preserve_paths=[], manifest_extra_fields={})
    except BaseException as failure:
        try:
            failure.failure_output_paths = _declare_payload(session)
        except BaseException as secondary:
            failure.add_note(f"IP GUI failure evidence selection failed: {secondary!r}")
        raise


def finalize_gui_replay(request: IonProcessorGuiFinalizeRequest, *,
                        context: ExecutionContext, artifact_store: Any, run_id: str) -> dict[str, Any]:
    """Publish a terminal Store copy of one stopped, manually flown replay."""
    if type(request) is not IonProcessorGuiFinalizeRequest:
        raise TypeError("expected IonProcessorGuiFinalizeRequest")
    replay_run = request.replay_run
    manual_gui_confirmed = request.manual_gui_confirmed
    source = replay_run.resolve(strict=True)
    if source.name == run_id:
        raise ValueError("GUI finalization requires a new run_id distinct from its writable source")
    with ExitStack() as guards:
        baseline, sources = _guard_stopped_replay(guards, source)
        source_assets = guards.enter_context(guard_store_manifests(artifact_store,
            [file_record(baseline / "run_manifest.json")]))
        code_sources = _guard_gui_code(guards)
        profile = _gui_profile(source)
        resident = sum(path.stat().st_size for path in source.rglob("*") if path.is_file())
        committed = max(profile["gui_committed_new_bytes"], resident + 64 * 1024**2)
        scope = None
        try:
            with standalone_native_store(artifact_store, task_key="ion-processor-gui-final:" + run_id,
                                         budget=committed) as scope:
                scope["required_source_assets"].update(source_assets)
                try:
                    result = run_managed_stage(context, artifact_store=artifact_store,
                        descriptor=dict(project=PROJECT, mode=MODE,
                                        software=["SIMION 2020", "Python 3.11"]),
                        run_id=run_id,
                        payload=dict(lifecycle_stage="finalized", source_replay_run=str(source),
                                     baseline_run=str(baseline),
                                     manual_gui_confirmed=manual_gui_confirmed),
                        committed_new_bytes=committed,
                        commitment_inputs=[*sources, *code_sources.values()],
                        retention=dict(policy_version=1, **{"class": "solver_review"},
                                       reason=profile.get("retention_reason", RETENTION_REASON)),
                        expected_operation_ids=[], operation_dependencies={},
                        action=partial(_finalize_action, source=source, source_records=sources,
                                       manual_gui_confirmed=manual_gui_confirmed, code_sources=code_sources),
                        action_record=file_record(Path(__file__).resolve()),
                        completion_api=_completion_policy, use_short_execution_path=True)
                    scope["reported_status"] = result["status"]
                except BaseException as failure:
                    scope["reported_status"] = "failed"
                    _annotate_failure(failure, scope)
                    raise
        except BaseException as failure:
            _annotate_failure(failure, scope)
            raise
        stage = artifact_store.asset_status(scope["produced"][-1])
        return dict(result, store_run_id=scope["parent_run_id"],
            store_run_path=str(scope["published_path"]) if scope["published_path"] is not None else None,
            native_stage_asset_ids=list(scope["produced"]),
            replay_run_path=str(Path(stage["path"]) / "runs" / run_id),
            source_replay_run=str(source))
