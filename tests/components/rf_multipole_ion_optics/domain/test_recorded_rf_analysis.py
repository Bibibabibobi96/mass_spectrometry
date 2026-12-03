from __future__ import annotations

import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.results.rf_comparison_sources import matches_recorded_analysis_capability, read_comparison_source
from msplatform.applications import rf_series_comparison
from msplatform.analysis.particles.rf_transport_comparison import (
    compare_modes,
    compare_pair,
    compare_to_baseline,
    series_markdown_report,
)


def arm(project: str, run_id: str, *, offset: float = 0.0) -> dict:
    return {
        "project_id": project,
        "run_id": run_id,
        "particle_source_sha256": "A" * 64,
        "centroid_x_mm": offset,
        "centroid_y_mm": 0.0,
        "transmission": 1.0,
        "centered_spatial_rms_spread_mm": 0.4 + offset,
        "mean_direction_tilt_deg": 0.1 + offset,
        "centered_angular_rms_spread_deg": 3.0 + offset,
        "mean_energy_eV": 2.0 + offset,
        "centered_rms_energy_spread_eV": 0.1 + offset,
        "mean_elapsed_time_us": 40.0 + offset,
        "centered_rms_elapsed_time_spread_us": 0.2 + offset,
        "p95_radius_mm": 0.8 + offset,
        "p99_radius_mm": 0.9 + offset,
        "p95_divergence_deg": 5.0 + offset,
        "p99_divergence_deg": 6.0 + offset,
    }


