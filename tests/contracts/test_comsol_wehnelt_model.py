"""Wehnelt public model wiring; every native observation here is explicitly inert."""
from msplatform.components.transverse_helical_filament_wehnelt_electron_gun import build_request
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from msplatform import cli
from msplatform.adapters.comsol import model_execution, wehnelt_model
from msplatform.applications import electron_source_models
from msplatform.io.file_identity import file_sha256
from tests.contracts.test_support.comsol_model import InertComsolSession

PROJECT = Path(__file__).resolve().parents[2] / "src/msplatform/components/transverse_helical_filament_wehnelt_electron_gun"


def inputs():
    return tuple(json.loads((PROJECT / "config" / name).read_text(encoding="utf-8"))
                 for name in ("baseline.json", "numerical_modes.json"))


class WehneltModelTests(unittest.TestCase):
    def test_request_preserves_editable_design_and_explicit_electron_inlet_count(self):
        baseline, modes = inputs()
        baseline["filament"]["temperature_K"] += 10
        original = copy.deepcopy((baseline, modes))
        resolved = build_request.resolve_wehnelt_build_request(baseline, modes,
            mode_id="build_only_smoke", evidence_particle_count=3)
        self.assertEqual(resolved["evidence"]["requested_particle_count"], 3)
        self.assertEqual(resolved["physical"]["particle"]["charge_state"], -1)
        self.assertEqual(resolved["physical"]["filament"]["temperature_K"], baseline["filament"]["temperature_K"])
        self.assertEqual((baseline, modes), original)
        with self.assertRaisesRegex(ValueError, "explicit particle count"):
            build_request.resolve_wehnelt_build_request(baseline, modes,
                mode_id="build_only_smoke", evidence_particle_count=None)
        with self.assertRaisesRegex(ValueError, "build_only"):
            build_request.resolve_wehnelt_build_request(baseline, modes,
                mode_id="functional_reference", evidence_particle_count=100)

    def test_three_saved_stages_use_same_owner_transport_and_separate_cold_process(self):
        with tempfile.TemporaryDirectory() as directory:
            session = InertComsolSession(Path(directory) / "run", model_relative_paths=wehnelt_model.NATIVE_MODEL.model_relative_paths)
            resolved = build_request.resolve_wehnelt_build_request(*inputs(),
                mode_id="build_only_smoke", evidence_particle_count=3)
            with patch("msplatform.io.manifest_records.file_sha256", wraps=file_sha256) as digest:
                result = model_execution.execute_unsolved_model(session, resolved=resolved,
                    limits={"explicit": 1}, spec=wehnelt_model.NATIVE_MODEL)
            models = [session.run_dir / name for name in wehnelt_model.NATIVE_MODEL.model_relative_paths]
            reads = [call.args[0] for call in digest.call_args_list if call.args[0] in models]
            self.assertCountEqual(reads, models * 2)
            self.assertEqual([row[0] for row in session.calls], ["build_model", "verify_model"])
            task = (session.input_dir / "build_model.m").read_text(encoding="utf-8")
            self.assertIn("result=build_wehnelt_model(", task)
            self.assertNotIn(".runAll", task)
            product = result["manifest_extra_fields"]["products"]["model"]
            self.assertEqual(product["kind"], "prepared_model")
            self.assertEqual(product["metadata"]["field_status"], "not_solved")
            self.assertEqual(product["metadata"]["scientific_qualification"], "not_granted")
            self.assertEqual([product["data"][key] for key in ("model_stage_1", "model_stage_2", "model")],
                             session.calls[1][1]["immutable_input_records"][-3:])
            self.assertEqual(len(session.calls[1][1]["immutable_input_records"]),
                             len(session.calls[0][1]["immutable_input_records"]) + 3)
            for path in session.run_dir.rglob("*"):
                if path.is_file() and path != session.run_config:
                    session.classify_file(path)

    def test_registered_entry_loads_context_and_explicit_store(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            baseline_path, modes_path = (root / "baseline.json", root / "numerical_modes.json")
            for path, document in zip((baseline_path, modes_path), inputs(), strict=True):
                path.write_text(json.dumps(document), encoding="utf-8")
            environment = root / "environment.json"
            workspace = root / "workspace"
            artifact_root = root / "store"
            context = object()
            product = Mock(reference={"product_id": "model"})
            with patch("msplatform.execution.context.load_environment", return_value=context) as load, \
                    patch("msplatform.storage.ArtifactStore") as store_type, \
                    patch.object(electron_source_models, "build_wehnelt_model", return_value=product) as operation, \
                    patch("builtins.print"):
                status = cli.main([
                    "wehnelt-build-only",
                    "--baseline", str(baseline_path), "--numerical-modes", str(modes_path),
                    "--particle-count", "1",
                    "--execution-environment", str(environment),
                    "--environment-profile", "local",
                    "--workspace", str(workspace),
                    "--artifact-root", str(artifact_root),
                ])
            self.assertEqual(status, 0)
            load.assert_called_once_with(environment.absolute(), workspace=workspace.absolute(), profile="local")
            store_type.assert_called_once_with(artifact_root.absolute())
            baseline, modes = inputs()
            operation.assert_called_once_with(
                baseline, modes, mode_id="build_only_smoke", evidence_particle_count=1,
                context=context, artifact_store=store_type.return_value,
            )

    def test_registered_entry_rejects_invalid_input_before_creating_store(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            baseline_path, modes_path = (root / "baseline.json", root / "numerical_modes.json")
            baseline_path.write_text("{}", encoding="utf-8")
            modes_path.write_text(json.dumps(inputs()[1]), encoding="utf-8")
            with patch("msplatform.execution.context.load_environment", return_value=object()), \
                    patch("msplatform.storage.ArtifactStore") as store_type, \
                    patch.object(electron_source_models, "build_wehnelt_model") as operation:
                with self.assertRaises(SystemExit) as caught:
                    cli.main([
                        "wehnelt-build-only", "--baseline", str(baseline_path), "--numerical-modes", str(modes_path),
                        "--particle-count", "1",
                        "--execution-environment", str(root / "environment.json"),
                        "--environment-profile", "local", "--workspace", str(root / "workspace"),
                        "--artifact-root", str(root / "store"),
                    ])
            self.assertEqual(caught.exception.code, 2)
            store_type.assert_not_called()
            operation.assert_not_called()

    def test_readback_cannot_rewrite_intermediate_stage_or_accept_solved_data(self):
        for failure, message in (("tamper_stage", "changed"), ("solved", "unsolved")):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as directory:
                session = InertComsolSession(Path(directory) / "run",
                    model_relative_paths=wehnelt_model.NATIVE_MODEL.model_relative_paths, failure=failure)
                resolved = build_request.resolve_wehnelt_build_request(*inputs(),
                    mode_id="build_only_smoke", evidence_particle_count=3)
                with self.assertRaisesRegex((ValueError, AssertionError), message):
                    model_execution.execute_unsolved_model(session, resolved=resolved,
                        limits={}, spec=wehnelt_model.NATIVE_MODEL)


if __name__ == "__main__":
    unittest.main()
