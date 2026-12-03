Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Assert-RfSimionLuaConfigContract {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$LuaConfig,
        [Parameter(Mandatory = $true)][string]$SharedProgramPath
    )

    if (-not (Test-Path -LiteralPath $SharedProgramPath -PathType Leaf)) {
        throw "Shared SIMION program is missing: $SharedProgramPath"
    }
    $program = Get-Content -LiteralPath $SharedProgramPath -Raw -Encoding UTF8
    # The shared Program opens this observation stream only when its CSV is bound.
    $mechanicalExitFields = @(
        'mechanical_exit_csv'
        'mechanical_exit_plane_mm'
        'mechanical_exit_aperture_radius_mm'
        'mechanical_exit_guard_mm'
    )
    $required = @(
        [regex]::Matches(
            $program,
            'assert\s*\(\s*run_config\.([A-Za-z_][A-Za-z0-9_]*)'
        ) | ForEach-Object { $_.Groups[1].Value }
        'mode'
        'operating_point'
        'particle_state_csv'
        'trajectory_csv'
        'summary_json'
        'parent_resolved_design_sha256'
    ) | Sort-Object -Unique
    if ($required.Count -eq 0) {
        throw 'Shared SIMION program exposes no required run-config fields.'
    }
    $provided = @(
        [regex]::Matches(
            $LuaConfig,
            '(?m)(?:^|,)\s*([A-Za-z_][A-Za-z0-9_]*)\s*='
        ) | ForEach-Object { $_.Groups[1].Value } | Sort-Object -Unique
    )
    $required = @($required | Where-Object { $_ -cnotin $mechanicalExitFields })
    if (@($mechanicalExitFields | Where-Object { $_ -cin $provided }).Count -gt 0) {
        $required += $mechanicalExitFields
    }
    $missing = @($required | Where-Object { $_ -cnotin $provided })
    if ($missing.Count -gt 0) {
        throw "Generated SIMION run config lacks required fields: $($missing -join ', ')."
    }
}

function ConvertTo-RfSimionLuaLongString {
    param([Parameter(Mandatory = $true)][string]$Value)
    if ($Value.Contains(']]')) {
        throw 'SIMION Lua string values may not contain ]].'
    }
    return "[[$Value]]"
}

function ConvertTo-RfSimionLuaConfig {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]$CoreConfig,
        [Parameter(Mandatory = $true)][string]$SharedProgramPath
    )

    $lines = [System.Collections.Generic.List[string]]::new()
    $lines.Add('return {')
    foreach ($entry in $CoreConfig.GetEnumerator()) {
        $name = [string]$entry.Key
        $value = $entry.Value
        if ($name -eq 'source_states') {
            $encoded = ConvertTo-RfSimionLuaLongString ([string]$value)
            $lines.Add("  source_states=dofile($encoded),")
        } elseif ($name -in @('rod_electrodes','static_electrodes')) {
            $rows = @($value | ForEach-Object {
                $fields = @($_.GetEnumerator() | ForEach-Object {
                    $number = [Convert]::ToString($_.Value,[Globalization.CultureInfo]::InvariantCulture)
                    "$($_.Key)=$number"
                })
                '{' + ($fields -join ',') + '}'
            })
            $lines.Add("  $name={" + ($rows -join ',') + '},')
        } elseif ($value -is [string]) {
            $lines.Add("  $name=$(ConvertTo-RfSimionLuaLongString $value),")
        } elseif ($value -is [bool]) {
            $lines.Add("  $name=$($value.ToString().ToLowerInvariant()),")
        } else {
            $formatted = [Convert]::ToString(
                $value,
                [Globalization.CultureInfo]::InvariantCulture
            )
            $lines.Add("  $name=$formatted,")
        }
    }
    $lines.Add('}')
    $luaConfig = $lines -join [Environment]::NewLine
    Assert-RfSimionLuaConfigContract -LuaConfig $luaConfig `
        -SharedProgramPath $SharedProgramPath
    return $luaConfig
}
