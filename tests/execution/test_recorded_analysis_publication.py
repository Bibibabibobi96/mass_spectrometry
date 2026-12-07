"""Small real-Store coverage of the shared recorded-analysis owner."""
from __future__ import annotations

import copy
from contextlib import contextmanager, nullcontext
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from msplatform.execution import owner
from msplatform.io.manifest_records import file_record
from msplatform.storage import ArtifactStore


class RecordedAnalysisPublicationTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix='recorded_analysis_owner_')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = ArtifactStore(self.root/'store', safety_bytes=0,
            high_water_bytes=8*1024**2, low_water_bytes=4*1024**2)
        self.source = self.root/'source.json'; self.source.write_text('{"value": 7}', encoding='utf-8')
        self.request = dict(schema_version=1, role='explicit_test_analysis',
            inputs=dict(source=file_record(self.source)), code=[file_record(Path(__file__).resolve())],
            solver_execution='none')

    def test_published_request_keeps_domain_role_and_code_guard_through_publish(self):
        request = copy.deepcopy(self.request)
        original = self.source.read_bytes()
        publish = self.store.publish_run
        def guarded_publish(*args, **kwargs):
            if os.name == 'nt':
                with self.assertRaises(OSError): self.source.write_bytes(b'changed')
            return publish(*args, **kwargs)
        def build(work):
            if os.name == 'nt':
                with self.assertRaises(OSError): self.source.write_bytes(b'changed')
            (work/'result.json').write_text('{"science": "FAIL"}', encoding='utf-8')
            return dict(science='FAIL')
        with patch.object(self.store, 'publish_run', side_effect=guarded_publish):
            result, run_id, published = owner.publish_recorded_analysis(self.store,
                budget_bytes=65536, request=request, build=build)
        self.assertEqual(result, dict(science='FAIL'))
        self.assertEqual(self.store.run_status(run_id)['execution_status'], 'succeeded')
        self.assertEqual(self.store.inspect_run(run_id), published)
        frozen = json.loads((published/'request.json').read_bytes())
        self.assertEqual(frozen['role'], request['role'])
        self.assertEqual(frozen['inputs'], request['inputs'])
        self.assertIn(file_record(Path(owner.__file__).resolve(), 'required_evidence'), frozen['code'])
        self.assertEqual(request, self.request)
        self.assertEqual(self.source.read_bytes(), original)

    def test_bounds_and_changed_source_refuse_before_registration(self):
        for value in (True, 0, -1, 2**63, 1.5):
            with self.subTest(budget=value), patch.object(self.store, 'begin_run') as begin:
                with self.assertRaisesRegex(ValueError, 'positive integer'):
                    owner.publish_recorded_analysis(self.store, budget_bytes=value, request=self.request, build=Mock())
                begin.assert_not_called()
        self.source.write_bytes(self.source.read_bytes()+b' ')
        with patch.object(self.store, 'begin_run') as begin:
            with self.assertRaises((ValueError, AssertionError)):
                owner.publish_recorded_analysis(self.store, budget_bytes=65536, request=self.request, build=Mock())
            begin.assert_not_called()

    def test_build_failure_and_cancel_preserve_original_reason_and_partial_evidence(self):
        begin = self.store.begin_run
        for error, expected in ((RuntimeError('original build error'), 'failed'),
                                (KeyboardInterrupt('original cancel'), 'cancelled')):
            runs = []
            def capture():
                result = begin(); runs.append(result); return result
            def build(work):
                (work/'partial.json').write_text('{"retained": true}', encoding='utf-8')
                raise error
            with patch.object(self.store, 'begin_run', side_effect=capture):
                with self.assertRaises(type(error)) as raised:
                    owner.publish_recorded_analysis(self.store, budget_bytes=65536, request=self.request, build=build)
            self.assertIs(raised.exception, error)
            status = self.store.run_status(runs[0][0])
            self.assertEqual((status['execution_status'], status['reason'], status['publication_status']),
                             (expected, str(error), 'unpublished'))
            self.assertTrue((runs[0][1]/'partial.json').is_file())

    def test_growth_over_budget_never_publishes_or_calls_builder_when_request_already_exceeds_it(self):
        begin = self.store.begin_run
        for budget in (1, 65536):
            runs = []
            def capture():
                result = begin(); runs.append(result); return result
            def build(work):
                (work/'large').write_bytes(b'x'*131072)
            builder = Mock(side_effect=build)
            with patch.object(self.store, 'begin_run', side_effect=capture), patch.object(self.store, 'publish_run') as publish:
                with self.assertRaisesRegex(ValueError, 'exceeds reserved budget'):
                    owner.publish_recorded_analysis(self.store, budget_bytes=budget, request=self.request, build=builder)
                publish.assert_not_called()
            self.assertEqual(builder.call_count, int(budget != 1))
            self.assertEqual(self.store.run_status(runs[0][0])['execution_status'], 'failed')

    def test_status_record_failure_does_not_replace_the_primary_error(self):
        original = RuntimeError('primary analysis failure')
        with patch.object(self.store, 'finish_run', side_effect=OSError('secondary status failure')):
            with self.assertRaises(RuntimeError) as raised:
                owner.publish_recorded_analysis(self.store, budget_bytes=65536,
                    request=self.request, build=Mock(side_effect=original))
        self.assertIs(raised.exception, original)
        self.assertTrue(any('secondary status failure' in note for note in original.__notes__))

    def test_guard_release_failure_does_not_replace_the_primary_error(self):
        from msplatform.io.manifest_records import guarded_input_records
        original = RuntimeError('primary guarded analysis failure')
        @contextmanager
        def faulty_release(*args, **kwargs):
            with guarded_input_records(*args, **kwargs) as verify:
                try:
                    yield verify
                finally:
                    raise OSError('secondary guard release failure')
        with patch('msplatform.io.manifest_records.guarded_input_records', faulty_release):
            with self.assertRaises(RuntimeError) as raised:
                owner.publish_recorded_analysis(self.store, budget_bytes=65536,
                    request=self.request, build=Mock(side_effect=original))
        self.assertIs(raised.exception, original)
        self.assertTrue(any('secondary guard release failure' in note for note in original.__notes__))


    def test_existing_layout_budget_and_required_assets_use_canonical_destination(self):
        asset_work = self.store.new_work()
        (asset_work / "data.bin").write_bytes(b"input")
        asset_id = self.store.put_asset("analysis_fixture", "input", asset_work)
        final_paths = []

        def build(work, final_path):
            self.assertNotEqual(work, final_path)
            self.assertFalse(final_path.exists())
            final_paths.append(final_path)
            (work / "result.json").write_text(json.dumps({"read": str(final_path / "result.json")}), encoding="utf-8")
            return {"scientific_decision": "FAIL"}

        result, run_id, published = owner.publish_guarded_analysis(self.store, reserve_bytes=4096,
            prepare=nullcontext((build, (asset_id,))), enforce_budget=True)
        self.assertEqual(result, {"scientific_decision": "FAIL"})
        self.assertEqual(self.store.inspect_run(run_id), published)
        self.assertEqual(final_paths, [published])
        self.assertEqual(self.store.run_status(run_id)["execution_status"], "succeeded")
        self.assertFalse((published / "request.json").exists())
        self.assertEqual(json.loads((published / "result.json").read_bytes()),
                         {"read": str(published / "result.json")})
        self.assertEqual(json.loads((published / "run_manifest.json").read_bytes())["required_assets"], [asset_id])

    def test_interrupted_publication_keeps_the_sealed_result_recoverable(self):
        def build(work, _final_path):
            (work / "result.json").write_bytes(b'{"result":42}')

        with patch("msplatform.storage.store.os.replace", side_effect=OSError("rename interrupted")):
            with self.assertRaisesRegex(OSError, "rename interrupted") as observed:
                owner.publish_guarded_analysis(self.store, reserve_bytes=65536,
                    prepare=nullcontext((build, ())), enforce_budget=True)
        run_id = next(note.split(": ", 1)[1] for note in observed.exception.__notes__ if note.startswith("Store run_id: "))
        self.assertEqual(self.store.run_status(run_id)["execution_status"], "running")
        self.assertEqual(self.store.run_status(run_id)["publication_status"], "publishing")
        self.assertTrue(self.store.recover_run_publication(run_id))
        self.assertFalse(self.store.recover_run_publication(run_id))
        self.assertEqual(self.store.run_status(run_id)["execution_status"], "succeeded")
        self.assertEqual((self.store.inspect_run(run_id) / "result.json").read_bytes(), b'{"result":42}')

    def test_existing_layout_failure_cancel_growth_capacity_and_secondary_error(self):
        begin = self.store.begin_run
        outcomes = (
            ("business", 4096, RuntimeError("original business failure"), "failed", "original business failure"),
            ("cancel", 4096, KeyboardInterrupt("original cancellation"), "cancelled", "original cancellation"),
            ("growth", 1, None, "failed", "exceeds reserved budget"),
            ("capacity", 2**62, None, "queued", "insufficient physical capacity"),
        )
        for name, budget, primary, expected, message in outcomes:
            with self.subTest(name=name):
                started = []
                def capture():
                    created = begin()
                    started.append(created)
                    return created
                def build(work, _):
                    (work / "partial.bin").write_bytes(b"retained")
                    if primary is not None:
                        raise primary
                renderer = Mock(side_effect=build)
                error_type = type(primary) if primary else OSError if name == "capacity" else ValueError
                with patch.object(self.store, "begin_run", side_effect=capture):
                    with self.assertRaisesRegex(error_type, message) as observed:
                        owner.publish_guarded_analysis(self.store, reserve_bytes=budget,
                            prepare=nullcontext((renderer, ())), enforce_budget=True)
                if primary is not None:
                    self.assertIs(observed.exception, primary)
                run_id, work = started[0]
                self.assertEqual(renderer.call_count, int(name != "capacity"))
                self.assertEqual((work / "partial.bin").is_file(), name != "capacity")
                status = self.store.run_status(run_id)
                self.assertEqual((status["execution_status"], status["publication_status"]), (expected, "unpublished"))
                self.assertIn(message, status["reason"])
                self.assertIn("Store run_id: " + run_id, observed.exception.__notes__)

        primary = RuntimeError("original renderer failure")
        @contextmanager
        def faulty_release():
            try:
                yield Mock(side_effect=primary), ()
            finally:
                raise OSError("secondary source cleanup failure")

        with patch.object(self.store, "finish_run", side_effect=OSError("secondary status failure")):
            with self.assertRaises(RuntimeError) as observed:
                owner.publish_guarded_analysis(self.store, reserve_bytes=4096, prepare=faulty_release(), enforce_budget=True)
        self.assertIs(observed.exception, primary)
        self.assertTrue(any("secondary source cleanup failure" in note for note in primary.__notes__))
        self.assertTrue(any("secondary status failure" in note for note in primary.__notes__))
