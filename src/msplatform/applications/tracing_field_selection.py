"""Read-only admission of one explicitly selected native SIMION FieldBundle."""
from __future__ import annotations
from msplatform.applications.assembly_fields import admit_split_field_facts
from msplatform.assembly.models.oa_tof.split_geometry import split_geometry_facts_if_selected

from msplatform.applications.capability_planning import compile_admitted_simion_geometry

import json
from collections.abc import Mapping
from typing import Any

from msplatform.adapters.simion.model_types import CompiledPreparedModel
from msplatform.adapters.simion.field_bank import field_bank

from msplatform.results.field_bundle_records import require_frontend_field_members
from msplatform.applications.field_admission import require_downstream_reuse
from msplatform.adapters.simion.field_identity import working_point_member_id
from msplatform.adapters.simion.prepared_model import model_geometry, require_prepared_model
from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model
from msplatform.adapters.simion.model_execution import validate_model_clock
from msplatform.adapters.simion.native_plans import plan_solve_fields
from msplatform.io.file_identity import canonical_json_sha256
from msplatform.results.artifacts import OpenedArtifact, open_artifact
from msplatform import assembly, components


def _json(value: Any) -> Any:
    """Compare exactly the persisted, finite JSON meaning including numeric keys."""
    return json.loads(json.dumps(value, allow_nan=False, sort_keys=True))


