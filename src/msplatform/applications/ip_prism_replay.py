"""Assemble private recorded IP/prism workbenches in the shared Store lifecycle.

This action opens ordinary private PA copies, saves/reopens IOBs and probes
vacuum occupancy. It performs no Refine, Fly or implicit GUI review.
"""
from __future__ import annotations
from contextlib import ExitStack
from functools import partial
from importlib.resources import files
from pathlib import Path
from typing import Any
from msplatform.execution.context import ExecutionContext
from msplatform.execution.run_session import RunSession
from msplatform.execution.stage_sources import declare_stage_inventory
import hashlib
import json
import math
import shutil
from msplatform.contracts.particle_count_policy import load_particle_count_policy
from msplatform.execution import simion_dispatch as resource_scheduler
from msplatform.io.manifest_records import freeze_file
from msplatform.execution.owner import standalone_native_store, run_managed_stage
from msplatform.execution.retention import file_record, classify_file
from msplatform.execution.recorded_file_removal import write_json_atomic as write_json
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.strict_json import load_json_object
from msplatform.contracts.machine_contracts import load_json as read_json
from msplatform.results.ip_prism_recorded_source import read_completed_local_observations
from msplatform.results.ip_prism_replay import read_source, _replay_payload_inventory, analyze_replay_package, publish_replay_probes
from msplatform.inputs.ip_prism_replay import PrismReplayAssemblyRequest, validate_replay_contract, ROLE
from msplatform.adapters.simion.lua_serialization import lua_literal
from msplatform.adapters.simion.ip_prism_replay import render_assembly_wrapper
from msplatform.adapters.simion.tool_paths import available_simion_2020_executable

OPERATION = "ip-prism-replay-assemble"

def installed_resource(relative: str) -> Path:
    provider = Path(str(files("msplatform"))).resolve(strict=True)
    return provider / Path(relative).relative_to("src/msplatform")

def _collision_config(contract: dict, geometry: dict) -> dict:
    """Derive absorption numerics and rods from the same frozen author/CSG.

    Frozen pre-v6 contour authors and the distance workflow used native PA
    absorption. Replay preserves that historical interpretation; v6 replays
    consume their recorded collision model without admitting new production.
    """
    model = (contract["electrode_collision_model"] if contract["schema_version"] == 6
             else "native_pa")
    return dict(electrode_collision_model=model,
                lens_electrodes=geometry.get("geometry", geometry).get("lens_electrodes", []))


