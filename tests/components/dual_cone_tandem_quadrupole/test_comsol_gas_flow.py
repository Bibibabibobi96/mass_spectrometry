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


def write_reader_sources(root):
    request = gas_flow_request.resolve_gas_flow_request(*input_paths())
    inputs = {}
    for key, name in (
        ("gas_flow_science", "gas_flow_science.json"),
        ("comsol_solver_numerics", "comsol_solver_numerics.json"),
        ("resolved_geometry", "resolved_geometry.json"),
    ):
        target = root / name
        if key == "gas_flow_science":
            target.write_text(json.dumps(request["projected_science"], ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                              encoding="utf-8", newline="\n")
        else:
            target.write_bytes((PROJECT_ROOT / "config" / name).read_bytes())
        inputs[key] = file_record(target, "required_evidence")
    csv_path, metadata_path = _write_fixture(root, science_path=root / "gas_flow_science.json")
    return inputs, csv_path, metadata_path


def _gas_session(run):
    from msplatform.storage import ArtifactStore

    run.mkdir(exist_ok=True)
    session = InertComsolSession(run, model_relative_paths=())
    session._native_work_store = ArtifactStore(run.parent / (run.name + "-gas-store"))
    session.artifact_root = session._native_work_store.root
    session._store_managed = True
    session.capacity_session["status"] = "active"
    return session


def _write_private_fixture(session):
    output = session.run_dir / "comsol"
    csv_path, metadata = _write_fixture(session.native_work_directory(),
        science_path=session.input_dir / "science_resolved.json",
        numerics_path=session.input_dir / "numerics.json", geometry_path=session.input_dir / "geometry.json")
    metadata.replace(output / metadata.name)
    return csv_path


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
            session = _gas_session(Path(directory)/"run")
            session.expected_operation_ids = ("solve_gas_flow",)
            calls = []

            def inert(operation, **kwargs):
                calls.append((operation, kwargs))
                args = kwargs["arguments"]

                def value(name):
                    return args[args.index(name) + 1]

                output = session.run_dir / "comsol"
                _write_private_fixture(session)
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
                                    operation_id="comsol-fixture",
                                    observation=dict(
                                        exit_confirmed=True,
                                        returncode=0,
                                        process_id=123,
                                        process_started_at_utc_ticks=12345,
                                    )
                                )
                            ],
                            host_release=dict(inherited=True, token="fixture", result=None, error=None),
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
                field_csv=session.native_work_directory() / request["artifact_names"]["field_csv"],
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
            session = _gas_session(run)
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
            other_session = _gas_session(second)
            with self.assertRaisesRegex(ValueError, "captured author differs"):
                gas_flow._execute(other_session, request=forged, limits={"explicit": True}, parent=None)
            self.assertEqual(other_session.calls, [])


    def test_actual_action_uses_frozen_launcher_explicit_paths_and_gas_validation_current_contract(self):
        request = gas_flow_request.resolve_gas_flow_request(*input_paths())
        with tempfile.TemporaryDirectory() as directory:
            session = _gas_session(Path(directory)/"run")
            session.expected_operation_ids = ("solve_gas_flow",)
            calls = []

            def inert(operation, **kwargs):
                calls.append((operation, kwargs))
                args = kwargs["arguments"]

                def value(name):
                    return args[args.index(name) + 1]

                output = session.run_dir / "comsol"
                _write_private_fixture(session)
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
                                    operation_id="comsol-fixture",
                                    observation=dict(
                                        exit_confirmed=True,
                                        returncode=0,
                                        process_id=123,
                                        process_started_at_utc_ticks=12345,
                                    )
                                )
                            ],
                            host_release=dict(inherited=True, token="fixture", result=None, error=None),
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
            self.assertNotIn("model", product["data"])
            self.assertIn(str(session.run_dir / "comsol" / request["artifact_names"]["model"]), result["output_paths"])
            self.assertEqual(product["metadata"]["source_status"], "not_requested")
            self.assertEqual(product["metadata"]["scientific_qualification"], "not_granted")



