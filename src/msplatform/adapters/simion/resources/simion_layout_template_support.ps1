Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Copy-RegisteredMultipoleSimionLayout {
    <# Materialize only the explicitly selected current Store registration product. #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$Python,
        [Parameter(Mandatory)][string]$ReferencePath,
        [Parameter(Mandatory)][string]$StoreRoot,
        [Parameter(Mandatory)][string]$TemplateDirectory
    )
    $templateDir = [IO.Path]::GetFullPath($TemplateDirectory)
    & $Python -I -B -m msplatform.applications.simion_layout_materialization `
        --reference ([IO.Path]::GetFullPath($ReferencePath)) `
        --store-root ([IO.Path]::GetFullPath($StoreRoot)) --destination $templateDir
    if ($LASTEXITCODE -ne 0) {
        throw 'Current registered SIMION layout materialization failed.'
    }
    $resolutionPath = Join-Path $templateDir 'resolution.json'
    $profile = Get-Content -LiteralPath $resolutionPath -Raw -Encoding UTF8 | ConvertFrom-Json
    return [ordered]@{
        resolution = $resolutionPath
        profile = $profile
        reference = Join-Path $templateDir 'layout_reference.json'
        registration_manifest = Join-Path $templateDir 'registration_run_manifest.json'
        iob = Join-Path $templateDir 'quad_monolithic.iob'
        con = Join-Path $templateDir 'quad_monolithic.con'
        placeholder_pa0 = Join-Path $templateDir 'quad_monolithic.pa0'
    }
}
