"""The Focus action must confirm the actual Fly writer before reading its wire."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[4]
ACTION = REPO / "src/msplatform/applications/resources/component_focus_flight_action.ps1"
SUPPORT = REPO / "src/msplatform/execution/resources/resource_process_support.ps1"
PROBE = r"""
param($Action,$Support,$Root,$InertPython,$ArgvProbe)
$ErrorActionPreference='Stop'
Set-StrictMode -Version Latest
foreach($definition in @(@{path=$Action;name='Invoke-OaFocusNativeFly'},
                         @{path=$Support;name='ConvertTo-GateProcessArgument'})){
 $errors=$null
 $ast=[Management.Automation.Language.Parser]::ParseFile($definition.path,[ref]$null,[ref]$errors)
 if($errors.Count){throw ("Script failed to parse: "+($errors -join '; '))}
 $fn=$ast.Find({param($n)$n-is[Management.Automation.Language.FunctionDefinitionAst]-and$n.Name-eq$definition.name},$true)
 if($null-eq$fn){throw "Missing helper: $($definition.name)"}
 . ([scriptblock]::Create($fn.Extent.Text))
}
$script:selected=Join-Path $Root 'simion.exe'
$script:solver=Join-Path $Root 'solver λ directory'
$null=[IO.Directory]::CreateDirectory($script:solver)
$script:inputFly=Join-Path $script:solver 'birth λ packet.fly2'
$script:inputIob=Join-Path $script:solver 'focus μ model.iob'
[IO.File]::WriteAllText($selected,'inert: not an executable')
function Invoke-ResourceBudgetedProcess {
 param($Limits,$RunDir,$UsagePath,$FilePath,$ArgumentList,$WorkingDirectory,
       $RedirectStandardOutput,$RedirectStandardError,[hashtable]$Environment,[switch]$RequireImmutableInputDrain,
       $ProcessObservationMetadata)
 $script:calls++
 if($null-ne$Limits-or-not$RequireImmutableInputDrain-or$FilePath-cne$script:selected-or
    $WorkingDirectory-cne$script:solver-or$RunDir-cne$Root-or
    $Environment.Count-ne1-or$Environment['MSPLATFORM_OA_FOCUS_EVENTS_WIRE']-cne$script:wire-or
    $RedirectStandardOutput-ne(Join-Path $Root 'focus.log')-or
    $RedirectStandardError-ne(Join-Path $Root 'focus.stderr.log')){
   throw 'Fly passed the wrong lease, capture, or process scope'
 }
 if(($ArgumentList-join'|')-cne('--nogui|--noprompt|fly|--trajectory-quality|12.5|--particles|"'+
    $script:inputFly+'"|--programs|1|--retain-trajectories|0|"'+$script:inputIob+'"')){
   throw 'Fly argv changed or absolute paths with spaces were not encoded'
 }
 if($ProcessObservationMetadata.stage-cne'oa_focus_fly'-or
    $ProcessObservationMetadata.role-cne'SIMION'-or$ProcessObservationMetadata.run_id-cne'focus-fixture'){
   throw 'Fly passed the wrong operation identity'
 }
 if($IsWindows-and$script:scenario-eq'ok'){
   $previous=$env:MSPLATFORM_OA_FOCUS_EVENTS_WIRE
   Push-Location -LiteralPath $script:solver
   try{
     $env:MSPLATFORM_OA_FOCUS_EVENTS_WIRE=$script:wire
     $legacy=& $InertPython -I -B $ArgvProbe --nogui --noprompt fly --trajectory-quality $(12.5) --particles $script:inputFly --programs 1 --retain-trajectories 0 $script:inputIob
     if($LASTEXITCODE-ne0){throw 'Legacy argv witness failed'}
   }finally{
     $env:MSPLATFORM_OA_FOCUS_EVENTS_WIRE=$previous
     Pop-Location
   }
   $actual=Join-Path $Root 'actual-argv.json'
   $errorLog=Join-Path $Root 'argv.stderr.log'
   $encoded=@('-I','-B',(ConvertTo-GateProcessArgument $ArgvProbe))+@($ArgumentList)
   $p=Start-Process -FilePath $InertPython -ArgumentList $encoded -WorkingDirectory $WorkingDirectory -Environment $Environment -RedirectStandardOutput $actual -RedirectStandardError $errorLog -PassThru -Wait -WindowStyle Hidden
   if($p.ExitCode-ne0-or($legacy|Out-String).Trim()-cne(Get-Content -LiteralPath $actual -Raw).Trim()){
     throw "Windows inert argv, CWD, or wire environment changed: $legacy / $(Get-Content -LiteralPath $actual -Raw)"
   }
   Write-Host 'FOCUS_FLY_WINDOWS_ARGV=PASS'
 }
 $start=@{requested_executable=$FilePath;actual_image_path=$FilePath;actual_image_status='known';
          identity_status='known';root_process_id=374;root_process_started_at_utc_ticks=[long]700;
          operation=$ProcessObservationMetadata}
 $sample=@{active_process_ids=@();unknown_ancestry_process_ids=@();ancestry_complete=$true}
 $stop=@{wait_phase='immutable_drain_confirmed_empty';wait_reason='confirmed_empty';
         root_exit_confirmed=$true;root_process_id=374;root_process_started_at_utc_ticks=[long]700;sample=$sample}
 if($script:scenario-eq'late_child'){$sample.active_process_ids=@(375)}
 if($script:scenario-eq'unknown_family'){$sample.ancestry_complete=$false;$sample.unknown_ancestry_process_ids=@(375)}
 if($script:scenario-eq'wrong_image'){$start.actual_image_path=Join-Path $Root 'pwsh.exe'}
 if($script:scenario-eq'unknown_image'){$start.actual_image_status='unknown'}
 if($script:scenario-eq'reused_pid'){$stop.root_process_started_at_utc_ticks=[long]701}
 if($script:scenario-eq'parent_only'){$stop.wait_phase='root_handle_exited'}
 if($script:scenario-ne'missing'){
   @{process_start=$start;last_process_observation=$stop}|ConvertTo-Json -Depth 10|
     Set-Content -LiteralPath $UsagePath -Encoding utf8
 }
 return @{exit_code=0;resource_budget_exceeded=$false;root_process_id=374;root_process_started_at_utc_ticks=[long]700}
}
$script:calls=0
foreach($mode in @('ok','late_child','unknown_family','wrong_image','unknown_image','reused_pid','parent_only','missing','stale','existing_wire','relative_wire')){
 $script:scenario=$mode
 $wireDir=Join-Path $Root ("wire-"+$mode)
 $null=[IO.Directory]::CreateDirectory($wireDir)
 $script:wire=Join-Path $wireDir 'private λ wire.csv'
 $usage=Join-Path $Root 'focus_fly_process.json'
 if(Test-Path -LiteralPath $usage){Remove-Item -LiteralPath $usage}
 if(Test-Path -LiteralPath $wire){Remove-Item -LiteralPath $wire}
 if($mode-eq'existing_wire'){[IO.File]::WriteAllText($wire,'stale')}
 $wireArgument=if($mode-eq'relative_wire'){'relative.csv'}else{$wire}
 if($mode-eq'stale'){[IO.File]::WriteAllText($usage,'{}')}
 $before=$script:calls;$failure=$null
 try{
   Invoke-OaFocusNativeFly -SimionExe $selected -Solver $script:solver -RunDir $Root -Logs $Root -RunId focus-fixture -TrajectoryQuality 12.5 -Fly $inputFly -Iob $inputIob -EventsWire $wireArgument
 }catch{$failure=$_.Exception.Message}
 if($mode-eq'ok'){
   if($null-ne$failure){throw $failure}
 }elseif($mode-eq'stale'){
   if($failure-notlike'*already exists*'){throw "Stale receipt not refused: $failure"}
 }elseif($mode-eq'existing_wire'){
   if($failure-notlike'*private events wire already exists*'){throw "Existing wire not refused: $failure"}
 }elseif($mode-eq'relative_wire'){
   if($failure-notlike'*requires the explicit private events wire path*'){throw "Relative wire not refused: $failure"}
 }elseif($mode-eq'missing'){
   if($failure-notlike'*receipt is missing*'){throw "Missing receipt not refused: $failure"}
 }elseif($failure-notlike'*native process stop is unverified*'){
   throw "Invalid native stop not refused in $mode : $failure"
 }
 if($script:calls-ne($before+$(if($mode-in@('stale','relative_wire','existing_wire')){0}else{1}))){
   throw "Unexpected number of Fly launches in $mode"
 }
 $marker=Join-Path $wireDir 'fly-writer-active'
 if($mode-in@('late_child','unknown_family','wrong_image','unknown_image','reused_pid','parent_only','missing')-and-not(Test-Path -LiteralPath $marker -PathType Leaf)){
   throw "Unverified Fly lost its active marker in $mode"
 }
 if($mode-eq'ok'-and(Test-Path -LiteralPath $marker)){throw 'Verified Fly retained its active marker'}
}
'FOCUS_FLY_STOP_CASES=11'
"""


@unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
class FocusNativeFlyStopTests(unittest.TestCase):
    def test_exact_fly_identity_and_complete_drain_are_required(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            probe = root / "probe.ps1"
            probe.write_text(PROBE, encoding="utf-8")
            argv_probe = root / "capture argv.py"
            argv_probe.write_text(
                "import json,os,sys; print(json.dumps(dict("
                "argv=sys.argv[1:],cwd=os.getcwd(),wire=os.environ.get("
                "'MSPLATFORM_OA_FOCUS_EVENTS_WIRE')),ensure_ascii=True))\n",
                encoding="utf-8",
            )
            result = subprocess.run(
                ["pwsh", "-NoProfile", "-NonInteractive", "-File", str(probe),
                 str(ACTION), str(SUPPORT), str(root), sys.executable, str(argv_probe)],
                cwd=root, capture_output=True, encoding="utf-8", timeout=30, check=False,
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("FOCUS_FLY_STOP_CASES=11", result.stdout)
        if os.name == "nt":
            self.assertIn("FOCUS_FLY_WINDOWS_ARGV=PASS", result.stdout)
