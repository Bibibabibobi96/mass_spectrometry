"""SIMION native-event response semantics through ordinary recorded software controls."""
from __future__ import annotations

import csv
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from msplatform.applications.rf_mass_filter_evaluation import write_simion_evaluation
from msplatform.results.rf_mass_filter_scan import read_simion_scan
from msplatform.contracts.particle_events import PARTICLE_STATE_COLUMNS
from msplatform.io.rf_transport_observations import TRANSPORT_TABLE_FORMAT, publish_state_wire


PROJECT = Path(__file__).resolve().parents[4]/'src/msplatform/components/rf_multipole'


def recorded_simion_scan(root: Path, *, passed: bool = True, count: int = 5) -> dict[str, Path]:
    """Explicit ION11/event vectors including a terminal loss at t=0; no native claim."""
    root.mkdir(parents=True, exist_ok=True)
    baseline, mode = root/'baseline.json', root/'mode.json'
    shutil.copyfile(PROJECT/'variants/quadrupole/config/baseline.json', baseline)
    shutil.copyfile(PROJECT/'config/modes/quadrupole_mass_filter_reference.json', mode)
    contract = json.loads(mode.read_text())
    particles, state = root/'particles.ion', root/'states.csv'
    ions, events = [], []
    for mass, fraction in zip(contract['mass_scan_spec']['paired_source_masses_Th'],
                              [0, .2, 1, 1, .8, .2, 0] if passed else [0]*7):
        for index in range(count):
            ions.append([0, mass, 1, 0, 0, 0, 0, 0, 1, 1, 1])
            particle_id = len(ions)
            events.append([particle_id, 'source', 'source', 0])
            events.append([particle_id, 'terminal', 'transmitted' if index < round(count*fraction) else 'lost',
                           0 if particle_id == 1 else 12.5])
    with particles.open('w', newline='') as stream:
        csv.writer(stream).writerows(ions)
    with state.open('w', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['particle_id', 'event', 'status', 'time_us'])
        writer.writerows(events)
    return dict(state=state, particles=particles, baseline=baseline, mode=mode)


def publish_fixture_state(wire: Path) -> Path:
    """Supply complete native columns without changing fixture outcomes."""
    with wire.open(newline="") as stream:
        samples = list(csv.DictReader(stream))
    full_wire = wire.with_name('full_native_wire.csv')
    with full_wire.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=PARTICLE_STATE_COLUMNS)
        writer.writeheader()
        for row in samples:
            writer.writerow({**dict.fromkeys(PARTICLE_STATE_COLUMNS, 0), **row,
                             'terminal_reason': 'none'})
    state = wire.with_suffix('.parquet')
    publish_state_wire(full_wire, state, solver='SIMION')
    return state


