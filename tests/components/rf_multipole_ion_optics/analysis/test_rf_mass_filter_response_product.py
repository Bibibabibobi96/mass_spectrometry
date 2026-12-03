"""One typed native response and scalar-only report, with immutable metadata negatives."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.applications import rf_mass_filter_evaluation as app
from msplatform.io.manifest_records import file_record
from msplatform.results import rf_mass_filter_response as product
from tests.components.rf_multipole_ion_optics.analysis.test_comsol_mass_filter_evaluation import recorded_scan
from tests.components.rf_multipole_ion_optics.analysis.test_simion_mass_filter_evaluation import recorded_simion_scan


class RFMassFilterResponseProductTests(unittest.TestCase):
    def test_native_producers_have_one_table_scalar_report_and_original_science(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for solver in ('COMSOL', 'SIMION'):
                for passed in (True, False):
                    case = root/(solver+str(passed))
                    results = case/'results'
                    results.mkdir(parents=True)
                    table = results/product.FILENAMES[solver]
                    report_path = results/'metrics.json'
                    if solver == 'COMSOL':
                        scan, mode, _ = recorded_scan(case/'inputs', transmitted=passed)
                        rows, original = app.analyze_comsol_scan(scan, mode)
                        report = app.write_comsol_evaluation(scan, mode, table, report_path)
                    else:
                        paths = recorded_simion_scan(case/'inputs', passed=passed)
                        observed = app.read_simion_scan(*[paths[name] for name in ('state', 'particles', 'baseline', 'mode')])
                        rows = observed['response']
                        original = app.evaluate_simion_response(rows, observed['baseline'], observed['mode'])
                        report = app.write_simion_evaluation(*[paths[name] for name in ('state', 'particles', 'baseline', 'mode')],
                            table, report_path, results/'response.png')
                    self.assertEqual(report['status'], 'PASS' if passed else 'FAIL')
                    self.assertEqual(report['schema_version'], 2)
                    self.assertEqual(report, json.loads(report_path.read_text()))
                    self.assertFalse(list(results.glob('*.csv')))
                    self.assertEqual(product.read_response_reference(results, report['response_samples'], solver=solver), rows)
                    scalar = copy.deepcopy(report)
                    del scalar['response_samples']
                    scalar['schema_version'] = 1
                    for name in ('mass_samples_Th', 'transmission_fraction_samples'):
                        self.assertNotIn(name, scalar['sampled_response_analysis'])
                        scalar['sampled_response_analysis'][name] = original['sampled_response_analysis'][name]
                    self.assertEqual(scalar, original)

    def test_true_int64_counts_and_forged_rehashed_metadata_types_fail_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root/'response.parquet'
            rows = [dict(mass_Th=float(mass), particles=2**53+1, transmitted=2**53+1, transmission_fraction=1.0)
                    for mass in (1, 2, 3)]
            reference = product.write_response_samples(path, rows, solver='COMSOL')
            self.assertEqual(product.read_response_reference(root, reference, solver='COMSOL'), rows)
            original = pq.ParquetFile(path).read()
            metadata = json.loads(original.schema.metadata[b'msplatform'])
            for changed in (dict(metadata, schema_version=True), dict(metadata, schema_version=2),
                            dict(metadata, solver='SIMION'), dict(metadata, grid='unordered'),
                            dict(metadata, units=dict(metadata['units'], mass_Th='Da'))):
                forged = original.replace_schema_metadata({b'msplatform': json.dumps(changed).encode()})
                pq.write_table(forged, path)
                altered = copy.deepcopy(reference)
                altered['file'] = file_record(path, 'required_evidence', recorded_path=Path(path.name))
                with self.subTest(metadata=changed), self.assertRaises(ValueError):
                    product.read_response_reference(root, altered, solver='COMSOL')
            forged = original.set_column(1, pa.field('particles', pa.float64(), nullable=False),
                                         pa.array([float(2**53+1)]*3, type=pa.float64()))
            pq.write_table(forged, path)
            altered['file'] = file_record(path, 'required_evidence', recorded_path=Path(path.name))
            with self.assertRaisesRegex(ValueError, 'types'):
                product.read_response_reference(root, altered, solver='COMSOL')

    def test_reference_version_rowcount_hash_and_path_are_exact(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root/'response.parquet'
            rows = [dict(mass_Th=float(mass), particles=100, transmitted=50, transmission_fraction=.5) for mass in (1, 2, 3)]
            reference = product.write_response_samples(path, rows, solver='SIMION')
            changes = [dict(reference, schema_version=True), dict(reference, schema_version=2),
                       dict(reference, row_count=4), dict(reference, columns=list(reversed(product.COLUMNS))),
                       dict(reference, file=dict(reference['file'], path='../response.parquet')),
                       dict(reference, file=dict(reference['file'], sha256='0'*64))]
            for changed in changes:
                with self.subTest(reference=changed), self.assertRaises((ValueError, AssertionError)):
                    product.read_response_reference(root, changed, solver='SIMION')

    def test_original_simion_plot_failure_keeps_table_and_scalar_evidence(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            paths = recorded_simion_scan(root/'inputs')
            results = root/'results'
            results.mkdir()
            table, report = results/product.FILENAMES['SIMION'], results/'metrics.json'
            with patch.object(app, 'export_response_figure', side_effect=RuntimeError('plot failed')):
                with self.assertRaisesRegex(RuntimeError, 'plot failed'):
                    app.write_simion_evaluation(*[paths[name] for name in ('state', 'particles', 'baseline', 'mode')],
                        table, report, results/'response.png')
            document = json.loads(report.read_text())
            self.assertEqual(len(product.read_response_reference(results, document['response_samples'], solver='SIMION')), 7)
            self.assertFalse((results/'response.png').exists())
            self.assertFalse(list(results.glob('*.csv')))
