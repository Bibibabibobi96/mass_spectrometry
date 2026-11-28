"""Production diagnostic wiring with inert native/lifecycle adapters, not physics evidence."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from msplatform.execution.retention import file_record
from msplatform.execution.retention import classify_file
from msplatform.execution.artifact_retention import load_policy
from msplatform.execution.diagnostic_inputs import (
    PROJECT_ID, stage_diagnostic_inputs,
)

ROOT = Path(__file__).resolve().parents[4]
PROJECT = ROOT/'src/msplatform/components/single_reflection_oa_tof'
CASES = [d+'__'+m for d in ('all','z_only','xy_only','energy_only') for m in
         ('actual','ideal_accel','ideal_stage1','ideal_stage2','ideal_reflectron','ideal_all')]


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8', newline='\n')


def source_fixture(root: Path) -> Path:
    source = root/'20261030_120000__test__simion__ideal-field-matrix__n2'
    retention = dict(policy_version=load_policy()['schema_version'], **{'class':'solver_review'}, reason='inert terminal-source fixture')
    config = dict(schema_version=2, artifact_retention=retention, run_id=source.name, project=PROJECT_ID,
                  mode='simion_ideal_field_matrix', particles=2, seed=17)
    write(source/'run_config.json', json.dumps(config))
    outputs = []
    for case in CASES:
        path = source/'logs'/(case+'.log')
        write(path, 'inert diagnostic fixture log\n')
        outputs.append(dict(file_record(path), retention_role=classify_file(path, bytes_count=path.stat().st_size)))
    for distribution in ('all','z_only','xy_only','energy_only'):
        path = source/'simion'/f'ions_{distribution}_N2.ion'
        write(path, '0,524,1,0,0,0,0,0,5,1,0\n'*2)
        outputs.append(dict(file_record(path), retention_role=classify_file(path, bytes_count=path.stat().st_size)))
    # This deliberately unavailable, unconsumed asset must never be scanned.
    write(source/'run_manifest.json', json.dumps(dict(schema_version=2, artifact_retention=retention, status='success',
        run_id=source.name, project=PROJECT_ID, mode=config['mode'],
        run_config=file_record(source/'run_config.json'), inputs=dict(unrelated_formal_pa=
        dict(path=str(root/'unavailable_formal.pa0'), bytes=1000000000, sha256='A'*64)), outputs=outputs)))
    return source


def sweep_source_fixture(root: Path) -> tuple[Path, Path]:
    source = root/'20261127_120000__test__simion__sweep__n2'
    retention = dict(policy_version=load_policy()['schema_version'],
                     **{'class':'solver_review'}, reason='inert terminal-source fixture')
    case_path = source/'inputs/cases.json'
    write(case_path, json.dumps({'particle_count': 2, 'cases': [{'id': 'actual', 'selector': 'real'},
                                                               {'id': 'ideal', 'selector': 'ideal:drift.ez'}]}))
    config = dict(schema_version=2, artifact_retention=retention, run_id=source.name,
                  project=PROJECT_ID, mode='simion_field_idealization_sweep', particle_count=2,
                  seed=17, inputs={'case_config': str(case_path)})
    write(source/'run_config.json', json.dumps(config))
    paths = [source/'logs/actual.log', source/'logs/ideal.log', source/'simion/oatof_N2.ion']
    for path in paths[:-1]:
        write(path, 'diagnostic log\n')
    write(paths[-1], '0,524,1,0,0,0,0,0,5,1,0\n'*2)
    outputs = [dict(file_record(path), retention_role=classify_file(path, bytes_count=path.stat().st_size))
               for path in paths]
    write(source/'run_manifest.json', json.dumps(dict(schema_version=2, artifact_retention=retention,
        status='success', run_id=source.name, project=PROJECT_ID, mode=config['mode'],
        run_config=file_record(source/'run_config.json'), inputs={'case_config': file_record(case_path)},
        outputs=outputs)))
    return source, case_path


class DiagnosticInputTests(unittest.TestCase):
    def test_sweep_freezes_authenticated_shared_source_and_rejects_tamper(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, case_path = sweep_source_fixture(root)
            original = {p: p.read_bytes() for p in source.rglob('*') if p.is_file()}
            result = stage_diagnostic_inputs(source, root/'inputs/source', root/'inputs/receipt.json',
                                             ['actual', 'ideal'])
            self.assertEqual(result['particle_count'], 2)
            self.assertEqual(result['inputs']['case_config.json']['sha256'], file_record(case_path)['sha256'])
            self.assertEqual({p: p.read_bytes() for p in original}, original)
            write(case_path, '{"cases":[]}')
            with self.assertRaises((AssertionError, ValueError)):
                stage_diagnostic_inputs(source, root/'second/source', root/'second/receipt.json',
                                        ['actual', 'ideal'])
            self.assertFalse((root/'second/source').exists())

    def test_sweep_rejects_foreign_or_mismatched_case_authority(self):
        for condition in ('foreign', 'case_order', 'unsafe_case'):
            with self.subTest(condition=condition), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                source, case_path = sweep_source_fixture(root)
                cases = ['actual', 'ideal']
                if condition == 'foreign':
                    foreign = root/'foreign.json'
                    foreign.write_bytes(case_path.read_bytes())
                    manifest_path = source/'run_manifest.json'
                    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
                    manifest['inputs']['case_config'] = file_record(foreign)
                    write(manifest_path, json.dumps(manifest))
                elif condition == 'case_order':
                    cases.reverse()
                else:
                    cases[0] = '../outside'
                destination = root/'new-inputs/source'
                with self.assertRaises((ValueError, AssertionError)):
                    stage_diagnostic_inputs(source, destination, root/'new-inputs/receipt.json', cases)
                self.assertFalse(destination.exists())

    def test_freezes_only_actual_records_with_source_controls_and_no_formal_assets(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = source_fixture(root)
            before = {p: p.read_bytes() for p in source.rglob('*') if p.is_file()}
            result = stage_diagnostic_inputs(source, root/'inputs/source', root/'inputs/receipt.json', CASES)
            self.assertEqual(result['particle_count'], 2)
            self.assertEqual(result['seed'], 17)
            self.assertEqual(len(result['inputs']), 30)
            self.assertEqual({p: p.read_bytes() for p in before}, before)
            self.assertFalse(list((root/'inputs').rglob('*.pa*')))

    def test_missing_or_changed_consumed_record_rejects_without_materialization(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = source_fixture(root)
            for change in ('missing','changed'):
                path = source/'logs'/f'{CASES[0]}.log'
                if change == 'missing':
                    path.unlink()
                else:
                    write(path, 'changed')
                with self.subTest(change=change), self.assertRaises((AssertionError, subprocess.CalledProcessError)):
                    stage_diagnostic_inputs(source, root/'inputs/source', root/'inputs/receipt.json', CASES)
                self.assertFalse((root/'inputs/source').exists())

    def test_invalid_source_controls_and_authority_fail_before_copy(self):
        for scenario in ('running', 'mode', 'project', 'seed', 'foreign_config'):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                source = source_fixture(root)
                manifest_path = source/'run_manifest.json'
                manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
                config_path = source/'run_config.json'
                config = json.loads(config_path.read_text(encoding='utf-8'))
                if scenario == 'running':
                    manifest['status'] = 'running'
                elif scenario == 'mode':
                    config['mode'] = 'other_workflow'
                elif scenario == 'seed':
                    config.pop('seed')
                elif scenario == 'project':
                    manifest['project'] = 'other_project'
                else:
                    config_path = root/'foreign_run_config.json'
                write(config_path, json.dumps(config))
                manifest['run_config'] = file_record(config_path)
                write(manifest_path, json.dumps(manifest))
                before = {p: p.read_bytes() for p in source.rglob('*') if p.is_file()}
                destination = root/'new-inputs/source'
                with self.assertRaises((ValueError, AssertionError, subprocess.CalledProcessError)):
                    stage_diagnostic_inputs(source, destination, root/'new-inputs/receipt.json', CASES)
                self.assertFalse(destination.exists())
                self.assertEqual(before, {p: p.read_bytes() for p in before})




@unittest.skipUnless(shutil.which('pwsh'), 'PowerShell required')
class PreparedGeometryContractTests(unittest.TestCase):
    def test_prepared_geometry_branch_uses_frozen_runtime_and_default_retains_formal_qualification(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root/'repo/projects'/PROJECT_ID
            verifier = project/'workflows/formal_reference/verify_geometry_contract.ps1'
            write(verifier, (PROJECT.parents[1]/'workflows/resources/verify_geometry_contract.ps1').read_text(encoding='utf-8'))
            write(root/'repo/src/msplatform/workflows/resources/oatof_lifecycle_preflight.ps1',
                  "function Assert-OaTofFormalAssetsReadable {param($ProjectRoot) throw 'FORMAL_QUALIFICATION_REQUIRED'}\n")
            write(root/'repo/src/msplatform/backends/simion/resources/verify_iob_runtime_contract.ps1', r'''
param($IobPath,$ExpectedTrajectoryQuality,$ExpectedInstances,$SimionExe)
if(-not(Test-Path $IobPath)-or$ExpectedTrajectoryQuality-ne8-or$ExpectedInstances-ne4){throw 'wrong actual runtime'}
Add-Content $env:DIAGNOSTIC_TRACE 'verify_saved_iob';$global:LASTEXITCODE=0
''')
            native = root/'inert_native.ps1'
            write(native, r'''
if(-not(Test-Path $args[4])-or-not(Test-Path $args[5])){throw 'runtime IOB/resolved missing'}
Add-Content $env:DIAGNOSTIC_TRACE 'verify_actual_fields'
if($env:DIAGNOSTIC_FAIL_NATIVE){'STATUS=FAIL'|Set-Content $args[3]}else{'STATUS=PASS'|Set-Content $args[3]}
$global:LASTEXITCODE=0
''')
            runtime = root/'actual_runtime'
            write(runtime/'oatof_ideal_grounded.iob', 'inert IOB')
            write(runtime/'oatof_resolved.lua', 'inert frozen contract')
            trace = root/'trace.txt'
            env = dict(os.environ, DIAGNOSTIC_TRACE=str(trace))
            command = ['pwsh','-NoProfile','-File',str(verifier),'-PreparedRuntime',str(runtime),
                       '-SimionExe',str(native),'-RuntimeReportPath',str(root/'report.txt')]
            result = subprocess.run(command, cwd=ROOT, timeout=120, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
            self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
            self.assertEqual(trace.read_text(encoding='utf-8-sig').splitlines(), ['verify_saved_iob','verify_actual_fields'])
            self.assertIn('PREPARED_RUNTIME_GEOMETRY=PASS', result.stdout)
            result = subprocess.run(command, cwd=ROOT, timeout=120, env=dict(env, DIAGNOSTIC_FAIL_NATIVE='1'), capture_output=True, text=True, encoding="utf-8", errors="replace")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('runtime geometry validation failed', result.stderr)
            result = subprocess.run(['pwsh','-NoProfile','-File',str(verifier)], cwd=ROOT, timeout=120, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('FORMAL_QUALIFICATION_REQUIRED', result.stderr)


if __name__ == '__main__':
    unittest.main()
