"""Real provider/API wiring and independent port-mating arithmetic."""
from __future__ import annotations
from msplatform.applications.assembly_fields import admit_split_field_facts

from msplatform.applications.capability_planning import compile_admitted_simion_geometry as compile_assembly_geometry

import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from contextlib import ExitStack, contextmanager, nullcontext
from unittest.mock import patch

from msplatform import applications as applications_api, assembly as assembly_api, components as component_api, examples as example_api
from msplatform import execution as execution_api
from msplatform.compute.api import calculate
from msplatform.compute.cad import CadExportRequest
from msplatform import particle_release as particle_release_api
from msplatform.applications import simion_operations as simion_api
from msplatform.contracts.machine_contracts import ContractError
from msplatform.results.artifacts import open_artifact
from msplatform.compute.trajectory_analysis import TrajectoryComparisonRequest


def expert_context(*, workspace, tools, policy):
    """Backend wiring fixtures use the explicit expert constructor."""
    from msplatform.execution.resources import resource_path
    return execution_api.ExecutionContext(workspace=Path(workspace).absolute(),
        python_executable=tools["python"], powershell_executable=tools["powershell"], tools=tools,
        host_state_path=policy["host_state_path"],
        policy_path=policy.get("policy_path", resource_path("host_resource_policy.json")),
        execution_root=policy.get("execution_root"), stage_policy_path=policy.get("stage_policy_path"))


@contextmanager
def managed_store_fixture(root):
    from msplatform.execution.owner import managed_native_store
    from msplatform.storage import ArtifactStore
    store = ArtifactStore(Path(root) / 'store')
    with ExitStack() as lifetime, managed_native_store(
            store, task_key='platform-api-fixture', lifetime=lifetime, account=lambda path: None):
        yield store


def deployment_fixture(base):
    stage = dict(limits=dict(wall_clock_seconds=600, transient_run_directory_bytes=104857600,
        process_tree_working_set_bytes=4294967296, minimum_system_available_memory_bytes=1073741824,
        compact_final_retained_bytes=104857600, automatic_retry_count=0),
        artifact_retention=dict(policy_version=1, **{"class": "solver_review"}, reason="Deployment regression"))
    stage_path = base / "stages.json"
    stage_path.write_text(json.dumps(dict(schema_version=1, role="execution_stage_policy",
        stages=dict(export_cad=stage))), encoding="utf-8")
    document = dict(schema_version=1, role="execution_environment",
        tools=dict(python="python.exe", powershell="pwsh.exe"), policy=dict(host_state_path="shared.sqlite3"),
        profiles=dict(standard=dict(stage_policy_path="stages.json",
            overrides=dict(export_cad=dict(limits=dict(wall_clock_seconds=700))))))
    path = base / "machine.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path, document, stage


def deployment_action(session):
    path = session.declare_file(session.result_dir / "evidence.txt", "required_evidence")
    path.write_text("deployment owner evidence", encoding="utf-8")
    return dict(status="success", summary={}, output_paths=[str(path)], required_output_paths=[str(path)],
        retention_preserve_paths=[], manifest_extra_fields={})


def compile_current(assembly, numerics):
    from msplatform.assembly.models.oa_tof.split_geometry import admit_split_geometry_facts
    return compile_assembly_geometry(assembly, numerics=numerics,
        split_facts=admit_split_geometry_facts(assembly))


def compile_example():
    # New authors use independent RF, OA and downstream TOF.
    case = example_api.load_example_document("rf_split_oatof_native_small_v1")
    components = {name: component_api.resolve_component(request) for name, request in case['component_requests'].items()}
    assembly = assembly_api.assemble(case['composition'], components)
    compiled = compile_current(assembly, case['numerics']['geometry'])
    return case, components, assembly, compiled


