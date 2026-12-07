from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from msplatform.analysis.oa_working_point import (
    RESOLUTION_TIME_BASIS,
    working_point_arm_metrics,
    compare_working_points,
    detector_hits,
)
from msplatform.inputs.oa_working_point import OaWorkingPointComparisonRequest
from msplatform.applications.oa_recorded_working_point import compare_recorded_working_points
from msplatform.io.manifest_records import file_record
from msplatform.storage import ArtifactStore
import pandas as pd


def observations(root):
    # Pure fixture decode only: no archived writer or execution authority.
    return dict(
        run_id=root.name,
        summary=json.loads((root / "summary.json").read_text()),
        table=pd.read_csv(root / "results/single_flight_particle_checkpoints.csv"),
    )


def _hits(root):
    arm = observations(root)
    return detector_hits(arm["summary"], arm["table"])


def _arm_metrics(root, mother_count):
    arm = observations(root)
    return working_point_arm_metrics(arm["run_id"], arm["summary"], arm["table"], mother_count)


def _comparison(first, second, mother_count, seed, resamples=1000):
    return compare_working_points(observations(first), observations(second), mother_count, seed, resamples)


class GapWorkingPointReportTests(unittest.TestCase):
    def _write_run(self, run_root: Path, *, pulse: float = 45.0, width: float = 1.0) -> Path:
        results = run_root / "results"
        results.mkdir(parents=True)
        with (results / "single_flight_particle_checkpoints.csv").open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(
                handle,
                fieldnames=(
                    "particle_id",
                    "event",
                    "instrument_time_us",
                    "pulse_effective_elapsed_us",
                ),
            )
            writer.writeheader()
            for particle_id, time_us in reversed(
                list(
                    enumerate(
                        10.0 + width * np.linspace(-0.003, 0.003, 64),
                        start=1,
                    )
                )
            ):
                writer.writerow(
                    {
                        "particle_id": particle_id,
                        "event": "detector_crossing",
                        "instrument_time_us": pulse + time_us,
                        "pulse_effective_elapsed_us": time_us,
                    }
                )
        (run_root / "summary.json").write_text(
            json.dumps(
                {
                    "clock_basis": "canonical_instrument_time_us",
                    "resolution_time_basis": RESOLUTION_TIME_BASIS,
                    "pulse_effective_time_us": pulse,
                    "census": {
                        "launched": 80,
                        "accelerator_grid1_forward": 76,
                        "local_accelerator_exit": 70,
                        "detector_crossing": 64,
                    },
                }
            ),
            encoding="utf-8",
        )
        return run_root

    def test_reports_every_loss_against_the_full_mother_cohort(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            run_root = self._write_run(Path(directory) / "run")
            report = _arm_metrics(run_root, mother_count=100)

            self.assertEqual(report["detector_hit_count"], 64)
            self.assertEqual(
                report["loss_counts_from_mother"],
                {
                    "before_pre_pulse_release": 20,
                    "accelerator_grid1_or_before": 4,
                    "accelerator_interior": 6,
                    "after_accelerator_before_detector": 6,
                },
            )
            self.assertAlmostEqual(report["detector_fraction_of_mother"], 0.64)
            self.assertAlmostEqual(report["peak"]["mean_tof_us"], 10.0)
            self.assertFalse(report["instrument_clock_peak_is_resolution_claim"])

    def test_epoch_translation_changes_neither_resolution_nor_paired_gain(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            before = self._write_run(root / "before", pulse=45.0)
            after = self._write_run(root / "after", pulse=45.0, width=0.5)
            shifted_before = self._write_run(root / "shifted_before", pulse=1045.0)
            shifted_after = self._write_run(root / "shifted_after", pulse=1045.0, width=0.5)
            comparison = _comparison(before, after, 100, 42, resamples=16)
            shifted = _comparison(shifted_before, shifted_after, 100, 42, resamples=16)
            self.assertEqual(comparison["inherited"]["peak"], shifted["inherited"]["peak"])
            self.assertEqual(comparison["source_z_vz_adjusted"]["peak"], shifted["source_z_vz_adjusted"]["peak"])
            self.assertEqual(comparison["paired_bootstrap"], shifted["paired_bootstrap"])
            self.assertAlmostEqual(comparison["resolution_change_pct"], 100.0, delta=0.1)

    def test_paired_interval_preserves_gain_loss_and_zero(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            wide = self._write_run(root / "wide")
            narrow = self._write_run(root / "narrow", width=0.5)
            improved = _comparison(wide, narrow, 100, 42, resamples=16)
            worsened = _comparison(narrow, wide, 100, 42, resamples=16)
            equal = _comparison(wide, wide, 100, 42, resamples=16)
            self.assertGreater(improved["paired_bootstrap"]["resolution_change_pct"]["lower_95"], 0)
            self.assertLess(worsened["paired_bootstrap"]["resolution_change_pct"]["upper_95"], 0)
            self.assertEqual(
                equal["paired_bootstrap"]["resolution_change_pct"],
                {
                    "lower_95": 0.0,
                    "median": 0.0,
                    "upper_95": 0.0,
                },
            )
            self.assertEqual(_hits(wide)["particle_id"].tolist(), list(range(1, 65)))

    def test_missing_nonfinite_or_contradictory_clock_is_rejected(self) -> None:
        for field, value in (
            ("pulse_effective_time_us", None),
            ("pulse_effective_time_us", float("nan")),
            ("pulse_effective_time_us", 46.0),
            ("resolution_time_basis", None),
            ("resolution_time_basis", "canonical_instrument_time_us"),
            ("clock_basis", "solver_local_time_us"),
        ):
            with self.subTest(field=field, value=value), tempfile.TemporaryDirectory() as directory:
                root = self._write_run(Path(directory) / "run")
                path = root / "summary.json"
                summary = json.loads(path.read_text(encoding="utf-8"))
                if value is None:
                    summary.pop(field)
                else:
                    summary[field] = value
                path.write_text(json.dumps(summary), encoding="utf-8")
                with self.assertRaises(ValueError):
                    _arm_metrics(root, 100)

    def test_missing_elapsed_column_does_not_fall_back_to_instrument_time(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = self._write_run(Path(directory) / "run")
            path = root / "results" / "single_flight_particle_checkpoints.csv"
            path.write_text("particle_id,event,instrument_time_us\n1,detector_crossing,55\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "missing detector clock"):
                _arm_metrics(root, 100)

    def _seal_software_source(self, root, *, width=1.0):
        from msplatform.results.oa_recorded_working_point import PROJECT, MODE

        self._write_run(root, width=width)
        summary = json.loads((root / "summary.json").read_text())
        summary.update(
            schema_version=3, role="rf_oatof_simion_single_flight_summary", status="success", software_fixture=True
        )
        (root / "summary.json").write_text(json.dumps(summary))
        inputs = root / "inputs"
        inputs.mkdir()
        mother = "particle_id,mass_amu,charge_state\n" + "".join(f"{i},100,1\n" for i in range(1, 101))
        for name in ("mother_particle_source", "initial_global_state"):
            (inputs / (name + ".csv")).write_text(mother)
        documents = dict(
            resolved_source_contract=dict(
                schema_version=2,
                role="rf_multipole_oatof_source_contract",
                source_branches=dict(
                    simion=dict(
                        source=dict(
                            manifest=dict(path="unheld_RF_manifest.json", sha256="0" * 64),
                            state=dict(path="unheld_RF_state.csv", sha256="1" * 64),
                        )
                    )
                ),
            ),
            resolved_connection=dict(
                schema_version=1, role="resolved_connection_do_not_edit", connector=dict(length_mm=0.0)
            ),
            resolved_single_flight_execution_profile=dict(software_fixture=True, step_us=0.001),
            pulse_schedule=dict(
                schema_version=1,
                role="rf_oatof_resolved_single_flight_pulse_schedule",
                policy=dict(software_fixture=True),
                rf_period_us=0.1,
                pulse_base_time_us=45.0,
                pulse_offset_us=0.0,
                pulse_effective_time_us=45.0,
                pulse_width_us=1.0,
                source_state_sha256="2" * 64,
                selected_particle_ids=list(range(1, 81)),
            ),
        )
        for name, value in documents.items():
            (inputs / (name + ".json")).write_text(json.dumps(value))
        records = {path.stem: file_record(path) for path in inputs.iterdir()}
        config = dict(
            run_id=root.name,
            project=PROJECT,
            mode=MODE,
            software_fixture=True,
            inputs={name: record["path"] for name, record in records.items()},
        )
        (root / "run_config.json").write_text(json.dumps(config))
        manifest = dict(
            schema_version=2,
            role="simulation_run_manifest",
            status="success",
            project=PROJECT,
            mode=MODE,
            run_id=root.name,
            run_config=file_record(root / "run_config.json"),
            inputs=records,
            outputs=[
                file_record(root / "summary.json"),
                file_record(root / "results/single_flight_particle_checkpoints.csv"),
            ],
        )
        (root / "run_manifest.json").write_text(json.dumps(manifest))
        return file_record(root / "run_manifest.json")

    def test_explicit_sealed_sources_publish_once_with_exact_original_science(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            left = self._seal_software_source(root / "left")
            right = self._seal_software_source(root / "right", width=0.5)
            before = {p: p.read_bytes() for arm in ("left", "right") for p in (root / arm).rglob("*") if p.is_file()}
            store = ArtifactStore(root / "store")
            import subprocess
            import sys
            with tempfile.TemporaryDirectory() as external:
                command=[sys.executable,'-I','-m','msplatform.cli','oa-working-point-compare',
                    '--inherited-manifest',left['path'],'--adjusted-manifest',right['path'],
                    '--gap-mm','0','--mother-count','100','--seed','42','--resamples','16',
                    '--artifact-root',str(store.root),'--reserve-bytes','8000000']
                completed=subprocess.run(command,cwd=external,capture_output=True,text=True,check=False,timeout=60)
                self.assertEqual(completed.returncode,0,completed.stderr)
                result=json.loads(completed.stdout)
                target=root/'old-output.json';target.write_bytes(b'original user report')
                report_bytes=Path(result['report_path']).read_bytes()
                denied=subprocess.run([*command,'--output',str(target)],cwd=external,capture_output=True,text=True,check=False,timeout=60)
                self.assertEqual(denied.returncode,2)
                self.assertIn('unrecognized arguments',denied.stderr)
                self.assertEqual(target.read_bytes(),b'original user report')
                self.assertEqual(Path(result['report_path']).read_bytes(),report_bytes)
            report = json.loads(Path(result["report_path"]).read_text())
            self.assertEqual(report["comparison"], _comparison(root / "left", root / "right", 100, 42, 16))
            self.assertEqual(report["status"], "analysis_complete")
            self.assertFalse(report["research_authorization"])
            self.assertEqual(report["capability_tickets"]["inherited"]["upstream_generation"], "NOT_VERIFIED")
            self.assertEqual(
                ArtifactStore(store.root).inspect_run(result["store_run_id"]), Path(result["store_run_path"])
            )
            self.assertEqual(before, {p: p.read_bytes() for p in before})
            with self.assertRaisesRegex(ValueError, "connector gap"):
                compare_recorded_working_points(
                    OaWorkingPointComparisonRequest(left, right, 51.2, 100, 42, 16),
                    artifact_store=store,
                    budget_bytes=8000000,
                )
            (root / "left" / ".run_terminal_publication.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "incomplete"):
                compare_recorded_working_points(
                    OaWorkingPointComparisonRequest(left, right, 0.0, 100, 42, 16),
                    artifact_store=store,
                    budget_bytes=8000000,
                )

    def test_tampered_or_wrong_owner_archive_is_refused_before_store_run(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            left = self._seal_software_source(root / "left")
            right = self._seal_software_source(root / "right", width=0.5)
            document = json.loads((root / "left/run_manifest.json").read_text())
            document["mode"] = "unrelated"
            (root / "left/run_manifest.json").write_text(json.dumps(document))
            store = ArtifactStore(root / "store")
            with self.assertRaises(ValueError):
                compare_recorded_working_points(
                    OaWorkingPointComparisonRequest(
                        file_record(root / "left/run_manifest.json"), right, 0.0, 100, 42, 16
                    ),
                    artifact_store=store,
                    budget_bytes=8000000,
                )
            with self.assertRaises(ValueError):
                compare_recorded_working_points(
                    OaWorkingPointComparisonRequest(left, right, 0.0, 100, 42, 16),
                    artifact_store=store,
                    budget_bytes=8000000,
                )
            self.assertFalse(any(store.root.rglob("run_manifest.json")))

    def test_retired_working_point_entry_is_absent(self):
        import subprocess, sys, importlib.util

        name = "msplatform.workflows.oa_tof_design.analyze_paper1_gap_working_point"
        self.assertIsNone(importlib.util.find_spec("msplatform.workflows"))
        with tempfile.TemporaryDirectory() as temporary:
            result = subprocess.run(
                [sys.executable, "-I", "-m", name, "--help"], cwd=temporary, capture_output=True, text=True, check=False, timeout=60
            )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(name, result.stderr)
        self.assertIn("No module named 'msplatform.workflows'", result.stderr)


if __name__ == "__main__":
    unittest.main()
