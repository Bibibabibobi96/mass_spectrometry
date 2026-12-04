"""Portable OA–MR workbench publication and reclamation with a real Store."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from msplatform.applications.oa_mr import _retain_native_gui_sources
from msplatform.execution.native_artifact_controls import current_native_artifact_scope
from msplatform.execution.owner import standalone_native_store
from msplatform.io.manifest_records import file_record
from msplatform.storage.store import ArtifactStore


class OaMrGuiReferenceTests(unittest.TestCase):
    def _exercise(self, retain_gui, *, wrong_role=None):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            store = ArtifactStore(base / 'store')
            observer = ArtifactStore(store.root)
            # Ready without its own published parent. Exact Store layout and
            # writer registration are made by the real production context.
            def native_field(key, suffix):
                run_id = f'20261204_00000{suffix}__test__python__gui_field'
                with store.inplace_asset('native_stage', key, run_id=run_id) as (asset_id, root, _, seal):
                    source_root = root / 'runs' / run_id
                    source_root.mkdir(parents=True)
                    field = source_root / (key + '.pa')
                    field.write_bytes(b'original')
                    manifest = source_root / 'run_manifest.json'
                    manifest.write_text('{}')
                    seal()
                    return asset_id, field, manifest

            asset_id, field, manifest = native_field('gui-field', 1)
            mr_id, mr_field, mr_manifest = native_field('gui-native-corridor', 2)
            accelerator_work = store.new_work()
            (accelerator_work / 'accelerator.pa0').write_bytes(b'original OA')
            oa_id = store.put_asset('field', 'gui-accelerator', accelerator_work)
            oa_controller = observer.asset_status(oa_id)['path'] / 'accelerator.pa0'
            with observer._db() as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM refs').fetchone()[0], 0)
            detector = base / 'detector.pa'
            detector.write_bytes(b'outside Store')
            manifest_record = file_record(manifest, 'required_evidence')
            field_record = file_record(field, 'solver_native_binary')
            fields = [
                dict(role='global_fallback', pa_path=str(field), bytes=field_record['bytes'],
                     sha256=field_record['sha256'], source_manifest_path=str(manifest),
                     source_manifest_sha256=manifest_record['sha256']),
                dict(role='detector', pa_path=str(detector)),
            ]
            bundle = base / 'bundle.json'
            bundle.write_text(json.dumps(dict(components=fields)))
            with standalone_native_store(store, task_key='gui-reference-test', budget=1 << 20) as parent:
                work = current_native_artifact_scope()['work_directory']
                (work / 'parent-evidence.txt').write_text('published parent')
                with store.claim(oa_id), store.claim(asset_id), store.claim(mr_id):
                    child_run = base / 'nested'
                    results = child_run / 'results'
                    results.mkdir(parents=True)
                    if retain_gui:
                        receipt = dict(role='simion_gui_review_workbench', status='success',
                            source_accelerator_pa=str(detector if wrong_role == "accelerator" else oa_controller),
                            pa_dependencies=[dict(role=record['role'], path=record['pa_path'], source=record)
                                             for record in fields])
                        if wrong_role == 'global_fallback':
                            receipt['pa_dependencies'][0]['source'] = fields[1]
                        (results / 'gui_workbench_receipt.json').write_text(json.dumps(receipt))
                    args = (SimpleNamespace(artifact_run_dir=child_run),
                            dict(native_system_runtime_bundle_path=bundle), store,
                            dict(members=[dict(path=str(oa_controller))]), oa_id,
                            dict(producer_manifest=file_record(mr_manifest, 'required_evidence')))
                    if wrong_role:
                        with self.assertRaisesRegex(ValueError, f'changed its admitted {wrong_role} source'):
                            _retain_native_gui_sources(*args)
                    else:
                        _retain_native_gui_sources(*args)
                expected = {oa_id, asset_id, mr_id} if retain_gui and not wrong_role else set()
                self.assertEqual(parent['required_source_assets'], expected)
                # Reclaim with another Store after child claims ended, before
                # the requesting parent has published durable references.
                observer.collect(1 << 20)
                self.assertEqual(oa_controller.is_file(), bool(expected))
                self.assertEqual(field.is_file(), bool(expected))
                self.assertEqual(mr_field.is_file(), bool(expected))
            published = json.loads((parent['published_path'] / 'run_manifest.json').read_text())
            self.assertEqual(set(published['required_assets']), expected)
            observer.collect(1 << 20)
            self.assertEqual(oa_controller.is_file(), bool(expected))
            self.assertEqual(field.is_file(), bool(expected))
            self.assertEqual(mr_field.is_file(), bool(expected))
            self.assertTrue(detector.is_file())

    def test_retained_gui_keeps_exact_store_sources_until_and_after_parent_publication(self):
        self._exercise(True)

    def test_headless_run_does_not_add_durable_gui_field_references(self):
        self._exercise(False)

    def test_wrong_gui_source_refuses_to_pin_the_requested_assets(self):
        self._exercise(True, wrong_role='accelerator')

    def test_swapped_background_source_refuses_to_pin_the_requested_assets(self):
        self._exercise(True, wrong_role='global_fallback')
