"""Gas-only request and inert native-wiring checks; no COMSOL execution."""

from msplatform.components.dual_cone_tandem_quadrupole import gas_flow_request
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from msplatform.adapters.comsol import gas_flow
from msplatform.applications import comsol_gas_flow as gas_application
from msplatform.io.manifest_records import file_record
from tests.contracts.test_support.comsol_model import InertComsolSession
from tests.components.dual_cone_tandem_quadrupole.test_gas_flow_contract import (
    PROJECT_ROOT,
    _write_fixture,
)

HISTORICAL_GAS = Path(__file__).parent / "fixtures/b_gas_contract"


def input_paths():
    return tuple(
        (PROJECT_ROOT / "config" / name).resolve()
        for name in ("baseline.json", "resolved_geometry.json", "gas_flow_science.json", "comsol_solver_numerics.json", "gas_environment.json")
    )


class GasFlowTests(unittest.TestCase):
    def test_request_uses_only_explicit_gas_contracts_and_original_freshness(self):
        request = gas_flow_request.resolve_gas_flow_request(*input_paths())
        self.assertEqual(request["claim_scope"], "prototype_axisymmetric_empty_enclosure_gas_flow")
        self.assertEqual(set(request["inputs"]), {"baseline", "geometry", "science", "numerics", "environment", "species_data", "constants_data", "transport_data"})
        with tempfile.TemporaryDirectory() as directory:
            changed = Path(directory) / "geometry.json"
            changed.write_bytes(input_paths()[1].read_bytes() + b" ")
            with self.assertRaisesRegex(ValueError, "stale"):
                gas_flow_request.resolve_gas_flow_request(input_paths()[0], changed, *input_paths()[2:])

    def test_actual_action_uses_frozen_launcher_explicit_paths_and_gas_validation(self):
        request = gas_flow_request.resolve_gas_flow_request(*input_paths())
        with tempfile.TemporaryDirectory() as directory:
            session = InertComsolSession(Path(directory), model_relative_paths=())
            session.expected_operation_ids = ("solve_gas_flow",)
            calls = []

            def inert(operation, **kwargs):
                calls.append((operation, kwargs))
                args = kwargs["arguments"]

                def value(name):
                    return args[args.index(name) + 1]

                output = session.run_dir / "comsol"
                _write_fixture(output, science_path=session.input_dir / "science_resolved.json",
                               numerics_path=session.input_dir / "numerics.json", geometry_path=session.input_dir / "geometry.json")
                (output / request["artifact_names"]["model"]).write_bytes(b"INERT_NOT_A_COMSOL_MODEL")
                (output / "comsol_run_report.txt").write_text("STATUS=PASS\n", encoding="utf-8")
                Path(value("-ReportPath")).write_text("STATUS=PASS\n", encoding="utf-8")
                Path(value("-CompletionPath")).write_text(
                    json.dumps(
                        dict(
                            schema_version=1,
                            role="comsol_launcher_completion",
                            run_id=session.run_id,
                            operations=[
                                dict(
                                    observation=dict(
                                        exit_confirmed=True,
                                        returncode=0,
                                        process_id=123,
                                        process_started_at_utc_ticks=12345,
                                    )
                                )
                            ],
                            host_release=dict(inherited=True, error=None),
                        )
                    ),
                    encoding="utf-8",
                )

            session.run_process = inert
            result = gas_application._execute(session, request=request, limits={"explicit": True}, parent=None)
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0][0], "solve_gas_flow")
            args = calls[0][1]["arguments"]
            self.assertTrue(Path(args[args.index("-File") + 1]).is_relative_to(session.input_dir))
            self.assertEqual(
                json.loads(args[args.index("-HostContextJson") + 1])["workspace"], str(session.context.workspace)
            )
            self.assertEqual(args[args.index("-WorkingDirectory") + 1], str(session.run_dir))
            task = Path(args[args.index("-TaskScript") + 1]).read_text(encoding="utf-8")
            self.assertNotIn("getenv", task)
            for name in ("science_resolved", "numerics", "geometry"):
                self.assertIn(str(session.input_dir / (name + ".json")), task)
            product = result["manifest_extra_fields"]["products"]["gas_field"]
            self.assertEqual(product["kind"], "gas_field")
            self.assertTrue({"science_author", "environment", "species_data", "constants_data", "transport_data"} <= set(product["data"]))
            self.assertEqual(product["data"]["environment"]["sha256"], request["inputs"]["environment"]["sha256"])
            self.assertNotIn("model", product["data"])
            self.assertIn(str(session.run_dir / "comsol" / request["artifact_names"]["model"]), result["output_paths"])
            self.assertEqual(product["metadata"]["source_status"], "not_requested")
            self.assertEqual(product["metadata"]["scientific_qualification"], "not_granted")
            model = session.run_dir / "comsol" / request["artifact_names"]["model"]
            original = {path: path.read_bytes() for path in (session.run_dir / "comsol").iterdir() if path.is_file()}
            observed = dict(inputs={name: row for name, row in product["data"].items()
                                   if name not in {"field_grid", "field_metadata"}}, model=model,
                field_csv=session.run_dir / "comsol" / request["artifact_names"]["field_csv"],
                field_metadata=Path(product["data"]["field_metadata"]["path"]),
                report=session.run_dir / "comsol/comsol_run_report.txt")
            with patch.object(gas_flow, "_execute", return_value=observed), \
                 patch.object(gas_application, "read_gas_field_data", side_effect=[ValueError("scientific refusal"), ValueError("scientific refusal")]):
                with self.assertRaisesRegex(ValueError, "scientific refusal") as rejected:
                    gas_application._execute(session, request=request, limits={}, parent=None)
                self.assertEqual(rejected.exception.failure_output_paths, [model])
                with self.assertRaisesRegex(ValueError, "scientific refusal") as resumed:
                    gas_application._execute(session, request=request, limits={}, parent={"model": file_record(model)})
                self.assertFalse(hasattr(resumed.exception, "failure_output_paths"))
            self.assertEqual({path: path.read_bytes() for path in original}, original)

    def test_environment_change_after_request_preserves_captured_author(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            environment = root / "environment.json"
            original = input_paths()[4].read_bytes()
            environment.write_bytes(original)
            request = gas_flow_request.resolve_gas_flow_request(*input_paths()[:4], environment)
            environment.write_bytes(environment.read_bytes() + b" ")
            run = root / "run"
            run.mkdir()
            session = InertComsolSession(run, model_relative_paths=())
            def stop_before_native(*args, **kwargs):
                raise RuntimeError("stopped before native")
            session.run_process = stop_before_native
            with self.assertRaisesRegex(RuntimeError, "stopped before native"):
                gas_flow._execute(session, request=request, limits={"explicit": True}, parent=None)
            self.assertEqual((session.input_dir / "environment.json").read_bytes(), original)
            import copy
            import base64
            forged = copy.deepcopy(request)
            forged["author_snapshots"]["environment"] = base64.b64encode(b"{}").decode("ascii")
            second = root / "second"
            second.mkdir()
            other_session = InertComsolSession(second, model_relative_paths=())
            with self.assertRaisesRegex(ValueError, "captured author differs"):
                gas_flow._execute(other_session, request=forged, limits={"explicit": True}, parent=None)
            self.assertEqual(other_session.calls, [])


class GasModelResumeTests(unittest.TestCase):
    def test_failed_export_model_requires_positive_writer_and_source_identity(self):
        from msplatform.adapters.comsol.gas_flow import read_gas_model

        request = gas_flow_request.resolve_gas_flow_request(*input_paths())
        for scenario in (
            "valid_failed_export",
            "missing_model_membership",
            "unknown_writer",
            "changed_contract",
            "incomplete_publication",
            "missing_identity",
        ):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                model = root / "retained.mph"
                model.write_bytes(b"INERT_RETAINED_MODEL_NO_CSV")
                model_record = file_record(model, "solver_native_binary")
                completion = dict(
                    schema_version=1,
                    role="run_artifact_workflow_completion",
                    project=gas_flow.PROJECT,
                    run_id="inert-failed-export",
                    mode="axisymmetric_gas_flow_screening",
                    status="failed",
                    writer_completion=dict(
                        operations=[
                            dict(
                                operation_id="solve_gas_flow",
                                resource_release_id="release1",
                                observation=dict(
                                    exit_confirmed=scenario != "unknown_writer",
                                    returncode=1,
                                    process_id=123,
                                    process_started_at_utc_ticks=12345,
                                ),
                            )
                        ],
                        resource_releases=[
                            dict(
                                release_id="release1",
                                completion_receipt=dict(
                                    host_release=dict(
                                        inherited=False,
                                        token="inert-token",
                                        error=None,
                                        result=dict(status="released", token="inert-token"),
                                    )
                                ),
                            )
                        ],
                    ),
                )
                completion_path = root / "completion.json"
                completion_path.write_text(json.dumps(completion), encoding="utf-8")
                completion_record = file_record(completion_path, "required_evidence")
                manifest = dict(
                    schema_version=2,
                    role="simulation_run_manifest",
                    project=gas_flow.PROJECT,
                    run_id="inert-failed-export",
                    mode="axisymmetric_gas_flow_screening",
                    status="failed",
                    inputs=request["inputs"],
                    outputs=[completion_record] + ([] if scenario == "missing_model_membership" else [model_record]),
                )
                manifest_path = root / "run_manifest.json"
                manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
                reference = dict(
                    manifest=file_record(manifest_path, "required_evidence"),
                    model=model_record,
                    completion=completion_record,
                )
                expected = {key: dict(value) for key, value in request["inputs"].items()}
                if scenario == "changed_contract":
                    expected["science"]["sha256"] = "0" * 64
                if scenario == "incomplete_publication":
                    (root / ".run_terminal_publication.json").write_text("{}", encoding="utf-8")
                if scenario == "missing_identity":
                    del reference["completion"]
                if scenario == "valid_failed_export":
                    actual = read_gas_model(reference, expected)
                    self.assertEqual(actual["model"], model_record)
                    self.assertFalse(any(root.glob("*.csv")))
                    self.assertEqual(model.read_bytes(), b"INERT_RETAINED_MODEL_NO_CSV")
                else:
                    with self.assertRaises(ValueError):
                        read_gas_model(reference, expected)


class GasFieldReaderTests(unittest.TestCase):
    def test_readable_published_data_does_not_grant_project_quality(self):
        from msplatform.results.gas_field import read_gas_field
        from msplatform.components.dual_cone_tandem_quadrupole.gas_field_validation import (
            validate_gas_field_data,
        )

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            csv_path, metadata_path = _write_fixture(root, science_path=HISTORICAL_GAS/'gas_flow_science.json',
                numerics_path=HISTORICAL_GAS/'comsol_solver_numerics.json', geometry_path=HISTORICAL_GAS/'resolved_geometry.json')
            metadata = json.loads(metadata_path.read_text(encoding='utf-8'))
            metadata['solution_summary']['mass_balance_relative_error'] = 1.0
            metadata_path.write_text(json.dumps(metadata), encoding='utf-8')
            inputs = {}
            for key, name in (
                ('gas_flow_science', 'gas_flow_science.json'),
                ('comsol_solver_numerics', 'comsol_solver_numerics.json'),
                ('resolved_geometry', 'resolved_geometry.json'),
            ):
                target = root / name
                target.write_bytes((HISTORICAL_GAS / name).read_bytes())
                inputs[key] = file_record(target, 'required_evidence')
            location = root / 'run_manifest.json'
            location.write_text(json.dumps(dict(
                schema_version=2, role='simulation_run_manifest', project='dual_cone_tandem_quadrupole_ion_interface',
                run_id='historical-quality-limited', mode='axisymmetric_gas_flow_screening',
                status='success', inputs=inputs,
                outputs=[file_record(csv_path, 'required_evidence'), file_record(metadata_path, 'required_evidence')],
            )), encoding='utf-8')
            opened = read_gas_field(dict(manifest=file_record(location, 'required_evidence'), product_id='gas_field'))
            self.assertEqual(opened.data.row_count, 100)
            self.assertEqual(opened.artifact.data_path('field_csv'), csv_path)
            with self.assertRaisesRegex(ValueError, 'mass-balance contract'):
                validate_gas_field_data(opened.data)

    def test_historical_data_requires_its_original_contracts_without_reading_model(self):
        from msplatform.results.gas_field import read_gas_field
        from unittest.mock import patch

        for scenario in ("valid", "missing_original", "tampered_csv", "unknown_version"):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                csv_path, metadata_path = _write_fixture(root, science_path=HISTORICAL_GAS/'gas_flow_science.json',
                    numerics_path=HISTORICAL_GAS/'comsol_solver_numerics.json', geometry_path=HISTORICAL_GAS/'resolved_geometry.json')
                inputs = {}
                for key, name in (
                    ("gas_flow_science", "gas_flow_science.json"),
                    ("comsol_solver_numerics", "comsol_solver_numerics.json"),
                    ("resolved_geometry", "resolved_geometry.json"),
                ):
                    target = root / name
                    target.write_bytes((HISTORICAL_GAS / name).read_bytes())
                    inputs[key] = file_record(target, "required_evidence")
                absent = root / "retired_model.mph"
                model_record = dict(
                    path=str(absent),
                    exists=True,
                    bytes=100000000,
                    sha256="0" * 64,
                    retention_role="solver_native_binary",
                )
                manifest = dict(
                    schema_version=3 if scenario == "unknown_version" else 2,
                    role="simulation_run_manifest",
                    project='dual_cone_tandem_quadrupole_ion_interface',
                    run_id="historical-producer",
                    mode="axisymmetric_gas_flow_screening",
                    status="success",
                    inputs=inputs,
                    outputs=[
                        file_record(csv_path, "required_evidence"),
                        file_record(metadata_path, "required_evidence"),
                        model_record,
                    ],
                )
                location = root / "run_manifest.json"
                location.write_text(json.dumps(manifest), encoding="utf-8")
                reference = dict(manifest=file_record(location, "required_evidence"), product_id="gas_field")
                if scenario == "missing_original":
                    Path(inputs["gas_flow_science"]["path"]).unlink()
                if scenario == "tampered_csv":
                    csv_path.write_bytes(csv_path.read_bytes() + b" ")
                if scenario == "valid":
                    opened = []
                    original = Path.open

                    def tracked(path, *args, **kwargs):
                        opened.append(path)
                        return original(path, *args, **kwargs)

                    with patch.object(Path, "open", tracked):
                        field = read_gas_field(reference).artifact
                    self.assertNotIn(absent, opened)
                    self.assertNotIn("model", field.data_locations)
                    self.assertEqual(field.data_locations["science"], root / "gas_flow_science.json")
                    import shutil
                    import subprocess
                    import sys
                    import sysconfig
                    snapshot = root / "snapshot/src/msplatform"
                    shutil.copytree(PROJECT_ROOT.parents[3]/"src/msplatform", snapshot,
                                    ignore=shutil.ignore_patterns("__pycache__"))
                    dependencies = list(dict.fromkeys(sysconfig.get_path(name) for name in ("purelib", "platlib")))
                    code = """
import sys,json,pathlib
sys.path.extend(json.loads(sys.argv[2]))
sys.path.insert(0,sys.argv[1])
class NoExecution:
 def find_spec(self,name,path=None,target=None):
  if any(name==prefix or name.startswith(prefix+'.') for prefix in ('msplatform.execution','msplatform.components','msplatform.backends')):
   raise AssertionError('READ_ONLY_IMPORTED_EXECUTION:'+name)
sys.meta_path.insert(0,NoExecution())
from msplatform.results.gas_field import read_gas_field
result=read_gas_field(json.loads(sys.argv[3])).artifact
assert 'model' not in result.data_locations
assert all(pathlib.Path(module.__file__).resolve().is_relative_to(pathlib.Path(sys.argv[1]).resolve())
           for name,module in sys.modules.items() if name=='msplatform' or name.startswith('msplatform.'))
print('COLD_GAS_READER=PASS')
"""
                    child = subprocess.run([sys.executable,"-I","-S","-B","-c",code,str(snapshot.parent),
                        json.dumps(dependencies),json.dumps(reference)],cwd=root,capture_output=True,
                        text=True,encoding="utf-8",timeout=30)
                    self.assertEqual(child.returncode,0,child.stdout+child.stderr)
                    self.assertIn("COLD_GAS_READER=PASS",child.stdout)

                else:
                    with self.assertRaises((FileNotFoundError, AssertionError, ValueError)):
                        read_gas_field(reference)


class GasFlowCapabilityTests(unittest.TestCase):
    def test_query_reuses_actual_validator_without_creating_environment(self):
        from msplatform.capabilities import capabilities

        paths = input_paths()
        arguments = dict(zip(("baseline_path", "geometry_path", "science_path", "numerics_path", "environment_path"), paths))
        result = capabilities(dict(schema_version=1, operation="solve_axisymmetric_gas_flow", arguments=arguments))
        self.assertEqual(result["contract_status"], "accepted")
        self.assertEqual(result["validator"], "msplatform.components.dual_cone_tandem_quadrupole.gas_flow_request.resolve_gas_flow_request")
        self.assertEqual(result["native_qualification"], "not_granted")
        arguments["science_path"] = paths[0].parent / "does-not-exist.json"
        rejected = capabilities(dict(schema_version=1, operation="solve_axisymmetric_gas_flow", arguments=arguments))
        self.assertEqual(rejected["contract_status"], "rejected")

    def test_root_cli_uses_explicit_paths_and_selected_store(self):
        from msplatform import cli
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            frozen = root / 'selected inputs'
            frozen.mkdir()
            paths = []
            for original in input_paths():
                target = frozen / original.name
                target.write_bytes(original.read_bytes())
                paths.append(target)
            captured = {}

            def publish(*args, **kwargs):
                captured.update(paths=args, **kwargs)
                return SimpleNamespace(reference={})

            arguments = ['gas-flow'] + [item for name, path in zip(
                ('baseline', 'geometry', 'science', 'numerics', 'environment'), paths, strict=True)
                for item in ('--' + name, str(path))]
            arguments += ['--deployment', str(root / 'machine.json'), '--workspace', str(root / 'study'),
                          '--artifact-root', str(root / 'selected-store'),
                          '--engineering-profile', 'local']
            with patch('msplatform.execution.context.load_environment', return_value=SimpleNamespace()), \
                 patch('msplatform.applications.comsol_gas_flow.solve_axisymmetric_gas_flow', side_effect=publish), \
                 patch('builtins.print'):
                self.assertEqual(cli.main(arguments), 0)
            self.assertEqual(captured['paths'], tuple(paths))
            self.assertEqual(captured['artifact_store'].root, (root / 'selected-store').resolve())
        from msplatform.adapters import comsol

        self.assertFalse(hasattr(gas_flow, 'solve_axisymmetric_gas_flow'))
        self.assertFalse(hasattr(comsol, 'solve_axisymmetric_gas_flow'))
        self.assertFalse(hasattr(gas_flow, 'main'))
        self.assertFalse(hasattr(gas_flow, 'compiled_gas_flow_paths'))
        self.assertFalse(hasattr(gas_flow, 'resolve_gas_flow_request'))

    def test_root_cli_rejects_mixed_or_incomplete_science_before_deployment(self):
        from msplatform import cli
        from contextlib import redirect_stderr
        import io

        deployment = ['--deployment', 'machine.json', '--workspace', 'study', '--artifact-root', 'selected-store', '--engineering-profile', 'local']
        for science in (['--baseline', 'baseline.json'],
                        ['--compiled-inputs', 'compiled.json', '--environment', 'environment.json']):
            with self.subTest(science=science), patch('msplatform.execution.context.load_environment') as load:
                with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as failure:
                    cli.main(['gas-flow', *science, *deployment])
                self.assertEqual(failure.exception.code, 2)
                load.assert_not_called()


class GasFlowOwnerTests(unittest.TestCase):
    @patch.dict(os.environ, {"MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN": ""})
    def test_public_operation_publishes_gas_data_and_failed_export_model_through_real_owner(self):
        import os
        import sys
        from dataclasses import replace
        from unittest.mock import patch
        from msplatform.execution.processes import ProcessExecutionError
        from msplatform.adapters.comsol.gas_flow import read_gas_model
        from tests.contracts import test_execution_runtime as runtime
        from msplatform.compute.api import calculate
        from msplatform.compute.gas_flow import GasFlowRequest
        from msplatform import cli
        from contextlib import redirect_stdout
        import io

        for failure, author_change in ((False, False), (True, False), (False, True)):
            with self.subTest(failure=failure, author_change=author_change), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                author = root / "author inputs"
                author.mkdir()
                paths = []
                for original in input_paths():
                    target = author / original.name
                    target.write_bytes(original.read_bytes())
                    paths.append(target)
                helper = runtime.NormalOwnerTests()
                capacity_policy = root / "fixture-capacity-policy.json"
                capacity_policy.write_text(json.dumps(helper._policy()), encoding="utf-8")
                context = replace(
                    helper._context(root), capacity_policy_path=capacity_policy,
                    tools=dict(comsol_launcher=Path(sys.executable), matlab_root=root)
                )
                policy = root / "stages.json"
                policy.write_text(
                    json.dumps(
                        dict(
                            schema_version=1,
                            role="execution_stage_policy",
                            stages=dict(
                                solve_gas_flow=dict(
                                    limits=dict(
                                        wall_clock_seconds=120,
                                        transient_run_directory_bytes=64 * 1024**2,
                                        process_tree_working_set_bytes=1024**3,
                                        minimum_system_available_memory_bytes=1,
                                        compact_final_retained_bytes=64 * 1024**2,
                                        automatic_retry_count=0,
                                    ),
                                    artifact_retention=dict(
                                        policy_version=1,
                                        **{"class": "solver_review"},
                                        reason="explicit inert owner fixture",
                                    ),
                                )
                            ),
                        )
                    ),
                    encoding="utf-8",
                )
                context = replace(context, stage_policy_path=policy)
                from msplatform.storage import ArtifactStore
                store = ArtifactStore(root / "store")
                calls = []

                def observed(_context, **kwargs):
                    calls.append(kwargs)
                    args = kwargs["arguments"]

                    def value(name):
                        return args[args.index(name) + 1]

                    task = Path(value("-TaskScript"))
                    run = task.parent.parent
                    native = run / "comsol"
                    request_json = json.loads((run / "inputs/execution_request.json").read_text(encoding="utf-8"))
                    is_resume = request_json["payload"]["resume"] is not None
                    if not is_resume:
                        (native / "axisymmetric_gas_flow.mph").write_bytes(b"INERT_NOT_A_COMSOL_MODEL")
                    (native / "comsol_run_report.txt").write_text(
                        "STATUS=FAIL" if failure else "STATUS=PASS", encoding="utf-8"
                    )
                    for name in ("stdout_path", "stderr_path", "usage_path"):
                        kwargs[name].write_text("{}", encoding="utf-8")
                    receipt = dict(
                        observation=dict(
                            exit_code=7 if failure else 0,
                            root_process_id=os.getpid(),
                            root_process_started_at_utc_ticks=12345,
                        ),
                        host_release=dict(
                            inherited=False,
                            token="inert-token",
                            error=None,
                            result=dict(status="released", token="inert-token"),
                        ),
                    )
                    if failure:
                        raise ProcessExecutionError("inert export failed after MPH save", receipt)
                    _write_fixture(native, science_path=run / "inputs/science_resolved.json",
                                   numerics_path=run / "inputs/numerics.json", geometry_path=run / "inputs/geometry.json")
                    if author_change:
                        paths[2].write_text("{}", encoding="utf-8")
                    Path(value("-ReportPath")).write_text("STATUS=PASS", encoding="utf-8")
                    Path(value("-CompletionPath")).write_text(
                        json.dumps(
                            dict(
                                schema_version=1,
                                role="comsol_launcher_completion",
                                run_id=value("-RunId"),
                                operations=[
                                    dict(
                                        observation=dict(
                                            exit_confirmed=True,
                                            returncode=0,
                                            process_id=123,
                                            process_started_at_utc_ticks=12345,
                                        )
                                    )
                                ],
                                host_release=dict(inherited=True, error=None),
                            )
                        ),
                        encoding="utf-8",
                    )
                    return receipt

                from msplatform.execution.processes import run_observed_process as actual_observed

                def store_observed(_context, **kwargs):
                    original_arguments = kwargs["arguments"]
                    child_error = None
                    try:
                        actual_receipt = actual_observed(
                            _context,
                            **dict(
                                kwargs,
                                executable=Path(sys.executable),
                                arguments=["-I", "-B", "-c", "import sys;sys.exit(" + str(7 if failure else 0) + ")"],
                            ),
                        )
                    except ProcessExecutionError as error:
                        child_error = error
                    try:
                        observed(_context, **dict(kwargs, arguments=original_arguments))
                    except ProcessExecutionError:
                        if child_error is None:
                            raise
                    if child_error is not None:
                        raise ProcessExecutionError("inert export failed after MPH save", child_error.receipt) from child_error
                    return actual_receipt

                with (
                    patch("msplatform.execution.run_session.run_observed_process", side_effect=store_observed),
                ):
                    if failure:
                        with self.assertRaisesRegex(ProcessExecutionError, "inert export failed after MPH save"):
                            calculate(GasFlowRequest(*paths), context=context, artifact_store=store)
                    else:
                        if author_change:
                            product = calculate(GasFlowRequest(*paths), context=context, artifact_store=store)
                        else:
                            arguments = ['gas-flow'] + [item
                                for name, path in zip(('baseline', 'geometry', 'science', 'numerics', 'environment'), paths)
                                for item in ('--' + name, str(path))]
                            arguments += ['--deployment', str(root / 'deployment.json'), '--workspace', str(root),
                                          '--artifact-root', str(store.root),
                                          '--engineering-profile', 'inert']
                            output = io.StringIO()
                            with patch('msplatform.execution.context.load_environment', return_value=context), redirect_stdout(output):
                                self.assertEqual(cli.main(arguments), 0)
                            from msplatform.results.gas_field import read_gas_field
                            product = read_gas_field(json.loads(output.getvalue())).artifact
                        self.assertEqual(product.kind, "gas_field")
                        self.assertNotIn("model", product.data_locations)
                        self.assertEqual(product.metadata["scientific_qualification"], "not_granted")
                        from msplatform.components.dual_cone_tandem_quadrupole.gas_field import prepare_cfd_gas_field
                        from msplatform.results.gas_field import read_gas_field
                        opened = read_gas_field(product.reference)
                        interface = json.loads((PROJECT_ROOT / "config/gas_field_interface.json").read_text(encoding="utf-8"))
                        interface["runtime_artifact_contract"]["domain"] = dict(
                            minimum_z_mm=0.0, maximum_z_mm=9.0, minimum_radius_mm=0.0, maximum_radius_mm=9.0)
                        field, _ = prepare_cfd_gas_field(opened.data, interface=interface,
                            producer_reference=product.reference, source_records=product.data_records)
                        self.assertEqual(field.spec.composition[0].mass_amu, 28.0134)
                        if author_change:
                            self.assertEqual(paths[2].read_text(encoding="utf-8"), "{}")
                            self.assertEqual(
                                json.loads(product.data_locations["science"].read_text(encoding="utf-8"))["role"],
                                "dual_cone_axisymmetric_gas_flow_science_contract",
                            )
                self.assertEqual(len(calls), 1)
                locations = list(store.root.glob("assets/native_stage/*/*/runs/*/run_manifest.json"))
                self.assertEqual(len(locations), 1)
                location = locations[0]
                manifest = json.loads(location.read_text(encoding="utf-8"))
                self.assertEqual(manifest["status"], "failed" if failure else "success")
                if failure:
                    self.assertNotIn("products", manifest)
                    model = next(record for record in manifest["outputs"] if Path(record["path"]).suffix == ".mph")
                    completion = next(
                        record
                        for record in manifest["outputs"]
                        if Path(record["path"]).name == "execution_completion.json"
                    )
                    reference = dict(
                        manifest=file_record(location, "required_evidence"), model=model, completion=completion
                    )
                    request = gas_flow_request.resolve_gas_flow_request(*paths)
                    accepted = read_gas_model(reference, request["inputs"])
                    self.assertEqual(accepted["model"], model)
                    self.assertFalse(list(location.parent.glob("comsol/*.csv")))
                    original_model = Path(model["path"]).read_bytes()
                    failure = False
                    with (
                        patch("msplatform.execution.run_session.run_observed_process", side_effect=store_observed),
                    ):
                        reexported = calculate(GasFlowRequest(*paths), context=context, resume=reference, artifact_store=store)
                    self.assertEqual(reexported.kind, "gas_field")
                    self.assertTrue(reexported.metadata["resumed"])
                    self.assertEqual(Path(model["path"]).read_bytes(), original_model)
                    guards = calls[-1]["immutable_input_records"]
                    self.assertIn(model, guards)
                    self.assertEqual(len(calls), 2)
                    captured = json.loads(
                        (reexported.manifest_location.parent / "inputs/execution_request.json").read_text(encoding="utf-8")
                    )
                    self.assertIn(
                        str(Path(model["path"])),
                        captured["capacity"]["source_references"][0]["protected_paths"],
                    )