class RecordedRFAnalysisTests(unittest.TestCase):
    def test_recorded_v1_capability_reuse_requires_the_same_scientific_definition(self):
        from msplatform.io.manifest_records import file_record

        capability = dict(capability_id='multipole_exit_state_comparison_v1',
                          series_count=dict(minimum=2,maximum=10),
                          allowed_parameters=dict(bin_count=dict(type='integer',minimum=12,maximum=64,default=24)))
        with tempfile.TemporaryDirectory() as temporary:
            run = Path(temporary)
            source = run / "inputs" / "analysis_capabilities.json"
            source.parent.mkdir()
            historic = dict(capability, consumer=dict(analysis_module="msplatform.workflows.rf_campaign_analysis",
                plot_module="msplatform.workflows.rf_exit_state_plot"))
            def bound():
                source.write_text(json.dumps(dict(schema_version=1,
                    role="multipole_campaign_analysis_capability_catalog", capabilities=[historic])), encoding="utf-8")
                record = file_record(source)
                return dict(inputs=dict(analysis_capability_catalog=record)), record["sha256"]

            manifest, digest = bound()
            original = source.read_bytes()
            self.assertTrue(matches_recorded_analysis_capability(manifest, run,
                recorded_sha256=digest, capability=capability))
            self.assertEqual(source.read_bytes(), original)
            historic["series_count"] = dict(minimum=4, maximum=8)
            changed, changed_digest = bound()
            self.assertFalse(matches_recorded_analysis_capability(changed, run,
                recorded_sha256=changed_digest, capability=capability))
            with self.assertRaises((AssertionError, ValueError)):
                matches_recorded_analysis_capability(manifest, run, recorded_sha256=digest, capability=capability)

    def test_series_labels_reject_before_loading_recorded_sources(self) -> None:
        invalid = (
            ([], 'baseline', 'must not be empty'),
            ([('same', Path('one')), ('same', Path('two'))], 'same', 'unique'),
            ([('present', Path('one'))], 'absent', 'baseline label is absent'),
        )
        with patch.object(rf_series_comparison, 'run_data', side_effect=AssertionError('unexpected source read')):
            for entries, baseline, message in invalid:
                with self.subTest(entries=entries), self.assertRaisesRegex(ValueError, message):
                    rf_series_comparison.analyze_series(entries, baseline)

    def test_unsupported_mode_rejects_before_loading_recorded_source(self) -> None:
        with patch.object(rf_series_comparison, 'run_data', side_effect=AssertionError('unexpected source read')):
            with self.assertRaisesRegex(ValueError, 'unsupported recorded comparison mode'):
                rf_series_comparison.analyze([('family', 'unsupported', 'label', Path('unread.json'))])

    def test_source_binding_fails_closed_on_state_hash_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            run_dir = Path(directory)
            state = run_dir / "canonical_particle_state.csv"
            state.write_text("particle_id,event,status\n1,source,alive\n", encoding="utf-8")
            state_sha = hashlib.sha256(state.read_bytes()).hexdigest().upper()
            figure_path = run_dir / "exit_state_diagnostics.json"
            figure = {
                "role": "multipole_exit_state_figure_manifest",
                "series": [
                    {
                        "run_id": "run-1",
                        "canonical_state": {"path": str(state), "sha256": state_sha},
                    }
                ],
            }
            figure_path.write_text(json.dumps(figure), encoding="utf-8")
            config_path = run_dir / "run_config.json"
            config_path.write_text(
                json.dumps(
                    {
                        "provenance": {
                            "runtime_selection_kind": "campaign_experiment",
                            "campaign_id": "campaign-1",
                            "campaign_sha256": "A" * 64,
                            "experiment_id": "experiment-1",
                        },
                        "parameters": {"experiment_id": "experiment-1"},
                    }
                ),
                encoding="utf-8",
            )
            manifest_path = run_dir / "run_manifest.json"
            manifest_path.write_text(
                json.dumps(
                    {
                        "role": "simulation_run_manifest",
                        "run_config": {"path": str(config_path)},
                        "outputs": [
                            {"path": str(figure_path)},
                            {"path": str(state)},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            row = {
                "experiment_id": "experiment-1",
                "project_id": "project-1",
                "authorized_run_id": "run-1",
            }
            capability = {
                "input_roles": {
                    "source_run_manifest": "simulation_run_manifest",
                    "source_figure_manifest": "multipole_exit_state_figure_manifest",
                }
            }
            status_row = {"status": "SUCCESS", "manifest": str(manifest_path)}
            ready = read_comparison_source(
                status_row,
                row,
                capability,
                campaign_id="campaign-1",
                campaign_sha256="A" * 64,
            )
            self.assertEqual(ready[0], "READY")
            figure["series"][0]["canonical_state"]["sha256"] = "B" * 64
            figure_path.write_text(json.dumps(figure), encoding="utf-8")
            failed = read_comparison_source(
                status_row,
                row,
                capability,
                campaign_id="campaign-1",
                campaign_sha256="A" * 64,
            )
            self.assertEqual(failed[:2], ("FAILED", "source state SHA-256 differs"))

    def test_pair_reports_segmented_minus_no_acceleration(self) -> None:
        result = compare_pair(arm("p", "left"), arm("p", "right", offset=0.25))
        self.assertAlmostEqual(result["centroid_shift_mm"], 0.25)
        self.assertAlmostEqual(
            result["segmented_minus_no_acceleration"]["mean_energy_eV"], 0.25
        )

    def test_pair_rejects_different_project_or_source(self) -> None:
        with self.assertRaisesRegex(ValueError, "project or particle source"):
            compare_pair(arm("left", "a"), arm("right", "b"))
        changed = arm("left", "b")
        changed["particle_source_sha256"] = "B" * 64
        with self.assertRaisesRegex(ValueError, "project or particle source"):
            compare_pair(arm("left", "a"), changed)

    def test_named_pair_freezes_right_minus_left_direction(self) -> None:
        result = compare_modes(
            arm("p", "noacc"),
            arm("p", "segmented", offset=-0.2),
            left_mode="no_acceleration",
            right_mode="segmented_acceleration",
        )
        self.assertEqual(result["left_mode"], "no_acceleration")
        self.assertEqual(result["right_mode"], "segmented_acceleration")
        self.assertAlmostEqual(
            result["right_minus_left"]["centered_angular_rms_spread_deg"],
            -0.2,
        )

    def test_named_pair_accepts_derived_sources_with_one_frozen_authority(self) -> None:
        baseline = arm("p", "baseline")
        derived = arm("p", "derived")
        baseline["particle_source_authority_sha256"] = "C" * 64
        derived["particle_source_authority_sha256"] = "C" * 64
        derived["particle_source_sha256"] = "B" * 64
        result = compare_modes(
            baseline,
            derived,
            left_mode="no_acceleration",
            right_mode="no_acceleration_5ev",
        )
        self.assertEqual(result["right_mode"], "no_acceleration_5ev")

    def test_variable_series_comparison_and_markdown(self) -> None:
        baseline = arm("p", "baseline")
        candidate = arm("p", "candidate", offset=-0.1)
        comparison = compare_to_baseline(baseline, candidate)
        self.assertAlmostEqual(comparison["centroid_shift_mm"], 0.1)
        self.assertAlmostEqual(
            comparison["candidate_minus_baseline"][
                "centered_angular_rms_spread_deg"
            ],
            -0.1,
        )
        document = {
            "baseline_label": "P0",
            "series": [{"label": "P0", **baseline}],
            "comparisons": {},
            "claim_limit": "descriptive only",
        }
        report = series_markdown_report(document)
        self.assertIn("P0", report)
        self.assertIn("descriptive only", report)


if __name__ == "__main__":
    unittest.main()
