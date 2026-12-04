"""Inert PowerShell contract checks for RF COMSOL mass Job completion."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[2]

@unittest.skipUnless(os.name=='nt' and shutil.which('pwsh'),'Windows PowerShell required')
class WindowsJobMassTests(unittest.TestCase):
    def test_actual_mass_completion_and_managed_launcher_dispatch(self):
        with tempfile.TemporaryDirectory(prefix='winjob-mass-contract-') as name:
            root=Path(name); script=root/'check.ps1'
            script.write_text(r'''
param($Root,$Package,$Mass,$Launcher,$StoreSupport)
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
function Import-ActualFunction($Path,$Name){
 $tokens=$null;$errors=$null
 $ast=[Management.Automation.Language.Parser]::ParseFile($Path,[ref]$tokens,[ref]$errors)
 if($errors.Count){throw "PowerShell parse error $Path"}
 $found=@($ast.FindAll({param($n)$n-is[Management.Automation.Language.FunctionDefinitionAst]-and$n.Name-ceq$Name},$true))
 if($found.Count-ne1){throw "missing unique function $Name"};return $found[0].Extent.Text
}
Invoke-Expression (Import-ActualFunction $Mass 'Get-MassFilterComsolWriterCompletion')
Invoke-Expression (Import-ActualFunction $StoreSupport 'Add-RfStoreResourceRelease')
Invoke-Expression (Import-ActualFunction $Launcher 'Start-ComsolLauncherProcess')
$packageRoot=$Package;$nativeAttempted=$true;$RunId='inert';$launcherCompletion=Join-Path $Root 'launcher.json'
$ack=Join-Path $Root 'ack.json';$worker=Join-Path $Root 'worker.json';$nonce='a'*32
@{nonce=$nonce;binding_id='binding'}|ConvertTo-Json|Set-Content $ack
$env:MASS_SPECTROMETRY_NATIVE_JOB_CONTROL=@{nonce=$nonce;ack=$ack;worker=$worker}|ConvertTo-Json -Compress
$job=@{schema_version=1;kind='windows_job_v1';nonce=$nonce;binding_id='binding';state='not_created';active_processes=0;process_id=$null;started_at_utc_ticks=$null;root_exit_code=$null}
$hostRelease=@{inherited=$false;token='token';error=$null;result=@{status='released';token='token'}}
function Save-Receipt($Job,$Release,$Operations){@{role='comsol_launcher_completion';run_id='inert';job=$Job;host_release=$Release;operations=@($Operations)}|ConvertTo-Json -Depth 20|Set-Content $launcherCompletion}
Save-Receipt $job $hostRelease @();$out=Get-MassFilterComsolWriterCompletion
if(@($out.operations).Count-ne0-or@($out.resource_releases).Count-ne0){throw 'not-created invented operation'}
foreach($variant in @('worker','nonce','release')){
 $bad=$job.Clone();$release=$hostRelease
 if($variant-eq'worker'){Set-Content $worker 'registered'}
 if($variant-eq'nonce'){$bad.nonce='b'*32}
 if($variant-eq'release'){$release=@{inherited=$false;token='token';error=$null;result=$null}}
 Save-Receipt $bad $release @();$rejected=$false
 try{$null=Get-MassFilterComsolWriterCompletion}catch{$rejected=$true}
 if(-not$rejected){throw "accepted $variant"};Remove-Item $worker -ErrorAction SilentlyContinue
}
$legacy=@{role='comsol_launcher_completion';run_id='inert';host_release=$hostRelease;operations=@(@{operation_id='launch';observation=@{exit_confirmed=$true;returncode=0}})}
$legacy|ConvertTo-Json -Depth 20|Set-Content $launcherCompletion
$out=Get-MassFilterComsolWriterCompletion
if(@($out.operations).Count-ne1-or$out.operations[0].operation_id-cne'comsol-launch'-or$out.operations[0].observation.returncode-ne0-or@($out.resource_releases).Count-ne1-or$out.resource_releases[0].completion_receipt.host_release.token-cne'token'){throw 'started receipt differs'}
$UseManagedJob=$true;$WorkingDirectory=$Root;$resourceLease=@{token='inert'};$RunDir=$Root
function Start-RepositoryJobProcess {param($FilePath,$Arguments,$WorkingDirectory,$Lease,$RunDirectory)
 if($FilePath-cne'inert.exe'-or$Arguments[0]-cne'arg'-or$WorkingDirectory-cne$Root-or$Lease.token-cne'inert'-or$RunDirectory-cne$Root){throw 'dispatch arguments differ'}
 return 'PUBLIC_JOB_DISPATCH'
}
if((Start-ComsolLauncherProcess -FilePath 'inert.exe' -Arguments @('arg'))-cne'PUBLIC_JOB_DISPATCH'){throw 'Job route not used'}
''',encoding='utf8')
            args=[shutil.which('pwsh'),'-NoProfile','-File',str(script),str(root),str(ROOT/'src/msplatform'),
                  str(ROOT/'src/msplatform/applications/resources/rf_mass_filter_comsol_stage.ps1'),
                  str(ROOT/'src/msplatform/adapters/comsol/launcher/run_comsol_r2025b.ps1'),
                  str(ROOT/'src/msplatform/execution/resources/rf_store_worker.ps1')]
            result=subprocess.run(args,cwd=root,capture_output=True,text=True,encoding='utf8',timeout=30,check=False)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
