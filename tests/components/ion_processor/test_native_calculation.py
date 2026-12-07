"""Bounded IP admission/adapter and actual cold-analysis proofs; no native solver."""

from __future__ import annotations

import csv
import importlib.util
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.applications import ion_processor as application
from msplatform.adapters.simion import ip_evaluation
from msplatform.adapters.simion.resources import native_resource_path
from msplatform.compute.api import calculate
from msplatform.compute.ion_processor import (
    IonProcessorNativeRequest,
    IonProcessorWholeUnitReplayRequest,
)
from msplatform.io.manifest_records import file_record
from msplatform.results.ip_continuation import IP_FLIGHT_COMPLETION
from msplatform.storage import ArtifactStore


class NativeCalculationTests(unittest.TestCase):
    def test_retired_owner_and_forbidden_source_options_are_absent(self):
        target = "msplatform.workflows.ion_processor.native_functional"
        try:
            spec = importlib.util.find_spec(target)
        except ModuleNotFoundError as error:
            if not error.name or not (target == error.name or target.startswith(error.name + ".")):
                raise
            spec = None
        self.assertIsNone(spec)
        for name in ("recover_native_stage", "recover_native_publication"):
            self.assertFalse(hasattr(application, name))
        self.assertFalse((Path(__file__).resolve().parents[3]/"src/msplatform/backends/simion/ip_batching.py").exists())
        for kwargs in (dict(injected_source="old"), dict(continuation_manifest="old")):
            with self.assertRaises(TypeError):
                IonProcessorNativeRequest(**kwargs)

    def test_actual_fresh_admission_uses_explicit_store_and_original_budget(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            simion = root / "simion.exe"
            simion.write_bytes(b"INERT IDENTITY; NEVER LAUNCHED")
            context = SimpleNamespace(tools={"simion": simion})
            store = SimpleNamespace(root=root / "actual-store")
            with patch.object(
                application, "run_managed_stage", return_value={"status": "CONTROLLED_ADMISSION_ONLY"}
            ) as submit:
                calculate(
                    IonProcessorNativeRequest(),
                    context=context,
                    artifact_store=store,
                    run_id="20261202_120000__test__simion__ip-native",
                )
            submitted = submit.call_args.kwargs
            self.assertIs(submitted["artifact_store"], store)
            self.assertEqual(submitted["descriptor"]["mode"], "native_electrode_functional")
            self.assertEqual(submitted["expected_operation_ids"], ("evaluate_ion_processor",))
            inputs = submitted["action"].keywords["inputs"]
            self.assertEqual(inputs["resource_profile_store_root"], str(store.root))
            self.assertNotIn("continuation_manifest", inputs)
            self.assertEqual(submitted["retention"]["class"], "solver_review")
            self.assertTrue(
                any(Path(item["path"]) == application._native_stage_resource() for item in submitted["commitment_inputs"])
            )
            self.assertIn(application._native_process_resource(),
                          [Path(item["path"]) for item in submitted["commitment_inputs"]])

    def test_single_application_stage_and_simion_leaf(self):
        leaf = application._native_process_resource()
        stage = application._native_stage_resource()
        self.assertIn("applications", stage.parts)
        self.assertNotIn("msplatform.applications", leaf.read_text(encoding="utf-8"))
        self.assertNotIn("Invoke-ResourceBudgetedProcess", leaf.read_text(encoding="utf-8"))
        relative_leaf = leaf.relative_to(stage.parents[2]).as_posix()
        source = stage.read_text(encoding="utf-8").splitlines()
        self.assertEqual(
            [line.strip() for line in source if line.lstrip().startswith(". ") and leaf.name in line],
            [f". (Join-Path $packageRoot '{relative_leaf}')"],
        )
        self.assertFalse(stage.with_name(leaf.name).exists())
        self.assertFalse(leaf.with_name("evaluate_ion_processor.ps1").exists())
        with self.assertRaisesRegex(ValueError, "unsupported SIMION native resource"):
            native_resource_path("evaluate_ion_processor.ps1")
        self.assertFalse(hasattr(ip_evaluation, "launch_native_evaluation"))

    def test_stage_freezes_actual_invoked_sources_and_passes_store_discovery(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            run = root / "run"
            inputs = run / "inputs"
            inputs.mkdir(parents=True)
            (inputs / "runtime_profiles.json").write_text("{}", encoding="utf-8")
            (inputs / "ion_processor_native_inputs.json").write_text("{}", encoding="utf-8")
            native_work = root / "private-work"
            native_work.mkdir()
            captured = []
            records = {}
            declared = []
            context = SimpleNamespace(
                python_executable=root / "python.exe",
                powershell_executable=root / "pwsh.exe",
                tools={"simion": root / "simion.exe"},
            )

            def run_process(operation, **values):
                from tests.components.ion_processor.test_owner_finalization_recovery import _write_inert_aggregate

                captured.append((operation, values))
                _write_inert_aggregate(run / "results")
                (inputs / "resolved_model.json").write_text("{}", encoding="utf-8")
                (run / IP_FLIGHT_COMPLETION).write_text(json.dumps(dict(
                    schema_version=1, role="ion_processor_flight_completion",
                    native_completed=True, writers_stopped=True)), encoding="utf-8")
                return {"observation": {"exit_code": 0}}

            session = SimpleNamespace(
                input_dir=inputs,
                native_work_directory=lambda: native_work,
                artifact_run_dir=run,
                writers_stopped=True,
                declare_file=lambda path, role: declared.append((path.name, role)),
                context=context,
                run_id="test",
                run_process=run_process,
                add_input=lambda name, value: records.update({name: value}),
            )
            values = dict(
                source_profile="functional",
                configuration_directory=root / "config",
                native_field_run=None,
                replay_manifest=None,
                resource_profile_store_root=str(root / "chosen-store"),
            )
            admitted = file_record(application._native_stage_resource(), "required_evidence")
            adapter = file_record(application._native_process_resource(), "required_evidence")
            application._launch_native_evaluation(
                session, inputs=values, profile={"limits": {}}, launcher_record=admitted, adapter_record=adapter
            )
            operation, call = captured[0]
            argv = call["arguments"]
            self.assertEqual(operation, "evaluate_ion_processor")
            self.assertEqual((call["role"], call["stage"]), ("SIMION", "evaluate_ion_processor"))
            self.assertEqual(argv[argv.index("-File") + 1], admitted["path"])
            self.assertEqual(argv[argv.index("-ResourceProfileStoreRoot") + 1], str(root / "chosen-store"))
            self.assertNotIn("-ResourceProfileRunsRoot", argv)
            self.assertEqual(argv[argv.index("-NativeWorkDirectory") + 1], str(native_work))
            self.assertEqual(
                (inputs / "ion_processor_native_stage.ps1").read_bytes(), application._native_stage_resource().read_bytes()
            )
            self.assertIn(records["native_launcher"], call["immutable_input_records"])
            self.assertIn(records["native_process_support"], call["immutable_input_records"])
            self.assertIn(adapter, call["immutable_input_records"])
            self.assertEqual((inputs / "ip_native_process_support.ps1").read_bytes(),
                             application._native_process_resource().read_bytes())
            negative = SimpleNamespace(**dict(vars(session), input_dir=root / "bad-inputs"))
            negative.input_dir.mkdir()
            with self.assertRaisesRegex(ValueError, "differs"):
                application._launch_native_evaluation(
                    negative, inputs=values, profile={"limits": {}}, launcher_record=dict(admitted, sha256="0" * 64),
                    adapter_record=adapter,
                )
            adapter_negative = SimpleNamespace(**dict(vars(session), input_dir=root / "bad-adapter-inputs"))
            adapter_negative.input_dir.mkdir()
            with self.assertRaisesRegex(ValueError, "process support differs"):
                application._launch_native_evaluation(
                    adapter_negative, inputs=values, profile={"limits": {}}, launcher_record=admitted,
                    adapter_record=dict(adapter, sha256="0" * 64),
                )
            self.assertEqual(len(captured), 1)
            self.assertIn(("native_flight_completion.json", "required_evidence"), declared)
            self.assertIn(("batch_merge_receipt.json", "required_evidence"), declared)

    def test_current_replay_admission_refuses_archive_and_exact_record_tamper(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = ArtifactStore(root / "store")
            source = root / "archive/run_manifest.json"
            source.parent.mkdir()
            source.write_text("{}", encoding="utf-8")
            with patch.object(application, "_evaluate", side_effect=AssertionError("no native admission")) as submit:
                with self.assertRaisesRegex(ValueError, "current producer"):
                    calculate(
                        IonProcessorWholeUnitReplayRequest(file_record(source)),
                        context=object(),
                        artifact_store=store,
                        run_id="unused",
                    )
                with self.assertRaises(AssertionError):
                    calculate(
                        IonProcessorWholeUnitReplayRequest(dict(file_record(source), sha256="0" * 64)),
                        context=object(),
                        artifact_store=store,
                        run_id="unused",
                    )
                submit.assert_not_called()

    def sealed_replay_source(self, store, index, *, native_completed=False, old_owner=False,
                             writers_stopped=True, bound_completion=True):
        run_id = f"20261202_12000{index}__test__simion__ip-unit-source"
        with store.inplace_asset("native_stage", "controlled-ip-source-" + str(index), run_id=run_id) as (
            asset,
            base,
            claim,
            seal,
        ):
            run = base / "runs" / run_id
            (run / "inputs/owner").mkdir(parents=True)
            (run / "results").mkdir()
            (run / "simion").mkdir()
            owner = Path(application.__file__).resolve()
            frozen = run / "inputs/owner/action.py"
            frozen.write_bytes(owner.read_bytes())
            entry = file_record(owner)
            frozen_entry = file_record(frozen)
            if old_owner:
                entry["path"] = str(owner.parents[1] / "workflows/ion_processor/native_functional.py")
            execution = dict(
                schema_version=2,
                role="managed_stage_request",
                stage=dict(project="ion_processor", mode="native_electrode_functional", run_id=run_id),
                expected_operation_ids=["evaluate_ion_processor"],
                payload=dict(native_calculation="ion_processor"),
                action=dict(source_entrypoint=entry, entrypoint=frozen_entry),
            )
            files = {
                "execution": run / "inputs/execution_request.json",
                "native": run / "inputs/ion_processor_native_inputs.json",
                "model": run / "inputs/resolved_model.json",
                "plan": run / "results/simion_execution_batch_plan.json",
                "completion": run / IP_FLIGHT_COMPLETION,
                "field": run / "simion/native_field_samples.csv",
                "summary": run / "summary.json",
            }
            files["execution"].write_text(json.dumps(execution), encoding="utf-8")
            files["native"].write_text(
                json.dumps(
                    dict(
                        schema_version=1,
                        role="ion_processor_native_inputs",
                        producer="ion_processor_native_evaluation",
                        parameters=dict(source_profile="functional"),
                    )
                ),
                encoding="utf-8",
            )
            files["model"].write_text("{}", encoding="utf-8")
            files["plan"].write_text("{}", encoding="utf-8")
            files["completion"].write_text(json.dumps(dict(schema_version=1,
                role="ion_processor_flight_completion", native_completed=native_completed,
                writers_stopped=writers_stopped)), encoding="utf-8")
            files["field"].write_text("INERT ADMISSION FIXTURE; NOT FIELD DATA", encoding="utf-8")
            files["summary"].write_text(
                json.dumps(
                    dict(
                        role="INERT_ADMISSION_FIXTURE",
                        run_id=run_id,
                        status="failed",
                        native_completed=native_completed,
                    )
                ),
                encoding="utf-8",
            )
            config = run / "run_config.json"
            config.write_text(
                json.dumps(dict(run_id=run_id, project="ion_processor", mode="native_electrode_functional")),
                encoding="utf-8",
            )
            manifest = dict(
                schema_version=2,
                role="simulation_run_manifest",
                project="ion_processor",
                mode="native_electrode_functional",
                run_id=run_id,
                status="failed",
                run_config=file_record(config),
                inputs={
                    name: file_record(path)
                    for name, path in files.items()
                    if name not in {"summary", "field", "plan", "completion"}
                },
                outputs=[file_record(files[name]) for name in ("summary", "field", "plan")]
                    + ([file_record(files["completion"])] if bound_completion else []),
            )
            path = run / "run_manifest.json"
            path.write_text(json.dumps(manifest), encoding="utf-8")
            seal()
            return file_record(path), run


    def test_replay_requires_current_registered_producer_and_preserves_exact_source(self):
        with tempfile.TemporaryDirectory() as directory:
            store = ArtifactStore(Path(directory) / "store")
            cases = (
                ({}, None),
                (dict(native_completed=True), "read-only analysis"),
                (dict(old_owner=True), "current managed native producer"),
                (dict(writers_stopped=False), "writer completion is unknown"),
                (dict(bound_completion=False), "lacks one consistent bound input"),
            )
            for index, (options, error) in enumerate(cases):
                record, root = self.sealed_replay_source(store, index, **options)
                before = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}
                with patch.object(
                    application, "_evaluate", return_value={"status": "CONTROLLED_ADMISSION_ONLY"}
                ) as submit:
                    request = IonProcessorWholeUnitReplayRequest(record)
                    if error:
                        with self.assertRaisesRegex(ValueError, error):
                            calculate(request, context=object(), artifact_store=store, run_id="unused")
                        submit.assert_not_called()
                    else:
                        calculate(request, context=object(), artifact_store=store, run_id="unused")
                        self.assertEqual(submit.call_args.kwargs["replay_source"]["manifest_record"], record)
                        self.assertEqual(submit.call_args.kwargs["source_profile"], "functional")
                self.assertEqual({path: path.read_bytes() for path in root.rglob("*") if path.is_file()}, before)
            with store._db() as database:
                self.assertEqual(database.execute("SELECT count(*) FROM runs").fetchone()[0], 0)

    def test_ready_replay_predecessor_is_required_before_action_and_survives_collection(self):
        from msplatform.execution.owner import standalone_native_store, current_managed_native_store
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);store=ArtifactStore(root/'store')
            record,source=self.sealed_replay_source(store,7)
            asset=store.native_run_status(source.name)['asset_id']
            before={path:path.read_bytes() for path in source.rglob('*') if path.is_file()}
            profile=root/'inert-profile.json';profile.write_text('{}')
            publication={}
            def execute_guarded_replay(**kwargs):
                replay_source=kwargs['replay_source']
                self.assertEqual(replay_source['required_source_assets'],(asset,))
                with standalone_native_store(store,task_key='inert-ip-replay-dependency',budget=8*1024**2) as scope:
                    work=store.root/Path(store.run_status(scope['parent_run_id'])['work_path'])
                    inputs=work/'inputs';inputs.mkdir()
                    config=work/'run_config.json';config.write_text('{"inputs":{}}')
                    roles={}
                    session=SimpleNamespace(input_dir=inputs,artifact_run_dir=work,run_config=config,
                        add_input=lambda *args:None,file_roles=roles,
                        declare_file=lambda path,role:roles.update({str(path):role}))
                    def inert_leaf(*args,**values):
                        # This assertion is before any replacement native action:
                        # the real guard-selected source is already enrolled.
                        self.assertIn(asset,current_managed_native_store()['required_source_assets'])
                        (work/'summary.json').write_text(json.dumps(dict(role='ion_processor_functional_summary',
                            status='success',native_completed=False,fixture='INERT_DEPENDENCY_ONLY_NO_SOLVER')))
                    with patch.object(application,'_launch_native_evaluation',side_effect=inert_leaf):
                        result=application._execute(session,inputs=dict(configuration_directory='explicit-inert-authority'),
                            profile=dict(source_path=str(profile)),launcher_record={},adapter_record={},replay_source=replay_source)
                    self.assertEqual(result['summary']['fixture'],'INERT_DEPENDENCY_ONLY_NO_SOLVER')
                publication.update(run_id=scope['parent_run_id'],path=scope['published_path'])
                return {'status':'INERT_DEPENDENCY_PUBLICATION'}
            with patch.object(application,'_evaluate',side_effect=execute_guarded_replay):
                calculate(IonProcessorWholeUnitReplayRequest(record),context=object(),
                    artifact_store=store,run_id='unused-by-inert-test')
            # The original source guard has now exited. Its cache asset must
            # remain through the actual Store publication dependency edge.
            published=json.loads((publication['path']/'run_manifest.json').read_text())
            self.assertIn(asset,published['required_assets'])
            self.assertEqual(store.asset_status(asset)['state'],'ready')
            store.collect(target_bytes=1024**3)
            self.assertEqual(store.asset_status(asset)['state'],'ready')
            self.assertEqual(before,{path:path.read_bytes() for path in source.rglob('*') if path.is_file()})

    def test_diagnostics_use_new_canonical_output_when_source_has_no_table(self):
        from tests.components.ion_processor.test_diagnostics import DiagnosticsTests
        from msplatform.applications.ip_diagnostics import prepare_data

        fixture = DiagnosticsTests("test_current_discrete_events_read_only_canonical_product")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        expected = prepare_data(fixture.run, historical_sample_record=fixture.sample_record())
        with tempfile.TemporaryDirectory() as directory:
            canonical = Path(directory) / "particle_state.parquet"
            source = fixture.run / "results/particle_state.parquet"
            canonical.write_bytes(source.read_bytes())
            source.unlink()
            before = {path: path.read_bytes() for path in fixture.run.rglob("*") if path.is_file()}
            actual = prepare_data(fixture.run, canonical_state=canonical, historical_sample_record=fixture.sample_record())
            for name in ("sources", "terminals", "tracks", "exit_efficiencies"):
                self.assertEqual(actual[name], expected[name])
            self.assertEqual({path: path.read_bytes() for path in fixture.run.rglob("*") if path.is_file()}, before)

    def test_population_kernel_matches_immutable_original_analyzer_witness(self):
        import base64
        import hashlib
        import zlib
        from msplatform.components.ion_processor.population_analysis import analyze_population
        from msplatform.results.ip_source import frozen_release_states
        witness_path=Path(__file__).with_name("fixtures")/"ip_analyzer_old_witness.json"
        witness=json.loads(witness_path.read_text(encoding="utf-8"))
        before=witness_path.read_bytes()
        with tempfile.TemporaryDirectory() as directory:
            for name,case in witness["cases"].items():
                with self.subTest(case=name):
                    run=Path(directory)/name
                    for relative,record in case["inputs"].items():
                        payload=zlib.decompress(base64.b64decode(record["zlib_base64"],validate=True))
                        self.assertEqual(len(payload),record["size"])
                        self.assertEqual(hashlib.sha256(payload).hexdigest(),record["sha256"])
                        path=run/relative;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(payload)
                    config=json.loads((run/"inputs/resolved_model.json").read_text(encoding="utf-8-sig"))
                    source=config["source"]
                    historical=("injected_source" not in config and type(source.get("schema_version")) is int
                                and source["schema_version"]==1 and source.get("role")=="repository_ion_release")
                    try:
                        sources=frozen_release_states(run,config,historical=historical)
                        if sources:
                            with (run/"simion/events.csv").open(encoding="utf-8",newline="") as stream:raw=list(csv.DictReader(stream))
                        else:raw=[]
                        census=json.loads((run/"inputs/upstream_mother_census.json").read_text(encoding="utf-8-sig")) if "injected_source" in config else None
                        rows,summary=analyze_population(config,sources,raw,upstream_census=census)
                    except Exception as error:
                        actual=dict(kind="exception",type=f"{type(error).__module__}.{type(error).__qualname__}",message=str(error))
                    else:actual=dict(kind="return",value=summary)
                    self.assertEqual(actual,case["outcome"])
        self.assertEqual(witness_path.read_bytes(),before)
