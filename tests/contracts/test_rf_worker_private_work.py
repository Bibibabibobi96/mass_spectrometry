"""The managed RF worker cannot publish private wires, even on failure."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.applications import rf_transport as rf_worker
from msplatform.io.manifest_records import file_record
from msplatform.storage import ArtifactStore


class WorkerPrivateWorkTests(unittest.TestCase):
    def test_receipt_controls_private_work_without_publishing_it(self):
        for status in ("success", "failed", "no-receipt", "escape", "modified-request"):
            with self.subTest(status=status), TemporaryDirectory() as temporary:
                top = Path(temporary)
                store = ArtifactStore(top / "store")
                run = top / "run"
                for name in ("inputs", "results", "logs"):
                    (run / name).mkdir(parents=True)
                cfg = run / "run_config.json"
                cfg.write_text('{"run_id":"rf","project":"rf","mode":"run","inputs":{},"parameters":{}}', encoding="utf-8")
                roles = {}

                def declare(path, role):
                    roles[str(path.resolve())] = role
                    if status == "modified-request" and path.name == "store_worker_completion.json":
                        request = run / "inputs/store_worker_request.json"
                        authored = request.read_bytes()
                        changed = authored.replace(b'"mode": "run"', b'"mode": "bad"')
                        self.assertNotEqual(changed, authored)
                        request.write_bytes(changed)
                    return path

                session = SimpleNamespace(
                    artifact_run_dir=run, run_dir=run, input_dir=run/"inputs", result_dir=run/"results",
                    log_dir=run/"logs", run_config=cfg, result_path=run/"results/result.json",
                    execution_request=run/"inputs/execution.json", artifact_root=store.root, project="rf",
                    mode="run", add_input=lambda *_: None, declare_file=declare, environment={}, file_roles=roles,
                    canonical_path=lambda path: Path(path).resolve(),
                    context=SimpleNamespace(workspace=top, execution_root=top, host_state_path=top/"host",
                                            python_executable=Path("python"), powershell_executable=Path("pwsh")),
                )
                observed = {"uncertain": False}
                session.native_work_directory = store.new_work
                session.mark_native_work_writer_uncertain = lambda pending: observed.update(uncertain=pending)
                session.account_store_growth = lambda _error: None

                def run_process(command, *, cwd, stdout, stderr, environment_overrides):
                    self.assertTrue(observed["uncertain"])
                    request = json.loads(Path(command[-1]).read_text(encoding="utf-8"))
                    native = Path(request["package"]["native_work"])
                    self.assertTrue(native.is_relative_to(store.root/"work"))
                    self.assertFalse(native.is_relative_to(run))
                    wire = native/"native.csv"
                    wire.write_text("vendor-only", encoding="utf-8")
                    observed["wire"] = wire
                    stdout.write_text("", encoding="utf-8")
                    stderr.write_text("", encoding="utf-8")
                    contribution = {}
                    if status == "success":
                        path = Path(request["package"]["configuration_contribution"])
                        path.write_text(json.dumps(dict(role="multipole_finite_comsol_analysis_config",
                            run_id="rf", inputs={}, provenance={}, parameters=dict(analysis_only=True,
                            reextract_from_model=False, runtime_profile_id="test", design_profile_id="test"))),
                            encoding="utf-8")
                        contribution["configuration_contribution"] = file_record(path, "required_evidence")
                    if status != "no-receipt":
                        (run/"results/store_worker_completion.json").write_text(json.dumps(dict(
                            schema_version=1, role="rf_store_worker_completion", run_id="rf",
                            status="failed" if status == "failed" else "success", summary={},
                            output_paths=[str(wire)] if status == "escape" else [],
                            required_output_paths=[], writer_completion={}, writers_stopped=True,
                            exception=None, **contribution,
                        )), encoding="utf-8")
                    return SimpleNamespace(returncode=int(status in {"failed", "no-receipt"})), None

                stage = top/"worker.ps1"
                stage.write_text("# synthetic stopped-worker integration check", encoding="utf-8")
                with patch.object(rf_worker, "current_managed_native_store", return_value={"store": store}), \
                        patch.object(rf_worker, "run_observed_process", side_effect=run_process):
                    kwargs = dict(script=stage, arguments={}, run_id="rf", input_paths=[],
                                  configuration_role="multipole_finite_comsol_analysis_config")
                    if status in {"success", "failed"}:
                        result = rf_worker._execute_worker(session, **kwargs)
                        self.assertEqual(result["status"], status)
                        self.assertFalse(observed["uncertain"])
                        self.assertTrue(observed["wire"].is_file())  # Shared owner cleans at finalization.
                    elif status == "no-receipt":
                        with self.assertRaisesRegex(RuntimeError, "failed with exit") as raised:
                            rf_worker._execute_worker(session, **kwargs)
                        self.assertNotIn(observed["wire"], raised.exception.failure_output_paths)
                        self.assertTrue(observed["uncertain"])
                        self.assertTrue(observed["wire"].is_file())
                    elif status == "modified-request":
                        with self.assertRaisesRegex(ValueError, "guarded file SHA-256 does not match"):
                            rf_worker._execute_worker(session, **kwargs)
                        self.assertNotIn("wire", observed)
                    else:
                        with self.assertRaisesRegex(ValueError, "cannot publish private"):
                            rf_worker._execute_worker(session, **kwargs)
                        self.assertTrue(observed["wire"].is_file())
                    self.assertFalse(list(run.rglob("*.csv")))
