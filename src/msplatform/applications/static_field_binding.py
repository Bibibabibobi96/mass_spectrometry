"""Admit canonical static fields against their sealed physical and technical authorities."""
from __future__ import annotations
import argparse
import copy
import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any, Callable, Mapping
from msplatform.contracts.native_grid import validate_active_box_mm, validate_native_active_box
from msplatform.io.manifest_records import record_path, verify_record
from msplatform.results.static_field_lineage import (
    _within_record_lookup, _read, _sealed_record, _record,
    _native_payload_record, _require_native_payload_presence,
    _validate_operator_consumption, _validate_native_surface_absence,
    _retired_operator_records, _operator_projections,
)
from msplatform.assembly.models import mr_static_field as _scalar_policy
from msplatform.adapters.comsol import static_field_source as _comsol_source
from msplatform.adapters.simion import refine_numerics as _refine_numerics
from msplatform.adapters.simion import scalar_binding_transport as _transport
from msplatform.adapters.simion import static_field_codec as _native_codec

from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.components.multi_reflection_tof.voltage_authority import PS_GROUPS
from msplatform.components.multi_reflection_tof.operating_authority import load_object as _load_object
from msplatform.assembly.models.oa_mr_flight import _bunch_center_source_state
from msplatform.applications.mr_event_report import _collision_geometry_projection

def _approve_retired_operator_owner(owner: Path) -> dict:
    """Authorize exactly a public receipt's complete five scalar/surface pairs.

    Historical composition and pure-response declarations are metadata here;
    their own physical, numerical and composition checks still execute normally.
    """
    from msplatform.execution.solver_review_retirement import RECEIPT_NAME, verify_retirement
    from msplatform.io.file_identity import file_sha256

    receipt_path = owner.parent / RECEIPT_NAME
    receipt = _read(receipt_path)
    target_record = dict(path=str(owner), bytes=owner.stat().st_size, sha256=file_sha256(owner))
    if any(receipt.get("target_manifest", {}).get(k) != target_record[k] for k in ("bytes", "sha256")):
        raise ValueError("retired operator target manifest differs from its public receipt")
    candidates = [p for p in (owner.parent / "results/field_binding.json",
                              owner.parent / "results/response_basis.json") if p.is_file()]
    if len(candidates) != 1:
        raise ValueError("retired operator requires one canonical field or pure-response declaration")
    canonical = candidates[0]
    verify_record("operator_ancestry_binding", _record(owner, canonical))
    descriptor = _read(canonical)
    if (descriptor.get("role") not in {"mrtof_native_static_field_binding", "mrtof_native_static_field_response_basis"}
            or descriptor.get("accelerator_provider") != "ion_processor"
            or any(key in descriptor for key in ("local_domain_update", "response_level_reuse", "consumer_view"))
            or len(descriptor.get("refinement_windows", [])) != 4):
        raise ValueError("retired operator requires the original full five-level IP declaration")
    expected = {}
    for level in (descriptor["parent"], *descriptor["refinement_windows"]):
        if Path(level["manifest"]).resolve() != owner or not level.get("surface_path"):
            raise ValueError("retired operator requires five same-owner scalar/surface pairs")
        pa, surface = Path(level["pa_path"]).resolve(), Path(level["surface_path"]).resolve()
        if surface != Path(str(pa) + "-surf"):
            raise ValueError("retired operator fractional surface is not paired with its PA")
        for payload in (pa, surface):
            expected[payload] = _sealed_record(owner, payload)
    if len(expected) != 10:
        raise ValueError("retired operator requires ten distinct scalar/surface records")
    removed = receipt.get("removed_files", [])
    actual = {owner.parent / row["path"]: row for row in removed}
    if (len(actual) != 10 or len(removed) != 10 or set(actual) != set(expected)
            or receipt.get("selected_heavy_paths") not in (None, sorted(p.relative_to(owner.parent).as_posix() for p in expected))
            or any(any(actual[p].get(k) != r.get(k) for k in ("bytes", "sha256")) for p, r in expected.items())):
        raise ValueError("retired operator receipt must remove exactly the original five scalar/surface pairs")
    projections = _operator_projections.get()
    key = str(owner)
    receipt_record = dict(path=str(receipt_path), bytes=receipt_path.stat().st_size, sha256=file_sha256(receipt_path))
    if key not in projections:
        verify_retirement(owner.parent, consumed_paths=[canonical.relative_to(owner.parent).as_posix()])
        projections[key] = dict(schema_version=1, role="mrtof_native_operator_ancestry_projection",
            consumer_projection_id="ip-retired-scalar-operator-ancestry", usable_as_field_source=False,
            target_manifest=target_record, retirement_receipt=receipt_record,
            consumed_records={str(canonical.resolve()): _record(owner, canonical)})
    elif (projections[key]["retirement_receipt"] != receipt_record
          or projections[key]["target_manifest"] != target_record):
        raise ValueError("operator retirement receipt changed during recursive load")
    return {(owner, p): r for p, r in expected.items()}


@_within_record_lookup
def _load_operator_ancestry(path: Path, *, copy_owner: Path | None = None,
                            frozen_copy: Path | None = None, baseline: dict | None = None) -> dict[str, Any]:
    """Read sealed non-live operator lineage, including mixed-owner extensions.

    Only this recursive ancestry boundary can consult retired scalar identities.
    Public response selection remains strict; native metadata is not PA authorization.
    """
    from msplatform.execution.solver_review_retirement import RECEIPT_NAME
    from msplatform.io.file_identity import file_sha256

    descriptor = _read(path)
    is_response = baseline is not None
    loader = (lambda: _load_native_response_metadata(path, baseline)) if is_response else (lambda: load_binding(path))
    if "parent" not in descriptor:
        # An overlay is a live wrapper, not a retired five-level declaration;
        # its public loader validates its owner and the enclosed live fields.
        return loader()
    levels = [descriptor["parent"], *descriptor["refinement_windows"]]
    retired = {Path(level["manifest"]).resolve() for level in levels
               if (Path(level["manifest"]).parent / RECEIPT_NAME).is_file()}
    if not retired:
        return loader()
    # A fine extension/reused response belongs to its first, newly written
    # window, even though its parent scalar belongs to an older retired run.
    owner = Path((levels[1] if "local_domain_update" in descriptor or "response_level_reuse" in descriptor
                  or is_response else levels[0])["manifest"]).resolve()
    canonical = owner.parent / ("results/response_basis.json" if is_response else "results/field_binding.json")
    verify_record("operator_ancestry_binding", _record(owner, canonical))
    if descriptor != _read(canonical):
        raise ValueError("operator ancestry descriptor differs from the complete original declaration")
    if copy_owner is not None:
        copy_path = frozen_copy if frozen_copy is not None else path
        copy_record = _record(copy_owner, copy_path)
        verify_record("operator_ancestry_binding_copy", copy_record, base_dir=copy_owner.parent)
        if _read(copy_path) != descriptor:
            raise ValueError("operator ancestry locator differs from its consumer-owned frozen declaration")
    elif path.resolve() != canonical.resolve() or frozen_copy is not None:
        raise ValueError("operator ancestry copy requires its explicit sealed consumer owner")
    approved = {}
    for retired_owner in retired:
        approved.update(_approve_retired_operator_owner(retired_owner))
        if copy_owner is not None:
            _operator_projections.get()[str(retired_owner)]["consumed_records"].update({
                str(copy_path.resolve()): copy_record,
                str(copy_owner.resolve()): dict(path=str(copy_owner.resolve()), bytes=copy_owner.stat().st_size,
                                               sha256=file_sha256(copy_owner))})
    token = _retired_operator_records.set({**(_retired_operator_records.get() or {}), **approved})
    try:
        result = loader()
    finally:
        _retired_operator_records.reset(token)
    result["usable_as_field_source"] = False
    return result


def verify_joint_asset_records(binding: dict[str, Any]) -> None:
    """Verify actual guarded native payloads once, including overlay headers, excluding lineage."""
    records = {}
    def add(record, path):
        actual = Path(record["path"]).resolve()
        if actual != Path(path).resolve():
            raise ValueError("Joint asset record path differs from actual binding")
        if actual in records and any(records[actual][key] != record[key] for key in ("bytes", "sha256")):
            raise ValueError("Joint asset has conflicting sealed identities")
        records[actual] = record

    for level in [binding, *binding.get("refinement_windows", [])]:
        if "scalar_pa" in level["records"]:
            add(level["records"]["scalar_pa"], level["sources"]["scalar_pa"])
        if level["records"].get("surface") is not None:
            add(level["records"]["surface"], level["sources"]["surface"])
    for instance in binding.get("instances", []):
        add(instance["record"], instance["pa_path"])
        owner = Path(instance["manifest"])
        surface = Path(str(instance["pa_path"]) + "-surf").resolve()
        manifest = _read(owner)
        if any(Path(record["path"]).resolve() == surface
               for record in [*manifest.get("outputs", []), *manifest.get("inputs", {}).values()]):
            add(_sealed_record(owner, surface), surface)
    for record in records.values():
        verify_record("live joint field asset", record)
    overlay = binding.get("collision_overlay")
    if overlay is not None:
        plan = _read(Path(overlay["patch_plan_path"]))
        source = load_binding(Path(binding["source_descriptor_path"]))
        verify_collision_overlay_support(source, plan)
        _native_codec.verify_collision_overlay_payload(plan, binding["instances"][-1]["pa_path"])


def native_refine_numerics(plan: Mapping[str, Any], manifest: Path) -> dict[str, Any]:
    """Verify a sealed plan's stopping authority; read legacy defaults without rewriting them."""
    remaining = dict(plan)
    path = remaining.pop("numerical_contract_path", None)
    if path is not None:
        if not isinstance(path, str) or not path:
            raise ValueError("native numerical_contract_path must identify its frozen contract")
        contract_path = Path(path)
        verify_record("numerical_contract", _record(manifest, contract_path), base_dir=manifest.parent)
        numerics = _refine_numerics.resolve_native_refine_numerics(_read(contract_path))
        if "refine_skipped_point" in remaining and type(remaining["refine_skipped_point"]) is not bool:
            raise ValueError("native plan refine_skipped_point must be Boolean")
        if isinstance(remaining.get("convergence_v"), bool):
            raise ValueError("native plan convergence_v must be numeric, not Boolean")
        if any(remaining.pop(key, None) != value for key, value in numerics.items()):
            raise ValueError("native plan stopping differs from its sealed numerical contract")
    else:
        if remaining.get("refine_stopping", "installed_default") != "installed_default":
            raise ValueError("native nondefault stopping lacks its numerical contract")
        numerics = dict(refine_stopping="installed_default")

    def has_convergence(value: Any) -> bool:
        if isinstance(value, Mapping):
            return any("convergence" in key.lower() or key in {"refine_skipped_point", "skipped_point"}
                       or has_convergence(item) for key, item in value.items())
        return isinstance(value, list) and any(has_convergence(item) for item in value)

    if has_convergence(remaining):
        raise ValueError("native plan contains an unbound convergence override")
    return dict(solver="SIMION2020", **numerics, surface="fractional")


def native_numerics_match(binding: Mapping[str, Any], numerical_contract_path: str | Path) -> bool:
    """Check every loaded native level against the requested contract, without PA I/O."""
    expected = _refine_numerics.resolve_native_refine_numerics(_read(Path(numerical_contract_path)))
    if binding.get("mode") != "native_static_pa":
        raise ValueError("native numerical matching requires a loaded native binding")
    return all(_refine_numerics.native_refine_identity_matches(level["native_solver_numerics"], expected)
               for level in (binding, *binding["refinement_windows"]))


def _load_native_level(spec: dict[str, Any]) -> dict[str, Any]:
    """Resolve ordinary native PA/surface and sealed physical/numerical authorities."""
    manifest = Path(spec["manifest"])
    paths = {name: Path(spec[key]) for name, key in (
        ("scalar_pa", "pa_path"),
        ("voltage_authority", "voltage_authority_path"),
        ("geometry_authority", "geometry_authority_path"),
        ("numerical_plan", "numerical_plan_path"))}
    records = {name: (_native_payload_record(manifest, path) if name == "scalar_pa" else _record(manifest, path))
               for name, path in paths.items()}
    if spec["surface_path"] is None:
        _validate_native_surface_absence(manifest, paths["scalar_pa"])
    else:
        paths["surface"] = Path(spec["surface_path"])
        records["surface"] = _native_payload_record(manifest, paths["surface"])
        if str(paths["surface"].resolve()) != str(paths["scalar_pa"].resolve()) + "-surf":
            raise ValueError("native PA requires its same-basename fractional surface")
    plan = _read(paths["numerical_plan"])
    _validate_operator_consumption(plan, manifest)
    if spec["surface_path"] is None and plan.get("crop") is not None:
        for name, key in (("voltage_authority", "frozen_input"), ("geometry_authority", "resolved_geometry")):
            original_path = Path(plan[key])
            verify_record(name, _record(manifest, original_path), base_dir=manifest.parent)
            if _read(original_path) != _read(paths[name]):
                raise ValueError("native crop authority differs from its solved source")
    numerics = native_refine_numerics(plan, manifest)
    grid = spec["grid"]
    _scalar_policy.validate_native_grid(grid, plan)
    return dict(mode="native_static_pa", manifest=str(manifest.resolve()), grid=grid,
                numerical_plan_path=str(paths["numerical_plan"].resolve()),
                native_solver_numerics=numerics,
                authority=_read(paths["voltage_authority"]), geometry=_read(paths["geometry_authority"]),
                sources={**{name: str(p.resolve()) for name, p in paths.items()},
                         "surface": str(paths["surface"].resolve()) if "surface" in paths else None},
                records={**records, "surface": records.get("surface")})


