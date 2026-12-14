"""Execute real entrypoint cleanup around mocked leases, without any solver."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


PROJECT = Path(__file__).resolve().parents[4] / "src/msplatform/components/single_reflection_oa_tof"


def _entry_relative(relative: str) -> str:
    if relative == "verify_project.ps1":
        return "tools/repository/oatof_verify.ps1"
    if relative.startswith("workflows/"):
        return "src/msplatform/workflows/resources/" + relative.rsplit("/", 1)[-1]
    if relative.startswith("simion/workbench/"):
        return "src/msplatform/adapters/simion/resources/" + relative.rsplit("/", 1)[-1]
    if relative.startswith("tests/"):
        return "tests/components/single_reflection_oa_tof_mass_analyzer/" + relative[len("tests/"):]
    return relative


LEASE_STUB = """
function Enter-HostExecutionLease {
  param($Role, $RunId, $Stage, $StatePath)
  Write-Host "TEST_LEASE_ENTER=$Role"
  Write-Host "TEST_LEASE_STAGE=$Stage"
  $inherited = $env:OA_TEST_PARENT_HEAVY -eq '1'
  Write-Host "TEST_LEASE_INHERITED=$inherited"
  return [pscustomobject]@{role=$Role;inherited=$inherited}
}
function Exit-HostExecutionLease {
  param($Lease)
  Write-Host "TEST_LEASE_EXIT=$($Lease.role)"
  # Exercise Windows reader-thread decoding with a non-UTF8 error-stream byte.
  [Console]::OpenStandardError().WriteByte(0xA1)
}
"""


@unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "PowerShell 7 required")
class HostResourceEntrypointTests(unittest.TestCase):
    def run_failure(self, relative: str, arguments: list[str], *, nested: bool = False,
                    expect_lease_release: bool = True, lease_stub: str = LEASE_STUB) -> str:
        with tempfile.TemporaryDirectory(prefix="oa_resource_entry_test_") as directory:
            root = Path(directory)
            installed = _entry_relative(relative)
            target = root / installed
            target.parent.mkdir(parents=True)
            target.write_bytes((PROJECT.parents[3] / installed).read_bytes())
            support = root / "common"
            (support / "contracts").mkdir(parents=True)
            # Keep the actual preflight/release owner, but select an explicit
            # inert theory failure irrespective of packages in site-packages.
            package = root / "src/msplatform"
            theory = package / "components/orthogonal_accelerator/accelerator_time_focus.py"
            theory.parent.mkdir(parents=True)
            (package / "__init__.py").touch()
            theory.write_text(
                "import sys\nfrom pathlib import Path\n"
                "if sys.argv[1:] == ['--self-test']:\n    print('OA_FIXTURE_SELFTEST=PASS')\n"
                "elif len(sys.argv) == 2 and Path(sys.argv[1]).name == 'accelerator_grid_aligned_strict_focus.json':\n"
                "    sys.exit('OA_FIXTURE_THEORY_FAILURE')\n"
                "else:\n    sys.exit('Unexpected OA fixture invocation')\n",
                encoding="utf-8",
            )
            paths = package / "execution/resources"
            paths.mkdir(parents=True, exist_ok=True)
            (paths / "host_execution_lease.ps1").write_text(lease_stub, encoding="utf-8")
            (paths / "workspace_paths.ps1").write_text(r'''
function Resolve-WorkspacePaths {param($SourceRoot,$ArtifactRoot,$ExecutionRoot,$HostResourceStatePath,$FrozenContext,$Python)
 return @{source_root=$SourceRoot;artifact_root=$(if($ArtifactRoot){$ArtifactRoot}else{$env:MASS_SPECTROMETRY_ARTIFACT_ROOT});
 execution_root=$([IO.Path]::GetFullPath($(if($ExecutionRoot){$ExecutionRoot}else{$env:MASS_SPECTROMETRY_EXECUTION_ROOT})));
 host_resource_state_path=$(if($HostResourceStatePath){$HostResourceStatePath}else{$env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH})}
}
function Resolve-RunArtifactRoot {param($ArtifactRoot,$OwnerKind,$OwnerId,$Python)
 return (Join-Path $ArtifactRoot "$(if($OwnerKind-eq'assembly'){'assemblies'}else{'components'})/$OwnerId")
}
function Resolve-PlatformArtifactPath {param($ArtifactRoot,$RelativePath,$Python)
 return (Join-Path $ArtifactRoot (@('platform')+@($RelativePath)-join'/'))
}
''', encoding="utf-8")
            (paths / "run_artifact_support.ps1").write_text(r'''
. (Join-Path $PSScriptRoot 'host_execution_lease.ps1')
$public=[Management.Automation.Language.Parser]::ParseFile($env:OA_TEST_PUBLIC_SUPPORT,[ref]$null,[ref]$null)
foreach($name in @('Save-RunEnvironment','Restore-RunEnvironment')){
 $functions=@($public.FindAll({param($n)$n-is[Management.Automation.Language.FunctionDefinitionAst]-and$n.Name-ceq$name},$true))
 if($functions.Count-ne1){throw 'Public environment boundary is not unique'}
 Invoke-Expression $functions[0].Extent.Text
}
''', encoding="utf-8", newline="\n")
            native_marker = root / "native-invoked.txt"
            native_stub = root / "inert-native.cmd"
            native_stub.write_text(f'@echo invoked > "{native_marker}"\r\n', encoding="utf-8")
            environment = dict(os.environ, OA_TEST_PARENT_HEAVY="1" if nested else "0",
                SIMION_EXE=str(native_stub), COMSOL_EXE=str(native_stub),
                SIMULATION_PYTHON_EXE=sys.executable,
                OA_TEST_PUBLIC_SUPPORT=str(PROJECT.parents[3]/"src/msplatform/execution/resources/run_artifact_support.ps1"),
                MASS_SPECTROMETRY_ARTIFACT_ROOT=str(root/"artifacts"),
                MASS_SPECTROMETRY_EXECUTION_ROOT=str(root/"execution"),
                MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH=str(root/"host.sqlite3"),
                OA_TEST_ACTUAL_LEASE=str(PROJECT.parents[3]/"src/msplatform/execution/resources/host_execution_lease.ps1"))
            result = subprocess.run(
                ["pwsh", "-NoProfile", "-NonInteractive", "-File", str(target), *arguments],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, check=False, env=environment, cwd=root,
            )
            self.assertIsInstance(result.stdout, str)
            self.assertIsInstance(result.stderr, str)
            self.assertFalse(native_marker.exists(), "preflight invoked a native executable")
            if expect_lease_release:
                self.assertIn("\ufffd", result.stderr)
            else:
                self.assertFalse((root / "artifacts").exists(), "retired entry must not create an owner run")
            output = result.stdout + result.stderr
            self.assertNotEqual(result.returncode, 0, output)
            return output

    def test_gate_selects_role_before_work_and_releases_on_failure(self) -> None:
        output = self.run_failure("verify_project.ps1", ["-PreflightOnly"])
        self.assertEqual(output.count("TEST_LEASE_ENTER=GATE"), 1, output)
        self.assertEqual(output.count("TEST_LEASE_EXIT=GATE"), 1, output)
        self.assertIn("TEST_LEASE_STAGE=prepare", output)

    def test_deep_lua_transport_uses_frozen_root_and_preserves_unknown_writer(self) -> None:
        script = r"""
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
. (Join-Path $env:OA_TEST_REPO 'src/msplatform/execution/resources/run_artifact_support.ps1')
$ast=[Management.Automation.Language.Parser]::ParseFile($env:OA_TEST_BUILDER,[ref]$null,[ref]$null)
$f=$ast.Find({param($n)$n-is[Management.Automation.Language.FunctionDefinitionAst]-and$n.Name-eq'Invoke-SimionLua'},$true)
. ([scriptblock]::Create($f.Extent.Text))
$cleanup=$ast.Find({param($n)$n-is[Management.Automation.Language.IfStatementAst]-and$n.Extent.Text.StartsWith('if($null-ne$script:codeExecutionAlias-and$script:allOperationsStopped)')},$true)
if($null-eq$cleanup){throw 'Actual builder cleanup missing'}
function Invoke-OwnedSimionArguments {
 param($ArgumentList,$OperationId)
 $script:observedLua=[string]$ArgumentList[3]
 if($script:observedLua.Length-ge260){throw 'Native Lua argv still exceeds MAX_PATH'}
 if((Get-Content -LiteralPath $script:observedLua -Raw)-cne'frozen Lua fixture'){throw 'Wrong source transport'}
 if($script:mode-ne'success'){
  $e=[Exception]::new('NATIVE_PRIMARY_SENTINEL')
  $e.Data['native_operation_observation']=@{observation=@{exit_confirmed=($script:mode-ne'unknown');returncode=$(if($script:mode-eq'unknown'){$null}else{7})};managed_process_completion=@{}}
  throw $e
 }
 return @{observation=@{exit_confirmed=$true;returncode=0};managed_process_completion=@{}}
}
$expectedRunRoot=Join-Path $env:TEMP 'managed-run'
[IO.Directory]::CreateDirectory($expectedRunRoot)|Out-Null
$repoRoot=Join-Path $expectedRunRoot 'inputs/code'
while($repoRoot.Length-lt285){$repoRoot=Join-Path $repoRoot 'frozen_segment'}
[IO.Directory]::CreateDirectory($repoRoot)|Out-Null
$lua=Join-Path $repoRoot 'fixture.lua';[IO.File]::WriteAllText($lua,'frozen Lua fixture')
$execution=Join-Path $env:TEMP 'frozen-execution'
Write-RunJson -Path (Join-Path $expectedRunRoot 'run_config.json') -Value @{paths=@{execution_root=$execution}}
$env:MASS_SPECTROMETRY_EXECUTION_ROOT=Join-Path $env:TEMP 'drifted-default'
$removeAlias=${function:Remove-RunExecutionAlias}
foreach($mode in @('success','failed','unknown','cleanup_failure')){
 $script:mode=$mode;$script:codeExecutionAlias=$null;$script:nativeSequence=0
 $nativeOperations=[Collections.Generic.List[object]]::new();$caught=$null
 try{Invoke-SimionLua $lua @()}catch{$caught=$_}
 if(($mode-eq'success')-ne($null-eq$caught)){throw 'Wrong native failure propagation'}
 if($null-ne$caught-and$caught.Exception.Message-cne'NATIVE_PRIMARY_SENTINEL'){throw $caught}
 $alias=$script:codeExecutionAlias.execution_alias
 if((Split-Path -Parent $alias)-ine$execution){throw 'Frozen execution root was not used'}
 $script:allOperationsStopped=$mode-ne'unknown';$buildFailure=$caught
 if($mode-eq'cleanup_failure'){function Remove-RunExecutionAlias {param($ExecutionAlias,$TargetDirectory);throw 'CLEANUP_SECONDARY_SENTINEL'}}
 . ([scriptblock]::Create($cleanup.Extent.Text))
 if($null-ne$buildFailure-and$buildFailure.Exception.Message-cne'NATIVE_PRIMARY_SENTINEL'){throw 'Cleanup masked native primary'}
 if($mode-eq'cleanup_failure'){
  if(-not(Test-Path -LiteralPath $alias)){throw 'Failed cleanup alias unexpectedly vanished'}
  Set-Item Function:Remove-RunExecutionAlias $removeAlias
  Remove-RunExecutionAlias -ExecutionAlias $alias -TargetDirectory $repoRoot
 }
 if((Test-Path -LiteralPath $alias)-ne($mode-eq'unknown')){throw 'Known/unknown alias cleanup differs'}
 if($mode-eq'unknown'){
  # No real writer was started by this inert fixture. Keep the production
  # unknown protection assertion above, then remove only this fixture junction.
  Remove-RunExecutionAlias -ExecutionAlias $alias -TargetDirectory $repoRoot
 }
}
$script:codeExecutionAlias=$null
$outside=Join-Path (Split-Path -Parent $repoRoot) 'outside.lua';[IO.File]::WriteAllText($outside,'external')
$rejected=$false
try{Invoke-SimionLua $outside @()}catch{if($_.Exception.Message-notlike'*outside its frozen*'){throw};$rejected=$true}
if(-not$rejected-or$null-ne$script:codeExecutionAlias){throw 'External code was transported'}
'DEEP_LUA_TRANSPORT=PASS'
"""
        with tempfile.TemporaryDirectory(prefix="oa-lua-path-") as directory:
            environment = dict(os.environ, TEMP=directory, OA_TEST_REPO=str(PROJECT.parents[3]),
                               OA_TEST_BUILDER=str(PROJECT.parents[1] / "applications/resources" / "build_oatof_simion_runtime.ps1"))
            environment.pop("MASS_SPECTROMETRY_HOST_CONTEXT_JSON", None)
            result = subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-Command", script],
                                    cwd=PROJECT, env=environment, capture_output=True, encoding="utf-8", errors="replace", timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("DEEP_LUA_TRANSPORT=PASS", result.stdout)

    def test_refining_lua_builders_switch_stage_and_propagate_failure(self) -> None:
        script = r"""
