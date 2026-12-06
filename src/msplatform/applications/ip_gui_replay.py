"""Admit and coordinate isolated IP replay inputs, native seals and recorded comparisons."""
from __future__ import annotations

from contextlib import ExitStack
from functools import partial
from importlib.resources import files
from typing import Mapping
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

import json
from msplatform.results.ip_particle_state import FORMAT, particle_state_path, read_particle_state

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
from msplatform.contracts.particle_events import PARTICLE_STATE_COLUMNS
from msplatform.io.ip_native_events import (
    FORMAT as NATIVE_EVENT_FORMAT, decode_private_event_wire, publish_native_events, read_native_events,
)
from msplatform.io.ip_sample_table import (
    COLUMNS as SAMPLE_COLUMNS, FORMAT as SAMPLE_FORMAT, NAME as SAMPLE_NAME,
    native_sample_rows, publish_samples, read_samples,
)
from msplatform.io.manifest_records import guarded_input_records
from msplatform.results.ip_continuation import current_ip_sample_record, require_bound_input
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
    controls = [
        "frozen_config.lua", "collision_hs1.lua", "source_states.lua", "native_drive.lua",
        "simion_rf_drive.lua", "voltage_waveforms.lua", "processor.fly2", "processor.gem",
        "build_workbench.lua", "scientific_event_csv.lua", "gas_field.lua",
        "collision_hs1_gas.lua", "extraction_force_audit.lua",
    ]
    field_diagnostics = (baseline_run / "inputs/field_diagnostics.json").is_file()
    if field_diagnostics:
        controls.append("probe_native_field.lua")
    if config.get("particle_state_format") != FORMAT:
        raise ValueError("IP GUI baseline must declare the current canonical particle-state format")
    state_path = particle_state_path(baseline_run)
    if state_path.resolve(strict=True) != state_path:
        raise ValueError("IP GUI baseline event table must be owned by the baseline run")
    sample_receipt = baseline_run / "results/batch_merge_receipt.json"
    manifest_records = dict(enumerate(records))
    require_bound_input(manifest_records, baseline_run, sample_receipt)
    sample_record = current_ip_sample_record(baseline_run)
    sample_path = Path(sample_record["path"])
    sample_bound = require_bound_input(manifest_records, baseline_run, sample_path)
    if (sample_bound["bytes"], sample_bound["sha256"].upper()) != (
        sample_record["bytes"], sample_record["sha256"].upper(),
    ):
        raise ValueError("IP GUI baseline sample receipt differs from the publication")
    required = [baseline_run / name for name in (
        "run_config.json", "summary.json", "logs/flight.log", "inputs/resolved_model.json",
    )]
    required.extend((state_path, sample_receipt, sample_path))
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
    field_observations = _sealed_field_observations(baseline_run, manifest, records) if field_diagnostics else None
    return dict(manifest=manifest, verified=verified, config=config, summary=summary, profile=profile,
                field_observations=field_observations,
                baseline_samples_record=sample_record,
                baseline_particle_state_record={**verified[state_path], "path": str(state_path)},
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
    field_observations = projection["field_observations"]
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
    for source, target in ((manifest_path, "baseline_manifest.json"), (baseline_run / "summary.json", "baseline_summary.json")):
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
    # Keep the original bound model; only vendor Lua receives rebased runtime paths.
    (solver / "frozen_config.lua").write_text("return " + lua_literal(config) + "\n", encoding="utf-8")
    builder_source = baseline_run / "simion/build_workbench.lua"
    shutil.copyfile(builder_source, solver / "build_gui_workbench.lua")
    baseline_runtime_record = verified[(baseline_run / "simion/processor.lua").resolve()]
    replay_runtime_record = file_record(solver / "processor.lua")
    runtime_wrapper_changed = baseline_runtime_record["sha256"].upper() != replay_runtime_record["sha256"].upper()
    wrapper_difference = (
        "baseline_exact_copy: runtime bytes identical to frozen baseline; no workspace runtime consumed"
        if not runtime_wrapper_changed else
        "baseline_exact_copy plus explicit repeat-Fly orchestration only; frozen runtime and drive/RF/source/HS1 preserved, no workspace runtime upgrade; repeated trajectory equivalence requires measured comparison"
    )
    plan = dict(schema_version=1, role="ion_processor_gui_replay_plan", repeat_fly_count=repeat_fly_count, repeat_orchestration="official_segment_flym_two_run_calls_with_complete_event_sample_snapshots" if repeat_fly_count == 2 else "single_Fly_default_unchanged", runtime_source_policy="baseline_exact_copy", field_diagnostics_policy="query_new_private_field_using_frozen_probe" if projection["field_diagnostics_enabled"] else "not_declared_by_baseline", field_diagnostics_source_records=field_observations, baseline_run=str(baseline_run), source_profile=profile, baseline_evidence_scope=profile + "_baseline", baseline_manifest_sha256=file_sha256(manifest_path), baseline_samples_record=projection["baseline_samples_record"], baseline_trajectory_storage="verified_immutable_source_reference", baseline_particle_state_record=projection["baseline_particle_state_record"], workbench_seed_record=seed_binding["seed"]["frozen"], workbench_seed_placeholder_record=seed_binding["placeholder"]["frozen"], initial_display_voltage_policy="new private Refine; no builder Fast Adjust; runtime owns time-dependent voltages", native_pa_records=projection["historical_native_records"], baseline_consumer_projection_id="ion_processor_gui_private_refine_light_v1", baseline_retirement_verified=projection["retired"], baseline_retirement_record=projection["retirement_record"], source_PA_bytes_consumed=False, baseline_consumed_records=list(verified.values()), field_diagnostics_enabled=projection["field_diagnostics_enabled"], pa_policy="new_private_refine_from_frozen_GEM_no_baseline_PA_clone", construction_status="inputs_prepared_no_field_or_IOB_yet", geometry_record=file_record(solver / "processor.gem"), frozen_control_records=[file_record(solver / name) for name in sorted(set(controls + ["processor.lua", "build_gui_workbench.lua"]))], expected_native_members=projection["expected_native_members"], local_native_pa_records=[], initial_local_pa0_record=None, builder_source_record=file_record(builder_source), workbench_save_policy="IOB save may persist associated private GUI PA0; no baseline native PA is vendor-opened; private numbered responses remain byte-identical", baseline_runtime_record=baseline_runtime_record, replay_runtime_record=replay_runtime_record, runtime_wrapper_changed=runtime_wrapper_changed, wrapper_difference=wrapper_difference, gui_iob=str(solver / "processor.iob"), grouped=0, random_seed=config["numerics"]["seed"], trajectory_quality=config["numerics"]["trajectory_quality"], retain_trajectories=1, gui_manual_fly_completed=False)
    _write(inputs / "gui_replay_plan.json", plan)
    run_config = _read(run / "run_config.json")
    run_config.setdefault("inputs", {}).update({"baseline_manifest": str(manifest_path), "public_workbench_seed": str(seed), "public_seed_placeholder": str(placeholder), **{f"baseline_light_{index}": str(path) for index, path in enumerate(verified)}})
    run_config["inputs"]["baseline_samples"] = projection["baseline_samples_record"]["path"]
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
    _record_native_field_preparation_comparison(run, plan)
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
    config["parameters"]["native_field_construction"] = plan["construction_status"]
    _write(run / "run_config.json", config)
    return plan


def _field_paths(owner: Path) -> tuple[Path, ...]:
    from msplatform.results.ip_field_diagnostics import OBSERVATION_NAME

    return tuple(owner / "results" / name for name in (
        OBSERVATION_NAME, "native_field_samples.parquet", "native_potential_audit.parquet",
    ))


def _sealed_field_observations(owner: Path, manifest: dict, available=None) -> dict:
    """Bind the original field model and both exact observations to one published owner."""
    if available is None:
        available = [*manifest.get("inputs", {}).values(), *manifest.get("outputs", [])]
    records = dict(enumerate(available))
    selected = {}
    paths = (owner / "inputs/resolved_model.json", *_field_paths(owner))
    for key, path in zip(("model", "receipt", "local", "audit"), paths, strict=True):
        if path.resolve(strict=True) != path:
            raise ValueError("IP GUI field authority must be an exact published path")
        record = require_bound_input(records, owner, path)
        selected[key] = {**record, "path": str(path)}
    return selected


def _record_native_field_preparation_comparison(run: Path, plan: dict) -> dict:
    """Compare corresponding typed measurements; never claim Fly or GUI review."""
    result = dict(schema_version=2, role="ion_processor_native_field_preparation_comparison",
                  comparison_scope="new_private_refine_samples_vs_manifest_bound_baseline_samples",
                  numerical_differences_are_diagnostic_only=True, solver_fly_executed=False,
                  gui_operated=False, gui_visual_review=False, trajectory_equivalence_verified=False,
                  qualification="sampled_field_preparation_only", tables={})
    if not plan["field_diagnostics_enabled"]:
        result["status"] = "not_declared_by_baseline"
    else:
        from msplatform.results.ip_field_diagnostics import AUDIT, LOCAL, open_native_field_observations

        baseline = Path(plan["baseline_run"])
        manifest_path = baseline / "run_manifest.json"
        if file_sha256(manifest_path) != plan["baseline_manifest_sha256"]:
            raise ValueError("baseline manifest identity changed during field preparation")
        manifest = _read(manifest_path)
        if manifest.get("project") != PROJECT or manifest.get("status") not in {"success", "failed"}:
            raise ValueError("field comparison requires terminal IP baseline evidence")
        expected = _sealed_field_observations(baseline, manifest)
        if expected != plan["field_diagnostics_source_records"]:
            raise ValueError("IP GUI prepared plan substituted a baseline field authority")
        actual = dict(zip(("model", "receipt", "local", "audit"),
                          (file_record(p) for p in (run / "inputs/resolved_model.json", *_field_paths(run))),
                          strict=True))
        if (actual["model"]["sha256"].upper(), actual["model"]["bytes"]) != (
                expected["model"]["sha256"].upper(), expected["model"]["bytes"]):
            raise ValueError("prepared IP GUI field model differs from its original sealed model")
        identity = {"stage_id", "section_id", "sample_kind", "t_us", "x_mm", "y_mm", "z_mm", "electrode"}

        def load(observed, table):
            with open_native_field_observations(observed["receipt"], resolved_model=observed["model"],
                                                table=table, batch_size=32768) as (schema, batches):
                return schema.names, [row for batch in batches for row in batch.to_pylist()]

        for table, key in ((LOCAL, "local"), (AUDIT, "audit")):
            fields, rows = load(actual, table)
            baseline_fields, baseline_rows = load(expected, table)
            comparison = compare_replay_rows(fields, rows, baseline_fields, baseline_rows,
                                             identity_fields=identity.intersection(fields))
            prepared = {**actual[key], "path": Path(actual[key]["path"]).relative_to(run).as_posix()}
            result["tables"][key] = dict(baseline=expected[key], prepared=prepared, **comparison)
        result.update(status="compared",
                      all_sampled_values_within_existing_comparison_tolerances=all(
                          table["passed"] for table in result["tables"].values()))
    (run / "results").mkdir(exist_ok=True)
    _write(run / "results/native_field_preparation_comparison.json", result)
    return result


def _verify_active_gui_receipts(run: Path, config: dict, events: list[dict]) -> dict:
    """Validate actual full-cohort and HS1 receipts for the new declared policy."""
    n = config["numerics"]
    if n.get("collision_rng_policy") != "per_global_particle_seed_v1":
        return dict(verified=False, scope="legacy_policy_no_new_HS1_binding_claim")
    expected_ids = validate_gui_source_terminal_rows(events, config["source"]["particle_count"])
    seeds = read_gui_receipt_rows(run, "collision_rng_seeds.csv")
    validate_gui_seed_rows(seeds, expected_ids, n)
    audit = read_gui_receipt_rows(run, "hs1_bound_parameters.csv")
    validate_gui_hs1_rows(audit, config)
    return dict(verified=True, source_count=len(expected_ids), terminal_count=len(expected_ids),
                seed_receipt_verified=True, hs1_binding_verified=True,
                pressure_semantics="zero fallback; frozen runtime pressure callback supplies HP/LP gas")


# Preserve the old measured-wire absolute tolerance, 1e-9 mm/us, in SI.
_EVENT_VELOCITY_ABSOLUTE_M_S = 1e-6
_EVENT_OBSERVATION_FIELDS = (
    "particle_id", "event", "terminal_reason", "time_us",
    "axial_z_mm", "transverse_x_mm", "transverse_y_mm",
    "velocity_axial_m_s", "velocity_x_m_s", "velocity_y_m_s",
)


def _project_native_event(row, *, transformed):
    # The canonical particle-state writer uses this frame permutation and
    # one mm/us -> m/s conversion; compare directly in canonical units.
    axes = "zxy" if transformed else "xzy"
    return dict(zip(_EVENT_OBSERVATION_FIELDS, (
        row["particle_id"], row["event"], row["reason"], row["t_us"],
        *(row[axis + "_mm"] for axis in axes),
        *(row["v" + axis + "_mm_us"] * 1000 for axis in axes),
    ), strict=True))


def _private_observation_paths(run, prefix):
    return run / "results" / (prefix + "native_events.parquet"), run / "results" / (prefix + SAMPLE_NAME)


def _gui_observation_arms(repeat_count):
    if type(repeat_count) is not int or repeat_count not in (1, 2):
        raise ValueError("invalid GUI repeat count")
    return ("", "repeat_1_", "repeat_2_") if repeat_count == 2 else ("",)


def _materialize_gui_observations(run: Path, *, count: int, repeat_count: int) -> dict:
    """Project stopped SIMION's wire once into run-private typed observation tables."""
    records = {}
    for prefix in _gui_observation_arms(repeat_count):
        wire_events = run / "simion" / (prefix + "events.csv")
        wire_samples = run / "simion" / (prefix + "samples.csv")
        if any(path.resolve(strict=True) != path for path in (wire_events, wire_samples)):
            raise ValueError("IP GUI stopped observations escape the private workspace")
        event_path, sample_path = _private_observation_paths(run, prefix)
        publish_native_events(event_path, decode_private_event_wire(wire_events, count=count))
        publish_samples(sample_path, native_sample_rows(wire_samples, count=count))
        records[prefix] = (
            {**file_record(event_path, "required_evidence"), "format": NATIVE_EVENT_FORMAT},
            {**file_record(sample_path, "required_evidence"), "format": SAMPLE_FORMAT},
        )
    return records


def finalize_replay(run: Path, manual_gui_confirmed: bool = False, *,
                    observations: dict, analyzer: Callable[[Path], dict]) -> dict:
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
    projection = validate_baseline_for_private_gui(baseline)
    if plan.get("baseline_retirement_record"):
        verify_record("baseline completed retirement receipt", plan["baseline_retirement_record"])
    for index, record in enumerate(plan["local_native_pa_records"]):
        verify_record(f"GUI immutable native basis/family {index}", record)
    current_pa0 = file_record(run / "simion/processor.pa0")
    pa0_changed = current_pa0["sha256"] != plan["initial_local_pa0_record"]["sha256"]
    for name in ("baseline_particle_state_record", "baseline_samples_record"):
        if plan.get(name) != projection[name]:
            raise ValueError(f"GUI replay {name} differs from its manifest-bound current baseline")
    count = projection["config"]["source"]["particle_count"]
    state_record = projection["baseline_particle_state_record"]
    with guarded_input_records([state_record]):
        expected_states = read_particle_state(Path(state_record["path"]))
    expected_samples = list(read_samples(projection["baseline_samples_record"]))
    validate_gui_source_terminal_rows(expected_states, count)
    if any(row["particle_id"] > count for row in expected_samples):
        raise ValueError("IP GUI baseline sample is outside the frozen original cohort")
    arms = _gui_observation_arms(plan["repeat_fly_count"])
    if set(observations) != set(arms):
        raise ValueError("IP GUI typed observation arms differ from the prepared replay")
    for prefix in arms:
        event_ref, sample_ref = observations[prefix]
        for ref, path in zip((event_ref, sample_ref), _private_observation_paths(run, prefix), strict=True):
            if Path(ref["path"]) != path or path.resolve(strict=True) != path:
                raise ValueError("IP GUI typed observation differs from its owned arm")
    config = _read(run / "inputs/resolved_model.json")
    if config.get("coordinate_transform") != projection["config"].get("coordinate_transform"):
        raise ValueError("IP GUI replay and canonical baseline use different event axes")
    transformed = "coordinate_transform" in projection["config"]
    events = list(read_native_events(observations[""][0]))
    native_receipts = _verify_active_gui_receipts(run, config, events)
    measured = analyzer(run)
    profile = _read(run / "inputs/resolved_model.json").get("source_profile")
    if profile != plan.get("source_profile") or measured.get("source_profile") != profile:
        raise ValueError("replay source profile differs from frozen baseline")
    measured_status = measured.get("functional_status", measured["status"])
    if not measured_status.startswith(profile + "_"):
        raise ValueError("replay status would upgrade its frozen source profile")
    def compare_private(fields, actual, recorded, *, absolute_by_field=None):
        try:
            return compare_replay_rows(fields, list(actual), fields, recorded, absolute_by_field=absolute_by_field)
        except ValueError as exc:
            return dict(passed=False, difference=str(exc))

    def event_comparison(actual):
        return compare_private(_EVENT_OBSERVATION_FIELDS,
                               (_project_native_event(row, transformed=transformed) for row in actual),
                               expected_states, absolute_by_field={
                                   key: _EVENT_VELOCITY_ABSOLUTE_M_S for key in _EVENT_OBSERVATION_FIELDS[-3:]
                               })

    def sample_comparison(prefix):
        return compare_private(SAMPLE_COLUMNS, read_samples(observations[prefix][1]), expected_samples)

    raw = event_comparison(events)
    samples = sample_comparison("")
    canonical = compare_private(PARTICLE_STATE_COLUMNS, read_particle_state(particle_state_path(run)),
                                expected_states)
    repeats = [
        dict(repeat_index=index, raw_events=event_comparison(read_native_events(observations[prefix][0])),
             sampled_trajectory=sample_comparison(prefix))
        for index, prefix in enumerate(arms[1:], 1)
    ]
    repeat_equivalence = all(row["raw_events"]["passed"] and row["sampled_trajectory"]["passed"] for row in repeats)
    result = dict(schema_version=1, role="ion_processor_gui_replay_comparison", comparison_scope="manual_gui_replay_vs_baseline" if manual_gui_confirmed else "headless_replay_vs_baseline", numerical_equivalence=raw["passed"] and canonical["passed"] and samples["passed"] and repeat_equivalence, repeat_fly_count=plan["repeat_fly_count"], repeated_fly_comparisons=repeats, gui_pa0_record=current_pa0, gui_pa0_changed=pa0_changed, source_native_family_verified=False, source_PA_bytes_consumed=False, baseline_light_projection_verified=True, native_receipts=native_receipts, exact_trajectory_match_required=False, local_immutable_basis_verified=True, workbench_save_policy=plan["workbench_save_policy"], comparison_coverage="all_recorded_events_and_samples_not_every_integration_step", sampled_trajectory=samples, gui_visual_review=bool(manual_gui_confirmed), manual_gui_confirmed=bool(manual_gui_confirmed), source_profile=profile, qualification="recorded_replay_comparison_only", measured_functional_status=measured_status, raw_events=raw, canonical_particle_state=canonical, baseline_manifest_sha256=plan["baseline_manifest_sha256"])
    result["measured_event_comparison"] = dict(
        observation_unit="one native mm/us to canonical m/s conversion",
        ordering="recorded callback order including equal-time rows",
        baseline="manifest-bound current particle_state.parquet",
        scope="numerical equivalence; not original CSV wire byte identity",
    )
    _write(run / "results/gui_comparison.json", result)
    return result


MODE = "native_gui_replay"
PREPARATION_OPERATION = "native_gui_preparation"
FIELD_PROBE_OPERATION = "native_gui_field_observation"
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
                "event_codec": "io/ip_native_events.py",
                "particle_state_codec": "results/ip_particle_state.py",
                "frozen_runtime": "results/ip_frozen_runtime.py",
                "comparison": "analysis/ip_gui_replay.py",
                "population": "applications/ip_population_analysis.py",
                "sample_codec": "io/ip_sample_table.py"}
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
    profile = read_frozen_runtime_profile(run)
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
        for record in projection["field_observations"].values():
            _append_source(records, record, baseline)
    for record in records:
        stack.enter_context(guarded_file_identity(
            record["path"], expected_bytes=record["bytes"], expected_sha256=record["sha256"]))
    return projection, records


