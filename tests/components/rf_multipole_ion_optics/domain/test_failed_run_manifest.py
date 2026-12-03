"""Analytic RF application and evidence boundaries without a managed or native run."""
from __future__ import annotations

import csv
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from msplatform.applications import rf_analytic_transport as app
from msplatform.components.rf_multipole import ideal_transport
from msplatform.io.manifest_records import file_record
from msplatform.results import rf_analytic_transport as product
from msplatform.results import rf_round_rod_screen as screen
from msplatform.results.export import export_csv


class AnalyticSession:
    """Inert Store session seam; executes the real scientific publication action."""
    def __init__(self, root):
        self.input_dir = root / 'inputs'
        self.result_dir = root / 'results'
        self.result_dir.mkdir(parents=True)
        self.inputs = {}

    def declare_file(self, path, role):
        return path

    def add_input(self, name, record):
        self.inputs[name] = record


class TransportRunArtifactsTest(unittest.TestCase):
    def test_l1_l2_rejects_unsupported_designs_before_store(self):
        with patch.object(app, 'run_managed_stage', side_effect=AssertionError('Store reached')):
            for profile in ('quadrupole_no_acceleration_full_length', 'hexapole_segmented_rod_axial_acceleration'):
                with self.subTest(profile=profile), self.assertRaisesRegex(ValueError, 'L1/L2 transport only supports'):
                    app.run_ideal_transport(design_profile_id=profile, context=None, run_id='unused',
                                            committed_new_bytes=0, artifact_store=object())

    def test_success_freezes_inputs_and_uses_original_science_and_writer(self):
        selection = app._selection('hexapole_no_acceleration_full_length')
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            session = AnalyticSession(root / 'consumer')
            evaluated = []
            original = ideal_transport.evaluate_contract
            def evaluate(contract):
                value = original(contract)
                evaluated.append(value)
                return value
            with patch.object(ideal_transport, 'evaluate_contract', side_effect=evaluate):
                result = app._action(session, selection=selection, implementation={})
            metrics, rows = evaluated[0]
            reference = product.write_results(metrics, rows, root / 'control')
            for name in ('ideal_transport_metrics.json', 'particle_events.parquet'):
                self.assertEqual((session.result_dir / name).read_bytes(), (root / 'control' / name).read_bytes())
            table = product.read_events(session.result_dir, result['summary']['particle_events_product'])
            self.assertEqual(table.num_rows, len(rows))
            report = session.result_dir.parent / 'summary.json'
            report.write_text(json.dumps(result['summary']), encoding='utf-8')
            exported = Path(export_csv("rf-analytic-events", report, root/'export.csv')["path"])
            original = root/'original.csv'
            with original.open('w', encoding='utf8', newline='') as stream:
                writer = csv.DictWriter(stream, fieldnames=product.FIELDS)
                writer.writeheader()
                writer.writerows({key: row[key] for key in product.FIELDS} for row in rows)
            self.assertEqual(exported.read_bytes(), original.read_bytes())
            self.assertFalse((session.result_dir/'particle_events.csv').exists())
            with self.assertRaisesRegex(ValueError, 'outside'):
                export_csv("rf-analytic-events", report, session.result_dir/'forbidden.csv')
            corrupted = root/'control'/reference['path']
            data = corrupted.read_bytes()
            corrupted.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
            with self.assertRaises((ValueError, AssertionError)):
                product.read_events(root/'control', reference)
            self.assertEqual(result['status'], 'success')
            self.assertEqual(result['summary']['rf_transmission'], metrics['cases']['rf_on']['transmission_fraction'])
            self.assertEqual(json.loads(Path(session.inputs['resolved_design']['path']).read_text()), selection['resolved_design'])

    def test_one_common_stage_route_has_no_native_operation_or_private_terminal_owner(self):
        store = object()
        scope = dict(store=store, retain_source_assets=False)
        with patch.object(app, 'current_managed_native_store', return_value=scope), \
                patch.object(app, 'run_managed_stage', return_value={'status': 'success'}) as managed:
            result = app.run_ideal_transport(design_profile_id='hexapole_no_acceleration_full_length',
                context=None, run_id='20261203_120000__test__python__analytic-l1', committed_new_bytes=1024, artifact_store=store)
        self.assertEqual(result['status'], 'success')
        self.assertEqual(managed.call_count, 1)
        arguments = managed.call_args.kwargs
        self.assertEqual(arguments['expected_operation_ids'], ())
        self.assertEqual(arguments['descriptor']['mode'], 'transport_no_collision')
        self.assertTrue(all('workflows' not in row['path'] for row in arguments['commitment_inputs']))

    def test_scientific_failure_preserves_outputs_for_common_terminal_owner(self):
        selection = app._selection('hexapole_no_acceleration_full_length')
        with tempfile.TemporaryDirectory() as temporary:
            session = AnalyticSession(Path(temporary))
            original = ideal_transport.evaluate_contract
            def failed(contract):
                metrics, rows = original(contract)
                return dict(metrics, status='FAIL'), rows
            with patch.object(ideal_transport, 'evaluate_contract', side_effect=failed):
                result = app._action(session, selection=selection, implementation={})
            self.assertEqual(result['status'], 'failed')
            self.assertTrue(all(Path(path).is_file() for path in result['required_output_paths']))
            self.assertFalse((session.result_dir.parent / 'run_manifest.json').exists())

    def test_round_rod_screen_rejects_another_structure_with_same_project_owner(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / 'source'
            (source / 'inputs').mkdir(parents=True)
            design = source / 'inputs/multipole_resolved_design.json'
            design.write_text(json.dumps({'identity': {'project_id': 'rf_multipole_ion_optics', 'radial_order_n': 3}}))
            config = source / 'run_config.json'
            identity = dict(run_id='source', project='rf_multipole_ion_optics', mode='round_rod_field_screen')
            config.write_text(json.dumps(identity))
            manifest = source / 'run_manifest.json'
            manifest.write_text(json.dumps(dict(identity, status='success', run_config=file_record(config), outputs=[file_record(design)])))
            with self.assertRaisesRegex(ValueError, 'structural identity'):
                screen.load_source(manifest, expected_design={'identity': {'project_id': 'rf_multipole_ion_optics', 'radial_order_n': 4}})

    def test_ideal_transport_api_uses_selected_installed_resources_outside_checkout(self):
        repo = Path(__file__).parents[4]
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            package = root / 'installed'
            shutil.copytree(repo / 'src/msplatform', package / 'msplatform', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
            child = r'''
import os,sys
from pathlib import Path
from unittest.mock import patch
package=Path(sys.argv[1]); author=Path(sys.argv[2])
def deny(event,args):
    if event=='open' and args and isinstance(args[0],(str,bytes)):
        if Path(os.fsdecode(args[0])).resolve().is_relative_to(author):raise AssertionError('author source opened')
sys.addaudithook(deny)
sys.path.insert(0,str(package))
from msplatform.applications import rf_analytic_transport as app
assert Path(app.__file__).is_relative_to(package)
with patch.object(app,'_run',side_effect=lambda **kw: kw['selection']):
    result=app.run_ideal_transport(design_profile_id='hexapole_no_acceleration_full_length',context=None,run_id='unused',committed_new_bytes=0)
assert result['resolved_design']['identity']['radial_order_n']==3
for name in ('rf_ideal_transport','rf_round_rod_transport','rf_transport_artifacts'):
    import importlib.util
    assert importlib.util.find_spec('msplatform.workflows.'+name) is None
'''
            result = subprocess.run([sys.executable, '-I', '-B', '-c', child, str(package), str(repo / 'src')],
                                    cwd=root, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
