"""SIMION working-point member and downstream spatial identities."""
import json
from collections.abc import Mapping, Sequence
from msplatform.io.file_identity import canonical_json_sha256

def working_point_member_id(point: dict) -> str:
    """Stable PA member name: labels identify repeated RF responses only."""
    kind = point.get('kind')
    member = point.get('working_point_id') or kind
    if not isinstance(member, str) or not member or (member != kind and kind != 'rf_reference'):
        raise ValueError('working point member identity is invalid')
    return member


def downstream_identity(downstream_specs: Sequence[Mapping], *, raw_assets: Mapping, convergence_v: Mapping,
                        tool_identity: Mapping, builder_identities: Mapping) -> dict:
    """Bind only actual spatial inputs; exclude source, RF phase/frequency and clock."""
    roles = {'flight_tube', 'reflectron', 'detector'}
    if set(raw_assets) != roles or set(convergence_v) != roles:
        raise ValueError('downstream spatial identity requires all three physical roles')
    specs = {row['role']: row for row in downstream_specs}
    records = lambda rows: [dict(bytes=row['bytes'], sha256=str(row['sha256']).upper()) for row in rows]
    result = dict(schema_version=1, role='simion_downstream_spatial_identity',
        raw_geometry={role:records([raw_assets[role]['raw_record'], *raw_assets[role]['surface_records']]) for role in sorted(roles)},
        physical_inputs={role:dict(template_variables=specs[role]['template_variables'],
            grid={key:specs[role]['native_instance'][key] for key in ('nx','ny','nz')}) for role in sorted(roles)},
        convergence_v=dict(convergence_v), tool_identity=dict(tool_identity), builder_identities=dict(builder_identities))
    # Hash the persisted JSON meaning, never Python int-key ordering.
    result = json.loads(json.dumps(result, allow_nan=False))
    return dict(result, identity_sha256=canonical_json_sha256(result))