$ErrorActionPreference='Stop'
$tokens=$null;$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($env:OA_TEST_BUILDER,[ref]$tokens,[ref]$errors)
if($errors.Count){throw 'Builder parse failed'}
$function=$ast.Find({param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $env:OA_TEST_FUNCTION},$true)
. ([scriptblock]::Create($function.Extent.Text))
function Get-HostResourceBudget { param($Role,$Stage) return @{} }
function Update-HostResourceStage {
  param($Lease,$Stage,$Budget,$RetainedMemoryBytes)
  if($Lease.token -ne 'same-token'){throw 'Token changed'}
  $Lease.stage=$Stage
  $script:events.Add($Stage)
  return $Lease
}
function Invoke-NativeFixture {
  if($hostExecutionLease.stage -ne 'pa_refine'){throw 'Native refine lacked heavy stage'}
  $script:events.Add('native')
  $global:LASTEXITCODE=if($script:fail){7}else{0}
}
function Invoke-OwnedSimionArguments {
 param($ArgumentList,$OperationId)
 Invoke-NativeFixture
 if($script:fail){throw 'Native component operation failed: fixture'}
 return @{observation=@{exit_confirmed=$true;returncode=0};managed_process_completion=@{fixture=$true}}
}
$SimionExe='Invoke-NativeFixture';$outputFull=$env:TEMP
$script:nativeSequence=0;$nativeOperations=[Collections.Generic.List[object]]::new()
$stageWallSeconds=@{}
foreach($fail in @($false,$true)) {
  $script:fail=$fail;$script:events=[Collections.Generic.List[string]]::new()
  $hostExecutionLease=[pscustomobject]@{token='same-token';stage='prepare'}
  $caught=$false
  try {
    if($env:OA_TEST_FUNCTION -eq 'Invoke-Builder') { Invoke-Builder 'fixture.lua' @() 'fixture' }
    else { Invoke-SimionLua 'fixture.lua' @() -Refines }
  } catch { if($_.Exception.Message -notlike 'SIMION *failed*'-and$_.Exception.Message-notlike'Native component operation failed:*'){throw};$caught=$true }
  if($caught -ne $fail){throw 'Native failure was swallowed'}
  $expected=if($fail){'pa_refine,native'}else{'pa_refine,native,prepare'}
  if(($script:events -join ',') -ne $expected){throw "Wrong stage order: $script:events"}
}
'BUILDER_STAGES=PASS'
"""
        for name, function in (("build_oatof_simion_runtime.ps1", "Invoke-SimionLua"),):
            with self.subTest(builder=name), tempfile.TemporaryDirectory() as directory:
                environment = dict(os.environ, OA_TEST_BUILDER=str(PROJECT.parents[1] / "applications/resources" / name),
                                   OA_TEST_FUNCTION=function, TEMP=directory)
                result = subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-Command", script],
                                        cwd=PROJECT, env=environment, capture_output=True, text=True,
                                        encoding="utf-8", errors="replace", timeout=30, check=False)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("BUILDER_STAGES=PASS", result.stdout)

    def test_mixed_solver_handoff_never_releases_an_inherited_grant(self) -> None:
        # Execute the real entrypoint and public release functions with inert
        # scheduler transactions. No solver or nested production work is run.
        lease_stub = r"""
