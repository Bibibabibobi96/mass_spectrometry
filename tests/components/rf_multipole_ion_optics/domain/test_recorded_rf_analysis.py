from __future__ import annotations

from pathlib import Path
import unittest
from unittest.mock import patch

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
