"""Thin actual runner AST transport to public root/FrozenContext API; no ledger/native."""

from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest
from tools.repository.repository_root import REPO_ROOT

PROJECT = Path(__file__).resolve().parents[4] / "src" / "msplatform" / "components" / "rf_multipole"
REPO = REPO_ROOT


def quote(value):
    return "'" + str(value).replace("'", "''") + "'"


class ComsolWorkspaceContextTests(unittest.TestCase):
    def test_actual_entry_context_is_frozen_and_missing_root_does_not_fallback(self):
        for missing in (False, True):
            with self.subTest(missing=missing), tempfile.TemporaryDirectory() as td:
                root = Path(td)
                script = root / "boundary.ps1"
                body = r"""
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
$repoRoot=@@REPO@@;$python=@@PYTHON@@;$runner=@@RUNNER@@;$testRoot=@@ROOT@@
. (Join-Path $repoRoot 'src/msplatform/execution/resources/workspace_paths.ps1')
. (Join-Path $repoRoot 'src/msplatform/execution/resources/rf_store_worker.ps1')
$env:MASS_SPECTROMETRY_ARTIFACT_ROOT=Join-Path $testRoot 'managed_data'
$env:MASS_SPECTROMETRY_EXECUTION_ROOT=Join-Path $testRoot 'execution'
$env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH=Join-Path $testRoot 'shared.sqlite3'
$tokens=$null;$errors=$null;$ast=[System.Management.Automation.Language.Parser]::ParseFile($runner,[ref]$tokens,[ref]$errors)
if($errors.Count){throw 'runner parse failed'}
$runRoot=Join-Path $env:MASS_SPECTROMETRY_ARTIFACT_ROOT 'components/rf_multipole_ion_optics/runs/20261030_000000__test__repo__root-context'
$pathContext=@{source_root=$repoRoot;artifact_root=$env:MASS_SPECTROMETRY_ARTIFACT_ROOT;execution_root=$env:MASS_SPECTROMETRY_EXECUTION_ROOT;host_resource_state_path=$env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH}
$package=@{artifact_run_dir=$runRoot;run_dir=$runRoot;run_directory=$runRoot;input_dir=(Join-Path $runRoot 'inputs');result_dir=(Join-Path $runRoot 'results');log_dir=(Join-Path $runRoot 'logs');run_config=(Join-Path $runRoot 'run_config.json');summary=(Join-Path $runRoot 'summary.json');result_path=(Join-Path $testRoot 'result.json');request_path=(Join-Path $runRoot 'request.json');execution_request=(Join-Path $runRoot 'execution_request.json');path_context=$pathContext}
$request=@{schema_version=1;role='rf_store_worker_request';run_id='20261030_000000__test__repo__root-context';project='rf_multipole_ion_optics';mode='transport';result_path=$package.result_path;package=$package}
$StoreWorkerRequest=Join-Path $testRoot 'store-request.json'
$request|ConvertTo-Json -Depth 12|Set-Content -LiteralPath $StoreWorkerRequest -Encoding UTF8
$storeRequest=Read-RfStoreWorkerRequest -Path $StoreWorkerRequest
$pathContext=$storeRequest.package.path_context
$node=@($ast.FindAll({param($n)$n-is[System.Management.Automation.Language.AssignmentStatementAst]-and$n.Left-is[System.Management.Automation.Language.VariableExpressionAst]-and$n.Left.VariablePath.UserPath-eq'workspacePaths'},$true))
if($node.Count-ne1){throw 'Actual frozen workspace assignment is ambiguous'}
Invoke-Expression $node[0].Extent.Text
$expectedRoot=$env:MASS_SPECTROMETRY_ARTIFACT_ROOT;$expectedHost=$env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH
$env:MASS_SPECTROMETRY_ARTIFACT_ROOT=Join-Path $testRoot 'unwanted_fallback'
$env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH=Join-Path $testRoot 'unwanted.sqlite3'
$script:packageBoundaryReached=$false
if(@@MISSING@@){$workspacePaths=$workspacePaths.Clone();$workspacePaths.Remove('artifact_root')}
$commands=@($ast.EndBlock.Statements|Where-Object{$_-isnot[System.Management.Automation.Language.FunctionDefinitionAst]}|ForEach-Object{$_.FindAll({param($n)$n-is[System.Management.Automation.Language.CommandAst]-and$n.GetCommandName()-eq'New-RfStoreWorkerPackage'},$true)})
if($commands.Count-ne1){throw 'Actual Store package boundary is ambiguous'}
try {
 $actual=Resolve-WorkspacePaths -SourceRoot $repoRoot -Python $python -FrozenContext $workspacePaths
 if($actual.artifact_root-ne$expectedRoot-or$actual.host_resource_state_path-ne$expectedHost){throw 'Root drifted from frozen context'}
 if(@@MISSING@@){throw 'Incomplete context unexpectedly accepted'}
 $package=& ([scriptblock]::Create($commands[0].Extent.Text));$script:packageBoundaryReached=$true
}
catch {if(@@MISSING@@-and-not$script:packageBoundaryReached-and$_.Exception.Message.Contains('frozen workspace context requires exactly four root fields')){Write-Output 'EXPECTED_INCOMPLETE_FROZEN_CONTEXT';exit 0};throw}
if(-not$script:packageBoundaryReached-or-not(Test-Path -LiteralPath $package.input_dir -PathType Container)){throw 'Real Store package boundary not reached'}
if($package.path_context.artifact_root-ne$expectedRoot-or$package.path_context.host_resource_state_path-ne$expectedHost){throw 'Store request context changed'}
if(Test-Path -LiteralPath (Join-Path $testRoot 'unwanted_fallback')){throw 'Fallback artifact root accessed'}
Write-Output 'ACTUAL_ROOT_BOUNDARY_PASS'
"""
                for key, value in dict(
                    REPO=quote(REPO),
                    PYTHON=quote(sys.executable),
                    RUNNER=quote(PROJECT.parents[3] / "src/msplatform/adapters/comsol/launcher/run_finite_3d_transport.ps1"),
                    ROOT=quote(root),
                    MISSING="$true" if missing else "$false",
                ).items():
                    body = body.replace("@@" + key + "@@", value)
                script.write_text(body, encoding="utf-8", newline="\n")
                execution = subprocess.run(
                    ["pwsh", "-NoProfile", "-NonInteractive", "-File", str(script)],
                    cwd=root,
                    env=os.environ.copy(),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=30,
                )
                self.assertEqual(
                    execution.returncode, 0, execution.stdout + execution.stderr
                )
                self.assertIn(
                    "EXPECTED_INCOMPLETE_FROZEN_CONTEXT"
                    if missing
                    else "ACTUAL_ROOT_BOUNDARY_PASS",
                    execution.stdout,
                )


if __name__ == "__main__":
    unittest.main(verbosity=2)
