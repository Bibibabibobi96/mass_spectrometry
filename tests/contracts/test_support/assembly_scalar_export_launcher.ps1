param([string]$HostContextJson,[string]$WorkingDirectory,[string]$ComsolLauncherPath,[string]$MatlabRootPath,[string]$TaskScript,[string]$ReportPath,[int]$StartupAttempts,[string]$RunId,[string]$RunDir,[string]$CompletionPath)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$hostToken=$env:MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN
if([string]::IsNullOrWhiteSpace($hostToken)){throw 'Inert scalar launcher requires the inherited owner token'}
# Inert fixture: no COMSOL or MATLAB is launched.
$context=$HostContextJson | ConvertFrom-Json
$control=Get-Content -Raw -LiteralPath (Join-Path $context.workspace 'scalar-inert-control.json') | ConvertFrom-Json
$root=Split-Path -Parent (Split-Path -Parent $TaskScript)
$batch=Get-Content -LiteralPath (Join-Path $root 'inputs/world-grid-batch.json') -Raw | ConvertFrom-Json
if(@($batch.entries).Count-ne 1){throw 'Inert one-grid sampler requires exactly one requested grid'}
$entry=@($batch.entries)[0]
Copy-Item -LiteralPath $control.potential -Destination (Join-Path $entry.output_directory 'field_v.pa')
Copy-Item -LiteralPath $control.mask -Destination (Join-Path $entry.output_directory 'field_valid.pa')
Copy-Item -LiteralPath $control.report -Destination $entry.report_path
@{status='success';scope='assembly_world_scalar_grid_batch';grid_count=1;compute_calls=0} |
  ConvertTo-Json -Compress | Set-Content -LiteralPath (Join-Path $root 'results/export_world_scalar_batch.json') -Encoding utf8NoBOM
'STATUS=PASS' | Set-Content -LiteralPath $ReportPath -Encoding utf8NoBOM
if($control.case -eq 'tamper') {
    [IO.File]::AppendAllText((Join-Path $root 'inputs/scalar_hdf5_codec.py'),' ')
}
$childOptions=@{}
if($IsWindows){$childOptions.WindowStyle='Hidden'}
$nested=Start-Process -FilePath (Get-Process -Id $PID).Path -ArgumentList @('-NoProfile','-Command','exit 0') -PassThru @childOptions
$started=$nested.StartTime.ToUniversalTime().Ticks
$nested.WaitForExit()
$receipt=@{schema_version=1;role='comsol_launcher_completion';run_id=$RunId;operations=@(@{operation_id='launcher-attempt-1';observation=@{exit_confirmed=$true;returncode=$nested.ExitCode;process_id=$nested.Id;process_started_at_utc_ticks=$started}});host_release=@{inherited=$true;token=$hostToken;result=$null;error=$null}}
$receipt | ConvertTo-Json -Depth 10 -Compress | Set-Content -LiteralPath $CompletionPath -Encoding utf8NoBOM
