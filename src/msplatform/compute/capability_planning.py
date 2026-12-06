"""Pure capability calls with caller-selected science and technology planners."""

from msplatform import components as component_catalog


def select_capability_plan(operation: str, result: dict):
    """Select the actual generic (non-native) capability planner."""
    if operation == "resolve_component":
        validator, scope = component_catalog.resolve_component, "provider_scientific_document_and_component_interface"
    elif operation == "trace_reference":
        from msplatform.tracing import preflight
        validator, scope = preflight, "actual_reference_field_tracer_species_and_numerics_combination_not_execution"
    elif operation == "export_cad":
        from msplatform.compute.cad import plan_step_export
        validator, scope = plan_step_export, "complete_physical_STEP_member_projection_not_exported"
        result["execution_prerequisites"] = ["cad-step_optional_dependencies", "execution_owner_and_stage_policy", "actual_STEP_export_and_reopen"]
    elif operation == "solve_axisymmetric_gas_flow":
        from msplatform.components.dual_cone_tandem_quadrupole.gas_flow_request import resolve_gas_flow_request
        validator, scope = resolve_gas_flow_request, "validated_gas_flow_inputs_not_solved"
        result["execution_prerequisites"] = ["execution_owner_and_stage_policy", "explicit_COMSOL_CFD_and_MATLAB"]
        result["limitations"] = ["prototype_axisymmetric_empty_enclosure_gas_flow_not_ion_transport_or_scientific_qualification"]
    elif operation == "build_wehnelt_model":
        from msplatform.components.transverse_helical_filament_wehnelt_electron_gun.build_request import resolve_wehnelt_build_request
        validator, scope = resolve_wehnelt_build_request, "resolved_Wehnelt_build_only_request_not_native_model"
        result["execution_prerequisites"] = ["execution_owner_and_stage_policy", "explicit_COMSOL_and_MATLAB", "native_save_and_fresh_reopen"]
        result["limitations"] = ["unsolved_thermal_electron_model_not_beam_current_or_scientific_qualification"]
    else:
        return None
    return validator, scope
