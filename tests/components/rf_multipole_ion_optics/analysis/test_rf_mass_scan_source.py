"""Portable RF source author binding, source preservation and actual private worker transport."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from msplatform.applications.rf_mass_scan_source import generate_comsol_cases, generate_simion_scan
from msplatform.inputs.rf_mass_scan import paired_source_masses


PROJECT = Path(__file__).resolve().parents[4]/'src/msplatform/components/rf_multipole'


class RFMassScanSourceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source = self.root/'source.ion'
        self.mode = self.root/'mode.json'
        shutil.copyfile(PROJECT/'variants/quadrupole/config/particles/official_fixed_100.ion', self.source)
        shutil.copyfile(PROJECT/'config/modes/quadrupole_mass_filter_reference.json', self.mode)

    def test_current_worker_help_and_retired_worker_modules(self):
        package = self.root / "installed"
        repo = PROJECT.parents[3]
        shutil.copytree(repo / "src/msplatform", package / "msplatform",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        code = "import runpy,sys;sys.path.insert(0,sys.argv[1]);sys.argv=sys.argv[2:];runpy.run_module(sys.argv[0],run_name='__main__')"
        for name in ("_rf_mass_filter_evaluation_worker", "_rf_mass_filter_l1_worker",
                     "_rf_mass_scan_source_worker", "_rf_simion_mass_filter_evaluation_worker"):
            with self.subTest(worker=name):
                current = subprocess.run([sys.executable, "-I", "-c", code, str(package),
                                          "msplatform.applications." + name, "--help"],
                                         cwd=self.root, capture_output=True, text=True, timeout=30)
                self.assertEqual(current.returncode, 0, current.stderr)
                old = subprocess.run([sys.executable, "-I", "-c", code, str(package),
                                      "msplatform.execution." + name, "--help"],
                                     cwd=self.root, capture_output=True, text=True, timeout=30)
                self.assertNotEqual(old.returncode, 0)
                self.assertIn("No module named", old.stderr)

    def test_exact_resolved_hardlink_and_report_aliases_preserve_inputs(self):
        original = self.source.read_bytes(), self.mode.read_bytes()
        for alias in (self.source, self.mode, self.root/'unused/../source.ion'):
            with self.subTest(alias=alias), self.assertRaisesRegex(ValueError, 'aliases'):
                generate_simion_scan(self.source, self.mode, alias, self.root/'metadata.json')
        link = self.root/'linked.ion'
        os.link(self.source, link)
        with self.assertRaisesRegex(ValueError, 'aliases'):
            generate_simion_scan(self.source, self.mode, link, self.root/'metadata.json')
        for metadata in (self.source, self.mode, self.root/'scan.ion'):
            with self.subTest(metadata=metadata), self.assertRaisesRegex(ValueError, 'aliases'):
                generate_simion_scan(self.source, self.mode, self.root/'scan.ion', metadata)
        cases = self.root/'cases'
        cases.mkdir()
        collision = cases/'mass_96_Th.ion'
        shutil.copyfile(self.source, collision)
        with self.assertRaisesRegex(ValueError, 'aliases'):
            generate_comsol_cases(collision, self.mode, cases, self.root/'cases.json')
        for metadata in (self.source, self.mode, cases/'mass_96_Th.ion'):
            with self.subTest(comsol_metadata=metadata), self.assertRaisesRegex(ValueError, 'aliases'):
                generate_comsol_cases(self.source, self.mode, cases, metadata)
        self.assertEqual((self.source.read_bytes(), self.mode.read_bytes()), original)
        self.assertEqual(collision.read_bytes(), original[0])
        self.assertFalse((self.root/'scan.ion').exists())
        self.assertFalse((self.root/'metadata.json').exists())

    def test_author_is_explicit_current_mode_without_schema_alias(self):
        original = json.loads(self.mode.read_text())
        for version in (True, 1, 2, 4, '3'):
            with self.subTest(version=version), self.assertRaisesRegex(ValueError, 'current schema3'):
                paired_source_masses(dict(original, schema_version=version))
        self.assertEqual(paired_source_masses(original), original['mass_scan_spec']['paired_source_masses_Th'])

    def test_actual_worker_uses_offcheckout_current_package_and_old_modules_are_absent(self):
        repo = PROJECT.parents[3]
        package = self.root/'installed'
        shutil.copytree(repo/'src/msplatform', package/'msplatform', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        worker = 'msplatform.applications._rf_mass_scan_source_worker'
        code = r'''
import os,runpy,sys
from pathlib import Path
package=Path(sys.argv[1]);author=Path(sys.argv[2]);module=sys.argv[3]
def deny(event,args):
 if event=='open' and args and isinstance(args[0],(str,bytes)) and Path(os.fsdecode(args[0])).resolve().is_relative_to(author):raise AssertionError('author source opened')
sys.addaudithook(deny);sys.path.insert(0,str(package));sys.argv=[module,*sys.argv[4:]]
runpy.run_module(module,run_name='__main__')
'''
        for solver, flags, expected in (
            ('simion', ['--output', str(self.root/'scan.ion')], 'MASS_SCAN_PARTICLES=PASS MASSES=7 PARTICLES=700'),
            ('comsol', ['--output-dir', str(self.root/'cases')], 'COMSOL_MASS_CASES=PASS CASES=7'),
        ):
            args = [solver, '--source', str(self.source), '--mode', str(self.mode),
                    '--metadata', str(self.root/(solver+'.json')), *flags]
            result = subprocess.run([sys.executable, '-I', '-B', '-c', code, str(package), str(repo/'src'), worker, *args],
                                    cwd=self.root, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), expected)
        for old in ('prepare_simion_scan', 'prepare_comsol_scan'):
            result = subprocess.run([sys.executable, '-I', '-B', '-c', code, str(package), str(repo/'src'),
                                     'msplatform.workflows.rf_mass_filter.'+old, '--help'],
                                    cwd=self.root, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 1)
            self.assertIn('No module named', result.stderr)
