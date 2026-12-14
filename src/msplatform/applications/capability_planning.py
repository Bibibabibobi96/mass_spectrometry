"""Bind current Assembly, solver and source-authority planners without executing."""

import copy
from collections.abc import Mapping


def compile_admitted_simion_geometry(instrument, *, numerics, split_facts=None):
    """Admit the current Assembly before its solver-specific geometry translation."""
    from msplatform.assembly.model import Assembly, require_current_composition
    from msplatform.contracts.machine_contracts import ContractError
    from msplatform.adapters.simion.geometry_compiler import compile_assembly_geometry

    if not isinstance(instrument, Assembly):
        raise ContractError("SIMION geometry compilation requires an explicitly assembled design")
    plan = instrument.composition_plan
    require_current_composition({'composition_plan': plan})
    representation = numerics.get('representation') if isinstance(numerics, Mapping) else None
    if representation in ('neutral_world_collision', 'neutral_multi_domain_collision'):
        from msplatform.adapters.simion import generic_geometry
        from msplatform.assembly.factory import assembly_geometry_members

        if representation == 'neutral_world_collision':
            generic_geometry.validate_neutral_world_numerics(numerics)
            render = generic_geometry._compile_generic_from_members
        else:
            generic_geometry.validate_neutral_multi_domain_numerics(numerics)
            render = generic_geometry._compile_multi_from_members
        # Member traversal revalidates the complete canonical layout, component sources,
        # local-to-world poses and provider connection obligations before projection.
        snapshot = dict(composition_plan=plan, components_resolved=instrument.components_resolved,
                        components_source=instrument.components_source)
        members = assembly_geometry_members(snapshot)
        return render(snapshot, numerics=numerics, members=members)
    selected = plan['scope']['instance_ids']
    families = {plan['components'][name]['component_id'] for name in selected}
    if (len(selected) == len(families) and families in (
            {'orthogonal_accelerator', 'multi_reflection_tof'},
            {'ion_processor', 'multi_reflection_tof'},
            {'rf_multipole_ion_optics', 'ion_processor', 'multi_reflection_tof'})):
        from msplatform.applications.mr_geometry_admission import compile_admitted_mr_geometry
        return compile_admitted_mr_geometry(instrument, numerics=copy.deepcopy(dict(numerics)))
    if families in ({'orthogonal_accelerator'}, {'rf_multipole_ion_optics'}):
        fresh = Assembly(plan, instrument.components)
        if families == {'orthogonal_accelerator'}:
            from msplatform.adapters.simion.oa_compiler import compile_independent_accelerators as independent
            components = {name: fresh.components_resolved[name] for name in selected}
        else:
            from msplatform.adapters.simion.rf_compiler import compile_independent_multipoles as independent
            components = fresh.components_resolved
        canonical = fresh.composition_plan
        return independent(dict(composition_plan=canonical, components_resolved=components),
                           numerics=copy.deepcopy(dict(numerics)), canonical_plan=canonical)
    rf_ip = families == {'rf_multipole_ion_optics', 'ion_processor'}
    if len(selected) != 2 or not (rf_ip or families == {'rf_multipole_ion_optics', 'orthogonal_accelerator'}):
        return compile_assembly_geometry(instrument, numerics=numerics, split_facts=split_facts)
    # Revalidate provider sources, exact interfaces and the canonical parent layout before translating.
    fresh = Assembly(plan, instrument.components)
    inputs = dict(plan=fresh.composition_plan, components=fresh.components_resolved,
                  sources=fresh.components_source, numerics=copy.deepcopy(dict(numerics)))
    from msplatform.components.rf_multipole.electrode_topology import build_electrode_topology

    if rf_ip:
        from msplatform.assembly.connection import resolve_rf_ip_connection
        from msplatform.adapters.simion.ip_compiler import compile_ip_assembly_geometry

        rf, ip = resolve_rf_ip_connection(inputs['plan'])
        return compile_ip_assembly_geometry(**inputs, rf_ip=(rf, ip),
            topology=build_electrode_topology(inputs['components'][rf]))
    from functools import partial
    from msplatform.assembly.connection import resolve_rf_oa_connection
    from msplatform.adapters.simion.rf_oa_compiler import compile_rf_oa_geometry
    from msplatform.components.orthogonal_accelerator.geometry_members import iter_geometry_members
    from msplatform.components.rf_multipole.geometry_members import contains_point

    rf, oa = resolve_rf_oa_connection(inputs['plan'])
    if set(inputs['components']) != {rf, oa}:
        raise ValueError("joint geometry requires exactly one RF and one OA")
    rf_design = inputs['components'][rf]
    topology = build_electrode_topology(rf_design)
    return compile_rf_oa_geometry(**inputs, rf=rf, oa=oa, topology=topology,
        members=iter_geometry_members(inputs['components'][oa]),
        rf_contains=partial(contains_point, rf_design, admitted_topology=topology))


def _plan_geometry_build(compiled, *, run_directory, seed_record, native_path_resource):
    from msplatform.adapters.simion.geometry_plan import plan_geometry_build
    from msplatform.applications.simion_operations import admit_published_neutral_layout

    canonical_layout = admit_published_neutral_layout(compiled)
    members = None
    geometry = compiled.frontend_geometry
    if (geometry.get('role') in {'simion_neutral_world_collision_geometry',
                                 'simion_neutral_multi_domain_collision_geometry'}
            and 'producer_validated_members' not in geometry):
        from msplatform.assembly.factory import assembly_geometry_members

        snapshot = copy.deepcopy(geometry['source_snapshot'])
        members = assembly_geometry_members(snapshot)
        canonical_layout = snapshot['composition_plan']
    return plan_geometry_build(compiled, run_directory=run_directory, seed_record=seed_record,
        native_path_resource=native_path_resource, canonical_neutral_layout=canonical_layout,
        admitted_neutral_members=members)


