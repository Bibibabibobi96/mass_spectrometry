"""Store composition/claim orchestration for standalone SIMION operating PAs.

PA identity, content receipt and key rules belong to the existing PA adapter.
This backend retains the actual managed Store execution and protected claims.
"""
from __future__ import annotations

from contextlib import ExitStack
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from msplatform.adapters.simion import pa_identity as _identity
from msplatform.io.file_identity import guarded_file_identity


def compose_operating_pa_group(members: Sequence[Mapping[str, object]], *, pa_format_version: int,
                               source_records: Sequence[Mapping[str, object]]) -> dict[str, Any]:
    """Compose or claim an exact operating group under the caller's Store stage.

    Each member specifies output_name, base_pa, responses, and the target
    voltage vector. Source bytes are verified and OS-held during composition;
    existing Store claims live through the parent stage and its publication.
    """
    from msplatform.adapters.simion import standalone_pa_composition as composer
    from msplatform.execution.owner import current_managed_native_store
    scope = current_managed_native_store()
    if scope is None:
        raise ValueError('operating PA composition requires the existing managed Store scope')
    if isinstance(members, (str, bytes)) or not isinstance(members, Sequence) or not members:
        raise ValueError('operating PA members are required')
    expected_fields = {'output_name', 'base_pa', 'responses', 'target_voltage_vector_v'}
    if any(not isinstance(row, Mapping) or set(row) != expected_fields for row in members):
        raise ValueError('operating PA member input fields differ')
    descriptions = [_identity.operating_pa_member_identity(str(row['output_name']), row['base_pa'],
                    row['responses'], row['target_voltage_vector_v']) for row in members]
    identity = _identity.linear_basis_operating_pa_group_identity(descriptions, pa_format_version=pa_format_version,
                                                         implementation_path=Path(composer.__file__))
    key = _identity.canonical_operating_pa_cache_key(identity)
    from msplatform.io.manifest_records import verify_record
    if isinstance(source_records, (str, bytes)) or not isinstance(source_records, Sequence):
        raise ValueError('manifest-bound source records are required')
    source_by_path = {}
    for row in source_records:
        if not isinstance(row, Mapping):
            raise ValueError('manifest-bound source record is invalid')
        verify_record('operating PA bound source', dict(row))
        path = Path(row['path']).resolve(strict=True)
        identity_pair = (row['bytes'], str(row['sha256']).upper())
        if path in source_by_path and source_by_path[path] != identity_pair:
            raise ValueError('operating PA source records conflict')
        source_by_path[path] = identity_pair
    expected_sources = {}
    for member, description in zip(members, descriptions, strict=True):
        expected_sources[Path(member['base_pa']).resolve()] = (description['base_pa']['bytes'], description['base_pa']['sha256'])
        for source, bound in zip(member['responses'], description['responses'], strict=True):
            expected_sources[Path(source['path']).resolve()] = (bound['content']['bytes'], bound['content']['sha256'])
    if source_by_path != expected_sources:
        raise ValueError('operating PA inputs do not match their manifest-bound source records')
    store, lifetime = scope['store'], scope['lifetime']
    with ExitStack() as source_guards:
        for member, description in zip(members, descriptions, strict=True):
            source_guards.enter_context(guarded_file_identity(Path(member['base_pa']),
                expected_bytes=description['base_pa']['bytes'], expected_sha256=description['base_pa']['sha256']))
            for source, bound in zip(member['responses'], description['responses'], strict=True):
                source_guards.enter_context(guarded_file_identity(Path(source['path']),
                    expected_bytes=bound['content']['bytes'], expected_sha256=bound['content']['sha256']))
        candidate = lifetime.enter_context(store.claim_key('simion-operating-group-v2:' + key))
        if candidate is not None:
            asset_id, directory = candidate
            metadata = directory/'operating_identity.json'
            try:
                valid = json.loads(metadata.read_text(encoding='utf8')) == identity
                valid = valid and all((directory/name).is_file() for name in _identity._filenames(identity))
            except (OSError, ValueError):
                valid = False
            if valid:
                token, protected = lifetime.enter_context(store.claim_token(asset_id))
                if protected != directory:
                    raise ValueError('operating PA Store claim differs')
                scope['produced'].append(asset_id)
                return dict(cache_key=key, cache_disposition='hit', asset_id=asset_id,
                            claim_id=token, directory=str(directory), identity=identity)
        work = store.new_work()
        try:
            for member in members:
                responses = [(Path(row['path']), float(row['applied_voltage_delta_v']) /
                              float(row['basis_normalization_v'])) for row in member['responses']]
                composer.compose_standalone_pa(Path(member['base_pa']), work/str(member['output_name']), responses)
                scope['account'](work)
            (work/'operating_identity.json').write_text(json.dumps(identity, sort_keys=True, allow_nan=False)+'\n', encoding='utf8')
            scope['account'](work)
            asset_id, directory = lifetime.enter_context(store.put_asset_claimed(
                'simion_operating_group', 'simion-operating-group-v2:' + key, work))
            token, protected = lifetime.enter_context(store.claim_token(asset_id))
            if protected != directory:
                raise ValueError('operating PA Store claim differs')
            scope['produced'].append(asset_id)
            return dict(cache_key=key, cache_disposition='miss', asset_id=asset_id,
                        claim_id=token, directory=str(directory), identity=identity)
        except BaseException:
            if work.exists():
                store.discard_work(work)
            raise



__all__ = ['compose_operating_pa_group']
