from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest
import unittest.mock

from msplatform.io.file_identity import file_sha256
from msplatform.contracts.machine_contracts import ContractError
from msplatform.applications.mr_batch_continuation import build_continuation_plan
from msplatform.results.mr_batch_continuation import REQUIRED_INPUT_ROLES, continuation_protection_projection
from msplatform.execution.retention import file_record


class MrtofBatchContinuationTests(unittest.TestCase):
    def test_protection_projection_covers_multigeneration_and_rejects_unbound_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            runs = root / "assets/native_stage/00"
            original, second, third = (runs / name / "runs" / name for name in ("first", "middle", "last"))
            for path in (original, second, third):
                path.mkdir(parents=True)
            log = original / "joint_flight_batch_001.log"
            exit_fact = original / "owner_exit.json"
            log.write_text("sealed native output")
            exit_fact.write_text('{"role":"simion_batch_owner_exit"}')

            def seal(run, inputs, outputs, mode="oa_mr"):
                identity = dict(run_id=run.name, project="instrument_assembly", mode=mode)
                config = run / "run_config.json"
                config.write_text(json.dumps(dict(identity, inputs={key: str(path) for key, path in inputs.items()})))
                (run / "run_manifest.json").write_text(json.dumps(dict(identity, role="simulation_run_manifest",
                    status="failed", run_config=file_record(config),
                    inputs={key: file_record(path) for key, path in inputs.items()},
                    outputs=[file_record(path) for path in outputs])))

            def projection():
                return continuation_protection_projection(third, store_root=root,
                    owner_manifest=lambda path: json.loads(path.read_bytes()))

            second_inputs = {"reused_batch_001_log": log, "reused_batch_001_owner_exit": exit_fact,
                             "continuation_parent_manifest": original / "run_manifest.json"}
            third_inputs = dict(second_inputs, continuation_parent_manifest=second / "run_manifest.json")
            seal(original, {}, [log, exit_fact])
            seal(second, second_inputs, [])
            seal(third, third_inputs, [])
            report = projection()
            self.assertCountEqual(report["run_directories"], [str(original), str(second), str(third)])
            self.assertIn(str(log), report["files"])
            self.assertIn(str(exit_fact), report["files"])
            self.assertEqual(len(report["manifests"]), 3)
            seal(original, {}, [log, exit_fact], mode="prepared_joint")
            seal(second, second_inputs, [])
            seal(third, third_inputs, [])
            with self.assertRaisesRegex(ContractError, "terminal owner run"):
                projection()
            seal(original, {}, [exit_fact])
            seal(second, second_inputs, [])
            seal(third, third_inputs, [])
            with self.assertRaisesRegex(ContractError, "not bound by its source"):
                projection()

    def test_current_preparation_cli_is_rejected_without_creating_a_plan(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "output"
            source = Path(__file__).resolve().parents[4] / "src"
            for option, value in (("--current-preparation", Path(directory) / "prepared.json"),
                                  ("--output-dir", output)):
                with self.subTest(option=option):
                    cli = subprocess.run([sys.executable, "-m", "msplatform.applications.mr_batch_continuation",
                        "--predecessor-run-dir", directory, "--current-run-config", str(Path(directory) / "current.json"),
                        option, str(value)], cwd=directory, env={**os.environ, "PYTHONPATH": str(source)},
                        capture_output=True, text=True, timeout=30)
                    self.assertNotEqual(cli.returncode, 0)
                    self.assertIn("unrecognized arguments: " + option, cli.stderr)
                    self.assertFalse(output.exists())

    def test_current_planner_reuses_stopped_registered_store_and_rejects_unregistered_copy(self):
        from contextlib import ExitStack, contextmanager, redirect_stdout
        from io import StringIO
        import shutil

        from msplatform.applications import mr_batch_continuation, oa_mr
        from msplatform.execution import native_source_guard, owner, processes
        from msplatform.execution.completion import no_particle_batch_completion_api
        from msplatform.execution.native_artifact_controls import protect_native_source_claims
        from msplatform.execution.stage_sources import declare_stage_payload
        from msplatform.io.mr_batch_events import FORMAT, ID_SPACE, write_batch_events
        from tests.contracts.test_native_stage_writer_attribution import NativeStageWriterAttributionTests

        fixture = NativeStageWriterAttributionTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        root, store = fixture.root, fixture.store
        run_id = "20261207_180000__test__python__oa-mr-replay"
        sources = {}

        def action(session):
            parent, current = self._fixture(root, static_mode="native_static_pa", parent=session.artifact_run_dir)
            receipt = parent / "results/batches/batch_001/owner_exit.json"
            event_path = receipt.with_name("events.parquet")
            events = write_batch_events(event_path, [dict(kind="terminal", ion=1, t_us=1, splat=1,
                turns=0, central_crossings=0, x_mm=0, y_mm=0, z_mm=0, vx_mm_us=0, vy_mm_us=0, vz_mm_us=0)],
                offset=0, count=1)
            terminal = json.loads(receipt.read_bytes())
            terminal["scientific_event_output"] = dict(format=FORMAT, id_space=ID_SPACE,
                events_path=str(event_path), events_record=events)
            receipt.write_text(json.dumps(terminal), encoding="utf-8")
            updated = json.loads(current.read_bytes())
            updated["paths"] = {"artifact_root": str(store.root)}
            current.write_text(json.dumps(updated), encoding="utf-8")
            outputs = declare_stage_payload(session, declare_path_inputs=True)
            sources.update(parent=parent, current=current)
            return dict(fixture._result(), status="failed", output_paths=outputs,
                        summary={"run_id": run_id, "status": "failed", "reason": "inert stopped batch"})

        @contextmanager
        def portable_identity(path, *, expected_bytes=None, expected_sha256=None):
            before = file_record(path)
            if expected_bytes is not None:
                self.assertEqual((before["bytes"], before["sha256"]), (expected_bytes, expected_sha256.upper()))
            yield
            self.assertEqual(file_record(path), before)

        with ExitStack() as held:
            held.enter_context(unittest.mock.patch.dict(os.environ, {"MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN": ""}))
            held.enter_context(unittest.mock.patch.object(owner, "path_capacity",
                return_value={"legacy_windows_compatible": True}))
            if os.name != "nt":
                held.enter_context(unittest.mock.patch.object(native_source_guard, "guarded_file_identity", portable_identity))
                held.enter_context(unittest.mock.patch.object(mr_batch_continuation, "guarded_file_identity", portable_identity))
            with owner.standalone_native_store(store, task_key="replay", budget=2**20):
                result = owner.run_managed_stage(fixture.context, artifact_store=store,
                    descriptor=dict(project="instrument_assembly", mode="oa_mr", software=[]),
                    run_id=run_id, payload={}, committed_new_bytes=2**17,
                    commitment_inputs=[file_record(fixture.capacity, "required_evidence")],
                    retention={"policy_version": 1, "class": "compact", "reason": None},
                    expected_operation_ids=(), operation_dependencies={}, action=action,
                    action_record=file_record(Path(__file__), "required_evidence"),
                    completion_api=no_particle_batch_completion_api)
            self.assertEqual(result["status"], "failed")
            parent, current = sources["parent"], sources["current"]
            self.assertEqual(store.native_run_status(run_id)["state"], "failed")
            manifest = Path(result["manifest"]["path"])
            before = manifest.read_bytes()
            with ExitStack() as admitted:
                oa_mr._guard_continuation(admitted, parent, artifact_store=store)
            unregistered = root / "projects/instrument_assembly/runs" / run_id
            shutil.copytree(parent, unregistered)
            current_id = run_id + "-current"
            with store.inplace_asset("native_stage", "local-continuation-writer", run_id=current_id) as (_, asset, _, _):
                current_path = asset / "runs" / current_id / "run_config.json"
                current_path.parent.mkdir(parents=True)
                current_data = dict(json.loads(current.read_bytes()), project="instrument_assembly",
                                    mode="oa_mr", run_id=current_id)
                current_path.write_text(json.dumps(current_data), encoding="utf-8")
                output = current_path.parent / "inputs/mrtof_batch_continuation"

                def launch(predecessor, configuration=current_path):
                    return mr_batch_continuation.main(["--predecessor-run-dir", str(predecessor),
                                                       "--current-run-config", str(configuration)])

                with self.assertRaisesRegex(ValueError, "selected Store"):
                    launch(unregistered)
                ready_config = parent / "run_config.json"
                with self.assertRaisesRegex(ContractError, "registered writing stage"):
                    launch(parent, ready_config)
                self.assertFalse(output.exists())
                with redirect_stdout(StringIO()) as stdout:
                    self.assertEqual(launch(parent), 0)
                self.assertIn("COMPLETED=1 REPLAY=2", stdout.getvalue())
                plan = json.loads((output / "simion_whole_unit_replay_plan.json").read_bytes())
                self.assertEqual([batch["action"] for batch in plan["batches"]], ["reuse", "replay"])
            self.assertEqual(manifest.read_bytes(), before)

            # A ready ancestor may be collected; its exact Store identity must be retained.
            ready_id = run_id + "-ready"
            dependency = store.new_work()
            (dependency / "input.txt").write_text("inert transport", encoding="utf-8")
            source_id = store.put_asset("fixture", "continuation-ready-claim", dependency)

            def ready_action(session):
                session.run_process("proof", executable=fixture.context.python_executable,
                                    arguments=["-c", "pass"], role="GATE", stage="software_tests", limits=None)
                return fixture._result()

            with (unittest.mock.patch.object(processes, "_invoke_native_artifact_owner", side_effect=fixture._bridge),
                  owner.standalone_native_store(store, task_key="replay-ready", budget=2**20),
                  store.claim_token(source_id) as (claim_id, _), protect_native_source_claims(store, (claim_id,))):
                ready = owner.run_managed_stage(fixture.context, artifact_store=store,
                    descriptor=dict(project="instrument_assembly", mode="oa_mr", software=[]),
                    run_id=ready_id, payload={}, committed_new_bytes=2**17,
                    commitment_inputs=[file_record(fixture.capacity, "required_evidence")],
                    retention={"policy_version": 1, "class": "compact", "reason": None},
                    expected_operation_ids=("proof",), operation_dependencies={}, action=ready_action,
                    action_record=file_record(Path(__file__), "required_evidence"),
                    completion_api=no_particle_batch_completion_api)
            with ExitStack() as admitted:
                self.assertEqual(oa_mr._guard_continuation(admitted, Path(ready["manifest"]["path"]).parent,
                    artifact_store=store), {store.native_run_status(ready_id)["asset_id"]})

    def test_owned_staging_rejects_input_roots_and_nonempty_foreign_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            parent, current = self._fixture(root)
            unrelated = root / "foreign"
            unrelated.mkdir()
            (unrelated / "retained.txt").write_bytes(b"not replay output")
            before = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}
            for output in (parent / "inputs/replay", current.parent, current.parent / "inputs", unrelated):
                with self.subTest(output=output), self.assertRaises(ContractError):
                    build_continuation_plan(predecessor_run_dir=parent, current_run_config=current, output_dir=output)
            self.assertEqual({path: path.read_bytes() for path in root.rglob("*") if path.is_file()}, before)

    def _exit(self, root: Path, index: int, code: int = 0) -> Path:
        path = root / f"results/batches/batch_{index:03d}/owner_exit.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"schema_version": 1, "role": "simion_batch_owner_exit",
                                    "batch_index": index, "completed": True, "exit_code": code}))
        return path

    def _seal_terminal_events(self, root: Path, index: int, *, offset: int, ions: tuple[int, ...]) -> Path:
        from msplatform.io.mr_batch_events import FORMAT, ID_SPACE, write_batch_events

        receipt = root / f"results/batches/batch_{index:03d}/owner_exit.json"
        path = receipt.with_name("fixture_terminal.parquet")
        events = [dict(kind="terminal", ion=ion, t_us=1, splat=1, turns=0, central_crossings=0,
                       x_mm=0, y_mm=0, z_mm=0, vx_mm_us=0, vy_mm_us=0, vz_mm_us=0) for ion in ions]
        record = write_batch_events(path, events, offset=offset, count=len(ions))
        terminal = json.loads(receipt.read_bytes())
        terminal["scientific_event_output"] = dict(format=FORMAT, id_space=ID_SPACE,
            events_path=str(path), events_record=record)
        receipt.write_text(json.dumps(terminal), encoding="utf-8")
        return path

    def test_owner_exit_missing_or_nonzero_replays_only_that_complete_batch(self) -> None:
        for state in ("missing", "nonzero"):
            with self.subTest(state=state), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                parent, current = self._fixture(root)
                evidence = parent / "results/batches/batch_001/owner_exit.json"
                if state == "missing":
                    evidence.unlink()
                else:
                    self._exit(parent, 1, code=7)
                plan = build_continuation_plan(predecessor_run_dir=parent, current_run_config=current,
                                                output_dir=root / "recovery")
                self.assertEqual(plan["batches"][0]["action"], "replay")

    def _fixture(self, root: Path, *, static_mode: str | None = None,
                 parent: Path | None = None, current: Path | None = None) -> tuple[Path, Path]:
        managed = parent is not None
        if parent is None:
            parent = root / "parent"
        if current is None:
            current = root / "current"
        for run in (parent, current):
            (run / "inputs").mkdir(parents=True, exist_ok=True)
            (run / "logs").mkdir(exist_ok=True)

        def materialize(run: Path) -> dict[str, str]:
            inputs: dict[str, str] = {}
            roles = REQUIRED_INPUT_ROLES
            if static_mode is not None:
                roles = roles[:-2] + ("static_field_binding", "scalar_field_adapter")
            for role in roles:
                path = run / "inputs" / f"{role}.json"
                value = {"role": role}
                path.write_text(json.dumps(value) + "\n", encoding="utf-8")
                inputs[role] = str(path.resolve())
            trial = run / "inputs" / "trial_materialization.json"
            priority = Path(inputs["native_corridor_priority_contract"])
            trial_value = dict(schema_version=1, role="mrtof_finite_3d_two_prism_voltage_trial", status="materialized",
                source_particle_count=3, source_expected_particle_ids=[1, 2, 3], source_time_of_birth_us=0.,
                source_clock_basis="instrument_global_us", source_cohort=dict(mother_particle_count=100,
                    particle_states_sha256="a"*64, expected_particle_ids_sha256="b"*64),
                resolved_iob_pose=dict(frame_id="mrtof_global_cartesian", origins_mm=[[0, 0, 0]]),
                trajectory_profile=dict(profile_id="fixed", trajectory_quality=3),
                native_corridor_priority_contract=file_record(priority),
                inputs=dict(geometry_contract_sha256="c"*64, bunch_source_receipt_sha256="d"*64),
                analyzer_electrode_voltages_v=[0., 10.],
                field_binding=(dict(mode=static_mode, path=inputs["static_field_binding"],
                    grid=dict(pitch_mm=[1., 1., 1.]), records=dict(scalar_pa=dict(sha256="e"*64)),
                    sources=dict(scalar_pa=str(root / "unavailable_field.pa"))) if static_mode is not None else None))
            if static_mode is None:
                trial_value["inputs"]["native_corridor_cache_manifest"] = file_record(Path(inputs["native_corridor_bank_cache_manifest"]))
            trial.write_text(json.dumps(trial_value)+"\n", encoding="utf-8")
            inputs["trial_materialization"] = str(trial.resolve())
            return inputs

        parent_inputs = materialize(parent)
        current_inputs = materialize(current)
        plan = {
            "role": "simion_single_wave_particle_batch_plan",
            "batches": [
                {"index": 1, "particle_id_min": 1, "particle_id_max": 1, "count": 1},
                {"index": 2, "particle_id_min": 2, "particle_id_max": 3, "count": 2},
            ],
        }
        plan_path = parent / "inputs" / "simion_execution_batch_plan.json"
        plan_path.write_text(json.dumps(plan) + "\n", encoding="utf-8")
        parent_inputs["simion_execution_batch_plan"] = str(plan_path.resolve())
        parameters = {
            "execution_mode": "mrtof_native_corridor_bunch",
            "particle_count": 3,
            "launched_particle_count": 3,
        }
        parent_config = parent / "run_config.json"
        parent_data = json.loads(parent_config.read_bytes()) if managed else {"inputs": {}, "parameters": {}}
        parent_data["parameters"].update(parameters)
        parent_data["inputs"].update(parent_inputs)
        parent_config.write_text(json.dumps(parent_data) + "\n", encoding="utf-8")
        current_config = current / "run_config.json"
        current_config.write_text(
            json.dumps({"parameters": parameters, "inputs": current_inputs}) + "\n",
            encoding="utf-8",
        )
        complete = parent / "logs" / "native_two_prism_flight__batch01.log"
        complete.write_text(
            "MRTOF_EVENT terminal ion=1 splat=1 t_us=1\n"
            "status,Fly completed. 1 splats, 1.0 seconds\n"
            "IOB_FLIGHT: PASS iob=fixture.iob\n",
            encoding="utf-8",
        )
        partial = parent / "logs" / "native_two_prism_flight__batch02.log"
        partial.write_text("MRTOF_EVENT terminal ion=1 splat=1 t_us=2\n", encoding="utf-8")
        exits = [self._exit(parent, i) for i in (1, 2)]
        if managed:
            return parent, current_config
        events = self._seal_terminal_events(parent, 1, offset=0, ions=(1,))
        manifest_inputs = {role: file_record(Path(path)) for role, path in parent_inputs.items()}
        (parent / "run_manifest.json").write_text(
            json.dumps(
                {
                    "role": "simulation_run_manifest",
                    "run_id": "parent",
                    "status": "interrupted",
                    "run_config": {"sha256": file_sha256(parent_config)},
                    "inputs": manifest_inputs,
                    "outputs": [
                        {"path": str(complete), "sha256": file_sha256(complete)},
                        {"path": str(partial), "sha256": file_sha256(partial)},
                        *[file_record(path) for path in (*exits, events)],
                    ],
                }
            )
            + "\n",
            encoding="utf-8",
        )
        return parent, current_config

    def test_reuses_complete_whole_mrtof_batches_with_new_run_transport_paths(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            parent, current = self._fixture(root)
            plan = build_continuation_plan(
                predecessor_run_dir=parent,
                current_run_config=current,
                output_dir=root / "recovery",
            )
        self.assertEqual(plan["completed_particle_count"], 1)
        self.assertEqual(plan["replay_particle_count"], 2)
        self.assertEqual(
            [batch["action"] for batch in plan["batches"]],
            ["reuse", "replay"],
        )

    def test_published_batch_role_survives_retired_config_transport_locator(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            parent, current = self._fixture(root)
            config_path, manifest_path = parent / "run_config.json", parent / "run_manifest.json"
            config = json.loads(config_path.read_text())
            config["inputs"]["simion_execution_batch_plan"] = str(root / "retired_alias/results/plan.json")
            config_path.write_text(json.dumps(config))
            manifest = json.loads(manifest_path.read_text())
            manifest["run_config"] = {"sha256": file_sha256(config_path)}
            manifest_path.write_text(json.dumps(manifest))
            plan = build_continuation_plan(predecessor_run_dir=parent,
                current_run_config=current, output_dir=root / "recovery")
            self.assertEqual(plan["batch_plan"]["path"],
                manifest["inputs"]["simion_execution_batch_plan"]["path"])
            self.assertEqual(plan["completed_particle_count"], 1)

    def test_published_batch_role_rejects_missing_or_damaged_record(self) -> None:
        for damage in ("missing_record", "missing_file", "bytes", "sha256"):
            with self.subTest(damage=damage), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                parent, current = self._fixture(root)
                manifest_path = parent / "run_manifest.json"
                manifest = json.loads(manifest_path.read_text())
                record = manifest["inputs"]["simion_execution_batch_plan"]
                if damage == "missing_record":
                    del manifest["inputs"]["simion_execution_batch_plan"]
                elif damage == "missing_file":
                    Path(record["path"]).unlink()
                elif damage == "bytes":
                    record["bytes"] += 1
                else:
                    record["sha256"] = "0" * 64
                manifest_path.write_text(json.dumps(manifest))
                with self.assertRaisesRegex(ContractError, "predecessor.*input"):
                    build_continuation_plan(predecessor_run_dir=parent,
                        current_run_config=current, output_dir=root / "recovery")

    def test_rejects_changed_frozen_physics_input(self) -> None:
        for role in ("operating_point_lua", "flight_program", "voltage_waveforms"):
            with self.subTest(role=role), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                parent, current = self._fixture(root)
                config = json.loads(current.read_text(encoding="utf-8"))
                Path(config["inputs"][role]).write_text('{"changed":true}\n', encoding="utf-8")
                with self.assertRaisesRegex(ContractError, "frozen cohort identity"):
                    build_continuation_plan(
                        predecessor_run_dir=parent,
                        current_run_config=current,
                        output_dir=root / "recovery",
                    )

    def test_static_reuses_complete_batches_without_native_assets(self) -> None:
        for mode in ("comsol_static_scalar_v", "native_static_pa"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                parent, current = self._fixture(root, static_mode=mode)
                plan = build_continuation_plan(predecessor_run_dir=parent,
                    current_run_config=current, output_dir=root / "recovery")
                self.assertEqual(plan["completed_particle_count"], 1)
                self.assertEqual(plan["replay_particle_count"], 2)

    def test_static_binding_change_rejects_old_traces(self) -> None:
        for mode in ("comsol_static_scalar_v", "native_static_pa"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                parent, current = self._fixture(root, static_mode=mode)
                config = json.loads(current.read_text(encoding="utf-8"))
                Path(config["inputs"]["static_field_binding"]).write_text(
                    '{"role":"static_field_binding","changed_voltage_identity":true}\n')
                with self.assertRaisesRegex(ContractError, "frozen cohort identity"):
                    build_continuation_plan(predecessor_run_dir=parent,
                        current_run_config=current, output_dir=root / "recovery")

    def _seal_oa_parent(self, parent: Path) -> None:
        config = parent / "run_config.json"
        manifest_path = parent / "run_manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["run_config"] = {"sha256": file_sha256(config)}
        manifest["inputs"] = {key: file_record(Path(value))
            for key, value in json.loads(config.read_text())["inputs"].items()}
        manifest["outputs"] = [file_record(path) for path in sorted((parent / "logs").glob("*.log"))]
        for filename in ("owner_exit.json", "fixture_terminal.parquet"):
            manifest["outputs"] += [file_record(path) for path in sorted((parent / "results/batches").glob(f"*/{filename}"))]
        manifest_path.write_text(json.dumps(manifest)+"\n")

    def test_oa_zero_replay_retains_original_batch_plan_offsets_and_logs_without_pa(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            parent, current = self._fixture(root, static_mode="native_static_pa")
            (parent / "logs/native_two_prism_flight__batch02.log").write_text(
                "MRTOF_EVENT terminal ion=2 splat=1 t_us=1\n"
                "MRTOF_EVENT terminal ion=1 splat=1 t_us=1\n"
                "status,Fly completed. 2 splats\nIOB_FLIGHT: PASS iob=source.iob\n")
            self._seal_terminal_events(parent, 2, offset=1, ions=(2, 1))
            self._seal_oa_parent(parent)
            plan = build_continuation_plan(predecessor_run_dir=parent,
                current_run_config=current, output_dir=root / "recovery")
            self.assertEqual((plan["completed_particle_count"], plan["replay_particle_count"]), (3, 0))
            self.assertEqual([item["offset"] for item in plan["batches"]], [0, 1])
            self.assertEqual([Path(item["terminal_outputs"][0]["path"]).parent for item in plan["batches"]],
                             [parent / "logs", parent / "logs"])
            self.assertEqual(Path(plan["batch_plan"]["path"]), parent / "inputs/simion_execution_batch_plan.json")
            self.assertFalse((root / "unavailable_field.pa").exists())
            self.assertNotEqual(plan["frozen_trial_authority"]["sha256"], plan["current_materialization"]["sha256"])

    def test_oa_observation_recovery_keeps_first_and_replans_remaining(self):
        from msplatform.execution.partitioning import batch_plan_from_dispatch
        from msplatform.execution.simion_dispatch import plan_simion_dispatch
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            parent, current = self._fixture(root)
            request = {"solver": "SIMION", "field_kind": "rf", "rf_steps_per_period": 40,
                       "particle_count": 3, "independent_particles": True, "trajectory_quality": 8}
            dispatch = plan_simion_dispatch(request, [], available_memory_bytes=10*1024**3,
                                           total_physical_memory_bytes=20*1024**3, logical_processors=8)
            dispatch_path = parent / "inputs/simion_repository_dispatch_plan.json"
            plan_path = parent / "inputs/simion_execution_batch_plan.json"
            dispatch_path.write_text(json.dumps(dispatch))
            plan_path.write_text(json.dumps(batch_plan_from_dispatch(dispatch)))
            config = json.loads((parent / "run_config.json").read_text())
            config["inputs"]["simion_repository_dispatch_plan"] = str(dispatch_path)
            (parent / "run_config.json").write_text(json.dumps(config))
            self._seal_oa_parent(parent)
            result = build_continuation_plan(predecessor_run_dir=parent, current_run_config=current,
                                             output_dir=root / "recovery")
            self.assertEqual([item["action"] for item in result["batches"]], ["reuse", "replay", "replay"])
            self.assertEqual((result["completed_particle_count"], result["replay_particle_count"]), (1, 2))
            recovered = json.loads(Path(result["recovered_observation_dispatch"]["path"]).read_text())
            self.assertTrue(recovered["estimation"]["recovered_missing_observation"])

    def test_oa_later_complete_batch_does_not_require_a_completed_prefix(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            parent, current = self._fixture(root)
            (parent / "logs/native_two_prism_flight__batch01.log").write_text("unfinished\n")
            (parent / "logs/native_two_prism_flight__batch02.log").write_text(
                "MRTOF_EVENT terminal ion=2 splat=1 t_us=1\n"
                "MRTOF_EVENT terminal ion=1 splat=1 t_us=1\n"
                "status,Fly completed. 2 splats\nIOB_FLIGHT: PASS iob=source.iob\n")
            self._seal_terminal_events(parent, 2, offset=1, ions=(2, 1))
            self._seal_oa_parent(parent)
            plan = build_continuation_plan(predecessor_run_dir=parent,
                current_run_config=current, output_dir=root / "recovery")
            self.assertEqual([item["action"] for item in plan["batches"]], ["replay", "reuse"])
            self.assertEqual((plan["completed_particle_count"], plan["replay_particle_count"]), (2, 1))

    def test_oa_scientific_drift_is_not_hidden_by_run_local_path_normalization(self):
        mutations = (
            lambda value: value.update(source_time_of_birth_us=1.),
            lambda value: value.update(source_clock_basis="another_epoch"),
            lambda value: value.update(source_expected_particle_ids=[1, 2, 4]),
            lambda value: value["source_cohort"].update(mother_particle_count=101),
            lambda value: value["source_cohort"].update(particle_states_sha256="0"*64),
            lambda value: value["inputs"].update(geometry_contract_sha256="0"*64),
            lambda value: value["resolved_iob_pose"].update(origins_mm=[[1, 0, 0]]),
            lambda value: value["trajectory_profile"].update(trajectory_quality=4),
            lambda value: value["field_binding"]["grid"].update(pitch_mm=[2., 1., 1.]),
            lambda value: value["field_binding"]["records"]["scalar_pa"].update(sha256="0"*64),
            lambda value: value.update(analyzer_electrode_voltages_v=[0., 11.]),
            lambda value: value.update(new_science_field="unknown changes cannot disappear"),
        )
        for mutate in mutations:
            with self.subTest(mutation=mutate), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                parent, current = self._fixture(root, static_mode="native_static_pa")
                config = json.loads(current.read_text())
                path = Path(config["inputs"]["trial_materialization"])
                value = json.loads(path.read_text())
                mutate(value)
                path.write_text(json.dumps(value))
                with self.assertRaisesRegex(ContractError, "scientific identity"):
                    build_continuation_plan(predecessor_run_dir=parent,
                        current_run_config=current, output_dir=root / "recovery")

    def test_oa_all_direct_execution_input_changes_reject_old_batches(self):
        for role in REQUIRED_INPUT_ROLES:
            with self.subTest(role=role), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                parent, current = self._fixture(root)
                config = json.loads(current.read_text())
                Path(config["inputs"][role]).write_text("changed actual execution input\n")
                with self.assertRaisesRegex(ContractError, "frozen cohort identity"):
                    build_continuation_plan(predecessor_run_dir=parent,
                        current_run_config=current, output_dir=root / "recovery")

    def test_oa_complete_unsealed_or_tampered_log_cannot_be_reused(self):
        for change in ("unsealed", "tampered", "bad_native_terminal"):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                parent, current = self._fixture(root)
                manifest_path = parent / "run_manifest.json"
                if change == "unsealed":
                    manifest = json.loads(manifest_path.read_text())
                    manifest["outputs"] = manifest["outputs"][1:]
                    manifest_path.write_text(json.dumps(manifest))
                else:
                    log = parent / "logs/native_two_prism_flight__batch01.log"
                    text = log.read_text()
                    log.write_text(text.replace("t_us=1", "t_us=9") if change == "tampered" else
                                   text.replace("completed. 1 splats", "completed. 2 splats"))
                with self.assertRaises(ContractError):
                    build_continuation_plan(predecessor_run_dir=parent,
                        current_run_config=current, output_dir=root / "recovery")

    def test_oa_next_recovery_reuses_only_its_direct_predecessors_bound_logs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            original, second_config = self._fixture(root)
            first = build_continuation_plan(predecessor_run_dir=original,
                current_run_config=second_config, output_dir=root / "first_plan")
            second = second_config.parent
            config = json.loads(second_config.read_text())
            config["inputs"]["simion_execution_batch_plan"] = first["batch_plan"]["path"]
            config["inputs"]["reused_batch_001_log"] = first["batches"][0]["terminal_outputs"][0]["path"]
            config["inputs"]["reused_batch_001_owner_exit"] = first["batches"][0]["terminal_outputs"][1]["path"]
            config["inputs"]["reused_batch_001_scientific_events"] = first["batches"][0]["terminal_outputs"][2]["path"]
            second_config.write_text(json.dumps(config))
            (second / "logs/native_two_prism_flight__batch02.log").write_text(
                "MRTOF_EVENT terminal ion=2 splat=1 t_us=1\n"
                "MRTOF_EVENT terminal ion=1 splat=1 t_us=1\n"
                "status,Fly completed. 2 splats\nIOB_FLIGHT: PASS iob=replayed.iob\n")
            self._exit(second, 2)
            self._seal_terminal_events(second, 2, offset=1, ions=(2, 1))
            (second / "run_manifest.json").write_text(json.dumps(dict(
                role="simulation_run_manifest", run_id="second", status="failed",
                run_config=dict(sha256=file_sha256(second_config)),
                inputs={key: file_record(Path(value)) for key, value in config["inputs"].items()}, outputs=[])))
            self._seal_oa_parent(second)
            _, third_config = self._fixture(root / "third")
            # Only the second run's explicit inherited input seal is consumed.
            (original / "run_manifest.json").write_text("not an ancestor search source\n")
            next_plan = build_continuation_plan(predecessor_run_dir=second,
                current_run_config=third_config, output_dir=root / "next_plan")
            self.assertEqual((next_plan["completed_particle_count"], next_plan["replay_particle_count"]), (3, 0))
            self.assertEqual([Path(batch["terminal_outputs"][0]["path"]).parent for batch in next_plan["batches"]],
                             [original / "logs", second / "logs"])

    def test_oa_static_scalar_adapter_code_change_rejects_reuse(self):
        for mode in ("native_static_pa", "comsol_static_scalar_v"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                parent, current = self._fixture(root, static_mode=mode)
                config = json.loads(current.read_text())
                Path(config["inputs"]["scalar_field_adapter"]).write_text("changed field evaluator\n")
                with self.assertRaisesRegex(ContractError, "frozen cohort identity"):
                    build_continuation_plan(predecessor_run_dir=parent,
                        current_run_config=current, output_dir=root / "recovery")

    def test_oa_transport_record_must_point_to_its_actual_configured_input(self):
        for locator in ("priority_path", "priority_sha", "field_path", "cache_bytes"):
            mode = "native_static_pa" if locator == "field_path" else None
            with self.subTest(locator=locator), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                parent, current = self._fixture(root, static_mode=mode)
                config = json.loads(current.read_text())
                path = Path(config["inputs"]["trial_materialization"])
                value = json.loads(path.read_text())
                if locator == "priority_path":
                    value["native_corridor_priority_contract"]["path"] = str(root / "different.json")
                elif locator == "priority_sha":
                    value["native_corridor_priority_contract"]["sha256"] = "0"*64
                elif locator == "field_path":
                    value["field_binding"]["path"] = str(root / "different.json")
                else:
                    value["inputs"]["native_corridor_cache_manifest"]["bytes"] += 1
                path.write_text(json.dumps(value))
                with self.assertRaisesRegex(ContractError, "transport binding"):
                    build_continuation_plan(predecessor_run_dir=parent,
                        current_run_config=current, output_dir=root / "recovery")


if __name__ == "__main__":
    unittest.main()
