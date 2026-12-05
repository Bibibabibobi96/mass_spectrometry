"""Independent mechanical vectors for the OA assembly provider boundary."""
from __future__ import annotations
from msplatform.components.orthogonal_accelerator.two_zone_geometry import load_geometry_profile

from msplatform.components.orthogonal_accelerator.sectioned_geometry import resolve_bare_three_zone_component

import copy
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from msplatform.components.catalog import resolve_component
from msplatform.contracts.machine_contracts import validate_schema
from msplatform.contracts.rigid_transform import FramedPosition, FramedVector, RigidTransform
from msplatform.components.orthogonal_accelerator.assembly_interface import (
    resolve_assembly_interface,
)
from msplatform.applications.oa_focus_model import derive_focus_pa, prepare_focus_plan
from msplatform.adapters.simion.two_zone_electrodes import compile_resolved_two_zone_accelerator
from msplatform.adapters.simion.bare_three_zone_electrodes import (
    render_bare_three_zone_electrode_body,
)
from tests.components.orthogonal_accelerator.analysis import test_two_zone_geometry as two_zone
from tests.components.orthogonal_accelerator.analysis.test_bare_three_zone_component import three_zone_requirements_fixture


TWO_ZONE_PROFILE = "closed_two_zone_compact_mr_axial_r3_gap1_4mm"


def two_zone_requirements() -> dict:
    request = two_zone.TwoZoneGeometryTest.requirements()
    request.update(schema_version=2, side_entry={
        "face": "negative_y", "half_width_x_mm": 1.5, "half_width_z_mm": 1.4,
    })
    return request



def _compile_prepared_geometry(requirements, *, geometry_profile, geometry_profile_id=None):
    from msplatform.components.orthogonal_accelerator.two_zone_geometry import (
        resolve_closed_two_zone_geometry,CLOSED_TWO_ZONE_PROFILE_ID,
    )
    model=resolve_closed_two_zone_geometry(requirements,
        geometry_profile_id=geometry_profile_id or CLOSED_TWO_ZONE_PROFILE_ID,geometry_profile=geometry_profile)
    return compile_resolved_two_zone_accelerator(model,requirements)



def component_request(requirements, geometry_profile_id, *, geometry_profile=None):
    if geometry_profile is None and geometry_profile_id == TWO_ZONE_PROFILE:
        geometry_profile = load_geometry_profile(TWO_ZONE_PROFILE)
    design = {"requirements": requirements}
    if geometry_profile is not None:
        design["geometry_profile"] = geometry_profile
    return dict(provider_id="orthogonal_accelerator", geometry_profile_id=geometry_profile_id, design=design)


def current_interface(requirements, *, geometry_profile_id, geometry_profile=None):
    return resolve_component(component_request(
        requirements, geometry_profile_id, geometry_profile=geometry_profile)).assembly_interface


def assert_portable_group_table(test, result, *, main_groups, ring_count):
    validate_schema(result, "component_geometry_interface_v5.schema.json")
    test.assertEqual((result["schema_version"], result["component_id"], result["role"]),
                     (5, "orthogonal_accelerator", "component_geometry_interface"))
    test.assertEqual(result["component_electrodes"], [
        dict(electrode_group_id="grounded_shield", role="shield"),
        *(dict(electrode_group_id=name, role=name) for name in main_groups),
        *(dict(electrode_group_id=f"ring_{index:04d}", role="ring") for index in range(1, ring_count + 1)),
    ])


