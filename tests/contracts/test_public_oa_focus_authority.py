"""Public focus authority comes from the guarded original campaign and model."""
import base64
from contextlib import ExitStack
import copy
import os
from pathlib import Path
import tempfile
import unittest

from msplatform.io.file_identity import canonical_json_sha256
from msplatform.inputs.tracing_author import read_trace_author
from msplatform.applications.native_tracing import _guarded_focus_authority, compile_simion_model
from msplatform.inputs.native_trace_contract import validate_scientific_inputs
from tests.contracts.test_support.oa_focus_native_input import make_focus_native_input


class PublicOaFocusAuthorityTests(unittest.TestCase):
    def test_contrast_holds_canonical_source_before_new_stage(self):
        from contextlib import contextmanager, nullcontext
        from types import SimpleNamespace
        from unittest.mock import patch
        from msplatform.applications import oa_focus_field_contrast as owner
        from msplatform.inputs.oa_focus import hold_focus_source
        from msplatform.io.file_identity import file_sha256

        helper = Path(hold_focus_source.__code__.co_filename).resolve()
        source = Path(owner.__file__).resolve()
        request = SimpleNamespace(pa_build_manifest={}, native_flight_manifest={}, campaign={}, release_spec={})
        live = set()

        @contextmanager
        def held(path, *, expected_bytes, expected_sha256):
            self.assertEqual(path.stat().st_size, expected_bytes)
            self.assertEqual(file_sha256(path), expected_sha256)
            live.add(path)
            try:
                yield
            finally:
                live.remove(path)

        def launch(*args, **kwargs):
            self.assertIn(helper, live)
            self.assertIn(str(helper), {row["path"] for row in kwargs["commitment_inputs"]})
            return {"status": "success"}

        def fail_helper(path, **options):
            if path == helper:
                raise ValueError("helper source changed")
            return held(path, **options)

        with patch.object(owner, "read_stage_policy", return_value=(
                {"limits": {"transient_run_directory_bytes": 1, "wall_clock_seconds": 1}, "artifact_retention": {}},
                {"path": "policy"})), \
                patch.object(owner, "guard_store_manifests", return_value=nullcontext()), \
                patch.object(owner, "_admit", side_effect=lambda *_: (
                    source, source, source, source, [{"path": "component_focus_pa_plan.json"}])), \
                patch.object(owner, "_flight_analysis", return_value=(source, source)), \
                patch.object(owner, "_birth_projection", return_value={}), \
                patch.object(owner, "run_managed_stage", side_effect=launch) as stage:
            with patch("msplatform.inputs.oa_focus.guarded_file_identity", side_effect=held):
                self.assertEqual(owner.contrast_focus_fields(request, context=None, artifact_store=None,
                                                            run_id="fixture")["status"], "success")
            self.assertFalse(live)
            stage.reset_mock()
            with patch("msplatform.inputs.oa_focus.guarded_file_identity", side_effect=fail_helper):
                with self.assertRaisesRegex(ValueError, "helper source changed"):
                    owner.contrast_focus_fields(request, context=None, artifact_store=None, run_id="fixture")
            stage.assert_not_called()
            self.assertFalse(live)


    def test_exact_focus_source_rejects_relative_and_tampered_records(self):
        from msplatform.inputs.oa_focus import hold_focus_source
        from msplatform.io.manifest_records import file_record

        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory).resolve() / "campaign.json"
            source.write_bytes(b'{"phase": 0}')
            original = file_record(source)
            with ExitStack() as held:
                with self.assertRaisesRegex(ValueError, "requires an absolute recorded path"):
                    hold_focus_source(held, dict(original, path=source.name))
            source.write_bytes(b'{"phase": 1}')
            with ExitStack() as held:
                with self.assertRaisesRegex(AssertionError, "SHA-256 changed"):
                    hold_focus_source(held, original)

    @unittest.skipUnless(os.name == "nt", "Windows write exclusion required")
    def test_exact_focus_source_is_held_until_the_callers_scope_closes(self):
        from msplatform.inputs.oa_focus import hold_focus_source
        from msplatform.io.manifest_records import file_record

        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory).resolve() / "campaign.json"
            source.write_bytes(b'{}')
            original = file_record(source)
            with ExitStack() as held:
                self.assertEqual(hold_focus_source(held, original), source)
                with self.assertRaises(PermissionError):
                    source.write_bytes(b'should be blocked')
            source.write_bytes(b'{"released": true}')

    def test_guarded_projection_binds_campaign_contract_and_model(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            author, author_input, _ = make_focus_native_input(root)
            native_input = read_trace_author(author).to_dict()
            duplicate = copy.deepcopy(author_input)
            duplicate["release"] = copy.deepcopy(native_input["resolved_release"])
            with self.assertRaisesRegex(ValueError, "sole birth request"):
                validate_scientific_inputs(duplicate)
            frozen = root / "frozen"
            frozen.mkdir()
            campaign = frozen / "oa_focus_campaign.json"
            campaign.write_bytes(base64.b64decode(native_input["resource_snapshots"]["oa_focus_campaign.json"]["bytes_base64"]))
            model = compile_simion_model(native_input)
            with ExitStack() as stack:
                authority = _guarded_focus_authority(native_input, model, resource_root=frozen, stack=stack)
                self.assertEqual(authority["role"], "oa_focus_plane_authority")
                self.assertEqual(authority["model_sha256"], canonical_json_sha256(model.document))
                from msplatform.applications.simion_operations import _guard_focus_tracing_authority
                with ExitStack() as operation_stack:
                    records = _guard_focus_tracing_authority(authority, model.document, {"lifetime": operation_stack})
                    self.assertEqual({record["path"] for record in records},
                                     {authority["campaign"]["path"], authority["component_contract"]["path"]})
                    forged = copy.deepcopy(authority)
                    forged["focus_z_mm"] += 1
                    with self.assertRaises(ValueError):
                        _guard_focus_tracing_authority(forged, model.document, {"lifetime": operation_stack})
                if os.name == "nt":
                    with self.assertRaises(PermissionError):
                        campaign.unlink()
            from types import SimpleNamespace
            from msplatform.applications.native_tracing import preflight_native
            exe = root / "simion.exe"
            exe.write_bytes(b"INERT_NOT_SIMION")
            testplane = root / "examples/test_plane/testplanelib.lua"
            testplane.parent.mkdir(parents=True)
            testplane.write_text("-- inert TestPlane fixture", encoding="utf-8")
            context = SimpleNamespace(tools={"simion": exe}, python_executable=exe, powershell_executable=exe,
                                      workspace=root)
            from unittest.mock import patch
            from msplatform.applications import simion_tracing_plan
            captured_planes = []
            plan_execution = simion_tracing_plan.plan_tracing_execution

            def capture_plan(*args, **kwargs):
                plan = plan_execution(*args, **kwargs)
                captured_planes.extend(plan["flight"]["oa_focus_runtime"]["planes"])
                self.assertIn("sha256", plan["focus_testplane_identity"])
                return plan

            with patch.object(simion_tracing_plan, "plan_tracing_execution", side_effect=capture_plan):
                report = preflight_native(native_input, context=context)
            self.assertFalse(report["native_verified"])
            self.assertEqual(report["verification_scope"], "scientific_compilation_only")
            def deny_tools(*args, **kwargs):
                raise AssertionError("scientific focus validation probed host tools")

            with patch("msplatform.io.executable_files.missing_executable_files", side_effect=deny_tools):
                pure = preflight_native(native_input, context=context, check_host=False)
                self.assertEqual(pure, preflight_native(native_input, check_host=False))
            self.assertIsNone(pure["host_available"])
            self.assertFalse(pure["native_verified"])
            self.assertEqual(pure["verification_scope"], "scientific_focus_authority_and_planes")
            self.assertEqual(pure["focus_testplane_status"], "not_checked")
            self.assertEqual([plane["observation_id"] for plane in pure["focus_observation_planes"]],
                             ["oa_focus_exit", "oa_focus_plane"])
            self.assertEqual(pure["focus_observation_planes"], captured_planes)
            testplane.unlink()
            with self.assertRaisesRegex(ValueError, "TestPlane"):
                preflight_native(native_input, context=context)
            changed = copy.deepcopy(native_input)
            changed["component_requests"]["oa"]["design"]["geometry_profile"]["profile_id"] = "forged"
            with self.assertRaises(ValueError), ExitStack() as stack:
                _guarded_focus_authority(changed, model, resource_root=frozen, stack=stack)
            campaign.write_bytes(b"tamper")
            with self.assertRaises((ValueError, OSError)), ExitStack() as stack:
                _guarded_focus_authority(native_input, model, resource_root=frozen, stack=stack)