class SimionMassFilterEvaluationTests(unittest.TestCase):
    def test_t_zero_loss_and_source_rows_keep_full_native_population(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            paths = recorded_simion_scan(root)
            before = {name: path.read_bytes() for name, path in paths.items()}
            observed = read_simion_scan(paths['state'], paths['particles'], paths['baseline'], paths['mode'])
            typed = publish_fixture_state(paths['state'])
            typed_response = read_simion_scan(typed, paths['particles'], paths['baseline'], paths['mode'],
                                              state_format=TRANSPORT_TABLE_FORMAT)
            self.assertEqual(typed_response['response'], observed['response'])
            self.assertEqual(len(observed['response']), 7)
            self.assertTrue(all(row['particles'] == 5 for row in observed['response']))
            self.assertEqual(observed['response'][0]['transmitted'], 0)
            metrics = write_simion_evaluation(*[paths[name] for name in ('state', 'particles', 'baseline', 'mode')],
                root/'response.parquet', root/'metrics.json', root/'response.png')
            self.assertEqual(metrics['status'], 'PASS')
            self.assertEqual(metrics['particles_per_mass'], 5)
            self.assertTrue(all(path.read_bytes() == before[name] for name, path in paths.items()))

    def test_original_duplicate_missing_terminal_and_native_id_errors(self):
        with tempfile.TemporaryDirectory() as temporary:
            paths = recorded_simion_scan(Path(temporary))
            state = paths['state']
            rows = list(csv.reader(state.read_text().splitlines()))
            for changed, message in (
                (rows+[rows[2]], 'duplicate terminal'),
                ([row for index, row in enumerate(rows) if index != 2], 'exactly one terminal'),
                ([row for row in rows if row[0] != '35'], 'particle IDs differ'),
                (rows[:2]+[['1', 'terminal', 'TRANSMITTED', '0']]+rows[3:], 'unknown terminal status'),
            ):
                with state.open('w', newline='') as stream:
                    csv.writer(stream).writerows(changed)
                with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                    read_simion_scan(paths['state'], paths['particles'], paths['baseline'], paths['mode'])

    def test_reports_cannot_replace_recorded_inputs_or_one_another(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            paths = recorded_simion_scan(root)
            args = [paths[name] for name in ('state', 'particles', 'baseline', 'mode')]
            before = {path: path.read_bytes() for path in args}
            for output in args:
                with self.subTest(output=output), self.assertRaisesRegex(ValueError, 'aliases'):
                    write_simion_evaluation(*args, output, root/'metrics.json', root/'response.png')
            link = root/'linked.json'
            os.link(paths['mode'], link)
            with self.assertRaisesRegex(ValueError, 'aliases'):
                write_simion_evaluation(*args, root/'response.csv', link, root/'response.png')
            with self.assertRaisesRegex(ValueError, 'aliases'):
                write_simion_evaluation(*args, root/'same.json', root/'metrics.json', root/'same.json')
            self.assertTrue(all(path.read_bytes() == data for path, data in before.items()))

    def test_offcheckout_worker_writes_fail_evidence_and_has_no_old_entry(self):
        repo = PROJECT.parents[3]
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            package = root/'installed'
            shutil.copytree(repo/'src/msplatform', package/'msplatform', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
            self.assertFalse(any((package/'msplatform/workflows/rf_mass_filter').rglob('*.py')))
            code = r'''
import os,runpy,sys
from pathlib import Path
package=Path(sys.argv[1]);author=Path(sys.argv[2]);module=sys.argv[3]
def deny(event,args):
 if event=='open' and args and isinstance(args[0],(str,bytes)) and Path(os.fsdecode(args[0])).resolve().is_relative_to(author):raise AssertionError('author source opened')
sys.addaudithook(deny);sys.path.insert(0,str(package));sys.argv=[module,*sys.argv[4:]]
runpy.run_module(module,run_name='__main__')
'''
            for passed in (True, False):
                case_root = root/str(passed)
                paths = recorded_simion_scan(case_root, passed=passed)
                paths['state'] = publish_fixture_state(paths['state'])
                paths.update(response=case_root/'response.parquet', metrics=case_root/'metrics.json', figure=case_root/'response.png')
                flags = [value for name, path in paths.items() for value in ('--'+name, str(path))]
                result = subprocess.run([sys.executable, '-I', '-B', '-c', code, str(package), str(repo/'src'),
                    'msplatform.applications._rf_simion_mass_filter_evaluation_worker',
                    '--state-format', TRANSPORT_TABLE_FORMAT, *flags], cwd=root,
                    capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 0 if passed else 1, result.stderr)
                self.assertIn('SIMION_MASS_FILTER_FUNCTIONAL='+('PASS' if passed else 'FAIL'),
                              result.stdout if passed else result.stderr)
                self.assertTrue(all(paths[name].is_file() for name in ('response', 'metrics', 'figure')))
            negative = subprocess.run([sys.executable, '-I', '-B', '-c', code, str(package), str(repo/'src'),
                'msplatform.workflows.rf_mass_filter.evaluate_simion', '--help'], cwd=root,
                capture_output=True, text=True, timeout=30)
            self.assertEqual(negative.returncode, 1)
            self.assertIn('No module named', negative.stderr)
