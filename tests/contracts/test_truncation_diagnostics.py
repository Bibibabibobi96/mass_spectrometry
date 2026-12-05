"""Software-only direct paired truncation calculation and retired-entry checks."""
import csv
import copy
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.analysis.peak_metrics import AnalysisSettings
from msplatform.analysis.oa_truncation import _family_masks, _evaluate_policy
from msplatform.applications.oa_truncation import calculate_truncation
from msplatform.compute.api import calculate
from msplatform.inputs.oa_truncation import OaTruncationRequest
from msplatform.storage import ArtifactStore
from msplatform.io.file_identity import file_sha256
from msplatform.io.manifest_records import file_record
from msplatform.applications.results_export import export_csv
from msplatform.results.oa_truncation import (read_truncation_metrics,
    write_truncation_metrics, metrics_schema, COLUMNS)


class TruncationDiagnosticsTests(unittest.TestCase):
    def test_explicit_geometry_preserves_science_hashes_and_distinct_outputs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            geometry = root/'geometry.json'
            geometry.write_text(json.dumps({'particle_source': {'center_z_mm': 9.0},
                'coordinate_convention': {'detector_x': 123.0}}), encoding='utf8')
            settings = root/'settings.json'
            settings.write_text(json.dumps({'schema_version': 1, 'role': 'oa_tof_truncation_settings',
                'truncation_diagnostic': {'bootstrap_resamples': 2, 'bootstrap_seed': 7,
                    'energy_windows_ev': [[0, 10]], 'active_radius_limits_mm': [5],
                    'source_z_widths_mm': [2]}}), encoding='utf8')
            left, right = root/'left.csv', root/'right.csv'
            rng = np.random.default_rng(42)
            frame = pd.DataFrame({'particle_id': np.arange(1, 31),
                'tof_us': 70 + rng.normal(0, .001, 30), 'initial_x_mm': 0.,
                'initial_y_mm': 0., 'initial_z_mm': 9., 'initial_energy_eV': 5.,
                'detector_x_mm': 123., 'detector_y_mm': 0., 'Hit': True})
            frame.to_csv(left, index=False); frame.to_csv(right, index=False)
            paths = [left, right, settings, geometry]
            before = {path: path.read_bytes() for path in paths}
            store = ArtifactStore(root/'store')
            request = OaTruncationRequest(left, right, settings, geometry=geometry)
            with patch('msplatform.applications.oa_truncation.AnalysisSettings',
                       return_value=AnalysisSettings(grid_points=501)):
                published = calculate(request, artifact_store=store, budget_bytes=32 * 1024 * 1024)
            output = store.inspect_run(published['store_run_id'])
            self.assertEqual(output, Path(published['store_run_path']))
            result = json.loads((output/'truncation_summary.json').read_text(encoding='utf8'))
            self.assertEqual((result['schema_version'], result['status'], result['role']),
                             (4, 'PASS', 'oa_tof_recorded_truncation_diagnostic'))
            self.assertEqual(result['metrics']['path'], 'truncation_metrics.parquet')
            metrics = output / result['metrics']['path']
            self.assertEqual(result['metrics']['sha256'], file_sha256(metrics))
            self.assertEqual(result['metrics']['rows'], 8)
            self.assertNotIn('records', result)
            summary_record = file_record(output/'truncation_summary.json')
            self.assertEqual(read_truncation_metrics(summary_record)['retained'].tolist(), [30] * 8)
            for name, path in zip(('left', 'right', 'settings', 'geometry'), paths, strict=True):
                self.assertEqual(result['inputs'][name]['sha256'], file_sha256(path))
                self.assertEqual(path.read_bytes(), before[path])
            self.assertTrue({'truncation_metrics.parquet', 'truncation_summary.json',
                             'truncation_sensitivity.png', 'truncation_peak_overlays.png'} <=
                            {p.name for p in output.iterdir()})
            self.assertFalse(list(output.glob('*.csv')))
            exported = export_csv('oa-truncation', summary_record, root/'export.csv', artifact_root=store.root)
            self.assertEqual(pd.read_csv(exported['path'])['retained'].tolist(), [30] * 8)
            with self.assertRaisesRegex(ValueError, 'outside published'):
                export_csv('oa-truncation', summary_record, output/'mirror.csv', artifact_root=store.root)
            with self.assertRaises(FileExistsError):
                export_csv('oa-truncation', summary_record, root/'export.csv', artifact_root=store.root)
            with self.assertRaisesRegex(ValueError, 'distinct nonempty solver labels'):
                OaTruncationRequest(left, right, settings, 'same', 'same', geometry=geometry)
            with self.assertRaisesRegex(ValueError, 'nominal mass must be finite and positive'):
                OaTruncationRequest(left, right, settings, nominal_mass_da=float('inf'), geometry=geometry)
            with self.assertRaisesRegex(ValueError, 'budget_bytes'):
                calculate_truncation(request, artifact_store=store, budget_bytes=0)
            settings.write_text(json.dumps(dict(role='oa_tof_candidate_mass_spectrum_mode', schema_version=1)), encoding='utf8')
            with self.assertRaisesRegex(ValueError, 'settings identity differs') as caught:
                calculate_truncation(request, artifact_store=store, budget_bytes=32 * 1024 * 1024)
            note = next(note for note in caught.exception.__notes__ if note.startswith('Store run_id: '))
            self.assertEqual(store.run_status(note.removeprefix('Store run_id: '))['execution_status'], 'failed')
            self.assertEqual(left.read_bytes(), before[left])

    def test_pure_selection_retains_original_thresholds_and_small_sample_refusal(self):
        frame = pd.DataFrame({'initial_z_mm': [8., 9., 10.], 'tof_us': [1., 2., 3.]})
        mode = {'truncation_diagnostic': {'source_z_widths_mm': [2.]}}
        masks = _family_masks(mode, frame, 'source_z', source_center=9.)
        np.testing.assert_array_equal(masks[0][2], [True, True, True])
        with self.assertRaisesRegex(ValueError, 'retains only 3'):
            _evaluate_policy({'a': frame}, {'a': masks}, 'source_z', 'shared_source_gate',
                             524., 2, 1, AnalysisSettings())
        with self.assertRaisesRegex(ValueError, 'Unknown cut family'):
            _family_masks(mode, frame, 'unknown', source_center=9.)

    def test_old_module_cannot_import_or_execute(self):
        retired = 'msplatform.workflows.oa_tof_design.truncation_diagnostics'
        try:
            self.assertIsNone(importlib.util.find_spec(retired))
        except ModuleNotFoundError as error:
            self.assertTrue(retired.startswith(error.name + '.'))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = subprocess.run([sys.executable, '-I', '-B', '-m', retired],
                cwd=root, capture_output=True, timeout=20, check=False)
            self.assertNotEqual(result.returncode, 0)
            missing = (f"No module named {retired}".encode(),
                b"No module named 'msplatform.workflows'",
                b"No module named 'msplatform.workflows.oa_tof_design'")
            self.assertTrue(result.stderr.rstrip().endswith(missing), result.stderr)
            self.assertEqual(list(root.iterdir()), [])


