param(
  [Parameter(Mandatory=$true)][string]$PythonExe
)

# Source-only numerical and generated-text consistency checks.
# Native runtime, COMSOL and CAD observations use their explicit current compute products.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$componentDir = Join-Path $repoRoot 'src/msplatform/components/single_reflection_oa_tof'
$simionDir = Join-Path $repoRoot 'src/msplatform/adapters/simion/resources'
$baselinePath = Join-Path $componentDir 'config\baseline.json'
$contractPath = Join-Path $componentDir 'config\resolved_geometry.json'
$resolvedLuaPath = Join-Path $simionDir 'oatof_resolved.lua'
$comsolSourceDir = Join-Path $repoRoot 'src/msplatform/adapters/comsol/matlab'
$comsolSources = @(
  (Join-Path $repoRoot 'src\msplatform\adapters\comsol\matlab\run_oatof_model.m')
  (Join-Path $comsolSourceDir 'private/oatof_execute_model.m')
  (Join-Path $comsolSourceDir 'private/oatof_build_saved_particle_solution.m')
  (Join-Path $comsolSourceDir 'trace_oatof_two_zone_model.m')
) + @(Get-ChildItem -LiteralPath $comsolSourceDir -Filter 'oatof_*.m' -File |
  Select-Object -ExpandProperty FullName)
$acceleratorComsolSource = Join-Path $repoRoot 'src\msplatform\adapters\comsol\matlab\build_sectioned_geometry.m'
$acceleratorGridComsolSource = Join-Path $repoRoot 'src\msplatform\adapters\comsol\matlab\build_accelerator_grids.m'
$acceleratorGeometryComsolSource = Join-Path $repoRoot 'src\msplatform\adapters\comsol\matlab\oatof_build_accelerator_geometry.m'
$comsolSources += @($acceleratorComsolSource, $acceleratorGridComsolSource, $acceleratorGeometryComsolSource)
$simionLua = Join-Path $simionDir 'oatof_ideal_grounded.lua'
$simionFly2 = Join-Path $simionDir 'oatof_ideal_grounded.fly2'
$simionDeliveryBuilder = Join-Path $repoRoot 'src/msplatform/applications/resources/build_oatof_simion_runtime.ps1'
$ionGeneratorPath = Join-Path $repoRoot 'src/msplatform/particle_release/dotnet_gaussian_box_ion11.py'
$detectorGem = Join-Path $repoRoot 'src\msplatform\adapters\simion\resources\oatof_detector_ground.gem'
$acceleratorGemPath = Join-Path $simionDir 'two_zone_accelerator.gem'
$flightTubeGemPath = Join-Path $repoRoot 'src\msplatform\adapters\simion\resources\oatof_flight_tube_ground.gem'
$flightTubeBuilderPath = Join-Path $repoRoot 'src\msplatform\adapters\simion\resources\build_flight_tube_variant.lua'
$reflectronGemPath = Join-Path $repoRoot 'src\msplatform\adapters\simion\resources\oatof_reflectron_ideal_10_5.gem'
$reflectronBuilderPath = Join-Path $repoRoot 'src\msplatform\adapters\simion\resources\build_reflectron_variant.lua'

function Assert-Near([double]$Actual, [double]$Expected, [string]$Label, [double]$Tolerance = 1e-9) {
  if ([Math]::Abs($Actual - $Expected) -gt $Tolerance) { throw "$Label mismatch: actual=$Actual expected=$Expected" }
}
function Get-Adjustable([string]$Text, [string]$Name) {
  $m = [regex]::Match($Text, "(?m)^adjustable\s+$([regex]::Escape($Name))=([-+0-9.eE]+)\s*$")
  if (-not $m.Success) { throw "Missing SIMION adjustable: $Name" }
  return [double]::Parse($m.Groups[1].Value, [Globalization.CultureInfo]::InvariantCulture)
}
function Assert-Contains([string]$Text, [string]$Needle, [string]$Label) {
  if (-not $Text.Contains($Needle)) { throw "$Label is not linked by the required expression: $Needle" }
}
function Assert-NotContains([string]$Text, [string]$Needle, [string]$Label) {
  if ($Text.Contains($Needle)) { throw "$Label contains forbidden legacy logic: $Needle" }
}

