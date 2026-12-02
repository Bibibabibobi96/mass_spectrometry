"""Read recorded IP/Prism observations and assemble private replay workbenches.

New production from component-exit states is retired. Recorded analysis and
mathematical comparisons never launch a solver; replay assembly never flies.
"""
from __future__ import annotations

from msplatform.adapters.simion.native_completion import retention_api as _manifest_retention_api

import argparse
import csv
import hashlib
import json
import math
from importlib.resources import files
from pathlib import Path
import shutil

from msplatform.contracts.particle_count_policy import load_particle_count_policy, POLICY_PATH
from msplatform.execution.inputs import enumerate_python_sources, freeze_file
from msplatform.execution.retention import file_record
from msplatform.execution.resources import resource_path
from msplatform.io.manifest_records import verify_record
from msplatform.execution.manifest_publication import publish_run_manifest
from msplatform.execution import retention as artifact_retention
from msplatform.execution import simion_dispatch as resource_scheduler
from msplatform.results.mr_reference import verified_reference


# Installed scientific dependencies used by native geometry, OA timing and IP
# recorded-source readers. Freeze canonical bytes; the constant name is historical.
FROZEN_SCIENTIFIC_BRIDGE_MODULES = (
    "src/msplatform/contracts/particle_physics.py",
    "src/msplatform/assembly/resolve_assembly.py",
    "src/msplatform/particle_release/release.py",
    "src/msplatform/execution/simion_dispatch.py",
)


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, allow_nan=False)+"\n", encoding="utf-8", newline="\n")


def lua_literal(value) -> str:
    """Encode only finite JSON-compatible data, never executable user text."""
    if isinstance(value, dict):
        return "{"+",".join("["+lua_literal(k)+"]="+lua_literal(v) for k,v in value.items())+"}"
    if isinstance(value, list):
        return "{"+",".join(lua_literal(v) for v in value)+"}"
    if isinstance(value, str):
        return json.dumps(value.replace("\\", "/"), ensure_ascii=True)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)) and math.isfinite(value):
        return format(value, ".17g")
    raise ValueError("unsupported Lua projection value")


def _validate_local_controls(n: dict, planes: list, committed_new_bytes: int) -> None:
    """Share numerical, ordered-plane and capacity semantics between local authors."""
    if set(n)!={"box_mm","pitch_mm","convergence_v","maximum_step_us","sample_interval_us","maximum_flight_us","trajectory_quality","probe_step_mm"}:
        raise ValueError("complete local numerical contract required")
    for key in ("convergence_v","maximum_step_us","sample_interval_us","maximum_flight_us","probe_step_mm"):
        if isinstance(n[key],bool) or not math.isfinite(n[key]) or n[key]<=0:
            raise ValueError("positive local numerical controls required")
    if not isinstance(n["trajectory_quality"],int) or isinstance(n["trajectory_quality"],bool):
        raise ValueError("integer trajectory quality required")
    if not planes or planes[-1]["name"]!="p1_exit" or len({p["name"] for p in planes})!=len(planes):
        raise ValueError("distinct ordered planes ending at p1_exit required")
    if any(not math.isfinite(p["z_mm"]) for p in planes) or any(a["z_mm"]<=b["z_mm"] for a,b in zip(planes,planes[1:])):
        raise ValueError("planes must follow the negative-z beam direction")
    if committed_new_bytes<=0:
        raise ValueError("positive capacity commitment required")


def read_source(path: Path, census_path: Path) -> tuple[list, list]:
    """Keep all transferred IDs and the original full mother census."""
    with path.open(encoding="utf-8-sig",newline="") as handle:
        source=list(csv.DictReader(handle))
    with census_path.open(encoding="utf-8-sig",newline="") as handle:
        census=list(csv.DictReader(handle))
    ids=[int(r["particle_id"]) for r in source]
    mother=[int(r["particle_id"]) for r in census]
    if not source or len(ids)!=len(set(ids)) or len(mother)!=len(set(mother)) or not set(ids)<=set(mother):
        raise ValueError("source/census IDs do not close")
    for row in source:
        for key in ("instrument_time_us","mass_amu","charge_state","position_x_mm","position_y_mm","position_z_mm","velocity_x_m_s","velocity_y_m_s","velocity_z_m_s"):
            if not math.isfinite(float(row[key])):
                raise ValueError("nonfinite source state")
        if float(row["position_z_mm"])!=0 or float(row["velocity_z_m_s"])>=0:
            raise ValueError("measured source must leave z0 along negative z")
    if set(ids)!={int(r["particle_id"]) for r in census if r["transfer_status"]=="transferred"}:
        raise ValueError("transferred census differs from source")
    return source,census


