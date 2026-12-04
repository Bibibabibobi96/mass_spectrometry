"""Read and validate portable prepared SIMION model snapshots."""
from __future__ import annotations

from msplatform.adapters.simion import model_types
from msplatform.adapters.simion.model_types import CompiledPreparedModel
from msplatform.io.file_identity import canonical_json_sha256


def require_prepared_model(model: CompiledPreparedModel) -> dict:
    """Check serialized identity before any pure consumer uses its private view."""
    if not isinstance(model, CompiledPreparedModel):
        raise TypeError('field preparation requires a CompiledPreparedModel')
    document = model.document
    identity = document.pop('model_identity_sha256', None)
    if canonical_json_sha256(document).lower() != identity:
        raise ValueError('prepared model identity differs')
    if document.get('role') != 'compiled_prepared_simion_model' or document.get('field_status') != 'not_solved':
        raise ValueError('prepared model kind/status differs')
    document['model_identity_sha256'] = identity
    return document


def model_geometry(model: CompiledPreparedModel, *, downstream_drive: bool = False) -> model_types.CompiledSimionGeometry:
    """Restore the typed geometry view from the verified portable JSON snapshot."""
    document = require_prepared_model(model)
    if downstream_drive and document['geometry']['frontend_geometry'].get('role') == 'simion_ip_mr_complete_geometry':
        raise ValueError('IP–MR continuous tracing is not supported')
    if downstream_drive and document['geometry']['frontend_geometry'].get('role') == 'simion_oa_mr_complete_geometry':
        raise ValueError('OA–MR continuous tracing is not supported')
    if downstream_drive and document['geometry']['frontend_geometry'].get('role') == 'simion_rf_ip_geometry':
        raise ValueError('RF–IP continuous tracing is not supported')
    if downstream_drive and document['geometry']['frontend_geometry'].get('role') == 'simion_independent_rf_geometry':
        raise ValueError('independent RF fields/tracing require a separately validated fractional field protocol')
    if downstream_drive and document['geometry']['frontend_geometry'].get('role') == 'simion_independent_oa_geometry':
        raise ValueError('independent OA fields/tracing require a separately validated field protocol')
    values = document['downstream_geometry' if downstream_drive else 'geometry']
    values['downstream_specs'] = tuple(values['downstream_specs'])
    return model_types.CompiledSimionGeometry(**values)
