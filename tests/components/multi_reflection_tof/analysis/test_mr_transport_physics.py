from __future__ import annotations
from tests.components.multi_reflection_tof.test_support.mr_geometry_inputs import geometry_authority, pure_geometry_inputs

import copy
import json
import math
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from msplatform.contracts.rigid_transform import RigidTransform
from msplatform.assembly.resolve_assembly import compile_assembly_layout
from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.components.multi_reflection_tof.physical_model import derive_two_zone_focus, derive_two_zone_placement
from msplatform.components.multi_reflection_tof.physical_model import resolve_trajectory_profile
from msplatform.components.multi_reflection_tof.physical_model import derive_mirror_voltage_bounds, derive_operating_energy_envelope
from msplatform.inputs.mr_physical_model import read_current_physical_model
from msplatform.applications.mr_physical_model import admit_recorded_mr_model
from msplatform.adapters.simion.native_system_geometry import build_analyzer_gem, resolve_static_iob_origins
from msplatform.applications.oa_mr_geometry import resolve_accelerator_iob_origin
from msplatform.assembly.models.oa_mr import resolve_oa_mr_direct_pose
from msplatform.adapters.simion.mr_geometry import build_simion_gem
from msplatform.applications.oa_focus_model import derive_focus_pa as derive_oa_provider_plan
from msplatform.components.orthogonal_accelerator.two_zone_geometry import derive_shielded_rectangular_enclosure
from msplatform.components.multi_reflection_tof.resolved_geometry import (
    compile_dual_stripe_edge_evaluators,
    compile_return_stripe_entry_gap,
    dual_stripe_width_at_y_mm,
    geometry_fingerprint,
    geometry_receipt,
    resolve_geometry,
)
from msplatform.analysis.mr_event_analysis import summarize_events
from msplatform.io.mr_event_wire import parse_events
from tests.components.multi_reflection_tof.test_support.cad_pose_contract import (
    load_cad_pose_contract,
    project_to_source,
    source_to_project,
)
from msplatform.components.multi_reflection_tof.dual_stripe_l0 import analyze_dual_stripe_l0
from msplatform.components.multi_reflection_tof.mirror_l0 import (
    MirrorL0Design,
    axial_potential_gradient_v_per_mm,
    axial_potential_v,
    derive_mirror_l0_slope_tolerance_per_v,
    effective_axial_width_mm,
    normalized_period_slope_per_v,
    optimize_fixed_geometry_voltages,
    three_point_normalized_period_slopes_per_v,
    three_point_report,
)
from msplatform.applications.mr_mirror_search import map_l1_family_jobs, parallel_global_l0_family_search
from msplatform.components.multi_reflection_tof.mirror_l1 import (
    continue_fixed_e_l0_family_to_gamma,
    map_at_energy,
    screen_l1_fixed_geometry,
)
from msplatform.components.multi_reflection_tof.mirror_family_selection import screen_l1_family
from msplatform.components.multi_reflection_tof.mirror_geometry_parameters import derive_mirror_boundaries
from tests.components.multi_reflection_tof.analysis.test_simion_event_analysis import (
    static_return_chain,
    terminal,
)


PROJECT = Path(__file__).resolve().parents[4] / "src/msplatform/components/multi_reflection_tof"


def reframe_oa_mr_plan(plan, rotation):
    """Recompile the same component layout in a different parent frame."""
    recipe = copy.deepcopy(plan["composition"])
    movement = RigidTransform(plan["assembly_frame_id"], "instrument.assembly", rotation, (32., -16., 8.))
    recipe["assembly_frame_id"] = movement.to_frame_id
    for instance in recipe["instances"]:
        instance["transform"] = RigidTransform.from_contract(instance["transform"]).then(movement).to_contract()
    return compile_assembly_layout(recipe, plan["components"])


class TrajectoryProfileTest(unittest.TestCase):
    def test_resolves_default_and_named_profiles_from_contract(self) -> None:
        contract = {
            "simion": {
                "default_trajectory_profile_id": "screen",
                "trajectory_profiles": {
                    "screen": {
                        "trajectory_quality": 8,
                        "maximum_step_us": 0.002,
                        "purpose": "screening",
                    },
                    "precision": {
                        "trajectory_quality": 8,
                        "maximum_step_us": 0.00002,
                        "purpose": "precision",
                    },
                },
            },
        }
        self.assertEqual(resolve_trajectory_profile(contract)["profile_id"], "screen")
        selected = resolve_trajectory_profile(contract, "precision")
        self.assertEqual(selected["maximum_step_us"], 0.00002)

    def test_legacy_physical_contract_can_only_inherit_current_detector_policy(self) -> None:
        current_path = PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json"
        current = read_current_physical_model(current_path).document
        legacy = json.loads((Path(__file__).with_name("fixtures") / "mr_physical_model_v1.json").read_bytes())
        del legacy["accelerator"]["detector_return_path"]
        with TemporaryDirectory() as directory:
            path = Path(directory) / "legacy.json"
            path.write_text(json.dumps(legacy), encoding="utf-8")
            with self.assertRaisesRegex(ModelContractError, "detector return"):
                admit_recorded_mr_model(path)
            rebound = admit_recorded_mr_model(
                path,
                inherited_detector_return_path=current["accelerator"]["detector_return_path"],
            )
        self.assertEqual(
            rebound["accelerator"]["detector_return_path"],
            current["accelerator"]["detector_return_path"],
        )

    def test_legacy_geometry_can_inherit_but_not_override_current_supply_policy(self) -> None:
        current_path = PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json"
        current = read_current_physical_model(current_path).document
        limits = {
            key: dict(
                current["mirror"]["theory_requirements"]["voltage_envelope_v"][key][
                    "power_supply_limits_v"
                ]
            )
            for key in ("B", "C", "D", "E")
        }
        legacy = json.loads((Path(__file__).with_name("fixtures") / "mr_physical_model_v1.json").read_bytes())
        for key in limits:
            del legacy["mirror"]["theory_requirements"]["voltage_envelope_v"][key][
                "power_supply_limits_v"
            ]
        with TemporaryDirectory() as directory:
            path = Path(directory) / "legacy.json"
            path.write_text(json.dumps(legacy), encoding="utf-8")
            with self.assertRaisesRegex(ModelContractError, "power-supply limits"):
                admit_recorded_mr_model(path)
            rebound = admit_recorded_mr_model(
                path, inherited_mirror_power_supply_limits_v=limits,
            )
            legacy["mirror"]["theory_requirements"]["voltage_envelope_v"]["B"][
                "power_supply_limits_v"
            ] = {"minimum_inclusive_v": -9000.0, "maximum_inclusive_v": 9000.0}
            path.write_text(json.dumps(legacy), encoding="utf-8")
            with self.assertRaisesRegex(ModelContractError, "disagree"):
                admit_recorded_mr_model(path, inherited_mirror_power_supply_limits_v=limits)
        self.assertEqual(
            rebound["mirror"]["theory_requirements"]["voltage_envelope_v"]["E"][
                "power_supply_limits_v"
            ],
            limits["E"],
        )

    def test_rejects_unknown_or_malformed_profile(self) -> None:
        contract = {
            "simion": {
                "default_trajectory_profile_id": "screen",
                "trajectory_profiles": {
                    "screen": {
                        "trajectory_quality": 8,
                        "maximum_step_us": 0.002,
                        "purpose": "screening",
                    },
                },
            },
        }
        with self.assertRaises(ModelContractError):
            resolve_trajectory_profile(contract, "missing")
        contract["simion"]["trajectory_profiles"]["screen"]["maximum_step_us"] = 0
        with self.assertRaises(ModelContractError):
            resolve_trajectory_profile(contract)


def _contains_polygon(polygon, y, z):
    """Independent ray-crossing test of the frozen physical contour."""
    inside = False
    for a, b in zip(polygon, polygon[1:] + polygon[:1]):
        if (a[1] > z) != (b[1] > z) and y < a[0] + (z - a[1]) * (b[0] - a[0]) / (b[1] - a[1]):
            inside = not inside
    return inside


def _contains_csg(sections, slots, point, triangle=None):
    x, y, z = point
    inside = any(section["x"][0] <= x <= section["x"][1]
                 and _contains_polygon(section["polygon_yz_mm"], y, z) for section in sections)
    cut = any(all(slot[i] <= point[i] <= slot[i + 3] for i in range(3)) for slot in slots)
    return inside and not cut and (triangle is None or not _contains_polygon(triangle, y, z))


