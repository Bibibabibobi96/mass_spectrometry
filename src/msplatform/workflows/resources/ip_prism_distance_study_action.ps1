[CmdletBinding()]
param(
 [Parameter(Mandatory)][string]$RunPath,
 [Parameter(Mandatory)][string]$ContractPath,
 [Parameter(Mandatory)][string]$PythonExe,
 [Parameter(Mandatory)][string]$SimionExe
)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$python=(Resolve-Path -LiteralPath $PythonExe).Path
$simion=(Resolve-Path -LiteralPath $SimionExe).Path
$contract=(Resolve-Path -LiteralPath $ContractPath).Path
$author=Get-Content -LiteralPath $contract -Raw -Encoding UTF8|ConvertFrom-Json
if($author.role-ne'ip_prism_local_replay_package'){
 throw 'Cross-component exit relaunch is retired; this action accepts only assembly-only replay packages.'
}
$module='msplatform.workflows.mr_design.ip_prism_distance_study'
& $python -I -B -m $module prepare --run $RunPath --contract $contract|Out-Host
if($LASTEXITCODE-ne0){throw 'Replay preparation failed.'}
$run=(Resolve-Path -LiteralPath $RunPath).Path
$study=Get-Content -LiteralPath (Join-Path $run 'inputs/resolved_study.json') -Raw -Encoding UTF8|ConvertFrom-Json -Depth 60
if($study.role-ne'resolved_ip_prism_local_replay_package'){throw 'Only assembly-only replay can be executed.'}
$lines=[Collections.Generic.List[string]]::new()
foreach($case in $study.assembly_cases){
 $script=[IO.Path]::GetFullPath([string]$case.script)
 if(-not(Test-Path -LiteralPath $script -PathType Leaf)){throw "Missing frozen replay case script: $script"}
 $escaped=$script.Replace('\','/').Replace('"','\"')
 $lines.Add('assert(loadfile("'+$escaped+'"))("assemble")')
}
$wrapper=Join-Path $run 'simion/assemble_replay.lua'
[IO.File]::WriteAllText($wrapper,($lines-join "`n")+"`n",[Text.UTF8Encoding]::new($false))
& $simion --nogui --noprompt lua $wrapper|Out-Host
if($LASTEXITCODE-ne0){throw 'Replay workbench assembly failed; original native output is retained.'}
& $python -I -B -m $module analyze --run $run|Out-Host
if($LASTEXITCODE-ne0){throw 'Replay assembly verification failed.'}
Write-Output "IP_PRISM_REPLAY_ASSEMBLY=PASS RUN=$run REFINE=False FLY=False"
