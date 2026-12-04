"""Dual-cone Program terminal codes in the actual trajectory projection."""
from __future__ import annotations
import argparse
import csv
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from types import SimpleNamespace
from msplatform.applications import dual_cone_trajectory_projection as projection
from msplatform.adapters.simion.dual_cone_trajectory import read_terminal_rows
from msplatform.analysis.dual_cone_trajectory import classify_terminal_rows


def write_rows(path, fields, rows):
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


class TrajectoryProjectionTests(unittest.TestCase):
    def test_portable_read_rejects_source_change_before_output(self):
        import matplotlib.axes
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            trajectory, final, image = root/'trajectory.csv', root/'final.csv', root/'projection.png'
            write_rows(trajectory, ('ion_number','x_mm','y_mm','z_mm'), [
                dict(ion_number=1, x_mm=25.5, y_mm=25.5, z_mm=3)])
            write_rows(final, ('ion_number','splat'), [dict(ion_number=1, splat=1)])
            parser = argparse.ArgumentParser()
            projection.add_projection_arguments(parser)
            args = parser.parse_args(['--historical-translation-only', '--trajectory', str(trajectory),
                                      '--final-state', str(final), '--output', str(image)])
            original = matplotlib.axes.Axes.add_collection
            changed = []
            def mutate(axis, collection, *values, **kwargs):
                if not changed:
                    trajectory.write_bytes(trajectory.read_bytes() + b'\n')
                    changed.append(True)
                return original(axis, collection, *values, **kwargs)
            with mock.patch.object(projection, 'os', SimpleNamespace(name='posix')), \
                    mock.patch.object(matplotlib.axes.Axes, 'add_collection', mutate), \
                    self.assertRaises((ValueError, AssertionError)):
                projection.run_projection(args)
            self.assertTrue(changed)
            self.assertFalse(image.exists())
            with mock.patch.object(projection, 'os', SimpleNamespace(name='posix')):
                self.assertEqual(projection.run_projection(args), 0)
            self.assertTrue(image.is_file())

    def test_output_cannot_replace_any_input(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            paths = {name: root / (name + '.png') for name in
                     ('trajectory', 'final-state', 'placement', 'geometry', 'numerics')}
            for path in paths.values():
                path.write_bytes(b'original')
            for name, output in paths.items():
                args = ['--trajectory', str(paths['trajectory']), '--final-state', str(paths['final-state']),
                        '--placement', str(paths['placement']), '--geometry', str(paths['geometry']),
                        '--numerics', str(paths['numerics']), '--output', str(output)]
                parser = argparse.ArgumentParser()
                projection.add_projection_arguments(parser)
                with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'must not overwrite'):
                    projection.run_projection(parser.parse_args(args))
                self.assertEqual(output.read_bytes(), b'original')

    def test_reader_preserves_terminal_codes_and_missing_records(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'final.csv'
            write_rows(path, ('ion_number', 'splat'), [
                dict(ion_number=i, splat=code) for i, code in ((1,1),(2,0),(3,2),(4,3),(9,1))])
            groups, unsampled = classify_terminal_rows(read_terminal_rows(path), {1,2,3,4,5})
            self.assertEqual(groups, dict(arrived={1}, unknown={2,5}, timeout={3}, coverage_loss={4}))
            self.assertEqual(unsampled, 1)
            self.assertEqual(set.union(*groups.values()), {1,2,3,4,5})
            for rows in ([dict(ion_number=1, splat=0), dict(ion_number=1, splat=1)],
                         [dict(ion_number=1, splat=4)]):
                write_rows(path, ('ion_number', 'splat'), rows)
                with self.assertRaises(ValueError):
                    classify_terminal_rows(read_terminal_rows(path), {1})

    def test_actual_plot_and_cli_do_not_label_unknown_as_physical_loss(self):
        import matplotlib.axes
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            trajectory, final, image = root/'trajectory.csv', root/'final.csv', root/'projection.png'
            write_rows(trajectory, ('ion_number','x_mm','y_mm','z_mm'), [
                dict(ion_number=i, x_mm=25.5, y_mm=25.5, z_mm=2+i) for i in (1,2,3,4,5)])
            write_rows(final, ('ion_number','splat'), [
                dict(ion_number=i, splat=code) for i,code in ((1,1),(2,0),(3,2),(4,3),(9,1))])
            args = ['plot_simion_trajectory_projection.py', '--historical-translation-only',
                '--trajectory', str(trajectory), '--final-state', str(final), '--output', str(image)]
            titles, collections, blocked_writes = [], [], []
            old_title, old_add = matplotlib.axes.Axes.set_title, matplotlib.axes.Axes.add_collection
            def capture_title(axis, label, *values, **kwargs):
                titles.append(label)
                return old_title(axis, label, *values, **kwargs)
            def capture_collection(axis, collection, *values, **kwargs):
                if not blocked_writes:
                    for source in (trajectory, final):
                        try:
                            with source.open('ab'):
                                pass
                        except PermissionError:
                            blocked_writes.append(source)
                collections.append((collection.get_label(), len(collection.get_segments())))
                return old_add(axis, collection, *values, **kwargs)
            before = (trajectory.read_bytes(), final.read_bytes())
            with mock.patch.object(sys, 'argv', args), mock.patch.object(matplotlib.axes.Axes, 'set_title', capture_title), \
                 mock.patch.object(matplotlib.axes.Axes, 'add_collection', capture_collection):
                parser = argparse.ArgumentParser()
                projection.add_projection_arguments(parser)
                self.assertEqual(projection.run_projection(parser.parse_args(args[1:])), 0)
            self.assertEqual(collections[:4], [('terminal plane',1), ('unknown or missing final state',2),
                ('time limit',1), ('gas-support loss',1)])
            self.assertEqual(blocked_writes, [trajectory, final])
            self.assertIn('terminal rows without tracks=1', titles[0])
            self.assertIn('physical wall loss is not separately identified', titles[0])
            self.assertEqual((trajectory.read_bytes(), final.read_bytes()), before)
            cli = subprocess.run([sys.executable, '-B', '-X', 'utf8', '-m',
                'msplatform', 'dual-cone-trajectory-projection', *args[1:]],
                cwd=root, timeout=30, capture_output=True, text=True, encoding='utf-8', check=False)
            self.assertEqual(cli.returncode, 0, cli.stdout + cli.stderr)
            self.assertIn('SIMION_TRAJECTORY_PROJECTION=PASS', cli.stdout)
            self.assertTrue(image.is_file())
            self.assertEqual((trajectory.read_bytes(), final.read_bytes()), before)


if __name__ == '__main__':
    unittest.main()
