"""Fail-closed typed GUI replay admission and retired-route checks; no native solver."""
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
from msplatform.applications import ip_gui_replay as gui_replay
from msplatform.inputs.ip_gui_replay import IonProcessorGuiPrepareRequest, IonProcessorGuiFinalizeRequest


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
                gui_replay.prepare_gui_replay(IonProcessorGuiPrepareRequest(self.source),
                    context=self.context, artifact_store=self.store,
                    run_id="20261128_120000__test__simion__gui-missing")
            owner.assert_not_called()
        self.assertEqual(list(self.source.iterdir()), [])

    def test_finalize_external_replay_rejected_before_allocation(self) -> None:
        with patch.object(gui_replay, "standalone_native_store") as owner:
            with self.assertRaisesRegex(ValueError, "existing same-Store prepared stage"):
                gui_replay.finalize_gui_replay(IonProcessorGuiFinalizeRequest(self.source),
                    context=self.context, artifact_store=self.store,
                    run_id="20261128_120000__test__simion__gui-final")
            owner.assert_not_called()
        self.assertEqual(list(self.source.iterdir()), [])

    def test_registered_finalize_missing_plan_rejected_before_allocation(self) -> None:
        prepared_id = "20261128_120000__test__simion__gui-prepared"
        with self.store.inplace_asset("native_stage", "controlled-gui-missing-plan", run_id=prepared_id) as (
                _, asset, _, seal):
            source = asset / "runs" / prepared_id
            source.mkdir(parents=True)
            manifest = source / "run_manifest.json"
            original = json.dumps(dict(project="ion_processor", status="success", outputs=[]))
            manifest.write_text(original, encoding="utf-8")
            seal()
        with patch.object(gui_replay, "standalone_native_store") as owner:
            with self.assertRaisesRegex(ValueError, "bound input: .*gui_replay_plan.json"):
                gui_replay.finalize_gui_replay(IonProcessorGuiFinalizeRequest(source),
                    context=self.context, artifact_store=self.store,
                    run_id="20261128_120000__test__simion__gui-final")
            owner.assert_not_called()
        self.assertEqual(manifest.read_text(encoding="utf-8"), original)

    def test_foreign_or_incomplete_manifest_rejected_without_new_files(self) -> None:
        manifest = self.source / "run_manifest.json"
        for project, status in (("another_project", "success"), ("ion_processor", "checkpoint")):
            with self.subTest(project=project, status=status):
                original = json.dumps({"project": project, "status": status})
                manifest.write_text(original, encoding="utf-8")
                with patch.object(gui_replay, "standalone_native_store") as owner:
                    with self.assertRaisesRegex(ValueError, "terminal Ion Processor run"):
                        gui_replay.prepare_gui_replay(IonProcessorGuiPrepareRequest(self.source),
                            context=self.context, artifact_store=self.store,
                            run_id="20261128_120000__test__simion__gui-foreign")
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
        self.assertFalse((PROJECT.parents[1] / "workflows/ion_processor/gui_replay.py").exists())
        self.assertFalse((PROJECT.parents[1] / "backends/simion/ip_gui_replay.py").exists())
        self.assertFalse((PROJECT.parents[1] / "results/ip_gui_replay.py").exists())
        self.assertFalse(hasattr(gui_replay, "recover_gui_stage"))
        self.assertFalse(hasattr(gui_replay, "recover_gui_publication"))

    def test_selected_code_is_held_and_frozen_with_exact_manifest_records(self) -> None:
        from contextlib import ExitStack
        from types import SimpleNamespace
        from msplatform.io.manifest_records import file_record
        target = Path(self.temporary.name) / "code-copy"
        target.mkdir()
        inputs = {}
        canonical_paths = []
        def canonical(path):
            canonical_paths.append(path)
            return path.resolve(strict=True)
        session = SimpleNamespace(input_dir=target,
            declare_file=lambda path, role: path, canonical_path=canonical,
            add_input=lambda name, record: inputs.update({name: record}))
        with ExitStack() as held:
            records = gui_replay._guard_gui_code(held)
            self.assertEqual(set(records), {"request", "native_wire", "event_codec", "particle_state_codec",
                                            "comparison", "frozen_runtime", "population", "sample_codec"})
            gui_replay._freeze_gui_code(session, records)
            for name, record in records.items():
                copied = inputs["gui_code_" + name]
                self.assertEqual(file_record(Path(copied["path"]))["sha256"], record["sha256"])
                self.assertEqual(copied["bytes"], record["bytes"])
                self.assertEqual(Path(copied["path"]).read_bytes(), Path(record["path"]).read_bytes())
            self.assertEqual(len(canonical_paths), len(records))
            inputs.clear()
            with patch.object(gui_replay, "freeze_file", return_value={"bytes": -1, "sha256": "wrong"}):
                with self.assertRaisesRegex(ValueError, "Frozen GUI code differs"):
                    gui_replay._freeze_gui_code(session, records)
            self.assertEqual(inputs, {})

    def test_public_calculate_selects_the_actual_gui_application(self) -> None:
        from msplatform.compute.api import calculate
        for request, name in ((IonProcessorGuiPrepareRequest(self.source), "prepare_gui_replay"),
                              (IonProcessorGuiFinalizeRequest(self.source), "finalize_gui_replay")):
            with self.subTest(operation=name), patch.object(gui_replay, name,
                    return_value={"status": "success"}) as operation:
                self.assertEqual(calculate(request, context=self.context,
                    artifact_store=self.store, run_id="controlled-no-launch"), {"status": "success"})
                operation.assert_called_once_with(request, context=self.context,
                    artifact_store=self.store, run_id="controlled-no-launch")

    def test_typed_requests_refuse_ambiguous_values_before_admission(self) -> None:
        for count in (0, 3, True, 1.0):
            with self.subTest(count=count), self.assertRaises(ValueError):
                IonProcessorGuiPrepareRequest(self.source, count)
        for flag in (1, "true", None):
            with self.subTest(flag=flag), self.assertRaises(TypeError):
                IonProcessorGuiFinalizeRequest(self.source, flag)
        self.assertEqual(IonProcessorGuiPrepareRequest(self.source).repeat_fly_count, 1)
        self.assertIs(IonProcessorGuiFinalizeRequest(self.source).manual_gui_confirmed, False)
        with patch.object(gui_replay, "standalone_native_store") as owner:
            with self.assertRaisesRegex(TypeError, "IonProcessorGuiPrepareRequest"):
                gui_replay.prepare_gui_replay({}, context=self.context, artifact_store=self.store, run_id="invalid")
            with self.assertRaisesRegex(TypeError, "IonProcessorGuiFinalizeRequest"):
                gui_replay.finalize_gui_replay({}, context=self.context, artifact_store=self.store, run_id="invalid")
            owner.assert_not_called()


if __name__ == "__main__":
    unittest.main()
