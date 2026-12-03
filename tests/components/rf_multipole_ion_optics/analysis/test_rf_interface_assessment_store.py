"""Real recorded RF assessment publication; no solver or simulated native output."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from msplatform.applications.rf_interface_assessment import assess_integration
from msplatform.inputs.rf_interface_assessment import RFInterfaceAssessmentRequest
from msplatform.io.manifest_records import file_record
from tests.components.rf_multipole_ion_optics.analysis import test_interface_integration_gate as phase_fixture


class RFInterfaceAssessmentStoreTests(unittest.TestCase):
    def setUp(self):
        fixture = phase_fixture.TransportPhaseDiagnosticsTests('test_zero_variance_correlation_is_null_in_strict_json')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.root, self.store = fixture.root, fixture.store
        phase = fixture.export()
        report = json.loads(Path(phase['summary_record']['path']).read_bytes())
        targets = {key: .1 for key in ('cross_solver_transmission_absolute_difference',
            'cross_solver_relative_mean_tof_difference', 'cross_solver_relative_rms_output_radius_difference',
            'cross_solver_relative_rms_divergence_difference', 'cross_solver_relative_mean_energy_difference')}
        documents = dict(
            component_regression=dict(schema_version=3, role='rf_quadrupole_no_collision_cross_solver_result',
                mode='transport_no_collision', execution_status='success', status='PASS', gates=dict(fixture=True)),
            interface_comparison=dict(schema_version=3, role='rf_quadrupole_interface_readiness_cross_solver_result',
                mode='transport_interface_readiness', execution_status='success', status='PASS', gates=dict(fixture=True), particles=2,
                comparison={key: 0. for key in ('transmission_absolute_difference', 'mean_tof_relative_difference',
                    'rms_radius_relative_difference', 'rms_divergence_relative_difference', 'mean_energy_relative_difference')}),
            field_convergence=dict(status='PASS', **{solver: {region: dict(vector_relative_rms=.01)
                for region in ('entrance_fringe', 'rod_region', 'exit_fringe_and_detector')}
                for solver in ('SIMION_0p2_to_0p1', 'COMSOL_mesh1_to_hmax0p5')}),
            internal_release={**report, 'plane_metrics': {**report['plane_metrics'], 'internal_window_end': report['plane_metrics']['rod_entry']}},
            mode=dict(schema_version=2, mode='transport_interface_readiness', status='cross_solver_qualification_pending',
                interface_acceptance_targets=targets),
            integration_contract=dict(status='frozen', coordinate_transform=dict(fixture=True), timing_contract=dict(fixture=True), acceptance_criteria=dict(fixture=True)))
        self.records = dict(phase_diagnostics=phase['summary_record'])
        for name, value in documents.items():
            if name == 'interface_comparison':
                continue
            path = self.root/(name+'.json')
            path.write_text(json.dumps(value), encoding='utf-8')
            self.records[name] = file_record(path)
        documents['interface_comparison']['inputs'] = dict(mode_contract_sha256=self.records['mode']['sha256'])
        path = self.root/'interface_comparison.json'
        path.write_text(json.dumps(documents['interface_comparison']), encoding='utf-8')
        self.records['interface_comparison'] = file_record(path)

    def run_assessment(self):
        return assess_integration(RFInterfaceAssessmentRequest(**self.records),
            artifact_store=self.store, budget_bytes=32*1024**2)

    def test_existing_phase_store_result_is_consumed_and_scientific_fail_remains_published(self):
        originals = {Path(r['path']): Path(r['path']).read_bytes() for r in self.records.values()}
        first = self.run_assessment()
        self.assertEqual((first['status'], first['scientific_status']), ('succeeded', 'PASS'))
        self.assertEqual(self.store.inspect_run(first['store_run_id']), Path(first['store_run_path']))
        output = Path(first['output_records']['oatof_integration_gate']['path'])
        before = output.read_bytes()
        second = self.run_assessment()
        self.assertNotEqual(first['store_run_id'], second['store_run_id'])
        self.assertEqual(output.read_bytes(), before)
        self.assertEqual(originals, {path: path.read_bytes() for path in originals})
        component = Path(self.records['component_regression']['path'])
        value = json.loads(component.read_bytes()); value['status'] = 'FAIL'; value['gates']['fixture'] = False
        component.write_text(json.dumps(value), encoding='utf-8')
        self.records['component_regression'] = file_record(component)
        failed_science = self.run_assessment()
        self.assertEqual((failed_science['status'], failed_science['scientific_status']), ('succeeded', 'FAIL'))
        self.assertEqual(self.store.run_status(failed_science['store_run_id'])['execution_status'], 'succeeded')
        self.assertEqual(output.read_bytes(), before)

    def test_changed_hash_conflicting_mode_and_historical_schema_are_refused(self):
        mode = Path(self.records['mode']['path']); original = mode.read_bytes()
        mode.write_bytes(original+b' ')
        with patch.object(self.store, 'begin_run') as begin:
            with self.assertRaises((ValueError, AssertionError)):
                self.run_assessment()
            begin.assert_not_called()
        mode.write_bytes(original)
        value = json.loads(original); value['different'] = True
        mode.write_text(json.dumps(value), encoding='utf-8'); self.records['mode'] = file_record(mode)
        with self.assertRaisesRegex(ValueError, 'explicit frozen target mode'):
            self.run_assessment()
        mode.write_bytes(original); self.records['mode'] = file_record(mode)
        component = Path(self.records['component_regression']['path'])
        value = json.loads(component.read_bytes()); value['schema_version'] = 2
        component.write_text(json.dumps(value), encoding='utf-8'); self.records['component_regression'] = file_record(component)
        with self.assertRaisesRegex(ValueError, 'historical results are read-only'):
            self.run_assessment()

    def test_actual_target_failure_and_old_output_api_preserve_originals(self):
        original = {Path(r['path']): Path(r['path']).read_bytes() for r in self.records.values()}
        ids = []
        begin = self.store.begin_run
        def conflicting_target():
            run_id, work = begin(); ids.append(run_id)
            (work/'edge_localization.json').mkdir()
            return run_id, work
        with patch.object(self.store, 'begin_run', side_effect=conflicting_target):
            with self.assertRaises(OSError):
                self.run_assessment()
        self.assertEqual(self.store.run_status(ids[0])['execution_status'], 'failed')
        self.assertEqual(original, {path: path.read_bytes() for path in original})
        external = self.root/'original-output'; external.mkdir()
        target = external/'oatof_integration_gate.json'; target.write_bytes(b'ORIGINAL')
        with self.assertRaises(TypeError):
            assess_integration(**self.records, output_directory=external)
        self.assertEqual(target.read_bytes(), b'ORIGINAL')
        arguments = [sys.executable, '-I', '-B', '-m', 'msplatform.cli', 'rf-interface-assessment',
            '--artifact-root', str(self.store.root), '--reserve-bytes', str(32*1024**2),
            '--output-directory', str(external)]
        for name, record in self.records.items():
            arguments.extend(['--'+name.replace('_', '-'), record['path']])
        rejected = subprocess.run(arguments, cwd=self.root, capture_output=True, text=True, timeout=30)
        self.assertEqual(rejected.returncode, 2)
        self.assertIn('unrecognized arguments: --output-directory', rejected.stderr)
        self.assertEqual(target.read_bytes(), b'ORIGINAL')
