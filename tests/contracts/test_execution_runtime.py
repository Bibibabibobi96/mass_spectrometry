"""Execution configuration and installed scheduler contracts; no native tools."""
from pathlib import Path
from contextlib import closing, contextmanager
import os
import json
import sqlite3
import subprocess
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock

from msplatform.execution.context import ExecutionContext
from msplatform.execution.resources import resource_path
from msplatform.execution import host_resource_scheduler
from msplatform.execution.recovery import WholeUnitReplayUnit
from msplatform.execution.processes import run_observed_process, ProcessExecutionError
from msplatform.execution import recovery as batch_continuation


class RunSessionInputBindingTests(unittest.TestCase):
    @staticmethod
    def _session(root):
        from msplatform.execution.run_session import RunSession
        context = ExecutionContext(workspace=root, python_executable=Path(sys.executable),
            powershell_executable=root / "not-started-pwsh.exe", tools={},
            host_state_path=root / "unused-state.sqlite3", policy_path=root / "unused-policy.json")
        (root / "run_config.json").write_text(json.dumps(dict(inputs={}, parameters={"unchanged": 7})), encoding="utf-8")
        return RunSession(context=context, artifact_root=root, run_id="input-binding-only",
            project="fixture", mode="software", package=dict(run_dir=str(root), artifact_run_dir=str(root)),
            capacity_session={}, execution_request=root / "unused-request.json", result_path=root / "unused-result.json")

    @staticmethod
    def _record(root, name, content=b"source"):
        from msplatform.io.manifest_records import file_record
        path = root / name
        path.write_bytes(content)
        return file_record(path, "required_evidence")

    def test_stage_inventory_distinguishes_bound_inputs_and_writable_outputs(self):
        from msplatform.execution.stage_sources import declare_stage_inventory, declare_stage_payload

        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            run = base / "run"
            run.mkdir()
            (run / "logs").mkdir()
            session = self._session(run)
            source, second, result = (run / name for name in ("source.bin", "second.lua", "result.parquet"))
            external = base / "vendor.lua"
            manifest = run / "run_manifest.json"
            for path in (source, second, result, external, manifest):
                path.write_bytes(b"fixture")
            session.declare_file(result, "required_evidence")
            session.run_config.write_text(json.dumps({"inputs": {
                "direct": source.name, "records": [{"path": second.name}], "external": str(external),
            }}), encoding="utf-8")
            self.assertEqual(set(declare_stage_inventory(session)), {source, second, result, run / "logs/file_roles.json"})
            self.assertEqual(set(declare_stage_payload(session)), {result, run / "logs/file_roles.json"})
            self.assertNotIn(str(external), session.file_roles)
            self.assertEqual(set(declare_stage_payload(session, declare_path_inputs=True)),
                             {result, run / "logs/file_roles.json"})
            self.assertIn(str(external), session.file_roles)
            self.assertEqual(session.file_roles[str(result)], "required_evidence")
            self.assertNotIn(str(manifest), session.file_roles)

    @unittest.skipUnless(os.name == "nt", "Windows immutable handles required")
    def test_immutable_records_reuse_live_identity_and_release_on_close_or_failure(self):
        from msplatform.execution import run_session
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = self._session(root)
            session.capacity_session = {"status": "active", "lease_id": "lease-fixture", "owner": "run-artifact-workflow:fixture:input-binding-only"}
            first = self._record(root, "first.bin", b"first")
            second = self._record(root, "second.bin", b"second")
            with patch.object(run_session, "guarded_file_identity", wraps=run_session.guarded_file_identity) as guard:
                initial = session._immutable_input_credential("first-operation", [first])
                repeated = session._immutable_input_credential("second-operation", [first])
            self.assertEqual(guard.call_count, 1)
            self.assertEqual(initial, {})
            self.assertEqual(repeated, {})
            with self.assertRaisesRegex(ValueError, "identity"):
                session._immutable_input_credential("wrong-identity", [dict(first, sha256="0" * 64)])
            session.close_immutable_inputs()
            Path(first["path"]).write_bytes(b"released")

            Path(first["path"]).write_bytes(b"first")
            session.capacity_session["status"] = "active"
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                session._immutable_input_credential("partial-failure", [first, dict(second, sha256="0" * 64)])
            session.close_immutable_inputs()
            Path(first["path"]).write_bytes(b"partial failure released")
            session.capacity_session["status"] = "released"
            with self.assertRaisesRegex(ValueError, "not active"):
                session._immutable_input_credential("inactive-lease", [first])

    @unittest.skipUnless(os.name == "nt", "Windows immutable handles required")
    def test_large_immutable_records_use_unbuffered_identity_only_once(self):
        from msplatform.io import file_identity
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = self._session(root)
            session.capacity_session = {"status": "active", "lease_id": "lease-fixture", "owner": "run-artifact-workflow:fixture:input-binding-only"}
            record = self._record(root, "large.bin", b"x" * (8 * 1024 * 1024))
            with (patch.object(file_identity, "file_sha256_unbuffered",
                               wraps=file_identity.file_sha256_unbuffered) as unbuffered,
                  patch.object(file_identity, "file_sha256", wraps=file_identity.file_sha256) as buffered):
                with self.assertRaisesRegex(ValueError, "byte count"):
                    session._immutable_input_credential("wrong-length", [dict(record, bytes=record["bytes"] + 1)])
                self.assertEqual(unbuffered.call_count, 0)
                session._immutable_input_credential("first-operation", [record])
                session._immutable_input_credential("second-operation", [record])
                with self.assertRaisesRegex(ValueError, "identity"):
                    session._immutable_input_credential("wrong-identity", [dict(record, sha256="0" * 64)])
            self.assertEqual(unbuffered.call_count, 1)
            buffered.assert_not_called()
            path = Path(record["path"])
            with self.assertRaises(OSError):
                path.unlink()
            session.close_immutable_inputs()
            path.unlink()

    @unittest.skipUnless(os.name == "nt", "Windows immutable handles required")
    def test_run_owned_guard_release_retains_external_source_until_final_close(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory);run_root = root/"run";run_root.mkdir()
            session = self._session(run_root)
            session.capacity_session = {"status": "active", "lease_id": "lease-fixture",
                                        "owner": "run-artifact-workflow:fixture:input-binding-only"}
            owned = self._record(run_root, "owned.bin")
            external = self._record(root, "external.bin")
            session._immutable_input_credential("operation", [owned, external])
            session.close_immutable_inputs(run_owned_only=True)
            Path(owned["path"]).unlink()
            with self.assertRaises(PermissionError):Path(external["path"]).unlink()
            session.close_immutable_inputs()
            Path(external["path"]).unlink()

    @unittest.skipUnless(os.name == "nt", "Windows immutable handles required")
    def test_stopped_payload_guard_release_allows_rename_and_keeps_external_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            run = root / "run"
            run.mkdir()
            payload = root / "payload"
            payload.mkdir()
            generation = root / "generation"
            session = self._session(run)
            session.capacity_session = {"status": "active"}
            member = self._record(payload, "field.pa")
            external = self._record(root, "source.pa")
            member_path = Path(member["path"])
            session._immutable_input_credential("verify", [member, external])
            try:
                with self.assertRaises(PermissionError):
                    payload.replace(generation)
                session._active.add("verify")
                with self.assertRaisesRegex(ValueError, "stopped"):
                    session.close_immutable_inputs(paths=[member_path])
                session._active.remove("verify")
                with self.assertRaisesRegex(ValueError, "held paths"):
                    session.close_immutable_inputs(paths=[member_path, root / "not-held.pa"])
                with self.assertRaises(PermissionError):
                    payload.replace(generation)
                session.close_immutable_inputs(paths=[member_path])
                payload.replace(generation)
                self.assertTrue((generation / member_path.name).is_file())
                with self.assertRaises(PermissionError):
                    Path(external["path"]).unlink()
            finally:
                session.close_immutable_inputs()

    def test_native_exchange_work_stays_outside_publication_and_keeps_source_guard(self):
        from contextlib import ExitStack
        from types import SimpleNamespace
        from msplatform.execution.owner import store_growth_accountant

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            run = root / "assets" / "native_stage" / "run"
            run.mkdir(parents=True)
            session = self._session(run)
            private = root / "work" / "private"
            allocations, discarded, remaining, closed = [], [], [], []
            def new_work():
                allocations.append(private)
                private.mkdir(parents=True)
                return private
            def discard_work(path):
                discarded.append(path)
                shutil.rmtree(path)
            store = SimpleNamespace(root=root, new_work=new_work, discard_work=discard_work,
                                    reservation_written=lambda _id, count: remaining.append(count))
            with self.assertRaisesRegex(ValueError, "same managed Store"):
                session.native_work_directory()
            session._native_work_store = store
            session._store_managed = True
            session.artifact_root = root
            session.capacity_session = {"status": "active"}
            session._store_stage_directory = run
            session._store_account = store_growth_accountant(store, "fixture", 100, run)
            self.assertEqual(session.native_work_directory(), session.native_work_directory())
            self.assertEqual(allocations, [private])
            wire = self._record(private, "wire.csv", b"private")
            self.assertFalse(Path(wire["path"]).is_relative_to(run))
            with self.assertRaisesRegex(ValueError, "published run input"):
                session.add_input("invalid", wire)
            source = self._record(run, "retained.pa0")
            for path in (wire["path"], source["path"]):
                stack = ExitStack()
                stack.callback(closed.append, path)
                session._immutable_guard_stacks[path] = stack
            session._account_store_growth(None)
            session._account_store_growth(None)
            self.assertEqual(remaining[-1], 100 - wire["bytes"] - source["bytes"])
            session._active.add("native-writer")
            with self.assertRaisesRegex(ValueError, "unconfirmed"):
                session.discard_native_work()
            self.assertTrue(private.is_dir())
            self.assertEqual(closed, [])
            session._active.clear()
            session.mark_native_work_writer_uncertain(True)
            self.assertFalse(session.writers_stopped)
            with self.assertRaisesRegex(ValueError, "unconfirmed"):
                session.discard_native_work()
            self.assertTrue(private.is_dir())
            session.mark_native_work_writer_uncertain(False)
            self.assertTrue(session.writers_stopped)
            session.discard_native_work()
            session.discard_native_work()
            self.assertEqual(discarded, [private])
            self.assertEqual(closed, [wire["path"]])
            self.assertTrue(Path(source["path"]).is_file())
            with self.assertRaisesRegex(ValueError, "retired"):
                session.native_work_directory()
            session.close_immutable_inputs()
            self.assertEqual(closed, [wire["path"], source["path"]])

    @contextmanager
    def _private_meter_session(self, root, *, budget=8 * 1024**2):
        from msplatform.execution.native_artifact_controls import protect_native_controls
        from msplatform.execution.owner import store_growth_accountant
        from msplatform.storage import ArtifactStore

        store = ArtifactStore(root / "store")
        run = store.root / "fixture-stage" / "run"
        (run / "logs").mkdir(parents=True)
        session = self._session(run)
        session.artifact_root = store.root
        session._native_work_store = store
        session._store_managed = True
        session._store_stage_directory = run
        session.expected_operation_ids = ("plain", "scratch")
        asset_source = store.new_work()
        (asset_source / "fixture.txt").write_text("held", encoding="utf-8")
        asset = store.put_asset("fixture", "private-meter", asset_source)
        parent, parent_work = store.begin_run()
        with patch.dict(os.environ, {"MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN": ""}), store.run_writer(parent):
            store.mark_running(parent)
            with store.reserve(budget) as reservation, store.claim_token(asset) as (claim, _):
                session.capacity_session = {"status": "active", "lease_id": reservation}
                session._store_account = store_growth_accountant(store, reservation, budget, run)
                with protect_native_controls(store, run_id=parent, claim_ids=(claim,),
                        reservation_ids=(reservation,), work_directory=parent_work):
                    yield session, session.native_work_directory()

    @staticmethod
    def _private_meter_options():
        return dict(executable=Path(sys.executable), arguments=["-V"], role="GATE", stage="private_meter",
            limits=dict(wall_clock_seconds=120, process_tree_working_set_bytes=512*1024**2,
                minimum_system_available_memory_bytes=1, transient_run_directory_bytes=8*1024**2))

    def test_single_process_private_work_rejects_missing_foreign_or_overlapping_owner_before_launch(self):
        from msplatform.storage import ArtifactStore

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            options = self._private_meter_options()
            no_store = self._session(root)
            no_store.expected_operation_ids = ("scratch",)
            with patch("msplatform.execution.processes._invoke_process_owner") as owner:
                with self.assertRaisesRegex(ValueError, "boolean"):
                    no_store.run_process("scratch", run_in_native_work=1, **options)
                with self.assertRaisesRegex(ValueError, "active Store reservation"):
                    no_store.run_process("scratch", run_in_native_work=True, **options)
                with self._private_meter_session(root) as (session, scratch):
                    with self.assertRaisesRegex(ValueError, "single-process limits"):
                        session.run_process("scratch", run_in_native_work=True, **dict(options, limits=None))
                    with patch.object(session, "_native_work_path", ArtifactStore(root / "other-store").new_work()):
                        with self.assertRaisesRegex(ValueError, "immediate private work"):
                            session.run_process("scratch", run_in_native_work=True, **options)
                    overlap = scratch / "run"
                    overlap.mkdir()
                    with patch.dict(session.package, {"artifact_run_dir": str(overlap)}):
                        with self.assertRaisesRegex(ValueError, "disjoint"):
                            session.run_process("scratch", run_in_native_work=True, **options)
                    session.mark_native_work_writer_uncertain(True)
                    with self.assertRaisesRegex(ValueError, "single known writer"):
                        session.run_process("scratch", run_in_native_work=True, **options)
                    self.assertFalse(session._attempted)
                owner.assert_not_called()

    def test_single_process_private_work_changes_only_opt_in_owner_request_and_keeps_canonical_logs(self):
        with tempfile.TemporaryDirectory() as directory:
            with self._private_meter_session(Path(directory).resolve()) as (session, scratch):
                receipt = dict(observation=dict(exit_code=0, root_process_id=12, root_process_started_at_utc_ticks=1234))
                with patch("msplatform.execution.processes._invoke_process_owner", return_value=receipt) as owner:
                    session.run_process("plain", **self._private_meter_options())
                    plain_request = owner.call_args.args[1]
                    session.run_process("scratch", run_in_native_work=True, window_style="Normal",
                                        **self._private_meter_options())
                    scratch_request = owner.call_args.args[1]
                self.assertNotIn("run_in_native_work", plain_request)
                self.assertEqual(plain_request["working_directory"], str(session.run_dir))
                self.assertIs(scratch_request["run_in_native_work"], True)
                self.assertEqual(scratch_request["working_directory"], str(scratch))
                self.assertEqual(scratch_request["window_style"], "Normal")
                self.assertEqual(scratch_request["run_directory"], str(session.artifact_run_dir))
                for key in ("stdout_path", "stderr_path", "usage_path"):
                    self.assertEqual(Path(scratch_request[key]).parent, session.log_dir)
                self.assertTrue(session.writers_stopped)

    @unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "Windows PowerShell execution required")
    def test_single_process_private_work_normal_owner_measures_real_separate_trees(self):
        with tempfile.TemporaryDirectory() as directory:
            with self._private_meter_session(Path(directory).resolve()) as (session, scratch):
                session.context = ExecutionContext(workspace=session.artifact_root,
                    python_executable=Path(sys.executable), powershell_executable=Path(shutil.which("pwsh")),
                    tools={}, host_state_path=session.artifact_root / "private-host.sqlite",
                    policy_path=resource_path("host_resource_policy.json"))
                (session.artifact_run_dir / "run-marker.bin").write_bytes(b"r" * 256 * 1024)
                program = ("from pathlib import Path; import time; "
                           "Path('relative.trj').write_bytes(b't' * 1024**2); print(Path.cwd()); time.sleep(1)")
                options = dict(self._private_meter_options(), arguments=["-c", program])
                receipt = session.run_process("scratch", run_in_native_work=True, window_style="Normal", **options)
                self.assertEqual(receipt["observation"]["exit_code"], 0)
                self.assertEqual((scratch / "relative.trj").stat().st_size, 1024**2)
                self.assertFalse((session.artifact_run_dir / "relative.trj").exists())
                usage_path = session.log_dir / "operation_0002.usage.json"
                usage = json.loads(usage_path.read_text(encoding="utf-8-sig"))
                self.assertEqual(usage["peak_run_directory_measurement_scope"], "run_directory_and_tracked_scratch")
                self.assertGreaterEqual(usage["peak_run_directory_bytes"], 1280 * 1024)
                self.assertIsNone(usage["final_retained_bytes"])
                self.assertTrue(session.writers_stopped)
                retained = sum(path.stat().st_size for path in session.artifact_run_dir.rglob("*") if path.is_file())
                completed = subprocess.run(
                    [str(session.context.powershell_executable), "-NoProfile", "-NonInteractive", "-Command",
                     ". $env:MS_TEST_METER_SUPPORT; "
                     "$null = Complete-ResourceUsage -RunDir $env:MS_TEST_METER_RUN -UsagePath $env:MS_TEST_METER_USAGE"],
                    cwd=session.artifact_run_dir, timeout=30, check=False, capture_output=True, text=True,
                    env={**os.environ, "MS_TEST_METER_SUPPORT": str(resource_path("resource_process_support.ps1")),
                         "MS_TEST_METER_RUN": str(session.artifact_run_dir), "MS_TEST_METER_USAGE": str(usage_path)},
                )
                self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
                closed_usage = json.loads(usage_path.read_text(encoding="utf-8-sig"))
                self.assertEqual(closed_usage["final_retained_bytes"], retained)
                self.assertLess(retained, 1024**2)
                self.assertEqual(closed_usage["peak_run_directory_bytes"], usage["peak_run_directory_bytes"])
                self.assertEqual((scratch / "relative.trj").stat().st_size, 1024**2)

    def test_bulk_input_binding_commits_once_and_single_calls_keep_record_durability(self):
        from msplatform.execution import run_session
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            records = [(f"source{index}", self._record(root, f"source{index}.txt")) for index in range(4)]
            session = self._session(root)
            with patch.object(run_session, "write_json_atomic", wraps=run_session.write_json_atomic) as writer,\
                 patch.object(run_session, "verify_record", wraps=run_session.verify_record) as verifier:
                session.add_inputs(iter(records))
            self.assertEqual(writer.call_count, 1)
            self.assertEqual([call.args[0] for call in verifier.call_args_list], [name for name, _ in records])
            bulk = session.run_config.read_bytes()
            roles = dict(session.file_roles)
            session = self._session(root)
            with patch.object(run_session, "write_json_atomic", wraps=run_session.write_json_atomic) as writer:
                for index, (name, record) in enumerate(records):
                    session.add_input(name, record)
                    self.assertEqual(len(json.loads(session.run_config.read_text())["inputs"]), index + 1)
            self.assertEqual(writer.call_count, len(records))
            self.assertEqual(session.run_config.read_bytes(), bulk)
            self.assertEqual(session.file_roles, roles)
            self.assertEqual(json.loads(bulk)["parameters"], {"unchanged": 7})

    def test_input_validation_failure_preserves_only_verified_prefix_in_original_order(self):
        from msplatform.execution import run_session
        for failure in ("missing", "tampered", "role", "duplicate", "reserved"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                session = self._session(root)
                first = self._record(root, "first.txt")
                bad = self._record(root, "bad.txt")
                future = self._record(root, "future.txt")
                name = "bad"
                if failure == "missing":Path(bad["path"]).unlink()
                if failure == "tampered":Path(bad["path"]).write_bytes(b"SOurce")
                if failure == "role":bad["retention_role"] = "invalid"
                if failure == "duplicate":name = "first"
                if failure == "reserved":name = "execution_request"
                visited = []
                def records():
                    for key, record in (("first", first), (name, bad), ("future", future)):
                        visited.append(key)
                        yield key, record
                expected = AssertionError if failure in ("missing", "tampered") else ValueError
                with patch.object(run_session, "write_json_atomic", wraps=run_session.write_json_atomic) as writer:
                    with self.assertRaises(expected):session.add_inputs(records())
                self.assertEqual(writer.call_count, 1)
                self.assertEqual(visited, ["first", name])
                self.assertEqual(json.loads(session.run_config.read_text())["inputs"], {"first": first["path"]})
                self.assertNotIn(future["path"], session.file_roles)

    def test_lazy_iterator_stat_failure_and_secondary_prefix_save_keep_original_exception(self):
        from msplatform.execution import run_session
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = self._session(root)
            first = self._record(root, "first.txt")
            future = root / "future.txt"
            def records():
                yield "first", first
                (root / "missing-stat.txt").stat()
                session.declare_file(future, "required_evidence")
                yield "future", {}
            with self.assertRaises(FileNotFoundError):session.add_inputs(records())
            self.assertEqual(json.loads(session.run_config.read_text())["inputs"], {"first": first["path"]})
            self.assertNotIn(str(future), session.file_roles)
            session = self._session(root)
            original = RuntimeError("ORIGINAL_ITERATOR_FAILURE")
            def broken():
                yield "first", first
                raise original
            before = session.run_config.read_bytes()
            with patch.object(run_session, "write_json_atomic", side_effect=OSError("PREFIX_SAVE_SECONDARY")) as writer:
                with self.assertRaises(RuntimeError) as caught:session.add_inputs(broken())
            self.assertIs(caught.exception, original)
            self.assertEqual(writer.call_count, 1)
            self.assertTrue(any("PREFIX_SAVE_SECONDARY" in note for note in original.__notes__))
            self.assertEqual(session.run_config.read_bytes(), before)

    def test_empty_first_failure_and_final_commit_failure_do_not_add_retries(self):
        from msplatform.execution import run_session
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = self._session(root)
            record = self._record(root, "source.txt")
            before = session.run_config.read_bytes()
            with patch.object(run_session, "write_json_atomic", wraps=run_session.write_json_atomic) as writer:
                session.add_inputs(iter(()))
                with self.assertRaisesRegex(ValueError, "missing or reserved"):
                    session.add_inputs((("", record),))
            writer.assert_not_called()
            self.assertEqual(session.run_config.read_bytes(), before)
            self.assertEqual(session.file_roles, {})
            original = OSError("COMMIT_FAILURE")
            with patch.object(run_session, "write_json_atomic", side_effect=original) as writer:
                with self.assertRaises(OSError) as caught:session.add_inputs((("source", record),))
            self.assertIs(caught.exception, original)
            self.assertEqual(writer.call_count, 1)
            self.assertEqual(session.run_config.read_bytes(), before)
            self.assertEqual(session.file_roles, {record["path"]: "required_evidence"})

    def test_reentrant_input_binding_is_rejected_before_inner_records_are_consumed(self):
        from msplatform.execution import run_session
        for nested_api in ("single", "batch"):
            with self.subTest(nested_api=nested_api), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                session = self._session(root)
                first = self._record(root, "first.txt")
                nested = self._record(root, "nested.txt")
                last = self._record(root, "last.txt")
                visited = []

                def inner():
                    visited.append("inner-consumed")
                    yield "nested", nested

                def records():
                    # The two real package generators declare inside iteration.
                    session.declare_file(first["path"], "required_evidence")
                    yield "first", first
                    visited.append("nested-attempted")
                    if nested_api == "single":
                        session.add_input("nested", nested)
                    else:
                        session.add_inputs(inner())
                    visited.append("last-consumed")
                    yield "last", last

                with patch.object(run_session, "verify_record", wraps=run_session.verify_record) as verifier,\
                     patch.object(run_session, "write_json_atomic", wraps=run_session.write_json_atomic) as writer:
                    with self.assertRaisesRegex(RuntimeError, "cannot be nested"):
                        session.add_inputs(records())
                self.assertEqual(visited, ["nested-attempted"])
                self.assertEqual([call.args[0] for call in verifier.call_args_list], ["first"])
                self.assertEqual(writer.call_count, 1)
                self.assertEqual(json.loads(session.run_config.read_text())["inputs"], {"first": first["path"]})
                self.assertEqual(session.file_roles, {first["path"]: "required_evidence"})
                # The failed outer binding released its guard; no inner success
                # is claimed, and a later ordinary binding retains that prefix.
                session.add_input("last", last)
                self.assertEqual(json.loads(session.run_config.read_text())["inputs"],
                                 {"first": first["path"], "last": last["path"]})

    def test_input_binding_guard_resets_after_empty_and_write_failure_boundaries(self):
        from msplatform.execution import run_session
        for boundary in ("empty", "first-invalid", "prefix-save", "final-save"):
            with self.subTest(boundary=boundary), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                session = self._session(root)
                first = self._record(root, "first.txt")
                last = self._record(root, "last.txt")
                if boundary == "empty":
                    session.add_inputs(iter(()))
                elif boundary == "first-invalid":
                    with self.assertRaises(ValueError):
                        session.add_input("", first)
                elif boundary == "prefix-save":
                    original = RuntimeError("ORIGINAL_ITERATOR_FAILURE")

                    def records():
                        yield "first", first
                        raise original

                    with patch.object(run_session, "write_json_atomic", side_effect=OSError("PREFIX_SAVE_SECONDARY")):
                        with self.assertRaises(RuntimeError) as caught:
                            session.add_inputs(records())
                    self.assertIs(caught.exception, original)
                    self.assertTrue(any("PREFIX_SAVE_SECONDARY" in note for note in original.__notes__))
                else:
                    original = OSError("FINAL_SAVE_FAILURE")
                    with patch.object(run_session, "write_json_atomic", side_effect=original):
                        with self.assertRaises(OSError) as caught:
                            session.add_input("first", first)
                    self.assertIs(caught.exception, original)
                session.add_input("last", last)
                self.assertEqual(json.loads(session.run_config.read_text())["inputs"], {"last": last["path"]})


class ExecutionRuntimeTests(unittest.TestCase):
    def test_primary_admission_and_native_failure_survive_release_and_close_secondary(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = Path(os.environ.get('MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH', str(root/'state')))
            context = ExecutionContext(workspace=root, python_executable=Path(sys.executable),
                powershell_executable=root/'not-started-pwsh.exe', tools={}, host_state_path=state,
                policy_path=root/'not-read-policy.json')
            observation = dict(exit_code=7, root_process_id=123, root_process_started_at_utc_ticks=456)
            cases = [
                (dict(observation=None, error=dict(type='ValueError', message='ORIGINAL_ADMISSION_FAILURE',
                    data={'observed_process_exit_confirmed': False}), host_release=None), 'ORIGINAL_ADMISSION_FAILURE', False),
                (dict(observation=observation, error=None, host_release=dict(inherited=False, token='owner',
                    result=dict(status='acquired', token='owner'), error='release-secondary')), 'Observed process failed with exit 7', True),
            ]
            for receipt, expected, exited in cases:
                with self.subTest(primary=expected):
                    child = Mock(returncode=1)
                    child.communicate.return_value = (
                        ('EXECUTION_PROCESS_RESULT='+json.dumps(receipt)).encode('utf-8'), b'raw-owner-stderr')
                    child.stdout.close.side_effect = OSError('CLOSE_SECONDARY')
                    with patch('msplatform.execution.processes.subprocess.Popen', return_value=child):
                        with self.assertRaises(ProcessExecutionError) as caught:
                            run_observed_process(context, executable=root/'not-started-tool', arguments=['-V'],
                                working_directory=root, run_directory=root, stdout_path=root/'out', stderr_path=root/'err',
                                usage_path=root/'usage', role='GATE', stage='fixture', run_id='not-started', limits=None)
                    self.assertEqual(str(caught.exception), expected)
                    self.assertEqual(caught.exception.observed_process_exit_confirmed, exited)
                    self.assertTrue(any('host release secondary' in note for note in caught.exception.__notes__))
                    self.assertTrue(any('CLOSE_SECONDARY' in note for note in caught.exception.__notes__))
                    child.kill.assert_not_called()

    def test_context_is_explicit_immutable_configuration_without_directory_creation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            tools = {"simion": root / "unprobed-simion.exe"}
            context = ExecutionContext(workspace=root / "not-created",
                python_executable=root / "unprobed-python.exe",
                powershell_executable=root / "unprobed-pwsh.exe", tools=tools,
                host_state_path=root / "shared-state.sqlite3", policy_path=root / "explicit-policy.json")
            tools["simion"] = root / "changed.exe"
            self.assertEqual(context.tools["simion"], root / "unprobed-simion.exe")
            self.assertFalse(context.workspace.exists())
            self.assertFalse(context.host_state_path.exists())
            with self.assertRaises(TypeError):
                context.tools["simion"] = root / "mutated.exe"
            with self.assertRaisesRegex(ValueError, "workspace must be absolute"):
                ExecutionContext(workspace=Path("relative"),
                    python_executable=context.python_executable,
                    powershell_executable=context.powershell_executable, tools={},
                    host_state_path=context.host_state_path, policy_path=context.policy_path)

    def test_inherited_token_has_one_explicit_state_owner_and_required_boundary(self):
        from msplatform.execution.processes import inherited_host_token
        context = Mock(host_state_path=Path.cwd() / "explicit-state.sqlite3")
        with patch.dict(os.environ, {"MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN": "",
                                   "MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH": ""}):
            self.assertFalse(inherited_host_token(context))
            with self.assertRaisesRegex(ValueError, "actual inherited host lease"):
                inherited_host_token(context, required=True)
        for state in ("", str(Path.cwd() / "different-state.sqlite3")):
            with self.subTest(state=state), patch.dict(os.environ, {
                "MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN": "actual-owner-token",
                "MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH": state}):
                with self.assertRaisesRegex(ValueError, "inherited lease owner"):
                    inherited_host_token(context, required=True)
        with patch.dict(os.environ, {"MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN": "actual-owner-token",
                                   "MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH": str(context.host_state_path)}):
            self.assertEqual(inherited_host_token(context, required=True), "actual-owner-token")

    def test_host_admission_diagnostics_are_checked(self):
        from msplatform.execution.process_transport import _host_release
        release = dict(inherited=True, token='owner', result=None, error=None,
                       admission_wait_seconds=1.25, initial_wait_reason='heavy_stage_active')
        self.assertEqual(_host_release({'host_release': release}), release)
        for field, value in (('admission_wait_seconds', -1), ('admission_wait_seconds', float('nan')),
                             ('admission_wait_seconds', True), ('initial_wait_reason', None)):
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                _host_release({'host_release': {**release, field: value}})

    def test_raw_byte_locks_preserve_os_errors(self):
        from msplatform.execution import file_lock
        handle = Mock()
        for platform, module_name, error_type in (("nt", "msvcrt", OSError), ("posix", "fcntl", BlockingIOError)):
            module = Mock(LK_NBLCK=1, LK_UNLCK=2, LOCK_EX=1, LOCK_NB=2, LOCK_UN=4)
            error = error_type("original OS lock failure")
            module.locking.side_effect = error
            module.flock.side_effect = error
            with self.subTest(platform=platform), patch.object(file_lock.os, "name", platform), patch.dict(sys.modules, {module_name: module}):
                for function in (file_lock.acquire_exclusive_byte_lock, file_lock.release_exclusive_byte_lock):
                    with self.assertRaises(error_type) as caught:
                        function(handle)
                    self.assertIs(caught.exception, error)

    def test_installed_host_requires_policy_before_any_state_write(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "not-created.sqlite3"
            with self.assertRaisesRegex(ValueError, "explicit policy"):
                host_resource_scheduler.transact(path, {}, {})
            self.assertFalse(path.exists())

    def test_legacy_whole_unit_symbol_has_one_installed_owner(self):
        self.assertIs(batch_continuation.WholeUnitReplayUnit, WholeUnitReplayUnit)
        self.assertEqual(WholeUnitReplayUnit.__module__, "msplatform.execution.recovery")


@unittest.skipUnless(os.name == 'nt' and shutil.which('pwsh'), 'Windows PowerShell execution required')
class ObservedExecutionTests(unittest.TestCase):
    def test_shared_terminal_guard_interoperates_with_legacy_reader_and_excludes_publisher(self):
        from msplatform.execution.file_lock import shared_process_file_lock, process_file_lock
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            lock = root / ".run_terminal_publication.lock"
            repository = Path(__file__).resolve().parents[2]
            with self.assertRaises(FileNotFoundError):
                with shared_process_file_lock(lock, timeout_seconds=0, create=False):
                    self.fail("A reader created a missing terminal lock")
            self.assertFalse(lock.exists())
            with shared_process_file_lock(lock, timeout_seconds=0):
                with shared_process_file_lock(lock, timeout_seconds=0, create=False):
                    with self.assertRaises(TimeoutError):
                        with process_file_lock(lock, timeout_seconds=0):
                            self.fail("Publisher entered a live shared terminal guard")
                script = ". '" + str(repository / "src/msplatform/execution/resources/run_artifact_support.ps1").replace("'", "''") + "'; "
                script += "$g=Enter-RunTerminalConsumptionGuard -RunDirectory '" + str(root).replace("'", "''") + "' -TimeoutSeconds 1;try{'SHARED_READER_OK'}finally{$g.Dispose()}"
                result = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-NonInteractive", "-Command", script],
                    cwd=root, capture_output=True, encoding="utf-8", timeout=15)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("SHARED_READER_OK", result.stdout)
                self.assertEqual(lock.stat().st_size, 0)
            with process_file_lock(lock, timeout_seconds=0):
                self.assertEqual(lock.stat().st_size, 1)

    def test_frozen_host_adapter_dot_sources_without_python_or_virtualenv(self):
        with tempfile.TemporaryDirectory(prefix='frozen host source ') as directory:
            root = Path(directory)
            bridge = root/'common/host_execution_lease.ps1'
            bridge.parent.mkdir()
            shutil.copyfile(resource_path('host_execution_lease.ps1'), bridge)
            canonical = root/'src/msplatform/execution/resources/host_execution_lease.ps1'
            canonical.parent.mkdir(parents=True)
            shutil.copyfile(resource_path('host_execution_lease.ps1'), canonical)
            environment = dict(os.environ, SIMULATION_PYTHON_EXE=sys.executable)
            command = ("$context=@{workspace='"+str(root)+"';python_executable='"+sys.executable+
                "';host_state_path='"+str(root/'host.sqlite3')+"';policy_path='"+str(resource_path('host_resource_policy.json'))+
                "'}; . '"+str(bridge).replace("'", "''")+"' -HostContext $context; Get-Command Enter-HostExecutionLease | Select-Object -ExpandProperty Name")
            result = subprocess.run([shutil.which('pwsh'), '-NoProfile', '-NonInteractive', '-Command', command],
                cwd=root, env=environment, capture_output=True, encoding='utf-8', errors='replace', timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
            self.assertIn('Enter-HostExecutionLease', result.stdout)
            self.assertFalse((root/'.venv').exists())
            missing_command = ". '"+str(bridge).replace("'", "''")+"'"
            missing = subprocess.run([shutil.which('pwsh'), '-NoProfile', '-NonInteractive', '-Command', missing_command],
                cwd=root, env=environment, capture_output=True, encoding='utf-8', errors='replace', timeout=15)
            self.assertNotEqual(missing.returncode, 0)
            self.assertIn('HostContext', missing.stderr)

    def test_legacy_dynamic_private_state_never_touches_context_default_database(self):
        with tempfile.TemporaryDirectory(prefix='execution-state-isolation-') as directory:
            root = Path(directory)
            outer, private = root/'context-default.sqlite3', root/'private.sqlite3'
            with closing(sqlite3.connect(outer)) as db, db:
                db.execute('CREATE TABLE sentinel (value TEXT)')
                db.execute('INSERT INTO sentinel VALUES (?)', ('must-remain-byte-identical',))
            before = outer.read_bytes()
            repository = Path(__file__).resolve().parents[2]
            quote = lambda value: "'"+str(value).replace("'", "''")+"'"
            script = f"""
$ErrorActionPreference='Stop'
$context=@{{workspace={quote(root)};python_executable={quote(sys.executable)};host_state_path={quote(outer)};policy_path={quote(resource_path('host_resource_policy.json'))}}}
. {quote(resource_path('host_execution_lease.ps1'))} -HostContext $context
$env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH={quote(private)}
function Get-HostResourceSnapshot {{
 return @{{complete=$true;logical_processors=4;cpu_percent=100;total_memory_bytes=32GB;
 available_memory_bytes=24GB;io_pressure=$false;processes=@(@{{pid=$PID;parent_pid=0;
 started=(Get-Process -Id $PID).StartTime.ToUniversalTime().Ticks.ToString('D19');memory_bytes=32MB}})}}
}}
$lease=Enter-HostResourceStage -Role GATE -Stage fixture -Budget (Get-HostResourceBudget -Profile measured-small-check)
try {{if($lease.state_path-cne{quote(private)}){{throw 'private state was not selected'}}}}
finally {{Exit-HostResourceStage -Lease $lease}}
Write-Output 'PRIVATE_STATE_ISOLATED'
"""
            environment = dict(os.environ, SIMULATION_PYTHON_EXE=sys.executable,
                MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH=str(outer))
            environment.pop('MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN', None)
            result = subprocess.run([shutil.which('pwsh'), '-NoProfile', '-NonInteractive', '-Command', script],
                cwd=repository, env=environment, capture_output=True, encoding='utf-8', errors='replace', timeout=45)
            self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
            self.assertIn('PRIVATE_STATE_ISOLATED', result.stdout)
            self.assertEqual(outer.read_bytes(), before)
            with closing(sqlite3.connect(private)) as db:
                document = json.loads(db.execute('SELECT document FROM state WHERE id=1').fetchone()[0])
            self.assertEqual(document['records'], [])
            context = ExecutionContext(workspace=root, python_executable=Path(sys.executable),
                powershell_executable=Path(shutil.which('pwsh')), tools={}, host_state_path=private,
                policy_path=resource_path('host_resource_policy.json'))
            with patch.dict(os.environ, {'MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN': 'inherited-explicit-owner',
                    'MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH': str(outer)}),\
                    patch('msplatform.execution.processes.subprocess.Popen') as launched:
                with self.assertRaisesRegex(ValueError, 'differs from the inherited lease owner'):
                    run_observed_process(context, executable=Path(sys.executable), arguments=['-V'],
                        working_directory=root, run_directory=root, stdout_path=root/'out', stderr_path=root/'err',
                        usage_path=root/'usage', role='GATE', stage='fixture', run_id='not-started', limits=None)
                launched.assert_not_called()
            self.assertEqual(outer.read_bytes(), before)

    def test_live_start_identity_is_published_before_child_exit(self):
        self._assert_live_start_identity(None)

    def test_budgeted_usage_retains_same_start_identity_after_final_sample(self):
        self._assert_live_start_identity(dict(wall_clock_seconds=30,transient_run_directory_bytes=16*1024*1024,
            process_tree_working_set_bytes=512*1024*1024,minimum_system_available_memory_bytes=1024*1024*1024,
            compact_final_retained_bytes=16*1024*1024,automatic_retry_count=0))

    def _assert_live_start_identity(self, limits):
        with tempfile.TemporaryDirectory(prefix='early-identity-software-') as directory:
            root = Path(directory)
            state = os.environ.get('MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH')
            self.assertTrue(state,'Run under public GATE')
            context = ExecutionContext(workspace=root,python_executable=Path(sys.executable),
                powershell_executable=Path(shutil.which('pwsh')),tools={},host_state_path=Path(state),
                policy_path=resource_path('host_resource_policy.json'))
            usage = root/'usage.json'
            code = ("import json,os,time;from pathlib import Path;p=Path("+repr(str(usage))+");deadline=time.monotonic()+5\n"
                    "while not p.exists() and time.monotonic()<deadline:time.sleep(.02)\n"
                    "assert p.exists(),'LIVE_START_IDENTITY_MISSING'\n"
                    "value=json.loads(p.read_text(encoding='utf-8-sig'));start=value['process_start']\n"
                    "assert start['root_process_id']==os.getpid(),start\n"
                    "print(json.dumps(start),flush=True)\n")
            try:
                receipt = run_observed_process(context,executable=Path(sys._base_executable),arguments=['-I','-c',code],
                    working_directory=root,run_directory=root,stdout_path=root/'out.log',stderr_path=root/'err.log',
                    usage_path=usage,role='GATE',stage='early_identity_software',run_id='early-identity-real-child',limits=limits)
            except ProcessExecutionError as error:
                error.add_note('ACTUAL_CHILD_STDERR='+ (root/'err.log').read_text(encoding='utf-8'))
                raise
            start = json.loads((root/'out.log').read_text(encoding='utf-8'))
            self.assertEqual(start['root_process_id'],receipt['observation']['root_process_id'])
            self.assertEqual(start['root_process_started_at_utc_ticks'],receipt['observation']['root_process_started_at_utc_ticks'])
            self.assertEqual(start['identity_status'],'known')
            self.assertEqual(start['requested_executable'],str(Path(sys._base_executable)))
            self.assertEqual(start['requested_window_style'],'Hidden')
            self.assertEqual(start['operation'],dict(run_id='early-identity-real-child',role='GATE',stage='early_identity_software'))
            self.assertEqual(start['usage_path'],str(usage))
            self.assertTrue(start['observed_at_utc'])
            self.assertIn(start['actual_image_status'],('known','unknown'))
            if start['actual_image_status']=='known':self.assertTrue(Path(start['actual_image_path']).is_absolute())
            else:self.assertIsNone(start['actual_image_path'])
            self.assertEqual(receipt['observation']['exit_code'],0)
            self.assertTrue(receipt['host_release']['inherited'])
            persisted = json.loads(usage.read_text(encoding='utf-8-sig'))
            self.assertEqual(persisted['process_start'],start)
            if limits is None:self.assertEqual(persisted['budget_observation'],'not_requested')
            else:self.assertEqual(persisted['limits'],limits)

    def _start_identity_test_context(self, root, replacements=()):
        state = os.environ.get('MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH')
        self.assertTrue(state,'Run under public GATE')
        context = ExecutionContext(workspace=root,python_executable=Path(sys.executable),
            powershell_executable=Path(shutil.which('pwsh')),tools={},host_state_path=Path(state),
            policy_path=resource_path('host_resource_policy.json'))
        resources = root/'resources'
        resources.mkdir()
        for path in resource_path('process_owner.ps1').parent.glob('*.ps1'):
            shutil.copyfile(path,resources/path.name)
        source = (resources/'resource_process_support.ps1').read_text(encoding='utf-8')
        for before,after in replacements:
            self.assertEqual(source.count(before),1)
            source = source.replace(before,after)
        (resources/'resource_process_support.ps1').write_text(source,encoding='utf-8',newline='\n')
        return context,resources/'process_owner.ps1'

    def test_start_snapshot_failure_preserves_primary_and_drains_real_guarded_child(self):
        from msplatform.io.manifest_records import file_record
        identity_anchor = 'try{$rootProcessStartedAtUtcTicks=[int64]$process.StartTime.ToUniversalTime().Ticks}'
        write_anchor = '$usage.process_start=$facts\n  Write-ResourceUsage -Usage $usage -Path $Observation.usage_path'
        for identity_failure,write_failure in ((False,True),(True,False),(True,True)):
            with self.subTest(identity_failure=identity_failure,write_failure=write_failure),tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                changes = []
                if identity_failure:changes.append((identity_anchor,"try{throw 'IDENTITY_PRIMARY'}"))
                if write_failure:changes.append((write_anchor,"throw 'SNAPSHOT_PUBLICATION_FAILURE'"))
                context,owner = self._start_identity_test_context(root,changes)
                payload = root/'guarded.bin';payload.write_bytes(b'UNCHANGED_IMMUTABLE')
                record = file_record(payload,'required_evidence')
                code = ('from pathlib import Path;import time;p=Path('+repr(str(payload))+');blocked=False\n'
                    'try:\n p.open("ab").close()\nexcept OSError:\n blocked=True\n'
                    'assert blocked,"GUARD_RELEASED_EARLY"\nprint("ACTUAL_GUARD_STILL_HELD",flush=True)\n'
                    'time.sleep(.1)\nprint("ACTUAL_CHILD_FINISHED",flush=True)')
                expected = 'IDENTITY_PRIMARY' if identity_failure else 'SNAPSHOT_PUBLICATION_FAILURE'
                with patch('msplatform.execution.processes.resource_path',return_value=owner):
                    with self.assertRaisesRegex(ProcessExecutionError,expected) as caught:
                        run_observed_process(context,executable=Path(sys._base_executable),arguments=['-I','-c',code],
                            working_directory=root,run_directory=root,stdout_path=root/'out',stderr_path=root/'err',usage_path=root/'usage.json',
                            role='GATE',stage='early_identity_software',run_id='start-failure-real-child',limits=None,
                            immutable_input_records=[record])
                error = caught.exception
                self.assertTrue(error.observed_process_exit_confirmed)
                self.assertEqual(error.observed_process_returncode,0)
                self.assertTrue(error.receipt['host_release']['inherited'])
                self.assertIsNone(error.receipt['host_release']['error'])
                self.assertIn('ACTUAL_GUARD_STILL_HELD',(root/'out').read_text())
                self.assertIn('ACTUAL_CHILD_FINISHED',(root/'out').read_text())
                if identity_failure and write_failure:
                    self.assertIn('SNAPSHOT_PUBLICATION_FAILURE',error.receipt['error']['data']['process_start_snapshot_error'])
                if identity_failure and not write_failure:
                    start = json.loads((root/'usage.json').read_text(encoding='utf-8-sig'))['process_start']
                    self.assertEqual(start['identity_status'],'unknown')
                    self.assertIsNone(start['root_process_started_at_utc_ticks'])
                    self.assertGreater(start['root_process_id'],0)
                with payload.open('ab') as stream:stream.write(b'')
                self.assertEqual(payload.read_bytes(),b'UNCHANGED_IMMUTABLE')

    def test_fast_exit_and_start_failure_do_not_fabricate_start_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory);context,_ = self._start_identity_test_context(root)
            parameters = dict(working_directory=root,run_directory=root,stdout_path=root/'out',stderr_path=root/'err',
                usage_path=root/'usage.json',role='GATE',stage='early_identity_software',run_id='fast-exit-real-child',limits=None)
            receipt = run_observed_process(context,executable=Path(sys._base_executable),arguments=['-I','-c','pass'],**parameters)
            start = json.loads((root/'usage.json').read_text(encoding='utf-8-sig'))['process_start']
            self.assertEqual(start['root_process_id'],receipt['observation']['root_process_id'])
            self.assertEqual(start['root_process_started_at_utc_ticks'],receipt['observation']['root_process_started_at_utc_ticks'])
            self.assertEqual(receipt['observation']['exit_code'],0)
            (root/'usage.json').unlink()
            with self.assertRaises(ProcessExecutionError) as caught:
                run_observed_process(context,executable=root/'absent-owned-tool.exe',arguments=['-V'],**parameters)
            self.assertFalse(caught.exception.observed_process_exit_confirmed)
            self.assertIsNone(caught.exception.receipt['observation'])
            self.assertFalse((root/'usage.json').exists())

    def test_start_observation_metadata_rejects_unsupported_shape_before_launch(self):
        source = resource_path('resource_process_support.ps1')
        script = r"""
function Assert-HostResourceHeavyStage {}
function Test-HostResourceConsoleProcess {param($ImagePath) return $false}
. $args[0]
$bad=@(@{},@{run_id='r';role='GATE';stage='s';extra='bad'},@{run_id='';role='GATE';stage='s'},
       @{run_id=1;role='GATE';stage='s'},@{run_id='r';role=$true;stage='s'})
$count=0
foreach($metadata in $bad){
  try{Assert-RepositoryProcessObservationMetadata -Metadata $metadata -UsagePath $args[1];throw 'INVALID_ACCEPTED'}
  catch{if($_.Exception.Message-eq'INVALID_ACCEPTED'){throw};$count++}
}
try{Assert-RepositoryProcessObservationMetadata -Metadata @{run_id='r';role='GATE';stage='s'} -UsagePath 'relative.json';throw 'INVALID_ACCEPTED'}
catch{if($_.Exception.Message-eq'INVALID_ACCEPTED'){throw};$count++}
Assert-RepositoryProcessObservationMetadata -Metadata $null -UsagePath ''
Write-Output "REJECTED=$count"
"""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'metadata.ps1';path.write_text(script,encoding='utf-8',newline='\n')
            result = subprocess.run([shutil.which('pwsh'),'-NoProfile','-File',str(path),str(source),str(Path(directory)/'usage.json')],
                capture_output=True,text=True,encoding='utf-8',timeout=30,cwd=directory)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertIn('REJECTED=6',result.stdout)

    def test_window_style_reaches_real_start_process_and_keeps_immutable_drain(self):
        with tempfile.TemporaryDirectory(prefix='visible-launch-software-') as directory:
            root = Path(directory)
            state = os.environ.get('MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH')
            self.assertTrue(state, 'Run under public GATE')
            context = ExecutionContext(workspace=root, python_executable=Path(sys.executable),
                powershell_executable=Path(shutil.which('pwsh')), tools={}, host_state_path=Path(state),
                policy_path=resource_path('host_resource_policy.json'))
            resources = root/'resources'
            resources.mkdir()
            # Private exact-body copy adds only an observation immediately at
            # Start-Process; no production fault hook or different launch path.
            source = resource_path('resource_process_support.ps1').read_text(encoding='utf-8-sig')
            needle = '$process=Start-Process @startArguments'
            self.assertEqual(source.count(needle), 1)
            captured = root/'actual-window-style.txt'
            instrumented = source.replace(needle,
                "[IO.File]::WriteAllText('"+str(captured).replace("'", "''")+"',[string]$startArguments.WindowStyle)\n  "+needle)
            for path in resource_path('process_owner.ps1').parent.glob('*.ps1'):
                shutil.copyfile(path, resources/path.name)
            (resources/'resource_process_support.ps1').write_text(instrumented, encoding='utf-8')
            payload = root/'guarded.bin'
            payload.write_bytes(b'ORIGINAL_IMMUTABLE')
            from msplatform.io.manifest_records import file_record
            record = file_record(payload, 'required_evidence')
            parameters = dict(working_directory=root, run_directory=root, stdout_path=root/'out.log',
                stderr_path=root/'err.log', usage_path=root/'usage.json', role='GATE', stage='window_style_software',
                run_id='inert-window-style', limits=None, immutable_input_records=[record])
            code = ('from pathlib import Path;p=Path('+repr(str(payload))+');blocked=False\n'
                    'try:\n p.open("ab").close()\nexcept OSError:\n blocked=True\n'
                    'assert blocked,"immutable input was not guarded"\nprint("ACTUAL_GUARD_OK")')
            with patch('msplatform.execution.processes.resource_path', return_value=resources/'process_owner.ps1'):
                for options, expected in (({}, 'Hidden'), ({'window_style':'Normal'}, 'Normal')):
                    with self.subTest(expected=expected):
                        receipt = run_observed_process(context, executable=Path(sys.executable),
                            arguments=['-I','-c',code], **parameters, **options)
                        self.assertEqual(captured.read_text(), expected)
                        self.assertEqual(receipt['observation']['exit_code'], 0)
                        self.assertGreater(receipt['observation']['root_process_id'], 0)
                        self.assertGreater(receipt['observation']['root_process_started_at_utc_ticks'], 0)
                        self.assertTrue(receipt['host_release']['inherited'])
                        self.assertIsNone(receipt['host_release']['error'])
                        self.assertIn('ACTUAL_GUARD_OK', (root/'out.log').read_text())
                        with payload.open('ab') as stream:
                            stream.write(b'')  # Writable only after actual child drain/release.
                with patch('msplatform.execution.processes._invoke_process_owner') as launch:
                    for invalid in ('normal', 'Minimized', '', None, True, 1, []):
                        with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, 'window_style'):
                            run_observed_process(context, executable=Path(sys.executable), arguments=['-V'],
                                window_style=invalid, **parameters)
                    launch.assert_not_called()
            self.assertEqual(payload.read_bytes(), b'ORIGINAL_IMMUTABLE')

    def test_real_process_preserves_unicode_arguments_logs_failure_and_owner_facts(self):
        with tempfile.TemporaryDirectory(prefix='installed execution 空格 ') as directory:
            root = Path(directory)
            state = os.environ.get('MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH')
            self.assertTrue(state, 'Run this owner contract under the public GATE')
            context = ExecutionContext(workspace=root, python_executable=Path(sys.executable),
                powershell_executable=Path(shutil.which('pwsh')), tools={}, host_state_path=Path(state),
                policy_path=resource_path('host_resource_policy.json'))
            parameters = dict(working_directory=root, run_directory=root, stdout_path=root/'out.log',
                stderr_path=root/'err.log', usage_path=root/'usage.json', role='GATE',
                stage='unclassified', run_id='software-installed-execution', limits=None,
                environment={'PYTHONIOENCODING': 'utf-8'})
            receipt = run_observed_process(context, executable=Path(sys.executable),
                arguments=['-c', 'import sys;print(sys.argv[1]);print("raw-stderr",file=sys.stderr)', 'value 含 空格'],
                **parameters)
            self.assertEqual((root/'out.log').read_text(encoding='utf-8').strip(), 'value 含 空格')
            self.assertIn('raw-stderr', (root/'err.log').read_text(encoding='utf-8'))
            self.assertGreater(receipt['observation']['root_process_id'], 0)
            self.assertGreater(receipt['observation']['root_process_started_at_utc_ticks'], 0)
            self.assertEqual(receipt['observation']['exit_code'], 0)
            self.assertTrue(receipt['host_release']['inherited'])
            self.assertIsNone(receipt['host_release']['result'])
            self.assertGreaterEqual(receipt['host_release']['admission_wait_seconds'], 0)
            self.assertIsInstance(receipt['host_release']['initial_wait_reason'], str)
            with self.assertRaisesRegex(ProcessExecutionError, 'exit 7') as raised:
                run_observed_process(context, executable=Path(sys.executable),
                    arguments=['-c', 'import sys;print("original-failure",file=sys.stderr);sys.exit(7)'], **parameters)
            self.assertTrue(raised.exception.observed_process_exit_confirmed)
            self.assertEqual(raised.exception.observed_process_returncode, 7)
            self.assertIn('original-failure', (root/'err.log').read_text(encoding='utf-8'))
            with patch('msplatform.execution.processes.resource_path', side_effect=FileNotFoundError('required resource missing')),\
                 patch('msplatform.execution.processes.subprocess.Popen') as launch:
                with self.assertRaisesRegex(FileNotFoundError, 'required resource missing'):
                    run_observed_process(context, executable=Path(sys.executable), arguments=['-V'], **parameters)
                launch.assert_not_called()


@unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "Windows PowerShell execution required")
class NormalOwnerTests(unittest.TestCase):
    def _context(self, root):
        return ExecutionContext(workspace=root / "study with spaces", python_executable=Path(sys.executable),
            powershell_executable=Path(shutil.which("pwsh")), tools={}, host_state_path=root / "private-host.sqlite3",
            policy_path=resource_path("host_resource_policy.json"), execution_root=root / "aliases")

    def _arguments(self, root, action):
        from msplatform.io.manifest_records import file_record
        from msplatform.storage import ArtifactStore
        budget = root / "budget.json"
        budget.write_text('{"bytes":1048576}', encoding="utf-8")
        return dict(descriptor=dict(project="instrument_assembly", mode="geometry", software=[]),
            run_id="20261104_120000__build__python__normal-owner", payload={"science_input": 13},
            committed_new_bytes=1048576, commitment_inputs=[file_record(budget, "required_evidence")],
            retention=dict(policy_version=1, **{"class": "compact"}, reason=None),
            expected_operation_ids=[], operation_dependencies={}, action=action,
            action_record=file_record(Path(__file__), "required_evidence"), artifact_store=ArtifactStore(root / "store"))

    def _policy(self):
        from msplatform.execution.capacity_policy import load_capacity_policy
        return dict(load_capacity_policy(), target_gib=1, minimum_free_gib=0)

    @staticmethod
    def _action(session):
        path = session.declare_file(session.result_dir / "geometry.txt", "required_evidence")
        path.write_text("real fixture output", encoding="utf-8")
        return dict(status="success", summary={"native_launches": 0}, output_paths=[str(path)],
                    required_output_paths=[str(path)], retention_preserve_paths=[], manifest_extra_fields={})

    def _result_path(self, root, run_id):
        matches = list((root/'store').rglob('native-result-'+run_id+'.json'))
        self.assertEqual(len(matches), 1, matches)
        return matches[0]

    @contextmanager
    def _source_scope(self, store, manifest_record):
        from msplatform.execution.owner import standalone_native_store
        from msplatform.io.file_identity import guarded_file_identity
        manifest_path = Path(manifest_record['path']).resolve(strict=True)
        identity = store.asset_id_at_path(manifest_path.relative_to(store.root).parents[2])
        with standalone_native_store(store, task_key='source-consumer', budget=1000000) as scope:
            try:
                if store.asset_status(identity)['state'] == 'ready':
                    scope['lifetime'].enter_context(store.claim_verified(identity))
                else:
                    scope['lifetime'].enter_context(guarded_file_identity(manifest_path,
                        expected_bytes=manifest_record['bytes'], expected_sha256=manifest_record['sha256']))
                yield scope
            finally:
                work = store.root/store.run_status(scope['parent_run_id'])['work_path']
                (work/'result.json').write_text('{}', encoding='utf-8')

    @unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "Windows PowerShell execution required")
    def test_adaptive_owner_preserves_initial_request_and_cold_reads_actual_tail(self):
        from msplatform.execution import owner
        from msplatform.execution.native_source_guard import guard_ready_store_evidence
        from msplatform.execution.run_session import effective_stage_operation_ids
        from msplatform.io.manifest_records import file_record

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            context = self._context(root)
            initial = []
            def action(session):
                initial.append(session.execution_request.read_bytes())
                options = dict(executable=Path(sys.executable), arguments=["-c", "print('inert')"],
                               role="GATE", stage="software_tests", limits=None)
                with self.assertRaisesRegex(ValueError, "completed prefix"):
                    session.append_adaptive_operations(["tail"], {"tail": ["first"]})
                with self.assertRaisesRegex(ValueError, "undeclared"):
                    session.run_process("tail", **options)
                session.run_process("first", **options)
                with self.assertRaisesRegex(ValueError, "Adaptive tail"):
                    session.append_adaptive_operations(["tail"], {"tail": ["tail"]})
                session.append_adaptive_operations(["tail"], {"tail": ["first"]})
                with self.assertRaisesRegex(ValueError, "one declaration"):
                    session.append_adaptive_operations(["extra"], {"extra": ["tail"]})
                session.run_process("tail", **options)
                return self._action(session)

            args = dict(self._arguments(root, action), adaptive_operations=True, expected_operation_ids=["first"])
            with patch.dict(os.environ, {"MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN": ""}), patch(
                    "msplatform.execution.capacity_policy.load_capacity_policy", return_value=self._policy()):
                result = owner.run_managed_stage(context, **args)
            manifest_record = result["manifest"]
            path = Path(manifest_record["path"]).parent
            self.assertEqual((path/"inputs/execution_request.json").read_bytes(), initial[0])
            request = json.loads(initial[0])
            self.assertEqual(request["expected_operation_ids"], ["first"])
            completion = json.loads((path/"results/execution_completion.json").read_text(encoding="utf-8"))
            self.assertEqual([row["operation_id"] for row in completion["writer_completion"]["operations"]],
                             ["first", "tail"])
            with (patch("msplatform.execution.capacity_policy.load_capacity_policy", return_value=self._policy()),
                  self._source_scope(args["artifact_store"], manifest_record),
                  guard_ready_store_evidence(args["artifact_store"], manifest_record) as (manifest, _)):
                self.assertIn(completion["adaptive_operation_plan"], manifest["outputs"])

            absent = dict(completion)
            del absent["adaptive_operation_plan"]
            with self.assertRaisesRegex(ValueError, "plan is missing"):
                effective_stage_operation_ids(path, request, absent)
            with self.assertRaisesRegex(ValueError, "Static stage"):
                effective_stage_operation_ids(path, dict(request, adaptive_operations=False), completion)
            plan_path = Path(completion["adaptive_operation_plan"]["path"])
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
            plan["prefix_completion_sha256"] = "0" * 64
            plan_path.write_text(json.dumps(plan), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "does not bind"):
                effective_stage_operation_ids(path, request,
                    dict(completion, adaptive_operation_plan=file_record(plan_path, "required_evidence")))
            with (patch("msplatform.execution.capacity_policy.load_capacity_policy", return_value=self._policy()),
                  self.assertRaises((AssertionError, ValueError, OSError)),
                  self._source_scope(args["artifact_store"], manifest_record),
                  guard_ready_store_evidence(args["artifact_store"], manifest_record)):
                self.fail("changed adaptive operation plan was admitted by the cold reader")

    def test_store_scope_is_required_and_standalone_rejects_legacy_protection(self):
        from msplatform.execution import owner
        from msplatform.storage import ArtifactStore
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            context = self._context(root)
            called = []
            def action(session):
                called.append(session)
                return self._action(session)
            arguments = self._arguments(root, action)
            store = arguments.pop("artifact_store")
            with self.assertRaisesRegex(ValueError, "explicit ArtifactStore"):
                owner.run_managed_stage(context, **arguments)
            self.assertFalse(context.workspace.exists())
            arguments["artifact_store"] = store
            for field, value in (("protected_paths", [root]), ("protected_cache_keys", ["A"*64]),
                    ("source_references", [{"manifest_record": {"path": str(root/'source.json')}}])):
                with self.subTest(field=field):
                    selected = dict(arguments)
                    selected[field] = value
                    with self.assertRaisesRegex(ValueError, "protected source scope"):
                        owner.run_managed_stage(context, **selected)
            other = ArtifactStore(root/'other-store')
            with owner.standalone_native_store(store, task_key='cross-store-fixture', budget=100) as scope:
                with self.assertRaisesRegex(ValueError, "parent Store"):
                    owner.run_managed_stage(context, **dict(arguments, artifact_store=other))
                work = store.root/store.run_status(scope['parent_run_id'])['work_path']
                (work/'result.json').write_text('{}', encoding='utf-8')
            self.assertEqual(called, [])

    def test_store_package_retention_and_finalization_resume_without_reinvoking_action(self):
        from msplatform.execution import owner
        from msplatform.storage import ArtifactStore

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            context = self._context(root)
            store = ArtifactStore(root / "store")
            calls = []
            def action(session):
                calls.append(session.run_id)
                return self._action(session)
            arguments = self._arguments(root, action)
            arguments["artifact_store"] = store
            original = store.inplace_asset
            @contextmanager
            def interrupted(*stage_args, **stage_kwargs):
                with original(*stage_args, **stage_kwargs) as (asset, path, claim, _seal):
                    def stop(**_kwargs):
                        raise OSError("PUBLICATION_FAULT")
                    yield asset, path, claim, stop
            with patch.object(store, "inplace_asset", interrupted):
                with self.assertRaisesRegex(OSError, "PUBLICATION_FAULT"):
                    owner.run_managed_stage(context, **arguments)
            with store._db() as db:
                identity = db.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?", (arguments["run_id"],)).fetchone()[0]
            self.assertEqual(store.asset_status(identity)["state"], "publishing")
            self.assertTrue(owner.recover_managed_native_store_stage(store, identity, context=context))
            self.assertFalse(owner.recover_managed_native_store_stage(store, identity, context=context))
            self.assertEqual(calls, [arguments["run_id"]])
            with store.claim_verified(identity) as path:
                manifest = json.loads(next(path.rglob("run_manifest.json")).read_text())
                config = json.loads(next(path.rglob("run_config.json")).read_text())
            self.assertEqual(manifest["status"], "success")
            self.assertEqual(config["parameters"], {"science_input": 13})
            self.assertFalse(context.host_state_path.exists())

    def test_invalid_preflight_finalizes_failed_without_starting_writer(self):
        from msplatform.adapters.simion import native_completion
        from msplatform.execution import owner
        from msplatform.io.manifest_records import file_record
        for defect in ("duplicate", "malformed", "json"):
            with self.subTest(defect=defect), tempfile.TemporaryDirectory() as directory:
                root = Path(directory); context = self._context(root)
                payload = root / "frozen.bin"; payload.write_bytes(b"UNCHANGED")
                valid = file_record(payload, "required_evidence")
                records = [valid, dict(valid)] if defect == "duplicate" else [dict(valid)]
                if defect == "malformed": records[0]["sha256"] = "broken"
                limits = {"invalid": float("nan")} if defect == "json" else None
                marker = root / "writer-started"
                def action(session):
                    return session.run_process("fixture", executable=Path(sys.executable),
                        arguments=["-c", "from pathlib import Path;Path(" + repr(str(marker)) + ").write_text('started')"],
                        role="GATE", stage="software_tests", limits=limits, immutable_input_records=records)
                arguments = self._arguments(root, action); arguments["expected_operation_ids"] = ["fixture"]
                arguments["completion_api"] = lambda: native_completion
                with patch.dict(os.environ, {"MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN": ""}),\
                     patch("msplatform.execution.capacity_policy.load_capacity_policy", return_value=self._policy()),\
                     patch("msplatform.execution.run_session.run_observed_process") as launch:
                    with self.assertRaises(ValueError) as caught:
                        owner.run_managed_stage(context, **arguments)
                    launch.assert_not_called()
                expected = "Out of range float values" if defect == "json" else "immutable inputs require unique absolute frozen file records"
                self.assertIn(expected, str(caught.exception))
                self.assertFalse(marker.exists())
                result = json.loads(self._result_path(root, arguments["run_id"]).read_text())
                self.assertEqual((result["status"], result["stage"]), ("failed", "complete"))
                self.assertEqual(result["exception"]["message"], str(caught.exception))
                completion = json.loads((Path(result["run_directory"]) / "results/execution_completion.json").read_text())
                self.assertEqual(completion["writer_completion"], {"operations": [], "resource_releases": []})
                self.assertEqual(payload.read_bytes(), b"UNCHANGED")

    def test_post_bridge_unknown_writer_still_retains_capacity(self):
        from msplatform.execution import owner
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); context = self._context(root)
            receipt = {"observation": None, "host_release": None,
                       "error": {"message": "AFTER_BRIDGE_UNKNOWN", "data": {}}}
            def action(session):
                session.run_process("fixture", executable=Path(sys.executable), arguments=["-V"],
                    role="GATE", stage="software_tests", limits=None)
            arguments = self._arguments(root, action); arguments["expected_operation_ids"] = ["fixture"]
            with patch.dict(os.environ, {"MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN": ""}),\
                 patch("msplatform.execution.capacity_policy.load_capacity_policy", return_value=self._policy()),\
                 patch("msplatform.execution.run_session.run_observed_process",
                       side_effect=ProcessExecutionError("AFTER_BRIDGE_UNKNOWN", receipt)):
                with self.assertRaisesRegex(ProcessExecutionError, "AFTER_BRIDGE_UNKNOWN"):
                    owner.run_managed_stage(context, **arguments)
            result = json.loads(self._result_path(root, arguments["run_id"]).read_text())
            self.assertFalse(result["writers_confirmed"])
            self.assertEqual(result["stage"], "writer_completion")
            self.assertFalse((Path(result["run_directory"]) / "results/execution_completion.json").exists())
            with arguments['artifact_store']._db() as db:
                identity = db.execute('SELECT asset_id FROM native_run_ids WHERE run_id=?', (arguments['run_id'],)).fetchone()[0]
            self.assertEqual(arguments['artifact_store'].asset_status(identity)['state'], 'publishing')

    def test_unknown_writer_retains_store_checkpoint(self):
        from msplatform.execution import owner
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            context = self._context(root)
            def unknown(session):
                session._active.add("unknown-child")
                return self._action(session)
            arguments = self._arguments(root, unknown)
            policy = self._policy()
            with patch(
                    "msplatform.execution.capacity_policy.load_capacity_policy", return_value=policy):
                with self.assertRaisesRegex(ValueError, "completion is unknown"):
                    owner.run_managed_stage(context, **arguments)
            with arguments['artifact_store']._db() as db:
                identity = db.execute('SELECT asset_id FROM native_run_ids WHERE run_id=?', (arguments['run_id'],)).fetchone()[0]
            self.assertEqual(arguments['artifact_store'].asset_status(identity)['state'], 'publishing')
            manifest = json.loads((arguments['artifact_store'].asset_status(identity)['path']/'runs'/arguments['run_id']/'run_manifest.json').read_text())
            self.assertEqual(manifest["status"], "checkpoint")

    def test_store_tampered_completion_input_refuses_recovery_without_action(self):
        from msplatform.execution import owner
        from msplatform.storage import ArtifactStore

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            context = self._context(root)
            store = ArtifactStore(root / "store")
            arguments = self._arguments(root, self._action)
            arguments["artifact_store"] = store
            original = store.inplace_asset
            @contextmanager
            def interrupted(*stage_args, **stage_kwargs):
                with original(*stage_args, **stage_kwargs) as (asset, path, claim, _seal):
                    def stop(**_kwargs):
                        raise OSError("PUBLICATION_FAULT")
                    yield asset, path, claim, stop
            with patch.object(store, "inplace_asset", interrupted):
                with self.assertRaisesRegex(OSError, "PUBLICATION_FAULT"):
                    owner.run_managed_stage(context, **arguments)
            with store._db() as db:
                identity = db.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?", (arguments["run_id"],)).fetchone()[0]
            request = store.asset_status(identity)["path"] / "runs" / arguments["run_id"] / "inputs/execution_request.json"
            request.write_bytes(request.read_bytes() + b" ")
            with self.assertRaisesRegex(AssertionError, "execution_request byte count changed"):
                owner.recover_managed_native_store_stage(store, identity, context=context)
            self.assertEqual(store.asset_status(identity)["state"], "publishing")


    def test_real_zero_and_seven_processes_bind_original_pid_release_and_failure(self):
        from types import SimpleNamespace
        from msplatform.execution import owner
        for exit_code in (0, 7):
            with self.subTest(exit_code=exit_code), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                context = self._context(root)
                receipts = []
                def action(session):
                    receipt = session.run_process("native-fixture", executable=Path(sys.executable),
                        arguments=["-c", f"import sys;print('ACTUAL_CHILD');sys.exit({exit_code})"],
                        role="GATE", stage="software_tests", limits=None)
                    receipts.append(receipt)
                    return self._action(session)
                arguments = self._arguments(root, action)
                arguments["expected_operation_ids"] = ["native-fixture"]
                arguments["completion_api"] = lambda: SimpleNamespace(recoverable_batch_logs=lambda _root: set())
                policy = self._policy()
                private_environment = dict(MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN="",
                    MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID="", MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE="",
                    MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH=str(context.host_state_path))
                with patch.dict(os.environ, private_environment), patch(
                        "msplatform.execution.capacity_policy.load_capacity_policy", return_value=policy):
                    if exit_code:
                        with self.assertRaisesRegex(ProcessExecutionError, "Observed process failed with exit 7"):
                            owner.run_managed_stage(context, **arguments)
                    else:
                        result = owner.run_managed_stage(context, **arguments)
                        self.assertEqual(result["status"], "success")
                result_path = self._result_path(root, arguments["run_id"])
                result = json.loads(result_path.read_text())
                self.assertEqual(result["stage"], "complete")
                self.assertEqual(result["status"], "failed" if exit_code else "success")
                run = Path(result["run_directory"])
                completion = json.loads((run / "results/execution_completion.json").read_text())
                observation = completion["writer_completion"]["operations"][0]["observation"]
                self.assertEqual(observation["returncode"], exit_code)
                self.assertGreater(observation["process_id"], 0)
                self.assertGreater(observation["process_started_at_utc_ticks"], 0)
                release = completion["writer_completion"]["resource_releases"][0]["completion_receipt"]["host_release"]
                self.assertEqual(release["result"], {"status": "released", "token": release["token"]})
                self.assertEqual(len(receipts), 0 if exit_code else 1)
                self.assertIn("ACTUAL_CHILD", (run / "logs/operation_0001.stdout.log").read_text())
                self.assertTrue(context.host_state_path.is_file())


    def test_recorded_birth_authority_uses_store_claim_and_preserves_parent(self):
        from msplatform.applications.simion_model_execution import _protected_source
        from msplatform.applications.native_tracing_admission import validate_birth_authority
        from msplatform.contracts.clock import ClockIdentity
        from msplatform.execution import owner
        from msplatform.io.manifest_records import file_record
        from msplatform.particle_release import load_recorded_release
        from msplatform.io.release_state_table import write_release_state_table

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            context = self._context(root)
            def produce(session):
                source = session.declare_file(session.result_dir/'source.parquet', 'required_evidence')
                write_release_state_table(source, [dict(particle_id=7, birth_time_s=0.,
                    x_mm=0., y_mm=0., z_mm=0., vx_m_s=0., vy_m_s=0., vz_m_s=1000.,
                    mass_amu=100., charge_state=1)])
                return dict(status='success', summary={}, output_paths=[str(source)],
                    required_output_paths=[str(source)], retention_preserve_paths=[], manifest_extra_fields={})
            arguments = self._arguments(root, produce)
            arguments['retention'] = dict(policy_version=1, **{'class': 'solver_review'}, reason='source fixture')
            with patch('msplatform.execution.capacity_policy.load_capacity_policy', return_value=self._policy()):
                producer = owner.run_managed_stage(context, **arguments)
                producer_run = Path(producer['run_directory'])
                source = file_record(producer_run/'results/source.parquet', 'required_evidence')
                packet = load_recorded_release(source, clock=ClockIdentity('fixture', 'A'*64), frame_id='rf',
                    source_component_id='rf', species_id='fixture', species_kind='ion', relative_weights=None,
                    instrument_origin_us=0., expected_particle_ids=[7])
                authority = validate_birth_authority({'manifest':producer['manifest'], 'records':{'source':source}}, packet)
                def consume(session):
                    _protected_source(session, authority['manifest'], required_paths=[source['path']])
                    return self._action(session)
                arguments = self._arguments(root, consume)
                arguments['run_id'] = '20261104_120001__build__python__birth-consumer'
                arguments['source_references'] = [{'manifest_record': authority['manifest']}]
                source_before = Path(source['path']).read_bytes()
                with self._source_scope(arguments['artifact_store'], authority['manifest']):
                    consumer = owner.run_managed_stage(context, **arguments)
                self.assertEqual(consumer['status'], 'success')
            self.assertEqual(Path(source['path']).read_bytes(), source_before)

    def test_store_source_protection_and_real_alias_keep_original_identity(self):
        from msplatform.execution import owner
        from msplatform.io.manifest_records import file_record
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            context = self._context(root)
            payload_bytes = b"fixture-native-payload-not-a-solver-result"
            def make_payload(session):
                path = session.declare_file(session.result_dir / "field.pa", "solver_native_binary")
                path.write_bytes(payload_bytes)
                return dict(status="success", summary={"native_launches": 0}, output_paths=[str(path)],
                    required_output_paths=[str(path)], retention_preserve_paths=[], manifest_extra_fields={})
            arguments = self._arguments(root, make_payload)
            arguments["retention"] = dict(policy_version=1, **{"class": "solver_review"}, reason="fixture payload reuse")
            arguments["use_short_execution_path"] = True
            policy = self._policy()
            with patch(
                    "msplatform.execution.capacity_policy.load_capacity_policy", return_value=policy):
                producer = owner.run_managed_stage(context, **arguments)
                producer_run = Path(producer["run_directory"])
                payload = producer_run / "results/field.pa"
                self.assertEqual(payload.read_bytes(), payload_bytes)
                completion = json.loads((producer_run / "results/execution_completion.json").read_text())
                alias = Path(completion["runtime"]["execution_alias"])
                self.assertFalse(alias.exists())
                manifest_before = Path(producer["manifest"]["path"]).read_bytes()
                field_record = file_record(payload, "solver_native_binary")
                def consume(session):
                    session.add_input("field", field_record)
                    return self._action(session)
                arguments = self._arguments(root, consume)
                arguments["run_id"] = "20261104_120001__build__python__source-consumer"
                arguments["source_references"] = [{"manifest_record": producer["manifest"]}]
                with self._source_scope(arguments['artifact_store'], producer['manifest']):
                    consumer = owner.run_managed_stage(context, **arguments)
                self.assertEqual(consumer["status"], "success")
            self.assertEqual(payload.read_bytes(), payload_bytes)
            self.assertEqual(Path(producer["manifest"]["path"]).read_bytes(), manifest_before)


    def test_four_units_reuse_two_complete_and_replay_interrupted_and_unstarted_once(self):
        from types import SimpleNamespace
        from msplatform.execution import owner
        from msplatform.io.manifest_records import file_record
        from msplatform.execution.recovery import build_whole_unit_replay_plan, WholeUnitReplayUnit
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            context = self._context(root)
            ids = {"u1": 3, "u2": 17, "u3": 55, "u4": 101}
            def parent_action(session):
                outputs = []
                for key in ("u3", "u1", "u2"):
                    path = session.declare_file(session.result_dir / (key + ".json"), "required_evidence")
                    path.write_text(json.dumps({"particle_id": ids[key], "complete": key != "u2"}), encoding="utf-8")
                    outputs.append(str(path))
                return dict(status="interrupted", summary={"fixture_units": 4}, output_paths=outputs,
                    required_output_paths=outputs, retention_preserve_paths=[], manifest_extra_fields={})
            arguments = self._arguments(root, parent_action)
            arguments["completion_api"] = lambda: SimpleNamespace(recoverable_batch_logs=lambda _root: set())
            policy = self._policy()
            with patch(
                    "msplatform.execution.capacity_policy.load_capacity_policy", return_value=policy):
                parent = owner.run_managed_stage(context, **arguments)
                parent_root = Path(parent["run_directory"])
                before = {path.name: path.read_bytes() for path in (parent_root / "results").glob("u*.json")}
                calls = []
                def child_action(session):
                    plan_path = session.declare_file(session.input_dir / "simion_whole_unit_replay_plan.json", "required_evidence")
                    plan = build_whole_unit_replay_plan(predecessor_run_dir=parent_root, output_dir=session.input_dir,
                        units=tuple(WholeUnitReplayUnit(key, (Path("results") / (key + ".json"),), key in {"u1", "u3"})
                                    for key in ("u3", "u2", "u1", "u4")))
                    session.add_input("replay_plan", file_record(plan_path, "required_evidence"))
                    observed_ids = []
                    outputs = []
                    for row in plan["units"]:
                        key = row["key"]
                        if row["action"] == "reuse":
                            path = Path(row["terminal_outputs"][0]["path"])
                            session.add_input("reused_" + key, file_record(path, "required_evidence"))
                        else:
                            calls.append(key)
                            path = session.declare_file(session.result_dir / (key + ".json"), "required_evidence")
                            path.write_text(json.dumps({"particle_id": ids[key], "complete": True}), encoding="utf-8")
                            outputs.append(str(path))
                        observed_ids.append(json.loads(path.read_text())["particle_id"])
                    self.assertEqual(plan["reusable_unit_count"], 2)
                    self.assertEqual(plan["replay_unit_count"], 2)
                    self.assertEqual(sorted(observed_ids), [3, 17, 55, 101])
                    self.assertEqual(len(set(observed_ids)), 4)
                    return dict(status="success", summary={"mother_ids": sorted(observed_ids), "native_launches": 0},
                        output_paths=outputs, required_output_paths=outputs,
                        retention_preserve_paths=[], manifest_extra_fields={})
                arguments = self._arguments(root, child_action)
                arguments["run_id"] = "20261104_120002__build__python__unit-replay"
                arguments["source_references"] = [{"manifest_record": parent["manifest"]}]
                with self._source_scope(arguments['artifact_store'], parent['manifest']):
                    child = owner.run_managed_stage(context, **arguments)
            self.assertEqual(child["status"], "success")
            self.assertEqual(calls, ["u2", "u4"])
            self.assertEqual(before, {path.name: path.read_bytes() for path in (parent_root / "results").glob("u*.json")})


    def test_store_action_primary_survives_publication_secondary_and_resume_does_not_repeat_action(self):
        from types import SimpleNamespace
        from msplatform.execution import owner
        from msplatform.storage import ArtifactStore

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            context = self._context(root)
            store = ArtifactStore(root / "store")
            calls = []
            def action(session):
                calls.append(session.run_id)
                raise ValueError("ORIGINAL_ACTION_FAILURE")
            arguments = self._arguments(root, action)
            arguments.update(completion_api=lambda: SimpleNamespace(recoverable_batch_logs=lambda _root: set()), artifact_store=store)
            original = store.inplace_asset
            @contextmanager
            def interrupted(*stage_args, **stage_kwargs):
                with original(*stage_args, **stage_kwargs) as (asset, path, claim, _seal):
                    def stop(**_kwargs):
                        raise OSError("SECONDARY_PUBLICATION")
                    yield asset, path, claim, stop
            with patch.object(store, "inplace_asset", interrupted):
                with self.assertRaisesRegex(ValueError, "ORIGINAL_ACTION_FAILURE") as caught:
                    owner.run_managed_stage(context, **arguments)
                self.assertTrue(any("SECONDARY_PUBLICATION" in note for note in caught.exception.__notes__))
            with store._db() as db:
                identity = db.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?", (arguments["run_id"],)).fetchone()[0]
            self.assertTrue(owner.recover_managed_native_store_stage(store, identity, context=context))
            self.assertFalse(owner.recover_managed_native_store_stage(store, identity, context=context))
            status = store.asset_status(identity)
            self.assertEqual(status["state"], "failed")
            with store._db() as db:
                failure = db.execute("SELECT failure FROM assets WHERE id=?", (identity,)).fetchone()[0]
            self.assertIn("ORIGINAL_ACTION_FAILURE", failure)
            self.assertEqual(calls, [arguments["run_id"]])

    def test_callable_record_must_bind_actual_source_before_workspace_creation(self):
        from msplatform.execution import owner
        from msplatform.io.manifest_records import file_record
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            context = self._context(root)
            arguments = self._arguments(root, self._action)
            arguments["action_record"] = file_record(root / "budget.json", "required_evidence")
            with self.assertRaisesRegex(ValueError, "callable source differs"):
                owner.run_managed_stage(context, **arguments)
            self.assertFalse(context.workspace.exists())

    def test_original_process_failure_exit_facts_allow_safe_finalization_without_fabrication(self):
        from types import SimpleNamespace
        from msplatform.execution import owner
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            context = self._context(root)
            receipt = dict(observation=None, error=dict(message="ORIGINAL_PROCESS_FAILURE", data=dict(
                observed_process_exit_confirmed=True, observed_process_returncode=7,
                observed_process_id=123, observed_process_started_at_utc_ticks=456)),
                host_release=dict(inherited=False, token="fixture-owned-release",
                    result=dict(status="released", token="fixture-owned-release"), error=None))
            def action(session):
                session.run_process("fixture", executable=Path(sys.executable), arguments=["-V"],
                    role="GATE", stage="software_tests", limits=None)
            arguments = self._arguments(root, action)
            arguments["expected_operation_ids"] = ["fixture"]
            arguments["completion_api"] = lambda: SimpleNamespace(recoverable_batch_logs=lambda _root: set())
            policy = self._policy()
            with patch.dict(os.environ, {"MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN": ""}), patch(
                    "msplatform.execution.capacity_policy.load_capacity_policy", return_value=policy), patch(
                    "msplatform.execution.run_session.run_observed_process",
                    side_effect=ProcessExecutionError("ORIGINAL_PROCESS_FAILURE", receipt)):
                with self.assertRaisesRegex(ProcessExecutionError, "ORIGINAL_PROCESS_FAILURE"):
                    owner.run_managed_stage(context, **arguments)
            result = json.loads(self._result_path(root, arguments["run_id"]).read_text())
            self.assertEqual(result["stage"], "complete")
            completion = json.loads((Path(result["run_directory"]) / "results/execution_completion.json").read_text())
            self.assertEqual(completion["writer_completion"]["operations"][0]["observation"], dict(
                exit_confirmed=True, returncode=7, process_id=123, process_started_at_utc_ticks=456))
