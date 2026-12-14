"""Current MR author admission and immutable recorded physical-data science."""
from __future__ import annotations

from contextlib import ExitStack
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from msplatform.assembly.resolve_assembly import validate_component_geometry_interface
from msplatform.inputs.mr_physical_model import read_current_physical_model
from msplatform.components.multi_reflection_tof.physical_model import validate_physical_model
from msplatform.components.multi_reflection_tof.provider import resolve_component
from msplatform.components.multi_reflection_tof.physical_model import derive_two_zone_focus, derive_two_zone_placement
from msplatform.components.multi_reflection_tof.physical_model import resolve_trajectory_profile
from msplatform.components.multi_reflection_tof.physical_model import derive_operating_energy_envelope
from msplatform.applications.mr_physical_model import admit_recorded_mr_model
from msplatform.results.mr_physical_model import read_recorded_mr_model
from msplatform.io.file_identity import guarded_file_identity
from tests.components.multi_reflection_tof.test_support.mr_geometry_inputs import geometry_authority

ROOT = Path(__file__).resolve().parents[4]
CURRENT = ROOT / "src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json"
FIXTURES = Path(__file__).with_name("fixtures")
ORIGINAL = FIXTURES / "mr_physical_model_v1.json"
ORIGINAL_SHA = "4190b275888d31c875e40295b94fb7dd0de049cd1dd68ff1d87d1040b4569e48"


