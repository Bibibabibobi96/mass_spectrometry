"""Synthetic recorded RF rows verify publication, without a commercial solver."""

from __future__ import annotations

import csv
import json
from pathlib import Path
import tempfile
import subprocess
import sys
import unittest
from unittest.mock import patch

from msplatform.applications.rf_comparison_admission import execute_recorded_comparison
from msplatform.applications.rf_series_comparison import analyze_series
from msplatform.inputs.rf_recorded_comparison import RFRecordedComparisonRequest
from msplatform.inputs.rf_runtime import resolve_runtime_profile
from msplatform.contracts.particle_events import PARTICLE_STATE_COLUMNS
from msplatform.io.manifest_records import file_record
from msplatform.io.release_state_table import RELEASE_STATE_TABLE_FORMAT, write_release_state_table
from msplatform.storage import ArtifactStore


class RecordedRFComparisonTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = ArtifactStore(self.root / "store")
        self.repo = Path(__file__).resolve().parents[4]

    def source(self, label, *, variant="quadrupole", birth=0.0, source_z=0.0, solver="SIMION"):
        runtime = resolve_runtime_profile(
            self.repo, "rf_multipole_ion_optics", variant + "_no_acceleration_full_length"
        )
        resolved = runtime["design_profile_resolution"]["resolved_design"]
        run_id = "20261204_120000__test__simion__" + label
        with self.store.inplace_asset(
            "native_stage", "recorded-rf-test:" + label, retention="preserve", run_id=run_id
        ) as (asset, directory, _claim, seal):
            run = directory / "runs" / run_id
            run.mkdir(parents=True)
            source = write_release_state_table(run / "source.parquet", [
                dict(particle_id=particle, birth_time_s=birth, x_mm=x, y_mm=0.0, z_mm=source_z,
                     vx_m_s=0.0, vy_m_s=0.0, vz_m_s=2000.0, mass_amu=100.0, charge_state=1)
                for particle, x in ((1, 0.1), (2, -0.1))
            ])
            metadata = run / "source_metadata.json"
            metadata.write_text(json.dumps(dict(source_sha256=source["sha256"],
                source_storage_format=RELEASE_STATE_TABLE_FORMAT)), encoding="utf-8")
            design = run / "resolved.json"
            design.write_text(json.dumps(resolved), encoding="utf-8")
            numerics = run / "numerics.json"
            numerics.write_text(json.dumps(runtime["solver_numerics"]["simion"]["values"]), encoding="utf-8")
            config = run / "run_config.json"
            config.write_text(
                json.dumps(
                    dict(
                        parameters=dict(design_profile_id=runtime["design_profile_id"]),
                        provenance=dict(
                            parent_resolved_design_sha256=resolved["resolved_sha256"],
                            particle_source_sha256=source["sha256"],
                            particle_source_authority_sha256=source["sha256"],
                            simion_pa_basis=dict(fingerprint_sha256="B" * 64),
                        ),
                    )
                ),
                encoding="utf-8",
            )
            state = run / "particle_states__primary.csv"
            with state.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=PARTICLE_STATE_COLUMNS)
                writer.writeheader()
                for particle, x in ((1, 0.1), (2, -0.1)):
                    for event in ("source", "handoff"):
                        row = dict.fromkeys(PARTICLE_STATE_COLUMNS, 0.0)
                        row.update(
                            particle_id=particle,
                            event=event,
                            status="alive" if event == "source" else "transmitted",
                            terminal_reason="none",
                            time_us=birth * 1e6 + (10 if event == "handoff" else 0),
                            elapsed_time_us=10 if event == "handoff" else 0,
                            axial_z_mm=1,
                            transverse_x_mm=x,
                            radial_position_mm=abs(x),
                            velocity_axial_m_s=2000,
                            kinetic_energy_eV=2,
                            max_rod_radius_mm=0.1,
                        )
                        writer.writerow(row)
            summary = run / "summary.json"
            summary.write_text(json.dumps(dict(primary_case_id="primary")), encoding="utf-8")
            manifest = run / "run_manifest.json"
            manifest.write_text(
                json.dumps(
                    dict(
                        status="success",
                        role="simulation_run_manifest",
                        project="rf_multipole_ion_optics",
                        run_id=run_id,
                        software=[solver],
                        run_config=file_record(config),
                        inputs=dict(
                            particle_source=source,
                            particle_source_metadata=file_record(metadata),
                            solver_numerics=file_record(numerics),
                            multipole_resolved_design=file_record(design),
                        ),
                        outputs=[file_record(state), file_record(summary)],
                    )
                ),
                encoding="utf-8",
            )
            seal()
        return manifest

    def request(self, left, right, comparison="exit_state"):
        return RFRecordedComparisonRequest(
            comparison, (("baseline", file_record(left)), ("changed", file_record(right))), "baseline"
        )

    def test_explicit_store_sources_match_math_and_preserve_originals(self):
        left, right = self.source("left"), self.source("right")
        original = {
            path: path.read_bytes()
            for manifest in (left, right)
            for path in manifest.parent.rglob("*")
            if path.is_file()
        }
        expected = analyze_series([("baseline", left), ("changed", right)], "baseline")
        result = execute_recorded_comparison(
            self.request(left, right), artifact_store=self.store, budget_bytes=16777216
        )
        self.assertEqual(result["status"], "succeeded")
        frozen_request = json.loads((Path(result["store_run_path"]) / "request.json").read_text(encoding="utf-8"))
        self.assertEqual(frozen_request["output_label"], "comparison")
        summary = next(
            record
            for name, record in result["output_records"].items()
            if name.endswith(".json") and not name.endswith("_figure.json")
        )
        document = json.loads(Path(summary["path"]).read_text())
        self.assertEqual(document["comparisons"], expected["comparisons"])
        self.assertEqual(document["series"], expected["series"])
        self.assertFalse(document["recorded_time_basis"]["absolute_epoch_qualification"])
        self.assertEqual({path: path.read_bytes() for path in original}, original)
        self.assertFalse(list(Path(result["store_run_path"]).glob("*.csv")))

    def test_hash_clock_solver_and_foreign_store_refuse_before_publication(self):
        left, right = self.source("left"), self.source("right")
        request = self.request(left, right)
        original = left.read_bytes()
        left.write_bytes(original + b"\n")
        with patch.object(self.store, "begin_run", side_effect=AssertionError("unexpected publication")) as begin:
            with self.assertRaises((ValueError, AssertionError)):
                execute_recorded_comparison(request, artifact_store=self.store, budget_bytes=16777216)
            with self.assertRaisesRegex(ValueError, "published asset is incomplete or modified"):
                execute_recorded_comparison(self.request(left, right), artifact_store=self.store, budget_bytes=16777216)
            begin.assert_not_called()
        left.write_bytes(original)
        for other, error in (
            (self.source("clock", birth=1e-6), "birth clocks"),
            (self.source("solver", solver="COMSOL"), "SIMION"),
        ):
            with (
                self.subTest(error=error),
                patch.object(self.store, "begin_run", side_effect=AssertionError("unexpected publication")),
            ):
                with self.assertRaisesRegex(ValueError, error):
                    execute_recorded_comparison(
                        self.request(left, other), artifact_store=self.store, budget_bytes=16777216
                    )
        with self.assertRaisesRegex(ValueError, "exact ready run"):
            execute_recorded_comparison(
                self.request(left, right), artifact_store=ArtifactStore(self.root / "other"), budget_bytes=16777216
            )

    def test_source_model_preserves_per_arm_birth_distribution(self):
        left = self.source("planar", variant="octupole")
        right = self.source("volume", variant="octupole", birth=1e-6, source_z=0.1)
        result = execute_recorded_comparison(
            self.request(left, right, "source_model"), artifact_store=self.store, budget_bytes=16777216
        )
        summary = next(
            record
            for name, record in result["output_records"].items()
            if name.endswith(".json") and not name.endswith("_figure.json")
        )
        document = json.loads(Path(summary["path"]).read_text())
        self.assertNotEqual(
            document["recorded_time_basis"]["arms"]["baseline"]["birth_time_min_s"],
            document["recorded_time_basis"]["arms"]["changed"]["birth_time_min_s"],
        )
        with self.assertRaisesRegex(ValueError, "different source authorities"):
            execute_recorded_comparison(
                self.request(left, self.source("same", variant="octupole"), "source_model"),
                artifact_store=self.store,
                budget_bytes=16777216,
            )

    def test_request_rejects_old_selection_and_invalid_render_bounds(self):
        left, right = self.source("left"), self.source("right")
        for kwargs in (dict(plan=left), dict(preflight=right), dict(bin_count=11), dict(dpi=301)):
            with self.subTest(kwargs=kwargs), self.assertRaises((TypeError, ValueError)):
                RFRecordedComparisonRequest(
                    "exit_state",
                    (("baseline", file_record(left)), ("changed", file_record(right))),
                    "baseline",
                    **kwargs,
                )

    def test_retired_writers_cannot_launch_or_overwrite_inputs(self):
        path = self.root / "original.json"
        path.write_bytes(b'{"original":true}')
        for module in ("rf_series_comparison", "rf_source_comparison"):
            with self.subTest(module=module):
                result = subprocess.run(
                    [sys.executable, "-I", "-B", "-m", "msplatform.applications." + module, "--output", str(path)],
                    cwd=self.root,
                    capture_output=True,
                    text=True,
                    timeout=20,
                )
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("rf-recorded-comparison", result.stderr)
                self.assertEqual(path.read_bytes(), b'{"original":true}')

    def test_retired_input_energy_report_is_not_installed(self):
        module = "msplatform.analysis.compare_rf_input_energy"
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-m", module, "--help"],
            cwd=self.root,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("No module named " + module, result.stderr)

    def test_source_model_rejects_other_structural_variants_before_publication(self):
        for variant in ("quadrupole", "hexapole"):
            with self.subTest(variant=variant):
                left, right = (
                    self.source(variant + "-left", variant=variant),
                    self.source(variant + "-right", variant=variant, source_z=0.1),
                )
                with patch.object(self.store, "begin_run") as begin, self.assertRaisesRegex(ValueError, "octupole"):
                    execute_recorded_comparison(
                        self.request(left, right, "source_model"), artifact_store=self.store, budget_bytes=16777216
                    )
                begin.assert_not_called()

    def test_public_cli_publishes_same_math_and_rejects_old_plan_transport(self):
        left, right = self.source("cli-left"), self.source("cli-right")
        original = {
            path: path.read_bytes()
            for manifest in (left, right)
            for path in manifest.parent.rglob("*")
            if path.is_file()
        }
        arguments = [
            sys.executable,
            "-I",
            "-B",
            "-m",
            "msplatform.cli",
            "rf-recorded-comparison",
            "--comparison",
            "exit_state",
            "--source",
            "baseline",
            str(left),
            "--source",
            "changed",
            str(right),
            "--baseline-label",
            "baseline",
            "--artifact-root",
            str(self.store.root),
            "--reserve-bytes",
            "8388608",
        ]
        completed = subprocess.run(
            arguments, cwd=self.root, capture_output=True, text=True, encoding="utf-8", timeout=40
        )
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        result = json.loads(completed.stdout)
        records = result.get("output_records", result)
        summaries = [
            record
            for name, record in records.items()
            if isinstance(record, dict)
            and str(record.get("path", "")).endswith(".json")
            and not str(record.get("path", "")).endswith("_figure.json")
        ]
        self.assertEqual(len(summaries), 1, result)
        document = json.loads(Path(summaries[0]["path"]).read_text(encoding="utf-8"))
        expected = analyze_series([("baseline", left), ("changed", right)], "baseline")
        self.assertEqual(document["comparisons"], expected["comparisons"])
        for obsolete in ("--plan", "--preflight"):
            rejected = subprocess.run(
                [*arguments, obsolete, str(left)],
                cwd=self.root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=20,
            )
            self.assertEqual(rejected.returncode, 2, rejected.stdout + rejected.stderr)
            self.assertIn("unrecognized arguments", rejected.stderr)
        self.assertEqual({path: path.read_bytes() for path in original}, original)

    def test_duplicate_run_is_not_a_second_comparison_arm(self):
        manifest = self.source("same-run")
        with patch.object(self.store, "begin_run") as begin, self.assertRaisesRegex(ValueError, "distinct source runs"):
            execute_recorded_comparison(
                self.request(manifest, manifest), artifact_store=self.store, budget_bytes=16777216
            )
        begin.assert_not_called()
