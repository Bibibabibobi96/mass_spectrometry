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


# Existing project-world observation columns; distinct from the SI state product.
PROJECT_PHASE_SPACE_COLUMNS = ("x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us")

# Timed project-world native observation states, including the measured potential.
PROJECT_TIMED_STATE_FIELDS = ("t_us", *PROJECT_PHASE_SPACE_COLUMNS, "potential_v")

# Project-position source/derivative coordinates: mm and m/s, in this exact order.
POSITION_MM_VELOCITY_M_PER_S_FIELDS = (
    "x_mm", "y_mm", "z_mm", "vx_m_per_s", "vy_m_per_s", "vz_m_per_s",
)
