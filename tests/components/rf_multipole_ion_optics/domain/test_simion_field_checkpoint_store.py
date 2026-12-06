"""Store contract and opt-in SIMION N1 exploration; never qualification."""
from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

from msplatform.adapters.simion.particle_source_wire import render_standard_beams
from msplatform.contracts.particle_count import validate_positive_particle_count
from msplatform.execution.context import ExecutionContext
from msplatform.execution.resources import resource_path
from msplatform.execution.run_session import RunSession
from msplatform.storage import ArtifactStore
from msplatform.applications import rf_field_checkpoint as checkpoint
from msplatform.execution.owner import recover_store_stage

REPO = Path(__file__).resolve().parents[4]
OPT_IN = "MASS_SPECTROMETRY_RUN_NATIVE_RF_FIELD_CHECKPOINT"
EVIDENCE_ROOT = "MASS_SPECTROMETRY_NATIVE_RF_FIELD_CHECKPOINT_EVIDENCE_ROOT"
LAYOUT_REFERENCE = "MASS_SPECTROMETRY_NATIVE_RF_FIELD_CHECKPOINT_LAYOUT_REFERENCE"
STORE_ROOT = "MASS_SPECTROMETRY_NATIVE_RF_FIELD_CHECKPOINT_STORE_ROOT"
LEGACY_OWNERS = (
    "New-RunPackage", "Enter-ArtifactWorkflowCapacitySession", "Update-ArtifactWorkflowCapacitySession",
    "Exit-ArtifactWorkflowCapacitySession", "Write-VerifiedRunManifest", "Complete-FailedRun",
    "seal-stopped-payload", "Remove-RunPackageExecutionAlias", "Enter-HostResourceStage",
)


def _context(root: Path) -> ExecutionContext:
    limits = {"wall_clock_seconds": 120, "transient_run_directory_bytes": 100_000_000,
        "process_tree_working_set_bytes": 2_000_000_000,
        "minimum_system_available_memory_bytes": 100_000_000,
        "compact_final_retained_bytes": 100_000_000, "automatic_retry_count": 0}
    policy = root / "stages.json"
    policy.write_text(json.dumps({"schema_version": 1, "role": "execution_stage_policy",
        "stages": {checkpoint.POLICY_ACTION: {"limits": limits,
            "artifact_retention": {"policy_version": 1, "class": "solver_review",
                "reason": "Retain the small producer-owned fractional family and native N1 review evidence."}}}}),
        encoding="utf-8")
    return ExecutionContext(workspace=root, python_executable=Path(sys.executable),
        powershell_executable=Path(shutil.which("pwsh") or sys.executable), tools={},
        host_state_path=root / "host.sqlite", policy_path=resource_path("host_resource_policy.json"),
        execution_root=root / "aliases", stage_policy_path=policy)


def _run_id(stamp: str, suffix: str) -> str:
    return stamp + "__test__simion__rf-field-store-" + suffix


class CheckpointStoreSoftwareTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="rf-checkpoint-store-")
        self.root = Path(self.temporary.name)
        host_environment = patch.dict(os.environ, {
            "MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH": str(self.root / "host.sqlite3"),
            "MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN": ""}, clear=False)
        host_environment.start()
        self.addCleanup(host_environment.stop)
        self.store = ArtifactStore(self.root / "store")
        self.context = _context(self.root)
        from tests.contracts.test_simion_layout_registration import registered_layout_fixture
        self.layout_reference = registered_layout_fixture(self.root/"layout-registration",self.store)
        self.simion = self.root / "inert-simion.exe"
        self.simion.write_bytes(b"explicit inert executable identity; never launched")
        self.evidence = self.root / "evidence"
        self.evidence.mkdir()
        self.worker = self.root / "inert_worker.ps1"
        self.worker.write_text(r'''
param([string]$RequestPath)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$request=Get-Content -LiteralPath $RequestPath -Raw|ConvertFrom-Json -AsHashtable
$run=[string]$request.run_directory
New-Item -ItemType Directory -Force -Path (Join-Path $run 'simion'),(Join-Path $run 'results'),(Join-Path $run 'logs')|Out-Null
[IO.File]::WriteAllText((Join-Path $run 'results/native_operations.json'),'[]',[Text.UTF8Encoding]::new($false))
[IO.File]::WriteAllText((Join-Path $run 'simion/inert.pa0'),'INERT SOFTWARE PAYLOAD',[Text.Encoding]::ASCII)
[IO.File]::WriteAllText((Join-Path $run 'logs/fly.log'),'INERT SOFTWARE FIXTURE: NO NATIVE FLY',[Text.Encoding]::ASCII)
$program=Join-Path $run 'inputs/inert_program.lua';$templateIob=Join-Path $run 'inputs/inert_template.iob';$templateCon=Join-Path $run 'inputs/inert_template.con'
[IO.File]::WriteAllText($program,'INERT PROGRAM',[Text.Encoding]::ASCII)
[IO.File]::WriteAllText($templateIob,'INERT TEMPLATE IOB',[Text.Encoding]::ASCII)
[IO.File]::WriteAllText($templateCon,'INERT TEMPLATE CON',[Text.Encoding]::ASCII)
$config=Get-Content -LiteralPath (Join-Path $run 'run_config.json') -Raw|ConvertFrom-Json -AsHashtable
$config.inputs.toy_program=$program;$config.inputs.simion_layout_template_iob=$templateIob;$config.inputs.simion_layout_template_con=$templateCon
[IO.File]::WriteAllText((Join-Path $run 'run_config.json'),($config|ConvertTo-Json -Depth 20),[Text.UTF8Encoding]::new($false))
$summary=@{schema_version=1;role='rf_native_field_checkpoint_smoke';status='success';stage=($request.role+'_complete');refine_count=$(if($request.role-eq'producer'){1}else{0});producer_refine_count=1;particle_count=1;exploration=$true;scientific_qualification=$false;native_fly_executed=$false;native_evidence='inert_software_fixture';parent_manifest_bytes_unchanged=$true;worker_cwd=(Get-Location).Path;request_run_directory=$run;native_working_directory=[string]$request.working_directory}
[IO.File]::WriteAllText((Join-Path $run 'summary.json'),($summary|ConvertTo-Json -Depth 10),[Text.UTF8Encoding]::new($false))
''', encoding="utf-8")
        self.real_resource = checkpoint.native_resource_path

    def tearDown(self):
        self.temporary.cleanup()

    def run_smoke(self, stem="contract"):
        with patch.object(checkpoint, "_checkpoint_worker_path", return_value=self.worker):
            return checkpoint.run_field_checkpoint_diagnostic(self.context, artifact_store=self.store,
                producer_run_id=_run_id("20261129_160000", stem + "-producer"),
                consumer_run_id=_run_id("20261129_160001", stem + "-consumer"),
                simion_executable=self.simion, evidence=self.evidence, layout_reference_path=self.layout_reference)

    def test_store_only_contract_and_explicit_native_opt_in(self):
        source = (REPO / "src/msplatform/applications/rf_field_checkpoint.py").read_text(encoding="utf-8")
        worker = checkpoint._checkpoint_worker_path().read_text(encoding="utf-8")
        runtime_builder = self.real_resource("build_simion_runtime_iob.lua").read_text(encoding="utf-8")
        self.assertIn("pa_load_path = arg[5] or pa_path", runtime_builder)
        self.assertIn("instance.pa.path=pa_path", runtime_builder)
        self.assertIn("output_iob_path = arg[6] or iob_path", runtime_builder)
        for owner in LEGACY_OWNERS:
            self.assertNotIn(owner, source)
            self.assertNotIn(owner, worker)
        self.assertNotIn("standalone_native_store", source)
        self.assertIn('policy["limits"]["transient_run_directory_bytes"]', source)
        self.assertIn("run_managed_stage", source)
        from importlib.util import find_spec
        for name in ("msplatform.workflows.rf_field_checkpoint_smoke", "msplatform.backends.simion.rf_field_checkpoint"):
            try:
                self.assertIsNone(find_spec(name))
            except ModuleNotFoundError as error:
                self.assertTrue(error.name and (name == error.name or name.startswith(error.name + ".")), error)
        adapter = self.real_resource("build_simion_runtime_iob.lua").with_name("simion_field_checkpoint_support.ps1").read_text(encoding="utf-8")
        app = checkpoint._checkpoint_worker_path().with_name("rf_simion_run_inputs.ps1").read_text(encoding="utf-8")
        self.assertNotIn("msplatform.applications", adapter)
        self.assertEqual(app.count("-m msplatform.applications.rf_field_reuse "), 2)
        self.assertIn("Seal-RfSimionCheckpointMembers", adapter)
        self.assertFalse(hasattr(checkpoint, "recover_checkpoint_finalization"))
        self.assertIn("claim_verified", source)
        self.assertIn("guarded_file_identity", source)
        self.assertIn("Protect-RfSimionFieldCheckpoint", worker)
        self.assertIn("Copy-RegisteredMultipoleSimionLayout", worker)
        self.assertNotIn("HistoricalWorkspace", worker)
        self.assertIn("layout_reference_path", source)
        self.assertNotIn("$config.inputs=@{", worker)
        self.assertIn("ExistingProtectedRuns", worker)
        self.assertNotIn("Enter-RunTerminalConsumptionGuard", worker)
        for scientific in ("pa_define(9,9,9", "surface=fractional", "pa_to_wb_coords(4,4,4)",
                           "ion_time_step=math.min(ion_time_step,0.01)", "CHECKPOINT_PARTICLE_STARTED",
                           "CHECKPOINT_PARTICLE_TERMINAL", "build_runtime_iob", "inspect_runtime_iob"):
            self.assertIn(scientific, worker)
        test_source = Path(__file__).read_text(encoding="utf-8")
        self.assertIn('os.environ.get(OPT_IN) == "1"', test_source)
        self.assertIn('os.environ.get("SIMION_EXE"', test_source)
        self.assertFalse((REPO / "tests/components/rf_multipole_ion_optics/domain/test_simion_field_checkpoint_native.py").exists())

    @unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "Windows managed Store fixture")
    def test_inert_producer_consumer_publish_without_native_claim(self):
        observed = []
        original = RunSession.run_process
        def observe(session, operation, **kwargs):
            observed.append(operation)
            return original(session, operation, **kwargs)
        with patch.object(RunSession, "run_process", observe):
            result = self.run_smoke()
        self.assertEqual(observed, ["producer_checkpoint", "consumer_checkpoint"])
        self.assertEqual(result["status"], "INERT_SOFTWARE_PASS")
        self.assertFalse(result["native_fly_executed"])
        for role in ("producer", "consumer"):
            run = Path(result[role]["run_directory"])
            summary = json.loads((run / "summary.json").read_text(encoding="utf-8-sig"))
            self.assertEqual(summary["native_evidence"], "inert_software_fixture")
            self.assertFalse(summary["native_fly_executed"])
            native_cwd = Path(summary["native_working_directory"])
            self.assertEqual(Path(summary["request_run_directory"]), run)
            self.assertEqual(Path(summary["worker_cwd"]), native_cwd)
            self.assertNotEqual(native_cwd, run)
            self.assertTrue(native_cwd.is_relative_to(self.root / "aliases"))
            manifest = json.loads(Path(result[role]["manifest_path"]).read_text(encoding="utf-8-sig"))
            self.assertEqual(Path(manifest["run_config"]["path"]), run / "run_config.json")
            self.assertEqual(self.store.asset_status(result[role]["asset_id"])["state"], "ready")
            completion = json.loads((run / "results/execution_completion.json").read_text(encoding="utf-8"))
            self.assertTrue(completion["writer_completion"]["resource_releases"])
        parent = Path(result["producer_manifest"])
        self.assertEqual(parent.read_bytes(), Path(result["producer_manifest"]).read_bytes())

    @unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "Windows managed Store fixture")
    def test_missing_and_tampered_parent_fail_before_consumer_process(self):
        result = self.run_smoke("guard")
        parent = Path(result["producer"]["run_directory"])
        target = parent / "simion/inert.pa0"
        for damage in ("missing", "tampered"):
            original = target.read_bytes()
            target.unlink() if damage == "missing" else target.write_bytes(b"tampered")
            try:
                observed = []
                original_process = RunSession.run_process
                def observe(session, operation, **kwargs):
                    observed.append(operation)
                    return original_process(session, operation, **kwargs)
                with patch.object(checkpoint, "_checkpoint_worker_path", return_value=self.worker), \
                        patch.object(RunSession, "run_process", observe), self.assertRaises(Exception):
                    checkpoint.run_field_checkpoint_diagnostic(self.context, artifact_store=self.store,
                        producer_run_id=_run_id("20261129_160100", damage + "-producer"),
                        consumer_run_id=_run_id("20261129_160101", damage + "-consumer"),
                        simion_executable=self.simion, evidence=self.evidence, layout_reference_path=self.layout_reference,
                        producer_manifest=Path(result["producer_manifest"]))
                self.assertEqual(observed, [])
            finally:
                target.write_bytes(original)

    @unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "Windows managed Store fixture")
    def test_publication_interruption_recovers_with_zero_worker_replay(self):
        observed = []
        original_process = RunSession.run_process
        def observe(session, operation, **kwargs):
            observed.append(operation)
            return original_process(session, operation, **kwargs)
        original_replace = os.replace
        def interrupted(source, destination):
            if Path(source).is_relative_to(self.store.root / "work") and Path(destination).is_relative_to(self.store.root / "runs"):
                raise OSError("RF_CHECKPOINT_STORE_SEAL_SENTINEL")
            return original_replace(source, destination)
        with patch.object(checkpoint, "_checkpoint_worker_path", return_value=self.worker), \
                patch.object(RunSession, "run_process", observe), \
                patch("msplatform.storage.store.os.replace", side_effect=interrupted), \
                self.assertRaisesRegex(OSError, "RF_CHECKPOINT_STORE_SEAL_SENTINEL"):
            checkpoint.run_field_checkpoint_diagnostic(self.context, artifact_store=self.store,
                producer_run_id=_run_id("20261129_160200", "recovery-producer"),
                consumer_run_id=_run_id("20261129_160201", "recovery-consumer"),
                simion_executable=self.simion, evidence=self.evidence, layout_reference_path=self.layout_reference)
        with self.store._db() as db:
            row = db.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?",
                (_run_id("20261129_160200", "recovery-producer"),)).fetchone()
            store_run_id = db.execute("SELECT id FROM run_execution").fetchone()[0]
        recovered = recover_store_stage(self.context, artifact_store=self.store, stage_asset_id=row[0],
            store_run_id=store_run_id, project=checkpoint.PROJECT, modes={checkpoint.MODE})
        repeated = recover_store_stage(self.context, artifact_store=self.store, stage_asset_id=row[0],
            store_run_id=store_run_id, project=checkpoint.PROJECT, modes={checkpoint.MODE})
        self.assertFalse(recovered["stage_recovered"])
        self.assertTrue(recovered["run_recovered"])
        self.assertEqual(observed, ["producer_checkpoint"])
        self.assertEqual(self.store.run_status(store_run_id)["publication_status"], "ready")
        self.assertFalse(repeated["run_recovered"])


