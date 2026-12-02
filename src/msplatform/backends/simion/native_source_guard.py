"""Protect SIMION native products and their producer-owned field families."""
from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path

def _execution_guard():
    from msplatform.execution.native_source_guard import guard_native_source
    return guard_native_source


@contextmanager
def guard_simion_native_source(reference, *, expected_kind: str, expected_artifact_root: Path,
                               artifact_store=None, asset_ids: set[str] | None = None):
    """Hold a SIMION product and validate any declared family producer closure."""
    with _execution_guard()(reference, expected_kind=expected_kind,
            expected_artifact_root=expected_artifact_root, artifact_store=artifact_store,
            asset_ids=asset_ids, _family_guard=_guard_simion_family) as artifact:
        yield artifact


@contextmanager
def _guard_simion_family(*, reference, product, expected_kind: str, expected_artifact_root: Path,
                         store, collected):
    """Validate SIMION family provenance and yield its protected borrowed records."""
    borrowed = {}
    metadata = product.get('metadata', {})
    representation = metadata.get('field_representation')
    if representation == 'producer_owned_dual_cone_fractional_family':
        with _execution_guard()(reference, expected_kind='field_bundle',
                expected_artifact_root=expected_artifact_root, artifact_store=store,
                asset_ids=collected, _retain=False, _family_guard=_guard_simion_family) as family:
            for name, record in family.data_records.items():
                borrowed[Path(family.data_locations[name]).resolve()] = (
                    record['bytes'], str(record['sha256']).upper())
            yield borrowed
        return
    if expected_kind == 'trajectory_result':
        with _execution_guard()(reference, expected_kind='field_bundle',
                expected_artifact_root=expected_artifact_root, artifact_store=store,
                asset_ids=collected, _retain=False, _family_guard=_guard_simion_family) as family:
            for name, record in family.data_records.items():
                borrowed[Path(family.data_locations[name]).resolve()] = (
                    record['bytes'], str(record['sha256']).upper())
            yield borrowed
        return
    if (expected_kind != 'field_bundle' or metadata.get('backend') != 'simion'
            or representation not in {
                'producer_owned_rf_fractional_family', 'producer_owned_rf_ip_fractional_family',
                'producer_owned_oa_fractional_family', 'producer_owned_oa_mirror_empty_surface_family'}):
        raise ValueError('RF family producer identity differs')
    with _execution_guard()(reference, expected_kind='field_bundle',
            expected_artifact_root=expected_artifact_root, artifact_store=store,
            asset_ids=collected, _retain=False, _family_guard=_guard_simion_family) as family:
        original_meta = family.metadata
        bindings = metadata.get('native_assets')
        if ('family_producer_reference' in original_meta or not isinstance(bindings, dict)
                or not bindings or bindings != original_meta.get('native_assets')
                or original_meta.get('backend') != 'simion'
                or original_meta.get('field_status') != 'available'
                or metadata.get('field_status') != 'available'
                or representation != original_meta.get('field_representation')
                or metadata.get('spatial_identity') != original_meta.get('spatial_identity')):
            raise ValueError('RF family producer closure differs')
        keys = {'field_native_receipts'}
        mirror = representation == 'producer_owned_oa_mirror_empty_surface_family'
        for row in bindings.values():
            if (not isinstance(row, dict) or set(row) != ({'carrier', 'family', 'surface_witnesses', 'surface_state'}
                        if mirror else {'carrier', 'family', 'surface_witnesses'})
                    or not isinstance(row['family'], list) or not row['family']
                    or any(not isinstance(key, str) or not key for key in row['family'])
                    or not isinstance(row['carrier'], str) or row['carrier'] not in row['family']
                    or not isinstance(row['surface_witnesses'], str)
                    or (mirror and (not isinstance(row['surface_state'], str) or not row['surface_state']))):
                raise ValueError('RF family member binding differs')
            keys.update(row['family'])
            keys.add(row['surface_witnesses'])
            if mirror:
                keys.add(row['surface_state'])
        for key in keys:
            record = product.get('data', {}).get(key)
            original = family.data_records.get(key)
            if record != original:
                raise ValueError('RF borrowed family record differs from original producer')
            borrowed[Path(family.data_locations[key]).resolve()] = (record['bytes'], str(record['sha256']).upper())
        receipts = json.loads(family.data_path('field_native_receipts').read_text(encoding='utf-8'))
        expected = {'refine_' + name for name in bindings}
        if (not isinstance(receipts, list) or len(receipts) != len(expected)
                or {row.get('operation_id') for row in receipts if isinstance(row, dict)} != expected
                or any(not isinstance(row, dict) or row.get('observation', {}).get('exit_confirmed') is not True
                    or row['observation'].get('returncode') != 0
                    or type(row['observation'].get('process_id')) is not int or row['observation']['process_id'] <= 0
                    or type(row['observation'].get('process_started_at_utc_ticks')) is not int
                    or row['observation']['process_started_at_utc_ticks'] <= 0 for row in receipts)):
            raise ValueError('RF original family lacks successful Refine receipts')
        yield borrowed


def _protect_field_source(session, artifact, *, required_paths):
    """Hold the actual Store product or verify its historical owner lease."""
    from msplatform.adapters.simion.model_execution import _protected_source
    from msplatform.execution.owner import current_managed_native_store
    scope = current_managed_native_store()
    if scope is None:
        return _protected_source(session, artifact.reference['manifest'], required_paths=required_paths)
    guarded = scope['lifetime'].enter_context(guard_simion_native_source(artifact.reference,
        expected_kind=artifact.kind, expected_artifact_root=session.context.workspace / 'artifacts',
        artifact_store=scope['store']))
    bound = {Path(path).resolve() for path in guarded.data_locations.values()}
    if any(Path(path).resolve() not in bound for path in required_paths):
        raise ValueError('RF field source member is not bound by its protected product')
