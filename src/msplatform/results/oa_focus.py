"""Strict cold reading of published OA focus analysis and original source identity."""
from __future__ import annotations

from contextlib import ExitStack,contextmanager
import json
import base64
import copy
import hashlib
from pathlib import Path
from tempfile import NamedTemporaryFile

from msplatform.io.file_identity import guarded_file_identity, publish_new_file
from msplatform.io.manifest_records import file_record


def write_focus_observations(path, rows, *, wire_sha256, wire_bytes):
    """Seal the actually observed records without inventing terminal state or trajectories."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    path = Path(path)
    if path.suffix != '.parquet' or not rows:
        raise ValueError('focus observations require a nonempty Parquet table')
    schema = pa.schema([pa.field('event_kind', pa.string(), nullable=False),
        pa.field('particle_id', pa.int64(), nullable=False),
        pa.field('code', pa.float64()), pa.field('t_us', pa.float64(), nullable=False),
        *(pa.field(f'{axis}_mm', pa.float64(), nullable=False) for axis in 'xyz'),
        *(pa.field(f'v{axis}_mm_us', pa.float64()) for axis in 'xyz')],
        metadata={b'msplatform': json.dumps(dict(
            schema_version=1, role='oa_focus_observations', position_unit='mm',
            velocity_unit='mm/us', time_unit='us', time_semantics='instrument_clock',
            z_origin='local_exit', native_wire=dict(bytes=wire_bytes, sha256=wire_sha256)),
            sort_keys=True).encode('utf-8')})
    table = pa.Table.from_pylist(rows, schema=schema)
    with NamedTemporaryFile(dir=path.parent, prefix='.focus-observations-', suffix='.partial', delete=False) as stream:
        pending = Path(stream.name)
    try:
        pq.write_table(table, pending)
        publish_new_file(pending, path)
    finally:
        pending.unlink(missing_ok=True)
    return dict(file_record(path, 'required_evidence', recorded_path=Path(path.name)), rows=table.num_rows)


@contextmanager
def guard_focus_analysis(*, store, run_id: str):
    """Hold one published focus analysis and its verified original run identity."""
    with ExitStack() as stack:
        root=store.inspect_run(run_id)
        manifest_path=root/'run_manifest.json'
        stack.enter_context(guarded_file_identity(manifest_path))
        manifest=json.loads(manifest_path.read_text(encoding='utf8'))
        if manifest.get('execution_status')!='succeeded':
            raise ValueError('focus analysis run did not succeed')
        for name in ('model_facts.json','analysis.json','provenance.json'):
            record=manifest['files'].get(name)
            if record is None:
                raise ValueError('focus analysis evidence is incomplete')
            stack.enter_context(guarded_file_identity(root/name,expected_bytes=record['bytes'],
                                                      expected_sha256=record['sha256']))
        if store.inspect_run(run_id)!=root:
            raise ValueError('focus analysis run identity changed')
        facts=json.loads((root/'model_facts.json').read_text(encoding='utf8'))
        analysis=json.loads((root/'analysis.json').read_text(encoding='utf8'))
        provenance=json.loads((root/'provenance.json').read_text(encoding='utf8'))
        if (facts.get('role')!='oa_focus_authenticated_model_facts'
                or analysis.get('role')!='oa_focus_si_analysis'
                or provenance.get('role')!='oa_focus_analysis_provenance'):
            raise ValueError('focus analysis evidence roles differ')
        source=store.inspect_run(provenance['source_run_id'])
        source_manifest=source/'run_manifest.json'
        stack.enter_context(guarded_file_identity(source_manifest,
            expected_bytes=source_manifest.stat().st_size,expected_sha256=provenance['source_manifest_sha256']))
        if store.inspect_run(provenance['source_run_id'])!=source:
            raise ValueError('focus original run identity changed')
        yield dict(model_facts=facts,analysis=analysis,provenance=provenance)


def _source_json(payload):
    def pairs(items):
        value={}
        for key,item in items:
            if key in value:
                raise ValueError('duplicate focus source key: '+key)
            value[key]=item
        return value
    def invalid(value):
        raise ValueError('nonfinite focus source number: '+value)
    value=json.loads(payload.decode('utf-8-sig'),object_pairs_hook=pairs,parse_constant=invalid)
    if not isinstance(value,dict):
        raise ValueError('focus source must be a JSON object')
    return value


def _source_snapshot(snapshot):
    if not isinstance(snapshot,dict) or set(snapshot)!={'sha256','bytes_base64'}:
        raise ValueError('focus source snapshot identity is invalid')
    try:
        payload=base64.b64decode(snapshot['bytes_base64'],validate=True)
    except (ValueError,TypeError) as failure:
        raise ValueError('focus source snapshot encoding is invalid') from failure
    if hashlib.sha256(payload).hexdigest().upper()!=str(snapshot['sha256']).upper():
        raise ValueError('focus source snapshot digest differs')
    return payload


def read_focus_source_projection(source_bytes,*,source_identity):
    """Interpret only admitted sealed evidence; never produce an executable request.

    Version 2 is an archived byte format. Its original Study snapshot is decoded
    without invoking a current provider or native-input compiler. Version 4 carries
    the normalized birth directly and has no legacy author container.
    """
    if (type(source_identity.get('bytes')) is not int or len(source_bytes)!=source_identity['bytes']
            or hashlib.sha256(source_bytes).hexdigest().upper()!=str(source_identity.get('sha256')).upper()):
        raise ValueError('focus source immutable identity differs')
    source=_source_json(source_bytes)
    version=source.get('schema_version')
    if type(version) is not int or version not in (2,4):
        raise ValueError('unsupported sealed focus source version')
    snapshots=source.get('resource_snapshots')
    if not isinstance(snapshots,dict):
        raise ValueError('focus source resource snapshots are missing')
    for name in ('oa_focus_campaign.json','oa_focus_component_contract.json'):
        _source_snapshot(snapshots.get(name))
    projection=None
    if version==2:
        study=source.get('study')
        if not isinstance(study,dict) or set(study)!={'document','snapshot'}:
            raise ValueError('archived focus Study identity is invalid')
        original=_source_json(_source_snapshot(study['snapshot']))
        if type(original.get('schema_version')) is not int or original['schema_version'] not in (1,2):
            raise ValueError('unsupported archived focus Study version')
        normalized=copy.deepcopy(original)
        birth=normalized.get('release')
        if not isinstance(birth,dict) or birth.get('role')!='oa_focus_campaign_birth_request':
            raise ValueError('archived focus source lacks its original campaign birth')
        campaign=_source_json(_source_snapshot(snapshots['oa_focus_campaign.json']))
        normalized['release']={**birth,'role':'canonical_birth_source_request',
            'release_spec':campaign['release_spec']}
        if normalized!=study['document']:
            raise ValueError('archived focus Study differs from its original snapshot')
        release=normalized['release']
        projection=dict(component_requests=normalized['component_requests'],assembly=normalized['recipe'],
            geometry=normalized['numerics']['geometry'],groups=normalized['drive']['groups'])
    else:
        if 'study' in source or 'recipe_id' in source:
            raise ValueError('direct focus source cannot contain a legacy author container')
        authored=source.get('release')
        release=source.get('resolved_release')
        if not isinstance(authored,dict) or not isinstance(release,dict):
            raise ValueError('direct focus source authored birth differs from its resolved birth')
        if authored.get('role')=='canonical_birth_source_request':
            consistent=authored==release
        elif authored.get('role')=='oa_focus_campaign_birth_request':
            consistent=(authored.get('clock')==release.get('clock') and all(
                authored.get(name)==release.get(name) for name in
                ('instrument_origin_us','species_id','source_component_id','relative_weights')))
        else:
            consistent=False
        if not consistent:
            raise ValueError('direct focus source authored birth differs from its resolved birth')
    required={'release_spec','clock','instrument_origin_us','species_id','source_component_id','relative_weights'}
    if (not isinstance(release,dict) or not required<=release.keys()
            or release.get('role')!='canonical_birth_source_request'
            or not isinstance(release['clock'],dict)
            or set(release['clock'])!={'clock_epoch_id','authority_sha256'}):
        raise ValueError('focus source normalized birth is incomplete')
    return dict(release=copy.deepcopy(release),resource_snapshots=copy.deepcopy(snapshots),
        archived_model_projection=copy.deepcopy(projection))
