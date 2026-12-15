"""Current SIMION mass-filter application with existing engine ABI; no vendor launch."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from msplatform.applications import rf_transport as app
from msplatform.inputs.rf_transport import RFInterfaceTransportRequest, RFMassFilterRequest
from msplatform.io.manifest_records import file_record
from tests.contracts import test_rf_transport_requests as routes
from tests.components.rf_multipole_ion_optics.analysis import test_frozen_particle_policy_package as frozen

REPO = Path(__file__).resolve().parents[4]
PACKAGE = REPO/'src/msplatform'
WORKER = PACKAGE/'applications/resources/rf_mass_filter_simion_stage.ps1'
ENGINE = PACKAGE/'adapters/simion/resources/simion_execution.ps1'


INVALID_DEFAULTS = (
    ('baseline_rf_steps_per_period', 40.6),
    ('baseline_rf_steps_per_period', 2),
    ('baseline_rf_steps_per_period', [40]),
    ('trajectory_quality', True),
    ('trajectory_quality', '10'),
    ('trajectory_quality', 2**31),
)
VALID_DEFAULTS = dict(baseline_rf_steps_per_period=40, trajectory_quality=10)


class QuadrupoleNumericsPreflightTests(unittest.TestCase):
    def test_both_public_requests_refuse_invalid_defaults_before_launch(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'numerics.json'
            interface = RFInterfaceTransportRequest(
                solver='simion', scientific_mode=path, interface_contract=path, particle_table=path,
                particle_bundle_metadata=path, source_family=path, particle_distribution=path,
                solver_numerics_contract=path, operating_point='official_100amu_2eV',
                layout_template_reference=path,
            )
            mass_filter = RFMassFilterRequest('simion', path, path, path)
            for execute, request in ((app.execute_interface_transport, interface),
                                     (app.execute_mass_filter, mass_filter)):
                for name, value in INVALID_DEFAULTS:
                    with self.subTest(entry=execute.__name__, field=name, value=value):
                        path.write_text(json.dumps({**VALID_DEFAULTS, name: value}), encoding='utf-8')
                        with (patch.object(app, '_stage_policy') as stage,
                              patch.object(app, 'run_managed_stage') as owner,
                              self.assertRaisesRegex(ValueError, name)):
                            execute(request, context=Mock(spec=app.ExecutionContext),
                                    artifact_store=Mock(spec=app.ArtifactStore),
                                    run_id='20261203_120001__test__python__rf-numerics')
                        stage.assert_not_called()
                        owner.assert_not_called()


def literal(value):
    return "'"+str(value).replace("'", "''")+"'"


@unittest.skipUnless(shutil.which('pwsh'), 'PowerShell7 required')
class MassFilterSimionWorkerTests(unittest.TestCase):
    def test_actual_stage_config_assignments_omit_unused_directory_metadata(self):
        script=r'''
param($Resource,$NativeDirectory)
$ErrorActionPreference='Stop'
$tokens=$null;$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($Resource,[ref]$tokens,[ref]$errors)
if($errors.Count){throw 'Stage syntax invalid'}
$assignments=@($ast.FindAll({param($n) $n-is[Management.Automation.Language.AssignmentStatementAst]-and
 $n.Left-is[Management.Automation.Language.VariableExpressionAst]-and$n.Left.VariablePath.UserPath-eq'runConfig'-and
 $n.Right.Extent.Text.Contains('schema_version')},$true))
if($assignments.Count-ne1){throw 'Stage configuration assignment is ambiguous'}
$assignment=$assignments[0]
foreach($v in $assignment.Right.FindAll({param($n)$n-is[Management.Automation.Language.VariableExpressionAst]},$true)){
 if($v.VariablePath.UserPath-notin@('true','false','null')){Set-Variable -Name $v.VariablePath.UserPath -Value 'inert'}
}
$RunDirectory=$NativeDirectory;$runDir='original-parent';$resultDir='original-results';$expectedParticles=100;$Exploration=$false
$coreConfig=@{rf_steps_per_period=40;trajectory_quality=10;rf_peak_v=20;dc_amplitude_v=1;frequency_hz=1100000;waveform='sine';parent_resolved_design_sha256=('a'*64)}
$numericalContract=@{baseline_rf_steps_per_period=40};$batchPlanDocument=@{batch_count=1};$template=@{placeholder_pa0='original-pa0'}
$templateProfile=@{product_id='original-product';producer_run_id='original-source';reference_sha256='original-ref';run_manifest=@{sha256='original-manifest'};bundle=@{iob=@{sha256='original-iob'};con=@{sha256='original-con'}}}
function Get-RunFileSha256 {param($Path) 'original-hash'}
function Get-RfSimionNumericsQualification {param($SolverNumerics,$RfStepsPerPeriod,$TrajectoryQuality,$Exploration) 'original-qualification'}
Invoke-Expression $assignment.Extent.Text
if($runConfig.Contains('candidate_dir')){throw 'Unused retired directory metadata was emitted'}
$runConfig|ConvertTo-Json -Depth 20 -Compress
'''
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);program=root/'config.ps1';program.write_text(script)
            for stage in (WORKER, PACKAGE/'applications/resources/rf_interface_simion_stage.ps1'):
                result=subprocess.run(['pwsh','-NoProfile','-NonInteractive','-File',str(program),str(stage),str(root)],
                    cwd=root, capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=30)
                self.assertEqual(result.returncode,0,result.stdout+result.stderr)
                value=json.loads(result.stdout)
                self.assertNotIn('candidate_dir',value)
                self.assertEqual(value['run_dir'],'original-parent')
                self.assertEqual(value['output_dir'],'original-results')
                self.assertEqual((value['rf_steps_per_period'],value['trajectory_quality'],value['frequency_hz']),(40,10,1100000))
                original=stage.read_text(encoding='utf-8-sig')
                marker='output_dir = $resultDir' if stage == WORKER else 'output_dir=$resultDir'
                self.assertEqual(original.count(marker),1)
                obsolete=root/'obsolete-stage.ps1'
                obsolete.write_text(original.replace(marker,'candidate_dir=$RunDirectory;'+marker),encoding='utf-8')
                rejected=subprocess.run(['pwsh','-NoProfile','-NonInteractive','-File',str(program),str(obsolete),str(root)],
                    cwd=root, capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=30)
                self.assertNotEqual(rejected.returncode,0)
                self.assertIn('Unused retired directory metadata was emitted',rejected.stderr)

    def test_shared_native_numerical_defaults_and_qualification(self):
        command = """
