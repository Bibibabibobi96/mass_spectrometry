param(
    [switch]$SkipMatlabProbe
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$repoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
. (Join-Path $PSScriptRoot 'host_execution_lease.ps1')
$hostExecutionLease = Enter-HostExecutionLease -Role GATE
try {
$matlabRoot = if ($env:MATLAB_R2025B_ROOT) {
    [IO.Path]::GetFullPath($env:MATLAB_R2025B_ROOT)
} else {
    Join-Path $env:ProgramFiles 'MATLAB\R2025b\MatlabR2025b'
}
$matlabExe = Join-Path $matlabRoot 'bin\matlab.exe'
if (-not (Test-Path -LiteralPath $matlabExe -PathType Leaf)) {
    throw "MATLAB R2025b executable not found: $matlabExe"
}
if (-not $SkipMatlabProbe) {
    $matlabOutput = & $matlabExe -batch "fprintf('MATLAB_RELEASE=%s\n', version('-release'))"
    if ($LASTEXITCODE -ne 0 -or ($matlabOutput -join "`n") -notmatch 'MATLAB_RELEASE=2025b') {
        throw "MATLAB R2025b probe failed: $($matlabOutput -join ' ')"
    }
}

[PSCustomObject]@{
    MATLAB = 'R2025b'
    MATLABProbe = -not $SkipMatlabProbe
    STATUS = 'PASS'
} | Format-List
} finally {
  Exit-HostExecutionLease -Lease $hostExecutionLease
}
