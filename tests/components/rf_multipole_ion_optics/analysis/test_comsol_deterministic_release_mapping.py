from copy import deepcopy
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.io.comsol_deterministic_release_mapping import FORMAT, publish_wire, read_mapping
from msplatform.io.file_identity import file_sha256


def witness() -> dict:
    return dict(native_scope='complete_cohort', native_order=[1, 3, 2], source_ids=[1, 2, 3],
                release_group_count=2, source_birth_s=[-0.0, 1.25e-6, 0.0],
                release_files=[
                    dict(relative_path='runtime/particle_001.txt', source_rows=[1, 3], birth_s=0.0),
                    dict(relative_path='runtime/particle_002.txt', source_rows=2, birth_s=1.25e-6),
                ],
                source_weights=[None, 1, 0], source_color=[0, 3, 8],
                source_initial_position_mm=[[-0.0, 2.25, 3.125], [4, -5, 6], [7, 8, 9]],
                source_initial_velocity_m_s=[[21, 22, -23], [31, 32, 33], [41, 42, 43]])


class DeterministicComsolReleaseMappingTests(unittest.TestCase):
    def test_exact_native_group_mapping_and_null_weights_round_trip(self):
        with tempfile.TemporaryDirectory() as temporary:
            wire, typed = (Path(temporary)/name for name in ('release.native.json', 'release.parquet'))
            mapping = witness()
            wire.write_text(json.dumps(mapping), encoding='utf-8')
            publish_wire(wire, typed)
            schema = pq.ParquetFile(typed).schema_arrow
            self.assertEqual(schema.metadata[b'msplatform.table'], FORMAT.encode())
            self.assertEqual(list(schema.types), [pa.int64()]*3+[pa.float64()]*9)
            self.assertEqual([name for name in schema.names if schema.field(name).nullable], ['weight'])
            decoded = read_mapping(typed, expected_sha256=file_sha256(typed))
            mapping['release_files'][1]['source_rows'] = [2]
            self.assertEqual(decoded, mapping)
            self.assertEqual(math.copysign(1, decoded['source_birth_s'][0]), -1)
            self.assertEqual(math.copysign(1, decoded['source_initial_position_mm'][0][0]), -1)
            with self.assertRaisesRegex(ValueError, 'FileRecord differs'):
                read_mapping(typed, expected_sha256='0'*64)
            with self.assertRaises(FileExistsError):
                publish_wire(wire, typed)
            self.assertEqual(read_mapping(typed, expected_sha256=file_sha256(typed)), mapping)

    def test_bad_group_rank_path_rows_and_malformed_six_d_refused(self):
        for key, value in (('native_order', [1, 2, 3]), ('source_color', [None, 0, 0]),
                           ('source_initial_position_mm', [[1, 2], [1, 2], [1, 2]]),
                           ('release_files', [{'relative_path': '../wrong'}])):
            with self.subTest(key=key), tempfile.TemporaryDirectory() as temporary:
                wire, typed = (Path(temporary)/name for name in ('release.native.json', 'release.parquet'))
                wire.write_text(json.dumps({**deepcopy(witness()), key: value}), encoding='utf-8')
                with self.assertRaises(ValueError):
                    publish_wire(wire, typed)
                self.assertFalse(typed.exists())

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell required for stopped owner/GUI projection")
    def test_interface_uses_verified_mapping_for_private_gui_and_refuses_unknown_writer(self):
        repo = Path(__file__).resolve().parents[4]
        code = r"""
param($Repo,$Python,$Root)
$ErrorActionPreference='Stop'
$repoRoot=$Repo
. (Join-Path $Repo 'src/msplatform/execution/resources/run_artifact_support.ps1')
. (Join-Path $Repo 'src/msplatform/execution/resources/rf_store_worker.ps1')
. (Join-Path $Repo 'src/msplatform/execution/resources/frozen_python_package.ps1')
$entry=Join-Path $Repo 'src/msplatform/applications/resources/rf_interface_comsol_stage.ps1'
$ast=[Management.Automation.Language.Parser]::ParseFile($entry,[ref]$null,[ref]$null)
$relative=$ast.Find({param($n)$n-is[Management.Automation.Language.AssignmentStatementAst]-and$n.Left.Extent.Text-ceq'$frozenPythonRelativePaths'},$true)
Invoke-Expression $relative.Extent.Text
$frozenPythonPackage=New-FrozenPythonPackage -Python $Python -SourceRoot $Repo -CodeRoot (Join-Path $Root 'frozen') -RelativePaths $frozenPythonRelativePaths
foreach($name in @('Read-InterfaceStoppedNativeReceipt','Open-InterfaceRawSourceEvidence','Confirm-InterfaceGuiProjectionStopped')){
    $fn=$ast.Find({param($n)$n-is[Management.Automation.Language.FunctionDefinitionAst]-and$n.Name-ceq$name},$true)
    Invoke-Expression $fn.Extent.Text
}
$run=Join-Path $Root 'run'
$private=Join-Path $Root 'private'
$mapping=Join-Path $run 'results/release_source_mapping.parquet'
$gui=Join-Path $private 'gui-release-mapping.json'
$observations=Join-Path $run 'receipt.json'
$receipt=@{role='comsol_launcher_completion';run_id='case';host_release=@{inherited=$false;error=$null;token='inert-test';result=@{status='released';token='inert-test'}};
    operations=@(@{operation_id='synthetic';observation=@{exit_confirmed=$false;returncode=7;process_id=1234;process_started_at_utc_ticks=1699}})}
Write-RunJson -Path $observations -Value $receipt
$caught=$null;try{$null=Read-InterfaceStoppedNativeReceipt -Path $observations -ExpectedRunId case -AllowFailed}catch{$caught=$_}
if($null-eq$caught-or(Test-Path $gui)){throw 'Unconfirmed exit unexpectedly admitted'}
$receipt.operations[0].observation.exit_confirmed=$true
Write-RunJson -Path $observations -Value $receipt
$null=Read-InterfaceStoppedNativeReceipt -Path $observations -ExpectedRunId case -AllowFailed
$caught=$null;try{$null=Read-InterfaceStoppedNativeReceipt -Path $observations -ExpectedRunId case}catch{$caught=$_}
if($null-eq$caught){throw 'Stopped failure unexpectedly admitted as success'}
$receipt.operations[0].observation.returncode=0
Write-RunJson -Path $observations -Value $receipt
$null=Read-InterfaceStoppedNativeReceipt -Path $observations -ExpectedRunId case
$evidence=Open-InterfaceRawSourceEvidence -ArtifactRunDir $run -ExpectedParticles 3 -MappingPath $mapping -GuiMapping $gui
try{
    if(($evidence.source_ids -join ',')-cne'1,2,3'-or$evidence.mapping.path-cne$mapping){throw 'Typed source evidence identity differs'}
    $decoded=Get-Content -LiteralPath $gui -Raw -Encoding UTF8|ConvertFrom-Json
    if(($decoded.native_order -join ',')-cne'1,3,2'-or$decoded.release_files[1].relative_path-cne'runtime/particle_002.txt'){
        throw 'Private GUI reconstruction lost actual release permutation/files'
    }
    $unknown=@{writer_unknown=$false}
    $unknownReceipt=Join-Path $run 'unknown-receipt.json'
    $receipt.operations[0].observation.exit_confirmed=$false
    Write-RunJson -Path $unknownReceipt -Value $receipt
    $caught=$null;try{Confirm-InterfaceGuiProjectionStopped -Evidence $evidence -State $unknown -Path $unknownReceipt -RunId case}catch{$caught=$_}
    if($null-eq$caught-or-not$unknown.writer_unknown-or-not$evidence.gui_writer_unknown-or-not$evidence.gui_stream.CanRead){
        throw 'Unknown GUI stop cannot release the projection guard'
    }
    # .NET sharing locks are enforced on Windows; portable test still verifies
    # the real stream, expected digest and unconfirmed writer classification.
    if($IsWindows){
        $contender=$null
        try{$contender=[IO.File]::Open($gui,[IO.FileMode]::Open,[IO.FileAccess]::Write,[IO.FileShare]::ReadWrite)}
        catch [System.IO.IOException]{}
        finally{if($null-ne$contender){$contender.Dispose();throw 'GUI projection allowed concurrent overwrite'}}
    }
    $confirmed=@{writer_unknown=$false}
    Confirm-InterfaceGuiProjectionStopped -Evidence $evidence -State $confirmed -Path $observations -RunId case
    if($confirmed.writer_unknown){throw 'Confirmed GUI stop was not accepted'}
}finally{$evidence.gui_stream.Dispose();$evidence.mapping_stream.Dispose();$evidence.stream.Dispose()}
[IO.File]::WriteAllText($gui,'tampered GUI mapping')
$caught=$null;try{Confirm-InterfaceGuiProjectionStopped -Evidence $evidence -State $confirmed -Path $observations -RunId case}catch{$caught=$_}
if($null-eq$caught-or$caught.Exception.Message-notlike'*input identity differs*'){throw 'Changed GUI projection remained accepted'}
"""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            results = root/'run'/'results'
            results.mkdir(parents=True)
            private = root/'private'
            private.mkdir()
            wire, mapping = private/'release.native.json', results/'release_source_mapping.parquet'
            wire.write_text(json.dumps(witness()), encoding='utf-8')
            publish_wire(wire, mapping)
            before = mapping.read_bytes()
            raw = results/'solver_raw_metadata.json'
            raw.write_text(json.dumps(dict(role='rf_quadrupole_comsol_raw_solver_metadata',
                                           release_mapping_format=FORMAT)), encoding='utf-8')
            script = root/'gui.ps1'
            script.write_text(code, encoding='utf-8')
            execution = subprocess.run(['pwsh','-NoProfile','-File',str(script),str(repo),sys.executable,str(root)],
                                       cwd=repo,capture_output=True,text=True,timeout=30)
            self.assertEqual(execution.returncode, 0, execution.stdout+execution.stderr)
            self.assertEqual(mapping.read_bytes(), before)
            self.assertEqual({p.name for p in results.iterdir()}, {raw.name, mapping.name})

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell required for native Job closeout contract")
    def test_mass_stopped_nonzero_closes_partial_mapping_but_unknown_never_publishes(self):
        repo = Path(__file__).resolve().parents[4]
        code = r"""
param($Repo,$python,$Root)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$packageRoot=Join-Path $Repo 'src/msplatform'
$repoRoot=$Repo
$projectRoot=Join-Path $packageRoot 'components/rf_multipole'
. (Join-Path $packageRoot 'execution/resources/run_artifact_support.ps1')
. (Join-Path $packageRoot 'execution/resources/rf_store_worker.ps1')
$entry=Join-Path $packageRoot 'applications/resources/rf_mass_filter_comsol_stage.ps1'
$ast=[Management.Automation.Language.Parser]::ParseFile($entry,[ref]$null,[ref]$null)
$fn=$ast.Find({param($n)$n-is[Management.Automation.Language.FunctionDefinitionAst]-and$n.Name-ceq'Get-MassFilterComsolWriterCompletion'},$true)
Invoke-Expression $fn.Extent.Text
$outer=$ast.EndBlock.Statements[-1]
$catchBody=[ScriptBlock]::Create($outer.CatchClauses[0].Body.Extent.Text.Trim('{','}'))
# Only the already-frozen package process invocation is replaced in this fixture.
# The receipt/Job validator, actual failure catch, and typed CLI are production.
function Invoke-IsolatedFrozenPythonModule {
    param($Python,$Package,$Module,$Arguments,$DistributionNames,$RequiredModuleNames,$ForbiddenRoots)
    & $Python -B -m $Module @Arguments
    if($LASTEXITCODE-ne0){throw 'actual typed converter failed'}
}
$frozenAnalysisPackage=@{}
foreach($kind in @('stopped_nonzero','unknown')){
    $RunId=$kind;$nativeAttempted=$true
    $run=Join-Path $Root $kind;$resultDir=Join-Path $run 'results';$logDir=Join-Path $run 'logs'
    $nativeScratch=Join-Path $Root ('native_'+$kind)
    New-Item -ItemType Directory -Path $resultDir,$logDir,$nativeScratch|Out-Null
    $launcherCompletion=Join-Path $logDir 'comsol_launcher_completion.json'
    $paths=@{ack=(Join-Path $nativeScratch 'ack.json');worker=(Join-Path $nativeScratch 'worker.json');nonce=('a'*32)}
    $env:MASS_SPECTROMETRY_NATIVE_JOB_CONTROL=$paths|ConvertTo-Json -Compress
    Write-RunJson -Path $paths.ack -Value @{nonce=$paths.nonce;binding_id='lease-1'}
    Write-RunJson -Path $paths.worker -Value @{nonce=$paths.nonce;binding_id='lease-1';registration='registered';process_id=1234;job_started_at_utc_ticks=638000001234567890}
    $job=@{kind='windows_job_v1';schema_version=1;nonce=$paths.nonce;binding_id='lease-1';state='resumed_drained';
        active_processes=[int]($kind-ceq'unknown');process_id=1234;started_at_utc_ticks=638000001234567890;root_exit_code=7}
    $receipt=@{role='comsol_launcher_completion';run_id=$kind;job=$job;
        host_release=@{inherited=$false;error=$null;token='inert-job-host';result=@{status='released';token='inert-job-host'}};
        operations=@(@{operation_id='synthetic';observation=@{exit_confirmed=$true;returncode=7;process_id=1235;process_started_at_utc_ticks=638000001234567899}})}
    Write-RunJson -Path $launcherCompletion -Value $receipt
    $cases=@(@{release_source_mapping=(Join-Path $resultDir 'release_source_mapping.parquet')},
             @{release_source_mapping=(Join-Path $resultDir 'not_started.parquet')})
    $wire=Join-Path $nativeScratch 'release_mapping_wire_0001.json'
    Copy-Item -LiteralPath (Join-Path $Root 'fixture.json') -Destination $wire
    $storeRequest=@{run_id=$kind;result_path=(Join-Path $run 'result.json');package=@{run_dir=$run;artifact_run_dir=$run;result_dir=$resultDir}}
    $caught=$null
    try{try{throw 'actual primary nonzero'}catch{& $catchBody}}catch{$caught=$_}
    if($caught.Exception.Message-cne'actual primary nonzero'){throw 'Primary failure was not preserved'}
    $closed=Join-Path $resultDir 'store_worker_completion.json'
    if($kind-ceq'unknown'){
        if((Test-Path $closed)-or(Test-Path $cases[0].release_source_mapping)-or-not(Test-Path $wire)){
            throw 'Live writer was published or lost its private wire'
        }
    }else{
        $document=Get-Content -LiteralPath $closed -Raw|ConvertFrom-Json
        if($document.status-cne'failed'-or$document.writer_completion.operations[0].observation.returncode-ne7-or
           $cases[0].release_source_mapping-notin$document.required_output_paths-or(Test-Path $cases[1].release_source_mapping)){
            throw 'Stopped failure did not preserve the exact partial evidence'
        }
        $caught=$null;try{$null=Get-MassFilterComsolWriterCompletion -ForPublication}catch{$caught=$_}
        if($null-eq$caught){throw 'Known nonzero operation accepted as normal success'}
        $receipt.operations[0].observation.returncode=0;$receipt.job.root_exit_code=0
        Write-RunJson -Path $launcherCompletion -Value $receipt
        $normal=Get-MassFilterComsolWriterCompletion -ForPublication
        if($normal.operations[0].observation.returncode-ne0){throw 'Verified zero native exit was not admitted'}
    }
}
"""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root/'fixture.json').write_text(json.dumps(witness()), encoding='utf-8')
            script = root/'mass.ps1'
            script.write_text(code, encoding='utf-8')
            execution = subprocess.run(['pwsh','-NoProfile','-File',str(script),str(repo),sys.executable,str(root)],
                                       cwd=repo,capture_output=True,text=True,timeout=30)
            self.assertEqual(execution.returncode, 0, execution.stdout+execution.stderr)
            typed = root/'stopped_nonzero/results/release_source_mapping.parquet'
            self.assertEqual(read_mapping(typed, expected_sha256=file_sha256(typed))['native_order'], [1, 3, 2])
