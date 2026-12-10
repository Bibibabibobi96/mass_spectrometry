"""SIMION lowering and native-file workers for admitted MR/IP static fields.

This owner emits GEM/plan/binding wire data and validates actual new PA payloads.
Source policy is admitted by the MR application; no solver is launched here.
"""
from __future__ import annotations

import copy
import json
import math
import os
from pathlib import Path
from collections.abc import Mapping, Sequence
from typing import Any

from msplatform.io.file_identity import file_sha256
from msplatform.adapters.simion import static_field_codec as _codec
from msplatform.adapters.simion.refine_numerics import (
    resolve_native_refine_numerics, native_refine_options, native_refine_identity_matches,
)
from msplatform.components.multi_reflection_tof.native_field_science import (
    TE1_AXIS,
)

from msplatform.adapters.simion.standalone_pa_composition import HEADER, PaHeader
from msplatform.adapters.simion.mr_geometry import _analyzer_geometry_lines
from msplatform.contracts.native_grid import _grid_shape, validate_generation_grid_pitch

PROJECT = "multi_reflection_tof"

def read(path: Path) -> dict[str, Any]:
    """Read one small UTF-8 machine authority."""
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def render_ip_static_field(geometry: dict, authority: dict, grid: dict, *, provider_identity: str, boundary_mode: str):
    from msplatform.adapters.simion.ip_geometry import render_assembled_ip_gem as _gem
    rows = authority["component_voltages_v"]
    ip = [row["voltage_v"] for row in rows if row["component_namespace"] == "ion_processor"]
    detector = [row["voltage_v"] for row in rows if row["component_namespace"] == "detector"]
    if len(ip) != 15 or len(detector) != 1:
        raise ValueError("IP static emission requires all provider15 and detector voltages")
    return (_gem(geometry, geometry["ion_processor_electrodes"], ip,
                 authority["analyzer_electrode_voltages_v"], detector[0], dict(grid, boundary_mode=boundary_mode),
                 analyzer_geometry_lines=_analyzer_geometry_lines(geometry)),
            dict(accelerator_provider=provider_identity, boundary_mode=boundary_mode))


def collision_rebuild_plan(source: dict[str, Any], geometry: dict[str, Any]) -> dict[str, Any]:
    """Reuse the sealed collision grid, not its old conductor occupancy."""
    instance = source["instances"][1]
    path = Path(instance["pa_path"])
    with path.open("rb") as stream:
        raw = stream.read(HEADER.size)
    if len(raw) != HEADER.size:
        raise ValueError("collision source header is truncated")
    header = PaHeader(*HEADER.unpack(raw))
    # A sealed .pa0 has family flags/footer which the ordinary composer rightly
    # rejects. Only its spatial header is reused; gem2pa writes a new plain PA.
    if (
        header.mode != -2
        or header.symmetry != 1
        or header.raw_mirror & 7 != 1
        or header.raw_mirror & 8
        or min(header.nx, header.ny, header.nz) < 2
        or any(not math.isfinite(v) or v <= 0 for v in (header.dx_mm, header.dy_mm, header.dz_mm))
        or path.stat().st_size < header.file_bytes
    ):
        raise ValueError("collision source must retain the x-mirrored planar grid")
    origin = instance["origin_mm"]
    pitch = [header.dx_mm, header.dy_mm, header.dz_mm]
    dimensions = [header.nx, header.ny, header.nz]
    gem = (
        "; Collision occupancy only; no Refine or Fast Adjust.\npa_define("
        + ",".join(map(str, dimensions))
        + ",planar,x,electrostatic,,"
        + ",".join(format(v, ".17g") for v in pitch)
        + ",surface=fractional)\nlocate("
        + ",".join(format(-v, ".17g") for v in origin)
        + ") {\n"
        + "\n".join(_analyzer_geometry_lines(geometry))
        + "\n}\n"
    )
    surface = Path(str(path) + "-surf")
    allowance = math.ceil(surface.stat().st_size * 1.1) if surface.is_file() else 0
    return dict(
        source_instance=copy.deepcopy(instance),
        origin_mm=origin,
        pitch_mm=pitch,
        source_header=header.__dict__,
        source_footer_bytes=path.stat().st_size - header.file_bytes,
        dimensions=dimensions,
        symmetry="x",
        header_bytes=len(header.pack()),
        pa_bytes=header.file_bytes,
        committed_new_bytes=header.file_bytes + allowance + 16 * 1024**2,
        surface_allowance_bytes=allowance,
        gem=gem,
        refine_performed=False,
        fast_adjust_performed=False,
        occupancy_geometry="same frozen resolved_geometry.json",
    )








