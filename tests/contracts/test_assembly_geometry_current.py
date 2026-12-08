"""Current Assembly geometry cold admission without CAD or native solvers."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

from msplatform.applications.cad_projection import resolve_step_projection
from msplatform.adapters.comsol.assembly_geometry import project_assembly_geometry
from msplatform.components.geometry_members import assembly_geometry_members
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

    def test_comsol_detector_face_binds_current_assembly_and_rejects_drift(self):
        from msplatform import assembly, components
        from msplatform.adapters.comsol.assembly_particle_tracing import _authored_detector_face
        path = Path(__file__).resolve().parents[2] / 'src/msplatform/examples/oa_split_tof_native_small_v1.json'
        inputs = read_trace_author(path).to_dict()
        instrument = assembly.assemble(inputs['composition'],
            {name: components.resolve_component(request) for name, request in inputs['component_requests'].items()})
        snapshot = {name: getattr(instrument, name) for name in ('composition_plan', 'components_resolved', 'components_source')}
        projection = project_assembly_geometry(snapshot, outer_box_mm={'min': [-400, -400, -100], 'max': [400, 400, 920]})
        validation = {'position_mm': 1e-6, 'normal_abs': 1e-6}
        face = _authored_detector_face(instrument, projection, validation)
        self.assertEqual(face['surface_id'], 'detector_active_face')
        self.assertEqual(face['center_mm'], [69.01362184380704, 0, 0])
        self.assertEqual(face['normal'], [0, 0, 1])
        self.assertEqual(face['radius_mm'], 40)
        self.assertEqual(face['qualification'], 'authored_surface_native_boundary_unverified')
        changed = copy.deepcopy(projection)
        detector = next(member for member in changed['members'] if member['instance_id'] == 'tof' and member['member_id'] == 'detector')
        detector['transform']['translation_mm'][0] += 1
        with self.assertRaisesRegex(ValueError, 'transform'):
            _authored_detector_face(instrument, changed, validation)
        with self.assertRaisesRegex(ValueError, 'geometry validation'):
            _authored_detector_face(instrument, projection, {'position_mm': 1e-5, 'normal_abs': 1e-6})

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
