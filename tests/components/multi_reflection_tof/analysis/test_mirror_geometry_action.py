"""Exercise the current managed mirror action without numerical search or native tools."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from msplatform.applications import mr_mirror_geometry as action
from msplatform.io.file_identity import file_sha256
from tests.components.multi_reflection_tof.analysis import test_mirror_l0_l1_runner as fixtures

CONTRACT = fixtures.CONTRACT


class MirrorGeometryActionTests(unittest.TestCase):
    def test_mirror_family_requires_explicit_contract_before_submission(self):
        from msplatform.inputs.mr_operations import MirrorFamilyRequest
        from msplatform.applications import mr_analysis
        with self.assertRaises(TypeError):
            MirrorFamilyRequest()
        with patch.object(mr_analysis, '_submit') as submit:
            with self.assertRaisesRegex(ValueError, 'explicit physical contract'):
                mr_analysis.mirror_family(MirrorFamilyRequest(None), context=object(), artifact_store=object())
            submit.assert_not_called()

    def test_managed_action_freezes_current_inputs_and_publishes_bound_products(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            inputs, results = root / "inputs", root / "results"
            inputs.mkdir()
            results.mkdir()
            family_path, mapping_path = fixtures.MirrorL0L1RunnerTests()._receipts(root)
            family = json.loads(family_path.read_text())
            mapping = json.loads(mapping_path.read_text())
            config = root / "run_config.json"
            config.write_text(json.dumps({"run_id": "mirror-test", "inputs": {"execution_request": "retained"}}))
            package = root / "package.json"
            package.write_text(json.dumps({
                "schema_version": 1, "role": "mr_action_inputs", "run_id": "mirror-test",
                "artifact_run_dir": str(root), "input_dir": str(inputs), "result_dir": str(results),
                "summary": str(root / "summary.json"), "run_config": str(config),
                "parameters": {"ContractPath": str(CONTRACT)},
            }))
            source_hash = file_sha256(CONTRACT)
            with patch.object(action, "search_voltage_family", return_value=family) as search, patch(
                "msplatform.components.multi_reflection_tof.mirror_family_selection.select_mapping_family", return_value=mapping
            ) as select:
                report = action.run_worker_package(package)
            search.assert_called_once_with(inputs / "physical_model.json")
            select.assert_called_once()
            self.assertIs(select.call_args.kwargs["map_jobs"], action.map_l1_family_jobs)
            self.assertEqual(report["status"], "success")
            self.assertEqual(report["role"], "mrtof_mirror_family_summary")
            self.assertEqual((inputs / "physical_model.json").read_bytes(), CONTRACT.read_bytes())
            self.assertEqual(file_sha256(CONTRACT), source_hash)
            self.assertTrue((results / "mirror_mapping_selection.json").is_file())
            self.assertEqual(json.loads(config.read_text())["inputs"]["execution_request"], "retained")
            with patch.object(action, "search_voltage_family") as repeated:
                with self.assertRaises(FileExistsError):
                    action.run_worker_package(package)
                repeated.assert_not_called()

    def test_foreign_output_is_refused_before_science(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = root / "run_config.json"
            config.write_text(json.dumps({"run_id": "mirror-test"}))
            package = root / "package.json"
            package.write_text(json.dumps({
                "schema_version": 1, "role": "mr_action_inputs", "run_id": "mirror-test",
                "artifact_run_dir": str(root), "input_dir": str(root / "inputs"),
                "result_dir": str(root / "results"), "summary": str(root.parent / "foreign.json"),
                "run_config": str(config), "parameters": {"ContractPath": str(CONTRACT)},
            }))
            with patch.object(action, "search_voltage_family") as search:
                with self.assertRaisesRegex(ValueError, "admitted run"):
                    action.run_worker_package(package)
                search.assert_not_called()

    def test_old_executable_modules_are_absent(self):
        for name in ("mirror_l0_hardware_candidate", "mirror_l0_l1_hardware_candidate", "mirror_l0_l1_run_summary"):
            self.assertIsNone(importlib.util.find_spec("msplatform.workflows.mr_design." + name))


if __name__ == "__main__":
    unittest.main()
