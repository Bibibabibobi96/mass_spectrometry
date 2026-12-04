"""Regression tests for the common grounded shield connector."""

from __future__ import annotations

import unittest

from msplatform.contracts.machine_contracts import validate_schema
from msplatform.adapters.simion.aperture import resolve_rectangular_aperture_discretization

from msplatform.components.rf_multipole.grounded_shield import require_grounded_potential
import hashlib
import json
from pathlib import Path


def read_retired_connector(name):
    """Read exact retired software output; current aperture math still runs."""
    path = Path(__file__).with_name("fixtures") / "retired_shield_connector.json"
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != "fe7b6ae9e6bf302ba6e7153767c948d1d06b474cc5187f8f69c2fbfcd260ae4f":
        raise AssertionError("retired connector software witness changed")
    record = json.loads(raw)["cases"][name]
    source = record["inputs"]
    left = source["sleeve_x_max_mm"]
    right = left + source["flange_thickness_mm"]
    actual = resolve_rectangular_aperture_discretization(
        mechanical_width_mm=source["aperture_width_mm"], mechanical_height_mm=source["aperture_height_mm"],
        cell_mm_xyz=source["cell_mm_xyz"], normal_axis="x", flange_min_mm=left, flange_max_mm=right,
        center_mm=dict(x=(left+right)/2, y=source["center_y_mm"], z=source["center_z_mm"]),
        pa_origin_mm={axis:source["pa_origin_"+axis+"_mm"] for axis in "xyz"},
        boolean_boundary_policy="exclude_shape_inside_or_on_v1")
    if actual != record["contract"]["aperture_discretization"]:
        raise AssertionError("current aperture math differs from original physical case")
    return record["gem_text"].splitlines(), record["contract"]