def _declare_payload(session: RunSession) -> list[Path]:
    for path in session.artifact_run_dir.rglob("*"):
        if path.is_file() and path.name != "run_manifest.json" and str(path) not in session.file_roles:
            session.declare_file(path, classify_file(path))
    return [path for path in session.artifact_run_dir.rglob("*")
            if path.is_file() and path.name not in {"run_config.json", "run_manifest.json"}]


def _publish_gui_prepared_fields(session, *, run, plan, limits, launcher, immutable):
    from msplatform.applications.ip_field_observation_publication import publish_stopped_field_observations

    run = run.resolve(strict=True)
    model = file_record(run / "inputs/resolved_model.json")
    original = plan["field_diagnostics_source_records"]["model"]
    verify_record("IP GUI original frozen field model", original)
    if (model["sha256"].upper(), model["bytes"]) != (original["sha256"].upper(), original["bytes"]):
        raise ValueError("IP GUI field probe requires the original sealed model bytes")
    probe = run / "simion/probe_native_field.lua"
    if "MSPLATFORM_IP_FIELD_WIRE_DIR" not in probe.read_text(encoding="utf-8-sig"):
        raise ValueError("IP GUI current probe does not support private field exchange")
    field_work = session.native_work_directory().resolve(strict=True)
    wire_dir = field_work / "potential-audit"
    wire_dir.mkdir()
    receipt = session.run_process(
        FIELD_PROBE_OPERATION, executable=session.context.powershell_executable,
        arguments=[*native_preparation_arguments(launcher, session.context.tools["simion"]), "-FieldOnly"],
        role="SIMION", stage="prepare", limits=limits, run_in_native_work=True,
        environment={"MSPLATFORM_IP_FIELD_WIRE_DIR": str(wire_dir)},
        immutable_input_records=(*immutable, original, model, *plan["frozen_control_records"]),
    )
    observation = receipt.get("observation", {})
    pid = observation.get("root_process_id")
    birth = observation.get("root_process_started_at_utc_ticks")
    ops = [op["observation"] for op in session.operations if op["operation_id"] == FIELD_PROBE_OPERATION]
    if (not session.writers_stopped or type(pid) is not int or pid < 1
            or type(birth) is not int or birth < 1 or type(observation.get("exit_code")) is not int
            or observation["exit_code"] != 0
            or ops != [dict(exit_confirmed=True, returncode=0, process_id=pid,
                            process_started_at_utc_ticks=birth)]):
        raise RuntimeError("IP GUI field writer lacks its original successful stopped identity")
    publish_stopped_field_observations(run, field_work, store_root=session.artifact_root.resolve(strict=True),
                                       prepared_model_sha256=original["sha256"])
    return list(_field_paths(run))