$ast=[Management.Automation.Language.Parser]::ParseFile($env:OA_TEST_ACTUAL_LEASE,[ref]$null,[ref]$null)
foreach($name in @('Exit-HostResourceStage','Exit-HostExecutionLease')){
 $fn=@($ast.FindAll({param($n)$n-is[Management.Automation.Language.FunctionDefinitionAst]-and$n.Name-ceq$name},$true))
 if($fn.Count-ne1){throw 'Missing unique public lease function'}
 Invoke-Expression $fn[0].Extent.Text
}
function Enter-HostExecutionLease {
 param($Role,$Stage)
 $nested=$env:OA_TEST_PARENT_HEAVY-eq'1'
 Write-Host "TEST_ENTER inherited=$nested"
 return [pscustomobject]@{inherited=$nested;role=$Role;stage=$Stage;token='inert';state_path='inert';
 completed_work_processes=@();environment_set=$false}
}
function Invoke-HostResourceTransaction {
 param($StatePath,$Request)
 if($Request.operation-ne'release'-or$Request.token-cne'inert'-or$StatePath-cne'inert'){
  throw 'Unexpected native or scheduler operation or lease identity'
 }
 Write-Host 'TEST_RELEASE'
 return @{status='released'}
}
"""
        rejected = self.run_failure("verify_project.ps1", ["-SelectedTestModules", "tests.foreign.invalid"],
                                    expect_lease_release=False, lease_stub=lease_stub)
        self.assertIn("OA-TOF test partition contains duplicate, foreign or missing modules.", rejected)
        self.assertNotIn("TEST_ENTER inherited=", rejected)
        self.assertNotIn("TEST_RELEASE", rejected)
        for nested in (False, True):
            with self.subTest(inherited=nested):
                output = self.run_failure("verify_project.ps1", ["-PreflightOnly"],
                                          nested=nested, expect_lease_release=False, lease_stub=lease_stub)
                self.assertEqual(output.count("TEST_ENTER inherited="), 1, output)
                self.assertIn(f"TEST_ENTER inherited={nested}", output)
                self.assertIn("OA_FIXTURE_SELFTEST=PASS", output)
                self.assertIn("OA_FIXTURE_THEORY_FAILURE", output)
                self.assertIn("Accelerator theory contract gate failed.", output)
                self.assertEqual(output.count("TEST_RELEASE"), 0 if nested else 1, output)
                self.assertNotIn("Unexpected native or scheduler operation", output)

    def test_direct_flights_have_stage_boundaries_and_builder_marks_real_refine(self) -> None:
        builder = (PROJECT.parents[1] / "applications/resources" / "build_oatof_simion_runtime.ps1").read_text(encoding="utf-8")
        for name in ("build_two_zone_pa.lua", "build_reflectron_variant.lua",
                     "build_flight_tube_variant.lua", "build_detector_variant.lua"):
            line = next(line for line in builder.splitlines() if "Invoke-SimionLua -Refines" in line and name in line)
            self.assertIn("-Refines", line)
        iob_line = next(line for line in builder.splitlines() if "Invoke-SimionLua" in line and "build_oatof_iob.lua" in line)
        self.assertNotIn("-Refines", iob_line)
        self.assertFalse((PROJECT.parents[1] / "adapters/simion/resources/run_n100_transport.ps1").exists())
        flight = (PROJECT.parents[1] / "applications/resources/run_oa_flight.ps1").read_text(encoding="utf-8")
        self.assertLess(flight.index("Enter-HostExecutionLease -Role SIMION -Stage flight"),
                        flight.index("Invoke-RepositoryManagedPythonProcess"))

    def test_frozen_scheduler_closure_uses_bound_python_and_shared_inheritance(self) -> None:
        from msplatform.execution.oa_source_closure import (
            freeze_oa_source_closure, verify_oa_source_closure,
        )
        with tempfile.TemporaryDirectory(prefix="oa_frozen_resource_test_") as directory:
            root = Path(directory)
            code = root / "code"
            closure = freeze_oa_source_closure(code, root / "artifacts", Path(sys.executable), science_root=Path(__file__).resolve().parents[4])
            verify_oa_source_closure(closure)
            self.assertTrue((code / "src/msplatform/execution/host_resource_scheduler.py").is_file())
            self.assertTrue((code / "src/msplatform/execution/resources/host_resource_policy.json").is_file())
            self.assertTrue((code / "src/msplatform/execution/resources/resource_process_support.ps1").is_file())
            script = """
