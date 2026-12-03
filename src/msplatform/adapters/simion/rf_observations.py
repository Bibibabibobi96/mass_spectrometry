"""Project admitted RF mechanical-exit facts into the deployed native callback protocol."""
from __future__ import annotations

from msplatform.contracts.particle_events import PARTICLE_STATE_COLUMNS


def project_exit_observation_plan(interface: dict, facts: dict) -> dict:
    """Keep the deployed bracket, callback guard and terminal-scope declarations."""
    plan = dict(schema_version=1, role="multipole_mechanical_exit_observation", frame_id=interface["local_frame_id"],
        mechanical_exit_z_mm=facts['mechanical_exit_z_mm'], aperture_radius_mm=facts['aperture_radius_mm'],
        numerical_guard_z_mm=facts['numerical_guard_z_mm'], numerical_domain_end_z_mm=facts['numerical_domain_end_z_mm'],
        guard_offset_axial_cells=1, minimum_domain_extension_axial_cells=2, cell_z_mm=facts['cell_z_mm'],
        guard_implementation="native_callback_stop_inside_PA__no_absorbing_electrode",
        state_columns=PARTICLE_STATE_COLUMNS, crossing_event="mechanical_exit", terminal_event="terminal",
        native_bracket_events=["mechanical_exit_step_before", "mechanical_exit_step_after"],
        interpolation="actual_native_step_bracket_linear_state__no_handoff_extrapolation",
        terminal_state_scope="native_terminate_or_last_other_actions__not_exact_surface_contact",
        qualification="functional interface observation; numerical boundary convergence not established")
    return plan