class AssemblyInterfaceTests(unittest.TestCase):
    def test_two_zone_outer_face_and_named_electrode_groups(self) -> None:
        with patch("msplatform.adapters.simion.two_zone_electrodes.render_closed_two_zone_local_pa",
                   side_effect=AssertionError("interface query must not render GEM")):
            result = current_interface(two_zone_requirements(), geometry_profile_id=TWO_ZONE_PROFILE)
        self.assertEqual(set(result["ports"]), {"side_entry", "axial_exit"})
        self.assertEqual(result["local_frame_id"], "orthogonal_accelerator_exit_origin_v1")
        self.assertEqual(result["ports"]["side_entry"], {
            "surface_kind": "aperture_outer_face", "center_mm": [0, -17, 32],
            "outward_normal": [0, -1, 0], "wall_thickness_mm": 1,
            "cross_section": {"shape": "rectangle", "width_mm": 3, "height_mm": 2.8,
                              "width_axis": [1, 0, 0], "height_axis": [0, 0, 1]},
        })
        assert_portable_group_table(self, result, main_groups=("repeller", "intermediate_grid_1", "exit_grid"),
                                    ring_count=15)

    def test_closed_two_zone_actual_provider_publishes_its_real_axial_exit(self) -> None:
        path = (Path(__file__).resolve().parents[4] /
                "src/msplatform/components/orthogonal_accelerator/config/two_zone_component_focus_campaign.json")
        campaign = json.loads(path.read_bytes())
        profile_id = campaign["geometry_profile_id"]
        profile = load_geometry_profile(profile_id)
        cells = [0.25, 0.25, 0.1]
        if os.name == "nt":
            plan = derive_focus_pa(path, geometry_profile=profile, mesh_mm_per_gu=cells)
        else:
            # Exercise the identical scientific projection of the tracked author.
            # Only the Windows file write-exclusion layer is outside this probe.
            plan = prepare_focus_plan(campaign, campaign_path=path.resolve(), geometry_profile=profile,
                                      mesh_mm_per_gu=cells)
        compiled = _compile_prepared_geometry(plan["requirements"], geometry_profile_id=profile_id,
                                              geometry_profile=profile)
        result = current_interface(plan["requirements"], geometry_profile_id=profile_id, geometry_profile=profile)
        self.assertEqual(set(result["ports"]), {"axial_exit"})
        opening = compiled.resolved_electrodes.to_dict()["grounded_enclosure"]["exit_opening_box_mm"]
        self.assertEqual(result["local_frame_id"], "orthogonal_accelerator_exit_origin_v1")
        self.assertEqual(result["ports"]["axial_exit"], {
            "surface_kind": "aperture_outer_face", "center_mm": [0.0, 0.0, 0.0],
            "outward_normal": [0, 0, -1], "wall_thickness_mm": opening["z_max_mm"] - opening["z_min_mm"],
            "cross_section": {"shape": "rectangle", "width_mm": opening["x_max_mm"] - opening["x_min_mm"],
                              "height_mm": opening["y_max_mm"] - opening["y_min_mm"],
                              "width_axis": [1, 0, 0], "height_axis": [0, 1, 0]},
        })
        self.assertEqual(result["ports"]["axial_exit"]["center_mm"][2] + compiled.local_exit_z_mm,
                         compiled.local_exit_z_mm)
        assert_portable_group_table(self, result, main_groups=("repeller", "intermediate_grid_1", "exit_grid"),
                                    ring_count=15)

    def test_three_zone_outer_face_and_named_electrode_groups(self) -> None:
        result = current_interface(three_zone_requirements_fixture(), geometry_profile_id=None)
        self.assertEqual(set(result["ports"]), {"side_entry"})
        self.assertIsNone(result["geometry_profile_id"])
        self.assertEqual(result["local_frame_id"], "sectioned_accelerator_cartesian")
        self.assertEqual(result["ports"]["side_entry"], {
            "surface_kind": "aperture_outer_face", "center_mm": [-17, 0, 2],
            "outward_normal": [-1, 0, 0], "wall_thickness_mm": 1,
            "cross_section": {"shape": "rectangle", "width_mm": 3, "height_mm": 2.8,
                              "width_axis": [0, 1, 0], "height_axis": [0, 0, 1]},
        })
        assert_portable_group_table(self, result,
            main_groups=("repeller", "intermediate_grid_1", "intermediate_grid_2", "exit_grid"), ring_count=4)

    def test_retired_v1_v2_never_publish_and_current_interface_is_stable(self) -> None:
        for request, profile in ((two_zone_requirements(), TWO_ZONE_PROFILE),
                                 (three_zone_requirements_fixture(), None)):
            with self.subTest(variant=request["variant_id"]):
                before = copy.deepcopy(request)
                current = current_interface(request, geometry_profile_id=profile)
                for version in (1, 2):
                    with self.subTest(version=version), self.assertRaisesRegex(ValueError, "schema_version 5"):
                        resolve_assembly_interface(request, geometry_profile_id=profile, schema_version=version)
                self.assertEqual(current_interface(request, geometry_profile_id=profile), current)
                self.assertEqual(request, before)

    def test_current_v5_has_canonical_groups_without_old_wire_aliases(self) -> None:
        for request, profile, expected in (
            (two_zone_requirements(), TWO_ZONE_PROFILE, ["repeller", "intermediate_grid_1", "exit_grid"]),
            (three_zone_requirements_fixture(), None, ["repeller", "intermediate_grid_1", "intermediate_grid_2", "exit_grid"]),
        ):
            with self.subTest(variant=request["variant_id"]):
                current = current_interface(request, geometry_profile_id=profile)
                self.assertEqual(current["schema_version"], 5)
                self.assertNotIn("project_id", current)
                main = current["component_electrodes"][1:1 + len(expected)]
                self.assertEqual([row["electrode_group_id"] for row in main], expected)
                self.assertEqual([row["role"] for row in main], expected)
                self.assertTrue(all(set(row) == {"electrode_group_id", "role"} for row in current["component_electrodes"]))
                self.assertTrue(all(row["role"] == "ring" for row in current["component_electrodes"]
                                    if row["electrode_group_id"].startswith("ring_")))

    def test_mechanical_interface_stays_distinct_from_technical_electrode_ids(self) -> None:
        two, three = two_zone_requirements(), three_zone_requirements_fixture()
        two_interface = current_interface(two, geometry_profile_id=TWO_ZONE_PROFILE)
        self.assertEqual(two_interface["component_electrodes"][0],
                         {"electrode_group_id": "grounded_shield", "role": "shield"})
        three_interface = current_interface(three, geometry_profile_id=None)
        self.assertEqual(three_interface["component_electrodes"][2],
                         {"electrode_group_id": "intermediate_grid_1", "role": "intermediate_grid_1"})
        resolved = resolve_bare_three_zone_component(three)
        ids = {i: i + 40 for i in range(1, 10)}
        body = render_bare_three_zone_electrode_body(resolved, cell_mm_xyz=dict(x=.2, y=.1, z=.1),
                                                    local_electrode_ids=ids)
        allocated = {line.strip().split()[0] for line in body if line.lstrip().startswith("e(")}
        self.assertEqual(allocated, {f"e({native_id})" for native_id in ids.values()})
        self.assertEqual(current_interface(three, geometry_profile_id=None), three_interface)

    def test_interface_version_is_explicit_and_rejects_noninteger_or_unknown(self) -> None:
        for version in (True, False, 0, 3, 4, "5", None, 5.0):
            with self.subTest(version=version), self.assertRaisesRegex(ValueError, "schema_version"):
                resolve_assembly_interface(two_zone_requirements(), geometry_profile_id=TWO_ZONE_PROFILE, schema_version=version)

    def test_three_zone_offset_axis_moves_the_actual_wall(self) -> None:
        request = three_zone_requirements_fixture()
        request["geometry"].update(axis_x_mm=3, axis_y_mm=2, negative_x_face_mm=-14, port_center_y_mm=2)
        result = current_interface(request, geometry_profile_id=None)
        self.assertEqual(result["ports"]["side_entry"]["center_mm"], [-14, 2, 2])

    def test_two_variants_place_the_same_outer_face_without_half_wall_error(self) -> None:
        cases = (
            (two_zone_requirements(), TWO_ZONE_PROFILE, [[1, 0, 0], [0, 1, 0], [0, 0, 1]], [0, -50, 0]),
            (three_zone_requirements_fixture(), None, [[0, 1, 0], [1, 0, 0], [0, 0, -1]], [0, -50, 34]),
        )
        for request, profile, rotation, translation in cases:
            with self.subTest(variant=request["variant_id"]):
                result = current_interface(request, geometry_profile_id=profile)
                frame = result["local_frame_id"]
                transform = RigidTransform(frame, "mrtof_global_cartesian", rotation, translation)
                port = result["ports"]["side_entry"]
                self.assertEqual(transform.transform_position(FramedPosition(frame, port["center_mm"])).coordinates_mm,
                                 (0, -67, 32))
                self.assertEqual(transform.transform_vector(FramedVector(frame, port["outward_normal"])).components,
                                 (0, -1, 0))

    def test_provider_inputs_and_existing_geometry_remain_unchanged(self) -> None:
        two = two_zone_requirements()
        three = three_zone_requirements_fixture()
        original = copy.deepcopy((two, three))
        before_two = _compile_prepared_geometry(two, geometry_profile=load_geometry_profile('closed_two_zone_compact_mr_axial_r3_gap1_4mm'))
        before_three = resolve_bare_three_zone_component(three)
        ids = {i: i + 40 for i in range(1, 10)}
        cells = dict(x=.2, y=.1, z=.1)
        before_body = render_bare_three_zone_electrode_body(before_three, cell_mm_xyz=cells, local_electrode_ids=ids)
        current_interface(two, geometry_profile_id=TWO_ZONE_PROFILE)
        current_interface(three, geometry_profile_id=None)
        after_two = _compile_prepared_geometry(two, geometry_profile=load_geometry_profile('closed_two_zone_compact_mr_axial_r3_gap1_4mm'))
        after_three = resolve_bare_three_zone_component(three)
        self.assertEqual((two, three), original)
        self.assertEqual(after_two.gem, before_two.gem)
        self.assertEqual(after_two.resolved_electrodes.to_dict(), before_two.resolved_electrodes.to_dict())
        self.assertEqual(after_three, before_three)
        self.assertEqual(render_bare_three_zone_electrode_body(after_three, cell_mm_xyz=cells, local_electrode_ids=ids), before_body)

    def test_pa_grid_envelope_and_origin_do_not_change_mechanical_interface(self) -> None:
        request = two_zone_requirements()
        expected = current_interface(request, geometry_profile_id=TWO_ZONE_PROFILE)
        for local in (None, {"span_mm": [1, 1, 1], "mesh_mm_per_gu": [0, 0, 0],
                             "exit_z_mm": 23, "margin_z_mm": -1},
                      {"span_mm": [100, 100, 100], "mesh_mm_per_gu": [.5, .5, .5],
                       "exit_z_mm": 17, "margin_z_mm": 3}):
            with self.subTest(local=local):
                candidate = copy.deepcopy(request)
                if local is None:
                    candidate.pop("local_pa")
                else:
                    candidate["local_pa"] = local
                self.assertEqual(current_interface(candidate, geometry_profile_id=TWO_ZONE_PROFILE), expected)
        request["local_pa"]["span_mm"] = [1, 1, 1]
        with self.assertRaises(ValueError):
            _compile_prepared_geometry(request, geometry_profile=load_geometry_profile('closed_two_zone_compact_mr_axial_r3_gap1_4mm'))

    def test_physical_profile_changes_reach_interface_and_emitter_together(self) -> None:
        profile = dict(load_geometry_profile(TWO_ZONE_PROFILE))
        profile["aperture_width_x_mm"] = 24.0
        request = two_zone_requirements()
        interface = current_interface(request, geometry_profile_id=TWO_ZONE_PROFILE, geometry_profile=profile)
        compiled = _compile_prepared_geometry(request, geometry_profile=profile)
        self.assertEqual(interface["ports"]["axial_exit"]["cross_section"]["width_mm"], 24)
        self.assertEqual(compiled.resolved_electrodes.aperture_half_x_mm, 12)
        invalid = two_zone_requirements()
        invalid["side_entry"]["half_width_z_mm"] = 4
        with self.assertRaises(ValueError):
            current_interface(invalid, geometry_profile_id=TWO_ZONE_PROFILE)

    def test_interface_import_and_query_need_no_simion_module(self) -> None:
        two = two_zone_requirements()
        two.pop("local_pa")
        requests = [component_request(two, TWO_ZONE_PROFILE),
                    component_request(three_zone_requirements_fixture(), None)]
        code = """import json,sys
class NoSolverImport:
    def find_spec(self, name, path=None, target=None):
        if name == 'msplatform.adapters' or name.startswith('msplatform.adapters.'):
            raise AssertionError('mechanical query imported solver adapter: '+name)
        return None
sys.meta_path.insert(0, NoSolverImport())
from msplatform.components.catalog import resolve_component
two,three=map(resolve_component,json.loads(sys.argv[1]))
assert two.port('axial_exit')['center_mm']==[0.,0.,0.]
assert three.port('side_entry')['center_mm']==[-17.,0.,2.]
assert all(part.assembly_interface['schema_version']==5 for part in (two,three))
assert not any(name.startswith('msplatform.adapters') for name in sys.modules)
"""
        completed = subprocess.run([sys.executable, "-c", code, json.dumps(requests)],
                                   cwd=Path(__file__).resolve().parents[4], capture_output=True, text=True, timeout=15)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)

    def test_actual_frontend_adapter_does_not_render_unused_local_pa(self) -> None:
        from msplatform.applications.capability_planning import compile_admitted_simion_geometry
        from msplatform.assembly.factory import assemble
        from msplatform.components.catalog import resolve_component
        from tests.assembly.frontend.frontend_fixtures import canonical_bare_assembly_fixture
        instrument, numerics, witness = canonical_bare_assembly_fixture()
        with patch("msplatform.adapters.simion.two_zone_electrodes.render_closed_two_zone_local_pa",
                   side_effect=AssertionError("assembly must not render a discarded local PA")):
            baseline = compile_admitted_simion_geometry(instrument, numerics=numerics)
            request = copy.deepcopy(witness['current_component_requests']['two_zone'])
            request['design']['requirements']['local_pa']['exit_z_mm'] = 17
            shifted = assemble(instrument.composition_plan['composition'],
                {'multipole': instrument.components['multipole'], 'oa': resolve_component(request)})
            current = compile_admitted_simion_geometry(shifted, numerics=numerics)
        self.assertEqual(current.frontend_gems, baseline.frontend_gems)
        self.assertEqual(current.frontend_geometry['electrode_bindings'], baseline.frontend_geometry['electrode_bindings'])

    def test_invalid_identity_fails_closed(self) -> None:
        for profile in (None, "", " padded ", 12):
            with self.subTest(profile=profile), self.assertRaises(ValueError):
                current_interface(two_zone_requirements(), geometry_profile_id=profile)
        with self.assertRaisesRegex(ValueError, "two_zone or three_zone"):
            current_interface({"variant_id": "four_zone"}, geometry_profile_id=None)
        for profile in ("unconsumed_profile", "explicit_sectioned_compact_three_zone_fixture"):
            with self.subTest(profile=profile), self.assertRaisesRegex(ValueError, "not a geometry profile"):
                current_interface(three_zone_requirements_fixture(), geometry_profile_id=profile)


if __name__ == "__main__":
    unittest.main()
