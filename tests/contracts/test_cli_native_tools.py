"""Exercise unified CLI injection and failure reporting without a solver."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.cli import main
from msplatform.storage import ArtifactStore
from msplatform.applications import rf_stationary


class NativeToolsCliTests(unittest.TestCase):
    def test_stationary_stage_receives_actual_store_and_failure_stays_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            args = ["rf-stationary", "simion-sample", "--request", "request.json",
                    "--budget", "budget.json", "--run-id", "run", "--source-id", "source",
                    "--artifact-root", str(root / "store"), "--workspace", str(root),
                    "--python", "python", "--powershell", "pwsh", "--host-state", "host",
                    "--policy", "policy", "--simion", "simion"]
            output = io.StringIO()
            with patch.object(rf_stationary, "simion_samples", return_value={
                     "status": "failed", "reason": "original scientific failure"}) as stage, \
                 redirect_stdout(output):
                self.assertEqual(main(args), 1)
            context = stage.call_args.kwargs["context"]
            self.assertEqual(context.workspace, root.resolve())
            self.assertEqual(context.tools["simion"], Path("simion").absolute())
            store = stage.call_args.kwargs["artifact_store"]
            self.assertIsInstance(store, ArtifactStore)
            self.assertEqual(store.root, (root / "store").resolve())
            self.assertEqual(json.loads(output.getvalue())["reason"], "original scientific failure")
            self.assertFalse(list(store.root.glob("runs/**/*")))

    def test_missing_store_rejects_before_producer_and_old_cli_surfaces_are_absent(self):
        errors = io.StringIO()
        args = ["rf-stationary", "simion-sample", "--request", "request.json",
                "--budget", "budget.json", "--run-id", "run", "--source-id", "source",
                "--workspace", "workspace", "--python", "python", "--powershell", "pwsh",
                "--host-state", "host", "--policy", "policy", "--simion", "simion"]
        with redirect_stderr(errors), patch.object(rf_stationary, "simion_samples") as stage:
            with self.assertRaises(SystemExit) as rejected:
                main(args)
        self.assertEqual(rejected.exception.code, 2)
        self.assertIn("required: --artifact-root", errors.getvalue())
        stage.assert_not_called()
        self.assertFalse(hasattr(rf_stationary, "main"))
        self.assertFalse(hasattr(rf_stationary, "_build_parser"))
        import importlib.util
        for name in ("msplatform.workflows.rf_stationary", "msplatform.workflows.rf_mass_filter.research"):
            with self.subTest(name=name):
                try:
                    self.assertIsNone(importlib.util.find_spec(name))
                except ModuleNotFoundError as error:
                    self.assertTrue(name.startswith(error.name + "."))

    def test_stationary_report_cannot_overwrite_its_input_or_an_existing_report(self):
        with tempfile.TemporaryDirectory() as working:
            root = Path(working)
            history = root / "recorded.json"
            history.write_bytes(b"immutable stationary source")
            args = ["rf-stationary", "compare", "--reference", str(history), "--candidate", str(history)]
            with redirect_stderr(io.StringIO()), patch("msplatform.applications.rf_stationary_samples.compare_samples") as compare:
                with self.assertRaises(SystemExit) as rejected:
                    main([*args, "--output", str(history)])
                self.assertEqual(rejected.exception.code, 2)
                compare.assert_not_called()
            self.assertEqual(history.read_bytes(), b"immutable stationary source")

    def test_stationary_samples_export_the_canonical_table_without_rewriting_it(self):
        import csv

        from msplatform.components.rf_multipole import stationary_field_sampling as science
        from msplatform.contracts.rf_stationary_samples import FIELD_OUTPUT_COLUMNS, FIELD_CASES
        from msplatform.results.rf_stationary_samples import write_stationary_field_product
        from tests.components.rf_multipole_ion_optics.domain.test_stationary_field_sampling import _resolved_design, _sampling_plan

        with tempfile.TemporaryDirectory() as working:
            root = Path(working)
            publication = root / "product"
            publication.mkdir()
            design, plan = _resolved_design(), _sampling_plan()
            points = science.generate_stationary_field_sample_rows(design, plan)
            points_path = root / "points.csv"
            science.write_stationary_field_sample_csv(points, points_path)
            authority = science.build_stationary_sampling_authority(design, plan, points, points_path=points_path, source_id="fixture")
            raw, table = root / "solver.csv", publication / "stationary_field_samples.parquet"
            fields = dict(potential_V=1.5, Ex_V_per_m=-2.25, Ey_V_per_m=0.0, Ez_V_per_m=5.75)
            with raw.open("x", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=FIELD_OUTPUT_COLUMNS)
                writer.writeheader()
                for field_case in FIELD_CASES:
                    writer.writerows(dict(point, field_case=field_case, **fields) for point in points)
            index = publication / "stationary_field_sample_validation.json"
            index.write_text(json.dumps(write_stationary_field_product({None: raw}, authority, table)), encoding="utf-8")
            before = {path: path.read_bytes() for path in (index, table, raw)}
            output = root / "stationary.csv"
            args = ["results", "export-csv", "--kind", "rf-stationary-samples", "--reference", str(index), "--output", str(output)]
            with redirect_stdout(io.StringIO()), patch("msplatform.results.export._BATCH_SIZE", 2):
                self.assertEqual(main(args), 0)
            with output.open(encoding="utf-8", newline="") as stream:
                records = list(csv.DictReader(stream))
            self.assertEqual(len(records), len(FIELD_CASES) * len(points))
            self.assertEqual(tuple(records[0]), FIELD_OUTPUT_COLUMNS)
            for record, (field_case, point) in zip(records, ((case, point) for case in FIELD_CASES for point in points), strict=True):
                self.assertEqual((record["sample_id"], record["region"], record["field_case"]), (point["sample_id"], point["region"], field_case))
                for name in ("x_mm", "y_mm", "z_mm", *fields):
                    self.assertEqual(float(record[name]), float((point | fields)[name]))
            original = output.read_bytes()
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as rejected:
                main(args)
            self.assertEqual(rejected.exception.code, 2)
            self.assertEqual(output.read_bytes(), original)
            self.assertEqual({path: path.read_bytes() for path in before}, before)

    def test_tracing_controls_use_strict_json_and_reach_public_dispatch(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "tracing.json"
            controls = {"unit_size": 1, "dispatch_profiles": ["small_native"]}
            path.write_text(json.dumps(controls), encoding="utf-8")
            args = ["run", "recipe.toml", "--artifact-root", str(Path(directory) / "store"),
                    "--tracing-execution", str(path)]
            with patch("msplatform.compute.trace_input.calculate_trace_input", return_value={}) as run, \
                 redirect_stdout(io.StringIO()):
                self.assertEqual(main(args), 0)
            self.assertEqual(run.call_args.kwargs["tracing_execution"], controls)
            for invalid in ('{"unit_size":1,"unit_size":2}', '[1]', '{"unit_size":NaN}'):
                with self.subTest(invalid=invalid):
                    path.write_text(invalid, encoding="utf-8")
                    with patch("msplatform.compute.trace_input.calculate_trace_input") as run, \
                         redirect_stderr(io.StringIO()):
                        with self.assertRaises(SystemExit) as rejected:
                            main(args)
                    self.assertEqual(rejected.exception.code, 2)
                    run.assert_not_called()
            with patch("msplatform.compute.trace_input.calculate_trace_input") as run, \
                 redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as rejected:
                    main(["run", "recipe.toml", "--artifact-root", str(Path(directory) / "store"),
                          "--tracking-execution", str(path)])
            self.assertEqual(rejected.exception.code, 2)
            run.assert_not_called()

    def test_public_run_keeps_interrupted_execution_unsuccessful(self):
        with patch("msplatform.compute.trace_input.calculate_trace_input", return_value={
                "summary": {"execution_status": "interrupted"}}), redirect_stdout(io.StringIO()):
            self.assertEqual(main(["run", "recipe.toml", "--artifact-root", "store"]), 1)

    def test_store_recovery_status_is_returned_and_l1_specific_recovery_is_absent(self):
        with tempfile.TemporaryDirectory() as directory:
            args = ["recover-store-stage", "--store-run-id", "original", "--artifact-root", directory,
                    "--project", "rf_multipole_ion_optics", "--mode", "mass_filter_reference"]
            for state, expected in (("failed", 1), ("succeeded", 0)):
                with self.subTest(state=state), patch("msplatform.execution.owner.recover_store_stage", return_value={
                        "stage": None, "run": {"execution_status": state}}) as recovery, redirect_stdout(io.StringIO()):
                    self.assertEqual(main(args), expected)
                self.assertEqual(recovery.call_args.kwargs["store_run_id"], "original")
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as rejected:
                main(["rf-mass-filter-l1", "--resume-finalization"])
            self.assertEqual(rejected.exception.code, 2)

    def test_unified_cli_executes_real_contract_and_old_alias_is_absent(self):
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(["rf-mass-filter-l1", "--check-contract"]), 0)
        self.assertIn("QUADRUPOLE_MASS_FILTER_L1_CONTRACT=PASS", output.getvalue())
        errors = io.StringIO()
        with redirect_stderr(errors), self.assertRaises(SystemExit) as rejected:
            main(["rf-filter-research", "--check-contract"])
        self.assertEqual(rejected.exception.code, 2)
        self.assertIn("invalid choice", errors.getvalue())


if __name__ == "__main__":
    unittest.main()
