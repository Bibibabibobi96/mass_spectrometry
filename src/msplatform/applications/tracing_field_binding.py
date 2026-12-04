"""Admit and protect selected field bindings for the common native tracing worker."""
from pathlib import Path
from collections.abc import Mapping
from typing import Any
from msplatform.adapters.simion.model_types import CompiledPreparedModel
from msplatform.adapters.simion.prepared_model import model_geometry
from msplatform.adapters.simion.model_execution import _clock_reference
from msplatform.applications.field_admission import require_rf_reuse


def bind_rf_tracing_fields(session,*,source,model,document):
    from msplatform.applications.simion_tracing_execution import _artifact_record
    compiled=model_geometry(model)
    geometry=dict(compiled.frontend_geometry,native_frame_id=document['native_frame_id'])
    if geometry.get('role') == 'simion_neutral_world_collision_geometry':
        from msplatform.applications.field_admission import require_static_world_reuse
        from msplatform.adapters.simion.rf_fields import static_world_voltage_vector
        from msplatform.io.file_identity import canonical_json_sha256
        identity=source.metadata['spatial_identity']
        if (not isinstance(identity,Mapping) or set(identity)!={'schema_version','role','spatial_operator','voltages','identity_sha256'}
                or type(identity['schema_version']) is not int or identity['schema_version']!=1
                or identity['role']!='simion_static_world_operating_identity'
                or identity['voltages']!=static_world_voltage_vector(model)
                or canonical_json_sha256({key:identity[key] for key in identity if key!='identity_sha256'})!=identity['identity_sha256']):
            raise ValueError('static operating workpoint identity differs from the prepared model')
        selected,producer,assets=require_static_world_reuse(source.reference,identity=source.metadata['spatial_identity'],geometry=geometry)
        borrowed=[record for row in assets.values() for record in [row['carrier_record'],row['witness_record'], *([row['surface_record']] if 'surface_record' in row else []), *([row['state_record']] if 'state_record' in row else [])]]
    else:
        selected,producer,assets=require_rf_reuse(source.reference,identity=source.metadata['spatial_identity'],geometry=geometry)
        borrowed=[record for row in assets.values() for record in [*row['family_records'],row['witness_record'], *([row['state_record']] if 'state_record' in row else [])]]
    from msplatform.applications.simion_source_admission import _protect_field_source
    for artifact in [selected,producer]:
        _protect_field_source(session,artifact,required_paths=[row['path'] for row in borrowed])
    clocks=dict(contract=_artifact_record(source,'clock_authority'),authority=_artifact_record(source,'instrument_epoch'))
    clocks['data_root']=str(Path(clocks['contract']['path']).parent)
    relative=_clock_reference(document,clocks)
    return dict(source=source,model=model,document=document,compiled=compiled,
        geometry=geometry,design=None,stored_bank=None,frontend=assets,downstream={},field_workbench=None,
        borrowed=borrowed,original_clock=clocks,relative_epoch=relative)


def bind_neutral_tracing_fields(session: Any, *, source: Any, model: CompiledPreparedModel,
                                     document: Mapping[str, Any], neutral_field_admission=None, source_records_protector=None) -> dict[str, Any]:
    """Rebind the published sampled field for the existing tracing owner."""
    from msplatform.applications.simion_tracing_execution import _artifact_record
    if not callable(neutral_field_admission) or not callable(source_records_protector):
        raise ValueError('neutral tracing requires explicit field admission and source record protection')
    admission = neutral_field_admission(source.reference)
    if admission['model'].document != model.document:
        raise ValueError('neutral sampled field model changed after admission')
    source_records_protector(session, [source.reference, *admission['plan']['protected_products']],
                            admission['immutable_input_records'])
    for index, record in enumerate(admission['immutable_input_records']):
        session.add_input('neutral_sampled_field_input_'+str(index), record)
    clocks = dict(contract=_artifact_record(source, 'clock_authority'), authority=_artifact_record(source, 'instrument_epoch'))
    clocks['data_root'] = str(Path(clocks['contract']['path']).parent)
    relative = _clock_reference(document, clocks)
    compiled = model_geometry(model)
    geometry = dict(compiled.frontend_geometry, native_frame_id=document['native_frame_id'])
    return dict(source=source, model=model, document=document,
        compiled=compiled, geometry=geometry, design=None, stored_bank=None, frontend={}, downstream={},
        field_workbench=None, borrowed=admission['immutable_input_records'], original_clock=clocks,
        relative_epoch=relative, neutral_admission=admission, neutral_field_admission=neutral_field_admission, source_records_protector=source_records_protector)


def bind_ip_mr_tracing_fields(session: Any, *, source: Any, model: CompiledPreparedModel,
                         document: Mapping[str, Any], ip_mr_field_admission=None) -> dict[str, Any]:
    """Bind a published sampled bundle for the existing tracing-unit owner."""
    from msplatform.applications.simion_tracing_execution import _artifact_record
    from msplatform.adapters.simion.tracing_execution import _require_admission
    admission = _require_admission(ip_mr_field_admission, 'IP-MR field')(source.reference)
    if admission['model'].document != model.document:
        raise ValueError('tracing model differs from admitted sampled field')
    policy = admission['priority']; roles = policy['roles']
    assets = {}
    for name in (roles['rf'], roles['ip'], roles['analyzer'], roles['detector']):
        pa = _artifact_record(source, name+'_collision')
        witness = _artifact_record(source, name+'_witness')
        family = [pa]
        for suffix in ('_surface', '_surface_state'):
            if name + suffix in source.data_records:
                family.append(_artifact_record(source, name + suffix))
        if len(family) == 1:
            raise ValueError('collision surface evidence missing')
        assets[name] = dict(carrier_record=pa, family_records=family, witness_record=witness)
    clocks = dict(contract=_artifact_record(source,'clock_authority'), authority=_artifact_record(source,'instrument_epoch'))
    clocks['data_root'] = str(Path(clocks['contract']['path']).parent)
    relative = _clock_reference(document,clocks)
    compiled = model_geometry(model)
    geometry = dict(compiled.frontend_geometry, native_frame_id=document['native_frame_id'])
    return dict(source=source,model=model,document=document,compiled=compiled,
        geometry=geometry,design=None,stored_bank=None,frontend=assets,downstream={},field_workbench=None,
        borrowed=admission['immutable_input_records'],original_clock=clocks,relative_epoch=relative,
        ip_mr_admission=admission)
