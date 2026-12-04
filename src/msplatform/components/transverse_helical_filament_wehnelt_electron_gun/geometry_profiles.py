"""Exact electrode sections and declared filament inputs for this Component."""
from __future__ import annotations

from copy import deepcopy

from msplatform.contracts.machine_contracts import ContractError

from .resolve_contract import derive_geometry, validate_baseline


def resolve_electrode_profiles(design):
    """Return only the exact axisymmetric parts, not a complete export target."""
    baseline = validate_baseline(deepcopy(dict(design)))
    geometry = baseline['geometry_mm']
    axial = derive_geometry(baseline)
    w0, wc, w1 = (axial[key] for key in
                  ('wehnelt_bottom_z_mm', 'wehnelt_cavity_ceiling_z_mm', 'wehnelt_top_z_mm'))
    a0, a1 = (axial[key] for key in ('anode_bottom_z_mm', 'anode_top_z_mm'))
    d = geometry['electrode_chamfer_distance']
    wo, wi, cavity = (geometry[key] for key in
                      ('wehnelt_outer_radius', 'wehnelt_aperture_radius', 'wehnelt_cavity_radius'))
    ao, ai = (geometry[key] for key in ('anode_outer_radius', 'anode_aperture_radius'))
    if not (0 < d < min(wc-w0, (w1-wc)/2, (a1-a0)/2, (ao-ai)/2, wo-cavity, cavity-wi)):
        raise ContractError('electrode chamfer overlaps a Wehnelt wall or another chamfer')

    return dict(
        wehnelt=dict(kind='revolved_profile', points_zr_mm=[
            [w0,cavity], [w0,wo-d], [w0+d,wo], [w1-d,wo], [w1,wo-d],
            [w1,wi+d], [w1-d,wi], [wc+d,wi], [wc,wi+d], [wc,cavity],
        ]),
        anode=dict(kind='revolved_profile', points_zr_mm=[
            [a0,ai+d], [a0,ao-d], [a0+d,ao], [a1-d,ao], [a1,ao-d],
            [a1,ai+d], [a1-d,ai], [a0+d,ai],
        ]),
    )


def resolve_declared_filament(design):
    """Resolve the authority available independently of a CAD kernel.

    The baseline does not define the physical starting radial direction or
    the vendor's endpoint transition, so this is not a swept-solid contract.
    """
    baseline = validate_baseline(deepcopy(dict(design)))
    axial = derive_geometry(baseline)
    raw = baseline['filament']
    return dict(frame_id=baseline['coordinate_convention']['frame_id'],
                start_axis_center_mm=[axial['coil_x_min_mm'], 0., raw['axis_center_z_mm']],
                axis=[1,0,0], handedness=baseline['coordinate_convention']['handedness'],
                major_radius_mm=raw['coil_major_radius_mm'], wire_radius_mm=raw['wire_radius_mm'],
                axial_pitch_mm=raw['axial_pitch_mm'], turns=raw['turn_count'])
