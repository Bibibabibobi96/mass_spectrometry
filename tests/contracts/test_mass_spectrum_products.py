"""Current spectrum products preserve numeric data without default mirrors."""
import tempfile
import unittest
from pathlib import Path

import pandas as pd
import pyarrow as pa

from msplatform.results.mass_spectrum import (
    read_mass_spectrum_table, write_mass_spectrum_tables,
)


class MassSpectrumProductsTest(unittest.TestCase):
    def test_typed_projection_exact_ids_and_corrupt_payload_refusal(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            frame = pd.DataFrame({"particle_id": [2**53 + 1, 2**63 - 1],
                                  "tof_us": [1.0000000000000002, 2.],
                                  "hit": [True, False], "species_id": ["a", "b"]})
            refs = write_mass_spectrum_tables(root,
                tables={"particles": frame, "species": frame,
                        "peak_shape_comparisons": frame}, provenance={"inputs": {}})
            table = read_mass_spectrum_table(root, refs["particles"])
            self.assertEqual(table["particle_id"].type, pa.int64())
            self.assertEqual(table["tof_us"].type, pa.float64())
            self.assertEqual(table["particle_id"].to_pylist(), frame.particle_id.tolist())
            self.assertEqual(table["tof_us"].to_pylist(), frame.tof_us.tolist())
            self.assertEqual(read_mass_spectrum_table(root, refs["particles"],
                columns=["particle_id"]).column_names, ["particle_id"])
            self.assertEqual(len(list(root.iterdir())), 3)
            self.assertFalse(list(root.glob("*.csv")))
            with (root / refs["particles"]["path"]).open("ab") as stream:
                stream.write(b"corrupt")
            with self.assertRaises((ValueError, AssertionError)):
                read_mass_spectrum_table(root, refs["particles"])
