"""Project admitted IP–MR electrode and timing inputs into COMSOL solve requests."""
from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from typing import Any

from msplatform.assembly.model import Assembly
from msplatform.assembly.ip_mr_scalar_basis import project_ip_mr_basis_vectors
from msplatform.adapters.comsol.assembly_electrostatic_model import validate_request
from msplatform.adapters.comsol.assembly_geometry import project_assembly_geometry
from msplatform.io.file_identity import canonical_json_sha256


def project_ip_mr_scalar_basis(*, assembly: Assembly, drive_rows: Sequence[Mapping[str, Any]],
                               model_identity_sha256: str, clock: Mapping[str, Any],
                               projection: Mapping[str, Any], operator: Mapping[str, Any]) -> dict[str, Any]:
    """Use admitted electrode rows and clock unchanged for all stationary bases."""
    plan = assembly.composition_plan
    if not isinstance(projection,Mapping) or 'outer_box_mm' not in projection:
        raise ValueError('explicit COMSOL Assembly projection required')
    snapshot=dict(composition_plan=plan,components_resolved=assembly.components_resolved,components_source=assembly.components_source)
    if canonical_json_sha256(dict(projection)).lower() != canonical_json_sha256(project_assembly_geometry(snapshot,outer_box_mm=projection['outer_box_mm'])).lower():
        raise ValueError('COMSOL projection differs from the canonical Assembly')
    if not isinstance(operator,Mapping) or set(operator) != {'relative_permittivity','exterior','mesh','study'}:
        raise ValueError('explicit material, exterior, mesh and study required')
    if operator['exterior'] != {'kind':'potential','voltage_v':0.}:
        raise ValueError('basis superposition requires explicit zero exterior potential')
    vectors = project_ip_mr_basis_vectors(plan, drive_rows, projection['electrode_groups'])
    def request(values):
        return validate_request(projection, dict(values, **copy.deepcopy(dict(operator))))
    ip_bases = [dict(row, request=request(row['request'])) for row in vectors['ip_unit_volt']]
    rf_basis = vectors['rf_reference']
    if rf_basis is not None:
        rf_basis = dict(rf_basis, request=request(rf_basis['request']))
    return dict(schema_version=1,role='ip_mr_stationary_basis_requests',status='not_solved_not_qualified',
        model_identity_sha256=model_identity_sha256,clock=copy.deepcopy(clock),
        projection_sha256=canonical_json_sha256(projection).lower(),carrier=request(vectors['carrier']),ip_unit_volt=ip_bases,rf_reference=rf_basis)
