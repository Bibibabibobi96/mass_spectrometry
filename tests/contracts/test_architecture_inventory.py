"""D0 inventory completeness and direct-caller regression checks."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from tools.repository.build_architecture_inventory import (
    DEFAULT_OUTPUT,
    REQUIRED_FIELDS,
    build_inventory,
    python_consumers,
    selected_paths,
    serialized,
)


class ArchitectureInventoryTests(unittest.TestCase):
    def test_current_inventory_is_complete_fresh_and_has_actionable_owners(self) -> None:
        document = build_inventory()
        self.assertGreater(document["scope"]["inventory_items"], 1000)
        self.assertEqual(set(document["items"][0]), REQUIRED_FIELDS)
        paths = [item["path"] for item in document["items"]]
        self.assertEqual(len(paths), len(set(paths)))
        self.assertIn("tools/repository/build_architecture_inventory.py", paths)
        self.assertTrue(all(item["target"] and item["disposition"] for item in document["items"]))
        self.assertTrue(all(item["verification"]["status"] for item in document["items"]))
        self.assertTrue(DEFAULT_OUTPUT.is_file())
        self.assertEqual(DEFAULT_OUTPUT.read_text(encoding="utf-8"), serialized(document))

    def test_seed_retirement_and_constant_units_are_explicit(self) -> None:
        items = {item["path"]: item for item in build_inventory()["items"]}
        tracing = items["src/msplatform/backends/simion/tracing_execution.py"]
        self.assertIn("deleted state_relaunch", tracing["disposition"])
        self.assertIn("retain continuous", tracing["disposition"])
        theory = items["src/msplatform/components/orthogonal_accelerator/accelerator_time_focus.py"]
        self.assertIn("repository authority", theory["disposition"])
        self.assertNotIn("src/msplatform/components/single_reflection_oa_tof/provider.py", items)

    def test_relative_package_import_and_production_test_script_are_consumers(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, text in {
                "src/msplatform/p/__init__.py": "from .implementation import run\n",
                "src/msplatform/p/implementation.py": "def run(): return 1\n",
                "src/msplatform/producer.py": "value = 'tests/support/payload.py'\n",
                "tests/support/payload.py": "value = 1\n",
            }.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
            paths = ["src/msplatform/p/__init__.py", "src/msplatform/p/implementation.py"]
            consumers = python_consumers(root, paths)
            self.assertEqual(consumers[paths[1]], [paths[0]])
            (root / "pyproject.toml").write_text(
                '[tool.setuptools]\n[tool.setuptools.package-data]\n', encoding="utf-8")
            tracked = paths + ["src/msplatform/producer.py", "tests/support/payload.py"]
            self.assertIn("tests/support/payload.py", selected_paths(root, tracked))

    def test_project_registry_has_real_python_powershell_and_compiler_consumers(self) -> None:
        items = {item["path"]: item for item in build_inventory()["items"]}
        consumers = set(items["config/project_registry.json"]["consumers"])
        expected = {
            "src/msplatform/workflows/design_request.py",
            "src/msplatform/workflows/rf_design_profiles.py",
            "src/msplatform/workflows/oa_tof_design/science_paths.py",
            "src/msplatform/workflows/resources/run_round_rod_field_screen.ps1",
            "tools/repository/build_project_registry.py",
            "tools/repository/compile_execution_plan.py",
            "tools/repository/plan_design_request.py",
        }
        self.assertTrue(expected <= consumers, sorted(expected - consumers))

    def test_binary_package_members_and_historical_costs_are_explicit(self) -> None:
        document = build_inventory()
        items = {item["path"]: item for item in document["items"]}
        binary = items["src/msplatform/adapters/simion/resources/1_instance_seed.iob"]
        self.assertIn("binary native resource", binary["responsibility"])
        direct = items["src/msplatform/components/rf_multipole/config/design_profiles.json"]
        nested = items["src/msplatform/components/rf_multipole/config/sources/rf_multipole_family_mother_sample_v1.json"]
        self.assertIn("msplatform.components.rf_multipole", direct["review"]["package_providers"])
        self.assertIn("msplatform.components.rf_multipole", nested["review"]["package_providers"])
        research = {"research/reference_field_response/requests.toml",
                    "research/reference_injection_velocity/requests.toml"}
        for path in research:
            self.assertEqual(items[path]["relation"], "author_input_selection")
            self.assertIn("src/msplatform/compute/inputs.py", items[path]["consumers"])
        self.assertTrue(research <= set(items["recipes/reference/uniform_e.toml"]["consumers"]))
        costs = document["verification_cost_baseline"]
        self.assertEqual(costs["evidence_kind"], "historical_C_final_not_rerun_in_D0")
        self.assertEqual(costs["combined_full_gate_outer_wall_s"], 11211.299)
        self.assertEqual({row["conclusion"] for row in costs["current_ci_at_d0_head"]}, {"failure", "success"})


if __name__ == "__main__":
    unittest.main()
