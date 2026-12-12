"""Execute provider orchestration and official crop with pure process/PA mocks."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[4]
SIMION_ROOT = REPO_ROOT / 'src/msplatform/adapters/simion/resources'
RUNNER = REPO_ROOT / 'src/msplatform/applications/resources/run_native_static_field_provider.ps1'
CROP = SIMION_ROOT / 'crop_native_static_field.lua'
PWSH = shutil.which('pwsh') or 'C:/Program Files/PowerShell/7/pwsh.exe'
LUA = Path(shutil.which("lua") or shutil.which("lua5.1") or (Path(os.environ.get('ProgramFiles', 'C:/Program Files')) / 'SIMION-2020/lua.exe'))


@unittest.skipUnless(Path(PWSH).is_file(), 'PowerShell Core required for AST fixtures')
class NativeProviderRunnerTest(unittest.TestCase):
    def test_request_and_native_workers_have_distinct_real_owners(self):
        import importlib
        from msplatform.execution import retention
        from msplatform.applications import mr_native_field
        from msplatform.adapters.simion import mr_static_field
        with self.assertRaises(ModuleNotFoundError):
            importlib.import_module("msplatform.backends.simion.native_static_field_provider")
        self.assertEqual(mr_native_field.compile_request.__module__, "msplatform.applications.mr_native_field")
        self.assertEqual(mr_static_field.binding_spec.__module__, "msplatform.adapters.simion.mr_static_field")
        self.assertEqual(mr_native_field._compile_refinement_plan.__module__, "msplatform.applications.mr_native_field")
        self.assertFalse(hasattr(mr_static_field, "compile_refinement_plan"))
        self.assertFalse(hasattr(mr_static_field, "_records"))
        self.assertFalse(hasattr(mr_static_field, "_lineage"))
        self.assertIs(mr_native_field._records, retention)
        source = RUNNER.read_text()
        for path in ("applications/mr_native_field.py", "adapters/simion/mr_static_field.py",
                     "components/multi_reflection_tof/native_field_science.py", "results/static_field_lineage.py",
                     "adapters/simion/static_field_codec.py"):
            self.assertIn(path, source)
        self.assertIn("-m $compiler --request", source)
        self.assertIn("-m $compiler --plan $planPath --run-directory $RunDirectory --prepare", source)
        self.assertIn("-m $module --plan $planPath --run-directory $RunDirectory --binding", source)

    def test_runner_uses_explicit_execution_resources_without_checkout_python(self):
        source = RUNNER.read_text(encoding='utf-8-sig')
        self.assertIn("$executionResources=Join-Path $packageRoot 'execution/resources'", source)
        self.assertLess(source.index("$packageRoot=(Resolve-Path"), source.index("$executionResources="))
        self.assertIn("host_execution_lease.ps1') -HostContext $hostContext", source)
        self.assertIn("resource_process_support.ps1", source)
        self.assertIn("[string]$PackagePath=''", source)
        self.assertIn("foreach($key in $providerParameters.Keys){$cfg.parameters[$key]=$providerParameters[$key]}", source)
        self.assertNotIn("$cfg.parameters=@{workflow='native_static_field_provider'", source)
        self.assertLess(source.index("if(-not$Approved){$compiled;return}"),
                        source.index("Approved native field production requires its parent Store package."))
        for retired in ("New-RunPackage", "ArtifactWorkflowCapacitySession", "Apply-RunArtifactRetention",
                        "Write-RunManifest", "seal-stopped-payload"):
            self.assertNotIn(retired, source)
        self.assertIn("executor=(Join-Path $executionResources 'resource_process_support.ps1')", source)
        self.assertNotIn("common/host_execution_lease.ps1", source)
        self.assertNotIn("common/resource_budget_support.ps1", source)
        self.assertNotIn(".venv/Scripts/python.exe", source)

    @unittest.skipUnless(LUA.is_file(), 'Installed standalone Lua required')
    def test_iob_ordinary_collision_is_only_allowed_for_static_field(self):
        source = (SIMION_ROOT / 'build_native_corridor_iob.lua').read_text(encoding='utf-8-sig')
        start = source.index('if operating.static_field then')
        # Stop before the following OA-only branch, retaining exactly the
        # shared static/family suffix guard as a complete Lua statement.
        block = source[start:source.index('\nlocal voltage_map =', start)]
        code = ('local function check(path, static)\nlocal paths={[2]=path}; '
                'local operating={static_field=static}; local function invoke()\n' + block +
                '\nend; return pcall(invoke) end\n'
                "assert(check('collision.pa',{})); assert(check('legacy.pa0',{})); "
                "assert(check('family.pa0',nil)); assert(not check('collision.pa',nil)); "
                "assert(not check('response.pa1',{})); print('STATIC_COLLISION_SUFFIX=PASS')")
        result = subprocess.run([str(LUA), '-e', code], cwd=REPO_ROOT, timeout=30,
                                capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('STATIC_COLLISION_SUFFIX=PASS', result.stdout)

    def test_new_geometry_collision_step_only_gem2pa_no_refine_or_copy(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script = root / 'collision.ps1'
            script.write_text(r'''
param($Runner,$Root,$Mode)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$tokens=$null;$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($Runner,[ref]$tokens,[ref]$errors)
if($errors.Count){throw ($errors|Out-String)}
foreach($fn in @($ast.EndBlock.Statements|Where-Object {$_-is[Management.Automation.Language.FunctionDefinitionAst]})){
 . ([scriptblock]::Create($fn.Extent.Text))
}
$blocks=@($ast.FindAll({param($n) $n-is[Management.Automation.Language.ForEachStatementAst]-and $n.Variable.Extent.Text-eq'$occupancyName'-and $n.Condition.Extent.Text-eq'$occupancyNames'-and $n.Extent.Text.Contains("`$stage=`$occupancyName+'_gem2pa'")},$true))
if($blocks.Count-ne1){throw 'Collision-only block not unique'}
$names=@($ast.FindAll({param($n) $n-is[Management.Automation.Language.AssignmentStatementAst]-and $n.Left.Extent.Text-eq'$occupancyNames'},$true))
$overlayMode=@($ast.FindAll({param($n) $n-is[Management.Automation.Language.AssignmentStatementAst]-and $n.Left.Extent.Text-eq'$isCollisionOverlay'},$true))
if($names.Count-ne1-or$overlayMode.Count-ne1){throw 'Collision names/mode assignments not unique'}
if($Mode-eq'overlay'){
 $expectedNames=@('analyzer_collision_patch')
 $plan=@{operation='collision_overlay';analyzer_collision_patch_build=@{pa_bytes=8};resource_limits=@{process_tree_working_set_bytes=32;wall_clock_seconds_by_solver=@{simion=100}};levels=@{};committed_new_bytes=32;final_retained_estimate_bytes=24}
}else{
 $expectedNames=@('collision','ip_collision','detector')
 $plan=@{operation='refine';collision_build=@{pa_bytes=8};ip_collision_build=@{pa_bytes=8};detector_build=@{pa_bytes=8};levels=@{parent=@{resource_limits=@{process_tree_working_set_bytes=16;wall_clock_seconds_by_solver=@{simion=100}}}};committed_new_bytes=32;final_retained_estimate_bytes=24}
}
. ([scriptblock]::Create($names[0].Extent.Text))
. ([scriptblock]::Create($overlayMode[0].Extent.Text))
$RunDirectory=$Root;$pkg=@{run_dir=$Root};$runId='pure-collision';$exe='mock-simion';$lease=$null
$levelStatus=[ordered]@{};$timings=[ordered]@{};$script:calls=@();$script:exits=0
foreach($name in $expectedNames){$null=New-Item -ItemType Directory -Path (Join-Path $Root ('simion/'+$name))}
function Get-HostResourceBudget {param($Role,$Stage) if($Role-ne'SIMION'-or$Stage-ne'prepare'){throw 'Wrong host stage'};return @{memory_bytes=16}}
function Enter-HostResourceStage {param($Role,$Stage,$Budget,$RunId) return @{inherited=$false;token='fixture'}}
function Exit-HostResourceStage {param($Lease,[switch]$PassThru) $script:exits++;if($PassThru){@{status='released';token=$Lease.token}}}
function Update-HostResourceStage {throw 'Collision must not Refine'}
function Copy-Item {throw 'Collision must not copy any PA'}
function Write-RunJson {throw "Unexpected budget transport materialization"}
function Invoke-ResourceBudgetedProcess {
 param($Limits,$RunDir,$UsagePath,$FilePath,$WorkingDirectory,$ArgumentList,$RedirectStandardOutput,$RedirectStandardError)
 $script:calls+=,@($ArgumentList)
 $name=Split-Path -Leaf $WorkingDirectory
 if($FilePath-ne$exe-or$name-notin$expectedNames-or($ArgumentList-join',')-ne('--nogui,--noprompt,gem2pa,'+$name+'.gem,'+$name+'.pa')){throw 'Unexpected Refine/Fast Adjust/copy'}
 $expectedMemory=if($Mode-eq'overlay'){32}else{16}
 if($Limits.process_tree_working_set_bytes-ne$expectedMemory){throw 'Wrong ordinary/overlay resource limit source'}
 if($Limits.wall_clock_seconds-ne100){throw 'SIMION wall-clock observation limit differs from its numerical contract'}
 [IO.File]::WriteAllBytes((Join-Path $WorkingDirectory ($name+'.pa')),[byte[]]::new(8))
 if($Mode-eq'overlay'){[IO.File]::WriteAllText((Join-Path $WorkingDirectory ($name+'.pa-surf')),'fractional')}
 return @{exit_code=0}
}
. ([scriptblock]::Create($blocks[0].Extent.Text))
@{calls=$script:calls;statuses=$levelStatus;exits=$script:exits;overlay=$isCollisionOverlay}|ConvertTo-Json -Depth 10 -Compress
''', encoding='utf-8')
            for mode, expected in [('ordinary', {'collision', 'ip_collision', 'detector'}),
                                   ('overlay', {'analyzer_collision_patch'})]:
                with self.subTest(mode=mode):
                    case_root = root / mode
                    case_root.mkdir()
                    result = subprocess.run([PWSH, '-NoProfile', '-File', str(script), str(RUNNER), str(case_root), mode],
                                            cwd=REPO_ROOT, timeout=30, capture_output=True, text=True, encoding='utf-8')
                    self.assertEqual(result.returncode, 0, result.stderr)
                    value = json.loads(result.stdout)
                    self.assertEqual(value['overlay'], mode == 'overlay')
                    self.assertEqual(set(value['statuses']), expected)
                    for status in value['statuses'].values():
                        self.assertTrue(status['completed'])
                        self.assertFalse(status['refine_completed'])
                        self.assertFalse(status['crop_completed'])
                    self.assertEqual(value['exits'], len(expected))
                    self.assertEqual(len(value['calls']), len(expected))

    def execute_composition(self, failure='', pythonpath=None):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script = root / 'composition.ps1'
            script.write_text(r'''
param($Runner,$Root,$Failure,$RealPython)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$tokens=$null;$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($Runner,[ref]$tokens,[ref]$errors)
if($errors.Count){throw ($errors|Out-String)}
foreach($fn in @($ast.EndBlock.Statements|Where-Object {$_-is[Management.Automation.Language.FunctionDefinitionAst]})){
 . ([scriptblock]::Create($fn.Extent.Text))
}
$mode=@($ast.FindAll({param($node) $node-is[Management.Automation.Language.AssignmentStatementAst]-and $node.Left.Extent.Text-eq'$isComposition'},$true))
$choice=@($ast.FindAll({param($node) $node-is[Management.Automation.Language.IfStatementAst]-and $node.Extent.Text.Contains("$"+'stage='+"'compose_static_fields'")},$true))
if($mode.Count-ne1-or$choice.Count-ne1){throw 'Composition assignment/branch not unique'}
$RunDirectory=$Root;$repo=$Root;$runId='fixture';$python=if($Failure-eq'source_isolation'){$RealPython}else{Join-Path $Root 'python.exe'};$module='msplatform.applications.mr_native_field'
$planPath=Join-Path $Root 'plan.json'
$labels=@('parent','window_2','window_0','window_1')
$receipts=@{};foreach($label in $labels){$receipts[$label]=Join-Path $Root ('results/'+$label+'_receipt.json')}
$plan=@{operation='compose';execution_order=$labels;committed_new_bytes=10000;final_retained_estimate_bytes=9000;materialization=@{receipts=$receipts};levels=@{parent=@{resource_limits=@{process_tree_working_set_bytes=1024}}}}
$lease=$null;$timings=[ordered]@{};$levelStatus=[ordered]@{};$parentDone=$false;$windowDone=$false
$script:calls=@();$script:stages=@();$script:exits=0
foreach($name in @('inputs','results','logs')){$null=New-Item -ItemType Directory -Path (Join-Path $Root $name)}
function Get-HostResourceBudget {param($Role,$Stage) $script:stages+=@{action='budget';role=$Role;stage=$Stage};return @{}}
function Enter-HostResourceStage {param($Role,$Stage,$Budget,$RunId) $script:stages+=@{action='enter';role=$Role;stage=$Stage};return @{stage=$Stage;inherited=$false;token='fixture'}}
function Update-HostResourceStage {throw 'Composition must not switch to Refine/crop'}
function Exit-HostResourceStage {param($Lease,[switch]$PassThru) $script:exits++;if($PassThru){@{status='released';token=$Lease.token}}}
function Write-RunJson {throw "Unexpected budget transport materialization"}
function Invoke-ResourceBudgetedProcess {
 param($Limits,$RunDir,$UsagePath,$FilePath,$WorkingDirectory,$ArgumentList,$RedirectStandardOutput,$RedirectStandardError)
 if($FilePath-ne$python-or$WorkingDirectory-ne$repo-or$ArgumentList[-1]-ne'--compose'){throw 'Unexpected commercial/GEM/Refine/crop process'}
 $script:calls+=@{file=$FilePath;arguments=@($ArgumentList);working_directory=$WorkingDirectory}
 if($Failure-eq'source_isolation'){
  & $python @ArgumentList > $RedirectStandardOutput 2> $RedirectStandardError
  return @{exit_code=$LASTEXITCODE}
 }
 if($Failure-eq'exit_nonzero'){return @{exit_code=1}}
 foreach($label in $plan.execution_order){
  if($Failure-eq'missing_receipt'-and$label-eq'window_1'){continue}
  @{status='PASS'}|ConvertTo-Json|Set-Content -LiteralPath $plan.materialization.receipts[$label]
 }
 return @{exit_code=0}
}
$errorText=$null
try{
 . ([scriptblock]::Create($mode[0].Extent.Text))
 . ([scriptblock]::Create($choice[0].Extent.Text))
}catch{$errorText=$_.Exception.Message}
finally{if($lease){Exit-HostResourceStage -Lease $lease}}
@{calls=$script:calls;stages=$script:stages;levels=$levelStatus;error=$errorText;exits=$script:exits;composition=$isComposition;parent_refine=$parentDone;local_refine=$windowDone}|ConvertTo-Json -Depth 15 -Compress
''', encoding='utf-8')
            environment = os.environ.copy()
            if pythonpath is not None:
                environment['PYTHONPATH'] = str(pythonpath)
            result = subprocess.run([PWSH, '-NoProfile', '-File', str(script), str(RUNNER),
                                     str(root), failure, sys.executable], cwd=root, timeout=30,
                                    capture_output=True, text=True, encoding='utf-8', env=environment)
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)

    def test_composition_executes_one_python_materialization_in_gate_prepare(self):
        result = self.execute_composition()
        self.assertIsNone(result['error'])
        self.assertTrue(result['composition'])
        self.assertEqual(result['stages'], [dict(action='budget', role='GATE', stage='prepare'),
                                            dict(action='enter', role='GATE', stage='prepare')])
        self.assertEqual(len(result['calls']), 1)
        arguments = result['calls'][0]['arguments']
        self.assertEqual(arguments[:4], ['-I', '-B', '-m', 'msplatform.applications.mr_native_field'])
        self.assertEqual(arguments[4], '--plan')
        self.assertEqual(arguments[6], '--run-directory')
        self.assertEqual(arguments[8:], ['--compose'])
        self.assertEqual(result['exits'], 1)
        self.assertEqual(set(result['levels']), {'parent', 'window_0', 'window_1', 'window_2'})
        for level in result['levels'].values():
            self.assertEqual(level, dict(refine_completed=False, crop_completed=False,
                                         completed=True, materialized=True))
        self.assertFalse(result['parent_refine'])
        self.assertFalse(result['local_refine'])

    def test_composition_rejects_same_named_cwd_and_pythonpath_modules(self):
        for source_kind in ('cwd', 'pythonpath'):
            with self.subTest(source=source_kind), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                poison_root = root if source_kind == 'cwd' else root / 'environment'
                package = poison_root / 'msplatform/applications'
                package.mkdir(parents=True)
                for parent in (poison_root / 'msplatform', package):
                    (parent / '__init__.py').write_text('', encoding='utf-8')
                marker = root / 'poisoned.txt'
                (package / 'mr_native_field.py').write_text(
                    f'from pathlib import Path\nPath({str(marker)!r}).write_text("imported")\n'
                    'raise RuntimeError("poisoned provider imported")\n',
                    encoding='utf-8',
                )
                result = self.execute_composition(
                    'source_isolation', pythonpath=poison_root if source_kind == 'pythonpath' else None
                )
                self.assertEqual(result['calls'][0]['arguments'][:2], ['-I', '-B'])
                self.assertIsNotNone(result['error'])
                self.assertFalse(marker.exists())

    def test_composition_nonzero_exit_or_missing_receipt_fail_closed(self):
        nonzero = self.execute_composition('exit_nonzero')
        self.assertIn('materialization failed', nonzero['error'])
        self.assertEqual(nonzero['levels'], {})
        missing = self.execute_composition('missing_receipt')
        self.assertIn('Missing materialization receipt: window_1', missing['error'])
        self.assertNotIn('window_1', missing['levels'])
        for result in (nonzero, missing):
            self.assertEqual(len(result['calls']), 1)
            self.assertEqual(result['exits'], 1)
            self.assertFalse(result['parent_refine'])
            self.assertFalse(result['local_refine'])

    def test_response_publication_does_not_advertise_a_fly_binding(self):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / 'publication.ps1'
            script.write_text(r'''
param($Runner,$Root)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$tokens=$null;$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($Runner,[ref]$tokens,[ref]$errors)
if($errors.Count){throw ($errors|Out-String)}
$choice=@($ast.FindAll({param($node) $node-is[Management.Automation.Language.IfStatementAst]-and $node.Extent.Text.Contains('$responseBasis=Join-Path')},$true))
if($choice.Count-ne1){throw 'Response publication choice not unique.'}
$mode=@($ast.FindAll({param($node) $node-is[Management.Automation.Language.AssignmentStatementAst]-and $node.Left.Extent.Text-eq'$isResponse'},$true))
$mirrorMode=@($ast.FindAll({param($node) $node-is[Management.Automation.Language.AssignmentStatementAst]-and $node.Left.Extent.Text-eq'$isMirrorResponse'},$true))
if($mode.Count-ne1-or$mirrorMode.Count-ne1){throw 'Response mode assignment not unique.'}
$RunDirectory=$Root
$rows=@()
foreach($plan in @(@{},@{response_basis=$null},@{response_basis=@{axis='s1'}},@{role='mrtof_mirror_response_basis_plan'})){
 . ([scriptblock]::Create($mode[0].Extent.Text))
 . ([scriptblock]::Create($mirrorMode[0].Extent.Text))
 $fieldBinding=$null;$responseBasis=$null
 . ([scriptblock]::Create($choice[0].Extent.Text))
 $rows+=@{response=$isResponse;field_binding=$fieldBinding;response_basis=$responseBasis}
}
$rows|ConvertTo-Json -Compress
''', encoding='utf-8')
            result = subprocess.run([PWSH, '-NoProfile', '-File', str(script), str(RUNNER), directory],
                                    cwd=REPO_ROOT, timeout=30, capture_output=True,
                                    text=True, encoding='utf-8')
            self.assertEqual(result.returncode, 0, result.stderr)
            ordinary, ordinary_null, basis, mirror = json.loads(result.stdout)
            self.assertEqual(ordinary, ordinary_null)
            self.assertTrue(ordinary['field_binding'].endswith('field_binding.json'))
            self.assertIsNone(ordinary['response_basis'])
            self.assertIsNone(basis['field_binding'])
            self.assertTrue(basis['response_basis'].endswith('response_basis.json'))
            self.assertIsNone(mirror['field_binding'])
            self.assertTrue(mirror['response_basis'].endswith('response_basis.json'))

    def execute(self, order, parents, crops=(), failure='', reused=(), skipped_point=None, role=None):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            levels = {}
            for label in order:
                level = dict(parent_label=parents.get(label), resource_budget={},
                             resource_limits=dict(wall_clock_seconds_by_solver=dict(simion=100),
                                                  process_tree_working_set_bytes=1024),
                             box_mm=[0, -1, -2, 4, 4, 4], dimensions=[9, 7, 9],
                             pitch_mm=[.5, .5, .5])
                if label in crops:
                    level['crop'] = dict(method='pa:crop', persist=False,
                                         overwrite_private_working_pa=True, refine_after_crop=False,
                                         start_grid=[0, 0, 0], width_grid=[4, 6, 8],
                                         consumer_dimensions=[5, 7, 9], expected_consumer_pa_bytes=64)
                levels[label] = level
                if label in reused:
                    sealed = root / f'sealed_{label}.pa'
                    sealed.write_bytes(b'sealed readonly parent')
                    level['reuse_source'] = dict(pa_path=str(sealed), manifest=str(root / 'sealed.json'))
            plan = dict(levels=levels, execution_order=order,
                        window_labels=[label for label in order if label != 'parent'],
                        committed_new_bytes=10000, final_retained_estimate_bytes=9000,
                        refine_options=dict(convergence=1e-5))
            if role is not None:
                plan['role'] = role
            if skipped_point is not None:
                plan['refine_options']['skipped_point'] = skipped_point
            (root / 'plan.json').write_text(json.dumps(plan), encoding='utf-8')
            script = root / 'fixture.ps1'
            script.write_text(r'''
param($Runner,$Root,$Failure)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$tokens=$null;$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($Runner,[ref]$tokens,[ref]$errors)
if($errors.Count){throw ($errors|Out-String)}
foreach($fn in @($ast.EndBlock.Statements|Where-Object {$_-is[Management.Automation.Language.FunctionDefinitionAst]})){
 . ([scriptblock]::Create($fn.Extent.Text))
}
$loop=@($ast.FindAll({param($node) $node-is[Management.Automation.Language.ForEachStatementAst]-and $node.Extent.Text.Contains('$level=$plan.levels[$label]')},$true))
if($loop.Count-ne1){throw 'Execution loop not unique.'}
$mirrorMode=@($ast.FindAll({param($node) $node-is[Management.Automation.Language.AssignmentStatementAst]-and $node.Left.Extent.Text-eq'$isMirrorResponse'},$true))
$transportMode=@($ast.FindAll({param($node) $node-is[Management.Automation.Language.AssignmentStatementAst]-and $node.Left.Extent.Text-eq'$isTransportScalar'},$true))
if($mirrorMode.Count-ne1-or$transportMode.Count-ne1){throw 'Scalar mode assignment not unique.'}
$plan=Get-Content -LiteralPath (Join-Path $Root 'plan.json') -Raw|ConvertFrom-Json -AsHashtable
. ([scriptblock]::Create($mirrorMode[0].Extent.Text))
. ([scriptblock]::Create($transportMode[0].Extent.Text))
$isConsumerView=$false
$RunDirectory=$Root;$pkg=@{run_dir=$Root};$runId='fixture';$exe='mock';$frozen=@{builder='builder.lua';crop_adapter='crop.lua'}
$lease=$null;$parentGuard=$null;$parentDone=$false;$windowDone=$false
$timings=[ordered]@{};$levelStatus=[ordered]@{};$script:calls=@()
$cropWork=Join-Path $Root 'private'
$null=New-Item -ItemType Directory -Path $cropWork
foreach($name in @('inputs','logs','results')){$null=New-Item -ItemType Directory -Path (Join-Path $Root $name)}
foreach($label in $plan.execution_order){$null=New-Item -ItemType Directory -Path (Join-Path $Root ('simion/'+$label))}
function Get-HostResourceBudget {param($Role,$Stage) return @{}}
function Enter-HostResourceStage {param($Role,$Stage,$Budget,$RunId) return @{stage=$Stage;inherited=$false;token='fixture'}}
function Update-HostResourceStage {param($Lease,$Stage,$Budget,$RetainedMemoryBytes) return @{stage=$Stage;inherited=$Lease.inherited;token=$Lease.token}}
function Exit-HostResourceStage {param($Lease,[switch]$PassThru) if($PassThru){@{status='released';token=$Lease.token}}}
function Write-RunJson {param($Path,$Value,$Depth) $Value|ConvertTo-Json -Depth $Depth|Set-Content -LiteralPath $Path}
function Invoke-ResourceBudgetedProcess {
 param($Limits,$RunDir,$UsagePath,$FilePath,$WorkingDirectory,$ArgumentList,$RedirectStandardOutput,$RedirectStandardError,$TrackedScratch)
 $script:calls+=,@($ArgumentList)
 @{wall_clock_seconds=1;peak_process_tree_working_set_bytes=1}|ConvertTo-Json|Set-Content -LiteralPath $UsagePath
 if($Limits.wall_clock_seconds-ne100){throw 'SIMION wall-clock observation limit differs from its numerical contract'}
 $label=Split-Path -Leaf $WorkingDirectory
 if($ArgumentList[2]-eq'gem2pa'){
  $pa=Join-Path $WorkingDirectory $ArgumentList[4]
  [IO.File]::WriteAllBytes($pa,(New-Object byte[] 64))
  if(-not($isMirrorResponse-or$isTransportScalar)-or$label-eq'parent'){
   [IO.File]::WriteAllText($pa+'-surf','surface')
  }elseif($Failure-eq'empty_surface'){
   [IO.File]::WriteAllBytes($pa+'-surf',[byte[]]::new(0))
  }
 }elseif($ArgumentList[2]-eq'lua'-and$ArgumentList[3]-eq'crop.lua'){
  if($TrackedScratch-ne$cropWork-or(Split-Path -Parent $ArgumentList[5])-ne$cropWork){
   throw 'Native crop samples escaped the metered private owner.'
  }
  $dimensions=@($ArgumentList[10]-split','|ForEach-Object{[int]$_+1})
  if($Failure-eq'crop_dimensions'){$dimensions[0]++}
  @{status='PASS';refine_after_crop=$false;consumer_dimensions=$dimensions}|ConvertTo-Json|Set-Content -LiteralPath $ArgumentList[6]
  if($Failure-eq'surface_lost'){Remove-Item -LiteralPath ($ArgumentList[4]+'-surf')}
 }elseif($Failure-eq'refine_failure'-and$label-eq'window_0'){return @{exit_code=1}}
 elseif($ArgumentList[2]-eq'lua'-and$ArgumentList[3]-eq'builder.lua'){
  $witness=if($Failure-eq'missing_witness'){'no witness'}else{'EMPTY_FRACTIONAL_SURFACE_NODES=567'}
  [IO.File]::WriteAllText($RedirectStandardOutput,$witness)
 }
 return @{exit_code=0}
}
$errorText=$null
try{& ([scriptblock]::Create($loop[0].Extent.Text))}catch{$errorText=$_.Exception.Message}
finally{if($parentGuard){$parentGuard.Dispose()}}
@{calls=$script:calls;levels=$levelStatus;error=$errorText;parent_completed=$parentDone}|ConvertTo-Json -Depth 15 -Compress
''', encoding='utf-8')
            result = subprocess.run([PWSH, '-NoProfile', '-File', str(script), str(RUNNER),
                                     str(root), failure], cwd=REPO_ROOT, timeout=30,
                                    capture_output=True, text=True, encoding='utf-8')
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)

    def test_three_windows_use_execution_parent_and_crop_after_full_refine(self):
        result = self.execute(['parent', 'window_2', 'window_0', 'window_1'],
                              {'window_2': 'parent', 'window_0': 'window_2', 'window_1': 'window_2'},
                              ['window_0', 'window_1'])
        self.assertIsNone(result['error'])
        self.assertEqual([call[2] for call in result['calls']],
                         ['gem2pa', 'refine', 'gem2pa', 'lua', 'gem2pa', 'lua', 'lua', 'gem2pa', 'lua', 'lua'])
        builders = [call for call in result['calls'] if len(call) > 3 and call[3] == 'builder.lua']
        self.assertIn('parent', builders[0][5])
        self.assertTrue(all('window_2' in call[5] for call in builders[1:]))
        self.assertTrue(all(call[-1] == '1E-05' for call in builders))
        self.assertTrue(all(level['completed'] for level in result['levels'].values()))
        self.assertTrue(result['levels']['window_0']['crop_completed'])
        self.assertFalse(result['levels']['window_2']['crop_completed'])

    def test_single_window_keeps_same_execution_path(self):
        result = self.execute(['parent', 'window'], {'window': 'parent'})
        self.assertIsNone(result['error'])
        self.assertEqual(len(result['calls']), 4)
        self.assertTrue(result['levels']['window']['completed'])

    def test_scalar_window_without_surface_requires_native_zero_offset_witness(self):
        order, parents = ['parent', 'window'], {'window': 'parent'}
        for role in ('mrtof_mirror_response_basis_plan', 'mrtof_geometry_transport_field_plan'):
            with self.subTest(role=role):
                result = self.execute(order, parents, role=role)
                self.assertIsNone(result['error'])
                self.assertTrue(result['levels']['parent']['completed'])
                self.assertTrue(result['levels']['window']['completed'])
                self.assertEqual(result['levels']['window']['empty_surface_nodes'], 567)
                missing = self.execute(order, parents, role=role, failure='missing_witness')
                self.assertIn('Missing native zero-offset evidence', missing['error'])
                empty = self.execute(order, parents, role=role, failure='empty_surface')
                self.assertIn('Required fractional companion is absent or empty', empty['error'])

    def test_explicit_skipped_point_transports_parent_cli_and_local_lua(self):
        for flag in (False, True):
            with self.subTest(flag=flag):
                result = self.execute(['parent', 'window'], {'window': 'parent'}, skipped_point=flag)
                self.assertIsNone(result['error'])
                parent = next(call for call in result['calls'] if call[2] == 'refine')
                local = next(call for call in result['calls'] if len(call)>3 and call[3]=='builder.lua')
                self.assertIn('--skipped-point='+str(int(flag)), parent)
                self.assertEqual(local[-2:], ['1E-05', str(int(flag))])
        invalid = self.execute(['parent', 'window'], {'window': 'parent'}, skipped_point=0)
        self.assertIn('Boolean', invalid['error'])

    def test_reused_parent_and_central_skip_solver_and_supply_original_boundary(self):
        result = self.execute(['parent', 'window_2', 'window_0', 'window_1'],
                              {'window_2': 'parent', 'window_0': 'window_2', 'window_1': 'window_2'},
                              ['window_0', 'window_1'], reused=['parent', 'window_2'])
        self.assertIsNone(result['error'])
        self.assertEqual([call[2] for call in result['calls']],
                         ['gem2pa', 'lua', 'lua', 'gem2pa', 'lua', 'lua'])
        builders = [call for call in result['calls'] if call[3] == 'builder.lua']
        self.assertEqual(len(builders), 2)
        self.assertTrue(all(call[5].endswith('sealed_window_2.pa') for call in builders))
        self.assertFalse(result['parent_completed'])
        for label in ('parent', 'window_2'):
            self.assertTrue(result['levels'][label]['reused'])
            self.assertFalse(result['levels'][label]['refine_completed'])

    def test_failure_stops_remaining_levels_without_completion(self):
        for failure in ('refine_failure', 'crop_dimensions', 'surface_lost'):
            with self.subTest(failure=failure):
                result = self.execute(['parent', 'window_2', 'window_0', 'window_1'],
                                      {'window_2': 'parent', 'window_0': 'window_2', 'window_1': 'window_2'},
                                      ['window_0', 'window_1'], failure)
                self.assertIsNotNone(result['error'])
                self.assertFalse(result['levels']['window_0']['completed'])
                self.assertNotIn('window_1', result['levels'])

    def test_unfinished_or_cropped_parent_rejected(self):
        result = self.execute(['parent', 'window_0', 'window_2'],
                              {'window_0': 'window_2', 'window_2': 'parent'})
        self.assertIn('completed declared parent', result['error'])
        result = self.execute(['parent', 'window_2', 'window_0'],
                              {'window_2': 'parent', 'window_0': 'window_2'}, ['window_2'])
        self.assertIn('cropped consumer', result['error'])


@unittest.skipUnless(LUA.is_file(), 'installed Lua interpreter required; no SIMION process')
class NativeCropTest(unittest.TestCase):
    def execute(self, failure='', capture_wire=None):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script = root / 'fixture.lua'
            script.write_text(r'''
local adapter,root,failure=arg[1],arg[2],arg[3]
local opens,crops=0,0
local function object(nx)
 local p={nx=nx,ny=7,nz=9,dx_mm=.5,dy_mm=.5,dz_mm=.5,symmetry='3dplanar[x]',refined=true,refinable=true}
 function p:point(x,y,z) return x+y+z+(self.bad and 1 or 0),x==0 end
 function p:potential_vc(x,y,z) return math.abs(x)+y+z end
 function p:field_vc(x,y,z) return x<0 and -1 or 1,2,3 end
 function p:surface_info(x,y,z) if x==0 and y==1 and z==2 then return .5,nil,.25 end end
 function p:crop(x,y,z,wx,wy,wz,persist)
  assert(x==0 and y==0 and z==0 and not persist)
  crops=crops+1;self.nx=wx+1;self.ny=wy+1;self.nz=wz+1
  if failure=='node_changed' then self.bad=true end
 end
 function p:save(path) if failure=='save_failure' then return false,'save refused' end return true end
 function p:close() end
 function p:refine() error('crop must never Refine') end
 return p
end
simion={pas={}}
function simion.pas:open(path)
 opens=opens+1;local p=object(opens==1 and 9 or 5)
 if failure=='reload_pitch' and opens==2 then p.dx_mm=.25 end
 return p
end
arg={root..'/private.pa',root..'/samples.csv',root..'/receipt.json','9,7,9','0.5,0.5,0.5','0,0,0','4,6,8'}
assert(loadfile(adapter))()
assert(opens==2 and crops==1)
''', encoding='utf-8')
            result = subprocess.run([str(LUA), str(script), str(CROP), str(root), failure],
                                    cwd=REPO_ROOT, timeout=30, capture_output=True,
                                    text=True, encoding='utf-8')
            receipt = json.loads((root / 'receipt.json').read_text()) if result.returncode == 0 else None
            if receipt is not None:
                from msplatform.applications.mr_field_execution import _read_crop_samples
                if capture_wire is not None:
                    capture_wire((root / 'samples.csv').read_bytes())
                table = _read_crop_samples(root / 'samples.csv', receipt)
                self.assertEqual(table.num_rows, 218 + 2 * receipt['fractional_witness_count'])
                ordered = table.to_pylist()
                self.assertTrue(any(row['x_grid'] < 0 and row['ex_v_per_mm'] < 0 for row in ordered))
                self.assertTrue(any(row['ex_v_per_mm'] is None for row in ordered))
                self.assertTrue(any(row['surface_x'] == 0.5 and row['surface_y'] is None for row in ordered))
                wire = root / 'samples.csv'
                lines = wire.read_text().splitlines()
                cropped_fraction = next(i for i, line in enumerate(lines)
                                        if line.startswith('after_crop,fractional_witness,'))
                observed_node = lines[cropped_fraction].split(',')
                observed_node[6] = str(float(observed_node[6]) + 0.5)
                amended = lines.copy()
                amended[cropped_fraction] = ','.join(observed_node)
                wire.write_text('\n'.join(amended) + '\n')
                self.assertEqual(_read_crop_samples(wire, receipt)['node_potential_v'][cropped_fraction - 1].as_py(),
                                 float(observed_node[6]))
                observed_node[12] = '0.75'
                amended[cropped_fraction] = ','.join(observed_node)
                wire.write_text('\n'.join(amended) + '\n')
                with self.assertRaisesRegex(ValueError, 'after/reload fractional witness differs'):
                    _read_crop_samples(wire, receipt)
                changed = lines[107].split(',')
                changed[6] = str(float(changed[6]) + 0.5)
                lines[107] = ','.join(changed)
                wire.write_text('\n'.join(lines) + '\n')
                with self.assertRaisesRegex(ValueError, 'before/after/reload probe differs'):
                    _read_crop_samples(wire, receipt)
            return result, receipt

    def test_official_crop_preserves_signed_field_nodes_flags_and_fractional_samples(self):
        result, receipt = self.execute()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(receipt['status'], 'PASS')
        self.assertEqual(receipt['consumer_dimensions'], [5, 7, 9])
        self.assertEqual(receipt['retained_sample_count'], 56)
        self.assertGreater(receipt['fractional_witness_count'], 0)
        self.assertFalse(receipt['refine_after_crop'])
        self.assertFalse(receipt['qualification'])

    def test_crop_action_publishes_only_typed_witness_after_owner_stop(self):
        from unittest.mock import patch

        from pyarrow.parquet import read_table

        from msplatform.applications import mr_field_execution as provider
        from msplatform.io.manifest_records import file_record

        wire_payload = []
        generated, crop_receipt = self.execute(capture_wire=wire_payload.append)
        self.assertEqual(generated.returncode, 0, generated.stderr)
        self.assertEqual(len(wire_payload), 1)
        for stopped in (True, False):
            with self.subTest(stopped=stopped), tempfile.TemporaryDirectory() as directory:
                parent = Path(directory)
                run, work = parent / "physical", parent / "private"
                results = run / "results"
                results.mkdir(parents=True)
                work.mkdir()
                summary_path = run / "summary.json"
                inputs = run / "inputs"
                inputs.mkdir()
                source_input = inputs / "source.json"
                source_input.write_text("{}", encoding="utf-8")
                run_config = run / "run_config.json"
                run_config.write_text(json.dumps({"inputs": {"source": "inputs/source.json"}}), encoding="utf-8")
                wire = work / "window_0_crop_samples.csv"
                summary = {"status": "success", "levels": {"window_0": {"crop_completed": True}}}

                class Session:
                    run_id = "fixture"
                    run_dir = parent / "alias"
                    artifact_run_dir = run
                    result_dir = results
                    log_dir = run / "logs"

                    def __init__(self):
                        self.run_config = run_config
                        self.transitions = []
                        self.file_roles = {}
                        self.discards = 0

                    def native_work_directory(self):
                        return work

                    def mark_native_work_writer_uncertain(self, uncertain):
                        self.transitions.append(uncertain)

                    def discard_native_work(self):
                        if self.transitions != [True, False]:
                            raise AssertionError("discard before verified stop")
                        self.discards += 1
                        shutil.rmtree(work)

                    def canonical_path(self, path):
                        path = Path(path)
                        return (self.artifact_run_dir / path).resolve() if not path.is_absolute() else path.resolve()

                    def declare_file(self, path, role):
                        if not path.is_relative_to(run):
                            raise AssertionError("only the physical run is public")
                        self.file_roles[str(path)] = role
                        return path

                def invoke(session, **action):
                    self.assertEqual(session.transitions, [True])
                    self.assertEqual(action["arguments"], {"PrivateCropWork": str(work), "RequestPath": "fixture"})
                    wire.write_bytes(wire_payload[0])
                    (results / "window_0_crop_receipt.json").write_text(json.dumps(crop_receipt))
                    summary_path.write_text(json.dumps(summary))
                    if stopped:
                        (work / "crop_writer_stopped.json").write_text(json.dumps({
                            "schema_version": 1, "role": "mr_crop_writer_stopped", "run_id": session.run_id
                        }))
                    return summary

                session = Session()
                with patch.object(provider._powershell, "invoke", side_effect=invoke):
                    if not stopped:
                        with self.assertRaisesRegex(ValueError, "writer stop receipt is missing or invalid"):
                            provider._crop_action(session, crop_labels=("window_0",), arguments={"RequestPath": "fixture"})
                        self.assertEqual(session.transitions, [True])
                        self.assertEqual(session.discards, 0)
                        self.assertEqual(wire.read_bytes(), wire_payload[0])
                        self.assertNotIn("crop_witnesses", json.loads(summary_path.read_text()))
                        self.assertEqual(list(run.rglob("*.parquet")), [])
                        self.assertFalse(session.run_dir.exists())
                        continue
                    result = provider._crop_action(
                        session, crop_labels=("window_0",), arguments={"RequestPath": "fixture"}
                    )
                self.assertEqual(result["status"], "success")
                self.assertEqual(session.transitions, [True, False])
                self.assertEqual(session.discards, 1)
                self.assertFalse(work.exists())
                self.assertFalse(session.run_dir.exists())
                witness = results / "window_0_crop_samples.parquet"
                self.assertEqual(list(run.rglob("*.parquet")), [witness])
                self.assertEqual(list(run.rglob("*.csv")), [])
                self.assertIn(witness, result["output_paths"])
                self.assertNotIn(source_input, result["output_paths"])
                self.assertEqual(read_table(witness).num_rows, 218 + 2 * crop_receipt["fractional_witness_count"])
                report = json.loads(summary_path.read_text())
                self.assertEqual(report["crop_witnesses"], {
                    "window_0": file_record(witness, "required_evidence", recorded_path=Path("results") / witness.name)
                })

    def test_crop_change_save_failure_and_reload_identity_fail_closed(self):
        for failure in ('node_changed', 'save_failure', 'reload_pitch'):
            with self.subTest(failure=failure):
                result, receipt = self.execute(failure)
                self.assertNotEqual(result.returncode, 0)
                self.assertIsNone(receipt)


if __name__ == '__main__':
    unittest.main()
