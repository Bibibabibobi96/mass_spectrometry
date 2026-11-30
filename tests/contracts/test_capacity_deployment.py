"""Deployment policy identity and current Store admission/replay contracts."""
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from msplatform.execution import capacity_policy
from msplatform.execution import owner
from msplatform.execution.context import load_environment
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
        value = dict(capacity_policy.load_capacity_policy(), target_gib=1, minimum_free_gib=reserve)
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def test_default_identity_and_saved_environment_explicit_path(self):
        self.assertEqual(capacity_policy.load_capacity_policy()["minimum_free_gib"], 295)
        self.assertEqual(capacity_policy.load_capacity_policy()["target_gib"], 700)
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
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            helper = runtime.NormalOwnerTests()
            path = self.policy(root)
            context = replace(helper._context(root), capacity_policy_path=path)
            args = helper._arguments(root, declared_action)
            args["action_record"] = file_record(Path(__file__), "required_evidence")
            store = args["artifact_store"]
            with patch.object(store, "reserve", wraps=store.reserve) as reserve:
                result = owner.run_managed_stage(context, **args)
            self.assertGreaterEqual(reserve.call_count, 1)
            with store._db() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM reservations").fetchone()[0], 0)
            stage = Path(result["run_directory"])
            captured = json.loads((stage / "logs/capacity_session.json").read_text())
            self.assertEqual(captured["capacity_policy"]["snapshot"]["minimum_free_gib"], 0)
            frozen = stage / "inputs/capacity_policy.json"
            self.assertEqual(Path(captured["capacity_policy"]["frozen_record"]["path"]), frozen)
            policy_bytes = path.read_bytes()
            frozen_bytes = frozen.read_bytes()
            self.assertEqual(json.loads(frozen_bytes), captured["capacity_policy"]["snapshot"])
            source_record = captured["capacity_policy"]["source_record"]
            self.assertEqual(source_record["bytes"], len(policy_bytes))
            self.assertEqual(source_record["sha256"], hashlib.sha256(policy_bytes).hexdigest().upper())
            frozen_record = captured["capacity_policy"]["frozen_record"]
            self.assertEqual(frozen_record["bytes"], len(frozen_bytes))
            self.assertEqual(frozen_record["sha256"], hashlib.sha256(frozen_bytes).hexdigest().upper())
            run_config = json.loads((stage / "run_config.json").read_text())
            self.assertNotIn("capacity_ledger_lifecycle", run_config)
            self.assertEqual(run_config["paths"]["artifact_root"], str(store.root))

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

    def test_owner_cold_import_excludes_retired_startup_and_maintenance(self):
        code = """
import sys
from msplatform.execution import owner
assert 'msplatform.execution.capacity_policy' in sys.modules
for name in (
    'msplatform.execution.capacity_admission',
    'msplatform.execution.reconcile_artifact_capacity',
    'msplatform.execution.capacity_maintenance',
):
    assert name not in sys.modules, name
"""
        completed = subprocess.run(
            [sys.executable, "-B", "-c", code],
            cwd=Path(__file__).resolve().parents[2],
            capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)

    def test_invalid_selected_policy_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.json"
            path.write_text('{"schema_version": 2}', encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "fields differ"):
                capacity_policy.capture_capacity_policy(path)
