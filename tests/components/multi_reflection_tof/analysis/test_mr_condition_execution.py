import hashlib
from contextlib import nullcontext
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from threading import Thread
import time
import unittest
from unittest.mock import patch


RUNNER = (
    Path(__file__).resolve().parents[4]
    / "src/msplatform/applications/resources/mr_condition.ps1"
)
PROFILE = RUNNER.parents[2] / "components/multi_reflection_tof/config/execution_profiles.json"
STORE_OWNER = RUNNER.parents[1] / "mr_condition_execution.py"
OA_RELEASE = RUNNER.parents[4] / "src/msplatform/components/multi_reflection_tof/config" / "accelerator_component_release_n100.json"


def _managed_host_environment(root,workspace,python):
    return dict(os.environ,
        MASS_SPECTROMETRY_EXECUTION_ROOT=str(root/"execution-aliases"),
        MASS_SPECTROMETRY_HOST_CONTEXT_JSON=json.dumps(dict(workspace=str(workspace),
            python_executable=str(python),host_state_path=str(root/"private-host.sqlite3"),
            policy_path=str(RUNNER.parents[2]/"execution/resources/host_resource_policy.json"),tools={"simion":sys.executable})))


class _BrokerTestSession:
    def __init__(self, root):
        self.artifact_run_dir = root.resolve()
        self.declarations = []

    def declare_file(self, path, role):
        target = Path(path).resolve()
        target.relative_to(self.artifact_run_dir)
        self.declarations.append((target, role))
        return target


class MrConditionExecutionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.source = RUNNER.read_text(encoding="utf-8-sig")

    def _field_arguments(self, kind, request):
        arguments = dict(RequestPath=str(request), RunId="original-run", Approved=True, PythonExe=sys.executable)
        arguments.update(dict(HostContextJson="{}") if kind == "field_simion" else
                         dict(WorkspaceRoot=str(request.parent), ArtifactRoot=str(request.parent)))
        return arguments

    def test_condition_inside_parent_store_uses_its_owner_and_leaves_parent_status(self):
        from types import SimpleNamespace

        from msplatform.applications import mr_condition_execution as owner

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = SimpleNamespace(root=root / 'store')
            context = SimpleNamespace(workspace=root, python_executable=Path(sys.executable), tools={})
            scope = dict(store=store, parent_run_id='parent', published_path=None, reported_status='success')
            condition, environment, assembly = (root / name for name in ('condition.json', 'context.json', 'assembly.json'))
            for path in (condition, environment, assembly):
                path.write_text('{}', encoding='utf-8')
            from msplatform.io.manifest_records import file_record
            family, receipt = (root / name for name in ('selected-native-family.json', 'selected-family-receipt.json'))
            for path in (family, receipt):
                path.write_text('{}', encoding='utf-8')
            family_records = dict(producer_manifest=file_record(family, 'required_evidence'),
                                  family_receipt=file_record(receipt, 'required_evidence'))
            environment.write_text(json.dumps(dict(schema_version=3, role='mr_condition_context',
                native_family_manifest=family_records['producer_manifest'])), encoding='utf-8')
            summary_path = root / 'summary.json'
            manifest_path = root / 'run_manifest.json'
            child = dict(status='failed', manifest={'path': str(manifest_path)})
            stage = dict(limits={'transient_run_directory_bytes': 100}, artifact_retention={})
            with patch.object(owner, 'current_managed_native_store', return_value=scope), \
                    patch.object(owner, 'read_stage_policy', return_value=(stage, {})), \
                    patch.object(owner, 'standalone_native_store') as standalone, \
                    patch.object(owner, '_hold_condition_native_family', return_value=(family_records, list(family_records.values()))) as native_admission, \
                    patch.object(owner, 'run_managed_stage', return_value=child) as managed:
                result = owner.run_condition(context, artifact_store=store,
                    condition_path=condition, context_path=environment, composition_plan_path=assembly,
                    run_id='child')
                self.assertEqual(result['summary'], str(summary_path))
                self.assertEqual(result['store_run_id'], 'parent')
                self.assertEqual(result['status'], 'failed')
                self.assertEqual(scope['reported_status'], 'success')
                self.assertIs(managed.call_args.kwargs['artifact_store'], store)
                self.assertEqual(native_admission.call_args.args[1:], (store, environment.resolve()))
                arguments = managed.call_args.kwargs['action'].keywords['arguments']
                self.assertEqual(json.loads(arguments['NativeFamilyManifestJson']), family_records['producer_manifest'])
                self.assertEqual(arguments['NativeFamilyReceiptPath'], family_records['family_receipt']['path'])
                with self.assertRaisesRegex(ValueError, 'enclosing ArtifactStore'):
                    owner.run_condition(context, artifact_store=SimpleNamespace(root=store.root),
                        condition_path=condition, context_path=environment, composition_plan_path=assembly,
                        run_id='other')
                managed.assert_called_once()
                native_admission.assert_called_once()
                standalone.assert_not_called()

    def test_field_store_children_resolve_actual_owned_actions_without_changing_launch(self):
        from msplatform.applications import mr_field_execution as owner
        from msplatform.applications import mr_native_field, mr_corridor_field
        from msplatform.execution import powershell_action
        from msplatform.io.manifest_records import file_record
        for kind, provider, mode, name, software in (
            ("field_comsol", mr_corridor_field, "same_mesh_ps_field_provider", "applications/resources/run_corridor_field_provider.ps1", ["COMSOL=6.4", "MATLAB=R2025b", "Python 3.11"]),
            ("field_simion", mr_native_field, "native_static_field_provider", "applications/resources/run_native_static_field_provider.ps1", ["SIMION 2020", "Python 3.11"]),
        ):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as directory:
                request = Path(directory) / "request.json"
                request.write_text("{}", encoding="utf-8")
                original = request.read_bytes()
                store, context = object(), object()
                arguments = self._field_arguments(kind, request)
                policy, limits = {"policy": "original"}, {"threads": 2}
                retention = {"policy_version": 1, "class": "solver_review", "reason": "fixture"}
                result = {"status": "success", "software_fixture": True}
                plan = dict(committed_new_bytes=123456, artifact_budget_bytes=234567, artifact_retention=retention)
                with patch.object(owner, "current_managed_native_store", return_value={"store": store}), \
                        patch.object(provider, "compile_request", return_value=plan), \
                        patch.object(owner, "run_managed_stage", return_value=result) as managed:
                    actual = owner.run_provider(context, artifact_store=store, kind=kind,
                        arguments=arguments, policy=policy, limits=limits)
                self.assertIs(actual, result)
                launch = managed.call_args.kwargs
                script = Path(str(owner.files("msplatform").joinpath(name))).resolve(strict=True)
                self.assertEqual(launch["descriptor"], dict(project="multi_reflection_tof", mode=mode, software=software))
                self.assertEqual(launch["run_id"], "original-run")
                self.assertEqual(launch["expected_operation_ids"], ["field_action"])
                self.assertEqual(launch["operation_dependencies"], {})
                if kind == "field_comsol":
                    self.assertEqual(launch["committed_new_bytes"], 234567)
                    self.assertEqual(launch["retention"], retention)
                else:
                    self.assertEqual(launch["committed_new_bytes"], 123456)
                    self.assertEqual(launch["retention"]["policy_version"], 1)
                    self.assertEqual(launch["retention"]["class"], "solver_review")
                self.assertEqual(launch["commitment_inputs"][0], policy)
                self.assertEqual(launch["commitment_inputs"][1], file_record(script, "required_evidence"))
                self.assertIn(file_record(request, "required_evidence"), launch["commitment_inputs"])
                self.assertEqual(launch["protected_paths"], [request.resolve()])
                action = launch["action"]
                expected_arguments = {k: v for k, v in arguments.items() if k != "RunId"}
                if kind == "field_comsol":
                    self.assertIs(action.func, owner._corridor_action)
                    self.assertEqual(action.keywords["request_path"], request.resolve())
                    self.assertIs(action.keywords["compiled_plan"], plan)
                    self.assertNotIn("include_all", action.keywords)
                    expected_arguments.pop("RequestPath")
                    action_owner = owner
                else:
                    self.assertIs(action.func, powershell_action.action)
                    self.assertTrue(action.keywords["include_all"])
                    action_owner = powershell_action
                self.assertEqual(launch["action_record"], file_record(Path(action_owner.__file__), "required_evidence"))
                self.assertIn(file_record(Path(owner.__file__), "required_evidence"), launch["commitment_inputs"])
                self.assertEqual(action.keywords["script"], script)
                self.assertEqual(action.keywords["operation_id"], "field_action")
                self.assertEqual(action.keywords["arguments"], expected_arguments)
                self.assertEqual(action.keywords["limits"], limits)
                self.assertIs(launch["artifact_store"], store)
                self.assertTrue(launch["use_short_execution_path"])
                self.assertIs(launch["completion_api"], owner.no_particle_batch_completion_api)
                self.assertEqual(request.read_bytes(), original)

    def test_field_store_child_rejects_wrong_owner_before_any_stage(self):
        from msplatform.applications import mr_field_execution as owner
        from msplatform.applications import mr_condition_execution as legacy
        with tempfile.TemporaryDirectory() as directory:
            request = Path(directory) / "request.json"
            request.write_text("{}", encoding="utf-8")
            store = object()
            with patch.object(owner, "current_managed_native_store", return_value={"store": store}), \
                    patch.object(owner, "run_managed_stage") as managed:
                for kind, change in (("unknown", {}), ("field_simion", {"script_name": "other.ps1"}),
                                     ("field_comsol", {"HostContextJson": "{}"}),
                                     ("field_simion", {"Approved": False})):
                    with self.subTest(kind=kind, change=change), self.assertRaises(ValueError):
                        owner.run_provider(object(), artifact_store=store, kind=kind,
                            arguments=dict(self._field_arguments(kind, request), **change), policy={}, limits={})
                managed.assert_not_called()
            with patch.object(legacy, "current_managed_native_store", return_value={"store": store}), \
                    patch.object(legacy, "run_managed_stage") as managed:
                for mode in ("same_mesh_ps_field_provider", "native_static_field_provider"):
                    with self.assertRaisesRegex(ValueError, "typed application owner"):
                        legacy._run_store_child(object(), artifact_store=store, script_name="unused", mode=mode,
                            run_id="unused", arguments={}, policy={}, retention={}, limits={}, committed_new_bytes=1)
                managed.assert_not_called()

    def test_missing_field_owned_action_keeps_startup_failure_without_old_fallback(self):
        from msplatform.applications import mr_field_execution as owner
        for kind, name in (
            ("field_comsol", "applications/resources/run_corridor_field_provider.ps1"),
            ("field_simion", "applications/resources/run_native_static_field_provider.ps1"),
        ):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                request = root / "request.json"
                request.write_text("{}", encoding="utf-8")
                wrong = root / "workflows/resources" / name
                wrong.parent.mkdir(parents=True)
                wrong.write_text("# INERT wrong owner must not be used", encoding="utf-8")
                store = object()
                with patch.object(owner, "current_managed_native_store", return_value={"store": store}), \
                        patch.object(owner, "files", return_value=root), patch.object(owner, "run_managed_stage") as managed:
                    with self.assertRaises(FileNotFoundError) as caught:
                        owner.run_provider(object(), artifact_store=store, kind=kind,
                            arguments=self._field_arguments(kind, request), policy={}, limits={})
                self.assertEqual(Path(caught.exception.filename), root / name)
                self.assertNotIn("workflows", str(caught.exception))
                managed.assert_not_called()

    def test_field_request_is_write_excluded_through_managed_action_and_released_afterward(self):
        from msplatform.applications import mr_field_execution as owner, mr_native_field
        with tempfile.TemporaryDirectory() as directory:
            request = Path(directory) / "request.json"
            request.write_bytes(b"{}")
            store = object()
            def compile_request(document):
                self.assertEqual(document, {})
                with self.assertRaises(PermissionError):
                    request.write_bytes(b"tampered")
                return dict(committed_new_bytes=1)
            def managed(*args, **kwargs):
                with self.assertRaises(PermissionError):
                    request.write_bytes(b"tampered")
                raise RuntimeError("original stopped-stage failure")
            with patch.object(owner, "current_managed_native_store", return_value={"store": store}), \
                    patch.object(mr_native_field, "compile_request", side_effect=compile_request), \
                    patch.object(owner, "run_managed_stage", side_effect=managed):
                with self.assertRaisesRegex(RuntimeError, "original stopped-stage failure"):
                    owner.run_provider(object(), artifact_store=store, kind="field_simion",
                        arguments=self._field_arguments("field_simion", request), policy={}, limits={})
            self.assertEqual(request.read_bytes(), b"{}")
            request.write_bytes(b"released")
            self.assertEqual(request.read_bytes(), b"released")

    def test_field_invalid_request_or_foreign_store_stops_before_managed_action(self):
        from msplatform.applications import mr_field_execution as owner, mr_native_field
        with tempfile.TemporaryDirectory() as directory:
            request = Path(directory) / "request.json"
            request.write_bytes(b"{}")
            store = object()
            with patch.object(owner, "current_managed_native_store", return_value={"store": object()}), \
                    patch.object(owner, "run_managed_stage") as managed, \
                    patch.object(mr_native_field, "compile_request") as compile_request:
                with self.assertRaisesRegex(ValueError, "active condition Store"):
                    owner.run_provider(object(), artifact_store=store, kind="field_simion",
                        arguments=self._field_arguments("field_simion", request), policy={}, limits={})
                compile_request.assert_not_called()
                managed.assert_not_called()
            with patch.object(owner, "current_managed_native_store", return_value={"store": store}), \
                    patch.object(owner, "run_managed_stage") as managed, \
                    patch.object(mr_native_field, "compile_request", side_effect=ValueError("actual request refusal")):
                with self.assertRaisesRegex(ValueError, "actual request refusal"):
                    owner.run_provider(object(), artifact_store=store, kind="field_simion",
                        arguments=self._field_arguments("field_simion", request), policy={}, limits={})
                managed.assert_not_called()
            self.assertEqual(request.read_bytes(), b"{}")

    def test_shared_field_transport_preserves_argv_and_stopped_failure_evidence(self):
        from types import SimpleNamespace
        from msplatform.execution import powershell_action as transport
        from msplatform.execution.processes import ProcessExecutionError
        from msplatform.io.manifest_records import file_record
        for status in ("success", "failed", "unconfirmed_success", "missing"):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                script, source = root / "action.ps1", root / "request.json"
                script.write_bytes(b"# inert action")
                source.write_bytes(b"{}")
                session = SimpleNamespace(artifact_run_dir=root, run_dir=root, input_dir=root / "inputs",
                    result_dir=root / "results", log_dir=root / "logs", run_config=root / "run_config.json",
                    context=SimpleNamespace(workspace=root, powershell_executable=Path("inert-pwsh")),
                    capacity_session="existing-capacity", file_roles={})
                for path in (session.input_dir, session.result_dir, session.log_dir):
                    path.mkdir()
                def declare(path, role):
                    session.file_roles[str(path)] = role
                    return path
                session.declare_file = declare
                session.canonical_path = lambda path: (root / path).resolve()
                config = {"inputs": {}}
                transport.write_json_atomic(session.run_config, config)

                def add_input(name, record):
                    config["inputs"][name] = str(session.canonical_path(record["path"]))
                    transport.write_json_atomic(session.run_config, config)

                session.add_input = add_input
                calls = []
                failure = ProcessExecutionError("original native observation", {"host_release": {"status": "unknown"}})
                def run_process(*args, **kwargs):
                    calls.append((args, kwargs))
                    (session.log_dir / "native.log").write_bytes(b"original native evidence")
                    if status != "missing":
                        (root / "summary.json").write_text(json.dumps({"status": "failed" if status == "failed" else "success"}))
                    if status != "success":
                        raise failure
                session.run_process = run_process
                kwargs = dict(operation_id="field_action", script=script,
                    arguments=dict(RequestPath=str(source), Approved=True, PythonExe=sys.executable),
                    limits={"threads": 2}, source_records=[file_record(source, "required_evidence")],
                    stage="mr_native_condition", include_all=True)
                if status in {"missing", "unconfirmed_success"}:
                    with self.assertRaises(ProcessExecutionError) as caught:
                        transport.action(session, **kwargs)
                    self.assertIs(caught.exception, failure)
                    self.assertIn(session.log_dir / "native.log", failure.failure_output_paths)
                else:
                    result = transport.action(session, **kwargs)
                    self.assertEqual(result["status"], status)
                    self.assertIn(session.log_dir / "native.log", result["output_paths"])
                    self.assertNotIn(session.input_dir / "field_action_package.json", result["output_paths"])
                argv = calls[0][1]["arguments"]
                self.assertEqual(argv, ["-NoProfile", "-NonInteractive", "-File", str(script),
                    "-PackagePath", str(session.input_dir / "field_action_package.json"),
                    "-RequestPath", str(source), "-Approved", "-PythonExe", sys.executable])
                self.assertNotIn("-RunId", argv)
                self.assertEqual(calls[0][1]["role"], "GATE")
                self.assertEqual(calls[0][1]["stage"], "mr_native_condition")
                self.assertEqual(source.read_bytes(), b"{}")
                self.assertEqual((session.log_dir / "native.log").read_bytes(), b"original native evidence")

    def test_actual_broker_routes_both_field_children_to_typed_application(self):
        from threading import Event
        from msplatform.applications import mr_condition_execution as broker
        from msplatform.applications import mr_field_execution
        for kind in ("field_comsol", "field_simion"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                source, output, envelope = root / "args.json", root / "result.json", root / "field.request.json"
                arguments = self._field_arguments(kind, root / "provider.json")
                source.write_text(json.dumps(arguments))
                envelope.write_text(json.dumps(dict(kind=kind, request_path=str(source), output_path=str(output))))
                stop = Event()
                stop.set()
                context, store = object(), object()
                session = _BrokerTestSession(root)
                with patch.object(mr_field_execution, "run_provider", return_value={"status": "success"}) as provider, \
                        patch.object(broker, "_run_store_child", side_effect=AssertionError("retired field dispatch")), \
                        patch("msplatform.compute.api.calculate", side_effect=AssertionError("field cannot use calculate")):
                    broker._serve_oa_mr_requests(context, store, session, root, stop,
                        dict(policy={"policy": 1}, limits={"threads": 2}))
                provider.assert_called_once_with(context, artifact_store=store, kind=kind, arguments=arguments,
                    policy={"policy": 1}, limits={"threads": 2})
                self.assertEqual(json.loads(output.read_text()), {"status": "success", "run_id": "original-run"})
                self.assertTrue(Path(str(envelope) + ".complete").is_file())
                self.assertEqual(session.declarations, [(path.resolve(), "required_evidence")
                    for path in (envelope, source, output, Path(str(envelope) + ".complete"))])

    def test_actual_field_admission_rejects_wrong_current_request_before_stage(self):
        from msplatform.applications import mr_field_execution as owner
        with tempfile.TemporaryDirectory() as directory:
            request = Path(directory) / "request.json"
            request.write_bytes(b"{}")
            store = object()
            for kind in ("field_comsol", "field_simion"):
                with self.subTest(kind=kind), \
                        patch.object(owner, "current_managed_native_store", return_value={"store": store}), \
                        patch.object(owner, "run_managed_stage") as managed:
                    with self.assertRaises((ValueError, KeyError)):
                        owner.run_provider(object(), artifact_store=store, kind=kind,
                            arguments=self._field_arguments(kind, request), policy={}, limits={})
                    managed.assert_not_called()
            self.assertEqual(request.read_bytes(), b"{}")

    def test_shared_transport_drains_broker_before_reading_terminal_summary(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from msplatform.execution import powershell_action as transport
        from msplatform.execution.processes import ProcessExecutionError
        for drain_fails in (False, True):
            with self.subTest(drain_fails=drain_fails), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                script = root / "action.ps1"
                script.write_bytes(b"# inert")
                session = SimpleNamespace(artifact_run_dir=root, run_dir=root, input_dir=root, result_dir=root,
                    log_dir=root, run_config=root / "run_config.json", capacity_session="same-capacity",
                    context=SimpleNamespace(workspace=root, powershell_executable=Path("inert")),
                    file_roles={}, declare_file=lambda path, role: path, add_input=Mock(),
                    run_process=Mock(side_effect=ProcessExecutionError("original process failure", {})))
                order = []
                def drain():
                    order.append("drained")
                    if drain_fails:
                        raise RuntimeError("OA閳ユ彈R scientific-action broker did not drain")
                    (root / "summary.json").write_text(json.dumps({"status": "failed", "source": "after drain"}))
                kwargs = dict(operation_id="condition_prepare", script=script, arguments={}, limits={},
                    source_records=[], stage="mr_native_condition", after_process=drain)
                if drain_fails:
                    with self.assertRaisesRegex(RuntimeError, "broker did not drain"):
                        transport.invoke(session, **kwargs)
                else:
                    self.assertEqual(transport.invoke(session, **kwargs), {"status": "failed", "source": "after drain"})
                self.assertEqual(order, ["drained"])

    def test_process_waiter_and_parent_receive_the_same_broker_failure_before_timeout(self):
        from msplatform.applications import mr_condition_execution as broker
        from msplatform.applications import mr_field_execution
        from msplatform.execution.processes import ProcessExecutionError

        pwsh = shutil.which("pwsh")
        if not pwsh:
            self.skipTest("PowerShell is required for the broker waiter")
        support = RUNNER.parents[2] / "execution/resources/run_artifact_support.ps1"
        actual_write = broker.write_json_atomic
        for scenario in ("malformed", "missing", "result_write", "completion_write",
                         "worker_cancelled", "business_failure", "success"):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as directory:
                root = Path(directory).resolve()
                session = _BrokerTestSession(root)
                session.log_dir = root
                session.result_dir = root
                session.context = object()
                session.file_roles = {}
                request_source, result_path = root / "args.json", root / "result.json"
                if scenario != "missing":
                    request_source.write_text(json.dumps({"RunId": "controlled-task"}), encoding="utf-8")
                waiter = root / "wait.ps1"
                waiter.write_text(
                    "param($Library,$Request,$Result)\n"
                    "$ErrorActionPreference='Stop'\n. $Library\n"
                    "Wait-RunBrokerResult -RequestPath $Request -ResultPath $Result\n",
                    encoding="utf-8")
                expected = {
                    "malformed": ValueError, "missing": FileNotFoundError,
                    "result_write": OSError, "completion_write": OSError,
                    "worker_cancelled": KeyboardInterrupt,
                }.get(scenario)
                real_error = (KeyboardInterrupt("controlled cancellation") if scenario == "worker_cancelled"
                    else RuntimeError("controlled scientific rejection") if scenario == "business_failure" else None)

                def fault_write(path, document):
                    if ((scenario == "result_write" and path == result_path)
                            or (scenario == "completion_write" and path.name.endswith(".complete"))):
                        raise OSError("controlled broker filesystem error")
                    return actual_write(path, document)

                def invoke(_session, **kwargs):
                    broker_root = Path(kwargs["environment"]["MASS_SPECTROMETRY_OA_MR_BROKER_DIRECTORY"])
                    envelope = broker_root / "child.request.json"
                    actual = (root / "pending.json")
                    actual.write_text("{bad" if scenario == "malformed" else json.dumps(
                        dict(kind="field_comsol", request_path=str(request_source), output_path=str(result_path))),
                        encoding="utf-8")
                    actual.replace(envelope)
                    completed = subprocess.run([pwsh, "-NoProfile", "-File", str(waiter),
                        str(support), str(envelope), str(result_path)],
                        cwd=root, capture_output=True, encoding="utf-8", timeout=15, check=False)
                    try:
                        self.assertIsInstance(completed.stdout, str)
                        self.assertIsInstance(completed.stderr, str)
                        if expected is not None:
                            self.assertNotEqual(completed.returncode, 0)
                            self.assertIn("Scientific action broker failed", completed.stderr)
                            raise ProcessExecutionError("PowerShell stopped on broker failure signal", {})
                        self.assertEqual(completed.returncode, 0, completed.stderr)
                        return json.loads(result_path.read_bytes())
                    finally:
                        kwargs["after_process"]()

                with (patch.object(broker, "current_managed_native_store", return_value={"store": object()}),
                      patch.object(broker._powershell, "invoke", side_effect=invoke),
                      patch.object(broker, "write_json_atomic", side_effect=fault_write),
                      patch.object(mr_field_execution, "run_provider",
                                   return_value={"status": "success"}, side_effect=real_error)):
                    args = dict(operation_id="inert", script=waiter, arguments={}, limits={},
                                source_records=[], workpoint_broker={"policy": {}, "limits": {}})
                    if expected is None:
                        result = broker._invoke_powershell(session, **args)
                        self.assertEqual(result["status"], "failed" if real_error else "success")
                        if real_error:
                            self.assertEqual(result["error"]["message"], "controlled scientific rejection")
                        continue
                    with self.assertRaises(expected) as raised:
                        broker._invoke_powershell(session, **args)
                    self.assertIn(("controlled broker filesystem error" if expected is OSError
                        else "controlled cancellation" if expected is KeyboardInterrupt
                        else "args.json" if expected is FileNotFoundError else "line"), str(raised.exception))
                    marker = root / "oa_mr_broker/broker_failed.json"
                    self.assertEqual(json.loads(marker.read_bytes())["status"], "failed")
                    self.assertIn(marker, raised.exception.failure_output_paths)
                    self.assertFalse((root / "oa_mr_broker/child.request.json.complete").exists())

    def test_generic_condition_child_refuses_prism_modes(self):
        from msplatform.applications import mr_condition_execution as legacy
        store = object()
        with patch.object(legacy, "current_managed_native_store", return_value={"store": store}), \
                patch.object(legacy, "run_managed_stage") as managed:
            for mode in ("two_prism_segmented_voltage_branch_coverage", "two_prism_segmented_voltage_branch_continuation"):
                with self.assertRaisesRegex(ValueError, "fixed application owner"):
                    legacy._run_store_child(object(), artifact_store=store, script_name="unused", mode=mode,
                        run_id="unused", arguments={}, policy={}, retention={}, limits={}, committed_new_bytes=1)
            managed.assert_not_called()

    def test_oa_mr_broker_calls_current_application_with_exact_record(self):
        from threading import Event
        from msplatform.applications import oa_mr
        from msplatform.applications import mr_condition_execution as broker
        from msplatform.inputs.oa_mr import OaMrContinuousFlightRequest
        from msplatform.io.manifest_records import file_record
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, output, envelope = root / "request.json", root / "result.json", root / "oa.request.json"
            source.write_bytes(b'{"physical_request":true}')
            envelope.write_text(json.dumps(dict(request_path=str(source), output_path=str(output))))
            stop = Event()
            stop.set()
            context, store = object(), object()
            session = _BrokerTestSession(root)
            with patch.object(oa_mr, "execute", return_value={"status": "success"}) as execute, \
                    patch("msplatform.compute.api.calculate", side_effect=AssertionError("inverse compute call")):
                broker._serve_oa_mr_requests(context, store, session, root, stop)
            execute.assert_called_once_with(OaMrContinuousFlightRequest(file_record(source, "required_evidence")),
                context=context, artifact_store=store)
            self.assertEqual(json.loads(output.read_text()), {"status": "success"})
            self.assertEqual(source.read_bytes(), b'{"physical_request":true}')
            self.assertEqual(session.declarations, [(path.resolve(), "required_evidence")
                for path in (envelope, source, output, Path(str(envelope) + ".complete"))])
            self.assertNotIn("msplatform.compute", Path(broker.__file__).read_text(encoding="utf-8"))
            self.assertFalse(hasattr(broker, "recover_native_condition_publication"))

    def test_source_broker_uses_current_application_without_retired_resource(self):
        from threading import Event
        from msplatform.applications import mr_bunch_source
        from msplatform.applications import mr_condition_execution as broker
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, output, envelope = root / "args.json", root / "result.json", root / "source.request.json"
            arguments = {"RunId": "same-source-run", "explicit_fixture": True}
            source.write_text(json.dumps(arguments))
            envelope.write_text(json.dumps(dict(kind="source_publication", request_path=str(source), output_path=str(output))))
            stop = Event()
            stop.set()
            options = dict(policy={"policy": 1}, retention={"class": "solver_review"}, limits={"threads": 1}, committed_new_bytes=12345)
            context, store = object(), object()
            session = _BrokerTestSession(root)
            with patch.object(mr_bunch_source, "execute_source", return_value={"status": "success"}) as execute, \
                    patch.object(broker, "_run_store_child", side_effect=AssertionError("retired source route")):
                broker._serve_oa_mr_requests(context, store, session, root, stop, options)
            execute.assert_called_once_with(context, artifact_store=store, run_id="same-source-run", arguments=arguments, **options)
            self.assertEqual(json.loads(output.read_text()), {"status": "success", "run_id": "same-source-run"})
            self.assertNotIn("run_publish_bunch_source.ps1", Path(broker.__file__).read_text(encoding="utf-8"))
            self.assertEqual(session.declarations, [(path.resolve(), "required_evidence")
                for path in (envelope, source, output, Path(str(envelope) + ".complete"))])
            with patch.object(broker, "current_managed_native_store", return_value={"store": store}), \
                    patch.object(broker, "run_managed_stage") as managed:
                with self.assertRaisesRegex(ValueError, "application owner"):
                    broker._run_store_child(context, artifact_store=store, script_name="unused",
                        mode="deterministic_bunch_source_materialization", run_id="unused", arguments={},
                        policy={}, retention={}, limits={}, committed_new_bytes=1)
                managed.assert_not_called()

    def test_physical_stages_delegate_to_existing_runners_in_order(self) -> None:
        stages = [
            "msplatform.applications.oa_focus_submission oa-focus-controller",
            "$safeExitRequest=[ordered]@",
            "MASS_SPECTROMETRY_OA_MR_BROKER_DIRECTORY",
        ]
        positions = [self.source.index(stage) for stage in stages]
        self.assertEqual(positions, sorted(positions))
        owner = STORE_OWNER.read_text(encoding="utf-8")
        self.assertLess(owner.index("coverage = execute_coverage("),
                        owner.index("continuation = execute_continuation("))
        self.assertIn("mr_workpoint_iteration.ps1", owner)
        self.assertIn("mr_workpoint_assessment.ps1", owner)
        self.assertIn("condition_finalize", owner)
        self.assertIn("Phase-eq'prepare'", self.source)
        self.assertIn("condition_resume", owner)
        self.assertIn("fixed_grid_manifest=$fixedMirrorManifest", self.source)
        self.assertIn("$focusDesignCode $frozenOaRequest $releaseSpec $focusDesignPath", self.source)
        self.assertIn("accelerator_safe_exit_only=$true", self.source)
        self.assertNotIn("ContinuationRunManifest=$context", self.source)

    def test_safe_exit_uses_only_the_store_broker_and_actual_receipt(self) -> None:
        self.assertNotIn("Join-Path $workflowResources 'oa_mr.ps1'", self.source)
        self.assertNotIn("runs/$safeExitId/run_manifest.json", self.source)
        self.assertIn("request_path=$safeExitRequestPath;output_path=$safeExitResultPath", self.source)
        self.assertIn("$safeExitResult.manifest.path", self.source)
        self.assertIn("$safeExitResult.run_directory", self.source)
        self.assertIn("safeExitManifest=$safeExitManifest;safeExitRun=$safeExitRun", self.source)
        self.assertIn("accelerator_safe_exit_run_directory=$safeExitRun", self.source)
        self.assertIn("Safe-exit Store manifest identity or terminal status differs.", self.source)
        owner = STORE_OWNER.read_text(encoding="utf-8")
        self.assertIn("operation_id='condition_prepare'", owner)
        self.assertIn("source_records=source_records, oa_mr_broker=True", owner)
        self.assertNotIn("legacy_science_artifact_root", owner)

    def test_condition_contract_changes_only_k_and_accelerator_y(self) -> None:
        self.assertIn("$contract.nominal.target_drift_period_ratio=$k", self.source)
        self.assertIn("$contract.accelerator.focus_y_anchor.project_y_mm=$acceleratorY", self.source)
        self.assertIn("condition_contract.json", self.source)
        self.assertNotIn("Set-Content -LiteralPath $baseContract", self.source)

    def test_exact_k_oa_provider_uses_repository_release_and_published_offset(self) -> None:
        self.assertIn("selected_exact_K_slow_energy_per_charge_v", self.source)
        self.assertIn("oa_base_release_spec_path", self.source)
        self.assertIn("$release.sampling.kinetic_energy.center_ev=$slowEnergy*[math]::Abs($charge)", self.source)
        self.assertIn("$release.sampling.nominal_direction=@(0.0,1.0,0.0)", self.source)
        self.assertIn("$release.sampling.angular_full_width_deg=0.0", self.source)
        self.assertIn("accepted_release", self.source)
        self.assertIn("provider_exit_energy_acceptance", self.source)
        self.assertIn("$energyAcceptance.passed-ne$true", self.source)
        self.assertIn("maximum_exit_transverse_energy_error_per_charge_v", self.source)
        self.assertIn("maximum_exit_transverse_velocity_bias_mm_per_us", self.source)
        self.assertIn("transverse_velocity_bias_passed", self.source)
        self.assertIn("center_particle.transverse_energy_passed-ne$true", self.source)
        self.assertIn("cohort.transverse_energy_passed-ne$true", self.source)
        self.assertIn("required_source_y_offset_from_accelerator_axis_mm", self.source)
        self.assertIn("$sourceDefinitionData.source_y_offset_mm=$sourceYOffset", self.source)
        self.assertIn(
            "$sourceDefinitionData.kinetic_energy_center_ev=$slowEnergy*[math]::Abs($charge)",
            self.source,
        )
        self.assertIn("$sourceDefinitionData.nominal_direction_workbench=@(0.0,1.0,0.0)", self.source)
        self.assertIn("$sourceDefinitionData.angular_full_width_deg=0.0", self.source)
        self.assertIn("SourceDefinitionPath=$conditionSourceDefinition", self.source)

    def test_oa_release_geometry_matches_the_mr_source_cylinder(self) -> None:
        release = json.loads(OA_RELEASE.read_text(encoding="utf-8"))
        self.assertEqual(release["geometry"]["shape"], "cylinder")
        self.assertEqual(release["geometry"]["axis"], "y")
        self.assertEqual(release["geometry"]["radius_mm"], 0.5)
        self.assertEqual(release["geometry"]["height_mm"], 1.0)
        self.assertEqual(release["sampling"]["nominal_direction"], [0.0, 1.0, 0.0])
        self.assertEqual(release["sampling"]["angular_full_width_deg"], 0.0)
        self.assertIn("OA base release must be the shared y-height 1 mm", self.source)
        self.assertIn("$acceptedGeometry.axis-ne'y'", self.source)
        self.assertIn("OA provider geometry differs from the run-local release spec", self.source)

    def test_provider_reuse_is_explicit_and_k_scoped(self) -> None:
        self.assertIn("[string]$ProviderReusePath=''", self.source)
        self.assertIn("$reuse.K-ne$k", self.source)
        self.assertIn("provider_run_manifest=$providerManifest", self.source)
        self.assertIn("provider_runtime_receipt=$acceleratorReceipt", self.source)

    def test_existing_stripe_and_continuation_reuse_is_optional_and_paired(self) -> None:
        self.assertIn("[string]$StripeReuseRunManifest=''", self.source)
        self.assertIn("[string]$ContinuationReuseRunManifest=''", self.source)
        self.assertIn(
            "StripeReuseRunManifest and ContinuationReuseRunManifest must be supplied together.",
            self.source,
        )
        self.assertIn("function Assert-ReusedStripeAndContinuation", self.source)
        self.assertIn("joint_root_tolerance_reached-ne$true", self.source)
        self.assertIn("target_drift_period_ratio-ne$ExpectedK", self.source)
        self.assertIn("accelerator_y_anchor_mm-ne$ExpectedAcceleratorY", self.source)
        self.assertIn("source_stripe_run_id-ne[string]$stripe.run_id", self.source)
        self.assertIn("if($null-ne$reusedPair)", self.source)
        self.assertIn("$safeExitManifest=$null;$safeExitRun=$null;$coverageManifest=$null", self.source)

    def test_completed_candidate_reuse_is_minimal_and_condition_scoped(self) -> None:
        self.assertIn("[string]$AssessmentReuseRunManifest=''", self.source)
        self.assertIn("function Assert-ReusedAssessment", self.source)
        self.assertIn(
            "AssessmentReuseRunManifest requires Stripe/Continuation reuse and ProviderReusePath.",
            self.source,
        )
        self.assertIn("mr_workpoint_assessment", self.source)
        self.assertIn("mrtof_workpoint_assessment_summary", self.source)
        self.assertIn("downstream_fixed_grid_workpoint_iteration", self.source)
        self.assertIn("target_drift_period_ratio-ne$ExpectedK", self.source)
        self.assertIn("project_y_mm-ne$ExpectedAcceleratorY", self.source)
        self.assertIn("accelerator_provider_receipt", self.source)
        self.assertIn("source_y_offset_mm-$ExpectedSourceYOffset", self.source)
        self.assertIn("$failureStage='reuse_workpoint_assessment'", self.source)
        self.assertIn("if($AssessmentReuseRunManifest)", self.source)

    def test_n1_resume_is_explicit_and_uses_the_existing_workpoint_interface(self) -> None:
        for name in (
            "WorkpointResumeInitialManifest",
            "WorkpointResumeParentCheckpoint",
            "WorkpointResumeSuccessfulChildManifest",
        ):
            self.assertIn(f"[string]${name}=''", self.source)
        self.assertIn(
            "Workpoint resume requires initial manifest, parent checkpoint, and successful child together.",
            self.source,
        )
        self.assertIn(
            "Workpoint resume requires Stripe/Continuation reuse and cannot reuse a completed assessment.",
            self.source,
        )
        start = self.source.index("if($workpointResumeArguments.Count-eq3){")
        end = self.source.index("$workpointArgs.PythonExe=$python", start)
        resume_branch = self.source[start:end]
        self.assertIn("$workpointArgs.InitialWorkpointManifest=", resume_branch)
        self.assertIn("$workpointArgs.ResumeParentCheckpoint=", resume_branch)
        self.assertIn("$workpointArgs.ResumeSuccessfulChildManifest=", resume_branch)
        resume_only, normal_only = resume_branch.split("}else{", 1)
        self.assertNotIn("NativeRuntimeCheckpoint", resume_only)
        self.assertIn("$workpointArgs.ContinuationRunManifest=$continuationManifest", normal_only)
        self.assertNotIn("NativeRuntimeCheckpoint", normal_only)

    def test_qualified_n1_reuse_skips_workpoint_iteration_and_enters_candidate(self) -> None:
        self.assertIn("[string]$QualifiedWorkpointRunPath=''", self.source)
        self.assertIn(
            "Qualified workpoint reuse requires Stripe/Continuation reuse and excludes assessment or checkpoint resume.",
            self.source,
        )
        self.assertIn("$failureStage='reuse_n1_workpoint'", self.source)
        self.assertIn("$workpointRun=(Resolve-Path -LiteralPath $QualifiedWorkpointRunPath).Path", self.source)
        self.assertIn("$workpointHandoff.status-ne'within_tolerance'", self.source)
        self.assertIn("$workpointHandoff.qualification-ne'workpoint_bunch_screening_authorized'", self.source)
        self.assertIn("QualifiedWorkpointRunPath=$workpointRun", self.source)

    def test_new_provider_rebinds_only_the_accelerator_before_any_mr_flight(self) -> None:
        rebind = self.source.index("oa_mr_runtime rebind-accelerator")
        safe_exit = self.source.index("$safeExitRequest=[ordered]@")
        workpoint = self.source.index("$workpointArgs=@{")
        candidate = self.source.index("$assessmentArgs=@{")
        self.assertLess(rebind, safe_exit)
        self.assertLess(rebind, workpoint)
        self.assertLess(rebind, candidate)
        self.assertIn("$nativeBundle=$providerBoundBundle", self.source)
        self.assertNotIn("Copy-Item -LiteralPath $accelerator", self.source)

    def test_provider_owns_source_y_offset_without_legacy_offset_gate(self) -> None:
        self.assertIn("$sourceYOffset=[double]$provider.source_y_offset", self.source)
        self.assertNotIn("$legacySourceYOffset", self.source)
        self.assertNotIn("Source-definition y offset differs", self.source)
        self.assertIn("$sourceDefinitionData.source_y_offset_mm=$sourceYOffset", self.source)
        self.assertIn("AcceleratorSourceYOffsetMm=$sourceYOffset", self.source)

    def test_r130_authority_remains_the_mirror_run(self) -> None:
        self.assertIn("fixed_grid_mirror_run_manifest must name run_manifest.json", self.source)
        self.assertIn("mirror_real_field_period_comparison.json", self.source)
        self.assertIn("MirrorRunPath=$mirrorRun;StripeRunPath=$stripeRun", self.source)
        self.assertNotIn("MirrorRunPath=$stripeRun", self.source)

    def test_pair_specific_prism_seed_selection_belongs_to_continuation(self) -> None:
        self.assertNotIn("function Select-ContinuationSeed", self.source)
        self.assertNotIn("both_residual_ranges_enclose_zero", self.source)
        self.assertNotIn("prism_continuation_selection.json", self.source)
        owner = STORE_OWNER.read_text(encoding="utf-8")
        self.assertIn("CoverageRunManifest=coverage['manifest']['path']", owner)
        self.assertIn("ContinuationRunManifest=continuation['manifest']['path']", owner)
        self.assertNotIn("$continuationArgs.ExpectedTopologySignatureSha256", self.source)
        self.assertNotIn("$continuationArgs.InitialP1V", self.source)

    def test_context_cannot_override_pair_identity_or_selected_bracket(self) -> None:
        owner = STORE_OWNER.read_text(encoding="utf-8")
        self.assertIn("Condition context may not override orchestrator argument", owner)
        for name in (
            "FixedMirrorStripeRunManifest",
            "AcceleratorExitRunManifest",
            "ExpectedTopologySignatureSha256",
            "InitialP1V",
            "InitialP2LowerV",
            "InitialP2UpperV",
            "WorkspaceRoot",
            "ArtifactRoot",
        ):
            self.assertIn(f"'{name}'", owner)

    def test_n1_is_qualified_before_candidate_and_parent_publishes_child_lineage(self) -> None:
        self.assertIn("best_physical_workpoint_handoff.json", self.source)
        self.assertIn("QualifiedWorkpointRunPath=$workpointRun", self.source)
        self.assertIn("RetainBaselineGuiWorkbench=$true", self.source)
        self.assertIn("assessment_run_manifest=$assessmentManifest", self.source)
        self.assertIn("workflow_outcome=[string]$assessmentSummary.workflow_outcome", self.source)

    def test_structured_physical_nonqualification_is_a_campaign_warning(self) -> None:
        self.assertIn("function Complete-PhysicalConditionWarning", self.source)
        self.assertIn(
            "warning_prism_continuation_not_qualified__continue_parameter_scan",
            self.source,
        )
        self.assertIn(
            "warning_n1_workpoint_not_qualified__continue_parameter_scan",
            self.source,
        )
        self.assertIn("failure_stage=$failureStage", self.source)
        self.assertNotIn("Complete-FailedRun", self.source)
        self.assertIn("run_managed_stage", STORE_OWNER.read_text(encoding="utf-8"))

    def test_shared_checkpoint_classifier_preserves_science_and_interruption(self):
        from msplatform.applications.mr_workpoint_control import (
            WORKPOINT_SUMMARY_ROLE, workpoint_checkpoint_outcome,
        )
        base = dict(role=WORKPOINT_SUMMARY_ROLE, status='checkpoint', external_interruption=False,
                    workflow_outcome='workpoint_incomplete_downstream_blocked')
        self.assertEqual(workpoint_checkpoint_outcome(base), 'nonqualified')
        sealed = dict(base, status='success', scientific_status='checkpoint')
        self.assertEqual(workpoint_checkpoint_outcome(sealed), 'nonqualified')
        self.assertEqual(workpoint_checkpoint_outcome(dict(sealed, status='interrupted',
            external_interruption=True, workflow_outcome='something_else')), 'interrupted')
        for change in (dict(role='other'), dict(scientific_status='success'),
                       dict(external_interruption=0), dict(workflow_outcome='other')):
            with self.subTest(change=change), self.assertRaises(ValueError):
                workpoint_checkpoint_outcome(dict(base, **change))

    def test_native_family_is_passed_without_pa_materialization(self) -> None:
        self.assertNotIn("native_runtime_checkpoint_path", self.source)
        self.assertIn("$workpointArgs.NativeFamilyManifest=$nativeFamilyManifest", self.source)
        self.assertIn("$assessmentArgs.NativeFamilyManifest=$nativeFamilyManifest", self.source)
        self.assertIn("native_family_manifest=$nativeFamilyManifest", self.source)

    def test_accelerator_runtime_checkpoint_is_passed_only_to_new_provider(self) -> None:
        self.assertIn("[string]$AcceleratorRuntimeCheckpoint=''", self.source)
        self.assertIn(
            "if($AcceleratorRuntimeCheckpoint){$controllerInputs.runtime_checkpoint=Get-OaFocusFileRecord $AcceleratorRuntimeCheckpoint}",
            self.source,
        )

    def test_wrapper_does_not_duplicate_scheduler_or_hash_checks(self) -> None:
        self.assertIn("OA focus author capture accepts only explicit JSON evidence",self.source)
        self.assertNotIn("Get-OaFocusFileRecord $RuntimeControllerPath",self.source)
        self.assertNotIn("Start-Job", self.source)
        self.assertNotIn("ForEach-Object -Parallel", self.source)
        self.assertNotIn("Enter-HostExecutionLease", self.source)

    def test_condition_uses_installed_resources_and_forwards_explicit_execution_roots(self) -> None:
        self.assertIn("[Parameter(Mandatory)][string]$WorkspaceRoot", self.source)
        self.assertIn("[Parameter(Mandatory)][string]$ArtifactRoot", self.source)
        self.assertIn("import msplatform;print(Path(msplatform.__file__).resolve().parent)", self.source)
        self.assertNotIn("'workflows/resources'", self.source)
        self.assertIn("$simionResources=Join-Path $packageRoot 'adapters/simion/resources'", self.source)
        # Each isolated submission uses one explicit Store and managed host context.
        for operation, request, result in (
            ("controller", "$controllerRequest", "$controllerResultPath"),
            ("flight", "$flightRequest", "$flightResultPath"),
            ("field-contrast", "$contrastRequest", "$contrastResultPath"),
            ("adjustment", "$adjustmentRequest", "$adjustmentResultPath"),
            ("mr-handoff", "$handoffRequest", "$providerResultPath"),
        ):
            with self.subTest(operation=operation):
                calls = [line for line in self.source.splitlines()
                         if f"-m msplatform.applications.oa_focus_submission oa-focus-{operation} " in line]
                self.assertEqual(len(calls), 1)
                self.assertIn(f"{request} $storeRoot $focusHostPath", calls[0])
                self.assertIn(result, calls[0])
                self.assertIn("$python -I -B", calls[0])
                self.assertNotIn("msplatform.cli", calls[0])
        self.assertIn("'workspace','python_executable','host_state_path','policy_path'", self.source)
        self.assertNotIn("'msplatform.cli','mr-stripe-seed'", self.source)
        self.assertIn("'-I','-B','-m','msplatform.applications.mr_analysis'", self.source)
        self.assertIn("$stripeRequest,$storeRoot,$stripeHostPath,$stripeId,$stripeResultPath", self.source)
        self.assertIn("Stripe calculation requires the admitted managed host context",self.source)
        for name in ("workpointArgs", "assessmentArgs"):
            self.assertIn(f"${name}.PythonExe=$python", self.source)
            self.assertIn(f"${name}.WorkspaceRoot=$workspaceRoot", self.source)
            self.assertIn(f"${name}.ArtifactRoot=$artifactRoot", self.source)
        self.assertIn("run_id=$safeExitId;repository_root=$workspaceRoot", self.source)
        self.assertIn("composition_plan_path=$CompositionPlanPath;native_system_runtime_bundle_path=$nativeBundle", self.source)
        self.assertIn("if($LocalScopePath){$safeExitRequest.local_scope_path=$LocalScopePath}", self.source)
        self.assertIn("oa_provider_result.json", self.source)
        self.assertNotIn("projects\\orthogonal_accelerator", self.source)
        self.assertNotIn("Resolve-RunArtifactRoot -ArtifactRoot $artifactRoot -OwnerKind assembly", self.source)
        self.assertIn("& $python -I -B -m msplatform.applications.oa_mr_runtime", self.source)
        self.assertNotIn(".venv", self.source)
        self.assertNotIn("Join-Path $PSScriptRoot", self.source)
        self.assertNotIn("PYTHONPATH", self.source)

    def test_profile_registers_store_python_cli_directly(self) -> None:
        profile = json.loads(PROFILE.read_text(encoding="utf-8"))["profiles"][0]
        step = profile["steps"][0]
        owner = STORE_OWNER.read_text(encoding="utf-8")
        self.assertEqual(step["shell"], "python")
        self.assertEqual(step["entrypoint"], "src/msplatform/cli.py")
        self.assertIn("mr-condition-grid", step["arguments"])
        self.assertIn("--artifact-root", step["arguments"])
        self.assertIn("--host-context", step["arguments"])
        self.assertIn("standalone_native_store", owner)
        self.assertNotIn("def recover_native_condition_publication", owner)


@unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 is required")
class MrConditionPreparationTests(unittest.TestCase):
    def test_new_oa_provider_and_real_phased_prism_handoff(self) -> None:
        from msplatform.execution.recorded_file_removal import write_json_atomic

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            repo = root / "repo"
            resources = repo / "src/msplatform/applications/resources"
            provider_resources = repo / "src/msplatform/adapters/simion/resources"
            resources.mkdir(parents=True)
            provider_resources.mkdir(parents=True)
            condition_runner = resources / RUNNER.name
            shutil.copyfile(RUNNER, condition_runner)
            real_support = RUNNER.parents[4] / "src/msplatform/execution/resources/run_artifact_support.ps1"
            support = repo / "src/msplatform/execution/resources" / real_support.name
            support.parent.mkdir(parents=True)
            support.write_text(
                f". '{real_support.as_posix()}'\n" + r"""
function Resolve-RunArtifactRoot {
  param($ArtifactRoot,$OwnerKind,$OwnerId,$Python)
  return Join-Path $ArtifactRoot (Join-Path $OwnerKind's' $OwnerId)
}
function New-RunPackage {
  param($Python,$RepoRoot,$ArtifactRoot,$RunId,$Project,$Mode,$Software,
    [switch]$RetentionContractEnabled,$RetentionClass,[switch]$CapacityLedgerLifecycleEnabled)
  $run=Join-Path (Join-Path $ArtifactRoot 'runs') $RunId
  $inputs=Join-Path $run 'inputs'
  New-Item -ItemType Directory -Path $inputs -Force|Out-Null
  $config=Join-Path $run 'run_config.json'
  Write-RunJson -Path $config -Value @{run_id=$RunId;project=$Project;mode=$Mode}
  return [pscustomobject]@{input_dir=$inputs;run_config=$config;summary=(Join-Path $run 'summary.json')}
}
function Complete-FailedRun {
  param($Python,$RepoRoot,$RunConfig,$Summary,$SummaryRole,$Reason,$Software,$Status,$FailureStage)
  Write-RunJson -Path $Summary -Value @{status=$Status;failure_stage=$FailureStage;reason=$Reason}
}
""",
                encoding="utf-8",
            )
            (resources / "oa_mr.ps1").write_text("throw 'RETIRED_DIRECT_SAFE_EXIT_CALL'\n", encoding="utf-8")
            stripe_transport = root / "stripe_transport.json"
            receipt = {
                "role": "orthogonal_accelerator_mrtof_runtime_receipt",
                "status": "published_standalone_response_bank",
                "mrtof_projection": {
                    "accepted_release": {
                        "slow_energy_center_per_charge_v": 5.0,
                        "slow_energy_full_width_per_charge_v": 0.2,
                        "mass_th": 524.0,
                        "charge_e": 1,
                        "nominal_direction": [0.0, 1.0, 0.0],
                        "angular_full_width_deg": 0.0,
                        "geometry": {
                            "shape": "cylinder", "axis": "y", "radius_mm": 0.5,
                            "height_mm": 1.0, "center_mm": [0.0, 0.0, 0.0],
                        },
                    },
                    "required_source_y_offset_from_accelerator_axis_mm": -1.0,
                    "provider_exit_energy_acceptance": {
                        "passed": True,
                        "tolerances": {
                            "maximum_exit_transverse_energy_error_per_charge_v": 0.0,
                            "maximum_exit_transverse_velocity_bias_mm_per_us": 0.0,
                        },
                        "center_particle": {
                            "transverse_energy_passed": True,
                            "transverse_velocity_bias_passed": True,
                        },
                        "cohort": {
                            "transverse_energy_passed": True,
                            "transverse_velocity_bias_passed": True,
                        },
                    },
                },
            }
            provider_driver = root / "provider_driver.py"
            provider_driver.write_text(
                "import json,sys\nfrom pathlib import Path\n"
                f"root=Path({str(root)!r});repo=Path({str(repo)!r});run_inputs=root/'artifacts/components/multi_reflection_tof/runs/20261125_000000__analysis__python__condition/inputs'\n"
                "args=sys.argv[1:]\n"
                "if args[:3]==['-I','-B','-c'] and 'prepare_focus_design' in args[3]:\n"
                "    assert 'msplatform.cli' not in args[3] and 'write_json_atomic' in args[3]\n"
                "    request,release,output=map(Path,args[4:])\n"
                "    assert request==run_inputs/'oa_request.json' and release.is_file()\n"
                "    assert output==run_inputs/'oa_focus_design.json'\n"
                "    output.write_text(json.dumps({'campaign':{},'mesh_mm_per_gu':[0.25,0.25,0.1]}));raise SystemExit(0)\n"
                "if '-c' in args:\n"
                "    if run_inputs.is_dir(): (run_inputs/'native_system_runtime_bundle.json').write_text('{}')\n"
                "    print((repo/'src/msplatform').as_posix());raise SystemExit(0)\n"
                "if 'msplatform.applications.oa_mr_runtime' in args:\n"
                "    output=Path(args[args.index('--bundle-output')+1]);output.write_text('{}');raise SystemExit(0)\n"
                "if 'msplatform.applications.mr_analysis' in args:\n"
                "    assert args[:4]==['-I','-B','-m','msplatform.applications.mr_analysis']\n"
                "    request_path,store_path,host_path,run_id,output_path=args[4:]\n"
                "    request=json.loads(Path(request_path).read_text())\n"
                "    run=root/'artifacts/components/multi_reflection_tof/runs'/run_id\n"
                "    run.mkdir(parents=True,exist_ok=True)\n"
                "    (run/'run_manifest.json').write_text('{}')\n"
                "    (run/'summary.json').write_text(json.dumps({'selected_seed':{'selected_exact_K_slow_energy_per_charge_v':5.0}}))\n"
                "    assert 'arguments' not in request and 'run_id' not in request\n"
                "    assert request['fixed_grid_manifest'] and request['accelerator_contract'] and request['accelerator_geometry_profile_id']\n"
                "    host=json.loads(Path(host_path).read_text(encoding='utf-8-sig'))\n"
                "    (root/'stripe_transport.json').write_text(json.dumps({'workspace':host['workspace'],'store':store_path,'powershell':host['powershell_executable']}))\n"
                "    Path(output_path).write_text(json.dumps({'manifest':{'path':str(run/'run_manifest.json')}}));raise SystemExit(0)\n"
                "assert args[:4]==['-I','-B','-m','msplatform.applications.oa_focus_submission']\n"
                "command,request_path,store_path,host_path,run_id,output_path,*prefix=args[4:]\n"
                "assert not prefix and request_path and store_path and host_path\n"
                "output=Path(output_path)\n"
                "request=json.loads(Path(request_path).read_text(encoding='utf-8-sig'))\n"
                "assert 'arguments' not in request and 'run_id' not in request\n"
                "host=json.loads(Path(host_path).read_text(encoding='utf-8-sig'))\n"
                "run=root/'artifacts/components/orthogonal_accelerator/runs'/run_id\n"
                "(run/'results').mkdir(parents=True,exist_ok=True)\n"
                "manifest=run/'run_manifest.json'\n"
                "manifest.write_text('{}',encoding='utf8')\n"
                "if command=='oa-focus-controller':\n"
                "    assert request['materialize_private_runtime'] is True\n"
                "    (run/'results/component_focus_pa_result.json').write_text(json.dumps({'runtime_controller_path':str(run/'inert.pa0')}))\n"
                "elif command=='oa-focus-flight':\n"
                "    assert request['pa_build_manifest']['exists'] and request['campaign']['exists'] and request['release_spec']['exists']\n"
                "    (run/'summary.json').write_text(json.dumps({'status':'candidate_complete'}))\n"
                "elif command=='oa-focus-mr-handoff':\n"
                f'    receipt={receipt!r}\n'
                "    assert request['accepted_flight_manifest']['exists']\n"
                "    path=run/'results/mrtof_runtime_receipt.json';path.write_text(json.dumps(receipt),encoding='utf8')\n"
                '    import hashlib\n'
                "    manifest.write_text(json.dumps({'project':'orthogonal_accelerator','mode':'component_focus_mr_handoff','status':'success','run_id':run_id,'outputs':[{'path':str(path),'bytes':path.stat().st_size,'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}]}),encoding='utf8')\n"
                "    (run/'transport.json').write_text(json.dumps({'workspace':host['workspace'],'store':store_path,'powershell':host['powershell_executable']}),encoding='utf8')\n"
                "else: raise AssertionError('unexpected independent focus operation '+command)\n"
                "output.write_text(json.dumps({'run_directory':str(run),'manifest':{'path':str(manifest)}}),encoding='utf8')\n",
                encoding="utf-8",
            )
            run_id = "20261125_000000__analysis__python__condition"
            run = root / "artifacts/components/multi_reflection_tof/runs" / run_id
            run_inputs = run / "inputs"
            run_results = run / "results"
            run_results.mkdir(parents=True)
            run_inputs.mkdir(parents=True)
            run_config = run / "run_config.json"
            run_config.write_text(json.dumps({"run_id": run_id, "inputs": {},
                                              "parameters": {"store_managed": True}}), encoding="utf-8")
            (run / "summary.json").write_text('{"status":"checkpoint"}', encoding="utf-8")
            package = run_inputs / "package.json"
            package.write_text(json.dumps({"run_dir": str(run), "input_dir": str(run_inputs),
                "result_dir": str(run_results), "run_config": str(run_config),
                "summary": str(run / "summary.json")}), encoding="utf-8")
            (root / "store").mkdir()
            selected_python = root / "selected_python.cmd"
            selected_python.write_text(
                f"@echo off\r\n\"{sys.executable}\" \"{provider_driver}\" %*\r\nexit /b %errorlevel%\r\n",
                encoding="utf-8",
            )
            contract = root / "contract.json"
            contract.write_text(json.dumps({
                "nominal": {"target_drift_period_ratio": 1},
                "accelerator": {"focus_y_anchor": {"project_y_mm": 0}},
            }), encoding="utf-8")
            release = root / "release.json"
            release.write_text(json.dumps({'schema_version': 2,
                "role": 'repository_particle_release',
                "species": {'species_kind': 'ion', "charge_state": 1, "mass_amu": 524.0},
                "sampling": {
                    "kinetic_energy": {"center_ev": 1.0, "full_width_ev": 0.2},
                    "nominal_direction": [0.0, 1.0, 0.0], "angular_full_width_deg": 0.0,
                },
                "geometry": {
                    "shape": "cylinder", "axis": "y", "radius_mm": 0.5,
                    "height_mm": 1.0, "center_mm": [0.0, 0.0, 0.0],
                },
            }), encoding="utf-8")
            mirror = root / "mirror"
            (mirror / "results").mkdir(parents=True)
            (mirror / "run_manifest.json").write_text("{}", encoding="utf-8")
            (mirror / "results/mirror_real_field_period_comparison.json").write_text("{}", encoding="utf-8")
            from msplatform.io.manifest_records import file_record
            native_manifest = root / 'inert-family-manifest.json'
            native_manifest.write_text('{}', encoding='utf-8')
            native_record = file_record(native_manifest)
            native_receipt = root / 'inert-family-receipt.json'
            native_receipt.write_text(json.dumps({'runtime_receipt': {
                'cache_key': 'fixture-cache', 'generation_sha256': 'fixture-generation'}}), encoding='utf-8')
            context = root / "context.json"
            context.write_text(json.dumps({
                "schema_version": 3, "role": "mr_condition_context",
                "accelerator_component_contract_path": str(contract),
                "accelerator_geometry_profile_id": "closed_two_zone_compact_mr_axial_r3_gap1_4mm",
                "contract_path": str(contract),
                "fixed_grid_mirror_run_manifest": str(mirror / "run_manifest.json"),
                "geometry_review_run_path": str(root), "native_corridor_bank_run_path": str(root),
                "native_system_runtime_bundle_path": str(contract), "native_family_manifest": native_record,
                "source_definition_path": str(contract), "oa_base_release_spec_path": str(release),
                "oa_request_path": str(contract),
                "accelerator_safe_exit": {"prism_1_placeholder_v": 0.0, "prism_2_placeholder_v": 0.0},
            }), encoding="utf-8")
            condition = root / "condition.json"
            condition.write_text(json.dumps({
                "schema_version": 1, "role": "mr_condition_input",
                "K": 25.5, "accelerator_y": -55.0,
            }), encoding="utf-8")
            plan = root / "plan.json"
            plan.write_text("{}", encoding="utf-8")
            (root / "results").mkdir()
            (root / "results/pa_family_cache_publication.json").write_text(json.dumps({
                "cache_key": "fixture-cache", "generation_sha256": "fixture-generation",
            }), encoding="utf-8")
            state_path = run_inputs / "prism-handoff.json"
            phase_arguments = [
                "-ConditionPath", str(condition), "-ContextPath", str(context), "-RunId", run_id,
                "-WorkspaceRoot", str(repo), "-ArtifactRoot", str(root / "unneeded-legacy"),
                "-PythonExe", str(selected_python), "-CompositionPlanPath", str(plan),
                "-StoreRoot", str(root / "store"), "-PackagePath", str(package),
                "-NativeFamilyManifestJson", json.dumps(native_record), "-NativeFamilyReceiptPath", str(native_receipt),
            ]
            broker_directory = root / "broker"
            broker_directory.mkdir()
            safe_exit_id = "20261125_000000__sim__simion__mrtof-condition-safe-exit"
            safe_exit_run = root / "store/assets/native_stage/fixture-safe-exit/runs" / safe_exit_id

            def invoke_prepare(outcome="success", state=state_path):
                for stale in broker_directory.glob("*.request.json"):
                    stale.unlink()
                (broker_directory / (safe_exit_id + ".request.json.complete")).unlink(missing_ok=True)
                (run_results / (safe_exit_id + "_oa_mr_store_result.json")).unlink(missing_ok=True)
                def serve_request():
                    deadline = time.monotonic() + 30
                    while time.monotonic() < deadline:
                        requests = list(broker_directory.glob("*.request.json"))
                        if requests:
                            break
                        time.sleep(0.01)
                    else:
                        raise TimeoutError("safe-exit did not use its Store broker")
                    envelope = json.loads(requests[0].read_text(encoding="utf-8-sig"))
                    request = json.loads(Path(envelope["request_path"]).read_text(encoding="utf-8-sig"))
                    self.assertEqual(request['native_family_manifest'], native_record)
                    result = {"status": "success", "run_id": request["run_id"]}
                    if outcome != "missing_receipt":
                        manifest_run = (root / "foreign-store/runs" / safe_exit_id if outcome == "wrong_store"
                            else safe_exit_run if outcome == "success"
                            else root / "store/assets/native_stage" / ("fixture-" + outcome) / "runs" / safe_exit_id)
                        if outcome != "missing_manifest":
                            manifest_run.mkdir(parents=True, exist_ok=True)
                            manifest = dict(run_id=safe_exit_id, project="instrument_assembly",
                                mode="oa_mr", status="success")
                            if outcome == "tampered_manifest":
                                manifest["run_id"] = "tampered-run"
                            (manifest_run / "run_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
                        result.update(manifest={"path": str(manifest_run / "run_manifest.json")},
                            run_directory=str(root / "store" if outcome == "wrong_run_directory" else manifest_run))
                    if outcome == "failed":
                        result = {"status": "failed", "run_id": request["run_id"],
                            "error": {"message": "INERT_SAFE_EXIT_FAILURE"}}
                    elif outcome == "wrong_run":
                        result["run_id"] = "wrong-run"
                    output = Path(envelope["output_path"])
                    write_json_atomic(output, result)
                    write_json_atomic(Path(str(requests[0]) + ".complete"), {"output": str(output)})

                broker = Thread(target=serve_request, daemon=True)
                broker.start()
                completed = subprocess.run(
                    ["pwsh", "-NoProfile", "-NonInteractive", "-File", str(condition_runner),
                     *phase_arguments, "-Phase", "prepare", "-ConditionStatePath", str(state)],
                    cwd=root, env=dict(_managed_host_environment(root,repo,selected_python), MASS_SPECTROMETRY_OA_MR_BROKER_DIRECTORY=str(broker_directory)),
                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                    timeout=60, check=False,
                )
                broker.join(30)
                self.assertFalse(broker.is_alive())
                return completed

            result = invoke_prepare()
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr
                + (run / "summary.json").read_text(encoding="utf-8-sig"))
            state = json.loads(state_path.read_text(encoding="utf-8-sig"))
            safe_exit_manifest = Path(state["safeExitManifest"])
            self.assertEqual(safe_exit_manifest, safe_exit_run / "run_manifest.json")
            self.assertEqual(Path(state["safeExitRun"]), safe_exit_run)
            self.assertTrue(safe_exit_manifest.is_file())
            safe_exit_request = json.loads((run_inputs / (safe_exit_id + "_oa_mr_request.json")).read_text(encoding="utf-8-sig"))
            self.assertEqual(safe_exit_request["run_id"], safe_exit_id)
            self.assertTrue(safe_exit_request["accelerator_safe_exit_only"])
            self.assertNotIn("legacy_artifact_root", safe_exit_request)
            coverage_run = root / "store/assets/native_stage/fixture-coverage/runs/coverage"
            continuation_run = root / "store/assets/native_stage/fixture-continuation/runs/continuation"
            coverage_run.mkdir(parents=True)
            continuation_run.mkdir(parents=True)
            (coverage_run / "run_manifest.json").write_text("{}", encoding="utf-8")
            (continuation_run / "run_manifest.json").write_text("{}", encoding="utf-8")
            (continuation_run / "summary.json").write_text(json.dumps({
                "role": "mrtof_two_prism_segmented_voltage_branch_continuation",
                "status": "continuation_complete",
                "continuation": {"joint_root_tolerance_reached": False, "joint_root_candidates": []},
            }), encoding="utf-8")
            resumed = subprocess.run(
                ["pwsh", "-NoProfile", "-NonInteractive", "-File", str(condition_runner),
                 *phase_arguments, "-Phase", "resume", "-ConditionStatePath", str(state_path),
                 "-CoverageRunManifest", str(coverage_run / "run_manifest.json"),
                 "-ContinuationRunManifest", str(continuation_run / "run_manifest.json")],
                cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=60, check=False,
            )
            self.assertEqual(resumed.returncode, 0, resumed.stdout + resumed.stderr)
            summary = json.loads((
                root / "artifacts/components/multi_reflection_tof/runs" / run_id / "summary.json"
            ).read_text(encoding="utf-8-sig"))
            self.assertEqual(summary["status"], "success")
            self.assertEqual(summary["workflow_outcome"],
                "warning_prism_continuation_not_qualified__continue_parameter_scan")
            self.assertEqual(summary["accelerator_safe_exit_run_directory"], str(safe_exit_run))
            self.assertEqual(summary["child_run_manifests"], {
                "stripe": state["stripeManifest"], "accelerator_safe_exit": str(safe_exit_manifest),
                "coverage": str(coverage_run / "run_manifest.json"),
                "continuation": str(continuation_run / "run_manifest.json"),
            })
            candidate_run = root / "store/assets/native_stage/fixture-candidate/runs/candidate"
            candidate_run.mkdir(parents=True)
            assessment_manifest = candidate_run / "run_manifest.json"
            assessment_manifest.write_text("{}", encoding="utf-8")
            assessment_state = run_inputs / "candidate-handoff.json"
            assessment_state.write_text(json.dumps({
                "providerManifest": state["providerManifest"], "acceleratorReceipt": state["acceleratorReceipt"],
                "provider": state["provider"], "slowEnergy": state["slowEnergy"],
                "sourceYOffset": state["sourceYOffset"], "k": 25.5, "acceleratorY": -55.0,
                "stripeManifest": state["stripeManifest"], "safeExitManifest": str(safe_exit_manifest),
                "safeExitRun": str(safe_exit_run), "coverageManifest": str(coverage_run / "run_manifest.json"),
                "continuationManifest": str(continuation_run / "run_manifest.json"),
                "workpointManifest": str(plan),
                "assessment_manifest": {"path": str(assessment_manifest)},
                "assessment_summary": {"status": "success", "workflow_outcome": "within_tolerance"},
            }), encoding="utf-8")
            finalized = subprocess.run(
                ["pwsh", "-NoProfile", "-NonInteractive", "-File", str(condition_runner),
                 *phase_arguments, "-Phase", "finalize", "-ConditionAssessmentStatePath", str(assessment_state)],
                cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=60, check=False,
            )
            self.assertEqual(finalized.returncode, 0, finalized.stdout + finalized.stderr)
            final_summary = json.loads((run / "summary.json").read_text(encoding="utf-8-sig"))
            self.assertEqual(final_summary["workflow_outcome"], "within_tolerance")
            self.assertEqual(final_summary["assessment_run_manifest"], str(assessment_manifest))
            self.assertEqual(final_summary["accelerator_safe_exit_run_directory"], str(safe_exit_run))
            self.assertTrue((run_inputs / "native_system_runtime_bundle.json").is_file())
            provider_run = root / "artifacts/components/orthogonal_accelerator/runs/20261125_000000__sim__simion__mrtof-condition-oa-provider__handoff"
            self.assertTrue((provider_run / "run_manifest.json").is_file())
            transport = json.loads((provider_run / "transport.json").read_text(encoding="utf-8-sig"))
            self.assertEqual(transport, {
                "workspace": str(repo), "store": str(root / "store"),
                "powershell": str(Path(shutil.which("pwsh")).resolve()),
            })
            self.assertEqual(json.loads(stripe_transport.read_text(encoding="utf-8-sig")), transport)
            self.assertFalse((root / "artifacts/projects").exists())
            self.assertFalse((root / "unneeded-legacy").exists())

            for outcome in ("failed", "wrong_run", "wrong_store", "missing_receipt",
                            "missing_manifest", "wrong_run_directory", "tampered_manifest"):
                with self.subTest(outcome=outcome):
                    rejected_state = run_inputs / ("rejected-" + outcome + ".json")
                    rejected = invoke_prepare(outcome, rejected_state)
                    self.assertNotEqual(rejected.returncode, 0, rejected.stdout + rejected.stderr)
                    rejected_summary = json.loads((run / "summary.json").read_text(encoding="utf-8-sig"))
                    self.assertEqual(rejected_summary["failure_stage"], "accelerator_safe_exit")
                    self.assertFalse(rejected_state.exists())
                    self.assertFalse((root / "unneeded-legacy").exists())


class NativeConditionStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        from dataclasses import replace
        from msplatform.execution.run_session import RunSession
        from msplatform.io.manifest_records import file_record
        from msplatform.storage import ArtifactStore
        from tests.contracts.test_execution_runtime import NormalOwnerTests

        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        helper = NormalOwnerTests()
        context = helper._context(self.root)
        capacity = self.root / "capacity.json"
        capacity.write_text(json.dumps(helper._policy()), encoding="utf-8")
        stage = dict(limits=dict(wall_clock_seconds=120, transient_run_directory_bytes=16*1024**2,
            process_tree_working_set_bytes=1024**3, minimum_system_available_memory_bytes=1,
            compact_final_retained_bytes=16*1024**2, automatic_retry_count=0),
            artifact_retention=dict(policy_version=1, **{"class": "compact"}))
        policy = self.root / "stages.json"
        policy.write_text(json.dumps(dict(schema_version=1, role="execution_stage_policy",
            stages={"mr_native_condition": stage, "mr_condition_grid": stage})), encoding="utf-8")
        self.context = replace(context, capacity_policy_path=capacity, stage_policy_path=policy,
            tools={"simion": Path(sys.executable)})
        self.store = ArtifactStore(self.root / "store")
        self.condition = self.root / "condition.json"
        self.condition.write_text(json.dumps({"schema_version": 1,
            "role": "mr_condition_input", "K": 25.5, "accelerator_y": -55.0}), encoding="utf-8")
        self.context_path = self.root / "context.json"
        producer = self.root / 'inert-family-manifest.json'
        producer.write_text('{}', encoding='utf-8')
        receipt = self.root / 'inert-family-receipt.json'
        receipt.write_text('{}', encoding='utf-8')
        self.native_family = file_record(producer)
        self.context_path.write_text(json.dumps({"schema_version": 3,
            "role": "mr_condition_context",
            "native_family_manifest": self.native_family,
            "coverage_arguments": {}, "continuation_arguments": {}}), encoding="utf-8")
        native_admission = patch('msplatform.applications.mr_condition_execution._hold_condition_native_family',
            return_value=(dict(producer_manifest=self.native_family, family_receipt=file_record(receipt)), []))
        native_admission.start()
        self.addCleanup(native_admission.stop)
        self.plan = self.root / "plan.json"
        self.plan.write_text('{"fixture":"plan"}', encoding="utf-8")
        self.original_process = RunSession.run_process

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def invoke(self, run_id: str, *, failed: bool = False, receipt: Path | None = None):
        from msplatform.applications.mr_condition_execution import run_condition

        def transport(session, operation_id, **kwargs):
            status = "failed" if failed else "success"
            summary = dict(schema_version=1, role="mr_condition_summary",
                status=status, workflow_outcome=None if failed else "within_tolerance", K=25.5,
                accelerator_y_mm=-55.0)
            if failed:
                summary.update(failure_stage="fixed_grid_stripe_seed", reason="INERT_FIRST_PHYSICAL_STAGE")
            code = "import json,pathlib,sys;pathlib.Path(sys.argv[1]).write_text(json.dumps(" + repr(summary) + "),encoding='utf8');sys.exit(" + ("7" if failed else "0") + ")"
            kwargs.update(executable=Path(sys.executable), arguments=["-c", code, str(session.artifact_run_dir/"summary.json")])
            return self.original_process(session, operation_id, **kwargs)

        environment = dict(MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN="",
            MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID="", MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE="")
        with patch.dict(os.environ, environment), patch(
                "msplatform.execution.run_session.RunSession.run_process", new=transport):
            return run_condition(self.context, artifact_store=self.store,
                condition_path=self.condition, context_path=self.context_path, composition_plan_path=self.plan,
                run_id=run_id, receipt_path=receipt,
                stripe_reuse_run_manifest=self.plan, continuation_reuse_run_manifest=self.plan)

    def test_public_grid_keeps_the_first_stopped_stage_and_does_not_dispatch_its_successor(self):
        from contextlib import redirect_stdout
        from io import StringIO

        from msplatform.cli import main
        from msplatform.execution.owner import current_managed_native_store
        from msplatform.io.manifest_records import file_record

        grid = self.root / 'grid.json'
        grid.write_text(json.dumps(dict(schema_version=1, role='mr_condition_grid_input', conditions=[
            {'K':25.5, 'accelerator_y':-55.}, {'K':24.5, 'accelerator_y':-50.}])), encoding='utf-8')
        host = self.root / 'host.json'
        names = ('workspace', 'python_executable', 'powershell_executable', 'host_state_path', 'policy_path',
                 'execution_root', 'capacity_policy_path', 'stage_policy_path')
        host.write_text(json.dumps(dict({name:str(getattr(self.context, name)) for name in names},
            tools={name:str(value) for name, value in self.context.tools.items()})), encoding='utf-8')
        scope_path = self.root / 'local.json'
        scope_path.write_bytes(b'{"local_scope":"software fixture"}\n')
        seen = []

        def stop_in_first_native_action(session, operation_id, **kwargs):
            enclosing = current_managed_native_store()
            seen.append((operation_id, session.mode, enclosing['parent_run_id']))
            args = kwargs['arguments']
            for name, source in [('condition', Path(args[args.index('-ConditionPath')+1])),
                                 ('composition_plan', self.plan), ('local_scope', scope_path)]:
                frozen = session.declare_file(session.input_dir / (name+'.json'), 'required_evidence')
                self.assertEqual(source.read_bytes(), Path(args[args.index('-'+{
                    'condition':'ConditionPath', 'composition_plan':'CompositionPlanPath',
                    'local_scope':'LocalScopePath'}[name])+1]).read_bytes())
                frozen.write_bytes(source.read_bytes())
                session.add_input(name, file_record(frozen,'required_evidence'))
            document = dict(schema_version=1, role='mr_condition_summary', status='failed', reason='INERT_NATIVE_STOP')
            code = ('import json,pathlib,sys; '
                    f'pathlib.Path(sys.argv[1]).write_text(json.dumps({document!r}), encoding="utf-8"); sys.exit(7)')
            kwargs.update(executable=Path(sys.executable), arguments=['-c', code, str(session.artifact_run_dir/'summary.json')])
            return self.original_process(session, operation_id, **kwargs)

        argv = ['mr-condition-grid', '--conditions', str(grid), '--condition-context', str(self.context_path),
                '--composition-plan', str(self.plan), '--local-scope', str(scope_path), '--host-context', str(host),
                '--artifact-root', str(self.store.root), '--origin', '20261203_150000',
                '--run-id', '20261203_160000__test__python__mr-condition-grid']
        environment = dict(MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN='',
            MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID='', MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE='')
        with patch.dict(os.environ, environment), patch(
                'msplatform.execution.run_session.RunSession.run_process', new=stop_in_first_native_action), redirect_stdout(StringIO()) as output:
            self.assertEqual(main(argv), 1)
        result = json.loads(output.getvalue())
        self.assertEqual(seen,[('condition_prepare', 'mr_condition', result['store_run_id'])])
        self.assertEqual(result['status'],'failed')
        parent = Path(result['manifest']['path']).parent
        state = json.loads((parent/'results/condition_grid_checkpoint.json').read_text(encoding='utf-8'))
        self.assertEqual([(row['terminal_state'],row['attempt_count']) for row in state['conditions']], [('failed',1),('pending',0)])
        child = json.loads(Path(state['conditions'][0]['run_manifest']['path']).read_text(encoding='utf-8'))
        self.assertEqual(child['status'],'failed')
        self.assertFalse((parent/'results/condition_grid_comparison.json').exists())
        self.assertEqual(scope_path.read_bytes(),b'{"local_scope":"software fixture"}\n')

    def test_store_success_cold_read_and_public_recovery(self) -> None:
        result = self.invoke("20261128_010000__test__python__store-condition")
        self.assertEqual(result["status"], "success")
        self.assertEqual(self.store.run_status(result["store_run_id"])["execution_status"], "succeeded")
        self.assertTrue(self.store.inspect_run(result["store_run_id"]).is_dir())
        before = Path(result["manifest"]["path"]).read_bytes()
        self.assertFalse(self.store.recover_run_publication(result["store_run_id"]))
        self.assertEqual(Path(result["manifest"]["path"]).read_bytes(), before)

    def test_store_failure_preserves_stage_and_result_receipt(self) -> None:
        receipt = self.root / "condition-result.json"
        result = self.invoke("20261128_010001__test__python__store-condition-failure", failed=True, receipt=receipt)
        self.assertEqual(result["status"], "failed")
        summary = json.loads(Path(result["run_directory"], "summary.json").read_text(encoding="utf-8-sig"))
        self.assertEqual(summary["failure_stage"], "fixed_grid_stripe_seed")
        published = json.loads(receipt.read_text(encoding="utf-8-sig"))
        self.assertTrue(Path(published["manifest"]["path"]).is_file())
        self.assertEqual(self.store.run_status(result["store_run_id"])["execution_status"], "failed")

    def invoke_prism_chain(self, run_id: str, *, fail_continuation: bool = False,
                           fail_candidate: bool = False, fail_workpoint: bool = False,
                           exercise_broker: bool = False, exercise_safe_exit: bool = False,
                           exercise_candidate_workpoint: bool = False,
                           exercise_source: bool = False, exercise_fixed_grid: bool = False,
                           exercise_screening: bool = False, exercise_simion_field: bool = False,
                           fail_source: bool = False, fail_screening: bool = False,
                           fail_field: bool = False):
        from msplatform.applications.mr_condition_execution import run_condition

        # These tests replace the calculation process leaf, while admission,
        # freezing, RunSession, child publication and parent Store stay real.
        from tests.components.multi_reflection_tof.analysis.test_mr_prism_actions import inputs as prism_inputs
        from msplatform.applications.mr_prism_coverage import _TRANSPORT_OPTIONS
        from msplatform.applications.mr_prism_continuation import _CONTINUATION_OPTIONS
        prism_args = prism_inputs(self.root / (run_id + '-prism-source'))
        model = Path(prism_args['ContractPath'])
        condition_model = self.root / (run_id + '-condition-contract.json')
        physical = json.loads(model.read_bytes())
        physical['nominal']['target_drift_period_ratio'] = 25.5
        physical['accelerator']['focus_y_anchor']['project_y_mm'] = -55.0
        condition_model.write_text(json.dumps(physical), encoding='utf-8')
        from msplatform.inputs.mr_physical_model import read_current_physical_model
        read_current_physical_model(condition_model)
        parameter_names = [name for name, _, _ in _TRANSPORT_OPTIONS] + [
            'StageAMaximumReducedTimeMmPerSqrtV', 'StageBMaximumReducedTimeMmPerSqrtV']
        context_document = json.loads(self.context_path.read_bytes())
        context_document['coverage_arguments'] = {name: prism_args[name] for name in parameter_names + [
            'SobolSampleCount', 'LocalP1ValuesV', 'LocalP2ValuesV', 'WorkerCount']}
        context_document['continuation_arguments'] = {name: prism_args[name] for name in parameter_names}
        context_document['continuation_arguments'].update({name: 1 for name, _, _ in _CONTINUATION_OPTIONS})
        self.context_path.write_text(json.dumps(context_document), encoding='utf-8')

        operations = []
        broker_calls = []
        broker_results = {}

        def write_assessment_state(state_path):
            candidate_id = run_id.split("__", 1)[0] + "__sim__simion__mrtof-condition-assessment"
            state_path.write_text(json.dumps({
                "assessment_arguments": {"RunId": candidate_id},
                "providerManifest": str(self.plan), "acceleratorReceipt": str(self.plan),
                "provider": {"exit_energy_acceptance": {}}, "slowEnergy": 5.0, "sourceYOffset": -1.0,
                "k": 25.5, "acceleratorY": -55.0, "stripeManifest": str(self.plan),
                "safeExitManifest": str(self.plan), "safeExitRun": str(self.plan.parent),
                "coverageManifest": str(self.plan),
                "continuationManifest": str(self.plan), "workpointManifest": str(self.plan),
            }), encoding="utf-8")

        def transport(session, operation_id, **kwargs):
            operations.append((session.run_id, operation_id))
            from msplatform.io.manifest_records import file_record
            if (operation_id == "source_action" and not fail_source) or operation_id == "fixed_grid_action":
                # Real installed deterministic software worker; no native solver.
                return self.original_process(session, operation_id, **kwargs)
            summary_path = session.artifact_run_dir / "summary.json"
            code = "import sys;sys.exit(0)"

            def request_child(kind, operation, child_run_id, arguments=None):
                directory = Path(kwargs["environment"]["MASS_SPECTROMETRY_OA_MR_BROKER_DIRECTORY"])
                source = session.declare_file(session.input_dir/("fixture_"+operation+"_arguments.json"), "required_evidence")
                output = session.declare_file(session.result_dir/("fixture_"+operation+"_result.json"), "required_evidence")
                source.write_text(json.dumps(arguments or {"RunId": child_run_id}), encoding="utf-8")
                request = session.declare_file(directory/("fixture-"+operation+".request.json"), "required_evidence")
                envelope = {"request_path": str(source), "output_path": str(output)}
                if kind is not None:
                    envelope["kind"] = kind
                request.write_text(json.dumps(envelope), encoding="utf-8")
                deadline = time.monotonic()+60
                while not output.is_file():
                    if time.monotonic() > deadline:
                        raise TimeoutError("inert "+operation+" broker request did not complete")
                    time.sleep(.01)
                value = json.loads(output.read_text(encoding="utf-8-sig"))
                broker_results[operation] = value
                return value

            if operation_id == "condition_prepare":
                state_path = Path(kwargs["arguments"][kwargs["arguments"].index("-ConditionStatePath") + 1])
                safe_exit = Path(prism_args["AcceleratorExitRunManifest"])
                if exercise_safe_exit:
                    child_id = run_id.split("__", 1)[0] + "__sim__simion__mrtof-condition-safe-exit"
                    child = request_child(None, "safe_exit", child_id)
                    if child.get("status") != "success":
                        raise RuntimeError("safe-exit Store child failed")
                    safe_exit = Path(child["manifest"]["path"])
                    if child["run_directory"] != str(safe_exit.parent) or not safe_exit.is_file():
                        raise RuntimeError("safe-exit did not return its actual Store manifest")
                state_path.write_text(json.dumps({
                    "frozenOaComponentContract": prism_args["AcceleratorComponentContractPath"], "oaGeometryProfileId": "fixture-profile",
                    "stripeManifest": prism_args["FixedMirrorStripeRunManifest"], "safeExitManifest": str(safe_exit),
                    "conditionContract": str(condition_model),
                }), encoding="utf-8")
                session.add_input('condition_prism_handoff', file_record(state_path, 'required_evidence'))
            elif operation_id == "condition_resume":
                state_path = Path(kwargs["arguments"][kwargs["arguments"].index("-ConditionWorkpointStatePath") + 1])
                workpoint_id = run_id.split("__", 1)[0] + "__sim__simion__mrtof-condition-n1-workpoint"
                state_path.write_text(json.dumps({
                    "workpoint_arguments": {"RunId": workpoint_id},
                    "coverageManifest": str(self.plan), "continuationManifest": str(self.plan),
                }), encoding="utf-8")
                session.add_input('condition_workpoint_handoff', file_record(state_path, 'required_evidence'))
            elif operation_id == "condition_after_workpoint":
                state_path = Path(kwargs["arguments"][kwargs["arguments"].index("-ConditionAssessmentStatePath") + 1])
                write_assessment_state(state_path)
                session.add_input('condition_assessment_handoff', file_record(state_path, 'required_evidence'))
            else:
                if exercise_source and operation_id == "workpoint_assessment_action" and not fail_candidate:
                    directory = Path(kwargs["environment"]["MASS_SPECTROMETRY_OA_MR_BROKER_DIRECTORY"])
                    source = session.declare_file(session.input_dir/"fixture_source_arguments.json", "required_evidence")
                    output = session.declare_file(session.result_dir/"fixture_source_result.json", "required_evidence")
                    from tests.components.multi_reflection_tof.analysis.test_bunch_source_and_schedule import (
                        BunchSourceAndScheduleTest, CANDIDATE_DEFINITION, GEOMETRY_CONTRACT,
                    )
                    provider = BunchSourceAndScheduleTest._write_provider_receipt(session.input_dir / "fixture_provider.json")
                    source.write_text(json.dumps(dict(RunId="20261128_010010__analysis__python__fixture-source",
                        SourceDefinitionPath=str(CANDIDATE_DEFINITION), GeometryContractPath=str(GEOMETRY_CONTRACT),
                        AcceleratorProviderReceiptPath=str(provider), PythonExe=str(self.context.python_executable),
                        WorkspaceRoot=str(self.context.workspace), ArtifactRoot=str(self.store.root))), encoding="utf-8")
                    request = directory/"fixture-source.source.request.json"
                    request.write_text(json.dumps({"kind": "source_publication", "request_path": str(source),
                        "output_path": str(output)}), encoding="utf-8")
                    deadline = time.monotonic()+60
                    while not output.is_file():
                        if time.monotonic() > deadline:
                            raise TimeoutError("inert source broker request did not complete")
                        time.sleep(.01)
                    broker_results["source"] = json.loads(output.read_text(encoding="utf-8-sig"))
                if exercise_candidate_workpoint and operation_id == "workpoint_assessment_action" and not fail_candidate:
                    directory = Path(kwargs["environment"]["MASS_SPECTROMETRY_OA_MR_BROKER_DIRECTORY"])
                    source = session.declare_file(session.input_dir/"fixture_reclosure_arguments.json", "required_evidence")
                    output = session.declare_file(session.result_dir/"fixture_reclosure_result.json", "required_evidence")
                    source.write_text(json.dumps({"RunId": "20261128_010009__test__python__fixture-reclosure"}), encoding="utf-8")
                    request = directory/"fixture-reclosure.workpoint.request.json"
                    request.write_text(json.dumps({"kind": "workpoint", "request_path": str(source),
                        "output_path": str(output)}), encoding="utf-8")
                    deadline = time.monotonic()+60
                    while not output.is_file():
                        if time.monotonic() > deadline:
                            raise TimeoutError("inert candidate workpoint broker request did not complete")
                        time.sleep(.01)
                    if json.loads(output.read_text(encoding="utf-8-sig")).get("status") != "success":
                        raise RuntimeError("candidate workpoint broker returned failure")
                if exercise_fixed_grid and operation_id == "workpoint_action" and not fail_workpoint:
                    from tests.components.multi_reflection_tof.analysis.test_downstream_fixed_grid_workpoint import (
                        DownstreamFixedGridWorkpointTests as AuditFixture,
                    )

                    source_root = self.root / "fixed-grid-source"
                    source_root.mkdir()
                    contract = source_root / "contract.json"
                    contract.write_text(json.dumps(AuditFixture._contract()), encoding="utf-8")
                    baseline, perturbations, _ = AuditFixture._fixture()
                    sources = {}
                    roles = ("BaselineManifest", "Stripe1PerturbationManifest", "Stripe2PerturbationManifest",
                             "Prism1PerturbationManifest", "Prism2PerturbationManifest")
                    for role, trial in zip(roles, [baseline, *perturbations], strict=True):
                        manifest = AuditFixture._write_trial(source_root / role, trial)
                        document = json.loads(manifest.read_text(encoding="utf-8"))
                        document["inputs"] = {}
                        manifest.write_text(json.dumps(document), encoding="utf-8")
                        sources[role] = str(manifest)
                    child_id = "20261128_010011__analysis__python__fixture-audit"
                    audit = request_child("fixed_grid", "fixed_grid", child_id,
                        dict(sources, RunId=child_id, ContractPath=str(contract), WorkspaceRoot=str(self.context.workspace),
                             ArtifactRoot=str(self.store.root), PythonExe=str(self.context.python_executable)))
                    if audit.get("status") != "success":
                        raise RuntimeError(f"fixed-grid child did not publish its proposal: {audit}")
                if exercise_broker and operation_id == "workpoint_action" and not fail_workpoint:
                    directory = Path(kwargs["environment"]["MASS_SPECTROMETRY_OA_MR_BROKER_DIRECTORY"])
                    source = session.declare_file(session.input_dir/"fixture_oa_request.json", "required_evidence")
                    output = session.declare_file(session.result_dir/"fixture_oa_result.json", "required_evidence")
                    source.write_text("{}", encoding="utf-8")
                    request = directory/"fixture-flight.request.json"
                    request.write_text(json.dumps({"request_path": str(source), "output_path": str(output)}), encoding="utf-8")
                    deadline = time.monotonic()+60
                    while not output.is_file():
                        if time.monotonic() > deadline:
                            raise TimeoutError("inert OA閳ユ彈R broker request did not complete")
                        time.sleep(.01)
                child_failed = False
                if exercise_screening and operation_id == "workpoint_action" and not fail_workpoint:
                    child_id = run_id.split("__", 1)[0] + "__sim__simion__fixture-screening"
                    result = request_child("screening", "screening", child_id, dict(RunId=child_id,
                        WorkpointRunPath=str(self.root), BunchSourceReceiptPath=str(self.plan)))
                    child_failed = result.get("status") != "success"
                    if not fail_screening:
                        if child_failed:
                            raise RuntimeError(f"screening typed application failed: {result}")
                        manifest = Path(result["manifest"]["path"])
                        if result["run_directory"] != str(manifest.parent) or not manifest.is_file():
                            raise RuntimeError("screening did not return its exact Store manifest")
                if exercise_simion_field and operation_id == "workpoint_assessment_action" and not fail_candidate:
                    child_id = run_id.split("__", 1)[0] + "__test__python__fixture-field"
                    provider_request = session.declare_file(session.input_dir/"fixture_field_request.json", "required_evidence")
                    provider_request.write_text("{}", encoding="utf-8")
                    arguments = dict(RunId=child_id, RequestPath=str(provider_request), Approved=True,
                        PythonExe=str(self.context.python_executable), HostContextJson="{}")
                    result = request_child("field_simion", "field", child_id, arguments)
                    child_failed = result.get("status") != "success"
                    if not fail_field:
                        if child_failed:
                            raise RuntimeError(f"provider refused the exact fixture request: {result}")
                        config = json.loads((Path(result["run_directory"])/"run_config.json").read_text(encoding="utf-8-sig"))
                        request = json.loads((Path(result["run_directory"])/"inputs/execution_request.json").read_text(encoding="utf-8-sig"))
                        if config["artifact_retention"]["class"] != "solver_review":
                            raise RuntimeError("provider retention was compacted")
                        if request["capacity"]["committed_new_bytes"] != 123456:
                            raise RuntimeError("provider declared budget differs")
                failed = (child_failed
                          or (fail_continuation and operation_id == "continuation_action")
                          or (fail_candidate and operation_id == "workpoint_assessment_action")
                          or (fail_workpoint and operation_id == "workpoint_action")
                          or (fail_source and operation_id == "source_action")
                          or (fail_field and operation_id == "field_action"))
                role = {
                    "condition_finalize": "mr_condition_summary",
                    "coverage_action": "mrtof_two_prism_segmented_voltage_branch_coverage",
                    "continuation_action": "mrtof_two_prism_segmented_voltage_branch_continuation",
                    "workpoint_assessment_action": "mrtof_workpoint_assessment_summary",
                    "workpoint_action": "mrtof_downstream_workpoint_iteration_summary",
                    "source_action": "mrtof_deterministic_bunch_source_run_summary",
                    "fixed_grid_action": "mrtof_downstream_fixed_grid_workpoint_summary",
                    "field_action": "mrtof_static_field_provider_summary",
                }[operation_id]
                summary = dict(schema_version=1, role=role,
                    status="failed" if failed else "continuation_complete"
                    if operation_id == "continuation_action" else "success")
                if operation_id == 'workpoint_action':
                    summary['run_id'] = session.run_id
                    summary['scientific_status'] = summary['status']
                if failed:
                    summary.update(failure_stage=operation_id, reason="INERT_"+operation_id.upper()+"_FAILURE")
                if operation_id in {'coverage_action', 'continuation_action'}:
                    from msplatform.io.manifest_records import file_record
                    argv = kwargs['arguments']
                    def option(name):
                        return Path(argv[argv.index(name) + 1])
                    contract_sha = file_record(option('--contract'))['sha256']
                    summary['inputs'] = {'contract_sha256': contract_sha}
                    summary['controlled_process_fixture'] = True
                    if operation_id == 'coverage_action':
                        summary['status'] = 'coverage_complete'
                    else:
                        summary['inputs']['coverage_summary_sha256'] = file_record(option('--coverage-summary'))['sha256']
                    option('--source-receipt-output').write_text(
                        json.dumps({'role':'inert_recorded_source_projection_fixture'}), encoding='utf-8')
                if operation_id == "field_action":
                    payload = session.artifact_run_dir/"simion/field.pa"
                    payload.parent.mkdir(parents=True, exist_ok=True)
                    payload.write_bytes(b"fixture-field")
                    binding = session.artifact_run_dir/"inputs/field_binding.json"
                    binding.write_text("{}", encoding="utf-8")
                    window = session.artifact_run_dir/"windows/window-001"
                    window.mkdir(parents=True, exist_ok=True)
                    (window/"run_manifest.json").write_text('{"status":"success"}', encoding="utf-8")
                    summary["field_binding"] = str(binding)
                if operation_id in {"condition_finalize", "workpoint_assessment_action"}:
                    summary.update(workflow_outcome="within_tolerance", K=25.5, accelerator_y_mm=-55.0)
                code = ("import json,pathlib,sys;pathlib.Path(sys.argv[1]).write_text(json.dumps("
                        + repr(summary) + "),encoding='utf8');sys.exit(" + ("7" if failed else "0") + ")")
            kwargs.update(executable=Path(sys.executable),
                arguments=(["-c", code] if operation_id in {"condition_prepare", "condition_resume", "condition_after_workpoint"}
                           else ["-c", code, str(summary_path)]))
            return self.original_process(session, operation_id, **kwargs)

        def fake_run_oa_mr(*, context, artifact_store, request_path):
            from msplatform.execution.owner import current_managed_native_store
            scope = current_managed_native_store()
            broker_calls.append(dict(parent_store=scope is not None and scope['store'] is artifact_store,
                request_path=request_path))
            request = json.loads(request_path.read_text(encoding="utf-8-sig"))
            if request.get('run_id') == 'fixture-cohort':
                from msplatform.io.manifest_records import file_record
                cohort = self.root/'recorded-screening-cohort'
                cohort.mkdir(exist_ok=True)
                gate = cohort/'bunch_collection_gate.json'
                gate.write_text(json.dumps(dict(hard_stop=False)), encoding='utf-8')
                (cohort/'summary.json').write_text(json.dumps(dict(source_particle_count=1000,
                    stripe_biases_v=[1, 2], prism_voltages_v=[3, 4], accelerator_pulse=dict(mode='static'),
                    source_cohort=dict(mother_particle_count=1000, selection=dict(parent_particle_states_sha256='a'*64)))), encoding='utf-8')
                manifest = cohort/'run_manifest.json'
                manifest.write_text(json.dumps(dict(outputs=[file_record(gate)])), encoding='utf-8')
                value = dict(status='success', run_id='fixture-cohort', run_directory=str(cohort), manifest=file_record(manifest))
                broker_results['cohort'] = value
                return value
            selected_run_id = request.get("run_id", request.get("RunId"))
            if exercise_safe_exit and selected_run_id == run_id.split("__", 1)[0] + "__sim__simion__mrtof-condition-safe-exit":
                # Publish through the real nested owner. These fixture bytes are
                # borrowed from the already-tested prism admission fixture;
                # no finite-3D solver or physical qualification is simulated.
                from msplatform.execution.completion import no_particle_batch_completion_api
                from msplatform.execution.owner import run_managed_stage
                from msplatform.io.manifest_records import file_record, freeze_file
                fixture_manifest = Path(prism_args["AcceleratorExitRunManifest"])
                fixture_records = json.loads(fixture_manifest.read_bytes())["outputs"]

                def publish(session):
                    outputs = []
                    for record in fixture_records:
                        original = Path(record["path"])
                        target = session.declare_file(session.result_dir / original.name, "required_evidence")
                        copied = freeze_file(original, target, retention_role="required_evidence")
                        self.assertEqual(copied["sha256"], record["sha256"])
                        session.add_input(original.stem, file_record(original, "required_evidence"))
                        outputs.append(str(target))
                    return dict(status="success", summary={"status": "success", "fixture": "safe_exit_broker"},
                                output_paths=outputs, required_output_paths=outputs,
                                retention_preserve_paths=[], manifest_extra_fields={})

                child = run_managed_stage(context, artifact_store=artifact_store,
                    descriptor=dict(project="instrument_assembly", mode="oa_mr", software=[]),
                    run_id=selected_run_id, payload={"fixture": "safe_exit_broker"},
                    committed_new_bytes=65536, commitment_inputs=[file_record(fixture_manifest), *fixture_records],
                    retention={"policy_version": 1, "class": "compact"}, expected_operation_ids=(),
                    operation_dependencies={}, action=publish, completion_api=no_particle_batch_completion_api,
                    action_record=file_record(Path(__file__), "required_evidence"))
                return dict(child, run_id=selected_run_id)
            return dict(status='success', run_id=request.get("run_id", request.get("RunId", "fixture-flight")),
                run_directory=str(self.plan.parent), manifest={'path': str(self.plan)})

        def recorded_screening_admission(arguments, session, *, source_stack=None):
            # Recorded science fixture; the real screening action and its bound
            # source, typed dispatch, Store publication and recovery stay active.
            if fail_screening:
                raise ValueError('INERT_SCREENING_SCIENTIFIC_FAILURE')
            source = session.declare_file(session.input_dir/'recorded_source.json', 'required_evidence')
            source.write_text(json.dumps(dict(mother_particle_count=1000, particle_states_sha256='a'*64)), encoding='utf-8')
            return dict(purpose='', count=1000, voltages=[1, 2, 3, 4], static=False,
                selected=None, binding=None, source=source, initial=None, child=dict(run_id='fixture-cohort'))

        environment = dict(MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN="",
            MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID="", MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE="")
        with patch.dict(os.environ, environment), patch(
                "msplatform.execution.run_session.RunSession.run_process", new=transport), patch(
                "msplatform.applications.oa_mr._run_oa_mr", new=fake_run_oa_mr), patch(
                "msplatform.applications.mr_bunch_screening._admit", new=recorded_screening_admission), patch(
                "msplatform.applications.mr_bunch_screening._verify"), patch(
                "msplatform.applications.mr_native_field.compile_request", return_value={
                    "committed_new_bytes": 123456}), (patch(
                        'msplatform.applications.mr_workpoint_audit._hold_trial_sources') if exercise_screening else nullcontext()):
            result = run_condition(self.context, artifact_store=self.store,
                condition_path=self.condition, context_path=self.context_path, composition_plan_path=self.plan,
                run_id=run_id)
        self.broker_calls = broker_calls
        self.broker_results = broker_results
        return result, operations

    def test_prism_children_share_condition_parent_and_reopen_idempotently(self) -> None:
        from msplatform.execution.owner import recover_managed_native_store_stage
        from msplatform.execution.manifest_verification import verify_run_manifest
        from msplatform.adapters.simion.native_completion import retention_api
        from msplatform.results.mr_prism_records import read_prism_records

        result, operations = self.invoke_prism_chain("20261128_010004__test__python__store-prism-chain")
        self.assertEqual(result["status"], "success")
        self.assertEqual([name for _, name in operations], [
            "condition_prepare", "coverage_action", "continuation_action", "condition_resume",
            "workpoint_action", "condition_after_workpoint", "workpoint_assessment_action", "condition_finalize"])
        with self.store._db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM run_execution").fetchone()[0], 1)
            stages = dict(db.execute("SELECT run_id,asset_id FROM native_run_ids").fetchall())
        self.assertEqual(len(stages), 5)
        parent_manifest = Path(result['manifest']['path'])
        verify_run_manifest(parent_manifest, require_status='success', retention_api=retention_api)
        original_records = {}
        cold_prism_count = 0
        for run_id, asset_id in stages.items():
            asset = self.store.asset_status(asset_id)
            self.assertEqual(asset["state"], "ready")
            manifest = asset['path'] / 'runs' / run_id / 'run_manifest.json'
            self.assertTrue(manifest.is_file())
            manifest_document = json.loads(manifest.read_bytes())
            if manifest_document['mode'] in {
                    'two_prism_segmented_voltage_branch_coverage',
                    'two_prism_segmented_voltage_branch_continuation'}:
                cold_prism_count += 1
                verify_run_manifest(manifest, require_status='success', retention_api=retention_api)
                self.assertEqual(read_prism_records(manifest, require_current=True)['model_input_version'], 2)
                summary = json.loads((manifest.parent / 'summary.json').read_bytes())
                self.assertEqual(summary['status'], 'success')
                self.assertIn(summary['scientific_status'], ('coverage_complete', 'continuation_complete'))
                for name in ('run_manifest.json', 'summary.json', 'run_config.json'):
                    path = manifest.parent / name
                    original_records[path] = path.read_bytes()
            self.assertFalse(recover_managed_native_store_stage(self.store, asset_id, context=self.context))
            self.assertFalse(self.store.recover_run_publication(result["store_run_id"]))
        self.assertEqual(cold_prism_count, 2)
        self.assertEqual(original_records, {path: path.read_bytes() for path in original_records})
        verify_run_manifest(parent_manifest, require_status='success', retention_api=retention_api)

    def test_continuation_failure_stops_resume_and_preserves_failed_child(self) -> None:
        result, operations = self.invoke_prism_chain(
            "20261128_010005__test__python__store-prism-failure", fail_continuation=True)
        self.assertEqual(result["status"], "failed")
        self.assertEqual([name for _, name in operations], [
            "condition_prepare", "coverage_action", "continuation_action"])
        self.assertEqual(self.store.run_status(result["store_run_id"])["execution_status"], "failed")
        with self.store._db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM run_execution").fetchone()[0], 1)
            asset_id = db.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?",
                ("20261128_010005__analysis__python__mrtof-condition-prism-continuation",)).fetchone()[0]
        self.assertEqual(self.store.asset_status(asset_id)["state"], "failed")
        from msplatform.execution.manifest_verification import verify_run_manifest
        from msplatform.adapters.simion.native_completion import retention_api
        from msplatform.results.mr_prism_records import read_prism_records
        failed_run = self.store.asset_status(asset_id)['path'] / 'runs' / '20261128_010005__analysis__python__mrtof-condition-prism-continuation'
        child_manifest = failed_run / 'run_manifest.json'
        parent_manifest = Path(result['manifest']['path'])
        originals = {path: path.read_bytes() for path in (
            child_manifest, failed_run / 'summary.json', parent_manifest,
            Path(result['run_directory']) / 'summary.json')}
        verify_run_manifest(child_manifest, require_status='failed', retention_api=retention_api)
        verify_run_manifest(parent_manifest, require_status='failed', retention_api=retention_api)
        with self.assertRaisesRegex(ValueError, 'unsupported identity'):
            read_prism_records(child_manifest, require_current=True)
        observed = json.loads((failed_run / 'logs/operation_0001.process.json').read_bytes())
        self.assertEqual(observed['observation']['exit_code'], 7)
        self.assertEqual(originals, {path: path.read_bytes() for path in originals})
        self.assertFalse((Path(result['run_directory']) / 'inputs/condition_assessment_handoff.json').exists())
        self.assertFalse((Path(result['run_directory']) / 'inputs/condition_workpoint_handoff.json').exists())
        summary = json.loads(Path(result["run_directory"], "summary.json").read_text(encoding="utf-8-sig"))
        self.assertIn("INERT_CONTINUATION_ACTION_FAILURE", summary["reason"])

    def test_candidate_failure_stops_finalize_and_preserves_failed_child(self) -> None:
        run_id = "20261128_010006__test__python__store-candidate-failure"
        result, operations = self.invoke_prism_chain(run_id, fail_candidate=True)
        self.assertEqual(result["status"], "failed")
        self.assertEqual([name for _, name in operations], [
            "condition_prepare", "coverage_action", "continuation_action", "condition_resume",
            "workpoint_action", "condition_after_workpoint", "workpoint_assessment_action"])
        with self.store._db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM run_execution").fetchone()[0], 1)
            asset_id = db.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?",
                ("20261128_010006__sim__simion__mrtof-condition-assessment",)).fetchone()[0]
        self.assertEqual(self.store.asset_status(asset_id)["state"], "failed")
        summary = json.loads(Path(result["run_directory"], "summary.json").read_text(encoding="utf-8-sig"))
        self.assertEqual(summary["failure_stage"], "workpoint_assessment")
        self.assertIn("INERT_WORKPOINT_ASSESSMENT_ACTION_FAILURE", summary["reason"])

    def test_workpoint_failure_stops_resume_and_candidate(self) -> None:
        result, operations = self.invoke_prism_chain(
            "20261128_010007__test__python__store-workpoint-failure", fail_workpoint=True)
        self.assertEqual(result["status"], "failed")
        self.assertEqual([name for _, name in operations], [
            "condition_prepare", "coverage_action", "continuation_action", "condition_resume", "workpoint_action"])
        with self.store._db() as db:
            asset_id = db.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?",
                ("20261128_010007__sim__simion__mrtof-condition-n1-workpoint",)).fetchone()[0]
        self.assertEqual(self.store.asset_status(asset_id)["state"], "failed")
        condition = json.loads(Path(result["manifest"]["path"]).read_text(encoding="utf-8-sig"))
        handoff_path = Path(condition["run_config"]["path"]).parent / "inputs/condition_workpoint_handoff.json"
        handoff = json.loads(handoff_path.read_text(encoding="utf-8-sig"))
        failed_manifest = Path(self.store.asset_status(asset_id)["path"]) / "runs" / handoff["workpoint_arguments"]["RunId"] / "run_manifest.json"
        self.assertEqual(Path(handoff["workpoint_manifest"]["path"]), failed_manifest)
        self.assertEqual(handoff["workpoint_manifest"]["sha256"].lower(), hashlib.sha256(failed_manifest.read_bytes()).hexdigest())

    def test_oa_mr_broker_executes_in_parent_store_scope(self) -> None:
        result, operations = self.invoke_prism_chain(
            "20261128_010008__test__python__store-workpoint-broker", exercise_broker=True)
        self.assertEqual(result["status"], "success")
        self.assertIn("workpoint_action", [name for _, name in operations])
        self.assertEqual(len(self.broker_calls), 1)
        self.assertTrue(self.broker_calls[0]["parent_store"])
        self.assertEqual(self.broker_calls[0]["request_path"].name, "fixture_oa_request.json")

    def test_safe_exit_uses_parent_oa_mr_broker_and_returned_manifest(self) -> None:
        result, operations = self.invoke_prism_chain(
            "20261128_010017__test__python__store-safe-exit", exercise_safe_exit=True)
        self.assertEqual(result["status"], "success")
        self.assertEqual(operations[0][1], "condition_prepare")
        self.assertEqual(len(self.broker_calls), 1)
        self.assertTrue(self.broker_calls[0]["parent_store"])
        self.assertEqual(self.broker_calls[0]["request_path"].name, "fixture_safe_exit_arguments.json")
        self.assertEqual(self.broker_results["safe_exit"]["run_id"],
            "20261128_010017__sim__simion__mrtof-condition-safe-exit")

    def test_candidate_reclosure_uses_nested_workpoint_store_stage(self) -> None:
        result, operations = self.invoke_prism_chain(
            "20261128_010009__test__python__store-candidate-reclosure", exercise_candidate_workpoint=True)
        self.assertEqual(result["status"], "success")
        self.assertIn("workpoint_assessment_action", [name for _, name in operations])
        self.assertIn("20261128_010009__test__python__fixture-reclosure",
            [run_id for run_id, name in operations if name == "workpoint_action"])
        with self.store._db() as db:
            asset_id = db.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?",
                ("20261128_010009__test__python__fixture-reclosure",)).fetchone()[0]
        self.assertEqual(self.store.asset_status(asset_id)["state"], "ready")

    def test_source_leaf_uses_parent_store(self) -> None:
        source_result, source_operations = self.invoke_prism_chain(
            "20261128_010010__test__python__store-source-leaf", exercise_source=True)
        self.assertEqual(source_result["status"], "success")
        self.assertIn("source_action", [name for _, name in source_operations])
        self.assertEqual(self.broker_results["source"]["status"], "success")

    def test_fixed_grid_leaf_uses_parent_store(self) -> None:
        audit_result, audit_operations = self.invoke_prism_chain(
            "20261128_010011__test__python__store-audit-leaf", exercise_fixed_grid=True)
        self.assertEqual(audit_result["status"], "success")
        self.assertIn("fixed_grid_action", [name for _, name in audit_operations])
        proposal_path = Path(self.broker_results["fixed_grid"]["run_directory"]) / "results/downstream_fixed_grid_workpoint.json"
        proposal = json.loads(proposal_path.read_text(encoding="utf-8"))
        self.assertEqual(proposal["classification"]["status"], "square_exact")

    def test_screening_and_cohort_use_nested_store_manifests(self) -> None:
        from msplatform.execution.owner import recover_managed_native_store_stage

        result, operations = self.invoke_prism_chain(
            "20261128_010012__test__python__store-screening", exercise_screening=True)
        self.assertEqual(result["status"], "success")
        self.assertNotIn("screening_action", [name for _, name in operations])
        self.assertTrue(self.broker_calls[-1]['parent_store'])
        self.assertEqual(self.broker_results["cohort"]["status"], "success")
        screening = self.broker_results["screening"]
        self.assertEqual(Path(screening["manifest"]["path"]).parent, Path(screening["run_directory"]))
        with self.store._db() as db:
            asset_id = db.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?",
                ("20261128_010012__sim__simion__fixture-screening",)).fetchone()[0]
        self.assertEqual(self.store.asset_status(asset_id)["state"], "ready")
        self.assertFalse(recover_managed_native_store_stage(self.store, asset_id, context=self.context))
        self.store.recover_run_publication(result["store_run_id"])

    def test_screening_failure_preserves_failed_child_and_recovery_evidence(self) -> None:
        from msplatform.execution.owner import recover_managed_native_store_stage

        result, _ = self.invoke_prism_chain(
            "20261128_010013__test__python__store-screening-failure",
            exercise_screening=True, fail_screening=True)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(self.broker_results["screening"]["status"], "failed")
        with self.store._db() as db:
            asset_id = db.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?",
                ("20261128_010013__sim__simion__fixture-screening",)).fetchone()[0]
        self.assertEqual(self.store.asset_status(asset_id)["state"], "failed")
        recovered = recover_managed_native_store_stage(self.store, asset_id, context=self.context)
        self.assertFalse(recovered)

    def test_simion_field_provider_keeps_declared_budget_and_solver_review_retention(self) -> None:
        # Only SIMION publishes PA/window fixtures. The current COMSOL HDF5 closeout is
        # exercised in test_corridor_field_provider with its real managed preparation.
        result, operations = self.invoke_prism_chain(
            "20261128_010014__test__python__store-field-simion", exercise_simion_field=True)
        self.assertEqual(result["status"], "success")
        self.assertIn("field_action", [name for _, name in operations])
        field = self.broker_results["field"]
        manifest = json.loads(Path(field["manifest"]["path"]).read_text(encoding="utf-8-sig"))
        self.assertEqual(manifest["mode"], "native_static_field_provider")
        config = json.loads((Path(field["run_directory"])/"run_config.json").read_text(encoding="utf-8-sig"))
        self.assertEqual(config["artifact_retention"]["class"], "solver_review")
        sealed = {Path(row["path"]) for row in manifest["outputs"]}
        self.assertIn(Path(field["run_directory"])/"simion/field.pa", sealed)
        self.assertIn(Path(field["run_directory"])/"windows/window-001/run_manifest.json", sealed)

    def test_field_failure_preserves_failed_provider_stage(self) -> None:
        result, operations = self.invoke_prism_chain(
            "20261128_010016__test__python__store-field-failure",
            exercise_simion_field=True, fail_field=True)
        self.assertEqual(result["status"], "failed")
        self.assertIn("field_action", [name for _, name in operations])
        self.assertEqual(self.broker_results["field"]["status"], "failed")
        with self.store._db() as db:
            asset_id = db.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?",
                ("20261128_010016__test__python__fixture-field",)).fetchone()[0]
        self.assertEqual(self.store.asset_status(asset_id)["state"], "failed")

    def test_condition_context_declares_total_native_store_reservation(self) -> None:
        from msplatform.applications.mr_condition_execution import _condition_store_budget

        default = 16*1024**2
        self.assertEqual(_condition_store_budget(self.context_path, default), default)
        document = json.loads(self.context_path.read_text(encoding="utf-8"))
        document["native_store_budget_bytes"] = 3*default
        self.context_path.write_text(json.dumps(document), encoding="utf-8")
        self.assertEqual(_condition_store_budget(self.context_path, default), 3*default)
        for invalid in (default-1, float(default), "16777216"):
            document["native_store_budget_bytes"] = invalid
            self.context_path.write_text(json.dumps(document), encoding="utf-8")
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                _condition_store_budget(self.context_path, default)

    def test_condition_rejects_legacy_root_before_store_registration(self) -> None:
        context = json.loads(self.context_path.read_text(encoding="utf-8"))
        context["legacy_artifact_root"] = str(self.root / "legacy")
        self.context_path.write_text(json.dumps(context), encoding="utf-8")
        from msplatform.applications.mr_condition_execution import run_condition

        with self.assertRaisesRegex(ValueError, "legacy_artifact_root is retired"):
            run_condition(self.context, artifact_store=self.store, condition_path=self.condition,
                context_path=self.context_path, composition_plan_path=self.plan,
                run_id="20261128_010003__test__python__store-condition-legacy")
        with self.store._db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 0)

    def test_missing_plan_is_rejected_before_store_registration(self) -> None:
        from msplatform.applications.mr_condition_execution import run_condition
        with self.assertRaises(FileNotFoundError):
            run_condition(self.context, artifact_store=self.store, condition_path=self.condition,
                context_path=self.context_path, composition_plan_path=self.root/"missing.json",
                run_id="20261128_010002__test__python__store-condition-missing")
        with self.store._db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
