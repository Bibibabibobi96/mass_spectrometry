$ErrorActionPreference='Stop'
Set-StrictMode -Version Latest

function Assert-MultipoleMeshBuildReport {
  param(
    [Parameter(Mandatory=$true)][string]$Path,
    [Parameter(Mandatory=$true)][ValidateSet('selected_region_free_tetrahedral','physical_segment_hybrid_swept_tetra_v1')][string]$ExpectedMeshStrategy,
    [object]$MaximumMeshCells=$null
  )
  if(-not(Test-Path -LiteralPath $Path -PathType Leaf)){
    throw 'COMSOL mesh-build report is missing.'
  }
  $content=Get-Content -LiteralPath $Path -Raw -Encoding UTF8
  $strategyMatches=[regex]::Matches($content,'(?m)^MESH_STRATEGY=(?<value>[^\r\n]+)\r?$')
  if($strategyMatches.Count-ne 1-or$strategyMatches[0].Groups['value'].Value-ne$ExpectedMeshStrategy){
    throw 'COMSOL mesh-build report strategy is missing, duplicated, unknown or differs from frozen numerics.'
  }
  $requiredTokens=@(
    'STOP_STAGE=mesh_build',
    'FIELD_PHYSICS_CREATED=0',
    'FIELD_STUDIES_CREATED=0',
    'FIELD_SOLUTIONS_CREATED=0',
    'PARTICLE_PHYSICS_CREATED=0',
    'PARTICLE_STUDIES_CREATED=0',
    'MESH_VACUUM_VOLUME_STATUS=MEASURED',
    'MESH_BUILD_DIAGNOSTIC=PASS',
    'MESH_GLOBAL_EMPTY=0',
    'MESH_GLOBAL_HAS_PROBLEMS=0',
    'MESH_VACUUM_EMPTY=0',
    'MESH_VACUUM_HAS_PROBLEMS=0'
  )
  if($ExpectedMeshStrategy-eq'selected_region_free_tetrahedral'){$requiredTokens+='MESH_GLOBAL_COMPLETE=1'}
  if($ExpectedMeshStrategy-eq'physical_segment_hybrid_swept_tetra_v1'){
    $requiredTokens+=@(
      'MESH_FEATURE_ROD_BOUNDARY_SIZE_PRESENT=1',
      'MESH_SWEPT_TETRAHEDRAL_OVERLAP_DOMAIN_COUNT=0',
      'MESH_VACUUM_UNCOVERED_DOMAIN_COUNT=0',
      'MESH_NONVACUUM_PARTITION_DOMAIN_COUNT=0'
    )
  }
  foreach($token in $requiredTokens){
    $name,$expectedValue=$token.Split('=',2)
    $facts=[regex]::Matches($content,"(?m)^$([regex]::Escape($name))=(?<value>[^\r\n]+)\r?$")
    if($facts.Count-ne 1-or$facts[0].Groups['value'].Value-ne$expectedValue){
      throw "COMSOL mesh-build report is missing or has conflicting required terminal token: $token"
    }
  }
  $statuses=[regex]::Matches($content,'(?m)^STATUS=(?<value>[^\r\n]+)\r?$')
  if($statuses.Count-eq 0-or@($statuses|Where-Object{$_.Groups['value'].Value-ne'PASS'}).Count-ne0){
    throw 'COMSOL mesh-build report has missing or non-PASS status.'
  }
  foreach($name in @('MESH_GLOBAL_ELEMENTS','MESH_VACUUM_ELEMENTS')){
    $counts=[regex]::Matches($content,"(?m)^$([regex]::Escape($name))=(?<value>[^\r\n]+)\r?$")
    if($counts.Count-ne 1){throw "COMSOL mesh-build report must contain exactly one $name token."}
    $count=[int64]0
    if(-not[int64]::TryParse($counts[0].Groups['value'].Value,[Globalization.NumberStyles]::None,
      [Globalization.CultureInfo]::InvariantCulture,[ref]$count)-or$count-le0){
      throw "COMSOL mesh-build report has an invalid positive-integer $name value."
    }
  }
  foreach($name in @(
    'MESH_VACUUM_SELECTION_ENTITY_COUNT',
    'MESH_VACUUM_VOLUME_MM3',
    'MESH_VACUUM_MIN_QUALITY'
  )){
    $matches=[regex]::Matches(
      $content,
      "(?m)^$([regex]::Escape($name))=(?<value>[^\r\n]+)\r?$"
    )
    if($matches.Count-ne 1){
      throw "COMSOL mesh-build report must contain exactly one $name token."
    }
    $value=[double]0
    if(-not[double]::TryParse(
      $matches[0].Groups['value'].Value,
      [Globalization.NumberStyles]::Float,
      [Globalization.CultureInfo]::InvariantCulture,
      [ref]$value
    )-or[double]::IsNaN($value)-or[double]::IsInfinity($value)-or$value-le 0){
      throw "COMSOL mesh-build report has an invalid positive $name value."
    }
  }
  if($null-eq$MaximumMeshCells){return $null}
  return Assert-MultipoleMeshCellBudgetReport -Path $Path -MaximumMeshCells $MaximumMeshCells
}

function Assert-MultipoleMeshCellBudgetReport {
  param(
    [Parameter(Mandatory=$true)][string]$Path,
    [Parameter(Mandatory=$true)][int64]$MaximumMeshCells
  )
  if(-not(Test-Path -LiteralPath $Path -PathType Leaf)){
    throw 'COMSOL report is missing for the mesh-cell budget check.'
  }
  $content=Get-Content -LiteralPath $Path -Raw -Encoding UTF8
  $matches=[regex]::Matches($content,'(?m)^MESH_GLOBAL_ELEMENTS=(?<value>[^\r\n]+)\r?$')
  if($matches.Count-ne 1){
    throw 'COMSOL report must contain exactly one MESH_GLOBAL_ELEMENTS token when maximum_mesh_cells is declared.'
  }
  $meshCells=[int64]0
  if(-not[int64]::TryParse(
    $matches[0].Groups['value'].Value,
    [Globalization.NumberStyles]::None,
    [Globalization.CultureInfo]::InvariantCulture,
    [ref]$meshCells
  )-or$meshCells-le 0){
    throw 'COMSOL report has an invalid positive-integer MESH_GLOBAL_ELEMENTS value.'
  }
  if($meshCells-gt[int64]$MaximumMeshCells){
    $failure=[InvalidOperationException]::new(
      "COMSOL mesh cell budget exceeded: MESH_GLOBAL_ELEMENTS=$meshCells maximum_mesh_cells=$MaximumMeshCells"
    )
    $failure.Data['limit_name']='maximum_mesh_cells'
    $failure.Data['measured_value']=$meshCells
    throw $failure
  }
  return $meshCells
}
