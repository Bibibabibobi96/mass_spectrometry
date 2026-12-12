"""Direct static text preparation preserves native wire bytes and source inputs."""
from __future__ import annotations

import copy
from importlib.resources import files
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.adapters.simion.oatof_inputs import render_resolved_lua, render_program, render_fly2
from msplatform.compute.api import calculate
from msplatform.inputs.oa_simion_inputs import SimionInputsRequest
from msplatform.applications.oa_simion_inputs import prepare_simion_inputs


class SimionInputPreparationTests(unittest.TestCase):
    def setUp(self):
        self.contract = json.loads((files("msplatform.components.single_reflection_oa_tof") /
                                    "config/resolved_geometry.json").read_text(encoding="utf-8"))
        self.template = (files("msplatform.adapters.simion") / "resources/oatof_ideal_grounded.lua").read_text(encoding="utf-8")

    def test_two_direct_designs_preserve_exact_existing_rendered_bytes_without_native(self):
        # HDF5 dependency initialization may query the Windows version, not launch a solver.
        importlib.import_module("h5py")
        for width in (self.contract["geometry_mm"]["accelerator_ring_width"], 6.):
            with self.subTest(width=width), tempfile.TemporaryDirectory() as directory:
                contract = copy.deepcopy(self.contract)
                contract["geometry_mm"]["accelerator_ring_width"] = width
                before = copy.deepcopy(contract)
                expected = {"resolved_lua": render_resolved_lua(contract),
                            "program": render_program(contract, self.template),
                            "fly2": render_fly2(contract, particle_source_seed=73)}
                with patch("subprocess.Popen", side_effect=AssertionError("static rendering must not launch software")):
                    result = calculate(SimionInputsRequest(contract, Path(directory), 73),
                                       program_template=self.template)
                self.assertEqual(contract, before)
                for key, path in result.items():
                    self.assertEqual(path.read_bytes(), expected[key].encode("utf-8"))
                self.assertEqual(len(list(Path(directory).rglob("*.*"))), 3)

    def test_invalid_seed_and_contract_leave_no_partial_package(self):
        for seed, contract in ((None, self.contract), (True, self.contract), (73, {})):
            with self.subTest(seed=seed), tempfile.TemporaryDirectory() as directory:
                output = Path(directory) / "absent"
                with self.assertRaises((ValueError, KeyError)):
                    prepare_simion_inputs(SimionInputsRequest(contract, output, seed), program_template=self.template)
                self.assertFalse(output.exists())

    def test_retired_candidate_preparer_has_no_module_or_cli(self):
        self.assertIsNone(importlib.util.find_spec("msplatform.workflows"))


if __name__ == "__main__":
    unittest.main()