def _load_native_scalar_levels(binding: dict[str, Any]) -> tuple[dict, list[dict]]:
    """Resolve ordered scalar levels and their sealed solve ancestry."""
    base = _load_native_level(binding["parent"])
    view = _native_codec.validate_native_consumer_view(binding.get("consumer_view"))
    contract = _read(Path(_read(Path(base["numerical_plan_path"]))["numerical_contract_path"])) if view else None
    if view and contract["simion"]["numerical_profiles"]["native_static_field"].get("consumer_view") != view:
        raise ValueError("native consumer view differs from frozen numerical authority")
    parent_plan = _read(Path(base["numerical_plan_path"]))
    parent_boundary = parent_plan.get("boundary_mode")
    # The original sealed parent predates the named boundary field; its actual
    # geometry declaration explicitly records five ground faces and no x0 wall.
    if parent_boundary is None and "Five outer e(0) faces, no x=0 wall" in parent_plan.get("physical_expression", ""):
        parent_boundary = "grounded_enclosure"
    if parent_boundary != "grounded_enclosure":
        raise ValueError("native parent requires the frozen grounded enclosure boundary")
    base["native_solver_numerics"]["boundary_mode"] = parent_boundary
    authority, geometry = base["authority"], base["geometry"]
    values = authority.get("analyzer_electrode_voltages_v")
    if (not isinstance(values, list) or len(values) != 20
            or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in values)):
        raise ValueError("native field requires complete finite full20 voltage authority")
    windows, names = [], set()
    if not isinstance(binding["refinement_windows"], list):
        raise ValueError("native refinement_windows must be ordered")
    for spec in binding["refinement_windows"]:
        name = spec["name"]
        if not isinstance(name, str) or not name or name in names:
            raise ValueError("native window names must be unique and nonempty")
        local = _load_native_level(spec)
        plan = _read(Path(local["sources"]["numerical_plan"]))
        if (local["authority"] != authority or local["geometry"] != geometry
                or Path(plan["parent_manifest"]).resolve() != Path(spec["parent_manifest"]).resolve()
                or plan.get("boundary_mode") != "x_mirror_five_faces"):
            raise ValueError("native window physical authority or five-face parent differs")
        local.update(name=name, active_box_mm=validate_native_active_box(spec["active_box_mm"], local["grid"]))
        local["native_solver_numerics"]["boundary_mode"] = plan["boundary_mode"]
        windows.append(local)
        names.add(name)
    # Boundary ancestry is independent of first-match flight priority. Resolve
    # sealed PA identities, so a fine window may precede its E-level source.
    levels = [base, *windows]
    if view:
        for level in levels:
            if level["grid"]["dimensions"][0] != view["stored_x_nodes"]:
                raise ValueError("native consumer view dimensions differ")
            plan = _read(Path(level["numerical_plan_path"]))
            if plan.get("consumer_view") != view or plan.get("refine_performed") is not False:
                raise ValueError("consumer view must retain its original three-dimensional solve")
            if "consumer_view_source" in plan:
                source = _load_native_level(plan["consumer_view_source"])
                expected = copy.deepcopy(source["grid"])
                expected["dimensions"][0] = view["stored_x_nodes"]
                receipt_path = Path(plan["consumer_view_receipt_path"])
                owner = Path(level["manifest"])
                verify_record("consumer_view_crop", _record(owner, receipt_path), base_dir=owner.parent)
                receipt = _read(receipt_path)
                if (level["grid"] != expected or level["authority"] != source["authority"]
                        or level["geometry"] != source["geometry"] or receipt.get("status") != "PASS"
                        or receipt.get("refine_after_crop") is not False
                        or receipt.get("full_dimensions") != source["grid"]["dimensions"]
                        or receipt.get("consumer_dimensions") != expected["dimensions"]):
                    raise ValueError("consumer view crop differs from sealed three-dimensional source")
            elif "materialization_receipt_path" not in plan:
                raise ValueError("consumer view lacks crop or materialization evidence")
    identities = [(Path(level["manifest"]).resolve(), Path(level["sources"]["scalar_pa"]).resolve())
                  for level in levels]
    parents = {}
    for index, local in enumerate(windows, 1):
        plan = _read(Path(local["numerical_plan_path"]))
        identity = (Path(plan["parent_manifest"]).resolve(), Path(plan["parent_pa"]).resolve())
        if identity not in identities:
            raise ValueError("native window parent differs from declared sealed levels")
        parent_index = identities.index(identity)
        if identity == identities[index]:
            raise ValueError("native boundary source contains a self-reference or cycle")
        if any(levels[other]["grid"] != levels[parent_index]["grid"]
               for other, candidate in enumerate(identities) if candidate == identity):
            raise ValueError("native boundary source aliases have conflicting grids")
        parents[index] = parent_index
        source_grid = levels[parent_index]["grid"]
        box = plan["box_mm"]
        if any(box[a] < source_grid["origin_mm"][a] or box[a+3] >
               source_grid["origin_mm"][a] + (source_grid["dimensions"][a]-1)*source_grid["pitch_mm"][a]
               for a in range(3)):
            raise ValueError("native five-face window extends outside its boundary source domain")
    for index in parents:
        visited = set()
        while index:
            if index in visited:
                raise ValueError("native boundary source contains a self-reference or cycle")
            visited.add(index)
            index = parents[index]
    return base, windows


@_within_record_lookup
def read_native_scalar_binding(path: Path, *, hold=None) -> dict[str, Any]:
    """Resolve scalar-only metadata, holding its field payloads when consumed."""
    binding = _read(path)
    owner = path.resolve().parent.parent / "run_manifest.json"
    if (set(binding) != {"schema_version", "role", "manifest", "parent", "refinement_windows",
                         "fly_authorized", "qualification_passed"}
            or type(binding["schema_version"]) is not int or binding["schema_version"] != 1
            or binding["role"] != "mrtof_native_scalar_field_binding"
            or binding["manifest"] != str(owner)
            or binding["fly_authorized"] is not False or binding["qualification_passed"] is not False
            or not isinstance(binding["refinement_windows"], list)
            or any(row.get("manifest") != str(owner)
                   for row in (binding["parent"], *binding["refinement_windows"]))):
        raise ValueError("scalar field binding requires its single owner and no collision qualification")
    descriptor = _record(owner, path)
    verify_record("native scalar descriptor", descriptor, base_dir=owner.parent)
    if hold is not None:
        levels = (binding["parent"], *binding["refinement_windows"])
        for keys, outputs_only in (
            (("pa_path", "surface_path"), True),
            (("voltage_authority_path", "geometry_authority_path", "numerical_plan_path"), False),
        ):
            paths = {Path(spec[key]) for spec in levels for key in keys if spec[key] is not None}
            hold([_sealed_record(owner, item) for item in sorted(paths)], outputs_only=outputs_only)
    base, windows = _load_native_scalar_levels(binding)
    return dict(base, refinement_windows=windows, descriptor_record=descriptor)


def _load_native_binding(binding: dict[str, Any], *, pure_response: bool = False) -> dict[str, Any]:
    """Consume sealed native static fields, with independent explicit collision assets."""
    provider = binding.get("accelerator_provider")
    ip_replacement = provider == "ion_processor"
    required = {"schema_version", "role", "parent", "refinement_windows", "instances"}
    if ip_replacement:
        required |= {"accelerator_provider", "assembly_scope", "replacement_assembly"}
    optional = {"consumer_view", "local_domain_update", "response_level_reuse"} if ip_replacement else {"consumer_view"}
    if (binding.get("schema_version") != 1 or set(binding) - optional != required):
        raise ValueError("unsupported native static binding declaration")
    base, windows = _load_native_scalar_levels(binding)
    authority, geometry = base["authority"], base["geometry"]
    instances = binding["instances"]
    roles = ["global_fallback", "native_corridor",
             "ion_processor_collision" if ip_replacement else "accelerator", "detector"]
    if not isinstance(instances, list) or [i.get("role") for i in instances] != roles:
        raise ValueError("native binding requires four ordered independent collision instances")
    resolved = []
    for instance in instances:
        origin = instance["origin_mm"]
        if (not isinstance(origin, list) or len(origin) != 3 or any(
                isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in origin)):
            raise ValueError("collision instance requires finite origin_mm")
        path, manifest = Path(instance["pa_path"]), Path(instance["manifest"])
        resolved.append(dict(instance, pa_path=str(path.resolve()), manifest=str(manifest.resolve()),
                             record=_native_payload_record(manifest, path)))
    assembly = authority["assembly"]
    if ip_replacement:
        _validate_ip_replacement(binding, base, windows, resolved, pure_response=pure_response)
        return dict(binding, **base, instances=resolved, refinement_windows=windows,
                    accelerator_front_z_mm=None)
    if assembly.get("accelerator_provider") == "ion_processor":
        raise ValueError("IP assembly requires its explicit replacement binding identity")
    if (resolved[2]["origin_mm"] != assembly["accelerator_iob_origin_mm"]
            or geometry["detector"]["box"] != assembly["detector"]["box"]):
        raise ValueError("native collision assembly poses or detector geometry differ")
    oa = assembly["accelerator_resolved_electrodes"]
    solids = [oa["grounded_enclosure"]["outer_box_mm"], oa["repeller"]["solid_box_mm"],
              *[e["frame_outer_box_mm"] for e in oa["grid_supports"]], *[e["outer_box_mm"] for e in oa["rings"]]]
    front = min(b["z_min_mm"] for b in solids) + oa["local_to_pa_translation_mm"][2] + resolved[2]["origin_mm"][2]
    return dict(binding, **base, instances=resolved, refinement_windows=windows, accelerator_front_z_mm=front)


def _validate_ip_fine_extension(binding: dict, base: dict, windows: list, instances: list) -> None:
    """Verify the one declared mixed-owner exception without weakening ordinary fields."""
    from msplatform.components.multi_reflection_tof.native_field_science import extend_fine_z_domain
    from msplatform.adapters.simion.mr_geometry import ordinary_pa_file_bytes
    if [w["name"] for w in windows] != ["ion_processor_local", "positive_integer_grid_a",
                                          "negative_integer_grid_a", "covered_local"]:
        raise ValueError("IP fine extension must retain all four ordered windows")
    fine = windows[0]
    owner = Path(fine["manifest"])
    record = binding["local_domain_update"]
    path = Path(record["path"])
    sealed = _record(owner, path)
    if any(record.get(k) != sealed.get(k) for k in ("path", "bytes", "sha256")):
        raise ValueError("IP fine extension provenance differs from its new owner")
    verify_record("IP fine extension provenance", sealed, base_dir=owner.parent)
    lineage = _read(path)
    if (set(lineage) != {"schema_version", "role", "update", "reused_levels", "source_manifest", "source_binding"}
            or lineage["schema_version"] != 1 or lineage["role"] != "mrtof_ip_fine_domain_update"
            or lineage["reused_levels"] != ["parent", "window_1", "window_2", "window_3"]
            or binding.get("consumer_view") or owner.resolve() == Path(base["manifest"]).resolve()):
        raise ValueError("IP fine extension requires its closed ordinary mixed-owner provenance")
    source_record = lineage["source_binding"]
    source_path = Path(source_record["path"])
    expected_record = _record(owner, source_path)
    if any(source_record.get(k) != expected_record.get(k) for k in ("path", "bytes", "sha256")):
        raise ValueError("IP fine extension source binding differs from its new owner")
    verify_record("IP fine extension source", source_record, base_dir=owner.parent)
    source_descriptor = _read(source_path)
    if source_descriptor.get("local_domain_update") or source_descriptor.get("consumer_view"):
        raise ValueError("IP fine extension source must be an ordinary unextended field")
    source = _load_operator_ancestry(source_path, copy_owner=owner)
    verify_record("IP fine extension source manifest", lineage["source_manifest"])
    if (Path(lineage["source_manifest"]["path"]).resolve() != Path(source["manifest"]).resolve()
            or source["accelerator_provider"] != binding["accelerator_provider"]
            or source["authority"] != base["authority"] or source["geometry"] != base["geometry"]
            or binding["parent"] != source_descriptor["parent"]
            or binding["refinement_windows"][1:] != source_descriptor["refinement_windows"][1:]
            or any(binding["instances"][i] != source_descriptor["instances"][i] for i in (0, 1, 3))):
        raise ValueError("IP fine extension changes reused fields, voltages, geometry or collision ancestry")
    old = source["refinement_windows"][0]
    expected_grid, active = extend_fine_z_domain(old["grid"], old["active_box_mm"], lineage["update"], source["grid"])
    fine_plan = _read(Path(fine["numerical_plan_path"]))
    if (fine["grid"] != expected_grid or fine["active_box_mm"] != active or fine["name"] != old["name"]
            or fine["native_solver_numerics"] != old["native_solver_numerics"]
            or Path(fine_plan["local_domain_update_path"]).resolve() != path.resolve()
            or Path(fine_plan["parent_manifest"]).resolve() != Path(source["manifest"]).resolve()
            or Path(fine_plan["parent_pa"]).resolve() != Path(source["sources"]["scalar_pa"]).resolve()
            or instances[2]["manifest"] != str(owner.resolve())
            or instances[2]["origin_mm"] != expected_grid["origin_mm"]
            or Path(instances[2]["pa_path"]).resolve() != (owner.parent / "simion/ip_collision/ip_collision.pa").resolve()
            or len({i["pa_path"] for i in instances}) != 4
            or instances[2]["pa_path"] == fine["sources"]["scalar_pa"]):
        raise ValueError("IP fine extension changes its declared grid, route, stopping, parent or occupancy owner")
    occupancy_path = owner.parent / "inputs/ip_collision_plan.json"
    verify_record("IP fine occupancy plan", _record(owner, occupancy_path), base_dir=owner.parent)
    occupancy = _read(occupancy_path)
    geometry_path = Path(occupancy["resolved_geometry"])
    verify_record("IP fine occupancy geometry", _record(owner, geometry_path), base_dir=owner.parent)
    if (any(occupancy[k] != expected_grid[k] for k in ("dimensions", "pitch_mm", "symmetry"))
            or occupancy["origin_mm"] != expected_grid["origin_mm"]
            or occupancy.get("refine_performed") is not False or occupancy.get("fast_adjust_performed") is not False
            or _read(geometry_path) != source["geometry"]
            or instances[2]["record"]["bytes"] != ordinary_pa_file_bytes(expected_grid["dimensions"], expected_grid["pitch_mm"])):
        raise ValueError("IP fine occupancy differs from its new full-domain geometry and grid")


def validate_ip_fine_response_reuse(old: dict, source: dict, axis: str) -> None:
    """Accept only the existing pure P1/P2 operator outside its extended fine domain."""
    from msplatform.components.multi_reflection_tof.native_field_science import _response_authority
    from msplatform.components.multi_reflection_tof.native_field_science import extend_fine_z_domain
    if (axis not in {"p1", "p2"} or old["response_basis"]["axis"] != axis
            or source.get("accelerator_provider") != "ion_processor"
            or not source.get("local_domain_update") or source.get("consumer_view")
            or _response_authority(source["authority"], old["response_basis"]) != old["authority"]):
        raise ValueError("IP fine response reuse requires same-axis pure35 and an extended ordinary source")
    before = native_response_operator(old, source["authority"])
    after = native_response_operator(source, source["authority"])
    if (before["geometry"] != after["geometry"]
            or before["boundary_parent_indices"] != after["boundary_parent_indices"]
            or len(before["full_solve_grids"]) != 5 or len(after["full_solve_grids"]) != 5
            or any(before["full_solve_grids"][i] != after["full_solve_grids"][i] for i in (0, 2, 3, 4))):
        raise ValueError("IP fine response reuse changes geometry, full solve grids or parent dependencies")
    old_levels, new_levels = [old, *old["refinement_windows"]], [source, *source["refinement_windows"]]
    for i, (left, right) in enumerate(zip(old_levels, new_levels, strict=True)):
        keys = ("native_solver_numerics",) if i == 1 else ("grid", "active_box_mm", "name", "native_solver_numerics")
        if any(left.get(k) != right.get(k) for k in keys):
            raise ValueError("IP fine response reuse changes route, pitch or actual stopping")
    update = _read(Path(source["local_domain_update"]["path"]))["update"]
    grid, active = extend_fine_z_domain(old_levels[1]["grid"], old_levels[1]["active_box_mm"], update, source["grid"])
    if grid != new_levels[1]["grid"] or active != new_levels[1]["active_box_mm"]:
        raise ValueError("IP fine response reuse is not the same declared lower-z extension")
    for i in (1, 3):
        if old["instances"][i] != source["instances"][i]:
            raise ValueError("IP fine response reuse changes retained collision assets")


