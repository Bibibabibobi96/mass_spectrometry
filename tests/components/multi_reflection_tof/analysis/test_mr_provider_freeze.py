"""Exercise the actual OA/MR frozen reader and provider in isolated children."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[4]
PROFILE_ID = "closed_two_zone_compact_mr_axial_r3_gap1_4mm"
PROVIDER = "src/msplatform/components/multi_reflection_tof/provider.py"

# Test-only entry: all scientific imports below are from the real frozen selection.
ENTRY = r'''import json, pathlib, sys
from msplatform.components.multi_reflection_tof import provider, physical_model, resolved_geometry
from msplatform.inputs.mr_physical_model import read_current_physical_model
from msplatform.components.orthogonal_accelerator.assembly_interface import resolve_assembly_interface as oa_interface
from msplatform.applications.oa_focus_model import derive_focus_pa
from msplatform.applications import static_field_binding as collision_overlay
from msplatform.adapters.simion import collision_pa
from msplatform.applications.static_field_binding import verify_joint_asset_records
from msplatform.assembly.resolve_assembly import compile_assembly_layout
from msplatform.applications.oa_mr_geometry import resolve_accelerator_iob_origin
from msplatform.assembly.models.oa_mr import resolve_oa_mr_direct_pose
root = pathlib.Path(sys.argv[1]).resolve()
collision_path = root / 'src/msplatform/applications/static_field_binding.py'
assert pathlib.Path(collision_overlay.__file__).resolve() == collision_path.resolve()
assert pathlib.Path(collision_overlay.__spec__.origin).resolve() == collision_path.resolve()
header_path = root / 'src/msplatform/adapters/simion/collision_pa.py'
assert pathlib.Path(collision_pa.__file__).resolve() == header_path.resolve()
assert pathlib.Path(collision_pa.__spec__.origin).resolve() == header_path.resolve()
assert not hasattr(collision_overlay, 'collision_pa_header')
# Synthetic marker reaches the real selected-overlay verifier, without asserting field validity.
try:
    verify_joint_asset_records({'sources': {}, 'records': {}, 'instances': [], 'refinement_windows': [], 'collision_overlay': {}})
except KeyError as error:
    assert error.args == ('patch_plan_path',)
else:
    raise AssertionError('incomplete overlay was accepted')
inputs = pathlib.Path(sys.argv[2]).resolve()
profile_id = sys.argv[3]
for mod, relative in ((provider, 'provider.py'), (physical_model, 'physical_model.py'), (resolved_geometry, 'resolved_geometry.py')):
    expected = root / 'src/msplatform/components/multi_reflection_tof' / relative
    assert pathlib.Path(mod.__file__).resolve() == expected.resolve()
    assert pathlib.Path(mod.__spec__.origin).resolve() == expected.resolve()
contract = read_current_physical_model(inputs / 'physical_model.json').document
profile = json.loads((inputs / 'oa.json').read_text(encoding='utf-8'))['geometry_profiles'][profile_id]
requirements = resolved_geometry.build_two_zone_accelerator_requirements(contract, geometry_profile=profile)
authority = {'accelerator_requirements': requirements, 'geometry_profile': profile, 'geometry_profile_id': profile_id}
source = {'contract': contract, 'accelerator_requirements': requirements, 'geometry_profile': profile}
result = provider.resolve_component(source, geometry_profile_id=profile_id)
assert result['assembly_interface']['schema_version'] == 5
assert len(result['assembly_interface']['component_electrodes']) == 22
plan = json.loads((inputs / 'plan.json').read_text(encoding='utf-8'))
campaign = inputs / 'campaign.json'
provider_plan = derive_focus_pa(campaign, geometry_profile=profile, mesh_mm_per_gu=[0.25, 0.25, 0.1])
try:
    resolve_oa_mr_direct_pose(provider_plan, plan)
except ValueError as error:
    assert 'version 9' in str(error)
else:
    raise AssertionError('historical plan admitted for current execution')
composition = json.loads((inputs / 'composition.json').read_bytes())
interfaces = {
    'orthogonal_accelerator': oa_interface(provider_plan['requirements'], geometry_profile_id=profile_id, geometry_profile=profile),
    'multi_reflection_tof': result['assembly_interface'],
}
plan = compile_assembly_layout(composition, {
    row['instance_id']: interfaces[row['component_id']] for row in composition['instances']
})
assert plan['schema_version'] == 9
assert resolve_accelerator_iob_origin(contract, provider_plan, plan, accelerator_geometry_authority=authority, mr_source_design=source) == (0.0, -72.25, -6.0)
print('MR_FROZEN_CONSUMER_PASS')
'''

SCRIPT = r'''param($Repo,$Inputs,$Config,$Mode,$Python)
$ErrorActionPreference='Stop'
. (Join-Path $Repo 'src/msplatform/execution/resources/dependencies.ps1')
. (Join-Path $Repo 'src/msplatform/execution/resources/frozen_python_package.ps1')
if ($Mode -eq 'freeze') {
  $f=Freeze-ConsumerDependencies -Python $Python -RepoRoot $Repo -ContractPath (Join-Path $Repo 'src/msplatform/execution/resources/runtime_dependencies.json') -InputDir $Inputs -OwnerId instrument_assembly -ConsumerId oa_mr
  $f | ConvertTo-Json -Depth 40 -Compress
  exit 0
}
$c=Get-Content -LiteralPath $Config -Raw -Encoding UTF8 | ConvertFrom-Json
Invoke-IsolatedFrozenPythonModule -Python $Python -Package $c.package -Module frozen_mr_probe -Arguments @($c.snapshot,$c.fixture,$c.profile) -RequiredModuleNames @('msplatform.components.multi_reflection_tof.provider','msplatform.components.multi_reflection_tof.physical_model','msplatform.components.multi_reflection_tof.resolved_geometry','msplatform.applications.static_field_binding') -ForbiddenRoots @($Repo) -WorkingDirectory $c.fixture | ConvertTo-Json -Depth 40 -Compress
'''


class MrProviderFreezeTests(unittest.TestCase):
    def test_actual_oa_mr_selection_is_isolated_and_fail_closed(self):
        from tests.components.multi_reflection_tof.analysis import test_mr_provider_trial_transport

        pwsh = shutil.which('pwsh')
        if not pwsh:
            self.skipTest('PowerShell 7 unavailable')
        with tempfile.TemporaryDirectory(prefix='mr_provider_frozen_') as directory:
            base = Path(directory)
            inputs, fixture = base / 'inputs', base / 'fixture'
            inputs.mkdir()
            fixture.mkdir()
            script = base / 'driver.ps1'
            script.write_text(SCRIPT, encoding='utf-8')
            config = base / 'request.json'
            environment = {**os.environ, 'PYTHONPATH': str(ROOT / 'src')}
            def invoke(mode):
                return subprocess.run([pwsh, '-NoProfile', '-File', str(script), str(ROOT), str(inputs), str(config), mode, sys.executable], cwd=fixture, env=environment, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=180)
            frozen = invoke('freeze')
            self.assertEqual(frozen.returncode, 0, frozen.stdout + frozen.stderr)
            snapshot = Path(json.loads(frozen.stdout)['execution_root'])
            for name, source in {
                'physical_model.json': ROOT / 'src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json',
                'oa.json': ROOT / 'src/msplatform/components/orthogonal_accelerator/component_contract.json',
                'campaign.json': ROOT / 'src/msplatform/components/orthogonal_accelerator/config/two_zone_component_focus_campaign.json',
                'plan.json': ROOT / 'tests/assembly/fixtures/oa_mr_gap30_current_plan.json',
            }.items():
                shutil.copyfile(source, fixture / name)
                self.assertEqual((fixture / name).read_bytes(), source.read_bytes())
            _, current, _ = test_mr_provider_trial_transport._plans()
            composition_bytes = json.dumps(current['composition'], sort_keys=True).encode('utf-8')
            (fixture / 'composition.json').write_bytes(composition_bytes)
            provider = snapshot / PROVIDER
            self.assertEqual(provider.read_bytes(), (ROOT / PROVIDER).read_bytes())
            # Add only an explicitly inventoried test entry after the real freezer.
            (snapshot / 'frozen_mr_probe.py').write_text(ENTRY, encoding='utf-8')
            files = [{'relative_path': p.relative_to(snapshot).as_posix(), 'path': str(p), 'sha256': hashlib.sha256(p.read_bytes()).hexdigest().upper()} for p in snapshot.rglob('*') if p.is_file()]
            package = {'code_root': str(snapshot), 'package_roots': [str(snapshot / 'src'), str(snapshot)], 'files': files}
            config.write_text(json.dumps({'package': package, 'snapshot': str(snapshot), 'fixture': str(fixture), 'profile': PROFILE_ID}), encoding='utf-8')
            positive = invoke('run')
            self.assertEqual(positive.returncode, 0, positive.stdout + positive.stderr)
            self.assertIn('MR_FROZEN_CONSUMER_PASS', json.loads(positive.stdout)['module_stdout'])
            header_relative = 'src/msplatform/adapters/simion/collision_pa.py'
            header = snapshot / header_relative
            self.assertEqual(header.read_bytes(), (ROOT / header_relative).read_bytes())
            header_original = header.read_bytes()
            header.unlink()
            omitted_header = dict(package)
            omitted_header['files'] = [row for row in files if row['relative_path'] != header_relative]
            config.write_text(json.dumps({'package': omitted_header, 'snapshot': str(snapshot), 'fixture': str(fixture), 'profile': PROFILE_ID}), encoding='utf-8')
            no_header_backfill = invoke('run')
            self.assertNotEqual(no_header_backfill.returncode, 0, no_header_backfill.stdout + no_header_backfill.stderr)
            self.assertIn('collision_pa', no_header_backfill.stderr)
            header.write_bytes(header_original)
            config.write_text(json.dumps({'package': package, 'snapshot': str(snapshot), 'fixture': str(fixture), 'profile': PROFILE_ID}), encoding='utf-8')
            original = provider.read_bytes()
            provider.unlink()
            missing = invoke('run')
            self.assertNotEqual(missing.returncode, 0, missing.stdout + missing.stderr)
            self.assertIn('Frozen Python dependency is missing', missing.stderr)
            # Even an internally consistent inventory omitting the module must
            # not import the still-present live checkout copy.
            omitted = dict(package)
            omitted['files'] = [row for row in files if row['relative_path'] != PROVIDER]
            config.write_text(json.dumps({'package': omitted, 'snapshot': str(snapshot), 'fixture': str(fixture), 'profile': PROFILE_ID}), encoding='utf-8')
            no_backfill = invoke('run')
            self.assertNotEqual(no_backfill.returncode, 0, no_backfill.stdout + no_backfill.stderr)
            self.assertIn('msplatform.components.multi_reflection_tof.provider', no_backfill.stderr)
            config.write_text(json.dumps({'package': package, 'snapshot': str(snapshot), 'fixture': str(fixture), 'profile': PROFILE_ID}), encoding='utf-8')
            provider.write_bytes(original + b'\n# tampered\n')
            tampered = invoke('run')
            self.assertNotEqual(tampered.returncode, 0, tampered.stdout + tampered.stderr)
            self.assertIn('Frozen Python dependency hash differs', tampered.stderr)
            provider.write_bytes(original)
            collision = snapshot / 'src/msplatform/applications/static_field_binding.py'
            collision_original = collision.read_bytes()
            collision.unlink()
            missing_collision = invoke('run')
            self.assertNotEqual(missing_collision.returncode, 0, missing_collision.stdout + missing_collision.stderr)
            self.assertIn('Frozen Python dependency is missing', missing_collision.stderr)
            omitted_collision = dict(package)
            omitted_collision['files'] = [row for row in files if row['relative_path'] != 'src/msplatform/applications/static_field_binding.py']
            config.write_text(json.dumps({'package': omitted_collision, 'snapshot': str(snapshot), 'fixture': str(fixture), 'profile': PROFILE_ID}), encoding='utf-8')
            no_collision_backfill = invoke('run')
            self.assertNotEqual(no_collision_backfill.returncode, 0, no_collision_backfill.stdout + no_collision_backfill.stderr)
            self.assertIn('msplatform.applications.static_field_binding', no_collision_backfill.stderr)
            collision.write_bytes(collision_original)
            self.assertEqual((fixture / 'composition.json').read_bytes(), composition_bytes)
            for name, source in {'physical_model.json': ROOT / 'src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json', 'oa.json': ROOT / 'src/msplatform/components/orthogonal_accelerator/component_contract.json', 'campaign.json': ROOT / 'src/msplatform/components/orthogonal_accelerator/config/two_zone_component_focus_campaign.json', 'plan.json': ROOT / 'tests/assembly/fixtures/oa_mr_gap30_current_plan.json'}.items():
                self.assertEqual((fixture / name).read_bytes(), source.read_bytes())


class FrozenCollectionGateBoundaryTests(unittest.TestCase):
    def test_collection_gate_actual_executor_uses_frozen_identity(self):
        pwsh = shutil.which('pwsh')
        if not pwsh:
            self.skipTest('PowerShell 7 unavailable')
        with tempfile.TemporaryDirectory(prefix='oa_mr_gate_boundary_') as directory:
            base = Path(directory)
            snapshot = base / 'snapshot'
            author = base / 'author'
            fixture = base / 'fixture'
            fixture.mkdir()
            from msplatform.execution.inputs import enumerate_python_sources
            source_paths = [*enumerate_python_sources(ROOT, package_roots=("src/msplatform",),
                require_python_source=True), "src/msplatform/execution/resources/frozen_python_package.ps1"]
            for relative in source_paths:
                target = snapshot / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / relative, target)
            # A real competing author module is present throughout all cases.
            shutil.copytree(snapshot / 'src/msplatform', author / 'src/msplatform')
            (author / 'src/msplatform/applications/oa_mr_collection.py').write_text(
                "raise RuntimeError('AUTHOR_FALLBACK_EXECUTED')\n", encoding='utf-8')
            contract = snapshot / 'contract.json'
            contract.write_text('{}', encoding='utf-8')
            records = [dict(source_repo_path=p.relative_to(snapshot).as_posix(), snapshot_path=str(p),
                            sha256=hashlib.sha256(p.read_bytes()).hexdigest().upper())
                       for p in snapshot.rglob('*') if p.is_file()]
            contract_record = next(x for x in records if x['source_repo_path'] == 'contract.json')
            descriptor = base / 'descriptor.json'
            descriptor.write_text(json.dumps(dict(execution_root=str(snapshot),
                identities=[x for x in records if x is not contract_record],
                dependency_contract_identity=contract_record)), encoding='utf-8')
            observation = fixture / 'observation.json'
            observation.write_text(json.dumps({'cohort_analysis': {'event_integrity_passed': True,
                                                                  'detection_rate': 0.8}}), encoding='utf-8')
            output = fixture / 'gate.json'
            script = base / 'exercise.ps1'
            script.write_text(r"""param($Runner,$Descriptor,$Observation,$Output,$Python,$Author)
