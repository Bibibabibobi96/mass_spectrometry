"""Real RF workers in an ordinary installed site-packages layout."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from msplatform.storage import ArtifactStore
from tests.components.rf_multipole_ion_optics.analysis.test_comsol_analysis_recovery import (
    engineering_budget,
    parent_fixture,
    private_host_environment,
)

from tests.components.rf_multipole_ion_optics.test_support.capacity_fixture import install_rf_fixture_package

REPO = Path(__file__).resolve().parents[4]


@unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "Windows PowerShell worker required")
class InstalledWorkerResourceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="rf-installed-worker-")
        self.root = Path(self.temporary.name)
        self.venv = self.root / "venv"
        subprocess.run([sys.executable, "-m", "venv", "--system-site-packages", str(self.venv)],
                       cwd=self.root, check=True, capture_output=True, timeout=120)
        self.package = self.venv / "Lib/site-packages/msplatform"
        install_rf_fixture_package(REPO, self.venv)
        self.python = self.venv / "Scripts/python.exe"
        self.environment = private_host_environment()
        self.environment.pop("PYTHONPATH", None)
        self.environment.pop("PYTHONHOME", None)
        self.environment["PYTHONIOENCODING"] = "utf-8"
        self.assertFalse((self.venv / "src").exists())
        stages = self.root / "stages.json"
        stages.write_text(json.dumps(dict(schema_version=1, role="execution_stage_policy", stages={})), encoding="utf-8")
        self.deployment = self.root / "environment.json"
        self.deployment.write_text(json.dumps(dict(schema_version=1, role="execution_environment",
            tools=dict(python=str(self.python), powershell=shutil.which("pwsh")),
            policy=dict(host_state_path=str(self.root / "host.sqlite3")),
            profiles=dict(test=dict(stage_policy_path=str(stages))))), encoding="utf-8")

    def tearDown(self):
        self.temporary.cleanup()

    def test_finite_analysis_uses_installed_worker_and_frozen_resources(self):
        self.assertFalse((self.package/"workflows/rf_native_transport.py").exists())
        _parent, manifest = parent_fixture(self.root)
        budget = self.root / "analysis-budget.json"
        budget.write_text(json.dumps(engineering_budget(retention_class="compact")), encoding="utf-8")
        store_root = self.root / "store"
        run_id = "20261128_160000__analysis__python__installed-finite"
        completed = subprocess.run([self.python, "-m", "msplatform.cli", "rf-reanalyze-finite",
            "--workspace", str(self.root / "workspace"), "--execution-environment", str(self.deployment),
            "--environment-profile", "test", "--artifact-root", str(store_root),
            "--parent-manifest", str(manifest), "--budget", str(budget),
            "--run-id", run_id], cwd=self.root, env=self.environment, capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=300, check=False)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        store = ArtifactStore(store_root)
        with store._db() as db:
            asset = db.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?", (run_id,)).fetchone()[0]
        run = store.asset_status(asset)["path"] / "runs" / run_id
        completion = json.loads((run / "results/store_worker_completion.json").read_text(encoding="utf-8-sig"))
        self.assertEqual(completion["status"], "success")
        self.assertEqual([row["operation_id"] for row in completion["writer_completion"]["operations"]],
                         ["python-analysis-metrics", "python-analysis-exit_plot"])
        inventory = json.loads((run / "inputs/code_inventory.json").read_text(encoding="utf-8-sig"))
        self.assertIn("src/msplatform/applications/resources/run_finite_3d_transport.ps1",
                      {row["path"] for row in inventory["files"]})
        self.assertTrue((run / "inputs/code/src/msplatform/execution/resources/frozen_python_package.ps1").is_file())

    def test_mass_filter_comsol_installed_worker_maps_native_completion(self):
        stages_path = self.root / "stages.json"
        stages = json.loads(stages_path.read_text(encoding="utf-8"))
        stages["stages"]["rf_mass_filter_comsol"] = dict(limits=dict(
            wall_clock_seconds=300, transient_run_directory_bytes=268435456,
            process_tree_working_set_bytes=2147483648,
            minimum_system_available_memory_bytes=1048576,
            compact_final_retained_bytes=67108864, automatic_retry_count=0),
            artifact_retention=dict(policy_version=1, **{"class": "compact"}, reason=None))
        stages_path.write_text(json.dumps(stages), encoding="utf-8")
        generator = self.root / "inert_mass_case_generator.py"
        generator.write_text(r'''import csv,json,os,sys
from pathlib import Path
scan=json.loads(Path(sys.argv[1]).read_text(encoding="utf-8-sig"))
from msplatform.io.comsol_deterministic_release_mapping import FORMAT
from msplatform.io.rf_transport_observations import STATE_SCHEMA

transmissions=[0.0,0.2,0.92,1.0,0.72,0.24,0.04]
native_work=Path(os.environ["RFQUAD_MASS_FILTER_NATIVE_WORK"])
header=STATE_SCHEMA.names
for index,case in enumerate(scan["cases"],1):
    config=json.loads(Path(case["run_config"]).read_text(encoding="utf-8-sig"))
    count=config["particles"]
    ids=list(range(1,count+1))
    hits=round(count*transmissions[index-1])
    raw={"role":"rf_quadrupole_comsol_raw_solver_metadata","mode":"mass_filter_reference",
         "mass_Th":case["mass_Th"],"release_mapping_format":FORMAT}
    Path(case["raw_metadata"]).write_text(json.dumps(raw),encoding="utf-8")
    with (native_work/f"particle_state_wire_{index:04d}.csv").open("w",newline="",encoding="utf-8") as stream:
        writer=csv.DictWriter(stream,fieldnames=header)
        writer.writeheader()
        for particle in ids:
            row=dict.fromkeys(header,0.)
            row.update(particle_id=particle,event="source",status="alive",
                       terminal_reason="none",radial_position_mm=.1,kinetic_energy_eV=2.,
                       acceptance_status="",acceptance_reason="")
            writer.writerow(row)
            accepted=particle<=hits
            writer.writerow(dict(row,event="terminal",status="transmitted" if accepted else "unknown",
                terminal_reason="acceptance_surface" if accepted else "terminal_cause_unresolved",
                acceptance_status="accepted" if accepted else "unresolved",acceptance_reason="none"))
    mapping=dict(native_scope="complete_cohort",source_ids=ids,native_order=ids,release_group_count=1,
                 release_files=[dict(relative_path="runtime/particle_001.txt",source_rows=ids,birth_s=0.)],
                 source_birth_s=[0.]*count,source_weights=[1.]*count,source_color=[0.]*count,
                 source_initial_position_mm=[[.1,0.,0.]]*count,
                 source_initial_velocity_m_s=[[0.,0.,0.]]*count)
    (native_work/f"release_mapping_wire_{index:04d}.json").write_text(json.dumps(mapping),encoding="utf-8")
if os.environ.get("RF_INERT_MASS_FILTER_FAIL")=="1":
    raise SystemExit(7)
''', encoding="utf-8")
        launcher = self.package / "adapters/comsol/launcher/run_comsol_r2025b.ps1"
        launcher.write_text(r'''param([Parameter(Mandatory)][string]$HostContextJson,[Parameter(Mandatory)][string]$WorkingDirectory,
 [string]$ComsolLauncherPath='',[string]$MatlabRootPath='',
 [Parameter(Mandatory)][string]$TaskScript,[Parameter(Mandatory)][string]$ReportPath,[string]$RunId='',
 [int]$StartupAttempts=1,[int]$StartupRetryDelaySeconds=5,[int]$StartupReportTimeoutSeconds=1200,
 [string]$StartupReportTimeoutAction='warn',[int]$ProcessorCount=0,[string]$Allocator='auto',
 [string]$AssemblyScalabilityMode='auto',[hashtable]$ResourceBudgets=@{},
 [pscustomobject]$Limits=$null,[string]$RunDir='',[string]$UsagePath='',[string]$CompletionPath='',
 [string]$TrackedScratch='',[string]$MeterRunDir='',[switch]$UseManagedJob)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$hostContext=ConvertFrom-Json $HostContextJson -AsHashtable
. (Join-Path $PSScriptRoot '../../../execution/resources/host_execution_lease.ps1') -HostContext $hostContext
$lease=Enter-HostResourceStage -Role COMSOL -Stage solver -RunId $RunId -Budget (Get-HostResourceBudget -Role COMSOL -Stage solver)
if(-not$UseManagedJob){throw 'Inert mass-filter fixture requires the real managed Job.'}
. (Join-Path $PSScriptRoot '../../../execution/resources/windows_job_support.ps1')
try {
  $process=Start-RepositoryJobProcess -FilePath $hostContext.python_executable `
    -Arguments @('-I','-B',$env:RF_INERT_MASS_GENERATOR,$env:RFQUAD_SCAN_CONFIG) `
    -WorkingDirectory $WorkingDirectory -Lease $lease -RunDirectory $RunDir
  $out=$process.StandardOutput.ReadToEndAsync();$err=$process.StandardError.ReadToEndAsync()
  $process.WaitForExit()
  $stdout=$out.GetAwaiter().GetResult();$stderr=$err.GetAwaiter().GetResult()
  if($stdout){[Console]::Out.Write($stdout)}
  if($stderr){[Console]::Error.Write($stderr)}
}finally{
  $release=Exit-HostResourceStage -Lease $lease -PassThru
}
$hostRelease=@{inherited=[bool]$lease.inherited;token=[string]$lease.token;result=$release;error=$null}
Write-RepositoryJobCompletion -HostRelease $hostRelease
$job=(Get-Content -LiteralPath (Join-Path $script:RepositoryJobState.directory 'stopped.json') -Raw|ConvertFrom-Json -AsHashtable).job
Set-Content -LiteralPath $ReportPath -Value 'INERT_MASS_FILTER_LAUNCHER=COMPLETED'
$receipt=@{schema_version=1;role='comsol_launcher_completion';run_id=$RunId;operations=@(@{operation_id='inert-mass-scan';observation=@{
 exit_confirmed=$true;returncode=$process.ExitCode;process_id=$process.Id;process_started_at_utc_ticks=$process.StartTime.ToUniversalTime().Ticks}});
 host_release=$hostRelease;job=$job}
[IO.File]::WriteAllText($CompletionPath,($receipt|ConvertTo-Json -Depth 20),[Text.UTF8Encoding]::new($false))
if($process.ExitCode-ne0){exit $process.ExitCode}
''', encoding="utf-8")
        self.environment["RF_INERT_MASS_GENERATOR"] = str(generator)
        source = self.package / "components/rf_multipole/variants/quadrupole/config/particles/official_fixed_100.ion"
        numerics = self.package / "components/rf_multipole/variants/quadrupole/config/comsol_solver_numerics.json"
        store_root = self.root / "mass-store"
        for label, fail in (("success", False), ("failure", True)):
            with self.subTest(outcome=label):
                if fail:
                    self.environment["RF_INERT_MASS_FILTER_FAIL"] = "1"
                else:
                    self.environment.pop("RF_INERT_MASS_FILTER_FAIL", None)
                run_id = f"20261129_13000{0 if not fail else 1}__sim__comsol__installed-mass-{label}"
                request = self.root/f"mass-{label}-request.json"
                request.write_text(json.dumps(dict(solver="comsol", source_ion=str(source),
                    solver_numerics_contract=str(numerics), solver_numerics_profile_id="baseline")))
                completed = subprocess.run([self.python, "-m", "msplatform.cli", "rf-mass-filter",
                    "--request", str(request), "--workspace", str(self.root / "workspace"),
                    "--execution-environment", str(self.deployment), "--environment-profile", "test",
                    "--artifact-root", str(store_root), "--run-id", run_id], cwd=self.root,
                    env=self.environment, capture_output=True, text=True, encoding="utf-8", errors="replace",
                    timeout=300, check=False)
                self.assertEqual(completed.returncode, 1 if fail else 0, completed.stdout + completed.stderr)
                store = ArtifactStore(store_root)
                with store._db() as db:
                    asset = db.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?", (run_id,)).fetchone()[0]
                run = store.asset_status(asset)["path"] / "runs" / run_id
                completion = json.loads((run / "results/store_worker_completion.json").read_text(encoding="utf-8-sig"))
                operation = completion["writer_completion"]["operations"][0]
                self.assertEqual(operation["operation_id"], "comsol-inert-mass-scan")
                self.assertEqual(operation["observation"]["returncode"], 7 if fail else 0)
                self.assertEqual(len(completion["writer_completion"]["resource_releases"]), 1)
                self.assertEqual(completion["status"], "failed" if fail else "success")
                if not fail:
                    metrics = json.loads((run / "results/mass-filter__comsol-functional-metrics.json").read_text(encoding="utf-8-sig"))
                    self.assertEqual(metrics["status"], "PASS")

    def test_explicit_author_resolves_installed_inputs_without_checkout_or_launcher(self):
        profile = "octupole_no_acceleration_full_length"
        code = ("from pathlib import Path; import json, sys; "
                "from msplatform.inputs.rf_runtime import resolve_runtime_profile; "
                "print(json.dumps(resolve_runtime_profile(Path(sys.argv[1]), 'rf_multipole_ion_optics', sys.argv[2])))")
        completed=subprocess.run([self.python,"-I","-c",code,str(self.package.parent),profile],cwd=self.root,
            env=self.environment,capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=30)
        self.assertEqual(completed.returncode,0,completed.stdout+completed.stderr)
        resolved=json.loads(completed.stdout)
        self.assertEqual((resolved["role"],resolved["runtime_profile_id"]),("multipole_resolved_runtime_profile",profile))
        self.assertTrue(Path(resolved["particle_source"]["path"]).is_relative_to(self.package))
        self.assertFalse((self.package/"applications/rf_campaign.py").exists())
        self.assertFalse((self.package/"workflows/resources/run_simion_transport_campaign.ps1").exists())


if __name__ == "__main__":
    unittest.main()