def installed_resource(relative: str) -> Path:
    """Resolve one resource only from the selected installed/frozen provider."""
    provider = Path(str(files("msplatform"))).resolve(strict=True)
    return provider / Path(relative).relative_to("src/msplatform")


def freeze_code(inputs: Path) -> None:
    """Freeze selected canonical sources and policies from the active provider."""
    provider = Path(str(files("msplatform"))).resolve(strict=True)
    provider_parent = provider.parent
    canonical = set(enumerate_python_sources(
        provider_parent, package_roots=(provider.name,), provider_root=provider.name,
        resource_suffixes=(".schema.json",)))
    required = tuple(path.removeprefix("src/") for path in FROZEN_SCIENTIFIC_BRIDGE_MODULES)
    canonical.update(enumerate_python_sources(provider_parent, module_paths=required,
                                              provider_root=provider.name))
    sources = {"src/" + relative: provider_parent / relative for relative in canonical}
    policies = [Path(POLICY_PATH).resolve(strict=True)]
    if policies[0] != provider / "contracts/particle_count_policy.json":
        raise ValueError("Particle policy differs from the selected canonical provider")
    policies.extend(resource_path(name).resolve(strict=True) for name in (
        "host_resource_policy.json", "artifact_retention.json", "artifact_capacity_policy.json"))
    for source in policies:
        if not source.is_relative_to(provider):
            raise ValueError("Execution policy escapes the selected canonical provider")
        sources["src/msplatform/" + source.relative_to(provider).as_posix()] = source
    for relative, source in sorted(sources.items()):
        destination=inputs/"code"/relative
        destination.parent.mkdir(parents=True,exist_ok=True)
        copied = freeze_file(source, destination, overwrite_existing=True,
                             retention_classifier=artifact_retention.classify_file)
        verify_record("source after code freeze", {**copied, "path": str(source)},
                      retention_classifier=artifact_retention.classify_file)


