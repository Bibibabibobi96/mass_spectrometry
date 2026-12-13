Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '../../src/msplatform/adapters/comsol/launcher/livelink_environment.ps1')

if (-not (Test-ComsolDirectoryWriteAccess -Path $PSScriptRoot)) {
    throw 'Writable-directory probe rejected the repository COMSOL directory.'
}
Write-Output 'LIVELINK_ENVIRONMENT_PREFLIGHT=PASS'
