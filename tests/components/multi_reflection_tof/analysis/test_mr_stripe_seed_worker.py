"""Private Stripe package dispatch uses the existing frozen Store action inputs."""
from __future__ import annotations
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from msplatform.applications import mr_stripe_seed as worker

class StripeWorkerTests(unittest.TestCase):
    def package(self, root, inputs):
        config = root / "run_config.json"
        config.write_text(json.dumps({"run_id": "stripe-fixture", "inputs": inputs}), encoding="utf-8")
        package = root / "package.json"
        package.write_text(json.dumps({"schema_version": 1, "role": "mr_action_inputs", "run_id": "stripe-fixture", "run_config": str(config), "summary": str(root / "summary.json"), "parameters": {"AcceleratorGeometryProfileId": "selected"}}), encoding="utf-8")
        return package

    def test_exact_k_uses_frozen_sources_and_geometry(self):
        with tempfile.TemporaryDirectory() as text:
            root = Path(text)
            package = self.package(root, {"parent_exact_k_run_manifest": str(root / "parent.json"), "physical_model": str(root / "physical.json"), "accelerator_component_contract": str(root / "oa.json")})
            authority = object()
            with patch.object(worker, "read_current_physical_model") as model, patch.object(worker, "read_accelerator_geometry_authority", return_value=authority) as geometry, patch.object(worker, "build_operating_seed_report_from_exact_k", return_value={"status": "fixture", "value": 4.25}) as solve:
                result = worker.run_worker_package(package)
            solve.assert_called_once_with(root / "parent.json", root / "physical.json", accelerator_geometry_authority=authority)
            geometry.assert_called_once_with(model.return_value.document, component_contract_path=root / "oa.json", geometry_profile_id="selected")
            self.assertEqual(json.loads((root / "summary.json").read_text()), result)

    def test_authority_is_read_only_reanalysis(self):
        with tempfile.TemporaryDirectory() as text:
            root = Path(text)
            package = self.package(root, {"parent_operating_seed_run_manifest": str(root / "parent.json")})
            with patch.object(worker, "build_parameter_authority_from_managed_seed", return_value={"status": "success"}) as read, patch.object(worker, "read_current_physical_model", side_effect=AssertionError("no geometry reconstruction")):
                worker.run_worker_package(package)
            read.assert_called_once_with(root / "parent.json")

    def test_conflicting_sources_refused_before_science_or_output(self):
        with tempfile.TemporaryDirectory() as text:
            root = Path(text)
            package = self.package(root, {"parent_operating_seed_run_manifest": "one", "parent_exact_k_run_manifest": "two"})
            with patch.object(worker, "build_parameter_authority_from_managed_seed", side_effect=AssertionError("no dispatch")):
                with self.assertRaisesRegex(ValueError, "exactly one"):
                    worker.run_worker_package(package)
            self.assertFalse((root / "summary.json").exists())

    def test_identity_refused_before_dispatch(self):
        with tempfile.TemporaryDirectory() as text:
            root = Path(text)
            package = self.package(root, {"parent_operating_seed_run_manifest": "one"})
            document = json.loads(package.read_text()); document["run_id"] = "foreign"
            package.write_text(json.dumps(document))
            with self.assertRaisesRegex(ValueError, "identity differ"):
                worker.run_worker_package(package)
            self.assertFalse((root / "summary.json").exists())

    def test_current_authority_records_reject_tamper(self):
        from msplatform.io.manifest_records import file_record
        from msplatform.results.mr_stripe_records import read_seed_authority_records
        from msplatform.contracts.machine_contracts import ModelContractError
        with tempfile.TemporaryDirectory() as text:
            root = Path(text)
            config = root / "run_config.json"; config.write_text("{}")
            model = root / "mr_physical_model_v2.json"
            source_model = Path(worker.__file__).parents[1] / "components/multi_reflection_tof/config/mr_physical_model_v2.json"
            model.write_bytes(source_model.read_bytes())
            summary = root / "summary.json"
            summary.write_text(json.dumps({"role": "mrtof_dual_stripe_paper_theory_instance_specific_operating_seed_family"}))
            manifest = root / "run_manifest.json"
            manifest.write_text(json.dumps({"schema_version": 2, "project": "multi_reflection_tof", "mode": "dual_stripe_paper_theory_instance_seed", "status": "success", "run_config": file_record(config, "required_evidence"), "inputs": {"physical_model": file_record(model, "required_evidence")}, "outputs": [file_record(summary, "required_evidence")]}))
            before = {path: path.read_bytes() for path in (config, model, summary, manifest)}
            records = read_seed_authority_records(manifest)
            self.assertEqual(records["source_contract"]["schema_version"], 2)
            self.assertEqual(before, {path: path.read_bytes() for path in before})
            model.write_text('{"changed":true}')
            with self.assertRaisesRegex(ModelContractError, "integrity failed"):
                read_seed_authority_records(manifest)

    def test_old_executable_module_is_absent(self):
        self.assertIsNone(importlib.util.find_spec("msplatform.workflows.mr_design.dual_stripe_operating_seed"))

if __name__ == "__main__":
    unittest.main()
