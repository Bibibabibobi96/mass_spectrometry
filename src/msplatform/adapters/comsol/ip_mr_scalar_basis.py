"""Project a verified complete IP–MR model into explicit stationary unit bases.

This is input planning only: no field is solved, sampled, bound or qualified.
"""
from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any

from msplatform.assembly.model import Assembly
from msplatform.assembly.ip_mr_scalar_basis import project_ip_mr_basis_vectors
from msplatform.adapters.comsol.assembly_electrostatic_model import validate_request
from msplatform.adapters.comsol.assembly_geometry import project_assembly_geometry
from msplatform.io.file_identity import canonical_json_sha256
from msplatform.backends.simion.ip_model import compile_ip_mr_model
from msplatform.adapters.simion.prepared_model import model_geometry, require_prepared_model


def project_ip_mr_scalar_basis(model: Any, *, assembly: Assembly, projection: Mapping[str, Any],
                               operator: Mapping[str, Any]) -> dict[str, Any]:
    """Build explicit carrier, unit-IP and optional full-amplitude RF requests.

    IP coefficients are the corresponding volts returned by the existing
    ``model_drive.evaluate_at`` consumer, not a separately evaluated schedule.
    The RF coefficient is the dimensionless waveform of its one signature.
    """
    if not isinstance(assembly, Assembly): raise TypeError('complete Assembly required')
    assembly = Assembly(assembly.composition_plan, assembly.components)
    document = require_prepared_model(model)
    geometry = model_geometry(model)
    if geometry.frontend_geometry.get('role') != 'simion_ip_mr_complete_geometry':
        raise ValueError('complete IP–MR model required')
    plan = assembly.composition_plan
    if geometry.frontend_geometry['composition_plan'] != plan or geometry.components_resolved != assembly.components_resolved:
        raise ValueError('model and Assembly physical geometry differ')
    for name, component in assembly.components.items():
        identity=geometry.provider_content_identities[name]
        expected=dict(resolved_content_sha256=canonical_json_sha256(component.resolved_design).lower(),
                      component_interface_sha256=canonical_json_sha256(component.assembly_interface).lower(),
                      source_content_sha256=canonical_json_sha256(component.source_design).lower())
        if identity != expected: raise ValueError('model and Assembly component source identities differ: '+name)
    source_drive=copy.deepcopy(document['drive'])
    # Model compilation derives this field; compare its re-derived value below.
    source_drive['ip_schedule'].pop('native_timing')
    rebuilt=compile_ip_mr_model(geometry,assembly.components_resolved,drive=source_drive,physics=document['physics'])
    if require_prepared_model(rebuilt) != document:
        raise ValueError('prepared model is not the canonical source-derived model')
    if not isinstance(projection,Mapping) or 'outer_box_mm' not in projection:
        raise ValueError('explicit COMSOL Assembly projection required')
    snapshot=dict(composition_plan=plan,components_resolved=assembly.components_resolved,components_source=assembly.components_source)
    if canonical_json_sha256(dict(projection)).lower() != canonical_json_sha256(project_assembly_geometry(snapshot,outer_box_mm=projection['outer_box_mm'])).lower():
        raise ValueError('COMSOL projection differs from the canonical Assembly')
    if not isinstance(operator,Mapping) or set(operator) != {'relative_permittivity','exterior','mesh','study'}:
        raise ValueError('explicit material, exterior, mesh and study required')
    if operator['exterior'] != {'kind':'potential','voltage_v':0.}:
        raise ValueError('basis superposition requires explicit zero exterior potential')
    vectors = project_ip_mr_basis_vectors(plan, document['native_drive_rows'], projection['electrode_groups'])
    def request(values):
        return validate_request(projection, dict(values, **copy.deepcopy(dict(operator))))
    ip_bases = [dict(row, request=request(row['request'])) for row in vectors['ip_unit_volt']]
    rf_basis = vectors['rf_reference']
    if rf_basis is not None:
        rf_basis = dict(rf_basis, request=request(rf_basis['request']))
    return dict(schema_version=1,role='ip_mr_stationary_basis_requests',status='not_solved_not_qualified',
        model_identity_sha256=document['model_identity_sha256'],clock=copy.deepcopy(document['drive']['clock']),
        projection_sha256=canonical_json_sha256(projection).lower(),carrier=request(vectors['carrier']),ip_unit_volt=ip_bases,rf_reference=rf_basis)