def _validate_ip_response_level_reuse(binding: dict, base: dict, windows: list, instances: list) -> None:
    """Verify a sealed new fine response and four original pure-response owners."""
    owner = Path(windows[0]["manifest"])
    record = binding["response_level_reuse"]
    sealed = _record(owner, Path(record["path"]))
    if any(record.get(k) != sealed.get(k) for k in ("path", "bytes", "sha256")):
        raise ValueError("IP response reuse provenance differs from its new fine owner")
    verify_record("IP response reuse provenance", sealed, base_dir=owner.parent)
    lineage = _read(Path(record["path"]))
    if (set(lineage) != {"schema_version", "role", "axis", "reused_levels", "source_basis", "source_basis_manifest"}
            or lineage["schema_version"] != 1 or lineage["role"] != "mrtof_ip_fine_response_reuse"
            or lineage["reused_levels"] != ["parent", "window_1", "window_2", "window_3"]):
        raise ValueError("unsupported IP response reuse provenance")
    for name in ("source_basis", "source_basis_manifest"):
        verify_record("IP reused " + name, lineage[name])
    old_path = Path(lineage["source_basis"]["path"])
    old_descriptor = _read(old_path)
    if old_descriptor.get("response_level_reuse"):
        raise ValueError("IP response reuse requires the original complete pure response")
    old_source = _load_operator_ancestry(Path(old_descriptor["source_binding_path"]),
        copy_owner=Path(old_descriptor["refinement_windows"][0]["manifest"]))
    old = _load_operator_ancestry(old_path, baseline=old_source)
    if Path(lineage["source_basis_manifest"]["path"]).resolve() != Path(old["refinement_windows"][0]["manifest"]).resolve():
        raise ValueError("IP reused response manifest differs")
    fine = windows[0]
    fine_plan = _read(Path(fine["numerical_plan_path"]))
    source_path = Path(fine_plan["ip_source_binding_path"])
    verify_record("IP response ordinary source", _record(owner, source_path), base_dir=owner.parent)
    source = _load_operator_ancestry(source_path, copy_owner=owner)
    validate_ip_fine_response_reuse(old, source, lineage["axis"])
    if (binding["parent"] != old_descriptor["parent"]
            or binding["refinement_windows"][1:] != old_descriptor["refinement_windows"][1:]
            or fine["grid"] != source["refinement_windows"][0]["grid"]
            or fine["active_box_mm"] != source["refinement_windows"][0]["active_box_mm"]
            or fine["name"] != "ion_processor_local" or base["authority"] != old["authority"]
            or Path(fine_plan["response_level_reuse_path"]).resolve() != Path(record["path"]).resolve()
            or owner.resolve() == Path(base["manifest"]).resolve()
            or Path(fine_plan["parent_pa"]).resolve() != Path(old["sources"]["scalar_pa"]).resolve()
            or Path(fine_plan["parent_manifest"]).resolve() != Path(old["manifest"]).resolve()
            or instances[0]["pa_path"] != base["sources"]["scalar_pa"]
            or instances[1:] != source["instances"][1:]):
        raise ValueError("IP response reuse changes fields, pure excitation, parent, route or collision ancestry")


def _sealed_fresh_ip_origin(owner: Path, source_path: Path, binding: dict[str, Any],
                            assembly: dict[str, Any], *, pure_response: bool) -> bool:
    """Recover an unused hint in an already frozen full-fresh replacement run.

    The old fresh emitter wrote a source locator without consuming an asset.
    Only its sealed closed request and full plan can establish that distinction;
    a real or sealed source, response or derived operator retains strict ancestry.
    New emitters omit this hint, so new runs do not need this recovery branch.
    """
    hint = owner.parent / "inputs/source_binding.json"
    if pure_response or source_path.resolve() != hint.resolve() or source_path.exists():
        return False
    manifest = _read(owner)
    records = [*manifest.get("inputs", {}).values(), *manifest["outputs"]]
    if any(isinstance(record, dict) and Path(record.get("path", "")).resolve() == hint.resolve()
           for record in records):
        return False
    documents = []
    for name in ("request", "plan"):
        path = owner.parent / "inputs" / (name + ".json")
        verify_record("sealed fresh IP " + name, _record(owner, path), base_dir=owner.parent)
        documents.append(_read(path))
    request, plan = documents
    keys = {"schema_version", "role", "run_id", "replacement_assembly_path", "replacement_assembly_manifest",
            "numerical_contract_path", "ion_processor_local_grid", "surface_allowance_bytes_per_level"}
    forbidden = {"source_binding_record", "source_binding_path", "source_authority", "response_basis",
                 "reuse_source", "source_solve_manifest", "source_solve_plan_path", "materialization_manifest"}
    levels = plan.get("levels", {})
    if (set(request) != keys or request.get("schema_version") != 1
            or request.get("role") != "mrtof_native_static_field_provider_request"
            or plan.get("schema_version") != 1 or plan.get("role") != "mrtof_native_static_field_provider_plan"
            or request.get("run_id") != plan.get("run_id") or plan.get("run_id") != owner.parent.name
            or plan.get("project") != "multi_reflection_tof" or plan.get("operation") != "refine"
            or any(plan.get(key) != binding.get(key) for key in ("accelerator_provider", "assembly_scope", "replacement_assembly"))
            or not isinstance(levels, dict) or not levels
            or any(forbidden.intersection(value) or value.get("refine_performed") is False
                   for value in (plan, *levels.values()))
            or {"source_binding", "source_response_basis"}.intersection(plan.get("inputs", {}))
            or Path(request["replacement_assembly_path"]).resolve() != Path(binding["replacement_assembly"]["path"]).resolve()
            or Path(plan.get("inputs", {}).get("replacement_assembly", "")).resolve()
            != Path(request["replacement_assembly_path"]).resolve()
            or Path(request["replacement_assembly_manifest"]).resolve()
            != Path(assembly["replacement_assembly_manifest"]["path"]).resolve()):
        raise ValueError("missing IP source hint is not justified by a sealed full-fresh replacement origin")
    return True


def _validate_ip_replacement(binding: dict[str, Any], base: dict[str, Any],
                             windows: list[dict[str, Any]], instances: list[dict[str, Any]], *, pure_response: bool = False) -> None:
    """Bind fresh full-C0 IP fields and thin-metal occupancy to their sealed design.

    Only small authority documents are hashed here. PA records retain the common
    immutable-source/consumer verification boundary used by native field flights.
    """
    provider = "ion_processor"
    scope = "full_c0_ion_processor_replacement"
    assembly, geometry = base["authority"]["assembly"], base["geometry"]
    if (binding.get("assembly_scope") != scope or assembly.get("assembly_scope") != scope
            or assembly.get("accelerator_provider") != provider
            or assembly.get("post_extraction_state") != "pulse_held_rf_zero"
            or "accelerator_resolved_electrodes" in assembly or "accelerator_component_layout" in geometry
            or "accelerator_component_geometry" in geometry):
        raise ValueError("IP binding requires fresh complete replacement without old OA assets")
    owner = Path(base["manifest"])
    for level in (base, *windows):
        for name in ("voltage_authority", "geometry_authority", "numerical_plan"):
            verify_record("IP frozen " + name, level["records"][name], base_dir=Path(level["manifest"]).parent)
    design_manifest = assembly["replacement_assembly_manifest"]
    verify_record("IP design owner manifest", design_manifest)
    design_owner = Path(design_manifest["path"])
    replacement = assembly["replacement_assembly"]
    if binding["replacement_assembly"] != replacement:
        raise ValueError("IP replacement receipt identity differs from voltage authority")
    path = Path(replacement["path"])
    sealed = _record(design_owner, path)
    if any(replacement.get(key) != sealed.get(key) for key in ("path", "bytes", "sha256")):
        raise ValueError("IP replacement receipt differs from its owning manifest")
    verify_record("IP replacement receipt", sealed, base_dir=design_owner.parent)
    receipt = _read(path)
    geometry_path = Path(receipt["assembly_geometry_path"])
    verify_record("IP replacement geometry", _record(design_owner, geometry_path), base_dir=design_owner.parent)
    point_path = Path(receipt["source_config_paths"]["native_operating_point"])
    verify_record("IP replacement operating point", _record(design_owner, point_path), base_dir=design_owner.parent)
    registration = assembly["ion_processor_registration"]
    if (receipt.get("old_oa_removed") is not True or receipt.get("old_oa_field_reuse_allowed") is not False
            or _read(geometry_path) != geometry or assembly["detector"] != geometry["detector"]
            or assembly["ion_processor_electrodes"] != geometry["ion_processor_electrodes"]
            or registration != receipt["assembly_coordinate_transform"]
            or registration.get("to_frame_id") != geometry.get("frame_id")
            or assembly["native_operating_point"] != _read(point_path)):
        raise ValueError("IP replacement geometry, frame or operating point differs from frozen design")
    matching_path = Path(receipt["input_identities"][-1]["path"])
    verify_record("IP frozen voltage projection", receipt["input_identities"][-1])
    expected_values = _read(matching_path)["field_assembly_reference"]["provider_voltage_projection"]["values_v15"]
    if pure_response:
        expected_values = [0.0] * 15
    rows = base["authority"].get("component_voltages_v", [])
    if (len(rows) != 16 or [(row.get("component_namespace"), row.get("component_electrode_id"))
                           for row in rows] != [("ion_processor", i) for i in range(1, 16)] + [("detector", 25)]
            or any(isinstance(row.get("voltage_v"), bool) or not isinstance(row.get("voltage_v"), (int, float))
                   or not math.isfinite(row["voltage_v"]) for row in rows) or rows[-1]["voltage_v"] != 0
            or [row["voltage_v"] for row in rows[:-1]] != expected_values):
        raise ValueError("IP replacement requires complete finite provider15 and grounded detector voltages")
    if "response_level_reuse" in binding:
        if not pure_response:
            raise ValueError("IP response reuse cannot authorize an ordinary Fly field")
        _validate_ip_response_level_reuse(binding, base, windows, instances)
        return
    if "local_domain_update" in binding:
        if pure_response:
            raise ValueError("IP fine extension does not authorize response reuse")
        _validate_ip_fine_extension(binding, base, windows, instances)
        return
    parent_plan = _read(Path(base["numerical_plan_path"]))
    source_path = parent_plan.get("ip_source_binding_path")
    source = None
    if source_path is not None and not _sealed_fresh_ip_origin(
            owner, Path(source_path), binding, assembly, pure_response=pure_response):
        source_path = Path(source_path)
        verify_record("IP unchanged source binding", _record(owner, source_path), base_dir=owner.parent)
        source_descriptor = _read(source_path)
        if Path(source_descriptor["parent"]["manifest"]).resolve() == owner.resolve():
            raise ValueError("IP response source must belong to a distinct sealed owner")
        source = _load_operator_ancestry(source_path, copy_owner=owner)
        if (source.get("accelerator_provider") != provider or source["geometry"] != geometry
                or source["authority"]["assembly"] != assembly
                or [{k: item[k] for k in ("role", "manifest", "pa_path", "origin_mm")} for item in instances[1:]]
                != [{k: item[k] for k in ("role", "manifest", "pa_path", "origin_mm")} for item in source["instances"][1:]]):
            raise ValueError("IP response/compose changes sealed geometry or collision ancestry")
        if (len(windows) != len(source["refinement_windows"])
                or base["grid"] != source["grid"]
                or any(any(current.get(key) != original.get(key) for key in ("name", "grid", "active_box_mm"))
                       for current, original in zip(windows, source["refinement_windows"], strict=True))):
            raise ValueError("IP P/S fields must preserve all actual source grids and active routes")
    if (not windows or windows[0].get("name") != "ion_processor_local"
            or any(Path(level["manifest"]).resolve() != owner.resolve() for level in windows)
            or source is None and any(Path(item["manifest"]).resolve() != owner.resolve() for item in instances)):
        raise ValueError("IP fine-first priority and all assets require this fresh field owner")
    fine = windows[0]
    fine_plan = _read(Path(fine["numerical_plan_path"]))
    if (Path(fine_plan["parent_pa"]).resolve() != Path(base["sources"]["scalar_pa"]).resolve()
            or instances[0]["pa_path"] != base["sources"]["scalar_pa"]
            or instances[0]["origin_mm"] != base["grid"]["origin_mm"]
            or instances[1]["origin_mm"] != base["grid"]["origin_mm"]
            or instances[2]["origin_mm"] != fine["grid"]["origin_mm"]
            or instances[3]["origin_mm"] != receipt["runtime_geometry"]["detector"]["origin_mm"]
            or len({item["pa_path"] for item in instances}) != 4):
        raise ValueError("IP collision occupancy or fine-field source identity/pose differs")


