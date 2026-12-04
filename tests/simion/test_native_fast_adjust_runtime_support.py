"""Software fixtures for the private family namespace; no SIMION is launched."""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import shutil
import subprocess
import sys
import tempfile
import unittest

from msplatform.io.file_identity import file_sha256
from tests.simion.test_pa_family_cache import identity, write_historical_family
from msplatform.applications import pa_family_store
from msplatform.storage import ArtifactStore


REPO = Path(__file__).resolve().parents[2]


class NativeFastAdjustRuntimeSupportTests(unittest.TestCase):
    def test_store_source_lease_is_owned_outside_native_composition(self):
        root = Path(__file__).resolve().parents[2]/'src/msplatform'
        scripts = root/'adapters/simion/resources'
        adapter = (scripts/'native_fast_adjust_runtime_support.ps1').read_text(encoding='utf-8')
        broker_name = 'pa_family_source_lease.ps1'
        broker = (root/'applications/resources'/broker_name).read_text(encoding='utf-8')
        self.assertNotIn('applications.pa_family_worker', adapter)
        self.assertNotIn('Get-NativeFastAdjustRuntimeSource', adapter)
        self.assertIn('applications.pa_family_worker', broker)
        self.assertIn('$bank=& $ClaimSource $sourceArguments', adapter)
        self.assertIn('$bank.source_claim_process.HasExited', adapter)
        self.assertIn('finally { & $ReleaseSource $bank }', adapter)
        for name in ('build_oatof_simion_runtime.ps1', 'build_mr_native_family.ps1'):
            self.assertFalse((scripts/name).exists())
            source = (root/'applications/resources'/name).read_text(encoding='utf-8')
            self.assertIn("$PSScriptRoot '"+broker_name, source)
            self.assertIn('-RetainSourceClaim', source)
            self.assertIn('Close-NativeFastAdjustRuntimeSource', source)

    def test_governed_transaction_uses_guarded_private_copy_without_generation(self):
        from tests.simion.test_pa_family_cache import HistoricalPAFamilyCacheTests
        fixture = HistoricalPAFamilyCacheTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        root = fixture.root
        store = ArtifactStore(root/'store')
        reservation = store.reserve(4096)
        lease_id = reservation.__enter__()
        self.addCleanup(reservation.__exit__, None, None, None)
        run = store.root/'runs/fixture'
        run.mkdir(parents=True)
        producer = run/'run_config.json'
        producer.write_text(json.dumps(dict(run_id='fixture', project='fixture')), encoding='utf-8')
        exporter = root/'export.lua'
        exporter.write_text('-- inert exporter identity', encoding='utf-8')
        names = ('field.pa#', 'field.response1.pa', 'responses.json')
        recipe = dict(schema_version=2, source_location='build_scratch', receipt_name='responses.json',
            exporter_path=str(exporter), exports=[dict(response_id=1, source_name='field.pa1', standalone_name='field.response1.pa')])
        first = pa_family_store.advance_store_pa_family_transaction(store, identity(), names, response_receipt=recipe)
        (first.build_directory/'field.pa#').write_bytes(b'raw')
        (first.build_directory/'field.response1.pa').write_bytes(b'inert PA bytes')
        (first.scratch_directory/'field.pa1').write_bytes(b'inert PA bytes')
        sealed = pa_family_store.advance_store_pa_family_transaction(store, identity(), names, response_receipt=recipe)
        transaction = json.loads((sealed.transaction_directory/'transaction.json').read_text(encoding='utf-8'))
        (sealed.scratch_directory/'field.pa1').chmod(stat.S_IWRITE)
        (sealed.scratch_directory/'field.pa1').unlink()
        session = dict(role='store_native_stage_capacity', status='active', artifact_root=str(store.root),
            lease_id=lease_id, owner='store-native:fixture')
        (root/'session.json').write_text(json.dumps(session), encoding='utf-8')
        ArtifactStore(root/'foreign-store')
        native_history = root/'historical-native.pa1'
        native_history.write_bytes(b'inert PA bytes')
        archived = write_historical_family(root/'history', identity(), sealed.build_directory, names,
            owner='historical-fixture', producer_run_config=producer, response_receipt=recipe,
            scratch_sources={'field.pa1': native_history}, publish=False)
        archived_path = archived.transaction_directory/'transaction.json'
        archived_bytes = archived_path.read_bytes()
        (store.root/'work/historical-transaction.json').write_bytes(archived_bytes)
        before = {p.name: file_sha256(p) for p in sealed.build_directory.iterdir()}
        shim = root / "native.ps1"
        shim.write_text(r'''
if($args[4]-eq'--fixture-verify'){
 $refused=$false
 try{$stream=[IO.File]::Open([string]$args[5],[IO.FileMode]::Open,[IO.FileAccess]::Write);$stream.Dispose()}catch{$refused=$true}
 if(-not$refused){throw 'standalone verification copy was not guarded'}
 exit 0
}
if($args[4]-notin@('--controller','--append')){throw 'Unexpected software native operation'}
[IO.File]::WriteAllBytes([string]$args[6],[IO.File]::ReadAllBytes([string]$args[5]));exit 0
''', encoding="utf-8")
        driver = root / "driver.ps1"
        driver.write_text(r'''
param($Repo,$Python,$Root,$Transaction,$Key,$Inventory,$Owner,$Producer,$Shim,$StoreRoot)
$ErrorActionPreference='Stop'
. (Join-Path $Repo 'src/msplatform/adapters/simion/resources/native_fast_adjust_runtime_support.ps1')
. (Join-Path $Repo 'src/msplatform/applications/resources/pa_family_source_lease.ps1')
$claimSource={param($SourceArguments) Get-NativeFastAdjustRuntimeSource @SourceArguments -RetainSourceClaim}
$releaseSource={param($Source) Close-NativeFastAdjustRuntimeSource -Source $Source}
function Get-HostResourceBudget {param($Role,$Stage);return @{}}
function Update-HostResourceStage {param($Lease,$Stage,$Budget,$RetainedMemoryBytes);return $Lease}
function Invoke-RunToolRootContext {param($RepoRoot,$Operation);Push-Location $RepoRoot;try{&$Operation}finally{Pop-Location}}
$base=@{TransactionPath=$Transaction;ExpectedCacheKey=$Key;ExpectedInventorySha256=$Inventory;ExpectedOwner=$Owner;
 StoreRoot=$StoreRoot;ProducerRunConfig=$Producer;StoreCapacitySessionPath=(Join-Path $Root 'session.json');ReceiptName='responses.json';RawName='field.pa#';
 ExpectedResponseIds=@(1);Python=$Python;RepoRoot=$Repo;SimionExe=$Shim;ResourceLease=@{fixture=$true};RunId='fixture'}
$preflight=@{};foreach($name in @('TransactionPath','ExpectedCacheKey','ExpectedInventorySha256','ExpectedOwner','StoreRoot','ProducerRunConfig','StoreCapacitySessionPath','ReceiptName','RawName','ExpectedResponseIds','Python','RepoRoot')){$preflight[$name]=$base[$name]}
$checked=Get-NativeFastAdjustRuntimeSource @preflight -FamilyPrefix 'preflight'
if($checked.cache_key-ne$Key){throw 'Installed once preflight selected the wrong source'}
if(Test-Path -LiteralPath (Join-Path $Root 'closure-imported.txt')){throw 'Installed branch used the explicit closure'}
$preflight.ExpectedInventorySha256='F'*64
$failed=$false;try{$null=Get-NativeFastAdjustRuntimeSource @preflight -FamilyPrefix 'bad-installed'}catch{$failed=$true}
if(-not$failed){throw 'Installed branch accepted wrong inventory'}
$preflight.ExpectedInventorySha256=$Inventory
$preflight.SourceClosureRoot=Join-Path $Root 'missing-closure'
$failed=$false;try{$null=Get-NativeFastAdjustRuntimeSource @preflight -FamilyPrefix 'missing'}catch{$failed=$true}
if(-not$failed){throw 'Missing explicit closure fell back to the installation'}
$preflight.SourceClosureRoot=Join-Path $Root 'closure'
$checked=Get-NativeFastAdjustRuntimeSource @preflight -FamilyPrefix 'closure'
if($checked.cache_key-ne$Key-or-not(Test-Path -LiteralPath (Join-Path $Root 'closure-imported.txt'))){throw 'Explicit closure was not selected'}
$base.SourceClosureRoot=$preflight.SourceClosureRoot
$rows=@()
foreach($label in @('valid','wrong-owner','wrong-inventory','wrong-session','wrong-root','wrong-lease','historical')){
 $args=@{}+$base
 if($label-eq'wrong-owner'){$args.ExpectedOwner='other-owner'}
 if($label-eq'wrong-inventory'){$args.ExpectedInventorySha256='F'*64}
 if($label-eq'wrong-session'){
  $session=Get-Content $base.StoreCapacitySessionPath -Raw|ConvertFrom-Json -AsHashtable
  $session.owner='other-workflow';$session|ConvertTo-Json|Set-Content (Join-Path $Root 'wrong-session.json')
  $args.StoreCapacitySessionPath=Join-Path $Root 'wrong-session.json'
 }
 if($label-eq'wrong-root'){$args.StoreRoot=Join-Path $Root 'foreign-store'}
 if($label-eq'wrong-lease'){
  $session=Get-Content $base.StoreCapacitySessionPath -Raw|ConvertFrom-Json -AsHashtable
  $session.lease_id='false-reservation';$session|ConvertTo-Json|Set-Content (Join-Path $Root 'wrong-lease.json')
  $args.StoreCapacitySessionPath=Join-Path $Root 'wrong-lease.json'
 }
 if($label-eq'historical'){$args.TransactionPath=Join-Path $StoreRoot 'work/historical-transaction.json'}
 $ops=[Collections.Generic.List[object]]::new()
 try{
  $result=New-NativeFastAdjustRuntimeFamily @args -ClaimSource $claimSource -ReleaseSource $releaseSource -FamilyPrefix $label -DestinationDirectory (Join-Path $Root $label) `
   -NativeOperationObservations $ops -GetResponseVerificationArguments {
    param($FamilyStem,$StandalonePath,$ResponseId)
    return @('--nogui','--noprompt','lua','software-fixture','--fixture-verify',$StandalonePath)
   }
  $rows+=@{label=$label;status='pass';receipt=$result.receipt;operations=@($ops.ToArray())}
 }catch{$rows+=@{label=$label;status='rejected';error=$_.Exception.Message;operations=@($ops.ToArray())}}
}
$rows|ConvertTo-Json -Depth 32|Set-Content (Join-Path $Root 'report.json')
''', encoding="utf-8")
        closure = root / 'closure' / 'src' / 'msplatform'
        shutil.copytree(REPO / 'src/msplatform', closure, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        worker = closure / 'applications/pa_family_worker.py'
        closure_marker = root / 'closure-imported.txt'
        frozen_text = worker.read_text(encoding='utf-8')
        worker.write_text(frozen_text.replace('from __future__ import annotations',
            'from __future__ import annotations\nfrom pathlib import Path as _MarkerPath\n_MarkerPath('+repr(str(closure_marker))+').write_text("selected")', 1), encoding='utf-8')
        hostile = root / 'hostile'; package = hostile / 'msplatform' / 'applications'; package.mkdir(parents=True)
        (hostile / 'msplatform' / '__init__.py').write_text('')
        (package / '__init__.py').write_text('')
        marker = root / 'hostile-imported.txt'
        (package / 'pa_family_worker.py').write_text(f"import sys; from pathlib import Path; Path({str(marker)!r}).write_text(repr(sys.argv))\n")
        environment = dict(os.environ, PYTHONPATH=str(hostile), PYTHONOPTIMIZE='2')
        process = subprocess.run(["pwsh", "-NoProfile", "-File", str(driver), str(REPO), sys.executable,
            str(root), str(sealed.transaction_directory / "transaction.json"), sealed.cache_key, sealed.inventory_sha256,
            transaction['owner'], str(producer), str(shim), str(store.root)], cwd=REPO, env=environment,
            capture_output=True, text=True, encoding="utf-8", check=False, timeout=90)
        self.assertFalse(marker.exists(), marker.read_text() if marker.exists() else '')
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        rows = json.loads((root / "report.json").read_text(encoding="utf-8-sig"))
        self.assertEqual(rows[0]["status"], "pass", (rows, process.stdout, process.stderr))
        self.assertIsNone(rows[0]["receipt"]["generation_sha256"])
        self.assertIsNone(rows[0]["receipt"]["generation_directory"])
        self.assertEqual(rows[0]["receipt"]["source_transaction"]["inventory_sha256"], sealed.inventory_sha256)
        self.assertEqual(rows[0]["receipt"]["verified_response_ids"], [1])
        self.assertEqual(len(rows[0]["operations"]), 3)
        for row in rows[1:]:
            self.assertEqual(row["status"], "rejected", row)
            self.assertEqual(row["operations"], [])
            self.assertFalse((root/row["label"]).exists())
        self.assertEqual(before, {p.name: file_sha256(p) for p in sealed.build_directory.iterdir()})
        self.assertFalse(list(store.root.rglob("cache_manifest.json")))
        self.assertEqual(archived_path.read_bytes(), archived_bytes)

    def test_optimized_python_cannot_remove_runtime_source_admission(self):
        code = ("import sys; sys.path.insert(0,sys.argv[1]); "
                "from msplatform.applications.pa_family_worker import _runtime_source; "
                "_runtime_source(['x','receipt.json','field.pa#','1','key','hash','Published','','','','missing','once',''])")
        result = subprocess.run([sys.executable, '-I', '-O', '-c', code, str(REPO/'src')],
                                cwd=REPO, timeout=30, capture_output=True, text=True, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('runtime requires an explicit existing Store', result.stderr)

    def test_private_namespaces_collisions_defaults_and_native_failure_receipts(self):
        with tempfile.TemporaryDirectory(prefix="native_family_namespace_") as directory:
            root = Path(directory)
            exporter = root / "export.lua"
            exporter.write_text("-- software fixture only", encoding="utf-8")
            recipe = {
                "schema_version": 2, "source_location": "build_scratch",
                "receipt_name": "responses.json", "exporter_path": str(exporter),
                "exports": [{"response_id": 1, "source_name": "field.pa1",
                             "standalone_name": "field.response1.pa"}],
            }
            names = ("field.pa#", "field.response1.pa", "responses.json")
            store = ArtifactStore(root/'store')
            first = pa_family_store.advance_store_pa_family_transaction(store, identity(), names, response_receipt=recipe)
            (first.build_directory/'field.pa#').write_bytes(b'fixture:field.pa#')
            (first.build_directory/'field.response1.pa').write_bytes(b'fixture:field.response1.pa')
            (first.scratch_directory/'field.pa1').write_bytes(b'fixture native response')
            sealed = pa_family_store.advance_store_pa_family_transaction(store, identity(), names, response_receipt=recipe)
            log = root/'native.log'
            log.write_text('inert reopen fixture', encoding='utf-8')
            evidence = dict(schema_version=1, role='simion_pa_family_verification', status='pass',
                cache_key=sealed.cache_key, inventory_sha256=sealed.inventory_sha256,
                solver_release='SIMION 2020', verifier_path=str(exporter), verifier_sha256=file_sha256(exporter),
                verification_output_path=str(log), verification_output_sha256=file_sha256(log))
            published = pa_family_store.advance_store_pa_family_transaction(store, identity(), names, verification_evidence=evidence)
            ArtifactStore(root/'foreign-store')
            native_source = root/'historical-native.pa1'
            native_source.write_bytes(b'fixture native response')
            historical = write_historical_family(root/'history', identity(), published.generation_directory, names,
                response_receipt=recipe, scratch_sources={'field.pa1': native_source})
            (root/'history-path.txt').write_text(str(historical.generation_directory), encoding='utf-8')
            forged = store.root/'work/forged-generation'
            import shutil
            shutil.copytree(published.generation_directory, forged)
            generation = published.generation_directory
            before = {p.name: file_sha256(p) for p in generation.iterdir() if p.is_file()}
            shim = root / "native_fixture.ps1"
            shim.write_text(r"""
if($args[4]-eq'--controller'){
 [IO.File]::WriteAllBytes([string]$args[6],[IO.File]::ReadAllBytes([string]$args[5]));exit 0
}
if($args[4]-ne'--append'){throw 'unexpected fixture command'}
if($env:NATIVE_FIXTURE_FAIL-eq'1'){exit 9}
[IO.File]::WriteAllBytes([string]$args[6],[IO.File]::ReadAllBytes([string]$args[5]));exit 0
""", encoding="utf-8")
            driver = root / "driver.ps1"
            driver.write_text(r"""
param($Repo,$Python,$Root,$Generation,$Key,$GenerationHash,$Shim,$StoreRoot)
$ErrorActionPreference='Stop'
. (Join-Path $Repo 'src/msplatform/adapters/simion/resources/native_fast_adjust_runtime_support.ps1')
. (Join-Path $Repo 'src/msplatform/applications/resources/pa_family_source_lease.ps1')
$claimSource={param($SourceArguments) Get-NativeFastAdjustRuntimeSource @SourceArguments -RetainSourceClaim}
$releaseSource={param($Source) Close-NativeFastAdjustRuntimeSource -Source $Source}
# Native execution and admission are fixture adapters here; the tests run
# under the enclosing ordinary GATE lease and launch no commercial process.
function Get-HostResourceBudget { param($Role,$Stage); return @{} }
function Update-HostResourceStage { param($Lease,$Stage,$Budget,$RetainedMemoryBytes); return $Lease }
function Invoke-RunToolRootContext { param($RepoRoot,$Operation); Push-Location $RepoRoot;try{&$Operation}finally{Pop-Location} }
$base=@{StoreRoot=$StoreRoot;GenerationDirectory=$Generation;ExpectedCacheKey=$Key;ExpectedGenerationSha256=$GenerationHash;
 ReceiptName='responses.json';RawName='field.pa#';ExpectedResponseIds=@(1);Python=$Python;RepoRoot=$Repo;
 SimionExe=$Shim;ResourceLease=@{fixture=$true};RunId='namespace-fixture'}
$report=[Collections.Generic.List[object]]::new()
foreach($label in @('foreign-store','false-store','wrong-generation','historical','unowned-generation')){
 $test=@{}+$base
 if($label-eq'foreign-store'){$test.StoreRoot=Join-Path $Root 'foreign-store'}
 if($label-eq'false-store'){$test.StoreRoot=Join-Path $Root 'false-store';New-Item -ItemType Directory $test.StoreRoot|Out-Null}
 if($label-eq'wrong-generation'){$test.ExpectedGenerationSha256='F'*64}
 if($label-eq'historical'){$test.GenerationDirectory=[IO.File]::ReadAllText((Join-Path $Root 'history-path.txt'))}
 if($label-eq'unowned-generation'){$test.GenerationDirectory=Join-Path $StoreRoot 'work/forged-generation'}
 $dest=Join-Path $Root ($label+'-destination')
 $ops=[Collections.Generic.List[object]]::new()
 try{$null=New-NativeFastAdjustRuntimeFamily @test -ClaimSource $claimSource -ReleaseSource $releaseSource -DestinationDirectory $dest -FamilyPrefix 'rejected' -NativeOperationObservations $ops;throw 'Invalid Store source accepted'}
 catch{$report.Add(@{label=$label;status='rejected';error=$_.Exception.Message;operations=@($ops.ToArray())})}
 if(Test-Path -LiteralPath $dest){throw 'Rejected source created its destination'}
}

function Run-Fixture($Label,$Destination,$Prefix,$Scoped,$Callback=$null){
 $ops=[Collections.Generic.List[object]]::new()
 try{
  $result=New-NativeFastAdjustRuntimeFamily @base -ClaimSource $claimSource -ReleaseSource $releaseSource -DestinationDirectory $Destination -FamilyPrefix $Prefix `
   -RequireEmptyFamilyNamespace:$Scoped -NativeOperationObservations $ops -InvokeNativeOperation $Callback
  $report.Add(@{label=$Label;status='pass';controller=$result.controller_path;operations=@($ops.ToArray())})
 }catch{$report.Add(@{label=$Label;status='rejected';error=$_.Exception.Message;operations=@($ops.ToArray())})}
}
$shared=Join-Path $Root 'shared';New-Item -ItemType Directory $shared|Out-Null
[IO.File]::WriteAllText((Join-Path $shared 'unrelated.txt'),'keep')
Run-Fixture 'default-nonempty' $shared 'alpha' $false
Run-Fixture 'first' $shared 'alpha' $true
Run-Fixture 'second' $shared 'beta' $true
Run-Fixture 'repeat' $shared 'alpha' $true
$index=0
foreach($name in @('alpha.pa#','alpha.pa0','alpha.response1.pa','alpha.pa-surf','alpha_source_response.pa')){
 $dest=Join-Path $Root ('collision'+$index);$index++;New-Item -ItemType Directory $dest|Out-Null
 [IO.File]::WriteAllText((Join-Path $dest $name),'keep collision')
 Run-Fixture $name $dest 'alpha' $true
}
$env:NATIVE_FIXTURE_FAIL='1'
Run-Fixture 'native-failure' (Join-Path $Root 'failed') 'gamma' $true
$env:NATIVE_FIXTURE_FAIL='0'
$knownCallback={param($ArgumentList,$OperationId)
 $claimCode="import sys; from msplatform.storage import ArtifactStore; s=ArtifactStore(sys.argv[1]); db=s._connect(); assert db.execute('SELECT COUNT(*) FROM claims').fetchone()[0]>0; db.close(); assert s.collect(1)['released_bytes']==0"
 &$Python -B -c $claimCode $StoreRoot
 if($LASTEXITCODE-ne0){throw 'Published source lost its Store claim during copying'}
 &$Shim @ArgumentList
 return @{observation=@{exit_confirmed=$true;returncode=[int]$LASTEXITCODE};
   managed_process_completion=@{ownership_confirmed=$true;worker_exit_confirmed=$true;launcher_exit_confirmed=$true;
    stdout_drained=$true;stderr_drained=$true}}
}
Run-Fixture 'callback-known' (Join-Path $Root 'known') 'known' $true $knownCallback
$exitedClaimCallback={param($ArgumentList,$OperationId)
 &$Shim @ArgumentList
 $bank.source_claim_process.StandardInput.Close()
 $bank.source_claim_process.WaitForExit()
 return @{observation=@{exit_confirmed=$true;returncode=[int]$LASTEXITCODE};
   managed_process_completion=@{ownership_confirmed=$true;worker_exit_confirmed=$true;launcher_exit_confirmed=$true;
    stdout_drained=$true;stderr_drained=$true}}
}
Run-Fixture 'source-claim-exit' (Join-Path $Root 'source-claim-exit') 'claim-exit' $true $exitedClaimCallback

$powershellCallback={param($ArgumentList,$OperationId)
 $out=Join-Path $Root 'native.stdout';$err=Join-Path $Root 'native.stderr'
 $worker=Start-Process -FilePath (Get-Process -Id $PID).Path -WindowStyle Hidden -PassThru `
  -ArgumentList (@('-NoProfile','-File',$Shim)+$ArgumentList) -RedirectStandardOutput $out -RedirectStandardError $err
 $started=$worker.StartTime.ToUniversalTime().Ticks
 $worker.WaitForExit()
 $completion=@{role='powershell_process_completion';process_id=[int]$worker.Id;process_started_at_utc_ticks=[long]$started;
  exit_confirmed=$worker.HasExited;returncode=[int]$worker.ExitCode;stdout_drained=$true;stderr_drained=$true}
 if($script:badIdentity){$completion.process_started_at_utc_ticks++}
 return @{observation=@{exit_confirmed=$worker.HasExited;returncode=[int]$worker.ExitCode;
  process_id=[int]$worker.Id;process_started_at_utc_ticks=[long]$started};managed_process_completion=$completion}
}
$script:badIdentity=$false
Run-Fixture 'powershell-known' (Join-Path $Root 'ps-known') 'ps-known' $true $powershellCallback
$script:badIdentity=$true
Run-Fixture 'powershell-wrong-identity' (Join-Path $Root 'ps-wrong') 'ps-wrong' $true $powershellCallback
# No live writer remains in this deliberately rejected fixture.
Remove-ShortPaCopy -Path (Join-Path $Root 'ps-wrong/ps-wrong.pa#')
$unknownCallback={param($ArgumentList,$OperationId)
 &$Shim @ArgumentList
 return @{observation=@{exit_confirmed=$true;returncode=[int]$LASTEXITCODE};
   managed_process_completion=@{ownership_confirmed=$false;worker_exit_confirmed=$true;launcher_exit_confirmed=$true;
    stdout_drained=$true;stderr_drained=$true}}
}
$unknown=Join-Path $Root 'unknown'
Run-Fixture 'callback-unknown' $unknown 'unknown' $true $unknownCallback
$report.Add(@{label='unknown-protection';raw_exists=(Test-Path -LiteralPath (Join-Path $unknown 'unknown.pa#'));
 source_guard_count=$global:MassSpectrometryShortPaSourceGuards.Count;
 response_created=(Test-Path -LiteralPath (Join-Path $unknown 'unknown.pa1'))})
# This fixture owns no live writer. Guard retention here is in-process only;
# it cannot claim a lock survives the PowerShell owner. Close its own copy.
Remove-ShortPaCopy -Path (Join-Path $unknown 'unknown.pa#')
$report.ToArray()|ConvertTo-Json -Depth 12|Set-Content -LiteralPath (Join-Path $Root 'report.json') -Encoding utf8
""", encoding="utf-8")
            result = subprocess.run([
                "pwsh", "-NoLogo", "-NoProfile", "-File", str(driver), str(REPO), sys.executable,
                str(root), str(generation), published.cache_key, published.generation_sha256, str(shim), str(store.root),
            ], cwd=REPO, capture_output=True, text=True, encoding="utf-8", check=False, timeout=90)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            rows = {r["label"]: r for r in json.loads((root / "report.json").read_text(encoding="utf-8-sig"))}
            for label in ("first", "second", "callback-known"):
                self.assertEqual(rows[label]["status"], "pass", rows[label])
                self.assertEqual([r["observation"] for r in rows[label]["operations"]],
                                 [{"exit_confirmed": True, "returncode": 0}] * 2)
            for label, row in rows.items():
                if label in {"first", "second", "native-failure", "callback-known", "callback-unknown", "unknown-protection",
                             "powershell-known", "powershell-wrong-identity", "source-claim-exit"}:
                    continue
                self.assertEqual(row["status"], "rejected", row)
                self.assertEqual(row["operations"], [])
            self.assertIn("directory must be empty", rows["default-nonempty"]["error"])
            self.assertEqual(rows["native-failure"]["status"], "rejected")
            self.assertEqual(rows["native-failure"]["operations"][-1]["observation"],
                             {"exit_confirmed": True, "returncode": 9})
            self.assertEqual(rows["callback-unknown"]["status"], "rejected")
            self.assertEqual(rows["powershell-known"]["status"], "pass", rows["powershell-known"])
            self.assertEqual(len(rows["powershell-known"]["operations"]), 2)
            self.assertEqual(rows["powershell-wrong-identity"]["status"], "rejected")
            self.assertEqual(len(rows["powershell-wrong-identity"]["operations"]), 1)
            self.assertEqual(rows['source-claim-exit']['status'], 'rejected')
            self.assertEqual(len(rows['source-claim-exit']['operations']), 1)
            self.assertIn('claim holder exited before copy', rows['source-claim-exit']['error'])
            self.assertEqual(len(rows["callback-unknown"]["operations"]), 1)
            self.assertEqual(rows["unknown-protection"], {"label": "unknown-protection",
                "raw_exists": True, "source_guard_count": 1, "response_created": False})
            self.assertEqual((root / "shared/unrelated.txt").read_text(), "keep")
            self.assertEqual({p.name for p in (root / "shared").iterdir()},
                             {"unrelated.txt", "alpha.pa0", "alpha.pa1", "beta.pa0", "beta.pa1"})
            self.assertEqual(before, {p.name: file_sha256(p) for p in generation.iterdir() if p.is_file()})


if __name__ == "__main__":
    unittest.main()