def plan_simion_geometry(assembly, *, numerics):
    from msplatform.assembly.models.oa_tof.split_geometry import split_geometry_facts_if_selected

    return compile_admitted_simion_geometry(assembly, numerics=numerics, split_facts=split_geometry_facts_if_selected(assembly))


def plan_simion_model(compiled, components_resolved, *, drive, physics):
    from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model
    from msplatform.assembly.models.oa_tof.split_geometry import split_geometry_facts_if_selected

    facts = split_geometry_facts_if_selected(dict(composition_plan=compiled.frontend_geometry.get("composition_plan", {}),
                                                 components_resolved=components_resolved))
    return compile_admitted_prepared_model(compiled, components_resolved, drive=drive, physics=physics, split_facts=facts)


def plan_simion_fields(model, *, numerics, **options):
    from msplatform.applications.assembly_fields import admit_split_field_facts
    from msplatform.adapters.simion.assembly_fields import plan_fields_execution

    return plan_fields_execution(model, numerics=numerics, field_facts=admit_split_field_facts(
        model, rf_reference_voltage_v=numerics.get("rf_reference_voltage_v")), **options)


def select_native_capability_plan(operation: str, result: dict):
    """Select the producer-owned technical plan and the science it must admit."""
    if operation == "compile_assembly":
        from msplatform.assembly import assemble
        validator, scope = assemble, "complete_parent_mechanical_layout"
    elif operation == "compile_geometry":
        validator = plan_simion_geometry
        scope = "native_geometry_specifications_not_built"
    elif operation == "prepare_model":
        validator = plan_simion_model
        scope = "pure_drive_physics_binding_not_native_preparation"
        result["execution_prerequisites"] = ["published_geometry", "verified_clock_records", "execution_owner_and_stage_policy", "explicit_SIMION"]
    elif operation == "solve_fields":
        validator, scope = plan_simion_fields, "actual_field_operation_plan_not_solved"
        result["execution_prerequisites"] = ["published_prepared_model", "verified_payload_records", "execution_owner_and_stage_policy", "explicit_SIMION"]
    elif operation == "trace":
        from msplatform.applications.simion_tracing_plan import plan_tracing_execution
        validator, scope = plan_tracing_execution, "whole_unit_tracing_plan_not_Fly"
        result["execution_prerequisites"] = ["published_FieldBundle", "verified_original_source_and_clock", "execution_owner_and_stage_policy", "explicit_SIMION"]
        result["limitations"] = ["incomplete_units_replay_whole_not_process_checkpoint_resume"]
    elif operation == "build_geometry":
        validator, scope = _plan_geometry_build, "actual_native_geometry_operation_plan_not_built"
        result["execution_prerequisites"] = ["actual_seed_and_native_resource_records", "execution_owner_and_stage_policy", "explicit_SIMION"]
    elif operation == "build_comsol_geometry":
        from msplatform.applications.comsol_tracing import resolve_geometry_request
        validator, scope = resolve_geometry_request, "canonical_assembly_geometry_request_not_built"
        result["execution_prerequisites"] = ["execution_owner_and_stage_policy", "explicit_COMSOL_and_MATLAB", "native_save_and_fresh_reopen"]
        result["limitations"] = ["geometry_only_no_fields_or_scientific_qualification"]
    elif operation == "build_ei_model":
        from msplatform.components.apertured_tube_electron_impact_ion_source.resolve_contract import resolve_ei_build_request
        validator, scope = resolve_ei_build_request, "resolved_EI_build_only_request_not_native_model"
        result["execution_prerequisites"] = ["execution_owner_and_stage_policy", "explicit_COMSOL_and_MATLAB", "native_save_and_fresh_reopen"]
        result["limitations"] = ["unsolved_collision_counting_model_not_heavy_ion_source_or_scientific_qualification"]
    else:
        return None
    return validator, scope


def validate_native_trace_plan(validator, arguments, *, _hs1_source=None):
    """Bind the application-owned admissions only after public argument validation."""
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
    if _hs1_source is not None:
        from functools import partial
        from msplatform.applications.ip_hs1_admission import _prepare_ip_hs1
        prepare_rf_ip_hs1 = partial(_prepare_ip_hs1, role='simion_rf_ip_geometry', _source=_hs1_source)
        prepare_ip_mr_hs1 = partial(_prepare_ip_hs1, role='simion_ip_mr_complete_geometry', _source=_hs1_source)
    return validator(**arguments, birth_authority_validator=validate_birth_authority,
                     discovery_resolver=resolve_discovery_selection,
                     neutral_field_admission=admit_neutral_sampled_tracing_fields,
                     ip_mr_field_admission=admit_ip_mr_tracing_fields,
                     focus_authority_validator=validate_focus_authority,
                     rf_ip_hs1_admission=prepare_rf_ip_hs1, ip_mr_hs1_admission=prepare_ip_mr_hs1,
                     neutral_ip_hs1_admission=prepare_neutral_ip_hs1)
