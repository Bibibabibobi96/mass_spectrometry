from __future__ import annotations

import msplatform.execution.retention as _canonical_retention
from msplatform.adapters.simion.native_completion import retention_api as _manifest_retention_api

import hashlib
import json
import copy
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from msplatform.contracts.machine_contracts import load_json, sha256
from msplatform.execution.capacity_ledger import initialize_capacity_ledger
from msplatform.execution.verify_artifact_layout import verify_project
from msplatform.workflows.oa_candidate.run_candidate_workflow import start_candidate_run
from msplatform.execution.inputs import enumerate_python_sources
from msplatform.storage import ArtifactStore
from msplatform.workflows.oa_candidate.candidate_source_closure import RELATIVE_PATHS, freeze_candidate_source_closure, frozen_source_path, verify_candidate_source_closure, _execution_resource_source_ids
from msplatform.compute.oa_simion_inputs import SimionInputsRequest, prepare_simion_inputs
from msplatform.workflows.oa_candidate.prepare_candidate_run import _registered_candidate_template, prepare_candidate_run, validate_artifact_capacity, validate_workflow
from msplatform.workflows.oa_candidate import run_candidate as candidate_entry
from msplatform.workflows.oa_candidate import run_candidate_workflow as candidate_workflow
from msplatform.workflows.oa_candidate.run_candidate_workflow import CandidateWorkflowError, CandidateWorkflowInterrupted, CandidateWorkflowTimedOut, StageTimedOut, _run_command, _stage_source_paths, _verify_frozen_cad_python, execute_stage
from msplatform.workflows.oa_candidate.candidate_stage_execution import _powershell

from tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_support.candidate_fixtures import (
    CandidateFixtures,
    PROJECT_ROOT,
    REPO_ROOT,
)


def run_candidate_workflow(plan_path, simion_exe, stage_executor=execute_stage, **kwargs):
    root = Path(plan_path).resolve().parents[5]
    return CandidateFixtures().run_candidate_store(root, plan_path, stage_executor,
        simion_executable=simion_exe, **kwargs)


