"""Admit canonical MR-connected geometry before SIMION lowering."""
from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any
from pathlib import Path

from msplatform.adapters.simion.model_types import CompiledSimionGeometry
from msplatform.adapters.simion.mr_compiler import render_complete_mr_geometry
from msplatform.adapters.simion.oa_compiler import compile_independent_accelerators
from msplatform.adapters.simion.rf_compiler import compile_independent_multipoles
from msplatform.assembly.model import Assembly
from msplatform.assembly.models.oa_mr import resolve_mr_assembly_geometry
from msplatform.assembly.factory import assembly_geometry_members
from msplatform.assembly.resolve_assembly import compile_assembly_layout
from msplatform.components.orthogonal_accelerator.geometry_members import iter_geometry_members
from msplatform.components.multi_reflection_tof.assembly_interface import project_electrode_groups
from msplatform.components.multi_reflection_tof.geometry_members import analyzer_solid_sections, solid_bounds
from msplatform.io.file_identity import canonical_json_sha256, file_sha256
from msplatform.contracts.machine_contracts import ModelContractError


def compile_admitted_mr_geometry(
    assembly: Assembly, *, numerics: Mapping[str, Any]
) -> CompiledSimionGeometry:
    """Compile selected canonical OA+MR physical content with explicit local grids.

    Numerical domains have keys ``oa``, ``analyzer`` and ``detector``, each
    with ``cell_mm_xyz`` and ``pa_bounds_mm``. Optional scientific-group maps
    are explicit per selected instance. Input positions are local mm; the
    original parent composition retains both full rigid poses. Unsupported mixes,
    stale designs, unmatched physical OA, and cropped domains fail closed.
    """
    if not isinstance(assembly, Assembly):
        raise TypeError("explicit canonical Assembly required")
    assembly = Assembly(assembly.composition_plan, assembly.components)
    if (
        not isinstance(numerics, Mapping)
        or "domains" not in numerics
        or set(numerics) - {"domains", "electrode_group_native_ids"}
    ):
        raise ValueError(
            "OA–MR geometry requires explicit domains and optional mappings"
        )
    plan = assembly.composition_plan
    selected = plan["scope"]["instance_ids"]
    components = assembly.components_resolved
    oa_id, mr_id, rf_id, is_ip, poses, oa_members = resolve_mr_assembly_geometry(
        plan, components, oa_members=iter_geometry_members, sources=assembly.components_source)
    domains = numerics["domains"]
    expected_domains = {'ip' if is_ip else 'oa','analyzer','detector'}
    if rf_id is not None: expected_domains.add('multipole')
    if not isinstance(domains, Mapping) or set(domains) != expected_domains:
        raise ValueError("exact OA, analyzer and detector domains required")
    mappings = numerics.get("electrode_group_native_ids", {})
    if not isinstance(mappings, Mapping) or set(mappings) - set(selected):
        raise ValueError("native mappings name unselected component")
    local_assets = {}
    local_specs = []
    if not is_ip:
        local_specs.append((
            oa_id, "oa", "OA geometry asset within selected OA–MR assembly", compile_independent_accelerators
        ))
    if rf_id is not None:
        local_specs.append((
            rf_id, "multipole", "RF geometry asset within selected RF–IP–MR assembly", compile_independent_multipoles
        ))
    for instance, domain, scope_name, render in local_specs:
        local_plan = compile_assembly_layout(
            plan["composition"], plan["components"], local_scope={
                "instance_ids": [instance],
                "research_scope": scope_name,
                "boundary_assumptions": "Geometry asset only; no field boundary or coupling is asserted",
            })
        local_numerics = {"component_domains": {instance: copy.deepcopy(domains[domain])}}
        if instance in mappings:
            local_numerics["electrode_group_native_ids"] = {instance: copy.deepcopy(mappings[instance])}
        local_assets[instance] = render(
            {"composition_plan": local_plan, "components_resolved": {instance: components[instance]}},
            numerics=local_numerics, canonical_plan=local_plan,
        )
    member_rows = assembly_geometry_members(
        dict(composition_plan=plan, components_resolved=components, components_source=assembly.components_source)
    ) if is_ip else ()
    upstream_members = ([row for row in member_rows if row["instance_id"] == oa_id]
                        if is_ip else list(oa_members))
    rf_members = [row for row in member_rows if row["instance_id"] == rf_id] if rf_id is not None else []
    group_roles = {
        instance: {row["electrode_group_id"]: row["role"] for row in plan["components"][instance]["component_electrodes"]}
        for instance in ([mr_id] + ([oa_id] if is_ip else []) + ([rf_id] if rf_id is not None else []))
    }
    identities = {
        name: {
            "resolved_content_sha256": canonical_json_sha256(components[name]).lower(),
            "component_interface_sha256": canonical_json_sha256(plan["components"][name]).lower(),
        }
        for name in selected
    }
    if is_ip:
        for name in selected:
            identities[name]['source_content_sha256'] = canonical_json_sha256(assembly.components[name].source_design).lower()
    mr_design = components[mr_id]
    detector_member = {
        "family": "detector",
        "index": 0,
        "part": 0,
        "bounds_mm": solid_bounds(mr_design["detector"]),
        "shape": copy.deepcopy(mr_design["detector"]),
    }
    return render_complete_mr_geometry(
        plan=plan, components=components, oa_id=oa_id, mr_id=mr_id, rf_id=rf_id,
        poses=poses, contract=assembly.components[mr_id].source_design["contract"],
        group_roles=group_roles, identities=identities, domains=domains, mappings=mappings,
        upstream_members=upstream_members, rf_members=rf_members,
        oa_geometry=local_assets.get(oa_id), rf_geometry=local_assets.get(rf_id),
        electrode_groups=project_electrode_groups(mr_design),
        members=analyzer_solid_sections(mr_design), detector_member=detector_member,
    )


