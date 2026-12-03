"""Published three-source response evidence and real portable I/O without managed/native jobs."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.applications import rf_response_comparison as app
from msplatform.execution.portable_run_inputs import copy_portable_run_inputs
from msplatform.io.manifest_records import file_record
from msplatform.results.rf_response_comparison import (
    RESPONSE_FILENAME, RESPONSE_REPORT_FILENAME, read_comparison_sources, read_response_samples,
    write_response_samples,
)
from tests.components.rf_multipole_ion_optics.analysis import test_same_solver_numerical_convergence as source_fixture


class RFResponseCodecTests(unittest.TestCase):
    def test_exact_types_units_and_reference_reject_rehashed_forgery(self):
        import pyarrow.parquet as pq
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);path=root/RESPONSE_FILENAME
            responses={solver:{100.:dict(particles=100,transmitted=50,transmission_fraction=.5)}
                       for solver in ('COMSOL','SIMION','L1')}
            reference=write_response_samples(path,responses)
            self.assertEqual(read_response_samples(root,reference).num_rows,3)
            original=path.read_bytes()
            for name,value in (('schema_version',True),('schema_version',2),('rows',True),('kind','other')):
                with self.subTest(name=name,value=value),self.assertRaises(ValueError):
                    read_response_samples(root,dict(reference,**{name:value}))
            table=pq.read_table(path)
            metadata=json.loads(table.schema.metadata[b'msplatform'])
            for name,value in (('schema_version',True),('kind','other'),('grid','paired_only'),('units',{})):
                with self.subTest(metadata=name):
                    changed=dict(metadata,**{name:value})
                    pq.write_table(table.replace_schema_metadata({b'msplatform':json.dumps(changed,sort_keys=True).encode()}),path)
                    forged=dict(reference,**file_record(path,recorded_path=Path(RESPONSE_FILENAME)))
                    with self.assertRaisesRegex(ValueError,'schema, units or rows differ'):
                        read_response_samples(root,forged)
            path.write_bytes(original)
            self.assertEqual(read_response_samples(root,reference).num_rows,3)


class ResponseSession:
    """Ordinary process observation seam; no RunSession, host admission or Store stage."""
    writers_stopped = True

    def __init__(self, root):
        self.artifact_run_dir = root
        self.input_dir, self.result_dir = root/'inputs', root/'results'
        self.input_dir.mkdir(parents=True)
        self.result_dir.mkdir()
        self.context = SimpleNamespace(powershell_executable=Path(shutil.which('pwsh')))
        self.run_config = root/'run_config.json'
        self.run_config.write_text('{"inputs":{}}', encoding='utf-8')
        self.inputs = {}
        self.operations = []

    def declare_file(self, path, role):
        return path

    def add_input(self, name, record):
        self.inputs[name] = record

    def run_process(self, operation_id, *, executable, arguments, **options):
        self.operations.append(operation_id)
        result = subprocess.run([str(executable), *arguments], cwd=self.artifact_run_dir,
                                capture_output=True, text=True, timeout=30)
        (self.artifact_run_dir/'process.stdout.txt').write_text(result.stdout, encoding='utf-8')
        (self.artifact_run_dir/'process.stderr.txt').write_text(result.stderr, encoding='utf-8')
        if result.returncode:
            raise RuntimeError(result.stderr)
        return dict(observation=dict(exit_code=result.returncode))


@unittest.skipUnless(shutil.which('pwsh'), 'PowerShell 7 portable evidence copier required')
class RFResponseProductTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.store, _ = source_fixture.MassResponseStoreWorkerTests().make_fixture(self.root)
        self.manifests = [source_fixture._store_manifest(self.store, name) for name in ('comsol', 'simion', 'l1')]

    def test_actual_action_portable_cold_read_and_source_bytes(self):
        selected = read_comparison_sources(*self.manifests)
        before = {Path(row['path']): Path(row['path']).read_bytes()
                  for source in selected['sources'].values() for row in source['records']}
        session = ResponseSession(self.root/'consumer')
        scope = dict(required_source_assets=set())
        with patch.object(app, 'current_managed_native_store', return_value=scope):
            result = app._action(session, records=[file_record(path) for path in self.manifests],
                source_assets=(), package=Path(app.__file__).resolve().parents[1], limits={})
        self.assertEqual(result['status'], 'success')
        self.assertEqual(result['summary']['decision_status'], 'NOT_EVALUATED')
        self.assertEqual(session.operations, ['portable-source-records'])
        self.assertTrue(all(path.read_bytes() == data for path, data in before.items()))
        self.assertFalse(any(path.suffix.lower() in {'.mph', '.pa', '.pa#'} for path in session.input_dir.rglob('*')))
        report_path = session.result_dir / RESPONSE_REPORT_FILENAME
        expected = json.loads(report_path.read_text(encoding='utf-8'))
        samples = read_response_samples(session.result_dir, expected['response_product']).to_pylist()
        self.assertEqual(len(samples), 43)
        self.assertEqual({name: sum(row['solver'] == name for row in samples) for name in selected['responses']},
            {'COMSOL': 7, 'SIMION': 7, 'L1': 29})
        self.assertEqual({path.name for path in session.result_dir.iterdir()}, {
            RESPONSE_FILENAME, RESPONSE_REPORT_FILENAME, 'mass-response__l0-l1-simion-comsol.png'})
        csv_export = self.root / 'samples.csv'
        from msplatform.results.export import export_csv

        self.assertEqual(Path(export_csv("rf-mass-response", report_path, csv_export)["path"]), csv_export)
        self.assertEqual(len(csv_export.read_text(encoding='utf-8').splitlines()), 44)
        with self.assertRaisesRegex(ValueError, 'outside published'):
            export_csv("rf-mass-response", report_path, session.input_dir / 'mirror.csv')
        with self.assertRaises(FileExistsError):
            export_csv("rf-mass-response", report_path, csv_export)
        copied = [Path(session.inputs[name+'_manifest']['path']) for name in ('comsol', 'simion', 'l1')]
        shutil.rmtree(self.root/'store')
        rows, metrics = app.compare_recorded_responses(*copied)
        self.assertEqual(expected.pop('schema_version'), 2)
        self.assertEqual(metrics.pop('schema_version'), 1)
        product = expected.pop('response_product')
        for solver, analysis in metrics['sampled_response_analysis'].items():
            series = [row for row in samples if row['solver'] == solver]
            self.assertEqual([row['mass_Th'] for row in series], analysis.pop('mass_samples_Th'))
            self.assertEqual([row['transmission_fraction'] for row in series], analysis.pop('transmission_fraction_samples'))
            self.assertEqual([row['particles'] for row in series],
                [int(source['particles']) for source in selected['responses'][solver].values()])
        self.assertEqual(metrics, expected)
        self.assertEqual(len(rows), 7)
        sample_path = session.result_dir / RESPONSE_FILENAME
        sample_path.write_bytes(sample_path.read_bytes() + b'altered')
        with self.assertRaisesRegex((ValueError, AssertionError), 'byte count'):
            read_response_samples(session.result_dir, product)

    def test_mixed_and_tampered_published_sources_fail_closed(self):
        mismatch = source_fixture._store_manifest(self.store, 'simion_mismatch')
        with self.assertRaisesRegex(ValueError, 'baseline identities differ'):
            app.compare_recorded_responses(self.manifests[0], mismatch, self.manifests[2])
        source = read_comparison_sources(*self.manifests)['sources']['COMSOL']['outputs']['response']
        source.write_bytes(source.read_bytes()+b'\n')
        with self.assertRaisesRegex(AssertionError, 'byte count changed'):
            app.compare_recorded_responses(*self.manifests)

    def test_existing_optional_bundle_inventory_is_copied_and_verified(self):
        source = self.root/'bundle_source'
        source.mkdir()
        payload = source/'states.csv'
        payload.write_text('id\n1\n', encoding='utf-8')
        bundle = source/'bundle.json'
        bundle.write_text(json.dumps(dict(artifacts=[dict(relative_path='states.csv', sha256=file_record(payload)['sha256'])])))
        config = source/'run_config.json'
        identity = dict(run_id='bundle', project='fixture', mode='fixture')
        config.write_text(json.dumps(dict(identity, schema_version=1, role='fixture_config', inputs=dict(bundle=str(bundle)))))
        manifest = source/'run_manifest.json'
        manifest.write_text(json.dumps(dict(identity, status='success', schema_version=1, role='simulation_run_manifest',
            run_config=file_record(config), inputs=dict(bundle=file_record(bundle)), outputs=[])))
        session = ResponseSession(self.root/'bundle_consumer')
        closures = copy_portable_run_inputs(session, [dict(name='selected', manifest=file_record(manifest),
            required_inputs=['bundle'], required_outputs={}, bundle_metadata_input_role='bundle')],
            package=Path(app.__file__).resolve().parents[1], limits={})
        copy = Path(closures['selected']['manifest']).parent/'manifest_inputs/bundle/states.csv'
        self.assertEqual(copy.read_bytes(), payload.read_bytes())
        payload.write_bytes(b'changed\n')
        with self.assertRaises((ValueError, AssertionError, OSError)):
            copy_portable_run_inputs(ResponseSession(self.root/'bundle_negative'),
                [dict(name='selected', manifest=file_record(manifest), required_inputs=['bundle'],
                      required_outputs={}, bundle_metadata_input_role='bundle')],
                package=Path(app.__file__).resolve().parents[1], limits={})