class MRPhysicalModelInputTests(unittest.TestCase):
    def test_two_current_authors_read_once_keep_physics_and_record_actual_sha(self):
        payload = CURRENT.read_bytes()
        original = json.loads(payload)
        changed = json.loads(payload)
        profile_id = changed["simion"]["default_trajectory_profile_id"]
        old_step = changed["simion"]["trajectory_profiles"][profile_id]["maximum_step_us"]
        changed["simion"]["trajectory_profiles"][profile_id]["maximum_step_us"] = old_step / 2
        with tempfile.TemporaryDirectory() as directory:
            second = Path(directory) / "smaller_explicit_step.json"
            second.write_text(json.dumps(changed), encoding="utf-8", newline="\n")
            second_bytes = second.read_bytes()
            calls = []
            original_read = Path.read_bytes
            def tracked(path):
                calls.append(path)
                return original_read(path)
            with patch.object(Path, "read_bytes", tracked):
                first_input = read_current_physical_model(CURRENT)
                second_input = read_current_physical_model(second)
            self.assertEqual(calls, [CURRENT.resolve(), second.resolve()])
            self.assertEqual(first_input.source_record["sha256"], hashlib.sha256(payload).hexdigest().upper())
            self.assertEqual(second_input.source_record["sha256"], hashlib.sha256(second_bytes).hexdigest().upper())
            self.assertNotEqual(first_input.source_record["sha256"], second_input.source_record["sha256"])
            self.assertEqual(first_input.document, original)
            self.assertEqual(resolve_trajectory_profile(second_input.document)["maximum_step_us"], old_step / 2)
            for key in ("mirror", "dual_stripe", "accelerator", "detector", "particle_source"):
                self.assertEqual(first_input.document[key], second_input.document[key])
            self.assertEqual(asdict(derive_two_zone_focus(first_input.document)), asdict(derive_two_zone_focus(second_input.document)))
        authority = geometry_authority(first_input.document)
        component = resolve_component(dict(contract=first_input.document,
            accelerator_requirements=authority["accelerator_requirements"], geometry_profile=authority["geometry_profile"]),
            geometry_profile_id=authority["geometry_profile_id"])
        actual = dict(focus=asdict(derive_two_zone_focus(first_input.document)),
            placement=asdict(derive_two_zone_placement(first_input.document)),
            energy=asdict(derive_operating_energy_envelope(first_input.document)), component=component)
        expected = json.loads((FIXTURES / "mr_physical_model_v1_science.json").read_text(encoding="utf-8"))
        # The frozen science fixture predates the current interface header.
        archived_interface = expected["component"]["assembly_interface"]
        current_interface = actual["component"]["assembly_interface"]
        self.assertEqual(validate_component_geometry_interface(archived_interface), 3)
        self.assertEqual(validate_component_geometry_interface(current_interface), 5)
        self.assertEqual(archived_interface["project_id"], "multi_reflection_tof")
        self.assertEqual(current_interface["component_id"], archived_interface["project_id"])
        archived_interface.update(schema_version=5, component_id=archived_interface.pop("project_id"))
        self.assertEqual(json.loads(json.dumps(actual)), expected)

    def test_current_author_rejects_old_versions_roles_and_undefined_bypass(self):
        import importlib
        with self.assertRaises(ModuleNotFoundError):
            importlib.import_module("msplatform.components.multi_reflection_tof.candidate_contract")
        with self.assertRaisesRegex(ValueError, "requires schema 2"):
            read_current_physical_model(ORIGINAL)
        source = json.loads(CURRENT.read_bytes())
        for change in (dict(schema_version=1), dict(schema_version=2.0), dict(schema_version=True),
                       dict(role="candidate"), dict(candidate_derivation={}), dict(unknown_physical_source=1)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_physical_model(dict(source, **change))
        from msplatform.applications import mr_mirror_geometry
        with patch.object(mr_mirror_geometry, "parallel_global_l0_family_search") as search:
            with self.assertRaisesRegex(ValueError, "requires schema 2"):
                mr_mirror_geometry.search_voltage_family(ORIGINAL)
            search.assert_not_called()
        legacy = json.loads(ORIGINAL.read_bytes())
        authority = geometry_authority(legacy)
        with self.assertRaisesRegex(ValueError, "requires schema 2"):
            resolve_component(dict(contract=legacy, accelerator_requirements=authority["accelerator_requirements"],
                geometry_profile=authority["geometry_profile"]), geometry_profile_id=authority["geometry_profile_id"])

    @unittest.skipUnless(sys.platform == "win32", "Windows immutable input guards")
    def test_ring_layout_and_voltage_science_keep_declared_endpoints_and_reject_invalid_controls(self):
        import copy
        from msplatform.components.multi_reflection_tof.physical_model import (
            derive_stage_2_ring_layout, derive_stage_2_ring_voltages,
        )
        contract = read_current_physical_model(CURRENT).document
        before = copy.deepcopy(contract)
        placement = derive_two_zone_placement(contract)
        layout = derive_stage_2_ring_layout(contract)
        voltages = derive_stage_2_ring_voltages(contract)
        self.assertEqual(len(layout.centers_mm), 5)
        self.assertEqual(len(voltages), 5)
        self.assertTrue(all(placement.exit_grid_z_mm < z < placement.grid_1_z_mm
                            for z in layout.centers_mm))
        accelerator = contract["accelerator"]
        for index, value in enumerate(voltages, 1):
            self.assertAlmostEqual(value, accelerator["intermediate_grid_v"] +
                (accelerator["exit_grid_v"] - accelerator["intermediate_grid_v"]) * index / 6)
        self.assertEqual(contract, before)
        for changed in ({"count": 0}, {"count": True}, {"thickness_z_mm": layout.pitch_mm},
                        {"voltage_rule": "constant"}):
            broken = copy.deepcopy(contract)
            broken["accelerator"]["stage_2_rings"].update(changed)
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                derive_stage_2_ring_layout(broken)

    def test_model_error_keeps_value_error_identity_and_slice_failure_capture_scope(self):
        from msplatform.contracts import machine_contracts
        from msplatform.components.multi_reflection_tof import fixed_grid_voltage_correction
        error_type = machine_contracts.ModelContractError
        self.assertEqual(error_type.__bases__, (ValueError,))
        self.assertFalse(issubclass(error_type, machine_contracts.ContractError))
        self.assertFalse(hasattr(machine_contracts, "CandidateContractError"))
        worker_values = {name: object() for name in vars(fixed_grid_voltage_correction)
                         if name.startswith("_WORKER_L0_")}
        with patch.multiple(fixed_grid_voltage_correction, **worker_values):
            with patch.object(fixed_grid_voltage_correction, "solve_sampled_l0_slice",
                              side_effect=error_type("slice rejected")):
                self.assertEqual(fixed_grid_voltage_correction._l0_slice_job(-25.),
                                 (-25., None, "slice rejected"))
            for other_type in (machine_contracts.ContractError, ValueError):
                with self.subTest(other_type=other_type), patch.object(
                        fixed_grid_voltage_correction, "solve_sampled_l0_slice",
                        side_effect=other_type("unrelated failure")):
                    with self.assertRaises(other_type):
                        fixed_grid_voltage_correction._l0_slice_job(-25.)

    def test_recorded_original_is_explicit_read_only_data_not_current_author(self):
        original = ORIGINAL.read_bytes()
        self.assertEqual(hashlib.sha256(original).hexdigest(), ORIGINAL_SHA)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sealed_original.json"
            path.write_bytes(original)
            with ExitStack() as held:
                held.enter_context(guarded_file_identity(path, expected_bytes=len(original), expected_sha256=ORIGINAL_SHA))
                recorded = read_recorded_mr_model(path)
                admitted = admit_recorded_mr_model(path)
                self.assertEqual(recorded, admitted)
                self.assertEqual(admitted["schema_version"], 1)
                with self.assertRaisesRegex(ValueError, "requires schema 2"):
                    read_current_physical_model(path)
                with self.assertRaises(PermissionError):
                    with path.open("ab"):
                        pass
                self.assertEqual(path.read_bytes(), original)
        self.assertEqual(ORIGINAL.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