def prepare_collision_overlay(plan, run_directory, *, source, patch):
    """Verify the frozen collision-only source and emit its one native occupancy input."""
    inputs = run_directory / "inputs"
    write_json(inputs / "frozen_input.json", source["authority"])
    write_json(inputs / "resolved_geometry.json", source["geometry"])
    directory = run_directory / "simion/analyzer_collision_patch"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "analyzer_collision_patch.gem").write_text(patch.pop("gem"), encoding="utf-8", newline="\n")
    patch.update(resolved_geometry=str((inputs / "resolved_geometry.json").resolve()),
                 numerical_contract_path=str((inputs / "numerical_contract.json").resolve()))
    write_json(inputs / "analyzer_collision_patch_plan.json", patch)
    return plan


def prepare_ancestry_projection(plan, run_directory):
    """Serialize the admitted, verified historical-consumption projection only."""
    inputs = run_directory / "inputs"
    if plan.get("operator_ancestry_projections"):
        projection_path = inputs / "operator_ancestry_projection.json"
        write_json(projection_path, {
            "schema_version": 1, "role": "mrtof_native_operator_ancestry_consumption",
            "projections": plan["operator_ancestry_projections"],
            "claim": "Historical operator metadata only; current field payloads remain required.",
        })
        for level in plan["levels"].values():
            if "reuse_source" not in level:
                level["operator_ancestry_projection_path"] = str(projection_path.resolve())



def prepare_consumer_view(plan, run_directory):
    """Verify the frozen native crop contract and emit its storage-only plans."""
    inputs = run_directory / "inputs"
    profile = read(inputs / "numerical_contract.json")["simion"]["numerical_profiles"]["native_static_field"]
    if _codec.validate_native_consumer_view(profile.get("consumer_view")) != plan["consumer_view"]:
        raise ValueError("consumer view differs from frozen numerical contract")
    write_json(inputs / "frozen_input.json", plan["candidate_authority"])
    write_json(inputs / "resolved_geometry.json", plan["resolved_geometry"])
    write_json(inputs / "source_authority.json", plan["source_authority"])
    manifest = str((run_directory / "run_manifest.json").resolve())
    for label, value in plan["levels"].items():
        (run_directory / "simion" / label).mkdir(parents=True, exist_ok=True)
        value.update(
            numerical_contract_path=str((inputs / "numerical_contract.json").resolve()),
            frozen_input=str((inputs / "frozen_input.json").resolve()),
            resolved_geometry=str((inputs / "resolved_geometry.json").resolve()),
            consumer_view_receipt_path=str((run_directory / "results" / (label + "_crop_receipt.json")).resolve()),
        )
        if label != "parent":
            parent = value["parent_label"]
            value.update(
                parent_manifest=manifest,
                parent_pa=str(
                    (
                        run_directory
                        / "simion"
                        / parent
                        / ("c0_static.pa" if parent == "parent" else "c0_local.pa")
                    ).resolve()
                ),
            )
        write_json(inputs / (label + "_plan.json"), value)
    write_json(inputs / "plan.json", plan)
    return plan