$ErrorActionPreference='Stop'
. HELPER
$cases=ConvertFrom-Json CASES
foreach($case in $cases){
  foreach($qualify in @($false,$true)){
    $rejected=$false
    try {
      if($qualify){
        $null=Get-RfSimionNumericsQualification -SolverNumerics $case.document -RfStepsPerPeriod 40 -TrajectoryQuality 10 -Exploration $true
      } else {
        $null=Get-RfSimionNumericalDefaults -SolverNumerics $case.document
      }
    } catch { if($_.Exception.Message -notlike ('*'+$case.field+'*')){throw};$rejected=$true }
    if(-not $rejected){throw "Accepted invalid default: $($case.field)"}
  }
}
$valid=ConvertFrom-Json VALID
$defaults=Get-RfSimionNumericalDefaults -SolverNumerics $valid
@{defaults=$defaults;registered=(Get-RfSimionNumericsQualification -SolverNumerics $valid -RfStepsPerPeriod 40 -TrajectoryQuality 10);
  override=(Get-RfSimionNumericsQualification -SolverNumerics $valid -RfStepsPerPeriod 80 -TrajectoryQuality 4)} |
  ConvertTo-Json -Compress
""".replace('HELPER', literal(PACKAGE/'applications/resources/rf_simion_run_inputs.ps1')).replace(
            'CASES', literal(json.dumps([dict(field=name, document={**VALID_DEFAULTS, name: value})
                                         for name, value in INVALID_DEFAULTS]))).replace(
            'VALID', literal(json.dumps(VALID_DEFAULTS)))
        result = subprocess.run(['pwsh','-NoProfile','-NonInteractive','-Command', command],
                                cwd=REPO, capture_output=True, text=True, encoding='utf-8', timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        self.assertEqual(json.loads(result.stdout), dict(defaults=dict(rf_steps_per_period=40, trajectory_quality=10),
                          registered='registered', override='exploration_unqualified'))

    def test_actual_existing_fly_abi_and_invalid_numerics(self):
        command="""$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
