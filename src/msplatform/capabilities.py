"""Pure capability planning over canonical domain and backend operations.

Importing this module does not discover tools, open models, or create a workspace.
Scientific defaults are visible in versioned examples, not inferred here.
"""
from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any

from msplatform import assembly as assembly_domain
from msplatform import components as component_catalog
from msplatform.backends import simion as simion_backend
from msplatform.contracts.machine_contracts import ContractError


def _resolved_view(value: Any) -> dict[str, Any]:
    design = value.resolved_design
    interface = value.assembly_interface
    identity = design.get("identity", {})
    return {
        "component_id": value.provider_id,
        "project_id": interface.get("project_id", identity.get("project_id")),
        "variant_id": interface.get("variant_id", design.get("variant_id", identity.get("structural_variant_id"))),
        "structural_variant_id": identity.get("structural_variant_id", design.get("variant_id")),
        "radial_order_n": identity.get("radial_order_n"),
        "electrode_count": identity.get("electrode_count"),
        "model_id": design.get("model_id", design.get("role")),
        "identity_source": "actual_validated_provider_output",
        "implementation": value.__class__.__module__ + "." + value.__class__.__qualname__,
    }


def _component_views(operation: str, arguments: Mapping[str, Any], validated: Any) -> list[dict[str, Any]]:
    from msplatform.components.model import ResolvedComponent
    from msplatform.assembly.model import Assembly
    if isinstance(validated, ResolvedComponent):
        return [_resolved_view(validated)]
    if isinstance(validated, Assembly):
        return [_resolved_view(value) for _, value in sorted(validated.components.items())]
    assembly = arguments.get("assembly")
    if isinstance(assembly, Assembly):
        return [_resolved_view(value) for _, value in sorted(assembly.components.items())]
    if operation == "resolve_component":
        request = arguments.get("request")
        if isinstance(request, Mapping) and isinstance(request.get("provider_id"), str):
            design = request.get("design", {})
            identity = design.get("identity", {}) if isinstance(design, Mapping) else {}
            requirements = design.get("requirements", {}) if isinstance(design, Mapping) else {}
            return [{"component_id": request["provider_id"],
                     "project_id": identity.get("project_id"),
                     "variant_id": requirements.get("variant_id", identity.get("structural_variant_id")),
                     "model_id": None, "identity_source": "requested_but_not_successfully_resolved",
                     "implementation": "msplatform.components.catalog.resolve_component"}]
    if operation == "trace_reference" and isinstance(arguments.get("recipe"), Mapping):
        assembly = arguments["recipe"].get("assembly", {})
        field = arguments["recipe"].get("field_source", {})
        return [{"component_id": value, "project_id": value,
                 "variant_id": field.get("variant_id"), "model_id": field.get("model_id", field.get("kind")),
                 "identity_source": "actual_validated_reference_contract",
                 "implementation": "msplatform.tracing.preflight"}
                for value in assembly.get("component_ids", [])]
    if operation in {"build_ei_model", "build_wehnelt_model"} and isinstance(arguments.get("baseline"), Mapping):
        baseline = arguments["baseline"]
        source = "actual_validated_component_baseline" if validated is not None else "requested_but_rejected_baseline"
        return [{"component_id": baseline.get("project_id"), "project_id": baseline.get("project_id"),
                 "variant_id": None, "model_id": baseline.get("model_id"), "identity_source": source,
                 "implementation": "msplatform.backends.comsol." + ("ei_model" if operation == "build_ei_model" else "wehnelt_model")}]
    if operation == "solve_axisymmetric_gas_flow" and isinstance(validated, Mapping):
        return [{"component_id": validated["project_id"], "project_id": validated["project_id"],
                 "variant_id": None, "model_id": validated["model_id"],
                 "identity_source": "actual_validated_gas_flow_request",
                 "implementation": "msplatform.backends.comsol.gas_flow.resolve_gas_flow_request"}]
    return []


