"""Pure selected-IP provider and actual assembly boundary tests."""
from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from msplatform.assembly.factory import assemble
from msplatform.assembly.model import Assembly
from msplatform.components.catalog import resolve_component
from msplatform.components.ion_processor.native_geometry import select_physical_design
from msplatform.contracts.machine_contracts import ContractError

ROOT = Path(__file__).resolve().parents[3]


class SelectedIpProviderTests(unittest.TestCase):
    def setUp(self):
        self.baseline = json.loads((ROOT / "src/msplatform/components/ion_processor/config/baseline.json").read_text(encoding="utf-8"))
        self.baseline["physical_design_selection"] = {"native_grid_mm": 0.1, "native_aux_segments": 60}
        self.request = {"provider_id": "ion_processor", "design": {"baseline": self.baseline}}

    def test_selected_complete_authority_and_component_ports(self):
        before = copy.deepcopy(self.request)
        actual = resolve_component(self.request)
        expected = select_physical_design(self.baseline, selection_grid_mm=0.1, auxiliary_segments=60)
        self.assertEqual(actual.resolved_design, expected)
        self.assertEqual(self.request, before)
        ports = actual.assembly_interface["ports"]
        self.assertEqual(set(ports), {"guide_inlet", "extraction_exit"})
        self.assertEqual(ports["guide_inlet"]["center_mm"], [0, 0, 0])
        self.assertEqual(ports["extraction_exit"]["center_mm"], [170, 3.5, 0])
        self.assertEqual(len(actual.assembly_interface["component_electrodes"]), 15)
        self.assertEqual([x["electrode_group_id"] for x in actual.assembly_interface["component_electrodes"]],
                         [x["name"] for x in expected["projection"]["electrodes"]])
        self.assertEqual(actual.assembly_interface["schema_version"], 5)
        self.assertNotIn("grid_mm", expected["projection"])

    def test_explicit_selection_and_nondefault_are_enforced(self):
        missing = copy.deepcopy(self.request)
        del missing["design"]["baseline"]["physical_design_selection"]
        with self.assertRaisesRegex(ValueError, "explicit physical design selection"):
            resolve_component(missing)
        changed = copy.deepcopy(self.request)
        changed["design"]["baseline"]["physical_design_selection"] = {"native_grid_mm": 0.2, "native_aux_segments": 20}
        other = resolve_component(changed)
        self.assertEqual(other.resolved_design["selection"], {"native_grid_mm": 0.2, "native_aux_segments": 20})
        self.assertNotEqual(other.resolved_design, resolve_component(self.request).resolved_design)

    def test_real_assembly_revalidates_members_and_interface(self):
        example = json.loads((ROOT / "src/msplatform/examples/rf_split_oatof_native_small_v1.json").read_text(encoding="utf-8"))
        rf = resolve_component(example["component_requests"]["multipole"])
        ip = resolve_component(self.request)
        recipe = copy.deepcopy(example["composition"])
        recipe["instances"] = [recipe["instances"][0], recipe["instances"][1]]
        recipe["containments"] = []
        rf_instance, ip_instance = recipe["instances"]
        exit_z = rf.assembly_interface["ports"]["mechanical_exit"]["center_mm"][2]
        rf_instance["transform"]["translation_mm"] = [-exit_z, 0, 0]
        ip_instance.update(instance_id="ion_processor", component_id="ion_processor")
        ip_instance["transform"]["from_frame_id"] = ip.assembly_interface["local_frame_id"]
        recipe["connections"] = [dict(connection_id="mp_ip", upstream=dict(instance_id="multipole", port_id="mechanical_exit"),
                                      downstream=dict(instance_id="ion_processor", port_id="guide_inlet"),
                                      gap_mm=0.0, coupling_mode="monolithic_joint_solve")]
        components = {"multipole": rf, "ion_processor": ip}
        before = copy.deepcopy(recipe)
        result = assemble(recipe, components)
        self.assertIsNotNone(result)
        self.assertEqual(recipe, before)
        serialized = json.loads(json.dumps(result.composition_plan))
        restored = Assembly(serialized, components)
        self.assertEqual(restored.composition_plan, result.composition_plan)
        self.assertEqual(restored.components_resolved, result.components_resolved)
        # Change a derived placement assertion, not the authority that produced it.
        serialized["connection_checks"][0]["gap_mm"] = 1.0
        self.assertEqual(restored.composition_plan, result.composition_plan)
        with self.assertRaises(ContractError):
            Assembly(serialized, components)
        for mutate in (lambda x: x._resolved_design["projection"]["electrodes"][0]["solids"].pop(),
                       lambda x: x._assembly_interface["ports"]["guide_inlet"]["center_mm"].__setitem__(0, 1),
                       lambda x: x._assembly_interface["component_electrodes"].pop(),
                       lambda x: x._assembly_interface["component_electrodes"][1].__setitem__("electrode_group_id", "guide_positive")):
            with self.subTest(mutation=mutate):
                bad = copy.deepcopy(ip)
                mutate(bad)
                forged = {"multipole": rf, "ion_processor": bad}
                for build in (lambda: assemble(recipe, forged), lambda: Assembly(result.composition_plan, forged)):
                    with self.assertRaises((ContractError, ValueError)):
                        build()


if __name__ == "__main__":
    unittest.main()
