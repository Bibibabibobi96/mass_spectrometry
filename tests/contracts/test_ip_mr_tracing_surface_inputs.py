"""The tracing field binding retains real optional surface evidence."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from msplatform.applications import tracing_field_binding
from msplatform.io.manifest_records import file_record
from msplatform.results.artifacts import OpenedArtifact


class TracingSurfaceInputsTests(unittest.TestCase):
    def test_admitted_empty_surface_and_refusals(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            roles = dict(rf='rf', ip='ip', analyzer='analyzer', detector='detector')
            records = {}
            for name in roles.values():
                for suffix in ('_collision', '_witness', '_surface'):
                    path = root / (name + suffix)
                    path.write_text('original', encoding='utf-8')
                    records[name + suffix] = file_record(path)
            state = root / 'detector_surface_state.json'
            state.write_text('{"mode":"empty"}', encoding='utf-8')
            records['detector_surface_state'] = file_record(state)
            records.pop('detector_surface')
            for key in ('clock_authority', 'instrument_epoch'):
                path = root / key
                path.write_text('clock', encoding='utf-8')
                records[key] = file_record(path)
            def source():
                return OpenedArtifact(kind='field_bundle', product_id='fixture',
                    reference={'manifest': {'path': str(root / 'run_manifest.json')}, 'product_id': 'fixture'},
                    metadata={}, records=records, paths={key: Path(row['path']) for key, row in records.items()},
                    producer={})
            model = SimpleNamespace(document={'identity': 1})
            admission = dict(model=model, priority={'roles': roles}, immutable_input_records=[])

            compiled = SimpleNamespace(frontend_geometry={})
            with patch.object(tracing_field_binding, 'validate_model_clock', return_value={}),\
                 patch.object(tracing_field_binding, 'model_geometry', return_value=compiled):
                result = tracing_field_binding.bind_ip_mr_tracing_fields(None, source=source(), model=model,
                    document={'native_frame_id': 'world'}, ip_mr_field_admission=lambda _: admission)
                family = result['frontend']['detector']['family_records']
                self.assertEqual([r['path'] for r in family], [records['detector_collision']['path'], str(state)])
                removed = records.pop('detector_surface_state')
                with self.assertRaisesRegex(ValueError, 'surface evidence missing'):
                    tracing_field_binding.bind_ip_mr_tracing_fields(None, source=source(), model=model,
                        document={'native_frame_id': 'world'}, ip_mr_field_admission=lambda _: admission)
                records['detector_surface_state'] = removed
                state.write_text('tampered', encoding='utf-8')
                with self.assertRaisesRegex(AssertionError, 'changed'):
                    tracing_field_binding.bind_ip_mr_tracing_fields(None, source=source(), model=model,
                        document={'native_frame_id': 'world'}, ip_mr_field_admission=lambda _: admission)
