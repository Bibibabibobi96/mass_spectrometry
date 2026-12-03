"""A different model or flight cannot drive an archived vector observation."""

from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.compute.api import calculate
from msplatform.inputs.oa_saved_axis_field import OaSavedVectorFieldRequest
from msplatform.io.manifest_records import file_record
from msplatform.storage import ArtifactStore


class SavedVectorFieldTests(unittest.TestCase):
    def test_comsol_wire_preserves_coordinate_text_without_mirroring_fields(self):
        from msplatform.applications.oa_saved_vector_field import _write_comsol_points

        with tempfile.TemporaryDirectory() as working:
            root = Path(working)
            wire, selection = root / 'simion.csv', root / 'coordinates.csv'
            wire.write_text('particle_id,time_us,x_mm,y_mm,z_mm,Ex_V_per_m,Ey_V_per_m,Ez_V_per_m\n'
                            '18,1.005,-2.4331225666992,0,3.8,4,0,-0.5\n', encoding='utf-8')
            _write_comsol_points(wire, selection)
            self.assertEqual(selection.read_bytes(), b'particle_id,time_us,x_mm,y_mm,z_mm\n18,1.005,-2.4331225666992,0,3.8\n')

    def test_external_trajectory_rejected_before_native_dispatch(self):
        with tempfile.TemporaryDirectory() as working:
            root = Path(working)
            records = {}
            for role in ('formal', 'flight', 'diagnostic', 'trajectory'):
                path = root / role / ('asset_manifest.json' if role == 'formal' else 'run_manifest.json')
                path.parent.mkdir()
                path.write_text('{}', encoding='utf-8')
                records[role] = file_record(path)
            request = OaSavedVectorFieldRequest(*(records[role] for role in ('formal', 'flight', 'diagnostic', 'trajectory')))
            context = SimpleNamespace(tools={'simion': Path(records['formal']['path'])})
            store = ArtifactStore(root / 'store')
            with (patch('msplatform.applications.oa_saved_vector_field.read_stage_policy',
                        return_value=({'limits': {'transient_run_directory_bytes': 1}}, {})),
                  patch('msplatform.applications.oa_saved_vector_field.run_managed_stage') as dispatch):
                with self.assertRaisesRegex(ValueError, 'this ArtifactStore'):
                    calculate(request, context=context, artifact_store=store)
                dispatch.assert_not_called()

    def test_saved_trajectory_cannot_change_model_bytes_or_flight_identity(self):
        from msplatform.applications.oa_saved_vector_field import _require_same_source

        with tempfile.TemporaryDirectory() as working:
            root = Path(working)
            records = {}
            for role in ('source_model', 'source_manifest', 'formal_manifest'):
                path = root / role
                path.write_text(role, encoding='utf-8')
                records[role] = file_record(path)
            sources = {'model': records['source_model'], 'flight': records['source_manifest'],
                       'formal': records['formal_manifest']}
            _require_same_source(records, **sources)
            for role, field, value in (('source_model', 'sha256', '0' * 64),
                                       ('source_manifest', 'path', str(root / 'different_flight'))):
                wrong = {**records, role: {**records[role], field: value}}
                with self.subTest(role=role), self.assertRaisesRegex(ValueError, role):
                    _require_same_source(wrong, **sources)