def _prepare_private_workbenches(run: Path, contract_path: Path) -> dict:
    """Create writable private fields and companions; never refine or fly sources.

    The managed Store stage owns reservation before this materialization.
    Large-file identity is checked by the common immutable snapshot primitive.
    """
    from msplatform.io.manifest_records import require_completed_terminal_publication
    from msplatform.io.immutable_inventory import materialize_direct_inventory
    from msplatform.results.ip_prism_focus_sources import contour_projection_paths

    contract = read_json(contract_path)
    validate_replay_contract(contract)
    run = run.resolve()
    inputs = run/"inputs"
    inputs.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(contract_path, inputs/"experiment_contract.json")
    pending, bindings = [], []
    native_stages = {}
    for index, selection in enumerate(contract["cases"], 1):
        owner = Path(selection["source_run"]).resolve()
        if owner == run or owner in run.parents or run in owner.parents:
            raise ValueError("replay delivery must be independent of scientific source directories")
        require_completed_terminal_publication(owner/"run_manifest.json")
        if owner not in native_stages:
            native_stages[owner] = read_completed_local_observations(owner)
        resolved, stage_records, stage_qualification, _, reference = native_stages[owner]
        if resolved["role"] != "resolved_ip_prism_contour_focus_study":
            raise ValueError("replay requires a completed contour producer")
        matches = [c for c in resolved["cases"] if c["case_id"] == selection["case_id"]]
        if len(matches) != 1:
            raise ValueError("replay selection does not identify exactly one source case")
        case = matches[0]
        directory = Path(case["directory"])
        field = Path(case["field_path"])
        if owner not in directory.resolve().parents or owner not in field.resolve().parents:
            raise ValueError("replay case/field lies outside its producer")
        evidence = [owner/"inputs/resolved_study.json", owner/"summary.json", directory/"geometry.json",
                    directory/"source_states.json", directory/"case_config.lua", directory/"local.fly2",
                    Path(case["source_csv"]), Path(case["source_census_csv"]),
                    *contour_projection_paths(resolved).values(), *map(Path, stage_records)]
        frozen = inputs/"replay_sources"/f"source_{index:02d}"
        frozen.mkdir(parents=True)
        records = []
        for source in dict.fromkeys(evidence):
            source = reference(source.relative_to(owner).as_posix())
            target = frozen/source.relative_to(owner)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            identity = file_record(source)
            frozen_record = file_record(target)
            if frozen_record["sha256"] != identity["sha256"]:
                raise ValueError("frozen replay evidence differs")
            records.append(dict(source=identity, frozen=frozen_record))
        manifest_identity = file_record(owner/"run_manifest.json")
        shutil.copyfile(owner/"run_manifest.json", frozen/"producer_manifest.json")
        producer_manifest = file_record(frozen/"producer_manifest.json")
        if producer_manifest["sha256"] != manifest_identity["sha256"]:
            raise ValueError("frozen replay producer manifest differs")
        if stage_qualification is None and read_json(frozen/"summary.json")["status"] != "success":
            raise ValueError("replay source summary must be successful")
        source, census = read_source(Path(case["source_csv"]), Path(case["source_census_csv"]))
        states = read_json(directory/"source_states.json")
        if (len(census) != load_particle_count_policy()["functional_check_count"] or len(census) != case["mother_count"] or len(source) != case["source_count"]
                or len(states) != len(source) or {s["particle_id"] for s in states} != {int(s["particle_id"]) for s in source}):
            raise ValueError("replay mother/actual exit census does not close")
        by_id = {int(s["particle_id"]): s for s in source}
        for state in states:
            raw = by_id[state["particle_id"]]
            expected = dict(particle_id=int(raw["particle_id"]), mass_amu=float(raw["mass_amu"]), charge_state=int(raw["charge_state"]),
                            t_us=float(raw["instrument_time_us"]), **{f"{a}_mm":float(raw[f"position_{a}_mm"])+(case["delta_z_mm"] if a == "z" else 0) for a in "xyz"},
                            **{f"v{a}_mm_us":float(raw[f"velocity_{a}_m_s"])/1000 for a in "xyz"})
            if state != expected:
                raise ValueError("saved replay state differs from measured exit/clock")
        inventory = _replay_payload_inventory(owner, field)
        bindings.append(dict(source_run=str(owner), case_id=case["case_id"], producer_manifest=producer_manifest,
                             consumed_records=records, stage_qualification=stage_qualification,
                             producer_status=read_json(owner/"run_manifest.json")["status"],
                             payload_source=str(field.parent), payload_inventory=inventory))
        pending.append((case, resolved, directory, field, inventory, states))
    seed = installed_resource("src/msplatform/adapters/simion/resources/1_instance_seed.iob")
    for original, target in ((seed, inputs/"workbench_seed.iob"), (installed_resource("src/msplatform/adapters/simion/resources/iob_seed_placeholder_01.pa0"), inputs/"iob_seed_placeholder_01.pa0")):
        shutil.copyfile(original, target)
    cases = []
    for index, (case, resolved, directory, field, inventory, states) in enumerate(pending, 1):
        folder = run/"simion"/f"case_{index:02d}"
        folder.mkdir(parents=True)
        for name in ("geometry.json", "source_states.json", "local.fly2"):
            shutil.copyfile(directory/name, folder/name)
        for original, target in (("ip_prism_local.lua", "local.lua"), ("run_ip_prism_local_case.lua", "run_case.lua"), ("ip_prism_lens_contact.lua", "lens_contact.lua")):
            shutil.copyfile(installed_resource("src/msplatform/adapters/simion/resources")/original, folder/target)
        private_field = folder/"field"/field.name
        geometry = read_json(folder/"geometry.json")
        config = dict(resolved["numerics"], pitch_mm=case["pitch_mm"], maximum_step_us=case["maximum_step_us"],
                      case_id=case["case_id"], distance_mm=case["distance_mm"], source_epoch_us=case["source_epoch_us"], source=states,
                      workbench_seed_path=str(inputs/"workbench_seed.iob"), observation_planes=resolved["contract"]["observation_planes"],
                      nominal_y_mm=geometry["geometry_checks"]["nominal_y_mm"], exit_z_mm=case["exit_z_mm"],
                      field_case_id=case["field_case_id"], field_path=str(private_field), frontend=contract["frontend"],
                      **_collision_config(resolved["contract"], geometry))
        (folder/"case_config.lua").write_text("return "+lua_literal(config)+"\n", encoding="utf-8", newline="\n")
        cases.append(dict(case, directory=str(folder), script=str(folder/"run_case.lua"), wire_slot=folder.name, field_path=str(private_field),
                          source_run=str(directory.parent.parent), source_case_directory=str(directory),
                          field_node_count=math.prod(geometry["geometry_checks"]["grid_dimensions"])))
    write_json(inputs/"replay_source_binding.json", dict(role="ip_prism_local_replay_source_binding", sources=bindings))
    frozen = dict(schema_version=1, role="resolved_ip_prism_replay_assembly", contract=contract, cases=cases,
                  assembly_cases=sorted(cases, key=lambda c:c["field_node_count"], reverse=True),
                  dispatch_policy=dict(work_item_order="descending_field_node_count", initial_observation="wait_for_natural_completion"),
                  committed_new_bytes=contract["committed_new_bytes"],
                  gui_executed=False, refine_executed=False, fly_executed=False, default_replay_verification="pending")
    write_json(inputs/"replay_plan.json", frozen)
    first = frozen["assembly_cases"][0]
    request = dict(solver="SIMION", field_kind="electrostatic", work_item_count=len(cases), independent_work_items=True,
                   frontend_grid_profile_id="ip_p1_local_static", frontend_cell_mm_xyz=first["pitch_mm"],
                   trajectory_quality=pending[0][1]["numerics"]["trajectory_quality"], trajectory_quality_profile_id="local_exit_cohort",
                   time_integration_profile_id="bounded_static_maximum_step", workload_topology_id="private_local_workbench_assembly_only",
                   field_loading_policy_id="private_ordinary_static_pa_assembly_without_refine_or_fly",
                   case_input_sha256=hashlib.sha256(json.dumps(frozen, sort_keys=True).encode()).hexdigest().upper())
    resource_scheduler.plan_simion_dispatch(request, [])
    write_json(inputs/"simion_dispatch_request.json", request)
    companions = [file_record(p) for case in cases for p in Path(case["directory"]).iterdir() if p.is_file()]
    write_json(inputs/"replay_companion_identity.json", dict(records=companions))
    payload_bytes = sum(r["bytes"] for item in pending for r in item[4])
    current_bytes = sum(p.stat().st_size for p in run.rglob("*") if p.is_file())
    if current_bytes+payload_bytes > contract["committed_new_bytes"]:
        raise ValueError("private PA payload plus measured preparation exceeds declared capacity commitment")
    write_json(inputs/"replay_capacity_projection.json", dict(payload_bytes=payload_bytes, measured_preparation_bytes=current_bytes,
               available_preparation_room_bytes=contract["committed_new_bytes"]-payload_bytes))
    config = read_json(run/"run_config.json")
    config.setdefault("inputs", {}).update({str(p.relative_to(run)):str(p) for root in (inputs, run/"simion") for p in root.rglob("*") if p.is_file()})
    config["parameters"] = dict(operation="ip_prism_replay_assembly", scope=contract["scope"], gui_executed=False, refine_executed=False, fly_executed=False)
    write_json(run/"run_config.json", config)
    copies = []
    for case, item in zip(cases, pending):
        remaining = sum(r["bytes"] for r in item[4])
        if sum(p.stat().st_size for p in run.rglob("*") if p.is_file())+remaining > contract["committed_new_bytes"]:
            raise ValueError("private PA copy exceeds declared capacity commitment")
        actual = materialize_direct_inventory(item[3].parent, Path(case["field_path"]).parent, item[4])
        copies.append(dict(case_id=case["case_id"], destination=str(Path(case["field_path"]).parent), inventory=actual))
    write_json(run/"results/private_field_materialization.json", dict(role="ip_prism_private_field_materialization", cases=copies,
               proof="Manifest length and copied destination SHA-256; immutable source opened only for reading; no hardlinks"))
    return frozen




