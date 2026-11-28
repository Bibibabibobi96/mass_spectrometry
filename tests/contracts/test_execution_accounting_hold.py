"""Installed owner parity for stopped-stage accounting; only inert Python children."""
from pathlib import Path
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

from msplatform.execution import owner
from msplatform.execution.capacity_admission import _capacity_policy
from msplatform.execution.capacity_ledger import load_capacity_ledger
from msplatform.execution.capacity_protection import load_capacity_protection_leases
from msplatform.execution.context import ExecutionContext
from msplatform.io.manifest_records import file_record
from msplatform.execution.resources import resource_path


@unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "Windows PowerShell required")
class ExecutionAccountingHoldTests(unittest.TestCase):
    def test_original_accounting_hold_survives_failed_finalization_without_recompute(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            context = ExecutionContext(workspace=root / "study", python_executable=Path(sys.executable),
                powershell_executable=Path(shutil.which("pwsh")), tools={},
                host_state_path=root / "private-host.sqlite3",
                policy_path=resource_path("host_resource_policy.json"))
            budget = root / "budget.json"
            budget.write_text('{"bytes":1048576}', encoding="utf-8")
            snapshots = {}
            calls = []

            def action(session):
                calls.append(session.run_id)
                session.run_process("inert", executable=Path(sys.executable),
                    arguments=["-c", "print('INERT_COMPLETED_ONCE')"], role="GATE",
                    stage="software_tests", limits=None)
                payload = session.declare_file(session.result_dir / "science.txt", "required_evidence")
                payload.write_bytes(b"INERT_OUTPUT_NOT_SOLVER_EVIDENCE")
                session.defer_capacity_finalization("STOPPED_STAGE_ACCOUNTING_FAILURE")
                session.defer_capacity_finalization("MUST_NOT_REPLACE_FIRST_REASON")
                lease = session.artifact_root / "platform/capacity_protection_leases" / (
                    session.capacity_session["lease_id"] + ".json")
                for path in (lease, session.artifact_run_dir / "run_manifest.json", payload,
                             session.artifact_run_dir / "logs/capacity_session.json"):
                    snapshots[path] = path.read_bytes()
                raise ValueError("ORIGINAL_SCIENTIFIC_FAILURE")

            policy = dict(_capacity_policy(), target_gib=1, minimum_free_gib=0)
            environment = dict(MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN="",
                MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID="",
                MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE="",
                MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH=str(context.host_state_path))
            with patch.dict(os.environ, environment), patch(
                    "msplatform.execution.capacity_admission._capacity_policy", return_value=policy):
                with self.assertRaisesRegex(ValueError, "ORIGINAL_SCIENTIFIC_FAILURE") as caught:
                    owner.run_managed_stage(context,
                        descriptor=dict(project="instrument_assembly", mode="accounting_fixture", software=[]),
                        run_id="20261104_120000__test__python__accounting-hold", payload={},
                        committed_new_bytes=1048576, commitment_inputs=[file_record(budget, "required_evidence")],
                        retention=dict(policy_version=1, **{"class": "solver_review"}, reason="inert accounting fixture"),
                        expected_operation_ids=["inert"], operation_dependencies={}, action=action,
                        action_record=file_record(Path(__file__), "required_evidence"))
                self.assertTrue(any("STOPPED_STAGE_ACCOUNTING_FAILURE" in note for note in caught.exception.__notes__))
                result_path = next((context.workspace / "artifacts").rglob("result.json"))
                result = json.loads(result_path.read_text())
                run = Path(result["run_directory"])
                completion_path = run / "results/execution_completion.json"
                completion_bytes = completion_path.read_bytes()
                completion = json.loads(completion_bytes)
                observation = completion["writer_completion"]["operations"][0]["observation"]
                self.assertTrue(observation["exit_confirmed"])
                self.assertEqual(observation["returncode"], 0)
                self.assertGreater(observation["process_id"], 0)
                self.assertGreater(observation["process_started_at_utc_ticks"], 0)
                result = json.loads(result_path.read_text())
                self.assertEqual(result["execution_status"], "capacity_accounting_deferred")
                self.assertEqual(result["resume_action"], "return_to_capacity_accounting_owner")
                self.assertTrue(result["writers_confirmed"])
                for key in ("lease_released", "capacity_finalized", "terminal_published"):
                    self.assertFalse(result[key])
                self.assertEqual(result["exception"]["message"], "ORIGINAL_SCIENTIFIC_FAILURE")
                self.assertIn("STOPPED_STAGE_ACCOUNTING_FAILURE", " ".join(result["secondary_errors"]))
                for path, original in snapshots.items():
                    self.assertEqual(path.read_bytes(), original, str(path))
                self.assertEqual(completion_path.read_bytes(), completion_bytes)
                self.assertFalse((run / "retention_actions.json").exists())
                self.assertEqual(calls, ["20261104_120000__test__python__accounting-hold"])
                protection = load_capacity_protection_leases(context.workspace / "artifacts")
                self.assertEqual(protection["committed_new_bytes"], 1048576)
                self.assertIn(run.resolve(), protection["protected_paths"])
                ledger = load_capacity_ledger(context.workspace / "artifacts")
                self.assertEqual([row["status"] for row in ledger["objects"]], ["writing"])
