"""Historical PA-family readers and Store schema-3 regression tests."""
from __future__ import annotations

from contextlib import redirect_stderr
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

from msplatform.adapters.simion import pa_family_records as pa_records
from msplatform.adapters.simion.recorded_pa_family import (
    read_recorded_pa_family, read_recorded_pa_subset, read_recorded_pa_transaction,
)
from msplatform.applications import pa_family_store as store_owner
from msplatform.applications.pa_family_worker import main
from msplatform.adapters.simion.pa_identity import PAFamilyCacheError, canonical_pa_family_cache_key
from msplatform.adapters.simion.pa_family_records import CacheDisposition, pa_family_inventory
from msplatform.io.file_identity import file_sha256, canonical_json_sha256
from msplatform.io.manifest_records import file_record, verify_record
from msplatform.execution import capacity_ledger
from tests.test_support.historical_capacity_witness import record_historical_object
from msplatform.execution.immutable_pa_parity import (
    create_xor_parity_bundle, ALGORITHM as PARITY_ALGORITHM, MANIFEST_FILENAME as PARITY_MANIFEST_NAME,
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


def _remove_fixture_tree(directory):
    directory = Path(directory).resolve(strict=True)
    if directory.name not in {'payload', 'build-scratch'} or directory.parent.parent.name != pa_records.TRANSACTION_DIRECTORY:
        raise AssertionError('cleanup must stay within the exact historical fixture transaction')
    for path in directory.rglob('*'):
        if path.is_file():
            path.chmod(0o666)
    shutil.rmtree(directory)


def write_historical_family(cache_root, identity_document, source_directory, filenames, *,
        recovery_policy='none', owner='historical-fixture', producer_run_config=None,
        response_receipt=None, scratch_sources=None, publish=True):
    """Write explicit historical bytes for reader/layout fixtures, never production."""
    cache_root = Path(cache_root)
    (cache_root/pa_records.LOCK_DIRECTORY).mkdir(parents=True, exist_ok=True)
    source_directory = Path(source_directory)
    names = pa_records._family_names(filenames)
    key = canonical_pa_family_cache_key(identity_document)
    transaction_directory = cache_root/pa_records.TRANSACTION_DIRECTORY/key
    payload = transaction_directory/'payload'
    scratch = transaction_directory/'build-scratch'
    payload.mkdir(parents=True, exist_ok=True)
    scratch.mkdir(parents=True, exist_ok=True)
    normalized = (None if response_receipt is None else
                  pa_records._normalize_response_receipt(response_receipt, names))
    for name in names:
        if normalized is not None and name == normalized['receipt_name']:
            continue
        shutil.copyfile(source_directory/name, payload/name)
    for name, source in (scratch_sources or {}).items():
        shutil.copyfile(source, scratch/name)
    records = (store_owner._inventory_transaction_payload(payload, names) if normalized is None else
               store_owner._inventory_with_response_receipt(payload, scratch, names, normalized))
    for record in records:
        store_owner._set_file_read_only(payload/record['name'])
    document = dict(schema_version=1, role=pa_records.TRANSACTION_ROLE, cache_key=key,
        identity=identity_document, filenames=list(names), status='building', owner=owner,
        files=records, inventory_sha256=canonical_json_sha256(records),
        verification=None, generation_sha256=None, published_pin_reason=None,
        retirement=None, last_error=None)
    if normalized is not None:
        document['response_receipt'] = normalized
    if producer_run_config is not None:
        producer_run_config = Path(producer_run_config).resolve(strict=True)
        document['producer'] = dict(run_config_path=str(producer_run_config),
            run_config_sha256=file_sha256(producer_run_config))
    generation = None
    generation_sha256 = None
    if publish:
        staging_root = cache_root/'.staging'
        staging_root.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix='historical-fixture-', dir=staging_root))
        try:
            generation_stage = staging/'generation'
            recovery_stage = staging/'recovery'
            store_owner._copy_payload(payload, generation_stage, names)
            redundancy = None
            if recovery_policy == 'xor':
                groups = []
                for plan in pa_records._redundancy_groups(records):
                    bundle = recovery_stage/plan['bundle']
                    parity = create_xor_parity_bundle(generation_stage, list(plan['members']), bundle)
                    groups.append(dict(plan, manifest_sha256=file_sha256(
                        bundle/PARITY_MANIFEST_NAME), parity_sha256=parity['parity']['sha256']))
                redundancy = dict(algorithm=PARITY_ALGORITHM, groups=groups)
            if redundancy is not None:
                for path in recovery_stage.rglob('*'):
                    if path.is_file():
                        store_owner._set_file_read_only(path)
            manifest = pa_records._manifest(key, identity_document, records, redundancy)
            store_owner._write_json(generation_stage/pa_records.MANIFEST_NAME, manifest)
            store_owner._seal_generation_files(generation_stage, manifest)
            generation_sha256 = manifest['generation_sha256']
            key_root = cache_root/key
            generation = key_root/'generations'/generation_sha256
            generation.parent.mkdir(parents=True, exist_ok=True)
            os.replace(generation_stage, generation)
            if redundancy is not None:
                recovery = key_root/pa_records.RECOVERY_DIRECTORY/generation_sha256
                recovery.parent.mkdir(parents=True, exist_ok=True)
                os.replace(recovery_stage, recovery)
            store_owner._write_json(key_root/pa_records.POINTER_NAME,
                dict(cache_key=key, generation_sha256=generation_sha256))
            document.update(status='published', generation_sha256=generation_sha256)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
    store_owner._write_transaction(transaction_directory/pa_records.TRANSACTION_NAME, document)
    if publish:
        for directory in (payload, scratch):
            _remove_fixture_tree(directory)
            directory.mkdir()
    return pa_records.TransactionAdvance(cache_key=key, status=document['status'],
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

    def _manifest_record(self, generation):
        return file_record(generation / pa_records.MANIFEST_NAME)

    def test_v1_v2_history_read_exact_members_without_materialization(self):
        for policy, schema in (('none', 1), ('xor', 2)):
            with self.subTest(policy=policy):
                cache = self.root / ('cache-' + policy)
                published = write_historical_family(cache, identity(), self.source, self.names, recovery_policy=policy)
                generation = published.generation_directory
                before = {str(p.relative_to(cache)): p.read_bytes() for p in cache.rglob('*') if p.is_file()}
                result = read_recorded_pa_family(self._manifest_record(generation),
                    expected_cache_key=published.cache_key, expected_filenames=self.names)
                self.assertEqual(result['schema_version'], schema)
                self.assertEqual(result['files'], pa_family_inventory(self.source, self.names))
                self.assertEqual(before, {str(p.relative_to(cache)): p.read_bytes() for p in cache.rglob('*') if p.is_file()})
                self.assertFalse((self.root / 'consumer').exists())

    def test_history_missing_tamper_and_subset_guards(self):
        generation = write_historical_family(self.root/'missing', identity(), self.source, self.names,
            recovery_policy='xor').generation_directory
        bound = self._manifest_record(generation)
        member = generation/'field.pa1'
        member.chmod(0o666)
        member.unlink()
        with self.assertRaises(PAFamilyCacheError):
            read_recorded_pa_family(bound)
        subset = read_recorded_pa_subset(bound, ['field.pa0'])
        self.assertEqual(subset['files'], pa_family_inventory(self.source, self.names))
        with self.assertRaisesRegex(PAFamilyCacheError, 'subset is absent'):
            read_recorded_pa_subset(bound, ['outside.pa'])
        member.write_bytes(b'XXX')
        with self.assertRaises(PAFamilyCacheError):
            read_recorded_pa_family(bound)

    def test_damaged_history_fails_without_repair_or_cache_state_writes(self):
        cache = self.root/'damaged-read-only'
        generation = write_historical_family(cache, identity(), self.source, self.names,
            recovery_policy='xor').generation_directory
        bound = self._manifest_record(generation)
        member = generation/'field.pa1'
        member.chmod(0o666)
        member.write_bytes(b'XXX')
        before = {str(p.relative_to(cache)): p.read_bytes() for p in cache.rglob('*') if p.is_file()}
        with self.assertRaises(PAFamilyCacheError):
            read_recorded_pa_family(bound)
        self.assertEqual(before, {str(p.relative_to(cache)): p.read_bytes() for p in cache.rglob('*') if p.is_file()})

    def test_exact_transaction_reader_does_not_update_legacy_ledger(self):
        artifacts = self.root/'artifacts'
        artifacts.mkdir()
        cache = artifacts/'common/simion/pa_family_cache'
        capacity_ledger.initialize_capacity_ledger(artifacts, objects=[])
        published = write_historical_family(cache, identity(), self.source, self.names)
        before = capacity_ledger.load_capacity_ledger(artifacts)
        transaction = published.transaction_directory / pa_records.TRANSACTION_NAME
        bound = file_record(transaction)
        original = transaction.read_bytes()
        result = read_recorded_pa_transaction(bound)
        self.assertEqual(result['cache_key'], published.cache_key)
        self.assertEqual(transaction.read_bytes(), original)
        self.assertEqual(capacity_ledger.load_capacity_ledger(artifacts), before)
        transaction.write_text(original.decode('utf-8') + ' ', encoding='utf-8')
        with self.assertRaises(AssertionError):
            read_recorded_pa_transaction(bound)

    def test_archived_reader_preserves_ledger_lease_and_source_state(self):
        from msplatform.execution import capacity_protection
        from tests.test_support.capacity_protection_witness import write_lease
        artifacts = self.root/'managed-artifacts'
        artifacts.mkdir()
        cache = artifacts/'platform/simion/pa_family_cache'
        capacity_ledger.initialize_capacity_ledger(artifacts, objects=[])
        published = write_historical_family(cache, identity(), self.source, self.names)
        key_root = cache/published.cache_key
        record_historical_object(artifacts, path=key_root, object_class='published_cache',
            bytes_count=sum(p.stat().st_size for p in key_root.rglob('*') if p.is_file()), status='ready',
            identity=published.generation_sha256, owner='historical-owner')
        write_lease(artifacts, lease_id='history-consumer', owner='history-consumer',
                    protected_cache_keys=[published.cache_key])
        ledger = capacity_ledger.load_capacity_ledger(artifacts)
        leases = capacity_protection.load_capacity_protection_leases(artifacts)
        before = {str(p.relative_to(cache)): p.read_bytes() for p in cache.rglob('*') if p.is_file()}
        read_recorded_pa_family(self._manifest_record(published.generation_directory))
        self.assertEqual(capacity_ledger.load_capacity_ledger(artifacts), ledger)
        self.assertEqual(capacity_protection.load_capacity_protection_leases(artifacts), leases)
        self.assertEqual(before, {str(p.relative_to(cache)): p.read_bytes() for p in cache.rglob('*') if p.is_file()})

    def test_private_worker_refuses_flat_history_actions_and_current_selection(self):
        from msplatform.storage import ArtifactStore
        published = write_historical_family(self.root/'history', identity(), self.source, self.names)
        store = ArtifactStore(self.root/'store')
        for action in ('probe', 'materialize', 'advance-transaction'):
            with self.subTest(action=action), redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                main(['--action', action, '--store-root', str(store.root)])
        with self.assertRaisesRegex(PAFamilyCacheError, 'different Store'):
            store_owner.select_store_pa_producer_transaction(store,
                published.transaction_directory/pa_records.TRANSACTION_NAME)
        transaction = store.root / 'archived.json'
        transaction.write_bytes((published.transaction_directory/pa_records.TRANSACTION_NAME).read_bytes())
        with self.assertRaisesRegex(PAFamilyCacheError, 'archived evidence'):
            store_owner.select_store_pa_producer_transaction(store, transaction)
        bound = self._manifest_record(published.generation_directory)
        altered = dict(bound, sha256='F'*64)
        with self.assertRaises(AssertionError):
            read_recorded_pa_family(altered)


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
    def test_regional_producer_replays_exact_bank_without_endpoint_callback(self):
        from contextlib import ExitStack, nullcontext
        from types import SimpleNamespace
        from msplatform.applications.native_pa_stages import hold_regional_fast_adjust_family

        baseline = file_record(self.source / 'field.pa', 'solver_native_binary')
        regions = (dict(label='single_region', grid=dict(dimensions=[3, 3, 3], pitch_mm=[1., 1., 1.],
                       origin_mm=[0., 0., 0.]), seed_gem='canonical inert GEM', scalar_pa=baseline,
                       geometry_authority=file_record(self.source / 'other.pa', 'required_evidence'), surface=None),)
        names = ('basis_sources.json', 'single_region.pa0', 'single_region.pa1', 'single_region.pa2')
        for name in names:
            (self.source / name).write_bytes(name.encode())
        made = []
        real_probe = store_owner.probe_store_pa_family_cache

        from msplatform.adapters.simion.resources import native_resource_path
        verifier_name = 'verify_regional_fast_adjust_family.lua'
        current = file_sha256(native_resource_path(verifier_name))

        def cache(store, current, filenames):
            self.assertEqual(set(filenames), set(names))
            evidence = self._evidence(names)
            witness = json.loads(evidence.read_bytes())
            witness['verifier_sha256'] = file_sha256(native_resource_path(verifier_name))
            witness['cache_key'] = canonical_pa_family_cache_key(current)
            evidence.write_text(json.dumps(witness), encoding='utf-8')
            with patch.object(store_owner, 'probe_store_pa_family_cache', real_probe):
                publication = store_owner.publish_store_pa_family_cache(store, current, self.source, names, evidence)
            made.append(publication)
            for name in names:
                (publication.generation_directory / name).chmod(stat.S_IREAD)
            return SimpleNamespace(disposition=CacheDisposition.HIT, cache_key=publication.manifest['cache_key'],
                                   generation_directory=publication.generation_directory)

        with patch.object(store_owner, 'probe_store_pa_family_cache', side_effect=cache), patch(
                'msplatform.execution.native_source_guard.guard_ready_store_evidence',
                return_value=nullcontext(({}, lambda records, **opts: self.assertEqual(records, [baseline if opts else regions[0]['geometry_authority']])))):
            with ExitStack() as held:
                result = hold_regional_fast_adjust_family(held, SimpleNamespace(tools={'simion': self.source/'field.pa'}),
                    artifact_store=self.store, geometry_identity={'source': 'inert'}, boundary_policy='bounded',
                    phase='steady', axis_ids=['a'], voltages=[{'a': 1.}, {'a': 2.}],
                    baseline=({'sha256': 'F'*64}, regions), load_endpoints=lambda: self.fail('would solve'),
                    stage={}, policy={})
                self.assertEqual(result['asset_id'], made[0].asset_id)
                self.assertEqual(result['generation_sha256'], made[0].manifest['generation_sha256'])
                region, = result['regions']
                self.assertEqual(region['boundary'], baseline)
                self.assertEqual(len(region['members']), 2)
                self.assertTrue(all(r['retention_role'] == 'solver_native_binary' for r in region['members']))
                pin = {k: result[k] for k in ('cache_key', 'generation_sha256')}

                def pinned(selection, boundary='bounded'):
                    return hold_regional_fast_adjust_family(held, SimpleNamespace(tools={'simion': self.source/'field.pa'}),
                        artifact_store=self.store, geometry_identity={'source': 'inert'}, boundary_policy=boundary,
                        phase='steady', axis_ids=['a'], voltages=[{'a': 1.}, {'a': 2.}],
                        baseline=({'sha256': 'F'*64}, regions), load_endpoints=lambda: self.fail('unexpected solve'),
                        stage={}, policy={}, reuse_family=selection)

                with patch.object(store_owner, 'probe_store_pa_family_cache', side_effect=AssertionError('rebuild')):
                    self.assertEqual(pinned(pin), result)
                    with self.assertRaisesRegex(ValueError, 'requested field'):
                        pinned(pin, 'changed')
                    with self.assertRaises(ValueError):
                        pinned(dict(pin, generation_sha256='0'*64))
                    with self.assertRaises(ValueError):
                        pinned({})
                upgraded = self.root / 'stricter.lua'
                upgraded.write_text('-- stricter verifier', encoding='utf-8')
                with patch('msplatform.adapters.simion.resources.native_resource_path',
                           side_effect=lambda name: upgraded if name == verifier_name else native_resource_path(name)), patch.object(
                               store_owner, 'probe_store_pa_family_cache', real_probe):
                    for selection in (None, pin):
                        with self.subTest(selection=selection), self.assertRaisesRegex(ValueError, 'independent reopen'):
                            pinned(selection)
                from msplatform.adapters.simion.pa_identity import require_regional_field_match, require_regional_reopen
                sealed = made[0].manifest['identity']
                builders = sealed['builder_identity']
                script = 'assemble_native_fast_adjust_family.lua'
                for name in builders:
                    changed = dict(builders, **{name: 'F'*64})
                    with self.subTest(name=name), self.assertRaises(ValueError):
                        require_regional_field_match(sealed, dict(sealed, builder_identity=changed))
                legacy = dict(builders, **{
                    script: 'CAD1261472DD0DF68757F0AE286F790295EA882BACC46F6596160BAE124D4E83',
                    'native_pa_stages.py': '4C5656959EA2249D39909BB41915A3FC87F6F097DEEA70A026BAF9110F5E0176',
                    'pa_family_store.py': '43ACF9E47FE4658783D5147B5574C0D1BE60C143AEAC67BDBC47D548E7DE9D3D'})
                prior = dict(sealed, builder_identity=legacy)
                verified = 'C76EA4AEF16456D18EE6B7BD529390CF277C98E81163C931728682A91B617268'
                require_regional_field_match(prior, sealed)
                require_regional_reopen(verified, current)
                for stale in (verified, current, None):
                    with self.assertRaisesRegex(ValueError, 'reopen'):
                        require_regional_reopen(stale, file_sha256(upgraded))
                mixed = dict(legacy, **{script: builders[script]})
                with self.assertRaisesRegex(ValueError, 'generation'):
                    require_regional_field_match(dict(prior, builder_identity=mixed), sealed)
                with self.assertRaisesRegex(ValueError, 'reopen'):
                    require_regional_reopen(legacy[script], current)

        # Between the first MISS and the native stage acquiring the builder,
        # another owner can publish the exact same current generation.
        from contextlib import contextmanager
        stops = []

        @contextmanager
        def owner(*args, **kwargs):
            try:
                yield {}
            except Exception as failure:
                stops.append(str(failure))
                raise

        def execute(_context, *, action, **_):
            return action(None)

        ready = real_probe(self.store, made[0].manifest['identity'], names)
        miss = SimpleNamespace(disposition=CacheDisposition.MISS, cache_key=ready.cache_key)
        with patch.object(store_owner, 'probe_store_pa_family_cache', side_effect=[miss, ready]), patch.object(
                store_owner, 'hold_private_pa_builders', return_value=({}, (), None)), patch(
                'msplatform.execution.native_source_guard.guard_ready_store_evidence',
                return_value=nullcontext(({}, lambda *_args, **_kwargs: None))), patch(
                'msplatform.execution.owner.standalone_native_store', side_effect=owner), patch(
                'msplatform.execution.owner.run_managed_stage', side_effect=execute) as stage:
            with ExitStack() as held:
                raced = hold_regional_fast_adjust_family(
                    held, SimpleNamespace(tools={'simion': self.source/'field.pa'}),
                    artifact_store=self.store, geometry_identity={'source': 'inert'}, boundary_policy='bounded',
                    phase='steady', axis_ids=['a'], voltages=[{'a': 1.}, {'a': 2.}],
                    baseline=({'sha256': 'F'*64}, regions), load_endpoints=lambda: [({'sha256': 'E'*64}, regions)],
                    stage={'limits': {'transient_run_directory_bytes': 32*1024**2,
                                      'compact_final_retained_bytes': 32*1024**2}, 'artifact_retention': {}}, policy={})
                self.assertEqual(raced['generation_sha256'], result['generation_sha256'])
                self.assertEqual(raced['asset_id'], result['asset_id'])
        stage.assert_called_once()
        self.assertEqual(stops, ['Another owner published this regional PA generation before build'])

        with self.store.inplace_asset('simion_pa_family', made[0].manifest['store_key']) as _pending, patch.object(
                store_owner, 'probe_store_pa_family_cache',
                return_value=SimpleNamespace(disposition=CacheDisposition.MISS, cache_key=made[0].manifest['cache_key'])), patch(
                'msplatform.execution.native_source_guard.guard_ready_store_evidence',
                return_value=nullcontext(({}, lambda *_args, **_kwargs: None))):
            with ExitStack() as held, self.assertRaisesRegex(PAFamilyCacheError, 'builder is unfinished'):
                hold_regional_fast_adjust_family(
                    held, SimpleNamespace(tools={'simion': self.source/'field.pa'}),
                    artifact_store=self.store, geometry_identity={'source': 'inert'}, boundary_policy='bounded',
                    phase='steady', axis_ids=['a'], voltages=[{'a': 1.}, {'a': 2.}],
                    baseline=({'sha256': 'F'*64}, regions), load_endpoints=lambda: self.fail('would solve'),
                    stage={'limits': {'transient_run_directory_bytes': 32*1024**2,
                                      'compact_final_retained_bytes': 32*1024**2}}, policy={})

        # A first build in an otherwise empty Store stopped after freezing
        # its members but before any independent verifier completed.
        import subprocess
        import sys
        from msplatform.storage import ArtifactStore

        first_store = ArtifactStore(self.root / "interrupted")
        bank_identity = made[0].manifest['identity']
        key = made[0].manifest['store_key']
        with first_store.inplace_asset('native_stage', 'first-writer') as (stage_id, run_root, claim_id, _):
            config = run_root / 'runs' / 'fixture-run' / 'run_config.json'
            config.parent.mkdir(parents=True)
            config.write_text('{"run_id":"fixture-run"}', encoding='utf-8')
            with store_owner.hold_store_pa_family_builder(first_store, bank_identity, names,
                    producer_run_config=config, stage_asset_id=stage_id, stage_claim_id=claim_id) as (
                    asset_id, directory, _, _):
                subprocess.run([sys.executable, '-B', '-c',
                    'from pathlib import Path; import sys; '
                    '[Path(sys.argv[1], name).write_bytes(name.encode()) for name in sys.argv[2:]]',
                    str(directory / 'payload'), *names], cwd=directory / 'payload', timeout=30, check=True)
                pending = store_owner.advance_private_pa_family(directory, asset_id, bank_identity, names)
                self.assertEqual(pending.action_required, 'verify')
                self.assertIsNotNone(pending.inventory_sha256)
        transaction = directory / 'transaction.json'
        self.assertIsNone(json.loads(transaction.read_bytes())['verification'])
        paths = (config, transaction, *(directory / 'payload' / name for name in names))
        before = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in paths}

        reopened = ArtifactStore(first_store.root)
        self.assertEqual(reopened.asset_status(asset_id)['state'], 'publishing')
        self.assertIsNone(reopened.find_asset(key))
        with patch('msplatform.execution.native_source_guard.guard_ready_store_evidence',
                return_value=nullcontext(({}, lambda *_args, **_kwargs: None))), patch(
                'msplatform.execution.owner.run_managed_stage',
                side_effect=AssertionError('unexpected build or verifier dispatch')) as dispatch:
            with ExitStack() as held, self.assertRaisesRegex(PAFamilyCacheError, 'builder is unfinished'):
                hold_regional_fast_adjust_family(
                    held, SimpleNamespace(tools={'simion': self.source/'field.pa'}),
                    artifact_store=reopened, geometry_identity={'source': 'inert'}, boundary_policy='bounded',
                    phase='steady', axis_ids=['a'], voltages=[{'a': 1.}, {'a': 2.}],
                    baseline=({'sha256': 'F'*64}, regions), load_endpoints=lambda: self.fail('would solve'),
                    stage={'limits': {'transient_run_directory_bytes': 32*1024**2,
                                      'compact_final_retained_bytes': 32*1024**2}}, policy={})
            dispatch.assert_not_called()
        self.assertEqual({path: (path.read_bytes(), path.stat().st_mtime_ns) for path in paths}, before)
        self.assertEqual(reopened.asset_status(asset_id)['state'], 'publishing')
        self.assertIsNone(reopened.find_asset(key))
        self.assertFalse((directory / 'generation').exists())

    def test_native_regional_reopen_requires_original_combined_baseline(self):
        import subprocess
        from msplatform.adapters.simion.resources import native_resource_path

        lua = os.environ.get('SIMION_LUA_EXE') or shutil.which('lua') or shutil.which('lua5.1')
        if not lua:
            self.skipTest('standalone Lua interpreter required')
        composition = self.root / 'fake_composer.lua'
        spec = self.root / 'spec.lua'
        runner = self.root / 'runner.lua'
        composition.write_text('return function() return function() return tonumber(arg.expected),1,2,3 end end',
                               encoding='ascii')
        spec.write_text('return {scalar_adapter=arg.composer, response_count=2,'
                        'inventory_sha256=string.rep("F",64), levels={{label="only",stem="out",'
                        'dimensions={3,3,3}, pitch_mm={1,1,1}, origin_mm={0,0,0},'
                        'sources={"baseline.pa","endpoint.pa"}}}}', encoding='ascii')
        runner.write_text('''
local program,spec,composer,expected=arg[1],arg[2],arg[3],arg[4]
arg={'--regional-reopen',spec,composer=composer,expected=expected}
local pa={nx=3,ny=3,nz=3,dx_mm=1,dy_mm=1,dz_mm=1,
  symmetry='3dplanar[x]',potential_type='electric',debug_max_voltage=100000}
function pa:point() return 500,false end
function pa:potential_vc(x,y,z)
  assert(x==1 and y==1 and z==1, 'baseline must use the runtime sample coordinate')
  return 499.9999685
end
function pa:close() end
simion={pas={open=function() return pa end}}
dofile(program)
''', encoding='ascii')
        for voltage, expected in (('499.9999685', 0), ('500', 1), ('501', 1)):
            with self.subTest(voltage=voltage):
                result = subprocess.run([lua, str(runner), str(native_resource_path(
                    'verify_regional_fast_adjust_family.lua')), str(spec), str(composition), voltage],
                    cwd=self.root, capture_output=True, text=True, timeout=15)
                self.assertEqual(result.returncode, expected, result.stderr)
                if expected == 0:
                    self.assertIn('SIMION_REGIONAL_FAST_ADJUST_REOPEN=PASS ' + 'F'*64, result.stdout)
                else:
                    self.assertNotIn('SIMION_REGIONAL_FAST_ADJUST_REOPEN=PASS', result.stdout)
                    self.assertIn('combined regional baseline differs', result.stderr)

    def test_owned_inventory_projects_explicit_roles_without_reinventoring(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work).resolve()
            evidence, payload = root / 'science.pa1', root / 'opaque'
            evidence.write_bytes(b'proof')
            payload.write_bytes(b'field')
            items = [{'name': p.name, 'bytes': p.stat().st_size, 'sha256': file_sha256(p)}
                     for p in (evidence, payload)]
            for p in (evidence, payload):
                p.chmod(stat.S_IREAD)
            try:
                roles = {evidence.name: 'required_evidence', payload.name: 'solver_native_binary'}
                with patch.object(store_owner, 'file_sha256', side_effect=AssertionError('rehashed inventory')):
                    records = store_owner.pa_family_file_records(root, items, roles)
                self.assertEqual(records[evidence.name]['retention_role'], 'required_evidence')
                self.assertEqual(records[payload.name]['retention_role'], 'solver_native_binary')
                self.assertEqual([r['sha256'] for r in records.values()], [r['sha256'] for r in items])
                for wrong in ({'absent': 'required_evidence'}, {payload.name: 'unclassified'}):
                    with self.subTest(wrong=wrong), self.assertRaisesRegex(PAFamilyCacheError, 'explicit roles'):
                        store_owner.pa_family_file_records(root, items, wrong)
                payload.chmod(stat.S_IREAD | stat.S_IWRITE)
                with self.assertRaisesRegex(PAFamilyCacheError, 'not sealed in place'):
                    store_owner.pa_family_file_records(root, items, roles)
            finally:
                for p in (evidence, payload):
                    p.chmod(stat.S_IREAD | stat.S_IWRITE)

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
            "inventory_sha256": canonical_json_sha256(records),
            "verification_output_path": str(log),
        }), encoding="utf-8")
        return evidence

    def test_store_publish_reopen_reuse_and_independent_member_slots(self):
        first = store_owner.publish_store_pa_family_cache(
            self.store, identity(), self.source, ["field.pa"], self._evidence(["field.pa"]),
        )
        self.assertEqual(first.disposition, CacheDisposition.PUBLISHED)
        self.assertEqual(first.manifest["schema_version"], 3)
        repeated = store_owner.publish_store_pa_family_cache(
            self.store, identity(), self.source, ["field.pa"], self._evidence(["field.pa"]),
        )
        self.assertEqual(repeated.disposition, CacheDisposition.HIT)
        self.assertEqual(repeated.asset_id, first.asset_id)
        other = store_owner.publish_store_pa_family_cache(
            self.store, identity(), self.source, ["other.pa"], self._evidence(["other.pa"]),
        )
        self.assertNotEqual(other.asset_id, first.asset_id)
        self.assertNotEqual(other.store_key, first.store_key)
        output = store_owner.materialize_store_pa_family_cache(
            self.store, identity(), ["field.pa"], self.root / "consumer",
        )
        self.assertEqual((output.destination_directory / "field.pa").read_bytes(), b"field")
        self.assertFalse((output.destination_directory / "other.pa").exists())

    def test_metadata_only_hold_authenticates_exact_manifest_against_store(self):
        published = store_owner.publish_store_pa_family_cache(
            self.store, identity(), self.source, ["field.pa"], self._evidence(["field.pa"]),
        )
        selectors = (published.manifest["cache_key"], published.manifest["generation_sha256"])
        with patch.object(pa_records, "_verify_payload_record", side_effect=AssertionError("payload was rehashed")):
            with store_owner.hold_store_pa_family_generation(self.store, *selectors, verify_payload=False) as held:
                self.assertEqual((held[0], held[2]), (published.asset_id, published.manifest))
            manifest_path = published.generation_directory / pa_records.MANIFEST_NAME
            sealed_bytes = manifest_path.read_bytes()
            manifest_path.chmod(stat.S_IWRITE)
            manifest_path.write_bytes(sealed_bytes + b" ")
            # The manifest is still logically identical, so generation
            # digest validation alone does not protect its frozen bytes.
            with self.assertRaisesRegex(PAFamilyCacheError, "manifest differs from its sealed catalog"):
                with store_owner.hold_store_pa_family_generation(self.store, *selectors, verify_payload=False):
                    self.fail("read accepted replaced manifest bytes")

    def test_store_missing_and_tampered_payload_fail_closed(self):
        missing = store_owner.probe_store_pa_family_cache(self.store, identity(), ["field.pa"])
        self.assertEqual(missing.disposition, CacheDisposition.MISS)
        published = store_owner.publish_store_pa_family_cache(
            self.store, identity(), self.source, ["field.pa"], self._evidence(["field.pa"]),
        )
        member = published.generation_directory / "field.pa"
        member.chmod(stat.S_IWRITE)
        member.write_bytes(b"XXXXX")
        with self.assertRaisesRegex(ValueError, "READY asset inventory"):
            store_owner.probe_store_pa_family_cache(self.store, identity(), ["field.pa"])
        with self.assertRaisesRegex(ValueError, "READY asset inventory"):
            store_owner.materialize_store_pa_family_cache(
                self.store, identity(), ["field.pa"], self.root / "refused",
            )

    def test_store_claim_and_pin_protect_gc(self):
        published = store_owner.publish_store_pa_family_cache(
            self.store, identity(), self.source, ["field.pa"], self._evidence(["field.pa"]), pin_reason="test pin",
        )
        self.assertEqual(self.store.collect(1)["released_bytes"], 0)
        with self.store.claim(published.asset_id):
            self.store.pin(published.asset_id, False)
            self.assertEqual(self.store.collect(1)["released_bytes"], 0)
        self.assertGreater(self.store.collect(1)["released_bytes"], 0)
        self.assertEqual(store_owner.probe_store_pa_family_cache(
            self.store, identity(), ["field.pa"]).disposition, CacheDisposition.MISS)

    def test_private_worker_cannot_recover_store_wide_publications(self):
        unopened_store = self.root / "unopened-store"
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as refused:
            main(["--action", "store-recover", "--store-root", str(unopened_store)])
        self.assertEqual(refused.exception.code, 2)
        self.assertFalse(unopened_store.exists())

    def test_store_interrupted_publication_recovers_without_rebuild(self):
        import msplatform.storage.store as store_module
        original = store_module.os.replace
        def interrupt_asset_replace(source, destination):
            if Path(destination).parent.parent.name == "simion_pa_family":
                raise OSError("injected publication interruption")
            return original(source, destination)
        with patch.object(store_module.os, "replace", side_effect=interrupt_asset_replace):
            with self.assertRaisesRegex(OSError, "injected publication interruption"):
                store_owner.publish_store_pa_family_cache(
                    self.store, identity(), self.source, ["field.pa"], self._evidence(["field.pa"]),
                )
        recovered = self.store.recover_publications()
        self.assertEqual(len(recovered), 1)
        probe = store_owner.probe_store_pa_family_cache(self.store, identity(), ["field.pa"])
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
            "verifier_sha256": file_sha256(verifier),
            "verification_output_path": str(log), "verification_output_sha256": file_sha256(log),
        }

    def test_store_transaction_resumes_independent_missing_members(self):
        names = ("a.pa#", "b.pa0", "c.pa1")
        first = store_owner.advance_store_pa_family_transaction(self.store, identity(), names)
        self.assertEqual(first.action_required, "build")
        self.assertEqual(first.missing_files, names)
        transaction_path = first.transaction_directory / pa_records.TRANSACTION_NAME
        key, document = store_owner.select_store_pa_producer_transaction(self.store, transaction_path)
        self.assertEqual(key, first.cache_key)
        self.assertEqual(document['store_key'], pa_records.pa_family_store_key(identity(), names))
        forged = dict(document, store_key='wrong')
        store_owner._write_transaction(transaction_path, forged)
        with self.assertRaisesRegex(PAFamilyCacheError, 'Store PA transaction key differs'):
            store_owner.select_store_pa_producer_transaction(self.store, transaction_path)
        store_owner._write_transaction(transaction_path, document)
        (first.build_directory / "a.pa#").write_bytes(b"raw")
        second = store_owner.advance_store_pa_family_transaction(self.store, identity(), names)
        self.assertEqual(second.action_required, "build")
        self.assertEqual(second.missing_files, ("b.pa0", "c.pa1"))
        self.assertEqual((second.build_directory / "a.pa#").read_bytes(), b"raw")
        (second.build_directory / "b.pa0").write_bytes(b"zero")
        (second.build_directory / "c.pa1").write_bytes(b"one")
        sealed = store_owner.advance_store_pa_family_transaction(self.store, identity(), names)
        self.assertEqual(sealed.action_required, "verify")
        published = store_owner.advance_store_pa_family_transaction(
            self.store, identity(), names, verification_evidence=self._evidence(sealed),
        )
        self.assertEqual(published.action_required, "complete")
        repeated = store_owner.advance_store_pa_family_transaction(self.store, identity(), names)
        self.assertEqual(repeated.action_required, "complete")
        self.assertEqual(repeated.generation_sha256, published.generation_sha256)
        self.assertEqual(repeated.generation_directory, published.generation_directory)

    def test_post_verifier_same_size_payload_tamper_refuses_ready(self):
        names = ('a.pa0',)
        first = store_owner.advance_store_pa_family_transaction(self.store, identity(), names)
        member = first.build_directory / names[0]
        member.write_bytes(b'held')
        pending = store_owner.advance_store_pa_family_transaction(self.store, identity(), names)
        self.assertEqual(pending.action_required, 'verify')
        # Model a change after reopening has stopped and its OS handles close.
        member.chmod(stat.S_IWRITE)
        member.write_bytes(b'evil')
        with self.assertRaises(PAFamilyCacheError):
            store_owner.advance_store_pa_family_transaction(self.store, identity(), names,
                verification_evidence=self._evidence(pending))
        self.assertIsNone(self.store.find_asset(pa_records.pa_family_store_key(identity(), names)))

    def test_private_generation_waits_for_explicit_store_publication(self):
        names = ('a.pa#', 'b.pa0', 'c.pa1')
        first = store_owner.advance_store_pa_family_transaction(self.store, identity(), names)
        for name in names:
            (first.build_directory / name).write_bytes(name.encode())
        sealed = store_owner.advance_store_pa_family_transaction(self.store, identity(), names)
        evidence = self._evidence(sealed)
        asset = json.loads((first.transaction_directory / pa_records.TRANSACTION_NAME).read_text())['owner']
        key = pa_records.pa_family_store_key(identity(), names)
        with self.store.adopt_inplace_asset(asset, expected_key=key) as (_, directory, publish):
            with patch.object(self.store, '_db', side_effect=AssertionError('private worker accessed Store')):
                private = store_owner.advance_private_pa_family(directory, asset, identity(), names,
                    verification_evidence=evidence)
            with self.assertRaises(PAFamilyCacheError):
                store_owner.advance_private_pa_family(directory, 'wrong', identity(), names)
            self.assertEqual(private.action_required, 'private_ready')
            self.assertEqual(private.status, 'prepared')
            self.assertIsNone(self.store.find_asset(key))
            pa_records.validate_store_pa_family_cache(private.generation_directory,
                identity=identity(), expected_filenames=names)
            from contextlib import ExitStack
            manifest = pa_records.validate_store_pa_family_cache(private.generation_directory,
                identity=identity(), expected_filenames=names)
            before = {'asset': {'generation_sha256': private.generation_sha256}}
            after = {'asset': {'cache_key': private.cache_key, 'generation_sha256': private.generation_sha256,
                'generation_directory': str(private.generation_directory), 'source_raw': manifest['files'][0],
                'source_responses': manifest['files'][1:]}}
            component = {'identity': identity(), 'expected_files': list(names), 'cache_key': private.cache_key}
            with ExitStack() as held, self.assertRaises((KeyError, ValueError)):
                store_owner.validate_ready_pa_publication(self.store, held, before, after, component)
            completed = store_owner._advance_private_pa_family(asset, directory, identity(), names,
                receipt=None, verification_evidence=evidence, member_recovery=None,
                retained_inventory_recovery=None, published_pin_reason=None)
            self.assertEqual(completed.generation_sha256, private.generation_sha256)
            publish()
            self.assertEqual(self.store.collect(100)['released_bytes'], 0)
        self.assertIsNotNone(self.store.find_asset(key))

    def test_parent_builder_requires_real_stage_claim_and_prior_proof(self):
        names = ('a.pa#', 'b.pa0', 'c.pa1')
        with self.store.inplace_asset('native_stage', 'stage') as (stage, root, claim, _):
            run = root / 'runs' / 'fixture-run'
            run.mkdir(parents=True)
            config = run / 'run_config.json'
            config.write_text('{"run_id":"fixture-run"}', encoding='utf-8')
            kwargs = dict(producer_run_config=config, stage_asset_id=stage, stage_claim_id=claim)
            with self.assertRaises(PAFamilyCacheError):
                with store_owner.hold_store_pa_family_builder(self.store, identity(), names,
                        **dict(kwargs, stage_claim_id='wrong')):
                    pass
            with store_owner.hold_store_pa_family_builder(self.store, identity(), names, **kwargs) as (asset, directory, token, _):
                self.assertEqual(self.store.asset_status(asset)['state'], 'publishing')
                self.assertEqual(json.loads((directory / 'transaction.json').read_text())['producer'],
                    {'run_config_path': str(config), 'run_config_sha256': file_sha256(config)})
                with self.store._db() as db:
                    self.assertEqual(db.execute('SELECT asset_id FROM claims WHERE id=?', (token,)).fetchone(),
                                     (asset,))
                config.write_text('{"run_id":"fixture-run","inputs":{}}', encoding='utf-8')
                store_owner.bind_new_pa_builder_config(self.store, asset_id=asset, claim_id=token,
                    directory=directory, producer_run_config=config, identity=identity(), filenames=names)
                self.assertEqual(json.loads((directory / 'transaction.json').read_text())['producer']['run_config_sha256'],
                                 file_sha256(config))
            with self.assertRaisesRegex(PAFamilyCacheError, 'requires stopped producer proof'):
                with store_owner.hold_store_pa_family_builder(self.store, identity(), names, **kwargs):
                    pass

    def test_publication_rejects_wrong_claim_before_any_builder_write(self):
        names = ('a.pa#', 'b.pa0', 'c.pa1')
        with self.store.inplace_asset('simion_pa_family', 'first') as (first, _first_dir, first_claim, _):
            with self.store.inplace_asset('simion_pa_family', 'second') as (second, second_dir, _, _):
                original = second_dir/'transaction.json'; original.write_bytes(b'unchanged')
                with self.assertRaisesRegex(PAFamilyCacheError, 'claim, asset and path differ'):
                    store_owner.publish_held_pa_family(self.store, asset_id=second, claim_id=first_claim,
                        directory=second_dir, seal=lambda: self.fail('unexpected seal'), identity=identity(),
                        filenames=names, session=None, operation_id='simion_build', build_completion=self.root/'missing',
                        context_sha256='a'*64)
                self.assertEqual(original.read_bytes(), b'unchanged')
                self.assertEqual(self.store.asset_status(first)['state'], 'publishing')
                self.assertEqual(self.store.asset_status(second)['state'], 'publishing')

    def test_private_worker_selects_only_parent_stage_descriptor(self):
        from msplatform.applications.pa_family_store import resolve_private_pa_builder
        names = ('a.pa#', 'b.pa0', 'c.pa1')
        with self.store.inplace_asset('native_stage', 'stage') as (stage, root, claim, _):
            run = root / 'runs' / 'fixture-run'
            (run / 'inputs').mkdir(parents=True)
            config = run / 'run_config.json'
            descriptor = run / 'inputs' / 'private_pa_builders.json'
            config.write_text(json.dumps({'run_id': run.name, 'inputs': {'pa_builders': str(descriptor)}}), encoding='utf-8')
            with store_owner.hold_store_pa_family_builder(self.store, identity(), names,
                    producer_run_config=config, stage_asset_id=stage, stage_claim_id=claim) as (asset, directory, _, _):
                document = {'schema_version': 1, 'role': 'private_pa_builders', 'run_id': run.name,
                    'builders': [{'cache_key': canonical_pa_family_cache_key(identity()),
                                  'asset_id': asset, 'directory': str(directory), 'filenames': list(names)}]}
                descriptor.write_text(json.dumps(document), encoding='utf-8')
                self.assertNotEqual(directory.name, asset)
                self.assertEqual(self.store.asset_id_at_path(directory.relative_to(self.store.root)), asset)
                self.assertEqual(resolve_private_pa_builder(descriptor, self.store.root, identity(), names), (asset, directory))
                identity_path = run / 'inputs' / 'identity.json'
                identity_path.write_text(json.dumps(dict(reversed(list(identity().items())))), encoding='utf-8')
                from contextlib import redirect_stdout
                with patch('msplatform.storage.ArtifactStore', side_effect=AssertionError('worker opened Store')):
                    argv = ['--action', 'store-advance', '--store-root', str(self.store.root),
                            '--identity', str(identity_path), '--private-builder-descriptor', str(descriptor), '--filenames']
                    with redirect_stdout(StringIO()) as output:
                        self.assertEqual(main([*argv, ','.join(reversed(names))]), 0)
                    with self.assertRaisesRegex(PAFamilyCacheError, 'unique'):
                        main([*argv, ','.join([*names, names[0]])])
                receipt = json.loads(output.getvalue())
                self.assertEqual(receipt['action_required'], 'build')
                self.assertEqual(receipt['cache_key'], canonical_pa_family_cache_key(identity()))
                from msplatform.storage import ArtifactStore
                other = ArtifactStore(self.root / 'wrong-store')
                with self.assertRaises(PAFamilyCacheError):
                    resolve_private_pa_builder(descriptor, other.root, identity(), names)
                initial = config.read_bytes()
                config.write_bytes(initial + b' ')
                with self.assertRaisesRegex(PAFamilyCacheError, 'owner or producer differs'):
                    resolve_private_pa_builder(descriptor, self.store.root, identity(), names)
                config.write_bytes(initial)
                document['builders'][0]['asset_id'] = 'wrong'
                descriptor.write_text(json.dumps(document), encoding='utf-8')
                with self.assertRaises(PAFamilyCacheError):
                    resolve_private_pa_builder(descriptor, self.store.root, identity(), names)

    def test_unsealed_payload_named_by_original_receipt_is_not_moved(self):
        directory = self.root/'builder'; payload = directory/'payload'; scratch = directory/'build-scratch'
        payload.mkdir(parents=True); scratch.mkdir()
        member = payload/'old.pa'; member.write_bytes(b'original')
        receipt = self.root/'receipt.json'; receipt.write_text(json.dumps({'model': {'path': str(member)}}))
        manifest = {'inputs': {'receipt': file_record(receipt)}, 'outputs': []}
        with self.assertRaisesRegex(PAFamilyCacheError, 'receipt binds'):
            with store_owner._guard_unsealed_source_records(directory, manifest, self.root/'manifest.json'):
                pass
        self.assertEqual(member.read_bytes(), b'original')
        self.assertFalse((directory/'prior-unsealed').exists())

    def test_unsealed_preservation_keeps_bytes_and_refuses_same_source_retry(self):
        directory = self.root/'builder'; payload = directory/'payload'; scratch = directory/'build-scratch'
        payload.mkdir(parents=True); scratch.mkdir()
        (payload/'old.pa').write_bytes(b'old unfinished bytes')
        previous = {'manifest': {'path':'original-manifest'}, 'snapshot': {'path':'original-snapshot'}}
        manifest = {'run_id':'fixture-old','inputs':{},'outputs':[]}
        journal = store_owner._preserve_unsealed_builder(directory, manifest, {'status':'building','files':[]}, previous)
        self.assertEqual((journal.parent/'payload/old.pa').read_bytes(), b'old unfinished bytes')
        self.assertEqual(json.loads(journal.read_text())['source_manifest'], previous['manifest'])
        with self.assertRaisesRegex(PAFamilyCacheError, 'conflicting directory'):
            store_owner._preserve_unsealed_builder(directory, manifest, {'status':'building','files':[]}, previous)
        self.assertEqual((journal.parent/'payload/old.pa').read_bytes(), b'old unfinished bytes')

    def test_store_transaction_replays_persisted_manifest_after_rename_interruption(self):
        names = ("field.pa",)
        first = store_owner.advance_store_pa_family_transaction(self.store, identity(), names)
        (first.build_directory / "field.pa").write_bytes(b"field")
        sealed = store_owner.advance_store_pa_family_transaction(self.store, identity(), names)
        original = store_owner.os.replace
        def interrupt(source, destination):
            if Path(destination).name == "generation":
                raise OSError("injected rename interruption")
            return original(source, destination)
        with patch.object(store_owner.os, "replace", side_effect=interrupt):
            with self.assertRaisesRegex(OSError, "injected rename interruption"):
                store_owner.advance_store_pa_family_transaction(
                    self.store, identity(), names, verification_evidence=self._evidence(sealed),
                )
        recovered = store_owner.advance_store_pa_family_transaction(self.store, identity(), names)
        self.assertEqual(recovered.action_required, "complete")
        self.assertEqual((recovered.generation_directory / "field.pa").read_bytes(), b"field")

    def test_store_transaction_recovers_after_generation_before_store_seal(self):
        names = ("field.pa",)
        first = store_owner.advance_store_pa_family_transaction(self.store, identity(), names)
        (first.build_directory / "field.pa").write_bytes(b"field")
        sealed = store_owner.advance_store_pa_family_transaction(self.store, identity(), names)
        evidence = self._evidence(sealed)
        with patch.object(self.store, "_recover_inplace_asset", side_effect=OSError("injected seal interruption")):
            with self.assertRaisesRegex(OSError, "injected seal interruption"):
                store_owner.advance_store_pa_family_transaction(
                    self.store, identity(), names, verification_evidence=evidence,
                )
        recovered = store_owner.advance_store_pa_family_transaction(self.store, identity(), names)
        self.assertEqual(recovered.action_required, "complete")
        self.assertEqual((recovered.generation_directory / "field.pa").read_bytes(), b"field")
        self.assertEqual(recovered.missing_files, ())

    def test_store_field_audit_uses_claimed_copied_native_evidence(self):
        from msplatform.adapters.simion.field_audit import audit_input_identity
        names = ("field.pa",)
        first = store_owner.advance_store_pa_family_transaction(self.store, identity(), names)
        (first.build_directory / "field.pa").write_bytes(b"field")
        sealed = store_owner.advance_store_pa_family_transaction(self.store, identity(), names)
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
                  "audit_verifier_sha256": file_sha256(verifier)}
        log = self.root / "audit.log"
        log.write_text(json.dumps(report), encoding="utf-8")
        evidence = {
            "schema_version": 1, "role": "simion_pa_family_verification", "status": "pass",
            "cache_key": sealed.cache_key, "inventory_sha256": sealed.inventory_sha256,
            "solver_release": "SIMION 2020", "verifier_path": str(verifier),
            "verifier_sha256": file_sha256(verifier),
            "verification_output_path": str(log), "verification_output_sha256": file_sha256(log),
        }
        published = store_owner.advance_store_pa_family_transaction(
            self.store, identity(), names, verification_evidence=evidence,
        )
        with self.store.claim_key(pa_records.pa_family_store_key(identity(), names)) as selected:
            self.assertIsNotNone(selected)
            _asset_id, directory = selected
            generation = store_owner._store_asset_generation(directory)
            self.assertEqual(generation, published.generation_directory)
            with patch.object(pa_records, '_verify_payload_record', side_effect=AssertionError('native payload reread')):
                manifest = pa_records.validate_store_pa_family_cache(
                    generation, identity=identity(), expected_filenames=names, verify_payload=False)
            log_path = generation / pa_records.STORE_VERIFICATION_LOG_NAME
            selected_log = dict(manifest['verification_log'], path=str(log_path))
            verify_record('copied native audit', selected_log)
            copied_report = json.loads(log_path.read_text(encoding='utf-8'))
            self.assertEqual(copied_report['audit_input_sha256'], audit_input_identity(plan))
            self.assertEqual(copied_report['audit_verifier_sha256'], file_sha256(verifier))
            self.assertEqual(log_path.read_bytes(), log.read_bytes())
            plan['domain_id'] = 'changed'
            self.assertNotEqual(copied_report['audit_input_sha256'], audit_input_identity(plan))
            log_path.chmod(0o666)
            log_path.write_text('tampered audit', encoding='utf-8')
            with self.assertRaises(AssertionError):
                pa_records.validate_store_pa_family_cache(
                    generation, identity=identity(), expected_filenames=names, verify_payload=False)

    def test_store_response_member_recovery_rebuilds_only_bound_mismatch(self):
        exporter = self.root / "export.lua"
        exporter.write_text("-- exporter", encoding="utf-8")
        names = ("field.pa#", "field.pa1", "field.response1.pa", "responses.json")
        recipe = {
            "schema_version": 2, "source_location": "payload", "receipt_name": "responses.json",
            "exporter_path": str(exporter),
            "exports": [{"response_id": 1, "source_name": "field.pa1", "standalone_name": "field.response1.pa"}],
        }
        first = store_owner.advance_store_pa_family_transaction(
            self.store, identity(), names, response_receipt=recipe,
        )
        for name, payload in (("field.pa#", b"raw"), ("field.pa1", b"native"), ("field.response1.pa", b"good")):
            (first.build_directory / name).write_bytes(payload)
        sealed = store_owner.advance_store_pa_family_transaction(self.store, identity(), names)
        self.assertEqual(sealed.action_required, "verify")
        transaction_path = sealed.transaction_directory / "transaction.json"
        document = json.loads(transaction_path.read_text(encoding="utf-8"))
        original_raw = next(row for row in document["files"] if row["name"] == "field.pa#")
        receipt = json.loads((sealed.build_directory / "responses.json").read_text(encoding="utf-8"))
        expected = receipt["responses"][0]["standalone"]
        wrong = dict(expected, sha256="A" * 64)
        document["files"] = [wrong if row["name"] == wrong["name"] else row for row in document["files"]]
        document["inventory_sha256"] = canonical_json_sha256(document["files"])
        store_owner._write_transaction(transaction_path, document)
        request = {
            "schema_version": 1, "role": "simion_pa_family_member_recovery", "cache_key": document["cache_key"],
            "owner": document["owner"], "inventory_sha256": document["inventory_sha256"],
            "receipt": next(row for row in document["files"] if row["name"] == "responses.json"),
            "members": [{"sealed": wrong, "expected": expected, "receipt_record_path": ["responses", 0, "standalone"]}],
        }
        recovery = store_owner.advance_store_pa_family_transaction(
            self.store, identity(), names, member_recovery=request,
        )
        self.assertEqual(recovery.action_required, "build")
        self.assertEqual(recovery.missing_files, ("field.response1.pa",))
        self.assertFalse((recovery.build_directory / "responses.json").exists())
        self.assertEqual((recovery.build_directory / "field.pa1").read_bytes(), b"native")
        self.assertEqual(pa_records.pa_family_inventory(recovery.build_directory, ["field.pa#"])[0], original_raw)
        (recovery.build_directory / "field.response1.pa").write_bytes(b"good")
        replay = store_owner.advance_store_pa_family_transaction(
            self.store, identity(), names, member_recovery=request,
        )
        self.assertEqual(replay.action_required, "verify")
        self.assertEqual((replay.build_directory / "field.response1.pa").read_bytes(), b"good")
        published = store_owner.advance_store_pa_family_transaction(
            self.store, identity(), names, verification_evidence=self._evidence(replay),
        )
        self.assertEqual(published.action_required, "complete")
        self.assertEqual((published.generation_directory / "field.response1.pa").read_bytes(), b"good")


