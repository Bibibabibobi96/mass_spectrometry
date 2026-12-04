"""Identity projection of one declared linear Laplace boundary-value solve.

The caller supplies actual geometry/render, grid phase, boundary and numerical
identities. This projection neither selects a solver nor changes cache meaning.
"""
from __future__ import annotations

def laplace_member_identity(*, dimensions: dict, bounds_mm: dict, gem_sha256: str,
                            cell_mm_xyz: dict, instance_origin_mm: dict, surface: str,
                            boundary_policy: str | dict, point: dict,
                            refine_convergence_v: float, rf_reference_voltage_v: float | None = None) -> dict:
    """Identity of one linear working solve, independent of source and member label.

    Callers retain ownership of endpoint/geometry validation and boundary policy:
    zero Dirichlet and native zero Neumann are deliberately different operators.
    """
    identity = dict(geometry=dict(dimensions=dimensions, bounds_mm=bounds_mm), gem=gem_sha256,
        working_points=[dict(kind=point['kind'], electrode_voltages_v=point['electrode_voltages_v'],
                             refine_convergence_v=refine_convergence_v)],
        mesh=cell_mm_xyz, grid_phase=instance_origin_mm, surface=surface, boundary_policy=boundary_policy)
    if point['kind'] == 'rf_reference':
        identity['rf_reference_voltage_v'] = rf_reference_voltage_v
    return identity
