"""Solver-free batch projections and full-ID merge contracts; no physics claim."""
from __future__ import annotations
from tests.components.ion_processor.test_support.manifest_fixture import publish_fixture_manifest
from msplatform.components.ion_processor.native_geometry import native_projection
from msplatform.components.ion_processor.gas_regions import project_ip_baseline
from msplatform.adapters.simion.lua_serialization import lua_literal

import msplatform.execution.retention as _canonical_retention
import msplatform.execution.manifest_verification as _canonical_manifest_verification
from msplatform.adapters.simion.native_completion import retention_api as _manifest_retention_api

import copy
import csv
from contextlib import redirect_stdout
from io import StringIO
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from msplatform.execution.resources import resource_path
from msplatform.execution.inputs import python_import_roots
from msplatform.results import ip_continuation, ip_frozen_runtime
from msplatform.io import manifest_records
import tempfile
import unittest
from unittest.mock import patch

from msplatform.io.file_identity import file_sha256
from msplatform.execution.partitioning import batch_plan_from_dispatch
from msplatform.execution.simion_dispatch import plan_simion_dispatch, plan_adaptive_followup
from msplatform.applications import ip_batch_continuation as continuation_app, ip_batch_restore as restore_app
from msplatform.applications import ip_batch_dispatch as dispatch, ip_batch_merge as merging
from msplatform.adapters.simion import particle_batch_io as batch_csv
from msplatform.applications.ip_batch_materialization import materialize_batches
from msplatform.applications import ip_native_preparation as functional
from msplatform.components.ion_processor.timing import derive_native_timing
from msplatform.contracts.ip_force_protocol import STEP_COLUMNS, IMPULSE_COLUMNS


from msplatform.execution.recorded_file_removal import write_json_atomic as write
from msplatform.io import ip_sample_table as c
from msplatform.io.ip_force_observations import TABLES
from msplatform.io.ip_native_events import COLUMNS as EVENTS
from msplatform.io.manifest_records import file_record
import pyarrow.parquet as pq

PROJECT=Path(__file__).resolve().parents[3]/"src/msplatform/components/ion_processor"


