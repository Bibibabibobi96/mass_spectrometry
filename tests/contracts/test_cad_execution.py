"""Inert session transport tests, not CAD-engine/native/GUI qualification."""
from __future__ import annotations

import contextlib
import io
import json
import subprocess
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.applications.cad_execution import WORKER_CODE, execute_cad_export, export_worker
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.run_session import RunSession
from msplatform.io.manifest_records import verify_record


class InertSession(RunSession):
    def __init__(self, root, mode="success"):
        super().__init__(
            context=SimpleNamespace(python_executable=Path(sys.executable)),
            artifact_root=root.parent,
            run_id=root.name,
            project="cad_execution_transport_test",
            mode=mode,
            package={"run_dir": root, "artifact_run_dir": root},
            capacity_session={"test_boundary": "inert_transport_no_capacity_admission"},
            execution_request=root / "execution_request.json",
            result_path=root / "Result.json",
            expected_operation_ids=("export_step",),
        )
        self.log_dir.mkdir()
        self.run_config.write_text('{"inputs":{}}', encoding="utf-8")
        self.calls = []

    def run_process(self, operation_id, **kwargs):
        self.calls.append((operation_id, kwargs))
        if self.mode == "process_failure":
            raise RuntimeError("inert observed process failure")
        request_path, projection_sha = kwargs["arguments"][-2:]
        request_path = Path(request_path)
        if self.mode == "worker_escape":
            request = json.loads(request_path.read_text(encoding="utf-8"))
            request["step_path"] = str(self.run_dir.parent / "escaped.step")
            request_path.write_text(json.dumps(request), encoding="utf-8")
        elif self.mode in {"worker_bool_schema", "worker_v1_schema"}:
            request = json.loads(request_path.read_text(encoding="utf-8"))
            request["schema_version"] = True if self.mode == "worker_bool_schema" else 1
            request_path.write_text(json.dumps(request), encoding="utf-8")
        elif self.mode == "worker_projection_edit":
            request = json.loads(request_path.read_text(encoding="utf-8"))
            request["projection"]["names"][0] = "forged"
            request_path.write_text(json.dumps(request), encoding="utf-8")
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            export_worker(request_path, projection_sha)
        (self.log_dir / "operation_0001.stdout.log").write_text(
            "" if self.mode == "missing_marker" else stream.getvalue(), encoding="utf-8")
        if self.mode in {"missing_step", "missing_report"}:
            (self.result_dir / ("assembly.step" if self.mode == "missing_step" else "cad_export_report.json")).unlink()
        if self.mode == "tampered_step":
            with (self.result_dir / "assembly.step").open("ab") as output:
                output.write(b"changed after report")
        if self.mode == "tampered_input":
            with (self.input_dir / "cad_assembly.json").open("ab") as output:
                output.write(b" ")
        if self.mode == "bool_report_schema":
            path = self.result_dir / "cad_export_report.json"
            report = json.loads(path.read_text(encoding="utf-8"))
            report["schema_version"] = True
            path.write_text(json.dumps(report), encoding="utf-8")
        if self.mode in {"missing_structure", "wrong_structure"}:
            path = self.result_dir / "cad_export_report.json"
            report = json.loads(path.read_text(encoding="utf-8"))
            projection = report["projection"]
            if self.mode == "missing_structure":
                del projection["structure"]
            else:
                projection["structure"] = ("component_member" if projection["structure"] == "assembly_component_member"
                                           else "assembly_component_member")
            path.write_text(json.dumps(report), encoding="utf-8")


