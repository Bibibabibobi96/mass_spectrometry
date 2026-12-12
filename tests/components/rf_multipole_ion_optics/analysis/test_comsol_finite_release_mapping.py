"""Portable software custody check for the finite COMSOL mapping."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[4]


@unittest.skipUnless(shutil.which('pwsh'), 'PowerShell required for native-worker closeout')
class ComsolFiniteReleaseMappingTests(unittest.TestCase):
    def test_current_frozen_source_and_private_matlab_projection_use_exact_typed_mapping(self):
        import json
        import os

        from msplatform.io.comsol_finite_observations import RELEASE_MAPPING_FORMAT, publish_release_mapping_wire
        from msplatform.io.manifest_records import file_record
        from tests.components.rf_multipole_ion_optics.analysis.test_comsol_analysis_recovery import parent_fixture, write

        worker = REPO/'src/msplatform/applications/resources/run_finite_3d_transport.ps1'
        script = r"""
param($Repo,$Python,$Manifest)
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
$OutputEncoding=[Console]::OutputEncoding
$env:PYTHONIOENCODING='utf-8'
. (Join-Path $Repo 'src/msplatform/execution/resources/run_artifact_support.ps1')
$ast=[Management.Automation.Language.Parser]::ParseFile((Join-Path $Repo 'src/msplatform/applications/resources/run_finite_3d_transport.ps1'),[ref]$null,[ref]$null)
$function=$ast.Find({param($n)$n-is[Management.Automation.Language.FunctionDefinitionAst]-and$n.Name-ceq'Get-FiniteComsolAnalysisSource'},$true)
Invoke-Expression $function.Extent.Text
Get-FiniteComsolAnalysisSource -ManifestPath $Manifest -Python $Python -RepoRoot $Repo -ReextractFromModel|ConvertTo-Json -Depth 100 -Compress
"""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run, manifest = parent_fixture(root, fault='raw_saved')
            cfg = run/'run_config.json'
            cfg_data = json.loads(cfg.read_bytes())
            cfg_data['parameters']['release_mapping_format'] = RELEASE_MAPPING_FORMAT
            write(cfg, cfg_data)
            report = run/'logs/comsol_finite_3d_transport.txt'
            report.write_text(report.read_text().replace('STATUS=FAIL', 'RELEASE_MAPPING_WIRE=complete_cohort_v1\nSTATUS=FAIL'))
            legacy = run/'results/release_source_mapping.json'
            typed = legacy.with_suffix('.parquet')
            # Real MATLAB jsonencode uses scalar fields for the one-particle case.
            write(legacy, dict(native_scope='complete_cohort', native_order=1, source_ids=17,
                               source_birth_s=0, source_weight=None, release_group_count=1))
            publish_release_mapping_wire(legacy, typed)
            legacy.unlink()
            parent = json.loads(manifest.read_bytes())
            parent.update(run_config=file_record(cfg), outputs=[file_record(path) for path in
                          list((run/'results').iterdir())+[report]])
            write(manifest, parent)
            ps = root/'admit.ps1'
            ps.write_text(script, encoding='utf-8')
            command = ['pwsh', '-NoProfile', '-File', str(ps), str(REPO), sys.executable, str(manifest)]
            outcome = subprocess.run(command, cwd=REPO, capture_output=True, text=True, encoding='utf-8', timeout=30)
            self.assertEqual(outcome.returncode, 0, outcome.stdout + outcome.stderr)
            binding_record = json.loads(outcome.stdout)['exports']['mapping']
            self.assertEqual(binding_record, {**file_record(typed), 'format': RELEASE_MAPPING_FORMAT})

            def freeze(name, value):
                path = root/f'{name}.json'
                write(path, value)
                return path
            design = dict(role='multipole_resolved_design_do_not_edit', resolved_sha256='FROZEN',
                particle_source=dict(charge_state=1), axial_drive=dict(topology='none'),
                drive=dict(waveform='cosine', frequency_Hz=123, phase_rad=.7),
                geometry_mm=dict(rod_z_min=2, rod_z_max=8, enclosure=dict(model='bare'),
                    numerical_domain=dict(working_region_radius_mm=3),
                    observations=dict(release_plane_z_mm=1, handoff_plane_z_mm=9, census_plane_z_mm=10, acceptance_radius_mm=4),
                    enclosure_layout=dict(ports={name:dict(center_mm=[0, 0, z],
                        cross_section=dict(shape='open_rod_envelope', inscribed_radius_mm=5))
                        for name,z in [('mechanical_entrance', 2), ('mechanical_exit', 8)]})))
            numerics = dict(role='multipole_comsol_solver_numerics',
                            trajectory=dict(rf_steps_per_period=80, maximum_global_time_us=8))
            metadata = dict(role='multipole_canonical_particle_source_metadata',
                            parent_resolved_design_sha256='FROZEN', particle_count=1, mass_amu=100, charge_state=1)
            binding = freeze('binding', dict(mapping_path=str(typed), mapping_sha256=binding_record['sha256'],
                mapping_format=binding_record['format'], resolved_path=str(freeze('design', design)),
                numerics_path=str(freeze('numerics', numerics)), source_metadata_path=str(freeze('metadata', metadata)),
                outputs={}, model_path='model-authority', source_path='source-authority'))
            private_request, matlab_wire = root/'request.json', root/'mapping.json'
            source = worker.read_text(encoding='utf-8').split('  $projection=@"\n', 1)[1].split('\n"@', 1)[0]
            args = [sys.executable, '-B', '-c', source, str(binding), str(private_request), str(matlab_wire)]
            options = dict(capture_output=True, text=True,
                           env={**os.environ, 'PYTHONPATH': str(REPO/'src')})
            outcome = subprocess.run(args, cwd=REPO, timeout=20, **options)
            self.assertEqual(outcome.returncode, 0, outcome.stdout + outcome.stderr)
            self.assertEqual(json.loads(matlab_wire.read_bytes()),
                dict(native_scope='complete_cohort', native_order=[1], source_ids=[17],
                     source_birth_s=[0.0], source_weight=[None], release_group_count=1))
            context = json.loads(private_request.read_bytes())['context']
            self.assertEqual((context['native_order'],context['source_ids'],context['source_birth_s']), ([1],[17],[0.0]))
            changed = bytearray(typed.read_bytes())
            changed[len(changed)//2] ^= 1
            typed.write_bytes(changed)
            outcome = subprocess.run(args, cwd=REPO, timeout=20, **options)
            self.assertNotEqual(outcome.returncode, 0)
            self.assertIn('Original finite release mapping FileRecord differs', outcome.stderr)
            outcome = subprocess.run(command, cwd=REPO, capture_output=True, text=True, encoding='utf-8', timeout=30)
            self.assertNotEqual(outcome.returncode, 0)
            self.assertIn('parent small identity differs', outcome.stderr)

    def test_exact_mapping_only_published_after_confirmed_raw_save_and_stop(self):
        script = r"""