def _prepare_action(session: RunSession, *, baseline: Path, repeat_fly_count: int,
                    profile: Mapping[str, Any], launcher_record: Mapping[str, Any],
                    code_sources: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    try:
        run = session.artifact_run_dir
        _freeze_gui_code(session, code_sources)
        plan = prepare_replay(run, baseline, repeat_fly_count)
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
        observation_paths = _publish_gui_prepared_fields(
            session, run=run, plan=plan, limits=limits, launcher=Path(launcher_record["path"]),
            immutable=(launcher_record, frozen_launcher, file_record(execution_path)),
        ) if plan["field_diagnostics_enabled"] else []
        record_prepared_native_family(run)
        summary = dict(schema_version=1, role="ion_processor_gui_replay_summary",
            preparation_status="gui_replay_prepared", baseline_run=str(baseline),
            field_construction="new_private_refine_from_frozen_GEM",
            gui_fly_completed=False, trajectory_equivalence_verified=False,
            next_action="Pass this prepared Store run to the managed GUI replay command; click Fly in the owned window, then close it. Preparation did not execute Fly.",
            user_fly_trajectory_growth_reserved=False)
        write_json_atomic(run / "summary.json", summary)
        outputs = _declare_payload(session)
        return dict(status="success", summary=summary, output_paths=outputs,
            required_output_paths=[run / "summary.json", plan_path, run / "simion/processor.iob", *observation_paths],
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
        dependencies = {}
        if projection["field_diagnostics_enabled"]:
            operations.append(FIELD_PROBE_OPERATION)
            dependencies[FIELD_PROBE_OPERATION] = [PREPARATION_OPERATION]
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
                        expected_operation_ids=operations, operation_dependencies=dependencies,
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


PRIVATE_REPLAY_BUILD = "build_private_ip_gui_workbench"
GUI_FIELD_DERIVATIVE_OPERATION = "ip-gui-field-derivative"


def _gui_finalize_operation_graph(plan: Mapping[str, Any]) -> tuple[list[str], dict[str, list[str]]]:
    from msplatform.adapters.simion.ip_gui_replay import MANUAL_FLY_OPERATION

    enabled = plan.get("field_diagnostics_enabled")
    if type(enabled) is not bool:
        raise ValueError("IP GUI prepared plan lacks a Boolean field diagnostic selection")
    operations = [PRIVATE_REPLAY_BUILD, MANUAL_FLY_OPERATION]
    dependencies = {MANUAL_FLY_OPERATION: [PRIVATE_REPLAY_BUILD]}
    if enabled:
        operations.append(GUI_FIELD_DERIVATIVE_OPERATION)
        dependencies[GUI_FIELD_DERIVATIVE_OPERATION] = [MANUAL_FLY_OPERATION]
    return operations, dependencies


def _stage_private_manual_replay(session: RunSession, *, prepared: Path,
                                 baseline_runtime_record: Mapping[str, Any],
                                 executable: Path, limits: Mapping[str, Any]) -> tuple[Path, list[dict]]:
    """Stage only sealed prepared members, then build (never copy) the private IOB.

    The caller holds the prepared and baseline Store claims through publication.
    This phase performs no Refine or Fly.
    """
    prepared = prepared.resolve(strict=True)
    manifest = _read_store_object(prepared / "run_manifest.json")
    if manifest.get("project") != PROJECT or manifest.get("mode") != MODE or manifest.get("status") != "success":
        raise ValueError("IP GUI Fly requires a sealed successful preparation")
    records = dict(enumerate(manifest.get("outputs", [])))

    def source_record(relative):
        path = prepared / relative
        if not path.is_relative_to(prepared) or path.resolve(strict=True) != path:
            raise ValueError("IP GUI prepared member escapes its recorded owner")
        return {**require_bound_input(records, prepared, path), "path": str(path)}

    plan_record = source_record(Path("inputs/gui_replay_plan.json"))
    config_record = source_record(Path("inputs/resolved_model.json"))
    plan = _read_store_object(Path(plan_record["path"]))
    if plan.get("construction_status") != "private_refine_and_native_IOB_prepared_not_flown":
        raise ValueError("IP GUI source is not an unflown preparation")
    expected_operations, _ = _gui_finalize_operation_graph(plan)
    if tuple(session.expected_operation_ids) != tuple(expected_operations):
        raise ValueError("IP GUI actions differ from the frozen build, Fly and diagnostic graph")
    prior = dict(plan.get("baseline_runtime_record", {}))
    prior_path = record_path(prior, base_dir=Path(plan["baseline_run"])).resolve(strict=True)
    if {**prior, "path": str(prior_path)} != baseline_runtime_record:
        raise ValueError("IP GUI prepared runtime differs from its guarded baseline")
    verify_record("IP GUI exact baseline runtime", dict(baseline_runtime_record))
    config = _read_store_object(Path(config_record["path"]))
    work = session.native_work_directory().resolve(strict=True)
    if any(work.iterdir()):
        raise ValueError("IP GUI private work must be empty before preparation")
    local = work / "simion"
    local.mkdir()
    controls = set()
    for item in plan["frozen_control_records"]:
        name = Path(item["path"]).name
        if not name or name in controls or Path(name).suffix not in {".lua", ".fly2", ".gem"}:
            raise ValueError("IP GUI prepared control names are not unique")
        record = source_record(Path("simion") / name)
        if (record["sha256"].upper(), record["bytes"]) != (item["sha256"].upper(), item["bytes"]):
            raise ValueError("IP GUI prepared control differs from its manifest")
        controls.add(name)
    if not {"build_gui_workbench.lua", "native_run_path.lua", "processor.lua", "processor.fly2"} <= controls:
        raise ValueError("IP GUI private Workbench inputs are incomplete")
    native_names = plan["expected_native_members"]
    if (len(native_names) != len(set(native_names)) or "processor.pa0" not in native_names
            or any(not name.startswith("processor.pa") or Path(name).name != name for name in native_names)):
        raise ValueError("IP GUI prepared PA family naming differs")
    admitted = []

    def copy(relative, *, hold=True):
        record = source_record(relative)
        source = Path(record["path"])
        destination = work / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        copied = freeze_file(source, destination, retention_role="required_evidence")
        if (copied["bytes"], copied["sha256"].upper()) != (record["bytes"], record["sha256"].upper()):
            raise ValueError("IP GUI private copy differs from its prepared manifest")
        if hold:
            admitted.append(copied)
        return copied

    for path in sorted((prepared / "inputs").glob("*.json")):
        if path.name in {"capacity_policy.json", "execution_request.json", "gui_replay_plan.json",
                         "resolved_model.json", "resource_budget.json"}:
            continue
        copy(path.relative_to(prepared))
    regenerated = {"processor.lua", "frozen_config.lua"}
    for name in sorted(controls - regenerated):
        copy(Path("simion") / name)
    for name in native_names:
        copy(Path("simion") / name, hold=name != "processor.pa0")
    seed_name = Path("simion/iob_seed/1_instance_seed.iob")
    seed = copy(seed_name)
    placeholder = copy(seed_name.with_name("iob_seed_placeholder_01.pa0"))
    config["workbench_seed_path"] = seed["path"]
    config["workbench_seed_records"] = {"seed": {"frozen": seed}, "placeholder": {"frozen": placeholder}}
    config["native_field"] = dict(config["native_field"], directory=str(local))
    local_config = local / "frozen_config.lua"
    local_config.write_text("return " + lua_literal(config) + "\n", encoding="utf-8")
    admitted.append(file_record(local_config, "required_evidence"))
    runtime = local / "processor.lua"
    runtime.write_bytes(Path(baseline_runtime_record["path"]).read_bytes())
    repeat_count = plan["repeat_fly_count"]
    if type(repeat_count) is not int or repeat_count not in (1, 2):
        raise ValueError("IP GUI requested repeat count differs")
    if repeat_count == 2:
        with runtime.open("a", encoding="utf-8") as stream:
            stream.write(render_repeat_fly_orchestration(local))
    admitted.append(file_record(runtime, "required_evidence"))

    workbench = local / "processor.iob"
    if workbench.exists():
        raise ValueError("IP GUI workbench must not pre-exist the actual private build")
    result = session.run_process(PRIVATE_REPLAY_BUILD, executable=executable,
        arguments=["--nogui", "--noprompt", "lua", str(local / "build_gui_workbench.lua")],
        role="SIMION", stage=PRIVATE_REPLAY_BUILD, limits=limits,
        immutable_input_records=(*admitted, plan_record, config_record), run_in_native_work=True)
    if (result["observation"]["exit_code"] != 0 or not session.writers_stopped
            or not workbench.is_file() or workbench.resolve(strict=True) != workbench):
        raise ValueError("IP GUI private workbench build has no stopped successful result")
    inputs = work / "inputs"
    inputs.mkdir(exist_ok=True)
    (work / "results").mkdir()
    # Analysis sees the exact prepared science JSON, not private vendor path lowering.
    copy(Path("inputs/resolved_model.json"))
    plan["local_native_pa_records"] = [row for row in admitted if Path(row["path"]).name in native_names]
    plan["initial_local_pa0_record"] = file_record(local / "processor.pa0")
    _write(inputs / "gui_replay_plan.json", plan)
    return workbench, admitted


def _publish_gui_field_derivative(source: Path, run: Path, *, session: RunSession, limits) -> list[Path]:
    from msplatform.applications.ip_field_derivative_worker import render_verified_derivative

    manifest_path = source / "run_manifest.json"
    manifest_record = file_record(manifest_path)
    output = run.resolve(strict=True) / "results"
    work = session.native_work_directory() / "field_derivative"
    work.mkdir()

    def launch(arguments, records):
        receipt = session.run_process(
            GUI_FIELD_DERIVATIVE_OPERATION, executable=session.context.python_executable,
            arguments=arguments, role="GATE", stage="postprocess", limits=limits,
            immutable_input_records=records, run_in_native_work=True,
        )
        if receipt["observation"]["exit_code"] != 0:
            raise RuntimeError("IP GUI field derivative failed; see recorded process evidence")

    with guarded_input_records([manifest_record]):
        observed = _sealed_field_observations(source, _read(manifest_path))
        rendered = render_verified_derivative(
            source, observation_receipt=observed["receipt"], resolved_model=observed["model"],
            output=output, owner_manifest=manifest_record, work=work, launch=launch,
            account=lambda: None, output_name_only=True,
            field_identity=dict(construction_policy="prepared_gui_refine",
                owner_manifest_sha256=manifest_record["sha256"],
                observation_receipt_sha256=observed["receipt"]["sha256"]),
        )
    return [output / "field_diagnostics.json", *(output / entry["path"] for entry in rendered["outputs"])]


def _materialize_gui_force_observations(scratch: Path, *, config: dict, event_record: dict) -> dict | None:
    """Decode only the last stopped Fly's two force wires under its admitted event cohort."""
    if "extraction_force_audit" not in config:
        return None
    from msplatform.io.ip_force_observations import (
        TABLES, decode_owned_force_batch, format_id, publish_force_observations,
    )

    final_events = scratch / "results/native_events.parquet"
    if Path(event_record["path"]) != final_events or final_events.resolve(strict=True) != final_events:
        raise ValueError("IP GUI force observation requires its exact final Fly event cohort")
    ids = validate_gui_source_terminal_rows(
        list(read_native_events(event_record)), config["source"]["particle_count"],
    )
    paths = {table: scratch / "simion" / (stem + ".csv") for table, (stem, _, _) in TABLES.items()}
    for path in paths.values():
        if path.resolve(strict=True) != path:
            raise ValueError("IP GUI force observation wire escapes its private work")
    records = {}
    for table, (stem, _, _) in TABLES.items():
        target = scratch / "results" / (stem + ".parquet")
        publish_force_observations(
            table, target, decode_owned_force_batch(table, file_record(paths[table]), local_ids=ids, offset=0),
        )
        records[table] = {**file_record(target, "required_evidence"), "format": format_id(table)}
    return records


def _publish_gui_force_results(scratch: Path, run: Path, source: Path, force_records: dict) -> list[Path]:
    """Freeze the actual v3 products without rebasing their same-run typed authority."""
    from msplatform.io.ip_force_observations import require_force_observation_record
    from msplatform.results.ip_force_budget import current_source_records, open_current_force_budget_table

    relative = Path("results/extraction_force_budget")
    private = scratch / relative
    budget = private / "budget.json"
    document = _read_store_object(budget)
    bound = current_source_records(document["source_records"])
    model_ref, state_ref, steps_ref, impulses_ref = bound
    for ref in bound:
        verify_record("IP GUI actual force source", ref, base_dir=scratch)
    for table, ref in (("steps", steps_ref), ("impulses", impulses_ref)):
        observed = require_force_observation_record(scratch, table, force_records[table])
        if (observed["bytes"], observed["sha256"].upper()) != (ref["bytes"], ref["sha256"].upper()):
            raise ValueError("IP GUI force report did not consume the selected final Fly observation")

    manifest = source / "run_manifest.json"
    with guarded_input_records([file_record(manifest)]):
        document_source = _read_store_object(manifest)
        if document_source.get("project") != PROJECT or document_source.get("status") != "success":
            raise ValueError("IP GUI force needs its successful sealed preparation")
        available = dict(enumerate([*document_source.get("inputs", {}).values(),
                                    *document_source.get("outputs", [])]))
        source_model = source / model_ref["path"]
        if source_model.resolve(strict=True) != source_model:
            raise ValueError("IP GUI force requires the prepared run's exact resolved model path")
        original = require_bound_input(available, source, source_model)
        if (original["bytes"], original["sha256"].upper()) != (model_ref["bytes"], model_ref["sha256"].upper()):
            raise ValueError("IP GUI force model was not the actual sealed prepared input")
        target_model = run / model_ref["path"]
        outputs = []
        if not target_model.exists():
            target_model.parent.mkdir(parents=True, exist_ok=True)
            freeze_file(source_model, target_model, retention_role="required_evidence")
            outputs.append(target_model)
    for ref in (model_ref, state_ref):
        verify_record("IP GUI published force source", ref, base_dir=run)

    def transfer(src, dest):
        if src.resolve(strict=True) != src:
            raise ValueError("IP GUI force product is not an exact owned file")
        dest.parent.mkdir(parents=True, exist_ok=True)
        freeze_file(src, dest, retention_role="required_evidence")
        outputs.append(dest)

    # The renderer selects the six typed table records and its one figure
    # has two fixed formats. Check the full list before copying observations.
    budget_record = file_record(budget)
    figures = ("impulse_phase_space.png", "impulse_phase_space.svg")
    for filename in figures:
        path = private / filename
        if path.resolve(strict=True) != path or not path.is_file() or path.stat().st_size == 0:
            raise ValueError("IP GUI force figure is missing or not an owned file")
    filenames = []
    for table, record in document["tables"].items():
        with open_current_force_budget_table(budget_record, table, batch_size=32768):
            pass
        filenames.append(record["file"]["path"])
    for ref in (steps_ref, impulses_ref):
        transfer(scratch / ref["path"], run / ref["path"])
        verify_record("IP GUI published typed force input", ref, base_dir=run)
    for filename in (*filenames, *figures, "budget.json"):
        transfer(private / filename, run / relative / filename)
    return outputs


def _finalize_action(session: RunSession, *, source: Path,
                     baseline_runtime_record: Mapping[str, Any],
                     manual_gui_confirmed: bool, limits: Mapping[str, Any],
                     code_sources: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """Own the prepared operation graph and publish canonical scientific evidence."""
    from msplatform.adapters.simion.ip_gui_replay import run_private_manual_fly
    from msplatform.applications.ip_population_analysis import analyze_admitted_population

    _freeze_gui_code(session, code_sources)
    executable = available_simion_2020_executable(session.context.tools.get("simion"))
    if executable is None:
        raise ValueError("IP GUI Fly requires an explicit available SIMION 2020 executable")
    workbench, immutable = _stage_private_manual_replay(
        session, prepared=source, baseline_runtime_record=baseline_runtime_record,
        executable=executable, limits=limits,
    )
    stopped = run_private_manual_fly(session, executable=executable, workbench=workbench,
                                     immutable_records=immutable, limits=limits)
    scratch = workbench.parent.parent
    if scratch != session.native_work_directory().resolve(strict=True):
        raise ValueError("IP GUI Workbench does not belong to this session's native work")
    config = _read_store_object(scratch / "inputs/resolved_model.json")
    plan = _read_store_object(scratch / "inputs/gui_replay_plan.json")
    observations = _materialize_gui_observations(
        scratch, count=config["source"]["particle_count"], repeat_count=plan["repeat_fly_count"],
    )
    event, sample = observations[""]
    force_records = _materialize_gui_force_observations(scratch, config=config, event_record=event)
    # The current manual launch flag is requested *before* actual interaction.
    # Do not let it manufacture the independent operator's visual attestation.
    comparison = finalize_replay(
        scratch, False, observations=observations,
        analyzer=partial(analyze_admitted_population, output_directory=None,
                         sample_record=sample, event_record=event, force_records=force_records),
    )
    summary = _read_store_object(scratch / "summary.json")
    if comparison.get("role") != "ion_processor_gui_replay_comparison" or summary.get("role") != "ion_processor_functional_summary":
        raise ValueError("IP GUI measured result roles differ from the admitted contracts")

    run = session.artifact_run_dir
    comparison["gui_pa0_record"] = {key: comparison["gui_pa0_record"][key] for key in ("bytes", "sha256")}
    comparison.update(comparison_scope="managed_visible_gui_replay_vs_baseline",
                      operator_requested_manual_gui=manual_gui_confirmed, window_style="Normal",
                      native_stopped_operation=stopped)
    if force_records is not None:
        comparison["force_observations"] = {"scope": "last_completed_manual_fly_only",
                                            "repeated_fly_force_comparisons": 0}
    comparison_path = run / "results/gui_comparison.json"
    write_json_atomic(comparison_path, comparison, allow_nan=False)
    outputs = [run / "summary.json", comparison_path]
    freeze_file(scratch / "summary.json", outputs[0], retention_role="required_evidence")
    for name in ("particle_state.parquet", SAMPLE_NAME):
        target = run / "results" / name
        freeze_file(scratch / "results" / name, target, retention_role="required_evidence")
        outputs.append(target)
    if (scratch / "inputs/diagnostics.json").is_file():
        from msplatform.applications.ip_gui_diagnostic_delivery import publish_gui_population_diagnostics

        prepared_manifest = _read_store_object(source / "run_manifest.json")
        bound = dict(enumerate(prepared_manifest.get("outputs", [])))
        diagnostic_inputs = {}
        for name in ("resolved_model.json", "diagnostics.json", "source_context.json"):
            path = source / "inputs" / name
            if name == "source_context.json" and not path.is_file():
                continue
            diagnostic_inputs[name] = {**require_bound_input(bound, source, path), "path": str(path)}
        outputs.extend(publish_gui_population_diagnostics(scratch, run, diagnostic_inputs))
    if plan["field_diagnostics_enabled"]:
        outputs.extend(_publish_gui_field_derivative(source, run, session=session, limits=limits))
    if force_records is not None:
        outputs.extend(_publish_gui_force_results(scratch, run, source, force_records))
    accepted = (comparison.get("numerical_equivalence") is True
                and comparison["native_receipts"].get("verified") is True
                and summary.get("status") == "success"
                and summary.get("functional_status") in {"functional_pass", "exploration_pass"})
    return dict(status="success" if accepted else "failed", summary=summary, output_paths=outputs,
                required_output_paths=outputs, retention_preserve_paths=[], manifest_extra_fields={})


def finalize_gui_replay(request: IonProcessorGuiFinalizeRequest, *,
                        context: ExecutionContext, artifact_store: Any, run_id: str) -> dict[str, Any]:
    """Open and compare one same-Store prepared manual replay with tracked private outputs."""
    if type(request) is not IonProcessorGuiFinalizeRequest:
        raise TypeError("expected IonProcessorGuiFinalizeRequest")
    from msplatform.execution.native_source_guard import store_manifest_asset

    source = request.replay_run.resolve(strict=True)
    manifest_path = source / "run_manifest.json"
    if store_manifest_asset(artifact_store, manifest_path) is None:
        raise ValueError("IP GUI Fly requires an existing same-Store prepared stage, not an external replay")
    if source.name == run_id:
        raise ValueError("GUI finalization requires a new run_id distinct from preparation")
    with ExitStack() as guards:
        source_manifest = file_record(manifest_path, "required_evidence")
        prepared_assets = guards.enter_context(guard_store_manifests(artifact_store, [source_manifest]))
        if not prepared_assets:
            raise ValueError("IP GUI Fly preparation must be available and committed in its same Store")
        manifest = _read_store_object(manifest_path)
        plan_path = source / "inputs/gui_replay_plan.json"
        plan_record = require_bound_input(dict(enumerate(manifest.get("outputs", []))), source, plan_path)
        plan = _read_store_object(plan_path)
        if plan.get("construction_status") != "private_refine_and_native_IOB_prepared_not_flown":
            raise ValueError("IP GUI Fly requires its sealed unflown preparation")
        baseline = Path(plan["baseline_run"]).resolve(strict=True)
        if file_sha256(baseline / "run_manifest.json") != plan["baseline_manifest_sha256"]:
            raise ValueError("IP GUI prepared baseline manifest changed")
        projection, sources = _guard_baseline(guards, baseline)
        if plan.get("field_diagnostics_enabled") is not projection["field_diagnostics_enabled"]:
            raise ValueError("IP GUI prepared field diagnostic selection differs from its guarded baseline")
        for key in ("baseline_particle_state_record", "baseline_samples_record"):
            if plan.get(key) != projection[key]:
                raise ValueError("IP GUI preparation differs from its guarded current baseline")
        runtime_path = (baseline / "simion/processor.lua").resolve(strict=True)
        runtime = projection["verified"][runtime_path]
        if plan.get("baseline_runtime_record") != runtime:
            raise ValueError("IP GUI preparation differs from its guarded baseline runtime")
        runtime = {**runtime, "path": str(runtime_path)}
        source_assets = guards.enter_context(guard_store_manifests(artifact_store,
            [file_record(baseline / "run_manifest.json")]))
        code_sources = _guard_gui_code(guards)
        profile = _gui_profile(baseline)
        operations, dependencies = _gui_finalize_operation_graph(plan)
        committed = profile["committed_new_bytes"]
        if type(committed) is not int or committed <= 0:
            raise ValueError("IP GUI Fly requires its frozen full-flight budget")
        limits = dict(profile["limits"], transient_run_directory_bytes=committed)
        scope = None
        try:
            with standalone_native_store(artifact_store, task_key="ion-processor-gui-final:" + run_id,
                                         budget=committed) as scope:
                scope["required_source_assets"].update((*prepared_assets, *source_assets))
                try:
                    result = run_managed_stage(context, artifact_store=artifact_store,
                        descriptor=dict(project=PROJECT, mode=MODE,
                                        software=["SIMION 2020", "Python 3.11"]),
                        run_id=run_id,
                        payload=dict(lifecycle_stage="finalized", source_replay_run=str(source),
                                     baseline_run=str(baseline),
                                     operator_requested_manual_gui=request.manual_gui_confirmed),
                        committed_new_bytes=committed,
                        commitment_inputs=[source_manifest, {**plan_record, "path": str(plan_path)}, *sources, *code_sources.values()],
                        retention=dict(policy_version=1, **{"class": "solver_review"},
                                       reason=profile.get("retention_reason", RETENTION_REASON)),
                        expected_operation_ids=operations,
                        operation_dependencies=dependencies,
                        action=partial(_finalize_action, source=source, baseline_runtime_record=runtime,
                                       manual_gui_confirmed=request.manual_gui_confirmed, limits=limits,
                                       code_sources=code_sources),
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
