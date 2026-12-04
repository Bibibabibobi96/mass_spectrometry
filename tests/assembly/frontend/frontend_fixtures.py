"""Synthetic inputs shared by root integration tests.

These fixtures deliberately model compact provider contracts.  They are test
inputs only; no execution workflow or qualification run consumes them.
"""

from __future__ import annotations

from msplatform.adapters.simion.tof_geometry import derive_simion_geometry, resolve_physical_geometry

def canonical_bare_assembly_fixture(case_id='two_zone_oatof'):
    """Use recorded physical facts through current component/Assembly authority.

    The witness is read-only. Historical input keys and GEM hashes are never
    executed or supplied to a compiler. Numerical ABI/GEM parity is not claimed.
    """
    import copy
    import json
    from pathlib import Path
    from msplatform import assembly, components
    from msplatform.components.rf_multipole.electrode_topology import build_electrode_topology
    from msplatform.components.orthogonal_accelerator.geometry_members import iter_geometry_members

    witness = json.loads((Path(__file__).resolve().parents[2] /
        'contracts/fixtures/bare_frontend_physical_witness_v1.json').read_text(encoding='utf-8'))
    case = witness['cases'][case_id]
    requests = witness['current_component_requests']
    parts = {name: components.resolve_component(copy.deepcopy(requests[key]))
             for name, key in (('multipole', 'multipole'), ('oa', case['variant']))}
    recorded = case['current_composition']
    composition = {key: copy.deepcopy(recorded[key]) for key in (
        'role', 'assembly_frame_id', 'position_tolerance_mm', 'angular_tolerance_rad', 'connections')}
    composition.update(schema_version=5, assembly_definition_id=recorded['integration_id'], containments=[],
        instances=[dict(instance_id=row['instance_id'], transform=copy.deepcopy(row['transform']),
                        component_id=parts[row['instance_id']].assembly_interface['component_id'])
                   for row in recorded['instances']])
    instrument = assembly.assemble(composition, parts)
    groups = {'multipole': [row['electrode_group_id'] for row in build_electrode_topology(parts['multipole'].resolved_design)],
              'oa': list(dict.fromkeys(row['electrode_group_id'] for row in iter_geometry_members(parts['oa'].resolved_design)))}
    numerics = dict(parent_domain=dict(cell_mm_xyz=dict(x=.25,y=.25,z=.1),
        pa_bounds_mm=copy.deepcopy(case['old_numerical_abi']['instance_bounds_mm'])),
        boundary='grounded_pa_faces', representation='fractional_legacy_within',
        electrode_group_native_ids={name:{group:start+i for i,group in enumerate(names)}
                                   for name,names,start in (('multipole',groups['multipole'],1),('oa',groups['oa'],101))})
    return instrument, numerics, witness


def canonical_two_zone_frontend_contract() -> dict:
    """Return the two-zone provider metadata consumed by analysis fixtures."""
    from msplatform.adapters.simion.electrode_projection import (
        TWO_ZONE_BARE_VARIANT,
        frontend_electrodes,
        resolve_two_zone_bare_pa_plus_solution_model,
    )

    electrodes = frontend_electrodes(ring_count=15, three_zone=False, variant=TWO_ZONE_BARE_VARIANT)
    planes = {"repeller": -40.0, "grid1": -36.0, "exit": -6.0}
    ring_z = [-36.0 + 30.0 * index / 16 for index in range(1, 16)]
    model = resolve_two_zone_bare_pa_plus_solution_model(electrodes, planes_global_z_mm=planes, ring_z_mm=ring_z)
    on = {str(identifier): 0.0 for identifier in range(9, 28)}
    on.update({"10": 2200.0, "11": 1900.0})
    for index, electrode_id in enumerate(electrodes["accelerator_ring_ids"], 1):
        on[str(electrode_id)] = 1900.0 * (16 - index) / 16
    local = {"planes": planes, "ring_z_mm": ring_z, "operating_voltages_v": on,
             "off_voltages_v": {key: 0.0 for key in on},
             "pulse_voltage_policy_id": "all_accelerator_electrodes_zero_before_pulse_v1",
             "actual_bounds_mm": {"x_min": -10.0, "x_max": 30.0, "y_min": -20.0, "y_max": 20.0, "z_min": -43.0, "z_max": -5.0},
             "accelerator_component": {"transform": {"translation_mm": [10.0, 2.0, 0.0]}}, "pa_plus_solution_model": model}
    frontend = {"role": "rf_oatof_simion_single_flight_frontend_contract", "frontend_variant": TWO_ZONE_BARE_VARIANT,
                "electrodes": electrodes, "accelerator_local_region": local, "pa_plus_solution_model": model,
                "source_exit_center_mm": {"x": -1.0, "y": 2.0, "z": -38.0},
                "instance_origin_mm": {"x": -10.0, "y": -20.0, "z": -43.0}}
    return frontend


from msplatform.components.single_reflection_oa_tof.layout import (
    _derive_three_zone_ring_placement as _derive_three_zone_ring_placement,
    _compile_three_zone_design as _canonical_compile_three_zone_design,
    compile_geometry_and_port as _canonical_compile_geometry_and_port,
)

def _design_catalog():
    from pathlib import Path
    import json
    return json.loads((Path(__file__).resolve().parents[3] / "src/msplatform/components/single_reflection_oa_tof/config/design_variables.json").read_text(encoding="utf-8"))

def _compile_three_zone_design(base_geometry, profile, candidate, candidate_binding):
    return _canonical_compile_three_zone_design(base_geometry, profile, candidate, candidate_binding, design_catalog=_design_catalog())

def compile_geometry_and_port(base_geometry, base_port, profile, *, three_zone_design=None, three_zone_design_binding=None):
    geometry, port, layout = _canonical_compile_geometry_and_port(base_geometry, base_port, profile, three_zone_design=three_zone_design, three_zone_design_binding=three_zone_design_binding, design_catalog=_design_catalog())
    geometry["derived"] = derive_simion_geometry(geometry=geometry["geometry_mm"], coordinate=geometry["coordinate_convention"], build=geometry["simion_geometry_build"], marker=geometry["simion_detector_marker"], source=geometry["particle_source"], physical_detector=resolve_physical_geometry(geometry)["simion"]["detector_body"])
    return geometry, port, layout