class GroundedShieldTests(unittest.TestCase):
    def test_voltage_contract_rejects_every_nonzero_or_nonfinite_value(self) -> None:
        self.assertEqual(require_grounded_potential(0.0, "shield"), 0.0)
        for value in (3.0, -1e-15, float("nan"), float("inf"), True, "0"):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "exactly 0 V"):
                    require_grounded_potential(value, "shield")

    def test_connection_closes_sleeve_with_grounded_apertured_flange(self) -> None:
        lines, contract = read_retired_connector("regular")
        gem = "\n".join(lines)
        self.assertEqual(contract["shield_potential_V"], 0.0)
        self.assertEqual(contract["grounded_sleeve_length_mm"], 0.5)
        self.assertEqual(contract["flange_thickness_mm"], 4.0)
        self.assertTrue(contract["full_radial_enclosure"])
        self.assertEqual(gem.count("e(9)"), 2)
        self.assertIn("centered_box3D", gem)

    def test_cell_sized_aperture_excludes_boolean_boundary_without_resizing(self) -> None:
        lines, contract = read_retired_connector("one_cell")
        discretization = contract["aperture_discretization"]
        validate_schema(
            discretization,
            "simion_rectangular_aperture_discretization.schema.json",
        )
        self.assertEqual(discretization["mechanical_width_mm"], 0.5)
        self.assertEqual(discretization["mechanical_height_mm"], 0.2)
        self.assertEqual(
            discretization["boolean_boundary_policy"],
            "exclude_shape_inside_or_on_v1",
        )
        self.assertEqual(discretization["numerical_carve_width_mm"], 0.5)
        self.assertEqual(discretization["numerical_carve_height_mm"], 0.2)
        self.assertTrue(discretization["compiled_pa_open_column_check_required"])
        self.assertEqual(discretization["grid_alignment"]["height_cells"], 1.0)
        self.assertTrue(
            discretization["grid_alignment"]["height_is_integer_cell_multiple"]
        )
        self.assertEqual(
            discretization["grid_alignment"]["warnings"],
            [
                "aperture_width_not_integer_cell_multiple",
                "aperture_y_edges_not_on_grid_nodes",
            ],
        )
        self.assertIn(
            "notin_inside_or_on { centered_box3D(-65.8,0,-18.4,4.4,0.5,0.2)",
            "\n".join(lines),
        )

    def test_integral_height_on_grid_faces_has_no_false_alignment_warning(self) -> None:
        """A centred aperture may correctly end at half-node cell faces."""
        contract = resolve_rectangular_aperture_discretization(
            mechanical_width_mm=1.0,
            mechanical_height_mm=1.5,
            cell_mm_xyz={"x": 0.2, "y": 0.2, "z": 0.1},
            normal_axis="x", flange_min_mm=-68.3, flange_max_mm=-64.3,
            center_mm={"x": -66.3, "y": 0., "z": 0.},
            pa_origin_mm={"x": -70., "y": -21.2, "z": -39.5},
            boolean_boundary_policy="exclude_shape_inside_or_on_v1",
        )
        alignment = contract["grid_alignment"]
        self.assertEqual(alignment["height_cells"], 15.0)
        self.assertTrue(alignment["height_is_integer_cell_multiple"])
        self.assertEqual(alignment["warnings"], [])

    def test_world_axis_permutations_preserve_warning_math_without_resizing(self) -> None:
        for normal in "xyz":
            axes = [a for a in "xyz" if a != normal]
            cells = dict.fromkeys("xyz", .2)
            cells[axes[1]] = .1
            center = dict.fromkeys("xyz", 0.)
            origin = dict.fromkeys("xyz", -2.)
            center[axes[0]] = .03
            with self.subTest(normal=normal):
                result = resolve_rectangular_aperture_discretization(
                    mechanical_width_mm=.5, mechanical_height_mm=1.5,
                    cell_mm_xyz=cells, normal_axis=normal, flange_min_mm=-1., flange_max_mm=0.,
                    center_mm=center, pa_origin_mm=origin,
                    boolean_boundary_policy="exclude_shape_inside_only_v1",
                )
                self.assertEqual(result["schema_version"], 3)
                self.assertEqual(result["normal_axis"], normal)
                self.assertEqual(result["center_mm"], center)
                self.assertEqual(result["pa_origin_mm"], origin)
                self.assertNotIn("flange_x_min_mm", result)
                self.assertEqual(result["numerical_carve_width_mm"], .5)
                self.assertEqual(result["numerical_carve_height_mm"], 1.5)
                self.assertEqual(result["grid_alignment"]["warnings"], [
                    "aperture_width_not_integer_cell_multiple",
                    f"aperture_{axes[0]}_edges_not_on_grid_nodes",
                ])
                self.assertEqual(set(result["grid_alignment"]["edge_grid_coordinates"]),
                                 {f"{a}_{side}" for a in axes for side in ("min", "max")})

    def test_generic_aperture_rejects_incomplete_pose_or_unknown_policy(self) -> None:
        args = dict(mechanical_width_mm=1., mechanical_height_mm=1.,
                    cell_mm_xyz=dict.fromkeys("xyz", .1), normal_axis="y",
                    flange_min_mm=-1., flange_max_mm=0., center_mm=dict.fromkeys("xyz", 0.),
                    pa_origin_mm=dict.fromkeys("xyz", -2.),
                    boolean_boundary_policy="exclude_shape_inside_only_v1")
        for change in ({"normal_axis": "q"}, {"center_mm": {"x": 0., "z": 0.}},
                       {"pa_origin_mm": {"x": 0., "y": 0.}},
                       {"boolean_boundary_policy": "resize_to_grid"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                resolve_rectangular_aperture_discretization(**(args | change))

    def test_rejects_aperture_smaller_than_one_cell_in_either_axis(self) -> None:
        common = dict(cell_mm_xyz={"x": .2, "y": .2, "z": .2}, normal_axis="x",
            flange_min_mm=-67.8, flange_max_mm=-63.8,
            center_mm=dict(x=-65.8, y=0., z=-18.4), pa_origin_mm=dict(x=-70., y=-2., z=-20.5),
            boolean_boundary_policy="exclude_shape_inside_or_on_v1")
        for width, height in ((0.199, 0.5), (0.5, 0.199)):
            with self.subTest(width=width, height=height):
                with self.assertRaisesRegex(ValueError, "at least one SIMION cell"):
                    resolve_rectangular_aperture_discretization(
                        **common,
                        mechanical_width_mm=width,
                        mechanical_height_mm=height,
                    )


if __name__ == "__main__":
    unittest.main()
