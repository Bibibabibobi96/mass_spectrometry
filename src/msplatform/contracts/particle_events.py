"""Engineering-unit section-event columns shared by RF and IP observations.

This deployed event protocol is distinct from neutral transfer-state snapshots
and from SI initial/terminal particle-data products. Event vocabulary and scientific
acceptance belong to each component, not to this column-order contract.
"""

PARTICLE_STATE_COLUMNS = [
    "particle_id", "event", "status", "terminal_reason", "time_us", "elapsed_time_us",
    "rf_phase_rad", "axial_z_mm", "transverse_x_mm", "transverse_y_mm",
    "velocity_axial_m_s", "velocity_x_m_s", "velocity_y_m_s", "kinetic_energy_eV",
    "radial_position_mm", "divergence_angle_deg", "max_rod_radius_mm",
]