param($Repo,$Python,$Root)
$ErrorActionPreference='Stop'
. (Join-Path $Repo 'src/msplatform/execution/resources/run_artifact_support.ps1')
. (Join-Path $Repo 'src/msplatform/execution/resources/rf_store_worker.ps1')
$ast=[Management.Automation.Language.Parser]::ParseFile((Join-Path $Repo 'src/msplatform/applications/resources/run_finite_3d_transport.ps1'),[ref]$null,[ref]$null)
$ast.FindAll({param($n)$n-is[Management.Automation.Language.FunctionDefinitionAst]},$true)|ForEach-Object{Invoke-Expression $_.Extent.Text}
foreach($scenario in @('success','stopped_export_failed','unknown_exit','missing_mapping','before_raw_save')){
  $run=Join-Path $Root $scenario
  $results=Join-Path $run 'results'
  $privateDir=Join-Path $Root ('private_'+$scenario)
  New-Item -ItemType Directory -Path $results,$privateDir|Out-Null
  $mapping=@{private=(Join-Path $privateDir 'release_source_mapping.json');target=(Join-Path $results 'release_source_mapping.parquet');
    report=(Join-Path $run 'native.log');model=(Join-Path $results 'finite_3d_transport.mph');code_root=$Repo;python=$Python}
  $completion=Join-Path $run 'launcher.json'
  Set-Content -LiteralPath $mapping.model -Value 'inert MPH'
  if($scenario-ne'missing_mapping'){
    Set-Content -LiteralPath $mapping.private -Value '{"native_order":[1,3,2],"source_ids":[17,42,30],"source_birth_s":[-0,1.25e-6,0],"source_weight":[1,null,0],"release_group_count":2,"native_scope":"complete_cohort"}'
  }
  if($scenario-ne'before_raw_save'){
    Set-Content -LiteralPath $mapping.report -Value @('CHECKPOINT=PRIMARY_PARTICLE_CASE_COMPLETE','CHECKPOINT=CONTROL_PARTICLE_CASE_COMPLETE','TIMING_PERSIST_SECONDS=0.1 RAW_SOLUTION_PERSISTED=true')
  }
  # The format below is a synthetic launcher observation. The production outer
  # validator and finalizer run unmocked; no commercial receipt is implied.
  $exit=if($scenario-eq'stopped_export_failed'){7}else{0}
  $nested=@{exit_confirmed=($scenario-ne'unknown_exit');returncode=$exit;process_id=1234;process_started_at_utc_ticks=1699}
  $wrapper=@{exit_confirmed=$true;returncode=$exit;process_id=1233;process_started_at_utc_ticks=1600}
  Write-RunJson -Path $completion -Value @{schema_version=1;role='comsol_launcher_completion';run_id=$scenario;
    operations=@(@{operation_id='attempt-1';observation=$nested});
    host_release=@{inherited=$false;token='inert-fixture';error=$null;result=@{status='released';token='inert-fixture'}}}
  $package=@{run_dir=$run;artifact_run_dir=$run;result_dir=$results}
  $request=@{run_id=$scenario;result_path=(Join-Path $run 'result.json');package=$package}
  $state=@{native_attempted=$true;launcher_receipt=$completion;wrapper_observation=$wrapper;writer_unknown=$false;
    host_lease=$null;timer=[Diagnostics.Stopwatch]::StartNew();phase_timings=@{};release_mapping=$mapping}
  $failed=$scenario-in@('stopped_export_failed','before_raw_save')
  $errorRecord=if($failed){try{throw 'inert primary extraction error'}catch{$_}}else{$null}
  $status=if($failed){'failed'}else{'success'}
  $caught=$null
  $arguments=@{Context=$request;State=$state;RunId=$scenario;Status=$status;Summary=@{};Outputs=@($mapping.model);OriginalFailure=$errorRecord}
  try{Write-FiniteComsolCompletion @arguments|Out-Null}catch{$caught=$_}
  if($scenario-in@('unknown_exit','missing_mapping')){
    if($null-eq$caught-or(Test-Path $mapping.target)-or(Test-Path (Join-Path $results 'store_worker_completion.json'))){throw "refusal lost: $scenario"}
    if($scenario-eq'unknown_exit'-and-not(Test-Path $mapping.private)){throw 'uncertain writer custody lost'}
    continue
  }
  if($null-ne$caught){throw $caught}
  $result=Get-Content -LiteralPath (Join-Path $results 'store_worker_completion.json') -Raw|ConvertFrom-Json
  if($result.status-cne$status){throw 'terminal status changed'}
  if($scenario-eq'before_raw_save'){
    if((Test-Path $mapping.target)-or$mapping.target-in$result.output_paths){throw 'early failure published mapping'}
  }else{
    if((Test-Path $mapping.private)-or-not(Test-Path $mapping.target -PathType Leaf)-or
       @($result.output_paths|Where-Object {$_-ceq$mapping.target}).Count-ne1-or$mapping.target-notin$result.required_output_paths){
      throw 'mapping bytes or canonical owner record differ'
    }
  }
}
"""
        with tempfile.TemporaryDirectory() as temporary:
            entry = Path(temporary) / 'closeout.ps1'
            entry.write_text(script, encoding='utf-8')
            completed = subprocess.run(['pwsh', '-NoProfile', '-File', str(entry), str(REPO),
                                        sys.executable, temporary], cwd=REPO, capture_output=True, text=True, timeout=60)
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
            from msplatform.io.comsol_finite_observations import read_release_mapping

            for case in ('success', 'stopped_export_failed'):
                outputs = Path(temporary) / case / 'results'
                self.assertEqual(dict(native_order=[1, 3, 2], source_ids=[17, 42, 30], source_birth_s=[-0.0, 1.25e-6, 0.0],
                                      source_weight=[1.0, None, 0.0], native_scope='complete_cohort', release_group_count=2),
                                 read_release_mapping(outputs/'release_source_mapping.parquet'))
                self.assertFalse(list(outputs.glob('*mapping.json')))
                import math
                import pyarrow as pa
                import pyarrow.parquet as pq

                output = outputs/'release_source_mapping.parquet'
                schema = pq.ParquetFile(output).schema_arrow
                self.assertEqual(list(schema.types), [pa.int64(), pa.int64(), pa.float64(), pa.float64()])
                self.assertEqual([field.nullable for field in schema], [False, False, False, True])
                self.assertEqual(math.copysign(1, read_release_mapping(output)['source_birth_s'][0]), -1.0)
            import json
            from msplatform.io.comsol_finite_observations import publish_release_mapping_wire

            invalid = Path(temporary)/'invalid.native.json'
            invalid.write_text(json.dumps({**read_release_mapping(output), 'native_order': [1, 2, 3]}))
            invalid_target = Path(temporary)/'must_not_publish.parquet'
            with self.assertRaisesRegex(ValueError, 'observed release group order'):
                publish_release_mapping_wire(invalid, invalid_target)
            self.assertFalse(invalid_target.exists())
