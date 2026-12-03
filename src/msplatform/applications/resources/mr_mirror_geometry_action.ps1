[CmdletBinding()]
param([Parameter(Mandatory)][string]$PackagePath)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$package = Get-Content -LiteralPath $PackagePath -Raw -Encoding UTF8 | ConvertFrom-Json -AsHashtable
$python = [string]$package['python_exe']
& $python -I -B -m msplatform.applications.mr_mirror_geometry --package $PackagePath
if ($LASTEXITCODE -ne 0) { throw "MR mirror geometry calculation failed: exit $LASTEXITCODE" }
