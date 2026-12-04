"""Direct native input closure and existing run failure lifecycle; no solver."""
import copy
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.compute.api import calculate
from msplatform.inputs.tracing_author import read_trace_author
from msplatform.storage import ArtifactStore
from msplatform.io.file_identity import file_sha256
from msplatform.inputs.native_trace_request import NativeTraceRequest
from msplatform.workflows import native_tracing
from msplatform.workflows.native_tracing import _native_backend_sources

ROOT = Path(__file__).resolve().parents[2]


class NativeComputeRequestTests(unittest.TestCase):
    def test_native_request_owner_and_retired_modules(self):
        import importlib.util
        from msplatform.inputs.native_trace_request import NativeTraceRequest as CurrentRequest
        from msplatform.workflows import native_tracing as execution
        self.assertIs(execution.native_trace_request.NativeTraceRequest, CurrentRequest)
        self.assertIsNone(importlib.util.find_spec('msplatform.compute.native_trace'))
        self.assertIsNone(importlib.util.find_spec('msplatform.recipes'))

    def test_native_identity_binds_backend_and_relocated_adapter_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            package = Path(directory) / 'msplatform'
            backend = package / 'backends/simion'
            resources = package / 'adapters/simion/resources'
            backend.mkdir(parents=True)
            resources.mkdir(parents=True)
            (backend / '__init__.py').write_text('# backend', encoding='utf-8')
            native = resources / 'native_drive.lua'
            native.write_text('return 1', encoding='utf-8')
            module = SimpleNamespace(__file__=str(backend / '__init__.py'))
            with patch('msplatform.workflows.native_tracing.__file__', str(package / 'workflows/native_tracing.py')):
                original = _native_backend_sources(module)
                native.write_text('return 2', encoding='utf-8')
                changed_native = _native_backend_sources(module)
                self.assertNotEqual(original, changed_native)
                reader = resources.parent / 'prepared_model.py'
                reader.write_text('# model reader', encoding='utf-8')
                with_reader = _native_backend_sources(module)
                self.assertNotEqual(changed_native, with_reader)
                reader.write_text('# changed reader', encoding='utf-8')
                changed_reader = _native_backend_sources(module)
                self.assertNotEqual(with_reader, changed_reader)
                reader.unlink()
                (backend / '__init__.py').write_text('# backend changed', encoding='utf-8')
                self.assertNotEqual(changed_native, _native_backend_sources(module))
                native.unlink()
                resources.rmdir()
                resources.parent.rmdir()
                with self.assertRaisesRegex(FileNotFoundError, 'adapter source directory is missing'):
                    _native_backend_sources(module)

    def test_direct_frozen_inputs_and_author_adapter_use_same_execution(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for suffix in ('json', 'toml'):
                name = 'oa_split_tof_native_small_v1.' + suffix
                (root / name).write_bytes((ROOT / 'src/msplatform/examples' / name).read_bytes())
            author_path = root / 'oa_split_tof_native_small_v1.toml'
            author = read_trace_author(author_path)
            captured = author.source_bytes
            document = author.to_dict()
            direct = NativeTraceRequest(document)
            adapted = NativeTraceRequest.from_author(author)
            self.assertEqual(direct.to_dict(), adapted.to_dict())
            document['study']['document']['name'] = 'changed after capture'
            author_path.unlink()
            (root / 'oa_split_tof_native_small_v1.json').unlink()
            calls = []

            def execute(store, recipe, context, run_id, work, *args, **kwargs):
                calls.append((recipe, run_id))
                self.assertEqual(recipe, direct.to_dict())
                if len(calls) == 1:
                    self.assertFalse((work / 'author.toml').exists())
                    self.assertIsNone(native_tracing._author_sha256(work))
                else:
                    self.assertEqual((work / 'author.toml').read_bytes(), captured)
                    self.assertEqual(native_tracing._author_sha256(work), file_sha256(work / 'author.toml'))
                self.assertTrue(recipe['resource_snapshots'])
                raise RuntimeError('inert downstream failure')

            context = SimpleNamespace(workspace=root / 'native-owner')
            with patch('msplatform.workflows.native_tracing.preflight_native', return_value={'host_available': True}), \
                    patch('msplatform.workflows.native_tracing._execute', side_effect=execute):
                for request in (direct, adapted):
                    with self.assertRaisesRegex(RuntimeError, 'inert downstream failure'):
                        calculate(request, context=context, artifact_root=root / 'store', reserve_bytes=4096)
            self.assertEqual(len(calls), 2)
            store = ArtifactStore(root / 'store')
            self.assertTrue(all(store.run_status(run_id)['execution_status'] == 'failed' for _, run_id in calls))

    def test_snapshot_tampering_and_untyped_calls_fail_before_execution(self):
        author = read_trace_author(ROOT / 'src/msplatform/examples/oa_split_tof_native_small_v1.toml')
        document = author.to_dict()
        snapshot = next(iter(document['resource_snapshots'].values()))
        snapshot['sha256'] = '0' * 64
        with self.assertRaises(ValueError):
            NativeTraceRequest(document)
        self.assertFalse(hasattr(native_tracing, 'NativeTraceRequest'))
        with self.assertRaisesRegex(TypeError, 'unsupported calculation request: TraceAuthorSnapshot'):
            calculate(author, context=None, artifact_root='unused')
        request = NativeTraceRequest.from_author(author)
        exposed = request.to_dict()
        exposed['resource_snapshots'] = {}
        self.assertNotEqual(exposed, request.to_dict())
        self.assertEqual(request.to_dict(), copy.deepcopy(author.to_dict()))
