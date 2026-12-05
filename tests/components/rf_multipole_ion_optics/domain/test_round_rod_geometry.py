import json
import hashlib
import math
import unittest
from unittest.mock import patch
from pathlib import Path

import numpy as np

from msplatform.components.rf_multipole.design_request_files import (
    compile_design_request,
)
from msplatform.components.rf_multipole.round_rod_geometry import (
    build_rod_array,
    build_round_rod_array,
    points_inside_rods,
)
from msplatform.adapters.simion.rf_geometry import (
    render_axis_mapped_segmented_rod_array_gem,
    render_gem,
    render_grouped_rod_array_gem,
    render_segmented_rod_array_gem,
)
from msplatform.adapters.simion import rf_geometry as simion_geometry
ROOT = Path(__file__).resolve().parents[4]


class RoundRodGeometryTest(unittest.TestCase):
    def test_comsol_renderer_keeps_round_default_and_adds_explicit_ellipse(self):
        source = (ROOT / "src/msplatform/adapters/comsol/matlab/create_multipole_round_rods.m").read_text(
            encoding="utf-8"
        )
        self.assertIn("if isRound", source)
        self.assertIn("'Cylinder'", source)
        self.assertIn("'ECone'", source)
        self.assertIn("set('rat','1')", source)
        self.assertIn("major_axis_angle_rad", source)

    def test_round_default_preserves_legacy_document_bytes_and_values(self):
        inputs = {
            "radial_order_n": 2,
            "electrode_count": 4,
            "inscribed_radius_r0_mm": 4.0,
            "rod_radius_mm": 4.592,
            "rod_z_min_mm": 5.8,
            "rod_z_max_mm": 85.4,
            "orientation_rad": 0.17,
        }
        center_radius = inputs["inscribed_radius_r0_mm"] + inputs["rod_radius_mm"]
        rods = []
        for index in range(inputs["electrode_count"]):
            angle = inputs["orientation_rad"] + 2 * math.pi * index / inputs["electrode_count"]
            rods.append(
                {
                    "rod_id": index + 1,
                    "electrode_group": 1 if index % 2 == 0 else 2,
                    "angle_rad": angle,
                    "center_x_mm": center_radius * math.cos(angle),
                    "center_y_mm": center_radius * math.sin(angle),
                    "radius_mm": inputs["rod_radius_mm"],
                    "z_min_mm": inputs["rod_z_min_mm"],
                    "z_max_mm": inputs["rod_z_max_mm"],
                }
            )
        legacy = {
            "inscribed_radius_r0": inputs["inscribed_radius_r0_mm"],
            "rod_radius": inputs["rod_radius_mm"],
            "rod_center_radius": center_radius,
            "rod_length": inputs["rod_z_max_mm"] - inputs["rod_z_min_mm"],
            "rods": rods,
        }
        default = build_rod_array(**inputs)
        wrapper = build_round_rod_array(**inputs)
        self.assertEqual(default, legacy)
        self.assertEqual(wrapper, legacy)
        self.assertEqual(
            json.dumps(default, separators=(",", ":")),
            json.dumps(legacy, separators=(",", ":")),
        )

    def test_exact_directions_share_array_authority_without_snapping_near_angles(self):
        diagonal = math.sqrt(0.5)
        triangular = math.sqrt(3.0) / 2
        expected = {
            30: (triangular, 0.5), 45: (diagonal, diagonal), 60: (0.5, triangular),
            120: (-0.5, triangular), 135: (-diagonal, diagonal), 150: (-triangular, 0.5),
            210: (-triangular, -0.5), 225: (-diagonal, -diagonal), 240: (-0.5, -triangular),
            300: (0.5, -triangular), 315: (diagonal, -diagonal), 330: (triangular, -0.5),
        }
        orientations = [(45, n) for n in (0, 1, -1, 9, -9, 17, -17)]
        orientations += [(30, n) for n in (1, 2, -1, -2, 13, -13)]
        for degrees_per_step, starting_step in orientations:
            orientation = starting_step * (degrees_per_step * math.pi / 180)
            for count in (4, 6, 8):
                for kind in ("round", "ellipse"):
                    options = {"rod_radius_mm": 2.0} if kind == "round" else {
                        "cross_section": dict(shape="ellipse", semi_major_axis_mm=2.0,
                            semi_minor_axis_mm=1.5, major_axis_orientation="tangential"),
                    }
                    with self.subTest(orientation=orientation, count=count, kind=kind):
                        result = build_rod_array(radial_order_n=count // 2, electrode_count=count,
                            inscribed_radius_r0_mm=4.0, rod_z_min_mm=0.0, rod_z_max_mm=20.0,
                            orientation_rad=orientation, **options)
                        radius = result["rod_center_radius"]
                        for index, rod in enumerate(result["rods"]):
                            degrees = (starting_step * degrees_per_step + 360 * index // count) % 360
                            angle = orientation + 2 * math.pi * index / count
                            self.assertEqual(rod["angle_rad"], angle)
                            if kind == "ellipse":
                                self.assertEqual(rod["major_axis_angle_rad"], angle + math.pi / 2)
                            unit = expected.get(degrees, (math.cos(angle), math.sin(angle)))
                            self.assertEqual((rod["center_x_mm"], rod["center_y_mm"]),
                                             tuple(radius * value for value in unit))

        for arbitrary in (math.nextafter(math.pi / 6, math.inf),
                          math.nextafter(-math.pi / 6, -math.inf),
                          math.nextafter(math.pi / 4, math.inf),
                          math.nextafter(-5 * (math.pi / 4), -math.inf),
                          math.nextafter(9 * (math.pi / 4), math.inf),
                          -15 * (math.pi / 12), 1e99):
            for count in (4, 6, 8):
                array = build_round_rod_array(radial_order_n=count // 2, electrode_count=count,
                    inscribed_radius_r0_mm=4.0, rod_radius_mm=2.0, rod_z_min_mm=0.0, rod_z_max_mm=20.0,
                    orientation_rad=arbitrary)
                for index, rod in enumerate(array["rods"]):
                    angle = arbitrary + 2 * math.pi * index / count
                    self.assertEqual((rod["angle_rad"], rod["center_x_mm"], rod["center_y_mm"]),
                                     (angle, 6.0 * math.cos(angle), 6.0 * math.sin(angle)))

    def test_ellipse_centers_orientation_and_point_membership(self):
        array = build_rod_array(
            radial_order_n=2,
            electrode_count=4,
            inscribed_radius_r0_mm=3.74,
            rod_z_min_mm=0.0,
            rod_z_max_mm=20.0,
            cross_section={
                "shape": "ellipse",
                "semi_major_axis_mm": 4.3,
                "semi_minor_axis_mm": 1.88,
                "major_axis_orientation": "tangential",
            },
        )
        self.assertAlmostEqual(array["rod_center_radius"], 5.62)
        first, opposite = array["rods"][0], array["rods"][2]
        self.assertAlmostEqual(first["center_x_mm"], 5.62)
        self.assertAlmostEqual(first["center_y_mm"], 0.0)
        self.assertAlmostEqual(first["major_axis_angle_rad"], math.pi / 2)
        self.assertAlmostEqual(
            (first["center_x_mm"] - first["semi_minor_axis_mm"])
            - (opposite["center_x_mm"] + opposite["semi_minor_axis_mm"]),
            7.48,
        )
        for rod in array["rods"]:
            relative_angle = (rod["major_axis_angle_rad"] - rod["angle_rad"]) % math.pi
            self.assertAlmostEqual(relative_angle, math.pi / 2)
        points = np.array(
            [
                [first["center_x_mm"], first["center_y_mm"]],
                [first["center_x_mm"], first["center_y_mm"] + 4.3],
                [first["center_x_mm"], first["center_y_mm"] + 4.31],
                [0.0, 0.0],
            ]
        )
        np.testing.assert_array_equal(
            points_inside_rods(points, array),
            np.array([True, True, False, False]),
        )
        radial = build_rod_array(
            radial_order_n=2,
            electrode_count=4,
            inscribed_radius_r0_mm=3.74,
            rod_z_min_mm=0.0,
            rod_z_max_mm=20.0,
            cross_section={
                "shape": "ellipse",
                "semi_major_axis_mm": 4.3,
                "semi_minor_axis_mm": 1.88,
                "major_axis_orientation": "radial",
            },
        )
        self.assertAlmostEqual(radial["rod_center_radius"], 8.04)
        self.assertAlmostEqual(radial["rods"][0]["major_axis_angle_rad"], 0.0)

    def test_segmented_renderer_canonical_family_geometry_and_hashes(self):
        expected = {
            "quadrupole": (16, 4, "427647f0200eda36fad92c40a0c36739ca6d316bcbf7e7e8fc7d5f67dff960f7", "c811a0ff39044a3caee40dc3b058cfd7bc77c53edb1045340a304481e15a2b7d"),
            "hexapole": (24, 6, "be36a3afbd12358358050ec7f738be1b23b11680ad20e95414f398a8d117fb68", "ee39c8445a1c7a090130b37d43e9d71c54db74d30cc0518132386cc8601c3d36"),
            "octupole": (32, 8, "ad360170406c7d1c2e9718ced65709f221930380cdc5b6a861fd0d4918307d8c", "3e80b28238e8e0b39c43a78d829d6c64fb3842666b61ec4b7601ef8cc7a4be45"),
        }
        for family, (rod_count, center_count, canonical_sha256, mapped_sha256) in expected.items():
            with self.subTest(family=family):
                resolved = json.loads(
                    (
                        ROOT
                        / f"src/msplatform/components/rf_multipole/variants/{family}/config/resolved_design_no_acceleration_full_length.json"
                    ).read_text(encoding="utf-8")
                )
                segmented = resolved["segmentation"]["segmented_rod_array"]
                electrodes = segmented["electrodes"]
                self.assertEqual(segmented["segment_count"], 4)
                self.assertEqual(len(electrodes), rod_count)
                self.assertEqual(
                    len({(item["center_x_mm"], item["center_y_mm"]) for item in electrodes}),
                    center_count,
                )
                self.assertEqual({item["radius_mm"] for item in electrodes}, {2.0})
                self.assertEqual(
                    {int(item["electrode_id"]) for item in electrodes}, set(range(1, 9))
                )
                self.assertEqual(
                    len({(item["z_min_mm"], item["z_max_mm"]) for item in electrodes}), 4
                )
                gem = render_segmented_rod_array_gem(segmented)
                self.assertEqual(hashlib.sha256(gem.encode()).hexdigest(), canonical_sha256)
                mapped = render_axis_mapped_segmented_rod_array_gem(
                    segmented,
                    axial_origin_mm=-148.4,
                    transverse_origin_mm=(2.5, -1.25),
                    rotation_axis=1,
                    rotation_degrees=90,
                    indent="  ",
                    significant_digits=12,
                )
                self.assertEqual(len(mapped.splitlines()), rod_count)
                self.assertEqual(hashlib.sha256(mapped.encode()).hexdigest(), mapped_sha256)

    def test_segmented_renderer_rejects_invalid_primitives(self):
        valid = {
            "segment_count": 2,
            "electrodes": [
                {
                    "electrode_id": electrode_id,
                    "center_x_mm": float(electrode_id),
                    "center_y_mm": 1.0,
                    "z_min_mm": 0.0,
                    "z_max_mm": 1.0,
                    "radius_mm": 0.5,
                }
                for electrode_id in range(1, 5)
            ],
        }
        render_segmented_rod_array_gem(valid)
        for label, pattern, mutate in (
            ("segment_count", "segments", lambda value: value.update(segment_count=True)),
            ("length", "length", lambda value: value["electrodes"][0].update(z_max_mm=0.0)),
            ("radius", "finite", lambda value: value["electrodes"][0].update(radius_mm=float("nan"))),
            ("incomplete", "incomplete", lambda value: value["electrodes"][0].pop("center_x_mm")),
            ("bool_id", "namespace", lambda value: value["electrodes"][0].update(electrode_id=True)),
            ("fractional_id", "namespace", lambda value: value["electrodes"][0].update(electrode_id=1.5)),
            ("gapped_id", "complete", lambda value: value["electrodes"][0].update(electrode_id=5)),
        ):
            with self.subTest(label=label):
                candidate = json.loads(json.dumps(valid))
                mutate(candidate)
                with self.assertRaisesRegex(ValueError, pattern):
                    render_segmented_rod_array_gem(candidate)

    def test_axis_mapped_renderer_strictly_validates_placement(self):
        resolved = json.loads(
            (
                ROOT
                / "src/msplatform/components/rf_multipole/variants/quadrupole/config/resolved_design_no_acceleration_full_length.json"
            ).read_text(encoding="utf-8")
        )
        segmented = resolved["segmentation"]["segmented_rod_array"]
        base = {
            "axial_origin_mm": 0.0,
            "transverse_origin_mm": (0.0, 0.0),
            "rotation_axis": 1,
            "rotation_degrees": 90.0,
            "indent": "  ",
            "significant_digits": 12,
        }
        for label, pattern, override in (
            ("bool_origin", "axial_origin", {"axial_origin_mm": True}),
            ("nan_origin", "finite", {"axial_origin_mm": float("nan")}),
            ("inf_transverse", "finite", {"transverse_origin_mm": (0.0, float("inf"))}),
            ("list_transverse", "tuple", {"transverse_origin_mm": [0.0, 0.0]}),
            ("bool_axis", "selector", {"rotation_axis": True}),
            ("fractional_axis", "selector", {"rotation_axis": 1.5}),
            ("invalid_axis", "selector 1", {"rotation_axis": 2}),
            ("nan_degrees", "finite", {"rotation_degrees": float("nan")}),
            ("bool_degrees", "rotation_degrees", {"rotation_degrees": False}),
            ("bool_digits", "significant_digits", {"significant_digits": True}),
            ("low_digits", "significant_digits", {"significant_digits": 0}),
            ("high_digits", "significant_digits", {"significant_digits": 18}),
            ("bad_indent", "indent", {"indent": "\t"}),
        ):
            with self.subTest(label=label):
                kwargs = {**base, **override}
                with self.assertRaisesRegex(ValueError, pattern):
                    render_axis_mapped_segmented_rod_array_gem(segmented, **kwargs)

    def test_production_render_gem_uses_shared_local_segmented_primitive(self):
        from msplatform.adapters.simion import rf_geometry

        for family in ("quadrupole", "hexapole", "octupole"):
            resolved = json.loads(
                (
                    ROOT
                    / f"src/msplatform/components/rf_multipole/variants/{family}/config/resolved_design_no_acceleration_full_length.json"
                ).read_text(encoding="utf-8")
            )
            with self.subTest(family=family), patch.object(
                rf_geometry,
                "_render_local_segmented_rod_array_gem",
                wraps=simion_geometry._render_local_segmented_rod_array_gem,
            ) as renderer:
                gem = render_gem(resolved, 0.2)
                renderer.assert_called_once_with(
                    resolved["segmentation"]["segmented_rod_array"], electrode_ids=None,
                )
                local = simion_geometry._render_local_segmented_rod_array_gem(
                    resolved["segmentation"]["segmented_rod_array"],
                    indent="  ",
                    significant_digits=12,
                )
                self.assertIn(local, gem)

    def test_quadrupole_uses_same_array_generator(self):
        array = build_round_rod_array(
            radial_order_n=2,
            electrode_count=4,
            inscribed_radius_r0_mm=4.0,
            rod_radius_mm=4.592,
            rod_z_min_mm=5.8,
            rod_z_max_mm=85.4,
        )
        self.assertEqual([rod["electrode_group"] for rod in array["rods"]], [1, 2, 1, 2])
        positions = [(round(rod["center_x_mm"], 12), round(rod["center_y_mm"], 12)) for rod in array["rods"]]
        self.assertEqual(positions, [(8.592, 0.0), (0.0, 8.592), (-8.592, 0.0), (0.0, -8.592)])
        gem = render_grouped_rod_array_gem(array)
        self.assertIn("cylinder(8.592,0,0, 4.592,, 79.6)", gem)
        self.assertEqual(gem.count("fill { within { cylinder"), 4)



    def resolve(self, variant: str, ratio: float):
        root = ROOT / "src/msplatform/components/rf_multipole/variants" / variant
        request = json.loads(
            (root / "config/requests/mechanical_base.json").read_text(encoding="utf-8")
        )
        request["geometry_mm"]["rod_radius_ratio"] = ratio
        return compile_design_request(request, expected_identity=request["identity"])

    def test_hexapole_and_octupole_share_one_generator(self):
        for project, count, ratio in (
            ("hexapole", 6, 0.55),
            ("octupole", 8, 0.36),
        ):
            geometry = self.resolve(project, ratio)
            rods = geometry["geometry_mm"]["rod_array"]["rods"]
            self.assertEqual(len(rods), count)
            self.assertEqual([rod["electrode_group"] for rod in rods], [1, 2] * (count // 2))
            for rod in rods:
                radius = math.hypot(rod["center_x_mm"], rod["center_y_mm"])
                self.assertAlmostEqual(
                    radius, geometry["geometry_mm"]["rod_array"]["rod_center_radius"]
                )


    def test_same_geometry_exports_all_rods_to_simion(self):
        resolved = json.loads(
            (
                ROOT
                / "src/msplatform/components/rf_multipole/variants/octupole/config/resolved_design_no_acceleration_full_length.json"
            ).read_text()
        )
        gem = render_gem(resolved, 0.2)
        self.assertEqual(gem.count("e(1) { fill { within { cylinder"), 4)
        self.assertEqual(gem.count("e(2) { fill { within { cylinder"), 4)
        self.assertIn("planar,none", gem)
        self.assertIn(f"parent_resolved_sha256={resolved['resolved_sha256']}", gem)



    def test_segmented_bare_geometry_exports_only_independent_rod_groups(self):
        resolved = json.loads(
            (
                ROOT
                / "src/msplatform/components/rf_multipole/variants/hexapole/config/resolved_design_no_acceleration_full_length.json"
            ).read_text(encoding="utf-8")
        )
        segmented = resolved["segmentation"]["segmented_rod_array"]
        gem = render_gem(resolved, 0.2)
        for electrode_id in range(1, 9):
            self.assertIn(f"e({electrode_id}) {{ fill {{ within {{ cylinder", gem)
        self.assertNotIn("e(9) { fill {", gem)
        self.assertNotIn("e(10) { fill {", gem)
        self.assertEqual(resolved["geometry_mm"]["enclosure_layout"]["bodies"], [])
        self.assertNotIn("e(3) { fill {\n    within { cylinder(0,0", gem)
        quad_gem = render_segmented_rod_array_gem(segmented)
        self.assertEqual(quad_gem.count("locate(0,0,"), 24)
        self.assertIn("e(8) { fill { within { cylinder(", quad_gem)
        first = segmented["electrodes"][0]
        self.assertIn(f"locate(0,0,{first['z_max_mm']:.15g})", quad_gem)



    def test_explicit_shell_adds_one_ground_group_to_segmented_rods(self):
        request = json.loads((ROOT / "src/msplatform/components/rf_multipole/variants/octupole/config/requests/grounded_shell.json").read_text(encoding="utf-8"))
        resolved = compile_design_request(request, expected_identity=request["identity"])
        gem = render_gem(resolved, 0.2)
        view = simion_geometry.physical_electrode_view(resolved)
        rods = [row for row in view if row["scientific_id"] != "grounded_shell"]
        ground = [row for row in view if row["scientific_id"] == "grounded_shell"]
        self.assertEqual({row["native_electrode_id"] for row in rods}, set(range(1, 9)))
        self.assertEqual(len(ground), 1)
        self.assertEqual(ground[0]["native_electrode_id"], 9)
        self.assertIn("e(9) { fill {", gem)
        self.assertNotIn("e(10) { fill {", gem)
        self.assertIn("; enclosure_role=shell", gem)
        self.assertNotIn("interfaces_mm", resolved)

    def test_bare_ports_use_real_rod_faces_without_optical_components(self):
        resolved = self.resolve("hexapole", 0.55)
        geometry = resolved["geometry_mm"]
        self.assertEqual(geometry["enclosure"], {"model": "bare"})
        self.assertEqual(geometry["enclosure_layout"]["bodies"], [])
        for side, face in (("entrance", "rod_z_min"), ("exit", "rod_z_max")):
            port = geometry["enclosure_layout"]["ports"]["mechanical_" + side]
            self.assertEqual(port["center_mm"], [0., 0., geometry[face]])
            self.assertEqual(port["cross_section"]["shape"], "open_rod_envelope")
            self.assertIsNone(port["wall_thickness_mm"])
        self.assertNotIn("interfaces_mm", resolved)


if __name__ == "__main__":
    unittest.main()
