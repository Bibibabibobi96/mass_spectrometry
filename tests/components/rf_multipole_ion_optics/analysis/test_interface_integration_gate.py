from __future__ import annotations

import csv
import os
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

from msplatform.io.file_identity import file_sha256
from msplatform.applications import rf_phase_diagnostics as phase
from msplatform.results.rf_phase_tracks import read_tracks
from msplatform.analysis.particles.rf_phase_differences import interpolate
from msplatform.analysis.transport_diagnostics import diagnostic_planes
from msplatform.io.manifest_records import file_record
from msplatform.components.rf_multipole.resolved_design_access import (
    load as load_contract, DEFAULT_RESOLVED, DEFAULT_INTERFACE,
)

from msplatform.applications import rf_interface_assessment
from msplatform.components.rf_multipole import integration_assessment as MODULE
from msplatform.results.rf_cross_solver import validate_comparison_result


class IntegrationGateTests(unittest.TestCase):
    def test_legacy_mixed_result_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "identity is invalid"):
            validate_comparison_result(
                {
                    "schema_version": 1,
                    "execution_status": "success",
                    "status": "PASS",
                    "regression_gates": {"legacy": True},
                },
                "rf_quadrupole_no_collision_cross_solver_result",
                "transport_no_collision",
            )

    def test_contract_requires_all_frozen_sections(self) -> None:
        self.assertFalse(MODULE.integration_contract_complete(None))
        self.assertFalse(MODULE.integration_contract_complete({"status": "draft"}))
        self.assertFalse(MODULE.integration_contract_complete({"status": "frozen", "coordinate_transform": {"x": 1}}))
        self.assertTrue(MODULE.integration_contract_complete({
            "status": "frozen",
            "coordinate_transform": {"matrix": "identity"},
            "timing_contract": {"time_zero": "handoff"},
            "acceptance_criteria": {"transmission_min": 0.8},
        }))

    def test_regression_failure_cannot_pass(self) -> None:
        status, _, reason = MODULE.decide_gate(
            False, True, True, True, "PASS"
        )
        self.assertEqual(status, "FAIL")
        self.assertEqual(reason, "component_regression_failed")

    def test_missing_contract_cannot_pass(self) -> None:
        status, blockers, reason = MODULE.decide_gate(
            True, True, True, False, "NOT_EVALUATED"
        )
        self.assertEqual(status, "FAIL")
        self.assertIn("missing_integration_contract", blockers)
        self.assertEqual(reason, "missing_integration_contract")

    def test_strict_pass_with_complete_contract(self) -> None:
        status, _, reason = MODULE.decide_gate(
            True, True, True, True, "NOT_EVALUATED"
        )
        self.assertEqual((status, reason), ("PASS", "none"))

    def test_functional_pass_is_conditional(self) -> None:
        status, _, reason = MODULE.decide_gate(
            True, False, True, True, "PASS"
        )
        self.assertEqual(status, "CONDITIONAL_PASS")
        self.assertIn("functional_acceptance_passed", reason)

    def test_unresolved_or_failed_functional_gate_fails(self) -> None:
        self.assertEqual(
            MODULE.decide_gate(True, False, True, True, "NOT_EVALUATED")[0],
            "FAIL",
        )
        self.assertEqual(
            MODULE.decide_gate(True, False, True, True, "FAIL")[0],
            "FAIL",
        )

    def test_unevaluated_interface_cannot_use_functional_override(self) -> None:
        status, blockers, reason = MODULE.decide_gate(
            True, False, False, True, "PASS"
        )
        self.assertEqual(status, "FAIL")
        self.assertIn("interface_readiness_not_evaluated", blockers)
        self.assertEqual(reason, "interface_readiness_not_evaluated")