class GasModelResumeTests(unittest.TestCase):
    def test_failed_export_model_requires_positive_writer_and_source_identity(self):
        from msplatform.adapters.comsol.gas_flow import read_gas_model

        for version in (1, 2):
            request = gas_flow_request.resolve_gas_flow_request(*input_paths())
            for scenario in (
                "valid_failed_export",
                "missing_model_membership",
                "wrong_model_role",
                "unknown_writer",
                "wrong_operation",
                "unconfirmed_release",
                "changed_contract",
                "incomplete_publication",
                "missing_identity",
                "mixed_wire",
            ):
                with self.subTest(version=version, scenario=scenario), tempfile.TemporaryDirectory() as directory:
                    root = Path(directory)
                    model = root / "retained.mph"
                    model.write_bytes(b"INERT_RETAINED_MODEL_NO_CSV")
                    model_role = "required_evidence" if scenario == "wrong_model_role" else "solver_native_binary"
                    model_record = file_record(model, model_role)
                    completion = dict(
                        schema_version=version,
                        role="run_artifact_workflow_completion" if version == 1 else "managed_stage_completion",
                        project=gas_flow.PROJECT,
                        run_id="inert-failed-export",
                        mode="axisymmetric_gas_flow_screening",
                        status="failed",
                        writer_completion=dict(
                            operations=[
                                dict(
                                    operation_id="different_operation" if scenario == "wrong_operation" else "solve_gas_flow",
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
                                            result=dict(status="unknown" if scenario == "unconfirmed_release" else "released",
                                                        token="inert-token"),
                                        )
                                    ),
                                )
                            ],
                        ),
                    )
                    if version == 2:
                        completion['runtime'] = {}
                    if scenario == 'mixed_wire':
                        completion['role'] = 'managed_stage_completion' if version == 1 else 'run_artifact_workflow_completion'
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


    def test_inert_native_output_to_store_and_sds_without_csv_authority(self):
        from types import SimpleNamespace
        from msplatform.adapters.simion.gas_runtime import materialize_gas_runtime
        from msplatform.adapters.simion.sds_runtime_source import validate_runtime_manifest
        from msplatform.components.dual_cone_tandem_quadrupole.gas_field import prepare_cfd_gas_field
        from msplatform.results.gas_field import read_gas_field
        from msplatform.storage import ArtifactStore
        from tests.contracts.test_support.dual_cone_transport import CONFIG, write_published_gas_fixture

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = ArtifactStore(root / "store")
            with store.inplace_asset("native_stage", "inert-grid", run_id="inert-grid") as (_, asset, _, seal):
                run = asset / "runs" / "inert-grid"
                fixture = write_published_gas_fixture(run, cover_transport_domain=True)
                location = Path(fixture["reference"]["manifest"]["path"])
                frozen = json.loads(location.read_text(encoding="utf-8"))
                product = read_gas_field(fixture["reference"]).artifact
                grid = product.data_path("field_grid")
                grid.unlink()  # Dispose only the synthetic fixture's prebuilt typed output.
                report, model = run / "test-report.txt", run / "test-model.mph"
                report.write_text("inert", encoding="utf-8")
                model.write_bytes(b"INERT MODEL")
                inputs = {name: record for name, record in product.data_records.items()
                          if name not in {"field_grid", "field_metadata"}}
                wire = root / fixture["csv_path"].name
                fixture["csv_path"].replace(wire)
                observed = dict(inputs=inputs, model=model, field_csv=wire,
                                field_metadata=product.data_path("field_metadata"), report=report)
                fake_session = SimpleNamespace(declare_file=lambda path, role: path)
                request = dict(model_id="inert", claim_scope="inert-software")
                with patch.object(gas_flow, "_execute", return_value=observed):
                    published = gas_application._execute(fake_session, request=request, limits={}, parent=None)
                frozen.update(published["manifest_extra_fields"])
                frozen["outputs"] = [file_record(Path(name), "required_evidence") for name in published["output_paths"]]
                location.write_text(json.dumps(frozen), encoding="utf-8")
                seal()
            ref = {"manifest": file_record(location, "required_evidence"), "product_id": "gas_field"}
            opened = read_gas_field(ref)
            self.assertNotIn("field_csv", opened.artifact.data_records)
            self.assertFalse(list(run.rglob("*.csv")))
            self.assertEqual(opened.data.row_count, 100)
            interface = json.loads((CONFIG / "gas_field_interface.json").read_text(encoding="utf-8"))
            field, metadata = prepare_cfd_gas_field(
                opened.data, interface=interface, source_records=opened.artifact.data_records, producer_reference=ref)
            runtime, manifest = root / "gas.lua", root / "gas.json"
            materialize_gas_runtime(field, runtime, manifest, manifest_metadata=metadata)
            runtime_data, selected = validate_runtime_manifest(manifest, interface)
            self.assertEqual(selected, runtime)
            self.assertEqual(runtime_data["source"]["field_grid"], opened.artifact.data_records["field_grid"])


    def test_current_grid_rejects_missing_tampered_or_csv_authority(self):
        from msplatform.results.gas_field import read_gas_field
        from tests.contracts.test_support.dual_cone_transport import write_published_gas_fixture

        for scenario in ("missing", "tampered", "old_csv_role"):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as directory:
                fixture = write_published_gas_fixture(Path(directory) / "run")
                ref = fixture["reference"]
                grid = read_gas_field(ref).artifact.data_path("field_grid")
                if scenario == "missing":
                    grid.unlink()
                elif scenario == "tampered":
                    grid.write_bytes(grid.read_bytes() + b"tampered")
                else:
                    path = Path(ref["manifest"]["path"])
                    manifest = json.loads(path.read_text(encoding="utf-8"))
                    data = manifest["products"]["gas_field"]["data"]
                    data.pop("field_grid")
                    old = file_record(fixture["csv_path"], "required_evidence")
                    data["field_csv"] = old
                    manifest["outputs"].append(old)
                    path.write_text(json.dumps(manifest), encoding="utf-8")
                    ref = dict(ref, manifest=file_record(path, "required_evidence"))
                with self.assertRaisesRegex((ValueError, AssertionError), "field_grid"):
                    read_gas_field(ref)


    def test_readable_published_data_does_not_grant_project_quality_current_contract(self):
        from msplatform.results.gas_field import read_gas_field
        from msplatform.components.dual_cone_tandem_quadrupole.gas_field_validation import (
            validate_gas_field_data,
        )

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            inputs, csv_path, metadata_path = write_reader_sources(root)
            metadata = json.loads(metadata_path.read_text(encoding='utf-8'))
            metadata['solution_summary']['mass_balance_relative_error'] = 1.0
            metadata_path.write_text(json.dumps(metadata), encoding='utf-8')
            location = root / 'run_manifest.json'
            location.write_text(json.dumps(dict(
                schema_version=2, role='simulation_run_manifest', project=gas_flow.PROJECT,
                run_id='historical-quality-limited', mode='axisymmetric_gas_flow_screening',
                status='success', inputs=inputs,
                outputs=[file_record(csv_path, 'required_evidence'), file_record(metadata_path, 'required_evidence')],
            )), encoding='utf-8')
            opened = read_gas_field(dict(manifest=file_record(location, 'required_evidence'), product_id='gas_field'))
            self.assertEqual(opened.data.row_count, 100)
            self.assertEqual(opened.artifact.data_path('field_csv'), csv_path)
            with self.assertRaisesRegex(ValueError, 'mass-balance contract'):
                validate_gas_field_data(opened.data)


    def test_historical_data_requires_its_original_contracts_without_reading_model_current_contract(self):
        from msplatform.results.gas_field import read_gas_field
        from unittest.mock import patch

        for scenario in ("valid", "missing_original", "tampered_csv", "unknown_version"):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                inputs, csv_path, metadata_path = write_reader_sources(root)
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
                    project=gas_flow.PROJECT,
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
    def test_native_wire_is_private_until_authenticated_stop(self):
        from types import SimpleNamespace
        from msplatform.execution.owner import _writer_completion
        from msplatform.execution.processes import ProcessExecutionError
        from msplatform.execution.run_session import RunSession
        from msplatform.storage import ArtifactStore
        from msplatform.contracts.gas_field import read_gas_field_data, read_gas_grid

        request = gas_flow_request.resolve_gas_flow_request(*input_paths())
        for outcome in ("success", "failed", "unknown", "bad_digest"):
            with self.subTest(outcome=outcome), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                store = ArtifactStore(root / "store")
                run = root / "run"
                for kind in ("inputs", "logs", "results"):
                    (run / kind).mkdir(parents=True, exist_ok=True)
                context = SimpleNamespace(workspace=root, python_executable=root/"python",
                    host_state_path=root/"host", policy_path=root/"policy", powershell_executable=root/"pwsh",
                    tools=dict(comsol_launcher=root/"COMSOL", matlab_root=root/"MATLAB"))
                session = RunSession(context, store.root, run.name, "dual_cone_tandem_quadrupole",
                                     "axisymmetric_gas_flow_screening",
                                     dict(run_dir=str(run), artifact_run_dir=str(run)),
                                     {"status": "active"}, run/"request.json", run/"result.json",
                                     expected_operation_ids=("solve_gas_flow",))
                session._store_managed = True
                session._native_work_store = store
                session._store_account = lambda path: self.assertTrue(path.is_dir())
                session.run_config.write_text('{"inputs": {}}', encoding="utf-8")
                observed = {}

                def inert_task(operation, *, arguments, run_in_native_work, **_):
                    self.assertTrue(run_in_native_work)
                    self.assertEqual(operation, "solve_gas_flow")
                    work = session.native_work_directory()
                    self.assertFalse(work.is_relative_to(run))
                    native = run/"comsol"
                    source_paths = [run/"inputs"/name for name in
                                    ("science_resolved.json", "numerics.json", "geometry.json")]
                    wire, wire_meta = _write_fixture(work, science_path=source_paths[0],
                                                    numerics_path=source_paths[1], geometry_path=source_paths[2])
                    self.assertIn(str(wire), (run/"inputs/gas_flow.m").read_text())
                    metadata = native/wire_meta.name
                    wire_meta.replace(metadata)
                    observed.update(wire=wire, metadata=metadata, source_paths=source_paths)
                    (native/request["artifact_names"]["model"]).write_bytes(b"INERT model")
                    (native/"comsol_run_report.txt").write_text("STATUS=PASS")
                    Path(arguments[arguments.index("-ReportPath")+1]).write_text("STATUS=PASS")
                    code = 7 if outcome in {"failed", "unknown"} else 0
                    outer = dict(observation=dict(exit_code=code, root_process_id=101,
                                 root_process_started_at_utc_ticks=127),
                                 host_release=dict(inherited=False, token="fixture", error=None,
                                                   result=dict(status="released", token="fixture")))
                    session._active.add(operation)
                    session._record_process(operation, outer)
                    if outcome != "unknown":
                        launch = dict(schema_version=1, role="comsol_launcher_completion", run_id=run.name,
                                      operations=[dict(operation_id="nested", observation=dict(exit_confirmed=True,
                                                       returncode=code, process_id=102, process_started_at_utc_ticks=128))],
                                      host_release=dict(inherited=True, token="fixture", result=None, error=None))
                        Path(arguments[arguments.index("-CompletionPath")+1]).write_text(json.dumps(launch))
                    if code:
                        raise ProcessExecutionError("inert gas export stopped", outer)
                    if outcome == "bad_digest":
                        wire.write_bytes(wire.read_bytes()+b"\n")

                with patch.object(session, "run_process", side_effect=inert_task):
                    if outcome == "success":
                        result = gas_application._execute(session, request=request, limits={}, parent=None)
                        grid = Path(result["manifest_extra_fields"]["products"]["gas_field"]["data"]["field_grid"]["path"])
                        source = read_gas_field_data(observed["wire"], observed["metadata"], *observed["source_paths"])
                        cold = read_gas_grid(grid, observed["metadata"], *observed["source_paths"])
                        self.assertEqual(source.fluid_mask, cold.fluid_mask)
                        self.assertEqual({k:v.tobytes() for k,v in source.columns.items()},
                                         {k:v.tobytes() for k,v in cold.columns.items()})
                    else:
                        with self.assertRaises((ProcessExecutionError, ValueError)) as caught:
                            gas_application._execute(session, request=request, limits={}, parent=None)
                        self.assertEqual(caught.exception.failure_output_paths,
                                         [run/"comsol"/request["artifact_names"]["model"]])
                        self.assertFalse((run/"comsol/gas_field_rz.h5").exists())
                self.assertFalse(list(run.rglob("*.csv")))
                if outcome == "unknown":
                    with self.assertRaises(ValueError):
                        _writer_completion(session)
                    with self.assertRaisesRegex(ValueError, "unconfirmed"):
                        session.discard_native_work()
                    self.assertTrue(observed["wire"].is_file())
                else:
                    _writer_completion(session)
                    session.discard_native_work()
                    self.assertFalse(observed["wire"].exists())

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

        cases = [(entry, failure, changed, False) for entry in ("public", "application")
                 for failure, changed in ((False, False), (True, False), (False, True))]
        for entry, failure, author_change, unknown in [*cases, ("application", True, False, True)]:
            with self.subTest(entry=entry, failure=failure, author_change=author_change, unknown=unknown), tempfile.TemporaryDirectory() as directory:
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
                matlab = root / "bin" / "matlab.exe"
                matlab.parent.mkdir()
                matlab.write_bytes(b"fixture path only; not executed")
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
                wires = []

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
                    private = kwargs["working_directory"]
                    self.assertIsNotNone(kwargs["_native_work_session"])
                    self.assertFalse(private.is_relative_to(run))
                    wire, metadata = _write_fixture(private, science_path=run / "inputs/science_resolved.json",
                                                    numerics_path=run / "inputs/numerics.json", geometry_path=run / "inputs/geometry.json")
                    self.assertIn(str(wire), task.read_text(encoding="utf-8"))
                    wires.append(wire)
                    metadata.replace(native / metadata.name)
                    if unknown:
                        raise ProcessExecutionError("inert export failed after MPH save", receipt)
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
                                        operation_id="comsol-fixture",
                                        observation=dict(
                                            exit_confirmed=True,
                                            returncode=7 if failure else 0,
                                            process_id=123,
                                            process_started_at_utc_ticks=12345,
                                        )
                                    )
                                ],
                                host_release=dict(inherited=True, token="fixture", result=None, error=None),
                            )
                        ),
                        encoding="utf-8",
                    )
                    if failure:
                        raise ProcessExecutionError("inert export failed after MPH save", receipt)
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
                            if entry == "application":
                                gas_application.solve_axisymmetric_gas_flow(*paths, context=context, artifact_store=store)
                            else:
                                calculate(GasFlowRequest(*paths), context=context, artifact_store=store)
                    else:
                        if entry == "application":
                            product = gas_application.solve_axisymmetric_gas_flow(*paths, context=context, artifact_store=store)
                        elif author_change:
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
                        if entry == "application":
                            self.assertEqual(product.data_path("field_grid").suffix, ".h5")
                            self.assertNotIn("field_csv", product.data_records)
                            self.assertFalse(list(product.manifest_location.parent.rglob("*.csv")))
                            self.assertEqual(opened.data.row_count, 100)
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
                self.assertFalse(list((store.root / "assets").rglob("*.csv")))
                if unknown:
                    self.assertTrue(wires[0].is_file())
                    self.assertFalse([path for path in locations
                                      if json.loads(path.read_text(encoding="utf-8"))["status"] in {"success", "failed"}])
                    continue
                self.assertFalse(wires[0].exists())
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
                        if entry == "application":
                            reexported = gas_application.solve_axisymmetric_gas_flow(*paths, context=context, resume=reference, artifact_store=store)
                        else:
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


    def test_selects_livelink_and_rejects_empty_matlab_root_before_run_policy(self):
        import sys
        from types import SimpleNamespace
        from msplatform.applications.comsol_gas_flow import solve_axisymmetric_gas_flow

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            other = root / "not-selected" / "simion.exe"
            context = SimpleNamespace(tools={
                "comsol_launcher": Path(sys.executable), "matlab_root": root, "simion": other,
            })
            is_file = Path.is_file

            def check(path, *args, **kwargs):
                if path == other:
                    raise AssertionError("gas flow checked an unselected solver")
                return is_file(path, *args, **kwargs)

            with patch.object(Path, "is_file", check), \
                 patch("msplatform.applications.comsol_gas_flow.read_stage_policy",
                       side_effect=AssertionError("missing tool reached runtime policy")), \
                 self.assertRaisesRegex(ValueError, "requires explicit available tool: matlab$"):
                solve_axisymmetric_gas_flow(*input_paths(), context=context)
