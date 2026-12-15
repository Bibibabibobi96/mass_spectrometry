"""Exercise the stopped regional stage with inert native process fixtures."""
from contextlib import ExitStack, contextmanager, nullcontext
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.adapters.simion import pa_family_records
from msplatform.adapters.simion.resources import native_resource_path
from msplatform.applications import native_pa_stages, pa_family_store
from msplatform.io.file_identity import canonical_json_sha256
from msplatform.io.manifest_records import file_record


class StoppedRegionalStageTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.payload = self.root / 'asset' / 'payload'
        self.payload.mkdir(parents=True)
        self.assembler = native_resource_path('assemble_native_fast_adjust_family.lua')
        self.verifier = file_record(native_resource_path('verify_regional_fast_adjust_family.lua'), 'required_evidence')
        self.scalar = native_resource_path('scalar_field_adapter.lua')
        self.code = [file_record(path, 'required_evidence') for path in (
            self.assembler, self.scalar, Path(native_pa_stages.__file__), Path(pa_family_store.__file__))]
        self.code_identity = {Path(row['path']).name: row['sha256'] for row in self.code}
        self.binary = file_record(self.scalar, 'solver_native_binary')
        self.baseline = {'sha256': 'A' * 64}
        self.endpoint = {'sha256': 'B' * 64}
        pa = self.root / 'source.pa'
        pa.write_bytes(b'field')
        self.pa = file_record(pa, 'solver_native_binary')
        geometry = self.root / 'geometry.json'
        geometry.write_text('{}', encoding='utf-8')
        self.row = dict(label='parent', grid=dict(dimensions=[3, 3, 3], pitch_mm=[1, 1, 1],
                        origin_mm=[0, 0, 0]), seed_gem='inert GEM', scalar_pa=self.pa, geometry_authority=file_record(geometry),
                        surface=None)
        self.names = ('basis_sources.json', 'parent.pa0', 'parent.pa1', 'parent.pa2')
        self.identity = dict(builder_identity=self.code_identity, geometry={'id': 'frozen'}, gem={},
                             basis_namespace={}, mesh=[], grid_phase=[], surface=[],
                             simion_identity={}, refine_policy={})
        self.key = pa_family_records.canonical_pa_family_cache_key(self.identity)
        expected = dict(manifests=[self.baseline, self.endpoint], scalar_records=[[self.pa], [self.pa]])
        (self.payload / 'basis_sources.json').write_text(json.dumps(expected), encoding='utf-8')
        for name in self.names[1:]:
            (self.payload / name).write_bytes(name.encode())
        self.records = {name: file_record(self.payload / name,
                        'required_evidence' if name.endswith('.json') else 'solver_native_binary')
                        for name in self.names}
        self.files = [dict(name=name, bytes=self.records[name]['bytes'], sha256=self.records[name]['sha256'])
                      for name in self.names]
        self.inventory = canonical_json_sha256(self.files)
        self.config = {'path': str(self.root / 'run_config.json'), 'sha256': 'C' * 64}
        self.snapshot = dict(producer={'run_config_path': self.config['path'],
            'run_config_sha256': self.config['sha256']}, status='building', files=self.files,
            filenames=list(pa_family_records._family_names(self.names)), inventory_sha256=self.inventory,
            identity=self.identity, cache_key=self.key, owner='fixture')
        snapshot_path = self.root / 'snapshot.json'
        snapshot_path.write_text(json.dumps(self.snapshot), encoding='utf-8')
        self.previous = dict(manifest={'path': str(self.root / 'manifest.json')},
            snapshot=file_record(snapshot_path), transaction_path=str(self.root / 'asset' / 'transaction.json'),
            inventory_sha256=self.inventory, endpoints=[(self.endpoint, (self.row,))],
            original_builder_identity=self.code_identity,
            current_builder_identity=self.code_identity)
        self.origin = dict(run_config=self.config, inputs={str(i): record for i, record in enumerate(self.code)})
        self.current = dict(self.identity)
        self.stage = dict(limits=dict(transient_run_directory_bytes=32 * 1024**2,
            compact_final_retained_bytes=32 * 1024**2), artifact_retention={})
        self.owner = {'reported_status': None, 'required_source_assets': set()}
        self.operations = []

    def invoke(self, *, changed=None, published=False, verifier_sha=None):
        source = dict(self.previous, **(changed or {}))
        manifest = dict(generation_sha256='D' * 64, files=self.files,
            verification=dict(inventory_sha256=self.inventory, verifier_sha256=(
                verifier_sha or self.verifier['sha256'])))
        selected = SimpleNamespace(disposition=pa_family_records.CacheDisposition.HIT if published
                                   else pa_family_records.CacheDisposition.MISS, cache_key=self.key,
                                   generation_directory=self.root / 'asset' / 'generation')
        if published:
            selected.generation_directory.mkdir()
            (selected.generation_directory / 'basis_sources.json').write_bytes(
                (self.payload / 'basis_sources.json').read_bytes())

        @contextmanager
        def verify_source(*args, **kwargs):
            yield dict(asset_id='fixture', claim_id='fixture', directory=self.root / 'asset', records=self.records)
            generation = self.root / 'asset' / 'generation'
            generation.mkdir()
            (generation / 'basis_sources.json').write_bytes((self.payload / 'basis_sources.json').read_bytes())

        @contextmanager
        def owner(*args, **kwargs):
            yield self.owner

        def run_stage(_context, **kwargs):
            self.assertEqual(kwargs['expected_operation_ids'], ('verify_regional_family',))
            session = SimpleNamespace(input_dir=self.root, result_dir=self.root,
                native_work_directory=lambda: (self.root / 'native-work').mkdir(),
                declare_file=lambda path, role: path, run_process=run_process)
            return kwargs['action'](session)

        def run_process(operation, **kwargs):
            self.assertTrue(kwargs['run_in_native_work'] and (self.root / 'native-work').is_dir())
            self.operations.append((operation, kwargs['arguments'], kwargs['limits']))
            self.assertIn('--regional-reopen', kwargs['arguments'])
            self.assertIn(self.verifier['path'], kwargs['arguments'])
            self.assertIn(self.verifier, kwargs['immutable_input_records'])
            self.assertNotIn('--regional-build', kwargs['arguments'])

        calls = [selected] if published else [selected, SimpleNamespace(
            disposition=pa_family_records.CacheDisposition.HIT, cache_key=self.key,
            generation_directory=self.root / 'asset' / 'generation')]
        with ExitStack() as held, patch('msplatform.execution.native_source_guard.guard_stopped_store_evidence',
                return_value=nullcontext((self.origin, lambda *args, **kwargs: None))), patch.object(
                pa_family_store, 'probe_store_pa_family_cache', side_effect=calls), patch.object(
                pa_family_records, 'validate_store_pa_family_cache', return_value=manifest), patch.object(
                pa_family_store, 'hold_stopped_regional_pa_verification', side_effect=verify_source), patch(
                'msplatform.execution.owner.standalone_native_store', side_effect=owner), patch(
                'msplatform.execution.owner.run_managed_stage', side_effect=run_stage), patch(
                'msplatform.execution.native_artifact_controls.protect_native_source_claims',
                return_value=nullcontext()):
            return native_pa_stages._resume_regional_fast_adjust_family(held, SimpleNamespace(tools={'simion': self.scalar}),
                store=SimpleNamespace(root=self.root, asset_id_at_path=lambda path: 'fixture'),
                stopped_source=source, identity=self.current, names=self.names,
                roles={name: row['retention_role'] for name, row in self.records.items()}, regions=(self.row,),
                baseline_manifest=self.baseline, vectors=({'1': 0}, {'1': 1}), axes=('1',),
                admit=lambda record, rows: (record, tuple(rows)), stage=self.stage, policy={},
                verifier=self.verifier, scalar=self.scalar, binary=self.binary, code=self.code,
                required_generation=None)

    def test_only_reopen_and_cold_reuse(self):
        key, generation = self.invoke()
        self.assertEqual((key, generation), (self.key, 'D' * 64))
        self.assertEqual([item[0] for item in self.operations], ['verify_regional_family'])
        self.operations.clear()
        (self.root / 'asset' / 'generation' / 'basis_sources.json').unlink()
        (self.root / 'asset' / 'generation').rmdir()
        self.assertEqual(self.invoke(published=True), (self.key, 'D' * 64))
        self.assertEqual(self.operations, [])

    def test_rejects_changed_code_inventory_or_endpoint(self):
        for changes in (dict(inventory_sha256='E' * 64), dict(current_builder_identity={}),
                        dict(original_builder_identity={}),
                        dict(endpoints=[({'sha256': 'C' * 64}, (self.row,))])):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.invoke(changed=changes)
        self.assertEqual(self.operations, [])

    def test_published_inventory_requires_the_approved_verifier(self):
        with self.assertRaisesRegex(ValueError, 'differs from its explicit stopped source'):
            self.invoke(published=True, verifier_sha='F' * 64)
        self.assertEqual(self.operations, [])

    def test_public_regional_owner_never_loads_new_endpoints_for_resume(self):
        def unexpected():
            self.fail('Stopped verification attempted to prepare new endpoints')

        with ExitStack() as held, patch('msplatform.execution.native_source_guard.guard_ready_store_evidence',
                return_value=nullcontext(({}, lambda *args, **kwargs: None))), patch.object(
                native_pa_stages, '_resume_regional_fast_adjust_family', return_value=(self.key, 'D' * 64)) as resume, patch.object(
                pa_family_store, 'hold_store_pa_family_generation',
                return_value=nullcontext(('fixture', self.payload, {'files': self.files}))), patch.object(
                pa_family_store, 'pa_family_file_records', return_value=self.records):
            result = native_pa_stages.hold_regional_fast_adjust_family(
                held, SimpleNamespace(tools={'simion': self.scalar}), artifact_store=object(),
                geometry_identity={'source': 'fixture'}, boundary_policy='bounded', phase='steady',
                axis_ids=('1',), voltages=({'1': 0}, {'1': 1}), baseline=(self.baseline, (self.row,)),
                load_endpoints=unexpected, stage=self.stage, policy={}, stopped_source=self.previous)
        self.assertEqual(result['asset_id'], 'fixture')
        self.assertEqual(result['generation_sha256'], 'D' * 64)
        self.assertIs(resume.call_args.kwargs['stopped_source'], self.previous)
