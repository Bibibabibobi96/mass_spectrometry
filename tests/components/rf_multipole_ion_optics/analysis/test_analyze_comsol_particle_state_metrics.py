from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from msplatform.analysis.analyze_comsol_particle_state_metrics import derive


class ComsolParticleStateMetricsTests(unittest.TestCase):
    def test_interface_and_mass_compact_summaries_keep_native_evidence_unchanged(self):
        from msplatform.io.rf_transport_observations import STATE_SCHEMA, publish_state_wire, read_states

        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            wire = directory / "private" / "wire.csv"
            wire.parent.mkdir()
            state = directory / "results" / "particle_state.parquet"
            state.parent.mkdir()
            with wire.open("w", newline="", encoding="utf-8") as stream:
                writer = csv.writer(stream)
                writer.writerow(STATE_SCHEMA.names)
                writer.writerows([[identity, event, status, reason, *([0.] * 9), 2., .1, 0., .1, *labels]
                                  for identity, event, status, reason, labels in (
                                      (2, "source", "alive", "none", ("", "")),
                                      (2, "terminal", "unknown", "ended_without_loss_evidence",
                                       ("rejected", "radial_escape")),
                                      (1, "source", "alive", "none", ("", "")),
                                      (1, "terminal", "transmitted", "acceptance_surface", ("accepted", "none")))])
            publish_state_wire(wire, state, solver="COMSOL", prepared_count=2)
            raw = dict(role="rf_quadrupole_comsol_raw_solver_metadata", native_order=[2, 1],
                       source_ids=[1, 2], source_birth_s=[0.00001, 0.00002], release_group_count=2,
                       source_initial_position_mm=[[0., 0., 0.], [1., 0., 0.]],
                       source_initial_velocity_m_s=[[1., 0., 0.], [2., 0., 0.]],
                       source_weights=[1., 1.], source_color=[2, 1],
                       release_files=[dict(relative_path="runtime/particle_001.txt", source_rows=[2])],
                       mass_Th=101.5, mesh_elements_total=9037)
            source = directory / "solver_raw_metadata.json"
            summary = directory / "solver_summary.json"
            call = [sys.executable, "-m", "msplatform.analysis.analyze_comsol_particle_state_metrics",
                    "--raw-metadata", str(source), "--particle-state", str(state), "--output", str(summary)]
            for mode in ("interface_readiness", "mass_filter_reference"):
                raw["mode"] = mode
                original = (json.dumps(raw, indent=2) + "\n").encode()
                source.write_bytes(original)
                completed = subprocess.run(call, cwd=Path(__file__).resolve().parents[4], capture_output=True, text=True, timeout=30)
                self.assertEqual(completed.returncode, 0, completed.stderr)
                result = json.loads(summary.read_bytes())
                self.assertEqual(result, dict(
                    role="rf_quadrupole_comsol_solver_summary", mode=mode,
                    mass_Th=101.5, mesh_elements_total=9037,
                    metrics_authority="python_canonical_particle_state", particles=2, hits=1,
                    terminal_status_counts=dict(transmitted=1, lost=0, timeout=0, unknown=1),
                    transmission=.5, exit_rms_radius_mm=.1, mean_output_energy_eV=2.,
                    output_energy_standard_deviation_eV=None,
                ))
                self.assertEqual(source.read_bytes(), original)
                self.assertNotIn("terminal_outcomes", json.loads(source.read_bytes()))
                outcomes = [
                    (row["particle_id"], row["status"], row["terminal_reason"],
                     row["acceptance_status"], row["acceptance_reason"])
                    for row in read_states(state) if row["event"] == "terminal"
                ]
                self.assertEqual(outcomes, [
                    (2, "unknown", "ended_without_loss_evidence", "rejected", "radial_escape"),
                    (1, "transmitted", "acceptance_surface", "accepted", "none"),
                ])
            for wrong in ([1], [1, 1], [2, 3], [True, 2]):
                summary.unlink(missing_ok=True)
                source.write_text(json.dumps({**raw, "source_ids": wrong}), encoding="utf-8")
                completed = subprocess.run(call, cwd=Path(__file__).resolve().parents[4], capture_output=True, text=True, timeout=30)
                self.assertNotEqual(completed.returncode, 0)
                self.assertIn("raw COMSOL source IDs do not match", completed.stderr)
                self.assertFalse(summary.exists())

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_interface_passes_gui_ids_from_held_official_typed_mapping(self):
        from msplatform.io.comsol_deterministic_release_mapping import FORMAT, publish_wire

        package = Path(__file__).resolve().parents[4] / "src/msplatform"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            results = root / "results"
            results.mkdir()
            source = results / "solver_raw_metadata.json"
            original = json.dumps(dict(role='rf_quadrupole_comsol_raw_solver_metadata',
                                       release_mapping_format=FORMAT)).encode()
            source.write_bytes(original)
            private = root/'private'
            private.mkdir()
            wire = private/'release_wire.json'
            wire.write_text(json.dumps(dict(native_scope='complete_cohort', native_order=[1, 2],
                source_ids=[1, 2], source_birth_s=[0.0, 0.0], source_weights=[None, 0.0], source_color=[0, 1],
                source_initial_position_mm=[[0., 0., 0.], [1., 0., 0.]],
                source_initial_velocity_m_s=[[1., 0., 0.], [2., 0., 0.]], release_group_count=1,
                release_files=[dict(relative_path='runtime/particle_001.txt', source_rows=[1, 2], birth_s=0.0)])))
            mapping = results/'release_source_mapping.parquet'
            publish_wire(wire, mapping)
            script = root / "probe.ps1"
            script.write_text(r"""param($Package,$Root,$python)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
. (Join-Path $Package 'execution/resources/rf_store_worker.ps1')
$t=$null;$e=$null
$ast=[Management.Automation.Language.Parser]::ParseFile((Join-Path $Package 'applications/resources/rf_interface_comsol_stage.ps1'),[ref]$t,[ref]$e)
if($e.Count){throw 'Actual interface runner did not parse.'}
$helper=$ast.Find({param($n)$n-is[Management.Automation.Language.FunctionDefinitionAst]-and$n.Name-ceq'Open-InterfaceRawSourceEvidence'},$true)
. ([scriptblock]::Create($helper.Extent.Text))
$frozenPythonPackage=@{};$repoRoot=(Split-Path -Parent $Package)
function Invoke-IsolatedFrozenPythonModule {
  param($Python,$Package,$Module,$Arguments,$DistributionNames,$RequiredModuleNames,$ForbiddenRoots)
  & $Python -B -m $Module @Arguments
  if($LASTEXITCODE-ne0){throw 'typed release projection refused'}
}
$mapping=Join-Path $Root 'results/release_source_mapping.parquet'
$gui=Join-Path $Root 'private/gui_mapping.json'
$rawSourceEvidence=Open-InterfaceRawSourceEvidence -ArtifactRunDir $Root -ExpectedParticles 2 -MappingPath $mapping -GuiMapping $gui
try{
  $solverSummary=@{hits=0;source_ids=@(2,1)}
  function Read-InterfaceGuiParityReport {param($Path,$ExpectedParticleIds,$ObservationRoot,$ExpectedHits) return $ExpectedParticleIds -join ','}
  $guiVerifyReport='irrelevant';$package=@{artifact_run_dir=$Root}
  $guiCall=@($ast.FindAll({param($n)$n-is[Management.Automation.Language.AssignmentStatementAst]-and$n.Left.Extent.Text-ceq'$guiParity'},$true))
  if($guiCall.Count-ne1){throw 'Actual live GUI ID binding is not unique.'}
  . ([scriptblock]::Create($guiCall[0].Extent.Text))
  if($guiParity-cne'1,2'){throw 'GUI did not receive protected native ids in original order.'}
  if($IsWindows){
    foreach($path in @($rawSourceEvidence.record.path,$rawSourceEvidence.mapping.path,$rawSourceEvidence.gui_mapping.path)){
      try{$other=[IO.File]::Open($path,[IO.FileMode]::Open,[IO.FileAccess]::Write,[IO.FileShare]::ReadWrite);$other.Dispose();throw 'Writer lock absent'}
      catch{if($_.Exception.InnerException-isnot[IO.IOException]){throw}}
    }
  }
  $rawSourceEvidence.record|ConvertTo-Json -Compress
}finally{$rawSourceEvidence.gui_stream.Dispose();$rawSourceEvidence.mapping_stream.Dispose();$rawSourceEvidence.stream.Dispose()}
Remove-Item -LiteralPath $gui
foreach($invalid in @('{"role":"wrong","release_mapping_format":"comsol_deterministic_release_mapping_parquet_v1"}',
  '{"role":"rf_quadrupole_comsol_raw_solver_metadata"}',
  '{"role":"rf_quadrupole_comsol_raw_solver_metadata","release_mapping_format":"comsol_deterministic_release_mapping_parquet_v1","source_ids":[1,1]}')){
  [IO.File]::WriteAllText($rawSourceEvidence.record.path,$invalid)
  try{$bad=Open-InterfaceRawSourceEvidence -ArtifactRunDir $Root -ExpectedParticles 2 -MappingPath $mapping -GuiMapping $gui;
      $bad.gui_stream.Dispose();$bad.mapping_stream.Dispose();$bad.stream.Dispose();throw 'Invalid native cohort was accepted'}
  catch{if($_.Exception.Message-ceq'Invalid native cohort was accepted'){throw}}
  if(Test-Path -LiteralPath $gui){throw 'Invalid record projected private mapping'}
}
""", encoding="utf-8")
            completed = subprocess.run(
                ["pwsh", "-NoProfile", "-File", str(script), str(package), str(root), sys.executable],
                cwd=root, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
            record = json.loads(completed.stdout)
            self.assertEqual(Path(record["path"]), source)
            self.assertEqual(record["bytes"], len(original))
            self.assertEqual(record["sha256"].lower(), hashlib.sha256(original).hexdigest())

    def test_derives_transmission_rms_and_energy_from_terminal_state(self) -> None:
        rows = [
            {"particle_id": "1", "event": "source", "status": "alive", "radial_position_mm": "0", "kinetic_energy_eV": "2"},
            {"particle_id": "2", "event": "source", "status": "alive", "radial_position_mm": "0", "kinetic_energy_eV": "2"},
            {"particle_id": "1", "event": "terminal", "status": "transmitted", "radial_position_mm": "3", "kinetic_energy_eV": "5"},
            {"particle_id": "2", "event": "terminal", "status": "transmitted", "radial_position_mm": "4", "kinetic_energy_eV": "7"},
        ]
        result = derive({"role": "rf_quadrupole_comsol_raw_solver_metadata", "solver": "COMSOL"}, rows)
        self.assertEqual(result["metrics_authority"], "python_canonical_particle_state")
        self.assertEqual(result["transmission"], 1.0)
        self.assertEqual(result["exit_rms_radius_mm"], (12.5) ** 0.5)
        self.assertEqual(result["mean_output_energy_eV"], 6.0)
        self.assertAlmostEqual(result["output_energy_standard_deviation_eV"], 2**0.5)

    def test_unknown_loss_timeout_keep_full_mother_denominator(self) -> None:
        rows = []
        for particle_id, status in enumerate(("transmitted", "unknown", "lost", "timeout"), 1):
            for event in ("source", "terminal"):
                rows.append(dict(particle_id=str(particle_id), event=event,
                                 status="alive" if event == "source" else status,
                                 radial_position_mm="0", kinetic_energy_eV="2"))
        result = derive({"role": "rf_quadrupole_comsol_raw_solver_metadata"}, rows)
        self.assertEqual(result["particles"], 4)
        self.assertEqual(result["hits"], 1)
        self.assertEqual(result["transmission"], .25)
        self.assertEqual(result["terminal_status_counts"], {"transmitted": 1, "lost": 1, "timeout": 1, "unknown": 1})
        self.assertEqual(sum(result["terminal_status_counts"].values()), result["particles"])

    def test_rejects_terminal_rows_that_do_not_close_source_cohort(self) -> None:
        rows = [{"particle_id": "1", "event": "source", "status": "alive", "radial_position_mm": "0", "kinetic_energy_eV": "2"}]
        with self.assertRaisesRegex(ValueError, "do not close"):
            derive({"role": "rf_quadrupole_comsol_raw_solver_metadata"}, rows)


if __name__ == "__main__":
    unittest.main()
