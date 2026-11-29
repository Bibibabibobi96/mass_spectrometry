"""Deployment policy identity and current Store admission/replay contracts."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from msplatform.execution import capacity_protection as protection
from msplatform.execution import capacity_admission as admission, owner
from msplatform.execution.context import load_environment
from msplatform.execution.capacity_ledger import initialize_capacity_ledger
from msplatform.io.manifest_records import file_record
from tests.contracts import test_execution_runtime as runtime


def declared_action(session):
    path = session.declare_file(session.result_dir / "evidence.txt", "required_evidence")
    path.write_text("actual owner software evidence", encoding="utf-8")
    return dict(status="success", summary={}, output_paths=[str(path)], required_output_paths=[str(path)],
                retention_preserve_paths=[], manifest_extra_fields={})


class CapacityDeploymentTests(unittest.TestCase):
    def policy(self, root, reserve=0):
        path = root / "deployment-policy.json"
        value = dict(admission._capacity_policy(), target_gib=1, minimum_free_gib=reserve)
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def test_default_identity_and_saved_environment_explicit_path(self):
        self.assertEqual(admission._capacity_policy()["minimum_free_gib"], 295)
        self.assertEqual(admission._capacity_policy()["target_gib"], 700)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            base = runtime.NormalOwnerTests()._context(root)
            policy = self.policy(root)
            config = dict(schema_version=1, role="execution_environment",
                tools=dict(python=str(base.python_executable), powershell=str(base.powershell_executable)),
                policy=dict(host_state_path=str(base.host_state_path), capacity_policy_path=str(policy)),
                profiles=dict(local=dict(stage_policy_path=str(root / "stages.json"))))
            context = load_environment(config, workspace=base.workspace, profile="local")
            self.assertEqual(context.capacity_policy_path, policy)
            self.assertEqual(context.host_state_path, base.host_state_path)
            self.assertFalse(base.workspace.exists())
            self.assertFalse(base.host_state_path.exists())

    def test_store_owner_freezes_policy_and_completed_replay_never_reads_new_deployment(self):
        from msplatform.storage import ArtifactStore

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            helper = runtime.NormalOwnerTests()
            path = self.policy(root)
            context = replace(helper._context(root), capacity_policy_path=path)
            args = helper._arguments(root, declared_action)
            args["action_record"] = file_record(Path(__file__), "required_evidence")
            result = owner.run_managed_stage(context, **args)
            stage = Path(result["run_directory"])
            captured = json.loads((stage / "logs/capacity_session.json").read_text())
            self.assertEqual(captured["capacity_policy"]["snapshot"]["minimum_free_gib"], 0)
            self.assertEqual(Path(captured["capacity_policy"]["frozen_record"]["path"]), stage / "inputs/capacity_policy.json")

            store = ArtifactStore(root / "store")
            run, work = store.begin_run()
            (work / "payload").write_bytes(b"original evidence")
            with store.run_writer(run):
                store.mark_running(run)
                with patch("msplatform.storage.store.os.replace", side_effect=OSError("PUBLICATION_INTERRUPTED")):
                    with self.assertRaisesRegex(OSError, "PUBLICATION_INTERRUPTED"):
                        store.publish_run(work, run_id=run)
            path.write_text("now invalid deployment", encoding="utf-8")
            self.assertTrue(store.recover_run_publication(run))
            run_root = store.inspect_run(run)
            before = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in run_root.rglob("*") if p.is_file()}
            self.assertFalse(store.recover_run_publication(run))
            self.assertEqual(before, {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in run_root.rglob("*") if p.is_file()})

    def test_refresh_preserves_strict_explicit_renewal_and_immutable_closure_deadline(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            initialize_capacity_ledger(root, objects=[])
            started = datetime(2026, 1, 1, tzinfo=timezone.utc)
            created = protection.create_capacity_protection_lease(root, lease_id="bounded", owner="clock", ttl_seconds=60,
                protected_paths=[root / "protected"], closure_deadline_at_utc=(started + timedelta(seconds=60)).isoformat(), now=started)
            before = Path(created["path"]).read_bytes()
            with self.assertRaisesRegex(ValueError, "must extend its expiry"):
                protection.renew_capacity_protection_lease(root, lease_id="bounded", owner="clock", ttl_seconds=60, now=started)
            self.assertEqual(Path(created["path"]).read_bytes(), before)
            refreshed = protection.refresh_capacity_protection_lease(root, lease_id="bounded", owner="clock", ttl_seconds=60, now=started)
            self.assertEqual(refreshed["expires_at_utc"], created["expires_at_utc"])
            self.assertEqual(refreshed["closure_deadline_at_utc"], created["closure_deadline_at_utc"])
            with self.assertRaisesRegex(ValueError, "beyond its closure deadline"):
                protection.refresh_capacity_protection_lease(root, lease_id="bounded", owner="clock", ttl_seconds=60, now=started + timedelta(seconds=1))
            self.assertEqual(Path(created["path"]).read_bytes(), before)

    def test_invalid_selected_policy_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.json"
            path.write_text('{"schema_version": 2}', encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "fields differ"):
                admission.capture_capacity_policy(path)
