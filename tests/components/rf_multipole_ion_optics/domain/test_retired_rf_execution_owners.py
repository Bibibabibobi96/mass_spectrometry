"""Retired RF authoring modules cannot be executed or imported by new runs."""

import importlib.util
import subprocess
import sys
import tempfile
import unittest


class RetiredRFAuthoringTests(unittest.TestCase):
    def test_retired_execution_modules_have_no_import_or_module_entry(self):
        names = (
            "rf_transport_artifacts", "rf_source_model_comparison", "rf_runtime_profiles",
            "rf_round_rod_transport", "rf_resource_budget", "rf_publication", "rf_ideal_transport",
            "rf_design_profiles", "rf_campaign_status", "rf_campaign_analysis",
        )
        with tempfile.TemporaryDirectory() as working_directory:
            for name in names:
                module = "msplatform.workflows." + name
                with self.subTest(module=module):
                    self.assertIsNone(importlib.util.find_spec(module))
                    result = subprocess.run(
                        [sys.executable, "-I", "-m", module, "--help"],
                        cwd=working_directory, capture_output=True, text=True, encoding="utf-8", timeout=15,
                    )
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("No module named", result.stderr)
