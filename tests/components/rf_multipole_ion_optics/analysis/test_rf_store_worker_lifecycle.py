"""Real Store/process coverage for RF PowerShell scientific-worker transport."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

from msplatform.storage import ArtifactStore
from msplatform.workflows import rf_native_transport as transport


@unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "Windows process ownership required")
class RfStoreWorkerFixture(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="rf-store-worker-")
        self.root = Path(self.temporary.name)
        self.store = ArtifactStore(self.root / "store")
        self.environment = self.root / "environment.json"
        self.environment.write_text(json.dumps(dict(schema_version=1, role="execution_environment",
            tools=dict(python=sys.executable, powershell=shutil.which("pwsh")),
            policy=dict(host_state_path=str(self.root / "host_resources.sqlite3")),
            profiles=dict(test=dict(stage_policy_path=str(self.root / "stages.json"))))), encoding="utf-8")
        (self.root / "stages.json").write_text(json.dumps(dict(schema_version=1,
            role="execution_stage_policy", stages={})), encoding="utf-8")
        self.context = transport.load_environment(self.environment, workspace=self.root / "workspace", profile="test")
        self.runtime = self.root / "runtime.json"
        self.runtime.write_text(json.dumps(dict(engineering_budget=dict(inline_contract=dict(
            pilot_authorization=dict(limits=dict(
            wall_clock_seconds_by_solver=dict(comsol=120, simion=120), transient_run_directory_bytes=268435456,
            process_tree_working_set_bytes=2147483648, minimum_system_available_memory_bytes=1048576,
            compact_final_retained_bytes=67108864, automatic_retry_count=0)))))), encoding="utf-8")
        self.worker = self.root / "worker.ps1"
        self.worker.write_text(r'''
param([string]$StoreWorkerRequest,[string]$ProjectId='',[string]$EvidenceContractPath='',[switch]$Fail,[switch]$NoReceipt)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
function Write-RunJson {
    param([string]$Path,$Value,[switch]$Atomic,[int]$Depth=100)
    [IO.File]::WriteAllText($Path,($Value|ConvertTo-Json -Depth $Depth),[Text.UTF8Encoding]::new($false))
}
. '__STORE_SUPPORT__'
$request=Read-RfStoreWorkerRequest $StoreWorkerRequest
$package=New-RfStoreWorkerPackage $request
if($EvidenceContractPath){
    try{[IO.File]::OpenWrite($EvidenceContractPath).Dispose();throw 'SOURCE_GUARD_FAILED'}
    catch [UnauthorizedAccessException]{}catch [IO.IOException]{}
}
Write-RunJson -Path $package.summary -Value @{schema_version=1;role='rf_store_test_summary';status='success'}
if($NoReceipt){throw 'INERT_WORKER_FAILURE'}
Write-RfStoreWorkerCompletion -Request $request -Status $(if($Fail){'failed'}else{'success'}) `
    -Summary @{schema_version=1;role='rf_store_test_summary';functional_gate=$(if($Fail){'FAIL'}else{'PASS'})} `
    -OutputPaths @($package.summary) -RequiredOutputPaths @($package.summary) `
    -WriterCompletion @{operations=@();resource_releases=@()} -WritersStopped $true
if($Fail){exit 1}
''', encoding="utf-8")
        support = self.root / "inputs"
        support.mkdir()
        source = Path(transport.__file__).resolve().parents[1]
        shutil.copy2(source / "workflows/resources/rf_store_worker.ps1", support / "store_support.ps1")
        self.worker.write_text(self.worker.read_text(encoding="utf-8")
            .replace("__STORE_SUPPORT__", str(support / "store_support.ps1").replace("'", "''")),
            encoding="utf-8")

    def tearDown(self):
        self.temporary.cleanup()

    def arguments(self, *extra):
        return ["-ProjectId", "rf_multipole_ion_optics", "-ResolvedRuntimeProfilePath", str(self.runtime), *extra]

    def run_worker(self, run_id, *extra):
        return transport.run_workflow("finite-comsol", self.arguments("-RunId", run_id, *extra),
            context=self.context, artifact_store=self.store, script_path=self.worker)

    def asset_for(self, run_id):
        with self.store._db() as db:
            asset = db.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?", (run_id,)).fetchone()[0]
        return asset, self.store.asset_status(asset)["path"] / "runs" / run_id

@unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "Windows process ownership required")
class RfStoreWorkerLifecycleTests(RfStoreWorkerFixture):
    def test_success_binds_real_process_and_releases_store_controls(self):
        run_id = "20261128_120000__sim__comsol__rf-store-success"
        result = self.run_worker(run_id)
        asset, run = self.asset_for(run_id)
        self.assertEqual((result["status"], self.store.asset_status(asset)["state"]), ("success", "ready"))
        completion = json.loads((run / "results/execution_completion.json").read_text(encoding="utf-8"))
        self.assertEqual(completion["writer_completion"]["operations"], [])
        self.assertTrue((run / "inputs/store_worker_request.json").is_file())
        self.assertTrue((run / "results/store_worker_completion.json").is_file())
        from msplatform.execution.manifest_verification import verify_run_manifest
        verify_run_manifest(run / "run_manifest.json", require_status="success",
            require_project="rf_multipole_ion_optics", require_run_id=run_id,
            require_local_run_config=True)

    def test_public_python_cli_executes_selected_worker_and_publishes(self):
        import subprocess
        package = self.root / "selected" / "msplatform"
        shutil.copytree(Path(transport.__file__).resolve().parents[1], package)
        selected_worker = package / "workflows/resources/run_finite_3d_transport.ps1"
        shutil.copy2(self.worker, selected_worker)
        run_id = "20261128_120005__sim__comsol__rf-store-real-cli"
        environment = dict(os.environ, PYTHONPATH=str(package.parent), PYTHONIOENCODING="utf-8",
            MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN="", MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID="",
            MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE="")
        completed = subprocess.run([sys.executable, "-m", "msplatform.workflows.rf_native_transport",
            "finite-comsol", "--workspace", str(self.root / "workspace"),
            "--execution-environment", str(self.environment), "--environment-profile", "test",
            "--artifact-root", str(self.store.root), *self.arguments("-RunId", run_id)],
            cwd=self.root, env=environment, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=120, check=False)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        _asset, run = self.asset_for(run_id)
        self.assertTrue((run / "run_manifest.json").is_file())

    def test_source_input_cannot_be_written_by_worker(self):
        source = self.root / "source.json"
        source.write_bytes(b"original-source")
        run_id = "20261128_120004__sim__comsol__rf-store-source-guard"
        result = self.run_worker(run_id, "-EvidenceContractPath", str(source))
        self.assertEqual(result["status"], "success")
        self.assertEqual(source.read_bytes(), b"original-source")

    def test_functional_failure_is_failed_not_success(self):
        run_id = "20261128_120001__sim__comsol__rf-store-functional-fail"
        result = self.run_worker(run_id, "-Fail")
        _asset, run = self.asset_for(run_id)
        self.assertEqual(result["status"], "failed")
        receipt = json.loads((run / "results/store_worker_completion.json").read_text(encoding="utf-8"))
        self.assertEqual(receipt["summary"]["functional_gate"], "FAIL")

    def test_worker_failure_preserves_original_process_error_and_rejects_reuse(self):
        run_id = "20261128_120002__sim__comsol__rf-store-worker-fail"
        with self.assertRaisesRegex(RuntimeError, "RF worker failed with exit 1"):
            self.run_worker(run_id, "-NoReceipt")
        asset, _run = self.asset_for(run_id)
        self.assertEqual(self.store.asset_status(asset)["state"], "failed")
        with self.assertRaises((FileExistsError, ValueError)):
            self.run_worker(run_id)

    def test_failed_store_seal_resumes_without_replaying_worker(self):
        run_id = "20261128_120003__sim__comsol__rf-store-recovery"
        actual = self.store.inplace_asset
        @contextmanager
        def interrupted(*args, **kwargs):
            with actual(*args, **kwargs) as (asset, path, claim, _seal):
                def fail_seal(**_kwargs):
                    raise OSError("injected Store seal failure")
                yield asset, path, claim, fail_seal
        with patch.object(self.store, "inplace_asset", side_effect=interrupted):
            with self.assertRaisesRegex(OSError, "injected Store seal failure"):
                self.run_worker(run_id)
        asset, run = self.asset_for(run_id)
        self.assertEqual(self.store.asset_status(asset)["state"], "publishing")
        before = (run / "results/execution_completion.json").read_bytes()
        recovered = transport.resume(run_id, asset, context=self.context, artifact_store=self.store)
        repeated = transport.resume(run_id, asset, context=self.context, artifact_store=self.store)
        self.assertEqual((recovered["replayed"], repeated["replayed"]), (True, False))
        self.assertEqual(before, (run / "results/execution_completion.json").read_bytes())


if __name__ == "__main__":
    unittest.main()