def emit_refinement_inputs(plan, run_directory, *, local_domain_source, source_binding_path: str | None):
    """Revalidate local native lineage and emit GEM/plan files without a solver."""
    inputs = run_directory / "inputs"
    write_json(inputs / "frozen_input.json", plan["candidate_authority"])
    write_json(inputs / "resolved_geometry.json", plan["resolved_geometry"])
    if plan.get("response_level_reuse"):
        write_json(inputs / "ip_fine_response_reuse.json", plan["response_level_reuse"])
    if plan.get("local_domain_update"):
        from msplatform.components.multi_reflection_tof.native_field_science import extend_fine_z_domain
        frozen_source = inputs / "source_binding.json"
        source = local_domain_source
        fine_grid, active = extend_fine_z_domain(source["refinement_windows"][0]["grid"],
            source["refinement_windows"][0]["active_box_mm"], plan["local_domain_update"]["update"], source["grid"])
        fine = plan["levels"]["window_0"]
        if (fine["dimensions"] != fine_grid["dimensions"] or fine["box_mm"][:3] != fine_grid["origin_mm"]
                or fine["active_box_mm"] != active or plan["candidate_authority"] != source["authority"]):
            raise ValueError("IP fine extension differs from its frozen source and declared domain update")
        lineage = copy.deepcopy(plan["local_domain_update"])
        lineage["source_binding"] = dict(path=str(frozen_source.resolve()), bytes=frozen_source.stat().st_size,
                                         sha256=file_sha256(frozen_source))
        write_json(inputs / "ip_fine_domain_update.json", lineage)
        occupancy = copy.deepcopy(plan["ip_collision_build"])
        directory = run_directory / "simion/ip_collision"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "ip_collision.gem").write_text(occupancy.pop("gem"), encoding="utf-8")
        occupancy["resolved_geometry"] = str((inputs / "resolved_geometry.json").resolve())
        write_json(inputs / "ip_collision_plan.json", occupancy)
    if "collision_build" in plan:
        collision = copy.deepcopy(plan["collision_build"])
        directory = run_directory / "simion/collision"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "collision.gem").write_text(collision.pop("gem"), encoding="utf-8")
        collision["resolved_geometry"] = str((inputs / "resolved_geometry.json").resolve())
        write_json(inputs / "collision_plan.json", collision)
    if plan.get("response_basis") is not None:
        write_json(inputs / "source_authority.json", plan["source_authority"])
    manifest = str((run_directory / "run_manifest.json").resolve())
    for label in plan["execution_order"]:
        if "reuse_source" in plan["levels"][label]:
            continue
        target = run_directory / "simion" / label
        target.mkdir(parents=True, exist_ok=True)
        level = copy.deepcopy(plan["levels"][label])
        level["numerical_contract_path"] = str((inputs / "numerical_contract.json").resolve())
        if source_binding_path is not None:
            level["ip_source_binding_path"] = source_binding_path
        if plan.get("local_domain_update"):
            level["local_domain_update_path"] = str((inputs / "ip_fine_domain_update.json").resolve())
        if plan.get("response_level_reuse"):
            level["response_level_reuse_path"] = str((inputs / "ip_fine_response_reuse.json").resolve())
        gem = level.pop("gem")
        level.update(
            frozen_input=str((inputs / "frozen_input.json").resolve()),
            resolved_geometry=str((inputs / "resolved_geometry.json").resolve()),
        )
        if label != "parent":
            parent_label = level["parent_label"]
            parent_name = "c0_static.pa" if parent_label == "parent" else "c0_local.pa"
            parent_source = plan["levels"][parent_label].get("reuse_source")
            level.update(
                parent_manifest=parent_source["manifest"] if parent_source else manifest,
                parent_pa=parent_source["pa_path"]
                if parent_source
                else str((run_directory / "simion" / parent_label / parent_name).resolve()),
            )
        write_json(inputs / (label + "_plan.json"), level)
        if "crop" in level:
            consumer = copy.deepcopy(level)
            consumer.update(consumer.pop("consumer_grid"))
            consumer["numerical_contract_path"] = level["numerical_contract_path"]
            consumer["full_solve_plan_path"] = str((inputs / (label + "_plan.json")).resolve())
            consumer["crop"]["receipt_path"] = str(
                (run_directory / "results" / (label + "_crop_receipt.json")).resolve()
            )
            write_json(inputs / (label + "_consumer_plan.json"), consumer)
        (target / ("c0_static.gem" if label == "parent" else "c0_local.gem")).write_text(gem, encoding="utf-8")
    return plan


def prepare_replacement_run(plan: dict[str, Any], run_directory: Path) -> dict[str, Any]:
    """Freeze one new full-IP assembly through the same field-provider owner."""
    inputs = run_directory / "inputs"
    if (
        read(inputs / "replacement_geometry.json") != plan["resolved_geometry"]
        or read(inputs / "replacement_assembly.json")["old_oa_removed"] is not True
        or plan.get("fly_authorized") is not False
        or plan.get("qualification_passed") is not False
    ):
        raise ValueError("replacement frozen geometry or preparation scope differs")
    numerics = resolve_native_refine_numerics(read(inputs / "numerical_contract.json"))
    if (not native_refine_identity_matches(plan, numerics)
            or plan.get("refine_options") != native_refine_options(numerics)
            or plan.get("refine_options", {}).get("skipped_point") is not numerics.get("refine_skipped_point")):
        raise ValueError("replacement Refine stopping differs from frozen numerical contract")
    write_json(inputs / "frozen_input.json", plan["candidate_authority"])
    write_json(inputs / "resolved_geometry.json", plan["resolved_geometry"])
    manifest = str((run_directory / "run_manifest.json").resolve())
    for label in plan["execution_order"]:
        level = copy.deepcopy(plan["levels"][label])
        if (level["dimensions"] != _grid_shape(level["box_mm"], level["pitch_mm"])
                or not native_refine_identity_matches(level, numerics)):
            raise ValueError("replacement level grid or stopping differs")
        validate_generation_grid_pitch(read(inputs / "numerical_contract.json"), level["pitch_mm"])
        level.update(
            numerical_contract_path=str((inputs / "numerical_contract.json").resolve()),
            frozen_input=str((inputs / "frozen_input.json").resolve()),
            resolved_geometry=str((inputs / "resolved_geometry.json").resolve()),
        )
        if label != "parent":
            parent = level["parent_label"]
            basename = "c0_static.pa" if parent == "parent" else "c0_local.pa"
            level.update(
                parent_manifest=manifest, parent_pa=str((run_directory / "simion" / parent / basename).resolve())
            )
        directory = run_directory / "simion" / label
        directory.mkdir(parents=True, exist_ok=True)
        gem = level.pop("gem")
        (directory / ("c0_static.gem" if label == "parent" else "c0_local.gem")).write_text(
            gem, encoding="utf-8", newline="\n"
        )
        write_json(inputs / (label + "_plan.json"), level)
    for name in ("collision", "ip_collision", "detector"):
        value = copy.deepcopy(plan[name + "_build"])
        directory = run_directory / "simion" / name
        directory.mkdir(parents=True, exist_ok=True)
        (directory / (name + ".gem")).write_text(value.pop("gem"), encoding="utf-8", newline="\n")
        value["resolved_geometry"] = str((inputs / "resolved_geometry.json").resolve())
        write_json(inputs / (name + "_plan.json"), value)
    return plan


