Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '../../../..')).Path
$science = Join-Path $repo 'src/msplatform/components/single_reflection_oa_tof'
$valid = Join-Path $science 'config/diagnostics/field_idealization_feasibility.json'
$python = if ($env:SIMULATION_PYTHON_EXE) { (Resolve-Path -LiteralPath $env:SIMULATION_PYTHON_EXE).Path }
  else { throw 'Explicit SIMULATION_PYTHON_EXE is required' }
$validate = 'import json,sys;from pathlib import Path;from msplatform.components.single_reflection_oa_tof.field_diagnostics import validate_sweep_cases;print(len(validate_sweep_cases(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8-sig"))["cases"])))'
& $python -I -B -c $validate $valid
if ($LASTEXITCODE -ne 0) { throw 'Valid field selector configuration was rejected.' }

$invalid = Join-Path $env:TEMP ('oatof_invalid_field_selector_' + [Guid]::NewGuid().ToString('N') + '.json')
try {
  [IO.File]::WriteAllText($invalid,'{"particle_count":100,"cases":[{"id":"bad","selector":"ideal:stage1.ex"}]}',[Text.UTF8Encoding]::new($false))
  $output = & $python -I -B -c $validate $invalid 2>&1
  $rejected = $LASTEXITCODE -ne 0 -and ($output -join "`n") -match 'supports composable Ez only'
  if (-not $rejected) { throw 'SIMION Ex selector was not rejected with the capability-boundary error.' }
} finally {
  if (Test-Path -LiteralPath $invalid) { Remove-Item -LiteralPath $invalid -Force }
}
Write-Host 'SIMION_FIELD_SELECTOR_TEST=PASS'