class BatchingTests(unittest.TestCase):
    """Exercise real public planning/merge with inert files, never SIMION."""

    def setUp(self) -> None:
        self.temp=tempfile.TemporaryDirectory(prefix="ion_processor_batch_")
        self.addCleanup(self.temp.cleanup)
        self.run=Path(self.temp.name).resolve()/"run"
        self.native_work = self.run.parent / "private-observations"
        self.native_work.mkdir()
        for name in ("inputs","simion","results","logs"):(self.run/name).mkdir(parents=True)
        self.config={name:functional.read_json(PROJECT/"config"/f"{name}.json") for name in ("baseline","gas_environment","numerics","source","native_operating_point")}
        self.config["baseline"]=project_ip_baseline(self.config["gas_environment"],self.config["baseline"])
        self.config["coordinate_transform"]=functional.read_json(PROJECT/"config/coordinate_transform.json")
        self.config["native_timing"]=derive_native_timing(self.config["baseline"])
        self.config["native_projection"]=native_projection(self.config["baseline"],self.config["numerics"])
        self.field=Path(self.temp.name)/"native"
        self.field.mkdir()
        (self.field/"processor.pa0").write_bytes(b"inert field fixture")
        self.manifest=self.field/"run_manifest.json"
        functional.write_json(self.manifest,dict(inputs={},outputs=[dict(path=str(self.field/"processor.pa0"),sha256="A"*64)]))
        self.config["native_field"]=dict(directory=str(self.field),source_manifest=str(self.manifest))
        for name in ("processor.lua","collision_hs1.lua","gas_field.lua","collision_hs1_gas.lua","native_drive.lua","simion_rf_drive.lua","voltage_waveforms.lua","extraction_force_audit.lua","processor.iob"):
            (self.run/"simion"/name).write_bytes(b"inert frozen control "+name.encode())
        shutil.copyfile(PROJECT.parents[3]/"src/msplatform/adapters/simion/resources/scientific_event_csv.lua",self.run/"simion/scientific_event_csv.lua")
        self.save_config()
        functional.write_json(self.run/"inputs/runtime_profiles.json",functional.read_json(PROJECT/"config/runtime_profiles.json"))
        functional.write_json(self.run/"run_config.json",dict(inputs={}))

    def save_config(self) -> None:
        functional.write_json(self.run/"inputs/resolved_model.json",self.config)

    def test_diagnostic_source_reuses_selected_frozen_identity_without_rehash(self) -> None:
        source = Path(self.temp.name) / "native_field_samples.csv"
        source.write_bytes(b"inert field sample\n")
        partial = self.run / "inputs/partial_batch_replay/field_source.json"
        partial.parent.mkdir(parents=True)
        record = {"path": str(source), "bytes": source.stat().st_size, "sha256": "A" * 64}
        partial.write_text(json.dumps(record), encoding="utf-8-sig")
        self.assertEqual(ip_continuation.native_field_sample_path(self.run), source)
        with patch.object(ip_continuation, "file_sha256", side_effect=AssertionError("must reuse source identity")):
            self.assertEqual(ip_continuation.analysis_source_record(self.run, source), record)
        local = self.run / "simion/native_field_samples.csv"
        local.write_bytes(b"local first\n")
        self.assertEqual(ip_continuation.native_field_sample_path(self.run), local)
        local.unlink()
        partial.unlink()
        plan = self.run / "inputs/simion_whole_unit_replay_plan.json"
        plan.write_text(json.dumps({"units": [{"terminal_outputs": [record]}]}), encoding="utf-8-sig")
        self.assertEqual(ip_continuation.native_field_sample_path(self.run), source)
        with patch.object(ip_continuation, "file_sha256", side_effect=AssertionError("must reuse plan identity")):
            self.assertEqual(ip_continuation.analysis_source_record(self.run, source), record)
        plan.write_text(json.dumps({"units": [{"terminal_outputs": [record, record]}]}), encoding="utf-8-sig")
        with self.assertRaisesRegex(ValueError, "field sample reference differs"):
            ip_continuation.native_field_sample_path(self.run)
        with self.assertRaisesRegex(ValueError, "diagnostic source is not bound"):
            ip_continuation.analysis_source_record(self.run, source)
    def assert_retired_batch_actions_cannot_start(self, *actions: str) -> None:
        module = "msplatform.workflows.ion_processor.functional"
        repo = PROJECT.parents[3]
        env = {**os.environ, "PYTHONPATH": str(repo / "src"), "PYTHONNOUSERSITE": "1"}
        self.assertFalse((repo / "src/msplatform/backends/simion/ip_batching.py").exists())
        for action in actions:
            with self.subTest(retired_action=action):
                result = subprocess.run(
                    [sys.executable, "-B", "-m", module, action, "--run", str(self.run)],
                    cwd=self.run.parent, env=env, capture_output=True, text=True, timeout=30,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("No module named 'msplatform.workflows'", result.stderr)

    def test_historical_completed_population_reads_preserve_ancestry_without_native_producer(self) -> None:
        # Inert fixture: the predecessor's exact merge and terminal facts are
        # verified by the real continuation planner, not a simulated solver.
        prior = Path(self.temp.name) / "20261029_120000__test__simion__parent"
        for name in ("inputs", "simion", "results", "logs"):
            (prior / name).mkdir(parents=True)
        for name in ("processor.gem", "runtime.lua", "collision_hs1.lua", "gas_field.lua", "collision_hs1_gas.lua", "native_drive.lua",
                     "simion_rf_drive.lua", "voltage_waveforms.lua", "extraction_force_audit.lua",
                     "processor.fly2", "source_states.lua"):
            (self.run / "simion" / name).write_text("fixture " + name, encoding="utf-8")
            (prior / "simion" / name).write_bytes((self.run / "simion" / name).read_bytes())
        functional.write_json(prior / "inputs/resolved_model.json", self.config)
        functional.write_json(prior / "inputs/runtime_profiles.json", functional.read_json(self.run / "inputs/runtime_profiles.json"))
        functional.write_json(prior / "run_config.json", dict(run_id=prior.name, mode="native_electrode_functional"))
        functional.write_json(self.run / "run_config.json", dict(inputs={}, parameters={}))
        plan = dict(particle_count=100, batches=[dict(index=1, count=100, particle_id_min=1,
            particle_id_max=100, simion_particle_id_offset=0)])
        functional.write_json(prior / "results/simion_execution_batch_plan.json", plan)
        functional.write_json(prior / "results/batch_merge_receipt.json", dict(role="ion_processor_batch_merge", all_ids_closed=True, particle_count=100, batch_count=1))
        functional.write_json(prior / "results/batch_input_validation_receipt.json", dict(role="ion_processor_batch_input_validation", status="validated_before_sample_merge", particle_count=100))
        functional.write_json(prior / "results/simion_batch_resource_usage.json", dict(role="fixture"))
        (prior / "logs/flight.log").write_text("BATCH_LOG index=1 offset=0\nION_PROCESSOR_END\nstatus,Fly completed. 100 splats, 2.19 seconds\n", encoding="utf-8")
        for name in ("events.csv", "samples.csv", "collision_rng_seeds.csv", "hs1_bound_parameters.csv", "extraction_steps.csv", "extraction_impulses.csv", "native_field_samples.csv"):
            (prior / "simion" / name).write_text("inert fixture\n", encoding="utf-8")
        files = [path for path in prior.rglob("*") if path.is_file() and path.name != "run_config.json"]
        manifest = dict(schema_version=2, role="simulation_run_manifest", project=functional.PROJECT, mode="native_electrode_functional",
            run_id=prior.name, status="failed", run_config=_canonical_retention.file_record(prior / "run_config.json"),
            inputs={}, outputs=[_canonical_retention.file_record(path) for path in files])
        functional.write_json(prior / "run_manifest.json", manifest)
        before = {path: path.read_bytes() for path in prior.rglob("*") if path.is_file()}
        # Fixed historical records, not an executable retired producer.
        def recorded_plan(child, direct):
            plan=dict(role="simion_whole_unit_replay_plan",status="ready",reusable_unit_count=1,replay_unit_count=0,
                predecessor=dict(run_dir=str(prior),manifest_sha256=file_sha256(prior/"run_manifest.json")),
                units=[dict(key="complete_population",action="reuse",terminal_outputs=[
                    _canonical_retention.file_record(prior/"simion/events.csv"),
                    _canonical_retention.file_record(prior/"simion/native_field_samples.csv")])])
            plan_path=child/"inputs/simion_whole_unit_replay_plan.json"
            functional.write_json(plan_path,plan)
            config=dict(inputs={},parameters=dict(continuation_predecessor=str(direct)))
            functional.write_json(child/"run_config.json",config)
            inputs={"continuation_plan":_canonical_retention.file_record(plan_path),
                "continuation_predecessor_manifest":_canonical_retention.file_record(direct/"run_manifest.json")}
            if direct!=prior:inputs["continuation_origin_manifest"]=_canonical_retention.file_record(prior/"run_manifest.json")
            manifest=dict(schema_version=2,role="simulation_run_manifest",project=functional.PROJECT,mode="native_electrode_functional",
                run_id=child.name,status="failed",run_config=_canonical_retention.file_record(child/"run_config.json"),inputs=inputs,outputs=[])
            functional.write_json(child/"run_manifest.json",manifest)
            return manifest
        child_manifest=recorded_plan(self.run,prior)
        self.assertEqual(ip_continuation.native_data_directory(self.run),prior/"simion")
        self.assertEqual(ip_continuation.continuation_ancestry(self.run),[self.run,prior])
        grandchild=Path(self.temp.name)/"grandchild";(grandchild/"inputs").mkdir(parents=True)
        recorded_plan(grandchild,self.run)
        self.assertEqual(ip_continuation.native_data_directory(grandchild),prior/"simion")
        self.assertEqual(ip_continuation.continuation_ancestry(grandchild),[grandchild,self.run,prior])
        self.assertEqual(before,{path:path.read_bytes() for path in prior.rglob("*") if path.is_file()})
        child_manifest["inputs"]["continuation_predecessor_manifest"]["sha256"]="0"*64
        functional.write_json(self.run/"run_manifest.json",child_manifest)
        with self.assertRaisesRegex(ValueError,"not bound"):
            ip_continuation.continuation_ancestry(self.run)
        event=prior/"simion/events.csv";event.write_text("tampered",encoding="utf-8")
        record=ip_continuation.analysis_source_record(grandchild,event)
        with self.assertRaisesRegex(AssertionError,"SHA-256 changed"):
            manifest_records.verify_record("historical diagnostic",record)

    def test_private_batch_entries_do_not_forward_old_actions_or_grant_launch(self) -> None:
        from contextlib import redirect_stdout, redirect_stderr
        import io
        from msplatform.execution.run_session import RunSession
        self.assert_retired_batch_actions_cannot_start("prepare-dispatch", "merge-batches")
        for module, name, extra in ((dispatch, "prepare_request", []),
                                    (merging, "merge_batches", ["--batch-plan", str(self.run/"results/unused.json")])):
            with patch.object(module, name) as operation, redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as refused:
                    module.main(["--run", str(self.run), *extra, "--launch"])
                self.assertEqual(refused.exception.code, 2)
                operation.assert_not_called()
        self.config["native_field"] = dict(directory=str(self.run/"simion"), source_manifest=None)
        (self.run/"simion/processor.pa0").write_bytes(b"inert unflown new controller")
        self.save_config()
        output = io.StringIO()
        with patch.object(RunSession, "run_process", side_effect=AssertionError("prepare must not grant launch")), \
                patch.object(subprocess, "Popen", side_effect=AssertionError("prepare must not start a child")), redirect_stdout(output):
            dispatch.main(["--run", str(self.run)])
        self.assertEqual(json.loads(output.getvalue())["particle_count"], 100)
        prepared = functional.read_json(self.run/"inputs/batch_iob_preparation.json")
        self.assertTrue(prepared["requires_vendor_templates"])
        self.assertFalse(list(self.run.glob("simion_batch_*/processor.iob")))
        self.assertFalse((self.run/"logs/flight.log").exists())

    def test_frozen_private_dispatch_and_merge_deny_live_fallback(self) -> None:
        from msplatform.execution.inputs import enumerate_python_sources, freeze_python_package
        repo = PROJECT.parents[3]
        code_root = self.run.parent/"detached-code"
        selected = enumerate_python_sources(repo, package_roots=("src/msplatform",),
            provider_root="src/msplatform", resource_suffixes=(".json",))
        freeze_python_package(repo, code_root, relative_paths=selected)
        bootstrap = (
            "import sys,runpy,importlib.util;from pathlib import Path;"
            "root=Path(sys.argv[1]);sys.path[:0]=[str(root/'src'),str(root)];"
            "module=sys.argv[2];spec=importlib.util.find_spec(module);"
            "assert spec is None or Path(spec.origin).resolve()==(root/'src'/Path(*module.split('.'))).with_suffix('.py').resolve();"
            "sys.argv=[module,*sys.argv[3:]];runpy.run_module(module,run_name='__main__')")
        def invoke(module, *args):
            return subprocess.run([sys.executable, "-I", "-B", "-c", bootstrap,
                str(code_root), module, "--run", str(self.run), *args], cwd=self.run.parent,
                capture_output=True, text=True, encoding="utf-8", timeout=60)
        current = "msplatform.applications.ip_batch_dispatch"
        projected = invoke(current)
        self.assertEqual(projected.returncode, 0, projected.stderr)
        self.assertEqual(json.loads(projected.stdout)["particle_count"], 100)
        entry = code_root/"src/msplatform/applications/ip_batch_dispatch.py"
        original = entry.read_bytes();entry.unlink()
        missing = invoke(current)
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("No module named " + current, missing.stderr)
        self.assertTrue((repo/"src/msplatform/applications/ip_batch_dispatch.py").is_file())
        entry.write_bytes(original)
        _, complete = self.planning();plan = self.materialize(complete);self.populate(plan)
        self.checkpoint_all(plan)
        current = "msplatform.applications.ip_batch_merge"
        arguments = ("--batch-plan", str(self.run/"results/batches.json"), "--native-work", str(self.native_work))
        measured = invoke(current, *arguments)
        self.assertEqual(measured.returncode, 0, measured.stderr)
        self.assertEqual(json.loads(measured.stdout)["particle_count"], 100)
        self.assertEqual(self.typed_terminal_ids(), list(range(1, 101)))
        checker = code_root/"src/msplatform/analysis/ip_batch_observations.py"
        checker.unlink()
        denied = invoke(current, *arguments)
        self.assertNotEqual(denied.returncode, 0)
        self.assertIn("ModuleNotFoundError", denied.stderr)
        self.assertIn("msplatform.analysis.ip_batch_observations", denied.stderr)
        self.assertNotIn("FileNotFoundError", denied.stderr)
        self.assertTrue((repo/"src/msplatform/analysis/ip_batch_observations.py").is_file())

    def test_scientific_dispatch_identity_precedes_iob_materialization(self) -> None:
        processor = self.run / "simion/processor.lua"
        frozen_runtime = self.run / "simion/runtime.lua"
        frozen_runtime.write_bytes(processor.read_bytes())
        retain = ip_frozen_runtime.read_frozen_runtime_profile(self.run)["retain_batch_trajectories"]
        before = set(self.run.rglob("*"))
        early = dispatch.dispatch_request_for_field(
            self.run, self.config, "A" * 64, retain, processor_program=frozen_runtime
        )
        self.assertEqual(before, set(self.run.rglob("*")))
        self.assertEqual(early, dispatch.prepare_request(self.run))
        frozen_runtime.write_bytes(b"different frozen program")
        changed = dispatch.dispatch_request_for_field(
            self.run, self.config, "A" * 64, retain, processor_program=frozen_runtime
        )
        self.assertNotEqual(early["case_input_sha256"], changed["case_input_sha256"])
        frozen_runtime.write_bytes(processor.read_bytes())
        for name in ("gas_field.lua", "collision_hs1_gas.lua"):
            path = self.run / "simion" / name
            original = path.read_bytes()
            try:
                path.write_bytes(original + b" changed")
                altered = dispatch.dispatch_request_for_field(
                    self.run, self.config, "A" * 64, retain, processor_program=frozen_runtime
                )
                self.assertNotEqual(early["case_input_sha256"], altered["case_input_sha256"])
            finally:
                path.write_bytes(original)

    def test_missing_gas_worker_source_refuses_dispatch(self) -> None:
        for name in ("gas_field.lua", "collision_hs1_gas.lua"):
            path = self.run / "simion" / name
            original = path.read_bytes()
            try:
                path.unlink()
                with self.subTest(name=name), self.assertRaises(FileNotFoundError):
                    dispatch.dispatch_request_for_field(
                        self.run, self.config, "A" * 64, False,
                        processor_program=self.run / "simion/processor.lua")
            finally:
                path.write_bytes(original)
    def test_frozen_runtime_rejects_duplicate_authority_keys(self) -> None:
        from msplatform.results.ip_frozen_runtime import read_frozen_runtime_profile

        current = self.run / "inputs/runtime_profiles.json"
        original = current.read_text(encoding="utf-8")
        invalid = original.replace('"schema_version": 1', '"schema_version": 2, "schema_version": 1', 1)
        self.assertNotEqual(invalid, original)
        current.write_text(invalid, encoding="utf-8")
        payload = current.read_bytes()
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            read_frozen_runtime_profile(self.run)
        self.assertEqual(current.read_bytes(), payload)

    def test_runtime_budget_identity_is_explicit_and_legacy_is_rejected(self) -> None:
        current = self.run / "inputs/runtime_profiles.json"
        registry = functional.read_json(current)
        expected = registry["profiles"][0]
        self.assertEqual(ip_frozen_runtime.read_frozen_runtime_profile(self.run), expected)
        legacy = self.run / "inputs/execution_profiles.json"
        registry["role"] = "ion_processor_execution_profiles"
        functional.write_json(legacy, registry)
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            ip_frozen_runtime.read_frozen_runtime_profile(self.run)
        current.unlink()
        original = legacy.read_bytes()
        with self.assertRaises(FileNotFoundError):
            ip_frozen_runtime.read_frozen_runtime_profile(self.run)
        self.assertEqual(legacy.read_bytes(), original)

    def test_partial_replay_accepts_only_the_manifest_bound_current_profile(self) -> None:
        from msplatform.execution.terminal_publication import publish_terminal_state

        profile_name = "inputs/runtime_profiles.json"
        registry = functional.read_json(self.run / profile_name)
        old_role = "ion_processor_execution_profiles"
        for case in ("bound", "missing", "unbound", "old_name", "shadow", "bad_role", "tampered", "policy"):
            with self.subTest(case=case):
                previous = self.run.parent / case
                for folder in ("inputs", "simion", "results"):
                    (previous / folder).mkdir(parents=True)
                # Both owners have the actual current IP author and identical solver-input bytes.
                prior_model = previous / "inputs/resolved_model.json"
                shutil.copyfile(self.run / "inputs/resolved_model.json", prior_model)
                inputs = {}
                for name in ("processor.gem", "runtime.lua", "collision_hs1.lua", "gas_field.lua",
                             "collision_hs1_gas.lua", "native_drive.lua", "simion_rf_drive.lua",
                             "voltage_waveforms.lua", "extraction_force_audit.lua",
                             "processor.fly2", "source_states.lua"):
                    target = previous / "simion" / name
                    target.write_bytes(name.encode())
                    (self.run / "simion" / name).write_bytes(target.read_bytes())
                    inputs[name] = file_record(target)
                flight = previous / ip_continuation.IP_FLIGHT_COMPLETION
                write(flight, dict(schema_version=1, role="ion_processor_flight_completion",
                                   native_completed=False, writers_stopped=True))
                run_config = previous / "run_config.json"
                write(run_config, {})
                profile = previous / profile_name
                legacy = previous / "inputs/execution_profiles.json"
                if case not in {"missing", "old_name"}:
                    values = copy.deepcopy(registry)
                    if case == "bad_role":
                        values["role"] = old_role
                    if case == "policy":
                        values["profiles"][0]["retain_batch_trajectories"] = not values["profiles"][0]["retain_batch_trajectories"]
                    write(profile, values)
                if case not in {"missing", "unbound", "old_name"}:
                    inputs["runtime_profiles"] = file_record(profile)
                if case in {"old_name", "shadow"}:
                    write(legacy, dict(registry, role=old_role))
                publish_terminal_state(previous, {"status": "failed"}, dict(
                    schema_version=2, role="simulation_run_manifest", project="ion_processor",
                    mode="native_electrode_functional", status="failed", run_id=previous.name,
                    run_config=file_record(run_config), inputs=inputs,
                    outputs=[file_record(prior_model), file_record(flight)]))
                if case == "tampered":
                    data = profile.read_bytes()
                    self.assertIn(bytes([10]), data)
                    profile.write_bytes(data.replace(bytes([10]), b" ", 1))
                if case == "bound":
                    _, checked = continuation_app.validate_continuation_science(self.run, previous)
                    self.assertEqual(checked, self.config)
                    continue
                expected = {
                    "missing": "must uniquely bind inputs/runtime_profiles",
                    "unbound": "must uniquely bind inputs/runtime_profiles",
                    "old_name": "must uniquely bind inputs/runtime_profiles",
                    "shadow": "ambiguous frozen runtime profile",
                    "bad_role": "runtime profile identity differs",
                    "tampered": "IP predecessor inputs/runtime_profiles",
                    "policy": "trajectory output policy differs",
                }
                with self.assertRaisesRegex((ValueError, AssertionError), expected[case]):
                    continuation_app.validate_continuation_science(self.run, previous)
                self.assertFalse((self.run / "inputs/partial_batch_replay").exists())

    def publishable_config(self) -> None:
        functional.write_json(self.run/"run_config.json", dict(
            schema_version=2, run_id="20261017_120000__test__simion__manifest-fixture",
            project=functional.PROJECT, mode="native_electrode_functional",
            project_root=str(self.run),
            inputs=dict(model="inputs/resolved_model.json", runtime=str(self.run/"simion/processor.lua")),
            artifact_retention=dict(policy_version=1, **{"class":"solver_review"}, reason="Inert native output fixture")))

    def verify_published_manifest(self) -> None:
        with patch.object(sys, "argv", ["verifier", str(self.run/"run_manifest.json")]):
            _canonical_manifest_verification.main(retention_api=_manifest_retention_api)

    def test_frozen_inputs_are_read_once_per_publication_stage_and_generated_assets_remain_outputs(self) -> None:
        self.publishable_config()
        field = self.run/"simion/processor.pa0"
        field.write_bytes(b"inert generated native field")
        checkpoint = self.run/"results/native_field_preparation.json"
        checkpoint.write_text('{"status":"prepared"}', encoding="utf-8")
        runtime = (self.run/"simion/processor.lua").resolve()
        with patch.object(manifest_records, "file_sha256", wraps=file_sha256) as reader:
            manifest = publish_fixture_manifest(self.run,"success")
            self.assertEqual(sum(Path(call.args[0]).resolve()==runtime for call in reader.call_args_list),1)
            reader.reset_mock()
            self.verify_published_manifest()
            self.assertEqual(sum(Path(call.args[0]).resolve()==runtime for call in reader.call_args_list),1)
        inputs = {Path(record["path"]).resolve() for record in manifest["inputs"].values()}
        outputs = {Path(record["path"]).resolve():record for record in manifest["outputs"]}
        self.assertFalse(inputs & outputs.keys())
        self.assertIn((self.run/"inputs/resolved_model.json").resolve(), inputs)
        self.assertEqual(outputs[field.resolve()]["retention_role"],"solver_native_binary")
        self.assertIn(checkpoint.resolve(), outputs)

    def test_input_tampering_fails_full_verifier_without_duplicate_output(self) -> None:
        self.publishable_config()
        publish_fixture_manifest(self.run,"success")
        runtime = self.run/"simion/processor.lua"
        payload = runtime.read_bytes()
        runtime.write_bytes(payload[:-1]+b"!")
        with self.assertRaisesRegex(AssertionError,"SHA-256 changed"):
            self.verify_published_manifest()

    def test_many_worker_outputs_use_public_manifest_api_without_argv(self) -> None:
        self.publishable_config()
        for index in range(300):
            path=self.run/"results"/("worker_"+str(index)+"_"+"x"*90+".csv")
            path.write_text("particle_id\n1\n",encoding="utf-8")
        (self.run/"run_manifest.json").write_text("{}",encoding="utf-8")
        (self.run/"results/.private").write_text("private",encoding="utf-8")
        manifest = publish_fixture_manifest(self.run,"failed")
        outputs = [Path(record["path"]) for record in manifest["outputs"]]
        self.assertEqual(len([path for path in outputs if path.name.startswith("worker_")]),300)
        self.assertGreater(sum(len(str(path)) for path in outputs),32767)
        self.assertFalse(any(path.name in {"run_manifest.json","run_config.json",".private"} for path in outputs))
        with patch.object(sys,"argv",["verifier",str(self.run/"run_manifest.json"),"--require-status","failed"]):
            _canonical_manifest_verification.main(retention_api=_manifest_retention_api)

    def test_guarded_new_controller_identity_avoids_hash_and_rejects_external_override(self) -> None:
        external = self.run / "inputs/resolved_model.json"
        record = dict(path=str((self.field/"processor.pa0").resolve()), bytes=(self.field/"processor.pa0").stat().st_size, sha256="A"*64)
        with self.assertRaisesRegex(ValueError, "external published"):
            dispatch.prepare_request(self.run, record)
        self.config["native_field"].pop("source_manifest")
        target = self.run/"simion/processor.pa0"
        target.write_bytes(b"stopped new family")
        self.config["native_field"]["directory"] = str(target.parent)
        functional.write_json(external, self.config)
        record = dict(path=str(target.resolve()), bytes=target.stat().st_size, sha256=file_sha256(target))
        def guarded_hash(path):
            if Path(path).resolve() == target.resolve():
                raise AssertionError("duplicate PA hash")
            return file_sha256(path)
        with patch.object(dispatch, "file_sha256", side_effect=guarded_hash):
            result = dispatch.prepare_request(self.run, record)
        self.assertEqual(result["particle_count"], self.config["source"]["particle_count"])
        for invalid in (dict(record, path=str(self.field/"processor.pa0")), dict(record, bytes=0), dict(record, sha256="invalid")):
            with self.assertRaisesRegex(ValueError, "guarded native controller"):
                dispatch.prepare_request(self.run, invalid)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_initial_observation_prepare_dispatch_transports_live_guard_identity_without_duplicate_reads(self) -> None:
        self.config["native_field"] = dict(directory=str(self.run/"simion"), source_manifest=None)
        functional.write_json(self.run/"inputs/resolved_model.json", self.config)
        suffixes = ["#", "0", "-surf", *map(str, self.config["native_projection"]["electrode_ids"])]
        for suffix in suffixes:
            (self.run/"simion"/("processor.pa"+suffix)).write_bytes(("stopped "+suffix).encode())
        runner = PROJECT.parents[3]/"src/msplatform/applications/resources/ion_processor_native_stage.ps1"
        source = runner.read_text(encoding="utf-8")
        start = source.index("  $resolvedModel=Get-Content (Join-Path $run 'inputs/resolved_model.json')")
        block = source[start:source.index("  $iobPreparation=", start)]
        script = self.run/"guard_projection.ps1"
        script.write_text(r"""param($Repo,$Runner,$Run,$Python)
Set-StrictMode -Version Latest;$ErrorActionPreference='Stop'
. (Join-Path $Repo 'src/msplatform/adapters/simion/resources/short_pa_path_support.ps1')
$ast=[Management.Automation.Language.Parser]::ParseFile($Runner,[ref]$null,[ref]$null)
foreach($name in @('Enter-IonProcessorNativeFlightGuards','Complete-IonProcessorNativeFlightGuards')){
 $node=$ast.Find({param($n)$n-is[Management.Automation.Language.FunctionDefinitionAst]-and$n.Name-eq$name},$true)
 Invoke-Expression $node.Extent.Text
}
$original=${function:Get-ImmutablePaSourceVerificationSha256};$script:reads=0
function Get-ImmutablePaSourceVerificationSha256 {param($Stream,$Length) $script:reads++;& $original -Stream $Stream -Length $Length}
function Invoke-PreparedPython {
 param($Arguments)
 foreach($record in $nativeFlightGuardContext.records){if(-not$record.stream.CanRead){throw 'prepare lost live guard'}}
 if($Arguments-notcontains'--native-pa0-record'){throw 'initial observation prepare omitted guarded identity'}
 & $Python @Arguments|Out-Host
 if($LASTEXITCODE-ne0){throw 'actual prepare CLI failed'}
}
function Write-RunJson {param($Path,$Value) $Value|ConvertTo-Json -Depth 20|Set-Content $Path}
""" + block + r"""
$count=$nativeFlightGuardContext.records.Count
if($script:reads-ne$count){throw 'native family read more than once before dispatch'}
Complete-IonProcessorNativeFlightGuards -Context $nativeFlightGuardContext -VerificationPath (Join-Path $Run 'verification.json')
if($script:reads-ne$count-or$global:MassSpectrometryImmutablePaSourceGuards.Count){throw 'close reread or leaked protection'}
'FORMAL_GUARDED_IDENTITY=PASS'
""", encoding="utf-8")
        result = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-File", str(script), str(PROJECT.parents[3]),
            str(runner), str(self.run), sys.executable], cwd=PROJECT.parents[3], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=30,
            env={**os.environ,"PYTHONPATH":os.pathsep.join(python_import_roots(PROJECT.parents[3])),"PYTHONNOUSERSITE":"1"})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("FORMAL_GUARDED_IDENTITY=PASS", result.stdout)

    def planning(self) -> tuple[dict,dict]:
        request=dispatch.prepare_request(self.run)
        initial=plan_simion_dispatch(request,[],available_memory_bytes=24*1024**3,total_physical_memory_bytes=48*1024**3)
        complete=plan_adaptive_followup(initial,3*1024**3,observed_cpu_percent=10,available_memory_bytes=20*1024**3,total_physical_memory_bytes=48*1024**3)
        return initial,complete

    def materialize(self,dispatch: dict) -> dict:
        plan=batch_plan_from_dispatch(dispatch)
        functional.write_json(self.run/"results/batches.json",plan)
        materialize_batches(self.run,self.run/"results/batches.json")
        return plan

    def test_materialization_integer_admission_and_old_entry_refuse_before_native_writer(self) -> None:
        from msplatform.applications import ip_batch_materialization as application
        initial, _ = self.planning()
        plan = batch_plan_from_dispatch(initial)
        plan_path = self.run / "results/invalid_materialization.json"
        original = (self.run / "run_config.json").read_bytes()
        invalid = []
        for field in ("index", "particle_id_min", "particle_id_max", "count", "simion_particle_id_offset"):
            for value in (True, 1.0, "1"):
                changed = copy.deepcopy(plan)
                changed["batches"][0][field] = value
                invalid.append((field, value, changed))
        for field, value in (("index", 0), ("simion_particle_id_offset", 1), ("particle_id_min", 0)):
            changed = copy.deepcopy(plan)
            changed["batches"][0][field] = value
            invalid.append((field, value, changed))
        invalid.append(("particle_count", 99, dict(plan, particle_count=99)))
        with patch.object(application, "materialize_native_batch_inputs") as native:
            for field, value, changed in invalid:
                functional.write_json(plan_path, changed)
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    application.materialize_batches(self.run, plan_path)
                native.assert_not_called()
                self.assertEqual((self.run / "run_config.json").read_bytes(), original)
        self.assertFalse(list(self.run.glob("simion_batch_*")))
        self.assert_retired_batch_actions_cannot_start("materialize-batches")
        with patch.object(application, "materialize_batches", return_value={"workers": []}) as materialize:
            application.main(["--run", str(self.run), "--batch-plan", str(plan_path)])
            materialize.assert_called_once_with(self.run, plan_path)

    def test_public_initial_observation_replan_retains_live_first_inputs(self) -> None:
        initial,complete=self.planning()
        self.assertEqual(initial["waves"][0]["batches"][0]["count"],10)
        self.assertEqual(initial["estimation"]["observation_seconds"],45)
        self.materialize(initial)
        first=self.run/"simion_batch_0001"
        before=(first/"frozen_config.lua").read_bytes()
        (first/"events.csv").write_text("live worker sentinel",encoding="utf-8")
        plan=self.materialize(complete)
        self.assertEqual((first/"events.csv").read_text(),"live worker sentinel")
        self.assertEqual((first/"frozen_config.lua").read_bytes(),before)
        self.assertEqual(plan["batches"][0],initial["waves"][0]["batches"][0])
        for batch in plan["batches"]:
            folder=self.run/f"simion_batch_{batch['index']:04d}"
            self.assertEqual((folder/"processor.iob").read_bytes(),(self.run/"simion/processor.iob").read_bytes())
            relative=os.path.relpath(self.field/"processor.pa0",self.run/"simion")
            self.assertEqual((folder/relative).resolve(),(self.field/"processor.pa0").resolve())
            receipt=functional.read_json(folder/"batch_input.json")
            self.assertEqual(receipt["source_global_ids"],list(range(batch["particle_id_min"],batch["particle_id_max"]+1)))
            self.assertIn('[1]={t=0', (folder/"source_states.lua").read_text())
        changed=copy.deepcopy(plan);changed["batches"][0]["count"]+=1
        functional.write_json(self.run/"results/changed.json",changed)
        with self.assertRaises(ValueError):materialize_batches(self.run,self.run/"results/changed.json")

    def test_resource_identity_separates_source_and_coordinate_contract(self) -> None:
        initial=dispatch.prepare_request(self.run)["case_input_sha256"]
        self.config["source"]["species"]["mass_amu"]+=1
        self.save_config()
        changed=dispatch.prepare_request(self.run)["case_input_sha256"]
        self.assertNotEqual(initial,changed)
        self.config["coordinate_transform"]["translation_mm"][2]+=0.1
        self.save_config()
        self.assertNotEqual(changed,dispatch.prepare_request(self.run)["case_input_sha256"])
        before = dispatch.prepare_request(self.run)["case_input_sha256"]
        self.config["native_timing"]["primary_quench_us"] += .001
        self.save_config()
        self.assertNotEqual(before, dispatch.prepare_request(self.run)["case_input_sha256"])

    def test_trajectory_output_policy_is_frozen_in_worker_and_resource_identity(self) -> None:
        initial, _ = self.planning()
        before=dispatch.prepare_request(self.run)
        self.materialize(initial)
        self.assertEqual((self.run/"simion_batch_0001/voltage_waveforms.lua").read_bytes(),
                         (self.run/"simion/voltage_waveforms.lua").read_bytes())
        text=(self.run/"simion_batch_0001/frozen_config.lua").read_text()
        self.assertIn('["retain_trajectories"]=false', text)
        self.assertIn('["native_timing"]='+lua_literal(self.config["native_timing"]),text)
        profile=functional.read_json(self.run/"inputs/runtime_profiles.json")
        profile["profiles"][0]["retain_batch_trajectories"]=True
        functional.write_json(self.run/"inputs/runtime_profiles.json",profile)
        after=dispatch.prepare_request(self.run)
        self.assertNotEqual(before["case_input_sha256"],after["case_input_sha256"])
        self.assertNotEqual(before["field_loading_policy_id"],after["field_loading_policy_id"])

    def test_waveform_dependency_is_part_of_whole_unit_identity(self) -> None:
        before = dispatch.prepare_request(self.run)["case_input_sha256"]
        (self.run/"simion/voltage_waveforms.lua").write_bytes(b"changed frozen arithmetic")
        self.assertNotEqual(before, dispatch.prepare_request(self.run)["case_input_sha256"])

    def test_generated_template_lua_projects_actual_load_save_and_preserves_canonical_receipt(self) -> None:
        lua=Path(os.environ.get('SIMION_LUA_EXE') or shutil.which('lua') or shutil.which('lua5.1') or 'C:/Program Files/SIMION-2020/lua.exe')
        if not lua.is_file():self.skipTest('Standalone Lua interpreter unavailable')
        self.config['native_field']=dict(directory=str(self.run/'simion'),source_manifest=None)
        (self.run/'simion/processor.pa0').write_bytes(b'inert not PA')
        self.save_config();dispatch.prepare_request(self.run)
        helper=resource_path('native_run_path.lua')
        shutil.copyfile(helper,self.run/'simion/native_run_path.lua')
        target=self.run.parent/'execution'
        harness=self.run/'template_probe.lua'
        script_path=(self.run/'simion/build_batch_iobs.lua').as_posix()
        field=(target/'simion/processor.pa0').as_posix()
        harness.write_text('local expected='+json.dumps(field)+"\nlocal saved={}\nsimion={wb={instances={{pa={path=expected}}}}}\n"
          +"function simion.wb:load(path) assert(path:gsub(string.char(92),'/')=="+json.dumps((target/'simion/processor.iob').as_posix())+") end\n"
          +"function simion.wb:save(path) assert(path:gsub(string.char(92),'/'):find("+json.dumps(target.as_posix())+",1,true)==1);saved[#saved+1]=path end\n"
          +'dofile('+json.dumps(script_path)+")\nassert(#saved==100)\nprint('TEMPLATE_PROJECTION=PASS')\n",encoding='utf-8',newline='\n')
        result=subprocess.run([str(lua),str(harness)],cwd=self.run,env={**os.environ,'MASS_SPECTROMETRY_RUN_DIRECTORY':str(self.run),
          'MASS_SPECTROMETRY_RUN_EXECUTION_DIRECTORY':str(target)},capture_output=True,text=True,encoding='utf-8',timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertIn('TEMPLATE_PROJECTION=PASS',result.stdout)
        receipt=functional.read_json(self.run/'inputs/batch_iob_preparation.json')
        self.assertEqual(receipt['native_pa0_record']['path'],str((self.run/'simion/processor.pa0').resolve()))

    def test_local_native_field_requires_preflight_vendor_templates(self) -> None:
        self.config["native_field"]=dict(directory=str(self.run/"simion"),source_manifest=None)
        (self.run/"simion/processor.pa0").write_bytes(b"inert local field")
        self.save_config()
        request=dispatch.prepare_request(self.run)
        meta=functional.read_json(self.run/"inputs/batch_iob_preparation.json")
        self.assertTrue(meta["requires_vendor_templates"])
        self.assertEqual(meta["template_count"],100)
        script=(self.run/"simion/build_batch_iobs.lua").read_text()
        self.assertEqual(script.count("wb:load("),1)
        self.assertEqual(script.count("wb:save("),100)
        self.assertNotIn("refine",script.lower())
        self.assertNotIn("fast_adjust",script)
        initial=plan_simion_dispatch(request,[])
        with self.assertRaisesRegex(ValueError,"receipt|template"):
            self.materialize(initial)
        # Inert template stands for the vendor-produced IOB only in this fixture.
        (self.run/"simion_batch_0001/processor.iob").write_bytes(b"native template fixture")
        self.materialize(initial)
        self.assertEqual((self.run/"simion_batch_0001/processor.iob").read_bytes(),b"native template fixture")

    def vendor_template_fixture(self) -> dict:
        self.config["native_field"] = dict(directory=str(self.run/"simion"), source_manifest=None)
        (self.run/"simion/processor.pa0").write_bytes(b"inert local native field")
        self.save_config()
        request = dispatch.prepare_request(self.run)
        folder = self.run/"simion_batch_0001"
        (folder/"processor.iob").write_bytes(b"vendor-rebased IOB fixture differs from canonical")
        for name in ("processor.lua", "processor.fly2"):
            canonical = self.run/"simion"/name
            if not canonical.exists():
                canonical.write_bytes(b"inert full master particle fixture")
            (folder/name).write_bytes(canonical.read_bytes())
        return plan_simion_dispatch(request, [])

    def test_vendor_save_three_file_template_is_verified_then_sliced(self) -> None:
        initial = self.vendor_template_fixture()
        folder = self.run/"simion_batch_0001"
        original_iob = (folder/"processor.iob").read_bytes()
        master_fly2 = (self.run/"simion/processor.fly2").read_bytes()
        self.materialize(initial)
        self.assertEqual((folder/"processor.iob").read_bytes(), original_iob)
        self.assertEqual((folder/"processor.lua").read_bytes(), (self.run/"simion/processor.lua").read_bytes())
        self.assertNotEqual((folder/"processor.fly2").read_bytes(), master_fly2)
        self.assertEqual((self.run/"simion/processor.fly2").read_bytes(), master_fly2)
        self.assertTrue((folder/"batch_input.json").is_file())
        for name in ("gas_field.lua", "collision_hs1_gas.lua"):
            self.assertEqual((folder / name).read_bytes(), (self.run / "simion" / name).read_bytes())
            config = functional.read_json(self.run / "run_config.json")
            self.assertIn(str((folder / name).relative_to(self.run)), config["inputs"])

    def test_vendor_template_drift_or_unknown_file_is_rejected_before_overwrite(self) -> None:
        initial = self.vendor_template_fixture()
        folder = self.run/"simion_batch_0001"
        for name in ("processor.lua", "processor.fly2", "unexpected.txt"):
            with self.subTest(name=name):
                path = folder/name
                original = path.read_bytes() if path.exists() else None
                path.write_bytes(b"unapproved vendor companion fixture")
                with self.assertRaisesRegex(ValueError, "companion differs|without an immutable"):
                    self.materialize(initial)
                self.assertEqual(path.read_bytes(), b"unapproved vendor companion fixture")
                self.assertFalse((folder/"frozen_config.lua").exists())
                if original is None:
                    path.unlink()
                else:
                    path.write_bytes(original)

    def attempt(self, batch):
        index = batch["index"]
        return self.native_work / f"ip_batch_{index:04d}" / ("attempt-" + f"{index:032x}")

    def populate(self, plan: dict, *, originals=None) -> None:
        from msplatform.io.ip_collision_observations import HS1_COLUMNS, RNG_COLUMNS

        gas = self.config["baseline"]["gas"]
        expected = (gas["mass_amu"], gas["temperature_k"], 0, gas["cross_section_m2"],
                    gas["mean_free_path_mm"], self.config["numerics"]["hs1_steps_per_mfp"],
                    self.config["numerics"]["seed"] + 1, 0, 0)
        for batch in plan["batches"]:
            folder = self.attempt(batch)
            folder.mkdir(parents=True, exist_ok=True)
            events, samples, seeds = [], [], []
            for local in range(1, batch["count"] + 1):
                ordinal = batch["simion_particle_id_offset"] + local
                global_id = ordinal if originals is None else originals[ordinal - 1]
                native_id = local if originals is None else global_id
                state = (global_id, 0, 0, 1, 0, 0)
                events.extend([("source", native_id, "none", 0, *state),
                               ("terminal", native_id, "timeout", 10, *state)])
                samples.append((native_id, 0, *state))
                seeds.append((native_id, global_id, self.config["numerics"]["seed"] + global_id - 1))
            _write_wire(folder / "events.csv", EVENTS, events)
            _write_wire(folder / "samples.csv", c.COLUMNS, samples)
            _write_wire(folder / "extraction_steps.csv", STEP_COLUMNS, [])
            _write_wire(folder / "extraction_impulses.csv", IMPULSE_COLUMNS, [])
            _write_wire(folder / "collision_rng_seeds.csv", RNG_COLUMNS, seeds)
            _write_wire(folder / "hs1_bound_parameters.csv", HS1_COLUMNS,
                        [(phase, *expected) for phase in ("before_init", "after_init")])
            log = self.run / "logs" / f"flight_batch_{batch['index']:04d}.log"
            log.write_text(f"INERT FIXTURE\nION_PROCESSOR_END\nstatus,Fly completed. {batch['count']} splats, 2.19 seconds\n",
                           encoding="utf-8")

    def checkpoint(self, batch, *, originals=None):
        index = batch["index"]
        identity = dict(root_process_id=101 + index, root_process_started_at_utc_ticks=222 + index)
        return merging.checkpoint_sampled_worker(
            native_work=self.native_work, attempt_work=self.attempt(batch), run=self.run, batch=batch,
            process=dict(identity, exit_code=0, completed=True, pressure_terminated=False), registered=identity,
            stdout=self.run / "logs" / f"flight_batch_{index:04d}.log", original_ids=originals,
            force_audit="extraction_force_audit" in self.config,
        )

    def checkpoint_all(self, plan):
        return [self.checkpoint(batch) for batch in plan["batches"]]

    def merge(self):
        return merging.merge_batches(self.run, self.run / "results/batches.json", native_work=self.native_work)

    def typed_terminal_ids(self):
        return [row["particle_id"] for row in ip_continuation.open_ip_population_events(self.run, self.native_work)
                if row["event"] == "terminal"]

    def assert_no_closed_batch_or_merge(self, batch):
        index = batch["index"]
        self.assertFalse((self.attempt(batch).parent / "checkpoint" /
                          f"native_batch_completion_{index:04d}.json").exists())
        self.assertFalse((self.run / "results/batch_merge_receipt.json").exists())

    def test_public_merge_restores_full_ids_and_seed_audit(self) -> None:
        from msplatform.io.ip_collision_observations import read_hs1_observation, read_rng_observations

        _, complete = self.planning()
        plan = self.materialize(complete)
        self.populate(plan)
        self.checkpoint_all(plan)
        result = self.merge()
        ids = list(range(1, 101))
        self.assertEqual(result["particle_count"], len(ids))
        self.assertEqual(self.typed_terminal_ids(), ids)
        seeds = read_rng_observations(ip_continuation.current_ip_collision_rng_record(self.run))
        self.assertEqual(list(seeds), [
            dict(particle_id=pid, global_particle_id=pid, seed=self.config["numerics"]["seed"] + pid - 1)
            for pid in ids
        ])
        self.assertEqual([entry["index"] for entry in result["hs1_observations"]],
                         [batch["index"] for batch in plan["batches"]])
        for entry in result["hs1_observations"]:
            rows = read_hs1_observation(entry["observation"])
            self.assertEqual([row["phase"] for row in rows], ["before_init", "after_init"])
            self.assertTrue(all(row["pressure_pa"] == 0. for row in rows))
        self.assertEqual(list(self.run.rglob("*.csv")), [])
        self.assertEqual(list(self.run.rglob("*events*.parquet")), [])
        self.assertFalse(list(self.run.rglob("events_id_first.csv")))

    def test_private_checkpoint_preserves_original_sparse_ids_and_seeds_without_rebasing(self) -> None:
        from msplatform.io.ip_collision_observations import read_rng_observations
        from msplatform.io.ip_native_events import read_native_events

        _, complete = self.planning()
        plan = self.materialize(complete)
        original = [2 + 3 * index for index in range(100)]
        self.populate(plan, originals=original)
        seen = []
        for batch in plan["batches"]:
            fact = self.checkpoint(batch, originals=original)
            expected = original[batch["particle_id_min"] - 1:batch["particle_id_max"]]
            subset = [row["particle_id"] for row in read_native_events(fact["native_events"]) if row["event"] == "terminal"]
            self.assertEqual(subset, expected)
            self.assertEqual([row["particle_id"] for row in c.read_samples(fact["sampled_trajectory"])], expected)
            self.assertEqual(list(read_rng_observations(fact["collision_rng"])), [
                dict(particle_id=pid, global_particle_id=pid, seed=self.config["numerics"]["seed"] + pid - 1)
                for pid in expected
            ])
            seen.extend(subset)
        self.assertEqual(seen, original)
        self.assertNotIn("injected_source", functional.read_json(self.run / "inputs/resolved_model.json"))
        self.assertFalse((self.run / "results/batch_merge_receipt.json").exists())

    def test_checkpoint_requires_unique_native_completion_and_matching_count(self) -> None:
        _, complete = self.planning()
        plan = self.materialize(complete)
        first = plan["batches"][0]
        count = first["count"]
        fact = f"status,Fly completed. {count} splats, 2.19 seconds\n"
        for text, error in (
            ("ION_PROCESSOR_END\n", "exactly one"),
            ("ION_PROCESSOR_END\n" + fact + fact, "exactly one"),
            (f"ION_PROCESSOR_END\nstatus,Fly completed. {count + 1} splats, 2.19 seconds\n", "frozen particle count"),
            (fact, "frozen particle count"),
        ):
            with self.subTest(error=error, text=text):
                self.populate(plan)
                log = self.run / "logs" / f"flight_batch_{first['index']:04d}.log"
                log.write_text(text, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, error):
                    self.checkpoint(first)
                self.assert_no_closed_batch_or_merge(first)

    def test_checkpoint_rejects_missing_terminal_and_wrong_global_seed(self) -> None:
        _, complete = self.planning()
        plan = self.materialize(complete)
        first = plan["batches"][0]
        self.populate(plan)
        folder = self.attempt(first)
        fields, events = batch_csv.read_native_particle_csv(folder / "events.csv")
        batch_csv.write_native_particle_csv(folder / "events.csv", fields, events[:-1])
        with self.assertRaisesRegex(ValueError, "close"):
            self.checkpoint(first)
        self.assert_no_closed_batch_or_merge(first)
        self.populate(plan)
        fields, seeds = batch_csv.read_native_particle_csv(folder / "collision_rng_seeds.csv")
        seeds[0]["global_particle_id"] = "9001"
        batch_csv.write_native_particle_csv(folder / "collision_rng_seeds.csv", fields, seeds)
        with self.assertRaisesRegex(ValueError, "RNG"):
            self.checkpoint(first)
        self.assert_no_closed_batch_or_merge(first)

    def test_force_observation_merge_rebases_only_particle_ids_and_preserves_protocol(self) -> None:
        from msplatform.io.ip_force_observations import read_force_observations

        _, complete = self.planning()
        plan = self.materialize(complete)
        self.config["extraction_force_audit"] = {}
        self.save_config()
        self.populate(plan)
        expected = []
        for batch in plan["batches"]:
            folder = self.attempt(batch)
            step = dict.fromkeys(STEP_COLUMNS, 0)
            step.update(particle_id=1, step_index=2, start_t_us=7500, end_t_us=7500.01, pressure_pa=.2)
            _write_wire(folder / "extraction_steps.csv", STEP_COLUMNS, [[step[key] for key in STEP_COLUMNS]])
            impulses = []
            for electrode in range(1, 16):
                row = dict.fromkeys(IMPULSE_COLUMNS, 0)
                row.update(particle_id=1, step_index=2, electrode_id=electrode, start_t_us=7500,
                           end_t_us=7500.01, unit_integral_ex_us_per_mm=electrode * .001)
                impulses.append([row[key] for key in IMPULSE_COLUMNS])
            _write_wire(folder / "extraction_impulses.csv", IMPULSE_COLUMNS, impulses)
            expected.append(batch["particle_id_min"])
        self.checkpoint_all(plan)
        observed = self.merge()["force_observations"]
        steps = list(read_force_observations(self.run, "steps", observed["steps"]))
        self.assertEqual(tuple(steps[0]), STEP_COLUMNS)
        self.assertEqual([r["particle_id"] for r in steps], expected)
        self.assertTrue(all(r["step_index"] == 2 and r["start_t_us"] == 7500. and r["pressure_pa"] == .2 for r in steps))
        impulses = list(read_force_observations(self.run, "impulses", observed["impulses"]))
        self.assertEqual(tuple(impulses[0]), IMPULSE_COLUMNS)
        self.assertEqual([r["particle_id"] for r in impulses], [pid for pid in expected for _ in range(15)])
        for offset in range(0, len(impulses), 15):
            self.assertEqual([r["electrode_id"] for r in impulses[offset:offset + 15]], list(range(1, 16)))
            self.assertAlmostEqual(impulses[offset + 14]["unit_integral_ex_us_per_mm"], .015)
        self.assertFalse(list(self.run.rglob("extraction_*.csv")))

    def test_force_wire_rejects_reordered_header_and_foreign_local_id(self) -> None:
        _, complete = self.planning()
        plan = self.materialize(complete)
        self.config["extraction_force_audit"] = {}
        self.save_config()
        first = plan["batches"][0]
        folder = self.attempt(first)
        for name, columns in (("extraction_steps.csv", STEP_COLUMNS), ("extraction_impulses.csv", IMPULSE_COLUMNS)):
            with self.subTest(file=name, case="header"):
                self.populate(plan)
                swapped = list(columns)
                swapped[1], swapped[2] = swapped[2], swapped[1]
                _write_wire(folder / name, swapped, [])
                with self.assertRaisesRegex(ValueError, "header differs"):
                    self.checkpoint(first)
                self.assert_no_closed_batch_or_merge(first)
            with self.subTest(file=name, case="foreign ID"):
                self.populate(plan)
                row = dict.fromkeys(columns, 0)
                row.update(particle_id=first["count"] + 1, step_index=1, electrode_id=1)
                _write_wire(folder / name, columns, [[row[key] for key in columns]])
                with self.assertRaisesRegex(ValueError, "outside its frozen batch"):
                    self.checkpoint(first)
                self.assert_no_closed_batch_or_merge(first)


def _write_wire(path,header,rows):
    with path.open('w',newline='') as f:
        writer=csv.writer(f);writer.writerow(header);writer.writerows(rows)

class TypedBatchReuseTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);root=Path(tmp.name)
        self.old=root/'owner';self.current=root/'current';self.work=root/'private'
        self.work.mkdir()
        self.plan=dict(particle_count=2,batches=[dict(index=i,count=1,particle_id_min=i,particle_id_max=i,simion_particle_id_offset=i-1) for i in (1,2)])
        for p in (self.old,self.current):
            for d in ('inputs','logs','results'):(p/d).mkdir(parents=True)
            write(p/'inputs/resolved_model.json',dict(source=dict(particle_count=2),
                extraction_force_audit={},
                numerics=dict(seed=152,hs1_steps_per_mfp=10,collision_rng_policy='fixture'),
                baseline=dict(gas=dict(mass_amu=28.,temperature_k=300.,cross_section_m2=2.,mean_free_path_mm=1.))))
            write(p/'inputs/runtime_profiles.json',dict(schema_version=1,role='ion_processor_runtime_profiles',project_id='ion_processor',
                profiles=[dict(profile_id='native_functional')]))
            write(p/'inputs/batch_plan.json',self.plan)
            write(p/'run_config.json',{})
    def define_unit(self,run,i,*,bad_collision=None):
        batch=self.plan['batches'][i-1]
        folder=run/f'simion_batch_{i:04d}';folder.mkdir()
        write(folder/'batch_input.json',dict(batch=batch,source_global_ids=[i]))
        log=run/'logs'/f'flight_batch_{i:04d}.log'
        log.write_text('ION_PROCESSOR_END\nstatus,Fly completed. 1 splats, 0.1 seconds\n')
        native_root=self.work/run.name; native_root.mkdir(exist_ok=True)
        batch_dir=native_root/f'ip_batch_{i:04d}'
        cancelled=batch_dir/('attempt-'+'0'*32);cancelled.mkdir(parents=True)
        (cancelled/'samples.csv').write_text('invalid abandoned attempt')
        wire_dir=batch_dir/('attempt-'+f'{i:032x}');wire_dir.mkdir()
        from msplatform.io.ip_collision_observations import HS1_COLUMNS, RNG_COLUMNS

        _write_wire(wire_dir/'collision_rng_seeds.csv', RNG_COLUMNS, [(1,i,151+i+(bad_collision == "seed"))])
        phases = ("before_init",) if bad_collision == "phase" else ("before_init", "after_init")
        temperature = 301 if bad_collision == "gas" else 300
        _write_wire(wire_dir/'hs1_bound_parameters.csv', HS1_COLUMNS,
                    [(phase,28,temperature,0,2,1,10,153,0,0) for phase in phases])
        _write_wire(wire_dir/'events.csv',EVENTS,[(event,1,reason,i,1.,2.,3.,4.,5.,6.)
            for event,reason in (('source','none'),('terminal','detector'))])
        _write_wire(wire_dir/'samples.csv',c.COLUMNS,[(1,0.2*i,0,1.25,2,-0.0,1,2),(1,0.2*i,0,1.29,2,0,1,2)])
        for _,(stem,columns,integers) in TABLES.items():
            d={key:1 if key in integers else float(i) for key in columns}
            _write_wire(wire_dir/(stem+'.csv'),columns,[[d[key] for key in columns]])
        identity=dict(root_process_id=101+i,root_process_started_at_utc_ticks=222+i)
        fact=dict(batch=batch,process=dict(identity,exit_code=0,completed=True,pressure_terminated=False),
                  registered=identity)
        args=['--run',str(run),'--batch-plan',str(run/'inputs/batch_plan.json'),
              '--native-work',str(native_root),'--checkpoint-attempt',str(wire_dir),'--worker-fact']
        if i==1:
            counterfeit=dict(fact,batch=dict(batch,count=5))
            with self.assertRaisesRegex(ValueError,'frozen batch plan'):
                merging.main([*args,json.dumps(counterfeit)])
            bad=dict(fact,registered=dict(identity,root_process_id=999))
            with self.assertRaisesRegex(ValueError,'registered naturally stopped'):
                merging.main([*args,json.dumps(bad)])
            escaped=list(args);escaped[-2]=str(batch_dir)
            with self.assertRaisesRegex(ValueError,'registered private batch attempt'):
                merging.main([*escaped,json.dumps(fact)])
        output=StringIO()
        with redirect_stdout(output):
            merging.main([*args,json.dumps(fact)])
        return json.loads(output.getvalue())

    def test_bad_collision_observation_does_not_close_or_publish_worker(self):
        for index, (case, error) in enumerate((
            ("gas", "bindings differ"), ("phase", "HS1 observation receipt"), ("seed", "frozen cohort or seed")
        )):
            owner = self.current.parent / f"bad-collision-{index}"
            for child in ("inputs", "logs", "results"):
                (owner / child).mkdir(parents=True)
            for name in ("resolved_model.json", "batch_plan.json"):
                shutil.copyfile(self.current / "inputs" / name, owner / "inputs" / name)
            with self.subTest(case=case), self.assertRaisesRegex(ValueError, error):
                self.define_unit(owner, 2, bad_collision=case)
            self.assertFalse(list((self.work/owner.name).rglob("native_batch_completion_*.json")))
            self.assertFalse(list((self.work/owner.name).rglob("*.parquet")))

    def verify_force_result(self):
        actual = ip_continuation.current_ip_force_records(self.current)
        self.assertEqual(set(actual),{'steps','impulses'})
        for table,record in actual.items():
            self.assertEqual(pq.read_table(record['path']).column('particle_id').to_pylist(),[1,2])
        for glob in ('*extraction*.csv','*merged_worker*.zip'):
            self.assertEqual(list(self.current.rglob(glob)),[])
    def test_merge_reads_selected_events_without_second_table(self):
        for i in (1,2): self.define_unit(self.current,i)
        work=self.work/self.current.name
        result=merging.merge_batches(self.current,self.current/'inputs/batch_plan.json',native_work=work)
        self.assertEqual(result['schema_version'],2)
        from msplatform.io.ip_collision_observations import read_rng_observations

        canonical_rng = ip_continuation.current_ip_collision_rng_record(self.current)
        self.assertEqual(list(read_rng_observations(canonical_rng)),
                         [{"particle_id": i, "global_particle_id": i, "seed": 151+i} for i in (1, 2)])
        self.assertEqual([o["index"] for o in result["hs1_observations"]], [1, 2])
        self.assertFalse(list(self.current.rglob("collision_rng_seeds.csv")))
        self.assertFalse(list(self.current.rglob("hs1_bound_parameters.csv")))
        validation_receipt = json.loads((self.current/"results/batch_input_validation_receipt.json").read_bytes())
        self.assertNotIn("hs1_observations", validation_receipt)
        self.verify_force_result()
        selection=work/ip_continuation.IP_POPULATION_EVENT_INPUT
        self.assertTrue(selection.is_file())
        current=list(ip_continuation.open_ip_population_events(self.current,work))
        self.assertEqual([(row['particle_id'],row['event']) for row in current],
                         [(1,'source'),(1,'terminal'),(2,'source'),(2,'terminal')])
        self.assertEqual(list(self.current.rglob('events.csv')),[])
        self.assertEqual(list(self.current.rglob('*events*.parquet')),[])
        self.assertEqual(len([p for p in work.rglob('*.parquet') if 'events' in p.name]),2)
        doc=json.loads(selection.read_text())
        doc['batches'].append(doc['batches'][0]);write(selection,doc)
        with self.assertRaisesRegex(ValueError,'duplicated'):list(ip_continuation.open_ip_population_events(self.current,work))
        doc['batches'].pop();write(selection,doc)
        model=self.current/'inputs/resolved_model.json';model.write_bytes(model.read_bytes()+b' ')
        with self.assertRaisesRegex(AssertionError,'byte count changed'):list(ip_continuation.open_ip_population_events(self.current,work))
        other=self.current/'results'
        with self.assertRaisesRegex(ValueError,'separate private work'):list(ip_continuation.open_ip_population_events(self.current,other))


    def seal_parent(self, completed, *, run=None, prior_manifest=None):
        from msplatform.execution.terminal_publication import publish_terminal_state
        run = self.old if run is None else run
        inputs = {} if prior_manifest is None else {"partial_predecessor_manifest": file_record(prior_manifest)}
        for i in completed: self.define_unit(run,i)
        old_work=self.work/run.name
        write(run/'results/simion_execution_batch_plan.json',self.plan)
        write(run/ip_continuation.IP_FLIGHT_COMPLETION,dict(schema_version=1,role='ion_processor_flight_completion',
              native_completed=False,writers_stopped=True))
        merging.preserve_incomplete_sample_batches(run,old_work)
        shutil.rmtree(old_work)
        (run/'simion').mkdir()
        field_sample = run/'simion/native_field_samples.csv'
        field_sample.write_text('inert field sample, no native measurement\n', encoding='utf-8')
        model_path = run/'inputs/resolved_model.json'
        model = json.loads(model_path.read_bytes())
        model['native_field'] = {'directory': str(run/'simion')}
        write(model_path, model)
        selected=[]
        for i in completed:
            paths=[*sorted((run/f'simion_batch_{i:04d}').iterdir()),
                   run/'logs'/f'flight_batch_{i:04d}.log']
            paths.extend(run/'results'/f'native_batch_{kind}_{i:04d}.{suffix}'
                         for kind,suffix in (('samples','parquet'),('events','parquet'),('completion','json')))
            paths.extend(sorted((run/'results'/f'native_batch_force_{i:04d}').glob('*.parquet')))
            paths.extend(sorted((run/'results'/f'native_batch_collision_{i:04d}').glob('*.parquet')))
            selected.append([file_record(path) for path in paths])
        publish_terminal_state(run, {'status':'failed'}, dict(
            schema_version=2,role='simulation_run_manifest',status='failed',run_id=run.name,
            project='ion_processor', mode='native_electrode_functional',
            run_config=file_record(run/'run_config.json'),inputs=inputs,outputs=[
                file_record(field_sample), file_record(run/'results/simion_execution_batch_plan.json'),
                file_record(run/ip_continuation.IP_FLIGHT_COMPLETION), file_record(model_path),
                *[rec for batch in selected for rec in batch],
            ]))
        return selected

    def test_current_recovery_rejects_detached_population_even_when_manifest_binds_it(self):
        from msplatform.execution.terminal_publication import publish_terminal_state

        for owner in ("predecessor", "current"):
            with self.subTest(owner=owner):
                previous = self.old / owner
                current = self.current / owner
                for run in (previous, current):
                    (run / "inputs").mkdir(parents=True)
                previous_path = previous / "inputs/resolved_model.json"
                current_path = current / "inputs/resolved_model.json"
                override = {"injected_source": {"particle_ids": [1, 2]}}
                local = {"source": {"particle_count": 2}}
                write(previous_path, dict(local, **override) if owner == "predecessor" else local)
                write(current_path, dict(local, **override) if owner == "current" else local)
                injected = previous / "inputs/injected_states.csv"
                injected.write_text("unchanged archived population", encoding="utf-8")
                flight = previous / ip_continuation.IP_FLIGHT_COMPLETION
                flight.parent.mkdir()
                write(flight, dict(schema_version=1, role="ion_processor_flight_completion",
                                   native_completed=False, writers_stopped=True))
                run_config = previous / "run_config.json"
                write(run_config, {})
                publish_terminal_state(previous, {"status": "failed"}, dict(
                    schema_version=2, role="simulation_run_manifest", project="ion_processor",
                    mode="native_electrode_functional", status="failed", run_id=previous.name,
                    run_config=file_record(run_config), inputs={},
                    outputs=[file_record(path) for path in (previous_path, injected, flight)]))
                with self.assertRaisesRegex(ValueError, "independent local particle release"):
                    continuation_app.validate_continuation_science(current, previous)
                self.assertEqual(injected.read_text(encoding="utf-8"), "unchanged archived population")

    def test_retired_archive_owners_and_missing_frozen_reader_cannot_fallback(self):
        from msplatform.execution.inputs import enumerate_python_sources, freeze_python_package

        self.assertFalse(hasattr(merging, "archive_merged_worker_csv"))
        self.assertFalse(hasattr(ip_continuation, "verify_worker_csv_archive"))
        self.assertFalse(hasattr(batch_csv, "restore_worker_csv_archive"))
        self.assertFalse(hasattr(ip_frozen_runtime, "archive_merged_worker_csv_enabled"))
        repo = PROJECT.parents[3]
        code = self.current / "inputs/code"
        freeze_python_package(repo, code, relative_paths=enumerate_python_sources(repo,
            package_roots=("src/msplatform",), provider_root="src/msplatform", resource_suffixes=(".json",)))
        bootstrap = (
            "import sys,runpy,importlib.util;from pathlib import Path;root=Path(sys.argv[1]);"
            "sys.path[:0]=[str(root/'src'),str(root)];m=sys.argv[2];spec=importlib.util.find_spec(m);"
            "assert spec is None or Path(spec.origin).resolve()==(root/'src'/Path(*m.split('.'))).with_suffix('.py').resolve();"
            "sys.argv=[m,*sys.argv[3:]];runpy.run_module(m,run_name='__main__')")
        for module, missing_name in (
            ("msplatform.applications.ip_batch_continuation","msplatform.applications.ip_batch_continuation"),
            ("msplatform.applications.ip_batch_restore","msplatform.results.ip_continuation"),
        ):
            with self.subTest(module=module):
                relative = Path("src", *missing_name.split(".")).with_suffix(".py")
                entry = code / relative
                original = entry.read_bytes()
                entry.unlink()
                try:
                    denied = subprocess.run(
                        [sys.executable, "-I", "-B", "-c", bootstrap, str(code), module, "--run", str(self.current)],
                        cwd=self.current.parent, capture_output=True, text=True, encoding="utf-8", timeout=60,
                    )
                    self.assertNotEqual(denied.returncode, 0)
                    self.assertIn(missing_name.rsplit(".", 1)[-1], denied.stderr)
                    self.assertTrue((repo/relative).is_file())
                finally:
                    entry.write_bytes(original)

    def test_partial_reuse_plans_typed_worker_and_replays_missing_without_overwriting_parent(self):
        self.seal_parent((1,))
        parent_before = {path: path.read_bytes() for path in self.old.rglob('*') if path.is_file()}
        manifest = json.loads((self.old/'run_manifest.json').read_bytes())
        config = json.loads((self.current/'inputs/resolved_model.json').read_bytes())
        # Exercise planning after freeze/compatibility admission without asserting this
        # software fixture actually ran a solver or acquired a Windows writer lock.
        with patch.object(continuation_app, 'validate_continuation_science', return_value=(manifest, config)):
            plan = continuation_app.prepare_partial_batch_replay(self.current, self.old)
        self.assertEqual([unit['action'] for unit in plan['units']], ['reuse', 'replay'])
        mother = [dict(particle_id=1), dict(particle_id=2)]
        with patch.object(restore_app, 'frozen_release_states', return_value=mother):
            self.assertEqual(restore_app.restore_reusable_batches(self.current)['restored_batch_indices'], [1])
            self.assertEqual(restore_app.restore_reusable_batches(self.current)['restored_batch_indices'], [1])
            self.assertFalse(list(self.current.glob('simion_batch_*')))
            target = self.current/'inputs/partial_batch_replay/simion_whole_unit_replay_plan.json'
            selected = json.loads(target.read_bytes())
            selected['units'][0]['terminal_outputs'][0]['sha256'] = '0' * 64
            write(target, selected)
            with self.assertRaisesRegex(ValueError, 'does not select exact predecessor evidence'):
                restore_app.restore_reusable_batches(self.current)
            write(target, plan)
            record = self.old / "results/native_batch_collision_0001/collision_rng_seeds.parquet"
            original = record.read_bytes()
            record.write_bytes(bytes((original[0] ^ 1,)) + original[1:])
            try:
                with self.assertRaisesRegex((ValueError, AssertionError), "SHA256|SHA-256|digest"):
                    restore_app.restore_reusable_batches(self.current)
            finally:
                record.write_bytes(original)
        self.define_unit(self.current, 2)
        work = self.work/self.current.name
        merging.merge_batches(self.current,self.current/'inputs/batch_plan.json',native_work=work)
        result = list(ip_continuation.open_ip_population_events(self.current,work))
        self.assertEqual([(row['particle_id'],row['event']) for row in result],
                         [(1,'source'),(1,'terminal'),(2,'source'),(2,'terminal')])
        self.assertEqual(parent_before, {path: path.read_bytes() for path in self.old.rglob('*') if path.is_file()})
        self.assertFalse((self.current/'simion_batch_0001').exists())
        self.verify_force_result()

    def test_second_partial_parent_typed_files_stay_held_during_owner_guard(self):
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.skipTest("PowerShell 7 required")
        self.seal_parent((1,))
        self.seal_parent((2,), run=self.current, prior_manifest=self.old / "run_manifest.json")
        owners = ip_continuation.continuation_protection_paths(self.current)
        self.assertEqual(owners, [self.current.resolve(), self.old.resolve()])
        files = [run / "results" / f"native_batch_{name}_{index:04d}.{extension}"
                 for run, index in ((self.old, 1), (self.current, 2))
                 for name, extension in (("samples", "parquet"), ("events", "parquet"), ("completion", "json"))]
        before = {p: file_sha256(p) for p in files}
        runner = PROJECT.parents[3] / "src/msplatform/applications/resources/ion_processor_native_stage.ps1"
        probe = self.work / "typed_replay_guard.ps1"
        probe.write_text(r"""param($Runner,$Owners,$Files)
$ErrorActionPreference='Stop'
$ast=[Management.Automation.Language.Parser]::ParseFile($Runner,[ref]$null,[ref]$null)
$guard=$ast.Find({param($n)$n-is[Management.Automation.Language.FunctionDefinitionAst]-and
 $n.Name-eq'Protect-IonProcessorContinuationInputs'},$true)
. ([scriptblock]::Create($guard.Extent.Text))
$paths=Get-Content -Raw -LiteralPath $Files|ConvertFrom-Json
$context=@{streams=[Collections.Generic.List[object]]::new()}
try {
 foreach($owner in (Get-Content -Raw -LiteralPath $Owners|ConvertFrom-Json)){
  Protect-IonProcessorContinuationInputs -Predecessor $owner -Context $context
 }
 foreach($path in $paths){
  $stream=@($context.streams|Where-Object Name -eq $path)
  if($stream.Count-ne1-or-not$stream[0].CanRead-or$stream[0].CanWrite){throw 'typed source is not held read-only'}
  if($IsWindows){
   $denied=$false
   try{[IO.File]::OpenWrite($path).Dispose()}catch [IO.IOException]{$denied=$true}
   if(-not$denied){throw 'typed source is writable during continuation'}
  }
 }
} finally {
 foreach($stream in $context.streams){$stream.Dispose()}
}
foreach($path in $paths){[IO.File]::OpenWrite($path).Dispose()}
if($IsWindows){'WINDOWS_TYPED_WRITE_EXCLUSION=PASS'}
""", encoding="utf-8")
        owner_json, files_json = self.work / "owners.json", self.work / "files.json"
        write(owner_json, [str(p) for p in owners])
        write(files_json, [str(p.resolve()) for p in files])
        result = subprocess.run([pwsh, "-NoProfile", "-File", str(probe), str(runner), str(owner_json),
                                 str(files_json)], cwd=self.work, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, (result.stdout + result.stderr).decode("utf-8", "replace"))
        if os.name == "nt":
            self.assertIn(b"WINDOWS_TYPED_WRITE_EXCLUSION=PASS", result.stdout)
        self.assertEqual(before, {p: file_sha256(p) for p in files})

    def test_all_reuse_streams_exact_closed_parent_batches_without_copying(self):
        selected = self.seal_parent((1,2))
        replay=self.current/'inputs/partial_batch_replay'
        replay.mkdir()
        write(replay/'simion_whole_unit_replay_plan.json',dict(units=[
            dict(key=f'batch_{i:04d}',action='reuse',
                 terminal_outputs=[{key:rec[key] for key in ('path','sha256')} for rec in records])
            for i,records in enumerate(selected,1)
        ]))
        work=self.work/self.current.name;work.mkdir()
        merging.merge_batches(self.current,self.current/'inputs/batch_plan.json',native_work=work)
        self.verify_force_result()
        result=list(ip_continuation.open_ip_population_events(self.current,work))
        self.assertEqual([(row['particle_id'],row['event']) for row in result],
                         [(1,'source'),(1,'terminal'),(2,'source'),(2,'terminal')])
        self.assertEqual([p.name for p in work.iterdir()],[ip_continuation.IP_POPULATION_EVENT_INPUT])
        self.assertEqual(list(self.current.glob('simion_batch_*')),[])
        self.assertEqual(list(self.current.rglob('*events*.parquet')),[])


if __name__=="__main__":unittest.main()