def prepare_composition(plan: dict[str, Any], run_directory: Path, *, source_binding_path: str | None) -> dict[str, Any]:
    """Freeze target metadata only; source solve ancestry is retained separately."""
    inputs = run_directory / "inputs"
    write_json(inputs / "frozen_input.json", plan["candidate_authority"])
    write_json(inputs / "resolved_geometry.json", plan["resolved_geometry"])
    write_json(inputs / "source_authority.json", plan["source_authority"])
    metadata = dict(
        base_binding=plan["combination_base_binding"],
        response_basis_paths=plan["response_basis_paths"],
        target_voltages_v=plan["target_voltages_v"],
        plan_path=str((inputs / "plan.json").resolve()),
        receipts={},
    )
    if TE1_AXIS in plan["response_basis_paths"]:
        metadata["target_mirror_voltages_v"] = plan["target_mirror_voltages_v"]
    manifest = str((run_directory / "run_manifest.json").resolve())
    for label in plan["execution_order"]:
        directory = run_directory / "simion" / label
        directory.mkdir(parents=True, exist_ok=True)
        value = copy.deepcopy(plan["levels"][label])
        value.update(
            numerical_contract_path=str((inputs / "numerical_contract.json").resolve()),
            **({"ip_source_binding_path": source_binding_path} if source_binding_path is not None else {}),
            frozen_input=str((inputs / "frozen_input.json").resolve()),
            resolved_geometry=str((inputs / "resolved_geometry.json").resolve()),
        )
        if label != "parent":
            parent = value["parent_label"]
            value.update(
                parent_manifest=manifest,
                parent_pa=str(
                    (
                        run_directory / "simion" / parent / ("c0_static.pa" if parent == "parent" else "c0_local.pa")
                    ).resolve()
                ),
            )
        receipt = str((run_directory / "results" / (label + "_composition_receipt.json")).resolve())
        value["materialization_receipt_path"] = receipt
        metadata["receipts"][label] = receipt
        write_json(inputs / (label + "_plan.json"), value)
    plan["materialization"] = metadata
    write_json(inputs / "plan.json", plan)
    return plan