def admit_simion_field_reference(inputs: Mapping[str, Any], *, reference: Mapping[str, Any],
                                 clock_authority: Mapping[str, Any], expected_model: CompiledPreparedModel,
                                 field_numerics: Mapping[str, Any], artifact: OpenedArtifact | None = None) -> OpenedArtifact:
    """Verify frozen field identity and science, without writing or solving.

    The caller owns the native-source guard for the whole consumption lifetime.
    Explicitly missing, incomplete or mismatched assets fail; no recomputation is
    attempted. The originating implementation remains provenance of this field.
    """
    ref = reference
    if artifact is not None:
        if not isinstance(artifact, OpenedArtifact):
            raise ValueError('supplied field source must be an opened artifact')
        selected = artifact.reference
        if (selected['product_id'] != ref['product_id'] or any(
                str(selected['manifest'][key]).upper() != str(ref['manifest'][key]).upper() for key in ('bytes','sha256'))):
            raise ValueError('guarded field artifact differs from the frozen reference')
    selected = open_artifact(artifact if artifact is not None else ref, expected_kind='field_bundle')
    meta = selected.metadata
    if (meta.get('backend') != 'simion' or meta.get('field_status') != 'available'
            or meta.get('source_status') != 'not_requested'
            or meta.get('field_representation') not in (None, 'native_domain_composition', 'assembly_sampled_basis_with_collision_geometry', 'neutral_sampled_basis_with_collision_geometry', 'producer_owned_rf_ip_fractional_family')):
        raise ValueError('field reference must be a complete source-independent SIMION native field')
    providers = {name: components.resolve_component(request) for name, request in inputs['component_requests'].items()}
    instrument = assembly.assemble(inputs['composition'], providers, local_scope=inputs.get('local_scope'))
    split_facts = split_geometry_facts_if_selected(instrument)
    compiled = compile_admitted_simion_geometry(instrument, numerics=inputs['numerics']['geometry'], split_facts=split_facts)
    if compiled.frontend_geometry.get('role') == 'simion_neutral_multi_domain_collision_geometry':
        raise ValueError('explicit neutral multi-domain FieldBundle selection is not supported')
    from msplatform.contracts.pulse import field_reference_drive
    drive = field_reference_drive(inputs['drive'])
    drive.pop('clock_authority')
    drive['clock'].update(clock_epoch_id=clock_authority['clock_epoch_id'], authority_sha256=clock_authority['authority']['sha256'])
    provider_designs = split_facts.document['components'] if split_facts is not None else instrument.components_resolved
    requested = compile_admitted_prepared_model(compiled, provider_designs, drive=drive, physics=inputs['physics'], split_facts=split_facts)
    expected = require_prepared_model(expected_model)
    if _json(expected) != _json(require_prepared_model(requested)):
        raise ValueError('expected model differs from the frozen trace composition, drive, geometry or physics')
    geometry_role = expected['geometry']['frontend_geometry'].get('role')
    if geometry_role not in {'simion_split_oa_tof_geometry', 'simion_ip_mr_complete_geometry', 'simion_neutral_world_collision_geometry', 'simion_rf_ip_geometry'}:
        raise ValueError('explicit native field reference requires supported split or IP-MR geometry')
    actual = CompiledPreparedModel(selected.data_path('compiled_model').read_text(encoding='utf-8-sig'))
    document = require_prepared_model(actual)
    if (meta.get('model_identity_sha256') != document['model_identity_sha256']
            or meta.get('clock') != document['drive']['clock']):
        raise ValueError('field producer metadata differs from its compiled model or clock')
    if not isinstance(field_numerics, Mapping) or _json(field_numerics) != _json(inputs['numerics']['fields']):
        raise ValueError('field numerics argument differs from the frozen trace input')
    if geometry_role == 'simion_neutral_world_collision_geometry':
        if (field_numerics != {'mode': 'frozen_sampled_field'}
                or meta.get('field_representation') != 'neutral_sampled_basis_with_collision_geometry'):
            raise ValueError('neutral world requires its explicit frozen sampled field')
        if selected.producer.get('status') != 'success':
            raise ValueError('neutral world requires a successful published FieldBundle')
        from msplatform.applications.neutral_sampled_fields import admit_neutral_sampled_tracing_fields
        admitted = admit_neutral_sampled_tracing_fields(selected)
        if _json(require_prepared_model(admitted['model'])) != _json(document):
            raise ValueError('neutral field model differs from its admitted producer lineage')

        # The request is intentionally raw. Independently project it with the
        # same member authority as the publisher, never with the field's proof.
        from msplatform.applications.simion_operations import (
            _seal_neutral_geometry_for_publication, admit_published_neutral_layout,
        )
        from msplatform.applications.prepared_model_admission import compile_admitted_published_neutral_model
        projected = _seal_neutral_geometry_for_publication(compiled)
        current = compile_admitted_published_neutral_model(
            projected, instrument.components_resolved, drive=drive, physics=inputs['physics'],
            canonical_neutral_layout=admit_published_neutral_layout(projected),
        )
        if _json(require_prepared_model(current)) != _json(document):
            raise ValueError('neutral field model, drive or producer member projection differs from the current request')
        return selected
    if _json(document) != _json(expected):
        raise ValueError('field model, physical inputs, drive or clock differs from the requested model')
    if geometry_role == 'simion_rf_ip_geometry':
        from msplatform.adapters.simion.rf_fields import plan_rf_fields
        from msplatform.applications.field_admission import require_rf_reuse
        geometry = expected['geometry']['frontend_geometry']
        plan_rf_fields(expected_model, numerics=field_numerics)
        if meta.get('field_representation') != 'producer_owned_rf_ip_fractional_family':
            raise ValueError('RF-IP requires its original fractional field-family representation')
        if meta.get('family_producer_reference') is not None:
            raise ValueError('RF-IP borrowed family requires authenticated producer protection')
        spatial = meta.get('spatial_identity')
        if (not isinstance(spatial, dict) or spatial.get('role') != 'simion_rf_ip_fractional_spatial_identity'
                or spatial.get('identity_sha256') != canonical_json_sha256({k: v for k, v in spatial.items() if k != 'identity_sha256'})
                or spatial.get('physics') != expected['physics'] or spatial.get('numerics') != dict(field_numerics)
                or spatial.get('numerical_domains') != geometry['numerical_domains']
                or spatial.get('electrode_bindings') != geometry['electrode_bindings']):
            raise ValueError('RF-IP spatial operator differs from the requested model')
        declared = json.loads(selected.data_path('field_numerics').read_text(encoding='utf-8-sig'))
        if _json(declared) != _json(field_numerics):
            raise ValueError('RF-IP field numerics differ from the frozen trace input')
        require_rf_reuse(selected.reference, identity=spatial, geometry=geometry)
        return selected
    if geometry_role == 'simion_ip_mr_complete_geometry':
        if field_numerics != {'mode': 'frozen_sampled_field'}:
            raise ValueError('IP-MR sampled fields require explicit frozen_sampled_field numerics')
        if meta.get('field_representation') != 'assembly_sampled_basis_with_collision_geometry':
            raise ValueError('IP-MR requires its explicit sampled-basis field representation')
        from msplatform.applications.ip_mr_tracing_admission import admit_ip_mr_tracing_fields
        admitted = admit_ip_mr_tracing_fields(selected)
        if _json(require_prepared_model(admitted['model'])) != _json(expected):
            raise ValueError('admitted IP-MR field model differs from the frozen trace input')
        return selected
    if meta.get('field_representation') not in (None, 'native_domain_composition'):
        raise ValueError('split TOF requires its native-domain field representation')
    read = lambda name: json.loads(selected.data_path(name).read_text(encoding='utf-8-sig'))
    if _json(read('field_numerics')) != _json(field_numerics):
        raise ValueError('field numerics differ from the requested trace input')
    numerical = dict(field_numerics)
    convergence = numerical.pop('downstream_convergence_v', None)
    expected_design = plan_solve_fields(expected_model, numerics=numerical,
        field_facts=admit_split_field_facts(expected_model, rf_reference_voltage_v=numerical.get("rf_reference_voltage_v")))['field_design']
    design = read('field_design')
    if _json(design) != _json(expected_design):
        raise ValueError('field working-point design differs from the requested model and numerics')
    domains = [row['domain_id'] for row in expected_design['domains']]
    if _json(read('field_bank')) != _json(field_bank(expected_design, domains)):
        raise ValueError('field bank differs from the complete expected working-point design')
    require_frontend_field_members(selected, domains=domains,
        members={working_point_member_id(point) for point in expected_design['working_points']})
    identity = meta.get('downstream_identity')
    if not isinstance(identity, dict) or not isinstance(identity.get('identity_sha256'), str):
        raise ValueError('field bundle lacks the downstream spatial identity')
    unhashed = {key: value for key, value in identity.items() if key != 'identity_sha256'}
    if identity['identity_sha256'] != canonical_json_sha256(unhashed) or identity.get('convergence_v') != convergence:
        raise ValueError('downstream identity or convergence differs from the inputs')
    specs = {row['role']: row for row in model_geometry(expected_model).downstream_specs}
    expected_physical = {role: dict(template_variables=spec['template_variables'],
        grid={key: spec['native_instance'][key] for key in ('nx','ny','nz')}) for role, spec in specs.items()}
    if _json(identity.get('physical_inputs')) != _json(expected_physical):
        raise ValueError('downstream geometry or numerical grid differs from the model')
    require_downstream_reuse(selected, identity)
    for key in ('downstream_audit','workbench','zero_particle_format_control','clock_authority','instrument_epoch'):
        selected.data_path(key)
    workbench = selected.data_path('workbench')
    if selected.data_path('zero_particle_format_control').resolve() != workbench.with_suffix('.fly2').resolve():
        raise ValueError('field workbench zero-particle control differs')
    clocks = dict(contract=selected.data_record('clock_authority'), authority=selected.data_record('instrument_epoch'),
                  data_root=str(selected.data_path('clock_authority').parent))
    validate_model_clock(expected, clocks)
    return selected
