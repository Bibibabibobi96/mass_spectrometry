"""One current Assembly compiler; historical numerical ABI/GEM parity is not claimed."""
import copy
from decimal import Decimal
import hashlib
import itertools
import json
from pathlib import Path
import subprocess
import sys
import sysconfig
import tempfile
import unittest
from msplatform.applications.capability_planning import compile_admitted_simion_geometry
from msplatform.components.catalog import resolve_component
from msplatform.components.orthogonal_accelerator.geometry_members import iter_geometry_members
from msplatform.components.shape_query import oa_witness_extent
from msplatform.contracts.rigid_transform import FramedPosition, RigidTransform
from tests.assembly.frontend.frontend_fixtures import canonical_bare_assembly_fixture


class BareFrontendGeometryTests(unittest.TestCase):
    def test_explicit_two_zone_profile_required_and_science_unchanged(self):
        from importlib.util import find_spec
        self.assertIsNone(find_spec('msplatform.backends'))
        self.assertIsNone(find_spec('msplatform.adapters.simion.bare_frontend_geometry'))
        fields = ('rod_id','electrode_group','angle_rad','center_x_mm','center_y_mm','radius_mm','z_min_mm','z_max_mm')
        for case_id in ('two_zone_oatof','two_zone_mr','three_zone_mr'):
            with self.subTest(case=case_id):
                instrument, numerics, witness = canonical_bare_assembly_fixture(case_id)
                case = witness['cases'][case_id]
                before = copy.deepcopy((instrument.components_source, instrument.composition_plan, numerics))
                compiled = compile_admitted_simion_geometry(instrument, numerics=numerics)
                self.assertEqual((instrument.components_source, instrument.composition_plan, numerics), before)
                self.assertEqual(compiled.frontend_geometry['role'], 'simion_rf_oa_geometry')
                self.assertFalse(witness['runtime_input'])
                old = witness['historical_inputs']['guide']['rod_array']['rods']
                current = instrument.components_resolved['multipole']['geometry_mm']
                self.assertEqual(current['enclosure']['model'], 'bare')
                # Preserve the frozen witness, but the current exact 45-degree
                # family deliberately no longer uses platform trigonometry.
                # Project only the four analytic diagonals; all other historical
                # dimensions and identifiers remain exact comparison inputs.
                expected = [{k: rod[k] for k in fields} for rod in old]
                radius = witness['historical_inputs']['guide']['rod_array']['rod_center_radius']
                diagonal = radius * float(Decimal('0.5').sqrt())
                for rod_id, signs in ((2, (1, 1)), (4, (-1, 1)), (6, (-1, -1)), (8, (1, -1))):
                    rod = expected[rod_id - 1]
                    self.assertEqual(rod['rod_id'], rod_id)
                    rod['center_x_mm'], rod['center_y_mm'] = (sign * diagonal for sign in signs)
                self.assertEqual([{k: rod[k] for k in fields} for rod in current['rod_array']['rods']], expected)
                poses = {r['instance_id']:RigidTransform.from_contract(r['transform'])
                         for r in instrument.composition_plan['composition']['instances']}
                port_face = list(case['old_world_geometry']['port']['center_mm'])
                mr = case['old_target_solver_frame'] == 'mrtof_global_cartesian'
                # The recorded aperture center is the wall mid-plane; Assembly
                # connects at the explicitly recorded mechanical outer face.
                port_face[1 if mr else 0] = case['old_world_geometry']['port'][
                    'flange_min_mm' if mr else 'negative_x_face_mm']
                for name,port,expected in (
                    ('multipole','mechanical_exit',[case['old_numerical_abi']['guide_exit_center_mm'][a] for a in 'xyz']),
                    ('oa','side_entry',port_face),
                ):
                    center = instrument.components[name].assembly_interface['ports'][port]['center_mm']
                    actual = poses[name].transform_position(FramedPosition(poses[name].from_frame_id,tuple(center)))
                    self.assertEqual(list(actual.coordinates_mm), expected)
                points = []
                for member in iter_geometry_members(instrument.components_resolved['oa']):
                    for point in itertools.product(*oa_witness_extent(member['shape'])):
                        points.append(poses['oa'].transform_position(
                            FramedPosition(poses['oa'].from_frame_id,tuple(point))).coordinates_mm)
                bounds = {a+'_'+s:op(p[i] for p in points) for i,a in enumerate('xyz')
                          for s,op in (('min',min),('max',max))}
                self.assertEqual(bounds,case['old_world_geometry']['actual_bounds_mm'])
                bindings = compiled.frontend_geometry['electrode_bindings']['multipole']
                self.assertIsNone(instrument.components_resolved['multipole']['segmentation']['segmented_rod_array'])
                self.assertEqual(len(bindings), 2)
                self.assertEqual(len(set(bindings.values())), 2)
                self.assertNotEqual(hashlib.sha256(compiled.frontend_gems['parent'].encode()).hexdigest(),case['old_gem_sha256'])
        request = copy.deepcopy(witness['current_component_requests']['two_zone'])
        del request['design']['geometry_profile']
        with self.assertRaisesRegex(ValueError,'geometry_profile'):
            resolve_component(request)

    def test_cold_actual_compiler_never_imports_root_modules(self):
        import numpy

        instrument,numerics,witness = canonical_bare_assembly_fixture()
        payload = dict(requests={n:witness['current_component_requests'][k]
                                for n,k in (('multipole','multipole'),('oa','two_zone'))},
                       composition=instrument.composition_plan['composition'],numerics=numerics)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'request.json'
            path.write_text(json.dumps(payload),encoding='utf-8')
            root = Path(__file__).resolve().parents[2]
            code = """import sys,json,importlib.util
from pathlib import Path
sys.path[:0]=sys.argv[2:]
from msplatform import assembly,components
from msplatform.applications.capability_planning import compile_admitted_simion_geometry
request=json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
parts={name:components.resolve_component(value) for name,value in request['requests'].items()}
compiled=compile_admitted_simion_geometry(assembly.assemble(request['composition'],parts),numerics=request['numerics'])
assert compiled.frontend_gems['parent'] and compiled.frontend_geometry['role']=='simion_rf_oa_geometry'
assert importlib.util.find_spec('msplatform.backends') is None
assert importlib.util.find_spec('msplatform.adapters.simion.bare_frontend_geometry') is None
assert not any(x.split('.')[0] in {'common','projects','integrations'} for x in sys.modules)
print('COLD_CURRENT_ASSEMBLY=PASS')
"""
            # The locked dependencies can be installed outside the interpreter's purelib.
            # Admit the directory already supplying NumPy, without inheriting PYTHONPATH or .pth files.
            dependency_roots = dict.fromkeys((str(Path(numpy.__file__).resolve().parents[1]),
                                              sysconfig.get_path('purelib')))
            result = subprocess.run([sys.executable,'-I','-S','-B','-c',code,str(path),
                str(root/'src'), *dependency_roots],cwd=directory,capture_output=True,
                text=True,encoding='utf-8',timeout=30)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertIn('COLD_CURRENT_ASSEMBLY=PASS',result.stdout)
