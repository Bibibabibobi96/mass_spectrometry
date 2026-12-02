"""One typed comparison table with exact keys, units and selected raw evidence."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.analysis.vector_comparison import compare_vector_field_samples
from msplatform.io.manifest_records import file_record
from msplatform.results.vector_field_comparison import read_vector_field_comparison, write_vector_field_comparison


class VectorFieldComparisonProductTests(unittest.TestCase):
    def product(self, root):
        left = pd.DataFrame(dict(point_id=[9007199254740993, 9223372036854775807],
            x_mm=[np.nextafter(1., 2.), 2.], y_mm=[0., 0.], z_mm=[3., 4.],
            Ex_V_per_m=[1., 2.], Ey_V_per_m=[3., 4.], Ez_V_per_m=[5., 6.]))
        right = left.copy()
        right["Ez_V_per_m"] += .125
        records = {}
        for label, frame in (("COMSOL", left), ("SIMION", right)):
            source = root / (label + ".csv")
            frame.to_csv(source, index=False)
            records[label] = file_record(source)
        merged, metrics = compare_vector_field_samples(left, right)
        reference = write_vector_field_comparison(root, merged, sample_contract=metrics["sample_contract"],
                                                  source_records=records)
        return reference, merged, records

    def test_exact_int64_binary64_projection_and_raw_inputs_unchanged(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            reference, merged, records = self.product(root)
            before = {Path(value["path"]): Path(value["path"]).read_bytes() for value in records.values()}
            table = read_vector_field_comparison(root, reference)
            self.assertEqual(table["point_id"].type, pa.int64())
            self.assertEqual(table["point_id"].to_pylist(), merged.point_id.tolist())
            for name in merged.columns[1:]:
                self.assertEqual(table[name].type, pa.float64())
                np.testing.assert_array_equal(table[name].to_numpy(), merged[name].to_numpy())
            metadata = json.loads(table.schema.metadata[b"msplatform"])
            self.assertEqual(metadata["units"]["x_mm"], "mm")
            self.assertEqual(metadata["units"]["Ex_V_per_m_COMSOL"], "V/m")
            self.assertIsNone(metadata["time_reference"])
            self.assertEqual(read_vector_field_comparison(root, reference, columns=["point_id"]).column_names, ["point_id"])
            self.assertFalse((root / "accelerator_vector_field_comparison.csv").exists())
            self.assertEqual(before, {path: path.read_bytes() for path in before})
            with (root / reference["path"]).open("ab") as stream:
                stream.write(b"tampered")
            with self.assertRaises((ValueError, AssertionError)):
                read_vector_field_comparison(root, reference)

    def test_rehashed_wrong_versions_units_contract_and_claim_are_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            reference, _, _ = self.product(root)
            path = root / reference["path"]
            table = pq.read_table(path)
            original = json.loads(table.schema.metadata[b"msplatform"])
            for change in (lambda h: h.update(schema_version=True), lambda h: h.update(schema_version=2),
                           lambda h: h.update(sample_contract="trajectory"),
                           lambda h: h["units"].update(x_mm="m"),
                           lambda h: h.update(time_reference={"kind": "verified_birth"}),
                           lambda h: h.update(claim_scope="qualified_equivalent")):
                header = deepcopy(original)
                change(header)
                metadata = dict(table.schema.metadata)
                metadata[b"msplatform"] = json.dumps(header).encode()
                pq.write_table(table.replace_schema_metadata(metadata), path)
                forged = dict(reference, **file_record(path, recorded_path=Path(path.name)))
                with self.assertRaises(ValueError):
                    read_vector_field_comparison(root, forged)

    def test_old_cli_is_not_retained_as_analysis_alias(self):
        from importlib.util import find_spec
        self.assertIsNone(find_spec("msplatform.analysis.vector_field_samples"))