def plan_paired_mirror_composition(members: Mapping[str, Any], mirror_voltages_v: Sequence[float],
                                   run_directory: Path) -> dict[str, Any]:
    """Plan one unqualified fixed mirror from already-held regional responses.

    B is both the baseline and its own response: its correction removes that
    baseline before adding the requested B voltage. The composer checks the
    actual common conductor flags and fractional surfaces while writing.
    """
    from msplatform.io.manifest_records import validate_file_record

    groups = ('B', 'C', 'D', 'E')
    if not isinstance(members, Mapping) or set(members) != set(groups):
        raise ValueError('paired mirror requires exactly B, C, D and E')
    if (isinstance(mirror_voltages_v, (str, bytes)) or not isinstance(mirror_voltages_v, Sequence)
            or len(mirror_voltages_v) != 5 or any(type(v) not in (int, float) or not math.isfinite(v)
                                                  for v in mirror_voltages_v)
            or mirror_voltages_v[0] != 0):
        raise ValueError('paired mirror requires five finite voltages and grounded A')

    def path_key(path):
        if not isinstance(path, str) or not path or not os.path.isabs(path) or '..' in Path(path).parts:
            raise ValueError('paired mirror requires explicit absolute non-escaping paths')
        return os.path.normcase(os.path.normpath(path))

    root = os.fspath(run_directory)
    path_key(root)
    reference = members['B']
    if not isinstance(reference, Mapping):
        raise ValueError('paired mirror B member is invalid')
    source = reference.get('source_records')
    if not isinstance(source, Mapping):
        raise ValueError('paired mirror requires shared source records')
    for key in ('source_request', 'physical_model', 'numerical_contract'):
        validate_file_record(source.get(key), 'paired mirror ' + key)
    windows = reference.get('refinement_windows')
    if not isinstance(windows, list) or not windows:
        raise ValueError('paired mirror requires ordered regional windows')
    labels = ['parent', *(row.get('level_label') if isinstance(row, Mapping) else None for row in windows)]
    if (any(not isinstance(label, str) or not label or label in ('.', '..')
            or '/' in label or '\\' in label for label in labels) or len(set(labels)) != len(labels)):
        raise ValueError('paired mirror level labels must be distinct direct names')
    signature = [(row.get('level_label'), row.get('parent_label'), row.get('active_box_mm'), row.get('grid'))
                 for row in windows]
    if any(parent not in labels or parent == label or not isinstance(box, list) or not isinstance(grid, Mapping)
           for label, parent, box, grid in signature):
        raise ValueError('paired mirror window parents differ')
    parents = {label: parent for label, parent, _, _ in signature}
    for label in parents:
        lineage = set()
        current = label
        while current != 'parent':
            if current in lineage or current not in parents:
                raise ValueError('paired mirror window parent graph is cyclic')
            lineage.add(current)
            current = parents[current]
    parent = reference.get('parent')
    if not isinstance(parent, Mapping) or not isinstance(parent.get('grid'), Mapping):
        raise ValueError('paired mirror parent grid is missing')
    inputs = {}
    seen = set()
    for index, group in enumerate(groups, 2):
        member = members[group]
        if (not isinstance(member, Mapping) or type(member.get('schema_version')) is not int
                or member['schema_version'] != 2
                or member.get('role') != 'mrtof_paired_mirror_response_member'
                or member.get('response_group') != group or member.get('active_electrode_ids') != [index, index + 5]
                or type(member.get('basis_normalization_v')) not in (int, float)
                or member['basis_normalization_v'] != 10000.0
                or member.get('fly_authorized') is not False or member.get('qualification_passed') is not False
                or not isinstance(member.get('source_records'), Mapping)
                or any(member['source_records'].get(key) != source[key]
                       for key in ('source_request', 'physical_model', 'numerical_contract'))):
            raise ValueError('paired mirror response identity or source differs: ' + group)
        actual = member.get('refinement_windows')
        if (not isinstance(member.get('parent'), Mapping) or member['parent'].get('grid') != parent['grid']
                or not isinstance(actual, list) or any(not isinstance(row, Mapping) for row in actual)
                or [(row.get('level_label'), row.get('parent_label'), row.get('active_box_mm'), row.get('grid'))
                    for row in actual] != signature):
            raise ValueError('paired mirror regional grid or priority differs: ' + group)
        records = member.get('regional_pa_records')
        if not isinstance(records, Mapping) or set(records) != set(labels):
            raise ValueError('paired mirror regional PA records differ: ' + group)
        inputs[group] = {}
        for label, level in zip(labels, (member['parent'], *actual), strict=True):
            record = validate_file_record(records[label], 'paired mirror regional PA')
            key = path_key(record['path'])
            if key != path_key(level.get('pa_path')) or key in seen:
                raise ValueError('paired mirror regional PA aliases or path differs')
            seen.add(key)
            inputs[group][label] = record
    levels, receipts = {}, {}
    for label, original in zip(labels, (parent, *windows), strict=True):
        output = os.path.join(root, 'simion', label, 'c0_static.pa' if label == 'parent' else 'c0_local.pa')
        receipt = os.path.join(root, 'results', label + '_composition_receipt.json')
        if path_key(output) in seen or path_key(receipt) in seen:
            raise ValueError('paired mirror output aliases a source')
        level = copy.deepcopy(dict(original))
        level['composition'] = dict(base_pa=inputs['B'][label]['path'], responses=[
            dict(path=inputs[group][label]['path'], coefficient=float(mirror_voltages_v[index]) / 10000.0
                 - (1.0 if group == 'B' else 0.0))
            for index, group in enumerate(groups, 1)])
        levels[label] = level
        receipts[label] = receipt
    return dict(operation='compose', refine_performed=False, execution_order=labels, levels=levels,
                materialization=dict(receipts=receipts), source_records=copy.deepcopy(dict(source)),
                regional_pa_records=inputs, mirror_voltages_v=list(mirror_voltages_v),
                fly_authorized=False, qualification_passed=False)


def compose_run(plan: dict[str, Any], run_directory: Path) -> None:
    """Write one candidate set in bounded blocks; the caller owns leases/sealing."""
    from msplatform.adapters.simion.standalone_pa_composition import compose_standalone_pa

    if plan.get("operation") != "compose" or plan.get("refine_performed") is not False:
        raise ValueError("compose requires a prepared no-Refine composition plan")
    for label in plan["execution_order"]:
        level = plan["levels"][label]
        output = run_directory / "simion" / label / ("c0_static.pa" if label == "parent" else "c0_local.pa")
        receipt = compose_standalone_pa(
            Path(level["composition"]["base_pa"]),
            output,
            [(Path(r["path"]), r["coefficient"]) for r in level["composition"]["responses"]],
        )
        write_json(Path(plan["materialization"]["receipts"][label]), receipt)