def inert_export(projection, *, destination):
    """Explicit tiny fake STEP only; actual CAD engine is tested separately."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(b"INERT_TRANSPORT_NOT_STEP_OR_SCIENTIFIC_EVIDENCE")
    return dict(schema_version=1, role="assembly_step_projection", representation=projection["representation"],
                length_unit="mm", step_path=str(destination), options=projection["step_options"],
                structure="component_member" if projection["local_component"] else "assembly_component_member")


def inert_projection(snapshot, *, representation, options):
    from msplatform.adapters.cadquery.step import step_export_filename

    return dict(representation=representation, step_options=options,
                filename=step_export_filename(options), root_name=options.get("name", "mass_spectrometry"),
                members=[dict(instance_id="one", member_id="body")], names={("one", "body"): "one.body"},
                local_component=snapshot.get("cad_target") == "component", neutral_members={},
                parent_instance_ids=["one"], selected_instance_ids=["one"], node_names={"one": "component.one"})


def execute_projected_test_export(root, snapshot, *, representation, options, neutral_sources=None):
    from msplatform.applications.cad_projection import resolve_step_projection

    projection = resolve_step_projection(snapshot, representation=representation, options=options)
    return execute_cad_export(InertSession(root), snapshot=snapshot, projection=projection,
        representation=representation, options=options, neutral_sources=neutral_sources, limits={"timeout_seconds": 20})


class CadExecutionTests(unittest.TestCase):
    def execute(self, session, snapshot=None):
        if snapshot is None:
            snapshot = {"explicit_complete_test_snapshot": "transport_only"}
        options = {"write_pcurves": False, "precision_mode": 0}
        projection = inert_projection(snapshot, representation="physical_solids", options=options)
        with patch("msplatform.adapters.cadquery.step.export_assembly_step", side_effect=inert_export) as exporter:
            result = execute_cad_export(session, snapshot=snapshot, projection=projection,
                representation="physical_solids", options=options, limits={"timeout_seconds": 20})
        return result, exporter

    def test_action_freezes_inputs_uses_one_installed_worker_and_returns_owner_contract(self):
        with tempfile.TemporaryDirectory() as directory:
            session = InertSession(Path(directory))
            result, exporter = self.execute(session)
            exporter.assert_called_once()
            self.assertEqual(set(result), {"status", "summary", "output_paths", "required_output_paths",
                                          "retention_preserve_paths", "manifest_extra_fields"})
            self.assertEqual(result["retention_preserve_paths"], [])
            self.assertEqual(len(session.calls), 1)
            operation, call = session.calls[0]
            self.assertEqual((operation, call["role"], call["stage"]), ("export_step", "GATE", "cad_export"))
            self.assertEqual(call["executable"], Path(sys.executable))
            self.assertEqual(call["arguments"][:2], ["-c", WORKER_CODE])
            self.assertNotIn("environment", call)
            self.assertEqual({Path(record["path"]).name for record in call["immutable_input_records"]},
                             {"cad_assembly.json", "cad_options.json", "cad_export_request.json"})
            product = result["manifest_extra_fields"]["products"]["cad_geometry"]
            self.assertEqual(product["kind"], "cad_geometry")
            self.assertEqual(product["status"], "complete")
            self.assertEqual(product["data"]["step"]["retention_role"], "solver_native_binary")
            for name, record in product["data"].items():
                verify_record(name, record)
                self.assertTrue(Path(record["path"]).is_relative_to(session.run_dir))
            self.assertEqual(len(json.loads(session.run_config.read_text())["inputs"]), 3)
            undeclared = session.run_dir / "unexpected.step"
            undeclared.write_bytes(b"unexpected")
            with self.assertRaisesRegex(ValueError, "undeclared file"):
                session.classify_file(undeclared)

    def test_public_export_runs_in_fresh_child_without_frontend_provider_or_resolver(self):
        from msplatform.components.catalog import resolve_component
        from msplatform.compute.api import calculate
        from msplatform.compute.cad import CadExportRequest
        from tests.contracts.test_support.registered_component import ensure_registered

        ensure_registered()
        target = resolve_component({"provider_id": "toy_registered", "design": {"width_mm": 3}})
        bootstrap = '''
import importlib.abc
import sys
class NoFrontend(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname in {"cadquery", "msplatform.applications.cad_projection"}:
            raise AssertionError("CAD child must not import frontend or real CAD: " + fullname)
assert "msplatform.components.registry" not in sys.modules
sys.meta_path.insert(0, NoFrontend())
from msplatform.adapters.cadquery import step
from msplatform.components import catalog, registry
assert "toy_registered" not in registry.registered_providers()
def no_lookup(*args, **kwargs):
    raise AssertionError("CAD child attempted a component provider lookup")
catalog.provider_descriptor = registry.provider_descriptor = registry.component_descriptor = no_lookup
def write_projection(projection, *, destination):
    assert projection["names"] == {("toy_registered", "body"): "toy_registered.body"}
    member, = projection["members"]
    assert member["shape"]["parts"][0]["size_mm"] == [3, 3, 3]
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(b"INERT_TRANSPORT_NOT_STEP_OR_SCIENTIFIC_EVIDENCE")
    return dict(schema_version=1, role="assembly_step_projection", representation=projection["representation"],
                length_unit="mm", step_path=str(destination), options=projection["step_options"],
                structure="component_member")
step.export_assembly_step = write_projection
'''
        class FreshSession(InertSession):
            def run_process(self, operation_id, **kwargs):
                self.calls.append((operation_id, kwargs))
                flag, code, request, expected = kwargs["arguments"]
                if self.mode == "forged":
                    document = json.loads(Path(request).read_text(encoding="utf-8"))
                    document["projection"]["names"][0] = "plausible.forgery"
                    Path(request).write_text(json.dumps(document), encoding="utf-8")
                process = subprocess.run([str(kwargs["executable"]), "-B", flag, bootstrap + code, request, expected],
                    cwd=self.run_dir, capture_output=True, timeout=30, check=False)
                self.assert_process = process
                if process.returncode:
                    raise ValueError(process.stderr.decode("utf-8", errors="replace"))
                (self.log_dir / "operation_0001.stdout.log").write_bytes(process.stdout)

        options = dict(representation="physical_solids", write_pcurves=False, precision_mode=0)
        for mode in ("success", "forged"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                session = FreshSession(root, mode)
                sentinel = object()
                result = {}
                def own(*args, **kwargs):
                    result.update(kwargs["action"](session))
                    return {"manifest": {}}
                stage = dict(limits={"transient_run_directory_bytes": 1024**2}, artifact_retention={})
                with patch("msplatform.execution.owner.run_managed_stage", side_effect=own), \
                     patch("msplatform.execution.stage_policy.read_stage_policy", return_value=(stage, {})), \
                     patch("msplatform.results.artifacts.open_artifact", return_value=sentinel):
                    request = CadExportRequest(target, "step", options)
                    if mode == "success":
                        self.assertIs(calculate(request, context=session.context, artifact_store=object()), sentinel)
                        self.assertEqual(result["status"], "success")
                    else:
                        with self.assertRaisesRegex(ValueError, "CAD projection differs from its owner binding"):
                            calculate(request, context=session.context, artifact_store=object())
                        self.assertFalse(session.result_dir.exists())
                self.assertEqual(len(session.calls), 1)
                if mode == "success":
                    from msplatform.io.manifest_records import file_record

                    extra = result["manifest_extra_fields"]
                    data = extra["products"]["cad_geometry"]["data"]
                    inputs = json.loads(session.run_config.read_text(encoding="utf-8"))["inputs"]
                    self.assertEqual(Path(inputs["cad_export_request"]), Path(data["export_request"]["path"]))
                    manifest = dict(schema_version=2, role="simulation_run_manifest", status="success",
                        inputs={"cad_" + key: value for key, value in data.items() if "cad_" + key in inputs},
                        outputs=[data["step"], data["report"]], **extra)
                    child_inspect = bootstrap + """
