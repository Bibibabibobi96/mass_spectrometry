"""Theory-first configuration and automatic pipeline regression tests."""

from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from msplatform.contracts.machine_contracts import load_json
from msplatform.assembly.models.oa_tof import (
    ideal_acceptance_design, ideal_acceptance_density, ideal_acceptance_linear_design,
)
from msplatform.assembly.models.oa_tof import ideal_acceptance_experiment
from msplatform.applications import oa_ideal_acceptance as workflow
from msplatform.storage import ArtifactStore


from tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_support.ideal_source_workflow import (
    copy_input_root, make_context, owned_workflow_environment, retained_workspace,
)

PROJECT_ROOT = Path(__file__).resolve().parents[4] / "src/msplatform/components/single_reflection_oa_tof"
REPO_ROOT = Path(__file__).resolve().parents[4]


class AcceptanceWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.config = load_json(PROJECT_ROOT / "config/experiments/ideal_acceptance_theory.json")

    def _assert_real_scientific_owner(self, result: Path) -> None:
        self.assertEqual(load_json(result / "run_manifest.json")["status"], "success")
        completion = load_json(result / "results/execution_completion.json")
        operations = completion["writer_completion"]["operations"]
        self.assertEqual([row["operation_id"] for row in operations], ["scientific_analysis"])
        self.assertEqual(operations[0]["observation"]["returncode"], 0)
        self.assertGreater(operations[0]["observation"]["process_id"], 0)
        origins = [json.loads(line.split("OA_TOF_WORKER_ORIGIN=", 1)[1])
                   for line in (result / "logs/scientific_module.stdout.log").read_text(encoding="utf-8").splitlines()
                   if line.startswith("OA_TOF_WORKER_ORIGIN=")]
        self.assertGreaterEqual(len({row["pid"] for row in origins}), 2)
        selected = (result / "inputs/analysis_code").resolve()
        self.assertTrue(all(Path(path).resolve().is_relative_to(selected)
                            for row in origins for path in row["modules"].values()))

    def test_ideal_tables_round_trip_and_reject_bad_identity(self):
        from msplatform.io.manifest_records import file_record
        from msplatform.results.oa_ideal_source import open_ideal_table, write_ideal_table

        examples = {
            "equations": [("theory_000001", 2.5, 1.5, .75, None, "REJECTED", "no root")],
            "population-density": [(1.0, .25, 100.0, .5)],
            "particles": [(i, 1.25, 2.5, "arrived", None if i == 0 else .125) for i in range(5000)],
        }
        with tempfile.TemporaryDirectory() as root:
            for name, rows in examples.items():
                path = Path(root) / (name + ".parquet")
                write_ideal_table(path, name, rows)
                record = file_record(path)
                with open_ideal_table(record, name) as (schema, batches):
                    actual = [tuple(row[key] for key in schema.names)
                              for batch in batches for row in batch.to_pylist()]
                self.assertEqual(actual, rows)
                with self.assertRaises(ValueError):
                    with open_ideal_table(record, "wrong"):
                        pass
                bad = dict(record, sha256="0" * 64)
                with self.assertRaises(ValueError):
                    with open_ideal_table(bad, name):
                        pass
            empty = Path(root) / "empty.parquet"
            write_ideal_table(empty, "particles", [])
            with open_ideal_table(file_record(empty), "particles") as (schema, batches):
                self.assertEqual(schema.names[0], "particle_id")
                self.assertEqual(sum(batch.num_rows for batch in batches), 0)

    def test_declared_domain_and_unknown_fields(self):
        workflow.validate_theory_config(self.config)
        for key, value in (("extra", 1), ("full_widths_mm", [2.8, 2.8]), ("minimum_resolution", -1)):
            invalid = copy.deepcopy(self.config)
            invalid[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                workflow.validate_theory_config(invalid)

    def test_parallel_worker_cap_is_execution_only_and_bounded(self):
        with patch.object(workflow.os, "cpu_count", return_value=32):
            self.assertEqual(workflow._resolve_parallel_workers(None, 12), 8)
            self.assertEqual(workflow._resolve_parallel_workers(2, 12), 2)
            self.assertEqual(workflow._resolve_parallel_workers(20, 3), 3)
        with self.assertRaises(ValueError):
            workflow._resolve_parallel_workers(0, 1)

    def test_single_candidate_automatic_end_to_end(self):
        self.config["design"].update(field1_v_per_mm=[250/3.25], center_to_grid1_mm=[3.25-1.498375640839315],
            grid2_voltage_fraction=[0.868348002459428], reflectron_stage1_energy_fraction=[1701.7426470174573/2000],
            selected_per_width=1)
        self.config["full_widths_mm"] = [2.8]
        self.config["numerics"].update(position_order=8, residual_order=4, population_orders=[[8, 8], [16, 16]])
        self.config["numerics"]["population_resolution_relative_tolerance"] = .9
        self.config["sampling"] = {"particle_count": 64, "replicate_count": 1}
        with retained_workspace() as root:
            input_root = copy_input_root(PROJECT_ROOT, root / "author-inputs")
            context = make_context(root / "study")
            store = ArtifactStore(root / "store")
            config_path = root / "experiment.json"
            config_path.write_text(json.dumps(self.config), encoding="utf-8")
            with owned_workflow_environment(), contextlib.redirect_stdout(io.StringIO()):
                managed = workflow.execute_theory(config_path, seed=41, run_id="20260827_210001__analysis__python__theory-test",
                                        input_root=input_root, context=context, max_workers=2,
                                        resume_from=None, artifact_store=store)
            result = Path(managed["run_directory"])
            self.assertEqual(store.inspect_run(managed["store_run_id"]), Path(managed["store_run_path"]))
            summary = load_json(result / "summary.json")
            self.assertEqual(summary["status"], "success", summary)
            self.assertGreaterEqual(summary["completed_confirmations"], 1)
            self.assertFalse(summary["global_maximum_proved"])
            self.assertNotIn("formal_gate_passed", summary)
            self.assertTrue((result / "results/all_theory_equations.parquet").is_file())
            selected = load_json(result / "results/screened_designs.json")
            self.assertEqual(len(selected["2.8"]), 1)
            self.assertFalse(selected["2.8"][0]["theory"]["particle_peak_optimization_performed"])
            self.assertGreaterEqual(len(list((result / "results").glob("*__seed41.parquet"))), 1)
            receipt = load_json(result / "run_config.json")["scientific_execution"]
            self.assertEqual(receipt["requested_max_workers"], 2)
            self.assertFalse(receipt["scientific_inputs_changed"])
            self._assert_real_scientific_owner(result)
            selected_sources = {
                "ideal_acceptance_design": ideal_acceptance_design,
                "ideal_acceptance_linear_design": ideal_acceptance_linear_design,
                "ideal_acceptance_experiment": ideal_acceptance_experiment,
            }
            frozen_config = load_json(result / "run_config.json")
            for role, module in selected_sources.items():
                with self.subTest(source_role=role):
                    source = Path(module.__file__).resolve()
                    frozen = Path(frozen_config["inputs"][role])
                    source_bytes = source.read_bytes()
                    self.assertEqual(frozen.parent, result / "inputs")
                    self.assertEqual(frozen.read_bytes(), source_bytes)
                    self.assertEqual(frozen_config["input_sha256"][role],
                                     hashlib.sha256(source_bytes).hexdigest().upper())

    def test_fixed_length_and_direct_density_end_to_end(self):
        config = load_json(PROJECT_ROOT / "config/experiments/ideal_acceptance_fixed_length.json")
        config["design"].update(field1_v_per_mm=[250/3.25], center_to_grid1_mm=[2.5],
            grid2_voltage_fraction=[.975], reflectron_stage1_energy_fraction=[v/2000 for v in range(1800, 1901, 5)])
        config["full_widths_mm"] = [3.0]
        config["numerics"].update(position_order=8, residual_order=4, population_orders=[[8, 201], [16, 401]])
        config["numerics"]["population_resolution_relative_tolerance"] = .9
        config["sampling"] = {"particle_count": 64, "replicate_count": 1}
        with retained_workspace() as root:
            input_root = copy_input_root(PROJECT_ROOT, root / "author-inputs")
            context = make_context(root / "study")
            store = ArtifactStore(root / "store")
            config_path = root / "experiment.json"
            config_path.write_text(json.dumps(config), encoding="utf-8")
            with owned_workflow_environment(), contextlib.redirect_stdout(io.StringIO()):
                managed = workflow.execute_theory(config_path, seed=41, run_id="20260827_210002__analysis__python__theory-test",
                                        input_root=input_root, context=context, resume_from=None, artifact_store=store)
            result = Path(managed["run_directory"])
            self.assertEqual(store.inspect_run(managed["store_run_id"]), Path(managed["store_run_path"]))
            summary = load_json(result / "summary.json")
            self.assertEqual(summary["status"], "success", summary)
            self.assertEqual(summary["completed_confirmations"], 1)
            selected = load_json(result / "results/screened_designs.json")["3.0"][0]
            self.assertAlmostEqual(sum(selected["theory"]["zone_lengths_mm"]), 20.25, places=6)
            report = load_json(result / "results" / (selected["design_id"]+"__w3.json"))
            self.assertEqual(report["population"][-1]["method"], "exact_population_pushforward")
            self.assertGreater(report["population"][-1]["resolution_mass"], 25000)
            self.assertEqual(len(list((result / "results").glob("*__population*.parquet"))), 2)
            self.assertFalse(list((result / "results").glob("*__screen__*__population*.parquet")))
            self._assert_real_scientific_owner(result)
            selection = load_json(result / "results/w3__selection.json")
            screened = selection["rejected_population_records"]
            self.assertTrue(screened)
            self.assertTrue(all("density_path" not in record["population"][-1] for record in screened))
            selected_sources = {
                "ideal_acceptance_design": ideal_acceptance_design,
                "ideal_acceptance_linear_design": ideal_acceptance_linear_design,
                "ideal_acceptance_density": ideal_acceptance_density,
                "ideal_acceptance_experiment": ideal_acceptance_experiment,
            }
            frozen_config = load_json(result / "run_config.json")
            for role, module in selected_sources.items():
                with self.subTest(source_role=role):
                    source = Path(module.__file__).resolve()
                    frozen = Path(frozen_config["inputs"][role])
                    source_bytes = source.read_bytes()
                    self.assertEqual(frozen.parent, result / "inputs")
                    self.assertEqual(frozen.read_bytes(), source_bytes)
                    self.assertEqual(frozen_config["input_sha256"][role],
                                     hashlib.sha256(source_bytes).hexdigest().upper())

    def test_screen_limit_applies_to_every_width(self):
        config = load_json(PROJECT_ROOT / "config/experiments/ideal_acceptance_fixed_length.json")
        config["design"].update(field1_v_per_mm=[250/3.25], center_to_grid1_mm=[2.5],
            grid2_voltage_fraction=[.975], reflectron_stage1_energy_fraction=[v/2000 for v in range(1800, 1901, 5)],
            screened_per_width=1)
        config["full_widths_mm"] = [2.8, 3.0]
        config["numerics"].update(position_order=8, residual_order=4)
        baseline = load_json(PROJECT_ROOT / config["reference_config"])
        spec = workflow.NumericalSourceSpec(**baseline["source"])
        reference = workflow._working_points(baseline)["three_zone_matched"]
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(io.StringIO()):
            selected = workflow._select(config, baseline, reference, spec, Path(directory))
        self.assertEqual(set(selected), {2.8, 3.0})
        self.assertTrue(all(len(rows) <= 1 for rows in selected.values()))


if __name__ == "__main__":
    unittest.main()
