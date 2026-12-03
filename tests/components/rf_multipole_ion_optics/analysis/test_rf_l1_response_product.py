"""L1 typed checkpoint and exact archived CSV conversion without managed/native work."""
from __future__ import annotations

import csv
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.applications import rf_mass_filter_l1 as app
from msplatform.inputs import rf_mass_filter_l1 as inputs
from msplatform.io.manifest_records import file_record
from msplatform.results import rf_mass_filter_response as product
from tests.components.rf_multipole_ion_optics.analysis import test_mass_filter_l1 as fixture


class InertSession:
    """Run actual frozen text workers, never a Store owner or host admission."""
    def __init__(self, root):
        self.artifact_run_dir = root
        self.run_dir = root
        self.input_dir, self.result_dir, self.log_dir = (root/name for name in ('inputs', 'results', 'logs'))
        for directory in (self.input_dir, self.result_dir, self.log_dir):
            directory.mkdir(parents=True)
        self.run_config = root/'run_config.json'
        self.context = SimpleNamespace(python_executable=Path(sys.executable), powershell_executable=Path(shutil.which('pwsh')))
        self.run_config.write_text(json.dumps(dict(schema_version=2, run_id=root.name,
            project='rf_multipole_ion_optics', mode='mass_filter_reference', project_root=str(root), inputs={},
            parameters=dict(model_level='L1', frozen_request_schema_version=3))), encoding='utf-8')
        self.inputs = {}
        self.operations = []

    def declare_file(self, path, role):
        return Path(path)

    def add_inputs(self, records):
        self.inputs.update(dict(records))
        config = json.loads(self.run_config.read_text())
        config['inputs'] = {name: row['path'] for name, row in self.inputs.items()}
        self.run_config.write_text(json.dumps(config), encoding='utf-8')

    def add_input(self, name, record):
        self.add_inputs([(name, record)])

    def run_process(self, name, *, executable, arguments, environment, **options):
        self.operations.append(name)
        result = subprocess.run([str(executable), *arguments], cwd=self.run_dir,
            env=dict(os.environ, **environment), capture_output=True, text=True, timeout=90)
        (self.log_dir/(name+'.stdout.txt')).write_text(result.stdout, encoding='utf-8')
        (self.log_dir/(name+'.stderr.txt')).write_text(result.stderr, encoding='utf-8')
        if result.returncode:
            raise RuntimeError(result.stdout+result.stderr)


def publish_software_records(session, result):
    summary = session.run_dir/'summary.json'
    summary.write_text(json.dumps(dict(result['summary'], status=result['status'])), encoding='utf-8')
    manifest = session.run_dir/'run_manifest.json'
    manifest.write_text(json.dumps(dict(schema_version=2, role='simulation_run_manifest',
        run_id=session.run_dir.name, project='rf_multipole_ion_optics', mode='mass_filter_reference',
        status=result['status'], run_config=file_record(session.run_config), inputs=session.inputs,
        outputs=[file_record(path, 'required_evidence') for path in [*result['output_paths'], summary]])), encoding='utf-8')
    return manifest