class StoppedRegionalBuildEvidenceTests(unittest.TestCase):
    def test_build_binding_requires_same_stage_family_process_and_release(self):
        import sqlite3
        from contextlib import closing

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run = root / 'runs' / 'previous'
            (run / 'results').mkdir(parents=True)
            config = run / 'run_config.json'
            config.write_text('{}', encoding='utf-8')
            host = root / 'host.sqlite3'
            with closing(sqlite3.connect(host)) as db, db:
                db.execute('CREATE TABLE state (id INTEGER, document TEXT)')
                db.execute('INSERT INTO state VALUES (?,?)', (1, json.dumps({'schema_version': 1, 'records': []})))
            host_info = host.stat()
            release = {'inherited': False, 'token': 'host-token',
                       'result': {'status': 'released', 'token': 'host-token'}, 'error': None}
            operation = {'operation_id': 'build_regional_family',
                         'observation': {'exit_confirmed': True, 'returncode': 0, 'process_id': 123,
                                         'process_started_at_utc_ticks': 100},
                         'resource_release_id': 'release'}
            release_row = {'release_id': 'release', 'completion_receipt': {'host_release': release}}
            proof = {'writers_stopped': True, 'operations': [operation], 'resource_releases': [release_row]}
            completion = run / 'results' / 'execution_completion.json'
            completion.write_text(json.dumps({'writer_completion': proof}), encoding='utf-8')
            manifest = {'run_id': 'previous', 'run_config': {'path': str(config)},
                        'outputs': [{'path': str(completion)}]}
            catalog = root / 'catalog.sqlite3'
            with closing(sqlite3.connect(catalog)) as db, db:
                db.execute('''CREATE TABLE native_bindings(id TEXT, operation_id TEXT, worker_pid INTEGER,
                    worker_started TEXT, host_token TEXT, host_state_path TEXT, host_file_id TEXT,
                    completion TEXT, state TEXT)''')
                db.execute('CREATE TABLE native_binding_controls(binding_id TEXT, control_id TEXT, kind TEXT)')
                db.execute('INSERT INTO native_bindings VALUES (?,?,?,?,?,?,?,?,?)',
                    ('binding', 'build_regional_family', 123, '100', 'host-token', str(host),
                     json.dumps([host_info.st_dev, host_info.st_ino]), json.dumps(proof), 'complete'))
                db.executemany('INSERT INTO native_binding_controls VALUES (?,?,?)',
                    [('binding', 'family-claim', 'claim'), ('binding', 'stage-claim', 'stage_writer')])

            class FixtureStore:
                def _db(self):
                    return closing(sqlite3.connect(catalog))

            store_owner._require_stopped_regional_build(FixtureStore(), 'family-claim', 'stage-claim', manifest)
            for family, stage in [('wrong-family', 'stage-claim'), ('family-claim', 'wrong-stage')]:
                with self.subTest(family=family, stage=stage), self.assertRaises(PAFamilyCacheError):
                    store_owner._require_stopped_regional_build(FixtureStore(), family, stage, manifest)
            operation['observation']['returncode'] = 1
            completion.write_text(json.dumps({'writer_completion': proof}), encoding='utf-8')
            with self.assertRaisesRegex(PAFamilyCacheError, 'successful build'):
                store_owner._require_stopped_regional_build(FixtureStore(), 'family-claim', 'stage-claim', manifest)
            operation['observation']['returncode'] = 0
            operation['observation']['process_id'] = 124
            completion.write_text(json.dumps({'writer_completion': proof}), encoding='utf-8')
            with self.assertRaisesRegex(PAFamilyCacheError, 'binding differs'):
                store_owner._require_stopped_regional_build(FixtureStore(), 'family-claim', 'stage-claim', manifest)

    @unittest.skipUnless(os.name == 'nt' and shutil.which('pwsh'), 'Windows PowerShell required')
    @patch.dict(os.environ, {'MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN': ''})
    def test_stopped_inventory_reopens_under_original_claim(self):
        from dataclasses import replace
        from msplatform.execution.completion import no_particle_batch_completion_api
        from msplatform.execution.native_artifact_controls import protect_native_source_claims
        from msplatform.execution.owner import current_managed_native_store, run_managed_stage
        from msplatform.execution.processes import ProcessExecutionError
        from tests.contracts.test_execution_runtime import NormalOwnerTests

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            helper = NormalOwnerTests()
            policy = root / 'capacity.json'
            policy.write_text(json.dumps(helper._policy()), encoding='utf-8')
            context = replace(helper._context(root), capacity_policy_path=policy)
            context.workspace.mkdir(parents=True)
            names = ('raw.pa0', 'basis.pa1')
            roles = {name: 'solver_native_binary' for name in names}
            family = identity()
            cache_key = canonical_pa_family_cache_key(family)
            plan = {'components': [dict(cacheable=True, role='regional_fast_adjust', identity=family,
                                         cache_key=cache_key, expected_files=names)]}
            observed = {}

            def initial(session):
                store = current_managed_native_store()['store']
                _, builders, _ = store_owner.hold_private_pa_builders(session, store, plan)
                item, = builders
                with protect_native_source_claims(store, (item['claim_id'],)):
                    session.run_process('build_regional_family', executable=Path(sys.executable),
                        arguments=['-c', 'print("inert regional build")'], role='GATE',
                        stage='software_tests', limits=None)
                    payload = item['directory'] / 'payload'
                    for name in names:
                        (payload / name).write_bytes(('inert ' + name).encode())
                    pending = store_owner.advance_private_pa_family(item['directory'], item['asset_id'], family, names)
                    observed.update(asset_id=item['asset_id'], inventory=pending.inventory_sha256,
                                    transaction=item['directory'] / pa_records.TRANSACTION_NAME)
                    try:
                        session.run_process('verify_regional_family', executable=Path(sys.executable),
                            arguments=['-c', 'raise SystemExit(7)'], role='GATE',
                            stage='software_tests', limits=None)
                    except ProcessExecutionError as failure:
                        if not failure.observed_process_exit_confirmed or failure.observed_process_returncode != 7:
                            raise
                        snapshot = store_owner.snapshot_stopped_pa_builder(store, asset_id=item['asset_id'],
                            claim_id=item['claim_id'], directory=item['directory'], identity=family,
                            filenames=names, session=session, operation_id='verify_regional_family')
                        failure.failure_output_paths = [str(snapshot)]
                        raise

            args = helper._arguments(root, initial)
            store = args['artifact_store']
            args.update(run_id='20261212_100000__test__python__regional-old',
                expected_operation_ids=('build_regional_family', 'verify_regional_family'),
                operation_dependencies={'verify_regional_family': ['build_regional_family']},
                action_record=file_record(Path(__file__), 'required_evidence'),
                completion_api=no_particle_batch_completion_api)
            with self.assertRaises(ProcessExecutionError) as failed:
                run_managed_stage(context, **args)
            self.assertEqual((failed.exception.observed_process_exit_confirmed,
                              failed.exception.observed_process_returncode), (True, 7))
            manifest_path = next(store.root.glob('assets/native_stage/*/*/runs/*/run_manifest.json'))
            manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
            snapshot = next(item for item in manifest['outputs']
                            if Path(item['path']).name.startswith('pa_transaction_'))
            previous = {'manifest': file_record(manifest_path, 'required_evidence'), 'snapshot': snapshot,
                        'transaction_path': str(observed['transaction'])}
            old_manifest, old_snapshot = manifest_path.read_bytes(), Path(snapshot['path']).read_bytes()
            old_transaction = json.loads(observed['transaction'].read_text(encoding='utf-8'))
            original_files = {name: (observed['transaction'].parent / 'payload' / name).read_bytes() for name in names}

            def reopen(session, *, fail=False):
                for bad_previous, bad_family, bad_inventory in (
                    (previous, family, '0' * 64),
                    ({**previous, 'snapshot': {**snapshot, 'sha256': '0' * 64}}, family, observed['inventory']),
                    (previous, {**family, 'mesh': {'mm_per_gu': [2, 1, 1]}}, observed['inventory']),
                ):
                    with self.assertRaises((ValueError, PAFamilyCacheError)):
                        with store_owner.hold_stopped_regional_pa_verification(store, previous=bad_previous,
                                identity=bad_family, filenames=names, inventory_sha256=bad_inventory,
                                session=session, roles=roles):
                            self.fail('mismatched source entered the verifier')
                store_key = pa_records.pa_family_store_key(family, names)
                with store.adopt_inplace_asset(observed['asset_id'], expected_key=store_key):
                    with self.assertRaises((ValueError, OSError, TimeoutError)):
                        with store_owner.hold_stopped_regional_pa_verification(store, previous=previous,
                                identity=family, filenames=names, inventory_sha256=observed['inventory'],
                                session=session, roles=roles):
                            self.fail('held builder entered a second verifier')
                payload_file = observed['transaction'].parent / 'payload' / names[0]
                payload_file.chmod(stat.S_IREAD | stat.S_IWRITE)
                payload_file.write_bytes(b'x' * len(original_files[names[0]]))
                payload_file.chmod(stat.S_IREAD)
                try:
                    with self.assertRaises((ValueError, OSError, PAFamilyCacheError)):
                        with store_owner.hold_stopped_regional_pa_verification(store, previous=previous,
                                identity=family, filenames=names, inventory_sha256=observed['inventory'],
                                session=session, roles=roles):
                            self.fail('changed payload entered the verifier')
                finally:
                    payload_file.chmod(stat.S_IREAD | stat.S_IWRITE)
                    payload_file.write_bytes(original_files[names[0]])
                    payload_file.chmod(stat.S_IREAD)
                with store_owner.hold_stopped_regional_pa_verification(store, previous=previous,
                        identity=family, filenames=names, inventory_sha256=observed['inventory'],
                        session=session, roles=roles) as source:
                    self.assertEqual(source['asset_id'], observed['asset_id'])
                    with protect_native_source_claims(store, (source['claim_id'],)):
                        command = ('raise SystemExit(7)' if fail else
                                   'print(' + repr('SIMION_REGIONAL_FAST_ADJUST_REOPEN=PASS '
                                                   + observed['inventory']) + ')')
                        session.run_process('verify_regional_family', executable=Path(sys.executable),
                            arguments=['-c', command],
                            role='GATE', stage='software_tests', limits=None,
                            immutable_input_records=list(source['records'].values()))
                output = session.declare_file(session.result_dir / 'reopened.json', 'required_evidence')
                output.write_text('{}', encoding='utf-8')
                return dict(status='success', summary={}, output_paths=[str(output)],
                            required_output_paths=[str(output)], retention_preserve_paths=[], manifest_extra_fields={})

            successor = dict(args, action=reopen, run_id='20261212_100001__test__python__regional-reopen',
                             expected_operation_ids=('verify_regional_family',), operation_dependencies={})
            from functools import partial
            with self.assertRaises(ProcessExecutionError) as failed:
                run_managed_stage(context, **dict(successor, action=partial(reopen, fail=True)))
            self.assertEqual((failed.exception.observed_process_exit_confirmed,
                              failed.exception.observed_process_returncode), (True, 7))
            failed_run = next(store.root.glob('assets/native_stage/*/*/runs/'
                '20261212_100001__test__python__regional-reopen'))
            failed_completion = json.loads((failed_run / 'results/execution_completion.json').read_text(encoding='utf-8'))
            self.assertEqual(failed_completion['status'], 'failed')
            self.assertEqual(failed_completion['writer_completion']['operations'][0]['observation']['returncode'], 7)
            self.assertTrue(json.loads((failed_run / 'summary.json').read_text(encoding='utf-8'))['writers_stopped'])
            self.assertEqual(store.asset_status(observed['asset_id'])['state'], 'publishing')
            self.assertEqual(json.loads(observed['transaction'].read_text(encoding='utf-8')), old_transaction)
            successor['run_id'] = '20261212_100002__test__python__regional-reopen'
            result = run_managed_stage(context, **successor)
            self.assertEqual(result['status'], 'success')
            self.assertEqual(manifest_path.read_bytes(), old_manifest)
            self.assertEqual(Path(snapshot['path']).read_bytes(), old_snapshot)
            final = json.loads(observed['transaction'].read_text(encoding='utf-8'))
            self.assertEqual(final['producer'], old_transaction['producer'])
            self.assertEqual(final['files'], old_transaction['files'])
            self.assertEqual(store.asset_status(observed['asset_id'])['state'], 'ready')
            for name in names:
                self.assertEqual((observed['transaction'].parent / 'generation' / name).read_bytes(), original_files[name])


if __name__ == "__main__":
    unittest.main()
