"""One typed source-bin table, strict identities and explicit external CSV export."""
import io
import json
from pathlib import Path
import tempfile
import unittest
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from msplatform.io.manifest_records import file_record
from msplatform.applications.results_export import export_csv
from msplatform.results.peak_spectrum import write_source_mapping_bins, read_source_mapping_bins


class SourceMappingBinProductTests(unittest.TestCase):
    def report(self, publication, reference):
        path = publication / "metrics.json"
        path.write_text(json.dumps({"source_mapping_bin_product": reference}), encoding="utf-8")
        return path

    def arrays(self):
        return dict(z_bin_center_mm=np.array([-.75, -.25, .25, .75]),
                    z_bin_particle_count=np.array([0, 1, 3, 5], dtype=np.int64),
                    z_bin_mean_tof_us=np.array([np.nan, 70.123456789, 70.2, 70.3]),
                    z_bin_std_tof_ns=np.array([np.nan, np.nan, .1, .2]))

    def test_exact_typed_values_nan_meanings_and_original_csv_bytes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); publication = root/'publication'; publication.mkdir()
            arrays = self.arrays()
            reference = write_source_mapping_bins(publication, arrays)
            table = read_source_mapping_bins(publication, reference)
            for name, source in zip(table.column_names, arrays.values(), strict=True):
                np.testing.assert_array_equal(table[name].to_numpy(), source)
                self.assertEqual(table[name].null_count, 0)
                self.assertEqual(table[name].type, pa.int64() if name == 'particle_count' else pa.float64())
            self.assertEqual(list(publication.iterdir()), [publication/'source_mapping_bins.parquet'])
            expected = io.StringIO(newline='')
            pd.DataFrame(dict(zip(table.column_names, arrays.values(), strict=True))).to_csv(
                expected, index=False, lineterminator="\r\n")
            report = self.report(publication, reference)
            output = Path(export_csv("oa-source-bins", report, root/'bins.csv')["path"])
            self.assertEqual(output.read_bytes(), expected.getvalue().encode())
            with self.assertRaises(FileExistsError):
                export_csv("oa-source-bins", report, output)
            with self.assertRaisesRegex(ValueError, 'outside'):
                export_csv("oa-source-bins", report, publication/'bins.csv')

    def test_bad_values_and_counts_do_not_publish(self):
        for change in (dict(z_bin_particle_count=np.array([0., 1., 3., 5.])),
                       dict(z_bin_particle_count=np.array([0, -1, 3, 5])),
                       dict(z_bin_std_tof_ns=np.array([0., np.nan, .1, .2])),
                       dict(z_bin_mean_tof_us=np.array([np.nan, np.inf, 70., 71.]))):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                with self.assertRaises(ValueError):
                    write_source_mapping_bins(root, dict(self.arrays(), **change))
                self.assertEqual(list(root.iterdir()), [])

    def test_hash_rows_kind_schema_and_units_refuse_before_export(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); publication = root/'publication'; publication.mkdir()
            reference = write_source_mapping_bins(publication, self.arrays())
            for change in (dict(rows=3), dict(schema_version=True), dict(kind='legacy_csv'), dict(sha256='0'*64)):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    read_source_mapping_bins(publication, dict(reference, **change))
            path = publication/reference['path']; table = pq.read_table(path)
            metadata = json.loads(table.schema.metadata[b'msplatform']); metadata['units']['mean_tof_us'] = 'ns'
            pq.write_table(table.replace_schema_metadata({b'msplatform': json.dumps(metadata).encode()}), path)
            rebound = dict(reference, **file_record(path, recorded_path=Path(path.name)))
            with self.assertRaisesRegex(ValueError, 'units'):
                export_csv("oa-source-bins", self.report(publication, rebound), root/'bad.csv')
            self.assertFalse((root/'bad.csv').exists())

    def test_external_hardlink_cannot_overwrite_canonical_product(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); publication = root/'publication'; publication.mkdir()
            reference = write_source_mapping_bins(publication, self.arrays())
            path = publication/reference['path']; before = path.read_bytes()
            alias = root/'alias.csv'; alias.hardlink_to(path)
            with self.assertRaises(FileExistsError):
                export_csv("oa-source-bins", self.report(publication, reference), alias)
            self.assertEqual(path.read_bytes(), before)