class PlatformApiTests(unittest.TestCase):
    def test_selected_simion_executable_is_checked_without_search(self):
        from msplatform.adapters.simion.tool_paths import available_simion_2020_executable

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            selected = root / 'SIMION.EXE'
            other = root / 'other.exe'
            other.touch()
            self.assertIsNone(available_simion_2020_executable(None))
            self.assertIsNone(available_simion_2020_executable(selected))
            self.assertIsNone(available_simion_2020_executable(other))
            selected.mkdir()
            self.assertIsNone(available_simion_2020_executable(selected))
            selected.rmdir()
            selected.touch()
            self.assertEqual(available_simion_2020_executable(selected), selected)

    def test_recorded_sfi_births_reach_real_tracing_planner_without_sampling(self):
        import csv
        from importlib.resources import files
        from msplatform.contracts.clock import ClockIdentity
        from msplatform.io.manifest_records import file_record
        from msplatform.particle_release.authoring import load_recorded_release
        from msplatform.particle_release.cylinder import CANONICAL_COLUMNS
        from msplatform.adapters.simion.tracing_execution import plan_tracing_execution
        from msplatform.inputs.tracing_author import read_trace_author
        from msplatform.applications.native_tracing import compile_simion_model

        recipe_path = Path(__file__).resolve().parents[2] / 'src/msplatform/examples/rf_split_oatof_native_small_v1.json'
        recipe = read_trace_author(recipe_path).to_dict()
        request = recipe['resolved_release']
        generated = particle_release_api.sample_release(request).to_dict()['realization']['generator_rows']
        for row, particle_id in zip(generated, request['particle_ids'], strict=True):
            row['particle_id'] = particle_id
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source_path = root / 'recorded_birth.csv'
            with source_path.open('w', encoding='utf-8', newline='') as stream:
                writer = csv.DictWriter(stream, fieldnames=CANONICAL_COLUMNS, extrasaction='ignore', lineterminator='\n')
                writer.writeheader()
                writer.writerows(generated)
            source_record = file_record(source_path)
            with source_path.open(encoding='utf-8-sig', newline='') as stream:
                original = list(csv.DictReader(stream))
            ids = request['particle_ids']
            self.assertEqual(ids, [1000003, 1000020, 1000037])
            clock = ClockIdentity(**request['clock'])
            clock_records = {}
            for name, resource in (('clock_authority', 'instrument_clock_authority_v1.json'),
                                   ('instrument_epoch', 'instrument_epoch_v1.json')):
                path = root / (name + '.json')
                path.write_bytes(files('msplatform.examples').joinpath(resource).read_bytes())
                clock_records[name] = file_record(path)
            with patch('msplatform.particle_release.authoring.generate_release_states', side_effect=AssertionError('resampled')),\
                 patch('subprocess.Popen', side_effect=AssertionError('recorded-birth planning launched a tool')):
                packet = load_recorded_release(source_record, clock=clock,
                    frame_id=request['release_spec']['frame_id'], source_component_id=request['source_component_id'],
                    species_id=request['species_id'], species_kind=request['release_spec']['species']['species_kind'],
                    relative_weights=request['relative_weights'], instrument_origin_us=request['instrument_origin_us'],
                    expected_particle_ids=ids)
                model = compile_simion_model(recipe)
                plan = plan_tracing_execution(model, particles=packet, clock_records=clock_records,
                    propagation=dict(schema_version=1, scope='continuous_assembly',
                        end_policy=dict(maximum_particle_age_us=200.), consumed_plane_events=[], stop=None),
                    observations=dict(plane_observations=[dict(schema_version=2, observation_id='detector',
                        source_instance_id=model.document['geometry']['frontend_geometry']['tof_instance_id'],
                        surface_id='detector_active_face', max_records=len(ids))]),
                    numerics=dict(maximum_step_us=.001, trajectory_quality=17, rf_steps_per_period=80))
            self.assertEqual([row['particle_id'] for row in plan['rows']], ids)
            self.assertEqual(len(plan['source_provenance']['mother_records']), len(ids))
            for before, after in zip(original, packet['rows'], strict=True):
                self.assertEqual(after['particle_birth_time_us'], float(before['birth_time_s']) * 1e6)
                self.assertEqual(after['mass_amu'], float(before['mass_amu']))
                self.assertEqual(after['charge_state'], int(before['charge_state']))
                self.assertEqual(after['particle_weight'], 1.)
                for axis in 'xyz':
                    self.assertEqual(after['position_'+axis+'_mm'], float(before[axis+'_mm']))
                    self.assertEqual(after['velocity_'+axis+'_m_s'], float(before['v'+axis+'_m_s']))
            self.assertEqual(plan['source_provenance']['recorded_birth_source']['record'], source_record)
            with self.assertRaisesRegex(ValueError, 'ordered mother IDs'):
                load_recorded_release(source_record, clock=clock, frame_id=request['release_spec']['frame_id'],
                    source_component_id=request['source_component_id'], species_id=request['species_id'],
                    species_kind=request['release_spec']['species']['species_kind'], relative_weights=None,
                    instrument_origin_us=request['instrument_origin_us'], expected_particle_ids=list(reversed(ids)))
            altered = copy.deepcopy(packet)
            altered['rows'][0]['particle_birth_time_us'] += 1
            with self.assertRaisesRegex(ValueError, 'differs from its bound source'):
                plan_tracing_execution(model, particles=altered, clock_records=clock_records,
                    propagation=plan['propagation'], observations=plan['observations'], numerics=plan['numerics'])
            source_path.write_bytes(b'tampered')
            with self.assertRaises(AssertionError):
                plan_tracing_execution(model, particles=packet, clock_records=clock_records,
                    propagation=plan['propagation'], observations=plan['observations'], numerics=plan['numerics'])

    def test_public_trajectory_comparison_opens_explicit_references_and_existing_products_read_only(self):
        from tests.contracts.test_simion_trajectory_comparison import PublishedTrajectoryComparisonTests
        fixture = PublishedTrajectoryComparisonTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        left, right = [fixture.opened(value) for value in fixture.fixtures]
        selection, method = copy.deepcopy(fixture.selection), copy.deepcopy(fixture.method)
        with patch("subprocess.Popen", side_effect=AssertionError("tool")),\
             patch.object(Path, "mkdir", side_effect=AssertionError("mkdir")),\
             patch.object(Path, "write_text", side_effect=AssertionError("write")),\
             patch("msplatform.execution.owner.run_managed_stage", side_effect=AssertionError("owner")):
            result = calculate(TrajectoryComparisonRequest(open_artifact(left.reference, expected_kind='trajectory_result'), open_artifact(right.reference, expected_kind='trajectory_result'), selection=selection, method=method))
            opened = calculate(TrajectoryComparisonRequest(left, right, selection=selection, method=method))
        self.assertEqual(result, opened)
        self.assertEqual(result["status"], "comparison_completed")
        self.assertEqual(result["matched_particle_ids"], [7, 99, 123])
        self.assertEqual(result["coverage"]["left"]["denominator_count"], 4)
        self.assertEqual(result["producers"]["left"]["status"], "failed")
        self.assertEqual(result["scientific_qualification"], "not_granted")
        self.assertEqual(selection, fixture.selection)
        self.assertEqual(method, fixture.method)

    def test_store_recovery_apis_replay_publication_without_legacy_owner_or_science(self):
        from msplatform.execution import owner
        from msplatform.storage import ArtifactStore

        with tempfile.TemporaryDirectory() as directory:
            store = ArtifactStore(Path(directory) / "store")
            run, work = store.begin_run()
            (work / "payload").write_bytes(b"original failed evidence")
            with store.run_writer(run):
                store.mark_running(run)
                with patch("msplatform.storage.store.os.replace", side_effect=OSError("interrupted")):
                    with self.assertRaises(OSError):
                        store.publish_run(work, run_id=run)
                store.finish_run(run, "failed", reason="original failure")
            with patch("subprocess.Popen", side_effect=AssertionError("API must not replay science")):
                self.assertTrue(store.recover_run_publication(run))
                self.assertFalse(store.recover_run_publication(run))
                with self.assertRaises(TypeError):
                    store.recover_run_publication(run, mode="native_checkpoint")
                with self.assertRaises(TypeError):
                    store.recover_run_publication(run, completion_api=None)
                with self.assertRaises(KeyError):
                    store.recover_run_publication("unknown-run")
                cache_work = store.new_work()
                (cache_work / "data").write_bytes(b"cache")
                ready_asset = store.put_asset("field", "ready-not-native-stage", cache_work)
                with self.assertRaisesRegex(ValueError, "not an in-place native stage"):
                    owner.recover_managed_native_store_stage(store, ready_asset, context=None)
            status = store.run_status(run)
            self.assertEqual(status["execution_status"], "failed")
            self.assertEqual(status["reason"], "original failure")
            self.assertEqual(store.inspect_run(run).joinpath("payload").read_bytes(), b"original failed evidence")
            with store._db() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM run_writers WHERE run_id=?", (run,)).fetchone()[0], 0)

    def test_neutral_cad_and_raw_model_require_viewer_selection_without_tool_probe(self):
        from msplatform.io.manifest_records import file_record
        from msplatform.results.artifacts import OpenedArtifact
        from msplatform.storage import ArtifactStore

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = ArtifactStore(root / "viewer-store")
            step = root / "model.step"
            step.write_bytes(b"opaque STEP transport fixture")
            bound = file_record(step, "required_evidence")
            manifest = root / "run_manifest.json"
            manifest.write_text(json.dumps(dict(schema_version=1, role="simulation_run_manifest",
                status="success", inputs={}, outputs=[bound], products={"cad": dict(schema_version=1,
                    kind="cad_geometry", status="complete", metadata={}, data={"step": bound})})), encoding="utf-8")
            raw = dict(manifest=file_record(manifest, "required_evidence"), product_id="cad")
            cad = open_artifact(raw, expected_kind="cad_geometry")
            unknown = OpenedArtifact(kind="prepared_model", product_id="unknown", reference=raw,
                metadata={}, records={}, paths={}, producer=dict(status="success"))
            comsol = OpenedArtifact(kind="prepared_model", product_id="comsol", reference=raw,
                metadata={"backend": "comsol"}, records={}, paths={}, producer=dict(status="success"))
            paths = {name: root / exe for name, exe in (("simion", "simion.exe"),
                ("comsol", "comsol.exe"), ("solidworks", "sldworks.exe"))}
            context = expert_context(workspace=root / "uncreated",
                tools=dict(python=Path(sys.executable), powershell=Path(sys.executable), **paths),
                policy=dict(host_state_path=root / "state.sqlite3"))
            original_stat = Path.stat

            def stat(path, *args, **kwargs):
                if path in paths.values():
                    raise AssertionError(f"unselected viewer probed {path}")
                return original_stat(path, *args, **kwargs)

            with patch.object(Path, "stat", stat), \
                 patch("msplatform.execution.owner.run_managed_stage") as owner, \
                 patch("subprocess.Popen", side_effect=AssertionError("unselected viewer was launched")):
                for source in (raw, cad, unknown, comsol):
                    with self.subTest(kind=getattr(source, "kind", "raw")), \
                         self.assertRaisesRegex(ContractError, "explicit viewing application"):
                        applications_api.open_model(source, context=context, artifact_store=store)
                owner.assert_not_called()
            self.assertFalse(context.workspace.exists())

    def test_open_model_dispatches_owned_view_without_export_solve_or_hidden_ack(self):
        from msplatform.applications.model_execution import execute_open_model
        from msplatform.results.artifacts import OpenedArtifact
        from msplatform.io.manifest_records import file_record

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            from msplatform.storage import ArtifactStore
            store = ArtifactStore(root / "viewer-store")
            exe, template, assembly_template, manifest = (root / "sldworks.exe", root / "part.prtdot",
                root / "assembly.asmdot", root / "manifest.json")
            exe.write_bytes(b"INERT_NOT_SOLIDWORKS")
            template.write_bytes(b"INERT_NOT_TEMPLATE")
            assembly_template.write_bytes(b"INERT_NOT_TEMPLATE")
            manifest.write_text("{}", encoding="utf-8")
            source = OpenedArtifact(kind="cad_geometry", product_id="cad_geometry",
                reference=dict(manifest=file_record(manifest, "required_evidence"), product_id="cad_geometry"),
                metadata={}, records={}, paths={}, producer=dict(status="success"))
            limits = dict(wall_clock_seconds=600, transient_run_directory_bytes=104857600,
                process_tree_working_set_bytes=2147483648, minimum_system_available_memory_bytes=1048576,
                compact_final_retained_bytes=104857600, automatic_retry_count=0)
            runtime = dict(com_class="SldWorks.Application.30", part_template=str(template),
                           assembly_template=str(assembly_template), lifecycle="document_close")
            stage = dict(limits=limits, runtime=runtime,
                artifact_retention=dict(policy_version=1, **{"class": "solver_review"}, reason="Viewer transport fixture"))
            policy = root / "policy.json"
            policy.write_text(json.dumps(dict(schema_version=1, role="execution_stage_policy", stages=dict(open_model=stage))), encoding="utf-8")
            other_tools = dict(simion=root / "simion.exe", comsol=root / "comsol.exe")
            context = expert_context(workspace=root / "uncreated",
                tools=dict(python=Path(sys.executable), powershell=Path(sys.executable), solidworks=exe, **other_tools),
                policy=dict(host_state_path=root / "state.sqlite3", stage_policy_path=policy))
            sentinel = {"software_fixture": True}
            original_stat = Path.stat
            probed = []

            def stat(path, *args, **kwargs):
                if path in other_tools.values():
                    raise AssertionError(f"SolidWorks viewer probed an unselected tool: {path}")
                if path == exe:
                    probed.append(path)
                return original_stat(path, *args, **kwargs)

            with patch.object(Path, "stat", stat), \
                 patch("msplatform.execution.owner.run_managed_stage", return_value=sentinel) as owner,\
                 patch("subprocess.Popen", side_effect=AssertionError("transport test launched a tool")):
                self.assertIs(applications_api.open_model(source, application="solidworks", context=context, artifact_store=store), sentinel)
                self.assertEqual(probed, [exe])
                call = owner.call_args.kwargs
                self.assertEqual(call["expected_operation_ids"], ("materialize_view", "view_model"))
                self.assertEqual(call["operation_dependencies"], {"view_model": ["materialize_view"]})
                self.assertIs(call["action"].func, execute_open_model)
                self.assertIs(call["action"].keywords["model_reference"], source)
                self.assertEqual(call["action"].keywords["application_settings"], runtime)
                self.assertNotIn("source_references", call)
                self.assertIs(call["artifact_store"], store)
                self.assertEqual(call["payload"]["stage_policy"], stage)
                owner.reset_mock()
                checks = dict(schema_version=1, kind="selected_solid_geometry_v1", selected_step_members=["member_00008"])
                with patch("msplatform.applications.model_execution._inspection_input") as read_report:
                    self.assertIs(applications_api.open_model(source, application="solidworks", context=context, checks=checks, artifact_store=store), sentinel)
                    read_report.assert_called_once_with(source, checks)
                    self.assertEqual(owner.call_args.kwargs["action"].keywords["checks"], checks)
                    self.assertEqual(owner.call_args.kwargs["payload"]["checks"], checks)
                owner.reset_mock()
                with self.assertRaisesRegex(ValueError, "does not support"):
                    applications_api.open_model(source, application="simion", context=context, checks=checks, artifact_store=store)
                owner.assert_not_called()
                with self.assertRaisesRegex(ValueError, "prepared_model|PreparedModel|unsolved"):
                    applications_api.open_model(source, application="simion", context=context, artifact_store=store)
                owner.assert_not_called()
            self.assertFalse(context.workspace.exists())

    def test_simion_view_dispatches_same_model_preparation_and_explicit_gui_graph(self):
        from types import SimpleNamespace
        from msplatform.applications.simion_model_execution import execute_simion_open_model
        from msplatform.adapters.simion.prepared_model import compile_prepared_model
        from msplatform.assembly.models.oa_tof.split_geometry import admit_split_geometry_facts
        from msplatform.applications.simion_model_execution import prepare_view
        from msplatform.results.artifacts import OpenedArtifact
        from msplatform.io.manifest_records import file_record, verify_record

        case, _, assembly, compiled = compile_example()
        components = {name: compiled.components_resolved[name]
                      for name in compiled.frontend_geometry["composition_plan"]["scope"]["instance_ids"]}
        drive = dict(groups=case['drive']["groups"], pulse=case['drive']["pulse"],
            clock=dict(clock_epoch_id="view-transport-fixture", authority_sha256="A" * 64, phase_reference_instrument_time_us=0.))
        model = compile_prepared_model(compiled, components, drive=drive, physics=case['physics'],
            split_facts=admit_split_geometry_facts(assembly))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            from msplatform.storage import ArtifactStore
            store = ArtifactStore(root / "viewer-store")
            exe, manifest = root / "simion.exe", root / "manifest.json"
            exe.write_bytes(b"INERT_NOT_SIMION")
            manifest.write_text("{}", encoding="utf-8")
            artifact = OpenedArtifact(kind="prepared_model", product_id="model",
                reference=dict(manifest=file_record(manifest, "required_evidence"), product_id="model"),
                metadata={"backend": "simion"}, records={}, paths={}, producer=dict(status="success"))
            source = SimpleNamespace(model=model, artifact=artifact)
            stage = dict(limits=dict(wall_clock_seconds=600, transient_run_directory_bytes=104857600,
                process_tree_working_set_bytes=2147483648, minimum_system_available_memory_bytes=1048576,
                compact_final_retained_bytes=104857600, automatic_retry_count=0),
                runtime=dict(simion_allow_asynchronous_io=False),
                artifact_retention=dict(policy_version=1, **{"class": "solver_review"}, reason="View transport fixture"))
            policy = root / "policy.json"

            def write_policy():
                policy.write_text(json.dumps(dict(schema_version=1, role="execution_stage_policy",
                    stages=dict(open_model=stage))), encoding="utf-8")

            write_policy()
            context = expert_context(workspace=root / "uncreated",
                tools=dict(python=Path(sys.executable), powershell=Path(sys.executable), simion=exe),
                policy=dict(host_state_path=root / "state.sqlite3", stage_policy_path=policy))
            sentinel = {"software_transport_fixture": True}
            # Real provider/model/seed and stage policy; source admission and
            # owner transport are separately tested, not claimed native here.
            with patch("msplatform.applications.field_admission.load_field_model", return_value=source),\
                 patch("msplatform.execution.owner.run_managed_stage", return_value=sentinel) as owner,\
                 patch("subprocess.Popen", side_effect=AssertionError("API transport must not launch a tool")):
                for value, application in ((artifact, None), (artifact.reference, "simion")):
                    with self.subTest(application=application):
                        self.assertIs(applications_api.open_model(value, application=application, context=context, artifact_store=store), sentinel)
                        call = owner.call_args.kwargs
                        ids = ("materialize_geometry", "build_model", "verify_model", "view_model")
                        self.assertEqual(call["expected_operation_ids"], ids)
                        self.assertEqual(call["operation_dependencies"],
                            {name: [ids[index-1]] for index, name in enumerate(ids) if index})
                        self.assertIs(call["action"].func, execute_simion_open_model)
                        self.assertIs(call["action"].keywords["model_reference"], artifact)
                        preparer = call["action"].keywords["prepare_view"]
                        self.assertIs(preparer.func, prepare_view)
                        self.assertIs(preparer.keywords["allow_asynchronous_io"], False)
                        verify_record("preparer", call["action"].keywords["preparer_record"])
                        verify_record("materializer", preparer.keywords["materializer_record"])
                        self.assertNotIn("source_references", call)
                        self.assertIs(call["artifact_store"], store)
                        self.assertTrue(call["use_short_execution_path"])
                        self.assertNotIn("Fly", ids)
                for runtime in ({"unexpected": True}, {"simion_allow_asynchronous_io": 1}):
                    with self.subTest(invalid_runtime=runtime):
                        stage["runtime"] = runtime
                        write_policy()
                        owner.reset_mock()
                        with self.assertRaisesRegex(ContractError, "view runtime"):
                            applications_api.open_model(artifact, application="simion", context=context, artifact_store=store)
                        owner.assert_not_called()
            self.assertFalse(context.workspace.exists())

    def test_model_view_rejects_missing_or_different_store_before_any_native_owner(self):
        from contextlib import ExitStack
        from msplatform.execution.owner import managed_native_store
        from msplatform.storage import ArtifactStore
        with tempfile.TemporaryDirectory() as directory:
            store = ArtifactStore(Path(directory) / 'store')
            other = ArtifactStore(Path(directory) / 'other')
            with patch('msplatform.execution.owner.run_managed_stage') as launch:
                with self.assertRaisesRegex(ContractError, 'ArtifactStore'):
                    applications_api.open_model({}, context=None)
                with ExitStack() as lifetime, managed_native_store(
                        store, task_key='view-admission', lifetime=lifetime, account=lambda path: None):
                    with self.assertRaisesRegex(ContractError, 'parent Store'):
                        applications_api.open_model({}, context=None, artifact_store=other)
                launch.assert_not_called()
            self.assertEqual(list((store.root / 'work').iterdir()), [])
            self.assertEqual(list((other.root / 'work').iterdir()), [])

    def test_tracing_dispatch_preserves_real_source_clock_graph_and_rejects_relaunch(self):
        from dataclasses import replace
        import hashlib
        from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model
        from msplatform.assembly.models.oa_tof.split_geometry import admit_split_geometry_facts
        from msplatform.applications.simion_tracing_execution import execute_tracing
        from msplatform.results.artifacts import OpenedArtifact
        from msplatform.io.manifest_records import file_record

        case, _, assembly, compiled = compile_example()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            epoch = root / "epoch.bin"
            epoch.write_bytes(b"\0" * 32)
            request = case['release']
            request['release_spec']['particle_count'] = 100
            request['particle_ids'] = list(range(1, 101))
            request["clock"] = dict(clock_epoch_id="software-tracing-fixture",
                                    authority_sha256=hashlib.sha256(epoch.read_bytes()).hexdigest())
            release = particle_release_api.sample_release(request)
            packet = release.to_dict()
            components = {key: compiled.components_resolved[key]
                          for key in compiled.frontend_geometry["composition_plan"]["scope"]["instance_ids"]}
            drive = copy.deepcopy(case['drive'])
            drive.pop('clock_authority')
            drive['clock'].update(packet['clock'])
            model = compile_admitted_prepared_model(compiled, components, drive=drive, physics=case['physics'],
                split_facts=admit_split_geometry_facts(assembly))
            paths = dict(compiled_model=root / "model.json", clock_authority=root / "clock.json", instrument_epoch=epoch)
            paths["compiled_model"].write_text(json.dumps(model.document), encoding="utf-8")
            paths["clock_authority"].write_text('{"software_fixture":true}', encoding="utf-8")
            manifest = root / "fixture-manifest.json"
            manifest.write_text("{}", encoding="utf-8")
            reference = dict(manifest=file_record(manifest, "required_evidence"), product_id="fields")
            fields = OpenedArtifact(kind="field_bundle", product_id="fields", reference=reference,
                metadata=dict(backend="simion", field_status="available", source_status="not_requested",
                              model_identity_sha256=model.document["model_identity_sha256"], clock=drive["clock"]),
                records={name: file_record(path, "required_evidence") for name, path in paths.items()},
                paths=paths, producer=dict(status="success"))
            limits = dict(wall_clock_seconds=600, transient_run_directory_bytes=104857600,
                process_tree_working_set_bytes=2147483648, minimum_system_available_memory_bytes=1048576,
                compact_final_retained_bytes=104857600, automatic_retry_count=0)
            stage = dict(limits=limits, runtime=dict(simion_allow_asynchronous_io=False),
                artifact_retention=dict(policy_version=1, **{"class": "solver_review"}, reason="Software dispatch fixture"))
            policy = root / "policy.json"
            policy.write_text(json.dumps(dict(schema_version=1, role="execution_stage_policy", stages=dict(trace=stage))), encoding="utf-8")
            context = expert_context(workspace=root / "uncreated",
                tools=dict(python=Path(sys.executable), powershell=Path(sys.executable), simion=Path(sys.executable)),
                policy=dict(host_state_path=root / "state.sqlite3", stage_policy_path=policy))
            propagation = dict(schema_version=1, scope="continuous_assembly", end_policy=dict(maximum_particle_age_us=200.),
                               consumed_plane_events=[], stop=None)
            observations = dict(plane_observations=[dict(schema_version=2,observation_id='detector',source_instance_id='tof',
                surface_id='detector_active_face',max_records=100)])
            numerics = dict(maximum_step_us=.001, trajectory_quality=17, rf_steps_per_period=80)
            before = copy.deepcopy((packet, propagation, observations, numerics))
            sentinel = object()
            # Real provider/model/source/clock planning; only owner/publication
            # transport is substituted. This is not a native or full-owner test.
            with managed_store_fixture(root),\
                 patch("msplatform.execution.native_source_guard.guard_native_source", side_effect=lambda *args, **kwargs: nullcontext()),\
                 patch("msplatform.execution.native_source_guard.guard_tracing_recovery", side_effect=lambda *args, **kwargs: nullcontext()),\
                 patch("msplatform.execution.owner.run_managed_stage", return_value={"manifest": {"fixture": True}}) as owner,\
                 patch("msplatform.results.artifacts.open_artifact", return_value=sentinel),\
                 patch("subprocess.Popen", side_effect=AssertionError("planning launched a process")):
                result = simion_api.trace_particles(fields, release, propagation=propagation, observations=observations, numerics=numerics, context=context)
                self.assertIs(result, sentinel)
                call = owner.call_args.kwargs
                self.assertEqual(call["expected_operation_ids"], ("build_tracing_iob", "verify_tracing_iob", "tracing_fly"))
                self.assertEqual(call["operation_dependencies"], dict(verify_tracing_iob=["build_tracing_iob"], tracing_fly=["verify_tracing_iob"]))
                self.assertIs(call["action"].func, execute_tracing)
                self.assertIs(call["action"].keywords["fields_reference"], fields)
                self.assertEqual(call["payload"]["particles"], packet)
                self.assertEqual(call["source_references"], [{"manifest_record": reference["manifest"]}])
                self.assertEqual(call["committed_new_bytes"], limits["transient_run_directory_bytes"])
                common = dict(propagation=propagation, observations=observations, numerics=numerics, context=context)
                self.assertIs(simion_api.trace_particles(fields, release, unit_size=27, **common), sentinel)
                split = owner.call_args.kwargs
                self.assertEqual(len(split["expected_operation_ids"]), 12)
                self.assertTrue(split["expected_operation_ids"][-1].endswith("unit_0004"))
                self.assertEqual(split["action"].keywords["unit_size"], 27)
                self.assertEqual(split["payload"]["particles"], packet)
                # Actual manifest/completion verification is exercised by the
                # backend original-owner fixture; this checks API graph wiring.
                recovery_manifest = root / "run_manifest.json"
                recovery_manifest.write_text("{}", encoding="utf-8")
                recovery = file_record(recovery_manifest, "required_evidence")
                with patch("msplatform.applications.tracing_recovery.inspect_tracing_recovery",
                           return_value=dict(reused_unit_keys=["unit_0001", "unit_0003"])) as inspect_recovery:
                    self.assertIs(simion_api.trace_particles(fields, release, unit_size=27, recovery_reference=recovery, **common), sentinel)
                    resumed = owner.call_args.kwargs
                    self.assertEqual(len(resumed["expected_operation_ids"]), 6)
                    self.assertTrue(all(name.endswith(("unit_0002", "unit_0004")) for name in resumed["expected_operation_ids"]))
                    self.assertEqual(resumed["source_references"][-1], {"manifest_record": recovery})
                    self.assertEqual(resumed["action"].keywords["recovery_reference"], recovery)
                    inspected_plan, inspected_record = inspect_recovery.call_args.args
                    self.assertEqual(inspected_record, recovery)
                    self.assertEqual([len(unit["expected_particle_ids"]) for unit in inspected_plan["units"]], [27, 27, 27, 19])
                    self.assertEqual(len(inspected_plan["source_provenance"]["mother_records"]), 100)
                    self.assertEqual(inspected_plan["field_manifest_identity"],
                                     {key: reference["manifest"][key] for key in ("bytes", "sha256")})
                    inspect_recovery.return_value = dict(reused_unit_keys=[f"unit_{i:04d}" for i in range(1, 5)])
                    all_reused = dict(common, context=replace(context, tools={}))
                    self.assertIs(simion_api.trace_particles(fields, release, unit_size=27, recovery_reference=recovery, **all_reused), sentinel)
                    self.assertEqual(owner.call_args.kwargs["expected_operation_ids"], ())
                    inspect_recovery.side_effect = ValueError("recovery input changed")
                    owner.reset_mock()
                    with self.assertRaisesRegex(ValueError, "recovery input changed"):
                        simion_api.trace_particles(fields, release, unit_size=27, recovery_reference=recovery, **common)
                    owner.assert_not_called()
                for invalid_size in (True, 0, -1, 1.5):
                    with self.subTest(invalid_unit_size=invalid_size), self.assertRaisesRegex(ValueError, "unit_size"):
                        simion_api.trace_particles(fields, release, unit_size=invalid_size, **common)
                for invalid_profiles in ("profile.json", {}, [None]):
                    with self.subTest(invalid_profiles=invalid_profiles), self.assertRaisesRegex(ContractError, "dispatch_profiles"):
                        simion_api.trace_particles(fields, release, dispatch_profiles=invalid_profiles, **common)
                with self.assertRaisesRegex(ContractError, "absolute predecessor manifest"):
                    simion_api.trace_particles(fields, release, recovery_reference={"path": "relative.json"}, **common)
                owner.reset_mock()
                invalid = dict(numerics, refine_convergence_v=1e-5)
                with self.assertRaisesRegex(ValueError, "must not contain"):
                    simion_api.trace_particles(fields, release, propagation=propagation, observations=observations, numerics=invalid, context=context)
                unsolved = OpenedArtifact(kind="prepared_model", product_id="model", reference=reference,
                    metadata=fields.metadata, records=fields.data_records, paths=paths, producer=fields.producer)
                with self.assertRaisesRegex(ContractError, "FieldBundle"):
                    simion_api.trace_particles(unsolved, release, propagation=propagation, observations=observations, numerics=numerics, context=context)
                owner.assert_not_called()
                empty = {'role':'retired_state_handoff','rows':[]}
                relaunch = dict(propagation, scope="state_relaunch")
                with self.assertRaisesRegex(ContractError, "original births"):
                    simion_api.trace_particles(fields, empty, propagation=relaunch, observations=observations, numerics=numerics, context=context)
                prior = OpenedArtifact(kind="trajectory_result", product_id="trajectory", reference=dict(reference, product_id="trajectory"),
                    metadata={}, records={}, paths={}, producer=dict(status="success"))
                no_tool = replace(context, tools={})
                with self.assertRaisesRegex(TypeError, 'source_reference'):
                    simion_api.trace_particles(fields, release, propagation=propagation, observations=observations, numerics=numerics,
                                     context=no_tool, source_reference=prior)
                owner.assert_not_called()
            self.assertFalse(context.workspace.exists())
            self.assertEqual((release.to_dict(), propagation, observations, numerics), before)

    def test_example_field_numerics_expand_one_geometry_grid_without_mutation(self):
        from msplatform.adapters.simion.assembly_fields import plan_fields_execution
        from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model
        from msplatform.assembly.models.oa_tof.split_geometry import admit_split_geometry_facts

        case, _, assembly, compiled = compile_example()
        before = copy.deepcopy(case)
        numerics = copy.deepcopy(case['numerics']['fields'])
        self.assertEqual(numerics, before["numerics"]["fields"])
        self.assertEqual(numerics["rf_reference_voltage_v"], 139.81792)
        self.assertEqual(numerics["downstream_convergence_v"], dict(flight_tube=1e-5, reflectron=1e-5, detector=1e-5))
        self.assertEqual(set(numerics['frontend_domains']), set(case['numerics']['geometry']['frontend_domains']))
        self.assertTrue(all(set(domain) == {'refine_convergence_v'} for domain in numerics['frontend_domains'].values()))
        selected = compiled.frontend_geometry["composition_plan"]["scope"]["instance_ids"]
        components = {name: compiled.components_resolved[name] for name in selected}
        drive = dict(groups=case['drive']["groups"], pulse=case['drive']["pulse"],
            clock=dict(clock_epoch_id="explicit-software-fixture", authority_sha256="A" * 64, phase_reference_instrument_time_us=0.))
        model = compile_admitted_prepared_model(compiled, components, drive=drive, physics=case['physics'],
            split_facts=admit_split_geometry_facts(assembly))
        with patch("subprocess.Popen", side_effect=AssertionError("example planning must not execute tools")):
            plan = plan_fields_execution(model, numerics=numerics, field_facts=admit_split_field_facts(model, rf_reference_voltage_v=(numerics).get("rf_reference_voltage_v")))
        self.assertEqual(len(plan["expected_operation_ids"]), 8)
        self.assertEqual(numerics, before["numerics"]["fields"])
        numerics["frontend_domains"]["parent"]["refine_convergence_v"]["carrier_off"] *= 2
        self.assertEqual(copy.deepcopy(case), before)
        self.assertEqual(case['numerics']['fields'], before['numerics']['fields'])
        invalid = copy.deepcopy(before)
        invalid["numerics"]["fields"]["frontend_domains"]["undeclared"] = {}
        with self.assertRaises(ValueError):
            plan_fields_execution(model, numerics=invalid['numerics']['fields'], field_facts=admit_split_field_facts(model, rf_reference_voltage_v=(invalid['numerics']['fields']).get("rf_reference_voltage_v")))

    def test_versioned_release_keeps_real_physics_and_authors_new_sparse_birth_ids(self):
        import csv
        import hashlib

        case = example_api.load_example_document("rf_split_oatof_native_small_v1")
        request = case['release']
        request["release_spec"]["particle_count"] = 100
        request["particle_ids"] = [1000003 + 17 * index for index in range(100)]
        before = copy.deepcopy(request)
        with patch("subprocess.Popen", side_effect=AssertionError("source sampling must not launch tools")):
            release = particle_release_api.sample_release(request)
        self.assertEqual(request, before)
        self.assertEqual(len(release.rows), 100)
        self.assertEqual([row["particle_id"] for row in release.rows], request["particle_ids"])
        self.assertEqual(len(release.mother["records"]), 100)
        self.assertGreater(min(row["particle_birth_time_us"] for row in release.rows), 0.)
        self.assertLess(max(row["particle_birth_time_us"] for row in release.rows), 1e6 / 1100000.)
        self.assertTrue(all(row["particle_age_us"] == 0. for row in release.rows))
        # Independent frozen physical rows: new opaque author IDs must not
        # change the historical sampler's draw order, states or birth times.
        path = Path(__file__).resolve().parents[2] / "src/msplatform/components/rf_multipole/config/sources/rf_multipole_family_mother_sample_v1_100.csv"
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),
            "0125c3ab02b2321ef26a3a913cf6ec04325fd0d48597d2cb439d0ce42411662f")
        with path.open(encoding="utf-8", newline="") as stream:
            expected = list(csv.DictReader(stream))
        actual = release.to_dict()["realization"]["generator_rows"]
        for old, new in zip(expected, actual, strict=True):
            self.assertEqual({key: float(value) for key, value in old.items()}, new)
        request["particle_ids"][0] = 99
        self.assertEqual(case['release']["release_spec"]["particle_count"], 3)
        self.assertEqual(release.rows[0]["particle_id"], before["particle_ids"][0])

    def test_prepare_model_binds_geometry_clock_and_original_owner_without_solving(self):
        from dataclasses import asdict
        from types import SimpleNamespace
        from msplatform.adapters.simion.prepared_model import require_prepared_model
        from msplatform.applications.simion_model_execution import execute_model
        case, _, _, compiled = compile_example()
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); path=root/'compiled.json'; path.write_text(json.dumps(asdict(compiled)),encoding='utf8')
            limits=dict(wall_clock_seconds=600,transient_run_directory_bytes=104857600,process_tree_working_set_bytes=2147483648,minimum_system_available_memory_bytes=1048576,compact_final_retained_bytes=104857600,automatic_retry_count=0)
            stage=dict(limits=limits,artifact_retention=dict(policy_version=1,**{'class':'solver_review'},reason='fixture'))
            policy=root/'policy.json'; policy.write_text(json.dumps(dict(schema_version=1,role='execution_stage_policy',stages=dict(prepare_model=stage))),encoding='utf8')
            context=expert_context(workspace=root/'workspace',tools=dict(python=Path(sys.executable),powershell=Path(sys.executable),simion=Path(sys.executable)),policy=dict(host_state_path=root/'state.sqlite3',stage_policy_path=policy))
            reference = dict(manifest={'fixture':True}, product_id='geometry')
            source = SimpleNamespace(reference=reference, data_path=lambda name:path, metadata=dict(
                backend='simion', geometry_materialized=True, field_status='not_solved', source_status='not_requested'))
            sentinel = object()
            with managed_store_fixture(root), patch('msplatform.execution.native_source_guard.guard_native_source',side_effect=lambda *args,**kwargs:nullcontext()), patch('msplatform.results.artifacts.open_artifact',side_effect=[source,sentinel]), patch('msplatform.execution.owner.run_managed_stage',return_value={'manifest':{'fixture':True}}) as owner:
                self.assertIs(simion_api.prepare_model(reference,drive=case['drive'],physics=case['physics'],context=context),sentinel)
            call=owner.call_args.kwargs; model=require_prepared_model(call['action'].keywords['model'])
            self.assertEqual(call['action'].func,execute_model)
            self.assertEqual(call['committed_new_bytes'],limits['transient_run_directory_bytes'])
            self.assertEqual(call['source_references'],[{'manifest_record':reference['manifest']}])
            self.assertEqual(model['drive']['clock']['authority_sha256'],case['release']['clock']['authority_sha256'])
            self.assertEqual(model['drive']['pulse'],case['drive']['pulse'])
            self.assertEqual(model['geometry']['frontend_geometry']['role'],'simion_split_oa_tof_geometry')
            self.assertFalse(context.workspace.exists())


    def test_independent_oa_prepare_model_uses_explicit_groups_clock_and_actual_domain_seed(self):
        from dataclasses import asdict
        from types import SimpleNamespace
        from tests.contracts.test_simion_prepared_model import oa_model_inputs
        from msplatform.adapters.simion.prepared_model import RF_PHYSICS
        from msplatform.adapters.simion.resources import structural_seed_path
        _, _, compiled, drive = oa_model_inputs()
        drive['clock_authority'] = {'example_resource':'instrument_clock_authority_v1.json'}
        drive['clock'] = {'phase_reference_instrument_time_us':0.}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            compiled_path = root/'compiled.json'
            compiled_path.write_text(json.dumps(asdict(compiled)), encoding='utf-8')
            stage = dict(limits=dict(wall_clock_seconds=600, transient_run_directory_bytes=104857600,
                process_tree_working_set_bytes=2147483648, minimum_system_available_memory_bytes=1048576,
                compact_final_retained_bytes=104857600, automatic_retry_count=0),
                artifact_retention=dict(policy_version=1, **{'class':'solver_review'}, reason='Explicit inert OA wiring'))
            policy = root/'stages.json'
            policy.write_text(json.dumps(dict(schema_version=1, role='execution_stage_policy', stages={'prepare_model':stage})), encoding='utf-8')
            context = expert_context(workspace=root/'study', tools=dict(python=Path(sys.executable),
                powershell=Path(sys.executable), simion=Path(sys.executable)),
                policy=dict(host_state_path=root/'state.sqlite3', stage_policy_path=policy))
            reference = {'manifest':{'fixture':True},'product_id':'geometry'}
            source = SimpleNamespace(reference=reference, data_path=lambda name:compiled_path, metadata=dict(
                backend='simion', geometry_materialized=True, field_status='not_solved', source_status='not_requested'))
            sentinel = object()
            with managed_store_fixture(root),\
                 patch('msplatform.execution.native_source_guard.guard_native_source',side_effect=lambda *args,**kwargs:nullcontext()),\
                 patch('msplatform.results.artifacts.open_artifact',side_effect=[source,sentinel]),\
                 patch('msplatform.execution.owner.run_managed_stage',return_value={'manifest':{'new':True}}) as owner,\
                 patch('subprocess.Popen',side_effect=AssertionError('no native in dispatch fixture')):
                self.assertIs(simion_api.prepare_model(reference,drive=drive,physics=RF_PHYSICS,context=context),sentinel)
            call = owner.call_args.kwargs
            document = call['action'].keywords['model'].document
            self.assertEqual(document['drive']['groups'],drive['groups'])
            self.assertEqual(document['drive']['pulse'],drive['pulse'])
            self.assertEqual(document['drive']['clock']['clock_epoch_id'],'instrument_clock_epoch_v1')
            self.assertEqual(Path(call['action'].keywords['seed_record']['path']),structural_seed_path(2))
            self.assertEqual(call['expected_operation_ids'],('materialize_geometry','build_model','verify_model'))
            self.assertEqual(call['source_references'],[{'manifest_record':reference['manifest']}])
            self.assertEqual(document['field_status'],'not_solved')
            self.assertEqual(document['source_status'],'not_requested')
            self.assertFalse(context.workspace.exists())
            for missing in ('groups','clock_authority'):
                invalid=copy.deepcopy(drive);invalid.pop(missing)
                with self.subTest(missing=missing), patch('msplatform.results.artifacts.open_artifact',return_value=source),\
                     patch('msplatform.execution.owner.run_managed_stage') as refused:
                    with self.assertRaises(ContractError):
                        simion_api.prepare_model(reference,drive=invalid,physics=RF_PHYSICS,context=context)
                    refused.assert_not_called()
            for purpose in ('field_constraints_not_collision', 'exact_local_field_geometry'):
                field_only = SimpleNamespace(reference=reference, metadata=dict(source.metadata, raw_purpose=purpose),
                    data_path=lambda name: self.fail('field-only geometry payload must not be read'))
                with self.subTest(purpose=purpose), patch('msplatform.results.artifacts.open_artifact', return_value=field_only),\
                     patch('msplatform.execution.owner.run_managed_stage') as refused:
                    with self.assertRaisesRegex(ContractError, 'field geometry cannot prepare'):
                        simion_api.prepare_model(reference, drive=drive, physics=RF_PHYSICS, context=context)
                    refused.assert_not_called()

    def test_cad_export_dispatch_is_independent_of_fields_and_optional_engine_import(self):
        from msplatform.applications.cad_execution import execute_cad_export
        case, _, assembly, _ = compile_example()
        options = {'representation': 'physical_solids', 'write_pcurves': True, 'precision_mode': 0}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            policy = root / "cad-stages.json"
            stage = dict(limits=dict(wall_clock_seconds=600, transient_run_directory_bytes=104857600,
                process_tree_working_set_bytes=2147483648, minimum_system_available_memory_bytes=1048576,
                compact_final_retained_bytes=104857600, automatic_retry_count=0),
                artifact_retention=dict(policy_version=1, **{"class": "solver_review"}, reason="CAD software fixture"))
            policy.write_text(json.dumps(dict(schema_version=1, role="execution_stage_policy", stages={"export_cad": stage})), encoding="utf-8")
            context = expert_context(workspace=root / "new study",
                tools=dict(python=Path(sys.executable), powershell=Path(sys.executable)),
                policy=dict(host_state_path=root / "state.sqlite3", stage_policy_path=policy))
            sentinel = object()
            store = object()
            with patch("msplatform.execution.owner.run_managed_stage") as unowned:
                with self.assertRaisesRegex(ContractError, "ArtifactStore"):
                    calculate(CadExportRequest(assembly, "step", options), context=context)
                unowned.assert_not_called()
            with patch("msplatform.execution.owner.run_managed_stage", return_value={"manifest": {"fixture": True}}) as owner,\
                 patch("msplatform.results.artifacts.open_artifact", return_value=sentinel) as reader,\
                 patch("subprocess.Popen", side_effect=AssertionError("hidden solver or GUI")):
                self.assertIs(calculate(CadExportRequest(assembly, "step", options), context=context, artifact_store=store), sentinel)
            call = owner.call_args.kwargs
            self.assertIs(call["artifact_store"], store)
            self.assertEqual(call["expected_operation_ids"], ("export_step",))
            self.assertEqual(call["action"].func, execute_cad_export)
            self.assertEqual(call["action"].keywords["snapshot"]["components_resolved"], assembly.components_resolved)
            self.assertEqual(call["action"].keywords["snapshot"]["components_source"], assembly.components_source)
            reader.assert_called_once_with({"manifest": {"fixture": True}, "product_id": "cad_geometry"}, expected_kind="cad_geometry")
            self.assertFalse(context.workspace.exists())
            with patch("msplatform.execution.owner.run_managed_stage", return_value={"manifest": {"fixture": True}}) as named_owner,\
                 patch("msplatform.results.artifacts.open_artifact", return_value=sentinel):
                calculate(CadExportRequest(assembly, "step", dict(options,name="RF O'Brien")),context=context,artifact_store=store)
            named = named_owner.call_args.kwargs
            self.assertEqual(named['expected_relative_paths'][0], "results/RF O'Brien.step")
            self.assertEqual(named['action'].keywords['options'], {k:v for k,v in dict(options,name="RF O'Brien").items() if k!='representation'})
            for name in ('../escape', 'CON', 'bad*', '质谱'):
                with self.subTest(name=name), patch("msplatform.execution.owner.run_managed_stage") as launch:
                    with self.assertRaises(ContractError):
                        calculate(CadExportRequest(assembly, "step", dict(options,name=name)),context=context,artifact_store=store)
                    launch.assert_not_called()
            stage["artifact_retention"] = dict(policy_version=1, **{"class": "compact"}, reason=None)
            policy.write_text(json.dumps(dict(schema_version=1, role="execution_stage_policy", stages={"export_cad": stage})), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "cannot retain"), patch("msplatform.execution.owner.run_managed_stage") as launch:
                calculate(CadExportRequest(assembly, "step", options), context=context, artifact_store=store)
            launch.assert_not_called()

    def test_field_action_binds_real_model_graph_budget_and_explicit_reuse(self):
        from types import SimpleNamespace
        from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model
        from msplatform.assembly.models.oa_tof.split_geometry import admit_split_geometry_facts
        from msplatform.applications.assembly_fields import execute_fields
        from msplatform.io.manifest_records import file_record, verify_record

        case, _, assembly, compiled = compile_example()
        selected = compiled.frontend_geometry["composition_plan"]["scope"]["instance_ids"]
        components = {name: compiled.components_resolved[name] for name in selected}
        drive = copy.deepcopy(case['drive'])
        drive.pop('clock_authority')
        drive['clock'].update(clock_epoch_id="explicit-software-fixture", authority_sha256="A" * 64)
        model = compile_admitted_prepared_model(compiled, components, drive=drive, physics=case['physics'],
            split_facts=admit_split_geometry_facts(assembly))
        numerics = copy.deepcopy(case['numerics']['fields'])
        original = copy.deepcopy(numerics)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "fixture-manifest.json"
            manifest.write_text("{}", encoding="utf-8")
            reference = dict(manifest=file_record(manifest, "required_evidence"), product_id="model")
            source = SimpleNamespace(model=model, artifact=SimpleNamespace(reference=reference))
            limits = dict(wall_clock_seconds=600, transient_run_directory_bytes=104857600,
                process_tree_working_set_bytes=2147483648, minimum_system_available_memory_bytes=1048576,
                compact_final_retained_bytes=104857600, automatic_retry_count=0, reserved_run_payload_bytes=1048576)
            stage = dict(limits=limits, runtime=dict(simion_allow_asynchronous_io=False),
                artifact_retention=dict(policy_version=1, **{"class": "solver_review"}, reason="Software dispatch fixture"))
            policy = root / "policy.json"
            policy.write_text(json.dumps(dict(schema_version=1, role="execution_stage_policy",
                stages=dict(solve_fields=stage))), encoding="utf-8")
            context = expert_context(workspace=root / "uncreated",
                tools=dict(python=Path(sys.executable), powershell=Path(sys.executable), simion=Path(sys.executable)),
                policy=dict(host_state_path=root / "state.sqlite3", stage_policy_path=policy))
            sentinel = object()
            # Only publication/transport are substituted. Planning uses the real
            # public example/model; this is not a field or native acceptance.
            with managed_store_fixture(root),\
                 patch("msplatform.execution.native_source_guard.guard_native_source", side_effect=lambda *args, **kwargs: nullcontext()),\
                 patch("msplatform.applications.field_admission.load_field_model", return_value=source),\
                 patch("msplatform.execution.owner.run_managed_stage", return_value={"manifest": {"fixture": True}}) as owner,\
                 patch("msplatform.results.artifacts.open_artifact", return_value=sentinel) as reader,\
                 patch("subprocess.Popen", side_effect=AssertionError("field planning must not execute tools")):
                self.assertIs(simion_api.solve_fields(reference, numerics=numerics, context=context), sentinel)
                call = owner.call_args.kwargs
                self.assertEqual(call["expected_operation_ids"], ("materialize_geometry", "frontend_parent_carrier_off",
                    "frontend_parent_rf_reference", "frontend_parent_pulse_delta", "downstream_fields",
                    "materialize_field_responses", "build_fields", "verify_fields"))
                self.assertEqual(call["operation_dependencies"]["verify_fields"], ["build_fields"])
                self.assertEqual(call["action"].func, execute_fields)
                self.assertEqual(call["action"].keywords["limits"], limits)
                self.assertEqual(call["committed_new_bytes"], limits["transient_run_directory_bytes"])
                self.assertEqual(call["source_references"], [{"manifest_record": reference["manifest"]}])
                self.assertEqual(call["payload"]["numerics"], numerics)
                self.assertIsNone(call["payload"]["reuse_fields"])
                self.assertIs(call["action"].keywords["allow_asynchronous_io"], False)
                verify_record("policy", call["commitment_inputs"][0])
                verify_record("payload materializer", call["action"].keywords["materializer_record"])
                reader.assert_called_once_with({"manifest": {"fixture": True}, "product_id": "fields"},
                                               expected_kind="field_bundle")
                reuse = dict(manifest=reference["manifest"], product_id="prior-fields")
                reader.side_effect = [SimpleNamespace(reference=reuse, metadata={"backend": "simion", "field_status": "available", "source_status": "not_requested"}), sentinel]
                self.assertIs(simion_api.solve_fields(reference, numerics=numerics, context=context, reuse_fields=reuse), sentinel)
                call = owner.call_args.kwargs
                self.assertEqual(call["action"].keywords["reuse_fields_reference"], reuse)
                self.assertEqual(call["source_references"], [{"manifest_record": reference["manifest"]},
                    {"manifest_record": reuse["manifest"]}])
            self.assertFalse(context.workspace.exists())
        self.assertEqual(numerics, original)

    def test_field_policy_requires_explicit_reserve_before_any_execution(self):
        from msplatform.execution.stage_policy import read_stage_policy

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "stages.json"
            limits = dict(wall_clock_seconds=600, transient_run_directory_bytes=104857600,
                process_tree_working_set_bytes=2147483648, minimum_system_available_memory_bytes=1048576,
                compact_final_retained_bytes=104857600, automatic_retry_count=0)
            stage = dict(limits=limits, artifact_retention=dict(policy_version=1,
                **{"class": "solver_review"}, reason="Explicit software fixture only"))
            context = expert_context(workspace=root / "uncreated",
                tools=dict(python=Path(sys.executable), powershell=Path(sys.executable)),
                policy=dict(host_state_path=root / "state.sqlite3", stage_policy_path=path))

            def write(action, value):
                selected = copy.deepcopy(stage)
                selected["limits"] = value
                path.write_text(json.dumps(dict(schema_version=1, role="execution_stage_policy",
                    stages={action: selected})), encoding="utf-8")

            with patch("subprocess.Popen", side_effect=AssertionError("policy validation must not execute tools")):
                for reserve in (0, 1048576, limits["transient_run_directory_bytes"]):
                    with self.subTest(valid_reserve=reserve):
                        expected = dict(limits, reserved_run_payload_bytes=reserve)
                        write("solve_fields", expected)
                        actual, _ = read_stage_policy(context, "solve_fields")
                        self.assertEqual(actual["limits"], expected)
                for reserve in (None, True, -1, 1.5, limits["transient_run_directory_bytes"] + 1):
                    with self.subTest(invalid_reserve=reserve):
                        invalid = dict(limits)
                        if reserve is not None:
                            invalid["reserved_run_payload_bytes"] = reserve
                        write("solve_fields", invalid)
                        with self.assertRaises(ValueError):
                            read_stage_policy(context, "solve_fields")
                write("build_geometry", dict(limits, reserved_run_payload_bytes=0))
                with self.assertRaises(ValueError):
                    read_stage_policy(context, "build_geometry")
            self.assertFalse(context.workspace.exists())

    def test_geometry_action_dispatches_the_bound_plan_budget_and_owner_only(self):
        from msplatform.adapters.simion.geometry_execution import execute_geometry
        _, _, _, compiled = compile_example()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            limits = dict(wall_clock_seconds=600, transient_run_directory_bytes=104857600,
                process_tree_working_set_bytes=2147483648, minimum_system_available_memory_bytes=1048576,
                compact_final_retained_bytes=104857600, automatic_retry_count=0)
            stage = dict(limits=limits, artifact_retention=dict(policy_version=1, **{"class":"solver_review"}, reason="fixture"))
            policy = root/'policy.json'; policy.write_text(json.dumps(dict(schema_version=1,role='execution_stage_policy', stages=dict(build_geometry=stage))),encoding='utf8')
            context = expert_context(workspace=root/'workspace', tools=dict(python=Path(sys.executable),powershell=Path(sys.executable),simion=Path(sys.executable)),
                policy=dict(host_state_path=root/'state.sqlite3',stage_policy_path=policy))
            sentinel=object()
            store=object()
            with patch('msplatform.execution.owner.run_managed_stage',return_value={'manifest':{'fixture':True}}) as owner, patch('msplatform.results.artifacts.open_artifact',return_value=sentinel):
                self.assertIs(simion_api.build_geometry(compiled,context=context,artifact_store=store),sentinel)
            call=owner.call_args.kwargs
            self.assertIs(call['artifact_store'],store)
            self.assertEqual(call['committed_new_bytes'], limits['transient_run_directory_bytes'])
            self.assertEqual(call['action'].func,execute_geometry)
            self.assertEqual(call['payload']['stage_policy'],stage)
            self.assertEqual(call['expected_operation_ids'][-2:],('build_geometry','verify_geometry'))
            self.assertFalse(context.workspace.exists())


    def test_public_birth_authoring_keeps_sparse_source_and_full_mother_without_side_effects(self):
        from tests.particle_release.test_mt19937_disk_cone_rf_phase import _spec
        request = dict(schema_version=1, role="canonical_birth_source_request", release_spec=_spec(3),
            clock=dict(clock_epoch_id="software_oracle",authority_sha256="a"*64),instrument_origin_us=12.5,
            species_id="test_ion",source_component_id="multipole",particle_ids=[11,101,1009],
            relative_weights={"11":.5,"101":2.,"1009":3.})
        before = copy.deepcopy(request)
        with patch("subprocess.Popen",side_effect=AssertionError("native source action")),\
             patch.object(Path,"mkdir",side_effect=AssertionError("source workspace")),\
             patch.object(Path,"write_text",side_effect=AssertionError("source file")):
            source = particle_release_api.sample_release(request)
        self.assertEqual(request,before)
        self.assertEqual([row["particle_id"] for row in source.rows],[11,101,1009])
        self.assertEqual([row["particle_weight"] for row in source.rows],[.5,2.,3.])
        self.assertEqual(list(source.mother["records"]),[11,101,1009])
        self.assertEqual(source.clock.clock_epoch_id,"software_oracle")
        self.assertEqual(source.to_dict()["realization"]["spec"]["mother_particle_count"],5000)
        source.rows[0].clear()
        source.mother["records"].clear()
        source.to_dict().clear()
        request.clear()
        self.assertEqual(len(source.rows),3)
        self.assertEqual(len(source.mother["records"]),3)
        invalid = copy.deepcopy(before)
        invalid["relative_weights"][11] = 1.
        with self.assertRaisesRegex(ContractError,"weight keys"):
            particle_release_api.sample_release(invalid)
        invalid = copy.deepcopy(before)
        invalid["schema_version"] = True
        with self.assertRaisesRegex(ContractError,"version-1"):
            particle_release_api.sample_release(invalid)

    def test_real_example_full_geometry_without_source_or_side_effects(self):
        from msplatform.assembly.resolve_assembly import validate_composition_plan_contract

        with patch("subprocess.Popen", side_effect=AssertionError("native launch")),\
             patch.object(Path, "mkdir", side_effect=AssertionError("workspace creation")),\
             patch.object(Path, "write_text", side_effect=AssertionError("file write")):
            case, components, assembly, compiled = compile_example()
        self.assertNotIn("source", copy.deepcopy(case))
        altered = copy.deepcopy(case)
        altered["release"] = {"deliberately_invalid_for_sampling": True}
        independent = altered
        parts = {name: component_api.resolve_component(request) for name, request in independent['component_requests'].items()}
        self.assertEqual(compile_current(assembly_api.assemble(independent['composition'], parts),
                         independent['numerics']['geometry']), compiled)
        self.assertEqual(set(components), {"multipole", "oa", "tof"})
        self.assertEqual(len(components["tof"].assembly_interface["component_electrodes"]), 18)
        validate_composition_plan_contract(assembly.composition_plan)
        self.assertEqual(assembly.composition_plan["schema_version"], 9)
        self.assertTrue(all(compiled.frontend_gems.values()))
        self.assertEqual(len(compiled.downstream_specs), 3)
        self.assertEqual(set(compiled.provider_content_identities), set(components))
        self.assertEqual(compiled.components_resolved, assembly.components_resolved)

    def test_expanded_inputs_are_independent_and_geometry_parameters_are_effective(self):
        case, components, assembly, original = compile_example()
        before = copy.deepcopy((copy.deepcopy(case), components, assembly))
        requests = copy.deepcopy(case['component_requests'])
        requests["multipole"]["design"]["geometry_mm"]["rod_radius_ratio"] = .55
        changed = {name: component_api.resolve_component(request) for name, request in requests.items()}
        result = compile_current(assembly_api.assemble(case['composition'], changed), case['numerics']['geometry'])
        self.assertEqual(changed["multipole"].assembly_interface, components["multipole"].assembly_interface)
        self.assertEqual(assembly_api.assemble(case['composition'], changed).composition_plan, assembly.composition_plan)
        self.assertNotEqual(result.frontend_gems, original.frontend_gems)
        self.assertNotEqual(result.provider_content_identities["multipole"],
                            original.provider_content_identities["multipole"])
        self.assertEqual((copy.deepcopy(case), components, assembly), before)

    def test_public_views_and_constructor_inputs_cannot_mutate_existing_objects(self):
        case, components, assembly, compiled = compile_example()
        before = copy.deepcopy((case, components, assembly))
        another = example_api.load_example_document("rf_split_oatof_native_small_v1")
        another["component_requests"].clear()
        components["multipole"].resolved_design["geometry_mm"].clear()
        components["multipole"].assembly_interface["ports"].clear()
        assembly.composition_plan["components"].clear()
        assembly.components_resolved["tof"].clear()
        assembly.components_source["tof"].clear()
        assembly.components.clear()
        self.assertEqual((case, components, assembly), before)
        rebuilt = compile_current(assembly, case['numerics']['geometry'])
        self.assertEqual(rebuilt, compiled)
        design = components["multipole"].resolved_design
        interface = components["multipole"].assembly_interface
        snapshot = component_api.ResolvedComponent("rf_multipole", design, interface,
                                         source_design=components["multipole"].source_design)
        design.clear()
        interface.clear()
        self.assertEqual(snapshot, components["multipole"])

    def test_mismatched_design_interface_and_parent_layout_are_rejected(self):
        from msplatform.components.catalog import _from_provider

        case, components, assembly, _ = compile_example()
        for name, component in components.items():
            interface = component.assembly_interface
            interface["local_frame_id"] += ".tampered"
            with self.subTest(instance=name), self.assertRaisesRegex(ContractError, "interface differs"):
                _from_provider(component.provider_id, component.resolved_design, interface,
                               source_design=component.source_design)
            direct = component_api.ResolvedComponent(component.provider_id, component.resolved_design, interface,
                                                      source_design=component.source_design)
            with self.subTest(instance=name, boundary="public_assembly"),\
                    self.assertRaisesRegex(ContractError, "interface differs"):
                assembly_api.assemble(case['composition'], {**components, name: direct})
        stale = components["multipole"].resolved_design
        stale["geometry_mm"]["rod_array"]["rods"][0]["radius_mm"] += .01
        with self.assertRaisesRegex(ContractError, "hash is stale"):
            _from_provider("rf_multipole", stale, components["multipole"].assembly_interface,
                           source_design=components["multipole"].source_design)
        for version in (99, True):
            invalid = components["tof"].resolved_design
            invalid["schema_version"] = version
            with self.subTest(version=version), self.assertRaisesRegex(ContractError, "design or interface differs"):
                _from_provider("single_reflection_tof", invalid, components["tof"].assembly_interface,
                               source_design=components["tof"].source_design)
        with self.assertRaisesRegex(ContractError, "provider design, interface and source must be mappings"):
            _from_provider("single_reflection_tof", components["tof"].resolved_design,
                           components["tof"].assembly_interface, source_design=None)
        stale_tof = components["tof"].resolved_design
        stale_tof["geometry_mm"]["detector_radius"] += 1
        with self.assertRaisesRegex(ContractError, "design or interface differs from its source"):
            _from_provider("single_reflection_tof", stale_tof,
                           components["tof"].assembly_interface,
                           source_design=components["tof"].source_design)
        plan = assembly.composition_plan
        plan["scope"]["instance_ids"].reverse()
        with self.assertRaisesRegex(ContractError, "layout differs"):
            assembly_api.Assembly(plan, components)

    def test_unknown_provider_example_and_nonassembly_input_fail_explicitly(self):
        with self.assertRaisesRegex(ValueError, "unknown example"):
            example_api.load_example_document("latest")
        with self.assertRaisesRegex(ContractError, "unsupported component provider"):
            component_api.resolve_component({"provider_id": "unknown", "design": {}})
        with self.assertRaisesRegex(ContractError, "explicitly assembled design"):
            from msplatform.applications.capability_planning import compile_admitted_simion_geometry
            compile_admitted_simion_geometry(None, numerics={})

    def test_mating_independent_rotated_nonzero_gap_oracle(self):
        upstream = dict(frame_id="world", center_mm=[0., 0., 10.], outward_normal=[0., 0., 1.],
                        cross_section=dict(shape="circle", radius_mm=2.))
        downstream = dict(frame_id="local", center_mm=[1., 2., 3.], outward_normal=[0., 0., -1.],
                          cross_section=dict(shape="circle", radius_mm=2.))
        before = copy.deepcopy((upstream, downstream))
        pose = assembly_api.mate_ports(upstream, downstream, rotation=[[0.,-1.,0.],[1.,0.,0.],[0.,0.,1.]], gap_mm=.5)
        self.assertEqual(pose.translation_mm, (2., -1., 7.5))
        self.assertEqual((pose.from_frame_id, pose.to_frame_id), ("local", "world"))
        self.assertEqual((upstream, downstream), before)
        for gap in (-.1, float("nan"), True):
            with self.subTest(gap=gap), self.assertRaises(ValueError):
                assembly_api.mate_ports(upstream, downstream, rotation=[[1.,0.,0.],[0.,1.,0.],[0.,0.,1.]], gap_mm=gap)
        downstream["outward_normal"] = [0.,0.,1.]
        with self.assertRaisesRegex(ValueError, "normals must oppose"):
            assembly_api.mate_ports(upstream, downstream, rotation=[[1.,0.,0.],[0.,1.,0.],[0.,0.,1.]], gap_mm=0.)

    def test_rectangular_mating_checks_named_in_plane_axes(self):
        section = dict(shape="rectangle", width_mm=3., height_mm=2., width_axis=[1.,0.,0.], height_axis=[0.,1.,0.])
        up = dict(frame_id="world", center_mm=[0.,0.,0.], outward_normal=[0.,0.,1.], cross_section=section)
        down = dict(frame_id="local", center_mm=[0.,0.,0.], outward_normal=[0.,0.,-1.], cross_section=copy.deepcopy(section))
        assembly_api.mate_ports(up, down, rotation=[[1.,0.,0.],[0.,1.,0.],[0.,0.,1.]], gap_mm=0.)
        with self.assertRaisesRegex(ValueError, "width_axis"):
            assembly_api.mate_ports(up, down, rotation=[[0.,-1.,0.],[1.,0.,0.],[0.,0.,1.]], gap_mm=0.)

    def test_execution_configuration_does_not_create_or_probe_workspace(self):
        from msplatform.execution.stage_policy import read_stage_policy
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            path, document, original = deployment_fixture(base)
            workspace = base / "new study \u4e2d\u6587"
            overrides = dict(export_cad=dict(limits=dict(wall_clock_seconds=900)))
            with patch("subprocess.Popen", side_effect=AssertionError("process probe")),\
                 patch.object(Path, "mkdir", side_effect=AssertionError("directory creation")):
                context = execution_api.load_environment(path, workspace=workspace,
                    profile="standard", overrides=overrides)
                stage, authority = read_stage_policy(context, "export_cad")
                other = execution_api.load_environment(path, workspace=base / "other study", profile="standard")
                document["policy"].update(policy_path="host-policy.json", execution_root="shared-aliases")
                path.write_text(json.dumps(document), encoding="utf-8")
                explicit = execution_api.load_environment(path, workspace=workspace, profile="standard")
            self.assertEqual(stage["limits"]["wall_clock_seconds"], 900)
            self.assertEqual(original["limits"]["wall_clock_seconds"], 600)
            self.assertEqual(context.host_state_path, base / "shared.sqlite3")
            self.assertEqual(other.host_state_path, context.host_state_path)
            self.assertNotEqual(other.workspace, context.workspace)
            self.assertEqual(explicit.host_state_path, context.host_state_path)
            self.assertEqual(explicit.policy_path, base / "host-policy.json")
            self.assertEqual(explicit.execution_root, base / "shared-aliases")
            self.assertEqual(context.python_executable, base / "python.exe")
            self.assertEqual(context.stage_policy_path, base / "stages.json")
            self.assertEqual(Path(authority["path"]), base / "stages.json")
            self.assertEqual(context.policy_path.name, "host_resource_policy.json")
            self.assertEqual(context.execution_root, workspace / "artifacts/platform/execution_aliases")
            overrides["export_cad"]["limits"]["wall_clock_seconds"] = 1
            snapshot = context.environment
            snapshot["overrides"]["export_cad"]["limits"]["wall_clock_seconds"] = 2
            self.assertEqual(context.environment["overrides"]["export_cad"]["limits"]["wall_clock_seconds"], 900)
            self.assertEqual(context.environment["source"]["path"], str(path))
            self.assertFalse(workspace.exists())
            self.assertEqual(json.loads(path.read_text()), document)

    def test_saved_environment_rejects_science_unknown_profiles_and_malformed_overrides(self):
        from msplatform.execution.stage_policy import read_stage_policy
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            path, document, _ = deployment_fixture(base)
            with self.assertRaisesRegex(ContractError, "named"):
                execution_api.load_environment(path, workspace=base / "study", profile="missing")
            for invalid in (False, [], 0, {"tools": {"python": {}}}, {"export_cad": {"numerics": {}}}):
                with self.subTest(overrides=invalid), self.assertRaises(ValueError):
                    execution_api.load_environment(path, workspace=base / "study", profile="standard", overrides=invalid)
            for invalid in ({"export_cad": {"limits": {"mesh_mm": 1}}},
                            {"export_cad": {"limits": {"automatic_retry_count": 1}}},
                            {"unknown": {"limits": {"wall_clock_seconds": 1}}}):
                context = execution_api.load_environment(path, workspace=base / "study", profile="standard", overrides=invalid)
                with self.subTest(overrides=invalid), self.assertRaises(ValueError):
                    read_stage_policy(context, "export_cad")
            with self.assertRaisesRegex(ContractError, "absolute"):
                execution_api.load_environment(document, workspace=base / "study", profile="standard")
            document["tools"] = {key: str(base / value) for key, value in document["tools"].items()}
            document["policy"]["host_state_path"] = str(base / "shared.sqlite3")
            document["profiles"]["standard"]["stage_policy_path"] = str(base / "stages.json")
            context = execution_api.load_environment(document, workspace=base / "other", profile="standard")
            document["tools"]["python"] = str(base / "changed.exe")
            self.assertEqual(context.python_executable, base / "python.exe")
            self.assertIsNone(context.environment["source"])
            self.assertEqual(read_stage_policy(context, "export_cad")[0]["limits"]["wall_clock_seconds"], 700)

    def test_saved_environment_real_owner_freezes_profile_effective_policy_and_authorities(self):
        from types import SimpleNamespace
        from msplatform.execution import owner
        from msplatform.execution.stage_policy import read_stage_policy
        from msplatform.io.manifest_records import file_record
        from msplatform.execution.capacity_policy import load_capacity_policy as _capacity_policy
        from msplatform.storage import ArtifactStore
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            path, document, _ = deployment_fixture(base)
            import shutil
            document["tools"] = dict(python=sys.executable, powershell=shutil.which("pwsh"))
            path.write_text(json.dumps(document), encoding="utf-8")
            context = execution_api.load_environment(path, workspace=base / "study", profile="standard",
                overrides=dict(export_cad=dict(limits=dict(wall_clock_seconds=900))))
            stage, authority = read_stage_policy(context, "export_cad")
            policy = dict(_capacity_policy(), target_gib=1, minimum_free_gib=0)
            with patch("msplatform.execution.capacity_policy.load_capacity_policy", return_value=policy):
                result = owner.run_managed_stage(context,
                    artifact_store=ArtifactStore(base / "store"),
                    descriptor=dict(project="instrument_assembly", mode="geometry", software=[]),
                    run_id="20261109_120000__build__python__deployment", payload=dict(stage_policy=stage),
                    committed_new_bytes=1048576, commitment_inputs=[authority],
                    retention=dict(policy_version=1, **{"class": "compact"}, reason=None),
                    expected_operation_ids=[], operation_dependencies={}, action=deployment_action,
                    action_record=file_record(Path(__file__), "required_evidence"),
                    completion_api=lambda: SimpleNamespace(recoverable_batch_logs=lambda root: set()))
            self.assertEqual(result["status"], "success")
            run = Path(result["run_directory"])
            request = json.loads((run / "inputs/execution_request.json").read_text())
            config = json.loads((run / "run_config.json").read_text())
            self.assertEqual(request["payload"]["execution_environment"], context.environment)
            self.assertEqual(config["parameters"], request["payload"])
            self.assertEqual(request["payload"]["stage_policy"]["limits"]["wall_clock_seconds"], 900)
            self.assertEqual([row["path"] for row in request["capacity"]["commitment_inputs"]],
                [str(base / "stages.json"), str(path)])
            manifest = json.loads(Path(result["manifest"]["path"]).read_text())
            self.assertEqual(manifest["inputs"]["owner_authority_2"], context.environment["source"])
            self.assertFalse(context.host_state_path.exists())

    def test_saved_environment_source_changes_fail_before_owner_creates_workspace(self):
        from msplatform.execution.owner import run_managed_stage
        from msplatform.storage import ArtifactStore
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            path, _, stage = deployment_fixture(base)
            context = execution_api.load_environment(path, workspace=base / "study", profile="standard")
            path.write_text("{}", encoding="utf-8")
            from msplatform.io.manifest_records import file_record
            record = file_record(base / "stages.json", "required_evidence")
            with self.assertRaisesRegex(AssertionError, "manifest owner authority 2 byte count changed"):
                run_managed_stage(context, artifact_store=ArtifactStore(base / "store"),
                    descriptor=dict(project="fixture", mode="test", software=[]),
                    run_id="20261109_120001__build__python__changed-deployment",
                    payload={}, committed_new_bytes=1, commitment_inputs=[record], retention=stage["artifact_retention"],
                    expected_operation_ids=(), operation_dependencies={}, action=deployment_action,
                    action_record=file_record(Path(__file__), "required_evidence"))
            self.assertFalse(context.workspace.exists())


if __name__ == "__main__":
    unittest.main()