. ENGINE
$p=@{Name='original-batch';SimionExe='inert-simion.exe';RunDirectory='private-native';IobPath='actual.iob';Fly2Path='actual.fly2';RunConfigLua='actual.lua';IobReport='inspection.txt';LogDir='logs';TrajectoryQuality=10;RfStepsPerPeriod=40;RfDriveKernelPath='rf_drive.lua'}
$r=New-RfSimionFlyProcessSpecification @p
$rejected=0;foreach($field in @('TrajectoryQuality','RfStepsPerPeriod')){$copy=$p.Clone();$copy[$field]=0;try{$null=New-RfSimionFlyProcessSpecification @copy;throw 'invalid numerics accepted'}catch{if($_.Exception.Message-cne'SIMION launch numerics must be positive.'){throw};$rejected++}}
$old=$p.Clone();$old.Remove('RunDirectory');$old.CandidateDir='retired-directory';$oldRejected=$false
try{$null=New-RfSimionFlyProcessSpecification @old}catch{if($_.Exception.Message-notlike'*CandidateDir*'){throw};$oldRejected=$true}
if(-not$oldRejected){throw 'Retired directory parameter unexpectedly accepted'}
@{spec=$r;rejected=$rejected;old_rejected=$oldRejected}|ConvertTo-Json -Depth 10 -Compress
""".replace('ENGINE',literal(ENGINE))
        result=subprocess.run(['pwsh','-NoProfile','-NonInteractive','-Command',command],cwd=REPO,
            capture_output=True,text=True,encoding='utf-8',timeout=15)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        value=json.loads(result.stdout);self.assertEqual(value['rejected'],2)
        self.assertTrue(value['old_rejected'])
        spec=value['spec'];self.assertEqual(spec['file_path'],'inert-simion.exe')
        self.assertEqual(spec['working_directory'],'private-native')
        self.assertEqual(spec['argument_list'],['--nogui','--noprompt','fly','--trajectory-quality','10',
            '--particles','actual.fly2','--programs','1','--retain-trajectories','0','--adjustable',
            'transport_rf_steps_per_period=40','actual.iob'])
        self.assertEqual(spec['environment'],dict(MULTIPOLE_SIMION_RUN_CONFIG_LUA='actual.lua',
            MULTIPOLE_SIMION_RF_DRIVE_KERNEL_LUA='rf_drive.lua',RFQUAD_SIMION_REFERENCE_REPORT='inspection.txt',
            RFQUAD_SIMION_REFERENCE_IOB='actual.iob'))

    def test_public_typed_source_guards_current_worker_and_explicit_python(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            store,reference,context,stage=routes.RFTransportRequestTests().fixture(root)
            source=root/'source.ion';source.write_text('inert source',encoding='utf-8')
            numerics=PACKAGE/'components/rf_multipole/variants/quadrupole/config/simion_solver_numerics.json'
            request=RFMassFilterRequest('simion',source,numerics,reference)
            before={p:p.read_bytes() for p in (store.root/'assets/native_stage').rglob('*') if p.is_file()}
            with patch.object(app,'_stage_policy',return_value=stage), \
                    patch.object(app,'run_managed_stage',return_value={'status':'inert-admitted'}) as owner:
                app.execute_mass_filter(request,context=context,artifact_store=store,
                    simion_exe=Path('inert-simion.exe'),run_id='20261203_120001__test__python__mass-filter-simion')
            args=owner.call_args.kwargs;action=args['action'].keywords
            self.assertEqual(action['script'],WORKER)
            from msplatform.applications.rf_transport import _project_options
            options = action['arguments']
            self.assertIs(options['PythonExe'], context.python_executable)
            self.assertEqual(options['RunId'], '20261203_120001__test__python__mass-filter-simion')
            self.assertEqual(_project_options(options)[-2:], ['-PythonExe', str(context.python_executable)])
            self.assertIn(reference,action['input_paths'])
            self.assertIn(ENGINE,action['input_paths'])
            self.assertIn(file_record(ENGINE,'required_evidence'),args['commitment_inputs'])
            self.assertEqual(before,{p:p.read_bytes() for p in before})

    def test_actual_worker_package_contains_current_application_and_engine_and_refuses_tamper(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);inputs=root/'inputs';inputs.mkdir()
            project=PACKAGE/'components/rf_multipole'
            code="$ErrorActionPreference='Stop';Set-StrictMode -Version Latest\n"
            code+='. '+literal(PACKAGE/'execution/resources/run_artifact_support.ps1')+'\n'
            code+='. '+literal(PACKAGE/'execution/resources/frozen_python_package.ps1')+'\n'
            code+='$repoRoot='+literal(REPO)+';$packageRoot='+literal(PACKAGE)+';$projectRoot='+literal(project)+';$python='+literal(sys.executable)+';$inputDir='+literal(inputs)+'\n'
            code+="$frozenInterface=Join-Path $inputDir 'interface.json';$frozenNumericalContract=Join-Path $inputDir 'numerics.json';$SolverNumericsContractPath="+literal(project/'variants/quadrupole/config/simion_solver_numerics.json')+'\n'
            code+=frozen._mass_analysis_setup(WORKER)+'\n'
            required=['src/msplatform/applications/resources/rf_mass_filter_simion_stage.ps1',
                'src/msplatform/adapters/simion/resources/simion_execution.ps1',
                'src/msplatform/adapters/simion/resources/simion_field_checkpoint_support.ps1',
                'src/msplatform/applications/resources/rf_simion_run_inputs.ps1',
                'src/msplatform/adapters/simion/resources/rf_run_config.ps1']
            for relative in required:
                code+="$null=Get-FrozenPythonPackageFile -Package $frozenAnalysisPackage -RelativePath "+literal(relative)+'\n'
            code+="$obsolete='src/msplatform/adapters/simion/resources/simion_layout_template_support.ps1';"\
                "if(@($frozenAnalysisPackage.files | Where-Object { $_.relative_path.Replace('\\','/') -ceq $obsolete }).Count -ne 0)"\
                "{throw 'retired adapter layout resource unexpectedly frozen'}\n"
            code+="$p=Get-FrozenPythonPackageFile -Package $frozenAnalysisPackage -RelativePath 'src/msplatform/adapters/simion/resources/simion_execution.ps1';[IO.File]::AppendAllText($p,'tamper');$blocked=$false;try{Assert-FrozenPythonPackage -Package $frozenAnalysisPackage}catch{$blocked=$true};if(-not$blocked){throw 'tampered engine package accepted'};Write-Output 'CURRENT_SIMION_PACKAGE=PASS'\n"
            script=root/'probe.ps1';script.write_text(code,encoding='utf-8')
            result=subprocess.run(['pwsh','-NoProfile','-NonInteractive','-File',str(script)],cwd=root,
                capture_output=True,text=True,encoding='utf-8',timeout=90)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertIn('CURRENT_SIMION_PACKAGE=PASS',result.stdout)

    def test_retired_resource_is_physically_absent(self):
        old=PACKAGE/'workflows/resources/run_mass_filter_simion.ps1';self.assertFalse(old.exists())
        with tempfile.TemporaryDirectory() as directory:
            result=subprocess.run(['pwsh','-NoProfile','-NonInteractive','-File',str(old)],cwd=directory,
                capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=15)
            self.assertNotEqual(result.returncode,0)
