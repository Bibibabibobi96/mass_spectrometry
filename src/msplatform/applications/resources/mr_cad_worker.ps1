[CmdletBinding()]
param([Parameter(Mandatory)][string]$RequestPath)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
$OutputEncoding=[Console]::OutputEncoding
$python=$env:SIMULATION_PYTHON_EXE
if(-not $python-or-not[IO.Path]::IsPathFullyQualified($python)){throw 'CAD worker requires its managed Python identity.'}
$started=(Get-Process -Id $PID).StartTime.ToUniversalTime().Ticks
# This query grants nothing: only the already registered RunSession PS root may proceed.
& $python -I -B -c 'from pathlib import Path;import sys;from msplatform.applications.mr_cad_worker import admit_request;admit_request(Path(sys.argv[1]),int(sys.argv[2]),int(sys.argv[3]))' $RequestPath $PID $started
if($LASTEXITCODE-ne0){throw 'CAD worker is not the exact registered Store writer.'}
$packageRoot=& $python -I -B -c 'from pathlib import Path;import msplatform;print(Path(msplatform.__file__).resolve().parent)'
if($LASTEXITCODE-ne0){throw 'Selected CAD package is unavailable.'}
. (Join-Path ([string]$packageRoot) 'execution/resources/host_execution_lease.ps1') -HostContext ($env:MASS_SPECTROMETRY_HOST_CONTEXT_JSON|ConvertFrom-Json -AsHashtable)
. (Join-Path ([string]$packageRoot) 'execution/resources/resource_process_support.ps1')
$run=[IO.Path]::GetFullPath($env:MASS_SPECTROMETRY_RUN_DIRECTORY)
$arguments=@('-I','-B','-m','msplatform.applications.mr_cad_worker','--request',$RequestPath,
 '--owner-pid',[string]$PID,'--owner-started',[string]$started)
$completion=Invoke-RepositoryManagedPythonProcess -Python $python -ArgumentList $arguments -WorkingDirectory $run `
 -StandardOutputPath (Join-Path $run 'logs/cad_stdout.log') -StandardErrorPath (Join-Path $run 'logs/cad_stderr.log')
[IO.File]::WriteAllText((Join-Path $run 'logs/cad_worker_completion.json'),($completion|ConvertTo-Json -Depth 20),[Text.UTF8Encoding]::new($false))
foreach($field in @('ownership_confirmed','worker_exit_confirmed','launcher_exit_confirmed','stdout_drained','stderr_drained')){
 if($completion.$field-ne$true){throw ('CAD worker completion is unconfirmed: '+$field)}
}
if($completion.exit_code-ne0){throw 'CAD export failed; see logs/cad_stderr.log.'}
