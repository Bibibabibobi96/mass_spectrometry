from __future__ import annotations

import copy
import json
import os
import sys
import inspect
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from msplatform.storage import ArtifactStore

PROJECT_ROOT = Path(__file__).resolve().parents[4] / "src/msplatform/components/single_reflection_oa_tof"
REPO_ROOT = Path(__file__).resolve().parents[4]
PWSH = shutil.which("pwsh")
import msplatform.applications.oa_radial as radial
from msplatform.results import oa_radial_history as radial_history

def managed_process_fixture(exit_code: int = 0) -> dict:
    """Synthetic protocol data; these identifiers are never real process evidence."""
    return {"schema_version": 1, "role": "repository_managed_python_completion", "software_fixture": True,
            "launcher_process_id": 101, "worker_process_id": 102, "worker_started_at_utc_ticks": 103,
            "ownership_confirmed": True, "worker_exit_confirmed": True, "launcher_exit_confirmed": True,
            "stdout_drained": True, "stderr_drained": True, "exit_code": exit_code}

class RadialRecordedResultTests(unittest.TestCase):

    def _published_comparison_index(self, root: Path, *, change=None):
        """Publish a real small Store Run; referenced case files are inert codec data.

        This fixture never grants native Stage readiness or tests PA admission.
        """
        store = ArtifactStore(root / "store")
        evidence = root / "inert-references"
        evidence.mkdir(exist_ok=True)
        references = {}
        for name in ("campaign", "layout", "prepared", "shield260.actual", "shield200.actual"):
            path = evidence / (name + ".json")
            path.write_text(json.dumps(dict(software_fixture=True, reference_name=name)), encoding="utf-8")
            references[name] = radial.file_record(path)
        summary = dict(role="oatof_radial_compaction_campaign_summary", status="success",
                       radius_screen={"shield260": {"Hit": 1000}, "shield200": {"Hit": 990}})
        document = radial_history.radial_result_index(summary=summary,
            inputs={"campaign": references["campaign"]}, recovery_context={"sources": {"native.lua": "same"}},
            layout_reference={"manifest": references["layout"], "product_id": "inert-layout-reference"},
            prepared_manifest=references["prepared"],
            case_stages={key: references[key] for key in ("shield260.actual", "shield200.actual")})
        if change is not None:
            change(document)
        work = store.new_work()
        (work / "results").mkdir()
        (work / "results/radial_result_index.json").write_text(json.dumps(document), encoding="utf-8")
        _, published = store.publish_run(work)
        return store, published, document, references

    def test_current_result_index_preserves_case_stage_references_without_aggregate_payload(self):
        with tempfile.TemporaryDirectory() as directory:
            store, published, expected, references = self._published_comparison_index(Path(directory))
            before = {Path(record["path"]): Path(record["path"]).read_bytes() for record in references.values()}
            with patch.object(radial, "guard_radial_primary_runtime") as native_guard, \
                    patch("subprocess.Popen", side_effect=AssertionError("archival reads cannot launch")) as producer:
                actual = radial_history.read_current_radial_result_index(
                    radial.file_record(published / "run_manifest.json"), inspect_run=store.inspect_run)
            self.assertEqual(actual, expected)
            self.assertEqual(actual["case_stages"], {key: references[key] for key in
                ("shield260.actual", "shield200.actual")})
            self.assertEqual(actual["prepared_manifest"], references["prepared"])
            self.assertEqual(set(path.relative_to(published).as_posix() for path in published.rglob("*") if path.is_file()),
                             {"run_manifest.json", "results/radial_result_index.json"})
            self.assertFalse((published / "cases").exists())
            self.assertEqual(before, {path: path.read_bytes() for path in before})
            native_guard.assert_not_called()
            producer.assert_not_called()

    def test_current_result_index_rejects_wrong_contract_or_store_evidence(self):
        changes = {
            "legacy_schema": lambda value: value.update(schema_version=1),
            "foreign_project": lambda value: value.update(project="another"),
            "conflicting_status": lambda value: value.update(status="failed"),
            "extra_execution_field": lambda value: value.update(private_worker="forbidden"),
            "relative_case_reference": lambda value: value["case_stages"]["shield260.actual"].update(path="relative.json"),
        }
        for arm, change in changes.items():
            with self.subTest(arm=arm), tempfile.TemporaryDirectory() as directory:
                store, published, _, _ = self._published_comparison_index(Path(directory), change=change)
                with self.assertRaises((ValueError, AssertionError)):
                    radial_history.read_current_radial_result_index(radial.file_record(published / "run_manifest.json"),
                                                                    inspect_run=store.inspect_run)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store, published, _, _ = self._published_comparison_index(root)
            manifest = radial.file_record(published / "run_manifest.json")
            with self.assertRaisesRegex(ValueError, "published Store owner"):
                radial_history.read_current_radial_result_index(manifest, inspect_run=lambda run_id: root / "foreign")
            path = published / "results/radial_result_index.json"
            frozen = path.read_bytes()
            path.write_bytes(frozen + b" ")
            with self.assertRaisesRegex(ValueError, "incomplete or modified"):
                radial_history.read_current_radial_result_index(manifest, inspect_run=store.inspect_run)

    def test_historical_author_and_index_have_no_execution_entry(self):
        """Neither archived author bytes nor a Store index can launch a new comparison."""
        import importlib
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store, published, _, _ = self._published_comparison_index(root)
            author = root / "historical-author.json"
            author.write_text('{"role":"oatof_simion_radial_compaction_campaign","status":"authorized"}', encoding="utf-8")
            before = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}
            for source in (author, published / "run_manifest.json"):
                with self.subTest(source=source.name), \
                        patch("subprocess.Popen", side_effect=AssertionError("no solver")) as solver, \
                        patch.object(store, "begin_run", side_effect=AssertionError("no Store writer")) as writer:
                    with self.assertRaises(ImportError):
                        namespace = {}
                        exec("from msplatform.applications.oa_radial import execute_radial_compaction", namespace)
                    module = importlib.import_module("msplatform.applications.oa_radial")
                    for retired in ("_source_inputs", "_prepare_execution_request", "_prepare_radial_stage",
                                    "evaluate_prepared_radial_primary", "_execute_primary_actual_flight",
                                    "_execute_radial_preparation", "_execute_campaign"):
                        self.assertFalse(hasattr(module, retired), retired)
                    solver.assert_not_called()
                    writer.assert_not_called()
            self.assertEqual(before, {path: path.read_bytes() for path in root.rglob("*") if path.is_file()})

    def test_real_radial_analysis_consumes_detector_census(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "results").mkdir()
            ion, log = root / "source.ion", root / "flight.log"
            ion.write_text("0,524,1,0,0,0,0,0,5,1,0\n" * 3, encoding="ascii")
            log.write_text("".join(
                f"TRACE: detector_crossing ion={i} t={t} x=0 y=0 z=0 r=0 zmax=4\n"
                for i, t in ((1, 9), (2, 10), (3, 11))), encoding="utf-8")
            case = {"case_root": root, "case_id": "case", "run_id": "run", "context_sha256": "fixture"}
            result = radial.analysis.analyze_flight(case, "baseline", log, ion, 3, None, False, {})
            self.assertEqual(result["diagnostics"]["HitParticleIds"], [1, 2, 3])
            self.assertEqual(result["diagnostics"]["TofTimeReference"], "particle_birth")
            self.assertFalse(result["diagnostics"]["ResolutionClaim"])
            self.assertTrue((root / "results/baseline_particles.parquet").is_file())
            from msplatform.analysis.peak_metrics import compute_peak_metrics
            import numpy as np
            expected, _ = compute_peak_metrics(np.asarray([9.0, 10.0, 11.0]), 524.0)
            self.assertEqual(result["canonical_peak_metrics"], expected)

    def test_flight_dependency_comparison_keeps_science_and_driver_identity(self) -> None:
        original = {"inputs": {"campaign": "same"}, "campaign_driver_sha256": "same",
                    "simion_sha256": "same", "python_sha256": "same", "sources": {
                        "src/msplatform/analysis/peak_metrics.py": "old", "physical.lua": "same"}}
        changed = copy.deepcopy(original)
        changed["sources"]["src/msplatform/analysis/peak_metrics.py"] = "new"
        self.assertTrue(radial_history._same_flight_dependencies(changed, original))
        for section, key in (("sources", "physical.lua"), ("inputs", "campaign")):
            altered = copy.deepcopy(changed)
            altered[section][key] = "different"
            self.assertFalse(radial_history._same_flight_dependencies(altered, original))
        typed_analysis = copy.deepcopy(original)
        typed_analysis["sources"]["src/msplatform/results/oa_radial_particles.py"] = "new"
        self.assertTrue(radial_history._same_flight_dependencies(typed_analysis, original))
        typed_analysis["sources"]["src/msplatform/results/oa_radial_particles.py"] = "changed"
        self.assertTrue(radial_history._same_flight_dependencies(typed_analysis, original))
        census = "src/msplatform/adapters/simion/detector_census.py"
        with_census = copy.deepcopy(original)
        with_census["sources"][census] = "new"
        self.assertTrue(radial_history._same_flight_dependencies(with_census, original))
        self.assertTrue(radial_history._same_flight_dependencies(original, with_census))
        with_census["sources"][census] = "changed"
        self.assertTrue(radial_history._same_flight_dependencies(with_census, original))
        for change in ("missing", "added", "changed"):
            native = copy.deepcopy(with_census)
            if change == "missing":
                del native["sources"]["physical.lua"]
            elif change == "added":
                native["sources"]["new-native.lua"] = "new"
            else:
                native["sources"]["physical.lua"] = "different"
            with self.subTest(native_change=change):
                self.assertFalse(radial_history._same_flight_dependencies(native, original))
        changed["campaign_driver_sha256"] = "different"
        self.assertFalse(radial_history._same_flight_dependencies(changed, original))

    def test_process_observation_records_native_nonzero_without_calling_it_success(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(radial, "run_observed_process", return_value=(
                    subprocess.CompletedProcess(["pwsh.exe"], 7), None)):
                result, _ = radial._observe_operation(["pwsh.exe"], cwd=root, stdout=root / "out", stderr=root / "err",
                    receipt_path=root / "operation.json", operation_id="build", resource_release_id="build", warning_seconds=1800)
            self.assertEqual(result.returncode, 7)
            self.assertEqual(radial.load_json(root / "operation.json")["operation"]["observation"],
                             {"exit_confirmed": True, "returncode": 7})

    def test_guarded_flight_consumes_native_profile_and_rejects_incomplete_owner_receipts(self) -> None:
        for arm in ("complete", "wrong_identity", "unknown_worker", "undrained_log", "worker_nonzero", "owner_nonzero"):
            with self.subTest(arm=arm), tempfile.TemporaryDirectory(prefix="radial-guard-fixture-") as directory:
                root = Path(directory)
                case_root = root / "cases/shield260"
                case = {"case_root": case_root, "simion_dir": case_root / "simion",
                        "case_id": "shield260", "run_id": root.name, "context_sha256": "A" * 64,
                        "store_capacity_session_path": root / "session.json", "_resource_release_id": "flight:0:actual"}
                radial._write_json(root / "closure.json", {"code_root": str(root / "inert-frozen-code")})
                radial._write_json(root / "run_config.json", {"inputs": {"execution_source_closure": str(root / "closure.json")}})
                receipt = {"schema_version": 2, "role": "oatof_managed_flight_process_result",
                           "run_id": root.name, "case_id": case["case_id"], "mode": "actual",
                           "context_sha256": case["context_sha256"], "native_exit_confirmed": True,
                           "native_returncode": 0, "native_peak_working_set_bytes": 4096,
                           "native_elapsed_seconds": 2.75, "software_fixture": True,
                           "managed_process_completion": managed_process_fixture()}
                if arm == "wrong_identity": receipt["case_id"] = "other"
                if arm == "unknown_worker": receipt["managed_process_completion"]["worker_exit_confirmed"] = False
                if arm == "undrained_log": receipt["managed_process_completion"]["stdout_drained"] = False
                if arm == "worker_nonzero": receipt["managed_process_completion"] = managed_process_fixture(7)

                def observe(command, **kwargs):
                    radial._write_json(case_root / "results/actual_process_result.json", receipt)
                    radial._write_json(kwargs["receipt_path"], {"operation": {
                        "operation_id": kwargs["operation_id"], "resource_release_id": kwargs["resource_release_id"],
                        "observation": {"exit_confirmed": True, "returncode": 0}}})
                    return subprocess.CompletedProcess(command, 9 if arm == "owner_nonzero" else 0), 999999

                with patch.object(radial, "frozen_source_path", return_value=str(root / "guard.ps1")), \
                        patch.object(radial, "_observe_operation", side_effect=observe):
                    if arm == "complete":
                        self.assertEqual(radial._run_guarded_flight(case, "actual", ["fixture.exe"],
                            case_root / "logs/actual.log", case_root / "logs/actual.stderr.log"), (0, 4096, 2.75))
                    else:
                        with self.assertRaises((ValueError, RuntimeError)) as caught:
                            radial._run_guarded_flight(case, "actual", ["fixture.exe"],
                                case_root / "logs/actual.log", case_root / "logs/actual.stderr.log")
                        confirmed = arm in {"worker_nonzero", "owner_nonzero"}
                        self.assertEqual(caught.exception.observed_process_exit_confirmed, confirmed)
                        observation = radial.load_json(case_root / "results/actual_native_operation.json")
                        self.assertEqual(observation["operation"]["observation"]["exit_confirmed"], confirmed)

    def test_direct_analysis_matches_cli_and_in_memory_census(self) -> None:
        with tempfile.TemporaryDirectory(prefix="radial-analysis-equivalence-") as directory:
            root = Path(directory)
            ion, log = root / "source.ion", root / "source.log"
            ion.write_text("0,524,1,0,0,0,0,0,5,1,0\n" * 3, encoding="ascii")
            log.write_text("".join(
                f"TRACE: detector_crossing ion={i} t={t} x=0 y=0 z=0 r=0 zmax=4\n"
                for i, t in ((1, 1.0), (2, 1.1))
            ), encoding="utf-8")
            native = root / "predecessor_native.json"
            radial._write_json(native, {
                "schema_version": 1, "role": "oatof_radial_compaction_native_unit", "run_id": "predecessor",
                "case_id": "case", "mode": "actual", "context_sha256": "A" * 64,
                "particle_count": 3, "trajectory_quality": 8, "native_returncode": 0, "native_splats": 3,
                "stdout": str(log), "stderr": str(root / "native.stderr"), "ion": str(ion), "resource_profile": {},
            })
            from msplatform.execution.oa_source_closure import freeze_oa_source_closure

            case_root = root / "cases/case"
            closure = root / "inputs/closure.json"
            closure.parent.mkdir()
            (root / "results").mkdir()
            (root / "store").mkdir()
            code = root / "inputs/code"
            frozen = freeze_oa_source_closure(code, root / "artifacts", science_root=REPO_ROOT,
                                              extra_source_ids=radial.EXTRA_SOURCE_IDS)
            source_ids = {row["source_id"] for row in frozen["sources"]}
            self.assertFalse({name for name in source_ids
                              if name.startswith("src/msplatform/adapters/comsol/") and not name.endswith(".py")})
            wrapper = "src/msplatform/applications/resources/run_oa_flight.ps1"
            self.assertTrue({wrapper, "src/msplatform/adapters/simion/resources/short_pa_path_support.ps1",
                             "src/msplatform/applications/oa_radial_analysis.py"} <= source_ids)
            radial._write_json(closure, frozen)
            config = root / "run_config.json"
            radial._write_json(config, {"inputs": {"execution_source_closure": str(closure)}})
            source_manifest = radial.file_record(native)
            radial._write_json(root / "inputs/execution_request.json", {
                "schema_version": 2, "role": "managed_stage_request", "action": {},
                "stage": {"run_id": root.name, "project": radial.PROJECT_ID, "mode": "simion_radial_compaction"},
                "expected_operation_ids": ["radial_analysis"],
                "payload": {"source_manifest": source_manifest, "context_sha256": "B" * 64,
                            "artifact_store_root": str(root / "store")},
            })
            bootstrap = """
from contextlib import contextmanager
from pathlib import Path
import sys
from unittest.mock import patch
code = Path(sys.argv[1]).resolve()
sys.path[:0] = [str(code / 'src'), str(code)]
from msplatform.applications import oa_radial as radial
config = Path(sys.argv[2])
root = config.parent
native = root / 'predecessor_native.json'

@contextmanager
def held_source(record, *, artifact_store):
    assert artifact_store.root == root / 'store'
    assert record == radial.file_record(native)
    yield dict(case_id='case', mode='actual', unit=radial.load_json(native),
               unit_paths=[native], particle_count=3, trajectory_quality=8,
               source_execution_status='failed', native_manifest_record=record)

with patch.object(radial, 'guard_radial_whole_unit', side_effect=held_source), \\
     patch.object(radial, '_fly') as fly, \\
     patch('msplatform.execution.host_resource_python.run_managed_python_process') as managed:
    radial._execute_radial_reanalysis(config)
fly.assert_not_called()
managed.assert_not_called()
"""
            command = [sys.executable, "-I", "-B", "-c", bootstrap, str(code), str(config)]
            wrapper_path = code / wrapper
            original = wrapper_path.read_bytes()
            for replacement in (None, bytes([original[0] ^ 1]) + original[1:]):
                if replacement is None:
                    wrapper_path.unlink()
                else:
                    wrapper_path.write_bytes(replacement)
                rejected = subprocess.run(command, cwd=root, capture_output=True, text=True, encoding="utf-8",
                                          timeout=120, check=False)
                self.assertNotEqual(rejected.returncode, 0)
                self.assertIn("frozen OA source changed: " + wrapper, rejected.stderr)
                self.assertFalse(case_root.exists())
                self.assertFalse((root / "results/radial_reused_result.json").exists())
                wrapper_path.write_bytes(original)
            subprocess.run(command, cwd=root, capture_output=True, text=True, encoding="utf-8",
                           timeout=120, check=True)
            result = radial.load_json(root / "results/radial_reused_result.json")
            self.assertEqual(result["native_fly_count"], 0)
            self.assertEqual(result["source_execution_status"], "failed")
            self.assertEqual(result["source_native_manifest"], source_manifest)
            self.assertEqual(result["context_sha256"], "B" * 64)
            self.assertEqual(radial.load_json(case_root / "results/actual_native.json")["reused_from_receipt"], str(native))
            cli = subprocess.run([
                sys.executable, "-B", "-m", "msplatform.cli",
                "oa-simion-census", "--log", str(log), "--ion-file", str(ion), "--mode", "actual",
                "--distribution", "fixedN3", "--detector-radius-mm", "40",
                "--allow-incomplete-census",
                ], cwd=Path(__file__).resolve().parents[4], capture_output=True, text=True, encoding="utf-8", check=True, timeout=120,
                env={**os.environ, "PYTHONPATH": str(REPO_ROOT / "src")})
            self.assertEqual(result["diagnostics"], json.loads(cli.stdout))
            import pandas as pd
            import pyarrow.parquet as pq
            from msplatform.applications.oa_recorded_census import analyze_simion_census
            from msplatform.inputs.oa_simion_detector import SimionDetectorAnalysisRequest
            current = analyze_simion_census(SimionDetectorAnalysisRequest(log, ion, "actual", "fixedN3", 40, True))
            pd.testing.assert_frame_equal(pq.read_table(case_root / "results/actual_particles.parquet").to_pandas(),
                                          current["particles"], check_dtype=False)
            self.assertFalse((case_root / "results/actual_particles.csv").exists())
            self.assertFalse(list(case_root.rglob("*analysis*")))

    def test_radial_typed_nulls_and_explicit_export(self):
        from msplatform.results.oa_radial_particles import open_particles
        from msplatform.applications.results_export import export_csv
        from msplatform.io.manifest_records import file_record
        import pyarrow as pa
        for crossings in (0, 2):
            with self.subTest(crossings=crossings), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                publication = root / "publication"
                (publication / "results").mkdir(parents=True)
                ion, log = root / "source.ion", root / "source.log"
                ion.write_text("0,524,1,0,0,0,0,0,5,1,0\n" * 3, encoding="ascii")
                log.write_text("".join(f"TRACE: detector_crossing ion={i} t={i} x=0 y=0 z=0 r=0 zmax=4\n"
                                       for i in range(1, crossings + 1)), encoding="utf-8")
                before = {path: path.read_bytes() for path in (ion, log)}
                result = radial.analysis.analyze_flight(dict(case_root=publication, case_id="case", run_id="run",
                    context_sha256="fixture"), "actual", log, ion, 3, None, False, {})
                summary = publication / "results/actual_summary.json"
                reference = file_record(summary)
                with open_particles(reference, batch_size=1) as (schema, batches):
                    batches = list(batches)
                    self.assertEqual(len(batches), 3)
                    table = pa.Table.from_batches(batches, schema=schema)
                self.assertEqual(table["Ion"].to_pylist(), [1, 2, 3])
                self.assertEqual(table["TofUs"].null_count, 3 - crossings)
                self.assertEqual(result["canonical_peak_metrics"]["status"], "unavailable")
                output = root / "export.csv"
                export_csv("oa-radial-particles", reference, output)
                self.assertEqual(len(output.read_text().splitlines()), 4)
                frozen = output.read_bytes()
                with self.assertRaises(FileExistsError):
                    export_csv("oa-radial-particles", reference, output)
                self.assertEqual(output.read_bytes(), frozen)
                with self.assertRaises(ValueError):
                    export_csv("oa-radial-particles", reference, publication / "forbidden.csv")
                table_path = Path(result["particle_table"]["path"])
                table_path.write_bytes(table_path.read_bytes() + b"tamper")
                with self.assertRaises(ValueError):
                    export_csv("oa-radial-particles", reference, root / "bad.csv")
                self.assertFalse((root / "bad.csv").exists())
                self.assertEqual(before, {path: path.read_bytes() for path in before})

    def test_radial_public_export_holds_real_store_publication(self):
        from msplatform.applications.results_export import export_csv
        from msplatform.io.manifest_records import file_record
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = ArtifactStore(root / "store")
            run_id, work = store.begin_run()
            (work / "results").mkdir()
            ion, log = root / "source.ion", root / "source.log"
            ion.write_text("0,524,1,0,0,0,0,0,5,1,0\n" * 3, encoding="ascii")
            log.write_text("TRACE: detector_crossing ion=1 t=9 x=0 y=0 z=0 r=0 zmax=4\n", encoding="utf-8")
            result = radial.analysis.analyze_flight(dict(case_root=work, case_id="fixture", run_id=run_id,
                context_sha256="fixture"), "actual", log, ion, 3, None, False, {})
            published_path = store.root / store.run_status(run_id)["run_path"]
            result["particle_table"]["path"] = str(published_path / "results/actual_particles.parquet")
            (work / "results/actual_summary.json").write_text(json.dumps(result), encoding="utf-8")
            with store.run_writer(run_id):
                store.mark_running(run_id)
                _, published = store.publish_run(work, run_id=run_id)
            before = {path: path.read_bytes() for path in published.rglob("*") if path.is_file()}
            reference = file_record(published / "results/actual_summary.json")
            with self.assertRaisesRegex(ValueError, "artifact-root"):
                export_csv("oa-radial-particles", reference, root / "missing-store.csv")
            export_csv("oa-radial-particles", reference, root / "export.csv", artifact_root=store.root)
            self.assertEqual(len((root / "export.csv").read_text().splitlines()), 4)
            self.assertEqual(store.inspect_run(run_id), published)
            self.assertEqual(before, {path: path.read_bytes() for path in before})

    def test_simion_flights_use_elapsed_warnings_not_process_timeouts(self) -> None:
        source = inspect.getsource(radial._run_guarded_flight)
        self.assertIn("warning_seconds=1800", source)
        self.assertNotIn("timeout_seconds=1800", source)

if __name__ == "__main__":
    unittest.main()