class L1ResponseProductTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temporary.name)
        cls.parents = {}
        requested = dict(baseline=inputs.DEFAULT_BASELINE, resolved_design=inputs.DEFAULT_RESOLVED,
                         mode=inputs.DEFAULT_MODE, source=inputs.DEFAULT_SOURCE)
        records = {name: file_record(path, 'required_evidence') for name, path in requested.items()}
        for passed in (True, False):
            case = cls.root/str(passed)
            provider = fixture.MassFilterL1Tests._controlled_provider(case/'artifacts/components/rf_multipole_ion_optics', passed=passed)
            session = InertSession(case/('20261203_120000__test__python__l1-'+str(passed).lower()))
            with patch.object(app, '_source_package_root', return_value=provider), \
                    patch('msplatform.execution.owner.run_managed_stage', side_effect=AssertionError('managed call')):
                result = app._run_action(session, requested=requested, original_records=records, stage=dict(limits={}))
            cls.parents[passed] = session, publish_software_records(session, result), result, provider

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def test_complete_pass_fail_checkpoints_and_frozen_contract_are_current_only(self):
        for passed, (session, manifest, result, _) in self.parents.items():
            with self.subTest(passed=passed):
                self.assertEqual(result['status'], 'success' if passed else 'failed')
                self.assertEqual(session.operations, ['prepare', 'simulation', 'analysis'])
                request = json.loads((session.input_dir/'analysis_request.json').read_text())
                self.assertEqual(request['schema_version'], 3)
                self.assertIn('pyarrow', request['distribution_names'])
                self.assertEqual(json.loads((session.result_dir/'analysis_execution.json').read_text())['schema_version'], 3)
                report = json.loads((session.result_dir/'mass-filter__functional-metrics.json').read_text())
                rows = product.read_response_reference(session.result_dir, report['response_samples'], solver='L1')
                self.assertEqual((len(rows), {row['particles'] for row in rows}), (29, {100}))
                self.assertFalse(list(session.result_dir.glob('*.csv')))
                self.assertNotIn('mass_samples_Th', report['sampled_response_analysis'])
                parent = app._analysis_parent(manifest)
                self.assertEqual(parent['response_format'], 'parquet')
                self.assertEqual(parent['records']['original_response']['sha256'], session.inputs['response_for_analysis']['sha256'])

    def test_current_analysis_copies_same_checkpoint_without_simulation(self):
        source, manifest, _, provider = self.parents[True]
        parent = app._analysis_parent(manifest)
        child = InertSession(self.root/'20261203_120001__analysis__python__l1-child')
        with patch.object(app, '_source_package_root', return_value=provider):
            result = app._analysis_action(child, parent=parent, stage=dict(limits={}))
        self.assertEqual((result['status'], child.operations), ('success', ['analysis']))
        name = product.FILENAMES['L1']
        self.assertEqual((source.result_dir/name).read_bytes(), (child.result_dir/name).read_bytes())

    def test_historical_csv_is_exact_read_only_input_to_one_new_typed_child(self):
        source, _, _, provider = self.parents[True]
        legacy = InertSession(self.root/'20261110_120000__test__python__historical-l1')
        for name in ('baseline', 'resolved_design', 'mode', 'source'):
            path = legacy.input_dir/(name+'.json')
            shutil.copyfile(Path(source.inputs[name]['path']), path)
            legacy.add_input(name, file_record(path, 'required_evidence'))
        response = legacy.result_dir/'mass-response__finite-length.csv'
        rows = product.read_response_samples(source.result_dir/product.FILENAMES['L1'], solver='L1')
        with response.open('w', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=product.COLUMNS)
            writer.writeheader(); writer.writerows(rows)
        legacy.add_input('response_for_analysis', file_record(response, 'required_evidence'))
        config = json.loads(legacy.run_config.read_text())
        config['parameters'] = dict(lifecycle_stage='complete', frozen_request_schema_version=2)
        config['frozen_python_analysis'] = dict(request_schema_version=2)
        legacy.run_config.write_text(json.dumps(config))
        manifest = publish_software_records(legacy, dict(status='success', summary=dict(functional_gate='PASS'), output_paths=[response]))
        before = {path: path.read_bytes() for path in legacy.run_dir.rglob('*') if path.is_file()}
        parent = app._analysis_parent(manifest)
        self.assertEqual(parent['response_format'], 'recorded_csv')
        child = InertSession(self.root/'20261203_120002__analysis__python__history-child')
        with patch.object(app, '_source_package_root', return_value=provider):
            result = app._analysis_action(child, parent=parent, stage=dict(limits={}))
        self.assertEqual((result['status'], child.operations), ('success', ['analysis']))
        self.assertEqual(product.read_response_samples(child.result_dir/product.FILENAMES['L1'], solver='L1'), rows)
        self.assertTrue(all(path.read_bytes() == data for path, data in before.items()))
        self.assertFalse(list(child.result_dir.glob('*.csv')))

    def test_mixed_unknown_checkpoint_versions_have_no_csv_fallback(self):
        for version in (True, 2.0, 3.0, 4):
            with self.subTest(version=version), self.assertRaises(ValueError):
                app._parent_response_filename(dict(schema_version=2, parameters=dict(frozen_request_schema_version=version),
                                                   frozen_python_analysis=dict(request_schema_version=3)))


