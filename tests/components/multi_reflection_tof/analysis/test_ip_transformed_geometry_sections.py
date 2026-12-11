"""Transformed IP geometry predicates used by the recorded prism figures."""
from importlib import import_module
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import numpy as np

from msplatform.components.ion_processor.assembly_geometry import (
    transformed_electrode_mask, transformed_shape_mask,
)
from msplatform.components.ion_processor.section_geometry import transformed_section_shapes


class TransformedGeometryTests(unittest.TestCase):
    def test_convex_section_and_membership_preserve_actual_solid(self):
        wedge = dict(shape="convex_polyhedron", vertices_mm=[
            [x, y, z] for y in [-1., 1.] for x, z in [(0., 0.), (2., 0.), (0., 2.)]])
        xyz = [np.array([.25, 1.5]), np.zeros(2), np.array([.25, 1.5])]
        np.testing.assert_array_equal(transformed_shape_mask(wedge, xyz), [True, False])
        self.assertEqual(len(transformed_section_shapes(wedge, 1, 0., (0, 2))[0][1]), 3)
        self.assertEqual(transformed_section_shapes(wedge, 1, 2., (0, 2)), [])

    def test_cutouts_and_exact_closed_box_section(self):
        body = dict(solids=[dict(shape="box", min_mm=[-2.]*3, max_mm=[2.]*3)],
                    cutouts=[dict(shape="box", min_mm=[-.5]*3, max_mm=[.5]*3)])
        xyz = [np.array([0., 1.]), np.zeros(2), np.zeros(2)]
        np.testing.assert_array_equal(transformed_electrode_mask([body], xyz), [False, True])
        self.assertEqual(transformed_section_shapes(body["solids"][0], 2, 3., (0, 1)), [])
        self.assertEqual(transformed_section_shapes(body["solids"][0], 2, 0., (0, 1))[0][1],
                         [[-2., -2.], [2., -2.], [2., 2.], [-2., 2.]])

    def test_cylinder_membership_rejects_degenerate_geometry(self):
        with self.assertRaisesRegex(ValueError, "degenerate cylinder"):
            transformed_shape_mask(dict(shape="cylinder3d", endpoints_mm=[[0.]*3]*2, radius_mm=1.),
                                   [np.zeros(1)]*3)

    def test_unused_mesh_executor_is_unavailable(self):
        module = "msplatform.workflows.mr_design.ip_prism_mesh_diagnostics"
        with self.assertRaises(ModuleNotFoundError) as missing:
            import_module(module)
        self.assertEqual(missing.exception.name, "msplatform.workflows")
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run([sys.executable, "-I", "-B", "-m", module], cwd=directory,
                                    capture_output=True, text=True, check=False, timeout=30)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("ModuleNotFoundError: No module named 'msplatform.workflows'", result.stderr)
            self.assertEqual(list(Path(directory).iterdir()), [])