def validate_refined_field_payloads(plan: dict[str, Any], run_directory: Path) -> dict[str, Any]:
    """Fail publication on invalid new Refine output; never reread reused PAs.

    Affine compositions already validate all consumed/written blocks in their
    own receipt. Collision-only arrays use their separate occupancy boundary.
    """
    from msplatform.adapters.simion.standalone_pa_composition import validate_standalone_pa_payload

    if plan.get("operation") != "refine":
        raise ValueError("new Refine payload validation requires a refine plan")
    validated, reused = {}, []
    for label in plan["execution_order"]:
        if "reuse_source" in plan["levels"][label]:
            reused.append(label)
            continue
        path = run_directory / "simion" / label / ("c0_static.pa" if label == "parent" else "c0_local.pa")
        validated[label] = validate_standalone_pa_payload(path)
    return dict(schema_version=1, role="mrtof_native_refined_field_payload_validation", status="PASS",
                scope="new_ordinary_scalar_field_levels_only", levels=validated, reused_levels=reused)


def binding_spec(plan: dict[str, Any], run_directory: Path, *, identity_metadata: dict[str, Any],
                 replacement_occupancy: tuple[tuple[str, str], ...] = ()) -> dict[str, Any]:
    """Describe new fields; a geometry rebuild also replaces analyzer collision occupancy."""
    manifest = str((run_directory / "run_manifest.json").resolve())
    is_response = plan.get("role") == "mrtof_mirror_response_basis_plan"
    scalar_only = plan.get("role") == "mrtof_geometry_transport_field_plan"
    if plan.get("operation") == "collision_overlay":
        return dict(schema_version=1, role="mrtof_native_collision_overlay_binding", manifest=manifest,
                    source_binding=dict(plan["source_binding_record"], manifest=plan["source_descriptor_owner"]),
                    source_binding_copy=str((run_directory / "inputs/source_binding.json").resolve()),
                    patch_plan_path=str((run_directory / "inputs/analyzer_collision_patch_plan.json").resolve()),
                    patch_pa_path=str((run_directory / "simion/analyzer_collision_patch/analyzer_collision_patch.pa").resolve()),
                    patch_surface_path=str((run_directory / "simion/analyzer_collision_patch/analyzer_collision_patch.pa-surf").resolve()))

    def level(label: str) -> dict[str, Any]:
        spec = plan["levels"][label]
        if "reuse_source" in spec:
            return copy.deepcopy(spec["reuse_source"])
        grid = spec.get("consumer_grid", spec)
        path = run_directory / "simion" / label / ("c0_static.pa" if label == "parent" else "c0_local.pa")
        surface = Path(str(path.resolve()) + "-surf")
        empty_allowed = (is_response or scalar_only) and label != "parent" and "crop" not in spec
        return {
            "manifest": manifest,
            "pa_path": str(path.resolve()),
            "surface_path": None if empty_allowed and path.is_file() and not surface.exists() else str(surface),
            "voltage_authority_path": str((run_directory / "inputs/frozen_input.json").resolve()),
            "geometry_authority_path": str((run_directory / "inputs/resolved_geometry.json").resolve()),
            "numerical_plan_path": str(
                (
                    run_directory / "inputs" / (label + ("_consumer_plan.json" if "crop" in spec else "_plan.json"))
                ).resolve()
            ),
            "grid": {
                "origin_mm": grid["box_mm"][:3],
                "pitch_mm": grid["pitch_mm"],
                "dimensions": grid["dimensions"],
                "symmetry": "x",
            },
        }

    if (is_response or scalar_only) and (plan.get("collision_instances") != [] or replacement_occupancy
            or plan.get("fly_authorized") is not False or plan.get("qualification_passed") is not False):
        raise ValueError("standalone scalar fields cannot publish collision instances or flight qualification")
    parent = level("parent")
    windows = []
    for label in plan["window_labels"]:
        spec = plan["levels"][label]
        window = level(label)
        parent_source = plan["levels"][spec["parent_label"]].get("reuse_source")
        window.update(
            name=spec["name"],
            active_box_mm=spec["active_box_mm"],
            parent_manifest=parent_source["manifest"] if parent_source else manifest,
        )
        if is_response or scalar_only:
            window.update(level_label=label, parent_label=spec["parent_label"])
        windows.append(window)
    if is_response:
        if windows:
            # Keep authored routing priority, not topological solve order. Bind
            # only the owner's real post-crop files; the Store seals their bytes.
            root = run_directory.resolve(strict=True)
            for label, bound in zip(("parent", *plan["window_labels"]), (parent, *windows), strict=True):
                spec = plan["levels"][label]
                path = root / "simion" / label / ("c0_static.pa" if label == "parent" else "c0_local.pa")
                expected = (spec["crop"]["expected_consumer_pa_bytes"] if "crop" in spec
                            else spec["capacity_basis"]["pa_node_bytes"])
                if ("reuse_source" in spec or bound["manifest"] != manifest
                        or Path(bound["pa_path"]) != path or not path.is_file()
                        or path.stat().st_size != expected):
                    raise ValueError(f"Mirror response level does not bind its retained PA: {label}")
        member = dict(schema_version=2 if windows else 1, role="mrtof_paired_mirror_response_member",
                      manifest=manifest, parent=parent,
                      response_group=plan["response_group"],
                      active_electrode_ids=copy.deepcopy(plan["active_electrode_ids"]),
                      basis_normalization_v=plan["basis_normalization_v"],
                      source_records=copy.deepcopy(plan["source_records"]),
                      geometry_authority_path=parent["geometry_authority_path"],
                      numerical_plan_path=parent["numerical_plan_path"],
                      voltage_authority_path=parent["voltage_authority_path"],
                      fly_authorized=False, qualification_passed=False)
        if windows:
            member["refinement_windows"] = windows
        return member
    if scalar_only:
        return dict(schema_version=1, role="mrtof_native_scalar_field_binding", manifest=manifest,
                    parent=parent, refinement_windows=windows, fly_authorized=False,
                    qualification_passed=False)
    if replacement_occupancy:
        instances = [
            {
                "role": "global_fallback",
                "manifest": manifest,
                "pa_path": parent["pa_path"],
                "origin_mm": parent["grid"]["origin_mm"],
            }
        ]
        for role, name in replacement_occupancy:
            instances.append(
                {
                    "role": role,
                    "manifest": manifest,
                    "pa_path": str((run_directory / "simion" / name / (name + ".pa")).resolve()),
                    "origin_mm": plan[name + "_build"]["origin_mm"],
                }
            )
        return {
            "schema_version": 1,
            "role": "mrtof_native_static_field_binding",
            **identity_metadata,
            "parent": parent,
            "refinement_windows": windows,
            "instances": instances,
        }
    instances = copy.deepcopy(plan["collision_instances"])
    if not plan.get("consumer_view"):
        instances[0] = {
            "role": "global_fallback",
            "manifest": parent["manifest"],
            "pa_path": parent["pa_path"],
            "origin_mm": parent["grid"]["origin_mm"],
        }
    if "collision_build" in plan:
        instances[1] = {
            "role": "native_corridor",
            "manifest": manifest,
            "pa_path": str((run_directory / "simion/collision/collision.pa").resolve()),
            "origin_mm": plan["collision_build"]["origin_mm"],
        }
    if plan.get("local_domain_update"):
        instances[2] = dict(role="ion_processor_collision", manifest=manifest,
            pa_path=str((run_directory / "simion/ip_collision/ip_collision.pa").resolve()),
            origin_mm=plan["ip_collision_build"]["origin_mm"])
    result = {
        "schema_version": 1,
        "role": "mrtof_native_static_field_binding",
        **identity_metadata,
        "parent": parent,
        "refinement_windows": windows,
        "instances": instances,
    }
    if plan.get("consumer_view"):
        result["consumer_view"] = plan["consumer_view"]
    if plan.get("local_domain_update"):
        lineage = run_directory / "inputs/ip_fine_domain_update.json"
        result["local_domain_update"] = dict(path=str(lineage.resolve()), bytes=lineage.stat().st_size,
                                             sha256=file_sha256(lineage))
    if plan.get("response_level_reuse"):
        lineage = run_directory / "inputs/ip_fine_response_reuse.json"
        result["response_level_reuse"] = dict(path=str(lineage.resolve()), bytes=lineage.stat().st_size,
                                               sha256=file_sha256(lineage))
    if plan.get("response_basis") is not None:
        result.update(
            role="mrtof_native_static_field_response_basis",
            fly_authorized=False,
            response_basis=copy.deepcopy(plan["response_basis"]),
            source_authority_path=str((run_directory / "inputs/source_authority.json").resolve()),
        )
        result["source_binding_path"] = str((run_directory / "inputs/source_binding.json").resolve())
        if plan["response_basis"]["axis"] == TE1_AXIS:
            result["direction_reference_path"] = str((run_directory / "inputs/te1_reference.json").resolve())
    if plan.get("operation") == "compose":
        result["materialization"] = copy.deepcopy(plan["materialization"])
    return result


