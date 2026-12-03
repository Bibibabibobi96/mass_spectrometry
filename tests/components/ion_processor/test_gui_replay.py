"""Fail-closed GUI replay entry and recovery adapter checks; no native solver."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

from msplatform.execution.context import ExecutionContext
from msplatform.execution.resources import resource_path
from msplatform.storage import ArtifactStore
from msplatform.workflows.ion_processor import gui_replay


PROJECT = Path(__file__).resolve().parents[3] / "src/msplatform/components/ion_processor"
RESOURCES = PROJECT.parents[1] / "adapters/simion/resources"


class GuiReplayEntrypointTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="ion_processor_gui_gate_test_")
        self.addCleanup(self.temporary.cleanup)
        self.source = Path(self.temporary.name) / "source"
        self.source.mkdir()
        self.store = ArtifactStore(Path(self.temporary.name) / "store")
        simion = Path(self.temporary.name) / "simion.exe"
        simion.write_bytes(b"inert identity; never launched")
        self.context = ExecutionContext(workspace=Path(self.temporary.name) / "workspace",
            python_executable=Path(sys.executable),
            powershell_executable=Path(shutil.which("pwsh") or sys.executable),
            tools={"simion": simion}, host_state_path=Path(self.temporary.name) / "host.sqlite3",
            policy_path=resource_path("host_resource_policy.json"),
            execution_root=Path(self.temporary.name) / "aliases")

    def test_missing_manifest_rejected_before_store_or_source_mutation(self) -> None:
        with patch.object(gui_replay, "standalone_native_store") as owner:
            with self.assertRaises(FileNotFoundError):
                gui_replay.prepare_gui_replay(context=self.context, artifact_store=self.store,
                    run_id="20261128_120000__test__simion__gui-missing", baseline_run=self.source)
            owner.assert_not_called()
        self.assertEqual(list(self.source.iterdir()), [])

    def test_finalize_missing_plan_rejected_before_allocation(self) -> None:
        with patch.object(gui_replay, "standalone_native_store") as owner:
            with self.assertRaisesRegex(ValueError, "plan is missing"):
                gui_replay.finalize_gui_replay(context=self.context, artifact_store=self.store,
                    replay_run=self.source, run_id="20261128_120000__test__simion__gui-final")
            owner.assert_not_called()
        self.assertEqual(list(self.source.iterdir()), [])

    def test_foreign_or_incomplete_manifest_rejected_without_new_files(self) -> None:
        manifest = self.source / "run_manifest.json"
        for project, status in (("another_project", "success"), ("ion_processor", "checkpoint")):
            with self.subTest(project=project, status=status):
                original = json.dumps({"project": project, "status": status})
                manifest.write_text(original, encoding="utf-8")
                with patch.object(gui_replay, "standalone_native_store") as owner:
                    with self.assertRaisesRegex(ValueError, "terminal Ion Processor run"):
                        gui_replay.prepare_gui_replay(context=self.context, artifact_store=self.store,
                            run_id="20261128_120000__test__simion__gui-foreign",
                            baseline_run=self.source)
                    owner.assert_not_called()
                self.assertEqual(manifest.read_text(encoding="utf-8"), original)
                self.assertEqual(list(self.source.iterdir()), [manifest])

    def test_old_entrypoints_and_bypass_routes_are_absent(self) -> None:
        self.assertFalse((RESOURCES / "ip_prepare_gui_replay.ps1").exists())
        self.assertFalse((RESOURCES / "ip_finalize_gui_replay.ps1").exists())
        native = (RESOURCES / "ip_gui_replay_native.ps1").read_text(encoding="utf-8")
        self.assertNotIn("run_capacity_lifecycle", native)
        self.assertNotIn("run_artifact_support", native)
        self.assertNotIn("Enter-ArtifactWorkflowCapacitySession", native)
        workflow = (PROJECT.parents[1] / "workflows/ion_processor/gui_replay.py").read_text(encoding="utf-8")
        self.assertNotIn("run_capacity_lifecycle", workflow)
        self.assertFalse((PROJECT.parents[1]/"workflows/ion_processor/functional.py").exists())
        functional = (PROJECT.parents[1]/"applications/ip_native_preparation.py").read_text(encoding="utf-8")
        self.assertNotIn('"prepare-replay"', functional)
        self.assertNotIn('"finalize-replay"', functional)

    def test_recovery_adapters_preserve_common_fail_closed_behavior(self) -> None:
        messages = ("active native binding prevents run publication recovery",
                    "run writer lock evidence is unavailable",
                    "interrupted publication payload is missing or modified",
                    "native writer is still active", "native Store stage run identity is unavailable",
                    "guarded file SHA-256 does not match")
        for message in messages:
            with self.subTest(message=message), patch.object(
                    gui_replay, "recover_store_stage", side_effect=ValueError(message)) as recover:
                with self.assertRaisesRegex(ValueError, message):
                    gui_replay.recover_gui_publication(artifact_store=self.store, store_run_id="store-run")
                recover.assert_called_once_with(None, artifact_store=self.store,
                    store_run_id="store-run", project=gui_replay.PROJECT, modes={gui_replay.MODE})
            with self.subTest(message=message), patch.object(
                    gui_replay, "recover_store_stage", side_effect=ValueError(message)) as recover:
                with self.assertRaisesRegex(ValueError, message):
                    gui_replay.recover_gui_stage(artifact_store=self.store,
                        native_stage_asset_id="native-stage", context=self.context)
                recover.assert_called_once_with(self.context, artifact_store=self.store,
                    stage_asset_id="native-stage", project=gui_replay.PROJECT, modes={gui_replay.MODE})
        for function, options in ((gui_replay.recover_gui_publication,
                                   dict(artifact_store=self.store, store_run_id="")),
                                  (gui_replay.recover_gui_stage,
                                   dict(artifact_store=self.store, native_stage_asset_id="",
                                        context=self.context))):
            with self.assertRaisesRegex(ValueError, "exact"):
                function(**options)


if __name__ == "__main__":
    unittest.main()
