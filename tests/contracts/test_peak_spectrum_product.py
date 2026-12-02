"""Lossless typed spectrum grids, column projection and payload identity."""
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np
import pyarrow as pa

from msplatform.analysis.peak_metrics import AnalysisSettings, compute_nominal_mass_peak_metrics
from msplatform.results.peak_spectrum import read_peak_spectrum, write_peak_spectrum


class PeakSpectrumProductTests(unittest.TestCase):
    def test_all_six_columns_preserve_original_arrays_and_units_without_mirror(self):
        metrics, spectra = compute_nominal_mass_peak_metrics(
            np.array([70.0000, 70.0001, 70.0003]), 524., AnalysisSettings(grid_points=101))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            reference = write_peak_spectrum(root, spectra, analysis_metadata=metrics["analysis_metadata"])
            self.assertEqual(reference["schema_version"], 1)
            table = read_peak_spectrum(root, reference)
            sources = ["time_grid_us", "time_density", "time_density_normalized",
                       "mass_grid_Da", "mass_density", "mass_density_normalized"]
            for name, source in zip(table.column_names, sources, strict=True):
                self.assertEqual(table[name].type, pa.float64())
                self.assertEqual(table[name].null_count, 0)
                np.testing.assert_array_equal(table[name].to_numpy(), spectra[source])
            metadata = json.loads(table.schema.metadata[b"msplatform"])
            self.assertEqual(metadata["units"]["tof_density"], "1/us")
            self.assertEqual(metadata["units"]["mass_density"], "1/Da")
            self.assertEqual(metadata["analysis_metadata"], metrics["analysis_metadata"])
            self.assertEqual(read_peak_spectrum(root, reference, columns=["mass_grid_Da"]).column_names,
                             ["mass_grid_Da"])
            self.assertEqual([path.name for path in root.iterdir()], ["spectra.parquet"])
            with (root / "spectra.parquet").open("ab") as stream:
                stream.write(b"changed")
            with self.assertRaises((ValueError, AssertionError)):
                read_peak_spectrum(root, reference)

    def test_nonfinite_or_mismatched_grids_are_not_written_as_a_valid_product(self):
        metrics, spectra = compute_nominal_mass_peak_metrics(np.array([1., 2., 3.]), 10.)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with self.assertRaises(ValueError):
                write_peak_spectrum(root, dict(spectra, time_grid_us=np.array([np.nan])),
                                    analysis_metadata=metrics["analysis_metadata"])
            self.assertFalse((root / "spectra.parquet").exists())
            with self.assertRaises(ValueError):
                write_peak_spectrum(root, dict(spectra, time_grid_us=spectra["time_grid_us"][:3]),
                                    analysis_metadata=metrics["analysis_metadata"])
            self.assertFalse((root / "spectra.parquet").exists())