def _completion_policy():
    from msplatform.adapters.simion import native_completion
    return native_completion


def _source_records(author: dict) -> list[dict]:
    """Authenticate selected ordinary fields and exact original observation bytes."""
    from msplatform.results.ip_prism_focus_sources import contour_projection_paths
    records = {}
    for selection in author["cases"]:
        owner = Path(selection["source_run"]).resolve(strict=True)
        resolved, consumed, _, _, reference = read_completed_local_observations(owner)
        if resolved["role"] != "resolved_ip_prism_contour_focus_study":
            raise ValueError("replay requires a completed contour producer")
        matches = [c for c in resolved["cases"] if c["case_id"] == selection["case_id"]]
        if len(matches) != 1:
            raise ValueError("replay selection does not identify exactly one source case")
        case = matches[0]
        directory, field = Path(case["directory"]).resolve(), Path(case["field_path"]).resolve()
        if owner not in directory.parents or owner not in field.parents:
            raise ValueError("replay case/field lies outside its producer")
        if field.suffix.lower() != ".pa":
            raise ValueError("replay requires an ordinary standalone PA, never a family member")
        paths = [owner/"inputs/resolved_study.json", owner/"summary.json",
                 *[directory/name for name in ("geometry.json", "source_states.json", "case_config.lua", "local.fly2")],
                 Path(case["source_csv"]), Path(case["source_census_csv"]),
                 *contour_projection_paths(resolved).values(), *map(Path, consumed)]
        for path in dict.fromkeys(paths):
            path = reference(path.relative_to(owner).as_posix())
            records[str(path)] = file_record(path)
        manifest = owner/"run_manifest.json"
        records[str(manifest)] = file_record(manifest)
        for item in _replay_payload_inventory(owner, field):
            path = field.parent/item["name"]
            records[str(path)] = dict(path=str(path), bytes=item["bytes"], sha256=item["sha256"], retention_role=classify_file(path))
    return list(records.values())


