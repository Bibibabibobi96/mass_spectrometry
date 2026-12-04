"""Thin real-wrapper MATLAB closure transport; no commercial invocation."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[4]
PROJECT = Path(__file__).resolve().parents[4] / "src" / "msplatform" / "components" / "rf_multipole"


def ps(value):
    return "'" + str(value).replace("'", "''") + "'"


class FrozenMatlabClosureTests(unittest.TestCase):
    def run_boundary(self, workflow, missing=False, release_gate=False):
        missing_path = ('src/msplatform/adapters/comsol/matlab/visit_rf_particle_windows.m'
                        if missing is True else missing if missing else None)
        runner = (REPO / 'src/msplatform/applications/resources/rf_interface_comsol_stage.ps1'
                  if workflow == 'interface_readiness' else REPO / 'src/msplatform/applications/resources/rf_mass_filter_comsol_stage.ps1')
        support = REPO / 'src/msplatform/execution/resources/frozen_python_package.ps1'
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            script = root / 'fixture.ps1'
            # Use actual parsed production assignments/command, not a second declaration.
            script.write_text(r'''
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
. RUN_CONTEXT
. SUPPORT
function Copy-VerifiedRunInput {param($Source,$Destination)
 New-Item -ItemType Directory -Force -Path (Split-Path -Parent $Destination)|Out-Null
 Copy-Item -LiteralPath $Source -Destination $Destination -ErrorAction Stop
}
function Get-RunFileSha256 {param($Path) (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash}
$python=SELECTED_PYTHON;$root=ROOT;$repoRoot=Join-Path $root 'active';$frozenCodeRoot=Join-Path $root 'inputs/code'
New-Item -ItemType Directory -Force -Path (Join-Path $repoRoot 'src')|Out-Null
Copy-Item -Recurse -LiteralPath (Join-Path REPO 'src/msplatform') -Destination (Join-Path $repoRoot 'src')
$inputDir=Join-Path $root 'inputs';$analysisFiles=@();$frozenPythonRelativePaths=@()
$tokens=$null;$errors=$null
$ast=[System.Management.Automation.Language.Parser]::ParseFile(RUNNER,[ref]$tokens,[ref]$errors)
if($errors.Count){throw 'wrapper parse failed'}
$declaration=@($ast.FindAll({param($node) $node-is[System.Management.Automation.Language.AssignmentStatementAst]-and$node.Left-is[System.Management.Automation.Language.VariableExpressionAst]-and$node.Left.VariablePath.UserPath-eq'frozenMatlabRelativePaths'},$true))
Invoke-Expression $declaration[0].Extent.Text
foreach($relative in $frozenMatlabRelativePaths){
 $source=Join-Path REPO $relative
 $prefix='src/msplatform/components/rf_multipole/'
 if($relative.StartsWith($prefix)){
  $overlay=Join-Path PROJECT $relative.Substring($prefix.Length)
  if(Test-Path -LiteralPath $overlay -PathType Leaf){$source=$overlay}
 }
 $target=Join-Path $repoRoot $relative
 New-Item -ItemType Directory -Force -Path (Split-Path -Parent $target)|Out-Null
 Copy-Item -LiteralPath $source -Destination $target
}
$missingDependency=MISSING_DEPENDENCY
if($missingDependency){Remove-Item -LiteralPath (Join-Path $repoRoot $missingDependency)}
$normal=@($ast.FindAll({param($node) $node-is[System.Management.Automation.Language.AssignmentStatementAst]-and$node.Left-is[System.Management.Automation.Language.VariableExpressionAst]-and$node.Left.VariablePath.UserPath-in@('frozenPythonPackage','frozenAnalysisPackage')},$true))
$command=@($normal|ForEach-Object{$_.FindAll({param($node) $node-is[System.Management.Automation.Language.CommandAst]-and$node.GetCommandName()-eq'New-FrozenPythonPackage'},$true)})
if($command.Count-ne1){throw 'normal MATLAB closure command is not unique'}
try{$package=& ([scriptblock]::Create($command[0].Extent.Text))}catch{if($missingDependency-and$_.Exception.Message.Contains((Split-Path -Leaf $missingDependency))){exit 0};throw}
if($missingDependency){throw 'missing MATLAB dependency was accepted'}
Assert-FrozenPythonPackage -Package $package
$reader=Get-FrozenPythonPackageFile -Package $package -RelativePath 'src/msplatform/adapters/comsol/matlab/read_comsol_mesh_size_controls.m'
if(-not(Test-Path -LiteralPath (Join-Path $package.code_root 'src/msplatform/adapters/comsol/matlab/plan_rf_exact_birth_releases.m'))){throw 'group helper absent from real frozen closure'}
[IO.Directory]::Move($repoRoot,$repoRoot+'.disabled')
if(-not(Test-Path -LiteralPath $reader -PathType Leaf)-or$reader.StartsWith($repoRoot+[IO.Path]::DirectorySeparatorChar)){throw 'Typed size reader escaped frozen closure after active-source removal'}
$frozenAnalysisPackage=$package;$ReleaseConstructionGate=RELEASE_GATE
$name=if(WORKFLOW-eq'interface_readiness'){'taskScript'}else{'massScanTask'}
$assignments=@($ast.FindAll({param($node) $node-is[System.Management.Automation.Language.AssignmentStatementAst]-and$node.Left-is[System.Management.Automation.Language.VariableExpressionAst]-and$node.Left.VariablePath.UserPath-eq$name},$true))
Invoke-Expression $assignments[-1].Extent.Text
$selected=if($name-eq'taskScript'){$taskScript}else{$massScanTask}
if(-not$selected.StartsWith($package.code_root+[IO.Path]::DirectorySeparatorChar)-or-not(Test-Path -LiteralPath $selected -PathType Leaf)){throw 'native task escaped frozen closure'}
Assert-FrozenPythonPackage -Package $package
exit 0
'''.replace('SELECTED_PYTHON', ps(sys.executable)).replace('RUN_CONTEXT', ps(REPO / 'src/msplatform/execution/resources/run_artifact_support.ps1')).replace('EXECUTOR_RESOURCE', ps(REPO / 'src/msplatform/execution/resources/frozen_python_package.ps1')).replace('SUPPORT', ps(support)).replace('ROOT', ps(root)).replace('RUNNER', ps(runner))
.replace('REPO', ps(REPO)).replace('PROJECT', ps(PROJECT)).replace('MISSING_DEPENDENCY', ps(missing_path) if missing_path else '$null')
.replace('RELEASE_GATE', '$true' if release_gate else '$false').replace('WORKFLOW', ps(workflow)), encoding='utf-8', newline='\n')
            result = subprocess.run(['pwsh','-NoProfile','-File',str(script)], cwd=root,
                                    timeout=30,capture_output=True,text=True,encoding='utf-8',errors='replace')
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    def test_mass_filter_named_worker_keeps_frozen_matlab_and_launcher(self):
        self.run_boundary('mass_filter_reference')

    def test_mass_filter_missing_frozen_launcher_fails_before_native_selection(self):
        self.run_boundary('mass_filter_reference', missing='src/msplatform/adapters/comsol/launcher/rf_mass_filter_scan.ps1')

    def test_real_wrapper_selects_only_frozen_matlab_task_after_source_removal(self):
        self.run_boundary('interface_readiness')
        self.run_boundary('interface_readiness',release_gate=True)
        self.run_boundary('mass_filter_reference')

    def test_missing_matlab_dependency_fails_before_native_selection(self):
        for workflow in ('interface_readiness','mass_filter_reference'):
            for missing in (True, *(f'src/msplatform/adapters/comsol/matlab/{name}' for name in
                    ('add_comsol_size_feature.m', 'configure_comsol_mesh.m', 'read_comsol_mesh_size_controls.m'))):
                with self.subTest(workflow=workflow, missing=missing):
                    self.run_boundary(workflow,missing=missing)


if __name__=='__main__':
    unittest.main()
