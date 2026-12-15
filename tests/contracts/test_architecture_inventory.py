"""D0 inventory completeness and direct-caller regression checks."""
from __future__ import annotations

from functools import cache
from pathlib import Path, PurePosixPath
import hashlib
import json
import subprocess
from types import SimpleNamespace
from unittest.mock import patch
import tempfile
import unittest

from tools.repository.build_architecture_inventory import (
    D0_SHA256,
    historical_d0_bytes,
    REQUIRED_FIELDS,
    build_inventory,
    direct_contract_tests,
    python_consumers,
    selected_paths,
)


@cache
def _observed_repository_inventory():
    return build_inventory()


class ArchitectureInventoryTests(unittest.TestCase):
    def test_current_inventory_is_complete_fresh_and_has_actionable_owners(self) -> None:
        document = _observed_repository_inventory()
        self.assertGreater(document["scope"]["inventory_items"], 1000)
        self.assertEqual(set(document["items"][0]), REQUIRED_FIELDS)
        paths = [item["path"] for item in document["items"]]
        self.assertEqual(len(paths), len(set(paths)))
        self.assertIn("tools/repository/build_architecture_inventory.py", paths)
        self.assertTrue(all(item["target"] and item["disposition"] for item in document["items"]))
        self.assertTrue(all(item["verification"]["status"] for item in document["items"]))
        # Independently enumerate the required always-in-scope production paths.
        root = Path(__file__).resolve().parents[2]
        listing = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z", "--",
                                  "src/msplatform", "tools/repository", "research", "presets", "config", "pyproject.toml"],
                                 cwd=root, check=True, capture_output=True, timeout=60).stdout
        code = {".py", ".ps1", ".lua", ".m", ".gem", ".fly2"}
        expected = set()
        for raw in listing.split(b"\0"):
            if not raw:
                continue
            name = raw.decode("utf-8")
            if not (root / name).is_file():
                continue
            suffix = PurePosixPath(name).suffix
            if ((name.startswith(("src/msplatform/", "tools/repository/")) and suffix in code | {".json"})
                    or (name.startswith(("research/", "presets/")) and suffix in {".json", ".toml"})
                    or name == "pyproject.toml"):
                expected.add(name)
        self.assertTrue(expected <= set(paths), sorted(expected - set(paths)))
        self.assertEqual(document["role"], "current_architecture_ownership_inventory")
        self.assertEqual(document["source_observation"]["input_file_count"], document["scope"]["tracked_files_considered"])
        self.assertEqual(len(document["source_observation"]["input_files_sha256"]), 64)

    def test_original_d0_is_authenticated_at_its_fixed_git_commit(self) -> None:
        raw = historical_d0_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), D0_SHA256)
        document = json.loads(raw)
        self.assertEqual(document["role"], "d0_architecture_ownership_inventory")
        self.assertEqual(document["scope"]["inventory_items"], 1424)
        self.assertEqual(document["source_observation"]["head_at_D0"], document["baseline_sha"])

    def test_binary_scientific_resources_remain_inventory_records(self) -> None:
        from tools.repository import build_architecture_inventory as inventory
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for suffix in (".parquet", ".h5", ".hdf5"):
                with self.subTest(suffix=suffix):
                    path = "calibration" + suffix
                    (root / path).write_bytes(b"PAR1\x15\x04\x15\xc0")
                    self.assertIn("binary scientific data", inventory.responsibility(root, path))
                    self.assertTrue(inventory.responsibility(root, path).endswith(path))

    def test_explicit_report_detects_changed_source_and_consumer_without_touching_d0(self) -> None:
        import sys
        from tools.repository import build_architecture_inventory as inventory
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            root, output = base / "repo", base / "report.json"
            for name, value in {
                "pyproject.toml": "[tool.setuptools]\n[tool.setuptools.package-data]\n",
                "src/msplatform/provider.py": "def run(): return 1\n",
                "src/msplatform/consumer.py": "from msplatform.provider import run\n",
            }.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(value, encoding="utf-8")
            tracked = ["pyproject.toml", "src/msplatform/provider.py", "src/msplatform/consumer.py"]
            def fake_git(command, **kwargs):
                args = command[1:]
                value = b"" if args[0] == "status" else b"a" * 40 + b"\n"
                return SimpleNamespace(stdout=value)
            def invoke(*args):
                with patch.object(sys, "argv", ["inventory", *args]):
                    return inventory.main()
            actual_build = inventory.build_inventory
            with patch.object(inventory, "REPO_ROOT", root), patch.object(inventory, "tracked_files", return_value=tracked), \
                    patch.object(inventory, "build_inventory", side_effect=lambda: actual_build(root)), \
                    patch.object(inventory.subprocess, "run", side_effect=fake_git):
                invoke("--output", str(output))
                original = output.read_bytes()
                document = json.loads(original)
                by_path = {row["path"]: row for row in document["items"]}
                self.assertIn("src/msplatform/consumer.py", by_path["src/msplatform/provider.py"]["consumers"])
                invoke("--check", "--output", str(output))
                (root / "src/msplatform/consumer.py").write_text("value = 1\n", encoding="utf-8")
                with self.assertRaisesRegex(SystemExit, "stale_or_missing"):
                    invoke("--check", "--output", str(output))
                self.assertEqual(output.read_bytes(), original)
                with self.assertRaises(FileExistsError):
                    invoke("--output", str(output))
                self.assertEqual(output.read_bytes(), original)
                with self.assertRaises(SystemExit):
                    invoke("--output", str(root / "docs/development/architecture-migration-d0-inventory.json"))
                with self.assertRaises(SystemExit):
                    invoke()
                observation = inventory.source_observation(root, tracked)
                changed = dict(observation, input_files_sha256="0" * 64)
                with patch.object(inventory, "source_observation", side_effect=[observation, changed]):
                    with self.assertRaisesRegex(ValueError, "source changed during collection"):
                        actual_build(root)

    def test_seed_retirement_and_constant_units_are_explicit(self) -> None:
        items = {item["path"]: item for item in _observed_repository_inventory()["items"]}
        tracing = items["src/msplatform/adapters/simion/tracing_execution.py"]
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
                "src/msplatform/other.py": "value = 1\n",
                "src/msplatform/producer.py": "value = 'tests/support/payload.py'\n",
                "tests/support/payload.py": "value = 1\n",
                "tests/contracts/test_implementation.py": "from msplatform.p import implementation\n",
                "tests/contracts/test_other.py": "# from msplatform import other\n",
            }.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
            paths = ["src/msplatform/p/__init__.py", "src/msplatform/p/implementation.py"]
            consumers = python_consumers(root, paths)
            self.assertEqual(consumers[paths[1]], [paths[0]])
            self.assertEqual(
                direct_contract_tests(root, [paths[1], "src/msplatform/other.py"], ["tests/contracts/"]),
                {paths[1]: ["tests/contracts/test_implementation.py"]},
            )
            (root / "pyproject.toml").write_text(
                '[tool.setuptools]\n[tool.setuptools.package-data]\n', encoding="utf-8")
            tracked = paths + ["src/msplatform/producer.py", "tests/support/payload.py"]
            self.assertIn("tests/support/payload.py", selected_paths(root, tracked))

    def test_current_owner_descriptors_are_in_scope_without_generated_index(self) -> None:
        from tools.repository.owner_contracts import descriptor_paths

        root = Path(__file__).resolve().parents[2]
        document = _observed_repository_inventory()
        items = {item["path"]: item for item in document["items"]}
        descriptors = {path.relative_to(root).as_posix() for path in descriptor_paths(root)}
        self.assertTrue(descriptors)
        for path in descriptors:
            with self.subTest(path=path):
                self.assertEqual(items[path]["scientific_owner"], PurePosixPath(path).parts[3])
        self.assertIn("tools/repository/owner_contracts.py", items)
        self.assertNotIn("config/project_registry.json", items)
        self.assertIn("src/msplatform/applications/rf_round_rod_field.py", items)
        self.assertNotIn("run_round_rod_field_screen.ps1", {Path(path).name for path in items})

    def test_platform_domains_are_not_replaced_by_leaf_filenames(self) -> None:
        items = {item["path"]: item for item in _observed_repository_inventory()["items"]}
        cases = {
            "src/msplatform/execution/owner.py": ("execution", "not_applicable_platform", "msplatform.execution"),
            "src/msplatform/storage/store.py": ("storage", "not_applicable_platform", "msplatform.storage"),
            "src/msplatform/applications/mr_field_execution.py": (
                "applications", "scientific owner requires per-file review", "msplatform.applications; execution ownership requires review"),
            "src/msplatform/compute/cad.py": (
                "compute", "scientific owner requires per-file review", "msplatform.compute; execution ownership requires review"),
        }
        for path, (target, scientific, execution) in cases.items():
            with self.subTest(path=path):
                row = items[path]
                self.assertEqual((row["target"], row["scientific_owner"], row["execution_owner"]),
                                 (target, scientific, execution))
                self.assertEqual(row["review"]["semantic_status"], "inferred_owner_requires_review")
                self.assertEqual(row["review"]["consumer_status"], "static_discovery_incomplete_requires_review")

    def test_binary_package_members_and_historical_costs_are_explicit(self) -> None:
        document = _observed_repository_inventory()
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
        self.assertTrue(research <= set(items["research/reference_trace/inputs/uniform_e.toml"]["consumers"]))
        costs = document["verification_cost_baseline"]
        self.assertEqual(costs["evidence_kind"], "historical_C_final_not_rerun_in_D0")
        self.assertEqual(costs["combined_full_gate_outer_wall_s"], 11211.299)
        self.assertEqual({row["conclusion"] for row in costs["current_ci_at_d0_head"]}, {"failure", "success"})


if __name__ == "__main__":
    unittest.main()
