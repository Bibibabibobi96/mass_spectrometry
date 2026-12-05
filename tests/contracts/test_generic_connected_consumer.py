"""Connected registered components through the public sampled consumer chain."""
import copy
import os
import unittest
from unittest.mock import patch

from tests.contracts import test_generic_scalar_tracing_managed as managed
from tests.contracts import test_generic_scalar_binding as binding
from msplatform import assembly, components
from msplatform.applications.capability_planning import compile_admitted_simion_geometry as compile_geometry
from msplatform.contracts.machine_contracts import ContractError


@unittest.skipUnless(os.name == "nt", "Windows process guard required")
class ConnectedConsumerTests(unittest.TestCase):
    def test_registered_connected_parameter_through_public_chain(self):
        made = []
        case_type = binding.GenericScalarTests

        def make_fixture(*args, **kwargs):
            case = case_type(*args, **kwargs)
            case.renamed = True
            case.connected = True
            made.append(case)
            return case

        parent = managed.GenericScalarTracingManagedTests(methodName="runTest")
        self.addCleanup(parent.doCleanups)
        # Replace only the test fixture factory; public production dispatch remains real.
        with patch.object(managed.fixture, "GenericScalarTests", side_effect=make_fixture):
            parent.test_public_sampled_tracing()
        self.assertEqual(len(made), 1)
        case = made[0]
        composition = case.assembly.composition_plan["composition"]
        self.assertEqual([item["instance_id"] for item in composition["instances"]], ["a_second", "z_first"])
        self.assertEqual(composition["connections"][0]["gap_mm"], 2)
        self.assertEqual(case.assembly.components_resolved["a_second"]["width_mm"], 4)
        member = next(row for row in case.projection["members"] if row["instance_id"] == "a_second")
        self.assertEqual(member["shape"]["parts"][0]["size_mm"], [4, 4, 4])
        self.assertEqual(member["transform"]["translation_mm"], [0, 0, 5])

        first = components.resolve_component({"provider_id": "toy_registered", "design": {"width_mm": 2}})
        second = components.resolve_component({"provider_id": "toy_other", "design": {"width_mm": 4}})
        bad = copy.deepcopy(composition)
        bad["connections"][0]["downstream"]["port_id"] = "missing"
        with self.assertRaisesRegex(ContractError, "omits mechanical port"):
            assembly.assemble(bad, {"z_first": first, "a_second": second})
        geometry = case.model.document["geometry"]["frontend_geometry"]
        numerics = dict(representation="neutral_world_collision", domain=geometry["domain"],
                        pitch_mm=geometry["pitch_mm"], boundary="grounded_faces",
                        metal_witnesses=geometry["metal_witnesses"], void_witnesses=geometry["void_witnesses"])
        with self.assertRaisesRegex(ValueError, "native_zero_neumann"):
            compile_geometry(case.assembly, numerics=numerics)
