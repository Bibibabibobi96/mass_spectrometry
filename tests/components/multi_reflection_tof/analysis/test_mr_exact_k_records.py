"""Exact-K immutable records and private worker transport; no numerical search."""
from __future__ import annotations

import copy
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from msplatform.applications import mr_exact_k
from msplatform.components.multi_reflection_tof import mirror_exact_k as science
from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.io.manifest_records import file_record
from msplatform.results.mr_exact_k_records import read_exact_k_records, read_exact_k_summary

CONTRACT = Path(__file__).resolve().parents[4] / 'src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json'
RECORDED_CONTRACT = Path(__file__).with_name('fixtures') / 'mr_physical_model_v1.json'


def archive(root, *, current=False):
    """An explicitly inert record-format fixture, with no claimed scientific point."""
    contract = root / ('mr_physical_model_v2.json' if current else 'simion_candidate_two_zone.json')
    contract.write_bytes((CONTRACT if current else RECORDED_CONTRACT).read_bytes())
    parent = root / 'parent_mirror_run_manifest.json'
    parent.write_text('{"fixture":"inert provenance only"}', encoding='utf8')
    config = root / 'run_config.json'
    config.write_text('{}', encoding='utf8')
    summary = root / 'summary.json'
    value = dict(schema_version=3 if current else 2, role='mrtof_exact_k_mirror_energy_operating_point',
        status=science.EXACT_K_SUMMARY_STATUS,
        qualification='solver_neutral_2d_system_selection__not_simion_voltage_authority',
        input={('physical_model' if current else 'contract'):file_record(contract), 'mirror_manifest':file_record(parent)})
    if current:
        value['scientific_status'] = value['status']
        value['status'] = 'success'
    summary.write_text(json.dumps(value), encoding='utf8')
    manifest = root / 'run_manifest.json'
    document = dict(schema_version=2, project='multi_reflection_tof',
        mode='analytic_mirror_exact_k_operating_point', status='success', run_id='inert_record_fixture',
        run_config=file_record(config), inputs={("physical_model" if current else "contract"):file_record(contract), "parent":file_record(parent)},
        outputs=[file_record(summary)])
    manifest.write_text(json.dumps(document), encoding='utf8')
    return manifest, document, value


