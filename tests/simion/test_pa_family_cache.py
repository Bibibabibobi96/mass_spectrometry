"""Historical PA-family readers and Store schema-3 regression tests."""
from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile
import unittest
from unittest.mock import patch

import msplatform.backends.simion.pa_family_cache as pa_family_cache
from msplatform.execution import capacity_ledger
from tests.test_support.historical_capacity_witness import record_historical_object
from msplatform.execution.immutable_pa_parity import create_xor_parity_bundle
from msplatform.backends.simion.pa_family_cache import (
    CacheDisposition,
    PAFamilyCacheError,
    canonical_pa_family_cache_key,
    main,
    materialize_pa_family_cache,
    pa_family_inventory,
    probe_pa_family_cache,
    validate_pa_family_cache_generation,
    validate_pa_family_cache_subset,
)


def identity() -> dict[str, object]:
    return {
        'geometry': {'resolved_sha256': 'A'*64},
        'gem': {'sha256': 'B'*64},
        'basis_namespace': {'ids': [0, 1, 2]},
        'mesh': {'mm_per_gu': [1, 1, 1]},
        'grid_phase': {'origin_mm': [0, 0, 0]},
        'surface': 'none',
        'simion_identity': {'release': '2020'},
        'refine_policy': {'iterations': 1000},
        'builder_identity': {'sha256': 'C'*64},
    }


def working_field_identity() -> dict[str, object]:
    result = identity()
    del result['basis_namespace']
    del result['refine_policy']
    result.update(boundary_policy='native_zero_neumann', rf_reference_voltage_v=10000.0,
        working_points=[dict(kind=kind, electrode_voltages_v=voltages, refine_convergence_v=.001)
            for kind, voltages in (
                ('carrier_off', {'1': 3.0, '2': 3.0}),
                ('rf_reference', {'1': 10000.0, '2': -10000.0}),
                ('pulse_delta', {'1': 0.0, '2': 1500.0}),
            )])
    return result


