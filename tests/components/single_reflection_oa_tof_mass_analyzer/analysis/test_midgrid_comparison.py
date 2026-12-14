"""Ordinary Store publication for a serial OA scientific point table."""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
import copy
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest import mock

from msplatform.applications import oa_midgrid_comparison as app
from msplatform.contracts.machine_contracts import load_json, sha256
from msplatform.results.oa_midgrid_selection import read_selection_receipt
from msplatform.storage import ArtifactStore


REPO_ROOT = Path(__file__).resolve().parents[4]
HISTORICAL_TABLE = REPO_ROOT / "docs/history/projects/single_reflection_oa_tof_mass_analyzer/frozen_inputs/experiment_campaign.json"
LABEL = "20261203_120000__test__cross__midgrid-comparison"


@contextmanager
def authorized_table():
    with tempfile.TemporaryDirectory(prefix="midgrid-table-test-") as directory:
        root = Path(directory)
        request = load_json(app.PROJECT_ROOT / "config/requests/reflectron_midgrid_structural_campaign.json")
        request.update(schema_version=2, status="approved", approval=dict(approved_by="test_owner", approved_on="2026-07-31"))
        request.pop("evidence_level", None)
        request_path = root / "request.json"
        request_path.write_text(json.dumps(request), encoding="utf-8")
        science = load_json(app.PROJECT_ROOT / "config/modes/design_parameters.json")
        science["current_validated_extent"]["nonzero_design_variables"] = ["reflectron_midgrid_voltage"]
        science_path = root / "science.json"
        science_path.write_text(json.dumps(science), encoding="utf-8")
        table = load_json(HISTORICAL_TABLE)
        table.update(schema_version=1, role="oa_midgrid_point_table", table_id="midgrid_fixture",
                     status="authorized", execution_authorized=True, preregistered_before_run=True)
        table.pop("campaign_id")
        table.pop("execution_profile")
        table["authorities"].pop("candidate_workflow")
        table["authorities"].pop("candidate_runtime")
        table["base_request"] = dict(path=request_path.name, sha256=sha256(request_path))
        table["authorities"]["science_profile"] = dict(path=science_path.name, sha256=sha256(science_path))
        table["authorities"]["solver_numerics"]["path"] = "config/solver_numerics.json"
        for record in table["authorities"].values():
            target = root / record["path"]
            if target != science_path:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes((app.PROJECT_ROOT / record["path"]).read_bytes())
            record["sha256"] = sha256(target)
        for axis in table["allowed_variation_axes"]:
            axis["derivation_direction"] = "point_input_to_compiler_derived_fields"
        table["points"] = [dict(sequence=row["sequence"], point_id=row["experiment_id"],
            run_label=row["authorized_run_id"], variation_values=row["variation_values"]) for row in table.pop("experiments")]
        path = root / "table.json"
        path.write_text(json.dumps(table), encoding="utf-8")
        with mock.patch.object(app, "PROJECT_ROOT", root):
            yield path, table


def result(status="success", *, partial=False):
    products = {name: dict(fixture_native_product=name) for name in app.PRODUCT_KINDS}
    if partial:
        products = {"comsol_solution": products["comsol_solution"]}
    return dict(status=status, assessment="structural_comparison", performance_claim_allowed=False, products=products)


