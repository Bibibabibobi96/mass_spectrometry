from __future__ import annotations

import unittest
from unittest.mock import patch
import tempfile
from pathlib import Path
import json

from msplatform.analysis.particles.rf_source_comparison import require_equal_identity as _require_equal_identity
from msplatform.results.rf_source_comparison import _verify_success_manifest
from msplatform.io.manifest_records import file_record
from msplatform.applications.rf_source_comparison import (
    _source_distribution,
    analyze_source_models,
    markdown_report,
)


def arm(authority: str, *, source_ids: list[int] | None = None) -> dict:
    return {
        "identity": {
            "project_id": "rf_multipole_ion_optics", "solver": "SIMION",
            "design_profile_id": "octupole_no_acceleration_full_length", "physical_resolved_design_sha256": "D" * 64,
            "numerics": {"cell_mm_xyz": {"x": 0.15, "y": 0.15, "z": 0.2}},
            "terminal_fingerprint_sha256": "T" * 64, "source_particle_ids": source_ids or [1, 2],
            "source_particle_count": len(source_ids or [1, 2]), "particle_source_authority_sha256": authority,
        },
        "summary": {
            "transmission": 0.5, "centroid_x_mm": 0.0, "centroid_y_mm": 0.0,
            "centered_spatial_rms_spread_mm": 0.3, "mean_direction_tilt_deg": 1.0,
            "centered_angular_rms_spread_deg": 2.0, "mean_energy_eV": 2.0,
            "centered_rms_energy_spread_eV": 0.1, "mean_elapsed_time_us": 40.0,
            "centered_rms_elapsed_time_spread_us": 0.2, "p95_radius_mm": 1.0,
            "p99_radius_mm": 1.1, "p95_divergence_deg": 4.0, "p99_divergence_deg": 4.5,
        },
        "loss_census": {"available": True, "lost_particle_count": 1, "classified_particle_count": 1,
                         "unclassified_particle_count": 0, "by_terminal_reason": {"rod": 1}},
        "resource_metrics": {"wall_clock_seconds": 10.0, "peak_process_tree_working_set_bytes": 100.0,
                             "peak_run_directory_bytes": 200.0, "final_retained_bytes": 20.0},
        "source_distribution": {
            "particle_count": 2, "birth_time_min_s": 0.0, "birth_time_max_s": 0.0,
            "z_min_mm": -1.0, "z_max_mm": 1.0, "z_mean_mm": 0.0,
            "z_rms_spread_mm": 0.5, "radial_rms_mm": 0.2, "radial_max_mm": 0.3,
            "vz_mean_m_s": 2000.0, "vz_rms_spread_m_s": 10.0,
            "kinetic_energy_mean_eV": 10.0, "kinetic_energy_rms_spread_eV": 0.5,
            "z_vz_pearson_correlation": 0.0, "z_vz_linear_slope_m_s_per_mm": 0.0,
        },
        "label": "unused", "manifest_path": "fixture",
    }