class TruncationProductReaderTests(unittest.TestCase):
    def fixture(self, root, *, row_count=1):
        # Typed representation fixture only; not a new physics calculation.
        values = {name: 1. for name in COLUMNS}
        values.update(family="energy", acceptance_policy="shared_source_gate", solver="explicit",
                      cut="all", threshold=float("inf"), retained=30, matched_sample_size=30,
                      significant_kde_modes=1)
        rows = [values] if row_count == 1 else [
            dict(values, solver=f'分析"{index}\r实验', retained=30 + index) for index in range(row_count)
        ]
        frame = pd.DataFrame(rows, columns=COLUMNS)
        metrics = write_truncation_metrics(root/"truncation_metrics.parquet", frame)
        source = root/"source.json"
        source.write_text("{}")
        summary = dict(schema_version=3, status="PASS", role="oa_tof_recorded_truncation_diagnostic",
            physical_interpretation={"source_geometry_changed": False}, python="fixture", bootstrap_resamples=2,
            inputs={name: file_record(source) for name in ("left", "right", "settings", "geometry")}, metrics=metrics)
        path = root/"truncation_summary.json"
        path.write_text(json.dumps(summary))
        return frame, summary, path

    def test_current_relative_table_survives_move_and_rejects_escape(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            original = root / 'original'
            original.mkdir()
            frame, summary, path = self.fixture(original)
            summary['schema_version'] = 4
            summary['metrics']['path'] = 'truncation_metrics.parquet'
            path.write_text(json.dumps(summary))
            moved = root / 'moved'
            original.rename(moved)
            path = moved / path.name
            pd.testing.assert_frame_equal(read_truncation_metrics(file_record(path)), frame)
            for invalid in ('../truncation_metrics.parquet', str((moved/'truncation_metrics.parquet').resolve())):
                summary['metrics']['path'] = invalid
                path.write_text(json.dumps(summary))
                with self.subTest(path=invalid), self.assertRaises(ValueError):
                    read_truncation_metrics(file_record(path))
            summary['metrics']['path'] = 'truncation_metrics.parquet'
            path.write_text(json.dumps(summary))
            (moved/'truncation_metrics.parquet').write_bytes(b'tampered')
            with self.assertRaises((ValueError, AssertionError)):
                read_truncation_metrics(file_record(path))

    def test_strict_schema_rows_metadata_and_hashes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            frame, summary, path = self.fixture(root)
            pd.testing.assert_frame_equal(read_truncation_metrics(file_record(path)), frame)
            original = (root/"truncation_metrics.parquet").read_bytes()
            for fault in ("legacy", "rows", "format", "input", "null", "type", "metadata", "nan", "hash"):
                current = copy.deepcopy(summary)
                payload = root/"truncation_metrics.parquet"
                payload.write_bytes(original)
                if fault == "legacy": current["schema_version"] = 2
                elif fault == "rows": current["metrics"]["rows"] = 2
                elif fault == "format": current["metrics"]["format"] = "csv"
                elif fault == "input": current["inputs"]["left"]["sha256"] = "bad"
                elif fault == "hash": payload.write_bytes(original+b"tamper")
                else:
                    table = pq.read_table(payload)
                    if fault == "null":
                        index = table.schema.get_field_index("retained")
                        table = table.set_column(index, pa.field("retained", pa.int64(), nullable=True), pa.array([None], type=pa.int64()))
                    elif fault == "type":
                        index = table.schema.get_field_index("retained")
                        table = table.set_column(index, "retained", pa.array([30.], type=pa.float64()))
                    elif fault == "metadata": table = table.replace_schema_metadata({})
                    elif fault == "nan":
                        index = table.schema.get_field_index("exact_resolution")
                        table = table.set_column(index, metrics_schema().field(index), pa.array([float("nan")]))
                    pq.write_table(table, payload)
                    current["metrics"].update(file_record(payload))
                path.write_text(json.dumps(current))
                with self.subTest(fault=fault), self.assertRaises((ValueError, AssertionError)):
                    read_truncation_metrics(file_record(path))

    def test_export_refuses_hardlinks_and_preserves_publication(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); publication=root/"published";publication.mkdir()
            frame, _, summary = self.fixture(publication)
            records = {p.name: p.read_bytes() for p in publication.iterdir()}
            destination = root/"export.csv"
            record = export_csv("oa-truncation", file_record(summary), destination)
            self.assertEqual(destination.read_bytes(), frame.to_csv(index=False, lineterminator="\r\n").encode())
            self.assertEqual(record["sha256"], file_sha256(destination))
            alias = root/"alias.csv"
            os.link(publication/"truncation_metrics.parquet", alias)
            with self.assertRaises(FileExistsError):
                export_csv("oa-truncation", file_record(summary), alias)
            self.assertEqual(records, {p.name: p.read_bytes() for p in publication.iterdir()})

    def test_export_checks_every_batch_and_removes_interrupted_output(self):
        from msplatform.results import export

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            publication = root / "publication"
            publication.mkdir()
            frame, _, summary = self.fixture(publication, row_count=5)
            before = {path.name: path.read_bytes() for path in publication.iterdir()}
            real_writer = export._write_csv
            batch_sizes = []

            def observed_writer(path, schema, batches):
                def observe():
                    for batch in batches:
                        batch_sizes.append(batch.num_rows)
                        yield batch
                real_writer(path, schema, observe())

            output = root / "metrics.csv"
            with patch.object(export, "_BATCH_SIZE", 2), patch.object(export, "_write_csv", observed_writer):
                exported = export_csv("oa-truncation", summary, output)
            self.assertEqual(batch_sizes, [2, 2, 1])
            self.assertEqual(set(exported), {"path", "bytes", "sha256", "exists"})
            with output.open(encoding="utf-8", newline="") as stream:
                reader = csv.DictReader(stream)
                self.assertEqual(tuple(reader.fieldnames), COLUMNS)
                rows = list(reader)
            for name in COLUMNS:
                self.assertEqual([row[name] for row in rows], [str(value) for value in frame[name]])
            encoded = output.read_bytes()
            with self.assertRaises(FileExistsError):
                export_csv("oa-truncation", summary, output)
            self.assertEqual(output.read_bytes(), encoded)

            def interrupt_writer(path, schema, batches):
                batches = iter(batches)

                def interrupt():
                    yield next(batches)
                    raise KeyboardInterrupt

                real_writer(path, schema, interrupt())

            pending = root / "interrupted.csv"
            with patch.object(export, "_BATCH_SIZE", 2), patch.object(export, "_write_csv", interrupt_writer):
                with self.assertRaises(KeyboardInterrupt):
                    export_csv("oa-truncation", summary, pending)
            self.assertFalse(pending.exists())
            self.assertFalse(list(root.glob(".msplatform-csv-*")))
            bad = dict(file_record(summary), sha256="0" * 64)
            with self.assertRaises((ValueError, AssertionError)):
                export_csv("oa-truncation", bad, pending)
            self.assertFalse(pending.exists())
            self.assertEqual(before, {path.name: path.read_bytes() for path in publication.iterdir()})

    def test_export_preserves_a_target_created_at_the_publication_boundary(self):
        from msplatform.applications import results_export

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            publication = root / "publication"
            publication.mkdir()
            _, _, summary = self.fixture(publication)
            original = {path.name: path.read_bytes() for path in publication.iterdir()}
            output = root / "report.csv"
            actual_publish = results_export.publish_new_file

            def concurrent_writer(temporary, target):
                self.assertEqual(target, output)
                self.assertTrue(temporary.is_file())
                target.write_bytes(b"another writer's result")
                actual_publish(temporary, target)

            with patch.object(results_export, "publish_new_file", side_effect=concurrent_writer):
                with self.assertRaises(FileExistsError):
                    export_csv("oa-truncation", summary, output)
            self.assertEqual(output.read_bytes(), b"another writer's result")
            self.assertFalse(list(root.glob(".msplatform-csv-*")))
            self.assertEqual(original, {path.name: path.read_bytes() for path in publication.iterdir()})

    def test_export_refuses_directory_alias_and_another_store(self):
        from msplatform.storage import ArtifactStore

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            publication = root / "publication"
            publication.mkdir()
            _, _, summary = self.fixture(publication)
            alias = root / "alias"
            if os.name == "nt":
                powershell = shutil.which("pwsh")
                if powershell is None:
                    self.skipTest("PowerShell required for Windows directory junction")
                script = root / "junction.ps1"
                script.write_text(
                    "New-Item -ItemType Junction -Path $args[0] -Target $args[1] | Out-Null",
                    encoding="utf-8",
                )
                subprocess.run([powershell, "-NoProfile", "-File", str(script), str(alias), str(publication)],
                               cwd=root, check=True, capture_output=True, timeout=15)
            else:
                alias.symlink_to(publication, target_is_directory=True)
            self.assertEqual(alias.resolve(), publication)
            with self.assertRaisesRegex(ValueError, "outside published"):
                export_csv("oa-truncation", summary, alias / "refused.csv")
            self.assertFalse((publication / "refused.csv").exists())
            other_store = ArtifactStore(root / "other-store")
            with self.assertRaisesRegex(ValueError, "ArtifactStore roots"):
                export_csv("oa-truncation", summary, other_store.root / "refused.csv")
            self.assertFalse((other_store.root / "refused.csv").exists())