class ExactKRecordTests(unittest.TestCase):
    def test_current_record_uses_explicit_model_identity_without_old_name(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest, _, value = archive(root, current=True)
            before = {p: p.read_bytes() for p in root.iterdir()}
            records = read_exact_k_records(manifest)
            self.assertEqual(records['model_identity_version'], 3)
            self.assertEqual(records['contract_path'].name, 'mr_physical_model_v2.json')
            self.assertEqual(read_exact_k_summary(records, expected_status=science.EXACT_K_SUMMARY_STATUS), value)
            self.assertNotIn('contract', value['input'])
            self.assertFalse((root / 'simion_candidate_two_zone.json').exists())
            self.assertEqual({p: p.read_bytes() for p in root.iterdir()}, before)

    def test_current_summary_rejects_failed_execution_or_missing_wrong_scientific_status(self):
        for mutation in ('failed', 'missing', 'wrong'):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                manifest, document, value = archive(root, current=True)
                if mutation == 'failed':
                    value['status'] = 'failed'
                elif mutation == 'missing':
                    del value['scientific_status']
                else:
                    value['scientific_status'] = 'not_an_exact_k_point'
                summary = root / 'summary.json'
                summary.write_text(json.dumps(value), encoding='utf8')
                document['outputs'] = [file_record(summary)]
                manifest.write_text(json.dumps(document), encoding='utf8')
                records = read_exact_k_records(manifest)
                with self.assertRaisesRegex(ValueError, 'not an accepted'):
                    read_exact_k_summary(records, expected_status=science.EXACT_K_SUMMARY_STATUS)

    def test_exact_record_read_preserves_bytes_and_rejects_missing_or_changed_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest, _, value = archive(root)
            before = {p: p.read_bytes() for p in root.iterdir()}
            records = read_exact_k_records(manifest)
            self.assertEqual(read_exact_k_summary(records, expected_status=science.EXACT_K_SUMMARY_STATUS), value)
            self.assertEqual({p: p.read_bytes() for p in root.iterdir()}, before)
            parent = root / 'parent_mirror_run_manifest.json'
            parent.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'integrity failed'):
                read_exact_k_records(manifest)
            with self.assertRaisesRegex(ModelContractError, 'integrity failed'):
                mr_exact_k.load_managed_exact_k_operating_point(manifest)
            parent.unlink()
            with self.assertRaisesRegex(ValueError, 'integrity failed'):
                read_exact_k_records(manifest)

    def test_rehashed_summary_cannot_change_ancestry_or_create_an_operating_point(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest, document, value = archive(root)
            summary = root / 'summary.json'
            changed = copy.deepcopy(value)
            changed['input']['mirror_manifest']['sha256'] = 'A' * 64
            summary.write_text(json.dumps(changed), encoding='utf8')
            document['outputs'] = [file_record(summary)]
            manifest.write_text(json.dumps(document), encoding='utf8')
            with self.assertRaisesRegex(ModelContractError, 'hash chain differs'):
                mr_exact_k.load_managed_exact_k_operating_point(manifest)
            summary.write_text(json.dumps(value), encoding='utf8')
            document['outputs'] = [file_record(summary)]
            manifest.write_text(json.dumps(document), encoding='utf8')
            with self.assertRaisesRegex(ModelContractError, 'selected root'):
                mr_exact_k.load_managed_exact_k_operating_point(manifest)

    def test_private_package_uses_only_frozen_inputs_and_same_output_encoding(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / 'run_config.json'
            config.write_text(json.dumps(dict(run_id='inert', inputs=dict(
                physical_model='frozen-contract.json', parent_mirror_run_manifest='frozen-mirror.json'))), encoding='utf8')
            output = root / 'summary.json'
            package = root / 'package.json'
            package.write_text(json.dumps(dict(schema_version=1, role='mr_action_inputs', run_id='inert',
                run_config=str(config), summary=str(output))), encoding='utf8')
            result = dict(fixture='inert worker transport only', selected_operating_point=dict(
                energy_per_charge_v=4000.0, exact_k_residual=0.0))
            with patch.object(mr_exact_k, 'solve_exact_k_operating_point', return_value=result) as solve, \
                    patch.object(mr_exact_k, 'ensure_heavy_entry') as admission, redirect_stdout(io.StringIO()) as stdout:
                self.assertEqual(mr_exact_k.main(['--package', str(package)]), 0)
            admission.assert_called_once_with('msplatform.applications.mr_exact_k')
            solve.assert_called_once_with(Path('frozen-mirror.json'), Path('frozen-contract.json'))
            self.assertEqual(output.read_bytes(), (json.dumps(result, ensure_ascii=False, indent=2) + '\n').replace('\n', os.linesep).encode())
            self.assertIn('MRTOF_EXACT_K_OPERATING_POINT=PASS ENERGY_V=4000 K_RESIDUAL=0', stdout.getvalue())
            original = output.read_bytes()
            config.write_text(json.dumps(dict(run_id='different', inputs={})), encoding='utf8')
            with patch.object(mr_exact_k, 'solve_exact_k_operating_point') as solve:
                with self.assertRaisesRegex(ValueError, 'run identity differ'):
                    mr_exact_k.run_worker_package(package)
                solve.assert_not_called()
            self.assertEqual(output.read_bytes(), original)
            config.write_text(json.dumps(dict(run_id='inert', inputs=dict(
                candidate_contract='old.json', physical_model='current.json',
                parent_mirror_run_manifest='parent.json'))), encoding='utf8')
            with patch.object(mr_exact_k, 'solve_exact_k_operating_point') as solve:
                with self.assertRaisesRegex(ValueError, 'retired candidate_contract'):
                    mr_exact_k.run_worker_package(package)
                solve.assert_not_called()
            self.assertEqual(output.read_bytes(), original)
            with patch.object(mr_exact_k, 'ensure_heavy_entry') as admission, redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    mr_exact_k.main(['--mirror-manifest', 'retired.json', '--contract', 'retired.json', '--output', 'unused.json'])
                admission.assert_not_called()

    def test_model_identity_versions_refuse_mixed_names_and_wrong_original_bytes(self):
        for current, mutation in ((True, 'opposite_name'), (False, 'opposite_name'),
                                  (True, 'wrong_model'), (False, 'wrong_model')):
            with self.subTest(current=current, mutation=mutation), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                manifest, document, _ = archive(root, current=current)
                key = 'physical_model' if current else 'contract'
                model_path = Path(document['inputs'][key]['path'])
                if mutation == 'opposite_name':
                    changed = root / ('simion_candidate_two_zone.json' if current else 'mr_physical_model_v2.json')
                    model_path.rename(changed)
                    document['inputs'][key] = file_record(changed)
                else:
                    model_path.write_bytes((RECORDED_CONTRACT if current else CONTRACT).read_bytes())
                    document['inputs'][key] = file_record(model_path)
                manifest.write_text(json.dumps(document), encoding='utf8')
                before = {p: p.read_bytes() for p in root.iterdir()}
                with self.assertRaisesRegex(ValueError, 'model identities|identity version'):
                    read_exact_k_records(manifest)
                self.assertEqual({p: p.read_bytes() for p in root.iterdir()}, before)

    def test_current_summary_cannot_use_both_model_input_roles(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest, document, value = archive(root, current=True)
            value['input']['contract'] = value['input']['physical_model']
            summary = root / 'summary.json'
            summary.write_text(json.dumps(value), encoding='utf8')
            document['outputs'] = [file_record(summary)]
            manifest.write_text(json.dumps(document), encoding='utf8')
            records = read_exact_k_records(manifest)
            with self.assertRaisesRegex(ValueError, 'mixes current and recorded'):
                read_exact_k_summary(records, expected_status=science.EXACT_K_SUMMARY_STATUS)

    def test_science_is_cold_and_retired_worker_has_no_module(self):
        code = """
import importlib.abc, sys
class ScienceOnly(importlib.abc.MetaPathFinder):
    def find_spec(self,fullname,path=None,target=None):
        if fullname.startswith(('msplatform.execution','msplatform.applications','msplatform.workflows','msplatform.results','msplatform.storage','msplatform.adapters','msplatform.backends')):
            raise AssertionError('Exact-K science imported execution: '+fullname)
sys.meta_path.insert(0,ScienceOnly())
from msplatform.components.multi_reflection_tof.mirror_exact_k import _td_over_t0, _evaluate_energy_node_worker
assert abs(_td_over_t0(4000.,586.9393396818346,1.4892272347854711,340.,5.)-24.400103096528568)<1e-12
assert _evaluate_energy_node_worker.__module__=='msplatform.components.multi_reflection_tof.mirror_exact_k'
print('EXACT_K_SCIENCE_COLD=PASS')
"""
        cold = subprocess.run([sys.executable, '-B', '-c', code], cwd=CONTRACT.parents[5], capture_output=True,
            text=True, encoding='utf8', timeout=15, check=False)
        self.assertEqual(cold.returncode, 0, cold.stdout + cold.stderr)
        retired = """
from importlib.util import find_spec
target = 'msplatform.workflows.mr_design.mirror_exact_k_operating_point'
try:
    spec = find_spec(target)
except ModuleNotFoundError as error:
    if not error.name or (error.name != target and not target.startswith(error.name + '.')):
        raise
else:
    assert spec is None, target + ' is still importable'
"""
        old = subprocess.run([sys.executable, '-B', '-c', retired], cwd=CONTRACT.parents[5],
            capture_output=True, text=True, encoding='utf8', timeout=15, check=False)
        self.assertEqual(old.returncode, 0, old.stdout + old.stderr)

    def test_worker_admits_actual_frozen_mirror_records_before_numerical_search(self):
        from tests.components.multi_reflection_tof.analysis.test_mirror_l0_l1_runner import MirrorL0L1RunnerTests
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            parent_root = root / 'parent'
            parent_root.mkdir()
            parent = MirrorL0L1RunnerTests()._managed_manifest(parent_root)
            contract = root / 'mr_physical_model_v2.json'
            contract.write_bytes(CONTRACT.read_bytes())
            config = root / 'run_config.json'
            config.write_text(json.dumps(dict(run_id='inert-admission', inputs=dict(
                physical_model=str(contract), parent_mirror_run_manifest=str(parent)))), encoding='utf8')
            output = root / 'summary.json'
            package = root / 'package.json'
            package.write_text(json.dumps(dict(schema_version=1, role='mr_action_inputs', run_id='inert-admission',
                run_config=str(config), summary=str(output), parameters=dict(
                    ContractPath='must-not-open-original-contract', MirrorRunManifest='must-not-open-original-mirror'))), encoding='utf8')
            before = {p: p.read_bytes() for p in parent_root.rglob('*') if p.is_file()}
            def admitted(actual_contract, managed, *, input_identity):
                self.assertEqual(actual_contract, json.loads(contract.read_bytes()))
                self.assertEqual(managed.run_id, 'managed-test')
                self.assertGreater(managed.nominal_axial_width_w_mm, 0.)
                self.assertEqual(input_identity['mirror_manifest']['sha256'], file_record(parent)['sha256'])
                self.assertEqual(input_identity['physical_model']['sha256'], file_record(contract)['sha256'])
                return dict(schema_version=2, input=input_identity,
                    fixture='inert numerical boundary; no Exact-K solve performed')
            with patch.object(science, 'solve_exact_k_operating_point', side_effect=admitted) as kernel:
                result = mr_exact_k.run_worker_package(package)
                self.assertIn('fixture', result)
                self.assertEqual(result['schema_version'], 3)
                self.assertNotIn('contract', result['input'])
                self.assertEqual(result['input']['physical_model'],
                    dict(path=str(contract.resolve()), bytes=contract.stat().st_size, sha256=file_record(contract)['sha256']))
                kernel.assert_called_once()
            self.assertEqual({p: p.read_bytes() for p in parent_root.rglob('*') if p.is_file()}, before)
            prior_output = output.read_bytes()
            current_bytes = contract.read_bytes()
            contract.write_bytes(RECORDED_CONTRACT.read_bytes())
            with patch.object(science, 'solve_exact_k_operating_point') as kernel:
                with self.assertRaisesRegex(ModelContractError, 'requires schema 2'):
                    mr_exact_k.run_worker_package(package)
                kernel.assert_not_called()
            self.assertEqual(output.read_bytes(), prior_output)
            contract.write_bytes(current_bytes)
            (parent_root / 'results/mirror_mapping_selection.json').write_bytes(b'tamper')
            with patch.object(science, 'solve_exact_k_operating_point') as kernel:
                with self.assertRaisesRegex(ModelContractError, 'integrity failed'):
                    mr_exact_k.run_worker_package(package)
                kernel.assert_not_called()
            self.assertEqual(output.read_bytes(), prior_output)