def validate_contour_contract(contract: dict, *, recorded_author: bool = False) -> None:
    """Read frozen v2/v3/v4/v5/v6 selectors without admitting new production.

    The historical v2 limits were inert metadata. They remain immutable when
    consuming an already recorded run; no schema version admits new preparation.
    """
    required = {"schema_version", "role", "references", "source_registration", "cases", "numerics",
                "observation_planes", "aperture_comparison", "plain_lua_executable", "committed_new_bytes", "claim", "official_sources"}
    version = contract.get("schema_version")
    if recorded_author and version == 2:
        required.add("limits")
    elif recorded_author and version == 3:
        pass
    elif recorded_author and version == 6:
        required.update({"field_sources", "electrode_collision_model"})
    elif recorded_author and version in (4, 5):
        required.add("field_sources")
    else:
        raise ValueError("unsupported contour focus experiment contract")
    if set(contract) != required or contract["role"] != "ip_prism_contour_focus_experiment":
        raise ValueError("unsupported contour focus experiment contract")
    if version == 6 and contract["electrode_collision_model"] not in {"native_pa", "canonical_lens_first_contact"}:
        raise ValueError("explicit native_pa/canonical_lens_first_contact collision model required")
    if set(contract["references"]) != {"geometry", "voltages"}:
        raise ValueError("contour study requires geometry and voltage references")
    _validate_local_controls(contract["numerics"], contract["observation_planes"], contract["committed_new_bytes"])
    registration = contract["source_registration"]
    if set(registration) != {"translation_mm", "from_frame_id", "to_frame_id"}:
        raise ValueError("source registration must declare translation and both frame identities")
    translation = registration["translation_mm"]
    if (not isinstance(translation, list) or len(translation) != 3 or
            any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in translation)):
        raise ValueError("finite translation_mm xyz required")
    if not all(isinstance(registration[k], str) and registration[k] for k in ("from_frame_id", "to_frame_id")):
        raise ValueError("nonempty registration frames required")
    if translation[2] != 0:
        raise ValueError("registered measured exit must preserve z0")
    if not isinstance(contract["plain_lua_executable"], str) or not contract["plain_lua_executable"]:
        raise ValueError("explicit plain Lua executable required")
    cases = contract["cases"]
    if not isinstance(cases, list) or not cases:
        raise ValueError("nonempty contour case table required")
    fields = {"case_id", "label", "source_run", "distance_mm", "pitch_mm", "maximum_step_us", "field_case_id", "physical_aperture"}
    if version in (5, 6):
        fields.add("lens_elements")
    if any(set(row) != fields for row in cases) or len({row["case_id"] for row in cases}) != len(cases):
        raise ValueError("complete unique contour cases required")
    for row in cases:
        if version in (5, 6) and (not isinstance(row["lens_elements"], list) or
                             any(not isinstance(element, dict) for element in row["lens_elements"])):
            raise ValueError("lens_elements requires an explicit list of electrode specifications")
        if row["physical_aperture"] is not None and not isinstance(row["physical_aperture"], dict):
            raise ValueError("physical_aperture must be an explicit object or null")
        if not all(isinstance(row[key], str) and row[key] for key in ("case_id", "label", "source_run", "field_case_id")):
            raise ValueError("case identities, source run and label must be nonempty strings")
        for key in ("case_id", "field_case_id"):
            if any(ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for ch in row[key]):
                raise ValueError("case identities must be path-safe ASCII identifiers")
        if any(isinstance(row[k], bool) or not isinstance(row[k], (int, float)) or not math.isfinite(row[k]) or row[k] <= 0
               for k in ("distance_mm", "maximum_step_us")):
            raise ValueError("positive finite case distance and step required")
        if (not isinstance(row["pitch_mm"], list) or len(row["pitch_mm"]) != 3 or
                any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0 for v in row["pitch_mm"])):
            raise ValueError("positive finite case pitch xyz required")
    if version in (4, 5, 6):
        sources = contract["field_sources"]
        if not isinstance(sources, dict) or set(sources) != {row["field_case_id"] for row in cases}:
            raise ValueError("field_sources must exactly cover every unique field_case_id")
        for origin in sources.values():
            if not isinstance(origin, dict):
                raise ValueError("explicit field build/reuse source required")
            if origin == {"action": "build"}:
                continue
            if (set(origin) != {"action", "source_run", "source_field_case_id"} or origin["action"] != "reuse"
                    or not isinstance(origin["source_run"], str) or not Path(origin["source_run"]).is_absolute()
                    or not isinstance(origin["source_field_case_id"], str) or not origin["source_field_case_id"]):
                raise ValueError("reuse requires an absolute source_run and explicit source_field_case_id")
    aperture = contract["aperture_comparison"]
    if set(aperture) != {"plane_names", "half_widths_mm", "center_x_mm", "center_y_mm", "slit_x_half_width_mm", "reference_case_id", "frame"}:
        raise ValueError("complete aperture comparison required")
    if aperture["frame"] not in {"global_z", "reference_normal"}:
        raise ValueError("aperture frame must be global_z or reference_normal")
    names = aperture["plane_names"]
    if not names or len(set(names)) != len(names) or not set(names) <= {p["name"] for p in contract["observation_planes"]}:
        raise ValueError("aperture plane names must identify recorded observation planes")
    widths = aperture["half_widths_mm"]
    if (not isinstance(widths, list) or not widths or len(set(widths)) != len(widths) or
            any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0 for v in widths)):
        raise ValueError("distinct positive aperture half widths required")
    for key in ("center_x_mm", "center_y_mm", "slit_x_half_width_mm"):
        value = aperture[key]
        if key == "slit_x_half_width_mm" and value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or (key == "slit_x_half_width_mm" and value <= 0):
            raise ValueError("finite aperture centers and positive optional slit x half width required")
    if aperture["reference_case_id"] not in {row["case_id"] for row in cases}:
        raise ValueError("aperture reference case not declared")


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


