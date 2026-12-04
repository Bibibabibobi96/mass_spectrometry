"""Retained residual samples use the current independent static analysis contract."""
import csv
import math
import tempfile
import unittest
from importlib import import_module
from pathlib import Path

import pandas as pd
from msplatform.analysis.field_comparison import compare_static_field_samples
from msplatform.contracts.rigid_transform import RigidTransform


class FieldComparisonTests(unittest.TestCase):
    def test_retired_module_has_no_import_entry(self):
        retired = "msplatform.backends.simion.field_comparison"
        with self.assertRaises(ModuleNotFoundError) as error:
            import_module(retired)
        self.assertTrue(error.exception.name == retired or retired.startswith(error.exception.name + "."))

    def _write(self, path, rows):
        with path.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.writer(stream)
            writer.writerow(("name", "z_mm", "delta_potential_V", "delta_ex_V_per_mm",
                "delta_ey_V_per_mm", "delta_ez_V_per_mm"))
            writer.writerows(rows)

    def compare_residual_samples(self, path):
        # This is the original software residual fixture, not a declared field
        # producer. Convert its documented V/mm explicitly to current V/m.
        values = pd.read_csv(path).rename(columns=dict(name="point_id", delta_potential_V="potential_V",
            delta_ex_V_per_mm="Ex_V_per_m",delta_ey_V_per_mm="Ey_V_per_m",delta_ez_V_per_mm="Ez_V_per_m"))
        values["x_mm"],values["y_mm"],values["status"] = 0.,0.,"valid"
        reference = values.copy()
        for column in ("Ex_V_per_m","Ey_V_per_m","Ez_V_per_m"):
            if column in values:
                values[column] *= 1000.
                reference[column] = 0.
        if "potential_V" in reference:
            reference["potential_V"] = 0.
        metadata = dict(source={"software_fixture":"residual_pair"},bvp={"fixture":"same_grounded_pair"},
            frame_id="world",units={"length":"mm","electric_field":"V/m","potential":"V"},potential_reference="ground")
        identity = RigidTransform.identity("world")
        return compare_static_field_samples(reference,values,reference_metadata=metadata,candidate_metadata=metadata,
            reference_transform=identity,candidate_transform=identity,coordinate_tolerance_mm=0.)

    def test_reads_finite_rows_and_computes_complete_residual_metrics(self):
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw)/"comparison.csv"
            self._write(path,[("a",1,3,4,0,0),("b",2,-1,0,0,0)])
            result = self.compare_residual_samples(path)
            metrics = result["metrics"]
            self.assertEqual(result["paired_valid_count"],2)
            self.assertEqual(metrics["potential"]["maximum_absolute_difference_V"],3.)
            self.assertAlmostEqual(metrics["potential"]["rms_difference_V"],math.sqrt(5.))
            self.assertEqual(metrics["field_vector"]["maximum_difference_V_per_m"],4000.)
            expected = math.sqrt(8.)*1000.
            for actual in (metrics["field_vector"]["rms_difference_V_per_m"],
                           metrics["field_components"]["Ex"]["difference_rms_V_per_m"]):
                self.assertLessEqual(abs(actual-expected), 2*math.ulp(expected))
            for axis in ("Ey","Ez"):
                self.assertEqual(metrics["field_components"][axis]["difference_rms_V_per_m"],0.)

    def test_rejects_missing_columns_nonfinite_values_and_empty_metrics(self):
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw);missing=root/"missing.csv"
            missing.write_text("name,delta_potential_V\na,1\n",encoding="utf-8")
            with self.assertRaisesRegex(ValueError,"missing required fields"):
                self.compare_residual_samples(missing)
            nonfinite=root/"nonfinite.csv"
            self._write(nonfinite,[("a",1,"nan",0,0,0)])
            with self.assertRaisesRegex(ValueError,"finite"):
                self.compare_residual_samples(nonfinite)
            empty=root/"empty.csv";self._write(empty,[])
            with self.assertRaisesRegex(ValueError,"empty"):
                self.compare_residual_samples(empty)
