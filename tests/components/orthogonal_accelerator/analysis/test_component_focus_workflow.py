"""Current explicit focus author/science checks and retired-entry refusal."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from msplatform.io.file_identity import file_sha256
from msplatform.adapters.simion.oa_focus_identity import identity
from msplatform.components.orthogonal_accelerator.focus_design import FocusDesignError
from msplatform.applications.oa_focus_model import prepare_focus_design


class ComponentFocusWorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.project = (Path(__file__).resolve().parents[4] / "src/msplatform/components/orthogonal_accelerator")
        self.campaign = json.loads((self.project / "config" / "two_zone_component_focus_campaign.json").read_text(encoding="utf-8"))

    def _request(self) -> dict:
        return {
            "schema_version": 1,
            "role": "orthogonal_accelerator_component_focus_request",
            "consumer_project_id": "multi_reflection_tof",
            "geometry_profile_id": self.campaign["geometry_profile_id"],
            "time_focus": {
                "final_energy_per_charge_v": 4371.2351565,
                "focus_plane_offset_from_exit_mm": 0.0,
                "gap1_voltage_drop_bounds_v": [100.0, 1500.0],
            },
            "numerics": {**self.campaign["numerics"], "mesh_mm_per_gu": [0.25, 0.25, 0.1]},
            "acceptance": self.campaign["acceptance"],
            "simion_projection": self.campaign["simion_projection"],
        }

    def test_explicit_request_mesh_roundtrip_and_missing_mesh(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            request, release = root / "request.json", root / "release.json"
            release.write_text(json.dumps(self.campaign["release_spec"]), encoding="utf-8")
            value = self._request()
            del value["numerics"]["mesh_mm_per_gu"]
            request.write_text(json.dumps(value), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "explicit PA mesh"):
                prepare_focus_design(request, release)
            value["numerics"]["mesh_mm_per_gu"] = [.2, .5, .2]
            request.write_text(json.dumps(value), encoding="utf-8")
            result = prepare_focus_design(request, release)
            self.assertEqual(result["pa_plan"]["numerical_domain"]["mesh_mm_per_gu"], [.2, .5, .2])
            self.assertEqual(result["campaign"]["numerics"], self.campaign["numerics"])
            self.assertEqual(result["request_sha256"], file_sha256(request).lower())

    def test_compiles_one_frozen_campaign_and_pa_plan_from_caller_release(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            request, release = root / "request.json", root / "release.json"
            request.write_text(json.dumps(self._request()), encoding="utf-8")
            release.write_text(json.dumps(self.campaign["release_spec"]), encoding="utf-8")
            result = prepare_focus_design(request, release)
        self.assertEqual(result["consumer_project_id"], "multi_reflection_tof")
        self.assertEqual(result["campaign"]["release_spec"], self.campaign["release_spec"])
        self.assertEqual(result["pa_plan"]["geometry_profile_id"], self.campaign["geometry_profile_id"])
        self.assertEqual(result["pa_plan"]["layout"]["source_cylinder"], {"radius_mm": 1.0, "height_mm": 1.0})
        self.assertAlmostEqual(result["campaign"]["operating_point"]["electrode_voltages_v"][1],
                               self.campaign["operating_point"]["electrode_voltages_v"][1], places=5)
        self.assertEqual(result["campaign"]["operating_point"]["instance_center_y_mm"], 0.0)

    def test_inverse_focus_uses_the_selected_alternate_gap_geometry(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            request, release, contract = (root / name for name in ("request.json", "release.json", "contract.json"))
            author = self._request()
            # Equal 1 V/mm fields give 85 V per charge and 170 mm of focus drift.
            author["time_focus"].update(final_energy_per_charge_v=85.,
                focus_plane_offset_from_exit_mm=-170., gap1_voltage_drop_bounds_v=[15., 45.])
            component = json.loads((self.project / "component_contract.json").read_text(encoding="utf-8"))
            profile = component["geometry_profiles"][author["geometry_profile_id"]]
            projection = author["simion_projection"]
            x, y, z = projection["local_pa_span_mm"]
            extension = 170. + 100. - profile["gap_1_mm"] - profile["gap_2_mm"]
            author["simion_projection"] = dict(projection, local_exit_z_mm=projection["local_exit_z_mm"] + 170.,
                                               local_pa_span_mm=[x, y, z + extension])
            profile.update(gap_1_mm=30., gap_2_mm=70.)
            for path, obj in ((request, author), (release, self.campaign["release_spec"]), (contract, component)):
                path.write_text(json.dumps(obj), encoding="utf-8")
            with patch("msplatform.applications.oa_focus_model._component_contract_path", return_value=contract):
                result = prepare_focus_design(request, release)
        layout = result["pa_plan"]["layout"]
        self.assertEqual((layout["gap_1_mm"], layout["gap_2_mm"]), (30., 70.))
        voltages = result["campaign"]["operating_point"]["electrode_voltages_v"]
        self.assertAlmostEqual(voltages[1], 100.)
        self.assertAlmostEqual(voltages[2], 70.)

    def test_velocity_only_release_change_does_not_change_pa_identity(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            request, release = root / "request.json", root / "release.json"
            request.write_text(json.dumps(self._request()), encoding="utf-8")
            release.write_text(json.dumps(self.campaign["release_spec"]), encoding="utf-8")
            first = prepare_focus_design(request, release)
            changed = json.loads(release.read_text(encoding="utf-8"))
            changed["sampling"]["kinetic_energy"]["center_ev"] = 4.961131691875479
            changed["sampling"]["nominal_direction"] = [0.0, 1.0, 0.0]
            release.write_text(json.dumps(changed), encoding="utf-8")
            second = prepare_focus_design(request, release)
        builder = self.project.parents[1] / "adapters/simion/resources" / "build_component_focus_pa.lua"
        self.assertEqual(identity(first["pa_plan"], builder, Path(__file__)),
                         identity(second["pa_plan"], builder, Path(__file__)))
        self.assertNotEqual(first["release_spec_sha256"], second["release_spec_sha256"])
        self.assertGreater(second["campaign"]["operating_point"]["instance_center_y_mm"], 0.9)

    def test_mr_release_is_frozen_unchanged_while_provider_derives_its_voltage_pair(self) -> None:
        release = (self.project.parents[3] / "src/msplatform/components/multi_reflection_tof" /
                   "config" / "accelerator_component_release_n100.json")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            request = root / "request.json"
            request.write_text(json.dumps(self._request()), encoding="utf-8")
            result = prepare_focus_design(request, release)
        original = json.loads(release.read_text(encoding="utf-8"))
        self.assertEqual(result["campaign"]["release_spec"]["geometry"]["center_mm"][:2], original["geometry"]["center_mm"][:2])
        self.assertEqual(result["campaign"]["release_spec"]["geometry"]["center_mm"][2], 32.0)
        self.assertAlmostEqual(result["pa_plan"]["theory_seed"]["release_position_from_repeller_mm"], 2.0)
        self.assertEqual(result["campaign"]["operating_point"]["electrode_voltages_v"],
                         self.campaign["operating_point"]["electrode_voltages_v"])
        self.assertGreater(result["campaign"]["operating_point"]["instance_center_y_mm"], 0.9)
        self.assertEqual(
            result["pa_plan"]["layout"]["source_cylinder"],
            {"radius_mm": 1.0, "height_mm": 1.0},
        )

    def test_rejects_non_n100_or_wrong_frame_before_any_cache_or_solver_step(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            request, release = root / "request.json", root / "release.json"
            request.write_text(json.dumps(self._request()), encoding="utf-8")
            invalid = json.loads(json.dumps(self.campaign["release_spec"]))
            invalid["particle_count"] = 99
            release.write_text(json.dumps(invalid), encoding="utf-8")
            with self.assertRaisesRegex(FocusDesignError, "N=100"):
                prepare_focus_design(request, release)


    def test_unknown_or_missing_geometry_profile_refuses_before_native_projection(self):
        with tempfile.TemporaryDirectory() as name:
            root=Path(name);request=root/'request.json';release=root/'release.json'
            release.write_text(json.dumps(self.campaign['release_spec']),encoding='utf8')
            for missing in (False,True):
                value=self._request()
                if missing:del value['geometry_profile_id']
                else:value['geometry_profile_id']='unknown-profile'
                request.write_text(json.dumps(value),encoding='utf8')
                with self.subTest(missing=missing),patch('msplatform.applications.oa_focus_model.compile_focus_plan') as render,self.assertRaises(FocusDesignError):
                    prepare_focus_design(request,release)
                render.assert_not_called()

    def test_scientific_design_and_gem_match_retired_immutable_witness(self):
        witness=json.loads((Path(__file__).parent/'fixtures/oa_focus_design_retired_witness.json').read_text(encoding='utf8'))
        with tempfile.TemporaryDirectory() as name:
            root=Path(name);request=root/'request.json';release=root/'release.json'
            request.write_text(json.dumps(witness['request']),encoding='utf8')
            release.write_text(json.dumps(witness['release']),encoding='utf8')
            actual=prepare_focus_design(request,release)
        plan=dict(actual['pa_plan']);plan.pop('campaign_path',None)
        self.assertEqual(actual['campaign'],witness['campaign'])
        self.assertEqual(plan,witness['pa_plan_scientific'])

    def test_retired_outer_entry_and_duplicate_recovery_are_absent(self):
        self.assertIsNone(importlib.util.find_spec('msplatform.workflows'))
        self.assertIsNotNone(importlib.util.find_spec('msplatform.applications.historical_oa_focus_receipt'))
        with tempfile.TemporaryDirectory() as name:
            root=Path(name)
            result=subprocess.run([sys.executable,'-I','-B','-m','msplatform.workflows.oa_focus_component'],
                cwd=root,capture_output=True,timeout=20,check=False)
            self.assertNotEqual(result.returncode,0)
            self.assertEqual(list(root.iterdir()),[])


if __name__=='__main__':unittest.main()
