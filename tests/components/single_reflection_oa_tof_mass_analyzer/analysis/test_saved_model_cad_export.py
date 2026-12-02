"""Inert native boundary checks for saved-model CAD under an injected owner."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from msplatform.adapters.solidworks.saved_comsol_model import (
    EXPORT_SOURCES, SavedModelCadExportRequest, export_saved_model,
)
from msplatform.io.manifest_records import file_record
from msplatform.workflows.oa_candidate.candidate_source_closure import freeze_candidate_source_closure

REPO = Path(__file__).resolve().parents[4]


class SavedModelCadExportTests(unittest.TestCase):
    def prepare(self, root):
        closure = freeze_candidate_source_closure(root / "code", root / "artifacts",
            Path(sys.executable), science_root=REPO)
        code = Path(closure["code_root"])
        records = {row["source_id"]: dict(row, path=str(code / row["source_id"])) for row in closure["sources"]}
        model = root / "inert.mph"
        model.write_bytes(b"inert saved-model fixture; never sent to a solver")
        request = SavedModelCadExportRequest(file_record(model, "solver_native_binary"),
            root / "cad", root / "artifacts", Path(sys.executable))
        kwargs = dict(source_root=code, source_records=records, host_context={"fixture": "existing owner"},
            run_id="inert-cad", execution_directory=root, task_path=root / "inputs/export.m",
            report_path=root / "logs/report.txt", completion_path=root / "logs/completion.json",
            log_path=root / "logs/launcher.log")
        return request, kwargs

    def test_existing_owner_consumes_actual_task_and_retains_native_role_and_source_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            request, kwargs = self.prepare(root)
            model_bytes = Path(request.model_record["path"]).read_bytes()
            calls = []
            def inert_native_action(command, log, completion, role, environment):
                calls.append((command, log, completion, role, environment))
                task = Path(command[command.index("-TaskScript") + 1])
                actual = task.read_text(encoding="utf-8")
                self.assertEqual(actual.splitlines()[1],
                    "ms_export_oatof_to_solidworks(string(getenv('OATOF_CANDIDATE_MODEL_PATH')),"
                    "string(getenv('OATOF_CANDIDATE_CAD_DIR')),false,"
                    "ArtifactRoot=string(getenv('OATOF_CANDIDATE_ARTIFACT_ROOT')),"
                    "CompletionReportPath=string(getenv('COMSOL_BOOTSTRAP_REPORT')));")
                self.assertIn(str(kwargs["source_root"] / "src/msplatform/adapters/solidworks/resources"), actual)
                self.assertEqual(json.loads(command[command.index("-HostContextJson") + 1]), kwargs["host_context"])
                self.assertEqual(role, "comsol_launcher_completion")
                self.assertEqual(environment["OATOF_CANDIDATE_MODEL_PATH"], request.model_record["path"])
                for protected in (Path(request.model_record["path"]), task):
                    with self.assertRaises(PermissionError):
                        protected.write_bytes(b"cannot replace guarded inputs")
                # This is deliberately an inert callback, not a CAD/native result.
                request.output_dir.mkdir()
                (request.output_dir / "oaTOF_solidworks_export_report.json").write_text("{}")
                kwargs["report_path"].parent.mkdir()
                kwargs["report_path"].write_text("STATUS=PASS\n")
            with mock.patch("msplatform.execution.owner.run_managed_stage", side_effect=AssertionError("second owner")):
                result = export_saved_model(request, **kwargs, run_command=inert_native_action)
            self.assertEqual(len(calls), 1)
            self.assertEqual(result["report"], str(kwargs["report_path"]))
            self.assertEqual(Path(request.model_record["path"]).read_bytes(), model_bytes)
            exporter = (kwargs["source_root"] / EXPORT_SOURCES[1]).read_text()
            self.assertLess(exporter.index("fwrite(fid, jsonencode(result)"), exporter.index("sw = result.solidWorks"))
            for check in ("startsWith(string(sw.solidWorksRevision), '30.')",
                          "sw.partCount == sw.assembly.componentCount",
                          "sw.assembly.saveErrors == 0 && sw.assembly.saveWarnings == 0"):
                self.assertIn(check, exporter)
            self.assertIn("MODEL=%s\\nOUTPUT_DIR=%s\\nASSEMBLY=%s\\nCOMPONENTS=%d\\nSTATUS=PASS\\n", exporter)

    def test_missing_rebound_or_changed_frozen_sources_fail_before_owner_callback(self):
        with tempfile.TemporaryDirectory() as directory:
            request, kwargs = self.prepare(Path(directory))
            original = kwargs["source_records"]
            callback = mock.Mock()
            missing = dict(original)
            del missing[EXPORT_SOURCES[3]]
            with self.assertRaisesRegex(ValueError, "lacks frozen sources"):
                export_saved_model(request, **dict(kwargs, source_records=missing), run_command=callback)
            rebound = copy.deepcopy(original)
            rebound[EXPORT_SOURCES[3]]["path"] = request.model_record["path"]
            with self.assertRaisesRegex(ValueError, "differs from its frozen root"):
                export_saved_model(request, **dict(kwargs, source_records=rebound), run_command=callback)
            manifest = kwargs["source_root"] / EXPORT_SOURCES[3]
            manifest.write_bytes(manifest.read_bytes() + b"\n% changed\n")
            with self.assertRaisesRegex(ValueError, "byte count"):
                export_saved_model(request, **kwargs, run_command=callback)
            callback.assert_not_called()
            self.assertFalse(kwargs["task_path"].exists())

    def test_actual_owner_failure_is_not_rewritten_or_retried(self):
        with tempfile.TemporaryDirectory() as directory:
            request, kwargs = self.prepare(Path(directory))
            failure = RuntimeError("unknown native stop; retain owner protection")
            callback = mock.Mock(side_effect=failure)
            with self.assertRaises(RuntimeError) as caught:
                export_saved_model(request, **kwargs, run_command=callback)
            self.assertIs(caught.exception, failure)
            callback.assert_called_once()
            self.assertFalse(request.output_dir.exists())