from pathlib import Path
from msplatform.compute.cad import inspect_cad, CadInspectionRequest
from msplatform.io.manifest_records import file_record
def cold_read(step_path, *, source_projection, **kwargs):
    assert source_projection["names"] == {("toy_registered", "body"): "toy_registered.body"}
    assert source_projection["members"][0]["shape"]["parts"][0]["size_mm"] == [3, 3, 3]
    return {"ok": True}
step.inspect_assembly_step = cold_read
ref = {"manifest": file_record(Path(sys.argv[1])), "product_id": "cad_geometry"}
try:
    result = inspect_cad(CadInspectionRequest(ref, dict(schema_version=1,
        kind="physical_solids_step_v1", probes=[])))
except ValueError as error:
    assert sys.argv[2] == "missing" and "producer input roster" in str(error), error
else:
    assert sys.argv[2] == "valid" and result["ok"] is True
"""
                    manifest_path = root / "run_manifest.json"
                    for case in ("valid", "missing"):
                        if case == "missing":
                            del data["export_request"]
                        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
                        observed = subprocess.run([sys.executable, "-B", "-c", child_inspect,
                            str(manifest_path), case], cwd=root, capture_output=True, timeout=30, check=False)
                        self.assertEqual(observed.returncode, 0, observed.stderr.decode("utf-8", errors="replace"))

    def test_optional_export_name_is_frozen_and_worker_requires_exact_admitted_leaf(self):
        options = dict(write_pcurves=False,precision_mode=0,name="O'Brien RF")
        with tempfile.TemporaryDirectory() as directory:
            session = InertSession(Path(directory))
            snapshot = {'transport': 'inert'}
            projection = inert_projection(snapshot, representation='physical_solids', options=options)
            with patch('msplatform.adapters.cadquery.step.export_assembly_step', side_effect=inert_export):
                result = execute_cad_export(session, snapshot=snapshot, projection=projection,
                    representation='physical_solids', options=options, limits={'timeout_seconds':20})
            step = session.result_dir/(options['name']+'.step')
            self.assertIn(str(step), result['output_paths'])
            self.assertFalse((session.result_dir/'assembly.step').exists())
            request_path = session.input_dir/'cad_export_request.json'
            request = json.loads(request_path.read_text())
            self.assertEqual(request['step_path'], str(step))
            self.assertEqual(json.loads((session.input_dir/'cad_options.json').read_text()),options)
            step.unlink()
            (session.result_dir/'cad_export_report.json').unlink()
            request['step_path'] = str(session.result_dir/'wrong.step')
            request_path.write_text(json.dumps(request),encoding='utf-8')
            with patch('msplatform.adapters.cadquery.step.export_assembly_step') as exporter:
                with self.assertRaisesRegex(ValueError,'owned destination'):
                    export_worker(request_path, session.calls[0][1]["arguments"][-1])
                exporter.assert_not_called()
        with tempfile.TemporaryDirectory() as directory:
            session = InertSession(Path(directory))
            with self.assertRaisesRegex(ValueError,'filename stem'):
                execute_cad_export(session,snapshot={},projection={},representation='physical_solids',
                    options=dict(options,name='../escape'),limits={})
            self.assertFalse(session.input_dir.exists())
            self.assertEqual(session.calls,[])
            with self.assertRaisesRegex(ValueError,'English/ASCII'):
                execute_cad_export(session,snapshot={},projection={},representation='physical_solids',
                    options=dict(options,name='质谱'),limits={})
            self.assertFalse(session.input_dir.exists())
            self.assertEqual(session.calls,[])

    def test_publication_requires_its_frozen_geometry_hierarchy(self):
        for target in (None, "component"):
            snapshot = {} if target is None else {"cad_target": target}
            for mode in ("success", "missing_structure", "wrong_structure"):
                with self.subTest(target=target, mode=mode), tempfile.TemporaryDirectory() as directory:
                    session = InertSession(Path(directory), mode)
                    if mode == "success":
                        result, _ = self.execute(session, snapshot)
                        self.assertEqual(result["status"], "success")
                    else:
                        with self.assertRaisesRegex(ValueError, "CAD report structure differs"):
                            self.execute(session, snapshot)
                    self.assertEqual(len(session.calls), 1)

    def test_partial_marker_missing_outputs_tampering_and_worker_boundary_fail_closed(self):
        for mode in ("missing_marker", "missing_step", "missing_report", "tampered_step", "tampered_input",
                     "bool_report_schema", "worker_escape", "worker_bool_schema", "worker_v1_schema", "worker_projection_edit", "process_failure"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                session = InertSession(Path(directory), mode)
                exception = (AssertionError if mode in {"tampered_step", "tampered_input"} else
                             RuntimeError if mode == "process_failure" else
                             FileNotFoundError if mode in {"missing_step", "missing_report"} else ValueError)
                with self.assertRaises(exception):
                    self.execute(session)
                self.assertEqual(len(session.calls), 1)
                self.assertFalse((session.run_dir.parent / "escaped.step").exists())

    def test_existing_destination_and_escaping_session_are_rejected_before_transport(self):
        for mode in ("existing", "escape"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                session = InertSession(Path(directory))
                if mode == "existing":
                    session.result_dir.mkdir()
                    (session.result_dir / "assembly.step").write_bytes(b"untouched original")
                else:
                    session.canonical_path = lambda path: session.run_dir.parent / Path(path).name
                with self.assertRaises((ValueError, FileExistsError)):
                    self.execute(session)
                self.assertEqual(session.calls, [])
                if mode == "existing":
                    self.assertEqual((session.result_dir / "assembly.step").read_bytes(), b"untouched original")

    def test_no_particle_batch_policy_does_not_accept_partial_step_or_trace_exemptions(self):
        policy = no_particle_batch_completion_api()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "partial.step").write_bytes(b"partial")
            self.assertEqual(policy.recoverable_batch_logs(root), set())
            self.assertIsNone(policy.recoverable_batch_log_kind(root / "partial.step"))
            self.assertFalse(policy.has_recoverable_batch_completion(root / "partial.step"))
            (root / "logs").mkdir()
            for kind in ("trace", "stdout"):
                path = root / "logs" / f"simion__batch01.{kind}.log"
                path.write_text("status,Fly completed. 1 splats")
                with self.assertRaisesRegex(ValueError, "unexpected particle batch"):
                    policy.recoverable_batch_logs(root)
                self.assertIsNone(policy.recoverable_batch_log_kind(path))
                self.assertFalse(policy.has_recoverable_batch_completion(path))
                path.unlink()