class CandidateDesignTests(CandidateFixtures, unittest.TestCase):
    def test_success_requires_raw_events_and_analysis_receipt(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            events = root / "events.csv"
            request = root / "request.json"
            receipt = root / "receipt.json"
            events.write_text("Ion\n1\n", encoding="utf-8")
            request.write_text(json.dumps({"raw_events_csv": str(events)}), encoding="utf-8")
            receipt.write_text("{}", encoding="utf-8")
            stage = {"stage_id": "comsol_candidate", "evidence": {
                "analysis_request": str(request), "analysis_receipt": str(receipt)}}
            summary = {"status": "success", "stages": [stage]}
            acceptance = root / "results/candidate_acceptance.json"
            acceptance.parent.mkdir()
            acceptance.write_text("{}", encoding="utf-8")
            self.assertEqual(set(candidate_workflow._require_success_evidence(summary, run_root=root)),
                {events, request, receipt, acceptance})
            receipt.unlink()
            with self.assertRaisesRegex(RuntimeError, "analysis_receipt"):
                candidate_workflow._require_success_evidence(summary, run_root=root)
            receipt.write_text("{}", encoding="utf-8")
            events.unlink()
            with self.assertRaisesRegex(RuntimeError, "raw detector events"):
                candidate_workflow._require_success_evidence(summary, run_root=root)
            acceptance.unlink()
            with self.assertRaisesRegex(RuntimeError, "required acceptance"):
                candidate_workflow._require_success_evidence(summary, run_root=root)
            self.assertEqual(candidate_workflow._require_success_evidence(
                {"status": "failed", "stages": []}, run_root=root), [])


    def test_normal_cli_consumes_explicit_numerics_and_public_artifact_root(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source"
            source.mkdir()
            self.candidate_run_inputs(source)
            artifact = root / "explicit-storage"
            project = artifact / "components" / "single_reflection_oa_tof_mass_analyzer"
            registration = self.registered_template_run(project)
            runtime = root / "runtime.json"
            runtime.write_text(json.dumps({"role": "oa_tof_candidate_runtime",
                "simion_template_run_id": registration.name}), encoding="utf-8")
            numerics = root / "numerics.json"
            values = load_json(PROJECT_ROOT / "config/solver_numerics.json")
            values["comsol"].update(routine_reflectron_hmax_mm=30.0,
                fine_output_step_ns=0.4, field_free_output_step_ns=100.0)
            numerics.write_text(json.dumps(values), encoding="utf-8")
            original = numerics.read_bytes()
            argv = ["run_candidate", "--request", str(source / "design_request.json"),
                "--run-id", "20261031_101001__test__cross__explicit-numerics-root",
                "--particle-source-seed", "20260720", "--science-root", str(REPO_ROOT), "--solver-numerics-contract", str(numerics), "--dry-run"]
            with mock.patch.dict(os.environ, {"MASS_SPECTROMETRY_ARTIFACT_ROOT": str(artifact)}), \
                    mock.patch.object(candidate_entry, "load_json", side_effect=lambda path: json.loads(runtime.read_text(encoding="utf-8")) if Path(path).name == "candidate_runtime.json" else load_json(path)), \
                    mock.patch.object(sys, "argv", argv), \
                    mock.patch.object(candidate_entry, "run_candidate_workflow") as native:
                candidate_entry.main()
                native.assert_not_called()
            plans = list((project / "scratch").rglob("candidate_workflow_plan.json"))
            self.assertEqual(len(plans), 1)
            plan = load_json(plans[0])
            self.assertEqual(Path(plan["run_root"]).parent, project / "runs")
            frozen = Path(plan["candidate_inputs"]["candidate_solver_numerics.json"]["path"])
            self.assertEqual(frozen.read_bytes(), original)
            resolved = load_json(Path(plan["candidate_inputs"]["candidate_resolved_geometry.json"]["path"]))
            self.assertEqual(resolved["comsol_runtime"]["routine_reflectron_hmax_mm"], 30.0)
            self.assertEqual(resolved["comsol_runtime"]["fine_output_step_ns"], 0.4)
            diff = load_json(Path(plan["candidate_inputs"]["candidate_diff.json"]["path"]))
            self.assertFalse(diff["zero_change_reference_reproduction"])
            self.assertEqual(diff["provenance"]["solver_numerics"]["sha256"],
                             plan["candidate_inputs"]["candidate_solver_numerics.json"]["sha256"])
            self.assertEqual(Path(diff["provenance"]["solver_numerics"]["path"]), numerics.resolve())
            self.assertEqual(numerics.read_bytes(), original)

    def test_analysis_and_finalization_reject_new_solver_numerics_before_preparation(self):
        for arguments in (["--resume-finalization", "missing-run"],):
            with self.subTest(arguments=arguments), mock.patch.object(sys, "argv",
                    ["run_candidate", *arguments, "--solver-numerics-contract", "missing-numerics.json"]), \
                    mock.patch.object(candidate_entry, "prepare_execution") as prepare:
                with self.assertRaises(SystemExit) as error:
                    candidate_entry.main()
                self.assertEqual(error.exception.code, 2)
                prepare.assert_not_called()

    def test_candidate_entry_forwards_explicit_pa_handoff_and_rejects_dry_run(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pairs = [[root / "transaction1.json", root / "result1.json"], [root / "transaction2.json", root / "result2.json"]]
            host = root / "host_context.json"
            host.write_text(json.dumps(self.host_context(root)), encoding="utf-8")
            argv = ["run_candidate", "--request", str(root / "request.json"), "--run-id", "20261029_030000__test__cross__handoff-cli",
                "--particle-source-seed", "7", "--science-root", str(REPO_ROOT), "--host-context", str(host),
                "--artifact-root", str(root / "store"), "--simion-exe", sys.executable]
            for pair in pairs:
                argv.extend(["--pa-producer-handoff", *map(str, pair)])
            with mock.patch.object(sys, "argv", argv), mock.patch.object(candidate_entry, "prepare_execution", return_value=root / "plan.json"), \
                    mock.patch.object(candidate_entry, "run_candidate_workflow", return_value=(root / "run", {
                        "candidate_decision": "candidate_rejected", "store_run_id": "store-run",
                        "store_run_path": str(root / "store-run"), "store_stage_asset_id": "stage-asset"})) as execute:
                candidate_entry.main()
                self.assertEqual(execute.call_args.kwargs["pa_producer_handoffs"], pairs)
            with mock.patch.object(sys, "argv", [*argv, "--dry-run"]), mock.patch.object(candidate_entry, "prepare_execution") as prepare:
                with self.assertRaises(SystemExit) as error:
                    candidate_entry.main()
                self.assertEqual(error.exception.code, 2)
                prepare.assert_not_called()
            with mock.patch.object(candidate_entry, "prepare_execution", return_value=root / "plan.json"), \
                    mock.patch.object(candidate_entry, "run_candidate_workflow", return_value=(root, {})) as execute:
                candidate_entry.execute_request(root / "request.json", "unused", simion_executable=Path(sys.executable),
                    particle_source_seed=7, pa_producer_handoffs=pairs, science_root=REPO_ROOT)
                self.assertEqual(execute.call_args.kwargs["pa_producer_handoffs"], pairs)


    def test_candidate_registers_all_shared_handoff_inputs_before_scientific_stages(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _, plan_path = self.native_workflow_plan(root, "20261029_030002")
            request = candidate_workflow._prepare_execution_request(plan_path, sys.executable, None, None,
                host_context=self.host_context(plan_path.parent))
            handoff_plan = {"sources": ["explicit fixture selection"]}
            def freeze(run, selected, **kwargs):
                self.assertEqual(selected, handoff_plan)
                self.assertEqual(kwargs["store_capacity"]["role"], "store_native_stage_capacity")
                self.assertEqual(kwargs["expected_cache_keys"], set(request["capacity"]["protected_cache_keys"]))
                folder = run / "inputs/pa_producer_handoffs"
                folder.mkdir()
                index, proof = folder / "handoffs.json", folder / "original_result.json"
                index.write_text('{"fixture": "index"}', encoding="utf-8")
                proof.write_text('{"fixture": "original result"}', encoding="utf-8")
                return {**_canonical_retention.file_record(index), "frozen_input_records": [
                    _canonical_retention.file_record(proof), _canonical_retention.file_record(index)]}
            def stop(stage, plan, _simion):
                self.assertEqual(stage["stage_id"], "comsol_candidate")
                config = load_json(Path(plan["run_root"]) / "run_config.json")
                self.assertEqual(plan["producer_handoff_path"], config["pa_producer_handoffs"]["path"])
                for name in ("pa_producer_handoff_0", "pa_producer_handoff_1"):
                    self.assertEqual(config["input_sha256"][name], sha256(Path(config["inputs"][name])))
                raise RuntimeError("input registration checked before science")
            request["payload"]["pa_producer_handoffs"] = handoff_plan
            with mock.patch.object(candidate_workflow, "_prepare_execution_request", return_value=request), \
                    mock.patch.object(candidate_workflow, "freeze_pa_producer_handoffs", side_effect=freeze) as shared:
                with self.assertRaisesRegex(CandidateWorkflowError, "input registration checked") as caught:
                    run_candidate_workflow(plan_path, sys.executable, stop)
                shared.assert_called_once()
            manifest = load_json(caught.exception.run_root / "run_manifest.json")
            self.assertIn("pa_producer_handoff_0", manifest["inputs"])
            self.assertIn("pa_producer_handoff_1", manifest["inputs"])


    def test_stage_completion_preserves_actual_failure_and_never_fills_unknown_facts(self):
        for kind in ("closed", "missing", "wrong_context", "malformed", "unknown_worker", "wrong_worker_identity"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                path = root / "build.json"
                plan = {"run_id": "fixture", "run_root": str(root), "context_sha256": "a" * 64,
                        "writer_completion": {"operations": [], "resource_releases": []}}
                original = RuntimeError("original native exit 7")
                receipt = {"schema_version": 1, "role": "oatof_component_build_completion", "run_id": "fixture",
                    "context_sha256": ("b" if kind == "wrong_context" else "a") * 64,
                    "operations": [{"operation_id": "native", "observation": {"exit_confirmed": True, "returncode": 7},
                                    "managed_process_completion": self.managed_completion_fixture(1)}],
                    "host_release": {"inherited": False, "token": "fixture-token", "result": {"status": "released", "token": "fixture-token"}, "error": None}}
                if kind == "unknown_worker":
                    receipt["operations"][0]["managed_process_completion"]["worker_exit_confirmed"] = False
                if kind == "wrong_worker_identity":
                    receipt["operations"][0]["managed_process_completion"]["worker_started_at_utc_ticks"] = None
                if kind != "missing":
                    path.write_text("{" if kind == "malformed" else json.dumps(receipt), encoding="utf-8")
                with mock.patch.object(candidate_workflow, "_run_command", side_effect=original):
                    with self.assertRaises(RuntimeError) as caught:
                        candidate_workflow._run_managed_stage_command(["fixture"], root / "log.txt", plan, path,
                                                                      "oatof_component_build_completion")
                self.assertIs(caught.exception, original)
                writer = plan["writer_completion"]
                self.assertEqual(len(writer["operations"]), 1)
                if kind == "closed":
                    self.assertEqual(writer["operations"][0]["observation"], {"exit_confirmed": True, "returncode": 7})
                    self.assertEqual(writer["resource_releases"][0]["completion_receipt"], receipt)
                else:
                    self.assertFalse(writer["operations"][0]["observation"]["exit_confirmed"])
                    self.assertIsNone(writer["operations"][0]["observation"]["returncode"])
                    self.assertEqual(writer["resource_releases"], [])
                    if kind != "missing":
                        self.assertIn("Native completion validation also failed", original.__notes__[0])


    def test_stage_completion_does_not_accept_native_zero_after_actual_worker_failure(self):
        for role in ("oatof_component_build_completion", "oatof_candidate_flight_process_result"):
            with self.subTest(role=role), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                path = root / "completion.json"
                managed = self.managed_completion_fixture(1)
                receipt = {"schema_version": 1, "role": role, "run_id": "fixture", "context_sha256": "a" * 64,
                    "host_release": {"inherited": False, "token": "fixture-token",
                        "result": {"status": "released", "token": "fixture-token"}, "error": None}}
                if role == "oatof_component_build_completion":
                    receipt["operations"] = [{"operation_id": "native", "observation": {
                        "exit_confirmed": True, "returncode": 0}, "managed_process_completion": managed}]
                else:
                    receipt.update(native_exit_confirmed=True, native_returncode=0, managed_process_completion=managed)
                path.write_text(json.dumps(receipt), encoding="utf-8")
                plan = {"run_id": "fixture", "run_root": str(root), "context_sha256": "a" * 64,
                    "writer_completion": {"operations": [], "resource_releases": []}}
                with mock.patch.object(candidate_workflow, "_run_command"):
                    with self.assertRaisesRegex(RuntimeError, "managed writer failed \\(1\\)"):
                        candidate_workflow._run_managed_stage_command([], root / "log", plan, path, role)
                self.assertEqual(plan["writer_completion"]["operations"][0]["observation"],
                                 {"exit_confirmed": True, "returncode": 0})
                self.assertEqual(plan["writer_completion"]["resource_releases"][0]["completion_receipt"], receipt)


    def test_managed_request_uses_frozen_disk_authorities_before_creating_run(self):
        with tempfile.TemporaryDirectory() as directory:
            _, plan_path = self.native_workflow_plan(Path(directory), "20261028_130000")
            request = candidate_workflow._prepare_execution_request(plan_path, sys.executable, None, None,
                host_context=self.host_context(plan_path.parent))
            plan = load_json(plan_path)
            self.assertFalse(Path(plan["run_root"]).exists())
            expected = candidate_workflow.sum_component_commitments([request["payload"]["component_pa_plan"]])
            expected += sum(plan["artifact_capacity"][key] for key in ("comsol_bytes", "cad_bytes", "evidence_bytes"))
            self.assertEqual(request["capacity"]["committed_new_bytes"], expected)
            self.assertEqual(request["package"]["run_id"], plan["run_id"])
            self.assertEqual(request["prepared"]["import_root"],
                str(Path(plan["execution_source_closure"]["code_root"]) / "src"))
            runtime = Path(plan["candidate_inputs"]["candidate_runtime.json"]["path"])
            self.assertIn(_canonical_retention.file_record(runtime), request["capacity"]["commitment_inputs"])
            pairs = [(Path(directory) / "transaction.json", Path(directory) / "owner_result.json")]
            handoff = {"source_records": [_canonical_retention.file_record(plan_path)],
                       "protected_paths": [str(Path(directory) / "prior-run")], "sources": []}
            with mock.patch.object(candidate_workflow, "plan_pa_producer_handoffs", return_value=handoff) as preflight:
                selected = candidate_workflow._prepare_execution_request(plan_path, sys.executable, None, None, pairs,
                    host_context=self.host_context(plan_path.parent))
                self.assertEqual(preflight.call_args.args[0], pairs)
                self.assertEqual(preflight.call_args.kwargs["expected_cache_keys"], set(request["capacity"]["protected_cache_keys"]))
                self.assertEqual(preflight.call_args.kwargs["artifact_root"], Path(plan["run_root"]).parents[3])
                self.assertEqual(selected["payload"]["pa_producer_handoffs"], handoff)
                self.assertIn(handoff["protected_paths"][0], selected["capacity"]["protected_paths"])
                self.assertEqual(selected["capacity"]["committed_new_bytes"], expected)
                self.assertEqual(selected["capacity"]["commitment_inputs"][-1], handoff["source_records"][0])
            with mock.patch.object(candidate_workflow, "plan_pa_producer_handoffs", side_effect=ValueError("unknown component")):
                with self.assertRaisesRegex(ValueError, "unknown component"):
                    candidate_workflow._prepare_execution_request(plan_path, sys.executable, None, None, pairs,
                    host_context=self.host_context(plan_path.parent))
            self.assertFalse(Path(plan["run_root"]).exists())
            document = load_json(runtime)
            document["artifact_capacity"]["comsol_bytes"] *= 2
            runtime.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "planned candidate input changed before admission"):
                candidate_workflow._prepare_execution_request(plan_path, sys.executable, None, None,
                host_context=self.host_context(plan_path.parent))
            self.assertFalse(Path(plan["run_root"]).exists())


    def test_candidate_policy_has_one_canonical_source_and_resource_without_weakening_duplicate_guard(self):
        from msplatform.workflows.oa_candidate import candidate_source_closure as module
        policy_source = "src/msplatform/contracts/particle_count_policy.py"
        policy_resource = "src/msplatform/contracts/particle_count_policy.json"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            closure = freeze_candidate_source_closure(root / "code", root / "artifacts", science_root=REPO_ROOT)
            ids = [row["source_id"] for row in closure["sources"]]
            self.assertEqual(len(ids), len(set(ids)))
            historical_sources = (
                "src/msplatform/results/historical_run.py",
                "src/msplatform/results/historical_comsol_source.py",
            )
            for source_id in (policy_source, policy_resource, *historical_sources):
                with self.subTest(source=source_id):
                    self.assertEqual(ids.count(source_id), 1)
                    record = next(row for row in closure["sources"] if row["source_id"] == source_id)
                    original = REPO_ROOT / source_id
                    copied = Path(frozen_source_path(closure, source_id))
                    self.assertEqual(copied.read_bytes(), original.read_bytes())
                    self.assertEqual(record["source_sha256"], sha256(original))
                    self.assertEqual(record["sha256"], sha256(copied))
                    self.assertEqual(record["bytes"], original.stat().st_size)
            with mock.patch.object(module, "RELATIVE_PATHS", (*module.RELATIVE_PATHS, module.RELATIVE_PATHS[0])):
                with self.assertRaisesRegex(ValueError, "duplicate candidate source id: " + module.RELATIVE_PATHS[0]):
                    freeze_candidate_source_closure(root / "duplicate", root / "artifacts", science_root=REPO_ROOT)

    def test_candidate_freeze_loads_installed_solidworks_and_rejects_drift(self):
        installed = (
            "src/msplatform/adapters/solidworks/import_step_to_solidworks.py",
            "src/msplatform/adapters/solidworks/installation.py",
        )
        retired = (
            "common/solidworks/import_step_to_solidworks.py",
            "common/solidworks/installation.py",
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            closure = freeze_candidate_source_closure(root / "code", root / "artifacts", science_root=REPO_ROOT)
            ids = [row["source_id"] for row in closure["sources"]]
            self.assertFalse(set(retired).intersection(ids))
            for source_id in installed:
                self.assertEqual(ids.count(source_id), 1)
                frozen = Path(frozen_source_path(closure, source_id))
                self.assertEqual(frozen.read_bytes(), (REPO_ROOT / source_id).read_bytes())
            program = (
                "import sys; from pathlib import Path; root = Path(sys.argv[1]); "
                "sys.path.insert(0, str(root / 'src')); "
                "from msplatform.adapters.solidworks import import_step_to_solidworks, installation; "
                "assert Path(import_step_to_solidworks.__file__).resolve().is_relative_to(root); "
                "assert Path(installation.__file__).resolve().is_relative_to(root); "
                "print('FROZEN_SOLIDWORKS_IMPORT=PASS')"
            )
            result = subprocess.run([sys.executable, "-I", "-B", "-c", program, closure["code_root"]],
                                    cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("FROZEN_SOLIDWORKS_IMPORT=PASS", result.stdout)
            target = Path(closure["code_root"]) / installed[0]
            original = target.read_bytes()
            target.unlink()
            with self.assertRaisesRegex(ValueError, "frozen candidate source changed"):
                verify_candidate_source_closure(closure)
            target.write_bytes(original)
            target.write_bytes(original + b"\n")
            with self.assertRaisesRegex(ValueError, "frozen candidate source changed"):
                verify_candidate_source_closure(closure)
            with self.assertRaisesRegex(ValueError, "invalid candidate source path"):
                from msplatform.workflows.oa_candidate.candidate_source_closure import _source_path
                _source_path("../outside.py", REPO_ROOT)

    def test_freezer_payload_records_and_write_corruption(self):
        from msplatform.workflows.oa_candidate import candidate_source_closure as module

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with mock.patch.dict(os.environ, {"SIMULATION_PYTHON_EXE": str(root / "conflicting-python.exe")}):
                closure = freeze_candidate_source_closure(root / "code", root / "artifacts", science_root=REPO_ROOT)
            self.assertEqual(Path(closure["runtime"]["python_executable"]), Path(sys.executable).resolve())
            self.assertEqual(closure["runtime"]["python_sha256"], sha256(Path(sys.executable).resolve()))
            records = {item["source_id"]: item for item in closure["sources"]}
            plain_id = "src/msplatform/contracts/particle_count_policy.json"
            bound_id = "src/msplatform/execution/resources/host_execution_lease.ps1"
            for source_id, expected, transformations in (
                (plain_id, (REPO_ROOT / plain_id).read_bytes(), []),
                (bound_id, (REPO_ROOT / bound_id).read_bytes(), []),
            ):
                with self.subTest(source=source_id):
                    path = Path(frozen_source_path(closure, source_id))
                    self.assertEqual(path.read_bytes(), expected)
                    self.assertEqual(records[source_id], {"source_id": source_id,
                        "source_sha256": sha256(REPO_ROOT / source_id), "sha256": hashlib.sha256(expected).hexdigest().upper(),
                        "bytes": len(expected), "transformations": transformations})
            verify_candidate_source_closure(closure)

            corrupt_id = RELATIVE_PATHS[0]
            corrupt_path = (root / "corrupt" / corrupt_id).resolve()
            write_bytes = Path.write_bytes
            def corrupt_after_write(path, payload):
                result = write_bytes(path, payload)
                if path.resolve() == corrupt_path:
                    self.assertTrue(payload)
                    write_bytes(path, bytes([payload[0] ^ 1]) + payload[1:])
                    self.assertEqual(path.stat().st_size, len(payload))
                return result
            with mock.patch.object(Path, "write_bytes", corrupt_after_write), \
                    mock.patch.object(module, "verify_candidate_source_closure", wraps=verify_candidate_source_closure) as verifier:
                with self.assertRaisesRegex(ValueError, "frozen candidate source changed: " + corrupt_id):
                    freeze_candidate_source_closure(root / "corrupt", root / "artifacts", science_root=REPO_ROOT)
                verifier.assert_called_once()

    def test_frozen_sources_import_managed_build_and_lifecycle_without_live_repo(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            closure = freeze_candidate_source_closure(root / "code", root / "artifacts", science_root=REPO_ROOT)
            renderer_source = "src/msplatform/backends/simion/accelerator_renderer.py"
            self.assertEqual(Path(frozen_source_path(closure, renderer_source)).read_bytes(), (REPO_ROOT / renderer_source).read_bytes())
            report_source = "src/msplatform/adapters/comsol/matlab/oatof_report_model_timing.m"
            self.assertEqual(Path(frozen_source_path(closure, report_source)).read_bytes(), (REPO_ROOT / report_source).read_bytes())
            from msplatform.workflows.oa_candidate.candidate_comsol_stage import _FROZEN_PYTHON_BOOTSTRAP
            imports = (
                "from msplatform.workflows.oa_candidate import run_candidate_workflow; "
                "from msplatform.backends.simion import simion_component_pa_plan; "
                "from msplatform.execution import capacity_policy, verify_artifact_layout, capacity_ledger, solver_review_retirement; "
                "solver_review_retirement._assert_runtime_retirement_unprotected(Path.cwd()/'empty-artifacts', Path.cwd()/'empty-artifacts/run'); "
                "from msplatform.backends.simion import accelerator_renderer; "
                "assert Path(accelerator_renderer.__file__).resolve()==source_root/'src/msplatform/backends/simion/accelerator_renderer.py'; "
                "from msplatform.analysis import peak_metrics; check_frozen_core(); "
                "assert Path(peak_metrics.__file__).resolve().is_relative_to(source_root/'src'); "
                "print('FROZEN_IMPORT_PASS')"
            )
            command = [sys.executable, "-I", "-B", "-c", _FROZEN_PYTHON_BOOTSTRAP + imports, closure["code_root"]]
            result = subprocess.run(command, cwd=root, capture_output=True, text=True,
                check=False, timeout=60, encoding="utf-8")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("FROZEN_IMPORT_PASS", result.stdout)
            # A missing canonical provider cannot fall back to the author's
            # installation even while every other frozen package file exists.
            renderer_path = Path(closure["code_root"]) / renderer_source
            renderer_bytes = renderer_path.read_bytes()
            renderer_path.unlink()
            with self.assertRaisesRegex(ValueError, "frozen candidate source changed:.*accelerator_renderer"):
                verify_candidate_source_closure(closure)
            missing_renderer = subprocess.run(command, cwd=root, capture_output=True, text=True,
                check=False, timeout=60, encoding="utf-8")
            self.assertNotEqual(missing_renderer.returncode, 0)
            self.assertNotIn("FROZEN_IMPORT_PASS", missing_renderer.stdout)
            renderer_path.write_bytes(renderer_bytes)
            verify_candidate_source_closure(closure)
            # Missing frozen core must not be filled by this interpreter's
            # editable installation, including when the entire src tree is gone.
            (Path(closure["code_root"])/"src").rename(root/"removed-src")
            result = subprocess.run(command, cwd=root, capture_output=True, text=True,
                check=False, timeout=60, encoding="utf-8")
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("FROZEN_IMPORT_PASS", result.stdout)



    def test_frozen_ion_reader_executes_actual_diagnostics_without_live_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            closure = freeze_candidate_source_closure(root / "code", root / "artifacts", science_root=REPO_ROOT)
            identifier = "src/msplatform/adapters/simion/ion_table.py"
            frozen = Path(frozen_source_path(closure, identifier))
            self.assertEqual(frozen.read_bytes(), (REPO_ROOT / identifier).read_bytes())
            verify_candidate_source_closure(closure)
            ion = root / "source.ion"
            ion.write_text("0,524,1,0,0,0,0,0,5,1,0\n", encoding="ascii")
            log = root / "flight.log"
            log.write_text("", encoding="utf-8")
            from msplatform.workflows.oa_candidate.candidate_comsol_stage import _FROZEN_PYTHON_BOOTSTRAP
            child = _FROZEN_PYTHON_BOOTSTRAP + r"""
sys.path.extend([str(Path(sys.argv[4])/'src'), sys.argv[4]])  # Live checkout is available but not authority.
from msplatform.analysis import detector_census
from msplatform.workflows.oa_tof_design import solver_diagnostics as diagnostics
from msplatform.adapters.simion import detector_census as simion_census
from msplatform.adapters.simion import ion_table
assert Path(diagnostics.__file__).resolve()==source_root/'src/msplatform/workflows/oa_tof_design/solver_diagnostics.py'
assert Path(ion_table.__file__).resolve()==source_root/'src/msplatform/adapters/simion/ion_table.py'
assert Path(detector_census.__file__).resolve()==source_root/'src/msplatform/analysis/detector_census.py'
assert Path(simion_census.__file__).resolve()==source_root/'src/msplatform/adapters/simion/detector_census.py'
assert diagnostics.detector_census is detector_census
initial, crossings=simion_census.read_detector_census(Path(sys.argv[2]),Path(sys.argv[3]),allow_incomplete_census=True)
particles, result=detector_census.analyze_detector_census(initial,crossings,
    log_path=Path(sys.argv[2]),ion_path=Path(sys.argv[3]),
    mode='test',distribution='fixed',detector_radius_mm=40.,allow_incomplete_census=True)
assert particles['Ion'].tolist()==[1] and result['UnobservedParticleIds']==[1]
assert result['PeakStatus']=='no_hits' and result['ResolutionClaim'] is False
import contextlib, io, json
output = io.StringIO()
sys.argv = ['solver_diagnostics', 'analyze-simion-log', '--log', sys.argv[2], '--ion-file', sys.argv[3],
            '--mode', 'test', '--distribution', 'fixed', '--detector-radius-mm', '40', '--allow-incomplete-census']
with contextlib.redirect_stdout(output):
    assert diagnostics.main() == 0
assert json.loads(output.getvalue()) == result
check_frozen_core()
print('FROZEN_ION_CONSUMER_PASS')
"""
            command = [sys.executable, "-I", "-B", "-c", child, closure["code_root"], str(log), str(ion), str(REPO_ROOT)]
            result = subprocess.run(command, cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("FROZEN_ION_CONSUMER_PASS", result.stdout)
            content = frozen.read_bytes()
            frozen.unlink()
            try:
                with self.assertRaisesRegex(ValueError, "frozen candidate source changed:.*ion_table"):
                    verify_candidate_source_closure(closure)
                missing = subprocess.run(command, cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=60)
                self.assertNotEqual(missing.returncode, 0)
                self.assertIn("ImportError: cannot import name 'ion_table' from 'msplatform.adapters.simion'", missing.stderr)
                self.assertNotIn("FROZEN_ION_CONSUMER_PASS", missing.stdout)
            finally:
                frozen.write_bytes(content)
            verify_candidate_source_closure(closure)
            census_identifier = "src/msplatform/adapters/simion/detector_census.py"
            census_frozen = Path(frozen_source_path(closure, census_identifier))
            self.assertEqual(census_frozen.read_bytes(), (REPO_ROOT / census_identifier).read_bytes())
            census_content = census_frozen.read_bytes()
            census_frozen.unlink()
            try:
                with self.assertRaisesRegex(ValueError, "frozen candidate source changed:.*detector_census"):
                    verify_candidate_source_closure(closure)
                missing = subprocess.run(command, cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=60)
                self.assertNotEqual(missing.returncode, 0)
                self.assertIn("ModuleNotFoundError: No module named 'msplatform.adapters.simion.detector_census'", missing.stderr)
                self.assertNotIn("FROZEN_ION_CONSUMER_PASS", missing.stdout)
            finally:
                census_frozen.write_bytes(census_content)
            verify_candidate_source_closure(closure)
            analysis_identifier = "src/msplatform/analysis/detector_census.py"
            analysis_frozen = Path(frozen_source_path(closure, analysis_identifier))
            self.assertEqual(analysis_frozen.read_bytes(), (REPO_ROOT / analysis_identifier).read_bytes())
            analysis_content = analysis_frozen.read_bytes()
            analysis_frozen.unlink()
            try:
                with self.assertRaisesRegex(ValueError, "frozen candidate source changed:.*detector_census"):
                    verify_candidate_source_closure(closure)
                missing = subprocess.run(command, cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=60)
                self.assertNotEqual(missing.returncode, 0)
                self.assertIn("ImportError: cannot import name 'detector_census' from 'msplatform.analysis'", missing.stderr)
                self.assertNotIn("FROZEN_ION_CONSUMER_PASS", missing.stdout)
            finally:
                analysis_frozen.write_bytes(analysis_content)
            verify_candidate_source_closure(closure)

    def test_artifact_capacity_requires_explicit_positive_bytes_and_basis(self):
        runtime = load_json(PROJECT_ROOT / "config" / "candidate_runtime.json")
        capacity = validate_artifact_capacity(runtime)
        self.assertEqual(capacity["comsol_bytes"], 4 * 1024**3)
        for missing in ("artifact_capacity", "comsol_bytes", "cad_bytes", "evidence_bytes", "basis"):
            invalid = json.loads(json.dumps(runtime))
            if missing == "artifact_capacity":
                del invalid[missing]
            else:
                del invalid["artifact_capacity"][missing]
            with self.subTest(missing=missing), self.assertRaises(ValueError):
                validate_artifact_capacity(invalid)
        for value in (0, -1, True, 1.5, "4294967296"):
            invalid = json.loads(json.dumps(runtime))
            invalid["artifact_capacity"]["comsol_bytes"] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_artifact_capacity(invalid)


    def test_particle_table_reader_changes_only_its_recorded_analysis_projection(self):
        from msplatform.workflows.oa_candidate.candidate_source_closure import candidate_comsol_source_phases
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            closure = freeze_candidate_source_closure(root / "code", root / "artifacts", science_root=REPO_ROOT,
                resolved_contract=PROJECT_ROOT / "config/resolved_geometry.json",
                analysis_contract=PROJECT_ROOT / "config/analysis_contract.json")
            reader = "src/msplatform/results/single_reflection_particle_table.py"
            initializer = "src/msplatform/results/__init__.py"
            before = candidate_comsol_source_phases(closure)
            self.assertTrue({initializer, reader}.issubset(
                {item["source_id"] for item in before["analysis"]["sources"]}))
            file = Path(closure["code_root"]) / reader
            file.write_bytes(file.read_bytes() + b"\n# changed particle table reader fixture\n")
            record = next(item for item in closure["sources"] if item["source_id"] == reader)
            record.update(bytes=file.stat().st_size, sha256=sha256(file))
            verify_candidate_source_closure(closure)
            changed = candidate_comsol_source_phases(closure)
            self.assertNotEqual(before["analysis"], changed["analysis"])
            for phase in ("native", "export", "sync"):
                self.assertEqual(before[phase], changed[phase])
            # A historical closure cannot borrow the reader from the live tree.
            closure["sources"].remove(record)
            file.unlink()
            historical = candidate_comsol_source_phases(closure)
            historical_ids = {item["source_id"] for item in historical["analysis"]["sources"]}
            self.assertNotIn(reader, historical_ids)
            self.assertIn(initializer, historical_ids)
            for phase in ("native", "export", "sync"):
                self.assertEqual(before[phase], historical[phase])

    def test_canonical_peak_change_invalidates_only_its_analysis_projection(self):
        from msplatform.workflows.oa_candidate.candidate_source_closure import candidate_comsol_source_phases
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            closure = freeze_candidate_source_closure(root/"code", root/"artifacts", science_root=REPO_ROOT,
                resolved_contract=PROJECT_ROOT/"config/resolved_geometry.json",
                analysis_contract=PROJECT_ROOT/"config/analysis_contract.json")
            # Exercise the actual frozen detector application before invalidation.
            from types import SimpleNamespace
            from msplatform.workflows.oa_candidate.candidate_comsol_stage import analyze_detector_request
            from msplatform.workflows.oa_candidate.run_candidate_workflow import _stage_source_paths
            from msplatform.results.peak_spectrum import read_peak_spectrum
            protected = _stage_source_paths(closure, "comsol_candidate")
            self.assertIn(Path(closure["code_root"])/"src/msplatform/results/peak_spectrum.py", protected)
            events, request = root/"events.csv", root/"request.json"
            events.write_text("Ion,TofUs\n3,71.0000\n7,71.0001\n11,71.0002\n", encoding="utf-8")
            output = root/"analysis"
            request.write_text(json.dumps(dict(schema_version=1,
                role="oatof_comsol_detector_events_analysis_request", solver="COMSOL", label="frozen grid",
                nominal_mass_Da=524., raw_events_csv=str(events), analysis_output_dir=str(output),
                event_extraction={}, aggregate_metrics_owner="python_reference_analysis")), encoding="utf-8")
            def run_analysis(command, log, environment):
                completed = subprocess.run(command, cwd=root, env={**os.environ, **environment},
                    capture_output=True, text=True, timeout=60)
                log.write_text(completed.stdout+completed.stderr, encoding="utf-8")
                self.assertEqual(completed.returncode, 0, completed.stdout+completed.stderr)
            analyze_detector_request(request, closure, root/"analysis.log",
                                     runtime=SimpleNamespace(_run_command=run_analysis))
            report = json.loads((output/"metrics.json").read_text(encoding="utf-8"))
            self.assertEqual(read_peak_spectrum(output, report["spectrum_product"]).num_rows, 4001)
            self.assertFalse((output/"spectra.csv").exists())
            before = candidate_comsol_source_phases(closure)
            analysis_ids = {row["source_id"] for row in before["analysis"]["sources"]}
            self.assertIn("src/msplatform/compute/oa_peak_analysis.py", analysis_ids)
            self.assertNotIn("src/msplatform/workflows/oa_tof_design/single_reflection_analysis.py", analysis_ids)
            self.assertIn("src/msplatform/compute/oa_detector_analysis.py", analysis_ids)
            self.assertIn("src/msplatform/results/peak_spectrum.py", analysis_ids)
            self.assertNotIn("src/msplatform/workflows/oa_candidate/reference_analysis_core.py", analysis_ids)
            self.assertNotIn("src/msplatform/workflows/oa_candidate/analyze_comsol_detector_events.py", analysis_ids)
            for identifier in ("src/msplatform/analysis/peak_metrics.py",
                               "src/msplatform/results/peak_spectrum.py"):
                self.assertIn(identifier, analysis_ids)
                self.assertIn("src/msplatform/io/file_identity.py", analysis_ids)
                path = Path(closure["code_root"])/identifier
                path.write_bytes(path.read_bytes()+b"\n# changed analysis implementation fixture\n")
                row = next(item for item in closure["sources"] if item["source_id"] == identifier)
                row.update(bytes=path.stat().st_size, sha256=sha256(path))
                verify_candidate_source_closure(closure)
                after = candidate_comsol_source_phases(closure)
                self.assertNotEqual(before["analysis"], after["analysis"])
                for phase in ("native", "export", "sync"):
                    self.assertEqual(before[phase], after[phase])
                before = after
            missing_owner = dict(closure, sources=[row for row in closure["sources"]
                if row["source_id"] != "src/msplatform/results/peak_spectrum.py"])
            (Path(closure["code_root"])/"src/msplatform/results/peak_spectrum.py").unlink()
            with self.assertRaisesRegex(ValueError, "lacks its selected peak-spectrum product owner"):
                candidate_comsol_source_phases(missing_owner)



    def test_detector_calculation_phase_requires_one_bound_current_or_historical_producer(self):
        from msplatform.workflows.oa_candidate.candidate_source_closure import candidate_comsol_source_phases
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            closure = freeze_candidate_source_closure(root/"code", root/"artifacts", science_root=REPO_ROOT,
                resolved_contract=PROJECT_ROOT/"config/resolved_geometry.json",
                analysis_contract=PROJECT_ROOT/"config/analysis_contract.json")
            original = candidate_comsol_source_phases(closure)
            sources = closure["sources"]
            current = "src/msplatform/compute/oa_detector_analysis.py"
            helper = "src/msplatform/compute/oa_peak_analysis.py"
            old = "src/msplatform/workflows/oa_tof_design/comsol_detector_events.py"
            record = next(row for row in sources if row["source_id"] == current)
            closure["sources"] = [*sources, dict(record)]
            with self.assertRaisesRegex(ValueError, "duplicate"):
                candidate_comsol_source_phases(closure)
            closure["sources"] = [row for row in sources if row["source_id"] != helper]
            with self.assertRaisesRegex(ValueError, "complete current calculation"):
                candidate_comsol_source_phases(closure)
            closure["sources"] = sources
            old_path = Path(closure["code_root"]) / old
            witness = Path(__file__).with_name("test_support") / "legacy_comsol_detector_events_source.txt"
            old_path.write_bytes(witness.read_bytes())
            old_record = dict(source_id=old, path=str(old_path), bytes=old_path.stat().st_size, sha256=sha256(old_path))
            closure["sources"] = [*sources, old_record]
            with self.assertRaisesRegex(ValueError, "both historical and current detector producers"):
                candidate_comsol_source_phases(closure)
            closure["sources"] = [row for row in sources if row["source_id"] not in (current, helper)] + [old_record]
            for name in (current, helper):
                (Path(closure["code_root"]) / name).unlink()
            historical = candidate_comsol_source_phases(closure)
            declared = {row["source_id"]: row for row in historical["analysis"]["sources"]}
            self.assertEqual(declared[old], {key: old_record[key] for key in ("source_id", "bytes", "sha256")})
            self.assertNotIn(current, declared)
            self.assertNotIn(helper, declared)
            for phase in ("native", "export", "sync"):
                self.assertEqual(original[phase], historical[phase])
            self.assertEqual(old_path.read_bytes(), witness.read_bytes())

    def test_comsol_mesh_phase_selects_frozen_historical_or_current_identity(self):
        from msplatform.workflows.oa_candidate import candidate_source_closure as source
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            closure = freeze_candidate_source_closure(root / "code", root / "artifacts", science_root=REPO_ROOT,
                resolved_contract=PROJECT_ROOT / "config/resolved_geometry.json",
                analysis_contract=PROJECT_ROOT / "config/analysis_contract.json")
            code = Path(closure["code_root"])
            old = "common/comsol/add_comsol_size_feature.m"
            current = "src/msplatform/adapters/comsol/matlab/add_comsol_size_feature.m"
            reader = "src/msplatform/adapters/comsol/matlab/read_comsol_mesh_size_controls.m"
            new_projection = source.candidate_comsol_source_phases(closure)
            new_rows = {row["source_id"]: row for row in new_projection["native"]["sources"]}
            self.assertIn(current, new_rows)
            self.assertIn(reader, new_rows)
            self.assertNotIn(old, new_rows)
            declared = {item["source_id"]: item for item in closure["sources"]}
            for name in (current, reader):
                self.assertEqual(new_rows[name], {key: declared[name][key] for key in ("source_id", "bytes", "sha256")})
            saved_records = closure["sources"]
            closure["sources"] = [*saved_records, {**declared[current], "source_id": old}]
            with self.assertRaisesRegex(ValueError, "both historical and current mesh helpers"):
                source.candidate_comsol_source_phases(closure)
            closure["sources"] = saved_records
            reader_path = code / reader
            reader_bytes = reader_path.read_bytes()
            reader_path.unlink()
            closure["sources"] = [item for item in saved_records if item["source_id"] != reader]
            with self.assertRaisesRegex(ValueError, "COMSOL phase lacks declared frozen sources"):
                source.candidate_comsol_source_phases(closure)
            closure["sources"] = saved_records
            reader_path.write_bytes(reader_bytes)
            reader_path.unlink()
            try:
                with self.assertRaisesRegex(ValueError, "frozen candidate source changed"):
                    source.candidate_comsol_source_phases(closure)
            finally:
                reader_path.write_bytes(reader_bytes)
            old_path = code / old
            old_path.parent.mkdir(parents=True, exist_ok=True)
            (code / current).replace(old_path)
            reader_path.unlink()
            closure["sources"] = [item for item in closure["sources"] if item["source_id"] != reader]
            record = next(item for item in closure["sources"] if item["source_id"] == current)
            record["source_id"] = old
            historical = source.candidate_comsol_source_phases(closure)
            old_rows = {row["source_id"]: row for row in historical["native"]["sources"]}
            expected = dict(new_rows)
            expected.pop(reader)
            expected[old] = {**expected.pop(current), "source_id": old}
            self.assertEqual(old_rows, expected)
            self.assertNotIn(current, old_rows)
            self.assertNotIn(reader, old_rows)
            self.assertEqual({k: v for k, v in historical["native"].items() if k != "sources"},
                             {k: v for k, v in new_projection["native"].items() if k != "sources"})
            self.assertNotEqual(historical["native"], new_projection["native"])
            old_path.unlink()
            with self.assertRaisesRegex(ValueError, "frozen candidate source changed"):
                source.candidate_comsol_source_phases(closure)

    def test_comsol_phase_projection_uses_one_fresh_verified_snapshot_per_operation(self):
        from msplatform.workflows.oa_candidate import candidate_source_closure as source
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            closure = freeze_candidate_source_closure(root/"code", root/"artifacts", science_root=REPO_ROOT,
                resolved_contract=PROJECT_ROOT/"config/resolved_geometry.json",
                analysis_contract=PROJECT_ROOT/"config/analysis_contract.json")
            expected = {phase: source.project_comsol_dispatch(closure, phase) for phase in ("native", "sync")}
            with mock.patch.object(source, "candidate_frozen_source_text", wraps=source.candidate_frozen_source_text) as read:
                first = source.candidate_comsol_source_phases(closure)
                self.assertEqual(read.call_count, 1)
                second = source.candidate_comsol_source_phases(closure)
                self.assertEqual(read.call_count, 2)
            self.assertEqual(first, second)
            identifier = "src/msplatform/workflows/oa_candidate/candidate_comsol_stage.py"
            helper = "src/msplatform/compute/oa_peak_analysis.py"
            self.assertEqual(read.call_args.args, (closure, (identifier, helper)))
            selected = source.candidate_frozen_source_text(closure, (identifier,))
            self.assertEqual(set(selected), {identifier})
            with self.assertRaisesRegex(ValueError, "distinct tuple"):
                source.candidate_frozen_source_text(closure, (identifier, identifier))
            with self.assertRaisesRegex(ValueError, "not frozen"):
                source.candidate_frozen_source_text(closure, ("src/msplatform/absent.py",))
            for phase in ("native", "sync"):
                self.assertEqual(first[phase]["dispatch"], expected[phase])
            unrelated = Path(closure["code_root"])/"src/msplatform/__init__.py"
            unrelated.write_bytes(unrelated.read_bytes()+b"\n# tampered between independent projections\n")
            with self.assertRaisesRegex(ValueError, "frozen candidate source changed"):
                source.candidate_comsol_source_phases(closure)
            for phase in ("native", "sync"):
                with self.assertRaisesRegex(ValueError, "frozen candidate source changed"):
                    source.project_comsol_dispatch(closure, phase)


    def test_execution_resource_declaration_rejects_missing_patterns_and_package_escape(self):
        from msplatform.workflows.oa_candidate import candidate_source_closure as source
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            package = root / "src/msplatform"
            resources = package / "execution/resources"
            resources.mkdir(parents=True)
            declaration = REPO_ROOT / "src/msplatform/execution/resources/package_resources.json"
            shutil.copyfile(declaration, resources / declaration.name)
            with mock.patch.object(source, "_package_root", return_value=package):
                with self.assertRaisesRegex(FileNotFoundError, "Declared execution resource pattern has no files"):
                    _execution_resource_source_ids()
                outside = root / "outside.ps1"
                outside.write_text("# explicitly outside the declared execution package", encoding="utf-8")
                with mock.patch.object(Path, "glob", return_value=[outside]):
                    with self.assertRaisesRegex(ValueError, "execution resource escapes its package"):
                        _execution_resource_source_ids()

    def test_source_closure_explicit_workflow_extras_share_freezing_and_identity(self):
        extra = "src/msplatform/execution/recovery.py"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            closure = freeze_candidate_source_closure(
                root / "code", root / "artifacts", science_root=REPO_ROOT,
                extra_source_ids=(extra, extra, RELATIVE_PATHS[0]),
            )
            records = {item["source_id"]: item for item in closure["sources"]}
            self.assertEqual(len(records), len(set(RELATIVE_PATHS)
                | set(_execution_resource_source_ids()) | {extra}
                | set(enumerate_python_sources(REPO_ROOT, package_roots=("src/msplatform",),
                                               resource_suffixes=(".schema.json",)))))
            self.assertEqual(records[extra]["source_sha256"], sha256(REPO_ROOT / extra))
            for source_id in _execution_resource_source_ids():
                resource = Path(frozen_source_path(closure, source_id))
                self.assertEqual(resource.read_bytes(), (REPO_ROOT / source_id).read_bytes())
                self.assertEqual(records[source_id]["source_sha256"], sha256(REPO_ROOT / source_id))
            payload_id = "src/msplatform/execution/resources/payload_file_support.ps1"
            payload = Path(frozen_source_path(closure, payload_id))
            saved_payload = payload.read_bytes()
            try:
                payload.unlink()
                with self.assertRaisesRegex(ValueError, "frozen candidate source changed: " + payload_id):
                    verify_candidate_source_closure(closure)
            finally:
                payload.write_bytes(saved_payload)
            reducer = "src/msplatform/adapters/comsol/matlab/oatof_detector_arrival_reducer.m"
            reducer_path = Path(frozen_source_path(closure, reducer))
            self.assertEqual(reducer_path.read_bytes(), (REPO_ROOT / reducer).read_bytes())
            self.assertEqual(records[reducer]["source_sha256"], sha256(REPO_ROOT / reducer))
            frozen = Path(frozen_source_path(closure, extra))
            self.assertEqual(frozen.read_bytes(), (REPO_ROOT / extra).read_bytes())
            verify_candidate_source_closure(closure)
            frozen.write_bytes(frozen.read_bytes() + b"\n# modified fixture\n")
            with self.assertRaisesRegex(ValueError, "frozen candidate source changed"):
                verify_candidate_source_closure(closure)


    def test_source_closure_loads_installed_solidworks_owner_in_cold_process(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            closure = freeze_candidate_source_closure(root / "code", root / "artifacts", science_root=REPO_ROOT)
            source_ids = {item["source_id"] for item in closure["sources"]}
            self.assertIn("src/msplatform/adapters/solidworks/import_step_to_solidworks.py", source_ids)
            self.assertIn("src/msplatform/adapters/solidworks/installation.py", source_ids)
            self.assertNotIn("common/solidworks/import_step_to_solidworks.py", source_ids)
            self.assertNotIn("common/solidworks/installation.py", source_ids)
            code_root = Path(closure["code_root"])
            probe = (
                "import importlib,json,sys;"
                f"sys.path.insert(0,{str(code_root / 'src')!r});"
                "module=importlib.import_module('msplatform.adapters.solidworks.import_step_to_solidworks');"
                f"assert __import__('pathlib').Path(module.__file__).resolve().is_relative_to({str(code_root)!r});"
                "print(json.dumps({'module':module.__file__}))"
            )
            result = subprocess.run(
                [sys.executable, "-I", "-B", "-c", probe],
                cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            loaded = Path(json.loads(result.stdout)["module"]).resolve()
            self.assertEqual(loaded, code_root / "src/msplatform/adapters/solidworks/import_step_to_solidworks.py")

    def test_source_closure_rejects_invalid_extras_before_copy(self):
        for extra in (
            "../outside.py", str(Path(__file__).resolve()), "absent_source.py",
            "common/solidworks/import_step_to_solidworks.m",
            "src/msplatform/workflows/oa_candidate",
        ):
            with self.subTest(extra=extra), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                with self.assertRaises(ValueError):
                    freeze_candidate_source_closure(
                        root / "code", root / "artifacts", science_root=REPO_ROOT, extra_source_ids=(extra,),
                    )
                self.assertFalse((root / "code").exists())

    def test_source_closure_reads_only_declared_science_data_from_checkout(self):
        from msplatform.workflows.oa_candidate import candidate_source_closure as module
        self.assertTrue(set(module.SCIENCE_RELATIVE_PATHS) <= set(module.RELATIVE_PATHS))
        for source_id in module.RELATIVE_PATHS:
            if not source_id.startswith("src/msplatform/"):
                self.assertIn(source_id, module.SCIENCE_RELATIVE_PATHS)
                self.assertNotIn(Path(source_id).suffix.lower(), {".py", ".m", ".ps1", ".lua"})

    def test_source_closure_prepares_outside_checkout_with_only_science_data(self):
        from msplatform.workflows.oa_candidate import candidate_source_closure as module
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            science = root / "science"
            for source_id in module.SCIENCE_RELATIVE_PATHS:
                target = science / source_id
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(REPO_ROOT / source_id, target)
            closure = freeze_candidate_source_closure(
                root / "frozen/code", root / "artifacts", science_root=science,
            )
            verify_candidate_source_closure(closure)
            actual_science = {path.relative_to(science).as_posix() for path in science.rglob("*") if path.is_file()}
            self.assertEqual(actual_science, set(module.SCIENCE_RELATIVE_PATHS))
            self.assertFalse((Path(closure["code_root"]) / "common").exists())
            (science / module.SCIENCE_RELATIVE_PATHS[0]).unlink()
            with self.assertRaisesRegex(ValueError, "absent or escapes"):
                freeze_candidate_source_closure(root / "missing/code", root / "artifacts", science_root=science)
            self.assertFalse((root / "missing/code").exists())

    def test_installed_public_entry_first_prepare_uses_explicit_science_root(self):
        with tempfile.TemporaryDirectory(prefix="candidate-installed-entry-") as directory:
            root = Path(directory)
            wheelhouse = root / "wheelhouse"
            subprocess.run([
                sys._base_executable, "-m", "pip", "wheel", "--no-deps",
                "--wheel-dir", str(wheelhouse), str(REPO_ROOT),
            ], cwd=root, check=True, capture_output=True, text=True, timeout=180)
            installed = root / "installed"
            subprocess.run([
                sys.executable, "-m", "pip", "install", "--no-deps", "--no-index",
                "--find-links", str(wheelhouse), "--target", str(installed),
                "mass-spectrometry-analysis",
            ], cwd=root, check=True, capture_output=True, text=True, timeout=120)
            science = root / "science"
            for relative in (
                "config/project_registry.json",
                "src/msplatform/components/single_reflection_oa_tof/config",
                "src/msplatform/components/orthogonal_accelerator/component_contract.json",
                "src/msplatform/adapters/simion/resources/two_zone_accelerator.gem",
            ):
                source = REPO_ROOT / relative
                target = science / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                if source.is_dir():
                    shutil.copytree(source, target)
                else:
                    shutil.copyfile(source, target)
            artifacts = root / "artifacts"
            registration = self.registered_template_run(artifacts / "components" / "single_reflection_oa_tof_mass_analyzer")
            runtime_path = science / "src/msplatform/components/single_reflection_oa_tof/config/candidate_runtime.json"
            runtime = load_json(runtime_path)
            runtime["simion_template_run_id"] = registration.name
            runtime_path.write_text(json.dumps(runtime), encoding="utf-8")
            request = root / "request/design_request.json"
            request.parent.mkdir()
            self.candidate_run_inputs(request.parent)
            run_id = "20261121_120000__test__cross__installed-first-prepare"
            bootstrap = (
                "import sys;from pathlib import Path;sys.path.insert(0,sys.argv[1]);"
                "import msplatform.workflows.oa_candidate.run_candidate as entry;"
                "assert Path(entry.__file__).resolve().is_relative_to(Path(sys.argv[1]));"
                "sys.argv=sys.argv[2:];entry.main()"
            )
            result = subprocess.run([
                sys.executable, "-I", "-B", "-c", bootstrap, str(installed), "run_candidate",
                "--request", str(request), "--run-id", run_id, "--particle-source-seed", "20260720",
                "--science-root", str(science), "--dry-run",
            ], cwd=root, env={**os.environ, "MASS_SPECTROMETRY_ARTIFACT_ROOT": str(artifacts)},
                capture_output=True, text=True, encoding="utf-8", timeout=120)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("OATOF_CANDIDATE=EXECUTION_READY", result.stdout)
            plan = Path(result.stdout.strip().split("PLAN=", 1)[1])
            self.assertTrue(plan.is_file())
            self.assertEqual(load_json(plan)["run_id"], run_id)
            self.assertFalse(list(science.rglob("*.py")))
            self.assertTrue(registration.is_dir())


    def test_frozen_path_resolution_does_not_rehash_or_scan(self):
        from msplatform.workflows.oa_candidate import candidate_source_closure as module
        closure = {"schema_version": 2, "role": module.ROLE,
                   "code_root": str(REPO_ROOT), "sources": [{"source_id": "src/msplatform/workflows/oa_tof_design/single_reflection_analysis.py"}]}
        with mock.patch.object(module, "sha256") as digest, mock.patch.object(Path, "rglob") as scan:
            self.assertEqual(frozen_source_path(closure, "src/msplatform/workflows/oa_tof_design/single_reflection_analysis.py"),
                             str((REPO_ROOT / "src/msplatform/workflows/oa_tof_design/single_reflection_analysis.py").resolve()))
            digest.assert_not_called()
            scan.assert_not_called()
        with self.assertRaisesRegex(ValueError, "undeclared"):
            frozen_source_path(closure, "missing.py")
        closure["sources"] *= 2
        with self.assertRaisesRegex(ValueError, "duplicate"):
            frozen_source_path(closure, "src/msplatform/workflows/oa_tof_design/single_reflection_analysis.py")
        closure["sources"] = [{"source_id": "../escape.py"}]
        with self.assertRaisesRegex(ValueError, "invalid candidate source path"):
            frozen_source_path(closure, "../escape.py")


    def test_candidate_freeze_rejects_provider_api_version_before_copy(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for relative in (
                "src/msplatform/components/orthogonal_accelerator/component_contract.json",
                "src/msplatform/components/single_reflection_oa_tof/config/accelerator_dependency.json",
            ):
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes((REPO_ROOT / relative).read_bytes())
            provider_path = root / "src/msplatform/components/orthogonal_accelerator/component_contract.json"
            provider = json.loads(provider_path.read_text(encoding="utf-8"))
            provider["api_version"] = 3
            provider_path.write_text(json.dumps(provider), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "api_version"):
                freeze_candidate_source_closure(root / "frozen", root / "artifacts", science_root=root)
            self.assertFalse((root / "frozen").exists())


    def test_candidate_runtime_preflight_validates_registered_source_hashes(self):
        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            artifact_root = (
                root_path
                / "artifacts"
                / "projects"
                / "single_reflection_oa_tof_mass_analyzer"
            )
            registration = self.registered_template_run(artifact_root)
            runtime = root_path / "candidate_runtime.json"
            runtime.write_text(
                json.dumps(
                    {
                        "role": "oa_tof_candidate_runtime",
                        "simion_template_run_id": registration.name,
                    }
                ),
                encoding="utf-8",
            )
            with mock.patch.object(candidate_entry, "load_json", side_effect=lambda path: json.loads(runtime.read_text(encoding="utf-8")) if Path(path).name == "candidate_runtime.json" else load_json(path)):
                preflight = candidate_entry.validate_candidate_runtime(artifact_root, science_root=REPO_ROOT)
                self.assertTrue(preflight["template"].samefile(registration))
                source_iob = Path(preflight["registration"]["source_iob"])
                source_iob.write_bytes(b"mutated-after-registration")
                with self.assertRaisesRegex(ValueError, "SHA-256 changed"):
                    candidate_entry.validate_candidate_runtime(artifact_root, science_root=REPO_ROOT)


    def test_candidate_run_is_isolated_and_never_contains_promotion(self):
        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            inputs = self.candidate_run_inputs(root_path)
            artifact_root = root_path / "artifacts" / "projects" / "single_reflection_oa_tof_mass_analyzer"
            run_id = "20260720_120000__build__cross__design-candidate__zero-change"
            with mock.patch(
                "msplatform.compute.oa_simion_inputs.prepare_simion_inputs",
                side_effect=AssertionError("live compiler must not execute"),
            ):
                plan = prepare_candidate_run(
                    *inputs, run_id, artifact_root, particle_source_seed=20260713
                , science_root=REPO_ROOT)
            expected_run_root = artifact_root / "runs" / run_id
            run_root = Path(plan["run_root"])
            planning_root = Path(plan["planning_root"])
            code_root = Path(plan["execution_source_closure"]["code_root"])
            compiler = code_root / "src/msplatform/compute/oa_simion_inputs.py"
            compiler_log = planning_root / "logs/prepare_consumers.stdout.log"
            self.assertIn(f"SOURCE={compiler}", compiler_log.read_text(encoding="utf-8"))
            frozen_resolved = json.loads((planning_root / "inputs/candidate_resolved_geometry.json").read_text())
            from msplatform.backends.simion.oatof_inputs import render_fly2, render_resolved_lua
            from msplatform.workflows.oa_tof_design.sync_geometry_contract import render_program
            expected = {"oatof_resolved.lua": render_resolved_lua(frozen_resolved),
                        "oatof_ideal_grounded.lua": render_program(frozen_resolved),
                        "oatof_ideal_grounded.fly2": render_fly2(frozen_resolved, particle_source_seed=20260713)}
            for name, text in expected.items():
                self.assertEqual((planning_root / "inputs/prepared_consumers/simion" / name).read_text(), text)
            # GitHub Windows runners may expose the same temporary directory
            # through long and 8.3 path aliases.  Compare the existing project
            # root by file identity, then verify the not-yet-created suffix.
            self.assertTrue(run_root.parents[1].samefile(artifact_root))
            self.assertEqual(run_root.parent.name, "runs")
            self.assertEqual(run_root.name, run_id)
            self.assertFalse(expected_run_root.exists())
            self.assertTrue(planning_root.parents[1].samefile(artifact_root))
            self.assertEqual(planning_root.parent.name, "scratch")
            self.assertFalse(plan["formal_root"]["mutation_allowed"])
            self.assertEqual(plan["status"], "NEEDS_RUNTIME_INPUTS")
            self.assertFalse(plan["promotion"]["included"])
            self.assertFalse(plan["promotion"]["automatic"])
            self.assertNotIn("safe_to_promote", plan["promotion"])
            self.assertEqual(plan["stages"][-1]["stage_id"], "cad_candidate")
            self.assertEqual(plan["stages"][-1]["status"], "blocked_until_comsol_success")
            simion_stage = next(
                stage for stage in plan["stages"]
                if stage["stage_id"] == "simion_candidate"
            )
            self.assertEqual(
                simion_stage["status"],
                "blocked_requires_explicit_nonformal_template",
            )
            serialized = json.dumps(plan)
            self.assertNotIn("NEEDS_CROSS_SOLVER_RUNNER", serialized)
            self.assertNotIn("needs_integrated_candidate_runner", serialized)
            for stage in plan["stages"]:
                for key in ("model_path", "output_dir", "report_path"):
                    if key in stage:
                        Path(stage[key]).resolve().relative_to(run_root.resolve())
            comsol_stage = next(stage for stage in plan["stages"] if stage["stage_id"] == "comsol_candidate")
            self.assertEqual(Path(comsol_stage["environment"]["OATOF_RUNTIME_DIR"]), run_root / "comsol")
            self.assertEqual(
                set(plan["candidate_inputs"]),
                {"candidate_baseline.json", "candidate_resolved_geometry.json", "candidate_solver_numerics.json", "candidate_diff.json", "candidate_analysis_contract.json",
                 "candidate_runtime.json",
                 "candidate_proposal.json", "design_request.json",
                 "candidate_simion_resolved_lua", "candidate_simion_program", "candidate_simion_fly2",
                 "candidate_particle_table", "candidate_particle_source_validation"},
            )
            analysis_input = plan["candidate_inputs"]["candidate_analysis_contract.json"]
            self.assertEqual(analysis_input["sha256"], sha256(Path(analysis_input["path"])))
            self.assertEqual(Path(analysis_input["path"]).read_bytes(), (PROJECT_ROOT / "config/analysis_contract.json").read_bytes())
            self.assertTrue((planning_root / "run_config.template.json").is_file())
            config_template = load_json(planning_root / "run_config.template.json")
            self.assertNotIn("formal_gate_passed", config_template)
            self.assertNotIn("promotion_authorized", config_template)
            self.assertTrue((planning_root / "candidate_workflow_plan.json").is_file())
            closure = plan["execution_source_closure"]
            verify_candidate_source_closure(closure)
            source_ids = {item["source_id"] for item in closure["sources"]}
            self.assertEqual(source_ids, set(RELATIVE_PATHS) | set(_execution_resource_source_ids()) | set(enumerate_python_sources(
                REPO_ROOT, package_roots=("src/msplatform",), resource_suffixes=(".schema.json",))) | {
                "src/msplatform/components/single_reflection_oa_tof/config/resolved_geometry.json",
                "src/msplatform/components/single_reflection_oa_tof/config/analysis_contract.json",
            })
            self.assertTrue({
                "src/msplatform/components/orthogonal_accelerator/accelerator_time_focus.py",
                "src/msplatform/components/orthogonal_accelerator/component_contract.py",
                "src/msplatform/components/orthogonal_accelerator/component_contract.json",
                "src/msplatform/components/single_reflection_oa_tof/config/accelerator_dependency.json",
                "src/msplatform/components/orthogonal_accelerator/three_zone_ideal_theory.py",
                "src/msplatform/components/orthogonal_accelerator/two_zone_geometry.py",
                "src/msplatform/adapters/comsol/matlab/build_sectioned_geometry.m",
                "src/msplatform/adapters/comsol/matlab/build_accelerator_grids.m",
                "src/msplatform/adapters/simion/resources/build_two_zone_pa.lua",
                "src/msplatform/adapters/simion/resources/two_zone_accelerator.gem",
            }.issubset(source_ids))
            self.assertIn("src/msplatform/execution/resources/require_powershell7.ps1", source_ids)
            self.assertIn("src/msplatform/workflows/resources/oatof_lifecycle_preflight.ps1", source_ids)
            self.assertIn("src/msplatform/adapters/simion/resources/build_oatof_iob.lua", source_ids)
            code_root = Path(closure["code_root"]).resolve()
            for stage in plan["stages"]:
                for key in ("entrypoint", "task_script"):
                    if key not in stage:
                        continue
                    selected = Path(stage[key]).resolve()
                    if stage["stage_id"] == "cad_candidate" and key == "task_script":
                        self.assertEqual(selected, (run_root / "inputs/cad_export_task.m").resolve())
                        selected.relative_to((run_root / "inputs").resolve())
                        self.assertFalse(selected.exists(), "CAD task is generated by its owner at execution")
                    else:
                        selected.relative_to(code_root)
                        self.assertTrue(selected.is_file())
            for source_id in ("src/msplatform/adapters/solidworks/saved_comsol_model.py",
                              "src/msplatform/adapters/solidworks/resources/ms_export_oatof_to_solidworks.m",
                              "src/msplatform/adapters/solidworks/resources/export_oatof_cad_step.m",
                              "src/msplatform/adapters/solidworks/resources/oatof_cad_export_manifest.m"):
                self.assertIn(source_id, source_ids)
                self.assertEqual(Path(frozen_source_path(closure, source_id)), code_root / source_id)
                self.assertTrue((code_root / source_id).is_file())
            transformed = {
                item["source_id"]
                for item in closure["sources"]
                if item["transformations"]
            }
            self.assertFalse(transformed)
            for source_id in (
                "src/msplatform/adapters/comsol/matlab/workspace_paths.m",
                "src/msplatform/adapters/comsol/matlab/oatof_paths.m",
            ):
                record = next(item for item in closure["sources"] if item["source_id"] == source_id)
                self.assertEqual(record["transformations"], [])
                self.assertEqual(record["source_sha256"], record["sha256"])
                self.assertEqual((code_root / source_id).read_bytes(), (REPO_ROOT / source_id).read_bytes())
            live_root = str(REPO_ROOT.resolve()).encode()
            runtime_path = closure["runtime"]["python_executable"].encode()
            for item in closure["sources"]:
                frozen_path = code_root / item["source_id"]
                payload = frozen_path.read_bytes().replace(
                    runtime_path, b"<FROZEN_PYTHON_RUNTIME>"
                )
                self.assertNotIn(live_root, payload)
            with self.assertRaisesRegex(FileExistsError, "overwrite is forbidden"):
                prepare_candidate_run(
                    *inputs, run_id, artifact_root, particle_source_seed=20260713
                , science_root=REPO_ROOT)


    def test_candidate_seed_is_required_at_each_preparation_boundary(self):
        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            inputs = self.candidate_run_inputs(root_path)
            with self.assertRaisesRegex(ValueError, "explicit integer particle source seed"):
                prepare_candidate_run(
                    *inputs,
                    "20260727_165900__test__cross__missing-seed",
                    root_path / "artifacts" / "projects" / "single_reflection_oa_tof_mass_analyzer",
                 science_root=REPO_ROOT)
            with self.assertRaisesRegex(ValueError, "explicit particle source seed"):
                prepare_simion_inputs(SimionInputsRequest(
                    load_json(PROJECT_ROOT / "config/resolved_geometry.json"), root_path / "prepared", None))


    def test_candidate_comsol_adapter_uses_contract_and_run_config_authorities(self):
        source = (
            REPO_ROOT
            / "src/msplatform/adapters/comsol/matlab/run_candidate_contract_build.m"
        ).read_text(encoding="utf-8")
        self.assertIn("OATOF_CANDIDATE_RUN_CONFIG_PATH", source)
        self.assertIn("runConfig.run_instance.particle_count", source)
        self.assertIn("runConfig.inputs.candidate_particle_table", source)
        self.assertIn('oatof_execute_model("managed_two_zone_cpt",', source)
        self.assertNotIn('run_oatof_model(', source)
        for forbidden in (
            "MassAmu=",
            "FineTimestepNs=",
            "AcceleratorMeshHmaxMm=",
            "DriftTimestepNs=",
            "SolverMode=",
            "FieldMode=",
        ):
            self.assertNotIn(forbidden, source)


    def test_stage_source_identity_does_not_invalidate_upstream_for_cad_only_change(self):
        closure = {
            "sources": [
                {
                    "source_id": "src/msplatform/adapters/comsol/matlab/oatof_build_model_core.m",
                    "bytes": 1,
                    "sha256": "A" * 64,
                },
                {
                    "source_id": "src/msplatform/adapters/comsol/matlab/export_oatof_cad_step.m",
                    "bytes": 1,
                    "sha256": "B" * 64,
                },
                {
                    "source_id": "src/msplatform/workflows/oa_candidate/candidate_stage_execution.py",
                    "bytes": 1,
                    "sha256": "C" * 64,
                },
            ]
        }
        closure["code_root"] = str(PROJECT_ROOT.parents[1])
        comsol = {
            path.relative_to(PROJECT_ROOT.parents[1]).as_posix()
            for path in _stage_source_paths(closure, "comsol_candidate")
        }
        simion = {
            path.relative_to(PROJECT_ROOT.parents[1]).as_posix()
            for path in _stage_source_paths(closure, "simion_candidate")
        }
        cad = {
            path.relative_to(PROJECT_ROOT.parents[1]).as_posix()
            for path in _stage_source_paths(closure, "cad_candidate")
        }
        cad_source = "src/msplatform/adapters/comsol/matlab/export_oatof_cad_step.m"
        self.assertNotIn(cad_source, comsol)
        self.assertNotIn(cad_source, simion)
        self.assertIn(cad_source, cad)
        # Original byte-role IDs remain readable; current sources select only
        # the sole SolidWorks owner without invalidating upstream physics.
        current = "src/msplatform/adapters/solidworks/resources/export_oatof_cad_step.m"
        closure["sources"][1]["source_id"] = current
        for stage_id in ("comsol_candidate", "simion_candidate"):
            self.assertNotIn(current, {path.relative_to(PROJECT_ROOT.parents[1]).as_posix()
                                      for path in _stage_source_paths(closure, stage_id)})
        self.assertIn(current, {path.relative_to(PROJECT_ROOT.parents[1]).as_posix()
                                for path in _stage_source_paths(closure, "cad_candidate")})


    def _entry_preview_inputs(self, root):
        source = root / "source"
        source.mkdir()
        self.candidate_run_inputs(source)
        artifact = root / "artifacts"
        project = artifact / "components" / "single_reflection_oa_tof_mass_analyzer"
        registration = self.registered_template_run(project)
        runtime = root / "runtime.json"
        runtime.write_text(json.dumps({"role": "oa_tof_candidate_runtime",
            "simion_template_run_id": registration.name}), encoding="utf-8")
        return source, artifact, project, runtime

    def test_normal_cli_executes_the_same_completed_preview_without_repreparing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, artifact, project, runtime = self._entry_preview_inputs(root)
            argv = ["run_candidate", "--request", str(source / "design_request.json"),
                "--run-id", "20261031_201101__test__cross__preview-execute",
                "--particle-source-seed", "20260720", "--science-root", str(REPO_ROOT)]
            host = root / "preview_host_context.json"
            host.write_text(json.dumps(self.host_context(root)), encoding="utf-8")
            with mock.patch.dict(os.environ, {"MASS_SPECTROMETRY_ARTIFACT_ROOT": str(artifact)}), \
                    mock.patch.object(candidate_entry, "load_json", side_effect=lambda path: json.loads(runtime.read_text(encoding="utf-8")) if Path(path).name == "candidate_runtime.json" else load_json(path)), \
                    mock.patch.object(sys, "argv", [*argv, "--dry-run"]), \
                    mock.patch.object(candidate_entry, "run_candidate_workflow") as execute:
                candidate_entry.main()
                execute.assert_not_called()
            paths = list((project / "scratch").glob("*__cross__candidate-plan-*/candidate_workflow_plan.json"))
            self.assertEqual(len(paths), 1)
            plan_path = paths[0]
            plan = load_json(plan_path)
            original = {p: p.read_bytes() for p in plan_path.parent.rglob("*") if p.is_file()}
            callbacks = []
            def execute(plan_argument, executable, **kwargs):
                self.assertEqual(plan_argument, plan_path)
                self.assertEqual(executable, str(Path(sys.executable).resolve()))
                self.assertFalse(Path(plan["run_root"]).exists())
                callbacks.append(plan_argument)
                return Path(plan["run_root"]), {"candidate_decision": "candidate_rejected",
                    "store_run_id": "store-run", "store_run_path": str(root / "store-run"),
                    "store_stage_asset_id": "stage-asset"}
            with mock.patch.dict(os.environ, {"MASS_SPECTROMETRY_ARTIFACT_ROOT": str(artifact)}), \
                    mock.patch.object(sys, "argv", [*argv, "--simion-exe", sys.executable,
                        "--host-context", str(host), "--artifact-root", str(root / "store")]), \
                    mock.patch.object(candidate_entry, "write_candidate", side_effect=AssertionError("must not recompile")), \
                    mock.patch.object(candidate_entry, "prepare_candidate_run", side_effect=AssertionError("must not reprepare")), \
                    mock.patch.object(candidate_entry, "validate_candidate_runtime", side_effect=AssertionError("must not reread live defaults")), \
                    mock.patch.object(candidate_entry, "run_candidate_workflow", side_effect=execute):
                candidate_entry.main()
            self.assertEqual(callbacks, [plan_path])
            self.assertEqual({p: p.read_bytes() for p in original}, original)
            self.assertFalse(Path(plan["run_root"]).exists())

    def test_completed_preview_rejects_changed_explicit_authorities_without_writing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, _, project, runtime = self._entry_preview_inputs(root)
            numerics = root / "explicit_numerics.json"
            numerics.write_bytes((PROJECT_ROOT / "config/solver_numerics.json").read_bytes())
            campaign = root / "campaign.json"
            campaign.write_text('{"campaign_id":"fixture_campaign"}', encoding="utf-8")
            selection = root / "selection.json"
            run_id = "20261031_201102__test__cross__preview-authority"
            request = source / "design_request.json"
            proposal = source / "candidate_proposal.json"
            selection.write_text(json.dumps({"role": "oatof_campaign_selection", "campaign_id": "fixture_campaign",
                "campaign_run_id": "20261031_201100__test__cross__campaign", "experiment_id": "fixture",
                "candidate_run_id": run_id, "particle_source_seed": 20260720,
                "campaign_sha256": sha256(campaign), "request": {"path": str(request), "sha256": sha256(request)},
                "proposal": {"path": str(proposal), "sha256": sha256(proposal)}}), encoding="utf-8")
            arguments = dict(particle_source_seed=20260720, artifact_project_root=project,
                solver_numerics_contract=numerics, campaign_table=campaign, campaign_selection=selection)
            with mock.patch.object(candidate_entry, "load_json", side_effect=lambda path: json.loads(runtime.read_text(encoding="utf-8")) if Path(path).name == "candidate_runtime.json" else load_json(path)):
                plan_path = candidate_entry.prepare_execution(request, run_id, **arguments, science_root=REPO_ROOT)
            before = {p: p.read_bytes() for p in plan_path.parent.rglob("*") if p.is_file()}
            originals = {p: p.read_bytes() for p in (request, proposal, numerics, campaign, selection)}
            for case in ("seed", "numerics", "omitted_numerics", "campaign", "omitted_campaign", "request", "proposal"):
                changed = dict(arguments)
                if case == "seed": changed["particle_source_seed"] += 1
                elif case == "omitted_numerics": changed["solver_numerics_contract"] = None
                elif case == "omitted_campaign": changed.update(campaign_table=None, campaign_selection=None)
                elif case in {"numerics", "campaign", "proposal"}:
                    path = {"numerics": numerics, "campaign": campaign, "proposal": proposal}[case]
                    path.write_bytes(originals[path] + b" ")
                else:
                    request.write_bytes(originals[request] + b" ")
                    document = load_json(proposal)
                    document["request"]["sha256"] = sha256(request)
                    proposal.write_text(json.dumps(document), encoding="utf-8")
                try:
                    with self.subTest(case=case), self.assertRaisesRegex(ValueError, "preview.*new run identity"):
                        candidate_entry.prepare_execution(request, run_id, **changed, science_root=REPO_ROOT)
                finally:
                    for path, data in originals.items(): path.write_bytes(data)
                self.assertEqual({p: p.read_bytes() for p in before}, before)
                self.assertFalse(Path(load_json(plan_path)["run_root"]).exists())

    def test_preview_preserves_frozen_defaults_and_rejects_incomplete_or_existing_run(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, _, project, runtime = self._entry_preview_inputs(root)
            request = source / "design_request.json"
            run_id = "20261031_201103__test__cross__preview-default"
            with mock.patch.object(candidate_entry, "load_json", side_effect=lambda path: json.loads(runtime.read_text(encoding="utf-8")) if Path(path).name == "candidate_runtime.json" else load_json(path)):
                plan_path = candidate_entry.prepare_execution(request, run_id, particle_source_seed=20260720,
                    artifact_project_root=project, science_root=REPO_ROOT)
            before = plan_path.read_bytes()
            runtime.write_text("unreadable new live default", encoding="utf-8")
            with mock.patch.object(candidate_entry, "validate_candidate_runtime", side_effect=AssertionError("live default reinterpreted")):
                self.assertEqual(candidate_entry.prepare_execution(request, run_id, particle_source_seed=20260720,
                    artifact_project_root=project, science_root=REPO_ROOT), plan_path)
            run = Path(load_json(plan_path)["run_root"])
            run.mkdir()
            marker = run / "existing.txt"
            marker.write_text("existing target must remain unchanged", encoding="utf-8")
            with self.assertRaisesRegex(FileExistsError, "candidate run already exists"):
                candidate_entry.prepare_execution(request, run_id, particle_source_seed=20260720, artifact_project_root=project, science_root=REPO_ROOT)
            self.assertEqual(marker.read_text(), "existing target must remain unchanged")
            self.assertEqual(plan_path.read_bytes(), before)
            partial = project / "scratch" / ("20261031_201104__cross__candidate-entry-" + sha256(request)[:8].lower())
            contracts = partial / "candidate_contracts"
            contracts.mkdir(parents=True)
            sentinel = contracts / "partial.json"
            sentinel.write_text("incomplete", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "incomplete.*new run identity"):
                candidate_entry.prepare_execution(request, "20261031_201104__test__cross__preview-incomplete",
                    particle_source_seed=20260720, artifact_project_root=project, science_root=REPO_ROOT)
            self.assertEqual(sentinel.read_text(), "incomplete")
            self.assertEqual(plan_path.read_bytes(), before)

    def test_single_candidate_entry_compiles_one_fixed_plan_without_commercial_tools(self):
        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            source = root_path / "source"
            source.mkdir()
            self.candidate_run_inputs(source)
            artifact_root = root_path / "artifacts" / "projects" / "single_reflection_oa_tof_mass_analyzer"
            registration = self.registered_template_run(
                artifact_root,
                "20260727_102100__build__simion__candidate-layout-template-workspace",
            )
            runtime = root_path / "candidate_runtime.json"
            runtime.write_text(
                json.dumps(
                    {
                        "role": "oa_tof_candidate_runtime",
                        "simion_template_run_id": registration.name,
                    }
                ),
                encoding="utf-8",
            )
            with mock.patch.object(candidate_entry, "load_json", side_effect=lambda path: json.loads(runtime.read_text(encoding="utf-8")) if Path(path).name == "candidate_runtime.json" else load_json(path)):
                plan_path = candidate_entry.prepare_execution(
                    source / "design_request.json",
                    "20260727_171000__test__cross__single-entry-dry-run",
                    particle_source_seed=20260720,
                    artifact_project_root=artifact_root,
                 science_root=REPO_ROOT)
                second_plan_path = candidate_entry.prepare_execution(
                    source / "design_request.json",
                    "20260727_171001__test__cross__single-entry-dry-run",
                    particle_source_seed=20260720,
                    artifact_project_root=artifact_root,
                 science_root=REPO_ROOT)
            plan = load_json(plan_path)
            second_plan = load_json(second_plan_path)
            self.assertEqual(
                [stage["stage_id"] for stage in plan["stages"]],
                [
                    "comsol_candidate",
                    "simion_candidate",
                    "cad_candidate",
                ],
            )
            for name in (
                "candidate_baseline.json",
                "candidate_resolved_geometry.json",
                "candidate_solver_numerics.json",
                "candidate_diff.json",
            ):
                self.assertEqual(
                    plan["candidate_inputs"][name]["sha256"],
                    second_plan["candidate_inputs"][name]["sha256"],
                )
            self.assertFalse(Path(plan["run_root"]).exists())


    def test_campaign_table_and_selection_are_frozen_into_child_manifest(self):
        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            source = root_path / "source"
            source.mkdir()
            self.candidate_run_inputs(source)
            artifact_root = (
                root_path
                / "artifacts"
                / "projects"
                / "single_reflection_oa_tof_mass_analyzer"
            )
            registration = self.registered_template_run(
                artifact_root,
                "20260727_102100__build__simion__candidate-layout-template-workspace",
            )
            runtime = root_path / "candidate_runtime.json"
            runtime.write_text(
                json.dumps(
                    {
                        "role": "oa_tof_candidate_runtime",
                        "simion_template_run_id": registration.name,
                    }
                ),
                encoding="utf-8",
            )
            run_id = "20260731_232000__test__cross__campaign-child"
            campaign = root_path / "experiment_campaign.json"
            campaign.write_text(
                json.dumps({"campaign_id": "fixture_campaign"}), encoding="utf-8"
            )
            selection = root_path / "campaign_selection.json"
            selection.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "role": "oatof_campaign_selection",
                        "campaign_id": "fixture_campaign",
                        "campaign_run_id": "20260731_231900__test__cross__campaign-parent",
                        "experiment_id": "fixture_row",
                        "candidate_run_id": run_id,
                        "particle_source_seed": 20260720,
                        "campaign_sha256": sha256(campaign),
                        "request": {
                            "path": str(source / "design_request.json"),
                            "sha256": sha256(source / "design_request.json"),
                        },
                        "proposal": {
                            "path": str(source / "candidate_proposal.json"),
                            "sha256": sha256(source / "candidate_proposal.json"),
                        },
                    }
                ),
                encoding="utf-8",
            )
            with mock.patch.object(candidate_entry, "load_json", side_effect=lambda path: json.loads(runtime.read_text(encoding="utf-8")) if Path(path).name == "candidate_runtime.json" else load_json(path)):
                plan_path = candidate_entry.prepare_execution(
                    source / "design_request.json",
                    run_id,
                    particle_source_seed=20260720,
                    artifact_project_root=artifact_root,
                    campaign_table=campaign,
                    campaign_selection=selection,
                 science_root=REPO_ROOT)
            plan = load_json(plan_path)
            self.assertEqual(plan["campaign_binding"]["experiment_id"], "fixture_row")
            self.assertIn("experiment_campaign", plan["candidate_inputs"])
            self.assertIn("campaign_selection", plan["candidate_inputs"])
            child_root, _ = run_candidate_workflow(plan_path, sys.executable,
                stage_executor=self.native_fake_executor([]))
            manifest = load_json(child_root / "run_manifest.json")
            self.assertEqual(
                manifest["campaign_binding"]["campaign_sha256"], sha256(campaign)
            )
            self.assertEqual(
                manifest["inputs"]["campaign_selection"]["sha256"],
                plan["campaign_binding"]["selection_sha256"],
            )


    def test_candidate_template_requires_successful_registered_template_build_run(self):
        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            artifact_root = root_path / "artifacts" / "projects" / "single_reflection_oa_tof_mass_analyzer"
            registration = self.registered_template_run(artifact_root)
            record = _registered_candidate_template(registration, artifact_root)
            self.assertEqual(record["source_iob"].name, "layout.iob")
            failed = load_json(registration / "summary.json")
            failed["status"] = "failed"
            (registration / "summary.json").write_text(json.dumps(failed), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "not a successful structure-only"):
                _registered_candidate_template(registration, artifact_root)


    def test_candidate_template_accepts_equivalent_noncanonical_manifest_path(self):
        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            artifact_root = root_path / "artifacts" / "projects" / "single_reflection_oa_tof_mass_analyzer"
            registration = self.registered_template_run(artifact_root)
            manifest_path = registration / "run_manifest.json"
            manifest = load_json(manifest_path)
            source_iob = Path(manifest["inputs"]["source_iob"]["path"])
            spelling_anchor = source_iob.parent / "equivalent_spelling"
            spelling_anchor.mkdir()
            manifest["inputs"]["source_iob"]["path"] = str(
                spelling_anchor / ".." / source_iob.name
            )
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            record = _registered_candidate_template(registration, artifact_root)
            self.assertEqual(record["source_iob"], source_iob.resolve())


    def test_candidate_template_reports_manifest_hash_mismatch_by_field(self):
        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            artifact_root = root_path / "artifacts" / "projects" / "single_reflection_oa_tof_mass_analyzer"
            registration = self.registered_template_run(artifact_root)
            manifest_path = registration / "run_manifest.json"
            manifest = load_json(manifest_path)
            manifest["inputs"]["source_iob"]["sha256"] = "0" * 64
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "manifest SHA-256 differs: source_iob"):
                _registered_candidate_template(registration, artifact_root)


    def test_candidate_prepare_freezes_only_registered_template_sources(self):
        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            artifact_root = root_path / "artifacts" / "projects" / "single_reflection_oa_tof_mass_analyzer"
            registration = self.registered_template_run(artifact_root)
            candidate_inputs = root_path / "candidate_inputs"
            candidate_inputs.mkdir()
            inputs = self.candidate_run_inputs(candidate_inputs)
            plan = prepare_candidate_run(
                *inputs,
                "20260726_121000__build__cross__design-candidate__zero-change",
                artifact_root,
                particle_source_seed=20260713,
                simion_template_run=registration,
             science_root=REPO_ROOT)
            self.assertEqual(plan["status"], "EXECUTION_READY")
            stage = next(item for item in plan["stages"] if item["stage_id"] == "simion_candidate")
            self.assertEqual(stage["status"], "ready")
            self.assertNotIn("structural_acceptance", [item["stage_id"] for item in plan["stages"]])
            self.assertEqual(stage["template_input"]["role"], "oa_tof_candidate_simion_layout_template")
            self.assertTrue(Path(stage["template_input"]["files"]["iob"]["path"]).is_file())
            self.assertTrue(Path(stage["template_input"]["files"]["con"]["path"]).is_file())
            from msplatform.workflows.oa_candidate import prepare_candidate_run as preparation
            observe = preparation.run_observed_process
            payload = b"discarded compiler header\n" + b"x" * 6000 + "\nRuntimeError: 实际编译失败\n".encode()

            def fail_compiler(_command, **kwargs):
                # Exercise the same public observer and real stderr transport;
                # this deliberate Python failure is not a solver result.
                return observe([sys.executable, "-c",
                    f"import sys;sys.stderr.buffer.write({payload!r});sys.exit(17)"], **kwargs)

            with mock.patch.object(preparation, "run_observed_process", side_effect=fail_compiler):
                with self.assertRaises(ValueError) as failed:
                    prepare_candidate_run(*inputs,
                        "20260726_121001__build__cross__design-candidate__compiler-failure", artifact_root,
                        particle_source_seed=20260713, simion_template_run=registration, science_root=REPO_ROOT)
            message = str(failed.exception)
            self.assertIn("exit_code=17", message)
            self.assertIn("prepare_consumers.stderr.log", message)
            detail = message.split("stderr_tail=\n", 1)[1]
            self.assertEqual(detail, payload[-4096:].decode("utf-8"))
            self.assertNotIn("discarded compiler header", detail)
            self.assertIn("RuntimeError: 实际编译失败", detail)


    def test_candidate_workflow_rejects_missing_template_before_run_start(self):
        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            artifact_root = root_path / "artifacts" / "projects" / "single_reflection_oa_tof_mass_analyzer"
            source = root_path / "candidate_inputs"
            source.mkdir()
            plan = prepare_candidate_run(
                *self.candidate_run_inputs(source),
                "20260726_121001__build__cross__design-candidate__missing-template",
                artifact_root,
                particle_source_seed=20260713,
             science_root=REPO_ROOT)
            plan_path = Path(plan["planning_root"]) / "candidate_workflow_plan.json"
            with mock.patch(
                "msplatform.workflows.oa_candidate.run_candidate_workflow.start_candidate_run"
            ) as start:
                with self.assertRaisesRegex(
                    ValueError, "not execution-ready: NEEDS_RUNTIME_INPUTS"
                ):
                    candidate_workflow._prepare_execution_request(
                        plan_path, sys.executable, None, None, host_context=self.host_context(root_path))
            start.assert_not_called()
            self.assertFalse(Path(plan["run_root"]).exists())


    def test_template_registration_is_structure_only_and_rejects_prohibited_sources(self):
        script = (PROJECT_ROOT.parents[1] / "adapters/simion/resources" / "register_candidate_layout_template.ps1").read_text(encoding="utf-8")
        for token in (
            "SourceIobPath", "SourceConPath", "oa_tof_simion_candidate_layout_template_build",
            "-TemplateStructureOnly", "formal', 'archive', 'history", "particle_fly_executed = $false",
        ):
            self.assertIn(token, script)
        self.assertNotIn("Copy-Item", script)
        self.assertNotIn(" --nogui fly", script)


    def test_candidate_inputs_cannot_come_from_formal_artifacts(self):
        with tempfile.TemporaryDirectory() as root:
            artifact_root = Path(root) / "artifacts" / "projects" / "single_reflection_oa_tof_mass_analyzer"
            formal = artifact_root / "formal" / "inputs"
            formal.mkdir(parents=True)
            inputs = self.candidate_run_inputs(formal)
            with self.assertRaisesRegex(ValueError, "must not be sourced from formal"):
                prepare_candidate_run(
                    *inputs, "20260720_120001__build__cross__design-candidate__formal-source",
                    artifact_root, particle_source_seed=20260713,
                 science_root=REPO_ROOT)


    def test_workflow_rejects_automatic_promotion(self):
        workflow = load_json(PROJECT_ROOT / "config" / "candidate_workflow.json")
        workflow["published_reference_policy"]["automatic_promotion"] = True
        with self.assertRaisesRegex(ValueError, "disable automatic promotion"):
            validate_workflow(workflow)

    def test_workflow_preserves_reference_protection_and_rejects_old_contract(self):
        for case in ("read_only", "old_policy", "old_field", "old_schema"):
            with self.subTest(case=case):
                workflow = load_json(PROJECT_ROOT / "config" / "candidate_workflow.json")
                if case == "read_only":
                    workflow["published_reference_policy"]["published_reference_is_read_only_during_candidate_run"] = False
                elif case == "old_policy":
                    workflow["formal_policy"] = dict(workflow["published_reference_policy"])
                elif case == "old_field":
                    workflow["published_reference_policy"]["formal_is_read_only_during_candidate_run"] = True
                else:
                    workflow["schema_version"] = 1
                with self.assertRaisesRegex(ValueError, "candidate workflow|unsupported candidate"):
                    validate_workflow(workflow)


    def test_candidate_baseline_and_resolved_hashes_must_match(self):
        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            inputs = self.candidate_run_inputs(root_path)
            inputs[0].write_text(inputs[0].read_text(encoding="utf-8") + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "hashes do not match"):
                prepare_candidate_run(
                    *inputs, "20260720_120002__build__cross__design-candidate__hash-mismatch",
                    root_path / "artifacts" / "projects" / "single_reflection_oa_tof_mass_analyzer",
                    particle_source_seed=20260713,
                 science_root=REPO_ROOT)


    def test_materialized_summary_is_not_promotion_or_a_second_publication(self):
        with tempfile.TemporaryDirectory() as root:
            _, run_root, plan = self.materialize_candidate_run(Path(root))
            runtime_plan = load_json(run_root / "candidate_workflow_plan.json")
            executor = self.native_fake_executor([])
            rows = [dict(stage_id=stage["stage_id"], status="success", execution="executed",
                         evidence=executor(stage, runtime_plan, sys.executable)) for stage in runtime_plan["stages"]]
            summary = candidate_workflow._finalize_candidate_summary(run_root, "success", rows)
            self.assertEqual(summary["candidate_decision"], "candidate_accepted_not_promoted")
            self.assertFalse(summary["recorded_release_modified"])
            self.assertNotIn("safe_to_promote", summary)
            self.assertFalse((run_root / "run_manifest.json").exists())
            config = load_json(run_root / "run_config.json")
            self.assertEqual(config["input_sha256"]["candidate_analysis_contract.json"],
                             plan["candidate_inputs"]["candidate_analysis_contract.json"]["sha256"])


    def test_failed_and_interrupted_summaries_preserve_scientific_failure(self):
        cases = (("failed", "comsol_candidate", "20260720_130001"),
                 ("interrupted", "simion_candidate", "20260720_130002"))
        for status, failure_stage, stamp in cases:
            with self.subTest(status=status), tempfile.TemporaryDirectory() as root:
                _, run_root, plan = self.materialize_candidate_run(Path(root), stamp)
                stage_status = "failed" if status == "failed" else "interrupted"
                summary = candidate_workflow._finalize_candidate_summary(
                    run_root, status, self.stage_results(plan, stage_status, failure_stage), failure_stage)
                self.assertEqual(summary["status"], status)
                self.assertEqual(summary["candidate_decision"], "no_candidate_decision")
                self.assertFalse((run_root / "run_manifest.json").exists())


    def test_planned_inputs_cannot_change_before_atomic_run_start(self):
        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            artifact_root = root_path / "artifacts" / "projects" / "single_reflection_oa_tof_mass_analyzer"
            source = root_path / "source"
            source.mkdir()
            inputs = self.candidate_run_inputs(source)
            plan = prepare_candidate_run(
                *inputs, "20260720_130003__build__cross__design-candidate__tamper",
                artifact_root, particle_source_seed=20260713,
             science_root=REPO_ROOT)
            planning_root = Path(plan["planning_root"])
            frozen_baseline = planning_root / "inputs" / "candidate_baseline.json"
            frozen_baseline.write_text(frozen_baseline.read_text(encoding="utf-8") + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "changed before run start"):
                start_candidate_run(planning_root / "candidate_workflow_plan.json")
            self.assertFalse(Path(plan["run_root"]).exists())


    def test_prepared_solver_text_cannot_change_before_atomic_run_start(self):
        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            artifact_root = root_path / "artifacts" / "projects" / "single_reflection_oa_tof_mass_analyzer"
            source = root_path / "source"
            source.mkdir()
            plan = prepare_candidate_run(
                *self.candidate_run_inputs(source),
                "20260720_130004__build__cross__design-candidate__text-tamper",
                artifact_root, particle_source_seed=20260713,
             science_root=REPO_ROOT)
            planning_root = Path(plan["planning_root"])
            for name in ("oatof_resolved.lua", "oatof_ideal_grounded.lua", "oatof_ideal_grounded.fly2"):
                with self.subTest(name=name):
                    program = planning_root / "inputs" / "prepared_consumers" / "simion" / name
                    original = program.read_bytes()
                    try:
                        program.write_bytes(original + b"-- changed\n")
                        with self.assertRaisesRegex(ValueError, "changed before run start"):
                            start_candidate_run(planning_root / "candidate_workflow_plan.json")
                        self.assertFalse(Path(plan["run_root"]).exists())
                        self.assertFalse((planning_root / "materialized_run").exists())
                    finally:
                        program.write_bytes(original)
                    self.assertEqual(program.read_bytes(), original)


    def test_frozen_candidate_source_tamper_blocks_start_and_extra_files(self):
        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            artifact_root = root_path / "artifacts" / "projects" / "single_reflection_oa_tof_mass_analyzer"
            source = root_path / "source"
            source.mkdir()
            plan = prepare_candidate_run(
                *self.candidate_run_inputs(source),
                "20260720_130010__build__cross__design-candidate__source-modified",
                artifact_root, particle_source_seed=20260713,
             science_root=REPO_ROOT)
            planning_root = Path(plan["planning_root"])
            code_root = Path(plan["execution_source_closure"]["code_root"])
            target = code_root / "src/msplatform/execution/resources/require_powershell7.ps1"
            original = target.read_bytes()
            extra = code_root / "undeclared.py"
            for case in ("modified", "extra"):
                with self.subTest(case=case):
                    try:
                        if case == "modified":
                            target.write_bytes(original + b"\n# tampered\n")
                        else:
                            extra.write_text("raise RuntimeError('undeclared')\n", encoding="utf-8")
                        with self.assertRaisesRegex(ValueError, "frozen candidate source changed|missing or extra"):
                            start_candidate_run(planning_root / "candidate_workflow_plan.json")
                        self.assertFalse(Path(plan["run_root"]).exists())
                        self.assertFalse((planning_root / "materialized_run").exists())
                    finally:
                        target.write_bytes(original)
                        extra.unlink(missing_ok=True)
                    self.assertEqual(target.read_bytes(), original)
                    self.assertFalse(extra.exists())


    def test_static_particle_source_uses_public_release_owner(self):
        from msplatform.workflows.oa_candidate.prepare_candidate_run import verify_prepared_particle_source
        with tempfile.TemporaryDirectory() as root:
            _, _, plan = self.materialize_candidate_run(Path(root))
            record = plan["candidate_inputs"]["candidate_particle_table"]
            output = Path(record["path"])
            self.assertEqual(sha256(output).upper(),
                "6287A54475008111A7F8AF87329F8AD08911066A564C508CFD424577D693229E")
            self.assertEqual(len(output.read_bytes().splitlines()), 100)
            self.assertEqual(output.read_bytes().count(b"\r\n"), 100)
            self.assertNotIn("static_inputs", [stage["stage_id"] for stage in plan["stages"]])
            verify_prepared_particle_source(plan)
            with mock.patch.object(candidate_workflow, "_run_command", side_effect=AssertionError("no native")):
                with self.assertRaisesRegex(ValueError, "unsupported candidate native stage"):
                    execute_stage({"stage_id": "static_inputs"}, plan, "unused")
            changed = copy.deepcopy(plan)
            changed["run_instance"]["particle_source_seed"] += 1
            with self.assertRaisesRegex(ValueError, "frozen seed or provider"):
                verify_prepared_particle_source(changed)
            output.write_bytes(output.read_bytes() + b"changed")
            with self.assertRaisesRegex(ValueError, "source or validation changed"):
                verify_prepared_particle_source(plan)


    def test_prepared_source_refuses_missing_frozen_provider_without_live_fallback(self):
        from msplatform.workflows.oa_candidate import prepare_candidate_run as preparation
        freeze = preparation.freeze_candidate_source_closure
        def without_provider(*args, **kwargs):
            closure = freeze(*args, **kwargs)
            provider = "src/msplatform/particle_release/dotnet_gaussian_box_ion11.py"
            (Path(closure["code_root"]) / provider).unlink()
            closure["sources"] = [row for row in closure["sources"] if row["source_id"] != provider]
            return closure
        with tempfile.TemporaryDirectory() as root:
            with mock.patch.object(preparation, "freeze_candidate_source_closure", side_effect=without_provider):
                with self.assertRaisesRegex(ValueError, "frozen Candidate consumer compiler failed") as caught:
                    self.prepared_workflow_plan(Path(root), "20261202_180100")
            self.assertIn("dotnet_gaussian_box_ion11", str(caught.exception))
            self.assertFalse(list(Path(root).rglob("oatof_candidate_N100.ion")))


    def test_frozen_candidate_source_tamper_blocks_stage_and_finalize(self):
        with tempfile.TemporaryDirectory() as root:
            _, run_root, plan = self.materialize_candidate_run(Path(root))
            runtime_plan = load_json(run_root / "candidate_workflow_plan.json")
            code_root = Path(
                runtime_plan["execution_source_closure"]["code_root"]
            )
            target = code_root / "src/msplatform/execution/resources/require_powershell7.ps1"
            target.write_text(
                target.read_text(encoding="utf-8") + "\n# tampered\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(
                ValueError, "frozen candidate source changed"
            ):
                execute_stage(runtime_plan["stages"][0], runtime_plan, "unused")
            with self.assertRaisesRegex(
                ValueError, "frozen candidate source changed"
            ):
                candidate_workflow._finalize_candidate_summary(
                    run_root, "success", self.stage_results(plan)
                )


    def test_integrated_runner_success_closes_one_root_manifest(self):
        with tempfile.TemporaryDirectory() as root:
            artifact_root, plan_path = self.native_workflow_plan(
                Path(root), "20260720_140000"
            )
            observed = []

            fake_executor = self.native_fake_executor(observed)

            run_root, summary = run_candidate_workflow(
                plan_path, sys.executable, stage_executor=fake_executor
            )
            expected = ["comsol_candidate", "simion_candidate", "cad_candidate"]
            self.assertEqual(observed, expected)
            self.assertEqual([item["stage_id"] for item in summary["stages"]], expected)
            self.assertEqual(summary["acceptance_scope"], "structural_build_and_contract")
            self.assertFalse(summary["performance_claim_allowed"])
            self.assertEqual(load_json(run_root / "run_manifest.json")["status"], "success")
            outer = load_json(Path(summary["store_run_path"]) / "run_manifest.json")
            self.assertEqual(outer["execution_status"], "succeeded")


    def test_integrated_runner_terminal_faults_close_remaining_stages(self):
        cases = (("failed", "simion_candidate", CandidateWorkflowError, "20260720_140001"),
                 ("interrupted", "cad_candidate", CandidateWorkflowInterrupted, "20260720_140002"),
                 ("timeout", "comsol_candidate", CandidateWorkflowTimedOut, "20260720_140003"))
        for outcome, stop_stage, exception_type, stamp in cases:
            with self.subTest(outcome=outcome), tempfile.TemporaryDirectory() as root:
                artifact_root, plan_path = self.native_workflow_plan(
                    Path(root), stamp
                )

                base_executor = self.native_fake_executor([])
                def fake_executor(stage, plan, _simion):
                    if stage["stage_id"] == stop_stage:
                        if outcome == "interrupted":
                            raise KeyboardInterrupt("test interruption")
                        if outcome == "timeout":
                            raise StageTimedOut("test timeout")
                        raise RuntimeError("test failure")
                    return base_executor(stage, plan, _simion)

                with self.assertRaises(exception_type) as caught:
                    run_candidate_workflow(
                        plan_path, sys.executable, stage_executor=fake_executor
                    )
                run_root = caught.exception.run_root
                summary = load_json(run_root / "summary.json")
                expected_status = "failed" if outcome == "timeout" else outcome
                self.assertEqual(summary["status"], expected_status)
                self.assertEqual(summary["failure_stage"], stop_stage)
                statuses = {item["stage_id"]: item["status"] for item in summary["stages"]}
                self.assertEqual(statuses[stop_stage], expected_status)
                if outcome == "timeout":
                    failed_stage = next(
                        item for item in summary["stages"]
                        if item["stage_id"] == stop_stage
                    )
                    self.assertEqual(failed_stage["failure_class"], "timeout")
                later = False
                for item in summary["stages"]:
                    if later:
                        self.assertEqual(item["status"], "blocked")
                    later = later or item["stage_id"] == stop_stage
                self.assertEqual(load_json(run_root / "run_manifest.json")["status"], expected_status)


    def test_cross_acceptance_requires_identical_candidate_particle_tables(self):
        with tempfile.TemporaryDirectory() as root:
            run_root = Path(root)
            files = {}
            for name in (
                "particle_table", "model", "sync_report", "iob", "ion_n100", "stage_summary",
                "runtime_report", "transport_diagnostics", "cad_report", "analysis_request", "analysis_receipt",
            ):
                path = run_root / f"{name}.dat"
                content = "\n".join(["same particle table"] * 100) if name in ("particle_table", "ion_n100") else "evidence"
                path.write_text(content, encoding="utf-8")
                files[name] = str(path)
            particle_csv = run_root / "simion_particles.csv"
            particle_csv.write_text("Ion\n" + "\n".join(str(index) for index in range(1, 101)) + "\n", encoding="utf-8")
            transport_summary = run_root / "simion_transport_summary.json"
            transport_summary.write_text(json.dumps({
                "status": "success", "expected_particle_count": 100, "trajectory_quality": 8,
                "emitted": 100, "crossed": 100, "hit": 100,
                "ion": {"sha256": sha256(Path(files["ion_n100"]))},
                "particle_csv": {"sha256": sha256(particle_csv)},
            }), encoding="utf-8")
            files["particle_csv"] = str(particle_csv)
            files["transport_summary"] = str(transport_summary)
            plan = {
                "run_root": str(run_root),
                "candidate_inputs": {"candidate_particle_table": {
                    "path": files["particle_table"], "sha256": sha256(Path(files["particle_table"]))}},
                "stage_results_so_far": [
                    {"stage_id": "comsol_candidate", "evidence": {
                        "model": files["model"], "sync_report": files["sync_report"],
                        "analysis_request": files["analysis_request"], "analysis_receipt": files["analysis_receipt"],
                    }},
                    {"stage_id": "simion_candidate", "evidence": {
                        "iob": files["iob"], "ion_n100": files["ion_n100"], "stage_summary": files["stage_summary"],
                        "runtime_report": files["runtime_report"], "transport_summary": files["transport_summary"],
                        "particle_csv": files["particle_csv"], "transport_diagnostics": files["transport_diagnostics"],
                    }},
                    {"stage_id": "cad_candidate", "evidence": {"cad_report": files["cad_report"]}},
                ],
            }
            rows = [dict(item, status="success", execution="reused") for item in plan["stage_results_so_far"]]
            source_root = run_root / "frozen"
            source_root.mkdir()
            witness = source_root / "inert.txt"
            witness.write_text("inert source guard fixture")
            plan.update(stages=[{"stage_id": row["stage_id"]} for row in rows], execution_source_closure={
                "schema_version": 2, "role": "oa_tof_candidate_execution_source_closure", "code_root": str(source_root),
                "runtime": {"python_executable": sys.executable, "python_sha256": sha256(Path(sys.executable))},
                "sources": [{"source_id": "inert.txt", "bytes": witness.stat().st_size, "sha256": sha256(witness)}]})
            plan_path = run_root / "candidate_workflow_plan.json"
            plan_path.write_text(json.dumps(plan))
            (run_root / "run_config.json").write_text(json.dumps({"run_id": run_root.name}))
            def complete():
                plan_path.write_text(json.dumps(plan))
                return candidate_workflow._finalize_candidate_summary(run_root, "success", copy.deepcopy(rows))
            with mock.patch.object(candidate_workflow, "calculate", wraps=candidate_workflow.calculate) as calculation:
                summary = complete()
            calculation.assert_called_once()
            selected_request = calculation.call_args.args[0]
            self.assertEqual(selected_request.reference_source, Path(files["particle_table"]))
            self.assertEqual((selected_request.expected_particle_count, selected_request.expected_trajectory_quality), (100, 8))
            self.assertEqual(summary["candidate_decision"], "candidate_accepted_not_promoted")
            self.assertEqual([row["execution"] for row in summary["stages"]], ["reused"] * 3)
            with self.assertRaisesRegex(ValueError, "unsupported candidate native stage"):
                execute_stage({"stage_id": "structural_acceptance"}, {}, "unused")
            evidence = {"acceptance": str(run_root / "results/candidate_acceptance.json")}
            acceptance = load_json(Path(evidence["acceptance"]))
            self.assertEqual(acceptance["scope"], "structural_build_and_contract")
            self.assertTrue(acceptance["shared_particle_table_sha256"])
            self.assertEqual(acceptance["comsol_simion_particle_level_comparison"], "not_run")
            source_sha = sha256(Path(files["particle_table"]))
            expected_wire = {"schema_version": 1, "role": "oa_tof_candidate_acceptance", "status": "success",
                "scope": "structural_build_and_contract", "performance_claim_allowed": False,
                "recorded_release_modified": False, "source_sha256": source_sha,
                "shared_particle_table_sha256": source_sha, "simion_transport_particles": 100,
                "simion_transport_evidence_only": True, "comsol_simion_particle_level_comparison": "not_run",
                "evidence": {row["stage_id"]: row["evidence"] for row in rows}}
            expected_bytes = (json.dumps(expected_wire, ensure_ascii=False, indent=2) + "\n").replace("\n", os.linesep).encode("utf-8")
            self.assertEqual(Path(evidence["acceptance"]).read_bytes(), expected_bytes)
            particle_csv.write_text("Ion\n1\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "transport evidence is incomplete or changed"):
                complete()
            particle_csv.write_text(
                "Ion\n" + "\n".join(str(index) for index in range(1, 101)) + "\n", encoding="utf-8"
            )
            Path(files["ion_n100"]).write_text("different", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "particle tables differ"):
                complete()
            Path(files["particle_table"]).write_text("changed frozen reference", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "frozen candidate particle source"):
                complete()
            witness.write_bytes(b"changed frozen owner")
            with self.assertRaisesRegex(ValueError, "frozen candidate source changed"):
                complete()
            self.assertEqual(Path(evidence["acceptance"]).read_bytes(), expected_bytes)
            retained = candidate_workflow._failure_results(plan["stages"], copy.deepcopy(rows),
                "structural_acceptance", status="failed", error="final source/transport rejection")
            self.assertEqual(retained, rows)
            negative = candidate_workflow._finalize_candidate_summary(run_root, "failed", retained, "structural_acceptance")
            self.assertEqual(negative["status"], "failed")
            self.assertEqual(negative["candidate_decision"], "no_candidate_decision")
            self.assertEqual(negative["stages"], rows)


    def test_candidate_source_closure_freezes_shared_n100_transport_mechanism(self):
        required = {
            "src/msplatform/adapters/comsol/matlab/add_comsol_size_feature.m",
            "src/msplatform/adapters/comsol/matlab/read_comsol_mesh_size_controls.m",
            "src/msplatform/compute/oa_simion_detector.py",
            "src/msplatform/adapters/simion/resources/run_candidate_flight.ps1",
            "src/msplatform/analysis/detector_census.py",
        }
        self.assertTrue(required.issubset(set(RELATIVE_PATHS)))


    def test_simion_candidate_requires_explicit_nonformal_frozen_template_before_builder(self):
        with tempfile.TemporaryDirectory() as root:
            run_root = Path(root)
            stage = {"stage_id": "simion_candidate", "status": "blocked_requires_explicit_nonformal_template"}
            with mock.patch("msplatform.workflows.oa_candidate.run_candidate_workflow._run_command") as command:
                with self.assertRaisesRegex(RuntimeError, "blocked until an explicit non-Formal template"):
                    execute_stage(stage, {"run_root": str(run_root), "execution_source_closure": {}}, "unused")
            command.assert_not_called()

            formal = run_root / "inputs" / "formal" / "layout.iob"
            formal.parent.mkdir(parents=True)
            formal.write_bytes(b"template")
            stage["status"] = "ready"
            stage["template_input"] = {
                "role": "oa_tof_candidate_simion_layout_template",
                "files": {
                    "iob": {"path": str(formal), "sha256": sha256(formal)},
                    "con": {"path": str(formal.with_suffix('.con')), "sha256": "missing"},
                },
            }
            with self.assertRaisesRegex(RuntimeError, "must not reference a Formal, archive, or history path"):
                execute_stage(stage, {"run_root": str(run_root)}, "unused")

            template = run_root / "inputs" / "simion_template" / "layout.iob"
            template.parent.mkdir(parents=True)
            template.write_bytes(b"template")
            template.with_suffix(".con").write_bytes(b"template-con")
            stage["template_input"] = {
                "role": "oa_tof_candidate_simion_layout_template",
                "files": {
                    "iob": {"path": str(template), "sha256": sha256(template)},
                    "con": {"path": str(template.with_suffix('.con')), "sha256": sha256(template.with_suffix('.con'))},
                },
            }
            with self.assertRaisesRegex(ValueError, "invalid candidate source closure"):
                execute_stage(stage, {"run_root": str(run_root), "execution_source_closure": {}}, "unused")


    def test_formal_geometry_preflight_and_retired_mass_run_before_owner(self):
        script = PROJECT_ROOT.parents[1] / "workflows/resources" / "verify_geometry_contract.ps1"
        text = script.read_text(encoding="utf-8")
        preflight = text.index("Assert-OaTofFormalAssetsReadable")
        first_asset = min(index for index in (text.find("formal\\"), text.find("New-Item -ItemType Directory")) if index >= 0)
        self.assertLess(preflight, first_asset, script.name)

    def test_shared_builder_requires_explicit_seed_and_candidate_template(self):
        builder = (PROJECT_ROOT.parents[1] / "adapters/simion/resources" / "build_oatof_simion_runtime.ps1").read_text(encoding="utf-8")
        self.assertIn("ParticleSeed is required", builder)
        self.assertIn("Runtime build requires an explicit frozen non-release TemplateIob", builder)
        self.assertIn("Runtime TemplateIob must not reference a historical release path", builder)


    def test_frozen_candidate_builder_receives_runtime_artifact_root(self):
        builder = (PROJECT_ROOT.parents[1] / "adapters/simion/resources" / "build_oatof_simion_runtime.ps1").read_text(encoding="utf-8")
        self.assertIn("[string]$ArtifactProjectRoot = ''", builder)
        self.assertIn(
            "$artifactRoot = if ([string]::IsNullOrWhiteSpace($ArtifactProjectRoot)) { '' } else { [IO.Path]::GetFullPath($ArtifactProjectRoot) }",
            builder,
        )
        self.assertIn(
            "if (-not $artifactRoot) {\n"
            "  $artifactRoot = Resolve-RunArtifactRoot -ArtifactRoot (Join-Path $workspaceRoot 'artifacts') "
            "-OwnerKind component -OwnerId single_reflection_oa_tof_mass_analyzer -Python $python\n}",
            builder,
        )
        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            artifact_root = root_path / "artifacts" / "components" / "single_reflection_oa_tof_mass_analyzer"
            artifact_root.mkdir(parents=True)
            template_run = self.registered_template_run(artifact_root)
            source = root_path / "candidate_inputs"
            source.mkdir()
            plan = prepare_candidate_run(
                *self.candidate_run_inputs(source),
                "20260727_110000__build__cross__design-candidate__frozen-builder-root",
                artifact_root,
                particle_source_seed=20260713,
                simion_template_run=template_run,
             science_root=REPO_ROOT)
            run_root = start_candidate_run(Path(plan["planning_root"]) / "candidate_workflow_plan.json")
            runtime_plan = load_json(run_root / "candidate_workflow_plan.json")
            runtime_plan.update(store_capacity_session_path=str(run_root / "logs/capacity_session.json"),
                                component_plan_path=str(run_root / "inputs/component_pa_plan.json"),
                                producer_handoff_path=str(run_root / "inputs/pa_producer_handoffs/handoffs.json"),
                                context_sha256="a" * 64)
            stage = next(item for item in runtime_plan["stages"] if item["stage_id"] == "simion_candidate")
            commands = []

            def stop_after_capturing_command(command, _log_path, _environment=None, **_kwargs):
                commands.append(command)
                raise RuntimeError("intentional command capture")

            with mock.patch(
                "msplatform.workflows.oa_candidate.run_candidate_workflow._run_command",
                side_effect=stop_after_capturing_command,
            ):
                with self.assertRaisesRegex(RuntimeError, "intentional command capture"):
                    execute_stage(stage, runtime_plan, "unused")

            command = commands[0]
            frozen_builder = Path(command[5]).resolve()
            frozen_builder.relative_to(run_root / "inputs" / "code")
            root_argument = command.index("-ArtifactProjectRoot") + 1
            self.assertEqual(Path(command[root_argument]).resolve(), artifact_root.resolve())
            for name, key in (("StoreCapacitySessionPath", "store_capacity_session_path"),
                              ("ComponentPlanPath", "component_plan_path"), ("ContextSha256", "context_sha256"),
                              ("ProducerHandoffPath", "producer_handoff_path")):
                self.assertEqual(command[command.index("-" + name) + 1], runtime_plan[key])
            self.assertEqual(command[command.index("-ParticleCount") + 1], "100")
            source_ion = runtime_plan["candidate_inputs"]["candidate_particle_table"]
            self.assertEqual(command[command.index("-SourceIonPath") + 1], source_ion["path"])
            self.assertEqual(sha256(Path(source_ion["path"])), source_ion["sha256"])
            Path(source_ion["path"]).write_bytes(b"changed prepared population")
            with mock.patch("msplatform.workflows.oa_candidate.run_candidate_workflow._run_command") as launch:
                with self.assertRaisesRegex(ValueError, "prepared particle source or validation changed"):
                    execute_stage(stage, runtime_plan, "unused")
            launch.assert_not_called()


    def test_shared_builder_negative_contracts_fail_before_output_creation(self):
        builder = PROJECT_ROOT.parents[1] / "adapters/simion/resources" / "build_oatof_simion_runtime.ps1"
        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            contract = root_path / "candidate.json"
            baseline = root_path / "candidate_baseline.json"
            text_dir = root_path / "candidate_text"
            contract.write_text("{}", encoding="utf-8")
            baseline.write_text("{}", encoding="utf-8")
            text_dir.mkdir()
            shared = ["-ContractPath", str(contract), "-CandidateBaselinePath", str(baseline), "-CandidateTextDir", str(text_dir)]
            nonformal_template = root_path / "candidate_template.iob"
            nonformal_template.write_bytes(b"template")
            cases = [
                (shared + ["-TemplateIob", str(nonformal_template)], "ParticleSeed is required", True),
                (shared + ["-ParticleSeed", "7"], "Runtime build requires an explicit frozen non-release TemplateIob", True),
                (shared + ["-ParticleSeed", "7", "-TemplateIob", str(root_path / "formal_template.iob")], "Runtime TemplateIob must not reference a historical release path", True),
                (shared + ["-ParticleSeed", "7", "-TemplateIob", str(nonformal_template)],
                 "PA construction requires the managed Candidate workflow and its active Store stage", False),
                (shared + ["-ParticleSeed", "7", "-TemplateIob", str(nonformal_template)],
                 "Runtime build requires an explicit frozen SourceIonPath", True),
            ]
            for ordinal, (arguments, expected, deferred) in enumerate(cases):
                output = root_path / f"output_{ordinal}"
                artifact_project = root_path / "artifacts/src/msplatform/components/single_reflection_oa_tof"
                run_id = f"20261028_14000{ordinal}__test__simion__negative-builder"
                completion = artifact_project / "runs" / run_id / "logs/build_completion.json"
                completion.parent.mkdir(parents=True)
                managed = ["-ArtifactProjectRoot", str(artifact_project), "-RunId", run_id,
                    "-StoreCapacitySessionPath", str(root_path / "absent_session.json"),
                    "-ComponentPlanPath", str(root_path / "absent_plan.json"),
                    "-CompletionPath", str(completion), "-ContextSha256", "a" * 64,
                    "-ParticleCount", "100"]
                if deferred:
                    managed.append("-DeferRunFinalization")
                result = subprocess.run(
                    ["pwsh", "-NoProfile", "-File", str(builder), "-OutputDir", str(output), *managed, *arguments],
                    cwd=REPO_ROOT, capture_output=True, timeout=20,
                    env={**os.environ, "SIMULATION_PYTHON_EXE": sys.executable},
                )
                self.assertNotEqual(result.returncode, 0)
                text = (result.stdout + result.stderr).decode("utf-8", errors="replace")
                self.assertIn(expected, text)
                self.assertFalse(output.exists())


    def test_integrated_runner_uses_powershell_7(self):
        command = _powershell("task.ps1", ["-Value", "test"])
        self.assertEqual(command[0], "pwsh.exe")
        self.assertEqual(command[-3:], ["task.ps1", "-Value", "test"])


    def test_comsol_stage_uses_only_frozen_launcher_and_tasks(self):
        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            artifact_root, plan_path = self.prepared_workflow_plan(
                root_path, "20260720_145000"
            )
            plan = load_json(plan_path)
            plan["host_context"] = self.host_context(root_path)
            plan["context_sha256"] = sha256(plan_path)
            stage = next(
                item
                for item in plan["stages"]
                if item["stage_id"] == "comsol_candidate"
            )
            observed = []
            environments = []

            def fake_run(command, _log_path, _environment=None):
                observed.append(command)
                environments.append(_environment)
                if "-ReportPath" in command:
                    report = Path(command[command.index("-ReportPath") + 1])
                    report.parent.mkdir(parents=True, exist_ok=True)
                    task = command[command.index("-TaskScript") + 1]
                    if task.endswith("run_candidate_contract_build.m"):
                        request = report.parent / "analysis_request.json"
                        analysis_dir = report.parent / "analysis"
                        request.write_text(json.dumps({"analysis_output_dir": str(analysis_dir)}), encoding="utf-8")
                        report.write_text(
                            f"PYTHON_ANALYSIS_REQUEST={request}\nSTATUS=PASS\n", encoding="utf-8"
                        )
                    else:
                        report.write_text("STATUS=PASS\n", encoding="utf-8")
                else:
                    request = Path(command[-1])
                    analysis_dir = Path(json.loads(request.read_text(encoding="utf-8"))["analysis_output_dir"])
                    analysis_dir.mkdir(parents=True, exist_ok=True)
                    (analysis_dir / "analysis_receipt.json").write_text("{}", encoding="utf-8")

            def fake_managed(command, log, actual_plan, receipt, role, environment):
                fake_run(command, log, environment)

            host_context = dict(workspace=str(root_path), python_executable=sys.executable,
                host_state_path=str(root_path / "TEST_ONLY_HOST.sqlite3"),
                policy_path=str(REPO_ROOT / "src/msplatform/execution/resources/host_resource_policy.json"))
            with mock.patch.dict(os.environ, {
                "MASS_SPECTROMETRY_HOST_CONTEXT_JSON": json.dumps(host_context),
                "MASS_SPECTROMETRY_RUN_EXECUTION_DIRECTORY": plan["run_root"],
            }), mock.patch(
                "msplatform.workflows.oa_candidate.run_candidate_workflow._verify_frozen_cad_python",
                return_value=plan["execution_source_closure"]["runtime"]["python_executable"],
            ), mock.patch(
                "msplatform.workflows.oa_candidate.run_candidate_workflow._run_command",
                side_effect=fake_run,
            ), mock.patch.object(candidate_workflow, "_run_managed_stage_command", side_effect=fake_managed) as managed, \
                    mock.patch.object(candidate_workflow, "_record_candidate_native_completion", return_value=True) as completed:
                execute_stage(stage, plan, "unused")
            self.assertEqual(managed.call_count, 2)
            self.assertEqual([call.args[2]["context_sha256"] for call in managed.call_args_list],
                             [sha256(plan_path)] * 2)
            completed.assert_called_once()

            code_root = Path(plan["execution_source_closure"]["code_root"])
            self.assertEqual(len(observed), 3)
            self.assertEqual(environments[0]["OATOF_CANDIDATE_ARTIFACT_ROOT"], str(artifact_root.parents[1]))
            commercial_commands = [command for command in observed if "-TaskScript" in command]
            self.assertEqual(len(commercial_commands), 2)
            for command in commercial_commands:
                self.assertEqual(json.loads(command[command.index("-HostContextJson") + 1]), host_context)
                self.assertEqual(command[command.index("-WorkingDirectory") + 1], plan["run_root"])
                Path(command[5]).resolve().relative_to(code_root.resolve())
                task_index = command.index("-TaskScript") + 1
                Path(command[task_index]).resolve().relative_to(
                    code_root.resolve()
                )
            self.assertEqual(
                {Path(command[5]).resolve() for command in commercial_commands},
                {
                    (
                        code_root
                        / "src"
                        / "msplatform"
                        / "adapters"
                        / "comsol"
                        / "launcher"
                        / "run_comsol_r2025b.ps1"
                    ).resolve()
                },
            )
            self.assertTrue(artifact_root.is_dir())


    def test_cad_stage_passes_the_same_verified_runtime_artifact_context(self):
        with tempfile.TemporaryDirectory() as root:
            artifact_root, plan_path = self.prepared_workflow_plan(Path(root), "20260720_145001")
            plan = load_json(plan_path)
            plan["context_sha256"] = sha256(plan_path)
            stage = next(item for item in plan["stages"] if item["stage_id"] == "cad_candidate")
            plan["host_context"] = dict(workspace=root, python_executable=sys.executable,
                host_state_path=str(Path(root) / "TEST_ONLY_HOST.sqlite3"),
                policy_path=str(REPO_ROOT / "src/msplatform/execution/resources/host_resource_policy.json"))
            plan["execution_run_directory"] = plan["run_root"]
            model = Path(stage["model_path"])
            model.parent.mkdir(parents=True, exist_ok=True)
            model.write_bytes(b"inert saved CAD model fixture")
            environments = []

            def fake_run(command, _log_path, environment, **_kwargs):
                environments.append(environment)
                report = Path(command[command.index("-ReportPath") + 1])
                report.parent.mkdir(parents=True, exist_ok=True)
                report.write_text("STATUS=PASS\n", encoding="utf-8")
                output = Path(stage["output_dir"])
                output.mkdir(parents=True, exist_ok=True)
                (output / "oaTOF_solidworks_export_report.json").write_text("{}", encoding="utf-8")

            with mock.patch.dict(os.environ, {"MASS_SPECTROMETRY_HOST_CONTEXT_JSON": json.dumps(dict(
                workspace=root, python_executable=sys.executable,
                host_state_path=str(Path(root) / "TEST_ONLY_HOST.sqlite3"),
                policy_path=str(REPO_ROOT / "src/msplatform/execution/resources/host_resource_policy.json")))}), mock.patch(
                "msplatform.workflows.oa_candidate.run_candidate_workflow._run_command",
                side_effect=fake_run,
            ), mock.patch.object(candidate_workflow, "append_native_stage_completion",
                                 wraps=candidate_workflow.append_native_stage_completion) as completion:
                execute_stage(stage, plan, "unused")
            self.assertEqual(completion.call_count, 1)
            self.assertEqual([call.kwargs["context_sha256"] for call in completion.call_args_list],
                             [sha256(plan_path)] * 1)
            self.assertEqual(environments[0]["OATOF_CANDIDATE_ARTIFACT_ROOT"], str(artifact_root.parents[1]))


    def test_cad_python_preflight_blocks_comsol_before_commercial_launcher(self):
        with tempfile.TemporaryDirectory() as root:
            artifact_root, plan_path = self.prepared_workflow_plan(Path(root), "20260727_131000")
            plan = load_json(plan_path)
            stage = next(item for item in plan["stages"] if item["stage_id"] == "comsol_candidate")
            with mock.patch(
                "msplatform.workflows.oa_candidate.run_candidate_workflow._verify_frozen_cad_python",
                side_effect=RuntimeError("candidate CAD Python runtime preflight failed"),
            ), mock.patch(
                "msplatform.workflows.oa_candidate.run_candidate_workflow._run_command"
            ) as commercial_launcher:
                with self.assertRaisesRegex(RuntimeError, "CAD Python runtime preflight failed"):
                    execute_stage(stage, plan, "unused")
            commercial_launcher.assert_not_called()
            self.assertTrue(artifact_root.is_dir())


    def test_cad_python_preflight_reports_missing_pywin32(self):
        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            runtime = root_path / "python.exe"
            runtime.write_bytes(b"frozen runtime")
            closure = {"runtime": {"python_executable": str(runtime)}}
            failed = subprocess.CompletedProcess(
                [str(runtime), "-c", "unused"], 1, stdout="", stderr="ModuleNotFoundError: pythoncom"
            )
            def failed_process(command, **kwargs):
                kwargs["stdout"].write_text("ModuleNotFoundError: pythoncom", encoding="utf-8")
                return failed, None

            with mock.patch(
                "msplatform.execution.process_observation.run_observed_process",
                side_effect=failed_process,
            ) as command:
                with self.assertRaisesRegex(RuntimeError, "cannot import pythoncom and win32com.client"):
                    _verify_frozen_cad_python(closure, root_path / "preflight.log")
            self.assertEqual(command.call_args.args[0][0], str(runtime.resolve()))
            self.assertIn("pythoncom", (root_path / "preflight.log").read_text(encoding="utf-8"))


    def test_command_runner_merges_environment_without_name_error(self):
        with tempfile.TemporaryDirectory() as root:
            log_path = Path(root) / "command.log"
            process = subprocess.CompletedProcess(["unused"], 0)
            with mock.patch(
                "msplatform.execution.process_observation.run_observed_process",
                return_value=(process, None),
            ) as command:
                _run_command(["unused"], log_path, {"OATOF_TEST_ENVIRONMENT": "present"})
            self.assertEqual(command.call_args.kwargs["environment_overrides"]["OATOF_TEST_ENVIRONMENT"], "present")


    def test_command_runner_warns_without_terminating_a_long_running_stage(self):
        with tempfile.TemporaryDirectory() as root:
            log_path = Path(root) / "command.log"
            process = subprocess.CompletedProcess(["unused"], 0)
            with mock.patch(
                "msplatform.execution.process_observation.run_observed_process",
                return_value=(process, None),
            ) as observed:
                _run_command(["unused"], log_path)
            self.assertEqual(observed.call_args.kwargs["warning_seconds"], candidate_workflow.STAGE_PROCESS_WARNING_S)
            self.assertNotIn("hard_deadline_seconds", observed.call_args.kwargs)


    def test_bootstrap_writes_three_manifest_bound_stage_receipts(self):
        with tempfile.TemporaryDirectory() as root:
            artifact_root, plan_path = self.native_workflow_plan(
                Path(root), "20260727_170000"
            )
            observed = []
            run_root, summary = run_candidate_workflow(
                plan_path,
                sys.executable,
                stage_executor=self.native_fake_executor(observed),
            )
            self.assertEqual(summary["status"], "success")
            self.assertEqual(
                [path.stem for path in sorted((run_root / "stage_receipts").glob("*.json"))],
                list(("cad_candidate", "comsol_candidate", "simion_candidate")),
            )
            manifest = load_json(run_root / "run_manifest.json")
            manifest_paths = {
                Path(record["path"]).resolve()
                for record in manifest["outputs"]
            }
            for stage_id in ("comsol_candidate", "simion_candidate", "cad_candidate"):
                self.assertIn(
                    (run_root / "stage_receipts" / f"{stage_id}.json").resolve(),
                    manifest_paths,
                )
            self.assertNotIn(
                "stage_reuse_provenance",
                load_json(run_root / "run_config.json")["inputs"],
            )
            self.assertEqual(verify_project(artifact_root), (1, 0))


    def test_orchestration_only_change_reuses_all_stages_but_generator_change_rejects(self):
        from msplatform.workflows.oa_candidate import prepare_candidate_run as preparation
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _, parent_plan = self.native_workflow_plan(root, '20260727_180100')
            parent, _ = run_candidate_workflow(parent_plan, sys.executable,
                stage_executor=self.native_fake_executor([]))
            before = {p: p.read_bytes() for p in parent.rglob('*') if p.is_file()}
            freeze = preparation.freeze_candidate_source_closure

            def changed_freeze(*args, **kwargs):
                closure = freeze(*args, **kwargs)
                source_id = ('src/msplatform/adapters/solidworks/' if changed_name == 'saved_comsol_model.py'
                             else 'src/msplatform/workflows/oa_candidate/') + changed_name
                record = next(r for r in closure['sources'] if r['source_id'] == source_id)
                target = Path(closure['code_root'])/source_id
                content = target.read_text(encoding='utf-8')
                if changed_name == 'run_candidate_workflow.py':
                    content += '\n# report wording only\n'
                else:
                    old, new = mutations[changed_name]
                    self.assertEqual(content.count(old), 1)
                    content = content.replace(old, new)
                target.write_text(content, encoding='utf-8', newline='\n')
                record.update(bytes=target.stat().st_size, sha256=sha256(target))
                verify_candidate_source_closure(closure)
                return closure

            mutations = {
                'candidate_simion_stage.py': ('"-ParticleCount", "100"', '"-ParticleCount", "99"'),
                'saved_comsol_model.py': ('"OATOF_CANDIDATE_CAD_DIR": str(request.output_dir)',
                    '"OATOF_CANDIDATE_CAD_DIR": str(request.output_dir / "review")'),
                'candidate_comsol_stage.py': ('run_candidate_contract_build.m', 'different_scientific_builder.m'),
            }
            changed_name = 'run_candidate_workflow.py'
            with mock.patch.object(preparation, 'freeze_candidate_source_closure', side_effect=changed_freeze):
                _, child_plan = self.native_workflow_plan(root, '20260727_180200')
            observed = []
            child, summary = run_candidate_workflow(child_plan, sys.executable,
                stage_executor=self.native_fake_executor(observed), reuse_parent=parent, reuse_through='cad_candidate')
            self.assertEqual(observed, [])
            self.assertTrue(all(item['execution'] == 'reused' for item in summary['stages']
                if item['stage_id'] in ('comsol_candidate','simion_candidate','cad_candidate')))
            self.assertEqual({p:p.read_bytes() for p in before}, before)

            changed_name = 'saved_comsol_model.py'
            with mock.patch.object(preparation, 'freeze_candidate_source_closure', side_effect=changed_freeze):
                _, cad_plan = self.native_workflow_plan(root, '20260727_180250')
            observed = []
            _, cad_summary = run_candidate_workflow(cad_plan, sys.executable,
                stage_executor=self.native_fake_executor(observed), reuse_parent=parent, reuse_through='simion_candidate')
            self.assertEqual(observed, ['cad_candidate'])
            self.assertEqual([item['stage_id'] for item in cad_summary['stages'] if item['execution'] == 'reused'],
                ['comsol_candidate', 'simion_candidate'])
            self.assertEqual({p:p.read_bytes() for p in before}, before)

            changed_name = 'candidate_comsol_stage.py'
            with mock.patch.object(preparation, 'freeze_candidate_source_closure', side_effect=changed_freeze):
                _, comsol_plan = self.native_workflow_plan(root, '20260727_180255')
            observed = []
            with self.assertRaises(ValueError):
                run_candidate_workflow(comsol_plan, sys.executable,
                    stage_executor=self.native_fake_executor(observed), reuse_parent=parent, reuse_through='comsol_candidate')
            self.assertEqual(observed, [])
            self.assertEqual({p:p.read_bytes() for p in before}, before)

            changed_name = 'candidate_simion_stage.py'
            with mock.patch.object(preparation, 'freeze_candidate_source_closure', side_effect=changed_freeze):
                _, changed_plan = self.native_workflow_plan(root, '20260727_180300')
            observed = []
            with self.assertRaises(CandidateWorkflowError):
                run_candidate_workflow(changed_plan, sys.executable,
                    stage_executor=self.native_fake_executor(observed), reuse_parent=parent, reuse_through='cad_candidate')
            self.assertEqual(observed, [])
            self.assertEqual({p:p.read_bytes() for p in before}, before)


    def test_native_failed_parent_reuses_prefix_and_runs_only_cad_after_static(self):
        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            artifact_root, parent_plan = self.native_workflow_plan(
                root_path, "20260727_170100"
            )
            with self.assertRaises(CandidateWorkflowError) as caught:
                run_candidate_workflow(
                    parent_plan,
                    sys.executable,
                    stage_executor=self.native_fake_executor(
                        [], fail_stage="cad_candidate"
                    ),
                )
            parent = caught.exception.run_root
            self.assertEqual(load_json(parent / "summary.json")["status"], "failed")

            _, child_plan = self.native_workflow_plan(
                root_path, "20260727_170200"
            )
            observed = []
            run_root, summary = run_candidate_workflow(
                child_plan,
                sys.executable,
                stage_executor=self.native_fake_executor(observed),
                reuse_parent=parent,
                reuse_through="simion_candidate",
            )
            self.assertEqual(
                observed,
                ["cad_candidate"],
            )
            statuses = {item["stage_id"]: item for item in summary["stages"]}
            self.assertEqual(statuses["comsol_candidate"]["execution"], "reused")
            self.assertEqual(statuses["simion_candidate"]["execution"], "reused")
            self.assertEqual(statuses["cad_candidate"]["execution"], "executed")
            config=load_json(run_root / "run_config.json")
            for stage_id in ("comsol_candidate","simion_candidate"):
                proof=load_json(Path(config["inputs"]["stage_reuse_"+stage_id+"_provenance"]))
                self.assertEqual(proof["parent_run_id"],parent.name)
                self.assertEqual({item["stage_id"] for item in proof["reused_stages"]},{stage_id})



    def test_native_reuse_tamper_fails_before_any_commercial_stage(self):
        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            _, parent_plan = self.native_workflow_plan(
                root_path, "20260727_170300"
            )
            parent, _ = run_candidate_workflow(
                parent_plan,
                sys.executable,
                stage_executor=self.native_fake_executor([]),
            )
            _, child_plan = self.native_workflow_plan(
                root_path, "20260727_170400"
            )
            observed = []

            child = load_json(child_plan)
            Path(child["candidate_inputs"]["candidate_particle_table"]["path"]).write_text(
                "changed particle\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "planned candidate input changed"):
                run_candidate_workflow(child_plan, sys.executable,
                    stage_executor=self.native_fake_executor(observed), reuse_parent=parent,
                    reuse_through="simion_candidate")
            self.assertEqual(observed, [])



    def test_entry_reuse_is_run_id_independent_but_seed_sensitive(self):
        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            source = root_path / "source"
            source.mkdir()
            self.candidate_run_inputs(source)
            artifact_root = root_path / "artifacts" / "projects" / "single_reflection_oa_tof_mass_analyzer"
            registration = self.registered_template_run(
                artifact_root,
                "20260727_102100__build__simion__candidate-layout-template-workspace",
            )
            runtime = root_path / "candidate_runtime.json"
            runtime.write_text(
                json.dumps(
                    {
                        "role": "oa_tof_candidate_runtime",
                        "simion_template_run_id": registration.name,
                    }
                ),
                encoding="utf-8",
            )
            request = source / "design_request.json"
            with mock.patch.object(candidate_entry, "load_json", side_effect=lambda path: json.loads(runtime.read_text(encoding="utf-8")) if Path(path).name == "candidate_runtime.json" else load_json(path)):
                plan_path = candidate_entry.prepare_execution(
                    request, "20260727_170410__test__cross__entry-reuse-parent",
                    particle_source_seed=20260720, artifact_project_root=artifact_root, science_root=REPO_ROOT)
                parent, _ = self.run_candidate_store(root_path, plan_path, self.native_fake_executor([]))
                same_seed_observed = []
                child_plan = candidate_entry.prepare_execution(
                    request, "20260727_170420__test__cross__entry-reuse-same-seed",
                    particle_source_seed=20260720, artifact_project_root=artifact_root, science_root=REPO_ROOT)
                same_seed_child, _ = self.run_candidate_store(root_path, child_plan,
                    self.native_fake_executor(same_seed_observed), reuse_parent=parent,
                    reuse_through="simion_candidate")
                different_seed_observed = []
                with self.assertRaises(CandidateWorkflowError) as caught:
                    different_plan = candidate_entry.prepare_execution(
                        request, "20260727_170430__test__cross__entry-reuse-different-seed",
                        particle_source_seed=20260721, artifact_project_root=artifact_root, science_root=REPO_ROOT)
                    self.run_candidate_store(root_path, different_plan,
                        self.native_fake_executor(different_seed_observed), reuse_parent=parent,
                        reuse_through="simion_candidate")
            self.assertEqual(
                same_seed_observed,
                ["cad_candidate"],
            )
            self.assertEqual(different_seed_observed, [])
            self.assertIn("input", str(caught.exception))
            self.assertIn("changed", str(caught.exception))
            parent_config = load_json(parent / "run_config.json")
            same_seed_config = load_json(same_seed_child / "run_config.json")
            different_seed_config = load_json(
                caught.exception.run_root / "run_config.json"
            )
            resolved_name = "candidate_resolved_geometry.json"
            self.assertEqual(
                parent_config["input_sha256"][resolved_name],
                same_seed_config["input_sha256"][resolved_name],
            )
            self.assertEqual(
                parent_config["input_sha256"][resolved_name],
                different_seed_config["input_sha256"][resolved_name],
            )
            self.assertNotEqual(
                parent_config["input_sha256"]["candidate_particle_table"],
                different_seed_config["input_sha256"]["candidate_particle_table"],
            )


    def test_native_closure_failure_still_writes_failed_triple(self):
        with tempfile.TemporaryDirectory() as root:
            artifact_root, plan_path = self.native_workflow_plan(
                Path(root), "20260727_170500"
            )
            with self.assertRaises(CandidateWorkflowError) as caught:
                run_candidate_workflow(
                    plan_path,
                    sys.executable,
                    stage_executor=self.native_fake_executor(
                        [], tamper_closure=True
                    ),
                )
            run_root = caught.exception.run_root
            self.assertEqual(load_json(run_root / "summary.json")["status"], "failed")
            self.assertEqual(load_json(run_root / "run_manifest.json")["status"], "failed")
            self.assertEqual(verify_project(artifact_root), (1, 0))


    def test_native_cad_rejects_mph_tamper_after_context_before_launch(self):
        with tempfile.TemporaryDirectory() as root:
            _, plan_path = self.native_workflow_plan(
                Path(root), "20260727_170600"
            )
            observed = []
            base = self.native_fake_executor(observed)

            def tamper_after_context(stage, plan, simion):
                evidence = base(stage, plan, simion)
                if stage["stage_id"] == "simion_candidate":
                    model = (
                        Path(plan["run_root"])
                        / "results"
                        / "comsol_candidate_model.dat"
                    )
                    model.write_text("tampered model\n", encoding="utf-8")
                return evidence

            with self.assertRaisesRegex(
                CandidateWorkflowError,
                "Candidate MPH differs from its frozen identity",
            ):
                run_candidate_workflow(
                    plan_path,
                    sys.executable,
                    stage_executor=tamper_after_context,
                )
            self.assertEqual(
                observed,
                ["comsol_candidate", "simion_candidate"],
            )


    def test_native_rejects_raw_input_tamper_after_context_before_receipt(self):
        with tempfile.TemporaryDirectory() as root:
            _, plan_path = self.native_workflow_plan(
                Path(root), "20260727_170700"
            )
            observed = []
            base = self.native_fake_executor(observed)

            def tamper_input(stage, plan, simion):
                evidence = base(stage, plan, simion)
                if stage["stage_id"] == "comsol_candidate":
                    baseline = Path(
                        plan["candidate_inputs"]["candidate_baseline.json"]["path"]
                    )
                    baseline.write_text(
                        baseline.read_text(encoding="utf-8") + "\n",
                        encoding="utf-8",
                    )
                return evidence

            with self.assertRaisesRegex(
                CandidateWorkflowError,
                "frozen candidate run input changed",
            ):
                run_candidate_workflow(
                    plan_path,
                    sys.executable,
                    stage_executor=tamper_input,
                )
            self.assertEqual(observed, ["comsol_candidate"])


    def test_native_rechecks_candidate_mph_after_cad_executor(self):
        with tempfile.TemporaryDirectory() as root:
            _, plan_path = self.native_workflow_plan(
                Path(root), "20260727_170800"
            )
            observed = []
            base = self.native_fake_executor(observed)

            def mutate_during_cad(stage, plan, simion):
                evidence = base(stage, plan, simion)
                if stage["stage_id"] == "cad_candidate":
                    Path(stage["model_path"]).write_text(
                        "CAD modified its input\n", encoding="utf-8"
                    )
                return evidence

            with self.assertRaisesRegex(
                CandidateWorkflowError,
                "Candidate MPH differs from its frozen identity",
            ):
                run_candidate_workflow(
                    plan_path,
                    sys.executable,
                    stage_executor=mutate_during_cad,
                )
            self.assertEqual(
                observed,
                [
                    "comsol_candidate",
                    "simion_candidate",
                    "cad_candidate",
                ],
            )




def postprocess_source_fixture(directory, *, unknown=False, cold=False, comsol_bytes=None, retain_model=False, save_state="raw_complete", legacy_save_complete=False, solution_times=None, resolved_alias=False, request_record_transform=None):
    """Producer-shaped small records; no vendor process or model is fabricated."""
    import csv
    from tests.test_support.historical_capacity_witness import record_historical_object
    from msplatform.execution.manifest_publication import publish_run_manifest
    from msplatform.backends.simion.native_stage_completion import append_native_stage_completion
    artifact = directory / "artifacts"
    parent = artifact / "projects" / "single_reflection_oa_tof_mass_analyzer" / "runs/20261031_121000__sim__comsol__postprocess-parent"
    for name in ("inputs", "results", "logs"):
        (parent / name).mkdir(parents=True)
    physical = parent / "inputs/candidate_resolved_geometry.json"
    physical.write_bytes((PROJECT_ROOT / "config/resolved_geometry.json").read_bytes())
    source = parent / "inputs/source.ion"
    source.write_text("\n".join("0,524,1,0,0,0,0,0,1,1,1" for _ in range(100))+"\n", encoding="utf-8")
    budget = parent / "inputs/candidate_runtime.json"
    budget.write_bytes((PROJECT_ROOT / "config/candidate_runtime.json").read_bytes())
    if comsol_bytes is not None:
        budget_document=load_json(budget)
        budget_document["artifact_capacity"]["comsol_bytes"]=comsol_bytes
        budget.write_text(json.dumps(budget_document),encoding="utf-8")
    events = parent / "results/comsol_detector_events_Fixture.csv"
    with events.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["Ion","TofUs","XMm","YMm","Hit","Status","Event","DetectorRadiusMm","X0Mm","Y0Mm","Z0Mm"])
        for index in range(100):
            writer.writerow([index+1,40+index*.00001,0,0,True,"detector_hit","crossing",0,0,0,0])
    analysis = parent / "results/comsol_detector_events_Fixture.analysis_request.json"
    analysis.write_text(json.dumps({"schema_version":1,"role":"oatof_comsol_detector_events_analysis_request",
        "solver":"COMSOL","label":"Fixture","nominal_mass_Da":524,"raw_events_csv":str(events),
        "analysis_output_dir":str(parent / "results/analysis"),"event_extraction":"solver_native_detector_crossing_or_freeze",
        "aggregate_metrics_owner":"python_reference_analysis"}), encoding="utf-8")
    native = parent / "logs/comsol_build_completion.json"
    native.write_text(json.dumps({"schema_version":1,"role":"comsol_launcher_completion","run_id":parent.name,
        "operations":[{"operation_id":"launcher-attempt-1","observation":{"exit_confirmed":not unknown,"returncode":0,"process_id":111,"process_started_at_utc_ticks":222}}],
        "host_release":{"inherited":False,"token":"fixture-released","result":{"status":"released","token":"fixture-released"},"error":None}}), encoding="utf-8")
    writer = {"operations":[],"resource_releases":[]}
    append_native_stage_completion(writer,native,role="comsol_launcher_completion",run_id=parent.name)
    completion = parent / "results/execution_completion.json"
    completion.write_text(json.dumps({"writer_completion":writer}), encoding="utf-8")
    config = {"schema_version":2,"run_id":parent.name,"project":"single_reflection_oa_tof_mass_analyzer","mode":"design_candidate",
        "project_root":str(PROJECT_ROOT),"inputs":{"candidate_resolved_geometry.json":str(physical),
        "candidate_particle_table":str(source),"candidate_runtime.json":str(budget)},
        "artifact_retention":{"policy_version":1,"class":"compact","reason":None},
        "capacity_ledger_lifecycle":{"schema_version":1,"enabled":True,"artifact_root":str(artifact),
                                     "light_evidence_budget_bytes":67108864}}
    if cold or retain_model:
        config["artifact_retention"]={"policy_version":1,"class":"solver_review",
            "reason":"Opaque saved-input metadata fixture retained for cold admission tests; no vendor opens it."}
    if resolved_alias:
        config["inputs"]["simion_candidate_input_001"] = str(physical)
    config_path = parent / "run_config.json"
    from msplatform.execution.retention import file_record
    request_path = parent / "inputs/execution_request.json"
    request_path.write_text(json.dumps({"schema_version":1,"role":"run_artifact_workflow_request",
        "package":{"project":"single_reflection_oa_tof_mass_analyzer","run_id":parent.name,"mode":"design_candidate"}}),encoding="utf-8")
    config["inputs"]["execution_request"] = str(request_path)
    config_path.write_text(json.dumps(config),encoding="utf-8")
    request_record = file_record(request_path)
    if request_record_transform is not None:
        request_record = request_record_transform(request_record)
    completion.write_text(json.dumps({"schema_version":1,"role":"run_artifact_workflow_completion",
        "project":"single_reflection_oa_tof_mass_analyzer","run_id":parent.name,"status":"failed","writer_completion":writer,
        "execution_request":request_record,"run_config":file_record(config_path)}),encoding="utf-8")
    outputs = [events,analysis,native,completion]
    if cold or retain_model:
        # Opaque three-byte admission fixture, never opened by a vendor tool.
        # It proves metadata/capacity transport, not a physically solved model.
        if cold:
            events.unlink();analysis.unlink()
        model=parent/"comsol/model.mph";model.parent.mkdir();model.write_bytes(b"MPH")
        context=model.with_suffix(".mph.postprocess.json")
        context.write_text(json.dumps({"schema_version":1,"role":"oatof_saved_particle_solution",
            "solution_tag":"sol2","dataset_tag":"pdset1","solution_times_s":[0,1e-6] if solution_times is None else solution_times,
            "particle_count":100,"saved_model_bytes":3,"timing":{},"expected_tof":1e-6,
            "fine_tstep":1e-9,"Tsim":1e-6,"detector_z_mm":0,"detector_x_mm":0,
            "detector_radius_mm":1,"flight_length_mm":1,"accelerator_exit_mm":0,
            "contract_path":str(physical),"source_path":str(source)}),encoding="utf-8")
        context_document=load_json(context)
        if save_state is not None:
            context_document["model_save_state"]=save_state
        context.write_text(json.dumps(context_document),encoding="utf-8")
        if retain_model:
            context_document=load_json(context)
            context_document.update(solution_times_s=[0,80e-6],expected_tof=40e-6,Tsim=80e-6)
            context.write_text(json.dumps(context_document),encoding="utf-8")
        outputs=[model,context,native,completion] + ([events,analysis] if retain_model else [])
    if legacy_save_complete:
        report=parent/"logs/comsol_build.txt"
        report.write_text("STATUS=PASS\n",encoding="utf-8")
        outputs.append(report)
    publish_run_manifest(config_path,"failed",output_paths=outputs, retention_api=_manifest_retention_api)
    initialize_capacity_ledger(artifact,objects=[])
    record_historical_object(artifact,path=parent,object_class="light_evidence",bytes_count=sum(
        path.stat().st_size for path in parent.rglob("*") if path.is_file()),owner="single_reflection_oa_tof_mass_analyzer")
    return artifact,parent,config_path,outputs


def postprocess_public_entry(root, artifact):
    from msplatform.execution.inputs import enumerate_python_sources

    author=root/"author"
    # The real CLI must perform its own runtime binding. Copy original authors,
    # not the transformed output of freeze_candidate_source_closure.
    selected=set(RELATIVE_PATHS)
    selected.update(_execution_resource_source_ids())
    selected.update(enumerate_python_sources(REPO_ROOT, package_roots=("src/msplatform",),
        resource_suffixes=(".schema.json",)))
    dependency=load_json(PROJECT_ROOT/"config/accelerator_dependency.json")
    provider_contract=REPO_ROOT/dependency["provider_contract"]
    selected.update(Path(name).as_posix()
                    for name in load_json(provider_contract)["implementation_modules"])
    package_roots={Path(name).parent.as_posix() for name in selected
                   if Path(name).suffix == ".py"}
    package_roots={name for name in package_roots if not any(
        name != other and Path(other) in Path(name).parents for other in package_roots)}
    selected.update(enumerate_python_sources(REPO_ROOT, package_roots=tuple(sorted(package_roots))))
    # The selected execution resource closure binds the installed host owner's
    # dynamic PowerShell and JSON companions; no legacy source root participates.
    selected.add("config/project_registry.json")
    selected.add("src/msplatform/components/single_reflection_oa_tof/config/analysis_contract.json")
    # NewRunPackage checks every active descriptor and its explicitly bound
    # retired identities. Keep those small authorities without whole history.
    for descriptor in (REPO_ROOT/"src/msplatform/components").glob("*/config/project.json"):
        selected.add(descriptor.relative_to(REPO_ROOT).as_posix())
        selected.update(row["path"] for row in load_json(descriptor).get("retired_project_descriptors", []))
    copied_bytes=0
    for relative in sorted(selected):
        path=REPO_ROOT/relative
        target=author/relative
        target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(path,target)
        copied_bytes+=path.stat().st_size
    from tests.contracts.test_support.source_copy import copy_scientific_core

    copy_scientific_core(REPO_ROOT, author)
    # The no-native author fixture keeps every declared slot name, but does not
    # need ten physical copies of the same immutable placeholder bytes.
    resources = author/"src/msplatform/adapters/simion/resources"
    seeds = [resources/"iob_seed_placeholder_01.pa0"] + [
        resources/"iob_instance_seeds"/f"iob_seed_placeholder_{index:02d}.pa0" for index in range(2, 11)]
    if len({sha256(path) for path in seeds}) != 1:
        raise AssertionError("Inert seed placeholders differ; physical deduplication is invalid")
    for seed in seeds[1:]:
        seed.unlink()
        os.link(seeds[0], seed)
    copied_files = [path for path in author.rglob("*") if path.is_file()]
    copied_bytes = sum(path.stat().st_size for path in copied_files)
    print("POSTPROCESS_AUTHOR_FIXTURE="+json.dumps({"files":len(copied_files),"bytes":copied_bytes}), flush=True)
    policy=author/"src/msplatform/execution/resources/artifact_capacity_policy.json"
    document=load_json(policy)
    document["minimum_free_gib"]=0
    policy.write_text(json.dumps(document),encoding="utf-8")
    # Real public lifecycle remains intact; this vendor boundary must never execute.
    (author/"src/msplatform/adapters/comsol/launcher/run_comsol_r2025b.ps1").write_text("throw 'COMSOL_MUST_NOT_START'",encoding="utf-8")
    env=os.environ.copy()
    env.update(SIMULATION_PYTHON_EXE=sys.executable,MASS_SPECTROMETRY_ARTIFACT_ROOT=str(artifact),
               MASS_SPECTROMETRY_EXECUTION_ROOT=str(root/"native"),
               MASS_SPECTROMETRY_HOST_CONTEXT_JSON=json.dumps(dict(workspace=str(author),
                   python_executable=sys.executable, host_state_path=str(root/"TEST_ONLY_HOST.sqlite3"),
                   policy_path=str(REPO_ROOT/"src/msplatform/execution/resources/host_resource_policy.json"))))
    from msplatform.workflows.oa_candidate.candidate_comsol_stage import _FROZEN_PYTHON_BOOTSTRAP
    bootstrap=_FROZEN_PYTHON_BOOTSTRAP + "sys.argv=sys.argv[2:];from msplatform.workflows.oa_candidate.run_candidate import main;check_frozen_core();main()"
    host_path = root / "public_host_context.json"
    host_path.write_text(env["MASS_SPECTROMETRY_HOST_CONTEXT_JSON"], encoding="utf-8")
    def invoke(arguments):
        return subprocess.run([sys.executable,"-I","-B","-c",bootstrap,str(author),"run_candidate.py",*arguments],
            cwd=author,env=env,capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=240)
    return invoke


def cold_export_failed_child_fixture(directory, *, unknown=False, wrong_source=False, normal_phase=False, resolved_alias=False, science_alias_conflict=False):
    """Small stopped-cold-export producer fixture; this executes no solver."""
    from tests.test_support.historical_capacity_witness import record_historical_object
    from msplatform.execution.retention import file_record
    from msplatform.execution.manifest_publication import publish_run_manifest
    from msplatform.workflows.oa_candidate.prepare_candidate_run import select_postprocess_parent
    from msplatform.backends.simion.native_stage_completion import append_native_stage_completion
    artifact,science,_,_=postprocess_source_fixture(directory,retain_model=normal_phase,resolved_alias=resolved_alias)
    source=select_postprocess_parent(science,artifact)
    if science_alias_conflict:
        path=science/"run_manifest.json";manifest=load_json(path)
        manifest["inputs"]["simion_candidate_input_001"]["sha256"]="0"*64
        path.write_text(json.dumps(manifest),encoding="utf-8")
        record=file_record(path)
        source["manifest_record"]=record
        for key in ("source_reference","science_reference","export_source_reference"):
            source[key]={"manifest_record":record}
    if wrong_source:
        source["inputs"]["source_path"]=source["budget_record"]
    child=artifact/"projects"/"single_reflection_oa_tof_mass_analyzer"/"runs/20261031_123000__analysis__comsol__cold-export-failed"
    for name in ("inputs","logs","results"):
        (child/name).mkdir(parents=True)
    source_path=child/"inputs/postprocess_source_selection.json"
    source_path.write_text(json.dumps(source),encoding="utf-8")
    request=child/"inputs/execution_request.json"
    request.write_text(json.dumps({"schema_version":1,"role":"run_artifact_workflow_request",
        "package":{"project":"single_reflection_oa_tof_mass_analyzer","run_id":child.name,"mode":"candidate_comsol_postprocess"}}),encoding="utf-8")
    config={"schema_version":2,"project":"single_reflection_oa_tof_mass_analyzer","run_id":child.name,"mode":"candidate_comsol_postprocess",
        "project_root":str(PROJECT_ROOT),"inputs":{"execution_request":str(request),"postprocess_source_selection":str(source_path)},
        "provenance":{"science_reference":source["science_reference"]},
        "artifact_retention":{"policy_version":1,"class":"compact","reason":None},
        "capacity_ledger_lifecycle":{"schema_version":1,"enabled":True,"artifact_root":str(artifact),"light_evidence_budget_bytes":67108864}}
    if normal_phase:
        config["mode"]="design_candidate"
        request_document=load_json(request);request_document["package"]["mode"]="design_candidate"
        request.write_text(json.dumps(request_document),encoding="utf-8")
    config_path=child/"run_config.json"
    config_path.write_text(json.dumps(config),encoding="utf-8")
    events=child/"results/comsol_detector_events_Fixture.csv"
    events.write_bytes(Path(source["exports"]["events"]["path"]).read_bytes())
    analysis=child/"results/comsol_detector_events_Fixture.analysis_request.json"
    document=load_json(Path(source["exports"]["request"]["path"]))
    document.update(raw_events_csv=str(events),analysis_output_dir=str(child/"results/analysis"))
    analysis.write_text(json.dumps(document),encoding="utf-8")
    native=child/"logs/cold_postprocess_completion.json"
    receipt=load_json(science/"logs/comsol_build_completion.json")
    receipt["run_id"]=child.name
    receipt["operations"][0]["observation"]["exit_confirmed"]=not unknown
    native.write_text(json.dumps(receipt),encoding="utf-8")
    writer={"operations":[],"resource_releases":[]}
    append_native_stage_completion(writer,native,role="comsol_launcher_completion",run_id=child.name)
    if normal_phase:
        phase_records={}
        for phase in ("native","export","analysis","sync"):
            path=child/"inputs"/(phase+"_implementation.json")
            path.write_text(json.dumps({"software_fixture_phase":phase}),encoding="utf-8")
            config["inputs"]["comsol_phase_"+phase]=str(path)
            phase_records[phase]={"status":"pending","owner_manifest_input":None,"outputs":{}}
        owner_name="comsol_native_source_manifest"
        config["inputs"][owner_name]=str(science/"run_manifest.json")
        phase_records["native"]={"owner_manifest_input":owner_name,"outputs":{
            "model":file_record(science/"comsol/model.mph"),"build_report":file_record(science/"logs/comsol_build_completion.json")}}
        phase_records["export"]={"owner_manifest_input":None,"outputs":{"analysis_request":file_record(analysis),"raw_events":file_record(events)}}
        config["provenance"]["comsol_phases"]=phase_records
        config_path.write_text(json.dumps(config),encoding="utf-8")
    completion=child/"results/execution_completion.json"
    completion.write_text(json.dumps({"schema_version":1,"role":"run_artifact_workflow_completion",
        "project":"single_reflection_oa_tof_mass_analyzer","run_id":child.name,"status":"failed","execution_request":file_record(request),
        "run_config":file_record(config_path),"writer_completion":writer,
        "summary":{"status":"failed","scope":"comsol_postprocessing_only","source_identity_verified":True},
        "exception":{"type":"RuntimeError","message":"ANALYSIS_FAILED_AFTER_EXPORT"}}),encoding="utf-8")
    publish_run_manifest(config_path,"failed",output_paths=[events,analysis,native,completion], retention_api=_manifest_retention_api)
    record_historical_object(artifact,path=child,object_class="light_evidence",bytes_count=sum(
        path.stat().st_size for path in child.rglob("*") if path.is_file()),owner="single_reflection_oa_tof_mass_analyzer")
    return artifact,science,child,events








class CandidateStoreLifecycleTests(CandidateFixtures, unittest.TestCase):
    def test_publication_interruption_tamper_recovery_and_duplicate_run(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _, plan_path = self.native_workflow_plan(root, "20261128_160100")
            store = ArtifactStore(root / "store")
            observed = []
            real_replace = os.replace
            def interrupted(source, destination):
                if (Path(source).is_relative_to(store.root / "work")
                        and Path(destination).is_relative_to(store.root / "runs")):
                    raise OSError("CANDIDATE_PUBLICATION_SENTINEL")
                return real_replace(source, destination)
            with mock.patch("msplatform.storage.store.os.replace", side_effect=interrupted):
                with self.assertRaisesRegex(OSError, "CANDIDATE_PUBLICATION_SENTINEL") as caught:
                    run_candidate_workflow(plan_path, sys.executable, self.native_fake_executor(observed))
            notes = caught.exception.__notes__
            store_id = next(note.rsplit(": ", 1)[1] for note in notes if "Store run_id" in note)
            asset_id = next(note.rsplit(": ", 1)[1] for note in notes if "asset_id" in note)
            status = store.run_status(store_id)
            self.assertEqual(status["publication_status"], "publishing")
            manifest = store.root / Path(status["work_path"]) / "run_manifest.json"
            original = manifest.read_bytes()
            try:
                manifest.write_bytes(original + b" ")
                with self.assertRaisesRegex(ValueError, "missing or modified"):
                    candidate_workflow.recover_candidate_finalization(self.store_context(root),
                        artifact_store=store, stage_asset_id=asset_id, store_run_id=store_id)
            finally:
                manifest.write_bytes(original)
            recovered = candidate_workflow.recover_candidate_finalization(self.store_context(root),
                artifact_store=store, stage_asset_id=asset_id, store_run_id=store_id)
            self.assertTrue(recovered["run_recovered"])
            self.assertFalse(candidate_workflow.recover_candidate_finalization(self.store_context(root),
                artifact_store=store, stage_asset_id=asset_id, store_run_id=store_id)["run_recovered"])
            self.assertEqual(observed, ["comsol_candidate", "simion_candidate",
                                        "cad_candidate"])
            with self.assertRaises(FileExistsError):
                run_candidate_workflow(plan_path, sys.executable, self.native_fake_executor(observed))
            self.assertEqual(len(observed), 5)

    def test_failed_stage_recovery_preserves_failure_without_replaying_science(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _, plan_path = self.native_workflow_plan(root, "20261128_160200")
            observed = []
            executor = self.native_fake_executor(observed, fail_stage="simion_candidate")
            with self.assertRaises(CandidateWorkflowError) as caught:
                run_candidate_workflow(plan_path, sys.executable, executor)
            summary = caught.exception.summary
            store = ArtifactStore(root / "store")
            self.assertEqual(store.run_status(summary["store_run_id"])["execution_status"], "failed")
            recovered = candidate_workflow.recover_candidate_finalization(self.store_context(root),
                artifact_store=store, stage_asset_id=summary["store_stage_asset_id"],
                store_run_id=summary["store_run_id"])
            self.assertFalse(recovered["stage_recovered"])
            self.assertFalse(recovered["run_recovered"])
            self.assertEqual(recovered["stage"]["state"], "failed")
            self.assertEqual(observed, ["comsol_candidate", "simion_candidate"])

    def test_failed_parent_reuse_uses_real_worker_evidence_without_parent_mutation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _, parent_plan = self.native_workflow_plan(root, "20261128_160500")
            with self.assertRaises(CandidateWorkflowError) as caught:
                run_candidate_workflow(parent_plan, sys.executable,
                    self.native_fake_executor([], fail_stage="cad_candidate"))
            parent = caught.exception.run_root
            before = {path: path.read_bytes() for path in parent.rglob("*") if path.is_file()}
            _, child_plan = self.native_workflow_plan(root, "20261128_160600")
            child, summary = run_candidate_workflow(child_plan, sys.executable, self.native_fake_executor([]),
                reuse_parent=parent, reuse_through="simion_candidate")
            self.assertEqual(summary["status"], "success")
            stages = {stage["stage_id"]: stage for stage in summary["stages"]}
            self.assertEqual(stages["comsol_candidate"]["native_execution"], "reused")
            self.assertEqual(stages["simion_candidate"]["native_execution"], "reused")
            self.assertEqual(stages["cad_candidate"]["execution"], "executed")
            completion = load_json(parent / "results/execution_completion.json")
            self.assertEqual(completion["writer_completion"]["operations"][0]["operation_id"], "candidate_science")
            self.assertEqual(before, {path: path.read_bytes() for path in parent.rglob("*") if path.is_file()})
            self.assertTrue(child.exists())

    def test_missing_and_tampered_parent_fail_closed_then_recover_read_only(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _, parent_plan = self.native_workflow_plan(root, "20261128_160300")
            parent, _ = run_candidate_workflow(parent_plan, sys.executable, self.native_fake_executor([]))
            before = {path: path.read_bytes() for path in parent.rglob("*") if path.is_file()}
            _, child_plan = self.native_workflow_plan(root, "20261128_160400")
            manifest = parent / "run_manifest.json"
            original = manifest.read_bytes()
            manifest.unlink()
            with self.assertRaises((OSError, ValueError)):
                run_candidate_workflow(child_plan, sys.executable, self.native_fake_executor([]),
                                       reuse_parent=parent, reuse_through="cad_candidate")
            manifest.write_bytes(original)
            manifest.write_bytes(original + b" ")
            with self.assertRaises((OSError, ValueError)):
                run_candidate_workflow(child_plan, sys.executable, self.native_fake_executor([]),
                                       reuse_parent=parent, reuse_through="cad_candidate")
            manifest.write_bytes(original)
            child, summary = run_candidate_workflow(child_plan, sys.executable, self.native_fake_executor([]),
                                                   reuse_parent=parent, reuse_through="cad_candidate")
            self.assertEqual(summary["status"], "success")
            self.assertTrue(child.exists())
            self.assertEqual(before, {path: path.read_bytes() for path in parent.rglob("*") if path.is_file()})


if __name__ == "__main__":
    unittest.main()