def read_accelerator_geometry_authority(contract: dict[str, Any], *, component_contract_path: Path,
                                        geometry_profile_id: str) -> dict[str, Any]:
    """Read the explicitly selected provider profile; never search another checkout.

    The complete file record accompanies new source inputs. It is not part of
    the physical geometry fingerprint and does not rewrite a prior run.
    """
    import json
    from msplatform.components.multi_reflection_tof.resolved_geometry import build_two_zone_accelerator_requirements
    from msplatform.components.orthogonal_accelerator.two_zone_geometry import validate_geometry_profile
    from msplatform.io.manifest_records import file_record

    path = Path(component_contract_path).resolve(strict=True)
    provider = json.loads(path.read_text(encoding="utf-8"))
    try:
        profile = dict(validate_geometry_profile(provider["geometry_profiles"][geometry_profile_id]))
    except (KeyError, TypeError) as error:
        raise ModelContractError("explicit OA geometry profile authority is unavailable") from error
    return {
        "accelerator_requirements": build_two_zone_accelerator_requirements(contract, geometry_profile=profile),
        "geometry_profile": profile,
        "geometry_profile_id": geometry_profile_id,
        "source_refs": [file_record(path)],
    }


def resolve_accelerator_assembly_transform(requirements, profile, profile_id, accelerator_assembly):
    """Validate the selected OA native supports and project its explicit assembly pose."""
    from msplatform.adapters.simion.two_zone_electrodes import resolve_closed_two_zone_electrodes
    from msplatform.contracts.rigid_transform import RigidTransform
    native = resolve_closed_two_zone_electrodes(
        requirements, geometry_profile_id=profile_id, geometry_profile=profile).to_dict()
    try:
        actual = accelerator_assembly["accelerator_resolved_electrodes"]
        supports = actual["grid_supports"]
        if (actual["acceleration_direction"] != "-z"
                or sorted(supports, key=lambda item: item["component_electrode_id"])
                != sorted(native["grid_supports"], key=lambda item: item["component_electrode_id"])):
            raise ModelContractError("frozen OA support solids differ from explicit physical authority")
        translation = actual["local_to_pa_translation_mm"]
        origin = accelerator_assembly["accelerator_iob_origin_mm"]
        if len(translation) != 3 or len(origin) != 3:
            raise ModelContractError("OA projection requires three-dimensional translations")
        delta = tuple(float(translation[i]) + float(origin[i]) for i in range(3))
        # The canonical mechanical exit is zero; native z carries its explicit storage margin.
        delta = (delta[0], delta[1], delta[2] + float(requirements["local_pa"]["exit_z_mm"]))
        return RigidTransform(
            "orthogonal_accelerator_exit_origin_v1",
            "astral.xyz.reflection_z.drift_y.transverse_x.v2",
            ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)), delta)
    except (KeyError, TypeError, ValueError) as error:
        raise ModelContractError("P1 extension lacks complete matching OA support/placement authority") from error


def resolve_mr_geometry(contract: dict[str, Any], *, accelerator_geometry_authority: Mapping[str, Any],
                        inherited_dual_stripe_topology_contract: dict[str, Any] | None = None,
                        accelerator_to_mr=None, accelerator_assembly=None) -> dict[str, Any]:
    """Validate the explicit OA PA envelope before resolving current MR mechanics.

    This application admission retains native span/mesh/margin/x-mirror guards.
    The domain resolver itself remains independent of PA storage coordinates.
    Source records are verified by their existing consuming workflow boundary.
    """
    from msplatform.adapters.simion.two_zone_electrodes import resolve_closed_two_zone_layout
    from msplatform.components.multi_reflection_tof.resolved_geometry import resolve_geometry

    if not isinstance(accelerator_geometry_authority, Mapping):
        raise ModelContractError("new MR geometry requires complete explicit OA geometry authority")
    try:
        requirements = accelerator_geometry_authority["accelerator_requirements"]
        profile = accelerator_geometry_authority["geometry_profile"]
        profile_id = accelerator_geometry_authority["geometry_profile_id"]
    except KeyError as error:
        raise ModelContractError("new MR geometry lacks complete frozen OA geometry authority") from error
    resolve_closed_two_zone_layout(requirements, geometry_profile_id=profile_id, geometry_profile=profile)
    if accelerator_assembly is not None:
        if accelerator_to_mr is not None:
            raise ModelContractError("OA placement must have one explicit projection authority")
        accelerator_to_mr = resolve_accelerator_assembly_transform(
            requirements, profile, profile_id, accelerator_assembly)
    return resolve_geometry(
        contract, accelerator_requirements=requirements, geometry_profile=profile, geometry_profile_id=profile_id,
        inherited_dual_stripe_topology_contract=inherited_dual_stripe_topology_contract,
        accelerator_to_mr=accelerator_to_mr,
    )



def mr_geometry_source_paths() -> tuple[Path, ...]:
    # Bind the actual geometry producers before native emission.
    package = Path(__file__).resolve().parents[1]
    return (Path(__file__), *(package / name for name in (
        "components/multi_reflection_tof/resolved_geometry.py",
        "components/multi_reflection_tof/assembly_interface.py",
        "components/multi_reflection_tof/physical_model.py",
        "components/multi_reflection_tof/geometry_contract.py",
        "components/orthogonal_accelerator/two_zone_geometry.py",
        "adapters/simion/two_zone_electrodes.py",
        "adapters/simion/mr_geometry.py",
        "adapters/simion/gem_primitives.py",
        "contracts/rigid_transform.py",
    )))


def mr_geometry_sources_sha256() -> str:
    return canonical_json_sha256([file_sha256(path) for path in mr_geometry_source_paths()])