def prepare(run: Path, contract_path: Path) -> dict:
    """Prepare recorded analysis, mathematical comparison or assembly-only replay."""
    role = read_json(contract_path).get("role")
    if role == "ip_prism_recorded_aperture_comparison":
        from msplatform.workflows.mr_design.ip_prism_aperture_diagnostics import prepare_aperture_comparison
        run = run.resolve()
        result = prepare_aperture_comparison(run, contract_path)
        freeze_code(run/"inputs")
        config = read_json(run/"run_config.json")
        config["inputs"] = {str(p.relative_to(run)):str(p) for p in (run/"inputs").rglob("*") if p.is_file()}
        config["parameters"] = dict(workflow="ip_prism_recorded_aperture_comparison",
                                    new_solver_execution=False, gui_executed=False, full_analyzer_flight_executed=False)
        write_json(run/"run_config.json", config)
        if sum(p.stat().st_size for p in run.rglob("*") if p.is_file()) > result["committed_new_bytes"]:
            raise ValueError("recorded aperture observations plus frozen code exceed declared capacity commitment")
        return result
    if role == "ip_prism_local_replay_package":
        return prepare_replay_package(run, contract_path)
    raise ValueError("cross-component exit relaunch is retired; only recorded analysis, mathematical comparison and assembly-only replay remain")


def validate_replay_contract(contract: dict) -> None:
    """Require explicit source selection and execution-only GUI policy."""
    if (set(contract) != {"schema_version", "role", "cases", "frontend", "committed_new_bytes", "scope"}
            or contract["schema_version"] != 1 or contract["role"] != "ip_prism_local_replay_package"):
        raise ValueError("unsupported local replay package contract")
    if (contract["frontend"] != dict(schema_version=2, role="ip_prism_trajectory_display", trajectory_image_control=0)
            or type(contract["frontend"]["schema_version"]) is not int
            or type(contract["frontend"]["trajectory_image_control"]) is not int):
        raise ValueError("GUI replay requires explicit View/Retain control 0")
    cases = contract["cases"]
    if (not isinstance(cases, list) or not cases or any(set(c) != {"source_run", "case_id"} for c in cases)
            or any(not isinstance(c[k], str) or not c[k] for c in cases for k in ("source_run", "case_id"))
            or len({c["case_id"] for c in cases}) != len(cases)):
        raise ValueError("explicit unique replay case IDs required; duplicate IDs collide in delivery")
    if (isinstance(contract["committed_new_bytes"], bool) or not isinstance(contract["committed_new_bytes"], int)
            or contract["committed_new_bytes"] <= 0
            or not isinstance(contract["scope"], str) or not contract["scope"]):
        raise ValueError("positive capacity commitment and delivery scope required")


def _replay_payload_inventory(owner: Path, field: Path) -> list[dict]:
    """Locate exact manifest-bound PA/surface; snapshot checks their copied bytes."""
    from msplatform.io.manifest_records import record_path

    manifest = read_json(owner/"run_manifest.json")
    records = [*manifest["inputs"].values(), *manifest["outputs"]]
    inventory = []
    for path in (field, Path(str(field)+"-surf")):
        matches = [r for r in records if record_path(r, base_dir=owner) == path.resolve()]
        if not matches:
            if path == field or path.exists():
                raise ValueError(f"replay payload is not manifest-bound: {path}")
            continue
        identity = {(r["bytes"], r["sha256"].upper()) for r in matches}
        if len(identity) != 1 or not path.is_file() or path.stat().st_size != matches[0]["bytes"]:
            raise ValueError(f"conflicting or missing replay payload: {path}")
        inventory.append(dict(name=path.name, bytes=matches[0]["bytes"], sha256=matches[0]["sha256"].upper()))
    return inventory


