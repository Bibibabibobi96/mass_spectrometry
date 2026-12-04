"""Wehnelt's complete physical solids and locally framed geometric interface."""
from importlib.resources import files

from msplatform.components.registry import ProviderDescriptor
from msplatform.contracts.machine_contracts import ContractError
from msplatform.io.strict_json import load_json_object

from .geometry_profiles import resolve_declared_filament, resolve_electrode_profiles
from .resolve_contract import derive_geometry

_ID = 'transverse_helical_filament_wehnelt_electron_gun'
_PROFILE = 'axial_radial_filament_v1'


def resolve(design, profile):
    if profile not in (None, _PROFILE):
        raise ContractError('unknown Wehnelt geometry profile')
    axisymmetric = resolve_electrode_profiles(design)
    filament = resolve_declared_filament(design)
    completion = load_json_object(files(__package__) / 'config/filament_solid_v1.json')
    if (completion != dict(schema_version=1, role='wehnelt_filament_solid_geometry',
                           frame_id=filament['frame_id'], start_radial_direction=completion.get('start_radial_direction'),
                           section_plane='axial_radial', end_faces='planar_section')):
        raise ContractError('unsupported Wehnelt filament solid authority')
    from msplatform.components.cad_geometry import _validate_shape
    shape = dict(kind='helical_circular_section',
                 **{k:v for k,v in filament.items() if k != 'frame_id'},
                 start_radial_direction=completion['start_radial_direction'],
                 section_plane=completion['section_plane'], end_faces=completion['end_faces'])
    _validate_shape(shape)
    resolved = dict(schema_version=1, shapes=dict(cathode=shape, **axisymmetric))
    z = derive_geometry(design)['anode_top_z_mm']
    details = design['geometry_mm']
    outgoing = dict(surface_kind='aperture_outer_face', center_mm=[0., 0., z],
        outward_normal=[0,0,1], wall_thickness_mm=details['anode_thickness'],
        cross_section=dict(shape='circle', radius_mm=details['anode_aperture_radius']))
    interface = dict(schema_version=3, role='component_geometry_interface',
        project_id=_ID, variant_id='transverse_helical_filament', geometry_profile_id=_PROFILE,
        local_frame_id=filament['frame_id'], length_unit='mm', ports=dict(axial_exit=outgoing),
        component_electrodes=[dict(electrode_group_id=key,role=key) for key in resolved['shapes']])
    return resolved, interface


def validate(source, resolved, interface):
    if resolve(source, interface.get('geometry_profile_id')) != (resolved, interface):
        raise ContractError('Wehnelt geometry or interface differs from its source authorities')


def members(resolved, interface):
    for group, shape in resolved['shapes'].items():
        refs = [f'/shapes/{group}']
        yield dict(member_id='cathode_filament' if group=='cathode' else group, electrode_group_id=group,
            shape=shape, source_refs=refs, local_frame_id=interface['local_frame_id'], length_unit='mm',
            representation_role='physical_solid')


DESCRIPTOR = ProviderDescriptor(_ID, _ID, resolve, validate, members, ('msplatform.components.'+_ID,))