def native_response_operator(binding: dict[str, Any], authority: dict[str, Any]) -> dict[str, Any]:
    """Project a fixed native operator, independent of P/S bias and source locators."""
    normalized = copy.deepcopy(binding)
    normalized["authority"] = authority
    values = authority["analyzer_electrode_voltages_v"]
    projection = _scalar_policy.native_binding_problem(normalized, {
        "analyzer_electrode_voltages_v": values, "stripe_biases_v": [values[10], values[12]],
        "prism_voltages_v": [values[15], values[16]]})
    levels = [binding, *binding["refinement_windows"]]
    identities = [(Path(x["manifest"]).resolve(), Path(x["sources"]["scalar_pa"]).resolve()) for x in levels]
    ancestry, solve_grids = [], []
    for level in levels:
        owner = Path(level["manifest"])
        plan = _read(Path(level["numerical_plan_path"]))
        visited_plans = set()
        while plan.get("refine_performed") is False:
            owner = Path(plan["source_solve_manifest"])
            source_plan = Path(plan["source_solve_plan_path"])
            if source_plan.resolve() in visited_plans:
                raise ValueError("native source solve ancestry contains a cycle")
            visited_plans.add(source_plan.resolve())
            verify_record("source_operator_plan", _record(owner, source_plan), base_dir=owner.parent)
            plan = _read(source_plan)
        if plan.get("full_solve_plan_path"):
            source_plan = Path(plan["full_solve_plan_path"])
            verify_record("full_operator_plan", _record(owner, source_plan), base_dir=owner.parent)
            plan = _read(source_plan)
        solve_grids.append({k: plan.get(k) for k in ("box_mm", "pitch_mm", "dimensions", "mirror_axes", "surface", "boundary_mode")})
    for level in levels[1:]:
        plan = _read(Path(level["numerical_plan_path"]))
        ancestry.append(identities.index((Path(plan["parent_manifest"]).resolve(), Path(plan["parent_pa"]).resolve())))
    return dict(projection=projection, geometry=binding["geometry"], boundary_parent_indices=ancestry,
                full_solve_grids=solve_grids)


@_within_record_lookup
def _load_native_response_metadata(path: Path, baseline: dict[str, Any]) -> dict[str, Any]:
    """Resolve the unique sealed pure-response math and operator, without PA access."""
    from msplatform.components.multi_reflection_tof.native_field_science import (
        PS_GROUPS, RESPONSE_NORMALIZATION_V, TE1_AXIS, _response_authority, _te1_basis_metadata,
    )
    from msplatform.components.multi_reflection_tof.voltage_authority import resolve_voltage_authority
    descriptor = _read(path)
    required = {"schema_version", "role", "parent", "refinement_windows", "instances",
                "fly_authorized", "response_basis", "source_authority_path", "source_binding_path"}
    if descriptor.get("accelerator_provider") == "ion_processor":
        required |= {"accelerator_provider", "assembly_scope", "replacement_assembly"}
    if "consumer_view" in descriptor:
        required.add("consumer_view")
    if "response_level_reuse" in descriptor:
        required.add("response_level_reuse")
    if descriptor.get("response_basis", {}).get("axis") == TE1_AXIS:
        required.add("direction_reference_path")
    if (set(descriptor) != required
            or descriptor.get("role") != "mrtof_native_static_field_response_basis"
            or descriptor.get("fly_authorized") is not False):
        raise ValueError("sealed native response requires explicit pure basis/no-Fly identity")
    # The first response window is generated by this descriptor's owner. The
    # parent can instead be an already-sealed pure response on mirror extension.
    owner = Path(descriptor["refinement_windows"][0]["manifest"])
    verify_record("response_basis", _record(owner, path), base_dir=owner.parent)
    meta = descriptor["response_basis"]
    if (meta.get("axis") not in set(PS_GROUPS) | {TE1_AXIS} or meta.get("normalization_v") != RESPONSE_NORMALIZATION_V
            or meta.get("axis") != TE1_AXIS and meta.get("physical_electrode_ids") != list(PS_GROUPS[meta["axis"]])):
        raise ValueError("native response axis/normalization differs")
    if meta["axis"] == TE1_AXIS:
        reference = Path(descriptor["direction_reference_path"])
        verify_record("TE1_reference", _record(owner, reference), base_dir=owner.parent)
        if meta != _te1_basis_metadata(reference):
            raise ValueError("native TE1 response differs from its frozen direction authority")
    documents = {}
    for key in ("source_authority_path", "source_binding_path"):
        value = Path(descriptor[key])
        verify_record(key, _record(owner, value), base_dir=owner.parent)
        documents[key] = _read(value)
    source_authority = documents["source_authority_path"]
    original = documents["source_binding_path"]["parent"]
    original_owner = Path(original["manifest"])
    original_authority = Path(original["voltage_authority_path"])
    verify_record("response_original_authority", _record(original_owner, original_authority),
                  base_dir=original_owner.parent)
    if _read(original_authority) != source_authority:
        raise ValueError("response source authority differs from its sealed original binding")
    values = baseline["authority"]["analyzer_electrode_voltages_v"]
    anchor = {axis: values[ids[0]-1] for axis, ids in PS_GROUPS.items()}
    normalized = resolve_voltage_authority(source_authority, anchor,
                                     mirror_voltages_v=baseline["authority"]["analyzer_electrode_voltages_v"][:5])
    if normalized != baseline["authority"]:
        raise ValueError("response fixed component/assembly authority differs")
    ordinary = {k: descriptor[k] for k in ("schema_version", "parent", "refinement_windows", "instances")}
    ordinary["role"] = "mrtof_native_static_field_binding"
    if "consumer_view" in descriptor:
        ordinary["consumer_view"] = descriptor["consumer_view"]
    if descriptor.get("accelerator_provider") == "ion_processor":
        ordinary.update({key: descriptor[key] for key in
                         ("accelerator_provider", "assembly_scope", "replacement_assembly")})
    if "response_level_reuse" in descriptor:
        ordinary["response_level_reuse"] = descriptor["response_level_reuse"]
    result = _load_native_binding(ordinary, pure_response=True)
    if (result["authority"] != _response_authority(source_authority, meta)
            or native_response_operator(result, baseline["authority"]) != native_response_operator(baseline, baseline["authority"])):
        raise ValueError("response pure excitation or geometry/grid/route/operator differs")
    result.update(response_basis=meta, source_authority=source_authority,
                  source_binding_path=descriptor["source_binding_path"], descriptor_path=str(path.resolve()))
    return result


@_within_record_lookup
def load_native_response_basis(path: Path, baseline: dict[str, Any]) -> dict[str, Any]:
    """Validate a live pure response, preserving its strict PA presence boundary."""
    result = _load_native_response_metadata(path, baseline)
    _require_native_payload_presence(result)
    return result


def _load_native_materialized(descriptor: dict[str, Any], path: Path) -> dict[str, Any]:
    """Verify composition lineage/receipts, then reuse the ordinary native loader."""
    from msplatform.components.multi_reflection_tof.native_field_science import compile_response_coefficients, TE1_AXIS
    metadata = descriptor["materialization"]
    ordinary = {k: v for k, v in descriptor.items() if k != "materialization"}
    result = _load_native_binding(ordinary)
    owner = Path(result["manifest"])
    sealed_path = owner.parent / "results/field_binding.json"
    sealed_record = _record(owner, sealed_path)
    verify_record("materialized_binding", sealed_record, base_dir=owner.parent)
    # Trial freezes this descriptor under its own run; only its locator changes.
    # Keep the composition owner's seal authoritative for both original and copy.
    if path.resolve() != sealed_path.resolve():
        verify_record("materialized_binding_copy",
                      dict(sealed_record, path=str(path.resolve())), base_dir=owner.parent)
    plan_path = Path(metadata["plan_path"])
    verify_record("composition_plan", _record(owner, plan_path), base_dir=owner.parent)
    plan = _read(plan_path)
    if plan.get("operation") != "compose" or plan.get("refine_performed") is not False:
        raise ValueError("native materialization must declare composition, not a new Refine")
    if metadata != plan.get("materialization"):
        raise ValueError("native materialization lineage differs from its frozen plan")
    base = _load_operator_ancestry(Path(metadata["base_binding"]), copy_owner=owner,
        frozen_copy=owner.parent / "inputs/combination_base_binding.json")
    bases = {axis: _load_operator_ancestry(Path(value), baseline=base)
             for axis, value in metadata["response_basis_paths"].items()}
    if any(value["response_basis"]["axis"] != axis for axis, value in bases.items()):
        raise ValueError("materialization response axis differs from its map")
    if (TE1_AXIS in bases) != ("target_mirror_voltages_v" in metadata):
        raise ValueError("materialization TE1 target mirror authority is missing or unexpected")
    expected = compile_response_coefficients(base["authority"], metadata["target_voltages_v"], list(bases),
        mirror_voltages_v=metadata.get("target_mirror_voltages_v"),
        te1_basis=(bases[TE1_AXIS]["response_basis"] if TE1_AXIS in bases else None))
    if (result["authority"] != expected["target_authority"]
            or native_response_operator(result, base["authority"]) != native_response_operator(base, base["authority"])):
        raise ValueError("materialization target or fixed native operator differs")
    outputs = [result, *result["refinement_windows"]]
    sources = [base, *base["refinement_windows"]]
    if len(plan["window_labels"])+1 != len(outputs):
        raise ValueError("materialization level count differs")
    for index, (output, source) in enumerate(zip(outputs, sources, strict=True)):
        label = (["parent", *plan["window_labels"]])[index]
        receipt_path = Path(metadata["receipts"][label])
        verify_record("composition_receipt", _record(owner, receipt_path), base_dir=owner.parent)
        receipt = _read(receipt_path)
        numerical_plan = _read(Path(output["numerical_plan_path"]))
        if (numerical_plan.get("refine_performed") is not False
                or Path(numerical_plan.get("materialization_receipt_path", "")).resolve() != receipt_path.resolve()):
            raise ValueError("native materialization numerical plan lacks its no-Refine receipt")
        responses = []
        for axis, basis in bases.items():
            level = [basis, *basis["refinement_windows"]][index]
            responses.append((str(Path(level["sources"]["scalar_pa"]).resolve()),
                              level["records"]["scalar_pa"]["bytes"], expected["coefficients"][axis]))
        if (receipt.get("status") != "PASS" or receipt.get("refine_performed") is not False
                or receipt.get("baseline_flags_preserved") is not True
                or receipt.get("nonzero_response_flags_verified") is not True
                or receipt.get("header", {}).get("nx") != output["grid"]["dimensions"][0]
                or receipt.get("header", {}).get("ny") != output["grid"]["dimensions"][1]
                or receipt.get("header", {}).get("nz") != output["grid"]["dimensions"][2]
                or [receipt.get("header", {}).get(key) for key in ("dx_mm", "dy_mm", "dz_mm")] != output["grid"]["pitch_mm"]
                or output["records"]["scalar_pa"]["bytes"] != math.prod(output["grid"]["dimensions"])*8+56
                or receipt.get("base") != {"path": source["sources"]["scalar_pa"], "bytes": source["records"]["scalar_pa"]["bytes"]}
                or receipt.get("output") != {"path": output["sources"]["scalar_pa"], "bytes": output["records"]["scalar_pa"]["bytes"]}
                or [(r["path"], r["bytes"], r["coefficient"]) for r in receipt["responses"]] != responses):
            raise ValueError("native composition receipt differs from actual source/output/coefficient")
        for key in ("bytes", "sha256"):
            if output["records"]["surface"][key] != source["records"]["surface"][key]:
                raise ValueError("native composition fractional geometry differs")
    result.update(representation="materialized_native_axis_responses", materialization=metadata,
                  refine_performed=False)
    return result


def _load_collision_overlay(binding: dict[str, Any], path: Path) -> dict[str, Any]:
    """Preserve the source operator seal and independently verify new occupancy."""
    required = {"schema_version", "role", "manifest", "source_binding", "source_binding_copy",
                "patch_plan_path", "patch_pa_path", "patch_surface_path"}
    if set(binding) != required or binding["schema_version"] != 1:
        raise ValueError("unsupported collision overlay binding")
    owner = Path(binding["manifest"]).resolve()
    sealed = _record(owner, owner.parent / "results/field_binding.json")
    verify_record("collision overlay descriptor", dict(sealed, path=str(path.resolve())))
    reference = binding["source_binding"]
    if not isinstance(reference, dict) or set(reference) != {"path", "bytes", "sha256", "manifest"}:
        raise ValueError("collision overlay requires an exact sealed source record and owner")
    source_owner, source_path = Path(reference["manifest"]), Path(reference["path"])
    if source_owner.resolve() == owner:
        raise ValueError("collision overlay source requires an independent owner")
    original = _record(source_owner, source_path)
    if any(reference[k] != original[k] for k in ("path", "bytes", "sha256")):
        raise ValueError("collision overlay source seal differs")
    verify_record("collision overlay original source", original, base_dir=source_owner.parent)
    frozen = Path(binding["source_binding_copy"])
    if frozen.resolve() != (owner.parent / "inputs/source_binding.json").resolve():
        raise ValueError("collision overlay frozen source must belong to its owner")
    frozen_record = _record(owner, frozen)
    if any(frozen_record[k] != original[k] for k in ("bytes", "sha256")):
        raise ValueError("collision overlay source copy changed bytes")
    verify_record("collision overlay source copy", frozen_record, base_dir=owner.parent)
    if _read(frozen).get("role") != "mrtof_native_static_field_binding":
        raise ValueError("collision overlays cannot be recursive or wrap response declarations")
    source = load_binding(frozen)
    if Path(source.get("descriptor_owner", source["manifest"])).resolve() != source_owner.resolve():
        raise ValueError("collision overlay source loader resolved a different descriptor owner")
    plan_path = Path(binding["patch_plan_path"])
    if plan_path.resolve() != (owner.parent / "inputs/analyzer_collision_patch_plan.json").resolve():
        raise ValueError("collision overlay plan belongs to another owner")
    verify_record("collision overlay plan", _record(owner, plan_path), base_dir=owner.parent)
    plan = _read(plan_path)
    geometry_path, contract_path = Path(plan["resolved_geometry"]), Path(plan["numerical_contract_path"])
    for label, item in (("geometry", geometry_path), ("numerics", contract_path)):
        verify_record("collision overlay "+label, _record(owner, item), base_dir=owner.parent)
    if _read(geometry_path) != source["geometry"]:
        raise ValueError("collision overlay changed continuous geometry")
    expected = collision_overlay_plan(source, {k: plan[k] for k in ("box_mm", "pitch_mm", "priority_probes")}, _read(contract_path))
    gem = expected.pop("gem")
    if {k: v for k, v in plan.items() if k not in {"resolved_geometry", "numerical_contract_path"}} != expected:
        raise ValueError("collision overlay plan differs from its source geometry/numerics")
    directory = owner.parent / "simion/analyzer_collision_patch"
    gem_path = directory / "analyzer_collision_patch.gem"
    verify_record("collision overlay GEM", _record(owner, gem_path), base_dir=owner.parent)
    if gem_path.read_text(encoding="utf-8") != gem:
        raise ValueError("collision overlay GEM changed the full analyzer CSG")
    pa_path, surface_path = Path(binding["patch_pa_path"]), Path(binding["patch_surface_path"])
    if (pa_path.resolve() != (directory / "analyzer_collision_patch.pa").resolve()
            or surface_path.resolve() != Path(str(pa_path.resolve())+"-surf")):
        raise ValueError("collision overlay PA and surface must belong to its owner")
    pa_record = _native_payload_record(owner, pa_path)
    surface_record = _native_payload_record(owner, surface_path)
    if pa_record["bytes"] != plan["pa_bytes"] or surface_record["bytes"] <= 0:
        raise ValueError("collision overlay declared PA/surface size differs")
    result = copy.deepcopy(source)
    result["instances"].append(dict(role="analyzer_collision_patch", manifest=str(owner),
        pa_path=str(pa_path.resolve()), origin_mm=plan["origin_mm"], record=pa_record))
    result.update(source_descriptor_path=str(frozen.resolve()), descriptor_owner=str(owner), descriptor_path=str(path.resolve()),
        collision_overlay=dict(schema_version=1, role="mrtof_analyzer_collision_overlay", patch_plan_path=str(plan_path.resolve()),
            **{k: plan[k] for k in ("box_mm", "pitch_mm", "dimensions", "symmetry", "priority_probes",
                                    "refine_performed", "fast_adjust_performed")}))
    return result


