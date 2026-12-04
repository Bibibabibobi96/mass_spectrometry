"""Authoritative EI mechanical electrodes for the shared Component geometry path."""
from __future__ import annotations

from copy import deepcopy

from msplatform.components.registry import ProviderDescriptor
from msplatform.contracts.machine_contracts import ContractError

from .resolve_contract import validate_baseline

_ID = 'apertured_tube_electron_impact_ion_source'
_FRAME = 'apertured_tube_ei_cathode_inner_face_z_v1'
_PROFILE = 'apertured_electrodes_v1'


def resolve(design, profile):
    if profile not in (None, _PROFILE):
        raise ContractError('unknown EI geometry profile')
    resolved = validate_baseline(deepcopy(dict(design)))
    geom = resolved['geometry_mm']
    thickness = geom['electrode_disk_thickness']
    exit_z = geom['cathode_anode_path_length'] + thickness

    def port(z, direction):
        return dict(surface_kind='aperture_outer_face', center_mm=[0., 0., z],
                    outward_normal=[0, 0, direction], wall_thickness_mm=thickness,
                    cross_section=dict(shape='circle', radius_mm=geom['electrode_aperture_radius']))

    return resolved, dict(schema_version=5, role='component_geometry_interface',
        component_id=_ID, variant_id='apertured_tube_electron_impact', geometry_profile_id=_PROFILE,
        local_frame_id=_FRAME, length_unit='mm',
        ports=dict(axial_entry=port(-thickness, -1), axial_exit=port(exit_z, 1)),
        component_electrodes=[dict(electrode_group_id=name, role=name) for name in ('cathode', 'anode')])


def validate(source, resolved, interface):
    if resolve(source, interface.get('geometry_profile_id')) != (resolved, interface):
        raise ContractError('EI geometry or interface differs from its baseline')


def members(resolved, interface):
    # COMSOL's enclosing gas cylinder and release zone are not hardware.
    geom = resolved['geometry_mm']
    thickness = geom['electrode_disk_thickness']
    path = geom['cathode_anode_path_length']
    bore = geom['tube_bore_radius']
    aperture = geom['electrode_aperture_radius']
    overshoot = geom['boolean_hole_overshoot_each_side']
    for name, z in [('cathode', -thickness/2), ('anode', path+thickness/2)]:
        def cylinder(radius, length):
            return dict(kind='cylinder', center_mm=[0., 0., z], radius_mm=radius, height_mm=length)
        yield dict(member_id=name, electrode_group_id=name,
            shape=dict(kind='difference', base=cylinder(bore, thickness),
                       tools=[cylinder(aperture, thickness+2*overshoot)]),
            source_refs=['/geometry_mm'], local_frame_id=interface['local_frame_id'], length_unit='mm',
            representation_role='physical_solid')


DESCRIPTOR = ProviderDescriptor(_ID, _ID, resolve, validate, members, ('msplatform.components.'+_ID,))
