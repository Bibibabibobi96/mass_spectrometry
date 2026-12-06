"""CAD-free SIMION primitive and ideal-sheet projection contracts."""
import copy
import unittest

from msplatform.adapters.simion.assembly_geometry import _gem_shape, _pieces, _sheet_bounds
from msplatform.components.shape_query import shape_relation
from msplatform.contracts.rigid_transform import RigidTransform


class PrimitiveProjectionTests(unittest.TestCase):
    def test_annulus_keeps_bore_and_rejects_nonpositive_thickness(self):
        shape = dict(kind='annulus',center_xy_mm=[7,11],z_min_mm=2,z_max_mm=3,
                     inner_radius_mm=4,outer_radius_mm=6)
        before = copy.deepcopy(shape)
        converted = _gem_shape(shape)
        self.assertEqual(shape_relation(converted,[7,11,2.5]),'outside')
        self.assertEqual(shape_relation(converted,[12,11,2.5]),'interior')
        pose = RigidTransform('local','world',((1,0,0),(0,1,0),(0,0,1)),(0,0,0))
        pieces = _pieces(shape,pose,[])
        self.assertEqual(len(pieces),1)
        self.assertEqual(len(pieces[0][1]),1)
        self.assertEqual(shape,before)
        with self.assertRaises(ValueError):
            _gem_shape(dict(shape,z_max_mm=2))

    def test_sheet_axis_transform_and_unsupported_annulus_fail(self):
        pose = dict(schema_version=1,role='rigid_transform',from_frame_id='local',to_frame_id='world',
                    rotation=[[0,0,1],[1,0,0],[0,1,0]],translation_mm=[7,11,13])
        member = dict(shape=dict(kind='box',center_mm=[2,3,5],size_mm=[4,6,0]),transform=pose)
        axis,lo,hi,predicate = _sheet_bounds(member)
        self.assertEqual((axis,lo,hi,predicate),(0,[12,11,13],[12,15,19],{'kind':'rectangle'}))
        member['shape'] = dict(kind='annulus',center_xy_mm=[0,0],z_min_mm=1,z_max_mm=1,
                               inner_radius_mm=1,outer_radius_mm=2)
        with self.assertRaises(ValueError):
            _sheet_bounds(member)


if __name__ == '__main__':
    unittest.main()