def plan_mirror_response_sampling(members, sampling_plan, *, work_directory, exporter_path):
    """Freeze one sequential four-PA sampler; the caller holds all source guards."""
    import math
    from msplatform.adapters.simion.lua_serialization import lua_literal
    from msplatform.io.manifest_records import validate_file_record

    groups = ("B", "C", "D", "E")
    if not isinstance(members, dict) or set(members) != set(groups):
        raise ValueError("four B--E response members required")
    keys = {"schema_version", "role", "source_request", "axis_y_mm", "x_grid", "z_grid"}
    if (not isinstance(sampling_plan, dict) or set(sampling_plan) != keys
            or type(sampling_plan["schema_version"]) is not int or sampling_plan["schema_version"] != 1
            or sampling_plan["role"] != "mr_mirror_response_sampling_plan"):
        raise ValueError("closed mirror sampling plan required")
    source = validate_file_record(sampling_plan["source_request"], "sampling source request")
    paths, grid = [], None
    for index, name in enumerate(groups, 2):
        member = members[name]
        if (member.get("schema_version") != 1 or member.get("role") != "mrtof_paired_mirror_response_member"
                or member.get("response_group") != name or member.get("active_electrode_ids") != [index, index + 5]
                or member.get("basis_normalization_v") != 10000.0 or member.get("fly_authorized") is not False
                or member.get("qualification_passed") is not False
                or member.get("source_records", {}).get("source_request") != source):
            raise ValueError("mirror response member identity differs")
        parent = member["parent"]
        if grid is None:
            grid = parent["grid"]
        if parent["grid"] != grid:
            raise ValueError("mirror response grids differ")
        path = Path(parent["pa_path"])
        if not path.is_absolute():
            raise ValueError("response PA path must be absolute")
        paths.append(str(path))
    if len({p.casefold().replace('\\', '/') for p in paths}) != 4:
        raise ValueError("response PA paths alias")
    origin, pitch, dimensions = grid["origin_mm"], grid["pitch_mm"], grid["dimensions"]
    if (grid.get("symmetry") != "x" or len(origin) != 3 or len(pitch) != 3 or len(dimensions) != 3
            or origin[0] != 0 or any(type(v) not in (int, float) or not math.isfinite(v) for v in origin + pitch)
            or any(v <= 0 for v in pitch) or any(type(v) is not int or v < 2 for v in dimensions)):
        raise ValueError("invalid mirror response grid")
    for key, minimum in (("x_grid", 2), ("z_grid", 3)):
        value = sampling_plan[key]
        if (not isinstance(value, dict) or set(value) != {"start", "step", "count"}
                or any(type(value[k]) is not int for k in value)
                or value["step"] <= 0 or value["count"] < minimum):
            raise ValueError("sample nodes must be increasing integral grid indices")
    x, z = sampling_plan["x_grid"], sampling_plan["z_grid"]
    xend = x["start"] + (x["count"] - 1) * x["step"]
    zend = z["start"] + (z["count"] - 1) * z["step"]
    y = sampling_plan["axis_y_mm"]
    if type(y) not in (int, float) or not math.isfinite(y):
        raise ValueError("sample axis y must be finite")
    yg = (y - origin[1]) / pitch[1]
    if (abs(yg - round(yg)) >= 1e-8 or not 0 <= round(yg) < dimensions[1]
            or max(abs(x["start"]), abs(xend)) >= dimensions[0]
            or z["start"] < 0 or zend >= dimensions[2]):
        raise ValueError("sample nodes lie outside the response grid")
    work, exporter = Path(work_directory), Path(exporter_path)
    if not work.is_absolute() or not work.is_dir() or not exporter.is_absolute():
        raise ValueError("absolute existing work directory and exporter path required")
    spec_path, axis, field = (work / name for name in ("mirror_sampling.lua", "axis_wire.csv", "field_wire.csv"))
    targets = [str(p).casefold().replace('\\', '/') for p in (spec_path, axis, field)]
    if len(set(targets + [p.casefold().replace('\\', '/') for p in paths])) != 7:
        raise ValueError("sampling outputs alias an input")
    if any(p.exists() for p in (spec_path, axis, field)):
        raise FileExistsError("sampling work outputs already exist")
    spec = dict(schema_version=1, role="mr_mirror_response_sampling",
                groups=["mirror_" + name for name in groups], responses=paths,
                origin_mm=origin, pitch_mm=pitch,
                grid=dict(zip(("nx", "ny", "nz", "dx_mm", "dy_mm", "dz_mm"), dimensions + pitch)),
                symmetry="3dplanar[x]", mirror_axes="x", axis_y_mm=y,
                x_grid=x, z_grid=z, axis_output=str(axis), field_output=str(field))
    with spec_path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write("return " + lua_literal(spec) + "\n")
    return dict(spec=spec, spec_path=str(spec_path), arguments=["--nogui", "--noprompt", "lua", str(exporter), str(spec_path)],
                axis_wire=str(axis), field_wire=str(field),
                sample_counts=dict(axis=z["count"], field=x["count"] * z["count"]))