class MidgridComparisonTests(unittest.TestCase):
    def evaluate(self, path, store, callback, **kwargs):
        return app.evaluate_midgrid_table(path, LABEL, artifact_store=store,
            budget_bytes=8_000_000, science_root=REPO_ROOT, submit_point=callback, **kwargs)

    def test_selected_point_uses_store_and_relative_frozen_inputs(self):
        installed_project = app.PROJECT_ROOT
        with authorized_table() as (path, table), tempfile.TemporaryDirectory() as directory:
            self.assertFalse(path.is_relative_to(installed_project))
            self.assertEqual(app._project_file(table["base_request"], "base request").parent, path.parent)
            store = ArtifactStore(Path(directory) / "store")
            original = path.read_bytes()
            calls = []
            def submit(request, label, **kwargs):
                calls.append((request, label, kwargs))
                self.assertEqual(kwargs["point_table"].read_bytes(), original)
                selected = load_json(kwargs["point_selection"])
                self.assertEqual(selected["role"], "oa_midgrid_point_selection")
                self.assertEqual(selected["request"]["path"], "design_request.json")
                self.assertEqual(selected["point_id"], table["points"][1]["point_id"])
                self.assertTrue(request.is_relative_to(store.root / "work"))
                self.assertEqual(kwargs["existing_products"], {})
                return result()
            summary_path, summary = self.evaluate(path, store, submit, point_id=table["points"][1]["point_id"])
            self.assertEqual(len(calls), 1)
            self.assertEqual(summary["status"], "success")
            self.assertEqual(store.run_status(summary["comparison_run_id"])["execution_status"], "succeeded")
            self.assertEqual(store.inspect_run(summary["comparison_run_id"]), summary_path.parent)
            self.assertFalse(Path(summary["source_table"]["path"]).is_absolute())
            self.assertFalse(list(store.root.glob("selection_receipts")))
            self.assertEqual(list((store.root / "work").iterdir()), [])
            self.assertEqual(path.read_bytes(), original)
            with mock.patch("msplatform.results.artifacts.open_artifact", return_value=SimpleNamespace(producer={"status": "success"})):
                self.assertEqual(app.inspect_midgrid_comparison(store, summary["comparison_run_id"]), summary)
            self.assertTrue(all(not Path(row["selection"]["path"]).is_absolute() for row in summary["rows"]))

    def test_failure_retains_upstream_and_stops_following_rows(self):
        with authorized_table() as (path, _), tempfile.TemporaryDirectory() as directory:
            store = ArtifactStore(Path(directory) / "store")
            callback = mock.Mock(return_value=result("failed", partial=True))
            published, summary = self.evaluate(path, store, callback, run_all=True)
            self.assertEqual(callback.call_count, 1)
            self.assertEqual(summary["status"], "failed")
            self.assertEqual(set(summary["rows"][0]["products"]), {"comsol_solution"})
            self.assertEqual(summary["rows"][1]["status"], "not_started_due_to_prior_failure")
            self.assertEqual(store.run_status(summary["comparison_run_id"])["execution_status"], "failed")
            self.assertTrue(published.is_file())
            with mock.patch("msplatform.results.artifacts.open_artifact", return_value=SimpleNamespace(producer={"status": "success"})):
                app.inspect_midgrid_comparison(store, summary["comparison_run_id"])

    def test_cancellation_publishes_original_status_and_preserves_partial_products(self):
        with authorized_table() as (path, _), tempfile.TemporaryDirectory() as directory:
            store = ArtifactStore(Path(directory) / "store")
            cancellation = KeyboardInterrupt("fixture cancellation")
            cancellation.published_products = result(partial=True)["products"]
            callback = mock.Mock(side_effect=cancellation)
            with self.assertRaises(KeyboardInterrupt) as caught:
                self.evaluate(path, store, callback, run_all=True)
            self.assertEqual(callback.call_count, 1)
            summary = load_json(caught.exception.comparison_summary)
            self.assertEqual(summary["status"], "cancelled")
            self.assertEqual(summary["rows"][0]["products"], cancellation.published_products)
            self.assertEqual(summary["rows"][1]["status"], "not_started_due_to_cancellation")
            self.assertEqual(store.run_status(summary["comparison_run_id"])["execution_status"], "cancelled")

    def test_all_rows_validate_before_any_dispatch(self):
        with authorized_table() as (path, table), tempfile.TemporaryDirectory() as directory:
            table["points"][1]["variation_values"][0]["value"] = 1599.0
            path.write_text(json.dumps(table), encoding="utf-8")
            callback = mock.Mock()
            with self.assertRaisesRegex(ValueError, "invalid value"):
                self.evaluate(path, ArtifactStore(Path(directory) / "store"), callback,
                              point_id=table["points"][0]["point_id"])
            callback.assert_not_called()

    def test_full_table_compilation_failure_dispatches_nothing_and_is_preserved(self):
        with authorized_table() as (path, _), tempfile.TemporaryDirectory() as directory:
            store = ArtifactStore(Path(directory) / "store")
            callback = mock.Mock()
            real = app.compile_approved_design
            calls = []
            def compile_design(*args, **kwargs):
                calls.append(args[0])
                if len(calls) == 2:
                    raise ValueError("second row compiler fixture")
                return real(*args, **kwargs)
            with mock.patch.object(app, "compile_approved_design", side_effect=compile_design):
                with self.assertRaisesRegex(ValueError, "second row compiler") as caught:
                    self.evaluate(path, store, callback, run_all=True)
            callback.assert_not_called()
            summary = load_json(caught.exception.comparison_summary)
            self.assertEqual(summary["status"], "failed")
            self.assertTrue((caught.exception.comparison_summary.parent / "inputs/point_table.json").is_file())

    def test_exact_partial_references_reach_single_point_owner_without_resubmitting_in_parent(self):
        with authorized_table() as (path, table), tempfile.TemporaryDirectory() as directory:
            store = ArtifactStore(Path(directory) / "store")
            first = mock.Mock(return_value=result("failed", partial=True))
            _, previous = self.evaluate(path, store, first, point_id=table["points"][0]["point_id"])
            callback = mock.Mock(return_value=result())
            with mock.patch("msplatform.results.artifacts.open_artifact", return_value=SimpleNamespace(producer={"status": "success"})), \
                    mock.patch("msplatform.execution.native_source_guard.guard_native_source", side_effect=lambda *a, **k: nullcontext()):
                _, summary = self.evaluate(path, store, callback, point_id=table["points"][0]["point_id"],
                    existing_comparison=previous["comparison_run_id"])
            callback.assert_called_once()
            self.assertEqual(callback.call_args.kwargs["existing_products"], previous["rows"][0]["products"])
            self.assertEqual(summary["rows"][0]["reused_from"]["comparison_run_id"], previous["comparison_run_id"])

    def test_existing_comparison_wrong_table_or_seed_refuses_before_dispatch(self):
        for mutation in ("table_id", "seed", "point"):
            with self.subTest(mutation=mutation), authorized_table() as (path, table), tempfile.TemporaryDirectory() as directory:
                store = ArtifactStore(Path(directory) / "store")
                _, previous = self.evaluate(path, store, mock.Mock(return_value=result()), run_all=True)
                changed = copy.deepcopy(table)
                if mutation == "table_id":
                    changed["table_id"] += "_other"
                elif mutation == "seed":
                    changed["fixed_runtime_bindings"]["particle_source_seed"] += 1
                else:
                    changed["points"][0]["point_id"] += "_other"
                path.write_text(json.dumps(changed), encoding="utf-8")
                callback = mock.Mock()
                with mock.patch("msplatform.results.artifacts.open_artifact", return_value=SimpleNamespace(producer={"status": "success"})):
                    with self.assertRaisesRegex(ValueError, "different frozen table identity"):
                        self.evaluate(path, store, callback, run_all=True, existing_comparison=previous["comparison_run_id"])
                callback.assert_not_called()

    def test_existing_comparison_wrong_selected_rows_refuses_before_dispatch(self):
        with authorized_table() as (path, table), tempfile.TemporaryDirectory() as directory:
            store = ArtifactStore(Path(directory) / "store")
            _, previous = self.evaluate(path, store, mock.Mock(return_value=result()),
                point_id=table["points"][0]["point_id"])
            callback = mock.Mock()
            with mock.patch("msplatform.results.artifacts.open_artifact", return_value=SimpleNamespace(producer={"status": "success"})):
                with self.assertRaisesRegex(ValueError, "different selected points"):
                    self.evaluate(path, store, callback, run_all=True,
                        existing_comparison=previous["comparison_run_id"])
            callback.assert_not_called()

    def test_cold_read_rejects_modified_archive_without_running_any_child(self):
        with authorized_table() as (path, _), tempfile.TemporaryDirectory() as directory:
            store = ArtifactStore(Path(directory) / "store")
            published, summary = self.evaluate(path, store, mock.Mock(return_value=result()), run_all=True)
            row = published.parent / summary["rows"][0]["selection"]["path"]
            row.write_bytes(row.read_bytes() + b" ")
            with mock.patch("msplatform.results.artifacts.open_artifact", side_effect=AssertionError("must reject Store payload first")):
                with self.assertRaisesRegex(ValueError, "incomplete or modified"):
                    app.inspect_midgrid_comparison(store, summary["comparison_run_id"])

    def test_current_entry_rejects_historical_role_before_authority_lookup(self):
        with mock.patch.object(app, "_project_file") as lookup:
            with self.assertRaises(ValueError):
                app.validate_midgrid_table(HISTORICAL_TABLE, require_authorized=True)
        lookup.assert_not_called()

    def test_historical_reader_does_not_accept_current_store_summary(self):
        with authorized_table() as (path, _), tempfile.TemporaryDirectory() as directory:
            store = ArtifactStore(Path(directory) / "store")
            published, _ = self.evaluate(path, store, mock.Mock(return_value=result()), run_all=True)
            with self.assertRaisesRegex(ValueError, "historical"):
                read_selection_receipt(published)


if __name__ == "__main__":
    unittest.main()
