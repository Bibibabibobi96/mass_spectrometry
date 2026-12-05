"""Exercise the finite COMSOL software boundary, not a commercial solve."""
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from msplatform.io.comsol_finite_observations import RECEIPT, TABLES, publish_finite_tables, read_events, read_trajectories
from msplatform.io.rf_transport_observations import read_states

ROOT = Path(__file__).resolve().parents[4]
PS = ROOT / "src/msplatform/applications/resources/run_finite_3d_transport.ps1"
ID = 2**53 + 17     # Test the software reader without MATLAB's numeric precision limit.
EVENTS = (
    "case_id,particle_id,status,terminal_reason,birth_time_s,terminal_time_s,terminal_x_mm,terminal_y_mm,"
    "terminal_z_mm,terminal_radius_mm,maximum_rod_radius_mm,entrance_port_radius_mm,exit_port_radius_mm,"
    "acceptance_status,acceptance_reason\n"
    f"on,{ID},transmitted,near_interface_census_plane,0,1,-0,2,3,4,5,NaN,,accepted,none\n"
)
TRAJECTORIES = "case_id,particle_id,time_s,x_mm,y_mm,z_mm,radius_mm\n" + f"on,{ID},0,NaN,2,3,NaN\n"
STATE = (
    "particle_id,event,status,terminal_reason,time_us,elapsed_time_us,rf_phase_rad,axial_z_mm,"
    "transverse_x_mm,transverse_y_mm,velocity_axial_m_s,velocity_x_m_s,velocity_y_m_s,kinetic_energy_eV,"
    "radial_position_mm,divergence_angle_deg,max_rod_radius_mm,acceptance_status,acceptance_reason\n"
    f"{ID},source,alive,none,0,0,0,0,-0,2,3,4,5,6,7,8,9,not_evaluated,none\n"
    f"{ID},terminal,transmitted,centre,1,1,0,3,4,2,3,4,5,6,7,8,9,accepted,none\n"
)


def write_fixture_wires(root):
    root.mkdir(exist_ok=True, parents=True)
    wires = {}
    for key, name, contents in (("events", "events.csv", EVENTS), ("trajectories", "trajectories.csv", TRAJECTORIES),
                                ("primary_canonical", "primary_state.csv", STATE), ("control_canonical", "control_state.csv", STATE)):
        wire = root / name
        wire.write_text(contents, encoding="utf-8")
        wires[key] = wire
    return wires