class L1ParentFormatTests(unittest.TestCase):
    def test_stopped_typed_analysis_checkpoint_needs_no_report_but_requires_owner_proof(self):
        # Ordinary file fixture for a failure before any analyzer process starts.
        # Actual managed failure/reuse is covered by the existing Store test.
        with tempfile.TemporaryDirectory() as temporary:
            session = InertSession(Path(temporary)/'20261203_120011__analysis__python__stopped-checkpoint')
            for name in ('baseline', 'resolved_design', 'mode', 'source'):
                path = session.input_dir/(name+'.json')
                path.write_text('{}')
                session.add_input(name, file_record(path, 'required_evidence'))
            response = session.result_dir/product.FILENAMES['L1']
            product.write_response_samples(response, [dict(mass_Th=100., particles=100, transmitted=100,
                transmission_fraction=1.)], solver='L1')
            session.add_input('response_for_analysis', file_record(response, 'required_evidence'))
            config = json.loads(session.run_config.read_text())
            config['parameters']['lifecycle_stage'] = 'analysis_execution'
            config['frozen_python_analysis'] = dict(request_schema_version=3)
            session.run_config.write_text(json.dumps(config))
            failure = session.result_dir/'failure_context.json'
            failure.write_text(json.dumps(dict(schema_version=2, role='rf_mass_filter_l1_failure_context',
                status='failed', failure_stage='analysis_execution', threshold_result_eligible=False, model_level='L1')))
            completion = session.result_dir/'execution_completion.json'
            completion.write_text(json.dumps(dict(schema_version=2, role='managed_stage_completion',
                run_id=session.run_dir.name, status='failed', run_config=file_record(session.run_config),
                writer_completion=dict(operations=[], resource_releases=[]))))
            result = dict(status='failed', summary=dict(writers_stopped=True), output_paths=[response, failure, completion])
            manifest = publish_software_records(session, result)
            before = {path: path.read_bytes() for path in session.run_dir.rglob('*') if path.is_file()}
            parent = app._analysis_parent(manifest)
            self.assertTrue(parent['checkpoint_only'])
            self.assertNotIn('response_report', parent['records'])
            self.assertEqual({path: path.read_bytes() for path in before}, before)
            for mutate in ('unstopped', 'wrong-failure', 'complete-without-report', 'wrong-owner'):
                with self.subTest(mutate=mutate):
                    for path, data in before.items():
                        path.write_bytes(data)
                    if mutate == 'unstopped':
                        result['summary'] = dict(writers_stopped=False)
                    elif mutate == 'wrong-failure':
                        data = json.loads(failure.read_text())
                        data['failure_stage'] = 'simulation'
                        failure.write_text(json.dumps(data))
                    elif mutate == 'wrong-owner':
                        data = json.loads(completion.read_text())
                        data['run_id'] = 'different-owner'
                        completion.write_text(json.dumps(data))
                    else:
                        config['parameters']['lifecycle_stage'] = 'complete'
                        session.run_config.write_text(json.dumps(config))
                        result['summary'] = dict(functional_gate='FAIL', writers_stopped=True)
                    manifest = publish_software_records(session, result)
                    with self.assertRaises(ValueError):
                        app._analysis_parent(manifest)
                    result['summary'] = dict(writers_stopped=True)

    def test_recorded_relative_file_records_resolve_without_rewriting_history(self):
        with tempfile.TemporaryDirectory() as temporary:
            session = InertSession(Path(temporary)/'20261110_120009__test__python__relative-history')
            for name in ('baseline', 'resolved_design', 'mode', 'source'):
                path = session.input_dir/(name+'.json')
                path.write_text('{}')
                session.add_input(name, file_record(path, 'required_evidence'))
            response = session.result_dir/'mass-response__finite-length.csv'
            response.write_text('mass_Th,particles,transmitted,transmission_fraction\n100,100,100,1\n')
            session.add_input('response_for_analysis', file_record(response, 'required_evidence'))
            config = json.loads(session.run_config.read_text())
            config['parameters'] = dict(lifecycle_stage='complete', frozen_request_schema_version=2)
            config['frozen_python_analysis'] = dict(request_schema_version=2)
            session.run_config.write_text(json.dumps(config))
            manifest = publish_software_records(session, dict(status='success', summary=dict(functional_gate='PASS'), output_paths=[response]))
            document = json.loads(manifest.read_text())
            for record in [document['run_config'], *document['inputs'].values(), *document['outputs']]:
                record['path'] = str(Path(record['path']).relative_to(session.run_dir))
            manifest.write_text(json.dumps(document))
            before = {path: path.read_bytes() for path in session.run_dir.rglob('*') if path.is_file()}
            parent = app._analysis_parent(manifest)
            self.assertTrue(all(Path(row['path']).is_absolute() for row in parent['records'].values()))
            self.assertEqual(parent['records']['original_response']['path'], str(response))
            self.assertTrue(all(path.read_bytes() == data for path, data in before.items()))

    def test_current_marker_with_only_csv_is_rejected_without_fallback(self):
        with tempfile.TemporaryDirectory() as temporary:
            session = InertSession(Path(temporary)/'20261203_120009__test__python__mixed-format')
            for name in ('baseline', 'resolved_design', 'mode', 'source'):
                path = session.input_dir/(name+'.json')
                path.write_text('{}')
                session.add_input(name, file_record(path, 'required_evidence'))
            stale = session.result_dir/'mass-response__finite-length.csv'
            stale.write_text('mass_Th,particles,transmitted,transmission_fraction\n100,100,100,1\n')
            session.add_input('response_for_analysis', file_record(stale, 'required_evidence'))
            config = json.loads(session.run_config.read_text())
            config['parameters']['lifecycle_stage'] = 'complete'
            config['frozen_python_analysis'] = dict(request_schema_version=3)
            session.run_config.write_text(json.dumps(config))
            manifest = publish_software_records(session, dict(status='success', summary=dict(functional_gate='PASS'), output_paths=[stale]))
            with self.assertRaisesRegex(ValueError, 'does not bind its original response'):
                app._analysis_parent(manifest)