class MRTransportPhysicsTests(unittest.TestCase):
    def test_neutral_oa_authority_is_explicit_and_backend_keeps_pa_guards(self) -> None:
        from msplatform.adapters.simion.mr_geometry import resolve_mr_geometry
        contract = read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document
        authority = geometry_authority(contract)
        before = copy.deepcopy(authority)
        physical = {key: authority[key] for key in ("accelerator_requirements", "geometry_profile", "geometry_profile_id")}
        result = resolve_geometry(contract, **physical)
        self.assertEqual(result["schema_version"], 2)
        self.assertIn("accelerator_component_geometry", result)
        self.assertNotIn("accelerator_component_layout", result)
        self.assertEqual(authority, before)
        with self.assertRaises(TypeError):
            resolve_geometry(contract)
        for key, value in (("geometry_profile", {}), ("geometry_profile_id", "")):
            with self.subTest(input=key), self.assertRaises(ValueError):
                resolve_geometry(contract, **{**physical, key: value})
        for key, value in (("span_mm", [1, 1, 1]), ("mesh_mm_per_gu", [0, 1, 1]),
                           ("margin_z_mm", 0), ("exit_z_mm", float("nan"))):
            changed = copy.deepcopy(authority)
            changed["accelerator_requirements"]["local_pa"][key] = value
            with self.subTest(numerical_input=key), self.assertRaises(ValueError):
                resolve_mr_geometry(contract, accelerator_geometry_authority=changed)
        self.assertEqual(authority, before)

    def test_mr_delegates_accelerator_electrode_topology_to_component_owner(self) -> None:
        source = (PROJECT.parents[3] / "src/msplatform/adapters/simion/native_system_geometry.py").read_text(encoding="utf-8")
        self.assertIn("build_analyzer_gem", source)
        self.assertNotIn("render_closed_two_zone_local_pa", source)
        self.assertNotIn("emit_ideal_grid", source)
        self.assertNotIn("emit_open_rectangular_frame", source)
        self.assertNotIn("emit_solid_rectangular_plate", source)

    def test_analyzer_gem_mesh_defaults_follow_contract_without_geometry_changes(self) -> None:
        from msplatform.inputs.mr_physical_model import read_current_physical_model
        contract = read_current_physical_model(PROJECT/"config/mr_physical_model_v2.json").document
        contract["simion"]["component_mesh_mm_per_gu"]["analyzer"] = [2, 2, 2]
        before = geometry_fingerprint(resolve_geometry(contract, **pure_geometry_inputs(contract)))
        contract["simion"]["component_mesh_mm_per_gu"]["analyzer"] = [1, 1, 1]
        gem = build_analyzer_gem(contract, accelerator_geometry_authority=geometry_authority(contract))
        self.assertIn("# local contract_mmgu_x, contract_mmgu_y, contract_mmgu_z = 1, 1, 1", gem)
        self.assertIn("runtime mesh must equal frozen Candidate contract", gem)
        self.assertEqual(before, geometry_fingerprint(resolve_geometry(contract, **pure_geometry_inputs(contract))))

    def test_analyzer_x_slots_keep_cad_faces_at_active_grid_nodes(self) -> None:
        """A 30/4-mm mechanical channel must not render as 32/6 mm at 1 mm/gu."""
        from msplatform.inputs.mr_physical_model import read_current_physical_model
        contract = read_current_physical_model(PROJECT/"config/mr_physical_model_v2.json").document
        gem = build_analyzer_gem(contract, accelerator_geometry_authority=geometry_authority(contract))
        # Official ``notin_inside`` retains grid nodes on the exact CAD faces.
        self.assertIn("notin_inside { box3D(-15,-132,106,15,448,163) }", gem)
        self.assertIn("notin_inside { box3D(-2,-132,-108,2,448,108) }", gem)
        self.assertIn("notin_inside { box3D(-2,0,-97.9962772744,2,385,97.9962772744) }", gem)

    def test_native_shield_sections_are_not_bounding_boxes_and_cross_is_a_union(self) -> None:
        resolved = resolve_geometry(read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document, **pure_geometry_inputs(read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document))
        first, central = resolved["prism_ground_shields"]
        self.assertEqual(first["prism_clearance_polygon_yz_mm"], [[-40, -65], [-70, -95], [-70, -35]])
        self.assertEqual(central["prism_clearance_polygon_yz_mm"], [[0, 0], [-26, -26], [-26, 26]])
        self.assertEqual(len(first["body_sections"]), 1)
        self.assertEqual(len(central["body_sections"]), 1)
        # Native face/sketch + STL sections, away from all numerical boundaries.
        for shield, point, material in (
            (central, (4, 0, 60), False), (central, (4, 0, 10), True),
            (central, (-18, -4, 30), False), (central, (-18, -4, 60), False),
            (central, (0, -4, 30), False), (central, (0, -10, 60), False),
            (central, (0, -3.5, 60), True), (central, (4, -25, 24), False),
            (first, (-18, -34, -65), False), (first, (-18, -34, -85), False),
            (central, (10, -4, 60), True), (first, (10, -34, -85), True),
            (first, (-18, -74, -98), False), (first, (4, -42, -68), True),
        ):
            with self.subTest(point=point, shield=shield["id"]):
                self.assertEqual(_contains_csg(shield["body_sections"], shield["rectangular_slots_mm"], point,
                                               shield["prism_clearance_polygon_yz_mm"]), material)

    def test_all_foil_ends_are_native_whole_bodies_minus_rectangular_slots(self) -> None:
        resolved = resolve_geometry(read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document, **pure_geometry_inputs(read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document))
        for record in resolved["stripe_electrodes"]:
            self.assertEqual(sorted({p[0] for p in record["terminal_polygon_yz_mm"]}), [-2, 0])
            self.assertEqual(max(p[0] for p in record["polygon_yz_mm"]), 390)
        for record_index, z_inside, z_outside in ((0, 90, 66), (2, 50, 46)):
            record = resolved["stripe_electrodes"][record_index]
            sections = [{"x": record["x"], "polygon_yz_mm": record[key]}
                        for key in ("polygon_yz_mm", "terminal_polygon_yz_mm")]
            self.assertTrue(_contains_csg(sections, [resolved["stripe_slot"]], (0, -1, z_inside)))
            self.assertFalse(_contains_csg(sections, [resolved["stripe_slot"]], (0, -1, z_outside)))
        ground = resolved["central_ground_electrodes"]
        cuts = resolved["central_ground_slots"]
        for point, material in (((0, -1, 30), True), ((0, -1, 0), False), ((0, -1, 38), False),
                                ((4, 2, 39), True), ((4, 2, 0), False), ((0, 2, 30), False)):
            with self.subTest(point=point):
                self.assertEqual(_contains_csg(ground, cuts, point), material)

    def test_whole_body_contract_rejects_missing_topology_and_intersection_cross(self) -> None:
        for field in ("body_sections", "cad_body_topology_identity"):
            contract = read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document
            contract["prisms"]["ground_shields"][1].pop(field)
            with self.assertRaises(ModelContractError):
                resolve_geometry(contract, **pure_geometry_inputs(contract))
        contract = read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document
        contract["prisms"]["ground_shields"][1]["cross_aperture"]["boolean_operation"] = "intersection"
        with self.assertRaises(ModelContractError):
            resolve_geometry(contract, **pure_geometry_inputs(contract))

    def test_reviewed_geometry_inherits_stable_topology_and_observation_authority(self) -> None:
        authority = read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document
        reviewed = copy.deepcopy(authority)
        mapping = reviewed["dual_stripe"]["theory_profile"]["path_length_mapping"]
        mapping.pop("derivation")
        mapping.pop("shared_bias_physical_instances")
        mapping["profile_width_to_total_S_multiplier"] = 1.0
        reviewed_injection = reviewed["prism_transport"]["two_prism_injection_l0"]
        reviewed_injection.pop("low_field_reference_section")
        reviewed_injection.pop("low_field_angle_and_positive_mirror_turn_authority")
        expected = geometry_fingerprint(resolve_geometry(authority, **pure_geometry_inputs(authority)))
        inherited = resolve_geometry(
            reviewed, inherited_dual_stripe_topology_contract=authority,
        **pure_geometry_inputs(reviewed))
        self.assertEqual(geometry_fingerprint(inherited), expected)
        self.assertEqual(len(inherited["stripe_electrodes"]), 4)
        self.assertEqual(
            inherited["two_prism_low_field_reference_section"],
            resolve_geometry(authority, **pure_geometry_inputs(authority))["two_prism_low_field_reference_section"],
        )
        with patch("msplatform.adapters.simion.native_system_geometry.resolve_geometry",
                   side_effect=AssertionError("already resolved geometry must not be compiled again")):
            origins = resolve_static_iob_origins(reviewed, resolved_geometry=inherited)
        detector_box = inherited["detector"]["box"]
        detector_span = reviewed["simion"]["detector_pa_span_mm"]
        self.assertEqual(origins["detector"], tuple(
            (detector_box[i] + detector_box[i + 3] - detector_span[i]) / 2 for i in range(3)))
        self.assertEqual(set(origins), {"analyzer", "detector"})
        incompatible = copy.deepcopy(reviewed)
        incompatible["dual_stripe"]["theory_profile"]["path_length_mapping"][
            "profile_width_to_total_S_multiplier"
        ] = 1.5
        with self.assertRaisesRegex(ModelContractError, "unknown legacy"):
            resolve_geometry(
                incompatible, inherited_dual_stripe_topology_contract=authority,
            **pure_geometry_inputs(incompatible))
        conflicting = copy.deepcopy(authority)
        conflicting["dual_stripe"]["physical_electrode_count"] = 6
        with self.assertRaises(ModelContractError):
            resolve_geometry(
                reviewed, inherited_dual_stripe_topology_contract=conflicting,
            **pure_geometry_inputs(reviewed))
        conflicting_observation = copy.deepcopy(reviewed)
        conflicting_observation["prism_transport"]["two_prism_injection_l0"][
            "low_field_reference_section"
        ] = {"status": "stale"}
        with self.assertRaisesRegex(ModelContractError, "conflicts with inherited"):
            resolve_geometry(
                conflicting_observation,
                inherited_dual_stripe_topology_contract=authority,
            **pure_geometry_inputs(conflicting_observation))
        contract = read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document
        contract["dual_stripe"]["central_ground_profile"].pop("terminal_profile")
        with self.assertRaises(ModelContractError):
            resolve_geometry(contract, **pure_geometry_inputs(contract))

    def test_provider_local_accelerator_pose_uses_frozen_oa_mr_parent(self) -> None:
        from msplatform.components.orthogonal_accelerator.assembly_interface import resolve_assembly_interface
        from tests.components.multi_reflection_tof.analysis import test_mr_provider_trial_transport

        historical, composition_plan, contract = test_mr_provider_trial_transport._plans()
        oa_authority = geometry_authority(contract)
        source_design = {"contract": contract, "accelerator_requirements": oa_authority["accelerator_requirements"],
                         "geometry_profile": oa_authority["geometry_profile"]}
        campaign = PROJECT.parent / "orthogonal_accelerator/config/two_zone_component_focus_campaign.json"
        provider_plan = derive_oa_provider_plan(campaign, geometry_profile=oa_authority["geometry_profile"],
                                               mesh_mm_per_gu=[0.25, 0.25, 0.1])

        def origin_for(plan):
            return resolve_accelerator_iob_origin(
                contract, provider_plan, plan, accelerator_geometry_authority=oa_authority,
                mr_source_design=source_design)

        frozen = json.dumps(composition_plan, sort_keys=True)
        self.assertEqual(composition_plan["schema_version"], 9)
        direct = resolve_oa_mr_direct_pose(provider_plan, composition_plan)
        self.assertEqual(composition_plan["components"][direct["oa_instance_id"]]["schema_version"], 5)
        with patch("msplatform.applications.oa_mr_geometry.resolve_oa_assembly_interface",
                   wraps=resolve_assembly_interface) as publisher:
            origin = origin_for(composition_plan)
        self.assertEqual(publisher.call_args.kwargs["schema_version"], 5)
        self.assertEqual(origin, (0.0, -72.25, -6.0))
        resolved = resolve_geometry(contract, **pure_geometry_inputs(contract))
        prism2 = next(item for item in resolved["prism_ground_shields"] if item["station"] == "central_ground_left")
        self.assertGreaterEqual(min(point[0] for point in prism2["outer_polygon_yz_mm"]) - (-55.0 + 17.0),
                                contract["accelerator"]["minimum_clearance_to_central_prism_ground_shield_y_mm"])

        with self.assertRaisesRegex(ValueError, "version 9"):
            resolve_oa_mr_direct_pose(provider_plan, historical)
        for rejected_version in (3, 999):
            broken = copy.deepcopy(composition_plan)
            broken["components"][direct["oa_instance_id"]]["schema_version"] = rejected_version
            with self.subTest(rejected_version=rejected_version), self.assertRaisesRegex(ValueError, "schema_version"):
                resolve_oa_mr_direct_pose(provider_plan, broken)
        with self.assertRaisesRegex(ModelContractError, "requires explicit provider source"):
            resolve_accelerator_iob_origin(contract, provider_plan, composition_plan,
                                           accelerator_geometry_authority=oa_authority)
        for mutation in ("missing", "changed"):
            bad = copy.deepcopy(composition_plan)
            groups = bad["components"][direct["mr_instance_id"]]["component_electrodes"]
            if mutation == "missing":
                groups.pop()
            else:
                groups[0]["electrode_group_id"] = "different_physical_group"
            bad = compile_assembly_layout(bad["composition"], bad["components"])
            with self.subTest(mutation=mutation), self.assertRaisesRegex(
                    ModelContractError, "interfaces differ"):
                origin_for(bad)
        self.assertEqual(direct["oa_translation_mm"], (0., -55., -6.))
        self.assertEqual(direct["exit_project_mm"], (0., -55., 0.))
        legacy = copy.deepcopy(composition_plan)
        legacy_oa = legacy["components"][direct["oa_instance_id"]]
        legacy_oa["local_frame_id"] = "accelerator_centered_transverse_local_z_mm"
        shift = provider_plan["numerical_domain"]["local_exit_z_mm"]
        for port in legacy_oa["ports"].values():
            port["center_mm"][2] += shift
        for instance in legacy["composition"]["instances"]:
            if instance["instance_id"] == direct["oa_instance_id"]:
                transform = instance["transform"]
                transform["from_frame_id"] = legacy_oa["local_frame_id"]
                transform["translation_mm"] = [transform["translation_mm"][i]-transform["rotation"][i][2]*shift
                                               for i in range(3)]
        legacy = compile_assembly_layout(legacy["composition"], legacy["components"])
        legacy_bytes = json.dumps(legacy, sort_keys=True)
        with patch("msplatform.adapters.simion.two_zone_electrodes.render_closed_two_zone_local_pa",
                   side_effect=AssertionError("IOB pose query must not render a discarded GEM")):
            self.assertEqual(origin_for(legacy), origin)
        self.assertEqual(json.dumps(legacy, sort_keys=True), legacy_bytes)
        unknown = copy.deepcopy(legacy)
        unknown["components"][direct["oa_instance_id"]]["local_frame_id"] = "unknown_oa_frame"
        for instance in unknown["composition"]["instances"]:
            if instance["instance_id"] == direct["oa_instance_id"]:
                instance["transform"]["from_frame_id"] = "unknown_oa_frame"
        unknown = compile_assembly_layout(unknown["composition"], unknown["components"])
        with self.assertRaisesRegex(ModelContractError, "unsupported OA component coordinate frame"):
            resolve_oa_mr_direct_pose(provider_plan, unknown)
        for rotation in (((1, 0, 0), (0, 1, 0), (0, 0, 1)),
                         ((0, -1, 0), (1, 0, 0), (0, 0, 1)),
                         ((math.cos(.37), -math.sin(.37), 0), (math.sin(.37), math.cos(.37), 0), (0, 0, 1))):
            with self.subTest(rotation=rotation):
                moved = reframe_oa_mr_plan(composition_plan, rotation)
                before = json.dumps(moved, sort_keys=True)
                moved_direct = resolve_oa_mr_direct_pose(provider_plan, moved)
                actual = origin_for(moved)
                if rotation[0][0] in (0, 1):
                    self.assertEqual(actual, origin)
                    self.assertEqual(moved_direct["exit_project_mm"], direct["exit_project_mm"])
                else:
                    for a, b in zip(actual, origin, strict=True):
                        self.assertTrue(math.isclose(a, b, rel_tol=0, abs_tol=1e-12))
                self.assertEqual(json.dumps(moved, sort_keys=True), before)
        self.assertEqual(json.dumps(composition_plan, sort_keys=True), frozen)

        rotated_recipe = copy.deepcopy(composition_plan["composition"])
        rotated_recipe["instances"][0]["transform"]["rotation"] = [[-1, 0, 0], [0, -1, 0], [0, 0, 1]]
        rotated = compile_assembly_layout(rotated_recipe, composition_plan["components"])
        with self.assertRaisesRegex(ModelContractError, "identity relative rotation"):
            origin_for(rotated)

        drifted_exit = copy.deepcopy(composition_plan)
        drifted_exit["components"]["oa_two_zone"]["ports"]["axial_exit"]["cross_section"]["width_mm"] += 1
        drifted_exit = compile_assembly_layout(drifted_exit["composition"], drifted_exit["components"])
        with self.assertRaisesRegex(ModelContractError, "interfaces differ"):
            origin_for(drifted_exit)



    def test_cad_pose_contract_round_trips_and_places_mechanical_midplane_at_x_zero(self) -> None:
        contract = load_cad_pose_contract(PROJECT / "config" / "cad_to_theory_frame.json")
        # This is a top-level CAD point: its Y coordinate is the mirror
        # reflection axis and its Z=86 mm transverse centre maps to x=0.
        point = (-281.25, -64.416726, 86.0)
        mapped = source_to_project(point, contract)
        self.assertEqual(mapped, (0.0, -123.25, -64.416726))
        self.assertEqual(project_to_source(mapped, contract), point)



    def test_candidate_places_two_zone_focus_at_central_plane(self) -> None:
        contract = read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document
        energy = derive_operating_energy_envelope(contract)
        focus = derive_two_zone_focus(contract)
        placement = derive_two_zone_placement(contract)
        self.assertGreater(focus.focus_after_exit_mm, 0.0)
        self.assertAlmostEqual(placement.exit_grid_z_mm - focus.focus_after_exit_mm, placement.focus_z_mm)
        self.assertEqual(contract["accelerator"]["focus_project_position_mm"], [0.0, None, 0.0])
        self.assertAlmostEqual(placement.focus_y_mm, -50.0)
        shifted = copy.deepcopy(contract)
        shifted["accelerator"]["focus_y_anchor"]["project_y_mm"] = -51.0
        self.assertAlmostEqual(derive_two_zone_placement(shifted).focus_y_mm, -51.0)
        too_close = copy.deepcopy(contract)
        too_close["accelerator"]["focus_y_anchor"]["project_y_mm"] = -49.0
        with self.assertRaisesRegex(ModelContractError, "clearance"):
            resolve_geometry(too_close, **pure_geometry_inputs(too_close))
        self.assertGreater(placement.repeller_z_mm, placement.grid_1_z_mm)
        self.assertGreater(placement.grid_1_z_mm, placement.exit_grid_z_mm)
        self.assertEqual(energy.net_gain_center_minimum_v, 3500.0)
        self.assertEqual(energy.net_gain_center_maximum_v, 4500.0)
        self.assertEqual(energy.selected_net_gain_center_v, 4000.0)
        self.assertEqual(energy.mirror_energy_nodes_v, (3900.0, 4000.0, 4100.0))
        self.assertEqual(energy.mirror_b_through_d_maximum_v, 3900.0)
        self.assertEqual(energy.post_acceleration_total_energy_reference_v, 4005.0)
        self.assertEqual(focus.energy_per_charge_v, energy.net_gain_reference_center_v)
        lower, upper = derive_mirror_voltage_bounds(contract)
        self.assertEqual(lower[:3], (-10000.0, -5000.0, -5000.0))
        self.assertEqual(upper, (3900.0, 3900.0, 3900.0, 10000.0))
        self.assertGreater(lower[-1], 4100.0)

    def test_selected_operating_energy_rederives_local_nodes_without_moving_search_bounds(self) -> None:
        contract = read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document
        energy = derive_operating_energy_envelope(contract, selected_center_v=4200.0)
        self.assertEqual(energy.net_gain_reference_center_v, 4000.0)
        self.assertEqual(energy.selected_net_gain_center_v, 4200.0)
        self.assertEqual((energy.net_gain_center_minimum_v, energy.net_gain_center_maximum_v), (3500.0, 4500.0))
        self.assertEqual(energy.mirror_energy_nodes_v, (4100.0, 4200.0, 4300.0))
        _lower, upper = derive_mirror_voltage_bounds(contract, selected_center_v=4200.0)
        self.assertEqual(upper[:3], (4100.0, 4100.0, 4100.0))
        with self.assertRaisesRegex(ModelContractError, "outside the declared search range"):
            derive_operating_energy_envelope(contract, selected_center_v=4500.1)

    def test_operating_energy_changes_rederive_mirror_nodes_and_voltage_cap(self) -> None:
        contract = read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document
        contract["accelerator_energy_contract"]["net_gain_reference_center_per_charge_v"] = 4200.0
        contract["nominal"]["energy_per_charge_v"] = 4200.0
        energy = derive_operating_energy_envelope(contract)
        self.assertEqual(energy.mirror_energy_nodes_v, (4100.0, 4200.0, 4300.0))
        _lower, upper = derive_mirror_voltage_bounds(contract)
        self.assertEqual(upper[:3], (4100.0, 4100.0, 4100.0))

    def test_mirror_voltage_cap_rejects_independent_numeric_duplicate(self) -> None:
        contract = read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document
        contract["mirror"]["theory_requirements"]["voltage_envelope_v"]["D"][
            "maximum_inclusive_v"
        ] = 3900.0
        with self.assertRaisesRegex(ModelContractError, "B--D maxima"):
            derive_mirror_voltage_bounds(contract)

    def test_mirror_voltage_bounds_intersect_per_electrode_supply_limits(self) -> None:
        contract = read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document
        envelope = contract["mirror"]["theory_requirements"]["voltage_envelope_v"]
        envelope["C"]["power_supply_limits_v"]["maximum_inclusive_v"] = 3000.0
        lower, upper = derive_mirror_voltage_bounds(contract)
        self.assertEqual(lower, (-10000.0, -5000.0, -5000.0, math.nextafter(4100.0, math.inf)))
        self.assertEqual(upper, (3900.0, 3000.0, 3900.0, 10000.0))

        envelope["D"]["power_supply_limits_v"]["minimum_inclusive_v"] = 4000.0
        with self.assertRaisesRegex(ModelContractError, "resolved mirror voltage envelope is empty"):
            derive_mirror_voltage_bounds(contract)

    def test_separate_detector_return_topology_is_required_and_resolved(self) -> None:
        contract = read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document
        for field, value in (
            ("detector_half_space", "negative_project_z"),
            ("detector_surface_normal", "-z"),
            ("required_hit_direction", "z_positive"),
            ("accelerator_reentry_after_safe_exit", "allowed"),
        ):
            with self.subTest(field=field):
                changed = json.loads(json.dumps(contract))
                changed["accelerator"]["detector_return_path"][field] = value
                with TemporaryDirectory() as directory:
                    path = Path(directory) / "contract.json"
                    path.write_text(json.dumps(changed), encoding="utf-8")
                    with self.assertRaisesRegex(ModelContractError, "detector return"):
                        read_current_physical_model(path).document

    def test_shared_shielded_accelerator_topology_keeps_exit_contact_and_repeller_gaps(self) -> None:
        contract = read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document
        placement = derive_two_zone_placement(contract)
        accelerator = contract["accelerator"]
        enclosure = derive_shielded_rectangular_enclosure(
            electrode_outer_width_x_mm=float(accelerator["electrode_outer_width_x_mm"]),
            electrode_outer_height_y_mm=float(accelerator["electrode_outer_height_y_mm"]),
            guard_outer_width_x_mm=float(accelerator["grounded_guard_outer_width_x_mm"]),
            guard_outer_height_y_mm=float(accelerator["grounded_guard_outer_height_y_mm"]),
            guard_wall_thickness_mm=float(accelerator["grounded_guard_wall_thickness_mm"]),
            lateral_clearance_mm=float(accelerator["repeller_to_guard_clearance_mm"]),
            repeller_z_mm=placement.repeller_z_mm,
            repeller_thickness_z_mm=float(accelerator["repeller_thickness_z_mm"]),
            rear_gap_mm=float(accelerator["repeller_to_rear_cap_gap_mm"]),
        )
        self.assertAlmostEqual(enclosure.guard_inner_half_x_mm, 22.0)
        self.assertAlmostEqual(enclosure.guard_inner_half_y_mm, 20.0)
        self.assertAlmostEqual(enclosure.guard_inner_half_x_mm - enclosure.electrode_half_x_mm, 2.0)
        self.assertAlmostEqual(enclosure.guard_inner_half_y_mm - enclosure.electrode_half_y_mm, 2.0)
        self.assertAlmostEqual(
            enclosure.rear_cap_inner_z_mm - (placement.repeller_z_mm + float(accelerator["repeller_thickness_z_mm"])),
            float(accelerator["repeller_to_rear_cap_gap_mm"]),
        )

    def test_mirror_analytic_boundaries_are_derived_from_mechanical_parameters(self) -> None:
        contract = read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document
        boundaries = derive_mirror_boundaries(contract["mirror"])
        self.assertEqual(boundaries["active_start_z_mm"], [107.0, 167.0, 229.0, 261.0, 291.0])
        self.assertEqual(boundaries["active_end_z_mm"], [162.0, 224.0, 256.0, 286.0, 320.0])
        self.assertEqual(boundaries["analytic_transition_z_mm"], [0.0, 164.5, 226.5, 258.5, 288.5])
        self.assertEqual(boundaries["physical_E_active_end_z_mm"], 320.0)
        self.assertEqual(boundaries["terminal_electrode_plane_z_mm"], 320.0)
        self.assertEqual(boundaries["E_midpoint_z_mm"], 305.5)

    def test_gem_has_five_mirrored_electrodes_and_two_stripe_voltage_pairs(self) -> None:
        gem = build_simion_gem(read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document)
        for electrode_id in range(1, 15):
            self.assertIn(f"e({electrode_id})", gem)
        self.assertIn("surface=none", gem)

    def test_rejects_any_mirror_beam_slot_other_than_30_mm(self) -> None:
        contract = read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document
        contract["mirror"]["beam_slot_width_mm"] = 31.0
        with self.assertRaises(ModelContractError):
            build_simion_gem(contract)

    def test_rejects_any_ion_foil_beam_slot_other_than_4_mm(self) -> None:
        contract = read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document
        contract["dual_stripe"]["beam_slot_width_mm"] = 5.0
        with self.assertRaises(ModelContractError):
            build_simion_gem(contract)

    def test_resolved_geometry_rejects_a_through_or_missing_ion_foil_slot_bridge(self) -> None:
        contract = read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document
        contract["dual_stripe"]["beam_slot_y_bridges_mm"]["from_min_y_mm"] = 0.0
        with self.assertRaises(ModelContractError):
            resolve_geometry(contract, **pure_geometry_inputs(contract))

    def test_dual_stripe_l0_has_independent_responses_and_positive_widths(self) -> None:
        result = analyze_dual_stripe_l0(
            read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document,
            (-40.0, 60.0),
        **pure_geometry_inputs(read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document))
        self.assertNotEqual(result["response_matrix_determinant"], 0.0)
        self.assertTrue(math.isfinite(result["response_matrix_condition_number_2"]))
        self.assertGreater(result["physical_width_bounds_mm"]["set_1"][0], 0.0)
        self.assertGreater(result["physical_width_bounds_mm"]["set_2"][0], 0.0)
        self.assertEqual(result["theory_cad_component_mapping"]["high_order_width_response"], "set_1")
        self.assertEqual(result["theory_cad_component_mapping"]["linear_width_response"], "set_2")
        self.assertLess(result["theory_cad_component_mapping"]["linear_width_fit"]["maximum_residual_mm"], 0.002)

    def test_mirror_l0_uses_theory_owned_axis_potential_and_reports_three_points(self) -> None:
        design = MirrorL0Design(
            transverse_half_gap_mm=62.5,
            transition_z_mm=(0.0, 280.405553, 343.405553, 376.405553, 407.405553),
            electrode_voltages_v=(0.0, -600.0, 1200.0, 3000.0, 5200.0),
        )
        # Finite-distance analytic step tails are small but nonzero at z=0.
        self.assertLess(abs(axial_potential_v(0.0, design)), 0.1)
        report = three_point_report(design, (3900.0, 4000.0, 4100.0))
        self.assertEqual(report["energies_v"], [3900.0, 4000.0, 4100.0])
        self.assertEqual(len(report["turning_points_mm"]), 3)
        self.assertEqual(len(report["effective_axial_widths_mm"]), 3)
        self.assertTrue(all(value > 0.0 for value in report["turning_points_mm"]))

    def test_mirror_axis_gradient_matches_the_existing_symmetric_potential(self) -> None:
        design = MirrorL0Design(
            transverse_half_gap_mm=15.0,
            transition_z_mm=(0.0, 164.5, 226.5, 258.5, 288.5),
            electrode_voltages_v=(0.0, -500.0, 2000.0, 3500.0, 7000.0),
            terminal_electrode_plane_z_mm=320.0,
            terminal_electrode_voltage_v=7000.0,
        )
        step_mm = 1.0e-4
        for z_mm in (20.0, 164.5, 250.0, 319.0):
            with self.subTest(z_mm=z_mm):
                finite_difference = (
                    axial_potential_v(z_mm + step_mm, design)
                    - axial_potential_v(z_mm - step_mm, design)
                ) / (2.0 * step_mm)
                gradient = axial_potential_gradient_v_per_mm(z_mm, design)
                self.assertAlmostEqual(gradient, finite_difference, places=6)
                self.assertAlmostEqual(
                    axial_potential_gradient_v_per_mm(-z_mm, design), -gradient, places=12,
                )
        # axial_potential_v mirrors a one-sided expression through abs(z).
        # Its exact-plane convention is symmetric zero even though the tiny
        # finite-distance mirror tail has opposite one-sided derivatives.
        self.assertEqual(axial_potential_gradient_v_per_mm(0.0, design), 0.0)
        self.assertAlmostEqual(
            axial_potential_gradient_v_per_mm(-1.0e-8, design),
            -axial_potential_gradient_v_per_mm(1.0e-8, design),
            places=12,
        )
        self.assertLess(axial_potential_gradient_v_per_mm(164.5, design), 0.0)

    def test_mirror_effective_width_is_derived_from_period_not_terminal_spacing(self) -> None:
        self.assertAlmostEqual(effective_axial_width_mm(4000.0, 641.0 / 4000.0 ** 0.5), 641.0)
        with self.assertRaises(ModelContractError):
            effective_axial_width_mm(4000.0, 0.0)

    def test_mirror_l0_evaluates_three_local_period_slopes_not_two_period_differences(self) -> None:
        design = MirrorL0Design(
            transverse_half_gap_mm=15.0,
            transition_z_mm=(0.0, 167.0, 229.0, 261.0, 291.0),
            electrode_voltages_v=(0.0, -500.0, 2000.0, 3500.0, 7000.0),
            terminal_electrode_plane_z_mm=320.0,
            terminal_electrode_voltage_v=7000.0,
        )
        slopes = three_point_normalized_period_slopes_per_v(design, (3900.0, 4000.0, 4100.0), 1.0)
        self.assertEqual(len(slopes), 3)
        self.assertTrue(all(math.isfinite(value) for value in slopes))
        self.assertAlmostEqual(slopes[1], normalized_period_slope_per_v(design, 4000.0, 1.0))
        with self.assertRaises(ModelContractError):
            normalized_period_slope_per_v(design, 4000.0, 0.0)

    def test_mirror_l0_resolution_budget_derives_100k_full_allocation_slope_gate(self) -> None:
        contract = read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document
        requirements = contract["mirror"]["theory_requirements"]
        budget = requirements["l0_acceptance_budget"]
        tolerance = derive_mirror_l0_slope_tolerance_per_v(
            budget["minimum_mass_resolution"],
            budget["mirror_time_width_fraction"],
            derive_operating_energy_envelope(contract).mirror_energy_nodes_v,
        )
        self.assertAlmostEqual(tolerance, 5e-8)
        with self.assertRaises(ModelContractError):
            derive_mirror_l0_slope_tolerance_per_v(50_000, 1.0, (3900.0, 4000.0, 4200.0))

    def test_real_3d_l1_screen_reuses_frozen_l0_grid_and_l1_probes(self) -> None:
        contract = read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document
        requirements = contract["mirror"]["theory_requirements"]
        profile = requirements["real_3d_l1_screen_profile"]
        self.assertEqual(
            profile["field_response_grid_spacing_source"],
            "mirror.theory_requirements.real_3d_l0_voltage_family_profile.response_grid_spacing_mm",
        )
        self.assertEqual(
            profile["probe_amplitudes_source"],
            "mirror.theory_requirements.l1_screen_profile position_probe_mm, angle_probe_rad and probe_convergence_scale_factors",
        )
        self.assertEqual(profile["launch_directions_project_z"], [-1, 1])
        self.assertEqual(profile["screen_trajectory_profile_id"], "center_screening")
        self.assertEqual(profile["native_validation_trajectory_profile_id"], "center_precision")
        self.assertEqual(profile["fixed_grid_l1_trajectory_profile_id"], "center_refined")
        l0_profile = requirements["real_3d_l0_voltage_family_profile"]
        self.assertEqual(l0_profile["axis_basis_schema_version"], 2)
        self.assertEqual(
            l0_profile["axis_period_authority"], "integrated_piecewise_linear_sampled_Ez",
        )
        self.assertEqual(
            profile["axis_period_authority_source"],
            "mirror.theory_requirements.real_3d_l0_voltage_family_profile.axis_period_authority",
        )
        self.assertEqual(profile["maximum_axis_potential_node_mismatch_v"], 1e-8)
        self.assertEqual(profile["maximum_axis_field_node_mismatch_v_per_mm"], 1e-8)
        self.assertIsNone(profile["peak_field_acceptance_threshold_v_per_mm"])

    def test_mirror_gamma_uses_physical_angle_tolerance_not_probe_convergence(self) -> None:
        contract = read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document
        profile = contract["mirror"]["theory_requirements"]["l1_screen_profile"]
        self.assertEqual(profile["maximum_gamma_target_residual_degrees"], 0.01)
        self.assertEqual(profile["maximum_adjacent_gamma_change_degrees"], 0.001)

    def test_mirror_l0_does_not_add_an_unsupported_grounded_outer_transition(self) -> None:
        design = MirrorL0Design(
            transverse_half_gap_mm=15.0,
            transition_z_mm=(0.0, 167.0, 229.0, 261.0, 291.0),
            electrode_voltages_v=(0.0, -500.0, 2000.0, 3500.0, 7000.0),
        )
        self.assertGreater(axial_potential_v(300.0, design), 1000.0)
        self.assertGreater(axial_potential_v(600.0, design), 6500.0)

    def test_mirror_l0_terminal_electrode_image_uses_e_voltage_not_ground(self) -> None:
        design = MirrorL0Design(
            transverse_half_gap_mm=15.0,
            transition_z_mm=(0.0, 164.5, 226.5, 258.5, 288.5),
            electrode_voltages_v=(0.0, -500.0, 2000.0, 3500.0, 7000.0),
            terminal_electrode_plane_z_mm=320.0,
            terminal_electrode_voltage_v=7000.0,
        )
        self.assertAlmostEqual(axial_potential_v(320.0, design), 7000.0, places=9)

    def test_mirror_l0_voltage_search_never_changes_fixed_geometry(self) -> None:
        transitions = (0.0, 250.0, 300.0, 350.0, 400.0)
        result = optimize_fixed_geometry_voltages(
            62.5, transitions, (-500.0, 1000.0, 2500.0, 6000.0),
            (-2500.0, 1.0, 10.0, 4101.0), (-1.0, 5000.0, 8000.0, 12000.0), 1.0, 1e-3,
            energies_v=(3900.0, 4000.0, 4100.0),
        )
        self.assertTrue(result["geometry_fixed"])
        self.assertEqual(result["transition_z_mm"], list(transitions))
        self.assertIn(result["status"], {
            "l0_voltage_family_member_not_l1_validated",
            "l0_voltage_family_search_residual_above_tolerance",
        })
        self.assertGreater(result["terminal_e_voltage_v"], 4100.0)

    def test_mirror_l0_fixed_e_slice_keeps_the_continuation_coordinate_fixed(self) -> None:
        result = optimize_fixed_geometry_voltages(
            15.0,
            (0.0, 164.5, 226.5, 258.5, 288.5),
            (-4000.0, 4000.0, 6000.0, 8000.0),
            (-10000.0, -10000.0, -10000.0, 4100.001),
            (10000.0, 10000.0, 10000.0, 10000.0),
            1.0,
            1e-8,
            (3900.0, 4000.0, 4100.0),
            fixed_terminal_e_voltage_v=8000.0,
        )
        self.assertEqual(result["fixed_terminal_e_voltage_v"], 8000.0)
        self.assertEqual(result["terminal_e_voltage_v"], 8000.0)
        self.assertEqual(result["electrode_voltages_v"][-1], 8000.0)

    def test_parallel_l0_restarts_preserve_full_envelope_and_every_receipt(self) -> None:
        result = parallel_global_l0_family_search(
            15.0, (0.0, 164.5, 226.5, 258.5, 288.5),
            (-10_000.0, -10_000.0, -10_000.0, 4100.001),
            (10_000.0, 10_000.0, 10_000.0, 10_000.0),
            1.0, 1e-7, (3900.0, 4000.0, 4100.0),
            7, 1, 1, 1, 1, 1e-7, 320.0, 20,
        )
        search = result["parallel_restart_search"]
        self.assertEqual(search["actual_workers"], 1)
        self.assertEqual(search["restart_count"], 1)
        self.assertEqual(len(result["restart_receipts"]), 1)
        self.assertEqual(result["restart_receipts"][0]["transition_z_mm"], [0.0, 164.5, 226.5, 258.5, 288.5])
        json.dumps(result)

    def test_mirror_l0_requires_the_shared_outer_e_cover_voltage_to_retain_all_energy_points(self) -> None:
        with self.assertRaises(ModelContractError):
            optimize_fixed_geometry_voltages(
                15.0, (0.0, 164.5, 226.5, 258.5, 288.5),
                (-4000.0, 4000.0, 6000.0, 8000.0),
                (-20000.0, 1.0, 2.0, 4000.0), (-1.0, 30000.0, 40000.0, 50000.0), 1.0, 1e-3,
                energies_v=(3900.0, 4000.0, 4100.0),
            )

    def test_mirror_l0_does_not_assume_turning_must_occur_in_e_electrode(self) -> None:
        result = optimize_fixed_geometry_voltages(
            15.0, (0.0, 164.5, 226.5, 258.5, 288.5),
            (-4000.0, 4000.0, 6000.0, 8000.0),
            (-20000.0, 1.0, 2.0, 4101.0), (-1.0, 30000.0, 40000.0, 50000.0), 1.0, 1e-3,
            energies_v=(3900.0, 4000.0, 4100.0),
        )
        self.assertIn(result["status"], {
            "l0_voltage_family_member_not_l1_validated",
            "l0_voltage_family_search_residual_above_tolerance",
        })
        self.assertLess(result["three_point"]["turning_points_mm"][1], 291.0)

    def test_l1_scientific_model_has_one_component_owner_and_keeps_probe_guards(self):
        import importlib.util
        from msplatform.components.multi_reflection_tof import mirror_l1
        from msplatform.components.multi_reflection_tof import mirror_exact_k as exact_k
        from msplatform.components.multi_reflection_tof import mirror_family_selection as hardware
        self.assertIsNone(importlib.util.find_spec("msplatform.workflows"))
        self.assertIs(exact_k.map_at_energy, mirror_l1.map_at_energy)
        self.assertIs(exact_k.refine_l0_gamma_intersection, mirror_l1.refine_l0_gamma_intersection)
        self.assertIs(hardware.continue_fixed_e_l0_family_to_gamma, mirror_l1.continue_fixed_e_l0_family_to_gamma)
        design = MirrorL0Design(62.5, (0., 167., 229., 261., 291.),
            (0., -822.195161609036, 5462.4465311482, 1264.21580522642, 6994.22600471638))
        for position_probe, angle_probe in ((0., 1e-5), (1e-3, 0.), (float("nan"), 1e-5)):
            with self.subTest(position_probe=position_probe, angle_probe=angle_probe), \
                    self.assertRaisesRegex(ModelContractError, "finite and positive"):
                mirror_l1.phase_averaged_transverse_time_aberration(4000., design, position_probe, angle_probe)

    def test_l1_uses_same_direction_sections_and_does_not_fake_gamma_90(self) -> None:
        design = MirrorL0Design(
            transverse_half_gap_mm=62.5,
            transition_z_mm=(0.0, 167.0, 229.0, 261.0, 291.0),
            electrode_voltages_v=(0.0, -822.195161609036, 5462.4465311482, 1264.21580522642, 6994.22600471638),
        )
        mapping = map_at_energy(4000.0, design)
        self.assertAlmostEqual(mapping.determinant, 1.0, places=5)
        self.assertAlmostEqual(mapping.reversibility_difference, 0.0, places=5)
        self.assertFalse(mapping.stable)
        self.assertIsNone(mapping.gamma_degrees)

    def test_l1_screen_only_reports_a_supplied_l0_family_member(self) -> None:
        design = MirrorL0Design(
            transverse_half_gap_mm=62.5,
            transition_z_mm=(0.0, 167.0, 229.0, 261.0, 291.0),
            electrode_voltages_v=(0.0, -822.195161609036, 5462.4465311482, 1264.21580522642, 6994.22600471638),
        )
        result = screen_l1_fixed_geometry(design, (3900.0, 4000.0, 4100.0), 1e-3, 1e-5)
        self.assertEqual(result["electrode_voltages_v"], list(design.electrode_voltages_v))
        self.assertEqual(set(result["maps_by_energy_v"]), {"3900.0", "4000.0", "4100.0"})
        self.assertEqual(result["status"], "l1_screened_unstable")
        self.assertEqual(
            result["phase_averaged_time_aberration_by_energy_v"]["4000.0"]["status"],
            "undefined_unstable_map",
        )

    def test_l1_family_screen_preserves_l0_restart_identity(self) -> None:
        l0_member = {
            "status": "l0_voltage_family_member_not_l1_validated",
            "transverse_half_gap_mm": 15.0,
            "transition_z_mm": [0.0, 164.5, 226.5, 258.5, 288.5],
            "electrode_voltages_v": [0.0, -4666.58728861209, 3854.45058996759, 5570.63144691448, 6011.62494130469],
            "terminal_electrode_plane_z_mm": 320.0,
            "normalized_period_slopes_per_v": [-9.6e-11, 6.0e-11, 2.9e-11],
        }
        result = screen_l1_family(
            {"restart_receipts": [l0_member]}, (3900.0, 4000.0, 4100.0), 1e-3, 1e-5, 1,
            map_jobs=map_l1_family_jobs,
        )
        self.assertEqual(result["l0_accepted_count"], 1)
        self.assertEqual(result["l1_stable_count"], 1)
        self.assertEqual(result["family_screens"][0]["l0_restart_index"], 0)
        self.assertEqual(result["provisional_selected_l0_restart_index"], 0)

    def test_l1_gamma_selection_refines_the_l0_family_intersection(self) -> None:
        transitions = (0.0, 164.5, 226.5, 258.5, 288.5)
        lower = MirrorL0Design(
            15.0, transitions,
            (0.0, -5023.59942586938, 3843.7443008434875, 5451.07760326715, 7389.047368771202),
            320.0, 7389.047368771202,
        )
        upper = MirrorL0Design(
            15.0, transitions,
            (0.0, -5085.381874617298, 3842.6593145704064, 5432.991152491298, 7602.996831370076),
            320.0, 7602.996831370076,
        )
        result = continue_fixed_e_l0_family_to_gamma(
            lower, upper,
            (-10_000.0, -10_000.0, -10_000.0, math.nextafter(4100.0, math.inf)),
            (10_000.0, 10_000.0, 10_000.0, 10_000.0),
            (3900.0, 4000.0, 4100.0), 90.0, 1.0, 1e-7,
            0.004, 4e-5, 3, 0.001, 0.001, 60, 500,
        )
        self.assertLessEqual(abs(result["gamma_residual_degrees"]), 0.001)
        self.assertLessEqual(
            max(abs(value) for value in result["l0_receipt"]["normalized_period_slopes_per_v"]),
            1e-7,
        )
        self.assertGreater(abs(result["scalar_brent_seed"]["gamma_residual_degrees"]), 0.001)


    def test_writer_emits_a_lf_gem_source(self) -> None:
        from msplatform.adapters.simion import mr_geometry
        from msplatform.inputs.mr_physical_model import read_current_physical_model
        self.assertFalse(hasattr(mr_geometry, 'write_gem'))
        contract = read_current_physical_model(PROJECT/'config/mr_physical_model_v2.json').document
        self.assertNotIn("\r\n", build_simion_gem(contract))

    def test_rejects_wrong_coordinate_frame(self) -> None:
        contract = read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document
        contract["coordinate_system"]["frame_id"] = "wrong"
        with self.assertRaises(ModelContractError):
            derive_two_zone_focus(contract)

    def test_rejects_cad_as_the_geometry_authority(self) -> None:
        contract = read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document
        contract["geometry_authority"]["model"] = "cad_import"
        with self.assertRaises(ModelContractError):
            build_simion_gem(contract)

    def test_resolved_geometry_has_real_curves_nonoverlapping_stripes_and_bounded_slots(self) -> None:
        contract = read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document
        resolved = resolve_geometry(contract, **pure_geometry_inputs(contract))
        self.assertEqual(resolved["metadata"]["mirror_slot_width_mm"], 30.0)
        self.assertEqual(resolved["metadata"]["ion_foil_slot_width_mm"], 4.0)
        self.assertEqual(resolved["metadata"]["ion_foil_slot_bridge_from_min_y_mm"], 2.0)
        self.assertEqual(resolved["metadata"]["ion_foil_slot_bridge_from_max_y_mm"], 5.0)
        self.assertGreater(resolved["metadata"]["central_ground_to_stripe_clearance_mm"], 0.0)
        self.assertGreaterEqual(
            resolved["metadata"]["resolved_minimum_interstripe_clearance_mm"],
            resolved["metadata"]["required_minimum_interstripe_clearance_mm"],
        )
        self.assertEqual(len(resolved["central_ground_electrodes"]), 4)
        self.assertEqual(resolved["central_ground_electrodes"][0]["x"], [0.0, 12.0])
        self.assertEqual(resolved["central_ground_electrodes"][1]["x"], [-12.0, 0.0])
        self.assertNotIn("central_ground_bridges", resolved)
        self.assertEqual(resolved["central_ground_slots"][0][:2], [-2.0, 0.0])
        self.assertEqual(resolved["central_ground_slots"][0][3:5], [2.0, 385.0])
        self.assertEqual(resolved["central_ground_slots"][1], [-12.0, -2.0, -22.0, 12.0, 4.0, 22.0])
        self.assertEqual([item["id"] for item in resolved["prism_electrodes"]], [16, 17])
        self.assertEqual([item["id"] for item in resolved["prism_ground_shields"]], [18, 20])
        exit_shield = resolved["prism_ground_shields"][0]
        self.assertEqual(exit_shield["topology"], "single_continuous_frame_with_rectangular_slots")
        self.assertEqual(exit_shield["rectangular_slots_mm"], [[-2.0, -75.0, -100.0, 2.0, -35.0, -30.0]])
        grounded_2 = resolved["prism_ground_shields"][-1]
        self.assertEqual(grounded_2["topology"], "single_continuous_frame_with_cross_aperture")
        self.assertEqual(grounded_2["cross_aperture"], {"x_mm": [-2.0, 2.0], "y_mm": [-28.0, -4.0], "z_mm": [-40.0, 40.0], "boolean_operation": "union"})
        low_field = resolved["two_prism_low_field_reference_section"]
        self.assertEqual(low_field["open_project_z_interval_mm"], [26.0, 40.0])
        self.assertEqual(low_field["reference_plane_project_z_mm"], 33.0)
        self.assertEqual(low_field["transit_aperture_project_mm"], {
            "x_mm": [-2.0, 2.0],
            "y_mm": [-32.0, 3.0],
            "source": "union_of_ground_shield_rectangular_slots_open_at_reference_plane",
        })
        self.assertEqual(
            low_field["qualification"],
            "candidate_reference_section__not_a_zero_field_claim",
        )
        self.assertEqual(
            low_field["pa_field_plateau_validation"],
            {
                "required": True,
                "status": "pending_user_threshold",
                "maximum_field_plateau_variation": None,
                "validation_nodes_project_z_mm": None,
            },
        )
        self.assertEqual(resolved["detector"]["normal_project"], "+z")
        self.assertEqual(resolved["detector"]["box"], [-25.0, -87.0, 95.0, 25.0, -37.0, 97.0])
        self.assertTrue(resolved["detector"]["separate_pa"])
        self.assertAlmostEqual(resolved["detector"]["box"][1], -87.0)
        self.assertAlmostEqual(resolved["detector"]["box"][3], 25.0)
        self.assertAlmostEqual(resolved["detector"]["box"][4], -37.0)
        self.assertAlmostEqual(resolved["detector"]["box"][5], 97.0)
        self.assertEqual(resolved["metadata"]["detector_to_positive_grounded_mirror_clearance_mm"], 5.0)
        self.assertEqual(resolved["metadata"]["detector_to_central_prism_ground_shield_clearance_y_mm"], 5.0)
        self.assertGreaterEqual(
            resolved["metadata"]["accelerator_guard_to_central_prism_ground_shield_clearance_y_mm"],
            resolved["metadata"]["required_accelerator_guard_to_central_prism_ground_shield_clearance_y_mm"],
        )
        contract = read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document
        contract["accelerator"]["focus_y_anchor"]["project_y_mm"] = -49.0
        with self.assertRaises(ModelContractError):
            resolve_geometry(contract, **pure_geometry_inputs(contract))
        self.assertNotIn("accelerator_stage_2_rings", resolved)
        self.assertNotIn("accelerator_stage_2_ring_pitch_mm", resolved["metadata"])
        self.assertEqual(
            resolved["metadata"]["stripe_curve_pose_model"],
            "theory_bspline_parameterization__native_knot_control_contract",
        )
        self.assertEqual(len(resolved["stripe_electrodes"]), 4)
        self.assertGreater(len(resolved["stripe_electrodes"][0]["polygon_yz_mm"]), 4)
        positive_set_1 = resolved["stripe_electrodes"][0]["polygon_yz_mm"]
        positive_set_2 = resolved["stripe_electrodes"][2]["polygon_yz_mm"]
        self.assertAlmostEqual(max(point[1] for point in positive_set_1), 96.99627727439764)
        self.assertAlmostEqual(max(point[1] for point in positive_set_2), 81.69299032983183)
        # The CAD Ion-Foil aperture is a finite central cut, not two
        # disconnected x-side conductors: 5 mm and 2 mm bridges remain at
        # the respective drift-direction ends of the -2..390 mm body.
        self.assertEqual(resolved["stripe_slot"][1], 0.0)
        self.assertEqual(resolved["stripe_slot"][4], 385.0)
        slot = resolved["mirror_slot"]
        # The physical mirror is 600 mm long along project y, while the
        # mechanically measured active aperture is a bounded 580 mm slot.
        self.assertEqual(contract["mirror"]["length_y_mm"], 600.0)
        self.assertEqual(contract["mirror"]["beam_slot"]["length_y_mm"], 580.0)
        self.assertEqual(slot[:2], [-15.0, -132.0])
        self.assertEqual(slot[3:5], [15.0, 448.0])
        self.assertEqual(resolved["mirror_electrodes"][0]["beam_slot"], [-15.0, -132.0, 106.0, 15.0, 448.0, 163.0])
        # The 30-mm active-electrode aperture ends at the end plates; only
        # the Stripe-facing grounded plate has the narrower 4-mm slot.
        inner_shield_slot = resolved["mirror_inner_shield_slot"]
        self.assertEqual(inner_shield_slot, [-2.0, -132.0, -108.0, 2.0, 448.0, 108.0])
        self.assertEqual(resolved["mirror_electrodes"][0]["box"][2:], [107.0, 62.5, 458.0, 162.0])
        self.assertEqual(len(resolved["mirror_ground_shields"]), 2)
        self.assertEqual(
            [item["role"] for item in resolved["mirror_ground_shields"]],
            ["inner_stripe_facing_4mm_slot", "inner_stripe_facing_4mm_slot"],
        )
        self.assertEqual([item["id"] for item in resolved["mirror_e_closures"]], [5, 10])
        self.assertTrue(resolved["metadata"]["mirror_stripe_clearance_pass"])

    def test_mirror_shield_slot_follows_current_stripe_width_not_the_active_mirror(self) -> None:
        contract = read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document
        contract["mirror"]["beam_slot_width_mm"] = 28.
        contract["dual_stripe"]["beam_slot_width_mm"] = 5.5
        resolved = resolve_geometry(contract, **pure_geometry_inputs(contract))
        for key, width in (("mirror_slot", 28.), ("stripe_slot", 5.5), ("mirror_inner_shield_slot", 5.5)):
            box = resolved[key]
            self.assertEqual((box[0], box[3]), (-width / 2, width / 2))
        self.assertEqual(resolved["metadata"]["ion_foil_slot_width_mm"], 5.5)
        self.assertEqual(resolved["metadata"]["mirror_inner_ground_shield_slot_width_mm"], 5.5)
        self.assertTrue(all(item["beam_slot"][3] - item["beam_slot"][0] == 28.
                            for item in resolved["mirror_electrodes"]))

    def test_mirror_shield_slot_accepts_an_independent_width_and_rejects_invalid_widths(self) -> None:
        contract = read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document
        contract["mirror"]["beam_slot_width_mm"] = 28.0
        contract["dual_stripe"]["beam_slot_width_mm"] = 5.5
        shield = contract["mirror"]["grounded_inner_shield"]
        shield["slot_width_x_mm"] = 7.0
        resolved = resolve_geometry(contract, **pure_geometry_inputs(contract))
        for key, width in (("mirror_slot", 28.0), ("stripe_slot", 5.5), ("mirror_inner_shield_slot", 7.0)):
            box = resolved[key]
            self.assertEqual(box[3] - box[0], width)
        self.assertEqual(resolved["metadata"]["mirror_inner_ground_shield_slot_width_mm"], 7.0)

        for invalid_width in (0.0, -1.0, contract["mirror"]["outer_width_x_mm"]):
            with self.subTest(invalid_width=invalid_width):
                shield["slot_width_x_mm"] = invalid_width
                with self.assertRaisesRegex(ModelContractError, "grounded_inner_shield.slot_width_x_mm"):
                    resolve_geometry(contract, **pure_geometry_inputs(contract))

        del shield["slot_width_x_mm"]
        default_geometry = resolve_geometry(contract, **pure_geometry_inputs(contract))
        self.assertEqual(default_geometry["metadata"]["mirror_inner_ground_shield_slot_width_mm"], 5.5)

    def test_low_field_reference_section_is_derived_and_thresholds_fail_closed(self) -> None:
        contract = read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document
        shifted = copy.deepcopy(contract)
        shifted["prisms"]["ground_shields"][1]["prism_clearance_polygon_yz_mm"][2][1] = 28.0
        section = resolve_geometry(shifted, **pure_geometry_inputs(shifted))["two_prism_low_field_reference_section"]
        self.assertEqual(section["open_project_z_interval_mm"], [28.0, 40.0])
        self.assertEqual(section["reference_plane_project_z_mm"], 34.0)

        missing_threshold_authority = copy.deepcopy(contract)
        validation = missing_threshold_authority["prism_transport"]["two_prism_injection_l0"][
            "low_field_reference_section"
        ]["pa_field_plateau_validation"]
        validation["status"] = "validated"
        with self.assertRaisesRegex(ModelContractError, "user-owned threshold and nodes"):
            resolve_geometry(missing_threshold_authority, **pure_geometry_inputs(missing_threshold_authority))

    def test_return_stripe_entry_uses_resolved_slot_and_curved_positive_outer_face(self):
        contract = read_current_physical_model(PROJECT / "config/mr_physical_model_v2.json").document
        resolved = resolve_geometry(contract, **pure_geometry_inputs(contract))
        gap = compile_return_stripe_entry_gap(contract, resolved)
        x0, y0, _, x1, y1, _ = resolved["stripe_slot"]
        edge = compile_dual_stripe_edge_evaluators(contract, "set_1", 1)
        # Independent y coordinates use the actual curve, not a nominal z plane.
        for y in (25.0, 170.0, 360.0):
            with self.subTest(y=y):
                face = edge.upper_z_mm(y)
                self.assertEqual(gap(0.0, y, face), 0.0)
                self.assertGreater(gap(0.0, y, face + 0.25), 0.0)
                self.assertLess(gap(0.0, y, face - 0.25), 0.0)
                self.assertIsNone(gap(0.0, y, -face))
                for x in (x0, x1, x1 + 0.25):
                    self.assertIsNone(gap(x, y, face))
        changed = copy.deepcopy(contract)
        set_1 = changed["dual_stripe"]["theory_profile"]["set_1"]
        curved = copy.deepcopy(set_1["lower_edge"])
        baseline = edge.upper_z_mm(170.0)
        for point in curved["control_points_yz_mm"]:
            point[1] = baseline - 0.5 + point[0] / 1000.0
        set_1["upper_edge"] = curved
        curved_resolved = resolve_geometry(changed, **pure_geometry_inputs(changed))
        curved_gap = compile_return_stripe_entry_gap(changed, curved_resolved)
        curved_edge = compile_dual_stripe_edge_evaluators(changed, "set_1", 1)
        self.assertEqual(curved_gap(0.0, 25.0, curved_edge.upper_z_mm(25.0)), 0.0)
        self.assertLess(curved_gap(0.0, 170.0, curved_edge.upper_z_mm(25.0)), 0.0)
        for y in (y0, y1, edge.active_y_span_mm[0], edge.active_y_span_mm[1]):
            self.assertIsNone(gap(0.0, y, edge.upper_z_mm(170.0)))
        # Change only the resolved aperture in this unit check, not the authored curve.
        narrowed = dict(resolved, stripe_slot=[x0 / 2, *resolved["stripe_slot"][1:3],
                                              x1 / 2, *resolved["stripe_slot"][4:]])
        face = edge.upper_z_mm(170.0)
        self.assertEqual(gap(x1 * 0.75, 170.0, face), 0.0)
        self.assertIsNone(compile_return_stripe_entry_gap(contract, narrowed)(x1 * 0.75, 170.0, face))

    def test_native_stripe_edge_compiler_preserves_derivatives_width_and_z_mirror(self) -> None:
        contract = read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document
        derivative_step_mm = 1.0e-4
        for set_name in ("set_1", "set_2"):
            positive = compile_dual_stripe_edge_evaluators(contract, set_name, 1)
            negative = compile_dual_stripe_edge_evaluators(contract, set_name, -1)
            with self.assertRaisesRegex(ModelContractError, "active theory y span"):
                positive.lower_z_mm(-1.0)
            for y_mm in (25.0, 170.0, 360.0):
                with self.subTest(set_name=set_name, y_mm=y_mm):
                    native_width = dual_stripe_width_at_y_mm(contract, set_name, y_mm)
                    self.assertAlmostEqual(
                        positive.upper_z_mm(y_mm) - positive.lower_z_mm(y_mm),
                        native_width,
                        places=11,
                    )
                    self.assertAlmostEqual(
                        negative.upper_z_mm(y_mm) - negative.lower_z_mm(y_mm),
                        native_width,
                        places=11,
                    )
                    self.assertAlmostEqual(negative.lower_z_mm(y_mm), -positive.upper_z_mm(y_mm))
                    self.assertAlmostEqual(negative.upper_z_mm(y_mm), -positive.lower_z_mm(y_mm))
                    for edge, derivative in (
                        (positive.lower_z_mm, positive.lower_dz_dy),
                        (positive.upper_z_mm, positive.upper_dz_dy),
                    ):
                        finite_difference = (
                            edge(y_mm + derivative_step_mm) - edge(y_mm - derivative_step_mm)
                        ) / (2.0 * derivative_step_mm)
                        self.assertAlmostEqual(derivative(y_mm), finite_difference, places=7)
                    self.assertAlmostEqual(negative.lower_dz_dy(y_mm), -positive.upper_dz_dy(y_mm))
                    self.assertAlmostEqual(negative.upper_dz_dy(y_mm), -positive.lower_dz_dy(y_mm))

    def test_resolved_geometry_rejects_crossing_or_unsampled_stripe_edges(self) -> None:
        contract = read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document
        contract["dual_stripe"]["theory_profile"]["set_1"]["upper_edge"]["z_mm"] = 40.0
        with self.assertRaises(ModelContractError):
            resolve_geometry(contract, **pure_geometry_inputs(contract))

    def test_geometry_receipt_fingerprints_only_the_resolved_cross_solver_geometry(self) -> None:
        contract = read_current_physical_model(PROJECT.parents[3] / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json").document
        resolved = resolve_geometry(contract, **pure_geometry_inputs(contract))
        receipt = geometry_receipt(contract, **pure_geometry_inputs(contract))
        self.assertEqual(receipt["resolved_geometry_sha256"], geometry_fingerprint(resolved))
        self.assertEqual(receipt["electrode_ids"]["mirrors"], list(range(1, 11)))
        self.assertEqual(receipt["electrode_ids"]["stripes"], [11, 12, 13, 14])
        shifted_reference = copy.deepcopy(resolved)
        shifted_reference["two_prism_low_field_reference_section"][
            "reference_plane_project_z_mm"
        ] += 1.0
        self.assertEqual(geometry_fingerprint(shifted_reference), geometry_fingerprint(resolved))

    def test_legacy_circle_source_is_read_only_fixture_not_current_release(self) -> None:
        fixture = Path(__file__).with_name("fixtures") / "mr_legacy_circle_source.fly2"
        source = fixture.read_text(encoding="utf-8")
        self.assertIn("circle_distribution", source)
        self.assertIn("mass = 100", source)
        self.assertIn("n = 100", source)
        self.assertFalse((PROJECT.parents[3] / "src/msplatform/adapters/simion/resources/mrtof_candidate.fly2").exists())

    def test_active_flight_program_and_launcher_contract(self) -> None:
        program = (PROJECT.parents[3] / "src/msplatform/adapters/simion/resources/mr_transport.lua").read_text(encoding="utf-8")
        launcher = (PROJECT.parents[3] / "src/msplatform/adapters/simion/resources/run_iob_flight.lua").read_text(encoding="utf-8")
        # Scientific CSV and central-plane coordinates are exercised by the actual
        # cycle emitter test; stopping/terminal callbacks live in test_scientific_event_io.
        self.assertNotIn("initial-exit-triggered accelerator pulse requires local-refinement", program)
        self.assertIn("local accelerator_instance = accelerator_instance_number()", program)
        self.assertIn("local maximum_instance = maximum_instance_number()", program)
        self.assertNotIn("main_drift_exceeded_target_k", program)
        self.assertNotIn("prism_stage[ion_number] = 'awaiting_return_origin_turn'", program)
        self.assertIn("target_half_oscillation_count", program)
        self.assertIn("physical_collision=0", program)
        self.assertEqual(
            program.count("prism_stage[ion_number] = 'awaiting_return_p2_entry'"),
            1,
        )
        self.assertNotIn("adj_elect25", program)
        self.assertNotIn("adjustable V_repeller = 4480", program)
        self.assertIn("simion.command('fly", launcher)
        self.assertIn("--retain-trajectories=0", launcher)
        self.assertIn("--particles=", launcher)
        self.assertIn("particle override must be a Fly2 file", launcher)

    def test_event_analysis_retains_losses_and_refuses_small_sample_fwhm(self) -> None:
        events = [
            *static_return_chain(1),
            terminal(1, splat=1, turns=51),
            terminal(2, splat=-1, turns=48),
        ]
        summary = summarize_events(events, target_k=25.5, reported_splat_count=2, expected_particle_ids=(1, 2))
        self.assertEqual(summary["particle_terminal_count"], 2)
        self.assertEqual(summary["detector_hit_count"], 1)
        self.assertEqual(summary["target_k_count"], 1)
        self.assertEqual(summary["electrode_collision_count"], 1)
        self.assertEqual(summary["splat_code_histogram"], {"-1": 1, "1": 1})
        self.assertTrue(summary["all_losses_retained"])
        self.assertIsNone(summary["detector_tof_fwhm_us"])

    def test_event_analysis_fails_closed_when_simion_reports_unrecorded_splats(self) -> None:
        events = parse_events("MRTOF_EVENT terminal ion=1 splat=-1 t_us=1 x_mm=0 y_mm=0 z_mm=0 vx_mm_us=0 vy_mm_us=0 vz_mm_us=0 turns=0 central_crossings=0\n")
        summary = summarize_events(events, target_k=25.5, reported_splat_count=2, expected_particle_ids=(1, 2))
        self.assertEqual(summary["unrecorded_splat_count"], 1)
        self.assertFalse(summary["all_losses_retained"])
        self.assertEqual(summary["status"], "candidate_not_formal__invalid_event_receipt")


if __name__ == "__main__":
    unittest.main()