@_within_record_lookup
def load_binding(path: Path, *, _allow_responses: bool = True) -> dict[str, Any]:
    """Resolve frozen native metadata; actual PA consumption requires explicit validation.

    COMSOL and response declarations retain their existing strict payload boundary.
    """
    binding = _read(path)
    if binding.get("role") == "mrtof_native_collision_overlay_binding":
        return _load_collision_overlay(binding, path)
    if binding.get("role") == "mrtof_native_static_field_binding":
        if "materialization" in binding:
            return _load_native_materialized(binding, path)
        resolved = _load_native_binding(binding)
        if "local_domain_update" in binding:
            # The parent PA keeps its old owner. The new descriptor is published
            # by its independently validated fine-field owner.
            resolved.update(descriptor_owner=resolved["refinement_windows"][0]["manifest"],
                            descriptor_path=str(path.resolve()))
        return resolved
    if not _allow_responses and ("voltage_responses" in binding or "materialization_manifest" in binding):
        raise ValueError("nested voltage response bindings are forbidden")
    typed = "scalar_grid_format" in binding
    if typed:
        from msplatform.io.cartesian_scalar_grid import CARTESIAN_SCALAR_GRID_FORMAT

        if (type(binding.get("schema_version")) is not int or binding["schema_version"] != 2
                or binding["scalar_grid_format"] != CARTESIAN_SCALAR_GRID_FORMAT
                or {"voltage_responses", "materialization_manifest", "export_sources"} & binding.keys()):
            raise ValueError("typed corridor grid requires a version-two ordinary binding")
    if (binding.get("schema_version") not in (1, 2)
            or binding.get("role") != "mrtof_static_comsol_field_binding"
            or binding.get("schema_version") == 2 and not typed and "voltage_responses" not in binding):
        raise ValueError("unsupported static COMSOL field binding")
    if "materialization_manifest" in binding:
        return _load_materialized_response(binding)
    if "voltage_responses" in binding:
        if binding["schema_version"] == 2 and set(binding) != {
                "schema_version", "role", "baseline_binding", "voltage_responses", "target_ps_voltages_v"}:
            raise ValueError("version-two response declaration requires only the complete PS target format")
        source = binding.get("baseline_binding")
        if not isinstance(source, str) or not source:
            raise ValueError("voltage responses require an existing ordinary baseline_binding")
        resolved = load_binding(Path(source), _allow_responses=False)
        resolved.update({key: binding[key] for key in (
            "schema_version", "baseline_binding", "voltage_responses",
            "target_stripe_voltages_v", "target_ps_voltages_v") if key in binding})
        return _resolve_voltage_responses(resolved, path)
    export = _comsol_source.read_scalar_export(
        Path(binding["export_manifest"]), binding.get("export_sources"), record=_record, read=_read,
        scalar_grid_format=binding.get("scalar_grid_format"))
    authority, geometry, grid = (export[n] for n in ("authority", "geometry", "grid"))
    if "native_collision_binding" in binding:
        if "assembly_manifest" in binding or "collision_manifest" in binding:
            raise ValueError("native collision reference cannot mix legacy assembly locators")
        reference = binding["native_collision_binding"]
        if (not isinstance(reference, dict) or set(reference) != {"path", "manifest"}
                or any(not isinstance(value, str) or not value for value in reference.values())):
            raise ValueError("native collision reference requires path and manifest")
        source_path, owner = Path(reference["path"]), Path(reference["manifest"])
        verify_record("native_collision_binding", _record(owner, source_path), base_dir=owner.parent)
        if _read(source_path).get("role") != "mrtof_native_static_field_binding":
            raise ValueError("collision reference must be a sealed native binding")
        native = load_binding(source_path, _allow_responses=False)
        _require_native_payload_presence(native)
        if native["geometry"] != geometry or native["authority"] != authority:
            raise ValueError("native collision geometry or full voltage authority differs from COMSOL")
        binding.update(
            instances=copy.deepcopy(native["instances"]),
            collision_geometry=native["sources"]["geometry_authority"],
            collision_binding_kind="sealed_native_instances",
            native_collision_binding_path=str(source_path.resolve()),
            assembly_manifest=str(owner.resolve()),
            collision_manifest=native["instances"][1]["manifest"],
        )
    else:
        _load_legacy_collision_instances(binding)
    instances = binding["instances"]
    if _read(Path(binding["collision_geometry"])) != geometry:
        raise ValueError("collision geometry differs from COMSOL frozen physical model")
    if instances[2]["origin_mm"] != authority["assembly"]["accelerator_iob_origin_mm"]:
        raise ValueError("COMSOL and OA collision instance poses differ")
    detector_box = authority["assembly"]["detector"]["box"]
    if geometry["detector"]["box"] != detector_box:
        raise ValueError("frozen COMSOL and collision detector solids differ")
    oa = authority["assembly"]["accelerator_resolved_electrodes"]
    solids = [oa["grounded_enclosure"]["outer_box_mm"], oa["repeller"]["solid_box_mm"],
              *[e["frame_outer_box_mm"] for e in oa["grid_supports"]],
              *[e["outer_box_mm"] for e in oa["rings"]]]
    binding["accelerator_front_z_mm"] = min(b["z_min_mm"] for b in solids) + oa["local_to_pa_translation_mm"][2] + instances[2]["origin_mm"][2]
    binding.update(export,
                   ideal_sheet_projection=_scalar_policy.ideal_sheet_projection(authority["assembly"], grid))
    _load_scalar_refinement_windows(binding, authority, geometry)
    return binding


def _load_legacy_collision_instances(binding: dict[str, Any]) -> None:
    """Retain the original frozen assembly/collision asset route."""
    assembly_manifest = Path(binding["assembly_manifest"])
    assembly_root = assembly_manifest.parent
    pose_path = assembly_root / "results" / "resolved_iob_pose.json"
    gui_path = assembly_root / "results" / "gui_workbench_receipt.json"
    _record(assembly_manifest, pose_path)
    _record(assembly_manifest, gui_path)
    pose, gui = _read(pose_path), _read(gui_path)
    collision_manifest = Path(binding["collision_manifest"])
    collision_root = collision_manifest.parent
    collision_plan_path = collision_root / "inputs" / "plan.json"
    collision_geometry = collision_root / "inputs" / "candidate_resolved_geometry.json"
    collision_pa = collision_root / "inputs" / "new_p1_collision.pa0"
    _record(collision_manifest, collision_plan_path)
    _record(collision_manifest, collision_geometry)
    collision_plan = _read(collision_plan_path)
    dependencies = {i["role"]: i for i in gui["pa_dependencies"]}
    instances = []
    for role in ("global_fallback", "native_corridor", "accelerator", "detector"):
        if role == "native_corridor":
            record = _record(collision_manifest, collision_pa)
            instance = dict(role=role, pa_path=str(collision_pa), record=record,
                            manifest=str(collision_manifest), origin_mm=collision_plan["collision_mask"]["origin_mm"])
        else:
            dependency = dependencies[role]
            pa_path = Path(dependency["path"])
            if not pa_path.is_file() or pa_path.stat().st_size != int(dependency["bytes"]):
                raise ValueError(f"sealed assembly PA missing or size changed: {pa_path}")
            record = {"path": str(pa_path), "bytes": dependency["bytes"],
                      "sha256": dependency["source"].get("sha256"), "source": dependency["source"]}
            instance = dict(role=role, pa_path=str(pa_path), record=record, manifest=str(assembly_manifest),
                            origin_mm=pose["origins_mm"]["analyzer" if role == "global_fallback" else role])
        instances.append(instance)
    binding.update(instances=instances, collision_geometry=str(collision_geometry),
                   assembly_pose_path=str(pose_path), assembly_receipt_path=str(gui_path))


def _load_scalar_refinement_windows(binding: dict[str, Any], authority: dict, geometry: dict) -> None:
    if "refinement_windows" in binding:
        windows = binding["refinement_windows"]
        if not isinstance(windows, list):
            raise ValueError("refinement_windows must be an ordered list")
        resolved, names = [], set()
        for window in windows:
            if (not isinstance(window, dict) or not {"name", "export_manifest", "active_box_mm"} <= set(window)
                    or set(window) - {"name", "export_manifest", "active_box_mm", "export_sources"}):
                raise ValueError("refinement window requires name/export_manifest/active_box_mm and optional export_sources")
            name = window["name"]
            if not isinstance(name, str) or not name.strip() or name in names:
                raise ValueError("refinement window names must be nonempty and unique")
            if not isinstance(window["export_manifest"], str) or not window["export_manifest"]:
                raise ValueError("refinement window requires an export_manifest path")
            local = _comsol_source.read_scalar_export(
                Path(window["export_manifest"]), window.get("export_sources"), record=_record, read=_read,
                scalar_grid_format=binding.get("scalar_grid_format"))
            if local["authority"] != authority or local["geometry"] != geometry:
                raise ValueError(f"refinement window {name} voltage authority or geometry differs from base")
            active_box = validate_active_box_mm(window["active_box_mm"], local["grid"])
            resolved.append(dict(name=name, export_manifest=window["export_manifest"],
                                 active_box_mm=active_box, sources=local["sources"], records=local["records"],
                                 grid=local["grid"], ideal_sheet_projection=_scalar_policy.ideal_sheet_projection(
                                     authority["assembly"], local["grid"]),
                                 **{key: local[key] for key in ("scalar_grid_format", "scalar_grid_role", "mask_sha256")
                                    if key in local}))
            names.add(name)
        binding["refinement_windows"] = resolved


