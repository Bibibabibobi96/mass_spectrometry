"""Direct file-analysis retirement, source guards and sole source-bin writer."""
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from msplatform.applications import oa_peak_analysis as peak
from msplatform.applications.results_export import export_csv
from msplatform.results.peak_spectrum import write_source_mapping_bins, read_source_mapping_bins


class OaPeakFileAnalysisTests(unittest.TestCase):
    def test_single_source_bins_are_referenced_once_without_csv_or_inline_arrays(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            z = np.linspace(-1., 1., 31)
            source = root/'source.csv'
            pd.DataFrame({'Ion': np.arange(1, 32), 'TofUs': 72.+.002*z*z+.0001*z,
                'X0Mm': .1*z, 'Y0Mm': .2*z, 'Z0Mm': z, 'EnergyEv': 5.+.2*z}).to_csv(source, index=False)
            original = source.read_bytes()
            result = peak._write_single(source, root/'analysis', 524.)
            reference = result['source_mapping_bin_product']
            table = read_source_mapping_bins(root/'analysis', reference)
            self.assertEqual(int(table['particle_count'].to_numpy().sum()), 31)
            self.assertFalse((root/'analysis/source_mapping_bins.csv').exists())
            self.assertNotIn('z_bin_center_mm', json.dumps(result))
            self.assertEqual(json.loads((root/'analysis/metrics.json').read_text())['source_mapping_bin_product'], reference)
            self.assertEqual(source.read_bytes(), original)
            report_path = root/'analysis/metrics.json'
            product_path = root/'analysis/source_mapping_bins.parquet'
            before = {path: path.read_bytes() for path in (source, report_path, product_path)}
            command = [sys.executable, '-I', '-B', '-m', 'msplatform.cli', 'results', 'export-csv',
                       '--kind', 'oa-source-bins', '--reference', str(report_path)]
            exported = subprocess.run([*command, '--output', str(root/'bins.csv')], cwd=root,
                                      capture_output=True, timeout=30, check=False)
            self.assertEqual(exported.returncode, 0, exported.stderr)
            self.assertEqual((root/'bins.csv').read_bytes(), table.to_pandas().to_csv(index=False, lineterminator='\r\n').encode())
            alias = root/'alias.csv'; alias.hardlink_to(product_path)
            for output in (root/'analysis/forbidden.csv', alias):
                refused = subprocess.run([*command, '--output', str(output)], cwd=root,
                                         capture_output=True, timeout=30, check=False)
                self.assertNotEqual(refused.returncode, 0)
            self.assertFalse((root/'analysis/forbidden.csv').exists())
            self.assertEqual(before, {path: path.read_bytes() for path in before})
            archive = root/'archive'; archive.mkdir()
            bare = archive/'metrics.json'
            bare_bytes = b'{"schema_version":3,"metrics":{"mass_resolution":1234}}'
            bare.write_bytes(bare_bytes)
            refused = subprocess.run([*command[:-1], str(bare), '--output', str(root/'archive.csv')],
                                     cwd=root, capture_output=True, timeout=30, check=False)
            self.assertNotEqual(refused.returncode, 0)
            self.assertFalse((root/'archive.csv').exists())
            self.assertEqual(bare.read_bytes(), bare_bytes)

    def test_single_store_publication_preserves_existing_reports_and_original_source(self):
        from msplatform.inputs.oa_peak_single import OaPeakSingleRequest
        from msplatform.storage import ArtifactStore
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root/'source.csv'
            source.write_text('Ion,TofUs\n1,71.9\n2,72.0\n3,72.1\n', encoding='utf8')
            previous = root/'metrics.json'; previous.write_bytes(b'prior report')
            before = source.read_bytes()
            store = ArtifactStore(root/'store')
            request = OaPeakSingleRequest(source, 524.)
            baseline = peak._write_single(source, root/'baseline', 524.)
            first = peak.calculate_peak_single(request, artifact_store=store, budget_bytes=20_000_000)
            report = Path(first['metrics']['path'])
            self.assertEqual(report.parent, store.inspect_run(first['store_run_id']))
            data = json.loads(report.read_text())
            self.assertEqual((first['status'], data['status']), ('PASS', 'PASS'))
            self.assertEqual(data['metrics'], baseline['metrics'])
            self.assertEqual((report.parent/'spectra.parquet').read_bytes(), (root/'baseline/spectra.parquet').read_bytes())
            self.assertTrue((report.parent/'spectra.parquet').is_file())
            self.assertFalse((report.parent/'detected_observations.parquet').exists())
            self.assertFalse(list(report.parent.glob('*.csv')))
            snapshot = report.read_bytes()
            second = peak.calculate_peak_single(request, artifact_store=store, budget_bytes=20_000_000)
            self.assertNotEqual(first['store_run_id'], second['store_run_id'])
            self.assertEqual(report.read_bytes(), snapshot)
            self.assertEqual(source.read_bytes(), before)
            self.assertEqual(previous.read_bytes(), b'prior report')
            with self.assertRaises(ValueError):
                peak.calculate_peak_single(request, artifact_store=store, budget_bytes=0)
            bad = root/'bad.csv'; bad.write_text('bad\n1\n', encoding='utf8')
            with self.assertRaises(ValueError) as failed:
                peak.calculate_peak_single(OaPeakSingleRequest(bad, 524.), artifact_store=store, budget_bytes=20_000_000)
            note = next(note for note in failed.exception.__notes__ if note.startswith('Store run_id: '))
            self.assertEqual(store.run_status(note.removeprefix('Store run_id: '))['execution_status'], 'failed')
            self.assertEqual(report.read_bytes(), snapshot)
            self.assertEqual(source.read_bytes(), before)

    def test_store_single_reuses_bound_authority_and_exact_hash_checkpoints(self):
        from msplatform.inputs.oa_peak_single import OaPeakSingleRequest
        from msplatform.io import file_identity, manifest_records
        from msplatform.storage import ArtifactStore

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            source = root / 'source.csv'
            source.write_bytes(b'Ion,TofUs\n1,71.9\n2,72.0\n3,72.1\n')
            before = source.read_bytes()
            baseline = peak._write_single(source, root / 'baseline', 524.)
            real_hash = file_identity.file_sha256
            counted = []

            def observed_hash(path):
                if Path(path) == source:
                    counted.append(path)
                return real_hash(path)

            store = ArtifactStore(root / 'store')
            with (patch.object(peak, 'file_sha256', side_effect=observed_hash),
                  patch.object(file_identity, 'file_sha256', side_effect=observed_hash),
                  patch.object(manifest_records, 'file_sha256', side_effect=observed_hash),
                  patch.object(peak, 'read_particle_table', wraps=peak.read_particle_table) as reader):
                receipt = peak.calculate_peak_single(OaPeakSingleRequest(source, 524.),
                    artifact_store=store, budget_bytes=20_000_000)
            self.assertEqual(len(counted), 8 if sys.platform == 'win32' else 7)
            reader.assert_called_once()
            report_path = Path(receipt['metrics']['path'])
            self.assertEqual(json.loads(report_path.read_text(encoding='utf-8')), baseline)
            for name in ('spectra.parquet', 'peak_overview.png'):
                self.assertEqual((report_path.parent / name).read_bytes(), (root / 'baseline' / name).read_bytes())
            self.assertEqual(source.read_bytes(), before)

    def test_store_single_rejects_same_length_mutations_or_holds_win32_lock(self):
        from msplatform.inputs.oa_peak_single import OaPeakSingleRequest
        from msplatform.storage import ArtifactStore

        original = b'Ion,TofUs\n1,71.9\n2,72.0\n3,72.1\n'
        modified = original.replace(b'71.9', b'71.8')
        self.assertEqual(len(modified), len(original))
        self.assertNotEqual(modified, original)
        for checkpoint in ('read_particle_table', 'analyze_peak_frame', '_plot_single'):
            with self.subTest(checkpoint=checkpoint), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                source = root / 'source.csv'
                source.write_bytes(original)
                store = ArtifactStore(root / 'store')
                original_action = getattr(peak, checkpoint)

                def mutate_after(*args, **kwargs):
                    result = original_action(*args, **kwargs)
                    if sys.platform == 'win32':
                        with self.assertRaises(PermissionError):
                            source.write_bytes(modified)
                    else:
                        source.write_bytes(modified)
                    return result

                with patch.object(peak, checkpoint, side_effect=mutate_after):
                    request = OaPeakSingleRequest(source, 524.)
                    if sys.platform == 'win32':
                        receipt = peak.calculate_peak_single(request, artifact_store=store, budget_bytes=20_000_000)
                        self.assertEqual(receipt['status'], 'PASS')
                        self.assertEqual(source.read_bytes(), original)
                    else:
                        with self.assertRaisesRegex(AssertionError, r'guarded input SHA-256 changed') as error:
                            peak.calculate_peak_single(request, artifact_store=store, budget_bytes=20_000_000)
                        note = next(note for note in error.exception.__notes__ if note.startswith('Store run_id: '))
                        run_id = note.removeprefix('Store run_id: ')
                        self.assertEqual(store.run_status(run_id)['execution_status'], 'failed')
                        self.assertEqual(source.read_bytes(), modified)

    def test_store_single_refuses_output_links_before_particle_read(self):
        from msplatform.inputs.oa_peak_single import OaPeakSingleRequest
        from msplatform.storage import ArtifactStore

        for link_method in ('hardlink_to', 'symlink_to'):
            with self.subTest(link_method=link_method), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                source = root / 'source.csv'
                source.write_bytes(b'Ion,TofUs\n1,71.9\n2,72.0\n3,72.1\n')
                before = source.read_bytes()
                store = ArtifactStore(root / 'store')
                request = OaPeakSingleRequest(source, 524.)
                run_id, work = store.begin_run()
                output = work / 'metrics.json'
                try:
                    getattr(output, link_method)(source)
                except OSError as error:
                    if link_method == 'symlink_to' and sys.platform == 'win32' and error.winerror == 1314:
                        self.skipTest("Windows test host does not grant symlink creation")
                    raise
                with (patch.object(store, 'begin_run', return_value=(run_id, work)),
                      patch.object(peak, 'read_particle_table', wraps=peak.read_particle_table) as reader):
                    with self.assertRaisesRegex(ValueError, 'Output aliases an original input'):
                        peak.calculate_peak_single(request, artifact_store=store, budget_bytes=20_000_000)
                reader.assert_not_called()
                self.assertEqual(source.read_bytes(), before)

    def test_existing_bin_writer_preserves_exact_columns_and_csv_bytes(self):
        arrays = {'z_bin_center_mm': np.array([-.25, .25]), 'z_bin_particle_count': np.array([3, 5]),
                  'z_bin_mean_tof_us': np.array([70.123456789, 70.2]), 'z_bin_std_tof_ns': np.array([.1, .2])}
        expected = io.StringIO(newline='')
        pd.DataFrame({'initial_z_bin_center_mm': arrays['z_bin_center_mm'],
            'particle_count': arrays['z_bin_particle_count'], 'mean_tof_us': arrays['z_bin_mean_tof_us'],
            'std_tof_ns': arrays['z_bin_std_tof_ns']}).to_csv(expected, index=False)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); publication = root/'publication'; publication.mkdir()
            reference = write_source_mapping_bins(publication, arrays)
            report = publication/'metrics.json'
            report.write_text(json.dumps({'source_mapping_bin_product': reference}), encoding='utf-8')
            path = Path(export_csv('oa-source-bins', report, root/'bins.csv')['path'])
            self.assertEqual(path.read_text(encoding='utf-8').splitlines(), expected.getvalue().splitlines())
            self.assertFalse((publication/'source_mapping_bins.csv').exists())

    def test_single_trace_is_readonly_through_plotting_and_keeps_original_hash(self):
        from msplatform.io.file_identity import file_sha256
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); source = root/'trace.log'
            source.write_text(''.join(f'TRACE: detector_crossing ion={i} t={t} x=48.8 y=0 z=19.83 r=0 zmax=200\n'
                for i, t in [(1, 71.9), (2, 72.), (3, 72.1)]), encoding='utf8')
            original = source.read_bytes(); digest = file_sha256(source)
            renderer = peak._plot_single
            def plot(*args, **kwargs):
                if sys.platform == 'win32':
                    with self.assertRaises(PermissionError):
                        source.write_bytes(b'cannot mutate held log')
                return renderer(*args, **kwargs)
            with patch.object(peak, '_plot_single', side_effect=plot):
                result = peak._write_single(source, root/'analysis', 524.)
            self.assertEqual(result['input']['sha256'], digest)
            self.assertEqual(result['input']['source_format'], 'SIMION detector_crossing TRACE')
            self.assertEqual(source.read_bytes(), original)
            self.assertTrue((root/'analysis/peak_overview.png').is_file())

    def test_shared_guard_retains_records_and_lock(self):
        import os
        from msplatform.io.manifest_records import file_record
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source=root/'input.csv';source.write_bytes(b'original')
            with peak._held_peak_inputs((source,),output_dir=root/'out',output_names=('metrics.json',)) as verify:
                self.assertEqual(verify.records,[file_record(source.resolve(),'required_evidence')])
                verify()
                if os.name=='nt':
                    with self.assertRaises(PermissionError):source.write_bytes(b'overwrite')
            self.assertEqual(source.read_bytes(),b'original')

    def test_shared_guard_rejects_symlink_alias(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source=root/'input.csv';source.write_bytes(b'original')
            output=root/'output';output.mkdir();alias=output/'metrics.json'
            try:alias.symlink_to(source)
            except OSError:self.skipTest('symbolic link creation is not permitted on this host')
            with self.assertRaisesRegex(ValueError,'aliases an original input'):
                with peak._held_peak_inputs((source,),output_dir=output,output_names=('metrics.json',)):
                    self.fail('symlink alias accepted')
            self.assertEqual(source.read_bytes(),b'original')

    def test_all_direct_modes_refuse_output_hardlinks_before_reading_or_writing(self):
        for mode, leaf in [('single', 'metrics.json'), ('compare', 'source_mapping_particles.parquet'),
                           ('recording', 'recording_audit.json')]:
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                root = Path(directory); source = root/'input.csv'; source.write_bytes(b'original raw source')
                output = root/'output'; output.mkdir(); (output/leaf).hardlink_to(source)
                with self.assertRaisesRegex(ValueError, 'aliases an original input'):
                    if mode == 'single':peak._write_single(source, output, 524.)
                    elif mode == 'compare':peak._write_peak_comparison(source, source, output, 524.)
                    else:peak._write_simion_recording(source, output, 524., 3, 4, 19.83, 40.)
                self.assertEqual(source.read_bytes(), b'original raw source')
                self.assertEqual([path.name for path in output.iterdir()], [leaf])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaisesRegex(ValueError, 'explicit boolean'):
                peak._write_simion_recording(root/'absent.csv', root/'output', 524., 3, 4,
                    19.83, 40., export_detected_observations=1)
            self.assertFalse((root/'output').exists())

    def test_recording_audits_the_same_parsed_cohort_and_keeps_source_guard(self):
        from msplatform.inputs.oa_peak_single import OaPeakSimionRecordingRequest
        from msplatform.storage import ArtifactStore

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'recording.csv'
            source.write_bytes(b'Ion,TofUs,X,Y,Z,PA Instance,Event\n'
                b'1,71.9,48.8,0,19.83,4,splat\n2,72.0,48.8,0,19.83,4,splat\n'
                b'3,72.1,48.8,0,19.83,4,splat\n')
            original = source.read_bytes()
            request = OaPeakSimionRecordingRequest(source, 524., expected_particles=3,
                expected_pa_instance=4, expected_detector_z_mm=19.83, detector_radius_mm=40.)
            store = ArtifactStore(root / 'store')
            with (patch.object(peak, 'read_particle_table', wraps=peak.read_particle_table) as reader,
                  patch.object(peak, 'analyze_peak_frame', wraps=peak.analyze_peak_frame) as analysis,
                  patch.object(peak, 'audit_simion_recording', wraps=peak.audit_simion_recording) as audit):
                result = peak.calculate_peak_recording(request, artifact_store=store, budget_bytes=20_000_000)
            reader.assert_called_once()
            self.assertIs(analysis.call_args.args[0], audit.call_args.args[0])
            self.assertEqual(result['status'], 'PASS')
            metrics = Path(result['metrics']['path'])
            self.assertEqual(json.loads(metrics.read_text())['recording_audit'],
                json.loads(metrics.with_name('recording_audit.json').read_text()))
            self.assertEqual(source.read_bytes(), original)

            actual_audit = peak.audit_simion_recording

            def mutate_during_audit(*args, **kwargs):
                alternate = original.replace(b'71.9', b'71.8')
                if sys.platform == 'win32':
                    with self.assertRaises(PermissionError):
                        source.write_bytes(alternate)
                else:
                    source.write_bytes(alternate)
                return actual_audit(*args, **kwargs)

            with patch.object(peak, 'audit_simion_recording', side_effect=mutate_during_audit):
                if sys.platform == 'win32':
                    self.assertEqual(peak.calculate_peak_recording(request,
                        artifact_store=store, budget_bytes=20_000_000)['status'], 'PASS')
                    self.assertEqual(source.read_bytes(), original)
                else:
                    with self.assertRaisesRegex(AssertionError, 'guarded input SHA-256 changed') as failed:
                        peak.calculate_peak_recording(request, artifact_store=store, budget_bytes=20_000_000)
                    note = next(note for note in failed.exception.__notes__ if note.startswith('Store run_id: '))
                    self.assertEqual(store.run_status(note.removeprefix('Store run_id: '))['execution_status'],
                        'failed')

    def test_recording_cli_preserves_pass_fail_audit_and_raw_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); source = root/'recording.csv'
            pd.DataFrame({'Ion': [1, 2, 3], 'TofUs': [71.9, 72., 72.1],
                'X': [48.8]*3, 'Y': [0.]*3, 'Z': [19.83]*3,
                'PA Instance': [4]*3, 'Event': ['splat']*3}).to_csv(source, index=False)
            original = source.read_bytes()
            for state, expected in [('on', 0), ('off', 1)]:
                output = root/state
                result = subprocess.run([sys.executable, '-I', '-B', '-m', 'msplatform.cli', 'oa-peak',
                    'simion-recording', str(source), '--mass', '524', '--artifact-root', str(output), '--reserve-bytes', '20000000',
                    '--expected-particles', '3', '--expected-pa-instance', '4',
                    '--expected-detector-z-mm', '19.83', '--detector-radius-mm', '40',
                    '--program-state', state], cwd=root, capture_output=True, timeout=30, check=False)
                self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
                report = json.loads(Path(json.loads(result.stdout)['metrics']['path']).read_text())
                self.assertEqual(report['status'], 'PASS' if state == 'on' else 'FAIL')
                self.assertEqual(report['schema_version'], 4)
                self.assertEqual(report['metrics']['analysis_metadata']['schema_version'], 2)
                self.assertIn('nominal_mass_resolution_fwhm', report['metrics'])
                self.assertNotIn('mass_resolution', report['metrics'])
                self.assertEqual(source.read_bytes(), original)
            old = root/'existing'; old.mkdir(); previous = old/'metrics.json'; previous.write_bytes(b'prior')
            refused = subprocess.run([sys.executable, '-I', '-B', '-m', 'msplatform.cli', 'oa-peak',
                'simion-recording', str(source), '--mass', '524', '--output', str(old),
                '--expected-particles', '3', '--expected-pa-instance', '4',
                '--expected-detector-z-mm', '19.83', '--detector-radius-mm', '40',
                '--artifact-root', str(root/'new-store'), '--reserve-bytes', '20000000'],
                cwd=root, capture_output=True, timeout=30, check=False)
            self.assertNotEqual(refused.returncode, 0)
            self.assertEqual(previous.read_bytes(), b'prior')
            self.assertFalse((root/'new-store').exists())

    def test_compare_cli_matches_library_paired_metrics_and_single_canonical_product(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            z = np.linspace(-1., 1., 31)
            frame = pd.DataFrame({'Ion': 4 + 3*np.arange(31),
                'TofUs': 72. + .002*z*z + .0004*np.sin(3*z),
                'X0Mm': .1*z, 'Y0Mm': .2*z, 'Z0Mm': z, 'EnergyEv': 5. + .2*z})
            left, right = root/'left.csv', root/'right.csv'
            frame.to_csv(left, index=False)
            frame.assign(TofUs=frame.TofUs + .0001).to_csv(right, index=False)
            before = {path: path.read_bytes() for path in (left, right)}
            from msplatform.inputs.oa_peak_comparison import OaPeakComparisonRequest
            from msplatform.storage import ArtifactStore
            store = ArtifactStore(root/'store')
            library = peak.calculate_peak_comparison(OaPeakComparisonRequest(left,right,524.,'COMSOL','SIMION',True,2,7), artifact_store=store,budget_bytes=20_000_000)
            result = subprocess.run([sys.executable, '-I', '-B', '-m', 'msplatform.cli', 'oa-peak',
                'compare', str(left), str(right), '--mass', '524', '--artifact-root', str(root/'store'),
                '--reserve-bytes','20000000', '--left-label', 'COMSOL', '--right-label', 'SIMION',
                '--require-paired-particle-ids','--bootstrap-resamples', '2', '--bootstrap-seed', '7'], cwd=root,
                capture_output=True, timeout=30, check=False)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            cli = json.loads(result.stdout)
            library_report=json.loads((Path(library['store_run_path'])/'comparison_metrics.json').read_text())
            cli_run=Path(cli['store_run_path']);report=json.loads((cli_run/'comparison_metrics.json').read_text())
            # Each runtime must identify its actual executable and contract path.
            # The interpreter and checkout/install locations can differ, but the
            # loaded contract content and all scientific results must be identical.
            cli_runtime = json.loads(subprocess.check_output(
                [sys.executable, '-I', '-B', '-c',
                 'import json, sys; from msplatform.applications.oa_peak_analysis import DEFAULT_CONTRACT; '
                 'print(json.dumps(dict(python_executable=sys.executable, '
                 'analysis_contract=str(DEFAULT_CONTRACT.resolve()))))'],
                cwd=root, timeout=30))
            library_runtime = dict(python_executable=sys.executable,
                                   analysis_contract=str(peak.DEFAULT_CONTRACT.resolve()))
            for document, actual in ((report, cli_runtime), (library_report, library_runtime)):
                self.assertEqual({key: document['runtime'][key] for key in actual}, actual)

            def without_runtime_paths(document):
                return dict(document, runtime={key: value for key, value in document['runtime'].items()
                                               if key not in cli_runtime})
            self.assertEqual(without_runtime_paths(report), without_runtime_paths(library_report))
            self.assertEqual(report['role'], 'oa_recorded_peak_comparison')
            self.assertAlmostEqual(report['comparison']['paired_tof_difference']['mean_right_minus_left_ns'], .1)
            self.assertEqual(report['comparison']['sample_relationship'], 'paired_fixed_particles')
            self.assertTrue((cli_run/'source_mapping_particles.parquet').is_file())
            self.assertFalse((cli_run/'source_mapping_particles.csv').exists())
            retired = subprocess.run([sys.executable, '-I', '-B', '-m', 'msplatform.cli', 'oa-peak', 'compare',
                str(left),str(right),'--mass','524','--output',str(root/'old')], cwd=root,capture_output=True,timeout=30)
            self.assertNotEqual(retired.returncode,0)
            self.assertFalse(hasattr(peak,'analyze_comparison'))
            self.assertEqual(before, {path: path.read_bytes() for path in before})

    def test_retired_module_has_no_import_or_executable_entry(self):
        retired = 'msplatform.workflows.oa_tof_design.single_reflection_analysis'
        try:
            self.assertIsNone(importlib.util.find_spec(retired))
        except ModuleNotFoundError as error:
            self.assertTrue(retired.startswith(error.name + '.'))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = subprocess.run([sys.executable, '-I', '-B', '-m', retired],
                cwd=root, capture_output=True, timeout=20, check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"No module named 'msplatform.workflows'", result.stderr)
            self.assertEqual(list(root.iterdir()), [])
