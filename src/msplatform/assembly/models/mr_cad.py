"""Consistency of the frozen MR assembly facts consumed by CAD; millimetres and volts."""


def require_mr_cad_physical_inputs(g: dict, a: dict, m: dict) -> None:
    """Keep the actual assembled geometry and full20 authority equal to the selected field."""
    if m['analyzer_electrode_voltages_v']!=a['analyzer_electrode_voltages_v']:raise ValueError('Actual full20 authority differs')
    if m['detector_box_mm']!=g['detector']['box']:raise ValueError('Actual detector pose differs')
    for key in ('mirror_electrodes','mirror_ground_shields','mirror_e_closures','mirror_slot','mirror_inner_shield_slot',
                'stripe_electrodes','stripe_slot','central_ground_electrodes','central_ground_slots',
                'prism_electrodes','prism_ground_shields'):
        if m['collision_geometry'][key]!=g[key]:raise ValueError('Actual assembly geometry differs: '+key)
