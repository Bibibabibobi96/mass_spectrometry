from __future__ import annotations
import tempfile, unittest
import importlib.util
from pathlib import Path
import json
from msplatform.particle_release.release import generate_release_states, materialize_release
from msplatform.applications.oa_focus_flight import materialize_focus_source as materialize


def write_provider_plan(root: Path, local_exit_z_mm: float = 6.0) -> Path:
 plan=root/'plan.json';plan.write_text(json.dumps({'role':'orthogonal_accelerator_component_focus_pa_plan','numerical_domain':{'local_exit_z_mm':local_exit_z_mm},'layout':{'gap_1_mm':6.0,'gap_2_mm':30.6}}),encoding='utf-8');return plan

class SimionSourceTests(unittest.TestCase):
 def test_complete_projection_preserves_release_units_ids_and_bound_identities(self):
  self.assertIsNone(importlib.util.find_spec('msplatform.backends'))
  self.assertIsNone(importlib.util.find_spec('msplatform.workflows'))
  self.assertEqual(materialize.__module__, 'msplatform.applications.oa_focus_flight')
  self.assertFalse((Path(__file__).resolve().parents[4] / 'projects/orthogonal_accelerator').exists())
  self.assertEqual(materialize.__globals__['validate_materialized_release'].__module__, 'msplatform.particle_release.release')
  self.assertEqual(materialize.__globals__['project_focus_source'].__globals__['kinetic_energy_ev'].__module__, 'msplatform.contracts.particle_physics')
  self.assertEqual(materialize.__globals__['file_sha256'].__module__, 'msplatform.io.file_identity')
  import copy
  import hashlib
  import re

  project_root = (Path(__file__).resolve().parents[4] / "src/msplatform/components/orthogonal_accelerator")
  campaign = json.loads((project_root / 'config/two_zone_component_focus_campaign.json').read_text(encoding='utf-8'))
  spec = campaign['release_spec']
  spec['particle_count'] = 7
  spec['common_time_of_birth_s'] = 1.25e-6
  spec['sampling']['angular_full_width_deg'] = 20.0
  states = generate_release_states(spec)
  self.assertTrue(any(state['vx_m_s'] and state['vy_m_s'] for state in states))
  with tempfile.TemporaryDirectory() as directory:
   root = Path(directory)
   receipt, table, campaign_path, fly, lua = [root / name for name in ('release.json', 'release.parquet', 'campaign.json', 'input.fly2', 'states.lua')]
   release = materialize_release(spec, table, receipt)
   campaign_path.write_text(json.dumps(campaign), encoding='utf-8')
   provider = write_provider_plan(root)
   result = materialize(receipt, campaign_path, provider, fly, lua)
   projected = re.findall(r'\[(\d+)\]=\{([^}]+)\}', lua.read_text(encoding='ascii'))
   beams = re.findall(r'standard_beam \{(.*?)\}', fly.read_text(encoding='ascii'), re.DOTALL)
   self.assertEqual([int(identifier) for identifier, _ in projected], [state['particle_id'] for state in states])
   self.assertEqual(len(beams), len(states))
   for state, (_, fields), beam in zip(states, projected, beams, strict=True):
    actual = {key: float(value) for key, value in (field.split('=') for field in fields.split(','))}
    expected = dict(t=state['birth_time_s'] * 1e6, x=state['x_mm'], y=state['y_mm'],
                    z=state['z_mm'] + 6.0, vx=state['vx_m_s'] * 1e-3,
                    vy=state['vy_m_s'] * 1e-3, vz=state['vz_m_s'] * 1e-3)
    # The existing Lua state format intentionally uses 15 significant digits.
    for key, value in expected.items():
     self.assertEqual(actual[key], float(format(value, '.15g')))
    self.assertIn(f"tob = {expected['t']},", beam)
    self.assertIn(f"position = vector({expected['x']},{expected['y']},{expected['z']}),", beam)
    self.assertIn(f"direction = vector({state['vx_m_s']},{state['vy_m_s']},{state['vz_m_s']}),", beam)
    self.assertIn(f"mass = {state['mass_amu']},", beam)
    self.assertIn(f"charge = {state['charge_state']},", beam)
   for key, path in (('provider_plan_sha256', provider), ('release_receipt_sha256', receipt),
                     ('fly2_sha256', fly), ('source_states_sha256', lua)):
    self.assertEqual(result[key], hashlib.sha256(path.read_bytes()).hexdigest().upper())
   self.assertEqual(result['release_state_table_sha256'], hashlib.sha256(table.read_bytes()).hexdigest().upper())
   self.assertEqual(result['release_state_table_sha256'], release['state_table']['sha256'])
   self.assertEqual(result['provider_source_exit_interval_mm'], [30.6, 36.6])
   self.assertEqual(result['mapping'], campaign['simion_projection'])
   self.assertEqual(result['particle_count'], 7)
   changed = copy.deepcopy(campaign)
   changed['release_spec']['common_time_of_birth_s'] *= 2
   campaign_path.write_text(json.dumps(changed), encoding='utf-8')
   with self.assertRaisesRegex(ValueError, 'common release differs'):
    materialize(receipt, campaign_path, provider, fly, lua)
   campaign_path.write_text(json.dumps(campaign), encoding='utf-8')
   write_provider_plan(root, local_exit_z_mm=7.0)
   with self.assertRaisesRegex(ValueError, 'provider plan local exit differs'):
    materialize(receipt, campaign_path, provider, fly, lua)

 def test_projects_common_release_into_local_first_gap_frame(self):
  spec={'schema_version':2,'role':'repository_particle_release','frame_id':'orthogonal_accelerator_exit_origin_v1','particle_count':1,'mother_particle_count':1,'common_time_of_birth_s':0.0,'geometry':{'shape':'cylinder','center_mm':[0,0,33.6],'axis':'z','radius_mm':1,'height_mm':1},'species':{'species_kind': 'ion', 'mass_amu':100.,'charge_state':1},'sampling':{'strategy':'center_first_halton_cylinder_v1','kinetic_energy':{'center_ev':.001,'full_width_ev':0},'nominal_direction':[0,0,-1],'angular_full_width_deg':0}}
  campaign={'release_spec':spec,'simion_projection':{'source_frame':'orthogonal_accelerator_exit_origin_v1','workbench_mapping':'identity_xyz_with_local_exit_z_translation_v1','local_pa_span_mm':[64,64,64],'iob_origin_rule':'x_mirror_plane__negative_half_y__local_z_zero_v1','local_exit_z_mm':6,'focus_plane_padding_mm':6,'positive_z_enclosure_padding_mm':6,'semantics':'test'}}
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);receipt=root/'r.json';state=root/'s.parquet';materialize_release(spec,state,receipt);camp=root/'c.json';import json;camp.write_text(json.dumps(campaign));fly=root/'x.fly2';source_states=root/'component_focus.source_states.lua';out=materialize(receipt,camp,write_provider_plan(root),fly,source_states);self.assertEqual(out['particle_count'],1);self.assertIn('position = vector(0.0,0.0,39.6)',fly.read_text());self.assertIn('[1]={t=0,x=0,y=0,z=39.6',source_states.read_text());self.assertIn('source_states_sha256',out)

 def test_campaign_input_has_one_hundred_beams_and_cannot_be_the_iob_companion(self):
  project_root=(Path(__file__).resolve().parents[4] / "src/msplatform/components/orthogonal_accelerator")
  campaign=json.loads((project_root/"config"/"two_zone_component_focus_campaign.json").read_text(encoding="utf-8"))
  states=generate_release_states(campaign["release_spec"])
  self.assertEqual(len(states),100)
  span=campaign['simion_projection']['local_pa_span_mm'];origin=(-span[0]/2,-span[1]/2,0.0)
  for state in states:
   self.assertGreaterEqual(state['x_mm']-origin[0],0.0);self.assertLessEqual(state['x_mm']-origin[0],span[0])
   self.assertGreaterEqual(state['y_mm']-origin[1],0.0);self.assertLessEqual(state['y_mm']-origin[1],span[1])
   self.assertGreaterEqual(state['z_mm']+campaign['simion_projection']['local_exit_z_mm']-origin[2],0.0);self.assertLessEqual(state['z_mm']+campaign['simion_projection']['local_exit_z_mm']-origin[2],span[2])
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);receipt=root/'release_receipt.json';state=root/'release.parquet';fly=root/'component_focus_input.fly2';source_states=root/'component_focus.source_states.lua';campaign_path=root/'campaign.json'
   import subprocess, sys, shutil, copy
   if not shutil.which('pwsh'): self.skipTest('PowerShell 7 required')
   materialize_release(campaign['release_spec'],state,receipt)
   projection=root/'resolved projection.json';projection.write_text(json.dumps(campaign['simion_projection']),encoding='utf-8')
   template=copy.deepcopy(campaign);template['simion_projection']['local_exit_z_mm']=999.0
   campaign_path.write_text(json.dumps(template),encoding='utf-8')
   write_provider_plan(root,campaign['simion_projection']['local_exit_z_mm']).replace(root/'component_focus_pa_plan.json')
   harness=root/'capture_source.ps1'
   harness.write_text(r"""param($Repo,$Root,$Python)
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
$source=Join-Path $Repo 'src/msplatform/applications/resources/component_focus_flight_action.ps1'
$ast=[Management.Automation.Language.Parser]::ParseFile($source,[ref]$null,[ref]$null)
$calls=@($ast.FindAll({param($n)$n-is[Management.Automation.Language.CommandAst]-and$n.GetCommandName()-eq'Invoke-FocusFrozenPython'-and
 @($n.CommandElements|Where-Object{$_-is[Management.Automation.Language.StringConstantExpressionAst]-and$_.Value-eq'msplatform.applications.oa_focus_flight'}).Count},$true))
if($calls.Count-ne1){throw 'Expected one actual frozen source call'}
$inputs=$Root;$releaseReceipt=Join-Path $Root 'release_receipt.json';$runCampaign=Join-Path $Root 'campaign.json'
$projectionPath=Join-Path $Root 'resolved projection.json';$fly=Join-Path $Root 'component_focus_input.fly2'
$sourceStates=Join-Path $Root 'component_focus.source_states.lua';$sourceReceipt=Join-Path $Root 'projection_receipt.json'
$focusPython=@{code_root=(Join-Path $Root 'frozen code');origins_path=(Join-Path $Root 'origins.json')}
function Invoke-FocusFrozenPython {param($Python,$CodeRoot,$OriginsPath,$Module,[string[]]$Arguments)
 @{module=$Module;arguments=$Arguments;code_root=$CodeRoot;origins=$OriginsPath;python=$Python}|ConvertTo-Json -Depth 20 -Compress
}
Invoke-Expression $calls[0].Extent.Text
$nativeFly=$ast.Find({param($n)$n-is[Management.Automation.Language.FunctionDefinitionAst]-and$n.Name-eq'Invoke-OaFocusNativeFly'},$true)
if($null-eq$nativeFly){throw 'Missing the native Fly command owner'}
Invoke-Expression $nativeFly.Extent.Text
function ConvertTo-GateProcessArgument {param($Path) $Path}
function Invoke-ResourceBudgetedProcess {
 param($Limits,$RunDir,$UsagePath,$FilePath,[string[]]$ArgumentList,$WorkingDirectory,
       $RedirectStandardOutput,$RedirectStandardError,$Environment,[switch]$RequireImmutableInputDrain,
       $ProcessObservationMetadata,[scriptblock]$OnStartFailure)
 $marker=Join-Path $Root 'fly-writer-active'
 if(-not(Test-Path -LiteralPath $marker -PathType Leaf)){throw 'Fly start was not recorded before the external call'}
 $script:launch=@{executable=$FilePath;arguments=$ArgumentList;events=$Environment.MSPLATFORM_OA_FOCUS_EVENTS_WIRE;
                    immutable_drain=$RequireImmutableInputDrain.IsPresent}
 if($script:mode-eq'no_start'){& $OnStartFailure;throw 'inert OS start failure'}
 if($script:mode-ne'no_stop'){
   $sample=@{ancestry_complete=$true;active_process_ids=@();unknown_ancestry_process_ids=@()}
   $start=@{identity_status='known';actual_image_status='known';actual_image_path=$FilePath;requested_executable=$FilePath;
       operation=$ProcessObservationMetadata;root_process_id=101;root_process_started_at_utc_ticks=200}
   $stop=@{wait_phase='immutable_drain_confirmed_empty';wait_reason='confirmed_empty';root_exit_confirmed=$true;
       sample=$sample;root_process_id=101;root_process_started_at_utc_ticks=200}
   if($script:mode-eq'wrong_stop'){$stop.root_process_started_at_utc_ticks=201}
   @{process_start=$start;last_process_observation=$stop}|ConvertTo-Json -Depth 20|Set-Content -LiteralPath $UsagePath -Encoding utf8
 }
 @{root_process_id=101;root_process_started_at_utc_ticks=200;resource_budget_exceeded=$false;
   exit_code=[int]($script:mode-eq'nonzero')}
}
$cases=@{}
foreach($mode in @('success','nonzero','no_start','no_stop','wrong_stop')){
 $script:mode=$mode
 $errorText=$null
 try {
   Invoke-OaFocusNativeFly -SimionExe (Join-Path $Root 'simion.exe') -Solver $Root -RunDir $Root -Logs $Root -RunId 'inert' -TrajectoryQuality 7 -Fly $fly -Iob (Join-Path $Root 'component_focus.iob') -EventsWire (Join-Path $Root 'events.csv')
 } catch {$errorText=$_.Exception.Message}
 $marker=Join-Path $Root 'fly-writer-active'
 $cases[$script:mode]=@{error=$errorText;marker=(Test-Path -LiteralPath $marker)}
 [IO.File]::Delete($marker)
 [IO.File]::Delete((Join-Path $Root 'focus_fly_process.json'))
}
$script:launch.cases=$cases
$script:launch|ConvertTo-Json -Depth 8 -Compress
""",encoding='utf-8')
   repo=project_root.parents[3]
   (root/'simion.exe').write_bytes(b'INERT; NEVER EXECUTED')
   selected=subprocess.run([shutil.which('pwsh'),'-NoProfile','-File',str(harness),str(repo),str(root),sys.executable],cwd=root,capture_output=True,text=True,encoding='utf-8',timeout=30)
   self.assertEqual(selected.returncode,0,selected.stdout+selected.stderr)
   call,launch=(json.loads(line) for line in selected.stdout.splitlines())
   self.assertEqual(Path(launch['executable']),root/'simion.exe')
   self.assertEqual(launch['arguments'],['--nogui','--noprompt','fly','--trajectory-quality','7',
     '--particles',str(fly),'--programs','1','--retain-trajectories','0',str(root/'component_focus.iob')])
   self.assertTrue(launch['immutable_drain'])
   self.assertEqual(launch['events'],str(root/'events.csv'))
   self.assertEqual(launch['cases'],{
     'success': {'error': None, 'marker': False},
     'nonzero': {'error': 'SIMION flight failed', 'marker': False},
     'no_start': {'error': 'inert OS start failure', 'marker': False},
     'no_stop': {'error': 'Focus Fly process receipt is missing', 'marker': True},
     'wrong_stop': {'error': 'Focus Fly native process stop is unverified', 'marker': True},
   })
   self.assertEqual(call['module'],'msplatform.applications.oa_focus_flight')
   self.assertEqual(call['arguments'],['--release-receipt',str(receipt),'--campaign',str(campaign_path),'--provider-plan',str(root/'component_focus_pa_plan.json'),'--resolved-projection',str(projection),'--fly2',str(fly),'--source-states',str(source_states),'--receipt',str(root/'projection_receipt.json')])
   self.assertEqual(call['code_root'],str(root/'frozen code'))
   actual=subprocess.run([sys.executable,'-m',call['module'],*call['arguments']],cwd=repo,capture_output=True,text=True,encoding='utf-8',timeout=30)
   self.assertEqual(actual.returncode,0,actual.stdout+actual.stderr)
   self.assertEqual(json.loads((root/'projection_receipt.json').read_text())['particle_count'],100)
   self.assertEqual(fly.read_text(encoding='ascii').count('standard_beam {'),100)
   self.assertEqual(source_states.read_text(encoding='ascii').count(']={t='),100)
  runner=(project_root.parents[3]/'src/msplatform/applications/resources'/'component_focus_flight_action.ps1').read_text(encoding='utf-8')
  builder=(project_root.parents[3]/'src/msplatform/adapters/simion/resources'/'build_component_focus_iob.lua').read_text(encoding='utf-8')
  self.assertIn("component_focus_input.fly2",runner)
  self.assertIn("cp(fly,output:gsub('%.iob$','.fly2'))",builder)
  self.assertIn("origin_x,origin_y,origin_z",builder)
  self.assertIn("[Parameter(Mandatory)][string]$PABuildRunPath",runner)
  self.assertIn("[Parameter(Mandatory)][string]$ReleaseSpecPath",runner)
  self.assertIn("$campaignTemplate=Join-Path $inputs 'campaign_template.json'",runner)
  self.assertIn("Copy-VerifiedRunInput (Resolve-Path -LiteralPath $ReleaseSpecPath).Path $releaseSpec",runner)
  self.assertIn("$c.release_spec=(Get-Content -Raw $releaseSpec|ConvertFrom-Json)",runner)
  self.assertIn("component_focus_pa_result.json",runner)
  self.assertIn("[Parameter(Mandatory)][string]$RuntimeControllerPath",runner)
  self.assertIn("$expectedRuntimeNames=@(0..$electrodeCount",runner)
  self.assertIn("Flight refuses a controller inside the published cache generation",runner)
  self.assertIn("Private runtime family inventory differs from the provider electrode namespace",runner)
  self.assertIn("published_standalone_responses__shared_private_native_fast_adjust_family",runner)
  self.assertIn("oa_focus_action_publication",runner)
  self.assertNotIn('Complete-FailedRun',runner)
  self.assertNotIn('New-RunPackage',runner)

 def test_mr_component_release_uses_local_y_drift_and_not_nominal_negative_z_direction(self):
  repo=Path(__file__).resolve().parents[4]
  spec=json.loads((repo/'src/msplatform/components/multi_reflection_tof/config/accelerator_component_release_n100.json').read_text(encoding='utf-8'))
  self.assertEqual(spec['frame_id'],'orthogonal_accelerator_exit_origin_v1')
  self.assertEqual(spec['geometry'],{'shape':'cylinder','center_mm':[0.0,0.0,32.0],'axis':'y','radius_mm':0.5,'height_mm':1.0})
  self.assertEqual(spec['sampling']['nominal_direction'],[0.0,1.0,0.0])
  self.assertEqual(spec['sampling']['angular_full_width_deg'],0.0)
  self.assertAlmostEqual(spec['sampling']['kinetic_energy']['center_ev'],4.961131691875479)
  state=generate_release_states(spec)[0]
  self.assertGreater(state['vy_m_s'],0.0)
  self.assertEqual(state['vz_m_s'],0.0)

 def test_fly2_retains_each_common_particle_energy(self):
  repo=Path(__file__).resolve().parents[4]
  spec=json.loads((repo/'src/msplatform/components/multi_reflection_tof/config/accelerator_component_release_n100.json').read_text(encoding='utf-8'))
  campaign={'release_spec':spec,'simion_projection':{'source_frame':'orthogonal_accelerator_exit_origin_v1','workbench_mapping':'identity_xyz_with_local_exit_z_translation_v1','local_pa_span_mm':[44.5,24.5,50.0],'iob_origin_rule':'x_mirror_plane__negative_half_y__local_z_zero_v1','local_exit_z_mm':6,'focus_plane_padding_mm':6,'positive_z_enclosure_padding_mm':6,'semantics':'test'}}
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);receipt=root/'r.json';state=root/'s.parquet';campaign_path=root/'c.json';fly=root/'x.fly2';source_states=root/'states.lua'
   materialize_release(spec,state,receipt);campaign_path.write_text(json.dumps(campaign),encoding='utf-8')
   materialize(receipt,campaign_path,write_provider_plan(root,6.0),fly,source_states)
   fly_text=fly.read_text(encoding='ascii')
   self.assertIn('ke = 4.961131691875479',fly_text)
   self.assertIn('ke = 4.925417406161194',fly_text)

 def test_rejects_exit_adjacent_source_that_is_not_in_first_gap(self):
  spec={'schema_version':2,'role':'repository_particle_release','frame_id':'orthogonal_accelerator_exit_origin_v1','particle_count':1,'mother_particle_count':1,'common_time_of_birth_s':0.0,'geometry':{'shape':'cylinder','center_mm':[0,0,3],'axis':'z','radius_mm':1,'height_mm':1},'species':{'species_kind': 'ion', 'mass_amu':100.,'charge_state':1},'sampling':{'strategy':'center_first_halton_cylinder_v1','kinetic_energy':{'center_ev':.001,'full_width_ev':0},'nominal_direction':[0,0,-1],'angular_full_width_deg':0}}
  campaign={'release_spec':spec,'simion_projection':{'source_frame':'orthogonal_accelerator_exit_origin_v1','workbench_mapping':'identity_xyz_with_local_exit_z_translation_v1','local_pa_span_mm':[64,64,64],'iob_origin_rule':'x_mirror_plane__negative_half_y__local_z_zero_v1','local_exit_z_mm':6,'focus_plane_padding_mm':6,'positive_z_enclosure_padding_mm':6,'semantics':'test'}}
  with tempfile.TemporaryDirectory() as d:
   root=Path(d);receipt=root/'r.json';state=root/'s.parquet';campaign_path=root/'c.json';fly=root/'x.fly2';source_states=root/'states.lua';materialize_release(spec,state,receipt);campaign_path.write_text(json.dumps(campaign),encoding='utf-8')
   with self.assertRaisesRegex(ValueError,'first acceleration gap'):
    materialize(receipt,campaign_path,write_provider_plan(root),fly,source_states)

if __name__=='__main__':unittest.main()
