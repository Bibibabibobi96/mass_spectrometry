"""Resolve the actual existing planners behind public capability preflight."""

from msplatform import assembly as assembly_domain
from msplatform import components as component_catalog
from msplatform.adapters.simion.geometry_compiler import compile_assembly_geometry
from msplatform.assembly.models.oa_tof.split_geometry import split_geometry_facts_if_selected


def _compile_admitted_geometry(assembly, *, numerics):
    return compile_assembly_geometry(assembly, numerics=numerics,
        split_facts=split_geometry_facts_if_selected(assembly))


def _prepare_admitted_model(compiled, components_resolved, *, drive, physics):
    from msplatform.adapters.simion.prepared_model import compile_prepared_model
    facts = split_geometry_facts_if_selected(dict(composition_plan=compiled.frontend_geometry.get("composition_plan", {}),
        components_resolved=components_resolved))
    return compile_prepared_model(compiled, components_resolved, drive=drive, physics=physics, split_facts=facts)



def _plan_admitted_fields(model, *, numerics, **options):
    from msplatform.applications.assembly_fields import admit_split_field_facts
    from msplatform.adapters.simion.assembly_fields import plan_fields_execution
    return plan_fields_execution(model, numerics=numerics, field_facts=admit_split_field_facts(model,
        rf_reference_voltage_v=numerics.get("rf_reference_voltage_v")), **options)


def select_capability_plan(operation: str, result: dict):
    """Select the real validator and describe its scope and prerequisites."""
    if operation == "resolve_component":
        validator, scope = component_catalog.resolve_component, "provider_scientific_document_and_component_interface"
    elif operation == "compile_assembly":
        validator, scope = assembly_domain.assemble, "complete_parent_mechanical_layout"
    elif operation == "compile_geometry":
        validator, scope = _compile_admitted_geometry, "native_geometry_specifications_not_built"
    elif operation == "prepare_model":
        validator, scope = _prepare_admitted_model, "pure_drive_physics_binding_not_native_preparation"
        result["execution_prerequisites"] = ["published_geometry", "verified_clock_records", "execution_owner_and_stage_policy", "explicit_SIMION"]
    elif operation == "solve_fields":
        validator, scope = _plan_admitted_fields, "actual_field_operation_plan_not_solved"
        result["execution_prerequisites"] = ["published_prepared_model", "verified_payload_records", "execution_owner_and_stage_policy", "explicit_SIMION"]
    elif operation == "trace_reference":
        from msplatform.tracing import preflight
        validator, scope = preflight, "actual_reference_field_tracer_species_and_numerics_combination_not_execution"
    elif operation == "trace":
        from msplatform.adapters.simion.tracing_execution import plan_tracing_execution
        validator, scope = plan_tracing_execution, "whole_unit_tracing_plan_not_Fly"
        result["execution_prerequisites"] = ["published_FieldBundle", "verified_original_source_and_clock", "execution_owner_and_stage_policy", "explicit_SIMION"]
        result["limitations"] = ["incomplete_units_replay_whole_not_process_checkpoint_resume"]
    elif operation == "export_cad":
        from msplatform.compute.cad import plan_step_export
        validator, scope = plan_step_export, "complete_physical_STEP_member_projection_not_exported"
        result["execution_prerequisites"] = ["cad-step_optional_dependencies", "execution_owner_and_stage_policy", "actual_STEP_export_and_reopen"]
    elif operation == "build_geometry":
        from msplatform.adapters.simion.geometry_plan import plan_geometry_build
        validator, scope = plan_geometry_build, "actual_native_geometry_operation_plan_not_built"
        result["execution_prerequisites"] = ["actual_seed_and_native_resource_records", "execution_owner_and_stage_policy", "explicit_SIMION"]
    elif operation == "build_comsol_geometry":
        from msplatform.adapters.comsol.geometry_execution import resolve_geometry_request
        validator, scope = resolve_geometry_request, "canonical_assembly_geometry_request_not_built"
        result["execution_prerequisites"] = ["execution_owner_and_stage_policy", "explicit_COMSOL_and_MATLAB", "native_save_and_fresh_reopen"]
        result["limitations"] = ["geometry_only_no_fields_or_scientific_qualification"]
    elif operation == "build_ei_model":
        from msplatform.adapters.comsol.ei_model import resolve_ei_build_request
        validator, scope = resolve_ei_build_request, "resolved_EI_build_only_request_not_native_model"
        result["execution_prerequisites"] = ["execution_owner_and_stage_policy", "explicit_COMSOL_and_MATLAB", "native_save_and_fresh_reopen"]
        result["limitations"] = ["unsolved_collision_counting_model_not_heavy_ion_source_or_scientific_qualification"]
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


def validate_capability_plan(operation, validator, arguments):
    """Invoke the selected pure planner with the current source admissions."""
    if operation == "trace":
        if {"birth_authority_validator", "discovery_resolver", "neutral_field_admission", "ip_mr_field_admission",
            "focus_authority_validator", "rf_ip_hs1_admission", "ip_mr_hs1_admission",
            "neutral_ip_hs1_admission"} & arguments.keys():
            raise ValueError("trace planning uses the registered producer admissions")
        from msplatform.applications.native_tracing_admission import resolve_discovery_selection, validate_birth_authority
        from msplatform.applications.ip_hs1_admission import (
            prepare_ip_mr_hs1, prepare_neutral_ip_hs1, prepare_rf_ip_hs1,
        )
        from msplatform.applications.neutral_sampled_fields import admit_neutral_sampled_tracing_fields
        from msplatform.applications.ip_mr_tracing_admission import admit_ip_mr_tracing_fields
        from msplatform.applications.oa_focus_model import validate_focus_authority
        return validator(**arguments, birth_authority_validator=validate_birth_authority,
                              discovery_resolver=resolve_discovery_selection,
                              neutral_field_admission=admit_neutral_sampled_tracing_fields,
                              ip_mr_field_admission=admit_ip_mr_tracing_fields,
                              focus_authority_validator=validate_focus_authority,
                              rf_ip_hs1_admission=prepare_rf_ip_hs1, ip_mr_hs1_admission=prepare_ip_mr_hs1,
                              neutral_ip_hs1_admission=prepare_neutral_ip_hs1)
    return validator(**arguments)
