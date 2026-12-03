"""Exercise fixed-profile admission using the original frozen resolver."""
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[4] / "src" / "msplatform" / "components" / "rf_multipole"
REPO = PROJECT.parents[3]


class PublishedDesignFreshnessTests(unittest.TestCase):
    def test_selected_profiles_reject_stale_and_ignore_future_live_sources(self):
        for profile in ("interface", "mass_filter"):
            with self.subTest(profile=profile), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                script = root / "check.ps1"
                script.write_text(r'''param($Repo,$Python,$Root,$Profile)
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
. (Join-Path $Repo 'src/msplatform/execution/resources/run_artifact_support.ps1')
. (Join-Path $Repo 'src/msplatform/execution/resources/frozen_python_package.ps1')
. (Join-Path $Repo 'src/msplatform/applications/resources/rf_design_publication.ps1')
$snapshot=Join-Path $Root 'snapshot'
$facts=New-RfPublishedDesignFreshnessPackage -Python $Python -SourceRoot $Repo -SnapshotRoot $snapshot -Profile $Profile
if($facts.profile-cne$Profile-or-not(Test-Path $facts.resolved_path)){throw 'Lost selected checked publication'}
if($facts.execution.module_stdout-notlike'*RESOLVED_DESIGN=PASS*'){throw 'Original checker did not execute'}
$request=@($facts.package.files|Where-Object{$_.relative_path-like'*/requests/*.json'})
if($request.Count-ne1){throw 'More than the selected governance request was frozen'}
$source=Join-Path $Root 'source'
foreach($entry in $facts.package.files){
 $target=Join-Path $source $entry.relative_path
 [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($target))|Out-Null
 [IO.File]::Copy($entry.path,$target)
}
# Reuse only the immutable selected inventory, not the checked package or mutable source.
# Both checker executions and the separate good/stale snapshots remain real.
$sourcePackage=New-FrozenPythonPackage -Python $python -SourceRoot $source -CodeRoot (Join-Path $Root 'source_good') `
 -RelativePaths @($facts.package.files.relative_path)
Assert-FrozenPythonPackage -Package $sourcePackage
. (Get-FrozenPythonPackageFile -Package $sourcePackage -RelativePath 'src/msplatform/execution/resources/frozen_python_package.ps1')
$sourceCheck=Invoke-IsolatedFrozenPythonModule -Python $Python -Package $sourcePackage `
 -Module 'msplatform.applications.rf_design_publication' `
 -Arguments @('--project-root',(Join-Path $Root 'source_good/src/msplatform/components/rf_multipole'),'--repository-root',(Join-Path $Root 'source_good'),'--profile',$Profile,'--check') -DistributionNames @('jsonschema','referencing') `
 -RequiredModuleNames @('msplatform.applications.rf_design_publication') -ForbiddenRoots @($source)
$resolvedRelative=[IO.Path]::GetRelativePath($snapshot,$facts.resolved_path)
$sourceFacts=@{profile=$Profile;package=$sourcePackage;execution=$sourceCheck;
 resolved_path=Get-FrozenPythonPackageFile -Package $sourcePackage -RelativePath $resolvedRelative}
$originalInventory=@($facts.package.files|ForEach-Object{$_.relative_path+' '+$_.sha256})
$sourceInventory=@($sourceFacts.package.files|ForEach-Object{$_.relative_path+' '+$_.sha256})
if(($originalInventory-join"`n")-cne($sourceInventory-join"`n")){throw 'Selected frozen bytes changed'}
if($sourceFacts.execution.module_stdout-notlike'*RESOLVED_DESIGN=PASS*'){throw 'Isolated source checker did not execute'}
[IO.File]::AppendAllText((Join-Path $source $resolvedRelative),' ')
$failed=$false
try{New-RfPublishedDesignFreshnessPackage -Python $Python -SourceRoot $source -SnapshotRoot (Join-Path $Root 'bad') -Profile $Profile|Out-Null}catch{$failed=$true}
if(-not$failed){throw 'Stale selected publication was accepted'}
# A subsequent live/default change cannot rebind the completed frozen check.
[IO.File]::WriteAllText((Join-Path $source $request[0].relative_path),'{}')
$recheck=Invoke-IsolatedFrozenPythonModule -Python $Python -Package $sourceFacts.package `
 -Module 'msplatform.applications.rf_design_publication' `
 -Arguments @('--project-root',(Join-Path $Root 'source_good/src/msplatform/components/rf_multipole'),'--repository-root',(Join-Path $Root 'source_good'),'--profile',$Profile,'--check') -RequiredModuleNames @('msplatform.applications.rf_design_publication') `
 -ForbiddenRoots @($Repo,$source)
if($recheck.module_stdout-notlike'*RESOLVED_DESIGN=PASS*'){throw 'Frozen check read later defaults'}
@{profile=$Profile;files=$facts.package.files.Count;resolved=$resolvedRelative;stale_rejected=$failed}|ConvertTo-Json -Compress
''', encoding="utf-8")
                result = subprocess.run(["pwsh", "-NoProfile", "-File", str(script), str(REPO),
                                         sys.executable, str(root), profile], cwd=root,
                                        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("STALE=", result.stdout + result.stderr)
                facts = json.loads(result.stdout.splitlines()[-1])
                self.assertEqual(facts["profile"], profile)
                self.assertTrue(facts["stale_rejected"])

    def test_consumers_use_only_their_checked_snapshot_and_propagate_failure(self):
        paths = ((REPO / "src/msplatform/applications/resources/rf_interface_comsol_stage.ps1", "interface"),
                 (REPO / "src/msplatform/applications/resources/rf_interface_simion_stage.ps1", "interface"),
                 (REPO / "src/msplatform/applications/resources/rf_mass_filter_simion_stage.ps1", "mass_filter"))
        for relative, profile in paths:
            source = relative.read_text(encoding="utf-8")
            start = source.index("    $publishedDesignFreshness = New-RfPublishedDesignFreshnessPackage")
            end = source.index("-Depth 16", start) + len("-Depth 16")
            block = source[start:end]
            with self.subTest(consumer=relative), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                script = root / "wire.ps1"
                script.write_text(r'''param($InputRoot,$Python,$Expected)
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
$inputDir=$InputRoot;$repoRoot='selected-source';$python=$Python;$script:expectedPython=$Python
$script:observed=@();$script:fail=$false
function New-RfPublishedDesignFreshnessPackage {param($Python,$SourceRoot,$SnapshotRoot,$Profile)
 if($Profile-cne$Expected-or$SourceRoot-cne'selected-source'-or$Python-cne$script:expectedPython){throw 'Wrong admission parameters'}
 $script:observed+=@($Profile)
 if($script:fail){throw 'INJECTED_FRESHNESS_FAILURE'}
 return @{resolved_path=(Join-Path $SnapshotRoot 'checked.json')}
}
function Write-RunJson {param($Path,$Value,$Depth)}
''' + block + r'''
if($frozenResolved-cne(Join-Path (Join-Path $inputDir 'published_design_snapshot') 'checked.json')){throw 'Consumer bypassed checked resolved'}
$script:fail=$true;$downstream=0;$caught=$null
try{
''' + block + r'''
 $downstream++
}catch{$caught=$_.Exception.Message}
if($caught-cne'INJECTED_FRESHNESS_FAILURE'-or$downstream-ne0-or$script:observed.Count-ne2){throw 'Admission failure did not stop consumer'}
'CONSUMER_ADMISSION=PASS'
''', encoding="utf-8")
                result = subprocess.run(["pwsh", "-NoProfile", "-File", str(script), str(root),
                                         sys.executable, profile], cwd=root, capture_output=True, text=True,
                                        encoding="utf-8", timeout=30)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("CONSUMER_ADMISSION=PASS", result.stdout)