$contract = Get-Content -LiteralPath $contractPath -Raw -Encoding UTF8 | ConvertFrom-Json
if ([string]$contract.coordinate_convention.frame_id -ne 'oatof_global') {
  throw 'Resolved oa-TOF coordinate frame must be oatof_global.'
}
$python = [IO.Path]::GetFullPath($PythonExe)
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw "Explicit Python runtime missing: $python" }
$derivationCode = 'import json,sys;from pathlib import Path;from msplatform.components.single_reflection_oa_tof.geometry_derivation import verify_geometry_derivation;result=verify_geometry_derivation(json.loads(Path(sys.argv[1]).read_bytes()));print("GEOMETRY_DERIVATION_STATUS="+result["status"])'
$derivationOutput = & $python -I -B -c $derivationCode $baselinePath
if ($LASTEXITCODE -ne 0 -or $derivationOutput -notcontains 'GEOMETRY_DERIVATION_STATUS=PASS') {
  throw 'Physics-input to engineering-geometry derivation gate failed.'
}
$syncOutput = & $python -m msplatform.applications.oa_geometry_publication --check
if ($LASTEXITCODE -ne 0 -or $syncOutput -notcontains 'GEOMETRY_TEXT_SYNC=PASS') {
  throw 'Resolved geometry or generated SIMION inputs are stale.'
}
if (-not [bool]$contract.simion_runtime.program_required) { throw 'SIMION formal runtime must require Program.' }
$lua = Get-Content -LiteralPath $simionLua -Raw -Encoding UTF8
$resolvedLua = Get-Content -LiteralPath $resolvedLuaPath -Raw -Encoding UTF8
$fly2 = Get-Content -LiteralPath $simionFly2 -Raw -Encoding UTF8
$deliveryBuilder = Get-Content -LiteralPath $simionDeliveryBuilder -Raw -Encoding UTF8
$ionGenerator = Get-Content -LiteralPath $ionGeneratorPath -Raw -Encoding UTF8
$detector = Get-Content -LiteralPath $detectorGem -Raw -Encoding UTF8
$acceleratorGem = Get-Content -LiteralPath $acceleratorGemPath -Raw -Encoding UTF8
$flightTubeGem = Get-Content -LiteralPath $flightTubeGemPath -Raw -Encoding UTF8
$flightTubeBuilder = Get-Content -LiteralPath $flightTubeBuilderPath -Raw -Encoding UTF8
$reflectronGem = Get-Content -LiteralPath $reflectronGemPath -Raw -Encoding UTF8
$reflectronBuilder = Get-Content -LiteralPath $reflectronBuilderPath -Raw -Encoding UTF8
$comsol = ($comsolSources | ForEach-Object {
  Get-Content -LiteralPath $_ -Raw -Encoding UTF8
}) -join "`n"
$axisX = Get-Adjustable $lua 'accelerator_axis_x_mm'
$axisY = Get-Adjustable $lua 'accelerator_axis_y_mm'
$detectorOffsetX = Get-Adjustable $lua 'detector_mirror_offset_x_mm'
$detectorOffsetY = Get-Adjustable $lua 'detector_mirror_offset_y_mm'
Assert-Near $axisX $contract.coordinate_convention.accelerator_axis_x 'SIMION accelerator axis x'
Assert-Near (-$axisX + $detectorOffsetX) $contract.coordinate_convention.detector_x 'SIMION linked detector x'
Assert-Near $axisY 0 'SIMION accelerator axis y'
Assert-Near (-$axisY + $detectorOffsetY) 0 'SIMION linked detector y'
Assert-Near (Get-Adjustable $lua 'detector_radius_mm') $contract.geometry_mm.detector_radius 'SIMION detector radius'
Assert-Near (Get-Adjustable $lua 'detector_active_plane_z_mm') $contract.simion_detector_marker.active_plane_z_mm 'SIMION detector active plane'
Assert-Near (Get-Adjustable $lua 'detector_marker_absorber_thickness_mm') $contract.simion_detector_marker.absorber_thickness_mm 'SIMION detector marker thickness'
Assert-Near (Get-Adjustable $lua 'detector_physical_thickness_mm') $contract.geometry_mm.detector_thickness 'SIMION physical detector thickness'
$detectorInstance = @($contract.derived.simion_instances | Where-Object { $_.role -eq 'detector' })[0]
Assert-Near (Get-Adjustable $lua 'detector_physical_back_cells') $detectorInstance.physical_back_cells 'SIMION detector back cells'
Assert-Near (Get-Adjustable $lua 'detector_physical_front_cells') $detectorInstance.physical_front_cells 'SIMION detector front cells'
Assert-Near (Get-Adjustable $lua 'detector_marker_front_margin_z_mm') $contract.simion_detector_marker.front_margin_z_mm 'SIMION detector marker front margin'
Assert-Near (Get-Adjustable $lua 'detector_marker_back_margin_z_mm') $contract.simion_detector_marker.back_margin_z_mm 'SIMION detector marker back margin'
Assert-Near (Get-Adjustable $lua 'detector_tstep_enable') 1 'SIMION detector crossing-step control'
Assert-Near (Get-Adjustable $lua 'trajectory_quality') $contract.simion_runtime.trajectory_quality 'SIMION trajectory quality'
Assert-Near (Get-Adjustable $lua 'trajectory_log_enable') ([int]$contract.simion_runtime.trajectory_log_default_enabled) 'SIMION trajectory log default'
Assert-Near (Get-Adjustable $lua 'detector_capture_depth_mm') $contract.simion_detector_marker.capture_depth_mm 'SIMION detector capture depth'
Assert-Near (Get-Adjustable $lua 'detector_capture_arm_distance_mm') $contract.simion_detector_marker.capture_arm_distance_mm 'SIMION detector capture arm distance'
Assert-Near (Get-Adjustable $lua 'accelerator_repeller_front_z_mm') $contract.geometry_mm.accelerator_repeller_z 'SIMION repeller global z'
Assert-Near (Get-Adjustable $lua 'accelerator_grid1_z_mm') $contract.geometry_mm.accelerator_grid1_z 'SIMION grid1 global z'
Assert-Near (Get-Adjustable $lua 'accelerator_grid2_z_mm') $contract.geometry_mm.accelerator_grid2_z 'SIMION grid2 global z'
Assert-Near (Get-Adjustable $lua 'accelerator_assembly_translation_z_mm') $contract.geometry_mm.accelerator_repeller_z 'SIMION formal accelerator translation'
Assert-Near (Get-Adjustable $lua 'accelerator_stage1_length_mm') $contract.geometry_derivation.accelerator.d1_mm 'SIMION formal accelerator stage1 length'
Assert-Near (Get-Adjustable $lua 'accelerator_stage2_length_mm') $contract.geometry_derivation.accelerator.d2_mm 'SIMION formal accelerator stage2 length'
Assert-Near (Get-Adjustable $lua 'accelerator_ring_count') $contract.rings.accelerator_count 'SIMION accelerator ring count'
Assert-Near (Get-Adjustable $lua 'reflectron_stage1_ring_count') $contract.rings.stage1_count 'SIMION reflectron stage1 ring count'
Assert-Near (Get-Adjustable $lua 'reflectron_stage2_ring_count') $contract.rings.stage2_count 'SIMION reflectron stage2 ring count'
Assert-Near ((Get-Adjustable $lua 'accelerator_grid2_z_mm') + (Get-Adjustable $lua 'accelerator_focus_drift_mm')) $contract.simion_detector_marker.active_plane_z_mm 'SIMION detector/focus plane linkage'
Assert-Near (Get-Adjustable $lua 'reflectron_entgrid_z_mm') $contract.geometry_mm.L_flight 'SIMION entgrid/L_flight'
Assert-Near (Get-Adjustable $lua 'reflectron_midgrid_z_mm') ($contract.geometry_mm.L_flight + $contract.geometry_mm.L_stage1) 'SIMION midgrid'
Assert-Near (Get-Adjustable $lua 'reflectron_backplate_z_mm') ($contract.geometry_mm.L_flight + $contract.geometry_mm.L_reflectron) 'SIMION backplate'
Assert-Near (Get-Adjustable $lua 'accelerator_repeller_thickness_mm') $contract.geometry_mm.accelerator_repeller_thickness 'SIMION repeller thickness'
Assert-Near (Get-Adjustable $lua 'accelerator_bore_half_mm') $contract.geometry_mm.accelerator_bore_half 'SIMION accelerator bore half-width'
Assert-Near (Get-Adjustable $lua 'accelerator_ring_width_mm') $contract.geometry_mm.accelerator_ring_width 'SIMION accelerator ring width'
Assert-Near (Get-Adjustable $lua 'accelerator_insulation_gap_mm') $contract.geometry_mm.accelerator_insulation_gap 'SIMION accelerator insulation gap'
Assert-Near (Get-Adjustable $lua 'accelerator_shield_wall_mm') $contract.geometry_mm.accelerator_shield_wall 'SIMION accelerator shield wall'
Assert-Near (Get-Adjustable $lua 'accelerator_rear_insulation_gap_mm') $contract.geometry_mm.accelerator_rear_clearance 'SIMION accelerator rear clearance'
Assert-Near (Get-Adjustable $lua 'flight_tube_inner_radius_mm') $contract.geometry_mm.flight_tube_r 'SIMION shield inner radius'
Assert-Near (Get-Adjustable $lua 'flight_tube_shield_wall_mm') $contract.geometry_mm.flight_tube_wall 'SIMION shield wall'
Assert-Near (Get-Adjustable $lua 'flight_tube_near_endcap_gap_mm') $contract.geometry_mm.shield_near_endcap_gap 'SIMION near-end clearance'
Assert-Near (Get-Adjustable $lua 'flight_tube_far_endcap_gap_mm') $contract.geometry_mm.shield_axial_gap 'SIMION far-end clearance'
Assert-Near (Get-Adjustable $lua 'flight_tube_endcap_thickness_mm') $contract.geometry_mm.shield_endcap_thickness 'SIMION end-cap thickness'
Assert-Near (Get-Adjustable $lua 'reflectron_backplate_thickness_mm') $contract.geometry_mm.ring_thickness 'SIMION backplate thickness'
$exitGridHalf = (Get-Adjustable $lua 'accelerator_bore_half_mm') +
  (Get-Adjustable $lua 'accelerator_ring_width_mm') +
  (Get-Adjustable $lua 'accelerator_insulation_gap_mm')
