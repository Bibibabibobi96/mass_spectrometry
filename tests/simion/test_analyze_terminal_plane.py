from __future__ import annotations

import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from msplatform.analysis.terminal_plane import analyze_terminal_plane, main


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

    def test_sparse_census_preserves_native_order_and_dense_cli_metrics(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dense, sparse = root / "dense.csv", root / "sparse.csv"
            rows = ["10,1,0,5,0,0,1,1", "11,0,0,2,0,0,0,3", "12,-2,0,5,0,0,1,1"]
            for path, ids in ((dense, (1, 2, 3)), (sparse, (101, 7, 88))):
                path.write_text(HEADER + "".join(f"{pid},{row}\n" for pid, row in zip(ids, rows, strict=True)),
                                encoding="utf-8")
            args = dict(source_count=3, pass_code=1, axis_center_x_mm=0., axis_center_y_mm=0.)
            metrics, transmitted = analyze_terminal_plane(sparse, **args, source_particle_ids=(7, 88, 101))
            self.assertEqual([row["ion_number"] for row in transmitted], ["101", "88"])
            for ids in (None, (7, 7, 101), (7, 88, 102), (True, 88, 101)):
                with self.subTest(ids=ids), self.assertRaisesRegex(ValueError, "particle identities"):
                    analyze_terminal_plane(sparse, **args, source_particle_ids=ids)
            report, output = root / "metrics.json", root / "transmitted.csv"
            with patch.object(sys, "argv", ["terminal-plane", "--final-state", str(dense), "--source-count", "3",
                "--pass-code", "1", "--axis-center-x-mm", "0", "--axis-center-y-mm", "0", "--output", str(report),
                "--transmitted-output", str(output)]):
                self.assertEqual(main(), 0)
            self.assertEqual(json.loads(report.read_bytes()), metrics)
            with output.open(encoding="utf-8", newline="") as stream:
                self.assertEqual([row["ion_number"] for row in csv.DictReader(stream)], ["1", "3"])


if __name__ == "__main__":
    unittest.main()