def write_historical_family(cache_root, identity_document, source_directory, filenames, *,
        recovery_policy='none', owner='historical-fixture', producer_run_config=None,
        response_receipt=None, scratch_sources=None, publish=True):
    """Write explicit historical bytes for reader/layout fixtures, never production."""
    cache_root = Path(cache_root)
    (cache_root/pa_family_cache.LOCK_DIRECTORY).mkdir(parents=True, exist_ok=True)
    source_directory = Path(source_directory)
    names = pa_family_cache._family_names(filenames)
    key = canonical_pa_family_cache_key(identity_document)
    transaction_directory = cache_root/pa_family_cache.TRANSACTION_DIRECTORY/key
    payload = transaction_directory/'payload'
    scratch = transaction_directory/'build-scratch'
    payload.mkdir(parents=True, exist_ok=True)
    scratch.mkdir(parents=True, exist_ok=True)
    normalized = (None if response_receipt is None else
                  pa_family_cache._normalize_response_receipt(response_receipt, names))
    for name in names:
        if normalized is not None and name == normalized['receipt_name']:
            continue
        shutil.copyfile(source_directory/name, payload/name)
    for name, source in (scratch_sources or {}).items():
        shutil.copyfile(source, scratch/name)
    records = (pa_family_cache._inventory_transaction_payload(payload, names) if normalized is None else
               pa_family_cache._inventory_with_response_receipt(payload, scratch, names, normalized))
    for record in records:
        pa_family_cache._set_file_read_only(payload/record['name'])
    document = dict(schema_version=1, role=pa_family_cache.TRANSACTION_ROLE, cache_key=key,
        identity=identity_document, filenames=list(names), status='building', owner=owner,
        files=records, inventory_sha256=pa_family_cache.canonical_json_sha256(records),
        verification=None, generation_sha256=None, published_pin_reason=None,
        retirement=None, last_error=None)
    if normalized is not None:
        document['response_receipt'] = normalized
    if producer_run_config is not None:
        producer_run_config = Path(producer_run_config).resolve(strict=True)
        document['producer'] = dict(run_config_path=str(producer_run_config),
            run_config_sha256=pa_family_cache.file_sha256(producer_run_config))
    generation = None
    generation_sha256 = None
    if publish:
        staging_root = cache_root/'.staging'
        staging_root.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix='historical-fixture-', dir=staging_root))
        try:
            generation_stage = staging/'generation'
            recovery_stage = staging/'recovery'
            pa_family_cache._copy_payload(payload, generation_stage, names)
            redundancy = None
            if recovery_policy == 'xor':
                groups = []
                for plan in pa_family_cache._redundancy_groups(records):
                    bundle = recovery_stage/plan['bundle']
                    parity = create_xor_parity_bundle(generation_stage, list(plan['members']), bundle)
                    groups.append(dict(plan, manifest_sha256=pa_family_cache.file_sha256(
                        bundle/pa_family_cache.PARITY_MANIFEST_NAME), parity_sha256=parity['parity']['sha256']))
                redundancy = dict(algorithm=pa_family_cache.PARITY_ALGORITHM, groups=groups)
            if redundancy is not None:
                for path in recovery_stage.rglob('*'):
                    if path.is_file():
                        pa_family_cache._set_file_read_only(path)
            manifest = pa_family_cache._manifest(key, identity_document, records, redundancy)
            pa_family_cache._write_json(generation_stage/pa_family_cache.MANIFEST_NAME, manifest)
            pa_family_cache._seal_generation_files(generation_stage, manifest)
            generation_sha256 = manifest['generation_sha256']
            key_root = cache_root/key
            generation = key_root/'generations'/generation_sha256
            generation.parent.mkdir(parents=True, exist_ok=True)
            os.replace(generation_stage, generation)
            if redundancy is not None:
                recovery = key_root/pa_family_cache.RECOVERY_DIRECTORY/generation_sha256
                recovery.parent.mkdir(parents=True, exist_ok=True)
                os.replace(recovery_stage, recovery)
            pa_family_cache._write_json(key_root/pa_family_cache.POINTER_NAME,
                dict(cache_key=key, generation_sha256=generation_sha256))
            document.update(status='published', generation_sha256=generation_sha256)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
    pa_family_cache._write_transaction(transaction_directory/pa_family_cache.TRANSACTION_NAME, document)
    if publish:
        for directory in (payload, scratch):
            pa_family_cache._remove_tree_writable(directory)
            directory.mkdir()
    return pa_family_cache.TransactionAdvance(cache_key=key, status=document['status'],
        action_required='complete' if publish else 'verify', transaction_directory=transaction_directory,
        build_directory=payload, scratch_directory=scratch,
        inventory_sha256=document['inventory_sha256'], generation_sha256=generation_sha256,
        generation_directory=generation)


class HistoricalPAFamilyCacheTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.source = self.root/'source'
        self.source.mkdir()
        self.names = ('field.pa#', 'field.pa0', 'field.pa1')
        for name, payload in zip(self.names, (b'raw', b'zero', b'one'), strict=True):
            (self.source/name).write_bytes(payload)

    def tearDown(self):
        for path in self.root.rglob('*'):
            if path.is_file():
                path.chmod(0o666)
        self.temporary.cleanup()

    def test_v1_v2_history_probe_validate_and_materialize_exact_members(self):
        for policy, schema in (('none', 1), ('xor', 2)):
            with self.subTest(policy=policy):
                cache = self.root/('cache-'+policy)
                published = write_historical_family(cache, identity(), self.source, self.names,
                                                    recovery_policy=policy)
                generation = published.generation_directory
                self.assertEqual(validate_pa_family_cache_generation(generation)['schema_version'], schema)
                self.assertEqual(probe_pa_family_cache(cache, identity()).disposition, CacheDisposition.HIT)
                destination = self.root/('consumer-'+policy)
                destination.mkdir()
                (destination/'notes.txt').write_text('retained sidecar', encoding='utf-8')
                output = materialize_pa_family_cache(generation, destination, expected_filenames=self.names)
                self.assertEqual(pa_family_inventory(destination, self.names),
                                 pa_family_inventory(self.source, self.names))
                self.assertEqual(output.source_generation_directory, generation.resolve())
                self.assertEqual((destination/'notes.txt').read_text(encoding='utf-8'), 'retained sidecar')
                with self.assertRaisesRegex(PAFamilyCacheError, 'overwrite existing'):
                    materialize_pa_family_cache(generation, destination, expected_filenames=self.names)

    def test_history_missing_tamper_and_subset_guards(self):
        missing = write_historical_family(self.root/'missing', identity(), self.source, self.names,
                                          recovery_policy='xor').generation_directory
        member = missing/'field.pa1'
        member.chmod(0o666)
        member.unlink()
        with self.assertRaises(PAFamilyCacheError):
            validate_pa_family_cache_generation(missing)
        self.assertEqual(probe_pa_family_cache(self.root/'missing', identity()).disposition,
                         CacheDisposition.CORRUPT)
        tampered = write_historical_family(self.root/'tampered', identity(), self.source, self.names,
                                           recovery_policy='xor').generation_directory
        member = tampered/'field.pa1'
        member.chmod(0o666)
        member.write_bytes(b'XXX')
        with self.assertRaises(PAFamilyCacheError):
            validate_pa_family_cache_generation(tampered)
        with self.assertRaisesRegex(PAFamilyCacheError, 'subset is absent'):
            validate_pa_family_cache_subset(tampered, ['outside.pa'])
        self.assertEqual(probe_pa_family_cache(self.root/'empty', identity()).disposition,
                         CacheDisposition.MISS)

    def test_damaged_history_fails_without_repair_or_cache_state_writes(self):
        cache = self.root/'damaged-read-only'
        original = write_historical_family(cache, identity(), self.source, self.names,
                                           recovery_policy='xor').generation_directory
        member = original/'field.pa1'
        member.chmod(0o666)
        member.write_bytes(b'XXX')
        def snapshot():
            return {str(path.relative_to(cache)):pa_family_cache.file_sha256(path)
                    for path in cache.rglob('*') if path.is_file()}
        before = snapshot()
        with self.assertRaises(PAFamilyCacheError):
            materialize_pa_family_cache(original, self.root/'refused-damaged',
                                        expected_filenames=self.names)
        self.assertEqual(probe_pa_family_cache(cache, identity()).disposition, CacheDisposition.CORRUPT)
        self.assertEqual(snapshot(), before)
        self.assertFalse((self.root/'refused-damaged').exists())

    def test_probe_and_transaction_load_do_not_update_legacy_ledger(self):
        artifacts = self.root/'artifacts'
        artifacts.mkdir()
        cache = artifacts/'common/simion/pa_family_cache'
        capacity_ledger.initialize_capacity_ledger(artifacts, objects=[])
        published = write_historical_family(cache, identity(), self.source, self.names)
        before = capacity_ledger.load_capacity_ledger(artifacts)
        transaction = published.transaction_directory/pa_family_cache.TRANSACTION_NAME
        transaction_before = transaction.read_bytes()
        self.assertEqual(probe_pa_family_cache(cache, identity()).disposition, CacheDisposition.HIT)
        self.assertEqual(capacity_ledger.load_capacity_ledger(artifacts), before)
        pa_family_cache.load_pa_family_cache_transaction(cache, published.cache_key)
        self.assertEqual(transaction.read_bytes(), transaction_before)
        audit = pa_family_cache.audit_pa_transaction_maintenance(cache)
        self.assertEqual(audit['checked_count'], 1)
        self.assertNotIn('runtime_ready_count', audit)
        self.assertEqual(capacity_ledger.load_capacity_ledger(artifacts), before)
        self.assertEqual(transaction.read_bytes(), transaction_before)
        identity_path = self.root/'identity.json'
        identity_path.write_text(json.dumps(identity()), encoding='utf-8')
        common = ['--cache-root', str(cache), '--identity', str(identity_path),
                  '--filenames', ','.join(self.names)]
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(['--action', 'probe', *common]), 0)
        self.assertEqual(json.loads(output.getvalue())['disposition'], 'hit')
        self.assertEqual(capacity_ledger.load_capacity_ledger(artifacts), before)
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            main(['--action', 'advance-transaction', *common])
        self.assertEqual(capacity_ledger.load_capacity_ledger(artifacts), before)

    def test_managed_materialization_preserves_ledger_lease_and_source_state(self):
        from msplatform.execution import capacity_protection
        from tests.test_support.capacity_protection_witness import write_lease
        artifacts = self.root/'managed-artifacts'
        artifacts.mkdir()
        cache = artifacts/'platform/simion/pa_family_cache'
        capacity_ledger.initialize_capacity_ledger(artifacts, objects=[])
        published = write_historical_family(cache, identity(), self.source, self.names)
        generation = published.generation_directory
        key_root = cache/published.cache_key
        record_historical_object(artifacts, path=key_root, object_class='published_cache',
            bytes_count=sum(path.stat().st_size for path in key_root.rglob('*') if path.is_file()), status='ready',
            identity=published.generation_sha256, owner='historical-owner')
        write_lease(artifacts, lease_id='history-consumer',
            owner='history-consumer', protected_cache_keys=[published.cache_key])
        ledger_before = capacity_ledger.load_capacity_ledger(artifacts)
        leases_before = capacity_protection.load_capacity_protection_leases(artifacts)
        transaction = published.transaction_directory/pa_family_cache.TRANSACTION_NAME
        transaction_before = transaction.read_bytes()
        pointer_before = (key_root/pa_family_cache.POINTER_NAME).read_bytes()
        source_before = {str(path.relative_to(cache)):pa_family_cache.file_sha256(path)
                         for path in cache.rglob('*') if path.is_file()}
        output = materialize_pa_family_cache(generation, self.root/'managed-consumer',
            expected_filenames=self.names, capacity_lease_id='history-consumer',
            capacity_lease_owner='history-consumer')
        self.assertEqual(pa_family_inventory(output.destination_directory, self.names),
                         pa_family_inventory(self.source, self.names))
        self.assertEqual(capacity_ledger.load_capacity_ledger(artifacts), ledger_before)
        self.assertEqual(capacity_protection.load_capacity_protection_leases(artifacts), leases_before)
        self.assertEqual(transaction.read_bytes(), transaction_before)
        self.assertEqual((key_root/pa_family_cache.POINTER_NAME).read_bytes(), pointer_before)
        source_after = {str(path.relative_to(cache)):pa_family_cache.file_sha256(path)
                        for path in cache.rglob('*') if path.is_file()}
        self.assertEqual(source_after, source_before)

    def test_cli_materializes_exact_history_without_overwrite(self):
        cache = self.root/'cli-cache'
        write_historical_family(cache, identity(), self.source, self.names)
        identity_path = self.root/'cli-identity.json'
        identity_path.write_text(json.dumps(identity()), encoding='utf-8')
        destination = self.root/'cli-consumer'
        common = ['--cache-root', str(cache), '--identity', str(identity_path),
                  '--filenames', ','.join(self.names)]
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(['--action', 'materialize', *common,
                                   '--destination-directory', str(destination)]), 0)
        self.assertEqual(json.loads(output.getvalue())['disposition'], 'materialized')
        self.assertEqual(pa_family_inventory(destination, self.names),
                         pa_family_inventory(self.source, self.names))
        with self.assertRaisesRegex(PAFamilyCacheError, 'overwrite existing'):
            main(['--action', 'materialize', *common, '--destination-directory', str(destination)])