$ErrorActionPreference='Stop'
$tokens=$null;$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($Runner,[ref]$tokens,[ref]$errors)
$fn=$ast.Find({param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -ceq 'Invoke-FrozenCollectionGate'},$true)
if($null-eq$fn){throw 'Actual gate invocation function missing'}
Invoke-Expression $fn.Extent.Text
$frozen=Get-Content -LiteralPath $Descriptor -Raw|ConvertFrom-Json
Invoke-FrozenCollectionGate -Frozen $frozen -Observation $Observation -Output $Output -Python $Python -AuthorRoot $Author
""", encoding='utf-8')
            env = {**os.environ, 'PYTHONPATH': str(author / 'src')}
            def invoke():
                return subprocess.run([pwsh, '-NoProfile', '-File', str(script),
                    str(ROOT / 'src/msplatform/applications/resources/oa_mr_continuous_stage.ps1'), str(descriptor),
                    str(observation), str(output), sys.executable, str(author)], cwd=fixture,
                    env=env, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=90)
            positive = invoke()
            self.assertEqual(positive.returncode, 0, positive.stdout + positive.stderr)
            self.assertEqual(json.loads(output.read_text(encoding='utf-8'))['status'], 'accepted')
            self.assertIn('MRTOF_BUNCH_COLLECTION_GATE=accepted', positive.stdout)
            output.unlink()
            module = snapshot / 'src/msplatform/applications/oa_mr_collection.py'
            original = module.read_bytes()
            try:
                module.unlink()
                missing = invoke()
                self.assertNotEqual(missing.returncode, 0)
                self.assertIn('Frozen Python dependency is missing', missing.stderr)
                self.assertNotIn('AUTHOR_FALLBACK_EXECUTED', missing.stderr)
                self.assertFalse(output.exists())
                full_descriptor = descriptor.read_text(encoding='utf-8')
                omitted = json.loads(full_descriptor)
                omitted['identities'] = [entry for entry in omitted['identities']
                    if entry['source_repo_path'] != 'src/msplatform/applications/oa_mr_collection.py']
                descriptor.write_text(json.dumps(omitted), encoding='utf-8')
                no_fallback = invoke()
                self.assertNotEqual(no_fallback.returncode, 0)
                self.assertIn('msplatform.applications.oa_mr_collection', no_fallback.stderr)
                self.assertNotIn('AUTHOR_FALLBACK_EXECUTED', no_fallback.stderr)
                self.assertFalse(output.exists())
                descriptor.write_text(full_descriptor, encoding='utf-8')
                module.write_bytes(original + b'\n# changed\n')
                tampered = invoke()
                self.assertNotEqual(tampered.returncode, 0)
                self.assertIn('Frozen Python dependency hash differs', tampered.stderr)
                self.assertFalse(output.exists())
            finally:
                module.write_bytes(original)


class PublicFrozenCollectionGateTests(unittest.TestCase):
    def test_public_oa_mr_freezer_and_actual_gate_boundary(self):
        pwsh = shutil.which('pwsh')
        if not pwsh:
            self.skipTest('PowerShell 7 unavailable')
        with tempfile.TemporaryDirectory(prefix='oa_mr_public_gate_') as directory:
            base = Path(directory)
            inputs, fixture = base / 'inputs', base / 'fixture'
            inputs.mkdir()
            fixture.mkdir()
            freeze_script = base / 'freeze.ps1'
            freeze_script.write_text(SCRIPT, encoding='utf-8')
            descriptor = base / 'frozen.json'
            environment = {**os.environ, 'PYTHONPATH': str(ROOT / 'src')}
            frozen = subprocess.run([pwsh, '-NoProfile', '-File', str(freeze_script), str(ROOT),
                str(inputs), str(descriptor), 'freeze', sys.executable], cwd=fixture,
                env=environment, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=180)
            self.assertEqual(frozen.returncode, 0, frozen.stdout + frozen.stderr)
            data = json.loads(frozen.stdout)
            snapshot = Path(data['execution_root'])
            criterion = 'src/msplatform/components/multi_reflection_tof/collection_gate.py'
            criterion_records = [row for row in data['identities'] if row['source_repo_path'] == criterion]
            self.assertEqual(len(criterion_records), 1)
            self.assertEqual((snapshot / criterion).read_bytes(), (ROOT / criterion).read_bytes())
            relative = 'src/msplatform/applications/oa_mr_collection.py'
            module = snapshot / relative
            self.assertEqual(module.read_bytes(), (ROOT / relative).read_bytes())
            identities = [row for row in data['identities'] if row['source_repo_path'] == relative]
            self.assertEqual(len(identities), 1)
            self.assertEqual(identities[0]['sha256'], hashlib.sha256(module.read_bytes()).hexdigest().upper())
            helper = [row for row in data['identities'] if row['source_repo_path'] ==
                      'src/msplatform/execution/resources/frozen_python_package.ps1']
            self.assertEqual(len(helper), 1)
            descriptor.write_text(json.dumps(data), encoding='utf-8')
            runner = base / 'actual-gate.ps1'
            runner.write_text(r"""param($Repo,$Descriptor,$Observation,$Output,$Python)