class SourceModelComparisonTests(unittest.TestCase):
    def test_source_manifest_verifies_records_and_rejects_tamper(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = root / 'run_config.json'; config.write_text('{}', encoding='utf8')
            source = root / 'source.csv'; source.write_text('particle_id\n1\n', encoding='utf8')
            output = root / 'output.csv'; output.write_text('particle_id\n1\n', encoding='utf8')
            manifest = root / 'run_manifest.json'
            manifest.write_text(json.dumps({'status':'success', 'run_config':file_record(config),
                'inputs':{'particle_source':file_record(source)}, 'outputs':[file_record(output)]}), encoding='utf8')
            self.assertEqual(_verify_success_manifest(manifest)['status'], 'success')
            source.write_text('particle_id\n2\n', encoding='utf8')
            with self.assertRaises((ValueError, AssertionError)):
                _verify_success_manifest(manifest)

    def test_source_distribution_reports_empirical_axial_phase_space(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.csv"
            source.write_text(
                "particle_id,birth_time_s,x_mm,y_mm,z_mm,vx_m_s,vy_m_s,vz_m_s,mass_amu,charge_state\n"
                "1,0,0,0,-1,0,0,100,100,1\n"
                "2,0,0,0,1,0,0,300,100,1\n",
                encoding="utf-8",
            )
            historic_records = {"inputs": {"particle_source": file_record(source)}}
            with self.assertRaisesRegex(ValueError, "source identity"):
                _source_distribution(historic_records, root)
            distribution = _source_distribution(historic_records, root, historical=True)

            from msplatform.io.release_state_table import RELEASE_STATE_TABLE_FORMAT, write_release_state_table

            parquet = root / "source.parquet"
            source_record = write_release_state_table(parquet, [
                dict(particle_id=pid, birth_time_s=0.0, x_mm=0.0, y_mm=0.0, z_mm=z,
                     vx_m_s=0.0, vy_m_s=0.0, vz_m_s=vz, mass_amu=100.0, charge_state=1)
                for pid, z, vz in ((1, -1.0, 100.0), (2, 1.0, 300.0))
            ])
            metadata = root / "source_metadata.json"
            metadata.write_text(json.dumps(dict(source_sha256=source_record["sha256"],
                source_storage_format=RELEASE_STATE_TABLE_FORMAT)), encoding="utf-8")
            current = {"inputs": {"particle_source": file_record(parquet),
                                  "particle_source_metadata": file_record(metadata)}}
            self.assertEqual(_source_distribution(current, root), distribution)
            with self.assertRaisesRegex(ValueError, "source identity"):
                _source_distribution({"inputs": {"particle_source": file_record(parquet)}}, root, historical=True)
            source.write_bytes(source.read_bytes().replace(b"300", b"299"))
            with self.assertRaisesRegex(AssertionError, "SHA-256"):
                _source_distribution(historic_records, root, historical=True)
        self.assertEqual(distribution["particle_count"], 2)
        self.assertEqual(distribution["birth_time_min_s"], distribution["birth_time_max_s"])
        self.assertAlmostEqual(distribution["z_vz_pearson_correlation"], 1.0)
        self.assertAlmostEqual(distribution["z_vz_linear_slope_m_s_per_mm"], 100.0)
        self.assertGreater(distribution["kinetic_energy_mean_eV"], 0.0)

    def test_identity_allows_only_different_source_authorities(self) -> None:
        _require_equal_identity(arm("A" * 64), arm("B" * 64))
        with self.assertRaisesRegex(ValueError, "source authorities"):
            _require_equal_identity(arm("A" * 64), arm("A" * 64))

    def test_identity_rejects_changed_particle_cohort(self) -> None:
        with self.assertRaisesRegex(ValueError, "source_particle_ids"):
            _require_equal_identity(arm("A" * 64), arm("B" * 64, source_ids=[1, 3]))

    def test_identity_rejects_changed_solver_numerics(self) -> None:
        candidate = arm("B" * 64)
        candidate["identity"]["numerics"]["cell_mm_xyz"]["x"] = 0.2
        with self.assertRaisesRegex(ValueError, "numerics"):
            _require_equal_identity(arm("A" * 64), candidate)

    def test_analysis_reports_deltas_resource_and_markdown(self) -> None:
        baseline, candidate = arm("A" * 64), arm("B" * 64)
        candidate["summary"] = {**candidate["summary"], "transmission": 0.75, "mean_elapsed_time_us": 42.0}
        candidate["resource_metrics"] = {**candidate["resource_metrics"], "wall_clock_seconds": 12.5}
        with patch("msplatform.applications.rf_source_comparison._arm", side_effect=[baseline, candidate]):
            document = analyze_source_models(__import__("pathlib").Path("baseline"), __import__("pathlib").Path("candidate"))
        self.assertAlmostEqual(document["candidate_minus_baseline"]["transport_exit_metrics"]["transmission"], 0.25)
        self.assertAlmostEqual(document["candidate_minus_baseline"]["resource_metrics"]["wall_clock_seconds"], 2.5)
        self.assertIn("墙钟时间", markdown_report(document))
        self.assertIn("z–vz Pearson r", markdown_report(document))




if __name__ == "__main__":
    unittest.main()