Assert-Near $exitGridHalf $contract.geometry_mm.accelerator_exit_grid_half_width 'SIMION accelerator exit-grid half-width'
$shieldNearBore = (Get-Adjustable $lua 'accelerator_repeller_front_z_mm') -
  (Get-Adjustable $lua 'accelerator_repeller_thickness_mm') -
  (Get-Adjustable $lua 'accelerator_rear_insulation_gap_mm') -
  (Get-Adjustable $lua 'accelerator_shield_wall_mm') -
  (Get-Adjustable $lua 'flight_tube_near_endcap_gap_mm')
$shieldNearOuter = $shieldNearBore - (Get-Adjustable $lua 'flight_tube_endcap_thickness_mm')
$shieldFarBore = (Get-Adjustable $lua 'reflectron_backplate_z_mm') +
  (Get-Adjustable $lua 'reflectron_backplate_thickness_mm') +
  (Get-Adjustable $lua 'flight_tube_far_endcap_gap_mm')
$shieldFarOuter = $shieldFarBore + (Get-Adjustable $lua 'flight_tube_endcap_thickness_mm')
Assert-Near $shieldNearBore $contract.geometry_mm.shield_bore_z_min 'SIMION near bore face'
Assert-Near $shieldNearOuter $contract.geometry_mm.shield_outer_z_min 'SIMION near outer face'
Assert-Near $shieldFarBore $contract.geometry_mm.shield_bore_z_max 'SIMION far bore face'
Assert-Near $shieldFarOuter $contract.geometry_mm.shield_outer_z_max 'SIMION far outer face'
Assert-Near (Get-Adjustable $lua 'V_repeller') $contract.electrodes_V.repeller 'SIMION repeller voltage'
Assert-Near (Get-Adjustable $lua 'V_grid1') $contract.electrodes_V.grid1 'SIMION grid1 voltage'
Assert-Near (Get-Adjustable $lua 'V_mid') $contract.electrodes_V.midgrid 'SIMION midgrid voltage'
Assert-Near (Get-Adjustable $lua 'V_backplate') $contract.electrodes_V.backplate 'SIMION backplate voltage'

