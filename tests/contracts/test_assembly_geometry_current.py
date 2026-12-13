"""Current Assembly geometry cold admission without CAD or native solvers."""
import builtins
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.applications.cad_projection import resolve_step_projection
from msplatform.applications.comsol_tracing import project_assembly_geometry
from msplatform.assembly.factory import assembly_geometry_members
from msplatform.inputs.assembly import capture_assembly_sources, capture_recorded_assembly_sources
from msplatform.inputs.tracing_author import read_trace_author
from msplatform.assembly.resolve_assembly import read_current_assembly_plan


class AssemblyGeometryCurrentTests(unittest.TestCase):
    def snapshot(self):
        path = Path(__file__).resolve().parents[2] / 'src/msplatform/examples/oa_split_tof_native_small_v1.json'
        assembly = read_trace_author(path).to_dict()['assembly']
        return {key: assembly[key] for key in ('composition_plan', 'components_resolved', 'components_source')}

    def test_geometry_cad_comsol_share_identity_and_reject_old_or_drifted_plan(self):
        snapshot = self.snapshot()
        original = copy.deepcopy(snapshot)
        plan = snapshot['composition_plan']
        self.assertEqual(plan['schema_version'], 9)
        admitted = read_current_assembly_plan(plan)
        self.assertEqual(admitted, plan)
        self.assertIsNot(admitted['composition'], plan['composition'])
        members = assembly_geometry_members(snapshot)
        self.assertEqual(len(members), 45)
        cad = resolve_step_projection(snapshot, representation='physical_solids',
            options={'write_pcurves': True, 'precision_mode': 0})
        comsol = project_assembly_geometry(snapshot,
            outer_box_mm={'min': [-500, -500, -500], 'max': [500, 500, 1500]})
        self.assertEqual(tuple(cad['members']), members)
        self.assertEqual(comsol['members'], list(members))
        self.assertEqual(snapshot, original)
        for mode in ('old', 'drift'):
            broken = copy.deepcopy(snapshot)
            if mode == 'old':
                broken['composition_plan']['recipe'] = broken['composition_plan'].pop('composition')
                broken['composition_plan']['schema_version'] = 6
            else:
                broken['composition_plan']['composition']['instances'][0]['transform']['translation_mm'][0] += 1
            with self.subTest(mode=mode, operation='read_current_assembly_plan'), self.assertRaises(ValueError):
                read_current_assembly_plan(broken['composition_plan'])
            for operation in (assembly_geometry_members, lambda value: resolve_step_projection(value,
                    representation='physical_solids', options={'write_pcurves': True, 'precision_mode': 0}),
                    lambda value: project_assembly_geometry(value,
                        outer_box_mm={'min': [-500, -500, -500], 'max': [500, 500, 1500]})):
                with self.subTest(mode=mode, operation=operation), self.assertRaises((ValueError, KeyError)):
                    operation(broken)

    def test_other_assembly_does_not_load_oa_mr_mechanics(self):
        snapshot = self.snapshot()
        original_import = builtins.__import__

        def import_without_oa_mr(name, *args, **kwargs):
            if name in {'models.oa_mr', 'msplatform.assembly.models.oa_mr'}:
                raise AssertionError('unselected OA-MR project mechanics loaded')
            return original_import(name, *args, **kwargs)

        with patch.object(builtins, '__import__', side_effect=import_without_oa_mr):
            self.assertEqual(len(assembly_geometry_members(snapshot)), 45)

    def test_comsol_detector_face_binds_current_assembly_and_rejects_drift(self):
        from msplatform import assembly, components
        from msplatform.adapters.comsol.assembly_particle_tracing import _bind_detector_geometry
        from msplatform.assembly.detector_surface import resolve_detector_surface
        path = Path(__file__).resolve().parents[2] / 'src/msplatform/examples/oa_split_tof_native_small_v1.json'
        inputs = read_trace_author(path).to_dict()
        instrument = assembly.assemble(inputs['composition'],
            {name: components.resolve_component(request) for name, request in inputs['component_requests'].items()})
        snapshot = {name: getattr(instrument, name) for name in ('composition_plan', 'components_resolved', 'components_source')}
        projection = project_assembly_geometry(snapshot, outer_box_mm={'min': [-400, -400, -100], 'max': [400, 400, 920]})
        validation = {'position_mm': 1e-6, 'normal_abs': 1e-6}
        authored = resolve_detector_surface(instrument, projection['members'])
        face = _bind_detector_geometry(authored, projection, validation)
        self.assertEqual(face['surface_id'], 'detector_active_face')
        self.assertEqual(face['center_mm'], [69.01362184380704, 0, 0])
        self.assertEqual(face['normal'], [0, 0, 1])
        self.assertEqual(face['radius_mm'], 40)
        self.assertEqual(face['qualification'], 'authored_surface_native_boundary_unverified')
        changed = copy.deepcopy(projection)
        detector = next(member for member in changed['members'] if member['instance_id'] == 'tof' and member['member_id'] == 'detector')
        detector['transform']['translation_mm'][0] += 1
        with self.assertRaisesRegex(ValueError, 'transform'):
            resolve_detector_surface(instrument, changed['members'])
        with self.assertRaisesRegex(ValueError, 'geometry validation'):
            _bind_detector_geometry(authored, projection, {'position_mm': 1e-5, 'normal_abs': 1e-6})

    def test_mr_detector_rectangle_uses_actual_mounted_positive_face_and_strict_aperture(self):
        from types import SimpleNamespace

        from msplatform.assembly.detector_surface import detector_surface_contains, resolve_detector_surface
        from msplatform.components.multi_reflection_tof.geometry_members import iter_geometry_members
        from msplatform.components.multi_reflection_tof.resolved_geometry import resolve_geometry
        from msplatform.contracts.rigid_transform import RigidTransform
        from msplatform.inputs.mr_physical_model import read_current_physical_model
        from tests.components.multi_reflection_tof.test_support.mr_geometry_inputs import pure_geometry_inputs

        path = Path(__file__).resolve().parents[2] / 'src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json'
        model = read_current_physical_model(path).document
        resolved = resolve_geometry(model, **pure_geometry_inputs(model))
        frame = resolved['frame_id']
        transform = RigidTransform(frame, 'assembly', ((0, 0, 1), (0, 1, 0), (-1, 0, 0)),
                                   (11., 13., 17.)).to_contract()
        instrument = SimpleNamespace(components_resolved={'mr': resolved}, composition_plan={
            'scope': {'instance_ids': ['mr']}, 'assembly_frame_id': 'assembly',
            'components': {'mr': {'component_id': 'multi_reflection_tof', 'local_frame_id': frame}},
            'composition': {'instances': [{'instance_id': 'mr', 'transform': transform}]},
        })
        members = [dict(member, instance_id='mr', transform=transform)
                   for member in iter_geometry_members(resolved)]
        def probe(face, point):
            return detector_surface_contains(face, point, plane_tolerance_mm=1e-9)

        self.assertIsNone(resolve_detector_surface(instrument, members))
        face = resolve_detector_surface(instrument, members, instance_id='mr')
        self.assertNotIn('radius_mm', face)
        x0, y0, z0, x1, y1, z1 = resolved['detector']['box']
        self.assertEqual(face['center_mm'], [z1 + 11, (y0 + y1) / 2 + 13, 17 - (x0 + x1) / 2])
        self.assertEqual(face['normal'], [1, 0, 0])
        self.assertEqual(face['rectangle']['axes'], [[0, 0, -1], [0, 1, 0]])
        self.assertEqual(face['electrode_id'], resolved['detector']['id'])
        self.assertEqual(face['rectangle']['half_widths_mm'], [(x1 - x0) / 2, (y1 - y0) / 2])
        center = face['center_mm']
        self.assertTrue(probe(face, center))
        self.assertTrue(probe(face, [center[0], y1 + 13 - .01, 17 - x0 - .01]))
        self.assertFalse(probe(face, [z0 + 11, *center[1:]]))  # Rear face.
        self.assertFalse(probe(face, [center[0], y1 + 13, center[2]]))  # Physical edge.
        self.assertFalse(probe(face, [center[0], center[1], 17 - x0 + .01]))
        changed = copy.deepcopy(members)
        detector = next(row for row in changed if row['member_id'] == 'detector')
        detector['shape']['size_mm'][0] += 1.
        with self.assertRaisesRegex(ValueError, 'resolved detector bounds'):
            resolve_detector_surface(instrument, changed, instance_id='mr')

    def test_source_capture_rechecks_bytes_and_rejects_traversal(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ('composition.json', 'components.json'):
                (root / name).write_text(json.dumps({'name': name}), encoding='utf-8')
            with capture_assembly_sources('composition.json', 'components.json', root) as (documents, records):
                self.assertEqual(documents['composition']['name'], 'composition.json')
            with capture_recorded_assembly_sources(records, source_root=root) as loaded:
                self.assertEqual(loaded, documents)
            (root / 'composition.json').write_text('{}', encoding='utf-8')
            with self.assertRaises(ValueError):
                with capture_recorded_assembly_sources(records, source_root=root):
                    pass
            with self.assertRaises(ValueError):
                with capture_assembly_sources('../outside.json', 'components.json', root):
                    pass
