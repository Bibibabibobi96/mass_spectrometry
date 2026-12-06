"""Solver-free checks of reusable RF batch completion evidence."""

import csv
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from msplatform.adapters.simion.rf_batch_completion import validate_batch_completion
from msplatform.contracts.particle_events import PARTICLE_STATE_COLUMNS


class SimionBatchCompletionTests(unittest.TestCase):
    def test_requires_native_completion_and_complete_local_terminal_population(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            log, state, summary, mechanical = (root / name for name in ("stdout", "state.csv", "summary.json", "exit.csv"))
            log.write_text("status,Fly completed. 2 splats, 1.25 seconds\n", encoding="utf-8")
            state.write_text("particle_id,event\n2,terminal\n1,source\n1,terminal\n", encoding="utf-8")
            summary.write_text(json.dumps({"solver": "SIMION", "particles": 2}), encoding="utf-8")
            def write_mechanical_terminals(ids):
                with mechanical.open('w', encoding='utf-8', newline='') as stream:
                    writer = csv.DictWriter(stream, fieldnames=PARTICLE_STATE_COLUMNS)
                    writer.writeheader()
                    for pid in ids:
                        row = dict.fromkeys(PARTICLE_STATE_COLUMNS, 0.)
                        row.update(particle_id=pid, event='terminal', status='lost', terminal_reason='unknown')
                        writer.writerow(row)

            write_mechanical_terminals((1, 2))
            def validate():
                validate_batch_completion(stdout=log, state=state, summary=summary,
                                          particle_count=2, mechanical=mechanical)
            validate()
            log.write_text("status,Fly completed.\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                validate()
            log.write_text("status,Fly completed. 2 splats\n", encoding="utf-8")
            state.write_text("particle_id,event\n1,terminal\n1,terminal\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "terminal rows"):
                validate()
            state.write_text("particle_id,event\n1,terminal\n2,terminal\n", encoding="utf-8")
            write_mechanical_terminals((1, 3))
            with self.assertRaisesRegex(ValueError, "mechanical exit"):
                validate()

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_runner_receipts_only_stopped_complete_workers(self):
        from msplatform.io.rf_simion_observations import read_trajectory
        from msplatform.io.rf_transport_observations import read_states

        repo = Path(__file__).resolve().parents[4]
        runner = repo / "src/msplatform/applications/resources/run_simion_finite_3d_transport.ps1"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            private = root / "private"
            private.mkdir()
            (root / "results").mkdir()
            (root / "stdout.txt").write_text("status,Fly completed. 2 splats\n", encoding="utf-8")
            (private / "original-summary.json").write_text('{"solver":"SIMION","particles":2}', encoding="utf-8")
            for name, ids in (("complete.csv", (1, 2)), ("partial.csv", (1,))):
                with (private / name).open("w", newline="", encoding="utf-8") as file:
                    writer = csv.DictWriter(file, fieldnames=PARTICLE_STATE_COLUMNS)
                    writer.writeheader()
                    for pid in ids:
                        row = dict.fromkeys(PARTICLE_STATE_COLUMNS, 0.)
                        row.update(particle_id=pid, event="terminal", status="lost", terminal_reason="unknown")
                        writer.writerow(row)
            (private / "trajectory.csv").write_text(
                "particle_id,time_us,axial_z_mm,transverse_x_mm,transverse_y_mm,r_mm\n2,1.25,2,3,4,5\n",
                encoding="utf-8")
            script = root / "check.ps1"
            script.write_text(r"""param($Repo,$Runner,$Python,$Root)
$ErrorActionPreference='Stop'
. (Join-Path $Repo 'src/msplatform/execution/resources/run_artifact_support.ps1')
. (Join-Path $Repo 'src/msplatform/adapters/simion/resources/simion_execution.ps1')
$tokens=$null;$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($Runner,[ref]$tokens,[ref]$errors)
if($errors.Count){throw ($errors|Out-String)}
$commands=@($ast.FindAll({param($n)
  $n-is[Management.Automation.Language.CommandAst]-and$n.GetCommandName()-eq'Invoke-SimionBatchPhase'
},$true))
if($commands.Count-ne1){throw 'Ambiguous finite batch wave'}
$wave=$commands[0].Parent
while($null-ne$wave-and$wave-isnot[Management.Automation.Language.IfStatementAst]){$wave=$wave.Parent}
$action=@($wave.FindAll({param($n)
 $n-is[Management.Automation.Language.AssignmentStatementAst]-and$n.Left.Extent.Text-eq'$checkpointAction'
},$true))
$publish=@($ast.FindAll({param($n)
 $n-is[Management.Automation.Language.FunctionDefinitionAst]-and$n.Name-eq'Publish-CompletedTransportBatch'
},$true))
if($action.Count-ne1-or$publish.Count-ne1){throw 'Ambiguous finite batch publication boundary'}
. ([scriptblock]::Create($publish[0].Extent.Text))
. ([scriptblock]::Create($action[0].Extent.Text))
$codeRoot=$Repo;$python=$Python;$runDir=$Root
$batchCompletionOutputs=[Collections.Generic.List[string]]::new()
$nativeOperations=[Collections.ArrayList]::new()
$script:retainedInitialObservationOutputs=@{}
$private=Join-Path $Root 'private'
$complete=Join-Path $private 'complete.csv';$partial=Join-Path $private 'partial.csv'
$trajectory=Join-Path $private 'trajectory.csv'
$record=@{exit_code=0;root_process_id=123;root_process_started_at_utc_ticks=456;
 specification=@{stdout=(Join-Path $Root 'stdout.txt');scheduler_batch=@{index=1;count=2}}}
function Run-Case($case,$retention,$wire,[switch]$Retained,[switch]$Rejected){
 $name=$case;$RetentionClass=$retention
 $summary=Join-Path $Root "results/$case-summary.json"
 if(-not$Retained){Copy-Item -LiteralPath (Join-Path $private 'original-summary.json') -Destination $summary}
 $batch=[pscustomobject]@{batch=@{index=1;particle_id_min=1;particle_id_max=2};
   state=(Join-Path $Root "results/$case-state.parquet");summary=$summary;
   state_wire=$wire;trajectory=(Join-Path $Root "results/$case-trajectory.parquet");
   trajectory_wire=(Join-Path $private 'missing.csv');mechanical_wire=$null}
 if($Retained){
  $script:retainedInitialObservationOutputs[$case]=@{state_wire=$complete;trajectory_wire=$trajectory;
   mechanical_wire=$null;summary=(Join-Path $private 'original-summary.json')}
 }
 $batchState=[pscustomobject]@{runs=@($batch)}
 $receipt=Join-Path $Root "results/simion_batch_completion__${case}__batch_01.json"
 $count=$batchCompletionOutputs.Count
 $caught=$false
 try{& $checkpointAction $record}catch{if(-not$Rejected){throw};$caught=$true}
 if($Rejected){
  if(-not$caught-or(Test-Path $receipt)-or$batchCompletionOutputs.Count-ne$count){throw 'Rejected batch published completion'}
 }elseif(-not(Test-Path $receipt)-or-not$batchCompletionOutputs.Contains($receipt)){
  throw 'Stopped complete worker did not publish reusable receipt'
 }
 if($Retained-and($script:retainedInitialObservationOutputs.ContainsKey($case)-or-not(Test-Path $summary))){
  throw 'Retained first worker did not bind its original wires and replanned summary'
 }
}
Run-Case primary compact $complete
Run-Case partial compact $partial -Rejected
Run-Case mandatory qualification $complete -Rejected
Run-Case retained qualification (Join-Path $private 'absent.csv') -Retained
$record.exit_code=$null
Run-Case unconfirmed compact $complete -Rejected
""", encoding="utf-8")
            result = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-File", str(script),
                                     str(repo), str(runner), sys.executable, str(root)], cwd=repo,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            for case in ("primary", "retained"):
                receipt = json.loads((root / "results" / f"simion_batch_completion__{case}__batch_01.json").read_text(encoding="utf-8-sig"))
                self.assertEqual((receipt["schema_version"], receipt["state_format"], receipt["particle_count"]),
                                 (2, "rf_transport_parquet_v1", 2))
                self.assertTrue(all(not Path(path).is_absolute() and not path.endswith(".csv") for path in receipt["outputs"]))
                self.assertEqual([row["particle_id"] for row in read_states(root / "results" / f"{case}-state.parquet")], [1, 2])
            trajectory = list(read_trajectory(root / "results/retained-trajectory.parquet"))
            self.assertEqual([(row["particle_id"], row["time_us"]) for row in trajectory], [(2, 1.25)])
            self.assertFalse((root / "results/primary-trajectory.parquet").exists())


if __name__ == "__main__":
    unittest.main()
