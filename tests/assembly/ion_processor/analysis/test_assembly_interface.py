"""Independent mechanical vectors for the complete native IP interface."""
import copy
import unittest

from msplatform.components.ion_processor.assembly_interface import build_assembly_interface
from msplatform.components.ion_processor.native_geometry import select_physical_design
from msplatform.contracts.machine_contracts import validate_schema

from tests.components.ion_processor.test_functional import load_config


def selected_design():
    config = load_config()
    numerics = config["numerics"]
    return select_physical_design(
        config["baseline"],
        selection_grid_mm=numerics["native_grid_mm"],
        auxiliary_segments=numerics["native_aux_segments"],
    )


class ExtractionShieldInterfaceTests(unittest.TestCase):
    def test_actual_native_guide_inlet_is_open_rod_end_not_hp_lens(self):
        selected = selected_design()
        before = copy.deepcopy(selected)
        interface = build_assembly_interface(selected)
        validate_schema(interface, "component_geometry_interface_v5.schema.json")
        port = interface["ports"]["guide_inlet"]
        self.assertEqual(port["center_mm"], [0, 0, 0])
        self.assertEqual(port["outward_normal"], [-1, 0, 0])
        self.assertEqual(port["surface_kind"], "open_rod_entrance")
        self.assertIsNone(port["wall_thickness_mm"])
        self.assertAlmostEqual(port["cross_section"]["inscribed_radius_mm"], 2.)
        electrodes = sorted(selected["projection"]["electrodes"], key=lambda row: row["electrode_id"])
        self.assertEqual([row["electrode_id"] for row in electrodes], list(range(1, 16)))
        self.assertEqual(interface["component_electrodes"],
                         [dict(electrode_group_id=row["name"], role=row["name"]) for row in electrodes])
        self.assertEqual(set(interface["ports"]), {"guide_inlet", "extraction_exit"})
        self.assertEqual(selected, before)

    def test_true_outer_face_width_normal_and_identity_without_mutation(self):
        selected = selected_design()
        before = copy.deepcopy(selected)
        interface = build_assembly_interface(selected)
        validate_schema(interface, "component_geometry_interface_v5.schema.json")
        port = interface["ports"]["extraction_exit"]
        self.assertEqual(selected, before)
        self.assertEqual(interface["variant_id"], "native_ion_processor")
        self.assertIn(dict(electrode_group_id="lp_commonmode_shield", role="lp_commonmode_shield"), interface["component_electrodes"])
        self.assertEqual(port["center_mm"], [170, 3.5, 0])
        self.assertEqual(port["outward_normal"], [0, 1, 0])
        self.assertEqual(port["wall_thickness_mm"], .5)
        self.assertEqual(port["cross_section"], dict(shape="rectangle", width_mm=.8, height_mm=8,
            width_axis=[0, 0, -1], height_axis=[1, 0, 0]))

    def test_nondefault_cutout_and_wall_define_port(self):
        selected = selected_design()
        source = selected["projection"]
        shield = next(item for item in source["electrodes"] if item["electrode_id"] == 14)
        max(shield["solids"], key=lambda item: item["max_mm"][1])["max_mm"][1] = 3.8
        shield["cutouts"][0]["max_mm"][1] = 3.9
        shield["cutouts"][0]["min_mm"][2] = -.6
        shield["cutouts"][0]["max_mm"][2] = .6
        port = build_assembly_interface(selected)["ports"]["extraction_exit"]
        self.assertEqual(port["center_mm"], [170, 3.8, 0])
        self.assertEqual(port["cross_section"]["width_mm"], 1.2)
        self.assertAlmostEqual(port["wall_thickness_mm"], .8)

    def test_nonpenetrating_or_open_rim_cutout_is_rejected(self):
        for bound, axis, value in (("max_mm", 1, 3.4), ("min_mm", 1, 3.1), ("max_mm", 2, 3.5)):
            with self.subTest(bound=bound, axis=axis):
                selected = selected_design()
                source = selected["projection"]
                next(item for item in source["electrodes"] if item["electrode_id"] == 14)["cutouts"][0][bound][axis] = value
                with self.assertRaisesRegex(ValueError, "E14.*cutout"):
                    build_assembly_interface(selected)

    def test_missing_ambiguous_and_wrong_frame_fail_at_provider(self):
        for kind in ("missing", "duplicate", "frame"):
            selected = selected_design()
            source = selected["projection"]
            if kind == "missing":
                source["electrodes"] = []
            elif kind == "duplicate":
                source["electrodes"] *= 2
            else:
                source["frame_id"] = "assembly_frame"
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                build_assembly_interface(selected)
