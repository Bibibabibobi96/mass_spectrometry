from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from msplatform.analysis.terminal_plane import analyze_terminal_plane


HEADER = "ion_number,time_us,x_mm,y_mm,z_mm,vx_mm_per_us,vy_mm_per_us,vz_mm_per_us,splat\n"


class TerminalPlaneAnalysisTests(unittest.TestCase):
    def test_transmission_and_spatial_distribution(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "final.csv"
            path.write_text(
                HEADER
                + "1,10,1,0,5,0,0,1,1\n"
                + "2,11,-1,0,5,0,0,1,1\n"
                + "3,12,0,0,2,0,0,0,2\n",
                encoding="utf-8",
            )
            metrics, transmitted = analyze_terminal_plane(
                path, source_count=3, pass_code=1,
                axis_center_x_mm=0.0, axis_center_y_mm=0.0,
            )
        self.assertEqual(metrics["transmitted_count"], 2)
        self.assertAlmostEqual(metrics["transmission_fraction"], 2 / 3)
        self.assertEqual(metrics["terminal_code_counts"], {"1": 2, "2": 1})
        self.assertEqual(metrics["transmitted_spatial_distribution"]["rms_radius_mm"], 1.0)
        self.assertEqual(len(transmitted), 2)

    def test_zero_transmission_is_a_valid_measured_result(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "final.csv"
            path.write_text(HEADER + "1,10,0,0,2,0,0,0,0\n", encoding="utf-8")
            metrics, _ = analyze_terminal_plane(
                path, source_count=1, pass_code=1,
                axis_center_x_mm=0.0, axis_center_y_mm=0.0,
            )
        self.assertEqual(metrics["transmission_fraction"], 0.0)
        self.assertIsNone(metrics["transmitted_spatial_distribution"])

    def test_incomplete_census_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "final.csv"
            path.write_text(HEADER + "1,10,0,0,2,0,0,0,1\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "census"):
                analyze_terminal_plane(
                    path, source_count=2, pass_code=1,
                    axis_center_x_mm=0.0, axis_center_y_mm=0.0,
                )

    def test_explicit_sparse_cohort_preserves_transmitted_ids_and_native_order(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dense, sparse = root / "dense.csv", root / "sparse.csv"
            payloads = ["10,1,0,5,0,0,1,1", "11,0,0,2,0,0,0,3", "12,-2,0,5,0,0,1,1"]
            for path, ids in ((dense, (1, 2, 3)), (sparse, (101, 7, 88))):
                path.write_text(HEADER + "".join(f"{pid},{row}\n"
                    for pid, row in zip(ids, payloads, strict=True)), encoding="utf-8")
            arguments = dict(source_count=3, pass_code=1, axis_center_x_mm=0.0, axis_center_y_mm=0.0)
            metrics, rows = analyze_terminal_plane(sparse, source_particle_ids=[7, 88, 101], **arguments)
            dense_metrics, dense_rows = analyze_terminal_plane(dense, **arguments)
            self.assertEqual(metrics, dense_metrics)
            self.assertEqual([row["ion_number"] for row in rows], ["101", "88"])
            self.assertEqual([row["ion_number"] for row in dense_rows], ["1", "3"])
            for ids in (None, [7, 88, 102], [7, 7, 101], [7, 88], [True, 88, 101]):
                with self.subTest(ids=ids), self.assertRaisesRegex(ValueError, "particle identities"):
                    analyze_terminal_plane(sparse, source_particle_ids=ids, **arguments)
            sparse.write_text(HEADER + "".join(f"7,{row}\n" for row in payloads), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "original source cohort"):
                analyze_terminal_plane(sparse, source_particle_ids=[7, 88, 101], **arguments)


if __name__ == "__main__":
    unittest.main()