def _parameterized_static_plan(binding: Mapping[str, Any], manifest: Path,
                               records: Mapping[str, Any], diagnostic: dict[str, Any] | None, *, record: Callable[[Path, Path], dict[str, Any]], compile_request: Callable) -> tuple[dict[str, Any], dict[str, Any]]:
    """Separate the saved mesh origin from a real parameterized solve; no equivalence claim."""
    from msplatform.components.multi_reflection_tof.operating_authority import load_object as _load_object, finite as _finite
    from msplatform.components.multi_reflection_tof.voltage_authority import PS_GROUPS, resolve_voltage_authority
    def read_sealed(owner: Path, path: Path) -> dict[str, Any]:
        record(owner, path)
        return _load_object(path)

    export_manifest = Path(records["source_export_manifest"]["path"])
    source_manifest = Path(records["parameter_source_manifest"]["path"])
    read_sealed(manifest, export_manifest)
    read_sealed(manifest, source_manifest)
    export = read_sealed(export_manifest, export_manifest.parent / "inputs" / "diagnostic_plan.json")
    solve = read_sealed(source_manifest, source_manifest.parent / "inputs" / "diagnostic_plan.json")
    result = read_sealed(source_manifest, source_manifest.parent / "results" / "result.json")
    authority = read_sealed(source_manifest, source_manifest.parent / "inputs" / "frozen_input.json")
    geometry = read_sealed(source_manifest, source_manifest.parent / "inputs" / "resolved_geometry.json")
    parameter = read_sealed(source_manifest, source_manifest.parent / "results" / "parameter_readback.json")
    solved = read_sealed(source_manifest, source_manifest.parent / "results" / "solved_parameter_readback.json")
    changed_ids = solve["parameter"]["electrode_ids"]
    if "qualification_candidate" in solve:
        source = read_sealed(source_manifest, source_manifest.parent / "inputs" / "source_authority.json")
        candidate = read_sealed(source_manifest, source_manifest.parent / "inputs" / "candidate_affine_binding.json")
        try:
            target = resolve_voltage_authority(source, candidate["target_ps_voltages_v"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ModelContractError("parameterized field lacks its declared PS target") from exc
        changed_ids = [i for i, (old, new) in enumerate(zip(
            source["analyzer_electrode_voltages_v"], target["analyzer_electrode_voltages_v"], strict=True), 1) if old != new]
        if (target != authority or solve["parameter"]["electrode_ids"] not in [list(ids) for ids in PS_GROUPS.values()]
                or not set(solve["parameter"]["electrode_ids"]) <= set(changed_ids)):
            raise ModelContractError("parameterized field differs from declared full PS authority")
    if (Path(export["source_run"]).resolve() != source_manifest.parent.resolve()
            or not result.get("field_solved") or result.get("status") != "success"
            or authority != binding["authority"] or geometry != binding["geometry"]
            or len(authority["analyzer_electrode_voltages_v"]) != 20
            or parameter.get("actual_voltages_v") != authority["analyzer_electrode_voltages_v"]
            or not parameter.get("parametric_active") or parameter.get("unit") != "V"
            or parameter.get("name") != solve["parameter"]["name"]
            or export.get("parameter_name") != parameter.get("name")
            or export.get("parameter_voltage_v") != solved.get("values_v")
            or parameter.get("changed_physical_ids") != changed_ids
            or solved.get("names") != [parameter["name"]]
            or solved.get("solnum") != export.get("solnum") or export.get("solnum") != 1
            or solved.get("values_v") != authority["analyzer_electrode_voltages_v"][solve["parameter"]["electrode_ids"][0]-1]
            or solve.get("potential_order") != "2"):
        raise ModelContractError("parameterized field actual source/geometry/voltages/solution differs")
    for key in ("active_mesh_tag", "solution_tag", "dataset_tag"):
        if export[key] != solve[key] or (key in binding["grid"] and export[key] != binding["grid"][key]):
            raise ModelContractError("parameterized field mesh/dataset differs from export")
    before = read_sealed(source_manifest, source_manifest.parent / "results" / "solver_before.json")
    after = read_sealed(source_manifest, source_manifest.parent / "results" / "solver_after.json")
    before_solver = _comsol_source.static_solver_numerics(before)
    solver = _comsol_source.static_solver_numerics(after)
    expected_solver = dict(before_solver)
    if "strict_stopping" in solve:
        stopping = solve["strict_stopping"]
        tolerance = _finite(stopping["study_stol"], "declared strict Study tolerance")
        if (tolerance <= 0 or tolerance > _finite(before_solver["study_stol"], "source Study tolerance")
                or tolerance > _finite(before_solver["stationary_stol"], "source Stationary tolerance")
                or not before_solver["study_usestol"] or before_solver["stationary_control"] != "stat"
                or stopping.get("study_usestol_unchanged") is not True
                or stopping.get("stationary_control_unchanged") != "stat"
                or stopping.get("stationary_stol_not_explicitly_set") is not True
                or solver["stationary_stol"] not in (before_solver["stationary_stol"], tolerance)):
            raise ModelContractError("parameterized field changed undeclared stopping controls")
        expected_solver.update(study_stol=tolerance, stationary_stol=solver["stationary_stol"])
    if solver != expected_solver or solver["active_mesh_tag"] != result["active_mesh_tag"]:
        raise ModelContractError("parameterized field changed actual solver/mesh")
    grid_request = read_sealed(export_manifest, export_manifest.parent / "inputs" / "grid_authority.json")
    plan = compile_request(grid_request)
    if (Path(solve["source_mph"]).resolve() != Path(plan["source_mph_record"]["path"]).resolve()
            or int(result["tetrahedra"]) != plan["expected_tetrahedra"]):
        raise ModelContractError("parameterized field saved mesh origin differs")
    # The grid request identifies the saved mesh, not this solve's voltage
    # target. Use the actual full authority verified above for consumption.
    plan = {**plan, "voltage_authority": copy.deepcopy(authority)}
    model_record = record(source_manifest, Path(export["source_mph"]))
    if diagnostic is not None:
        native_log = source_manifest.parent / "logs" / "native.log"
        native_log_record = record(source_manifest, native_log)
        dof = re.findall(r"Number of degrees of freedom solved for:\s*(\d+)",
                         native_log.read_text(encoding="utf-8-sig", errors="replace")) if native_log.is_file() else []
        diagnostic.update(parameter_source_manifest=str(source_manifest), source_export_manifest=str(export_manifest),
                          actual_model_record=model_record, parameter_readback=parameter, solved_parameter_readback=solved,
                          actual_solver_numerics=solver,
                          native_log_record=native_log_record, native_dof_counts=list(dict.fromkeys(map(int, dof))),
                          qualification="engineering_exploration__parameterized_literal_operator_equivalence_not_established")
    return plan, solver


def _strict_saved_static_plan(binding: Mapping[str, Any], manifest: Path,
                              records: Mapping[str, Any], diagnostic: dict[str, Any] | None, *, record: Callable[[Path, Path], dict[str, Any]], compile_request: Callable) -> tuple[dict[str, Any], dict[str, Any]]:
    """Consume an honestly sealed saved-field rerun; stopping changes are not mesh origins."""
    from msplatform.components.multi_reflection_tof.operating_authority import load_object as _load_object, finite as _finite
    from msplatform.components.multi_reflection_tof.voltage_authority import PS_GROUPS
    def read(owner: Path, path: Path) -> dict[str, Any]:
        record(owner, path)
        return _load_object(path)

    export_manifest = Path(records["source_export_manifest"]["path"])
    source_manifest = Path(records["source_model_manifest"]["path"])
    read(manifest, export_manifest)
    read(manifest, source_manifest)
    export = read(export_manifest, export_manifest.parent / "inputs" / "diagnostic_plan.json")
    if export.get("role") != "once_only_read_only_strict_s2_scalar_export":
        raise ModelContractError("strict saved field export role differs")
    source = source_manifest.parent
    solve = read(source_manifest, source / "inputs" / "diagnostic_plan.json")
    result = read(source_manifest, source / "results" / "result.json")
    roles = [item for item in solve["source_runs"] if item["role"] == "s2"]
    if len(roles) != 1:
        raise ModelContractError("strict saved field requires one original S2 source")
    original = roles[0]
    authority = read(source_manifest, Path(original["frozen_input"]))
    geometry = read(source_manifest, Path(original["resolved_geometry"]))
    solved = read(source_manifest, source / "results" / "authority_after.json")
    before = _comsol_source.static_solver_numerics(read(source_manifest, source / "results" / "solver_before.json"))
    solver = _comsol_source.static_solver_numerics(read(source_manifest, source / "results" / "solver_after.json"))
    stopping = {"study_stol", "stationary_stol"}
    tolerance = _finite(solve["strict_study_stol"], "strict Study tolerance")
    if (tolerance <= 0 or any(solver.get(key) != tolerance for key in stopping)
            or any(tolerance > _finite(before[key], key) for key in stopping)
            or {k: v for k, v in before.items() if k not in stopping}
            != {k: v for k, v in solver.items() if k not in stopping}):
        raise ModelContractError("strict saved field changed undeclared solver controls")
    values = authority["analyzer_electrode_voltages_v"]
    if (Path(export["source_run"]).resolve() != source.resolve()
            or not result.get("field_solved") or result.get("status") != "success"
            or authority != binding["authority"] or geometry != binding["geometry"]
            or len(values) != 20 or solved.get("voltages_v") != values
            or solved.get("parameter_names") != [export["parameter_name"]]
            or solved.get("parameter_values_v") != export["parameter_voltage_v"]
            or original["parameter_name"] != export["parameter_name"]
            or original["parameter_value_v"] != export["parameter_voltage_v"]
            or original["expected_voltages_v"] != values
            or solved.get("solnum") != export["solnum"] or export["solnum"] != 1
            or solve["solution_number"] != export["solnum"] or solve.get("potential_order") != "2"):
        raise ModelContractError("strict saved field source/voltages/solution differs")
    for key, actual in (("active_mesh_tag", result["active_mesh_tag"]),
                        ("solution_tag", solved["solution"]), ("dataset_tag", solved["dataset"])):
        if (export[key] != actual or (key != "active_mesh_tag" and solve[key] != actual)
                or (key in binding["grid"] and binding["grid"][key] != actual)):
            raise ModelContractError("strict saved field mesh/dataset differs")
    old_manifest = Path(original["manifest"])
    read(source_manifest, old_manifest)
    original_run = Path(original["mph"]).parent.parent
    origin = read(old_manifest, original_run / "inputs" / "diagnostic_plan.json")
    plan = compile_request(read(export_manifest, export_manifest.parent / "inputs" / "grid_authority.json"))
    if (Path(origin["source_mph"]).resolve() != Path(plan["source_mph_record"]["path"]).resolve()
            or origin.get("potential_order") != "2"
            or origin.get("parameter", {}).get("name") != original["parameter_name"]
            or origin.get("parameter", {}).get("electrode_ids") != list(PS_GROUPS["s2"])
            or int(result["tetrahedra"]) != plan["expected_tetrahedra"]
            or solver["active_mesh_tag"] != result["active_mesh_tag"]):
        raise ModelContractError("strict saved field mesh origin differs")
    expected_model = source / "comsol" / solve["strict_mph_name"]
    if Path(export["source_mph"]).resolve() != expected_model.resolve():
        raise ModelContractError("strict saved field model differs from solved output")
    model_record = record(source_manifest, expected_model)
    if diagnostic is not None:
        diagnostic.update(source_model_manifest=str(source_manifest), source_export_manifest=str(export_manifest),
                          actual_model_record=model_record, solved_voltage_readback=solved,
                          actual_solver_numerics=solver, solver_before=before,
                          qualification="engineering_exploration__strict_saved_rerun_not_full_field_qualification")
    return plan, solver


def scalar_binding_problem(binding: Mapping[str, Any], materialization: Mapping[str, Any],
                            binding_path: str, source_diagnostic: dict[str, Any] | None = None, *,
                            record: Callable[[Path, Path], dict[str, Any]], compile_request: Callable) -> dict[str, Any]:
    """Bind sealed COMSOL solver evidence to the admitted MR field family."""
    from msplatform.components.multi_reflection_tof.operating_authority import load_object as _load_object
    from msplatform.components.multi_reflection_tof.voltage_authority import PS_GROUPS
    from msplatform.io.manifest_records import named_manifest_record
    manifest = Path(binding["export_manifest"])
    records = _load_object(manifest)["inputs"]
    parameterized = {"source_export_manifest", "parameter_source_manifest"} <= set(records)
    strict_saved = {"source_export_manifest", "source_model_manifest"} <= set(records)
    plans = [r for r in records.values() if Path(r["path"]).name in ("plan.json", "diagnostic_plan.json")]
    if not parameterized and not strict_saved and len(plans) != 1:
        raise ModelContractError("static field must bind exactly one sealed export plan")
    if strict_saved:
        plan, solver = _strict_saved_static_plan(binding, manifest, records, source_diagnostic, record=record, compile_request=compile_request)
        export_plan = None
    elif parameterized:
        plan, solver = _parameterized_static_plan(binding, manifest, records, source_diagnostic, record=record, compile_request=compile_request)
        export_plan = None
    else:
        plan_path = Path(plans[0]["path"])
        record(manifest, plan_path)
        export_plan = _load_object(plan_path)
    provider = export_plan is not None and export_plan.get("role") == "mrtof_same_mesh_field_provider_request"
    if provider:
        request = export_plan
        solver_path = plan_path.with_name("solver_before.json")
        after_path = plan_path.with_name("solver_after.json")
        record(manifest, solver_path)
        record(manifest, after_path)
        solver = _comsol_source.static_solver_numerics(_load_object(solver_path))
        if solver != _comsol_source.static_solver_numerics(_load_object(after_path)):
            raise ModelContractError("candidate solve changed sealed solver numerics")
    elif not parameterized and not strict_saved:
        # A read-only request to the existing compiler, not a provider run/identity.
        request = {key: export_plan[key] for key in (
            "artifact_retention", "resource_threshold_action", "solve_memory_bytes", "solve_seconds", "artifact_budget_bytes")}
        request.update(schema_version=1, role="mrtof_same_mesh_field_provider_request",
                       source_binding_path=binding_path,
                       source_field_manifest=str(Path(export_plan["source_model_summary"]).with_name("run_manifest.json")),
                       candidate_voltages_v=dict(zip(PS_GROUPS, [*materialization["stripe_biases_v"], *materialization["prism_voltages_v"]], strict=True)))
        source_manifest = Path(request["source_field_manifest"])
        source_records = _load_object(source_manifest)["outputs"]
        solver_path = Path(named_manifest_record(source_records, "solver_configured.json", "source solver readback",
                                                error_type=ModelContractError)["path"])
        record(source_manifest, solver_path)
        solver = _comsol_source.static_solver_numerics(_load_object(solver_path))
    if not parameterized and not strict_saved:
        plan = compile_request(request)
    return _scalar_policy.scalar_binding_problem_from_admitted_sources(binding, materialization, plan, solver)


def _resolve_voltage_responses(binding: dict[str, Any], path: Path) -> dict[str, Any]:
    """Resolve PS increments at their declared origins without relabeling saved fields."""
    from msplatform.applications.mr_corridor_field import compile_request
    from msplatform.components.multi_reflection_tof.voltage_authority import (
        PS_GROUPS, resolve_voltage_authority,
    )
    responses = binding["voltage_responses"]
    legacy = binding.get("schema_version", 1) == 1
    if legacy and (not isinstance(binding.get("target_stripe_voltages_v"), list)
                   or len(binding["target_stripe_voltages_v"]) != 2):
        raise ValueError("sealed S response requires two target Stripe voltages")
    target = (dict(zip(("s1", "s2"), binding.get("target_stripe_voltages_v", [])))
              if legacy else binding.get("target_ps_voltages_v"))
    if (not isinstance(responses, dict) or not responses or not set(responses) <= set(PS_GROUPS)
            or legacy and set(responses) != {"s1", "s2"}
            or any(not isinstance(spec, dict) or set(spec) not in ({"binding"}, {"binding", "baseline_binding"})
                   or any(not isinstance(value, str) or not value for value in spec.values())
                   for spec in responses.values())
            or not isinstance(target, dict) or set(target) != ({"s1", "s2"} if legacy else set(PS_GROUPS))
            or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in target.values())):
        raise ValueError("PS responses require named binding paths and complete finite target voltages")
    base = {k: v for k, v in binding.items() if k not in (
        "baseline_binding", "voltage_responses", "target_stripe_voltages_v", "target_ps_voltages_v")}
    authority = base["authority"]
    anchor = {name: float(authority["analyzer_electrode_voltages_v"][ids[0]-1])
              for name, ids in PS_GROUPS.items()}
    target = {**anchor, **target}
    if any(target[name] != anchor[name] for name in PS_GROUPS if name not in responses):
        raise ValueError("target changes a PS axis without a declared response")
    def family(component: dict[str, Any], source: str) -> dict[str, Any]:
        values = component["authority"]["analyzer_electrode_voltages_v"]
        return scalar_binding_problem(component, {
            "stripe_biases_v": [values[10], values[12]],
            "prism_voltages_v": [values[15], values[16]],
            "analyzer_electrode_voltages_v": values,
        }, source, record=_record, compile_request=compile_request)
    common = family(base, binding["baseline_binding"])
    def check_component(component: dict[str, Any], source: str) -> None:
        # Other PS voltages may differ at an old origin, but no fixed input may.
        if resolve_voltage_authority(component["authority"], anchor) != authority:
            raise ValueError("response fixed voltages/assembly differ from target baseline")
        if (component["geometry"] != base["geometry"]
                or _scalar_policy._response_scientific_family(family(component, source)) != _scalar_policy._response_scientific_family(common)):
            raise ValueError("response geometry/mesh/dataset/solver/boundary family differs")
        levels = [base, *base.get("refinement_windows", [])]
        candidates = [component, *component.get("refinement_windows", [])]
        if len(levels) != len(candidates):
            raise ValueError("response window count differs")
        for level, candidate in zip(levels, candidates, strict=True):
            if not isinstance(level["records"]["valid_pa"].get("sha256"), str) or not level["records"]["valid_pa"]["sha256"]:
                raise ValueError("response valid mask lacks a sealed identity")
            if (any(level.get(k) != candidate.get(k) for k in ("name", "active_box_mm", "ideal_sheet_projection"))
                    or any(level["grid"][k] != candidate["grid"][k] for k in ("origin_mm", "pitch_mm", "dimensions"))
                    or any(level["records"]["valid_pa"][k] != candidate["records"]["valid_pa"][k]
                           for k in ("bytes", "sha256"))):
                raise ValueError("response grid/window/sheet/valid-mask identity differs")

    base_path = binding["baseline_binding"]
    cache = {Path(base_path).resolve(): base}
    accumulated = {}

    def add_term(source: str, component: dict[str, Any], weight: float, *, subtract: bool = False) -> None:
        key = Path(source).resolve()
        entry = accumulated.setdefault(key, dict(
            binding_path=source, binding=component, positive=[], negative=[]))
        entry["negative" if subtract else "positive"].append(weight)

    def component_at(source: str) -> dict[str, Any]:
        key = Path(source).resolve()
        if key not in cache:
            component = load_binding(Path(source), _allow_responses=False)
            check_component(component, source)
            cache[key] = component
        return cache[key]

    add_term(base_path, base, 1.)
    for name in (axis for axis in PS_GROUPS if axis in responses):
        spec = responses[name]
        source = spec["binding"]
        origin_path = spec.get("baseline_binding", base_path)
        origin = component_at(origin_path)
        component = component_at(source)
        origin_anchor = {axis: float(origin["authority"]["analyzer_electrode_voltages_v"][ids[0]-1])
                         for axis, ids in PS_GROUPS.items()}
        probe = {**origin_anchor, name: float(component["authority"]["analyzer_electrode_voltages_v"][PS_GROUPS[name][0]-1])}
        step = probe[name] - origin_anchor[name]
        if step == 0 or component["authority"] != resolve_voltage_authority(origin["authority"], probe):
            raise ValueError("response must change exactly its named PS axis; fixed voltages/assembly differ")
        weight = (float(target[name]) - anchor[name]) / step
        if not math.isfinite(weight):
            raise ValueError("response coefficient is nonfinite")
        add_term(source, component, weight)
        add_term(origin_path, origin, weight, subtract=True)
    same_anchor = all(Path(spec.get("baseline_binding", base_path)).resolve() == Path(base_path).resolve()
                      for spec in responses.values())
    terms = []
    zero_terms = []
    for entry in accumulated.values():
        coefficient = sum(entry["positive"]) - sum(entry["negative"])
        if not math.isfinite(coefficient):
            raise ValueError("response coefficient is nonfinite")
        term = dict(binding_path=entry["binding_path"], coefficient=coefficient, binding=entry["binding"])
        if coefficient != 0 or same_anchor:
            terms.append(term)
        else:
            zero_terms.append(term)
    # Keep the existing two-to-five-term consumer contract even at a zero increment.
    # This validated zero source is skipped by the adapter, not an extra field query.
    if len(terms) == 1:
        terms.append(zero_terms[0])
    if len(terms) > 5:
        raise ValueError("response requires more than five nonzero consumer terms")
    binding["response_terms"] = terms
    # Diagnostic amplification factor only; not an error bound or acceptance gate.
    binding["response_weight_l1_norm"] = sum(abs(term["coefficient"]) for term in binding["response_terms"])
    binding["response_family"] = common
    binding["authority"] = resolve_voltage_authority(authority, target)
    binding["representation"] = ("exploratory_affine_s_responses" if legacy
                                 else "exploratory_affine_ps_responses")
    binding["gui_field_queries_equivalent"] = False
    return binding


def validate_response_candidate(binding: dict[str, Any], request: dict[str, Any]) -> None:
    """Bind an exploratory response to this provider's full authority and field family.

    Reuses sealed records; geometry is compared as parsed content, not JSON formatting.
    No PA payload is scanned or hashed. Raises ValueError for an incompatible basis.
    """
    from msplatform.applications.mr_corridor_field import compile_request
    from msplatform.applications.mr_field_authority import derive_reference_field_authority

    source_path = request["source_binding_path"]
    source = load_binding(Path(source_path), _allow_responses=False)
    authority, _ = derive_reference_field_authority(request, source["authority"])
    if binding.get("representation") not in {
            "exploratory_affine_s_responses", "exploratory_affine_ps_responses",
            "exploratory_materialized_affine_s_responses", "exploratory_materialized_affine_ps_responses"}:
        raise ValueError("candidate must consume the declared exploratory S response basis")
    if binding["authority"] != authority:
        raise ValueError("response differs from complete candidate voltage/assembly authority")
    values = source["authority"]["analyzer_electrode_voltages_v"]
    expected = scalar_binding_problem(source, {
        "stripe_biases_v": [values[10], values[12]],
        "prism_voltages_v": [values[15], values[16]],
        "analyzer_electrode_voltages_v": values,
    }, source_path, record=_record, compile_request=compile_request)
    # Original SHA remains sealed artifact identity, not semantic geometry identity.
    if (binding["geometry"] != source["geometry"]
            or _scalar_policy._response_scientific_family(binding["response_family"]) != _scalar_policy._response_scientific_family(expected)):
        raise ValueError("declared response scientific field family differs from provider source")

    def support(level: dict[str, Any]) -> tuple[Any, ...]:
        return (level.get("name"), level.get("active_box_mm"), level.get("ideal_sheet_projection"),
                tuple(level["grid"][k] for k in ("origin_mm", "pitch_mm", "dimensions")),
                tuple(level["records"]["valid_pa"][k] for k in ("bytes", "sha256")))

    actual_levels = [binding, *binding.get("refinement_windows", [])]
    expected_levels = [source, *source.get("refinement_windows", [])]
    if [support(level) for level in actual_levels] != [support(level) for level in expected_levels]:
        raise ValueError("declared response ordered support/window/mask differs from provider source")


def _load_materialized_response(descriptor: dict[str, Any]) -> dict[str, Any]:
    from msplatform.adapters.simion.pa_identity import canonical_operating_pa_identity
    source = Path(descriptor["response_binding"])
    original = _read(source)
    if "materialization_manifest" in original:
        raise ValueError("nested materialized response bindings are forbidden")
    binding = load_binding(source)
    manifest = Path(descriptor["materialization_manifest"])
    plan_path = manifest.parent / "inputs/composition_plan.json"
    plan_record = _record(manifest, plan_path)
    verify_record("composition_plan", plan_record, base_dir=manifest.parent)
    plan = _read(plan_path)
    sealed_identity = canonical_operating_pa_identity(plan.get("operating_pa_identity"))
    commands = plan.get("commands")
    if not isinstance(commands, list) or not commands:
        raise ValueError("sealed composition commands must be a nonempty list")
    generator_paths = []
    for command in commands:
        argv = command.get("argv") if isinstance(command, dict) else None
        if (not isinstance(argv, list) or len(argv) < 3
                or any(not isinstance(value, str) for value in argv)
                or not argv[0].strip()):
            raise ValueError("sealed composition command argv is invalid")
        generator_paths.append(argv[0])
    if any(path != generator_paths[0] for path in generator_paths):
        raise ValueError("sealed composition generator locations differ")
    # The verified plan binds the original generator location and SHA. Reading
    # a completed product does not require opening old or current build tools.
    expected = _transport._compile_composition_plan(
        binding, source, Path(plan["output_directory"]), composer_path=generator_paths[0],
        implementation_sha256=sealed_identity["synthesis"]["implementation_sha256"],
        _checking_sealed_outputs=True,
    )
    for key in ("schema_version", "role", "response_binding", "source_identity",
                "authority", "response_weight_l1_norm", "qualification"):
        if plan.get(key) != expected[key]:
            raise ValueError(f"sealed composition plan source or identity differs: {key}")
    if sealed_identity != expected["operating_pa_identity"]:
        raise ValueError("sealed composition scientific operating identity differs")
    if len(plan.get("commands", [])) != len(expected["commands"]):
        raise ValueError("sealed composition level count differs")
    result = copy.deepcopy(binding)
    levels = [result, *result.get("refinement_windows", [])]
    for level, actual, wanted in zip(levels, plan["commands"], expected["commands"], strict=True):
        output = Path(plan["output_directory"]) / wanted["output_name"]
        if not output.resolve().is_relative_to(manifest.parent.resolve()):
            raise ValueError("composition output must belong to its successful run")
        if any(actual.get(key) != wanted[key] for key in ("name", "output_name", "expected_bytes", "support")):
            raise ValueError("sealed composition output metadata differs")
        argv = list(wanted["argv"]); argv[2] = str(output.resolve())
        if actual.get("argv") != argv:
            raise ValueError("sealed composer command differs")
        record = _record(manifest, output)
        if record["bytes"] != wanted["expected_bytes"]:
            raise ValueError("composition output byte size differs from its scalar grid")
        level["sources"]["scalar_pa"] = str(output.resolve())
        level["records"]["scalar_pa"] = record
    result["composition_sources"] = [{"binding_path": term["binding_path"], "coefficient": term["coefficient"]}
                                     for term in result.pop("response_terms")]
    result.update(materialization_manifest=str(manifest.resolve()),
                  materialization_synthesis=sealed_identity["synthesis"],
                  representation=("exploratory_materialized_affine_ps_responses"
                                  if binding["representation"] == "exploratory_affine_ps_responses"
                                  else "exploratory_materialized_affine_s_responses"),
                  gui_field_queries_equivalent=False)
    return result


def collision_overlay_plan(source: dict[str, Any], update: dict[str, Any], contract: dict[str, Any]) -> dict[str, Any]:
    """Admit overlay takeover/probes before compiling the exact same-CSG native input."""
    from msplatform.adapters.simion.mr_geometry import build_collision_overlay_plan
    domain = _scalar_policy.collision_overlay_domain(source, update, contract)
    return build_collision_overlay_plan(source, domain)


def verify_collision_overlay_support(source: dict[str, Any], plan: dict[str, Any]) -> None:
    """Check real carrier headers lazily inside the caller's existing read guards."""
    from msplatform.adapters.simion.collision_pa import collision_carrier_bounds
    carrier_bounds = {}
    _scalar_policy.verify_collision_overlay_support(source, plan,
        bounds=lambda instance: collision_carrier_bounds(instance, carrier_bounds=carrier_bounds))



def workpoint_field_problem(materialization: Mapping[str, Any], source_diagnostic: dict[str, Any] | None = None,
                          *, trial_manifest: Mapping[str, Any] | None = None) -> dict[str, Any] | None:
    """Bind independently sealed candidate fields to one saved-mesh/numerics family."""
    from msplatform.applications.mr_corridor_field import compile_request as compile_corridor_request

    field = materialization.get("field_binding")
    if not isinstance(field, Mapping) or field.get("mode") not in (
            "comsol_static_scalar_v", "native_static_pa"):
        return None
    binding = (read_sealed_native_trial_binding(field, trial_manifest, materialization)
               if field["mode"] == "native_static_pa" and trial_manifest is not None
               else load_binding(Path(field["path"])))
    if field["mode"] == "native_static_pa" and trial_manifest is not None and source_diagnostic is not None:
        source_diagnostic.update(scope="sealed_native_trial_metadata__not_payload_availability",
                                 binding_record=trial_manifest["inputs"]["static_field_binding"])
    if field["mode"] == "native_static_pa":
        problem = native_workpoint_field_problem(binding, materialization, canonical_consumer_layout=True)
        if source_diagnostic is not None:
            source_diagnostic["consumed_ps_voltages_v"] = [
                binding["authority"]["analyzer_electrode_voltages_v"][ids[0]-1]
                for ids in PS_GROUPS.values()]
        if binding.get("consumer_view") and source_diagnostic is not None:
            source_diagnostic.update(consumer_view=binding["consumer_view"],
                stored_layout=[dict(grid=level["grid"], active_box_mm=level.get("active_box_mm"))
                               for level in (binding, *binding["refinement_windows"])])
    elif binding.get("representation") in (
        "exploratory_affine_s_responses", "exploratory_affine_ps_responses",
        "exploratory_materialized_affine_s_responses", "exploratory_materialized_affine_ps_responses",
    ):
        expected = binding["authority"]["analyzer_electrode_voltages_v"]
        if materialization["analyzer_electrode_voltages_v"] != expected:
            raise ModelContractError("combined field voltages differ from materialization")
        requested = [*materialization["stripe_biases_v"], *materialization["prism_voltages_v"]]
        if any(any(float(expected[i-1]) != float(value) for i in ids)
               for value, ids in zip(requested, PS_GROUPS.values(), strict=True)):
            raise ModelContractError("combined field P/S voltages differ from materialization")
        # Consumption representation and source terms stay in the materialization;
        # the frozen scientific problem is the same validated static field family.
        problem = dict(binding["response_family"])
    else:
        problem = scalar_binding_problem(binding, materialization, field["path"], source_diagnostic,
                                         record=_record, compile_request=compile_corridor_request)
    # The binding/projection verifies each sealed geometry file. Compare its
    # scientific content here, not the exporter/provider JSON serialization;
    # original byte identities remain in the binding/materialization records.
    geometry = json.dumps(binding["geometry"], sort_keys=True, separators=(",", ":"), allow_nan=False)
    problem["geometry_sha256"] = hashlib.sha256(geometry.encode("utf-8")).hexdigest()
    return problem


def read_sealed_native_trial_binding(field: Mapping[str, Any], manifest: Mapping[str, Any],
                                 materialization: Mapping[str, Any]) -> dict[str, Any]:
    """Read sealed flight metadata without reopening its historical PA payloads.

    This is a historical analysis projection, not permission for a new flight;
    live load_binding continues to require all payloads.
    """
    record = manifest.get("inputs", {}).get("static_field_binding")
    if not isinstance(record, Mapping) or Path(record["path"]).resolve() != Path(field["path"]).resolve():
        raise ModelContractError("trial lacks its bound static field descriptor")
    verify_record("static_field_binding", record, base_dir=Path(field["path"]).parent)
    descriptor = _load_object(Path(field["path"]))
    if descriptor.get("role") != "mrtof_native_static_field_binding" or descriptor.get("schema_version") != 1:
        raise ModelContractError("trial native descriptor identity differs")

    def sealed_record(owner: str, path: str) -> dict[str, Any]:
        evidence = _load_object(Path(owner))
        resolved_path = Path(path).resolve()
        matches = [r for r in [*evidence["outputs"], *evidence.get("inputs", {}).values()]
                   if isinstance(r, Mapping) and Path(r.get("path", "")).resolve() == resolved_path]
        if evidence.get("status") != "success" or not matches or len({(r["bytes"], r["sha256"]) for r in matches}) != 1:
            raise ModelContractError("native source lacks a unique successful sealed record")
        return matches[0]

    levels = [field, *field["refinement_windows"]]
    specs = [descriptor["parent"], *descriptor["refinement_windows"]]
    if len(levels) != len(specs):
        raise ModelContractError("native trial window count differs from descriptor")
    resolved, plans = [], []
    for index, (level, spec) in enumerate(zip(levels, specs, strict=True)):
        if level["grid"] != spec["grid"] or Path(level["manifest"]).resolve() != Path(spec["manifest"]).resolve():
            raise ModelContractError("native trial grid or source differs from descriptor")
        documents = {}
        for name, key in (("scalar_pa", "pa_path"), ("surface", "surface_path"),
                          ("voltage_authority", "voltage_authority_path"),
                          ("geometry_authority", "geometry_authority_path"), ("numerical_plan", "numerical_plan_path")):
            path = spec[key]
            if name == "surface" and path is None:
                if level["sources"][name] is not None or level["records"][name] is not None:
                    raise ModelContractError("native trial surface absence differs from descriptor")
                _validate_native_surface_absence(Path(spec["manifest"]), Path(spec["pa_path"]))
                continue
            frozen = level["records"][name]
            actual = sealed_record(spec["manifest"], path)
            if (Path(level["sources"][name]).resolve() != Path(path).resolve()
                    or Path(frozen["path"]).resolve() != Path(path).resolve()
                    or any(frozen[k] != actual[k] for k in ("bytes", "sha256"))):
                raise ModelContractError("native trial source record differs from descriptor")
            if name not in ("scalar_pa", "surface"):
                verify_record(name, frozen, base_dir=Path(path).parent)
                documents[name] = _load_object(Path(path))
        plan, grid = documents["numerical_plan"], level["grid"]
        if (plan["pitch_mm"] != grid["pitch_mm"] or plan["dimensions"] != grid["dimensions"]
                or plan["box_mm"][:3] != grid["origin_mm"]):
            raise ModelContractError("native trial numerical plan differs from grid")
        boundary = plan.get("boundary_mode")
        if index == 0 and boundary is None and "Five outer e(0) faces, no x=0 wall" in plan.get("physical_expression", ""):
            boundary = "grounded_enclosure"
        if boundary != ("x_mirror_five_faces" if index else "grounded_enclosure"):
            raise ModelContractError("native trial boundary identity differs")
        item = dict(level, authority=documents["voltage_authority"], geometry=documents["geometry_authority"],
                    native_solver_numerics=dict(native_refine_numerics(plan, Path(spec["manifest"])),
                                                boundary_mode=boundary))
        if (not index and ("native_solver_numerics" in level or "numerical_contract_path" in plan)
                and level.get("native_solver_numerics") != item["native_solver_numerics"]):
            raise ModelContractError("native trial parent stopping identity differs")
        if index:
            if (any(level[k] != item[k] for k in ("authority", "geometry", "native_solver_numerics"))
                    or any(level[k] != spec[k] for k in ("name", "active_box_mm"))
                    or item["authority"] != resolved[0]["authority"] or item["geometry"] != resolved[0]["geometry"]
                    or Path(plan["parent_manifest"]).resolve() != Path(spec["parent_manifest"]).resolve()):
                raise ModelContractError("native trial window lineage differs")
        resolved.append(item)
        plans.append(plan)
    # Resolve the same sealed (manifest, PA) ancestry as the live native loader;
    # first-match flight priority is not parent-before-child solve order.
    identities = [(Path(s["manifest"]).resolve(), Path(s["pa_path"]).resolve()) for s in specs]
    parents = {}
    for index, plan in enumerate(plans[1:], 1):
        identity = (Path(plan["parent_manifest"]).resolve(), Path(plan["parent_pa"]).resolve())
        if identity not in identities:
            raise ModelContractError("native trial window parent differs from declared sealed levels")
        parent_index = identities.index(identity)
        source_grid = resolved[parent_index]["grid"]
        if any(resolved[other]["grid"] != source_grid for other, value in enumerate(identities) if value == identity):
            raise ModelContractError("native trial boundary source aliases have conflicting grids")
        parents[index] = parent_index
        if any(plan["box_mm"][a] < source_grid["origin_mm"][a] or plan["box_mm"][a+3] >
               source_grid["origin_mm"][a] + (source_grid["dimensions"][a]-1)*source_grid["pitch_mm"][a]
               for a in range(3)):
            raise ModelContractError("native trial window extends outside its boundary source domain")
    for index in parents:
        visited = set()
        while index:
            if index in visited:
                raise ModelContractError("native trial boundary source contains a self-reference or cycle")
            visited.add(index)
            index = parents[index]
    instances = [dict(i, record=sealed_record(i["manifest"], i["pa_path"])) for i in descriptor["instances"]]
    config_record = manifest["run_config"]
    config_path = record_path(config_record)
    verify_record("run_config", config_record, base_dir=config_path.parent)
    config = _load_object(config_path)
    flown = config.get("provenance", {}).get("upstream_manifest_verification", {}).get("geometry", {}).get("instances")
    def instance_identity(item: Mapping[str, Any]) -> dict[str, Any]:
        return dict(role=item["role"], origin_mm=item["origin_mm"],
                    manifest=str(Path(item["manifest"]).resolve()), pa_path=str(Path(item["pa_path"]).resolve()),
                    record=dict(path=str(Path(item["record"]["path"]).resolve()),
                                bytes=item["record"]["bytes"], sha256=item["record"]["sha256"]))
    if (not isinstance(flown, list) or [instance_identity(i) for i in flown] != [instance_identity(i) for i in instances]
            or materialization.get("collision_geometry") != _collision_geometry_projection(resolved[0]["geometry"])):
        raise ModelContractError("native trial collision instances or materialized solids differ")
    return dict(resolved[0], mode="native_static_pa", instances=instances, refinement_windows=resolved[1:],
                **({"consumer_view": _native_codec.validate_native_consumer_view(descriptor["consumer_view"])}
                   if "consumer_view" in descriptor else {}))


def original_native_consumer_layout(binding: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Trace sealed crop/composition metadata, never the historical PA payloads."""
    view = _native_codec.validate_native_consumer_view(binding.get("consumer_view"))
    levels = [binding, *binding["refinement_windows"]]
    original, current_plans, original_plans = [], [], []

    def document(owner: Path, path: Path) -> dict[str, Any]:
        verify_record("native_consumer_provenance", _record(owner, path), base_dir=owner.parent)
        return _load_object(path)

    for level in levels:
        owner = Path(level["manifest"])
        plan_path = Path(level["sources"]["numerical_plan"])
        plan = document(owner, plan_path)
        current_plans.append(plan)
        visited = set()
        while True:
            identity = str(plan_path.resolve())
            if identity in visited:
                raise ModelContractError("consumer view source plan cycle")
            visited.add(identity)
            numerics = dict(native_refine_numerics(plan, owner), boundary_mode=plan.get("boundary_mode"))
            if (plan.get("consumer_view") != view or plan.get("refine_performed") is not False
                    or numerics != level["native_solver_numerics"]):
                raise ModelContractError("consumer view source solver identity differs")
            if "consumer_view_source" in plan:
                break
            receipt = document(owner, Path(plan["materialization_receipt_path"]))
            if receipt.get("status") != "PASS":
                raise ModelContractError("consumer view composition lacks a successful receipt")
            owner = Path(plan["source_solve_manifest"])
            plan_path = Path(plan["source_solve_plan_path"])
            plan = document(owner, plan_path)
        spec = plan["consumer_view_source"]
        source_owner = Path(spec["manifest"])
        source_plan = document(source_owner, Path(spec["numerical_plan_path"]))
        source_geometry = document(source_owner, Path(spec["geometry_authority_path"]))
        grid = spec["grid"]
        expected = copy.deepcopy(grid)
        expected["dimensions"][0] = 5
        receipt = document(owner, Path(plan["consumer_view_receipt_path"]))
        source_numerics = dict(native_refine_numerics(source_plan, source_owner),
                               boundary_mode=source_plan.get("boundary_mode"))
        if (view is None or grid.get("symmetry") != "x" or grid["origin_mm"][0] != 0
                or grid["dimensions"][0] <= 5 or level["grid"] != expected
                or source_plan["dimensions"] != grid["dimensions"]
                or source_plan["pitch_mm"] != grid["pitch_mm"] or source_plan["box_mm"][:3] != grid["origin_mm"]
                or source_numerics != level["native_solver_numerics"] or source_geometry != level["geometry"]
                or receipt.get("status") != "PASS" or receipt.get("refine_after_crop") is not False
                or receipt.get("full_dimensions") != grid["dimensions"]
                or receipt.get("consumer_dimensions") != expected["dimensions"]):
            raise ModelContractError("consumer view differs from original three-dimensional consumption")
        if "name" in level and (spec["name"] != level["name"] or level["active_box_mm"] != [
                [-2*grid["pitch_mm"][0], 2*grid["pitch_mm"][0]], *spec["active_box_mm"][1:]]):
            raise ModelContractError("consumer view changes ordered window coverage")
        original.append(spec)
        original_plans.append(source_plan)
    current_ids = [(Path(x["manifest"]).resolve(), Path(x["sources"]["scalar_pa"]).resolve()) for x in levels]
    original_ids = [(Path(x["manifest"]).resolve(), Path(x["pa_path"]).resolve()) for x in original]
    for current, prior in zip(current_plans[1:], original_plans[1:], strict=True):
        parent = (Path(current["parent_manifest"]).resolve(), Path(current["parent_pa"]).resolve())
        old_parent = (Path(prior["parent_manifest"]).resolve(), Path(prior["parent_pa"]).resolve())
        if (parent not in current_ids or old_parent not in original_ids
                or current_ids.index(parent) != original_ids.index(old_parent)):
            raise ModelContractError("consumer view changes parent boundary ancestry")
    return original


def assert_native_provider_storage_resume(prior: Mapping[str, Any], current: Mapping[str, Any]) -> None:
    """Allow only an exact full-bank to sealed centre-view storage substitution."""
    if prior == current:
        return
    locators = {"source_binding_path", "source_field_manifest", "numerical_contract_path", "response_basis_paths"}
    if (prior.get("role") != "mrtof_native_static_field_provider_request"
            or current.get("role") != prior["role"]
            or {k: v for k, v in prior.items() if k not in locators}
            != {k: v for k, v in current.items() if k not in locators}
            or set(prior.get("response_basis_paths", {})) != set(current.get("response_basis_paths", {}))):
        raise ModelContractError("static recovery differs beyond storage view locators")
    old_contract = _load_object(Path(prior["numerical_contract_path"]))
    new_contract = _load_object(Path(current["numerical_contract_path"]))
    profile = new_contract["simion"]["numerical_profiles"]["native_static_field"]
    if _native_codec.validate_native_consumer_view(profile.pop("consumer_view", None)) is None or new_contract != old_contract:
        raise ModelContractError("static recovery numerical contract differs beyond consumer view")
    baseline = load_binding(Path(current["source_binding_path"]))

    def same_source(previous_path: str, candidate: Mapping[str, Any]) -> None:
        previous = _load_object(Path(previous_path))
        originals = original_native_consumer_layout(candidate)
        expected = [previous["parent"], *previous["refinement_windows"]]
        if (previous.get("consumer_view") or originals != expected
                or [{k: instance[k] for k in ("role", "manifest", "pa_path", "origin_mm")}
                    for instance in candidate["instances"]] != previous["instances"]):
            raise ModelContractError("static recovery view is not the prior exact source and collision layout")
        authority_path = Path(expected[0]["voltage_authority_path"])
        owner = Path(expected[0]["manifest"])
        verify_record("prior_authority", _record(owner, authority_path), base_dir=owner.parent)
        if candidate["authority"] != _load_object(authority_path):
            raise ModelContractError("static recovery storage view changes its source voltage anchor")

    same_source(prior["source_binding_path"], baseline)
    previous = _load_object(Path(prior["source_binding_path"]))
    if (Path(prior["source_field_manifest"]).resolve() != Path(previous["parent"]["manifest"]).resolve()
            or Path(current["source_field_manifest"]).resolve() != Path(baseline["manifest"]).resolve()):
        raise ModelContractError("static recovery source manifest differs")
    for axis, path in current.get("response_basis_paths", {}).items():
        response = load_native_response_basis(Path(path), baseline)
        previous_path = prior["response_basis_paths"][axis]
        previous = _load_object(Path(previous_path))
        if response["response_basis"] != previous.get("response_basis"):
            raise ModelContractError("static recovery response definition differs")
        same_source(previous_path, response)


def native_workpoint_field_problem(binding: Mapping[str, Any], materialization: Mapping[str, Any], *,
                                   canonical_consumer_layout: bool = False) -> dict[str, Any]:
    """Keep the workpoint's source-plane check at its original projection boundary."""
    def canonical_layout() -> list[Mapping[str, Any]]:
        if binding.get("consumer_view"):
            center = _bunch_center_source_state(dict(materialization))
            position = center.position_mm if center else materialization.get("source_position_project_mm")
            velocity = center.velocity_mm_per_us if center else materialization.get("source_direction_project")
            if (not isinstance(position, (list, tuple)) or not isinstance(velocity, (list, tuple))
                    or len(position) != 3 or len(velocity) != 3 or position[0] != 0 or velocity[0] != 0):
                raise ModelContractError("consumer view scientific projection requires actual source x=0 and vx=0")
            return original_native_consumer_layout(binding)
        return [binding, *binding.get("refinement_windows", [])]

    return _scalar_policy.native_binding_problem(binding, materialization,
                                  layout_resolver=canonical_layout if canonical_consumer_layout else None)

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binding", type=Path, required=True)
    parser.add_argument("--compare-binding", type=Path)
    parser.add_argument("--samples", type=Path)
    parser.add_argument("--sampling-request", type=Path)
    parser.add_argument("--comparison-output", type=Path)
    parser.add_argument("--composition-plan", type=Path)
    parser.add_argument("--composition-output-directory", type=Path)
    args = parser.parse_args()
    composition = (args.composition_plan, args.composition_output_directory)
    if any(composition) and not all(composition):
        parser.error("composition requires --composition-plan and --composition-output-directory")
    sampling = (args.compare_binding, args.samples, args.sampling_request, args.comparison_output)
    if any(sampling) and not all(sampling):
        parser.error("comparison requires --compare-binding, --samples, --sampling-request and --comparison-output")
    binding = load_binding(args.binding)
    if all(composition):
        if any(sampling):
            parser.error("composition planning and sampling are separate operations")
        plan = _transport.compile_composition_plan(binding, args.binding, args.composition_output_directory)
        args.composition_plan.write_text(json.dumps(plan, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"composition_plan": str(args.composition_plan.resolve())}))
    elif all(sampling):
        request = _transport.compile_sampling_request(binding, load_binding(args.compare_binding),
                                           args.samples, args.comparison_output)
        args.sampling_request.write_text(request, encoding="utf-8", newline="\n")
        print(json.dumps({"sampling_request": str(args.sampling_request.resolve()),
                          "comparison_output": str(args.comparison_output.resolve())}))
    else:
        print(json.dumps(binding))


if __name__ == "__main__":
    main()