def _assemble_action(session: RunSession, *, contract_path: Path, code_records: list[dict]) -> dict:
    try:
        run = session.artifact_run_dir
        for index, record in enumerate(code_records):
            frozen = freeze_file(Path(record["path"]), run/"inputs/owner"/f"{index:02d}_{Path(record['path']).name}", retention_role=record["retention_role"])
            if any(frozen[key] != record[key] for key in ("bytes", "sha256")):
                raise ValueError("replay selected code changed before freeze")
            session.add_input(f"replay_code_{index}", frozen)
        resolved = _prepare_private_workbenches(run, contract_path)
        wrapper = run/"simion/assemble_replay.lua"
        wrapper.write_text(render_assembly_wrapper(resolved["assembly_cases"]), encoding="utf-8", newline="\n")
        immutable = []
        for path in (run/"inputs/experiment_contract.json", run/"inputs/replay_plan.json", wrapper):
            record = file_record(path, "required_evidence")
            session.add_input("replay_" + path.stem, record)
            immutable.append(record)
        scratch = session.native_work_directory()
        for case in resolved["cases"]:
            (scratch / case["wire_slot"]).mkdir()
        session.run_process(OPERATION, executable=session.context.tools["simion"],
            arguments=["--nogui", "--noprompt", "lua", str(wrapper)],
            role="SIMION", stage=OPERATION, limits={"transient_run_directory_bytes": resolved["committed_new_bytes"]},
            environment={"MSPLATFORM_IP_PRISM_REPLAY_NATIVE_WORK": str(scratch)}, run_in_native_work=True,
            immutable_input_records=immutable)
        if not session.writers_stopped:
            raise ValueError("private replay probe writer stop is unconfirmed")
        for case in resolved["cases"]:
            publish_replay_probes(Path(case["directory"]), scratch / case["wire_slot"])
        summary = analyze_replay_package(run)
        write_json(run/"summary.json", summary)
        outputs = declare_stage_inventory(session)
        return dict(status="success", summary=summary, output_paths=outputs,
            required_output_paths=[run/"summary.json", *[Path(c["directory"])/"local.iob" for c in resolved["cases"]],
                                   *[Path(record["path"]) for case in summary["cases"]
                                     for record in case["probe_records"].values()]],
            retention_preserve_paths=[], manifest_extra_fields={})
    except BaseException as failure:
        try:
            failure.failure_output_paths = declare_stage_inventory(session)
        except BaseException as secondary:
            failure.add_note("replay failure evidence selection: " + repr(secondary))
        raise