class NativeSourcePositionWireTests(unittest.TestCase):
    def test_exact_native_log_coordinates_are_the_only_fly_source(self):
        worker = (REPO / "src/msplatform/applications/resources/rf_field_checkpoint_smoke.ps1").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("source_position.csv", worker)
        self.assertIn("& $Python -c $projection (Join-Path $logDir 'probe_source.log') $sourceFly", worker)
        projection = worker.split("  $projection=@'\n", 1)[1].split("\n'@", 1)[0]
        record = "SOURCE_PA=4,4,4 SOURCE_WB=4.0000000000000009,-0,4e-01 ORIGIN=0,0,0"
        expected = render_standard_beams([
            dict(tob=0, mass=100, charge=1, x=float("4.0000000000000009"), y=-0.0, z=.4,
                 direction=(1, 0, 0), ke=.1, cwf=1, color=1),
        ]).encode("ascii")
        with tempfile.TemporaryDirectory() as temporary:
            log = Path(temporary) / "probe_source.log"
            fly = Path(temporary) / "native_position_particles.fly2"
            command = [sys.executable, "-c", projection, str(log), str(fly)]
            log.write_bytes(("native header\r\n" + record + "\r\n").encode("utf-8-sig"))
            result = subprocess.run(command, cwd=REPO, capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(fly.read_bytes().replace(b"\r\n", b"\n"), expected)
            fly.unlink()
            for bad in ("no native record", record + "\n" + record,
                        record + "\nSOURCE_WB=broken", record.replace("-0", "nan"),
                        record.replace("4e-01", "1e9999"), record.replace("4,4,4", "4,4,5")):
                with self.subTest(log=bad):
                    log.write_text(bad, encoding="utf-8")
                    result = subprocess.run(command, cwd=REPO, capture_output=True, text=True, timeout=15)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("native source_wb record", result.stderr.lower())
                    self.assertFalse(fly.exists())


@unittest.skipUnless(os.name == "nt" and os.environ.get(OPT_IN) == "1",
                     "opt-in Windows SIMION N1 exploration; excluded from ordinary software tests")
class NativeFieldCheckpointStoreTests(unittest.TestCase):
    def test_fractional_checkpoint_store_reuse_and_native_position_fly(self):
        validate_positive_particle_count(1)
        pwsh = shutil.which("pwsh")
        self.assertIsNotNone(pwsh, "PowerShell 7 is required")
        simion = Path(os.environ.get("SIMION_EXE", r"C:\Program Files\SIMION-2020\simion.exe"))
        self.assertTrue(simion.is_file(), "SIMION 2020 is required for this explicit native test")
        self.assertFalse(os.environ.get("MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN"),
                         "Native checkpoint fixture requires its own standalone host owner")
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        tag = uuid.uuid4().hex[:8]
        evidence_root = Path(os.environ.get(EVIDENCE_ROOT,
            str(Path.home() / "msplatform-artifacts" / "rf-field-checkpoint-store")))
        evidence = evidence_root / (stamp + "_" + tag)
        evidence.mkdir(parents=True)
        (evidence / "toy_particles.fly2").write_text(render_standard_beams([
            dict(tob=0, mass=100, charge=1, x=4, y=-4, z=4, direction=(1, 0, 0), ke=.1, cwf=1, color=1),
        ]), encoding="ascii", newline="\n")
        context = _context(evidence)
        source = os.environ.get("MASS_SPECTROMETRY_NATIVE_RF_FIELD_CHECKPOINT_SOURCE")
        layout_reference = os.environ.get(LAYOUT_REFERENCE)
        store_root = os.environ.get(STORE_ROOT)
        self.assertTrue(layout_reference, "Explicit current registered layout reference is required")
        self.assertTrue(store_root, "Explicit source and consumer Store root is required")
        result = checkpoint.run_field_checkpoint_diagnostic(context, artifact_store=ArtifactStore(Path(store_root)),
            producer_run_id=_run_id(stamp, "producer-" + tag), consumer_run_id=_run_id(stamp, "consumer-" + tag),
            simion_executable=simion, evidence=evidence, layout_reference_path=Path(layout_reference),
            producer_manifest=Path(source) if source else None)
        self.assertEqual((result["status"], result["refine_initial"], result["refine_reuse"]), ("PASS", 1, 0))
        self.assertTrue(result["native_fly_executed"])
        self.assertTrue(result["parent_manifest_bytes_unchanged"])
        producer_controller = Path(result["producer"]["run_directory"]) / "simion/quad_monolithic.pa0"
        consumer_run = Path(result["consumer"]["run_directory"])
        self.assertTrue((consumer_run / "logs/probe_source.log").is_file())
        self.assertFalse((consumer_run / "results/source_position.csv").exists())
        persistent_relative = os.path.relpath(producer_controller, start=consumer_run / "simion").replace("\\", "/")
        iob_bytes = (consumer_run / "simion/quad_monolithic.iob").read_bytes()
        self.assertIn(persistent_relative.encode("ascii"), iob_bytes)
        self.assertNotIn(b"source_aliases", iob_bytes)
        self.assertEqual((consumer_run / "simion" / persistent_relative).resolve(), producer_controller.resolve())
        self.assertFalse(result["scientific_qualification"])
        print("RF_NATIVE_CHECKPOINT_STORE_EVIDENCE=" + str(evidence), flush=True)


if __name__ == "__main__":
    unittest.main()
