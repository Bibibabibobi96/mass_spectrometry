"""Retained SFI checkpoint statistics independent of withdrawn local frontend."""
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import pandas as pd
import pyarrow.parquet as pq
from msplatform.analysis.flight_checkpoint_diagnostics import (
    _checkpoint_distribution_summary, write_checkpoint_evolution_outputs,
)


class SingleReflectionCheckpointTests(unittest.TestCase):
    def test_retired_snapshot_renderer_is_not_an_analysis_entry(self):
        self.assertIsNone(importlib.util.find_spec("msplatform.analysis.flight_snapshot_figures"))

    def test_recorded_checkpoint_keeps_mother_coordinates_and_axis(self):
        rows=pd.DataFrame([dict(x_mm=2.,y_mm=4.,z_mm=6.,vx_mm_per_us=1.,vy_mm_per_us=2.,vz_mm_per_us=3.),
                           dict(x_mm=4.,y_mm=8.,z_mm=10.,vx_mm_per_us=1.,vy_mm_per_us=2.,vz_mm_per_us=3.)])
        result=_checkpoint_distribution_summary(rows,'pre_pulse_state',frame_id='oatof_global_cartesian',propagation_axis='x')
        self.assertEqual(result['particle_count'],2)
        self.assertEqual(result['local_propagation_axis'],'x')
        self.assertEqual(result['space_mm']['x']['mean'],3.)
        self.assertEqual(result['space_mm']['y']['mean'],6.)
        self.assertEqual(result['space_mm']['z']['mean'],8.)


    def test_checkpoint_output_is_typed_and_does_not_replace_recorded_input(self):
        points = pd.DataFrame([
            dict(event="local_accelerator_exit", particle_id=7, x_mm=1., y_mm=2., z_mm=3.,
                 vx_mm_per_us=1., vy_mm_per_us=2., vz_mm_per_us=3., instrument_time_us=1.),
            dict(event="local_accelerator_exit", particle_id=3, x_mm=2., y_mm=4., z_mm=5.,
                 vx_mm_per_us=1., vy_mm_per_us=2., vz_mm_per_us=4., instrument_time_us=1.5),
            dict(event="detector_crossing", particle_id=7, x_mm=3., y_mm=6., z_mm=7.,
                 instrument_time_us=2.),
        ])
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            original = root / "history.csv"
            points.to_csv(original, index=False)
            unchanged = original.read_bytes()
            modern = root / "current.parquet"
            points.to_parquet(modern, index=False)
            with self.assertRaisesRegex(ValueError, "require a .parquet"):
                write_checkpoint_evolution_outputs(original, root / "bad.png", root / "bad.json", root / "bad.csv")
            self.assertFalse(any(root.glob("bad.*")))
            with self.assertRaisesRegex(ValueError, "input must be Parquet"):
                write_checkpoint_evolution_outputs(original, root / "bad.png", root / "bad.json", root / "bad.parquet")
            self.assertFalse(any(root.glob("bad.*")))
            out = root / "current"
            table = out / "metrics.parquet"
            metadata = out / "metrics.json"
            figure = out / "metrics.png"
            write_checkpoint_evolution_outputs(modern, figure, metadata, table)
            arrow = pq.read_table(table)
            self.assertEqual(len(arrow.schema), 37)
            self.assertEqual(arrow.schema.metadata[b"role"], b"checkpoint_evolution_metrics")
            self.assertEqual(str(arrow.schema.field("particle_count").type), "int64")
            self.assertEqual(str(arrow.schema.field("angle_p95_deg").type), "double")
            rows = arrow.to_pylist()
            self.assertEqual([row["event"] for row in rows], ["local_accelerator_exit", "detector_crossing"])
            self.assertEqual([row["particle_count"] for row in rows], [2, 1])
            self.assertIsNone(rows[1]["angle_p95_deg"])
            self.assertEqual(rows[1]["sigma_t_ns"], 0.0)
            self.assertEqual(set(item.name for item in out.iterdir()), {"metrics.parquet", "metrics.json", "metrics.png"})
            summary = json.loads(metadata.read_bytes())
            self.assertEqual(summary["exit_phase_portrait"]["particle_ids"], [7, 3])
            self.assertEqual(summary["data"], str(table))
            self.assertFalse(summary["selection_uses_detector_outcome"])
            self.assertTrue(figure.read_bytes().startswith(b"\x89PNG"))
            with self.assertRaises(FileExistsError):
                write_checkpoint_evolution_outputs(modern, root / "bad.png", root / "bad.json", table)
            self.assertFalse(any(root.glob("bad.*")))
            self.assertEqual(original.read_bytes(), unchanged)


if __name__=='__main__':unittest.main()