def assemble_prism_replay(request: PrismReplayAssemblyRequest, *, context: ExecutionContext, artifact_store: Any, run_id: str) -> dict:
    """Create one private assembly-only native stage; Store owns recovery/publication."""
    if type(request) is not PrismReplayAssemblyRequest:
        raise TypeError("expected PrismReplayAssemblyRequest")
    request.validate_artifact_root(artifact_store.root)
    simion = available_simion_2020_executable(context.tools.get("simion"))
    if simion is None:
        raise ValueError("replay requires the explicit available SIMION 2020 executable")
    author_record = file_record(request.contract_path)
    with ExitStack() as guards:
        guards.enter_context(guarded_file_identity(request.contract_path,
            expected_bytes=author_record["bytes"], expected_sha256=author_record["sha256"]))
        author = load_json_object(request.contract_path)
        validate_replay_contract(author)
        sources = _source_records(author)
        code = [file_record(Path(__file__)),
                *[file_record(installed_resource("src/msplatform/" + name)) for name in (
                    "inputs/ip_prism_replay.py", "results/ip_prism_replay.py", "adapters/simion/ip_prism_replay.py",
                    "adapters/simion/resources/ip_prism_local.lua", "adapters/simion/resources/run_ip_prism_local_case.lua",
                    "adapters/simion/resources/ip_prism_lens_contact.lua", "adapters/simion/resources/1_instance_seed.iob",
                    "adapters/simion/resources/iob_seed_placeholder_01.pa0")]]
        sources = [dict(record, retention_role=classify_file(Path(record["path"]))) for record in sources]
        code = [dict(record, retention_role=classify_file(Path(record["path"]))) for record in code]
        for record in [*sources, *code]:
            guards.enter_context(guarded_file_identity(record["path"],
                expected_bytes=record["bytes"], expected_sha256=record["sha256"]))
        with standalone_native_store(artifact_store, task_key=ROLE + ":" + run_id,
                                     budget=author["committed_new_bytes"]) as scope:
            try:
                result = run_managed_stage(context, artifact_store=artifact_store,
                    descriptor=dict(project="multi_reflection_tof", mode=ROLE,
                                    software=["SIMION 2020", "Python 3.11"]),
                    run_id=run_id, payload=dict(contract=author, assembly_only=True),
                    committed_new_bytes=author["committed_new_bytes"],
                    commitment_inputs=[author_record, *sources, *code],
                    retention=dict(policy_version=1, **{"class": "solver_review"},
                                   reason="Private recorded assembly replay; no Refine or Fly"),
                    expected_operation_ids=[OPERATION], operation_dependencies={},
                    action=partial(_assemble_action, contract_path=request.contract_path, code_records=code),
                    action_record=file_record(Path(__file__)), completion_api=_completion_policy,
                    use_short_execution_path=True)
                scope["reported_status"] = result["status"]
            except BaseException as failure:
                scope["reported_status"] = "failed"
                failure.add_note("IP/prism replay Store run_id: " + str(scope["parent_run_id"]))
                raise
        stage = artifact_store.asset_status(scope["produced"][-1])
        return dict(result, store_run_id=scope["parent_run_id"],
                    store_run_path=str(scope["published_path"]),
                    native_stage_asset_ids=list(scope["produced"]),
                    replay_run_path=str(Path(stage["path"])/"runs"/run_id))
