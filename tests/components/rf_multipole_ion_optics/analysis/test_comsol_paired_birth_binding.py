"""Run the actual frozen COMSOL RF birth admission without starting MATLAB."""
import copy
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from msplatform.applications.rf_paired_source import generate_interface_bundle
from msplatform.contracts.particle_count_policy import POLICY_PATH


ROOT = Path(__file__).resolve().parents[4]
PACKAGE = ROOT / 'src/msplatform'
RUNNER = PACKAGE / 'applications/resources/rf_interface_comsol_stage.ps1'
EXECUTION = PACKAGE / 'execution/resources'
VARIANT = PACKAGE / 'components/rf_multipole/variants/quadrupole/config'
FAMILY = VARIANT / 'interface_readiness_particle_source.json'
DISTRIBUTION = VARIANT / 'official_particle_source.json'
DESIGN = VARIANT / 'resolved_design_official.json'


def _literal(value):
    return "'" + str(value).replace("'", "''") + "'"


@unittest.skipUnless(shutil.which('pwsh'), 'real PowerShell is required')
class ComsolPairedBirthBindingTests(unittest.TestCase):
    def test_selected_prelaunch_freezes_and_binds_one_typed_peer(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            original = root / 'original'
            metadata = generate_interface_bundle(FAMILY, DISTRIBUTION, DESIGN, original, policy_path=POLICY_PATH,
                                                 particle_counts=(100,))
            self.assertEqual(metadata['schema_version'], 2)
            ion11 = next(row for row in metadata['artifacts']
                         if row['representation'] == 'ion11' and row['particle_count'] == 100)
            canonical = next(row for row in metadata['artifacts'] if row['representation'] == 'canonical10'
                             and row['operating_point_id'] == ion11['operating_point_id'] and row['particle_count'] == 100)
            original_ions = (original / ion11['relative_path']).read_bytes()
            original_peer = (original / canonical['relative_path']).read_bytes()

            broken = root / 'broken'
            shutil.copytree(original, broken)
            modified = copy.deepcopy(metadata)
            entry = next(row for row in modified['artifacts'] if row['relative_path'] == canonical['relative_path'])
            entry['canonical_states_sha256'] = '0' * 64
            (broken / 'paired_particle_bundle.json').write_text(json.dumps(modified), encoding='utf-8')
            damaged = root / 'damaged'
            shutil.copytree(original, damaged)
            with (damaged / canonical['relative_path']).open('ab') as stream:
                stream.write(b'not the frozen canonical bytes')
            script_path = root / 'admission.ps1'
            script_path.write_text(f"""
$ErrorActionPreference='Stop'
$repoRoot={_literal(ROOT)}
$projectRoot={_literal(VARIANT)}
$python={_literal(sys.executable)}
$frozenSourceFamily={_literal(FAMILY)}
$frozenDistribution={_literal(DISTRIBUTION)}
$frozenResolved={_literal(DESIGN)}
$frozenNumerics=$frozenResolved
$OperatingPoint={_literal(ion11['operating_point_id'])}
. {_literal(EXECUTION / 'run_artifact_support.ps1')}
. {_literal(EXECUTION / 'frozen_python_package.ps1')}
. {_literal(RUNNER.parent / 'rf_comsol_numerics.ps1')}
$tokens=$null;$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile({_literal(RUNNER)},[ref]$tokens,[ref]$errors)
if($errors.Count){{throw ($errors|Out-String)}}
$selection=$ast.Find({{param($node)$node-is[Management.Automation.Language.AssignmentStatementAst]-and$node.Left.Extent.Text-ceq'$frozenPythonRelativePaths'}},$true)
Invoke-Expression $selection.Extent.Text
$frozenPythonPackage=New-FrozenPythonPackage -Python $python -SourceRoot $repoRoot -CodeRoot {_literal(root/'code')} -RelativePaths $frozenPythonRelativePaths
$source=Get-Content -LiteralPath {_literal(RUNNER)} -Raw
$begin=$source.IndexOf('    $liveBundleRoot = [IO.Path]')
$end=$source.IndexOf('    $actualParticleCount =',$begin)
$freeze=$source.Substring($begin,$end-$begin)
$begin=$source.IndexOf('    $sourceBinding = Join-Path')
$end=$source.IndexOf('    $compiledScientificSpec = ',$begin)
$bind=$source.Substring($begin,$end-$begin)
$begin=$source.IndexOf('        provenance = [ordered]@{{',$end)
$end=$source.IndexOf('    foreach ($key in $bundleInputPaths.Keys)',$begin)
$projection='$'+$source.Substring($begin,$end-$begin).TrimStart()
$projection=$projection.Substring(0,$projection.LastIndexOf('    }}'))
$invocations=@($tokens|Where-Object{{$_.Text-ceq'Invoke-IsolatedFrozenPythonModule' -and $_.Extent.StartOffset-ge $source.IndexOf('    $liveBundleRoot = [IO.Path]') -and $_.Extent.StartOffset-lt $source.IndexOf('    $compiledScientificSpec = ')}})
if($invocations.Count-ne 1){{throw 'source authentication must run once before dispatch'}}
$result=@{{}}
foreach($case in @('original','broken','damaged')){{
  $sourceDir=Join-Path {_literal(root)} $case
  $inputDir=Join-Path {_literal(root)} ($case+'-frozen')
  $liveBundleMetadata=Join-Path $sourceDir 'paired_particle_bundle.json'
  $liveParticleTable=Join-Path $sourceDir {_literal(ion11['relative_path'])}
  try {{
    Invoke-Expression $freeze
    Invoke-Expression $bind
    Invoke-Expression $projection
    $result[$case]=@{{receipt=$bindingDocument;execution=$frozenPythonExecution;provenance=$provenance}}
  }}catch{{
    $result[$case]=@{{error=$_.Exception.ToString();receipt=(Test-Path -LiteralPath (Join-Path $inputDir 'particle_source_binding.json'))}}
  }}
}}
$result|ConvertTo-Json -Depth 20 -Compress
""", encoding='utf-8')
            result = subprocess.run(['pwsh', '-NoLogo', '-NoProfile', '-NonInteractive', '-File', str(script_path)],
                                    cwd=root, capture_output=True, text=True, encoding='utf-8', timeout=150, check=False)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            actual = json.loads(result.stdout.splitlines()[-1])
            positive = actual['original']
            self.assertNotIn('error', positive, positive)
            self.assertEqual((positive['receipt']['schema_version'], positive['receipt']['representation']), (2, 'ion11'))
            self.assertEqual({row['name'] for row in positive['execution']['third_party']}, {'numpy', 'pyarrow'})
            origins = {row['name']: Path(row['origin']) for row in positive['execution']['frozen_modules']}
            self.assertTrue(origins['msplatform.io.release_state_table'].is_relative_to(root / 'code'))
            self.assertEqual(positive['provenance']['canonical_table_format'], 'release_state_parquet_v1')
            self.assertEqual(positive['provenance']['canonical_states_sha256'], canonical['canonical_states_sha256'])
            self.assertEqual(positive['provenance']['ordered_particle_ids_sha256'], canonical['ordered_particle_ids_sha256'])
            self.assertEqual(positive['provenance']['particle_source_sha256'], hashlib.sha256(original_ions).hexdigest().upper())
            self.assertEqual(Path(positive['receipt']['ion11_path']).read_bytes(), original_ions)
            self.assertEqual(Path(positive['receipt']['canonical10_path']).read_bytes(), original_peer)
            for case in ('broken', 'damaged'):
                with self.subTest(case=case):
                    self.assertFalse(actual[case]['receipt'])
                    self.assertIn('Frozen paired particle source bundle binding failed', actual[case]['error'])