class FiniteTypedWireTests(unittest.TestCase):
    def test_publish_preserves_exact_values_and_no_default_csv(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            wires = write_fixture_wires(root / "wire")
            results = root / "run" / "results"
            results.mkdir(parents=True)
            (root / "run" / "logs").mkdir()
            request = root / "request.json"
            request.write_text(json.dumps(dict(context=dict(outputs={k:str(v) for k,v in wires.items()}))), encoding="utf-8")
            publish_finite_tables(wires, results, saved_request=request)
            self.assertEqual({p.name for p in results.iterdir()}, {*TABLES.values(), RECEIPT})
            event, = read_events(results / TABLES["events"])
            self.assertEqual(event["particle_id"], ID)
            self.assertTrue(math.isnan(event["entrance_port_radius_mm"]))
            self.assertIsNone(event["exit_port_radius_mm"])
            self.assertLess(math.copysign(1, event["terminal_x_mm"]), 0)
            trajectory, = read_trajectories(results / TABLES["trajectories"])
            self.assertEqual(trajectory["case_id"], "on")
            self.assertTrue(math.isnan(trajectory["x_mm"]))
            self.assertEqual([row["event"] for row in read_states(results / TABLES["primary_canonical"])],
                             ["source", "terminal"])
            original = {p.name:p.read_bytes() for p in results.iterdir()}
            with self.assertRaises(FileExistsError):
                publish_finite_tables(wires, results)
            self.assertEqual(original, {p.name:p.read_bytes() for p in results.iterdir()})

    def test_incomplete_state_or_wrong_request_never_publishes_partial_set(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            wires = write_fixture_wires(root / "wire")
            results = root / "run" / "results"
            results.mkdir(parents=True)
            (root / "run" / "logs").mkdir()
            request = root / "foreign-request.json"
            request.write_text(json.dumps(dict(context=dict(outputs={}))), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "saved request private outputs differ"):
                publish_finite_tables(wires, results, saved_request=request)
            self.assertFalse(list(results.iterdir()))
            with self.assertRaisesRegex(ValueError, "outside the run"):
                publish_finite_tables(write_fixture_wires(results.parent / "leaky"), results)
            wires["control_canonical"].write_text("invalid,header\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                publish_finite_tables(wires, results)
            self.assertFalse(list(results.iterdir()))
            self.assertFalse(list((root / "wire").glob(".comsol-finite-*")))

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_real_powershell_publication_binding(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_wires(root / "wire")
            results = root / "run" / "results"
            results.mkdir(parents=True)
            (root / "run" / "logs").mkdir()
            wrapper = root / "probe.ps1"
            wrapper.write_text(r"""
param($Worker,$Root,$Repo,$Python)
$Run=Join-Path $Root 'run'
$ErrorActionPreference='Stop'
$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($Worker,[ref]$null,[ref]$errors)
if($errors){throw ($errors|Out-String)}
$ast.FindAll({param($n)$n-is[Management.Automation.Language.FunctionDefinitionAst]-and$n.Name-in@('New-FiniteComsolWirePaths','Publish-FiniteComsolTables','Invoke-FiniteComsolAnalysisProcess')},$false)|ForEach-Object{Invoke-Expression $_.Extent.Text}
# Real converter process; stub only the host budget observer for portable wiring.
function Get-RunPythonImportRoots {param($RepoRoot); Join-Path $RepoRoot 'src' }
function Invoke-ResourceBudgetedProcess {
  param($Limits,$RunDir,$UsagePath,$FilePath,$ArgumentList,$WorkingDirectory,$Environment,$RedirectStandardOutput,$RedirectStandardError,$TrackedScratch)
  if($Limits.wall_clock_seconds-ne45-or$RunDir-cne$Run-or$TrackedScratch-cne(Join-Path $Root 'wire')){throw 'Missing engineering limit or physical run/scratch binding'}
  $start=[Diagnostics.ProcessStartInfo]::new($FilePath, ($ArgumentList -join ' '))
  $start.WorkingDirectory=$WorkingDirectory;$start.UseShellExecute=$false
  $start.RedirectStandardOutput=$true;$start.RedirectStandardError=$true
  foreach($entry in $Environment.GetEnumerator()){$start.EnvironmentVariables[$entry.Key]=$entry.Value}
  $process=[Diagnostics.Process]::Start($start)
  $ticks=$process.StartTime.ToUniversalTime().Ticks
  $null=$process.StandardOutput.ReadToEnd();$null=$process.StandardError.ReadToEnd()
  $process.WaitForExit()
  $record=@{exit_code=$process.ExitCode;root_process_id=$process.Id;root_process_started_at_utc_ticks=$ticks;resource_budget_exceeded=$false}
  $record|ConvertTo-Json|Set-Content -LiteralPath $UsagePath
  return $record
}
$state=@{host_lease=@{token='portable-test'};writer_unknown=$false;artifact_run_dir=$Run;native_work=(Join-Path $Root 'wire')}
$limits=@{wall_clock_seconds=45}
$wires=New-FiniteComsolWirePaths $state.native_work
$result=Publish-FiniteComsolTables -Wires $wires -ResultDir (Join-Path $Run 'results') -CodeRoot $Repo -Python $Python -AnalysisLimits $limits -State $state
if($state.analysis_operations.Count-ne1-or$state.analysis_operations[0].operation_id-ne'python-analysis-transport_tables'-or$state.analysis_operations[0].observation.process_id-le0){throw 'Missing converter identity'}
$result|ConvertTo-Json -Depth 12 -Compress
Remove-Item -LiteralPath $result.outputs
Set-Content -LiteralPath $wires.events -Value 'malformed,event'
try{Publish-FiniteComsolTables -Wires $wires -ResultDir (Join-Path $Run 'results') -CodeRoot $Repo -Python $Python -AnalysisLimits $limits -State $state;throw 'Excused invalid CSV'}catch{if($_.Exception.Message-notlike'*typed table publication failed*'){throw}}
if($state.writer_unknown-or$state.analysis_operations.Count-ne2-or$state.analysis_operations[1].observation.returncode-eq0){throw 'Missing failed converter observation'}
if(Get-ChildItem -LiteralPath (Join-Path $Run 'results') -Filter '*.parquet'){throw 'Failed converter published scientific tables'}
""", encoding="utf-8")
            env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
            result = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-File", str(wrapper),
                                     str(PS), str(root), str(ROOT), sys.executable],
                                    cwd=root, capture_output=True, text=True, encoding="utf-8", env=env, timeout=45)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            payload = json.loads(result.stdout)
            self.assertEqual(Path(payload["exports"]["primary_state"]["path"]), results / TABLES["primary_canonical"])
            self.assertEqual({Path(path).name for path in payload["outputs"]}, {*TABLES.values(), RECEIPT})
