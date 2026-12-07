"""Independent prescribed fields and strict downstream Store consumption."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.compute.api import calculate
from msplatform.compute.reference_trace import (
    ReferenceFieldRequest, ReferenceFieldReference, ReferenceTraceRequest,
    prepare_reference_field, run_reference_trace,
)
from msplatform.inputs.tracing_author import read_trace_author
from msplatform.storage import ArtifactStore
from msplatform.tracing import preflight

ROOT = Path(__file__).resolve().parents[2]


class ReferenceFieldProductTests(unittest.TestCase):
    def setUp(self):
        self.document = read_trace_author(ROOT / 'research/reference_trace/inputs/uniform_e.toml').to_dict()

    def test_upstream_survives_downstream_failure_and_retry_with_same_identity(self):
        class DerivedRequest(ReferenceTraceRequest):
            pass

        with tempfile.TemporaryDirectory() as directory:
            document = self.document
            field = ReferenceFieldRequest(document['frame_id'], document['field_source'])
            reference = calculate(field, artifact_root=directory)
            self.assertEqual(prepare_reference_field(field, artifact_root=directory), reference)
            store = ArtifactStore(directory)
            with store.claim_verified(reference.asset_id) as path:
                original = (path / 'field.json').read_bytes()
            request = DerivedRequest(document, field_reference=reference,
                input_provenance={'parameter_author': {'sha256': 'A' * 64}, 'ordinal': 0})
            with patch('msplatform.applications.reference_trace.trace_particles', side_effect=RuntimeError('downstream failed')):
                with self.assertRaisesRegex(RuntimeError, 'downstream failed'):
                    run_reference_trace(request, artifact_root=directory)
            with store.claim_verified(reference.asset_id) as path:
                self.assertEqual((path / 'field.json').read_bytes(), original)
            result = calculate(request, artifact_root=directory)
            provenance = json.loads((store.inspect_run(result['run_id']) / 'provenance.json').read_text(encoding='utf-8'))
            self.assertEqual(provenance['field']['asset_id'], reference.asset_id)
            self.assertEqual(provenance['field']['task_key'], reference.task_key)
            self.assertTrue(provenance['field']['reused'])
            self.assertEqual(provenance['input_sources'], request.input_provenance)
            exposed = request.input_provenance
            exposed['ordinal'] = 99
            self.assertEqual(request.input_provenance['ordinal'], 0)
            declared = run_reference_trace(ReferenceTraceRequest(document), artifact_root=directory)
            other = json.loads((store.inspect_run(declared['run_id']) / 'provenance.json').read_text(encoding='utf-8'))
            self.assertEqual(other['field'], provenance['field'])
            self.assertEqual(other['batches'][0]['task_key'], provenance['batches'][0]['task_key'])
            self.assertTrue(other['batches'][0]['reused'])
            store.collect(target_bytes=0)
            with store.claim_verified(reference.asset_id) as path:
                self.assertEqual((path / 'field.json').read_bytes(), original)

    def test_missing_incompatible_and_modified_reference_refuse_before_run(self):
        with tempfile.TemporaryDirectory() as directory:
            doc = self.document
            ref = prepare_reference_field(ReferenceFieldRequest(doc['frame_id'], doc['field_source']), artifact_root=directory)
            changed_frame = copy.deepcopy(doc)
            changed_frame['frame_id'] = 'another_frame'
            missing = ReferenceFieldReference('0' * 32, ref.task_key)
            for document, reference in ((changed_frame, ref), (doc, missing)):
                with self.subTest(reference=reference), patch.object(ArtifactStore, 'begin_run') as begin:
                    with self.assertRaises((ValueError, KeyError)):
                        run_reference_trace(ReferenceTraceRequest(document, field_reference=reference), artifact_root=directory)
                    begin.assert_not_called()
            store = ArtifactStore(directory)
            with store.claim(ref.asset_id) as path:
                (path / 'field.json').write_text('{}', encoding='utf-8')
            with patch.object(ArtifactStore, 'begin_run') as begin:
                with self.assertRaisesRegex(ValueError, 'incomplete or modified'):
                    run_reference_trace(ReferenceTraceRequest(doc, field_reference=ref), artifact_root=directory)
                begin.assert_not_called()

    def test_shared_field_validation_rejects_bad_units_types_and_frame(self):
        for value in (True, '2000', float('nan')):
            doc = copy.deepcopy(self.document)
            doc['field_source']['electric_field_v_m'][0] = value
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    preflight(doc)
                with self.assertRaises(ValueError):
                    ReferenceFieldRequest(doc['frame_id'], doc['field_source'])
        for frame in ('', True, None):
            with self.assertRaises(ValueError):
                ReferenceFieldRequest(frame, self.document['field_source'])