def prepare_replay_package(run: Path, contract_path: Path) -> dict:
    """Create writable private fields and companions; never refine or fly sources.

    The public runner enters its capacity session before this materialization.
    Large-file identity is checked by the common immutable snapshot primitive.
    """
    from msplatform.io.manifest_records import require_completed_terminal_publication
    from msplatform.execution.cache_generation import materialize_direct_inventory
    from msplatform.workflows.mr_design.ip_prism_focus_diagnostics import contour_projection_paths

    contract = read_json(contract_path)
    validate_replay_contract(contract)
    run = run.resolve()
    inputs = run/"inputs"
    shutil.copyfile(contract_path, inputs/"experiment_contract.json")
    pending, bindings = [], []
    native_stages = {}
    for index, selection in enumerate(contract["cases"], 1):
        owner = Path(selection["source_run"]).resolve()
        if owner == run or owner in run.parents or run in owner.parents:
            raise ValueError("replay delivery must be independent of scientific source directories")
        require_completed_terminal_publication(owner/"run_manifest.json")
        if owner not in native_stages:
            native_stages[owner] = _completed_native_stage(owner)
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
            if file_record(target)["sha256"] != identity["sha256"]:
                raise ValueError("frozen replay evidence differs")
            records.append(dict(source=identity, frozen=file_record(target)))
        manifest_identity = file_record(owner/"run_manifest.json")
        shutil.copyfile(owner/"run_manifest.json", frozen/"producer_manifest.json")
        if file_record(frozen/"producer_manifest.json")["sha256"] != manifest_identity["sha256"]:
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
        bindings.append(dict(source_run=str(owner), case_id=case["case_id"], producer_manifest=file_record(frozen/"producer_manifest.json"),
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
        cases.append(dict(case, directory=str(folder), script=str(folder/"run_case.lua"), field_path=str(private_field),
                          source_run=str(directory.parent.parent), source_case_directory=str(directory),
                          field_node_count=math.prod(geometry["geometry_checks"]["grid_dimensions"])))
    write_json(inputs/"replay_source_binding.json", dict(role="ip_prism_local_replay_source_binding", sources=bindings))
    frozen = dict(schema_version=1, role="resolved_ip_prism_local_replay_package", contract=contract, cases=cases,
                  assembly_cases=sorted(cases, key=lambda c:c["field_node_count"], reverse=True),
                  dispatch_policy=dict(work_item_order="descending_field_node_count", initial_observation="wait_for_natural_completion"),
                  committed_new_bytes=contract["committed_new_bytes"],
                  gui_executed=False, refine_executed=False, fly_executed=False, default_replay_verification="pending")
    write_json(inputs/"resolved_study.json", frozen)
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
    freeze_code(inputs)
    payload_bytes = sum(r["bytes"] for item in pending for r in item[4])
    current_bytes = sum(p.stat().st_size for p in run.rglob("*") if p.is_file())
    if current_bytes+payload_bytes > contract["committed_new_bytes"]:
        raise ValueError("private PA payload plus measured preparation exceeds declared capacity commitment")
    write_json(inputs/"replay_capacity_projection.json", dict(payload_bytes=payload_bytes, measured_preparation_bytes=current_bytes,
               available_preparation_room_bytes=contract["committed_new_bytes"]-payload_bytes))
    config = read_json(run/"run_config.json")
    config["inputs"] = {str(p.relative_to(run)):str(p) for root in (inputs, run/"simion") for p in root.rglob("*") if p.is_file()}
    config["parameters"] = dict(workflow="ip_prism_local_replay_package", scope=contract["scope"], gui_executed=False, refine_executed=False, fly_executed=False)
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


def analyze_replay_package(run: Path) -> dict:
    """Report assembled private workbenches without claiming replay validation."""
    study = read_json(run/"inputs/resolved_study.json")
    from msplatform.execution.retention import verify_record
    for record in read_json(run/"inputs/replay_companion_identity.json")["records"]:
        verify_record("preserved replay companion", record)
    for case in study["cases"]:
        folder = Path(case["directory"])
        for name in ("local.iob", "local.lua", "local.fly2", "source_states.json", "source_occupancy.csv", "axis_field.csv"):
            if not (folder/name).is_file():
                raise ValueError(f"assembled replay companion missing: {folder/name}")
        if (folder/"events.csv").exists() or (folder/"samples.csv").exists():
            raise ValueError("assembly-only delivery unexpectedly contains Fly output")
        with (folder/"source_occupancy.csv").open(encoding="utf-8-sig", newline="") as handle:
            occupancy = list(csv.DictReader(handle))
        expected = {s["particle_id"] for s in read_json(folder/"source_states.json")}
        if (len(occupancy) != len(expected) or {int(r["particle_id"]) for r in occupancy} != expected
                or any(r["electrode"] != "0" for r in occupancy)):
            raise ValueError("assembled replay source occupancy does not close in vacuum")
    result = dict(schema_version=1, role="ip_prism_local_replay_package_summary", status="success", cases=study["cases"],
                  gui_executed=False, refine_executed=False, fly_executed=False, default_replay_verification="pending")
    write_json(run/"summary.json", result)
    return result


def publish_manifest(run: Path,status: str) -> None:
    config=read_json(run/"run_config.json")
    frozen={Path(p).resolve() for p in config["inputs"].values()}
    outputs=[p for p in run.rglob("*") if p.is_file() and p.resolve() not in frozen and p.name not in {"run_config.json","run_manifest.json",".run_terminal_publication.lock"}]
    publish_run_manifest(run/"run_config.json",status,software=["SIMION 2020","Python 3.11"],output_paths=outputs, retention_api=_manifest_retention_api)


def _completed_native_stage(source_run: Path):
    """Load one local producer's qualified observations, preserving failed status.

    Both recorded analysis and private GUI delivery consume this same narrow
    qualification. The returned reference reader verifies additional exact
    manifest records without changing the shared success-only verifier.
    """
    from msplatform.workflows.mr_design import ip_prism_focus_diagnostics
    source_run=source_run.resolve()
    consumed={}
    manifest=read_json(source_run/"run_manifest.json")
    failed_native=manifest.get("status")=="failed"

    def reference(relative: str) -> Path:
        if not failed_native:
            return verified_reference(source_run, relative)
        from msplatform.io.manifest_records import record_path
        from msplatform.execution.retention import verify_record
        desired=(source_run/relative).resolve()
        desired.relative_to(source_run)
        records=[*manifest.get("inputs",{}).values(), *manifest.get("outputs",[])]
        matches=[r for r in records if record_path(r,base_dir=source_run)==desired]
        if not matches:
            raise ValueError("Failed native producer does not bind "+relative)
        for record in matches:
            verify_record("completed native stage observation",record,base_dir=source_run)
        return desired

    stage_receipt=None
    if failed_native:
        from msplatform.io.manifest_records import record_path
        from msplatform.execution.retention import verify_record
        project="multi_reflection_tof"
        if manifest.get("project")!=project or record_path(manifest["run_config"],base_dir=source_run)!=(source_run/"run_config.json"):
            raise ValueError("Failed native producer project/config binding mismatch")
        verify_record("failed native producer config",manifest["run_config"],base_dir=source_run)
        producer_config=read_json(source_run/"run_config.json")
        if (producer_config.get("project")!=project or producer_config.get("run_id")!=source_run.name
                or manifest.get("run_id")!=source_run.name):
            raise ValueError("Failed native producer run identity mismatch")
        summary_path=reference("summary.json")
        summary=read_json(summary_path)
        if (summary.get("status")!="failed" or summary.get("stage")!="automatic_local_diagnostics"
                or summary.get("role")!="ip_prism_distance_study_summary"):
            raise ValueError("Failed native producer did not complete the native stage")
        consumed[str(summary_path)]=file_record(summary_path)
    source=reference("inputs/resolved_study.json")
    resolved=read_json(source)
    if resolved["role"] not in {"resolved_ip_prism_distance_study", "resolved_ip_prism_contour_focus_study"}:
        raise ValueError("unsupported recorded local study role")
    contour=resolved["role"]=="resolved_ip_prism_contour_focus_study"
    rebound=False
    for case in resolved["cases"]:
        for key in ("directory", "source_csv", "source_census_csv"):
            if key in case and not Path(case[key]).is_absolute():
                case[key]=str((source_run/case[key]).resolve())
                rebound=True
    if failed_native:
        if not contour:
            raise ValueError("Failed native stage consumption requires a contour study")
        usage_path=reference("results/simion_batch_resource_usage.json")
        usage=read_json(usage_path)
        count=usage.get("execution_wave",{}).get("process_count",0)
        if (usage.get("role")!="multipole_resource_usage" or usage.get("status")!="completed"
                or "failure_class" not in usage or usage["failure_class"] is not None
                or not isinstance(count,int) or count<1):
            raise ValueError("Failed producer lacks completed native resource evidence")
        consumed[str(usage_path)]=file_record(usage_path)
        from msplatform.io.manifest_records import record_path
        logs=sorted({record_path(r,base_dir=source_run) for r in manifest.get("outputs",[])
                     if record_path(r,base_dir=source_run).parent==source_run/"logs"
                     and record_path(r,base_dir=source_run).name.startswith("fly_batch_")
                     and record_path(r,base_dir=source_run).suffix==".log"
                     and not record_path(r,base_dir=source_run).name.endswith(".stderr.log")})
        if len(logs)!=count:
            raise ValueError("Completed native process/log coverage mismatch")
        markers=[]
        for path in logs:
            reference(path.relative_to(source_run).as_posix())
            consumed[str(path)]=file_record(path)
            markers.extend(line.split()[1] for line in path.read_text(encoding="utf-8-sig").splitlines()
                           if line.startswith("IP_PRISM_CASE=PASS ") and line.endswith(" stage=fly"))
        expected=[case["case_id"] for case in resolved["cases"]]
        if len(set(expected))!=len(expected) or sorted(markers)!=sorted(expected):
            raise ValueError("Completed native case coverage mismatch")
        stage_receipt=dict(producer_status="failed",failed_stage="automatic_local_diagnostics",
                           native_completion_basis="bound completed resource receipt and unique fly PASS markers; no invented exit-code records",
                           declared_case_ids=expected,process_count=count,cohort_closure=[])
    if failed_native:
        for case in resolved["cases"]:
            for path in (Path(case["directory"])/"events.csv", Path(case["source_csv"]), Path(case["source_census_csv"])):
                reference(path.relative_to(source_run).as_posix())
                consumed[str(path)]=file_record(path)
            cohort=ip_prism_focus_diagnostics._load_case_events(source_run,case,resolved["contract"]["observation_planes"])
            stage_receipt["cohort_closure"].append(dict(case_id=case["case_id"],
                source_count=len(cohort["births"]),terminal_count=len(cohort["terminals"]),
                mother_count=len(cohort["census"])))
    return resolved, consumed, stage_receipt, rebound, reference


def prepare_recorded_analysis(run: Path, source_run: Path, contract_path: Path | None = None) -> None:
    """Freeze exact completed case observations for analysis without another Fly."""
    from msplatform.workflows.mr_design import ip_prism_local_diagnostics
    from msplatform.workflows.mr_design import ip_prism_local_field_diagnostics
    from msplatform.workflows.mr_design import ip_prism_focus_diagnostics
    assert callable(ip_prism_local_diagnostics.analyze_study)
    assert callable(ip_prism_local_field_diagnostics.export_field_diagnostics)
    assert callable(ip_prism_focus_diagnostics.analyze_focus_study)
    run,source_run=run.resolve(),source_run.resolve()
    inputs=run/"inputs"
    resolved,consumed,stage_receipt,rebound,reference=_completed_native_stage(source_run)
    contour=resolved["role"]=="resolved_ip_prism_contour_focus_study"
    names=("resolved_study.json",) if contour else ("resolved_study.json","component_particle_state.csv","source_census.csv")
    for name in names:
        source=reference("inputs/"+name)
        shutil.copyfile(source,inputs/name)
        consumed[str(source)]=file_record(source)
    for case in resolved["cases"]:
        for name in ("events.csv","samples.csv","axis_field.csv","geometry.json","source_occupancy.csv"):
            source=Path(case["directory"])/name
            relative=source.relative_to(source_run).as_posix()
            reference(relative)
            consumed[str(source)]=file_record(source)
        if contour:
            for name in ("source_csv", "source_census_csv"):
                source=Path(case[name])
                relative=source.relative_to(source_run).as_posix()
                reference(relative)
                consumed[str(source)]=file_record(source)
    if contour:
        for source in ip_prism_focus_diagnostics.contour_projection_paths(resolved).values():
            reference(source.relative_to(source_run).as_posix())
            consumed[str(source)]=file_record(source)
    if rebound:
        shutil.copyfile(source_run/"inputs/resolved_study.json",inputs/"native_resolved_study.json")
        write_json(inputs/"resolved_study.json",resolved)
    if contract_path is not None:
        if not contour:
            raise ValueError("analysis selection override requires a contour study")
        replacement=read_json(contract_path)
        validate_contour_contract(replacement, recorded_author=True)
        immutable=lambda c: {k:v for k,v in c.items() if k not in {"aperture_comparison", "claim"}}
        if immutable(replacement)!=immutable(resolved["contract"]):
            raise ValueError("recorded analysis may change only aperture comparison and claim; physical/numerical inputs must remain identical")
        shutil.copyfile(source_run/"inputs/resolved_study.json",inputs/"native_resolved_study.json")
        shutil.copyfile(contract_path,inputs/"analysis_contract.json")
        resolved["contract"]=replacement
        write_json(inputs/"resolved_study.json",resolved)
    write_json(inputs/"recorded_source_binding.json",dict(producer_manifest=file_record(source_run/"run_manifest.json"),
        consumed_records=consumed,stage_qualification=stage_receipt,scope="Path-bound small native observations only; no PA reread or new Fly"))
    freeze_code(inputs)
    config=read_json(run/"run_config.json")
    config["inputs"]={str(p.relative_to(run)):str(p) for p in inputs.rglob("*") if p.is_file()}
    config["inputs"].update({"native_record_"+str(k):p for k,p in enumerate(consumed)})
    config["parameters"]={"workflow":"ip_prism_contour_recorded_analysis" if contour else "ip_prism_distance_recorded_analysis","source_run":str(source_run),
                          "new_solver_execution":False,"gui_executed":False,"full_analyzer_flight_executed":False}
    if contract_path is not None:
        config["parameters"]["analysis_override_scope"]="Explicit virtual selector contract only; native resolved input retained, all physical and numerical fields unchanged"
    write_json(run/"run_config.json",config)


def main() -> None:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation",choices=("prepare","prepare-recorded-analysis","analyze","publish-manifest"))
    parser.add_argument("--run",type=Path,required=True)
    parser.add_argument("--contract",type=Path)
    parser.add_argument("--status",choices=("success","failed"))
    parser.add_argument("--source-run",type=Path)
    args=parser.parse_args()
    if args.operation=="prepare":
        if args.contract is None: parser.error("prepare requires --contract")
        prepare(args.run,args.contract)
    elif args.operation=="prepare-recorded-analysis":
        if args.source_run is None: parser.error("recorded analysis requires --source-run")
        prepare_recorded_analysis(args.run,args.source_run,args.contract)
    elif args.operation=="analyze":
        if read_json(args.run/"inputs/resolved_study.json")["role"] == "resolved_ip_prism_recorded_aperture_comparison":
            from msplatform.workflows.mr_design.ip_prism_aperture_diagnostics import analyze_aperture_comparison
            result = analyze_aperture_comparison(args.run)
            write_json(args.run/"summary.json", dict(result, status="success", gui_executed=False,
                                                     full_analyzer_flight_executed=False, new_solver_execution=False))
            return
        if read_json(args.run/"inputs/resolved_study.json")["role"] == "resolved_ip_prism_local_replay_package":
            analyze_replay_package(args.run)
            return
        if read_json(args.run/"inputs/resolved_study.json")["role"] == "resolved_ip_prism_contour_focus_study":
            from msplatform.workflows.mr_design.ip_prism_focus_diagnostics import analyze_focus_study
            result = analyze_focus_study(args.run)
            write_json(args.run/"summary.json", dict(result, status="success", role="ip_prism_contour_focus_study_summary",
                                                     gui_executed=False, full_analyzer_flight_executed=False))
            return
        from msplatform.workflows.mr_design.ip_prism_local_diagnostics import analyze_study
        from msplatform.workflows.mr_design.ip_prism_local_field_diagnostics import export_field_diagnostics
        result=analyze_study(args.run)
        export_field_diagnostics(args.run)
        write_json(args.run/"summary.json",dict(result,status="success",role="ip_prism_distance_study_summary",gui_executed=False,full_analyzer_flight_executed=False))
    else:
        if args.status is None: parser.error("publish-manifest requires --status")
        publish_manifest(args.run,args.status)


if __name__=="__main__":
    main()