Assert-Contains $lua 'local half_x=(ai.pa.nx-1)*ai.pa.dx_mm*ai.scale/2' 'SIMION accelerator x half-span linkage'
Assert-Contains $lua 'local half_y=(ai.pa.ny-1)*ai.pa.dy_mm*ai.scale/2' 'SIMION accelerator y half-span linkage'
Assert-Contains $lua 'ai.x,ai.y,ai.z=accelerator_axis_x_mm-half_x,accelerator_axis_y_mm-half_y,' 'SIMION accelerator lateral transform'
Assert-Contains $lua 'accelerator_instance_z_mm-accelerator_pa_back_margin_mm-' 'SIMION accelerator axial transform'
Assert-Contains $lua 'detector_x_mm=-accelerator_axis_x_mm+detector_mirror_offset_x_mm' 'SIMION detector x'
Assert-Contains $resolvedLua 'frame_id="oatof_global"' 'SIMION resolved coordinate frame'
Assert-Contains $lua 'detector_z_mm=detector_active_plane_z_mm' 'SIMION detector z'
Assert-Contains $lua 'di.x=detector_x_mm-detector_half_x' 'SIMION detector PA x transform'
Assert-Contains $lua 'di.z=detector_z_mm-detector_physical_back_cells*detector_cell_z' 'SIMION detector PA z transform'
Assert-Contains $lua 'if ion_instance~=INSTANCE_DETECTOR or ion_vz_mm>=0 or' 'SIMION physical detector termination and return direction'
Assert-Contains $lua '(max_z[n] or ion_pz_mm)<reflectron_entgrid_z_mm then' 'SIMION detector termination reflectron traversal'
Assert-Contains $lua 'function segment.tstep_adjust()' 'SIMION detector time-step control'
Assert-Contains $lua 'local dt_to_capture=(dz+detector_capture_depth_mm)/speed_z' 'SIMION detector event-aligned capture step'
Assert-Contains $lua 'dz>detector_capture_arm_distance_mm' 'SIMION detector bounded event prediction'
Assert-Contains $lua 'if ion_time_step>dt_to_capture then ion_time_step=dt_to_capture end' 'SIMION detector single-step cap'
Assert-NotContains $lua 'detector_tstep_max_dz_mm' 'SIMION detector blanket fine stepping'
Assert-Contains $lua 'TRACE: detector_splat_raw' 'SIMION native splat audit'
Assert-Contains $lua 'function segment.load()' 'SIMION load-time settings'
Assert-Contains $lua 'sim_trajectory_quality=trajectory_quality' 'SIMION persisted trajectory quality'
if ($contract.simion_runtime.ideal_grid_model -ne 'simion_one_row_zero_width_native_transmission') {
  throw 'SIMION ideal-grid model must use official one-row zero-width native transmission'
}
Assert-NotContains $lua 'ideal_grid_epsilon_mm' 'SIMION retired generic grid teleport epsilon'
Assert-NotContains $lua 'accelerator_grid_epsilon_mm' 'SIMION retired accelerator grid teleport epsilon'
Assert-NotContains $lua 'reflectron_grid_epsilon_mm' 'SIMION retired reflectron grid teleport epsilon'
Assert-NotContains $lua 'grid_planes' 'SIMION retired grid teleport plane table'
Assert-NotContains $lua 'inside_grid' 'SIMION retired grid teleport footprint gate'
Assert-NotContains $lua 'grid_jump' 'SIMION retired grid teleport counter'
Assert-NotContains $lua 'jumped' 'SIMION retired grid teleport state'
Assert-NotContains $lua 'ion_pz_mm=post' 'SIMION retired particle relocation'
Assert-NotContains $lua "{name='grid1'" 'SIMION accelerator grid1 teleport plane'
Assert-NotContains $lua "{name='grid2'" 'SIMION accelerator grid2 teleport plane'
Assert-NotContains $lua "{name='entgrid'" 'SIMION reflectron entrance-grid teleport plane'
Assert-NotContains $lua "{name='midgrid'" 'SIMION reflectron mid-grid teleport plane'
Assert-Contains $lua 'local INSTANCE_FLIGHT_TUBE=1' 'SIMION lowest-priority shield slot'
Assert-Contains $lua 'local INSTANCE_REFLECTRON=2' 'SIMION reflectron-above-shield slot'
Assert-Contains $lua 'local INSTANCE_ACCELERATOR=3' 'SIMION accelerator slot'
Assert-Contains $lua 'local INSTANCE_DETECTOR=4' 'SIMION highest-priority detector slot'
Assert-NotContains $lua 'function segment.instance_adjust' 'SIMION runtime PA-priority override'
Assert-NotContains $lua 'detector_plane' 'SIMION detector implementation'
Assert-NotContains $lua 'detector_hit_interpolated' 'SIMION detector implementation'
Assert-Contains $detector 'physical-body mode renders the selected canonical grounded detector' 'SIMION physical detector role'
Assert-Contains $detector '# local radius = var.radius' 'SIMION detector GEM radius'
Assert-Contains $detector '# local mmgu_xy = var.mmgu_xy' 'SIMION detector GEM xy cell'
Assert-Contains $detector '# local mmgu_z = var.mmgu_z' 'SIMION detector GEM z cell'
Assert-Contains $detector '# local absorber_thickness = var.absorber_thickness' 'SIMION detector GEM physical thickness'
Assert-Contains $acceleratorGem '# local shield_inner_width = electrode_width+2*insulation_gap' 'SIMION linked shield opening'
Assert-Contains $acceleratorGem "# local interface_port_enable = assert(var.interface_port_enable, 'interface_port_enable is required')" 'SIMION explicit interface-port topology'
Assert-Contains $acceleratorGem '# if interface_port_enable ~= 0 then' 'SIMION candidate interface-port switch'
Assert-Contains $acceleratorGem '$(interface_port_width_y),$(interface_port_height_z)' 'SIMION candidate interface-port dimensions'
Assert-Contains $acceleratorGem '# local ring_pitch = stage2_length/(ring_count+1)' 'SIMION equal accelerator ring pitch'
Assert-Contains $acceleratorGem '# for ring_index=1,ring_count do' 'SIMION parameterized accelerator ring loop'
Assert-Contains $acceleratorGem '$(mmgu_xy),$(mmgu_xy),$(mmgu_z), surface=none)' 'SIMION accelerator official ideal-grid PA surface mode'
Assert-NotContains $acceleratorGem 'surface=fractional' 'SIMION accelerator retired fractional surface mode'
Assert-Contains $acceleratorGem '$(electrode_width/2),$(electrode_width/2),$(stage1_length))' 'SIMION accelerator grid1 equal-endpoint zero-width sheet'
Assert-Contains $acceleratorGem '$(shield_inner_width/2),$(shield_inner_width/2),$(stage1_length+stage2_length))' 'SIMION accelerator grid2 equal-endpoint zero-width sheet'
Assert-Contains $acceleratorGem 'e($(3+ring_count)) { fill { within { box3D(' 'SIMION parameterized accelerator exit grid entity'
Assert-Contains $acceleratorGem 'e($(4+ring_count)) { fill {' 'SIMION parameterized accelerator shield electrode'
Assert-Contains $reflectronGem '$(var.mmgu_axial),$(var.mmgu_radial),$(var.mmgu_radial),surface=none)' 'SIMION reflectron official ideal-grid PA surface mode'
Assert-NotContains $reflectronGem 'surface=fractional' 'SIMION reflectron retired fractional surface mode'
Assert-Contains $comsol "interfacePort = struct('enabled',false)" 'COMSOL formal-default closed interface port'
Assert-Contains $comsol "add_block(geom1,'accelshieldPort'" 'COMSOL candidate interface-port cut'
Assert-Contains $comsol "cuts{end+1} = 'accelshieldPort'" 'COMSOL candidate port subtraction'
Assert-Contains $comsol "'z_accel_grid1',k,'accel_stage2_length',acceleratorRingCount+1" 'COMSOL two-zone accelerator ring positions'
Assert-Contains $flightTubeGem "assert(var.component, 'flight tube projection required')" 'SIMION frozen near-shield projection'
Assert-Contains $flightTubeGem '# for _, electrode in ipairs(component.electrodes) do' 'SIMION provider physical-to-native binding'
Assert-Contains $flightTubeGem 'box($(region.axial_mm[1]),$(region.radius_mm[1]),$(region.axial_mm[2]),$(region.radius_mm[2]))' 'SIMION exact resolved shield fragments'
Assert-Contains $flightTubeBuilder "assert(contract.physical_geometry, 'missing provider physical geometry')" 'SIMION field-free frozen geometry input'
Assert-Contains $reflectronGem "assert(var.component, 'reflectron projection required')" 'SIMION frozen reflectron projection'
Assert-Contains $reflectronGem 'e($(electrode.local_electrode_id))' 'SIMION native electrode bindings'
Assert-Contains $reflectronGem 'box($(region.axial_mm[1]),$(region.radius_mm[1]),$(region.axial_mm[2]),$(region.radius_mm[2]))' 'SIMION resolved rings, sheets and far shield'
Assert-Contains $reflectronBuilder "assert(contract.physical_geometry, 'missing provider physical geometry')" 'SIMION reflectron frozen geometry input'
Assert-NotContains $reflectronBuilder 'stage1_pitch' 'SIMION retired duplicate ring placement'
Assert-Contains $fly2 'Generated by analysis/sync_geometry_contract.py' 'SIMION GUI particle generator identity'
Assert-Contains $fly2 'standard_beam {' 'SIMION GUI particle definition'
Assert-Contains $fly2 'charge = 1' 'SIMION GUI particle charge'
Assert-Contains $deliveryBuilder '[string]$ContractPath' 'SIMION candidate resolved-contract option'
Assert-Contains $deliveryBuilder '[string]$BaselinePath' 'SIMION build baseline option'
Assert-Contains $deliveryBuilder '[string]$GeneratedTextDir' 'SIMION build generated-text option'
Assert-Contains $deliveryBuilder 'if ([string]::IsNullOrWhiteSpace($ContractPath)' 'SIMION explicit resolved-contract requirement'
Assert-Contains $deliveryBuilder '[switch]$DeferRunFinalization' 'SIMION integrated-run finalization deferral'
Assert-Contains $deliveryBuilder 'if (-not $DeferRunFinalization)' 'SIMION managed stage-only admission'
Assert-Contains $deliveryBuilder 'run_finalization_deferred=$true' 'SIMION stage-only summary identity'
# Detector coordinates are covered by pure resolved geometry / MATLAB loader behavior.
Assert-Contains $comsol 'contract = load_oatof_contract(contract_path);' 'COMSOL resolved-contract loader'
Assert-Contains $comsol 'options.ContractPath (1,1) string = ""' 'COMSOL candidate contract option'
Assert-Contains $comsol "assert(strlength(contractPath) > 0, 'oatof:MissingResolvedContract', ..." 'COMSOL explicit resolved contract requirement'
Assert-NotContains $comsol "contractPath = string(fullfile(projectRoot, 'config', 'resolved_geometry.json'));" 'COMSOL implicit project contract fallback'
Assert-Contains $comsol 'contract = load_oatof_contract(contractPath);' 'COMSOL candidate contract binding'
Assert-Contains $comsol 'result=oatof_execute_model("managed_two_zone_cpt",Label="OaTwoZoneN100", ...' 'COMSOL managed two-zone trace admission'
Assert-Contains $comsol 'oatof_execute_model("prepare_only", varargin{:})' 'COMSOL build-only named entry'
Assert-Contains $comsol 'char(options.OutputModelPath), char(contractPath)' 'COMSOL authoritative contract forwarding'
Assert-Contains $comsol "p.set('detector_radius', sprintf('%.12g[mm]', geometryMm.detector_radius)" 'COMSOL detector radius parameter'
Assert-Contains $comsol "p.set('E_mean_eV', sprintf('%.12g[V]', contract.validation_target.initial_energy_mean_ev)" 'COMSOL mean initial energy'
Assert-Contains $comsol "p.set('flight_tube_wall', sprintf('%.12g[mm]', geometryMm.flight_tube_wall)" 'COMSOL shield wall thickness'
Assert-Contains $comsol "assert(~isempty(contract_path), 'oatof_build_model_core requires a resolved contract path.');" 'COMSOL mandatory resolved contract'
Assert-Contains $comsol 'd2_mm = geometryMm.L_stage2;' 'COMSOL resolved stage2 geometry'
Assert-Contains $comsol 'reflectron_midgrid_voltage_v = voltageV.midgrid;' 'COMSOL resolved midgrid voltage'
Assert-Contains $comsol 'reflectron_backplate_voltage_v = voltageV.backplate;' 'COMSOL resolved backplate voltage'
Assert-NotContains $comsol 'd2_raw_mm =' 'COMSOL local stage2 rederivation'
Assert-Contains $comsol "p.set('L_refl', sprintf('%.12g[mm]', d1_mm+d2_mm)" 'COMSOL reflectron serialization precision'
Assert-Contains $comsol "if nargin < 9 || isempty(ring_thickness_mm)" 'COMSOL backplate-thickness default branch'
Assert-Contains $comsol "ring_thickness_mm = geometryMm.ring_thickness;" 'COMSOL backplate-thickness default'
Assert-Contains $comsol "if nargin < 12 || isempty(accel_bore_half_mm)" 'COMSOL accelerator-bore default branch'
Assert-Contains $comsol "accel_bore_half_mm = geometryMm.accelerator_bore_half;" 'COMSOL accelerator-bore default'
Assert-Contains $comsol "z0_bore = 'z_accel_origin-accel_repeller_thickness-accel_shield_back_extra-accel_shield_wall-endcap_gap';" 'COMSOL linked near bore face'
Assert-Contains $comsol "z1_bore = 'L_flight+L_refl+ring_thickness+shield_axial_gap';" 'COMSOL linked far bore face'
Assert-Contains $comsol "geom1.feature('flighttubewallO').set('h', [z1_bore '-(' z0_bore ')+2*flight_tube_wall']);" 'COMSOL two end-cap thicknesses'
Assert-Contains $comsol "Flight tube shield (grounded, one-piece shell with both ends closed -- encloses field-free tube + reflectron)" 'COMSOL authoritative closed shield'
Assert-Contains $comsol 'build_accelerator_grids(geom1,sheets)' 'COMSOL accelerator-grid component delegation'
Assert-Contains $comsol "'z',{'z_accel_grid1','z_accel_grid2'}" 'COMSOL accelerator exit-grid coordinate contract'
Assert-Contains $comsol "'width',{'2*(accel_shield_half-accel_ring_gap)','2*accel_shield_half'}" 'COMSOL accelerator exit-grid aperture contract'
Assert-Contains $ionGenerator 'center_xyz_mm: tuple[float, float, float]' 'SIMION ION parameterized source center'
Assert-Contains $ionGenerator 'zip(center_xyz_mm, half_width_xyz_mm)' 'SIMION ION independent Cartesian source extents'
Assert-Contains $deliveryBuilder 'Copy-ComponentFrozenIon' 'SIMION runtime consumes the prepared particle source'
Assert-Contains $comsol 'if nargin<1, mass_amu = contract.validation_target.mass_amu; end' 'COMSOL standard mass'
Assert-Contains $comsol "geom1.feature('detector').set('r', 'detector_radius')" 'COMSOL detector radius geometry'
Assert-Contains $comsol "geometryMm.detector_thickness" 'COMSOL detector thickness/position linkage'

Write-Output 'GEOMETRY_CONTRACT_STATUS=PASS'
Write-Output ("ACCELERATOR_AXIS_X_MM={0}" -f $axisX)
Write-Output ("DETECTOR_X_MM={0}" -f (-$axisX + $detectorOffsetX))
Write-Output ("DETECTOR_RADIUS_MM={0}" -f $contract.geometry_mm.detector_radius)
$derivationOutput | Write-Output
