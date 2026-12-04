"""Pure dual-cone SIMION geometry projection and numerical refinement policy."""
from __future__ import annotations

import copy
import json
import math
from collections.abc import Mapping
from msplatform.io.file_identity import canonical_json_sha256
from msplatform.adapters.simion.dual_cone_grid import geometry_grid
from msplatform.adapters.simion.dual_cone_geometry import device_placement, ELECTRODE_IDS, render_gem


def transport_refinement(numerics: Mapping) -> dict:
    """Resolve the selected explicit numerical policy before creating outputs."""
    pa = numerics["pa"]
    policy = pa["refine_policy"]
    if policy == "simion_refine_without_convergence_argument":
        if "convergence_v" in pa:
            raise ValueError("vendor-default refinement cannot carry a convergence override")
        return {"refine_policy": policy}
    if policy == "explicit_convergence":
        value = pa["convergence_v"]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise ValueError("explicit convergence_v must be positive and finite")
        return {"refine_policy": policy, "convergence_v": value}
    raise ValueError("unsupported explicit dual-cone refine_policy")



def _snapshot(value):
    return json.loads(json.dumps(value, allow_nan=False))



def _identity(document):
    value = _snapshot(document)
    return dict(value, identity_sha256=canonical_json_sha256(value))



def _graph(ids):
    return dict(
        expected_operation_ids=ids,
        operation_dependencies={name: [ids[i - 1]] for i, name in enumerate(ids) if i},
        native_status="not_executed",
        canonical_iob_role="implemented_pending_native_validation",
    )



def plan_geometry_stage(*, resolved: Mapping, numerics: Mapping, placement=None) -> dict:
    """Geometry has no gas/SDS/source/trajectory dependency or sampled particle."""
    grid = geometry_grid(dict(resolved), dict(numerics))
    # Retain only the actual geometry authority; unrelated trajectory or Refine
    # choices are not part of the geometry identity or a required input section.
    selected = dict(
        pa={name: copy.deepcopy(numerics["pa"][name]) for name in ("cell_mm_xyz", "grid_points_xyz", "surface_enhancement", "symmetry")},
        workbench=copy.deepcopy(numerics["workbench"]),
        role=numerics["role"],
        schema_version=numerics["schema_version"],
    )
    if selected["pa"]["symmetry"] != "planar_no_mirror" or selected["workbench"]["pa_instance_count"] != 1:
        raise ValueError("this actual dual-cone geometry has one nonmirrored planar PA instance")
    if selected["pa"]["surface_enhancement"] != "fractional":
        raise ValueError("dual-cone geometry requires its actual fractional surface")
    projection = _identity(
        dict(
            schema_version=1,
            role="dual_cone_simion_geometry_projection",
            resolved=_snapshot(resolved),
            numerics=selected,
            grid=grid,
            gem=render_gem(dict(resolved), dict(numerics)),
            electrode_ids=list(ELECTRODE_IDS),
        )
    )
    return dict(
        **({"placement": device_placement(resolved, numerics, placement).to_contract()} if placement is not None else {}),
        projection=projection,
        **_graph(["build_geometry", "build_geometry_model", "verify_geometry_model"]),
        sampled_particles=0,
        refine_calls=0,
        fly_calls=0,
    )



def require_geometry_projection(value: Mapping) -> dict:
    if not isinstance(value, Mapping) or value.get("role") != "dual_cone_simion_geometry_projection":
        raise ValueError("dual-cone geometry projection role differs")
    expected = plan_geometry_stage(resolved=value["resolved"], numerics=value["numerics"])["projection"]
    if dict(value) != expected:
        raise ValueError("dual-cone geometry projection identity differs")
    return expected