def _combination(operation: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
    if operation == "trace_reference":
        recipe = arguments["recipe"]
        field = recipe.get("field_source", {})
        gas = recipe.get("gas_environment", {})
        return {"field_source": field.get("kind"), "field_model_id": field.get("model_id"),
                "particle_tracer": recipe.get("particle_tracer"),
                "species_kind": sorted({row.get("species_kind") for row in recipe.get("species", [])}),
                "collision_model": gas.get("collision_model"),
                "time_dependence": field.get("time_dependence"),
                "key_options": sorted(recipe.get("numerics", {}))}
    if operation == "trace":
        propagation = arguments.get("propagation", {})
        dynamics = propagation.get("dynamics", {}) if isinstance(propagation, Mapping) else {}
        return {"field_source": "published_FieldBundle", "particle_tracer": "simion",
                "species_kind": "validated_by_actual_native_planner",
                "collision_model": dynamics.get("collisions"),
                "time_dependence": "validated_model_and_drive", "key_options": sorted(arguments)}
    if operation in {"build_ei_model", "build_wehnelt_model"}:
        baseline = arguments.get("baseline", {})
        return {"field_source": "build_only_no_field_execution", "particle_tracer": "not_applicable",
                "species_kind": ["electron"], "collision_model": baseline.get("ionization", {}).get("collision_detection", "not_applicable"),
                "time_dependence": "not_applicable", "key_options": sorted(arguments)}
    return {"field_source": "not_applicable", "particle_tracer": "not_applicable",
            "species_kind": "not_applicable", "collision_model": "not_applicable",
            "time_dependence": "not_applicable", "key_options": sorted(arguments)}


def capabilities(request: Mapping[str, Any], *, environment: Mapping[str, Any] | None = None) -> dict:
    """Validate one actual request using pure compilers/planners, never execute.

    Planning arguments are explicitly not the execution API signature. An
    accepted plan does not authenticate published artifacts, tools, licenses,
    native completion, GUI inspection, precision or scientific qualification.
    Environment is an explicit caller observation, never discovered here.
    """
    import inspect

    if (not isinstance(request, Mapping) or set(request) != {"schema_version", "operation", "arguments"}
            or type(request["schema_version"]) is not int or request["schema_version"] != 1
            or not isinstance(request["operation"], str) or not isinstance(request["arguments"], Mapping)):
        raise ContractError("capability query requires version1 operation and explicit arguments")
    environment_status = "not_supplied"
    if environment is not None:
        if (not isinstance(environment, Mapping) or set(environment) != {"schema_version", "tools"}
                or type(environment["schema_version"]) is not int or environment["schema_version"] != 1
                or not isinstance(environment["tools"], Mapping)):
            raise ContractError("environment requires version1 explicit tool observations")
        for name, observation in environment["tools"].items():
            if (not isinstance(name, str) or not name or not isinstance(observation, Mapping)
                    or type(observation.get("available")) is not bool):
                raise ContractError("tool availability must be explicitly observed boolean")
        environment_status = ("incomplete" if not environment["tools"] else "declared_unavailable"
            if any(not row["available"] for row in environment["tools"].values()) else "declared_available")
    operation, arguments = request["operation"], dict(request["arguments"])
    result = dict(schema_version=1, operation=operation, contract_status="unsupported",
                  software_scope="not_validated", query_scope="compile_or_plan_only_not_execution_signature",
                  environment_status=environment_status, environment=copy.deepcopy(environment),
                  environment_compatibility="not_validated", execution_readiness="not_assessed",
                  native_qualification="not_granted", missing_arguments=[], reason=None,
                  execution_prerequisites=[], limitations=[], component_views=[], combination={})

    def step_projection(assembly, *, format, options):
        from msplatform.exporters.operations import _validate_step_export_options
        from msplatform.components.geometry_members import assembly_geometry_members
        _validate_step_export_options(assembly, format, options)
        from msplatform.components.cad_geometry import _validate_shape
        members = assembly_geometry_members(dict(composition_plan=assembly.composition_plan,
                                                components_resolved=assembly.components_resolved,
                                                components_source=assembly.components_source))
        for member in members:
            _validate_shape(member['shape'], surface=member['representation_role'] == 'ideal_surface')
        return members

    if operation == "resolve_component":
        validator, scope = component_catalog.resolve_component, "provider_scientific_document_and_component_interface"
    elif operation == "compile_assembly":
        validator, scope = assembly_domain.assemble, "complete_parent_mechanical_layout"
    elif operation == "compile_geometry":
        validator, scope = simion_backend.compile_geometry, "native_geometry_specifications_not_built"
    elif operation == "prepare_model":
        from msplatform.backends.simion.model import compile_prepared_model
        validator, scope = compile_prepared_model, "pure_drive_physics_binding_not_native_preparation"
        result["execution_prerequisites"] = ["published_geometry", "verified_clock_records", "execution_owner_and_stage_policy", "explicit_SIMION"]
    elif operation == "solve_fields":
        from msplatform.backends.simion.field_execution import plan_fields_execution
        validator, scope = plan_fields_execution, "actual_field_operation_plan_not_solved"
        result["execution_prerequisites"] = ["published_prepared_model", "verified_payload_records", "execution_owner_and_stage_policy", "explicit_SIMION"]
    elif operation == "trace_reference":
        from msplatform.tracing import preflight
        validator, scope = preflight, "actual_reference_field_tracer_species_and_numerics_combination_not_execution"
    elif operation == "trace":
        from msplatform.backends.simion.tracing_execution import plan_tracing_execution
        validator, scope = plan_tracing_execution, "whole_unit_tracing_plan_not_Fly"
        result["execution_prerequisites"] = ["published_FieldBundle", "verified_original_source_and_clock", "execution_owner_and_stage_policy", "explicit_SIMION"]
        result["limitations"] = ["incomplete_units_replay_whole_not_process_checkpoint_resume"]
    elif operation == "export_cad":
        validator, scope = step_projection, "complete_physical_STEP_member_projection_not_exported"
        result["execution_prerequisites"] = ["cad-step_optional_dependencies", "execution_owner_and_stage_policy", "actual_STEP_export_and_reopen"]
    elif operation == "build_geometry":
        from msplatform.backends.simion.native_plans import plan_geometry_build
        validator, scope = plan_geometry_build, "actual_native_geometry_operation_plan_not_built"
        result["execution_prerequisites"] = ["actual_seed_and_native_resource_records", "execution_owner_and_stage_policy", "explicit_SIMION"]
    elif operation == "build_comsol_geometry":
        from msplatform.backends.comsol.geometry_execution import resolve_geometry_request
        validator, scope = resolve_geometry_request, "canonical_assembly_geometry_request_not_built"
        result["execution_prerequisites"] = ["execution_owner_and_stage_policy", "explicit_COMSOL_and_MATLAB", "native_save_and_fresh_reopen"]
        result["limitations"] = ["geometry_only_no_fields_or_scientific_qualification"]
    elif operation == "build_ei_model":
        from msplatform.backends.comsol.ei_model import resolve_ei_build_request
        validator, scope = resolve_ei_build_request, "resolved_EI_build_only_request_not_native_model"
        result["execution_prerequisites"] = ["execution_owner_and_stage_policy", "explicit_COMSOL_and_MATLAB", "native_save_and_fresh_reopen"]
        result["limitations"] = ["unsolved_collision_counting_model_not_heavy_ion_source_or_scientific_qualification"]
    elif operation == "solve_axisymmetric_gas_flow":
        from msplatform.backends.comsol.gas_flow import resolve_gas_flow_request
        validator, scope = resolve_gas_flow_request, "validated_gas_flow_inputs_not_solved"
        result["execution_prerequisites"] = ["execution_owner_and_stage_policy", "explicit_COMSOL_CFD_and_MATLAB"]
        result["limitations"] = ["prototype_axisymmetric_empty_enclosure_gas_flow_not_ion_transport_or_scientific_qualification"]
    elif operation == "build_wehnelt_model":
        from msplatform.backends.comsol.wehnelt_model import resolve_wehnelt_build_request
        validator, scope = resolve_wehnelt_build_request, "resolved_Wehnelt_build_only_request_not_native_model"
        result["execution_prerequisites"] = ["execution_owner_and_stage_policy", "explicit_COMSOL_and_MATLAB", "native_save_and_fresh_reopen"]
        result["limitations"] = ["unsolved_thermal_electron_model_not_beam_current_or_scientific_qualification"]
    else:
        result["reason"] = "No pure planning adapter for this requested operation; no execution was attempted"
        return result
    signature = inspect.signature(validator)
    required = [name for name, parameter in signature.parameters.items()
                if parameter.default is inspect.Parameter.empty
                and parameter.kind not in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)]
    missing = [name for name in required if name not in arguments]
    result["validator"] = validator.__module__ + "." + validator.__qualname__
    if missing:
        result.update(contract_status="insufficient_request", missing_arguments=missing,
                      reason="Actual pure validator arguments are required; no records or paths were fabricated")
        return result
    validated = None
    try:
        signature.bind(**arguments)
        validated = validator(**arguments)
    except (ValueError, TypeError, KeyError, OSError) as error:
        result.update(contract_status="rejected", reason=dict(type=type(error).__name__, message=str(error)),
                      component_views=_component_views(operation, arguments, None),
                      combination=_combination(operation, arguments))
        return result
    result.update(contract_status="accepted", software_scope=scope,
                  component_views=_component_views(operation, arguments, validated),
                  combination=_combination(operation, arguments))
    return result
