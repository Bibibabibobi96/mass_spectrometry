"""Real SQLite controls and terminal receipts, with an inert process bridge."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from msplatform.contracts.native_process_receipt import validate_writer_completion
from msplatform.execution import owner, processes
from msplatform.execution.capacity_policy import load_capacity_policy
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.context import ExecutionContext
from msplatform.execution.native_artifact_controls import protect_native_source_claims
from msplatform.execution.native_source_guard import guard_ready_store_evidence, guard_scientific_store_evidence
from msplatform.execution.resources import resource_path
from msplatform.io.manifest_records import file_record, verify_record
from msplatform.storage import ArtifactStore
from tests.repository.test_native_artifact_controls import _host

PARENT = "20261206_140000__test__python__outer"
CHILD = PARENT + "-child"


@contextmanager
def _hold_bytes(path, *, expected_bytes, expected_sha256):
    # Portable fixture checks actual immutable bytes, not Windows file handles.
    verify_record("inert exact record", {
        "path": str(path), "bytes": expected_bytes, "sha256": expected_sha256,
    })
    yield


class NativeStageWriterAttributionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.store = ArtifactStore(self.root / "store")
        self.host = self.root / "native-host.sqlite"
        self.capacity = self.root / "capacity.json"
        self.capacity.write_text(json.dumps(dict(load_capacity_policy(), target_gib=1, minimum_free_gib=0)),
                                 encoding="utf-8")
        self.context = ExecutionContext(workspace=self.root, python_executable=Path(sys.executable).absolute(),
            powershell_executable=Path(sys.executable).absolute(), tools={}, host_state_path=self.host,
            policy_path=resource_path("host_resource_policy.json"), capacity_policy_path=self.capacity)
        self.bridges = []

    def _bind(self, scope, request, resource_name, stage_writer):
        bind = dict(host_state_path=self.host, host_token="fixture-token", host_owner={"pid": 7, "started": "123"},
                    claim_ids=scope["claim_ids"], reservation_ids=scope["reservation_ids"])
        if resource_name == "batch_process_owner.ps1":
            names = tuple(spec["operation_id"] for spec in request["specifications"])
            return self.store.bind_native_group_controls(scope["run_id"], operation_ids=names,
                                                         stage_writer=stage_writer, **bind), names, True
        name = request["native_artifact_operation_id"]
        return self.store.bind_native_controls(scope["run_id"], operation_id=name,
                                              stage_writer=stage_writer, **bind), (name,), False

    def _bridge(self, _context, request, scope, _interpret, resource_name, *, stage_writer=None):
        self.assertIsNotNone(stage_writer)
        self.assertEqual(stage_writer[0], request["run_id"])
        self.assertIn(stage_writer[1], scope["claim_ids"])
        _host(self.host, roots=[{"pid": 19, "started": "124"}, {"pid": 20, "started": "125"}])
        wrong = next(claim for claim in scope["claim_ids"] if claim != stage_writer[1])
        with self.assertRaisesRegex(ValueError, "stage writer claim or run identity differs"):
            self._bind(scope, request, resource_name, (stage_writer[0], wrong, stage_writer[2]))
        binding, names, group = self._bind(scope, request, resource_name, stage_writer)
        with self.assertRaisesRegex(ValueError, "already bound"):
            # Attribution is not permission to overlap a real held reservation.
            self._bind(scope, request, resource_name, stage_writer)
        observations = {}
        operations = []
        release = dict(inherited=False, token="fixture-token", error=None,
                       result=dict(status="released", token="fixture-token"))
        for index, name in enumerate(names):
            pid, birth = 19 + index, 124 + index
            if group:
                self.store.record_native_group_worker(binding, name, process_id=pid, started_at_utc_ticks=birth)
            else:
                self.store.record_native_worker(binding, process_id=pid, started_at_utc_ticks=birth)
            observations[name] = dict(exit_code=0, root_process_id=pid, root_process_started_at_utc_ticks=birth)
            operations.append(dict(operation_id=name, resource_release_id="inert", observation=dict(
                exit_confirmed=True, returncode=0, process_id=pid, process_started_at_utc_ticks=birth)))
            if group:
                operations[-1]["attempt"] = 1
        releases = [dict(release_id="inert", completion_receipt=dict(host_release=release))]
        _host(self.host, present=False)
        completion = dict(writers_stopped=True, operations=operations, resource_releases=releases)
        if group:
            self.store.complete_native_group_controls(binding, completion=dict(completion, not_started=[]))
        else:
            validate_writer_completion(writers_stopped=True, expected_operation_ids=names,
                                       operations=operations, resource_releases=releases)
            self.store.complete_native_controls(binding, completion=completion)
        self.bridges.append((binding, stage_writer, scope["reservation_ids"]))
        receipt = dict(error=None, host_release=release)
        return (dict(receipt, observations=observations, not_started=[]) if group
                else dict(receipt, observation=observations[names[0]]))

    def _stage(self, run_id, operations, action):
        budget = file_record(self.capacity, "required_evidence")
        return owner.run_managed_stage(self.context, artifact_store=self.store,
            descriptor=dict(project="instrument_assembly", mode="writer_attribution", software=[]),
            run_id=run_id, payload={}, committed_new_bytes=128 * 1024, commitment_inputs=[budget],
            retention={"policy_version": 1, "class": "compact", "reason": None},
            expected_operation_ids=operations, operation_dependencies={}, action=action,
            action_record=file_record(Path(__file__), "required_evidence"),
            completion_api=no_particle_batch_completion_api)

    def test_nested_single_and_group_only_own_exact_operations(self):
        for parent_operations in (("parent",), ()):
            with self.subTest(parent_operations=parent_operations):
                # Fresh independent catalog for the scientific/no-operation case.
                self.bridges.clear()
                self.store = ArtifactStore(self.root / ("store-native" if parent_operations else "store-science"))
                records = {}
                def leaf(session):
                    specs = [dict(operation_id=name, executable=self.context.python_executable,
                                  arguments=["-c", "pass"], scheduler_batch={}) for name in ("left", "right")]
                    session.run_process_group(specs, dispatch_plan={"role": "simion_repository_dispatch_plan"},
                                              group_id="fixture", role="GATE", stage="software_tests")
                    local = session.declare_file(session.artifact_run_dir/'windows/local/summary.json',
                                                 'required_evidence')
                    local.parent.mkdir(parents=True)
                    local.write_text('{"status":"success","run_id":"local-window"}', encoding='utf-8')
                    return dict(self._result(), output_paths=[local])
                def outer(session):
                    records["child"] = self._stage(CHILD, ("left", "right"), leaf)["manifest"]
                    if parent_operations:
                        session.run_process("parent", executable=self.context.python_executable,
                                            arguments=["-c", "pass"], role="GATE", stage="software_tests", limits=None)
                    return self._result()
                source = self.store.new_work()
                (source / "source.txt").write_bytes(b"held")
                asset = self.store.put_asset("source_fixture", "held-dependency", source)
                with (
                    patch.dict(os.environ, {"MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN": ""}),
                    patch.object(owner, "path_capacity", return_value={"legacy_windows_compatible": True}),
                    patch.object(processes, "_invoke_native_artifact_owner", side_effect=self._bridge),
                    patch("msplatform.execution.native_source_guard.guarded_file_identity", _hold_bytes),
                    owner.standalone_native_store(self.store, task_key="writer-test", budget=1024**2) as scope,
                    self.store.claim_token(asset) as (dependency_claim, _),
                    protect_native_source_claims(self.store, (dependency_claim,)),
                ):
                    parent = self._stage(PARENT, parent_operations, outer)["manifest"]
                    with guard_ready_store_evidence(self.store, records["child"]) as (manifest, _):
                        self.assertEqual(manifest["run_id"], CHILD)
                    guard = guard_ready_store_evidence if parent_operations else guard_scientific_store_evidence
                    with guard(self.store, parent) as (manifest, _):
                        self.assertEqual(manifest["run_id"], PARENT)
                    child_binding, child_marker, reserved = self.bridges[0]
                    with self.store._db() as db:
                        parent_asset = self.store.native_run_status(PARENT)["path"].name
                        parent_claim = db.execute("SELECT work FROM assets WHERE id=?", (parent_asset,)).fetchone()[0][8:]
                        held = set(db.execute("SELECT kind,control_id FROM native_binding_controls WHERE binding_id=?",
                                              (child_binding,)))
                    self.assertEqual(held, {("stage_writer", child_marker[1]), ("claim", parent_claim),
                                           ("claim", dependency_claim), ("reservation", reserved[0])})
                    if parent_operations:
                        self.assertEqual(self.bridges[1][2], reserved)
                    with self.store._transaction() as db:
                        db.execute("UPDATE native_bindings SET state='active' WHERE id=?", (child_binding,))
                    try:
                        with self.assertRaises(ValueError), guard(self.store, parent):
                            self.fail("ancestor with unknown child writer admitted")
                    finally:
                        with self.store._transaction() as db:
                            db.execute("UPDATE native_bindings SET state='complete' WHERE id=?", (child_binding,))
                    # Emulate an old unmarked nested catalog; do not guess ownership.
                    with self.store._transaction() as db:
                        db.execute("UPDATE native_binding_controls SET kind='claim' WHERE binding_id=? AND kind='stage_writer'",
                                   (child_binding,))
                    with guard_ready_store_evidence(self.store, records["child"]) as (manifest, _):
                        self.assertEqual(manifest["run_id"], CHILD)  # Exact legacy writer remains readable.
                    with self.assertRaises(ValueError), guard(self.store, parent):
                        self.fail("legacy provenance ambiguity admitted")
                    scope["reported_status"] = "failed"

    @staticmethod
    def _result():
        return dict(status="success", summary={}, output_paths=[], required_output_paths=[],
                    retention_preserve_paths=[], manifest_extra_fields={})

    def test_caught_stopped_failure_does_not_poison_successful_sibling_publication(self):
        from contextlib import nullcontext
        from msplatform.execution.native_source_guard import guard_stopped_store_evidence

        first_id, failure_id, last_id = (PARENT + "-first", PARENT + "-failure", PARENT + "-last")
        original = RuntimeError("original stopped sibling failure")

        def failed(_session):
            raise original

        with (
            patch.object(owner, "path_capacity", return_value={"legacy_windows_compatible": True}),
            (nullcontext() if os.name == "nt" else
             patch("msplatform.execution.native_source_guard.guarded_file_identity", _hold_bytes)),
        ):
            with owner.standalone_native_store(self.store, task_key="caught-sibling", budget=1024**2) as scope:
                self._stage(first_id, (), lambda _: self._result())
                with self.assertRaises(RuntimeError) as caught:
                    self._stage(failure_id, (), failed)
                self.assertIs(caught.exception, original)
                self._stage(last_id, (), lambda _: self._result())
                first, failure, last = (self.store.native_run_status(rid) for rid in (first_id, failure_id, last_id))
            self.assertEqual(scope["produced"], [asset["asset_id"] for asset in (first, failure, last)])
            parent = self.store.inspect_run(scope["parent_run_id"])
            receipt = json.loads((parent / "run_manifest.json").read_bytes())
            self.assertEqual(receipt["execution_status"], "succeeded")
            self.assertCountEqual(receipt["required_assets"], [first["asset_id"], last["asset_id"]])
            parent_evidence = json.loads((parent / f"native-result-{failure_id}.json").read_bytes())
            self.assertEqual(parent_evidence["status"], "failed")
            self.assertEqual(parent_evidence["exception"]["message"], str(original))
            self.assertEqual(failure["state"], "failed")
            with guard_stopped_store_evidence(self.store, parent_evidence["manifest"]) as (manifest, _):
                self.assertEqual((manifest["run_id"], manifest["status"]), (failure_id, "failed"))

    def test_caught_unknown_writer_or_unsealed_failure_still_blocks_parent(self):
        for kind in ("unknown", "unsealed", "explicit"):
            with self.subTest(kind=kind):
                failure_id = PARENT + "-" + kind
                original = RuntimeError("original " + kind + " action failure")
                scratch = []

                def fail_seal(**_kwargs):
                    raise OSError("incomplete terminal seal")

                def failed(session):
                    if kind == "unknown":
                        work = session.native_work_directory()
                        (work / "vendor-live").write_bytes(b"preserve")
                        scratch.append(work)
                        session.mark_native_work_writer_uncertain(True)
                    if kind == "unsealed":
                        session._store_seal = fail_seal
                    raise original

                with patch.object(owner, "path_capacity", return_value={"legacy_windows_compatible": True}):
                    with self.assertRaises(KeyError) as blocked:
                        with owner.standalone_native_store(self.store, task_key=kind, budget=1024**2) as scope:
                            with self.assertRaises(RuntimeError) as caught:
                                self._stage(failure_id, (), failed)
                            self.assertIs(caught.exception, original)
                            failure = self.store.native_run_status(failure_id)
                            if kind == "explicit":
                                scope["required_source_assets"].add(failure["asset_id"])
                    self.assertEqual(blocked.exception.args, (failure["asset_id"],))
                    self.assertEqual(failure["state"], "failed" if kind == "explicit" else "publishing")
                    self.assertEqual(self.store.run_status(scope["parent_run_id"])["publication_status"], "unpublished")
                    if scratch:
                        self.assertEqual((scratch[0] / "vendor-live").read_bytes(), b"preserve")

    def test_propagated_stopped_error_still_fails_the_parent(self):
        original = RuntimeError("propagated child error")

        def failed(_session):
            raise original

        with patch.object(owner, "path_capacity", return_value={"legacy_windows_compatible": True}):
            with self.assertRaises(RuntimeError) as caught:
                with owner.standalone_native_store(self.store, task_key="propagated", budget=1024**2) as scope:
                    self._stage(PARENT + "-propagated", (), failed)
        self.assertIs(caught.exception, original)
        status = self.store.run_status(scope["parent_run_id"])
        self.assertEqual((status["execution_status"], status["publication_status"]), ("failed", "unpublished"))

    def test_group_terminal_recovery_replays_only_agreed_stopped_workers(self):
        for terminal_status in ("success", "failed"):
            with self.subTest(terminal_status=terminal_status):
                self.bridges.clear()
                self.store = ArtifactStore(self.root / f"recover-{terminal_status}")

                def interrupt_seal(**_kwargs):
                    raise OSError("seal interrupted")

                def action(session):
                    specs = [dict(operation_id=name, executable=self.context.python_executable,
                                  arguments=["-c", "pass"], scheduler_batch={}) for name in ("left", "right")]
                    session.run_process_group(specs, dispatch_plan={"role": "simion_repository_dispatch_plan"},
                                              group_id="fixture", role="GATE", stage="software_tests")
                    session._store_seal = interrupt_seal
                    if terminal_status == "failed":
                        raise RuntimeError("original action failure")
                    return self._result()

                source = self.store.new_work()
                (source / "source.txt").write_bytes(b"borrowed")
                asset = self.store.put_asset("source_fixture", "recovery-dependency", source)
                with (
                    self.store.claim_token(asset) as (dependency_claim, _),
                    patch.dict(os.environ, {"MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN": ""}),
                    patch.object(owner, "path_capacity", return_value={"legacy_windows_compatible": True}),
                    patch.object(processes, "_invoke_native_artifact_owner", side_effect=self._bridge) as bridge,
                    patch("msplatform.io.file_identity.guarded_file_identity", _hold_bytes),
                ):
                    error = (RuntimeError, "original action failure") if terminal_status == "failed" else (OSError, "seal interrupted")
                    with self.assertRaisesRegex(*error):
                        with (owner.standalone_native_store(self.store, task_key="recovery", budget=1024**2),
                              protect_native_source_claims(self.store, (dependency_claim,))):
                            self._stage(PARENT, ("left", "right"), action)
                    native = self.store.native_run_status(PARENT)
                    identity = Path(native["path"]).name
                    self.assertEqual(self.store.asset_status(identity)["state"], "publishing")
                    opts = dict(artifact_store=self.store, stage_asset_id=identity,
                                project="instrument_assembly", modes={"writer_attribution"})
                    request_path = Path(native["path"]) / "runs" / PARENT / "inputs/execution_request.json"
                    original_request = request_path.read_bytes()
                    wrong_root = json.loads(original_request)
                    wrong_root["paths"]["artifact_root"] = str(self.root / "different-store")
                    request_path.write_text(json.dumps(wrong_root), encoding="utf-8")
                    try:
                        with self.assertRaisesRegex(ValueError, "terminal identity differs"):
                            owner.recover_store_stage(self.context, **opts)
                    finally:
                        request_path.write_bytes(original_request)
                    binding = self.bridges[0][0]
                    with self.store._db() as db:
                        recorded = db.execute("SELECT completion FROM native_bindings WHERE id=?", (binding,)).fetchone()[0]
                    bad = json.loads(recorded)
                    bad["operations"][0]["observation"]["process_id"] += 1
                    with self.store._transaction() as db:
                        db.execute("UPDATE native_bindings SET completion=? WHERE id=?", (json.dumps(bad), binding))
                    with self.assertRaisesRegex(ValueError, "does not match the bound operation"):
                        owner.recover_store_stage(self.context, **opts)
                    self.assertEqual(self.store.asset_status(identity)["state"], "publishing")
                    wrong_exit = json.loads(recorded)
                    wrong_exit["operations"][1]["observation"]["returncode"] = 1
                    with self.store._transaction() as db:
                        db.execute("UPDATE native_bindings SET completion=? WHERE id=?", (json.dumps(wrong_exit), binding))
                    with self.assertRaisesRegex(ValueError, "native worker proof differs"):
                        owner.recover_store_stage(self.context, **opts)
                    with self.store._transaction() as db:
                        db.execute("UPDATE native_bindings SET completion=?,state='active' WHERE id=?",
                                   (recorded, binding))
                    with self.assertRaisesRegex(ValueError, "active native binding"):
                        owner.recover_store_stage(self.context, **opts)
                    with self.store._transaction() as db:
                        db.execute("UPDATE native_bindings SET state='complete' WHERE id=?", (binding,))
                    recovered = owner.recover_store_stage(self.context, **opts)
                    self.assertTrue(recovered["stage_recovered"])
                    self.assertEqual(recovered["stage"]["state"], "failed" if terminal_status == "failed" else "ready")
                    self.assertFalse(owner.recover_store_stage(self.context, **opts)["stage_recovered"])
                    bridge.assert_called_once()
