"""Current GUI read-only baseline and numerical recoil, without native launch."""
import csv
import json
from pathlib import Path
import tempfile
import unittest

from msplatform.adapters.simion.resources import native_resource_path
from msplatform.applications.ip_gui_replay import (
    _materialize_gui_observations, finalize_replay, prepare_replay, validate_baseline_for_private_gui,
)
from msplatform.contracts.particle_events import PARTICLE_STATE_COLUMNS
from msplatform.io.ip_sample_table import COLUMNS as SAMPLE_COLUMNS, FORMAT as SAMPLE_FORMAT, publish_samples
from msplatform.io.manifest_records import file_record
from msplatform.io.ip_native_events import COLUMNS as EVENT_COLUMNS, read_native_events
from msplatform.results.ip_particle_state import FORMAT, write_particle_state


NATIVE_REQUIRED = ("scientific_event_csv.lua", "gas_field.lua", "collision_hs1_gas.lua", "extraction_force_audit.lua")


def _json(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")


def _csv(path, fields, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def publish_gui_baseline_samples(path, samples):
    publish_samples(path, samples)
    _json(path.parent / "batch_merge_receipt.json", {
        "schema_version": 2, "role": "ion_processor_batch_merge", "all_ids_closed": True,
        "sampled_trajectory": {**file_record(path), "format": SAMPLE_FORMAT},
    })


class GuiCurrentBaselineTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.baseline = Path(temporary.name) / "baseline"
        self.replay = Path(temporary.name) / "replay"
        for root in (self.baseline, self.replay):
            for name in ("inputs", "simion", "logs", "results"):
                (root / name).mkdir(parents=True)
            _json(root / "run_config.json", {"inputs": {}})
        self.config = {
            "source_profile": "functional", "particle_state_format": FORMAT,
            "source": {"particle_count": 2, "species": {"mass_amu": 524.0, "charge_state": 1}},
            "native_projection": {"electrode_ids": [1]}, "numerics": {"seed": 42, "trajectory_quality": 0},
            "native_field": {"directory": str(self.baseline / "simion"), "source_manifest": None},
        }
        self.summary = {"role": "ion_processor_functional_summary", "status": "success",
                        "source_profile": "functional", "functional_status": "functional_pass"}
        _json(self.baseline / "summary.json", self.summary)
        (self.baseline / "logs/flight.log").write_text("ION_PROCESSOR_END\n", encoding="utf-8")
        for root in (self.baseline, self.replay):
            _json(root / "inputs/resolved_model.json", self.config)
        for name in ("frozen_config.lua", "collision_hs1.lua", "source_states.lua", "native_drive.lua",
                     "simion_rf_drive.lua", "voltage_waveforms.lua", "processor.fly2", "processor.gem",
                     "build_workbench.lua", "gas_field.lua"):
            (self.baseline / "simion" / name).write_bytes(b"synthetic fixture only")
        for destination, source in (
            ("processor.lua", "ip_runtime.lua"), ("scientific_event_csv.lua", "scientific_event_csv.lua"),
            ("collision_hs1_gas.lua", "collision_hs1_gas.lua"),
            ("extraction_force_audit.lua", "ip_extraction_force_audit.lua"),
        ):
            (self.baseline / "simion" / destination).write_bytes(native_resource_path(source).read_bytes())
        self.raw, self.samples, states = [], [], []
        for pid in (2, 1):  # non-sorted callback order is deliberate
            for event, time in (("source", 0.125), ("terminal", 2.75)):
                row = dict(particle_id=pid, t_us=time, x_mm=float(pid), y_mm=3., z_mm=-4.,
                           vx_mm_us=.123456789012345, vy_mm_us=-.2, vz_mm_us=.3)
                self.samples.append(row)
                self.raw.append(dict(row, event=event, reason="timeout" if event == "terminal" else "none"))
                states.append({**dict.fromkeys(PARTICLE_STATE_COLUMNS, 0.), "particle_id": pid, "event": event,
                               "status": "timeout" if event == "terminal" else "alive",
                               "terminal_reason": self.raw[-1]["reason"], "time_us": time,
                               "axial_z_mm": row["x_mm"], "transverse_x_mm": row["z_mm"],
                               "transverse_y_mm": row["y_mm"], "velocity_axial_m_s": row["vx_mm_us"] * 1000.,
                               "velocity_x_m_s": row["vz_mm_us"] * 1000., "velocity_y_m_s": row["vy_mm_us"] * 1000.})
        self.samples.insert(1, dict(self.samples[0], x_mm=9.))
        # Equal-time source and terminal ties retain original PID callback order.
        callback_order = (0, 2, 1, 3)
        self.raw = [self.raw[i] for i in callback_order]
        states = [states[i] for i in callback_order]
        for root in (self.baseline, self.replay):
            write_particle_state(root, states, self.config)
        self.sample_path = self.baseline / "results/sampled_trajectory.parquet"
        publish_gui_baseline_samples(self.sample_path, self.samples)
        records = [file_record(path) for path in self.baseline.rglob("*") if path.is_file()]
        _json(self.baseline / "run_manifest.json", {
            "project": "ion_processor", "status": "success", "inputs": {}, "outputs": records,
            "run_config": file_record(self.baseline / "run_config.json"),
        })
        for prefix in ("", "repeat_1_", "repeat_2_"):
            _csv(self.replay / f"simion/{prefix}events.csv", EVENT_COLUMNS, self.raw)
            _csv(self.replay / f"simion/{prefix}samples.csv", SAMPLE_COLUMNS, self.samples)
        pa0 = self.replay / "simion/processor.pa0"
        pa0.write_bytes(b"synthetic prepared family")
        self.pa0 = file_record(pa0)

    def prepare_comparison(self):
        plan = prepare_replay(self.replay, self.baseline, 2)
        plan.update(local_native_pa_records=[], initial_local_pa0_record=self.pa0,
                    construction_status="private_refine_and_native_IOB_prepared_not_flown")
        _json(self.replay / "inputs/gui_replay_plan.json", plan)
        self.assertNotIn("baseline_events_record", plan)
        self.assertTrue(all(not path.name.startswith("baseline_particle_state")
                            for path in (self.replay / "inputs").iterdir()))
        for name in NATIVE_REQUIRED:
            self.assertEqual((self.replay / "simion" / name).read_bytes(),
                             (self.baseline / "simion" / name).read_bytes())
            self.assertIn(name, [Path(row["path"]).name for row in plan["frozen_control_records"]])

    def observations(self):
        return _materialize_gui_observations(self.replay, count=2, repeat_count=2)

    def test_finalization_selects_derivative_only_for_frozen_plan_after_manual_fly(self):
        from msplatform.adapters.simion.ip_gui_replay import MANUAL_FLY_OPERATION
        from msplatform.applications.ip_gui_replay import (
            GUI_FIELD_DERIVATIVE_OPERATION, PRIVATE_REPLAY_BUILD, _gui_finalize_operation_graph,
        )

        operations, dependencies = _gui_finalize_operation_graph({"field_diagnostics_enabled": True})
        self.assertEqual(operations, [PRIVATE_REPLAY_BUILD, MANUAL_FLY_OPERATION, GUI_FIELD_DERIVATIVE_OPERATION])
        self.assertEqual(dependencies, {MANUAL_FLY_OPERATION: [PRIVATE_REPLAY_BUILD],
                                        GUI_FIELD_DERIVATIVE_OPERATION: [MANUAL_FLY_OPERATION]})
        self.assertEqual(_gui_finalize_operation_graph({"field_diagnostics_enabled": False}),
                         (operations[:2], {MANUAL_FLY_OPERATION: [PRIVATE_REPLAY_BUILD]}))
        with self.assertRaisesRegex(ValueError, "Boolean field diagnostic selection"):
            _gui_finalize_operation_graph({"field_diagnostics_enabled": 1})

    def test_rebuild_private_iob_without_copying_raw_or_detached_prepared_iob(self):
        from msplatform.adapters.simion.ip_gui_replay import MANUAL_FLY_OPERATION
        from msplatform.applications.ip_gui_replay import (
            MODE, PRIVATE_REPLAY_BUILD, _stage_private_manual_replay, record_prepared_native_family,
        )

        helper = self.baseline / "simion/native_run_path.lua"
        helper.write_bytes(b"return function(path) return path end")
        builder = self.baseline / "simion/build_workbench.lua"
        builder.write_bytes(native_resource_path("ip_build_workbench.lua").read_bytes())
        baseline_manifest = self.baseline / "run_manifest.json"
        baseline = json.loads(baseline_manifest.read_bytes())
        baseline["outputs"] = [
            file_record(path) for path in self.baseline.rglob("*")
            if path.is_file() and path != baseline_manifest
        ]
        _json(baseline_manifest, baseline)
        plan = prepare_replay(self.replay, self.baseline, 2)
        original_iob = self.replay / "simion/processor.iob"
        original_iob.write_bytes(b"detached IOB absolute PA reference fixture")
        for name in plan["expected_native_members"]:
            (self.replay / "simion" / name).write_bytes(name.encode())
        (self.replay / "logs/refine.log").write_text("Fast adjust Refining completed", encoding="utf-8")
        (self.replay / "logs/workbench.log").write_text("ION_PROCESSOR_WORKBENCH=PASS", encoding="utf-8")
        record_prepared_native_family(self.replay)
        _json(self.replay / "run_manifest.json", {
            "project": "ion_processor", "mode": MODE, "status": "success",
            "outputs": [file_record(path, "solver_native_binary" if path.name in plan["expected_native_members"]
                                    or path == original_iob else "required_evidence")
                        for path in self.replay.rglob("*") if path.is_file()],
        })
        private = self.replay.parent / "private"
        private.mkdir()
        expected = private / "simion/processor.iob"
        before = {path: path.read_bytes() for path in self.replay.rglob("*") if path.is_file()}

        class InertPrivateBuilder:
            expected_operation_ids = (PRIVATE_REPLAY_BUILD, MANUAL_FLY_OPERATION)
            writers_stopped = True

            def native_work_directory(self):
                return private

            def run_process(owner, operation, **options):
                self.assertEqual(operation, PRIVATE_REPLAY_BUILD)
                self.assertEqual(options["arguments"],
                    ["--nogui", "--noprompt", "lua", str(private / "simion/build_gui_workbench.lua")])
                self.assertTrue(options["run_in_native_work"])
                self.assertFalse(expected.exists())
                self.assertFalse(list(private.rglob("*.csv")))
                solver = private / "simion"
                for member in ("processor.lua", "processor.pa0", "build_gui_workbench.lua"):
                    self.assertTrue((solver / member).is_file())
                local_lua = (solver / "frozen_config.lua").read_text(encoding="utf-8")
                self.assertIn(json.dumps(str(private / "simion")), local_lua)
                runtime = (solver / "processor.lua").read_bytes()
                self.assertTrue(runtime.startswith((self.baseline / "simion/processor.lua").read_bytes()))
                self.assertIn(str(private.as_posix()).encode(), runtime)
                expected.write_bytes(b"inert new workbench owned by private build")
                return {"observation": {"exit_code": 0}}

        iob, holds = _stage_private_manual_replay(InertPrivateBuilder(), prepared=self.replay,
            baseline_runtime_record=plan["baseline_runtime_record"],
            executable=self.replay.parent / "simion.exe", limits={"fixture": True})
        self.assertEqual(iob, expected)
        self.assertNotEqual(iob.read_bytes(), before[original_iob])
        self.assertFalse(any(Path(record["path"]).name in {"processor.iob", "processor.pa0"} for record in holds))
        self.assertEqual(before, {path: path.read_bytes() for path in before})

    def test_managed_action_publishes_only_canonical_outputs_after_stop(self):
        from threading import Lock
        from types import SimpleNamespace
        from unittest.mock import patch
        from msplatform.adapters.simion import ip_gui_replay as adapter
        from msplatform.applications import ip_gui_replay as app
        from msplatform.applications import ip_population_analysis
        from msplatform.execution.run_session import RunSession

        self.prepare_comparison()
        formal = self.replay.parent / "formal"
        (formal / "results").mkdir(parents=True)
        summary_path = formal / "summary.json"
        checkpoint = b'{"status":"checkpoint"}'
        summary_path.write_bytes(checkpoint)
        session = SimpleNamespace(artifact_run_dir=formal, context=SimpleNamespace(tools={}),
                                  native_work_directory=lambda: self.replay,
                                  _lock=Lock(), file_roles={}, canonical_path=lambda path: path.resolve())
        session.declare_file = lambda path, role: RunSession.declare_file(session, path, role)
        workbench = self.replay / "simion/processor.iob"
        stopped = dict(operation_id=adapter.MANUAL_FLY_OPERATION, observation={
            "exit_confirmed": True, "returncode": 0, "process_id": 22,
            "process_started_at_utc_ticks": 1024,
        })

        def analyze(run, *, output_directory, sample_record, event_record, force_records):
            self.assertIsNone(force_records)
            self.assertEqual(run, self.replay)
            self.assertIsNone(output_directory)
            self.assertEqual(Path(sample_record["path"]), self.replay / "results/sampled_trajectory.parquet")
            self.assertEqual(Path(event_record["path"]), self.replay / "results/native_events.parquet")
            self.assertEqual(list(read_native_events(event_record)), self.raw)
            self.assertEqual(list((formal / "results").iterdir()), [])
            self.assertEqual(summary_path.read_bytes(), checkpoint)
            _json(run / "summary.json", self.summary)
            return self.summary

        with patch.object(app, "_freeze_gui_code"), patch.object(
            app, "available_simion_2020_executable", return_value=self.replay / "inert-simion"
        ), patch.object(app, "_stage_private_manual_replay", return_value=(workbench, [])), patch.object(
            adapter, "run_private_manual_fly", side_effect=[ValueError("unknown stop"), stopped]
        ), patch.object(ip_population_analysis, "analyze_admitted_population", create=True,
                        side_effect=analyze) as analyzer, patch.object(
            app, "_verify_active_gui_receipts", return_value={"verified": True}
        ):
            kwargs = dict(source=self.baseline, baseline_runtime_record={}, manual_gui_confirmed=True,
                          limits={}, code_sources={})
            model = self.replay / "inputs/resolved_model.json"
            original = model.read_bytes()
            _json(model, {**json.loads(original), "extraction_force_audit": {}})
            with self.assertRaisesRegex(ValueError, "unknown stop"):
                app._finalize_action(session, **kwargs)
            analyzer.assert_not_called()
            self.assertEqual(list((formal / "results").iterdir()), [])
            self.assertEqual(summary_path.read_bytes(), checkpoint)
            self.assertEqual(session.file_roles, {})
            self.assertFalse((self.replay / "results/native_events.parquet").exists())
            self.assertFalse(list((self.replay / "results").glob("extraction_*")))
            model.write_bytes(original)
            result = app._finalize_action(session, **kwargs)
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["summary"], self.summary)
        self.assertEqual(summary_path.read_bytes(), checkpoint)
        outputs = [formal / "results" / name for name in
                   ("gui_comparison.json", "particle_state.parquet", "sampled_trajectory.parquet")]
        self.assertEqual(result["output_paths"], outputs)
        self.assertEqual(result["required_output_paths"], outputs)
        self.assertEqual(session.file_roles, {str(path.resolve()): "required_evidence" for path in outputs})
        self.assertEqual({path for path in formal.rglob("*") if path.is_file()}, {summary_path, *outputs})
        report = json.loads((formal / "results/gui_comparison.json").read_bytes())
        self.assertEqual(report["native_stopped_operation"], stopped)
        self.assertFalse(report["gui_visual_review"])
        self.assertNotIn(str(self.replay), json.dumps(report))

    def test_both_fly_comparisons_use_current_baseline_and_preserve_order(self):
        before = {path: path.read_bytes() for path in self.baseline.rglob("*") if path.is_file()}
        self.prepare_comparison()
        observations = self.observations()
        for wire in (self.replay / "simion").glob("*.csv"):
            wire.unlink()
        compared = finalize_replay(self.replay, observations=observations, analyzer=lambda _: self.summary)
        self.assertTrue(compared["numerical_equivalence"])
        self.assertEqual(compared["raw_events"]["rows"], 4)
        for repeated in compared["repeated_fly_comparisons"]:
            self.assertTrue(repeated["raw_events"]["passed"])
            self.assertEqual(repeated["sampled_trajectory"]["rows"], 5)
        self.assertEqual(before, {path: path.read_bytes() for path in before})
        self.assertFalse(compared["manual_gui_confirmed"])

    def test_repeat_one_drift_cannot_be_hidden_by_repeat_two_or_main(self):
        self.prepare_comparison()
        changed = list(self.samples)
        changed[0] = dict(changed[0], x_mm=changed[0]["x_mm"] + .04)
        _csv(self.replay / "simion/repeat_1_samples.csv", SAMPLE_COLUMNS, changed)
        compared = finalize_replay(self.replay, observations=self.observations(), analyzer=lambda _: self.summary)
        self.assertFalse(compared["numerical_equivalence"])
        self.assertFalse(compared["repeated_fly_comparisons"][0]["sampled_trajectory"]["passed"])
        self.assertTrue(compared["repeated_fly_comparisons"][1]["sampled_trajectory"]["passed"])
        self.assertTrue(compared["sampled_trajectory"]["passed"])

    def test_repeat_order_and_missing_typed_input_do_not_fall_back(self):
        self.prepare_comparison()
        changed = list(self.raw)
        self.assertEqual(changed[0]["t_us"], changed[1]["t_us"])
        changed[0], changed[1] = changed[1], changed[0]
        wire = self.replay / "simion/repeat_1_events.csv"
        _csv(wire, EVENT_COLUMNS, changed)
        observations = self.observations()
        compared = finalize_replay(self.replay, observations=observations, analyzer=lambda _: self.summary)
        self.assertFalse(compared["numerical_equivalence"])
        self.assertIn("event order mismatch", compared["repeated_fly_comparisons"][0]["raw_events"]["difference"])
        self.assertTrue(compared["repeated_fly_comparisons"][1]["raw_events"]["passed"])
        Path(observations["repeat_1_"][0]["path"]).unlink()
        self.assertTrue(wire.is_file())
        with self.assertRaises((ValueError, FileNotFoundError)):
            finalize_replay(self.replay, observations=observations, analyzer=lambda _: self.fail("no CSV fallback"))

    def test_si_velocity_projection_keeps_old_wire_tolerance(self):
        from msplatform.analysis.ip_gui_replay import compare_replay_rows

        self.prepare_comparison()
        for index, delta in ((1, 5e-10), (2, 2e-9)):
            source = list(self.raw)
            source[0] = dict(source[0], vx_mm_us=source[0]["vx_mm_us"] + delta)
            _csv(self.replay / f"simion/repeat_{index}_events.csv", EVENT_COLUMNS, source)
            self.assertEqual(compare_replay_rows(EVENT_COLUMNS, source, EVENT_COLUMNS, self.raw)["passed"], index == 1)
        compared = finalize_replay(self.replay, observations=self.observations(), analyzer=lambda _: self.summary)
        first, second = [arm["raw_events"] for arm in compared["repeated_fly_comparisons"]]
        self.assertTrue(first["passed"])
        self.assertFalse(second["passed"])
        self.assertEqual(first["column_tolerances"]["velocity_axial_m_s"]["absolute"], 1e-6)
        self.assertEqual(first["column_tolerances"]["time_us"]["absolute"], 1e-9)
        for override in ({"particle_id": 1.0}, {"unknown": 1.0}, {"t_us": float("inf")}, {"t_us": -1.0}, {"t_us": True}):
            with self.assertRaisesRegex(ValueError, "absolute tolerance"):
                compare_replay_rows(EVENT_COLUMNS, self.raw, EVENT_COLUMNS, self.raw, absolute_by_field=override)

    def test_missing_current_sample_does_not_fall_back_to_csv(self):
        self.sample_path.unlink()
        (self.baseline / "simion/samples.csv").write_bytes(b"a different authority")
        with self.assertRaisesRegex(AssertionError, "sampled trajectory is missing"):
            validate_baseline_for_private_gui(self.baseline)

    def test_missing_mandatory_runtime_member_fails_before_prepare(self):
        (self.baseline / "simion/gas_field.lua").unlink()
        with self.assertRaisesRegex(AssertionError, "gas_field[.]lua"):
            prepare_replay(self.replay, self.baseline)
        self.assertFalse((self.replay / "inputs/gui_replay_plan.json").exists())

    def test_replay_plan_cannot_substitute_an_unbound_baseline(self):
        self.prepare_comparison()
        p = self.replay / "inputs/gui_replay_plan.json"
        plan = json.loads(p.read_bytes())
        plan["baseline_samples_record"]["path"] = str(self.replay / "simion/samples.csv")
        _json(p, plan)
        with self.assertRaisesRegex(ValueError, "manifest-bound current baseline"):
            finalize_replay(self.replay, observations={}, analyzer=lambda _: self.fail("analyzer must not run"))
