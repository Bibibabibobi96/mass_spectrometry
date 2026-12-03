"""Current geometry contracts and retired IP-exit geometry producer refusal."""
from __future__ import annotations
import copy
import importlib.util
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from msplatform.components.ion_processor.assembly_geometry import transform_shape
from msplatform.backends.simion.assembled_field_plan import _bounds
from msplatform.backends.simion.ip_geometry import _assembled_primitive as _primitive
from msplatform.components.ion_processor.convex_geometry import contains_shape
from msplatform.results.ip_prism_records import validate_recorded_aperture_specification


class IpPrismRecordedGeometryTests(unittest.TestCase):
    def test_convex_axis_permutation_preserves_vertices_and_exact_bounds(self):
        shape = dict(shape="convex_polyhedron", vertices_mm=[[0, 0, 0], [2, 0, 0], [0, 3, 0], [0, 0, 4]])
        original = copy.deepcopy(shape)
        transformed = transform_shape(shape, [[0, 0, -1], [1, 0, 0], [0, -1, 0]], [10, 20, 30])
        self.assertEqual(transformed, dict(shape="convex_polyhedron", vertices_mm=[
            [10, 20, 30], [10, 22, 30], [10, 20, 27], [6, 20, 30]]))
        self.assertEqual(_bounds(transformed), [6, 20, 27, 10, 22, 30])
        self.assertEqual(shape, original)
        self.assertTrue(contains_shape(transformed, [9.5, 20.25, 29.625]))
        self.assertFalse(contains_shape(transformed, [6, 22, 27]))  # Inside AABB, outside tetrahedron.

    def test_convex_primitive_is_intersection_of_outward_halfspaces(self):
        shape = dict(shape="convex_polyhedron", vertices_mm=[[0, 0, 0], [2, 0, 0], [0, 3, 0], [0, 0, 4]])
        rendered = _primitive(shape)
        self.assertNotIn("box", rendered)
        planes = [[float(v) for v in group.split(",")] for group in re.findall(r"half_space\(([^)]*)\)", rendered)]
        self.assertEqual(len(planes), 4)
        for point, expected in [([0.2, 0.3, 0.4], True), ([1.9, 2.9, 3.9], False), ([-0.1, 0.2, 0.3], False)]:
            inside = all(sum((point[a]-p[a])*p[a+3] for a in range(3)) <= 1e-12 for p in planes)
            self.assertEqual(inside, expected)
            self.assertEqual(inside, contains_shape(shape, point))

    def test_degenerate_convex_geometry_fails_before_rendering(self):
        shape = dict(shape="convex_polyhedron", vertices_mm=[[0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0]])
        for action in (lambda: transform_shape(shape, [[1, 0, 0], [0, 1, 0], [0, 0, 1]], [0, 0, 0]),
                       lambda: _bounds(shape), lambda: _primitive(shape)):
            with self.assertRaises(ValueError):
                action()

    def test_retired_producer_is_not_importable_or_executable(self):
        module = "msplatform.workflows.mr_design.ip_prism_local_geometry"
        self.assertIsNone(importlib.util.find_spec(module))
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run([sys.executable, "-I", "-B", "-m", module], cwd=directory,
                                    capture_output=True, timeout=30)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"No module named " + module.encode(), result.stderr)
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_recorded_aperture_schema_preserves_original_and_rejects_invalid(self):
        aperture = dict(frame_id="world", shape="circle", center_mm=[0., 0., -5.], normal=[0, 0, -1],
                        thickness_mm=.2, outer_half_widths_mm=[2., 2.], voltage_v=0.,
                        connection="prism_ground_shield", radius_mm=1.)
        original = copy.deepcopy(aperture)
        self.assertEqual(validate_recorded_aperture_specification(aperture, "world"), original)
        self.assertEqual(aperture, original)
        for update in (dict(frame_id="other"), dict(extra=True), dict(normal=[1, 0, 0]),
                       dict(center_mm=[.1, 0., -5.]), dict(thickness_mm=0), dict(voltage_v=float("nan")),
                       dict(radius_mm=2), dict(connection="assumed_ground"), dict(voltage_v=1),
                       dict(radius_mm=True)):
            with self.subTest(update=update), self.assertRaises(ValueError):
                validate_recorded_aperture_specification(dict(aperture, **update), "world")
        slit = dict(aperture, shape="y_slit", half_widths_mm=[1., .5])
        del slit["radius_mm"]
        self.assertEqual(validate_recorded_aperture_specification(slit, "world"), slit)