class PAIdentityTests(unittest.TestCase):
    def test_key_is_stable_and_binds_every_identity_change(self):
        original = identity()
        changed = dict(original, geometry={'resolved_sha256': 'F'*64})
        self.assertEqual(canonical_pa_family_cache_key(original), canonical_pa_family_cache_key(dict(original)))
        self.assertNotEqual(canonical_pa_family_cache_key(original), canonical_pa_family_cache_key(changed))

    def test_mapping_order_is_canonical_but_voltage_changes_are_not(self):
        original = working_field_identity()
        reordered = dict(reversed(list(original.items())))
        changed = dict(original, working_points=[dict(row, electrode_voltages_v=dict(row['electrode_voltages_v']))
                                               for row in original['working_points']])
        changed['working_points'][0]['electrode_voltages_v']['1'] += 1
        self.assertEqual(canonical_pa_family_cache_key(original), canonical_pa_family_cache_key(reordered))
        self.assertNotEqual(canonical_pa_family_cache_key(original), canonical_pa_family_cache_key(changed))


class StorePAFamilyCacheTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "field.pa").write_bytes(b"field")
        (self.source / "other.pa").write_bytes(b"other")
        from msplatform.storage import ArtifactStore
        self.store = ArtifactStore(self.root / "store")

    def tearDown(self):
        self.temporary.cleanup()

    def _evidence(self, names):
        log = self.root / ("verify-" + names[0] + ".log")
        log.write_text("NATIVE_REOPEN=PASS", encoding="utf-8")
        records = pa_family_inventory(self.source, names)
        evidence = self.root / ("verify-" + names[0] + ".json")
        evidence.write_text(json.dumps({
            "schema_version": 1, "role": "simion_pa_family_verification", "status": "pass",
            "cache_key": canonical_pa_family_cache_key(identity()),
            "inventory_sha256": pa_family_cache.canonical_json_sha256(records),
            "verification_output_path": str(log),
        }), encoding="utf-8")
        return evidence

    def test_store_publish_reopen_reuse_and_independent_member_slots(self):
        first = pa_family_cache.publish_store_pa_family_cache(
            self.store, identity(), self.source, ["field.pa"], self._evidence(["field.pa"]),
        )
        self.assertEqual(first.disposition, CacheDisposition.PUBLISHED)
        self.assertEqual(first.manifest["schema_version"], 3)
        repeated = pa_family_cache.publish_store_pa_family_cache(
            self.store, identity(), self.source, ["field.pa"], self._evidence(["field.pa"]),
        )
        self.assertEqual(repeated.disposition, CacheDisposition.HIT)
        self.assertEqual(repeated.asset_id, first.asset_id)
        other = pa_family_cache.publish_store_pa_family_cache(
            self.store, identity(), self.source, ["other.pa"], self._evidence(["other.pa"]),
        )
        self.assertNotEqual(other.asset_id, first.asset_id)
        self.assertNotEqual(other.store_key, first.store_key)
        output = pa_family_cache.materialize_store_pa_family_cache(
            self.store, identity(), ["field.pa"], self.root / "consumer",
        )
        self.assertEqual((output.destination_directory / "field.pa").read_bytes(), b"field")
        self.assertFalse((output.destination_directory / "other.pa").exists())

    def test_store_missing_and_tampered_payload_fail_closed(self):
        missing = pa_family_cache.probe_store_pa_family_cache(self.store, identity(), ["field.pa"])
        self.assertEqual(missing.disposition, CacheDisposition.MISS)
        published = pa_family_cache.publish_store_pa_family_cache(
            self.store, identity(), self.source, ["field.pa"], self._evidence(["field.pa"]),
        )
        member = published.generation_directory / "field.pa"
        member.chmod(stat.S_IWRITE)
        member.write_bytes(b"XXXXX")
        tampered = pa_family_cache.probe_store_pa_family_cache(self.store, identity(), ["field.pa"])
        self.assertEqual(tampered.disposition, CacheDisposition.MISS)
        with self.assertRaises(PAFamilyCacheError):
            pa_family_cache.materialize_store_pa_family_cache(
                self.store, identity(), ["field.pa"], self.root / "refused",
            )

    def test_store_claim_and_pin_protect_gc(self):
        published = pa_family_cache.publish_store_pa_family_cache(
            self.store, identity(), self.source, ["field.pa"], self._evidence(["field.pa"]), pin_reason="test pin",
        )
        self.assertEqual(self.store.collect(1)["released_bytes"], 0)
        with self.store.claim(published.asset_id):
            self.store.pin(published.asset_id, False)
            self.assertEqual(self.store.collect(1)["released_bytes"], 0)
        self.assertGreater(self.store.collect(1)["released_bytes"], 0)
        self.assertEqual(pa_family_cache.probe_store_pa_family_cache(
            self.store, identity(), ["field.pa"]).disposition, CacheDisposition.MISS)

    def test_store_interrupted_publication_recovers_without_rebuild(self):
        import msplatform.storage.store as store_module
        original = store_module.os.replace
        def interrupt_asset_replace(source, destination):
            if Path(destination).parent.parent.name == "simion_pa_family":
                raise OSError("injected publication interruption")
            return original(source, destination)
        with patch.object(store_module.os, "replace", side_effect=interrupt_asset_replace):
            with self.assertRaisesRegex(OSError, "injected publication interruption"):
                pa_family_cache.publish_store_pa_family_cache(
                    self.store, identity(), self.source, ["field.pa"], self._evidence(["field.pa"]),
                )
        recovered = self.store.recover_publications()
        self.assertEqual(len(recovered), 1)
        probe = pa_family_cache.probe_store_pa_family_cache(self.store, identity(), ["field.pa"])
        self.assertEqual(probe.disposition, CacheDisposition.HIT)
        self.assertEqual((probe.generation_directory / "field.pa").read_bytes(), b"field")
        self.assertIs(store_module.os.replace, original)


class StoreTransactionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        from msplatform.storage import ArtifactStore
        self.store = ArtifactStore(self.root / "store")

    def tearDown(self):
        self.temporary.cleanup()

    def _evidence(self, state):
        log = self.root / "native.log"
        log.write_text("NATIVE_REOPEN=PASS", encoding="utf-8")
        verifier = self.root / "verifier.lua"
        verifier.write_text("-- inert fixture", encoding="utf-8")
        return {
            "schema_version": 1, "role": "simion_pa_family_verification", "status": "pass",
            "cache_key": state.cache_key, "inventory_sha256": state.inventory_sha256,
            "solver_release": "SIMION 2020", "verifier_path": str(verifier),
            "verifier_sha256": pa_family_cache.file_sha256(verifier),
            "verification_output_path": str(log), "verification_output_sha256": pa_family_cache.file_sha256(log),
        }

    def test_store_transaction_resumes_independent_missing_members(self):
        names = ("a.pa#", "b.pa0", "c.pa1")
        first = pa_family_cache.advance_store_pa_family_transaction(self.store, identity(), names)
        self.assertEqual(first.action_required, "build")
        self.assertEqual(first.missing_files, names)
        (first.build_directory / "a.pa#").write_bytes(b"raw")
        second = pa_family_cache.advance_store_pa_family_transaction(self.store, identity(), names)
        self.assertEqual(second.action_required, "build")
        self.assertEqual(second.missing_files, ("b.pa0", "c.pa1"))
        self.assertEqual((second.build_directory / "a.pa#").read_bytes(), b"raw")
        (second.build_directory / "b.pa0").write_bytes(b"zero")
        (second.build_directory / "c.pa1").write_bytes(b"one")
        sealed = pa_family_cache.advance_store_pa_family_transaction(self.store, identity(), names)
        self.assertEqual(sealed.action_required, "verify")
        published = pa_family_cache.advance_store_pa_family_transaction(
            self.store, identity(), names, verification_evidence=self._evidence(sealed),
        )
        self.assertEqual(published.action_required, "complete")
        repeated = pa_family_cache.advance_store_pa_family_transaction(self.store, identity(), names)
        self.assertEqual(repeated.action_required, "complete")
        self.assertEqual(repeated.generation_sha256, published.generation_sha256)
        self.assertEqual(repeated.generation_directory, published.generation_directory)

    def test_store_transaction_replays_persisted_manifest_after_rename_interruption(self):
        names = ("field.pa",)
        first = pa_family_cache.advance_store_pa_family_transaction(self.store, identity(), names)
        (first.build_directory / "field.pa").write_bytes(b"field")
        sealed = pa_family_cache.advance_store_pa_family_transaction(self.store, identity(), names)
        original = pa_family_cache.os.replace
        def interrupt(source, destination):
            if Path(destination).name == "generation":
                raise OSError("injected rename interruption")
            return original(source, destination)
        with patch.object(pa_family_cache.os, "replace", side_effect=interrupt):
            with self.assertRaisesRegex(OSError, "injected rename interruption"):
                pa_family_cache.advance_store_pa_family_transaction(
                    self.store, identity(), names, verification_evidence=self._evidence(sealed),
                )
        recovered = pa_family_cache.advance_store_pa_family_transaction(self.store, identity(), names)
        self.assertEqual(recovered.action_required, "complete")
        self.assertEqual((recovered.generation_directory / "field.pa").read_bytes(), b"field")

    def test_store_transaction_recovers_after_generation_before_store_seal(self):
        names = ("field.pa",)
        first = pa_family_cache.advance_store_pa_family_transaction(self.store, identity(), names)
        (first.build_directory / "field.pa").write_bytes(b"field")
        sealed = pa_family_cache.advance_store_pa_family_transaction(self.store, identity(), names)
        evidence = self._evidence(sealed)
        with patch.object(self.store, "_recover_inplace_asset", side_effect=OSError("injected seal interruption")):
            with self.assertRaisesRegex(OSError, "injected seal interruption"):
                pa_family_cache.advance_store_pa_family_transaction(
                    self.store, identity(), names, verification_evidence=evidence,
                )
        recovered = pa_family_cache.advance_store_pa_family_transaction(self.store, identity(), names)
        self.assertEqual(recovered.action_required, "complete")
        self.assertEqual((recovered.generation_directory / "field.pa").read_bytes(), b"field")
        self.assertEqual(recovered.missing_files, ())

    def test_store_field_audit_uses_claimed_copied_native_evidence(self):
        from msplatform.backends.simion.field_audit import audit_input_identity, reusable_audit
        names = ("field.pa",)
        first = pa_family_cache.advance_store_pa_family_transaction(self.store, identity(), names)
        (first.build_directory / "field.pa").write_bytes(b"field")
        sealed = pa_family_cache.advance_store_pa_family_transaction(self.store, identity(), names)
        verifier = self.root / "audit_verifier.lua"
        verifier.write_text("-- audit fixture", encoding="utf-8")
        plan = {
            "domain_id": "fixture", "grid": {"shape": [1, 1, 1]}, "boundary_policy": "fixture",
            "identity": {"gem": {"sha256": "A" * 64}}, "physical_electrode_ids": [1],
            "physical_samples": [{"electrode_id": 1, "gu": [0, 0, 0]}],
            "working_points": [{"kind": "carrier", "voltage_argument": "0"}],
            "cache_key": sealed.cache_key,
        }
        report = {"status": "pass", "audit_input_sha256": audit_input_identity(plan),
                  "audit_verifier_sha256": pa_family_cache.file_sha256(verifier)}
        log = self.root / "audit.log"
        log.write_text(json.dumps(report), encoding="utf-8")
        evidence = {
            "schema_version": 1, "role": "simion_pa_family_verification", "status": "pass",
            "cache_key": sealed.cache_key, "inventory_sha256": sealed.inventory_sha256,
            "solver_release": "SIMION 2020", "verifier_path": str(verifier),
            "verifier_sha256": pa_family_cache.file_sha256(verifier),
            "verification_output_path": str(log), "verification_output_sha256": pa_family_cache.file_sha256(log),
        }
        published = pa_family_cache.advance_store_pa_family_transaction(
            self.store, identity(), names, verification_evidence=evidence,
        )
        selected = reusable_audit(plan, published.generation_directory, verifier)
        self.assertIsNotNone(selected)
        self.assertEqual(Path(selected["path"]), published.generation_directory / "native_reopen.log")
        plan["domain_id"] = "changed"
        self.assertIsNone(reusable_audit(plan, published.generation_directory, verifier))

    def test_store_response_member_recovery_rebuilds_only_bound_mismatch(self):
        exporter = self.root / "export.lua"
        exporter.write_text("-- exporter", encoding="utf-8")
        names = ("field.pa#", "field.pa1", "field.response1.pa", "responses.json")
        recipe = {
            "schema_version": 2, "source_location": "payload", "receipt_name": "responses.json",
            "exporter_path": str(exporter),
            "exports": [{"response_id": 1, "source_name": "field.pa1", "standalone_name": "field.response1.pa"}],
        }
        first = pa_family_cache.advance_store_pa_family_transaction(
            self.store, identity(), names, response_receipt=recipe,
        )
        for name, payload in (("field.pa#", b"raw"), ("field.pa1", b"native"), ("field.response1.pa", b"good")):
            (first.build_directory / name).write_bytes(payload)
        sealed = pa_family_cache.advance_store_pa_family_transaction(self.store, identity(), names)
        self.assertEqual(sealed.action_required, "verify")
        transaction_path = sealed.transaction_directory / "transaction.json"
        document = json.loads(transaction_path.read_text(encoding="utf-8"))
        original_raw = next(row for row in document["files"] if row["name"] == "field.pa#")
        receipt = json.loads((sealed.build_directory / "responses.json").read_text(encoding="utf-8"))
        expected = receipt["responses"][0]["standalone"]
        wrong = dict(expected, sha256="A" * 64)
        document["files"] = [wrong if row["name"] == wrong["name"] else row for row in document["files"]]
        document["inventory_sha256"] = pa_family_cache.canonical_json_sha256(document["files"])
        pa_family_cache._write_transaction(transaction_path, document)
        request = {
            "schema_version": 1, "role": "simion_pa_family_member_recovery", "cache_key": document["cache_key"],
            "owner": document["owner"], "inventory_sha256": document["inventory_sha256"],
            "receipt": next(row for row in document["files"] if row["name"] == "responses.json"),
            "members": [{"sealed": wrong, "expected": expected, "receipt_record_path": ["responses", 0, "standalone"]}],
        }
        recovery = pa_family_cache.advance_store_pa_family_transaction(
            self.store, identity(), names, member_recovery=request,
        )
        self.assertEqual(recovery.action_required, "build")
        self.assertEqual(recovery.missing_files, ("field.response1.pa",))
        self.assertFalse((recovery.build_directory / "responses.json").exists())
        self.assertEqual((recovery.build_directory / "field.pa1").read_bytes(), b"native")
        self.assertEqual(pa_family_cache.pa_family_inventory(recovery.build_directory, ["field.pa#"])[0], original_raw)
        (recovery.build_directory / "field.response1.pa").write_bytes(b"good")
        replay = pa_family_cache.advance_store_pa_family_transaction(
            self.store, identity(), names, member_recovery=request,
        )
        self.assertEqual(replay.action_required, "verify")
        self.assertEqual((replay.build_directory / "field.response1.pa").read_bytes(), b"good")
        published = pa_family_cache.advance_store_pa_family_transaction(
            self.store, identity(), names, verification_evidence=self._evidence(replay),
        )
        self.assertEqual(published.action_required, "complete")
        self.assertEqual((published.generation_directory / "field.response1.pa").read_bytes(), b"good")


if __name__ == "__main__":
    unittest.main()