$ErrorActionPreference='Stop'
$tokens=$null;$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile((Join-Path $Repo 'src/msplatform/applications/resources/oa_mr_continuous_stage.ps1'),[ref]$tokens,[ref]$errors)
$fn=$ast.Find({param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -ceq 'Invoke-FrozenCollectionGate'},$true)
if($null-eq$fn){throw 'Actual gate invocation function missing'}
Invoke-Expression $fn.Extent.Text
$frozen=Get-Content -LiteralPath $Descriptor -Raw|ConvertFrom-Json
Invoke-FrozenCollectionGate -Frozen $frozen -Observation $Observation -Output $Output -Python $Python -AuthorRoot $Repo
""", encoding='utf-8')
            observation, output = fixture / 'observation.json', fixture / 'gate.json'
            observation.write_text(json.dumps({'cohort_analysis': {'event_integrity_passed': True,
                                                                  'detection_rate': 0.8}}), encoding='utf-8')
            def invoke():
                return subprocess.run([pwsh, '-NoProfile', '-File', str(runner), str(ROOT), str(descriptor),
                    str(observation), str(output), sys.executable], cwd=fixture, env=environment,
                    capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=180)
            accepted = invoke()
            self.assertEqual(accepted.returncode, 0, accepted.stdout + accepted.stderr)
            self.assertEqual(json.loads(output.read_text(encoding='utf-8'))['status'], 'accepted')
            output.unlink()
            original = module.read_bytes()
            try:
                module.unlink()
                missing = invoke()
                self.assertNotEqual(missing.returncode, 0)
                self.assertIn('Frozen Python dependency is missing', missing.stderr)
                self.assertFalse(output.exists())
                module.write_bytes(original + b'\n# tampered\n')
                tampered = invoke()
                self.assertNotEqual(tampered.returncode, 0)
                self.assertIn('Frozen Python dependency hash differs', tampered.stderr)
                self.assertFalse(output.exists())
            finally:
                module.write_bytes(original)