class TransportPhaseDiagnosticsTests(unittest.TestCase):
    """Exercise explicit recorded analysis and its actual downstream JSON consumer."""

    REPO = Path(__file__).resolve().parents[4]
    COLUMNS = ("particle_id", "axial_z_mm", "time_us", "transverse_x_mm", "transverse_y_mm")

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="rf_phase_")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        from msplatform.storage import ArtifactStore
        self.store = ArtifactStore(self.root/'store', safety_bytes=0, high_water_bytes=256*1024**2, low_water_bytes=128*1024**2)
        self.resolved, interface = load_contract()
        self.planes = diagnostic_planes(self.resolved, interface)
        self.end = max(self.planes.values()) + 1.
        self.comsol = self.root / "comsol.csv"
        self.simion = self.root / "simion.csv"
        self.rows = [dict(zip(self.COLUMNS, (pid, z, .1*z+.01*pid, .01*z, 0.), strict=True))
                     for pid in (7, 31) for z in (0., self.end/2, self.end)]
        self.write_rows(self.comsol, self.rows)
        other = [dict(row, time_us=row["time_us"]+.001*row["axial_z_mm"]+.0001*row["particle_id"],
                      transverse_x_mm=row["transverse_x_mm"]+.0002*row["axial_z_mm"]+.0001*row["particle_id"])
                 for row in self.rows]
        self.write_rows(self.simion, other)

    def write_rows(self, path, rows):
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=self.COLUMNS)
            writer.writeheader()
            writer.writerows(rows)

    def export(self, **replacements):
        inputs = dict(comsol_trajectory=file_record(self.comsol), simion_trajectory=file_record(self.simion),
                      resolved_design=file_record(DEFAULT_RESOLVED), interface=file_record(DEFAULT_INTERFACE))
        inputs.update(replacements)
        from msplatform.inputs.rf_phase_diagnostics import RFPhaseDiagnosticsRequest
        result = phase.diagnose_phase(RFPhaseDiagnosticsRequest(**inputs, output_label='fixture'),
                                     artifact_store=self.store, budget_bytes=32*1024**2)
        self.last_phase_result = result
        return result

    def output_path(self):
        if hasattr(self, 'last_phase_result'):
            return Path(self.last_phase_result['summary_record']['path'])
        return self.root/'no-published-phase-result/transport_no_collision_phase_diagnostics_fixture.json'

    def test_old_module_is_absent_and_application_has_no_second_cli(self):
        for module, app in (("msplatform.workflows.rf_transport_phase_diagnostics", phase),
                            ("msplatform.workflows.rf_interface_readiness.assess_integration", rf_interface_assessment)):
            with self.subTest(module=module):
                legacy = subprocess.run([sys.executable, "-B", "-m", module, "--help"], cwd=self.root,
                    capture_output=True, text=True, timeout=30, check=False)
                self.assertNotEqual(legacy.returncode, 0)
                self.assertIn("No module named", legacy.stderr)
                self.assertFalse(hasattr(app, "main"))

    def test_changed_recorded_bytes_fail_before_any_output(self):
        record = file_record(self.comsol)
        self.comsol.write_bytes(self.comsol.read_bytes()+b"\n")
        with patch.object(self.store, 'begin_run', side_effect=AssertionError('must not register a changed input')) as begin:
            with self.assertRaises((ValueError, AssertionError)):
                self.export(comsol_trajectory=record)
            begin.assert_not_called()
        self.assertFalse(self.output_path().parent.exists())

    def test_output_cannot_replace_input_by_path_or_hardlink(self):
        output = self.output_path()
        output.parent.mkdir()
        original = self.comsol.read_bytes()
        for hardlink in (False, True):
            if hardlink:
                os.link(self.comsol, output)
                record = file_record(self.comsol)
            else:
                output.write_bytes(original)
                record = file_record(output)
            with self.subTest(hardlink=hardlink), self.assertRaises(TypeError):
                phase.diagnose_phase(record, file_record(self.simion), file_record(DEFAULT_RESOLVED),
                    file_record(DEFAULT_INTERFACE), output_directory=output.parent, output_label='fixture')
            self.assertEqual(self.comsol.read_bytes(), original)
            self.assertEqual(output.read_bytes(), original)
            output.unlink()

    def test_same_label_publishes_separate_runs_without_overwriting_prior_result(self):
        first = self.export()
        original = {Path(first[key]['path']): Path(first[key]['path']).read_bytes()
                    for key in ('summary_record', 'figure_record')}
        second = self.export()
        self.assertEqual(self.store.inspect_run(first['store_run_id']), Path(first['store_run_path']))
        self.assertNotEqual(first['store_run_id'], second['store_run_id'])
        self.assertNotEqual(first['store_run_path'], second['store_run_path'])
        self.assertEqual(original, {path: path.read_bytes() for path in original})

    def test_plot_failure_keeps_failed_store_evidence_and_original_inputs(self):
        original = {p: p.read_bytes() for p in (self.comsol, self.simion)}
        ids = []
        begin = self.store.begin_run
        def capture():
            value = begin(); ids.append(value[0]); return value
        with patch.object(self.store, 'begin_run', side_effect=capture), \
             patch.object(phase, 'plot_phase_differences', side_effect=OSError('inert plot target failure')):
            with self.assertRaisesRegex(OSError, 'inert plot target failure'):
                self.export()
        self.assertEqual(self.store.run_status(ids[0])['execution_status'], 'failed')
        self.assertEqual(original, {path: path.read_bytes() for path in original})
        self.assertFalse(hasattr(self, 'last_phase_result'))

    def test_output_label_is_a_single_safe_name(self):
        for label in ("../source", "..", "", "unsafe/name", "unsafe\\name"):
            with self.subTest(label=label), self.assertRaisesRegex(ValueError, "safe single filename"):
                from msplatform.inputs.rf_phase_diagnostics import RFPhaseDiagnosticsRequest
                RFPhaseDiagnosticsRequest({}, {}, {}, {}, output_label=label)
        self.assertFalse((self.root/"absent").exists())

    def test_explicit_input_guards_remain_live_through_plotting(self):
        resolved, interface = self.root/"resolved.json", self.root/"interface.json"
        resolved.write_bytes(DEFAULT_RESOLVED.read_bytes())
        interface.write_bytes(DEFAULT_INTERFACE.read_bytes())
        paths = (self.comsol, self.simion, resolved, interface)
        original = {p: p.read_bytes() for p in paths}
        actual_plot = phase.plot_phase_differences

        def guarded_plot(*arguments):
            for path in paths:
                with self.assertRaises(OSError):
                    with path.open("wb"):
                        pass
            actual_plot(*arguments)

        with patch.object(phase, "plot_phase_differences", side_effect=guarded_plot):
            self.export(resolved_design=file_record(resolved), interface=file_record(interface))
        self.assertEqual({p: p.read_bytes() for p in paths}, original)

    def test_tracks_reject_ambiguous_nonfinite_and_invalid_identity_before_interpolation(self):
        for scenario in ("reverse_z", "duplicate_z", "reverse_time", "duplicate_time", "nonfinite", "fractional_id", "zero_id", "negative_id", "one_sample", "empty"):
            rows = [dict(row) for row in self.rows[:3]]
            if scenario == "reverse_z": rows[1]["axial_z_mm"] = -1.
            elif scenario == "duplicate_z": rows[1]["axial_z_mm"] = rows[0]["axial_z_mm"]
            elif scenario == "reverse_time": rows[1]["time_us"] = -1.
            elif scenario == "duplicate_time": rows[1]["time_us"] = rows[0]["time_us"]
            elif scenario == "nonfinite": rows[1]["transverse_x_mm"] = float("nan")
            elif scenario == "fractional_id": rows[0]["particle_id"] = 7.5
            elif scenario == "zero_id": rows[0]["particle_id"] = 0
            elif scenario == "negative_id": rows[0]["particle_id"] = -7
            elif scenario == "one_sample": rows = rows[:1]
            elif scenario == "empty": rows = []
            self.write_rows(self.comsol, rows)
            with self.subTest(scenario=scenario), self.assertRaises(ValueError):
                read_tracks(file_record(self.comsol))
        self.comsol.write_text("particle_id,time_us\n7,1\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "trajectory columns"):
            read_tracks(file_record(self.comsol))

    def test_support_boundaries_are_inclusive_and_do_not_clamp_missing_windows(self):
        track = read_tracks(file_record(self.comsol))[7]
        np.testing.assert_array_equal(interpolate(track, np.array([0., self.end]), "time"), track["time"][[0, -1]])
        for points in ([-.1], [self.end+.1], [float("inf")]):
            with self.subTest(points=points), self.assertRaisesRegex(ValueError, "support interval"):
                interpolate(track, np.array(points), "time")
        self.write_rows(self.simion, [row for row in self.rows if row["axial_z_mm"] > 0])
        with self.assertRaisesRegex(ValueError, "support interval"):
            self.export()
        self.assertFalse(self.output_path().parent.exists())

    def test_different_observed_ids_fail_without_dropping_a_particle(self):
        self.write_rows(self.simion, self.rows[:3])
        with self.assertRaisesRegex(ValueError, "particle IDs differ"):
            self.export()
        self.assertFalse(self.output_path().parent.exists())

    def test_zero_variance_correlation_is_null_in_strict_json(self):
        self.write_rows(self.simion, self.rows)
        self.export()
        output = self.output_path()
        report = json.loads(output.read_text(encoding="utf-8"), parse_constant=lambda value: self.fail(value))
        self.assertIsNone(report["rod_phase_distance_pearson_r"])
        self.assertEqual(report["rod_phase_distance_correlation_status"], "zero_variance")

    def test_cli_preserves_valid_arithmetic_records_evidence_and_feeds_existing_gate(self):
        output = self.output_path()
        process = subprocess.run([sys.executable, "-B", "-m", "msplatform.cli", "rf-phase-diagnostics",
            "--comsol-trajectory", str(self.comsol), "--simion-trajectory", str(self.simion),
            "--resolved-design", str(DEFAULT_RESOLVED), "--interface", str(DEFAULT_INTERFACE),
            "--artifact-root", str(self.store.root), "--reserve-bytes", str(32*1024**2), "--output-label", "fixture"], cwd=self.root,
            capture_output=True, text=True, timeout=30, check=False)
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        products = json.loads(process.stdout)
        output = Path(products['summary_record']['path'])
        for key, path in (("summary_record", output), ("figure_record", output.with_suffix(".png"))):
            self.assertEqual(products[key], file_record(path))
        report = json.loads(output.read_text(encoding="utf-8"), parse_constant=lambda value: self.fail(value))
        with Image.open(output.with_suffix(".png")) as image:
            self.assertEqual(image.format, "PNG")
            self.assertGreater(image.width, 0)
        meta = report["analysis_metadata"]
        self.assertEqual(meta["observed_particle_ids"], [7, 31])
        for field in ("mother_cohort", "frame", "clock"):
            self.assertEqual(meta[field], "unspecified")
        for role, path in (("comsol_trajectory", self.comsol), ("simion_trajectory", self.simion)):
            self.assertEqual(meta["inputs"][role]["sha256"], file_sha256(path))
            self.assertEqual(meta["inputs"][role]["bytes"], path.stat().st_size)
        # Independent old arithmetic over the same valid samples and unchanged grid.
        z = np.arange(self.planes["first_common_plane"], self.planes["detector_front"]+1e-9, .2)
        left, right = read_tracks(file_record(self.comsol)), read_tracks(file_record(self.simion))
        dt = np.array([np.interp(z, left[pid]["z"], left[pid]["time"])-np.interp(z, right[pid]["z"], right[pid]["time"]) for pid in (7, 31)])
        distance = np.array([np.hypot(np.interp(z, left[pid]["z"], left[pid]["x"])-np.interp(z, right[pid]["z"], right[pid]["x"]),
                                     np.interp(z, left[pid]["z"], left[pid]["y"])-np.interp(z, right[pid]["z"], right[pid]["y"])) for pid in (7, 31)])
        wrapped = (dt/(1e6/self.resolved["drive"]["frequency_Hz"])*360+180)%360-180
        rod = (z >= self.resolved["geometry_mm"]["rod_z_min"]) & (z <= self.resolved["geometry_mm"]["rod_z_max"])
        self.assertEqual(report["rod_phase_distance_pearson_r"], float(np.corrcoef(np.abs(wrapped[:, rod]).ravel(), distance[:, rod].ravel())[0, 1]))
        for name, plane in self.planes.items():
            index = int(np.argmin(np.abs(z-plane)))
            self.assertEqual(report["plane_metrics"][name], dict(axial_z_mm=plane, mean_delta_time_us=float(np.mean(dt[:, index])),
                mean_wrapped_phase_deg=float(np.mean(wrapped[:, index])), mean_transverse_distance_mm=float(np.mean(distance[:, index]))))
        documents = {
            "component-regression": dict(schema_version=3, role="rf_quadrupole_no_collision_cross_solver_result", mode="transport_no_collision", execution_status="success", status="PASS", gates={"fixture": True}),
            "interface-comparison": dict(schema_version=3, role="rf_quadrupole_interface_readiness_cross_solver_result", mode="transport_interface_readiness", execution_status="success", status="PASS", gates={"fixture": True}, particles=2,
                comparison={key: 0. for key in ("transmission_absolute_difference", "mean_tof_relative_difference", "rms_radius_relative_difference", "rms_divergence_relative_difference", "mean_energy_relative_difference")}),
            "field-convergence": dict(status="PASS", **{solver: {region: dict(vector_relative_rms=.01) for region in ("entrance_fringe", "rod_region", "exit_fringe_and_detector")} for solver in ("SIMION_0p2_to_0p1", "COMSOL_mesh1_to_hmax0p5")}),
            "internal-release": {**report, "plane_metrics": {**report["plane_metrics"], "internal_window_end": report["plane_metrics"]["rod_entry"]}},
            "mode": dict(schema_version=2, mode="transport_interface_readiness", status="cross_solver_qualification_pending", interface_acceptance_targets={key: .1 for key in ("cross_solver_transmission_absolute_difference", "cross_solver_relative_mean_tof_difference", "cross_solver_relative_rms_output_radius_difference", "cross_solver_relative_rms_divergence_difference", "cross_solver_relative_mean_energy_difference")}),
            "integration-contract": dict(status="frozen", coordinate_transform={"fixture": True}, timing_contract={"fixture": True}, acceptance_criteria={"fixture": True}),
        }
        mode_path = self.root / "mode.json"
        mode_path.write_text(json.dumps(documents["mode"], allow_nan=False), encoding="utf-8")
        documents["interface-comparison"]["inputs"] = {"mode_contract_sha256": file_sha256(mode_path)}
        arguments = []
        for role, document in documents.items():
            path = self.root / f"{role}.json"
            path.write_text(json.dumps(document, allow_nan=False), encoding="utf-8")
            arguments.extend(["--"+role, str(path)])
        gate_output = self.root / "gate"
        consumed = subprocess.run([sys.executable, "-B", "-m", "msplatform.cli", "rf-interface-assessment",
            *arguments, "--phase-diagnostics", str(output), "--artifact-root", str(self.store.root),
            "--reserve-bytes", str(32*1024**2)], cwd=self.root,
            capture_output=True, text=True, timeout=30, check=False)
        self.assertEqual(consumed.returncode, 0, consumed.stdout + consumed.stderr)
        gate_records = json.loads(consumed.stdout)
        gate_output = Path(gate_records['oatof_integration_gate']['path']).parent
        self.assertEqual(json.loads((gate_output/"oatof_integration_gate.json").read_text())["status"], "PASS")
        self.assertEqual(json.loads((gate_output/"edge_localization.json").read_text())["baseline_trajectory"]["rod_exit_mean_distance_mm"],
                         report["plane_metrics"]["rod_exit"]["mean_transverse_distance_mm"])
        self.assertEqual(gate_records, {name: file_record(gate_output/(name+'.json')) for name in gate_records})
        source = self.root / 'interface-comparison.json'
        original = source.read_bytes()
        mode_path.write_text(json.dumps(dict(documents['mode'], different=True)), encoding='utf-8')
        denied = subprocess.run([sys.executable, "-B", "-m", "msplatform.cli", "rf-interface-assessment",
            *arguments, "--phase-diagnostics", str(output), "--artifact-root", str(self.store.root),
            "--reserve-bytes", str(32*1024**2)], cwd=self.root,
            capture_output=True, text=True, timeout=30, check=False)
        self.assertEqual(denied.returncode, 2, denied.stdout + denied.stderr)
        self.assertIn("explicit frozen target mode", denied.stderr)
        self.assertEqual(source.read_bytes(), original)
        self.assertFalse((self.root / 'denied').exists())


if __name__ == "__main__":
    unittest.main()