$ErrorActionPreference='Stop'
. ./src/msplatform/execution/resources/host_execution_lease.ps1 -HostContext @{workspace=(Get-Location).Path;python_executable=$env:FROZEN_TEST_PYTHON;host_state_path=$env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH;policy_path=(Resolve-Path './src/msplatform/execution/resources/host_resource_policy.json').Path}
. ./src/msplatform/execution/resources/resource_process_support.ps1
$observationSource=(Get-Command New-RepositoryProcessObservation).ScriptBlock.File
if($observationSource -ne [IO.Path]::GetFullPath('./src/msplatform/execution/resources/resource_process_support.ps1')){
  throw 'Process observation did not load from the frozen closure'
}
$observation=New-RepositoryProcessObservation
if($null -ne $observation.usage -or $observation.usage_path -or $observation.run_dir){
  throw 'Unbudgeted frozen observation unexpectedly requires usage output'
}
function Get-CimInstance {
  param($ClassName, $ErrorAction)
  switch($ClassName) {
    Win32_OperatingSystem { [pscustomobject]@{TotalVisibleMemorySize=32MB;FreePhysicalMemory=24MB} }
    Win32_Processor { [pscustomobject]@{LoadPercentage=0} }
    Win32_PerfFormattedData_PerfDisk_PhysicalDisk {
      $volume=[IO.Path]::GetPathRoot($PWD.Path).TrimEnd([IO.Path]::DirectorySeparatorChar)
      [pscustomobject]@{Name=('0 ' + $volume);CurrentDiskQueueLength=0}
    }
    Win32_Process { [pscustomobject]@{ProcessId=$PID;ParentProcessId=0;CreationDate=[datetime]'2026-01-01';WorkingSetSize=32MB;PrivatePageCount=32MB;ExecutablePath='fixture.exe'} }
  }
}
$lease=Enter-HostExecutionLease -Role SIMION -Stage flight
try {
  $child=Enter-HostExecutionLease -Role SIMION -Stage flight
  if(-not $child.inherited -or $child.token -ne $lease.token){throw 'Nested grant duplicated'}
  Exit-HostExecutionLease -Lease $child
  $flight='./src/msplatform/applications/resources/run_oa_flight.ps1'
  if(-not(Test-Path -LiteralPath $flight)){throw 'Frozen guarded flight action missing'}
  if(Test-Path -LiteralPath './src/msplatform/adapters/simion/resources/run_n100_transport.ps1'){
    throw 'Retired N100 wrapper unexpectedly frozen'
  }
  Assert-HostResourceHeavyStage
} finally { Exit-HostExecutionLease -Lease $lease }
if(@((Get-HostResourceStatus).records).Count){throw 'Frozen grant leaked'}
Write-Output 'FROZEN_HOST_ENTRY=PASS'
"""
            environment = dict(os.environ, MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH=str(root / "state.sqlite3"),
                               SIMULATION_PYTHON_EXE="intentionally-absent-runtime",
                               FROZEN_TEST_PYTHON=str(Path(sys.executable).resolve()))
            environment.pop("MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN", None)
            result = subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-Command", script],
                                    cwd=code, env=environment, capture_output=True, text=True,
                                    encoding="utf-8", errors="replace", timeout=45, check=False)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("FROZEN_HOST_ENTRY=PASS", result.stdout)


if __name__ == "__main__":
    unittest.main()
