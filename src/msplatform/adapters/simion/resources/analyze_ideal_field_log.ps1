param(
  [Parameter(Mandatory = $true)][string]$Log,
  [Parameter(Mandatory = $true)][string]$IonFile,
  [Parameter(Mandatory = $true)][string]$Mode,
  [Parameter(Mandatory = $true)][string]$Distribution,
  [double]$DetectorRadiusMm = 40,
  [string]$PythonExe = '',
  [switch]$AllowIncompleteCensus
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$python = if ($PythonExe) { [IO.Path]::GetFullPath($PythonExe) } elseif ($env:SIMULATION_PYTHON_EXE) { [IO.Path]::GetFullPath($env:SIMULATION_PYTHON_EXE) } else {
  throw 'Explicit PythonExe or SIMULATION_PYTHON_EXE is required'
}
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw "Python runtime missing: $python" }
$pythonVersion = (& $python -c 'import sys; print(str(sys.version_info.major) + "." + str(sys.version_info.minor))').Trim()
if ($LASTEXITCODE -ne 0 -or $pythonVersion -ne '3.11') { throw 'SIMION log analysis requires Python 3.11.' }
$packageRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..\..'))
if (-not (Test-Path -LiteralPath (Join-Path $packageRoot 'cli.py') -PathType Leaf)) { throw 'Selected package closure lacks its CLI.' }
$bootstrap = @'
import runpy,sys
from pathlib import Path
root=Path(sys.argv[1]).resolve(strict=True)
sys.path.insert(0,str(root.parent))
import msplatform
if not Path(msplatform.__file__).resolve().is_relative_to(root):
    raise ValueError("package escaped selected closure")
sys.argv=["msplatform",*sys.argv[2:]]
runpy.run_module("msplatform.cli",run_name="__main__")
'@
$arguments = @(
  '-I'
  '-B'
  '-c'
  $bootstrap
  $packageRoot
  'oa-simion-census'
  '--log'; (Resolve-Path -LiteralPath $Log).Path
  '--ion-file'; (Resolve-Path -LiteralPath $IonFile).Path
  '--mode'; $Mode
  '--distribution'; $Distribution
  '--detector-radius-mm'; [string]$DetectorRadiusMm
)
if ($AllowIncompleteCensus) { $arguments += '--allow-incomplete-census' }
$summaryJson = & $python @arguments
if ($LASTEXITCODE -ne 0) { throw 'Python SIMION log analysis failed.' }
$summaryJson | ConvertFrom-Json
